# -*- coding: utf-8 -*-
"""prompt_segments 扩展点（Issue #379）测试。

覆盖：
- 片段注册 / 查询 / 撤销
- 同锚点内优先级排序（priority 升序，同优先级按 ID 升序）
- enabled 判定与异常隔离
- render 返回 None / 非 str 的处理
- 变量插值（内置变量、插件自定义变量、未知变量原样保留）
- 目录加载（SEGMENT + render 约定 / register_prompt_segments 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何片段时渲染结果为空（保证无插件时行为不变）
"""

import os
import textwrap

import pytest

from jarvis.jarvis_agent.prompt_segments import (
    ANCHORS,
    PromptSegmentRegistry,
)
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空片段注册表与插件登记，保证测试隔离。"""
    PromptSegmentRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    PromptSegmentRegistry.instance().clear()
    PluginRegistry.instance().clear()


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = PromptSegmentRegistry.instance()
    reg.register("seg_a", lambda ctx: "hello", anchor="system_prompt")
    seg = reg.get("seg_a")
    assert seg is not None
    assert seg.id == "seg_a"
    assert seg.anchor == "system_prompt"
    assert reg.has_segments() is True


def test_register_invalid_anchor_falls_back_to_system_prompt():
    reg = PromptSegmentRegistry.instance()
    reg.register("seg_a", lambda ctx: "x", anchor="not_an_anchor")
    assert reg.get("seg_a").anchor == "system_prompt"


def test_register_invalid_priority_falls_back_to_100():
    reg = PromptSegmentRegistry.instance()
    reg.register("seg_a", lambda ctx: "x", priority="bad")
    assert reg.get("seg_a").priority == 100


def test_unregister():
    reg = PromptSegmentRegistry.instance()
    reg.register("seg_a", lambda ctx: "x")
    assert reg.unregister("seg_a") is True
    assert reg.get("seg_a") is None
    assert reg.unregister("seg_a") is False


def test_list_segments_sorted():
    reg = PromptSegmentRegistry.instance()
    reg.register("b", lambda ctx: "B", priority=200)
    reg.register("a", lambda ctx: "A", priority=100)
    listed = reg.list_segments()
    assert [item["id"] for item in listed] == ["a", "b"]


# ----------------------------------------------------------------------
# 渲染：排序 / 锚点 / 拼接
# ----------------------------------------------------------------------
def test_render_empty_when_no_segment():
    """未注册任何片段时返回空串（无插件时行为不变）。"""
    reg = PromptSegmentRegistry.instance()
    for anchor in ANCHORS:
        assert reg.render(anchor, {}) == ""


def test_render_priority_order():
    reg = PromptSegmentRegistry.instance()
    reg.register("late", lambda ctx: "LATE", priority=300)
    reg.register("early", lambda ctx: "EARLY", priority=10)
    reg.register("mid", lambda ctx: "MID", priority=100)
    assert reg.render("system_prompt", {}) == "EARLY\n\nMID\n\nLATE"


def test_render_same_priority_sorted_by_id():
    reg = PromptSegmentRegistry.instance()
    reg.register("zzz", lambda ctx: "Z", priority=100)
    reg.register("aaa", lambda ctx: "A", priority=100)
    assert reg.render("system_prompt", {}) == "A\n\nZ"


def test_render_only_matching_anchor():
    reg = PromptSegmentRegistry.instance()
    reg.register("sys", lambda ctx: "SYS", anchor="system_prompt")
    reg.register("pre", lambda ctx: "PRE", anchor="user_prefix")
    assert reg.render("system_prompt", {}) == "SYS"
    assert reg.render("user_prefix", {}) == "PRE"
    assert reg.render("user_suffix", {}) == ""


def test_render_invalid_anchor_returns_empty():
    reg = PromptSegmentRegistry.instance()
    reg.register("sys", lambda ctx: "SYS")
    assert reg.render("bogus", {}) == ""


def test_render_ctx_contains_anchor():
    reg = PromptSegmentRegistry.instance()
    seen = {}

    def _render(ctx):
        seen.update(ctx)
        return "ok"

    reg.register("seg", _render, anchor="user_suffix")
    reg.render("user_suffix", {"agent": "A"})
    assert seen["anchor"] == "user_suffix"
    assert seen["agent"] == "A"


# ----------------------------------------------------------------------
# enabled 判定与异常隔离
# ----------------------------------------------------------------------
def test_render_skips_disabled_segment():
    reg = PromptSegmentRegistry.instance()
    reg.register("on", lambda ctx: "ON", enabled=lambda ctx: True)
    reg.register("off", lambda ctx: "OFF", enabled=lambda ctx: False)
    assert reg.render("system_prompt", {}) == "ON"


def test_render_isolates_exception():
    reg = PromptSegmentRegistry.instance()

    def _boom(ctx):
        raise RuntimeError("boom")

    reg.register("bad", _boom, priority=1)
    reg.register("good", lambda ctx: "GOOD", priority=2)
    assert reg.render("system_prompt", {}) == "GOOD"


def test_render_isolates_enabled_exception():
    reg = PromptSegmentRegistry.instance()

    def _boom(ctx):
        raise RuntimeError("boom")

    reg.register("bad", lambda ctx: "BAD", enabled=_boom, priority=1)
    reg.register("good", lambda ctx: "GOOD", priority=2)
    assert reg.render("system_prompt", {}) == "GOOD"


def test_render_returns_none_skipped():
    reg = PromptSegmentRegistry.instance()
    reg.register("none", lambda ctx: None)
    assert reg.render("system_prompt", {}) == ""


def test_render_non_str_skipped():
    reg = PromptSegmentRegistry.instance()
    reg.register("bad", lambda ctx: 123)
    reg.register("good", lambda ctx: "GOOD", priority=200)
    assert reg.render("system_prompt", {}) == "GOOD"


def test_render_blank_segment_skipped():
    reg = PromptSegmentRegistry.instance()
    reg.register("blank", lambda ctx: "   \n  ")
    assert reg.render("system_prompt", {}) == ""


# ----------------------------------------------------------------------
# 变量插值
# ----------------------------------------------------------------------
def test_interpolate_builtin_variables():
    reg = PromptSegmentRegistry.instance()
    reg.register("seg", lambda ctx: "cwd={{cwd}} date={{date}}")
    out = reg.render("system_prompt", {})
    assert "cwd=" + os.getcwd() in out
    assert "{{" not in out


def test_interpolate_unknown_variable_kept():
    reg = PromptSegmentRegistry.instance()
    reg.register("seg", lambda ctx: "unknown={{no_such_var}}")
    assert reg.render("system_prompt", {}) == "unknown={{no_such_var}}"


def test_interpolate_custom_variable():
    reg = PromptSegmentRegistry.instance()
    reg.register_variable("my_var", lambda ctx: "MY_VALUE", plugin="demo")
    reg.register("seg", lambda ctx: "v={{my_var}}")
    assert reg.render("system_prompt", {}) == "v=MY_VALUE"


def test_interpolate_custom_variable_exception_ignored():
    reg = PromptSegmentRegistry.instance()

    def _boom(ctx):
        raise RuntimeError("boom")

    reg.register_variable("bad_var", _boom, plugin="demo")
    reg.register("seg", lambda ctx: "v={{bad_var}}")
    # 取值失败时变量不参与替换，占位符原样保留
    assert reg.render("system_prompt", {}) == "v={{bad_var}}"


def test_unregister_variable():
    reg = PromptSegmentRegistry.instance()
    reg.register_variable("my_var", lambda ctx: "V", plugin="demo")
    assert reg.get_plugin_variables("demo") == ["my_var"]
    assert reg.unregister_variable("my_var") is True
    assert reg.get_plugin_variables("demo") == []


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")


def _set_prompt_segment_dirs(monkeypatch, dirs):
    import jarvis.jarvis_utils.config as config_mod

    monkeypatch.setattr(
        config_mod, "get_plugin_prompt_segment_dirs", lambda: list(dirs)
    )


def test_load_plugin_segments_from_dir(tmp_path, monkeypatch):
    seg_dir = tmp_path / "plugins" / "demo" / "prompt_segments"
    _write(
        seg_dir / "ctx.py",
        """
        SEGMENT = {
            "id": "demo_ctx",
            "anchor": "system_prompt",
            "priority": 50,
            "description": "demo",
        }

        def render(ctx):
            return "DEMO CONTEXT"
        """,
    )
    _set_prompt_segment_dirs(monkeypatch, [str(seg_dir)])

    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()

    assert reg.get("demo_ctx") is not None
    assert reg.render("system_prompt", {}) == "DEMO CONTEXT"
    # 来源插件登记到 PluginRegistry（可逆效应）
    assert PluginRegistry.instance().get_plugin_prompt_segments("demo") == ["demo_ctx"]


def test_load_plugin_segments_factory(tmp_path, monkeypatch):
    seg_dir = tmp_path / "plugins" / "demo" / "prompt_segments"
    _write(
        seg_dir / "multi.py",
        """
        def _a(ctx):
            return "A"

        def _b(ctx):
            return "B"

        def register_prompt_segments():
            return [
                ("demo_a", _a, "system_prompt", 10, None, "a"),
                ("demo_b", _b, "user_prefix", 20),
            ]
        """,
    )
    _set_prompt_segment_dirs(monkeypatch, [str(seg_dir)])

    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()

    assert reg.render("system_prompt", {}) == "A"
    assert reg.render("user_prefix", {}) == "B"
    assert PluginRegistry.instance().get_plugin_prompt_segments("demo") == [
        "demo_a",
        "demo_b",
    ]


def test_load_plugin_segments_skips_invalid_module(tmp_path, monkeypatch):
    seg_dir = tmp_path / "plugins" / "demo" / "prompt_segments"
    _write(seg_dir / "broken.py", "raise RuntimeError('broken import')\n")
    _write(
        seg_dir / "good.py",
        """
        SEGMENT = {"id": "good_seg", "anchor": "system_prompt"}

        def render(ctx):
            return "GOOD"
        """,
    )
    _set_prompt_segment_dirs(monkeypatch, [str(seg_dir)])

    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()

    assert reg.get("good_seg") is not None
    assert reg.render("system_prompt", {}) == "GOOD"


def test_load_plugin_segments_skips_module_without_contract(tmp_path, monkeypatch):
    seg_dir = tmp_path / "plugins" / "demo" / "prompt_segments"
    _write(seg_dir / "empty.py", "VALUE = 1\n")
    _set_prompt_segment_dirs(monkeypatch, [str(seg_dir)])

    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()

    assert reg.has_segments() is False


def test_load_plugin_segments_ignores_missing_dir(tmp_path, monkeypatch):
    _set_prompt_segment_dirs(monkeypatch, [str(tmp_path / "nope")])
    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()
    assert reg.has_segments() is False


# ----------------------------------------------------------------------
# 撤销与重载
# ----------------------------------------------------------------------
def test_unregister_segments_by_plugin(tmp_path, monkeypatch):
    seg_dir = tmp_path / "plugins" / "demo" / "prompt_segments"
    _write(
        seg_dir / "ctx.py",
        """
        SEGMENT = {"id": "demo_ctx", "anchor": "system_prompt"}

        def render(ctx):
            return "DEMO"
        """,
    )
    _set_prompt_segment_dirs(monkeypatch, [str(seg_dir)])

    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()
    assert reg.has_segments() is True

    count = reg.unregister_segments_by_plugin("demo")
    assert count == 1
    assert reg.has_segments() is False
    assert PluginRegistry.instance().get_plugin_prompt_segments("demo") == []


def test_reload_plugin_segments_replaces_old(tmp_path, monkeypatch):
    seg_dir = tmp_path / "plugins" / "demo" / "prompt_segments"
    _write(
        seg_dir / "ctx.py",
        """
        SEGMENT = {"id": "demo_ctx", "anchor": "system_prompt"}

        def render(ctx):
            return "V1"
        """,
    )
    _set_prompt_segment_dirs(monkeypatch, [str(seg_dir)])

    reg = PromptSegmentRegistry.instance()
    reg.load_plugin_segments()
    assert reg.render("system_prompt", {}) == "V1"

    # 修改片段实现后重载，应替换旧片段而非重复注册
    _write(
        seg_dir / "ctx.py",
        """
        SEGMENT = {"id": "demo_ctx", "anchor": "system_prompt"}

        def render(ctx):
            return "V2"
        """,
    )
    reg.reload_plugin_segments()
    assert reg.render("system_prompt", {}) == "V2"
    assert PluginRegistry.instance().get_plugin_prompt_segments("demo") == ["demo_ctx"]


def test_plugin_registry_revoke_uses_prompt_segment_revoker():
    """PluginRegistry.revoke_plugin 应通过撤销器撤销 prompt 片段。"""
    reg = PromptSegmentRegistry.instance()
    registry = PluginRegistry.instance()
    registry.set_prompt_segment_revoker(reg.unregister_segments_by_plugin)

    reg.register("demo_ctx", lambda ctx: "X", plugin="demo")
    registry.register_prompt_segments("demo", ["demo_ctx"])

    result = registry.revoke_plugin("demo")
    assert result["prompt_segments"] == 1
    assert reg.has_segments() is False


def test_plugin_registry_has_plugin_with_prompt_segments():
    registry = PluginRegistry.instance()
    registry.register_prompt_segment("demo", "demo_ctx")
    assert registry.has_plugin("demo") is True
    assert "demo" in registry.registered_plugins()


def test_plugin_registry_clear_prompt_segments():
    registry = PluginRegistry.instance()
    registry.register_prompt_segments("demo", ["a", "b"])
    registry.clear_prompt_segments("demo")
    assert registry.get_plugin_prompt_segments("demo") == []
