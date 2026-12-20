# -*- coding: utf-8 -*-
"""流水线进度事件总线：pipeline_runner 与 web_gateway 之间的解耦桥梁。

pipeline_runner 在状态机迁移点通过 `emit()` 写入结构化事件；web_gateway 的
后台线程通过 `drain()` 取出并广播给前端。两者不直接相互 import。

设计要点：
- **线程安全**：pipeline_runner 在独立线程/子进程运行，web_gateway 在 asyncio
  事件循环，跨线程访问用 `threading.Lock` 保护。
- **有界**：队列用 `deque(maxlen=N)`，无消费者时溢出丢弃最旧事件，避免内存膨胀。
  进度事件可容忍丢帧，最终态以 `pipeline_done` 为准。
- **跨进程桥接**：pipeline_runner 可能运行在 Agent 进程（如用户对话 Agent 调用
  该工具），而事件泵（drain 并广播给前端）运行在 web_gateway 进程。两者是
  不同的 Python 进程，模块级单例不共享。因此 `emit()` 在写本地进程内总线之外，
  还会通过 HTTP 把事件上报到 master 网关（`jglobals.master_url`），由网关侧
  的 `/api/pipeline-events` 接口写入网关进程的事件总线，从而被事件泵读到。
- **本地泵只服务本节点**：master 网关的事件泵广播给前端，因此 master 进程内
  的事件只写本地总线即可（`emit_remote` 在 master 上跳过回环上报，避免重复）。
  而 child 网关进程内的事件泵只能广播给「连到 child 的前端」（通常没有），
  前端连的是 master，所以 child 进程内的事件必须**同时**上报 master，
  否则子节点执行的流水线在前端「编排查看」里看不到任何进度。
- **纯内存、无 IO、无外部依赖**（远程上报失败静默，不影响执行语义）。
"""

import os
from collections import deque
from threading import Lock
from typing import Any
from typing import Dict
from typing import List

# 事件队列上限：无消费者时最多驻留的事件数（超出丢弃最旧）
_MAX_EVENTS = 2000

# 门禁人工审批动作：放行 / 拒绝 / 重试。
# 事件类型 `pipeline_approval` 的 action 取值即来自此集合（外加 "pending" 表示
# 门禁停住等待审批）。前端据此渲染三按钮 + 备注输入框。
APPROVAL_ACTIONS = ("approve", "reject", "retry")

# 全局单例
_bus: "PipelineEventBus | None" = None
_bus_lock = Lock()

# 本地事件泵是否激活：web_gateway 启动事件泵线程时置 True。
# 为 True 表示本进程内就有消费者（drain 并广播给本节点前端）。
# 注意：它**不代表**「事件无需上报 master」——child 网关进程同样会启动事件泵，
# 但前端连的是 master，child 本地泵广播不到前端。是否需要上报由
# `should_emit_remote()` 结合节点模式判断。
_local_pump_active = False
_local_pump_lock = Lock()


class PipelineEventBus:
    """线程安全、有界的流水线事件队列。"""

    def __init__(self, max_events: int = _MAX_EVENTS) -> None:
        self._events: deque = deque(maxlen=max_events)
        self._lock = Lock()

    def emit(self, event: Dict[str, Any]) -> None:
        """生产者：写入一条事件（满则丢弃最旧）。"""
        if not isinstance(event, dict):
            return
        with self._lock:
            self._events.append(event)

    def drain(self) -> List[Dict[str, Any]]:
        """消费者：取出并清空当前所有事件（保持写入顺序）。"""
        with self._lock:
            events = list(self._events)
            self._events.clear()
            return events

    def has_events(self) -> bool:
        """是否还有未消费的事件。"""
        with self._lock:
            return len(self._events) > 0


def get_event_bus() -> PipelineEventBus:
    """获取全局事件总线单例（懒初始化，线程安全）。"""
    global _bus
    if _bus is None:
        with _bus_lock:
            if _bus is None:
                _bus = PipelineEventBus()
    return _bus


def set_local_pump_active(active: bool) -> None:
    """设置本地事件泵激活标志（web_gateway 启动/停止事件泵线程时调用）。

    为 True 表示本进程内就有消费者（事件泵会 drain 并广播给本节点前端）。
    是否需要额外上报 master 由 `should_emit_remote()` 判断（child 节点必须上报）。
    """
    global _local_pump_active
    with _local_pump_lock:
        _local_pump_active = bool(active)


def is_local_pump_active() -> bool:
    """本地事件泵是否激活（本进程内是否有事件消费者）。"""
    with _local_pump_lock:
        return _local_pump_active


def _is_master_node() -> bool:
    """当前进程是否运行在 master 节点（默认 master，未知时按 master 处理）。"""
    try:
        import jarvis.jarvis_utils.globals as jglobals

        return (getattr(jglobals, "node_mode", "master") or "master") == "master"
    except Exception:  # pylint: disable=broad-except
        return True


def should_emit_remote() -> bool:
    """当前进程产生的事件是否需要 HTTP 上报到 master 网关。

    - child 节点：必须上报（前端连的是 master，child 本地泵广播不到前端）；
    - master 节点：本进程事件泵就能广播给前端，无需上报（避免回环重复）；
    - 非网关进程（Agent 进程，本地泵未激活）：必须上报。
    """
    if not _is_master_node():
        return True
    return not is_local_pump_active()


def emit_remote(event: Dict[str, Any]) -> bool:
    """把事件通过 HTTP 上报到 master 网关的 /api/pipeline-events。

    用于 pipeline_runner 运行在 Agent 进程（非 web_gateway 进程）时，把事件
    桥接到网关进程的事件总线，从而被事件泵读到并广播给前端。

    返回是否上报成功；任何异常都吞掉（纯副作用，不影响执行语义）。
    """
    if not isinstance(event, dict):
        return False
    try:
        import httpx

        import jarvis.jarvis_utils.globals as jglobals

        master_url = (jglobals.master_url or "").strip().rstrip("/")
        if not master_url:
            return False
        auth_token = os.environ.get("JARVIS_AUTH_TOKEN", "")
        headers = {"Content-Type": "application/json"}
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        # 上报超时短、失败静默：进度事件可容忍丢帧，终态以 pipeline_done 为准
        with httpx.Client(timeout=3.0, trust_env=False) as client:
            resp = client.post(
                f"{master_url}/api/pipeline-events",
                json={"events": [event]},
                headers=headers,
            )
            return resp.status_code in (200, 204)
    except Exception:  # pylint: disable=broad-except
        return False
