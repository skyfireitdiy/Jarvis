#!/usr/bin/env python3
"""创建 Agent 弹窗「高级选项」候选列表接口的回归测试。

覆盖：
1. ``GET /api/node/master/agent-options`` 返回 ``success=True`` 与 tools/rules 列表；
2. 普通登录用户（无 admin 权限）即可访问；
3. 未登录请求被拒绝；
4. 候选结果进程内缓存（第二次调用不重复扫描）；
5. 跨节点代理路径 ``_dispatch_node_http_request`` 能正确路由 ``/agent-options``。
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from jarvis.jarvis_web_gateway.permission_manager import PermissionManager  # noqa: E402
from jarvis.jarvis_web_gateway.user_manager import UserManager  # noqa: E402
from jarvis.jarvis_utils.config import get_data_dir  # noqa: E402


def _login(client, username, password):
    resp = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True, body
    return {"Authorization": f"Bearer {body['data']['token']}"}


def _make_client(setup=None):
    """创建用户/权限后构造 app 与 TestClient（与 test_permission_checks 一致）。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app

    data_dir = get_data_dir()
    um = UserManager(data_dir)
    pm = PermissionManager(data_dir)
    pm.set_user_manager(um)
    if setup:
        setup(um, pm)
    return TestClient(create_app()), um, pm


def _create_user(um, username, password):
    um.create_user(username, password)
    return um.get_user_by_username(username)


def test_agent_options_returns_tools_and_rules_for_normal_user():
    """普通登录用户即可获取候选列表，且包含内置工具与内置规则。"""

    def setup(um, pm):
        _create_user(um, "alice", "alice-pass-123")

    client, _, _ = _make_client(setup)
    headers = _login(client, "alice", "alice-pass-123")
    resp = client.get("/api/node/master/agent-options", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True, body
    data = body["data"]
    assert isinstance(data["tools"], list)
    assert isinstance(data["rules"], list)
    assert "execute_script" in data["tools"]
    assert any(r.startswith("builtin:") for r in data["rules"])


def test_agent_options_requires_login():
    """未携带凭证的请求应被拒绝。"""
    client, _, _ = _make_client()
    resp = client.get("/api/node/master/agent-options")
    assert resp.status_code in (401, 403), resp.text


def test_agent_options_cached_between_calls():
    """同一 app 实例内候选列表应被缓存，不重复扫描。"""

    def setup(um, pm):
        _create_user(um, "bob", "bob-pass-123")

    client, _, _ = _make_client(setup)
    headers = _login(client, "bob", "bob-pass-123")
    app = client.app
    calls = {"tool": 0, "rule": 0}
    orig_tool = app.state.collect_available_tool_names
    orig_rule = app.state.collect_available_rule_names

    def fake_tool():
        calls["tool"] += 1
        return ["execute_script"]

    def fake_rule():
        calls["rule"] += 1
        return ["builtin:demo"]

    try:
        app.state.collect_available_tool_names = fake_tool
        app.state.collect_available_rule_names = fake_rule
        for _ in range(2):
            resp = client.get("/api/node/master/agent-options", headers=headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["success"] is True
        assert calls == {"tool": 1, "rule": 1}
    finally:
        app.state.collect_available_tool_names = orig_tool
        app.state.collect_available_rule_names = orig_rule


def test_dispatch_node_http_request_routes_agent_options():
    """子节点 dispatcher 应把 GET /agent-options 路由到候选列表接口。"""
    client, _, _ = _make_client()
    dispatch = client.app.state.dispatch_node_http_request
    result = asyncio.run(
        dispatch(
            method="GET",
            path="/agent-options",
            query="",
            headers={},
            body="",
        )
    )
    assert int(result.get("status_code", 200)) == 200
    body = json.loads(result.get("body", "{}"))
    assert body["success"] is True, body
    assert "tools" in body["data"] and "rules" in body["data"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
