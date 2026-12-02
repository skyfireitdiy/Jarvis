# -*- coding: utf-8 -*-
"""Gateway 事件模型定义。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from typing import Dict
from typing import Optional


@dataclass(frozen=True)
class GatewayOutputEvent:
    """统一输出事件。"""

    text: str
    output_type: str
    timestamp: Optional[str | bool] = (
        None  # ISO格式时间字符串，如 '2026-07-30T15:08:52'
    )
    lang: Optional[str] = None
    traceback: bool = False
    section: Optional[str] = None
    context: Optional[Dict[str, Any]] = None
    # 插件消息渲染器（message_renderers 扩展点，Issue #381）产出的 HTML。
    # 为空表示未命中插件渲染器，前端走内置渲染（与引入前行为一致）。
    html: Optional[str] = None


@dataclass(frozen=True)
class GatewayInputRequest:
    """统一输入请求。"""

    tip: str
    mode: Optional[str] = None  # 'single' or 'multi'
    preset: Optional[str] = None
    preset_cursor: Optional[int] = None
    is_password: bool = False
    timeout: Optional[float] = None  # 等待超时秒数，None 表示无限等待
    metadata: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class GatewayInputResult:
    """统一输入结果。"""

    text: str
    metadata: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class GatewayConfirmRequest:
    """确认请求。"""

    message: str
    default: bool = True
    metadata: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class GatewayConfirmResult:
    """确认结果。"""

    confirmed: bool
    metadata: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class GatewayExecutionEvent:
    """统一执行事件。"""

    event_type: str
    payload: Dict[str, Any]
    timestamp: Optional[str] = None
