# -*- coding: utf-8 -*-
"""插件工具结果渲染器注册表（tool_result_renderers 扩展点，Issue #378）。

背景：工具统一返回 ``{success, stdout, stderr}``，呈现给模型的文本由
``ToolRegistry._format_tool_output`` 硬编码生成（``<stdout>`` / ``<stderr>``
包裹）。``tool_output_sanitizer`` 只能对最终字符串做正则清洗，无法改变结构。
本扩展点让插件以声明方式接管工具结果的呈现方式，无需改内核。

插件 config.yaml 通过 ``tool_result_renderers`` 字段声明渲染器实现目录：

    tool_result_renderers:
      - "{{plugin_dir}}/tool_result_renderers"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``TOOL_NAMES``：列表，声明本渲染器负责的工具名；空列表或未声明
  表示匹配所有工具；支持 ``"*"`` 通配。
- 模块级函数 ``render(tool_name, result, context) -> str | None``：
  返回渲染后的文本；返回 ``None`` 表示不处理，链式降级到下一个渲染器/内置默认。
- 模块级 ``TOOL_RESULT_RENDERER_NAME``：渲染器名（缺省用文件名）。
- 模块级 ``TOOL_RESULT_RENDERER_PRIORITY``：优先级，整数，缺省 0，越大越先执行。

执行语义（由 ``ToolRegistry`` 的两条结果呈现链路消费）：

1. 匹配顺序：``TOOL_NAMES`` 精确匹配 → 通配（``*`` 或空列表）→ 内置默认；
2. 同一档内按 ``priority`` 降序执行，返回首个非 ``None`` 的渲染结果；
3. 渲染器抛异常或返回非字符串时被隔离（记录后降级），不影响工具调用本身；
4. 渲染只替换 ``_format_tool_output`` 的输出，其后仍走 ``_compress_output``、
   ``<execution_time>`` 追加与超长输出落盘逻辑；
5. ``tool_output_sanitizer`` 在渲染**之后**执行（清洗最终文本）。

与 ``tool_call_parsers`` 扩展点一样遵循可逆效应：加载时登记到 PluginRegistry，
卸载时精确撤销。
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class ToolResultRenderer:
    """插件注册的工具结果渲染器定义。"""

    name: str
    function: Callable[[str, Dict[str, Any], Dict[str, Any]], Optional[str]]
    tool_names: List[str] = field(default_factory=list)
    priority: int = 0
    description: str = ""
    plugin: Optional[str] = None

    def matches(self, tool_name: str) -> bool:
        """判断本渲染器是否负责指定工具（精确匹配或通配）。"""
        if not self.tool_names:
            return True
        if "*" in self.tool_names:
            return True
        return tool_name in self.tool_names

    @property
    def is_wildcard(self) -> bool:
        """是否为通配渲染器（匹配所有工具）。"""
        return not self.tool_names or "*" in self.tool_names


class ToolResultRendererRegistry:
    """插件工具结果渲染器注册表（进程内全局单例）。

    维护「渲染器名 -> ToolResultRenderer」映射，提供注册、查询、撤销、目录
    加载与链式渲染接口。渲染器在 agent 进程内由 ``ToolRegistry`` 调用。
    """

    _instance: Optional["ToolResultRendererRegistry"] = None

    def __init__(self) -> None:
        self._renderers: Dict[str, ToolResultRenderer] = {}
        # 插件来源追踪：渲染器名 -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_renderer_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "ToolResultRendererRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = ToolResultRendererRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        name: str,
        function: Callable[[str, Dict[str, Any], Dict[str, Any]], Optional[str]],
        tool_names: Optional[List[str]] = None,
        priority: int = 0,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个工具结果渲染器。

        参数:
            name: 渲染器名（需全局唯一，重名后者覆盖前者）
            function: 渲染函数，签名 ``render(tool_name, result, context) -> str | None``
            tool_names: 负责的工具名列表（空/``*`` 表示匹配所有工具）
            priority: 优先级，越大越先执行
            description: 渲染器描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 0
        normalized_names: List[str] = []
        if isinstance(tool_names, str):
            normalized_names = [tool_names]
        elif isinstance(tool_names, (list, tuple, set)):
            normalized_names = [str(n) for n in tool_names if n]
        self._renderers[name] = ToolResultRenderer(
            name=name,
            function=function,
            tool_names=normalized_names,
            priority=priority_int,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_renderer_sources[name] = plugin

    def unregister(self, name: str) -> bool:
        """撤销单个渲染器。"""
        if name not in self._renderers:
            return False
        del self._renderers[name]
        self._plugin_renderer_sources.pop(name, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, name: str) -> Optional[ToolResultRenderer]:
        """按渲染器名查询。"""
        return self._renderers.get(name)

    def list_renderers(self) -> List[Dict[str, Any]]:
        """列出全部已注册渲染器的可序列化信息（按优先级降序）。"""
        return [
            {
                "name": renderer.name,
                "tool_names": list(renderer.tool_names),
                "priority": renderer.priority,
                "description": renderer.description,
                "plugin": renderer.plugin,
            }
            for renderer in self._sorted_renderers()
        ]

    def get_plugin_renderers(self, plugin: str) -> List[str]:
        """返回指定插件注册的渲染器名列表。"""
        return sorted(
            name for name, src in self._plugin_renderer_sources.items() if src == plugin
        )

    def _sorted_renderers(self) -> List[ToolResultRenderer]:
        """按优先级降序排列渲染器；同优先级按名字升序保证确定性。"""
        return sorted(self._renderers.values(), key=lambda r: (-r.priority, r.name))

    def _candidates(self, tool_name: str) -> List[ToolResultRenderer]:
        """按匹配顺序返回候选渲染器：先精确匹配，再通配。"""
        exact: List[ToolResultRenderer] = []
        wildcard: List[ToolResultRenderer] = []
        for renderer in self._sorted_renderers():
            if not renderer.matches(tool_name):
                continue
            if renderer.is_wildcard:
                wildcard.append(renderer)
            else:
                exact.append(renderer)
        return exact + wildcard

    def has_renderer_for(self, tool_name: str) -> bool:
        """判断是否存在负责指定工具的渲染器。"""
        return any(r.matches(tool_name) for r in self._renderers.values())

    # ------------------------------------------------------------------
    # 链式渲染
    # ------------------------------------------------------------------
    def render(
        self,
        tool_name: str,
        result: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """按匹配顺序链式调用插件渲染器。

        单个渲染器抛异常或返回非字符串时被隔离（记录后降级），不影响其他
        渲染器与主流程。

        参数:
            tool_name: 工具名
            result: 工具返回结果 ``{success, stdout, stderr}``
            context: 渲染上下文，建议包含 ``agent`` / ``arguments`` /
                ``elapsed_time`` 等键

        返回:
            Optional[str]: 首个非空渲染结果；无渲染器命中时返回 ``None``，
            由调用方降级到内置默认呈现。
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        ctx: Dict[str, Any] = context or {}
        for renderer in self._candidates(tool_name):
            try:
                rendered = renderer.function(tool_name, result, ctx)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 工具结果渲染器 {renderer.name} 执行失败，已降级: {e}"
                )
                continue
            if rendered is None:
                continue
            if not isinstance(rendered, str):
                PrettyOutput.auto_print(
                    f"⚠ 工具结果渲染器 {renderer.name} 返回值类型非法"
                    f"（期望 str 或 None，实际 {type(rendered).__name__}），已跳过"
                )
                continue
            return rendered
        return None

    # ------------------------------------------------------------------
    # 目录加载（tool_result_renderers 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从渲染器目录路径反推来源插件名（可逆效应来源追踪）。

        当目录路径形如 ``<...>/plugins/<plugin_name>/tool_result_renderers`` 时
        返回插件名，否则返回 ``None``（表示非插件来源的渲染器目录）。
        """
        try:
            normalized = directory.replace("\\", "/")
            marker = "/plugins/"
            if marker in normalized:
                return normalized.split(marker, 1)[1].split("/", 1)[0]
        except Exception:
            pass
        return None

    @staticmethod
    def _unique_module_name(plugin_name: Optional[str], file_path: str) -> str:
        """为渲染器源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+", "_", os.path.splitext(os.path.basename(file_path))[0] or "renderer"
        )
        return f"jarvis_tool_result_renderer_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（不依赖 sys.path / 顶层模块名）。"""
        spec = importlib.util.spec_from_file_location(module_name, file_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法为 {file_path} 创建模块 spec")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        return module

    def load_plugin_renderers(self) -> None:
        """从插件声明的渲染器目录加载工具结果渲染器。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_tool_result_renderer_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_tool_result_renderer_dirs():
            if (
                not directory
                or not os.path.exists(directory)
                or not os.path.isdir(directory)
            ):
                continue
            source_plugin = self._infer_source_plugin(directory)
            for filename in sorted(os.listdir(directory)):
                if not filename.endswith(".py") or filename.startswith("__"):
                    continue
                file_path = os.path.join(directory, filename)
                module_name = self._unique_module_name(source_plugin, file_path)
                try:
                    module = self._load_module_from_file(file_path, module_name)
                    registered = self._register_from_module(
                        module, filename[:-3], source_plugin
                    )
                    if source_plugin and registered:
                        registry.register_tool_result_renderers(
                            source_plugin, registered
                        )
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载工具结果渲染器失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册渲染器，返回注册的渲染器名列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_tool_result_renderers() 返回
        # (name, function[, tool_names[, priority[, description]]]) 列表
        factory = getattr(module, "register_tool_result_renderers", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    name, function, tool_names, priority, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if name and callable(function):
                        self.register(
                            name,
                            function,
                            tool_names=tool_names,
                            priority=priority,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 工具结果渲染器模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单渲染器：render(tool_name, result, context) 函数 + 模块级常量
        function = getattr(module, "render", None)
        if not callable(function):
            PrettyOutput.auto_print(
                f"⚠ 工具结果渲染器模块 {module_name} 未定义 render 函数或"
                f" register_tool_result_renderers 工厂，已跳过"
            )
            return registered

        name = getattr(module, "TOOL_RESULT_RENDERER_NAME", None) or module_name
        tool_names = getattr(module, "TOOL_NAMES", None) or []
        priority = getattr(module, "TOOL_RESULT_RENDERER_PRIORITY", 0) or 0
        description = getattr(module, "TOOL_RESULT_RENDERER_DESCRIPTION", "") or ""
        self.register(
            name,
            function,
            tool_names=tool_names,
            priority=priority,
            description=description,
            plugin=source_plugin,
        )
        registered.append(name)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(name, function[, tool_names[, priority[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, [], 0, ""
        name = entry[0]
        function = entry[1]
        tool_names = entry[2] if len(entry) > 2 else []
        priority = entry[3] if len(entry) > 3 else 0
        description = entry[4] if len(entry) > 4 else ""
        if isinstance(tool_names, str):
            tool_names = [tool_names]
        if not isinstance(tool_names, (list, tuple)):
            tool_names = []
        return name, function, list(tool_names), priority, description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_renderers_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部渲染器（可逆效应）。

        返回被撤销的渲染器数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        names = self.get_plugin_renderers(plugin)
        count = 0
        for name in names:
            if self.unregister(name):
                count += 1
        registry.clear_tool_result_renderers(plugin)
        return count

    def reload_plugin_renderers(self) -> None:
        """插件变更后免重启重载插件渲染器（tool_result_renderers 扩展点）。

        先撤销当前已注册的全部插件渲染器，再按最新配置重新加载，使插件安装/
        卸载/升级后的渲染器声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for plugin_name in list(registry.registered_plugins()):
            if registry.get_plugin_tool_result_renderers(plugin_name):
                try:
                    self.unregister_renderers_by_plugin(plugin_name)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 撤销插件 {plugin_name} 的工具结果渲染器失败: {e}"
                    )
        try:
            self.load_plugin_renderers()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载工具结果渲染器失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._renderers.clear()
        self._plugin_renderer_sources.clear()


__all__ = ["ToolResultRendererRegistry", "ToolResultRenderer"]
