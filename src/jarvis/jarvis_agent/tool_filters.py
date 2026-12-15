# -*- coding: utf-8 -*-
"""插件工具过滤器注册表（tool_filters 扩展点，接口版本 1.9）。

背景：
    工具注册后，Agent 会把全部工具暴露给模型。插件无法按策略过滤工具
    （如按场景隐藏危险工具、按角色裁剪工具集、按任务类型屏蔽无关工具）。

本扩展点让插件以**声明式**方式过滤工具：

插件 config.yaml 通过 ``tool_filters`` 字段声明过滤器目录：
    tool_filters:
      - "{{plugin_dir}}/filters"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``FILTER``：字典，声明过滤器元数据
    FILTER = {
        "id": "my_filter",          # 过滤器 ID（缺省用文件名 stem）
        "priority": 100,            # 越小越先执行（缺省 100）
        "description": "按策略过滤工具",
    }
- 模块级函数 ``filter_tools(task, tools, ctx) -> list[str] | None``：
  ``tools`` 为候选工具名列表（已按优先级排序）；返回工具名列表表示
  **过滤后允许的工具名**（替换当前列表，供下一个过滤器继续处理）；
  返回 ``None`` 表示不修改。返回空列表表示过滤掉全部工具（必选工具
  ``execute_script`` 仍会由调用方保留）。
- 可选 ``register_tool_filters()`` 工厂：返回
  ``(id, filter_fn[, priority[, description]]])`` 列表，单文件注册多个过滤器。

执行语义：
1. 过滤器按 ``priority`` 升序（同优先级按 ID 升序）依次执行；
2. 每个过滤器返回 list 则作为新的工具名列表传给下一个过滤器；返回
   ``None`` 则不改动；
3. 过滤器抛异常、返回非法类型时被隔离（记录后跳过），不影响后续过滤器
   与主流程；
4. **未声明任何插件过滤器时，行为与引入本扩展点前完全一致**。

与 ``approval_policies`` / ``session_stores`` 等扩展点一样遵循可逆效应：
加载时登记到 PluginRegistry，卸载时精确撤销。
"""

from __future__ import annotations

import os
import re
import sys
import types
from dataclasses import dataclass
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional


@dataclass
class ToolFilter:
    """插件注册的工具过滤器定义。"""

    id: str
    filter_tools: Callable[[str, List[str], Dict[str, Any]], Optional[List[str]]]
    priority: int = 100
    description: str = ""
    plugin: Optional[str] = None


class ToolFilterRegistry:
    """插件工具过滤器注册表（进程内全局单例）。"""

    _instance: Optional["ToolFilterRegistry"] = None

    def __init__(self) -> None:
        self._filters: Dict[str, ToolFilter] = {}
        # 过滤器 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_filter_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "ToolFilterRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = ToolFilterRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        filter_id: str,
        filter_tools: Callable[[str, List[str], Dict[str, Any]], Optional[List[str]]],
        priority: int = 100,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个工具过滤器。

        参数:
            filter_id: 过滤器 ID（需全局唯一，重名后者覆盖前者）
            filter_tools: 过滤函数
                ``filter_tools(task, tools, ctx) -> list[str] | None``
            priority: 执行顺序，小的先试
            description: 过滤器描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        self._filters[filter_id] = ToolFilter(
            id=filter_id,
            filter_tools=filter_tools,
            priority=priority_int,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_filter_sources[filter_id] = plugin

    def unregister(self, filter_id: str) -> bool:
        """撤销单个过滤器。"""
        if filter_id not in self._filters:
            return False
        del self._filters[filter_id]
        self._plugin_filter_sources.pop(filter_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, filter_id: str) -> Optional[ToolFilter]:
        """按过滤器 ID 查询。"""
        return self._filters.get(filter_id)

    def has_filters(self) -> bool:
        """是否存在任何已注册过滤器。"""
        return bool(self._filters)

    def list_filters(self) -> List[Dict[str, Any]]:
        """列出全部已注册过滤器的可序列化信息（按优先级排序）。"""
        return [
            {
                "id": f.id,
                "priority": f.priority,
                "description": f.description,
                "plugin": f.plugin,
            }
            for f in self._sorted_filters()
        ]

    def get_plugin_filters(self, plugin: str) -> List[str]:
        """返回指定插件注册的过滤器 ID 列表。"""
        return sorted(
            fid for fid, src in self._plugin_filter_sources.items() if src == plugin
        )

    def _sorted_filters(self) -> List[ToolFilter]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._filters.values(), key=lambda f: (f.priority, f.id))

    # ------------------------------------------------------------------
    # 过滤求值
    # ------------------------------------------------------------------
    def apply(
        self,
        task: str,
        tool_names: List[str],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """按优先级依次执行过滤器链，返回过滤后的工具名列表。

        每个过滤器返回 list 则作为新的工具名列表传给下一个过滤器；返回
        None 则不修改。全部返回 None 或抛异常时原样返回 ``tool_names``。
        """
        if not self._filters:
            return list(tool_names)
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        context.setdefault("task", task)
        current: List[str] = list(tool_names)
        for tool_filter in self._sorted_filters():
            try:
                raw = tool_filter.filter_tools(task, list(current), context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 工具过滤器 {tool_filter.id} 执行失败，已跳过: {e}"
                )
                continue
            if raw is None:
                continue
            normalized = self._normalize_tool_names(raw)
            if normalized is None:
                PrettyOutput.auto_print(
                    f"⚠ 工具过滤器 {tool_filter.id} 返回值非法"
                    f"（期望工具名列表或 None，实际 {type(raw).__name__}），已跳过"
                )
                continue
            current = normalized
        return current

    @staticmethod
    def _normalize_tool_names(raw: Any) -> Optional[List[str]]:
        """规范化工具名列表；非法时返回 None。"""
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, (list, tuple)):
            return None
        result: List[str] = []
        for item in raw:
            if not isinstance(item, str):
                return None
            name = item.strip()
            if name:
                result.append(name)
        return result

    # ------------------------------------------------------------------
    # 目录加载（tool_filters 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从过滤器目录路径反推来源插件名（可逆效应来源追踪）。"""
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
        """为过滤器源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "filter",
        )
        return f"jarvis_tool_filter_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（直接编译执行源码，不读写 pycache）。"""
        with open(file_path, "r", encoding="utf-8") as f:
            source = f.read()
        module = types.ModuleType(module_name)
        module.__file__ = file_path
        sys.modules[module_name] = module
        try:
            code = compile(source, file_path, "exec")
            # 加载插件/用户提供的 Python 模块（功能本身即执行源码），非不可信输入
            exec(code, module.__dict__)  # nosec B102
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        return module

    def load_plugin_filters(self) -> None:
        """从插件声明的过滤器目录加载工具过滤器。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_tool_filter_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_tool_filter_dirs():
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
                        registry.register_tool_filters(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(f"⚠ 从 {file_path} 加载工具过滤器失败: {e}")

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册过滤器，返回注册的过滤器 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_tool_filters() 返回
        # (id, filter_fn[, priority[, description]]]) 列表
        factory = getattr(module, "register_tool_filters", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    filter_id, filter_fn, priority, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if filter_id and callable(filter_fn):
                        self.register(
                            filter_id,
                            filter_fn,
                            priority=priority,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(filter_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 工具过滤器模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单过滤器：FILTER 字典 + filter_tools 函数
        filter_fn = getattr(module, "filter_tools", None)
        filter_meta = getattr(module, "FILTER", None)
        if not callable(filter_fn):
            PrettyOutput.auto_print(
                f"⚠ 工具过滤器模块 {module_name} 未定义 filter_tools 函数"
                f"（或 register_tool_filters 工厂），已跳过"
            )
            return registered

        filter_id = str(
            (filter_meta or {}).get("id") if isinstance(filter_meta, dict) else None
            or module_name
        )
        priority = (
            filter_meta.get("priority", 100) if isinstance(filter_meta, dict) else 100
        )
        description = (
            str(filter_meta.get("description") or "")
            if isinstance(filter_meta, dict)
            else ""
        )
        self.register(
            filter_id,
            filter_fn,
            priority=priority,
            description=description,
            plugin=source_plugin,
        )
        registered.append(filter_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, filter_fn[, priority[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, ""
        filter_id = entry[0]
        filter_fn = entry[1]
        priority = entry[2] if len(entry) > 2 else 100
        description = entry[3] if len(entry) > 3 else ""
        return filter_id, filter_fn, priority, description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_filters_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部过滤器（可逆效应）。"""
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for filter_id in self.get_plugin_filters(plugin):
            if self.unregister(filter_id):
                count += 1
        registry.clear_tool_filters(plugin)
        return count

    def reload_plugin_filters(self) -> None:
        """插件变更后免重启重载插件工具过滤器（tool_filters 扩展点）。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        plugins = set(self._plugin_filter_sources.values())
        for plugin_name in sorted(plugins):
            try:
                self.unregister_filters_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的工具过滤器失败: {e}"
                )
        try:
            self.load_plugin_filters()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载工具过滤器失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._filters.clear()
        self._plugin_filter_sources.clear()


__all__ = [
    "ToolFilter",
    "ToolFilterRegistry",
]
