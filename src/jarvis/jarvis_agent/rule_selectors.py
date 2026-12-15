# -*- coding: utf-8 -*-
"""插件规则选择器注册表（rule_selectors 扩展点，接口版本 1.9）。

背景：
    规则自动选择此前完全由内置逻辑（``RulesManager.select_rule_by_task`` /
    ``match_task_cheap``）决定，插件无法干预：不能屏蔽某些规则、不能改写
    选择结果、也不能用自定义策略替换整个选择方法。

本扩展点让插件以**声明式**方式接入规则选择链路：

插件 config.yaml 通过 ``rule_selectors`` 字段声明选择器目录：
    rule_selectors:
      - "{{plugin_dir}}/selectors"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``SELECTOR``：字典，声明选择器元数据
    SELECTOR = {
        "id": "my_selector",        # 选择器 ID（缺省用文件名 stem）
        "priority": 100,            # 越小越先执行（缺省 100）
        "description": "自定义规则选择",
    }
- 模块级函数 ``select(task_description, ctx) -> list[str] | None``：
  返回规则名列表表示**替换**内置选择结果（返回 ``["__NO_RULES_NEEDED__"]``
  表示任务无需规则）；返回 ``None`` 表示不处理，交给下一个选择器/内置逻辑。
- 模块级函数 ``filter_rules(task_description, rule_names, ctx) -> list[str] | None``：
  对已选出的规则列表做**过滤/修改**；返回列表为过滤后的结果，返回 ``None``
  表示不修改。
- 可选 ``register_rule_selectors()`` 工厂：返回
  ``(id, handlers[, priority[, description]]])`` 列表，其中 ``handlers`` 为
  含 ``select`` / ``filter_rules`` 键的字典，单文件注册多个选择器。

执行语义：
1. 选择器按 ``priority`` 升序（同优先级按 ID 升序）依次执行；
2. ``select`` 链：第一个返回非 ``None`` 列表的选择器**替换**内置选择结果，
   后续选择器与内置 LLM 选择不再执行；全部返回 ``None`` 时走内置逻辑；
3. ``filter_rules`` 链：内置逻辑选出规则后，按顺序对规则列表做过滤，
   每个返回 ``None`` 的选择器不修改列表；
4. 选择器抛异常、返回非法类型时被隔离（记录后跳过），不影响后续选择器
   与主流程；
5. **未声明任何插件选择器时，行为与引入本扩展点前完全一致**。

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

# 「任务不需要规则」标记（与 RulesManager 内置约定一致）
NO_RULES_NEEDED = "__NO_RULES_NEEDED__"


@dataclass
class RuleSelector:
    """插件注册的规则选择器定义。"""

    id: str
    select: Optional[Callable[[str, Dict[str, Any]], Optional[List[str]]]] = None
    filter_rules: Optional[
        Callable[[str, List[str], Dict[str, Any]], Optional[List[str]]]
    ] = None
    priority: int = 100
    description: str = ""
    plugin: Optional[str] = None


class RuleSelectorRegistry:
    """插件规则选择器注册表（进程内全局单例）。"""

    _instance: Optional["RuleSelectorRegistry"] = None

    def __init__(self) -> None:
        self._selectors: Dict[str, RuleSelector] = {}
        # 选择器 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_selector_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "RuleSelectorRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = RuleSelectorRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        selector_id: str,
        select: Optional[Callable[[str, Dict[str, Any]], Optional[List[str]]]] = None,
        filter_rules: Optional[
            Callable[[str, List[str], Dict[str, Any]], Optional[List[str]]]
        ] = None,
        priority: int = 100,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个规则选择器。

        参数:
            selector_id: 选择器 ID（需全局唯一，重名后者覆盖前者）
            select: 选择函数 ``select(task_description, ctx) -> list[str] | None``
            filter_rules: 过滤函数
                ``filter_rules(task_description, rule_names, ctx) -> list[str] | None``
            priority: 执行顺序，小的先试
            description: 选择器描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        self._selectors[selector_id] = RuleSelector(
            id=selector_id,
            select=select if callable(select) else None,
            filter_rules=filter_rules if callable(filter_rules) else None,
            priority=priority_int,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_selector_sources[selector_id] = plugin

    def unregister(self, selector_id: str) -> bool:
        """撤销单个选择器。"""
        if selector_id not in self._selectors:
            return False
        del self._selectors[selector_id]
        self._plugin_selector_sources.pop(selector_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, selector_id: str) -> Optional[RuleSelector]:
        """按选择器 ID 查询。"""
        return self._selectors.get(selector_id)

    def has_selectors(self) -> bool:
        """是否存在任何已注册选择器。"""
        return bool(self._selectors)

    def list_selectors(self) -> List[Dict[str, Any]]:
        """列出全部已注册选择器的可序列化信息（按优先级排序）。"""
        return [
            {
                "id": selector.id,
                "priority": selector.priority,
                "has_select": selector.select is not None,
                "has_filter": selector.filter_rules is not None,
                "description": selector.description,
                "plugin": selector.plugin,
            }
            for selector in self._sorted_selectors()
        ]

    def get_plugin_selectors(self, plugin: str) -> List[str]:
        """返回指定插件注册的选择器 ID 列表。"""
        return sorted(
            sid
            for sid, src in self._plugin_selector_sources.items()
            if src == plugin
        )

    def _sorted_selectors(self) -> List[RuleSelector]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._selectors.values(), key=lambda s: (s.priority, s.id))

    # ------------------------------------------------------------------
    # 选择 / 过滤求值
    # ------------------------------------------------------------------
    def select(
        self,
        task_description: str,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Optional[List[str]]:
        """按优先级依次执行选择器 ``select`` 链。

        第一个返回 list 的选择器决定结果（替换内置选择）；全部返回 None
        或抛异常时返回 None（交给内置逻辑）。
        """
        if not self._selectors:
            return None
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        context.setdefault("task_description", task_description)
        for selector in self._sorted_selectors():
            if selector.select is None:
                continue
            try:
                raw = selector.select(task_description, context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 规则选择器 {selector.id} 执行失败，已跳过: {e}"
                )
                continue
            if raw is None:
                continue
            normalized = self._normalize_rule_names(raw)
            if normalized is None:
                PrettyOutput.auto_print(
                    f"⚠ 规则选择器 {selector.id} 返回值非法"
                    f"（期望规则名列表或 None，实际 {type(raw).__name__}），已跳过"
                )
                continue
            return normalized
        return None

    def filter_rules(
        self,
        task_description: str,
        rule_names: List[str],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """按优先级依次执行选择器 ``filter_rules`` 链，返回过滤后的规则列表。

        每个选择器返回 None 表示不修改；返回 list 则作为新的规则列表传给
        下一个选择器。全部返回 None 时原样返回 ``rule_names``。
        """
        if not self._selectors:
            return list(rule_names)
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        context.setdefault("task_description", task_description)
        current: List[str] = list(rule_names)
        for selector in self._sorted_selectors():
            if selector.filter_rules is None:
                continue
            try:
                raw = selector.filter_rules(task_description, list(current), context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 规则选择器 {selector.id} 过滤失败，已跳过: {e}"
                )
                continue
            if raw is None:
                continue
            normalized = self._normalize_rule_names(raw)
            if normalized is None:
                PrettyOutput.auto_print(
                    f"⚠ 规则选择器 {selector.id} 返回值非法"
                    f"（期望规则名列表或 None，实际 {type(raw).__name__}），已跳过"
                )
                continue
            current = normalized
        return current

    @staticmethod
    def _normalize_rule_names(raw: Any) -> Optional[List[str]]:
        """规范化规则名列表；非法时返回 None。"""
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
    # 目录加载（rule_selectors 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从选择器目录路径反推来源插件名（可逆效应来源追踪）。"""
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
        """为选择器源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "selector",
        )
        return f"jarvis_rule_selector_{safe_plugin}_{safe_stem}"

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

    def load_plugin_selectors(self) -> None:
        """从插件声明的选择器目录加载规则选择器。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_rule_selector_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_rule_selector_dirs():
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
                        registry.register_rule_selectors(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(f"⚠ 从 {file_path} 加载规则选择器失败: {e}")

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册选择器，返回注册的选择器 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_rule_selectors() 返回
        # (id, handlers[, priority[, description]]]) 列表
        factory = getattr(module, "register_rule_selectors", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    selector_id, handlers, priority, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if selector_id and handlers:
                        self.register(
                            selector_id,
                            select=handlers.get("select"),
                            filter_rules=handlers.get("filter_rules"),
                            priority=priority,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(selector_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 规则选择器模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单选择器：SELECTOR 字典 + select / filter_rules 函数
        select_fn = getattr(module, "select", None)
        filter_fn = getattr(module, "filter_rules", None)
        selector_meta = getattr(module, "SELECTOR", None)
        if not callable(select_fn) and not callable(filter_fn):
            PrettyOutput.auto_print(
                f"⚠ 规则选择器模块 {module_name} 未定义 select / filter_rules 函数"
                f"（或 register_rule_selectors 工厂），已跳过"
            )
            return registered

        selector_id = str(
            (selector_meta or {}).get("id") if isinstance(selector_meta, dict) else None
            or module_name
        )
        priority = (
            selector_meta.get("priority", 100)
            if isinstance(selector_meta, dict)
            else 100
        )
        description = (
            str(selector_meta.get("description") or "")
            if isinstance(selector_meta, dict)
            else ""
        )
        self.register(
            selector_id,
            select=select_fn if callable(select_fn) else None,
            filter_rules=filter_fn if callable(filter_fn) else None,
            priority=priority,
            description=description,
            plugin=source_plugin,
        )
        registered.append(selector_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, handlers[, priority[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, ""
        selector_id = entry[0]
        handlers = entry[1] if isinstance(entry[1], dict) else None
        priority = entry[2] if len(entry) > 2 else 100
        description = entry[3] if len(entry) > 3 else ""
        return selector_id, handlers, priority, description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_selectors_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部选择器（可逆效应）。"""
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for selector_id in self.get_plugin_selectors(plugin):
            if self.unregister(selector_id):
                count += 1
        registry.clear_rule_selectors(plugin)
        return count

    def reload_plugin_selectors(self) -> None:
        """插件变更后免重启重载插件规则选择器（rule_selectors 扩展点）。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        plugins = set(self._plugin_selector_sources.values())
        for plugin_name in sorted(plugins):
            try:
                self.unregister_selectors_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的规则选择器失败: {e}"
                )
        try:
            self.load_plugin_selectors()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载规则选择器失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._selectors.clear()
        self._plugin_selector_sources.clear()


__all__ = [
    "NO_RULES_NEEDED",
    "RuleSelector",
    "RuleSelectorRegistry",
]
