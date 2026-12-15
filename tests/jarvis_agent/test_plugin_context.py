# -*- coding: utf-8 -*-
"""plugin_context 扩展点（接口版本 1.10）测试。

覆盖：
- 内置 JSON 存储：get / set / delete / list_keys、按插件命名空间隔离
- 命名空间与 key 校验（非法插件名 / 空 key 拒绝）
- 后端注册 / 查询 / 撤销 / 优先级排序 / 默认后端选择
- 多后端并存（双写）与默认后端失败时的 fail-open 降级
- 非法返回值隔离（list_keys 非 list）
- 目录加载（CONTEXT_STORE + 函数约定 / register_context_stores 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销（撤销不删数据）
- 未注册任何后端时行为与内置 JSON 一致
- 能力清单 _build_plugin_capabilities 包含 plugin_context 项
"""
import json
import textwrap

import pytest

from jarvis.jarvis_agent.plugin_context import (
    BUILTIN_STORE_ID,
    PluginContextRegistry,
    delete_plugin_data,
    get_plugin_data,
    list_plugin_data_keys,
    set_plugin_data,
)
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空后端注册表与插件登记，保证测试隔离。"""
    PluginContextRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    PluginContextRegistry.instance().clear()
    PluginRegistry.instance().clear()


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """把数据目录隔离到临时目录，避免污染真实 ~/.jarvis。"""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    yield tmp_path


def _write_module(directory, name, source):
    """在目录下写一个后端模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _patch_dirs(monkeypatch, directory):
    """把插件上下文存储后端目录配置指向测试目录。"""
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_context_dirs",
        lambda: [str(directory)],
    )


# ----------------------------------------------------------------------
# 内置 JSON 存储
# ----------------------------------------------------------------------
def test_builtin_set_get_delete_list():
    reg = PluginContextRegistry.instance()
    assert reg.has_stores() is False
    assert reg.effective_default_id() == BUILTIN_STORE_ID

    assert reg.set("demo", "a", {"x": 1}) is True
    assert reg.set("demo", "b", [1, 2, 3]) is True
    assert reg.get("demo", "a") == {"x": 1}
    assert reg.get("demo", "b") == [1, 2, 3]
    assert reg.list_keys("demo") == ["a", "b"]

    assert reg.delete("demo", "a") is True
    assert reg.delete("demo", "a") is False
    assert reg.get("demo", "a") is None
    assert reg.list_keys("demo") == ["b"]


def test_builtin_persists_to_single_data_file(tmp_path):
    reg = PluginContextRegistry.instance()
    reg.set("demo", "k", "v")
    data_file = tmp_path / "plugin_context" / "data.json"
    assert data_file.exists()
    assert json.loads(data_file.read_text(encoding="utf-8")) == {
        "demo": {"k": "v"}
    }


def test_multiple_plugins_share_one_data_file(tmp_path):
    reg = PluginContextRegistry.instance()
    reg.set("plugin_a", "k", "a-value")
    reg.set("plugin_b", "k", "b-value")
    data_file = tmp_path / "plugin_context" / "data.json"
    assert json.loads(data_file.read_text(encoding="utf-8")) == {
        "plugin_a": {"k": "a-value"},
        "plugin_b": {"k": "b-value"},
    }
    # 写一个插件不影响另一个插件的数据
    reg.set("plugin_a", "k2", 2)
    assert reg.get("plugin_b", "k") == "b-value"
    assert json.loads(data_file.read_text(encoding="utf-8"))["plugin_b"] == {
        "k": "b-value"
    }


def test_namespace_isolation_between_plugins():
    reg = PluginContextRegistry.instance()
    reg.set("plugin_a", "k", "a-value")
    reg.set("plugin_b", "k", "b-value")
    assert reg.get("plugin_a", "k") == "a-value"
    assert reg.get("plugin_b", "k") == "b-value"
    assert reg.list_keys("plugin_a") == ["k"]
    reg.delete("plugin_a", "k")
    assert reg.get("plugin_b", "k") == "b-value"


def test_invalid_plugin_name_rejected():
    reg = PluginContextRegistry.instance()
    for bad in ("", "  ", "../evil", "a/b", "a\\b"):
        with pytest.raises(ValueError):
            reg.set(bad, "k", 1)
        with pytest.raises(ValueError):
            reg.get(bad, "k")


def test_invalid_key_rejected():
    reg = PluginContextRegistry.instance()
    with pytest.raises(ValueError):
        reg.set("demo", "", 1)
    with pytest.raises(ValueError):
        reg.get("demo", "   ")


def test_module_level_convenience_functions():
    assert set_plugin_data("demo", "k", 42) is True
    assert get_plugin_data("demo", "k") == 42
    assert list_plugin_data_keys("demo") == ["k"]
    assert delete_plugin_data("demo", "k") is True
    assert get_plugin_data("demo", "k") is None


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销 / 默认后端
# ----------------------------------------------------------------------
def test_register_and_query():
    reg = PluginContextRegistry.instance()
    reg.register("redis", {"get": lambda *a: None}, description="Redis")
    store = reg.get_store("redis")
    assert store is not None
    assert store.id == "redis"
    assert store.priority == 100
    assert store.supports("get") is True
    assert store.supports("set") is False
    assert reg.has_stores() is True
    assert reg.get_plugin_stores("demo") == []


def test_unregister():
    reg = PluginContextRegistry.instance()
    reg.register("redis", {"get": lambda *a: None})
    assert reg.unregister("redis") is True
    assert reg.unregister("redis") is False
    assert reg.has_stores() is False


def test_register_invalid_priority_falls_back_to_100():
    reg = PluginContextRegistry.instance()
    reg.register(
        "redis",
        {"get": lambda *a: None},
        priority="bad",  # ty: ignore[invalid-argument-type]
    )
    store = reg.get_store("redis")
    assert store is not None
    assert store.priority == 100


def test_list_stores_sorted_by_priority_then_id():
    reg = PluginContextRegistry.instance()
    reg.register("b", {"get": lambda *a: None}, priority=10)
    reg.register("a", {"get": lambda *a: None}, priority=10)
    reg.register("c", {"get": lambda *a: None}, priority=5)
    assert [s["id"] for s in reg.list_stores()] == ["c", "a", "b"]


def test_default_store_selection():
    reg = PluginContextRegistry.instance()
    reg.register("s1", {"get": lambda *a: None}, priority=10, is_default=True)
    reg.register("s2", {"get": lambda *a: None}, priority=5, is_default=True)
    default_store = reg.default_store()
    assert default_store is not None
    assert default_store.id == "s2"
    assert reg.effective_default_id() == "s2"


# ----------------------------------------------------------------------
# 自定义后端执行语义（双写 / 降级）
# ----------------------------------------------------------------------
def test_custom_default_backend_used():
    calls = []

    def _get(plugin, key, ctx):
        calls.append(("get", plugin, key))
        return "from-custom"

    def _set(plugin, key, value, ctx):
        calls.append(("set", plugin, key, value))
        return True

    reg = PluginContextRegistry.instance()
    reg.register(
        "custom",
        {"get": _get, "set": _set},
        is_default=True,
    )
    assert reg.get("demo", "k") == "from-custom"
    assert reg.set("demo", "k", 1) is True
    assert ("get", "demo", "k") in calls
    assert ("set", "demo", "k", 1) in calls


def test_custom_default_failure_falls_back_to_builtin():
    def _set(plugin, key, value, ctx):
        raise RuntimeError("boom")

    reg = PluginContextRegistry.instance()
    reg.register("custom", {"set": _set, "get": lambda *a: None}, is_default=True)
    assert reg.set("demo", "k", "v") is True
    # 降级写入了内置 JSON 存储
    assert reg._builtin.get("demo", "k", {}) == "v"


def test_custom_default_get_none_falls_back_to_builtin():
    reg = PluginContextRegistry.instance()
    reg.set("demo", "k", "builtin-value")
    reg.register("custom", {"get": lambda *a: None}, is_default=True)
    assert reg.get("demo", "k") == "builtin-value"


def test_custom_backend_list_keys_invalid_type_falls_back():
    reg = PluginContextRegistry.instance()
    reg.set("demo", "k", "v")
    reg.register(
        "custom",
        {"list_keys": lambda *a: "not-a-list"},
        is_default=True,
    )
    assert reg.list_keys("demo") == ["k"]


def test_secondary_backend_receives_double_write():
    written = []

    def _set(plugin, key, value, ctx):
        written.append((plugin, key, value))
        return True

    def _set_default(plugin, key, value, ctx):
        return True

    reg = PluginContextRegistry.instance()
    reg.register("default", {"set": _set_default}, is_default=True, priority=1)
    reg.register("secondary", {"set": _set}, priority=2)
    reg.set("demo", "k", "v")
    assert written == [("demo", "k", "v")]


def test_delete_and_list_with_custom_default():
    reg = PluginContextRegistry.instance()
    reg.register(
        "custom",
        {
            "delete": lambda *a: True,
            "list_keys": lambda *a: ["b", "a"],
        },
        is_default=True,
    )
    assert reg.delete("demo", "k") is True
    assert reg.list_keys("demo") == ["a", "b"]


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_stores_module_convention(tmp_path, monkeypatch):
    store_dir = tmp_path / "plugins" / "demo" / "context_stores"
    _write_module(
        store_dir,
        "my_store.py",
        """
        CONTEXT_STORE = {
            "id": "my_store", "priority": 5, "description": "demo",
            "is_default": True,
        }
        def get(plugin_name, key, ctx):
            return "custom:" + plugin_name + ":" + key
        def set(plugin_name, key, value, ctx):
            return True
        def delete(plugin_name, key, ctx):
            return True
        def list_keys(plugin_name, ctx):
            return ["a"]
        """,
    )
    _patch_dirs(monkeypatch, store_dir)
    reg = PluginContextRegistry.instance()
    reg.load_plugin_stores()
    store = reg.get_store("my_store")
    assert store is not None
    assert store.priority == 5
    assert store.plugin == "demo"
    assert reg.get("demo", "k") == "custom:demo:k"
    assert reg.list_keys("demo") == ["a"]


def test_load_plugin_stores_factory(tmp_path, monkeypatch):
    store_dir = tmp_path / "plugins" / "demo" / "context_stores"
    _write_module(
        store_dir,
        "factory.py",
        """
        def _get(plugin_name, key, ctx):
            return "v"
        def register_context_stores():
            return [("s_a", {"get": _get}, 3, True, "factory store")]
        """,
    )
    _patch_dirs(monkeypatch, store_dir)
    reg = PluginContextRegistry.instance()
    reg.load_plugin_stores()
    store = reg.get_store("s_a")
    assert store is not None
    assert store.priority == 3
    assert store.is_default is True
    assert store.description == "factory store"
    assert reg.effective_default_id() == "s_a"


def test_load_plugin_stores_skips_invalid_module(tmp_path, monkeypatch):
    store_dir = tmp_path / "plugins" / "demo" / "context_stores"
    _write_module(store_dir, "no_funcs.py", "X = 1\n")
    _patch_dirs(monkeypatch, store_dir)
    reg = PluginContextRegistry.instance()
    reg.load_plugin_stores()
    assert reg.has_stores() is False


def test_load_plugin_stores_isolates_exception(tmp_path, monkeypatch):
    store_dir = tmp_path / "plugins" / "demo" / "context_stores"
    _write_module(store_dir, "broken.py", "raise RuntimeError('bad')\n")
    _write_module(
        store_dir,
        "good.py",
        """
        CONTEXT_STORE = {"id": "good"}
        def get(plugin_name, key, ctx):
            return "ok"
        """,
    )
    _patch_dirs(monkeypatch, store_dir)
    reg = PluginContextRegistry.instance()
    reg.load_plugin_stores()
    assert reg.get_store("good") is not None
    assert reg.get_store("broken") is None


def test_reload_plugin_stores_unregisters_old(tmp_path, monkeypatch):
    store_dir = tmp_path / "plugins" / "demo" / "context_stores"
    _write_module(
        store_dir,
        "my_store.py",
        """
        CONTEXT_STORE = {"id": "my_store"}
        def get(plugin_name, key, ctx):
            return "x"
        """,
    )
    _patch_dirs(monkeypatch, store_dir)
    reg = PluginContextRegistry.instance()
    reg.load_plugin_stores()
    assert reg.get_store("my_store") is not None
    (store_dir / "my_store.py").unlink()
    reg.reload_plugin_stores()
    assert reg.get_store("my_store") is None


def test_plugin_registry_registration_and_revoke(tmp_path, monkeypatch):
    store_dir = tmp_path / "plugins" / "myplugin" / "context_stores"
    _write_module(
        store_dir,
        "my_store.py",
        """
        CONTEXT_STORE = {"id": "my_store"}
        def get(plugin_name, key, ctx):
            return "x"
        """,
    )
    _patch_dirs(monkeypatch, store_dir)
    reg = PluginContextRegistry.instance()
    reg.load_plugin_stores()
    plugin_registry = PluginRegistry.instance()
    assert plugin_registry.get_plugin_context_stores("myplugin") == ["my_store"]
    assert plugin_registry.has_plugin("myplugin")
    plugin_registry.set_plugin_context_revoker(reg.unregister_stores_by_plugin)
    result = plugin_registry.revoke_plugin("myplugin")
    assert result["plugin_context"] == 1
    assert reg.get_store("my_store") is None
    # 撤销后端注册不删除插件已持久化的数据
    reg.set("myplugin", "k", "v")
    assert reg.get("myplugin", "k") == "v"


# ----------------------------------------------------------------------
# 能力清单
# ----------------------------------------------------------------------
def test_build_plugin_capabilities_includes_plugin_context():
    from jarvis.jarvis_agent.utils import _build_plugin_capabilities

    caps = _build_plugin_capabilities(
        {"plugin_context": ["/tmp/plugins/demo/context_stores"]}
    )
    ctx_caps = [c for c in caps if c["type"] == "plugin_context"]
    assert len(ctx_caps) == 1
    assert "上下文" in ctx_caps[0]["name"]
