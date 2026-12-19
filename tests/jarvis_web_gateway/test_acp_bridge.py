# -*- coding: utf-8 -*-
"""ACP 桥接（acp_bridge）单元测试。

覆盖不依赖真实 ACP agent 子进程的纯逻辑：
1. 权限选项映射（_pick_permission_option / _options_to_dicts）
2. 会话 ACL（AcpSessionManager.check_access）
3. AcpSession 序列化（to_dict）
4. 权限决策回填（resolve_permission）
5. 会话管理（get/list_sessions/close_session）
6. 事件转发（AcpClientBridge._emit / session_update）
7. 网关侧文件读写回退（read_text_file / write_text_file）
8. 权限请求超时/拒绝路径（request_permission）
"""
import asyncio
import os

os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import pytest

from jarvis.jarvis_web_gateway.acp_bridge import (
    AcpClientBridge,
    AcpSession,
    AcpSessionManager,
    _content_block_to_dict,
    _options_to_dicts,
    _pick_permission_option,
    _session_update_to_dict,
)


def _session(session_id="s1", owner_id="u1", acl=None, **kwargs):
    return AcpSession(
        session_id=session_id,
        agent_type="claude",
        working_dir="/tmp",
        owner_id=owner_id,
        access_acl=acl or {},
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 权限选项映射
# ---------------------------------------------------------------------------
def test_pick_permission_option_exact_kind():
    options = [
        {"option_id": "a1", "name": "Allow once", "kind": "allow_once"},
        {"option_id": "a2", "name": "Allow always", "kind": "allow_always"},
        {"option_id": "r1", "name": "Reject once", "kind": "reject_once"},
    ]
    assert _pick_permission_option(options, "allow_once") == "a1"
    assert _pick_permission_option(options, "allow_always") == "a2"
    assert _pick_permission_option(options, "reject_once") == "r1"


def test_pick_permission_option_fallback_by_prefix():
    options = [
        {"option_id": "r1", "name": "Reject", "kind": "reject_once"},
        {"option_id": "a1", "name": "Allow", "kind": "allow_once"},
    ]
    # 精确 kind 不存在时按 allow/reject 大类回退
    assert _pick_permission_option(options, "allow_always") == "a1"
    assert _pick_permission_option(options, "reject_always") == "r1"


def test_pick_permission_option_empty_and_objects():
    assert _pick_permission_option([], "allow_once") is None

    class Opt:
        def __init__(self, option_id, kind):
            self.option_id = option_id
            self.kind = kind

    options = [Opt("x", "allow_once")]
    assert _pick_permission_option(options, "allow_once") == "x"


def test_options_to_dicts():
    class Opt:
        option_id = "o1"
        name = "Allow"
        kind = "allow_once"

    result = _options_to_dicts([Opt(), {"option_id": "o2", "name": "Deny", "kind": "reject_once"}])
    assert result == [
        {"option_id": "o1", "name": "Allow", "kind": "allow_once"},
        {"option_id": "o2", "name": "Deny", "kind": "reject_once"},
    ]
    assert _options_to_dicts([]) == []


def test_content_block_to_dict():
    assert _content_block_to_dict({"type": "text", "text": "hi"}) == {
        "type": "text",
        "text": "hi",
    }
    from acp.schema import TextContentBlock

    dumped = _content_block_to_dict(TextContentBlock(type="text", text="hello"))
    assert dumped.get("text") == "hello"


def test_session_update_to_dict():
    assert _session_update_to_dict({"session_update": "x"}) == {"session_update": "x"}
    from acp.schema import AgentMessageChunk
    from acp.schema import TextContentBlock

    update = AgentMessageChunk(
        session_update="agent_message_chunk",
        content=TextContentBlock(type="text", text="hi"),
    )
    dumped = _session_update_to_dict(update)
    # model_dump(by_alias=True) 输出 camelCase 的 sessionUpdate
    assert dumped.get("sessionUpdate") == "agent_message_chunk"


# ---------------------------------------------------------------------------
# 会话 ACL / 序列化
# ---------------------------------------------------------------------------
def test_check_access_owner_admin_acl():
    manager = AcpSessionManager()
    session = _session(owner_id="owner", acl={"read": ["r1"], "interact": ["i1"]})
    assert manager.check_access(session, "owner", False, "read") is True
    assert manager.check_access(session, "owner", False, "interact") is True
    assert manager.check_access(session, "admin", True, "interact") is True
    assert manager.check_access(session, "system", False, "interact") is True
    assert manager.check_access(session, "r1", False, "read") is True
    assert manager.check_access(session, "r1", False, "interact") is False
    assert manager.check_access(session, "i1", False, "interact") is True
    assert manager.check_access(session, "stranger", False, "read") is False


def test_session_to_dict():
    session = _session(session_id="abc", owner_id="u1")
    session.acp_session_id = "acp-1"
    session.status = "ready"
    d = session.to_dict()
    assert d["session_id"] == "abc"
    assert d["agent_type"] == "claude"
    assert d["owner_id"] == "u1"
    assert d["acp_session_id"] == "acp-1"
    assert d["status"] == "ready"
    assert "closed" not in d


# ---------------------------------------------------------------------------
# 会话管理与权限回填
# ---------------------------------------------------------------------------
def test_manager_get_list_and_close_missing():
    manager = AcpSessionManager()
    session = _session(session_id="s1")
    manager._sessions["s1"] = session
    assert manager.get("s1") is session
    assert manager.get("nope") is None
    assert [s["session_id"] for s in manager.list_sessions()] == ["s1"]


@pytest.mark.asyncio
async def test_close_session_cleans_up():
    manager = AcpSessionManager()
    session = _session(session_id="s1")
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    session.pending_permissions["req1"] = future
    manager._sessions["s1"] = session

    assert await manager.close_session("s1") is True
    assert session.closed is True
    assert session.status == "closed"
    assert future.cancelled()
    assert manager.get("s1") is None
    assert await manager.close_session("s1") is False


def test_resolve_permission():
    manager = AcpSessionManager()
    session = _session()
    loop = asyncio.new_event_loop()
    try:
        future = loop.create_future()
        session.pending_permissions["req1"] = future
        assert manager.resolve_permission(session, "req1", "allow_once") is True
        assert future.done()
        assert future.result() == "allow_once"
        # 未知或已完成的请求返回 False
        assert manager.resolve_permission(session, "req1", "allow_once") is False
        assert manager.resolve_permission(session, "unknown", "allow_once") is False
    finally:
        loop.close()


# ---------------------------------------------------------------------------
# 事件转发
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_emit_and_session_update():
    session = _session(session_id="s1")
    events = []

    async def sender(event):
        events.append(event)

    session.sender = sender
    bridge = AcpClientBridge(session)
    await bridge.session_update("acp-1", {"session_update": "agent_message_chunk"})
    assert len(events) == 1
    assert events[0]["type"] == "session_update"
    assert events[0]["session_id"] == "s1"
    assert events[0]["acp_session_id"] == "acp-1"
    assert events[0]["update"] == {"session_update": "agent_message_chunk"}


@pytest.mark.asyncio
async def test_emit_without_sender_is_noop():
    session = _session()
    bridge = AcpClientBridge(session)
    await bridge.session_update("acp-1", {"session_update": "x"})


@pytest.mark.asyncio
async def test_emit_sender_error_is_swallowed():
    session = _session()

    def bad_sender(event):
        raise RuntimeError("boom")

    session.sender = bad_sender
    bridge = AcpClientBridge(session)
    await bridge.session_update("acp-1", {"session_update": "x"})


# ---------------------------------------------------------------------------
# 权限请求：超时/拒绝路径
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_request_permission_denied_when_no_decision(monkeypatch):
    session = _session()
    bridge = AcpClientBridge(session)
    options = [
        {"option_id": "a1", "name": "Allow", "kind": "allow_once"},
        {"option_id": "r1", "name": "Reject", "kind": "reject_once"},
    ]

    # 不等待 300s：把 wait_for 替换为立即抛 TimeoutError
    async def fake_wait_for(fut, timeout):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)
    resp = await bridge.request_permission("acp-1", {"title": "run"}, options)
    assert resp.outcome.outcome == "selected"
    assert resp.outcome.option_id == "r1"
    assert session.pending_permissions == {}


@pytest.mark.asyncio
async def test_request_permission_allows_when_decision_resolved():
    session = _session()
    bridge = AcpClientBridge(session)
    options = [
        {"option_id": "a1", "name": "Allow", "kind": "allow_once"},
        {"option_id": "r1", "name": "Reject", "kind": "reject_once"},
    ]

    async def resolve_soon():
        while not session.pending_permissions:
            await asyncio.sleep(0)
        req_id = next(iter(session.pending_permissions))
        session.pending_permissions[req_id].set_result("allow_once")

    task = asyncio.ensure_future(resolve_soon())
    resp = await bridge.request_permission("acp-1", {"title": "run"}, options)
    await task
    assert resp.outcome.outcome == "selected"
    assert resp.outcome.option_id == "a1"


# ---------------------------------------------------------------------------
# 网关侧文件读写回退
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_read_text_file_local_fallback(tmp_path):
    session = _session()
    session.process = None  # 无子进程 -> 走网关侧回退
    bridge = AcpClientBridge(session)
    p = tmp_path / "a.txt"
    p.write_text("line1\nline2\nline3\n", encoding="utf-8")

    resp = await bridge.read_text_file("acp-1", str(p))
    assert resp.content == "line1\nline2\nline3\n"

    resp = await bridge.read_text_file("acp-1", str(p), line=2, limit=1)
    assert resp.content == "line2\n"


@pytest.mark.asyncio
async def test_write_text_file_local_fallback(tmp_path):
    session = _session()
    session.process = None
    bridge = AcpClientBridge(session)
    p = tmp_path / "sub" / "b.txt"
    resp = await bridge.write_text_file("acp-1", str(p), "hello")
    assert resp is not None
    assert p.read_text(encoding="utf-8") == "hello"


@pytest.mark.asyncio
async def test_fs_forwarder_used_when_present():
    session = _session()
    session.process = object()  # 非 None，进入转发分支

    async def forwarder(payload, response_type, field):
        assert payload["type"] == "fs_read_request"
        assert response_type == "fs_read_response"
        assert field == "content"
        return "forwarded-content"

    session.fs_forwarder = forwarder
    bridge = AcpClientBridge(session)
    resp = await bridge.read_text_file("acp-1", "/whatever")
    assert resp.content == "forwarded-content"


@pytest.mark.asyncio
async def test_fs_forwarder_error_falls_back(tmp_path):
    session = _session()
    session.process = object()

    async def bad_forwarder(payload, response_type, field):
        raise RuntimeError("forward failed")

    session.fs_forwarder = bad_forwarder
    bridge = AcpClientBridge(session)
    p = tmp_path / "c.txt"
    p.write_text("local", encoding="utf-8")
    resp = await bridge.read_text_file("acp-1", str(p))
    assert resp.content == "local"
