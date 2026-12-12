# -*- coding: utf-8 -*-
"""文件树实时同步接口测试。

覆盖：
- POST /api/file-tree/watch 与 /unwatch 的注册/注销行为
- 参数校验（缺 agent_id / dir_path、非法 action）
- 鉴权（无 token 拒绝）
- 监听事件经 _router 广播为 file_tree_change 消息
- 监听器未初始化时的降级返回
"""

import os

os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from jarvis.jarvis_web_gateway import app as gateway_app
from jarvis.jarvis_web_gateway.app import create_app
from jarvis.jarvis_web_gateway.file_tree_watcher import (
    init_file_tree_watch_manager,
    shutdown_file_tree_watch_manager,
)

TEST_AUTH_TOKEN = "test-token-for-file-tree-watch"
os.environ["JARVIS_AUTH_TOKEN"] = TEST_AUTH_TOKEN


def _headers():
    """构造认证头。

    注意：不能在模块级缓存 token 常量。``create_app()`` 会用当前
    ``os.environ["JARVIS_AUTH_TOKEN"]`` 覆盖环境变量，而同一测试会话中
    其他测试模块（如 test_app.py）也会设置该变量，导致模块级常量与实际
    生效的 token 不一致，进而 401。这里每次动态读取。
    """
    token = os.environ.get("JARVIS_AUTH_TOKEN", "")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client():
    """创建测试客户端，并在用例结束后清理全局监听管理器。"""
    app = create_app()
    with TestClient(app) as c:
        yield c
    shutdown_file_tree_watch_manager()


@pytest.fixture
def fake_router(monkeypatch):
    """替换全局 _router，捕获广播消息。"""
    router = MagicMock()
    monkeypatch.setattr(gateway_app, "_router", router)
    return router


# ----------------------------------------------------------------------
# 参数校验与鉴权
# ----------------------------------------------------------------------
def test_watch_requires_auth(client):
    """无 token 时拒绝访问。"""
    resp = client.post(
        "/api/file-tree/watch",
        json={"agent_id": "a1", "dir_path": "/tmp"},
    )
    assert resp.status_code in (401, 403)


def test_watch_missing_params(client):
    """缺少 agent_id 或 dir_path 时返回 INVALID_PARAMS。"""
    resp = client.post(
        "/api/file-tree/watch", json={"agent_id": "", "dir_path": ""}, headers=_headers()
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "INVALID_PARAMS"


def test_watch_invalid_action_via_internal_payload():
    """非法 action 返回 INVALID_ACTION（直接调用处理函数验证）。"""
    import asyncio

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "bogus", "agent_id": "a1", "dir_path": "/tmp"}
        )
    )
    assert result["success"] is False
    assert result["error"]["code"] == "INVALID_ACTION"


def test_watch_missing_params_internal():
    """缺少参数时返回 INVALID_PARAMS（直接调用处理函数）。"""
    import asyncio

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "watch", "agent_id": "", "dir_path": ""}
        )
    )
    assert result["success"] is False
    assert result["error"]["code"] == "INVALID_PARAMS"


# ----------------------------------------------------------------------
# 注册 / 注销
# ----------------------------------------------------------------------
def test_watch_and_unwatch_local_dir(client, tmp_path):
    """本节点目录可正常注册与注销。"""
    target = str(tmp_path)
    resp = client.post(
        "/api/file-tree/watch",
        json={"agent_id": "agent-1", "dir_path": target},
        headers=_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["watching"] is True

    manager = gateway_app.get_file_tree_watch_manager()
    assert manager is not None
    assert manager.is_watching("agent-1", target) is True

    resp = client.post(
        "/api/file-tree/unwatch",
        json={"agent_id": "agent-1", "dir_path": target},
        headers=_headers(),
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["watching"] is False
    assert manager.is_watching("agent-1", target) is False


def test_watch_nonexistent_dir_degrades(client, tmp_path):
    """目录不存在时 success=True 但 watching=False（降级，不影响手动刷新）。"""
    resp = client.post(
        "/api/file-tree/watch",
        json={"agent_id": "agent-1", "dir_path": str(tmp_path / "nope")},
        headers=_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["watching"] is False


def test_watch_without_manager_returns_error(client, monkeypatch):
    """监听管理器未初始化时返回 WATCHER_UNAVAILABLE。"""
    monkeypatch.setattr(gateway_app, "get_file_tree_watch_manager", lambda: None)
    resp = client.post(
        "/api/file-tree/watch",
        json={"agent_id": "agent-1", "dir_path": "/tmp"},
        headers=_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "WATCHER_UNAVAILABLE"


# ----------------------------------------------------------------------
# 广播
# ----------------------------------------------------------------------
def test_file_change_broadcasts_file_tree_change(client, tmp_path, fake_router):
    """目录内文件变化应经 _router 广播 file_tree_change。"""
    target = str(tmp_path)
    # 用短防抖窗口便于测试
    init_file_tree_watch_manager(
        on_change=gateway_app._publish_file_tree_change, debounce_seconds=0.05
    )
    resp = client.post(
        "/api/file-tree/watch",
        json={"agent_id": "agent-1", "dir_path": target},
        headers=_headers(),
    )
    assert resp.json()["data"]["watching"] is True

    (tmp_path / "new.txt").write_text("x", encoding="utf-8")

    import time

    deadline = time.time() + 3.0
    while time.time() < deadline and not fake_router.publish.called:
        time.sleep(0.02)

    assert fake_router.publish.called, "未广播 file_tree_change"
    message = fake_router.publish.call_args[0][0]
    assert message["type"] == "file_tree_change"
    payload = message["payload"]
    assert payload["agent_id"] == "agent-1"
    assert payload["dir_path"] == target
    names = {e["name"] for e in payload["events"]}
    assert "new.txt" in names


def test_publish_file_tree_change_message_shape(monkeypatch):
    """_publish_file_tree_change 构造的消息结构正确。"""
    router = MagicMock()
    monkeypatch.setattr(gateway_app, "_router", router)
    monkeypatch.setattr(gateway_app, "_gateway_event_loop", None)

    gateway_app._publish_file_tree_change(
        "agent-1", "/tmp/x", [{"type": "created", "name": "a.txt"}]
    )

    assert router.publish.called
    message = router.publish.call_args[0][0]
    assert message == {
        "type": "file_tree_change",
        "payload": {
            "agent_id": "agent-1",
            "dir_path": "/tmp/x",
            "events": [{"type": "created", "name": "a.txt"}],
        },
    }


def test_publish_without_router_is_noop(monkeypatch):
    """_router 为 None 时广播不抛异常。"""
    monkeypatch.setattr(gateway_app, "_router", None)
    gateway_app._publish_file_tree_change("a", "/tmp", [])
