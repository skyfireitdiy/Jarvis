# -*- coding: utf-8 -*-
"""插件上下文数据存储（plugin_context 扩展点，接口版本 1.10）。

背景：
    插件此前只能通过 ``plugin_configs`` 读取静态配置（只读），没有可写的
    上下文数据存储：插件无法保存自己的运行状态、缓存、计数器、用户偏好等
    数据并在下次启动时读回。

本扩展点提供**带命名空间隔离的持久化 KV 存储**，并支持插件以声明式方式
提供自定义存储后端：
1. **内置默认后端**：按插件名隔离的 JSON 文件存储，数据落在
   ``<data_dir>/plugin_context/data.json``（结构 ``{plugin_name: {key: value}}``，
   原子写入，所有插件数据集中在一个文件）。
   所有插件开箱即用，无需声明任何扩展点。
2. **自定义后端（扩展点）**：插件 config.yaml 通过 ``plugin_context`` 字段
   声明存储后端实现目录：
       plugin_context:
         - "{{plugin_dir}}/context_stores"
   目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：
   - 模块级 ``CONTEXT_STORE``：字典，声明后端元数据
       CONTEXT_STORE = {
           "id": "redis",             # 后端 ID（缺省用文件名 stem）
           "priority": 100,           # 越小越优先（缺省 100）
           "is_default": False,       # 是否作为默认后端（全局只能有一个默认）
           "description": "上下文数据落 Redis",
       }
   - 模块级函数（均为可选，缺失时该能力退化为「未实现」）：
       def get(plugin_name: str, key: str, ctx: dict) -> Any:
           \"\"\"读取；不存在返回 None。\"\"\"
       def set(plugin_name: str, key: str, value: Any, ctx: dict) -> bool:
           \"\"\"写入；成功返回 True。\"\"\"
       def delete(plugin_name: str, key: str, ctx: dict) -> bool:
           \"\"\"删除；成功返回 True。\"\"\"
       def list_keys(plugin_name: str, ctx: dict) -> list[str]:
           \"\"\"列出该插件的全部 key。\"\"\"
   - 可选 ``register_context_stores()`` 工厂：返回
     ``(id, handlers[, priority[, is_default[, description]]])`` 列表，
     单文件注册多个后端。

执行语义：
1. **命名空间隔离**：所有读写都以插件名为命名空间（``plugin_name``），
   插件只能读写自己的数据；插件名非法（空 / 含路径分隔符 / ``..``）时
   直接拒绝。
2. **默认后端**：内置 JSON 后端始终存在；插件通过 ``is_default: True``
   声明默认后端时改用该插件后端（多个声明默认时取 ``priority`` 最小者）。
3. **失败降级（fail-open）**：默认后端抛异常或返回失败时，自动回落到
   内置 JSON 后端并告警，**绝不阻断调用方**；读取同理。
4. **异常隔离**：后端函数抛异常、返回非法类型时记录告警并降级，不影响
   其它后端与主流程。
5. **未声明任何插件后端时，行为与内置 JSON 存储一致**（零额外开销）。
6. 与其它扩展点一致遵循可逆效应：加载时登记到 PluginRegistry，卸载时
   精确撤销（仅撤销后端注册，**不删除插件已持久化的数据**）。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import types
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional

# 内置 JSON 后端 ID（插件不应复用该 ID，否则会覆盖内置实现）
BUILTIN_STORE_ID = "json_file"
# 后端能力名（与插件模块中的函数名一致）
CAP_GET = "get"
CAP_SET = "set"
CAP_DELETE = "delete"
CAP_LIST = "list_keys"
_ALL_CAPS = (CAP_GET, CAP_SET, CAP_DELETE, CAP_LIST)
# 插件名合法字符：字母/数字/下划线/连字符/点（不允许路径分隔符与 ..）
_PLUGIN_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")


def _validate_plugin_name(plugin_name: str) -> str:
    """校验插件命名空间名，非法时抛 ValueError。"""
    name = str(plugin_name or "").strip()
    if not name or ".." in name or not _PLUGIN_NAME_RE.match(name):
        raise ValueError(f"非法的插件命名空间: {plugin_name!r}")
    return name


def _validate_key(key: str) -> str:
    """校验 key，非法时抛 ValueError。"""
    if not isinstance(key, str) or not key.strip():
        raise ValueError(f"非法的上下文数据 key: {key!r}")
    return key


def _context_root() -> Path:
    """返回插件上下文数据根目录（<data_dir>/plugin_context）。"""
    from jarvis.jarvis_utils.config import get_data_dir

    return Path(str(get_data_dir())) / "plugin_context"


def _plugin_data_file(plugin_name: Optional[str] = None) -> Path:
    """返回插件上下文数据文件路径。

    所有插件的数据统一存放在 ``<data_dir>/plugin_context/data.json``，
    以插件名为顶层键实现命名空间隔离（单文件便于备份/迁移与整体查看）。
    ``plugin_name`` 参数仅为兼容旧调用保留，不再影响文件路径。
    """
    return _context_root() / "data.json"


def _read_json_file(path: Path) -> Dict[str, Any]:
    """读取 JSON 字典文件；不存在或损坏时返回空字典。"""
    try:
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _write_json_file(path: Path, data: Dict[str, Any]) -> bool:
    """原子写入 JSON 字典文件（先写临时文件再 rename）。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception:
        return False


class JsonContextStore:
    """内置 JSON 文件上下文存储后端（单文件按插件名隔离，原子写入）。

    所有插件的数据统一存放在 ``<data_dir>/plugin_context/data.json``，
    文件结构为 ``{plugin_name: {key: value}}``。
    """

    id = BUILTIN_STORE_ID
    # 单文件共享存储：读-改-写需串行，避免多线程/多插件并发写互相覆盖
    _lock = threading.RLock()

    def _read_namespace(self, plugin_name: str) -> Dict[str, Any]:
        """读取某插件的命名空间数据（不存在返回空字典）。"""
        with self._lock:
            data = _read_json_file(_plugin_data_file())
        namespace = data.get(plugin_name)
        return namespace if isinstance(namespace, dict) else {}

    def _write_namespace(self, plugin_name: str, namespace: Dict[str, Any]) -> bool:
        """写回某插件的命名空间数据（保留其它插件的数据）。"""
        with self._lock:
            path = _plugin_data_file()
            data = _read_json_file(path)
            data[plugin_name] = namespace
            return _write_json_file(path, data)

    def get(self, plugin_name: str, key: str, ctx: Dict[str, Any]) -> Any:
        """读取 key；不存在返回 None。"""
        return self._read_namespace(plugin_name).get(key)

    def set(
        self, plugin_name: str, key: str, value: Any, ctx: Dict[str, Any]
    ) -> bool:
        """写入 key（value 需可 JSON 序列化）。"""
        with self._lock:
            namespace = self._read_namespace(plugin_name)
            namespace[key] = value
            return self._write_namespace(plugin_name, namespace)

    def delete(self, plugin_name: str, key: str, ctx: Dict[str, Any]) -> bool:
        """删除 key；key 不存在返回 False。"""
        with self._lock:
            namespace = self._read_namespace(plugin_name)
            if key not in namespace:
                return False
            del namespace[key]
            return self._write_namespace(plugin_name, namespace)

    def list_keys(self, plugin_name: str, ctx: Dict[str, Any]) -> List[str]:
        """列出该插件的全部 key（升序）。"""
        return sorted(self._read_namespace(plugin_name).keys())


@dataclass
class ContextStore:
    """插件注册的上下文存储后端定义。"""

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


class PluginContextRegistry:
    """插件上下文数据注册表（进程内全局单例）。

    维护「后端 ID -> ContextStore」映射，提供注册、查询、撤销、目录加载，
    以及面向插件的「读取 / 写入 / 删除 / 列举 key」统一接口（含命名空间
    隔离、默认后端选择与 fail-open 降级）。
    """

    _instance: Optional["PluginContextRegistry"] = None

    def __init__(self) -> None:
        self._stores: Dict[str, ContextStore] = {}
        # 后端 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_store_sources: Dict[str, str] = {}
        self._builtin = JsonContextStore()
        self._lock = threading.RLock()

    @classmethod
    def instance(cls) -> "PluginContextRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = PluginContextRegistry()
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
        """注册单个上下文存储后端。

        参数:
            store_id: 后端 ID（需全局唯一，重名后者覆盖前者）
            handlers: 能力函数字典，键为 ``get`` / ``set`` / ``delete`` /
                ``list_keys``，值为可调用对象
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
        self._stores[store_id] = ContextStore(
            id=store_id,
            handlers=cleaned,
            priority=priority_int,
            is_default=bool(is_default),
            description=description,
            plugin=plugin,
        )
        # 来源插件始终记录（含 None），重载时据此撤销「来源未知」的后端
        self._plugin_store_sources[store_id] = plugin or ""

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
    def get_store(self, store_id: str) -> Optional[ContextStore]:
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

    def _sorted_stores(self) -> List[ContextStore]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._stores.values(), key=lambda s: (s.priority, s.id))

    def _default_candidates(self) -> List[ContextStore]:
        """返回声明为默认存储的插件后端（已排序）。"""
        return [s for s in self._sorted_stores() if s.is_default]

    def default_store(self) -> Optional[ContextStore]:
        """返回当前生效的默认插件后端；无插件默认后端时返回 ``None``。"""
        candidates = self._default_candidates()
        if not candidates:
            return None
        if len(candidates) > 1:
            self._warn(
                "⚠ 检测到多个上下文存储后端声明为默认（"
                + ", ".join(s.id for s in candidates)
                + f"），已按优先级选用 {candidates[0].id}"
            )
        return candidates[0]

    def effective_default_id(self) -> str:
        """返回生效的默认后端 ID（无插件默认后端时为内置 JSON 后端）。"""
        store = self.default_store()
        return store.id if store is not None else BUILTIN_STORE_ID

    # ------------------------------------------------------------------
    # 面向插件的 KV 接口（命名空间隔离 + fail-open 降级）
    # ------------------------------------------------------------------
    @staticmethod
    def _warn(message: str) -> None:
        """输出告警（失败不影响主流程）。"""
        try:
            from jarvis.jarvis_utils.output import PrettyOutput

            PrettyOutput.auto_print(message)
        except Exception:
            pass

    @staticmethod
    def _builtin_ctx(plugin_name: str, ctx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        context = dict(ctx or {})
        context.setdefault("plugin_name", plugin_name)
        context.setdefault("data_dir", str(_context_root()))
        return context

    def _call(
        self, store: ContextStore, capability: str, args: tuple
    ) -> Any:
        """调用后端的某个能力；未实现或异常时返回 ``None``。"""
        handler = store.get_handler(capability)
        if handler is None:
            return None
        try:
            return handler(*args)
        except Exception as e:
            self._warn(f"⚠ 上下文存储后端 {store.id} 的 {capability} 执行失败: {e}")
            return None

    def get(
        self,
        plugin_name: str,
        key: str,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """读取插件上下文数据；不存在或失败返回 ``None``。"""
        name = _validate_plugin_name(plugin_name)
        k = _validate_key(key)
        context = self._builtin_ctx(name, ctx)
        store = self.default_store()
        if store is None:
            return self._builtin.get(name, k, context)
        if not store.supports(CAP_GET):
            return self._builtin.get(name, k, context)
        result = self._call(store, CAP_GET, (name, k, context))
        if result is not None:
            return result
        return self._builtin.get(name, k, context)

    def set(
        self,
        plugin_name: str,
        key: str,
        value: Any,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """写入插件上下文数据；返回是否成功。"""
        name = _validate_plugin_name(plugin_name)
        k = _validate_key(key)
        context = self._builtin_ctx(name, ctx)
        store = self.default_store()
        if store is None or not store.supports(CAP_SET):
            return self._builtin.set(name, k, value, context)
        result = self._call(store, CAP_SET, (name, k, value, context))
        ok = isinstance(result, bool) and result
        if not ok:
            self._warn(
                f"⚠ 上下文存储后端 {store.id} 写入失败，已降级到内置 JSON 存储"
            )
            ok = self._builtin.set(name, k, value, context)
        # 双写：其它后端 best-effort，失败仅告警
        for secondary in self._secondary_stores():
            self._call(secondary, CAP_SET, (name, k, value, context))
        return ok

    def delete(
        self,
        plugin_name: str,
        key: str,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """删除插件上下文数据；返回是否成功。"""
        name = _validate_plugin_name(plugin_name)
        k = _validate_key(key)
        context = self._builtin_ctx(name, ctx)
        store = self.default_store()
        if store is None or not store.supports(CAP_DELETE):
            return self._builtin.delete(name, k, context)
        result = self._call(store, CAP_DELETE, (name, k, context))
        ok = isinstance(result, bool) and result
        if not ok:
            ok = self._builtin.delete(name, k, context)
        for secondary in self._secondary_stores():
            self._call(secondary, CAP_DELETE, (name, k, context))
        return ok

    def list_keys(
        self,
        plugin_name: str,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """列出插件上下文数据的全部 key（升序）。"""
        name = _validate_plugin_name(plugin_name)
        context = self._builtin_ctx(name, ctx)
        store = self.default_store()
        if store is None or not store.supports(CAP_LIST):
            return self._builtin.list_keys(name, context)
        result = self._call(store, CAP_LIST, (name, context))
        if isinstance(result, list):
            return sorted(str(item) for item in result)
        if result is not None:
            self._warn(
                f"⚠ 上下文存储后端 {store.id} 的 list_keys 返回非法类型"
                f"（期望 list，实际 {type(result).__name__}），"
                f"已降级到内置 JSON 存储"
            )
        return self._builtin.list_keys(name, context)

    def _secondary_stores(self) -> List[ContextStore]:
        """返回需要参与双写的非默认后端（已排序）。"""
        default = self.default_store()
        default_id = default.id if default is not None else None
        return [s for s in self._sorted_stores() if s.id != default_id]

    # ------------------------------------------------------------------
    # 目录加载（plugin_context 扩展点）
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
        return f"jarvis_plugin_context_{safe_plugin}_{safe_stem}"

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

    def load_plugin_stores(self) -> None:
        """从插件声明的后端目录加载上下文存储后端。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_context_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_context_dirs():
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
                        registry.register_plugin_context(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(
                        f"⚠ 从 {file_path} 加载上下文存储后端失败: {e}"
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
        factory = getattr(module, "register_context_stores", None)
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
                    f"⚠ 上下文存储模块 {module_name} 工厂执行失败: {e}"
                )
            return registered
        store_meta = getattr(module, "CONTEXT_STORE", None)
        handlers = {
            capability: getattr(module, capability, None)
            for capability in _ALL_CAPS
        }
        handlers = {k: v for k, v in handlers.items() if callable(v)}
        if not isinstance(store_meta, dict) or not handlers:
            PrettyOutput.auto_print(
                f"⚠ 上下文存储模块 {module_name} 未定义 CONTEXT_STORE 字典与 "
                f"get/set/delete/list_keys 函数"
                f"（或 register_context_stores 工厂），已跳过"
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

        仅撤销后端注册，不删除插件已持久化的上下文数据。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for store_id in self.get_plugin_stores(plugin):
            if self.unregister(store_id):
                count += 1
        registry.clear_plugin_context(plugin)
        return count

    def reload_plugin_stores(self) -> None:
        """插件变更后免重启重载插件上下文存储后端（plugin_context 扩展点）。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        plugins = set(self._plugin_store_sources.values())
        for plugin_name in sorted(plugins):
            try:
                if plugin_name:
                    self.unregister_stores_by_plugin(plugin_name)
                else:
                    for store_id in [
                        sid
                        for sid, src in list(self._plugin_store_sources.items())
                        if not src
                    ]:
                        self.unregister(store_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 撤销插件 {plugin_name} 的上下文存储后端失败: {e}"
                )
        try:
            self.load_plugin_stores()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载上下文存储后端失败: {e}")

    def clear(self) -> None:
        """清空全部后端登记（主要用于测试隔离）。"""
        self._stores.clear()
        self._plugin_store_sources.clear()


def get_plugin_context_registry() -> PluginContextRegistry:
    """获取全局插件上下文数据注册表（便捷入口）。"""
    return PluginContextRegistry.instance()


def get_plugin_data(
    plugin_name: str, key: str, ctx: Optional[Dict[str, Any]] = None
) -> Any:
    """读取插件上下文数据（便捷入口，等价于 registry.get）。"""
    return PluginContextRegistry.instance().get(plugin_name, key, ctx)


def set_plugin_data(
    plugin_name: str,
    key: str,
    value: Any,
    ctx: Optional[Dict[str, Any]] = None,
) -> bool:
    """写入插件上下文数据（便捷入口，等价于 registry.set）。"""
    return PluginContextRegistry.instance().set(plugin_name, key, value, ctx)


def delete_plugin_data(
    plugin_name: str, key: str, ctx: Optional[Dict[str, Any]] = None
) -> bool:
    """删除插件上下文数据（便捷入口，等价于 registry.delete）。"""
    return PluginContextRegistry.instance().delete(plugin_name, key, ctx)


def list_plugin_data_keys(
    plugin_name: str, ctx: Optional[Dict[str, Any]] = None
) -> List[str]:
    """列出插件上下文数据的全部 key（便捷入口）。"""
    return PluginContextRegistry.instance().list_keys(plugin_name, ctx)


__all__ = [
    "BUILTIN_STORE_ID",
    "ContextStore",
    "JsonContextStore",
    "PluginContextRegistry",
    "delete_plugin_data",
    "get_plugin_context_registry",
    "get_plugin_data",
    "list_plugin_data_keys",
    "set_plugin_data",
]
