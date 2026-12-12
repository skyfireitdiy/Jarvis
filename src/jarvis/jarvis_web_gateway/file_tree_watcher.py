# -*- coding: utf-8 -*-
"""文件树目录监听管理器。

为什么需要它：
前端工作区目录树原先只在用户手动操作后刷新，外部变化（git checkout、
终端里 touch/rm、其他进程写文件）完全感知不到。轮询方案在空闲时也会
持续发请求，多 Agent 多目录时请求量线性增长，资源浪费明显。

本模块用内核 inotify（经 watchdog 封装）做事件驱动监听：
**只监听用户当前展开的目录**，单层非递归；前端展开时注册、折叠时注销，
空闲时零监听、零请求。

设计要点：
1. 单例 Observer：整个管理器共用一个 watchdog Observer 线程，避免每目录
   一个线程的开销。
2. 引用计数：同一 (agent_id, dir_path) 可能被多个前端连接/多次展开注册，
   计数归零才真正移除 OS watch。
3. 防抖：``npm install`` 之类操作会在毫秒级刷出上万事件，300ms 窗口内
   合并为一次回调，避免把前端刷爆。
4. 忽略规则：跳过 .git / node_modules 等噪声目录的**直接**事件。注意只判断
   事件所在目录的直接名称，不递归判断整条路径——用户可能就是要监听
   ``/home/x/.git`` 本身，此时应正常监听。
5. 降级：inotify 句柄耗尽（OSError）时记录 warning 并返回 False，
   不抛异常，原有手动刷新逻辑不受影响。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

logger = logging.getLogger(__name__)

# 防抖窗口（秒）：同一目录在该窗口内的事件合并为一次回调
DEFAULT_DEBOUNCE_SECONDS = 0.3

# 噪声目录名：这些目录内的直接事件不推送给前端。
# 只匹配事件所在目录的直接名称，不递归匹配整条路径。
IGNORED_DIR_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "dist",
        "build",
        ".mypy_cache",
        ".pytest_cache",
    }
)

def _is_ignored_path(path: str) -> bool:
    """判断事件路径是否位于噪声目录内。

    只检查事件所在目录（path 的父目录）的直接名称。若用户监听的目录本身
    就叫 ``.git``，那么事件路径是 ``/home/x/.git/HEAD``，其父目录名为
    ``.git``，按规则会被忽略——但这种情况用户是主动要看的，因此额外放行：
    当被监听目录自身名称命中忽略表时，不做过滤（由调用方传入 watch_root 判断）。
    """
    parent = os.path.dirname(path)
    if not parent:
        return False
    return os.path.basename(parent) in IGNORED_DIR_NAMES


class _DebouncedHandler(FileSystemEventHandler):
    """把 watchdog 事件转成统一格式并交给管理器做防抖聚合。"""

    def __init__(self, manager: "FileTreeWatchManager", key: Tuple[str, str], watch_root: str) -> None:
        super().__init__()
        self._manager = manager
        self._key = key
        self._watch_root = watch_root

    def _handle(self, event: FileSystemEvent, event_type: str) -> None:
        if getattr(event, "is_directory", False) and event_type == "modified":
            # 目录的 modified 事件通常是子项变化引起的噪声，目录增删已由
            # created/deleted 覆盖，这里跳过以减少无意义刷新。
            return
        path = str(getattr(event, "src_path", "") or "")
        if not path:
            return
        # 只处理监听根目录的直接子项（单层监听，双保险）
        if os.path.dirname(path) != self._watch_root:
            return
        # 忽略噪声目录：但若用户监听的目录自身就在噪声表里，则放行
        if os.path.basename(self._watch_root) not in IGNORED_DIR_NAMES and _is_ignored_path(path):
            return
        name = os.path.basename(path)
        if event_type == "moved":
            dest = str(getattr(event, "dest_path", "") or "")
            if dest:
                name = os.path.basename(dest)
        self._manager._on_raw_event(self._key, {"type": event_type, "name": name})

    def on_created(self, event: FileSystemEvent) -> None:
        self._handle(event, "created")

    def on_modified(self, event: FileSystemEvent) -> None:
        self._handle(event, "modified")

    def on_deleted(self, event: FileSystemEvent) -> None:
        self._handle(event, "deleted")

    def on_moved(self, event: FileSystemEvent) -> None:
        self._handle(event, "moved")


class FileTreeWatchManager:
    """文件树目录监听管理器（单层、引用计数、防抖）。

    典型用法::

        mgr = FileTreeWatchManager(on_change=callback)
        mgr.watch("agent-1", "/path/to/dir")
        ...
        mgr.unwatch("agent-1", "/path/to/dir")
        mgr.shutdown()
    """

    def __init__(
        self,
        on_change: Optional[Callable[[str, str, List[Dict[str, str]]], None]] = None,
        debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
    ) -> None:
        """初始化管理器。

        Args:
            on_change: 回调，签名 ``(agent_id, dir_path, events)``，events 每项形如
                ``{"type": "created"|"modified"|"deleted"|"moved", "name": "文件名"}``。
                回调在 watchdog 线程或防抖定时器线程中执行，实现方需自行保证
                线程安全（例如用 loop.call_soon_threadsafe 切回事件循环）。
            debounce_seconds: 防抖窗口秒数，默认 0.3。
        """
        self._on_change = on_change
        self._debounce_seconds = max(0.0, float(debounce_seconds))
        self._lock = threading.RLock()
        # (agent_id, dir_path) -> 引用计数
        self._refcounts: Dict[Tuple[str, str], int] = {}
        # (agent_id, dir_path) -> watchdog watch 句柄
        self._watches: Dict[Tuple[str, str], Any] = {}
        # (agent_id, dir_path) -> 待发出的防抖定时器
        self._timers: Dict[Tuple[str, str], threading.Timer] = {}
        # (agent_id, dir_path) -> 累积的待发出事件
        self._pending: Dict[Tuple[str, str], List[Dict[str, str]]] = {}
        self._observer: Optional[Any] = None

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _ensure_observer(self) -> Any:
        """惰性创建并启动单例 Observer（调用方需持有锁）。"""
        if self._observer is None:
            observer = Observer()
            observer.daemon = True
            observer.start()
            self._observer = observer
        return self._observer

    def _flush(self, key: Tuple[str, str]) -> None:
        """防抖窗口到期：取出累积事件并触发回调。"""
        with self._lock:
            events = self._pending.pop(key, [])
            self._timers.pop(key, None)
            if not events:
                return
        agent_id, dir_path = key
        callback = self._on_change
        if callback is None:
            return
        try:
            callback(agent_id, dir_path, events)
        except Exception as e:  # noqa: BLE001 - 回调异常不能影响监听线程
            logger.warning("[FILE_TREE_WATCH] on_change callback failed: %r", e)

    def _on_raw_event(self, key: Tuple[str, str], event: Dict[str, str]) -> None:
        """接收 watchdog 原始事件，累积并按防抖窗口调度回调。"""
        with self._lock:
            if key not in self._refcounts:
                # 已注销，丢弃迟到事件
                return
            bucket = self._pending.setdefault(key, [])
            # 同一 (type, name) 去重，避免重复事件堆积
            if event not in bucket:
                bucket.append(event)
            if key in self._timers:
                # 窗口内已有定时器，继续累积
                return
            timer = threading.Timer(self._debounce_seconds, self._flush, args=(key,))
            timer.daemon = True
            self._timers[key] = timer
            timer.start()

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------
    def watch(self, agent_id: str, dir_path: str) -> bool:
        """注册监听某目录（单层非递归）。

        同一 (agent_id, dir_path) 重复调用只累加引用计数，不重复创建 OS watch。

        Args:
            agent_id: Agent 标识。
            dir_path: 目录绝对路径。

        Returns:
            True 表示监听已生效（或已存在），False 表示注册失败（目录不存在、
            无权限、inotify 句柄耗尽等），失败不抛异常。
        """
        if not agent_id or not dir_path:
            return False
        key = (str(agent_id), str(dir_path))
        with self._lock:
            if key in self._refcounts:
                self._refcounts[key] += 1
                return True
            if not os.path.isdir(key[1]):
                logger.warning("[FILE_TREE_WATCH] not a directory: %s", key[1])
                return False
            try:
                observer = self._ensure_observer()
                handler = _DebouncedHandler(self, key, key[1])
                watch_handle = observer.schedule(handler, key[1], recursive=False)
            except OSError as e:
                # inotify 句柄耗尽等系统级限制：静默降级，不影响手动刷新
                logger.warning(
                    "[FILE_TREE_WATCH] schedule failed (degraded, manual refresh still works): %r",
                    e,
                )
                return False
            except Exception as e:  # noqa: BLE001 - 任何异常都降级，不打断调用方
                logger.warning("[FILE_TREE_WATCH] unexpected schedule error: %r", e)
                return False
            self._watches[key] = watch_handle
            self._refcounts[key] = 1
            return True

    def unwatch(self, agent_id: str, dir_path: str) -> None:
        """注销监听，引用计数减一；归零才真正移除 OS watch。"""
        if not agent_id or not dir_path:
            return
        key = (str(agent_id), str(dir_path))
        with self._lock:
            count = self._refcounts.get(key)
            if count is None:
                return
            if count > 1:
                self._refcounts[key] = count - 1
                return
            # 归零：清理定时器与待发事件，移除 OS watch
            timer = self._timers.pop(key, None)
            if timer is not None:
                timer.cancel()
            self._pending.pop(key, None)
            self._refcounts.pop(key, None)
            watch_handle = self._watches.pop(key, None)
            observer = self._observer
        if watch_handle is not None and observer is not None:
            try:
                observer.unschedule(watch_handle)
            except Exception as e:  # noqa: BLE001 - 已移除等情况忽略
                logger.debug("[FILE_TREE_WATCH] unschedule ignored: %r", e)

    def unwatch_all(self, agent_id: Optional[str] = None) -> None:
        """注销全部监听；指定 agent_id 时只注销该 Agent 的监听。"""
        with self._lock:
            keys = [
                k for k in list(self._refcounts.keys()) if agent_id is None or k[0] == str(agent_id)
            ]
        for key in keys:
            # 直接归零，不逐次递减
            with self._lock:
                if key not in self._refcounts:
                    continue
                self._refcounts[key] = 1
            self.unwatch(key[0], key[1])

    def is_watching(self, agent_id: str, dir_path: str) -> bool:
        """查询某目录是否正在被监听。"""
        with self._lock:
            return (str(agent_id), str(dir_path)) in self._refcounts

    def get_refcount(self, agent_id: str, dir_path: str) -> int:
        """查询某目录的引用计数（0 表示未监听）。"""
        with self._lock:
            return self._refcounts.get((str(agent_id), str(dir_path)), 0)

    def active_count(self) -> int:
        """当前活跃的监听目录数量。"""
        with self._lock:
            return len(self._refcounts)

    def shutdown(self) -> None:
        """停止所有监听并清理内部状态（进程退出时调用）。"""
        with self._lock:
            timers = list(self._timers.values())
            self._timers.clear()
            self._pending.clear()
            self._refcounts.clear()
            self._watches.clear()
            observer = self._observer
            self._observer = None
        for timer in timers:
            try:
                timer.cancel()
            except Exception:  # noqa: BLE001
                pass
        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=2.0)
            except Exception as e:  # noqa: BLE001 - 退出路径不抛异常
                logger.debug("[FILE_TREE_WATCH] observer stop ignored: %r", e)


# 进程级单例（由 app.py lifespan 初始化与清理）
_manager: Optional[FileTreeWatchManager] = None
_manager_lock = threading.Lock()


def get_file_tree_watch_manager() -> Optional[FileTreeWatchManager]:
    """返回进程级监听管理器单例；未初始化时返回 None。"""
    return _manager


def init_file_tree_watch_manager(
    on_change: Optional[Callable[[str, str, List[Dict[str, str]]], None]] = None,
    debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
) -> FileTreeWatchManager:
    """初始化（或替换）进程级监听管理器单例。"""
    global _manager
    with _manager_lock:
        if _manager is not None:
            _manager.shutdown()
        _manager = FileTreeWatchManager(on_change=on_change, debounce_seconds=debounce_seconds)
        return _manager


def shutdown_file_tree_watch_manager() -> None:
    """关闭并清空进程级监听管理器单例。"""
    global _manager
    with _manager_lock:
        if _manager is not None:
            _manager.shutdown()
            _manager = None
