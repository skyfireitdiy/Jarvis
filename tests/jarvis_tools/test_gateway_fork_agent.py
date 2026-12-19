# -*- coding: utf-8 -*-
"""gateway_manager 工具 fork_agent 操作测试。

隔离：不发起真实网络请求，替换 _get_master_url / _resolve_node_id / _request_gateway。
覆盖：
1. 单个 agent_id：POST /api/agents/{id}/fork，stdout 含 message/session_file/new_agent
2. 指定 node_id 时作为 query 参数透传
3. 批量 agent_id（list）：逐个分叉，整体成功/失败判定
4. 缺少 agent_id 返回错误
5. 网关返回业务错误时透出错误信息
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool  # noqa: E402


def _make_tool(monkeypatch, requests: list, response=None):
    tool = GatewayManagerTool()
    monkeypatch.setattr(tool, "_get_master_url", lambda action_name="": None)
    monkeypatch.setattr(tool, "_resolve_node_id", lambda agent_id, node_id=None: node_id)

    def fake_request_gateway(method, path, **kwargs):
        requests.append((method, path))
        if response is not None:
            return response
        agent_id = path.split("/")[3]
        return {
            "success": True,
            "data": {
                "success": True,
                "data": {
                    "new_agent": {"agent_id": f"{agent_id}-copy"},
                    "session_file": f"/tmp/{agent_id}.json",
                },
            },
        }

    monkeypatch.setattr(tool, "_request_gateway", fake_request_gateway)
    return tool


def test_fork_agent_single(monkeypatch):
    requests: list = []
    tool = _make_tool(monkeypatch, requests)

    result = tool.execute({"action": "fork_agent", "agent_id": "agent-1"})

    assert result["success"] is True
    assert requests == [("POST", "/api/agents/agent-1/fork")]
    data = json.loads(result["stdout"])
    assert data["session_file"] == "/tmp/agent-1.json"
    assert data["new_agent"] == {"agent_id": "agent-1-copy"}
    assert "forked successfully" in data["message"]


def test_fork_agent_with_node_id(monkeypatch):
    requests: list = []
    tool = _make_tool(monkeypatch, requests)

    result = tool.execute({"action": "fork_agent", "agent_id": "agent-1", "node_id": "worker-a"})

    assert result["success"] is True
    assert requests == [("POST", "/api/agents/agent-1/fork?node_id=worker-a")]


def test_fork_agent_batch(monkeypatch):
    requests: list = []
    tool = _make_tool(monkeypatch, requests)

    result = tool.execute({"action": "fork_agent", "agent_id": ["agent-1", "agent-2"]})

    assert result["success"] is True
    assert len(requests) == 2
    data = json.loads(result["stdout"])
    assert [item["agent_id"] for item in data] == ["agent-1", "agent-2"]
    assert all(item["success"] for item in data)


def test_fork_agent_missing_agent_id(monkeypatch):
    requests: list = []
    tool = _make_tool(monkeypatch, requests)

    result = tool.execute({"action": "fork_agent"})

    assert result["success"] is False
    assert "agent_id is required" in result["stderr"]
    assert requests == []


def test_fork_agent_gateway_error(monkeypatch):
    requests: list = []
    response = {
        "success": True,
        "data": {"success": False, "error": {"message": "Agent not found"}},
    }
    tool = _make_tool(monkeypatch, requests, response=response)

    result = tool.execute({"action": "fork_agent", "agent_id": "agent-x"})

    assert result["success"] is False
    assert "Agent not found" in result["stderr"]
