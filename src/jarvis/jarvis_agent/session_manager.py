# -*- coding: utf-8 -*-
import glob
import json
import os
import subprocess
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import Tuple
from typing import Union
from typing import cast

from jarvis.jarvis_platform.content_types import ContentBlock
from jarvis.jarvis_utils.output import PrettyOutput
from jarvis.jarvis_utils.input import get_single_line_input
from jarvis.jarvis_utils.utils import atomic_write_json
from jarvis.jarvis_utils.utils import cleanup_stale_tmp_files

if TYPE_CHECKING:
    from jarvis.jarvis_platform.base import BasePlatform
    from jarvis.jarvis_agent import Agent


class SessionManager:
    """
    Manages the session state of an agent, including conversation history,
    user data, and persistence.
    """

    def __init__(
        self, model: "BasePlatform", agent_name: str, agent: Optional["Agent"] = None
    ):
        self.model = model
        self.agent_name = agent_name
        self.agent = agent  # 添加agent引用
        self.prompt: Union[str, List[ContentBlock]] = ""
        self.user_data: Dict[str, Any] = {}
        self.addon_prompt: str = ""
        self.conversation_length: int = 0
        self.last_restored_session: Optional[str] = (
            None  # 记录最后保存或恢复的会话文件路径
        )
        self.current_session_name: Optional[str] = None  # 当前会话名称
        self.non_interactive: bool = False  # 是否为非交互模式

    def set_user_data(self, key: str, value: Any) -> None:
        """Sets a value in the user data dictionary."""
        self.user_data[key] = value

    def get_user_data(self, key: str) -> Optional[Any]:
        """Gets a value from the user data dictionary."""
        return self.user_data.get(key)

    def delete_user_data(self, key: str) -> None:
        """Removes a key from the user data dictionary (no-op if absent)."""
        self.user_data.pop(key, None)

    def set_addon_prompt(self, addon_prompt: str) -> None:
        """Sets the addon prompt for the next model call."""
        self.addon_prompt = addon_prompt

    def _generate_session_name(self) -> str:
        """根据对话记录使用LLM生成会话名称

        优先使用cheap模型生成简洁的会话名称，失败时回退到当前对话模型，
        再失败则返回默认名称。

        Returns:
            str: 使用LLM从对话记录生成的会话名称
        """
        import re

        # 从对话记录中提取文本
        conversation_text = ""
        try:
            messages = self.model.get_messages()
            for msg in messages:
                role = msg.get("role", "")
                content = msg.get("content", "")
                # 跳过 Jarvis 注入的上下文压缩摘要消息（以 [历史摘要] 开头），
                # 避免其中的系统级元信息（代码变更统计/任务列表状态等）污染会话主题判断
                if self._is_compressed_summary_msg(msg):
                    continue
                # 提取用户和助手的文本内容
                if role in ["user", "assistant"] and content:
                    if isinstance(content, str):
                        conversation_text += content + " "
                    elif isinstance(content, list):
                        # 处理多模态消息列表
                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "text":
                                conversation_text += block.get("text", "") + " "
        except Exception:
            pass

        # 如果对话记录为空，返回默认名称
        if not conversation_text.strip():
            return "未命名会话"

        # 截断过长的对话文本，避免超出模型上下文
        if len(conversation_text) > 4000:
            conversation_text = conversation_text[:4000]

        prompt = (
            "请根据以下对话内容，为这次会话生成一个简短、贴切的会话名称。\n"
            "要求：\n"
            "1. 用中文概括对话主题，长度控制在2-10个汉字\n"
            "2. 不要使用标点符号、引号或任何特殊字符\n"
            "3. 只输出会话名称本身，不要任何解释或前后缀\n\n"
            f"对话内容：\n{conversation_text}"
        )

        # 依次尝试用cheap模型和当前对话模型生成会话名称
        for platform in self._iter_name_platforms():
            try:
                result = platform.complete(prompt)
                if result and result != "<输出被用户中断>":
                    # 清理特殊字符，只保留中文、英文、数字、下划线和连字符
                    session_name = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9_-]", "", result)
                    # 限制长度（最多15个字符）
                    if len(session_name) > 15:
                        session_name = session_name[:15]
                    if session_name:
                        return session_name
            except Exception:
                # 当前平台生成失败，尝试下一个平台
                continue

        # 所有平台都失败时返回默认名称
        return "未命名会话"

    def _is_compressed_summary_msg(self, msg: Dict[str, Any]) -> bool:
        """判断消息是否为 Jarvis 注入的上下文压缩摘要消息。

        压缩摘要（滑动窗口/预压缩路径 _format_compressed_summary）以
        "[历史摘要]" 开头，作为 user 消息插入历史，其中含代码变更统计、
        任务列表状态等系统级元信息，不应参与会话主题判断。
        """
        if msg.get("role") != "user":
            return False
        content = msg.get("content", "")
        if isinstance(content, str):
            return content.lstrip().startswith("[历史摘要]")
        if isinstance(content, list):
            # 多模态消息：检查首个文本块是否以 [历史摘要] 开头
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text = block.get("text", "")
                    if isinstance(text, str) and text.lstrip().startswith("[历史摘要]"):
                        return True
                    break
        return False

    def _iter_name_platforms(self):
        """返回用于生成会话名称的平台迭代器（cheap模型优先，回退到当前对话模型）"""
        try:
            from jarvis.jarvis_platform.registry import PlatformRegistry

            cheap = PlatformRegistry.get_global_platform_registry().get_cheap_platform()
            if cheap is not None:
                yield cheap
        except Exception:
            pass

        # 回退到当前对话模型（无状态补全，不影响主对话历史）
        yield self.model

    def _list_session_files(self) -> List[str]:
        """
        扫描并返回所有匹配当前会话的会话文件列表。

        Returns:
            会话文件路径列表，按文件名排序。
        """
        session_dir = os.path.join(os.getcwd(), ".jarvis", "sessions")
        if not os.path.exists(session_dir):
            return []

        # 匹配会话文件：{session_name}_saved_session_{agent_name}_{timestamp}.json
        pattern = os.path.join(
            session_dir,
            f"*saved_session_{self.agent_name}_*.json",
        )

        files = sorted(glob.glob(pattern))

        # 过滤掉辅助文件（commit文件、tasklist文件、state文件、code_agent文件）
        session_files = []
        for f in files:
            basename = os.path.basename(f)
            # 排除 _commit.json、_tasklist.json、_state.json 和 _code_agent.json 结尾的辅助文件
            if not (
                basename.endswith("_commit.json")
                or basename.endswith("_tasklist.json")
                or basename.endswith("_state.json")
                or basename.endswith("_code_agent.json")
                or basename.endswith("_codeagent.json")  # 兼容旧格式
            ):
                session_files.append(f)

        return session_files

    def _extract_timestamp(self, filename: str) -> Optional[str]:
        """
        从会话文件名中提取时间戳。

        Args:
            filename: 会话文件名（不包含路径）。

        Returns:
            时间戳字符串（如 "20250106_084038"），如果没有时间戳则返回 None。
        """
        import re

        basename = os.path.basename(filename)
        # 新格式：{session_name}_saved_session_{agent_name}_{timestamp}.json
        # 时间戳格式：YYYYMMDD_HHMMSS（8位日期_6位时间）
        # 使用正则表达式精确匹配时间戳格式
        # \d{8}_\d{6} 匹配 8位数字 + 下划线 + 6位数字
        timestamp_pattern = r"_(\d{8}_\d{6})\.json$"
        match = re.search(timestamp_pattern, basename)

        if match:
            return match.group(1)

        return None

    def _load_session_meta(self, session_file: str) -> Dict[str, Any]:
        """从单文件会话中读取 session_meta 数据（不落盘）。

        单文件格式：主会话文件内嵌 session_meta（commit/state/tasklist）。
        读取失败或不存在时返回空字典，不影响主流程。

        参数:
            session_file: 会话文件路径

        返回:
            session_meta 字典（可能为空）。
        """
        try:
            data = self.load_session_data(session_file)
            meta = data.get("session_meta", {})
            if isinstance(meta, dict):
                return meta
        except Exception:
            pass
        return {}

    def _read_session_name(self, session_file: str) -> Optional[str]:
        """
        从会话的 commit 信息中读取会话名称。

        Args:
            session_file: 会话文件路径

        Returns:
            会话名称，如果不存在则返回 None。
        """
        try:
            meta = self._load_session_meta(session_file)
            commit_info = meta.get("commit") or {}
            session_name = commit_info.get("session_name")
            # 确保返回值类型为 Optional[str]
            if session_name is not None and isinstance(session_name, str):
                return cast(Optional[str], session_name)
            return None

        except Exception:
            # 读取失败不影响主流程，返回 None
            return None

    def _read_auto_save(self, session_file: str) -> bool:
        """
        从会话的 commit 信息中读取是否为自动保存。

        Args:
            session_file: 会话文件路径

        Returns:
            True 表示为自动保存（守护进程实时落盘），否则为 False。
        """
        try:
            meta = self._load_session_meta(session_file)
            commit_info = meta.get("commit") or {}
            return bool(commit_info.get("auto_save", False))

        except Exception:
            # 读取失败不影响主流程，返回 False
            return False

    def _parse_session_files(
        self,
    ) -> List[Tuple[str, Optional[str], Optional[str], str, bool]]:
        """
        解析会话文件列表，返回包含文件路径、时间戳、会话名称、commit状态和自动保存标识的列表。

        Returns:
            会话信息列表，每个元素为 (文件路径, 时间戳, 会话名称, commit状态, 是否自动保存)，按时间戳降序排列。
            如果文件没有时间戳，时间戳为 None；如果没有会话名称，会话名称为 None。
            commit状态可能的值："consistent"（一致）、"inconsistent"（不一致）、"no_commit"（无commit信息）
        """
        # 插件会话存储后端（session_stores 扩展点）：若插件声明了默认后端且
        # 实现了 list_sessions，则由后端列举；否则回落到内置 JSON 扫描。
        plugin_sessions = self._list_sessions_from_plugin_stores()
        if plugin_sessions is not None:
            return plugin_sessions

        files = self._list_session_files()

        sessions = []
        for file_path in files:
            timestamp = self._extract_timestamp(file_path)
            session_name = self._read_session_name(file_path)
            commit_status = self._check_commit_status(file_path)
            auto_save = self._read_auto_save(file_path)
            sessions.append(
                (file_path, timestamp, session_name, commit_status, auto_save)
            )

        # 按时间戳降序排列（最新的在前），没有时间戳的排在最后
        sessions.sort(key=lambda x: (x[1] is None, x[1] or ""), reverse=True)

        return sessions

    def _list_sessions_from_plugin_stores(
        self,
    ) -> Optional[List[Tuple[str, Optional[str], Optional[str], str, bool]]]:
        """从插件默认会话存储后端列举会话（session_stores 扩展点）。

        返回:
            Optional[List[Tuple[...]]]: 与 ``_parse_session_files`` 同构的列表；
            无插件默认后端或后端未实现 ``list_sessions`` 时返回 ``None``，
            由调用方回落到内置 JSON 扫描（行为与引入前一致）。
        """
        try:
            from jarvis.jarvis_agent.session_stores import (
                SessionStoreRegistry,
                build_store_context,
            )

            registry = SessionStoreRegistry.instance()
            store = registry.default_store()
            if store is None or not store.supports("list_sessions"):
                return None
            session_dir = os.path.join(os.getcwd(), ".jarvis", "sessions")
            ctx = build_store_context(self.agent, session_dir)
            ctx["agent_name"] = self.agent_name
            items = registry.list_sessions(ctx)
            sessions: List[Tuple[str, Optional[str], Optional[str], str, bool]] = []
            for item in items:
                session_id = str(item.get("id") or item.get("file") or "")
                if not session_id:
                    continue
                raw_timestamp = item.get("timestamp")
                timestamp = (
                    str(raw_timestamp)
                    if raw_timestamp
                    else self._extract_timestamp(session_id)
                )
                raw_name = item.get("name")
                session_name = str(raw_name) if raw_name else None
                commit_status = str(item.get("commit_status") or "no_commit")
                auto_save = bool(item.get("auto_save", False))
                sessions.append(
                    (
                        session_id,
                        timestamp,
                        session_name,
                        commit_status,
                        auto_save,
                    )
                )
            sessions.sort(key=lambda x: (x[1] is None, x[1] or ""), reverse=True)
            return sessions
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠ 从插件会话存储后端列举会话失败（回落到内置 JSON）: {e}"
            )
            return None

    def _check_commit_status(self, session_file: str) -> str:
        """
        检查会话文件的commit状态。

        Args:
            session_file: 会话文件路径

        Returns:
            str: commit状态，可能的值：
                - "consistent": commit一致（绿色）
                - "inconsistent": commit不一致（红色）
                - "no_commit": 没有commit信息（黄色）
        """
        try:
            # 从会话文件的 session_meta.commit 读取保存时的 commit
            meta = self._load_session_meta(session_file)
            commit_data = meta.get("commit") or {}

            saved_commit = commit_data.get("current_commit", "")

            # 如果会话文件中没有保存 commit 信息，返回没有commit信息
            if not saved_commit:
                return "no_commit"

            # 获取当前 HEAD commit
            try:
                result = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                current_commit = result.stdout.strip()

                # 如果不在 git 仓库中，返回没有commit信息
                if result.returncode != 0:
                    return "no_commit"

            except Exception:
                # git 命令执行失败，返回没有commit信息
                return "no_commit"

            # 检查 commit 是否一致
            if saved_commit == current_commit:
                return "consistent"
            else:
                return "inconsistent"

        except Exception:
            # 任何异常都返回没有commit信息
            return "no_commit"

    def _find_sessions_by_commit(
        self, commit_hash: str
    ) -> List[Tuple[str, Optional[str], Optional[str], str, bool]]:
        """
        查找与指定commit匹配的会话列表。

        Args:
            commit_hash: 要匹配的commit hash

        Returns:
            匹配的会话列表，每个元素为 (文件路径, 时间戳, 会话名称, commit状态, 是否自动保存)，按时间戳降序排列。
        """
        files = self._list_session_files()
        matching_sessions = []

        for file_path in files:
            try:
                # 从会话文件的 session_meta.commit 读取保存时的 commit
                meta = self._load_session_meta(file_path)
                commit_data = meta.get("commit") or {}

                saved_commit = commit_data.get("current_commit", "")
                # 检查commit是否匹配
                if saved_commit == commit_hash:
                    timestamp = self._extract_timestamp(file_path)
                    session_name = self._read_session_name(file_path)
                    commit_status = self._check_commit_status(file_path)
                    auto_save = self._read_auto_save(file_path)
                    matching_sessions.append(
                        (file_path, timestamp, session_name, commit_status, auto_save)
                    )

            except Exception:
                # 读取失败时跳过该会话
                continue

        # 按时间戳降序排列（最新的在前）
        matching_sessions.sort(key=lambda x: (x[1] is None, x[1] or ""), reverse=True)
        return matching_sessions

    def _prompt_to_restore_matching_sessions(
        self,
        matching_sessions: List[
            Tuple[str, Optional[str], Optional[str], str, bool]
        ],
    ) -> Optional[str]:
        """
        提示用户选择是否恢复匹配的会话。

        Args:
            matching_sessions: 匹配的会话列表，每个元素为 (文件路径, 时间戳, 会话名称, commit状态, 是否自动保存)

        Returns:
            恢复的会话文件路径，如果用户选择不恢复则返回 None
        """
        if not matching_sessions:
            return None

        PrettyOutput.auto_print("🔍 检测到与当前commit一致的历史会话：")
        for idx, (
            file_path,
            timestamp,
            session_name,
            commit_status,
            auto_save,
        ) in enumerate(matching_sessions, 1):
            time_str = timestamp if timestamp else "(无时间戳)"
            name_str = f" - {session_name}" if session_name else ""
            auto_str = " [自动保存]" if auto_save else ""
            PrettyOutput.auto_print(
                f"  {idx}. {os.path.basename(file_path)} [{time_str}]{name_str}{auto_str}"
            )

        try:
            while True:
                choice = get_single_line_input(
                    "\n是否恢复会话？（输入序号恢复，直接回车跳过）: "
                ).strip()

                # 直接回车，不恢复
                if not choice:
                    PrettyOutput.auto_print("⏭️  跳过会话恢复，继续正常流程。")
                    return None

                # 验证输入是否为数字
                if not choice.isdigit():
                    PrettyOutput.auto_print("❌ 无效的选择，请输入数字或直接回车跳过。")
                    continue

                choice_idx = int(choice) - 1

                # 验证序号是否在有效范围内
                if choice_idx < 0 or choice_idx >= len(matching_sessions):
                    PrettyOutput.auto_print(
                        f"❌ 无效的选择，请输入1-{len(matching_sessions)}之间的数字，或直接回车跳过。"
                    )
                    continue

                # 输入有效，返回选中的会话文件
                return matching_sessions[choice_idx][0]

        except (EOFError, KeyboardInterrupt):
            PrettyOutput.auto_print("⚠️  已取消会话恢复。")
            return None

    def build_session_snapshot(
        self, timestamp: Optional[str] = None, auto_save: bool = False
    ) -> Optional[Tuple[str, List[Tuple[str, Any, Optional[Any]]]]]:
        """在内存中构造一次完整会话落盘所需的全部文件内容（不落盘）。

        返回 (session_file, files)，其中 files 为
        [(file_path, data, default_encoder), ...]，仅含主会话文件：
        主文件内嵌 session_meta（commit / state / tasklist），单文件即完整会话。

        该方法是 save_session 与实时保存守护进程共用的数据构造入口，
        保证两种路径落盘的文件名与内容格式完全一致。

        参数:
            timestamp: 会话时间戳（%Y%m%d_%H%M%S）；为空时取当前时间。
            auto_save: 是否为自动保存（守护进程实时落盘）。为 True 时在
                session_meta.commit 中写入 "auto_save": true 标识，便于恢复时区分。

        返回:
            (session_file, files)；若没有用户消息（无需保存）则返回 None。
        """
        session_dir = os.path.join(os.getcwd(), ".jarvis", "sessions")
        os.makedirs(session_dir, exist_ok=True)
        if not timestamp:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        # 确定会话名称
        if self.current_session_name:
            session_name = self.current_session_name
        else:
            session_name = self._generate_session_name()
            self.current_session_name = session_name

        session_file = os.path.join(
            session_dir,
            f"{session_name}_saved_session_{self.agent_name}_{timestamp}.json",
        )

        # 检查是否有用户消息，如果没有则不保存
        try:
            has_user_message = any(
                msg.get("role") == "user" for msg in self.model.get_messages()
            )
            if not has_user_message:
                return None
        except Exception:
            # 如果检查失败（如 messages 不存在），为了安全起见仍然执行保存
            pass

        # 主会话文件内容：messages + platform_type + session_meta（commit/state/tasklist）
        try:
            messages = self.model.get_messages()
        except Exception:
            messages = []
        main_data: Dict[str, Any] = {
            "messages": messages,
            "platform_type": getattr(self.model, "platform_type", None),
            "session_meta": {},
        }

        # session_meta.commit（原 _commit.json 内容）
        commit_info = self._build_commit_info(session_file, auto_save=auto_save)
        if commit_info is not None:
            main_data["session_meta"]["commit"] = commit_info

        # session_meta.state（原 _state.json 内容）
        state_data = self._build_agent_state(timestamp)
        if state_data is not None:
            main_data["session_meta"]["state"] = state_data

        # session_meta.tasklist（原 _tasklist.json 内容）
        tasklist_data = self._build_task_lists()
        if tasklist_data is not None:
            main_data["session_meta"]["tasklist"] = tasklist_data

        # 单文件落盘计划：整个 main_data 用 SafeEncoder 序列化（state 含非 JSON 类型）
        from jarvis.jarvis_agent import SafeEncoder

        files: List[Tuple[str, Any, Optional[Any]]] = [
            (session_file, main_data, SafeEncoder().default),
        ]

        return session_file, files

    def save_session(self) -> bool:
        """Saves the current session state to a file.

        默认写入内置 JSON 文件后端（行为与引入 session_stores 扩展点前一致）；
        若插件声明了默认会话存储后端（``is_default: True``），则改由该后端
        持久化，失败时自动降级回内置 JSON 后端，绝不阻断对话。
        """
        session_dir = os.path.join(os.getcwd(), ".jarvis", "sessions")
        os.makedirs(session_dir, exist_ok=True)

        # 清理上次进程被强杀时遗留的原子写临时文件
        cleanup_stale_tmp_files(session_dir)

        # 复用统一的数据构造入口，生成单文件落盘计划
        snapshot = self.build_session_snapshot(auto_save=False)
        if snapshot is None:
            # 没有用户消息，不保存会话
            return False
        session_file, files = snapshot

        result = True
        for file_path, data, encoder in files:
            try:
                atomic_write_json(
                    file_path,
                    data,
                    ensure_ascii=False,
                    indent=4,
                    default=encoder,
                )
            except Exception as e:
                result = False
                PrettyOutput.auto_print(f"⚠ 会话落盘失败: {e}")
        if result:
            # 清理旧会话文件（最多保留10个）
            self._cleanup_old_sessions(session_dir)
            # 更新最后保存的会话文件路径
            self.last_restored_session = session_file

        # 插件会话存储后端（session_stores 扩展点）：把同一份会话数据同步到
        # 插件声明的后端（默认后端 + 双写）。无插件后端时零开销直接返回。
        self._save_to_plugin_stores(session_file, files, session_dir)

        return result

    def _save_to_plugin_stores(
        self,
        session_file: str,
        files: List[Tuple[str, Any, Optional[Any]]],
        session_dir: str,
    ) -> None:
        """把会话数据同步到插件声明的会话存储后端（best-effort）。

        参数:
            session_file: 主会话文件路径（作为 session_id）
            files: ``build_session_snapshot`` 返回的落盘计划
            session_dir: 会话目录（写入后端上下文）

        说明:
            内置 JSON 后端已在上方完成落盘，这里只负责插件后端。任何异常
            都被吞掉并告警，不影响 ``save_session`` 的返回值。
        """
        try:
            from jarvis.jarvis_agent.session_stores import (
                SessionStoreRegistry,
                build_store_context,
            )

            registry = SessionStoreRegistry.instance()
            if not registry.has_stores():
                return
            main_data: Dict[str, Any] = {}
            for _path, data, _encoder in files:
                if isinstance(data, dict):
                    main_data = data
                    break
            ctx = build_store_context(self.agent, session_dir)
            ctx["session_name"] = self.current_session_name or ""
            registry.save(session_file, main_data, ctx)
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 同步会话到插件存储后端失败: {e}")

    def load_session_data(self, session_file: str) -> Dict[str, Any]:
        """读取完整会话数据（优先走插件默认存储后端，失败回落内置 JSON）。

        参数:
            session_file: 会话文件路径（作为 session_id）
        返回:
            Dict[str, Any]: 会话数据字典；读取失败返回空字典。
        """
        try:
            from jarvis.jarvis_agent.session_stores import (
                SessionStoreRegistry,
                build_store_context,
            )

            registry = SessionStoreRegistry.instance()
            if registry.has_stores():
                ctx = build_store_context(
                    self.agent, os.path.dirname(session_file) or ""
                )
                data = registry.load(session_file, ctx, builtin_load=None)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        try:
            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _build_commit_info(
        self, session_file: str, auto_save: bool = False
    ) -> Optional[Dict[str, Any]]:
        """在内存中构造 _commit.json 的内容（不落盘）。

        参数:
            session_file: 会话文件路径（用于提取时间戳）
            auto_save: 是否为自动保存（守护进程实时落盘）。为 True 时在
                _commit.json 中写入 "auto_save": true，便于恢复时区分
                自动保存与手动保存的会话。

        返回:
            commit 信息字典；构造失败返回 None。
        """
        try:
            from jarvis.jarvis_utils.git_utils import get_latest_commit_hash

            # 获取当前 commit 和 start_commit（如果有）
            current_commit = get_latest_commit_hash()

            # 获取 start_commit（优先从 agent 属性获取，兼容 user_data）
            start_commit = None
            last_backup_commit = None
            if self.agent:
                # 优先检查 agent 的 start_commit 属性（CodeAgent 使用这种方式）
                if hasattr(self.agent, "start_commit"):
                    start_commit = self.agent.start_commit
                # 同时保存 last_backup_commit（如果有）
                if hasattr(self.agent, "last_backup_commit"):
                    last_backup_commit = self.agent.last_backup_commit
                # 兼容：如果没有属性，尝试从 user_data 获取
                elif hasattr(self.agent, "get_user_data"):
                    start_commit = self.agent.get_user_data("start_commit")

            # 获取元数据
            agent_name = self.agent_name

            # 从会话文件路径中提取时间戳（复用 _extract_timestamp 逻辑）
            timestamp_str = self._extract_timestamp(session_file)
            if timestamp_str:
                # 将时间戳字符串转换为 ISO 格式
                try:
                    dt = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                    timestamp_iso = dt.isoformat()
                except Exception:
                    timestamp_iso = datetime.now().isoformat()
            else:
                timestamp_iso = datetime.now().isoformat()

            # 构建 commit 信息（包含所有字段）
            commit_info = {
                "current_commit": current_commit,
                "agent_name": agent_name,
                "timestamp": timestamp_iso,
            }
            if auto_save:
                commit_info["auto_save"] = True
            if start_commit:
                commit_info["start_commit"] = start_commit
            if last_backup_commit:
                commit_info["last_backup_commit"] = last_backup_commit
            if self.current_session_name:
                commit_info["session_name"] = self.current_session_name

            return commit_info

        except Exception as e:
            # 构造 commit 信息失败不影响主流程
            PrettyOutput.auto_print(f"⚠ 构造 commit 信息失败: {e}")
            return None

    def _cleanup_old_sessions(self, session_dir: str) -> None:
        """
        清理旧会话文件，最多保留10个最近的会话。

        Args:
            session_dir: 会话文件所在目录
        """
        try:
            # 匹配会话文件模式
            pattern = os.path.join(
                session_dir,
                f"*saved_session_{self.agent_name}_*.json",
            )

            # 获取所有匹配的文件
            all_files = glob.glob(pattern)

            # 过滤掉辅助文件，只保留主会话文件
            session_files = []
            for f in all_files:
                basename = os.path.basename(f)
                # 排除辅助文件
                if not (
                    basename.endswith("_commit.json")
                    or basename.endswith("_tasklist.json")
                    or basename.endswith("_state.json")
                    or basename.endswith("_code_agent.json")
                    or basename.endswith("_codeagent.json")  # 兼容旧格式
                ):
                    # 提取时间戳并排序
                    timestamp = self._extract_timestamp(f)
                    session_files.append((f, timestamp))

            # 按时间戳降序排列（最新的在前）
            session_files.sort(key=lambda x: (x[1] is None, x[1] or ""), reverse=True)

            # 如果超过10个，删除最旧的
            if len(session_files) > 10:
                # 删除第11个及之后的所有会话
                for session_file, _ in session_files[10:]:
                    try:
                        # 删除主会话文件
                        if os.path.exists(session_file):
                            os.remove(session_file)

                        # 删除对应的辅助文件
                        base_path = session_file[:-5]  # 去掉 ".json"
                        auxiliary_suffixes = [
                            "_commit.json",
                            "_tasklist.json",
                            "_state.json",
                            "_code_agent.json",
                            "_codeagent.json",  # 兼容旧格式
                        ]

                        for suffix in auxiliary_suffixes:
                            auxiliary_file = base_path + suffix
                            if os.path.exists(auxiliary_file):
                                os.remove(auxiliary_file)

                        # 同步删除插件会话存储后端中的同一会话（best-effort）
                        self._delete_from_plugin_stores(session_file, session_dir)
                    except Exception as e:
                        # 删除失败不影响其他文件的清理
                        PrettyOutput.auto_print(f"⚠ 删除会话文件失败: {e}")
        except Exception as e:
            # 清理过程出错不应影响保存功能
            PrettyOutput.auto_print(f"⚠ 清理旧会话失败: {e}")

    def _delete_from_plugin_stores(self, session_file: str, session_dir: str) -> None:
        """从插件会话存储后端删除会话（best-effort，异常一律忽略）。

        参数:
            session_file: 会话文件路径（作为 session_id）
            session_dir: 会话目录（写入后端上下文）
        """
        try:
            from jarvis.jarvis_agent.session_stores import (
                SessionStoreRegistry,
                build_store_context,
            )

            registry = SessionStoreRegistry.instance()
            if not registry.has_stores():
                return
            ctx = build_store_context(self.agent, session_dir)
            registry.delete(session_file, ctx)
        except Exception:
            pass

    def _check_commit_consistency(self, session_file: str) -> bool:
        """
        检查会话文件保存时的 commit 与当前 commit 是否一致。

        Args:
            session_file: 会话文件路径

        Returns:
            bool: True 表示一致或用户选择继续，False 表示用户取消
        """
        try:
            # 从会话文件的 session_meta.commit 读取保存时的 commit
            meta = self._load_session_meta(session_file)
            commit_data = meta.get("commit") or {}

            saved_commit = commit_data.get("current_commit", "")

            # 如果会话文件中没有保存 commit 信息，跳过检查
            if not saved_commit:
                PrettyOutput.auto_print(
                    "ℹ️  会话文件缺少current_commit字段，跳过一致性校验"
                )
                return True

            # 获取当前 HEAD commit
            try:
                result = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                current_commit = result.stdout.strip()

                # 如果不在 git 仓库中，跳过检查
                if result.returncode != 0:
                    return True

            except Exception:
                # git 命令执行失败，跳过检查
                return True

            # 检查 commit 是否一致
            if saved_commit == current_commit:
                PrettyOutput.auto_print("✅ Git commit 一致校验通过")
                PrettyOutput.auto_print(f"   保存时的commit: {saved_commit[:12]}")
                PrettyOutput.auto_print(f"   当前的commit:  {current_commit[:12]}")
                return True

            # commit 不一致，显示警告并询问用户
            PrettyOutput.auto_print("")
            PrettyOutput.auto_print("⚠️  ==============================================")
            PrettyOutput.auto_print("⚠️  Git Commit 不一致警告")
            PrettyOutput.auto_print("⚠️  ==============================================")
            PrettyOutput.auto_print("")
            PrettyOutput.auto_print(f"会话保存时的 commit: {saved_commit[:12]}")
            PrettyOutput.auto_print(f"当前 HEAD commit:    {current_commit[:12]}")
            PrettyOutput.auto_print("")
            PrettyOutput.auto_print("代码状态可能与会话保存时不一致，这可能导致：")
            PrettyOutput.auto_print("  • 代码上下文缺失")
            PrettyOutput.auto_print("  • 引用的文件或函数不存在")
            PrettyOutput.auto_print("  • 历史对话中的代码引用失效")
            PrettyOutput.auto_print("")

            # 如果是非交互模式，直接警告并继续
            if self.non_interactive:
                PrettyOutput.auto_print("🤖 非交互模式：自动继续恢复（状态可能不一致）")
                return True

            # 交互模式：询问用户
            while True:
                choice = get_single_line_input(
                    "请选择操作: [1] Reset 到保存的 commit  [2] 继续恢复（可能不一致）: "
                ).strip()

                if choice == "1":
                    # 执行 git reset
                    PrettyOutput.auto_print(
                        f"正在 reset 到 commit {saved_commit[:12]}..."
                    )
                    reset_result = subprocess.run(
                        ["git", "reset", "--hard", saved_commit],
                        capture_output=True,
                        text=True,
                    )

                    if reset_result.returncode == 0:
                        PrettyOutput.auto_print("✅ 已成功 reset 到会话保存时的 commit")
                        return True
                    else:
                        PrettyOutput.auto_print(f"❌ Reset 失败: {reset_result.stderr}")
                        # reset 失败，询问是否继续
                        cont = (
                            get_single_line_input("是否仍然继续恢复会话？[y/N]: ")
                            .strip()
                            .lower()
                        )
                        if cont in ["y", "yes"]:
                            PrettyOutput.auto_print("⚠️  继续恢复会话（状态可能不一致）")
                            return True
                        else:
                            return False

                elif choice == "2":
                    PrettyOutput.auto_print("⚠️  继续恢复会话（状态可能不一致）")
                    return True

                else:
                    PrettyOutput.auto_print("❌ 无效的选择，请输入 1 或 2")

        except Exception as e:
            # 检查过程出错，记录警告但继续恢复
            PrettyOutput.auto_print(f"⚠️  检查 commit 一致性时出错: {e}")
            return True

    def _recreate_platform_if_needed(self, session_file: str) -> bool:
        """如果会话文件包含platform_type，则重新创建平台实例

        Args:
            session_file: 会话文件路径

        Returns:
            bool: 是否重新创建了平台实例
        """

        from jarvis.jarvis_platform.registry import PlatformRegistry

        try:
            state: Dict[str, Any] = self.load_session_data(session_file)

            platform_type = state.get("platform_type")
            if not platform_type:
                # 旧会话文件没有platform_type，跳过
                return False

            # 重新创建平台实例，使用最新的llm_group配置
            registry = PlatformRegistry()
            if platform_type == "smart":
                new_model = registry.get_smart_platform()
            elif platform_type == "cheap":
                new_model = registry.get_cheap_platform()
            else:
                new_model = registry.get_normal_platform()

            # 保留原有设置
            new_model.set_suppress_output(self.model.suppress_output)
            new_model.agent = self.model.agent

            # 更新SessionManager的model引用
            self.model = new_model
            # 更新Agent的model引用
            if self.agent:
                self.agent.model = new_model
                self.agent.session.model = new_model

            PrettyOutput.auto_print(
                f"✅ 已根据platform_type重新创建平台实例: {platform_type}"
            )
            return True
        except FileNotFoundError:
            return False
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 重新创建平台实例失败: {e}，使用现有实例")
            return False

    def _restore_messages_into_model(self, session_file: str) -> bool:
        """把会话消息恢复到当前模型。

        默认沿用 ``model.restore(session_file)``（内置 JSON 文件后端，行为与
        引入 session_stores 扩展点前一致）；当插件声明了默认会话存储后端时，
        先经后端 ``load`` 取出会话数据，再直接 ``set_messages`` 写回模型，
        避免后端不是本地文件时 ``restore`` 读不到数据。

        参数:
            session_file: 会话文件路径（作为 session_id）

        返回:
            bool: 是否恢复成功
        """
        try:
            from jarvis.jarvis_agent.session_stores import (
                SessionStoreRegistry,
                build_store_context,
            )

            registry = SessionStoreRegistry.instance()
            store = registry.default_store()
            if store is not None and store.supports("load"):
                ctx = build_store_context(
                    self.agent, os.path.dirname(session_file) or ""
                )
                data = registry.load(session_file, ctx, builtin_load=None)
                if isinstance(data, dict):
                    self.model.set_messages(data.get("messages", []))
                    return True
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️  从插件会话存储后端读取会话失败，回落内置: {e}")
        return self.model.restore(session_file)

    def restore_session_from_file(
        self, session_file: str, session_name: Optional[str] = None
    ) -> bool:
        """从指定的会话文件恢复会话状态（统一的恢复入口）

        该方法封装了完整的恢复逻辑和检测，包括：
        - commit一致性检查
        - 平台实例重新创建
        - token兼容性检查
        - 会话状态恢复

        参数:
            session_file: 会话文件路径
            session_name: 会话名称（可选，用于设置current_session_name）

        返回:
            bool: 是否恢复成功
        """
        # 检查 commit 一致性
        if not self._check_commit_consistency(session_file):
            PrettyOutput.auto_print("⏸️  已取消恢复会话。")
            return False

        # 重新创建平台实例（如果需要）
        self._recreate_platform_if_needed(session_file)

        # 在恢复会话之前检查token兼容性
        if not self._check_token_compatibility_before_restore(session_file):
            PrettyOutput.auto_print(
                "❌ 会话恢复失败：历史消息的token数量超出当前模型的限制。"
            )
            return False

        # 恢复会话消息到模型
        if not self._restore_messages_into_model(session_file):
            PrettyOutput.auto_print("❌ 会话恢复失败。")
            return False

        # 更新会话信息
        self.last_restored_session = session_file
        if session_name:
            self.current_session_name = session_name
        else:
            # 尝试从会话文件中读取名称
            self.current_session_name = self._read_session_name(session_file)

        # 恢复Agent运行时状态
        self._restore_agent_state()

        # 恢复任务列表
        self._restore_task_lists()

        # 如果是CodeAgent，恢复start_commit信息
        self._restore_start_commit_info()

        # 打印最近几条对话，便于用户确认恢复是否正确
        self._print_recent_conversation(session_file)

        return True

    def _print_recent_conversation(self, session_file: str, count: int = 4) -> None:
        """恢复会话后打印最近几条对话，便于用户确认恢复是否正确。

        参数:
            session_file: 会话文件路径
            count: 要打印的最近对话消息条数
        """
        try:
            state: Dict[str, Any] = self.load_session_data(session_file)
            messages = state.get("messages", [])

            # 筛选出真正的对话消息（用户提问与助手文本回复），
            # 跳过工具调用/结果与系统消息
            dialog = []
            for msg in messages:
                role = msg.get("role")
                content = msg.get("content")
                if not content:
                    continue
                if role == "user" and not msg.get("tool_call_id"):
                    dialog.append(("👤 用户", content))
                elif role == "assistant":
                    dialog.append(("🤖 助手", content))

            if not dialog:
                return

            # 合并为一条 Markdown 消息打印（引用块），避免拆分成多条影响观感
            lines = []
            for label, content in dialog[-count:]:
                # 截断过长内容，避免刷屏
                text = content.strip()
                if len(text) > 200:
                    text = text[:200] + "…"
                # 将内容中的换行替换为空格，保证引用块为单行结构
                text = text.replace("\n", " ")
                lines.append(f"> {label}: {text}")
            PrettyOutput.print_markdown(
                "\n".join(lines),
                title="📜 最近对话（用于确认恢复是否正确）",
            )
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 打印最近对话失败: {e}")

    def _check_token_compatibility_before_restore(self, session_file: str) -> bool:
        """在恢复会话之前检查历史消息的token数量是否满足要求

        该方法直接从会话文件读取消息并计算token，不依赖已恢复的model状态

        参数:
            session_file: 会话文件路径

        返回:
            bool: 如果token数量满足要求返回True，否则返回False
        """
        try:

            from jarvis.jarvis_utils.embedding import get_context_token_count

            # 获取当前模型的最大输入token数量
            max_input_tokens = self.model._get_platform_max_input_token_count()

            # 从会话文件读取消息（优先走插件默认存储后端，失败回落内置 JSON）
            state: Dict[str, Any] = self.load_session_data(session_file)

            messages = state.get("messages", [])

            # 计算历史消息的token数量
            used_tokens = 0
            for message in messages:
                content = message.get("content", "")
                if content:
                    used_tokens += get_context_token_count(content)

            PrettyOutput.auto_print(
                f"📊 会话token统计: 已使用 {used_tokens}, 最大限制 {max_input_tokens}"
            )

            # 如果历史消息的token数量超过了模型的最大输入限制，则不兼容
            if used_tokens > max_input_tokens:
                PrettyOutput.auto_print(
                    f"⚠️  当前会话token数量({used_tokens})超出模型限制({max_input_tokens})"
                )
                return False

            # 可以设置一个安全边界，比如保留10%的token空间用于新消息
            safety_margin = int(max_input_tokens * 0.1)
            if used_tokens > max_input_tokens - safety_margin:
                PrettyOutput.auto_print(
                    "⚠️  当前会话token数量接近模型限制，建议进行历史压缩"
                )
                # 虽然接近限制，但仍在范围内，返回True

            return True
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️  检查token兼容性失败: {e}")
            # 发生错误时，为了安全起见，仍然允许恢复
            return True

    def restore_session(self) -> bool:
        """Restores the session state from a file."""
        sessions = self._parse_session_files()

        if not sessions:
            PrettyOutput.auto_print("❌ 未找到可恢复的会话文件。")
            return False

        # 如果只有一个会话文件，直接恢复
        if len(sessions) == 1:
            session_file, timestamp, session_name, commit_status, auto_save = sessions[0]
            time_str = timestamp if timestamp else "(无时间戳)"
            name_str = f" [{session_name}]" if session_name else ""
            auto_str = " [自动保存]" if auto_save else ""
            PrettyOutput.auto_print(
                f"📂 恢复会话{name_str}{auto_str}: {os.path.basename(session_file)} ({time_str})"
            )

            # 检查 commit 一致性
            if not self._check_commit_consistency(session_file):
                PrettyOutput.auto_print("⏸️  已取消恢复会话。")
                return False

            # 重新创建平台实例（如果需要）
            self._recreate_platform_if_needed(session_file)

            # 在恢复会话之前检查token兼容性
            if not self._check_token_compatibility_before_restore(session_file):
                PrettyOutput.auto_print(
                    "❌ 会话恢复失败：历史消息的token数量超出当前模型的限制。"
                )
                return False

            if self._restore_messages_into_model(session_file):
                self.last_restored_session = session_file  # 记录恢复的会话文件
                self.current_session_name = session_name  # 记录会话名称
                # 恢复Agent运行时状态
                self._restore_agent_state()
                # 恢复任务列表
                self._restore_task_lists()
                # 如果是CodeAgent，恢复start_commit信息
                self._restore_start_commit_info()
                # 打印最近几条对话，便于用户确认恢复是否正确
                self._print_recent_conversation(session_file)
                return True
            else:
                PrettyOutput.auto_print("❌ 会话恢复失败。")
                return False

        # 多个会话文件，显示列表让用户选择
        # 检查是否为非交互模式
        if self.non_interactive:
            # 非交互模式：自动恢复最新的会话
            session_file, timestamp, session_name, commit_status, auto_save = sessions[0]
            time_str = timestamp if timestamp else "(无时间戳)"
            name_str = f" [{session_name}]" if session_name else ""
            auto_str = " [自动保存]" if auto_save else ""
            PrettyOutput.auto_print(
                f"🤖 非交互模式：自动恢复最新会话{name_str}{auto_str}: {os.path.basename(session_file)} ({time_str})"
            )

            # 检查 commit 一致性
            if not self._check_commit_consistency(session_file):
                PrettyOutput.auto_print("⏸️  已取消恢复会话。")
                return False

            # 重新创建平台实例（如果需要）
            self._recreate_platform_if_needed(session_file)

            # 在恢复会话之前检查token兼容性
            if not self._check_token_compatibility_before_restore(session_file):
                PrettyOutput.auto_print(
                    "❌ 会话恢复失败：历史消息的token数量超出当前模型的限制。"
                )
                return False

            if self._restore_messages_into_model(session_file):
                self.last_restored_session = session_file  # 记录恢复的会话文件
                self.current_session_name = session_name  # 记录会话名称
                # 恢复Agent运行时状态
                self._restore_agent_state()
                # 恢复任务列表
                self._restore_task_lists()
                # 如果是CodeAgent，恢复start_commit信息
                self._restore_start_commit_info()
                # 打印最近几条对话，便于用户确认恢复是否正确
                self._print_recent_conversation(session_file)
                return True
            else:
                PrettyOutput.auto_print("❌ 会话恢复失败。")
                return False

        # 交互模式：显示列表让用户选择
        session_list_text = "📋 找到多个会话文件：\n"
        for idx, (
            file_path,
            timestamp,
            session_name,
            commit_status,
            auto_save,
        ) in enumerate(sessions, 1):
            time_str = timestamp if timestamp else "(无时间戳)"
            name_str = f" - {session_name}" if session_name else ""
            auto_str = " [自动保存]" if auto_save else ""

            # 根据commit状态添加标注
            commit_status_str = ""
            if commit_status == "consistent":
                commit_status_str = " [commit一致]"
            elif commit_status == "inconsistent":
                commit_status_str = " [commit不一致]"
            elif commit_status == "no_commit":
                commit_status_str = " [无commit信息]"

            session_list_text += f"  {idx}. {os.path.basename(file_path)} [{time_str}]{name_str}{auto_str}{commit_status_str}\n"
        # 添加取消选项
        session_list_text += "  0. 取消恢复"
        PrettyOutput.auto_print(session_list_text)

        try:
            while True:
                choice = get_single_line_input(
                    "请选择要恢复的会话（输入序号，直接回车取消）: "
                ).strip()

                # 直接回车或输入0表示取消恢复
                if not choice or choice == "0":
                    return False

                if not choice.isdigit():
                    PrettyOutput.auto_print("❌ 无效的选择，请输入数字。")
                    continue

                choice_idx = int(choice) - 1

                if choice_idx < 0 or choice_idx >= len(sessions):
                    PrettyOutput.auto_print(
                        f"❌ 无效的选择，请输入1-{len(sessions)}之间的数字。"
                    )
                    continue

                # 输入有效，跳出循环
                break

            # 恢复选中的会话
            session_file, timestamp, session_name, commit_status, auto_save = sessions[
                choice_idx
            ]
            time_str = timestamp if timestamp else "(无时间戳)"
            name_str = f" [{session_name}]" if session_name else ""
            auto_str = " [自动保存]" if auto_save else ""
            PrettyOutput.auto_print(
                f"📂 恢复会话{name_str}{auto_str}: {os.path.basename(session_file)} ({time_str})"
            )

            # 检查 commit 一致性
            if not self._check_commit_consistency(session_file):
                PrettyOutput.auto_print("⏸️  已取消恢复会话。")
                return False

            # 重新创建平台实例（如果需要）
            self._recreate_platform_if_needed(session_file)

            # 在恢复会话之前检查token兼容性
            if not self._check_token_compatibility_before_restore(session_file):
                PrettyOutput.auto_print(
                    "❌ 会话恢复失败：历史消息的token数量超出当前模型的限制。"
                )
                return False

            if self._restore_messages_into_model(session_file):
                self.last_restored_session = session_file  # 记录恢复的会话文件
                self.current_session_name = session_name  # 记录会话名称
                # 恢复Agent运行时状态
                self._restore_agent_state()
                # 恢复任务列表
                self._restore_task_lists()
                # 如果是CodeAgent，恢复start_commit信息
                self._restore_start_commit_info()
                # 打印最近几条对话，便于用户确认恢复是否正确
                self._print_recent_conversation(session_file)
                return True
            else:
                PrettyOutput.auto_print("❌ 会话恢复失败。")
                return False

        except (EOFError, KeyboardInterrupt):
            PrettyOutput.auto_print("⚠️ 用户取消恢复。")
            return False

    def _build_task_lists(self) -> Optional[Dict[str, Any]]:
        """在内存中构造 _tasklist.json 的内容（不落盘）。

        返回:
            任务列表数据字典；无任务列表或构造失败返回 None。
        """
        try:
            # 检查agent和task_list_manager是否存在
            if not self.agent:
                return None
            if (
                not hasattr(self.agent, "task_list_manager")
                or not self.agent.task_list_manager.task_lists
            ):
                return None  # 没有任务列表

            # 收集所有任务列表数据
            task_lists_data = {}
            for (
                task_list_id,
                task_list,
            ) in self.agent.task_list_manager.task_lists.items():
                task_lists_data[task_list_id] = task_list.to_dict()

            # 同步保存任务管理器的薄脆全局状态，避免恢复后ID冲突
            from jarvis.jarvis_agent.task_list import TaskListManager

            manager_state = {
                "global_task_counter": TaskListManager._global_task_counter,
                "global_tasklist_counter": TaskListManager._global_tasklist_counter,
            }

            return {
                "task_lists": task_lists_data,
                "manager_state": manager_state,
            }
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 保存任务列表失败: {e}")
            return None

    def _restore_task_lists(self) -> bool:
        """从会话文件恢复当前 Agent 的任务列表。

        任务列表数据保存在单文件会话的 session_meta.tasklist 中。

        Returns:
            bool: 是否成功恢复
        """
        import re

        try:
            if not self.agent:
                return True

            if not self.last_restored_session:
                return True

            # 从会话文件的 session_meta.tasklist 读取任务列表数据
            meta = self._load_session_meta(self.last_restored_session)
            data = meta.get("tasklist") or {}
            if not data:
                return True  # 没有任务列表数据，视为成功

            task_lists_data = data.get("task_lists", {})
            manager_state = data.get("manager_state", {})
            # 导入TaskList和TaskListManager（避免循环导入）
            from jarvis.jarvis_agent.task_list import TaskList, TaskListManager

            # 清空当前的任务列表，然后从文件中恢复
            self.agent.task_list_manager.task_lists.clear()

            # 逐个恢复任务列表
            for task_list_id, task_list_data in task_lists_data.items():
                task_list = TaskList.from_dict(task_list_data)
                self.agent.task_list_manager.task_lists[task_list_id] = task_list

            # 恢复任务ID/任务列表ID计数器；旧格式文件则从现有数据推导安全下界
            inferred_task_counter = 0
            inferred_tasklist_counter = 0

            for (
                task_list_id,
                task_list,
            ) in self.agent.task_list_manager.task_lists.items():
                match = re.fullmatch(r"tasklist-(\d+)", str(task_list_id))
                if match:
                    inferred_tasklist_counter = max(
                        inferred_tasklist_counter, int(match.group(1))
                    )

                for task_id in task_list.tasks.keys():
                    match = re.fullmatch(r"task-(\d+)", str(task_id))
                    if match:
                        inferred_task_counter = max(
                            inferred_task_counter, int(match.group(1))
                        )

            saved_task_counter = int(manager_state.get("global_task_counter", 0) or 0)
            saved_tasklist_counter = int(
                manager_state.get("global_tasklist_counter", 0) or 0
            )

            TaskListManager._global_task_counter = max(
                TaskListManager._global_task_counter,
                saved_task_counter,
                inferred_task_counter,
            )
            TaskListManager._global_tasklist_counter = max(
                TaskListManager._global_tasklist_counter,
                saved_tasklist_counter,
                inferred_tasklist_counter,
            )

            return True
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 恢复任务列表失败: {e}")
            return False

    def _build_agent_state(self, timestamp: str) -> Optional[Dict[str, Any]]:
        """在内存中构造 _state.json 的内容（不落盘）。

        参数:
            timestamp: 会话时间戳，用于 metadata 记录

        返回:
            状态数据字典；无 agent 时返回 None。
        """
        if not self.agent:
            return None

        # 保存短期记忆
        short_term_memories = []
        try:
            from jarvis.jarvis_utils.globals import get_short_term_memories

            short_term_memories = get_short_term_memories()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 获取短期记忆失败: {e}")

        # 构建要保存的状态数据
        state_data: Dict[str, Any] = {
            "short_term_memories": short_term_memories,
            "session_manager": {
                "prompt": self.prompt,
                "user_data": self.user_data,
                "addon_prompt": self.addon_prompt,
                "conversation_length": self.conversation_length,
                "non_interactive": self.non_interactive,
            },
            "agent_runtime": {
                "addon_prompt_skip_rounds": getattr(
                    self.agent, "_addon_prompt_skip_rounds", 0
                ),
                "no_tool_call_count": getattr(self.agent, "_no_tool_call_count", 0),
                "last_response_content": getattr(
                    self.agent, "_last_response_content", ""
                ),
                "recent_memories": getattr(self.agent, "recent_memories", []),
                "MAX_RECENT_MEMORIES": getattr(self.agent, "MAX_RECENT_MEMORIES", 10),
                "memory_tags": list(getattr(self.agent, "memory_tags", set())),
                "first": getattr(self.agent, "first", True),
                "pin_content": getattr(self.agent, "pin_content", ""),
                "goal_content": getattr(self.agent, "goal_content", ""),
                "pre_compressed_summary": getattr(
                    self.agent, "_pre_compressed_summary", None
                ),
                "pre_compressing": getattr(self.agent, "_pre_compressing", False),
                "pre_compress_snapshot_count": getattr(
                    self.agent, "_pre_compress_snapshot_count", 0
                ),
                "secret_guard_mapping": getattr(
                    self.agent, "secret_guard_mapping", {}
                ),
            },
            "metadata": {
                "agent_name": self.agent_name,
                "timestamp": timestamp,
            },
        }

        # 如果是CodeAgent，额外保存CodeAgent特定状态
        if hasattr(self.agent, "start_commit"):
            state_data["code_agent"] = {
                "disable_review": getattr(self.agent, "disable_review", False),
                "review_max_iterations": getattr(
                    self.agent, "review_max_iterations", 3
                ),
                "tool_group": getattr(self.agent, "tool_group", "default"),
                "root_dir": getattr(self.agent, "root_dir", os.getcwd()),
                "prefix": getattr(self.agent, "prefix", ""),
                "suffix": getattr(self.agent, "suffix", ""),
            }

        # 保存RulesManager状态（已激活的规则列表）
        if hasattr(self.agent, "rules_manager") and self.agent.rules_manager:
            state_data["rules_manager"] = {
                "loaded_rules": list(
                    getattr(self.agent.rules_manager, "loaded_rules", set())
                ),
                "active_rules": list(
                    getattr(self.agent.rules_manager, "_active_rules", set())
                ),
                # 新增：保存动态加载的规则内容
                "loaded_rules_content": getattr(
                    self.agent.rules_manager, "_loaded_rules", {}
                ),
            }

        # 保存Timer定时器状态
        try:
            from jarvis.jarvis_tools.timer import get_timer_manager

            timer_manager = get_timer_manager()
            timer_state = timer_manager.get_state()
            if timer_state.get("tasks"):
                state_data["timer"] = timer_state
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 保存定时器状态失败: {e}")

        return state_data

    def _restore_agent_state(self) -> None:
        """从会话文件恢复SessionManager和Agent运行时状态。"""
        if not self.agent:
            return

        try:
            if not self.last_restored_session:
                return

            # 从会话文件的 session_meta.state 读取状态数据
            meta = self._load_session_meta(self.last_restored_session)
            state_data = meta.get("state") or {}
            if not state_data:
                PrettyOutput.auto_print("ℹ️ 会话文件无状态数据，跳过状态恢复")
                return

            # 恢复短期记忆
            restored_short_term_count = 0
            try:
                short_term_memories = state_data.get("short_term_memories", [])
                if short_term_memories:
                    from jarvis.jarvis_utils.globals import (
                        add_short_term_memory,
                    )

                    for memory_data in short_term_memories:
                        try:
                            add_short_term_memory(memory_data)
                            restored_short_term_count += 1
                        except Exception as e:
                            PrettyOutput.auto_print(f"⚠️ 恢复短期记忆失败: {e}")

                    if restored_short_term_count > 0:
                        PrettyOutput.auto_print(
                            f"💾 已恢复 {restored_short_term_count} 条短期记忆"
                        )
                    else:
                        PrettyOutput.auto_print("💾 没有短期记忆需要恢复")
                else:
                    PrettyOutput.auto_print("💾 没有短期记忆需要恢复")
            except Exception as e:
                PrettyOutput.auto_print(f"⚠️ 恢复短期记忆失败: {e}")

            # 注意：短期记忆已在上面恢复，这里不再处理

            # 恢复SessionManager状态
            session_manager_state = state_data.get("session_manager", {})
            if session_manager_state:
                self.prompt = session_manager_state.get("prompt", "")
                self.user_data = session_manager_state.get("user_data", {})
                self.addon_prompt = session_manager_state.get("addon_prompt", "")
                self.conversation_length = session_manager_state.get(
                    "conversation_length", 0
                )
                self.non_interactive = session_manager_state.get(
                    "non_interactive", False
                )
                PrettyOutput.auto_print("✅ SessionManager状态已恢复")

            # 恢复Agent运行时状态
            agent_runtime_state = state_data.get("agent_runtime", {})
            # 恢复会话后，将 first 标志设置为 False，避免重复执行首次运行初始化
            self.agent.first = False
            if agent_runtime_state:
                # 恢复最近记忆队列
                self.agent.recent_memories = agent_runtime_state.get(
                    "recent_memories", []
                )
                self.agent.MAX_RECENT_MEMORIES = agent_runtime_state.get(
                    "MAX_RECENT_MEMORIES", 10
                )
                # 恢复记忆标签
                memory_tags = agent_runtime_state.get("memory_tags", [])
                if memory_tags:
                    self.agent.memory_tags = set(memory_tags)
                # 恢复Pin内容
                pin_content = agent_runtime_state.get("pin_content", "")
                if pin_content:
                    self.agent.pin_content = pin_content
                    PrettyOutput.auto_print(f"✅ 已恢复固定内容: {pin_content[:50]}...")

                # 恢复当前目标
                goal_content = agent_runtime_state.get("goal_content", "")
                if goal_content:
                    self.agent.goal_content = goal_content
                    PrettyOutput.auto_print(f"✅ 已恢复当前目标: {goal_content[:50]}...")

                # 恢复预压缩状态
                pre_compressed_summary = agent_runtime_state.get(
                    "pre_compressed_summary", None
                )
                if pre_compressed_summary:
                    self.agent._pre_compressed_summary = pre_compressed_summary
                    # 压缩已完成，恢复后无需重新预压缩
                    self.agent._pre_compressing = False
                else:
                    self.agent._pre_compressed_summary = None
                    # 如果保存时正在压缩，恢复后重新启动预压缩
                    was_pre_compressing = agent_runtime_state.get(
                        "pre_compressing", False
                    )
                    self.agent._pre_compressing = False
                    if was_pre_compressing:
                        # 重新启动后台预压缩
                        self.agent._start_background_pre_compression()

                self.agent._pre_compress_snapshot_count = agent_runtime_state.get(
                    "pre_compress_snapshot_count", 0
                )

                # 恢复 secret-guard 脱敏映射（占位符→真实值）
                secret_guard_mapping = agent_runtime_state.get(
                    "secret_guard_mapping", {}
                )
                if isinstance(secret_guard_mapping, dict):
                    # 该属性为动态添加，用 setattr 避免类型检查报错
                    setattr(self.agent, "secret_guard_mapping", dict(secret_guard_mapping))

                PrettyOutput.auto_print("✅ Agent运行时状态已恢复")

            # 恢复CodeAgent特定状态
            if hasattr(self.agent, "start_commit"):
                code_agent_state = state_data.get("code_agent", {}) or state_data.get(
                    "codeagent", {}
                )  # 兼容旧格式
                if code_agent_state:
                    self.agent.disable_review = code_agent_state.get(
                        "disable_review", False
                    )
                    self.agent.review_max_iterations = code_agent_state.get(
                        "review_max_iterations", 3
                    )
                    self.agent.tool_group = code_agent_state.get(
                        "tool_group", "default"
                    )
                    self.agent.root_dir = code_agent_state.get("root_dir", os.getcwd())
                    self.agent.prefix = code_agent_state.get("prefix", "")
                    self.agent.suffix = code_agent_state.get("suffix", "")
                    PrettyOutput.auto_print("✅ CodeAgent配置已恢复")

            # 恢复RulesManager状态（已激活的规则）
            if hasattr(self.agent, "rules_manager") and self.agent.rules_manager:
                rules_manager_state = state_data.get("rules_manager", {})
                if rules_manager_state:
                    # 恢复动态加载的规则内容
                    loaded_rules_content = rules_manager_state.get(
                        "loaded_rules_content", {}
                    )
                    if loaded_rules_content:
                        self.agent.rules_manager._loaded_rules.update(
                            loaded_rules_content
                        )
                        PrettyOutput.auto_print(
                            f"✅ 已恢复 {len(loaded_rules_content)} 条动态加载的规则内容"
                        )

                    # loaded_rules = rules_manager_state.get("loaded_rules", [])  # 未使用，保留以供将来参考
                    active_rules = rules_manager_state.get("active_rules", [])

                    # 重新加载规则
                    reactivated_count = 0
                    for rule_name in active_rules:
                        try:
                            if hasattr(self.agent.rules_manager, "load_rule"):
                                self.agent.rules_manager.load_rule(rule_name)
                                reactivated_count += 1
                        except Exception:
                            pass  # 规则可能已不存在，静默失败

                    if reactivated_count > 0:
                        rule_names = ", ".join(active_rules)
                        PrettyOutput.auto_print(
                            f"✅ 已重新激活 {reactivated_count} 个规则: {rule_names}"
                        )

            # 恢复Timer定时器状态
            timer_state = state_data.get("timer")
            if timer_state:
                try:
                    from jarvis.jarvis_tools.timer import get_timer_manager

                    timer_manager = get_timer_manager()
                    timer_manager.restore_state(timer_state)
                except Exception as e:
                    PrettyOutput.auto_print(f"⚠ 恢复定时器状态失败: {e}")

        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 恢复Agent状态失败: {e}")

    def _restore_start_commit_info(self) -> None:
        """恢复CodeAgent的start_commit信息。"""
        if not self.agent:
            return
        if not self.agent:
            return

        # 只处理CodeAgent（有start_commit属性）
        if not hasattr(self.agent, "start_commit"):
            return

        if not self.last_restored_session:
            return

        try:
            # 从会话文件的 session_meta.commit 读取保存时的 commit 信息
            meta = self._load_session_meta(self.last_restored_session)
            commit_data = meta.get("commit") or {}

            # 获取保存的 commit 信息
            saved_start_commit = commit_data.get("start_commit")
            saved_last_backup_commit = commit_data.get("last_backup_commit")
            saved_current_commit = commit_data.get("current_commit")

            # 获取当前的最新 commit
            from jarvis.jarvis_utils.git_utils import get_latest_commit_hash

            current_commit = get_latest_commit_hash()

            # 验证：对比保存的 current_commit 和当前的 current_commit
            # 如果不一致，说明仓库状态已经改变（有新提交、reset、rebase 等）
            if saved_current_commit and saved_current_commit != current_commit:
                # 仓库状态已改变，忽略保存的 start_commit，使用当前最新 commit
                self.agent.start_commit = current_commit
                PrettyOutput.auto_print(
                    f"⚠️ 检测到仓库状态已改变（保存时: {saved_current_commit[:8]}..., 现在: {current_commit[:8] if current_commit else 'None'}...），"
                    f"已忽略保存的 start_commit，更新为当前 commit"
                )
            elif saved_start_commit:
                # 仓库状态未改变，可以恢复保存的 start_commit
                self.agent.start_commit = saved_start_commit
                # 同时恢复 last_backup_commit（如果有且agent支持）
                if saved_last_backup_commit and hasattr(
                    self.agent, "last_backup_commit"
                ):
                    self.agent.last_backup_commit = saved_last_backup_commit
                PrettyOutput.auto_print(
                    f"✅ 已恢复start_commit信息: {self.agent.start_commit[:8] if self.agent.start_commit else 'None'}..."
                )
                if saved_last_backup_commit:
                    PrettyOutput.auto_print(
                        f"✅ 已恢复last_backup_commit信息: {saved_last_backup_commit[:8]}..."
                    )
            else:
                # 没有保存的 start_commit，使用当前最新 commit
                self.agent.start_commit = current_commit
                PrettyOutput.auto_print(
                    f"✅ 已设置start_commit为当前commit: {current_commit[:8] if current_commit else 'None'}..."
                )
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 恢复commit信息失败: {e}")

    def clear_history(self) -> None:
        """
        Clears conversation history but keeps the system prompt by resetting the model state.
        """
        self.prompt = ""
        self.conversation_length = 0
        self.model.reset()

    def clear(self) -> None:
        """
        Clears the session state, resetting prompt and conversation length while
        preserving user_data. This method is an alias of clear_history for backward
        compatibility with existing tests and callers.
        """
        self.clear_history()
