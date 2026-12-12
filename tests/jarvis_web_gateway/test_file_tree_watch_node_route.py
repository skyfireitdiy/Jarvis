# -*- coding: utf-8 -*-
"""文件树目录监听的节点路由测试（跨节点硬需求）。

真实前端走的是节点代理路径 ``/api/node/{node_id}/file-tree/watch``，
而不是 ``/api/file-tree/watch``。这里覆盖两个关键回归点：

1. 节点代理 dispatcher 必须认识 ``/file-tree/watch|unwatch``，
   否则会落到 ``unsupported node api path``（HTTP 404），
   表现为前端"展开目录后永远收不到实时刷新"。
2. 前端只传 ``agent_id`` + ``dir_path``，后端必须按 Agent 归属节点路由：
   Agent 在 worker 上时转发给该子节点监听（``send_request_to_node``），
   否则会去监听 master 上并不存在的同名路径。
"""

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock

os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import pytest
from fastapi.testclient import TestClient

from jarvis.jarvis_web_gateway import app as gateway_app
from jarvis.jarvis_web_gateway.app import create_app
from jarvis.jarvis_web_gateway.file_tree_watcher import (
    shutdown_file_tree_watch_manager,
)
from jarvis.jarvis_web_gateway.node_protocol import NODE_FILE_TREE_WATCH_REQUEST

TEST_AUTH_TOKEN = "test-token-for-file-tree-node-route"
os.environ["JARVIS_AUTH_TOKEN"] = TEST_AUTH_TOKEN


def _headers():
    """动态读取 token（create_app 会覆盖环境变量，不能模块级缓存）。"""
    return {"Authorization": f"Bearer {os.environ.get('JARVIS_AUTH_TOKEN', '')}"}


@pytest.fixture
def client():
    app = create_app()
    with TestClient(app) as c:
        yield c
    shutdown_file_tree_watch_manager()


class _FakeRuntime:
    """最小节点运行时：本地节点 master + 可注入的 Agent 路由表。"""

    def __init__(self, local_node_id="master", routes=None, nodes=None):
        self.local_node_id = local_node_id
        self.agent_route_registry = MagicMock()
        self.agent_route_registry.get = lambda agent_id: (routes or {}).get(agent_id)
        self.node_registry = MagicMock()
        self.node_registry.get = lambda node_id: (nodes or {}).get(node_id)


class _FakeRoute:
    def __init__(self, node_id):
        self.node_id = node_id


class _FakeNodeInfo:
    def __init__(self, status="online"):
        self.status = status


# ----------------------------------------------------------------------
# 节点代理路径分发（真实前端路径）
# ----------------------------------------------------------------------
def test_node_proxy_path_watch_is_dispatched(client, tmp_path):
    """POST /api/node/master/file-tree/watch 必须被 dispatcher 识别（不能 404）。"""
    target = str(tmp_path)
    resp = client.post(
        "/api/node/master/file-tree/watch",
        json={"agent_id": "agent-1", "dir_path": target},
        headers=_headers(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["watching"] is True

    manager = gateway_app.get_file_tree_watch_manager()
    assert manager is not None
    assert manager.is_watching("agent-1", target) is True


def test_node_proxy_path_unwatch_is_dispatched(client, tmp_path):
    """POST /api/node/master/file-tree/unwatch 注销监听。"""
    target = str(tmp_path)
    client.post(
        "/api/node/master/file-tree/watch",
        json={"agent_id": "agent-1", "dir_path": target},
        headers=_headers(),
    )
    resp = client.post(
        "/api/node/master/file-tree/unwatch",
        json={"agent_id": "agent-1", "dir_path": target},
        headers=_headers(),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["watching"] is False
    manager = gateway_app.get_file_tree_watch_manager()
    assert manager.is_watching("agent-1", target) is False


def test_node_proxy_path_invalid_params(client):
    """节点代理路径同样做参数校验。"""
    resp = client.post(
        "/api/node/master/file-tree/watch",
        json={"agent_id": "", "dir_path": ""},
        headers=_headers(),
    )
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "INVALID_PARAMS"


# ----------------------------------------------------------------------
# 按 Agent 归属节点路由
# ----------------------------------------------------------------------
def test_watch_routes_to_agent_owning_node(monkeypatch):
    """未显式指定 node_id 时，按 Agent 归属节点转发到子节点监听。"""
    runtime = _FakeRuntime(
        routes={"agent-remote": _FakeRoute("worker-83")},
        nodes={"worker-83": _FakeNodeInfo("online")},
    )
    conn_mgr = MagicMock()
    conn_mgr.send_request_to_node = AsyncMock(
        return_value={"payload": {"success": True, "watching": True}}
    )

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "watch", "agent_id": "agent-remote", "dir_path": "/w/proj"},
            node_runtime=runtime,
            node_connection_manager=conn_mgr,
        )
    )

    assert result == {"success": True, "data": {"watching": True}}
    conn_mgr.send_request_to_node.assert_awaited_once()
    args = conn_mgr.send_request_to_node.await_args
    assert args.args[0] == "worker-83"
    assert args.args[1] == NODE_FILE_TREE_WATCH_REQUEST
    assert args.args[2] == {
        "action": "watch",
        "agent_id": "agent-remote",
        "dir_path": "/w/proj",
    }


def test_watch_remote_node_offline_degrades(monkeypatch):
    """Agent 所在节点离线时返回 NODE_OFFLINE，不抛异常。"""
    runtime = _FakeRuntime(
        routes={"agent-remote": _FakeRoute("worker-83")},
        nodes={"worker-83": _FakeNodeInfo("offline")},
    )
    conn_mgr = MagicMock()
    conn_mgr.send_request_to_node = AsyncMock()

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "watch", "agent_id": "agent-remote", "dir_path": "/w/proj"},
            node_runtime=runtime,
            node_connection_manager=conn_mgr,
        )
    )

    assert result["success"] is False
    assert result["error"]["code"] == "NODE_OFFLINE"
    conn_mgr.send_request_to_node.assert_not_awaited()


def test_watch_local_agent_uses_local_manager(monkeypatch):
    """Agent 归属本节点时直接走本地监听管理器，不转发。"""
    runtime = _FakeRuntime(routes={"agent-local": _FakeRoute("master")})
    conn_mgr = MagicMock()
    conn_mgr.send_request_to_node = AsyncMock()

    manager = MagicMock()
    manager.watch.return_value = True
    monkeypatch.setattr(gateway_app, "get_file_tree_watch_manager", lambda: manager)

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "watch", "agent_id": "agent-local", "dir_path": "/m/proj"},
            node_runtime=runtime,
            node_connection_manager=conn_mgr,
        )
    )

    assert result == {"success": True, "data": {"watching": True}}
    manager.watch.assert_called_once_with("agent-local", "/m/proj")
    conn_mgr.send_request_to_node.assert_not_awaited()


def test_watch_unknown_agent_falls_back_to_local(monkeypatch):
    """Agent 无路由记录时回退到本地节点（保持原有行为）。"""
    runtime = _FakeRuntime(routes={})
    manager = MagicMock()
    manager.watch.return_value = True
    monkeypatch.setattr(gateway_app, "get_file_tree_watch_manager", lambda: manager)

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "watch", "agent_id": "agent-unknown", "dir_path": "/x"},
            node_runtime=runtime,
            node_connection_manager=MagicMock(),
        )
    )

    assert result == {"success": True, "data": {"watching": True}}
    manager.watch.assert_called_once_with("agent-unknown", "/x")


def test_explicit_node_id_wins_over_agent_route(monkeypatch):
    """显式传 node_id 时以显式值为准（不被 Agent 路由覆盖）。"""
    runtime = _FakeRuntime(
        routes={"agent-remote": _FakeRoute("worker-83")},
        nodes={"worker-94": _FakeNodeInfo("online")},
    )
    conn_mgr = MagicMock()
    conn_mgr.send_request_to_node = AsyncMock(
        return_value={"payload": {"success": True, "watching": True}}
    )

    asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {
                "action": "watch",
                "agent_id": "agent-remote",
                "dir_path": "/w/proj",
                "node_id": "worker-94",
            },
            node_runtime=runtime,
            node_connection_manager=conn_mgr,
        )
    )

    assert conn_mgr.send_request_to_node.await_args.args[0] == "worker-94"


def test_resolve_agent_node_id_handles_missing_runtime():
    """无 runtime / 无 registry / 查询异常时返回空字符串，不抛异常。"""
    assert gateway_app._resolve_agent_node_id(None, "a1") == ""
    assert gateway_app._resolve_agent_node_id(_FakeRuntime(), "") == ""

    broken = MagicMock()
    broken.agent_route_registry.get = MagicMock(side_effect=RuntimeError("boom"))
    assert gateway_app._resolve_agent_node_id(broken, "a1") == ""
