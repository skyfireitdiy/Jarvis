# -*- coding: utf-8 -*-
"""Node 内部消息协议。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

PROTOCOL_VERSION = 1

NODE_AUTH = "node_auth"
NODE_AUTH_RESULT = "node_auth_result"
NODE_HEARTBEAT = "node_heartbeat"
AGENT_CREATE_REQUEST = "agent_create_request"
AGENT_CREATE_RESPONSE = "agent_create_response"
AGENT_HTTP_REQUEST = "agent_http_request"
AGENT_HTTP_RESPONSE = "agent_http_response"
NODE_HTTP_PROXY_REQUEST = "node_http_proxy_request"
NODE_HTTP_PROXY_RESPONSE = "node_http_proxy_response"
AGENT_LIST_REQUEST = "agent_list_request"
AGENT_LIST_RESPONSE = "agent_list_response"
AGENT_STOP_REQUEST = "agent_stop_request"
AGENT_STOP_RESPONSE = "agent_stop_response"
AGENT_DELETE_REQUEST = "agent_delete_request"
AGENT_DELETE_RESPONSE = "agent_delete_response"
AGENT_REGENERATE_REQUEST = "agent_regenerate_request"
AGENT_REGENERATE_RESPONSE = "agent_regenerate_response"
AGENT_FORK_REQUEST = "agent_fork_request"
AGENT_FORK_RESPONSE = "agent_fork_response"
AGENT_WS_REQUEST = "agent_ws_request"
AGENT_WS_RESPONSE = "agent_ws_response"
AGENT_WS_OPEN_REQUEST = "agent_ws_open_request"
AGENT_WS_OPEN_RESPONSE = "agent_ws_open_response"
AGENT_WS_SEND_REQUEST = "agent_ws_send_request"
AGENT_WS_SEND_RESPONSE = "agent_ws_send_response"
AGENT_WS_RECV_REQUEST = "agent_ws_recv_request"
AGENT_WS_RECV_RESPONSE = "agent_ws_recv_response"
AGENT_WS_CLOSE_REQUEST = "agent_ws_close_request"
AGENT_WS_CLOSE_RESPONSE = "agent_ws_close_response"
# child -> master 主动推送的 Agent WS 输出（推送模式）。
# payload: {"session_id": str, "messages": [str], "closed": bool}
AGENT_WS_OUTPUT = "agent_ws_output"
DIRECTORY_LIST_REQUEST = "directory_list_request"
DIRECTORY_LIST_RESPONSE = "directory_list_response"
# --- 文件树实时同步（前端目录树 inotify 监听） ---
# master -> child：注册/注销某目录的监听。
# payload: {"action": "watch"|"unwatch", "agent_id": str, "dir_path": str}
NODE_FILE_TREE_WATCH_REQUEST = "node_file_tree_watch_request"
# child -> master：注册结果。
# payload: {"success": bool, "watching": bool, "error": str|None}
NODE_FILE_TREE_WATCH_RESPONSE = "node_file_tree_watch_response"
# child -> master 主动推送：目录内容变化。
# payload: {"agent_id": str, "dir_path": str,
#           "events": [{"type": "created"|"modified"|"deleted"|"moved", "name": str}]}
NODE_FILE_TREE_CHANGE = "node_file_tree_change"
NODE_TERMINAL_REQUEST = "node_terminal_request"
NODE_TERMINAL_RESPONSE = "node_terminal_response"
NODE_TERMINAL_OUTPUT = "node_terminal_output"
SERVICE_RESTART_REQUEST = "service_restart_request"
SERVICE_RESTART_RESPONSE = "service_restart_response"
CONFIG_SYNC_REQUEST = "config_sync_request"
CONFIG_SYNC_RESPONSE = "config_sync_response"
CONFIG_GET_REQUEST = "config_get_request"
CONFIG_GET_RESPONSE = "config_get_response"
CONFIG_SET_REQUEST = "config_set_request"
CONFIG_SET_RESPONSE = "config_set_response"
CODE_UPDATE_TO_MAIN_REQUEST = "code_update_to_main_request"
CODE_UPDATE_TO_MAIN_RESPONSE = "code_update_to_main_response"
PLUGIN_MANAGE_REQUEST = "plugin_manage_request"
PLUGIN_MANAGE_RESPONSE = "plugin_manage_response"
ERROR = "error"


def build_node_message(
    message_type: str,
    payload: Dict[str, Any],
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "type": message_type,
        "request_id": request_id,
        "payload": payload,
        "meta": {
            "protocol_version": PROTOCOL_VERSION,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        },
    }


def build_error_message(
    code: str, message: str, request_id: Optional[str] = None
) -> Dict[str, Any]:
    return build_node_message(
        ERROR,
        {
            "code": code,
            "message": message,
            "details": {},
        },
        request_id=request_id,
    )
