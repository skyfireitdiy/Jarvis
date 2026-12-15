# -*- coding: utf-8 -*-
"""rule_selectors 扩展点（接口版本 1.9）测试。

覆盖：
- 选择器注册 / 查询 / 撤销 / 优先级排序
- select 链语义（None 不处理、list 替换、NO_RULES_NEEDED）
- filter_rules 链语义（None 不修改、list 过滤/修改）
- 异常隔离与非法返回值
- 目录加载（SELECTOR + 函数约定 / register_rule_selectors 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何选择器时零开销（行为与引入前一致）
- 消费点集成：RulesManager.select_rule_by_task / match_task_cheap
"""

import textwrap
from typing import Any

import pytest

from jarvis.jarvis_agent.rule_selectors import (
    NO_RULES_NEEDED,
    RuleSelectorRegistry,
)
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空选择器注册表与插件登记，保证测试隔离。"""
    RuleSelectorRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    RuleSelectorRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个选择器模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _patch_dirs(monkeypatch, directory):
    """把插件规则选择器目录配置指向测试目录。"""
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_rule_selector_dirs",
        lambda: [str(directory)],
    )


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: ["builtin:x.md"])
    selector = reg.get("s_a")
    assert selector is not None
    assert selector.id == "s_a"
    assert selector.priority == 100
    assert reg.has_selectors() is True


def test_register_invalid_priority_falls_back_to_100():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: None, priority="bad")  # ty: ignore[invalid-argument-type]
    selector = reg.get("s_a")
    assert selector is not None
    assert selector.priority == 100


def test_unregister():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: None)
    assert reg.unregister("s_a") is True
    assert reg.unregister("s_a") is False
    assert reg.has_selectors() is False


def test_list_selectors_sorted_by_priority_then_id():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_b", select=lambda task, ctx: None, priority=10)
    reg.register("s_a", select=lambda task, ctx: None, priority=10)
    reg.register("s_c", select=lambda task, ctx: None, priority=5)
    ids = [item["id"] for item in reg.list_selectors()]
    assert ids == ["s_c", "s_a", "s_b"]


# ----------------------------------------------------------------------
# select 链语义
# ----------------------------------------------------------------------
def test_select_returns_none_without_selectors():
    reg = RuleSelectorRegistry.instance()
    assert reg.has_selectors() is False
    assert reg.select("帮我修 bug", {}) is None


def test_select_none_means_not_handled():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: None)
    assert reg.select("任务", {}) is None


def test_select_list_replaces_result():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: ["builtin:a.md"])
    assert reg.select("任务", {}) == ["builtin:a.md"]


def test_select_first_non_none_wins_by_priority():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_low", select=lambda task, ctx: ["builtin:low.md"], priority=1)
    reg.register("s_high", select=lambda task, ctx: ["builtin:high.md"], priority=2)
    assert reg.select("任务", {}) == ["builtin:low.md"]


def test_select_skips_none_then_takes_next():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: None, priority=1)
    reg.register("s_b", select=lambda task, ctx: ["builtin:b.md"], priority=2)
    assert reg.select("任务", {}) == ["builtin:b.md"]


def test_select_no_rules_needed_marker():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: [NO_RULES_NEEDED])
    assert reg.select("任务", {}) == [NO_RULES_NEEDED]


def test_select_isolates_exception():
    reg = RuleSelectorRegistry.instance()

    def _boom(task, ctx):
        raise RuntimeError("boom")

    reg.register("s_boom", select=_boom, priority=1)
    reg.register("s_ok", select=lambda task, ctx: ["builtin:ok.md"], priority=2)
    assert reg.select("任务", {}) == ["builtin:ok.md"]


def test_select_isolates_invalid_return_type():
    reg = RuleSelectorRegistry.instance()
    reg.register(
        "s_bad",
        select=lambda task, ctx: 123,  # ty: ignore[invalid-argument-type]
        priority=1,
    )
    reg.register("s_ok", select=lambda task, ctx: ["builtin:ok.md"], priority=2)
    assert reg.select("任务", {}) == ["builtin:ok.md"]


def test_select_normalizes_str_and_strips():
    reg = RuleSelectorRegistry.instance()
    reg.register(
        "s_a",
        select=lambda task, ctx: "  builtin:a.md ",  # ty: ignore[invalid-argument-type]
    )
    assert reg.select("任务", {}) == ["builtin:a.md"]


def test_select_context_contains_task_description():
    seen = {}

    def _capture(task, ctx):
        seen["task"] = task
        seen["ctx"] = ctx
        return None

    reg = RuleSelectorRegistry.instance()
    reg.register("s_capture", select=_capture)
    reg.select("修 bug", {"rules_manager": "rm"})
    assert seen["task"] == "修 bug"
    assert seen["ctx"]["task_description"] == "修 bug"
    assert seen["ctx"]["rules_manager"] == "rm"


# ----------------------------------------------------------------------
# filter_rules 链语义
# ----------------------------------------------------------------------
def test_filter_rules_no_selectors_returns_input():
    reg = RuleSelectorRegistry.instance()
    assert reg.filter_rules("任务", ["a", "b"], {}) == ["a", "b"]


def test_filter_rules_none_means_no_change():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", filter_rules=lambda task, names, ctx: None)
    assert reg.filter_rules("任务", ["a", "b"], {}) == ["a", "b"]


def test_filter_rules_list_filters():
    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", filter_rules=lambda task, names, ctx: [n for n in names if n != "b"])
    assert reg.filter_rules("任务", ["a", "b", "c"], {}) == ["a", "c"]


def test_filter_rules_chained_in_priority_order():
    reg = RuleSelectorRegistry.instance()
    reg.register(
        "s_1",
        filter_rules=lambda task, names, ctx: [n for n in names if n != "a"],
        priority=1,
    )
    reg.register(
        "s_2",
        filter_rules=lambda task, names, ctx: names + ["z"],
        priority=2,
    )
    assert reg.filter_rules("任务", ["a", "b"], {}) == ["b", "z"]


def test_filter_rules_isolates_exception():
    reg = RuleSelectorRegistry.instance()

    def _boom(task, names, ctx):
        raise RuntimeError("boom")

    reg.register("s_boom", filter_rules=_boom, priority=1)
    reg.register("s_ok", filter_rules=lambda task, names, ctx: ["only"], priority=2)
    assert reg.filter_rules("任务", ["a", "b"], {}) == ["only"]


def test_filter_rules_isolates_invalid_return_type():
    reg = RuleSelectorRegistry.instance()
    reg.register(
        "s_bad",
        filter_rules=lambda task, names, ctx: 42,  # ty: ignore[invalid-argument-type]
        priority=1,
    )
    assert reg.filter_rules("任务", ["a", "b"], {}) == ["a", "b"]


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_selectors_from_directory(tmp_path, monkeypatch):
    selector_dir = tmp_path / "plugins" / "demo" / "selectors"
    _write_module(
        selector_dir,
        "my_sel.py",
        """
        SELECTOR = {"id": "my_sel", "priority": 5, "description": "demo"}

        def select(task_description, ctx):
            return ["builtin:my.md"]
        """,
    )
    _patch_dirs(monkeypatch, selector_dir)
    reg = RuleSelectorRegistry.instance()
    reg.load_plugin_selectors()
    selector = reg.get("my_sel")
    assert selector is not None
    assert selector.priority == 5
    assert selector.plugin == "demo"
    assert reg.select("任务", {}) == ["builtin:my.md"]


def test_load_plugin_selectors_factory(tmp_path, monkeypatch):
    selector_dir = tmp_path / "plugins" / "demo" / "selectors"
    _write_module(
        selector_dir,
        "factory.py",
        """
        def _sel(task_description, ctx):
            return ["builtin:x.md"]

        def register_rule_selectors():
            return [("f_a", {"select": _sel}, 3, "factory selector")]
        """,
    )
    _patch_dirs(monkeypatch, selector_dir)
    reg = RuleSelectorRegistry.instance()
    reg.load_plugin_selectors()
    selector = reg.get("f_a")
    assert selector is not None
    assert selector.priority == 3
    assert selector.description == "factory selector"
    assert reg.select("任务", {}) == ["builtin:x.md"]


def test_load_plugin_selectors_skips_invalid_module(tmp_path, monkeypatch):
    selector_dir = tmp_path / "plugins" / "demo" / "selectors"
    _write_module(selector_dir, "no_funcs.py", "X = 1\n")
    _patch_dirs(monkeypatch, selector_dir)
    reg = RuleSelectorRegistry.instance()
    reg.load_plugin_selectors()
    assert reg.has_selectors() is False


def test_load_plugin_selectors_isolates_exception(tmp_path, monkeypatch):
    selector_dir = tmp_path / "plugins" / "demo" / "selectors"
    _write_module(selector_dir, "broken.py", "raise RuntimeError('bad')\n")
    _write_module(
        selector_dir,
        "good.py",
        """
        def select(task_description, ctx):
            return ["builtin:good.md"]
        """,
    )
    _patch_dirs(monkeypatch, selector_dir)
    reg = RuleSelectorRegistry.instance()
    reg.load_plugin_selectors()
    assert reg.get("good") is not None


def test_reload_plugin_selectors_unregisters_old(tmp_path, monkeypatch):
    selector_dir = tmp_path / "plugins" / "demo" / "selectors"
    _write_module(
        selector_dir,
        "my_sel.py",
        """
        def select(task_description, ctx):
            return ["builtin:a.md"]
        """,
    )
    _patch_dirs(monkeypatch, selector_dir)
    reg = RuleSelectorRegistry.instance()
    reg.load_plugin_selectors()
    assert reg.get("my_sel") is not None
    (selector_dir / "my_sel.py").unlink()
    reg.reload_plugin_selectors()
    assert reg.get("my_sel") is None


def test_plugin_registry_registration_and_revoke(tmp_path, monkeypatch):
    selector_dir = tmp_path / "plugins" / "myplugin" / "selectors"
    _write_module(
        selector_dir,
        "my_sel.py",
        """
        SELECTOR = {"id": "my_sel"}

        def select(task_description, ctx):
            return ["builtin:a.md"]
        """,
    )
    _patch_dirs(monkeypatch, selector_dir)
    reg = RuleSelectorRegistry.instance()
    reg.load_plugin_selectors()
    plugin_registry = PluginRegistry.instance()
    assert plugin_registry.get_plugin_rule_selectors("myplugin") == ["my_sel"]
    assert plugin_registry.has_plugin("myplugin")
    plugin_registry.set_rule_selector_revoker(reg.unregister_selectors_by_plugin)
    result = plugin_registry.revoke_plugin("myplugin")
    assert result["rule_selectors"] == 1
    assert reg.get("my_sel") is None


# ----------------------------------------------------------------------
# 消费点集成：RulesManager
# ----------------------------------------------------------------------
class _FakeRulesManager:
    """最小 RulesManager 替身：仅提供 select_rule_by_task 依赖的属性。"""

    def __init__(self):
        self.get_all_available_rule_names_called = False

    def get_all_available_rule_names(self):
        self.get_all_available_rule_names_called = True
        return {}


def test_select_rule_by_task_replaced_by_plugin(monkeypatch):
    from jarvis.jarvis_agent.rules_manager import RulesManager

    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: ["builtin:my.md"])
    fake: Any = _FakeRulesManager()
    result = RulesManager.select_rule_by_task(fake, "任务")
    assert result == ["builtin:my.md"]
    # 插件替换后不再走内置逻辑
    assert fake.get_all_available_rule_names_called is False


def test_select_rule_by_task_without_selectors_unchanged(monkeypatch):
    from jarvis.jarvis_agent.rules_manager import RulesManager

    fake: Any = _FakeRulesManager()
    result = RulesManager.select_rule_by_task(fake, "任务")
    assert result is None
    assert fake.get_all_available_rule_names_called is True


def test_match_task_cheap_replaced_by_plugin():
    from jarvis.jarvis_agent.rules_manager import RulesManager

    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: ["r1", "r2", "r3", "r4"])
    fake: Any = _FakeRulesManager()
    result = RulesManager.match_task_cheap(fake, "任务", max_rules=2)
    assert result == ["r1", "r2"]


def test_match_task_cheap_no_rules_needed_marker():
    from jarvis.jarvis_agent.rules_manager import RulesManager

    reg = RuleSelectorRegistry.instance()
    reg.register("s_a", select=lambda task, ctx: [NO_RULES_NEEDED])
    fake: Any = _FakeRulesManager()
    assert RulesManager.match_task_cheap(fake, "任务") == []


def test_match_task_cheap_passes_cheap_mode_in_ctx():
    from jarvis.jarvis_agent.rules_manager import RulesManager

    seen = {}

    def _capture(task, ctx):
        seen.update(ctx)
        return None

    reg = RuleSelectorRegistry.instance()
    reg.register("s_capture", select=_capture)
    fake: Any = _FakeRulesManager()
    try:
        RulesManager.match_task_cheap(fake, "任务")
    except Exception:
        pass
    assert seen.get("mode") == "cheap"
