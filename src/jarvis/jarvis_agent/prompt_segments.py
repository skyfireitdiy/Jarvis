# -*- coding: utf-8 -*-
"""插件 prompt 片段注册表（prompt_segments 扩展点，Issue #379）。

背景：
    Prompt 组装此前基本写死在 ``prompt_builder`` / ``PromptManager`` /
    ``run_loop._augment_round_prompt`` 里，插件只能通过 ``before_model_call``
    拿到**组装完成后**的消息列表，无法参与组装过程；想往 system prompt 里插
    一段说明、按条件注入上下文，只能做脆弱的字符串查找拼接。

本扩展点让插件以**声明式**方式参与组装：注册「命名片段 + 插入锚点」。

插件 config.yaml 通过 ``prompt_segments`` 字段声明片段实现目录：

    prompt_segments:
      - "{{plugin_dir}}/prompt_segments"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``SEGMENT``：字典，声明片段元数据

    SEGMENT = {
        "id": "my_plugin_context",     # 片段 ID（缺省用文件名 stem）
        "anchor": "system_prompt",     # 锚点，见 ANCHORS
        "priority": 100,               # 同锚点内排序，小的在前（缺省 100）
        "enabled": lambda ctx: True,   # 可选：按运行时条件启用
    }

- 模块级函数 ``render(ctx) -> str | None``：返回要插入的文本；返回 ``None``
  表示本轮不插入。

- 可选 ``register_prompt_segments()`` 工厂：返回
  ``(id, render[, anchor[, priority[, enabled[, description]]]])`` 列表，
  单文件注册多个片段。

锚点（``ANCHORS``）：

- ``system_prompt``：追加到 system prompt 末尾（每轮组装时生效）
- ``user_prefix``：本轮用户消息之前
- ``user_suffix``：本轮用户消息之后
- ``round_prefix``：本轮消息最前面（内置「当前时间」之后）

变量插值：片段渲染结果中的 ``{{变量名}}`` 由框架替换（``{{cwd}}`` /
``{{model}}`` / ``{{date}}`` / ``{{time}}`` / ``{{llm_group}}`` /
``{{agent_name}}``），插件可通过 ``register_prompt_variable(name, getter)``
注册自定义变量；未知变量原样保留，不做替换。

执行语义：

1. 同锚点内按 ``priority`` 升序（同优先级按片段 ID 升序，保证确定性）；
2. 片段 ``enabled(ctx)`` 返回假值时跳过；
3. 片段抛异常、返回非字符串时被隔离（记录后跳过），不影响其他片段与主流程；
4. ``ctx`` 至少含 ``agent`` / ``anchor`` / ``model`` / ``messages`` /
   ``tools`` / ``variables`` 等键；
5. **未声明任何插件片段时，行为与引入本扩展点前完全一致**。

与 ``tool_result_renderers`` 等扩展点一样遵循可逆效应：加载时登记到
PluginRegistry，卸载时精确撤销。
"""

from __future__ import annotations

import os
import re
import sys
import types
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

# 支持的插入锚点
ANCHORS: tuple = ("system_prompt", "user_prefix", "user_suffix", "round_prefix")

# 变量占位符：{{变量名}}
_VARIABLE_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")


@dataclass
class PromptSegment:
    """插件注册的 prompt 片段定义。"""

    id: str
    render: Callable[[Dict[str, Any]], Optional[str]]
    anchor: str = "system_prompt"
    priority: int = 100
    enabled: Optional[Callable[[Dict[str, Any]], Any]] = None
    description: str = ""
    plugin: Optional[str] = None


class PromptSegmentRegistry:
    """插件 prompt 片段注册表（进程内全局单例）。

    维护「片段 ID -> PromptSegment」映射与自定义变量表，提供注册、查询、
    撤销、目录加载与渲染接口。
    """

    _instance: Optional["PromptSegmentRegistry"] = None

    def __init__(self) -> None:
        self._segments: Dict[str, PromptSegment] = {}
        # 片段 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_segment_sources: Dict[str, str] = {}
        # 自定义变量名 -> 取值函数（插件注册）
        self._plugin_variables: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        # 变量名 -> 来源插件名
        self._plugin_variable_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "PromptSegmentRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = PromptSegmentRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        segment_id: str,
        render: Callable[[Dict[str, Any]], Optional[str]],
        anchor: str = "system_prompt",
        priority: int = 100,
        enabled: Optional[Callable[[Dict[str, Any]], Any]] = None,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个 prompt 片段。

        参数:
            segment_id: 片段 ID（需全局唯一，重名后者覆盖前者）
            render: 渲染函数，签名 ``render(ctx) -> str | None``
            anchor: 插入锚点，取值见 ``ANCHORS``；非法值降级为 ``system_prompt``
            priority: 同锚点内排序，小的在前
            enabled: 可选启用判定函数 ``enabled(ctx) -> bool``
            description: 片段描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        anchor_name = anchor if anchor in ANCHORS else "system_prompt"
        self._segments[segment_id] = PromptSegment(
            id=segment_id,
            render=render,
            anchor=anchor_name,
            priority=priority_int,
            enabled=enabled if callable(enabled) else None,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_segment_sources[segment_id] = plugin

    def unregister(self, segment_id: str) -> bool:
        """撤销单个片段。"""
        if segment_id not in self._segments:
            return False
        del self._segments[segment_id]
        self._plugin_segment_sources.pop(segment_id, None)
        return True

    def register_variable(
        self,
        name: str,
        getter: Callable[[Dict[str, Any]], Any],
        plugin: Optional[str] = None,
    ) -> None:
        """注册自定义变量（供片段内 ``{{变量名}}`` 插值）。

        参数:
            name: 变量名
            getter: 取值函数 ``getter(ctx) -> Any``
            plugin: 来源插件名
        """
        if not name or not callable(getter):
            return
        self._plugin_variables[name] = getter
        if plugin:
            self._plugin_variable_sources[name] = plugin

    def unregister_variable(self, name: str) -> bool:
        """撤销自定义变量。"""
        if name not in self._plugin_variables:
            return False
        del self._plugin_variables[name]
        self._plugin_variable_sources.pop(name, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, segment_id: str) -> Optional[PromptSegment]:
        """按片段 ID 查询。"""
        return self._segments.get(segment_id)

    def has_segments(self) -> bool:
        """是否存在任何已注册片段。"""
        return bool(self._segments)

    def list_segments(self) -> List[Dict[str, Any]]:
        """列出全部已注册片段的可序列化信息（按锚点、优先级排序）。"""
        return [
            {
                "id": segment.id,
                "anchor": segment.anchor,
                "priority": segment.priority,
                "description": segment.description,
                "plugin": segment.plugin,
            }
            for segment in self._sorted_segments()
        ]

    def get_plugin_segments(self, plugin: str) -> List[str]:
        """返回指定插件注册的片段 ID 列表。"""
        return sorted(
            sid for sid, src in self._plugin_segment_sources.items() if src == plugin
        )

    def get_plugin_variables(self, plugin: str) -> List[str]:
        """返回指定插件注册的自定义变量名列表。"""
        return sorted(
            name for name, src in self._plugin_variable_sources.items() if src == plugin
        )

    def _sorted_segments(self) -> List[PromptSegment]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._segments.values(), key=lambda s: (s.priority, s.id))

    def _segments_for(self, anchor: str) -> List[PromptSegment]:
        """返回指定锚点下的片段（已排序）。"""
        return [s for s in self._sorted_segments() if s.anchor == anchor]

    # ------------------------------------------------------------------
    # 变量插值
    # ------------------------------------------------------------------
    def resolve_variables(self, ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """解析当前可用变量（内置 + 插件自定义）。

        参数:
            ctx: 渲染上下文

        返回:
            Dict[str, Any]: 变量名 -> 值（已转字符串）
        """
        context: Dict[str, Any] = ctx or {}
        variables: Dict[str, Any] = dict(context.get("variables") or {})
        variables.update(self._builtin_variables(context))
        for name, getter in self._plugin_variables.items():
            try:
                variables[name] = getter(context)
            except Exception:
                # 单个变量取值失败不影响其他变量
                continue
        return {str(k): "" if v is None else str(v) for k, v in variables.items()}

    @staticmethod
    def _builtin_variables(ctx: Dict[str, Any]) -> Dict[str, Any]:
        """内置变量：cwd / model / date / time / llm_group / agent_name。"""
        import datetime

        now = datetime.datetime.now()
        model_name = ""
        model = ctx.get("model")
        if model is not None:
            model_name = str(getattr(model, "model_name", "") or "")
        agent = ctx.get("agent")
        agent_name = ""
        if agent is not None:
            agent_name = str(getattr(agent, "name", "") or "")
        llm_group = ""
        try:
            from jarvis.jarvis_utils.config import get_llm_group

            llm_group = str(get_llm_group() or "")
        except Exception:
            llm_group = ""
        return {
            "cwd": os.getcwd(),
            "model": model_name,
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "llm_group": llm_group,
            "agent_name": agent_name,
        }

    def interpolate(self, text: str, ctx: Optional[Dict[str, Any]] = None) -> str:
        """把文本中的 ``{{变量名}}`` 替换为变量值；未知变量原样保留。"""
        if not text or "{{" not in text:
            return text
        variables = self.resolve_variables(ctx)

        def _replace(match: "re.Match[str]") -> str:
            name = match.group(1)
            if name in variables:
                return variables[name]
            return match.group(0)

        return _VARIABLE_RE.sub(_replace, text)

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------
    def render(
        self,
        anchor: str,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> str:
        """渲染指定锚点下的全部片段并拼接。

        单个片段抛异常、返回非字符串时被隔离（记录后跳过），不影响其他片段。

        参数:
            anchor: 锚点，取值见 ``ANCHORS``
            ctx: 渲染上下文（会补充 ``anchor`` 键）

        返回:
            str: 拼接后的文本；无片段或全部未产出时返回空字符串
        """
        if anchor not in ANCHORS:
            return ""
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        context["anchor"] = anchor
        parts: List[str] = []
        for segment in self._segments_for(anchor):
            if segment.enabled is not None:
                try:
                    if not segment.enabled(context):
                        continue
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ prompt 片段 {segment.id} 的 enabled 判定失败，已跳过: {e}"
                    )
                    continue
            try:
                rendered = segment.render(context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ prompt 片段 {segment.id} 渲染失败，已跳过: {e}"
                )
                continue
            if rendered is None:
                continue
            if not isinstance(rendered, str):
                PrettyOutput.auto_print(
                    f"⚠ prompt 片段 {segment.id} 返回值类型非法"
                    f"（期望 str 或 None，实际 {type(rendered).__name__}），已跳过"
                )
                continue
            text = rendered.strip()
            if not text:
                continue
            parts.append(self.interpolate(text, context))
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # 目录加载（prompt_segments 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从片段目录路径反推来源插件名（可逆效应来源追踪）。"""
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
        """为片段源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+", "_", os.path.splitext(os.path.basename(file_path))[0] or "segment"
        )
        return f"jarvis_prompt_segment_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（不依赖 sys.path / 顶层模块名）。

        直接读取源码编译执行，**不读写 ``__pycache__`` 字节码缓存**：
        插件升级/文件改写后若 mtime+size 恰好未变（或文件系统时间精度不足），
        importlib 会命中旧 ``.pyc``，导致重载仍拿到旧实现。

        参数:
            file_path: 片段源文件路径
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

    def load_plugin_segments(self) -> None:
        """从插件声明的片段目录加载 prompt 片段。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_prompt_segment_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_prompt_segment_dirs():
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
                        registry.register_prompt_segments(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载 prompt 片段失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册片段，返回注册的片段 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_prompt_segments() 返回
        # (id, render[, anchor[, priority[, enabled[, description]]]]) 列表
        factory = getattr(module, "register_prompt_segments", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    (
                        segment_id,
                        render,
                        anchor,
                        priority,
                        enabled,
                        description,
                    ) = self._normalize_factory_entry(entry)
                    if segment_id and callable(render):
                        self.register(
                            segment_id,
                            render,
                            anchor=anchor,
                            priority=priority,
                            enabled=enabled,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(segment_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ prompt 片段模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单片段：SEGMENT 字典 + render(ctx) 函数
        render = getattr(module, "render", None)
        segment_meta = getattr(module, "SEGMENT", None)
        if not callable(render) or not isinstance(segment_meta, dict):
            PrettyOutput.auto_print(
                f"⚠ prompt 片段模块 {module_name} 未定义 render 函数与 SEGMENT 字典"
                f"（或 register_prompt_segments 工厂），已跳过"
            )
            return registered

        segment_id = str(segment_meta.get("id") or module_name)
        anchor = str(segment_meta.get("anchor") or "system_prompt")
        priority = segment_meta.get("priority", 100)
        enabled = segment_meta.get("enabled")
        description = str(segment_meta.get("description") or "")
        self.register(
            segment_id,
            render,
            anchor=anchor,
            priority=priority,
            enabled=enabled,
            description=description,
            plugin=source_plugin,
        )
        registered.append(segment_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, render[, anchor[, priority[, enabled[, description]]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, "system_prompt", 100, None, ""
        segment_id = entry[0]
        render = entry[1]
        anchor = entry[2] if len(entry) > 2 else "system_prompt"
        priority = entry[3] if len(entry) > 3 else 100
        enabled = entry[4] if len(entry) > 4 else None
        description = entry[5] if len(entry) > 5 else ""
        return segment_id, render, anchor, priority, enabled, description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_segments_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部片段与自定义变量（可逆效应）。

        返回被撤销的片段数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for segment_id in self.get_plugin_segments(plugin):
            if self.unregister(segment_id):
                count += 1
        for name in self.get_plugin_variables(plugin):
            self.unregister_variable(name)
        registry.clear_prompt_segments(plugin)
        return count

    def reload_plugin_segments(self) -> None:
        """插件变更后免重启重载插件片段（prompt_segments 扩展点）。

        先撤销当前已注册的全部插件片段，再按最新配置重新加载，使插件安装/
        卸载/升级后的片段声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        # 按片段自身的来源插件撤销（而非查 PluginRegistry 登记）：
        # 加载时会先清空并重建登记，若按登记撤销，重载前已存在的片段会漏撤，
        # 导致旧片段（旧代码）残留、新片段被同名覆盖后仍指向旧实现。
        plugins = set(self._plugin_segment_sources.values()) | set(
            self._plugin_variable_sources.values()
        )
        for plugin_name in sorted(plugins):
            try:
                self.unregister_segments_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的 prompt 片段失败: {e}"
                )
        try:
            self.load_plugin_segments()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载 prompt 片段失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._segments.clear()
        self._plugin_segment_sources.clear()
        self._plugin_variables.clear()
        self._plugin_variable_sources.clear()


__all__ = ["ANCHORS", "PromptSegment", "PromptSegmentRegistry"]
