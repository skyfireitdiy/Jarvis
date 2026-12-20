# -*- coding: utf-8 -*-
"""角色工坊（role-studio）插件测试。

覆盖：
1. role_profiles：id 校验、角色读写/列举、工具与规则白黑名单过滤、
   apply_role_to_agent（system_prompt / 工具 / 规则裁剪，角色不存在不改动）；
2. pipeline_runner._build_create_agent_kwargs：可选字段提取、additional_args
   合并、role → additional_args、_create_agent_with_retry 透传 role；
3. 插件 api.py：角色 CRUD、工作流 CRUD、导出编排 YAML、运行工作流（mock
   PipelineRunnerTool）、PUBLIC_FUNCTIONS 白名单完整性；
4. --role 参数：AgentManager 保存 role_id 并在初始化后应用角色，
   gateway _build_command 把 additional_args 的 role 转成 --role <id>；
5. 集成：角色 → 工作流 → 导出编排 → 创建 Agent 参数透传。

测试隔离：JARVIS_DATA_DIR 指向 tmp_path，清空 PluginRegistry /
PluginContextRegistry 单例。
"""

import importlib.util
import json
from pathlib import Path

import pytest

_PLUGIN_DIR = Path(__file__).resolve().parents[1]
_API_PATH = _PLUGIN_DIR / "plugin" / "api.py"


def _load_api_module():
    """加载插件私有功能层 api.py（非包内模块，按文件路径加载）。"""
    spec = importlib.util.spec_from_file_location("role_studio_plugin_api", _API_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    """隔离数据目录与全局注册表，避免污染真实 ~/.jarvis 与其它用例。"""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    from jarvis.jarvis_tools.plugin_registry import PluginRegistry
    from jarvis.jarvis_agent.plugin_context import PluginContextRegistry

    PluginRegistry.instance().clear()
    PluginContextRegistry.instance().clear()
    yield tmp_path
    PluginRegistry.instance().clear()
    PluginContextRegistry.instance().clear()


@pytest.fixture
def api():
    return _load_api_module()


# ---------------------------------------------------------------------------
# role_profiles：id 校验 / 读写 / 列举
# ---------------------------------------------------------------------------
class TestRoleProfilesStorage:
    def test_validate_role_id(self):
        from jarvis.jarvis_agent.role_profiles import validate_role_id

        assert validate_role_id("reviewer") is None
        assert validate_role_id("code-review_1.0") is None
        assert validate_role_id("") is not None
        assert validate_role_id("   ") is not None
        assert validate_role_id("../evil") is not None
        assert validate_role_id("a/b") is not None
        assert validate_role_id("-bad") is not None

    def test_load_role_missing_or_invalid(self):
        from jarvis.jarvis_agent.role_profiles import load_role

        assert load_role("nope") is None
        assert load_role("") is None
        assert load_role("../evil") is None

    def test_save_then_load_and_list(self, api):
        from jarvis.jarvis_agent.role_profiles import list_roles, load_role

        r = api.save_role(
            {
                "id": "reviewer",
                "name": "代码审查员",
                "description": "只做审查",
                "system_prompt": "你是严格的代码审查员",
                "tools": {"allow": ["read_code"], "deny": "search_web"},
                "rules": {"allow": ["orchestrator"], "deny": []},
            }
        )
        assert r["success"] is True
        role = load_role("reviewer")
        assert role is not None
        assert role["id"] == "reviewer"
        assert role["name"] == "代码审查员"
        assert role["system_prompt"] == "你是严格的代码审查员"
        assert role["tools"] == {"allow": ["read_code"], "deny": ["search_web"]}
        assert role["rules"] == {"allow": ["orchestrator"], "deny": []}
        assert [x["id"] for x in list_roles()] == ["default", "reviewer"]

    def test_list_roles_sorted(self, api):
        from jarvis.jarvis_agent.role_profiles import list_roles

        api.save_role({"id": "zeta"})
        api.save_role({"id": "alpha"})
        api.save_role({"id": "mid"})
        assert [r["id"] for r in list_roles()] == ["alpha", "default", "mid", "zeta"]

    def test_list_roles_ignores_non_role_keys(self, api):
        from jarvis.jarvis_agent.role_profiles import list_roles

        api.save_role({"id": "a"})
        api.save_workflow({"id": "wf1", "stages": []})
        assert [r["id"] for r in list_roles()] == ["a", "default"]
    def test_default_role_always_present_and_loadable(self):
        from jarvis.jarvis_agent.role_profiles import DEFAULT_ROLE_ID, list_roles, load_role
        roles = list_roles()
        assert [r["id"] for r in roles] == [DEFAULT_ROLE_ID]
        assert roles[0]["builtin"] is True
        role = load_role(DEFAULT_ROLE_ID)
        assert role is not None and role["builtin"] is True
        assert role["tools"] == {"allow": [], "deny": []}
        assert role["rules"] == {"allow": [], "deny": []}


# ---------------------------------------------------------------------------
# role_profiles：白黑名单过滤
# ---------------------------------------------------------------------------
class TestRoleFilters:
    def test_allow_empty_keeps_all_minus_deny(self):
        from jarvis.jarvis_agent.role_profiles import filter_tool_names

        names = ["a", "b", "c"]
        assert filter_tool_names(names, {"allow": [], "deny": ["b"]}) == ["a", "c"]
        assert filter_tool_names(names, {"allow": [], "deny": []}) == names

    def test_allow_non_empty_intersects_preserving_order(self):
        from jarvis.jarvis_agent.role_profiles import filter_tool_names

        names = ["a", "b", "c", "d"]
        assert filter_tool_names(names, {"allow": ["d", "b"], "deny": []}) == [
            "b",
            "d",
        ]
        assert filter_tool_names(names, {"allow": ["a", "b", "c"], "deny": ["b"]}) == [
            "a",
            "c",
        ]

    def test_filter_rule_names_same_semantics(self):
        from jarvis.jarvis_agent.role_profiles import filter_rule_names

        names = ["builtin:x", "builtin:y", "global:z"]
        assert filter_rule_names(names, {"allow": ["builtin:x"], "deny": []}) == [
            "builtin:x"
        ]
        assert filter_rule_names(names, {"allow": [], "deny": ["global:z"]}) == [
            "builtin:x",
            "builtin:y",
        ]

    def test_get_role_filters_normalize(self):
        from jarvis.jarvis_agent.role_profiles import (
            get_role_rule_filter,
            get_role_system_prompt,
            get_role_tool_filter,
        )

        role = {
            "system_prompt": "  ",
            "tools": {"allow": "a, b ,a", "deny": None},
            "rules": "not-a-dict",
        }
        assert get_role_system_prompt(role) is None
        assert get_role_tool_filter(role) == {"allow": ["a", "b"], "deny": []}
        assert get_role_rule_filter(role) == {"allow": [], "deny": []}
        assert get_role_tool_filter(None) == {"allow": [], "deny": []}


# ---------------------------------------------------------------------------
# role_profiles：apply_role_to_agent
# ---------------------------------------------------------------------------
class _FakeToolRegistry:
    """最小 ToolRegistry 替身：tools / _all_tools / _required_tools。"""

    def __init__(self, names):
        self.tools = {n: object() for n in names}
        self._all_tools = dict(self.tools)
        self._required_tools = ["execute_script"]


class _FakeRulesManager:
    """最小 RulesManager 替身：记录 load/unload 调用与已加载集合。"""

    def __init__(self, loaded=()):
        self.loaded_rules = set(loaded)
        self.unload_calls = []
        self.load_calls = []

    def unload_rule(self, name):
        self.unload_calls.append(name)
        self.loaded_rules.discard(name)
        return True

    def load_rule(self, name):
        self.load_calls.append(name)
        self.loaded_rules.add(name)
        return True

    def get_loaded_rules_content(self):
        return "|".join(sorted(self.loaded_rules))


class _FakeAgent:
    def __init__(self, tools, loaded_rules=()):
        self.system_prompt = "default prompt"
        self._setup_calls = 0
        self.output_handler = [_FakeToolRegistry(tools)]
        self.rules_manager = _FakeRulesManager(loaded_rules)
        self.loaded_rules = ""
        self.loaded_rule_names = set()
        self.use_tools = None

    def _setup_system_prompt(self):
        self._setup_calls += 1


class TestApplyRoleToAgent:
    def _save_role(self, api, **payload):
        payload.setdefault("id", "r1")
        r = api.save_role(payload)
        assert r["success"] is True

    def test_missing_role_does_not_touch_agent(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        agent = _FakeAgent(["read_code", "execute_script"])
        assert apply_role_to_agent(agent, "nope") is None
        assert agent.system_prompt == "default prompt"
        assert agent._setup_calls == 0
        assert set(agent.output_handler[0].tools) == {"read_code", "execute_script"}

    def test_empty_role_id_is_noop(self):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        agent = _FakeAgent(["read_code"])
        assert apply_role_to_agent(agent, None) is None
        assert apply_role_to_agent(agent, "") is None
        assert agent.system_prompt == "default prompt"

    def test_system_prompt_override(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, system_prompt="你是审查员")
        agent = _FakeAgent(["read_code"])
        role = apply_role_to_agent(agent, "r1")
        assert role is not None and role["id"] == "r1"
        assert agent.system_prompt == "你是审查员"
        assert agent._setup_calls == 1

    def test_empty_system_prompt_keeps_default(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, system_prompt="")
        agent = _FakeAgent(["read_code"])
        apply_role_to_agent(agent, "r1")
        assert agent.system_prompt == "default prompt"
        assert agent._setup_calls == 0

    def test_tool_filter_keeps_required_tool(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, tools={"allow": ["read_code"], "deny": []})
        agent = _FakeAgent(["read_code", "search_web", "execute_script"])
        apply_role_to_agent(agent, "r1")
        registry = agent.output_handler[0]
        assert set(registry.tools) == {"read_code", "execute_script"}
        assert agent.use_tools is not None
        assert set(agent.use_tools) == {"read_code", "execute_script"}
        # _all_tools 保持全量，便于后续按角色重算
        assert set(registry._all_tools) == {
            "read_code",
            "search_web",
            "execute_script",
        }

    def test_tool_deny_only(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, tools={"allow": [], "deny": ["search_web"]})
        agent = _FakeAgent(["read_code", "search_web", "execute_script"])
        apply_role_to_agent(agent, "r1")
        assert set(agent.output_handler[0].tools) == {"read_code", "execute_script"}

    def test_no_tool_filter_leaves_tools_untouched(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, tools={"allow": [], "deny": []})
        agent = _FakeAgent(["read_code", "search_web"])
        apply_role_to_agent(agent, "r1")
        assert set(agent.output_handler[0].tools) == {"read_code", "search_web"}

    def test_rule_allow_unloads_others_and_keeps_allowed(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, rules={"allow": ["builtin:x"], "deny": []})
        agent = _FakeAgent(["read_code"], loaded_rules=["builtin:y", "builtin:x"])
        apply_role_to_agent(agent, "r1")
        rm = agent.rules_manager
        assert rm.unload_calls == ["builtin:y"]
        assert rm.load_calls == []
        assert agent.loaded_rule_names == {"builtin:x"}
        assert agent.loaded_rules == "builtin:x"

    def test_rule_allow_loads_missing(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, rules={"allow": ["builtin:x", "builtin:z"], "deny": []})
        agent = _FakeAgent(["read_code"], loaded_rules=["builtin:y"])
        apply_role_to_agent(agent, "r1")
        rm = agent.rules_manager
        assert rm.unload_calls == ["builtin:y"]
        assert rm.load_calls == ["builtin:x", "builtin:z"]
        assert agent.loaded_rule_names == {"builtin:x", "builtin:z"}

    def test_rule_deny_only_unloads(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, rules={"allow": [], "deny": ["builtin:y"]})
        agent = _FakeAgent(["read_code"], loaded_rules=["builtin:x", "builtin:y"])
        apply_role_to_agent(agent, "r1")
        rm = agent.rules_manager
        assert rm.unload_calls == ["builtin:y"]
        assert rm.load_calls == []
        assert agent.loaded_rule_names == {"builtin:x"}

    def test_rule_allow_and_deny_conflict_deny_wins(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(api, rules={"allow": ["builtin:x"], "deny": ["builtin:x"]})
        agent = _FakeAgent(["read_code"], loaded_rules=[])
        apply_role_to_agent(agent, "r1")
        rm = agent.rules_manager
        assert rm.load_calls == []
        assert agent.loaded_rule_names == set()

    def test_apply_explicit_overrides_after_role(self, api):
        """显式高级选项在角色之后应用，优先于角色档案。"""
        from jarvis.jarvis_agent.role_profiles import (
            apply_explicit_overrides_to_agent,
            apply_role_to_agent,
        )

        self._save_role(
            api,
            system_prompt="角色提示词",
            tools={"allow": ["read_code", "execute_script"]},
            rules={"allow": ["builtin:a"]},
        )
        agent = _FakeAgent(
            ["read_code", "execute_script", "write_file"], loaded_rules=["builtin:a"]
        )
        apply_role_to_agent(agent, "r1")
        assert agent.system_prompt == "角色提示词"
        assert set(agent.output_handler[0].tools) == {"read_code", "execute_script"}
        assert agent.loaded_rule_names == {"builtin:a"}
        apply_explicit_overrides_to_agent(
            agent,
            system_prompt="显式提示词",
            tool_filter={"allow": ["write_file"], "deny": []},
            rule_filter={"allow": ["builtin:b"], "deny": []},
        )
        assert agent.system_prompt == "显式提示词"
        # execute_script 为必选工具始终保留
        assert set(agent.output_handler[0].tools) == {"write_file", "execute_script"}
        assert agent.loaded_rule_names == {"builtin:b"}
    def test_apply_explicit_overrides_empty_is_noop(self):
        from jarvis.jarvis_agent.role_profiles import (
            apply_explicit_overrides_to_agent,
        )

        agent = _FakeAgent(["read_code"], loaded_rules=["builtin:a"])
        apply_explicit_overrides_to_agent(
            agent,
            system_prompt="  ",
            tool_filter={"allow": [], "deny": []},
            rule_filter={"allow": [], "deny": []},
        )
        assert agent.system_prompt == "default prompt"
        assert agent._setup_calls == 0
        assert set(agent.output_handler[0].tools) == {"read_code"}
        assert agent.rules_manager.loaded_rules == {"builtin:a"}
        assert agent.rules_manager.unload_calls == []
        assert agent.rules_manager.load_calls == []
    def test_agent_without_rules_manager_or_registry(self, api):
        from jarvis.jarvis_agent.role_profiles import apply_role_to_agent

        self._save_role(
            api,
            system_prompt="p",
            tools={"allow": ["read_code"]},
            rules={"allow": ["builtin:x"]},
        )

        class _Bare:
            system_prompt = "default"

        agent = _Bare()
        assert apply_role_to_agent(agent, "r1") is not None
        assert agent.system_prompt == "p"


# ---------------------------------------------------------------------------
# pipeline_runner._build_create_agent_kwargs
# ---------------------------------------------------------------------------
class TestBuildCreateAgentKwargs:
    @pytest.fixture
    def tool(self):
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

        return PipelineRunnerTool()

    def test_none_or_empty_agent_def(self, tool):
        assert tool._build_create_agent_kwargs(None) == {}
        assert tool._build_create_agent_kwargs("not-a-dict") == {}
        assert tool._build_create_agent_kwargs({}) == {}

    def test_empty_fields_omitted(self, tool):
        agent_def = {
            "llm_group": "",
            "tool_group": None,
            "quick_mode": False,
            "restore_session": None,
            "no_interaction_mode": False,
            "access_acl": {},
        }
        assert tool._build_create_agent_kwargs(agent_def) == {}

    def test_non_empty_fields_extracted(self, tool):
        agent_def = {
            "llm_group": "g1",
            "tool_group": "tg",
            "quick_mode": True,
            "restore_session": "sess-1",
            "no_interaction_mode": True,
            "access_acl": {"read": ["u1"]},
        }
        kwargs = tool._build_create_agent_kwargs(agent_def)
        assert kwargs == {
            "llm_group": "g1",
            "tool_group": "tg",
            "quick_mode": True,
            "restore_session": "sess-1",
            "no_interaction_mode": True,
            "access_acl": {"read": ["u1"]},
        }

    def test_role_merged_into_additional_args(self, tool):
        kwargs = tool._build_create_agent_kwargs({"role": " reviewer "})
        assert kwargs == {"additional_args": {"role": "reviewer"}}

    def test_additional_args_dict_merged_with_role(self, tool):
        kwargs = tool._build_create_agent_kwargs(
            {"additional_args": {"foo": "bar"}, "role": "reviewer"}
        )
        assert kwargs == {"additional_args": {"foo": "bar", "role": "reviewer"}}

    def test_additional_args_json_string_parsed(self, tool):
        kwargs = tool._build_create_agent_kwargs(
            {"additional_args": '{"foo": "bar"}', "role": "reviewer"}
        )
        assert kwargs == {"additional_args": {"foo": "bar", "role": "reviewer"}}

    def test_additional_args_invalid_json_ignored(self, tool):
        kwargs = tool._build_create_agent_kwargs({"additional_args": "not-json"})
        assert kwargs == {}

    def test_existing_role_in_additional_args_wins(self, tool):
        kwargs = tool._build_create_agent_kwargs(
            {"additional_args": {"role": "explicit"}, "role": "ignored"}
        )
        assert kwargs == {"additional_args": {"role": "explicit"}}

    def test_empty_role_not_added(self, tool):
        assert tool._build_create_agent_kwargs({"role": ""}) == {}
        assert tool._build_create_agent_kwargs({"role": "  "}) == {}


class TestCreateAgentWithRetryRole:
    def test_role_passed_to_create_agent(self):
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

        captured = {}

        class FakeGW:
            def _create_agent(self, agent_type, working_dir, name, **kwargs):
                captured.update(kwargs)
                return {
                    "success": True,
                    "stdout": json.dumps({"agent_id": "id_x"}),
                    "stderr": "",
                }

        tool = PipelineRunnerTool()
        agent_id, err = tool._create_agent_with_retry(
            FakeGW(),
            "s1",
            ".",
            agent_def={"role": "reviewer", "llm_group": "g1"},
        )
        assert agent_id == "id_x"
        assert err == ""
        assert captured["additional_args"] == {"role": "reviewer"}
        assert captured["llm_group"] == "g1"

    def test_no_agent_def_keeps_old_call(self):
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

        captured = {}

        class FakeGW:
            def _create_agent(self, agent_type, working_dir, name, **kwargs):
                captured.update(kwargs)
                return {
                    "success": True,
                    "stdout": json.dumps({"agent_id": "id_y"}),
                    "stderr": "",
                }

        tool = PipelineRunnerTool()
        agent_id, _ = tool._create_agent_with_retry(FakeGW(), "s1", ".")
        assert agent_id == "id_y"
        assert captured == {}


# ---------------------------------------------------------------------------
# 插件 api.py：角色 CRUD
# ---------------------------------------------------------------------------
class TestPluginRoleCrud:
    def test_save_role_requires_valid_id(self, api):
        assert api.save_role({"id": ""})["success"] is False
        assert api.save_role({"id": "../bad"})["success"] is False

    def test_save_role_normalizes_defaults(self, api):
        r = api.save_role({"id": "r1"})
        assert r["success"] is True
        role = r["data"]["role"]
        assert role == {
            "id": "r1",
            "name": "r1",
            "description": "",
            "system_prompt": "",
            "tools": {"allow": [], "deny": []},
            "rules": {"allow": [], "deny": []},
        }

    def test_save_role_upsert(self, api):
        api.save_role({"id": "r1", "name": "old"})
        api.save_role({"id": "r1", "name": "new"})
        assert api.get_role("r1")["data"]["role"]["name"] == "new"
        assert [r["id"] for r in api.list_roles()["data"]["roles"]] == ["r1", "default"]

    def test_get_role_missing_and_invalid(self, api):
        assert api.get_role("missing")["success"] is False
        assert api.get_role("")["success"] is False

    def test_delete_role(self, api):
        api.save_role({"id": "r1"})
        assert api.delete_role("r1")["success"] is True
        assert api.get_role("r1")["success"] is False
        assert api.delete_role("r1")["success"] is False

    def test_list_roles(self, api):
        api.save_role({"id": "b"})
        api.save_role({"id": "a"})
        roles = api.list_roles()["data"]["roles"]
        assert [r["id"] for r in roles] == ["a", "b", "default"]
        assert roles[-1]["builtin"] is True
    def test_default_role_builtin_and_undeletable(self, api):
        roles = api.list_roles()["data"]["roles"]
        assert [r["id"] for r in roles] == ["default"]
        assert roles[0]["builtin"] is True
        assert api.get_role("default")["data"]["role"]["builtin"] is True
        r = api.delete_role("default")
        assert r["success"] is False
        assert "不可删除" in r["error"]
        assert api.get_role("default")["success"] is True
        assert api.list_roles()["data"]["roles"][0]["id"] == "default"
    def test_default_role_can_create_agent(self, api, monkeypatch):
        captured = {}
        class FakeGW:
            def _create_agent(self, **kwargs):
                captured.update(kwargs)
                return {"success": True, "stdout": json.dumps({"agent_id": "a1"}), "stderr": ""}
        monkeypatch.setattr(
            "jarvis.jarvis_tools.gateway_manager.GatewayManagerTool",
            lambda: FakeGW(),
        )
        r = api.create_agent_from_role(role_id="default", working_dir="/tmp")
        assert r["success"] is True
        assert captured["additional_args"] == {"role": "default"}


# ---------------------------------------------------------------------------
# 插件 api.py：从角色创建 Agent
# ---------------------------------------------------------------------------
class TestPluginCreateAgentFromRole:
    def test_missing_role(self, api):
        r = api.create_agent_from_role(role_id="nope")
        assert r["success"] is False

    def test_invalid_agent_type(self, api):
        api.save_role({"id": "r1"})
        r = api.create_agent_from_role(role_id="r1", agent_type="unknown")
        assert r["success"] is False

    def test_passes_role_additional_args(self, api, monkeypatch):
        api.save_role({"id": "r1", "name": "reviewer"})
        captured = {}

        class FakeGW:
            def _create_agent(self, **kwargs):
                captured.update(kwargs)
                return {
                    "success": True,
                    "stdout": json.dumps({"agent_id": "a1"}),
                    "stderr": "",
                }

        monkeypatch.setattr(
            "jarvis.jarvis_tools.gateway_manager.GatewayManagerTool",
            lambda: FakeGW(),
        )
        r = api.create_agent_from_role(role_id="r1", working_dir="/tmp", task="review")
        assert r["success"] is True
        assert r["data"]["agent"] == {"agent_id": "a1"}
        assert r["data"]["additional_args"] == {"role": "r1"}
        assert captured["name"] == "reviewer"
        assert captured["additional_args"] == {"role": "r1"}
        assert captured["task"] == "review"

    def test_passes_owner_id_from_user_info(self, api, monkeypatch):
        api.save_role({"id": "r1", "name": "reviewer"})
        captured = {}

        class FakeGW:
            def _create_agent(self, **kwargs):
                captured.update(kwargs)
                return {
                    "success": True,
                    "stdout": json.dumps({"agent_id": "a1"}),
                    "stderr": "",
                }

        monkeypatch.setattr(
            "jarvis.jarvis_tools.gateway_manager.GatewayManagerTool",
            lambda: FakeGW(),
        )
        r = api.create_agent_from_role(
            role_id="r1",
            working_dir="/tmp",
            user_info={"user_id": "alice", "username": "alice"},
        )
        assert r["success"] is True
        assert captured["owner_id"] == "alice"

    def test_no_user_info_leaves_owner_none(self, api, monkeypatch):
        api.save_role({"id": "r1"})
        captured = {}

        class FakeGW:
            def _create_agent(self, **kwargs):
                captured.update(kwargs)
                return {
                    "success": True,
                    "stdout": json.dumps({"agent_id": "a1"}),
                    "stderr": "",
                }

        monkeypatch.setattr(
            "jarvis.jarvis_tools.gateway_manager.GatewayManagerTool",
            lambda: FakeGW(),
        )
        r = api.create_agent_from_role(role_id="r1", working_dir="/tmp")
        assert r["success"] is True
        assert captured.get("owner_id") is None

    def test_gateway_failure_reported(self, api, monkeypatch):
        api.save_role({"id": "r1"})

        class FakeGW:
            def _create_agent(self, **kwargs):
                return {"success": False, "stdout": "", "stderr": "boom"}

        monkeypatch.setattr(
            "jarvis.jarvis_tools.gateway_manager.GatewayManagerTool",
            lambda: FakeGW(),
        )
        r = api.create_agent_from_role(role_id="r1", working_dir="/tmp")
        assert r["success"] is False
        assert "boom" in r["error"]


# ---------------------------------------------------------------------------
# 插件 api.py：工作流 CRUD / 导出 / 运行
# ---------------------------------------------------------------------------
class TestPluginWorkflow:
    def _save_wf(self, api):
        return api.save_workflow(
            {
                "id": "wf1",
                "name": "review pipeline",
                "spec": "context",
                "working_dir": ".",
                "stages": [
                    {
                        "stage": "plan",
                        "role": "planner",
                        "task": "break down",
                        "output": "plan.md",
                    },
                    {
                        "stage": "review",
                        "role": "reviewer",
                        "task": "review code",
                        "depends_on": "plan",
                        "output": "review.md",
                    },
                ],
            }
        )

    def test_workflow_crud(self, api):
        r = self._save_wf(api)
        assert r["success"] is True
        wf = r["data"]["workflow"]
        assert wf["stages"][1]["depends_on"] == ["plan"]
        assert api.get_workflow("wf1")["data"]["workflow"]["name"] == "review pipeline"
        assert [w["id"] for w in api.list_workflows()["data"]["workflows"]] == ["wf1"]
        assert api.delete_workflow("wf1")["success"] is True
        assert api.get_workflow("wf1")["success"] is False

    def test_workflow_defaults(self, api):
        r = api.save_workflow({"id": "wf2", "stages": [{"task": "x"}]})
        wf = r["data"]["workflow"]
        assert wf["working_dir"] == "."
        assert wf["default_on_error"] == "abort"
        assert wf["stages"][0]["stage"] == "s1"

    def test_workflow_to_orchestration(self, api):
        self._save_wf(api)
        wf = api.get_workflow("wf1")["data"]["workflow"]
        orch = api._workflow_to_orchestration(wf)
        assert [a["name"] for a in orch["agents"]] == [
            "plan__planner",
            "review__reviewer",
        ]
        assert orch["agents"][0]["role"] == "planner"
        assert orch["agents"][1]["task"] == "review code"
        assert orch["flow"][0] == {
            "stage": "plan",
            "agent": "plan__planner",
            "output": "plan.md",
        }
        assert orch["flow"][1]["depends_on"] == ["plan"]
        assert orch["default_on_error"] == "abort"
        # 未设置 when 的阶段不输出 when 字段
        assert "when" not in orch["flow"][0]
    def test_workflow_when_passthrough(self, api, tmp_path):
        """阶段 when 条件透传到编排 flow，并被 pipeline_runner DAG 接受。"""
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool
        r = api.save_workflow(
            {
                "id": "wf_when",
                "stages": [
                    {"stage": "plan", "role": "planner", "task": "t", "output": "plan.json"},
                    {
                        "stage": "review",
                        "role": "reviewer",
                        "task": "t",
                        "depends_on": ["plan"],
                        "when": "  plan.status == 'completed' && plan.score >= 0.8  ",
                    },
                ],
            }
        )
        assert r["success"] is True
        wf = r["data"]["workflow"]
        assert wf["stages"][1]["when"] == "plan.status == 'completed' && plan.score >= 0.8"
        assert "when" not in wf["stages"][0]
        orch = api._workflow_to_orchestration(wf)
        assert orch["flow"][1]["when"] == "plan.status == 'completed' && plan.score >= 0.8"
        dag = PipelineRunnerTool()._build_dag(
            orch["flow"], {a["name"]: a for a in orch["agents"]}
        )
        assert dag["success"] is True
        assert dag["nodes"][1]["when"] == "plan.status == 'completed' && plan.score >= 0.8"
        assert dag["nodes"][0]["when"] is None

    def test_export_workflow_writes_yaml(self, api, tmp_path):
        self._save_wf(api)
        out = tmp_path / "out" / "wf1.yaml"
        r = api.export_workflow("wf1", str(out))
        assert r["success"] is True
        assert out.is_file()
        import yaml

        data = yaml.safe_load(out.read_text(encoding="utf-8"))
        assert [a["name"] for a in data["agents"]] == [
            "plan__planner",
            "review__reviewer",
        ]
        assert data["flow"][1]["depends_on"] == ["plan"]
        assert r["data"]["orchestration"] == data
        # content 为可直接内联传给 /api/run-orchestration 的 YAML 文本
        assert isinstance(r["data"]["content"], str)
        import yaml as _yaml

        assert _yaml.safe_load(r["data"]["content"]) == data

    def test_export_workflow_default_path(self, api, tmp_path):
        self._save_wf(api)
        r = api.export_workflow("wf1")
        assert r["success"] is True
        expected = tmp_path / "role_studio_workflows" / "wf1.yaml"
        assert Path(r["data"]["file"]) == expected.resolve()
        assert expected.is_file()

    def test_export_workflow_no_stages(self, api):
        api.save_workflow({"id": "empty", "stages": []})
        assert api.export_workflow("empty")["success"] is False

    def test_export_workflow_missing(self, api):
        assert api.export_workflow("nope")["success"] is False

    def test_save_workflow_rejects_unknown_dependency(self, api):
        r = api.save_workflow(
            {
                "id": "wf-bad-dep",
                "stages": [
                    {"stage": "plan", "task": "x"},
                    {"stage": "review", "task": "y", "depends_on": ["nope"]},
                ],
            }
        )
        assert r["success"] is False
        assert "不存在" in r["error"]
        assert api.get_workflow("wf-bad-dep")["success"] is False

    def test_save_workflow_rejects_self_dependency(self, api):
        r = api.save_workflow(
            {
                "id": "wf-self",
                "stages": [{"stage": "plan", "task": "x", "depends_on": ["plan"]}],
            }
        )
        assert r["success"] is False
        assert "自身" in r["error"]

    def test_save_workflow_rejects_dependency_cycle(self, api):
        r = api.save_workflow(
            {
                "id": "wf-cycle",
                "stages": [
                    {"stage": "a", "task": "x", "depends_on": ["b"]},
                    {"stage": "b", "task": "y", "depends_on": ["a"]},
                ],
            }
        )
        assert r["success"] is False
        assert "环" in r["error"]

    def test_exported_yaml_accepted_by_pipeline_dag(self, api, tmp_path):
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

        self._save_wf(api)
        r = api.export_workflow("wf1", str(tmp_path / "wf1.yaml"))
        orch = r["data"]["orchestration"]
        dag = PipelineRunnerTool()._build_dag(
            orch["flow"], {a["name"]: a for a in orch["agents"]}
        )
        assert dag["success"] is True
        assert [n["stage"] for n in dag["nodes"]] == ["plan", "review"]
        assert dag["nodes"][1]["depends_on"] == ["plan"]

    def test_run_workflow_delegates_to_pipeline_runner(self, api, monkeypatch):
        self._save_wf(api)
        captured = {}

        class FakeRunner:
            def execute(self, args):
                captured.update(args)
                return {"success": True, "data": {"ok": True}}

        monkeypatch.setattr(
            "jarvis.jarvis_tools.pipeline_runner.PipelineRunnerTool",
            lambda: FakeRunner(),
        )
        r = api.run_workflow("wf1", working_dir="/tmp", dry_run=True)
        assert r["success"] is True
        assert captured["working_dir"] == "/tmp"
        assert captured["dry_run"] is True
        assert captured["approve"] is False
        assert Path(captured["orchestration_file"]).is_file()

    def test_run_workflow_export_failure(self, api):
        assert api.run_workflow("nope")["success"] is False


# ---------------------------------------------------------------------------
# 工作流 loop（运行时循环）支持
# ---------------------------------------------------------------------------
class TestWorkflowLoop:
    def _save_loop_wf(self, api, loops=None):
        loops = loops if loops is not None else [
            {
                "loop": "refine",
                "body": ["write", "check"],
                "until": 'contains(file("check.md"), "OK")',
                "max_iterations": 3,
            }
        ]
        return api.save_workflow(
            {
                "id": "wf-loop",
                "stages": [
                    {"stage": "setup", "role": "planner", "task": "init", "output": "setup.md"},
                    {"stage": "write", "role": "coder", "task": "write"},
                    {"stage": "check", "role": "reviewer", "task": "check", "depends_on": ["write"]},
                    {"stage": "publish", "role": "planner", "task": "publish", "depends_on": ["check"]},
                ],
                "loops": loops,
            }
        )

    def test_workflow_loop_roundtrip(self, api):
        r = self._save_loop_wf(api)
        assert r["success"] is True
        wf = r["data"]["workflow"]
        assert wf["loops"] == [
            {
                "loop": "refine",
                "body": ["write", "check"],
                "until": 'contains(file("check.md"), "OK")',
                "max_iterations": 3,
            }
        ]
        got = api.get_workflow("wf-loop")["data"]["workflow"]
        assert got["loops"][0]["loop"] == "refine"

    def test_workflow_without_loop_has_no_loops_key(self, api):
        r = api.save_workflow({"id": "wf-plain", "stages": [{"stage": "a", "task": "x"}]})
        assert r["success"] is True
        assert "loops" not in r["data"]["workflow"]

    def test_workflow_loop_to_orchestration(self, api):
        r = self._save_loop_wf(api)
        orch = api._workflow_to_orchestration(r["data"]["workflow"])
        loop_items = [f for f in orch["flow"] if "loop" in f]
        assert loop_items == [
            {
                "loop": "refine",
                "body": ["write", "check"],
                "until": 'contains(file("check.md"), "OK")',
                "max_iterations": 3,
            }
        ]

    def test_workflow_loop_accepted_by_pipeline_dag(self, api):
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool
        r = self._save_loop_wf(api)
        orch = api._workflow_to_orchestration(r["data"]["workflow"])
        dag = PipelineRunnerTool()._build_dag(
            orch["flow"], {a["name"]: a for a in orch["agents"]}
        )
        assert dag["success"] is True
        nodes = {n["stage"]: n for n in dag["nodes"]}
        assert nodes["refine"]["kind"] == "loop"
        assert nodes["refine"]["depends_on"] == ["setup"]
        assert [b["stage"] for b in nodes["refine"]["body_stages"]] == ["write", "check"]
        assert nodes["publish"]["depends_on"] == ["refine"]

    def test_export_workflow_with_loop(self, api, tmp_path):
        import yaml
        self._save_loop_wf(api)
        out = tmp_path / "wf-loop.yaml"
        r = api.export_workflow("wf-loop", str(out))
        assert r["success"] is True
        data = yaml.safe_load(out.read_text(encoding="utf-8"))
        assert any(f.get("loop") == "refine" for f in data["flow"])

    def test_loop_rejects_unknown_body_stage(self, api):
        r = self._save_loop_wf(
            api,
            loops=[{"loop": "L", "body": ["ghost"], "until": "x", "max_iterations": 2}],
        )
        assert r["success"] is False
        assert "不存在" in r["error"]

    def test_loop_rejects_empty_body(self, api):
        r = self._save_loop_wf(
            api, loops=[{"loop": "L", "body": [], "until": "x", "max_iterations": 2}]
        )
        assert r["success"] is False
        assert "body" in r["error"]

    def test_loop_rejects_missing_until(self, api):
        r = self._save_loop_wf(
            api, loops=[{"loop": "L", "body": ["write"], "until": "", "max_iterations": 2}]
        )
        assert r["success"] is False
        assert "until" in r["error"]

    def test_loop_rejects_bad_max_iterations(self, api):
        r = self._save_loop_wf(
            api,
            loops=[{"loop": "L", "body": ["write"], "until": "x", "max_iterations": 0}],
        )
        assert r["success"] is False
        assert "max_iterations" in r["error"]

    def test_loop_rejects_name_conflict_with_stage(self, api):
        r = self._save_loop_wf(
            api,
            loops=[{"loop": "write", "body": ["write"], "until": "x", "max_iterations": 2}],
        )
        assert r["success"] is False
        assert "冲突" in r["error"]

    def test_loop_rejects_duplicate_name(self, api):
        r = self._save_loop_wf(
            api,
            loops=[
                {"loop": "L", "body": ["write"], "until": "x", "max_iterations": 2},
                {"loop": "L", "body": ["check"], "until": "y", "max_iterations": 2},
            ],
        )
        assert r["success"] is False
        assert "重复" in r["error"]

    def test_loop_rejects_stage_in_multiple_loops(self, api):
        r = self._save_loop_wf(
            api,
            loops=[
                {"loop": "L1", "body": ["write"], "until": "x", "max_iterations": 2},
                {"loop": "L2", "body": ["write"], "until": "y", "max_iterations": 2},
            ],
        )
        assert r["success"] is False
        assert "多个 loop" in r["error"]

    def test_loop_rejects_body_stage_depends_outside(self, api):
        r = self._save_loop_wf(
            api,
            loops=[{"loop": "L", "body": ["check"], "until": "x", "max_iterations": 2}],
        )
        assert r["success"] is False
        assert "body 外" in r["error"]


# ---------------------------------------------------------------------------
# 插件 api.py：可用工具/规则 + PUBLIC_FUNCTIONS 白名单
# ---------------------------------------------------------------------------
class TestPluginMetadata:
    def test_public_functions_whitelist(self, api):
        expected = {
            "list_roles",
            "get_role",
            "save_role",
            "delete_role",
            "create_agent_from_role",
            "list_workflows",
            "get_workflow",
            "save_workflow",
            "delete_workflow",
            "export_workflow",
            "run_workflow",
            "get_available_tools",
            "get_available_rules",
        }
        assert set(api.PUBLIC_FUNCTIONS) == expected
        for name in expected:
            assert callable(getattr(api, name))

    def test_public_functions_excludes_internal(self, api):
        for name in api.PUBLIC_FUNCTIONS:
            assert not name.startswith("_")

    def test_get_available_tools(self, api):
        r = api.get_available_tools()
        assert r["success"] is True
        assert "execute_script" in r["data"]["tools"]

    def test_get_available_rules(self, api):
        r = api.get_available_rules()
        assert r["success"] is True
        assert isinstance(r["data"]["rules"], list)


# ---------------------------------------------------------------------------
# --role 参数：AgentManager / gateway 命令
# ---------------------------------------------------------------------------
class TestRoleCliWiring:
    def test_agent_manager_stores_role_id(self):
        from jarvis.jarvis_agent.agent_manager import AgentManager

        mgr = AgentManager(role_id="reviewer")
        assert mgr.role_id == "reviewer"
        assert AgentManager().role_id is None

    def test_agent_manager_initialize_applies_role(self, monkeypatch):
        from jarvis.jarvis_agent import agent_manager as am

        applied = {}

        class FakeAgent:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        monkeypatch.setattr(am, "Agent", FakeAgent)
        monkeypatch.setattr(
            "jarvis.jarvis_agent.role_profiles.apply_role_to_agent",
            lambda agent, role_id: applied.update(agent=agent, role_id=role_id),
        )
        mgr = am.AgentManager(role_id="reviewer")
        agent = mgr.initialize()
        assert applied["agent"] is agent
        assert applied["role_id"] == "reviewer"

    def test_agent_manager_explicit_overrides_after_role(self, monkeypatch):
        from jarvis.jarvis_agent import agent_manager as am

        calls = []

        class FakeAgent:
            def __init__(self, **kwargs):
                pass

        monkeypatch.setattr(am, "Agent", FakeAgent)
        monkeypatch.setattr(
            "jarvis.jarvis_agent.role_profiles.apply_role_to_agent",
            lambda agent, role_id: calls.append(("role", role_id)),
        )
        monkeypatch.setattr(
            "jarvis.jarvis_agent.role_profiles.apply_explicit_overrides_to_agent",
            lambda agent, **kwargs: calls.append(("override", kwargs)),
        )
        mgr = am.AgentManager(
            role_id="reviewer",
            system_prompt="显式提示词",
            tool_allow="read_code",
            tool_deny="write_file",
            rule_allow="builtin:a",
            rule_deny="builtin:b",
        )
        mgr.initialize()
        assert calls[0] == ("role", "reviewer")
        assert calls[1][0] == "override"
        kwargs = calls[1][1]
        assert kwargs["system_prompt"] == "显式提示词"
        assert kwargs["tool_filter"] == {"allow": "read_code", "deny": "write_file"}
        assert kwargs["rule_filter"] == {"allow": "builtin:a", "deny": "builtin:b"}
    def test_agent_manager_initialize_without_role(self, monkeypatch):
        from jarvis.jarvis_agent import agent_manager as am

        calls = []

        class FakeAgent:
            def __init__(self, **kwargs):
                pass

        monkeypatch.setattr(am, "Agent", FakeAgent)
        monkeypatch.setattr(
            "jarvis.jarvis_agent.role_profiles.apply_role_to_agent",
            lambda agent, role_id: calls.append(role_id),
        )
        am.AgentManager().initialize()
        assert calls == []

    def test_code_agent_cli_has_role_option(self):
        from jarvis.jarvis_code_agent import code_agent as jca

        content = Path(jca.__file__).read_text(encoding="utf-8")
        assert '"--role"' in content or "'--role'" in content

    def test_jvs_cli_has_role_option(self):
        from jarvis.jarvis_agent import jarvis as jvs

        content = Path(jvs.__file__).read_text(encoding="utf-8")
        assert '"--role"' in content or "'--role'" in content

    def test_gateway_build_command_includes_role(self):
        from jarvis.jarvis_web_gateway.agent_manager import AgentManager

        mgr = AgentManager()
        cmd = mgr._build_command(
            agent_type="agent",
            port=12345,
            llm_group="default",
            tool_group="",
            config_file=None,
            task=None,
            additional_args={"role": "reviewer"},
        )
        assert "--role" in cmd
        assert cmd[cmd.index("--role") + 1] == "reviewer"

    def test_gateway_build_command_includes_advanced_options(self):
        from jarvis.jarvis_web_gateway.agent_manager import AgentManager

        mgr = AgentManager()
        cmd = mgr._build_command(
            agent_type="agent",
            port=12345,
            llm_group="default",
            tool_group="",
            config_file=None,
            task=None,
            additional_args={"role": "reviewer"},
            system_prompt="你是评审助手",
            tool_allow="read_code,execute_script",
            tool_deny="write_file",
            rule_allow="builtin:a",
            rule_deny="builtin:b",
        )
        assert cmd[cmd.index("--system-prompt") + 1] == "你是评审助手"
        assert cmd[cmd.index("--tool-allow") + 1] == "read_code,execute_script"
        assert cmd[cmd.index("--tool-deny") + 1] == "write_file"
        assert cmd[cmd.index("--rule-allow") + 1] == "builtin:a"
        assert cmd[cmd.index("--rule-deny") + 1] == "builtin:b"
        assert cmd[cmd.index("--role") + 1] == "reviewer"
    def test_gateway_build_command_omits_empty_advanced_options(self):
        from jarvis.jarvis_web_gateway.agent_manager import AgentManager

        mgr = AgentManager()
        cmd = mgr._build_command(
            agent_type="agent",
            port=12345,
            llm_group="default",
            tool_group="",
            config_file=None,
            task=None,
            additional_args=None,
        )
        for flag in (
            "--system-prompt",
            "--tool-allow",
            "--tool-deny",
            "--rule-allow",
            "--rule-deny",
        ):
            assert flag not in cmd
    def test_gateway_build_command_multiple_additional_args(self):
        from jarvis.jarvis_web_gateway.agent_manager import AgentManager

        mgr = AgentManager()
        cmd = mgr._build_command(
            agent_type="code_agent",
            port=12345,
            llm_group="default",
            tool_group="",
            config_file=None,
            task=None,
            additional_args={"role": "r2", "foo": "bar"},
        )
        assert cmd[cmd.index("--role") + 1] == "r2"
        assert cmd[cmd.index("--foo") + 1] == "bar"


# ---------------------------------------------------------------------------
# 集成：角色 → 工作流 → 导出编排 → 创建 Agent 参数透传
# ---------------------------------------------------------------------------
class TestEndToEndRoleToWorkflow:
    def test_workflow_role_reaches_create_agent(self, api, tmp_path):
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

        assert api.save_role({"id": "reviewer", "system_prompt": "review"})["success"]
        assert api.save_role({"id": "planner", "system_prompt": "plan"})["success"]
        assert api.save_workflow(
            {
                "id": "wf1",
                "stages": [
                    {"stage": "plan", "role": "planner", "task": "plan"},
                    {"stage": "review", "role": "reviewer", "task": "review"},
                ],
            }
        )["success"]
        r = api.export_workflow("wf1", str(tmp_path / "wf1.yaml"))
        assert r["success"] is True
        orch = r["data"]["orchestration"]
        agents = {a["name"]: a for a in orch["agents"]}
        tool = PipelineRunnerTool()
        kwargs = tool._build_create_agent_kwargs(agents["review__reviewer"])
        assert kwargs == {"additional_args": {"role": "reviewer"}}


# ---------------------------------------------------------------------------
# 前端扩展声明：活动栏侧边栏视图（sidebar_views），普通用户可用
# ---------------------------------------------------------------------------
class TestFrontendExtension:
    def _load_config(self):
        import yaml

        return yaml.safe_load((_PLUGIN_DIR / "config.yaml").read_text(encoding="utf-8"))

    def test_config_declares_sidebar_view_not_admin_tab(self):
        cfg = self._load_config()
        frontend = cfg.get("frontend") or {}
        assert "admin_tabs" not in frontend
        views = frontend.get("sidebar_views") or []
        assert len(views) == 1
        view = views[0]
        assert view["id"] == "role-studio"
        assert view["title"] == "角色工坊"
        assert view["entry"] == "sidebar_view.js"
        assert view["icon"] == "frontend/icon.svg"

    def test_frontend_entry_and_icon_exist(self):
        cfg = self._load_config()
        view = cfg["frontend"]["sidebar_views"][0]
        fe_dir = _PLUGIN_DIR / "frontend"
        assert (fe_dir / view["entry"]).is_file()
        assert (fe_dir / view["entry"]).read_text(encoding="utf-8").strip()
        icon_rel = view["icon"]
        icon_path = _PLUGIN_DIR / icon_rel
        assert icon_path.is_file()
        assert "<svg" in icon_path.read_text(encoding="utf-8")

    def test_sidebar_view_injects_styles(self):
        """侧边栏视图必须自带样式（插件 JS 经 Blob 加载，无法引用外部 CSS）。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        assert "role-studio-sidebar-style" in src
        assert 'document.createElement("style")' in src
        # 模板用到的关键类名都要在注入的 CSS 里有规则
        for cls in (
            ".role-studio-tab",
            ".rs-toolbar",
            ".rs-btn",
            ".rs-table",
            ".rs-panel",
            ".rs-form-row",
            ".rs-filter-block",
            ".rs-check-grid",
            ".rs-stage-form",
            ".rs-actions",
            ".rs-empty",
            ".rs-quick-filter",
        ):
            assert cls in src, f"缺少样式规则: {cls}"

    def test_sidebar_view_role_filter_quick_filter(self):
        """工具/规则的白名单与黑名单均为勾选网格，且各自支持快速过滤。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        assert "function toggleDeny" in src
        assert "toggleDeny," in src  # setup 返回导出，模板才能调用
        for name in ("toolAllowFilter", "toolDenyFilter", "ruleAllowFilter", "ruleDenyFilter"):
            assert f'v-model="{name}"' in src, f"缺少快速过滤绑定: {name}"
        for field in ("allow", "deny"):
            for coll in ("availableTools", "availableRules"):
                assert f"filterCandidates({coll}, editingRole." in src
                assert f"'{field}')" in src
        assert "denyText" not in src, "黑名单已改为勾选网格，不应残留逗号分隔文本框"
    def test_sidebar_view_default_role_not_deletable(self):
        """内置默认角色：删除按钮禁用，且删除逻辑拦截。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        assert "function isBuiltinRole" in src
        assert "isBuiltinRole," in src
        assert ":disabled=\"isBuiltinRole(role)\"" in src
        assert "内置默认角色不可删除" in src

    def test_sidebar_view_workflow_dag_canvas(self):
        """工作流编排为图形化 DAG 画布：SVG 节点 + 依赖连线 + 点击编辑 + 拖拽建依赖。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        # 内联布局算法（Blob URL 加载无法 import 宿主 dagLayout.js）
        for fn in ("function rsComputeLevels", "function rsLayoutDag", "function rsEdgePath"):
            assert fn in src, f"缺少内联 DAG 布局函数: {fn}"
        # 画布与节点渲染
        assert 'class="rs-dag"' in src
        assert 'class="rs-dag-edge"' in src
        assert 'class="rs-dag-node"' in src
        assert 'class="rs-dag-node-bg"' in src
        assert "stageLayout" in src
        assert "stageEdgePath" in src
        assert "nodeTransform" in src
        # 交互：点击选中、拖拽建依赖
        assert "function selectStage" in src
        assert "selectStage," in src
        assert "function connectStages" in src
        # 拖拽建依赖用 pointer 事件（SVG 元素不支持 HTML5 drag-and-drop）
        assert "function onNodePointerDown" in src
        assert "function onNodePointerMove" in src
        assert "function onNodePointerUp" in src
        assert "function dagStageAtPoint" in src
        assert '@click="selectStage(st.stage)"' in src
        assert '@pointerdown="onNodePointerDown(st.stage, $event)"' in src
        assert '@pointerup="onNodePointerUp"' in src
        assert "rs-dag-edge-temp" in src
        assert "is-drag-over" in src
        # 选中后可编辑保存
        assert "function saveStageDraft" in src
        assert "saveStageDraft" in src
        assert "resetStageDraft" in src
        # 画布样式
        assert ".rs-dag-wrap" in src
        assert ".rs-dag-node.is-selected" in src
        # 不再使用旧的阶段表格作为主编辑区
        assert "阶段列表（DAG 节点）" not in src

    def test_sidebar_view_uses_host_dag_editor(self):
        """优先使用宿主 DAG 编辑器（window.__jarvisDagEditor），缺失时回退内联画布。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        assert "window.__jarvisDagEditor" in src
        assert "hostDagEditor" in src
        assert "dagNodes" in src
        assert "function onHostDagNodes" in src
        assert "function onHostDagEdgeAdd" in src
        assert ':is="hostDagEditor"' in src
        assert '@update:nodes="onHostDagNodes"' in src
        assert '@update:selected="selectStage"' in src
        assert '@edge-add="onHostDagEdgeAdd"' in src
        assert '@node-add="onHostDagNodeAdd"' in src
        # 回退：宿主编辑器不可用时仍渲染内联 SVG 画布
        assert 'v-else class="rs-dag-wrap"' in src

    def test_sidebar_view_stage_form_collapsed_by_default(self):
        """节点配置面板默认收起（Dify 风格）：点节点/点添加节点才弹出，高级项折叠。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        assert "const showStageForm = ref(false)" in src
        assert 'v-if="selectedStage || showStageForm" class="rs-stage-form"' in src
        assert '@click="addStageNode"' in src
        assert "function addStageNode" in src
        # 宿主编辑器自带「+ 添加节点」工具栏按钮，标题栏按钮仅在回退内联画布时显示，避免重复入口
        assert 'v-if="!hostDagEditor" class="rs-btn sm" @click="addStageNode"' in src
        assert "function onHostDagNodeAdd" in src
        assert 'class="rs-stage-advanced"' in src
        assert "高级选项（输出产物 / 条件 when）" in src
        assert ".role-studio-tab .rs-stage-form-head" in src
        assert ".role-studio-tab .rs-stage-advanced" in src

    def test_sidebar_view_stage_name_editable(self):
        """阶段名可编辑：画布新增节点按编辑模式打开面板，编辑时改名同步依赖引用。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        # 画布新增节点（宿主 / 内联）都走 selectStage，面板以编辑模式打开（阶段名输入框可改）
        assert "selectStage(id);" in src
        assert 'v-model="stageDraft.stage"' in src
        # 不再有只读阶段名分支
        assert "rs-form-readonly" not in src
        # 改名时同步其它阶段的依赖引用（既有逻辑）
        assert "阶段改名时同步其它阶段的依赖引用" in src

    def test_sidebar_view_workflow_loop(self):
        """工作流编辑器支持 loop：循环列表 + 表单（循环体/until/最大轮数）+ 校验。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        for fn in (
            "function emptyLoop",
            "function openLoopForm",
            "function closeLoopForm",
            "function selectLoop",
            "function toggleLoopBody",
            "function saveLoopDraft",
            "function removeLoop",
            "function loopOfStage",
        ):
            assert fn in src, f"缺少 loop 函数: {fn}"
        assert "loopDraft" in src
        assert "editingWorkflow.loops" in src
        assert 'class="rs-loop-list"' in src
        assert 'class="rs-loop-card"' in src
        assert 'class="rs-loop-form"' in src
        assert "until 退出条件" in src
        assert "最大轮数" in src
        assert "循环体阶段" in src
        assert ".role-studio-tab .rs-loop-form" in src
        assert "loops: Array.isArray(copy.loops) ? copy.loops : []" in src
        assert "loops: []," in src
        # 阶段删除时同步清理循环体
        assert "从循环体中移除被删阶段" in src
        # 画布节点显示 loop 标记
        assert "rs-dag-node-loop" in src
        assert "🔁 " in src

    def test_sidebar_view_stage_when_input(self):
        """阶段表单支持条件分支 when 输入，并随草稿读写。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        assert "when: st.when || \"\"" in src
        assert "when: String(stageDraft.when || \"\").trim()" in src
        assert 'v-model="stageDraft.when"' in src
        assert "条件（when，可选）" in src

    def test_sidebar_view_when_builder(self):
        """条件 when 提供可视化构建器：子句拆分/拼回、模板、UI 与同步。"""
        src = (_PLUGIN_DIR / "frontend" / "sidebar_view.js").read_text(encoding="utf-8")
        # 内联解析/拼回工具
        assert "function rsWhenLiteral(" in src
        assert "function rsParseClause(" in src
        assert "function rsBuildClause(" in src
        assert "function rsSplitClauses(" in src
        # 构建器状态与同步
        assert "const whenBuilder = reactive(" in src
        assert "function syncWhenBuilderFromText(" in src
        assert "function syncWhenTextFromBuilder(" in src
        assert "function applyWhenTemplate(" in src
        # UI：子句编辑行 + 模板按钮
        assert 'class="rs-when-builder"' in src
        assert 'class="rs-when-clause"' in src
        assert "可视化条件" in src
        assert "添加条件" in src
        assert "常用模板" in src
        # 手写表达式与构建器双向同步
        assert '@input="onWhenTextInput"' in src
        assert "onWhenClauseChange" in src
        # 样式作用域包裹
        assert ".role-studio-tab .rs-when-builder" in src

    def test_plugin_list_exposes_sidebar_views(self):
        from jarvis.jarvis_agent.utils import list_plugins_info

        plugins = {p.get("id") or p.get("name"): p for p in list_plugins_info()}
        info = plugins.get("role-studio")
        assert info is not None
        views = info["frontend"]["sidebar_views"]
        assert views[0]["entry"] == "sidebar_view.js"
