# -*- coding: utf-8 -*-
"""child 节点终端「同步恢复」相关回归测试。

背景：集成终端点「同步」时，前端先 ``GET /api/terminals`` 拿会话列表，
再逐个 ``POST /api/terminals/{id}/attach`` 恢复。修复前 ``list_terminals``
的在线节点过滤只认 daemon 会话（``daemon_capability_manager.list_sessions``），
普通 child 节点的 node_id 永远不在其中 → child 终端被判定 offline 过滤掉，
前端拿不到 → 同步后 child 终端消失（只有 master 终端能恢复）。

覆盖：
1. child 节点 online → ``/api/terminals`` 返回该 child 终端；
2. child 节点 offline → 被过滤；
3. master 终端不受影响（始终返回）；
4. attach 转发到 child 返回 success:false → 接口返回 success:false（不再伪装成
   success:true + 空 output）；
5. attach 转发到 child 成功 → 返回子节点回放的 output。
"""

import os

# 必须在导入 jarvis 模块之前设置环境变量，避免触发交互式配置
os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import jarvis.jarvis_web_gateway.app as app_module
from jarvis.jarvis_web_gateway.app import create_app
from jarvis.jarvis_web_gateway.node_runtime import NodeInfo


@pytest.fixture
def client(auth_token):
    """构造隔离后的应用客户端；auth_token 决定 JARVIS_AUTH_TOKEN。"""
    app = create_app()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def headers(auth_token):
    return {"X-Jarvis-Token": auth_token}


def _register_child_terminal(client, terminal_id: str, node_id: str) -> None:
    """在 master 上登记一个 child 终端的影子会话（模拟 child 创建终端后的登记）。"""
    tsm = app_module._terminal_session_manager
    assert tsm is not None
    tsm.register_remote_session(
        terminal_id=terminal_id,
        node_id=node_id,
        owner_id="system",
        session_id="session_system",
        interpreter="bash",
        working_dir=".",
    )


def _set_node_status(client, node_id: str, status: str) -> None:
    """在 node_registry 中登记/更新 child 节点状态。"""
    runtime = client.app.state.node_runtime
    runtime.node_registry.upsert(NodeInfo(node_id=node_id, status=status))


def test_child_terminal_listed_when_node_online(client, headers):
    """child 节点 online 时，其终端应出现在 /api/terminals 中。"""
    _set_node_status(client, "node-child-1", "online")
    _register_child_terminal(client, "t-child-online", "node-child-1")

    resp = client.get("/api/terminals", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    ids = {s["terminal_id"] for s in body["data"]}
    assert "t-child-online" in ids
    item = next(s for s in body["data"] if s["terminal_id"] == "t-child-online")
    assert item["node_id"] == "node-child-1"


def test_child_terminal_filtered_when_node_offline(client, headers):
    """child 节点 offline 时，其终端应被过滤掉（保留原防御意图）。"""
    _set_node_status(client, "node-child-2", "offline")
    _register_child_terminal(client, "t-child-offline", "node-child-2")

    resp = client.get("/api/terminals", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    ids = {s["terminal_id"] for s in body["data"]}
    assert "t-child-offline" not in ids


def test_master_terminal_always_listed(client, headers):
    """master 终端不受在线节点过滤影响，始终返回。"""
    _register_child_terminal(client, "t-master-1", "master")

    resp = client.get("/api/terminals", headers=headers)
    assert resp.status_code == 200
    ids = {s["terminal_id"] for s in resp.json()["data"]}
    assert "t-master-1" in ids


def test_attach_child_failure_returns_false(client, headers, monkeypatch):
    """child 转发 attach 返回 success:false 时，接口应返回 success:false。"""
    _set_node_status(client, "node-child-3", "online")
    _register_child_terminal(client, "t-child-dead", "node-child-3")

    node_conn = MagicMock()
    node_conn.send_request_to_node = AsyncMock(
        return_value={
            "payload": {
                "success": False,
                "error": {"code": "NOT_FOUND", "message": "terminal not found"},
            }
        }
    )
    monkeypatch.setattr(app_module, "_node_connection_manager", node_conn, raising=False)

    resp = client.post("/api/terminals/t-child-dead/attach", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "NOT_FOUND"
    assert "terminal not found" in body["error"]["message"]


def test_attach_child_success_returns_output(client, headers, monkeypatch):
    """child 转发 attach 成功时，应返回子节点回放的 output。"""
    _set_node_status(client, "node-child-4", "online")
    _register_child_terminal(client, "t-child-ok", "node-child-4")

    node_conn = MagicMock()
    node_conn.send_request_to_node = AsyncMock(
        return_value={
            "payload": {
                "success": True,
                "data": {"output": ["aGVsbG8="], "interpreter": "bash"},
            }
        }
    )
    monkeypatch.setattr(app_module, "_node_connection_manager", node_conn, raising=False)

    resp = client.post("/api/terminals/t-child-ok/attach", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["output"] == ["aGVsbG8="]
