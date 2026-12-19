# -*- coding: utf-8 -*-
"""AgentManager.fork_agent 单元测试。

覆盖 fork agent 的核心语义：
1. 不删除原 Agent（与 regenerate_agent 的唯一区别）
2. 新 Agent 默认名称为「原名-fork」，可自定义
3. 透传原 Agent 配置，并以保存的会话文件恢复现场
4. 仅 no_interaction_mode 时保留 task
5. 会话保存失败时 restore_session=False（不阻断流程）
6. Agent 不存在抛 KeyError
"""
from pathlib import Path

import pytest

from jarvis.jarvis_web_gateway.agent_manager import AgentInfo, AgentManager


def _make_manager(tmp_path, monkeypatch, **overrides) -> AgentManager:
    """构造数据目录隔离的 AgentManager，并注入一个 AgentInfo。"""
    data_dir = tmp_path / "jarvis_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))
    monkeypatch.setattr(
        AgentManager,
        "PERSISTENCE_FILE",
        data_dir / "gateway" / ".jarvis_agents.json",
    )
    manager = AgentManager()
    agent = AgentInfo(
        agent_id="agent-src-1",
        agent_type="code_agent",
        pid=0,
        port=10000,
        working_dir=str(tmp_path),
        process=None,
        name="src-agent",
        llm_group="custom_group",
        tool_group="custom_tools",
        proxy_node="node-1",
        owner_id="user-1",
        access_acl={"read": ["user-1"], "interact": ["user-1"]},
        system_prompt="be helpful",
        tool_allow="tool_a",
        tool_deny="tool_b",
        rule_allow="rule_a",
        rule_deny="rule_b",
    )
    for key, value in overrides.items():
        setattr(agent, key, value)
    manager._agents[agent.agent_id] = agent
    return manager


def _patch_create(monkeypatch, created: list):
    """替换 create_agent，记录调用参数并返回伪新 Agent 信息。"""

    def fake_create_agent(**kwargs):
        created.append(kwargs)
        return {"agent_id": "agent-new-1", "name": kwargs.get("name")}

    monkeypatch.setattr(AgentManager, "create_agent", lambda self, **kw: fake_create_agent(**kw))


def test_fork_keeps_source_agent(tmp_path, monkeypatch):
    """fork 后原 Agent 仍存在，新 Agent 名称默认追加 -fork，且会话文件独立。"""
    manager = _make_manager(tmp_path, monkeypatch)
    created: list = []
    _patch_create(monkeypatch, created)
    src_session = tmp_path / "sess_saved_session_src-agent_20260101_000000.json"
    src_session.write_text('{"messages": []}', encoding="utf-8")
    monkeypatch.setattr(
        AgentManager,
        "_save_agent_session",
        lambda self, agent_id, info: str(src_session),
    )

    result = manager.fork_agent("agent-src-1")

    assert result["success"] is True
    assert result["source_agent_id"] == "agent-src-1"
    assert result["new_agent"]["agent_id"] == "agent-new-1"
    # 原 Agent 未被删除
    assert "agent-src-1" in manager._agents
    assert manager._agents["agent-src-1"].name == "src-agent"
    # 新 Agent 默认名称
    assert len(created) == 1
    assert created[0]["name"] == "src-agent-fork"
    # 会话文件已复制为独立副本：路径不同、内容一致、原文件仍在
    fork_session = result["session_file"]
    assert fork_session != str(src_session)
    assert Path(fork_session).is_file()
    assert Path(fork_session).read_text(encoding="utf-8") == '{"messages": []}'
    assert src_session.exists()
    assert created[0]["restore_session"] == fork_session


def test_fork_custom_name_and_config_passthrough(tmp_path, monkeypatch):
    """fork 支持自定义名称，并透传原 Agent 配置。"""
    manager = _make_manager(tmp_path, monkeypatch)
    created: list = []
    _patch_create(monkeypatch, created)
    monkeypatch.setattr(
        AgentManager,
        "_save_agent_session",
        lambda self, agent_id, info: "/tmp/session.json",
    )

    manager.fork_agent("agent-src-1", name="my-fork")

    assert created[0]["name"] == "my-fork"
    assert created[0]["agent_type"] == "code_agent"
    assert created[0]["llm_group"] == "custom_group"
    assert created[0]["tool_group"] == "custom_tools"
    assert created[0]["proxy_node"] == "node-1"
    assert created[0]["owner_id"] == "user-1"
    assert created[0]["access_acl"] == {"read": ["user-1"], "interact": ["user-1"]}
    assert created[0]["system_prompt"] == "be helpful"
    assert created[0]["tool_allow"] == "tool_a"
    assert created[0]["tool_deny"] == "tool_b"
    assert created[0]["rule_allow"] == "rule_a"
    assert created[0]["rule_deny"] == "rule_b"


def test_fork_task_only_kept_in_no_interaction_mode(tmp_path, monkeypatch):
    """仅 no_interaction_mode 时保留 task。"""
    manager = _make_manager(tmp_path, monkeypatch, task="initial task")
    created: list = []
    _patch_create(monkeypatch, created)
    monkeypatch.setattr(
        AgentManager, "_save_agent_session", lambda self, agent_id, info: None
    )

    manager.fork_agent("agent-src-1")
    assert created[0]["task"] is None
    assert created[0]["restore_session"] is False

    manager._agents["agent-src-1"].no_interaction_mode = True
    manager.fork_agent("agent-src-1")
    assert created[1]["task"] == "initial task"


def test_fork_missing_agent_raises_key_error(tmp_path, monkeypatch):
    """Agent 不存在时抛 KeyError。"""
    manager = _make_manager(tmp_path, monkeypatch)
    with pytest.raises(KeyError):
        manager.fork_agent("not-exist")
