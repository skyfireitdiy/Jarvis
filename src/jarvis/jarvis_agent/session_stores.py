# -*- coding: utf-8 -*-
"""插件会话存储后端注册表（session_stores 扩展点，Issue #383）。

背景：
    会话持久化此前固定为本地 JSON 文件，没有抽象层。这带来几个限制：
    - **无法接外部存储**：企业希望会话落数据库（PostgreSQL / MySQL），
      便于集中备份与合规审计；
    - **无法跨设备同步**：多节点部署时会话不共享；
    - **无法做检索**：历史会话只能靠文件名人工翻找。

本扩展点让插件以**声明式**方式提供会话存储后端：

插件 config.yaml 通过 ``session_stores`` 字段声明后端实现目录：

    session_stores:
      - "{{plugin_dir}}/stores"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``STORE``：字典，声明后端元数据

    STORE = {
        "id": "postgres",          # 后端 ID（缺省用文件名 stem）
        "priority": 100,           # 越小越优先（缺省 100）
        "is_default": False,       # 是否作为默认存储（全局只能有一个默认）
        "description": "会话落 PostgreSQL",
    }

- 模块级函数（均为可选，缺失时该能力退化为「未实现」）：

    def save(session_id: str, data: dict, ctx: dict) -> bool:
        \"\"\"持久化会话；成功返回 True。\"\"\"

    def load(session_id: str, ctx: dict) -> dict | None:
        \"\"\"读取会话；不存在返回 None。\"\"\"

    def list_sessions(ctx: dict) -> list[dict]:
        \"\"\"列出会话元信息（id / name / timestamp / message_count 等）。\"\"\"

    def delete(session_id: str, ctx: dict) -> bool:
        \"\"\"删除会话；成功返回 True。\"\"\"

- 可选 ``register_session_stores()`` 工厂：返回
  ``(id, handlers[, priority[, is_default[, description]]])`` 列表，
  其中 ``handlers`` 为含 ``save`` / ``load`` / ``list_sessions`` /
  ``delete`` 键的字典（或具备同名方法的对象），单文件注册多个后端。

执行语义：
1. **默认后端**：内置 JSON 文件后端（``JsonSessionStore``）始终存在且
   行为与引入本扩展点前**逐字符一致**；若插件通过 ``is_default: True``
   声明了默认后端，则改用该插件后端；多个插件同时声明默认时，取
   ``priority`` 最小者（同优先级按 ID 升序），并告警。
2. **多后端并存（双写）**：非默认后端以 best-effort 方式接收写/删操作
   （如「本地 + 远程备份」双写），其失败只告警、不影响主流程。
3. **失败降级（fail-open）**：默认后端抛异常或返回失败时，自动回落到
   内置 JSON 后端并告警，**绝不阻断对话**。读取同理：默认后端返回
   ``None`` 或抛异常时回落到内置 JSON 后端。
4. 后端函数抛异常、返回非法类型时被隔离（记录后跳过），不影响其它后端。
5. ``ctx`` 至少含 ``agent_name`` / ``cwd`` / ``agent`` / ``session_dir``
   等键，供后端判断环境。
6. **未声明任何插件后端时，行为与引入本扩展点前完全一致**（内置 JSON
   后端直接复用原有代码路径，零额外开销）。

与 ``message_renderers`` / ``approval_policies`` 等扩展点一样遵循可逆效应：
加载时登记到 PluginRegistry，卸载时精确撤销。
"""

from __future__ import annotations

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

# 内置 JSON 后端 ID（插件不应复用该 ID，否则会覆盖内置实现）
BUILTIN_STORE_ID = "json_file"

# 后端能力名（与插件模块中的函数名一致）
CAP_SAVE = "save"
CAP_LOAD = "load"
CAP_LIST = "list_sessions"
CAP_DELETE = "delete"

_ALL_CAPS = (CAP_SAVE, CAP_LOAD, CAP_LIST, CAP_DELETE)


@dataclass
class SessionStore:
    """插件注册的会话存储后端定义。"""

    id: str
    handlers: Dict[str, Callable[..., Any]] = field(default_factory=dict)
    priority: int = 100
    is_default: bool = False
    description: str = ""
    plugin: Optional[str] = None

    def get_handler(self, capability: str) -> Optional[Callable[..., Any]]:
        """取某个能力的实现函数；未实现返回 ``None``。"""
        handler = self.handlers.get(capability)
        return handler if callable(handler) else None

    def supports(self, capability: str) -> bool:
        """是否实现了某个能力。"""
        return self.get_handler(capability) is not None

    def to_dict(self) -> Dict[str, Any]:
        """可序列化描述（供能力清单/调试输出）。"""
        return {
            "id": self.id,
            "priority": self.priority,
            "is_default": self.is_default,
            "description": self.description,
            "plugin": self.plugin,
            "capabilities": [c for c in _ALL_CAPS if self.supports(c)],
        }


class SessionStoreRegistry:
    """插件会话存储后端注册表（进程内全局单例）。

    维护「后端 ID -> SessionStore」映射，提供注册、查询、撤销、目录加载
    与「保存 / 读取 / 列举 / 删除」的统一下发接口（含默认后端选择、
    双写与 fail-open 降级）。
    """

    _instance: Optional["SessionStoreRegistry"] = None

    def __init__(self) -> None:
        self._stores: Dict[str, SessionStore] = {}
        # 后端 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_store_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "SessionStoreRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = SessionStoreRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        store_id: str,
        handlers: Dict[str, Callable[..., Any]],
        priority: int = 100,
        is_default: bool = False,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个会话存储后端。

        参数:
            store_id: 后端 ID（需全局唯一，重名后者覆盖前者）
            handlers: 能力函数字典，键为 ``save`` / ``load`` /
                ``list_sessions`` / ``delete``，值为可调用对象
            priority: 优先级，小的优先（用于默认后端冲突裁决）
            is_default: 是否声明为默认存储后端
            description: 后端描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        cleaned: Dict[str, Callable[..., Any]] = {}
        if isinstance(handlers, dict):
            for capability in _ALL_CAPS:
                handler = handlers.get(capability)
                if callable(handler):
                    cleaned[capability] = handler
        self._stores[store_id] = SessionStore(
            id=store_id,
            handlers=cleaned,
            priority=priority_int,
            is_default=bool(is_default),
            description=description,
            plugin=plugin,
        )
        # 来源插件始终记录（含 None）：重载时据此撤销「来源未知」的后端，
        # 否则目录不在 plugins/ 下的后端会漏撤、旧实现残留。
        self._plugin_store_sources[store_id] = plugin

    def unregister(self, store_id: str) -> bool:
        """撤销单个后端。"""
        if store_id not in self._stores:
            return False
        del self._stores[store_id]
        self._plugin_store_sources.pop(store_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, store_id: str) -> Optional[SessionStore]:
        """按后端 ID 查询。"""
        return self._stores.get(store_id)

    def has_stores(self) -> bool:
        """是否存在任何已注册的插件后端。"""
        return bool(self._stores)

    def list_stores(self) -> List[Dict[str, Any]]:
        """列出全部已注册后端的可序列化信息（按优先级排序）。"""
        return [store.to_dict() for store in self._sorted_stores()]

    def get_plugin_stores(self, plugin: str) -> List[str]:
        """返回指定插件注册的后端 ID 列表。"""
        return sorted(
            sid
            for sid, src in self._plugin_store_sources.items()
            if src and src == plugin
        )

    def _sorted_stores(self) -> List[SessionStore]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._stores.values(), key=lambda s: (s.priority, s.id))

    def _default_candidates(self) -> List[SessionStore]:
        """返回声明为默认存储的插件后端（已排序）。"""
        return [s for s in self._sorted_stores() if s.is_default]

    def default_store(self) -> Optional[SessionStore]:
        """返回当前生效的默认插件后端；无插件默认后端时返回 ``None``。

        多个插件后端声明默认时取 ``priority`` 最小者（同优先级按 ID 升序），
        并输出一次告警提示存在冲突。
        """
        candidates = self._default_candidates()
        if not candidates:
            return None
        if len(candidates) > 1:
            from jarvis.jarvis_utils.output import PrettyOutput

            PrettyOutput.auto_print(
                "⚠ 检测到多个会话存储后端声明为默认（"
                + ", ".join(s.id for s in candidates)
                + f"），已按优先级选用 {candidates[0].id}"
            )
        return candidates[0]

    def effective_default_id(self) -> str:
        """返回生效的默认后端 ID（无插件默认后端时为内置 JSON 后端）。"""
        store = self.default_store()
        return store.id if store is not None else BUILTIN_STORE_ID

    # ------------------------------------------------------------------
    # 统一下发接口（含双写与 fail-open 降级）
    # ------------------------------------------------------------------
    @staticmethod
    def _warn(message: str) -> None:
        """输出告警（失败不影响主流程）。"""
        try:
            from jarvis.jarvis_utils.output import PrettyOutput

            PrettyOutput.auto_print(message)
        except Exception:
            pass

    def _call(
        self,
        store: SessionStore,
        capability: str,
        args: tuple,
    ) -> Any:
        """调用后端的某个能力；未实现或异常时返回 ``None``。"""
        handler = store.get_handler(capability)
        if handler is None:
            return None
        try:
            return handler(*args)
        except Exception as e:
            self._warn(f"⚠ 会话存储后端 {store.id} 的 {capability} 执行失败: {e}")
            return None

    def _secondary_stores(self) -> List[SessionStore]:
        """返回需要参与双写的非默认后端（已排序）。"""
        default = self.default_store()
        default_id = default.id if default is not None else None
        return [s for s in self._sorted_stores() if s.id != default_id]

    def save(
        self,
        session_id: str,
        data: Dict[str, Any],
        ctx: Optional[Dict[str, Any]] = None,
        builtin_save: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """保存会话到默认后端，并双写到其它后端（best-effort）。

        参数:
            session_id: 会话 ID
            data: 完整会话数据（含 messages / platform_type / session_meta）
            ctx: 后端上下文
            builtin_save: 内置 JSON 后端的保存回调；默认后端为内置或
                插件后端失败降级时调用它
        返回:
            bool: 默认后端（或降级后的内置后端）是否保存成功
        """
        context = dict(ctx or {})
        store = self.default_store()
        if store is None:
            # 无插件默认后端：完全走内置路径（零额外开销）
            return bool(builtin_save()) if builtin_save else False
        result = self._call(store, CAP_SAVE, (session_id, data, context))
        ok = isinstance(result, bool) and result
        if not ok:
            self._warn(f"⚠ 会话存储后端 {store.id} 保存失败，已降级到内置 JSON 存储")
            ok = bool(builtin_save()) if builtin_save else False
        # 双写：其它后端 best-effort，失败仅告警
        for secondary in self._secondary_stores():
            self._call(secondary, CAP_SAVE, (session_id, data, context))
        return ok

    def load(
        self,
        session_id: str,
        ctx: Optional[Dict[str, Any]] = None,
        builtin_load: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """从默认后端读取会话；失败或不存在时回落到内置 JSON 后端。"""
        context = dict(ctx or {})
        store = self.default_store()
        if store is None:
            return builtin_load() if builtin_load else None
        result = self._call(store, CAP_LOAD, (session_id, context))
        if isinstance(result, dict):
            return result
        if result is not None:
            self._warn(
                f"⚠ 会话存储后端 {store.id} 的 load 返回非法类型"
                f"（期望 dict 或 None，实际 {type(result).__name__}），"
                f"已降级到内置 JSON 存储"
            )
        return builtin_load() if builtin_load else None

    def list_sessions(
        self,
        ctx: Optional[Dict[str, Any]] = None,
        builtin_list: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    ) -> List[Dict[str, Any]]:
        """从默认后端列举会话；失败时回落到内置 JSON 后端。"""
        context = dict(ctx or {})
        store = self.default_store()
        if store is None:
            return builtin_list() if builtin_list else []
        result = self._call(store, CAP_LIST, (context,))
        if isinstance(result, list):
            return [item for item in result if isinstance(item, dict)]
        if result is not None:
            self._warn(
                f"⚠ 会话存储后端 {store.id} 的 list_sessions 返回非法类型"
                f"（期望 list，实际 {type(result).__name__}），"
                f"已降级到内置 JSON 存储"
            )
        return builtin_list() if builtin_list else []

    def delete(
        self,
        session_id: str,
        ctx: Optional[Dict[str, Any]] = None,
        builtin_delete: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """从默认后端删除会话，并同步删除其它后端（best-effort）。"""
        context = dict(ctx or {})
        store = self.default_store()
        if store is None:
            return bool(builtin_delete()) if builtin_delete else False
        result = self._call(store, CAP_DELETE, (session_id, context))
        ok = isinstance(result, bool) and result
        if not ok:
            self._warn(f"⚠ 会话存储后端 {store.id} 删除失败，已降级到内置 JSON 存储")
            ok = bool(builtin_delete()) if builtin_delete else False
        for secondary in self._secondary_stores():
            self._call(secondary, CAP_DELETE, (session_id, context))
        return ok

    # ------------------------------------------------------------------
    # 目录加载（session_stores 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从后端目录路径反推来源插件名（可逆效应来源追踪）。"""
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
        """为后端源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "store",
        )
        return f"jarvis_session_store_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（不依赖 sys.path / 顶层模块名）。

        直接读取源码编译执行，**不读写 ``__pycache__`` 字节码缓存**：
        插件升级/文件改写后若 mtime+size 恰好未变（或文件系统时间精度不足），
        importlib 会命中旧 ``.pyc``，导致重载仍拿到旧实现。

        参数:
            file_path: 后端源文件路径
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

    def load_plugin_stores(self) -> None:
        """从插件声明的后端目录加载会话存储后端。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_session_store_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_session_store_dirs():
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
                        registry.register_session_stores(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载会话存储后端失败: {e}"
                    )

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册后端，返回注册的后端 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []
        # 工厂方法：register_session_stores() 返回
        # (id, handlers[, priority[, is_default[, description]]]) 列表
        factory = getattr(module, "register_session_stores", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    store_id, handlers, priority, is_default, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if store_id and handlers:
                        self.register(
                            store_id,
                            handlers,
                            priority=priority,
                            is_default=is_default,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(store_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 会话存储模块 {module_name} 工厂执行失败: {e}"
                )
            return registered
        # 单后端：STORE 字典 + save/load/list_sessions/delete 函数
        store_meta = getattr(module, "STORE", None)
        handlers = {
            capability: getattr(module, capability, None) for capability in _ALL_CAPS
        }
        handlers = {k: v for k, v in handlers.items() if callable(v)}
        if not isinstance(store_meta, dict) or not handlers:
            PrettyOutput.auto_print(
                f"⚠ 会话存储模块 {module_name} 未定义 STORE 字典与 "
                f"save/load/list_sessions/delete 函数"
                f"（或 register_session_stores 工厂），已跳过"
            )
            return registered
        store_id = str(store_meta.get("id") or module_name)
        self.register(
            store_id,
            handlers,
            priority=store_meta.get("priority", 100),
            is_default=bool(store_meta.get("is_default", False)),
            description=str(store_meta.get("description") or ""),
            plugin=source_plugin,
        )
        registered.append(store_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, handlers[, priority[, is_default[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, False, ""
        store_id = entry[0]
        raw_handlers = entry[1]
        priority = entry[2] if len(entry) > 2 else 100
        is_default = entry[3] if len(entry) > 3 else False
        description = entry[4] if len(entry) > 4 else ""
        handlers: Dict[str, Callable[..., Any]] = {}
        if isinstance(raw_handlers, dict):
            handlers = dict(raw_handlers)
        elif raw_handlers is not None:
            # 也接受「具备同名方法的对象」
            for capability in _ALL_CAPS:
                handler = getattr(raw_handlers, capability, None)
                if callable(handler):
                    handlers[capability] = handler
        return store_id, handlers, priority, bool(is_default), description

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_stores_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部后端（可逆效应）。

        返回被撤销的后端数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for store_id in self.get_plugin_stores(plugin):
            if self.unregister(store_id):
                count += 1
        registry.clear_session_stores(plugin)
        return count

    def reload_plugin_stores(self) -> None:
        """插件变更后免重启重载插件会话存储后端（session_stores 扩展点）。

        先撤销当前已注册的全部插件后端，再按最新配置重新加载，使插件安装/
        卸载/升级后的后端声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        # 按后端自身的来源插件撤销（而非查 PluginRegistry 登记）：
        # 加载时会先清空并重建登记，若按登记撤销，重载前已存在的后端会漏撤，
        # 导致旧后端（旧代码）残留、新后端被同名覆盖后仍指向旧实现。
        plugins = set(self._plugin_store_sources.values())
        for plugin_name in sorted(plugins):
            try:
                if plugin_name:
                    self.unregister_stores_by_plugin(plugin_name)
                else:
                    # 来源插件未知（目录不在 plugins/ 下）的后端：直接按 ID 撤销，
                    # 否则重载后旧实现会残留（同名新后端覆盖前仍指向旧代码）。
                    for store_id in [
                        sid
                        for sid, src in list(self._plugin_store_sources.items())
                        if not src
                    ]:
                        self.unregister(store_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的会话存储后端失败: {e}"
                )
        try:
            self.load_plugin_stores()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载会话存储后端失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._stores.clear()
        self._plugin_store_sources.clear()


# ----------------------------------------------------------------------
# 执行点接入辅助
# ----------------------------------------------------------------------
def build_store_context(
    agent: Any = None,
    session_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """构造传给存储后端的上下文（``ctx``）。

    后端实现可据此判断工作目录、Agent 名、会话目录等环境信息；缺失字段
    一律降级为空值，保证后端侧不会因上下文缺键而异常。
    """
    ctx: Dict[str, Any] = {"agent": agent}
    try:
        ctx["agent_name"] = str(getattr(agent, "name", "") or "")
    except Exception:
        ctx["agent_name"] = ""
    try:
        ctx["cwd"] = os.getcwd()
    except Exception:
        ctx["cwd"] = ""
    try:
        ctx["session_id"] = str(getattr(agent, "session_id", "") or "")
    except Exception:
        ctx["session_id"] = ""
    ctx["session_dir"] = session_dir or ""
    return ctx


def get_session_store_registry() -> SessionStoreRegistry:
    """获取全局会话存储后端注册表（便捷入口）。"""
    return SessionStoreRegistry.instance()
