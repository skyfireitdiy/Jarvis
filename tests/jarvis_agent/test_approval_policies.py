# -*- coding: utf-8 -*-
"""approval_policies 扩展点（Issue #382）测试。

覆盖：
- 策略注册 / 查询 / 撤销 / 优先级排序
- match.tool 精确 / fnmatch 通配 / 缺省匹配全部
- fail-closed 汇总语义（deny > ask > allow > log_only；全部 None 不干预）
- 异常隔离与非法返回值（非 dict / 非法 decision）
- 目录加载（POLICY + evaluate 约定 / register_approval_policies 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何策略时 evaluate 返回 None（保证无插件时行为不变）
- 执行点辅助：allow/deny/ask/log_only 分流、ask 超时按 deny、审计记录
"""

import textwrap

import pytest

from jarvis.jarvis_agent.approval_policies import (
    DECISION_ALLOW,
    DECISION_ASK,
    DECISION_DENY,
    DECISION_LOG_ONLY,
    ApprovalPolicyRegistry,
    evaluate_tool_approval,
    resolve_ask_decision,
)
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空策略注册表与插件登记，保证测试隔离。"""
    ApprovalPolicyRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    ApprovalPolicyRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个策略模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _patch_dirs(monkeypatch, directory):
    """把插件审批策略目录配置指向测试目录。"""
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_approval_policy_dirs",
        lambda: [str(directory)],
    )


def _policy(decision, **extra):
    """构造返回固定决策的策略函数。"""

    def _evaluate(tool_name, arguments, ctx):
        return {"decision": decision, **extra}

    return _evaluate


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_ALLOW))
    policy = reg.get("p_a")
    assert policy is not None
    assert policy.id == "p_a"
    assert policy.priority == 100
    assert reg.has_policies() is True


def test_register_invalid_priority_falls_back_to_100():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_ALLOW), priority="bad")
    assert reg.get("p_a").priority == 100


def test_unregister():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_ALLOW))
    assert reg.unregister("p_a") is True
    assert reg.unregister("p_a") is False
    assert reg.has_policies() is False


def test_list_policies_sorted_by_priority_then_id():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_b", _policy(DECISION_ALLOW), priority=10)
    reg.register("p_a", _policy(DECISION_ALLOW), priority=10)
    reg.register("p_c", _policy(DECISION_ALLOW), priority=5)
    ids = [item["id"] for item in reg.list_policies()]
    assert ids == ["p_c", "p_a", "p_b"]


# ----------------------------------------------------------------------
# match 匹配
# ----------------------------------------------------------------------
def test_match_tool_exact():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_DENY), match={"tool": "rm_rf"})
    assert reg.evaluate("rm_rf", {}, {})["decision"] == DECISION_DENY
    assert reg.evaluate("ls", {}, {}) is None


def test_match_tool_fnmatch_wildcard():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_ASK), match={"tool": "mcp_*"})
    assert reg.evaluate("mcp_fs_read", {}, {})["decision"] == DECISION_ASK
    assert reg.evaluate("read_file", {}, {}) is None


def test_match_tool_list_patterns():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_ASK), match={"tool": ["git_push", "git_*"]})
    assert reg.evaluate("git_push", {}, {})["decision"] == DECISION_ASK
    assert reg.evaluate("git_commit", {}, {})["decision"] == DECISION_ASK
    assert reg.evaluate("ls", {}, {}) is None


def test_match_missing_means_all_tools():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_LOG_ONLY))
    assert reg.evaluate("anything", {}, {})["decision"] == DECISION_LOG_ONLY


# ----------------------------------------------------------------------
# fail-closed 汇总
# ----------------------------------------------------------------------
def test_no_policies_returns_none():
    reg = ApprovalPolicyRegistry.instance()
    assert reg.has_policies() is False
    assert reg.evaluate("ls", {}, {}) is None


def test_all_none_returns_none():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", lambda tool_name, arguments, ctx: None)
    assert reg.evaluate("ls", {}, {}) is None


def test_deny_wins_over_allow():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_allow", _policy(DECISION_ALLOW), priority=1)
    reg.register("p_deny", _policy(DECISION_DENY), priority=2)
    result = reg.evaluate("ls", {}, {})
    assert result["decision"] == DECISION_DENY
    assert result["policy"] == "p_deny"


def test_ask_wins_over_allow():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_allow", _policy(DECISION_ALLOW), priority=1)
    reg.register("p_ask", _policy(DECISION_ASK), priority=2)
    assert reg.evaluate("ls", {}, {})["decision"] == DECISION_ASK


def test_allow_wins_over_log_only():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_log", _policy(DECISION_LOG_ONLY), priority=1)
    reg.register("p_allow", _policy(DECISION_ALLOW), priority=2)
    assert reg.evaluate("ls", {}, {})["decision"] == DECISION_ALLOW


def test_deny_short_circuits_later_policies():
    calls = []

    def _later(tool_name, arguments, ctx):
        calls.append(tool_name)
        return {"decision": DECISION_ALLOW}

    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_deny", _policy(DECISION_DENY), priority=1)
    reg.register("p_later", _later, priority=2)
    assert reg.evaluate("ls", {}, {})["decision"] == DECISION_DENY
    assert calls == []


def test_policies_evaluated_in_priority_order():
    order = []

    def _make(tag, decision):
        def _evaluate(tool_name, arguments, ctx):
            order.append(tag)
            return {"decision": decision}

        return _evaluate

    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_b", _make("b", DECISION_ALLOW), priority=20)
    reg.register("p_a", _make("a", DECISION_LOG_ONLY), priority=10)
    reg.evaluate("ls", {}, {})
    assert order == ["a", "b"]


# ----------------------------------------------------------------------
# 异常隔离 / 非法返回值
# ----------------------------------------------------------------------
def test_policy_exception_is_isolated():
    def _boom(tool_name, arguments, ctx):
        raise RuntimeError("boom")

    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_boom", _boom, priority=1)
    reg.register("p_allow", _policy(DECISION_ALLOW), priority=2)
    assert reg.evaluate("ls", {}, {})["decision"] == DECISION_ALLOW


def test_invalid_decision_is_skipped():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_bad", _policy("maybe"), priority=1)
    reg.register("p_allow", _policy(DECISION_ALLOW), priority=2)
    assert reg.evaluate("ls", {}, {})["decision"] == DECISION_ALLOW


def test_non_dict_return_is_skipped():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_bad", lambda tool_name, arguments, ctx: "deny", priority=1)
    assert reg.evaluate("ls", {}, {}) is None


def test_decision_normalized_fields():
    reg = ApprovalPolicyRegistry.instance()
    reg.register(
        "p_a",
        _policy(
            DECISION_ASK,
            reason="危险操作",
            timeout=5,
            escalate_sandbox=True,
        ),
    )
    result = reg.evaluate("ls", {}, {})
    assert result == {
        "decision": DECISION_ASK,
        "reason": "危险操作",
        "timeout": 5.0,
        "escalate_sandbox": True,
        "policy": "p_a",
    }


def test_invalid_timeout_becomes_none():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_a", _policy(DECISION_ASK, timeout="oops"))
    assert reg.evaluate("ls", {}, {})["timeout"] is None


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_policies_from_module(tmp_path, monkeypatch):
    policy_dir = tmp_path / "plugins" / "demo" / "policies"
    _write_module(
        policy_dir,
        "dangerous_shell.py",
        """
        POLICY = {
            "id": "demo_dangerous_shell",
            "priority": 5,
            "match": {"tool": "execute_script"},
            "description": "危险命令每次确认",
        }

        def evaluate(tool_name, arguments, ctx):
            script = str((arguments or {}).get("content") or "")
            if "rm -rf" in script:
                return {"decision": "ask", "reason": "包含 rm -rf"}
            return None
        """,
    )
    _patch_dirs(monkeypatch, policy_dir)
    reg = ApprovalPolicyRegistry.instance()
    reg.load_plugin_policies()

    policy = reg.get("demo_dangerous_shell")
    assert policy is not None
    assert policy.priority == 5
    assert policy.plugin == "demo"
    assert reg.get_plugin_policies("demo") == ["demo_dangerous_shell"]
    # 登记到 PluginRegistry（可逆效应）
    assert PluginRegistry.instance().get_plugin_approval_policies("demo") == [
        "demo_dangerous_shell"
    ]
    assert (
        reg.evaluate("execute_script", {"content": "rm -rf /"}, {})["decision"]
        == DECISION_ASK
    )
    assert reg.evaluate("execute_script", {"content": "ls"}, {}) is None
    assert reg.evaluate("read_file", {"content": "rm -rf /"}, {}) is None


def test_load_plugin_policies_from_factory(tmp_path, monkeypatch):
    policy_dir = tmp_path / "plugins" / "demo" / "policies"
    _write_module(
        policy_dir,
        "multi.py",
        """
        def _allow(tool_name, arguments, ctx):
            return {"decision": "allow"}

        def _log(tool_name, arguments, ctx):
            return {"decision": "log_only"}

        def register_approval_policies():
            return [
                ("demo_allow", _allow, 1, {"tool": "read_*"}),
                ("demo_log", _log),
            ]
        """,
    )
    _patch_dirs(monkeypatch, policy_dir)
    reg = ApprovalPolicyRegistry.instance()
    reg.load_plugin_policies()
    assert sorted(reg.get_plugin_policies("demo")) == ["demo_allow", "demo_log"]
    assert reg.evaluate("read_file", {}, {})["decision"] == DECISION_ALLOW
    assert reg.evaluate("write_file", {}, {})["decision"] == DECISION_LOG_ONLY


def test_load_plugin_policies_skips_invalid_module(tmp_path, monkeypatch):
    policy_dir = tmp_path / "plugins" / "demo" / "policies"
    _write_module(policy_dir, "broken.py", "raise RuntimeError('boom')\n")
    _write_module(policy_dir, "no_evaluate.py", "POLICY = {'id': 'x'}\n")
    _write_module(policy_dir, "__init__.py", "")
    _write_module(
        policy_dir,
        "good.py",
        """
        POLICY = {"id": "demo_good"}

        def evaluate(tool_name, arguments, ctx):
            return {"decision": "allow"}
        """,
    )
    _patch_dirs(monkeypatch, policy_dir)
    reg = ApprovalPolicyRegistry.instance()
    reg.load_plugin_policies()
    assert reg.get_plugin_policies("demo") == ["demo_good"]


def test_reload_plugin_policies_replaces_old(tmp_path, monkeypatch):
    policy_dir = tmp_path / "plugins" / "demo" / "policies"
    _write_module(
        policy_dir,
        "p.py",
        """
        POLICY = {"id": "demo_p"}

        def evaluate(tool_name, arguments, ctx):
            return {"decision": "allow"}
        """,
    )
    _patch_dirs(monkeypatch, policy_dir)
    reg = ApprovalPolicyRegistry.instance()
    reg.load_plugin_policies()
    # 改写模块实现后重载，应指向新实现且不重复注册
    _write_module(
        policy_dir,
        "p.py",
        """
        POLICY = {"id": "demo_p"}

        def evaluate(tool_name, arguments, ctx):
            return {"decision": "deny", "reason": "v2"}
        """,
    )
    reg.reload_plugin_policies()
    assert reg.get_plugin_policies("demo") == ["demo_p"]
    assert reg.evaluate("ls", {}, {})["decision"] == DECISION_DENY


def test_unregister_policies_by_plugin(tmp_path, monkeypatch):
    policy_dir = tmp_path / "plugins" / "demo" / "policies"
    _write_module(
        policy_dir,
        "p.py",
        """
        POLICY = {"id": "demo_p"}

        def evaluate(tool_name, arguments, ctx):
            return {"decision": "allow"}
        """,
    )
    _patch_dirs(monkeypatch, policy_dir)
    reg = ApprovalPolicyRegistry.instance()
    reg.load_plugin_policies()
    assert reg.unregister_policies_by_plugin("demo") == 1
    assert reg.has_policies() is False
    assert PluginRegistry.instance().get_plugin_approval_policies("demo") == []


# ----------------------------------------------------------------------
# 执行点辅助
# ----------------------------------------------------------------------
class _FakeAgent:
    """最小 Agent 替身：只提供审计与确认相关属性。"""

    def __init__(self, name="fake", non_interactive=False):
        self.name = name
        self.non_interactive = non_interactive
        self.audit_events = []

    def _audit_log(self, event_type, **data):
        self.audit_events.append((event_type, data))


def test_evaluate_tool_approval_returns_none_without_policies():
    agent = _FakeAgent()
    assert evaluate_tool_approval(agent, "ls", {}) is None
    assert agent.audit_events == []


def test_evaluate_tool_approval_allow_not_audited():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_allow", _policy(DECISION_ALLOW))
    agent = _FakeAgent()
    result = evaluate_tool_approval(agent, "ls", {})
    assert result["decision"] == DECISION_ALLOW
    assert agent.audit_events == []


def test_evaluate_tool_approval_deny_is_audited():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_deny", _policy(DECISION_DENY, reason="禁止"))
    agent = _FakeAgent()
    result = evaluate_tool_approval(agent, "rm_rf", {"path": "/"})
    assert result["decision"] == DECISION_DENY
    assert len(agent.audit_events) == 1
    event_type, data = agent.audit_events[0]
    assert event_type == "tool_approval"
    assert data["decision"] == DECISION_DENY
    assert data["policy"] == "p_deny"


def test_evaluate_tool_approval_log_only_is_audited():
    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_log", _policy(DECISION_LOG_ONLY))
    agent = _FakeAgent()
    assert evaluate_tool_approval(agent, "curl", {})["decision"] == DECISION_LOG_ONLY
    assert len(agent.audit_events) == 1


def test_evaluate_tool_approval_context_contains_agent_info():
    captured = {}

    def _capture(tool_name, arguments, ctx):
        captured.update(ctx)
        return None

    reg = ApprovalPolicyRegistry.instance()
    reg.register("p_capture", _capture)
    agent = _FakeAgent(name="worker")
    evaluate_tool_approval(agent, "ls", {"a": 1})
    assert captured["agent"] is agent
    assert captured["agent_name"] == "worker"
    assert captured["tool_name"] == "ls"
    assert captured["arguments"] == {"a": 1}
    assert "cwd" in captured


def test_resolve_ask_decision_approved(monkeypatch):
    monkeypatch.setattr(
        "jarvis.jarvis_utils.input.user_confirm",
        lambda tip, default=True, timeout=None: True,
    )
    agent = _FakeAgent()
    decision = {"decision": DECISION_ASK, "reason": "x", "timeout": 3.0}
    assert resolve_ask_decision(agent, "ls", decision) is True
    assert agent.audit_events == []


def test_resolve_ask_decision_timeout_fails_closed(monkeypatch):
    def _timeout(tip, default=True, timeout=None):
        raise TimeoutError("timed out waiting for remote confirm")

    monkeypatch.setattr("jarvis.jarvis_utils.input.user_confirm", _timeout)
    agent = _FakeAgent()
    decision = {"decision": DECISION_ASK, "reason": "x", "timeout": 3.0}
    assert resolve_ask_decision(agent, "ls", decision) is False
    assert len(agent.audit_events) == 1
    _, data = agent.audit_events[0]
    assert data["decision"] == DECISION_DENY


def test_resolve_ask_decision_uses_default_timeout(monkeypatch):
    seen = {}

    def _confirm(tip, default=True, timeout=None):
        seen["timeout"] = timeout
        return False

    monkeypatch.setattr("jarvis.jarvis_utils.input.user_confirm", _confirm)
    agent = _FakeAgent()
    resolve_ask_decision(agent, "ls", {"decision": DECISION_ASK})
    assert seen["timeout"] == 60.0


def test_resolve_ask_decision_rejected_is_audited(monkeypatch):
    monkeypatch.setattr(
        "jarvis.jarvis_utils.input.user_confirm",
        lambda tip, default=True, timeout=None: False,
    )
    agent = _FakeAgent()
    decision = {"decision": DECISION_ASK, "reason": "危险", "timeout": 1.0}
    assert resolve_ask_decision(agent, "ls", decision) is False
    _, data = agent.audit_events[0]
    assert "危险" in data["reason"]
