# -*- coding: utf-8 -*-
"""插件工具调用解析器注册表（tool_call_parsers 扩展点，Issue #377）。

背景：模型输出的畸形 tool_call 目前全靠 ``ToolRegistry._extract_tool_calls``
内置的 9 个硬编码正则解析器兜底。新模型/新格式出现时，用户只能改 Jarvis 源码。
本扩展点让插件以声明方式注册解析器，无需改内核。

插件 config.yaml 通过 ``tool_call_parsers`` 字段声明解析器实现目录：

    tool_call_parsers:
      - "{{plugin_dir}}/tool_call_parsers"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级函数 ``parse_tool_calls(content) -> list[dict]``：解析函数，返回
  ``[{"name": <工具名>, "arguments": <dict>}, ...]``，未命中返回空列表。
- 模块级 ``TOOL_CALL_PARSER_NAME``：解析器名（缺省用文件名）。
- 模块级 ``TOOL_CALL_PARSER_PRIORITY``：优先级，整数，缺省 0，越大越先执行。
- 可选 ``register_tool_call_parsers()`` 工厂：返回
  ``(name, function[, priority])`` 或 ``(name, function[, priority, description])``
  元组列表，用于单文件注册多个解析器。

执行语义（由 ``ToolRegistry._extract_tool_calls`` 消费）：

1. 插件解析器按 ``priority`` 降序**先于**内置解析器执行；
2. 单个解析器抛异常被隔离（记录后跳过），不影响其他解析器与主流程；
3. 无插件声明时行为与引入本扩展点前完全一致（内置解析器 + fuzzy 兜底不变）。

与 timer_actions 扩展点一样遵循可逆效应：加载时登记到 PluginRegistry，
卸载时精确撤销。
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional


@dataclass
class ToolCallParser:
    """插件注册的工具调用解析器定义。"""

    name: str
    function: Callable[[str], List[Dict[str, Any]]]
    priority: int = 0
    description: str = ""
    plugin: Optional[str] = None


class ToolCallParserRegistry:
    """插件工具调用解析器注册表（进程内全局单例）。

    维护「解析器名 -> ToolCallParser」映射，提供注册、查询、撤销与目录加载
    接口。解析器在 agent 进程内由 ``ToolRegistry._extract_tool_calls`` 调用。
    """

    _instance: Optional["ToolCallParserRegistry"] = None

    def __init__(self) -> None:
        self._parsers: Dict[str, ToolCallParser] = {}
        # 插件来源追踪：解析器名 -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_parser_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "ToolCallParserRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = ToolCallParserRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        name: str,
        function: Callable[[str], List[Dict[str, Any]]],
        priority: int = 0,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个工具调用解析器。

        参数:
            name: 解析器名（需全局唯一，重名后者覆盖前者）
            function: 解析函数，签名 ``parse_tool_calls(content) -> list[dict]``
            priority: 优先级，越大越先执行
            description: 解析器描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 0
        self._parsers[name] = ToolCallParser(
            name=name,
            function=function,
            priority=priority_int,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_parser_sources[name] = plugin

    def unregister(self, name: str) -> bool:
        """撤销单个解析器。"""
        if name not in self._parsers:
            return False
        del self._parsers[name]
        self._plugin_parser_sources.pop(name, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, name: str) -> Optional[ToolCallParser]:
        """按解析器名查询。"""
        return self._parsers.get(name)

    def list_parsers(self) -> List[Dict[str, Any]]:
        """列出全部已注册解析器的可序列化信息（按优先级降序）。"""
        return [
            {
                "name": parser.name,
                "priority": parser.priority,
                "description": parser.description,
                "plugin": parser.plugin,
            }
            for parser in self._sorted_parsers()
        ]

    def get_plugin_parsers(self, plugin: str) -> List[str]:
        """返回指定插件注册的解析器名列表。"""
        return sorted(
            name for name, src in self._plugin_parser_sources.items() if src == plugin
        )

    def _sorted_parsers(self) -> List[ToolCallParser]:
        """按优先级降序排列解析器；同优先级按名字升序保证确定性。"""
        return sorted(
            self._parsers.values(), key=lambda p: (-p.priority, p.name)
        )

    def parse(self, content: str) -> List[Dict[str, Any]]:
        """按优先级依次调用插件解析器，返回合并后的工具调用列表。

        单个解析器抛异常被隔离（记录后跳过），不影响其他解析器；返回值统一
        过滤为形如 ``{"name": str, "arguments": dict}`` 的字典项。

        参数:
            content: 模型原始响应文本

        返回:
            List[Dict[str, Any]]: 插件解析器命中的工具调用列表（可能为空）
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        results: List[Dict[str, Any]] = []
        for parser in self._sorted_parsers():
            try:
                parsed = parser.function(content)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠️ 插件工具调用解析器 '{parser.name}' 执行失败，已跳过: {e}"
                )
                continue
            if not parsed:
                continue
            if not isinstance(parsed, (list, tuple)):
                PrettyOutput.auto_print(
                    f"⚠️ 插件工具调用解析器 '{parser.name}' 返回值应为列表，"
                    f"实际 {type(parsed).__name__}，已跳过"
                )
                continue
            for item in parsed:
                if (
                    isinstance(item, dict)
                    and "name" in item
                    and "arguments" in item
                ):
                    results.append(item)
        return results

    # ------------------------------------------------------------------
    # 目录加载（tool_call_parsers 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从解析器目录路径反推来源插件名（可逆效应来源追踪）。

        当目录路径形如 <...>/plugins/<plugin_name>/tool_call_parsers 时返回
        插件名，否则返回 None（表示非插件来源的解析器目录）。
        """
        try:
            normalized = directory.replace("\\", "/")
            marker = "/plugins/"
            if marker in normalized:
                return normalized.split(marker, 1)[1].split("/", 1)[0]
        except Exception:
            pass
        return None

    def load_plugin_parsers(self) -> None:
        """从插件声明的解析器目录加载工具调用解析器（tool_call_parsers 扩展点）。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_utils.config import get_plugin_tool_call_parser_dirs
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_tool_call_parser_dirs():
            if (
                not directory
                or not os.path.exists(directory)
                or not os.path.isdir(directory)
            ):
                continue
            source_plugin = self._infer_source_plugin(directory)
            if directory not in sys.path:
                sys.path.insert(0, directory)
            for filename in sorted(os.listdir(directory)):
                if not filename.endswith(".py") or filename.startswith("__"):
                    continue
                module_name = filename[:-3]
                try:
                    module = importlib.import_module(module_name)
                    registered = self._register_from_module(
                        module, module_name, source_plugin
                    )
                    if source_plugin and registered:
                        registry.register_tool_call_parsers(
                            source_plugin, registered
                        )
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠️ 加载工具调用解析器 {module_name} 失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册解析器，返回注册的解析器名列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []
        # 工厂方法：register_tool_call_parsers() 返回
        # (name, function[, priority[, description]]) 列表
        factory = getattr(module, "register_tool_call_parsers", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    name, function, priority, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if name and callable(function):
                        self.register(
                            name,
                            function,
                            priority=priority,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠️ 解析器工厂 {module_name}.register_tool_call_parsers 失败: {e}"
                )
            return registered

        # 单解析器：parse_tool_calls(content) 函数 + 模块级常量
        function = getattr(module, "parse_tool_calls", None)
        if not callable(function):
            PrettyOutput.auto_print(
                f"⚠️ 解析器模块 {module_name} 缺少 parse_tool_calls 函数或 "
                f"register_tool_call_parsers 工厂，已跳过"
            )
            return registered
        name = getattr(module, "TOOL_CALL_PARSER_NAME", None) or module_name
        priority = getattr(module, "TOOL_CALL_PARSER_PRIORITY", 0) or 0
        description = getattr(module, "TOOL_CALL_PARSER_DESCRIPTION", "") or ""
        self.register(
            name,
            function,
            priority=priority,
            description=description,
            plugin=source_plugin,
        )
        registered.append(name)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目 (name, function[, priority[, description]])。"""
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 0, ""
        name = entry[0]
        function = entry[1]
        priority = entry[2] if len(entry) > 2 else 0
        description = entry[3] if len(entry) > 3 else ""
        return name, function, priority, description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_parsers_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部解析器（可逆效应）。

        返回被撤销的解析器数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        names = self.get_plugin_parsers(plugin)
        count = 0
        for name in names:
            if self.unregister(name):
                count += 1
        registry.clear_tool_call_parsers(plugin)
        return count

    def reload_plugin_parsers(self) -> None:
        """插件变更后免重启重载插件解析器（tool_call_parsers 扩展点）。

        先撤销当前已注册的全部插件解析器，再按最新配置重新加载，使插件安装/
        卸载/升级后的解析器声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for plugin_name in list(registry.registered_plugins()):
            if registry.get_plugin_tool_call_parsers(plugin_name):
                try:
                    self.unregister_parsers_by_plugin(plugin_name)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠️ 撤销插件 '{plugin_name}' 工具调用解析器失败: {e}"
                    )
        try:
            self.load_plugin_parsers()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 重载插件工具调用解析器失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._parsers.clear()
        self._plugin_parser_sources.clear()


__all__ = ["ToolCallParserRegistry", "ToolCallParser"]
