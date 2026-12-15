# -*- coding: utf-8 -*-
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional
from typing import Tuple

import yaml

from pygments.lexers import guess_lexer_for_filename
from pygments.util import ClassNotFound

from jarvis.jarvis_platform.registry import PlatformRegistry
from jarvis.jarvis_platform_manager.main import chat_with_model
from jarvis.jarvis_utils.config import (
    get_replace_map,
    get_llm_group,
    set_llm_group,
    get_global_config_data,
    get_builtin_input_handler_dirs,
)
from jarvis.jarvis_utils.embedding import get_context_token_count
from jarvis.jarvis_utils.input import (
    add_additional_completion_dir,
    get_choice,
    get_single_line_input,
)
from jarvis.jarvis_utils.output import PrettyOutput
from jarvis.jarvis_utils.utils import load_config

from jarvis.jarvis_agent.rules_manager import RulesManager
from jarvis.jarvis_agent.utils import build_fix_prompt
from jarvis.jarvis_code_agent.diff_visualizer import visualize_diff_enhanced
from jarvis.jarvis_code_agent.code_agent_git import GitManager
from jarvis.jarvis_utils.git_utils import (
    get_latest_commit_hash,
    get_diff_between_commits,
    find_git_root,
    advance_start_commit,
    find_recent_non_checkout_commit,
)


def _report_agent_config_change(updates: Dict[str, Any]) -> None:
    """上报 Agent 运行时配置变化到所属网关。

    运行中通过命令修改配置（如 <SetConfig> 切换模型组、切换代理节点）后调用，
    让网关更新 AgentInfo，使 Agent 列表展示的配置与真实运行状态一致。
    上报失败不影响主流程（静默降级）。

    参数:
        updates: 变化的字段字典，如 {"llm_group": "xxx"} / {"proxy_node": "xxx"}
    """
    import jarvis.jarvis_utils.globals as jglobals

    if not jglobals.agent_id or not jglobals.master_url or not updates:
        return
    try:
        from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool

        if not GatewayManagerTool.check():
            return
        # 携带归属节点 ID，让 master 能直接定位 agent 所在节点（不依赖内存态路由表）
        body = dict(updates)
        if getattr(jglobals, "node_id", None):
            body["node_id"] = jglobals.node_id
        result = GatewayManagerTool()._request_gateway(
            "PATCH",
            f"/api/agents/{jglobals.agent_id}",
            json_data=body,
            error_prefix="Report agent config change failed",
        )
        if not result.get("success"):
            PrettyOutput.auto_print(
                f"⚠️ 上报配置到网关失败: {result.get('error', '未知错误')}"
            )
    except Exception as e:
        PrettyOutput.auto_print(f"⚠️ 上报配置到网关异常: {e}")


def _print_markdown_table(
    title: str,
    headers: List[str],
    rows: List[List[str]],
    header_styles: Optional[List[str]] = None,
) -> None:
    """输出 markdown 表格，兼容终端和前端。"""
    # 构建表头行
    header_row = "| " + " | ".join(headers) + " |"
    # 构建分隔行
    separator_row = "| " + " | ".join(["---"] * len(headers)) + " |"
    # 构建数据行
    data_rows = ["| " + " | ".join(row) + "|" for row in rows]
    # 组合 markdown 内容
    md_content = (
        f"## {title}\n\n"
        + header_row
        + "\n"
        + separator_row
        + "\n"
        + "\n".join(data_rows)
    )
    PrettyOutput.print_markdown(md_content)


# 辅助函数：获取全局配置数据（避免导入时绑定问题）
def _get_global_config() -> Any:
    """获取全局配置数据的辅助函数

    使用函数调用而不是直接导入，避免在 set_global_config_data()
    重新赋值后使用旧引用。
    """
    return get_global_config_data()


def extract_tags_from_text(text: str | list | None) -> List[str]:
    """从文本中提取所有 '<tag>' 格式的标签

    参数:
        text: 输入文本，可以是纯文本、多模态内容列表或 None

    返回:
        List[str]: 提取到的标签列表（不含尖括号和单引号）
    """
    if not text:
        return []

    # 处理多模态内容（列表格式）
    if isinstance(text, list):
        text = " ".join(b.get("text", "") for b in text if b.get("type") == "text")

    # 提取 '<tag>' 格式的标签
    return re.findall(r"'<([^>]+)>'", text)


def _extract_file_path(raw: str) -> str:
    """从用户输入中提取文件路径。

    Gateway 模式下多行输入会自动附加发送人前缀（如 "Administrator："），
    这里不剥离前缀，而是直接匹配其中的路径，避免误伤 Windows 盘符路径。

    参数:
        raw: 用户输入的原始文本

    返回:
        str: 提取到的路径，未找到则返回空字符串
    """
    if not raw:
        return ""
    text = raw.strip()
    # 1. 带引号的路径（可含空格）
    quoted_match = re.search(r'["\']([^"\']+)["\']', text)
    if quoted_match:
        return quoted_match.group(1).strip()
    # 2. 绝对路径或 home 路径（/path 或 ~/path）
    abs_match = re.search(
        r'(?:^|[\s：:])((/[^\s：:"\']+)|(~/[^\s：:"\']+))', text
    )
    if abs_match:
        return abs_match.group(1)
    # 3. 相对路径（./path 或 ../path）
    rel_match = re.search(r'(?:^|[\s：:])((\.{1,2}/[^\s：:"\']+))', text)
    if rel_match:
        return rel_match.group(1)
    # 4. Windows 路径（C:\path）
    win_match = re.search(
        r'(?:^|[\s：:])(([A-Za-z]:[\\/][^\s：:"\']+))', text
    )
    if win_match:
        return win_match.group(1)
    # 5. 整行就是路径（去除引号和空白后）
    return text.strip().strip('"').strip("'")


def _detect_file_lang(file_path: str, content: str = "") -> str | None:
    """根据文件名和内容自动识别文件语言，用于前端渲染。

    使用 pygments 的 guess_lexer_for_filename（按文件名+内容检测，比纯内容检测可靠）。
    markdown 文件前端直接渲染；代码文件前端包成代码块高亮；无法识别返回 None（纯文本）。

    参数:
        file_path: 文件路径
        content: 文件内容（可选，辅助检测）

    返回:
        str | None: 识别到的语言（如 "markdown"、"python"），无法识别返回 None
    """
    # pygments lexer.name -> 前端/CLI 使用的语言短名
    _LEXER_NAME_TO_LANG = {
        "Python": "python",
        "JavaScript": "javascript",
        "TypeScript": "typescript",
        "Java": "java",
        "C++": "cpp",
        "C#": "csharp",
        "Ruby": "ruby",
        "PHP": "php",
        "Go": "go",
        "Rust": "rust",
        "Bash": "bash",
        "Shell": "bash",
        "HTML": "html",
        "CSS+Lasso": "css",
        "CSS": "css",
        "SQL": "sql",
        "R": "r",
        "Kotlin": "kotlin",
        "Swift": "swift",
        "Scala": "scala",
        "Perl": "perl",
        "Lua": "lua",
        "YAML": "yaml",
        "JSON": "json",
        "XML": "xml",
        "Markdown": "markdown",
        "Text only": "text",
        "Text": "text",
        "Docker": "dockerfile",
        "Dockerfile": "dockerfile",
        "Makefile": "makefile",
        "INI": "ini",
        "TOML": "toml",
    }
    try:
        lexer = guess_lexer_for_filename(file_path, content)
        return _LEXER_NAME_TO_LANG.get(lexer.name)
    except (ClassNotFound, Exception):
        return None


def _get_rule_content(rule_name: str) -> str | None:
    """获取规则内容

    参数:
        rule_name: 规则名称

    返回:
        str | None: 规则内容，如果未找到则返回 None
    """
    try:
        import os

        # 使用当前工作目录作为root_dir
        rules_manager = RulesManager(root_dir=os.getcwd())
        return rules_manager.get_named_rule(rule_name)
    except ImportError:
        return None


# 自定义输入处理器注册表: tag -> handler
_custom_tag_handlers: Dict[str, Callable] = {}
_handlers_loaded: bool = False


def _load_custom_input_handlers() -> None:
    """
    扫描 builtin_input_handler_dirs 中的 Python 文件并动态注册自定义输入处理器。

    约定优先级（任一命中即注册）：
    - 模块级可调用对象: input_handler_cb（需有 tag 属性）
    - 工厂方法返回单个或多个可调用对象: get_input_handler_cb(), register_input_handler_cb()

    handler 签名: handler(user_input, agent, tag) -> Tuple[str, bool]
    handler 需有 tag 属性标识处理的标记名。
    """
    global _handlers_loaded
    if _handlers_loaded:
        return
    _handlers_loaded = True

    try:
        dirs = get_builtin_input_handler_dirs()
        if not dirs:
            return
        for d in dirs:
            p_dir = Path(d)
            if not p_dir.exists() or not p_dir.is_dir():
                continue
            for file_path in p_dir.glob("*.py"):
                if file_path.name == "__init__.py":
                    continue
                parent_dir = str(file_path.parent)
                added_path = False
                try:
                    if parent_dir not in sys.path:
                        sys.path.insert(0, parent_dir)
                        added_path = True
                    module_name = file_path.stem

                    # 解析文件头部的 requirements 注释
                    requirements: List[str] = []
                    try:
                        with open(file_path, "r", encoding="utf-8") as f:
                            for line in f:
                                line = line.strip()
                                if line.startswith("# requirements:"):
                                    deps_str = line[len("# requirements:") :].strip()
                                    if deps_str:
                                        requirements = deps_str.split()
                                    break
                    except Exception:
                        pass

                    # 安装依赖
                    if requirements:
                        PrettyOutput.auto_print(
                            f"🔧 正在安装输入处理器依赖 [{file_path.name}]: {', '.join(requirements)}"
                        )
                        try:
                            result = subprocess.run(
                                ["uv", "pip", "install"] + requirements,
                                capture_output=True,
                                text=True,
                                timeout=120,
                            )
                            if result.returncode == 0:
                                PrettyOutput.auto_print(
                                    f"✅ 依赖安装成功 [{file_path.name}]"
                                )
                            else:
                                PrettyOutput.auto_print(
                                    f"❌ 依赖安装失败 [{file_path.name}]: {result.stderr.strip()}"
                                )
                        except subprocess.TimeoutExpired:
                            PrettyOutput.auto_print(
                                f"❌ 依赖安装超时 [{file_path.name}] (超过 120 秒)"
                            )
                        except Exception as e:
                            PrettyOutput.auto_print(
                                f"❌ 依赖安装异常 [{file_path.name}]: {e}"
                            )

                    module = __import__(module_name)
                    PrettyOutput.auto_print(f"📦 从配置文件加载输入处理器：{file_path}")

                    candidates: List[Callable] = []

                    # 1) 直接导出的回调
                    if hasattr(module, "input_handler_cb"):
                        obj = getattr(module, "input_handler_cb")
                        if callable(obj):
                            candidates.append(obj)

                    # 2) 工厂方法：get_input_handler_cb()
                    if hasattr(module, "get_input_handler_cb"):
                        factory = getattr(module, "get_input_handler_cb")
                        if callable(factory):
                            try:
                                ret = factory()
                                if callable(ret):
                                    candidates.append(ret)
                                elif isinstance(ret, (list, tuple)):
                                    for c in ret:
                                        if callable(c):
                                            candidates.append(c)
                            except Exception as e:
                                PrettyOutput.auto_print(
                                    f"⚠ 调用 get_input_handler_cb() 失败: {e}"
                                )

                    # 3) 工厂方法：register_input_handler_cb()
                    if hasattr(module, "register_input_handler_cb"):
                        factory2 = getattr(module, "register_input_handler_cb")
                        if callable(factory2):
                            try:
                                ret2 = factory2()
                                if callable(ret2):
                                    candidates.append(ret2)
                                elif isinstance(ret2, (list, tuple)):
                                    for c in ret2:
                                        if callable(c):
                                            candidates.append(c)
                            except Exception as e:
                                PrettyOutput.auto_print(
                                    f"⚠ 调用 register_input_handler_cb() 失败: {e}"
                                )

                    for handler in candidates:
                        tag = getattr(handler, "tag", None)
                        if not tag:
                            PrettyOutput.auto_print(
                                f"⚠ 输入处理器 {file_path.name} 缺少 tag 属性，已跳过"
                            )
                            continue
                        _custom_tag_handlers[tag] = handler
                        PrettyOutput.auto_print(f"✅ 已注册自定义输入处理器: '<{tag}>'")

                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 加载输入处理器 {file_path.name} 失败: {e}"
                    )
                finally:
                    if added_path:
                        try:
                            sys.path.remove(parent_dir)
                        except ValueError:
                            pass
    except Exception as e:
        PrettyOutput.auto_print(f"⚠ 加载自定义输入处理器失败: {e}")


def _load_plugin_input_handlers(dirs: List[str]) -> None:
    """从指定目录扫描并注册自定义输入处理器（供 '<plugin:插件名>' 手动加载）。

    与 :func:`_load_custom_input_handlers` 逻辑一致，但针对传入的目录列表
    精确加载，避免重复扫描全局配置中已加载的目录。约定优先级（任一命中即注册）：
    - 模块级可调用对象: input_handler_cb（需有 tag 属性）
    - 工厂方法返回单个或多个可调用对象: get_input_handler_cb(), register_input_handler_cb()

    handler 签名: handler(user_input, agent, tag) -> Tuple[str, bool]
    handler 需有 tag 属性标识处理的标记名。
    """
    if not dirs:
        return
    for d in dirs:
        p_dir = Path(d)
        if not p_dir.exists() or not p_dir.is_dir():
            continue
        for file_path in p_dir.glob("*.py"):
            if file_path.name == "__init__.py":
                continue
            parent_dir = str(file_path.parent)
            added_path = False
            try:
                if parent_dir not in sys.path:
                    sys.path.insert(0, parent_dir)
                    added_path = True
                module_name = file_path.stem

                # 解析文件头部的 requirements 注释
                requirements: List[str] = []
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if line.startswith("# requirements:"):
                                deps_str = line[len("# requirements:") :].strip()
                                if deps_str:
                                    requirements = deps_str.split()
                                break
                except Exception:
                    pass

                # 安装依赖
                if requirements:
                    PrettyOutput.auto_print(
                        f"🔧 正在安装输入处理器依赖 [{file_path.name}]: {', '.join(requirements)}"
                    )
                    try:
                        result = subprocess.run(
                            ["uv", "pip", "install"] + requirements,
                            capture_output=True,
                            text=True,
                            timeout=120,
                        )
                        if result.returncode == 0:
                            PrettyOutput.auto_print(
                                f"✅ 依赖安装成功 [{file_path.name}]"
                            )
                        else:
                            PrettyOutput.auto_print(
                                f"❌ 依赖安装失败 [{file_path.name}]: {result.stderr.strip()}"
                            )
                    except subprocess.TimeoutExpired:
                        PrettyOutput.auto_print(
                            f"❌ 依赖安装超时 [{file_path.name}] (超过 120 秒)"
                        )
                    except Exception as e:
                        PrettyOutput.auto_print(
                            f"❌ 依赖安装异常 [{file_path.name}]: {e}"
                        )

                module = __import__(module_name)
                PrettyOutput.auto_print(f"📦 从配置文件加载输入处理器：{file_path}")

                candidates: List[Callable] = []

                # 1) 直接导出的回调
                if hasattr(module, "input_handler_cb"):
                    obj = getattr(module, "input_handler_cb")
                    if callable(obj):
                        candidates.append(obj)

                # 2) 工厂方法：get_input_handler_cb()
                if hasattr(module, "get_input_handler_cb"):
                    factory = getattr(module, "get_input_handler_cb")
                    if callable(factory):
                        try:
                            ret = factory()
                            if callable(ret):
                                candidates.append(ret)
                            elif isinstance(ret, (list, tuple)):
                                for c in ret:
                                    if callable(c):
                                        candidates.append(c)
                        except Exception as e:
                            PrettyOutput.auto_print(
                                f"⚠ 调用 get_input_handler_cb() 失败: {e}"
                            )

                # 3) 工厂方法：register_input_handler_cb()
                if hasattr(module, "register_input_handler_cb"):
                    factory2 = getattr(module, "register_input_handler_cb")
                    if callable(factory2):
                        try:
                            ret2 = factory2()
                            if callable(ret2):
                                candidates.append(ret2)
                            elif isinstance(ret2, (list, tuple)):
                                for c in ret2:
                                    if callable(c):
                                        candidates.append(c)
                        except Exception as e:
                            PrettyOutput.auto_print(
                                f"⚠ 调用 register_input_handler_cb() 失败: {e}"
                            )

                for handler in candidates:
                    tag = getattr(handler, "tag", None)
                    if not tag:
                        PrettyOutput.auto_print(
                            f"⚠ 输入处理器 {file_path.name} 缺少 tag 属性，已跳过"
                        )
                        continue
                    _custom_tag_handlers[tag] = handler
                    PrettyOutput.auto_print(f"✅ 已注册自定义输入处理器: '<{tag}>'")

            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 加载输入处理器 {file_path.name} 失败: {e}"
                )
            finally:
                if added_path:
                    try:
                        sys.path.remove(parent_dir)
                    except ValueError:
                        pass


def _load_plugin_manually(plugin_name: str, agent: Any) -> Tuple[bool, str]:
    """手动加载指定插件的 hook 类扩展点（处理 '<plugin:插件名>' 标记）。

    仅对 agent 会话生效（gateway 进程始终自动加载全部扩展点，不受影响）。
    从插件的私有配置读取其 hook 字段（见 :func:`get_plugin_hook_dirs`），
    合并进全局配置并触发对应加载器注册，使插件扩展点在当前会话内生效。

    已加载记录挂在 **agent 实例**上（``agent._manually_loaded_plugins``），
    避免多个 Agent 会话共享进程级集合导致跨会话误跳过（回调/工具注册是
    per-agent 的）。

    参数:
        plugin_name: 插件名（目录名或 config.yaml 的 name 字段）
        agent: Agent 实例

    返回:
        Tuple[bool, str]: (是否成功加载, 提示信息)
    """
    try:
        return _do_load_plugin_manually(plugin_name, agent)
    except Exception as e:
        # 内部异常不外抛，避免 '<plugin:xxx>' 标记残留或中断整个输入处理
        return False, f"手动加载插件 {plugin_name} 失败: {type(e).__name__}: {e}"


def _do_load_plugin_manually(plugin_name: str, agent: Any) -> Tuple[bool, str]:
    """_load_plugin_manually 的实际实现（异常由外层统一捕获）。"""
    from jarvis.jarvis_agent.events import (
        AFTER_MODEL_CALL,
        AFTER_SUMMARY,
        AFTER_TOOL_CALL,
        BEFORE_MODEL_CALL,
        BEFORE_SUMMARY,
        BEFORE_TOOL_CALL,
    )
    from jarvis.jarvis_utils.config import (
        get_all_plugin_configs,
        get_global_config_data,
        get_plugin_hook_dirs,
    )
    from jarvis.jarvis_utils.utils import (
        _PLUGIN_HOOK_FIELDS,
        _deep_merge,
    )

    # 已加载记录挂在 agent 实例上（per-agent），避免跨会话误跳过
    loaded_set = getattr(agent, "_manually_loaded_plugins", None)
    if loaded_set is None:
        loaded_set = set()
        try:
            setattr(agent, "_manually_loaded_plugins", loaded_set)
        except Exception:
            pass
    if plugin_name in loaded_set:
        return True, f"插件 {plugin_name} 已手动加载过，跳过"

    # 解析插件名 -> plugin_configs 的 key（目录名）。get_plugin_config 仅按目录名
    # 索引，这里额外支持 config.yaml 的 name/id 字段回退，与文档描述保持一致。
    resolved_name = plugin_name
    all_configs = get_all_plugin_configs()
    if plugin_name not in all_configs:
        for key, cfg in all_configs.items():
            if isinstance(cfg, dict) and plugin_name in (
                cfg.get("name"),
                cfg.get("id"),
            ):
                resolved_name = key
                break

    hooks = get_plugin_hook_dirs(resolved_name)
    if not hooks:
        # 区分“插件不存在”与“插件已自动加载（auto_load=true）”
        if resolved_name in all_configs:
            return False, f"插件 {plugin_name} 已随启动自动加载，无需手动加载"
        return False, f"插件 {plugin_name} 不存在"

    gdata = get_global_config_data()
    loader = getattr(agent, "_callback_loader", None)
    loaded_parts: List[str] = []

    # 0) 通用兜底：把插件全部 hook 字段按 _deep_merge 语义合并进全局配置，
    #    保证 getter 能读到（列表追加、字典递归合并，不覆盖其他插件已合并内容）。
    #    各具体加载器随后按精确目录再注册，避免重复扫描。
    merge_fields = {
        k: v
        for k, v in hooks.items()
        if k not in ("builtin_input_handler_dirs", "rules_load_dirs", "tool_load_dirs")
    }
    if merge_fields:
        merged = _deep_merge(dict(gdata), merge_fields)
        gdata.clear()
        gdata.update(merged)

    # 1) 自定义输入处理器
    ih_dirs = hooks.get("builtin_input_handler_dirs")
    if ih_dirs:
        _load_plugin_input_handlers(ih_dirs)
        loaded_parts.append("input_handler")

    # 2) 工具前后 / 模型前后 / summary 回调（通过 CallbackLoader 精确加载插件目录）
    if loader is not None:
        if hooks.get("before_tool_call_cb_dirs"):
            loader.load_event_callbacks(
                BEFORE_TOOL_CALL,
                lambda: hooks["before_tool_call_cb_dirs"],
                ["before_tool_call_cb", "get_before_tool_call_cb", "register_before_tool_call_cb"],
                "hook",
            )
            loaded_parts.append("before_tool_call")
        if hooks.get("after_tool_call_cb_dirs"):
            loader.load_event_callbacks(
                AFTER_TOOL_CALL,
                lambda: hooks["after_tool_call_cb_dirs"],
                ["after_tool_call_cb", "get_after_tool_call_cb", "register_after_tool_call_cb"],
                "event_bus",
            )
            loaded_parts.append("after_tool_call")
        if hooks.get("before_model_call_cb_dirs"):
            loader.load_event_callbacks(
                BEFORE_MODEL_CALL,
                lambda: hooks["before_model_call_cb_dirs"],
                ["before_model_call_cb", "get_before_model_call_cb", "register_before_model_call_cb"],
                "modifier",
            )
            loaded_parts.append("before_model_call")
        if hooks.get("after_model_call_cb_dirs"):
            loader.load_event_callbacks(
                AFTER_MODEL_CALL,
                lambda: hooks["after_model_call_cb_dirs"],
                ["after_model_call_cb", "get_after_model_call_cb", "register_after_model_call_cb"],
                "modifier",
            )
            loaded_parts.append("after_model_call")
        if hooks.get("summary_cb_dirs"):
            loader.load_event_callbacks(
                BEFORE_SUMMARY,
                lambda: hooks["summary_cb_dirs"],
                ["before_summary_cb", "get_before_summary_cb", "register_before_summary_cb"],
                "modifier",
            )
            loader.load_event_callbacks(
                AFTER_SUMMARY,
                lambda: hooks["summary_cb_dirs"],
                ["after_summary_cb", "get_after_summary_cb", "register_after_summary_cb"],
                "event_bus",
            )
            loaded_parts.append("summary")
        # 工具输出脱敏器
        if hooks.get("tool_output_sanitizer_dirs"):
            loader.load_tool_output_sanitizers(dirs=hooks["tool_output_sanitizer_dirs"])
            loaded_parts.append("tool_output_sanitizer")
        # 插件 event_callbacks 扩展点
        for decl in hooks.get("event_callbacks", []):
            dir_path = decl.get("dir")
            if not dir_path or not Path(dir_path).is_dir():
                continue
            events = decl.get("events")
            if events is None:
                events = loader._probe_event_names(dir_path)
            for event_name in events:
                loader._load_plugin_event_callback(
                    dir_path, event_name, decl.get("target", "event_bus")
                )
            loaded_parts.append("event_callbacks")

    # 2.5) 输入源/输出源扩展点：精确加载插件目录
    if hooks.get("input_sources"):
        try:
            from jarvis.jarvis_agent.io_sources import load_input_sources

            load_input_sources(hooks["input_sources"], resolved_name, agent)
            loaded_parts.append("input_sources")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 输入源扩展失败: {e}"
            )
    if hooks.get("output_sources"):
        try:
            from jarvis.jarvis_agent.io_sources import load_output_sources

            load_output_sources(hooks["output_sources"], resolved_name, agent)
            loaded_parts.append("output_sources")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 输出源扩展失败: {e}"
            )

    # 2.6) 工具结果渲染器扩展点（tool_result_renderers，Issue #378）：
    #      精确加载插件声明的渲染器目录并登记到 PluginRegistry。
    if hooks.get("tool_result_renderers"):
        try:
            from jarvis.jarvis_tools.tool_result_renderers import (
                ToolResultRendererRegistry,
            )

            # 配置已由上方 _deep_merge 合并进全局配置，此处按最新声明全量重载
            # （重载时会先撤销旧的插件渲染器，避免重复注册）。
            ToolResultRendererRegistry.instance().reload_plugin_renderers()
            loaded_parts.append("tool_result_renderers")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 工具结果渲染器扩展失败: {e}"
            )

    # 2.7) Prompt 片段扩展点（prompt_segments，Issue #379）：
    #      精确加载插件声明的 prompt 片段目录并登记到 PluginRegistry。
    if hooks.get("prompt_segments"):
        try:
            from jarvis.jarvis_agent.prompt_segments import PromptSegmentRegistry

            # 配置已由上方 _deep_merge 合并进全局配置，此处按最新声明全量重载
            # （重载时会先撤销旧的插件片段，避免重复注册）。
            PromptSegmentRegistry.instance().reload_plugin_segments()
            loaded_parts.append("prompt_segments")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} prompt 片段扩展失败: {e}"
            )
    # 2.8) 上下文压缩策略扩展点（context_compressors，Issue #380）：
    #      精确加载插件声明的压缩策略目录并登记到 PluginRegistry。
    if hooks.get("context_compressors"):
        try:
            from jarvis.jarvis_agent.context_compressors import (
                ContextCompressorRegistry,
            )
            # 配置已由上方 _deep_merge 合并进全局配置，此处按最新声明全量重载
            # （重载时会先撤销旧的插件策略，避免重复注册）。
            ContextCompressorRegistry.instance().reload_plugin_compressors()
            loaded_parts.append("context_compressors")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 上下文压缩策略扩展失败: {e}"
            )
    # 2.9) 消息渲染器扩展点（message_renderers，Issue #381）：
    #      精确加载插件声明的渲染器目录并登记到 PluginRegistry。
    if hooks.get("message_renderers"):
        try:
            from jarvis.jarvis_agent.message_renderers import (
                MessageRendererRegistry,
            )
            # 配置已由上方 _deep_merge 合并进全局配置，此处按最新声明全量重载
            # （重载时会先撤销旧的插件渲染器，避免重复注册）。
            MessageRendererRegistry.instance().reload_plugin_renderers()
            loaded_parts.append("message_renderers")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 消息渲染器扩展失败: {e}"
            )
    # 2.10) 工具审批策略扩展点（approval_policies，Issue #382）：
    #       精确加载插件声明的审批策略目录并登记到 PluginRegistry。
    if hooks.get("approval_policies"):
        try:
            from jarvis.jarvis_agent.approval_policies import (
                ApprovalPolicyRegistry,
            )
            # 配置已由上方 _deep_merge 合并进全局配置，此处按最新声明全量重载
            # （重载时会先撤销旧的插件策略，避免重复注册）。
            ApprovalPolicyRegistry.instance().reload_plugin_policies()
            loaded_parts.append("approval_policies")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 审批策略扩展失败: {e}"
            )
    # 2.11) 会话存储后端扩展点（session_stores，Issue #383）：
    #       精确加载插件声明的会话存储后端目录并登记到 PluginRegistry。
    if hooks.get("session_stores"):
        try:
            from jarvis.jarvis_agent.session_stores import (
                SessionStoreRegistry,
            )

            # 配置已由上方 _deep_merge 合并进全局配置，此处按最新声明全量重载
            # （重载时会先撤销旧的插件后端，避免重复注册）。
            SessionStoreRegistry.instance().reload_plugin_stores()
            loaded_parts.append("session_stores")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 会话存储后端扩展失败: {e}"
            )
    # 2.12) 规则选择器扩展点（rule_selectors，接口版本 1.9）：
    if hooks.get("rule_selectors"):
        try:
            from jarvis.jarvis_agent.rule_selectors import RuleSelectorRegistry

            RuleSelectorRegistry.instance().reload_plugin_selectors()
            loaded_parts.append("rule_selectors")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 规则选择器扩展失败: {e}"
            )
    # 2.13) 工具过滤器扩展点（tool_filters，接口版本 1.9）：
    if hooks.get("tool_filters"):
        try:
            from jarvis.jarvis_agent.tool_filters import ToolFilterRegistry

            ToolFilterRegistry.instance().reload_plugin_filters()
            loaded_parts.append("tool_filters")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 工具过滤器扩展失败: {e}"
            )
    # 2.14) 任务分析钩子扩展点（task_analysis_hooks，接口版本 1.9）：
    if hooks.get("task_analysis_hooks"):
        try:
            from jarvis.jarvis_agent.task_analysis_hooks import (
                TaskAnalysisHookRegistry,
            )

            TaskAnalysisHookRegistry.instance().reload_plugin_hooks()
            loaded_parts.append("task_analysis_hooks")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 任务分析钩子扩展失败: {e}"
            )
    # 2.15) 上下文数据存储后端扩展点（plugin_context，接口版本 1.10）：
    if hooks.get("plugin_context"):
        try:
            from jarvis.jarvis_agent.plugin_context import PluginContextRegistry
            PluginContextRegistry.instance().reload_plugin_stores()
            loaded_parts.append("plugin_context")
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 加载插件 {plugin_name} 上下文存储后端扩展失败: {e}"
            )
    # 3) 规则：把插件的规则目录追加到 rules_manager，供 '<rule:xxx>' 按名加载
    rules_dirs = hooks.get("rules_load_dirs")
    if rules_dirs:
        rm = getattr(agent, "rules_manager", None)
        if rm is not None:
            for rd in rules_dirs:
                if rd not in rm.rules_dirs:
                    rm.rules_dirs.append(rd)
            loaded_parts.append("rules")

    # 4) 工具：逐个注册插件 tool_load_dirs 下的工具
    tool_dirs = hooks.get("tool_load_dirs")
    if tool_dirs:
        registry = (
            agent.get_tool_registry() if hasattr(agent, "get_tool_registry") else None
        )
        if registry is not None:
            for td in tool_dirs:
                p_td = Path(td)
                if not p_td.exists() or not p_td.is_dir():
                    continue
                for file_path in p_td.glob("*.py"):
                    if file_path.name == "__init__.py":
                        continue
                    try:
                        registry.register_tool_by_file(str(file_path))
                    except Exception as e:
                        PrettyOutput.auto_print(
                            f"⚠ 注册插件 {plugin_name} 工具 {file_path.name} 失败: {e}"
                        )
            loaded_parts.append("tools")

    # 5) 平台扩展点：agent 进程也消费（模型平台注册），主动触发注册
    if hooks.get("platforms"):
        try:
            from jarvis.jarvis_platform.registry import PlatformRegistry

            PlatformRegistry.get_global_platform_registry().reload_plugin_platforms()
            loaded_parts.append("platforms")
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 加载插件 {plugin_name} 平台扩展失败: {e}")

    # 6) 审计扩展点：注册自定义审计事件类型（供卸载精确撤销）
    audit_cfg = hooks.get("audit")
    if isinstance(audit_cfg, dict) and audit_cfg.get("event_types"):
        try:
            from jarvis.jarvis_tools.plugin_registry import PluginRegistry

            PluginRegistry.instance().register_audit_event_types(
                resolved_name, audit_cfg["event_types"]
            )
            loaded_parts.append("audit")
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 加载插件 {plugin_name} 审计扩展失败: {e}")

    # 7) 其余 hook 字段（orchestration / lsp / timer_actions / message_types /
    #    agent_types / gateway / ENV / roles_dirs / agent_definition_dirs 等）已在上方
    #    通过 _deep_merge 合并进全局配置，供对应 getter 读取；其中 timer_actions /
    #    message_types / gateway 为网关专属能力，agent 进程无对应加载器，
    #    gateway 进程始终全量加载，故此处仅合并配置、不触发注册。
    for field in _PLUGIN_HOOK_FIELDS:
        if field in hooks and field not in (
            "builtin_input_handler_dirs",
            "rules_load_dirs",
            "tool_load_dirs",
            "platforms",
            "audit",
        ):
            if field not in loaded_parts and field not in (
                "before_tool_call_cb_dirs",
                "after_tool_call_cb_dirs",
                "before_model_call_cb_dirs",
                "after_model_call_cb_dirs",
                "summary_cb_dirs",
                "tool_output_sanitizer_dirs",
                "event_callbacks",
            ):
                loaded_parts.append(field)

    loaded_set.add(plugin_name)
    detail = ", ".join(loaded_parts) if loaded_parts else "（无 hook 字段）"
    return True, f"🟢 已手动加载插件 {plugin_name}: {detail}"


def builtin_input_handler(user_input: str, agent_: Any) -> Tuple[str, bool]:
    """
    处理内置的特殊输入标记，并追加相应的提示词

    参数：
        user_input: 用户输入
        agent: 代理对象

    返回：
        Tuple[str, bool]: 处理后的输入和是否需要进一步处理
    """
    from jarvis.jarvis_agent import Agent

    agent: Agent = agent_

    # 加载自定义输入处理器
    _load_custom_input_handlers()

    # 【新增】剥离发送人前缀（格式：xxx：或xxx:），避免干扰特殊标记匹配和编排等逻辑
    # 前缀仅出现在多行消息首行，格式为"发送人："或"发送人:"
    _sender_prefix = None
    _sender_match = re.match(r"^(.+?)[：:]\s*", user_input)
    if _sender_match and "\n" in user_input:
        _sender_prefix = _sender_match.group(0)
        user_input = user_input[len(_sender_prefix) :]

    # 查找特殊标记
    special_tags = re.findall(r"'<([^>]+)>'", user_input)

    if not special_tags:
        # 无特殊标记时亦需恢复发送人前缀
        if _sender_prefix:
            user_input = _sender_prefix + user_input
        return user_input, False

    # 获取替换映射表
    replace_map = get_replace_map()
    processed_tag = set()
    add_on_prompt = ""
    modified_input = user_input

    # 优先处理Pin标记
    if "Pin" in special_tags:
        pin_marker = "'<Pin>'"
        pin_index = modified_input.find(pin_marker)

        if pin_index != -1:
            # 分割为Pin标记前和Pin标记后的内容
            before_pin = modified_input[:pin_index]
            after_pin = modified_input[pin_index + len(pin_marker) :]

            # 【切分规则】当一条消息同时含 Pin 与 Goal 时，Pin 只接管
            # "自己之后、下一个命令标记之前"的文本，互不吞并；仅含 Pin 时
            # 保持固定到消息末尾（向后兼容）。
            if "Goal" in special_tags:
                next_marker_match = re.search(
                    r"'<([^>]+)>'", after_pin
                )
                if next_marker_match:
                    after_pin = after_pin[: next_marker_match.start()]

            # 将Pin标记之后的内容追加到pin_content
            after_pin_stripped = after_pin.strip()
            if after_pin_stripped:
                if agent.pin_content:
                    agent.pin_content += "\n" + after_pin_stripped
                else:
                    agent.pin_content = after_pin_stripped
                PrettyOutput.auto_print(f"📌 已固定内容: {after_pin_stripped[:50]}...")

            # 移除Pin标记，保留前后内容
            modified_input = before_pin + after_pin

    # 处理其他标记
    for tag in special_tags:
        # 优先处理会立即返回的特殊标记（不包含Pin）
        if tag == "Summary":
            # 直接使用全量总结
            summary = agent._summarize_and_clear_history(trigger_reason="用户指令触发")
            memory_tags_prompt = agent.memory_manager.prepare_memory_tags_prompt()
            prompt = ""
            if summary:
                # 将摘要和记忆标签设置为新会话的初始提示
                prompt = summary + "\n" + memory_tags_prompt
            else:
                # 即使没有摘要，也确保设置记忆标签作为新会话的初始提示
                prompt = memory_tags_prompt
            return prompt, True
        elif tag == "Clear":
            agent.clear_history()
            return "", True
        elif tag == "ShowPin":
            if agent.pin_content and agent.pin_content.strip():
                PrettyOutput.auto_print(f"📌 当前固定内容:\n{agent.pin_content}")
            else:
                PrettyOutput.auto_print("📌 当前没有固定内容")
            return "", True
        elif tag == "ClearPin":
            agent.pin_content = ""
            PrettyOutput.auto_print("🧹 已清理固定内容")
            return "", True
        elif tag == "ClearGoal":
            # 清空当前目标，立即返回（类似 ClearPin）
            agent.goal_content = ""
            PrettyOutput.auto_print("🧹 已清理当前目标")
            return "", True
        elif tag == "Goal":
            # 设置/替换当前目标：提取 '<Goal>' 之后、下一个命令标记之前的内容；
            # 同消息多个 '<Goal>' 的内容以换行合并为一个 goal_content；
            # 合并结果整体替换 agent.goal_content（跨消息替换语义）；
            # 移除 '<Goal>' 标记本身，保留前后文本（与 Pin 行为一致）。
            # 注意：必须基于原始 user_input 收集标记位置——Pin 处理在 for 循环
            # 之前已修改 modified_input（截断内容/移除标记），若基于它解析会
            # 丢失 Goal 标记或把 Pin 内容吞并进 goal。
            if tag in processed_tag:
                # 同消息多个 '<Goal>' 只处理一次（首次已合并全部内容）
                continue
            processed_tag.add(tag)
            goal_marker = "'<Goal>'"
            goal_parts = []
            # 收集所有 '<Goal>' 标记位置（基于原始 user_input）
            goal_positions = []
            search_from = 0
            while True:
                pos = user_input.find(goal_marker, search_from)
                if pos == -1:
                    break
                goal_positions.append(pos)
                search_from = pos + len(goal_marker)
            # 每个标记之后到下一个命令标记之前的内容
            for i, pos in enumerate(goal_positions):
                seg_start = pos + len(goal_marker)
                if i + 1 < len(goal_positions):
                    seg_end = goal_positions[i + 1]
                else:
                    seg_end = len(user_input)
                seg = user_input[seg_start:seg_end]
                # 截止到下一个命令标记之前
                next_marker_match = re.search(r"'<([^>]+)>'", seg)
                if next_marker_match:
                    seg = seg[: next_marker_match.start()]
                seg_stripped = seg.strip()
                if seg_stripped:
                    goal_parts.append(seg_stripped)
            if goal_parts:
                agent.goal_content = "\n".join(goal_parts)
                PrettyOutput.auto_print(
                    f"🎯 已设置当前目标: {agent.goal_content[:50]}..."
                )
            else:
                agent.goal_content = ""
                PrettyOutput.auto_print("🎯 已清空当前目标（无内容）")
            # 移除所有 '<Goal>' 标记，保留前后文本
            modified_input = modified_input.replace(goal_marker, "")
            continue
        elif tag == "ToolUsage":
            agent.set_addon_prompt(agent.get_tool_usage_prompt())
            continue
        elif tag == "ReloadConfig":
            load_config()
            return "", True
        elif tag == "PrintConfig":
            config = get_global_config_data()
            PrettyOutput.auto_print("=== 全局配置 (YAML 格式) ===")
            try:
                # 转换为普通字典以便 YAML 序列化
                config_dict = dict(config)
                yaml_output = yaml.safe_dump(
                    config_dict,
                    default_flow_style=False,
                    allow_unicode=True,
                    sort_keys=False,
                )
                PrettyOutput.auto_print(yaml_output)
            except Exception as e:
                PrettyOutput.auto_print(f"⚠️  YAML 序列化失败：{e}")
                PrettyOutput.auto_print(f"降级输出（字符串格式）:\n{config}")
            return "", True

        elif tag == "SetConfig":
            tag_marker = "'<SetConfig>'"
            tag_index = modified_input.find(tag_marker)
            if tag_index == -1:
                PrettyOutput.auto_print("❌ SetConfig 命令格式错误")
                return "", True

            # 提取标签后的参数部分
            arg_str = modified_input[tag_index + len(tag_marker) :].strip()

            if not arg_str:
                PrettyOutput.auto_print(
                    "❌ 用法：'<SetConfig>' key.path = value\n"
                    "示例：\n"
                    "  '<SetConfig>' llm_group = \"nebulacoder_v8_0\"\n"
                    "  '<SetConfig>' ENV.http_proxy = \"http://proxy:8080\"\n"
                    "  '<SetConfig>' build_validation_timeout = 60\n"
                    "  '<SetConfig>' TEMP_KEY delete"
                )
                return "", True

            config = get_global_config_data()

            try:
                # 检查是否是 delete 操作
                if arg_str.rstrip().endswith(" delete"):
                    key_path = arg_str.rsplit(" delete", 1)[0].strip()
                    if not key_path:
                        PrettyOutput.auto_print("❌ 错误：delete 操作需要指定 key 路径")
                        return "", True

                    # 删除嵌套键
                    success, message = _delete_nested_config(config, key_path)
                    if success:
                        PrettyOutput.auto_print(f"✅ 已删除配置：{key_path}")
                    else:
                        PrettyOutput.auto_print(f"❌ {message}")
                    return "", True

                # 解析 key = value 格式（只分割第一个 '='）
                if "=" not in arg_str:
                    PrettyOutput.auto_print(
                        "❌ 错误：缺少 '=' 分隔符，正确格式：key.path = value"
                    )
                    return "", True

                key_part, value_part = arg_str.split("=", 1)
                key_path = key_part.strip()
                value_str = value_part.strip()

                if not key_path:
                    PrettyOutput.auto_print("❌ 错误：key 不能为空")
                    return "", True

                # 安全解析值
                value = _safe_parse_value(value_str)

                # 设置嵌套键
                success, message = _set_nested_config(config, key_path, value)
                if success:
                    PrettyOutput.auto_print(
                        f"✅ 已设置配置：{key_path} = {repr(value)}"
                    )
                    # 运行中修改模型组/代理节点后上报网关，使 Agent 列表展示的配置与真实运行状态一致
                    if key_path == "llm_group" and isinstance(value, str):
                        _report_agent_config_change({"llm_group": value})
                    elif key_path == "proxy_node" and isinstance(value, str):
                        _report_agent_config_change({"proxy_node": value})
                else:
                    PrettyOutput.auto_print(f"❌ {message}")

            except Exception as e:
                PrettyOutput.auto_print(f"❌ 解析错误：{e}")

            return "", True
        elif tag == "QuickConfig":
            from jarvis.jarvis_utils.quick_config import run_quick_config

            try:
                run_quick_config()
            except Exception as e:
                PrettyOutput.auto_print(f"❌ 快速配置失败: {e}")
            return "", True
        elif tag == "LLMAdd":
            from jarvis.jarvis_platform_manager.main import llm_add

            try:
                llm_add()
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 添加LLM配置失败: {e}")
            return "", True
        elif tag == "LLMDelete":
            from jarvis.jarvis_platform_manager.main import llm_delete

            try:
                llm_delete(name=None)
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 删除LLM配置失败: {e}")
            return "", True
        elif tag == "LLMUpdate":
            from jarvis.jarvis_platform_manager.main import llm_update

            try:
                llm_update(name=None)
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 更新LLM配置失败: {e}")
            return "", True
        elif tag == "LLMGroupAdd":
            from jarvis.jarvis_platform_manager.main import group_add

            try:
                group_add(name=None)
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 添加模型组失败: {e}")
            return "", True
        elif tag == "LLMGroupDelete":
            from jarvis.jarvis_platform_manager.main import group_delete

            try:
                group_delete(name=None)
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 删除模型组失败: {e}")
            return "", True
        elif tag == "LLMGroupUpdate":
            from jarvis.jarvis_platform_manager.main import group_update

            try:
                group_update(name=None)
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 更新模型组失败: {e}")
            return "", True
        elif tag == "LLMGroupSet":
            from jarvis.jarvis_platform_manager.main import group_set

            try:
                group_set(name=None)
            except Exception as e:
                if "Exit" not in str(type(e).__name__):
                    PrettyOutput.auto_print(f"❌ 设置模型组失败: {e}")
            return "", True
        elif tag == "Shell":
            # 直接打开交互式 Shell 终端（与 Alt+T 功能相同）
            from jarvis.jarvis_utils.input import execute_shell_in_terminal

            execute_shell_in_terminal(agent)
            return "", True
        elif tag == "AddDir":
            tag_marker = "'<AddDir>'"
            tag_index = modified_input.find(tag_marker)
            inline_arg = ""
            if tag_index != -1:
                inline_arg = modified_input[tag_index + len(tag_marker) :].strip()
            if not inline_arg:
                PrettyOutput.auto_print(
                    "❌ AddDir 仅支持内联参数形式，例如：'<AddDir>' /path/to/dir"
                )
                return "", True
            target_dir = inline_arg.strip().strip('"').strip("'")
            if add_additional_completion_dir(target_dir):
                PrettyOutput.auto_print(f"✅ 已添加附加补全目录: {target_dir}")
            else:
                PrettyOutput.auto_print(f"❌ 目录不存在或不可用: {target_dir}")
            return "", True
        elif tag == "OrganizeAgents":
            # 交互式获取编排文件路径（支持多行输入，每行一个路径）
            from jarvis.jarvis_utils.input import get_multiline_input

            # 自动发现插件声明的编排流水线模板，让用户无需手动查找文件路径
            plugin_orchestrations = []
            try:
                from jarvis.jarvis_utils.config import get_plugin_orchestrations

                plugin_orchestrations = get_plugin_orchestrations()
            except Exception:
                plugin_orchestrations = []

            if plugin_orchestrations:
                PrettyOutput.auto_print(
                    "📋 检测到以下插件编排模板（可直接输入编号选择，或输入自定义路径）："
                )
                for idx, orch in enumerate(plugin_orchestrations, start=1):
                    plugin_tag = f"[{orch['plugin']}] " if orch.get("plugin") else ""
                    desc = orch.get("description") or ""
                    PrettyOutput.auto_print(
                        f"  {idx}. {plugin_tag}{orch['name']}"
                        + (f" — {desc}" if desc else "")
                    )
                    PrettyOutput.auto_print(f"     路径: {orch['file']}")
                PrettyOutput.auto_print(
                    "请输入编排文件路径或编号（每行一个，输入空行结束）："
                )
            else:
                PrettyOutput.auto_print(
                    "请输入编排文件路径（每行一个，输入空行结束）："
                )
            file_paths_input = get_multiline_input("编排文件路径")
            if not file_paths_input:
                PrettyOutput.auto_print("❌ 未输入编排文件路径")
                return "", True

            # 解析多行输入，从内容中自动提取文件路径
            # 支持格式：
            #   - 纯路径：/path/to/file.yaml
            #   - 带前缀：Administrator：/path/to/file.yaml
            #   - 带引号："/path/to/file.yaml" 或 '/path/to/file.yaml'
            #   - 带说明：请使用 /path/to/file.yaml 这个文件
            file_paths = []
            for line in file_paths_input.strip().split("\n"):
                line = line.strip()
                if not line:
                    continue
                # 0. 支持直接输入插件编排模板编号（如 "1"、"2"）
                if plugin_orchestrations and line.isdigit():
                    num = int(line)
                    if 1 <= num <= len(plugin_orchestrations):
                        file_paths.append(plugin_orchestrations[num - 1]["file"])
                        continue
                # 尝试从行中提取文件路径
                # 1. 先尝试匹配带引号的路径
                quoted_match = re.search(r'["\']([^"\']+\.ya?ml)["\']', line)
                if quoted_match:
                    file_paths.append(quoted_match.group(1))
                    continue
                # 2. 尝试匹配绝对路径或 home 路径（/path/to/file.yaml 或 ~/path/to/file.yaml）
                abs_match = re.search(
                    r'(?:^|[\s：:])((/[^\s：:"\']+\.ya?ml)|(~/[^\s：:"\']+\.ya?ml))',
                    line,
                )
                if abs_match:
                    file_paths.append(abs_match.group(1))
                    continue
                # 3. 尝试匹配相对路径（如 ./path/file.yaml 或 ../path/file.yaml）
                rel_match = re.search(
                    r'(?:^|[\s：:])((\.{1,2}/[^\s：:"\']+\.ya?ml))', line
                )
                if rel_match:
                    file_paths.append(rel_match.group(1))
                    continue
                # 4. 尝试匹配 Windows 路径（如 C:\\path\\file.yaml）
                win_match = re.search(
                    r'(?:^|[\s：:])(([A-Za-z]:[\\/][^\s：:"\']+\.ya?ml))', line
                )
                if win_match:
                    file_paths.append(win_match.group(1))
                    continue
                # 5. 最后尝试：整行就是路径（去除引号和空白后）
                cleaned = line.strip().strip('"').strip("'").strip()
                if cleaned and (cleaned.endswith(".yaml") or cleaned.endswith(".yml")):
                    file_paths.append(cleaned)

            if not file_paths:
                PrettyOutput.auto_print("❌ 未输入有效的编排文件路径")
                return "", True

            # 读取并合并所有编排文件
            all_agents_config = []
            for file_path in file_paths:
                if not os.path.isfile(file_path):
                    PrettyOutput.auto_print(f"❌ 编排文件不存在: {file_path}")
                    continue

                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        content = f.read()
                    orchestration = yaml.safe_load(content)
                except Exception as e:
                    PrettyOutput.auto_print(f"❌ 读取编排文件失败: {file_path} - {e}")
                    continue

                if (
                    not orchestration
                    or not isinstance(orchestration, dict)
                    or "agents" not in orchestration
                ):
                    PrettyOutput.auto_print(
                        f"❌ 编排文件格式错误：{file_path} 缺少 'agents' 列表"
                    )
                    continue

                agents_config = orchestration["agents"]
                if not isinstance(agents_config, list) or not agents_config:
                    PrettyOutput.auto_print(
                        f"❌ 编排文件格式错误：{file_path} 'agents' 必须是非空列表"
                    )
                    continue

                all_agents_config.extend(agents_config)

            if not all_agents_config:
                PrettyOutput.auto_print("❌ 没有有效的编排配置")
                return "", True

            agents_config = all_agents_config

            # 批量创建 Agent
            from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool

            if not GatewayManagerTool.check():
                PrettyOutput.auto_print("❌ Web Gateway 未连接，无法创建 Agent")
                return "", True

            gateway = GatewayManagerTool()
            success_count = 0
            fail_count = 0
            results = []

            for i, agent_cfg in enumerate(agents_config):
                if not isinstance(agent_cfg, dict):
                    PrettyOutput.auto_print(f"⚠️ 第 {i + 1} 个 Agent 配置格式错误，跳过")
                    fail_count += 1
                    continue

                agent_name = agent_cfg.get("name", f"agent_{i + 1}")
                # 编排系统统一按 type:agent（jvs）创建，不再读取编排文件中的 type 字段；
                # 旧编排文件即使带 type 字段也忽略（向后兼容）。
                agent_type = "agent"
                working_dir = os.path.abspath(
                    os.path.expanduser(agent_cfg.get("working_dir", os.getcwd()))
                )

                # 必填字段校验
                if not working_dir:
                    PrettyOutput.auto_print(
                        f"⚠️ Agent '{agent_name}' 缺少必填字段 working_dir，跳过"
                    )
                    fail_count += 1
                    continue

                try:
                    result = gateway._create_agent(
                        agent_type=agent_type,
                        working_dir=working_dir,
                        name=agent_name,
                        llm_group=agent_cfg.get("llm_group"),
                        tool_group=agent_cfg.get("tool_group"),
                        config_file=agent_cfg.get("config_file"),
                        task=agent_cfg.get("task"),
                        additional_args=agent_cfg.get("additional_args"),
                        worktree=bool(agent_cfg.get("worktree", False)),
                        quick_mode=bool(agent_cfg.get("quick_mode", False)),
                        no_interaction_mode=bool(
                            agent_cfg.get("no_interaction_mode", False)
                        ),
                        # 跨节点/代理/访问控制透传；owner 归属由 gateway_manager
                        # 自动推断为当前 Agent 的 owner，与编排文件作者无关
                        node_id=agent_cfg.get("node_id"),
                        proxy_node=agent_cfg.get("proxy_node"),
                        access_acl=agent_cfg.get("access_acl"),
                    )
                    if result.get("success"):
                        success_count += 1
                        results.append([agent_name, agent_type, working_dir, "✅ 成功"])
                        PrettyOutput.auto_print(f"✅ Agent '{agent_name}' 创建成功")
                    else:
                        fail_count += 1
                        error_msg = result.get("stderr", "未知错误")
                        results.append(
                            [agent_name, agent_type, working_dir, f"❌ {error_msg}"]
                        )
                        PrettyOutput.auto_print(
                            f"❌ Agent '{agent_name}' 创建失败: {error_msg}"
                        )
                except Exception as e:
                    fail_count += 1
                    results.append(
                        [agent_name, agent_type, working_dir, f"❌ 异常: {e}"]
                    )
                    PrettyOutput.auto_print(f"❌ Agent '{agent_name}' 创建异常: {e}")

            # 输出汇总
            _print_markdown_table(
                f"📋 Agent 编排结果 (成功: {success_count}, 失败: {fail_count})",
                ["名称", "类型", "工作目录", "状态"],
                results,
            )
            return "", True
        elif tag == "ListRule":
            # 列出所有规则及其状态
            # 使用 agent 的 rules_manager 实例，而不是创建新实例
            # 这样可以正确获取已加载的规则状态
            rules_manager = agent.rules_manager
            rules_info = rules_manager.get_all_rules_with_status()

            if not rules_info:
                PrettyOutput.auto_print("📋 未找到任何规则")
            else:
                # 构建 markdown 表格
                headers = ["规则名称", "内容预览", "文件路径", "状态"]
                rows = []
                for rule_name, preview, is_loaded, file_path in rules_info:
                    if len(file_path) > 37:
                        file_path = file_path[:37] + "..."
                    status = "✅ 已激活" if is_loaded else "🔴 未激活"
                    rows.append([rule_name, preview, file_path, status])

                _print_markdown_table("📋 所有可用规则", headers, rows)
                PrettyOutput.auto_print(
                    f"总计: {len(rules_info)} 个规则", timestamp=None
                )

            return "", True
        elif tag == "UnloadRule":
            # 卸载已加载的规则
            loaded_rules = list(agent.rules_manager.loaded_rules)
            if not loaded_rules:
                _print_markdown_table(
                    "📋 已加载的规则", ["序号", "规则名称"], [["-", "无"]]
                )
                PrettyOutput.auto_print("⚠️  没有已加载的规则")
                return "", True

            # 构建表格数据
            rows = []
            for i, rule in enumerate(loaded_rules, 1):
                rows.append([str(i), rule])

            _print_markdown_table("📋 已加载的规则", ["序号", "规则名称"], rows)

            # 获取用户选择的序号
            idx_str = get_single_line_input(
                "请输入要卸载的规则序号（多个用逗号分隔，如 1,3,5）："
            )
            if not idx_str.strip():
                PrettyOutput.auto_print("❌ 未输入序号，操作已取消")
                return "", True

            # 解析并卸载
            try:
                indices = [int(x.strip()) for x in idx_str.split(",")]
                unloaded = []
                for idx in indices:
                    if 1 <= idx <= len(loaded_rules):
                        rule_to_unload = loaded_rules[idx - 1]
                        agent.rules_manager.unload_rule(rule_to_unload)
                        unloaded.append(rule_to_unload)
                    else:
                        PrettyOutput.auto_print(f"⚠️  无效序号：{idx}")

                if unloaded:
                    PrettyOutput.auto_print(
                        f"✅ 已卸载 {len(unloaded)} 个规则：{', '.join(unloaded)}"
                    )
                else:
                    PrettyOutput.auto_print("❌ 没有成功卸载任何规则")
            except ValueError:
                PrettyOutput.auto_print("❌ 输入格式错误，请输入数字序号")

            return "", True
        elif tag == "ClearRules":
            # 清空所有已加载的规则（保留默认规则）
            loaded_rules = list(agent.rules_manager.loaded_rules)
            if not loaded_rules:
                PrettyOutput.auto_print("📋 没有已加载的规则")
                return "", True

            # 遍历卸载所有规则
            count = 0
            for rule in loaded_rules:
                agent.rules_manager.unload_rule(rule)
                count += 1

            PrettyOutput.auto_print(f"✅ 已清空 {count} 个规则")
            return "", True
        elif tag == "SaveSession":
            # 检查是否允许使用SaveSession命令
            if not getattr(agent, "allow_savesession", False):
                PrettyOutput.auto_print("⚠️ SaveSession 命令仅在 jvs/jca 主程序中可用。")
                return "", True
            if agent.save_session():
                PrettyOutput.auto_print("✅ 会话已成功保存。")
            else:
                PrettyOutput.auto_print("❌ 保存会话失败。")
            return "", True
        elif tag == "RestoreSession":
            # 检查是否允许使用RestoreSession命令
            if not getattr(agent, "allow_savesession", False):
                PrettyOutput.auto_print(
                    "⚠️ RestoreSession 命令仅在 jvs/jca 主程序中可用。"
                )
                return "", True
            if agent.restore_session():
                PrettyOutput.auto_print("✅ 会话已成功恢复。")
            else:
                PrettyOutput.auto_print("❌ 恢复会话失败。")
            return "", True
        elif tag == "ListSessions":
            # 列出所有已保存的会话文件

            sessions = agent.session._parse_session_files()

            if not sessions:
                PrettyOutput.auto_print("📋 未找到已保存的会话文件。")
            else:
                PrettyOutput.auto_print(f"📋 找到 {len(sessions)} 个会话文件：")
                for idx, (file_path, timestamp, session_name, _, auto_save) in enumerate(
                    sessions, 1
                ):
                    # 获取文件大小
                    try:
                        file_size = os.path.getsize(file_path)
                        size_str = f"({file_size / 1024:.1f} KB)"
                    except OSError:
                        size_str = "(未知大小)"

                    # 格式化时间戳显示
                    if timestamp:
                        # 时间戳格式：YYYYMMDD_HHMMSS
                        try:
                            dt = datetime.strptime(timestamp, "%Y%m%d_%H%M%S")
                            time_str = dt.strftime("%Y-%m-%d %H:%M:%S")
                        except ValueError:
                            time_str = timestamp
                    else:
                        time_str = "(无时间戳)"

                    auto_str = " [自动保存]" if auto_save else ""
                    PrettyOutput.auto_print(f"  {idx}. {os.path.basename(file_path)}{auto_str}")
                    PrettyOutput.auto_print(f"     时间: {time_str}  大小: {size_str}")
            return "", True
        elif tag == "Quiet":
            agent.set_non_interactive(True)
            PrettyOutput.auto_print("🔇 已切换到无人值守模式（非交互模式）")
            modified_input = modified_input.replace("'<Quiet>'", "")
            continue
        elif tag == "AutoComplete":
            agent.set_non_interactive(True)
            agent.return_control_on_auto_complete = True
            PrettyOutput.auto_print(
                "🤖 已切换到自动完成模式：Agent 完成后将恢复交互并把控制权交还给用户"
            )
            modified_input = modified_input.replace("'<AutoComplete>'", "")
            continue
        elif tag == "FixToolCall":
            # 处理修复工具调用的命令
            if not agent._last_response_content:
                PrettyOutput.auto_print("⚠️ 没有找到需要修复的工具调用内容")
                return "", True

            PrettyOutput.auto_print("🔧 正在构造修复提示词...")
            error_msg = "用户请求手动修复工具调用"

            # 导入提示词构造函数

            # 获取工具使用说明
            tool_usage = agent.get_tool_usage_prompt()

            # 构造修复提示词
            fix_prompt = build_fix_prompt(
                agent._last_response_content, error_msg, tool_usage
            )

            return fix_prompt, False
        elif tag == "SwitchModelGroup":
            # 处理切换模型组命令（主/子 Agent 均可用，用于模型故障时自救）
            if not getattr(agent, "allow_model_switch", True):
                PrettyOutput.auto_print("⚠️ SwitchModelGroup 命令已被禁用。")
                return "", True

            if switch_model_group(agent):
                PrettyOutput.auto_print("✅ 模型组切换成功。")
            else:
                PrettyOutput.auto_print("❌ 模型组切换失败或已取消。")
            return "", True
        elif tag == "SwitchModel":
            # 处理切换模型命令（在当前模型组的三个模型之间切换，主/子 Agent 均可用）
            if not getattr(agent, "allow_model_switch", True):
                PrettyOutput.auto_print("⚠️ SwitchModel 命令已被禁用。")
                return "", True

            if switch_model(agent):
                PrettyOutput.auto_print("✅ 模型切换成功。")
            else:
                PrettyOutput.auto_print("❌ 模型切换失败或已取消。")
            return "", True
        elif tag == "SwitchProxyNode":
            # 处理切换节点代理命令（主/子 Agent 均可用，用于代理节点故障时自救）
            if not getattr(agent, "allow_model_switch", True):
                PrettyOutput.auto_print("⚠️ SwitchProxyNode 命令已被禁用。")
                return "", True

            if switch_proxy_node(agent):
                PrettyOutput.auto_print("✅ 节点代理切换成功。")
            else:
                PrettyOutput.auto_print("❌ 节点代理切换失败或已取消。")
            return "", True
        elif tag == "SubAgent":
            # 启动子Agent执行任务，执行完毕后询问用户是否将结果反馈给当前Agent
            try:
                from jarvis.jarvis_tools.sub_agent import SubAgentTool
                from jarvis.jarvis_utils.input import get_multiline_input

                tag_marker = "'<SubAgent>'"
                tag_index = modified_input.find(tag_marker)
                if tag_index == -1:
                    PrettyOutput.auto_print("❌ Agent 命令格式错误")
                    return "", True

                # 调用多行输入获取任务描述
                PrettyOutput.auto_print(
                    "🤖 启动子Agent，请输入任务描述（Ctrl+C 取消）："
                )
                try:
                    task_desc = get_multiline_input("请输入子Agent的任务描述")
                    if not task_desc:
                        PrettyOutput.auto_print("⚠️  未输入任务描述，已取消")
                        return "", True
                except KeyboardInterrupt:
                    PrettyOutput.auto_print("⚠️  用户取消输入")
                    return "", True

                PrettyOutput.auto_print(f"🤖 启动子Agent执行任务：{task_desc[:50]}...")

                # 使用 SubAgentTool 创建子Agent
                sub_agent_tool = SubAgentTool()
                result = sub_agent_tool.execute(
                    {
                        "task": task_desc,
                        "name": "UserSubAgent",
                        "background": f"用户通过 @Agent 命令启动子任务。当前工作目录: {os.getcwd()}",
                        "agent": agent,
                    }
                )

                if result.get("success"):
                    stdout = result.get("stdout", "任务执行完成")
                    PrettyOutput.auto_print("✅ 子Agent任务执行完成")
                    PrettyOutput.auto_print(
                        f"📋 执行结果:\n{stdout[:500]}"
                        + ("..." if len(stdout) > 500 else "")
                    )

                    # 询问用户是否将结果反馈给当前Agent
                    from jarvis.jarvis_utils.input import user_confirm

                    if user_confirm(
                        "是否将子Agent的结果反馈给当前Agent？",
                        default=True,
                    ):
                        # 将结果作为提示词返回给当前Agent处理
                        return (
                            f"\n\n用户使用子Agent执行了任务：{task_desc}\n\n子Agent返回的结果是：\n{stdout}",
                            False,
                        )
                    else:
                        PrettyOutput.auto_print("ℹ️ 子Agent结果未反馈给当前Agent")
                        return "", True
                else:
                    stderr = result.get("stderr", "未知错误")
                    PrettyOutput.auto_print(f"❌ 子Agent执行失败: {stderr}")
                    return "", True

            except Exception as exc:
                PrettyOutput.auto_print(f"❌ 启动子Agent失败: {str(exc)}")
                return "", True
        elif tag == "Init":
            # 启动子Agent分析项目并生成.jarvis/rule.md项目综述文件
            try:
                from jarvis.jarvis_tools.sub_agent import SubAgentTool

                PrettyOutput.auto_print("🚀 启动子Agent分析项目并生成项目综述...")

                # 使用 SubAgentTool 创建子Agent
                sub_agent_tool = SubAgentTool()
                result = sub_agent_tool.execute(
                    {
                        "task": "你是项目分析专家。请严格按以下全局分析中的原则与操作步骤执行：\n'<rule:builtin:development_workflow/init_project.md>'\n\n你的任务是深入分析当前项目，生成一份结构化的项目综述文件，并用 write_file 工具将其写入 .jarvis/rules/rule.md 文件。\n\n具体要求：分析当前项目的目录结构、技术栈、架构设计、核心模块、构建方式、测试方式等，生成一份项目综述文件，写入到 .jarvis/rules/rule.md 文件中。综述应包含：项目概述、技术栈、目录结构说明、核心模块说明、构建与运行方式、测试方式、关键配置等。请用 write_file 工具将内容写入 .jarvis/rules/rule.md 文件。",
                        "name": "InitProjectAgent",
                        "background": f"用户通过 @Init 命令启动项目综述生成。当前工作目录: {os.getcwd()}",
                        "agent": agent,
                    }
                )

                if result.get("success"):
                    stdout = result.get("stdout", "项目综述生成完成")
                    PrettyOutput.auto_print("✅ 项目综述生成完成")
                    PrettyOutput.auto_print(
                        f"📋 执行结果:\n{stdout[:500]}"
                        + ("..." if len(stdout) > 500 else "")
                    )
                else:
                    stderr = result.get("stderr", "未知错误")
                    PrettyOutput.auto_print(f"❌ 项目综述生成失败: {stderr}")

            except Exception as exc:
                PrettyOutput.auto_print(f"❌ 启动项目综述Agent失败: {str(exc)}")

            return "", True
        elif tag == "TestCase":
            # 启动子Agent分析项目需求并生成文本化测试用例
            try:
                from jarvis.jarvis_tools.sub_agent import SubAgentTool

                PrettyOutput.auto_print("🚀 启动子Agent分析项目需求并生成测试用例...")

                # 使用 SubAgentTool 创建子Agent
                sub_agent_tool = SubAgentTool()
                result = sub_agent_tool.execute(
                    {
                        "task": "你是测试用例设计专家。请严格按以下内置规则中的原则与操作步骤执行：\n'<rule:builtin:development_workflow/generate_testcase.md>'\n\n你的任务是深入分析当前项目的需求文档与代码接口，生成结构化的文本化测试用例，用于指导后续集成测试开发。\n\n具体要求：分析当前项目的需求文档、Spec文件（.jarvis/rules/spec/目录下）、代码接口定义，生成一份文本化测试用例文件，用于指导后续集成测试开发。测试用例应覆盖：功能测试、边界条件测试、异常处理测试、接口兼容性测试。每个测试用例需包含：用例编号、用例名称、前置条件、测试步骤、预期结果、优先级。请用 write_file 工具将测试用例写入 .jarvis/rules/spec/test_cases.md 文件。",
                        "name": "TestCaseAgent",
                        "background": f"用户通过 @TestCase 命令启动测试用例生成。当前工作目录: {os.getcwd()}",
                        "agent": agent,
                    }
                )

                if result.get("success"):
                    stdout = result.get("stdout", "测试用例生成完成")
                    PrettyOutput.auto_print("✅ 测试用例生成完成")
                    PrettyOutput.auto_print(
                        f"📋 执行结果:\n{stdout[:500]}"
                        + ("..." if len(stdout) > 500 else "")
                    )
                else:
                    stderr = result.get("stderr", "未知错误")
                    PrettyOutput.auto_print(f"❌ 测试用例生成失败：{stderr}")

            except Exception as exc:
                PrettyOutput.auto_print(f"❌ 启动测试用例Agent失败：{str(exc)}")

            return "", True
        elif tag == "SubCodeAgent":
            # 启动子CodeAgent执行代码任务，执行完毕后询问用户是否将结果反馈给当前Agent
            try:
                from jarvis.jarvis_tools.sub_code_agent import SubCodeAgentTool
                from jarvis.jarvis_utils.input import get_multiline_input

                tag_marker = "'<SubCodeAgent>'"
                tag_index = modified_input.find(tag_marker)
                if tag_index == -1:
                    PrettyOutput.auto_print("❌ SubCodeAgent 命令格式错误")
                    return "", True

                # 调用多行输入获取任务描述
                PrettyOutput.auto_print(
                    "💻 启动子CodeAgent，请输入任务描述（Ctrl+C 取消）："
                )
                try:
                    task_desc = get_multiline_input("请输入子CodeAgent的任务描述")
                    if not task_desc:
                        PrettyOutput.auto_print("⚠️  未输入任务描述，已取消")
                        return "", True
                except KeyboardInterrupt:
                    PrettyOutput.auto_print("⚠️  用户取消输入")
                    return "", True

                # 使用 SubCodeAgentTool 创建子CodeAgent
                sub_code_agent_tool = SubCodeAgentTool()
                result = sub_code_agent_tool.execute(
                    {
                        "task": task_desc,
                        "name": "UserSubCodeAgent",
                        "background": f"用户通过 @SubCodeAgent 命令启动子代码任务。当前工作目录: {os.getcwd()}",
                        "agent": agent,
                    }
                )

                if result.get("success"):
                    stdout = result.get("stdout", "任务执行完成")
                    PrettyOutput.auto_print("✅ 子CodeAgent任务执行完成")
                    PrettyOutput.auto_print(
                        f"📋 执行结果:\n{stdout[:500]}"
                        + ("..." if len(stdout) > 500 else "")
                    )

                    # 询问用户是否将结果反馈给当前Agent
                    from jarvis.jarvis_utils.input import user_confirm

                    if user_confirm(
                        "是否将子CodeAgent的结果反馈给当前Agent？",
                        default=True,
                    ):
                        # 将结果作为提示词返回给当前Agent处理
                        return (
                            f"\n\n用户使用子CodeAgent执行了任务：{task_desc}\n\n子CodeAgent返回的结果是：\n{stdout}",
                            False,
                        )
                    else:
                        PrettyOutput.auto_print("ℹ️ 子CodeAgent结果未反馈给当前Agent")
                        return "", True
                else:
                    stderr = result.get("stderr", "未知错误")
                    PrettyOutput.auto_print(f"❌ 子CodeAgent执行失败: {stderr}")
                    return "", True

            except Exception as exc:
                PrettyOutput.auto_print(f"❌ 启动子CodeAgent失败: {str(exc)}")
                return "", True
        elif tag == "Btw":
            # 处理临时聊天命令，不干扰主 agent 上下文
            try:
                PrettyOutput.auto_print("💬 进入临时聊天模式（输入 /bye 或空行退出）")
                chat_with_model("")
                PrettyOutput.auto_print("✅ 已返回主 Agent")
            except Exception as exc:
                PrettyOutput.auto_print(f"❌ 聊天失败: {str(exc)}")
            return "", True
        elif tag == "Commit":
            # 处理代码提交命令（需在 git 仓库中执行）
            try:
                find_git_root()
            except Exception:
                PrettyOutput.auto_print("⚠️ Commit 命令需在 git 仓库中执行。")
                return "", True

            PrettyOutput.auto_print("📝 正在提交代码...")

            # 获取当前的 end commit
            end_commit = get_latest_commit_hash()

            # 获取或创建 GitManager
            git_manager = getattr(agent, "git_manager", None)
            if git_manager is None:
                git_manager = GitManager(os.getcwd())

            # 获取提交历史
            start_commit = getattr(agent, "start_commit", None)
            if start_commit is None:
                # 非 code agent（或获取不到起始 commit）：从 HEAD 往前找第一个
                # 非 CheckPoint 提交作为初始起点，把此前 CodeAgent 留下的临时
                # 提交一并压缩为正式提交，避免临时提交残留历史。
                start_commit = find_recent_non_checkout_commit()
                if start_commit:
                    PrettyOutput.auto_print(
                        f"ℹ️ 检测到 CheckPoint 临时提交，从 {start_commit[:7]} 起压缩为正式提交"
                    )
                    commits = git_manager.show_commit_between(start_commit, end_commit)
                    post_process_func = getattr(
                        getattr(agent, "post_process_manager", None),
                        "post_process_modified_files",
                        None,
                    )
                    if post_process_func is None:
                        post_process_func = lambda *args, **kwargs: None  # noqa: E731

                    git_manager.handle_commit_confirmation(
                        commits,
                        start_commit,
                        prefix=getattr(agent, "prefix", ""),
                        suffix=getattr(agent, "suffix", ""),
                        agent=agent,
                        post_process_func=post_process_func,
                        skip_confirm=True,
                    )
                else:
                    # 全新仓库（无任何非 CheckPoint 提交）：直接提交当前工作区变更
                    from jarvis.jarvis_git_utils.git_commiter import GitCommitTool

                    git_commiter = GitCommitTool()
                    git_commiter.execute(
                        {
                            "prefix": getattr(agent, "prefix", ""),
                            "suffix": getattr(agent, "suffix", ""),
                            "agent": agent,
                            "llm_group": get_llm_group(),
                        }
                    )
            else:
                # 任务期间可能已有正式提交（用户手动提交或此前 <Commit> 产生）。
                # 先把任务起始点前移到最后一个非临时提交，避免后续
                # handle_commit_confirmation 的 reset --mixed 误伤这些正式提交。
                new_start = advance_start_commit(start_commit)
                if new_start and new_start != start_commit:
                    start_commit = new_start
                    agent.start_commit = new_start
                    PrettyOutput.auto_print(
                        f"ℹ️ 检测到正式提交，任务起始点已更新为 {new_start[:7]}"
                    )

                commits = git_manager.show_commit_between(start_commit, end_commit)

                # 调用 handle_commit_confirmation 处理提交确认
                # 使用 agent 中存储的 prefix/suffix，不需要额外的后处理函数
                post_process_func = getattr(
                    getattr(agent, "post_process_manager", None),
                    "post_process_modified_files",
                    None,
                )
                if post_process_func is None:
                    post_process_func = lambda *args, **kwargs: None  # noqa: E731

                git_manager.handle_commit_confirmation(
                    commits,
                    start_commit,
                    prefix=getattr(agent, "prefix", ""),
                    suffix=getattr(agent, "suffix", ""),
                    agent=agent,
                    post_process_func=post_process_func,
                    skip_confirm=True,
                )

            # 提交完成后自动保存会话
            if getattr(agent, "allow_savesession", False):
                if agent.save_session():
                    PrettyOutput.auto_print("✅ 会话已成功保存。")
                else:
                    PrettyOutput.auto_print("❌ 保存会话失败。")

            # 返回提示信息，将追加到 addon_prompt
            return (
                "\n\n**🔖 代码已提交**：之前的任务目标已完成，代码已成功提交。\n\n**⚠️ 重要提示**：\n- 之前的目标已经完成，不用再关注\n- 代码走查时不用走查之前的修改\n- 请根据用户的新需求开始新的任务目标\n",
                True,
            )

        elif tag == "GitPush":
            # 处理GitPush命令，推送代码到远端
            try:
                find_git_root()
            except Exception:
                PrettyOutput.auto_print("⚠ 当前目录不在 Git 仓库中，无法推送代码")
                return "", True

            PrettyOutput.auto_print("🚀 正在推送代码到所有远端...")
            try:
                from jarvis.jarvis_tools.execute_script import ScriptTool

                if sys.platform == "win32":
                    interpreter = "powershell"
                    content = (
                        "$remotes = git remote; "
                        "if (-not $remotes) { Write-Output 'NO_REMOTE'; exit 0 }; "
                        "$branch = git branch --show-current; "
                        "$failed = @(); "
                        "foreach ($r in $remotes) { "
                        'Write-Output "=== PUSH $r ==="; '
                        "git push $r; "
                        "if ($LASTEXITCODE -ne 0) { "
                        "if ($branch) { git push $r $branch }; "
                        "if ($LASTEXITCODE -ne 0) { $failed += $r } "
                        "} "
                        "}; "
                        "if ($failed.Count -gt 0) { "
                        "Write-Output (\"FAILED_REMOTES: \" + ($failed -join ', ')); exit 1 } "
                        "else { Write-Output 'ALL_PUSH_OK' }"
                    )
                else:
                    interpreter = "bash"
                    content = (
                        "remotes=$(git remote); "
                        "if [ -z \"$remotes\" ]; then echo 'NO_REMOTE'; exit 0; fi; "
                        "branch=$(git branch --show-current); "
                        "failed=''; "
                        "for r in $remotes; do "
                        'echo "=== PUSH $r ==="; '
                        'git push "$r" || { '
                        'if [ -n "$branch" ]; then git push "$r" "$branch"; fi; '
                        "}; "
                        'if [ $? -ne 0 ]; then failed="$failed $r"; fi; '
                        "done; "
                        'if [ -n "$failed" ]; then '
                        'echo "FAILED_REMOTES:$failed"; exit 1; '
                        "else echo 'ALL_PUSH_OK'; fi"
                    )

                script_tool = ScriptTool()
                result = script_tool.execute(
                    {
                        "interpreter": interpreter,
                        "content": content,
                        "execution_mode": "interactive",
                    }
                )
                stdout = result.get("stdout", "") or ""
                stderr = result.get("stderr", "") or ""
                if result.get("success"):
                    if "NO_REMOTE" in stdout:
                        PrettyOutput.auto_print("⚠ 未配置任何远端仓库，无需推送")
                    else:
                        PrettyOutput.auto_print("✅ 代码已推送到所有远端")
                        if stdout.strip():
                            PrettyOutput.auto_print(stdout.strip())
                else:
                    PrettyOutput.auto_print("❌ 部分或全部远端推送失败")
                    if stdout.strip():
                        PrettyOutput.auto_print(stdout.strip())
                    if stderr.strip():
                        PrettyOutput.auto_print(stderr.strip())
            except Exception as e:
                PrettyOutput.auto_print(f"❌ 代码推送异常: {e}")
            return "", True

        elif tag == "Pin":
            # Pin标记已在前面处理，跳过
            continue
        elif tag == "Diff":
            # 处理Diff命令，显示从start_commit到当前的变更

            # 检查agent是否有start_commit属性
            if not hasattr(agent, "start_commit"):
                PrettyOutput.auto_print("⚠️ 当前Agent没有start_commit属性，无法显示变更")
                return "", True

            start_commit = agent.start_commit
            if not start_commit:
                PrettyOutput.auto_print("⚠️ start_commit为空，无法显示变更")
                return "", True

            # 获取当前commit
            end_commit = get_latest_commit_hash()
            if not end_commit:
                PrettyOutput.auto_print("⚠️ 无法获取当前commit")
                return "", True

            # 获取diff
            PrettyOutput.auto_print(
                f"📊 正在获取从 {start_commit[:8]} 到 {end_commit[:8]} 的变更..."
            )
            diff_text = get_diff_between_commits(start_commit, end_commit)

            if not diff_text:
                PrettyOutput.auto_print("✅ 没有变更")
                return "", True

            # 显示diff
            PrettyOutput.auto_print("📝 变更内容:")
            visualize_diff_enhanced(diff_text, mode="side_by_side")
            return "", True

        elif tag == "InstallSkill":
            import subprocess

            tag_marker = "'<InstallSkill>'"
            tag_index = modified_input.find(tag_marker)
            inline_arg = ""
            if tag_index != -1:
                inline_arg = modified_input[tag_index + len(tag_marker) :].strip()
            if not inline_arg:
                PrettyOutput.auto_print(
                    "❌ InstallSkill 需要参数，用法：\n"
                    "  '<InstallSkill>' https://github.com/user/repo  # 从远程仓库安装\n"
                    "  '<InstallSkill>' /path/to/local/skill        # 从本地路径安装（软链接）"
                )
                return "", True

            skill_path = inline_arg.strip().strip('"').strip("'")
            skills_dir = os.path.join(
                os.path.expanduser("~"), ".jarvis", "rules", "skills"
            )
            os.makedirs(skills_dir, exist_ok=True)

            # 判断是远程链接还是本地路径
            if skill_path.startswith(("http://", "https://", "git@", "ssh://")):
                # 远程仓库：git clone
                # 从URL提取仓库名作为目录名
                repo_name = skill_path.rstrip("/").split("/")[-1]
                if repo_name.endswith(".git"):
                    repo_name = repo_name[:-4]
                target_dir = os.path.join(skills_dir, repo_name)

                if os.path.exists(target_dir):
                    PrettyOutput.auto_print(f"❌ Skill 目录已存在: {target_dir}")
                    return "", True

                try:
                    PrettyOutput.auto_print(
                        f"📦 正在从远程仓库安装 Skill: {skill_path}"
                    )
                    result = subprocess.run(
                        ["git", "clone", skill_path, target_dir],
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    if result.returncode == 0:
                        PrettyOutput.auto_print(f"✅ Skill 安装成功: {target_dir}")
                    else:
                        # clone 失败时清理目录
                        if os.path.exists(target_dir):
                            import shutil

                            shutil.rmtree(target_dir, ignore_errors=True)
                        PrettyOutput.auto_print(
                            f"❌ git clone 失败: {result.stderr.strip()}"
                        )
                except subprocess.TimeoutExpired:
                    if os.path.exists(target_dir):
                        import shutil

                        shutil.rmtree(target_dir, ignore_errors=True)
                    PrettyOutput.auto_print("❌ git clone 超时（120秒）")
                except Exception as e:
                    if os.path.exists(target_dir):
                        import shutil

                        shutil.rmtree(target_dir, ignore_errors=True)
                    PrettyOutput.auto_print(f"❌ 安装失败: {e}")
            elif (
                os.path.isabs(skill_path)
                or skill_path.startswith("./")
                or skill_path.startswith("../")
            ):
                # 本地路径：创建软链接
                if not os.path.exists(skill_path):
                    PrettyOutput.auto_print(f"❌ 本地路径不存在: {skill_path}")
                    return "", True

                # 获取链接名（使用路径最后一段目录名）
                link_name = os.path.basename(os.path.normpath(skill_path))
                link_path = os.path.join(skills_dir, link_name)

                if os.path.exists(link_path) or os.path.islink(link_path):
                    PrettyOutput.auto_print(f"❌ Skill 链接已存在: {link_path}")
                    return "", True

                try:
                    abs_skill_path = os.path.abspath(skill_path)
                    if os.name == "nt":
                        # Windows: use copy instead of symlink
                        import shutil

                        if os.path.isdir(abs_skill_path):
                            shutil.copytree(abs_skill_path, link_path)
                        else:
                            shutil.copy2(abs_skill_path, link_path)
                        PrettyOutput.auto_print(
                            f"✅ Skill 文件复制成功: {link_path} <- {abs_skill_path}"
                        )
                    else:
                        os.symlink(abs_skill_path, link_path)
                        PrettyOutput.auto_print(
                            f"✅ Skill 软链接创建成功: {link_path} -> {abs_skill_path}"
                        )
                except Exception as e:
                    PrettyOutput.auto_print(f"❌ 创建链接/复制失败: {e}")
            else:
                PrettyOutput.auto_print(
                    "❌ 无效的参数，请提供远程仓库链接（http/https/ssh）或本地绝对路径"
                )

            return "", True
        elif tag == "Review":
            # 处理Review命令，执行单次代码审查
            # 检查是否为CodeAgent
            agent_type = getattr(agent, "_agent_type", "agent")
            if agent_type != "code_agent":
                PrettyOutput.auto_print(
                    "⚠ Review 命令仅支持 CodeAgent，当前 Agent 不支持代码审查"
                )
                return "", True

            # 调用 review 工具执行单次审查（复用工具逻辑，而非直接 CodeReviewer）
            from jarvis.jarvis_tools.review import ReviewTool

            result = ReviewTool().run_review(agent)

            # 审查通过，直接返回
            if result.get("ok", True):
                return "", True

            # 审查有问题，询问用户是否将问题反馈到下一轮对话
            issues = result.get("issues", [])
            if not issues:
                return "", True

            from jarvis.jarvis_utils.input import user_confirm

            if user_confirm(
                "是否将审查发现的问题反馈到下一轮对话进行修复？",
                default=True,
            ):
                # 使用CodeReviewer构建修复prompt
                from jarvis.jarvis_code_agent.code_reviewer import CodeReviewer

                review_prompt = CodeReviewer.build_review_fix_prompt(result)
                return review_prompt, False
            else:
                PrettyOutput.auto_print("ℹ️ 用户选择不反馈审查问题")
                return "", True

        elif tag == "SetMaxToken":
            # 处理SetMaxToken命令，设置最大输入Token数
            value_str = get_single_line_input(
                "请输入最大输入Token数（<200000则设为200000，0则删除限制）："
            )
            if value_str is None:
                return "", True
            try:
                value = int(value_str.strip())
            except ValueError:
                PrettyOutput.auto_print("❌ 无效的输入，请输入一个整数")
                return "", True
            if value == 0:
                os.environ.pop("JARVIS_MAX_INPUT_TOKEN_COUNT", None)
                PrettyOutput.auto_print("✅ 已删除最大输入Token数限制")
            else:
                if value < 200000:
                    value = 200000
                    PrettyOutput.auto_print("⚠ 输入值小于200000，已自动设置为200000")
                os.environ["JARVIS_MAX_INPUT_TOKEN_COUNT"] = str(value)
                PrettyOutput.auto_print(f"✅ 最大输入Token数已设置为 {value}")
            return "", True
        elif tag == "C2RustConfig":
            # 处理C2RustConfig命令，管理转译配置
            try:
                from jarvis.jarvis_c2rust.cli import config as c2rust_config  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-c2rust，请先执行: pip install jarvis-c2rust"
                )
                return "", True
            from pathlib import Path
            from jarvis.jarvis_utils.input import user_confirm, get_multiline_input

            PrettyOutput.auto_print("📋 C2Rust配置管理")

            # 询问操作类型
            action = (
                get_single_line_input("操作类型 [config/show/clear]: ").strip().lower()
            )

            if action == "show":
                # 显示当前配置
                c2rust_config(show=True)
                return "", True
            elif action == "clear":
                # 清空配置
                if user_confirm("确认清空配置？", default=False):
                    c2rust_config(clear=True)
                return "", True
            elif action == "config" or action == "":
                # 配置模式
                # 询问头文件路径（可选）
                files_input = get_single_line_input(
                    "头文件路径（多个用逗号分隔，留空跳过）: "
                ).strip()
                files = None
                if files_input:
                    files = [Path(f.strip()) for f in files_input.split(",")]

                # 询问根符号列表（可选）
                root_syms = get_single_line_input(
                    "根符号列表（逗号分隔，留空跳过）: "
                ).strip()
                root_list_syms = root_syms if root_syms else None

                # 询问禁用库列表（可选）
                disabled_libs_input = get_single_line_input(
                    "禁用库列表（逗号分隔，留空跳过）: "
                ).strip()
                disabled_libs = disabled_libs_input if disabled_libs_input else None

                # 询问附加说明（可选，多行）
                additional_notes = get_multiline_input("附加说明（输入空行结束）")

                # 询问是否启用FFI验证（可选，confirm）
                enable_ffi = user_confirm("启用FFI导出验证？", default=True)

                try:
                    c2rust_config(
                        files=files,
                        root_list_syms=root_list_syms,
                        disabled_libs=disabled_libs,
                        additional_notes=additional_notes,
                        enable_ffi_export_validation=enable_ffi,
                    )
                except Exception as e:
                    PrettyOutput.auto_print(f"❌ C2Rust配置失败: {e}")
                return "", True
            else:
                PrettyOutput.auto_print(f"❌ 未知的操作类型: {action}")
                return "", True
        elif tag == "C2RustRun":
            # 处理C2RustRun命令，执行转译流水线
            try:
                from jarvis.jarvis_c2rust.cli import run as c2rust_run  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-c2rust，请先执行: pip install jarvis-c2rust"
                )
                return "", True
            from jarvis.jarvis_utils.input import user_confirm

            PrettyOutput.auto_print("🚀 C2Rust转译流水线")

            # 询问模型组（可选）
            llm_group = get_single_line_input("模型组名称（留空使用默认）: ").strip()
            llm_group = llm_group if llm_group else None

            # 询问最大重试次数（默认0）
            max_retries_input = get_single_line_input(
                "最大重试次数 [0=不限制]: "
            ).strip()
            max_retries = int(max_retries_input) if max_retries_input else 0

            # 询问是否交互模式（默认false）
            interactive = user_confirm("启用交互模式？", default=False)

            # 询问是否重置状态（默认false）
            reset = user_confirm("重置状态从头开始？", default=False)

            # 询问是否快速模式（默认true）
            quick_mode = user_confirm("启用快速模式？", default=True)

            try:
                c2rust_run(
                    llm_group=llm_group,
                    max_retries=max_retries,
                    interactive=interactive,
                    reset=reset,
                    quick_mode=quick_mode,
                )
            except Exception as e:
                PrettyOutput.auto_print(f"❌ C2Rust转译失败: {e}")
            return "", True
        elif tag == "C2RustVerify":
            # 处理C2RustVerify命令，验证功能对齐
            try:
                from jarvis.jarvis_c2rust.cli import verify as c2rust_verify  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-c2rust，请先执行: pip install jarvis-c2rust"
                )
                return "", True
            from jarvis.jarvis_utils.input import user_confirm

            PrettyOutput.auto_print("🔍 C2Rust功能验证")

            # 询问模型组（可选）
            llm_group = get_single_line_input("模型组名称（留空使用默认）: ").strip()
            llm_group = llm_group if llm_group else None

            # 询问最大迭代次数（默认10）
            max_iterations_input = get_single_line_input("最大迭代次数 [10]: ").strip()
            max_iterations = int(max_iterations_input) if max_iterations_input else 10

            # 询问是否交互模式（默认false）
            interactive = user_confirm("启用交互模式？", default=False)

            # 询问是否快速模式（默认true）
            quick_mode = user_confirm("启用快速模式？", default=True)

            try:
                c2rust_verify(
                    llm_group=llm_group,
                    max_iterations=max_iterations,
                    interactive=interactive,
                    quick_mode=quick_mode,
                )
            except Exception as e:
                PrettyOutput.auto_print(f"❌ C2Rust验证失败: {e}")
            return "", True
        elif tag == "SecConfig":
            # 处理SecConfig命令，管理安全扫描配置
            try:
                from jarvis.jarvis_sec.cli import config as sec_config  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-sec，请先执行: pip install jarvis-sec"
                )
                return "", True
            from jarvis.jarvis_utils.input import user_confirm

            PrettyOutput.auto_print("🔒 安全扫描配置管理")

            # 询问操作类型
            action = (
                get_single_line_input("操作类型 [config/show/clear]: ").strip().lower()
            )

            if action == "show":
                sec_config(show=True)
                return "", True
            elif action == "clear":
                if user_confirm("确认清空配置？", default=False):
                    sec_config(clear=True)
                return "", True
            elif action == "config" or action == "":
                # 配置模式
                # 询问扫描目标
                target = get_single_line_input(
                    "扫描目标（文件或目录路径，留空跳过）: "
                ).strip()
                target = target if target else None

                # 询问语言过滤
                languages = get_single_line_input(
                    "语言过滤（逗号分隔如c,cpp,rust，留空跳过）: "
                ).strip()
                languages = languages if languages else None

                # 询问排除目录
                exclude_dirs = get_single_line_input(
                    "排除目录（逗号分隔，留空跳过）: "
                ).strip()
                exclude_dirs = exclude_dirs if exclude_dirs else None

                # 询问输出格式
                output_format = get_single_line_input(
                    "输出格式 [csv/markdown]: "
                ).strip()
                output_format = output_format if output_format else None

                # 询问输出文件
                output_file = get_single_line_input(
                    "输出文件路径（留空跳过）: "
                ).strip()
                output_file = output_file if output_file else None

                # 询问聚类限制
                cluster_limit_input = get_single_line_input("聚类限制 [50]: ").strip()
                cluster_limit = (
                    int(cluster_limit_input) if cluster_limit_input else None
                )

                # 询问是否启用二次验证
                enable_verification = user_confirm("启用二次验证？", default=True)

                # 询问是否强制记忆
                force_save_memory = user_confirm("强制使用记忆？", default=False)

                # 询问模型组
                llm_group = get_single_line_input(
                    "模型组名称（留空使用默认）: "
                ).strip()
                llm_group = llm_group if llm_group else None

                try:
                    sec_config(
                        target=target,
                        languages=languages,
                        exclude_dirs=exclude_dirs,
                        output_format=output_format,
                        output_file=output_file,
                        cluster_limit=cluster_limit,
                        enable_verification=enable_verification,
                        force_save_memory=force_save_memory,
                        llm_group=llm_group,
                    )
                except Exception as e:
                    PrettyOutput.auto_print(f"❌ Sec配置失败: {e}")
                return "", True
            else:
                PrettyOutput.auto_print(f"❌ 未知的操作类型: {action}")
                return "", True
        elif tag == "SecAnalyze":
            # 处理SecAnalyze命令，从JSON分析安全问题
            try:
                from jarvis.jarvis_sec.cli import analyze as sec_analyze  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-sec，请先执行: pip install jarvis-sec"
                )
                return "", True
            from jarvis.jarvis_utils.input import user_confirm

            PrettyOutput.auto_print("📊 从JSON分析安全问题")

            # 询问输入文件（必填）
            input_file = get_single_line_input("JSON文件路径: ").strip()
            if not input_file:
                PrettyOutput.auto_print("❌ 必须提供JSON文件路径")
                return "", True

            # 询问输出格式
            output_format = get_single_line_input("输出格式 [csv/markdown]: ").strip()
            output_format = output_format if output_format else None

            # 询问输出文件
            output_file = get_single_line_input("输出文件路径（留空跳过）: ").strip()
            output_file = output_file if output_file else None

            # 询问聚类限制
            cluster_limit_input = get_single_line_input("聚类限制 [50]: ").strip()
            cluster_limit = int(cluster_limit_input) if cluster_limit_input else None

            # 询问是否启用二次验证
            enable_verification = user_confirm("启用二次验证？", default=True)

            # 询问是否强制记忆
            force_save_memory = user_confirm("强制使用记忆？", default=False)

            try:
                sec_analyze(
                    input=input_file,
                    output_format=output_format,
                    output_file=output_file,
                    cluster_limit=cluster_limit,
                    enable_verification=enable_verification,
                    force_save_memory=force_save_memory,
                )
            except Exception as e:
                PrettyOutput.auto_print(f"❌ Sec分析失败: {e}")
            return "", True
        elif tag == "SecHeuristic":
            # 处理SecHeuristic命令，启发式安全扫描
            try:
                from jarvis.jarvis_sec.cli import heuristic as sec_heuristic  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-sec，请先执行: pip install jarvis-sec"
                )
                return "", True

            PrettyOutput.auto_print("🔍 启发式安全扫描")

            # 询问扫描目标（必填）
            target = get_single_line_input("扫描目标（文件或目录路径）: ").strip()
            if not target:
                PrettyOutput.auto_print("❌ 必须提供扫描目标")
                return "", True

            # 询问输出格式
            output_format = get_single_line_input("输出格式 [json/markdown]: ").strip()
            output_format = output_format if output_format else "json"

            # 询问输出文件
            output_file = get_single_line_input(
                "输出文件路径（留空输出到终端）: "
            ).strip()
            output_file = output_file if output_file else None

            # 询问规则过滤
            rules = get_single_line_input(
                "规则过滤（逗号分隔如unsafe_api,buffer_overflow，留空跳过）: "
            ).strip()
            rules = rules if rules else None

            try:
                sec_heuristic(
                    target=target,
                    output_format=output_format,
                    output_file=output_file,
                    rules=rules,
                )
            except Exception as e:
                PrettyOutput.auto_print(f"❌ Sec启发式扫描失败: {e}")
            return "", True
        elif tag == "SecScan":
            # 处理SecScan命令，执行安全扫描
            try:
                from jarvis.jarvis_sec.cli import scan as sec_scan  # ty: ignore[unresolved-import]
            except ImportError:
                PrettyOutput.auto_print(
                    "❌ 未安装 jarvis-sec，请先执行: pip install jarvis-sec"
                )
                return "", True

            PrettyOutput.auto_print("🔒 执行安全扫描")
            PrettyOutput.auto_print("从配置文件读取配置，如需修改请使用 SecConfig 命令")

            try:
                sec_scan()
            except Exception as e:
                PrettyOutput.auto_print(f"❌ Sec扫描失败: {e}")
            return "", True
        elif tag == "Cat":
            # 处理Cat命令，查看文件内容
            from jarvis.jarvis_utils.input import get_multiline_input

            PrettyOutput.auto_print("🐱 查看文件内容")
            PrettyOutput.auto_print("请输入文件路径（支持相对路径和绝对路径）:")

            # 使用多行输入获取文件路径
            file_path = _extract_file_path(
                get_multiline_input("输入文件路径，按Enter确认")
            )

            if not file_path:
                PrettyOutput.auto_print("⚠️ 未输入文件路径，操作已取消")
                return "", True

            # 处理路径
            if not os.path.isabs(file_path):
                # 相对路径，基于当前工作目录
                file_path = os.path.join(os.getcwd(), file_path)

            # 检查文件是否存在
            if not os.path.exists(file_path):
                PrettyOutput.auto_print(f"❌ 文件不存在: {file_path}")
                return "", True

            if not os.path.isfile(file_path):
                PrettyOutput.auto_print(f"❌ 不是文件: {file_path}")
                return "", True

            # 读取文件内容
            try:
                # 检测文件大小，超过1MB提示用户
                file_size = os.path.getsize(file_path)
                if file_size > 1024 * 1024:  # 1MB
                    PrettyOutput.auto_print(
                        f"⚠️ 文件较大 ({file_size / 1024 / 1024:.2f} MB)，读取可能需要一些时间..."
                    )

                # 尝试多种编码读取文件
                encodings = ["utf-8", "gbk", "gb2312", "latin1"]
                content = None
                used_encoding = None

                for encoding in encodings:
                    try:
                        with open(file_path, "r", encoding=encoding) as f:
                            content = f.read()
                        used_encoding = encoding
                        break
                    except (UnicodeDecodeError, UnicodeError):
                        continue

                if content is None:
                    # 如果所有编码都失败，尝试二进制模式读取
                    with open(file_path, "rb") as f:
                        content = f.read().decode("utf-8", errors="replace")
                    used_encoding = "binary (with replacement)"

                # 显示文件信息
                PrettyOutput.auto_print(f"📄 文件: {file_path}")
                PrettyOutput.auto_print(f"📊 大小: {file_size} 字节")
                PrettyOutput.auto_print(f"🔤 编码: {used_encoding}")

                # 显示文件内容
                # 自动识别文件语言：markdown 前端直接渲染，代码文件前端高亮
                PrettyOutput.auto_print(content, lang=_detect_file_lang(file_path, content))
                PrettyOutput.auto_print("✅ 文件读取完成")

            except Exception as e:
                PrettyOutput.auto_print(f"❌ 读取文件失败: {e}")

            return "", True
        # 检查自定义输入处理器
        if tag in _custom_tag_handlers:
            try:
                handler = _custom_tag_handlers[tag]
                result = handler(user_input, agent, tag)
                if isinstance(result, tuple) and len(result) == 2:
                    return result
                PrettyOutput.auto_print(
                    f"⚠ 自定义输入处理器 '<{tag}>' 返回值格式错误，应为 (str, bool)"
                )
            except Exception as e:
                PrettyOutput.auto_print(f"❌ 自定义输入处理器 '<{tag}>' 执行失败: {e}")
            return "", True

        # 处理普通替换标记
        if tag in replace_map:
            processed_tag.add(tag)
            if (
                "append" in replace_map[tag]
                and replace_map[tag]["append"]
                and tag not in processed_tag
            ):
                modified_input = modified_input.replace(f"'<{tag}>'", "")
                add_on_prompt += replace_map[tag]["template"] + "\n"
            else:
                modified_input = modified_input.replace(
                    f"'<{tag}>'", replace_map[tag]["template"]
                )
        elif tag.startswith("plugin:"):
            # 处理 plugin:xxx 格式的插件手动加载标记
            if tag not in processed_tag:
                plugin_name = tag[7:]  # 去掉 "plugin:" 前缀
                processed_tag.add(tag)
                # 先移除标记本身，确保即使加载异常也不会把标记当普通文本传给模型
                modified_input = modified_input.replace(f"'<{tag}>'", "")

                ok, msg = _load_plugin_manually(plugin_name, agent)
                if ok:
                    PrettyOutput.auto_print(msg)
                else:
                    PrettyOutput.auto_print(f"⚠ {msg}")
        elif tag.startswith("rule:"):
            if tag not in processed_tag:
                rule_name = tag[5:]  # 去掉 "rule:" 前缀
                processed_tag.add(tag)

                # 加载规则：调用 RulesManager.load_rule()
                # 使用 Agent 已有的 rules_manager 实例，而不是创建新的
                # Agent 一定存在 rules_manager 属性，直接使用
                rules_manager = agent.rules_manager
                loaded = rules_manager.load_rule(rule_name)

                if loaded:
                    # 将加载的规则添加到 agent.loaded_rule_names
                    if not hasattr(agent, "loaded_rule_names"):
                        agent.loaded_rule_names = set()
                    agent.loaded_rule_names.add(rule_name)
                    PrettyOutput.auto_print(f"🟢 已加载规则: {rule_name}")

                    # 从已加载的规则缓存中获取内容
                    rule_content = rules_manager._loaded_rules.get(rule_name)
                    if rule_content:
                        separator = "\n" + "=" * 50 + "\n"
                        modified_input = modified_input.replace(
                            f"'<{tag}>'", f"<rule>\n{rule_content}\n</rule>{separator}"
                        )

    # 设置附加提示词并返回处理后的内容
    agent.set_addon_prompt(add_on_prompt)

    # 【新增】恢复发送人前缀，确保agent对话中保留发送人信息
    if _sender_prefix and not modified_input.startswith(_sender_prefix):
        modified_input = _sender_prefix + modified_input

    return modified_input, False


def get_platform_type_from_agent(agent: Any) -> str:
    """根据 Agent 的 _model_type 属性返回平台类型

    参数:
        agent: Agent 实例

    返回:
        str: 平台类型，'smart'、'normal' 或 'cheap'
    """
    return getattr(agent, "_model_type", "normal")


def list_model_groups() -> Optional[List[Tuple[str, str, str, str, str]]]:
    """列出所有可用的模型组

    返回:
        Optional[List[Tuple[str, str, str, str, str]]]: 模型组列表，每个元素为 (group_name, smart_model, normal_model, cheap_model, eval_model)
    """

    model_groups = _get_global_config().get("llm_groups", {})
    if not isinstance(model_groups, dict) or not model_groups:
        PrettyOutput.auto_print("📋 未找到任何模型组配置")
        return None

    groups = []
    for group_name, group_config in model_groups.items():
        if isinstance(group_config, dict):
            # 获取各平台的模型名称
            smart_model = group_config.get("smart_llm", "-")
            normal_model = group_config.get("normal_llm", "-")
            cheap_model = group_config.get("cheap_llm", "-")
            # 未配置结构化评估模型时显示为 "-"
            eval_model = group_config.get("eval_llm", "-")
            groups.append(
                (group_name, smart_model, normal_model, cheap_model, eval_model)
            )

    return groups


def check_context_limit(
    agent: Any, new_model_group: str, platform_type: str = "normal"
) -> Tuple[bool, str]:
    """检查当前对话是否超出新模型的上下文限制

    参数:
        agent: Agent 实例
        new_model_group: 新模型组名称
        platform_type: 平台类型 ('normal' 或 'smart')

    返回:
        Tuple[bool, str]: (是否可以切换, 原因说明)
    """
    model_groups = _get_global_config().get("llm_groups", {})
    if not isinstance(model_groups, dict):
        return False, "模型组配置不存在"

    group_config = model_groups.get(new_model_group)
    if not isinstance(group_config, dict):
        return False, f"模型组 '{new_model_group}' 不存在"

    # 获取当前对话的 token 数
    current_tokens = 0
    if hasattr(agent, "model"):
        # 从 model 获取所有消息并计算 token
        try:
            messages_text = str(agent.model.get_messages())
            current_tokens = get_context_token_count(messages_text)
        except Exception:
            # 如果无法计算，使用粗略估计
            current_tokens = 0

    # 根据平台类型获取对应的 token 限制
    if platform_type == "smart":
        token_limit_key = "smart_max_input_token_count"
    else:
        token_limit_key = "max_input_token_count"

    # 从模型组配置中获取 token 限制
    token_limit = group_config.get(token_limit_key)
    if token_limit is None:
        # 尝试从 llms 引用中获取
        normal_llm = group_config.get("normal_llm")
        if normal_llm:
            llms = _get_global_config().get("llms", {})
            llm_config = llms.get(normal_llm, {})
            token_limit = llm_config.get("max_input_token_count")

    if token_limit is None:
        # 使用默认限制
        token_limit = 200000

    # 检查是否超出限制（留出 10% 的余量）
    if current_tokens > token_limit * 0.9:
        return (
            False,
            f"当前对话 ({current_tokens} tokens) 超出新模型限制 ({token_limit} tokens) 的 90%",
        )

    return (
        True,
        f"当前对话 ({current_tokens} tokens) 在新模型限制 ({token_limit} tokens) 范围内",
    )


def switch_platform_type(
    agent: Any,
    platform_type: str,
    preserve_model_group: bool = True,
    sync_other_agents: bool = True,
) -> bool:
    """切换平台类型（smart/normal/cheap），保持或更新模型组

    参数:
        agent: Agent 实例
        platform_type: 平台类型 ('smart', 'normal', 或 'cheap')
        preserve_model_group: 是否保持当前模型组不变（默认True）
        sync_other_agents: 是否同步重建同进程内其他正在运行 Agent 的模型
            （默认True）。模型组、代理节点等均为进程内全局配置，重建当前
            Agent 的 model 后，其他 Agent（如父 Agent）仍持有旧 model 实例，
            会导致 base_url（构造时静态固化）与动态注入的认证头（每次调用
            实时读全局配置）不一致，进而请求被网关以 INVALID_TOKEN 拒绝。
            因此默认同步；_sync_other_running_agents_models 内部调用本函数
            时须传 False 以避免递归。

    返回:
        bool: 是否切换成功
    """
    try:
        # 保存旧模型的消息
        old_messages = agent.model.get_messages()

        # 重新创建模型
        platform_registry = PlatformRegistry()
        if platform_type == "smart":
            agent.model = platform_registry.get_smart_platform()
        elif platform_type == "cheap":
            agent.model = platform_registry.get_cheap_platform()
        else:
            agent.model = platform_registry.get_normal_platform()

        agent.model.set_suppress_output(False)
        agent.model.agent = agent

        # 将旧消息设置到新模型
        if old_messages:
            agent.model.set_messages(old_messages)

        # 将新模型设置到现有的 session 中
        agent.session.model = agent.model

        # 同步重建其他正在运行 Agent 的模型，避免全局配置变更（模型组/代理节点）
        # 后其他 Agent 仍持有旧 model 导致 base_url 与认证头不一致
        if sync_other_agents:
            _sync_other_running_agents_models(agent)

        return True
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 切换平台类型失败: {e}")
        return False


def _sync_other_running_agents_models(current_agent: Any) -> None:
    """同步重建同进程内其他正在运行 Agent 的模型实例。

    模型组（llm_group）是进程内全局配置，切换后仅重建当前 Agent 的 model
    会导致其他正在运行的 Agent（如父 Agent、嵌套调用的 Agent）仍持有旧模型。
    这里遍历运行栈，用各 Agent 自身的 _model_type 重建其 model，并保留对话历史。
    """
    import jarvis.jarvis_utils.globals as jglobals

    seen = set()
    for agent_name in jglobals.running_agent_stack:
        other = jglobals.global_agents.get(agent_name)
        if other is None or other is current_agent or id(other) in seen:
            continue
        seen.add(id(other))
        try:
            # 传 sync_other_agents=False：本函数本身即为同步逻辑，
            # 避免 switch_platform_type 内部再次触发同步导致无限递归。
            switch_platform_type(
                other,
                get_platform_type_from_agent(other),
                sync_other_agents=False,
            )
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠️ 同步重建 Agent '{agent_name}' 模型失败: {e}"
            )


def perform_switch(
    agent: Any, new_model_group: str, platform_type: str = "normal"
) -> bool:
    """执行模型组切换

    参数:
        agent: Agent 实例
        new_model_group: 新模型组名称
        platform_type: 平台类型 ('normal' 或 'smart')

    返回:
        bool: 是否切换成功
    """
    try:
        # 更新全局配置
        set_llm_group(new_model_group)

        # 使用通用的平台类型切换函数
        # （switch_platform_type 内部已同步重建其他正在运行 Agent 的模型，
        #  因为模型组是进程内全局配置，父 Agent 等也须一并更新）
        result = switch_platform_type(agent, platform_type, preserve_model_group=False)
        if result:
            agent._model_type = platform_type
            # 上报网关，使 Agent 列表展示的模型组与真实运行状态一致
            _report_agent_config_change({"llm_group": new_model_group})
        return result
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 切换模型组失败: {e}")
        return False


def switch_model_group(agent: Any) -> bool:
    """切换模型组的主函数

    参数:
        agent: Agent 实例

    返回:
        bool: 是否切换成功
    """
    # 获取当前模型组
    current_group = get_llm_group() or "(未设置)"
    PrettyOutput.auto_print(f"📌 当前模型组: {current_group}")

    # 列出所有模型组
    groups = list_model_groups()
    if not groups:
        return False

    # 检查fzf是否可用
    import shutil

    fzf_available = shutil.which("fzf") is not None

    # 显示模型组列表（仅在fzf不可用时打印markdown表格）
    if not fzf_available:
        headers = ["编号", "模型组名称", "Smart", "Normal", "Cheap", "Eval"]
        rows = []
        for idx, (
            group_name,
            smart_model,
            normal_model,
            cheap_model,
            eval_model,
        ) in enumerate(groups, 1):
            rows.append(
                [
                    str(idx),
                    group_name,
                    smart_model,
                    normal_model,
                    cheap_model,
                    eval_model,
                ]
            )
        _print_markdown_table("📋 可用模型组", headers, rows)
        PrettyOutput.auto_print("")
    # 用户选择（使用交互式选择器）
    # 在fzf模式下显示详细信息，单行输入模式下显示简单名称
    if fzf_available:
        # fzf模式下显示详细信息
        choice_names = [
            f"{group_name} (Smart: {smart_model}, Normal: {normal_model}, Cheap: {cheap_model}, Eval: {eval_model})"
            for group_name, smart_model, normal_model, cheap_model, eval_model in groups
        ]
    else:
        # 单行输入模式下显示简单名称
        choice_names = [group_name for group_name, *_ in groups]

    selected = get_choice("请选择模型组:", choice_names)

    # 处理取消情况（fzf按Esc或输入空字符串）
    if not selected:
        PrettyOutput.auto_print("🚫 已取消切换")
        return False

    # 提取选择的模型组名称（移除fzf模式下的详细信息）
    if fzf_available:
        # 从详细字符串中提取模型组名称
        selected_group_name = selected.split(" (")[0]
    else:
        selected_group_name = selected

    # 查找选择的模型组索引
    choice_idx = -1
    for idx, (group_name, *_) in enumerate(groups):
        if group_name == selected_group_name:
            choice_idx = idx
            break

    if choice_idx == -1:
        PrettyOutput.auto_print("❌ 选择无效")
        return False

    new_group = groups[choice_idx][0]

    # 执行切换逻辑
    try:
        # 检查是否与当前模型组相同
        if new_group == current_group:
            PrettyOutput.auto_print("⚠️ 当前已使用该模型组")
            return False

        # 获取平台类型
        platform_type = get_platform_type_from_agent(agent)

        # 检查上下文限制
        can_switch, reason = check_context_limit(agent, new_group, platform_type)
        if not can_switch:
            PrettyOutput.auto_print(f"⚠️ {reason}")
            PrettyOutput.auto_print("🚫 已取消切换")
            return False
        else:
            PrettyOutput.auto_print(f"✅ {reason}")

        # 执行切换
        PrettyOutput.auto_print(f"🔄 正在切换到模型组 '{new_group}'...")
        if perform_switch(agent, new_group, platform_type):
            PrettyOutput.auto_print(f"✅ 已成功切换到模型组 '{new_group}'")
            # 设置手动切换标记，禁用后续自动切换
            agent._manual_model_switch = True
            return True
        else:
            return False
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 切换失败: {e}")
        return False


def _check_context_and_compress_if_needed(
    agent: Any, target_platform_type: str
) -> bool:
    """检查切换到目标模型时是否会超出上下文限制，如果会则触发压缩

    参数:
        agent: Agent 实例
        target_platform_type: 目标模型类型（smart/normal/cheap）

    返回:
        bool: 如果上下文检查通过（或压缩成功）返回True，否则返回False
    """
    try:
        from jarvis.jarvis_utils.config import (
            get_max_input_token_count,
            get_smart_max_input_token_count,
            get_cheap_max_input_token_count,
        )

        # 获取目标模型的上下文限制
        if target_platform_type == "smart":
            target_max_tokens = get_smart_max_input_token_count()
        elif target_platform_type == "cheap":
            target_max_tokens = get_cheap_max_input_token_count()
        else:  # normal
            target_max_tokens = get_max_input_token_count()

        # 获取当前使用的 token 数
        current_used_tokens = agent.model.get_used_token_count()

        # 如果当前使用的 token 数超过目标模型的限制，触发压缩
        if current_used_tokens > target_max_tokens:
            PrettyOutput.auto_print(
                f"⚠️ 当前上下文 ({current_used_tokens} tokens) 超出目标模型限制 ({target_max_tokens} tokens)"
            )
            PrettyOutput.auto_print("🔄 正在触发上下文压缩...")

            # 触发压缩
            compression_success = agent._adaptive_compression()
            if not compression_success:
                PrettyOutput.auto_print("❌ 上下文压缩失败，无法切换到目标模型")
                return False

            # 压缩后重新检查
            new_used_tokens = agent.model.get_used_token_count()
            if new_used_tokens > target_max_tokens:
                PrettyOutput.auto_print(
                    f"❌ 压缩后上下文 ({new_used_tokens} tokens) 仍超出目标模型限制 ({target_max_tokens} tokens)"
                )
                return False

            PrettyOutput.auto_print(
                f"✅ 压缩成功，当前上下文: {new_used_tokens} tokens"
            )

        return True
    except Exception as e:
        PrettyOutput.auto_print(f"⚠️ 上下文检查失败: {e}")
        # 检查失败时允许继续切换（保持原有行为）
        return True


def switch_model(agent: Any) -> bool:
    """在当前模型组的三个模型（smart/normal/cheap）之间切换

    参数:
        agent: Agent 实例

    返回:
        bool: 是否切换成功
    """
    # 获取当前模型组
    current_group = get_llm_group()
    if not current_group:
        PrettyOutput.auto_print("❌ 未设置模型组")
        return False

    PrettyOutput.auto_print(f"📌 当前模型组: {current_group}")

    # 获取当前模型组的配置
    model_groups = _get_global_config().get("llm_groups", {})
    if not isinstance(model_groups, dict):
        PrettyOutput.auto_print("❌ 模型组配置不存在")
        return False

    group_config = model_groups.get(current_group)
    if not isinstance(group_config, dict):
        PrettyOutput.auto_print(f"❌ 模型组 '{current_group}' 配置不存在")
        return False

    # 获取三个模型
    smart_model = group_config.get("smart_llm", "")
    normal_model = group_config.get("normal_llm", "")
    cheap_model = group_config.get("cheap_llm", "")

    # 构建可用模型列表
    available_models = []
    if smart_model:
        available_models.append(("smart", "Smart", smart_model))
    if normal_model:
        available_models.append(("normal", "Normal", normal_model))
    if cheap_model:
        available_models.append(("cheap", "Cheap", cheap_model))

    if not available_models:
        PrettyOutput.auto_print("❌ 当前模型组没有可用的模型")
        return False

    # 获取当前使用的模型类型
    current_platform_type = get_platform_type_from_agent(agent)
    PrettyOutput.auto_print(f"📌 当前模型类型: {current_platform_type}")

    # 检查fzf是否可用
    import shutil

    fzf_available = shutil.which("fzf") is not None

    # 获取全局配置以获取 LLM 详情
    global_config = _get_global_config()
    llms_config = global_config.get("llms", {})

    # 显示模型列表（仅在fzf不可用时打印markdown表格）
    if not fzf_available:
        headers = ["编号", "类型", "模型名称", "多模态", "上下文长度", "状态"]
        rows = []
        for idx, (model_type, type_name, model_name) in enumerate(available_models, 1):
            # 获取 LLM 配置详情
            llm_detail = llms_config.get(model_name, {})
            max_tokens = llm_detail.get("max_input_token_count", "N/A")
            supports_multimodal = llm_detail.get("llm_config", {}).get(
                "supports_multimodal", False
            )
            multimodal_str = "✅" if supports_multimodal else "❌"
            status = "✓ 当前" if model_type == current_platform_type else ""
            rows.append(
                [
                    str(idx),
                    type_name,
                    model_name,
                    multimodal_str,
                    str(max_tokens),
                    status,
                ]
            )
        _print_markdown_table(f"📋 模型组 '{current_group}' 的可用模型", headers, rows)
        PrettyOutput.auto_print("")
    # 用户选择（使用交互式选择器）
    # 在fzf模式下显示详细信息，单行输入模式下显示简单名称
    if fzf_available:
        # fzf模式下显示详细信息
        choice_names = []
        for model_type, type_name, model_name in available_models:
            # 获取 LLM 配置详情
            llm_detail = llms_config.get(model_name, {})
            max_tokens = llm_detail.get("max_input_token_count", "N/A")
            supports_multimodal = llm_detail.get("llm_config", {}).get(
                "supports_multimodal", False
            )
            choice_names.append(
                f"{type_name}: {model_name} (多模态: {'✅' if supports_multimodal else '❌'}, 上下文: {max_tokens})"
            )
    else:
        # 单行输入模式下显示简单名称
        choice_names = [
            f"{type_name}: {model_name}"
            for _, type_name, model_name in available_models
        ]

    selected = get_choice("请选择模型:", choice_names)

    # 处理取消情况（fzf按Esc或输入空字符串）
    if not selected:
        PrettyOutput.auto_print("🚫 已取消切换")
        return False

    # 提取选择的模型类型名称（移除fzf模式下的详细信息）
    if fzf_available:
        # 从详细字符串中提取模型类型名称
        selected_type_name = selected.split(": ")[0]
    else:
        selected_type_name = selected.split(": ")[0]

    # 查找选择的模型索引
    choice_idx = -1
    for idx, (model_type, type_name, model_name) in enumerate(available_models):
        if type_name == selected_type_name:
            choice_idx = idx
            break

    if choice_idx == -1:
        PrettyOutput.auto_print("❌ 选择无效")
        return False

    selected_type, type_name, model_name = available_models[choice_idx]

    # 检查是否与当前模型相同
    if selected_type == current_platform_type:
        PrettyOutput.auto_print("⚠️ 已经在使用该模型")
        return False

    # 检查上下文限制，必要时触发压缩
    if not _check_context_and_compress_if_needed(agent, selected_type):
        PrettyOutput.auto_print("❌ 上下文检查失败，无法切换模型")
        return False

    PrettyOutput.auto_print(f"🔄 正在切换到 {type_name} 模型 '{model_name}'...")

    # 使用通用的平台类型切换函数
    if switch_platform_type(agent, selected_type):
        agent._model_type = selected_type
        PrettyOutput.auto_print(f"✅ 已成功切换到 {type_name} 模型 '{model_name}'")
        # 设置手动切换标记，禁用后续自动切换
        agent._manual_model_switch = True
        return True
    else:
        PrettyOutput.auto_print("❌ 切换模型失败")
        return False


def switch_proxy_node(agent: Any) -> bool:
    """切换节点代理的主函数。

    模型平台支持通过其他节点代理访问模型：当设置了 jglobals.proxy_node 与
    jglobals.master_url 时，各平台的 base_url 会被改写为经 Gateway 转发的代理
    地址。原代理节点可能随时间失效，此命令允许运行中切换到其他节点。

    交互方式：先列出网关已知节点，用户输入数字序号选择；留空表示不使用代理
    （即直连）。

    参数:
        agent: Agent 实例

    返回:
        bool: 是否切换成功
    """
    import json

    import jarvis.jarvis_utils.globals as jglobals

    # 代理依赖 master_url 拼接转发地址，未设置时无法使用
    if not jglobals.master_url:
        PrettyOutput.auto_print(
            "❌ 未设置 master_url，无法使用节点代理。\n"
            "   请以 --master-url 启动或设置 JARVIS_MASTER_URL 环境变量。"
        )
        return False

    current_node = jglobals.proxy_node or "(未使用代理)"
    PrettyOutput.auto_print(f"📌 当前节点代理: {current_node}")

    # 获取网关节点列表（失败时降级为手工输入节点 ID）
    node_ids: List[str] = []
    try:
        from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool

        if GatewayManagerTool.check():
            result = GatewayManagerTool()._list_nodes()
            if result.get("success"):
                nodes = json.loads(result.get("stdout", "{}")).get("nodes", [])
                for node in nodes:
                    if isinstance(node, dict) and node.get("node_id"):
                        node_ids.append(str(node["node_id"]))
            else:
                PrettyOutput.auto_print(
                    f"⚠️ 获取节点列表失败: {result.get('stderr', '未知错误')}"
                )
        else:
            PrettyOutput.auto_print("⚠️ Web Gateway 未连接，将使用手工输入节点 ID 模式")
    except Exception as e:
        PrettyOutput.auto_print(f"⚠️ 获取节点列表异常: {e}")

    if node_ids:
        # 展示节点列表（markdown 表格兼容终端与前端）
        rows = [[str(idx), node_id] for idx, node_id in enumerate(node_ids, 1)]
        _print_markdown_table("📋 可用节点", ["编号", "节点 ID"], rows)
        prompt = (
            "请输入要使用的节点代理序号（留空表示不使用代理，输入节点 ID 直接指定）: "
        )
    else:
        prompt = "请输入要使用的节点代理节点 ID（留空表示不使用代理）: "

    user_input = get_single_line_input(prompt)
    if user_input is None:
        PrettyOutput.auto_print("🚫 已取消切换")
        return False

    user_input = user_input.strip()

    # 留空：不使用代理
    if not user_input:
        if jglobals.proxy_node is None:
            PrettyOutput.auto_print("⚠️ 当前已未使用代理")
            return False
        jglobals.proxy_node = None
        PrettyOutput.auto_print("🔄 已关闭节点代理，正在重建模型...")
        if switch_platform_type(agent, get_platform_type_from_agent(agent)):
            PrettyOutput.auto_print("✅ 已切换为直连（不使用代理）")
            # 上报网关清空代理，使 Agent 列表展示的代理节点与真实运行状态一致
            _report_agent_config_change({"proxy_node": ""})
            return True
        PrettyOutput.auto_print("❌ 重建模型失败，代理设置已更新但可能未生效")
        return False

    # 解析输入：数字序号优先，否则视为节点 ID
    new_node = ""
    if user_input.isdigit() and node_ids:
        idx = int(user_input)
        if 1 <= idx <= len(node_ids):
            new_node = node_ids[idx - 1]
        else:
            PrettyOutput.auto_print(f"❌ 序号超出范围（1-{len(node_ids)}）")
            return False
    else:
        new_node = user_input

    if new_node == jglobals.proxy_node:
        PrettyOutput.auto_print("⚠️ 当前已使用该节点代理")
        return False

    # 更新代理节点并重建模型使新代理立即生效
    jglobals.proxy_node = new_node
    PrettyOutput.auto_print(f"🔄 正在切换到节点代理 '{new_node}'...")
    if switch_platform_type(agent, get_platform_type_from_agent(agent)):
        PrettyOutput.auto_print(f"✅ 已成功切换到节点代理 '{new_node}'")
        # 上报网关，使 Agent 列表展示的代理节点与真实运行状态一致
        _report_agent_config_change({"proxy_node": new_node})
        return True
    PrettyOutput.auto_print("❌ 重建模型失败，代理设置已更新但可能未生效")
    return False


def _safe_parse_value(value_str: str):
    """
    安全解析配置值，支持 YAML 兼容语法。

    解析策略：
    1. 尝试使用 yaml.safe_load() 解析（支持字符串、数字、布尔值、列表、字典）
    2. 如果解析失败，原样返回为字符串
    3. 绝对不使用 eval()，确保安全性

    Args:
        value_str: 值的字符串表示

    Returns:
        解析后的值（可能是任何 YAML 兼容类型）
    """

    value_str = value_str.strip()

    # 空字符串
    if not value_str:
        return ""

    # 尝试 YAML 解析
    try:
        parsed = yaml.safe_load(value_str)
        # yaml.safe_load 会将无引号的字符串解析为对应的类型
        # 如果是 None（如输入 "null"），返回原始字符串
        if parsed is None and value_str.lower() != "null":
            return value_str
        return parsed
    except yaml.YAMLError:
        # 解析失败，原样返回为字符串
        return value_str


def _set_nested_config(config, key_path: str, value) -> tuple[bool, str]:
    """
    设置嵌套配置键值。

    Args:
        config: 配置字典对象（CaseInsensitiveDict 或普通 dict）
        key_path: 点号分隔的键路径（如 "ENV.http_proxy"）
        value: 要设置的值

    Returns:
        (success: bool, message: str): 成功标志和消息
    """
    keys = key_path.split(".")

    if not keys or not keys[0]:
        return False, "key 路径不能为空"

    # 遍历到倒数第二个键，创建中间节点（如果需要）
    current = config
    for i, key in enumerate(keys[:-1]):
        if key not in current:
            # 自动创建中间的字典节点
            current[key] = {}
        elif not isinstance(current[key], (dict, type(config))):
            return False, f"路径冲突：'{key}' 已存在但不是字典类型（无法继续嵌套）"
        current = current[key]

    # 设置最后一个键的值
    final_key = keys[-1]
    try:
        current[final_key] = value
        return True, ""
    except Exception as e:
        return False, f"设置失败：{e}"


def _delete_nested_config(config, key_path: str) -> tuple[bool, str]:
    """
    删除嵌套配置键。

    Args:
        config: 配置字典对象
        key_path: 点号分隔的键路径

    Returns:
        (success: bool, message: str): 成功标志和消息
    """
    keys = key_path.split(".")

    if not keys or not keys[0]:
        return False, "key 路径不能为空"

    # 遍历到倒数第二个键
    current = config
    for i, key in enumerate(keys[:-1]):
        if key not in current:
            return False, f"路径不存在：'{key}' 在层级 {i + 1}"
        elif not isinstance(current[key], (dict, type(config))):
            return False, f"路径无效：'{key}' 不是字典类型，无法继续访问嵌套键"
        current = current[key]

    # 删除最后一个键
    final_key = keys[-1]
    if final_key not in current:
        return False, f"配置项不存在：{key_path}"

    try:
        del current[final_key]
        return True, ""
    except Exception as e:
        return False, f"删除失败：{e}"
