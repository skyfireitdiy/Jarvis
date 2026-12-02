# -*- coding: utf-8 -*-
"""message_renderers 扩展点（Issue #381）测试。

覆盖：
- 渲染器注册 / 查询 / 撤销
- 优先级排序（priority 升序，同优先级按 ID 升序）
- match.message_type 精确 / fnmatch 通配 / 缺省匹配全部
- 渲染链式调用（首个非空字符串生效、全部 None 降级、无渲染器直接 None）
- 异常隔离与非法返回值（非 str / 空字符串）处理
- 目录加载（RENDERER + render 约定 / register_message_renderers 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何渲染器时 render 返回 None（保证无插件时行为不变）
- emit_output 链路：命中插件渲染器时事件带 html，未命中时 html 为 None
"""

import textwrap

import pytest

from jarvis.jarvis_agent.message_renderers import MessageRendererRegistry
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空渲染器注册表与插件登记，保证测试隔离。"""
    MessageRendererRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    MessageRendererRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个渲染器模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = MessageRendererRegistry.instance()
    reg.register("r_a", lambda message, ctx: "<b>x</b>")
    renderer = reg.get("r_a")
    assert renderer is not None
    assert renderer.id == "r_a"
    assert renderer.priority == 100
    assert reg.has_renderers() is True


def test_register_invalid_priority_falls_back_to_100():
    reg = MessageRendererRegistry.instance()
    reg.register("r_a", lambda message, ctx: "x", priority="bad")
    assert reg.get("r_a").priority == 100


def test_unregister():
    reg = MessageRendererRegistry.instance()
    reg.register("r_a", lambda message, ctx: "x")
    assert reg.unregister("r_a") is True
    assert reg.unregister("r_a") is False
    assert reg.has_renderers() is False


def test_list_renderers_sorted_by_priority_then_id():
    reg = MessageRendererRegistry.instance()
    reg.register("r_b", lambda message, ctx: "x", priority=10)
    reg.register("r_a", lambda message, ctx: "x", priority=10)
    reg.register("r_c", lambda message, ctx: "x", priority=5)
    ids = [item["id"] for item in reg.list_renderers()]
    assert ids == ["r_c", "r_a", "r_b"]


# ----------------------------------------------------------------------
# match 匹配
# ----------------------------------------------------------------------
def test_matches_message_type_exact():
    reg = MessageRendererRegistry.instance()
    reg.register(
        "r_a",
        lambda message, ctx: "x",
        match={"message_type": ["my_result"]},
    )
    renderer = reg.get("r_a")
    assert renderer.matches_message_type("my_result") is True
    assert renderer.matches_message_type("other") is False


def test_matches_message_type_wildcard():
    reg = MessageRendererRegistry.instance()
    reg.register(
        "r_a",
        lambda message, ctx: "x",
        match={"message_type": ["my_plugin_*"]},
    )
    renderer = reg.get("r_a")
    assert renderer.matches_message_type("my_plugin_query_result") is True
    assert renderer.matches_message_type("other") is False


def test_matches_message_type_string_form():
    reg = MessageRendererRegistry.instance()
    reg.register("r_a", lambda message, ctx: "x", match={"message_type": "RESULT"})
    renderer = reg.get("r_a")
    assert renderer.matches_message_type("RESULT") is True
    assert renderer.matches_message_type("INFO") is False


def test_matches_message_type_default_all():
    reg = MessageRendererRegistry.instance()
    reg.register("r_a", lambda message, ctx: "x")
    renderer = reg.get("r_a")
    assert renderer.matches_message_type("ANY") is True
    assert renderer.matches_message_type("") is True


# ----------------------------------------------------------------------
# 渲染执行
# ----------------------------------------------------------------------
def test_render_returns_none_without_renderers():
    reg = MessageRendererRegistry.instance()
    assert reg.render({"output_type": "RESULT", "text": "hi"}) is None


def test_render_first_non_none_wins():
    reg = MessageRendererRegistry.instance()
    reg.register("r_1", lambda message, ctx: None, priority=1)
    reg.register("r_2", lambda message, ctx: "<p>second</p>", priority=2)
    reg.register("r_3", lambda message, ctx: "<p>third</p>", priority=3)
    assert reg.render({"output_type": "RESULT", "text": "hi"}) == "<p>second</p>"


def test_render_all_none_returns_none():
    reg = MessageRendererRegistry.instance()
    reg.register("r_1", lambda message, ctx: None)
    assert reg.render({"output_type": "RESULT", "text": "hi"}) is None


def test_render_skips_non_matching_type():
    reg = MessageRendererRegistry.instance()
    reg.register(
        "r_1",
        lambda message, ctx: "<p>hit</p>",
        match={"message_type": ["OTHER"]},
    )
    assert reg.render({"output_type": "RESULT", "text": "hi"}) is None


def test_render_isolates_exception():
    reg = MessageRendererRegistry.instance()

    def _boom(message, ctx):
        raise RuntimeError("boom")

    reg.register("r_1", _boom, priority=1)
    reg.register("r_2", lambda message, ctx: "<p>ok</p>", priority=2)
    assert reg.render({"output_type": "RESULT", "text": "hi"}) == "<p>ok</p>"


def test_render_isolates_non_str_and_empty():
    reg = MessageRendererRegistry.instance()
    reg.register("r_1", lambda message, ctx: 123, priority=1)
    reg.register("r_2", lambda message, ctx: "   ", priority=2)
    reg.register("r_3", lambda message, ctx: "<p>ok</p>", priority=3)
    assert reg.render({"output_type": "RESULT", "text": "hi"}) == "<p>ok</p>"


def test_render_passes_context():
    reg = MessageRendererRegistry.instance()
    captured = {}

    def _render(message, ctx):
        captured["message"] = message
        captured["ctx"] = ctx
        return "<p>x</p>"

    reg.register("r_1", _render)
    reg.render(
        {"output_type": "RESULT", "text": "hi", "lang": "markdown"},
        {"agent_id": "a1"},
    )
    assert captured["message"]["text"] == "hi"
    assert captured["ctx"]["message_type"] == "RESULT"
    assert captured["ctx"]["agent_id"] == "a1"
    assert captured["ctx"]["lang"] == "markdown"


def test_render_message_type_from_context_overrides_payload():
    reg = MessageRendererRegistry.instance()
    reg.register("r_1", lambda message, ctx: "<p>hit</p>", match={"message_type": "CUSTOM"})
    assert (
        reg.render(
            {"output_type": "RESULT", "text": "hi"}, {"message_type": "CUSTOM"}
        )
        == "<p>hit</p>"
    )


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_renderers_from_module(tmp_path, monkeypatch):
    renderer_dir = tmp_path / "plugins" / "demo" / "renderers"
    _write_module(
        renderer_dir,
        "table_renderer.py",
        """
        RENDERER = {
            "id": "demo_table",
            "priority": 5,
            "match": {"message_type": ["demo_result"]},
            "description": "demo table",
        }

        def render(message, ctx):
            return "<table><tr><td>%s</td></tr></table>" % message["text"]
        """,
    )
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_message_renderer_dirs",
        lambda: [str(renderer_dir)],
    )
    reg = MessageRendererRegistry.instance()
    reg.load_plugin_renderers()

    renderer = reg.get("demo_table")
    assert renderer is not None
    assert renderer.priority == 5
    assert renderer.plugin == "demo"
    assert reg.get_plugin_renderers("demo") == ["demo_table"]
    # 登记到 PluginRegistry（可逆效应）
    assert PluginRegistry.instance().get_plugin_message_renderers("demo") == [
        "demo_table"
    ]
    assert (
        reg.render({"output_type": "demo_result", "text": "hi"})
        == "<table><tr><td>hi</td></tr></table>"
    )


def test_load_plugin_renderers_from_factory(tmp_path, monkeypatch):
    renderer_dir = tmp_path / "plugins" / "demo" / "renderers"
    _write_module(
        renderer_dir,
        "multi.py",
        """
        def _render_a(message, ctx):
            return "<p>a</p>"

        def _render_b(message, ctx):
            return "<p>b</p>"

        def register_message_renderers():
            return [
                ("demo_a", _render_a, 1, {"message_type": ["demo_result"]}),
                ("demo_b", _render_b),
            ]
        """,
    )
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_message_renderer_dirs",
        lambda: [str(renderer_dir)],
    )
    reg = MessageRendererRegistry.instance()
    reg.load_plugin_renderers()
    assert sorted(reg.get_plugin_renderers("demo")) == ["demo_a", "demo_b"]
    assert reg.render({"output_type": "demo_result", "text": "hi"}) == "<p>a</p>"


def test_load_plugin_renderers_skips_invalid_module(tmp_path, monkeypatch):
    renderer_dir = tmp_path / "plugins" / "demo" / "renderers"
    _write_module(renderer_dir, "broken.py", "raise RuntimeError('boom')\n")
    _write_module(renderer_dir, "no_render.py", "RENDERER = {'id': 'x'}\n")
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_message_renderer_dirs",
        lambda: [str(renderer_dir)],
    )
    reg = MessageRendererRegistry.instance()
    reg.load_plugin_renderers()  # 不应抛出
    assert reg.has_renderers() is False


def test_load_plugin_renderers_ignores_missing_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_message_renderer_dirs",
        lambda: [str(tmp_path / "not-exist")],
    )
    reg = MessageRendererRegistry.instance()
    reg.load_plugin_renderers()
    assert reg.has_renderers() is False


# ----------------------------------------------------------------------
# 重载 / 撤销
# ----------------------------------------------------------------------
def test_reload_replaces_old_renderer(tmp_path, monkeypatch):
    renderer_dir = tmp_path / "plugins" / "demo" / "renderers"
    module_path = _write_module(
        renderer_dir,
        "r.py",
        """
        RENDERER = {"id": "demo_r"}

        def render(message, ctx):
            return "<p>v1</p>"
        """,
    )
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_message_renderer_dirs",
        lambda: [str(renderer_dir)],
    )
    reg = MessageRendererRegistry.instance()
    reg.load_plugin_renderers()
    assert reg.render({"output_type": "RESULT", "text": "x"}) == "<p>v1</p>"

    module_path.write_text(
        textwrap.dedent(
            """
            RENDERER = {"id": "demo_r"}

            def render(message, ctx):
                return "<p>v2</p>"
            """
        ),
        encoding="utf-8",
    )
    reg.reload_plugin_renderers()
    assert reg.render({"output_type": "RESULT", "text": "x"}) == "<p>v2</p>"
    assert reg.get_plugin_renderers("demo") == ["demo_r"]


def test_unregister_renderers_by_plugin():
    reg = MessageRendererRegistry.instance()
    reg.register("r_a", lambda message, ctx: "x", plugin="demo")
    reg.register("r_b", lambda message, ctx: "x", plugin="other")
    PluginRegistry.instance().register_message_renderers("demo", ["r_a"])
    assert reg.unregister_renderers_by_plugin("demo") == 1
    assert reg.get("r_a") is None
    assert reg.get("r_b") is not None
    assert PluginRegistry.instance().get_plugin_message_renderers("demo") == []


# ----------------------------------------------------------------------
# emit_output 消费链路
# ----------------------------------------------------------------------
def _make_event(output_type, text="hi"):
    from jarvis.jarvis_utils.output import OutputEvent, OutputType

    return OutputEvent(
        text=text,
        output_type=OutputType(output_type),
        timestamp="2026-01-01T00:00:00",
    )


def test_emit_output_attaches_plugin_html(monkeypatch):
    """命中插件渲染器时，网关事件带 html（前端优先采用）。"""
    from jarvis.jarvis_utils import output as output_module

    captured = {}

    class _FakeGateway:
        def emit_output(self, event):
            captured["event"] = event

    monkeypatch.setattr(
        "jarvis.jarvis_gateway.manager.get_current_gateway",
        lambda: _FakeGateway(),
    )
    MessageRendererRegistry.instance().register(
        "r_1",
        lambda message, ctx: "<p>rendered</p>",
        match={"message_type": ["RESULT"]},
    )
    output_module.emit_output(_make_event("RESULT"))
    assert captured["event"].html == "<p>rendered</p>"


def test_emit_output_no_html_without_renderers(monkeypatch):
    """未注册任何插件渲染器时 html 为 None（行为与引入前一致）。"""
    from jarvis.jarvis_utils import output as output_module

    captured = {}

    class _FakeGateway:
        def emit_output(self, event):
            captured["event"] = event

    monkeypatch.setattr(
        "jarvis.jarvis_gateway.manager.get_current_gateway",
        lambda: _FakeGateway(),
    )
    output_module.emit_output(_make_event("RESULT"))
    assert captured["event"].html is None


def test_emit_output_skips_stream_types(monkeypatch):
    """流式输出类型不参与插件渲染（增量片段无法整体渲染）。"""
    from jarvis.jarvis_utils import output as output_module

    captured = {}

    class _FakeGateway:
        def emit_output(self, event):
            captured["event"] = event

    monkeypatch.setattr(
        "jarvis.jarvis_gateway.manager.get_current_gateway",
        lambda: _FakeGateway(),
    )
    MessageRendererRegistry.instance().register(
        "r_1", lambda message, ctx: "<p>should-not-be-used</p>"
    )
    output_module.emit_output(_make_event("STREAM_CHUNK", text="chunk"))
    assert captured["event"].html is None
