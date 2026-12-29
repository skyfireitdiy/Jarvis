import atexit
import errno

# -*- coding: utf-8 -*-
import hashlib
import json
import os
import platform
import signal
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path
from pathlib import PurePath
from pathlib import PureWindowsPath
from typing import Any, Callable, Dict, List, Optional, Tuple, Union, cast

import yaml  # type: ignore[import-untyped]

from jarvis import __version__
from jarvis.jarvis_utils.config import (
    detect_file_encoding,
    get_data_dir,
    get_default_encoding,
    get_max_input_token_count,
    read_text_file,
    set_global_config_data,
    set_llm_group,
    save_exception,
)
from jarvis.jarvis_utils.embedding import get_context_token_count
from jarvis.jarvis_utils.globals import get_in_chat, get_interrupt, set_interrupt
from jarvis.jarvis_utils.output import PrettyOutput
from jarvis.jarvis_utils.plugin_extensions import (
    _PLUGIN_EXTENSION_FIELD_API_VERSION as _PLUGIN_EXTENSION_FIELD_API_VERSION,
)
from jarvis.jarvis_utils.plugin_extensions import (
    _PLUGIN_EXTENSION_FIELDS as _PLUGIN_EXTENSION_FIELDS,
)


# 防止 init_env 重复调用的全局标志
_init_env_called = False


def _get_bundled_deps_platform_key() -> Optional[str]:
    """返回当前平台对应的 bundled deps 目录名。

    参数:
        无

    返回:
        当前平台目录名，例如 `x86_64_linux`；若当前平台或架构无法识别，则返回 None

    示例:
        >>> key = _get_bundled_deps_platform_key()
        >>> key in {None, "x86_64_linux", "x86_64_windows", "aarch64_macos"}
        True
    """
    system_name = platform.system().lower()
    machine = platform.machine().lower()

    arch_aliases = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "arm64": "aarch64",
        "aarch64": "aarch64",
    }
    system_aliases = {
        "linux": "linux",
        "windows": "windows",
        "darwin": "macos",
    }

    normalized_arch = arch_aliases.get(machine)
    normalized_system = system_aliases.get(system_name)
    if not normalized_arch or not normalized_system:
        return None
    return f"{normalized_arch}_{normalized_system}"


def _get_editable_project_root() -> Optional[Path]:
    """推断可编辑安装场景下的项目根目录。"""
    current_file = Path(__file__).resolve()
    for candidate in current_file.parents:
        if (candidate / "pyproject.toml").exists() and (
            candidate / "src" / "jarvis"
        ).exists():
            return candidate
    return None


def ensure_bundled_deps_in_path() -> Optional[Path]:
    """将当前平台对应的仓库内置依赖目录加入 PATH。

    为什么这样做：Jarvis 已将部分运行时工具内置到源码仓库中。
    在可编辑安装或源码运行场景下，尽早把该目录加入 PATH，能避免用户
    额外安装 `uv`、`rg`、`fd`、`tmux` 等工具，也能让 CLI 子进程继承同样环境。

    参数:
        无

    返回:
        成功加入 PATH 的目录；如果当前不是可识别/可用的源码场景，则返回 None

    示例:
        >>> result = ensure_bundled_deps_in_path()
        >>> result is None or isinstance(result, Path)
        True
    """
    platform_key = _get_bundled_deps_platform_key()
    if not platform_key:
        return None

    project_root = _get_editable_project_root()
    if not project_root:
        return None

    deps_dir = project_root / "src" / "jarvis" / "jarvis_data" / "deps" / platform_key
    if not deps_dir.is_dir():
        return None

    deps_dir_str = str(deps_dir)
    current_path = os.environ.get("PATH", "")
    path_entries: List[str]
    if current_path:
        path_entries = current_path.split(os.pathsep)
    else:
        path_entries = []

    if os.name == "nt":
        normalized_target = str(PureWindowsPath(deps_dir_str)).lower()
        normalized_entries = {
            str(PureWindowsPath(entry)).lower() for entry in path_entries if entry
        }
    else:
        normalized_target = str(PurePath(deps_dir_str))
        normalized_entries = {str(PurePath(entry)) for entry in path_entries if entry}

    if normalized_target in normalized_entries:
        return deps_dir

    os.environ["PATH"] = (
        deps_dir_str if not current_path else current_path + os.pathsep + deps_dir_str
    )
    return deps_dir


def decode_output(data: bytes) -> str:
    """解码命令输出，自动尝试 UTF-8 和 GBK 编码

    Args:
        data: 字节类型的输出数据

    Returns:
        解码后的字符串
    """
    from jarvis.jarvis_utils.config import get_default_encoding

    # 优先使用系统默认编码（Windows: gbk，其他: utf-8）
    for enc in (get_default_encoding(), "utf-8", "gbk"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, AttributeError):
            pass

    # 最后尝试 latin-1（不会失败，但可能有乱码）
    try:
        return data.decode("latin-1")
    except AttributeError:
        # 如果不是字节类型，转换为字符串
        return str(data)


g_config_file: Optional[str] = None

COMMAND_MAPPING = {
    # jarvis主命令
    "jvs": "jarvis",
    # 代码代理
    "jca": "jarvis-code-agent",
    # 智能shell
    "jss": "jarvis-smart-shell",
    # 平台管理
    "jpm": "jarvis-platform-manager",
    # Git提交
    "jgc": "jarvis-git-commit",
    # Git压缩
    "jgs": "jarvis-git-squash",
    # 代理
    "ja": "jarvis-agent",
    # 工具
    "jt": "jarvis-tool",
    # 记忆整理
    "jmo": "jarvis-memory-organizer",
    # 安全分析
    "jsec": "jarvis-sec",
    # C2Rust迁移
    "jc2r": "jarvis-c2rust",
}


def is_editable_install() -> bool:
    """
    检测当前 Jarvis 是否以可编辑模式安装（pip/uv install -e .）。

    判断顺序（多策略并行，任意命中即认为是可编辑安装）：
    1. 读取 PEP 610 的 direct_url.json（dir_info.editable）
    2. 兼容旧式 .egg-link / .pth 可编辑安装
    3. 启发式回退：源码路径上游存在 .git 且不在 site-packages/dist-packages
    """
    # 优先使用 importlib.metadata 读取 distribution 的 direct_url.json
    try:
        import importlib.metadata as metadata  # Python 3.8+
    except Exception:
        # 如果importlib.metadata不可用，直接返回None，表示无法检查
        return False

    def _check_direct_url() -> Optional[bool]:
        candidates = ["jarvis-ai-assistant", "jarvis_ai_assistant"]
        for name in candidates:
            try:
                dist = metadata.distribution(name)
            except Exception as e:
                save_exception(
                    e, module="jarvis_utils.utils", function="_check_direct_url"
                )
                continue
            try:
                files = dist.files or []
                for f in files:
                    try:
                        if f.name == "direct_url.json":
                            p = Path(str(dist.locate_file(f)))
                            if p.exists():
                                with open(
                                    p, "r", encoding="utf-8", errors="ignore"
                                ) as fp:
                                    info = json.load(fp)
                                dir_info = info.get("dir_info") or {}
                                if isinstance(dir_info, dict) and bool(
                                    dir_info.get("editable")
                                ):
                                    return True
                                # 兼容部分工具可能写入顶层 editable 字段
                                if bool(info.get("editable")):
                                    return True
                                return False  # 找到了 direct_url.json 但未标记 editable
                    except Exception as e:
                        save_exception(
                            e, module="jarvis_utils.utils", function="_check_direct_url"
                        )
                        continue
            except Exception as e:
                save_exception(
                    e, module="jarvis_utils.utils", function="_check_direct_url"
                )
                continue
        return None

    res = _check_direct_url()
    if res is True:
        # 明确标记为 editable，直接返回 True
        return True
    # 对于 res 为 False/None 的情况，不直接下结论，继续使用后续多种兼容策略进行判断

    # 兼容旧式 .egg-link / .pth 可编辑安装
    try:
        module_path = Path(__file__).resolve()
        pkg_root = module_path.parent.parent  # jarvis 包根目录

        # 1) 基于 sys.path 的 .egg-link / .pth 检测（更贴近测试场景，依赖 os.path.exists）
        import os as _os

        for entry in sys.path:
            try:
                egg_link = Path(entry) / f"{pkg_root.name}.egg-link"
                pth_file = Path(entry) / f"{pkg_root.name}.pth"
                if _os.path.exists(str(egg_link)) or _os.path.exists(str(pth_file)):
                    return True
            except Exception as e:
                save_exception(
                    e, module="jarvis_utils.utils", function="_check_direct_url"
                )
                continue

        # 2) 兼容更通用的 .egg-link 形式（读取指向源码路径）
        for entry in sys.path:
            try:
                p = Path(entry)
                if not p.exists() or not p.is_dir():
                    continue
                for egg in p.glob("*.egg-link"):
                    try:
                        text = egg.read_text(encoding="utf-8", errors="ignore")
                        first_line = (text.strip().splitlines() or [""])[0]
                        if not first_line:
                            continue
                        src_path = Path(first_line).resolve()
                        # 当前包根目录在 egg-link 指向的源码路径下，视为可编辑安装
                        if str(pkg_root).startswith(str(src_path)):
                            return True
                    except Exception as e:
                        save_exception(
                            e, module="jarvis_utils.utils", function="_check_direct_url"
                        )
                        continue
            except Exception as e:
                save_exception(
                    e, module="jarvis_utils.utils", function="_check_direct_url"
                )
                continue
    except Exception as e:
        save_exception(e, module="jarvis_utils.utils", function="_check_direct_url")
        pass

    # 启发式回退：源码仓库路径
    try:
        parents = list(Path(__file__).resolve().parents)
        has_git = any((d / ".git").exists() for d in parents)
        in_site = any(
            ("site-packages" in str(d)) or ("dist-packages" in str(d)) for d in parents
        )
        if has_git and not in_site:
            return True
    except Exception as e:
        save_exception(e, module="jarvis_utils.utils", function="_check_direct_url")
        pass

    return False


def _setup_signal_handler() -> None:
    """设置SIGINT信号处理函数"""
    original_sigint = signal.getsignal(signal.SIGINT)

    def sigint_handler(signum: int, frame: Any) -> None:
        if get_in_chat():
            set_interrupt(True)
            if get_interrupt() > 5 and original_sigint and callable(original_sigint):
                cast(Callable[[int, Any], Any], original_sigint)(signum, frame)
        else:
            if original_sigint and callable(original_sigint):
                cast(Callable[[int, Any], Any], original_sigint)(signum, frame)

    signal.signal(signal.SIGINT, sigint_handler)


# ----------------------------
# 单实例文件锁（放置于初始化早期使用）
# ----------------------------
_INSTANCE_LOCK_PATH: Optional[Path] = None


def _get_instance_lock_path(lock_name: str = "instance.lock") -> Path:
    try:
        data_dir = Path(str(get_data_dir()))
    except Exception:
        data_dir = Path(os.path.expanduser("~/.jarvis"))
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / lock_name


def _read_lock_owner_pid(lock_path: Path) -> Optional[int]:
    try:
        txt = lock_path.read_text(encoding="utf-8", errors="ignore").strip()
        if not txt:
            return None
        try:
            info = json.loads(txt)
            pid = info.get("pid")
            return int(pid) if pid is not None else None
        except Exception:
            # 兼容纯数字PID
            return int(txt)
    except Exception:
        return None


def _is_process_alive(pid: int) -> bool:
    if pid is None or pid <= 0:
        return False
    if sys.platform == "win32":
        # Windows: os.kill(pid, 0) 不可用，使用 ctypes 调用 OpenProcess
        import ctypes

        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(  # type: ignore[attr-defined]
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid
            )
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
                return True
            return False
        except OSError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # 无权限但进程存在
        return True
    except OSError as e:
        # 某些平台上，EPERM 表示进程存在但无权限
        if getattr(e, "errno", None) == errno.EPERM:
            return True
        return False
    else:
        return True


def _release_instance_lock() -> None:
    global _INSTANCE_LOCK_PATH
    try:
        if _INSTANCE_LOCK_PATH and _INSTANCE_LOCK_PATH.exists():
            _INSTANCE_LOCK_PATH.unlink()
    except Exception:
        # 清理失败不影响退出
        pass
    _INSTANCE_LOCK_PATH = None


def _acquire_single_instance_lock(lock_name: str = "instance.lock") -> None:
    """
    在数据目录(~/.jarvis 或配置的数据目录)下创建实例锁，防止重复启动。
    如果检测到已有存活实例，提示后退出。
    """
    global _INSTANCE_LOCK_PATH
    lock_path = _get_instance_lock_path(lock_name)

    # 已存在锁：检查是否为有效存活实例
    if lock_path.exists():
        pid = _read_lock_owner_pid(lock_path)
        if pid and _is_process_alive(pid):
            PrettyOutput.auto_print(
                f"⚠️ 检测到已有一个 Jarvis 实例正在运行 (PID: {pid})。\n如果确认不存在正在运行的实例，请删除锁文件后重试：{lock_path}"
            )
            sys.exit(0)
        # 尝试移除陈旧锁
        try:
            lock_path.unlink()
        except Exception:
            PrettyOutput.auto_print(
                f"❌ 无法删除旧锁文件：{lock_path}，请手动清理后重试。"
            )
            sys.exit(1)

    # 原子创建锁文件，避免并发竞争
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    try:
        fd = os.open(str(lock_path), flags)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            payload = {
                "pid": os.getpid(),
                "time": int(time.time()),
                "argv": sys.argv[:10],
            }
            try:
                fp.write(json.dumps(payload, ensure_ascii=False))
            except Exception:
                fp.write(str(os.getpid()))
        _INSTANCE_LOCK_PATH = lock_path
        atexit.register(_release_instance_lock)
    except FileExistsError:
        # 极端并发下再次校验
        pid = _read_lock_owner_pid(lock_path)
        if pid and _is_process_alive(pid):
            PrettyOutput.auto_print(
                f"⚠️ 检测到已有一个 Jarvis 实例正在运行 (PID: {pid})。"
            )
            sys.exit(0)
        PrettyOutput.auto_print(
            f"❌ 锁文件已存在但可能为陈旧状态：{lock_path}，请手动删除后重试。"
        )
        sys.exit(1)
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 创建实例锁失败: {e}")
        sys.exit(1)


def _is_installed_via_uv_tool() -> bool:
    """检测当前jarvis是否通过uv tool安装

    返回:
        bool: 如果是通过uv tool安装返回True
    """
    try:
        # 检查sys.argv[0]是否在典型的uv tool安装目录
        argv0_path = Path(sys.argv[0]).resolve()

        # uv tool安装的典型路径
        if sys.platform == "win32":
            uv_tool_dirs = [
                Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "bin",
                Path(os.environ.get("APPDATA", "")) / "uv" / "bin",
            ]
        else:
            uv_tool_dirs = [
                Path.home() / ".local" / "bin",
                Path.home() / ".local" / "share" / "uv" / "bin",
            ]

        # 检查是否在uv tool目录中
        for uv_dir in uv_tool_dirs:
            try:
                if uv_dir.exists() and argv0_path.is_relative_to(uv_dir):
                    # 进一步验证是否真的通过uv tool安装
                    from shutil import which as _which

                    uv_exe = _which("uv")
                    if uv_exe:
                        try:
                            # 执行uv tool list验证
                            result = subprocess.run(
                                [uv_exe, "tool", "list"],
                                capture_output=True,
                                timeout=10,
                                text=True,
                            )
                            if result.returncode == 0:
                                if "jarvis-ai-assistant" in result.stdout.lower():
                                    return True
                        except Exception as e:
                            save_exception(
                                e,
                                module="jarvis_utils.utils",
                                function="_is_installed_via_uv_tool",
                            )
                            pass
            except Exception as e:
                save_exception(
                    e, module="jarvis_utils.utils", function="_is_installed_via_uv_tool"
                )
                pass
    except Exception as e:
        save_exception(
            e, module="jarvis_utils.utils", function="_is_installed_via_uv_tool"
        )
        pass
    return False


def _check_pip_updates() -> bool:
    """检查pip安装的Jarvis是否有更新

    返回:
        bool: 是否执行了更新（成功更新返回True以触发重启）
    """
    import urllib.error
    import urllib.request

    from packaging import version

    # 检查上次检查日期
    last_check_file = Path(str(get_data_dir())) / "last_pip_check"
    today_str = date.today().strftime("%Y-%m-%d")

    if last_check_file.exists():
        try:
            last_check_date = last_check_file.read_text().strip()
            if last_check_date == today_str:
                return False
        except Exception as e:
            save_exception(
                e, module="jarvis_utils.utils", function="_check_pip_updates"
            )
            pass

    try:
        # 获取PyPI上的最新版本
        url = "https://pypi.org/pypi/jarvis-ai-assistant/json"
        try:
            with urllib.request.urlopen(url, timeout=5) as response:  # nosec B310 - 固定 PyPI URL，非用户可控
                data = json.loads(response.read().decode())
                latest_version = data["info"]["version"]
        except (urllib.error.URLError, KeyError, ValueError):
            return False

        # 比较版本
        current_ver = version.parse(__version__)
        latest_ver = version.parse(latest_version)

        if latest_ver > current_ver:
            PrettyOutput.auto_print(
                f"ℹ️ 检测到新版本 v{latest_version} (当前版本: v{__version__})"
            )

            # 检查是否为主版本升级(主版本号不同)
            is_major_upgrade = latest_ver.major != current_ver.major
            if is_major_upgrade:
                # 主版本升级可能包含不兼容变更,询问用户确认
                from jarvis.jarvis_utils.input import user_confirm

                PrettyOutput.auto_print(
                    f"⚠️ 主版本升级警告: v{current_ver} -> v{latest_ver}"
                )
                PrettyOutput.auto_print(
                    "主版本升级可能包含不兼容的API变更,建议查看发布说明。"
                )
                if not user_confirm("是否继续升级? (默认为升级)", default=True):
                    PrettyOutput.auto_print("ℹ️ 已取消升级,将在下次启动时再次检查更新。")
                    # 更新检查日期,避免重复提示
                    last_check_file.write_text(today_str)
                    return False

            # 预初始化，确保后续分支外可访问（ty 跨分支推断局限）
            cmd_list: List[str] = []
            update_cmd = ""

            # 检测是否通过uv tool安装
            is_uv_tool_install = _is_installed_via_uv_tool()

            if is_uv_tool_install:
                # 使用 uv tool upgrade 更新
                from shutil import which as _which

                uv_exe = _which("uv")
                if uv_exe:
                    # 注意：uv tool upgrade 不支持额外参数，只升级基础包
                    cmd_list = [uv_exe, "tool", "upgrade", "jarvis-ai-assistant"]
                    update_cmd = "uv tool upgrade jarvis-ai-assistant"
                else:
                    # 如果找不到uv，回退到pip方式
                    is_uv_tool_install = False

            if not is_uv_tool_install:
                # 检测是否在虚拟环境中
                hasattr(sys, "real_prefix") or (
                    hasattr(sys, "base_prefix") and sys.base_prefix != sys.prefix
                )

                # 检测是否可用 uv（优先使用虚拟环境内的uv，其次PATH中的uv）
                from shutil import which as _which

                uv_executable: Optional[str] = None
                if sys.platform == "win32":
                    venv_uv = Path(sys.prefix) / "Scripts" / "uv.exe"
                else:
                    venv_uv = Path(sys.prefix) / "bin" / "uv"
                if venv_uv.exists():
                    uv_executable = str(venv_uv)
                else:
                    path_uv = _which("uv")
                    if path_uv:
                        uv_executable = path_uv

                # 更新命令
                package_spec = "jarvis-ai-assistant"
                if uv_executable:
                    cmd_list = [
                        uv_executable,
                        "pip",
                        "install",
                        "--upgrade",
                        package_spec,
                    ]
                    update_cmd = f"uv pip install --upgrade {package_spec}"
                else:
                    cmd_list = [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "--upgrade",
                        package_spec,
                    ]
                    update_cmd = (
                        f"{sys.executable} -m pip install --upgrade {package_spec}"
                    )

            # 自动尝试升级（失败时提供手动命令）
            try:
                PrettyOutput.auto_print("ℹ️ 正在自动更新 Jarvis，请稍候...")
                result = subprocess.run(
                    cmd_list,
                    capture_output=True,
                    timeout=600,
                )
                if result.returncode == 0:
                    # 更新检查日期，避免重复触发
                    last_check_file.write_text(today_str)
                    return True
                else:
                    err = (
                        decode_output(result.stderr)
                        or decode_output(result.stdout)
                        or ""
                    ).strip()
                    if err:
                        PrettyOutput.auto_print(
                            f"⚠️ 自动更新失败，错误信息（已截断）: {err[:500]}"
                        )
                    PrettyOutput.auto_print(f"ℹ️ 请手动执行以下命令更新: {update_cmd}")
            except Exception:
                PrettyOutput.auto_print("⚠️ 自动更新出现异常，已切换为手动更新方式。")
                PrettyOutput.auto_print(f"ℹ️ 请手动执行以下命令更新: {update_cmd}")

        # 更新检查日期
        last_check_file.write_text(today_str)

    except Exception:
        # 静默处理错误，不影响正常使用
        pass

    return False


# 大版本更新标记文件管理
_major_update_lock = threading.Lock()
_update_reboot_flag_path = None  # 延迟初始化


def _get_update_reboot_flag_path() -> Path:
    """获取更新重启标记文件路径

    返回:
        Path: 标记文件路径
    """
    global _update_reboot_flag_path
    if _update_reboot_flag_path is None:
        data_dir = Path(str(get_data_dir()))
        _update_reboot_flag_path = data_dir / "update_reboot_flag.txt"
    return _update_reboot_flag_path


def _has_update_reboot_flag() -> bool:
    """检查是否有等待重启的更新标记

    返回:
        bool: 如果有待重启的更新标记，返回True，否则返回False
    """
    flag_path = _get_update_reboot_flag_path()
    return flag_path.exists()


def _set_update_reboot_flag() -> None:
    """设置更新重启标记"""
    flag_path = _get_update_reboot_flag_path()
    try:
        flag_path.write_text("1")
    except IOError as e:
        PrettyOutput.auto_print(f"⚠️ 无法写入更新重启标记: {e}")


def _clear_update_reboot_flag() -> None:
    """清除更新重启标记"""
    flag_path = _get_update_reboot_flag_path()
    try:
        if flag_path.exists():
            flag_path.unlink()
    except (IOError, OSError) as e:
        PrettyOutput.auto_print(f"⚠️ 无法清除更新重启标记: {e}")


def _get_major_update_flag_path() -> Path:
    """获取大版本更新标记文件路径

    返回:
        Path: 标记文件路径
    """
    data_dir = Path(str(get_data_dir()))
    return data_dir / "major_update_pending.json"


def _has_major_update_pending() -> Optional[str]:
    """检查是否有待处理的大版本更新

    返回:
        Optional[str]: 如果有待处理的更新，返回远程版本号，否则返回None
    """
    flag_path = _get_major_update_flag_path()
    if not flag_path.exists():
        return None

    try:
        with _major_update_lock:
            with open(flag_path, "r") as f:
                data: Dict[str, Any] = json.load(f)
            remote_version = data.get("remote_version")
            if isinstance(remote_version, str):
                return remote_version
            return None
    except (json.JSONDecodeError, IOError, KeyError):
        # 标记文件损坏，删除它
        try:
            with _major_update_lock:
                flag_path.unlink()
        except (IOError, OSError):
            pass
        return None


def _set_major_update_pending(remote_version: str) -> None:
    """设置大版本更新标记

    参数:
        remote_version: 检测到的新版本号（如 v2.1.0）
    """
    flag_path = _get_major_update_flag_path()
    data = {
        "remote_version": remote_version,
        "detected_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        with _major_update_lock:
            with open(flag_path, "w") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
    except IOError as e:
        PrettyOutput.auto_print(f"⚠️ 无法写入大版本更新标记: {e}")


def _clear_major_update_flag() -> None:
    """清除大版本更新标记"""
    flag_path = _get_major_update_flag_path()
    try:
        with _major_update_lock:
            if flag_path.exists():
                flag_path.unlink()
    except (IOError, OSError) as e:
        PrettyOutput.auto_print(f"⚠️ 无法清除大版本更新标记: {e}")


def _check_jarvis_updates() -> bool:
    """检查并更新Jarvis本身（git仓库或pip包）

    返回:
        bool: 是否需要重启进程
    """
    # 非交互模式下跳过自动更新检查
    from jarvis.jarvis_utils.input import _is_non_interactive_for_current_agent

    if _is_non_interactive_for_current_agent():
        return False

    # 检查是否有等待重启的更新标记（小版本更新已完成）
    if _has_update_reboot_flag():
        # 自动重启应用更新
        _clear_update_reboot_flag()
        return True

    # 从当前文件目录向上查找包含 .git 的仓库根目录，修复原先只检查 src/jarvis 的问题
    try:
        script_path = Path(__file__).resolve()
        repo_root: Optional[Path] = None
        for d in [script_path.parent] + list(script_path.parents):
            if (d / ".git").exists():
                repo_root = d
                break
    except Exception:
        repo_root = None

    # 先检查是否是git源码安装（找到仓库根目录即认为是源码安装）
    if repo_root and (repo_root / ".git").exists():
        from jarvis.jarvis_utils.git_utils import check_and_update_git_repo

        # 执行后台更新检查（小版本会自动更新，大版本只写标记）
        updated = check_and_update_git_repo(str(repo_root))

        # 检查是否有待处理的大版本更新
        pending_version = _has_major_update_pending()
        if pending_version:
            PrettyOutput.auto_print(f"🎉 检测到等待的主版本升级: {pending_version}")

            PrettyOutput.auto_print("ℹ️ 正在执行主版本升级...")
            # 清除标记，执行实际更新
            _clear_major_update_flag()
            updated = check_and_update_git_repo(str(repo_root))

        return updated

    # 检查是否是pip/uv pip安装的版本
    return _check_pip_updates()


def _show_usage_stats(welcome_str: str) -> None:
    """显示Jarvis欢迎信息

    参数:
        welcome_str: 欢迎信息字符串
    """
    try:
        from rich.align import Align
        from rich.console import Group
        from rich.text import Text

        import os

        from jarvis.jarvis_utils.config import (
            get_cheap_model_name,
            get_cheap_platform_name,
            get_eval_model_name,
            get_eval_platform_name,
            get_jarvis_gitee_url,
            get_jarvis_github_url,
            get_normal_model_name,
            get_normal_platform_name,
            get_smart_model_name,
            get_smart_platform_name,
            is_eval_model_configured,
        )

        # 欢迎信息 Panel
        if welcome_str:
            jarvis_ascii_art_str = """
   ██╗ █████╗ ██████╗ ██╗   ██╗██╗███████╗
   ██║██╔══██╗██╔══██╗██║   ██║██║██╔════╝
   ██║███████║██████╔╝██║   ██║██║███████╗
██╗██║██╔══██║██╔══██╗╚██╗ ██╔╝██║╚════██║
╚████║██║  ██║██║  ██║ ╚████╔╝ ██║███████║
 ╚═══╝╚═╝  ╚═╝╚═╝  ╚═╝  ╚═══╝  ╚═╝╚══════╝"""

            # 获取模型信息和工作目录
            try:
                cheap_model = get_cheap_model_name()
                cheap_platform = get_cheap_platform_name()
                normal_model = get_normal_model_name()
                normal_platform = get_normal_platform_name()
                smart_model = get_smart_model_name()
                smart_platform = get_smart_platform_name()
                # 纵向逐行展示，避免横向拼接在窄终端下显示不全
                model_lines = [
                    f"💰 Cheap: {cheap_model}({cheap_platform})",
                    f"⭐ Normal: {normal_model}({normal_platform})",
                    f"🧠 Smart: {smart_model}({smart_platform})",
                ]
                # Eval 为选配，未配置时明确标注
                if is_eval_model_configured():
                    model_lines.append(
                        f"🧪 Eval: {get_eval_model_name()}({get_eval_platform_name()})"
                    )
                else:
                    model_lines.append("🧪 Eval: 未配置")
            except Exception:
                model_lines = [
                    "💰 Cheap: 未知",
                    "⭐ Normal: 未知",
                    "🧠 Smart: 未知",
                    "🧪 Eval: 未配置",
                ]

            work_dir = os.getcwd()
            work_dir_info = f"📁 工作目录: {work_dir}"

            # 获取仓库链接
            github_url = get_jarvis_github_url()
            gitee_url = get_jarvis_gitee_url()

            welcome_panel_content = Group(
                Align.center(Text(jarvis_ascii_art_str, style="bold blue")),
                Align.center(Text(welcome_str, style="bold")),
                "",  # for a blank line
                *[Align.center(Text(line, style="cyan")) for line in model_lines],
                Align.center(Text(work_dir_info, style="dim")),
                "",  # for a blank line
                Align.center(Text(f"🎯 v{__version__}", style="bold green")),
                "",  # for a blank line
                Align.center(
                    Text("🐙 GitHub: ", style="bold cyan")
                    + Text.from_markup(
                        f"[link={github_url}]{github_url}[/link]", style="cyan"
                    )
                ),
                Align.center(
                    Text("🎋 Gitee: ", style="bold cyan")
                    + Text.from_markup(
                        f"[link={gitee_url}]{gitee_url}[/link]", style="cyan"
                    )
                ),
            )

            PrettyOutput.print_welcome_panel(welcome_panel_content)
    except Exception:
        # 静默失败，不影响正常使用
        pass


def init_env(
    welcome_str: str = "",
    config_file: Optional[str] = None,
    llm_group: Optional[str] = None,
    auto_upgrade: bool = True,
) -> None:
    """初始化Jarvis环境

    参数:
        welcome_str: 欢迎信息字符串
        config_file: 配置文件路径，默认为None(使用~/.jarvis/config.yaml)
        llm_group: 模型组覆盖参数，用于显示用户指定的模型组
        auto_upgrade: 是否自动检查并升级Jarvis，默认为True
    """
    global _init_env_called

    # 防止重复调用
    if _init_env_called:
        return

    try:
        _init_env_called = True
    except Exception:
        # 如果设置失败（理论上不可能），继续执行
        pass

    # 0.1 修复代理环境变量：去除 socks:// 前缀
    # 某些应用不支持 socks:// 协议前缀，需要去除
    try:
        proxy_vars = [
            "http_proxy",
            "https_proxy",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "all_proxy",
        ]
        for var in proxy_vars:
            value = os.environ.get(var)
            if value and value.startswith("socks://"):
                # 去除 socks:// 前缀，保留地址部分
                os.environ[var] = value[8:]
    except Exception:
        # 静默失败，不影响正常使用
        pass

    # 0. 检查是否处于Jarvis打开的终端环境，避免嵌套
    try:
        if os.environ.get("terminal") == "1":
            PrettyOutput.auto_print(
                "⚠️ 检测到当前终端由 Jarvis 打开。再次启动可能导致嵌套。"
            )
            from jarvis.jarvis_utils.input import user_confirm

            if not user_confirm("是否仍要继续启动 Jarvis？", default=False):
                PrettyOutput.auto_print("ℹ️ 已取消启动以避免终端嵌套。")
                sys.exit(0)
    except Exception as e:
        save_exception(e, module="jarvis_utils.utils", function="init_env")
        pass

    # 1. 设置信号处理
    try:
        _setup_signal_handler()
    except Exception as e:
        save_exception(e, module="jarvis_utils.utils", function="init_env")
        pass

    # 2. 注入仓库内置依赖目录，确保后续命令和子进程可直接找到 bundled tools
    try:
        ensure_bundled_deps_in_path()
    except Exception as e:
        save_exception(e, module="jarvis_utils.utils", function="init_env")
        pass

    # 3. 设置配置文件
    global g_config_file
    g_config_file = config_file
    try:
        load_config()
        # 设置默认的GitHub和Gitee链接配置，让所有工具都能访问
        from jarvis.jarvis_utils.config import (
            GLOBAL_CONFIG_DATA,
            set_config,
        )

        if not GLOBAL_CONFIG_DATA.get("jarvis_github_url"):
            set_config(
                "jarvis_github_url", "https://github.com/skyfireitdiy/Jarvis.git"
            )
        if not GLOBAL_CONFIG_DATA.get("jarvis_gitee_url"):
            set_config("jarvis_gitee_url", "https://gitee.com/skyfireitdiy/Jarvis.git")
    except Exception:
        # 静默失败，不影响正常使用
        pass

    set_llm_group(llm_group)

    # 4. 显示历史统计数据（仅在显示欢迎信息时显示）
    # 使用延迟加载，避免阻塞初始化
    if welcome_str:
        try:
            # 在后台线程中显示统计，避免阻塞主流程
            def show_stats_async() -> None:
                try:
                    _show_usage_stats(welcome_str)
                except Exception as e:
                    save_exception(
                        e, module="jarvis_utils.utils", function="show_stats_async"
                    )
                    pass

            stats_thread = threading.Thread(target=show_stats_async, daemon=True)
            stats_thread.start()
        except Exception:
            # 静默失败，不影响正常使用
            pass

    # 5. 检查Jarvis更新（在后台线程中执行检查）
    if auto_upgrade:
        try:

            def check_updates_background() -> None:
                """在后台线程中检查更新，只负责标记，不涉及用户交互"""
                try:
                    # 从当前文件目录向上查找包含 .git 的仓库根目录
                    script_path = Path(__file__).resolve()
                    repo_root: Optional[Path] = None
                    for d in [script_path.parent] + list(script_path.parents):
                        if (d / ".git").exists():
                            repo_root = d
                            break

                    # 先检查是否是git源码安装
                    if repo_root and (repo_root / ".git").exists():
                        from jarvis.jarvis_utils.git_utils import (
                            check_and_update_git_repo_background,
                        )

                        check_and_update_git_repo_background(str(repo_root))
                except Exception:
                    # 静默失败，不影响正常使用
                    pass

            update_thread = threading.Thread(
                target=check_updates_background, daemon=True
            )
            update_thread.start()
        except Exception:
            # 静默失败，不影响正常使用
            pass

    # 5.1 检查更新标记（在主线程中执行，涉及用户交互）
    if auto_upgrade:
        try:
            should_restart = False

            # 检查是否有等待重启的更新标记（小版本更新已完成）
            if _has_update_reboot_flag():
                PrettyOutput.auto_print(
                    "✅ 检测到Jarvis已完成更新，正在重启以应用新版本..."
                )
                _clear_update_reboot_flag()
                should_restart = True
            # 检查是否有待处理的大版本更新
            pending_version = _has_major_update_pending()
            if pending_version:
                PrettyOutput.auto_print(f"🎉 检测到等待的主版本升级: {pending_version}")
                from jarvis.jarvis_utils.input import user_confirm

                PrettyOutput.auto_print("ℹ️ 正在执行主版本升级...")
                # 清除标记，执行实际更新
                _clear_major_update_flag()
                should_restart = _check_jarvis_updates()

            if should_restart:
                os.execv(sys.executable, [sys.executable] + sys.argv)
                sys.exit(0)
        except Exception:
            # 静默失败，不影响正常使用
            pass

    # 5.1 检查更新标记（在主线程中执行，涉及用户交互）
    if auto_upgrade:
        try:
            should_restart = False

            # 检查是否有等待重启的更新标记（小版本更新已完成）
            if _has_update_reboot_flag():
                PrettyOutput.auto_print(
                    "✅ 检测到Jarvis已完成更新，正在重启以应用新版本..."
                )
                _clear_update_reboot_flag()
                should_restart = True
            # 检查是否有待处理的大版本更新
            pending_version = _has_major_update_pending()
            if pending_version:
                PrettyOutput.auto_print(f"🎉 检测到等待的主版本升级: {pending_version}")
                PrettyOutput.auto_print("ℹ️ 正在执行主版本升级...")
                # 清除标记，执行实际更新
                _clear_major_update_flag()
                should_restart = _check_jarvis_updates()

            if should_restart:
                os.execv(sys.executable, [sys.executable] + sys.argv)
                sys.exit(0)
        except Exception:
            # 静默失败，不影响正常使用
            pass


def _interactive_config_setup(config_file_path: Path) -> None:
    """交互式配置引导

    直接调用 quick_config 模块进行快速配置。
    如果设置了环境变量 JARVIS_SKIP_INTERACTIVE_CONFIG，则跳过交互式配置。
    """
    import os

    # 检查是否跳过交互式配置（用于 CI/测试环境）
    if os.environ.get("JARVIS_SKIP_INTERACTIVE_CONFIG"):
        PrettyOutput.auto_print(
            "ℹ️ 已跳过交互式配置（JARVIS_SKIP_INTERACTIVE_CONFIG 已设置）"
        )
        return

    PrettyOutput.auto_print("ℹ️ 欢迎使用 Jarvis！正在启动快速配置程序...")

    try:
        # 导入 quick_config 模块
        # 由于 jqc (quick_config) 现在没有任何参数了，直接调用 quick_config.app()
        from jarvis.jarvis_utils import quick_config

        original_argv = sys.argv
        try:
            # 由于 quick_config 函数没有参数，不再传递 --output 参数
            sys.argv = ["quick-config"]
            quick_config.app()
        finally:
            sys.argv = original_argv

        sys.exit(0)
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 启动配置程序失败: {e}")
        sys.exit(1)


def load_config() -> None:
    config_file = g_config_file

    # 如果用户显式指定了配置文件，仍然只加载该文件（向后兼容）
    if config_file is not None:
        config_file_path = Path(config_file)
        if not config_file_path.exists():
            old_config_file = config_file_path.parent / "env"
            if old_config_file.exists():  # 旧的配置文件存在
                _read_old_config_file(old_config_file)
            else:
                _interactive_config_setup(config_file_path)
        else:
            _load_and_process_config(
                str(config_file_path.parent), str(config_file_path)
            )
    else:
        # 始终加载 ~/.jarvis/config.yaml 作为基础配置
        user_config_path = Path(os.path.expanduser("~/.jarvis/config.yaml"))
        config_files = []

        # 首先添加用户全局配置文件（如果存在）
        if user_config_path.exists():
            config_files.append(str(user_config_path))
        elif (user_config_path.parent / "env").exists():
            # 旧的配置文件存在
            _read_old_config_file(user_config_path.parent / "env")
            return
        else:
            # 用户配置文件不存在，自动创建默认配置文件
            PrettyOutput.auto_print("ℹ️  配置文件不存在，正在创建默认配置...")
            try:
                schema_path = str(
                    Path(__file__).parent.parent / "jarvis_data" / "config_schema.json"
                )
                user_config_path.parent.mkdir(parents=True, exist_ok=True)
                generate_default_config(schema_path, str(user_config_path))
                PrettyOutput.auto_print(f"✅ 已创建默认配置文件: {user_config_path}")
            except Exception as e:
                PrettyOutput.auto_print(f"❌ 创建默认配置文件失败: {e}")
                # 创建一个最小可用的空配置
                try:
                    user_config_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(user_config_path, "w", encoding="utf-8") as f:
                        f.write("# Jarvis 配置文件\n")
                    PrettyOutput.auto_print(f"✅ 已创建空配置文件: {user_config_path}")
                except Exception:
                    PrettyOutput.auto_print("❌ 无法创建配置文件")
                    return
            # 继续加载配置文件
            config_files.append(str(user_config_path))

        # 然后查找当前目录及其父目录中的项目配置文件
        project_config_files = _find_all_config_files(os.getcwd())

        # 将项目配置文件添加到列表中（项目配置会覆盖用户配置）
        config_files.extend(project_config_files)

        # 合并所有配置文件（后面的覆盖前面的）
        if len(config_files) == 1:
            # 只有用户配置文件，直接加载
            _load_and_process_config(
                str(user_config_path.parent), str(user_config_path)
            )
        else:
            # 有多个配置文件，合并配置（项目配置覆盖用户配置）
            content, merged_config = _merge_configs(config_files)
            # 使用最后一个配置文件作为主配置文件
            main_config_file = config_files[-1]
            main_config_dir = str(Path(main_config_file).parent)

            try:
                _ensure_schema_declaration(
                    main_config_dir, main_config_file, content, merged_config
                )
                # 缓存不含插件扩展点的基础配置（供插件变更后免重启重载）
                cache_base_config(merged_config, main_config_dir)
                # 加载并合并插件配置，传入配置文件所在目录用于解析相对路径
                merged_config = _load_plugin_configs(merged_config, main_config_dir)
                set_global_config_data(merged_config)
                _process_env_variables(merged_config)
            except Exception:
                from jarvis.jarvis_utils.input import user_confirm

                PrettyOutput.auto_print("❌ 加载配置文件失败")
                if user_confirm("配置文件格式错误，是否删除并重新配置？"):
                    try:
                        os.remove(main_config_file)
                        PrettyOutput.auto_print(
                            "✅ 已删除损坏的配置文件，请重启Jarvis以重新配置。"
                        )
                    except Exception:
                        PrettyOutput.auto_print("❌ 删除配置文件失败")
                sys.exit(1)


def _find_all_config_files(start_dir: str) -> List[str]:
    """从指定目录开始逐层向上查找所有 .jarvis/config.yaml 文件

    参数:
        start_dir: 起始目录路径

    返回:
        List[str]: 按从上层到下层顺序排列的配置文件路径列表
    """
    config_files = []
    current_dir = Path(start_dir).resolve()
    root_dir = Path("/").resolve()
    max_levels = 20  # 最多向上查找20层，防止无限循环
    level = 0

    while current_dir != root_dir and level < max_levels:
        config_path = current_dir / ".jarvis" / "config.yaml"
        if config_path.exists():
            config_files.append(str(config_path))
        current_dir = current_dir.parent
        level += 1

    # 检查根目录
    config_path = root_dir / ".jarvis" / "config.yaml"
    if config_path.exists():
        config_files.append(str(config_path))

    # 反转列表，使得上层配置在前，下层配置在后
    config_files.reverse()
    return config_files


def _merge_configs(config_files: List[str]) -> Tuple[str, Dict[str, Any]]:
    """按顺序加载多个配置文件并合并（底层覆盖上层）

    参数:
        config_files: 配置文件路径列表（从上层到下层）

    返回:
        Tuple[str, dict]: (最后一个配置文件的原始内容, 合并后的配置字典)
    """
    merged_config = {}
    last_content = ""

    for config_file in config_files:
        content, config_data = _load_config_file(config_file)
        if isinstance(config_data, dict):
            merged_config.update(config_data)
        last_content = content  # 保存最后一个配置文件的内容

    return last_content, merged_config


def _load_config_file(config_file: str) -> Tuple[str, Dict[str, Any]]:
    """读取并解析YAML格式的配置文件

    参数:
        config_file: 配置文件路径

    返回:
        Tuple[str, dict]: (文件原始内容, 解析后的配置字典)
    """
    content = read_text_file(config_file)
    # 渲染jinja2模板变量（如 {{current_dir}}、{{config_file_dir}} 等）
    from jarvis.jarvis_utils.template_utils import render_main_config_template

    config_file_dir = str(Path(config_file).parent)
    rendered_content = render_main_config_template(content, config_file_dir)
    config_data = yaml.safe_load(rendered_content) or {}
    return content, config_data


def _ensure_schema_declaration(
    jarvis_dir: str, config_file: str, content: str, config_data: Dict[str, Any]
) -> None:
    """确保配置文件包含schema声明

    参数:
        jarvis_dir: Jarvis数据目录路径
        config_file: 配置文件路径
        content: 配置文件原始内容
        config_data: 解析后的配置字典
    """
    if (
        isinstance(config_data, dict)
        and "# yaml-language-server: $schema=" not in content
    ):
        schema_path = Path(
            os.path.relpath(
                Path(__file__).parent.parent / "jarvis_data" / "config_schema.json",
                start=jarvis_dir,
            )
        )
        with open(config_file, "w", encoding=get_default_encoding()) as f:
            f.write(f"# yaml-language-server: $schema={schema_path}\n")
            f.write(content)


def _process_env_variables(config_data: Dict[str, Any]) -> None:
    """处理配置中的环境变量

    参数:
        config_data: 解析后的配置字典
    """
    if "ENV" in config_data and isinstance(config_data["ENV"], dict):
        os.environ.update(
            {str(k): str(v) for k, v in config_data["ENV"].items() if v is not None}
        )


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """深度合并两个字典

    参数:
        base: 基础字典（低优先级）
        override: 覆盖字典（高优先级）

    返回:
        Dict[str, Any]: 合并后的字典

    特点:
        - 对于嵌套字典，进行递归合并
        - 对于列表，进行追加（extend）
        - 对于其他类型，override覆盖base
        - 不会修改原始字典，返回新字典（使用deepcopy）
    """
    import copy

    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result:
            if isinstance(result[key], dict) and isinstance(value, dict):
                # 两个都是字典，递归合并
                result[key] = _deep_merge(result[key], value)
            elif isinstance(result[key], list) and isinstance(value, list):
                # 追加合并：override列表在前，base列表在后
                # 在最终合并时项目列表在前、插件列表在后；在插件间合并时后加载的插件列表在前
                result[key] = copy.deepcopy(value) + result[key]
            else:
                # 其他类型，直接覆盖
                result[key] = (
                    copy.deepcopy(value) if isinstance(value, (dict, list)) else value
                )
        else:
            # 新键，直接添加
            result[key] = (
                copy.deepcopy(value) if isinstance(value, (dict, list)) else value
            )
    return result


# 插件扩展点字段白名单：这些字段会被合并进全局配置供 getter 消费
# （get_tool_load_dirs/get_rules_load_dirs/get_agent_definition_dirs/
#  get_plugin_orchestrations/get_roles_dirs/get_builtin_input_handler_dirs/
#  get_replace_map 等）。
# 其余字段视为插件私有配置，隔离到 plugin_configs 单独配置项，避免污染全局配置、
# 避免多个插件同名私有字段互相覆盖。
#
# 唯一事实来源：jarvis_utils/plugin_extensions.py 的 EXTENSIONS 声明表。
# 新增扩展点只需在声明表加一条，此处自动派生（Issue #384）。
# （_PLUGIN_EXTENSION_FIELDS / _PLUGIN_EXTENSION_FIELD_API_VERSION 已在文件顶部
#   从 jarvis.jarvis_utils.plugin_extensions 导入，此处保留说明。）

# 全局配置中存放插件私有配置的单独配置项键名
PLUGIN_CONFIGS_KEY = "plugin_configs"

# 插件 hook 类扩展点字段：这些字段是「运行时回调/事件」类扩展点，随 Agent
# 启动被自动扫描注册（input_handler / 事件回调 / 工具调用前后回调 / summary /
# 脱敏器等）。当插件声明 auto_load=false 时，这些字段不合并进全局配置（不自动
# 加载），而是保留在私有配置 plugin_configs.<name> 中，供用户通过
# '<plugin:插件名>' 标记在 input_handler 中手动加载。
#
# 按管理员「全都纳入」要求，所有扩展点字段都纳入 auto_load 控制，故此处直接
# 复用 _PLUGIN_EXTENSION_FIELDS 全集。区分进程语义：
# - agent 进程（jglobals.is_gateway=False）：auto_load=false 插件的这些字段
#   不自动加载，需通过 '<plugin:插件名>' 手动加载；
# - gateway 进程（jglobals.is_gateway=True）：始终全部加载，不受 auto_load 影响。
_PLUGIN_HOOK_FIELDS = frozenset(_PLUGIN_EXTENSION_FIELDS)

# Jarvis 当前支持的插件接口版本（向后兼容机制）。
# 插件 config.yaml 可声明 api_version 表示其依赖的接口协议版本；
# 未声明时按 "1.0" 处理（旧插件无需改动，天然向后兼容）。
# 接口演进策略：新增扩展点字段可选、旧字段保留、废弃字段标记（见
# _DEPRECATED_PLUGIN_FIELDS），不兼容时降级警告而非拒绝加载。
PLUGIN_API_VERSION = "1.0"

# 已废弃的插件扩展点字段：加载时打印 deprecation 警告，通知插件开发者迁移。
# 未来废弃某字段时将其加入此集合，字段本身仍保留在 _PLUGIN_EXTENSION_FIELDS
# 以维持向后兼容（旧插件仍可加载），仅提示开发者尽快迁移。
_DEPRECATED_PLUGIN_FIELDS = frozenset()

# 插件扩展点字段引入的接口版本映射（字段 -> 首次引入的 api_version）。
# 用于兼容性诊断与废弃流程追踪。
#
# 由 jarvis_utils/plugin_extensions.py 的 EXTENSIONS 声明表派生（Issue #384）：
# 新增扩展点只需在声明表登记 api_version，此处自动同步，不再手工维护。


def _is_api_version_compatible(plugin_api_version: str) -> bool:
    """判断插件声明的接口版本与当前 Jarvis 支持的接口版本是否兼容。

    兼容策略：以主版本号（major）判断。插件声明的 major 不大于当前支持的
    major 即视为兼容（向后兼容：旧插件在新 Jarvis 上可运行）；插件声明更高
    major 视为不兼容（可能依赖未来接口能力），降级警告而非拒绝加载。

    参数:
        plugin_api_version: 插件 config.yaml 声明的 api_version（如 "1.0"/"2.1"）

    返回:
        bool: 是否兼容
    """
    try:
        plugin_major = int(str(plugin_api_version).split(".")[0])
    except (ValueError, IndexError):
        # 无法解析的版本号视为兼容（不阻断加载），仅提示
        return True
    current_major = int(str(PLUGIN_API_VERSION).split(".")[0])
    return plugin_major <= current_major


# 基础配置缓存（不含插件扩展点），供插件安装/升级/卸载后免重启重载配置使用。
# 由 cache_base_config 在 load_config 时写入；reload_plugin_configs 基于它
# 重新合并插件扩展点并更新全局配置，使新插件立即生效（Issue #234）。
_base_config_cache: Dict[str, Any] = {}
_base_config_dir: Optional[str] = None
# 保护基础配置缓存与全局配置更新的并发安全（clear+update 非原子）
_plugin_reload_lock = threading.Lock()


def _disabled_plugins_file() -> Path:
    """返回插件禁用状态文件路径（<data_dir>/disabled_plugins.json）。"""
    return Path(get_data_dir()) / "disabled_plugins.json"


def get_disabled_plugins() -> set:
    """读取插件禁用状态集合（按插件 ID）。

    返回:
        set[str]: 被禁用插件的 ID 集合。文件不存在或解析失败时返回空集合
        （解析失败打印告警并降级为空，避免一个损坏文件导致所有插件无法加载）。
    """
    try:
        path = _disabled_plugins_file()
        if not path.exists():
            return set()
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return {str(item).strip() for item in data if str(item).strip()}
        if isinstance(data, dict):
            # 兼容旧格式：{插件名: bool} 或 {插件名: 时间戳}
            return {str(k).strip() for k, v in data.items() if v}
    except Exception:
        PrettyOutput.auto_print(
            f"⚠️  读取插件禁用状态失败（已降级为全部启用）: {_disabled_plugins_file()}"
        )
    return set()


def _save_disabled_plugins(disabled: set) -> bool:
    """原子写入插件禁用状态集合。

    先写临时文件再 rename 覆盖，避免进程中断导致文件损坏。

    参数:
        disabled: 被禁用插件的 ID 集合

    返回:
        bool: 写入成功返回 True，失败返回 False
    """
    try:
        path = _disabled_plugins_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(sorted(disabled), f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 写入插件禁用状态失败: {e}")
        return False


def is_plugin_disabled(plugin_id: str) -> bool:
    """判断插件 ID 是否在禁用集合中。"""
    return str(plugin_id).strip() in get_disabled_plugins()


def set_plugin_disabled(plugin_id: str, disabled: bool) -> bool:
    """设置插件禁用状态（按插件 ID）。

    参数:
        plugin_id: 插件唯一标识（config.yaml 的 id 字段，回退 name，再回退目录名）
        disabled: True 表示禁用，False 表示启用

    返回:
        bool: 设置成功返回 True，失败返回 False
    """
    plugin_id = str(plugin_id).strip()
    if not plugin_id:
        return False
    disabled_set = get_disabled_plugins()
    if disabled:
        disabled_set.add(plugin_id)
    else:
        disabled_set.discard(plugin_id)
    return _save_disabled_plugins(disabled_set)


def cache_base_config(
    config_data: Dict[str, Any], config_file_dir: Optional[str] = None
) -> None:
    """缓存不含插件扩展点的基础配置（供插件变更后免重启重载）。

    在 load_config 合并插件扩展点之前调用，保存基础配置副本与配置文件目录，
    供 reload_plugin_configs 重载时使用。

    参数:
        config_data: 合并插件扩展点之前的基础配置字典
        config_file_dir: 配置文件所在目录（用于重载时解析相对路径）
    """
    import copy

    global _base_config_cache, _base_config_dir
    with _plugin_reload_lock:
        _base_config_cache = copy.deepcopy(config_data)
        _base_config_dir = config_file_dir


def reload_plugin_configs() -> bool:
    """插件变更后免重启重载配置（Issue #234）。

    重新扫描 plugins 目录（含内置与外部插件），把各插件扩展点重新合并进
    全局配置并更新 GLOBAL_CONFIG_DATA，使新安装/升级的插件配置声明立即生效，
    无需重启网关进程。

    返回:
        bool: 重载成功返回 True；尚未加载过配置（无基础配置缓存）时返回 False。
    """
    import copy

    global _base_config_cache, _base_config_dir
    with _plugin_reload_lock:
        if not _base_config_cache:
            return False
        try:
            merged = _load_plugin_configs(
                copy.deepcopy(_base_config_cache), _base_config_dir
            )
            set_global_config_data(merged)
            # 插件声明的 ENV 扩展点需在重载后重新注入环境变量
            _process_env_variables(merged)
            return True
        except Exception as e:
            PrettyOutput.auto_print(f"❌ 重载插件配置失败: {e}")
            return False


def _normalize_scope_list(value: Any) -> Optional[set]:
    """把 effective_scope 中的节点/角色声明规范化为 set。

    支持字符串（如 "master"）或列表（如 ["master", "child"]）；None/空值
    返回 None 表示「未限定该维度」（即该维度全部生效）。

    参数:
        value: effective_scope.nodes / effective_scope.roles 的原始值

    返回:
        Optional[set]: 规范化后的字符串集合；未声明时返回 None
    """
    if value is None:
        return None
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        return None
    normalized = {str(item).strip().lower() for item in items if str(item).strip()}
    return normalized or None


def _plugin_scope_match(plugin_config: Dict[str, Any]) -> bool:
    """判断插件在当前进程（节点模式 + 角色）下是否应生效。

    读取插件 config.yaml 声明的 effective_scope：
    - effective_scope 未声明时全部生效（向后兼容）；
    - effective_scope.nodes 声明了节点列表时，仅当当前 node_mode 在其中才生效；
    - effective_scope.roles 声明了角色列表时，仅当当前 agent_role 在其中才生效；
    - 两个维度同时限定，须同时满足才生效。

    参数:
        plugin_config: 解析后的插件 config 字典

    返回:
        bool: 当前进程下该插件是否生效
    """
    from jarvis.jarvis_utils.globals import agent_role as _agent_role
    from jarvis.jarvis_utils.globals import node_mode as _node_mode

    scope = plugin_config.get("effective_scope")
    if not isinstance(scope, dict):
        return True
    nodes = _normalize_scope_list(scope.get("nodes"))
    roles = _normalize_scope_list(scope.get("roles"))
    if nodes is not None and str(_node_mode).strip().lower() not in nodes:
        return False
    if roles is not None and str(_agent_role).strip().lower() not in roles:
        return False
    return True


def _load_plugin_configs(
    merged_config: Dict[str, Any], config_file_dir: Optional[str] = None
) -> Dict[str, Any]:
    """加载并合并插件配置

    参数:
        merged_config: 已合并的主配置字典（项目配置）
        config_file_dir: 配置文件所在目录，用于解析相对路径。默认为当前工作目录。

    返回:
        Dict[str, Any]: 合并插件配置后的配置字典

    优先级:
        项目配置 > 插件配置 > 用户全局配置
        即：merged_config（项目配置）会覆盖 plugin_config（插件配置）
    """
    from jarvis.jarvis_utils.output import PrettyOutput
    from jarvis.jarvis_utils.config import get_data_dir

    # 自动发现 plugins 目录下的子目录（可通过环境变量 JARVIS_DISABLE_AUTO_DISCOVER 禁用）
    auto_discovered_dirs = []
    if not os.environ.get("JARVIS_DISABLE_AUTO_DISCOVER"):
        # 内置插件：直接从源码内置目录 builtin/plugins/ 加载（不复制）
        try:
            from jarvis.jarvis_utils.template_utils import _get_builtin_dir

            builtin_dir = _get_builtin_dir()
            if builtin_dir is not None:
                builtin_plugins_dir = builtin_dir / "plugins"
                if builtin_plugins_dir.exists() and builtin_plugins_dir.is_dir():
                    for item in sorted(builtin_plugins_dir.iterdir()):
                        if item.is_dir() and (item / "config.yaml").exists():
                            auto_discovered_dirs.append(str(item))
        except Exception:
            pass

        # 外部插件：从数据目录 plugins/ 加载
        data_dir = Path(get_data_dir())
        plugins_dir = data_dir / "plugins"
        if plugins_dir.exists() and plugins_dir.is_dir():
            for item in sorted(plugins_dir.iterdir()):  # 使用字典序保证顺序一致
                if item.is_dir() and (item / "config.yaml").exists():
                    auto_discovered_dirs.append(str(item))

    # 从配置中读取插件目录列表
    plugin_dirs = merged_config.get("plugin_dirs", [])

    # 合并自动发现和配置指定的插件目录（配置指定的在前）
    if isinstance(plugin_dirs, list):
        all_plugin_dirs = plugin_dirs + auto_discovered_dirs
    else:
        all_plugin_dirs = auto_discovered_dirs

    if not all_plugin_dirs:
        return merged_config

    # 确定相对路径的基准目录
    base_dir = Path(config_file_dir) if config_file_dir else Path(os.getcwd())

    # 先收集所有插件配置，按顺序合并（后加载的覆盖前面的）
    combined_plugin_config: Dict[str, Any] = {}
    # 收集各插件私有配置（非扩展点字段），按插件名隔离，避免互相覆盖
    plugin_configs: Dict[str, Any] = {}

    # 遍历每个插件目录，加载配置
    for plugin_dir in all_plugin_dirs:
        if not isinstance(plugin_dir, str):
            PrettyOutput.auto_print(
                f"⚠️  plugin_dirs 中的元素不是字符串类型: {plugin_dir}"
            )
            continue

        # 支持相对路径和绝对路径
        plugin_path = Path(plugin_dir)
        if not plugin_path.is_absolute():
            # 相对路径，相对于配置文件所在目录
            plugin_path = base_dir / plugin_path

        # 检查插件目录是否存在
        if not plugin_path.exists():
            PrettyOutput.auto_print(f"⚠️  插件目录不存在: {plugin_path}")
            continue

        # 检查config.yaml文件是否存在
        plugin_config_file = plugin_path / "config.yaml"
        if not plugin_config_file.exists():
            PrettyOutput.auto_print(f"⚠️  插件目录中缺少 config.yaml: {plugin_path}")
            continue

        try:
            # 读取插件配置文件原始内容
            with open(plugin_config_file, "r", encoding="utf-8") as f:
                config_content = f.read()

            # 渲染模板变量（如 {{plugin_dir}}）
            from jarvis.jarvis_utils.template_utils import render_plugin_config_template

            rendered_content = render_plugin_config_template(
                config_content, str(plugin_path)
            )

            # 解析YAML
            import yaml

            plugin_config = yaml.safe_load(rendered_content)

            if isinstance(plugin_config, dict):
                # 插件唯一标识：优先 config.yaml 的 id 字段，回退 name，再回退目录名。
                # 禁用状态按此 ID 判断（目录名可能重复，ID 才是唯一标识）。
                plugin_id = str(
                    plugin_config.get("id")
                    or plugin_config.get("name")
                    or plugin_path.name
                ).strip()
                plugin_disabled = is_plugin_disabled(plugin_id)
                # 禁用状态是用户显式配置的预期结果，不必每次启动都打印提示；
                # 仅在下方真正跳过扩展点注册时静默处理（保留私有配置）。
                # 生效范围过滤：插件可声明 effective_scope（nodes/roles）限定自身
                # 在哪些节点、哪些角色下生效；未声明时全部生效（向后兼容）。
                # 不匹配时完全跳过该插件（不合并扩展点、不登记 PluginRegistry、
                # 不保留私有配置），保证所有加载途径（自动+手动）均不生效。
                if not _plugin_scope_match(plugin_config):
                    from jarvis.jarvis_utils import globals as _jglobals

                    PrettyOutput.auto_print(
                        f"⚠️  插件 {plugin_id} ({plugin_path}) 声明 effective_scope，"
                        f"不适用于当前进程（node={_jglobals.node_mode}, "
                        f"role={_jglobals.agent_role}），跳过加载"
                    )
                    continue
                # 兼容性检查：读取插件声明的接口版本 api_version（默认 "1.0"）
                plugin_api_version = str(plugin_config.get("api_version", "1.0"))
                if not _is_api_version_compatible(plugin_api_version):
                    PrettyOutput.auto_print(
                        f"⚠️  插件 {plugin_path.name} 声明接口版本 {plugin_api_version}，"
                        f"当前 Jarvis 支持 {PLUGIN_API_VERSION}，可能无法完全兼容，已降级加载"
                    )
                # 废弃字段警告：通知插件开发者迁移
                deprecated_used = [
                    k for k in plugin_config if k in _DEPRECATED_PLUGIN_FIELDS
                ]
                if deprecated_used:
                    PrettyOutput.auto_print(
                        f"⚠️  插件 {plugin_path.name} 使用了已废弃字段: "
                        f"{', '.join(sorted(deprecated_used))}，请尽快迁移"
                    )
                # 若插件声明了应用于 code_agent，登记到 PluginRegistry（供 code_agent 构建工具列表）
                if not plugin_disabled and plugin_config.get("code_agent_tools"):
                    from jarvis.jarvis_tools.plugin_registry import PluginRegistry

                    PluginRegistry.instance().set_plugin_code_agent_tools(
                        plugin_path.name, True
                    )
                # 若插件声明了自定义审计事件类型，登记到 PluginRegistry（供卸载时
                # 精确撤销）。audit.event_types 会被合并进全局配置丢失来源，
                # 因此必须在解析插件 config 时按插件名登记来源（可逆效应）。
                _audit_config = plugin_config.get("audit") or {}
                if not plugin_disabled and isinstance(_audit_config, dict):
                    _audit_event_types = _audit_config.get("event_types") or []
                    if _audit_event_types:
                        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

                        PluginRegistry.instance().register_audit_event_types(
                            plugin_path.name, _audit_event_types
                        )
                # 若插件声明了自定义 Agent 类型，登记到 PluginRegistry（供卸载时
                # 精确撤销）。agent_types 会被合并进全局配置丢失来源，因此必须
                # 在解析插件 config 时按插件名登记来源（可逆效应）。
                _agent_types = plugin_config.get("agent_types") or []
                if not plugin_disabled and _agent_types:
                    from jarvis.jarvis_tools.plugin_registry import PluginRegistry

                    PluginRegistry.instance().register_agent_types(
                        plugin_path.name, _agent_types
                    )
                # 若插件声明了网关路由/中间件，登记到 PluginRegistry（供卸载时
                # 精确撤销）。gateway 会被合并进全局配置丢失来源，因此必须在
                # 解析插件 config 时按插件名登记来源（可逆效应）。
                _gateway_config = plugin_config.get("gateway") or {}
                if not plugin_disabled and isinstance(_gateway_config, dict):
                    _gateway_routes = _gateway_config.get("routes") or []
                    if _gateway_routes:
                        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

                        PluginRegistry.instance().register_gateway_routes(
                            plugin_path.name, _gateway_routes
                        )
                    _gateway_middleware = _gateway_config.get("middleware") or []
                    if _gateway_middleware:
                        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

                        PluginRegistry.instance().register_gateway_middleware(
                            plugin_path.name, _gateway_middleware
                        )
                # 拆分扩展点字段与私有字段：
                # - 扩展点字段（白名单）合并进全局配置，供 getter 消费
                # - 其余字段视为插件私有配置，按插件名隔离到 plugin_configs，
                #   避免污染全局配置顶层、避免多个插件同名私有字段互相覆盖
                # - auto_load=false 时，hook 类扩展点字段（含规则）不合并进全局
                #   配置（不自动加载），保留在私有配置中供 '<plugin:插件名>'
                #   手动加载。
                # - 手动加载仅对 agent 进程生效：gateway 进程（jglobals.is_gateway）
                #   始终加载插件的全部扩展点，不受 auto_load 影响。
                from jarvis.jarvis_utils.globals import is_gateway as _is_gateway

                plugin_auto_load = bool(plugin_config.get("auto_load", True))
                extension_config: Dict[str, Any] = {}
                private_config: Dict[str, Any] = {}
                for key, value in plugin_config.items():
                    if key in _PLUGIN_EXTENSION_FIELDS:
                        if (
                            not _is_gateway
                            and not plugin_auto_load
                            and key in _PLUGIN_HOOK_FIELDS
                        ):
                            # 非自动加载插件（agent 进程）：hook 类字段不合并进
                            # 全局配置，保留在私有配置供手动加载
                            # （{{plugin_dir}} 已渲染为绝对路径）
                            private_config[key] = value
                        else:
                            # 插件扩展点字段（含 mcp）直接合并进全局配置，供 getter 消费
                            extension_config[key] = value
                    else:
                        private_config[key] = value
                # 合并扩展点配置：后加载的插件覆盖前面的。
                # 禁用插件不合并扩展点（不注册工具/规则/MCP/LSP/事件回调等），
                # 但仍保留私有配置，供 get_plugin_config 读取。
                if not plugin_disabled and extension_config:
                    combined_plugin_config = _deep_merge(
                        combined_plugin_config, extension_config
                    )
                # 收集插件私有配置（按插件名隔离）
                if private_config:
                    plugin_configs[plugin_path.name] = private_config
            else:
                PrettyOutput.auto_print(
                    f"⚠️  插件配置文件格式错误: {plugin_config_file}"
                )
        except Exception as e:
            PrettyOutput.auto_print(f"❌ 加载插件配置失败 {plugin_path}: {e}")

    # 将各插件私有配置聚合到单独配置项，再合并进全局配置
    if plugin_configs:
        combined_plugin_config[PLUGIN_CONFIGS_KEY] = plugin_configs

    # 最后将项目配置与合并后的插件配置合并（项目配置优先）
    if combined_plugin_config:
        merged_config = _deep_merge(combined_plugin_config, merged_config)

    return merged_config


def _load_and_process_config(jarvis_dir: str, config_file: str) -> None:
    """加载并处理配置文件
    功能：
    1. 读取配置文件
    2. 确保schema声明存在
    3. 保存配置到全局变量
    4. 处理环境变量

    参数:
        jarvis_dir: Jarvis数据目录路径
        config_file: 配置文件路径
    """
    from jarvis.jarvis_utils.input import user_confirm

    try:
        content, config_data = _load_config_file(config_file)
        _ensure_schema_declaration(jarvis_dir, config_file, content, config_data)
        # 缓存不含插件扩展点的基础配置（供插件变更后免重启重载）
        config_file_dir = str(Path(config_file).parent)
        cache_base_config(config_data, config_file_dir)
        # 加载并合并插件配置，传入配置文件所在目录用于解析相对路径
        config_data = _load_plugin_configs(config_data, config_file_dir)
        set_global_config_data(config_data)
        _process_env_variables(config_data)
    except Exception:
        PrettyOutput.auto_print("❌ 加载配置文件失败")
        if user_confirm("配置文件格式错误，是否删除并重新配置？"):
            try:
                os.remove(config_file)
                PrettyOutput.auto_print(
                    "✅ 已删除损坏的配置文件，请重启Jarvis以重新配置。"
                )
            except Exception:
                PrettyOutput.auto_print("❌ 删除配置文件失败")
        sys.exit(1)


def generate_default_config(schema_path: str, output_path: str) -> None:
    """从schema文件生成默认的YAML格式配置文件

    功能：
    1. 从schema文件读取配置结构
    2. 根据schema中的default值生成默认配置
    3. 自动添加schema声明
    4. 处理嵌套的schema结构
    5. 保留注释和格式

    参数:
        schema_path: schema文件路径
        output_path: 生成的配置文件路径
    """
    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)

    def _generate_from_schema(schema_dict: Dict[str, Any]) -> Dict[str, Any]:
        config = {}
        if "properties" in schema_dict:
            for key, value in schema_dict["properties"].items():
                if "default" in value:
                    config[key] = value["default"]
                elif "properties" in value:  # 处理嵌套对象
                    config[key] = _generate_from_schema(value)
                elif value.get("type") == "array":  # 处理列表类型
                    config[key] = []
        return config

    default_config = _generate_from_schema(schema)

    content = f"# yaml-language-server: $schema={schema_path}\n"
    content += yaml.dump(default_config, allow_unicode=True, sort_keys=False)

    with open(output_path, "w", encoding=get_default_encoding()) as f:
        f.write(content)


def _load_default_config_from_schema() -> Dict[str, Any]:
    """从 schema 生成默认配置字典，用于对比并剔除等于默认值的键"""
    try:
        schema_path = (
            Path(__file__).parent.parent / "jarvis_data" / "config_schema.json"
        )
        if not schema_path.exists():
            return {}
        with open(schema_path, "r", encoding="utf-8") as f:
            schema = json.load(f)

        def _generate_from_schema(schema_dict: Dict[str, Any]) -> Dict[str, Any]:
            cfg: Dict[str, Any] = {}
            if isinstance(schema_dict, dict) and "properties" in schema_dict:
                for key, value in schema_dict["properties"].items():
                    if "default" in value:
                        cfg[key] = value["default"]
                    elif value.get("type") == "array":
                        cfg[key] = []
                    elif "properties" in value:
                        cfg[key] = _generate_from_schema(value)
            return cfg

        return _generate_from_schema(schema)
    except Exception:
        return {}


def _prune_defaults_with_schema(config_data: Dict[str, Any]) -> bool:
    """
    删除与 schema 默认值一致的配置项，返回是否发生了变更
    仅处理 schema 中定义的键，未在 schema 中的键不会被修改
    """
    defaults = _load_default_config_from_schema()
    if not defaults or not isinstance(config_data, dict):
        return False

    changed = False

    def _prune_node(node: Dict[str, Any], default_node: Dict[str, Any]) -> None:
        nonlocal changed
        for key in list(node.keys()):
            if key in default_node:
                dv = default_node[key]
                v = node[key]
                if isinstance(dv, dict) and isinstance(v, dict):
                    _prune_node(v, dv)
                    if not v:
                        del node[key]
                        changed = True
                elif isinstance(dv, list) and isinstance(v, list):
                    if v == dv:
                        del node[key]
                        changed = True
                else:
                    if v == dv:
                        del node[key]
                        changed = True

    _prune_node(config_data, defaults)
    return changed


def _read_old_config_file(config_file: Union[str, Path]) -> None:
    """读取并解析旧格式的env配置文件

    功能：
    1. 解析键值对格式的旧配置文件
    2. 支持多行值的处理
    3. 自动去除值的引号和空格
    4. 将配置数据保存到全局变量
    5. 设置环境变量并显示迁移警告

    参数:
        config_file: 旧格式配置文件路径
    """
    config_data = {}
    current_key = None
    current_value = []
    content = read_text_file(str(config_file), errors="ignore")
    for line in content.splitlines():
        line = line.rstrip()
        if not line or line.startswith(("#", ";")):
            continue
        if "=" in line and not line.startswith((" ", "\t")):
            # 处理之前收集的多行值
            if current_key is not None:
                processed_value = "\n".join(current_value).strip().strip("'").strip('"')
                # 将字符串"true"/"false"转换为bool类型
                if processed_value.lower() == "true":
                    final_value = True
                elif processed_value.lower() == "false":
                    final_value = False
                else:
                    final_value = processed_value  # type: ignore[assignment]
                config_data[current_key] = final_value
                current_value = []
                # 解析新的键值对
            key_part, value_part = line.split("=", 1)
            current_key = key_part.strip()
            current_value.append(value_part.strip())
        elif current_key is not None:
            # 多行值的后续行
            current_value.append(line.strip())
    # 处理最后一个键值对
    if current_key is not None:
        processed_value = "\n".join(current_value).strip().strip("'").strip('"')
        # 将字符串"true"/"false"转换为bool类型
        if processed_value.lower() == "true":
            final_value = True
        elif processed_value.lower() == "false":
            final_value = False
        else:
            final_value = processed_value  # type: ignore[assignment]
        config_data[current_key] = final_value
    os.environ.update({str(k): str(v) for k, v in config_data.items() if v is not None})
    set_global_config_data(config_data)
    PrettyOutput.auto_print(
        "⚠️ 检测到旧格式配置文件，旧格式以后将不再支持，请尽快迁移到新格式"
    )


# 线程本地存储，用于共享重试计数器
_retry_context = threading.local()

# 独立的线程本地存储，用于 while_success 的重试计数器
_retry_context_success = threading.local()

# 独立的线程本地存储，用于 while_true 的重试计数器
_retry_context_true = threading.local()


def _get_retry_count() -> int:
    """获取当前线程的重试计数（已废弃，保留向后兼容）"""
    if not hasattr(_retry_context, "count"):
        _retry_context.count = 0
    return int(_retry_context.count)


def _increment_retry_count() -> int:
    """增加重试计数并返回新的计数值（已废弃，保留向后兼容）"""
    if not hasattr(_retry_context, "count"):
        _retry_context.count = 0
    _retry_context.count += 1
    return int(_retry_context.count)


def _reset_retry_count() -> None:
    """重置重试计数（已废弃，保留向后兼容）"""
    _retry_context.count = 0


# while_success 专用的计数器函数
def _get_retry_count_success() -> int:
    """获取当前线程的 while_success 重试计数"""
    if not hasattr(_retry_context_success, "count"):
        _retry_context_success.count = 0
    return int(_retry_context_success.count)


def _increment_retry_count_success() -> int:
    """增加 while_success 重试计数并返回新的计数值"""
    if not hasattr(_retry_context_success, "count"):
        _retry_context_success.count = 0
    _retry_context_success.count += 1
    return int(_retry_context_success.count)


def _reset_retry_count_success() -> None:
    """重置 while_success 重试计数"""
    _retry_context_success.count = 0


# while_true 专用的计数器函数
def _get_retry_count_true() -> int:
    """获取当前线程的 while_true 重试计数"""
    if not hasattr(_retry_context_true, "count"):
        _retry_context_true.count = 0
    return int(_retry_context_true.count)


def _increment_retry_count_true() -> int:
    """增加 while_true 重试计数并返回新的计数值"""
    if not hasattr(_retry_context_true, "count"):
        _retry_context_true.count = 0
    _retry_context_true.count += 1
    return int(_retry_context_true.count)


def _reset_retry_count_true() -> None:
    """重置 while_true 重试计数"""
    _retry_context_true.count = 0


def while_success(
    func: Callable[[], Any], retry_policy: Optional[Dict[str, Any]] = None
) -> Any:
    """循环执行函数直到成功（累计日志后统一打印，避免逐次加框）

    参数：
    func -- 要执行的函数
    retry_policy -- 可选重试策略（来自 get_retry_policy()）：
        exponential: {'type': 'exponential', 'base_delay': 秒, 'max_retries': 次}
        fixed: {'type': 'fixed', 'delay': 秒, 'max_retries': 次}
        None 时保持现有行为（6 次、指数退避 2**(count-1)，首次等待 1s）

    返回：
    函数执行结果

    注意：
    使用独立的重试计数器，未配置策略时累计重试6次，使用指数退避（第一次等待1s）
    """
    if retry_policy is None:
        max_retries = 6
        policy_type = "exponential"
        base_delay = 1.0
    else:
        max_retries = int(retry_policy.get("max_retries", 6))
        policy_type = retry_policy.get("type", "exponential")
        base_delay = float(
            retry_policy.get("base_delay", 1.0)
            if policy_type == "exponential"
            else retry_policy.get("delay", 1.0)
        )
    result: Any = None

    while True:
        # 检测中断信号，如果中断则直接返回（不清除中断标志）
        if get_interrupt() > 0:
            return None
        try:
            result = func()
            _reset_retry_count_success()  # 成功后重置计数器
            break
        except Exception as e:
            retry_count = _increment_retry_count_success()
            if retry_count <= max_retries:
                # 未配置策略时与既有行为一致：第1次等待1s (2^0)，第2次等待2s (2^1)，第3次等待4s (2^2)，第4次等待8s (2^3)，第6次等待32s (2^5)
                if policy_type == "fixed":
                    sleep_time = base_delay
                else:
                    sleep_time = base_delay * (2 ** (retry_count - 1))
                if retry_count < max_retries:
                    PrettyOutput.auto_print(
                        f"⚠️ 发生异常:\n{e}\n重试中 ({retry_count}/{max_retries})，等待 {sleep_time}s..."
                    )
                    time.sleep(sleep_time)
                else:
                    PrettyOutput.auto_print(
                        f"⚠️ 发生异常:\n{e}\n已达到最大重试次数 ({retry_count}/{max_retries})"
                    )
                    _reset_retry_count_success()
                    raise
            else:
                _reset_retry_count_success()
                raise
    return result


def while_true(
    func: Callable[[], bool], retry_policy: Optional[Dict[str, Any]] = None
) -> Any:
    """循环执行函数直到返回True（累计日志后统一打印，避免逐次加框）

    参数:
        func: 要执行的函数，必须返回布尔值
        retry_policy: 可选重试策略（来自 get_retry_policy()）：
            exponential: {'type': 'exponential', 'base_delay': 秒, 'max_retries': 次}
            fixed: {'type': 'fixed', 'delay': 秒, 'max_retries': 次}
            None 时保持现有行为（6 次、指数退避 2**(count-1)，首次等待 1s）

    返回:
        函数最终返回的True值

    注意:
        与while_success不同，此函数只检查返回是否为True，
        不捕获异常，异常会直接抛出。
        使用独立的重试计数器，未配置策略时累计重试6次，使用指数退避（第一次等待1s）
    """
    if retry_policy is None:
        max_retries = 6
        policy_type = "exponential"
        base_delay = 1.0
    else:
        max_retries = int(retry_policy.get("max_retries", 6))
        policy_type = retry_policy.get("type", "exponential")
        base_delay = float(
            retry_policy.get("base_delay", 1.0)
            if policy_type == "exponential"
            else retry_policy.get("delay", 1.0)
        )
    ret: bool = False

    while True:
        # 检测中断信号，如果中断则直接返回（不清除中断标志）
        if get_interrupt() > 0:
            return False
        try:
            ret = func()
            if ret:
                _reset_retry_count_true()  # 成功后重置计数器
                break
        except Exception:
            # 异常直接抛出，不捕获
            _reset_retry_count_true()
            raise

        retry_count = _increment_retry_count_true()
        if retry_count <= max_retries:
            # 未配置策略时与既有行为一致：第1次等待1s (2^0)，第2次等待2s (2^1)，第3次等待4s (2^2)，第4次等待8s (2^3)，第6次等待32s (2^5)
            if policy_type == "fixed":
                sleep_time = base_delay
            else:
                sleep_time = base_delay * (2 ** (retry_count - 1))
            if retry_count < max_retries:
                PrettyOutput.auto_print(
                    f"⚠️ 返回空值，重试中 ({retry_count}/{max_retries})，等待 {sleep_time}s..."
                )
                time.sleep(sleep_time)
            else:
                PrettyOutput.auto_print(
                    f"⚠️ 返回空值，已达到最大重试次数 ({retry_count}/{max_retries})"
                )
                _reset_retry_count_true()
                break
        else:
            _reset_retry_count_true()
            break
    return ret


def get_file_md5(filepath: str) -> str:
    """计算文件内容的MD5哈希值

    参数:
        filepath: 要计算哈希的文件路径

    返回:
        str: 文件内容的MD5哈希值（为降低内存占用，仅读取前100MB进行计算）
    """
    # 采用流式读取，避免一次性加载100MB到内存（MD5用于文件校验，非安全用途）
    h = hashlib.md5(usedforsecurity=False)
    max_bytes = 100 * 1024 * 1024  # 与原实现保持一致：仅读取前100MB
    buf_size = 8 * 1024 * 1024  # 8MB缓冲
    read_bytes = 0
    with open(filepath, "rb") as f:
        while read_bytes < max_bytes:
            to_read = min(buf_size, max_bytes - read_bytes)
            chunk = f.read(to_read)
            if not chunk:
                break
            h.update(chunk)
            read_bytes += len(chunk)
    return h.hexdigest()


def get_file_line_count(filename: str) -> int:
    """计算文件中的行数

    参数:
        filename: 要计算行数的文件路径

    返回:
        int: 文件中的行数，如果文件无法读取则返回0
    """
    try:
        # 使用流式逐行计数，避免将整个文件读入内存
        enc = detect_file_encoding(filename) or get_default_encoding()
        with open(filename, "r", encoding=enc, errors="ignore") as f:
            return sum(1 for _ in f)
    except Exception:
        return 0


def is_context_overflow(
    content: str,
    platform: Optional[Any] = None,
) -> bool:
    """判断文件内容是否超出上下文限制

    参数:
        content: 要检查的内容
        platform: 平台实例（可选），如果提供则使用剩余token数量判断

    返回:
        bool: 如果内容超出上下文限制返回True
    """
    # 快速长度预估：如果内容长度明显超过限制，直接返回True，无需精确计算token
    if content:
        # 粗略估算：假设平均每个token约4个字符，保守估计使用3.5个字符/token
        estimated_tokens = len(content) // 3.5

        # 获取最大token限制
        max_tokens = get_max_input_token_count()

        # 如果预估token数超过限制的150%，直接认为超出（避免精确计算）
        if estimated_tokens > max_tokens * 1.5:
            return True

        # 如果预估token数小于限制的50%，直接认为安全
        if estimated_tokens < max_tokens * 0.5:
            return False

    # 只有在预估结果不明确时，才进行精确的token计算
    content_tokens = get_context_token_count(content)

    # 优先使用剩余token数量
    if platform is not None:
        try:
            remaining_tokens = platform.get_remaining_token_count()
            # 如果内容token数超过剩余token的80%，认为超出限制
            threshold = int(remaining_tokens * 0.8)
            if threshold > 0:
                return content_tokens > threshold
        except Exception as e:
            save_exception(
                e, module="jarvis_utils.utils", function="is_context_overflow"
            )
            pass

    # 回退方案：使用输入窗口限制
    return content_tokens > get_max_input_token_count()


def get_loc_stats() -> str:
    """使用loc命令获取当前目录的代码统计信息

    返回:
        str: loc命令输出的原始字符串，失败时返回空字符串
    """
    try:
        result = subprocess.run(["loc"], capture_output=True)
        return decode_output(result.stdout) if result.returncode == 0 else ""
    except FileNotFoundError:
        return ""


def is_uv_tool_installed_jarvis() -> bool:
    """检测当前 Jarvis 是否通过 uv 安装（uv tool install 或 uv pip install）。

    Returns:
        bool: 如果是通过 uv 安装返回 True，否则返回 False
    """
    # 检查当前 Python 解释器路径
    # uv tool 安装的路径特征：
    # - Linux/macOS: ~/.local/share/uv/tools/
    # - Windows: %LOCALAPPDATA%\uv\uv\tools\
    exec_path = Path(sys.executable).resolve()
    exec_path_str = str(exec_path).lower()

    # 检查路径中是否包含 uv/tools/（uv tool install）
    if "uv/tools" in exec_path_str:
        return True

    # 检查是否为 uv pip install
    # 方法：尝试运行 uv pip show jarvis-ai-assistant
    try:
        result = subprocess.run(
            ["uv", "pip", "show", "jarvis-ai-assistant"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        # 如果命令成功且输出包含包名，说明是通过 uv pip 安装的
        if result.returncode == 0 and "jarvis-ai-assistant" in result.stdout:
            return True
    except (
        FileNotFoundError,
        subprocess.TimeoutExpired,
        subprocess.CalledProcessError,
    ):
        # uv 命令不可用或执行失败
        pass

    return False


def _pull_git_repo(repo_path: Path, repo_type: str) -> None:
    """对指定的git仓库执行git pull操作，并根据commit hash判断是否有更新。"""
    git_dir = repo_path / ".git"
    if not git_dir.is_dir():
        return

    # 只为 uv 安装的用户自动升级（uv tool install 或 uv pip install）
    if not is_uv_tool_installed_jarvis():
        PrettyOutput.auto_print(
            f"ℹ️ 检测到您不是通过 uv 安装的 Jarvis，跳过自动更新 '{repo_path.name}'。"
        )
        PrettyOutput.auto_print("   如需使用自动更新功能，请使用以下任一命令重新安装：")
        PrettyOutput.auto_print(
            "   uv tool install git+https://github.com/skyfireitdiy/Jarvis.git"
        )
        PrettyOutput.auto_print("   或")
        PrettyOutput.auto_print(
            "   uv pip install git+https://github.com/skyfireitdiy/Jarvis.git"
        )
        return

    try:
        # 检查是否有远程仓库
        remote_result = subprocess.run(
            ["git", "remote"],
            cwd=repo_path,
            capture_output=True,
            check=True,
            timeout=10,
        )
        if not decode_output(remote_result.stdout).strip():
            return

        # 检查git仓库状态
        status_result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_path,
            capture_output=True,
            check=True,
            timeout=10,
        )
        has_local_changes = bool(decode_output(status_result.stdout))
        if has_local_changes:
            # 有未提交更改时，先stash保存，pull后再stash pop恢复
            try:
                subprocess.run(
                    ["git", "stash"],
                    cwd=repo_path,
                    capture_output=True,
                    check=True,
                    timeout=30,
                )
            except subprocess.CalledProcessError as e:
                error_message = decode_output(e.stderr).strip() if e.stderr else str(e)
                PrettyOutput.auto_print(
                    f"⚠️ stash '{repo_path.name}' 失败，跳过更新: {error_message}"
                )
                return

        # 检查是否是空仓库
        ls_remote_result = subprocess.run(
            ["git", "ls-remote", "--heads", "origin"],
            cwd=repo_path,
            capture_output=True,
            check=True,
            timeout=10,
        )

        if not decode_output(ls_remote_result.stdout).strip():
            return

        # 执行 git pull
        subprocess.run(
            ["git", "pull"],
            cwd=repo_path,
            capture_output=True,
            check=True,
            timeout=60,
        )

        # 如果之前stash了本地变更，pull后恢复
        if has_local_changes:
            try:
                subprocess.run(
                    ["git", "stash", "pop"],
                    cwd=repo_path,
                    capture_output=True,
                    check=True,
                    timeout=30,
                )
            except subprocess.CalledProcessError as e:
                error_message = decode_output(e.stderr).strip() if e.stderr else str(e)
                PrettyOutput.auto_print(
                    f"⚠️ stash pop '{repo_path.name}' 失败（可能存在冲突），请手动解决: {error_message}"
                )

    except FileNotFoundError:
        PrettyOutput.auto_print(f"⚠️ git 命令未找到，跳过更新 '{repo_path.name}'。")
    except subprocess.TimeoutExpired:
        PrettyOutput.auto_print(f"❌ 更新 '{repo_path.name}' 超时。")
    except subprocess.CalledProcessError as e:
        error_message = decode_output(e.stderr).strip() if e.stderr else str(e)
        PrettyOutput.auto_print(f"❌ 更新 '{repo_path.name}' 失败: {error_message}")
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 更新 '{repo_path.name}' 时发生未知错误: {str(e)}")


def daily_check_git_updates(repo_dirs: List[str], repo_type: str) -> None:
    """
    对指定的目录列表执行每日一次的git更新检查。

    Args:
        repo_dirs (List[str]): 需要检查的git仓库目录列表。
        repo_type (str): 仓库的类型名称，例如 "工具" 或 "方法论"，用于日志输出。
    """
    # 只为 uv tool 安装的用户自动升级
    if not is_uv_tool_installed_jarvis():
        return

    data_dir = Path(str(get_data_dir()))
    last_check_file = data_dir / f"{repo_type}_updates_last_check.txt"
    should_check_for_updates = True

    if last_check_file.exists():
        try:
            last_check_timestamp = float(last_check_file.read_text())
            last_check_date = datetime.fromtimestamp(last_check_timestamp).date()
            if last_check_date == datetime.now().date():
                should_check_for_updates = False
        except (ValueError, IOError):
            pass

    if should_check_for_updates:
        for repo_dir in repo_dirs:
            p_repo_dir = Path(repo_dir)
            if p_repo_dir.exists() and p_repo_dir.is_dir():
                _pull_git_repo(p_repo_dir, repo_type)
        try:
            last_check_file.write_text(str(time.time()))
        except IOError as e:
            PrettyOutput.auto_print(f"⚠️ 无法写入git更新检查时间戳: {e}")


def atomic_write_json(
    file_path: Union[str, Path],
    data: Any,
    *,
    indent: Optional[int] = None,
    ensure_ascii: bool = False,
    default: Optional[Callable[[Any], Any]] = None,
) -> None:
    """原子地写入 JSON 文件，避免进程中断留下截断的无效 JSON。

    直接 ``open(path, "w") + json.dump`` 是流式写入：若进程在写入过程中被
    中断（Ctrl+C、被 kill、崩溃），目标文件会停留在“写了一半”的状态，
    下次读取时抛 ``JSONDecodeError: Expecting value``，导致会话无法恢复。

    本函数先写入同目录下的临时文件，flush + fsync 后再用 ``os.replace``
    原子替换目标文件。这样任何时刻目标文件要么是旧的完整内容，要么是新的
    完整内容，不会出现截断。

    参数:
        file_path: 目标文件路径
        data: 要序列化的对象
        indent: 缩进（None 表示紧凑输出）
        ensure_ascii: 是否转义非 ASCII 字符
        default: 不可序列化对象的转换函数
    """
    import tempfile

    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # 临时文件必须与目标文件同目录，否则 os.replace 可能跨设备失败
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                data,
                f,
                ensure_ascii=ensure_ascii,
                indent=indent,
                default=default,
            )
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        # 任何异常（含 KeyboardInterrupt）都要清理临时文件，避免残留
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def cleanup_stale_tmp_files(
    directory: Union[str, Path], max_age_seconds: float = 3600
) -> int:
    """清理目录下由 :func:`atomic_write_json` 遗留的临时文件。

    正常情况下临时文件会被删除或 rename；但进程被 SIGKILL 时无法执行清理，
    会残留 ``.<name>.<random>.tmp``。这些残留文件不影响数据正确性（目标文件
    始终完整），但会污染目录，故提供本函数供启动时清理。

    参数:
        directory: 要清理的目录
        max_age_seconds: 只清理修改时间早于该秒数的文件，避免误删正在写入的临时文件

    返回:
        int: 实际删除的文件数
    """
    import time

    removed = 0
    try:
        entries = os.listdir(directory)
    except OSError:
        return 0

    now = time.time()
    for name in entries:
        if not (name.startswith(".") and name.endswith(".tmp")):
            continue
        full = os.path.join(str(directory), name)
        try:
            if now - os.path.getmtime(full) < max_age_seconds:
                continue
            os.unlink(full)
            removed += 1
        except OSError:
            continue
    return removed


def find_repeated_pattern(
    text: str, min_pattern_len: int = 10, min_repeat_count: int = 2
) -> Tuple[str, int, float]:
    """查找字符串末尾的连续重复模式。

    利用重复模式出现在末尾的前提，从末尾反向构建 KMP 失配函数，
    在 O(n) 时间内检测最小周期和重复次数。

    参数:
        text: 要分析的字符串
        min_pattern_len: 最小模式长度（默认10）
        min_repeat_count: 最小重复次数（默认2）

    返回:
        Tuple[str, int, float]:
            - 重复的字符串内容（找不到则返回空字符串）
            - 重复次数（找不到则返回0）
            - 重复内容占总内容的比例，0.0~1.0（找不到则返回0.0）
    """
    if not text or len(text) < min_pattern_len * min_repeat_count:
        return "", 0, 0.0

    total_len = len(text)

    # 对反转文本构建 KMP 失配函数，O(n)
    # 反转后，原来的"末尾重复"变成"开头重复"，KMP 可以直接检测
    rev = text[::-1]
    fail = [0] * total_len
    j = 0
    for i in range(1, total_len):
        while j > 0 and rev[i] != rev[j]:
            j = fail[j - 1]
        if rev[i] == rev[j]:
            j += 1
        fail[i] = j

    # 对反转文本的每个前缀（即原文本的后缀），求最小周期
    # rev 的前缀 rev[0:i+1] 对应原文本的后缀 text[total_len-1-i:]
    # 前缀长度 L = i + 1，周期 period = L - fail[i]（当 L % period == 0 时）
    best_pattern = ""
    best_count = 0
    best_ratio = 0.0
    checked_periods = set()

    for i in range(min_pattern_len - 1, total_len):
        L = i + 1  # 前缀长度（即后缀长度）
        period = L - fail[i]
        if L % period != 0:
            continue
        if period in checked_periods:
            continue
        checked_periods.add(period)

        # 原文本中，末尾 L 个字符由 (L/period) 个周期为 period 的模式组成
        # 但我们需要从末尾向前验证连续重复次数（可能超过 L/period）
        # 因为重复可能延伸到前缀部分
        pattern = text[total_len - period :]  # 原文本末尾的 period 长度
        count = 0
        pos = total_len
        while pos >= period and text[pos - period : pos] == pattern:
            count += 1
            pos -= period

        if count >= min_repeat_count:
            ratio = (count * period) / total_len
            if ratio > best_ratio:
                best_pattern = pattern
                best_count = count
                best_ratio = ratio
            if best_ratio > 0.9:
                break

    return best_pattern, best_count, best_ratio


def is_repeating_text(
    text: str,
    min_text_len: int = 1000,
    min_total_repeat_len: int = 500,
    min_repeat_count: int = 5,
    min_ratio: float = 0.3,
) -> Tuple[bool, str, int, float]:
    """判断字符串是否开始异常重复。

    判定标准:
        - 字符串总长度 > min_text_len（默认1000）
        - 重复内容总长度（模式长度×次数）> min_total_repeat_len（默认500）
        - 重复次数 > min_repeat_count（默认5）
        - 重复占比 > min_ratio（默认30%）

    参数:
        text: 要检测的字符串
        min_text_len: 最小字符串总长度
        min_total_repeat_len: 最小重复内容总长度（模式长度×次数）
        min_repeat_count: 最小重复次数
        min_ratio: 最小重复占比

    返回:
        Tuple[bool, str, int, float]:
            - 是否判定为重复
            - 重复的字符串内容
            - 重复次数
            - 重复占比
    """
    if len(text) <= min_text_len:
        return False, "", 0, 0.0

    pattern, count, ratio = find_repeated_pattern(
        text, min_pattern_len=10, min_repeat_count=min_repeat_count
    )

    total_repeat_len = len(pattern) * count
    if (
        total_repeat_len > min_total_repeat_len
        and count > min_repeat_count
        and ratio > min_ratio
    ):
        return True, pattern, count, ratio

    return False, pattern, count, ratio


def extract_json_from_text(text: str, start_pos: int = 0) -> Tuple[Optional[str], int]:
    """从文本中提取完整的JSON对象（通过括号匹配）

    参数:
        text: 要提取的文本
        start_pos: 开始搜索的位置

    返回:
        Tuple[Optional[str], int]:
            - 第一个元素是提取的JSON字符串（如果找到），否则为None
            - 第二个元素是JSON结束后的位置
    """
    # 跳过空白字符
    pos = start_pos
    while pos < len(text) and text[pos] in (" ", "\t", "\n", "\r"):
        pos += 1

    if pos >= len(text):
        return None, pos

    # 检查是否以 { 或 [ 开头
    if text[pos] not in ("{", "["):
        return None, pos

    open_char = text[pos]
    close_char = "}" if open_char == "{" else "]"

    # 使用括号匹配找到完整的JSON对象/数组
    brace_count = 0
    in_string = False
    escape_next = False
    string_char = None

    json_start = pos
    for i in range(pos, len(text)):
        char = text[i]

        if escape_next:
            escape_next = False
            continue

        if char == "\\":
            escape_next = True
            continue

        if not in_string:
            if char in ('"', "'"):
                in_string = True
                string_char = char
            elif char == open_char:
                brace_count += 1
            elif char == close_char:
                brace_count -= 1
                if brace_count == 0:
                    # 找到完整的JSON对象/数组
                    return text[json_start : i + 1], i + 1
        else:
            if char == string_char:
                in_string = False
                string_char = None

    return None, len(text)
