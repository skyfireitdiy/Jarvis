# -*- coding: utf-8 -*-
"""雨云（RainYun）API 客户端——内置插件 ``rainyun`` 的 Python 实现。

仅用标准库（urllib），零第三方依赖。API key 从环境变量 ``RAINYUN_API_KEY``
读取，通过 ``X-Api-Key`` 请求头传递（雨云同时支持 ``Authorization: Bearer <key>``，
这里用更通用的 ``X-Api-Key``）。

API 文档：https://api.rainyun.com/ （host: https://api.v2.rainyun.com）

本模块同时被两处复用：
- CLI（``cli.py``）：命令行直接管理云服务器；
- 插件私有功能层（``builtin/plugins/rainyun/plugin/api.py``）：供前端
  function-call 代理调用。

所有公开函数返回 dict：``{"success": bool, "data": ...}`` 或
``{"success": False, "error": {"code": ..., "message": ...}}``。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

DEFAULT_BASE_URL = "https://api.v2.rainyun.com"
API_KEY_ENV = "RAINYUN_API_KEY"
# 单次请求超时（秒）
_TIMEOUT = 30


class RainYunError(Exception):
    """雨云 API 调用异常（携带业务错误码与信息）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def get_api_key() -> str:
    """从环境变量读取 API key（去空白）。"""
    return (os.environ.get(API_KEY_ENV) or "").strip()


def _base_url() -> str:
    return (os.environ.get("RAINYUN_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _request(
    method: str,
    path: str,
    *,
    query: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
) -> Any:
    """发起一次 API 请求，返回响应中的 ``data`` 字段。

    失败抛 ``RainYunError``。``api_key`` 缺省时读环境变量。
    """
    key = (api_key if api_key is not None else get_api_key()).strip()
    if not key:
        raise RainYunError(
            "NO_API_KEY",
            f"未配置雨云 API key，请设置环境变量 {API_KEY_ENV}",
        )

    url = _base_url() + path
    if query:
        # options 等参数可能是 dict，统一序列化为 JSON 字符串
        norm: Dict[str, str] = {}
        for k, v in query.items():
            if v is None:
                continue
            if isinstance(v, (dict, list)):
                norm[k] = json.dumps(v, ensure_ascii=False)
            else:
                norm[k] = str(v)
        if norm:
            url += "?" + urllib.parse.urlencode(norm)

    data = None
    headers = {"X-Api-Key": key, "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        raise RainYunError(f"HTTP_{e.code}", _extract_error(raw) or str(e))
    except urllib.error.URLError as e:
        raise RainYunError("NETWORK_ERROR", f"网络请求失败: {e.reason}")
    except Exception as e:  # noqa: BLE001 - 兜底为统一错误
        raise RainYunError("REQUEST_FAILED", f"请求异常: {e}")

    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        raise RainYunError("BAD_RESPONSE", f"响应非 JSON: {raw[:200]}")

    # 雨云响应：{"code": 200, "data": ...}；code 非 200 视为业务错误
    code = payload.get("code")
    if code is not None and int(code) != 200:
        msg = payload.get("message") or f"业务错误码 {code}"
        raise RainYunError(f"API_{code}", msg)
    return payload.get("data")


def _extract_error(raw: str) -> str:
    """尽力从错误响应体中提取 message。"""
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return str(obj.get("message") or obj.get("error") or "")
    except json.JSONDecodeError:
        pass
    return raw[:200]


def _ok(data: Any) -> Dict[str, Any]:
    return {"success": True, "data": data}


def _err(code: str, message: str) -> Dict[str, Any]:
    return {"success": False, "error": {"code": code, "message": message}}


# ---------------------------------------------------------------------------
# 云服务器（RCS）
# ---------------------------------------------------------------------------
def list_servers(page: int = 1, per_page: int = 20, is_rgpu: bool = False) -> Dict[str, Any]:
    """查询云服务器列表，返回 ``{"records": [...], "total": N}``。"""
    try:
        data = _request(
            "GET",
            "/product/rcs/",
            query={
                "options": {"page": page, "perPage": per_page},
                "is_rgpu": "true" if is_rgpu else "false",
            },
        )
    except RainYunError as e:
        return _err(e.code, e.message)
    data = data or {}
    return _ok(
        {
            "records": data.get("Records") or [],
            "total": data.get("TotalRecords") or 0,
        }
    )


def get_server(server_id: int) -> Dict[str, Any]:
    """查询单个云服务器详情。"""
    try:
        data = _request("GET", f"/product/rcs/{int(server_id)}/")
    except RainYunError as e:
        return _err(e.code, e.message)
    # 详情接口 data 形如 {"Data": {...}, ...}，取 Data 作为实例资料
    if isinstance(data, dict) and isinstance(data.get("Data"), dict):
        return _ok(data.get("Data"))
    return _ok(data or {})


def _control(server_id: int, action: str) -> Dict[str, Any]:
    try:
        data = _request("POST", f"/product/rcs/{int(server_id)}/{action}")
    except RainYunError as e:
        return _err(e.code, e.message)
    return _ok({"action": action, "result": data})


def start_server(server_id: int) -> Dict[str, Any]:
    """启动云服务器。"""
    return _control(server_id, "start")


def stop_server(server_id: int) -> Dict[str, Any]:
    """关闭云服务器。"""
    return _control(server_id, "stop")


def reboot_server(server_id: int) -> Dict[str, Any]:
    """重启云服务器。"""
    return _control(server_id, "reboot")


def get_monitor(
    server_id: int,
    start_date: Optional[int] = None,
    end_date: Optional[int] = None,
) -> Dict[str, Any]:
    """查询实例历史监控（时间范围最长 30 天）。缺省取最近 1 小时。"""
    now = int(time.time())
    end = int(end_date) if end_date else now
    start = int(start_date) if start_date else end - 3600
    try:
        data = _request(
            "GET",
            f"/product/rcs/{int(server_id)}/monitor",
            query={"start_date": start, "end_date": end},
        )
    except RainYunError as e:
        return _err(e.code, e.message)
    return _ok(data or {})


def get_password(server_id: int) -> Dict[str, Any]:
    """获取云服务器的机器登录密码（需相应权限，可能触发二次验证）。"""
    try:
        data = _request("GET", f"/product/rcs/{int(server_id)}/password")
    except RainYunError as e:
        return _err(e.code, e.message)
    return _ok(data or {})


def list_servers_all(is_rgpu: bool = False, max_pages: int = 50) -> List[Dict[str, Any]]:
    """翻页拉取全部云服务器（供 CLI 表格输出）。失败抛 RainYunError。"""
    records: List[Dict[str, Any]] = []
    page = 1
    while page <= max_pages:
        data = _request(
            "GET",
            "/product/rcs/",
            query={
                "options": {"page": page, "perPage": 100},
                "is_rgpu": "true" if is_rgpu else "false",
            },
        ) or {}
        batch = data.get("Records") or []
        records.extend(batch)
        total = data.get("TotalRecords") or 0
        if not batch or len(records) >= total:
            break
        page += 1
    return records
