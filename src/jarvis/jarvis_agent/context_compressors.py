# -*- coding: utf-8 -*-
"""插件上下文压缩策略注册表（context_compressors 扩展点，Issue #380）。

背景：
    ``history_compressor.py`` 把上下文压缩策略写死在代码里——触发阈值固定、
    摘要 prompt 固定、「先无模型修剪再摘要」的顺序固定。插件无法替换策略，
    只能整体接管 ``before_model_call``，代价高且容易与内置流程冲突。

本扩展点让插件以**声明式**方式提供压缩策略：

插件 config.yaml 通过 ``context_compressors`` 字段声明策略实现目录：

    context_compressors:
      - "{{plugin_dir}}/compressors"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``STRATEGY``：字典，声明策略元数据

    STRATEGY = {
        "id": "my_plugin_compact",      # 策略 ID（缺省用文件名 stem）
        "priority": 100,                # 越小越先尝试（缺省 100）
        "match": {"model": "gpt-*"},    # 可选：模型名通配（fnmatch），缺省匹配全部
        "trigger_ratio": 0.75,          # 可选：覆盖默认触发阈值（已用比例）
        "description": "自定义压缩策略",
    }

- 模块级函数 ``compress(messages, ctx) -> list | None``：返回压缩后的消息
  列表；返回 ``None`` 表示本策略不处理，交给下一个策略/内置实现。

- 可选 ``register_context_compressors()`` 工厂：返回
  ``(id, compress[, priority[, match[, trigger_ratio[, description]]]])``
  列表，单文件注册多个策略。

执行语义：

1. 策略按 ``priority`` 升序（同优先级按 ID 升序）依次尝试；
2. 仅 ``match.model`` 命中当前模型的策略参与尝试；
3. 首个返回非 ``None`` 的策略生效；全部返回 ``None`` 时走内置压缩；
4. 策略抛异常、返回非法值（非 list / 元素非 dict）时被隔离（记录后跳过），
   不影响后续策略与主流程；
5. **压缩有损，策略必须保证返回的消息列表合法**——工具调用与工具结果必须
   成对出现，不能被打断；
6. ``ctx`` 至少含 ``model`` / ``model_name`` / ``context_window`` /
   ``token_count`` / ``used_ratio`` / ``agent`` / ``messages`` 等键；
7. **未声明任何插件策略时，行为与引入本扩展点前完全一致**。

与 ``prompt_segments`` 等扩展点一样遵循可逆效应：加载时登记到
PluginRegistry，卸载时精确撤销。
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
import types
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

# 内置默认触发阈值（已用 token 占比达到该值即触发压缩），与 run_loop 保持一致
DEFAULT_TRIGGER_RATIO = 0.90


@dataclass
class ContextCompressor:
    """插件注册的上下文压缩策略定义。"""

    id: str
    compress: Callable[[List[Dict[str, Any]], Dict[str, Any]], Optional[list]]
    priority: int = 100
    match: Dict[str, Any] = field(default_factory=dict)
    trigger_ratio: Optional[float] = None
    description: str = ""
    plugin: Optional[str] = None

    def matches_model(self, model_name: str) -> bool:
        """判断本策略是否匹配给定模型名（``match.model`` 支持 fnmatch 通配）。"""
        pattern = str((self.match or {}).get("model") or "").strip()
        if not pattern:
            return True
        if not model_name:
            return False
        return fnmatch.fnmatchcase(model_name, pattern)


class ContextCompressorRegistry:
    """插件上下文压缩策略注册表（进程内全局单例）。

    维护「策略 ID -> ContextCompressor」映射，提供注册、查询、撤销、
    目录加载与压缩执行接口。
    """

    _instance: Optional["ContextCompressorRegistry"] = None

    def __init__(self) -> None:
        self._compressors: Dict[str, ContextCompressor] = {}
        # 策略 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_compressor_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "ContextCompressorRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = ContextCompressorRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        compressor_id: str,
        compress: Callable[[List[Dict[str, Any]], Dict[str, Any]], Optional[list]],
        priority: int = 100,
        match: Optional[Dict[str, Any]] = None,
        trigger_ratio: Optional[float] = None,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个压缩策略。

        参数:
            compressor_id: 策略 ID（需全局唯一，重名后者覆盖前者）
            compress: 压缩函数，签名 ``compress(messages, ctx) -> list | None``
            priority: 尝试顺序，小的先试
            match: 匹配条件字典，支持 ``{"model": "gpt-*"}``
            trigger_ratio: 覆盖默认触发阈值（已用比例，0~1）；``None`` 表示不覆盖
            description: 策略描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        ratio: Optional[float]
        try:
            ratio = None if trigger_ratio is None else float(trigger_ratio)
        except (TypeError, ValueError):
            ratio = None
        self._compressors[compressor_id] = ContextCompressor(
            id=compressor_id,
            compress=compress,
            priority=priority_int,
            match=dict(match or {}),
            trigger_ratio=ratio,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_compressor_sources[compressor_id] = plugin

    def unregister(self, compressor_id: str) -> bool:
        """撤销单个策略。"""
        if compressor_id not in self._compressors:
            return False
        del self._compressors[compressor_id]
        self._plugin_compressor_sources.pop(compressor_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, compressor_id: str) -> Optional[ContextCompressor]:
        """按策略 ID 查询。"""
        return self._compressors.get(compressor_id)

    def has_compressors(self) -> bool:
        """是否存在任何已注册策略。"""
        return bool(self._compressors)

    def list_compressors(self) -> List[Dict[str, Any]]:
        """列出全部已注册策略的可序列化信息（按优先级排序）。"""
        return [
            {
                "id": compressor.id,
                "priority": compressor.priority,
                "match": dict(compressor.match),
                "trigger_ratio": compressor.trigger_ratio,
                "description": compressor.description,
                "plugin": compressor.plugin,
            }
            for compressor in self._sorted_compressors()
        ]

    def get_plugin_compressors(self, plugin: str) -> List[str]:
        """返回指定插件注册的策略 ID 列表。"""
        return sorted(
            cid for cid, src in self._plugin_compressor_sources.items() if src == plugin
        )

    def _sorted_compressors(self) -> List[ContextCompressor]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._compressors.values(), key=lambda c: (c.priority, c.id))

    def _candidates(self, model_name: str) -> List[ContextCompressor]:
        """返回匹配当前模型的策略（已排序）。"""
        return [c for c in self._sorted_compressors() if c.matches_model(model_name)]

    # ------------------------------------------------------------------
    # 触发阈值
    # ------------------------------------------------------------------
    def should_trigger(self, model_name: str, used_ratio: float) -> Optional[float]:
        """返回命中策略声明的触发阈值（供调用方覆盖内置默认阈值）。

        只做「阈值解析」，不判断是否已达阈值——是否触发由调用方用返回的
        阈值与当前已用比例比较决定（避免重复实现判定逻辑）。

        参数:
            model_name: 当前模型名
            used_ratio: 当前已用 token 占比（0~1），仅用于校验入参合法性

        返回:
            Optional[float]: 首个命中策略声明的 ``trigger_ratio``；无策略命中
            或命中策略未声明阈值时返回 ``None``，调用方沿用内置默认阈值。
        """
        try:
            float(used_ratio)
        except (TypeError, ValueError):
            return None
        for compressor in self._candidates(model_name):
            ratio = compressor.trigger_ratio
            if ratio is None:
                continue
            if not 0.0 < ratio <= 1.0:
                continue
            return ratio
        return None

    # ------------------------------------------------------------------
    # 压缩执行
    # ------------------------------------------------------------------
    def compress(
        self,
        messages: List[Dict[str, Any]],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Optional[list]:
        """按优先级依次尝试插件压缩策略。

        参数:
            messages: 当前消息列表
            ctx: 压缩上下文（至少含 ``model_name`` / ``agent`` 等键）

        返回:
            Optional[list]: 首个非 ``None`` 的合法结果；全部不处理时返回 ``None``
        """
        if not self._compressors:
            return None
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        context.setdefault("messages", messages)
        model_name = str(context.get("model_name") or "")
        for compressor in self._candidates(model_name):
            try:
                result = compressor.compress(list(messages), context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 上下文压缩策略 {compressor.id} 执行失败，已跳过: {e}"
                )
                continue
            if result is None:
                continue
            if not isinstance(result, list) or not all(
                isinstance(item, dict) for item in result
            ):
                PrettyOutput.auto_print(
                    f"⚠ 上下文压缩策略 {compressor.id} 返回值非法"
                    f"（期望消息字典列表，实际 {type(result).__name__}），已跳过"
                )
                continue
            if not result:
                PrettyOutput.auto_print(
                    f"⚠ 上下文压缩策略 {compressor.id} 返回空列表，已跳过"
                )
                continue
            return result
        return None

    # ------------------------------------------------------------------
    # 目录加载（context_compressors 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从策略目录路径反推来源插件名（可逆效应来源追踪）。"""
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
        """为策略源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "compressor",
        )
        return f"jarvis_context_compressor_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（不依赖 sys.path / 顶层模块名）。

        直接读取源码编译执行，**不读写 ``__pycache__`` 字节码缓存**：
        插件升级/文件改写后若 mtime+size 恰好未变（或文件系统时间精度不足），
        importlib 会命中旧 ``.pyc``，导致重载仍拿到旧实现。

        参数:
            file_path: 策略源文件路径
            module_name: 注入 ``sys.modules`` 的模块名

        返回:
            Any: 已执行的模块对象
        """
        with open(file_path, "r", encoding="utf-8") as f:
            source = f.read()
        module = types.ModuleType(module_name)
        module.__file__ = file_path
        # 覆盖 sys.modules 中的旧条目，保证模块内自引用拿到新对象
        sys.modules[module_name] = module
        try:
            code = compile(source, file_path, "exec")
            # 加载插件/用户提供的 Python 模块（功能本身即执行源码），非不可信输入
            exec(code, module.__dict__)  # nosec B102
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        return module

    def load_plugin_compressors(self) -> None:
        """从插件声明的策略目录加载上下文压缩策略。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_context_compressor_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_context_compressor_dirs():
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
                        registry.register_context_compressors(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载上下文压缩策略失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册策略，返回注册的策略 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_context_compressors() 返回
        # (id, compress[, priority[, match[, trigger_ratio[, description]]]]) 列表
        factory = getattr(module, "register_context_compressors", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    (
                        compressor_id,
                        compress,
                        priority,
                        match,
                        trigger_ratio,
                        description,
                    ) = self._normalize_factory_entry(entry)
                    if compressor_id and callable(compress):
                        self.register(
                            compressor_id,
                            compress,
                            priority=priority,
                            match=match,
                            trigger_ratio=trigger_ratio,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(compressor_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 上下文压缩策略模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单策略：STRATEGY 字典 + compress(messages, ctx) 函数
        compress = getattr(module, "compress", None)
        strategy_meta = getattr(module, "STRATEGY", None)
        if not callable(compress) or not isinstance(strategy_meta, dict):
            PrettyOutput.auto_print(
                f"⚠ 上下文压缩策略模块 {module_name} 未定义 compress 函数与 STRATEGY 字典"
                f"（或 register_context_compressors 工厂），已跳过"
            )
            return registered

        compressor_id = str(strategy_meta.get("id") or module_name)
        priority = strategy_meta.get("priority", 100)
        match = strategy_meta.get("match")
        trigger_ratio = strategy_meta.get("trigger_ratio")
        description = str(strategy_meta.get("description") or "")
        self.register(
            compressor_id,
            compress,
            priority=priority,
            match=match if isinstance(match, dict) else None,
            trigger_ratio=trigger_ratio,
            description=description,
            plugin=source_plugin,
        )
        registered.append(compressor_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, compress[, priority[, match[, trigger_ratio[, description]]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, None, None, ""
        compressor_id = entry[0]
        compress = entry[1]
        priority = entry[2] if len(entry) > 2 else 100
        match = entry[3] if len(entry) > 3 else None
        trigger_ratio = entry[4] if len(entry) > 4 else None
        description = entry[5] if len(entry) > 5 else ""
        return (
            compressor_id,
            compress,
            priority,
            match if isinstance(match, dict) else None,
            trigger_ratio,
            description,
        )

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_compressors_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部策略（可逆效应）。

        返回被撤销的策略数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for compressor_id in self.get_plugin_compressors(plugin):
            if self.unregister(compressor_id):
                count += 1
        registry.clear_context_compressors(plugin)
        return count

    def reload_plugin_compressors(self) -> None:
        """插件变更后免重启重载插件压缩策略（context_compressors 扩展点）。

        先撤销当前已注册的全部插件策略，再按最新配置重新加载，使插件安装/
        卸载/升级后的策略声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        # 按策略自身的来源插件撤销（而非查 PluginRegistry 登记）：
        # 加载时会先清空并重建登记，若按登记撤销，重载前已存在的策略会漏撤，
        # 导致旧策略（旧代码）残留、新策略被同名覆盖后仍指向旧实现。
        plugins = set(self._plugin_compressor_sources.values())
        for plugin_name in sorted(plugins):
            try:
                self.unregister_compressors_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的上下文压缩策略失败: {e}"
                )
        try:
            self.load_plugin_compressors()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载上下文压缩策略失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._compressors.clear()
        self._plugin_compressor_sources.clear()


__all__ = [
    "DEFAULT_TRIGGER_RATIO",
    "ContextCompressor",
    "ContextCompressorRegistry",
]
