# -*- coding: utf-8 -*-
"""PluginRegistry 可逆效应测试。

覆盖插件资源（工具/规则）的登记、查询、撤销闭环，以及 ToolRegistry /
RulesManager / uninstall_plugin 的接入。所有测试用临时数据目录隔离，
不污染真实环境。
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _isolate_registry():
    """每个用例前清空 PluginRegistry 全局单例，避免用例间相互污染。"""
    PluginRegistry.instance().clear()
    yield
    PluginRegistry.instance().clear()


class TestPluginRegistry:
    """PluginRegistry 基本登记/查询/撤销。"""

    def test_register_and_query(self):
        pr = PluginRegistry.instance()
        pr.register_tool("p1", "tool_a")
        pr.register_tools("p1", ["tool_b", "tool_c"])
        pr.register_rule("p1", "rule_x")
        pr.register_rule("p2", "rule_y")

        assert pr.get_plugin_tools("p1") == ["tool_a", "tool_b", "tool_c"]
        assert pr.get_plugin_rules("p1") == ["rule_x"]
        assert pr.get_plugin_rules("p2") == ["rule_y"]
        assert set(pr.registered_plugins()) == {"p1", "p2"}
        assert pr.has_plugin("p1")
        assert not pr.has_plugin("nonexistent")

    def test_unregister_plugin_returns_resources(self):
        pr = PluginRegistry.instance()
        pr.register_tool("p1", "tool_a")
        pr.register_rule("p1", "rule_x")

        result = pr.unregister_plugin("p1")
        assert set(result["tools"]) == {"tool_a"}
        assert set(result["rules"]) == {"rule_x"}
        assert not pr.has_plugin("p1")

    def test_clear_tools_only_clears_tools(self):
        pr = PluginRegistry.instance()
        pr.register_tool("p1", "tool_a")
        pr.register_rule("p1", "rule_x")

        pr.clear_tools("p1")
        assert pr.get_plugin_tools("p1") == []
        assert pr.get_plugin_rules("p1") == ["rule_x"]

    def test_clear_rules_only_clears_rules(self):
        pr = PluginRegistry.instance()
        pr.register_tool("p1", "tool_a")
        pr.register_rule("p1", "rule_x")

        pr.clear_rules("p1")
        assert pr.get_plugin_rules("p1") == []
        assert pr.get_plugin_tools("p1") == ["tool_a"]

    def test_revoke_plugin_without_revoker(self):
        """无撤销器时 revoke_plugin 仅清理登记，不抛异常。

        返回值语义（Issue #384 后由声明表驱动）：
        - 有撤销器的扩展点：撤销器未注册 → 0；
        - 无撤销器的扩展点（input_sources / output_sources，由调用方显式撤销）
          → 按登记条目数计为已清理数量，保持既有契约。
        """
        pr = PluginRegistry.instance()
        pr.register_tool("p1", "tool_a")
        pr.register_rule("p1", "rule_x")
        pr.register_platform("p1", "platform_x")
        pr.register_timer_action("p1", "action_x")
        pr.register_audit_sink("p1", "sink_x")
        pr.register_audit_event_type("p1", "event_x")
        pr.register_message_type("p1", "msg_x")
        pr.register_agent_type("p1", "agent_x", entry_point="my_agent_x")

        result = pr.revoke_plugin("p1")
        assert result == {
            "tools": 0,
            "rules": 0,
            "platforms": 0,
            "timer_actions": 0,
            "audit_sinks": 0,
            "audit_event_types": 0,
            "message_types": 0,
            "agent_types": 0,
            "gateway_routes": 0,
            "gateway_middleware": 0,
            "input_sources": 0,
            "output_sources": 0,
            "tool_call_parsers": 0,
            "tool_result_renderers": 0,
            "prompt_segments": 0,
            "context_compressors": 0,
            "message_renderers": 0,
            "approval_policies": 0,
            "session_stores": 0,
            "rule_selectors": 0,
            "tool_filters": 0,
            "task_analysis_hooks": 0,
            "plugin_context": 0,
        }
        assert not pr.has_plugin("p1")

    def test_revoke_plugin_with_revokers(self):
        """有撤销器时 revoke_plugin 调用撤销器并清理登记。"""
        pr = PluginRegistry.instance()
        pr.register_tool("p1", "tool_a")
        pr.register_rule("p1", "rule_x")
        pr.register_platform("p1", "platform_x")
        pr.register_timer_action("p1", "action_x")
        pr.register_audit_sink("p1", "sink_x")
        pr.register_audit_event_type("p1", "event_x")
        pr.register_message_type("p1", "msg_x")
        pr.register_agent_type("p1", "agent_x", entry_point="my_agent_x")
        pr.register_gateway_route("p1", "/api/plugins/x", "GET", handler="/tmp/plugins/p1/routes")
        pr.register_gateway_middleware("p1", "mw_x", handler="/tmp/plugins/p1/middleware")

        revoked = {
            "tools": [],
            "rules": [],
            "platforms": [],
            "timer_actions": [],
            "audit_sinks": [],
            "message_types": [],
            "agent_types": [],
            "gateway": [],
        }

        def tool_revoker(name):
            revoked["tools"].append(name)
            return 1

        def rules_revoker(name):
            revoked["rules"].append(name)
            return 1

        def platform_revoker(name):
            revoked["platforms"].append(name)
            return 1

        def timer_action_revoker(name):
            revoked["timer_actions"].append(name)
            return 1

        def audit_revoker(name):
            revoked["audit_sinks"].append(name)
            return 2

        def message_type_revoker(name):
            revoked["message_types"].append(name)
            return 1

        def agent_type_revoker(name):
            revoked["agent_types"].append(name)
            return 1

        def gateway_revoker(name):
            revoked["gateway"].append(name)
            return 2

        pr.set_tool_revoker(tool_revoker)
        pr.set_rules_revoker(rules_revoker)
        pr.set_platform_revoker(platform_revoker)
        pr.set_timer_action_revoker(timer_action_revoker)
        pr.set_audit_revoker(audit_revoker)
        pr.set_message_type_revoker(message_type_revoker)
        pr.set_agent_type_revoker(agent_type_revoker)
        pr.set_gateway_revoker(gateway_revoker)

        result = pr.revoke_plugin("p1")
        assert result == {
            "tools": 1,
            "rules": 1,
            "platforms": 1,
            "timer_actions": 1,
            "audit_sinks": 2,
            "audit_event_types": 0,
            "message_types": 1,
            "agent_types": 1,
            "gateway_routes": 2,
            "gateway_middleware": 0,
            "input_sources": 0,
            "output_sources": 0,
            "tool_call_parsers": 0,
            "tool_result_renderers": 0,
            "prompt_segments": 0,
            "context_compressors": 0,
            "message_renderers": 0,
            "approval_policies": 0,
            "session_stores": 0,
            "rule_selectors": 0,
            "tool_filters": 0,
            "task_analysis_hooks": 0,
            "plugin_context": 0,
        }
        assert revoked["tools"] == ["p1"]
        assert revoked["rules"] == ["p1"]
        assert revoked["platforms"] == ["p1"]
        assert revoked["timer_actions"] == ["p1"]
        assert revoked["audit_sinks"] == ["p1"]
        assert revoked["message_types"] == ["p1"]
        assert revoked["agent_types"] == ["p1"]
        assert revoked["gateway"] == ["p1"]
        assert not pr.has_plugin("p1")

    def test_register_and_get_platforms(self):
        """登记/查询/清理插件平台。"""
        pr = PluginRegistry.instance()
        pr.register_platform("p1", "platform_x")
        pr.register_platforms("p1", ["platform_y", "platform_z"])
        pr.register_platform("p2", "platform_w")

        assert pr.get_plugin_platforms("p1") == ["platform_x", "platform_y", "platform_z"]
        assert pr.get_plugin_platforms("p2") == ["platform_w"]
        assert pr.get_plugin_platforms("p3") == []
        assert "p1" in pr.registered_plugins()
        assert "p2" in pr.registered_plugins()

        pr.clear_platforms("p1")
        assert pr.get_plugin_platforms("p1") == []
        # clear_platforms 不影响工具/规则登记
        assert pr.has_plugin("p2")

    def test_register_and_get_timer_actions(self):
        """登记/查询/清理插件定时动作。"""
        pr = PluginRegistry.instance()
        pr.register_timer_action("p1", "action_x")
        pr.register_timer_actions("p1", ["action_y", "action_z"])
        pr.register_timer_action("p2", "action_w")

        assert pr.get_plugin_timer_actions("p1") == ["action_x", "action_y", "action_z"]
        assert pr.get_plugin_timer_actions("p2") == ["action_w"]
        assert pr.get_plugin_timer_actions("p3") == []
        assert "p1" in pr.registered_plugins()
        assert "p2" in pr.registered_plugins()

        pr.clear_timer_actions("p1")
        assert pr.get_plugin_timer_actions("p1") == []
        # clear_timer_actions 不影响工具/规则/平台登记
        assert pr.has_plugin("p2")

    def test_register_and_get_agent_types(self):
        """登记/查询/清理插件 Agent 类型。"""
        pr = PluginRegistry.instance()
        pr.register_agent_type(
            "p1", "agent_x", entry_point="my_agent_x", description="desc x"
        )
        pr.register_agent_types(
            "p1",
            [
                {"name": "agent_y", "entry_point": "my_agent_y", "description": "desc y"},
                {"name": "agent_z", "entry_point": "my_agent_z"},
            ],
        )
        pr.register_agent_type("p2", "agent_w", entry_point="my_agent_w")

        assert pr.get_plugin_agent_types("p1") == ["agent_x", "agent_y", "agent_z"]
        assert pr.get_plugin_agent_types("p2") == ["agent_w"]
        assert pr.get_plugin_agent_types("p3") == []
        assert pr.get_plugin_agent_type_entry_point("p1", "agent_x") == "my_agent_x"
        assert pr.get_plugin_agent_type_description("p1", "agent_x") == "desc x"
        assert pr.get_plugin_agent_type_entry_point("p1", "agent_y") == "my_agent_y"
        assert pr.get_plugin_agent_type_entry_point("p1", "agent_z") == "my_agent_z"
        assert pr.get_plugin_agent_type_entry_point("p1", "nonexistent") == ""
        assert "p1" in pr.registered_plugins()
        assert "p2" in pr.registered_plugins()

        pr.clear_agent_types("p1")
        assert pr.get_plugin_agent_types("p1") == []
        # clear_agent_types 不影响其它登记
        assert pr.has_plugin("p2")

    def test_register_agent_types_skips_invalid(self):
        """register_agent_types 跳过缺 name 的条目。"""
        pr = PluginRegistry.instance()
        pr.register_agent_types(
            "p1",
            [
                {"entry_point": "no_name"},
                {"name": "ok", "entry_point": "my_ok"},
            ],
        )
        assert pr.get_plugin_agent_types("p1") == ["ok"]
        assert pr.get_plugin_agent_type_entry_point("p1", "ok") == "my_ok"

    def test_register_and_get_gateway(self):
        """登记/查询/清理插件网关路由与中间件。"""
        pr = PluginRegistry.instance()
        pr.register_gateway_route(
            "p1", "/api/plugins/x", "GET", handler="/tmp/plugins/p1/routes"
        )
        pr.register_gateway_routes(
            "p1",
            [
                {"path": "/api/plugins/y", "method": "post", "handler": "/tmp/plugins/p1/routes2"},
                {"method": "PUT"},  # 缺 path，跳过
            ],
        )
        pr.register_gateway_middleware(
            "p1", "mw_x", handler="/tmp/plugins/p1/middleware"
        )
        pr.register_gateway_middleware_list(
            "p1",
            [
                {"name": "mw_y", "handler": "/tmp/plugins/p1/middleware2"},
                {"handler": "/tmp/plugins/p1/middleware3"},  # 缺 name，跳过
            ],
        )
        pr.register_gateway_route(
            "p2", "/api/plugins/w", "GET", handler="/tmp/plugins/p2/routes"
        )

        assert pr.get_plugin_gateway_routes("p1") == [
            "GET /api/plugins/x",
            "POST /api/plugins/y",
        ]
        assert pr.get_plugin_gateway_routes("p2") == ["GET /api/plugins/w"]
        assert pr.get_plugin_gateway_routes("p3") == []
        assert pr.get_plugin_gateway_route("p1", "GET /api/plugins/x") == {
            "path": "/api/plugins/x",
            "method": "GET",
            "handler": "/tmp/plugins/p1/routes",
        }
        assert pr.get_plugin_gateway_middleware("p1") == ["mw_x", "mw_y"]
        assert pr.get_plugin_gateway_middleware("p2") == []
        assert pr.get_plugin_gateway_middleware_handler("p1", "mw_x") == (
            "/tmp/plugins/p1/middleware"
        )
        assert pr.get_plugin_gateway_middleware_handler("p1", "nonexistent") == ""
        assert "p1" in pr.registered_plugins()
        assert "p2" in pr.registered_plugins()

        pr.clear_gateway_routes("p1")
        assert pr.get_plugin_gateway_routes("p1") == []
        # clear_gateway_routes 不影响中间件登记
        assert pr.get_plugin_gateway_middleware("p1") == ["mw_x", "mw_y"]
        pr.clear_gateway_middleware("p1")
        assert pr.get_plugin_gateway_middleware("p1") == []
        # 清空后仅剩 p2 登记
        assert pr.has_plugin("p2")

    def test_singleton(self):
        assert PluginRegistry.instance() is PluginRegistry.instance()


def _make_plugin_tool(tmp_path, plugin_name, tool_name):
    """在临时数据目录下构造一个插件工具文件。"""
    tool_dir = tmp_path / "plugins" / plugin_name / "tools"
    tool_dir.mkdir(parents=True, exist_ok=True)
    tool_file = tool_dir / f"{tool_name}.py"
    tool_file.write_text(
        f"# -*- coding: utf-8 -*-\n"
        f"class {tool_name}:\n"
        f'    name = "{tool_name}"\n'
        f'    description = "plugin tool"\n'
        f'    parameters = {{"type": "object", "properties": {{}}, "required": []}}\n'
        f"    def execute(self, **kwargs):\n"
        f'        return {{"success": True}}\n',
        encoding="utf-8",
    )
    return str(tool_file)


def _make_plugin_rule(tmp_path, plugin_name, rule_name):
    """在临时数据目录下构造一个插件规则文件。"""
    rule_dir = tmp_path / "plugins" / plugin_name / "rules"
    rule_dir.mkdir(parents=True, exist_ok=True)
    rule_file = rule_dir / f"{rule_name}.md"
    rule_file.write_text(
        f"---\nname: {rule_name}\ndescription: plugin rule\n---\n# {rule_name}\n",
        encoding="utf-8",
    )
    return str(rule_dir)


class TestToolRegistryIntegration:
    """ToolRegistry 对插件工具的登记与撤销。"""

    def test_register_and_unregister_plugin_tool(self, tmp_path, monkeypatch):
        monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
        tool_file = _make_plugin_tool(tmp_path, "demo_plugin", "demo_tool")

        from jarvis.jarvis_tools.registry import ToolRegistry

        tr = ToolRegistry.__new__(ToolRegistry)
        tr.tools = {}
        tr._all_tools = {}
        tr._builtin_tool_names = set()
        tr._external_tool_sources = {}
        tr._required_tools = []

        assert tr.register_tool_by_file(tool_file)
        pr = PluginRegistry.instance()
        assert pr.get_plugin_tools("demo_plugin") == ["demo_tool"]
        assert "demo_tool" in tr.tools

        # 撤销
        count = tr.unregister_tools_by_plugin("demo_plugin")
        assert count == 1
        assert "demo_tool" not in tr.tools
        assert pr.get_plugin_tools("demo_plugin") == []

    def test_builtin_tool_not_affected(self, tmp_path, monkeypatch):
        """撤销插件工具不影响内置工具。"""
        monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
        tool_file = _make_plugin_tool(tmp_path, "demo_plugin", "demo_tool")

        from jarvis.jarvis_tools.registry import ToolRegistry

        tr = ToolRegistry.__new__(ToolRegistry)
        tr.tools = {}
        tr._all_tools = {}
        tr._builtin_tool_names = {"builtin_tool"}
        tr._external_tool_sources = {}
        tr._required_tools = []

        # 模拟内置工具
        tr.tools["builtin_tool"] = object()
        tr._all_tools["builtin_tool"] = object()

        assert tr.register_tool_by_file(tool_file)
        tr.unregister_tools_by_plugin("demo_plugin")
        # 内置工具仍在
        assert "builtin_tool" in tr.tools


class TestRulesManagerIntegration:
    """RulesManager 对插件规则的登记与撤销。"""

    def test_register_and_unregister_plugin_rule(self, tmp_path, monkeypatch):
        monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
        rule_dir = _make_plugin_rule(tmp_path, "demo_plugin", "demo_rule")

        from jarvis.jarvis_utils.config import set_global_config_data, set_config
        from jarvis.jarvis_agent.rules_manager import RulesManager

        # 构造完整规则目录结构（central + project + rules_load_dirs），
        # 使 config 前缀索引正确对应插件规则目录。
        project_dir = tmp_path / "proj"
        (project_dir / ".jarvis" / "rules").mkdir(parents=True, exist_ok=True)
        central_dir = tmp_path / "central"
        (central_dir / "rules").mkdir(parents=True, exist_ok=True)
        set_global_config_data({"rules_load_dirs": [rule_dir]})
        set_config("central_rules_repo", str(central_dir))

        rm = RulesManager(str(project_dir))
        assert rm.load_rule("config1:demo_rule.md")
        pr = PluginRegistry.instance()
        assert pr.get_plugin_rules("demo_plugin") == ["config1:demo_rule.md"]

        # 撤销
        count = rm.unregister_rules_by_plugin("demo_plugin")
        assert count == 1
        assert "config1:demo_rule.md" not in rm.loaded_rules
        assert pr.get_plugin_rules("demo_plugin") == []

    def test_non_plugin_rule_not_registered(self, tmp_path, monkeypatch):
        """非插件来源的规则不登记到 PluginRegistry。"""
        monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
        project_dir = tmp_path / "proj"
        project_rules = project_dir / ".jarvis" / "rules"
        project_rules.mkdir(parents=True, exist_ok=True)
        (project_rules / "proj_rule.md").write_text("# Proj Rule\n", encoding="utf-8")

        from jarvis.jarvis_utils.config import set_global_config_data
        from jarvis.jarvis_agent.rules_manager import RulesManager

        set_global_config_data({})
        rm = RulesManager(str(project_dir))
        assert rm.load_rule("project:proj_rule.md")
        pr = PluginRegistry.instance()
        # 项目规则路径不在 plugins/ 下，不应登记
        assert pr.get_plugin_rules("demo_plugin") == []
        assert pr.registered_plugins() == []
