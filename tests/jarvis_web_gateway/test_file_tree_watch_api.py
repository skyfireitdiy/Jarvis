# -*- coding: utf-8 -*-
"""文件树实时同步接口测试。

覆盖：
- POST /api/file-tree/watch 与 /unwatch 的注册/注销行为
- 参数校验（缺 agent_id / dir_path、非法 action）
- 鉴权（无 token 拒绝）
- 监听事件经 _router 广播为 file_tree_change 消息
- 监听器未初始化时的降级返回
"""

import json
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
        "/api/file-tree/watch",
        json={"agent_id": "", "dir_path": ""},
        headers=_headers(),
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


# ----------------------------------------------------------------------
# child 节点必须用 NodeConnectionManager 的监听管理器（跨节点回传 master）
# ----------------------------------------------------------------------
def test_child_node_uses_connection_manager_watcher(tmp_path):
    """child 节点注册监听时必须走 conn_mgr 的管理器。

    跨节点场景：master 把 /file-tree/watch 经 node_http_proxy 转发到 child，
    child 用 app 的 dispatcher 处理。此时若用进程级单例（on_change 只广播给
    本节点前端），变化永远不会回传 master，master 侧收不到 file_tree_change。
    """
    import asyncio
    from jarvis.jarvis_web_gateway.node_config import build_node_runtime_config
    from jarvis.jarvis_web_gateway.node_runtime import NodeRuntime

    child_cfg = build_node_runtime_config(
        node_mode="child",
        node_id="worker-x",
        master_url="wss://master.example",
        node_secret="test-token-for-child-node",
    )
    child_runtime = NodeRuntime(child_cfg)

    conn_mgr = MagicMock()
    child_manager = MagicMock()
    child_manager.watch.return_value = True
    conn_mgr._get_file_tree_watch_manager.return_value = child_manager

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "watch", "agent_id": "a1", "dir_path": str(tmp_path)},
            node_runtime=child_runtime,
            node_connection_manager=conn_mgr,
        )
    )

    assert result == {"success": True, "data": {"watching": True}}
    child_manager.watch.assert_called_once_with("a1", str(tmp_path))


def test_child_node_unwatch_uses_connection_manager_watcher(tmp_path):
    """child 节点注销监听同样走 conn_mgr 的管理器。"""
    import asyncio
    from jarvis.jarvis_web_gateway.node_config import build_node_runtime_config
    from jarvis.jarvis_web_gateway.node_runtime import NodeRuntime

    child_cfg = build_node_runtime_config(
        node_mode="child",
        node_id="worker-x",
        master_url="wss://master.example",
        node_secret="test-token-for-child-node",
    )
    child_runtime = NodeRuntime(child_cfg)

    conn_mgr = MagicMock()
    child_manager = MagicMock()
    conn_mgr._get_file_tree_watch_manager.return_value = child_manager

    result = asyncio.run(
        gateway_app._handle_file_tree_watch_request(
            {"action": "unwatch", "agent_id": "a1", "dir_path": str(tmp_path)},
            node_runtime=child_runtime,
            node_connection_manager=conn_mgr,
        )
    )

    assert result == {"success": True, "data": {"watching": False}}
    child_manager.unwatch.assert_called_once_with("a1", str(tmp_path))


def test_master_node_does_not_use_connection_manager_watcher(tmp_path):
    """master 节点仍用进程级单例，不误用 conn_mgr 的管理器。

    master 的 conn_mgr 管理器回调是「回传 master」，在 master 本机用它会
    绕一圈且语义错误，必须保持走单例。
    """
    import asyncio
    from jarvis.jarvis_web_gateway.node_config import build_node_runtime_config
    from jarvis.jarvis_web_gateway.node_runtime import NodeRuntime

    master_runtime = NodeRuntime(build_node_runtime_config(node_mode="master"))
    init_file_tree_watch_manager()
    singleton = gateway_app.get_file_tree_watch_manager()
    assert singleton is not None

    conn_mgr = MagicMock()
    try:
        result = asyncio.run(
            gateway_app._handle_file_tree_watch_request(
                {"action": "watch", "agent_id": "a1", "dir_path": str(tmp_path)},
                node_runtime=master_runtime,
                node_connection_manager=conn_mgr,
            )
        )
        assert result == {"success": True, "data": {"watching": True}}
        assert singleton.is_watching("a1", str(tmp_path)) is True
        conn_mgr._get_file_tree_watch_manager.assert_not_called()
    finally:
        singleton.unwatch("a1", str(tmp_path))
        shutdown_file_tree_watch_manager()


def test_record_file_tree_subscription_add_and_remove():
    """master 侧订阅表：watch 登记、unwatch 注销，清空后移除节点键。"""
    conn_mgr = MagicMock()
    conn_mgr._file_tree_watch_subscriptions = {}

    gateway_app._record_file_tree_subscription(
        conn_mgr, "worker-1", "agent-1", "/data/proj", "watch"
    )
    assert conn_mgr._file_tree_watch_subscriptions["worker-1"] == {
        ("agent-1", "/data/proj")
    }

    gateway_app._record_file_tree_subscription(
        conn_mgr, "worker-1", "agent-1", "/data/proj", "unwatch"
    )
    # 最后一个订阅注销后，节点键应被移除，避免长期累积
    assert "worker-1" not in conn_mgr._file_tree_watch_subscriptions


def test_record_file_tree_subscription_is_idempotent():
    """重复 watch 同一目录只保留一条（集合语义），避免重放时重复下发。"""
    conn_mgr = MagicMock()
    conn_mgr._file_tree_watch_subscriptions = {}
    for _ in range(3):
        gateway_app._record_file_tree_subscription(
            conn_mgr, "worker-1", "agent-1", "/data/proj", "watch"
        )
    assert conn_mgr._file_tree_watch_subscriptions["worker-1"] == {
        ("agent-1", "/data/proj")
    }


def test_record_file_tree_subscription_degrades_on_missing_attr():
    """连接管理器没有订阅表属性时静默跳过，不影响 watch 结果。"""
    conn_mgr = MagicMock(spec=[])
    # 不应抛异常
    gateway_app._record_file_tree_subscription(
        conn_mgr, "worker-1", "agent-1", "/data/proj", "watch"
    )


def test_record_subscription_from_proxy_records_on_success():
    """节点代理路径：远端 watch 成功时在 master 侧登记订阅。

    前端走 /api/node/{node_id}/file-tree/watch，请求由代理转发到 child 执行，
    master 的 _handle_file_tree_watch_request 远程分支不会被走到，因此必须在
    代理层补记，否则重放时订阅表为空。
    """
    conn_mgr = MagicMock()
    conn_mgr._file_tree_watch_subscriptions = {}

    gateway_app._record_file_tree_subscription_from_proxy(
        conn_mgr,
        "worker-1",
        "file-tree/watch",
        json.dumps({"agent_id": "agent-1", "dir_path": "/data/proj"}),
        json.dumps({"success": True, "data": {"watching": True}}),
    )
    assert conn_mgr._file_tree_watch_subscriptions["worker-1"] == {
        ("agent-1", "/data/proj")
    }

    gateway_app._record_file_tree_subscription_from_proxy(
        conn_mgr,
        "worker-1",
        "file-tree/unwatch",
        json.dumps({"agent_id": "agent-1", "dir_path": "/data/proj"}),
        json.dumps({"success": True, "data": {"watching": False}}),
    )
    assert "worker-1" not in conn_mgr._file_tree_watch_subscriptions


def test_record_subscription_from_proxy_ignores_failure_and_other_paths():
    """失败响应、非 file-tree 路径、非法 JSON 都不登记且不抛异常。"""
    conn_mgr = MagicMock()
    conn_mgr._file_tree_watch_subscriptions = {}
    body = json.dumps({"agent_id": "agent-1", "dir_path": "/data/proj"})

    # 业务失败：不登记
    gateway_app._record_file_tree_subscription_from_proxy(
        conn_mgr, "worker-1", "file-tree/watch", body, json.dumps({"success": False})
    )
    # 其他路径：不登记
    gateway_app._record_file_tree_subscription_from_proxy(
        conn_mgr, "worker-1", "file-stat", body, json.dumps({"success": True})
    )
    # 非法 JSON：静默忽略
    gateway_app._record_file_tree_subscription_from_proxy(
        conn_mgr, "worker-1", "file-tree/watch", "not-json", "{oops"
    )
    assert conn_mgr._file_tree_watch_subscriptions == {}
