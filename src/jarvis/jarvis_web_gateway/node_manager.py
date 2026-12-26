# -*- coding: utf-8 -*-
"""Node 主子节点连接与基础状态管理。"""

from __future__ import annotations


from jarvis import __version__ as JARVIS_VERSION
from jarvis.jarvis_utils.exception_utils import save_exception
import asyncio
import ipaddress
import json
import logging
import os
import pathlib
import random
import shutil
import uuid
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional
from urllib.parse import urlparse

import httpx

import yaml  # type: ignore[import-untyped]

import websockets
from fastapi import WebSocket
from websockets.asyncio.connection import State

from .agent_manager import AgentManager
from .node_protocol import (
    AGENT_CREATE_REQUEST,
    AGENT_CREATE_RESPONSE,
    AGENT_HTTP_REQUEST,
    AGENT_HTTP_RESPONSE,
    NODE_HTTP_PROXY_REQUEST,
    NODE_HTTP_PROXY_RESPONSE,
    AGENT_LIST_REQUEST,
    AGENT_LIST_RESPONSE,
    AGENT_STOP_REQUEST,
    AGENT_STOP_RESPONSE,
    AGENT_DELETE_REQUEST,
    AGENT_DELETE_RESPONSE,
    AGENT_REGENERATE_REQUEST,
    AGENT_REGENERATE_RESPONSE,
    AGENT_FORK_REQUEST,
    AGENT_FORK_RESPONSE,
    AGENT_WS_CLOSE_REQUEST,
    AGENT_WS_CLOSE_RESPONSE,
    AGENT_WS_OPEN_REQUEST,
    AGENT_WS_OPEN_RESPONSE,
    AGENT_WS_OUTPUT,
    AGENT_WS_RECV_REQUEST,
    AGENT_WS_RECV_RESPONSE,
    AGENT_WS_REQUEST,
    AGENT_WS_RESPONSE,
    AGENT_WS_SEND_REQUEST,
    AGENT_WS_SEND_RESPONSE,
    DIRECTORY_LIST_REQUEST,
    DIRECTORY_LIST_RESPONSE,
    NODE_FILE_TREE_CHANGE,
    NODE_FILE_TREE_WATCH_REQUEST,
    NODE_FILE_TREE_WATCH_RESPONSE,
    NODE_TERMINAL_REQUEST,
    NODE_TERMINAL_RESPONSE,
    NODE_TERMINAL_OUTPUT,
    SERVICE_RESTART_REQUEST,
    SERVICE_RESTART_RESPONSE,
    CONFIG_SYNC_REQUEST,
    CONFIG_SYNC_RESPONSE,
    CONFIG_GET_REQUEST,
    CONFIG_GET_RESPONSE,
    CONFIG_SET_REQUEST,
    CONFIG_SET_RESPONSE,
    CODE_UPDATE_TO_MAIN_REQUEST,
    CODE_UPDATE_TO_MAIN_RESPONSE,
    PLUGIN_MANAGE_REQUEST,
    PLUGIN_MANAGE_RESPONSE,
    NODE_AUTH,
    NODE_AUTH_RESULT,
    NODE_HEARTBEAT,
    build_error_message,
    build_node_message,
)
from .node_runtime import AgentRouteInfo, NodeInfo, NodeRuntime
from .system_info import get_node_description, get_system_info

# Windows 重启命令 TCP 端口（与 app.py 中 _RESTART_COMMAND_TCP_PORT 保持一致）
_RESTART_COMMAND_TCP_PORT = 18766

logger = logging.getLogger(__name__)

CHILD_HEARTBEAT_INTERVAL_SECONDS = 10
CHILD_RECONNECT_MIN_SECONDS = 5
CHILD_RECONNECT_MAX_SECONDS = 10

# master 侧 agent WS 输出订阅队列容量上限：慢消费者时丢最旧帧，避免无界增长
_AGENT_WS_OUTPUT_QUEUE_MAX = 1024


class NodeConnectionManager:
    def __init__(
        self,
        node_runtime: NodeRuntime,
        agent_manager: AgentManager,
        agent_proxy_manager: Any,
        node_http_dispatcher: Optional[Any] = None,
        router: Optional[Any] = None,
        terminal_session_manager: Optional[Any] = None,
    ) -> None:
        self._node_runtime = node_runtime
        self._agent_manager = agent_manager
        self._agent_proxy_manager = agent_proxy_manager
        self._node_http_dispatcher = node_http_dispatcher
        self._router = router
        self._terminal_session_manager = terminal_session_manager
        self._connections: Dict[str, WebSocket] = {}
        self._connection_to_node: Dict[str, str] = {}
        self._pending_requests: Dict[str, asyncio.Future] = {}
        self._streaming_queues: Dict[str, asyncio.Queue] = {}
        self._agent_ws_sessions: Dict[str, Any] = {}
        # 推送式 Agent WS 输出（child 侧）：session_id -> 后台 pump 任务
        self._agent_ws_pumps: Dict[str, asyncio.Task] = {}
        # session_id -> 该会话推送泵所属的 master 连接 id。child 只应有一个
        # master 连接；重连后旧连接 finally 里的清理不能误杀新连接的泵。
        self._agent_ws_pump_owners: Dict[str, str] = {}
        # 推送式 Agent WS 输出（master 侧）：session_id -> 订阅队列
        self._agent_ws_output_queues: Dict[str, asyncio.Queue] = {}
        # child 侧向 master 推送 Agent WS 输出时使用的连接获取器。
        # 由 ChildNodeClient 在创建后显式注入（set_child_connection_provider）；
        # master 侧不注入，保持 None。注意：不要用 getattr(self, "_ws") 之类
        # 的隐式取法——_ws 属于 ChildNodeClient，本类实例上并不存在该属性。
        self._child_connection_provider: Optional[Callable[[], Any]] = None
        # 当前正在处理的 master 连接 id（child 侧）：推送泵据此标记归属连接，
        # 连接断开时只清理自己那条连接的泵，避免重连竞态误杀新泵。
        self._current_connection_id: Optional[str] = None
        # child 侧文件树监听管理器（惰性创建）：watchdog 只能监听本机文件系统，
        # 子节点上的目录由本进程监听后经 NODE_FILE_TREE_CHANGE 回传 master。
        self._file_tree_watch_manager: Optional[Any] = None
        # 本进程事件循环引用：文件树监听回调来自 watchdog/定时器线程，
        # 需 run_coroutine_threadsafe 切回事件循环再发送。
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None
        # child 侧「当前 master 连接」的 websocket。推送目录变化时优先用它，
        # 因为 _child_connection_provider 可能尚未注入或指向旧连接。
        self._child_ws: Optional[Any] = None
        # master 侧：按节点登记「前端订阅的目录」，用于 child 断线重连后重放监听。
        # 结构：node_id -> {(agent_id, dir_path)}。
        # child 断线时其进程内监听会被清理（避免 inotify 句柄泄漏），重连后若不
        # 重放，前端需重新展开目录才会恢复实时刷新——这里记录订阅意图，重连时
        # 自动重新下发 watch，使前端无需感知节点抖动。
        self._file_tree_watch_subscriptions: Dict[str, set] = {}

    def set_child_connection_provider(self, provider: Callable[[], Any]) -> None:
        """注入「获取 child 到 master 的连接」的 callable（仅 child 侧调用）。"""
        self._child_connection_provider = provider

    def set_child_websocket(self, websocket: Optional[Any]) -> None:
        """记录 child 侧当前 master 连接（仅 child 侧调用）。

        与 set_child_connection_provider 互补：provider 是惰性取值（每次调用
        才读 ChildNodeClient._ws），本方法记录显式引用，供推送路径在 provider
        缺失时兜底，并便于测试直接注入。
        """
        self._child_ws = websocket

    async def handle_node_websocket(self, websocket: WebSocket) -> None:
        await websocket.accept()
        connection_id = str(uuid.uuid4())
        self._current_connection_id = connection_id
        try:
            message = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        except Exception:
            await websocket.send_json(
                build_error_message(
                    "NODE_AUTH_REQUIRED",
                    "first message must be node_auth",
                )
            )
            await websocket.close(code=4401)
            return

        if not isinstance(message, dict) or message.get("type") != NODE_AUTH:
            await websocket.send_json(
                build_error_message(
                    "INVALID_NODE_MESSAGE", "first message must be node_auth"
                )
            )
            await websocket.close(code=4401)
            return

        payload = message.get("payload") or {}
        node_id = str(payload.get("node_id") or "").strip()
        secret = str(payload.get("secret") or "").strip()
        if not node_id or not secret:
            await websocket.send_json(
                build_error_message(
                    "NODE_AUTH_FAILED", "node_id and secret are required"
                )
            )
            await websocket.close(code=4401)
            return

        expected_secret = (self._node_runtime.config.node_secret or "").strip()
        if not expected_secret or secret != expected_secret:
            await websocket.send_json(
                build_error_message("NODE_AUTH_FAILED", "invalid node credentials")
            )
            await websocket.close(code=4401)
            return

        # 检查是否已存在同名节点
        if node_id in self._connections:
            await websocket.send_json(
                build_error_message(
                    "NODE_ALREADY_CONNECTED", f"node {node_id} is already connected"
                )
            )
            await websocket.close(code=4403)
            return

        self._connections[node_id] = websocket
        self._connection_to_node[connection_id] = node_id
        self._node_runtime.node_registry.upsert(
            NodeInfo(
                node_id=node_id,
                status="online",
                connection_id=connection_id,
                capabilities=payload.get("capabilities") or {},
                metadata={},
            )
        )
        await websocket.send_json(
            build_node_message(
                "node_auth_result",
                {
                    "success": True,
                    "node_id": node_id,
                    "token": os.environ.get("JARVIS_AUTH_TOKEN"),
                    "heartbeat_interval": 10,
                },
                request_id=message.get("request_id"),
            )
        )

        # child 上线时主动拉取其 agent 列表并重建路由表：
        # agent_route_registry 是内存态，master 重启后丢失且无恢复机制，
        # 若不在上线时重建，child 上已存在的 agent 的 PATCH（如模型组切换上报，
        # 不带 node_id）将无法路由转发到该 child。
        #
        # 注意：必须在读循环启动之后再发请求。响应只能由下面的 while 循环
        # 从 websocket 读出并投递到 _pending_requests，若在此处同步 await，
        # 读循环尚未运行，响应永远到不了，必然空等 timeout（历史缺陷）。
        async def _rebuild_agent_routes() -> None:
            try:
                list_response = await self.send_request_to_node(
                    node_id,
                    AGENT_LIST_REQUEST,
                    {},
                    timeout=10.0,
                )
                list_payload = list_response.get("payload") or {}
                if not list_payload.get("success"):
                    return
                for agent in list_payload.get("agents") or []:
                    agent_id = str((agent or {}).get("agent_id") or "")
                    if not agent_id:
                        continue
                    if self._node_runtime.agent_route_registry.get(agent_id) is None:
                        self._node_runtime.agent_route_registry.register(
                            AgentRouteInfo(
                                agent_id=agent_id,
                                node_id=str((agent or {}).get("node_id") or node_id),
                                status=str((agent or {}).get("status") or "running"),
                                working_dir=(agent or {}).get("working_dir"),
                                port=(agent or {}).get("port"),
                            )
                        )
                logger.info(
                    "[NODE] rebuilt agent routes on connect node_id=%s count=%s",
                    node_id,
                    len(list_payload.get("agents") or []),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "[NODE] failed to rebuild agent routes on connect node_id=%s error=%s",
                    node_id,
                    exc,
                )

        # 读循环启动后再触发路由重建，保证响应能被读循环投递
        rebuild_task = asyncio.create_task(_rebuild_agent_routes())
        # child 断线时其进程内文件树监听已被清理（见下方断线分支），重连后必须
        # 重放 watch，否则前端要重新展开目录才会恢复实时刷新。同样等读循环起来
        # 再发请求，避免响应无人投递而空等 timeout。
        asyncio.create_task(self._replay_file_tree_watches(node_id))

        try:
            while True:
                next_message = await websocket.receive_json()
                if not isinstance(next_message, dict):
                    continue
                message_type = next_message.get("type")
                request_id = next_message.get("request_id")
                if message_type == NODE_HEARTBEAT:
                    payload = next_message.get("payload") or {}
                    system_info = payload.get("system_info") or {}
                    description = payload.get("description") or ""
                    version = payload.get("version") or None
                    self._node_runtime.node_registry.mark_heartbeat(
                        node_id,
                        system_info=system_info,
                        description=description,
                        version=version,
                    )
                    continue
                # 响应消息处理：如果有request_id，尝试匹配pending请求或流式队列
                if request_id:
                    # 流式请求：将消息放入 Queue
                    streaming_queue = self._streaming_queues.get(request_id)
                    if streaming_queue is not None:
                        await streaming_queue.put(next_message)
                        continue
                    # 非流式请求：通过 Future 传递
                    future = self._pending_requests.get(request_id)
                    if future is not None:
                        if not future.done():
                            future.set_result(next_message)
                        continue
                if message_type == NODE_TERMINAL_OUTPUT:
                    terminal_payload = next_message.get("payload") or {}
                    output_session_id = terminal_payload.get("session_id") or "default"
                    output_message = terminal_payload.get("message")
                    # 子节点终端进程自行退出（event_type=closed）时，转换为
                    # terminal_closed 并清理影子会话，使前端标签页同步移除。
                    if self._is_terminal_closed_event(output_message):
                        self._handle_terminal_process_exit(
                            output_message, output_session_id
                        )
                        continue
                    if output_message and self._router:
                        self._router.publish(
                            output_message, session_id=output_session_id
                        )
                        # 实时终端共享：ACL 决策统一在 master，子节点只回传原始输出。
                        # 此处额外广播给所有 admin 用户，使其他设备（管理员）也能
                        # 实时看到子节点终端的输出。
                        self._publish_terminal_output_to_admins(
                            output_message, output_session_id
                        )
                    continue
                if message_type == AGENT_CREATE_REQUEST:
                    response = self._handle_agent_create_request(next_message, node_id)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_HTTP_REQUEST:
                    response = await self._handle_agent_http_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == NODE_HTTP_PROXY_REQUEST:
                    response = await self._handle_node_http_proxy_request(
                        websocket, next_message
                    )
                    if response is not None:
                        await websocket.send_json(response)
                    continue
                if message_type == AGENT_LIST_REQUEST:
                    response = self._handle_agent_list_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_STOP_REQUEST:
                    response = self._handle_agent_stop_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_DELETE_REQUEST:
                    response = self._handle_agent_delete_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_REGENERATE_REQUEST:
                    response = self._handle_agent_regenerate_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_FORK_REQUEST:
                    response = self._handle_agent_fork_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_WS_REQUEST:
                    response = await self._handle_agent_ws_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_WS_OPEN_REQUEST:
                    response = await self._handle_agent_ws_open_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_WS_SEND_REQUEST:
                    response = await self._handle_agent_ws_send_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_WS_RECV_REQUEST:
                    response = await self._handle_agent_ws_recv_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_WS_CLOSE_REQUEST:
                    response = await self._handle_agent_ws_close_request(next_message)
                    await websocket.send_json(response)
                    continue
                if message_type == AGENT_WS_OUTPUT:
                    # child 主动推送的 agent WS 输出（推送模式）
                    self._dispatch_agent_ws_output(next_message)
                    continue
                if message_type == NODE_FILE_TREE_CHANGE:
                    # child 主动推送的目录变化：转成 file_tree_change 广播给前端
                    self._dispatch_file_tree_change(next_message)
                    continue
                if message_type == DIRECTORY_LIST_REQUEST:
                    logger.info(
                        "[NODE] handling directory list request node_id=%s request_id=%s",
                        node_id,
                        request_id,
                    )
                    response = self._handle_directory_list_request(next_message)
                    await websocket.send_json(response)
                    logger.info(
                        "[NODE] sent directory list response node_id=%s request_id=%s",
                        node_id,
                        request_id,
                    )
                    continue
                if message_type == CONFIG_SYNC_REQUEST:
                    logger.info(
                        "[NODE] handling config sync request node_id=%s request_id=%s",
                        node_id,
                        request_id,
                    )
                    response = await self._handle_config_sync_request(next_message)
                    await websocket.send_json(response)
                    logger.info(
                        "[NODE] sent config sync response node_id=%s request_id=%s",
                        node_id,
                        request_id,
                    )
                    continue
                if message_type == PLUGIN_MANAGE_REQUEST:
                    logger.info(
                        "[NODE] handling plugin manage request node_id=%s request_id=%s",
                        node_id,
                        request_id,
                    )
                    response = self._handle_plugin_manage_request(next_message)
                    await websocket.send_json(response)
                    logger.info(
                        "[NODE] sent plugin manage response node_id=%s request_id=%s",
                        node_id,
                        request_id,
                    )
                    continue
                # 插件自定义消息类型分发（message_types 扩展点）
                plugin_response = self._dispatch_plugin_message(next_message)
                if plugin_response is not None:
                    await websocket.send_json(plugin_response)
                    continue
                logger.warning(
                    "[NODE] unhandled message node_id=%s type=%s request_id=%s",
                    node_id,
                    message_type,
                    request_id,
                )
        except Exception:
            logger.info("[NODE] node disconnected: %s", node_id)
        finally:
            self._node_runtime.node_registry.mark_offline(node_id)
            self._connections.pop(node_id, None)
            self._connection_to_node.pop(connection_id, None)
            if self._current_connection_id == connection_id:
                self._current_connection_id = None
            if not rebuild_task.done():
                rebuild_task.cancel()
            # 通知所有订阅方该节点已断开：投递 closed，让远端代理结束转发
            for queue in list(self._agent_ws_output_queues.values()):
                try:
                    queue.put_nowait({"messages": [], "closed": True})
                except Exception:
                    pass

    @staticmethod
    def _is_terminal_closed_event(message: Any) -> bool:
        """判断子节点回传的消息是否为「终端进程已退出」通知。"""
        if not isinstance(message, dict):
            return False
        payload = message.get("payload")
        if not isinstance(payload, dict):
            return False
        return str(payload.get("event_type") or "") == "closed"

    def _handle_terminal_process_exit(
        self, message: Dict[str, Any], output_session_id: str
    ) -> None:
        """处理子节点终端进程自行退出：通知前端并清理影子会话。"""
        payload = message.get("payload") or {}
        execution_id = str(payload.get("execution_id") or "")
        terminal_id = (
            execution_id[len("terminal_") :]
            if execution_id.startswith("terminal_")
            else execution_id
        )
        if not terminal_id:
            return
        closed_message = {
            "type": "terminal_closed",
            "payload": {"terminal_id": terminal_id},
        }
        targets: List[str] = []
        tsm = self._terminal_session_manager
        if tsm is not None:
            try:
                targets = tsm.get_access_session_ids(terminal_id)
            except Exception as e:
                logger.warning(
                    "[NODE TERMINAL] failed to get access sessions: %s", e
                )
            try:
                tsm.unregister_session(terminal_id)
            except Exception as e:
                logger.warning(
                    "[NODE TERMINAL] failed to unregister session: %s", e
                )
        if output_session_id and output_session_id not in targets:
            targets.append(output_session_id)
        if self._router is not None:
            for sid in targets:
                try:
                    self._router.publish(closed_message, session_id=sid)
                except Exception as e:
                    logger.warning(
                        "[NODE TERMINAL] failed to publish terminal_closed: %s", e
                    )
        self._publish_terminal_output_to_admins(closed_message, output_session_id)
        logger.info(
            "[NODE TERMINAL] terminal process exited: terminal_id=%s session_id=%s",
            terminal_id,
            output_session_id,
        )

    def _publish_terminal_output_to_admins(
        self, message: Dict[str, Any], exclude_session_id: Optional[str] = None
    ) -> None:
        """把子节点终端的输出广播给所有 admin 用户（ACL 决策统一在 master）。

        子节点只负责把原始输出回传 master，由 master 决定分发给哪些用户。
        admin 用户经 _access_level 放行（视为 owner）可查看所有终端，因此
        子节点终端的输出也应实时推送给所有在线的 admin 用户。离线用户无连接，
        publish 到其 session_id 无副作用。
        """
        try:
            tsm = self._terminal_session_manager
            if tsm is None or self._router is None:
                return
            for admin_sid in tsm.get_all_admin_session_ids():
                if admin_sid != exclude_session_id:
                    self._router.publish(message, session_id=admin_sid)
        except Exception as e:
            logger.warning(
                "[NODE TERMINAL] Failed to broadcast output to admins: %s", e
            )

    def get_node_connection(self, node_id: str) -> Optional[WebSocket]:
        return self._connections.get(node_id)

    async def send_request_to_node(
        self,
        node_id: str,
        message_type: str,
        payload: Dict[str, Any],
        timeout: float = 60.0,
    ) -> Dict[str, Any]:
        websocket = self._connections.get(node_id)
        if websocket is None:
            raise RuntimeError(f"node connection not found: {node_id}")
        request_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending_requests[request_id] = future
        try:
            logger.info(
                "[NODE] send request node_id=%s type=%s request_id=%s",
                node_id,
                message_type,
                request_id,
            )
            await websocket.send_json(
                build_node_message(message_type, payload, request_id=request_id)
            )
            try:
                response = await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    f"node request timed out: node_id={node_id}, type={message_type}, request_id={request_id}, timeout={timeout}s"
                ) from exc
            logger.info(
                "[NODE] received response node_id=%s type=%s request_id=%s",
                node_id,
                response.get("type") if isinstance(response, dict) else None,
                request_id,
            )
            if not isinstance(response, dict):
                raise RuntimeError(
                    f"invalid node response: node_id={node_id}, type={message_type}, request_id={request_id}"
                )
            return response
        finally:
            self._pending_requests.pop(request_id, None)

    async def send_request_to_node_streaming(
        self,
        node_id: str,
        message_type: str,
        payload: Dict[str, Any],
        timeout: float = 300.0,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """流式请求到节点，yield 每个收到的消息。

        使用 asyncio.Queue 接收流式响应，避免 Future 只能设置一次结果
        导致的竞态条件和消息丢失问题。

        Args:
            node_id: 节点 ID
            message_type: 消息类型
            payload: 负载
            timeout: 超时时间（秒）

        Yields:
            每个收到的消息
        """
        websocket = self._connections.get(node_id)
        if websocket is None:
            raise RuntimeError(f"node connection not found: {node_id}")
        request_id = str(uuid.uuid4())
        queue: asyncio.Queue = asyncio.Queue()
        self._streaming_queues[request_id] = queue
        try:
            await websocket.send_json(
                build_node_message(message_type, payload, request_id=request_id)
            )

            # 等待并逐个 yield 响应消息
            while True:
                try:
                    response = await asyncio.wait_for(queue.get(), timeout=timeout)
                except asyncio.TimeoutError:
                    break

                if not isinstance(response, dict):
                    break

                # 检查是否完成（通过 payload 中的 done 标记）
                response_payload = response.get("payload", {})
                is_done = response_payload.get("done")

                yield response

                if is_done:
                    break

        finally:
            self._streaming_queues.pop(request_id, None)

    # ------------------------------------------------------------------
    # 推送式 Agent WS 输出（master 侧订阅）
    # ------------------------------------------------------------------
    def subscribe_agent_ws_output(self, session_id: str) -> asyncio.Queue:
        """注册一个 agent WS 输出订阅队列并返回。

        推送模式下 child 会主动发 AGENT_WS_OUTPUT，handle_node_websocket 收到
        后投递到对应队列；订阅方（远端代理）从队列取消息转发给浏览器。

        队列有界（_AGENT_WS_OUTPUT_QUEUE_MAX）：浏览器消费慢于 child 推送时
        不无界缓冲内存，而是丢弃最旧帧（流式场景丢旧帧比 OOM 更可接受）。
        """
        queue: asyncio.Queue = asyncio.Queue(maxsize=_AGENT_WS_OUTPUT_QUEUE_MAX)
        self._agent_ws_output_queues[session_id] = queue
        return queue

    def unsubscribe_agent_ws_output(self, session_id: str) -> None:
        """注销订阅队列（幂等）。"""
        self._agent_ws_output_queues.pop(session_id, None)

    def _dispatch_agent_ws_output(self, message: Dict[str, Any]) -> None:
        """把 child 推送的 AGENT_WS_OUTPUT 投递到对应订阅队列。"""
        payload = message.get("payload") or {}
        session_id = str(payload.get("session_id") or "").strip()
        if not session_id:
            return
        queue = self._agent_ws_output_queues.get(session_id)
        if queue is None:
            logger.debug(
                "[NODE AGENT WS OUTPUT] no subscriber session_id=%s", session_id
            )
            return
        item = {
            "messages": payload.get("messages") or [],
            "closed": bool(payload.get("closed")),
        }
        # 有界队列：满了丢最旧帧，避免慢消费者导致无界内存增长
        while True:
            try:
                queue.put_nowait(item)
                break
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                logger.warning(
                    "[NODE AGENT WS OUTPUT] queue full, dropping oldest session_id=%s",
                    session_id,
                )

    def _dispatch_file_tree_change(self, message: Dict[str, Any]) -> None:
        """把 child 推送的 NODE_FILE_TREE_CHANGE 转成 file_tree_change 广播给前端。

        子节点本地监听到目录变化后回传，master 收到后统一广播，使前端
        无需区分 Agent 跑在哪个节点。
        """
        payload = message.get("payload") or {}
        agent_id = str(payload.get("agent_id") or "").strip()
        dir_path = str(payload.get("dir_path") or "").strip()
        if not agent_id or not dir_path:
            return
        events = payload.get("events") or []
        if not isinstance(events, list):
            return
        if self._router is None:
            logger.warning(
                "[FILE_TREE_WATCH] drop change: router not initialized agent_id=%s dir=%s",
                agent_id,
                dir_path,
            )
            return
        try:
            self._router.publish(
                {
                    "type": "file_tree_change",
                    "payload": {
                        "agent_id": agent_id,
                        "dir_path": dir_path,
                        "events": events,
                    },
                },
                session_id=None,
            )
        except Exception as e:  # noqa: BLE001 - 广播失败不影响节点连接
            logger.warning("[FILE_TREE_WATCH] dispatch change failed: %r", e)

    def _handle_agent_create_request(
        self, message: Dict[str, Any], source_node_id: str
    ) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        try:
            auth_token = os.environ.get("JARVIS_AUTH_TOKEN")
            agent_info = self._agent_manager.create_agent(
                auth_token=auth_token,
                agent_type=str(payload.get("agent_type", "default")),
                working_dir=str(payload.get("working_dir", ".")),
                name=payload.get("name"),
                llm_group=payload.get("llm_group", "default"),
                tool_group=payload.get("tool_group", "default"),
                config_file=payload.get("config_file"),
                task=payload.get("task"),
                additional_args=payload.get("additional_args"),
                worktree=bool(payload.get("worktree", False)),
                node_id=self._node_runtime.local_node_id,
                quick_mode=bool(payload.get("quick_mode", False)),
                restore_session=payload.get("restore_session"),
                no_interaction_mode=bool(payload.get("no_interaction_mode", False)),
                proxy_node=payload.get("proxy_node"),
                owner_id=payload.get("owner_id"),
                access_acl=payload.get("access_acl"),
                system_prompt=payload.get("system_prompt"),
                tool_allow=payload.get("tool_allow"),
                tool_deny=payload.get("tool_deny"),
                rule_allow=payload.get("rule_allow"),
                rule_deny=payload.get("rule_deny"),
            )
            self._node_runtime.agent_route_registry.register(
                AgentRouteInfo(
                    agent_id=agent_info["agent_id"],
                    node_id=agent_info.get("node_id", self._node_runtime.local_node_id),
                    status=agent_info.get("status", "running"),
                    working_dir=agent_info.get("working_dir"),
                    port=agent_info.get("port"),
                )
            )
            return build_node_message(
                AGENT_CREATE_RESPONSE,
                {
                    "success": True,
                    "agent_info": agent_info,
                    "source_node_id": source_node_id,
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_CREATE_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "AGENT_CREATE_FAILED",
                        "message": str(exc),
                    },
                },
                request_id=request_id,
            )

    def _handle_agent_list_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        request_id = message.get("request_id")
        try:
            agents = self._agent_manager.get_agent_list()
            for agent in agents:
                agent["node_id"] = self._node_runtime.local_node_id
            return build_node_message(
                AGENT_LIST_RESPONSE,
                {"success": True, "agents": agents},
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_LIST_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    def _handle_plugin_manage_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """处理插件管理请求（list/install/uninstall/upgrade/serve_frontend）。

        子节点本地调用 jarvis_agent.utils 的插件管理函数，返回结构化 JSON。
        通过 PrettyOutput 的 Sink 机制捕获函数内部输出，一并返回给 master 展示。
        """
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        action = str(payload.get("action") or "")
        try:
            from jarvis.jarvis_agent.utils import (
                install_plugin,
                list_plugins_info,
                uninstall_plugin,
                upgrade_plugin,
            )
            from jarvis.jarvis_utils.output import OutputSink, PrettyOutput

            captured: list[str] = []

            class _CaptureSink(OutputSink):
                def emit(self, event: Any) -> None:  # pragma: no cover - 简单收集
                    if event.text:
                        captured.append(event.text)

            sink = _CaptureSink()
            PrettyOutput.add_sink(sink)
            try:
                if action == "list":
                    plugins = list_plugins_info()
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": True,
                            "action": action,
                            "plugins": plugins,
                            "output": captured,
                        },
                        request_id=request_id,
                    )
                if action == "install":
                    source = str(payload.get("source") or "")
                    force = bool(payload.get("force", False))
                    ok = install_plugin(source, force=force)
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": ok,
                            "action": action,
                            "output": captured,
                        },
                        request_id=request_id,
                    )
                if action == "uninstall":
                    name = str(payload.get("name") or "")
                    ok = uninstall_plugin(name)
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": ok,
                            "action": action,
                            "output": captured,
                        },
                        request_id=request_id,
                    )
                if action == "upgrade":
                    name = str(payload.get("name") or "")
                    ok = upgrade_plugin(name)
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": ok,
                            "action": action,
                            "output": captured,
                        },
                        request_id=request_id,
                    )
                if action == "serve_frontend":
                    name = str(payload.get("name") or "")
                    rel_path = str(payload.get("path") or "")
                    try:
                        content, content_type = self._read_plugin_frontend_file(
                            name, rel_path
                        )
                    except (FileNotFoundError, ValueError) as exc:
                        return build_node_message(
                            PLUGIN_MANAGE_RESPONSE,
                            {
                                "success": False,
                                "action": action,
                                "error": {
                                    "code": "FRONTEND_NOT_FOUND",
                                    "message": str(exc),
                                },
                            },
                            request_id=request_id,
                        )
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": True,
                            "action": action,
                            "content": content,
                            "content_type": content_type,
                        },
                        request_id=request_id,
                    )
                if action == "list_functions":
                    name = str(payload.get("name") or "")
                    api = self._load_plugin_api(name)
                    functions = []
                    if api is not None:
                        whitelist = getattr(api, "PUBLIC_FUNCTIONS", []) or []
                        for fn in whitelist:
                            if callable(getattr(api, fn, None)):
                                functions.append(fn)
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": True,
                            "action": action,
                            "functions": functions,
                        },
                        request_id=request_id,
                    )
                if action == "call_function":
                    name = str(payload.get("name") or "")
                    function = str(payload.get("function") or "")
                    arguments = payload.get("arguments") or {}
                    user_info = payload.get("user_info") or {}
                    api = self._load_plugin_api(name)
                    if api is None:
                        return build_node_message(
                            PLUGIN_MANAGE_RESPONSE,
                            {
                                "success": False,
                                "action": action,
                                "error": {
                                    "code": "FUNCTION_API_NOT_FOUND",
                                    "message": f"插件 {name} 无私有功能层（plugin/api.py）",
                                },
                            },
                            request_id=request_id,
                        )
                    whitelist = getattr(api, "PUBLIC_FUNCTIONS", []) or []
                    if function not in whitelist or not callable(getattr(api, function, None)):
                        return build_node_message(
                            PLUGIN_MANAGE_RESPONSE,
                            {
                                "success": False,
                                "action": action,
                                "error": {
                                    "code": "FUNCTION_NOT_ALLOWED",
                                    "message": f"功能 {function} 不在插件 {name} 白名单内",
                                },
                            },
                            request_id=request_id,
                        )
                    try:
                        call_kwargs = dict(arguments or {})
                        try:
                            import inspect

                            sig = inspect.signature(getattr(api, function))
                            if (
                                "user_info" in sig.parameters
                                and "user_info" not in call_kwargs
                            ):
                                call_kwargs["user_info"] = dict(user_info or {})
                        except (TypeError, ValueError):
                            pass
                        result = getattr(api, function)(**call_kwargs)
                    except TypeError as te:
                        result = {"success": False, "error": f"参数错误: {te}"}
                    except Exception as exc:
                        result = {"success": False, "error": str(exc)}
                    return build_node_message(
                        PLUGIN_MANAGE_RESPONSE,
                        {
                            "success": True,
                            "action": action,
                            "result": result,
                        },
                        request_id=request_id,
                    )
                return build_node_message(
                    PLUGIN_MANAGE_RESPONSE,
                    {
                        "success": False,
                        "action": action,
                        "error": {
                            "code": "INVALID_ACTION",
                            "message": f"unknown action: {action}",
                        },
                    },
                    request_id=request_id,
                )
            finally:
                PrettyOutput.remove_sink(sink)
        except Exception as exc:
            return build_node_message(
                PLUGIN_MANAGE_RESPONSE,
                {
                    "success": False,
                    "action": action,
                    "error": {
                        "code": "PLUGIN_MANAGE_FAILED",
                        "message": str(exc),
                    },
                },
                request_id=request_id,
            )

    def _dispatch_plugin_message(
        self, message: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """分发插件注册的自定义消息类型（message_types 扩展点）。

        若消息类型命中 MessageTypeRegistry 中插件注册的自定义消息类型，则调用
        插件处理函数 ``message_handler(message)`` 并返回其响应；未命中返回 None，
        由调用方按未处理消息处理。

        处理函数运行在 gateway 进程内，异常被捕获并返回错误响应，不阻断连接。
        """
        from jarvis.jarvis_web_gateway.message_types import MessageTypeRegistry
        from jarvis.jarvis_utils.output import PrettyOutput

        message_type = message.get("type")
        if not message_type:
            return None
        registry = MessageTypeRegistry.instance()
        message_type_def = registry.get(message_type)
        if message_type_def is None:
            return None
        request_id = message.get("request_id")
        try:
            result = message_type_def.function(message)
            if result is None:
                return None
            if isinstance(result, dict) and "type" in result:
                return result
            # 插件返回裸 payload，包装为标准响应消息
            return build_node_message(
                message_type, result, request_id=request_id
            )
        except Exception as e:
            PrettyOutput.auto_print(
                f"⚠️ 插件消息类型 {message_type} 处理失败: {e}"
            )
            return build_error_message(
                "PLUGIN_MESSAGE_HANDLER_FAILED",
                f"插件消息类型 {message_type} 处理失败: {e}",
                request_id=request_id,
            )

    @staticmethod
    def _read_plugin_frontend_file(plugin_name: str, rel_path: str) -> tuple[str, str]:
        """读取插件目录下的前端资源文件内容。

        返回 (文件内容, Content-Type)。rel_path 需为相对路径，且必须位于
        插件目录内（防目录穿越）。
        仅允许读取插件 frontend/ 子目录下的文件，或插件根目录下的前端文件
        （.js/.mjs/.css/.svg/.json/.html，兼容历史插件把前端文件放根目录的写法），
        避免普通用户借前端资源接口读取 config.yaml、api.py 等插件内部文件。
        """
        from jarvis.jarvis_utils.config import get_data_dir

        plugin_name = pathlib.Path(plugin_name).name
        # 插件可能位于外部插件目录（data_dir/plugins/）或内置插件目录（builtin/plugins/）
        candidate_dirs = []
        candidate_dirs.append(pathlib.Path(get_data_dir()) / "plugins" / plugin_name)
        try:
            from jarvis.jarvis_utils.template_utils import _get_builtin_dir

            builtin_dir = _get_builtin_dir()
            if builtin_dir is not None:
                candidate_dirs.append(builtin_dir / "plugins" / plugin_name)
        except Exception:
            pass

        safe_rel = str(rel_path or "").lstrip("/")
        root_exts = (".js", ".mjs", ".css", ".svg", ".json", ".html")
        target = None
        for plugin_dir in candidate_dirs:
            plugin_root = plugin_dir.resolve()
            fe_root = (plugin_root / "frontend").resolve()
            # rel_path 可相对插件根目录（如 frontend/icon.svg），也可相对
            # frontend/ 子目录（如 icon.svg）：两种基准都尝试。
            for base in (plugin_root, fe_root):
                candidate = (base / safe_rel).resolve()
                if not str(candidate).startswith(str(plugin_root)):
                    raise ValueError("invalid frontend path")
                # 只允许 frontend/ 子目录下的内容，或插件根目录的前端扩展名文件
                if not str(candidate).startswith(str(fe_root) + os.sep):
                    if (
                        candidate.parent != plugin_root
                        or candidate.suffix not in root_exts
                    ):
                        continue
                if candidate.is_file():
                    target = candidate
                    break
            if target is not None:
                break
        if target is None:
            raise FileNotFoundError(f"frontend file not found: {rel_path}")
        content = target.read_text(encoding="utf-8")
        if target.suffix in (".js", ".mjs"):
            content_type = "application/javascript"
        elif target.suffix == ".css":
            content_type = "text/css"
        elif target.suffix == ".json":
            content_type = "application/json"
        else:
            content_type = "text/plain"
        return content, content_type

    @staticmethod
    def _load_plugin_api(plugin_name: str):
        """加载插件 plugin/api.py 私有功能模块（master 与子节点共用）。

        返回模块对象；插件不存在或没有 plugin/api.py 时返回 None。
        api.py 是插件私有功能层（不暴露给 Agent），供 gateway 前端代理调用。
        """
        import importlib.util
        import sys as _sys
        from jarvis.jarvis_utils.config import get_data_dir

        plugin_name = pathlib.Path(plugin_name).name
        # 插件可能位于外部插件目录（data_dir/plugins/）或内置插件目录（builtin/plugins/）
        candidate_dirs = []
        candidate_dirs.append(pathlib.Path(get_data_dir()) / "plugins" / plugin_name)
        try:
            from jarvis.jarvis_utils.template_utils import _get_builtin_dir

            builtin_dir = _get_builtin_dir()
            if builtin_dir is not None:
                candidate_dirs.append(builtin_dir / "plugins" / plugin_name)
        except Exception:
            pass
        for plugin_dir in candidate_dirs:
            api_path = plugin_dir / "plugin" / "api.py"
            if api_path.is_file():
                spec = importlib.util.spec_from_file_location(
                    f"plugin_api_{plugin_name}", api_path
                )
                if spec is None or spec.loader is None:
                    return None
                module = importlib.util.module_from_spec(spec)
                _sys.modules[f"plugin_api_{plugin_name}"] = module
                spec.loader.exec_module(module)
                return module
        return None

    async def _handle_node_http_proxy_request(
        self,
        websocket: Any,
        message: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """处理节点 HTTP 代理请求。

        如果是流式请求，会通过 WebSocket 多次发送数据块，最后返回 None。
        如果是非流式请求，返回单条响应消息。
        """
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        try:
            if self._node_http_dispatcher is None:
                raise RuntimeError("node http dispatcher is not configured")

            # 检测是否为流式请求
            is_streaming = payload.get("streaming", False)
            if not is_streaming:
                headers = payload.get("headers") or {}
                accept_header = headers.get("accept", "")
                if "text/event-stream" in accept_header:
                    is_streaming = True
                elif not is_streaming and payload.get("body"):
                    try:
                        body_str = payload.get("body")
                        if not body_str:
                            body_json = None
                        else:
                            body_json = json.loads(str(body_str))
                        if (
                            isinstance(body_json, dict)
                            and body_json.get("stream") is True
                        ):
                            is_streaming = True
                    except (json.JSONDecodeError, ValueError):
                        pass

            if is_streaming:
                await self._handle_streaming_http_proxy(websocket, request_id, payload)
                return None
            else:
                result = await self._node_http_dispatcher(
                    method=str(payload.get("method") or "GET"),
                    path=str(payload.get("path") or ""),
                    query=str(payload.get("query") or ""),
                    headers=payload.get("headers") or {},
                    body=str(payload.get("body") or ""),
                    user_info=payload.get("user_info"),
                    trusted_proxy=True,
                )
                return build_node_message(
                    NODE_HTTP_PROXY_RESPONSE,
                    result,
                    request_id=request_id,
                )
        except Exception as exc:
            logger.exception(f"[NODE HTTP PROXY] error: {exc}")
            return build_node_message(
                NODE_HTTP_PROXY_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "NODE_HTTP_PROXY_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_streaming_http_proxy(
        self,
        websocket: Any,
        request_id: Optional[str],
        payload: Dict[str, Any],
    ) -> None:
        """处理流式 HTTP 代理请求，通过 WebSocket 逐块发送响应数据。"""
        target_url = str(payload.get("path") or "")
        if target_url.startswith("http_proxy/"):
            target_url = target_url[len("http_proxy/") :]
        elif target_url.startswith("/http_proxy/"):
            target_url = target_url[len("/http_proxy/") :]

        query = str(payload.get("query") or "")
        if query:
            target_url = f"{target_url}?{query}"

        if not target_url.startswith(("http://", "https://")):
            await websocket.send(
                json.dumps(
                    build_node_message(
                        NODE_HTTP_PROXY_RESPONSE,
                        {
                            "success": False,
                            "error": {
                                "code": "INVALID_URL",
                                "message": "URL must start with http:// or https://",
                            },
                            "done": True,
                        },
                        request_id=request_id,
                    )
                )
            )
            return

        logger.info(
            f"[STREAMING HTTP PROXY] 开始流式代理：target_url={target_url}, request_id={request_id}"
        )
        chunk_count = 0

        proxy_headers = {
            k: str(v)
            for k, v in (payload.get("headers") or {}).items()
            if k.lower() != "host"
        }
        if (
            "accept" not in proxy_headers
            or "text/event-stream" not in proxy_headers.get("accept", "")
        ):
            proxy_headers["accept"] = "text/event-stream"

        body = str(payload.get("body") or "")

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
                async with client.stream(
                    method=str(payload.get("method") or "POST"),
                    url=target_url,
                    headers=proxy_headers,
                    content=body,
                ) as response:
                    async for chunk in response.aiter_text():
                        chunk_count += 1
                        msg = build_node_message(
                            NODE_HTTP_PROXY_RESPONSE,
                            {"chunk": chunk},
                            request_id=request_id,
                        )
                        await websocket.send(json.dumps(msg))

            await websocket.send(
                json.dumps(
                    build_node_message(
                        NODE_HTTP_PROXY_RESPONSE,
                        {"done": True},
                        request_id=request_id,
                    )
                )
            )
        except httpx.TimeoutException:
            await websocket.send(
                json.dumps(
                    build_node_message(
                        NODE_HTTP_PROXY_RESPONSE,
                        {
                            "success": False,
                            "error": {"code": "TIMEOUT", "message": "Request timeout"},
                            "done": True,
                        },
                        request_id=request_id,
                    )
                )
            )
        except httpx.RequestError as e:
            logger.exception(f"[STREAMING HTTP PROXY] Request error: {e}")
            await websocket.send(
                json.dumps(
                    build_node_message(
                        NODE_HTTP_PROXY_RESPONSE,
                        {
                            "success": False,
                            "error": {
                                "code": "REQUEST_ERROR",
                                "message": f"Request failed: {str(e)}",
                            },
                            "done": True,
                        },
                        request_id=request_id,
                    )
                )
            )
        except Exception as e:
            logger.exception(f"[STREAMING HTTP PROXY] Unexpected error: {e}")
            await websocket.send(
                json.dumps(
                    build_node_message(
                        NODE_HTTP_PROXY_RESPONSE,
                        {
                            "success": False,
                            "error": {"code": "INTERNAL_ERROR", "message": str(e)},
                            "done": True,
                        },
                        request_id=request_id,
                    )
                )
            )

    def _handle_agent_stop_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        agent_id = str(payload.get("agent_id") or "").strip()
        try:
            result = self._agent_manager.stop_agent(agent_id)
            return build_node_message(
                AGENT_STOP_RESPONSE,
                {"success": True, "result": result},
                request_id=request_id,
            )
        except KeyError as exc:
            return build_node_message(
                AGENT_STOP_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": str(exc)},
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_STOP_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_STOP_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    def _handle_agent_delete_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        agent_id = str(payload.get("agent_id") or "").strip()
        try:
            result = self._agent_manager.delete_agent(agent_id)
            return build_node_message(
                AGENT_DELETE_RESPONSE,
                {"success": True, "result": result},
                request_id=request_id,
            )
        except KeyError as exc:
            return build_node_message(
                AGENT_DELETE_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": str(exc)},
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_DELETE_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_DELETE_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    def _handle_agent_regenerate_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理 Agent 无损重生请求（保存会话→删除→重建）。

        重生后 agent_id 不变，仅 port 可能变化；由网关侧完成整个流程，
        使 Agent 能够无损重生自己而不中断流程。
        """
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        agent_id = str(payload.get("agent_id") or "").strip()
        try:
            result = self._agent_manager.regenerate_agent(agent_id)
            return build_node_message(
                AGENT_REGENERATE_RESPONSE,
                {"success": True, "result": result},
                request_id=request_id,
            )
        except KeyError as exc:
            return build_node_message(
                AGENT_REGENERATE_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": str(exc)},
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_REGENERATE_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_REGENERATE_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    def _handle_agent_fork_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理 Agent 分叉（fork）请求：保存会话后按原配置新建 Agent，原 Agent 不退出。"""
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        agent_id = str(payload.get("agent_id") or "").strip()
        name = payload.get("name")
        try:
            result = self._agent_manager.fork_agent(
                agent_id, name=name if isinstance(name, str) and name else None
            )
            return build_node_message(
                AGENT_FORK_RESPONSE,
                {"success": True, "result": result},
                request_id=request_id,
            )
        except KeyError as exc:
            return build_node_message(
                AGENT_FORK_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_NOT_FOUND", "message": str(exc)},
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_FORK_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "AGENT_FORK_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_agent_http_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        try:
            from starlette.requests import Request as StarletteRequest

            scope = {
                "type": "http",
                "method": payload.get("method", "GET"),
                "path": "/" + str(payload.get("path") or "").lstrip("/"),
                "query_string": str(payload.get("query") or "").encode("utf-8"),
                "headers": [
                    (str(k).lower().encode("utf-8"), str(v).encode("utf-8"))
                    for k, v in (payload.get("headers") or {}).items()
                ],
                "client": ("127.0.0.1", 0),
                "server": ("127.0.0.1", 0),
                "scheme": "http",
            }
            body = str(payload.get("body") or "").encode("utf-8")

            async def receive() -> Dict[str, Any]:
                return {"type": "http.request", "body": body, "more_body": False}

            request = StarletteRequest(scope, receive)
            response = await self._agent_proxy_manager.proxy_http_request(
                request,
                str(payload.get("agent_id") or ""),
                str(payload.get("path") or ""),
            )
            response_body = (
                response.body.decode("utf-8", errors="replace") if response.body else ""
            )
            headers = {k: v for k, v in response.headers.items()}
            return build_node_message(
                AGENT_HTTP_RESPONSE,
                {
                    "success": True,
                    "status_code": response.status_code,
                    "headers": headers,
                    "body": response_body,
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_HTTP_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "HTTP_PROXY_FAILED",
                        "message": str(exc),
                    },
                },
                request_id=request_id,
            )

    async def _handle_agent_ws_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        try:
            agent_id = str(payload.get("agent_id") or "")
            ws_path = str(payload.get("path") or "ws")
            port = await self._agent_proxy_manager.get_agent_port(agent_id)
            agent_url = f"ws://127.0.0.1:{port}/ws"
            auth_token = os.environ.get("JARVIS_AUTH_TOKEN")
            subprotocols: list[str] = ["jarvis-ws"]
            if auth_token:
                subprotocols.append(f"jarvis-token.{auth_token}")
            async with websockets.connect(
                agent_url,
                close_timeout=30,
                proxy=None,
                subprotocols=subprotocols,  # ty: ignore[invalid-argument-type]
            ) as agent_ws:
                for item in payload.get("messages") or []:
                    await agent_ws.send(str(item))
                collected: list[str] = []
                while True:
                    try:
                        reply = await asyncio.wait_for(agent_ws.recv(), timeout=0.5)
                        collected.append(
                            reply if isinstance(reply, str) else reply.decode()
                        )
                    except asyncio.TimeoutError:
                        break
            return build_node_message(
                AGENT_WS_RESPONSE,
                {
                    "success": True,
                    "messages": collected,
                    "path": ws_path,
                },
                request_id=request_id,
            )
        except Exception as exc:
            return build_node_message(
                AGENT_WS_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "WS_PROXY_FAILED",
                        "message": str(exc),
                    },
                },
                request_id=request_id,
            )


    # ------------------------------------------------------------------
    # 推送式 Agent WS 输出（child 侧推送泵）
    # ------------------------------------------------------------------
    def _start_agent_ws_pump(self, session_id: str, agent_ws: Any) -> None:
        """为 agent WS 会话启动推送泵：持续读 agent_ws 并主动推给 master。

        替代 master 侧的 AGENT_WS_RECV 轮询。轮询模式下消息进 agent_ws 后
        最多要等一个轮询周期（1s）才被取走，是远端 WS 延迟的主要来源；
        推送模式下延迟降到网络 RTT 级别。

        注意：agent_ws 是单消费者语义，本 pump 是该会话唯一的 recv 调用方；
        _handle_agent_ws_recv_request 在推送可用时不再直接 recv。
        """
        self._stop_agent_ws_pump(session_id)

        async def _pump() -> None:
            cancelled = False
            try:
                async for raw in agent_ws:
                    text = (
                        raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
                    )
                    await self._send_agent_ws_output(session_id, [text], closed=False)
            except asyncio.CancelledError:
                cancelled = True
                raise
            except Exception as exc:
                logger.info(
                    "[NODE AGENT WS PUMP] session=%s ended: %s", session_id, exc
                )
            finally:
                self._agent_ws_pumps.pop(session_id, None)
                # 主动取消（close 流程 / 连接断开）由调用方负责通知 master，
                # 这里不再发 closed，避免与 close 流程重复或在取消态下再次 await。
                if not cancelled:
                    self._agent_ws_sessions.pop(session_id, None)
                    try:
                        await self._send_agent_ws_output(session_id, [], closed=True)
                    except Exception as e:
                        logger.debug(
                            "[NODE AGENT WS PUMP] failed to send closed: session=%s error=%s",
                            session_id,
                            e,
                        )

        self._agent_ws_pumps[session_id] = asyncio.create_task(_pump())
        self._agent_ws_pump_owners[session_id] = self._current_connection_id

    def _stop_agent_ws_pump(self, session_id: str) -> None:
        """停止并清理指定会话的推送泵（幂等）。"""
        self._agent_ws_pump_owners.pop(session_id, None)
        task = self._agent_ws_pumps.pop(session_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _stop_all_agent_ws_pumps(self, connection_id: Optional[str] = None) -> None:
        """停止并清理推送泵（连接断开时调用，避免任务泄漏）。

        connection_id 非空时只清理属于该连接的泵：child 重连期间旧连接的
        finally 可能在新连接建好之后才执行，若无差别清空会把新连接上刚启动
        的泵一起杀掉，导致远端 Agent 再次完全不通（历史事故）。
        """
        for session_id in list(self._agent_ws_pumps.keys()):
            if connection_id is not None and self._agent_ws_pump_owners.get(
                session_id
            ) != connection_id:
                continue
            self._stop_agent_ws_pump(session_id)
            self._agent_ws_sessions.pop(session_id, None)
        if connection_id is None:
            self._agent_ws_sessions.clear()

    async def _send_agent_ws_output(
        self, session_id: str, messages: List[str], closed: bool
    ) -> None:
        """把 agent WS 输出推给 master（仅 child 侧，需已注入连接获取器）。"""
        provider = self._child_connection_provider
        if provider is None:
            return
        ws = provider()
        if ws is None:
            return
        await ws.send(
            json.dumps(
                build_node_message(
                    AGENT_WS_OUTPUT,
                    {
                        "session_id": session_id,
                        "messages": messages,
                        "closed": closed,
                    },
                )
            )
        )

    # ------------------------------------------------------------------
    # 文件树实时同步：child 侧本地监听 + 回传 master
    # ------------------------------------------------------------------
    def _get_file_tree_watch_manager(self) -> Any:
        """惰性创建 child 侧的文件树监听管理器。

        watchdog 只能监听本机文件系统，因此子节点上的目录必须由子节点进程
        自己监听，再把变化经 NODE_FILE_TREE_CHANGE 回传 master。
        回调在 watchdog/定时器线程中触发，需切回事件循环再发送。
        """
        manager = getattr(self, "_file_tree_watch_manager", None)
        if manager is not None:
            return manager
        from jarvis.jarvis_web_gateway.file_tree_watcher import (
            FileTreeWatchManager,
        )

        def _on_change(agent_id: str, dir_path: str, events: List[Dict[str, Any]]) -> None:
            self._schedule_file_tree_change_push(agent_id, dir_path, events)

        manager = FileTreeWatchManager(on_change=_on_change)
        self._file_tree_watch_manager = manager
        return manager

    def _resolve_child_ws(self) -> Optional[Any]:
        """取 child 侧当前到 master 的连接（provider 优先，其次显式引用）。

        provider 由 ChildNodeClient 注入且每次调用才读取其 _ws，正常情况下
        一定可用；显式引用 _child_ws 作为兜底，避免 provider 缺失时目录变化
        被静默丢弃。
        """
        provider = self._child_connection_provider
        if provider is not None:
            try:
                ws = provider()
            except Exception as e:  # noqa: BLE001 - 取连接失败按无连接处理
                logger.debug("[FILE_TREE_WATCH] child ws provider failed: %r", e)
                ws = None
            if ws is not None:
                return ws
        return self._child_ws

    def _schedule_file_tree_change_push(
        self, agent_id: str, dir_path: str, events: List[Dict[str, Any]]
    ) -> None:
        """把目录变化调度到事件循环线程发送给 master。

        回调来自 watchdog/防抖定时器线程，不能直接 await，因此用
        run_coroutine_threadsafe 切回本进程事件循环。
        """
        loop = getattr(self, "_event_loop", None)
        coro = self._send_file_tree_change(agent_id, dir_path, events)
        if loop is None or loop.is_closed():
            # 无事件循环引用时退化为直接关闭协程，避免 "never awaited" 警告
            coro.close()
            return
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception as e:  # noqa: BLE001 - 推送失败不影响监听
            coro.close()
            logger.warning("[FILE_TREE_WATCH] schedule push failed: %r", e)

    async def _send_file_tree_change(
        self, agent_id: str, dir_path: str, events: List[Dict[str, Any]]
    ) -> None:
        """把目录变化推给 master（仅 child 侧）。"""
        ws = self._resolve_child_ws()
        if ws is None:
            return
        try:
            await ws.send(
                json.dumps(
                    build_node_message(
                        NODE_FILE_TREE_CHANGE,
                        {
                            "agent_id": agent_id,
                            "dir_path": dir_path,
                            "events": events,
                        },
                    )
                )
            )
        except Exception as e:  # noqa: BLE001 - 连接抖动不影响监听
            logger.warning("[FILE_TREE_WATCH] push change failed: %r", e)

    async def _handle_file_tree_watch_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理 master 下发的目录监听注册/注销（child 侧）。

        Args:
            message: node 协议消息，payload 含
                {"action": "watch"|"unwatch", "agent_id": str, "dir_path": str}

        Returns:
            NODE_FILE_TREE_WATCH_RESPONSE 消息体。
        """
        request_id = message.get("request_id")
        payload = message.get("payload") or {}
        action = str(payload.get("action") or "watch").strip().lower()
        agent_id = str(payload.get("agent_id") or "").strip()
        dir_path = str(payload.get("dir_path") or "").strip()

        def _resp(success: bool, watching: bool, error: Optional[str] = None) -> Dict[str, Any]:
            return build_node_message(
                NODE_FILE_TREE_WATCH_RESPONSE,
                {"success": success, "watching": watching, "error": error},
                request_id=request_id,
            )

        if action not in ("watch", "unwatch"):
            return _resp(False, False, "INVALID_ACTION")
        if not agent_id or not dir_path:
            return _resp(False, False, "INVALID_PARAMS")
        try:
            manager = self._get_file_tree_watch_manager()
            if action == "watch":
                ok = manager.watch(agent_id, dir_path)
                return _resp(True, bool(ok))
            manager.unwatch(agent_id, dir_path)
            return _resp(True, False)
        except Exception as e:  # noqa: BLE001 - 降级，不影响手动刷新
            logger.warning("[FILE_TREE_WATCH] child handle failed: %r", e)
            return _resp(False, False, "INTERNAL_ERROR")

    async def _replay_file_tree_watches(self, node_id: str) -> None:
        """child 上线/重连后重放该节点上前端已订阅的目录监听。

        child 断线时其进程内监听会被清理，若不重放，前端必须重新展开目录才能
        恢复实时刷新。订阅表由 master 侧 `_record_file_tree_subscription` 维护。

        降级：重放失败（节点刚连上还不稳定、目录已删除等）只记日志，不影响
        节点连接本身；前端仍可手动刷新。
        """
        subscriptions = getattr(self, "_file_tree_watch_subscriptions", None)
        if not subscriptions:
            return
        pending = list(subscriptions.get(node_id) or ())
        if not pending:
            return
        replayed = 0
        for agent_id, dir_path in pending:
            try:
                response = await self.send_request_to_node(
                    node_id,
                    NODE_FILE_TREE_WATCH_REQUEST,
                    {"action": "watch", "agent_id": agent_id, "dir_path": dir_path},
                    timeout=10.0,
                )
                payload = (response or {}).get("payload") or {}
                if payload.get("success") and payload.get("watching"):
                    replayed += 1
                else:
                    logger.info(
                        "[FILE_TREE_WATCH] replay skipped node=%s agent=%s dir=%s -> %s",
                        node_id,
                        agent_id,
                        dir_path,
                        payload,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 重放失败不影响连接
                logger.warning(
                    "[FILE_TREE_WATCH] replay failed node=%s agent=%s dir=%s error=%s",
                    node_id,
                    agent_id,
                    dir_path,
                    exc,
                )
        logger.info(
            "[FILE_TREE_WATCH] replayed watches on connect node_id=%s replayed=%s total=%s",
            node_id,
            replayed,
            len(pending),
        )

    def _cleanup_file_tree_watches(self) -> None:
        """master 断线时清理本节点全部文件树监听，避免句柄泄漏。"""
        manager = getattr(self, "_file_tree_watch_manager", None)
        if manager is None:
            return
        try:
            manager.shutdown()
        except Exception as e:  # noqa: BLE001 - 退出路径不抛异常
            logger.debug("[FILE_TREE_WATCH] child cleanup ignored: %r", e)
        self._file_tree_watch_manager = None

    async def _handle_agent_ws_open_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        session_id = str(payload.get("session_id") or "").strip()
        agent_id = str(payload.get("agent_id") or "").strip()
        logger.info(
            "[NODE AGENT WS OPEN] request_id=%s agent_id=%s session_id=%s",
            request_id,
            agent_id,
            session_id,
        )
        try:
            if not session_id:
                raise ValueError("session_id is required")
            if not agent_id:
                raise ValueError("agent_id is required")
            port = await self._agent_proxy_manager.get_agent_port(agent_id)
            agent_url = f"ws://127.0.0.1:{port}/ws"
            auth_token = os.environ.get("JARVIS_AUTH_TOKEN")
            subprotocols: list[str] = ["jarvis-ws"]
            if auth_token:
                subprotocols.append(f"jarvis-token.{auth_token}")
            logger.info(
                "[NODE AGENT WS OPEN] connecting agent_id=%s session_id=%s agent_url=%s subprotocol_count=%s",
                agent_id,
                session_id,
                agent_url,
                len(subprotocols),
            )
            agent_ws = await websockets.connect(
                agent_url,
                close_timeout=30,
                proxy=None,
                subprotocols=subprotocols,  # ty: ignore[invalid-argument-type]
            )
            self._agent_ws_sessions[session_id] = agent_ws
            # 启动推送泵：持续读取 agent_ws 并把消息主动推给 master，
            # 替代 master 侧的 AGENT_WS_RECV 轮询（轮询间隔 1s 是 WS 延迟的主要来源）。
            self._start_agent_ws_pump(session_id, agent_ws)
            logger.info(
                "[NODE AGENT WS OPEN] success agent_id=%s session_id=%s",
                agent_id,
                session_id,
            )
            return build_node_message(
                AGENT_WS_OPEN_RESPONSE,
                {"success": True, "session_id": session_id},
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE AGENT WS OPEN] failed request_id=%s agent_id=%s session_id=%s error=%s",
                request_id,
                agent_id,
                session_id,
                exc,
            )
            return build_node_message(
                AGENT_WS_OPEN_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "WS_OPEN_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_agent_ws_send_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        session_id = str(payload.get("session_id") or "").strip()
        logger.info(
            "[NODE AGENT WS SEND] request_id=%s session_id=%s message_count=%s",
            request_id,
            session_id,
            len(payload.get("messages") or []),
        )
        try:
            # 心跳拦截：如果消息是 ping，直接回复 pong，不转发给 Agent
            messages = payload.get("messages") or []
            if len(messages) == 1:
                try:
                    msg_data = (
                        json.loads(messages[0])
                        if isinstance(messages[0], str)
                        else messages[0]
                    )
                    if isinstance(msg_data, dict) and msg_data.get("type") == "ping":
                        logger.debug("[HEARTBEAT] Ping received, sending pong directly")
                        return build_node_message(
                            AGENT_WS_SEND_RESPONSE,
                            {"success": True, "session_id": session_id, "pong": True},
                            request_id=request_id,
                        )
                except (json.JSONDecodeError, TypeError):
                    pass  # 非 JSON 消息，继续正常转发

            agent_ws = self._agent_ws_sessions.get(session_id)
            if agent_ws is None:
                raise RuntimeError(f"ws session not found: {session_id}")
            # 清理已关闭的会话
            if agent_ws.state != State.OPEN:
                self._agent_ws_sessions.pop(session_id, None)
                raise RuntimeError(f"ws session already closed: {session_id}")
            for item in messages:
                await agent_ws.send(str(item))
            return build_node_message(
                AGENT_WS_SEND_RESPONSE,
                {"success": True, "session_id": session_id},
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE AGENT WS SEND] failed request_id=%s session_id=%s error=%s",
                request_id,
                session_id,
                exc,
            )
            return build_node_message(
                AGENT_WS_SEND_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "WS_SEND_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_agent_ws_recv_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        session_id = str(payload.get("session_id") or "").strip()
        timeout = float(payload.get("timeout") or 0.5)
        try:
            agent_ws = self._agent_ws_sessions.get(session_id)
            if agent_ws is None:
                raise RuntimeError(f"ws session not found: {session_id}")
            # 推送模式：该会话的 agent_ws 由推送泵独占消费，RECV 不再抢占。
            # 返回空消息列表 + push_mode=True，master 侧收到 AGENT_WS_OUTPUT
            # 推送后即会停止轮询；避免并发 recv 抛 RuntimeError 或抢走消息乱序。
            if session_id in self._agent_ws_pumps:
                return build_node_message(
                    AGENT_WS_RECV_RESPONSE,
                    {
                        "success": True,
                        "session_id": session_id,
                        "messages": [],
                        "push_mode": True,
                    },
                    request_id=request_id,
                )
            # 清理已关闭的会话
            if agent_ws.state != State.OPEN:
                self._agent_ws_sessions.pop(session_id, None)
                raise RuntimeError(f"ws session already closed: {session_id}")
            messages: list[str] = []
            while True:
                try:
                    reply = await asyncio.wait_for(agent_ws.recv(), timeout=timeout)
                    messages.append(reply if isinstance(reply, str) else reply.decode())
                    timeout = 0.05
                except asyncio.TimeoutError:
                    break
            logger.info(
                "[NODE AGENT WS RECV] request_id=%s session_id=%s message_count=%s",
                request_id,
                session_id,
                len(messages),
            )
            return build_node_message(
                AGENT_WS_RECV_RESPONSE,
                {"success": True, "session_id": session_id, "messages": messages},
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE AGENT WS RECV] failed request_id=%s session_id=%s error=%s",
                request_id,
                session_id,
                exc,
            )
            return build_node_message(
                AGENT_WS_RECV_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "WS_RECV_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_agent_ws_close_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        session_id = str(payload.get("session_id") or "").strip()
        logger.info(
            "[NODE AGENT WS CLOSE] request_id=%s session_id=%s",
            request_id,
            session_id,
        )
        agent_ws = self._agent_ws_sessions.pop(session_id, None)
        # 先停推送泵，避免它与 close 竞争 recv / 重复发 closed 通知
        self._stop_agent_ws_pump(session_id)
        try:
            if agent_ws is not None:
                await agent_ws.close()
            return build_node_message(
                AGENT_WS_CLOSE_RESPONSE,
                {"success": True, "session_id": session_id},
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE AGENT WS CLOSE] failed request_id=%s session_id=%s error=%s",
                request_id,
                session_id,
                exc,
            )
            return build_node_message(
                AGENT_WS_CLOSE_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "WS_CLOSE_FAILED", "message": str(exc)},
                },
                request_id=request_id,
            )

    def _handle_parse_orchestration_request(
        self, raw_path: str, request_id: Optional[str]
    ) -> Dict[str, Any]:
        """读取并解析编排 YAML 文件（child 端），返回 agents 列表。"""
        try:
            if not raw_path or raw_path == "~":
                target_path = pathlib.Path.home()
            else:
                target_path = pathlib.Path(raw_path).expanduser()
            target_path = target_path.resolve()

            if not target_path.exists():
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "NOT_FOUND",
                            "message": f"File does not exist: {raw_path}",
                        },
                    },
                    request_id=request_id,
                )
            if not target_path.is_file():
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "NOT_A_FILE",
                            "message": f"Path is not a file: {raw_path}",
                        },
                    },
                    request_id=request_id,
                )

            max_size = 5 * 1024 * 1024
            if target_path.stat().st_size > max_size:
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "FILE_TOO_LARGE",
                            "message": f"File exceeds {max_size} bytes",
                        },
                    },
                    request_id=request_id,
                )

            try:
                from jarvis.jarvis_tools.orchestration_loader import load_orchestration

                config = load_orchestration(target_path)
            except Exception as e:  # pylint: disable=broad-except
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "ORCHESTRATION_PARSE_ERROR",
                            "message": f"Invalid orchestration file: {e}",
                        },
                    },
                    request_id=request_id,
                )

            if not isinstance(config, dict):
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "INVALID_ORCHESTRATION",
                            "message": "Orchestration file must be a mapping",
                        },
                    },
                    request_id=request_id,
                )

            agents = config.get("agents")
            if agents is None:
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "INVALID_ORCHESTRATION",
                            "message": "Missing 'agents' field in orchestration file",
                        },
                    },
                    request_id=request_id,
                )
            if not isinstance(agents, list):
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "INVALID_ORCHESTRATION",
                            "message": "'agents' field must be a list",
                        },
                    },
                    request_id=request_id,
                )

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
                    default_on_error = str(config.get("default_on_error") or "abort").strip()
                    dag = PipelineRunnerTool()._build_dag(flow, agents_by_name, default_on_error)
                    if dag.get("success"):
                        nodes = dag.get("nodes", [])
                except Exception:  # pylint: disable=broad-except
                    logger.exception("[ORCHESTRATION] build dag for preview failed")
                    nodes = []

            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "path": str(target_path),
                        "agents": agents,
                        "has_flow": has_flow,
                        "nodes": nodes,
                    },
                },
                request_id=request_id,
            )
        except PermissionError:
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied",
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.exception(
                "[NODE] parse orchestration failed path=%s error=%r", raw_path, exc
            )
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "INTERNAL_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

    def _handle_run_orchestration_request(
        self, payload: Dict[str, Any], request_id: Optional[str]
    ) -> Dict[str, Any]:
        """在子节点上运行编排流水线（child 端）。

        直接调用内置工具 PipelineRunnerTool（与 Agent 调用同一路径），因
        execute 阻塞，放入后台线程执行并立即返回；真正的 pipeline_id 由
        execute 内部生成并随 pipeline_start 事件广播。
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
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": (
                            "orchestration_file or orchestration_content is required"
                        ),
                    },
                },
                request_id=request_id,
            )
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
        except Exception as exc:
            logger.exception(
                "[NODE] prepare run orchestration failed error=%r", exc
            )
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "INTERNAL_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

        def _run() -> None:
            try:
                result = tool.execute(args)
                if isinstance(result, dict) and not result.get("success", True):
                    logger.warning(
                        "[NODE] pipeline run finished with error: %r",
                        result.get("error"),
                    )
            except Exception as exc:  # pylint: disable=broad-except
                logger.exception("[NODE] pipeline run failed error=%r", exc)

        threading.Thread(
            target=_run,
            name="pipeline-run",
            daemon=True,
        ).start()
        return build_node_message(
            DIRECTORY_LIST_RESPONSE,
            {"success": True, "data": {"started": True}},
            request_id=request_id,
        )

    def _handle_directory_list_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        raw_path = str(payload.get("path") or "").strip()
        if payload.get("parse_orchestration"):
            return self._handle_parse_orchestration_request(raw_path, request_id)
        # 编排流水线运行请求复用本消息类型：直接调用 pipeline_runner 工具
        if payload.get("run_orchestration"):
            return self._handle_run_orchestration_request(payload, request_id)
        logger.info(
            "[NODE] _handle_directory_list_request path=%s request_id=%s",
            raw_path,
            request_id,
        )
        try:
            if not raw_path or raw_path == "~":
                target_path = pathlib.Path.home()
            else:
                target_path = pathlib.Path(raw_path).expanduser()

            target_path = target_path.resolve()

            if not target_path.exists():
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "NOT_FOUND",
                            "message": f"Path does not exist: {raw_path}",
                        },
                    },
                    request_id=request_id,
                )

            if not target_path.is_dir():
                return build_node_message(
                    DIRECTORY_LIST_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "NOT_A_DIRECTORY",
                            "message": f"Path is not a directory: {raw_path}",
                        },
                    },
                    request_id=request_id,
                )

            parent_path = None
            if target_path.parent != target_path:
                parent_path = str(target_path.parent)

            items = []
            try:
                for entry in target_path.iterdir():
                    if not entry.name.startswith("."):
                        entry_type = "directory" if entry.is_dir() else "file"
                        items.append(
                            {
                                "name": entry.name,
                                "path": str(entry),
                                "type": entry_type,
                            }
                        )
                items.sort(key=lambda item: (item["type"] != "directory", item["name"]))
            except PermissionError:
                pass

            logger.info(
                "[NODE] directory list success path=%s resolved=%s item_count=%s request_id=%s",
                raw_path,
                target_path,
                len(items),
                request_id,
            )
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "current_path": str(target_path),
                        "parent_path": parent_path,
                        "items": items,
                    },
                },
                request_id=request_id,
            )
        except PermissionError:
            logger.warning(
                "[NODE] directory list permission denied path=%s request_id=%s",
                raw_path,
                request_id,
            )
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "Permission denied",
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.exception(
                "[NODE] directory list failed path=%s request_id=%s error=%r",
                raw_path,
                request_id,
                exc,
            )
            return build_node_message(
                DIRECTORY_LIST_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "DIRECTORY_LIST_FAILED",
                        "message": str(exc),
                    },
                },
                request_id=request_id,
            )

    async def _handle_config_sync_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理配置同步请求（child 端）。"""
        request_id = message.get("request_id")
        payload = message.get("payload") or {}
        config_sections = payload.get("config_sections", [])
        config_data = payload.get("config_data", {})

        logger.info(
            "[NODE CONFIG SYNC] child handling config sync request_id=%s sections=%s",
            request_id,
            config_sections,
        )

        config_file = None
        backup_file = None
        try:
            # 获取配置文件路径
            config_file = pathlib.Path.home() / ".jarvis" / "config.yaml"

            # 备份原配置文件
            backup_file = config_file.with_suffix(".yaml.bak")
            if config_file.exists():
                shutil.copy2(config_file, backup_file)
                logger.info("[NODE CONFIG SYNC] backed up config to %s", backup_file)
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
                    logger.info("[NODE CONFIG SYNC] updated section: %s", section)

            # 保存配置
            config_file.parent.mkdir(parents=True, exist_ok=True)
            with open(config_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(
                    updated_config, f, allow_unicode=True, default_flow_style=False
                )

            logger.info(
                "[NODE CONFIG SYNC] child config sync completed request_id=%s",
                request_id,
            )
            return build_node_message(
                CONFIG_SYNC_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "message": "配置同步成功",
                        "backup_file": str(backup_file),
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE CONFIG SYNC] child config sync failed request_id=%s error=%s",
                request_id,
                exc,
            )
            # 尝试恢复备份
            try:
                if (
                    backup_file is not None
                    and config_file is not None
                    and backup_file.exists()
                ):
                    shutil.copy2(backup_file, config_file)
                    logger.info("[NODE CONFIG SYNC] restored config from backup")
            except Exception as restore_exc:
                logger.error(
                    "[NODE CONFIG SYNC] failed to restore backup: %s", restore_exc
                )

            return build_node_message(
                CONFIG_SYNC_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "CONFIG_SYNC_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_config_get_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理配置获取请求（child 端）。"""
        request_id = message.get("request_id")
        payload = message.get("payload") or {}
        config_sections = payload.get("config_sections", [])

        logger.info(
            "[NODE CONFIG GET] child handling config get request_id=%s sections=%s",
            request_id,
            config_sections,
        )

        try:
            # 获取配置文件路径
            config_file = pathlib.Path.home() / ".jarvis" / "config.yaml"

            # 读取配置
            config_data: Dict[str, Any] = {}
            if config_file.exists():
                with open(config_file, "r", encoding="utf-8") as f:
                    config_data = yaml.safe_load(f) or {}

            # 如果指定了sections，则只返回指定的sections
            if config_sections:
                filtered_data = {}
                for section in config_sections:
                    if section in config_data:
                        filtered_data[section] = config_data[section]
                config_data = filtered_data

            logger.info(
                "[NODE CONFIG GET] child config get completed request_id=%s",
                request_id,
            )
            return build_node_message(
                CONFIG_GET_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "config_data": config_data,
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE CONFIG GET] child config get failed request_id=%s error=%s",
                request_id,
                exc,
            )
            return build_node_message(
                CONFIG_GET_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "CONFIG_GET_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_config_set_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理配置设置请求（child 端）。"""
        request_id = message.get("request_id")
        payload = message.get("payload") or {}
        config_data = payload.get("config_data", {})

        logger.info(
            "[NODE CONFIG SET] child handling config set request_id=%s",
            request_id,
        )

        config_file = None
        backup_file = None
        try:
            # 获取配置文件路径
            config_file = pathlib.Path.home() / ".jarvis" / "config.yaml"

            # 备份原配置文件
            backup_file = config_file.with_suffix(".yaml.bak")
            if config_file.exists():
                shutil.copy2(config_file, backup_file)
                logger.info("[NODE CONFIG SET] backed up config to %s", backup_file)
            # 读取现有配置
            existing_config: Dict[str, Any] = {}
            if config_file.exists():
                with open(config_file, "r", encoding="utf-8") as f:
                    existing_config = yaml.safe_load(f) or {}

            # 更新配置
            updated_config = existing_config.copy()
            updated_config.update(config_data)

            # 保存配置
            config_file.parent.mkdir(parents=True, exist_ok=True)
            with open(config_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(
                    updated_config, f, allow_unicode=True, default_flow_style=False
                )

            logger.info(
                "[NODE CONFIG SET] child config set completed request_id=%s",
                request_id,
            )
            # 热重载子节点进程内存配置，使新配置免重启生效
            # （平台实例每次调用时按全局配置现建，重载即生效）。
            reload_ok, reload_error = True, None
            try:
                from jarvis.jarvis_utils.utils import load_config

                load_config()
            except SystemExit as reload_exc:
                reload_ok = False
                reload_error = (
                    f"配置加载失败（进程退出码 {reload_exc}），请检查配置文件格式"
                )
            except Exception as reload_exc:
                reload_ok = False
                reload_error = str(reload_exc)
                logger.error(
                    "[NODE CONFIG SET] child config reload failed: %s",
                    reload_exc,
                    exc_info=True,
                )
            return build_node_message(
                CONFIG_SET_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "message": "配置设置成功",
                        "backup_file": str(backup_file),
                        "config_reloaded": reload_ok,
                        "reload_error": reload_error,
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE CONFIG SET] child config set failed request_id=%s error=%s",
                request_id,
                exc,
            )
            # 尝试恢复备份
            try:
                if (
                    backup_file is not None
                    and config_file is not None
                    and backup_file.exists()
                ):
                    shutil.copy2(backup_file, config_file)
                    logger.info("[NODE CONFIG SET] restored config from backup")
            except Exception as restore_exc:
                logger.error(
                    "[NODE CONFIG SET] failed to restore backup: %s", restore_exc
                )

            return build_node_message(
                CONFIG_SET_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "CONFIG_SET_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )


class NodeTerminalOutputProxy:
    """代理 Publisher，将 child 端终端输出通过 NODE_TERMINAL_OUTPUT 推送给 master。

    TerminalSession._publish_output 在同步线程中调用 publish()，
    因此需要用 asyncio.run_coroutine_threadsafe 桥接到事件循环。
    """

    def __init__(self, ws: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._ws = ws
        self._loop = loop

    def publish(self, message: Any, session_id: str = "default") -> None:
        """将终端输出消息通过 NODE_TERMINAL_OUTPUT 发送给 master。"""
        try:
            output_msg = json.dumps(
                build_node_message(
                    NODE_TERMINAL_OUTPUT,
                    {
                        "session_id": session_id,
                        "message": message,
                    },
                )
            )
            future = asyncio.run_coroutine_threadsafe(
                self._ws.send(output_msg), self._loop
            )
            future.result(timeout=5)
        except Exception as e:
            logger.warning("[NODE TERMINAL PROXY] failed to send output: %s", e)


class ChildNodeClient:
    def __init__(
        self,
        node_runtime: NodeRuntime,
        agent_manager: AgentManager,
        agent_proxy_manager: Any,
        node_connection_manager: NodeConnectionManager,
    ) -> None:
        self._node_runtime = node_runtime
        self._agent_manager = agent_manager
        self._agent_proxy_manager = agent_proxy_manager
        self._node_connection_manager = node_connection_manager
        self._ws: Optional[Any] = None
        self._task: Optional[asyncio.Task] = None
        # 当前 child->master 连接 id（每次 _connect_once 重新生成）
        self._connection_id: Optional[str] = None
        # 把「当前 child->master 连接」显式提供给 NodeConnectionManager，
        # 供其推送泵发送 AGENT_WS_OUTPUT。_ws 属于本类，不能靠隐式属性查找。
        node_connection_manager.set_child_connection_provider(lambda: self._ws)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception as e:
                save_exception(
                    e, module="jarvis_web_gateway.node_manager", function="start"
                )
                pass
            self._ws = None
            self._node_connection_manager.set_child_websocket(None)

    async def _run(self) -> None:
        config = self._node_runtime.config
        if not config.master_url:
            self._node_runtime.token_sync_state.mark_failed("master_url is missing")
            self._node_runtime.mark_degraded()
            return

        master_url = config.master_url.rstrip("/")
        if master_url.startswith("https://"):
            ws_url = "wss://" + master_url[len("https://") :]
        elif master_url.startswith("http://"):
            ws_url = "ws://" + master_url[len("http://") :]
        else:
            ws_url = master_url
        ws_url = ws_url.rstrip("/") + "/ws/node"

        while True:
            try:
                await self._connect_once(ws_url)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("[NODE] child node connection failed: %s", exc)
                self._node_runtime.token_sync_state.mark_failed(
                    str(exc), source_node_id="master"
                )
                self._node_runtime.mark_degraded()
            finally:
                if self._ws is not None:
                    try:
                        await self._ws.close()
                    except Exception as e:
                        save_exception(
                            e,
                            module="jarvis_web_gateway.node_manager",
                            function="start",
                        )
                        pass
                    self._ws = None
                    self._node_connection_manager.set_child_websocket(None)
                # 连接断开：只清理本连接的 agent WS 推送泵，避免后台任务泄漏
                # 且不误杀重连后新连接上已启动的泵
                self._node_connection_manager._stop_all_agent_ws_pumps(
                    self._connection_id
                )
                # 断线时清理本节点的文件树监听：master 已无法收到变化推送，
                # 继续持有 inotify 句柄只会泄漏；前端重连后会重新注册。
                self._node_connection_manager._cleanup_file_tree_watches()

            reconnect_delay = random.uniform(
                CHILD_RECONNECT_MIN_SECONDS,
                CHILD_RECONNECT_MAX_SECONDS,
            )
            logger.info("[NODE] reconnect to master in %.2f seconds", reconnect_delay)
            await asyncio.sleep(reconnect_delay)

    def _get_proxy_for_url(self, ws_url: str) -> Optional[str]:
        """
        智能判断URL是否需要使用代理。

        规则：
        1. 如果目标地址是内网IP（10.x.x.x, 172.16-31.x.x, 192.168.x.x），返回None（不使用代理）
        2. 如果目标地址在no_proxy列表中（支持CIDR格式），返回None
        3. 否则返回http_proxy环境变量的值（可能为None）
        """
        # 解析URL获取主机名和端口
        parsed = urlparse(ws_url)
        hostname = parsed.hostname
        if not hostname:
            return os.environ.get("http_proxy")

        # 尝试将主机名解析为IP地址
        try:
            ip_addr = ipaddress.ip_address(hostname)
        except ValueError:
            # 如果是域名，尝试DNS解析
            import socket

            try:
                ip_str = socket.gethostbyname(hostname)
                ip_addr = ipaddress.ip_address(ip_str)
            except (socket.gaierror, OSError):
                # DNS解析失败，回退到环境变量
                return os.environ.get("http_proxy")

        # 检查是否是私有IP地址（内网）
        if ip_addr.is_private:
            logger.debug("[PROXY] %s is private IP, bypassing proxy", hostname)
            return None

        # 检查no_proxy环境变量（手动解析以支持CIDR格式）
        no_proxy = os.environ.get("no_proxy", "")
        if no_proxy:
            for entry in no_proxy.split(","):
                entry = entry.strip()
                if not entry:
                    continue
                # 处理CIDR格式（如10.0.0.0/8）
                if "/" in entry:
                    try:
                        network = ipaddress.ip_network(entry, strict=False)
                        if ip_addr in network:
                            logger.debug(
                                "[PROXY] %s matches CIDR %s in no_proxy, bypassing proxy",
                                hostname,
                                entry,
                            )
                            return None
                    except ValueError:
                        continue
                # 处理普通IP或域名匹配
                elif entry.startswith("."):
                    # 域名后缀匹配（如.example.com）
                    if hostname.endswith(entry):
                        logger.debug(
                            "[PROXY] %s matches domain suffix %s in no_proxy, bypassing proxy",
                            hostname,
                            entry,
                        )
                        return None
                elif entry == hostname or entry == "*":
                    logger.debug(
                        "[PROXY] %s matches %s in no_proxy, bypassing proxy",
                        hostname,
                        entry,
                    )
                    return None

        # 默认返回http_proxy配置
        proxy_url = os.environ.get("http_proxy")
        if proxy_url:
            logger.debug("[PROXY] Using proxy %s for %s", proxy_url, hostname)
        return proxy_url

    async def _connect_once(self, ws_url: str) -> None:
        config = self._node_runtime.config
        # 记录本进程事件循环：文件树监听回调来自 watchdog/定时器线程，
        # 需 run_coroutine_threadsafe 切回本循环再向 master 推送变化。
        self._node_connection_manager._event_loop = asyncio.get_running_loop()
        # 智能判断是否需要使用代理：检查目标地址是否属于内网或no_proxy列表
        proxy_url = self._get_proxy_for_url(ws_url)
        self._ws = await websockets.connect(ws_url, close_timeout=10, proxy=proxy_url)
        # 让 NodeConnectionManager 也持有当前连接引用（目录变化推送兜底用）
        self._node_connection_manager.set_child_websocket(self._ws)
        # 记录「当前这条连接」的 id（master 侧 handle_node_websocket 用同一个
        # uuid 标记该连接）。推送泵据此归属连接，断连清理时只清自己的泵。
        self._connection_id = str(uuid.uuid4())
        await self._ws.send(
            json.dumps(
                build_node_message(
                    NODE_AUTH,
                    {
                        "node_id": config.effective_node_id,
                        "secret": config.node_secret,
                        "capabilities": {
                            "agent_creation": True,
                            "agent_proxy": True,
                        },
                    },
                )
            )
        )
        raw_message = await self._ws.recv()
        message = json.loads(raw_message)
        if (
            not isinstance(message, dict)
            or message.get("type") != NODE_AUTH_RESULT
            or not (message.get("payload") or {}).get("success")
        ):
            raise RuntimeError("node auth failed")

        token = (message.get("payload") or {}).get("token")
        if not token:
            raise RuntimeError("missing token from master")

        # 保存旧 token，用于向已运行的 Agent 认证
        old_token = os.environ.get("JARVIS_AUTH_TOKEN")

        # 更新本节点的 token
        os.environ["JARVIS_AUTH_TOKEN"] = token
        self._node_runtime.token_sync_state.mark_success("master")
        self._node_runtime.mark_ready()

        # 如果 token 发生变化，通知所有本地 Agent 更新 token
        if old_token and old_token != token:
            await self._notify_agents_token_update(old_token, token)
        logger.info(
            "[NODE] child connected to master node_id=%s ws_url=%s",
            config.effective_node_id,
            ws_url,
        )

        async def heartbeat_loop() -> None:
            while True:
                await asyncio.sleep(CHILD_HEARTBEAT_INTERVAL_SECONDS)
                if self._ws is None:
                    raise RuntimeError("node websocket is closed")

                # 获取系统信息和节点描述
                system_info = get_system_info()
                description = get_node_description()

                await self._ws.send(
                    json.dumps(
                        build_node_message(
                            NODE_HEARTBEAT,
                            {
                                "node_id": config.effective_node_id,
                                "system_info": system_info,
                                "description": description,
                                "version": JARVIS_VERSION,
                            },
                        )
                    )
                )

        async def recv_loop() -> None:
            while True:
                if self._ws is None:
                    raise RuntimeError("node websocket is closed")
                raw_next_message = await self._ws.recv()
                next_message = json.loads(raw_next_message)
                if not isinstance(next_message, dict):
                    continue
                message_type = next_message.get("type")
                request_id = next_message.get("request_id")
                logger.info(
                    "[NODE] child recv message type=%s request_id=%s",
                    message_type,
                    request_id,
                )
                if message_type == AGENT_CREATE_REQUEST:
                    response = (
                        self._node_connection_manager._handle_agent_create_request(
                            next_message, "master"
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_HTTP_REQUEST:
                    response = (
                        await self._node_connection_manager._handle_agent_http_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == NODE_HTTP_PROXY_REQUEST:
                    response = await self._node_connection_manager._handle_node_http_proxy_request(
                        self._ws, next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_LIST_REQUEST:
                    response = self._node_connection_manager._handle_agent_list_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_STOP_REQUEST:
                    response = self._node_connection_manager._handle_agent_stop_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_DELETE_REQUEST:
                    response = (
                        self._node_connection_manager._handle_agent_delete_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_REGENERATE_REQUEST:
                    response = (
                        self._node_connection_manager._handle_agent_regenerate_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_FORK_REQUEST:
                    response = (
                        self._node_connection_manager._handle_agent_fork_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_WS_REQUEST:
                    response = (
                        await self._node_connection_manager._handle_agent_ws_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_WS_OPEN_REQUEST:
                    response = await self._node_connection_manager._handle_agent_ws_open_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_WS_SEND_REQUEST:
                    response = await self._node_connection_manager._handle_agent_ws_send_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_WS_RECV_REQUEST:
                    response = await self._node_connection_manager._handle_agent_ws_recv_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == AGENT_WS_CLOSE_REQUEST:
                    response = await self._node_connection_manager._handle_agent_ws_close_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == DIRECTORY_LIST_REQUEST:
                    response = (
                        self._node_connection_manager._handle_directory_list_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == NODE_FILE_TREE_WATCH_REQUEST:
                    # master 下发：在本节点注册/注销目录监听
                    response = await self._node_connection_manager._handle_file_tree_watch_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == CONFIG_SYNC_REQUEST:
                    response = (
                        await self._node_connection_manager._handle_config_sync_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == CONFIG_GET_REQUEST:
                    response = (
                        await self._node_connection_manager._handle_config_get_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == CONFIG_SET_REQUEST:
                    response = (
                        await self._node_connection_manager._handle_config_set_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == NODE_TERMINAL_REQUEST:
                    response = await self._handle_node_terminal_request(next_message)
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == SERVICE_RESTART_REQUEST:
                    response = await self._handle_service_restart_request(next_message)
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == CODE_UPDATE_TO_MAIN_REQUEST:
                    response = await self._handle_code_update_to_main_request(
                        next_message
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                if message_type == PLUGIN_MANAGE_REQUEST:
                    response = (
                        self._node_connection_manager._handle_plugin_manage_request(
                            next_message
                        )
                    )
                    await self._ws.send(json.dumps(response))
                    continue
                # 插件自定义消息类型分发（message_types 扩展点）
                plugin_response = self._node_connection_manager._dispatch_plugin_message(
                    next_message
                )
                if plugin_response is not None:
                    await self._ws.send(json.dumps(plugin_response))
                    continue
                logger.warning(
                    "[NODE] child unhandled message type=%s request_id=%s",
                    message_type,
                    request_id,
                )

        heartbeat_task = asyncio.create_task(heartbeat_loop())
        recv_task = asyncio.create_task(recv_loop())
        done, pending = await asyncio.wait(
            {heartbeat_task, recv_task},
            return_when=asyncio.FIRST_EXCEPTION,
        )
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc is not None:
                raise exc

    async def _handle_node_terminal_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理 master 转发的终端请求（child 端）。"""
        payload = message.get("payload") or {}
        request_id = message.get("request_id")
        action = str(payload.get("action") or "").strip()
        inner_payload = payload.get("payload") or {}
        session_id = str(payload.get("session_id") or "default")
        tsm = self._node_connection_manager._terminal_session_manager

        logger.info(
            "[NODE TERMINAL] child handling action=%s request_id=%s",
            action,
            request_id,
        )

        # exec 动作不依赖终端会话管理器，权限由 master 统一校验，child 直接执行
        if action == "exec":
            command = str(inner_payload.get("command") or "").strip()
            if not command:
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "INVALID_COMMAND",
                            "message": "command is required",
                        },
                    },
                    request_id=request_id,
                )
            interpreter = str(
                inner_payload.get("interpreter") or os.environ.get("SHELL") or "bash"
            ).strip()
            raw_working_dir = inner_payload.get("working_dir")
            working_dir = str(raw_working_dir).strip() if raw_working_dir else ""
            if not working_dir:
                working_dir = str(pathlib.Path.home())
            try:
                exec_timeout = float(inner_payload.get("timeout") or 60.0)
            except (TypeError, ValueError):
                exec_timeout = 60.0
            try:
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
                    return build_node_message(
                        NODE_TERMINAL_RESPONSE,
                        {
                            "success": False,
                            "error": {
                                "code": "TIMEOUT",
                                "message": f"command timed out after {exec_timeout}s",
                            },
                        },
                        request_id=request_id,
                    )
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {
                        "success": True,
                        "data": {
                            "stdout": stdout_bytes.decode("utf-8", "replace"),
                            "stderr": stderr_bytes.decode("utf-8", "replace"),
                            "exit_code": proc.returncode,
                        },
                    },
                    request_id=request_id,
                )
            except Exception as exc:
                logger.error("[NODE EXEC] child exec failed: %s", exc)
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {
                        "success": False,
                        "error": {"code": "EXEC_FAILED", "message": str(exc)},
                    },
                    request_id=request_id,
                )

        if tsm is None:
            return build_node_message(
                NODE_TERMINAL_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "NO_TERMINAL_MANAGER",
                        "message": "terminal session manager not available",
                    },
                },
                request_id=request_id,
            )

        try:
            if action == "terminal_create":
                interpreter = inner_payload.get("interpreter") or os.environ.get(
                    "SHELL", "bash"
                )
                raw_working_dir = inner_payload.get("working_dir")
                working_dir = str(raw_working_dir).strip() if raw_working_dir else ""
                if not working_dir:
                    import pathlib as _pathlib

                    working_dir = str(_pathlib.Path.home())
                # 创建代理 publisher，将终端输出推送回 master
                proxy_publisher = NodeTerminalOutputProxy(
                    self._ws, asyncio.get_running_loop()
                )
                terminal_id, error = tsm.create_session(
                    interpreter=interpreter,
                    working_dir=working_dir,
                    stream_publisher=proxy_publisher,
                    session_id=session_id,
                )
                if terminal_id:
                    return build_node_message(
                        NODE_TERMINAL_RESPONSE,
                        {
                            "success": True,
                            "data": {
                                "terminal_id": terminal_id,
                                "interpreter": interpreter,
                                "working_dir": working_dir,
                            },
                        },
                        request_id=request_id,
                    )
                else:
                    return build_node_message(
                        NODE_TERMINAL_RESPONSE,
                        {
                            "success": False,
                            "error": {
                                "code": "TERMINAL_CREATE_FAILED",
                                "message": error or "unknown error",
                            },
                        },
                        request_id=request_id,
                    )

            elif action == "terminal_close":
                terminal_id = str(inner_payload.get("terminal_id") or "").strip()
                if terminal_id:
                    tsm.close_session(terminal_id)
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {"success": True},
                    request_id=request_id,
                )

            elif action == "terminal_session_input":
                terminal_id = str(inner_payload.get("terminal_id") or "").strip()
                data = inner_payload.get("data", "")
                if terminal_id:
                    tsm.write_input(terminal_id, data)
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {"success": True},
                    request_id=request_id,
                )

            elif action == "terminal_attach":
                # 返回终端输出缓冲（base64），供 master 转发给前端恢复时回放
                terminal_id = str(inner_payload.get("terminal_id") or "").strip()
                session = tsm.get_session(terminal_id) if terminal_id else None
                if session is None:
                    return build_node_message(
                        NODE_TERMINAL_RESPONSE,
                        {
                            "success": False,
                            "error": {
                                "code": "NOT_FOUND",
                                "message": "terminal not found",
                            },
                        },
                        request_id=request_id,
                    )
                import base64 as _base64

                output = [
                    _base64.b64encode(chunk).decode("utf-8")
                    for chunk in session.get_output_buffer()
                ]
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {
                        "success": True,
                        "data": {
                            "terminal_id": terminal_id,
                            "interpreter": session.interpreter,
                            "working_dir": session.working_dir,
                            "output": output,
                        },
                    },
                    request_id=request_id,
                )

            elif action == "terminal_session_resize":
                terminal_id = str(inner_payload.get("terminal_id") or "").strip()
                rows = int(inner_payload.get("rows") or 24)
                cols = int(inner_payload.get("cols") or 80)
                if terminal_id:
                    tsm.resize(terminal_id, rows, cols)
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {"success": True},
                    request_id=request_id,
                )

            else:
                return build_node_message(
                    NODE_TERMINAL_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "UNKNOWN_ACTION",
                            "message": f"unknown terminal action: {action}",
                        },
                    },
                    request_id=request_id,
                )

        except Exception as exc:
            logger.error("[NODE TERMINAL] child action=%s failed: %s", action, exc)
            return build_node_message(
                NODE_TERMINAL_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "TERMINAL_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_service_restart_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理 master 转发的服务重启请求（child 端）。"""
        request_id = message.get("request_id")
        payload = message.get("payload") or {}
        restart_frontend = bool(payload.get("restart_frontend", True))

        logger.info(
            "[NODE RESTART] child handling service restart request_id=%s restart_frontend=%s",
            request_id,
            restart_frontend,
        )

        try:
            from jarvis.jarvis_service.cli import get_single_instance_lock_path

            lock_file_path = get_single_instance_lock_path()
            if not lock_file_path.exists():
                return build_node_message(
                    SERVICE_RESTART_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "UNSUPPORTED",
                            "message": "当前环境不支持重启：未检测到 jarvis-service 锁文件",
                        },
                    },
                    request_id=request_id,
                )

            service_pid_text = lock_file_path.read_text(encoding="utf-8").strip()
            if not service_pid_text:
                return build_node_message(
                    SERVICE_RESTART_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "UNSUPPORTED",
                            "message": "当前环境不支持重启：未检测到 service PID",
                        },
                    },
                    request_id=request_id,
                )

            import signal
            import sys

            service_pid = int(service_pid_text)
            # 根据 restart_frontend 参数选择信号
            if sys.platform != "win32":
                signal_to_send = signal.SIGUSR1 if restart_frontend else signal.SIGUSR2
                signal_name = "SIGUSR1" if restart_frontend else "SIGUSR2"
                os.kill(service_pid, signal_to_send)
            else:
                # Windows: 通过 TCP 命令通道发送重启命令
                import socket as socket_module

                command = "RESTART_ALL" if restart_frontend else "RESTART_GATEWAY_ONLY"
                try:
                    sock = socket_module.socket(
                        socket_module.AF_INET, socket_module.SOCK_STREAM
                    )
                    sock.connect(("127.0.0.1", _RESTART_COMMAND_TCP_PORT))
                    sock.sendall(command.encode("utf-8") + b"\n")
                    sock.close()
                    signal_name = command
                except Exception as e:
                    logger.warning(f"Failed to send restart command via TCP: {e}")
                    signal_name = f"TCP_FAILED: {e}"

            message_text = (
                "已请求 jarvis-service 重启所有服务"
                if restart_frontend
                else "已请求 jarvis-service 只重启网关服务"
            )
            logger.info(
                "[NODE RESTART] child service restart requested pid=%s signal=%s request_id=%s",
                service_pid,
                signal_name,
                request_id,
            )
            return build_node_message(
                SERVICE_RESTART_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "pid": service_pid,
                        "signal": signal_name,
                        "message": message_text,
                    },
                },
                request_id=request_id,
            )
        except (ValueError, ProcessLookupError):
            return build_node_message(
                SERVICE_RESTART_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "UNSUPPORTED",
                        "message": "当前环境不支持重启：未通过 jarvis-service 启动",
                    },
                },
                request_id=request_id,
            )
        except PermissionError:
            return build_node_message(
                SERVICE_RESTART_RESPONSE,
                {
                    "success": False,
                    "error": {
                        "code": "PERMISSION_DENIED",
                        "message": "无权限向 jarvis-service 发送重启信号",
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE RESTART] child restart failed request_id=%s error=%s",
                request_id,
                exc,
            )
            return build_node_message(
                SERVICE_RESTART_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "INTERNAL_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _handle_code_update_to_main_request(
        self, message: Dict[str, Any]
    ) -> Dict[str, Any]:
        """处理切换到 main 分支并更新代码的请求。"""
        request_id = message.get("request_id")
        logger.info(
            "[NODE CODE_UPDATE] handling code update to main request_id=%s",
            request_id,
        )
        try:
            from jarvis.jarvis_utils.template_utils import (
                checkout_jarvis_branch,
                pull_jarvis_code,
                get_jarvis_src_dir,
            )

            jarvis_src_dir = get_jarvis_src_dir()
            if not jarvis_src_dir:
                return build_node_message(
                    CODE_UPDATE_TO_MAIN_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "INVALID_PATH",
                            "message": "无法获取 Jarvis 源码路径",
                        },
                    },
                    request_id=request_id,
                )

            # 切换到 main 分支
            checkout_success, checkout_error = checkout_jarvis_branch("main")
            if not checkout_success:
                return build_node_message(
                    CODE_UPDATE_TO_MAIN_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "CHECKOUT_FAILED",
                            "message": f"切换到 main 分支失败: {checkout_error}",
                        },
                    },
                    request_id=request_id,
                )

            # 拉取最新代码
            pull_success, pull_error = pull_jarvis_code()
            if not pull_success:
                return build_node_message(
                    CODE_UPDATE_TO_MAIN_RESPONSE,
                    {
                        "success": False,
                        "error": {
                            "code": "PULL_FAILED",
                            "message": f"拉取最新代码失败: {pull_error}",
                        },
                    },
                    request_id=request_id,
                )

            logger.info(
                "[NODE CODE_UPDATE] code updated successfully request_id=%s",
                request_id,
            )
            # 代码更新成功后自动重装依赖（uv 工具 + 前端 npm install）
            deps_reinstall = {}
            try:
                from jarvis.jarvis_utils import git_utils

                deps_reinstall = git_utils.reinstall_deps_after_update(
                    jarvis_src_dir,
                    include_frontend=not self._node_runtime.config.is_child,
                )
            except Exception as exc:  # 失败仅警告，不影响主流程
                logger.warning(
                    "[NODE CODE_UPDATE] deps reinstall failed request_id=%s error=%s",
                    request_id,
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
            return build_node_message(
                CODE_UPDATE_TO_MAIN_RESPONSE,
                {
                    "success": True,
                    "data": {
                        "message": "已成功切换到 main 分支并拉取最新代码",
                        "jarvis_src_dir": jarvis_src_dir,
                        "deps_reinstall": deps_reinstall,
                    },
                },
                request_id=request_id,
            )
        except Exception as exc:
            logger.error(
                "[NODE CODE_UPDATE] code update failed request_id=%s error=%s",
                request_id,
                exc,
            )
            return build_node_message(
                CODE_UPDATE_TO_MAIN_RESPONSE,
                {
                    "success": False,
                    "error": {"code": "INTERNAL_ERROR", "message": str(exc)},
                },
                request_id=request_id,
            )

    async def _notify_agents_token_update(self, old_token: str, new_token: str) -> None:
        """通知所有本地 Agent 更新认证 Token。

        当主网关重启后 Token 发生变化时，子网关用旧 Token 向 Agent 认证，
        调用 /update_token 端点通知 Agent 更新为新 Token。
        全部更新完成后，旧 Token 不再需要（Agent 已使用新 Token）。

        Args:
            old_token: 变更前的旧 Token，用于向 Agent 认证
            new_token: 变更后的新 Token，传递给 Agent 更新
        """
        agents = self._agent_manager.get_agent_list()
        if not agents:
            return

        logger.info(
            "[NODE] Token changed, notifying %d local agent(s) to update token",
            len(agents),
        )

        for agent_info in agents:
            agent_id = agent_info.get("agent_id")
            port = agent_info.get("port")
            if not port:
                continue

            try:
                async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                    resp = await client.post(
                        f"http://127.0.0.1:{port}/update_token",
                        json={"token": new_token},
                        headers={"Authorization": f"Bearer {old_token}"},
                    )
                    if resp.status_code == 200:
                        result = resp.json()
                        if result.get("success"):
                            logger.info(
                                "[NODE] Agent %s token updated successfully",
                                agent_id,
                            )
                        else:
                            logger.warning(
                                "[NODE] Agent %s token update failed: %s",
                                agent_id,
                                result.get("error"),
                            )
                    else:
                        logger.warning(
                            "[NODE] Agent %s token update request failed: HTTP %d",
                            agent_id,
                            resp.status_code,
                        )
            except Exception as exc:
                logger.warning(
                    "[NODE] Failed to notify agent %s token update: %s",
                    agent_id,
                    exc,
                )

        logger.info("[NODE] All local agents notified of token update")
