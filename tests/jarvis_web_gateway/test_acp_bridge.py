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
    kwargs.setdefault("working_dir", "/tmp")
    return AcpSession(
        session_id=session_id,
        agent_type="claude",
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
    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    p = tmp_path / "a.txt"
    p.write_text("line1\nline2\nline3\n", encoding="utf-8")

    # 绝对路径（位于工作目录内）
    resp = await bridge.read_text_file("acp-1", str(p))
    assert resp.content == "line1\nline2\nline3\n"

    # 相对路径按 working_dir 解析
    resp = await bridge.read_text_file("acp-1", "a.txt", line=2, limit=1)
    assert resp.content == "line2\n"


@pytest.mark.asyncio
async def test_write_text_file_local_fallback(tmp_path):
    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    # 相对路径，自动创建子目录
    await bridge.write_text_file("acp-1", "sub/b.txt", "hello")
    assert (tmp_path / "sub" / "b.txt").read_text(encoding="utf-8") == "hello"


@pytest.mark.asyncio
async def test_fs_path_escape_rejected(tmp_path):
    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)

    # 相对路径越界
    with pytest.raises(ValueError):
        await bridge.read_text_file("acp-1", "../outside.txt")
    # 绝对路径越界
    with pytest.raises(ValueError):
        await bridge.write_text_file("acp-1", "/etc/passwd", "x")
    # 符号链接逃逸
    link = tmp_path / "link"
    link.symlink_to(tmp_path.parent)
    with pytest.raises(ValueError):
        await bridge.read_text_file("acp-1", "link/outside.txt")


# ---------------------------------------------------------------------------
# 终端能力（terminal/*）
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_terminal_lifecycle(tmp_path):
    from jarvis.jarvis_web_gateway.acp_bridge import _Terminal

    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    resp = await bridge.create_terminal(
        "acp-1", "echo", args=["hello"], cwd=str(tmp_path)
    )
    terminal_id = resp.terminal_id
    assert isinstance(session.terminals[terminal_id], _Terminal)

    # 等待进程退出并读取输出
    exit_resp = await bridge.wait_for_terminal_exit("acp-1", terminal_id)
    assert exit_resp.exit_code == 0
    out = await bridge.terminal_output("acp-1", terminal_id)
    assert "hello" in out.output
    assert out.truncated is False
    assert out.exit_status is not None
    assert out.exit_status.exit_code == 0

    # 释放后从会话表移除，重复释放幂等
    await bridge.release_terminal("acp-1", terminal_id)
    assert terminal_id not in session.terminals
    await bridge.release_terminal("acp-1", terminal_id)


@pytest.mark.asyncio
async def test_terminal_kill_long_running(tmp_path):
    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    resp = await bridge.create_terminal(
        "acp-1", "sleep", args=["30"], cwd=str(tmp_path)
    )
    terminal_id = resp.terminal_id
    await bridge.kill_terminal("acp-1", terminal_id)
    exit_resp = await bridge.wait_for_terminal_exit("acp-1", terminal_id)
    # 被信号终止时 exit_code 为 None，signal 有值
    assert exit_resp.exit_code is None
    assert exit_resp.signal is not None
    await bridge.release_terminal("acp-1", terminal_id)


@pytest.mark.asyncio
async def test_terminal_output_truncated(tmp_path):
    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    resp = await bridge.create_terminal(
        "acp-1",
        "python3",
        args=["-c", "import sys; sys.stdout.write('x' * 10000)"],
        cwd=str(tmp_path),
        output_byte_limit=100,
    )
    terminal_id = resp.terminal_id
    await bridge.wait_for_terminal_exit("acp-1", terminal_id)
    out = await bridge.terminal_output("acp-1", terminal_id)
    assert out.truncated is True
    assert len(out.output.encode("utf-8")) <= 100
    await bridge.release_terminal("acp-1", terminal_id)


@pytest.mark.asyncio
async def test_terminal_cwd_escape_and_invalid(tmp_path):
    session = _session(working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    # cwd 越界
    with pytest.raises(ValueError):
        await bridge.create_terminal("acp-1", "echo", cwd="/etc")
    # 空命令
    with pytest.raises(ValueError):
        await bridge.create_terminal("acp-1", "")
    # 未知 terminal_id
    with pytest.raises(ValueError):
        await bridge.terminal_output("acp-1", "nope")


def test_terminal_append_output_and_exit_status():
    from jarvis.jarvis_web_gateway.acp_bridge import _Terminal

    t = _Terminal(terminal_id="t1", session_id="s1", output_byte_limit=5)
    t.append_output(b"abc")
    assert bytes(t.output) == b"abc"
    assert t.truncated is False
    t.append_output(b"defgh")
    assert bytes(t.output) == b"defgh"
    assert t.truncated is True
    assert t.exit_status() is None
    t.exit_code = 2
    status = t.exit_status()
    assert status.exit_code == 2


# ---------------------------------------------------------------------------
# MCP 消息代理
# ---------------------------------------------------------------------------
class _FakeMcpClient:
    def __init__(self):
        self.calls = []

    def get_tool_list(self):
        return [{"name": "t1"}]

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return {"content": "ok"}

    def get_resource_list(self):
        return [{"uri": "file://a"}]

    def get_resource(self, uri):
        return {"uri": uri, "text": "hi"}


def test_dispatch_mcp_request():
    from jarvis.jarvis_web_gateway.acp_bridge import _dispatch_mcp_request

    client = _FakeMcpClient()
    assert _dispatch_mcp_request(client, "ping", {}) == {}
    assert _dispatch_mcp_request(client, "tools/list", {}) == {"tools": [{"name": "t1"}]}
    assert _dispatch_mcp_request(
        client, "tools/call", {"name": "t1", "arguments": {"a": 1}}
    ) == {"content": "ok"}
    assert client.calls == [("t1", {"a": 1})]
    assert _dispatch_mcp_request(client, "resources/list", {}) == {
        "resources": [{"uri": "file://a"}]
    }
    assert _dispatch_mcp_request(
        client, "resources/read", {"uri": "file://a"}
    ) == {"uri": "file://a", "text": "hi"}
    with pytest.raises(ValueError):
        _dispatch_mcp_request(client, "tools/call", {})
    with pytest.raises(ValueError):
        _dispatch_mcp_request(client, "resources/read", {})
    with pytest.raises(ValueError):
        _dispatch_mcp_request(client, "unknown/method", {})


def test_build_mcp_server_specs(monkeypatch):
    from jarvis.jarvis_web_gateway import acp_bridge

    created = []

    def fake_create(config):
        client = _FakeMcpClient()
        created.append(config)
        return client

    monkeypatch.setattr(acp_bridge, "_create_mcp_client", fake_create)
    servers, clients = acp_bridge._build_mcp_server_specs(
        [
            {"name": "s1", "type": "stdio", "command": "npx", "args": ["-y", "x"], "env": {"K": "V"}},
            {"name": "s2", "type": "sse", "base_url": "http://localhost:1/sse", "headers": {"A": "B"}},
            {"name": "s3", "type": "http", "url": "http://localhost:2/mcp"},
            {"name": "", "type": "stdio", "command": "x"},
            {"name": "s4", "type": "stdio"},
            {"name": "s5", "type": "unknown"},
            "not-a-dict",
        ]
    )
    assert [s.name for s in servers] == ["s1", "s2", "s3"]
    assert set(clients) == {"s1", "s2", "3" if False else "s3"}
    assert len(created) == 3
    # 创建客户端失败时仍保留 ACP server 声明，但不注册客户端
    def bad_create(config):
        raise RuntimeError("boom")

    monkeypatch.setattr(acp_bridge, "_create_mcp_client", bad_create)
    servers, clients = acp_bridge._build_mcp_server_specs(
        [{"name": "s1", "type": "stdio", "command": "npx"}]
    )
    assert len(servers) == 1
    assert clients == {}


def test_create_mcp_client_types(monkeypatch):
    from jarvis.jarvis_web_gateway import acp_bridge

    class FakeStdio:
        def __init__(self, config):
            self.config = config

    class FakeSSE:
        def __init__(self, config):
            self.config = config

    class FakeStreamable:
        def __init__(self, config):
            self.config = config

    import jarvis.jarvis_mcp.stdio_mcp_client as stdio_mod
    import jarvis.jarvis_mcp.sse_mcp_client as sse_mod
    import jarvis.jarvis_mcp.streamable_mcp_client as stream_mod

    monkeypatch.setattr(stdio_mod, "StdioMcpClient", FakeStdio)
    monkeypatch.setattr(sse_mod, "SSEMcpClient", FakeSSE)
    monkeypatch.setattr(stream_mod, "StreamableMcpClient", FakeStreamable)
    assert isinstance(acp_bridge._create_mcp_client({"type": "stdio"}), FakeStdio)
    assert isinstance(acp_bridge._create_mcp_client({"type": "sse"}), FakeSSE)
    assert isinstance(acp_bridge._create_mcp_client({"type": "http"}), FakeStreamable)
    assert isinstance(acp_bridge._create_mcp_client({}), FakeStdio)
    with pytest.raises(ValueError):
        acp_bridge._create_mcp_client({"type": "weird"})


@pytest.mark.asyncio
async def test_mcp_message_unknown_server_and_success_and_error():
    from acp.schema import McpErrorResponse
    from acp.schema import McpResultResponse

    session = _session()
    bridge = AcpClientBridge(session)
    # 未知 server
    resp = await bridge.mcp_message("s1", "r1", "tools/list")
    assert isinstance(resp, McpErrorResponse)
    assert resp.error.code == -32601

    # 正常转发
    client = _FakeMcpClient()
    session.mcp_clients["s1"] = client
    resp = await bridge.mcp_message("s1", "r1", "tools/call", {"name": "t1", "arguments": {}})
    assert isinstance(resp, McpResultResponse)
    assert resp.result == {"content": "ok"}

    # 执行异常 -> McpErrorResponse(-32603)
    class BadClient(_FakeMcpClient):
        def execute(self, name, arguments):
            raise RuntimeError("failed")

    session.mcp_clients["bad"] = BadClient()
    resp = await bridge.mcp_message("bad", "r2", "tools/call", {"name": "t1"})
    assert isinstance(resp, McpErrorResponse)
    assert resp.error.code == -32603


def test_close_mcp_client_terminates_process():
    from jarvis.jarvis_web_gateway.acp_bridge import _close_mcp_client

    class Proc:
        def __init__(self):
            self.terminated = False
            self.killed = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.killed = True

    class Client:
        def __init__(self):
            self.process = Proc()

    client = Client()
    _close_mcp_client(client)
    assert client.process.terminated is True
    assert client.process.killed is False

    # 已退出进程不再终止
    class ExitedProc(Proc):
        def poll(self):
            return 0

    client2 = Client()
    client2.process = ExitedProc()
    _close_mcp_client(client2)
    assert client2.process.terminated is False

    # 有 close() 的客户端也会被调用
    closed = []

    class Closeable:
        def close(self):
            closed.append(True)

    _close_mcp_client(Closeable())
    assert closed == [True]


# ---------------------------------------------------------------------------
# elicitation / auth 状态
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_elicitation_accept_via_resolve():
    session = _session()
    bridge = AcpClientBridge(session)
    events = []

    async def sender(event):
        events.append(event)

    session.sender = sender
    manager = AcpSessionManager()

    async def resolve_soon():
        while not session.pending_elicitations:
            await asyncio.sleep(0)
        req_id = next(iter(session.pending_elicitations))
        assert manager.resolve_elicitation(
            session, req_id, {"action": "accept", "content": {"name": "x"}}
        )

    task = asyncio.ensure_future(resolve_soon())
    resp = await bridge.create_elicitation("your name?", mode={"type": "form"})
    await task
    assert resp.content == {"name": "x"}
    assert events and events[0]["type"] == "elicitation_request"
    assert events[0]["message"] == "your name?"
    assert session.pending_elicitations == {}


@pytest.mark.asyncio
async def test_elicitation_timeout_cancel_decline_other(monkeypatch):
    from acp.schema import CancelElicitationResponse
    from acp.schema import DeclineElicitationResponse
    from acp.schema import OtherElicitationResponse

    session = _session()
    bridge = AcpClientBridge(session)

    async def fake_wait_for(fut, timeout):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)
    resp = await bridge.create_elicitation("q")
    assert isinstance(resp, CancelElicitationResponse)

    monkeypatch.undo()

    async def resolve_with(payload):
        while not session.pending_elicitations:
            await asyncio.sleep(0)
        req_id = next(iter(session.pending_elicitations))
        session.pending_elicitations[req_id].set_result(payload)

    task = asyncio.ensure_future(resolve_with({"action": "decline"}))
    resp = await bridge.create_elicitation("q")
    await task
    assert isinstance(resp, DeclineElicitationResponse)

    task = asyncio.ensure_future(resolve_with({"action": "weird"}))
    resp = await bridge.create_elicitation("q")
    await task
    assert isinstance(resp, OtherElicitationResponse)
    assert resp.action == "weird"


@pytest.mark.asyncio
async def test_auth_status_update_and_complete_elicitation_emit():
    session = _session()
    bridge = AcpClientBridge(session)
    events = []

    async def sender(event):
        events.append(event)

    session.sender = sender
    await bridge.auth_status_update("authenticated", [{"id": "a1"}])
    await bridge.complete_elicitation("el-1")
    assert events[0]["type"] == "auth_status_update"
    assert events[0]["state"] == "authenticated"
    assert events[0]["accounts"] == [{"id": "a1"}]
    assert events[1] == {
        "type": "elicitation_complete",
        "session_id": "s1",
        "elicitation_id": "el-1",
    }


# ---------------------------------------------------------------------------
# 会话级能力（manager 方法，使用 fake connection）
# ---------------------------------------------------------------------------
class _FakeConn:
    def __init__(self):
        self.calls = []

    async def set_session_mode(self, **kwargs):
        self.calls.append(("set_session_mode", kwargs))

    async def set_config_option(self, **kwargs):
        self.calls.append(("set_config_option", kwargs))

        class Resp:
            config_options = [{"id": "c1", "value": "v"}]

        return Resp()

    async def set_session_title(self, **kwargs):
        self.calls.append(("set_session_title", kwargs))

        class Resp:
            title = "new-title"

        return Resp()

    async def session_status(self, **kwargs):
        self.calls.append(("session_status", kwargs))

        class Resp:
            status = "idle"

        return Resp()

    async def session_options(self, **kwargs):
        self.calls.append(("session_options", kwargs))

        class Resp:
            modes = {"currentModeId": "m1", "availableModes": []}
            config_options = []

        return Resp()

    async def fork_session(self, **kwargs):
        self.calls.append(("fork_session", kwargs))

        class Resp:
            session_id = "acp-fork"
            modes = None
            config_options = None

        return Resp()

    async def load_session(self, **kwargs):
        self.calls.append(("load_session", kwargs))

        class Resp:
            modes = None
            config_options = None

        return Resp()

    async def resume_session(self, **kwargs):
        self.calls.append(("resume_session", kwargs))

        class Resp:
            modes = None
            config_options = None

        return Resp()

    async def list_sessions(self, **kwargs):
        self.calls.append(("list_sessions", kwargs))

        class Resp:
            sessions = [{"session_id": "a"}]
            next_cursor = "c2"

        return Resp()

    async def delete_session(self, **kwargs):
        self.calls.append(("delete_session", kwargs))

    async def archive_session(self, **kwargs):
        self.calls.append(("archive_session", kwargs))

    async def unarchive_session(self, **kwargs):
        self.calls.append(("unarchive_session", kwargs))

    async def close_session(self, **kwargs):
        self.calls.append(("close_session", kwargs))

    async def authenticate(self, **kwargs):
        self.calls.append(("authenticate", kwargs))

    async def auth_status(self):
        self.calls.append(("auth_status", {}))

        class Resp:
            state = "authenticated"
            accounts = [{"id": "a1"}]

        return Resp()

    async def list_providers(self):
        self.calls.append(("list_providers", {}))

        class Resp:
            providers = [{"id": "p1"}]

        return Resp()

    async def set_provider(self, **kwargs):
        self.calls.append(("set_provider", kwargs))

    async def disable_provider(self, **kwargs):
        self.calls.append(("disable_provider", kwargs))

    async def logout(self):
        self.calls.append(("logout", {}))


@pytest.mark.asyncio
async def test_manager_session_level_methods():
    manager = AcpSessionManager()
    session = _session()
    session.acp_session_id = "acp-1"
    conn = _FakeConn()
    session.connection = conn
    session.modes = {"currentModeId": "m0"}
    session.config_options = []

    assert await manager.set_session_mode(session, "m1") == {"mode_id": "m1"}
    assert session.modes["currentModeId"] == "m1"

    assert await manager.set_config_option(session, "c1", "v") == {
        "config_options": [{"id": "c1", "value": "v"}]
    }
    assert session.config_options == [{"id": "c1", "value": "v"}]

    assert await manager.set_session_title(session, "t") == {"title": "new-title"}
    assert session.title == "new-title"

    assert await manager.session_status(session) == {"status": "idle"}

    opts = await manager.session_options(session)
    assert opts["modes"]["currentModeId"] == "m1"
    assert session.modes["currentModeId"] == "m1"

    forked = await manager.fork_session(session, cursor_id="cur")
    assert forked["acp_session_id"] == "acp-fork"
    assert conn.calls[-1] == (
        "fork_session",
        {"session_id": "acp-1", "cwd": session.working_dir, "cursor_id": "cur"},
    )

    loaded = await manager.load_session(session, "acp-2")
    assert loaded["acp_session_id"] == "acp-2"
    assert session.acp_session_id == "acp-2"

    resumed = await manager.resume_session(session, "acp-3")
    assert resumed["acp_session_id"] == "acp-3"
    assert session.acp_session_id == "acp-3"

    listed = await manager.list_agent_sessions(session, cursor="c1", archived="true")
    assert listed == {"sessions": [{"session_id": "a"}], "next_cursor": "c2"}

    assert await manager.delete_agent_session(session, "acp-x") == {"deleted": "acp-x"}
    assert await manager.archive_session(session) == {"archived": True}
    assert await manager.archive_session(session, unarchive=True) == {"archived": False}
    assert await manager.close_agent_session(session) == {"closed": True}
    assert await manager.authenticate(session, "oauth") == {"method_id": "oauth"}
    assert await manager.auth_status(session) == {
        "state": "authenticated",
        "accounts": [{"id": "a1"}],
    }
    assert await manager.list_providers(session) == {"providers": [{"id": "p1"}]}
    assert await manager.set_provider(
        session, "p1", "openai", "http://x", {"H": "V"}
    ) == {"provider_id": "p1"}
    assert await manager.disable_provider(session, "p1") == {"provider_id": "p1"}
    assert await manager.logout(session) == {"logged_out": True}


@pytest.mark.asyncio
async def test_manager_session_level_requires_connection():
    manager = AcpSessionManager()
    session = _session()
    with pytest.raises(RuntimeError):
        await manager.set_session_mode(session, "m1")
    session.closed = True
    session.connection = _FakeConn()
    with pytest.raises(RuntimeError):
        await manager.auth_status(session)


def test_resolve_elicitation():
    manager = AcpSessionManager()
    session = _session()
    loop = asyncio.new_event_loop()
    try:
        future = loop.create_future()
        session.pending_elicitations["r1"] = future
        assert manager.resolve_elicitation(session, "r1", {"action": "accept"}) is True
        assert future.result() == {"action": "accept"}
        assert manager.resolve_elicitation(session, "r1", {"action": "accept"}) is False
        assert manager.resolve_elicitation(session, "unknown", {}) is False
    finally:
        loop.close()


@pytest.mark.asyncio
async def test_cleanup_session_closes_terminals_and_mcp(tmp_path):
    manager = AcpSessionManager()
    session = _session(session_id="s1", working_dir=str(tmp_path))
    bridge = AcpClientBridge(session)
    resp = await bridge.create_terminal(
        "acp-1", "sleep", args=["30"], cwd=str(tmp_path)
    )
    terminal_id = resp.terminal_id
    closed = []

    class CloseableMcp:
        def close(self):
            closed.append(True)

    session.mcp_clients["m1"] = CloseableMcp()
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    session.pending_elicitations["e1"] = future
    manager._sessions["s1"] = session

    assert await manager.close_session("s1") is True
    assert session.closed is True
    assert future.cancelled()
    assert session.terminals == {}
    assert session.mcp_clients == {}
    assert closed == [True]
    assert terminal_id not in session.terminals
