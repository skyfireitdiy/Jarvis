# -*- coding: utf-8 -*-
"""插件消息渲染器注册表（message_renderers 扩展点，Issue #381）。

背景：
    插件已可通过 ``message_types`` 扩展点注册**自定义消息类型**，但注册完成后
    无法控制这类消息**怎么显示**——前端只能按内置的几种 ``output_type`` 渲染。
    插件只能把内容拼成 Markdown 塞进普通消息，无法做结构化呈现（表格、图表、
    折叠面板、可交互组件）。

本扩展点让插件以**声明式**方式按消息类型注册渲染器，补全「能造消息 → 能管呈现」
的闭环：
插件 config.yaml 通过 ``message_renderers`` 字段声明渲染器实现目录：
    message_renderers:
      - "{{plugin_dir}}/renderers"
目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``RENDERER``：字典，声明渲染器元数据
    RENDERER = {
        "id": "my_json_table",              # 渲染器 ID（缺省用文件名 stem）
        "priority": 100,                    # 越小越先尝试（缺省 100）
        "match": {"message_type": ["my_plugin_query_result"]},  # 可选
        "description": "把查询结果渲染成表格",
    }
- 模块级函数 ``render(message, ctx) -> str | None``：返回渲染后的 **HTML**
  字符串（前端直接 v-html 展示）；返回 ``None`` 表示本渲染器不处理，交给
  下一个渲染器/内置渲染。
- 可选 ``register_message_renderers()`` 工厂：返回
  ``(id, render[, priority[, match[, description]]])`` 列表，单文件注册多个
  渲染器。

执行语义：
1. 渲染器按 ``priority`` 升序（同优先级按 ID 升序）依次尝试；
2. 仅 ``match.message_type`` 命中当前消息类型的渲染器参与尝试
   （支持 ``fnmatch`` 通配，如 ``my_plugin_*``；缺省/空列表匹配全部）；
3. 首个返回非空字符串的渲染器生效；全部返回 ``None`` 时走内置渲染；
4. 渲染器抛异常、返回非 ``str`` 或空字符串时被隔离（记录后跳过），
   不影响后续渲染器与主流程；
5. ``ctx`` 至少含 ``message_type`` / ``lang`` / ``agent_id`` /
   ``agent_name`` / ``text`` / ``context`` 等键；
6. **未声明任何插件渲染器时，行为与引入本扩展点前完全一致**。

与 ``prompt_segments`` / ``context_compressors`` 等扩展点一样遵循可逆效应：
加载时登记到 PluginRegistry，卸载时精确撤销。
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
import types
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional


@dataclass
class MessageRenderer:
    """插件注册的消息渲染器定义。"""

    id: str
    render: Callable[[Dict[str, Any], Dict[str, Any]], Optional[str]]
    priority: int = 100
    match: Dict[str, Any] = field(default_factory=dict)
    description: str = ""
    plugin: Optional[str] = None

    def matches_message_type(self, message_type: str) -> bool:
        """判断本渲染器是否匹配给定消息类型。

        ``match.message_type`` 支持字符串或字符串列表，元素可用 ``fnmatch``
        通配（如 ``my_plugin_*``）；未声明或为空列表时匹配全部消息类型。
        """
        patterns = (self.match or {}).get("message_type")
        if isinstance(patterns, str):
            patterns = [patterns]
        if not isinstance(patterns, (list, tuple)):
            return True
        cleaned = [str(p).strip() for p in patterns if str(p).strip()]
        if not cleaned:
            return True
        target = str(message_type or "")
        if not target:
            return False
        return any(fnmatch.fnmatchcase(target, pattern) for pattern in cleaned)


class MessageRendererRegistry:
    """插件消息渲染器注册表（进程内全局单例）。

    维护「渲染器 ID -> MessageRenderer」映射，提供注册、查询、撤销、目录加载
    与渲染执行接口。
    """

    _instance: Optional["MessageRendererRegistry"] = None

    def __init__(self) -> None:
        self._renderers: Dict[str, MessageRenderer] = {}
        # 渲染器 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_renderer_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "MessageRendererRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = MessageRendererRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        renderer_id: str,
        render: Callable[[Dict[str, Any], Dict[str, Any]], Optional[str]],
        priority: int = 100,
        match: Optional[Dict[str, Any]] = None,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个消息渲染器。

        参数:
            renderer_id: 渲染器 ID（需全局唯一，重名后者覆盖前者）
            render: 渲染函数，签名 ``render(message, ctx) -> str | None``
            priority: 尝试顺序，小的先试
            match: 匹配条件字典，支持 ``{"message_type": ["xxx"]}``
            description: 渲染器描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        self._renderers[renderer_id] = MessageRenderer(
            id=renderer_id,
            render=render,
            priority=priority_int,
            match=dict(match or {}),
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_renderer_sources[renderer_id] = plugin

    def unregister(self, renderer_id: str) -> bool:
        """撤销单个渲染器。"""
        if renderer_id not in self._renderers:
            return False
        del self._renderers[renderer_id]
        self._plugin_renderer_sources.pop(renderer_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, renderer_id: str) -> Optional[MessageRenderer]:
        """按渲染器 ID 查询。"""
        return self._renderers.get(renderer_id)

    def has_renderers(self) -> bool:
        """是否存在任何已注册渲染器。"""
        return bool(self._renderers)

    def list_renderers(self) -> List[Dict[str, Any]]:
        """列出全部已注册渲染器的可序列化信息（按优先级排序）。"""
        return [
            {
                "id": renderer.id,
                "priority": renderer.priority,
                "match": dict(renderer.match),
                "description": renderer.description,
                "plugin": renderer.plugin,
            }
            for renderer in self._sorted_renderers()
        ]

    def get_plugin_renderers(self, plugin: str) -> List[str]:
        """返回指定插件注册的渲染器 ID 列表。"""
        return sorted(
            rid for rid, src in self._plugin_renderer_sources.items() if src == plugin
        )

    def _sorted_renderers(self) -> List[MessageRenderer]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._renderers.values(), key=lambda r: (r.priority, r.id))

    def _candidates(self, message_type: str) -> List[MessageRenderer]:
        """返回匹配当前消息类型的渲染器（已排序）。"""
        return [
            r
            for r in self._sorted_renderers()
            if r.matches_message_type(message_type)
        ]

    # ------------------------------------------------------------------
    # 渲染执行
    # ------------------------------------------------------------------
    def render(
        self,
        message: Dict[str, Any],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """按优先级依次尝试插件渲染器。

        参数:
            message: 消息 payload 字典（至少含 ``output_type`` / ``text``）
            ctx: 渲染上下文（至少含 ``message_type``；缺省从 message 推导）

        返回:
            Optional[str]: 首个非空字符串结果；全部不处理时返回 ``None``
        """
        if not self._renderers:
            return None
        from jarvis.jarvis_utils.output import PrettyOutput

        payload = dict(message or {})
        context: Dict[str, Any] = dict(ctx or {})
        message_type = str(
            context.get("message_type")
            or payload.get("output_type")
            or payload.get("type")
            or ""
        )
        context.setdefault("message_type", message_type)
        context.setdefault("text", payload.get("text") or "")
        context.setdefault("lang", payload.get("lang"))
        context.setdefault("context", payload.get("context") or {})
        context.setdefault("message", payload)
        for renderer in self._candidates(message_type):
            try:
                result = renderer.render(payload, context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 消息渲染器 {renderer.id} 执行失败，已跳过: {e}"
                )
                continue
            if result is None:
                continue
            if not isinstance(result, str):
                PrettyOutput.auto_print(
                    f"⚠ 消息渲染器 {renderer.id} 返回值非法"
                    f"（期望 HTML 字符串，实际 {type(result).__name__}），已跳过"
                )
                continue
            if not result.strip():
                PrettyOutput.auto_print(
                    f"⚠ 消息渲染器 {renderer.id} 返回空字符串，已跳过"
                )
                continue
            return result
        return None

    # ------------------------------------------------------------------
    # 目录加载（message_renderers 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从渲染器目录路径反推来源插件名（可逆效应来源追踪）。"""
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
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "renderer",
        )
        return f"jarvis_message_renderer_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（不依赖 sys.path / 顶层模块名）。

        直接读取源码编译执行，**不读写 ``__pycache__`` 字节码缓存**：
        插件升级/文件改写后若 mtime+size 恰好未变（或文件系统时间精度不足），
        importlib 会命中旧 ``.pyc``，导致重载仍拿到旧实现。

        参数:
            file_path: 渲染器源文件路径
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

    def load_plugin_renderers(self) -> None:
        """从插件声明的渲染器目录加载消息渲染器。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_message_renderer_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_message_renderer_dirs():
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
                        registry.register_message_renderers(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载消息渲染器失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册渲染器，返回注册的渲染器 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []
        # 工厂方法：register_message_renderers() 返回
        # (id, render[, priority[, match[, description]]]) 列表
        factory = getattr(module, "register_message_renderers", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    (
                        renderer_id,
                        render,
                        priority,
                        match,
                        description,
                    ) = self._normalize_factory_entry(entry)
                    if renderer_id and callable(render):
                        self.register(
                            renderer_id,
                            render,
                            priority=priority,
                            match=match,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(renderer_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 消息渲染器模块 {module_name} 工厂执行失败: {e}"
                )
            return registered
        # 单渲染器：RENDERER 字典 + render(message, ctx) 函数
        render = getattr(module, "render", None)
        renderer_meta = getattr(module, "RENDERER", None)
        if not callable(render) or not isinstance(renderer_meta, dict):
            PrettyOutput.auto_print(
                f"⚠ 消息渲染器模块 {module_name} 未定义 render 函数与 RENDERER 字典"
                f"（或 register_message_renderers 工厂），已跳过"
            )
            return registered
        renderer_id = str(renderer_meta.get("id") or module_name)
        priority = renderer_meta.get("priority", 100)
        match = renderer_meta.get("match")
        description = str(renderer_meta.get("description") or "")
        self.register(
            renderer_id,
            render,
            priority=priority,
            match=match if isinstance(match, dict) else None,
            description=description,
            plugin=source_plugin,
        )
        registered.append(renderer_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, render[, priority[, match[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, None, ""
        renderer_id = entry[0]
        render = entry[1]
        priority = entry[2] if len(entry) > 2 else 100
        match = entry[3] if len(entry) > 3 else None
        description = entry[4] if len(entry) > 4 else ""
        return (
            renderer_id,
            render,
            priority,
            match if isinstance(match, dict) else None,
            description,
        )

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_renderers_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部渲染器（可逆效应）。

        返回被撤销的渲染器数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for renderer_id in self.get_plugin_renderers(plugin):
            if self.unregister(renderer_id):
                count += 1
        registry.clear_message_renderers(plugin)
        return count

    def reload_plugin_renderers(self) -> None:
        """插件变更后免重启重载插件消息渲染器（message_renderers 扩展点）。

        先撤销当前已注册的全部插件渲染器，再按最新配置重新加载，使插件安装/
        卸载/升级后的渲染器声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        # 按渲染器自身的来源插件撤销（而非查 PluginRegistry 登记）：
        # 加载时会先清空并重建登记，若按登记撤销，重载前已存在的渲染器会漏撤，
        # 导致旧渲染器（旧代码）残留、新渲染器被同名覆盖后仍指向旧实现。
        plugins = set(self._plugin_renderer_sources.values())
        for plugin_name in sorted(plugins):
            try:
                self.unregister_renderers_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的消息渲染器失败: {e}"
                )
        try:
            self.load_plugin_renderers()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载消息渲染器失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._renderers.clear()
        self._plugin_renderer_sources.clear()


__all__ = [
    "MessageRenderer",
    "MessageRendererRegistry",
]
