# -*- coding: utf-8 -*-
"""context_compressors 扩展点（Issue #380）测试。

覆盖：
- 策略注册 / 查询 / 撤销
- 优先级排序（priority 升序，同优先级按 ID 升序）
- match.model 通配匹配
- compress 链式调用（首个非 None 生效、全部 None 降级、无策略直接 None）
- 异常隔离与非法返回值处理
- should_trigger 覆盖默认触发阈值
- 目录加载（STRATEGY + compress 约定 / register_context_compressors 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何策略时 compress 返回 None（保证无插件时行为不变）
"""

import textwrap

import pytest

from jarvis.jarvis_agent.context_compressors import (
    DEFAULT_TRIGGER_RATIO,
    ContextCompressorRegistry,
)
from jarvis.jarvis_tools.plugin_registry import PluginRegistry

MESSAGES = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "hi"},
]


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空策略注册表与插件登记，保证测试隔离。"""
    ContextCompressorRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    ContextCompressorRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个策略模块文件，返回目录路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages)
    compressor = reg.get("c_a")
    assert compressor is not None
    assert compressor.id == "c_a"
    assert compressor.priority == 100
    assert reg.has_compressors() is True


def test_register_invalid_priority_falls_back_to_100():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages, priority="bad")
    assert reg.get("c_a").priority == 100


def test_register_invalid_trigger_ratio_ignored():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages, trigger_ratio="bad")
    assert reg.get("c_a").trigger_ratio is None


def test_unregister():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages)
    assert reg.unregister("c_a") is True
    assert reg.unregister("c_a") is False
    assert reg.has_compressors() is False


def test_list_compressors_sorted_by_priority_then_id():
    reg = ContextCompressorRegistry.instance()
    reg.register("b", lambda messages, ctx: messages, priority=50)
    reg.register("a", lambda messages, ctx: messages, priority=50)
    reg.register("c", lambda messages, ctx: messages, priority=10)
    assert [item["id"] for item in reg.list_compressors()] == ["c", "a", "b"]


def test_list_compressors_serializable_fields():
    reg = ContextCompressorRegistry.instance()
    reg.register(
        "c_a",
        lambda messages, ctx: messages,
        priority=7,
        match={"model": "gpt-*"},
        trigger_ratio=0.75,
        description="desc",
        plugin="demo",
    )
    item = reg.list_compressors()[0]
    assert item["priority"] == 7
    assert item["match"] == {"model": "gpt-*"}
    assert item["trigger_ratio"] == 0.75
    assert item["description"] == "desc"
    assert item["plugin"] == "demo"


# ----------------------------------------------------------------------
# match.model 通配匹配
# ----------------------------------------------------------------------
def test_matches_model_empty_pattern_matches_all():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages)
    compressor = reg.get("c_a")
    assert compressor.matches_model("gpt-4") is True
    assert compressor.matches_model("") is True


def test_matches_model_wildcard():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages, match={"model": "gpt-*"})
    compressor = reg.get("c_a")
    assert compressor.matches_model("gpt-4") is True
    assert compressor.matches_model("qwen-max") is False
    assert compressor.matches_model("") is False


# ----------------------------------------------------------------------
# compress 链式调用
# ----------------------------------------------------------------------
def test_compress_first_non_none_wins():
    reg = ContextCompressorRegistry.instance()
    calls = []

    def first(messages, ctx):
        calls.append("first")
        return None

    def second(messages, ctx):
        calls.append("second")
        return [{"role": "user", "content": "compressed"}]

    def third(messages, ctx):
        calls.append("third")
        return [{"role": "user", "content": "never"}]

    reg.register("first", first, priority=10)
    reg.register("second", second, priority=20)
    reg.register("third", third, priority=30)
    result = reg.compress(MESSAGES, {"model_name": "gpt-4"})
    assert result == [{"role": "user", "content": "compressed"}]
    assert calls == ["first", "second"]


def test_compress_all_none_returns_none():
    reg = ContextCompressorRegistry.instance()
    reg.register("a", lambda messages, ctx: None)
    reg.register("b", lambda messages, ctx: None)
    assert reg.compress(MESSAGES, {"model_name": "gpt-4"}) is None


def test_compress_without_compressors_returns_none_without_calls():
    reg = ContextCompressorRegistry.instance()
    assert reg.compress(MESSAGES, {"model_name": "gpt-4"}) is None


def test_compress_skips_non_matching_model():
    reg = ContextCompressorRegistry.instance()
    reg.register(
        "gpt_only",
        lambda messages, ctx: [{"role": "user", "content": "gpt"}],
        match={"model": "gpt-*"},
    )
    reg.register(
        "fallback", lambda messages, ctx: [{"role": "user", "content": "fallback"}]
    )
    result = reg.compress(MESSAGES, {"model_name": "qwen-max"})
    assert result == [{"role": "user", "content": "fallback"}]


def test_compress_passes_messages_and_ctx():
    reg = ContextCompressorRegistry.instance()
    captured = {}

    def compress(messages, ctx):
        captured["messages"] = messages
        captured["ctx"] = ctx
        return None

    reg.register("c_a", compress)
    reg.compress(MESSAGES, {"model_name": "gpt-4", "agent": "ag"})
    assert captured["messages"] == MESSAGES
    assert captured["ctx"]["model_name"] == "gpt-4"
    assert captured["ctx"]["agent"] == "ag"
    assert captured["ctx"]["messages"] == MESSAGES


# ----------------------------------------------------------------------
# 异常隔离与非法返回
# ----------------------------------------------------------------------
def test_compress_isolates_exception_and_continues():
    reg = ContextCompressorRegistry.instance()

    def boom(messages, ctx):
        raise RuntimeError("boom")

    reg.register("boom", boom, priority=10)
    reg.register(
        "ok",
        lambda messages, ctx: [{"role": "user", "content": "ok"}],
        priority=20,
    )
    assert reg.compress(MESSAGES, {"model_name": "m"}) == [
        {"role": "user", "content": "ok"}
    ]


def test_compress_skips_non_list_result():
    reg = ContextCompressorRegistry.instance()
    reg.register("bad", lambda messages, ctx: "not a list", priority=10)
    reg.register(
        "ok", lambda messages, ctx: [{"role": "user", "content": "ok"}], priority=20
    )
    assert reg.compress(MESSAGES, {"model_name": "m"}) == [
        {"role": "user", "content": "ok"}
    ]


def test_compress_skips_non_dict_items():
    reg = ContextCompressorRegistry.instance()
    reg.register("bad", lambda messages, ctx: ["not a dict"], priority=10)
    reg.register(
        "ok", lambda messages, ctx: [{"role": "user", "content": "ok"}], priority=20
    )
    assert reg.compress(MESSAGES, {"model_name": "m"}) == [
        {"role": "user", "content": "ok"}
    ]


def test_compress_skips_empty_list():
    reg = ContextCompressorRegistry.instance()
    reg.register("empty", lambda messages, ctx: [], priority=10)
    reg.register(
        "ok", lambda messages, ctx: [{"role": "user", "content": "ok"}], priority=20
    )
    assert reg.compress(MESSAGES, {"model_name": "m"}) == [
        {"role": "user", "content": "ok"}
    ]


# ----------------------------------------------------------------------
# should_trigger
# ----------------------------------------------------------------------
def test_should_trigger_returns_declared_ratio():
    """should_trigger 只解析阈值，是否触发由调用方与已用比例比较决定。"""
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages, trigger_ratio=0.75)
    assert reg.should_trigger("gpt-4", 0.80) == 0.75
    assert reg.should_trigger("gpt-4", 0.50) == 0.75
    assert reg.should_trigger("gpt-4", 0.0) == 0.75


def test_should_trigger_first_matching_ratio_wins():
    reg = ContextCompressorRegistry.instance()
    reg.register("a", lambda messages, ctx: messages, priority=10, trigger_ratio=0.7)
    reg.register("b", lambda messages, ctx: messages, priority=20, trigger_ratio=0.8)
    assert reg.should_trigger("gpt-4", 0.9) == 0.7


def test_should_trigger_skips_non_matching_model():
    reg = ContextCompressorRegistry.instance()
    reg.register(
        "gpt_only",
        lambda messages, ctx: messages,
        match={"model": "gpt-*"},
        trigger_ratio=0.7,
    )
    assert reg.should_trigger("qwen-max", 0.9) is None


def test_should_trigger_none_without_ratio():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages)
    assert reg.should_trigger("gpt-4", 0.99) is None


def test_should_trigger_none_without_compressors():
    reg = ContextCompressorRegistry.instance()
    assert reg.should_trigger("gpt-4", 0.99) is None


@pytest.mark.parametrize("ratio", [0, 0.0, 1.5, -0.2, float("nan")])
def test_should_trigger_ignores_invalid_ratio(ratio):
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages, trigger_ratio=ratio)
    assert reg.should_trigger("gpt-4", 0.99) is None


def test_should_trigger_ignores_non_numeric_used_ratio():
    reg = ContextCompressorRegistry.instance()
    reg.register("c_a", lambda messages, ctx: messages, trigger_ratio=0.75)
    assert reg.should_trigger("gpt-4", "bad") is None


def test_default_trigger_ratio_constant():
    assert DEFAULT_TRIGGER_RATIO == 0.90


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def _patch_dirs(monkeypatch, directories):
    import jarvis.jarvis_utils.config as config_module

    monkeypatch.setattr(
        config_module,
        "get_plugin_context_compressor_dirs",
        lambda: list(directories),
    )


def test_load_plugin_compressors_from_strategy_module(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "demo" / "compressors"
    _write_module(
        plugin_dir,
        "my_compressor.py",
        """
        STRATEGY = {
            "id": "demo_compact",
            "priority": 10,
            "match": {"model": "gpt-*"},
            "trigger_ratio": 0.7,
            "description": "demo",
        }

        def compress(messages, ctx):
            return [{"role": "user", "content": "demo"}]
        """,
    )
    _patch_dirs(monkeypatch, [str(plugin_dir)])

    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()

    compressor = reg.get("demo_compact")
    assert compressor is not None
    assert compressor.plugin == "demo"
    assert compressor.priority == 10
    assert compressor.trigger_ratio == 0.7
    assert "demo_compact" in PluginRegistry.instance().get_plugin_context_compressors(
        "demo"
    )
    assert reg.compress(MESSAGES, {"model_name": "gpt-4"}) == [
        {"role": "user", "content": "demo"}
    ]


def test_load_plugin_compressors_id_defaults_to_file_stem(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "demo" / "compressors"
    _write_module(
        plugin_dir,
        "stem_name.py",
        """
        STRATEGY = {}

        def compress(messages, ctx):
            return None
        """,
    )
    _patch_dirs(monkeypatch, [str(plugin_dir)])

    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()
    assert reg.get("stem_name") is not None


def test_load_plugin_compressors_from_factory(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "demo" / "compressors"
    _write_module(
        plugin_dir,
        "factory.py",
        """
        def _compress(messages, ctx):
            return [{"role": "user", "content": "factory"}]

        def register_context_compressors():
            return [
                ("factory_a", _compress, 5, {"model": "gpt-*"}, 0.6, "a"),
                ("factory_b", _compress),
            ]
        """,
    )
    _patch_dirs(monkeypatch, [str(plugin_dir)])

    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()

    a = reg.get("factory_a")
    b = reg.get("factory_b")
    assert a is not None and a.priority == 5
    assert a.match == {"model": "gpt-*"}
    assert a.trigger_ratio == 0.6
    assert b is not None and b.priority == 100
    registered = PluginRegistry.instance().get_plugin_context_compressors("demo")
    assert registered == ["factory_a", "factory_b"]


def test_load_plugin_compressors_skips_invalid_module(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "demo" / "compressors"
    _write_module(
        plugin_dir,
        "invalid.py",
        """
        SOMETHING = 1
        """,
    )
    _patch_dirs(monkeypatch, [str(plugin_dir)])

    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()
    assert reg.has_compressors() is False


def test_load_plugin_compressors_skips_missing_dir(tmp_path, monkeypatch):
    _patch_dirs(monkeypatch, [str(tmp_path / "not_exists")])
    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()
    assert reg.has_compressors() is False


def test_reload_picks_up_new_implementation(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "demo" / "compressors"
    path = _write_module(
        plugin_dir,
        "my_compressor.py",
        """
        STRATEGY = {"id": "demo_compact"}

        def compress(messages, ctx):
            return [{"role": "user", "content": "v1"}]
        """,
    )
    _patch_dirs(monkeypatch, [str(plugin_dir)])

    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()
    assert reg.compress(MESSAGES, {"model_name": "m"}) == [
        {"role": "user", "content": "v1"}
    ]

    path.write_text(
        textwrap.dedent(
            """
            STRATEGY = {"id": "demo_compact"}

            def compress(messages, ctx):
                return [{"role": "user", "content": "v2"}]
            """
        ),
        encoding="utf-8",
    )
    reg.reload_plugin_compressors()
    assert reg.compress(MESSAGES, {"model_name": "m"}) == [
        {"role": "user", "content": "v2"}
    ]


def test_reload_removes_plugin_declaration(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "demo" / "compressors"
    _write_module(
        plugin_dir,
        "my_compressor.py",
        """
        STRATEGY = {"id": "demo_compact"}

        def compress(messages, ctx):
            return [{"role": "user", "content": "v1"}]
        """,
    )
    _patch_dirs(monkeypatch, [str(plugin_dir)])

    reg = ContextCompressorRegistry.instance()
    reg.load_plugin_compressors()
    assert reg.has_compressors() is True

    # 插件撤销声明后重载，策略应被清除
    _patch_dirs(monkeypatch, [])
    reg.reload_plugin_compressors()
    assert reg.has_compressors() is False


# ----------------------------------------------------------------------
# 插件登记 / 撤销
# ----------------------------------------------------------------------
def test_unregister_compressors_by_plugin():
    reg = ContextCompressorRegistry.instance()
    registry = PluginRegistry.instance()
    reg.register("a", lambda messages, ctx: messages, plugin="demo")
    reg.register("b", lambda messages, ctx: messages, plugin="demo")
    registry.register_context_compressors("demo", ["a", "b"])

    assert reg.unregister_compressors_by_plugin("demo") == 2
    assert reg.has_compressors() is False
    assert registry.get_plugin_context_compressors("demo") == []


def test_get_plugin_compressors_sorted():
    reg = ContextCompressorRegistry.instance()
    reg.register("b", lambda messages, ctx: messages, plugin="demo")
    reg.register("a", lambda messages, ctx: messages, plugin="demo")
    assert reg.get_plugin_compressors("demo") == ["a", "b"]


def test_clear():
    reg = ContextCompressorRegistry.instance()
    reg.register("a", lambda messages, ctx: messages, plugin="demo")
    reg.clear()
    assert reg.has_compressors() is False
    assert reg.get_plugin_compressors("demo") == []
