# -*- coding: utf-8 -*-
"""文件树目录监听管理器单元测试。

覆盖：注册/注销、引用计数、防抖合并、忽略规则、降级、shutdown 清理。
"""

import threading
import time

import pytest

from jarvis.jarvis_web_gateway.file_tree_watcher import (
    FileTreeWatchManager,
    _is_ignored_path,
)


class _Recorder:
    """收集 on_change 回调调用记录，供断言使用。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls = []

    def __call__(self, agent_id, dir_path, events) -> None:
        with self._lock:
            self.calls.append((agent_id, dir_path, list(events)))

    def wait_for_calls(self, count: int = 1, timeout: float = 3.0) -> bool:
        """等待至少 count 次回调，超时返回 False。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if len(self.calls) >= count:
                    return True
            time.sleep(0.02)
        with self._lock:
            return len(self.calls) >= count

    def reset(self) -> None:
        with self._lock:
            self.calls.clear()


@pytest.fixture
def manager_factory():
    """创建管理器并在测试结束后确保 shutdown，避免线程泄漏。"""
    created = []

    def _make(**kwargs):
        rec = _Recorder()
        mgr = FileTreeWatchManager(on_change=rec, **kwargs)
        created.append(mgr)
        return mgr, rec

    yield _make
    for mgr in created:
        mgr.shutdown()


# ----------------------------------------------------------------------
# 注册 / 注销 / 引用计数
# ----------------------------------------------------------------------
def test_watch_and_unwatch_basic(tmp_path, manager_factory):
    """watch 后 is_watching 为 True，unwatch 后为 False。"""
    mgr, _ = manager_factory()
    target = str(tmp_path)
    assert mgr.watch("agent-1", target) is True
    assert mgr.is_watching("agent-1", target) is True
    assert mgr.active_count() == 1

    mgr.unwatch("agent-1", target)
    assert mgr.is_watching("agent-1", target) is False
    assert mgr.active_count() == 0


def test_refcount_multiple_watch(tmp_path, manager_factory):
    """重复 watch 两次，unwatch 一次后仍监听，再 unwatch 才停止。"""
    mgr, _ = manager_factory()
    target = str(tmp_path)

    assert mgr.watch("agent-1", target) is True
    assert mgr.watch("agent-1", target) is True
    assert mgr.get_refcount("agent-1", target) == 2

    mgr.unwatch("agent-1", target)
    assert mgr.is_watching("agent-1", target) is True
    assert mgr.get_refcount("agent-1", target) == 1

    mgr.unwatch("agent-1", target)
    assert mgr.is_watching("agent-1", target) is False
    assert mgr.get_refcount("agent-1", target) == 0


def test_unwatch_unknown_is_noop(tmp_path, manager_factory):
    """注销未注册的目录不抛异常。"""
    mgr, _ = manager_factory()
    mgr.unwatch("agent-x", str(tmp_path))  # 不应抛异常
    assert mgr.active_count() == 0


def test_watch_nonexistent_dir_returns_false(tmp_path, manager_factory):
    """目录不存在时 watch 返回 False 且不抛异常。"""
    mgr, _ = manager_factory()
    assert mgr.watch("agent-1", str(tmp_path / "not-exists")) is False
    assert mgr.active_count() == 0


def test_watch_empty_args_returns_false(manager_factory):
    """agent_id 或 dir_path 为空时返回 False。"""
    mgr, _ = manager_factory()
    assert mgr.watch("", "/tmp") is False
    assert mgr.watch("agent-1", "") is False


def test_same_dir_different_agents_are_independent(tmp_path, manager_factory):
    """不同 Agent 监听同一目录互不影响，各自计数独立。"""
    mgr, _ = manager_factory()
    target = str(tmp_path)
    assert mgr.watch("agent-1", target) is True
    assert mgr.watch("agent-2", target) is True
    assert mgr.active_count() == 2

    mgr.unwatch("agent-1", target)
    assert mgr.is_watching("agent-1", target) is False
    assert mgr.is_watching("agent-2", target) is True


# ----------------------------------------------------------------------
# 真实文件事件
# ----------------------------------------------------------------------
def test_created_file_triggers_callback(tmp_path, manager_factory):
    """新建文件应触发回调，事件含 created 与文件名。"""
    mgr, rec = manager_factory(debounce_seconds=0.05)
    target = str(tmp_path)
    assert mgr.watch("agent-1", target) is True

    (tmp_path / "hello.txt").write_text("x", encoding="utf-8")

    assert rec.wait_for_calls(1), "未收到文件变化回调"
    agent_id, dir_path, events = rec.calls[0]
    assert agent_id == "agent-1"
    assert dir_path == target
    names = {e["name"] for e in events}
    assert "hello.txt" in names


def test_debounce_merges_events(tmp_path, manager_factory):
    """短时间内多次事件只触发一次回调（防抖合并）。"""
    mgr, rec = manager_factory(debounce_seconds=0.4)
    target = str(tmp_path)
    assert mgr.watch("agent-1", target) is True

    # 快速连续创建多个文件，应落在同一个防抖窗口内
    for i in range(5):
        (tmp_path / f"f{i}.txt").write_text("x", encoding="utf-8")

    assert rec.wait_for_calls(1), "未收到回调"
    # 再等一段时间，确认没有额外回调（合并成功）
    time.sleep(0.6)
    assert len(rec.calls) == 1, f"防抖失效，收到 {len(rec.calls)} 次回调"
    names = {e["name"] for e in rec.calls[0][2]}
    assert len(names) >= 2, f"事件未合并，实际事件：{names}"


def test_no_callback_after_unwatch(tmp_path, manager_factory):
    """注销后不再收到回调。"""
    mgr, rec = manager_factory(debounce_seconds=0.05)
    target = str(tmp_path)
    assert mgr.watch("agent-1", target) is True
    mgr.unwatch("agent-1", target)

    (tmp_path / "after.txt").write_text("x", encoding="utf-8")
    time.sleep(0.4)
    assert rec.calls == []


# ----------------------------------------------------------------------
# 忽略规则
# ----------------------------------------------------------------------
def test_is_ignored_path_detects_noise_dirs():
    """噪声目录内的路径应被判定为忽略。

    注意语义：只判断事件路径的**直接父目录**名。单层监听下事件路径必然是
    监听根目录的直接子项，因此 ``/a/node_modules`` 本身会被忽略（父目录是
    ``/a``，不命中），但其内部文件 ``/a/node_modules/x.js`` 的父目录是
    ``node_modules``，命中忽略表。深层路径（如 pkg/index.js）不在单层监听的
    事件范围内，不参与判断。
    """
    assert _is_ignored_path("/a/.git/HEAD") is True
    assert _is_ignored_path("/a/node_modules/index.js") is True
    assert _is_ignored_path("/a/__pycache__/x.pyc") is True
    assert _is_ignored_path("/a/.venv/pyvenv.cfg") is True
    assert _is_ignored_path("/a/dist/bundle.js") is True
    assert _is_ignored_path("/a/build/out.o") is True
    assert _is_ignored_path("/a/.mypy_cache/x.json") is True
    assert _is_ignored_path("/a/.pytest_cache/v") is True
    # 噪声目录本身（作为监听根的直接子项）不应被忽略，否则用户看不到它
    assert _is_ignored_path("/a/node_modules") is False
    assert _is_ignored_path("/a/.git") is False


def test_is_ignored_path_allows_normal_dirs():
    """普通目录不应被忽略。"""
    assert _is_ignored_path("/a/src/main.py") is False
    assert _is_ignored_path("/a/README.md") is False


def test_ignored_dir_events_not_emitted(tmp_path, manager_factory):
    """监听普通目录时，其下 .git 子目录内部变化不触发回调。"""
    mgr, rec = manager_factory(debounce_seconds=0.05)
    target = str(tmp_path)
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    assert mgr.watch("agent-1", target) is True

    # .git 内部变化：路径父目录是 .git，应被忽略
    (git_dir / "HEAD").write_text("ref: x", encoding="utf-8")
    time.sleep(0.4)
    assert rec.calls == [], f".git 内部事件不应回调，实际：{rec.calls}"


def test_watching_noise_dir_directly_still_works(tmp_path, manager_factory):
    """用户主动监听 .git 目录本身时，其内部事件应正常回调（放行）。"""
    mgr, rec = manager_factory(debounce_seconds=0.05)
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    assert mgr.watch("agent-1", str(git_dir)) is True

    (git_dir / "HEAD").write_text("ref: x", encoding="utf-8")
    assert rec.wait_for_calls(1), "直接监听 .git 时事件被误忽略"


# ----------------------------------------------------------------------
# 降级
# ----------------------------------------------------------------------
def test_schedule_oserror_degrades_gracefully(tmp_path, manager_factory, monkeypatch):
    """observer.schedule 抛 OSError 时 watch 返回 False 且不抛异常。"""
    mgr, _ = manager_factory()

    class _FailingObserver:
        daemon = True

        def start(self):
            return None

        def schedule(self, *args, **kwargs):
            raise OSError("inotify watch limit reached")

        def unschedule(self, *args, **kwargs):
            return None

        def stop(self):
            return None

        def join(self, timeout=None):
            return None

    monkeypatch.setattr(
        "jarvis.jarvis_web_gateway.file_tree_watcher.Observer",
        lambda *a, **k: _FailingObserver(),
    )

    assert mgr.watch("agent-1", str(tmp_path)) is False
    assert mgr.is_watching("agent-1", str(tmp_path)) is False
    assert mgr.active_count() == 0


# ----------------------------------------------------------------------
# shutdown
# ----------------------------------------------------------------------
def test_shutdown_clears_state(tmp_path, manager_factory):
    """shutdown 后内部状态清空。"""
    mgr, _ = manager_factory()
    assert mgr.watch("agent-1", str(tmp_path)) is True
    assert mgr.active_count() == 1

    mgr.shutdown()
    assert mgr.active_count() == 0
    assert mgr.is_watching("agent-1", str(tmp_path)) is False


def test_unwatch_all_by_agent(tmp_path, manager_factory):
    """unwatch_all 指定 agent 时只清该 Agent 的监听。"""
    d1 = tmp_path / "d1"
    d2 = tmp_path / "d2"
    d1.mkdir()
    d2.mkdir()
    mgr, _ = manager_factory()
    mgr.watch("agent-1", str(d1))
    mgr.watch("agent-2", str(d2))
    assert mgr.active_count() == 2

    mgr.unwatch_all("agent-1")
    assert mgr.is_watching("agent-1", str(d1)) is False
    assert mgr.is_watching("agent-2", str(d2)) is True


def test_callback_exception_does_not_break_watcher(tmp_path):
    """回调抛异常不应影响后续事件处理。"""
    calls = []

    def bad_callback(agent_id, dir_path, events):
        calls.append(1)
        raise RuntimeError("boom")

    mgr = FileTreeWatchManager(on_change=bad_callback, debounce_seconds=0.05)
    try:
        assert mgr.watch("agent-1", str(tmp_path)) is True
        (tmp_path / "a.txt").write_text("x", encoding="utf-8")
        deadline = time.time() + 3.0
        while time.time() < deadline and not calls:
            time.sleep(0.02)
        assert calls, "回调未被调用"
        # 管理器仍可用
        assert mgr.is_watching("agent-1", str(tmp_path)) is True
    finally:
        mgr.shutdown()
