# -*- coding: utf-8 -*-
"""session_stores 扩展点（Issue #383）测试。

覆盖：
- 后端注册 / 查询 / 撤销 / 优先级排序 / 默认后端选择
- 多后端并存（双写）与默认后端失败时的 fail-open 降级
- 非法返回值隔离（load 非 dict / list_sessions 非 list）
- 目录加载（STORE + 函数约定 / register_session_stores 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何后端时行为与引入前一致（零开销、走内置 JSON）
- SessionManager 集成：保存 / 列举 / 读取 / 恢复 / 清理删除
"""

import json
import textwrap

import pytest

from jarvis.jarvis_agent.session_manager import SessionManager
from jarvis.jarvis_agent.session_stores import (
    BUILTIN_STORE_ID,
    SessionStoreRegistry,
    build_store_context,
)
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空后端注册表与插件登记，保证测试隔离。"""
    SessionStoreRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    SessionStoreRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个后端模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _patch_dirs(monkeypatch, directory):
    """把插件会话存储后端目录配置指向测试目录。"""
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_session_store_dirs",
        lambda: [str(directory)],
    )


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_query():
    """注册后可按 ID 查询，并出现在列表中。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: True}, description="PG")
    store = registry.get("pg")
    assert store is not None
    assert store.id == "pg"
    assert store.supports("save")
    assert not store.supports("load")
    listed = registry.list_stores()
    assert listed[0]["id"] == "pg"
    assert listed[0]["capabilities"] == ["save"]
    assert listed[0]["description"] == "PG"


def test_unregister():
    """撤销后查询不到，重复撤销返回 False。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: True})
    assert registry.unregister("pg") is True
    assert registry.get("pg") is None
    assert registry.unregister("pg") is False


def test_non_callable_handlers_are_dropped():
    """非可调用能力被丢弃，不视为已实现。"""
    registry = SessionStoreRegistry.instance()
    registry.register("bad", {"save": "not-callable", "load": lambda *a: None})
    store = registry.get("bad")
    assert store is not None
    assert not store.supports("save")
    assert store.supports("load")


def test_priority_sorting():
    """list_stores 按 priority 升序、ID 升序排列。"""
    registry = SessionStoreRegistry.instance()
    registry.register("b", {"save": lambda *a: True}, priority=50)
    registry.register("a", {"save": lambda *a: True}, priority=50)
    registry.register("c", {"save": lambda *a: True}, priority=10)
    assert [s["id"] for s in registry.list_stores()] == ["c", "a", "b"]


def test_invalid_priority_falls_back():
    """非法 priority 退化为 100。"""
    registry = SessionStoreRegistry.instance()
    registry.register("x", {"save": lambda *a: True}, priority="bad")
    store = registry.get("x")
    assert store is not None
    assert store.priority == 100


def test_get_plugin_stores():
    """按插件名查询其注册的后端 ID。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: True}, plugin="p1")
    registry.register("redis", {"save": lambda *a: True}, plugin="p1")
    registry.register("s3", {"save": lambda *a: True}, plugin="p2")
    assert registry.get_plugin_stores("p1") == ["pg", "redis"]
    assert registry.get_plugin_stores("p2") == ["s3"]
    assert registry.get_plugin_stores("nope") == []


# ----------------------------------------------------------------------
# 默认后端选择
# ----------------------------------------------------------------------
def test_no_plugin_default_uses_builtin():
    """无插件默认后端时生效默认 ID 为内置 JSON 后端。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: True})
    assert registry.default_store() is None
    assert registry.effective_default_id() == BUILTIN_STORE_ID


def test_plugin_default_selected():
    """插件声明 is_default 后成为生效默认后端。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: True}, is_default=True)
    assert registry.effective_default_id() == "pg"


def test_multiple_defaults_resolved_by_priority():
    """多个后端声明默认时按 priority 最小者生效。"""
    registry = SessionStoreRegistry.instance()
    registry.register("slow", {"save": lambda *a: True}, is_default=True, priority=200)
    registry.register("fast", {"save": lambda *a: True}, is_default=True, priority=10)
    assert registry.effective_default_id() == "fast"


# ----------------------------------------------------------------------
# 统一下发接口：save / load / list_sessions / delete
# ----------------------------------------------------------------------
def test_save_without_plugin_default_uses_builtin():
    """无插件默认后端时 save 只调用内置回调。"""
    registry = SessionStoreRegistry.instance()
    calls = []
    ok = registry.save(
        "s1", {"messages": []}, {}, builtin_save=lambda: calls.append(1) or True
    )
    assert ok is True
    assert calls == [1]


def test_save_delegates_to_plugin_default():
    """有插件默认后端时 save 交给插件后端，内置回调不被调用。"""
    registry = SessionStoreRegistry.instance()
    saved = []
    registry.register(
        "pg",
        {"save": lambda sid, data, ctx: saved.append((sid, data)) or True},
        is_default=True,
    )
    builtin_calls = []
    ok = registry.save(
        "s1", {"messages": []}, {}, builtin_save=lambda: builtin_calls.append(1) or True
    )
    assert ok is True
    assert saved == [("s1", {"messages": []})]
    assert builtin_calls == []


def test_save_fail_open_falls_back_to_builtin():
    """插件默认后端保存失败时降级到内置 JSON（fail-open）。"""
    registry = SessionStoreRegistry.instance()

    def _boom(sid, data, ctx):
        raise RuntimeError("db down")

    registry.register("pg", {"save": _boom}, is_default=True)
    builtin_calls = []
    ok = registry.save(
        "s1", {}, {}, builtin_save=lambda: builtin_calls.append(1) or True
    )
    assert ok is True
    assert builtin_calls == [1]


def test_save_returns_false_when_both_fail():
    """插件后端与内置后端都失败时返回 False。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: False}, is_default=True)
    ok = registry.save("s1", {}, {}, builtin_save=lambda: False)
    assert ok is False


def test_save_dual_writes_secondary_stores():
    """非默认后端参与双写，失败不影响主流程。"""
    registry = SessionStoreRegistry.instance()
    primary = []
    backup = []

    def _boom(*a):
        raise RuntimeError("backup down")

    registry.register(
        "pg", {"save": lambda *a: primary.append(a[0]) or True}, is_default=True
    )
    registry.register("s3", {"save": lambda *a: backup.append(a[0]) or True})
    registry.register("broken", {"save": _boom})
    ok = registry.save("s1", {}, {})
    assert ok is True
    assert primary == ["s1"]
    assert backup == ["s1"]


def test_load_falls_back_when_none():
    """默认后端 load 返回 None 时回落到内置读取。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"load": lambda sid, ctx: None}, is_default=True)
    data = registry.load("s1", {}, builtin_load=lambda: {"messages": [1]})
    assert data == {"messages": [1]}


def test_load_isolates_invalid_type():
    """默认后端 load 返回非法类型时隔离并回落内置。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"load": lambda sid, ctx: "oops"}, is_default=True)
    data = registry.load("s1", {}, builtin_load=lambda: {"messages": [2]})
    assert data == {"messages": [2]}


def test_load_returns_plugin_data():
    """默认后端 load 返回 dict 时直接采用。"""
    registry = SessionStoreRegistry.instance()
    registry.register(
        "pg", {"load": lambda sid, ctx: {"messages": ["from-pg"]}}, is_default=True
    )
    data = registry.load("s1", {}, builtin_load=lambda: {"messages": ["builtin"]})
    assert data == {"messages": ["from-pg"]}


def test_list_sessions_isolates_invalid_type():
    """list_sessions 返回非法类型时回落内置。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"list_sessions": lambda ctx: {"a": 1}}, is_default=True)
    result = registry.list_sessions({}, builtin_list=lambda: [{"id": "b"}])
    assert result == [{"id": "b"}]


def test_list_sessions_filters_non_dict_items():
    """list_sessions 返回列表时过滤掉非 dict 元素。"""
    registry = SessionStoreRegistry.instance()
    registry.register(
        "pg", {"list_sessions": lambda ctx: [{"id": "a"}, "bad", 3]}, is_default=True
    )
    assert registry.list_sessions({}) == [{"id": "a"}]


def test_delete_dual_writes():
    """删除同时作用于默认后端与其它后端。"""
    registry = SessionStoreRegistry.instance()
    deleted = []
    registry.register(
        "pg",
        {"delete": lambda sid, ctx: deleted.append(("pg", sid)) or True},
        is_default=True,
    )
    registry.register(
        "s3", {"delete": lambda sid, ctx: deleted.append(("s3", sid)) or True}
    )
    assert registry.delete("s1", {}) is True
    assert ("pg", "s1") in deleted
    assert ("s3", "s1") in deleted


def test_delete_fail_open_falls_back_to_builtin():
    """默认后端删除失败时降级到内置删除。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"delete": lambda sid, ctx: False}, is_default=True)
    builtin = []
    ok = registry.delete("s1", {}, builtin_delete=lambda: builtin.append(1) or True)
    assert ok is True
    assert builtin == [1]


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_stores_from_directory(tmp_path, monkeypatch):
    """按 STORE + 函数约定从目录加载后端。"""
    module = _write_module(
        tmp_path / "stores",
        "pg_store.py",
        """
        STORE = {"id": "pg", "priority": 10, "is_default": True, "description": "PG"}

        def save(session_id, data, ctx):
            return True

        def load(session_id, ctx):
            return {"messages": []}

        def list_sessions(ctx):
            return []

        def delete(session_id, ctx):
            return True
        """,
    )
    assert module.exists()
    _patch_dirs(monkeypatch, tmp_path / "stores")
    registry = SessionStoreRegistry.instance()
    registry.load_plugin_stores()
    store = registry.get("pg")
    assert store is not None
    assert store.priority == 10
    assert store.is_default is True
    assert store.description == "PG"
    assert store.supports("save")
    assert store.supports("load")
    assert store.supports("list_sessions")
    assert store.supports("delete")


def test_load_plugin_stores_factory(tmp_path, monkeypatch):
    """按 register_session_stores 工厂从目录加载多个后端。"""
    _write_module(
        tmp_path / "stores",
        "multi.py",
        """
        def _save(session_id, data, ctx):
            return True

        def register_session_stores():
            return [
                ("pg", {"save": _save}, 20, True, "PG"),
                ("s3", {"save": _save}, 30, False, "S3"),
            ]
        """,
    )
    _patch_dirs(monkeypatch, tmp_path / "stores")
    registry = SessionStoreRegistry.instance()
    registry.load_plugin_stores()
    assert registry.get("pg") is not None
    assert registry.get("pg").is_default is True
    assert registry.get("s3") is not None
    assert registry.get("s3").priority == 30


def test_load_plugin_stores_skips_invalid_module(tmp_path, monkeypatch):
    """缺少 STORE 与能力的模块被跳过，不影响其它模块。"""
    _write_module(
        tmp_path / "stores",
        "broken.py",
        """
        STORE = {"id": "broken"}
        """,
    )
    _write_module(
        tmp_path / "stores",
        "ok.py",
        """
        STORE = {"id": "ok"}

        def save(session_id, data, ctx):
            return True
        """,
    )
    _patch_dirs(monkeypatch, tmp_path / "stores")
    registry = SessionStoreRegistry.instance()
    registry.load_plugin_stores()
    assert registry.get("broken") is None
    assert registry.get("ok") is not None


def test_load_plugin_stores_isolates_exception(tmp_path, monkeypatch):
    """模块抛异常时被隔离，不影响其它模块。"""
    _write_module(
        tmp_path / "stores",
        "boom.py",
        """
        raise RuntimeError("boom")
        """,
    )
    _write_module(
        tmp_path / "stores",
        "ok.py",
        """
        STORE = {"id": "ok"}

        def save(session_id, data, ctx):
            return True
        """,
    )
    _patch_dirs(monkeypatch, tmp_path / "stores")
    registry = SessionStoreRegistry.instance()
    registry.load_plugin_stores()
    assert registry.get("ok") is not None


def test_reload_plugin_stores_unregisters_old(tmp_path, monkeypatch):
    """重载时先撤销旧后端，再按最新声明重新加载。"""
    stores_dir = tmp_path / "stores"
    _write_module(
        stores_dir,
        "pg.py",
        """
        STORE = {"id": "pg"}

        def save(session_id, data, ctx):
            return True
        """,
    )
    _patch_dirs(monkeypatch, stores_dir)
    registry = SessionStoreRegistry.instance()
    registry.load_plugin_stores()
    assert registry.get("pg") is not None
    # 删除模块文件后重载，旧后端应被撤销
    (stores_dir / "pg.py").unlink()
    registry.reload_plugin_stores()
    assert registry.get("pg") is None


def test_plugin_registry_registration_and_revoke(tmp_path, monkeypatch):
    """加载时登记到 PluginRegistry，撤销时精确移除。"""
    plugin_dir = tmp_path / "plugins" / "myplugin" / "stores"
    _write_module(
        plugin_dir,
        "pg.py",
        """
        STORE = {"id": "pg"}

        def save(session_id, data, ctx):
            return True
        """,
    )
    _patch_dirs(monkeypatch, plugin_dir)
    registry = SessionStoreRegistry.instance()
    registry.load_plugin_stores()
    plugin_registry = PluginRegistry.instance()
    assert plugin_registry.get_plugin_session_stores("myplugin") == ["pg"]
    assert plugin_registry.has_plugin("myplugin")
    plugin_registry.set_session_store_revoker(registry.unregister_stores_by_plugin)
    result = plugin_registry.revoke_plugin("myplugin")
    assert result["session_stores"] == 1
    assert registry.get("pg") is None


# ----------------------------------------------------------------------
# 上下文构造
# ----------------------------------------------------------------------
def test_build_store_context_without_agent():
    """无 agent 时上下文字段降级为空值。"""
    ctx = build_store_context(None, "/tmp/sessions")
    assert ctx["agent"] is None
    assert ctx["agent_name"] == ""
    assert ctx["session_dir"] == "/tmp/sessions"
    assert "cwd" in ctx


def test_build_store_context_with_agent():
    """有 agent 时取 agent 名称。"""

    class _Agent:
        name = "demo"
        session_id = "sid-1"

    ctx = build_store_context(_Agent(), "/tmp/s")
    assert ctx["agent_name"] == "demo"
    assert ctx["session_id"] == "sid-1"


# ----------------------------------------------------------------------
# SessionManager 集成
# ----------------------------------------------------------------------
class _FakeModel:
    """最小模型替身：只支持消息读写。"""

    platform_type = "normal"

    def __init__(self, messages=None):
        self._messages = list(messages or [])

    def get_messages(self):
        return list(self._messages)

    def set_messages(self, messages):
        self._messages = list(messages or [])

    def restore(self, file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        self._messages = list(state.get("messages") or [])
        return True

    def _get_platform_max_input_token_count(self):
        return 10**9


def _make_manager(tmp_path, monkeypatch, messages=None):
    """在 tmp_path 下构造 SessionManager（cwd 指向 tmp_path）。"""
    monkeypatch.chdir(tmp_path)
    manager = SessionManager(_FakeModel(messages), "demo_agent", agent=None)
    manager.non_interactive = True
    return manager


def test_save_session_without_plugin_store_keeps_builtin(tmp_path, monkeypatch):
    """无插件后端时 save_session 行为不变：写入 .jarvis/sessions。"""
    manager = _make_manager(
        tmp_path, monkeypatch, [{"role": "user", "content": "hello"}]
    )
    manager.current_session_name = "测试会话"
    assert manager.save_session() is True
    session_dir = tmp_path / ".jarvis" / "sessions"
    files = list(session_dir.glob("*saved_session_demo_agent_*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["messages"][0]["content"] == "hello"


def test_save_session_syncs_to_plugin_store(tmp_path, monkeypatch):
    """有插件默认后端时 save_session 同步写入该后端。"""
    registry = SessionStoreRegistry.instance()
    saved = []
    registry.register(
        "pg",
        {"save": lambda sid, data, ctx: saved.append((sid, data)) or True},
        is_default=True,
    )
    manager = _make_manager(
        tmp_path, monkeypatch, [{"role": "user", "content": "hello"}]
    )
    manager.current_session_name = "测试会话"
    assert manager.save_session() is True
    assert len(saved) == 1
    session_id, data = saved[0]
    assert session_id.endswith(".json")
    assert data["messages"][0]["content"] == "hello"
    # 内置 JSON 仍然落盘（双写）
    assert list((tmp_path / ".jarvis" / "sessions").glob("*.json"))


def test_save_session_fail_open_when_plugin_store_raises(tmp_path, monkeypatch):
    """插件后端抛异常时 save_session 仍成功（fail-open）。"""

    def _boom(sid, data, ctx):
        raise RuntimeError("db down")

    SessionStoreRegistry.instance().register("pg", {"save": _boom}, is_default=True)
    manager = _make_manager(
        tmp_path, monkeypatch, [{"role": "user", "content": "hello"}]
    )
    manager.current_session_name = "测试会话"
    assert manager.save_session() is True
    assert list((tmp_path / ".jarvis" / "sessions").glob("*.json"))


def test_parse_session_files_uses_plugin_list(tmp_path, monkeypatch):
    """插件默认后端实现 list_sessions 时，列举结果来自后端。"""
    registry = SessionStoreRegistry.instance()
    registry.register(
        "pg",
        {
            "list_sessions": lambda ctx: [
                {
                    "id": "remote-1",
                    "name": "远程会话",
                    "timestamp": "20260101_000000",
                    "commit_status": "no_commit",
                    "auto_save": False,
                }
            ]
        },
        is_default=True,
    )
    manager = _make_manager(tmp_path, monkeypatch)
    sessions = manager._parse_session_files()
    assert len(sessions) == 1
    assert sessions[0][0] == "remote-1"
    assert sessions[0][2] == "远程会话"


def test_parse_session_files_falls_back_without_list(tmp_path, monkeypatch):
    """插件默认后端未实现 list_sessions 时回落内置扫描。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"save": lambda *a: True}, is_default=True)
    manager = _make_manager(
        tmp_path, monkeypatch, [{"role": "user", "content": "hello"}]
    )
    manager.current_session_name = "测试会话"
    manager.save_session()
    sessions = manager._parse_session_files()
    assert len(sessions) == 1
    assert sessions[0][0].endswith(".json")


def test_restore_messages_from_plugin_store(tmp_path, monkeypatch):
    """插件默认后端实现 load 时，恢复消息来自后端数据。"""
    registry = SessionStoreRegistry.instance()
    registry.register(
        "pg",
        {"load": lambda sid, ctx: {"messages": [{"role": "user", "content": "远程"}]}},
        is_default=True,
    )
    manager = _make_manager(tmp_path, monkeypatch)
    assert manager._restore_messages_into_model("remote-1") is True
    assert manager.model.get_messages() == [{"role": "user", "content": "远程"}]


def test_restore_messages_falls_back_to_builtin(tmp_path, monkeypatch):
    """插件默认后端 load 返回 None 时回落到内置文件读取。"""
    registry = SessionStoreRegistry.instance()
    registry.register("pg", {"load": lambda sid, ctx: None}, is_default=True)
    manager = _make_manager(
        tmp_path, monkeypatch, [{"role": "user", "content": "hello"}]
    )
    manager.current_session_name = "测试会话"
    manager.save_session()
    session_file = manager.last_restored_session
    manager.model.set_messages([])
    assert manager._restore_messages_into_model(session_file) is True
    assert manager.model.get_messages()[0]["content"] == "hello"


def test_load_session_data_reads_plugin_store(tmp_path, monkeypatch):
    """load_session_data 优先读取插件默认后端。"""
    registry = SessionStoreRegistry.instance()
    registry.register(
        "pg",
        {"load": lambda sid, ctx: {"messages": [{"role": "user", "content": "x"}]}},
        is_default=True,
    )
    manager = _make_manager(tmp_path, monkeypatch)
    data = manager.load_session_data("remote-1")
    assert data["messages"][0]["content"] == "x"


def test_cleanup_deletes_from_plugin_store(tmp_path, monkeypatch):
    """保留策略触发删除时，同步删除插件后端中的会话。"""
    registry = SessionStoreRegistry.instance()
    deleted = []
    registry.register(
        "pg",
        {"delete": lambda sid, ctx: deleted.append(sid) or True},
        is_default=True,
    )
    manager = _make_manager(tmp_path, monkeypatch)
    session_dir = tmp_path / ".jarvis" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    # 造 12 个会话文件（超过保留上限 10）
    for i in range(12):
        path = session_dir / f"会话{i}_saved_session_demo_agent_2026010{i}_000000.json"
        path.write_text("{}", encoding="utf-8")
    manager._cleanup_old_sessions(str(session_dir))
    assert len(deleted) == 2
