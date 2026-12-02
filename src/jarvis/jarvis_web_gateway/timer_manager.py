# -*- coding: utf-8 -*-
"""Web Gateway 内部定时器管理器。"""

from __future__ import annotations

import heapq
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional

from jarvis.jarvis_utils.config import get_data_dir
from jarvis.jarvis_web_gateway.cron import CronParseError
from jarvis.jarvis_web_gateway.cron import parse_cron


logger = logging.getLogger(__name__)

TimerCallback = Callable[[], None]
TaskFactory = Callable[[Dict[str, Any]], TimerCallback]


@dataclass
class TimerTask:
    """定时任务定义。"""

    task_id: str
    callback: TimerCallback
    run_at: float
    interval_seconds: Optional[float] = None
    cron_expr: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None
    cancelled: bool = False
    # 内置系统任务标记：内置任务不出现在前端定时任务界面（list_tasks 过滤），
    # 用户无法从界面删除，避免误删导致功能失效（如插件更新检测）。
    builtin: bool = False

    @property
    def is_recurring(self) -> bool:
        """是否为循环任务（固定间隔或 cron 表达式）。"""
        return self.interval_seconds is not None or self.cron_expr is not None

    def to_dict(self) -> Dict[str, Any]:
        """转换为可序列化的任务信息。"""
        return {
            "task_id": self.task_id,
            "run_at": datetime.fromtimestamp(self.run_at).isoformat(),
            "interval_seconds": self.interval_seconds,
            "cron_expr": self.cron_expr,
            "is_recurring": self.is_recurring,
            "cancelled": self.cancelled,
            "builtin": self.builtin,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(order=True)
class ScheduledTask:
    """堆中使用的调度任务。"""

    run_at: float
    sequence: int
    task_id: str


class TimerManager:
    """定时器管理器。

    支持：
    - 绝对时间一次任务
    - 相对延迟一次任务
    - 固定间隔循环任务
    """

    PERSISTENCE_FILE = Path(get_data_dir()) / "gateway" / ".jarvis_timers.json"

    def __init__(
        self,
        task_factory: Optional[TaskFactory] = None,
        persist_enabled: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._tasks: Dict[str, TimerTask] = {}
        self._queue: List[ScheduledTask] = []
        self._sequence = 0
        self._shutdown = False
        self._task_factory = task_factory
        # 持久化开关：Agent 进程（custom_app 模式）共享同一持久化文件，
        # 若各自加载/写回会导致任务互相覆盖（删除的任务复活、新建的任务丢失）。
        # 因此 Agent 进程的 TimerManager 仅作内存态使用，不读不写持久化文件。
        self._persist_enabled = persist_enabled
        self._worker = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="web-gateway-timer",
        )
        self._worker.start()

    def schedule_at(
        self,
        run_at: datetime,
        callback: TimerCallback,
        metadata: Optional[Dict[str, Any]] = None,
        persist: bool = True,
        builtin: bool = False,
    ) -> str:
        """注册绝对时间一次任务。"""
        return self._schedule_task(
            run_at=run_at.timestamp(),
            callback=callback,
            metadata=metadata,
            persist=persist,
            builtin=builtin,
        )

    def schedule_after(
        self,
        delay_seconds: float,
        callback: TimerCallback,
        metadata: Optional[Dict[str, Any]] = None,
        persist: bool = True,
        builtin: bool = False,
    ) -> str:
        """注册相对延迟一次任务。"""
        if delay_seconds < 0:
            raise ValueError("delay_seconds must be >= 0")
        return self._schedule_task(
            run_at=time.time() + delay_seconds,
            callback=callback,
            metadata=metadata,
            persist=persist,
            builtin=builtin,
        )

    def schedule_every(
        self,
        interval_seconds: float,
        callback: TimerCallback,
        metadata: Optional[Dict[str, Any]] = None,
        persist: bool = True,
        builtin: bool = False,
    ) -> str:
        """注册循环定时任务。

        Args:
            interval_seconds: 触发间隔（秒）
            callback: 触发回调
            metadata: 附加元数据
            persist: 是否持久化到磁盘（重启后恢复）。内置任务通常传
                False，避免重启后因缺少可序列化的 action 元数据而恢复失败。
            builtin: 是否为内置系统任务。内置任务不出现在前端定时任务
                界面（list_tasks 过滤），用户无法从界面删除。
        """
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0")
        return self._schedule_task(
            run_at=time.time() + interval_seconds,
            callback=callback,
            interval_seconds=interval_seconds,
            metadata=metadata,
            persist=persist,
            builtin=builtin,
        )

    def schedule_cron(
        self,
        cron_expr: str,
        callback: TimerCallback,
        metadata: Optional[Dict[str, Any]] = None,
        persist: bool = True,
        builtin: bool = False,
    ) -> str:
        """注册 cron 表达式循环任务。

        首次触发时间为 cron 表达式匹配的下一个时间点；触发后自动推进到下一匹配点。
        """
        try:
            schedule = parse_cron(cron_expr)
        except CronParseError:
            raise ValueError(f"invalid cron expression: {cron_expr!r}")
        run_at = schedule.next_match(time.time())
        return self._schedule_task(
            run_at=run_at,
            callback=callback,
            cron_expr=cron_expr,
            metadata=metadata,
            persist=persist,
            builtin=builtin,
        )

    def cancel(self, task_id: str) -> bool:
        """取消指定任务。"""
        with self._condition:
            task = self._tasks.get(task_id)
            if task is None or task.cancelled:
                return False
            task.cancelled = True
            self._tasks.pop(task_id, None)
            self._persist_tasks_locked()
            self._condition.notify_all()
            return True

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """获取单个任务的可序列化信息。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            return task.to_dict()

    def list_tasks(self) -> List[Dict[str, Any]]:
        """列出所有未取消的任务（内置系统任务不返回，避免暴露在前端界面）。"""
        with self._lock:
            tasks = [
                task.to_dict()
                for task in self._tasks.values()
                if not task.cancelled and not task.builtin
            ]
        tasks.sort(key=lambda task_info: task_info["run_at"])
        return tasks

    def shutdown(self) -> None:
        """关闭定时器管理器并停止后续调度。"""
        with self._condition:
            if self._shutdown:
                return
            self._shutdown = True
            self._condition.notify_all()

        if self._worker.is_alive():
            self._worker.join(timeout=1.0)

    def is_shutdown(self) -> bool:
        """检查管理器是否已关闭。"""
        with self._lock:
            return self._shutdown

    def load_persisted_tasks(self) -> None:
        """显式加载已持久化的定时任务。"""
        if not self._persist_enabled:
            return
        self._load_tasks()

    def restore_task(self, task_data: Dict[str, Any]) -> str:
        """从持久化数据恢复单个任务。"""
        if self._task_factory is None:
            raise RuntimeError("Timer task factory is not configured")

        task_id = task_data["task_id"]
        run_at_raw = task_data["run_at"]
        interval_seconds = task_data.get("interval_seconds")
        cron_expr = task_data.get("cron_expr")
        metadata = task_data.get("metadata") or {}

        callback = self._task_factory(metadata)
        run_at_dt = datetime.fromisoformat(run_at_raw)
        run_at_ts = max(run_at_dt.timestamp(), time.time())
        return self._schedule_task(
            run_at=run_at_ts,
            callback=callback,
            interval_seconds=interval_seconds,
            cron_expr=cron_expr,
            metadata=metadata,
            task_id=task_id,
            persist=False,
            # 必须回传 builtin：内置任务不出现在前端列表、用户无法删除。
            # 若恢复时丢失该标记，内置任务会「泄漏」到前端定时任务界面。
            builtin=bool(task_data.get("builtin", False)),
        )

    def _schedule_task(
        self,
        run_at: float,
        callback: TimerCallback,
        interval_seconds: Optional[float] = None,
        cron_expr: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        task_id: Optional[str] = None,
        persist: bool = True,
        builtin: bool = False,
    ) -> str:
        with self._condition:
            if self._shutdown:
                raise RuntimeError("TimerManager is shut down")

            task_id = task_id or str(uuid.uuid4())
            timer_task = TimerTask(
                task_id=task_id,
                callback=callback,
                run_at=run_at,
                interval_seconds=interval_seconds,
                cron_expr=cron_expr,
                metadata=metadata,
                builtin=builtin,
            )
            self._tasks[task_id] = timer_task
            heapq.heappush(
                self._queue,
                ScheduledTask(
                    run_at=run_at,
                    sequence=self._next_sequence(),
                    task_id=task_id,
                ),
            )
            if persist:
                self._persist_tasks_locked()
            self._condition.notify_all()
            return task_id

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def _run_loop(self) -> None:
        while True:
            task_to_run = self._wait_for_next_task()
            if task_to_run is None:
                return
            self._execute_task(task_to_run)

    def _wait_for_next_task(self) -> Optional[TimerTask]:
        with self._condition:
            while True:
                if self._shutdown:
                    return None

                if not self._queue:
                    self._condition.wait()
                    continue

                scheduled_task = self._queue[0]
                timer_task = self._tasks.get(scheduled_task.task_id)
                if timer_task is None or timer_task.cancelled:
                    heapq.heappop(self._queue)
                    continue

                now = time.time()
                wait_seconds = scheduled_task.run_at - now
                if wait_seconds > 0:
                    self._condition.wait(timeout=wait_seconds)
                    continue

                heapq.heappop(self._queue)
                return timer_task

    def _execute_task(self, timer_task: TimerTask) -> None:
        if timer_task.cancelled:
            return

        try:
            timer_task.callback()
        except Exception:
            logger.exception("Timer task execution failed: %s", timer_task.task_id)

        if not timer_task.is_recurring:
            with self._condition:
                self._tasks.pop(timer_task.task_id, None)
                self._persist_tasks_locked()
            return

        with self._condition:
            if self._shutdown or timer_task.cancelled:
                self._tasks.pop(timer_task.task_id, None)
                self._persist_tasks_locked()
                return

            if timer_task.cron_expr is not None:
                # cron 任务：推进到下一个匹配时间点
                schedule = parse_cron(timer_task.cron_expr)
                timer_task.run_at = schedule.next_match(time.time())
            else:
                assert timer_task.interval_seconds is not None
                timer_task.run_at = time.time() + timer_task.interval_seconds
            heapq.heappush(
                self._queue,
                ScheduledTask(
                    run_at=timer_task.run_at,
                    sequence=self._next_sequence(),
                    task_id=timer_task.task_id,
                ),
            )
            self._persist_tasks_locked()
            self._condition.notify_all()

    def _load_tasks(self) -> None:
        """从文件加载已保存的定时任务。"""
        if self._task_factory is None:
            return
        if not self.PERSISTENCE_FILE.exists():
            return

        try:
            with open(self.PERSISTENCE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, list):
                logger.warning("Invalid timer persistence file format")
                return

            restored = False
            dropped = False
            for task_data in data:
                if not isinstance(task_data, dict):
                    dropped = True
                    continue
                try:
                    self.restore_task(task_data)
                    restored = True
                except Exception:
                    # 无法恢复的任务（如内置任务没有可序列化的 action 元数据）
                    # 需要从持久化文件中剔除，否则每次启动都会重复报错。
                    dropped = True
                    logger.warning(
                        "Dropping unrestorable timer task: %s (%s)",
                        task_data.get("task_id"),
                        task_data.get("builtin") and "builtin" or "user",
                    )
                    logger.debug(
                        "Timer task restore failure detail",
                        exc_info=True,
                    )

            if restored or dropped:
                with self._condition:
                    self._persist_tasks_locked()
        except Exception:
            logger.exception("Failed to load timer persistence file")

    def _persist_tasks_locked(self) -> None:
        """将当前任务集合原子写入持久化文件。调用方需持有锁。

        必须**原子写**：先写同目录临时文件，fsync 后用 ``os.replace`` 原子
        替换目标文件。若直接 ``open(..., "w")`` 截断再 ``json.dump`` 分多次
        写，读方（另一个进程 / 主线程）可能读到空文件或半截 JSON——后台工作
        线程在任务到期时也会调用本方法，与读取方并发时该问题必然偶发。
        """
        if not self._persist_enabled:
            return
        tmp_path: Optional[str] = None
        try:
            persist_file = self.PERSISTENCE_FILE
            persist_file.parent.mkdir(parents=True, exist_ok=True)
            data = [
                task.to_dict() for task in self._tasks.values() if not task.cancelled
            ]
            # 临时文件必须与目标同目录，否则 os.replace 可能跨文件系统失败。
            fd, tmp_path = tempfile.mkstemp(
                prefix=persist_file.name + ".", suffix=".tmp", dir=str(persist_file.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, persist_file)
            tmp_path = None
        except Exception:
            logger.exception("Failed to persist timer tasks")
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
