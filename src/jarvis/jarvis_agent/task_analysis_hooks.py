# -*- coding: utf-8 -*-
"""插件任务分析钩子注册表（task_analysis_hooks 扩展点，接口版本 1.9）。

背景：
    任务完成后，``TaskAnalyzer`` 会询问用户是否进行任务分析，并用固定的
    提示词（原生模式 ``get_native_task_analysis_prompt`` / 文本模式
    ``get_task_analysis_prompt``）驱动模型复盘。插件无法跳过分析，也无法
    修改分析提示词。

本扩展点让插件以**声明式**方式介入任务分析：

插件 config.yaml 通过 ``task_analysis_hooks`` 字段声明钩子目录：
    task_analysis_hooks:
      - "{{plugin_dir}}/analysis_hooks"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``HOOK``：字典，声明钩子元数据
    HOOK = {
        "id": "my_hook",            # 钩子 ID（缺省用文件名 stem）
        "priority": 100,            # 越小越先执行（缺省 100）
        "description": "任务分析钩子",
    }
- 模块级函数 ``before_analysis(ctx) -> dict | None``：
  在任务分析开始前调用，返回 dict 表达干预意图；返回 ``None`` 表示不干预。
  返回字典支持的键（均可选，可组合）：
      {
        "skip": True,               # 跳过本次任务分析
        "prompt": "新的分析提示词",  # 替换分析提示词
        "append": "追加的说明",      # 在分析提示词末尾追加
      }
- 可选 ``register_task_analysis_hooks()`` 工厂：返回
  ``(id, before_analysis[, priority[, description]]])`` 列表，单文件注册多个钩子。

执行语义：
1. 钩子按 ``priority`` 升序（同优先级按 ID 升序）依次执行；
2. 任一钩子返回 ``{"skip": True}`` 即跳过本次任务分析（短路，不再执行后续钩子）；
3. ``prompt`` 替换当前分析提示词（后续钩子的 ``append`` 追加在替换后的提示词上）；
4. ``append`` 追加到分析提示词末尾（多个钩子的 append 按顺序拼接）；
5. 钩子抛异常、返回非法类型时被隔离（记录后跳过），不影响后续钩子与主流程；
6. **未声明任何插件钩子时，行为与引入本扩展点前完全一致**。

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
class TaskAnalysisHook:
    """插件注册的任务分析钩子定义。"""

    id: str
    before_analysis: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]
    priority: int = 100
    description: str = ""
    plugin: Optional[str] = None


class TaskAnalysisHookRegistry:
    """插件任务分析钩子注册表（进程内全局单例）。"""

    _instance: Optional["TaskAnalysisHookRegistry"] = None

    def __init__(self) -> None:
        self._hooks: Dict[str, TaskAnalysisHook] = {}
        # 钩子 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_hook_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "TaskAnalysisHookRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = TaskAnalysisHookRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        hook_id: str,
        before_analysis: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]],
        priority: int = 100,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个任务分析钩子。

        参数:
            hook_id: 钩子 ID（需全局唯一，重名后者覆盖前者）
            before_analysis: 钩子函数 ``before_analysis(ctx) -> dict | None``
            priority: 执行顺序，小的先试
            description: 钩子描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        self._hooks[hook_id] = TaskAnalysisHook(
            id=hook_id,
            before_analysis=before_analysis,
            priority=priority_int,
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_hook_sources[hook_id] = plugin

    def unregister(self, hook_id: str) -> bool:
        """撤销单个钩子。"""
        if hook_id not in self._hooks:
            return False
        del self._hooks[hook_id]
        self._plugin_hook_sources.pop(hook_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, hook_id: str) -> Optional[TaskAnalysisHook]:
        """按钩子 ID 查询。"""
        return self._hooks.get(hook_id)

    def has_hooks(self) -> bool:
        """是否存在任何已注册钩子。"""
        return bool(self._hooks)

    def list_hooks(self) -> List[Dict[str, Any]]:
        """列出全部已注册钩子的可序列化信息（按优先级排序）。"""
        return [
            {
                "id": h.id,
                "priority": h.priority,
                "description": h.description,
                "plugin": h.plugin,
            }
            for h in self._sorted_hooks()
        ]

    def get_plugin_hooks(self, plugin: str) -> List[str]:
        """返回指定插件注册的钩子 ID 列表。"""
        return sorted(
            hid for hid, src in self._plugin_hook_sources.items() if src == plugin
        )

    def _sorted_hooks(self) -> List[TaskAnalysisHook]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._hooks.values(), key=lambda h: (h.priority, h.id))

    # ------------------------------------------------------------------
    # 求值
    # ------------------------------------------------------------------
    def before_analysis(
        self, ctx: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """按优先级依次执行钩子，汇总返回干预指令。

        返回字典：
            {
                "skip": bool,          # 是否跳过分析
                "prompt": str | None,  # 替换后的分析提示词（None 表示未替换）
                "append": str,         # 追加到提示词末尾的文本（可能为空）
            }
        无钩子时返回 ``{"skip": False, "prompt": None, "append": ""}``。
        """
        result: Dict[str, Any] = {"skip": False, "prompt": None, "append": ""}
        if not self._hooks:
            return result
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        appended: List[str] = []
        for hook in self._sorted_hooks():
            try:
                raw = hook.before_analysis(context)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 任务分析钩子 {hook.id} 执行失败，已跳过: {e}"
                )
                continue
            if raw is None:
                continue
            if not isinstance(raw, dict):
                PrettyOutput.auto_print(
                    f"⚠ 任务分析钩子 {hook.id} 返回值非法"
                    f"（期望 dict 或 None，实际 {type(raw).__name__}），已跳过"
                )
                continue
            if raw.get("skip"):
                result["skip"] = True
                break
            if raw.get("prompt") is not None:
                result["prompt"] = str(raw.get("prompt"))
            if raw.get("append"):
                appended.append(str(raw.get("append")))
        if appended:
            result["append"] = "\n\n".join(appended)
        return result

    # ------------------------------------------------------------------
    # 目录加载（task_analysis_hooks 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从钩子目录路径反推来源插件名（可逆效应来源追踪）。"""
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
        """为钩子源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "hook",
        )
        return f"jarvis_task_analysis_hook_{safe_plugin}_{safe_stem}"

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

    def load_plugin_hooks(self) -> None:
        """从插件声明的钩子目录加载任务分析钩子。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_task_analysis_hook_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_task_analysis_hook_dirs():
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
                        registry.register_task_analysis_hooks(
                            source_plugin, registered
                        )
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载任务分析钩子失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册钩子，返回注册的钩子 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_task_analysis_hooks() 返回
        # (id, before_analysis[, priority[, description]]]) 列表
        factory = getattr(module, "register_task_analysis_hooks", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    hook_id, hook_fn, priority, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if hook_id and callable(hook_fn):
                        self.register(
                            hook_id,
                            hook_fn,
                            priority=priority,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(hook_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 任务分析钩子模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单钩子：HOOK 字典 + before_analysis 函数
        hook_fn = getattr(module, "before_analysis", None)
        hook_meta = getattr(module, "HOOK", None)
        if not callable(hook_fn):
            PrettyOutput.auto_print(
                f"⚠ 任务分析钩子模块 {module_name} 未定义 before_analysis 函数"
                f"（或 register_task_analysis_hooks 工厂），已跳过"
            )
            return registered

        hook_id = str(
            (hook_meta or {}).get("id") if isinstance(hook_meta, dict) else None
            or module_name
        )
        priority = (
            hook_meta.get("priority", 100) if isinstance(hook_meta, dict) else 100
        )
        description = (
            str(hook_meta.get("description") or "")
            if isinstance(hook_meta, dict)
            else ""
        )
        self.register(
            hook_id,
            hook_fn,
            priority=priority,
            description=description,
            plugin=source_plugin,
        )
        registered.append(hook_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, before_analysis[, priority[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, ""
        hook_id = entry[0]
        hook_fn = entry[1]
        priority = entry[2] if len(entry) > 2 else 100
        description = entry[3] if len(entry) > 3 else ""
        return hook_id, hook_fn, priority, description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_hooks_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部钩子（可逆效应）。"""
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for hook_id in self.get_plugin_hooks(plugin):
            if self.unregister(hook_id):
                count += 1
        registry.clear_task_analysis_hooks(plugin)
        return count

    def reload_plugin_hooks(self) -> None:
        """插件变更后免重启重载插件任务分析钩子（task_analysis_hooks 扩展点）。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        plugins = set(self._plugin_hook_sources.values())
        for plugin_name in sorted(plugins):
            try:
                self.unregister_hooks_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的任务分析钩子失败: {e}"
                )
        try:
            self.load_plugin_hooks()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载任务分析钩子失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._hooks.clear()
        self._plugin_hook_sources.clear()


__all__ = [
    "TaskAnalysisHook",
    "TaskAnalysisHookRegistry",
]
