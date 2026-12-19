# -*- coding: utf-8 -*-
"""ACP（Agent Client Protocol）网关内置桥接。

Web Gateway 作为 **ACP client**，驱动外部 ACP agent 子进程（如 Claude Code、
Gemini CLI）。本模块负责：

1. 按 ``agent_type`` 从 :class:`AgentTypeRegistry` 取扩展类型声明
   （``entry_point`` / ``args`` / ``env``），以 stdio 方式启动 ACP agent 子进程；
2. 通过 ``agent-client-protocol`` 库的 ``ClientSideConnection`` 完成 ACP 握手
   （``initialize``）、建会话（``session/new``）、发提示（``session/prompt``）、
   取消（``session/cancel``）；
3. 实现 client 侧回调：``session/update`` 通知转发、权限请求（``request_permission``
   转发给前端等待决策）、文件系统能力（``fs/read_text_file`` / ``fs/write_text_file``
   转发到 **Agent 子进程** 执行，因为工作目录可能与网关不同）。

会话（``AcpSession``）按 ``session_id`` 管理，带 ``owner_id`` / ``access_acl``，
与 ``AgentInfo`` 的多用户 ACL 语义一致。

设计取舍：
- 不解析 ACP 语义的 WS 桥接（不同于 lsp_bridge）——这里需要把 ACP 的
  ``session/update`` 结构化事件转成前端可消费的 JSON，并把前端的
  ``prompt`` / ``permission`` 决策映射回 ACP 调用。
- 文件系统能力转发到 Agent 子进程：网关与 Agent 的工作目录可能不同，
  由 Agent 侧（其 cwd 即工作目录）执行读/写最准确。
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Dict
from typing import List
from typing import Optional

logger = logging.getLogger(__name__)

# 单条 ACP 消息体上限（防御畸形输入，16 MiB）
MAX_MESSAGE_BYTES = 16 * 1024 * 1024


# ---------------------------------------------------------------------------
# 会话数据结构
# ---------------------------------------------------------------------------
@dataclass
class AcpSession:
    """一个 ACP 会话（对应外部 ACP agent 的一个 session）。"""

    session_id: str
    agent_type: str
    working_dir: str
    owner_id: Optional[str] = None
    access_acl: Dict[str, List[str]] = field(default_factory=dict)
    # ACP 侧 session id（由 agent 的 session/new 返回）
    acp_session_id: Optional[str] = None
    # 连接与子进程（由 AcpSessionManager 持有）
    connection: Any = None
    process: Any = None
    # 前端事件订阅回调（由 WS 端点注册）
    sender: Optional[Any] = None
    # 待决的权限请求：request_id -> Future（由 WS 端点回填决策）
    pending_permissions: Dict[str, asyncio.Future] = field(default_factory=dict)
    # 会话状态
    status: str = "starting"
    created_at: float = 0.0
    closed: bool = False
    # fs 能力转发器：async (payload, response_type, field) -> Any
    fs_forwarder: Optional[Any] = None
    # spawn_agent_process 的异步上下文管理器（用于关闭时 __aexit__）
    _ctx: Optional[Any] = None
    # 当前进行中的 prompt 任务（用于取消与并发保护）
    prompt_task: Optional[asyncio.Task] = None
    # 会话级锁：同一会话同一时刻只允许一个 prompt
    prompt_lock: Optional[asyncio.Lock] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "agent_type": self.agent_type,
            "working_dir": self.working_dir,
            "owner_id": self.owner_id,
            "access_acl": self.access_acl,
            "acp_session_id": self.acp_session_id,
            "status": self.status,
            "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# 权限决策映射
# ---------------------------------------------------------------------------
def _pick_permission_option(
    options: List[Any], decision: str
) -> Optional[str]:
    """根据前端决策字符串挑选 ACP 权限选项的 option_id。

    decision 取值：allow_once / allow_always / reject_once / reject_always。
    优先精确匹配 kind；匹配不到时按 allow/reject 大类回退。
    """
    if not options:
        return None
    kinds = []
    for opt in options:
        kind = getattr(opt, "kind", None)
        if kind is None and isinstance(opt, dict):
            kind = opt.get("kind")
        option_id = getattr(opt, "option_id", None)
        if option_id is None and isinstance(opt, dict):
            option_id = opt.get("option_id") or opt.get("optionId")
        kinds.append((str(kind or ""), str(option_id or "")))
    for kind, option_id in kinds:
        if kind == decision:
            return option_id
    if decision.startswith("allow"):
        for kind, option_id in kinds:
            if kind.startswith("allow"):
                return option_id
    if decision.startswith("reject"):
        for kind, option_id in kinds:
            if kind.startswith("reject"):
                return option_id
    return kinds[0][1] if kinds else None


def _options_to_dicts(options: List[Any]) -> List[Dict[str, Any]]:
    """把 ACP PermissionOption 列表转为前端可消费的 dict 列表。"""
    result: List[Dict[str, Any]] = []
    for opt in options or []:
        if isinstance(opt, dict):
            result.append(
                {
                    "option_id": opt.get("option_id") or opt.get("optionId") or "",
                    "name": opt.get("name") or "",
                    "kind": opt.get("kind") or "",
                }
            )
            continue
        result.append(
            {
                "option_id": getattr(opt, "option_id", "") or "",
                "name": getattr(opt, "name", "") or "",
                "kind": getattr(opt, "kind", "") or "",
            }
        )
    return result


def _content_block_to_dict(block: Any) -> Dict[str, Any]:
    """把 ACP 内容块（TextContentBlock 等）转为可 JSON 序列化的 dict。"""
    if isinstance(block, dict):
        return block
    # pydantic model：dump 时保留 type 字段
    try:
        dumped = block.model_dump(by_alias=True, exclude_none=True)
        return dumped if isinstance(dumped, dict) else {"type": "text", "text": str(block)}
    except Exception:
        return {"type": "text", "text": str(block)}


def _session_update_to_dict(update: Any) -> Dict[str, Any]:
    """把 ACP SessionNotification.update 转为前端可消费的 dict。"""
    if isinstance(update, dict):
        return update
    try:
        dumped = update.model_dump(by_alias=True, exclude_none=True)
        if isinstance(dumped, dict):
            return dumped
    except Exception:
        pass
    return {"session_update": getattr(update, "session_update", "unknown")}


# ---------------------------------------------------------------------------
# ACP Client 回调实现
# ---------------------------------------------------------------------------
class AcpClientBridge:
    """实现 ACP Client 协议回调，把事件转发给前端。

    由 ``AcpSessionManager`` 为每个会话创建，绑定该会话的 ``AcpSession``。
    """

    def __init__(self, session: AcpSession) -> None:
        self.session = session

    async def _emit(self, event: Dict[str, Any]) -> None:
        """向前端订阅者发送一条事件（无订阅者时仅记录日志）。"""
        sender = self.session.sender
        if sender is None:
            logger.debug(
                "[acp_bridge] 无订阅者，丢弃事件 type=%s session=%s",
                event.get("type"),
                self.session.session_id,
            )
            return
        try:
            result = sender(event)
            if asyncio.iscoroutine(result):
                await result
        except Exception as e:
            logger.warning("[acp_bridge] 转发事件到前端失败: %s", e)

    # --- ACP Client 协议回调 -------------------------------------------
    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        """收到 agent 的 session/update 通知，转发给前端。"""
        await self._emit(
            {
                "type": "session_update",
                "session_id": self.session.session_id,
                "acp_session_id": session_id,
                "update": _session_update_to_dict(update),
            }
        )

    async def request_permission(
        self,
        session_id: str,
        tool_call: Any,
        options: List[Any],
        **kwargs: Any,
    ) -> Any:
        """收到 agent 的权限请求，转发给前端并等待决策。

        前端通过 WS 发送 ``permission_response`` 消息回填决策；超时（默认 300s）
        或会话关闭时按拒绝处理。
        """
        from acp.schema import AllowedOutcome
        from acp.schema import DeniedOutcome
        from acp.schema import RequestPermissionResponse

        request_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self.session.pending_permissions[request_id] = future
        tool_call_dict = (
            tool_call
            if isinstance(tool_call, dict)
            else (
                tool_call.model_dump(by_alias=True, exclude_none=True)
                if hasattr(tool_call, "model_dump")
                else {"raw": str(tool_call)}
            )
        )
        await self._emit(
            {
                "type": "permission_request",
                "session_id": self.session.session_id,
                "acp_session_id": session_id,
                "request_id": request_id,
                "tool_call": tool_call_dict,
                "options": _options_to_dicts(options),
            }
        )
        try:
            decision = await asyncio.wait_for(future, timeout=300.0)
        except asyncio.TimeoutError:
            logger.warning(
                "[acp_bridge] 权限请求超时，按拒绝处理 request_id=%s", request_id
            )
            decision = "reject_once"
        except asyncio.CancelledError:
            decision = "reject_once"
        finally:
            self.session.pending_permissions.pop(request_id, None)

        option_id = _pick_permission_option(options, str(decision or "reject_once"))
        if option_id:
            return RequestPermissionResponse(
                outcome=AllowedOutcome(outcome="selected", option_id=option_id)
            )
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: Optional[int] = None,
        limit: Optional[int] = None,
        **kwargs: Any,
    ) -> Any:
        """把 fs/read_text_file 转发到 Agent 子进程执行。

        网关与 Agent 子进程的工作目录可能不同，由 Agent 侧（其 cwd 即工作目录）
        执行读写最准确。转发失败时回退到网关侧直接读文件。
        """
        from acp.schema import ReadTextFileResponse

        content = await self._forward_fs_read(path, line, limit)
        if content is None:
            content = await self._local_read_text_file(path, line, limit)
        return ReadTextFileResponse(content=content)

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> Any:
        """把 fs/write_text_file 转发到 Agent 子进程执行。"""
        from acp.schema import WriteTextFileResponse

        ok = await self._forward_fs_write(path, content)
        if not ok:
            await self._local_write_text_file(path, content)
        return WriteTextFileResponse()

    # --- 文件系统能力转发到 Agent 子进程 --------------------------------
    async def _forward_fs_read(
        self, path: str, line: Optional[int], limit: Optional[int]
    ) -> Optional[str]:
        """请求 Agent 子进程执行 fs/read_text_file；失败返回 None。"""
        process = self.session.process
        if process is None:
            return None
        request_id = uuid.uuid4().hex
        payload = {
            "type": "fs_read_request",
            "request_id": request_id,
            "path": path,
            "line": line,
            "limit": limit,
        }
        return await self._forward_fs(payload, "fs_read_response", "content")

    async def _forward_fs_write(self, path: str, content: str) -> bool:
        """请求 Agent 子进程执行 fs/write_text_file；失败返回 False。"""
        process = self.session.process
        if process is None:
            return False
        request_id = uuid.uuid4().hex
        payload = {
            "type": "fs_write_request",
            "request_id": request_id,
            "path": path,
            "content": content,
        }
        result = await self._forward_fs(payload, "fs_write_response", "success")
        return bool(result)

    async def _forward_fs(
        self, payload: Dict[str, Any], response_type: str, field: str
    ) -> Any:
        """把 fs 请求发给 Agent 子进程并等待响应。

        通过 Agent 子进程的 stdin/stdout 之外的旁路？——这里采用「向子进程
        写入一条 JSON 行」的约定：Agent 侧需实现对应的 fs 请求处理。
        由于 ACP agent 自身的 stdio 被 ACP 协议占用，这里转发通过
        ``AcpSessionManager`` 注入的 fs 转发器完成（见 ``fs_forwarder``）。
        """
        forwarder = getattr(self.session, "fs_forwarder", None)
        if forwarder is None:
            return None
        try:
            return await forwarder(payload, response_type, field)
        except Exception as e:
            logger.warning("[acp_bridge] 转发 fs 请求到 Agent 子进程失败: %s", e)
            return None

    async def auth_status_update(
        self, state: Any, accounts: Any = None, **kwargs: Any
    ) -> None:
        """收到 agent 的 auth/status_update 通知（当前不转发前端）。"""
        return None

    async def create_elicitation(
        self, message: str, mode: Any = None, **kwargs: Any
    ) -> Any:
        """收到 agent 的 elicitation/create 请求（当前不支持，返回空结果）。"""
        return None

    async def complete_elicitation(
        self, elicitation_id: str, **kwargs: Any
    ) -> None:
        return None

    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        session_id: Optional[str] = None,
        tool_call_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Any:
        """收到 agent 的 mcp/message 请求（当前不支持，返回空结果）。"""
        return None

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: Optional[List[str]] = None,
        env: Optional[List[Any]] = None,
        cwd: Optional[str] = None,
        output_byte_limit: Optional[int] = None,
        **kwargs: Any,
    ) -> Any:
        """terminal 能力未启用（initialize 中 terminal=False）。"""
        return None

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        return None

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        return None

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        return None

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        return None

    async def ext_method(
        self, method: str, params: Dict[str, Any]
    ) -> Dict[str, Any]:
        return {}

    async def ext_notification(
        self, method: str, params: Dict[str, Any]
    ) -> None:
        return None

    def on_connect(self, conn: Any) -> None:
        return None

    # --- 网关侧直接文件读写（回退路径） --------------------------------
    async def _local_read_text_file(
        self, path: str, line: Optional[int], limit: Optional[int]
    ) -> str:
        """网关侧直接读文件（转发失败时的回退）。"""
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                if line is not None and line > 1:
                    lines = f.readlines()
                    start = line - 1
                    end = start + limit if limit else None
                    return "".join(lines[start:end])
                if limit:
                    return "".join(f.readlines()[:limit])
                return f.read()
        except Exception as e:
            logger.warning("[acp_bridge] 网关侧读文件失败 %s: %s", path, e)
            return ""

    async def _local_write_text_file(self, path: str, content: str) -> None:
        """网关侧直接写文件（转发失败时的回退）。"""
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            logger.warning("[acp_bridge] 网关侧写文件失败 %s: %s", path, e)


# ---------------------------------------------------------------------------
# 会话管理器
# ---------------------------------------------------------------------------
class AcpSessionManager:
    """管理全部 ACP 会话（进程内全局单例）。"""

    _instance: Optional["AcpSessionManager"] = None

    def __init__(self) -> None:
        self._sessions: Dict[str, AcpSession] = {}
        self._lock = asyncio.Lock()

    @classmethod
    def instance(cls) -> "AcpSessionManager":
        if cls._instance is None:
            cls._instance = AcpSessionManager()
        return cls._instance

    # --- 会话查询 --------------------------------------------------------
    def get(self, session_id: str) -> Optional[AcpSession]:
        return self._sessions.get(session_id)

    def list_sessions(self) -> List[Dict[str, Any]]:
        return [s.to_dict() for s in self._sessions.values()]

    def check_access(
        self,
        session: AcpSession,
        user_id: Optional[str],
        is_admin: bool,
        need: str = "read",
    ) -> bool:
        """检查用户对会话的访问权限（与 AgentInfo 的 ACL 语义一致）。

        owner 与 admin 始终可访问；其他用户需在 access_acl[need] 中。
        """
        if is_admin or not user_id or user_id == "system":
            return True
        if session.owner_id and session.owner_id == user_id:
            return True
        acl = session.access_acl or {}
        allowed = acl.get(need) or []
        return user_id in allowed

    # --- 会话生命周期 ----------------------------------------------------
    async def create_session(
        self,
        agent_type: str,
        working_dir: str,
        owner_id: Optional[str] = None,
        access_acl: Optional[Dict[str, List[str]]] = None,
        fs_forwarder: Optional[Any] = None,
    ) -> AcpSession:
        """启动 ACP agent 子进程并建立会话。

        Raises:
            RuntimeError: 类型未声明 entry_point、进程启动失败或握手失败。
        """
        from jarvis.jarvis_web_gateway.agent_types import AgentTypeRegistry

        spec = None
        for item in AgentTypeRegistry.instance().list_agent_types():
            if item["name"] == agent_type:
                spec = item
                break
        if spec is None:
            raise RuntimeError(f"未知 Agent 类型: {agent_type}")
        entry_point = spec.get("entry_point") or ""
        if not entry_point:
            raise RuntimeError(f"Agent 类型 {agent_type} 缺少 entry_point")

        working_dir = os.path.abspath(os.path.expanduser(working_dir))
        if not os.path.isdir(working_dir):
            os.makedirs(working_dir, exist_ok=True)

        session_id = uuid.uuid4().hex
        session = AcpSession(
            session_id=session_id,
            agent_type=agent_type,
            working_dir=working_dir,
            owner_id=owner_id,
            access_acl=access_acl or {},
            status="starting",
            created_at=time.time(),
            fs_forwarder=fs_forwarder,
        )

        bridge = AcpClientBridge(session)
        try:
            from acp import spawn_agent_process

            env = os.environ.copy()
            for key, value in (spec.get("env") or {}).items():
                env.setdefault(str(key), str(value))
            args = [str(a) for a in (spec.get("args") or [])]

            # 使用 spawn_agent_process 启动子进程并拿到 ClientSideConnection
            ctx = spawn_agent_process(
                bridge, entry_point, *args, env=env, cwd=working_dir
            )
            conn, process = await ctx.__aenter__()
            session.connection = conn
            session.process = process
            session._ctx = ctx

            # 握手：initialize
            from acp.schema import ClientCapabilities
            from acp.schema import FileSystemCapabilities
            from acp.schema import Implementation

            await conn.initialize(
                protocol_version=1,
                client_capabilities=ClientCapabilities(
                    fs=FileSystemCapabilities(
                        read_text_file=True, write_text_file=True
                    ),
                    terminal=False,
                ),
                client_info=Implementation(name="jarvis-web-gateway", version="1.0"),
            )
            # 建会话：session/new
            resp = await conn.new_session(cwd=working_dir)
            session.acp_session_id = resp.session_id
            session.status = "ready"
        except Exception:
            await self._cleanup_session(session)
            raise

        async with self._lock:
            self._sessions[session_id] = session
        logger.info(
            "[acp_bridge] 创建 ACP 会话 session_id=%s agent_type=%s acp_session=%s",
            session_id,
            agent_type,
            session.acp_session_id,
        )
        return session

    async def prompt(self, session: AcpSession, text: str) -> Dict[str, Any]:
        """向 ACP 会话发送一条文本提示并等待完成。

        同一会话并发调用时串行化（后到者等待前一个 prompt 结束）。
        """
        from acp.schema import TextContentBlock

        if session.closed or session.connection is None:
            raise RuntimeError("ACP 会话已关闭")
        if session.prompt_lock is None:
            session.prompt_lock = asyncio.Lock()
        async with session.prompt_lock:
            if session.closed or session.connection is None:
                raise RuntimeError("ACP 会话已关闭")
            task = asyncio.ensure_future(
                session.connection.prompt(
                    session_id=session.acp_session_id or "",
                    prompt=[TextContentBlock(type="text", text=text)],
                )
            )
            session.prompt_task = task
            try:
                resp = await task
            finally:
                session.prompt_task = None
        return {
            "stop_reason": getattr(resp, "stop_reason", None),
            "usage": (
                resp.usage.model_dump(by_alias=True, exclude_none=True)
                if getattr(resp, "usage", None) is not None
                and hasattr(resp.usage, "model_dump")
                else None
            ),
        }

    async def cancel(self, session: AcpSession) -> None:
        """取消当前 prompt。"""
        if session.closed or session.connection is None:
            return
        try:
            await session.connection.cancel(session_id=session.acp_session_id or "")
        except Exception as e:
            logger.warning("[acp_bridge] 取消 prompt 失败: %s", e)

    def resolve_permission(
        self, session: AcpSession, request_id: str, decision: str
    ) -> bool:
        """回填前端权限决策（由 WS 端点调用）。"""
        future = session.pending_permissions.get(request_id)
        if future is None or future.done():
            return False
        future.set_result(str(decision or "reject_once"))
        return True

    async def close_session(self, session_id: str) -> bool:
        """关闭并清理会话。"""
        async with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        await self._cleanup_session(session)
        return True

    async def _cleanup_session(self, session: AcpSession) -> None:
        """清理会话资源（子进程、连接、待决权限）。"""
        if session.closed:
            return
        session.closed = True
        session.status = "closed"
        # 拒绝所有待决权限请求
        for future in list(session.pending_permissions.values()):
            if not future.done():
                future.cancel()
        session.pending_permissions.clear()
        # 关闭连接与子进程
        ctx = getattr(session, "_ctx", None)
        if ctx is not None:
            try:
                await ctx.__aexit__(None, None, None)
            except Exception as e:
                logger.warning("[acp_bridge] 关闭 ACP 连接失败: %s", e)
        process = session.process
        if process is not None and getattr(process, "returncode", None) is None:
            try:
                process.terminate()
                await asyncio.wait_for(process.wait(), timeout=5.0)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        session.connection = None
        session.process = None

    async def shutdown(self) -> None:
        """关闭全部会话（应用退出时调用）。"""
        async with self._lock:
            ids = list(self._sessions.keys())
        for sid in ids:
            await self.close_session(sid)
