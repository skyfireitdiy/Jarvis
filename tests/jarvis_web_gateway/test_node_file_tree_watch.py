# -*- coding: utf-8 -*-
"""子节点文件树监听与跨节点回传测试（任务 3）。

为什么需要它：
watchdog 只能监听本机文件系统，Agent 跑在 worker 节点时，master 进程
无法感知该节点上的目录变化。因此子节点必须自己监听、再经
NODE_FILE_TREE_CHANGE 回传 master，由 master 统一广播 file_tree_change
给前端——前端无需关心 Agent 跑在哪个节点。

覆盖点：
1. child 侧 watch/unwatch 请求处理（成功、非法 action、缺参数、内部异常降级）
2. child 侧变化回调切回事件循环后发送 NODE_FILE_TREE_CHANGE
3. 无事件循环时回调不抛异常（避免 never-awaited 警告）
4. master 侧 _dispatch_file_tree_change 广播 file_tree_change
5. 断线清理释放监听句柄
"""
import os

os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import asyncio
import json
from unittest.mock import MagicMock

import pytest

from jarvis.jarvis_web_gateway.node_manager import NodeConnectionManager
from jarvis.jarvis_web_gateway.node_protocol import (
    NODE_FILE_TREE_CHANGE,
    NODE_FILE_TREE_WATCH_REQUEST,
    NODE_FILE_TREE_WATCH_RESPONSE,
)


def _make_manager(router=None):
    return NodeConnectionManager(
        node_runtime=MagicMock(),
        agent_manager=MagicMock(),
        agent_proxy_manager=MagicMock(),
        node_http_dispatcher=None,
        router=router if router is not None else MagicMock(),
        terminal_session_manager=None,
    )


class _FakeWS:
    """记录 send 内容的假 websocket。"""

    def __init__(self):
        self.sent = []

    async def send(self, data):
        self.sent.append(data)


class _FakeWatchManager:
    """替身监听管理器：记录调用，可指定 watch 返回值。"""

    def __init__(self, watch_result=True, raise_on=None):
        self.watch_result = watch_result
        self.raise_on = raise_on
        self.watched = []
        self.unwatched = []
        self.shutdown_called = False

    def watch(self, agent_id, dir_path):
        if self.raise_on == "watch":
            raise OSError("inotify limit")
        self.watched.append((agent_id, dir_path))
        return self.watch_result

    def unwatch(self, agent_id, dir_path):
        if self.raise_on == "unwatch":
            raise RuntimeError("boom")
        self.unwatched.append((agent_id, dir_path))

    def shutdown(self):
        self.shutdown_called = True


# ----------------------------------------------------------------------
# child 侧：watch / unwatch 请求处理
# ----------------------------------------------------------------------
def test_child_watch_registers_and_reports_watching():
    manager = _make_manager()
    fake = _FakeWatchManager(watch_result=True)
    manager._file_tree_watch_manager = fake

    msg = {
        "type": NODE_FILE_TREE_WATCH_REQUEST,
        "request_id": "req-1",
        "payload": {"action": "watch", "agent_id": "a1", "dir_path": "/tmp/x"},
    }
    resp = asyncio.run(manager._handle_file_tree_watch_request(msg))

    assert resp["type"] == NODE_FILE_TREE_WATCH_RESPONSE
    assert resp["request_id"] == "req-1"
    assert resp["payload"]["success"] is True
    assert resp["payload"]["watching"] is True
    assert fake.watched == [("a1", "/tmp/x")]


def test_child_watch_returns_false_when_dir_missing():
    """目录不存在等降级场景：不抛异常，watching=False 让前端退回手动刷新。"""
    manager = _make_manager()
    manager._file_tree_watch_manager = _FakeWatchManager(watch_result=False)

    msg = {
        "type": NODE_FILE_TREE_WATCH_REQUEST,
        "payload": {"action": "watch", "agent_id": "a1", "dir_path": "/nope"},
    }
    resp = asyncio.run(manager._handle_file_tree_watch_request(msg))

    assert resp["payload"]["success"] is True
    assert resp["payload"]["watching"] is False


def test_child_unwatch_removes_registration():
    manager = _make_manager()
    fake = _FakeWatchManager()
    manager._file_tree_watch_manager = fake

    msg = {
        "type": NODE_FILE_TREE_WATCH_REQUEST,
        "payload": {"action": "unwatch", "agent_id": "a1", "dir_path": "/tmp/x"},
    }
    resp = asyncio.run(manager._handle_file_tree_watch_request(msg))

    assert resp["payload"]["success"] is True
    assert resp["payload"]["watching"] is False
    assert fake.unwatched == [("a1", "/tmp/x")]


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "bogus", "agent_id": "a1", "dir_path": "/tmp/x"},
        {"action": "watch", "agent_id": "", "dir_path": "/tmp/x"},
        {"action": "watch", "agent_id": "a1", "dir_path": ""},
    ],
)
def test_child_watch_rejects_invalid_params(payload):
    manager = _make_manager()
    manager._file_tree_watch_manager = _FakeWatchManager()

    resp = asyncio.run(
        manager._handle_file_tree_watch_request(
            {"type": NODE_FILE_TREE_WATCH_REQUEST, "payload": payload}
        )
    )

    assert resp["payload"]["success"] is False
    assert resp["payload"]["watching"] is False
    assert resp["payload"]["error"] in ("INVALID_ACTION", "INVALID_PARAMS")


def test_child_watch_internal_error_degrades():
    """监听器抛异常时返回 success=False，不向上抛。"""
    manager = _make_manager()
    manager._file_tree_watch_manager = _FakeWatchManager(raise_on="watch")

    msg = {
        "type": NODE_FILE_TREE_WATCH_REQUEST,
        "payload": {"action": "watch", "agent_id": "a1", "dir_path": "/tmp/x"},
    }
    resp = asyncio.run(manager._handle_file_tree_watch_request(msg))

    assert resp["payload"]["success"] is False
    assert resp["payload"]["error"] == "INTERNAL_ERROR"


# ----------------------------------------------------------------------
# child 侧：变化回传 master
# ----------------------------------------------------------------------
def test_child_change_pushed_to_master():
    manager = _make_manager()
    ws = _FakeWS()
    manager.set_child_connection_provider(lambda: ws)

    asyncio.run(
        manager._send_file_tree_change(
            "a1", "/tmp/x", [{"type": "created", "path": "/tmp/x/f"}]
        )
    )

    assert len(ws.sent) == 1
    message = json.loads(ws.sent[0])
    assert message["type"] == NODE_FILE_TREE_CHANGE
    assert message["payload"]["agent_id"] == "a1"
    assert message["payload"]["dir_path"] == "/tmp/x"
    assert message["payload"]["events"][0]["type"] == "created"


def test_child_change_push_skipped_without_connection():
    manager = _make_manager()
    manager.set_child_connection_provider(lambda: None)
    # 不应抛异常
    asyncio.run(manager._send_file_tree_change("a1", "/tmp/x", []))


def test_child_change_push_falls_back_to_explicit_ws():
    """provider 未注入时用 set_child_websocket 记录的连接兜底，避免变化被丢弃。"""
    manager = _make_manager()
    ws = _FakeWS()
    manager.set_child_websocket(ws)

    asyncio.run(
        manager._send_file_tree_change("a1", "/tmp/x", [{"type": "modified"}])
    )

    assert len(ws.sent) == 1
    assert json.loads(ws.sent[0])["type"] == NODE_FILE_TREE_CHANGE


def test_child_change_push_prefers_provider_over_explicit_ws():
    """provider 有值时优先用它（重连后 provider 指向最新连接）。"""
    manager = _make_manager()
    stale, fresh = _FakeWS(), _FakeWS()
    manager.set_child_websocket(stale)
    manager.set_child_connection_provider(lambda: fresh)

    asyncio.run(manager._send_file_tree_change("a1", "/tmp/x", []))

    assert len(fresh.sent) == 1
    assert stale.sent == []


def test_child_change_push_provider_error_falls_back():
    """provider 抛异常时按无连接处理并回退显式引用，不向上抛。"""
    manager = _make_manager()
    ws = _FakeWS()

    def _boom():
        raise RuntimeError("provider down")

    manager.set_child_connection_provider(_boom)
    manager.set_child_websocket(ws)

    asyncio.run(manager._send_file_tree_change("a1", "/tmp/x", []))

    assert len(ws.sent) == 1


def test_child_schedule_push_without_loop_does_not_raise():
    """无事件循环引用时回调必须安静返回（否则 watchdog 线程会刷警告）。"""
    manager = _make_manager()
    manager._event_loop = None
    manager._schedule_file_tree_change_push("a1", "/tmp/x", [{"type": "modified"}])


def test_child_schedule_push_uses_running_loop():
    """回调在 watchdog 线程触发，必须切回事件循环发送。"""

    async def _scenario():
        manager = _make_manager()
        ws = _FakeWS()
        manager.set_child_connection_provider(lambda: ws)
        manager._event_loop = asyncio.get_running_loop()
        # 模拟 watchdog 线程回调（同步调用）
        manager._schedule_file_tree_change_push(
            "a1", "/tmp/x", [{"type": "created", "path": "/tmp/x/f"}]
        )
        for _ in range(50):
            if ws.sent:
                break
            await asyncio.sleep(0.01)
        return ws

    ws = asyncio.run(_scenario())
    assert len(ws.sent) == 1
    assert json.loads(ws.sent[0])["type"] == NODE_FILE_TREE_CHANGE


def test_child_lazy_manager_wires_callback():
    """惰性创建的 manager 必须把回调接到 _schedule_file_tree_change_push。"""
    manager = _make_manager()
    created = manager._get_file_tree_watch_manager()
    assert created is manager._get_file_tree_watch_manager()
    # 回调存在且可调用（真实 FileTreeWatchManager 的 on_change）
    assert callable(created._on_change)


# ----------------------------------------------------------------------
# master 侧：广播给前端
# ----------------------------------------------------------------------
def test_master_dispatch_broadcasts_file_tree_change():
    router = MagicMock()
    manager = _make_manager(router=router)

    manager._dispatch_file_tree_change(
        {
            "type": NODE_FILE_TREE_CHANGE,
            "payload": {
                "agent_id": "a1",
                "dir_path": "/tmp/x",
                "events": [{"type": "created", "path": "/tmp/x/f"}],
            },
        }
    )

    router.publish.assert_called_once()
    args, kwargs = router.publish.call_args
    message = args[0]
    assert message["type"] == "file_tree_change"
    assert message["payload"]["agent_id"] == "a1"
    assert message["payload"]["dir_path"] == "/tmp/x"
    assert kwargs.get("session_id") is None


@pytest.mark.parametrize(
    "payload",
    [
        {"dir_path": "/tmp/x", "events": []},
        {"agent_id": "a1", "events": []},
        {"agent_id": "a1", "dir_path": "/tmp/x", "events": "not-a-list"},
    ],
)
def test_master_dispatch_ignores_malformed(payload):
    router = MagicMock()
    manager = _make_manager(router=router)

    manager._dispatch_file_tree_change({"type": NODE_FILE_TREE_CHANGE, "payload": payload})

    router.publish.assert_not_called()


def test_master_dispatch_survives_publish_error():
    router = MagicMock()
    router.publish.side_effect = RuntimeError("router down")
    manager = _make_manager(router=router)

    # 广播失败不得打断节点连接
    manager._dispatch_file_tree_change(
        {
            "type": NODE_FILE_TREE_CHANGE,
            "payload": {"agent_id": "a1", "dir_path": "/tmp/x", "events": []},
        }
    )


def test_master_dispatch_without_router_is_noop():
    manager = _make_manager()
    manager._router = None
    manager._dispatch_file_tree_change(
        {
            "type": NODE_FILE_TREE_CHANGE,
            "payload": {"agent_id": "a1", "dir_path": "/tmp/x", "events": []},
        }
    )


# ----------------------------------------------------------------------
# 断线清理
# ----------------------------------------------------------------------
def test_cleanup_shuts_down_watch_manager():
    manager = _make_manager()
    fake = _FakeWatchManager()
    manager._file_tree_watch_manager = fake

    manager._cleanup_file_tree_watches()

    assert fake.shutdown_called is True
    assert manager._file_tree_watch_manager is None


def test_cleanup_is_idempotent():
    manager = _make_manager()
    manager._cleanup_file_tree_watches()
    manager._cleanup_file_tree_watches()


def test_cleanup_swallows_shutdown_error():
    manager = _make_manager()

    class _Boom(_FakeWatchManager):
        def shutdown(self):
            raise RuntimeError("boom")

    manager._file_tree_watch_manager = _Boom()
    # 退出路径不得抛异常
    manager._cleanup_file_tree_watches()
    assert manager._file_tree_watch_manager is None

# ----------------------------------------------------------------------
# 断线重连后重放监听
#
# child 断线时其进程内监听会被清理（避免 inotify 句柄泄漏）。若不重放，
# 前端必须重新展开目录才能恢复实时刷新——用户会看到"节点抖一下，实时刷新
# 就失效了"。这里验证 master 侧能按订阅表自动重放。
# ----------------------------------------------------------------------
def test_subscriptions_registered_per_node():
    manager = _make_manager()
    manager._file_tree_watch_subscriptions.setdefault("worker-1", set()).add(
        ("agent-1", "/data/proj")
    )
    assert ("agent-1", "/data/proj") in manager._file_tree_watch_subscriptions[
        "worker-1"
    ]


@pytest.mark.asyncio
async def test_replay_file_tree_watches_resends_watch():
    manager = _make_manager()
    manager._file_tree_watch_subscriptions["worker-1"] = {
        ("agent-1", "/data/proj"),
        ("agent-2", "/data/other"),
    }
    sent = []

    async def _fake_send(node_id, message_type, payload, timeout=None):
        sent.append((node_id, message_type, payload))
        return {"payload": {"success": True, "watching": True}}

    manager.send_request_to_node = _fake_send
    await manager._replay_file_tree_watches("worker-1")

    assert len(sent) == 2
    assert all(item[0] == "worker-1" for item in sent)
    assert all(item[1] == NODE_FILE_TREE_WATCH_REQUEST for item in sent)
    assert {item[2]["dir_path"] for item in sent} == {"/data/proj", "/data/other"}
    assert all(item[2]["action"] == "watch" for item in sent)


@pytest.mark.asyncio
async def test_replay_file_tree_watches_skips_when_no_subscription():
    manager = _make_manager()
    sent = []

    async def _fake_send(node_id, message_type, payload, timeout=None):
        sent.append((node_id, message_type, payload))
        return {"payload": {"success": True, "watching": True}}

    manager.send_request_to_node = _fake_send
    await manager._replay_file_tree_watches("worker-1")
    # 无订阅时不应发起任何请求
    assert sent == []


@pytest.mark.asyncio
async def test_replay_file_tree_watches_survives_failure():
    manager = _make_manager()
    manager._file_tree_watch_subscriptions["worker-1"] = {
        ("agent-1", "/data/proj"),
        ("agent-2", "/data/other"),
    }
    calls = []

    async def _fake_send(node_id, message_type, payload, timeout=None):
        calls.append(payload)
        if payload["dir_path"] == "/data/proj":
            raise RuntimeError("node unstable")
        return {"payload": {"success": True, "watching": True}}

    manager.send_request_to_node = _fake_send
    # 单个目录失败不应中断其余目录的重放，也不应抛异常
    await manager._replay_file_tree_watches("worker-1")
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_replay_file_tree_watches_tolerates_watching_false():
    manager = _make_manager()
    manager._file_tree_watch_subscriptions["worker-1"] = {("agent-1", "/gone")}

    async def _fake_send(node_id, message_type, payload, timeout=None):
        # 目录已被删除等情况：success=True 但 watching=False
        return {"payload": {"success": True, "watching": False}}

    manager.send_request_to_node = _fake_send
    await manager._replay_file_tree_watches("worker-1")
