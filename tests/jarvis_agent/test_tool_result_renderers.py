# -*- coding: utf-8 -*-
"""tool_result_renderers 扩展点测试（Issue #378）。

覆盖：
- 扩展点字段登记（白名单 + api_version=1.3）
- 匹配顺序：精确匹配优先，其次通配
- 同档内按 priority 降序、名字升序
- 链式降级：渲染器返回 None 时交给下一个
- 异常隔离：单个渲染器抛异常不影响其他渲染器
- 返回值非法（非 str 且非 None）被隔离降级
- 插件登记与 revoke_plugin 精确撤销
- config getter 读取插件声明目录
- 目录加载：单渲染器模块约定 + 工厂函数约定
- ToolRegistry._render_tool_output 集成：命中渲染器替换默认呈现，
  未命中时行为与引入扩展点前一致
"""

import textwrap

import pytest

from jarvis.jarvis_tools.plugin_registry import PluginRegistry
from jarvis.jarvis_tools.tool_result_renderers import ToolResultRendererRegistry
from jarvis.jarvis_utils.utils import (
    _PLUGIN_EXTENSION_FIELD_API_VERSION,
    _PLUGIN_EXTENSION_FIELDS,
)


@pytest.fixture
def renderer_registry():
    """提供隔离的渲染器注册表与插件注册表（测试后清理）。"""
    registry = ToolResultRendererRegistry.instance()
    plugin_registry = PluginRegistry.instance()
    registry.clear()
    plugin_registry.clear()
    yield registry, plugin_registry
    registry.clear()
    plugin_registry.clear()


def _result(stdout="out", stderr="", success=True):
    return {"success": success, "stdout": stdout, "stderr": stderr}


def test_extension_field_registered():
    """tool_result_renderers 已纳入扩展点白名单并登记 api_version=1.3。"""
    assert "tool_result_renderers" in _PLUGIN_EXTENSION_FIELDS
    assert _PLUGIN_EXTENSION_FIELD_API_VERSION["tool_result_renderers"] == "1.3"


def test_exact_match_before_wildcard(renderer_registry):
    """精确匹配的渲染器先于通配渲染器执行。"""
    registry, _ = renderer_registry
    order = []

    def wildcard(tool_name, result, context):
        order.append("wildcard")
        return "wildcard"

    def exact(tool_name, result, context):
        order.append("exact")
        return "exact"

    registry.register("wild", wildcard, tool_names=[], priority=1000)
    registry.register("exact", exact, tool_names=["my_tool"], priority=0)

    assert registry.render("my_tool", _result()) == "exact"
    assert order == ["exact"]


def test_priority_descending_within_group(renderer_registry):
    """同档内按 priority 降序执行，首个返回非 None 的结果被采用。"""
    registry, _ = renderer_registry
    order = []

    def low(tool_name, result, context):
        order.append("low")
        return "low"

    def high(tool_name, result, context):
        order.append("high")
        return "high"

    registry.register("low", low, tool_names=["t"], priority=1)
    registry.register("high", high, tool_names=["t"], priority=100)

    assert registry.render("t", _result()) == "high"
    assert order == ["high"]


def test_chain_fallback_on_none(renderer_registry):
    """渲染器返回 None 时链式降级到下一个渲染器。"""
    registry, _ = renderer_registry
    order = []

    def first(tool_name, result, context):
        order.append("first")
        return None

    def second(tool_name, result, context):
        order.append("second")
        return "second"

    registry.register("first", first, tool_names=["t"], priority=100)
    registry.register("second", second, tool_names=["t"], priority=1)

    assert registry.render("t", _result()) == "second"
    assert order == ["first", "second"]


def test_all_none_returns_none(renderer_registry):
    """全部渲染器返回 None 时返回 None，由调用方降级内置默认。"""
    registry, _ = renderer_registry
    registry.register("r", lambda t, r, c: None, tool_names=["t"])
    assert registry.render("t", _result()) is None


def test_exception_isolation(renderer_registry):
    """单个渲染器抛异常被隔离，不影响后续渲染器。"""

    registry, _ = renderer_registry

    def boom(tool_name, result, context):
        raise RuntimeError("boom")

    registry.register("boom", boom, tool_names=["t"], priority=100)
    registry.register("ok", lambda t, r, c: "ok", tool_names=["t"], priority=1)

    assert registry.render("t", _result()) == "ok"


def test_invalid_return_type_isolated(renderer_registry):
    """返回非 str 且非 None 时被隔离降级。"""
    registry, _ = renderer_registry
    registry.register("bad", lambda t, r, c: 123, tool_names=["t"], priority=100)
    registry.register("ok", lambda t, r, c: "ok", tool_names=["t"], priority=1)

    assert registry.render("t", _result()) == "ok"


def test_unmatched_tool_returns_none(renderer_registry):
    """没有匹配的渲染器时返回 None。"""
    registry, _ = renderer_registry
    registry.register("r", lambda t, r, c: "x", tool_names=["other"])
    assert registry.render("t", _result()) is None
    assert registry.has_renderer_for("t") is False
    assert registry.has_renderer_for("other") is True


def test_plugin_registration_and_revoke(renderer_registry):
    """插件登记可精确撤销，且 revoke_plugin 返回键包含 tool_result_renderers。"""
    registry, plugin_registry = renderer_registry
    registry.register("r1", lambda t, r, c: "x", tool_names=["t"], plugin="p1")
    plugin_registry.register_tool_result_renderers("p1", ["r1"])

    assert plugin_registry.get_plugin_tool_result_renderers("p1") == ["r1"]
    assert "p1" in plugin_registry.registered_plugins()

    result = plugin_registry.revoke_plugin("p1")
    assert "tool_result_renderers" in result
    assert result["tool_result_renderers"] == 0  # 无撤销器时仅清理登记
    assert plugin_registry.get_plugin_tool_result_renderers("p1") == []


def test_revoker_invoked_on_revoke(renderer_registry):
    """注册撤销器后，revoke_plugin 会实际撤销插件渲染器。"""
    registry, plugin_registry = renderer_registry
    registry.register("r1", lambda t, r, c: "x", tool_names=["t"], plugin="p1")
    plugin_registry.register_tool_result_renderers("p1", ["r1"])
    plugin_registry.set_tool_result_renderer_revoker(
        registry.unregister_renderers_by_plugin
    )

    result = plugin_registry.revoke_plugin("p1")
    assert result["tool_result_renderers"] == 1
    assert registry.get("r1") is None


def test_config_getter(monkeypatch):
    """get_plugin_tool_result_renderer_dirs 读取并展开配置目录。"""
    from jarvis.jarvis_utils import config as config_module

    monkeypatch.setattr(
        config_module,
        "GLOBAL_CONFIG_DATA",
        {"tool_result_renderers": ["~/renderers", ""]},
        raising=False,
    )
    dirs = config_module.get_plugin_tool_result_renderer_dirs()
    assert len(dirs) == 1
    assert dirs[0].endswith("renderers")
    assert not dirs[0].startswith("~")


def test_load_single_renderer_module(renderer_registry, tmp_path, monkeypatch):
    """目录加载：单渲染器模块约定（render + TOOL_NAMES + 名称/优先级）。"""
    registry, plugin_registry = renderer_registry
    plugin_dir = tmp_path / "plugins" / "demo_plugin" / "tool_result_renderers"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "my_renderer.py").write_text(
        textwrap.dedent(
            """
            TOOL_NAMES = ["demo_tool"]
            TOOL_RESULT_RENDERER_NAME = "demo_renderer"
            TOOL_RESULT_RENDERER_PRIORITY = 5


            def render(tool_name, result, context):
                return f"rendered:{tool_name}:{result.get('stdout')}"
            """
        ),
        encoding="utf-8",
    )

    from jarvis.jarvis_utils import config as config_module

    monkeypatch.setattr(
        config_module,
        "GLOBAL_CONFIG_DATA",
        {"tool_result_renderers": [str(plugin_dir)]},
        raising=False,
    )

    registry.load_plugin_renderers()

    renderer = registry.get("demo_renderer")
    assert renderer is not None
    assert renderer.priority == 5
    assert renderer.tool_names == ["demo_tool"]
    assert renderer.plugin == "demo_plugin"
    assert registry.render("demo_tool", _result("hi")) == "rendered:demo_tool:hi"
    assert plugin_registry.get_plugin_tool_result_renderers("demo_plugin") == [
        "demo_renderer"
    ]


def test_load_factory_module(renderer_registry, tmp_path, monkeypatch):
    """目录加载：工厂函数约定可单文件注册多个渲染器。"""
    registry, _ = renderer_registry
    plugin_dir = tmp_path / "plugins" / "multi_plugin" / "renderers"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "multi.py").write_text(
        textwrap.dedent(
            """
            def _make(tag):
                def _render(tool_name, result, context):
                    return f"{tag}:{tool_name}"
                return _render


            def register_tool_result_renderers():
                return [
                    ("r_a", _make("A"), ["tool_a"], 10, "A 渲染器"),
                    ("r_b", _make("B"), ["*"], 1, "B 渲染器"),
                ]
            """
        ),
        encoding="utf-8",
    )

    from jarvis.jarvis_utils import config as config_module

    monkeypatch.setattr(
        config_module,
        "GLOBAL_CONFIG_DATA",
        {"tool_result_renderers": [str(plugin_dir)]},
        raising=False,
    )

    registry.load_plugin_renderers()

    assert registry.get("r_a").tool_names == ["tool_a"]
    assert registry.get("r_b").tool_names == ["*"]
    assert registry.render("tool_a", _result()) == "A:tool_a"
    assert registry.render("other", _result()) == "B:other"


def test_registry_render_tool_output_integration(renderer_registry):
    """ToolRegistry._render_tool_output 命中渲染器时替换默认呈现。"""
    from jarvis.jarvis_tools.registry import ToolRegistry

    registry, _ = renderer_registry
    registry.register(
        "r",
        lambda tool_name, result, context: f"<custom>{result.get('stdout')}</custom>",
        tool_names=["demo"],
    )

    tool_registry = ToolRegistry.__new__(ToolRegistry)
    output = tool_registry._render_tool_output("demo", _result("hello"))
    assert output == "<custom>hello</custom>"


def test_registry_render_tool_output_fallback(renderer_registry):
    """无匹配渲染器时回退内置 _format_tool_output。"""
    from jarvis.jarvis_tools.registry import ToolRegistry

    tool_registry = ToolRegistry.__new__(ToolRegistry)
    output = tool_registry._render_tool_output("demo", _result("hello"))
    assert "<stdout>" in output
    assert "hello" in output
