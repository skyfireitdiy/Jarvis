# -*- coding: utf-8 -*-
"""jarvis_mcp 三个具体客户端的单元测试（不依赖真实 MCP 服务器）"""

import json
import sys
import textwrap
from unittest.mock import MagicMock

import pytest
import requests

from jarvis.jarvis_mcp.sse_mcp_client import SSEMcpClient
from jarvis.jarvis_mcp.stdio_mcp_client import StdioMcpClient
from jarvis.jarvis_mcp.streamable_mcp_client import StreamableMcpClient


def _fake_response(payload=None, *, status=200, headers=None, text=None):
    """构造一个 requests.Response 替身"""
    resp = MagicMock()
    resp.status_code = status
    resp.headers = headers or {"content-type": "application/json"}
    body = payload if payload is not None else {}
    resp.json.return_value = body
    resp.text = text if text is not None else json.dumps(body)
    resp.content = resp.text.encode("utf-8")
    resp.raise_for_status.side_effect = (
        requests.HTTPError("http error") if status >= 400 else None
    )
    return resp


class TestStreamableMcpClient:
    """Streamable HTTP 客户端"""

    def _make_client(self, monkeypatch):
        """构造客户端但跳过 _initialize 的 HTTP 请求"""
        monkeypatch.setattr(StreamableMcpClient, "_initialize", lambda self: None)
        client = StreamableMcpClient({"base_url": "http://example.com"})
        return client

    def test_timeout_config_list_to_tuple(self, monkeypatch):
        client = self._make_client(monkeypatch)
        assert client.timeout == (10, 300)

    def test_custom_timeout(self, monkeypatch):
        monkeypatch.setattr(StreamableMcpClient, "_initialize", lambda self: None)
        client = StreamableMcpClient(
            {"base_url": "http://example.com", "timeout": [5, 60]}
        )
        assert client.timeout == (5, 60)

    def test_send_request_json_response(self, monkeypatch):
        client = self._make_client(monkeypatch)
        resp = _fake_response({"jsonrpc": "2.0", "id": "1", "result": {"ok": True}})
        client.session.post = MagicMock(return_value=resp)

        result = client._send_request("tools/list", {})

        assert result["result"] == {"ok": True}
        resp.close.assert_called_once()
        _, kwargs = client.session.post.call_args
        assert kwargs["timeout"] == client.timeout

    def test_send_request_sse_response(self, monkeypatch):
        client = self._make_client(monkeypatch)
        sse_text = 'data: {"jsonrpc": "2.0", "id": "1", "result": {"ok": 1}}\n\n'
        resp = _fake_response(
            headers={"content-type": "text/event-stream"}, text=sse_text
        )
        client.session.post = MagicMock(return_value=resp)

        result = client._send_request("tools/list", {})

        assert result["result"] == {"ok": 1}
        resp.close.assert_called_once()

    def test_send_request_http_error_closes_response(self, monkeypatch):
        client = self._make_client(monkeypatch)
        resp = _fake_response({"error": "bad"}, status=500, text='{"error": "bad"}')
        client.session.post = MagicMock(return_value=resp)

        with pytest.raises(requests.HTTPError):
            client._send_request("tools/list", {})

        # 异常路径下也必须关闭 response，避免连接泄漏
        resp.close.assert_called_once()

    def test_send_notification_includes_session_header(self, monkeypatch):
        client = self._make_client(monkeypatch)
        client.mcp_session_id = "sess-123"
        resp = _fake_response({})
        client.session.post = MagicMock(return_value=resp)

        client._send_notification("notifications/initialized", {})

        assert client.session.headers.get("Mcp-Session-Id") == "sess-123"
        resp.close.assert_called_once()

    def test_send_notification_error_closes_response(self, monkeypatch):
        client = self._make_client(monkeypatch)
        resp = _fake_response({}, status=500)
        client.session.post = MagicMock(return_value=resp)

        with pytest.raises(requests.HTTPError):
            client._send_notification("notifications/initialized", {})

        resp.close.assert_called_once()

    def test_get_tool_list_formats_tools(self, monkeypatch):
        client = self._make_client(monkeypatch)
        client._send_request = MagicMock(
            return_value={
                "result": {
                    "tools": [
                        {
                            "name": "t1",
                            "description": "desc",
                            "inputSchema": {"type": "object", "properties": {}},
                        }
                    ]
                }
            }
        )

        tools = client.get_tool_list()

        assert tools == [
            {
                "name": "t1",
                "description": "desc",
                "parameters": {"type": "object", "properties": {}},
            }
        ]


class TestSSEMcpClient:
    """SSE 客户端：重点验证 id 归一与超时参数"""

    def _make_client(self, monkeypatch):
        """构造客户端但跳过 _initialize 的 SSE 连接"""
        monkeypatch.setattr(SSEMcpClient, "_initialize", lambda self: None)
        return SSEMcpClient({"base_url": "http://example.com"})

    def test_default_timeout(self, monkeypatch):
        client = self._make_client(monkeypatch)
        assert client.timeout == (10, 30)

    def test_custom_timeout(self, monkeypatch):
        monkeypatch.setattr(SSEMcpClient, "_initialize", lambda self: None)
        client = SSEMcpClient({"base_url": "http://example.com", "timeout": [3, 9]})
        assert client.timeout == (3, 9)

    def test_handle_sse_event_int_id_matches_str_pending(self, monkeypatch):
        """服务端返回 int 类型的 id 时，仍能唤醒等待中的请求"""
        import threading

        client = self._make_client(monkeypatch)
        event = threading.Event()
        client.pending_requests["1"] = event

        client._handle_sse_event(
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"ok": True}})
        )

        assert event.is_set()
        assert client.request_results["1"]["result"] == {"ok": True}

    def test_send_request_posts_with_timeout(self, monkeypatch):
        client = self._make_client(monkeypatch)
        client.session_id = "sid"
        client.messages_endpoint = "/messages"
        resp = _fake_response({})
        client.session.post = MagicMock(return_value=resp)

        # 预先设置好响应，让 event.wait 立即返回
        def fake_post(*args, **kwargs):
            client.request_results["1"] = {"result": {"ok": True}}
            client.pending_requests["1"].set()
            return resp

        client.session.post = MagicMock(side_effect=fake_post)

        result = client._send_request("tools/list", {})

        assert result == {"result": {"ok": True}}
        _, kwargs = client.session.post.call_args
        assert kwargs["timeout"] == client.timeout

    def test_send_request_timeout_raises(self, monkeypatch):
        client = self._make_client(monkeypatch)
        client.session_id = "sid"
        client.messages_endpoint = "/messages"
        client.session.post = MagicMock(return_value=_fake_response({}))

        # 缩短等待超时时间，避免测试真的等 30 秒
        import jarvis.jarvis_mcp.sse_mcp_client as mod

        orig_event = mod.threading.Event

        class FastEvent(orig_event):
            def wait(self, timeout=None):
                return False

        monkeypatch.setattr(mod.threading, "Event", FastEvent)

        with pytest.raises(TimeoutError):
            client._send_request("tools/list", {})


class TestStdioMcpClient:
    """Stdio 客户端：用真实子进程（python 脚本）模拟 MCP 服务器"""

    @staticmethod
    def _server_script() -> str:
        return textwrap.dedent(
            """
            import json, sys

            def respond(obj):
                sys.stdout.write(json.dumps(obj) + "\\n")
                sys.stdout.flush()

            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                req = json.loads(line)
                method = req.get("method")
                req_id = req.get("id")
                if method == "initialize":
                    respond({"jsonrpc": "2.0", "id": req_id, "result": {"ok": True}})
                elif method == "tools/list":
                    # 先推一条通知，再返回响应，验证客户端能跳过通知
                    respond({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
                    respond({"jsonrpc": "2.0", "id": req_id, "result": {"tools": []}})
                elif method == "tools/call":
                    respond({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "hello"}]}})
                else:
                    respond({"jsonrpc": "2.0", "id": req_id, "result": {}})
            """
        )

    def _make_client(self):
        return StdioMcpClient(
            {"command": sys.executable, "args": ["-c", self._server_script()]}
        )

    def test_initialize_and_tool_list(self):
        client = self._make_client()
        try:
            tools = client.get_tool_list()
            assert tools == []
        finally:
            client.__del__()

    def test_execute_returns_text(self):
        client = self._make_client()
        try:
            result = client.execute("any_tool", {})
            assert result == {"success": True, "stdout": "hello", "stderr": ""}
        finally:
            client.__del__()

    def test_request_ids_increment(self):
        client = self._make_client()
        try:
            client._send_request("tools/list", {})
            client._send_request("tools/list", {})
            assert client.request_id_counter >= 3
        finally:
            client.__del__()

    def test_timeout_when_server_silent(self):
        """子进程不响应时应超时而不是永久阻塞"""
        script = textwrap.dedent(
            """
            import json, sys, time

            def respond(obj):
                sys.stdout.write(json.dumps(obj) + "\\n")
                sys.stdout.flush()

            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                req = json.loads(line)
                if req.get("method") == "initialize":
                    respond({"jsonrpc": "2.0", "id": req.get("id"), "result": {}})
                else:
                    # 对后续请求故意不响应
                    time.sleep(5)
            """
        )
        client = StdioMcpClient(
            {
                "command": sys.executable,
                "args": ["-c", script],
                "timeout": 1,
            }
        )
        try:
            with pytest.raises(TimeoutError):
                client._send_request("tools/list", {})
        finally:
            client.__del__()
