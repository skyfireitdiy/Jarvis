# -*- coding: utf-8 -*-
"""tool_call_parsers 扩展点测试（Issue #377）。

覆盖：
- 扩展点字段登记（白名单 + api_version=1.2）
- 解析器优先级排序（降序，同优先级按名字）
- 异常隔离：单个解析器抛异常不影响其他解析器
- 返回值非法/缺字段时被过滤
- 插件登记与 revoke_plugin 精确撤销（不影响其他插件/非插件解析器）
- ToolRegistry._extract_tool_calls 集成：插件解析器先于内置解析器执行
- 无插件注册时行为与引入扩展点前一致
- 目录加载：单解析器模块约定 + 工厂函数约定
"""

import os
import sys
import textwrap

import pytest

from jarvis.jarvis_tools.plugin_registry import PluginRegistry
from jarvis.jarvis_tools.tool_call_parsers import ToolCallParserRegistry
from jarvis.jarvis_utils.utils import _PLUGIN_EXTENSION_FIELDS
from jarvis.jarvis_utils.utils import _PLUGIN_EXTENSION_FIELD_API_VERSION


@pytest.fixture
def parser_registry():
    """提供隔离的解析器注册表与插件注册表（测试后清理）。"""
    registry = ToolCallParserRegistry.instance()
    plugin_registry = PluginRegistry.instance()
    registry.clear()
    plugin_registry.clear()
    yield registry, plugin_registry
    registry.clear()
    plugin_registry.clear()


def test_extension_field_registered():
    """tool_call_parsers 已纳入扩展点白名单并登记 api_version=1.2。"""
    assert "tool_call_parsers" in _PLUGIN_EXTENSION_FIELDS
    assert _PLUGIN_EXTENSION_FIELD_API_VERSION["tool_call_parsers"] == "1.2"


def test_parse_priority_descending(parser_registry):
    """解析器按 priority 降序执行，结果按执行顺序合并。"""
    registry, _ = parser_registry
    order = []

    def low(content):
        order.append("low")
        return [{"name": "low_tool", "arguments": {}}]

    def high(content):
        order.append("high")
        return [{"name": "high_tool", "arguments": {}}]

    registry.register("low", low, priority=1)
    registry.register("high", high, priority=100)

    results = registry.parse("content")

    assert order == ["high", "low"]
    assert [r["name"] for r in results] == ["high_tool", "low_tool"]


def test_same_priority_sorted_by_name(parser_registry):
    """同优先级解析器按名字升序执行，保证确定性。"""
    registry, _ = parser_registry
    order = []

    def make(name):
        def _parser(content):
            order.append(name)
            return []

        return _parser

    registry.register("zeta", make("zeta"), priority=5)
    registry.register("alpha", make("alpha"), priority=5)

    registry.parse("content")

    assert order == ["alpha", "zeta"]


def test_parser_exception_isolated(parser_registry):
    """单个解析器抛异常被隔离，不影响其他解析器。"""
    registry, _ = parser_registry

    def boom(content):
        raise RuntimeError("解析炸了")

    def ok(content):
        return [{"name": "ok_tool", "arguments": {"a": 1}}]

    registry.register("boom", boom, priority=100)
    registry.register("ok", ok, priority=1)

    results = registry.parse("content")

    assert results == [{"name": "ok_tool", "arguments": {"a": 1}}]


def test_invalid_return_filtered(parser_registry):
    """非列表返回值与缺字段项被过滤，不影响合法项。"""
    registry, _ = parser_registry

    registry.register("bad_type", lambda c: "not a list", priority=30)
    registry.register(
        "partial",
        lambda c: [{"name": "no_args"}, {"arguments": {}}, "junk"],
        priority=20,
    )
    registry.register(
        "good",
        lambda c: [{"name": "good_tool", "arguments": {"x": 1}}],
        priority=10,
    )

    results = registry.parse("content")

    assert results == [{"name": "good_tool", "arguments": {"x": 1}}]


def test_plugin_revoke_removes_only_that_plugin(parser_registry):
    """revoke_plugin 精确撤销该插件的解析器，保留其他插件与非插件解析器。"""
    registry, plugin_registry = parser_registry
    plugin_registry.set_tool_call_parser_revoker(
        registry.unregister_parsers_by_plugin
    )

    plugin_registry.register_tool_call_parsers("demo", ["demo_a", "demo_b"])
    registry.register("demo_a", lambda c: [], plugin="demo")
    registry.register("demo_b", lambda c: [], plugin="demo")
    registry.register("other_plugin", lambda c: [], plugin="other")
    registry.register("standalone", lambda c: [])

    result = plugin_registry.revoke_plugin("demo")

    assert result["tool_call_parsers"] == 2
    remaining = {p["name"] for p in registry.list_parsers()}
    assert remaining == {"other_plugin", "standalone"}
    assert plugin_registry.has_plugin("demo") is False


def test_extract_tool_calls_uses_plugin_parser_first(parser_registry):
    """_extract_tool_calls 集成：插件解析器结果先于内置解析器出现在结果中。"""
    registry, _ = parser_registry
    from jarvis.jarvis_tools.registry import ToolRegistry

    # 自定义格式：内置解析器无法识别
    registry.register(
        "custom_fmt",
        lambda c: (
            [{"name": "read_code", "arguments": {"files": []}}]
            if "CUSTOM_CALL" in c
            else []
        ),
        priority=50,
    )

    tool_calls, err, _ = ToolRegistry._extract_tool_calls(
        "CUSTOM_CALL read_code", None
    )

    assert err == ""
    assert any(tc.get("name") == "read_code" for tc in tool_calls)


def test_extract_tool_calls_unchanged_without_plugins(parser_registry):
    """无插件解析器注册时，内置解析行为保持不变。"""
    from jarvis.jarvis_tools.registry import ToolRegistry

    content = 'read_code({"files": [{"path": "a.py"}]})'
    tool_calls, err, _ = ToolRegistry._extract_tool_calls(content, None)

    assert err == ""
    assert len(tool_calls) == 1
    assert tool_calls[0]["name"] == "read_code"
    assert tool_calls[0]["arguments"] == {"files": [{"path": "a.py"}]}


def test_extract_tool_calls_survives_parser_crash(parser_registry):
    """插件解析器崩溃时，内置解析仍能正常工作。"""
    registry, _ = parser_registry
    from jarvis.jarvis_tools.registry import ToolRegistry

    def boom(content):
        raise RuntimeError("崩溃")

    registry.register("boom", boom, priority=100)

    tool_calls, err, _ = ToolRegistry._extract_tool_calls(
        'read_code({"files": []})', None
    )

    assert err == ""
    assert tool_calls and tool_calls[0]["name"] == "read_code"


def test_load_plugin_parsers_single_module(parser_registry, tmp_path, monkeypatch):
    """目录加载：模块级 parse_tool_calls + 常量约定。"""
    registry, plugin_registry = parser_registry
    plugin_dir = tmp_path / "plugins" / "myplugin" / "tool_call_parsers"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "my_fmt.py").write_text(
        textwrap.dedent(
            """
            TOOL_CALL_PARSER_NAME = "my_fmt_parser"
            TOOL_CALL_PARSER_PRIORITY = 42
            TOOL_CALL_PARSER_DESCRIPTION = "自定义格式"

            def parse_tool_calls(content):
                return [{"name": "my_tool", "arguments": {"v": 1}}]
            """
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_tool_call_parser_dirs",
        lambda: [str(plugin_dir)],
    )
    registry.load_plugin_parsers()

    parser = registry.get("my_fmt_parser")
    assert parser is not None
    assert parser.priority == 42
    assert parser.plugin == "myplugin"
    assert plugin_registry.get_plugin_tool_call_parsers("myplugin") == [
        "my_fmt_parser"
    ]
    # 清理 sys.path 与已导入模块，避免污染其他测试
    if str(plugin_dir) in sys.path:
        sys.path.remove(str(plugin_dir))
    sys.modules.pop("my_fmt", None)


def test_load_plugin_parsers_factory(parser_registry, tmp_path, monkeypatch):
    """目录加载：register_tool_call_parsers() 工厂约定（单文件多解析器）。"""
    registry, plugin_registry = parser_registry
    plugin_dir = tmp_path / "plugins" / "multi" / "tool_call_parsers"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "multi_fmt.py").write_text(
        textwrap.dedent(
            """
            def _a(content):
                return []

            def _b(content):
                return []

            def register_tool_call_parsers():
                return [
                    ("fmt_a", _a, 10, "格式A"),
                    ("fmt_b", _b, 20),
                ]
            """
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_tool_call_parser_dirs",
        lambda: [str(plugin_dir)],
    )
    registry.load_plugin_parsers()

    assert registry.get("fmt_a").priority == 10
    assert registry.get("fmt_a").description == "格式A"
    assert registry.get("fmt_b").priority == 20
    assert sorted(plugin_registry.get_plugin_tool_call_parsers("multi")) == [
        "fmt_a",
        "fmt_b",
    ]
    if str(plugin_dir) in sys.path:
        sys.path.remove(str(plugin_dir))
    sys.modules.pop("multi_fmt", None)


def test_reload_plugin_parsers(parser_registry, tmp_path, monkeypatch):
    """reload_plugin_parsers 先撤销旧解析器再按最新配置重载。"""
    registry, plugin_registry = parser_registry
    plugin_dir = tmp_path / "plugins" / "reloadable" / "tool_call_parsers"
    plugin_dir.mkdir(parents=True)
    module_file = plugin_dir / "reload_fmt.py"
    module_file.write_text(
        "def parse_tool_calls(content):\n    return []\n", encoding="utf-8"
    )

    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_tool_call_parser_dirs",
        lambda: [str(plugin_dir)],
    )
    registry.load_plugin_parsers()
    assert registry.get("reload_fmt") is not None

    # 重载后仍只有一个（不重复累积）
    registry.reload_plugin_parsers()
    assert len(registry.get_plugin_parsers("reloadable")) == 1

    if str(plugin_dir) in sys.path:
        sys.path.remove(str(plugin_dir))
    sys.modules.pop("reload_fmt", None)
