# -*- coding: utf-8 -*-
"""gateway_manager 的 get_topology 操作测试。

守护目标：
1. 拓扑必须同时覆盖 Node / Agent / Daemon / 浏览器扩展四类实体；
2. 关系边口径正确：master->子节点、Agent->所在节点、Agent->proxy_node、
   daemon 恒挂 master（仅 master 提供 daemon 连接能力）、ext 按主机名挂同机 daemon；
3. proxy_node 不在节点注册表中时不生成悬空边；
4. mermaid 文本可生成且不含未转义的双引号。

隔离：不发起真实网络请求，直接替换 ``_request_gateway`` 与 ``_list_agents``。
"""
import json
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool  # noqa: E402


def _status_payload() -> Dict[str, Any]:
    return {
        "success": True,
        "data": {
            "node": {"node_id": "master", "node_mode": "master"},
            "version": "7.5.0",
            "nodes": [
                {"node_id": "master", "status": "online", "version": "7.5.0"},
                {"node_id": "worker-a", "status": "online", "version": "7.4.0"},
                {"node_id": "worker-b", "status": "offline", "version": "7.4.0"},
            ],
            "agent_routes": [],
        },
    }


def _agents_payload() -> Dict[str, Any]:
    agents = [
        {
            "agent_id": "agent-1",
            "name": "代码Agent",
            "status": "running",
            "node_id": "worker-a",
            "proxy_node": "worker-b",
        },
        {
            "agent_id": "agent-2",
            "name": "通用Agent",
            "status": "stopped",
            "node_id": "master",
            "proxy_node": "not-registered",
        },
    ]
    return {
        "success": True,
        "stdout": json.dumps({"agents": agents}, ensure_ascii=False),
        "stderr": "",
    }


def _daemon_payload() -> Dict[str, Any]:
    return {
        "success": True,
        "data": {
            "sessions": [
                {
                    "node_id": "daemon-hostA-123",
                    "hostname": "hostA",
                    "name": "hostA",
                    "platform": "Ubuntu",
                    "daemon_version": "v7.5.0",
                }
            ]
        },
    }


def _ext_payload() -> Dict[str, Any]:
    return {
        "success": True,
        "data": {
            "sessions": [
                {
                    "client_id": "ext-abc",
                    "name": "hostA",
                    "extension_version": "7.5.0",
                    "browser_info": {"name": "Edge", "os": "Windows"},
                    "tabs": [{"tab_id": 1}, {"tab_id": 2}],
                }
            ]
        },
    }


@pytest.fixture
def tool(monkeypatch):
    from jarvis.jarvis_tools import gateway_manager as module

    monkeypatch.setattr(module.jglobals, "master_url", "http://127.0.0.1:1")
    instance = GatewayManagerTool()
    responses = {
        "/api/node/status": _status_payload(),
        "/api/daemon/sessions": _daemon_payload(),
        "/api/browser-ext/sessions": _ext_payload(),
    }

    def fake_request(method, path, **kwargs):  # noqa: ARG001
        return responses[path]

    monkeypatch.setattr(instance, "_request_gateway", fake_request)
    monkeypatch.setattr(instance, "_list_agents", _agents_payload)
    return instance


def _topology(tool) -> Dict[str, Any]:
    result = tool.execute({"action": "get_topology"})
    assert result["success"] is True, result["stderr"]
    return json.loads(result["stdout"])


def test_topology_covers_all_entity_types(tool):
    data = _topology(tool)
    assert {n["id"] for n in data["nodes"]} == {"master", "worker-a", "worker-b"}
    assert {a["id"] for a in data["agents"]} == {"agent-1", "agent-2"}
    assert [d["id"] for d in data["daemons"]] == ["daemon-hostA-123"]
    assert [e["id"] for e in data["browser_exts"]] == ["ext-abc"]
    assert data["stats"] == {
        "nodes": 3,
        "agents": 2,
        "running_agents": 1,
        "daemons": 1,
        "browser_exts": 1,
    }


def test_topology_edges(tool):
    data = _topology(tool)
    edges = {(e["from"], e["to"], e["rel"]) for e in data["edges"]}
    # 节点星型连接
    assert ("master", "worker-a", "node_link") in edges
    assert ("master", "worker-b", "node_link") in edges
    # Agent 归属节点
    assert ("worker-a", "agent-1", "runs_on") in edges
    assert ("master", "agent-2", "runs_on") in edges
    # Agent 代理链路（仅对已注册节点生效）
    assert ("agent-1", "worker-b", "proxy") in edges
    assert ("agent-2", "not-registered", "proxy") not in edges
    # daemon 恒挂 master（child 节点不提供 daemon 连接能力）
    assert ("daemon-hostA-123", "master", "daemon_on") in edges
    # 浏览器扩展按主机名挂到同机 daemon
    assert ("ext-abc", "daemon-hostA-123", "ext_on") in edges


def test_daemon_always_belongs_to_master(tool, monkeypatch):
    """daemon 只连 master 网关：即使存在同名子节点，也不挂到子节点上。"""
    payload = _status_payload()
    payload["data"]["nodes"].append(
        {"node_id": "hostA", "status": "online", "version": "7.4.0"}
    )
    monkeypatch.setattr(
        tool,
        "_request_gateway",
        lambda method, path, **kw: {
            "/api/node/status": payload,
            "/api/daemon/sessions": _daemon_payload(),
            "/api/browser-ext/sessions": _ext_payload(),
        }[path],
    )
    data = _topology(tool)
    edges = {(e["from"], e["to"], e["rel"]) for e in data["edges"]}
    assert ("daemon-hostA-123", "master", "daemon_on") in edges
    assert ("daemon-hostA-123", "hostA", "daemon_on") not in edges
    assert data["daemons"][0]["node_id"] == "master"


def test_mermaid_is_generated(tool):
    data = _topology(tool)
    mermaid = data["mermaid"]
    assert mermaid.startswith("graph LR")
    assert "master --> node_worker-a" in mermaid
    assert "node_worker-a --> agent_agent-1" in mermaid
    assert "agent_agent-1 -.代理.-> node_worker-b" in mermaid
    assert "daemon_daemon-hostA-123 --> master" in mermaid
    assert "ext_ext-abc -.-> daemon_daemon-hostA-123" in mermaid
    assert "not-registered" not in mermaid
    # 标签内不应出现裸双引号（除 mermaid 语法自带的外）
    for line in mermaid.splitlines()[1:]:
        assert line.count('"') % 2 == 0


def test_topology_requires_master_url(monkeypatch):
    from jarvis.jarvis_tools import gateway_manager as module

    monkeypatch.setattr(module.jglobals, "master_url", None)
    result = GatewayManagerTool().execute({"action": "get_topology"})
    assert result["success"] is False
    assert "master_url" in result["stderr"]


def test_gateway_error_is_propagated(tool, monkeypatch):
    monkeypatch.setattr(
        tool,
        "_request_gateway",
        lambda method, path, **kw: {"success": False, "error": "boom"},
    )
    result = tool.execute({"action": "get_topology"})
    assert result["success"] is False
    assert "boom" in result["stderr"]
