# -*- coding: utf-8 -*-
"""Web Gateway FastAPI 应用。

独立服务：通过 WebSocket 对接 Gateway 输入/输出/执行事件。
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import asynccontextmanager
import io
import ipaddress
import json
from queue import Empty
from queue import Queue
import logging
import os
import pathlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
import zipfile

import yaml  # type: ignore[import-untyped]
from datetime import datetime
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple, cast
from urllib.parse import parse_qsl
from urllib.parse import unquote
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Request, Response, WebSocket
from starlette.staticfiles import StaticFiles
from fastapi import WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

import httpx

from jarvis.jarvis_gateway.events import GatewayConfirmRequest
from jarvis.jarvis_gateway.events import GatewayConfirmResult
from jarvis.jarvis_gateway.events import GatewayExecutionEvent
from jarvis.jarvis_gateway.events import GatewayInputRequest
from jarvis.jarvis_gateway.events import GatewayInputResult
from jarvis.jarvis_gateway.events import GatewayOutputEvent
from jarvis.jarvis_gateway.gateway import BaseGateway
from jarvis.jarvis_gateway.input_bridge import InputSessionRegistry
from jarvis.jarvis_gateway.manager import set_current_gateway
from jarvis.jarvis_gateway.output_bridge import SessionOutputRouter
from jarvis.jarvis_web_gateway.agent_manager import AgentManager
from jarvis.jarvis_web_gateway.browser_extension_manager import (
    BrowserExtensionManager,
    browser_extension_manager,
)
from jarvis.jarvis_web_gateway.chat_manager import ChatManager
from jarvis.jarvis_web_gateway.daemon_capability_manager import (
    DAEMON_SUBPROTOCOL,
    DaemonCapabilityManager,
    daemon_capability_manager,
)
from jarvis.jarvis_web_gateway.agent_proxy_manager import (
    AgentProxyManager,
    AgentNotFoundError,
    AgentNotRunningError,
    ProxyConnectionError,
)
from jarvis.jarvis_web_gateway.token_manager import (
    generate_gateway_token,
    validate_gateway_token,
    extract_token_from_authorization_header,
)
from jarvis.jarvis_web_gateway.user_manager import UserManager
from jarvis.jarvis_web_gateway.permission_manager import PermissionManager
from jarvis.jarvis_web_gateway.jwt_utils import (
    generate_jwt_token,
    revoke_token,
)
from jarvis.jarvis_web_gateway.node_config import (
    NodeRuntimeConfig,
    build_node_runtime_config,
)
from jarvis.jarvis_web_gateway.node_manager import (
    ChildNodeClient,
    NodeConnectionManager,
)
from jarvis.jarvis_web_gateway.node_protocol import (
    AGENT_CREATE_REQUEST,
    AGENT_HTTP_REQUEST,
    AGENT_LIST_REQUEST,
    AGENT_STOP_REQUEST,
    AGENT_DELETE_REQUEST,
    AGENT_REGENERATE_REQUEST,
    AGENT_FORK_REQUEST,
    NODE_HTTP_PROXY_REQUEST,
    AGENT_WS_OPEN_REQUEST,
    AGENT_WS_SEND_REQUEST,
    AGENT_WS_RECV_REQUEST,
    AGENT_WS_CLOSE_REQUEST,
    DIRECTORY_LIST_REQUEST,
    NODE_FILE_TREE_WATCH_REQUEST,
    NODE_TERMINAL_REQUEST,
    SERVICE_RESTART_REQUEST,
    CONFIG_GET_REQUEST,
    CONFIG_SET_REQUEST,
    CODE_UPDATE_TO_MAIN_REQUEST,
    PLUGIN_MANAGE_REQUEST,
)
from jarvis import __version__ as JARVIS_VERSION
from jarvis.jarvis_web_gateway.node_runtime import AgentRouteInfo, NodeRuntime
from jarvis.jarvis_web_gateway.terminal_input_registry import TerminalInputRegistry
from jarvis.jarvis_web_gateway.terminal_session_manager import TerminalSessionManager
from jarvis.jarvis_web_gateway.timer_manager import TimerManager
from jarvis.jarvis_web_gateway.cron import CronParseError
from jarvis.jarvis_web_gateway.cron import parse_cron
from jarvis.jarvis_service.cli import get_single_instance_lock_path
from jarvis.jarvis_utils.globals import set_interrupt, get_script_pid
import jarvis.jarvis_utils.globals as jglobals
from jarvis.jarvis_utils.utils import _find_all_config_files, _merge_configs
from jarvis.jarvis_utils.config import (
    save_exception,
)
from jarvis.jarvis_web_gateway.file_tree_watcher import (
    get_file_tree_watch_manager,
    init_file_tree_watch_manager,
    shutdown_file_tree_watch_manager,
)

logger = logging.getLogger(__name__)

# 群组存储（内存存储，服务重启后丢失）
# Key: group_id, Value: {"name": str, "members": set()}
groups: Dict[str, Dict[str, Any]] = {}

# LLM 连接测试期间临时交换全局配置的互斥锁，防止并发请求互相污染配置
_llm_test_config_lock = threading.Lock()

# 导入 agent 状态管理器（用于处理 get_status 消息）
try:
    from jarvis.jarvis_agent.jarvis import get_agent_status_manager
except ImportError:
    # 如果 jarvis_agent 不可用，使用 None
    get_agent_status_manager = None  # type: ignore


# 全局 AgentManager，用于状态变更回调
_global_agent_manager: Optional[AgentManager] = None

# Node Secret 服务器（用于提供 node_secret 给子节点）
# Linux: Unix Domain Socket, Windows: TCP Socket
_node_secret_socket_server: Optional[asyncio.Server] = None
_NODE_SECRET_SOCKET_PATH = os.path.expanduser("~/.jarvis/gateway/node_secret.sock")
_NODE_SECRET_TCP_PORT = 18765  # Windows 使用 TCP 端口
_RESTART_COMMAND_TCP_PORT = 18766  # Windows 重启命令 TCP 端口

# 状态更新回调函数
_status_update_callback: Optional[Callable[[str], None]] = None


async def _handle_node_secret_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    """处理 Unix Domain Socket 客户端请求，返回 node_secret。

    协议格式：
    - 客户端发送："GET_NODE_SECRET\n"
    - 服务器返回："{\"node_secret\": \"<secret>\"}\n" 或 "{\"error\": \"<message>\"}\n"
    """
    try:
        # 读取请求
        data = await reader.readline()
        request = data.decode("utf-8").strip()

        if request != "GET_NODE_SECRET":
            response = json.dumps({"error": "Invalid request. Use: GET_NODE_SECRET"})
        else:
            # 从环境变量获取 node_secret
            node_secret = os.environ.get("JARVIS_NODE_SECRET")
            if not node_secret:
                response = json.dumps({"error": "Node secret not configured"})
            else:
                response = json.dumps({"node_secret": node_secret})

        writer.write(response.encode("utf-8") + b"\n")
        await writer.drain()
    except Exception as e:
        logger.error(f"Error handling node secret client: {e}")
        try:
            error_response = json.dumps({"error": str(e)})
            writer.write(error_response.encode("utf-8") + b"\n")
            await writer.drain()
        except Exception as e:
            save_exception(e, module="jarvis_web_gateway.app", function="")
            pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception as e:
            save_exception(e, module="jarvis_web_gateway.app", function="")
            pass


async def _start_node_secret_socket_server(node_config: NodeRuntimeConfig) -> None:
    """启动 Node Secret 服务器（仅在 master 模式下）。

    Linux: Unix Domain Socket
    Windows: TCP Socket (localhost only)

    Args:
        node_config: Node 运行时配置
    """
    global _node_secret_socket_server

    # 仅在 master 模式下启动
    if not node_config.is_master:
        return

    if sys.platform == "win32":
        # Windows: 使用 TCP Socket
        try:
            _node_secret_socket_server = await asyncio.start_server(
                _handle_node_secret_client,
                host="127.0.0.1",
                port=_NODE_SECRET_TCP_PORT,
            )
            logger.info(
                f"Node secret TCP server started at 127.0.0.1:{_NODE_SECRET_TCP_PORT}"
            )
        except Exception as e:
            logger.error(f"Failed to start node secret TCP server: {e}")
            raise
    else:
        # Linux: 使用 Unix Domain Socket
        # 确保目录存在
        socket_dir = os.path.dirname(_NODE_SECRET_SOCKET_PATH)
        os.makedirs(socket_dir, exist_ok=True)

        # 删除旧的 socket 文件（如果存在）
        if os.path.exists(_NODE_SECRET_SOCKET_PATH):
            try:
                os.unlink(_NODE_SECRET_SOCKET_PATH)
                logger.info(f"Removed old socket file: {_NODE_SECRET_SOCKET_PATH}")
            except Exception as e:
                logger.warning(f"Failed to remove old socket file: {e}")

        # 启动 Unix Domain Socket 服务器
        try:
            _node_secret_socket_server = await asyncio.start_unix_server(
                _handle_node_secret_client, path=_NODE_SECRET_SOCKET_PATH
            )

            # 设置严格的文件权限（仅当前用户可读写）
            os.chmod(_NODE_SECRET_SOCKET_PATH, 0o600)

            logger.info(
                f"Node secret socket server started at {_NODE_SECRET_SOCKET_PATH} (mode: 0600)"
            )
        except Exception as e:
            logger.error(f"Failed to start node secret socket server: {e}")
            raise


async def _stop_node_secret_socket_server() -> None:
    """停止 Node Secret 服务器并清理资源。

    Linux: 清理 Unix Domain Socket 文件
    Windows: 无需清理文件
    """
    global _node_secret_socket_server

    if _node_secret_socket_server is not None:
        _node_secret_socket_server.close()
        await _node_secret_socket_server.wait_closed()
        _node_secret_socket_server = None
        logger.info("Node secret server stopped")

    # Linux: 清理 socket 文件
    if sys.platform != "win32":
        if os.path.exists(_NODE_SECRET_SOCKET_PATH):
            try:
                os.unlink(_NODE_SECRET_SOCKET_PATH)
                logger.info(f"Removed socket file: {_NODE_SECRET_SOCKET_PATH}")
            except Exception as e:
                logger.warning(f"Failed to remove socket file: {e}")


# 全局当前执行状态（用于 /status 接口）
_current_execution_status: str = "running"


def get_current_execution_status() -> str:
    """获取当前执行状态。

    Returns:
        str: 当前执行状态（running/waiting_multi/waiting_single）
    """
    global _current_execution_status
    return _current_execution_status


# 全局 SessionOutputRouter，用于推送状态更新
_router: Optional[SessionOutputRouter] = None
# 网关主事件循环引用：供 watchdog/防抖等非事件循环线程安全切回事件循环
# 广播 WebSocket 消息（call_soon_threadsafe）。lifespan 启动时赋值。
_gateway_event_loop: Optional[asyncio.AbstractEventLoop] = None

# 全局 TerminalSessionManager，用于独立终端会话管理
_terminal_session_manager: Optional[TerminalSessionManager] = None
_node_connection_manager: Optional["NodeConnectionManager"] = None
_node_runtime: Optional["NodeRuntime"] = None


def get_browser_extension_manager() -> "BrowserExtensionManager":
    """获取全局浏览器扩展连接管理器（供工具层使用）。"""
    return browser_extension_manager


def get_daemon_capability_manager() -> "DaemonCapabilityManager":
    """获取全局守护进程能力管理器（供工具层使用）。"""
    return daemon_capability_manager


# 浏览器扩展源码目录名（位于仓库根目录，随网关一起分发）
BROWSER_EXTENSION_DIR_NAME = "browser_extension"
# 打包时需排除的目录/文件名（缓存与系统垃圾文件）
BROWSER_EXTENSION_EXCLUDE_NAMES = {"__pycache__", ".DS_Store", ".git"}


def resolve_browser_extension_dir() -> Optional[str]:
    """定位浏览器扩展源码目录（含 manifest.json 的 browser_extension 目录）。

    从本文件所在位置逐级向上查找，兼容源码/可编辑安装与打包安装两种布局。

    Returns:
        扩展目录绝对路径；未找到时返回 None
    """
    current = pathlib.Path(__file__).resolve()
    for candidate_root in (current.parent, *current.parents):
        candidate = candidate_root / BROWSER_EXTENSION_DIR_NAME
        if (candidate / "manifest.json").is_file():
            return str(candidate)
    return None


def read_browser_extension_version(extension_dir: str) -> str:
    """读取浏览器扩展 manifest.json 中的版本号。

    Args:
        extension_dir: 扩展目录绝对路径

    Returns:
        版本号字符串；读取失败时回退为 "unknown"
    """
    try:
        manifest_path = os.path.join(extension_dir, "manifest.json")
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        version = str(manifest.get("version") or "").strip()
        return version or "unknown"
    except Exception:
        return "unknown"


def build_browser_extension_zip(extension_dir: str) -> bytes:
    """把浏览器扩展源码目录打包为 zip 字节流。

    zip 内条目均为相对扩展根目录的相对路径，并排除缓存/系统垃圾文件，
    避免路径穿越与无关文件混入。

    Args:
        extension_dir: 扩展目录绝对路径

    Returns:
        zip 文件字节内容
    """
    root = pathlib.Path(extension_dir).resolve()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(root.rglob("*")):
            if not file_path.is_file():
                continue
            relative = file_path.relative_to(root)
            if any(part in BROWSER_EXTENSION_EXCLUDE_NAMES for part in relative.parts):
                continue
            # 二次校验：确保最终路径仍在扩展根目录内（防路径穿越）
            resolved = file_path.resolve()
            if root != resolved and root not in resolved.parents:
                continue
            zf.write(resolved, arcname=relative.as_posix())
    return buffer.getvalue()


MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024
# 单文件硬上限（/file-upload 的 max_size_bytes 不得突破）：64MB
MAX_FILE_SIZE_BYTES_HARD = 64 * 1024 * 1024
BINARY_FILE_SAMPLE_SIZE = 4096
GLOBAL_SEARCH_MAX_QUERY_LENGTH = 200
GLOBAL_SEARCH_DEFAULT_MAX_RESULTS = 100
GLOBAL_SEARCH_MAX_RESULTS_LIMIT = 500
GLOBAL_SEARCH_COMMAND_TIMEOUT_SECONDS = 30
GLOBAL_SEARCH_MAX_LINE_LENGTH = 2000
GLOBAL_SEARCH_MAX_GLOB_LENGTH = 500
FILE_SEARCH_DEFAULT_MAX_RESULTS = 200
FILE_SEARCH_MAX_RESULTS_LIMIT = 1000


def _is_safe_proxy_url(target_url: str) -> Tuple[bool, str]:
    """校验 http_proxy 代理目标 URL 是否安全（防止 SSRF）。

    禁止代理到内网/环回/链路本地/保留地址，仅允许外部公网地址。
    返回 (是否安全, 错误信息)。
    """
    from urllib.parse import urlparse

    def _check_ip(ip_str: str) -> Tuple[bool, str]:
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"无法解析 IP: {ip_str}"
        if ip.is_loopback:
            return False, f"禁止代理到环回地址: {ip_str}"
        if ip.is_link_local:
            return False, f"禁止代理到链路本地地址: {ip_str}"
        if ip.is_private:
            return False, f"禁止代理到内网地址: {ip_str}"
        if ip.is_reserved or ip.is_multicast:
            return False, f"禁止代理到保留/组播地址: {ip_str}"
        return True, ""

    try:
        parsed = urlparse(target_url)
        host = parsed.hostname
        if not host:
            return False, "URL 缺少主机名"
        # 环回 / 本机
        if host.lower() in ("localhost", "localhost.localdomain"):
            return False, f"禁止代理到本机地址: {host}"
        # 直接是 IP
        try:
            ipaddress.ip_address(host)
        except ValueError:
            # 非 IP，尝试解析 DNS 并逐一校验解析结果
            try:
                infos = socket.getaddrinfo(host, None)
            except socket.gaierror:
                return False, f"无法解析主机: {host}"
            resolved = {str(info[4][0]) for info in infos}
            for addr in resolved:
                ok, msg = _check_ip(addr)
                if not ok:
                    return False, f"目标解析到内网地址 {addr}: {msg}"
            return True, ""
        return _check_ip(host)
    except Exception as e:  # noqa: BLE001
        return False, f"URL 校验失败: {str(e)}"


def _fuzzy_match_score(query: str, target: str) -> Optional[int]:
    """对 target 做模糊匹配：query 的字符需按顺序出现在 target 中。

    返回匹配得分（越小越优），不匹配返回 None。
    评分规则：优先连续匹配、优先起始位置靠前、优先整体更短的目标。
    """
    if not query:
        return None
    query_lower = query.lower()
    target_lower = target.lower()
    score = 0
    target_index = 0
    previous_match_index = -1
    for char in query_lower:
        found = target_lower.find(char, target_index)
        if found == -1:
            return None
        if previous_match_index != -1 and found == previous_match_index + 1:
            score -= 2  # 连续匹配加分
        score += found - target_index  # 跳过的字符越多扣分越多
        previous_match_index = found
        target_index = found + 1
    score += previous_match_index + 1  # 匹配结束位置越靠后越差
    score += len(target_lower) // 4  # 目标越长略差
    return score


def set_status_update_callback(callback: Optional[Callable[[str], None]]) -> None:
    """设置状态更新回调函数。

    Args:
        callback: 回调函数，接收状态字符串 ("running"/"waiting_multi"/"waiting_single")
    """
    global _status_update_callback
    _status_update_callback = callback


def _update_status(status: str) -> None:
    """更新状态。

    Args:
        status: 状态字符串
    """

    global _status_update_callback, _router, _current_execution_status  # 添加 _router 到全局
    _current_execution_status = status  # 更新全局状态

    # 1. 调用回调函数更新本地状态
    if _status_update_callback:
        try:
            _status_update_callback(status)
        except Exception:
            # 静默忽略状态更新失败，不影响主流程
            pass

    # 2. 通过 WebSocket 推送状态变化给前端
    if _router:
        try:
            # 多用户模式：广播到所有活跃session
            session_id = None  # None触发路由器广播到所有session
            # 推送状态变化消息
            message = {"type": "status_update", "payload": {"execution_status": status}}
            _router.publish(message, session_id=session_id)
        except Exception as e:
            save_exception(
                e, module="jarvis_web_gateway.app", function="_update_status"
            )
            pass


def _on_agent_status_change(agent_id: str, status: str, data: Any) -> None:
    """Agent 状态变更回调，发送 WebSocket 通知。

    由 AgentManager 在 Agent 生命周期状态变化时调用（如 stopped/deleted/error），
    通过全局 _router 广播 status_update 消息给所有连接的前端，使前端能实时
    同步 Agent 的执行状态（如将已停止的 Agent 标记为 stopped）。

    Args:
        agent_id: Agent ID
        status: 新状态 ("running", "stopped", "deleted", "error")
        data: 额外数据（Agent 信息字典）
    """
    if not _router:
        return
    try:
        # 将 Agent 生命周期状态映射为前端可识别的 execution_status：
        # running → running；stopped/error → stopped（前端据此标记 Agent 已退出）；
        # deleted 表示 Agent 已被删除，前端无需更新 execution_status，
        # 但仍广播事件（含原始 status）供前端刷新 Agent 列表。
        execution_status: Optional[str] = None
        if status == "running":
            execution_status = "running"
        elif status in ("stopped", "error"):
            execution_status = "stopped"

        payload: Dict[str, Any] = {"agent_id": agent_id, "status": status}
        if execution_status:
            payload["execution_status"] = execution_status
        # session_id=None 触发路由器广播到所有 session
        _router.publish({"type": "status_update", "payload": payload}, session_id=None)
    except Exception as e:
        save_exception(
            e, module="jarvis_web_gateway.app", function="_on_agent_status_change"
        )


# 流水线事件桥接线程的停止标志（lifespan 关闭时置位）
_pipeline_pump_stop = threading.Event()


def _pipeline_event_pump() -> None:
    """后台线程：把 pipeline_runner 的进度事件广播给所有前端连接。

    pipeline_runner 在独立线程/子进程运行，通过全局事件总线（纯内存队列）
    写入进度事件；本线程周期性 drain 并逐条经全局 _router 广播为
    {"type": "pipeline_event", "payload": <event>}。无前端连接时 publish
    直接返回，事件被丢弃（进度可容忍丢帧，终态以 pipeline_done 为准）。
    """
    from jarvis.jarvis_tools.pipeline_events import get_event_bus

    bus = get_event_bus()
    while not _pipeline_pump_stop.is_set():
        try:
            if _router and bus.has_events():
                for event in bus.drain():
                    _router.publish(
                        {"type": "pipeline_event", "payload": event},
                        session_id=None,
                    )
        except Exception as e:  # pylint: disable=broad-except
            save_exception(
                e, module="jarvis_web_gateway.app", function="_pipeline_event_pump"
            )
        # 用 wait 代替 sleep，便于关闭时立即唤醒退出
        _pipeline_pump_stop.wait(0.2)


class WebGateway(BaseGateway):
    """Web Gateway 实现：桥接输出、输入与执行事件到 WebSocket。"""

    def __init__(
        self,
        router: SessionOutputRouter,
        input_registry: InputSessionRegistry,
        auth_store: Dict[str, Optional[Dict[str, Any]]],
        terminal_input_registry: TerminalInputRegistry,
    ) -> None:
        self._router = router
        self._input_registry = input_registry
        self._auth_store = auth_store
        self._terminal_input_registry = terminal_input_registry

        # 消息缓存：持续缓存所有消息（输出+输入，上限1亿条），用于重连后恢复完整对话
        self._message_cache: deque = deque(maxlen=100_000_000)

        # 消息序号：按 agent_id 维护独立序号序列
        self._agent_message_sequences: Dict[str, int] = {}  # agent_id -> next_seq
        self._global_message_sequence: int = 0  # 全局消息（无agent_id）的序号

        # 输入缓存：区分已发送/未发送
        self._pending_inputs: List[Dict[str, Any]] = []  # 未发送的输入请求
        self._sent_inputs: Dict[
            str, Dict[str, Any]
        ] = {}  # 已发送但未收到回复：{session_id: message}

        # 前端 JS 执行等待队列：call_id -> Queue
        self._js_eval_waiters: Dict[str, Queue] = {}
        self._js_eval_lock = threading.Lock()
        # client_id -> (WS connection_id, session_id)，用于 eval_js 按前端连接精确投递
        self._client_connection_map: Dict[str, tuple[str, str]] = {}

    def emit_output(self, event: GatewayOutputEvent) -> None:
        # 多用户模式：广播到所有活跃session，检查任意session是否已授权
        session_id = None  # None触发路由器广播到所有session
        authorized = any(
            self._check_auth(auth)[0] for auth in self._auth_store.values() if auth
        )

        context = dict(event.context) if event.context else {}

        # Agent 进程自动补充 agent_id
        if os.environ.get("IS_AGENT_PROCESS") == "1":
            if not context.get("agent_id"):
                from jarvis.jarvis_utils import globals as jglobals

                if jglobals.agent_id:
                    context["agent_id"] = jglobals.agent_id

        payload = {
            "text": event.text,
            "output_type": event.output_type,
            "timestamp": event.timestamp,
            "lang": event.lang,
            "traceback": event.traceback,
            "section": event.section,
            "context": context,
        }
        # 插件消息渲染器（message_renderers 扩展点，Issue #381）产出的 HTML：
        # 仅在命中插件渲染器时下发，前端优先采用；否则前端走内置渲染。
        if getattr(event, "html", None):
            payload["html"] = event.html
        if context.get("agent_id"):
            payload["agent_id"] = context["agent_id"]

        # 为消息分配序号（按 agent_id 或 global）
        agent_id = context.get("agent_id")
        if agent_id:
            seq = self._agent_message_sequences.get(agent_id, 0)
            self._agent_message_sequences[agent_id] = seq + 1
        else:
            seq = self._global_message_sequence
            self._global_message_sequence += 1

        message = {"type": "output", "payload": payload, "seq": seq}

        # 持续缓存所有消息（无论是否已授权）
        self._message_cache.append(message)

        # 如果已授权，实时发送
        if authorized:
            self._router.publish(message, session_id=session_id)

    def request_input(self, request: GatewayInputRequest) -> GatewayInputResult:
        # 多用户模式：使用第一个已授权session_id等待输入
        metadata = dict(request.metadata) if request.metadata else {}

        # 等待WebSocket连接建立（检查auth_store中是否有任意session已授权）
        import time

        wait_interval = 0.5  # 秒
        waited = 0.0
        session_id: Optional[str] = None

        while True:
            # 动态获取第一个已授权session_id
            session_id = next(
                (
                    sid
                    for sid, auth in self._auth_store.items()
                    if auth and self._check_auth(auth)[0]
                ),
                None,
            )
            auth_payload = metadata.get("auth") or (
                next(
                    (
                        a
                        for a in self._auth_store.values()
                        if a and self._check_auth(a)[0]
                    ),
                    None,
                )
            )
            authorized, reason = self._check_auth(auth_payload)
            if authorized and session_id:
                break

            time.sleep(wait_interval)
            waited += wait_interval

        metadata["session_id"] = session_id

        payload = {
            "tip": request.tip,
            "mode": request.mode or "multi",  # 默认多行模式
            "preset": request.preset,
            "preset_cursor": request.preset_cursor,
            "metadata": metadata,
        }
        message = {"type": "input_request", "payload": payload}
        self._router.publish(message, session_id=session_id)
        # 保存输入请求，用于重连后恢复
        self._input_registry.save_input_request(session_id, message)
        # 追踪已发送的输入请求
        self._sent_inputs[session_id] = message

        # 更新状态为等待输入
        if request.mode == "single":
            _update_status("waiting_single")
        else:
            _update_status("waiting_multi")

        session = self._input_registry.get_or_create(session_id)

        # 设置输入注入回调，允许 /message 接口直接注入消息到输入流
        jglobals.input_inject_callback = session.submit_input

        try:
            # 单行输入不使用全局缓冲区，只有多行输入才使用
            text = session.wait_for_input(
                timeout=request.timeout, use_global_buffer=(request.mode != "single")
            )
        finally:
            # 清除回调，避免后续误用
            jglobals.input_inject_callback = None

        # 输入完成，恢复为运行状态
        _update_status("running")

        # 清除已完成的输入请求
        self._sent_inputs.pop(session_id, None)

        return GatewayInputResult(text=text, metadata=metadata)

    def request_confirm(self, request: GatewayConfirmRequest) -> GatewayConfirmResult:
        # 多用户模式：使用第一个已授权session_id
        metadata = dict(request.metadata) if request.metadata else {}
        session_id: Optional[str] = None
        # 等待至少一个已授权session
        import time

        wait_interval = 0.5
        while True:
            session_id = next(
                (
                    sid
                    for sid, auth in self._auth_store.items()
                    if auth and self._check_auth(auth)[0]
                ),
                None,
            )
            auth_payload = metadata.get("auth") or (
                next(
                    (
                        a
                        for a in self._auth_store.values()
                        if a and self._check_auth(a)[0]
                    ),
                    None,
                )
            )
            authorized, reason = self._check_auth(auth_payload)
            if authorized and session_id:
                break
            time.sleep(wait_interval)

        metadata["session_id"] = session_id
        payload = {
            "message": request.message,
            "default": request.default,
            "metadata": metadata,
        }
        message = {"type": "confirm", "payload": payload}
        self._router.publish(message, session_id=session_id)
        # 保存确认请求，用于重连后恢复
        self._input_registry.save_confirm_request(session_id, message)
        # 追踪已发送的确认请求（使用特殊key区分input和confirm）
        confirm_key = f"{session_id}_confirm"
        self._sent_inputs[confirm_key] = message

        # 更新状态为等待确认
        _update_status("waiting_confirm")

        session = self._input_registry.get_or_create_confirm_session(session_id)
        # 调用方可经 metadata.timeout 声明等待秒数（如审批策略 ask 超时按 deny）。
        # 未声明时保持既有语义：无限等待。
        confirm_timeout: Optional[float] = None
        raw_timeout = metadata.get("timeout")
        if raw_timeout is not None:
            try:
                confirm_timeout = float(raw_timeout)
            except (TypeError, ValueError):
                confirm_timeout = None
            if confirm_timeout is not None and confirm_timeout <= 0:
                confirm_timeout = None
        confirmed = session.wait_for_confirm(timeout=confirm_timeout)

        # 确认完成，恢复为运行状态
        _update_status("running")

        # 清除已完成的确认请求
        self._sent_inputs.pop(confirm_key, None)

        return GatewayConfirmResult(confirmed=confirmed, metadata=metadata)

    def request_frontend_js(
        self, code: str, timeout: float = 30.0, target: Optional[str] = None
    ) -> Dict[str, Any]:
        """向前端下发 JS 并等待执行结果。

        Args:
            code: 要执行的 JavaScript 代码
            timeout: 等待超时（秒）
            target: 目标前端；None/"current" 取第一个已授权会话，"all" 广播，
                已注册的 client_id 精确投递到该前端连接，其它值视为具体 session_id

        Returns:
            dict: 前端回传的结果（含 success/result 或 success/error）
        """
        connection_id: Optional[str] = None
        if target in (None, "", "current"):
            session_id: Optional[str] = next(
                (
                    sid
                    for sid, auth in self._auth_store.items()
                    if auth and self._check_auth(auth)[0]
                ),
                None,
            )
            if session_id is None:
                return {"success": False, "error": "没有可用的前端连接"}
        elif target == "all":
            session_id = None  # 广播
        else:
            # 优先按 client_id 精确投递到某一个前端连接
            mapped = self._client_connection_map.get(str(target))
            if mapped is not None:
                connection_id, session_id = mapped
                if not self._router.has_connection(
                    connection_id, session_id=session_id
                ):
                    return {
                        "success": False,
                        "error": f"前端连接已断开: {target}",
                    }
            else:
                session_id = target

        call_id = uuid.uuid4().hex
        waiter: Queue = Queue()
        with self._js_eval_lock:
            self._js_eval_waiters[call_id] = waiter

        message = {
            "type": "eval_js_request",
            "payload": {"call_id": call_id, "code": code, "timeout": timeout},
        }
        self._router.publish(
            message, session_id=session_id, connection_id=connection_id
        )

        try:
            return cast(Dict[str, Any], waiter.get(timeout=timeout))
        except Empty:
            return {"success": False, "error": f"前端执行超时（{timeout}s）"}
        finally:
            with self._js_eval_lock:
                self._js_eval_waiters.pop(call_id, None)

    def submit_js_eval_result(self, payload: Dict[str, Any]) -> None:
        """接收前端回传的 JS 执行结果，唤醒对应等待者。"""
        call_id = payload.get("call_id")
        if not call_id:
            return
        with self._js_eval_lock:
            waiter = self._js_eval_waiters.get(call_id)
        if waiter is not None:
            waiter.put(payload)

    def publish_editor_command(
        self, agent_id: str, command: str, payload: Optional[Dict[str, Any]] = None
    ) -> None:
        """向所有前端广播编辑器指令（如打开文件/跳转行/展示 diff）。

        command 决定消息类型：如 command='open_file' → type='editor_open_file'。
        payload 会被并入消息 payload（agent_id 自动带上），前端据此定位 Agent 的
        working_dir 与 node_id。session_id=None 触发路由器广播到所有活跃 session。
        """
        message = {
            "type": f"editor_{command}",
            "payload": {"agent_id": agent_id, **(payload or {})},
        }
        self._router.publish(message, session_id=None)

    def publish_execution_event(
        self,
        event: GatewayExecutionEvent,
        session_id: Optional[str] = None,
    ) -> None:
        # 多用户模式：广播到所有活跃session
        session_id = None  # None触发路由器广播到所有session
        payload = dict(event.payload) if event.payload else {}
        auth_payload = payload.get("auth") or (
            next(
                (a for a in self._auth_store.values() if a and self._check_auth(a)[0]),
                None,
            )
        )
        authorized, _ = self._check_auth(auth_payload)
        if not authorized:
            return

        # 🔧 适配前端期望的消息结构
        # 前端期望: { event_type: 'stdout'|'stderr', data: '...', encoded: true/false }
        # 后端原始: { stream: 'stdout', chunk: '...', encoded: true }
        stream = payload.get("stream", "stdout")  # "stdout" 或 "stderr" 或 "tty"
        chunk = payload.get("chunk", "")  # 实际输出内容（可能是 base64 编码的字符串）
        encoded = payload.get("encoded", False)  # 是否经过 base64 编码
        # 🔧 将 'tty' 映射为 'stdout'，以便前端能正确处理
        if stream == "tty":
            stream = "stdout"

        message_payload = {
            "event_type": stream,  # 使用 stream 作为 event_type
            "data": chunk,  # 使用 chunk 作为 data（可能是 base64）
            "encoded": encoded,  # 传递编码标记
            "tool": payload.get("tool"),
            "sequence": payload.get("sequence"),
            "execution_id": payload.get("execution_id"),
        }
        if event.timestamp:
            message_payload["timestamp"] = event.timestamp
        if "message_type" in payload:
            message_payload["message_type"] = payload["message_type"]

        message = {"type": "execution", "payload": message_payload}
        self._router.publish(message, session_id=session_id)

    def get_execution_input_callback(
        self,
        execution_id: str,
    ) -> Optional[Callable[[float], Optional[str]]]:
        return self._terminal_input_registry.get_input_callback(execution_id)

    def get_execution_resize_callback(
        self,
        execution_id: str,
    ) -> Optional[Callable[[], Optional[Tuple[int, int]]]]:
        return self._terminal_input_registry.get_resize_callback(execution_id)


class WebSocketConnectionManager:
    """WebSocket 连接管理。"""

    def __init__(
        self,
        router: SessionOutputRouter,
        input_registry: InputSessionRegistry,
        terminal_input_registry: TerminalInputRegistry,
        gateway: WebGateway,
        auth_store: Dict[str, Optional[Dict[str, Any]]],
        user_manager: Optional[Any] = None,
        permission_manager: Optional[Any] = None,
        data_dir: Optional[str] = None,
    ) -> None:
        self._router = router
        self._input_registry = input_registry
        self._terminal_input_registry = terminal_input_registry
        self._gateway = gateway
        self._auth_store = auth_store
        self._user_manager = user_manager
        self._permission_manager = permission_manager

        self._active_connections: Dict[str, Dict[str, tuple[str, WebSocket]]] = {}
        self._connection_state_lock = asyncio.Lock()

        # 聊天室管理
        self._chat_manager = ChatManager(data_dir, user_manager=self._user_manager)

    async def handle(self, websocket: WebSocket) -> None:
        await websocket.accept(subprotocol="jarvis-ws")
        connection_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()

        # 先进行认证检查，只有认证通过才允许替换旧连接
        auth_payload = _extract_auth_from_headers(websocket)
        authorized, reason = self._gateway._check_auth(auth_payload)
        if not authorized:
            await _send_error(websocket, "AUTH_FAILED", reason or "auth failed")
            await websocket.close()
            return

        # 从认证信息提取user_id，生成per-user session_id，实现用户级auth隔离
        user_id = "unknown"
        if auth_payload and isinstance(auth_payload, dict):
            user_info = auth_payload.get("user_info")
            if user_info and isinstance(user_info, dict):
                user_id = user_info.get("user_id", "unknown")
        session_id = f"session_{user_id}"

        async with self._connection_state_lock:
            existing_connections = self._active_connections.get(session_id)
            if existing_connections:
                print(
                    f"[WS CONNECTION] New connection added (existing={len(existing_connections)})"
                )

        self._auth_store[session_id] = auth_payload
        print(
            "[WS AUTH] authenticated "
            f"session_id={session_id} connection_id={connection_id} "
            f"has_token={bool((auth_payload or {}).get('token'))} "
            f"auth_store_keys={list(self._auth_store.keys())}"
        )
        self._router.register(
            connection_id,
            _build_sender(websocket, loop),
            session_id=session_id,
        )
        async with self._connection_state_lock:
            connections = self._active_connections.setdefault(session_id, {})
            connections[connection_id] = (connection_id, websocket)
        self._input_registry.register_provider(session_id)
        await websocket.send_json(
            {"type": "ready", "payload": {"session_id": session_id}}
        )
        # 消息历史通过前端发送 sync_request 按需增量同步，不在连接建立时主动推送
        # 恢复待处理的输入请求
        pending_request = self._input_registry.get_input_request(session_id)
        if pending_request:
            session = self._input_registry.get_or_create(session_id)
            session.reconnect()
            await websocket.send_json(pending_request)
        # 恢复待处理的确认请求
        pending_confirm = self._input_registry.get_confirm_request(session_id)
        if pending_confirm:
            confirm_session = self._input_registry.get_or_create_confirm_session(
                session_id
            )
            confirm_session.reconnect()
            await websocket.send_json(pending_confirm)
        try:
            while True:
                message = await websocket.receive_json()
                # 单条消息处理异常不能打断整个 WS 连接（否则前端表现为"点了没反应"，
                # 且后续消息全部丢失）。这里兜住异常并记录，保持连接可用。
                try:
                    await self._handle_message(
                        session_id, message, websocket, connection_id
                    )
                except Exception as exc:
                    save_exception(
                        exc,
                        module="jarvis_web_gateway.app",
                        function="handle",
                    )
                    logger.error(
                        "[WS MESSAGE] handle failed session_id=%s type=%s: %s",
                        session_id,
                        (message or {}).get("type")
                        if isinstance(message, dict)
                        else "?",
                        exc,
                    )
                    try:
                        await websocket.send_json(
                            {
                                "type": "error",
                                "payload": {
                                    "code": "MESSAGE_HANDLE_FAILED",
                                    "message": str(exc),
                                },
                            }
                        )
                    except Exception:
                        pass
        except WebSocketDisconnect:
            print(
                "[WS DISCONNECT] "
                f"session_id={session_id} connection_id={connection_id} "
                f"active_auth={session_id in self._auth_store}"
            )
        finally:
            print(
                "[WS CLEANUP] begin "
                f"session_id={session_id} connection_id={connection_id} "
                f"active_auth_before={session_id in self._auth_store}"
            )
            self._router.unregister(connection_id, session_id=session_id)
            self._input_registry.unregister_provider(session_id)
            self._input_registry.disconnect_confirm_session(session_id)
            # 注销聊天客户端
            for cid, client in list(self._chat_manager._chat_clients.items()):
                if client.get("connection_id") == connection_id:
                    await self._chat_manager.unregister_client(cid)
            # 清理 client_id -> connection_id 映射
            for cid, (ws_conn_id, _sid) in list(
                self._gateway._client_connection_map.items()
            ):
                if ws_conn_id == connection_id:
                    self._gateway._client_connection_map.pop(cid, None)
            async with self._connection_state_lock:
                conns = self._active_connections.get(session_id)
                if conns:
                    conns.pop(connection_id, None)
                    if not conns:
                        self._active_connections.pop(session_id, None)
                        self._auth_store.pop(session_id, None)
            print(
                "[WS CLEANUP] end "
                f"session_id={session_id} connection_id={connection_id} "
                f"active_auth_after={session_id in self._auth_store}"
            )

    async def _handle_sync_request(
        self, session_id: str, agent_seqs: Dict[str, int], websocket: WebSocket
    ) -> None:
        """处理同步请求，一次性返回消息缓存中该 agent 的所有历史消息"""
        print(
            f"[SYNC_REQUEST] received session_id={session_id} "
            f"agent_seqs={agent_seqs} "
            f"cache_size={len(self._gateway._message_cache)}"
        )

        # 获取前端请求的 agent_id 列表
        requested_agent_ids = set(agent_seqs.keys())
        # 排除 __global__，单独处理
        requested_agent_ids.discard("__global__")
        has_global = "__global__" in agent_seqs

        # 收集所有匹配的历史消息（增量：只返回 seq > lastSeq 的消息）
        matched_messages = []
        for cached_message in self._gateway._message_cache:
            if not isinstance(cached_message, dict):
                continue

            # 获取消息的 agent_id
            msg_type = cached_message.get("type")
            if msg_type == "output":
                msg_payload = cached_message.get("payload", {})
                msg_agent_id = (
                    msg_payload.get("agent_id")
                    if isinstance(msg_payload, dict)
                    else None
                )
            elif msg_type == "input_result":
                msg_payload = cached_message.get("payload", {})
                msg_agent_id = (
                    msg_payload.get("agent_id")
                    if isinstance(msg_payload, dict)
                    else None
                )
            else:
                msg_agent_id = None

            # 检查是否匹配请求的 agent_id
            if msg_agent_id and msg_agent_id in requested_agent_ids:
                # 增量过滤：只返回序号大于客户端已有最新序号的消息
                last_seq = agent_seqs.get(msg_agent_id, -1)
                msg_seq = cached_message.get("seq", -1)
                if isinstance(msg_seq, (int, float)) and msg_seq > last_seq:
                    matched_messages.append(cached_message)
            elif msg_agent_id is None and has_global:
                # 全局消息的增量过滤
                last_seq = agent_seqs.get("__global__", -1)
                msg_seq = cached_message.get("seq", -1)
                if isinstance(msg_seq, (int, float)) and msg_seq > last_seq:
                    matched_messages.append(cached_message)

        # 限制最多返回最近30条消息，避免数据量过大
        MAX_SYNC_MESSAGES = 30
        if len(matched_messages) > MAX_SYNC_MESSAGES:
            matched_messages = matched_messages[-MAX_SYNC_MESSAGES:]

        # 合并为一条 sync_response 消息一次性发送
        print(
            f"[SYNC_REQUEST] sending sync_response with "
            f"{len(matched_messages)} messages"
        )
        await websocket.send_json(
            {
                "type": "sync_response",
                "payload": {"messages": matched_messages},
            }
        )
        print("[SYNC_REQUEST] sync_response sent successfully")

    async def _handle_message(
        self,
        session_id: str,
        message: Dict[str, Any],
        websocket: WebSocket,
        connection_id: Optional[str] = None,
    ) -> None:
        if not isinstance(message, dict):
            return  # type: ignore[unreachable]
        message_type: Optional[str] = message.get("type")
        payload = message.get("payload") or {}

        if message_type == "sync_request":
            # 处理增量同步请求（仅 Agent 进程处理）
            if os.environ.get("IS_AGENT_PROCESS") == "1":
                agent_seqs = payload.get("agent_seqs", {})
                print(
                    f"[SYNC_REQUEST] dispatching to _handle_sync_request "
                    f"session_id={session_id} agent_seqs={agent_seqs}"
                )
                await self._handle_sync_request(session_id, agent_seqs, websocket)
            else:
                print(
                    f"[SYNC_REQUEST] IGNORED (not agent process) "
                    f"IS_AGENT_PROCESS={os.environ.get('IS_AGENT_PROCESS')}"
                )
            return
        if message_type == "input_result":
            text = payload.get("text", "")

            # 【新增】在多行消息顶部添加发送人信息
            # 优先使用前端传入的display_name，回退到认证信息
            sender_name = payload.get("display_name") or None

            if not sender_name:
                # 从认证信息获取发送人display_name
                auth_payload = self._auth_store.get(session_id)
                if auth_payload and isinstance(auth_payload, dict):
                    user_info = auth_payload.get("user_info")
                    if user_info and isinstance(user_info, dict):
                        user_id = user_info.get("user_id")
                        if user_id and self._user_manager:
                            user_data = self._user_manager.get_user(user_id)
                            if user_data:
                                sender_name = user_data.get(
                                    "display_name"
                                ) or user_data.get("username")
                        if not sender_name:
                            sender_name = (
                                user_info.get("display_name")
                                or user_info.get("username")
                                or user_info.get("user_id")
                            )

            # 仅在多行输入模式时添加发送人前缀（单行输入无需添加）
            if sender_name and payload.get("input_mode") == "multi":
                text = f"{sender_name}：{text}"

            # 为用户输入消息分配序号
            agent_id = payload.get("agent_id")
            if agent_id:
                seq = self._gateway._agent_message_sequences.get(agent_id, 0)
                self._gateway._agent_message_sequences[agent_id] = seq + 1
            else:
                seq = self._gateway._global_message_sequence
                self._gateway._global_message_sequence += 1
            message_with_seq = dict(message)
            message_with_seq["seq"] = seq

            # ➕ 新增：将用户输入作为 output 消息广播至所有前端，确保所有前端收到带 seq 的用户输入
            user_input_msg = {
                "type": "output",
                "payload": {
                    "output_type": "user_input",
                    "agent_name": "user",
                    "text": text,
                    "lang": "text",
                    "agent_id": agent_id,
                },
                "seq": seq,
            }
            self._router.publish(user_input_msg, session_id=session_id)

            # 缓存用户输入消息，用于重连后恢复对话完整性
            self._gateway._message_cache.append(message_with_seq)
            # 将带 seq 的用户输入消息发回前端，让前端添加到历史记录
            self._router.publish(message_with_seq, session_id=session_id)
            # 检查当前是否正在等待输入
            session = self._input_registry.get_or_create(session_id)
            if session.is_waiting_for_input():
                # 正在等待输入，直接提交
                self._input_registry.submit_input(session_id, text)
            else:
                # 不在等待输入状态，存入全局缓冲区
                from jarvis.jarvis_utils.globals import add_input_buffer

                add_input_buffer(text)
            return
        if message_type == "confirm_result":
            confirmed = payload.get("confirmed", False)
            self._input_registry.submit_confirm(session_id, confirmed)
            return
        if message_type == "eval_js_result":
            self._gateway.submit_js_eval_result(payload)
            return
        if message_type == "terminal_input":
            execution_id = payload.get("execution_id")
            data = payload.get("data", "")
            if not execution_id:
                return
            self._terminal_input_registry.submit_terminal_input(execution_id, data)
            return
        if message_type == "terminal_resize":
            execution_id = payload.get("execution_id")
            rows = payload.get("rows")
            cols = payload.get("cols")
            if not execution_id:
                return
            if rows is None or cols is None:
                return
            try:
                rows_int = int(rows)
                cols_int = int(cols)
            except (TypeError, ValueError):
                return
            self._terminal_input_registry.submit_terminal_resize(
                execution_id, rows_int, cols_int
            )
            return
        if message_type == "manual_interrupt":
            # 先检查是否有正在运行的脚本进程，如果有则发送 SIGINT 信号
            script_pid = get_script_pid()
            if script_pid is not None:
                try:
                    os.kill(script_pid, signal.SIGINT)
                except OSError:
                    pass  # 进程可能已经结束
            set_interrupt(True)
            return
        if message_type == "get_status":
            # 处理前端主动请求状态的请求
            logger.info("[WS MESSAGE] Received get_status request")
            if get_agent_status_manager is not None:
                try:
                    status_manager = get_agent_status_manager()
                    current_status = status_manager.get_status()
                    logger.info(f"[WS MESSAGE] Current agent status: {current_status}")
                    # 返回 status_update 消息
                    status_message = {
                        "type": "status_update",
                        "payload": {"execution_status": current_status},
                    }
                    self._router.publish(status_message, session_id=session_id)
                    logger.info(
                        f"[WS MESSAGE] Published status_update to session {session_id}"
                    )
                except Exception as e:
                    logger.error(
                        f"[WS MESSAGE] Error handling get_status: {e}", exc_info=True
                    )
            else:
                logger.warning("[WS MESSAGE] get_agent_status_manager is not available")  # type: ignore[unreachable]
            return
        # 独立终端会话消息处理
        # 检查是否需要转发到远端节点
        # 注意：terminal_node_id 必须在下面的分支之前初始化——本地处理
        # terminal_create 时也要用它判断"是否为远端节点"（决定解释器/工作目录
        # 兜底策略）以及节点访问校验，否则会引用未定义变量。
        terminal_node_id = ""
        if message_type in (
            "terminal_create",
            "terminal_close",
            "terminal_session_input",
            "terminal_session_resize",
        ):
            terminal_node_id = str(payload.get("node_id") or "").strip()
            if terminal_node_id and terminal_node_id not in (
                _node_runtime.local_node_id if _node_runtime else "master",
                "master",
                "",
            ):
                # daemon 节点：经 daemon_capability_manager 独立通道转发
                # （daemon 会话在 daemon_capability_manager._sessions，不在
                # _node_connection_manager._connections，直接走 send_request_to_node
                # 会报 "node connection not found" 且被静默 pass）。
                daemon_session = daemon_capability_manager.get_session_by_node_id(
                    terminal_node_id
                )
                if daemon_session is not None:
                    # input/resize 是高频小消息，若同步等待 daemon 回包（默认 30s
                    # 超时），一旦 daemon 侧写 ConPTY 阻塞，就会卡住整个 WS 消息
                    # 循环，表现为"点右键没反应、终端创建不出来"。故这两类动作
                    # 用后台任务 fire-and-forget，不阻塞消息循环。
                    if message_type in (
                        "terminal_session_input",
                        "terminal_session_resize",
                    ):
                        asyncio.create_task(
                            self._forward_terminal_to_daemon(
                                daemon_session,
                                message_type,
                                payload,
                                session_id,
                                terminal_node_id,
                            )
                        )
                        return
                    await self._forward_terminal_to_daemon(
                        daemon_session,
                        message_type,
                        payload,
                        session_id,
                        terminal_node_id,
                    )
                    return
                # 转发到远端节点
                if _node_connection_manager is None:
                    logger.error(
                        "[WS MESSAGE] Node connection manager is not available"
                    )
                    return
                try:
                    response = await _node_connection_manager.send_request_to_node(
                        terminal_node_id,
                        NODE_TERMINAL_REQUEST,
                        {
                            "action": message_type,
                            "payload": payload,
                            "session_id": session_id,
                        },
                    )
                    resp_payload = response.get("payload") or {}
                    # 对于 terminal_create，将响应转发给前端
                    if message_type == "terminal_create" and resp_payload.get(
                        "success"
                    ):
                        result_data = resp_payload.get("data") or {}
                        # 添加 node_id 以便前端知道终端在哪个节点上
                        result_data["node_id"] = terminal_node_id
                        result_msg = {
                            "type": "terminal_created",
                            "payload": result_data,
                        }
                        self._router.publish(result_msg, session_id=session_id)
                        # 实时终端共享：广播给所有 admin 用户
                        self._publish_terminal_event_to_admins(result_msg, session_id)
                        # 在 master 登记子节点终端的影子会话，使 list_sessions_for_user
                        # 能返回子节点终端（前端同步恢复），ACL 决策保持在 master
                        if _terminal_session_manager:
                            terminal_id = result_data.get("terminal_id")
                            if terminal_id:
                                owner_id = ""
                                if session_id and session_id.startswith("session_"):
                                    owner_id = session_id[len("session_") :]
                                _terminal_session_manager.register_remote_session(
                                    terminal_id=terminal_id,
                                    node_id=terminal_node_id,
                                    owner_id=owner_id,
                                    session_id=session_id,
                                    interpreter=result_data.get("interpreter", "bash"),
                                    working_dir=result_data.get("working_dir", "."),
                                )
                    elif message_type == "terminal_close" and resp_payload.get(
                        "success"
                    ):
                        result_msg = {
                            "type": "terminal_closed",
                            "payload": {"terminal_id": payload.get("terminal_id")},
                        }
                        self._router.publish(result_msg, session_id=session_id)
                        # 实时终端共享：广播给所有 admin 用户
                        self._publish_terminal_event_to_admins(result_msg, session_id)
                        # 移除 master 上登记的子节点终端影子会话
                        if _terminal_session_manager:
                            _terminal_session_manager.unregister_session(
                                str(payload.get("terminal_id") or "")
                            )
                except Exception as e:
                    save_exception(
                        e, module="jarvis_web_gateway.app", function="__init__"
                    )
                    pass
                return

        if message_type == "terminal_create":
            # 权限校验：terminal:create
            auth_payload = self._auth_store.get(session_id)
            user_id = None
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    user_id = user_info.get("user_id")
            if user_id and user_id != "system" and self._permission_manager:
                if not self._permission_manager.check_permission(
                    user_id, "terminal:create"
                ):
                    error_msg: Dict[str, Any] = {
                        "type": "terminal_error",
                        "payload": {"error": "Permission denied: terminal:create"},
                    }
                    self._router.publish(error_msg, session_id=session_id)
                    return
                # 节点访问校验
                check_node_id = terminal_node_id if terminal_node_id else "master"  # ty: ignore[possibly-unresolved-reference]
                if not self._permission_manager.check_node_access(
                    user_id, check_node_id
                ):
                    error_msg = {
                        "type": "terminal_error",
                        "payload": {
                            "error": f"Permission denied: no access to node {check_node_id}"
                        },
                    }
                    self._router.publish(error_msg, session_id=session_id)
                    return
            # 解释器兜底：前端创建终端时不传 interpreter，master 侧默认取
            # $SHELL（Linux 上为 /bin/bash）。但远端节点是 Windows 时该值不可用，
            # 会直接传成 "bash" 导致 daemon 侧 CreateProcess 失败
            # （ERROR_FILE_NOT_FOUND）。因此对远端节点不预设解释器，交由节点
            # 侧按自身平台决定（daemon 默认 cmd.exe，子节点默认 $SHELL/bash）。
            is_remote_node = bool(terminal_node_id) and terminal_node_id not in (
                _node_runtime.local_node_id if _node_runtime else "master",
                "master",
            )
            raw_interpreter = str(payload.get("interpreter") or "").strip()
            if raw_interpreter:
                interpreter = raw_interpreter
            elif is_remote_node:
                interpreter = ""
            else:
                interpreter = os.environ.get("SHELL", "bash")
            raw_working_dir = payload.get("working_dir")
            working_dir = str(raw_working_dir).strip() if raw_working_dir else ""
            if not working_dir:
                # 远端节点的工作目录由节点侧决定（daemon 用用户家目录），
                # 不能沿用 master 的 home（Linux 路径在 Windows 上不存在，
                # 会让 CreateProcess 因工作目录无效而失败）。
                working_dir = "" if is_remote_node else str(pathlib.Path.home())
            if _terminal_session_manager:
                terminal_id, error = _terminal_session_manager.create_session(
                    interpreter=interpreter,
                    working_dir=working_dir,
                    stream_publisher=self._router,
                    session_id=session_id,
                    owner_id=user_id or "",
                )
                if terminal_id:
                    message = {
                        "type": "terminal_created",
                        "payload": {
                            "terminal_id": terminal_id,
                            "interpreter": interpreter,
                            "working_dir": working_dir,
                            "node_id": str(
                                _node_runtime.local_node_id
                                if _node_runtime
                                else "master"
                            ),
                        },
                    }
                    self._router.publish(message, session_id=session_id)
                    # 实时终端共享：广播给所有 admin 用户（admin 可查看所有终端），
                    # 使其他设备（管理员）能实时看到新终端出现
                    self._publish_terminal_event_to_admins(message, session_id)
                else:
                    # 本地创建失败（如解释器不可用、PTY 申请失败）必须回前端，
                    # 否则前端一直等 terminal_created，表现为"终端创建不出来"。
                    self._router.publish(
                        {
                            "type": "terminal_error",
                            "payload": {"error": error or "terminal create failed"},
                        },
                        session_id=session_id,
                    )
            else:
                self._router.publish(
                    {
                        "type": "terminal_error",
                        "payload": {"error": "terminal session manager unavailable"},
                    },
                    session_id=session_id,
                )
            return
        if message_type == "terminal_close":
            # 权限校验：terminal:create（终端操作统一权限）
            auth_payload = self._auth_store.get(session_id)
            user_id = None
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    user_id = user_info.get("user_id")
            if user_id and user_id != "system" and self._permission_manager:
                if not self._permission_manager.check_permission(
                    user_id, "terminal:create"
                ):
                    error_msg = {
                        "type": "terminal_error",
                        "payload": {"error": "Permission denied: terminal:create"},
                    }
                    self._router.publish(error_msg, session_id=session_id)
                    return
            terminal_id = payload.get("terminal_id")
            if terminal_id and _terminal_session_manager:
                # 归属校验：仅 owner 可关闭会话（修复 IDOR）
                if user_id and user_id != "system":
                    term_session = _terminal_session_manager.get_session(terminal_id)
                    if term_session is None or term_session.owner_id != user_id:
                        error_msg = {
                            "type": "terminal_error",
                            "payload": {
                                "error": "Permission denied: not the owner of this terminal"
                            },
                        }
                        self._router.publish(error_msg, session_id=session_id)
                        return
                _terminal_session_manager.close_session(terminal_id)
                message = {
                    "type": "terminal_closed",
                    "payload": {"terminal_id": terminal_id},
                }
                self._router.publish(message, session_id=session_id)
                # 实时终端共享：广播给所有 admin 用户，使其他设备实时移除已关闭终端
                self._publish_terminal_event_to_admins(message, session_id)
            return
        if message_type == "terminal_session_input":
            # 权限校验：terminal:create（终端操作统一权限）
            auth_payload = self._auth_store.get(session_id)
            user_id = None
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    user_id = user_info.get("user_id")
            if user_id and user_id != "system" and self._permission_manager:
                if not self._permission_manager.check_permission(
                    user_id, "terminal:create"
                ):
                    error_msg = {
                        "type": "terminal_error",
                        "payload": {"error": "Permission denied: terminal:create"},
                    }
                    self._router.publish(error_msg, session_id=session_id)
                    return
            terminal_id = payload.get("terminal_id")
            data = payload.get("data", "")
            if terminal_id and _terminal_session_manager:
                # 交互校验：仅 owner 或 interact 用户可输入（修复 IDOR）
                if user_id and user_id != "system":
                    access = _terminal_session_manager.check_access(
                        terminal_id, user_id, True
                    )
                    if access not in ("owner", "interact"):
                        error_msg = {
                            "type": "terminal_error",
                            "payload": {
                                "error": "Permission denied: no interact access to this terminal"
                            },
                        }
                        self._router.publish(error_msg, session_id=session_id)
                        return
                # 远端终端（daemon / 子节点）在 master 上只是影子会话（无 PTY），
                # 必须转发到真实所在节点，否则写入空会话、前端表现为"输入无反应"。
                if await self._forward_terminal_to_remote(
                    terminal_id, message_type, payload, session_id
                ):
                    return
                _terminal_session_manager.write_input(terminal_id, data)
            return
        if message_type == "terminal_session_resize":
            auth_payload = self._auth_store.get(session_id)
            user_id = None
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    user_id = user_info.get("user_id")
            terminal_id = payload.get("terminal_id")
            rows = payload.get("rows")
            cols = payload.get("cols")
            if terminal_id and _terminal_session_manager:
                if rows is None or cols is None:
                    return
                try:
                    rows_int = int(rows)
                    cols_int = int(cols)
                except (TypeError, ValueError):
                    return
                # 交互校验：仅 owner 或 interact 用户可调整大小
                if user_id and user_id != "system":
                    access = _terminal_session_manager.check_access(
                        terminal_id, user_id, True
                    )
                    if access not in ("owner", "interact"):
                        error_msg = {
                            "type": "terminal_error",
                            "payload": {
                                "error": "Permission denied: no interact access to this terminal"
                            },
                        }
                        self._router.publish(error_msg, session_id=session_id)
                        return
                # 远端终端（daemon / 子节点）在 master 上只是影子会话（无 PTY），
                # resize 必须转发到真实所在节点，否则只改了影子会话的尺寸。
                if await self._forward_terminal_to_remote(
                    terminal_id, message_type, payload, session_id
                ):
                    return
                _terminal_session_manager.resize(terminal_id, rows_int, cols_int)
            return
        if message_type == "file_upload":
            # 权限校验：file:upload
            auth_payload = self._auth_store.get(session_id)
            user_id = None
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    user_id = user_info.get("user_id")
            if user_id and user_id != "system" and self._permission_manager:
                if not self._permission_manager.check_permission(
                    user_id, "file:upload"
                ):
                    error_msg = {
                        "type": "file_upload_response",
                        "message_id": message.get("message_id"),
                        "payload": {
                            "success": False,
                            "error": "Permission denied: file:upload",
                        },
                    }
                    self._router.publish(error_msg, session_id=session_id)
                    return
            # 处理文件上传请求
            message_id = message.get("message_id")
            file_name = payload.get("file_name")
            file_data = payload.get("file_data")

            if not all([message_id, file_name, file_data]):
                error_msg = {
                    "type": "file_upload_response",
                    "message_id": message_id,
                    "payload": {"success": False, "error": "Missing required fields"},
                }
                self._router.publish(error_msg, session_id=session_id)
                return

            # 检查是否需要转发到远程节点
            node_id = str(payload.get("node_id") or "").strip()
            if node_id and node_id not in (
                _node_runtime.local_node_id if _node_runtime else "master",
                "master",
                "",
            ):
                # 转发到远端节点
                if _node_connection_manager is None:
                    logger.error(
                        "[WS MESSAGE] Node connection manager is not available"
                    )
                    return
                try:
                    response = await _node_connection_manager.send_request_to_node(
                        node_id,
                        NODE_TERMINAL_REQUEST,
                        {
                            "action": "file_upload",
                            "payload": payload,
                            "session_id": session_id,
                        },
                    )
                    # 转发远端节点的响应给前端
                    self._router.publish(response, session_id=session_id)
                except Exception as e:
                    logger.error(
                        f"[WS MESSAGE] Failed to forward file upload to node {node_id}: {e}"
                    )
                    error_msg = {
                        "type": "file_upload_response",
                        "message_id": message_id,
                        "payload": {
                            "success": False,
                            "error": f"Failed to forward to node: {str(e)}",
                        },
                    }
                    self._router.publish(error_msg, session_id=session_id)
                return

            # 本地处理文件上传
            try:
                result = await _handle_file_upload(payload)
                response_msg = {
                    "type": "file_upload_response",
                    "message_id": message_id,
                    "payload": result,
                }
                self._router.publish(response_msg, session_id=session_id)
            except Exception as e:
                logger.error(
                    f"[WS MESSAGE] Error handling file upload: {e}", exc_info=True
                )
                error_msg = {
                    "type": "file_upload_response",
                    "message_id": message_id,
                    "payload": {"success": False, "error": str(e)},
                }
                self._router.publish(error_msg, session_id=session_id)
            return

        # ============================================================
        # 聊天室消息处理
        # ============================================================
        if message_type and message_type.startswith("chat_"):
            await self._handle_chat_message(
                message_type, payload, websocket, session_id, connection_id
            )
            return

    def _publish_terminal_event_to_admins(
        self, message: Dict[str, Any], exclude_session_id: Optional[str] = None
    ) -> None:
        """把终端事件（创建/关闭）广播给所有 admin 用户，实现实时终端共享。

        admin 用户经 _access_level 放行（视为 owner）可查看所有终端，因此
        终端事件应实时推送给所有在线的 admin 用户，使其他设备（管理员）能
        实时看到终端出现/关闭。离线用户无连接，publish 到其 session_id 无副作用。
        """
        try:
            if _terminal_session_manager is None:
                return
            for admin_sid in _terminal_session_manager.get_all_admin_session_ids():
                if admin_sid != exclude_session_id:
                    self._router.publish(message, session_id=admin_sid)
        except Exception as e:
            logger.error(
                f"[WS MESSAGE] Failed to broadcast terminal event to admins: {e}"
            )

    async def _forward_terminal_to_remote(
        self,
        terminal_id: str,
        message_type: str,
        payload: Dict[str, Any],
        session_id: str,
    ) -> bool:
        """把已存在终端会话的请求（input/resize）转发到终端真实所在的远端节点。

        master 上为 daemon / 子节点终端登记的是**影子会话**（``register_remote_session``，
        无 master_fd / proc）。若在 master 本地执行 ``write_input``/``resize``，实际写入
        的是空会话，前端表现为"输入无反应"；因此必须先按 terminal_id 反查影子会话的
        node_id，非本地则转发。

        Args:
            terminal_id: 终端 ID。
            message_type: 前端消息类型（terminal_session_input / terminal_session_resize）。
            payload: 前端消息 payload。
            session_id: 前端 WS 会话 ID。

        Returns:
            bool: True 表示已转发（调用方应立即返回，不再本地处理）；
                False 表示终端是本地会话，调用方继续本地处理。
        """
        if _terminal_session_manager is None or not terminal_id:
            return False
        info = _terminal_session_manager.get_session_info(terminal_id)
        if not info:
            return False
        node_id = str(info.get("node_id") or "").strip()
        local_node_id = _node_runtime.local_node_id if _node_runtime else "master"
        if not node_id or node_id in (local_node_id, "master"):
            return False

        # 远端终端：补全 node_id，便于节点侧按节点路由（daemon 侧忽略该字段）
        forward_payload = dict(payload)
        forward_payload["node_id"] = node_id
        forward_payload["terminal_id"] = terminal_id
        # 影子会话只保存了 interpreter / working_dir，而前端 input / resize
        # 消息里不带这两个字段。这里统一补齐，保证下游（daemon / 子节点）拿到
        # 与创建时一致的会话参数。
        for _key in ("interpreter", "working_dir"):
            _val = str(info.get(_key) or "").strip()
            if _val:
                forward_payload.setdefault(_key, _val)

        daemon_session = daemon_capability_manager.get_session_by_node_id(node_id)
        if daemon_session is not None:
            # 同 _handle_message 中的处理：input/resize 不等回包，避免阻塞 WS 循环
            if message_type in (
                "terminal_session_input",
                "terminal_session_resize",
            ):
                asyncio.create_task(
                    self._forward_terminal_to_daemon(
                        daemon_session,
                        message_type,
                        forward_payload,
                        session_id,
                        node_id,
                    )
                )
                return True
            await self._forward_terminal_to_daemon(
                daemon_session,
                message_type,
                forward_payload,
                session_id,
                node_id,
            )
            return True

        if _node_connection_manager is None:
            logger.error(
                "[WS MESSAGE] Node connection manager is not available, "
                "cannot forward %s to node %s",
                message_type,
                node_id,
            )
            return True
        try:
            await _node_connection_manager.send_request_to_node(
                node_id,
                NODE_TERMINAL_REQUEST,
                {
                    "action": message_type,
                    "payload": forward_payload,
                    "session_id": session_id,
                },
            )
        except Exception as e:
            save_exception(
                e,
                module="jarvis_web_gateway.app",
                function="_forward_terminal_to_remote",
            )
            logger.error(
                "[WS MESSAGE] Failed to forward %s to node %s: %s",
                message_type,
                node_id,
                e,
            )
        return True

    async def _forward_terminal_to_daemon(
        self,
        daemon_session: Dict[str, Any],
        message_type: str,
        payload: Dict[str, Any],
        session_id: str,
        terminal_node_id: str,
    ) -> None:
        """把前端终端请求转发到 daemon 节点（经 daemon_capability_manager 独立通道）。

        daemon 会话在 ``daemon_capability_manager._sessions``（不在
        ``_node_connection_manager._connections``），故不能走子节点的
        ``send_request_to_node``。这里经 ``send_node_terminal_request`` 下发
        ``node_terminal_request``，并把响应按子节点转发逻辑的语义回给前端：
        - ``terminal_create`` 成功 → 回 ``terminal_created``（含 node_id）+ 登记影子会话
        - ``terminal_close`` 成功 → 回 ``terminal_closed`` + 移除影子会话
        - 其余动作（input/resize）无需回包，前端靠实时输出（node_terminal_output）感知

        Args:
            daemon_session: daemon 会话信息（get_session_by_node_id 返回）。
            message_type: 前端消息类型（terminal_create 等）。
            payload: 前端消息 payload。
            session_id: 前端 WS 会话 ID。
            terminal_node_id: daemon 节点 ID。
        """
        daemon_session_id = str(daemon_session.get("session_id") or "").strip()
        if not daemon_session_id:
            logger.warning(
                "[WS MESSAGE] daemon session has no session_id for node %s",
                terminal_node_id,
            )
            return
        try:
            response = await daemon_capability_manager.send_node_terminal_request(
                daemon_session_id,
                message_type,
                payload,
                frontend_session_id=session_id,
                user_id=None,
                is_admin=True,
            )
            if message_type == "terminal_create" and response.get("success"):
                result_data = response.get("data") or {}
                if not isinstance(result_data, dict):
                    result_data = {}
                # 添加 node_id 以便前端知道终端在哪个节点上
                result_data["node_id"] = terminal_node_id
                # daemon 侧会回填实际使用的解释器（master 可能未指定，由节点按
                # 自身平台决定）；前端标签与后续恢复都依赖该字段。
                if not result_data.get("interpreter"):
                    result_data["interpreter"] = payload.get("interpreter") or "cmd.exe"
                result_msg = {
                    "type": "terminal_created",
                    "payload": result_data,
                }
                self._router.publish(result_msg, session_id=session_id)
                # 实时终端共享：广播给所有 admin 用户
                self._publish_terminal_event_to_admins(result_msg, session_id)
                # 在 master 登记 daemon 终端的影子会话，使 list_sessions_for_user
                # 能返回 daemon 终端（前端同步恢复），ACL 决策保持在 master
                if _terminal_session_manager:
                    terminal_id = result_data.get("terminal_id")
                    if terminal_id:
                        owner_id = ""
                        if session_id and session_id.startswith("session_"):
                            owner_id = session_id[len("session_") :]
                        _terminal_session_manager.register_remote_session(
                            terminal_id=terminal_id,
                            node_id=terminal_node_id,
                            owner_id=owner_id,
                            session_id=session_id,
                            interpreter=result_data.get("interpreter", "bash"),
                            working_dir=result_data.get("working_dir", "."),
                        )
            elif message_type == "terminal_close" and response.get("success"):
                result_msg = {
                    "type": "terminal_closed",
                    "payload": {"terminal_id": payload.get("terminal_id")},
                }
                self._router.publish(result_msg, session_id=session_id)
                # 实时终端共享：广播给所有 admin 用户
                self._publish_terminal_event_to_admins(result_msg, session_id)
                # 移除 master 上登记的 daemon 终端影子会话
                if _terminal_session_manager:
                    _terminal_session_manager.unregister_session(
                        str(payload.get("terminal_id") or "")
                    )
            elif not response.get("success"):
                logger.warning(
                    "[WS MESSAGE] daemon terminal request failed: node=%s action=%s error=%s",
                    terminal_node_id,
                    message_type,
                    response.get("error"),
                )
                # terminal_create 失败必须回前端，否则前端一直等 terminal_created，
                # 表现为"面板打开了但终端永远创建不出来"（静默失败最难排查）。
                if message_type == "terminal_create":
                    err = response.get("error")
                    if isinstance(err, dict):
                        err_msg = str(err.get("message") or err.get("code") or err)
                    elif err:
                        err_msg = str(err)
                    else:
                        err_msg = "daemon terminal create failed"
                    self._router.publish(
                        {
                            "type": "terminal_error",
                            "payload": {"error": err_msg, "node_id": terminal_node_id},
                        },
                        session_id=session_id,
                    )
        except Exception as e:
            save_exception(
                e,
                module="jarvis_web_gateway.app",
                function="_forward_terminal_to_daemon",
            )
            logger.error(
                "[WS MESSAGE] Failed to forward terminal request to daemon node %s: %s",
                terminal_node_id,
                e,
            )
            # 同上：create 失败要让前端知道，避免无限等待
            if message_type == "terminal_create":
                try:
                    self._router.publish(
                        {
                            "type": "terminal_error",
                            "payload": {
                                "error": f"forward to daemon failed: {e}",
                                "node_id": terminal_node_id,
                            },
                        },
                        session_id=session_id,
                    )
                except Exception:
                    pass

    async def _handle_chat_message(
        self,
        message_type: str,
        payload: Dict[str, Any],
        websocket: WebSocket,
        session_id: str,
        connection_id: Optional[str] = None,
    ) -> None:
        """处理聊天室相关消息。"""
        try:
            if message_type == "chat_register":
                await self._handle_chat_register(
                    payload, websocket, session_id, connection_id
                )
            elif message_type == "chat_get_rooms":
                await self._handle_chat_get_rooms(websocket)
            elif message_type == "chat_create_room":
                await self._handle_chat_create_room(payload, websocket)
            elif message_type == "chat_join_room":
                await self._handle_chat_join_room(payload, websocket)
            elif message_type == "chat_leave_room":
                await self._handle_chat_leave_room(payload, websocket)
            elif message_type == "chat_rename_room":
                await self._handle_chat_rename_room(payload, websocket)
            elif message_type == "chat_delete_room":
                await self._handle_chat_delete_room(payload, websocket)
            elif message_type == "chat_send_message":
                await self._handle_chat_send_message(payload, websocket)
            elif message_type == "chat_get_clients":
                await self._handle_chat_get_clients(websocket)
            elif message_type == "chat_get_room_members":
                await self._handle_chat_get_room_members(payload, websocket)
            elif message_type == "chat_send_private":
                await self._handle_chat_send_private(payload, websocket, session_id)
            elif message_type == "chat_get_private_history":
                await self._handle_chat_get_private_history(
                    payload, websocket, session_id
                )
            else:
                await websocket.send_json(
                    {
                        "type": "chat_error",
                        "payload": {"error": f"未知消息类型: {message_type}"},
                    }
                )
        except Exception as e:
            logger.error(f"[CHAT] Error handling {message_type}: {e}", exc_info=True)
            try:
                await websocket.send_json(
                    {"type": "chat_error", "payload": {"error": str(e)}}
                )
            except Exception:
                pass

    async def _handle_chat_register(
        self,
        payload: Dict[str, Any],
        websocket: WebSocket,
        session_id: str,
        connection_id: Optional[str] = None,
    ) -> None:
        """注册聊天客户端。"""
        client_id = payload.get("client_id", "")
        name = payload.get("name", "匿名用户")
        if not client_id:
            await websocket.send_json(
                {
                    "type": "chat_register_response",
                    "payload": {"success": False, "error": "client_id 不能为空"},
                }
            )
            return
        if connection_id:
            # 记录 client_id 到 WS 连接的映射，供 eval_js 等按连接精确投递
            self._gateway._client_connection_map[client_id] = (
                connection_id,
                session_id,
            )
        connection_id = str(uuid.uuid4())
        # 从认证信息获取user_id
        auth_payload = self._auth_store.get(session_id)
        user_id = None
        if auth_payload and isinstance(auth_payload, dict):
            user_info = auth_payload.get("user_info")
            if user_info and isinstance(user_info, dict):
                user_id = user_info.get("user_id")
        # 从user_manager获取display_name
        display_name = None
        if user_id and self._user_manager:
            user_data = self._user_manager.get_user(user_id)
            if user_data:
                display_name = user_data.get("display_name")
        result = await self._chat_manager.register_client(
            client_id,
            name,
            connection_id,
            websocket,
            user_id=user_id,
            display_name=display_name,
        )
        await websocket.send_json({"type": "chat_register_response", "payload": result})

    async def _handle_chat_get_rooms(self, websocket: WebSocket) -> None:
        """获取聊天室列表。"""
        rooms = self._chat_manager.get_rooms()
        await websocket.send_json(
            {
                "type": "chat_get_rooms_response",
                "payload": {"success": True, "rooms": rooms},
            }
        )

    async def _handle_chat_create_room(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """创建聊天室。"""
        name = payload.get("name", "")
        creator_id = payload.get("client_id", "")
        if not name:
            await websocket.send_json(
                {
                    "type": "chat_create_room_response",
                    "payload": {"success": False, "error": "聊天室名称不能为空"},
                }
            )
            return
        # 从client_id查user_id
        client_info = self._chat_manager.get_client(creator_id)
        user_id = client_info.get("user_id") if client_info else None
        result = await self._chat_manager.create_room(name, creator_id, user_id=user_id)
        await websocket.send_json(
            {"type": "chat_create_room_response", "payload": result}
        )
        # 广播新房间通知给所有其他在线用户
        if result.get("success"):
            await self._chat_manager.broadcast_to_all(
                {
                    "type": "chat_room_created",
                    "payload": {
                        "room_id": result["room_id"],
                        "name": result["name"],
                        "member_count": 1,
                        "created_by": creator_id,
                    },
                },
                exclude_client_id=creator_id,
            )

    async def _handle_chat_join_room(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """加入聊天室。"""
        room_id = payload.get("room_id", "")
        client_id = payload.get("client_id", "")
        result = await self._chat_manager.join_room(room_id, client_id)
        await websocket.send_json(
            {"type": "chat_join_room_response", "payload": result}
        )

    async def _handle_chat_leave_room(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """离开聊天室。"""
        room_id = payload.get("room_id", "")
        client_id = payload.get("client_id", "")
        result = await self._chat_manager.leave_room(room_id, client_id)
        await websocket.send_json(
            {"type": "chat_leave_room_response", "payload": result}
        )

    async def _handle_chat_delete_room(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """删除聊天室（仅创建者和管理员可删除）。"""
        room_id = payload.get("room_id", "")
        client_id = payload.get("client_id", "")
        result = await self._chat_manager.delete_room(room_id, client_id)
        if result.get("success"):
            # 通知被删除房间的所有成员
            room_name = result.get("name", "")
            members = result.get("members", [])
            for mid in members:
                if mid == client_id:
                    continue
                client = self._chat_manager.get_client(mid)
                if client and client.get("websocket"):
                    try:
                        await client["websocket"].send_json(
                            {
                                "type": "chat_room_deleted",
                                "payload": {"room_id": room_id, "name": room_name},
                            }
                        )
                    except Exception:
                        pass
        await websocket.send_json(
            {"type": "chat_delete_room_response", "payload": result}
        )

    async def _handle_chat_rename_room(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """重命名聊天室（仅创建者可重命名）。"""
        room_id = payload.get("room_id", "")
        client_id = payload.get("client_id", "")
        new_name = payload.get("new_name", "")
        result = await self._chat_manager.rename_room(room_id, client_id, new_name)
        if result.get("success"):
            # 广播重命名通知给房间所有成员
            room = self._chat_manager._chat_rooms.get(room_id)
            if room:
                for mid in room["members"]:
                    client = self._chat_manager.get_client(mid)
                    if client and client.get("websocket"):
                        try:
                            await client["websocket"].send_json(
                                {
                                    "type": "chat_room_renamed",
                                    "payload": {
                                        "room_id": room_id,
                                        "old_name": result.get("old_name", ""),
                                        "new_name": result.get("new_name", ""),
                                    },
                                }
                            )
                        except Exception:
                            pass
        await websocket.send_json(
            {"type": "chat_rename_room_response", "payload": result}
        )

    async def _handle_chat_send_message(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """发送聊天室消息。"""
        room_id = payload.get("room_id", "")
        client_id = payload.get("client_id", "")
        content = payload.get("content", "")
        image_url = payload.get("image_url", "")
        client = self._chat_manager.get_client(client_id)
        if not client:
            await websocket.send_json(
                {
                    "type": "chat_send_message_response",
                    "payload": {"success": False, "error": "客户端未注册"},
                }
            )
            return
        msg: Dict[str, Any] = {
            "type": "chat_message",
            "payload": {
                "room_id": room_id,
                "client_id": client_id,
                "sender_name": client["name"],
                "sender_display_name": client.get("display_name", client["name"]),
                "content": content,
                "timestamp": time.time(),
            },
        }
        if image_url:
            msg["payload"]["image_url"] = image_url
        await self._chat_manager.broadcast_to_room(
            room_id, msg, exclude_client_id=client_id
        )
        await websocket.send_json(
            {"type": "chat_send_message_response", "payload": {"success": True}}
        )

    async def _handle_chat_get_clients(self, websocket: WebSocket) -> None:
        """获取在线客户端列表。"""
        clients = self._chat_manager.get_clients()
        await websocket.send_json(
            {
                "type": "chat_get_clients_response",
                "payload": {"success": True, "clients": clients},
            }
        )

    async def _handle_chat_get_room_members(
        self, payload: Dict[str, Any], websocket: WebSocket
    ) -> None:
        """获取聊天室成员列表。"""
        room_id = payload.get("room_id", "")
        members = self._chat_manager.get_room_members(room_id)
        await websocket.send_json(
            {
                "type": "chat_get_room_members_response",
                "payload": {"success": True, "room_id": room_id, "members": members},
            }
        )

    async def _handle_chat_send_private(
        self,
        payload: Dict[str, Any],
        websocket: WebSocket,
        session_id: Optional[str] = None,
    ) -> None:
        """发送私聊消息。

        安全：发送者强制使用认证用户对应的 client_id，忽略客户端传入的
        sender_id，防止冒充他人发送私聊（身份伪造）。
        """
        receiver_id = payload.get("receiver_id", "")
        # 解析当前认证用户的 client_id
        sender_id = None
        if session_id:
            auth_payload = self._auth_store.get(session_id)
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    auth_user_id = user_info.get("user_id")
                    if auth_user_id:
                        client_info = self._chat_manager.get_client_by_user_id(
                            auth_user_id
                        )
                        if client_info:
                            sender_id = client_info.get("client_id")
        if not sender_id:
            await websocket.send_json(
                {
                    "type": "chat_send_private_response",
                    "payload": {"success": False, "error": "发送者未注册"},
                }
            )
            return
        content = payload.get("content", "")
        image_url = payload.get("image_url", "")
        result = await self._chat_manager.send_private(
            sender_id, receiver_id, content, image_url=image_url
        )
        await websocket.send_json(
            {"type": "chat_send_private_response", "payload": result}
        )

    async def _handle_chat_get_private_history(
        self,
        payload: Dict[str, Any],
        websocket: WebSocket,
        session_id: Optional[str] = None,
    ) -> None:
        """获取私聊历史消息。

        安全：会话一方强制使用认证用户的 user_id，忽略客户端传入的 client_id，
        防止越权读取他人私聊（IDOR）。
        """
        other_id = payload.get("other_id", "")
        # 解析当前认证用户
        auth_user_id = None
        if session_id:
            auth_payload = self._auth_store.get(session_id)
            if auth_payload and isinstance(auth_payload, dict):
                user_info = auth_payload.get("user_info")
                if user_info and isinstance(user_info, dict):
                    auth_user_id = user_info.get("user_id")
        if not auth_user_id:
            await websocket.send_json(
                {
                    "type": "chat_get_private_history_response",
                    "payload": {"success": False, "error": "无权访问该私聊会话"},
                }
            )
            return
        # 强制以认证用户的 user_id 作为会话一方：客户端传什么都只能查到自己参与的会话
        result = self._chat_manager.get_private_history(auth_user_id, other_id)
        await websocket.send_json(
            {"type": "chat_get_private_history_response", "payload": result}
        )


# ----------------------------------------------------------------------
# 文件树实时同步：目录监听注册 / 注销（模块级，便于单测与复用）
# ----------------------------------------------------------------------
# 设计（方案 C）：前端只在「目录被展开」时注册监听、折叠时注销，单层非递归，
# 空闲时零监听零请求。文件变化经 _router 广播 file_tree_change，前端只刷新
# 对应目录节点。
# 跨节点：Agent 可能跑在子节点，watchdog 只能监听本机文件系统，因此非本节点
# 请求转发给目标节点，由子节点本地监听后经 NODE_FILE_TREE_CHANGE 回传 master，
# 再由 master 广播给前端。


def _publish_file_tree_change(
    agent_id: str, dir_path: str, events: List[Dict[str, str]]
) -> None:
    """把目录变化广播给所有前端。

    可能被 watchdog 线程或防抖定时器线程调用，因此必须切回事件循环，
    不能在非事件循环线程里直接操作 asyncio 对象。

    Args:
        agent_id: Agent 标识。
        dir_path: 发生变化的目录（监听根）。
        events: 事件列表，每项 {"type": "created"|..., "name": 文件名}。
    """
    message = {
        "type": "file_tree_change",
        "payload": {
            "agent_id": agent_id,
            "dir_path": dir_path,
            "events": events,
        },
    }
    router = _router
    if router is None:
        return
    loop = _gateway_event_loop
    if loop is not None and not loop.is_closed():
        try:
            loop.call_soon_threadsafe(router.publish, message, None)
            return
        except Exception as e:  # noqa: BLE001 - 降级到直接调用
            save_exception(
                e,
                module="jarvis_web_gateway.app",
                function="_publish_file_tree_change",
            )
    try:
        router.publish(message, session_id=None)
    except Exception as e:  # noqa: BLE001 - 广播失败不影响监听
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_publish_file_tree_change",
        )


def _resolve_agent_node_id(runtime: Any, agent_id: str) -> str:
    """按 Agent 归属解析其所在节点 ID（用于目录监听路由）。

    前端只传 agent_id + dir_path，后端需自行判定该 Agent 跑在哪个节点：
    master 上的目录由本进程监听，worker 上的目录必须转发给对应子节点监听。

    Args:
        runtime: 节点运行时（提供 agent_route_registry），可为 None。
        agent_id: Agent ID。

    Returns:
        节点 ID；无法判定时返回空字符串（调用方回退到本地节点）。
    """
    if runtime is None or not agent_id:
        return ""
    registry = getattr(runtime, "agent_route_registry", None)
    if registry is None:
        return ""
    try:
        route = registry.get(agent_id)
    except Exception:  # noqa: BLE001 - 路由查询失败不应影响监听主流程
        return ""
    return str(getattr(route, "node_id", "") or "").strip()


def _record_file_tree_subscription(
    conn_mgr: Any,
    node_id: str,
    agent_id: str,
    dir_path: str,
    action: str,
) -> None:
    """登记/注销「前端在某个子节点上订阅的目录」。

    child 断线时其进程内监听会被清理（避免 inotify 句柄泄漏），重连后若不重放，
    前端必须重新展开目录才能恢复实时刷新。这里记录订阅意图，由
    NodeConnectionManager 在 child 上线时重放 watch。

    降级：登记失败只记日志，不影响 watch 本身的结果。
    """
    try:
        subscriptions = getattr(conn_mgr, "_file_tree_watch_subscriptions", None)
        if subscriptions is None:
            return
        key = (str(agent_id or ""), str(dir_path or ""))
        node_key = str(node_id or "")
        if not node_key or not key[0] or not key[1]:
            return
        if action == "watch":
            subscriptions.setdefault(node_key, set()).add(key)
        else:
            node_subs = subscriptions.get(node_key)
            if node_subs is not None:
                node_subs.discard(key)
                if not node_subs:
                    subscriptions.pop(node_key, None)
    except Exception as e:  # noqa: BLE001 - 登记失败不影响监听
        logger.debug("[FILE_TREE_WATCH] record subscription failed: %r", e)


def _record_file_tree_subscription_from_proxy(
    conn_mgr: Any,
    node_id: str,
    path: str,
    request_body: str,
    response_body: str,
) -> None:
    """从节点 HTTP 代理流量中登记目录监听订阅。

    前端统一经 ``/api/node/{node_id}/file-tree/watch`` 访问，该路径由节点 HTTP
    代理转发到目标 child 执行（child 侧走「本地节点」分支），因此 master 侧
    ``_handle_file_tree_watch_request`` 的远程分支不会被走到。重放 watch 由
    master 发起，订阅表必须记在 master 侧，故在此补充登记。

    降级：任何解析失败都静默忽略，绝不影响代理请求本身。
    """
    try:
        normalized = str(path or "").strip("/")
        if normalized not in ("file-tree/watch", "file-tree/unwatch"):
            return
        action = "watch" if normalized.endswith("/watch") else "unwatch"
        req = json.loads(request_body) if request_body else {}
        if not isinstance(req, dict):
            return
        resp = json.loads(response_body) if response_body else {}
        if not isinstance(resp, dict) or not resp.get("success"):
            return
        _record_file_tree_subscription(
            conn_mgr,
            node_id,
            str(req.get("agent_id") or ""),
            str(req.get("dir_path") or ""),
            action,
        )
    except Exception as e:  # noqa: BLE001 - 解析失败不影响代理
        logger.debug("[FILE_TREE_WATCH] record subscription from proxy failed: %r", e)


async def _handle_file_tree_watch_request(
    payload: Dict[str, Any],
    node_runtime: Any = None,
    node_connection_manager: Any = None,
) -> Dict[str, Any]:
    """处理目录监听注册 / 注销。

    Args:
        payload: {"action": "watch"|"unwatch", "agent_id": str,
                  "dir_path": str, "node_id": str(可选)}
        node_runtime: 节点运行时（提供 local_node_id / node_registry），
            为 None 时使用模块级全局，便于单测注入。
        node_connection_manager: 节点连接管理器，为 None 时使用模块级全局。

    Returns:
        {"success": True, "data": {"watching": bool}} 或
        {"success": False, "error": {...}}
    """
    action = str(payload.get("action") or "watch").strip().lower()
    agent_id = str(payload.get("agent_id") or "").strip()
    dir_path = str(payload.get("dir_path") or "").strip()
    if action not in ("watch", "unwatch"):
        return {
            "success": False,
            "error": {
                "code": "INVALID_ACTION",
                "message": f"Unsupported action: {action}",
            },
        }
    if not agent_id or not dir_path:
        return {
            "success": False,
            "error": {
                "code": "INVALID_PARAMS",
                "message": "agent_id and dir_path are required",
            },
        }

    runtime = node_runtime if node_runtime is not None else _node_runtime
    conn_mgr = (
        node_connection_manager
        if node_connection_manager is not None
        else _node_connection_manager
    )
    if runtime is None:
        return {
            "success": False,
            "error": {
                "code": "NODE_RUNTIME_UNAVAILABLE",
                "message": "Node runtime is not initialized",
            },
        }

    local_node_id = str(getattr(runtime, "local_node_id", "") or "master")
    target_node_id = str(payload.get("node_id") or "").strip() or local_node_id
    # 目标节点未显式指定时按 Agent 归属节点路由（前端只传 agent_id + dir_path）。
    # 前端目录树里的 Agent 可能跑在任意 worker 节点上，必须落到 Agent 所在节点监听，
    # 否则会去监听 master 上并不存在的同名路径。
    if not str(payload.get("node_id") or "").strip():
        agent_node_id = _resolve_agent_node_id(runtime, agent_id)
        if agent_node_id:
            target_node_id = agent_node_id

    try:
        # 判定是否本节点：目标为本地节点，或目标为 master 且本机就是 master
        is_local = target_node_id == local_node_id or (
            target_node_id == "master" and local_node_id == "master"
        )
        if not is_local:
            registry = getattr(runtime, "node_registry", None)
            node_info = registry.get(target_node_id) if registry is not None else None
            if node_info is None:
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_NOT_FOUND",
                        "message": f"Node not found: {target_node_id}",
                    },
                }
            if getattr(node_info, "status", "") != "online":
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_OFFLINE",
                        "message": f"Node is offline: {target_node_id}",
                    },
                }
            if conn_mgr is None:
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_CONNECTION_UNAVAILABLE",
                        "message": "Node connection manager is not initialized",
                    },
                }
            response = await conn_mgr.send_request_to_node(
                target_node_id,
                NODE_FILE_TREE_WATCH_REQUEST,
                {
                    "action": action,
                    "agent_id": agent_id,
                    "dir_path": dir_path,
                },
                timeout=10.0,
            )
            resp_payload = (response or {}).get("payload") or {}
            logger.info(
                "[FILE_TREE_WATCH] remote %s node=%s agent=%s dir=%s -> %s",
                action,
                target_node_id,
                agent_id,
                dir_path,
                resp_payload,
            )
            if resp_payload.get("success"):
                # 登记/注销「前端订阅的目录」：child 断线会清理其进程内监听，
                # 重连后由 NodeConnectionManager 按此表重放 watch，前端无需重新展开。
                _record_file_tree_subscription(
                    conn_mgr, target_node_id, agent_id, dir_path, action
                )
                return {
                    "success": True,
                    "data": {"watching": bool(resp_payload.get("watching"))},
                }
            return {
                "success": False,
                "error": {
                    "code": resp_payload.get("error") or "WATCH_FAILED",
                    "message": f"Remote watch {action} failed",
                },
            }

        # 本节点：直接操作监听管理器。
        # 注意：child 节点必须用 NodeConnectionManager 的监听管理器——它的
        # on_change 回调会把变化经 NODE_FILE_TREE_CHANGE 回传 master，再由
        # master 广播给前端。若误用进程级单例（init_file_tree_watch_manager
        # 创建的那个），回调只会广播给本节点自己的前端，master 侧永远收不到
        # 跨节点的 file_tree_change。
        manager = None
        is_child_node = bool(
            getattr(getattr(runtime, "config", None), "is_child", False)
        )
        if (
            is_child_node
            and conn_mgr is not None
            and hasattr(conn_mgr, "_get_file_tree_watch_manager")
        ):
            try:
                manager = conn_mgr._get_file_tree_watch_manager()
            except Exception as e:  # noqa: BLE001 - 取管理器失败降级到单例
                logger.warning("[FILE_TREE_WATCH] child manager unavailable: %r", e)
                manager = None
        if manager is None:
            manager = get_file_tree_watch_manager()
        if manager is None:
            return {
                "success": False,
                "error": {
                    "code": "WATCHER_UNAVAILABLE",
                    "message": "File tree watcher is not initialized",
                },
            }
        if action == "watch":
            ok = manager.watch(agent_id, dir_path)
            # 降级：监听失败不影响前端手动刷新，返回 watching=False
            return {"success": True, "data": {"watching": bool(ok)}}
        manager.unwatch(agent_id, dir_path)
        return {"success": True, "data": {"watching": False}}
    except Exception as e:  # noqa: BLE001 - 接口层统一兜底
        logger.exception("[FILE_TREE_WATCH] handle request failed: %r", e)
        return {
            "success": False,
            "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
        }


def create_app(
    custom_app: Optional[FastAPI] = None,
    node_config: Optional[NodeRuntimeConfig] = None,
    port: int = 8000,
    host: str = "127.0.0.1",
) -> FastAPI:
    """创建 FastAPI 应用。

    Args:
        custom_app: 自定义 FastAPI app，用于添加额外的路由（如状态查询）

    Returns:
        FastAPI 应用实例
    """

    node_config = node_config or build_node_runtime_config()
    node_runtime = NodeRuntime(node_config)

    # 生成并设置 Gateway Token（启动时生成一次，永久使用）
    gateway_token = os.environ.get("JARVIS_AUTH_TOKEN", generate_gateway_token())
    # 统一设置到环境变量，供子进程（Agent）使用
    os.environ["JARVIS_AUTH_TOKEN"] = gateway_token

    # 初始化用户管理和权限管理
    from jarvis.jarvis_utils.utils import get_data_dir

    _data_dir = get_data_dir()
    user_manager = UserManager(_data_dir)
    permission_manager = PermissionManager(_data_dir)
    permission_manager.set_user_manager(
        user_manager
    )  # 注入user_manager，使check_permission支持is_admin跳过

    # 确保admin用户在sys-admin组中
    admin_user = user_manager.get_user_by_username("admin")
    if admin_user:
        admin_groups = permission_manager.get_user_groups(admin_user["user_id"])
        admin_group_names = (
            [g["name"] for g in admin_groups]
            if admin_groups and isinstance(admin_groups[0], dict)
            else (admin_groups or [])
        )
        if "sys-admin" not in admin_group_names:
            permission_manager.set_user_groups(admin_user["user_id"], ["sys-admin"])

    # 设置 node_secret 到环境变量（供 Unix Domain Socket 服务使用）
    if node_config.node_secret:
        os.environ["JARVIS_NODE_SECRET"] = node_config.node_secret

    # 根据节点模式设置 master_url 全局变量（仅在未设置时才设置，避免覆盖 Agent 已有的值）
    if jglobals.master_url is None:
        if node_config.is_child:
            # Child 节点：将传入的 master_url 转为 HTTP 协议
            if node_config.master_url:
                jglobals.master_url = node_config.master_url.replace(
                    "ws://", "http://"
                ).replace("wss://", "https://")
        elif node_config.is_master:
            # Master 节点：优先使用 JARVIS_MASTER_URL 环境变量，
            # 否则根据监听地址拼接 gateway URL（通配地址回退到 127.0.0.1）
            env_master_url = os.environ.get("JARVIS_MASTER_URL", "").strip()
            if env_master_url:
                jglobals.master_url = env_master_url
            else:
                effective_host = host.strip() if host else ""
                if not effective_host or effective_host in ("0.0.0.0", "::", "[::]"):  # nosec B104 - 仅字符串比较判断主机值，非真实绑定
                    effective_host = "127.0.0.1"
                jglobals.master_url = f"http://{effective_host}:{port}"

    # 因为 uvicorn.run() 启动子进程会导致 GLOBAL_CONFIG_DATA 被重置，需要重新加载配置
    from jarvis.jarvis_utils.utils import init_env

    # 标记当前为 gateway 进程：gateway 始终加载插件的全部扩展点
    # （不受插件 auto_load 影响），须在 init_env()（其内部会加载插件配置）之前设置。
    jglobals.is_gateway = True
    # 设置 gateway 进程的角色与节点模式（供插件 effective_scope 生效范围过滤），
    # 并把节点模式写入环境变量，供 Agent 子进程（os.environ.copy() 继承）感知。
    jglobals.agent_role = "gateway"
    jglobals.node_mode = node_config.node_mode
    os.environ["JARVIS_NODE_MODE"] = node_config.node_mode

    init_env(welcome_str="", config_file=None)

    # 创建 AgentManager，并设置状态变更回调
    agent_manager = AgentManager(on_status_change=_on_agent_status_change)
    # 保存 agent_manager 到全局，以便回调访问
    global _global_agent_manager
    _global_agent_manager = agent_manager

    # 创建 AgentProxyManager
    agent_proxy_manager = AgentProxyManager(agent_manager)
    node_connection_manager = NodeConnectionManager(
        node_runtime,
        agent_manager,
        agent_proxy_manager,
        node_http_dispatcher=None,
    )
    child_node_client = (
        ChildNodeClient(
            node_runtime,
            agent_manager,
            agent_proxy_manager,
            node_connection_manager,
        )
        if node_config.is_child
        else None
    )

    router = SessionOutputRouter()
    input_registry = InputSessionRegistry()
    terminal_input_registry = TerminalInputRegistry()
    terminal_session_manager = TerminalSessionManager(max_sessions=None)

    def _build_callback_from_metadata(metadata: Dict[str, Any]):
        action_metadata = metadata.get("action")
        if not isinstance(action_metadata, dict):
            raise ValueError("Persisted timer metadata.action must be an object")
        return _build_timer_action({"action": action_metadata})[0]

    # 注册插件定时动作撤销器（可逆效应），供 PluginRegistry.revoke_plugin 调用；
    # 并加载插件声明的定时动作（timer_actions 扩展点）。
    try:
        from jarvis.jarvis_web_gateway.timer_actions import TimerActionRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        timer_action_registry = TimerActionRegistry.instance()
        timer_action_registry.load_plugin_actions()
        PluginRegistry.instance().set_timer_action_revoker(
            timer_action_registry.unregister_actions_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 加载插件声明的工具调用解析器（tool_call_parsers 扩展点，Issue #377）。
    # 解析器在 agent 进程内由 ToolRegistry._extract_tool_calls 消费；此处加载
    # 保证网关进程内的解析器注册表与插件声明同步（撤销由 PluginRegistry 统一
    # 清理登记，解析器注册表本身按插件名逐个撤销）。
    try:
        from jarvis.jarvis_tools.tool_call_parsers import ToolCallParserRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        tool_call_parser_registry = ToolCallParserRegistry.instance()
        tool_call_parser_registry.load_plugin_parsers()
        PluginRegistry.instance().set_tool_call_parser_revoker(
            tool_call_parser_registry.unregister_parsers_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的工具结果渲染器（tool_result_renderers 扩展点，Issue #378）。
    # 渲染器在 agent 进程内由 ToolRegistry._render_tool_output 消费。
    try:
        from jarvis.jarvis_tools.tool_result_renderers import (
            ToolResultRendererRegistry,
        )
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        tool_result_renderer_registry = ToolResultRendererRegistry.instance()
        tool_result_renderer_registry.load_plugin_renderers()
        PluginRegistry.instance().set_tool_result_renderer_revoker(
            tool_result_renderer_registry.unregister_renderers_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 加载插件声明的 prompt 片段（prompt_segments 扩展点，Issue #379）。
    # 片段在 agent 进程内由 PromptManager / run_loop 在 prompt 组装时消费。
    try:
        from jarvis.jarvis_agent.prompt_segments import PromptSegmentRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        prompt_segment_registry = PromptSegmentRegistry.instance()
        prompt_segment_registry.load_plugin_segments()
        PluginRegistry.instance().set_prompt_segment_revoker(
            prompt_segment_registry.unregister_segments_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的上下文压缩策略（context_compressors 扩展点，Issue #380）。
    # 策略在 agent 进程内由 run_loop 在上下文压缩触发时消费。
    try:
        from jarvis.jarvis_agent.context_compressors import (
            ContextCompressorRegistry,
        )
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        context_compressor_registry = ContextCompressorRegistry.instance()
        context_compressor_registry.load_plugin_compressors()
        PluginRegistry.instance().set_context_compressor_revoker(
            context_compressor_registry.unregister_compressors_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的消息渲染器（message_renderers 扩展点，Issue #381）。
    # 渲染器在 agent 进程内由 emit_output 消费，把渲染结果写入 payload.html。
    try:
        from jarvis.jarvis_agent.message_renderers import (
            MessageRendererRegistry,
        )
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        message_renderer_registry = MessageRendererRegistry.instance()
        message_renderer_registry.load_plugin_renderers()
        PluginRegistry.instance().set_message_renderer_revoker(
            message_renderer_registry.unregister_renderers_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的工具审批策略（approval_policies 扩展点，Issue #382）。
    # 策略在工具执行前由 ToolRegistry / Agent 消费，产出 allow/deny/ask/log_only。
    try:
        from jarvis.jarvis_agent.approval_policies import (
            ApprovalPolicyRegistry,
        )
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        approval_policy_registry = ApprovalPolicyRegistry.instance()
        approval_policy_registry.load_plugin_policies()
        PluginRegistry.instance().set_approval_policy_revoker(
            approval_policy_registry.unregister_policies_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的会话存储后端（session_stores 扩展点，Issue #383）。
    # 会话持久化在 Agent 进程内消费（SessionManager），此处登记撤销器，
    # 使插件卸载/升级时后端能被精确撤销。
    try:
        from jarvis.jarvis_agent.session_stores import (
            SessionStoreRegistry,
        )
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        session_store_registry = SessionStoreRegistry.instance()
        session_store_registry.load_plugin_stores()
        PluginRegistry.instance().set_session_store_revoker(
            session_store_registry.unregister_stores_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的规则选择器（rule_selectors 扩展点，接口版本 1.9）。
    try:
        from jarvis.jarvis_agent.rule_selectors import RuleSelectorRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        rule_selector_registry = RuleSelectorRegistry.instance()
        rule_selector_registry.load_plugin_selectors()
        PluginRegistry.instance().set_rule_selector_revoker(
            rule_selector_registry.unregister_selectors_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的工具过滤器（tool_filters 扩展点，接口版本 1.9）。
    try:
        from jarvis.jarvis_agent.tool_filters import ToolFilterRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        tool_filter_registry = ToolFilterRegistry.instance()
        tool_filter_registry.load_plugin_filters()
        PluginRegistry.instance().set_tool_filter_revoker(
            tool_filter_registry.unregister_filters_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass
    # 加载插件声明的任务分析钩子（task_analysis_hooks 扩展点，接口版本 1.9）。
    try:
        from jarvis.jarvis_agent.task_analysis_hooks import TaskAnalysisHookRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        task_analysis_hook_registry = TaskAnalysisHookRegistry.instance()
        task_analysis_hook_registry.load_plugin_hooks()
        PluginRegistry.instance().set_task_analysis_hook_revoker(
            task_analysis_hook_registry.unregister_hooks_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 加载插件声明的上下文数据存储后端（plugin_context 扩展点，接口版本 1.10）。
    try:
        from jarvis.jarvis_agent.plugin_context import PluginContextRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        plugin_context_registry = PluginContextRegistry.instance()
        plugin_context_registry.load_plugin_stores()
        PluginRegistry.instance().set_plugin_context_revoker(
            plugin_context_registry.unregister_stores_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 插件扩展点声明表自检（Issue #384）：校验 EXTENSIONS 声明表与
    # PluginRegistry 的登记类别/撤销器标识是否一致。声明了 registry 却没有
    # 对应 revoker 会导致「卸载时撤不掉」的静默资源泄漏，因此此处 fail loud。
    try:
        from jarvis.jarvis_utils.output import PrettyOutput
        from jarvis.jarvis_utils.plugin_extensions import validate_extensions

        _extension_problems = validate_extensions()
        if _extension_problems:
            for _problem in _extension_problems:
                PrettyOutput.auto_print(f"❌ 插件扩展点声明表自检失败: {_problem}")
            save_exception(
                RuntimeError(
                    "插件扩展点声明表自检失败: " + "; ".join(_extension_problems)
                ),
                module="jarvis_web_gateway.app",
                function="_build_callback_from_metadata",
            )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 注册插件审计扩展撤销器（可逆效应），供 PluginRegistry.revoke_plugin 调用；
    # 并加载插件声明的审计扩展（audit 扩展点）。
    try:
        from jarvis.jarvis_audit.audit_plugins import AuditSinkRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        audit_sink_registry = AuditSinkRegistry.instance()
        audit_sink_registry.load_plugin_sinks()
        PluginRegistry.instance().set_audit_revoker(
            audit_sink_registry.unregister_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 注册插件消息类型撤销器（可逆效应），供 PluginRegistry.revoke_plugin 调用；
    # 并加载插件声明的自定义消息类型（message_types 扩展点）。
    try:
        from jarvis.jarvis_web_gateway.message_types import MessageTypeRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        message_type_registry = MessageTypeRegistry.instance()
        message_type_registry.load_plugin_message_types()
        PluginRegistry.instance().set_message_type_revoker(
            message_type_registry.unregister_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # 注册插件 Agent 类型撤销器（可逆效应），供 PluginRegistry.revoke_plugin
    # 调用；并加载插件声明的自定义 Agent 类型（agent_types 扩展点）。
    try:
        from jarvis.jarvis_web_gateway.agent_types import AgentTypeRegistry
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        agent_type_registry = AgentTypeRegistry.instance()
        # 先加载主配置 agent_types，再加载插件声明（同名时插件优先）
        agent_type_registry.load_config_agent_types()
        agent_type_registry.load_plugin_agent_types()
        PluginRegistry.instance().set_agent_type_revoker(
            agent_type_registry.unregister_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # Agent 进程（custom_app 模式）与主网关共享同一持久化文件 .jarvis_timers.json。
    # 若 Agent 进程也加载/写回该文件，会与主网关的 TimerManager 互相覆盖：
    # 主网关删除的任务会被 Agent 进程触发时写回（任务复活），
    # 主网关新建的任务会被 Agent 进程用旧任务集覆盖（任务丢失）。
    # 因此 Agent 进程的 TimerManager 仅作内存态使用，禁用持久化。
    timer_manager = TimerManager(
        task_factory=_build_callback_from_metadata,
        persist_enabled=custom_app is None,
    )

    # 内置插件更新检测定时任务：每小时检测已安装 git 插件的远端更新，
    # 结果写入 plugin_updates.json 缓存，供前端插件列表展示 hasUpdate（Issue #213）。
    # 仅在主网关（非 custom_app 模式）注册：Agent 进程短命且其 TimerManager
    # 仅作内存态，无需重复检测。任务 persist=False 不落盘——内置任务没有
    # 可序列化的 action 元数据，落盘后重启 load_persisted_tasks 恢复会失败，
    # 因此每次启动重新注册。首次延迟 60s 执行（避免启动时立即 git fetch
    # 拖慢启动），之后每小时循环。callback 在 TimerManager 的 worker 线程中
    # 同步执行（非事件循环线程），故直接调用 check_all_plugins_update 即可。
    if custom_app is None:

        def _run_plugin_update_check() -> None:
            try:
                from jarvis.jarvis_agent.utils import check_all_plugins_update

                check_all_plugins_update()
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_web_gateway.app",
                    function="_run_plugin_update_check",
                )

        def _first_plugin_update_check() -> None:
            try:
                _run_plugin_update_check()
            finally:
                # 首次执行完成后，注册每小时循环任务
                timer_manager.schedule_every(
                    3600, _run_plugin_update_check, persist=False, builtin=True
                )

        timer_manager.schedule_after(
            60, _first_plugin_update_check, persist=False, builtin=True
        )

    # 保存 router 到全局，用于状态更新时推送消息
    global _router, _terminal_session_manager, _node_connection_manager, _node_runtime
    _router = router
    _terminal_session_manager = terminal_session_manager
    _node_connection_manager = node_connection_manager
    _node_runtime = node_runtime
    # 将 router 和 terminal_session_manager 也注入到 node_connection_manager，用于终端转发
    node_connection_manager._router = router
    node_connection_manager._terminal_session_manager = terminal_session_manager
    # 将 router 和 terminal_session_manager 也注入到 daemon_capability_manager，
    # 用于把 daemon 终端输出（node_terminal_output）推送到前端 + 广播 admin
    daemon_capability_manager.set_router(router)
    daemon_capability_manager.set_terminal_session_manager(terminal_session_manager)
    auth_store: Dict[str, Optional[Dict[str, Any]]] = {}
    gateway = WebGateway(router, input_registry, auth_store, terminal_input_registry)
    manager = WebSocketConnectionManager(
        router,
        input_registry,
        terminal_input_registry,
        gateway,
        auth_store,
        user_manager,
        permission_manager,
        _data_dir,
    )

    set_current_gateway(gateway)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        """Lifespan context manager for startup and shutdown events."""
        # Startup
        agent_manager.set_event_loop(asyncio.get_running_loop())
        daemon_capability_manager.set_event_loop(asyncio.get_running_loop())
        # 记录网关主事件循环：文件树监听回调在 watchdog/定时器线程中触发，
        # 需要 call_soon_threadsafe 切回本循环再广播 WebSocket 消息。
        global _gateway_event_loop
        _gateway_event_loop = asyncio.get_running_loop()
        # 初始化文件树目录监听管理器（方案 C：只监听前端展开的目录）
        init_file_tree_watch_manager(on_change=_publish_file_tree_change)
        await agent_manager.start_monitoring_for_running_agents()
        # 启动流水线进度事件桥接线程（daemon，随进程退出）
        _pipeline_pump_stop.clear()
        from jarvis.jarvis_tools.pipeline_events import set_local_pump_active

        set_local_pump_active(True)
        threading.Thread(
            target=_pipeline_event_pump,
            name="pipeline-event-pump",
            daemon=True,
        ).start()
        # 同步新Token到所有running状态的Agent
        gateway_token = os.environ.get("JARVIS_AUTH_TOKEN", "")
        if gateway_token:
            async with httpx.AsyncClient(trust_env=False) as client:
                for agent in agent_manager.get_agent_list():
                    if agent.get("status") == "running":
                        port = agent.get("port")
                        if port:
                            try:
                                await client.post(
                                    f"http://127.0.0.1:{port}/update_token",
                                    json={"token": gateway_token},
                                    headers={"X-Internal-Sync": "true"},
                                    timeout=5.0,
                                )
                            except Exception as e:
                                save_exception(
                                    e,
                                    module="jarvis_web_gateway.app",
                                    function="_build_callback_from_metadata",
                                )
                                pass
        if node_config.is_master:
            node_runtime.mark_ready()
            # 启动 Unix Domain Socket 服务器（提供 node_secret 给子节点）
            await _start_node_secret_socket_server(node_config)
        else:
            node_runtime.mark_degraded()
            if child_node_client is not None:
                child_node_client.start()
        yield
        # Shutdown
        _pipeline_pump_stop.set()
        # 关闭文件树目录监听（停止 watchdog observer，避免线程泄漏）
        shutdown_file_tree_watch_manager()
        from jarvis.jarvis_tools.pipeline_events import set_local_pump_active

        set_local_pump_active(False)
        agent_manager._save_agents()
        await agent_proxy_manager.cleanup()
        terminal_session_manager.cleanup()
        if child_node_client is not None:
            await child_node_client.stop()
        timer_manager.shutdown()
        # 回收全部语言服务器子进程（自定义 lifespan 下 on_shutdown 事件不会触发）
        lsp_pool = getattr(app.state, "lsp_process_pool", None)
        if lsp_pool is not None:
            try:
                await lsp_pool.shutdown()
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_web_gateway.app",
                    function="lifespan",
                )
        # 回收全部 ACP 会话子进程（同上，需显式接入 lifespan）
        acp_manager = getattr(app.state, "acp_session_manager", None)
        if acp_manager is not None:
            try:
                await acp_manager.shutdown()
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_web_gateway.app",
                    function="lifespan",
                )
        set_current_gateway(None)
        # 停止 Unix Domain Socket 服务器
        await _stop_node_secret_socket_server()

    # 使用自定义 app 或创建新 app
    if custom_app is not None:
        app = custom_app
    else:
        app = FastAPI(lifespan=lifespan)
    app.state.timer_manager = timer_manager
    app.state.node_config = node_config
    app.state.node_runtime = node_runtime
    app.state.agent_manager = agent_manager
    app.state.agent_proxy_manager = agent_proxy_manager
    app.state.node_connection_manager = node_connection_manager
    app.state.browser_extension_manager = browser_extension_manager
    app.state.daemon_capability_manager = daemon_capability_manager

    # 注入扩展最新版本提供器：握手时随 hello_ack 下发给扩展，
    # 使扩展无需打开 Jarvis 网页也能自行发现新版本并提示用户升级。
    def _latest_extension_version() -> Optional[str]:
        ext_dir = resolve_browser_extension_dir()
        if not ext_dir:
            return None
        version = read_browser_extension_version(ext_dir)
        return None if version == "unknown" else version

    browser_extension_manager.set_latest_version_provider(_latest_extension_version)

    # 挂载 uploads 目录为静态文件服务，使上传的图片可通过 HTTP 访问
    from jarvis.jarvis_utils.config import get_data_dir as _get_data_dir

    _uploads_dir = os.path.join(_get_data_dir(), "uploads")
    os.makedirs(_uploads_dir, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=_uploads_dir), name="uploads")
    app.state.child_node_client = child_node_client

    # 添加 CORS 中间件，允许前端跨域访问
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # 生产环境应该指定具体域名
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # HTTP 认证依赖
    def verify_token(request: Request) -> Dict[str, Any]:
        """验证 HTTP 请求的 Token，返回用户信息。

        支持两种认证方式（任一通过即可）：
        1. Authorization: Bearer <token> - 兼容现有服务
        2. X-Jarvis-Token: <token> - 用于 LLM 代理场景，避免与 LLM API Key 冲突

        Args:
            request: FastAPI Request 对象

        Returns:
            用户信息字典

        Raises:
            HTTPException: Token 无效时抛出 401 错误
        """
        from fastapi import HTTPException

        def _enforce_password_change(user_info: Dict[str, Any]) -> None:
            """强制改密拦截：无密码（must_change_password）用户除白名单外禁止一切操作。

            白名单：/api/auth/me、/api/auth/logout、/api/users/{user_id}/change-password。
            system 用户（网关内部）不受此限制。
            """
            user_id = user_info.get("user_id", "")
            if not user_id or user_id == "system":
                return
            full_user = user_manager.get_user(user_id)
            if full_user and full_user.get("must_change_password"):
                path = request.url.path
                allowed = (
                    path == "/api/auth/me"
                    or path == "/api/auth/logout"
                    or (
                        path.startswith("/api/users/")
                        and path.endswith("/change-password")
                    )
                )
                if not allowed:
                    raise HTTPException(
                        status_code=403,
                        detail={
                            "code": "FORCE_PASSWORD_CHANGE",
                            "message": "You must set a password before using Jarvis",
                        },
                    )

        # 尝试从 X-Jarvis-Token 头提取 Token（优先）
        jarvis_token = request.headers.get("X-Jarvis-Token")
        if jarvis_token:
            user_info = validate_gateway_token(jarvis_token)
            if user_info is None:
                raise HTTPException(
                    status_code=401,
                    detail={
                        "code": "INVALID_TOKEN",
                        "message": "Invalid or expired X-Jarvis-Token",
                    },
                )
            _enforce_password_change(user_info)
            request.state.user_info = user_info
            return user_info

        # 尝试从 Authorization Header 提取 Token（兼容模式）
        authorization = request.headers.get("Authorization")
        if not authorization:
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "MISSING_TOKEN",
                    "message": "Authorization or X-Jarvis-Token header is required",
                },
            )

        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "INVALID_TOKEN_FORMAT",
                    "message": "Authorization header must be 'Bearer <token>'",
                },
            )

        token = parts[1]

        # 验证 Token
        user_info = validate_gateway_token(token)
        if user_info is None:
            raise HTTPException(
                status_code=401,
                detail={"code": "INVALID_TOKEN", "message": "Invalid or expired token"},
            )
        _enforce_password_change(user_info)
        request.state.user_info = user_info
        return user_info

    def verify_agent_proxy_access(request: Request) -> None:
        """验证 Agent HTTP 代理访问权限。

        必须携带有效 Bearer Token（或已登录会话），与 WS 代理端点保持一致。
        非 owner 且非 admin 用户需在目标 agent 的 access_acl.read 中才有权访问。
        """
        from fastapi import HTTPException

        user_info = verify_token(request)
        user_id = user_info.get("user_id", "")
        if user_id and user_id != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_id = str(request.path_params.get("agent_id") or "").strip()
                if agent_id:
                    agent_info = agent_manager.get_agent(agent_id)
                    if (
                        agent_info
                        and agent_info.owner_id
                        and agent_info.owner_id != user_id
                    ):
                        access_acl = agent_info.access_acl or {}
                        has_read = user_id in (access_acl.get("read") or [])
                        if not has_read:
                            raise HTTPException(
                                status_code=403,
                                detail={
                                    "code": "PERMISSION_DENIED",
                                    "message": "No read access to this agent",
                                },
                            )

    # 注册插件网关扩展撤销器（可逆效应），供 PluginRegistry.revoke_plugin
    # 调用；并加载插件声明的网关路由/中间件（gateway 扩展点）。
    # 插件路由默认带 token 认证（verify_token），与内置路由冲突时不挂载。
    try:
        from jarvis.jarvis_web_gateway.gateway_extensions import (
            GatewayExtensionRegistry,
        )
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        gateway_registry = GatewayExtensionRegistry.instance()
        gateway_registry.load_plugin_gateway(app, verify_token)
        PluginRegistry.instance().set_gateway_revoker(
            gateway_registry.unregister_by_plugin
        )
    except Exception as e:
        save_exception(
            e,
            module="jarvis_web_gateway.app",
            function="_build_callback_from_metadata",
        )
        pass

    # HTTP API：登录接口
    @app.post("/api/auth/login")
    async def login(request: Request) -> Dict[str, Any]:
        """登录接口，验证用户名密码并返回 JWT Token。"""
        try:
            body = await request.json()
            username = str(body.get("username", "")).strip()
            password = str(body.get("password", "")).strip()

            if not username:
                return {
                    "success": False,
                    "error": {
                        "code": "MISSING_CREDENTIALS",
                        "message": "username is required",
                    },
                }

            # 尝试用户认证
            user = user_manager.authenticate(username, password)
            if user:
                # JWT认证成功
                token = generate_jwt_token(
                    user_id=user["user_id"],
                    username=user["username"],
                    is_admin=user.get("is_admin", False),
                )
                logger.info(f"[AUTH] User '{username}' login successful (JWT)")
                return {
                    "success": True,
                    "data": {
                        "token": token,
                        "user": {
                            "user_id": user["user_id"],
                            "username": user["username"],
                            "display_name": user.get("display_name", ""),
                            "is_admin": user.get("is_admin", False),
                            "must_change_password": user.get(
                                "must_change_password", False
                            ),
                        },
                    },
                }

            logger.warning(f"[AUTH] Login failed for user '{username}'")
            return {
                "success": False,
                "error": {
                    "code": "AUTH_FAILED",
                    "message": "Invalid username or password",
                },
            }
        except Exception as e:
            logger.error(f"[AUTH] Login failed with exception: {type(e).__name__}: {e}")
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：登出接口
    @app.post("/api/auth/logout")
    async def logout(request: Request) -> Dict[str, Any]:
        """登出接口，将当前JWT加入黑名单。"""
        authorization = request.headers.get("Authorization")
        if authorization:
            token = extract_token_from_authorization_header(authorization)
            if token:
                revoke_token(token)
        jarvis_token = request.headers.get("X-Jarvis-Token")
        if jarvis_token:
            revoke_token(jarvis_token)
        return {"success": True, "data": {"message": "Logged out successfully"}}

    # HTTP API：获取当前用户信息
    @app.get("/api/auth/me")
    async def get_current_user(request: Request) -> Dict[str, Any]:
        """获取当前登录用户信息。"""
        user_info = verify_token(request)
        if user_info.get("user_id") != "system":
            full_user = user_manager.get_user(user_info["user_id"])
            if full_user:
                return {"success": True, "data": {"user": full_user}}
        return {"success": True, "data": {"user": user_info}}

    @app.get("/api/chat/user-rooms", dependencies=[Depends(verify_token)])
    async def get_user_chat_rooms(request: Request) -> Dict[str, Any]:
        """获取当前用户已加入的聊天室ID列表（用于登录后恢复）。"""
        user_info = verify_token(request)
        user_id = user_info.get("user_id", "")
        room_id_list = manager._chat_manager.get_user_rooms(user_id)
        # 返回房间详情
        rooms = []
        for room_id in room_id_list:
            room = manager._chat_manager._chat_rooms.get(room_id)
            if room:
                rooms.append(
                    {
                        "room_id": room_id,
                        "name": room["name"],
                        "member_count": len(room["members"]),
                    }
                )
        return {"success": True, "rooms": rooms}

    # ------------------------------------------------------------------
    # 聊天室 HTTP API（供 Agent 通过 gateway_manager 调用）
    # ------------------------------------------------------------------

    @app.get("/api/chat/rooms", dependencies=[Depends(verify_token)])
    async def api_chat_list_rooms(request: Request) -> Dict[str, Any]:
        """获取所有聊天室列表。"""
        rooms = manager._chat_manager.get_rooms()
        return {"success": True, "rooms": rooms}

    @app.get("/api/chat/online-clients", dependencies=[Depends(verify_token)])
    async def api_chat_get_online_clients(request: Request) -> Dict[str, Any]:
        """获取在线用户列表。"""
        clients = manager._chat_manager.get_clients()
        return {"success": True, "clients": clients}

    @app.get("/api/chat/sessions", dependencies=[Depends(verify_token)])
    async def api_chat_get_sessions(request: Request) -> Dict[str, Any]:
        """获取所有活跃会话列表（每个连接一条，含对应用户信息）。"""
        sessions = manager._chat_manager.get_sessions()
        return {"success": True, "sessions": sessions}

    @app.post("/api/frontend/eval-js", dependencies=[Depends(verify_token)])
    async def api_frontend_eval_js(request: Request) -> Dict[str, Any]:
        """向前端下发 JS 并等待执行结果。

        请求体：{"code": str, "timeout": float, "target": str}
        target 取值：current（默认）/ all / client_id / session_id
        """
        try:
            body = await request.json()
        except Exception:
            return {"success": False, "error": "invalid json body"}
        code = body.get("code")
        if not code or not str(code).strip():
            return {"success": False, "error": "code is required"}
        try:
            timeout = float(body.get("timeout", 30))
        except (TypeError, ValueError):
            timeout = 30.0
        target = body.get("target") or "current"
        # request_frontend_js 为阻塞调用（Queue.get），放入线程池避免阻塞事件循环
        result = await asyncio.to_thread(
            manager._gateway.request_frontend_js,
            str(code),
            timeout,
            str(target),
        )
        return result

    # ------------------------------------------------------------------
    # 浏览器扩展 API：供 Agent 工具层（子进程）通过 HTTP 调用
    # ------------------------------------------------------------------
    @app.get("/api/browser-ext/sessions", dependencies=[Depends(verify_token)])
    async def api_browser_ext_list_sessions(request: Request) -> Dict[str, Any]:
        """列出当前在线的浏览器扩展会话。

        可选 query 参数：
          - user_id：仅返回该用户的会话；
          - include_capabilities=true：返回完整能力 schema（默认只返回精简的
            capability_names / capability_count，避免响应体积膨胀）。
        非管理员未显式传 user_id 时，默认只返回自己（token 对应 user_id）的会话。
        """
        user_info = request.state.user_info or {}
        current_user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        requested_user_id = request.query_params.get("user_id") or None
        if is_admin or current_user_id in (None, "system"):
            user_id = requested_user_id
        else:
            user_id = requested_user_id or current_user_id
            if user_id != current_user_id:
                return {"success": False, "error": "forbidden: cannot list other users"}
        sessions = browser_extension_manager.list_sessions(user_id=user_id)
        if not _query_flag(
            request.query_params.get("include_capabilities"), default=False
        ):
            sessions = [
                _slim_session_capabilities(s, include_names=True, include_full=False)
                for s in sessions
            ]
        return {"success": True, "sessions": sessions}

    @app.post("/api/browser-ext/command", dependencies=[Depends(verify_token)])
    async def api_browser_ext_command(request: Request) -> Dict[str, Any]:
        """向指定浏览器扩展会话下发指令并等待结果。

        请求体：{"session_id": str, "action": str, "params": dict, "timeout": float}
        非管理员只能操作属于自己（token 对应 user_id）的会话。
        """
        try:
            body = await request.json()
        except Exception:
            return {"success": False, "error": "invalid json body"}
        session_id = str(body.get("session_id") or "").strip()
        action = str(body.get("action") or "").strip()
        if not session_id:
            return {"success": False, "error": "session_id is required"}
        if not action:
            return {"success": False, "error": "action is required"}
        params = body.get("params") or {}
        if not isinstance(params, dict):
            return {"success": False, "error": "params must be an object"}
        try:
            timeout = float(body.get("timeout", 15.0))
        except (TypeError, ValueError):
            timeout = 15.0
        user_info = request.state.user_info or {}
        try:
            result = await browser_extension_manager.send_command(
                session_id,
                action,
                params,
                timeout=timeout,
                user_id=user_info.get("user_id"),
                is_admin=bool(user_info.get("is_admin")),
            )
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "result": result}

    # ------------------------------------------------------------------
    # 守护进程（jarvis-daemon）API：供 Agent 工具层（子进程）通过 HTTP 调用
    # ------------------------------------------------------------------
    def _query_flag(raw: Optional[str], default: bool = False) -> bool:
        """解析 query 参数中的布尔开关（"1/true/yes/on" 为真，"0/false/no/off" 为假）。"""
        if raw is None or str(raw).strip() == "":
            return default
        return str(raw).strip().lower() in ("1", "true", "yes", "on")

    def _slim_session_capabilities(
        session: Dict[str, Any],
        include_names: bool = True,
        include_full: bool = False,
    ) -> Dict[str, Any]:
        """裁剪会话中的 capabilities 字段，降低会话列表响应体积。

        会话列表默认只保留精简能力名（``capability_names``），完整 schema
        （description/parameters/platform）按需通过
        ``POST /api/daemon/capability/list`` 获取。``include_full=True`` 时
        保持原样（向后兼容旧调用方）。
        """
        if include_full:
            return session
        slim = dict(session)
        capabilities = slim.pop("capabilities", None) or []
        if not include_names:
            slim.pop("capability_names", None)
            return slim
        names: List[str] = []
        for cap in capabilities:
            if isinstance(cap, dict):
                name = str(cap.get("name") or "").strip()
            else:
                name = str(cap or "").strip()
            if name:
                names.append(name)
        slim["capability_names"] = names
        slim["capability_count"] = len(names)
        return slim

    def _resolve_daemon_session_node(session_id: str) -> Optional[str]:
        """返回承载指定守护进程会话的远端节点 ID；本机会话返回 None。

        背景：守护进程（jarvis-daemon）只与「它直连的那个网关进程」通信，
        会话登记在哪个进程，能力就必须由哪个进程执行。当前架构下守护进程
        会话不做跨节点同步（node_protocol 中没有会话同步类消息），因此
        本进程能查到的会话必然是本机会话，本函数恒返回 None。

        保留本函数是为了给跨节点能力留出唯一入口：将来实现「会话跨节点
        同步」后，只需在此处改为依据会话真实归属返回 node_id，调用方
        （能力查询/调用接口）即可自动获得转发能力，无需再改接口层。

        注意：不能用会话的 ``node_id`` 直接当节点归属——该字段来自守护进程
        hello 自报，缺省时回退为 client_id（形如 daemon-<host>-<pid>），
        只是客户端标识。历史实现正是把它当节点 ID 去转发，导致命中不存在
        的节点并报 "node connection not found"。因此这里要求它必须能在
        node_registry 中查到真实节点，否则视为本机会话。
        """
        session = daemon_capability_manager.get_session(session_id)
        if session is None:
            return None
        node_id = str(session.get("node_id") or "").strip()
        local_node_id = _node_runtime.local_node_id if _node_runtime else "master"
        if not node_id or node_id in (local_node_id, "master"):
            return None
        registry = _node_runtime.node_registry if _node_runtime else None
        if registry is None or registry.get(node_id) is None:
            return None
        return node_id

    @app.get("/api/daemon/sessions", dependencies=[Depends(verify_token)])
    async def api_daemon_list_sessions(request: Request) -> Dict[str, Any]:
        """列出当前在线的守护进程会话。

        默认只返回会话元信息 + 精简能力名列表（capability_names），不返回每个
        能力的完整 description/parameters —— 单会话 30~45 个能力的完整 schema
        会让响应膨胀到数十万字符，而绝大多数调用方（拓扑图、版本展示、Agent
        列会话）只需要会话标识与环境信息。
        可选 query 参数：
          - include_capabilities=true：返回完整 capabilities（旧行为，向后兼容）；
          - include_capability_names=false：连精简能力名也不返回。
        需要完整能力 schema 时优先走 POST /api/daemon/capability/list。
        非管理员只能看到属于自己（token 对应 user_id）的会话。
        """
        user_info = request.state.user_info or {}
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        if user_id and user_id != "system" and not is_admin:
            sessions = daemon_capability_manager.list_sessions(user_id=user_id)
        else:
            sessions = daemon_capability_manager.list_sessions()
        include_capabilities = _query_flag(
            request.query_params.get("include_capabilities"), default=False
        )
        include_names = _query_flag(
            request.query_params.get("include_capability_names"), default=True
        )
        if not include_capabilities:
            sessions = [
                _slim_session_capabilities(
                    s, include_names=include_names, include_full=False
                )
                for s in sessions
            ]
        return {"success": True, "sessions": sessions}

    @app.post("/api/daemon/capability/list", dependencies=[Depends(verify_token)])
    async def api_daemon_capability_list(request: Request) -> Dict[str, Any]:
        """查询指定守护进程会话的能力列表。

        请求体：{"session_id": str, "timeout": float}
        非管理员只能查询属于自己（token 对应 user_id）的会话。
        守护进程会话不做跨节点同步，故一律在本进程处理。
        """
        try:
            body = await request.json()
        except Exception:
            return {"success": False, "error": "invalid json body"}
        session_id = str(body.get("session_id") or "").strip()
        if not session_id:
            return {"success": False, "error": "session_id is required"}
        try:
            timeout = float(body.get("timeout", 15.0))
        except (TypeError, ValueError):
            timeout = 15.0
        user_info = request.state.user_info or {}
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        # 会话归属校验
        allowed, reason = daemon_capability_manager.check_session_access(
            session_id, user_id, is_admin
        )
        if not allowed:
            return {"success": False, "error": reason}
        try:
            capabilities = await daemon_capability_manager.list_capabilities(
                session_id,
                timeout=timeout,
                user_id=user_id,
                is_admin=is_admin,
            )
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "capabilities": capabilities}

    @app.post("/api/daemon/capability/call", dependencies=[Depends(verify_token)])
    async def api_daemon_capability_call(request: Request) -> Dict[str, Any]:
        """调用指定守护进程会话的一项能力并等待结果。

        非管理员只能调用属于自己（token 对应 user_id）的会话。
        守护进程会话不做跨节点同步，故一律在本进程执行。
        """
        try:
            body = await request.json()
        except Exception:
            return {"success": False, "error": "invalid json body"}
        session_id = str(body.get("session_id") or "").strip()
        name = str(body.get("name") or "").strip()
        if not session_id:
            return {"success": False, "error": "session_id is required"}
        if not name:
            return {"success": False, "error": "name is required"}
        params = body.get("params") or {}
        if not isinstance(params, dict):
            return {"success": False, "error": "params must be an object"}
        try:
            timeout = float(body.get("timeout", 30.0))
        except (TypeError, ValueError):
            timeout = 30.0
        user_info = request.state.user_info or {}
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        # 会话归属校验（远端节点侧会再校验一次，这里先给出明确错误）
        allowed, reason = daemon_capability_manager.check_session_access(
            session_id, user_id, is_admin
        )
        if not allowed:
            return {"success": False, "error": reason}
        try:
            result = await daemon_capability_manager.call_capability(
                session_id,
                name,
                params=params,
                timeout=timeout,
                user_id=user_id,
                is_admin=is_admin,
            )
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {
            "success": True,
            "result": {
                "success": bool(result.get("success")),
                "data": result.get("data"),
                "error": result.get("error") or "",
            },
        }

    @app.post("/api/ocr", dependencies=[Depends(verify_token)])
    async def api_ocr(request: Request) -> Dict[str, Any]:
        """OCR 文字识别接口：把 base64 图片交给网关侧的 OCR 工具识别为纯文本。

        请求体：
            {
              "image_base64": str,   # 必填，图片内容的 base64（可含 data URL 前缀）
              "filename": str,       # 可选，用于推断扩展名，默认 "image.png"
              "backend": str,        # 可选，auto/tesseract/rapidocr/paddleocr/easyocr/vision
              "lang": str,           # 可选，默认 "eng"；tesseract 可传 "chi_sim+eng"
              "psm": int,            # 可选，tesseract 页面分割模式
              "detail": bool         # 可选，是否返回逐行/坐标信息
            }

        返回：{"success": bool, "text": str, "backend": str, "lines": list, "error": str}

        设计说明：
        - 只接受 base64 图片内容，**不接受本地路径/URL**：网关与调用方（如 daemon）
          通常不在同一台机器，路径在网关侧无意义；URL 则由调用方自行下载后转 base64。
        - 复用项目既有 OcrTool（不修改其代码），故其多后端与优雅降级能力一并继承。
        - OcrTool.execute 是同步阻塞的（可能跑 tesseract CLI 或调模型），
          这里用 asyncio.to_thread 放到线程池，避免阻塞事件循环。
        """
        import base64
        import tempfile

        try:
            body = await request.json()
        except Exception:
            return {"success": False, "error": "invalid json body"}

        image_base64 = body.get("image_base64")
        if not image_base64 or not isinstance(image_base64, str):
            return {"success": False, "error": "image_base64 is required"}

        # 兼容 data URL 前缀（如 "data:image/png;base64,xxxx"）
        if image_base64.startswith("data:") and "," in image_base64:
            image_base64 = image_base64.split(",", 1)[1]

        # 图片大小上限：与 OCR 工具保持一致（CONTENT_CONFIG.max_image_size，默认 20 MiB）
        try:
            from jarvis.jarvis_platform.content_types import CONTENT_CONFIG

            raw_max = CONTENT_CONFIG.get("max_image_size", 20 * 1024 * 1024)
            max_size = raw_max if isinstance(raw_max, int) else 20 * 1024 * 1024
        except Exception:
            max_size = 20 * 1024 * 1024

        try:
            raw = base64.b64decode(image_base64, validate=False)
        except Exception as exc:
            return {"success": False, "error": f"image_base64 解码失败: {exc}"}

        if len(raw) > max_size:
            return {
                "success": False,
                "error": (
                    f"图片过大：{len(raw)} 字节，超过上限 {max_size} 字节"
                    f"（约 {max_size // (1024 * 1024)} MiB）"
                ),
            }

        # 推断扩展名（白名单校验，非白名单回退 .png）
        from jarvis.jarvis_tools.ocr import _SUPPORTED_EXTS

        filename = str(body.get("filename") or "image.png").strip()
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in _SUPPORTED_EXTS:
            ext = "png"

        backend = str(body.get("backend") or "auto").strip().lower() or "auto"
        lang = str(body.get("lang") or "eng").strip() or "eng"
        psm = body.get("psm")
        detail = bool(body.get("detail", False))

        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="jarvis_gw_ocr_", suffix=f".{ext}")
            with os.fdopen(fd, "wb") as f:
                f.write(raw)

            from jarvis.jarvis_tools.ocr import OcrTool

            tool = OcrTool()
            args: Dict[str, Any] = {
                "image": tmp_path,
                "backend": backend,
                "lang": lang,
                "detail": detail,
            }
            if psm is not None:
                args["psm"] = psm

            # OcrTool.execute 同步阻塞，放线程池执行，避免卡住事件循环
            result = await asyncio.to_thread(tool.execute, args)

            if not result.get("success"):
                return {
                    "success": False,
                    "error": result.get("stderr") or "OCR 识别失败",
                }
            return {
                "success": True,
                "text": result.get("text", ""),
                "backend": result.get("backend", backend),
                "lines": result.get("lines", []),
                "error": "",
            }
        except Exception as exc:
            return {"success": False, "error": f"OCR 执行异常: {exc}"}
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    @app.post("/api/browser-ext/scripts/save", dependencies=[Depends(verify_token)])
    async def api_browser_ext_script_save(request: Request) -> Dict[str, Any]:
        """把脚本源码保存到网关数据目录下的 browser_scripts/。

        请求体：{"name": str, "content": str}
        同名脚本会被覆盖。用于让 Agent 把扩展里的脚本落盘，
        避免在对话中传输大段脚本原文。
        """
        from jarvis.jarvis_web_gateway.script_store import (
            ScriptStoreError,
            save_script,
        )

        try:
            body = await request.json()
        except Exception:
            return {"success": False, "error": "invalid json body"}
        name = body.get("name")
        content = body.get("content")
        try:
            result = await asyncio.to_thread(save_script, name, content)
        except ScriptStoreError as exc:
            return {"success": False, "error": str(exc)}
        except Exception as exc:
            return {"success": False, "error": f"failed to save script: {exc}"}
        return {"success": True, **result}

    @app.get("/api/browser-ext/scripts/load", dependencies=[Depends(verify_token)])
    async def api_browser_ext_script_load(request: Request) -> Dict[str, Any]:
        """从网关数据目录读取脚本源码。

        query 参数：name（脚本名，可带 .js 后缀）
        """
        from jarvis.jarvis_web_gateway.script_store import (
            ScriptStoreError,
            load_script,
        )

        name = request.query_params.get("name") or ""
        try:
            result = await asyncio.to_thread(load_script, name)
        except ScriptStoreError as exc:
            return {"success": False, "error": str(exc)}
        except Exception as exc:
            return {"success": False, "error": f"failed to load script: {exc}"}
        return {"success": True, **result}

    @app.get("/api/browser-ext/scripts/list", dependencies=[Depends(verify_token)])
    async def api_browser_ext_script_list() -> Dict[str, Any]:
        """列出网关数据目录下已保存的脚本（不含源码，避免响应过大）。"""
        from jarvis.jarvis_web_gateway.script_store import list_scripts

        try:
            scripts = await asyncio.to_thread(list_scripts)
        except Exception as exc:
            return {"success": False, "error": f"failed to list scripts: {exc}"}
        return {"success": True, "scripts": scripts}

    @app.get("/api/browser-ext/scripts/installed", dependencies=[Depends(verify_token)])
    async def api_browser_ext_scripts_installed(request: Request) -> Dict[str, Any]:
        """列出每个在线浏览器扩展会话已安装的自定义脚本（类油猴脚本）元数据。

        对每个在线会话实时调用 ``script.list``，返回
        ``[{session_id, name, scripts:[{id,name,description,match,version,enabled,
        installed_at,updated_at,source_size}]}]``。
        非管理员只能看到属于自己（token 对应 user_id）的会话。
        单个会话查询失败不阻断整体，失败会话的 scripts 置为空并附 error。
        """
        user_info = request.state.user_info or {}
        current_user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        if is_admin or current_user_id in (None, "system"):
            user_id = None
        else:
            user_id = current_user_id
        sessions = browser_extension_manager.list_sessions(user_id=user_id)
        result = []
        for s in sessions:
            session_id = s.get("session_id")
            if not session_id:
                continue
            entry: Dict[str, Any] = {
                "session_id": session_id,
                "name": s.get("name") or "",
                "scripts": [],
            }
            try:
                resp = await browser_extension_manager.send_command(
                    session_id,
                    "script.list",
                    {},
                    timeout=5.0,
                    user_id=current_user_id,
                    is_admin=is_admin,
                )
                # 扩展侧 script.list 返回 {success, scripts:[...]} 或 {scripts:[...]}
                scripts = (resp or {}).get("scripts")
                if not isinstance(scripts, list):
                    scripts = []
                entry["scripts"] = scripts
            except Exception as exc:
                entry["error"] = str(exc)
            result.append(entry)
        return {"success": True, "sessions": result}

    @app.get("/api/browser-ext/download", dependencies=[Depends(verify_token)])
    async def api_browser_ext_download() -> Response:
        """动态打包浏览器扩展源码并作为 zip 附件下载。

        扩展源码位于仓库根目录 browser_extension/，此处按需打包，
        保证下载到的扩展版本与当前网关版本一致。
        """
        extension_dir = resolve_browser_extension_dir()
        if not extension_dir:
            return Response(
                content=json.dumps(
                    {"success": False, "error": "browser extension not found"}
                ),
                media_type="application/json",
                status_code=404,
            )
        try:
            # 打包为 CPU 密集型操作，放入线程池避免阻塞事件循环
            payload = await asyncio.to_thread(
                build_browser_extension_zip, extension_dir
            )
        except Exception as exc:
            return Response(
                content=json.dumps({"success": False, "error": str(exc)}),
                media_type="application/json",
                status_code=500,
            )
        version = read_browser_extension_version(extension_dir)
        filename = f"jarvis-browser-bridge-{version}.zip"
        return Response(
            content=payload,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(payload)),
            },
        )

    @app.get("/api/browser-ext/version", dependencies=[Depends(verify_token)])
    async def api_browser_ext_version() -> Dict[str, Any]:
        """返回网关打包的扩展最新版本与在线扩展版本，供前端检测更新。"""
        extension_dir = resolve_browser_extension_dir()
        latest_version = (
            read_browser_extension_version(extension_dir) if extension_dir else None
        )
        sessions = [
            {
                "session_id": s.get("session_id"),
                "extension_version": s.get("extension_version"),
            }
            for s in browser_extension_manager.list_sessions()
        ]
        return {
            "success": True,
            "latest_version": latest_version,
            "sessions": sessions,
        }

    @app.get("/api/chat/room-members", dependencies=[Depends(verify_token)])
    async def api_chat_get_room_members(request: Request) -> Dict[str, Any]:
        """获取聊天室成员列表。"""
        room_id = request.query_params.get("room_id", "")
        if not room_id:
            return {"success": False, "error": "room_id is required"}
        members = manager._chat_manager.get_room_members(room_id)
        return {"success": True, "room_id": room_id, "members": members}

    @app.post("/api/chat/send-room-message", dependencies=[Depends(verify_token)])
    async def api_chat_send_room_message(request: Request) -> Dict[str, Any]:
        """发送聊天室消息（Agent调用，以owner身份）。"""
        body = await request.json()
        room_id = body.get("room_id", "")
        content = body.get("content", "")
        sender_name = body.get("sender_name", "Agent")
        if not room_id or not content:
            return {"success": False, "error": "room_id and content are required"}
        # 据agent_id查owner的display_name
        agent_id = body.get("agent_id", "")
        owner_display_name = None
        if agent_id:
            agent_info = agent_manager.get_agent(agent_id)
            if agent_info and agent_info.owner_id:
                user_data = user_manager.get_user(agent_info.owner_id)
                if user_data:
                    owner_display_name = user_data.get("display_name") or user_data.get(
                        "username"
                    )
        if owner_display_name:
            sender_name = owner_display_name
        # 构造消息并广播
        msg = {
            "type": "chat_message",
            "payload": {
                "room_id": room_id,
                "client_id": "agent",
                "sender_name": sender_name,
                "sender_display_name": sender_name,
                "content": content,
                "timestamp": time.time(),
            },
        }
        await manager._chat_manager.broadcast_to_room(room_id, msg)
        return {"success": True}

    @app.post("/api/chat/send-private-message", dependencies=[Depends(verify_token)])
    async def api_chat_send_private_message(request: Request) -> Dict[str, Any]:
        """发送私聊消息（Agent调用，以owner身份）。"""
        body = await request.json()
        receiver_id = body.get("receiver_id", "")
        content = body.get("content", "")
        sender_name = body.get("sender_name", "Agent")
        if not receiver_id or not content:
            return {"success": False, "error": "receiver_id and content are required"}
        # 据agent_id查owner的display_name与owner_id
        agent_id = body.get("agent_id", "")
        owner_id = None
        owner_display_name = None
        if agent_id:
            agent_info = agent_manager.get_agent(agent_id)
            if agent_info and agent_info.owner_id:
                owner_id = agent_info.owner_id
                user_data = user_manager.get_user(owner_id)
                if user_data:
                    owner_display_name = user_data.get("display_name") or user_data.get(
                        "username"
                    )
        if owner_display_name:
            sender_name = owner_display_name
        # 查找owner的在线client作为sender
        owner_client = None
        if owner_id:
            for cid, info in manager._chat_manager._chat_clients.items():
                if info.get("user_id") == owner_id:
                    owner_client = cid
                    break
        sender_id = owner_client or "agent"
        # 若sender未注册，先注册临时client
        if sender_id not in manager._chat_manager._chat_clients:
            # 临时注册以支持send_private
            temp_ws = None  # 无实际WebSocket连接
            manager._chat_manager._chat_clients[sender_id] = {
                "name": sender_name,
                "display_name": sender_name,
                "connection_id": "agent_temp",
                "websocket": temp_ws,
                "registered_at": time.time(),
                "user_id": owner_id or "agent",
            }
        result = await manager._chat_manager.send_private(
            sender_id, receiver_id, content
        )
        return result

    # 权限检查依赖
    def require_permission(resource: str, action: str):
        """创建需要特定权限的FastAPI依赖。"""
        from fastapi import HTTPException

        def check_perm(request: Request) -> Dict[str, Any]:
            user_info = verify_token(request)
            user_id = user_info.get("user_id", "")
            if user_id == "system":
                return user_info
            has_perm = permission_manager.check_permission(
                user_id, f"{resource}:{action}"
            )
            if not has_perm:
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "PERMISSION_DENIED",
                        "message": f"Permission denied: {resource}:{action}",
                    },
                )
            return user_info

        return Depends(check_perm)

    @app.get("/api/users/brief", dependencies=[Depends(verify_token)])
    async def api_list_users_brief(
        request: Request, search: str = ""
    ) -> Dict[str, Any]:
        """列出用户简要信息（仅需登录，用于ACL选择等场景）。"""
        users = user_manager.list_users(search=search or None, limit=100)
        brief = [
            {
                "user_id": u.get("user_id"),
                "username": u.get("username"),
                "display_name": u.get("display_name", u.get("username")),
                "is_admin": u.get("is_admin", False),
            }
            for u in users
        ]
        return {"success": True, "data": {"users": brief}}

    @app.get("/api/users", dependencies=[Depends(verify_token)])
    async def api_list_users(
        request: Request, search: str = "", offset: int = 0, limit: int = 50
    ) -> Dict[str, Any]:
        """列出用户（需要admin:users权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:users"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:users",
                },
            )
        users = user_manager.list_users(
            search=search or None, offset=offset, limit=limit
        )
        return {"success": True, "data": {"users": users}}

    @app.post("/api/users", dependencies=[Depends(verify_token)])
    async def api_create_user(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """创建用户（需要admin:users权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:users"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:users",
                },
            )
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", "")).strip()
        display_name = str(body.get("display_name", "")).strip() or None
        is_admin = bool(body.get("is_admin", False))
        if not username or not password:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_INPUT",
                    "message": "username and password are required",
                },
            }
        try:
            user = user_manager.create_user(
                username, password, display_name=display_name, is_admin=is_admin
            )
            permission_manager.invalidate_cache(user["user_id"])
            return {"success": True, "data": {"user": user}}
        except ValueError as e:
            return {
                "success": False,
                "error": {"code": "VALIDATION_ERROR", "message": str(e)},
            }

    @app.get("/api/users/{user_id}", dependencies=[Depends(verify_token)])
    async def api_get_user(request: Request, user_id: str) -> Dict[str, Any]:
        """获取用户详情（只能查看自己，或admin:users权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        is_self = user_info.get("user_id") == user_id
        if (
            not is_self
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:users"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:users",
                },
            )
        user = user_manager.get_user(user_id)
        if not user:
            return {
                "success": False,
                "error": {"code": "NOT_FOUND", "message": "User not found"},
            }
        return {"success": True, "data": {"user": user}}

    @app.put("/api/users/{user_id}", dependencies=[Depends(verify_token)])
    async def api_update_user(
        request: Request, user_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """更新用户信息（需要admin:users权限，或更新自己）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        is_self = user_info.get("user_id") == user_id
        if (
            not is_self
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:users"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:users",
                },
            )
        try:
            user = user_manager.update_user(user_id, **body)
            if user:
                permission_manager.invalidate_cache(user_id)
                return {"success": True, "data": {"user": user}}
            return {
                "success": False,
                "error": {"code": "NOT_FOUND", "message": "User not found"},
            }
        except ValueError as e:
            return {
                "success": False,
                "error": {"code": "VALIDATION_ERROR", "message": str(e)},
            }

    @app.delete("/api/users/{user_id}", dependencies=[Depends(verify_token)])
    async def api_delete_user(request: Request, user_id: str) -> Dict[str, Any]:
        """删除用户（需要admin:users权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:users"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:users",
                },
            )
        success = user_manager.delete_user(user_id)
        if success:
            permission_manager.invalidate_cache(user_id)
            return {"success": True, "data": {"message": "User deleted"}}
        return {
            "success": False,
            "error": {
                "code": "NOT_FOUND",
                "message": "User not found or cannot be deleted",
            },
        }

    @app.post(
        "/api/users/{user_id}/reset-password", dependencies=[Depends(verify_token)]
    )
    async def api_reset_password(
        request: Request, user_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """重置用户密码（需要admin:users权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:users"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:users",
                },
            )
        new_password = str(body.get("new_password", "")).strip()
        if not new_password:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_INPUT",
                    "message": "new_password is required",
                },
            }
        success = user_manager.reset_password(user_id, new_password)
        if success:
            return {"success": True, "data": {"message": "Password reset successfully"}}
        return {
            "success": False,
            "error": {"code": "NOT_FOUND", "message": "User not found"},
        }

    @app.post(
        "/api/users/{user_id}/change-password", dependencies=[Depends(verify_token)]
    )
    async def api_change_password(
        request: Request, user_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """修改密码（只能修改自己）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get("user_id") != user_id:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Can only change own password",
                },
            )
        old_password = str(body.get("old_password", "")).strip()
        new_password = str(body.get("new_password", "")).strip()
        if not new_password:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_INPUT",
                    "message": "new_password is required",
                },
            }
        # 首次登录强制改密（初始随机密码）时，用户可能不知道旧密码，无需提供
        user = user_manager.get_user(user_id)
        must_change = bool(user and user.get("must_change_password"))
        if not must_change and not old_password:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_INPUT",
                    "message": "old_password and new_password are required",
                },
            }
        success = user_manager.change_password(user_id, old_password, new_password)
        if success:
            return {
                "success": True,
                "data": {"message": "Password changed successfully"},
            }
        return {
            "success": False,
            "error": {"code": "AUTH_FAILED", "message": "Old password is incorrect"},
        }

    # ==================== 权限管理 API ====================

    @app.get("/api/permissions/user/{user_id}", dependencies=[Depends(verify_token)])
    async def api_get_user_permissions(
        request: Request, user_id: str
    ) -> Dict[str, Any]:
        """获取用户权限。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if (
            user_info.get("user_id") != "system"
            and user_info.get("user_id") != user_id
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:permissions"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={"code": "PERMISSION_DENIED", "message": "Permission denied"},
            )
        perms = permission_manager.get_user_permissions(user_id)
        return {"success": True, "data": {"permissions": perms}}

    @app.get(
        "/api/permissions/user/{user_id}/groups", dependencies=[Depends(verify_token)]
    )
    async def api_get_user_groups(request: Request, user_id: str) -> Dict[str, Any]:
        """获取用户所属组。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if (
            user_info.get("user_id") != "system"
            and user_info.get("user_id") != user_id
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:permissions"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={"code": "PERMISSION_DENIED", "message": "Permission denied"},
            )
        groups = permission_manager.get_user_groups(user_id)
        return {"success": True, "data": {"groups": groups}}

    @app.put(
        "/api/permissions/user/{user_id}/groups", dependencies=[Depends(verify_token)]
    )
    async def api_set_user_groups(
        request: Request, user_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """设置用户所属组（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        group_ids = body.get("group_ids", [])
        permission_manager.set_user_groups(user_id, group_ids)
        permission_manager.invalidate_cache(user_id)
        return {"success": True, "data": {"message": "User groups updated"}}

    @app.get(
        "/api/permissions/user/{user_id}/accessible-nodes",
        dependencies=[Depends(verify_token)],
    )
    async def api_get_user_accessible_nodes(
        request: Request, user_id: str
    ) -> Dict[str, Any]:
        """获取用户可访问的节点列表。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if (
            user_info.get("user_id") != "system"
            and user_info.get("user_id") != user_id
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:permissions"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={"code": "PERMISSION_DENIED", "message": "Permission denied"},
            )
        nodes = permission_manager.get_user_accessible_nodes(user_id)
        return {"success": True, "data": {"accessible_nodes": nodes}}

    @app.get(
        "/api/permissions/user/{user_id}/overrides",
        dependencies=[Depends(verify_token)],
    )
    async def api_get_user_overrides(request: Request, user_id: str) -> Dict[str, Any]:
        """获取用户权限覆盖。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if (
            user_info.get("user_id") != "system"
            and user_info.get("user_id") != user_id
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:permissions"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={"code": "PERMISSION_DENIED", "message": "Permission denied"},
            )
        overrides = permission_manager.get_user_overrides(user_id)
        return {"success": True, "data": {"overrides": overrides}}

    @app.put(
        "/api/permissions/user/{user_id}/overrides",
        dependencies=[Depends(verify_token)],
    )
    async def api_set_user_overrides(
        request: Request, user_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """设置用户权限覆盖（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        overrides = body.get("overrides", {})
        permission_manager.set_user_overrides(user_id, overrides)
        permission_manager.invalidate_cache(user_id)
        return {"success": True, "data": {"message": "User overrides updated"}}

    # ==================== 组管理 API ====================

    @app.get("/api/permissions/schema", dependencies=[Depends(verify_token)])
    async def api_permission_schema(request: Request) -> Dict[str, Any]:
        """获取可用权限清单（资源 → 动作列表），供权限组配置界面动态渲染。"""
        schema = permission_manager.get_permission_schema()
        return {"success": True, "data": {"schema": schema}}

    @app.get("/api/permissions/groups", dependencies=[Depends(verify_token)])
    async def api_list_groups(request: Request) -> Dict[str, Any]:
        """列出所有权限组。"""
        groups = permission_manager.list_groups()
        return {"success": True, "data": {"groups": groups}}

    @app.get("/api/permissions/groups/{group_id}", dependencies=[Depends(verify_token)])
    async def api_get_group(request: Request, group_id: str) -> Dict[str, Any]:
        """获取权限组详情。"""
        group = permission_manager.get_group(group_id)
        if not group:
            return {
                "success": False,
                "error": {"code": "NOT_FOUND", "message": "Group not found"},
            }
        return {"success": True, "data": {"group": group}}

    @app.post("/api/permissions/groups", dependencies=[Depends(verify_token)])
    async def api_create_group(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """创建权限组（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        name = str(body.get("name", "")).strip()
        description = str(body.get("description", "")).strip() or None
        if not name:
            return {
                "success": False,
                "error": {"code": "INVALID_INPUT", "message": "name is required"},
            }
        try:
            group = permission_manager.create_group(
                name, display_name=name, description=description or ""
            )
            return {"success": True, "data": {"group": group}}
        except ValueError as e:
            return {
                "success": False,
                "error": {"code": "VALIDATION_ERROR", "message": str(e)},
            }

    @app.put("/api/permissions/groups/{group_id}", dependencies=[Depends(verify_token)])
    async def api_update_group(
        request: Request, group_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """更新权限组（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        try:
            group = permission_manager.update_group(group_id, **body)
            if group:
                return {"success": True, "data": {"group": group}}
            return {
                "success": False,
                "error": {"code": "NOT_FOUND", "message": "Group not found"},
            }
        except ValueError as e:
            return {
                "success": False,
                "error": {"code": "VALIDATION_ERROR", "message": str(e)},
            }

    @app.delete(
        "/api/permissions/groups/{group_id}", dependencies=[Depends(verify_token)]
    )
    async def api_delete_group(request: Request, group_id: str) -> Dict[str, Any]:
        """删除权限组（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        success = permission_manager.delete_group(group_id)
        if success:
            return {"success": True, "data": {"message": "Group deleted"}}
        return {
            "success": False,
            "error": {
                "code": "NOT_FOUND",
                "message": "Group not found or cannot be deleted",
            },
        }

    @app.get(
        "/api/permissions/groups/{group_id}/permissions",
        dependencies=[Depends(verify_token)],
    )
    async def api_get_group_permissions(
        request: Request, group_id: str
    ) -> Dict[str, Any]:
        """获取组权限（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        perms = permission_manager.get_group_permissions(group_id)
        return {"success": True, "data": {"permissions": perms}}

    @app.put(
        "/api/permissions/groups/{group_id}/permissions",
        dependencies=[Depends(verify_token)],
    )
    async def api_set_group_permissions(
        request: Request, group_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """设置组权限（需要admin:permissions权限）。"""
        from fastapi import HTTPException

        user_info = request.state.user_info
        if user_info.get(
            "user_id"
        ) != "system" and not permission_manager.check_permission(
            user_info["user_id"], "admin:permissions"
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:permissions",
                },
            )
        permissions = body.get("permissions", {})
        permission_manager.set_group_permissions(group_id, permissions)
        permission_manager.invalidate_cache()
        return {"success": True, "data": {"message": "Group permissions updated"}}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await manager.handle(websocket)

    @app.websocket("/api/node/master/ws")
    async def master_websocket_endpoint(websocket: WebSocket) -> None:
        await manager.handle(websocket)

    @app.websocket("/ws/node")
    async def node_websocket_endpoint(websocket: WebSocket) -> None:
        if not node_config.is_master:
            await websocket.accept()
            await _send_error(
                websocket, "UNSUPPORTED", "child mode does not accept node connections"
            )
            await websocket.close(code=4404)
            return
        await node_connection_manager.handle_node_websocket(websocket)

    # ------------------------------------------------------------------
    # LSP 语言服务器桥接（配置来自 ~/.jarvis/config.yaml 的 lsp.languages 段）
    # ------------------------------------------------------------------
    from jarvis.jarvis_web_gateway.lsp_bridge import (
        LspProcessPool,
        resolve_workspace_root,
    )
    from jarvis.jarvis_web_gateway.lsp_registry import (
        get_lsp_server_spec,
        load_lsp_server_specs,
    )

    lsp_process_pool = LspProcessPool()
    # 供 lifespan 在应用退出时回收子进程。注意：本应用使用自定义 lifespan，
    # 此时 add_event_handler("shutdown", ...) 不会被调用，必须显式接入。
    app.state.lsp_process_pool = lsp_process_pool

    @app.get("/api/lsp/servers", dependencies=[Depends(verify_token)])
    async def list_lsp_servers() -> Dict[str, Any]:
        """列出全部已注册的 LSP 语言服务器清单。

        只暴露前端需要的字段，不返回 command / args / 环境变量等敏感信息。
        """
        specs = load_lsp_server_specs()
        return {
            "success": True,
            "servers": [
                {
                    "id": spec.get("id"),
                    "monacoLanguage": spec.get("monacoLanguage"),
                    "extensions": spec.get("extensions", []),
                    "installHint": spec.get("installHint", ""),
                    "source": spec.get("_source", ""),
                }
                for spec in sorted(specs.values(), key=lambda s: s.get("id", ""))
            ],
        }

    @app.websocket("/api/lsp/{server_id}")
    async def lsp_websocket_endpoint(websocket: WebSocket, server_id: str) -> None:
        """WebSocket ↔ 语言服务器子进程 stdio 的通用 JSON-RPC 桥接。

        对语言完全无感知：命令来自清单，消息纯转发。
        查询参数：``root``（可选）workspace 根目录。
        """
        # 鉴权（复用既有 WS 鉴权模式）
        auth_payload = _extract_auth_from_headers(websocket)
        if auth_payload is not None:
            authorized, reason = gateway._check_auth(auth_payload)
        else:
            authorized = False
            reason = "Authentication required"
        if not authorized:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(websocket, "AUTH_FAILED", reason or "Invalid token")
            await websocket.close(code=4401, reason="Unauthorized")
            return

        # 校验 server_id
        spec = get_lsp_server_spec(server_id)
        if spec is None:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(
                websocket, "UNKNOWN_SERVER", f"unknown lsp server id: {server_id}"
            )
            await websocket.close(code=4404, reason="Unknown server")
            return

        raw_root = websocket.query_params.get("root")
        workspace_root = resolve_workspace_root(raw_root, spec)

        try:
            proc = await lsp_process_pool.get_or_create(server_id, workspace_root)
        except Exception as e:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(websocket, "SERVER_START_FAILED", str(e))
            await websocket.close(code=4400, reason="Server start failed")
            return

        await websocket.accept(subprotocol="jarvis-ws")

        async def _send_to_ws(message: Dict[str, Any]) -> None:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))

        lsp_process_pool.subscribe(proc, _send_to_ws)

        try:
            while True:
                text = await websocket.receive_text()
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning(
                        "[lsp_bridge] 收到非 JSON 的 WS 消息，已忽略 (server_id=%s)",
                        server_id,
                    )
                    continue
                if not isinstance(message, dict):
                    continue
                try:
                    await lsp_process_pool.send(proc, message)
                except RuntimeError as e:
                    await _send_error(websocket, "SERVER_GONE", str(e))
                    break
        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.warning("[lsp_bridge] WS 桥接异常 (server_id=%s): %s", server_id, e)
        finally:
            lsp_process_pool.unsubscribe(proc)

    # ------------------------------------------------------------------
    # ACP（Agent Client Protocol）桥接：网关作为 ACP client 驱动外部 ACP agent
    # ------------------------------------------------------------------
    from jarvis.jarvis_web_gateway.acp_bridge import AcpSessionManager

    acp_manager = AcpSessionManager.instance()
    # 供 lifespan 在应用退出时回收 ACP 子进程（自定义 lifespan 下需显式接入）
    app.state.acp_session_manager = acp_manager

    def _acp_user_from_request(request: Request) -> Dict[str, Any]:
        """取当前请求的用户信息（verify_token 已写入 request.state.user_info）。"""
        return getattr(request.state, "user_info", None) or {}

    def _acp_require_session(
        request: Request, session_id: str, need: str = "interact"
    ) -> Any:
        """取 ACP 会话并校验访问权限（NotFound -> 404，无权限 -> 403）。"""
        from fastapi import HTTPException

        user_info = _acp_user_from_request(request)
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        session = acp_manager.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "NOT_FOUND", "message": "ACP session not found"},
            )
        if not acp_manager.check_access(session, user_id, is_admin, need=need):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": f"No {need} access to this ACP session",
                },
            )
        return session

    @app.get("/api/acp/agent-types", dependencies=[Depends(verify_token)])
    async def api_acp_list_agent_types() -> Dict[str, Any]:
        """列出可作为 ACP agent 启动的 agent_types（来自 AgentTypeRegistry）。"""
        from jarvis.jarvis_web_gateway.agent_types import AgentTypeRegistry

        return {
            "success": True,
            "agent_types": AgentTypeRegistry.instance().list_agent_types(),
        }

    @app.get("/api/acp/sessions", dependencies=[Depends(verify_token)])
    async def api_acp_list_sessions(request: Request) -> Dict[str, Any]:
        """列出当前用户可读的 ACP 会话。"""
        user_info = _acp_user_from_request(request)
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        sessions = []
        for item in acp_manager.list_sessions():
            session = acp_manager.get(item["session_id"])
            if session is None:
                continue
            if acp_manager.check_access(session, user_id, is_admin, need="read"):
                sessions.append(item)
        return {"success": True, "sessions": sessions}

    @app.post("/api/acp/sessions", dependencies=[Depends(verify_token)])
    async def api_acp_create_session(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """创建 ACP 会话。

        请求体：``{"agent_type": str, "working_dir": str, "access_acl": {...}}``
        """
        user_info = _acp_user_from_request(request)
        user_id = user_info.get("user_id")
        agent_type = str(body.get("agent_type") or "").strip()
        working_dir = str(body.get("working_dir") or "").strip()
        if not agent_type:
            return {"success": False, "error": "agent_type is required"}
        if not working_dir:
            return {"success": False, "error": "working_dir is required"}
        access_acl = body.get("access_acl") or {}
        if not isinstance(access_acl, dict):
            return {"success": False, "error": "access_acl must be an object"}
        mcp_servers = body.get("mcp_servers") or []
        if not isinstance(mcp_servers, list):
            return {"success": False, "error": "mcp_servers must be a list"}
        try:
            session = await acp_manager.create_session(
                agent_type=agent_type,
                working_dir=working_dir,
                owner_id=user_id,
                access_acl=access_acl,
                mcp_servers=mcp_servers,
            )
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "session": session.to_dict()}

    @app.post("/api/acp/sessions/{session_id}/prompt", dependencies=[Depends(verify_token)])
    async def api_acp_prompt(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """向 ACP 会话发送一条文本提示并等待完成。

        请求体：``{"text": str}``
        """
        from fastapi import HTTPException

        user_info = _acp_user_from_request(request)
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        session = acp_manager.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "NOT_FOUND", "message": "ACP session not found"},
            )
        if not acp_manager.check_access(session, user_id, is_admin, need="interact"):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "No interact access to this ACP session",
                },
            )
        text = str(body.get("text") or "")
        if not text.strip():
            return {"success": False, "error": "text is required"}
        try:
            result = await acp_manager.prompt(session, text)
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "result": result}

    @app.post("/api/acp/sessions/{session_id}/cancel", dependencies=[Depends(verify_token)])
    async def api_acp_cancel(request: Request, session_id: str) -> Dict[str, Any]:
        """取消 ACP 会话当前进行中的 prompt。"""
        from fastapi import HTTPException

        user_info = _acp_user_from_request(request)
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        session = acp_manager.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "NOT_FOUND", "message": "ACP session not found"},
            )
        if not acp_manager.check_access(session, user_id, is_admin, need="interact"):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "No interact access to this ACP session",
                },
            )
        await acp_manager.cancel(session)
        return {"success": True}

    @app.delete("/api/acp/sessions/{session_id}", dependencies=[Depends(verify_token)])
    async def api_acp_close_session(
        request: Request, session_id: str
    ) -> Dict[str, Any]:
        """关闭 ACP 会话（仅 owner/admin 可关闭）。"""
        from fastapi import HTTPException

        user_info = _acp_user_from_request(request)
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        session = acp_manager.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "NOT_FOUND", "message": "ACP session not found"},
            )
        if not (
            is_admin
            or not user_id
            or user_id == "system"
            or session.owner_id == user_id
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Only owner or admin can close this ACP session",
                },
            )
        await acp_manager.close_session(session_id)
        return {"success": True}

    # --- ACP 会话级能力路由（mode / config / title / fork / load / ...） ---

    async def _acp_call(session: Any, coro: Any) -> Dict[str, Any]:
        """执行一个 ACP 会话级调用并统一包装返回值/异常。"""
        try:
            result = await coro
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "result": result}

    @app.post("/api/acp/sessions/{session_id}/mode", dependencies=[Depends(verify_token)])
    async def api_acp_set_mode(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """切换会话模式（session/set_mode）。请求体：``{"mode_id": str}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        mode_id = str(body.get("mode_id") or "").strip()
        if not mode_id:
            return {"success": False, "error": "mode_id is required"}
        return await _acp_call(
            session, acp_manager.set_session_mode(session, mode_id)
        )

    @app.post("/api/acp/sessions/{session_id}/config", dependencies=[Depends(verify_token)])
    async def api_acp_set_config_option(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """设置会话配置项（session/set_config_option）。

        请求体：``{"config_id": str, "value": str|bool}``。
        """
        session = _acp_require_session(request, session_id, need="interact")
        config_id = str(body.get("config_id") or "").strip()
        if not config_id:
            return {"success": False, "error": "config_id is required"}
        if "value" not in body:
            return {"success": False, "error": "value is required"}
        return await _acp_call(
            session,
            acp_manager.set_config_option(session, config_id, body.get("value")),
        )

    @app.post("/api/acp/sessions/{session_id}/title", dependencies=[Depends(verify_token)])
    async def api_acp_set_title(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """设置会话标题（session/set_title）。请求体：``{"title": str}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        title = str(body.get("title") or "").strip()
        if not title:
            return {"success": False, "error": "title is required"}
        return await _acp_call(session, acp_manager.set_session_title(session, title))

    @app.get("/api/acp/sessions/{session_id}/status", dependencies=[Depends(verify_token)])
    async def api_acp_session_status(
        request: Request, session_id: str
    ) -> Dict[str, Any]:
        """查询会话状态（session/status）。"""
        session = _acp_require_session(request, session_id, need="read")
        return await _acp_call(session, acp_manager.session_status(session))

    @app.get("/api/acp/sessions/{session_id}/options", dependencies=[Depends(verify_token)])
    async def api_acp_session_options(
        request: Request, session_id: str
    ) -> Dict[str, Any]:
        """查询会话可用模式与配置项（session/options）。"""
        session = _acp_require_session(request, session_id, need="read")
        return await _acp_call(session, acp_manager.session_options(session))

    @app.post("/api/acp/sessions/{session_id}/fork", dependencies=[Depends(verify_token)])
    async def api_acp_fork_session(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """fork 当前会话（session/fork）。请求体：``{"cwd"?, "cursor_id"?}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        return await _acp_call(
            session,
            acp_manager.fork_session(
                session,
                cwd=body.get("cwd") or None,
                cursor_id=body.get("cursor_id") or None,
            ),
        )

    @app.post("/api/acp/sessions/{session_id}/load", dependencies=[Depends(verify_token)])
    async def api_acp_load_session(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """加载指定 ACP 会话（session/load）。请求体：``{"acp_session_id": str, "cwd"?}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        acp_session_id = str(body.get("acp_session_id") or "").strip()
        if not acp_session_id:
            return {"success": False, "error": "acp_session_id is required"}
        return await _acp_call(
            session,
            acp_manager.load_session(
                session, acp_session_id, cwd=body.get("cwd") or None
            ),
        )

    @app.post("/api/acp/sessions/{session_id}/resume", dependencies=[Depends(verify_token)])
    async def api_acp_resume_session(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """恢复指定 ACP 会话（session/resume）。请求体：``{"acp_session_id": str, "cwd"?}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        acp_session_id = str(body.get("acp_session_id") or "").strip()
        if not acp_session_id:
            return {"success": False, "error": "acp_session_id is required"}
        return await _acp_call(
            session,
            acp_manager.resume_session(
                session, acp_session_id, cwd=body.get("cwd") or None
            ),
        )

    @app.get("/api/acp/sessions/{session_id}/agent-sessions", dependencies=[Depends(verify_token)])
    async def api_acp_list_agent_sessions(
        request: Request,
        session_id: str,
        cwd: Optional[str] = None,
        cursor: Optional[str] = None,
        archived: Optional[str] = None,
    ) -> Dict[str, Any]:
        """列出 agent 侧会话（session/list）。"""
        session = _acp_require_session(request, session_id, need="read")
        return await _acp_call(
            session,
            acp_manager.list_agent_sessions(
                session, cwd=cwd, cursor=cursor, archived=archived
            ),
        )

    @app.delete("/api/acp/sessions/{session_id}/agent-sessions", dependencies=[Depends(verify_token)])
    async def api_acp_delete_agent_session(
        request: Request, session_id: str, acp_session_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """删除 agent 侧会话（session/delete）。"""
        session = _acp_require_session(request, session_id, need="interact")
        return await _acp_call(
            session,
            acp_manager.delete_agent_session(session, acp_session_id=acp_session_id),
        )

    @app.post("/api/acp/sessions/{session_id}/archive", dependencies=[Depends(verify_token)])
    async def api_acp_archive_session(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """归档/取消归档会话（session/archive|unarchive）。请求体：``{"unarchive": bool}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        return await _acp_call(
            session,
            acp_manager.archive_session(
                session, unarchive=bool(body.get("unarchive"))
            ),
        )

    @app.post("/api/acp/sessions/{session_id}/close-agent-session", dependencies=[Depends(verify_token)])
    async def api_acp_close_agent_session(
        request: Request, session_id: str
    ) -> Dict[str, Any]:
        """关闭 agent 侧会话（session/close），不销毁网关侧会话记录。"""
        session = _acp_require_session(request, session_id, need="interact")
        return await _acp_call(session, acp_manager.close_agent_session(session))

    @app.post("/api/acp/sessions/{session_id}/authenticate", dependencies=[Depends(verify_token)])
    async def api_acp_authenticate(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """触发 agent 认证（authenticate）。请求体：``{"method_id": str}``。"""
        session = _acp_require_session(request, session_id, need="interact")
        method_id = str(body.get("method_id") or "").strip()
        if not method_id:
            return {"success": False, "error": "method_id is required"}
        return await _acp_call(
            session, acp_manager.authenticate(session, method_id)
        )

    @app.get("/api/acp/sessions/{session_id}/auth-status", dependencies=[Depends(verify_token)])
    async def api_acp_auth_status(
        request: Request, session_id: str
    ) -> Dict[str, Any]:
        """查询 agent 认证状态（auth/status）。"""
        session = _acp_require_session(request, session_id, need="read")
        return await _acp_call(session, acp_manager.auth_status(session))

    @app.post("/api/acp/sessions/{session_id}/logout", dependencies=[Depends(verify_token)])
    async def api_acp_logout(request: Request, session_id: str) -> Dict[str, Any]:
        """登出 agent（logout）。"""
        session = _acp_require_session(request, session_id, need="interact")
        return await _acp_call(session, acp_manager.logout(session))

    @app.get("/api/acp/sessions/{session_id}/providers", dependencies=[Depends(verify_token)])
    async def api_acp_list_providers(
        request: Request, session_id: str
    ) -> Dict[str, Any]:
        """列出 agent 侧 provider（providers/list）。"""
        session = _acp_require_session(request, session_id, need="read")
        return await _acp_call(session, acp_manager.list_providers(session))

    @app.post("/api/acp/sessions/{session_id}/providers", dependencies=[Depends(verify_token)])
    async def api_acp_set_provider(
        request: Request, session_id: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """配置 agent 侧 provider（providers/set）。

        请求体：``{"provider_id": str, "api_type": str, "base_url": str, "headers"?}``。
        """
        session = _acp_require_session(request, session_id, need="interact")
        provider_id = str(body.get("provider_id") or "").strip()
        api_type = str(body.get("api_type") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        if not provider_id or not api_type or not base_url:
            return {
                "success": False,
                "error": "provider_id, api_type and base_url are required",
            }
        headers = body.get("headers") or None
        if headers is not None and not isinstance(headers, dict):
            return {"success": False, "error": "headers must be an object"}
        return await _acp_call(
            session,
            acp_manager.set_provider(
                session, provider_id, api_type, base_url, headers=headers
            ),
        )

    @app.delete("/api/acp/sessions/{session_id}/providers/{provider_id}", dependencies=[Depends(verify_token)])
    async def api_acp_disable_provider(
        request: Request, session_id: str, provider_id: str
    ) -> Dict[str, Any]:
        """禁用 agent 侧 provider（providers/disable）。"""
        session = _acp_require_session(request, session_id, need="interact")
        return await _acp_call(
            session, acp_manager.disable_provider(session, provider_id)
        )

    @app.websocket("/api/acp/sessions/{session_id}/ws")
    async def acp_session_websocket_endpoint(
        websocket: WebSocket, session_id: str
    ) -> None:
        """ACP 会话事件订阅 + 权限决策回填 WebSocket。

        服务端推送：
          - ``session_update``：ACP session/update 通知（结构化 JSON）
          - ``permission_request``：agent 请求权限（前端需回填 decision）
          - ``elicitation_request``：agent 请求用户输入（前端需回填 action/content）
          - ``elicitation_complete``：elicitation 完成通知
          - ``auth_status_update``：agent 认证状态更新
        客户端发送：
          - ``{"type": "permission_response", "request_id": str, "decision": str}``
          - ``{"type": "elicitation_response", "request_id": str,
             "action": "accept"|"decline"|"cancel", "content": {...}}``
          - ``{"type": "ping"}``
        """
        auth_payload = _extract_auth_from_headers(websocket)
        if auth_payload is not None:
            authorized, reason = gateway._check_auth(auth_payload)
        else:
            authorized = False
            reason = "Authentication required"
        if not authorized:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(websocket, "AUTH_FAILED", reason or "Invalid token")
            await websocket.close(code=4401, reason="Unauthorized")
            return

        user_info = (auth_payload or {}).get("user_info") or {}
        user_id = user_info.get("user_id")
        is_admin = bool(user_info.get("is_admin"))
        session = acp_manager.get(session_id)
        if session is None:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(
                websocket, "NOT_FOUND", f"ACP session not found: {session_id}"
            )
            await websocket.close(code=4404, reason="Not found")
            return
        if not acp_manager.check_access(session, user_id, is_admin, need="read"):
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(
                websocket, "FORBIDDEN", "No read access to this ACP session"
            )
            await websocket.close(code=4403, reason="Forbidden")
            return
        can_interact = acp_manager.check_access(
            session, user_id, is_admin, need="interact"
        )

        await websocket.accept(subprotocol="jarvis-ws")

        async def _send_to_ws(message: Dict[str, Any]) -> None:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))

        # 同一会话仅支持一个事件订阅者（后连覆盖前者）
        session.sender = _send_to_ws
        try:
            while True:
                text = await websocket.receive_text()
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning(
                        "[acp_bridge] 收到非 JSON 的 WS 消息，已忽略 (session_id=%s)",
                        session_id,
                    )
                    continue
                if not isinstance(message, dict):
                    continue
                msg_type = message.get("type")
                if msg_type == "ping":
                    await _send_to_ws({"type": "pong"})
                elif msg_type == "permission_response":
                    if not can_interact:
                        await _send_error(
                            websocket, "FORBIDDEN", "No interact access"
                        )
                        continue
                    request_id = str(message.get("request_id") or "")
                    decision = str(message.get("decision") or "reject_once")
                    ok = acp_manager.resolve_permission(
                        session, request_id, decision
                    )
                    if not ok:
                        await _send_error(
                            websocket,
                            "UNKNOWN_REQUEST",
                            f"permission request not found: {request_id}",
                        )
                elif msg_type == "elicitation_response":
                    if not can_interact:
                        await _send_error(
                            websocket, "FORBIDDEN", "No interact access"
                        )
                        continue
                    request_id = str(message.get("request_id") or "")
                    payload = {
                        "action": str(message.get("action") or "cancel"),
                        "content": message.get("content"),
                    }
                    ok = acp_manager.resolve_elicitation(
                        session, request_id, payload
                    )
                    if not ok:
                        await _send_error(
                            websocket,
                            "UNKNOWN_REQUEST",
                            f"elicitation request not found: {request_id}",
                        )
        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.warning(
                "[acp_bridge] WS 桥接异常 (session_id=%s): %s", session_id, e
            )
        finally:
            if session.sender is _send_to_ws:
                session.sender = None

    # 浏览器扩展 WebSocket：用户浏览器内的插件主动连出到网关
    @app.websocket("/api/browser-ext/ws")
    async def browser_ext_websocket_endpoint(websocket: WebSocket) -> None:
        """浏览器扩展连接端点。

        鉴权复用 _extract_auth_from_headers + gateway._check_auth，
        连接建立后交由 browser_extension_manager 处理；
        从 token 解析出的 user_id 会绑定到会话上，用于后续归属校验。
        """
        auth_payload = _extract_auth_from_headers(websocket)
        if auth_payload is not None:
            authorized, reason = gateway._check_auth(auth_payload)
        else:
            authorized = False
            reason = "Authentication required"
        if not authorized:
            await websocket.accept(subprotocol="jarvis-ext")
            await _send_error(websocket, "AUTH_FAILED", reason or "Invalid token")
            await websocket.close(code=4401, reason="Unauthorized")
            return
        user_info = (auth_payload or {}).get("user_info") or {}
        await browser_extension_manager.handle_extension_websocket(
            websocket, user_id=user_info.get("user_id")
        )

    # 守护进程 WebSocket：用户机器上的 jarvis-daemon 主动连出到网关
    @app.websocket("/api/daemon/ws")
    async def daemon_websocket_endpoint(websocket: WebSocket) -> None:
        """守护进程连接端点（与浏览器扩展端点完全独立）。

        鉴权复用 _extract_auth_from_headers + gateway._check_auth，
        连接建立后交由 daemon_capability_manager 处理；
        从 token 解析出的 user_id 会绑定到会话上，用于后续归属校验。
        """
        auth_payload = _extract_auth_from_headers(websocket)
        if auth_payload is not None:
            authorized, reason = gateway._check_auth(auth_payload)
        else:
            authorized = False
            reason = "Authentication required"
        if not authorized:
            await websocket.accept(subprotocol=DAEMON_SUBPROTOCOL)
            await _send_error(websocket, "AUTH_FAILED", reason or "Invalid token")
            await websocket.close(code=4401, reason="Unauthorized")
            return
        user_info = (auth_payload or {}).get("user_info") or {}
        await daemon_capability_manager.handle_daemon_websocket(
            websocket, user_id=user_info.get("user_id")
        )

    # WebSocket 代理：代理到 Agent WebSocket
    @app.websocket("/api/agent/{agent_id}/ws")
    async def agent_websocket_proxy(agent_id: str, websocket: WebSocket) -> None:
        """代理 WebSocket 连接到指定 Agent。

        Args:
            agent_id: Agent ID
            websocket: 客户端 WebSocket 连接
        """
        logger = logging.getLogger(__name__)
        logger.info(f"[WS PROXY] New WebSocket connection for agent {agent_id}")

        auth_payload = _extract_auth_from_headers(websocket)
        if auth_payload is not None:
            authorized, reason = gateway._check_auth(auth_payload)
        else:
            authorized = False
            reason = "Authentication required"
        if not authorized:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(websocket, "AUTH_FAILED", reason or "Invalid token")
            await websocket.close(code=4401, reason="Unauthorized")
            return

        # 检查read权限：非owner需在access_acl.read中
        user_id = None
        user_info: Dict[str, Any] = {}
        if auth_payload is not None:
            user_info = auth_payload.get("user_info") or {}
            user_id = user_info.get("user_id")
        if user_id and user_id != "system":
            is_admin = (user_info or {}).get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_id
                ):
                    access_acl = agent_info.access_acl or {}
                    has_read = user_id in (access_acl.get("read") or [])
                    if not has_read:
                        await websocket.accept(subprotocol="jarvis-ws")
                        await _send_error(
                            websocket, "FORBIDDEN", "No read access to this agent"
                        )
                        await websocket.close(code=4403, reason="Forbidden")
                        return

        await websocket.accept(subprotocol="jarvis-ws")

        requested_node_id = str(websocket.query_params.get("node_id") or "").strip()
        route = node_runtime.agent_route_registry.get(agent_id)
        target_node_id = requested_node_id
        if not target_node_id and route is not None:
            target_node_id = str(route.node_id or "").strip()
        logger.info(
            "[WS PROXY] agent_id=%s requested_node_id=%s route_node_id=%s resolved_target_node_id=%s local_node_id=%s",
            agent_id,
            requested_node_id,
            str(route.node_id or "").strip() if route is not None else "",
            target_node_id,
            node_runtime.local_node_id,
        )

        if target_node_id and target_node_id not in (
            node_runtime.local_node_id,
            "master",
        ):
            remote_ws_session_id = str(uuid.uuid4())
            logger.info(
                "[WS PROXY] opening remote agent ws agent_id=%s target_node_id=%s session_id=%s",
                agent_id,
                target_node_id,
                remote_ws_session_id,
            )
            try:
                open_response = await node_connection_manager.send_request_to_node(
                    target_node_id,
                    AGENT_WS_OPEN_REQUEST,
                    {
                        "agent_id": agent_id,
                        "path": "ws",
                        "session_id": remote_ws_session_id,
                    },
                )
                open_payload = open_response.get("payload") or {}
                logger.info(
                    "[WS PROXY] remote open response agent_id=%s target_node_id=%s session_id=%s payload=%s",
                    agent_id,
                    target_node_id,
                    remote_ws_session_id,
                    open_payload,
                )
                if not open_payload.get("success"):
                    close_reason = (open_payload.get("error") or {}).get(
                        "message", "Remote websocket open failed"
                    )
                    logger.warning(
                        "[WS PROXY] remote open failed agent_id=%s target_node_id=%s session_id=%s reason=%s",
                        agent_id,
                        target_node_id,
                        remote_ws_session_id,
                        close_reason,
                    )
                    await websocket.close(
                        code=4003,
                        reason=close_reason,
                    )
                    return

                async def forward_client_to_remote() -> None:
                    while True:
                        data = await websocket.receive_text()
                        # 检查interact权限：拦截input_result/confirm_result/manual_interrupt
                        if user_id and user_id != "system":
                            try:
                                msg = json.loads(data)
                                msg_type = msg.get("type", "")
                                if msg_type in (
                                    "input_result",
                                    "confirm_result",
                                    "manual_interrupt",
                                ):
                                    agent_info = agent_manager.get_agent(agent_id)
                                    if (
                                        agent_info
                                        and agent_info.owner_id
                                        and agent_info.owner_id != user_id
                                        and not (user_info or {}).get("is_admin", False)
                                    ):
                                        access_acl = agent_info.access_acl or {}
                                        has_interact = user_id in (
                                            access_acl.get("interact") or []
                                        )
                                        if not has_interact:
                                            await websocket.send_json(
                                                {
                                                    "type": "error",
                                                    "payload": {
                                                        "code": "FORBIDDEN",
                                                        "message": "No interact access to this agent",
                                                    },
                                                }
                                            )
                                            continue
                            except (json.JSONDecodeError, AttributeError):
                                pass
                        send_response = (
                            await node_connection_manager.send_request_to_node(
                                target_node_id,
                                AGENT_WS_SEND_REQUEST,
                                {
                                    "session_id": remote_ws_session_id,
                                    "messages": [data],
                                },
                            )
                        )
                        send_payload = send_response.get("payload") or {}
                        if not send_payload.get("success"):
                            raise RuntimeError(
                                (send_payload.get("error") or {}).get(
                                    "message", "Remote websocket send failed"
                                )
                            )

                async def forward_remote_to_client() -> None:
                    # 推送模式：订阅 child 主动推送的 AGENT_WS_OUTPUT；
                    # 旧版本 child 不支持推送，队列会空闲，此时回退到
                    # AGENT_WS_RECV 轮询（每 1s 一次），保证兼容。
                    output_queue = node_connection_manager.subscribe_agent_ws_output(
                        remote_ws_session_id
                    )
                    try:
                        while True:
                            try:
                                item = await asyncio.wait_for(
                                    output_queue.get(), timeout=1.0
                                )
                            except asyncio.TimeoutError:
                                recv_response = (
                                    await node_connection_manager.send_request_to_node(
                                        target_node_id,
                                        AGENT_WS_RECV_REQUEST,
                                        {
                                            "session_id": remote_ws_session_id,
                                            "timeout": 1.0,
                                        },
                                        timeout=65.0,
                                    )
                                )
                                recv_payload = recv_response.get("payload") or {}
                                if not recv_payload.get("success"):
                                    raise RuntimeError(
                                        (recv_payload.get("error") or {}).get(
                                            "message",
                                            "Remote websocket receive failed",
                                        )
                                    )
                                for msg in recv_payload.get("messages") or []:
                                    await websocket.send_text(str(msg))
                                continue
                            for msg in item.get("messages") or []:
                                await websocket.send_text(str(msg))
                            if item.get("closed"):
                                return
                    finally:
                        node_connection_manager.unsubscribe_agent_ws_output(
                            remote_ws_session_id
                        )

                client_to_remote_task = asyncio.create_task(forward_client_to_remote())
                remote_to_client_task = asyncio.create_task(forward_remote_to_client())
                done, pending = await asyncio.wait(
                    {client_to_remote_task, remote_to_client_task},
                    return_when=asyncio.FIRST_EXCEPTION,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    exc = task.exception()
                    if exc is not None:
                        raise exc
            except Exception as e:
                logger.error(
                    "[WS PROXY] Remote websocket proxy error agent_id=%s target_node_id=%s session_id=%s error=%s",
                    agent_id,
                    target_node_id,
                    remote_ws_session_id,
                    e,
                )
                await websocket.close(code=4003, reason="Remote websocket proxy failed")
            finally:
                try:
                    logger.info(
                        "[WS PROXY] closing remote agent ws agent_id=%s target_node_id=%s session_id=%s",
                        agent_id,
                        target_node_id,
                        remote_ws_session_id,
                    )
                    await node_connection_manager.send_request_to_node(
                        target_node_id,
                        AGENT_WS_CLOSE_REQUEST,
                        {"session_id": remote_ws_session_id},
                    )
                except Exception as close_exc:
                    logger.warning(
                        "[WS PROXY] Remote websocket close warning agent_id=%s target_node_id=%s session_id=%s error=%s",
                        agent_id,
                        target_node_id,
                        remote_ws_session_id,
                        close_exc,
                    )
            return

        # 本地代理路径：包装websocket拦截interact消息
        if user_id and user_id != "system":
            _original_receive_text = websocket.receive_text
            _interact_types = {"input_result", "confirm_result", "manual_interrupt"}

            async def _checked_receive_text() -> str:
                data = await _original_receive_text()
                try:
                    msg = json.loads(data)
                    if msg.get("type", "") in _interact_types:
                        agent_info = agent_manager.get_agent(agent_id)
                        if (
                            agent_info
                            and agent_info.owner_id
                            and agent_info.owner_id != user_id
                            and not (user_info or {}).get("is_admin", False)
                        ):
                            access_acl = agent_info.access_acl or {}
                            has_interact = user_id in (access_acl.get("interact") or [])
                            if not has_interact:
                                await websocket.send_json(
                                    {
                                        "type": "error",
                                        "payload": {
                                            "code": "FORBIDDEN",
                                            "message": "No interact access to this agent",
                                        },
                                    }
                                )
                                return await _checked_receive_text()
                except (json.JSONDecodeError, AttributeError):
                    pass
                return data

            websocket.receive_text = _checked_receive_text  # type: ignore[method-assign]

        try:
            await agent_proxy_manager.proxy_websocket(websocket, agent_id)
        except AgentNotFoundError:
            logger.error(f"[WS PROXY] Agent not found: {agent_id}")
            await websocket.close(code=4000, reason="Agent not found")
        except AgentNotRunningError as e:
            logger.error(f"[WS PROXY] Agent not running: {e}")
            await websocket.close(code=4001, reason="Agent not running")
        except ProxyConnectionError as e:
            logger.error(f"[WS PROXY] Proxy connection error: {e}")
            await websocket.close(code=4002, reason="Proxy connection failed")
        except Exception as e:
            logger.error(f"[WS PROXY] Unexpected error: {e}")
            await websocket.close(code=4999, reason="Internal error")
        finally:
            logger.info(f"[WS PROXY] WebSocket connection closed for agent {agent_id}")

    @app.websocket("/api/node/{node_id}/agent/{agent_id}/ws")
    async def node_agent_websocket_proxy(
        node_id: str, agent_id: str, websocket: WebSocket
    ) -> None:
        logger = logging.getLogger(__name__)
        normalized_node_id = str(node_id or "").strip()

        # 本地节点：委托给 agent_websocket_proxy
        if not normalized_node_id or normalized_node_id in (
            node_runtime.local_node_id,
            "master",
        ):
            await agent_websocket_proxy(agent_id, websocket)
            return

        # --- 远端节点：通过隧道转发 ---
        logger.info(
            "[NODE AGENT WS] remote agent ws node_id=%s agent_id=%s",
            normalized_node_id,
            agent_id,
        )

        # 认证
        auth_payload = _extract_auth_from_headers(websocket)
        if auth_payload is not None:
            authorized, reason = gateway._check_auth(auth_payload)
        else:
            authorized = False
            reason = "Authentication required"
        if not authorized:
            await websocket.accept(subprotocol="jarvis-ws")
            await _send_error(websocket, "AUTH_FAILED", reason or "Invalid token")
            await websocket.close(code=4401, reason="Unauthorized")
            return

        await websocket.accept(subprotocol="jarvis-ws")

        remote_ws_session_id = str(uuid.uuid4())
        logger.info(
            "[NODE AGENT WS] opening remote agent ws node_id=%s agent_id=%s session_id=%s",
            normalized_node_id,
            agent_id,
            remote_ws_session_id,
        )
        try:
            open_response = await node_connection_manager.send_request_to_node(
                normalized_node_id,
                AGENT_WS_OPEN_REQUEST,
                {
                    "agent_id": agent_id,
                    "path": "ws",
                    "session_id": remote_ws_session_id,
                },
            )
            open_payload = open_response.get("payload") or {}
            logger.info(
                "[NODE AGENT WS] remote open response node_id=%s agent_id=%s session_id=%s payload=%s",
                normalized_node_id,
                agent_id,
                remote_ws_session_id,
                open_payload,
            )
            if not open_payload.get("success"):
                close_reason = (open_payload.get("error") or {}).get(
                    "message", "Remote websocket open failed"
                )
                logger.warning(
                    "[NODE AGENT WS] remote open failed node_id=%s agent_id=%s session_id=%s reason=%s",
                    normalized_node_id,
                    agent_id,
                    remote_ws_session_id,
                    close_reason,
                )
                await websocket.close(code=4003, reason=close_reason)
                return

            async def forward_client_to_remote() -> None:
                while True:
                    data = await websocket.receive_text()
                    send_response = await node_connection_manager.send_request_to_node(
                        normalized_node_id,
                        AGENT_WS_SEND_REQUEST,
                        {
                            "session_id": remote_ws_session_id,
                            "messages": [data],
                        },
                    )
                    send_payload = send_response.get("payload") or {}
                    if not send_payload.get("success"):
                        raise RuntimeError(
                            (send_payload.get("error") or {}).get(
                                "message", "Remote websocket send failed"
                            )
                        )

            async def forward_remote_to_client() -> None:
                # 推送模式：订阅 child 主动推送的 AGENT_WS_OUTPUT；旧 child
                # 不支持推送时队列空闲，回退到 AGENT_WS_RECV 轮询（每 1s）。
                output_queue = node_connection_manager.subscribe_agent_ws_output(
                    remote_ws_session_id
                )
                try:
                    while True:
                        try:
                            item = await asyncio.wait_for(
                                output_queue.get(), timeout=1.0
                            )
                        except asyncio.TimeoutError:
                            recv_response = (
                                await node_connection_manager.send_request_to_node(
                                    normalized_node_id,
                                    AGENT_WS_RECV_REQUEST,
                                    {
                                        "session_id": remote_ws_session_id,
                                        "timeout": 1.0,
                                    },
                                    timeout=65.0,
                                )
                            )
                            recv_payload = recv_response.get("payload") or {}
                            if not recv_payload.get("success"):
                                raise RuntimeError(
                                    (recv_payload.get("error") or {}).get(
                                        "message", "Remote websocket receive failed"
                                    )
                                )
                            for msg in recv_payload.get("messages") or []:
                                await websocket.send_text(str(msg))
                            continue
                        for msg in item.get("messages") or []:
                            await websocket.send_text(str(msg))
                        if item.get("closed"):
                            return
                finally:
                    node_connection_manager.unsubscribe_agent_ws_output(
                        remote_ws_session_id
                    )

            client_to_remote_task = asyncio.create_task(forward_client_to_remote())
            remote_to_client_task = asyncio.create_task(forward_remote_to_client())
            done, pending = await asyncio.wait(
                {client_to_remote_task, remote_to_client_task},
                return_when=asyncio.FIRST_EXCEPTION,
            )
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc is not None:
                    raise exc
        except Exception as e:
            logger.error(
                "[NODE AGENT WS] remote ws proxy error node_id=%s agent_id=%s session_id=%s error=%s",
                normalized_node_id,
                agent_id,
                remote_ws_session_id,
                e,
            )
            try:
                await websocket.close(code=4003, reason="Remote websocket proxy failed")
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_web_gateway.app",
                    function="verify_agent_proxy_access",
                )
                pass
        finally:
            try:
                logger.info(
                    "[NODE AGENT WS] closing remote agent ws node_id=%s agent_id=%s session_id=%s",
                    normalized_node_id,
                    agent_id,
                    remote_ws_session_id,
                )
                await node_connection_manager.send_request_to_node(
                    normalized_node_id,
                    AGENT_WS_CLOSE_REQUEST,
                    {"session_id": remote_ws_session_id},
                )
            except Exception as close_exc:
                logger.warning(
                    "[NODE AGENT WS] remote ws close warning node_id=%s agent_id=%s session_id=%s error=%s",
                    normalized_node_id,
                    agent_id,
                    remote_ws_session_id,
                    close_exc,
                )

    # HTTP API：在指定节点执行 shell 命令（权限与 terminal 一致）
    # 注意：必须注册在下方通配路由 /api/node/{node_id}/{path:path} 之前，
    # 否则通配路由会优先匹配 /exec 并误判为 unsupported node api path。
    @app.post("/api/node/{node_id}/exec", dependencies=[Depends(verify_token)])
    async def node_exec(
        node_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """在指定节点同步执行一条 shell 命令并返回输出。

        权限控制与 terminal 一致：需要 terminal:create 权限，且对目标节点有访问权。
        命令在 master 或子节点本地执行，子节点不重复鉴权（信任 master 判定）。
        """
        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system" and permission_manager:
            user_id = user_info["user_id"]
            if not permission_manager.check_permission(user_id, "terminal:create"):
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: terminal:create",
                    },
                )
            check_node_id = node_id or "master"
            if not permission_manager.check_node_access(user_id, check_node_id):
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "PERMISSION_DENIED",
                        "message": f"Permission denied: no access to node {check_node_id}",
                    },
                )

        command = str(request_body.get("command") or "").strip()
        if not command:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_COMMAND",
                    "message": "command is required",
                },
            }
        # interpreter / working_dir 的默认值必须在“实际执行命令的节点”本地解析：
        # master 与子节点的 SHELL、home 目录可能不同（例如 master 为 fish、
        # 子节点无该解释器），若在 master 侧解析后跨节点传递会导致子节点报
        # [Errno 2] No such file or directory。故仅在用户显式指定时才向下传递。
        raw_interpreter = str(request_body.get("interpreter") or "").strip()
        raw_working_dir = request_body.get("working_dir")
        explicit_working_dir = str(raw_working_dir).strip() if raw_working_dir else ""
        try:
            exec_timeout = float(request_body.get("timeout") or 60.0)
        except (TypeError, ValueError):
            exec_timeout = 60.0

        try:
            # 本地节点直接执行
            if node_id in (node_runtime.local_node_id, "master"):
                interpreter = raw_interpreter or os.environ.get("SHELL") or "bash"
                working_dir = explicit_working_dir or str(pathlib.Path.home())
                proc = await asyncio.create_subprocess_shell(  # nosec B604 - 命令执行功能设计所需（terminal 权限受控）
                    command,
                    shell=True,
                    executable=interpreter,
                    cwd=working_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    stdout_bytes, stderr_bytes = await asyncio.wait_for(
                        proc.communicate(), timeout=exec_timeout
                    )
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                    return {
                        "success": False,
                        "error": {
                            "code": "TIMEOUT",
                            "message": f"command timed out after {exec_timeout}s",
                        },
                    }
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "stdout": stdout_bytes.decode("utf-8", "replace"),
                        "stderr": stderr_bytes.decode("utf-8", "replace"),
                        "exit_code": proc.returncode,
                    },
                }

            # 远程节点状态检查
            node_info = node_runtime.node_registry.get(node_id)
            if node_info is None:
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_NOT_FOUND",
                        "message": f"Node not found: {node_id}",
                    },
                }
            if node_info.status != "online":
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_OFFLINE",
                        "message": f"Node is offline: {node_id}",
                    },
                }

            # 转发到远程节点执行（interpreter/working_dir 未显式指定时传空，
            # 由子节点按本地环境解析，避免跨节点默认值不兼容）。
            response = await node_connection_manager.send_request_to_node(
                node_id,
                NODE_TERMINAL_REQUEST,
                {
                    "action": "exec",
                    "payload": {
                        "command": command,
                        "interpreter": raw_interpreter,
                        "working_dir": explicit_working_dir,
                        "timeout": exec_timeout,
                    },
                },
                timeout=exec_timeout + 10.0,
            )
            payload = response.get("payload") or {}
            if payload.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        **(payload.get("data") or {}),
                    },
                }
            return {
                "success": False,
                "error": payload.get("error")
                or {"code": "EXEC_FAILED", "message": "command execution failed"},
            }
        except Exception as e:
            error_message = str(e).strip() or f"exec failed for node: {node_id}"
            logger.error(
                "[NODE EXEC] failed node_id=%s error=%s",
                node_id,
                error_message,
                exc_info=True,
            )
            return {
                "success": False,
                "error": {"code": "EXEC_FAILED", "message": error_message},
            }

    @app.api_route(
        "/api/node/{node_id}/{path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
        dependencies=[Depends(verify_token)],
    )
    async def node_http_proxy(node_id: str, path: str, request: Request) -> Response:
        """统一节点 HTTP 代理。"""
        try:
            normalized_node_id = str(node_id or "").strip()
            if not normalized_node_id:
                return Response(
                    content='{"error": "node_id is required"}',
                    status_code=400,
                    media_type="application/json",
                )
            body = (await request.body()).decode("utf-8", errors="replace")

            # --- agent HTTP 代理：path 以 agent/ 开头 ---
            normalized_path = str(path or "").strip("/")
            if normalized_path.startswith("agent/"):
                # 解析 agent/{agent_id}/{sub_path}
                agent_parts = normalized_path[len("agent/") :].split("/", 1)
                agent_id = agent_parts[0]
                agent_sub_path = agent_parts[1] if len(agent_parts) > 1 else ""
                if normalized_node_id in (node_runtime.local_node_id, "master"):
                    # 本地 agent HTTP 代理
                    try:
                        return await agent_proxy_manager.proxy_http_request(
                            request, agent_id, agent_sub_path
                        )
                    except AgentNotFoundError:
                        return Response(
                            content='{"error": "Agent not found"}',
                            status_code=404,
                            media_type="application/json",
                        )
                    except AgentNotRunningError:
                        return Response(
                            content='{"error": "Agent not running"}',
                            status_code=503,
                            media_type="application/json",
                        )
                    except ProxyConnectionError:
                        return Response(
                            content='{"error": "Proxy connection failed"}',
                            status_code=502,
                            media_type="application/json",
                        )
                else:
                    # 远端 agent HTTP 代理
                    remote_response = (
                        await node_connection_manager.send_request_to_node(
                            normalized_node_id,
                            AGENT_HTTP_REQUEST,
                            {
                                "agent_id": agent_id,
                                "method": request.method,
                                "path": agent_sub_path,
                                "query": str(request.query_params),
                                "headers": dict(request.headers),
                                "body": body,
                            },
                        )
                    )
                    payload = remote_response.get("payload") or {}
                    if not payload.get("success"):
                        error = payload.get("error") or {}
                        return Response(
                            content=f'{{"error": "{error.get("message", "Remote agent HTTP proxy failed")}"}}',
                            status_code=502,
                            media_type="application/json",
                        )
                    return Response(
                        content=payload.get("body", ""),
                        status_code=int(payload.get("status_code", 200)),
                        headers=payload.get("headers") or {},
                        media_type=(payload.get("headers") or {}).get("content-type"),
                    )

            # --- HTTP 代理：透传到外部 URL ---
            if normalized_path.startswith("http_proxy/"):
                target_url = normalized_path[len("http_proxy/") :]
                logger.info(
                    f"[HTTP PROXY] 收到代理请求：node_id={normalized_node_id}, target_url={target_url}"
                )

                # 调试：记录请求头和请求体
                debug_headers = dict(request.headers)
                logger.info(
                    f"[HTTP PROXY DEBUG] Headers: Accept={debug_headers.get('accept', 'N/A')}, Content-Type={debug_headers.get('content-type', 'N/A')}"
                )

                if normalized_node_id in (node_runtime.local_node_id, "master"):
                    # 本地 HTTP 代理

                    # 构建目标 URL
                    full_url = target_url
                    if request.query_params:
                        full_url = f"{full_url}?{request.query_params}"
                    logger.debug(f"[HTTP PROXY] 完整目标 URL: {full_url}")

                    # 验证 URL
                    if not full_url.startswith(("http://", "https://")):
                        return Response(
                            content='{"error": "URL must start with http:// or https://"}',
                            status_code=400,
                            media_type="application/json",
                        )

                    # SSRF 防护：禁止代理到内网/环回/链路本地地址
                    safe, safe_msg = _is_safe_proxy_url(full_url)
                    if not safe:
                        logger.error(
                            f"[HTTP PROXY] 目标 URL 不安全：{full_url} ({safe_msg})"
                        )
                        return Response(
                            content=json.dumps(
                                {
                                    "error": f"Proxying to this URL is not allowed: {safe_msg}"
                                }
                            ),
                            status_code=400,
                            media_type="application/json",
                        )

                    # 准备请求头
                    headers = dict(request.headers)
                    headers.pop("host", None)

                    # 读取请求体
                    raw_body = await request.body()

                    # 判断是否需要流式响应：检查 Accept 头或请求体中的 stream 参数
                    accept_header = headers.get("accept", "")
                    want_stream = "text/event-stream" in accept_header

                    # 如果 Accept 头未指定，检查请求体中的 stream 字段（OpenAI SDK 格式）
                    if not want_stream and raw_body:
                        try:
                            body_json = json.loads(raw_body)
                            # 检查stream字段的各种真值形式
                            stream_value = body_json.get("stream")
                            if (
                                stream_value is True
                                or stream_value == 1
                                or stream_value == "true"
                            ):
                                want_stream = True
                                logger.info(
                                    "[HTTP PROXY] 从请求体检测到 stream=true，启用流式模式"
                                )
                        except (json.JSONDecodeError, ValueError):
                            # 如果JSON解析失败，检查原始body中是否包含stream关键字
                            body_str = (
                                raw_body.decode("utf-8", errors="replace")
                                if isinstance(raw_body, bytes)
                                else str(raw_body)
                            )
                            if (
                                '"stream": true' in body_str
                                or '"stream":true' in body_str
                            ):
                                want_stream = True
                                logger.info(
                                    "[HTTP PROXY] 从请求体原始内容检测到 stream=true，启用流式模式"
                                )

                    logger.info(
                        f"[HTTP PROXY] 流式检测：Accept={accept_header}, want_stream={want_stream}, body_length={len(raw_body) if raw_body else 0}"
                    )

                    try:
                        if want_stream:

                            async def stream_response() -> AsyncGenerator[bytes, None]:
                                async with httpx.AsyncClient(
                                    timeout=httpx.Timeout(60.0)
                                ).stream(
                                    method=request.method,
                                    url=full_url,
                                    headers=headers,
                                    content=raw_body,
                                ) as response:
                                    logger.debug(
                                        f"[NODE HTTP PROXY] Streaming response: {response.status_code}"
                                    )
                                    async for chunk in response.aiter_bytes():
                                        if chunk:
                                            yield chunk

                            return StreamingResponse(
                                stream_response(),
                                media_type="text/event-stream",
                                headers={
                                    "Cache-Control": "no-cache",
                                    "Connection": "keep-alive",
                                    "X-Accel-Buffering": "no",
                                },
                            )
                        else:
                            http_response = await httpx.AsyncClient(
                                timeout=httpx.Timeout(60.0)
                            ).request(
                                method=request.method,
                                url=full_url,
                                headers=headers,
                                content=raw_body,
                            )

                            excluded_headers = {
                                "content-encoding",
                                "content-length",
                                "transfer-encoding",
                                "connection",
                            }
                            response_headers = {
                                k: v
                                for k, v in http_response.headers.items()
                                if k.lower() not in excluded_headers
                            }

                            return Response(
                                content=http_response.content,
                                status_code=http_response.status_code,
                                headers=response_headers,
                                media_type=http_response.headers.get("content-type"),
                            )
                    except httpx.TimeoutException:
                        return Response(
                            content='{"error": "Request timeout"}',
                            status_code=504,
                            media_type="application/json",
                        )
                    except httpx.RequestError as e:
                        logger.error(f"[NODE HTTP PROXY] Request error: {e}")
                        return Response(
                            content=f'{{"error": "Request failed: {str(e)}"}}',
                            status_code=502,
                            media_type="application/json",
                        )
                else:
                    # 远端 HTTP 代理
                    accept_header = dict(request.headers).get("accept", "")
                    want_stream = "text/event-stream" in accept_header

                    # 如果 Accept 头未指定，检查请求体中的 stream 字段（OpenAI SDK 格式）
                    if not want_stream and body:
                        try:
                            body_json = json.loads(body)
                            # 检查stream字段的各种真值形式
                            stream_value = body_json.get("stream")
                            if (
                                stream_value is True
                                or stream_value == 1
                                or stream_value == "true"
                            ):
                                want_stream = True
                                logger.info(
                                    "[HTTP PROXY] 远端代理从请求体检测到 stream=true，启用流式模式"
                                )
                        except (json.JSONDecodeError, ValueError):
                            # 如果JSON解析失败，检查原始body中是否包含stream关键字
                            body_str = (
                                body.decode("utf-8", errors="replace")
                                if isinstance(body, bytes)
                                else str(body)
                            )
                            if (
                                '"stream": true' in body_str
                                or '"stream":true' in body_str
                            ):
                                want_stream = True
                                logger.info(
                                    "[HTTP PROXY] 远端代理从请求体原始内容检测到 stream=true，启用流式模式"
                                )

                    logger.info(
                        f"[HTTP PROXY] 远端代理流式检测：Accept={accept_header}, want_stream={want_stream}, body_length={len(body) if body else 0}"
                    )

                    if want_stream:
                        # 流式模式：使用 streaming 方法
                        async def stream_from_node() -> AsyncGenerator[bytes, None]:
                            async for (
                                msg
                            ) in node_connection_manager.send_request_to_node_streaming(
                                normalized_node_id,
                                NODE_HTTP_PROXY_REQUEST,
                                {
                                    "method": request.method,
                                    "path": f"http_proxy/{target_url}",
                                    "query": str(request.query_params),
                                    "headers": dict(request.headers),
                                    "body": body,
                                    "streaming": True,
                                },
                            ):
                                chunk = msg.get("payload", {}).get("chunk", b"")
                                if isinstance(chunk, str):
                                    chunk = chunk.encode()
                                if chunk:
                                    yield chunk

                        return StreamingResponse(
                            stream_from_node(),
                            media_type="text/event-stream",
                            headers={
                                "Cache-Control": "no-cache",
                                "Connection": "keep-alive",
                                "X-Accel-Buffering": "no",
                            },
                        )
                    else:
                        response = await node_connection_manager.send_request_to_node(
                            normalized_node_id,
                            NODE_HTTP_PROXY_REQUEST,
                            {
                                "method": request.method,
                                "path": f"http_proxy/{target_url}",
                                "query": str(request.query_params),
                                "headers": dict(request.headers),
                                "body": body,
                            },
                        )
                    payload = response.get("payload") or {}
                    if "body" in payload:
                        return Response(
                            content=payload.get("body", ""),
                            status_code=int(payload.get("status_code", 200)),
                            headers=payload.get("headers") or {},
                            media_type=(payload.get("headers") or {}).get(
                                "content-type"
                            ),
                        )
                    if not payload.get("success"):
                        error = payload.get("error") or {}
                        return Response(
                            content=f'{{"error": "{error.get("message", "Remote HTTP proxy failed")}"}}',
                            status_code=502,
                            media_type="application/json",
                        )
                    return Response(
                        content=payload.get("body", ""),
                        status_code=int(payload.get("status_code", 200)),
                        headers=payload.get("headers") or {},
                        media_type=(payload.get("headers") or {}).get("content-type"),
                    )

            # --- 节点级 API ---
            logger.info(
                f"[NODE HTTP PROXY] 开始处理请求: node_id={normalized_node_id}, method={request.method}, path={path}"
            )
            if normalized_node_id in (node_runtime.local_node_id, "master"):
                result = await _dispatch_node_http_request(
                    method=request.method,
                    path=path,
                    query=str(request.query_params),
                    headers=dict(request.headers),
                    body=body,
                    user_info=getattr(request.state, "user_info", None),
                )
                return Response(
                    content=result.get("body", "{}"),
                    status_code=int(result.get("status_code", 200)),
                    media_type="application/json",
                )
            # 检查节点是否在线
            node_info = node_runtime.node_registry.get(normalized_node_id)
            if node_info is None:
                logger.error(
                    f"[NODE HTTP PROXY] 节点不存在: node_id={normalized_node_id}"
                )
                return Response(
                    content=f'{{"error": "Node {normalized_node_id} not found"}}',
                    status_code=502,
                    media_type="application/json",
                )
            if node_info.status != "online":
                logger.error(
                    f"[NODE HTTP PROXY] 节点不在线: node_id={normalized_node_id}, status={node_info.status}"
                )
                return Response(
                    content=f'{{"error": "Node {normalized_node_id} is not online (status: {node_info.status})"}}',
                    status_code=502,
                    media_type="application/json",
                )
            # 权限校验：master 统一把关跨节点访问，子节点不再重复校验。
            # 子节点本地无 auth 数据，无法独立判定，故所有权限判定集中在 master。
            _proxy_user_info = getattr(request.state, "user_info", None)
            _proxy_user_id = (
                _proxy_user_info.get("user_id") if _proxy_user_info else None
            )
            if (
                _proxy_user_id
                and _proxy_user_id != "system"
                and permission_manager
                and not permission_manager.check_node_access(
                    _proxy_user_id, normalized_node_id
                )
            ):
                logger.warning(
                    f"[NODE HTTP PROXY] 权限拒绝: user_id={_proxy_user_id}, node_id={normalized_node_id}"
                )
                return Response(
                    content=(
                        '{"success": false, "error": {"code": "PERMISSION_DENIED", '
                        f'"message": "Permission denied: no access to node {normalized_node_id}"}}}}'
                    ),
                    status_code=403,
                    media_type="application/json",
                )

            # 上传接口的 file:upload 权限同样由 master 统一把关
            # （子节点本地无 auth 数据，不再重复校验）。
            if (
                str(path or "").strip("/") == "upload"
                and _proxy_user_id
                and _proxy_user_id != "system"
                and permission_manager
                and not permission_manager.check_permission(
                    _proxy_user_id, "file:upload"
                )
            ):
                logger.warning(
                    f"[NODE HTTP PROXY] 权限拒绝: user_id={_proxy_user_id}, permission=file:upload"
                )
                return Response(
                    content=(
                        '{"success": false, "error": {"code": "PERMISSION_DENIED", '
                        '"message": "Permission denied: file:upload"}}'
                    ),
                    status_code=403,
                    media_type="application/json",
                )

            # 服务重启接口的 admin:config 权限同样由 master 统一把关
            # （子节点本地无 auth 数据，无法独立判定，会误判为无权限）。
            if (
                str(path or "").strip("/") == "service/restart"
                and _proxy_user_id
                and _proxy_user_id != "system"
                and permission_manager
                and not permission_manager.check_permission(
                    _proxy_user_id, "admin:config"
                )
            ):
                logger.warning(
                    f"[NODE HTTP PROXY] 权限拒绝: user_id={_proxy_user_id}, permission=admin:config"
                )
                return Response(
                    content=(
                        '{"success": false, "error": {"code": "PERMISSION_DENIED", '
                        '"message": "Permission denied: admin:config"}}'
                    ),
                    status_code=403,
                    media_type="application/json",
                )

            # 插件管理接口的 admin:plugins 权限同样由 master 统一把关
            # （子节点本地无 auth 数据，无法独立判定，会误判为无权限）。
            _proxy_path = str(path or "").strip("/")
            if (
                (
                    _proxy_path == "plugins"
                    or _proxy_path == "plugins/install"
                    or _proxy_path.startswith("plugins/")
                )
                and not _is_plugin_read_path(request.method, _proxy_path)
                and _proxy_user_id
                and _proxy_user_id != "system"
                and permission_manager
                and not permission_manager.check_permission(
                    _proxy_user_id, "admin:plugins"
                )
            ):
                logger.warning(
                    f"[NODE HTTP PROXY] 权限拒绝: user_id={_proxy_user_id}, permission=admin:plugins"
                )
                return Response(
                    content=(
                        '{"success": false, "error": {"code": "PERMISSION_DENIED", '
                        '"message": "Permission denied: admin:plugins"}}'
                    ),
                    status_code=403,
                    media_type="application/json",
                )

            response = await node_connection_manager.send_request_to_node(
                normalized_node_id,
                NODE_HTTP_PROXY_REQUEST,
                {
                    "method": request.method,
                    "path": path,
                    "query": str(request.query_params),
                    "headers": dict(request.headers),
                    "body": body,
                    "user_info": getattr(request.state, "user_info", None),
                },
            )
            payload = response.get("payload") or {}
            # 如果 payload 中有 body，说明 child 端已正确处理请求，
            # 直接返回其 status_code 和 body（即使业务级 success=False）。
            # 只有当 payload 中没有 body（真正的代理失败）时才返回 502。
            if "body" in payload:
                logger.info(
                    f"[NODE HTTP PROXY] 请求成功: node_id={normalized_node_id}, path={path}, status_code={payload.get('status_code', 200)}"
                )
                # 目录实时监听：请求由远端 child 实际执行（child 走本地分支），
                # 因此订阅意图必须在 master 侧（代理层）登记——重放 watch 的执行者
                # 是 master，child 自己记的表 master 读不到。
                _record_file_tree_subscription_from_proxy(
                    node_connection_manager,
                    normalized_node_id,
                    str(path or ""),
                    body,
                    payload.get("body", ""),
                )
                return Response(
                    content=payload.get("body", ""),
                    status_code=int(payload.get("status_code", 200)),
                    headers=payload.get("headers") or {},
                    media_type=(payload.get("headers") or {}).get("content-type"),
                )
            if not payload.get("success"):
                error = payload.get("error") or {}
                error_message = error.get("message", "Node HTTP proxy failed")
                error_code = error.get("code", "unknown")
                logger.error(
                    f"[NODE HTTP PROXY] 请求失败: node_id={normalized_node_id}, path={path}, error_code={error_code}, error_message={error_message}"
                )
                return Response(
                    content=f'{{"error": "{error_message}", "code": "{error_code}"}}',
                    status_code=502,
                    media_type="application/json",
                )
            return Response(
                content=payload.get("body", ""),
                status_code=int(payload.get("status_code", 200)),
                headers=payload.get("headers") or {},
                media_type=(payload.get("headers") or {}).get("content-type"),
            )
        except Exception as e:
            logger.error(f"[NODE HTTP PROXY] error node_id={node_id} path={path}: {e}")
            return Response(
                content='{"error": "Node HTTP proxy failed"}',
                status_code=502,
                media_type="application/json",
            )

    # HTTP 代理：代理到 Agent HTTP API
    @app.api_route(
        "/api/agent/{agent_id}/{path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
        dependencies=[Depends(verify_agent_proxy_access)],
    )
    async def agent_http_proxy(agent_id: str, path: str, request: Request) -> Response:
        """代理 HTTP 请求到指定 Agent。

        Args:
            agent_id: Agent ID
            path: 目标路径
            request: FastAPI Request 对象

        Returns:
            代理的 HTTP 响应
        """
        logger = logging.getLogger(__name__)
        logger.info(f"[HTTP PROXY] {request.method} /api/agent/{agent_id}/{path}")

        route = node_runtime.agent_route_registry.get(agent_id)
        if route is not None and route.node_id not in (
            node_runtime.local_node_id,
            "master",
        ):
            try:
                body = (await request.body()).decode("utf-8", errors="replace")
                remote_response = await node_connection_manager.send_request_to_node(
                    route.node_id,
                    AGENT_HTTP_REQUEST,
                    {
                        "agent_id": agent_id,
                        "method": request.method,
                        "path": path,
                        "query": str(request.query_params),
                        "headers": dict(request.headers),
                        "body": body,
                    },
                )
                payload = remote_response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return Response(
                        content=f'{{"error": "{error.get("message", "Remote HTTP proxy failed")}"}}',
                        status_code=502,
                        media_type="application/json",
                    )
                return Response(
                    content=payload.get("body", ""),
                    status_code=int(payload.get("status_code", 200)),
                    headers=payload.get("headers") or {},
                    media_type=(payload.get("headers") or {}).get("content-type"),
                )
            except Exception as e:
                logger.error(f"[HTTP PROXY] Remote HTTP proxy error: {e}")
                return Response(
                    content='{"error": "Remote HTTP proxy failed"}',
                    status_code=502,
                    media_type="application/json",
                )

        try:
            response = await agent_proxy_manager.proxy_http_request(
                request, agent_id, path
            )
            # 如果是 /status 请求且状态为 waiting_confirm，添加 pending_confirm 信息
            if path == "status" and request.method == "GET":
                try:
                    import json as json_module

                    body_bytes = bytes(response.body)
                    body = json_module.loads(body_bytes.decode("utf-8"))
                    if body.get("execution_status") == "waiting_confirm":
                        # 多用户模式：获取任意活跃session的pending_confirm
                        session_id = next(
                            (
                                sid
                                for sid, auth in gateway._auth_store.items()
                                if auth and gateway._check_auth(auth)[0]
                            ),
                            None,
                        )
                        pending_confirm = (
                            input_registry.get_confirm_request(session_id)
                            if session_id
                            else None
                        )
                        if pending_confirm:
                            body["pending_confirm"] = pending_confirm
                            from starlette.responses import JSONResponse

                            return JSONResponse(
                                content=body,
                                status_code=response.status_code,
                                headers=dict(response.headers),
                            )
                except Exception as e:
                    logger.warning(
                        f"[HTTP PROXY] Failed to add pending_confirm to status: {e}"
                    )
            return response
        except AgentNotFoundError:
            logger.error(f"[HTTP PROXY] Agent not found: {agent_id}")
            return Response(
                content='{"error": "Agent not found"}',
                status_code=404,
                media_type="application/json",
            )
        except AgentNotRunningError as e:
            logger.error(f"[HTTP PROXY] Agent not running: {e}")
            return Response(
                content='{"error": "Agent not running"}',
                status_code=503,
                media_type="application/json",
            )
        except ProxyConnectionError as e:
            logger.error(f"[HTTP PROXY] Proxy connection error: {e}")
            return Response(
                content='{"error": "Proxy connection failed"}',
                status_code=502,
                media_type="application/json",
            )
        except Exception as e:
            logger.error(f"[HTTP PROXY] Unexpected error: {e}")
            return Response(
                content='{"error": "Internal error"}',
                status_code=500,
                media_type="application/json",
            )

    @app.get("/api/node/status", dependencies=[Depends(verify_token)])
    async def get_node_status() -> Dict[str, Any]:
        # 为每个节点补充 version 字段：child 由心跳上报，master 取本机运行版本
        nodes = []
        has_master = False
        for node in node_runtime.node_registry.list_all():
            item = dict(node)
            if item.get("node_id") == "master":
                item["version"] = JARVIS_VERSION
                has_master = True
            nodes.append(item)
        # master 自身不通过心跳注册，需确保其始终出现在节点列表中
        if not has_master:
            nodes.insert(
                0,
                {
                    "node_id": "master",
                    "status": "online",
                    "version": JARVIS_VERSION,
                },
            )
        # 附带配置中的默认代理节点（前端创建 Agent 时使用）
        from jarvis.jarvis_utils.config import get_global_config_data

        node_info = node_config.to_dict()
        node_info["default_proxy_node"] = str(
            get_global_config_data().get("default_proxy_node") or ""
        ).strip()
        return {
            "success": True,
            "data": {
                "node": node_info,
                "runtime_status": node_runtime.status,
                "version": JARVIS_VERSION,
                "token_sync": {
                    "last_synced_at": node_runtime.token_sync_state.last_synced_at,
                    "sync_status": node_runtime.token_sync_state.sync_status,
                    "source_node_id": node_runtime.token_sync_state.source_node_id,
                    "error_message": node_runtime.token_sync_state.error_message,
                },
                "nodes": nodes,
                "agent_routes": node_runtime.agent_route_registry.list_all(),
            },
        }

    @app.get("/api/node/secret", dependencies=[Depends(verify_token)])
    async def get_node_secret(request: Request) -> Dict[str, Any]:
        """获取节点连接私钥（仅 master 模式，需要admin:config权限）。"""
        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        if not node_config.is_master:
            return {
                "success": False,
                "error": {
                    "code": "NOT_MASTER_MODE",
                    "message": "Node secret is only available in master mode",
                },
            }

        node_secret = os.environ.get("JARVIS_NODE_SECRET")
        if not node_secret:
            return {
                "success": False,
                "error": {
                    "code": "SECRET_NOT_CONFIGURED",
                    "message": "Node secret is not configured",
                },
            }

        return {
            "success": True,
            "data": {
                "node_secret": node_secret,
            },
        }

    @app.get("/api/config/schema", dependencies=[Depends(verify_token)])
    async def get_config_schema(request: Request) -> Dict[str, Any]:
        """获取配置 JSON Schema（需要 admin:config 权限）。

        供前端「配置文件」编辑器按 Schema 动态生成表单使用。
        """
        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        try:
            import importlib.resources as resources

            try:
                schema_path = pathlib.Path(
                    str(resources.files("jarvis.jarvis_data") / "config_schema.json")
                )
            except Exception:
                schema_path = (
                    pathlib.Path(__file__).resolve().parent.parent
                    / "jarvis_data"
                    / "config_schema.json"
                )
            if not schema_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "SCHEMA_NOT_FOUND",
                        "message": f"Config schema not found: {schema_path}",
                    },
                }
            with open(schema_path, "r", encoding="utf-8") as f:
                schema = json.load(f)
            return {"success": True, "data": schema}
        except Exception as e:
            return {
                "success": False,
                "error": {
                    "code": "GET_SCHEMA_FAILED",
                    "message": str(e),
                },
            }

    def _validate_config_against_schema(
        config_data: Dict[str, Any],
    ) -> List[Dict[str, str]]:
        """用 config_schema.json 校验配置，返回错误列表（空表示通过）。

        Args:
            config_data: 待校验的完整配置字典

        Returns:
            错误列表，每项含 path 与 message；为空表示校验通过
        """
        try:
            from jarvis.jarvis_config.schema_parser import SchemaParser

            import importlib.resources as resources

            try:
                schema_path = pathlib.Path(
                    str(resources.files("jarvis.jarvis_data") / "config_schema.json")
                )
            except Exception:
                schema_path = (
                    pathlib.Path(__file__).resolve().parent.parent
                    / "jarvis_data"
                    / "config_schema.json"
                )
            if not schema_path.exists():
                return [
                    {
                        "path": "",
                        "message": f"Config schema not found: {schema_path}",
                    }
                ]

            parser = SchemaParser(str(schema_path))
            errors = parser.validate_config(config_data)
            return [{"path": e.path or "", "message": e.message} for e in errors]
        except Exception as e:
            return [{"path": "", "message": f"Schema 校验失败：{e}"}]

    @app.get("/api/nodes/{node_id}/config", dependencies=[Depends(verify_token)])
    async def get_node_config(node_id: str, request: Request) -> Dict[str, Any]:
        """获取指定节点的配置（需要admin:config权限）。"""
        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        try:
            # 检查是否是本地节点
            if node_id in (node_runtime.local_node_id, "master"):
                # 读取本地配置
                config_file = pathlib.Path.home() / ".jarvis" / "config.yaml"
                if not config_file.exists():
                    return {
                        "success": False,
                        "error": {
                            "code": "CONFIG_NOT_FOUND",
                            "message": "Config file not found",
                        },
                    }

                with open(config_file, "r", encoding="utf-8") as f:
                    config_data = yaml.safe_load(f) or {}

                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "config": config_data,
                    },
                }

            # 检查远程节点状态
            node_info = node_runtime.node_registry.get(node_id)
            if node_info is None:
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_NOT_FOUND",
                        "message": f"Node not found: {node_id}",
                    },
                }

            if node_info.status != "online":
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_OFFLINE",
                        "message": f"Node is offline: {node_id}",
                    },
                }

            # 从远程节点获取配置
            response = await node_connection_manager.send_request_to_node(
                node_id,
                CONFIG_GET_REQUEST,
                {},
                timeout=30.0,
            )

            payload = response.get("payload") or {}
            if payload.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "config": payload.get("data", {}).get("config_data", {}),
                    },
                }
            else:
                error = payload.get("error") or {}
                return {
                    "success": False,
                    "error": error,
                }
        except Exception as e:
            error_message = str(e).strip()
            if not error_message:
                if isinstance(e, TimeoutError):
                    error_message = f"Get config timed out for node: {node_id}"
                else:
                    error_message = f"Get config failed for node: {node_id}"
            logger.error(
                "[CONFIG GET] failed node_id=%s error=%s",
                node_id,
                error_message,
                exc_info=True,
            )
            return {
                "success": False,
                "error": {
                    "code": "GET_CONFIG_FAILED",
                    "message": error_message,
                },
            }

    def _reload_gateway_config() -> Tuple[bool, Optional[str]]:
        """热重载网关进程内存中的全局配置（保存配置后调用）。

        重新执行 load_config()（用户配置 + 项目配置 + 插件配置合并），
        使 llm_group / llms / llm_groups 等修改免重启生效。平台实例在
        每次调用时按全局配置现建，重载即生效。

        Returns:
            (是否成功, 失败原因)；失败不影响已落盘的配置文件。
        """
        try:
            from jarvis.jarvis_utils.utils import load_config

            load_config()
            return True, None
        except SystemExit as e:
            # load_config 在配置损坏时会 sys.exit，这里拦截转为失败状态
            return False, f"配置加载失败（进程退出码 {e}），请检查配置文件格式"
        except Exception as e:
            logger.error("[CONFIG RELOAD] failed: %s", e, exc_info=True)
            return False, str(e)

    @app.post("/api/nodes/{node_id}/config", dependencies=[Depends(verify_token)])
    async def set_node_config(
        node_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """设置指定节点的配置（需要admin:config权限）。"""
        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        try:
            config_sections = request_body.get("config_sections", [])
            config_data = request_body.get("config_data", {})

            if not config_sections:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "config_sections is required",
                    },
                }

            if not config_data:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "config_data is required",
                    },
                }

            # 用 config_schema.json 对提交的配置做 Schema 校验，防止非法格式写入导致应用无法启动
            schema_errors = _validate_config_against_schema(config_data)
            if schema_errors:
                return {
                    "success": False,
                    "error": {
                        "code": "CONFIG_SCHEMA_VALIDATION_FAILED",
                        "message": "配置不符合 Schema 规范，未写入",
                        "details": schema_errors,
                    },
                }

            # 检查是否是本地节点
            if node_id in (node_runtime.local_node_id, "master"):
                # 本地节点直接应用配置
                try:
                    config_file = pathlib.Path.home() / ".jarvis" / "config.yaml"

                    # 备份原配置文件
                    backup_file = config_file.with_suffix(".yaml.bak")
                    if config_file.exists():
                        shutil.copy2(config_file, backup_file)

                    # 读取现有配置
                    existing_config: Dict[str, Any] = {}
                    if config_file.exists():
                        with open(config_file, "r", encoding="utf-8") as f:
                            existing_config = yaml.safe_load(f) or {}

                    # 更新配置
                    updated_config = existing_config.copy()
                    for section in config_sections:
                        if section in config_data:
                            updated_config[section] = config_data[section]

                    # 保存配置
                    config_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(config_file, "w", encoding="utf-8") as f:
                        yaml.safe_dump(
                            updated_config,
                            f,
                            allow_unicode=True,
                            default_flow_style=False,
                        )

                    # 热重载网关内存配置，使新配置免重启生效。
                    # 平台实例在每次调用时按全局配置现建，重载即生效；
                    # 重载失败不影响保存结果（文件已写入），仅标记状态。
                    reload_ok, reload_error = _reload_gateway_config()
                    return {
                        "success": True,
                        "data": {
                            "node_id": node_id,
                            "message": "配置设置成功",
                            "backup_file": str(backup_file),
                            "config_reloaded": reload_ok,
                            "reload_error": reload_error,
                        },
                    }
                except Exception as e:
                    return {
                        "success": False,
                        "error": {
                            "code": "CONFIG_SET_ERROR",
                            "message": str(e),
                        },
                    }

            # 检查远程节点状态
            node_info = node_runtime.node_registry.get(node_id)
            if node_info is None:
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_NOT_FOUND",
                        "message": f"Node not found: {node_id}",
                    },
                }

            if node_info.status != "online":
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_OFFLINE",
                        "message": f"Node is offline: {node_id}",
                    },
                }

            # 发送配置设置请求到远程节点
            response = await node_connection_manager.send_request_to_node(
                node_id,
                CONFIG_SET_REQUEST,
                {
                    "config_sections": config_sections,
                    "config_data": config_data,
                },
                timeout=30.0,
            )

            payload = response.get("payload") or {}
            if payload.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "message": "配置设置成功",
                        "data": payload.get("data", {}),
                    },
                }
            else:
                error = payload.get("error") or {}
                return {
                    "success": False,
                    "error": error,
                }
        except Exception as e:
            error_message = str(e).strip()
            if not error_message:
                if isinstance(e, TimeoutError):
                    error_message = f"Set config timed out for node: {node_id}"
                else:
                    error_message = f"Set config failed for node: {node_id}"
            logger.error(
                "[CONFIG SET] failed node_id=%s error=%s",
                node_id,
                error_message,
                exc_info=True,
            )
            return {
                "success": False,
                "error": {
                    "code": "SET_CONFIG_FAILED",
                    "message": error_message,
                },
            }

    @app.post("/api/llms/{llm_name}/test", dependencies=[Depends(verify_token)])
    async def test_llm_connection(
        llm_name: str, request: Request
    ) -> Dict[str, Any]:
        """测试指定 LLM 定义的真实连通性（需要admin:config权限）。

        用配置中的 platform/model/llm_config 构造平台实例，发送一条 "ping"
        消息并消费响应，返回耗时与响应预览。真实调用付费 API，因此沿用
        admin:config 权限。
        """
        from fastapi import HTTPException
        user_info = getattr(request.state, "user_info", None)
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        from jarvis.jarvis_platform.registry import PlatformRegistry
        from jarvis.jarvis_utils.collections import CaseInsensitiveDict
        from jarvis.jarvis_utils.config import get_global_config_data
        llm_def = get_global_config_data().get("llms", {}).get(llm_name)
        if not llm_def or not isinstance(llm_def, dict):
            return {
                "success": False,
                "error": {
                    "code": "LLM_NOT_FOUND",
                    "message": f"LLM definition not found: {llm_name}",
                },
            }
        platform_name = str(llm_def.get("platform", "openai"))
        registry = PlatformRegistry.get_global_platform_registry()
        if platform_name not in registry.platforms:
            return {
                "success": False,
                "error": {
                    "code": "PLATFORM_NOT_AVAILABLE",
                    "message": f"Platform not available: {platform_name}",
                },
            }
        # 临时交换全局配置：注入仅含被测 LLM 的临时模型组并缩短请求超时，
        # 构造平台实例的窗口极短；用锁防止并发请求互相污染配置。
        original_config = dict(get_global_config_data())
        tmp_config = CaseInsensitiveDict(original_config)
        tmp_config["llm_group"] = "jarvis-test-tmp"
        tmp_config["llm_groups"] = {"jarvis-test-tmp": {"normal_llm": llm_name}}
        tmp_config["request_timeout"] = 30
        with _llm_test_config_lock:
            try:
                get_global_config_data().clear()
                get_global_config_data().update(tmp_config)
                platform = registry.create_platform(
                    platform_type="normal", silent=True
                )
            finally:
                get_global_config_data().clear()
                get_global_config_data().update(original_config)
        if platform is None:
            return {
                "success": False,
                "error": {
                    "code": "PLATFORM_CREATE_FAILED",
                    "message": f"Failed to create platform: {platform_name}",
                },
            }
        try:
            platform.set_model_name(str(llm_def.get("model", "")))
            platform.suppress_output = True
            # 缩短平台内部重试：测试连接应快速失败，而非按用户策略反复重试
            platform._retry_policy = {
                "type": "fixed",
                "delay": 0.1,
                "max_retries": 1,
            }
            start = time.monotonic()
            response_text = ""
            for tag, piece in platform.chat("ping"):
                if tag == "content":
                    response_text += piece
            elapsed_ms = int((time.monotonic() - start) * 1000)
            if not response_text.strip():
                return {
                    "success": False,
                    "error": {
                        "code": "TEST_FAILED",
                        "message": "模型返回空响应",
                    },
                }
            return {
                "success": True,
                "data": {
                    "elapsed_ms": elapsed_ms,
                    "model": str(llm_def.get("model", "")),
                    "platform": platform_name,
                    "response_preview": response_text[:200],
                },
            }
        except Exception as e:
            error_message = str(e).strip() or f"Test failed for llm: {llm_name}"
            logger.error(
                "[LLM TEST] failed llm=%s error=%s", llm_name, error_message
            )
            return {
                "success": False,
                "error": {
                    "code": "TEST_FAILED",
                    "message": error_message,
                },
            }

    @app.post("/api/service/restart", dependencies=[Depends(verify_token)])
    async def restart_service(
        request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """请求 jarvis-service 重启服务（需要admin:config权限）。"""
        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        # 跨节点代理请求的 admin:config 权限已由 master 统一校验
        # （子节点本地无 auth 数据，无法独立判定），此处不再重复校验。
        trusted_proxy = bool(getattr(request.state, "trusted_proxy", False))
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not trusted_proxy
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        try:
            target_node_id = str(request_body.get("node_id") or "").strip()
            restart_frontend = bool(request_body.get("restart_frontend", True))

            # 如果指定了远端节点，转发重启请求
            if target_node_id and target_node_id not in (
                node_runtime.local_node_id,
                "master",
            ):
                node_info = node_runtime.node_registry.get(target_node_id)
                if node_info is None:
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_NOT_FOUND",
                            "message": f"Node not found: {target_node_id}",
                        },
                    }
                if node_info.status != "online":
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_OFFLINE",
                            "message": f"Node is offline: {target_node_id}",
                        },
                    }
                response = await node_connection_manager.send_request_to_node(
                    target_node_id,
                    SERVICE_RESTART_REQUEST,
                    {"restart_frontend": restart_frontend},
                    timeout=30.0,
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "RESTART_FAILED"),
                            "message": error.get("message", "Remote restart failed"),
                        },
                    }
                return {
                    "success": True,
                    "data": {
                        "node_id": target_node_id,
                        "message": f"已请求节点 {target_node_id} 重启服务",
                    },
                }

            # 本地重启
            lock_file_path = get_single_instance_lock_path()
            if not lock_file_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "UNSUPPORTED",
                        "message": "当前环境不支持重启：未检测到 jarvis-service 锁文件",
                    },
                }

            service_pid_text = lock_file_path.read_text(encoding="utf-8").strip()
            if not service_pid_text:
                return {
                    "success": False,
                    "error": {
                        "code": "UNSUPPORTED",
                        "message": "当前环境不支持重启：未检测到 service PID",
                    },
                }

            service_pid = int(service_pid_text)
            # 重启会终止当前网关进程，若立即发送信号，HTTP 响应来不及写回客户端，
            # 前端会收到 502/连接中断（误判为重启失败）。因此延迟一段时间再触发重启，
            # 确保响应先返回。
            restart_delay_seconds = 1.0
            # 根据 restart_frontend 参数选择信号
            # Linux: SIGUSR1/SIGUSR2
            # Windows: 通过 TCP 命令通道发送重启命令
            if sys.platform != "win32":
                # SIGUSR1: 重启所有服务（包括前端）
                # SIGUSR2: 只重启网关服务
                signal_to_send = signal.SIGUSR1 if restart_frontend else signal.SIGUSR2
                signal_name = "SIGUSR1" if restart_frontend else "SIGUSR2"
                asyncio.get_running_loop().call_later(
                    restart_delay_seconds, os.kill, service_pid, signal_to_send
                )
            else:
                # Windows: 通过 TCP 命令通道发送重启命令
                import socket as socket_module

                command = "RESTART_ALL" if restart_frontend else "RESTART_GATEWAY_ONLY"

                def _send_restart_command() -> None:
                    try:
                        sock = socket_module.socket(
                            socket_module.AF_INET, socket_module.SOCK_STREAM
                        )
                        sock.connect(("127.0.0.1", _RESTART_COMMAND_TCP_PORT))
                        sock.sendall(command.encode("utf-8") + b"\n")
                        sock.close()
                    except Exception as e:
                        logger.warning(f"Failed to send restart command via TCP: {e}")

                asyncio.get_running_loop().call_later(
                    restart_delay_seconds, _send_restart_command
                )
                signal_name = command
            message = (
                "已请求 jarvis-service 重启所有服务"
                if restart_frontend
                else "已请求 jarvis-service 只重启网关服务（前端保持运行）"
            )
            return {
                "success": True,
                "data": {
                    "pid": service_pid,
                    "signal": signal_name,
                    "message": message,
                },
            }
        except (ValueError, ProcessLookupError):
            return {
                "success": False,
                "error": {
                    "code": "UNSUPPORTED",
                    "message": "当前环境不支持重启：未通过 jarvis-service 启动",
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {
                    "code": "PERMISSION_DENIED",
                    "message": "无权限向 jarvis-service 发送重启信号",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/nodes/{node_id}/code-update", dependencies=[Depends(verify_token)])
    async def node_code_update(node_id: str, request: Request) -> Dict[str, Any]:
        """更新指定节点的代码到 main 分支（需要admin:config权限）。"""
        import subprocess

        from fastapi import HTTPException

        user_info = getattr(request.state, "user_info", None)
        if (
            user_info
            and user_info.get("user_id") != "system"
            and not permission_manager.check_permission(
                user_info["user_id"], "admin:config"
            )
        ):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied: admin:config",
                },
            )
        try:
            # 检查是否是本地节点
            if node_id in (node_runtime.local_node_id, "master"):
                # 本地节点直接执行更新。
                # 必须显式指定 cwd 为 Jarvis 源码目录：网关进程的工作目录是用户
                # 启动时的目录（可能是任意非仓库目录），不指定 cwd 会让 git 在
                # 非仓库目录下执行并报 "不是git仓库"。
                from jarvis.jarvis_utils.template_utils import get_jarvis_src_dir

                src_dir = get_jarvis_src_dir()
                try:
                    result = subprocess.run(
                        ["git", "pull", "origin", "main"],
                        cwd=src_dir,
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    if result.returncode == 0:
                        # 代码更新成功后自动重装依赖（与远程节点 code-update 流程一致）。
                        # 失败仅告警，不改变 code-update 的 success 判定。
                        deps_reinstall = {}
                        try:
                            from jarvis.jarvis_utils import git_utils

                            is_child = bool(
                                getattr(
                                    getattr(node_runtime, "config", None),
                                    "is_child",
                                    False,
                                )
                            )
                            deps_reinstall = git_utils.reinstall_deps_after_update(
                                src_dir,
                                include_frontend=not is_child,
                            )
                        except Exception as exc:  # 失败仅警告，不影响主流程
                            logger.warning(
                                "[CODE UPDATE] local deps reinstall failed node_id=%s error=%s",
                                node_id,
                                exc,
                            )
                            deps_reinstall = {
                                "uv": {
                                    "attempted": False,
                                    "method": "skipped",
                                    "success": False,
                                    "detail": f"依赖重装异常: {exc}",
                                },
                                "npm": {
                                    "attempted": False,
                                    "success": False,
                                    "detail": f"依赖重装异常: {exc}",
                                },
                            }
                        return {
                            "success": True,
                            "data": {
                                "node_id": node_id,
                                "message": "代码更新成功",
                                "output": result.stdout,
                                "deps_reinstall": deps_reinstall,
                            },
                        }
                    else:
                        return {
                            "success": False,
                            "error": {
                                "code": "UPDATE_FAILED",
                                "message": result.stderr or "代码更新失败",
                            },
                        }
                except subprocess.TimeoutExpired:
                    return {
                        "success": False,
                        "error": {
                            "code": "TIMEOUT",
                            "message": "代码更新超时",
                        },
                    }
                except Exception as e:
                    return {
                        "success": False,
                        "error": {
                            "code": "UPDATE_FAILED",
                            "message": str(e),
                        },
                    }

            # 检查远程节点状态
            node_info = node_runtime.node_registry.get(node_id)
            if node_info is None:
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_NOT_FOUND",
                        "message": f"Node not found: {node_id}",
                    },
                }

            if node_info.status != "online":
                return {
                    "success": False,
                    "error": {
                        "code": "NODE_OFFLINE",
                        "message": f"Node is offline: {node_id}",
                    },
                }

            # 发送更新请求到远程节点
            response = await node_connection_manager.send_request_to_node(
                node_id,
                CODE_UPDATE_TO_MAIN_REQUEST,
                {},
                timeout=60.0,
            )

            payload = response.get("payload") or {}
            if payload.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "message": "代码更新成功",
                        "output": payload.get("data", {}).get("message", ""),
                    },
                }
            else:
                return {
                    "success": False,
                    "error": {
                        "code": "UPDATE_FAILED",
                        "message": payload.get("error", {}).get(
                            "message", "代码更新失败"
                        ),
                    },
                }
        except Exception as e:
            error_message = str(e).strip()
            if not error_message:
                if isinstance(e, TimeoutError):
                    error_message = f"Code update timed out for node: {node_id}"
                else:
                    error_message = f"Code update failed for node: {node_id}"
            logger.error(
                "[CODE UPDATE] failed node_id=%s error=%s",
                node_id,
                error_message,
                exc_info=True,
            )
            return {
                "success": False,
                "error": {
                    "code": "UPDATE_FAILED",
                    "message": error_message,
                },
            }

    def _resolve_proxy_node(raw_proxy_node: Any) -> Optional[str]:
        """解析创建 Agent 时使用的代理节点。

        优先级：调用方显式指定 > 配置文件中的 default_proxy_node > 无代理。

        说明：default_proxy_node 此前仅由前端在创建 Agent 时读取并回填，
        任何绕过前端 UI 的创建路径（插件、脚本、定时任务、直接调 API）都
        拿不到默认值，导致 LLM 调用静默走直连。此处下沉到后端做统一兜底，
        使所有创建路径行为一致。

        三态语义（关键）：
        - raw_proxy_node 为 None（字段未传）→ 视为"未指定"，回落到 default_proxy_node；
        - raw_proxy_node 为空字符串/空白（显式选择"无代理"）→ 直接返回 None，
          不再回填默认值，保证前端 UI 上的"无代理"选项真实生效；
        - 非空 → 使用调用方显式指定的节点。

        不校验代理节点是否在线：Agent 可能创建在别的节点上，且代理节点
        短暂离线时仍应允许 Agent 启动（待其上线后 LLM 自然可用）。
        但若配置的节点不在已知节点列表中，记录告警便于排查配置错误。
        """
        if raw_proxy_node is not None:
            explicit = str(raw_proxy_node).strip()
            # 显式传了空值（"" / 空白）→ 调用方明确要求"无代理"，不回填默认值
            return explicit or None
        try:
            from jarvis.jarvis_utils.config import get_global_config_data

            configured = str(
                get_global_config_data().get("default_proxy_node") or ""
            ).strip()
        except Exception as exc:  # 配置读取失败不应阻断创建流程
            logger.warning("[PROXY NODE] 读取 default_proxy_node 失败: %s", exc)
            return None
        if not configured:
            return None
        try:
            known_nodes = {
                str(n.get("node_id") or "").strip()
                for n in node_runtime.node_registry.list_all()
                if isinstance(n, dict)
            }
            # master 自身不通过心跳注册，需单独补上
            known_nodes.add("master")
            known_nodes.discard("")
            if known_nodes and configured not in known_nodes:
                logger.warning(
                    "[PROXY NODE] default_proxy_node=%s 不在已知节点列表中 "
                    "(已知: %s)，仍按配置使用，请确认节点是否已注册",
                    configured,
                    ", ".join(sorted(known_nodes)),
                )
        except Exception as exc:
            logger.debug("[PROXY NODE] 校验代理节点失败（忽略）: %s", exc)
        return configured

    def _normalize_optional_text(value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    def _normalize_filter_list(value: Any) -> Optional[str]:
        """把工具/规则过滤参数规整为逗号分隔字符串（支持 list 或 str）。"""
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            items = [str(item).strip() for item in value if str(item).strip()]
            return ",".join(items) or None
        text = str(value).strip()
        return text or None

    # HTTP API：创建 Agent（需要认证）
    @app.post("/api/agents", dependencies=[Depends(verify_token)])
    async def create_agent(
        request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """创建 Agent。"""
        try:
            # 从认证信息获取owner_id
            user_info = getattr(request.state, "user_info", None)
            if user_info and user_info.get("user_id"):
                owner_id = user_info["user_id"]
            else:
                owner_id = request_body.get("owner_id")
            agent_type = request_body.get("agent_type")
            working_dir = request_body.get("working_dir")
            name = request_body.get("name")
            llm_group = request_body.get("llm_group", "default")
            tool_group = request_body.get("tool_group", "default")
            config_file = request_body.get("config_file")
            task = request_body.get("task")
            additional_args = request_body.get("additional_args")
            # 前端以 JSON 字符串形式提交 additional_args（如 {"role": "id"}），
            # 统一解析为 dict，供 agent_manager._build_command 转成 --key value。
            if isinstance(additional_args, str):
                try:
                    parsed_additional_args = json.loads(additional_args)
                    additional_args = (
                        parsed_additional_args
                        if isinstance(parsed_additional_args, dict)
                        else None
                    )
                except (json.JSONDecodeError, TypeError):
                    additional_args = None
            elif not isinstance(additional_args, dict):
                additional_args = None
            system_prompt = _normalize_optional_text(request_body.get("system_prompt"))
            tool_allow = _normalize_filter_list(request_body.get("tool_allow"))
            tool_deny = _normalize_filter_list(request_body.get("tool_deny"))
            rule_allow = _normalize_filter_list(request_body.get("rule_allow"))
            rule_deny = _normalize_filter_list(request_body.get("rule_deny"))
            worktree = bool(request_body.get("worktree", False))
            quick_mode = bool(request_body.get("quick_mode", False))
            restore_session = request_body.get("restore_session")
            # 确保 restore_session 是布尔值或字符串
            if isinstance(restore_session, str):
                # 如果是字符串，保持原样（指定文件路径）
                pass
            elif restore_session:
                # 如果是真值（如 True），转换为布尔值
                restore_session = True
            else:
                # 如果是假值（如 False, None），转换为 False
                restore_session = False
            no_interaction_mode = bool(request_body.get("no_interaction_mode", False))
            proxy_node = _resolve_proxy_node(request_body.get("proxy_node"))
            access_acl = request_body.get("access_acl")
            target_node_id = str(request_body.get("node_id") or "").strip()

            if not agent_type:
                return {
                    "success": False,
                    "error": {
                        "code": "MISSING_AGENT_TYPE",
                        "message": "agent_type is required",
                    },
                }
            if not working_dir:
                return {
                    "success": False,
                    "error": {
                        "code": "MISSING_WORKING_DIR",
                        "message": "working_dir is required",
                    },
                }

            # 验证无交互模式：必须提供 task
            if no_interaction_mode and not task:
                return {
                    "success": False,
                    "error": {
                        "code": "MISSING_TASK",
                        "message": "task is required when no_interaction_mode is enabled",
                    },
                }

            resolved_target_node = target_node_id or node_runtime.local_node_id

            # 权限校验：创建 Agent 需要 agent:create 权限（system/admin 由 _check_permission 内部放行）。
            # 仅在 master 上执行：子节点本地没有 auth 数据（权限数据不同步），无法独立判定；
            # 跨节点请求的权限已由 master 在转发前统一把关，故子节点信任 master 的判定，不再重复校验。
            if (
                node_config.is_master
                and user_info
                and user_info.get("user_id") != "system"
            ):
                if _check_permission(user_info, "agent:create"):
                    return {
                        "success": False,
                        "error": {
                            "code": "PERMISSION_DENIED",
                            "message": "Permission denied: agent:create",
                        },
                    }

            # 节点访问校验：仅在 master 上执行。
            # 子节点本地没有 auth 数据（权限数据不同步），无法独立判定；
            # 跨节点请求的权限已由 master 在转发前统一把关，
            # 故子节点信任 master 的判定，不再重复校验。
            if (
                node_config.is_master
                and owner_id
                and owner_id != "system"
                and permission_manager
            ):
                if not permission_manager.check_node_access(
                    owner_id, resolved_target_node
                ):
                    return {
                        "success": False,
                        "error": {
                            "code": "PERMISSION_DENIED",
                            "message": f"Permission denied: no access to node {resolved_target_node}",
                        },
                    }

            if resolved_target_node not in (node_runtime.local_node_id, "master"):
                node_info = node_runtime.node_registry.get(resolved_target_node)
                if node_info is None:
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_NOT_FOUND",
                            "message": f"Node not found: {resolved_target_node}",
                        },
                    }
                if node_info.status != "online":
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_OFFLINE",
                            "message": f"Node is offline: {resolved_target_node}",
                        },
                    }
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    AGENT_CREATE_REQUEST,
                    {
                        "agent_type": agent_type,
                        "working_dir": working_dir,
                        "name": name,
                        "llm_group": llm_group,
                        "tool_group": tool_group,
                        "config_file": config_file,
                        "task": task,
                        "additional_args": additional_args,
                        "worktree": worktree,
                        "quick_mode": quick_mode,
                        "restore_session": restore_session,
                        "no_interaction_mode": no_interaction_mode,
                        "proxy_node": proxy_node,
                        "owner_id": owner_id,
                        "access_acl": access_acl,
                        "system_prompt": system_prompt,
                        "tool_allow": tool_allow,
                        "tool_deny": tool_deny,
                        "rule_allow": rule_allow,
                        "rule_deny": rule_deny,
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "AGENT_CREATE_FAILED"),
                            "message": error.get(
                                "message", "Remote agent creation failed"
                            ),
                        },
                    }
                agent_info = payload.get("agent_info") or {}
                node_runtime.agent_route_registry.register(
                    AgentRouteInfo(
                        agent_id=agent_info["agent_id"],
                        node_id=resolved_target_node,
                        status=agent_info.get("status", "running"),
                        working_dir=agent_info.get("working_dir"),
                        port=agent_info.get("port"),
                    )
                )
                return {"success": True, "data": agent_info}

            # 从环境变量获取当前 Token 并传递给 Agent
            auth_token = os.environ.get("JARVIS_AUTH_TOKEN")

            agent_info = agent_manager.create_agent(
                auth_token=auth_token,
                agent_type=agent_type,
                working_dir=working_dir,
                name=name,
                llm_group=llm_group,
                tool_group=tool_group,
                config_file=config_file,
                task=task,
                additional_args=additional_args,
                worktree=worktree,
                node_id=node_runtime.local_node_id,
                quick_mode=quick_mode,
                restore_session=restore_session,
                no_interaction_mode=no_interaction_mode,
                proxy_node=proxy_node,
                owner_id=owner_id,
                access_acl=access_acl,
                system_prompt=system_prompt,
                tool_allow=tool_allow,
                tool_deny=tool_deny,
                rule_allow=rule_allow,
                rule_deny=rule_deny,
            )
            node_runtime.agent_route_registry.register(
                AgentRouteInfo(
                    agent_id=agent_info["agent_id"],
                    node_id=agent_info.get("node_id", node_runtime.local_node_id),
                    status=agent_info.get("status", "running"),
                    working_dir=agent_info.get("working_dir"),
                    port=agent_info.get("port"),
                )
            )

            return {"success": True, "data": agent_info}
        except ValueError as e:
            return {
                "success": False,
                "error": {"code": "INVALID_ARGUMENT", "message": str(e)},
            }
        except RuntimeError as e:
            return {
                "success": False,
                "error": {"code": "START_FAILED", "message": str(e)},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：获取 Agent 列表
    @app.get("/api/agents", dependencies=[Depends(verify_token)])
    async def get_agents(request: Request) -> Dict[str, Any]:
        """获取 Agent 列表（按用户权限过滤）。"""
        try:
            agents = agent_manager.get_agent_list()
            user_info = getattr(request.state, "user_info", None)
            user_id = user_info.get("user_id") if user_info else None
            known_agent_ids: set[str] = set()
            for agent in agents:
                agent_id = str(agent.get("agent_id") or "")
                if agent_id:
                    known_agent_ids.add(agent_id)
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    agent.setdefault("node_id", route.node_id)
                else:
                    agent.setdefault("node_id", node_runtime.local_node_id)

            for node_info in node_runtime.node_registry.list_all():
                node_id = str((node_info or {}).get("node_id") or "")
                node_status = str((node_info or {}).get("status") or "")
                if node_id == node_runtime.local_node_id or node_status != "online":
                    continue
                try:
                    response = await node_connection_manager.send_request_to_node(
                        node_id,
                        AGENT_LIST_REQUEST,
                        {},
                        timeout=10.0,
                    )
                    payload = response.get("payload") or {}
                    if not payload.get("success"):
                        logger.warning(
                            "[AGENTS] remote list failed node_id=%s error=%s",
                            node_id,
                            (payload.get("error") or {}).get("message"),
                        )
                        continue
                    for agent in payload.get("agents") or []:
                        agent_id = str((agent or {}).get("agent_id") or "")
                        if not agent_id or agent_id in known_agent_ids:
                            continue
                        agents.append(agent)
                        known_agent_ids.add(agent_id)
                        # 顺带恢复 agent 路由（master 重启后 registry 为内存态会丢失），
                        # 使不带 node_id 的 PATCH（如 agent 上报模型组切换）能正确转发到所属 child。
                        if node_runtime.agent_route_registry.get(agent_id) is None:
                            node_runtime.agent_route_registry.register(
                                AgentRouteInfo(
                                    agent_id=agent_id,
                                    node_id=str(
                                        (agent or {}).get("node_id") or node_id
                                    ),
                                    status=str(
                                        (agent or {}).get("status") or "running"
                                    ),
                                    working_dir=(agent or {}).get("working_dir"),
                                    port=(agent or {}).get("port"),
                                )
                            )
                except Exception as exc:
                    logger.warning(
                        "[AGENTS] remote list request failed node_id=%s error=%s",
                        node_id,
                        exc,
                    )
            # 按用户权限过滤：非system用户只能看到自己owner的或ACL中有read权限的
            logger.debug(
                "[AGENTS] Filtering: user_id=%s, user_info=%s, total_agents=%d",
                user_id,
                user_info,
                len(agents),
            )
            if user_id and user_id != "system":
                # is_admin用户可见所有agent
                is_admin = (user_info or {}).get("is_admin", False)
                logger.debug(
                    "[AGENTS] is_admin=%s, has_agent_read=%s",
                    is_admin,
                    permission_manager.check_permission(user_id, "agent:read"),
                )
                if not is_admin:
                    # 检查用户是否有agent:read组权限（可看所有agent）
                    has_agent_read = permission_manager.check_permission(
                        user_id, "agent:read"
                    )
                    if not has_agent_read:
                        filtered = []
                        for agent in agents:
                            agent_id = agent.get("agent_id", "")
                            owner_id = agent.get("owner_id")
                            # owner可见
                            if owner_id == user_id:
                                filtered.append(agent)
                                continue
                            # ACL中有read权限可见
                            access_acl = agent.get("access_acl") or {}
                            if user_id in (access_acl.get("read") or []):
                                filtered.append(agent)
                                continue
                        agents = filtered
                logger.debug(
                    "[AGENTS] After filtering: %d agents for user_id=%s",
                    len(agents),
                    user_id,
                )
            return {"success": True, "data": agents}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：获取模型组列表
    def _reload_model_groups_config() -> Dict[str, Any]:
        """重新加载模型组相关配置，不影响全局配置。"""
        try:
            # 查找并加载配置文件

            # 获取用户主目录的配置文件
            user_config_path = os.path.expanduser("~/.jarvis/config.yaml")
            config_files = []

            # 添加用户配置文件（如果存在）
            if os.path.exists(user_config_path):
                config_files.append(user_config_path)

            # 查找项目配置文件
            project_config_files = _find_all_config_files(os.getcwd())
            config_files.extend(project_config_files)

            if not config_files:
                return {}

            # 合并配置（项目配置覆盖用户配置）
            _, merged_config = _merge_configs(config_files)
            return merged_config

        except Exception:
            # 如果重新加载失败，返回空配置
            return {}

    @app.get("/api/model-groups", dependencies=[Depends(verify_token)])
    async def get_model_groups() -> Dict[str, Any]:
        """获取模型组列表。"""
        try:
            # 每次请求都重新加载配置，确保获取最新数据
            config = _reload_model_groups_config()
            llm_groups = config.get("llm_groups", {})
            llms = config.get("llms", {})
            default_llm_group = config.get("llm_group", "")

            if not isinstance(llm_groups, dict) or not llm_groups:
                return {
                    "success": True,
                    "data": [],
                    "default_llm_group": default_llm_group,
                }

            # 转换格式: llm_groups 和 llms -> list of dict
            data = []
            for group_name, group_config in llm_groups.items():
                if not isinstance(group_config, dict):
                    continue

                # 获取各平台的模型配置
                smart_llm_ref = group_config.get("smart_llm", "")
                normal_llm_ref = group_config.get("normal_llm", "")
                cheap_llm_ref = group_config.get("cheap_llm", "")
                eval_llm_ref = group_config.get("eval_llm", "")

                # 从 llms 中获取实际模型名称
                smart_model = "-"
                normal_model = "-"
                cheap_model = "-"
                eval_model = "-"

                if isinstance(llms, dict):
                    if smart_llm_ref and smart_llm_ref in llms:
                        smart_config = llms[smart_llm_ref]
                        if isinstance(smart_config, dict):
                            smart_model = str(smart_config.get("model", smart_llm_ref))

                    if normal_llm_ref and normal_llm_ref in llms:
                        normal_config = llms[normal_llm_ref]
                        if isinstance(normal_config, dict):
                            normal_model = str(
                                normal_config.get("model", normal_llm_ref)
                            )

                    if cheap_llm_ref and cheap_llm_ref in llms:
                        cheap_config = llms[cheap_llm_ref]
                        if isinstance(cheap_config, dict):
                            cheap_model = str(cheap_config.get("model", cheap_llm_ref))

                    if eval_llm_ref and eval_llm_ref in llms:
                        eval_config = llms[eval_llm_ref]
                        if isinstance(eval_config, dict):
                            eval_model = str(eval_config.get("model", eval_llm_ref))

                data.append(
                    {
                        "name": group_name,
                        "smart_model": smart_model,
                        "normal_model": normal_model,
                        "cheap_model": cheap_model,
                        "eval_model": eval_model,
                    }
                )

            return {
                "success": True,
                "data": data,
                "default_llm_group": default_llm_group,
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：停止 Agent
    @app.delete("/api/agents/{agent_id}/stop", dependencies=[Depends(verify_token)])
    async def stop_agent(agent_id: str, request: Request) -> Dict[str, Any]:
        """停止 Agent。"""
        # 权限检查：只有owner或admin可以停止Agent
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    if not permission_manager.check_permission(
                        user_info["user_id"], "agent:delete"
                    ):
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "You can only stop your own agents",
                            },
                        }
        try:
            route = node_runtime.agent_route_registry.get(agent_id)
            if route is not None and route.node_id not in (
                node_runtime.local_node_id,
                "master",
            ):
                response = await node_connection_manager.send_request_to_node(
                    route.node_id,
                    AGENT_STOP_REQUEST,
                    {"agent_id": agent_id},
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "AGENT_STOP_FAILED"),
                            "message": error.get("message", "Remote agent stop failed"),
                        },
                    }
                return {"success": True, "data": payload.get("result")}
            # Try local first
            try:
                result = agent_manager.stop_agent(agent_id)
                return {"success": True, "data": result}
            except (KeyError, Exception):
                pass
            # Not found locally and not in route registry — try all online child nodes
            for node_info in node_runtime.node_registry.list_all():
                nid = str((node_info or {}).get("node_id") or "")
                nst = str((node_info or {}).get("status") or "")
                if nid == node_runtime.local_node_id or nst != "online":
                    continue
                try:
                    response = await node_connection_manager.send_request_to_node(
                        nid,
                        AGENT_STOP_REQUEST,
                        {"agent_id": agent_id},
                        timeout=10.0,
                    )
                    payload = response.get("payload") or {}
                    if payload.get("success"):
                        return {"success": True, "data": payload.get("result")}
                except Exception as e:
                    save_exception(
                        e,
                        module="jarvis_web_gateway.app",
                        function="_reload_model_groups_config",
                    )
                    pass
            return {
                "success": False,
                "error": {
                    "code": "AGENT_NOT_FOUND",
                    "message": f"Agent not found: {agent_id}",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：更新 Agent（重命名）
    @app.patch("/api/agents/{agent_id}", dependencies=[Depends(verify_token)])
    async def patch_agent(
        agent_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """更新 Agent 信息（支持重命名、模型组、代理节点）。"""
        # 权限检查：只有owner或admin可以更新Agent
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    if not permission_manager.check_permission(
                        user_info["user_id"], "agent:delete"
                    ):
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "You can only update your own agents",
                            },
                        }
        try:
            name = request_body.get("name")
            llm_group = request_body.get("llm_group")
            proxy_node = request_body.get("proxy_node")
            target_node_id = str(request_body.get("node_id") or "").strip()

            if name is not None and not isinstance(name, str):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": "name must be a string or null",
                    },
                }
            if llm_group is not None and not isinstance(llm_group, str):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": "llm_group must be a string",
                    },
                }
            if proxy_node is not None and not isinstance(proxy_node, str):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": "proxy_node must be a string",
                    },
                }

            resolved_target_node = target_node_id
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()
                else:
                    # route 丢失（如 master 重启后内存态 registry 为空）时，
                    # 向在线 child 广播查询该 agent 归属，找到则注册路由并转发；
                    # 找不到则保持原逻辑（走本机 update，最终 AGENT_NOT_FOUND）。
                    for node_info in node_runtime.node_registry.list_all():
                        node_id = str((node_info or {}).get("node_id") or "")
                        node_status = str((node_info or {}).get("status") or "")
                        if (
                            node_id == node_runtime.local_node_id
                            or node_status != "online"
                        ):
                            continue
                        try:
                            list_response = (
                                await node_connection_manager.send_request_to_node(
                                    node_id,
                                    AGENT_LIST_REQUEST,
                                    {},
                                    timeout=10.0,
                                )
                            )
                            list_payload = list_response.get("payload") or {}
                            if not list_payload.get("success"):
                                continue
                            for candidate in list_payload.get("agents") or []:
                                candidate_id = str(
                                    (candidate or {}).get("agent_id") or ""
                                )
                                if candidate_id != agent_id:
                                    continue
                                node_runtime.agent_route_registry.register(
                                    AgentRouteInfo(
                                        agent_id=agent_id,
                                        node_id=str(
                                            (candidate or {}).get("node_id") or node_id
                                        ),
                                        status=str(
                                            (candidate or {}).get("status") or "running"
                                        ),
                                        working_dir=(candidate or {}).get(
                                            "working_dir"
                                        ),
                                        port=(candidate or {}).get("port"),
                                    )
                                )
                                resolved_target_node = str(
                                    (candidate or {}).get("node_id") or node_id
                                )
                                break
                        except Exception:
                            continue
                        if resolved_target_node:
                            break

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                update_body: Dict[str, Any] = {}
                if name is not None:
                    update_body["name"] = name
                if llm_group is not None:
                    update_body["llm_group"] = llm_group
                if proxy_node is not None:
                    update_body["proxy_node"] = proxy_node
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "PATCH",
                        "path": f"agents/{agent_id}",
                        "query": "",
                        "headers": {"content-type": "application/json"},
                        "body": json.dumps(update_body),
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "AGENT_UPDATE_FAILED"),
                            "message": error.get(
                                "message", "Remote agent update failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return json.loads(body)  # type: ignore[no-any-return]

            if llm_group is not None or proxy_node is not None:
                result = agent_manager.update_agent_runtime_config(
                    agent_id, llm_group=llm_group, proxy_node=proxy_node
                )
            else:
                result = agent_manager.rename_agent(agent_id, name)
            return {"success": True, "data": result}
        except KeyError as e:
            return {
                "success": False,
                "error": {"code": "AGENT_NOT_FOUND", "message": str(e)},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：更新 Agent 访问控制
    @app.put("/api/agents/{agent_id}/access", dependencies=[Depends(verify_token)])
    async def update_agent_access(
        agent_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """更新 Agent 的访问控制列表（仅 owner 可操作）。"""
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    return {
                        "success": False,
                        "error": {
                            "code": "FORBIDDEN",
                            "message": "Only the agent owner can update access control",
                        },
                    }

        access_acl = request_body.get("access_acl")
        if access_acl is not None and not isinstance(access_acl, dict):
            return {
                "success": False,
                "error": {
                    "code": "INVALID_ARGUMENT",
                    "message": "access_acl must be a dict",
                },
            }

        try:
            result = agent_manager.update_agent_access(agent_id, access_acl or {})
            return {"success": True, "data": result}
        except KeyError as e:
            return {
                "success": False,
                "error": {"code": "AGENT_NOT_FOUND", "message": str(e)},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.delete("/api/agents/{agent_id}", dependencies=[Depends(verify_token)])
    async def delete_agent(
        agent_id: str, request: Request, node_id: str = ""
    ) -> Dict[str, Any]:
        """删除 Agent。"""
        # 权限检查：只有owner或admin可以删除Agent
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    if not permission_manager.check_permission(
                        user_info["user_id"], "agent:delete"
                    ):
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "You can only delete your own agents",
                            },
                        }
        try:
            resolved_target_node = str(node_id or "").strip()
            route = node_runtime.agent_route_registry.get(agent_id)
            if not resolved_target_node and route is not None:
                resolved_target_node = str(route.node_id or "").strip()
            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    AGENT_DELETE_REQUEST,
                    {"agent_id": agent_id},
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "AGENT_DELETE_FAILED"),
                            "message": error.get(
                                "message", "Remote agent delete failed"
                            ),
                        },
                    }
                node_runtime.agent_route_registry.remove(agent_id)
                return {"success": True, "data": payload.get("result")}
            # Try local first
            try:
                result = agent_manager.delete_agent(agent_id)
                node_runtime.agent_route_registry.remove(agent_id)
                return {"success": True, "data": result}
            except (KeyError, Exception):
                pass
            # Not found locally and not in route registry — try all online child nodes
            for node_info in node_runtime.node_registry.list_all():
                nid = str((node_info or {}).get("node_id") or "")
                nst = str((node_info or {}).get("status") or "")
                if nid == node_runtime.local_node_id or nst != "online":
                    continue
                try:
                    response = await node_connection_manager.send_request_to_node(
                        nid,
                        AGENT_DELETE_REQUEST,
                        {"agent_id": agent_id},
                        timeout=10.0,
                    )
                    payload = response.get("payload") or {}
                    if payload.get("success"):
                        node_runtime.agent_route_registry.remove(agent_id)
                        return {"success": True, "data": payload.get("result")}
                except Exception as e:
                    save_exception(
                        e,
                        module="jarvis_web_gateway.app",
                        function="_reload_model_groups_config",
                    )
                    pass
            return {
                "success": False,
                "error": {
                    "code": "AGENT_NOT_FOUND",
                    "message": f"Agent not found: {agent_id}",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：Agent 无损重生（保存会话→删除→重建）
    @app.post("/api/agents/{agent_id}/regenerate", dependencies=[Depends(verify_token)])
    async def regenerate_agent(
        agent_id: str, request: Request, node_id: str = ""
    ) -> Dict[str, Any]:
        """无损重生 Agent：网关侧完成保存会话→删除→重建整个流程。

        重生后 agent_id 不变，仅 port 可能变化；由网关完成所有流程，
        使 Agent 能够无损重生自己而不中断流程。
        """
        # 权限检查：只有 owner 或 admin 可以重生 Agent
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    if not permission_manager.check_permission(
                        user_info["user_id"], "agent:delete"
                    ):
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "You can only regenerate your own agents",
                            },
                        }
        try:
            resolved_target_node = str(node_id or "").strip()
            route = node_runtime.agent_route_registry.get(agent_id)
            if not resolved_target_node and route is not None:
                resolved_target_node = str(route.node_id or "").strip()
            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    AGENT_REGENERATE_REQUEST,
                    {"agent_id": agent_id},
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "AGENT_REGENERATE_FAILED"),
                            "message": error.get(
                                "message", "Remote agent regenerate failed"
                            ),
                        },
                    }
                # 远程重生后 port 可能变化，重新注册路由
                result = payload.get("result") or {}
                new_agent = result.get("new_agent") or {}
                if new_agent.get("agent_id"):
                    node_runtime.agent_route_registry.register(
                        AgentRouteInfo(
                            agent_id=new_agent["agent_id"],
                            node_id=new_agent.get("node_id", resolved_target_node),
                            status=new_agent.get("status", "running"),
                            working_dir=new_agent.get("working_dir"),
                            port=new_agent.get("port"),
                        )
                    )
                return {"success": True, "data": result}
            # 本地重生
            result = agent_manager.regenerate_agent(agent_id)
            new_agent = result.get("new_agent") or {}
            if new_agent.get("agent_id"):
                node_runtime.agent_route_registry.register(
                    AgentRouteInfo(
                        agent_id=new_agent["agent_id"],
                        node_id=new_agent.get("node_id", node_runtime.local_node_id),
                        status=new_agent.get("status", "running"),
                        working_dir=new_agent.get("working_dir"),
                        port=new_agent.get("port"),
                    )
                )
            return {"success": True, "data": result}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：Agent 分叉（保存会话→按原配置新建，原 Agent 不退出）
    @app.post("/api/agents/{agent_id}/fork", dependencies=[Depends(verify_token)])
    async def fork_agent(
        agent_id: str,
        request: Request,
        node_id: str = "",
        name: str = "",
    ) -> Dict[str, Any]:
        """分叉 Agent：保存当前会话后按原配置新建一个 Agent，原 Agent 继续运行。

        与 regenerate 类似，但不会删除原 Agent。新 Agent 使用保存的会话恢复现场，
        配置（模型组/工具组/任务等）保持不变。
        """
        # 权限检查：只有 owner 或 admin 可以分叉 Agent（与 regenerate 一致）
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    if not permission_manager.check_permission(
                        user_info["user_id"], "agent:delete"
                    ):
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "You can only fork your own agents",
                            },
                        }
        try:
            resolved_target_node = str(node_id or "").strip()
            route = node_runtime.agent_route_registry.get(agent_id)
            if not resolved_target_node and route is not None:
                resolved_target_node = str(route.node_id or "").strip()
            fork_name = str(name or "").strip() or None
            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    AGENT_FORK_REQUEST,
                    {"agent_id": agent_id, "name": fork_name},
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "AGENT_FORK_FAILED"),
                            "message": error.get("message", "Remote agent fork failed"),
                        },
                    }
                # 远程分叉后新 Agent 在目标节点，注册其路由
                result = payload.get("result") or {}
                new_agent = result.get("new_agent") or {}
                if new_agent.get("agent_id"):
                    node_runtime.agent_route_registry.register(
                        AgentRouteInfo(
                            agent_id=new_agent["agent_id"],
                            node_id=new_agent.get("node_id", resolved_target_node),
                            status=new_agent.get("status", "running"),
                            working_dir=new_agent.get("working_dir"),
                            port=new_agent.get("port"),
                        )
                    )
                return {"success": True, "data": result}
            # 本地分叉
            result = agent_manager.fork_agent(agent_id, name=fork_name)
            new_agent = result.get("new_agent") or {}
            if new_agent.get("agent_id"):
                node_runtime.agent_route_registry.register(
                    AgentRouteInfo(
                        agent_id=new_agent["agent_id"],
                        node_id=new_agent.get("node_id", node_runtime.local_node_id),
                        status=new_agent.get("status", "running"),
                        working_dir=new_agent.get("working_dir"),
                        port=new_agent.get("port"),
                    )
                )
            return {"success": True, "data": result}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：获取可恢复的 session 列表
    @app.get("/api/agents/{agent_id}/sessions", dependencies=[Depends(verify_token)])
    async def list_agent_sessions(
        agent_id: str, request: Request, node_id: str = ""
    ) -> Dict[str, Any]:
        """获取可恢复的 session 列表。"""
        # 权限检查：非owner需有read ACL权限
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    access_acl = agent_info.access_acl or {}
                    has_read = user_info.get("user_id") in (
                        access_acl.get("read") or []
                    )
                    if not has_read:
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "No read access to this agent",
                            },
                        }
        try:
            resolved_target_node = str(node_id or "").strip()
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "GET",
                        "path": f"agents/{agent_id}/sessions",
                        "query": "",
                        "headers": {},
                        "body": "",
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "SESSION_LIST_FAILED"),
                            "message": error.get(
                                "message", "Remote session list failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return json.loads(body)  # type: ignore[no-any-return]

            agent_info = agent_manager.get_agent(agent_id)
            if agent_info is None:
                return {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
                }

            # 代理到 Agent 进程的 /sessions 接口
            import httpx

            async with httpx.AsyncClient(trust_env=False) as client:
                http_response = await client.get(
                    f"http://127.0.0.1:{agent_info.port}/sessions"
                )
                return http_response.json()  # type: ignore[no-any-return]
        except KeyError as e:
            return {
                "success": False,
                "error": {"code": "AGENT_NOT_FOUND", "message": str(e)},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：恢复指定的 session
    @app.post("/api/agents/{agent_id}/sessions", dependencies=[Depends(verify_token)])
    async def restore_agent_session(
        agent_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """恢复指定的 session。"""
        # 权限检查：非owner需有interact ACL权限
        user_info = getattr(request.state, "user_info", None)
        if user_info and user_info.get("user_id") != "system":
            is_admin = user_info.get("is_admin", False)
            if not is_admin:
                agent_info = agent_manager.get_agent(agent_id)
                if (
                    agent_info
                    and agent_info.owner_id
                    and agent_info.owner_id != user_info.get("user_id")
                ):
                    access_acl = agent_info.access_acl or {}
                    has_interact = user_info.get("user_id") in (
                        access_acl.get("interact") or []
                    )
                    if not has_interact:
                        return {
                            "success": False,
                            "error": {
                                "code": "FORBIDDEN",
                                "message": "No interact access to this agent",
                            },
                        }
        try:
            resolved_target_node = str(request_body.get("node_id") or "").strip()
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                forward_body = dict(request_body)
                forward_body.pop("node_id", None)
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "POST",
                        "path": f"agents/{agent_id}/sessions",
                        "query": "",
                        "headers": {"content-type": "application/json"},
                        "body": json.dumps(forward_body),
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "SESSION_RESTORE_FAILED"),
                            "message": error.get(
                                "message", "Remote session restore failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return json.loads(body)  # type: ignore[no-any-return]

            agent_info = agent_manager.get_agent(agent_id)
            if agent_info is None:
                return {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
                }

            # 代理到 Agent 进程的 /sessions 接口
            import httpx

            async with httpx.AsyncClient(trust_env=False) as client:
                http_response = await client.post(
                    f"http://127.0.0.1:{agent_info.port}/sessions", json=request
                )
                return http_response.json()  # type: ignore[no-any-return]
        except KeyError as e:
            return {
                "success": False,
                "error": {"code": "AGENT_NOT_FOUND", "message": str(e)},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：获取补全列表
    @app.get("/api/completions/{agent_id}", dependencies=[Depends(verify_token)])
    async def get_completions(agent_id: str, node_id: str = "") -> Dict[str, Any]:
        """获取所有可用补全项（不包括文件）。"""
        try:
            resolved_target_node = str(node_id or "").strip()
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "GET",
                        "path": f"completions/{agent_id}",
                        "query": "",
                        "headers": {},
                        "body": "",
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "COMPLETIONS_FAILED"),
                            "message": error.get(
                                "message", "Remote completions failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return json.loads(body)  # type: ignore[no-any-return]

            from jarvis.jarvis_utils.config import get_replace_map
            from jarvis.jarvis_utils.tag import ot
            from jarvis.jarvis_utils.input import BUILTIN_COMMANDS
            import os

            # 获取 Agent 的工作目录
            agent = agent_manager.get_agent(agent_id)
            if not agent:
                return {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
                }
            working_dir = agent.working_dir
            os.chdir(working_dir)

            all_completions = []

            # 添加 replace_map
            try:
                replace_map = get_replace_map()
                for tag, info in replace_map.items():
                    desc = (
                        info.get("description", tag) + "(Append)"
                        if info.get("append")
                        else "(Replace)"
                    )
                    all_completions.append(
                        {
                            "type": "replace",
                            "value": ot(tag),
                            "display": tag,
                            "description": desc,
                        }
                    )
            except Exception as e:
                print(f"[COMPLETIONS] Failed to load replace_map: {e}")

            # 添加内置命令
            for cmd, desc in BUILTIN_COMMANDS:
                all_completions.append(
                    {
                        "type": "command",
                        "value": ot(cmd),
                        "display": cmd,
                        "description": desc,
                    }
                )

            # 添加规则
            try:
                from jarvis.jarvis_agent.rules_manager import RulesManager

                rules_manager = RulesManager(working_dir)
                available_rules = rules_manager.get_all_available_rule_names()

                # 内置规则
                if available_rules.get("builtin"):
                    for rule_name in available_rules["builtin"]:
                        all_completions.append(
                            {
                                "type": "rule",
                                "value": f"<rule:{rule_name}>",
                                "display": rule_name,
                                "description": "📚 内置规则",
                            }
                        )

                # 文件规则
                if available_rules.get("files"):
                    for rule_name in available_rules["files"]:
                        all_completions.append(
                            {
                                "type": "rule",
                                "value": f"<rule:{rule_name}>",
                                "display": rule_name,
                                "description": "📄 文件规则",
                            }
                        )

                # YAML 规则
                if available_rules.get("yaml"):
                    for rule_name in available_rules["yaml"]:
                        all_completions.append(
                            {
                                "type": "rule",
                                "value": f"<rule:{rule_name}>",
                                "display": rule_name,
                                "description": "📝 YAML 规则",
                            }
                        )
            except Exception as e:
                print(f"[COMPLETIONS] Failed to load rules: {e}")

            return {"success": True, "data": all_completions}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get("/api/completions/{agent_id}/search", dependencies=[Depends(verify_token)])
    async def search_completions(
        agent_id: str, query: str = "", node_id: str = ""
    ) -> Dict[str, Any]:
        """搜索文件补全项。

        Args:
            agent_id: Agent ID
            query: 搜索关键词

        Returns:
            {
                "success": True,
                "data": [
                    {
                        "type": "file",
                        "value": "path/to/file",
                        "display": "path/to/file",
                        "description": "File"
                    },
                    ...
                ]
            }
        """
        try:
            resolved_target_node = str(node_id or "").strip()
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                forward_query = urlencode({"query": query})
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "GET",
                        "path": f"completions/{agent_id}/search",
                        "query": forward_query,
                        "headers": {},
                        "body": "",
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "COMPLETION_SEARCH_FAILED"),
                            "message": error.get(
                                "message", "Remote completion search failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return cast(Dict[str, Any], json.loads(body))

            import subprocess
            from fuzzywuzzy import process
            from jarvis.jarvis_utils.utils import decode_output

            # 获取 Agent 的工作目录
            agent = agent_manager.get_agent(agent_id)
            if not agent:
                return {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
                }
            working_dir = agent.working_dir
            # 获取 git 文件列表（显式指定 cwd，避免 os.chdir 进程级竞态导致读到他 agent 目录）
            result = subprocess.run(
                ["git", "ls-files"],
                cwd=working_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=False,
            )
            files = []
            if result.returncode == 0:
                files = [
                    line
                    for line in decode_output(result.stdout).splitlines()
                    if line.strip()
                ]

            # 【新增】合并附加补全目录（含builtin）的文件
            from jarvis.jarvis_utils.input import (
                get_additional_completion_dirs,
                _scan_files_under_dir,
            )

            for extra_dir in get_additional_completion_dirs():
                extra_files = _scan_files_under_dir(
                    extra_dir, exclude_git=True, max_files=5000, use_absolute_path=True
                )
                # 去重合并
                existing = set(files)
                for f in extra_files:
                    if f not in existing:
                        files.append(f)
                        existing.add(f)

            # 使用 fzf 进行模糊搜索
            search_results = []
            if query and files:
                import shutil

                if shutil.which("fzf"):
                    # fzf 过滤模式 - 按相关性排序
                    try:
                        proc = subprocess.run(
                            ["fzf", "-f", query],
                            input="\n".join(files).encode("utf-8"),
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                        )
                        if proc.returncode == 0:
                            matched = (
                                decode_output(proc.stdout).strip().split("\n")[:300]
                            )
                            for path in matched:
                                if path:
                                    search_results.append(
                                        {
                                            "type": "file",
                                            "value": path,
                                            "display": path,
                                            "description": "File",
                                        }
                                    )
                    except Exception as e:
                        save_exception(
                            e,
                            module="jarvis_web_gateway.app",
                            function="_reload_model_groups_config",
                        )
                        pass

                # 回退到 fuzzywuzzy
                if not search_results:
                    scored_items = process.extract(
                        query,
                        files,
                        limit=300,
                    )
                    scored_items = [
                        (item[0], item[1]) for item in scored_items if item[1] > 10
                    ]
                    for path, score in scored_items:
                        search_results.append(
                            {
                                "type": "file",
                                "value": path,
                                "display": f"{path} ({score}%)"
                                if score < 100
                                else path,
                                "description": "File",
                            }
                        )

            return {"success": True, "data": search_results}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/global-search/{agent_id}", dependencies=[Depends(verify_token)])
    async def global_search(agent_id: str, request: Dict[str, Any]) -> Dict[str, Any]:
        """在 Agent 工作目录内执行全局文件内容搜索。"""
        try:
            resolved_target_node = str(request.get("node_id") or "").strip()
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                forward_body = dict(request)
                forward_body.pop("node_id", None)
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "POST",
                        "path": f"global-search/{agent_id}",
                        "query": "",
                        "headers": {"content-type": "application/json"},
                        "body": json.dumps(forward_body),
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "GLOBAL_SEARCH_FAILED"),
                            "message": error.get(
                                "message", "Remote global search failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return cast(Dict[str, Any], json.loads(body))

            agent = agent_manager.get_agent(agent_id)
            if not agent:
                return {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
                }

            raw_query = request.get("query", "")
            query = str(raw_query).strip() if raw_query is not None else ""
            if not query:
                return {
                    "success": False,
                    "error": {"code": "INVALID_QUERY", "message": "query is required"},
                }
            if len(query) > GLOBAL_SEARCH_MAX_QUERY_LENGTH:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": f"query length must be <= {GLOBAL_SEARCH_MAX_QUERY_LENGTH}",
                    },
                }

            case_sensitive = bool(request.get("case_sensitive", False))
            whole_word = bool(request.get("whole_word", False))
            raw_max_results = request.get(
                "max_results", GLOBAL_SEARCH_DEFAULT_MAX_RESULTS
            )
            try:
                max_results = int(raw_max_results)
            except (TypeError, ValueError):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": "max_results must be an integer",
                    },
                }
            if max_results < 1 or max_results > GLOBAL_SEARCH_MAX_RESULTS_LIMIT:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": f"max_results must be between 1 and {GLOBAL_SEARCH_MAX_RESULTS_LIMIT}",
                    },
                }

            raw_file_glob = request.get("file_glob", "")
            file_glob = str(raw_file_glob).strip() if raw_file_glob is not None else ""
            if len(file_glob) > GLOBAL_SEARCH_MAX_GLOB_LENGTH:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": f"file_glob length must be <= {GLOBAL_SEARCH_MAX_GLOB_LENGTH}",
                    },
                }
            file_glob_patterns = [
                item.strip()
                for item in file_glob.split(",")
                if isinstance(item, str) and item.strip()
            ]

            working_dir = pathlib.Path(agent.working_dir).resolve()
            if not working_dir.exists() or not working_dir.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "WORKING_DIR_NOT_FOUND",
                        "message": f"Working directory not found: {working_dir}",
                    },
                }

            rg_command = [
                "rg",
                "--line-number",
                "--column",
                "--no-heading",
                "--color",
                "never",
                "--hidden",
                "--glob",
                "!.git",
                "--glob",
                "!node_modules",
                "--glob",
                "!__pycache__",
                "--glob",
                "!.venv",
                "--glob",
                "!venv",
                "--glob",
                "!dist",
                "--glob",
                "!build",
                "--max-count",
                str(max_results),
            ]
            if not case_sensitive:
                rg_command.append("--ignore-case")
            if whole_word:
                rg_command.append("--word-regexp")
            for glob_pattern in file_glob_patterns:
                rg_command.extend(["--glob", glob_pattern])
            rg_command.extend([query, str(working_dir)])

            try:
                result = subprocess.run(
                    rg_command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=GLOBAL_SEARCH_COMMAND_TIMEOUT_SECONDS,
                    cwd=str(working_dir),
                )
            except FileNotFoundError:
                return {
                    "success": False,
                    "error": {
                        "code": "SEARCH_FAILED",
                        "message": "ripgrep (rg) is not available",
                    },
                }
            except subprocess.TimeoutExpired:
                return {
                    "success": False,
                    "error": {
                        "code": "SEARCH_TIMEOUT",
                        "message": f"Search timed out after {GLOBAL_SEARCH_COMMAND_TIMEOUT_SECONDS} seconds",
                    },
                }

            if result.returncode not in (0, 1):
                return {
                    "success": False,
                    "error": {
                        "code": "SEARCH_FAILED",
                        "message": result.stderr.strip() or "Search command failed",
                    },
                }

            results_by_file: Dict[str, list[Dict[str, Any]]] = {}
            total_matches = 0
            for line in result.stdout.splitlines():
                if total_matches >= max_results:
                    break
                parts = line.split(":", 3)
                if len(parts) != 4:
                    continue
                file_path_str, line_number_str, column_str, line_content = parts
                try:
                    absolute_path = pathlib.Path(file_path_str).resolve()
                    relative_path = absolute_path.relative_to(working_dir)
                    line_number = int(line_number_str)
                    column = int(column_str)
                except (ValueError, OSError):
                    continue

                if len(line_content) > GLOBAL_SEARCH_MAX_LINE_LENGTH:
                    line_content = line_content[:GLOBAL_SEARCH_MAX_LINE_LENGTH] + "..."

                expected_match_start = max(column - 1, 0)
                search_line_content = (
                    line_content if case_sensitive else line_content.lower()
                )
                search_query = query if case_sensitive else query.lower()
                match_start = expected_match_start
                nearest_match_start = search_line_content.find(search_query)
                if nearest_match_start != -1:
                    search_from = 0
                    while True:
                        candidate_match_start = search_line_content.find(
                            search_query, search_from
                        )
                        if candidate_match_start == -1:
                            break
                        if abs(candidate_match_start - expected_match_start) < abs(
                            nearest_match_start - expected_match_start
                        ):
                            nearest_match_start = candidate_match_start
                        search_from = candidate_match_start + 1
                    match_start = nearest_match_start
                match_end = min(match_start + len(query), len(line_content))
                file_key = str(relative_path)
                results_by_file.setdefault(file_key, []).append(
                    {
                        "line_number": line_number,
                        "line_content": line_content,
                        "match_start": match_start,
                        "match_end": match_end,
                    }
                )
                total_matches += 1

            structured_results = [
                {
                    "file_path": file_path,
                    "matches": matches,
                }
                for file_path, matches in results_by_file.items()
            ]

            return {
                "success": True,
                "data": {
                    "query": query,
                    "file_glob": file_glob,
                    "total_files": len(structured_results),
                    "total_matches": total_matches,
                    "results": structured_results,
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/file-search/{agent_id}", dependencies=[Depends(verify_token)])
    async def file_search(agent_id: str, request: Dict[str, Any]) -> Dict[str, Any]:
        """在 Agent 工作目录内按文件名模糊搜索。"""
        try:
            resolved_target_node = str(request.get("node_id") or "").strip()
            if not resolved_target_node:
                route = node_runtime.agent_route_registry.get(agent_id)
                if route is not None:
                    resolved_target_node = str(route.node_id or "").strip()

            if resolved_target_node and resolved_target_node not in (
                node_runtime.local_node_id,
                "master",
            ):
                forward_body = dict(request)
                forward_body.pop("node_id", None)
                response = await node_connection_manager.send_request_to_node(
                    resolved_target_node,
                    NODE_HTTP_PROXY_REQUEST,
                    {
                        "method": "POST",
                        "path": f"file-search/{agent_id}",
                        "query": "",
                        "headers": {"content-type": "application/json"},
                        "body": json.dumps(forward_body),
                    },
                )
                payload = response.get("payload") or {}
                if not payload.get("success"):
                    error = payload.get("error") or {}
                    return {
                        "success": False,
                        "error": {
                            "code": error.get("code", "FILE_SEARCH_FAILED"),
                            "message": error.get(
                                "message", "Remote file search failed"
                            ),
                        },
                    }
                body = payload.get("body") or "{}"
                return cast(Dict[str, Any], json.loads(body))

            agent = agent_manager.get_agent(agent_id)
            if not agent:
                return {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": "Agent not found"},
                }

            raw_query = request.get("query", "")
            query = str(raw_query).strip() if raw_query is not None else ""
            if not query:
                return {
                    "success": False,
                    "error": {"code": "INVALID_QUERY", "message": "query is required"},
                }
            if len(query) > GLOBAL_SEARCH_MAX_QUERY_LENGTH:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": f"query length must be <= {GLOBAL_SEARCH_MAX_QUERY_LENGTH}",
                    },
                }

            case_sensitive = bool(request.get("case_sensitive", False))
            raw_max_results = request.get(
                "max_results", FILE_SEARCH_DEFAULT_MAX_RESULTS
            )
            try:
                max_results = int(raw_max_results)
            except (TypeError, ValueError):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": "max_results must be an integer",
                    },
                }
            if max_results < 1 or max_results > FILE_SEARCH_MAX_RESULTS_LIMIT:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": f"max_results must be between 1 and {FILE_SEARCH_MAX_RESULTS_LIMIT}",
                    },
                }

            raw_file_glob = request.get("file_glob", "")
            file_glob = str(raw_file_glob).strip() if raw_file_glob is not None else ""
            if len(file_glob) > GLOBAL_SEARCH_MAX_GLOB_LENGTH:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_QUERY",
                        "message": f"file_glob length must be <= {GLOBAL_SEARCH_MAX_GLOB_LENGTH}",
                    },
                }
            file_glob_patterns = [
                item.strip()
                for item in file_glob.split(",")
                if isinstance(item, str) and item.strip()
            ]

            working_dir = pathlib.Path(agent.working_dir).resolve()
            if not working_dir.exists() or not working_dir.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "WORKING_DIR_NOT_FOUND",
                        "message": f"Working directory not found: {working_dir}",
                    },
                }

            rg_command = [
                "rg",
                "--files",
                "--hidden",
                "--glob",
                "!.git",
                "--glob",
                "!node_modules",
                "--glob",
                "!__pycache__",
                "--glob",
                "!.venv",
                "--glob",
                "!venv",
                "--glob",
                "!dist",
                "--glob",
                "!build",
            ]
            for glob_pattern in file_glob_patterns:
                rg_command.extend(["--glob", glob_pattern])
            rg_command.append(str(working_dir))

            try:
                result = subprocess.run(
                    rg_command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=GLOBAL_SEARCH_COMMAND_TIMEOUT_SECONDS,
                    cwd=str(working_dir),
                )
            except FileNotFoundError:
                return {
                    "success": False,
                    "error": {
                        "code": "SEARCH_FAILED",
                        "message": "ripgrep (rg) is not available",
                    },
                }
            except subprocess.TimeoutExpired:
                return {
                    "success": False,
                    "error": {
                        "code": "SEARCH_TIMEOUT",
                        "message": f"Search timed out after {GLOBAL_SEARCH_COMMAND_TIMEOUT_SECONDS} seconds",
                    },
                }

            if result.returncode not in (0, 1):
                return {
                    "success": False,
                    "error": {
                        "code": "SEARCH_FAILED",
                        "message": result.stderr.strip() or "Search command failed",
                    },
                }

            scored_results = []
            for line in result.stdout.splitlines():
                file_path_str = line.strip()
                if not file_path_str:
                    continue
                try:
                    absolute_path = pathlib.Path(file_path_str).resolve()
                    relative_path = absolute_path.relative_to(working_dir)
                except (ValueError, OSError):
                    continue
                name = relative_path.name
                matched_query = query if case_sensitive else query.lower()
                # 同时匹配文件名与完整相对路径：文件名命中优先（分数更优），
                # 路径命中用于支持「目录 + 文件名」的模糊搜索（如 scmodrs → sche/mod.rs）。
                name_score = _fuzzy_match_score(
                    matched_query,
                    name if case_sensitive else name.lower(),
                )
                path_score = _fuzzy_match_score(
                    matched_query,
                    str(relative_path)
                    if case_sensitive
                    else str(relative_path).lower(),
                )
                candidates = [
                    score for score in (name_score, path_score) if score is not None
                ]
                if not candidates:
                    continue
                scored_results.append((min(candidates), str(relative_path), name))

            scored_results.sort(key=lambda item: (item[0], item[1]))
            limited = scored_results[:max_results]
            structured_results = [
                {"file_path": file_path, "name": name} for _, file_path, name in limited
            ]

            return {
                "success": True,
                "data": {
                    "query": query,
                    "file_glob": file_glob,
                    "total_files": len(scored_results),
                    "results": structured_results,
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    def _validate_absolute_file_path(file_path: str) -> pathlib.Path:
        if not file_path:
            raise ValueError("Path is required")

        target_path = pathlib.Path(file_path)
        if not target_path.is_absolute():
            raise ValueError("Path must be absolute")

        target_path = target_path.resolve()
        if not target_path.exists():
            raise FileNotFoundError(f"Path does not exist: {file_path}")

        if not target_path.is_file():
            raise IsADirectoryError(f"Path is not a file: {file_path}")

        return target_path

    def _parse_timer_schedule(request: Dict[str, Any]) -> Dict[str, Any]:
        schedule = request.get("schedule")
        if not isinstance(schedule, dict):
            raise ValueError("schedule must be an object")

        run_at = schedule.get("run_at")
        delay_seconds = schedule.get("delay_seconds")
        interval_seconds = schedule.get("interval_seconds")
        cron = schedule.get("cron")
        provided_fields = [
            value is not None
            for value in [run_at, delay_seconds, interval_seconds, cron]
        ]
        if sum(provided_fields) != 1:
            raise ValueError(
                "Exactly one of schedule.run_at, schedule.delay_seconds, schedule.interval_seconds or schedule.cron is required"
            )

        if run_at is not None:
            if not isinstance(run_at, str) or not run_at.strip():
                raise ValueError(
                    "schedule.run_at must be a non-empty ISO datetime string"
                )
            parsed_run_at = datetime.fromisoformat(run_at)
            return {"schedule_type": "run_at", "run_at": parsed_run_at}

        if delay_seconds is not None:
            if not isinstance(delay_seconds, (int, float)):
                raise ValueError("schedule.delay_seconds must be a number")
            if delay_seconds < 0:
                raise ValueError("schedule.delay_seconds must be >= 0")
            return {"schedule_type": "delay", "delay_seconds": float(delay_seconds)}

        if cron is not None:
            if not isinstance(cron, str) or not cron.strip():
                raise ValueError("schedule.cron must be a non-empty string")
            try:
                parse_cron(cron)
            except CronParseError as e:
                raise ValueError(f"invalid schedule.cron: {e}")
            return {"schedule_type": "cron", "cron": cron}

        if not isinstance(interval_seconds, (int, float)):
            raise ValueError("schedule.interval_seconds must be a number")
        if interval_seconds <= 0:
            raise ValueError("schedule.interval_seconds must be > 0")
        return {
            "schedule_type": "interval",
            "interval_seconds": float(interval_seconds),
        }

    def _build_create_agent_callback(action_params: Dict[str, Any]):
        agent_type = action_params.get("agent_type")
        working_dir = action_params.get("working_dir")
        name = action_params.get("name")
        llm_group = action_params.get("llm_group", "default")
        tool_group = action_params.get("tool_group", "default")
        config_file = action_params.get("config_file")
        task = action_params.get("task")
        additional_args = action_params.get("additional_args")
        worktree = bool(action_params.get("worktree", False))
        owner_id = action_params.get("owner_id")
        system_prompt = action_params.get("system_prompt")
        tool_allow = action_params.get("tool_allow")
        tool_deny = action_params.get("tool_deny")
        rule_allow = action_params.get("rule_allow")
        rule_deny = action_params.get("rule_deny")

        if not agent_type:
            raise ValueError("action.params.agent_type is required")
        if not working_dir:
            raise ValueError("action.params.working_dir is required")

        metadata = {
            "type": "create_agent",
            "params": {
                "agent_type": agent_type,
                "working_dir": working_dir,
                "name": name,
                "llm_group": llm_group,
                "tool_group": tool_group,
                "config_file": config_file,
                "task": task,
                "additional_args": additional_args,
                "worktree": worktree,
                "owner_id": owner_id,
                "system_prompt": system_prompt,
                "tool_allow": tool_allow,
                "tool_deny": tool_deny,
                "rule_allow": rule_allow,
                "rule_deny": rule_deny,
            },
        }

        def _create_agent_callback() -> None:
            auth_token = os.environ.get("JARVIS_AUTH_TOKEN")
            proxy_node = _resolve_proxy_node(action_params.get("proxy_node"))
            agent_manager.create_agent_threadsafe(
                auth_token=auth_token,
                agent_type=agent_type,
                working_dir=working_dir,
                name=name,
                llm_group=llm_group,
                tool_group=tool_group,
                config_file=config_file,
                task=task,
                additional_args=additional_args,
                worktree=worktree,
                proxy_node=proxy_node,
                owner_id=owner_id,
                system_prompt=system_prompt,
                tool_allow=tool_allow,
                tool_deny=tool_deny,
                rule_allow=rule_allow,
                rule_deny=rule_deny,
            )

        return _create_agent_callback, metadata

    def _build_shell_command_callback(action_params: Dict[str, Any]):
        command = action_params.get("command")
        working_dir = action_params.get("working_dir")
        interpreter = action_params.get("interpreter") or os.environ.get(
            "SHELL", "bash"
        )

        if not isinstance(command, str) or not command.strip():
            raise ValueError("action.params.command must be a non-empty string")
        if not isinstance(working_dir, str) or not working_dir.strip():
            raise ValueError("action.params.working_dir must be a non-empty string")

        working_path = pathlib.Path(working_dir).expanduser().resolve()
        if not working_path.exists():
            raise ValueError(f"Working directory not found: {working_dir}")
        if not working_path.is_dir():
            raise ValueError(f"Working directory is not a directory: {working_dir}")
        if not isinstance(interpreter, str) or not interpreter.strip():
            raise ValueError("action.params.interpreter must be a non-empty string")

        metadata = {
            "type": "run_shell_command",
            "params": {
                "command": command,
                "working_dir": str(working_path),
                "interpreter": interpreter,
            },
        }

        def _run_shell_command_callback() -> None:
            subprocess.run(
                [interpreter, "-lc", command],
                cwd=str(working_path),
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )

        return _run_shell_command_callback, metadata

    def _build_capability_call_callback(action_params: Dict[str, Any]):
        session_id = action_params.get("session_id")
        capability = action_params.get("capability")
        params = action_params.get("params")
        timeout = action_params.get("timeout", 30.0)
        user_id = action_params.get("user_id")
        is_admin = bool(action_params.get("is_admin", False))

        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("action.params.session_id is required")
        if not isinstance(capability, str) or not capability.strip():
            raise ValueError("action.params.capability is required")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ValueError("action.params.params must be an object")
        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            raise ValueError("action.params.timeout must be a number")

        metadata = {
            "type": "capability_call",
            "params": {
                "session_id": session_id,
                "capability": capability,
                "params": params,
                "timeout": timeout,
                "user_id": user_id,
                "is_admin": is_admin,
            },
        }

        def _capability_call_callback() -> None:
            daemon_capability_manager.call_capability_threadsafe(
                session_id,
                capability,
                params=params,
                timeout=timeout,
                user_id=user_id,
                is_admin=is_admin,
            )

        return _capability_call_callback, metadata

    def _build_plugin_timer_action_callback(
        action_type: str, action_params: Dict[str, Any]
    ):
        """构建插件注册的定时动作 callback（timer_actions 扩展点）。

        从 TimerActionRegistry 查询插件注册的动作，到点后调用插件的
        ``timer_action(name, params)`` 函数。动作未注册时抛出 ValueError，
        由调用方转为 INVALID_ARGUMENT。
        """
        from jarvis.jarvis_web_gateway.timer_actions import TimerActionRegistry

        action = TimerActionRegistry.instance().get(action_type)
        if action is None:
            raise ValueError(
                f"action.type '{action_type}' is not registered "
                "(must be one of create_agent, run_shell_command, "
                "capability_call or a plugin-registered timer action)"
            )

        metadata = {
            "type": action_type,
            "params": action_params,
        }

        def _plugin_timer_action_callback() -> None:
            try:
                action.function(action_type, action_params)
            except Exception as e:
                from jarvis.jarvis_utils.output import PrettyOutput

                PrettyOutput.auto_print(f"⚠️ 插件定时动作 '{action_type}' 执行失败: {e}")

        return _plugin_timer_action_callback, metadata

    def _build_timer_action(request: Dict[str, Any]):
        action = request.get("action")
        if not isinstance(action, dict):
            raise ValueError("action must be an object")

        action_type = action.get("type")
        action_params = action.get("params")
        if not isinstance(action_type, str) or not action_type.strip():
            raise ValueError("action.type is required")
        if not isinstance(action_params, dict):
            raise ValueError("action.params must be an object")

        if action_type == "create_agent":
            return _build_create_agent_callback(action_params)
        if action_type == "run_shell_command":
            return _build_shell_command_callback(action_params)
        if action_type == "capability_call":
            return _build_capability_call_callback(action_params)
        # 插件注册的定时动作（timer_actions 扩展点）
        return _build_plugin_timer_action_callback(action_type, action_params)

    timer_manager.load_persisted_tasks()

    def _schedule_timer_task(request: Dict[str, Any]) -> Dict[str, Any]:
        schedule_info = _parse_timer_schedule(request)
        callback, action_metadata = _build_timer_action(request)
        timer_metadata = {
            "action": action_metadata,
            "schedule": {
                "type": schedule_info["schedule_type"],
            },
        }

        if schedule_info["schedule_type"] == "run_at":
            run_at = schedule_info["run_at"]
            timer_metadata["schedule"]["run_at"] = run_at.isoformat()
            timer_id = timer_manager.schedule_at(
                run_at=run_at,
                callback=callback,
                metadata=timer_metadata,
            )
        elif schedule_info["schedule_type"] == "delay":
            delay_seconds = schedule_info["delay_seconds"]
            timer_metadata["schedule"]["delay_seconds"] = delay_seconds
            timer_id = timer_manager.schedule_after(
                delay_seconds=delay_seconds,
                callback=callback,
                metadata=timer_metadata,
            )
        elif schedule_info["schedule_type"] == "cron":
            cron_expr = schedule_info["cron"]
            timer_metadata["schedule"]["cron"] = cron_expr
            timer_id = timer_manager.schedule_cron(
                cron_expr=cron_expr,
                callback=callback,
                metadata=timer_metadata,
            )
        else:
            interval_seconds = schedule_info["interval_seconds"]
            timer_metadata["schedule"]["interval_seconds"] = interval_seconds
            timer_id = timer_manager.schedule_every(
                interval_seconds=interval_seconds,
                callback=callback,
                metadata=timer_metadata,
            )

        timer_info = timer_manager.get_task(timer_id)
        if timer_info is None:
            raise RuntimeError("Failed to load timer after scheduling")
        return timer_info

    @app.post("/api/timers", dependencies=[Depends(verify_token)])
    async def create_timer(
        request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """创建定时器。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            # 权限校验仅在 master 上执行：子节点本地没有 auth 数据（权限数据不同步），
            # 无法独立判定；跨节点请求的权限已由 master 在转发前统一把关，
            # 故子节点信任 master 的判定，不再重复校验。
            if node_config.is_master and _check_permission(user_info, "timer:create"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: timer:create",
                    },
                }
            timer_info = _schedule_timer_task(request_body)
            return {"success": True, "data": timer_info}
        except ValueError as e:
            return {
                "success": False,
                "error": {"code": "INVALID_ARGUMENT", "message": str(e)},
            }
        except RuntimeError as e:
            return {
                "success": False,
                "error": {"code": "CREATE_FAILED", "message": str(e)},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get("/api/timers", dependencies=[Depends(verify_token)])
    async def list_timers(request: Request) -> Dict[str, Any]:
        """查询所有定时器。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "timer:read"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: timer:read",
                    },
                }
            return {"success": True, "data": timer_manager.list_tasks()}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get("/api/timers/all", dependencies=[Depends(verify_token)])
    async def list_all_timers(request: Request) -> Dict[str, Any]:
        """汇总所有节点（master + 子节点）的定时任务，每项注入 node_id。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if _check_permission(user_info, "timer:read"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: timer:read",
                    },
                }
            # master 自身
            all_timers = []
            for timer in timer_manager.list_tasks():
                item = dict(timer)
                item["node_id"] = "master"
                all_timers.append(item)
            # 子节点
            errors = []
            for node in node_runtime.node_registry.list_all():
                node_id = node.get("node_id") or ""
                if not node_id or node_id == "master":
                    continue
                try:
                    response = await node_connection_manager.send_request_to_node(
                        node_id,
                        NODE_HTTP_PROXY_REQUEST,
                        {
                            "method": "GET",
                            "path": "timers",
                            "query": "",
                            "headers": {},
                            "body": "",
                            "user_info": user_info,
                        },
                    )
                    payload = response.get("payload") or {}
                    if payload.get("success"):
                        body = payload.get("body") or "{}"
                        try:
                            body_data = json.loads(body)
                        except (json.JSONDecodeError, TypeError):
                            body_data = {}
                        # 子节点 _dispatch_node_http_request 返回的 body 即
                        # {"success":..., "data":[...]}（无 result 包装层），直接使用。
                        result = body_data
                        if result.get("success"):
                            for timer in result.get("data", []):
                                item = dict(timer)
                                item["node_id"] = node_id
                                all_timers.append(item)
                        else:
                            error_info = result.get("error") or {}
                            error_msg = (
                                error_info.get("message", "unknown error")
                                if isinstance(error_info, dict)
                                else str(error_info)
                            )
                            errors.append(f"node {node_id}: {error_msg}")
                    else:
                        error_info = payload.get("error") or {}
                        error_msg = (
                            error_info.get("message", "unknown error")
                            if isinstance(error_info, dict)
                            else str(error_info)
                        )
                        errors.append(f"node {node_id}: {error_msg}")
                except Exception as e:
                    errors.append(f"node {node_id}: {e}")
            output: Dict[str, Any] = {"success": True, "data": all_timers}
            if errors:
                output["errors"] = errors
            return output
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get("/api/timers/{timer_id}", dependencies=[Depends(verify_token)])
    async def get_timer(timer_id: str, request: Request) -> Dict[str, Any]:
        """查询单个定时器。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "timer:read"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: timer:read",
                    },
                }
            timer_info = timer_manager.get_task(timer_id)
            if timer_info is None:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "Timer not found"},
                }
            return {"success": True, "data": timer_info}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.delete("/api/timers/{timer_id}", dependencies=[Depends(verify_token)])
    async def delete_timer(timer_id: str, request: Request) -> Dict[str, Any]:
        """删除指定定时器。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "timer:delete"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: timer:delete",
                    },
                }
            success = timer_manager.cancel(timer_id)
            if not success:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "Timer not found"},
                }
            return {"success": True}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _run_plugin_manage(
        node_id: str, action: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """在指定节点上执行插件管理操作（list/install/uninstall/upgrade/serve_frontend）。

        node_id 为本地/master 时直接调用 jarvis_agent.utils 的插件管理函数
        （用 PrettyOutput 的 Sink 捕获函数内部输出）；否则通过节点协议转发到
        对应子节点执行。
        """
        if node_id in (node_runtime.local_node_id, "master"):
            from jarvis.jarvis_agent.utils import (
                check_all_plugins_update,
                disable_plugin,
                enable_plugin,
                install_plugin,
                list_plugins_info,
                uninstall_plugin,
                upgrade_plugin,
            )
            from jarvis.jarvis_utils.output import OutputSink, PrettyOutput

            captured: list[str] = []

            class _CaptureSink(OutputSink):
                def emit(self, event: Any) -> None:  # pragma: no cover - 简单收集
                    if getattr(event, "text", None):
                        captured.append(event.text)

            def _refresh_plugin_updates_cache() -> None:
                """插件安装/卸载/升级后立即刷新更新检测缓存，避免前端
                等最多 1 小时的定时任务才更新 hasUpdate 状态。失败仅记录，
                不阻断插件管理操作本身。"""
                try:
                    check_all_plugins_update()
                except Exception as e:
                    save_exception(
                        e,
                        module="jarvis_web_gateway.app",
                        function="_run_plugin_manage._refresh_plugin_updates_cache",
                    )

            sink = _CaptureSink()
            PrettyOutput.add_sink(sink)
            try:
                if action == "list":
                    plugins = list_plugins_info()
                    return {
                        "success": True,
                        "action": action,
                        "plugins": plugins,
                        "output": captured,
                    }
                if action == "check_update":
                    # 手动触发插件更新检测，刷新 plugin_updates.json 缓存
                    updates = check_all_plugins_update()
                    return {
                        "success": True,
                        "action": action,
                        "updates": updates,
                        "output": captured,
                    }
                if action == "install":
                    source = str(payload.get("source") or "")
                    force = bool(payload.get("force", False))
                    ok = install_plugin(source, force=force)
                    if ok:
                        _refresh_plugin_updates_cache()
                    return {
                        "success": ok,
                        "action": action,
                        "output": captured,
                    }
                if action == "uninstall":
                    name = str(payload.get("name") or "")
                    ok = uninstall_plugin(name)
                    if ok:
                        _refresh_plugin_updates_cache()
                    return {
                        "success": ok,
                        "action": action,
                        "output": captured,
                    }
                if action == "upgrade":
                    name = str(payload.get("name") or "")
                    ok = upgrade_plugin(name)
                    if ok:
                        _refresh_plugin_updates_cache()
                    return {
                        "success": ok,
                        "action": action,
                        "output": captured,
                    }
                if action == "disable":
                    name = str(payload.get("name") or "")
                    ok = disable_plugin(name)
                    return {
                        "success": ok,
                        "action": action,
                        "output": captured,
                    }
                if action == "enable":
                    name = str(payload.get("name") or "")
                    ok = enable_plugin(name)
                    return {
                        "success": ok,
                        "action": action,
                        "output": captured,
                    }
                if action == "serve_frontend":
                    name = str(payload.get("name") or "")
                    rel_path = str(payload.get("path") or "")
                    try:
                        content, content_type = (
                            NodeConnectionManager._read_plugin_frontend_file(
                                name, rel_path
                            )
                        )
                    except (FileNotFoundError, ValueError) as exc:
                        return {
                            "success": False,
                            "action": action,
                            "error": {
                                "code": "FRONTEND_NOT_FOUND",
                                "message": str(exc),
                            },
                        }
                    return {
                        "success": True,
                        "action": action,
                        "content": content,
                        "content_type": content_type,
                    }
                return {
                    "success": False,
                    "action": action,
                    "error": {
                        "code": "INVALID_ACTION",
                        "message": f"unknown action: {action}",
                    },
                }
            finally:
                PrettyOutput.remove_sink(sink)
        else:
            # 检查远程节点状态
            node_info = node_runtime.node_registry.get(node_id)
            if node_info is None:
                return {
                    "success": False,
                    "action": action,
                    "error": {
                        "code": "NODE_NOT_FOUND",
                        "message": f"Node not found: {node_id}",
                    },
                }
            if node_info.status != "online":
                return {
                    "success": False,
                    "action": action,
                    "error": {
                        "code": "NODE_OFFLINE",
                        "message": f"Node is offline: {node_id}",
                    },
                }
            response = await node_connection_manager.send_request_to_node(
                node_id,
                PLUGIN_MANAGE_REQUEST,
                {"action": action, **payload},
                timeout=60.0,
            )
            result = response.get("payload") or {}
            return result
        return result

    # 插件工具注册表（懒加载，进程内缓存）。只加载插件工具（tools/ 目录），
    # 不加载内置工具（execute_script 等），避免 gateway 进程引入无关副作用，
    # 也天然保证前端代理只能调用插件工具。
    _plugin_tool_registry_holder: Dict[str, Any] = {}

    def _ensure_plugin_tool_registry():
        """懒加载插件工具注册表（只加载插件 tools/ 目录下的工具）。

        用 ToolRegistry.__new__ 绕过 __init__（不加载内置/外部工具），
        仅遍历 get_tool_load_dirs()（含各插件 tools/ 目录）用 register_tool_by_file
        加载插件工具。register_tool_by_file 会登记来源插件到 _external_tool_sources，
        供工具代理端点校验工具归属。
        """
        if _plugin_tool_registry_holder:
            return _plugin_tool_registry_holder["registry"]
        from jarvis.jarvis_tools.registry import ToolRegistry
        from jarvis.jarvis_utils.config import get_tool_load_dirs

        reg = ToolRegistry.__new__(ToolRegistry)
        reg.tools = {}
        reg._builtin_tool_names = set()
        reg._external_tool_sources = {}
        reg._required_tools = ["execute_script"]
        reg._all_tools = {}

        for tool_dir in get_tool_load_dirs():
            p_tool_dir = pathlib.Path(tool_dir)
            if not p_tool_dir.exists() or not p_tool_dir.is_dir():
                continue
            for file_path in sorted(p_tool_dir.glob("*.py")):
                if file_path.name == "__init__.py":
                    continue
                reg.register_tool_by_file(str(file_path))

        _plugin_tool_registry_holder["registry"] = reg
        return reg

    # 创建 Agent 高级选项的候选列表（工具名/规则名），供前端「快速过滤 + 勾选」使用。
    # 懒加载 + 进程内缓存：首次调用会加载工具注册表（内置/外部/插件工具，跳过 MCP，
    # 避免拉起 stdio 子进程）并扫描规则目录（不实例化 RulesManager，避免其后台
    # git 更新线程/克隆中心仓库的副作用）。
    _agent_option_candidates_holder: Dict[str, Any] = {}

    def _collect_available_tool_names() -> List[str]:
        """收集可用工具名（内置 + 外部 + 插件工具，不受 tool_group 配置过滤影响）。"""
        from jarvis.jarvis_tools.registry import ToolRegistry
        from jarvis.jarvis_utils.config import (
            get_central_tool_repo,
            get_tool_load_dirs,
        )
        from jarvis.jarvis_utils.utils import get_data_dir

        reg = ToolRegistry.__new__(ToolRegistry)
        reg.tools = {}
        reg._builtin_tool_names = set()
        reg._external_tool_sources = {}
        reg._required_tools = ["execute_script"]
        reg._all_tools = {}
        reg._load_builtin_tools()
        # 外部工具目录：数据目录 tools/ + 配置的 tool_load_dirs（含各插件 tools/ 目录）
        tool_dirs = [str(pathlib.Path(get_data_dir()) / "tools")] + list(
            get_tool_load_dirs()
        )
        # 中心工具仓库（本地目录路径直接扫描；远端仓库不在此处克隆）
        central_repo = str(get_central_tool_repo() or "").strip()
        if central_repo:
            expanded = os.path.expanduser(os.path.expandvars(central_repo))
            if os.path.isdir(expanded):
                tool_dirs.append(expanded)
            else:
                candidate = os.path.join(get_data_dir(), "central_tool_repo")
                if os.path.isdir(candidate):
                    tool_dirs.append(candidate)
        for tool_dir in tool_dirs:
            p_tool_dir = pathlib.Path(tool_dir)
            if not p_tool_dir.exists() or not p_tool_dir.is_dir():
                continue
            for file_path in sorted(p_tool_dir.glob("*.py")):
                if file_path.name == "__init__.py":
                    continue
                try:
                    reg.register_tool_by_file(str(file_path))
                except Exception as exc:  # pylint: disable=broad-except
                    logger.debug(
                        "[AGENT OPTIONS] 加载工具文件失败 %s: %s", file_path, exc
                    )
        return sorted(reg.tools.keys())

    def _collect_available_rule_names() -> List[str]:
        """收集可用规则名（内置规则 + 各规则目录下的文件规则，带来源前缀）。"""
        from jarvis.jarvis_agent.builtin_rules import list_builtin_rule_entries
        from jarvis.jarvis_utils.config import (
            get_central_rules_repo,
            get_rules_load_dirs,
        )
        from jarvis.jarvis_utils.utils import get_data_dir

        names: List[str] = [f"builtin:{rule}" for rule in list_builtin_rule_entries()]
        cwd = os.getcwd()
        # (目录, 前缀) 列表，顺序与 RulesManager._get_all_rules_dirs 一致：
        # 中心仓库 > 项目（.jarvis/rules、社区 skill 目录）> 全局目录 > 配置目录
        rule_dirs: List[tuple] = []
        # 中心规则仓库（本地目录路径时直接扫描；远端仓库不在此处克隆，避免副作用）
        central_repo = str(get_central_rules_repo() or "").strip()
        central_dir = ""
        if central_repo:
            expanded = os.path.expanduser(os.path.expandvars(central_repo))
            if os.path.isdir(expanded):
                central_dir = expanded
            else:
                candidate = os.path.join(get_data_dir(), "central_rules_repo")
                if os.path.isdir(candidate):
                    central_dir = candidate
        if central_dir:
            sub = os.path.join(central_dir, "rules")
            rule_dirs.append((sub if os.path.isdir(sub) else central_dir, "central:"))
        for d in (
            os.path.join(cwd, ".jarvis", "rules"),
            os.path.join(cwd, ".agents", "skills"),
            os.path.join(cwd, ".claude", "skills"),
        ):
            rule_dirs.append((d, "project:"))
        rule_dirs.append((os.path.join(get_data_dir(), "rules"), "global:"))
        for idx, d in enumerate(get_rules_load_dirs(), start=1):
            rule_dirs.append((d, f"config{idx}:"))
        for rules_dir, prefix in rule_dirs:
            if not os.path.isdir(rules_dir):
                continue
            try:
                for root, dirs, files in os.walk(rules_dir, topdown=True):
                    # 目录含 skill.md（不区分大小写）时不再递归子目录（与 RulesManager 一致）
                    if any(
                        f.lower() == "skill.md"
                        for f in os.listdir(root)
                        if os.path.isfile(os.path.join(root, f))
                    ):
                        dirs.clear()
                    for filename in files:
                        if not filename.endswith(".md"):
                            continue
                        file_path = os.path.join(root, filename)
                        if not os.path.isfile(file_path):
                            continue
                        rel_path = os.path.relpath(file_path, rules_dir)
                        names.append(prefix + rel_path)
            except Exception as exc:  # pylint: disable=broad-except
                logger.debug("[AGENT OPTIONS] 扫描规则目录失败 %s: %s", rules_dir, exc)
        return sorted(set(names))

    def _get_agent_option_candidates() -> Dict[str, List[str]]:
        """获取创建 Agent 高级选项的候选列表（进程内缓存）。"""
        if not _agent_option_candidates_holder:
            tools: List[str] = []
            rules: List[str] = []
            # 优先取 app.state 上的钩子（便于测试替换/扩展）
            collect_tools = getattr(
                app.state, "collect_available_tool_names", _collect_available_tool_names
            )
            collect_rules = getattr(
                app.state, "collect_available_rule_names", _collect_available_rule_names
            )
            try:
                tools = collect_tools()
            except Exception as exc:  # pylint: disable=broad-except
                logger.warning("[AGENT OPTIONS] 获取工具候选失败: %s", exc)
            try:
                rules = collect_rules()
            except Exception as exc:  # pylint: disable=broad-except
                logger.warning("[AGENT OPTIONS] 获取规则候选失败: %s", exc)
            _agent_option_candidates_holder["data"] = {
                "tools": tools,
                "rules": rules,
            }
        return _agent_option_candidates_holder["data"]

    async def get_agent_options() -> Dict[str, Any]:
        """获取创建 Agent 高级选项的候选列表（工具名/规则名）。"""
        data = _get_agent_option_candidates()
        return {"success": True, "data": data}

    def _list_plugin_tools() -> List[Dict[str, Any]]:
        """列出所有可被前端代理调用的插件工具（含来源插件名）。"""
        """列出所有可被前端代理调用的插件工具（含来源插件名）。"""
        reg = _ensure_plugin_tool_registry()
        result = []
        for name in sorted(reg._all_tools.keys()):
            tool = reg._all_tools[name]
            result.append(
                {
                    "name": name,
                    "plugin": reg._external_tool_sources.get(name, ""),
                    "description": getattr(tool, "description", ""),
                    "parameters": getattr(tool, "parameters", {}),
                }
            )
        return result

    def _call_plugin_tool(
        plugin: str, tool: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """在本地执行插件工具（校验工具来源必须匹配指定插件）。"""
        reg = _ensure_plugin_tool_registry()
        # 只允许调用来源为指定插件的工具，防止越权调用其它插件/内置工具
        if tool not in reg._external_tool_sources:
            return {
                "success": False,
                "error": {
                    "code": "TOOL_NOT_FOUND",
                    "message": f"插件工具不存在或不可代理调用: {tool}",
                },
            }
        if reg._external_tool_sources[tool] != plugin:
            return {
                "success": False,
                "error": {
                    "code": "TOOL_PLUGIN_MISMATCH",
                    "message": f"工具 {tool} 不属于插件 {plugin}",
                },
            }
        if tool not in reg._all_tools:
            return {
                "success": False,
                "error": {
                    "code": "TOOL_NOT_LOADED",
                    "message": f"插件工具未加载: {tool}",
                },
            }
        try:
            result = reg.execute_tool(tool, dict(arguments or {}))
            if isinstance(result, dict):
                return result
            return {"success": True, "stdout": str(result), "stderr": ""}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "TOOL_EXEC_FAILED", "message": str(e)},
            }

    async def _run_plugin_tool(
        node_id: str, plugin: str, tool: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """在指定节点上执行插件工具（本地/master 直接执行，子节点转发）。"""
        if node_id in (node_runtime.local_node_id, "master"):
            return _call_plugin_tool(plugin, tool, arguments)
        # 子节点转发（复用插件管理请求通道）
        node_info = node_runtime.node_registry.get(node_id)
        if node_info is None:
            return {
                "success": False,
                "error": {
                    "code": "NODE_NOT_FOUND",
                    "message": f"Node not found: {node_id}",
                },
            }
        if node_info.status != "online":
            return {
                "success": False,
                "error": {
                    "code": "NODE_OFFLINE",
                    "message": f"Node is offline: {node_id}",
                },
            }
        response = await node_connection_manager.send_request_to_node(
            node_id,
            PLUGIN_MANAGE_REQUEST,
            {
                "action": "call_tool",
                "plugin": plugin,
                "tool": tool,
                "arguments": arguments or {},
            },
            timeout=60.0,
        )
        result = response.get("payload") or {}
        return result

    @app.get("/api/plugins/{node_id}/tools", dependencies=[Depends(verify_token)])
    async def list_plugin_tools(node_id: str, request: Request) -> Dict[str, Any]:
        """列出指定节点上可被前端代理调用的插件工具（登录用户即可）。"""
        try:
            if node_id in (node_runtime.local_node_id, "master"):
                tools = _list_plugin_tools()
                return {
                    "success": True,
                    "data": {"node_id": node_id, "tools": tools},
                }
            result = await _run_plugin_manage(node_id, "list_tools", {})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "tools": result.get("tools", []),
                    },
                }
            return {
                "success": False,
                "error": result.get("error")
                or {
                    "code": "LIST_TOOLS_FAILED",
                    "message": "Failed to list plugin tools",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/plugins/{node_id}/tool-call", dependencies=[Depends(verify_token)])
    async def call_plugin_tool(
        node_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """在指定节点上代理调用插件工具（登录用户即可）。

        请求体: { plugin, tool, arguments }
        只允许调用来源为指定插件的工具；内置工具不可被代理调用。
        """
        try:
            plugin = str(request_body.get("plugin") or "").strip()
            tool = str(request_body.get("tool") or "").strip()
            arguments = request_body.get("arguments") or {}
            if not plugin or not tool:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "plugin and tool are required",
                    },
                }
            result = await _run_plugin_tool(node_id, plugin, tool, arguments)
            return result
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    def _list_plugin_functions(node_id: str) -> List[Dict[str, Any]]:
        """列出本地所有插件的私有功能（读取各插件 plugin/api.py 的 PUBLIC_FUNCTIONS）。

        插件私有功能运行在 gateway，供前端代理调用；不经过 ToolRegistry。
        """
        from jarvis.jarvis_agent.utils import list_plugins_info

        result: List[Dict[str, Any]] = []
        try:
            plugins = list_plugins_info()
        except Exception:
            plugins = []
        for p in plugins:
            name = str(p.get("name") or "") if isinstance(p, dict) else str(p)
            if not name:
                continue
            api = NodeConnectionManager._load_plugin_api(name)
            if api is None:
                continue
            functions = []
            for fn in getattr(api, "PUBLIC_FUNCTIONS", []) or []:
                if callable(getattr(api, fn, None)):
                    functions.append(fn)
            if functions:
                result.append({"plugin": name, "functions": functions})
        return result

    def _call_plugin_function(
        plugin: str,
        function: str,
        arguments: Dict[str, Any],
        user_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """在本地执行插件私有功能（白名单校验，不经过 ToolRegistry）。

        user_info 为调用者的认证信息（来自 verify_token）。仅当插件函数显式
        声明了 ``user_info`` 参数时才透传，避免破坏既有插件函数签名。
        """
        api = NodeConnectionManager._load_plugin_api(plugin)
        if api is None:
            return {
                "success": False,
                "error": {
                    "code": "FUNCTION_API_NOT_FOUND",
                    "message": f"插件 {plugin} 无私有功能层（plugin/api.py）",
                },
            }
        whitelist = getattr(api, "PUBLIC_FUNCTIONS", []) or []
        if function not in whitelist or not callable(getattr(api, function, None)):
            return {
                "success": False,
                "error": {
                    "code": "FUNCTION_NOT_ALLOWED",
                    "message": f"功能 {function} 不在插件 {plugin} 白名单内",
                },
            }
        try:
            call_kwargs = dict(arguments or {})
            try:
                import inspect

                sig = inspect.signature(getattr(api, function))
                if "user_info" in sig.parameters and "user_info" not in call_kwargs:
                    call_kwargs["user_info"] = dict(user_info or {})
            except (TypeError, ValueError):
                pass
            result = getattr(api, function)(**call_kwargs)
            if isinstance(result, dict):
                return {"success": True, "result": result}
            return {"success": True, "result": {"success": True, "data": result}}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "FUNCTION_EXEC_FAILED", "message": str(e)},
            }

    async def _run_plugin_function(
        node_id: str,
        plugin: str,
        function: str,
        arguments: Dict[str, Any],
        user_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """在指定节点上执行插件私有功能（本地/master 直接执行，子节点转发）。"""
        if node_id in (node_runtime.local_node_id, "master"):
            # 插件私有功能是同步阻塞调用（如行情抓取可能耗时 10s+），
            # 必须放入线程池执行，否则会阻塞 gateway 事件循环，导致整个网关无响应。
            return await asyncio.to_thread(
                _call_plugin_function, plugin, function, arguments, user_info
            )
        node_info = node_runtime.node_registry.get(node_id)
        if node_info is None:
            return {
                "success": False,
                "error": {
                    "code": "NODE_NOT_FOUND",
                    "message": f"Node not found: {node_id}",
                },
            }
        if node_info.status != "online":
            return {
                "success": False,
                "error": {
                    "code": "NODE_OFFLINE",
                    "message": f"Node is offline: {node_id}",
                },
            }
        response = await node_connection_manager.send_request_to_node(
            node_id,
            PLUGIN_MANAGE_REQUEST,
            {
                "action": "call_function",
                "name": plugin,
                "function": function,
                "arguments": arguments or {},
                "user_info": dict(user_info or {}),
            },
            timeout=60.0,
        )
        result = response.get("payload") or {}
        return result

    @app.get("/api/plugins/{node_id}/functions", dependencies=[Depends(verify_token)])
    async def list_plugin_functions(node_id: str, request: Request) -> Dict[str, Any]:
        """列出指定节点上可被前端代理调用的插件私有功能（登录用户即可）。"""
        try:
            if node_id in (node_runtime.local_node_id, "master"):
                functions = _list_plugin_functions(node_id)
                return {
                    "success": True,
                    "data": {"node_id": node_id, "plugins": functions},
                }
            result = await _run_plugin_manage(node_id, "list_functions", {})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "plugins": result.get("functions", []),
                    },
                }
            return {
                "success": False,
                "error": result.get("error")
                or {
                    "code": "LIST_FUNCTIONS_FAILED",
                    "message": "Failed to list plugin functions",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post(
        "/api/plugins/{node_id}/function-call", dependencies=[Depends(verify_token)]
    )
    async def call_plugin_function(
        node_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """在指定节点上代理调用插件私有功能（登录用户即可）。

        请求体: { plugin, function, arguments }
        只允许调用插件 api.py PUBLIC_FUNCTIONS 白名单内的功能；不经过 ToolRegistry。
        """
        try:
            plugin = str(request_body.get("plugin") or "").strip()
            function = str(request_body.get("function") or "").strip()
            arguments = request_body.get("arguments") or {}
            if not plugin or not function:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "plugin and function are required",
                    },
                }
            result = await _run_plugin_function(
                node_id,
                plugin,
                function,
                arguments,
                getattr(request.state, "user_info", None),
            )
            return result
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get("/api/plugins", dependencies=[Depends(verify_token)])
    async def list_plugins(request: Request, node_id: str = "master") -> Dict[str, Any]:
        """列出指定节点已安装的插件（登录用户即可）。

        插件清单同时承载前端扩展声明（frontend.sidebar_views 等），活动栏图标
        需要普通登录用户也能读取；管理类操作（install/uninstall/upgrade/...）
        仍由各自端点校验 admin:plugins。
        """
        try:
            result = await _run_plugin_manage(node_id, "list", {})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "plugins": result.get("plugins", []),
                        "output": result.get("output", []),
                    },
                }
            error = result.get("error") or {
                "code": "LIST_PLUGINS_FAILED",
                "message": "Failed to list plugins",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get("/api/plugins/market", dependencies=[Depends(verify_token)])
    async def list_market_plugins_api(request: Request) -> Dict[str, Any]:
        """列出插件市场中的可用插件（需要 admin:plugins 权限）。

        从配置的插件市场仓库（plugin_market_repos）拉取并解析市场清单，
        支持分页（page/page_size）与搜索过滤（keyword/category/market_repo/
        installed/installed_names），返回可浏览/安装的社区插件列表。
        """
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "admin:plugins"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: admin:plugins",
                    },
                }
            from jarvis.jarvis_agent.utils import list_market_plugins
            from jarvis.jarvis_agent.utils import filter_market_plugins

            qp = request.query_params
            plugins = list_market_plugins()

            def _to_int(value, default):
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return default

            def _to_bool(value):
                if value is None:
                    return None
                return str(value).strip().lower() in ("1", "true", "yes", "on")

            installed_names_raw = qp.get("installed_names", "")
            result = filter_market_plugins(
                plugins,
                keyword=qp.get("keyword", ""),
                category=qp.get("category", ""),
                market_repo=qp.get("market_repo", ""),
                installed_names=set(
                    n.strip() for n in installed_names_raw.split(",") if n.strip()
                )
                if installed_names_raw
                else None,
                installed=_to_bool(qp.get("installed")),
                page=_to_int(qp.get("page"), 1),
                page_size=_to_int(qp.get("page_size"), 20),
            )
            return {
                "success": True,
                "data": {
                    "plugins": result["plugins"],
                    "total": result["total"],
                    "page": result["page"],
                    "page_size": result["page_size"],
                    "total_pages": result["total_pages"],
                    "filters": result["filters"],
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/plugins/install", dependencies=[Depends(verify_token)])
    async def install_plugin_api(
        request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """在指定节点安装插件（需要 admin:plugins 权限）。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "admin:plugins"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: admin:plugins",
                    },
                }
            node_id = str(request_body.get("node_id") or "master")
            source = str(request_body.get("source") or "")
            force = bool(request_body.get("force", False))
            if not source:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "source is required",
                    },
                }
            result = await _run_plugin_manage(
                node_id, "install", {"source": source, "force": force}
            )
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "output": result.get("output", []),
                    },
                }
            error = result.get("error") or {
                "code": "INSTALL_PLUGIN_FAILED",
                "message": "Failed to install plugin",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/plugins/{name}/uninstall", dependencies=[Depends(verify_token)])
    async def uninstall_plugin_api(
        name: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """卸载指定节点的插件（需要 admin:plugins 权限）。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "admin:plugins"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: admin:plugins",
                    },
                }
            node_id = str(request_body.get("node_id") or "master")
            result = await _run_plugin_manage(node_id, "uninstall", {"name": name})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "output": result.get("output", []),
                    },
                }
            error = result.get("error") or {
                "code": "UNINSTALL_PLUGIN_FAILED",
                "message": "Failed to uninstall plugin",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/plugins/{name}/upgrade", dependencies=[Depends(verify_token)])
    async def upgrade_plugin_api(
        name: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """升级指定节点的插件（需要 admin:plugins 权限）。"""
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "admin:plugins"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: admin:plugins",
                    },
                }
            node_id = str(request_body.get("node_id") or "master")
            result = await _run_plugin_manage(node_id, "upgrade", {"name": name})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "output": result.get("output", []),
                    },
                }
            error = result.get("error") or {
                "code": "UPGRADE_PLUGIN_FAILED",
                "message": "Failed to upgrade plugin",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/plugins/{name}/disable", dependencies=[Depends(verify_token)])
    async def disable_plugin_api(
        name: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """禁用指定节点的插件（需要 admin:plugins 权限，Issue #311）。

        禁用后该插件的扩展点不再注册（工具/规则/MCP/LSP/事件回调/平台/
        定时动作/审计/消息类型/Agent 类型/网关路由中间件等），但插件目录
        与私有配置保留，可随时重新启用。内置插件也可禁用。
        """
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "admin:plugins"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: admin:plugins",
                    },
                }
            node_id = str(request_body.get("node_id") or "master")
            result = await _run_plugin_manage(node_id, "disable", {"name": name})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "disabled": True,
                        "output": result.get("output", []),
                    },
                }
            error = result.get("error") or {
                "code": "DISABLE_PLUGIN_FAILED",
                "message": "Failed to disable plugin",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.post("/api/plugins/{name}/enable", dependencies=[Depends(verify_token)])
    async def enable_plugin_api(
        name: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """启用指定节点的插件（需要 admin:plugins 权限，Issue #311）。

        从禁用集合中移除该插件 ID，重新加载其扩展点。
        """
        try:
            user_info = getattr(request.state, "user_info", None)
            if node_config.is_master and _check_permission(user_info, "admin:plugins"):
                return {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied: admin:plugins",
                    },
                }
            node_id = str(request_body.get("node_id") or "master")
            result = await _run_plugin_manage(node_id, "enable", {"name": name})
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "disabled": False,
                        "output": result.get("output", []),
                    },
                }
            error = result.get("error") or {
                "code": "ENABLE_PLUGIN_FAILED",
                "message": "Failed to enable plugin",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    @app.get(
        "/api/plugins/{node_id}/{name}/frontend/{path:path}",
        dependencies=[Depends(verify_token)],
    )
    async def serve_plugin_frontend(
        node_id: str, name: str, path: str, request: Request
    ) -> Dict[str, Any]:
        """读取指定节点插件的前端资源文件（登录用户即可）。

        插件前端 JS/SVG 由活动栏图标等普通用户界面动态加载，因此不做
        admin:plugins 校验；路径穿越由 _read_plugin_frontend_file 拦截。
        """
        try:
            result = await _run_plugin_manage(
                node_id, "serve_frontend", {"name": name, "path": path}
            )
            if result.get("success"):
                return {
                    "success": True,
                    "data": {
                        "node_id": node_id,
                        "name": name,
                        "content": result.get("content", ""),
                        "content_type": result.get("content_type", "text/plain"),
                    },
                }
            error = result.get("error") or {
                "code": "SERVE_FRONTEND_FAILED",
                "message": "Failed to serve plugin frontend",
            }
            return {"success": False, "error": error}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_content_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            file_path = str(payload.get("path", "")).strip()
            try:
                target_path = _validate_absolute_file_path(file_path)
            except ValueError as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": str(exc),
                    },
                }
            except FileNotFoundError as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": str(exc),
                    },
                }
            except IsADirectoryError as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_A_FILE",
                        "message": str(exc),
                    },
                }

            if target_path.stat().st_size > MAX_FILE_SIZE_BYTES:
                return {
                    "success": False,
                    "error": {
                        "code": "FILE_TOO_LARGE",
                        "message": "File size exceeds 10MB limit",
                    },
                }

            with open(target_path, "rb") as binary_file:
                file_header = binary_file.read(BINARY_FILE_SAMPLE_SIZE)

            if b"\x00" in file_header:
                return {
                    "success": False,
                    "error": {
                        "code": "BINARY_FILE_NOT_SUPPORTED",
                        "message": "Binary file is not supported",
                    },
                }

            try:
                with open(target_path, "r", encoding="utf-8") as file:
                    file_content = file.read()
            except UnicodeDecodeError:
                return {
                    "success": False,
                    "error": {
                        "code": "BINARY_FILE_NOT_SUPPORTED",
                        "message": "Binary file is not supported",
                    },
                }

            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "content": file_content,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_content_base64_request(
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """读取文件并按 base64 返回内容，供前端 <img src> 等直接嵌入二进制文件。

        与 /file-content 的区别：/file-content 只返回 UTF-8 文本（二进制直接拒绝），
        本接口返回 base64，用于 Markdown 预览里的本地图片（![](...) 引用 Agent 本地
        相对路径）等场景。

        安全约束：
          - 路径必须为绝对路径且存在（复用 _validate_absolute_file_path）；
          - 大小上限 MAX_FILE_SIZE_BYTES，避免把大文件塞进 JSON 响应；
          - 权限沿用 file:read（见 _file_perm_map）。

        返回：{success, data: {path, mime, size, content_base64}}
        """
        import base64
        import mimetypes

        try:
            file_path = str(payload.get("path", "")).strip()
            try:
                target_path = _validate_absolute_file_path(file_path)
            except ValueError as exc:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PATH", "message": str(exc)},
                }
            except FileNotFoundError as exc:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": str(exc)},
                }
            except IsADirectoryError as exc:
                return {
                    "success": False,
                    "error": {"code": "NOT_A_FILE", "message": str(exc)},
                }

            file_size = target_path.stat().st_size
            if file_size > MAX_FILE_SIZE_BYTES:
                return {
                    "success": False,
                    "error": {
                        "code": "FILE_TOO_LARGE",
                        "message": "File size exceeds 10MB limit",
                    },
                }

            with open(target_path, "rb") as binary_file:
                raw = binary_file.read()

            mime, _ = mimetypes.guess_type(str(target_path))
            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "mime": mime or "application/octet-stream",
                    "size": len(raw),
                    "content_base64": base64.b64encode(raw).decode("ascii"),
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_stat_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            file_path = str(payload.get("path", "")).strip()
            try:
                target_path = _validate_absolute_file_path(file_path)
            except ValueError as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": str(exc),
                    },
                }
            except FileNotFoundError as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": str(exc),
                    },
                }
            except IsADirectoryError as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_A_FILE",
                        "message": str(exc),
                    },
                }

            file_stat = target_path.stat()
            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "mtime_ns": file_stat.st_mtime_ns,
                    "size": file_stat.st_size,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # ------------------------------------------------------------------
    # 节点文件直传（file-transfer）：daemon 与节点之间搬运大文件
    # ------------------------------------------------------------------
    # 背景：daemon 侧 fs.transfer.daemon_to_node/node_to_daemon 在 daemon 内部循环分块，经网关
    # WS 转发到目标节点，字节不进入 Agent 上下文。因 WS 转发 body 是 JSON
    # 字符串，二进制统一用 base64 承载，单块上限 8MiB（base64 后约 10.7MiB，
    # 低于 uvicorn 默认 16MiB 的 WS 消息上限）。
    #
    # 安全：节点侧所有落盘路径必须收敛到 ~/.jarvis/transfers/ 之下，绝对路径
    # 去根后保留原结构（/data/a.txt -> transfers/data/a.txt），相对路径直接
    # 拼接；任何试图逃出该目录的路径（.. 穿越）都会被拒绝。
    _TRANSFER_MAX_CHUNK_BYTES = 8 * 1024 * 1024

    # dir 模式打包缓存：{tar_path: (source_path, mtime, size)}。
    # download 分块请求每块都会到达本函数，若每次都重新打包整个目录，大目录
    # 会被打包 N 次（N=分块数），代价极高。这里按 tar 路径缓存，命中且源目录
    # mtime 未变时直接复用；分块读到 eof 后删除 tar 并清缓存。
    _transfer_dir_tar_cache: Dict[str, Any] = {}

    def _transfer_pack_dir(source_path: str) -> str:
        """把目录打包为 <source>.outgoing.tar 并返回 tar 路径（带缓存）。"""
        import tarfile

        tar_path = source_path.rstrip("/\\") + ".outgoing.tar"
        try:
            mtime = os.path.getmtime(source_path)
        except OSError:
            mtime = None
        cached = _transfer_dir_tar_cache.get(tar_path)
        if (
            cached is not None
            and os.path.isfile(tar_path)
            and cached[0] == source_path
            and cached[1] == mtime
        ):
            return tar_path
        # 以目录名作为 tar 内顶层目录，保留相对结构
        with tarfile.open(tar_path, "w") as tar:
            tar.add(source_path, arcname=os.path.basename(source_path))
        _transfer_dir_tar_cache[tar_path] = (
            source_path,
            mtime,
            os.path.getsize(tar_path),
        )
        return tar_path

    def _transfer_cleanup_dir_tar(tar_path: str) -> None:
        """删除 dir 模式临时 tar 并清缓存（幂等）。"""
        _transfer_dir_tar_cache.pop(tar_path, None)
        try:
            os.remove(tar_path)
        except OSError:
            pass

    def _transfer_root_dir() -> str:
        """返回文件直传的收敛根目录（~/.jarvis/transfers）。"""
        from jarvis.jarvis_utils.config import get_data_dir

        root = os.path.join(get_data_dir(), "transfers")
        os.makedirs(root, exist_ok=True)
        return root

    def _resolve_transfer_path(raw_path: str) -> str:
        """把用户传入的路径收敛到 transfers 根目录之下。

        - 绝对路径：去掉根（含 Windows 盘符），保留原路径结构后拼接；
        - 相对路径：直接拼接；
        - 任何规范化后逃出根目录的路径（如 ../../etc/passwd）都会抛 ValueError。
        """
        root = os.path.realpath(_transfer_root_dir())
        text = str(raw_path or "").strip()
        if not text:
            raise ValueError("path is required")

        # Windows 盘符（C:\... 或 C:/...）需要单独剥离，os.path.isabs 在
        # POSIX 下不认盘符，但节点可能是 Windows，故统一处理。
        drive, rest = os.path.splitdrive(text)
        if drive or os.path.isabs(text):
            # 去掉根与盘符，仅保留相对结构
            relative = rest.lstrip("/\\") if drive else text.lstrip("/\\")
        else:
            relative = text

        candidate = os.path.realpath(os.path.join(root, relative))
        # 用 commonpath 校验是否仍在根目录内，防止 .. 穿越
        if candidate != root and os.path.commonpath([root, candidate]) != root:
            raise ValueError(f"path escapes transfer root: {raw_path}")
        return candidate

    async def _handle_file_transfer_upload(payload: Dict[str, Any]) -> Dict[str, Any]:
        """处理文件直传的上传分块：把 base64 分块按 offset 写入目标文件。

        payload 字段：
          - path: 目标路径（会被收敛到 transfers 根目录下）
          - data: base64 编码的分块数据
          - offset: 写入偏移（>=0）
          - mode: "file" | "dir"（dir 表示 data 是 tar 分块）
          - truncate: 首块传 True 时清空目标文件
          - final: dir 模式下最后一块传 True 时解包 tar 到目标目录
        """
        import base64
        import tarfile

        try:
            raw_path = str(payload.get("path", "")).strip()
            try:
                target_path = _resolve_transfer_path(raw_path)
            except ValueError as exc:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PATH", "message": str(exc)},
                }

            mode = str(payload.get("mode") or "file").strip().lower()
            if mode not in ("file", "dir"):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_MODE",
                        "message": "mode must be 'file' or 'dir'",
                    },
                }

            data_b64 = payload.get("data")
            if not isinstance(data_b64, str):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_DATA",
                        "message": "data must be a base64 string",
                    },
                }
            try:
                chunk = base64.b64decode(data_b64)
            except Exception as exc:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_DATA",
                        "message": f"invalid base64 data: {exc}",
                    },
                }

            if len(chunk) > _TRANSFER_MAX_CHUNK_BYTES:
                return {
                    "success": False,
                    "error": {
                        "code": "CHUNK_TOO_LARGE",
                        "message": f"chunk exceeds {_TRANSFER_MAX_CHUNK_BYTES} bytes",
                    },
                }

            try:
                offset = int(payload.get("offset") or 0)
            except (TypeError, ValueError):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_OFFSET",
                        "message": "offset must be an integer",
                    },
                }
            if offset < 0:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_OFFSET",
                        "message": "offset must be >= 0",
                    },
                }

            # dir 模式：分块先落到 <目标>.incoming.tar，最后一块再解包
            write_path = target_path + ".incoming.tar" if mode == "dir" else target_path
            os.makedirs(os.path.dirname(write_path) or ".", exist_ok=True)

            truncate = bool(payload.get("truncate"))
            # 首块 truncate 或文件不存在时用 "wb"，否则用 "r+b" 定位写入。
            # truncate 分支同样 seek 到 offset：truncate 只表示"从零开始重建"，
            # 并不隐含 offset==0，调用方仍可能带非零 offset 追加写入。
            if truncate or not os.path.exists(write_path):
                with open(write_path, "wb") as fh:
                    if offset:
                        fh.seek(offset)
                    fh.write(chunk)
            else:
                with open(write_path, "r+b") as fh:
                    fh.seek(offset)
                    fh.write(chunk)

            written = len(chunk)
            size = os.path.getsize(write_path)

            # dir 模式最后一块：解包 tar 到目标目录并删除临时 tar
            if mode == "dir" and bool(payload.get("final")):
                os.makedirs(target_path, exist_ok=True)
                with tarfile.open(write_path, "r") as tar:
                    _safe_extract_tar(tar, target_path)
                os.remove(write_path)

            # 不返回块级 sha256：daemon 只用整包 sha256 校验，块级摘要无人消费，
            # 每块额外计算一次会白白消耗 CPU（大块时尤为明显）。
            return {
                "success": True,
                "data": {
                    "path": target_path,
                    "offset": offset,
                    "written": written,
                    "size": size,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as exc:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(exc)},
            }

    def _safe_extract_tar(tar: Any, dest_dir: str) -> None:
        """解包 tar 到 dest_dir，拒绝任何逃出目标目录的成员（防 tar 穿越）。"""
        root = os.path.realpath(dest_dir)
        for member in tar.getmembers():
            member_path = os.path.realpath(os.path.join(root, member.name))
            if member_path != root and os.path.commonpath([root, member_path]) != root:
                raise ValueError(f"tar member escapes dest dir: {member.name}")
        try:
            # Python 3.12+ 支持 filter；"tar" 保留权限/时间等元数据，同时拒绝
            # 绝对路径与 .. 穿越，与本函数的手工校验互补。旧版本无此参数。
            tar.extractall(root, filter="tar")  # nosec B202 - 上方已手工校验成员
        except TypeError:
            tar.extractall(root)  # nosec B202 - 旧版 Python 无 filter，成员已手工校验

    async def _handle_file_transfer_download(payload: Dict[str, Any]) -> Dict[str, Any]:
        """处理文件直传的下载分块：读取文件（或目录 tar）的 offset 起 length 字节。

        payload 字段：
          - path: 源路径（会被收敛到 transfers 根目录下）
          - offset: 起始偏移（>=0）
          - length: 读取长度（<= 8MiB）
          - mode: "file" | "dir"（dir 表示把目录打包为 tar 后分块）
        """
        import base64

        try:
            raw_path = str(payload.get("path", "")).strip()
            try:
                source_path = _resolve_transfer_path(raw_path)
            except ValueError as exc:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PATH", "message": str(exc)},
                }

            mode = str(payload.get("mode") or "file").strip().lower()
            if mode not in ("file", "dir"):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_MODE",
                        "message": "mode must be 'file' or 'dir'",
                    },
                }

            try:
                offset = int(payload.get("offset") or 0)
                length = int(payload.get("length") or _TRANSFER_MAX_CHUNK_BYTES)
            except (TypeError, ValueError):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_RANGE",
                        "message": "offset/length must be integers",
                    },
                }
            if offset < 0 or length < 0:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_RANGE",
                        "message": "offset/length must be >= 0",
                    },
                }
            if length > _TRANSFER_MAX_CHUNK_BYTES:
                length = _TRANSFER_MAX_CHUNK_BYTES

            # dir 模式：把目录打包为 tar 落到 <path>.outgoing.tar 后按文件读取
            read_path = source_path
            is_dir_tar = False
            if mode == "dir":
                if not os.path.isdir(source_path):
                    return {
                        "success": False,
                        "error": {
                            "code": "NOT_A_DIRECTORY",
                            "message": f"not a directory: {raw_path}",
                        },
                    }
                # 分块请求会多次到达，打包结果按源目录 mtime 缓存复用
                read_path = _transfer_pack_dir(source_path)
                is_dir_tar = True
            elif not os.path.isfile(source_path):
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": f"file not found: {raw_path}",
                    },
                }

            total_size = os.path.getsize(read_path)
            with open(read_path, "rb") as fh:
                fh.seek(offset)
                chunk = fh.read(length)

            eof = offset + len(chunk) >= total_size
            # dir 模式最后一块读完后清理临时 tar，避免残留
            if is_dir_tar and eof:
                _transfer_cleanup_dir_tar(read_path)
            return {
                "success": True,
                "data": {
                    "path": source_path,
                    "offset": offset,
                    "size": total_size,
                    "eof": eof,
                    "data": base64.b64encode(chunk).decode("ascii"),
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as exc:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(exc)},
            }

    async def _handle_file_write_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            file_path = str(payload.get("path", "")).strip()
            if not file_path:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Path is required",
                    },
                }

            target_path = pathlib.Path(file_path)
            if not target_path.is_absolute():
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Path must be absolute",
                    },
                }

            file_content = payload.get("content")
            if not isinstance(file_content, str):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_CONTENT",
                        "message": "Content must be a string",
                    },
                }

            encoded_content = file_content.encode("utf-8")
            if len(encoded_content) > MAX_FILE_SIZE_BYTES:
                return {
                    "success": False,
                    "error": {
                        "code": "FILE_TOO_LARGE",
                        "message": "File size exceeds 10MB limit",
                    },
                }

            target_path = target_path.resolve(strict=False)
            parent_directory = target_path.parent

            if not parent_directory.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_DIRECTORY_NOT_FOUND",
                        "message": f"Parent directory does not exist: {parent_directory}",
                    },
                }

            if not parent_directory.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_NOT_A_DIRECTORY",
                        "message": f"Parent path is not a directory: {parent_directory}",
                    },
                }

            with open(target_path, "w", encoding="utf-8") as file:
                file.write(file_content)

            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "bytes_written": len(encoded_content),
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_upload_raw_request(
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """把 base64 编码的文件内容按原文件名写入指定绝对路径（二进制安全）。

        与 /upload 的区别：不做 uuid 重命名、不限 uploads 目录，直接写入调用方
        给出的绝对路径，供前端目录树「上传」使用。
        """
        import base64

        try:
            file_path = str(payload.get("path", "")).strip()
            if not file_path:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PATH", "message": "Path is required"},
                }

            target_path = pathlib.Path(file_path)
            if not target_path.is_absolute():
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Path must be absolute",
                    },
                }

            raw_data = payload.get("data")
            if not isinstance(raw_data, str) or not raw_data:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_DATA",
                        "message": "Data must be a non-empty base64 string",
                    },
                }

            # 兼容 dataURL 前缀（data:...;base64,xxxx）
            if "," in raw_data and raw_data.strip().lower().startswith("data:"):
                raw_data = raw_data.split(",", 1)[1]

            try:
                file_bytes = base64.b64decode(raw_data, validate=True)
            except Exception:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_DATA",
                        "message": "Data is not valid base64",
                    },
                }

            # 单文件上限：默认 10MB（前端目录树「上传」场景）。诊断/传输大文件
            # （如 daemon 可执行文件）时可通过 payload.max_size_bytes 显式放宽，
            # 上限受 MAX_FILE_SIZE_BYTES_HARD 约束，避免被滥用为无限制写盘。
            _req_max = payload.get("max_size_bytes")
            _size_limit = MAX_FILE_SIZE_BYTES
            if isinstance(_req_max, int) and _req_max > 0:
                _size_limit = min(_req_max, MAX_FILE_SIZE_BYTES_HARD)
            if len(file_bytes) > _size_limit:
                return {
                    "success": False,
                    "error": {
                        "code": "FILE_TOO_LARGE",
                        "message": f"File size exceeds {_size_limit} bytes limit",
                    },
                }

            target_path = target_path.resolve(strict=False)
            overwrite = bool(payload.get("overwrite", True))
            if not overwrite and target_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "ALREADY_EXISTS",
                        "message": f"Path already exists: {target_path}",
                    },
                }

            parent_directory = target_path.parent
            if not parent_directory.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_DIRECTORY_NOT_FOUND",
                        "message": f"Parent directory does not exist: {parent_directory}",
                    },
                }

            if not parent_directory.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_NOT_A_DIRECTORY",
                        "message": f"Parent path is not a directory: {parent_directory}",
                    },
                }

            with open(target_path, "wb") as file:
                file.write(file_bytes)

            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "bytes_written": len(file_bytes),
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_create_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            file_path = str(payload.get("path", "")).strip()
            if not file_path:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Path is required",
                    },
                }

            target_path = pathlib.Path(file_path)
            if not target_path.is_absolute():
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Path must be absolute",
                    },
                }

            file_content = payload.get("content", "")
            if not isinstance(file_content, str):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_CONTENT",
                        "message": "Content must be a string",
                    },
                }

            encoded_content = file_content.encode("utf-8")
            if len(encoded_content) > MAX_FILE_SIZE_BYTES:
                return {
                    "success": False,
                    "error": {
                        "code": "FILE_TOO_LARGE",
                        "message": "File size exceeds 10MB limit",
                    },
                }

            kind = str(payload.get("kind", "file")).strip() or "file"
            if kind not in ("file", "directory"):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_KIND",
                        "message": "Kind must be 'file' or 'directory'",
                    },
                }

            target_path = target_path.resolve(strict=False)
            if target_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "ALREADY_EXISTS",
                        "message": f"Path already exists: {target_path}",
                    },
                }

            parent_directory = target_path.parent
            if not parent_directory.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_DIRECTORY_NOT_FOUND",
                        "message": f"Parent directory does not exist: {parent_directory}",
                    },
                }

            if not parent_directory.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_NOT_A_DIRECTORY",
                        "message": f"Parent path is not a directory: {parent_directory}",
                    },
                }

            if kind == "directory":
                target_path.mkdir(parents=False, exist_ok=False)
                bytes_written = 0
            else:
                with open(target_path, "x", encoding="utf-8") as file:
                    file.write(file_content)
                bytes_written = len(encoded_content)

            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "kind": kind,
                    "bytes_written": bytes_written,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {
                    "code": "PERMISSION_DENIED",
                    "message": "Permission denied",
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_delete_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            file_path = str(payload.get("path", "")).strip()
            if not file_path:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PATH", "message": "Path is required"},
                }

            target_path = pathlib.Path(file_path)
            if not target_path.is_absolute():
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Path must be absolute",
                    },
                }

            target_path = target_path.resolve(strict=False)
            if not target_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": f"Path does not exist: {target_path}",
                    },
                }

            recursive = bool(payload.get("recursive", False))
            kind = "file"
            if target_path.is_dir():
                kind = "directory"
                if recursive:
                    shutil.rmtree(target_path)
                else:
                    try:
                        target_path.rmdir()
                    except OSError:
                        return {
                            "success": False,
                            "error": {
                                "code": "DIRECTORY_NOT_EMPTY",
                                "message": f"Directory is not empty: {target_path}",
                            },
                        }
            else:
                target_path.unlink()

            return {
                "success": True,
                "data": {"path": str(target_path), "kind": kind},
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_file_rename_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            old_path = str(payload.get("path", "")).strip()
            new_path = str(payload.get("new_path", "")).strip()
            if not old_path or not new_path:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Both path and new_path are required",
                    },
                }

            source_path = pathlib.Path(old_path)
            target_path = pathlib.Path(new_path)
            if not source_path.is_absolute() or not target_path.is_absolute():
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PATH",
                        "message": "Paths must be absolute",
                    },
                }

            source_path = source_path.resolve(strict=False)
            target_path = target_path.resolve(strict=False)
            if not source_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": f"Path does not exist: {source_path}",
                    },
                }

            if source_path == target_path:
                return {
                    "success": True,
                    "data": {
                        "path": str(source_path),
                        "new_path": str(target_path),
                        "kind": "directory" if source_path.is_dir() else "file",
                    },
                }

            if target_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "ALREADY_EXISTS",
                        "message": f"Path already exists: {target_path}",
                    },
                }

            parent_directory = target_path.parent
            if not parent_directory.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_DIRECTORY_NOT_FOUND",
                        "message": f"Parent directory does not exist: {parent_directory}",
                    },
                }

            if not parent_directory.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "PARENT_NOT_A_DIRECTORY",
                        "message": f"Parent path is not a directory: {parent_directory}",
                    },
                }

            kind = "directory" if source_path.is_dir() else "file"
            source_path.rename(target_path)

            return {
                "success": True,
                "data": {
                    "path": str(source_path),
                    "new_path": str(target_path),
                    "kind": kind,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # --- Git 只读接口（查看提交历史/详情/diff/分支） ---
    GIT_COMMAND_TIMEOUT_SECONDS = 30
    GIT_LOG_MAX_LIMIT = 500

    def _resolve_git_repo_path(payload: Dict[str, Any]) -> Dict[str, Any]:
        """校验并解析 git 命令的工作目录（必须为存在的绝对路径目录）。"""
        import pathlib

        raw_path = str(payload.get("path", "")).strip()
        if not raw_path:
            return {
                "success": False,
                "error": {"code": "INVALID_PATH", "message": "Path is required"},
            }
        target_path = pathlib.Path(raw_path).expanduser()
        if not target_path.is_absolute():
            return {
                "success": False,
                "error": {
                    "code": "INVALID_PATH",
                    "message": "Path must be absolute",
                },
            }
        target_path = target_path.resolve()
        if not target_path.exists():
            return {
                "success": False,
                "error": {
                    "code": "NOT_FOUND",
                    "message": f"Path does not exist: {raw_path}",
                },
            }
        if not target_path.is_dir():
            return {
                "success": False,
                "error": {
                    "code": "NOT_A_DIRECTORY",
                    "message": f"Path is not a directory: {raw_path}",
                },
            }
        return {"success": True, "data": {"path": target_path}}

    def _run_git(args: List[str], repo_path: "pathlib.Path") -> Dict[str, Any]:
        """在指定目录非交互执行 git 命令，统一处理异常与错误。"""
        import subprocess

        try:
            completed = subprocess.run(
                ["git", *args],
                cwd=str(repo_path),
                capture_output=True,
                text=True,
                timeout=GIT_COMMAND_TIMEOUT_SECONDS,
            )
        except FileNotFoundError:
            return {
                "success": False,
                "error": {
                    "code": "GIT_NOT_AVAILABLE",
                    "message": "git executable not found",
                },
            }
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": {
                    "code": "GIT_TIMEOUT",
                    "message": "git command timed out",
                },
            }
        except Exception as e:  # noqa: BLE001
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

        if completed.returncode != 0:
            stderr = (completed.stderr or "").strip()
            if "not a git repository" in stderr.lower():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_A_GIT_REPO",
                        "message": stderr or "Not a git repository",
                    },
                }
            return {
                "success": False,
                "error": {
                    "code": "GIT_COMMAND_FAILED",
                    "message": stderr or "git command failed",
                },
            }
        return {"success": True, "data": {"stdout": completed.stdout or ""}}

    async def _handle_git_log_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        """获取提交历史列表（含 parents/作者/时间/refs）。"""
        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = resolved["data"]["path"]

            try:
                limit = int(payload.get("limit", 100))
            except (TypeError, ValueError):
                limit = 100
            limit = max(1, min(limit, GIT_LOG_MAX_LIMIT))
            try:
                skip = int(payload.get("skip", 0))
            except (TypeError, ValueError):
                skip = 0
            skip = max(0, skip)

            # 多取一条用于判断是否还有更多
            # %b 为提交正文（不含首行 subject），供前端展示/复制完整 commit 信息。
            # 用 %x1e（记录分隔符）分隔每条提交，避免多行 body 中的换行破坏记录结构。
            fmt = "%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%D%x1f%b%x1e"
            result = _run_git(
                [
                    "log",
                    f"--pretty=format:{fmt}",
                    f"--skip={skip}",
                    "-n",
                    str(limit + 1),
                ],
                repo_path,
            )
            if not result.get("success"):
                return result

            raw = result["data"]["stdout"]
            # 每条记录以 %x1e 结尾，git 会在记录间补一个换行，故 strip 掉记录首尾空白
            records = [rec.strip() for rec in raw.split("\x1e") if rec.strip()]
            has_more = len(records) > limit
            records = records[:limit]

            # 仅在首页（skip==0）统计实际提交总数，供前端展示真实数量
            total = None
            if skip == 0:
                count_result = _run_git(["rev-list", "--count", "HEAD"], repo_path)
                if count_result.get("success"):
                    try:
                        total = int(count_result["data"]["stdout"].strip())
                    except (TypeError, ValueError):
                        total = None

            commits = []
            for record in records:
                parts = record.split("\x1f")
                while len(parts) < 8:
                    parts.append("")
                refs_raw = parts[6].strip()
                refs = [r.strip() for r in refs_raw.split(",") if r.strip()]
                commits.append(
                    {
                        "hash": parts[0],
                        "parents": [p for p in parts[1].split() if p],
                        "author": parts[2],
                        "email": parts[3],
                        "date": parts[4],
                        "subject": parts[5],
                        "refs": refs,
                        "body": parts[7].strip(),
                    }
                )

            return {
                "success": True,
                "data": {"commits": commits, "has_more": has_more, "total": total},
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git log failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_git_commit_detail_request(
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """获取某次提交的元信息与文件变更列表（含增删统计）。"""
        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = resolved["data"]["path"]

            commit_hash = str(payload.get("hash", "")).strip()
            if not commit_hash:
                return {
                    "success": False,
                    "error": {"code": "INVALID_HASH", "message": "Hash is required"},
                }

            fmt = "%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s"
            result = _run_git(
                [
                    "show",
                    "--numstat",
                    f"--pretty=format:{fmt}",
                    "--no-renames",
                    commit_hash,
                ],
                repo_path,
            )
            if not result.get("success"):
                return result

            raw = result["data"]["stdout"]
            lines = raw.split("\n")
            if not lines:
                return {
                    "success": False,
                    "error": {
                        "code": "COMMIT_NOT_FOUND",
                        "message": f"Commit not found: {commit_hash}",
                    },
                }

            header_parts = lines[0].split("\x1f")
            while len(header_parts) < 6:
                header_parts.append("")
            commit = {
                "hash": header_parts[0],
                "parents": [p for p in header_parts[1].split() if p],
                "author": header_parts[2],
                "email": header_parts[3],
                "date": header_parts[4],
                "subject": header_parts[5],
            }

            files = []
            for line in lines[1:]:
                if not line.strip():
                    continue
                fields = line.split("\t")
                if len(fields) < 3:
                    continue
                additions_raw, deletions_raw, file_path = (
                    fields[0],
                    fields[1],
                    "\t".join(fields[2:]),
                )
                is_binary = additions_raw == "-" or deletions_raw == "-"
                try:
                    additions = 0 if is_binary else int(additions_raw)
                    deletions = 0 if is_binary else int(deletions_raw)
                except ValueError:
                    additions, deletions, is_binary = 0, 0, True
                files.append(
                    {
                        "path": file_path,
                        "additions": additions,
                        "deletions": deletions,
                        "binary": is_binary,
                    }
                )

            return {
                "success": True,
                "data": {"commit": commit, "files": files},
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git commit-detail failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_git_diff_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        """获取某文件在某次提交中的 diff 文本。"""
        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = resolved["data"]["path"]

            commit_hash = str(payload.get("hash", "")).strip()
            if not commit_hash:
                return {
                    "success": False,
                    "error": {"code": "INVALID_HASH", "message": "Hash is required"},
                }
            file_path = str(payload.get("file", "")).strip()
            if not file_path:
                return {
                    "success": False,
                    "error": {"code": "INVALID_FILE", "message": "File is required"},
                }

            result = _run_git(
                [
                    "show",
                    "--no-renames",
                    "--format=",
                    commit_hash,
                    "--",
                    file_path,
                ],
                repo_path,
            )
            if not result.get("success"):
                return result

            # 不截断：完整返回 diff 文本（truncated 恒为 False，保留字段以兼容前端）
            return {
                "success": True,
                "data": {"diff": result["data"]["stdout"], "truncated": False},
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git diff failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_git_patch_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        """为选中的一个或多个提交生成补丁（只读）。

        单个提交返回 format-patch 生成的 .patch 文本；
        多个提交把每个提交的 patch 打包成 .tar.gz（内存中），以 base64 返回。
        """
        import base64
        import io
        import re
        import tarfile

        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = resolved["data"]["path"]

            raw_commits = payload.get("commits")
            if not isinstance(raw_commits, list) or not raw_commits:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_COMMITS",
                        "message": "commits must be a non-empty list",
                    },
                }
            commits = [str(c).strip() for c in raw_commits if str(c).strip()]
            if not commits:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_COMMITS",
                        "message": "commits must be a non-empty list",
                    },
                }

            # 逐个提交生成 patch 文本（format-patch -1 <hash> --stdout）
            patches = []  # [(filename, content)]
            for index, commit_hash in enumerate(commits):
                result = _run_git(
                    ["format-patch", "-1", commit_hash, "--stdout"],
                    repo_path,
                )
                if not result.get("success"):
                    return result
                patch_text = result["data"]["stdout"]
                if not patch_text.strip():
                    return {
                        "success": False,
                        "error": {
                            "code": "COMMIT_NOT_FOUND",
                            "message": f"Commit not found or has no patch: {commit_hash}",
                        },
                    }
                # 从 patch 的 From 行提取 subject 作为文件名（去掉 [PATCH] 前缀与编号）
                subject = ""
                for line in patch_text.splitlines():
                    if line.startswith("Subject:"):
                        subject = line[len("Subject:") :].strip()
                        break
                # 规范化文件名：去 [PATCH n/m] 前缀、非法字符，取前 60 字符
                clean = re.sub(r"^\[PATCH[^\]]*\]\s*", "", subject)
                clean = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", clean).strip("-")
                clean = clean[:60].strip("-") or "commit"
                filename = f"{index + 1:04d}-{clean}.patch"
                patches.append((filename, patch_text))

            if len(patches) == 1:
                filename, content = patches[0]
                return {
                    "success": True,
                    "data": {
                        "format": "patch",
                        "filename": filename,
                        "content": content,
                    },
                }

            # 多个提交：打包成 tar.gz（内存），以 base64 返回
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
                for filename, content in patches:
                    data = content.encode("utf-8")
                    info = tarfile.TarInfo(name=filename)
                    info.size = len(data)
                    info.mtime = 0
                    tar.addfile(info, io.BytesIO(data))
            encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            return {
                "success": True,
                "data": {
                    "format": "tar.gz",
                    "filename": "commits-patches.tar.gz",
                    "content_base64": encoded,
                },
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git patch failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_git_commit_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        """在指定 git 仓库目录执行 commit 工具（压缩 CheckPoint 临时提交并生成正式提交）。

        CommitTool 内部会：
        1. 找到最近的非 CheckPoint 提交作为压缩起点；
        2. 若起点之后存在 CheckPoint 临时提交，用 git reset --soft 压缩到暂存区；
        3. 复用 GitCommitTool 基于暂存区差异用 LLM 生成正式提交信息并提交。

        LLM 生成提交信息是阻塞式且可能耗时较长（并可能触发前端确认），
        故用 asyncio.to_thread 放入线程池执行，避免阻塞事件循环。
        """
        import asyncio

        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = str(resolved["data"]["path"])

            def _run_commit() -> Dict[str, Any]:
                try:
                    from jarvis.jarvis_tools.commit import CommitTool

                    tool = CommitTool()
                    result = tool.execute({"working_dir": repo_path})
                    return result or {}
                except Exception as e:  # noqa: BLE001
                    logger.exception("[GIT] commit failed: %r", e)
                    return {
                        "success": False,
                        "error": {"code": "INTERNAL_ERROR", "message": str(e)},
                    }

            result = await asyncio.to_thread(_run_commit)
            if not result.get("success"):
                return {
                    "success": False,
                    "error": {
                        "code": "COMMIT_FAILED",
                        "message": result.get("stderr") or "commit failed",
                    },
                }
            return {
                "success": True,
                "data": {
                    "path": repo_path,
                    "stdout": result.get("stdout", ""),
                    "stderr": result.get("stderr", ""),
                },
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git commit failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_git_file_content_request(
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """获取某文件在指定提交（或指定 revision）中的完整内容（只读）。
        用于前端展示「文件全文 + 绝对行号」的 diff：
        - ref 为提交号时，返回该提交版本的全文（新版本）
        - ref 为 "<hash>^" 等 revision 时，返回对应版本全文（旧版本）
        """
        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = resolved["data"]["path"]

            revision = str(payload.get("ref", "")).strip()
            if not revision:
                return {
                    "success": False,
                    "error": {"code": "INVALID_REF", "message": "Ref is required"},
                }
            file_path = str(payload.get("file", "")).strip()
            if not file_path:
                return {
                    "success": False,
                    "error": {"code": "INVALID_FILE", "message": "File is required"},
                }
            # `git show <rev>:<path>` 不支持 `--` 分隔，故对路径做基本防护，
            # 避免以 '-' 开头被当作选项解析。
            if file_path.startswith("-"):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_FILE",
                        "message": "File path must not start with '-'",
                    },
                }

            result = _run_git(["show", f"{revision}:{file_path}"], repo_path)
            if not result.get("success"):
                error = result.get("error") or {}
                # 该版本下文件不存在（如新增文件的父版本）属正常情况，
                # 归一化为 NOT_FOUND，便于前端按「空文件」处理。
                if error.get("code") == "GIT_COMMAND_FAILED":
                    return {
                        "success": False,
                        "error": {
                            "code": "NOT_FOUND",
                            "message": error.get("message")
                            or "File not found at given revision",
                        },
                    }
                return result

            # 不截断：完整返回文件内容（truncated 恒为 False，保留字段以兼容前端）
            return {
                "success": True,
                "data": {"content": result["data"]["stdout"], "truncated": False},
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git file-content failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_git_branches_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        """获取本地/远程分支与 tag 列表，以及当前分支。"""
        try:
            resolved = _resolve_git_repo_path(payload)
            if not resolved.get("success"):
                return resolved
            repo_path = resolved["data"]["path"]

            branch_result = _run_git(
                [
                    "for-each-ref",
                    "--format=%(refname:short)%00%(objectname:short)",
                    "refs/heads",
                    "refs/remotes",
                ],
                repo_path,
            )
            if not branch_result.get("success"):
                return branch_result

            branches = []
            for line in branch_result["data"]["stdout"].split("\n"):
                if not line.strip():
                    continue
                # git --format 仅支持 %00 等少数转义，故用 NUL 作为字段分隔符
                parts = line.split("\x00")
                name = parts[0].strip()
                short_hash = parts[1].strip() if len(parts) > 1 else ""
                if not name:
                    continue
                is_remote = name.startswith("remotes/") or name.startswith("origin/")
                branches.append({"name": name, "hash": short_hash, "remote": is_remote})

            tag_result = _run_git(["tag", "--format=%(refname:short)"], repo_path)
            tags = []
            if tag_result.get("success"):
                tags = [
                    {"name": t.strip()}
                    for t in tag_result["data"]["stdout"].split("\n")
                    if t.strip()
                ]

            current = ""
            head_result = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_path)
            if head_result.get("success"):
                current = head_result["data"]["stdout"].strip()

            return {
                "success": True,
                "data": {"current": current, "branches": branches, "tags": tags},
            }
        except Exception as e:  # noqa: BLE001
            logger.exception("[GIT] git branches failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    async def _handle_directories_request(payload: Dict[str, Any]) -> Dict[str, Any]:
        import pathlib

        try:
            path = str(payload.get("path", ""))
            if not path or path == "~":
                target_path = pathlib.Path.home()
            else:
                target_path = pathlib.Path(path).expanduser()

            target_path = target_path.resolve()

            if not target_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": f"Path does not exist: {path}",
                    },
                }

            if not target_path.is_dir():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_A_DIRECTORY",
                        "message": f"Path is not a directory: {path}",
                    },
                }

            parent_path = None
            if target_path.parent != target_path:
                parent_path = str(target_path.parent)

            items = []
            try:
                for entry in target_path.iterdir():
                    entry_type = "directory" if entry.is_dir() else "file"
                    items.append(
                        {
                            "name": entry.name,
                            "path": str(entry),
                            "type": entry_type,
                        }
                    )
                items.sort(key=lambda x: (x["type"] != "directory", x["name"]))
            except PermissionError:
                pass

            return {
                "success": True,
                "data": {
                    "current_path": str(target_path),
                    "parent_path": parent_path,
                    "items": items,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as e:
            logger.exception("[DIRECTORIES] list_directories failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    async def _handle_parse_orchestration_request(
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """读取并解析编排 YAML 文件，返回配置中的 agents 列表。

        供前端「编排」功能使用：用户选择编排文件后，读取其内容并解析出
        agents 列表，前端据此自动填充表单。仅做读取与解析，不创建 Agent。
        """
        import pathlib

        try:
            path = str(payload.get("path", "")).strip()
            if not path:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PATH", "message": "path is required"},
                }

            target_path = pathlib.Path(path).expanduser().resolve()
            if not target_path.exists():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_FOUND",
                        "message": f"File does not exist: {path}",
                    },
                }
            if not target_path.is_file():
                return {
                    "success": False,
                    "error": {
                        "code": "NOT_A_FILE",
                        "message": f"Path is not a file: {path}",
                    },
                }

            # 大小上限：编排文件应远小于此值，避免误读大文件
            max_size = 5 * 1024 * 1024
            if target_path.stat().st_size > max_size:
                return {
                    "success": False,
                    "error": {
                        "code": "FILE_TOO_LARGE",
                        "message": f"File exceeds {max_size} bytes",
                    },
                }

            try:
                from jarvis.jarvis_tools.orchestration_loader import load_orchestration

                config = load_orchestration(target_path)
            except ValueError as e:
                return {
                    "success": False,
                    "error": {
                        "code": "ORCHESTRATION_PARSE_ERROR",
                        "message": f"Invalid orchestration file: {e}",
                    },
                }
            except Exception as e:  # pylint: disable=broad-except
                return {
                    "success": False,
                    "error": {
                        "code": "ORCHESTRATION_PARSE_ERROR",
                        "message": f"Invalid orchestration file: {e}",
                    },
                }

            if not isinstance(config, dict):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ORCHESTRATION",
                        "message": "Orchestration file must be a mapping",
                    },
                }

            agents = config.get("agents")
            if agents is None:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ORCHESTRATION",
                        "message": "Missing 'agents' field in orchestration file",
                    },
                }
            if not isinstance(agents, list):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ORCHESTRATION",
                        "message": "'agents' field must be a list",
                    },
                }

            # has_flow：编排文件是否含非空 flow 字段（供前端决定「运行流水线」还是「创建 Agent」）
            flow = config.get("flow")
            has_flow = isinstance(flow, list) and len(flow) > 0

            # 预览用 DAG 节点：复用 pipeline_runner 的 DAG 构建逻辑，保证与实际执行一致。
            # 无 flow 或构建失败时返回空数组（前端据此提示，不阻塞解析 agents）。
            nodes: list = []
            if has_flow:
                try:
                    from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

                    agents_by_name = {a.get("name"): a for a in agents if a.get("name")}
                    default_on_error = str(
                        config.get("default_on_error") or "abort"
                    ).strip()
                    dag = PipelineRunnerTool()._build_dag(
                        flow, agents_by_name, default_on_error
                    )
                    if dag.get("success"):
                        nodes = dag.get("nodes", [])
                except Exception:  # pylint: disable=broad-except
                    logger.exception("[ORCHESTRATION] build dag for preview failed")
                    nodes = []

            return {
                "success": True,
                "data": {
                    "path": str(target_path),
                    "agents": agents,
                    "has_flow": has_flow,
                    "nodes": nodes,
                },
            }
        except PermissionError:
            return {
                "success": False,
                "error": {"code": "PERMISSION_DENIED", "message": "Permission denied"},
            }
        except Exception as e:
            logger.exception("[ORCHESTRATION] parse failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    def _start_pipeline_run(payload: Dict[str, Any]) -> Dict[str, Any]:
        """在后台线程调用 pipeline_runner 工具运行流水线（与 Agent 调用同一路径）。

        供前端「运行流水线」入口使用：直接复用内置工具 PipelineRunnerTool，
        因此与 Agent 手动调用 pipeline_runner 走完全相同的执行路径与事件总线，
        运行进度会经 _pipeline_event_pump 广播给前端驱动 DAG 可视化。

        PipelineRunnerTool.execute 是阻塞式（同步跑完整个 DAG），故放入后台
        线程执行，本函数立即返回。真正的 pipeline_id 由 execute 内部生成并随
        pipeline_start 事件广播，前端以事件中的 pipeline_id 为准。
        """
        import threading

        orchestration_file = str(payload.get("orchestration_file") or "").strip()
        orchestration_content = payload.get("orchestration_content")
        if isinstance(orchestration_content, str):
            orchestration_content = orchestration_content.strip()
        else:
            orchestration_content = ""
        orchestration_name = str(payload.get("orchestration_name") or "").strip()
        working_dir = str(payload.get("working_dir") or "").strip() or "."
        if not orchestration_file and not orchestration_content:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_ARGUMENT",
                    "message": (
                        "orchestration_file or orchestration_content is required"
                    ),
                },
            }
        try:
            from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

            tool = PipelineRunnerTool()
            args: Dict[str, Any] = {
                "working_dir": working_dir,
                "approve": bool(payload.get("approve", False)),
                "dry_run": bool(payload.get("dry_run", False)),
            }
            if orchestration_content:
                args["orchestration_content"] = orchestration_content
                if orchestration_name:
                    args["orchestration_name"] = orchestration_name
            else:
                args["orchestration_file"] = orchestration_file
            if payload.get("max_workers") is not None:
                args["max_workers"] = int(payload.get("max_workers"))
        except Exception as e:  # pylint: disable=broad-except
            logger.exception("[ORCHESTRATION] prepare pipeline run failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

        def _run() -> None:
            try:
                result = tool.execute(args)
                if isinstance(result, dict) and not result.get("success", True):
                    logger.warning(
                        "[ORCHESTRATION] pipeline run finished with error: %r",
                        result.get("error"),
                    )
            except Exception as e:  # pylint: disable=broad-except
                logger.exception("[ORCHESTRATION] pipeline run failed: %r", e)

        threading.Thread(
            target=_run,
            name="pipeline-run",
            daemon=True,
        ).start()
        return {"success": True, "data": {"started": True}}

    async def _handle_plugin_orchestrations_request() -> Dict[str, Any]:
        """列出当前节点上所有插件声明的编排流水线模板。

        供前端「编排」功能使用：用户无需手动输入编排文件路径，可直接从
        插件声明的编排模板中选择。读取本节点插件目录中的 config.yaml，
        渲染 {{plugin_dir}} 后提取 orchestration 声明。
        """
        try:
            from jarvis.jarvis_agent.utils import list_plugin_orchestrations

            orchestrations = list_plugin_orchestrations()
            local_node_id = _node_runtime.local_node_id if _node_runtime else "master"
            return {
                "success": True,
                "data": {
                    "node_id": local_node_id,
                    "orchestrations": orchestrations,
                },
            }
        except Exception as e:
            logger.exception("[PLUGIN] list orchestrations failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    async def _handle_plugin_manage_dispatch(
        method: str, path: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """节点级插件管理分发（list/install/uninstall/upgrade）。

        供节点 HTTP 代理（/api/node/{node_id}/plugins...）在目标节点本地执行，
        让子节点也能管理自己的插件。权限 admin:plugins 由 master 在转发前统一把关，
        子节点信任 master 判定，不重复校验。
        """
        from jarvis.jarvis_agent.utils import (
            check_all_plugins_update,
            disable_plugin,
            enable_plugin,
            install_plugin,
            list_plugins_info,
            uninstall_plugin,
            upgrade_plugin,
        )
        from jarvis.jarvis_utils.output import OutputSink, PrettyOutput

        captured: list[str] = []

        class _CaptureSink(OutputSink):
            def emit(self, event: Any) -> None:  # pragma: no cover - 简单收集
                if getattr(event, "text", None):
                    captured.append(event.text)

        sink = _CaptureSink()
        PrettyOutput.add_sink(sink)
        try:
            normalized_path = "/" + str(path or "").lstrip("/")
            local_node_id = _node_runtime.local_node_id if _node_runtime else "master"
            if method == "GET" and normalized_path == "/plugins":
                plugins = list_plugins_info()
                return {
                    "success": True,
                    "data": {
                        "node_id": local_node_id,
                        "plugins": plugins,
                        "output": captured,
                    },
                }
            if (
                method == "GET"
                and normalized_path.startswith("/plugins/")
                and normalized_path.endswith("/frontend")
            ):
                # 兜底：/plugins/{node_id}/{name}/frontend（无具体文件路径）
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "frontend file path is required",
                    },
                }
            if method == "GET" and "/frontend/" in normalized_path:
                # 插件前端资源：/plugins/{node_id}/{name}/frontend/{path}
                # 节点 HTTP 代理路径 /api/node/{node_id}/plugins/{node_id}/{name}/frontend/{path}
                # 经此分发读取（登录用户即可，权限已在 master 代理层放行）。
                _fe_rest = normalized_path[len("/plugins/") :]
                _fe_parts = _fe_rest.split("/frontend/", 1)
                _fe_name = _fe_parts[0].strip("/").split("/")[-1]
                _fe_path = _fe_parts[1] if len(_fe_parts) > 1 else ""
                try:
                    content, content_type = (
                        NodeConnectionManager._read_plugin_frontend_file(
                            _fe_name, _fe_path
                        )
                    )
                except (FileNotFoundError, ValueError) as exc:
                    return {
                        "success": False,
                        "error": {
                            "code": "FRONTEND_NOT_FOUND",
                            "message": str(exc),
                        },
                    }
                return {
                    "success": True,
                    "data": {
                        "node_id": local_node_id,
                        "name": _fe_name,
                        "content": content,
                        "content_type": content_type,
                    },
                }
            if method == "POST" and normalized_path == "/plugins/check-update":
                # 手动触发插件更新检测，刷新 plugin_updates.json 缓存，
                # 使前端 hasUpdate 状态立即更新（无需等定时任务每小时刷新）。
                updates = check_all_plugins_update()
                return {
                    "success": True,
                    "data": {
                        "node_id": local_node_id,
                        "updates": updates,
                        "output": captured,
                    },
                }

            def _manage_error(fallback_code: str, fallback_msg: str) -> Dict[str, Any]:
                """把插件管理函数内部捕获的详细输出（captured）作为错误信息返回，
                避免前端只看到笼统的「安装失败」而无法定位原因。"""
                detail = "\n".join(captured).strip()
                return {
                    "code": fallback_code,
                    "message": detail or fallback_msg,
                }

            if method == "POST" and normalized_path == "/plugins/install":
                source = str(payload.get("source") or "")
                force = bool(payload.get("force", False))
                ok = install_plugin(source, force=force)
                if ok:
                    return {
                        "success": True,
                        "data": {"node_id": local_node_id, "output": captured},
                    }
                return {
                    "success": False,
                    "data": {"node_id": local_node_id, "output": captured},
                    "error": _manage_error("INSTALL_PLUGIN_FAILED", "插件安装失败"),
                }
            if method == "POST" and normalized_path.startswith("/plugins/"):
                rest = normalized_path[len("/plugins/") :].strip("/")
                if rest.endswith("/uninstall"):
                    name = rest[: -len("/uninstall")].strip("/")
                    ok = uninstall_plugin(name)
                    if ok:
                        return {
                            "success": True,
                            "data": {"node_id": local_node_id, "output": captured},
                        }
                    return {
                        "success": False,
                        "data": {"node_id": local_node_id, "output": captured},
                        "error": _manage_error(
                            "UNINSTALL_PLUGIN_FAILED", "插件卸载失败"
                        ),
                    }
                if rest.endswith("/upgrade"):
                    name = rest[: -len("/upgrade")].strip("/")
                    ok = upgrade_plugin(name)
                    if ok:
                        return {
                            "success": True,
                            "data": {"node_id": local_node_id, "output": captured},
                        }
                    return {
                        "success": False,
                        "data": {"node_id": local_node_id, "output": captured},
                        "error": _manage_error("UPGRADE_PLUGIN_FAILED", "插件升级失败"),
                    }
                if rest.endswith("/disable"):
                    name = rest[: -len("/disable")].strip("/")
                    ok = disable_plugin(name)
                    if ok:
                        return {
                            "success": True,
                            "data": {"node_id": local_node_id, "output": captured},
                        }
                    return {
                        "success": False,
                        "data": {"node_id": local_node_id, "output": captured},
                        "error": _manage_error("DISABLE_PLUGIN_FAILED", "插件禁用失败"),
                    }
                if rest.endswith("/enable"):
                    name = rest[: -len("/enable")].strip("/")
                    ok = enable_plugin(name)
                    if ok:
                        return {
                            "success": True,
                            "data": {"node_id": local_node_id, "output": captured},
                        }
                    return {
                        "success": False,
                        "data": {"node_id": local_node_id, "output": captured},
                        "error": _manage_error("ENABLE_PLUGIN_FAILED", "插件启用失败"),
                    }
            return {
                "success": False,
                "error": {
                    "code": "INVALID_ACTION",
                    "message": f"unsupported plugin manage path: {method} {path}",
                },
            }
        except Exception as e:
            logger.exception("[PLUGIN] manage dispatch failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }
        finally:
            PrettyOutput.remove_sink(sink)

    def _is_plugin_read_path(method: str, path: str) -> bool:
        """判断插件管理路径是否为「登录用户即可读」的只读路径。

        - GET /plugins：插件清单（含前端扩展声明，活动栏图标需要）
        - GET /plugins/{node}/{name}/frontend/{path}：插件前端资源（JS/SVG）
        其余（install/uninstall/upgrade/disable/enable/check-update）仍需 admin:plugins。
        """
        normalized_method = str(method or "GET").upper()
        normalized_path = "/" + str(path or "").lstrip("/")
        if normalized_method != "GET":
            return False
        if normalized_path == "/plugins":
            return True
        if not normalized_path.startswith("/plugins/"):
            return False
        # 仅精确匹配 /plugins/{node}/{name}/frontend/{path}（4 段起），
        # 避免 /plugins/orchestrations 等其它插件子路径被误判为只读。
        parts = [p for p in normalized_path.split("/") if p]
        if len(parts) >= 5 and parts[0] == "plugins" and parts[3] == "frontend":
            return True
        return False

    def _check_permission(
        user_info: Optional[Dict[str, Any]], permission: str
    ) -> Optional[Dict[str, Any]]:
        """校验通用操作权限（参照 _check_file_permission 的校验模式）。

        返回 None 表示通过；否则返回 403 错误响应 dict。
        system 用户直接放行；admin 用户由 permission_manager.check_permission 内部处理。
        """
        user_id = user_info.get("user_id", "") if user_info else ""
        if user_id and user_id != "system":
            if not permission_manager.check_permission(user_id, permission):
                return {
                    "success": False,
                    "status_code": 403,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps({"error": f"Permission denied: {permission}"}),
                }
        return None

    def _check_file_permission(
        user_info: Optional[Dict[str, Any]], permission: str
    ) -> Optional[Dict[str, Any]]:
        """校验文件/数据操作权限（参照 /upload 的校验模式）。

        返回 None 表示通过；否则返回 403 错误响应 dict。
        system 用户直接放行；admin 用户由 permission_manager.check_permission 内部处理。
        """
        user_id = user_info.get("user_id", "") if user_info else ""
        if user_id and user_id != "system":
            if not permission_manager.check_permission(user_id, permission):
                return {
                    "success": False,
                    "status_code": 403,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps({"error": f"Permission denied: {permission}"}),
                }
        return None

    async def _dispatch_node_http_request(
        method: str,
        path: str,
        query: str,
        headers: Dict[str, Any],
        body: str,
        user_info: Optional[Dict[str, Any]] = None,
        trusted_proxy: bool = False,
    ) -> Dict[str, Any]:
        normalized_method = str(method or "GET").upper()
        normalized_path = "/" + str(path or "").lstrip("/")
        if normalized_path.startswith("/api/"):
            normalized_path = "/" + normalized_path[len("/api/") :].lstrip("/")

        # 构造模拟Request，传递user_info给需要request参数的API函数
        # 注意：Request.state 是只读 property（无 setter），不能直接赋值，
        # 需通过内部 _state 属性注入，否则会抛 AttributeError。
        from starlette.datastructures import State as _State

        class _MockRequest(Request):
            pass

        _mock_req = _MockRequest.__new__(_MockRequest)
        _mock_req.scope = {"type": "http", "state": {}}
        _mock_req._state = _State(
            {"user_info": user_info, "trusted_proxy": trusted_proxy}
        )
        # 若无user_info，尝试从headers解析JWT
        if user_info is None:
            auth_header = headers.get("authorization", headers.get("Authorization", ""))
            if auth_header and auth_header.startswith("Bearer "):
                try:
                    from jarvis.jarvis_web_gateway.jwt_utils import validate_jwt_token

                    token = auth_header[7:]
                    token_payload = validate_jwt_token(token)
                    if token_payload:
                        _mock_req._state.user_info = token_payload
                except Exception:
                    pass

        payload: Dict[str, Any] = {}
        if normalized_method == "GET":
            params = dict(parse_qsl(query, keep_blank_values=True))
            payload.update(params)
        elif body:
            try:
                parsed_body = json.loads(body)
                if isinstance(parsed_body, dict):
                    payload = parsed_body
                else:
                    return {
                        "success": False,
                        "status_code": 400,
                        "headers": {"content-type": "application/json"},
                        "body": json.dumps(
                            {"error": "request body must be a JSON object"}
                        ),
                    }
            except json.JSONDecodeError:
                return {
                    "success": False,
                    "status_code": 400,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps({"error": "invalid JSON body"}),
                }

        # --- 文件/数据操作权限校验（master 统一把关，参照 /upload 模式） ---
        # 子节点本地无 auth 数据，无法独立判定；跨节点请求的权限已由 master 在
        # 转发前统一把关，故子节点信任 master 的判定，不再重复校验。
        _file_perm_map = {
            "/file-content": "file:read",
            "/file-content-base64": "file:read",
            "/file-stat": "file:read",
            "/file-write": "file:write",
            "/file-upload": "file:upload",
            "/file-create": "file:write",
            "/file-delete": "file:write",
            "/file-rename": "file:write",
            "/directories": "file:read",
            "/file-tree/watch": "file:read",
            "/file-tree/unwatch": "file:read",
            "/parse-orchestration": "file:read",
            "/run-orchestration": "file:read",
            "/plugins/orchestrations": "file:read",
            "/git/log": "file:read",
            "/git/commit-detail": "file:read",
            "/git/diff": "file:read",
            "/git/branches": "file:read",
            "/git/file-content": "file:read",
            "/git/patch": "file:read",
            "/git/commit": "file:write",
        }
        _required_perm = _file_perm_map.get(normalized_path)
        if normalized_path.startswith("/data/"):
            _required_perm = (
                "file:write" if normalized_method in ("POST", "DELETE") else "file:read"
            )
        if node_config.is_master and _required_perm:
            _perm_resp = _check_file_permission(
                _mock_req.state.user_info, _required_perm
            )
            if _perm_resp:
                return _perm_resp

        if normalized_method == "GET" and normalized_path == "/directories":
            result = await _handle_directories_request(payload)
        elif normalized_method == "POST" and normalized_path in (
            "/file-tree/watch",
            "/file-tree/unwatch",
        ):
            result = await _handle_file_tree_watch_request(
                {
                    **payload,
                    "action": "watch"
                    if normalized_path.endswith("/watch")
                    else "unwatch",
                },
                node_runtime=node_runtime,
                node_connection_manager=node_connection_manager,
            )
        elif normalized_method == "POST" and normalized_path == "/parse-orchestration":
            result = await _handle_parse_orchestration_request(payload)
        elif normalized_method == "POST" and normalized_path == "/run-orchestration":
            result = _start_pipeline_run(payload)
        elif (
            normalized_method == "GET" and normalized_path == "/plugins/orchestrations"
        ):
            result = await _handle_plugin_orchestrations_request()
        elif (
            normalized_method == "POST"
            and normalized_path.startswith("/plugins/")
            and normalized_path.endswith("/function-call")
        ):
            # 插件私有功能调用：经节点 HTTP 代理（/api/node/{node_id}/plugins/{node_id}/function-call）
            # 到达时，复用与 /api/plugins/{node_id}/function-call 相同的白名单执行逻辑。
            # 注意必须在插件管理分支之前判断，否则会被 _handle_plugin_manage_dispatch
            # 当作未知管理动作返回 INVALID_ACTION（HTTP 400）。
            # 权限：登录用户即可调用，具体函数由插件 api.py 的 PUBLIC_FUNCTIONS 白名单约束。
            _fn_plugin = str(payload.get("plugin") or "").strip()
            _fn_name = str(payload.get("function") or "").strip()
            _fn_args = payload.get("arguments") or {}
            if not _fn_plugin or not _fn_name:
                result = {
                    "success": False,
                    "status_code": 400,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps(
                        {
                            "success": False,
                            "error": {
                                "code": "INVALID_REQUEST",
                                "message": "plugin and function are required",
                            },
                        }
                    ),
                }
            else:
                result = await _run_plugin_function(
                    _node_runtime.local_node_id if _node_runtime else "master",
                    _fn_plugin,
                    _fn_name,
                    _fn_args,
                    getattr(_mock_req.state, "user_info", None),
                )
            # 插件函数失败属于业务级失败（如路径校验未通过），仍以 HTTP 200 返回
            # {success:false, error}，与 /api/plugins/{node_id}/function-call 行为一致，
            # 避免前端把业务错误误判为网关 400。
            return {
                "success": bool(result.get("success")),
                "status_code": 200,
                "headers": {"content-type": "application/json"},
                "body": json.dumps(result),
            }
        elif (
            normalized_path == "/plugins"
            or normalized_path == "/plugins/install"
            or normalized_path.startswith("/plugins/")
        ):
            # 插件管理：读操作（GET /plugins 列表、GET /plugins/.../frontend/... 前端资源）
            # 登录用户即可（活动栏插件图标需要普通用户也能加载）；其余管理操作
            # （install/uninstall/upgrade/disable/enable/check-update）仍由 master
            # 统一把关 admin:plugins，子节点信任 master 判定。
            if node_config.is_master and not _is_plugin_read_path(
                normalized_method, normalized_path
            ):
                _plugin_perm_resp = _check_permission(
                    _mock_req.state.user_info, "admin:plugins"
                )
                if _plugin_perm_resp:
                    return _plugin_perm_resp
            result = await _handle_plugin_manage_dispatch(
                normalized_method, normalized_path, payload
            )
        elif normalized_method == "POST" and normalized_path == "/file-content":
            result = await _handle_file_content_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-content-base64":
            result = await _handle_file_content_base64_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-stat":
            result = await _handle_file_stat_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-write":
            result = await _handle_file_write_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-upload":
            result = await _handle_file_upload_raw_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-create":
            result = await _handle_file_create_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-delete":
            result = await _handle_file_delete_request(payload)
        elif normalized_method == "POST" and normalized_path == "/file-rename":
            result = await _handle_file_rename_request(payload)
        elif normalized_method == "POST" and normalized_path in (
            "/file-tree/watch",
            "/file-tree/unwatch",
        ):
            # 目录实时监听（前端展开/折叠目录时调用）。
            # 前端统一走 /api/node/{node_id}/file-tree/watch 节点代理路径，
            # 本分支负责本节点（master）处理；远端节点由 /api/node 代理层
            # 转发到对应子节点，子节点再用同一 dispatcher 处理。
            result = await _handle_file_tree_watch_request(
                {
                    **payload,
                    "action": "watch"
                    if normalized_path.endswith("/watch")
                    else "unwatch",
                },
                node_runtime=node_runtime,
                node_connection_manager=node_connection_manager,
            )
        elif normalized_method == "POST" and normalized_path == "/git/log":
            result = await _handle_git_log_request(payload)
        elif normalized_method == "POST" and normalized_path == "/git/commit-detail":
            result = await _handle_git_commit_detail_request(payload)
        elif normalized_method == "POST" and normalized_path == "/git/diff":
            result = await _handle_git_diff_request(payload)
        elif normalized_method == "POST" and normalized_path == "/git/branches":
            result = await _handle_git_branches_request(payload)
        elif normalized_method == "POST" and normalized_path == "/git/file-content":
            result = await _handle_git_file_content_request(payload)
        elif normalized_method == "POST" and normalized_path == "/git/patch":
            result = await _handle_git_patch_request(payload)
        elif normalized_method == "POST" and normalized_path == "/git/commit":
            result = await _handle_git_commit_request(payload)
        elif normalized_method == "POST" and normalized_path == "/upload":
            # 权限校验：file:upload
            # 节点访问校验：仅在 master 上执行。
            # 子节点本地没有 auth 数据（权限数据不同步），无法独立判定；
            # 跨节点请求的权限已由 master 在转发前统一把关，
            # 故子节点信任 master 的判定，不再重复校验。
            if node_config.is_master:
                _upload_user_info = getattr(_mock_req.state, "user_info", None)
                _upload_user_id = (
                    _upload_user_info.get("user_id", "") if _upload_user_info else ""
                )
                if _upload_user_id and _upload_user_id != "system":
                    if not permission_manager.check_permission(
                        _upload_user_id, "file:upload"
                    ):
                        return {
                            "success": False,
                            "status_code": 403,
                            "headers": {"content-type": "application/json"},
                            "body": json.dumps(
                                {"error": "Permission denied: file:upload"}
                            ),
                        }
            result = await _handle_file_upload(payload)
        elif normalized_method == "POST" and normalized_path == "/file-transfer/upload":
            # 文件直传（上传分块）：权限与 /upload 一致，由 master 统一把关
            if node_config.is_master:
                _xfer_user_info = getattr(_mock_req.state, "user_info", None)
                _xfer_user_id = (
                    _xfer_user_info.get("user_id", "") if _xfer_user_info else ""
                )
                if _xfer_user_id and _xfer_user_id != "system":
                    if not permission_manager.check_permission(
                        _xfer_user_id, "file:upload"
                    ):
                        return {
                            "success": False,
                            "status_code": 403,
                            "headers": {"content-type": "application/json"},
                            "body": json.dumps(
                                {"error": "Permission denied: file:upload"}
                            ),
                        }
            result = await _handle_file_transfer_upload(payload)
        elif (
            normalized_method == "POST" and normalized_path == "/file-transfer/download"
        ):
            # 文件直传（下载分块）：读取权限与 file-content 一致，master 统一把关
            if node_config.is_master:
                _xfer_dl_user_info = getattr(_mock_req.state, "user_info", None)
                _xfer_dl_user_id = (
                    _xfer_dl_user_info.get("user_id", "") if _xfer_dl_user_info else ""
                )
                if _xfer_dl_user_id and _xfer_dl_user_id != "system":
                    if not permission_manager.check_permission(
                        _xfer_dl_user_id, "file:upload"
                    ):
                        return {
                            "success": False,
                            "status_code": 403,
                            "headers": {"content-type": "application/json"},
                            "body": json.dumps(
                                {"error": "Permission denied: file:upload"}
                            ),
                        }
            result = await _handle_file_transfer_download(payload)
        elif normalized_path.startswith("/data/"):
            from jarvis.jarvis_web_gateway.data_storage import (
                save_data,
                load_data,
                delete_data,
            )

            key = normalized_path[len("/data/") :]
            if normalized_method == "POST":
                # 如果 payload 包含 data 字段，则提取 data 字段的值进行存储
                data_to_save = payload.get("data", payload)
                success, error = save_data(key, data_to_save)
                if success:
                    result = {"success": True, "message": "Data saved successfully"}
                else:
                    result = {"success": False, "error": error}
            elif normalized_method == "GET":
                success, data, error = load_data(key)
                if success:
                    result = {"success": True, "data": data}
                else:
                    result = {"success": False, "error": error}
            elif normalized_method == "DELETE":
                success, error = delete_data(key)
                if success:
                    result = {"success": True, "message": "Data deleted successfully"}
                else:
                    result = {"success": False, "error": error}
            else:
                result = {"success": False, "error": "Method not allowed"}
        elif normalized_method == "GET" and normalized_path == "/node/status":
            result = await get_node_status()
        elif normalized_method == "POST" and normalized_path == "/service/restart":
            result = await restart_service(payload, _mock_req)
        elif normalized_method == "GET" and normalized_path == "/agents":
            result = await get_agents(_mock_req)
        elif normalized_method == "GET" and normalized_path == "/agent-options":
            result = await get_agent_options()
        elif normalized_method == "POST" and normalized_path == "/agents":
            result = await create_agent(payload, _mock_req)
        elif normalized_path.startswith("/agents/") and normalized_path.endswith(
            "/sessions"
        ):
            agent_id = normalized_path[len("/agents/") : -len("/sessions")].strip("/")
            if normalized_method == "GET":
                result = await list_agent_sessions(
                    agent_id, _mock_req, str(payload.get("node_id") or "")
                )
            elif normalized_method == "POST":
                result = await restore_agent_session(agent_id, payload, _mock_req)
            else:
                result = {
                    "success": False,
                    "error": {
                        "code": "METHOD_NOT_ALLOWED",
                        "message": "Unsupported method",
                    },
                }
        elif (
            normalized_path.startswith("/agents/")
            and normalized_path.endswith("/access")
            and normalized_method == "PUT"
        ):
            agent_id = normalized_path[len("/agents/") : -len("/access")].strip("/")
            result = await update_agent_access(agent_id, payload, _mock_req)
        elif (
            normalized_path.startswith("/agents/")
            and normalized_path.endswith("/stop")
            and normalized_method == "DELETE"
        ):
            agent_id = normalized_path[len("/agents/") : -len("/stop")].strip("/")
            result = await stop_agent(agent_id, _mock_req)
        elif normalized_path.startswith("/completions/") and normalized_path.endswith(
            "/search"
        ):
            agent_id = normalized_path[len("/completions/") : -len("/search")].strip(
                "/"
            )
            result = await search_completions(
                agent_id,
                query=str(payload.get("query") or ""),
                node_id=str(payload.get("node_id") or ""),
            )
        elif normalized_path.startswith("/completions/"):
            agent_id = normalized_path[len("/completions/") :].strip("/")
            result = await get_completions(agent_id, str(payload.get("node_id") or ""))
        elif (
            normalized_path.startswith("/global-search/")
            and normalized_method == "POST"
        ):
            agent_id = normalized_path[len("/global-search/") :].strip("/")
            result = await global_search(agent_id, payload)
        elif (
            normalized_path.startswith("/file-search/") and normalized_method == "POST"
        ):
            agent_id = normalized_path[len("/file-search/") :].strip("/")
            result = await file_search(agent_id, payload)
        elif normalized_method == "GET" and normalized_path == "/model-groups":
            result = await get_model_groups()
        elif normalized_path.startswith("/agents/") and "/" not in normalized_path[
            len("/agents/") :
        ].strip("/"):
            agent_id = normalized_path[len("/agents/") :].strip("/")
            if normalized_method == "DELETE":
                result = await delete_agent(
                    agent_id, _mock_req, str(payload.get("node_id") or "")
                )
            elif normalized_method == "PATCH":
                result = await patch_agent(agent_id, payload, _mock_req)
            else:
                result = {
                    "success": False,
                    "error": {
                        "code": "METHOD_NOT_ALLOWED",
                        "message": "Unsupported method",
                    },
                }
        elif (
            normalized_path.startswith("/agents/")
            and normalized_path.endswith("/regenerate")
            and normalized_method == "POST"
        ):
            agent_id = normalized_path[len("/agents/") : -len("/regenerate")].strip("/")
            result = await regenerate_agent(
                agent_id, _mock_req, str(payload.get("node_id") or "")
            )
        elif (
            normalized_path.startswith("/agents/")
            and normalized_path.endswith("/fork")
            and normalized_method == "POST"
        ):
            agent_id = normalized_path[len("/agents/") : -len("/fork")].strip("/")
            result = await fork_agent(
                agent_id,
                _mock_req,
                str(payload.get("node_id") or ""),
                str(payload.get("name") or ""),
            )
        elif normalized_path == "/timers" or normalized_path.startswith("/timers/"):
            # 定时任务：支持跨节点 list/create/get/delete（子节点复用本节点接口）
            if normalized_method == "GET" and normalized_path == "/timers":
                result = await list_timers(_mock_req)
            elif normalized_method == "POST" and normalized_path == "/timers":
                result = await create_timer(payload, _mock_req)
            elif normalized_method == "GET" and normalized_path.startswith("/timers/"):
                timer_id = normalized_path[len("/timers/") :].strip("/")
                result = await get_timer(timer_id, _mock_req)
            elif normalized_method == "DELETE" and normalized_path.startswith(
                "/timers/"
            ):
                timer_id = normalized_path[len("/timers/") :].strip("/")
                result = await delete_timer(timer_id, _mock_req)
            else:
                result = {
                    "success": False,
                    "error": {
                        "code": "METHOD_NOT_ALLOWED",
                        "message": "Unsupported method",
                    },
                }
        elif normalized_path.startswith("/http_proxy/"):
            # 远程节点 HTTP 代理：转发请求到外部 API
            # 路径格式：/http_proxy/{target_url}
            target_url = normalized_path[len("/http_proxy/") :]
            logger.info(
                f"[REMOTE HTTP PROXY] 收到代理请求：target_url={target_url}, method={normalized_method}, query={query}"
            )
            if not target_url.startswith(("http://", "https://")):
                logger.error(f"[REMOTE HTTP PROXY] URL 格式错误：{target_url}")
                return {
                    "success": False,
                    "status_code": 400,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps(
                        {"error": "URL must start with http:// or https://"}
                    ),
                }
            safe, safe_msg = _is_safe_proxy_url(target_url)
            if not safe:
                logger.error(
                    f"[REMOTE HTTP PROXY] 目标 URL 不安全：{target_url} ({safe_msg})"
                )
                return {
                    "success": False,
                    "status_code": 400,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps(
                        {"error": f"Proxying to this URL is not allowed: {safe_msg}"}
                    ),
                }
            if query:
                target_url = f"{target_url}?{query}"
            logger.info(f"[REMOTE HTTP PROXY] 发起请求：{target_url}")
            try:
                proxy_headers = {
                    k: str(v) for k, v in headers.items() if k.lower() != "host"
                }
                async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
                    response = await client.request(
                        method=normalized_method,
                        url=target_url,
                        headers=proxy_headers,
                        content=body,
                    )
                logger.info(f"[REMOTE HTTP PROXY] 响应状态码：{response.status_code}")
                logger.info(f"[REMOTE HTTP PROXY] 响应头：{dict(response.headers)}")
                # 记录响应体前 500 字符用于调试
                response_text = response.text
                logger.info(
                    f"[REMOTE HTTP PROXY] 响应体 (前 500 字符): {response_text[:500] if response_text else '空'}"
                )
                excluded_headers = {
                    "content-encoding",
                    "content-length",
                    "transfer-encoding",
                    "connection",
                }
                response_headers = {
                    k: v
                    for k, v in response.headers.items()
                    if k.lower() not in excluded_headers
                }
                result = {
                    "success": True,
                    "status_code": response.status_code,
                    "headers": response_headers,
                    "body": response.text,
                }
            except httpx.TimeoutException:
                result = {
                    "success": False,
                    "status_code": 504,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps({"error": "Request timeout"}),
                }
            except httpx.RequestError as e:
                logger.error(f"[REMOTE HTTP PROXY] Request error: {e}")
                result = {
                    "success": False,
                    "status_code": 502,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps({"error": f"Request failed: {str(e)}"}),
                }
        else:
            return {
                "success": False,
                "status_code": 404,
                "headers": {"content-type": "application/json"},
                "body": json.dumps(
                    {"error": f"unsupported node api path: {normalized_path}"}
                ),
            }

        return {
            "success": result.get("success", False),
            "status_code": 200 if result.get("success") else 400,
            "headers": {"content-type": "application/json"},
            "body": json.dumps(result),
        }

    @app.post("/api/file-content", dependencies=[Depends(verify_token)])
    async def get_file_content(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """读取指定绝对路径文件的内容。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        return await _handle_file_content_request(body)

    @app.post("/api/file-stat", dependencies=[Depends(verify_token)])
    async def get_file_stat(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """读取指定绝对路径文件的元信息。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        return await _handle_file_stat_request(body)

    @app.post("/api/file-write", dependencies=[Depends(verify_token)])
    async def write_file_content(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """写入指定绝对路径文本文件的内容。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        return await _handle_file_write_request(body)

    @app.post("/api/file-upload", dependencies=[Depends(verify_token)])
    async def upload_file_raw(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """把 base64 编码的文件内容按原文件名写入指定绝对路径。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:upload"):
            raise HTTPException(
                status_code=403, detail="Permission denied: file:upload"
            )
        return await _handle_file_upload_raw_request(body)

    # --- 工作区壁纸：上传/查询/删除 ---
    # 壁纸库：统一存放在 {data_dir}/uploads/wallpaper/ 下，文件名 wallpaper_<时间戳>_<随机串>.<ext>，
    # 借助已挂载的 /uploads 静态服务直接以 URL 方式访问，前端只需记住 URL。
    # 支持多张共存（壁纸库），按文件名时间戳倒序即「最近上传优先」。
    _WALLPAPER_MAX_BYTES = 8 * 1024 * 1024
    # 壁纸库最多保存张数（前端 SettingsModal 的 WALLPAPER_MAX_COUNT 需保持一致）
    _WALLPAPER_MAX_COUNT = 20
    # 允许的图片类型：扩展名 -> 文件头魔数前缀
    _WALLPAPER_MAGIC_PREFIXES = (
        ("png", (b"\x89PNG\r\n\x1a\n",)),
        ("jpg", (b"\xff\xd8\xff",)),
        ("gif", (b"GIF87a", b"GIF89a")),
        ("webp", (b"RIFF",)),
    )

    def _wallpaper_dir() -> str:
        """壁纸目录：{data_dir}/uploads/wallpaper（不存在则创建）。"""
        from jarvis.jarvis_utils.config import get_data_dir as _get_data_dir

        directory = os.path.join(_get_data_dir(), "uploads", "wallpaper")
        os.makedirs(directory, exist_ok=True)
        return directory

    def _detect_wallpaper_ext(file_bytes: bytes) -> Optional[str]:
        """按文件头魔数识别图片真实类型，返回扩展名；无法识别返回 None。"""
        for ext, prefixes in _WALLPAPER_MAGIC_PREFIXES:
            for prefix in prefixes:
                if not file_bytes.startswith(prefix):
                    continue
                # webp 需要额外校验 RIFF 容器内的 WEBP 标识
                if ext == "webp" and file_bytes[8:12] != b"WEBP":
                    continue
                return ext
        return None

    # 壁纸库文件名格式：wallpaper_<时间戳毫秒>_<随机串>.<ext>，按文件名倒序即「最近上传优先」。
    # 兼容历史单张壁纸 wallpaper.<ext>（视为最早的一张）。
    _WALLPAPER_NAME_RE = re.compile(
        r"^wallpaper(?:_(\d{10,})_([0-9a-f]{4,32}))?\.(png|jpg|gif|webp)$"
    )

    def _list_wallpaper_files() -> List[str]:
        """列出壁纸库中所有壁纸文件路径，按最近上传优先排序。"""
        directory = _wallpaper_dir()
        entries: List[Tuple[int, str]] = []
        try:
            names = os.listdir(directory)
        except OSError as exc:
            logger.warning(f"[WALLPAPER] Failed to list {directory}: {exc}")
            return []
        for name in names:
            match = _WALLPAPER_NAME_RE.match(name)
            if not match:
                continue
            path = os.path.join(directory, name)
            if not os.path.isfile(path):
                continue
            # 旧版单张壁纸没有时间戳，排到最后
            ts = int(match.group(1)) if match.group(1) else 0
            entries.append((ts, path))
        entries.sort(
            key=lambda item: (item[0], os.path.basename(item[1])), reverse=True
        )
        return [path for _, path in entries]

    def _find_wallpaper_file() -> Optional[str]:
        """查找当前壁纸文件路径（最近上传的一张），不存在返回 None。"""
        files = _list_wallpaper_files()
        return files[0] if files else None

    def _wallpaper_url(file_path: Optional[str]) -> Optional[str]:
        """把壁纸文件路径转换为 /uploads 静态 URL。"""
        if not file_path:
            return None
        return f"/uploads/wallpaper/{os.path.basename(file_path)}"

    def _wallpaper_items() -> List[Dict[str, str]]:
        """壁纸库列表：[{url, name}]，最近上传优先。"""
        return [
            {"url": _wallpaper_url(path) or "", "name": os.path.basename(path)}
            for path in _list_wallpaper_files()
        ]

    def _resolve_wallpaper_path(url: str) -> Optional[str]:
        """把 /uploads/wallpaper/xxx 或文件名解析为壁纸库内的真实文件路径。

        只接受壁纸库目录下的合法文件名，防止路径穿越。
        """
        raw = str(url or "").strip()
        if not raw:
            return None
        name = raw.rsplit("/", 1)[-1]
        if not name or name != os.path.basename(name):
            return None
        if not _WALLPAPER_NAME_RE.match(name):
            return None
        path = os.path.join(_wallpaper_dir(), name)
        return path if os.path.isfile(path) else None

    @app.post("/api/wallpaper/upload", dependencies=[Depends(verify_token)])
    async def upload_wallpaper(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """上传工作区壁纸（base64 图片），覆盖旧壁纸并返回可访问 URL。"""
        import base64

        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:upload"):
            raise HTTPException(
                status_code=403, detail="Permission denied: file:upload"
            )
        raw_data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(raw_data, str) or not raw_data:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_DATA",
                    "message": "Data must be a non-empty base64 string",
                },
            }
        # 兼容 dataURL 前缀（data:image/png;base64,xxxx）
        if raw_data.strip().lower().startswith("data:") and "," in raw_data:
            raw_data = raw_data.split(",", 1)[1]
        try:
            file_bytes = base64.b64decode(raw_data, validate=True)
        except Exception:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_DATA",
                    "message": "Data is not valid base64",
                },
            }
        if not file_bytes:
            return {
                "success": False,
                "error": {"code": "INVALID_DATA", "message": "Image is empty"},
            }
        if len(file_bytes) > _WALLPAPER_MAX_BYTES:
            return {
                "success": False,
                "error": {
                    "code": "FILE_TOO_LARGE",
                    "message": (
                        f"Wallpaper size exceeds {_WALLPAPER_MAX_BYTES} bytes limit"
                    ),
                },
            }
        ext = _detect_wallpaper_ext(file_bytes)
        if ext is None:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_IMAGE",
                    "message": "Only png/jpeg/webp/gif images are supported",
                },
            }
        # 壁纸库容量上限：超出时拒绝，避免磁盘被无限占用
        existing = _list_wallpaper_files()
        if len(existing) >= _WALLPAPER_MAX_COUNT:
            return {
                "success": False,
                "error": {
                    "code": "TOO_MANY_WALLPAPERS",
                    "message": (
                        f"Wallpaper count exceeds {_WALLPAPER_MAX_COUNT} limit, "
                        "please delete some first"
                    ),
                },
            }
        directory = _wallpaper_dir()
        # 文件名带时间戳 + 随机串：天然「最近上传优先」排序，且避免并发覆盖
        stamp = int(time.time() * 1000)
        suffix = uuid.uuid4().hex[:8]
        target_path = os.path.join(directory, f"wallpaper_{stamp}_{suffix}.{ext}")
        with open(target_path, "wb") as wallpaper_file:
            wallpaper_file.write(file_bytes)
        url = _wallpaper_url(target_path)
        logger.info(f"[WALLPAPER] Saved wallpaper ({len(file_bytes)} bytes) -> {url}")
        return {"success": True, "url": url, "wallpapers": _wallpaper_items()}

    @app.get("/api/wallpaper", dependencies=[Depends(verify_token)])
    async def get_wallpaper(request: Request) -> Dict[str, Any]:
        """查询工作区壁纸库。

        返回：
        - url: 当前（最近上传）壁纸 URL，未设置时为 None（兼容旧前端）
        - wallpapers: 壁纸库列表 [{url, name}]，最近上传优先
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        items = _wallpaper_items()
        return {
            "success": True,
            "url": items[0]["url"] if items else None,
            "wallpapers": items,
        }

    @app.delete("/api/wallpaper", dependencies=[Depends(verify_token)])
    async def delete_wallpaper(request: Request) -> Dict[str, Any]:
        """删除壁纸。

        - 带 ?url=/uploads/wallpaper/xxx：只删除该张壁纸
        - 不带 url：清空整个壁纸库（兼容旧前端）
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:upload"):
            raise HTTPException(
                status_code=403, detail="Permission denied: file:upload"
            )
        target_url = str(request.query_params.get("url") or "").strip()
        if target_url:
            target_path = _resolve_wallpaper_path(target_url)
            if not target_path:
                return {
                    "success": False,
                    "error": {
                        "code": "WALLPAPER_NOT_FOUND",
                        "message": "Wallpaper not found",
                    },
                }
            try:
                os.remove(target_path)
                removed = True
            except OSError as exc:
                logger.warning(f"[WALLPAPER] Failed to remove {target_path}: {exc}")
                removed = False
            items = _wallpaper_items()
            return {
                "success": True,
                "removed": removed,
                "url": items[0]["url"] if items else None,
                "wallpapers": items,
            }
        removed = False
        for candidate in _list_wallpaper_files():
            try:
                os.remove(candidate)
                removed = True
            except OSError as exc:
                logger.warning(f"[WALLPAPER] Failed to remove {candidate}: {exc}")
        return {"success": True, "removed": removed, "url": None, "wallpapers": []}

    @app.post("/api/file-create", dependencies=[Depends(verify_token)])
    async def create_file_or_directory(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """创建指定绝对路径的文件或目录（不覆盖已存在路径）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        return await _handle_file_create_request(body)

    @app.post("/api/file-delete", dependencies=[Depends(verify_token)])
    async def delete_file_or_directory(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """删除指定绝对路径的文件或目录（目录需 recursive 才可递归删除）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        return await _handle_file_delete_request(body)

    @app.post("/api/file-rename", dependencies=[Depends(verify_token)])
    async def rename_file_or_directory(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """重命名/移动指定绝对路径的文件或目录（不覆盖已存在路径）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        return await _handle_file_rename_request(body)

    @app.post("/api/data/{key}", dependencies=[Depends(verify_token)])
    async def save_data_api(
        key: str, request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """保存数据到存储。"""
        from fastapi import HTTPException
        from jarvis.jarvis_web_gateway.data_storage import save_data

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        success, error = save_data(key, body)
        if success:
            return {"success": True, "message": "Data saved successfully"}
        else:
            return {"success": False, "error": error}

    @app.get("/api/data/{key}", dependencies=[Depends(verify_token)])
    async def load_data_api(key: str, request: Request) -> Dict[str, Any]:
        """从存储中读取数据。"""
        from fastapi import HTTPException
        from jarvis.jarvis_web_gateway.data_storage import load_data

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        success, data, error = load_data(key)
        if success:
            return {"success": True, "data": data}
        else:
            return {"success": False, "error": error}

    @app.delete("/api/data/{key}", dependencies=[Depends(verify_token)])
    async def delete_data_api(key: str, request: Request) -> Dict[str, Any]:
        """从存储中删除数据。"""
        from fastapi import HTTPException
        from jarvis.jarvis_web_gateway.data_storage import delete_data

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        success, error = delete_data(key)
        if success:
            return {"success": True, "message": "Data deleted successfully"}
        else:
            return {"success": False, "error": error}

    @app.get("/api/directories", dependencies=[Depends(verify_token)])
    async def list_directories(
        request: Request, path: str = "", node_id: str = ""
    ) -> Dict[str, Any]:
        """获取指定路径下的目录列表。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        try:
            resolved_node_id = str(node_id or "").strip()
            target_node_id = resolved_node_id or node_runtime.local_node_id

            if target_node_id not in (node_runtime.local_node_id, "master"):
                logger.info(
                    "[DIRECTORIES] remote list request path=%s target_node_id=%s local_node_id=%s",
                    path,
                    target_node_id,
                    node_runtime.local_node_id,
                )
                node_info = node_runtime.node_registry.get(target_node_id)
                if node_info is None:
                    logger.warning(
                        "[DIRECTORIES] target node not found: %s", target_node_id
                    )
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_NOT_FOUND",
                            "message": f"Node not found: {target_node_id}",
                        },
                    }
                logger.info(
                    "[DIRECTORIES] target node status=%s connection_id=%s",
                    node_info.status,
                    node_info.connection_id,
                )
                if node_info.status != "online":
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_OFFLINE",
                            "message": f"Node is offline: {target_node_id}",
                        },
                    }
                response = await node_connection_manager.send_request_to_node(
                    target_node_id,
                    DIRECTORY_LIST_REQUEST,
                    {
                        "path": path,
                    },
                )
                logger.info(
                    "[DIRECTORIES] remote node response type=%s", response.get("type")
                )
                payload = response.get("payload") or {}
                if payload.get("success"):
                    logger.info(
                        "[DIRECTORIES] remote list success current_path=%s item_count=%s",
                        (payload.get("data") or {}).get("current_path"),
                        len((payload.get("data") or {}).get("items") or []),
                    )
                    return {"success": True, "data": payload.get("data") or {}}
                error = payload.get("error") or {}
                logger.warning(
                    "[DIRECTORIES] remote list failed code=%s message=%s",
                    error.get("code"),
                    error.get("message"),
                )
                return {
                    "success": False,
                    "error": {
                        "code": error.get("code", "DIRECTORY_LIST_FAILED"),
                        "message": error.get(
                            "message", "Remote directory listing failed"
                        ),
                    },
                }

            return await _handle_directories_request({"path": path})
        except Exception as e:
            logger.exception("[DIRECTORIES] list_directories failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    @app.post("/api/file-tree/watch", dependencies=[Depends(verify_token)])
    async def file_tree_watch(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """注册目录监听（前端展开目录时调用）。

        请求体：{"agent_id": str, "dir_path": str, "node_id": str(可选)}
        监听成功返回 data.watching=True；降级（如 inotify 句柄耗尽）时
        返回 success=True 且 watching=False，前端退化为手动刷新。
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        payload["action"] = "watch"
        return await _handle_file_tree_watch_request(
            payload,
            node_runtime=node_runtime,
            node_connection_manager=node_connection_manager,
        )

    @app.post("/api/file-tree/unwatch", dependencies=[Depends(verify_token)])
    async def file_tree_unwatch(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """注销目录监听（前端折叠目录或卸载时调用）。

        请求体：{"agent_id": str, "dir_path": str, "node_id": str(可选)}
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        payload["action"] = "unwatch"
        return await _handle_file_tree_watch_request(
            payload,
            node_runtime=node_runtime,
            node_connection_manager=node_connection_manager,
        )

    @app.post("/api/parse-orchestration", dependencies=[Depends(verify_token)])
    async def parse_orchestration(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """读取并解析指定路径的编排 YAML 文件，返回其中的 agents 列表。

        支持跨节点：node_id 非本地时转发到目标节点执行。
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        try:
            path = str(body.get("path") or "").strip()
            resolved_node_id = str(body.get("node_id") or "").strip()
            target_node_id = resolved_node_id or node_runtime.local_node_id

            if target_node_id not in (node_runtime.local_node_id, "master"):
                logger.info(
                    "[ORCHESTRATION] remote parse request path=%s target_node_id=%s",
                    path,
                    target_node_id,
                )
                node_info = node_runtime.node_registry.get(target_node_id)
                if node_info is None:
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_NOT_FOUND",
                            "message": f"Node not found: {target_node_id}",
                        },
                    }
                if node_info.status != "online":
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_OFFLINE",
                            "message": f"Node is offline: {target_node_id}",
                        },
                    }
                response = await node_connection_manager.send_request_to_node(
                    target_node_id,
                    DIRECTORY_LIST_REQUEST,
                    {
                        "path": path,
                        "parse_orchestration": True,
                    },
                )
                payload = response.get("payload") or {}
                if payload.get("success"):
                    return {"success": True, "data": payload.get("data") or {}}
                error = payload.get("error") or {}
                return {
                    "success": False,
                    "error": {
                        "code": error.get("code", "PARSE_ORCHESTRATION_FAILED"),
                        "message": error.get(
                            "message", "Remote orchestration parse failed"
                        ),
                    },
                }

            return await _handle_parse_orchestration_request({"path": path})
        except Exception as e:
            logger.exception("[ORCHESTRATION] parse_orchestration failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    @app.post("/api/run-orchestration", dependencies=[Depends(verify_token)])
    async def run_orchestration(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """运行指定编排文件的多 Agent 流水线（与 Agent 调用 pipeline_runner 同一路径）。

        供前端「运行流水线」入口使用：直接调用内置工具 PipelineRunnerTool，
        运行进度经事件总线广播给前端驱动 DAG 可视化。支持跨节点：node_id 非
        本地时转发到目标节点执行。
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        try:
            orchestration_file = str(body.get("orchestration_file") or "").strip()
            orchestration_content = body.get("orchestration_content")
            if isinstance(orchestration_content, str):
                orchestration_content = orchestration_content.strip()
            else:
                orchestration_content = ""
            orchestration_name = str(body.get("orchestration_name") or "").strip()
            working_dir = str(body.get("working_dir") or "").strip()
            resolved_node_id = str(body.get("node_id") or "").strip()
            target_node_id = resolved_node_id or node_runtime.local_node_id

            if not orchestration_file and not orchestration_content:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": (
                            "orchestration_file or orchestration_content is required"
                        ),
                    },
                }

            if target_node_id not in (node_runtime.local_node_id, "master"):
                logger.info(
                    "[ORCHESTRATION] remote run request orchestration_file=%s "
                    "inline=%s target_node_id=%s",
                    orchestration_file,
                    bool(orchestration_content),
                    target_node_id,
                )
                node_info = node_runtime.node_registry.get(target_node_id)
                if node_info is None:
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_NOT_FOUND",
                            "message": f"Node not found: {target_node_id}",
                        },
                    }
                if node_info.status != "online":
                    return {
                        "success": False,
                        "error": {
                            "code": "NODE_OFFLINE",
                            "message": f"Node is offline: {target_node_id}",
                        },
                    }
                remote_payload: Dict[str, Any] = {
                    "run_orchestration": True,
                    "orchestration_file": orchestration_file,
                    "working_dir": working_dir,
                    "approve": bool(body.get("approve", False)),
                    "dry_run": bool(body.get("dry_run", False)),
                    "max_workers": body.get("max_workers"),
                }
                if orchestration_content:
                    remote_payload["orchestration_content"] = orchestration_content
                    if orchestration_name:
                        remote_payload["orchestration_name"] = orchestration_name
                response = await node_connection_manager.send_request_to_node(
                    target_node_id,
                    DIRECTORY_LIST_REQUEST,
                    remote_payload,
                )
                payload = response.get("payload") or {}
                if payload.get("success"):
                    return {"success": True, "data": payload.get("data") or {}}
                error = payload.get("error") or {}
                return {
                    "success": False,
                    "error": {
                        "code": error.get("code", "RUN_ORCHESTRATION_FAILED"),
                        "message": error.get(
                            "message", "Remote orchestration run failed"
                        ),
                    },
                }

            local_payload: Dict[str, Any] = {
                "orchestration_file": orchestration_file,
                "working_dir": working_dir,
                "approve": bool(body.get("approve", False)),
                "dry_run": bool(body.get("dry_run", False)),
                "max_workers": body.get("max_workers"),
            }
            if orchestration_content:
                local_payload["orchestration_content"] = orchestration_content
                if orchestration_name:
                    local_payload["orchestration_name"] = orchestration_name
            return _start_pipeline_run(local_payload)
        except Exception as e:
            logger.exception("[ORCHESTRATION] run_orchestration failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    @app.post("/api/pipeline-events", dependencies=[Depends(verify_token)])
    async def pipeline_events_ingest(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """接收跨进程上报的流水线进度事件，写入本进程事件总线。

        pipeline_runner 运行在 Agent 进程（如用户对话 Agent 调用该工具）时，
        事件写入的是 Agent 进程内存总线，事件泵（在 web_gateway 进程）读不到。
        pipeline_runner 会通过 HTTP 把事件上报到本接口，本接口把事件写入
        web_gateway 进程的事件总线，从而被事件泵广播给前端。

        仅内部桥接用途：事件源（pipeline_runner）与事件泵（web_gateway）同属
        可信进程，均持有网关 token。权限按 file:read 把关（与 run-orchestration
        一致，编排运行需要文件读取权限）。
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        try:
            from jarvis.jarvis_tools.pipeline_events import get_event_bus

            bus = get_event_bus()
            events = body.get("events") or []
            if not isinstance(events, list):
                return {"success": False, "error": "events must be a list"}
            for event in events:
                if isinstance(event, dict):
                    bus.emit(event)
            return {"success": True, "data": {"ingested": len(events)}}
        except Exception as e:
            logger.exception("[ORCHESTRATION] pipeline_events_ingest failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    @app.post("/api/pipeline-approval", dependencies=[Depends(verify_token)])
    async def pipeline_approval(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """记录一条门禁人工审批决定并广播审批事件（放行/拒绝/重试）。

        门禁阶段停住（gate_blocked）后，前端审批浮层调用本接口记录审批人、
        时间、动作、备注，并广播 `pipeline_approval` 事件供审计与前端展示。
        仅记录决定与广播事件，不直接驱动流水线续跑（放行/重试由前端以
        approve=true 重跑流水线完成）。权限按 file:read 把关（与
        run-orchestration 一致，编排运行需要文件读取权限）。
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        try:
            pipeline_id = str(body.get("pipeline_id") or "").strip()
            action = str(body.get("action") or "").strip().lower()
            note = str(body.get("note") or "").strip()
            # 审批人优先取请求方身份，其次取 body 显式传入
            ui = request.state.user_info or {}
            approver = (
                ui.get("display_name") or ui.get("username") or ui.get("user_id") or ""
            )
            if not approver:
                approver = str(body.get("approver") or "").strip()

            from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

            result = PipelineRunnerTool().record_approval(
                pipeline_id=pipeline_id,
                action=action,
                approver=approver,
                note=note,
            )
            if not result.get("success"):
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_APPROVAL",
                        "message": result.get("error", "Invalid approval"),
                    },
                }
            return {"success": True, "data": result.get("data") or {}}
        except Exception as e:
            logger.exception("[ORCHESTRATION] pipeline_approval failed: %r", e)
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": repr(e)},
            }

    # HTTP API：Git 只读接口（提交历史/详情/diff/分支）
    async def _forward_git_request_to_node(
        node_id: str, api_path: str, payload: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """若目标节点非本地/master，则转发请求；否则返回 None 表示本地处理。

        返回 None 表示需要本地处理；返回 dict 表示已得到最终响应。
        请求常量复用 NODE_HTTP_PROXY_REQUEST（与 /api/node/{id}/... 代理一致）。
        """
        resolved_node_id = str(node_id or "").strip()
        target_node_id = resolved_node_id or node_runtime.local_node_id
        if target_node_id in (node_runtime.local_node_id, "master"):
            return None

        node_info = node_runtime.node_registry.get(target_node_id)
        if node_info is None:
            return {
                "success": False,
                "error": {
                    "code": "NODE_NOT_FOUND",
                    "message": f"Node not found: {target_node_id}",
                },
            }
        if node_info.status != "online":
            return {
                "success": False,
                "error": {
                    "code": "NODE_OFFLINE",
                    "message": f"Node is offline: {target_node_id}",
                },
            }

        response = await node_connection_manager.send_request_to_node(
            target_node_id,
            NODE_HTTP_PROXY_REQUEST,
            {
                "method": "POST",
                "path": api_path,
                "headers": {},
                "body": json.dumps(
                    {k: v for k, v in payload.items() if not k.startswith("_")}
                ),
            },
        )
        response_payload = response.get("payload") or {}
        body_text = response_payload.get("body")
        if body_text:
            try:
                parsed = json.loads(body_text)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        return {
            "success": False,
            "error": {
                "code": "REMOTE_GIT_FAILED",
                "message": "Remote git request failed",
            },
        }

    @app.post("/api/git/log", dependencies=[Depends(verify_token)])
    async def git_log(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """获取提交历史列表（只读）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(node_id, "/api/git/log", payload)
        if forwarded is not None:
            return forwarded
        return await _handle_git_log_request(payload)

    @app.post("/api/git/commit-detail", dependencies=[Depends(verify_token)])
    async def git_commit_detail(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """获取某次提交的元信息与文件变更列表（只读）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(
            node_id, "/api/git/commit-detail", payload
        )
        if forwarded is not None:
            return forwarded
        return await _handle_git_commit_detail_request(payload)

    @app.post("/api/git/diff", dependencies=[Depends(verify_token)])
    async def git_diff(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """获取某文件在某次提交中的 diff 文本（只读）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(
            node_id, "/api/git/diff", payload
        )
        if forwarded is not None:
            return forwarded
        return await _handle_git_diff_request(payload)

    @app.post("/api/git/branches", dependencies=[Depends(verify_token)])
    async def git_branches(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """获取分支与 tag 列表（只读）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(
            node_id, "/api/git/branches", payload
        )
        if forwarded is not None:
            return forwarded
        return await _handle_git_branches_request(payload)

    @app.post("/api/git/file-content", dependencies=[Depends(verify_token)])
    async def git_file_content(
        request: Request, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        """获取某文件在指定提交/revision 中的完整内容（只读）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(
            node_id, "/api/git/file-content", payload
        )
        if forwarded is not None:
            return forwarded
        return await _handle_git_file_content_request(payload)

    @app.post("/api/git/patch", dependencies=[Depends(verify_token)])
    async def git_patch(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """为选中的一个或多个提交生成补丁（只读）。"""
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:read"):
            raise HTTPException(status_code=403, detail="Permission denied: file:read")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(
            node_id, "/api/git/patch", payload
        )
        if forwarded is not None:
            return forwarded
        return await _handle_git_patch_request(payload)

    @app.post("/api/git/commit", dependencies=[Depends(verify_token)])
    async def git_commit(request: Request, body: Dict[str, Any]) -> Dict[str, Any]:
        """在指定 git 仓库目录执行 commit 工具（写操作）。

        压缩 CheckPoint 临时提交并生成正式提交；需要 file:write 权限。
        """
        from fastapi import HTTPException

        if _check_file_permission(request.state.user_info, "file:write"):
            raise HTTPException(status_code=403, detail="Permission denied: file:write")
        payload = dict(body or {})
        node_id = str(payload.get("node_id") or "")
        forwarded = await _forward_git_request_to_node(
            node_id, "/api/git/commit", payload
        )
        if forwarded is not None:
            return forwarded
        return await _handle_git_commit_request(payload)

    # HTTP API：创建终端会话
    @app.post("/api/terminals", dependencies=[Depends(verify_token)])
    async def create_terminal(
        request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """创建新的终端会话。

        Args:
            request_body: {
                "interpreter": "bash",  # 可选，默认bash
                "working_dir": "."     # 可选，默认当前目录
            }

        Returns:
            {"success": True, "data": {"terminal_id": "xxx"}}
        """
        try:
            # 多用户模式：per-user session隔离
            user_info = getattr(request.state, "user_info", None)
            user_id = (
                user_info.get("user_id", "anonymous") if user_info else "anonymous"
            )
            session_id = f"session_{user_id}"

            interpreter = request_body.get("interpreter") or os.environ.get(
                "SHELL", "bash"
            )
            raw_working_dir = request_body.get("working_dir")
            working_dir = str(raw_working_dir).strip() if raw_working_dir else ""
            if not working_dir:
                working_dir = str(pathlib.Path.home())

            terminal_id, error = terminal_session_manager.create_session(
                interpreter=interpreter,
                working_dir=working_dir,
                stream_publisher=router,
                session_id=session_id,
                owner_id=user_id,
            )

            if terminal_id is None:
                return {
                    "success": False,
                    "error": {
                        "code": "CREATE_FAILED",
                        "message": error or "创建终端失败",
                    },
                }

            return {"success": True, "data": {"terminal_id": terminal_id}}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：列出所有终端会话
    @app.get("/api/terminals", dependencies=[Depends(verify_token)])
    async def list_terminals(request: Request) -> Dict[str, Any]:
        """列出当前用户活跃的终端会话。

        Returns:
            {"success": True, "data": [{"terminal_id": "xxx", ...}]}
        """
        try:
            # 多用户模式：per-user session隔离
            user_info = getattr(request.state, "user_info", None)
            user_id = (
                user_info.get("user_id", "anonymous") if user_info else "anonymous"
            )
            session_id = f"session_{user_id}"

            sessions = terminal_session_manager.list_sessions_for_user(session_id)
            # 补充 node_id（影子会话已带 node_id；本地会话若无则补 master 节点）
            local_node_id = _node_runtime.local_node_id if _node_runtime else "master"
            # 第二道防线：过滤掉所属节点已离线的影子终端，
            # 避免前端恢复布局时把已死终端重新创建出来（导致页面卡死）。
            # 在线节点 = daemon 会话 ∪ node_registry 在线 child 节点：
            # 普通 child 节点（非 daemon）不在 daemon_capability_manager 里，
            # 若只查 daemon 会话，child 终端会被误判为离线而过滤掉，
            # 前端「同步」就恢复不了 child 节点上的终端。
            online_node_ids = {
                str(item.get("node_id") or "").strip()
                for item in daemon_capability_manager.list_sessions()
            }
            if _node_runtime is not None:
                for _node in _node_runtime.node_registry.list_all():
                    if str(_node.get("status") or "") == "online":
                        _nid = str(_node.get("node_id") or "").strip()
                        if _nid:
                            online_node_ids.add(_nid)
            filtered: List[Dict[str, Any]] = []
            for s in sessions:
                if not s.get("node_id"):
                    s["node_id"] = local_node_id
                node_id = str(s.get("node_id") or "").strip()
                if (
                    node_id
                    and node_id not in ("master", local_node_id)
                    and node_id not in online_node_ids
                ):
                    logger.info(
                        "[TERMINAL] skip offline node terminal: %s node_id=%s",
                        s.get("terminal_id"),
                        node_id,
                    )
                    continue
                filtered.append(s)
            return {"success": True, "data": filtered}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：关闭终端会话
    @app.delete("/api/terminals/{terminal_id}", dependencies=[Depends(verify_token)])
    async def close_terminal(terminal_id: str, request: Request) -> Dict[str, Any]:
        """关闭指定的终端会话。

        Args:
            terminal_id: 终端ID

        Returns:
            {"success": True}
        """
        try:
            # 多用户模式：校验会话归属，防止越权关闭他人会话
            user_info = getattr(request.state, "user_info", None)
            user_id = (
                user_info.get("user_id", "anonymous") if user_info else "anonymous"
            )

            session = terminal_session_manager.get_session(terminal_id)
            if session is None or session.owner_id != user_id:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "终端不存在"},
                }

            success = terminal_session_manager.close_session(terminal_id)
            if not success:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "终端不存在"},
                }
            return {"success": True}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：接管终端会话并获取输出缓冲（用于重连回放）
    @app.post(
        "/api/terminals/{terminal_id}/attach",
        dependencies=[Depends(verify_token)],
    )
    async def attach_terminal(terminal_id: str, request: Request) -> Dict[str, Any]:
        """接管终端会话并返回其输出缓冲，供前端重连后回放。

        校验会话归属（仅本人会话可接管），返回 base64 编码的输出块列表，
        前端按顺序回放后即可与实时输出衔接。

        Args:
            terminal_id: 终端ID

        Returns:
            {"success": True, "data": {"terminal_id": "xxx", "output": [base64...]}}
        """
        try:
            # 多用户模式：per-user session隔离
            user_info = getattr(request.state, "user_info", None)
            user_id = (
                user_info.get("user_id", "anonymous") if user_info else "anonymous"
            )
            session_id = f"session_{user_id}"

            if not terminal_session_manager.attach_session(terminal_id, session_id):
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "终端不存在"},
                }

            session = terminal_session_manager.get_session(terminal_id)
            if session is None:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "终端不存在"},
                }

            import base64

            # 子节点终端的影子会话：真实输出缓冲在子节点，转发 attach 到子节点拿缓冲
            local_node_id = _node_runtime.local_node_id if _node_runtime else "master"
            node_id = session.node_id or "master"
            if node_id not in ("master", local_node_id):
                # daemon 节点：真实输出缓冲在 daemon，经 daemon_capability_manager
                # 独立通道转发 terminal_attach 拿缓冲
                daemon_session = daemon_capability_manager.get_session_by_node_id(
                    node_id
                )
                if daemon_session is not None:
                    try:
                        resp = (
                            await daemon_capability_manager.send_node_terminal_request(
                                daemon_session.get("session_id"),
                                "terminal_attach",
                                {"terminal_id": terminal_id},
                                frontend_session_id=session_id,
                                user_id=None,
                                is_admin=True,
                            )
                        )
                        if resp.get("success"):
                            data = resp.get("data") or {}
                            if not isinstance(data, dict):
                                data = {}
                            return {
                                "success": True,
                                "data": {
                                    "terminal_id": terminal_id,
                                    "interpreter": data.get(
                                        "interpreter", session.interpreter
                                    ),
                                    "working_dir": data.get(
                                        "working_dir", session.working_dir
                                    ),
                                    "output": data.get("output") or [],
                                },
                            }
                        return {
                            "success": False,
                            "error": {
                                "code": "NOT_FOUND",
                                "message": str(
                                    resp.get("error") or "daemon 终端不存在"
                                ),
                            },
                        }
                    except Exception as e:
                        return {
                            "success": False,
                            "error": {
                                "code": "INTERNAL_ERROR",
                                "message": f"转发到 daemon 失败: {e}",
                            },
                        }
                if _node_connection_manager:
                    try:
                        resp = await _node_connection_manager.send_request_to_node(
                            node_id,
                            NODE_TERMINAL_REQUEST,
                            {
                                "action": "terminal_attach",
                                "payload": {"terminal_id": terminal_id},
                                "session_id": session_id,
                            },
                        )
                        resp_payload = resp.get("payload") or {}
                        if resp_payload.get("success"):
                            data = resp_payload.get("data") or {}
                            return {
                                "success": True,
                                "data": {
                                    "terminal_id": terminal_id,
                                    "interpreter": data.get(
                                        "interpreter", session.interpreter
                                    ),
                                    "working_dir": data.get(
                                        "working_dir", session.working_dir
                                    ),
                                    "output": data.get("output") or [],
                                },
                            }
                        # 子节点明确返回失败（终端不存在 / 已退出）：直接回失败，
                        # 不能 fall through 到本地影子会话（无 PTY，缓冲为空），
                        # 否则会返回 success:true + 空 output，把「终端已死」
                        # 伪装成「接管成功但无回放」。
                        err = resp_payload.get("error")
                        if isinstance(err, dict):
                            err_msg = str(err.get("message") or err.get("code") or err)
                        elif err:
                            err_msg = str(err)
                        else:
                            err_msg = "child terminal not found"
                        return {
                            "success": False,
                            "error": {"code": "NOT_FOUND", "message": err_msg},
                        }
                    except Exception as e:
                        return {
                            "success": False,
                            "error": {
                                "code": "INTERNAL_ERROR",
                                "message": f"转发到子节点失败: {e}",
                            },
                        }

            output = [
                base64.b64encode(chunk).decode("utf-8")
                for chunk in session.get_output_buffer()
            ]
            return {
                "success": True,
                "data": {
                    "terminal_id": terminal_id,
                    "interpreter": session.interpreter,
                    "working_dir": session.working_dir,
                    "output": output,
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：设置终端会话的访问控制列表（分享给其他用户）
    @app.put(
        "/api/terminals/{terminal_id}/acl",
        dependencies=[Depends(verify_token)],
    )
    async def set_terminal_acl(
        terminal_id: str, request_body: Dict[str, Any], request: Request
    ) -> Dict[str, Any]:
        """设置终端会话的访问控制列表（仅 owner 可操作）。

        Args:
            request_body: {
                "read": ["user_id", ...],      # 只读用户
                "interact": ["user_id", ...]   # 可交互用户
            }

        Returns:
            {"success": True, "data": {"terminal_id": "xxx", "access_acl": {...}}}
        """
        try:
            user_info = getattr(request.state, "user_info", None)
            user_id = (
                user_info.get("user_id", "anonymous") if user_info else "anonymous"
            )

            acl = {
                "read": list(request_body.get("read") or []),
                "interact": list(request_body.get("interact") or []),
            }
            if not terminal_session_manager.set_access_acl(terminal_id, user_id, acl):
                return {
                    "success": False,
                    "error": {
                        "code": "FORBIDDEN",
                        "message": "仅会话所有者可设置访问控制",
                    },
                }

            info = terminal_session_manager.get_session_info(terminal_id)
            # 实时终端共享：给所有被分享（read/interact）用户推送 terminal_created，
            # 使其立即感知到该终端（即使之前未见过）
            if info:
                acl_now = info.get("access_acl") or {}
                # 用会话真实所属节点（child / daemon 终端影子会话带 node_id），
                # 不能硬编码 local_node_id，否则被分享用户收到的 terminal_created
                # 会把 child 终端标成 master，后续 input/resize 走错节点。
                node_id = str(
                    info.get("node_id")
                    or (_node_runtime.local_node_id if _node_runtime else "master")
                )
                for level in ("read", "interact"):
                    for uid in acl_now.get(level, []):
                        if not uid:
                            continue
                        evt = {
                            "type": "terminal_created",
                            "payload": {
                                "terminal_id": terminal_id,
                                "interpreter": info.get("interpreter") or "bash",
                                "working_dir": info.get("working_dir") or ".",
                                "node_id": node_id,
                                "access": level,
                            },
                        }
                        _router.publish(evt, session_id=f"session_{uid}")
            return {
                "success": True,
                "data": {
                    "terminal_id": terminal_id,
                    "access_acl": (info or {}).get("access_acl", {}),
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：创建群组
    @app.post("/api/groups", dependencies=[Depends(verify_token)])
    async def create_group(request: Request) -> Dict[str, Any]:
        """创建群组。

        Args:
            request: 请求体，包含 name（群组名称）

        Returns:
            {"success": True, "data": {"group_id": str, "name": str, "members": list}}
        """
        try:
            body = await request.json()
            name = body.get("name")
            if not name:
                return {
                    "success": False,
                    "error": {"code": "INVALID_PARAMS", "message": "name is required"},
                }

            # 生成群组 ID
            group_id = str(uuid.uuid4())[:8]

            # 创建群组
            groups[group_id] = {
                "name": name,
                "members": set(),
            }

            return {
                "success": True,
                "data": {
                    "group_id": group_id,
                    "name": name,
                    "members": [],
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：查询所有群组
    @app.get("/api/groups", dependencies=[Depends(verify_token)])
    async def list_groups() -> Dict[str, Any]:
        """查询所有群组。

        Returns:
            {"success": True, "data": [{"group_id": str, "name": str, "members": list}]}
        """
        try:
            group_list = [
                {
                    "group_id": group_id,
                    "name": info["name"],
                    "members": list(info["members"]),
                }
                for group_id, info in groups.items()
            ]
            return {"success": True, "data": group_list}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：查询群组详情
    @app.get("/api/groups/{group_id}", dependencies=[Depends(verify_token)])
    async def get_group(group_id: str) -> Dict[str, Any]:
        """查询群组详情。

        Args:
            group_id: 群组 ID

        Returns:
            {"success": True, "data": {"group_id": str, "name": str, "members": list}}
        """
        try:
            if group_id not in groups:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "Group not found"},
                }

            info = groups[group_id]
            return {
                "success": True,
                "data": {
                    "group_id": group_id,
                    "name": info["name"],
                    "members": list(info["members"]),
                },
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：加入群组
    @app.post("/api/groups/{group_id}/join", dependencies=[Depends(verify_token)])
    async def join_group(group_id: str, request: Request) -> Dict[str, Any]:
        """加入群组。

        Args:
            group_id: 群组 ID
            request: 请求体，包含 agent_id

        Returns:
            {"success": True}
        """
        try:
            if group_id not in groups:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "Group not found"},
                }

            try:
                body = await request.json()
            except Exception:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PARAMS",
                        "message": "Invalid JSON body",
                    },
                }

            agent_id = body.get("agent_id") if body else None
            if not agent_id:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PARAMS",
                        "message": "agent_id is required",
                    },
                }

            groups[group_id]["members"].add(agent_id)
            return {"success": True}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：退出群组
    @app.post("/api/groups/{group_id}/leave", dependencies=[Depends(verify_token)])
    async def leave_group(group_id: str, request: Request) -> Dict[str, Any]:
        """退出群组。

        Args:
            group_id: 群组 ID
            request: 请求体，包含 agent_id

        Returns:
            {"success": True}
        """
        try:
            if group_id not in groups:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "Group not found"},
                }

            try:
                body = await request.json()
            except Exception:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PARAMS",
                        "message": "Invalid JSON body",
                    },
                }

            agent_id = body.get("agent_id") if body else None
            if not agent_id:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PARAMS",
                        "message": "agent_id is required",
                    },
                }

            groups[group_id]["members"].discard(agent_id)
            return {"success": True}
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # HTTP API：发送群组消息
    @app.post("/api/groups/{group_id}/message", dependencies=[Depends(verify_token)])
    async def send_group_message(group_id: str, request: Request) -> Dict[str, Any]:
        """发送群组消息。

        向群组所有成员发送消息（不包括发送者）。

        Args:
            group_id: 群组 ID
            request: 请求体，包含 sender_id 和 content

        Returns:
            {"success": True, "data": {"sent_to": list, "failed": list}}
        """
        try:
            if group_id not in groups:
                return {
                    "success": False,
                    "error": {"code": "NOT_FOUND", "message": "Group not found"},
                }

            body = await request.json()
            sender_id = body.get("sender_id")
            content = body.get("content")
            if not sender_id or not content:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PARAMS",
                        "message": "sender_id and content are required",
                    },
                }

            # 获取群组成员（不包括发送者）
            members = groups[group_id]["members"]
            recipients = [m for m in members if m != sender_id]

            if not recipients:
                return {
                    "success": True,
                    "data": {"sent_to": [], "failed": [], "message": "No recipients"},
                }

            # 向每个成员发送消息
            sent_to = []
            failed = []
            for agent_id in recipients:
                try:
                    # 调用 agent 的 /message 接口
                    agent_info = agent_manager.get_agent(agent_id)
                    if not agent_info or not agent_info.port:
                        failed.append(
                            {"agent_id": agent_id, "error": "Agent not found"}
                        )
                        continue

                    port = agent_info.port
                    async with httpx.AsyncClient(trust_env=False) as client:
                        resp = await client.post(
                            f"http://127.0.0.1:{port}/message",
                            json={
                                "sender_id": sender_id,
                                "content": content,
                                "group_id": group_id,
                                "group_name": groups[group_id]["name"],
                                "message_type": "group_message",
                            },
                            timeout=5.0,
                        )
                        if resp.status_code == 200:
                            sent_to.append(agent_id)
                        else:
                            failed.append(
                                {
                                    "agent_id": agent_id,
                                    "error": f"HTTP {resp.status_code}",
                                }
                            )
                except Exception as e:
                    failed.append({"agent_id": agent_id, "error": str(e)})

            return {
                "success": True,
                "data": {"sent_to": sent_to, "failed": failed},
            }
        except Exception as e:
            return {
                "success": False,
                "error": {"code": "INTERNAL_ERROR", "message": str(e)},
            }

    # Inject local HTTP dispatcher into node_connection_manager
    node_connection_manager._node_http_dispatcher = _dispatch_node_http_request
    # 暴露给测试（便于单测跨节点 dispatcher 路由与候选缓存）
    app.state.dispatch_node_http_request = _dispatch_node_http_request
    app.state.collect_available_tool_names = _collect_available_tool_names
    app.state.collect_available_rule_names = _collect_available_rule_names
    app.state.agent_option_candidates_holder = _agent_option_candidates_holder

    return app


def run(
    host: str = "127.0.0.1",
    port: int = 8000,
    node_config: Optional[NodeRuntimeConfig] = None,
) -> None:
    """本地启动入口。"""

    import uvicorn

    from jarvis.jarvis_utils.utils import init_env

    # 标记当前为 gateway 进程（须在 init_env 加载插件配置之前设置）
    jglobals.is_gateway = True
    # 设置 gateway 进程的角色与节点模式（供插件 effective_scope 生效范围过滤），
    # 并把节点模式写入环境变量，供 Agent 子进程（os.environ.copy() 继承）感知。
    if node_config is None:
        node_config = build_node_runtime_config()
    jglobals.agent_role = "gateway"
    jglobals.node_mode = node_config.node_mode
    os.environ["JARVIS_NODE_MODE"] = node_config.node_mode

    # 初始化环境并加载配置文件
    init_env(welcome_str="", config_file=None)

    uvicorn.run(
        create_app(node_config=node_config, port=port, host=host),
        host=host,
        port=port,
    )


def _normalize_auth_payload(payload: Any) -> Optional[Dict[str, Any]]:
    """规范化 WebSocket 认证消息的负载。

    Args:
        payload: 认证消息的 payload

    Returns:
        规范化后的认证负载，包含 token
    """
    if not isinstance(payload, dict):
        return None
    return {
        "token": payload.get("token"),
    }


def _extract_auth_from_headers(websocket: WebSocket) -> Optional[Dict[str, Any]]:
    """从 WebSocket 握手 Header 提取认证信息。"""
    protocol_header = websocket.headers.get("sec-websocket-protocol", "")
    for item in protocol_header.split(","):
        protocol = item.strip()
        if protocol.startswith("jarvis-token."):
            encoded_token = protocol[len("jarvis-token.") :]
            token = unquote(encoded_token)
            if token:
                return {"token": token}
    return None


def _build_sender(websocket: WebSocket, loop: asyncio.AbstractEventLoop):
    def _sender(message: Dict[str, Any]) -> None:
        async def _send():
            try:
                await websocket.send_json(message)
            except Exception as e:
                save_exception(e, module="jarvis_web_gateway.app", function="_sender")
                pass

        try:
            asyncio.run_coroutine_threadsafe(_send(), loop)
        except Exception as e:
            save_exception(e, module="jarvis_web_gateway.app", function="_sender")
            pass

    return _sender


async def _handle_file_upload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """处理文件上传请求。

    Args:
        payload: 包含文件数据的字典
            - agent_id: Agent ID
            - file_name: 文件名
            - file_data: Base64 编码的文件数据
            - target_dir: 目标目录 (默认为 Jarvis 数据目录下的 uploads 子目录)

    Returns:
        处理结果字典
    """
    import base64
    import uuid
    import os

    try:
        from jarvis.jarvis_utils.config import get_data_dir

        file_name = payload.get("file_name")
        file_data = payload.get("file_data")
        target_dir = payload.get("target_dir", "")

        # 如果 target_dir 为空或未指定，使用 Jarvis 数据目录下的 uploads 子目录
        if not target_dir:
            target_dir = os.path.join(get_data_dir(), "uploads")

        if not file_data:
            return {"success": False, "error": "Missing file data"}

        # 解析 Base64 数据
        if "," in file_data:
            header, data = file_data.split(",", 1)
            # 尝试从 header 提取扩展名
            try:
                mime_type = header.split(":")[1].split(";")[0]
                ext = mime_type.split("/")[1]
            except Exception:
                ext = "png"
        else:
            data = file_data
            ext = "png"

        # 解码
        try:
            file_bytes = base64.b64decode(data)
        except Exception as e:
            return {"success": False, "error": f"Invalid base64 data: {str(e)}"}

        # 验证文件大小 (限制 20MB)
        if len(file_bytes) > 20 * 1024 * 1024:
            return {"success": False, "error": "File too large (>20MB)"}

        # 生成唯一文件名
        # 如果 file_name 已有扩展名，则移除它，避免重复
        base_name = os.path.splitext(file_name or "image")[0] if file_name else "image"
        unique_name = f"{uuid.uuid4().hex[:8]}_{base_name}.{ext}"
        file_path = os.path.join(target_dir, unique_name)

        # 确保目录存在
        os.makedirs(target_dir, exist_ok=True)

        # 写入文件
        with open(file_path, "wb") as f:
            f.write(file_bytes)

        # 构建可访问的 HTTP URL（相对于 uploads 静态挂载点）
        file_url = f"/uploads/{unique_name}"
        return {
            "success": True,
            "data": {
                "file_path": file_path,
                "file_url": file_url,
                "file_size": len(file_bytes),
            },
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


async def _send_error(websocket: WebSocket, code: str, message: str) -> None:
    error_msg = {"type": "error", "payload": {"code": code, "message": message}}
    await websocket.send_json(error_msg)
