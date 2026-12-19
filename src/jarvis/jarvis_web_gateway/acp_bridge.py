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
   转发给前端等待决策）、文件系统能力（``fs/read_text_file`` / ``fs/write_text_file``，
   网关侧直接读写并限制在会话 ``working_dir`` 内）、终端能力（``terminal/*``，
   网关侧启动子进程并缓冲输出）、elicitation（转发前端等待响应）、MCP 消息代理
   （``mcp/message``，按会话声明的 MCP server 转发到网关侧 MCP 客户端）；
4. 封装 ACP 会话级能力（mode / config / title / fork / load / list / status /
   options / delete / archive / resume / close / authenticate / auth_status /
   providers / logout）供网关路由调用。

会话（``AcpSession``）按 ``session_id`` 管理，带 ``owner_id`` / ``access_acl``，
与 ``AgentInfo`` 的多用户 ACL 语义一致。

设计取舍：
- 不解析 ACP 语义的 WS 桥接（不同于 lsp_bridge）——这里需要把 ACP 的
  ``session/update`` 结构化事件转成前端可消费的 JSON，并把前端的
  ``prompt`` / ``permission`` / ``elicitation`` 决策映射回 ACP 调用。
- 文件系统与终端能力都在网关侧执行（agent 的 stdio 已被 ACP 协议占用，
  外部 agent 不可改），路径/工作目录统一限制在会话 ``working_dir`` 内。
- ACP 的 unstable 方法（elicitation / auth 状态 / session fork / archive /
  status / options / title / providers 等）需要 ``use_unstable_protocol=True``，
  在创建连接时透传。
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

# 终端输出缓冲默认上限（字节）：agent 未指定 outputByteLimit 时使用
DEFAULT_TERMINAL_OUTPUT_LIMIT = 1024 * 1024
# 终端子进程等待退出/清理的超时（秒）
TERMINAL_WAIT_TIMEOUT = 300.0
TERMINAL_KILL_TIMEOUT = 5.0


# ---------------------------------------------------------------------------
# 终端数据结构
# ---------------------------------------------------------------------------
@dataclass
class _Terminal:
    """一个由网关侧托管的终端子进程（对应 ACP ``terminal/create``）。"""

    terminal_id: str
    session_id: str
    process: Any = None
    # 输出缓冲（bytearray，超过 output_byte_limit 时丢弃头部并置 truncated）
    output: bytearray = field(default_factory=bytearray)
    output_byte_limit: int = DEFAULT_TERMINAL_OUTPUT_LIMIT
    truncated: bool = False
    # 进程退出状态（退出后填充）
    exit_code: Optional[int] = None
    signal: Optional[str] = None
    exit_event: Optional[asyncio.Event] = None
    reader_task: Optional[asyncio.Task] = None
    released: bool = False

    def append_output(self, data: bytes) -> None:
        """追加输出并按上限截断（保留尾部最新内容）。"""
        if not data:
            return
        limit = self.output_byte_limit
        self.output.extend(data)
        if limit >= 0 and len(self.output) > limit:
            del self.output[: len(self.output) - limit]
            self.truncated = True

    def exit_status(self) -> Optional[Any]:
        """构造 ACP TerminalExitStatus（进程未退出时返回 None）。"""
        if self.exit_code is None and self.signal is None:
            return None
        from acp.schema import TerminalExitStatus

        return TerminalExitStatus(exit_code=self.exit_code, signal=self.signal)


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
    # 待决的 elicitation 请求：request_id -> Future（由 WS 端点回填响应）
    pending_elicitations: Dict[str, asyncio.Future] = field(default_factory=dict)
    # 网关侧托管的终端：terminal_id -> _Terminal
    terminals: Dict[str, _Terminal] = field(default_factory=dict)
    # 网关侧托管的 MCP 客户端：server_id -> McpClient
    mcp_clients: Dict[str, Any] = field(default_factory=dict)
    # 会话状态
    status: str = "starting"
    created_at: float = 0.0
    closed: bool = False
    # spawn_agent_process 的异步上下文管理器（用于关闭时 __aexit__）
    _ctx: Optional[Any] = None
    # 当前进行中的 prompt 任务（用于取消与并发保护）
    prompt_task: Optional[asyncio.Task] = None
    # 会话级锁：同一会话同一时刻只允许一个 prompt
    prompt_lock: Optional[asyncio.Lock] = None
    # 会话元信息（来自 session/new 或后续 set_* 调用）
    modes: Optional[Dict[str, Any]] = None
    config_options: Optional[List[Dict[str, Any]]] = None
    title: Optional[str] = None
    # initialize 响应中的 agent 能力（用于判断 agent 是否支持某会话级方法）
    agent_capabilities: Optional[Dict[str, Any]] = None
    auth_methods: Optional[List[Dict[str, Any]]] = None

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
            "title": self.title,
            "modes": self.modes,
            "config_options": self.config_options,
            "agent_capabilities": self.agent_capabilities,
            "auth_methods": self.auth_methods,
        }


def _model_to_dict(model: Any) -> Any:
    """把 pydantic model（或 dict）转为 JSON 可序列化的 camelCase dict。"""
    if model is None:
        return None
    if isinstance(model, dict):
        return model
    try:
        return model.model_dump(mode="json", by_alias=True, exclude_none=True)
    except Exception:
        return model


def _models_to_dicts(models: Any) -> Any:
    """把 model 列表转为 dict 列表（None 透传）。"""
    if models is None:
        return None
    return [_model_to_dict(m) for m in models]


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
        """实现 ACP client 的 fs/read_text_file 能力。

        按 ACP 协议，文件系统能力由 **client（网关）** 提供、由 agent 调用，
        不存在「转发到 agent 子进程」的通道（agent 的 stdio 已被 ACP 协议占用，
        且外部 agent 不可改）。因此这里直接在网关侧读取，并限制在会话工作目录
        内（相对路径按 working_dir 解析，越界拒绝）。
        """
        from acp.schema import ReadTextFileResponse

        resolved = self._resolve_session_path(path)
        return ReadTextFileResponse(
            content=await self._local_read_text_file(resolved, line, limit)
        )

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> Any:
        """实现 ACP client 的 fs/write_text_file 能力（网关侧写入，限制在工作目录内）。"""
        from acp.schema import WriteTextFileResponse

        resolved = self._resolve_session_path(path)
        await self._local_write_text_file(resolved, content)
        return WriteTextFileResponse()

    def _resolve_session_path(self, path: str) -> str:
        """把 agent 传来的路径解析为会话工作目录内的绝对路径。

        相对路径按 ``session.working_dir`` 解析；解析结果必须落在工作目录内，
        否则拒绝（抛 ValueError，由 ACP 层转成错误响应）。
        """
        working_dir = os.path.realpath(self.session.working_dir or os.getcwd())
        candidate = path if os.path.isabs(path) else os.path.join(working_dir, path)
        # realpath 同时解析符号链接，防止通过链接逃出工作目录
        resolved = os.path.realpath(candidate)
        try:
            common = os.path.commonpath([working_dir, resolved])
        except ValueError:
            common = ""
        if common != working_dir:
            raise ValueError(
                f"path escapes session working_dir: {path} (working_dir={working_dir})"
            )
        return resolved

    async def auth_status_update(
        self, state: Any, accounts: Any = None, **kwargs: Any
    ) -> None:
        """收到 agent 的 auth/status_update 通知，转发给前端。"""
        await self._emit(
            {
                "type": "auth_status_update",
                "session_id": self.session.session_id,
                "state": state,
                "accounts": _models_to_dicts(accounts) or [],
            }
        )

    async def create_elicitation(
        self, message: str, mode: Any = None, **kwargs: Any
    ) -> Any:
        """收到 agent 的 elicitation/create 请求，转发给前端并等待响应。

        前端通过 WS 发送 ``elicitation_response`` 回填：
        ``{"type": "elicitation_response", "request_id": str,
           "action": "accept"|"decline"|"cancel", "content": {...}}``。
        超时（默认 300s）、会话关闭或无订阅者时按 cancel 处理。
        """
        from acp.schema import AcceptElicitationResponse
        from acp.schema import CancelElicitationResponse
        from acp.schema import DeclineElicitationResponse
        from acp.schema import OtherElicitationResponse

        request_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self.session.pending_elicitations[request_id] = future
        mode_dict = _model_to_dict(mode) if mode is not None else None
        await self._emit(
            {
                "type": "elicitation_request",
                "session_id": self.session.session_id,
                "request_id": request_id,
                "message": message,
                "mode": mode_dict,
            }
        )
        try:
            payload = await asyncio.wait_for(future, timeout=300.0)
        except asyncio.TimeoutError:
            logger.warning(
                "[acp_bridge] elicitation 请求超时，按 cancel 处理 request_id=%s",
                request_id,
            )
            payload = {"action": "cancel"}
        except asyncio.CancelledError:
            payload = {"action": "cancel"}
        finally:
            self.session.pending_elicitations.pop(request_id, None)

        if not isinstance(payload, dict):
            payload = {"action": str(payload or "cancel")}
        action = str(payload.get("action") or "cancel")
        if action == "accept":
            content = payload.get("content")
            return AcceptElicitationResponse(
                content=content if isinstance(content, dict) else {}
            )
        if action == "decline":
            return DeclineElicitationResponse()
        if action == "cancel":
            return CancelElicitationResponse()
        return OtherElicitationResponse(action=action)

    async def complete_elicitation(
        self, elicitation_id: str, **kwargs: Any
    ) -> None:
        """收到 agent 的 elicitation/complete 通知，转发给前端。"""
        await self._emit(
            {
                "type": "elicitation_complete",
                "session_id": self.session.session_id,
                "elicitation_id": elicitation_id,
            }
        )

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
        """收到 agent 的 mcp/message 请求，按会话声明的 MCP server 转发。

        响应必须是 ``McpResultResponse(result=...)`` 或
        ``McpErrorResponse(error=McpError(...))`` 二选一（ACP 协议要求）。
        网关侧按 ``session.mcp_clients[server_id]`` 找对应 MCP 客户端；
        找不到或执行失败时返回 ``McpErrorResponse``，不抛异常。
        """
        from acp.schema import McpError
        from acp.schema import McpErrorResponse
        from acp.schema import McpResultResponse

        client = self.session.mcp_clients.get(server_id)
        if client is None:
            return McpErrorResponse(
                error=McpError(
                    code=-32601,
                    message=f"unknown MCP server: {server_id}",
                )
            )
        try:
            result = await asyncio.to_thread(
                _dispatch_mcp_request, client, method, params or {}
            )
        except Exception as e:
            logger.warning(
                "[acp_bridge] MCP 请求失败 server_id=%s method=%s: %s",
                server_id,
                method,
                e,
            )
            return McpErrorResponse(
                error=McpError(code=-32603, message=str(e))
            )
        return McpResultResponse(result=result)

    # --- 终端能力（网关侧子进程） --------------------------------------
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
        """启动网关侧终端子进程（cwd 限制在会话 working_dir 内）。"""
        from acp.schema import CreateTerminalResponse

        if not command:
            raise ValueError("terminal command is required")
        work_dir = self._resolve_session_path(cwd) if cwd else os.path.realpath(
            self.session.working_dir or os.getcwd()
        )
        if not os.path.isdir(work_dir):
            raise ValueError(f"terminal cwd is not a directory: {work_dir}")
        child_env = os.environ.copy()
        for item in env or []:
            name = getattr(item, "name", None)
            value = getattr(item, "value", None)
            if name is None and isinstance(item, dict):
                name = item.get("name")
                value = item.get("value")
            if name:
                child_env[str(name)] = str(value if value is not None else "")
        limit = (
            int(output_byte_limit)
            if output_byte_limit is not None
            else DEFAULT_TERMINAL_OUTPUT_LIMIT
        )
        if limit < 0:
            limit = DEFAULT_TERMINAL_OUTPUT_LIMIT
        terminal_id = uuid.uuid4().hex
        terminal = _Terminal(
            terminal_id=terminal_id,
            session_id=session_id,
            output_byte_limit=limit,
            exit_event=asyncio.Event(),
        )
        try:
            process = await asyncio.create_subprocess_exec(
                command,
                *[str(a) for a in (args or [])],
                cwd=work_dir,
                env=child_env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except Exception as e:
            raise RuntimeError(f"failed to start terminal: {e}") from e
        terminal.process = process
        terminal.reader_task = asyncio.ensure_future(
            self._pump_terminal_output(terminal)
        )
        self.session.terminals[terminal_id] = terminal
        return CreateTerminalResponse(terminal_id=terminal_id)

    async def _pump_terminal_output(self, terminal: _Terminal) -> None:
        """后台读取终端输出到缓冲，进程退出后填充 exit_status。"""
        process = terminal.process
        try:
            if process is not None and process.stdout is not None:
                while True:
                    chunk = await process.stdout.read(4096)
                    if not chunk:
                        break
                    terminal.append_output(chunk)
            if process is not None:
                code = await process.wait()
                terminal.exit_code = code if code is not None and code >= 0 else None
                if code is not None and code < 0:
                    terminal.signal = str(-code)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug("[acp_bridge] 读取终端输出失败: %s", e)
        finally:
            if terminal.exit_event is not None:
                terminal.exit_event.set()

    def _get_terminal(self, terminal_id: str) -> _Terminal:
        terminal = self.session.terminals.get(terminal_id)
        if terminal is None:
            raise ValueError(f"unknown terminal: {terminal_id}")
        return terminal

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        """返回终端当前缓冲输出（超过上限时截断并置 truncated）。"""
        from acp.schema import TerminalOutputResponse

        terminal = self._get_terminal(terminal_id)
        output = terminal.output.decode("utf-8", errors="replace")
        return TerminalOutputResponse(
            output=output,
            truncated=terminal.truncated,
            exit_status=terminal.exit_status(),
        )

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        """等待终端进程退出并返回退出状态。"""
        from acp.schema import WaitForTerminalExitResponse

        terminal = self._get_terminal(terminal_id)
        event = terminal.exit_event
        if event is not None and not event.is_set():
            try:
                await asyncio.wait_for(event.wait(), timeout=TERMINAL_WAIT_TIMEOUT)
            except asyncio.TimeoutError:
                raise RuntimeError(
                    f"timed out waiting for terminal exit: {terminal_id}"
                )
        return WaitForTerminalExitResponse(
            exit_code=terminal.exit_code, signal=terminal.signal
        )

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        """终止终端进程（SIGTERM，超时后 SIGKILL）。"""
        from acp.schema import KillTerminalResponse

        terminal = self._get_terminal(terminal_id)
        await _terminate_process(terminal.process)
        return KillTerminalResponse()

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        """释放终端：终止进程、取消读取任务并从会话表移除。"""
        from acp.schema import ReleaseTerminalResponse

        terminal = self.session.terminals.pop(terminal_id, None)
        if terminal is None:
            return ReleaseTerminalResponse()
        terminal.released = True
        await _terminate_process(terminal.process)
        task = terminal.reader_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        return ReleaseTerminalResponse()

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
        """网关侧直接读文件（路径已由 _resolve_session_path 校验）。"""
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
        """网关侧直接写文件（路径已由 _resolve_session_path 校验）。"""
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            logger.warning("[acp_bridge] 网关侧写文件失败 %s: %s", path, e)


# ---------------------------------------------------------------------------
# 辅助函数：终端进程清理 / MCP 请求分发
# ---------------------------------------------------------------------------
async def _terminate_process(process: Any) -> None:
    """终止子进程：先 terminate，超时后 kill；已退出则跳过。"""
    if process is None:
        return
    if getattr(process, "returncode", None) is not None:
        return
    try:
        process.terminate()
        await asyncio.wait_for(process.wait(), timeout=TERMINAL_KILL_TIMEOUT)
    except Exception:
        try:
            process.kill()
            await asyncio.wait_for(process.wait(), timeout=TERMINAL_KILL_TIMEOUT)
        except Exception:
            pass


def _dispatch_mcp_request(
    client: Any, method: str, params: Dict[str, Any]
) -> Any:
    """把 ACP ``mcp/message`` 的 inner MCP 请求分发到网关侧 McpClient。

    支持的方法：``tools/list``、``tools/call``、``resources/list``、
    ``resources/read``、``ping``。未知方法抛 ValueError（由调用方转成
    ``McpErrorResponse``）。
    """
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": client.get_tool_list()}
    if method == "tools/call":
        name = params.get("name")
        if not name:
            raise ValueError("tools/call requires params.name")
        arguments = params.get("arguments") or {}
        return client.execute(str(name), arguments)
    if method == "resources/list":
        return {"resources": client.get_resource_list()}
    if method == "resources/read":
        uri = params.get("uri")
        if not uri:
            raise ValueError("resources/read requires params.uri")
        return client.get_resource(str(uri))
    raise ValueError(f"unsupported MCP method: {method}")


def _build_mcp_server_specs(
    mcp_servers: Optional[List[Any]],
) -> tuple[List[Any], Dict[str, Any]]:
    """把网关侧 MCP 配置（dict 列表）转为 ACP ``mcpServers`` 声明与客户端。

    每项 dict 形如 ``{"name": str, "type": "stdio"|"sse"|"streamable",
    "command": str, "args": [...], "env": {...}, "base_url": str,
    "headers": {...}, "auth_token": str}``（与 ``jarvis_mcp`` 客户端配置一致）。
    返回 ``(acp_servers, clients)``：``acp_servers`` 传给 ``session/new`` 的
    ``mcp_servers``，``clients`` 用于响应 agent 的 ``mcp/message`` 请求。
    """
    from acp.schema import EnvVariable
    from acp.schema import HttpHeader
    from acp.schema import HttpMcpServer
    from acp.schema import McpServerStdio
    from acp.schema import SseMcpServer

    acp_servers: List[Any] = []
    clients: Dict[str, Any] = {}
    for item in mcp_servers or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        mcp_type = str(item.get("type") or "stdio").strip().lower()
        if mcp_type == "stdio":
            command = str(item.get("command") or "").strip()
            if not command:
                continue
            env = [
                EnvVariable(name=str(k), value=str(v))
                for k, v in (item.get("env") or {}).items()
            ]
            args = [str(a) for a in (item.get("args") or [])]
            acp_servers.append(
                McpServerStdio(name=name, command=command, args=args, env=env)
            )
        elif mcp_type in ("sse", "streamable", "http"):
            base_url = str(item.get("base_url") or item.get("url") or "").strip()
            if not base_url:
                continue
            headers = [
                HttpHeader(name=str(k), value=str(v))
                for k, v in (item.get("headers") or {}).items()
            ]
            if mcp_type == "sse":
                acp_servers.append(
                    SseMcpServer(name=name, url=base_url, headers=headers)
                )
            else:
                acp_servers.append(
                    HttpMcpServer(name=name, url=base_url, headers=headers)
                )
        else:
            continue
        try:
            clients[name] = _create_mcp_client(item)
        except Exception as e:
            logger.warning(
                "[acp_bridge] 创建 MCP 客户端失败 name=%s: %s", name, e
            )
    return acp_servers, clients


def _close_mcp_client(client: Any) -> None:
    """回收网关侧 MCP 客户端（stdio 客户端持有子进程，需显式终止）。"""
    process = getattr(client, "process", None)
    if process is not None:
        try:
            if getattr(process, "poll", None) is None or process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=TERMINAL_KILL_TIMEOUT)
                except Exception:
                    process.kill()
        except Exception as e:
            logger.debug("[acp_bridge] 终止 MCP 子进程失败: %s", e)
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception as e:
            logger.debug("[acp_bridge] 关闭 MCP 客户端失败: %s", e)


def _create_mcp_client(config: Dict[str, Any]) -> Any:
    """按 ``type`` 创建网关侧 MCP 客户端（复用 jarvis_mcp 实现）。"""
    mcp_type = str(config.get("type") or "stdio").strip().lower()
    if mcp_type == "stdio":
        from jarvis.jarvis_mcp.stdio_mcp_client import StdioMcpClient

        return StdioMcpClient(dict(config))
    if mcp_type == "sse":
        from jarvis.jarvis_mcp.sse_mcp_client import SSEMcpClient

        return SSEMcpClient(dict(config))
    if mcp_type in ("streamable", "http"):
        from jarvis.jarvis_mcp.streamable_mcp_client import StreamableMcpClient

        return StreamableMcpClient(dict(config))
    raise ValueError(f"unsupported MCP type: {mcp_type}")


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
        mcp_servers: Optional[List[Any]] = None,
    ) -> AcpSession:
        """启动 ACP agent 子进程并建立会话。

        Args:
            mcp_servers: 网关侧 MCP server 配置列表（dict，与 jarvis_mcp 配置
                一致）；会同时传给 agent 的 ``session/new`` 并在网关侧创建
                对应 MCP 客户端以响应 ``mcp/message``。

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
        )

        bridge = AcpClientBridge(session)
        try:
            from acp import spawn_agent_process

            env = os.environ.copy()
            for key, value in (spec.get("env") or {}).items():
                env.setdefault(str(key), str(value))
            args = [str(a) for a in (spec.get("args") or [])]

            # 使用 spawn_agent_process 启动子进程并拿到 ClientSideConnection；
            # use_unstable_protocol=True 才能使用 elicitation / auth 状态 /
            # session fork|archive|status|options|title / providers 等 unstable 方法
            ctx = spawn_agent_process(
                bridge,
                entry_point,
                *args,
                env=env,
                cwd=working_dir,
                use_unstable_protocol=True,
            )
            conn, process = await ctx.__aenter__()
            session.connection = conn
            session.process = process
            session._ctx = ctx

            # 握手：initialize（声明网关支持的全部 client 能力）
            from acp.schema import AuthCapabilities
            from acp.schema import ClientCapabilities
            from acp.schema import ElicitationCapabilities
            from acp.schema import ElicitationFormCapabilities
            from acp.schema import ElicitationUrlCapabilities
            from acp.schema import FileSystemCapabilities
            from acp.schema import Implementation

            init_resp = await conn.initialize(
                protocol_version=1,
                client_capabilities=ClientCapabilities(
                    fs=FileSystemCapabilities(
                        read_text_file=True, write_text_file=True
                    ),
                    terminal=True,
                    elicitation=ElicitationCapabilities(
                        form=ElicitationFormCapabilities(),
                        url=ElicitationUrlCapabilities(),
                    ),
                    auth=AuthCapabilities(terminal=False),
                ),
                client_info=Implementation(name="jarvis-web-gateway", version="1.0"),
            )
            session.agent_capabilities = _model_to_dict(
                getattr(init_resp, "agent_capabilities", None)
            )
            session.auth_methods = _models_to_dicts(
                getattr(init_resp, "auth_methods", None)
            )

            # 建会话：session/new（可携带网关侧 MCP servers）
            acp_mcp_servers, mcp_clients = _build_mcp_server_specs(mcp_servers)
            session.mcp_clients = mcp_clients
            resp = await conn.new_session(
                cwd=working_dir, mcp_servers=acp_mcp_servers or None
            )
            session.acp_session_id = resp.session_id
            session.modes = _model_to_dict(getattr(resp, "modes", None))
            session.config_options = _models_to_dicts(
                getattr(resp, "config_options", None)
            )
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

    def resolve_elicitation(
        self, session: AcpSession, request_id: str, payload: Dict[str, Any]
    ) -> bool:
        """回填前端 elicitation 响应（由 WS 端点调用）。"""
        future = session.pending_elicitations.get(request_id)
        if future is None or future.done():
            return False
        future.set_result(dict(payload or {}))
        return True

    # --- 会话级能力（供网关路由调用） ----------------------------------
    def _require_connection(self, session: AcpSession) -> Any:
        if session.closed or session.connection is None:
            raise RuntimeError("ACP 会话已关闭")
        return session.connection

    async def set_session_mode(
        self, session: AcpSession, mode_id: str
    ) -> Dict[str, Any]:
        """切换会话模式（session/set_mode）。"""
        conn = self._require_connection(session)
        await conn.set_session_mode(
            session_id=session.acp_session_id or "", mode_id=mode_id
        )
        if session.modes is not None:
            session.modes["currentModeId"] = mode_id
        return {"mode_id": mode_id}

    async def set_config_option(
        self, session: AcpSession, config_id: str, value: Any
    ) -> Dict[str, Any]:
        """设置会话配置项（session/set_config_option）。"""
        conn = self._require_connection(session)
        resp = await conn.set_config_option(
            config_id=config_id,
            session_id=session.acp_session_id or "",
            value=value,
        )
        options = _models_to_dicts(getattr(resp, "config_options", None))
        if options is not None:
            session.config_options = options
        return {"config_options": options}

    async def set_session_title(
        self, session: AcpSession, title: str
    ) -> Dict[str, Any]:
        """设置会话标题（session/set_title，unstable）。"""
        conn = self._require_connection(session)
        resp = await conn.set_session_title(
            session_id=session.acp_session_id or "", title=title
        )
        session.title = getattr(resp, "title", title)
        return {"title": session.title}

    async def session_status(self, session: AcpSession) -> Dict[str, Any]:
        """查询会话状态（session/status，unstable）。"""
        conn = self._require_connection(session)
        resp = await conn.session_status(session_id=session.acp_session_id or "")
        return {"status": getattr(resp, "status", None)}

    async def session_options(self, session: AcpSession) -> Dict[str, Any]:
        """查询会话可用模式与配置项（session/options，unstable）。"""
        conn = self._require_connection(session)
        resp = await conn.session_options(
            cwd=session.working_dir, session_id=session.acp_session_id
        )
        modes = _model_to_dict(getattr(resp, "modes", None))
        options = _models_to_dicts(getattr(resp, "config_options", None))
        if modes is not None:
            session.modes = modes
        if options is not None:
            session.config_options = options
        return {"modes": modes, "config_options": options}

    async def fork_session(
        self,
        session: AcpSession,
        cwd: Optional[str] = None,
        cursor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """fork 当前会话（session/fork，unstable），返回新会话信息。"""
        conn = self._require_connection(session)
        resp = await conn.fork_session(
            session_id=session.acp_session_id or "",
            cwd=cwd or session.working_dir,
            cursor_id=cursor_id,
        )
        return {
            "acp_session_id": getattr(resp, "session_id", None),
            "modes": _model_to_dict(getattr(resp, "modes", None)),
            "config_options": _models_to_dicts(
                getattr(resp, "config_options", None)
            ),
        }

    async def load_session(
        self,
        session: AcpSession,
        acp_session_id: str,
        cwd: Optional[str] = None,
    ) -> Dict[str, Any]:
        """加载指定 ACP 会话（session/load），替换会话绑定的 acp_session_id。"""
        conn = self._require_connection(session)
        resp = await conn.load_session(
            cwd=cwd or session.working_dir, session_id=acp_session_id
        )
        session.acp_session_id = acp_session_id
        session.modes = _model_to_dict(getattr(resp, "modes", None))
        session.config_options = _models_to_dicts(
            getattr(resp, "config_options", None)
        )
        return {
            "acp_session_id": acp_session_id,
            "modes": session.modes,
            "config_options": session.config_options,
        }

    async def resume_session(
        self,
        session: AcpSession,
        acp_session_id: str,
        cwd: Optional[str] = None,
    ) -> Dict[str, Any]:
        """恢复指定 ACP 会话（session/resume）。"""
        conn = self._require_connection(session)
        resp = await conn.resume_session(
            session_id=acp_session_id, cwd=cwd or session.working_dir
        )
        session.acp_session_id = acp_session_id
        session.modes = _model_to_dict(getattr(resp, "modes", None))
        session.config_options = _models_to_dicts(
            getattr(resp, "config_options", None)
        )
        return {
            "acp_session_id": acp_session_id,
            "modes": session.modes,
            "config_options": session.config_options,
        }

    async def list_agent_sessions(
        self,
        session: AcpSession,
        cwd: Optional[str] = None,
        cursor: Optional[str] = None,
        archived: Optional[str] = None,
    ) -> Dict[str, Any]:
        """列出 agent 侧会话（session/list）。"""
        conn = self._require_connection(session)
        resp = await conn.list_sessions(
            cwd=cwd or session.working_dir, cursor=cursor, archived=archived
        )
        return {
            "sessions": _models_to_dicts(getattr(resp, "sessions", None)) or [],
            "next_cursor": getattr(resp, "next_cursor", None),
        }

    async def delete_agent_session(
        self, session: AcpSession, acp_session_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """删除 agent 侧会话（session/delete）。"""
        conn = self._require_connection(session)
        await conn.delete_session(
            session_id=acp_session_id or session.acp_session_id or ""
        )
        return {"deleted": acp_session_id or session.acp_session_id}

    async def archive_session(
        self, session: AcpSession, unarchive: bool = False
    ) -> Dict[str, Any]:
        """归档/取消归档会话（session/archive|unarchive，unstable）。"""
        conn = self._require_connection(session)
        sid = session.acp_session_id or ""
        if unarchive:
            await conn.unarchive_session(session_id=sid)
        else:
            await conn.archive_session(session_id=sid)
        return {"archived": not unarchive}

    async def close_agent_session(self, session: AcpSession) -> Dict[str, Any]:
        """关闭 agent 侧会话（session/close），不销毁网关侧会话记录。"""
        conn = self._require_connection(session)
        await conn.close_session(session_id=session.acp_session_id or "")
        return {"closed": True}

    async def authenticate(self, session: AcpSession, method_id: str) -> Dict[str, Any]:
        """触发 agent 认证（authenticate）。"""
        conn = self._require_connection(session)
        await conn.authenticate(method_id=method_id)
        return {"method_id": method_id}

    async def auth_status(self, session: AcpSession) -> Dict[str, Any]:
        """查询 agent 认证状态（auth/status，unstable）。"""
        conn = self._require_connection(session)
        resp = await conn.auth_status()
        return {
            "state": getattr(resp, "state", None),
            "accounts": _models_to_dicts(getattr(resp, "accounts", None)) or [],
        }

    async def list_providers(self, session: AcpSession) -> Dict[str, Any]:
        """列出 agent 侧 provider（providers/list，unstable）。"""
        conn = self._require_connection(session)
        resp = await conn.list_providers()
        return {
            "providers": _models_to_dicts(getattr(resp, "providers", None)) or []
        }

    async def set_provider(
        self,
        session: AcpSession,
        provider_id: str,
        api_type: str,
        base_url: str,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """配置 agent 侧 provider（providers/set，unstable）。"""
        conn = self._require_connection(session)
        await conn.set_provider(
            provider_id=provider_id,
            api_type=api_type,
            base_url=base_url,
            headers=headers,
        )
        return {"provider_id": provider_id}

    async def disable_provider(
        self, session: AcpSession, provider_id: str
    ) -> Dict[str, Any]:
        """禁用 agent 侧 provider（providers/disable，unstable）。"""
        conn = self._require_connection(session)
        await conn.disable_provider(provider_id=provider_id)
        return {"provider_id": provider_id}

    async def logout(self, session: AcpSession) -> Dict[str, Any]:
        """登出 agent（logout）。"""
        conn = self._require_connection(session)
        await conn.logout()
        return {"logged_out": True}

    async def close_session(self, session_id: str) -> bool:
        """关闭并清理会话。"""
        async with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        await self._cleanup_session(session)
        return True

    async def _cleanup_session(self, session: AcpSession) -> None:
        """清理会话资源（终端、MCP 客户端、子进程、连接、待决请求）。"""
        if session.closed:
            return
        session.closed = True
        session.status = "closed"
        # 拒绝所有待决权限请求与 elicitation 请求
        for future in list(session.pending_permissions.values()):
            if not future.done():
                future.cancel()
        session.pending_permissions.clear()
        for future in list(session.pending_elicitations.values()):
            if not future.done():
                future.cancel()
        session.pending_elicitations.clear()
        # 清理终端子进程
        for terminal in list(session.terminals.values()):
            terminal.released = True
            await _terminate_process(terminal.process)
            task = terminal.reader_task
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        session.terminals.clear()
        # 清理 MCP 客户端（stdio 客户端持有子进程，显式回收）
        for client in list(session.mcp_clients.values()):
            _close_mcp_client(client)
        session.mcp_clients.clear()
        # 关闭连接与子进程
        ctx = getattr(session, "_ctx", None)
        if ctx is not None:
            try:
                await ctx.__aexit__(None, None, None)
            except Exception as e:
                logger.warning("[acp_bridge] 关闭 ACP 连接失败: %s", e)
        await _terminate_process(session.process)
        session.connection = None
        session.process = None

    async def shutdown(self) -> None:
        """关闭全部会话（应用退出时调用）。"""
        async with self._lock:
            ids = list(self._sessions.keys())
        for sid in ids:
            await self.close_session(sid)
