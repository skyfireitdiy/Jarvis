# -*- coding: utf-8 -*-
"""tool_filters 扩展点（接口版本 1.9）测试。

覆盖：
- 过滤器注册 / 查询 / 撤销 / 优先级排序
- apply 链语义（None 不修改、list 过滤、空列表、链式串联）
- 异常隔离与非法返回值
- 目录加载（FILTER + 函数约定 / register_tool_filters 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何过滤器时零开销（行为与引入前一致）
- 消费点集成：Agent._filter_tools_if_needed（保留必选工具）
"""

import textwrap

import pytest

from jarvis.jarvis_agent.tool_filters import ToolFilterRegistry
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空过滤器注册表与插件登记，保证测试隔离。"""
    ToolFilterRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    ToolFilterRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个过滤器模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _patch_dirs(monkeypatch, directory):
    """把插件工具过滤器目录配置指向测试目录。"""
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_tool_filter_dirs",
        lambda: [str(directory)],
    )


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: None)
    tool_filter = reg.get("f_a")
    assert tool_filter is not None
    assert tool_filter.id == "f_a"
    assert tool_filter.priority == 100
    assert reg.has_filters() is True


def test_register_invalid_priority_falls_back_to_100():
    reg = ToolFilterRegistry.instance()
    reg.register(
        "f_a",
        lambda task, tools, ctx: None,
        priority="bad",  # ty: ignore[invalid-argument-type]
    )
    tool_filter = reg.get("f_a")
    assert tool_filter is not None
    assert tool_filter.priority == 100


def test_unregister():
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: None)
    assert reg.unregister("f_a") is True
    assert reg.unregister("f_a") is False
    assert reg.has_filters() is False


def test_list_filters_sorted_by_priority_then_id():
    reg = ToolFilterRegistry.instance()
    reg.register("f_b", lambda task, tools, ctx: None, priority=10)
    reg.register("f_a", lambda task, tools, ctx: None, priority=10)
    reg.register("f_c", lambda task, tools, ctx: None, priority=5)
    ids = [item["id"] for item in reg.list_filters()]
    assert ids == ["f_c", "f_a", "f_b"]


# ----------------------------------------------------------------------
# apply 链语义
# ----------------------------------------------------------------------
def test_apply_returns_input_without_filters():
    reg = ToolFilterRegistry.instance()
    assert reg.has_filters() is False
    assert reg.apply("任务", ["a", "b"], {}) == ["a", "b"]


def test_apply_none_means_no_change():
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: None)
    assert reg.apply("任务", ["a", "b"], {}) == ["a", "b"]


def test_apply_list_filters():
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: [t for t in tools if t != "b"])
    assert reg.apply("任务", ["a", "b", "c"], {}) == ["a", "c"]


def test_apply_empty_list_filters_all():
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: [])
    assert reg.apply("任务", ["a", "b"], {}) == []


def test_apply_chained_in_priority_order():
    reg = ToolFilterRegistry.instance()
    reg.register(
        "f_1",
        lambda task, tools, ctx: [t for t in tools if t != "a"],
        priority=1,
    )
    reg.register("f_2", lambda task, tools, ctx: tools + ["z"], priority=2)
    assert reg.apply("任务", ["a", "b"], {}) == ["b", "z"]


def test_apply_isolates_exception():
    reg = ToolFilterRegistry.instance()

    def _boom(task, tools, ctx):
        raise RuntimeError("boom")

    reg.register("f_boom", _boom, priority=1)
    reg.register("f_ok", lambda task, tools, ctx: ["only"], priority=2)
    assert reg.apply("任务", ["a", "b"], {}) == ["only"]


def test_apply_isolates_invalid_return_type():
    reg = ToolFilterRegistry.instance()
    reg.register(
        "f_bad",
        lambda task, tools, ctx: 42,  # ty: ignore[invalid-argument-type]
        priority=1,
    )
    assert reg.apply("任务", ["a", "b"], {}) == ["a", "b"]


def test_apply_normalizes_str_and_strips():
    reg = ToolFilterRegistry.instance()
    reg.register(
        "f_a",
        lambda task, tools, ctx: "  only_tool ",  # ty: ignore[invalid-argument-type]
    )
    assert reg.apply("任务", ["a", "b"], {}) == ["only_tool"]


def test_apply_context_contains_task():
    seen = {}

    def _capture(task, tools, ctx):
        seen["task"] = task
        seen["ctx"] = ctx
        return None

    reg = ToolFilterRegistry.instance()
    reg.register("f_capture", _capture)
    reg.apply("修 bug", ["a"], {"agent": "ag"})
    assert seen["task"] == "修 bug"
    assert seen["ctx"]["task"] == "修 bug"
    assert seen["ctx"]["agent"] == "ag"


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_filters_from_directory(tmp_path, monkeypatch):
    filter_dir = tmp_path / "plugins" / "demo" / "filters"
    _write_module(
        filter_dir,
        "my_filter.py",
        """
        FILTER = {"id": "my_filter", "priority": 5, "description": "demo"}

        def filter_tools(task, tools, ctx):
            return [t for t in tools if t != "bad"]
        """,
    )
    _patch_dirs(monkeypatch, filter_dir)
    reg = ToolFilterRegistry.instance()
    reg.load_plugin_filters()
    tool_filter = reg.get("my_filter")
    assert tool_filter is not None
    assert tool_filter.priority == 5
    assert tool_filter.plugin == "demo"
    assert reg.apply("任务", ["good", "bad"], {}) == ["good"]


def test_load_plugin_filters_factory(tmp_path, monkeypatch):
    filter_dir = tmp_path / "plugins" / "demo" / "filters"
    _write_module(
        filter_dir,
        "factory.py",
        """
        def _filter(task, tools, ctx):
            return ["only"]

        def register_tool_filters():
            return [("f_a", _filter, 3, "factory filter")]
        """,
    )
    _patch_dirs(monkeypatch, filter_dir)
    reg = ToolFilterRegistry.instance()
    reg.load_plugin_filters()
    tool_filter = reg.get("f_a")
    assert tool_filter is not None
    assert tool_filter.priority == 3
    assert tool_filter.description == "factory filter"
    assert reg.apply("任务", ["a", "b"], {}) == ["only"]


def test_load_plugin_filters_skips_invalid_module(tmp_path, monkeypatch):
    filter_dir = tmp_path / "plugins" / "demo" / "filters"
    _write_module(filter_dir, "no_funcs.py", "X = 1\n")
    _patch_dirs(monkeypatch, filter_dir)
    reg = ToolFilterRegistry.instance()
    reg.load_plugin_filters()
    assert reg.has_filters() is False


def test_load_plugin_filters_isolates_exception(tmp_path, monkeypatch):
    filter_dir = tmp_path / "plugins" / "demo" / "filters"
    _write_module(filter_dir, "broken.py", "raise RuntimeError('bad')\n")
    _write_module(
        filter_dir,
        "good.py",
        """
        def filter_tools(task, tools, ctx):
            return tools
        """,
    )
    _patch_dirs(monkeypatch, filter_dir)
    reg = ToolFilterRegistry.instance()
    reg.load_plugin_filters()
    assert reg.get("good") is not None


def test_reload_plugin_filters_unregisters_old(tmp_path, monkeypatch):
    filter_dir = tmp_path / "plugins" / "demo" / "filters"
    _write_module(
        filter_dir,
        "my_filter.py",
        """
        def filter_tools(task, tools, ctx):
            return tools
        """,
    )
    _patch_dirs(monkeypatch, filter_dir)
    reg = ToolFilterRegistry.instance()
    reg.load_plugin_filters()
    assert reg.get("my_filter") is not None
    (filter_dir / "my_filter.py").unlink()
    reg.reload_plugin_filters()
    assert reg.get("my_filter") is None


def test_plugin_registry_registration_and_revoke(tmp_path, monkeypatch):
    filter_dir = tmp_path / "plugins" / "myplugin" / "filters"
    _write_module(
        filter_dir,
        "my_filter.py",
        """
        FILTER = {"id": "my_filter"}

        def filter_tools(task, tools, ctx):
            return tools
        """,
    )
    _patch_dirs(monkeypatch, filter_dir)
    reg = ToolFilterRegistry.instance()
    reg.load_plugin_filters()
    plugin_registry = PluginRegistry.instance()
    assert plugin_registry.get_plugin_tool_filters("myplugin") == ["my_filter"]
    assert plugin_registry.has_plugin("myplugin")
    plugin_registry.set_tool_filter_revoker(reg.unregister_filters_by_plugin)
    result = plugin_registry.revoke_plugin("myplugin")
    assert result["tool_filters"] == 1
    assert reg.get("my_filter") is None


# ----------------------------------------------------------------------
# 消费点集成：Agent._filter_tools_if_needed
# ----------------------------------------------------------------------
class _FakeAgent:
    """最小 Agent 替身：只提供 _filter_tools_if_needed 依赖的接口。"""

    def __init__(self, tool_registry):
        self._tool_registry = tool_registry
        self._setup_system_prompt_called = False

    def get_tool_registry(self):
        return self._tool_registry

    def _setup_system_prompt(self):
        self._setup_system_prompt_called = True

    def _create_temp_model(self, *args, **kwargs):
        raise AssertionError("不应走到内置工具筛选")


class _FakeTool:
    """最小 Tool 替身：仅提供 to_dict（供 get_all_tools 使用）。"""

    def __init__(self, name):
        self.name = name

    def to_dict(self):
        return {"name": self.name}


def _make_tool_registry(names, required=None):
    """构造真实 ToolRegistry 实例并注入测试工具名（绕过内置工具加载）。"""
    from jarvis.jarvis_tools.registry import ToolRegistry

    registry = ToolRegistry.__new__(ToolRegistry)
    registry.tools = {name: _FakeTool(name) for name in names}  # ty: ignore[invalid-assignment]
    registry._builtin_tool_names = set()
    registry._external_tool_sources = {}
    registry._required_tools = list(required or [])
    registry._all_tools = dict(registry.tools)
    return registry


def _run_filter_tools_if_needed(agent, task):
    from jarvis.jarvis_agent import Agent

    Agent._filter_tools_if_needed(agent, task)


def test_agent_filter_tools_uses_plugin_filter(monkeypatch):
    monkeypatch.setattr(
        "jarvis.jarvis_agent.get_tool_filter_threshold", lambda: 100000
    )
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: [t for t in tools if t != "bad"])
    tool_registry = _make_tool_registry(["good", "bad"])
    agent = _FakeAgent(tool_registry)
    _run_filter_tools_if_needed(agent, "任务")
    assert list(tool_registry.tools.keys()) == ["good"]
    assert agent._setup_system_prompt_called is True


def test_agent_filter_tools_keeps_required_tool(monkeypatch):
    monkeypatch.setattr(
        "jarvis.jarvis_agent.get_tool_filter_threshold", lambda: 100000
    )
    reg = ToolFilterRegistry.instance()
    reg.register("f_a", lambda task, tools, ctx: ["good"])
    tool_registry = _make_tool_registry(
        ["good", "execute_script"], required=["execute_script"]
    )
    agent = _FakeAgent(tool_registry)
    _run_filter_tools_if_needed(agent, "任务")
    assert "execute_script" in tool_registry.tools
    assert "good" in tool_registry.tools


def test_agent_filter_tools_no_filters_no_change(monkeypatch):
    monkeypatch.setattr(
        "jarvis.jarvis_agent.get_tool_filter_threshold", lambda: 100000
    )
    tool_registry = _make_tool_registry(["good", "bad"])
    agent = _FakeAgent(tool_registry)
    _run_filter_tools_if_needed(agent, "任务")
    assert list(tool_registry.tools.keys()) == ["good", "bad"]
    assert agent._setup_system_prompt_called is False
