# -*- coding: utf-8 -*-
"""本机守护进程工具 - 按能力名调用指定 jarvis-daemon 会话的能力。

与 browser_ext 的区别：browser_ext 驱动的是用户浏览器扩展，本工具驱动的是
用户机器上常驻的 jarvis-daemon 进程（可执行本机文件系统、进程、系统等操作）。

依赖用户在本机安装并启动 jarvis-daemon，且已通过网页把网关地址与 Token 推送给它。

本工具是 daemon 三件套之一（sessions / capabilities / call），采用「动态能力 + call」
模型：能力由守护进程自身动态注册并上报，网关透传。本工具只负责按能力名调用。
"""

import json
import logging
import os
from typing import Any, Dict, Optional

import httpx

import jarvis.jarvis_utils.globals as jglobals
from jarvis.jarvis_utils.output import PrettyOutput

logger = logging.getLogger(__name__)

# 前台打印结果的最大字符数，避免远端返回超大内容刷屏
_MAX_PRINT_CHARS = 2000

# 脚本执行类能力（windows.script.exec / linux.script.exec）返回的字段
_SCRIPT_RESULT_KEYS = ("exit_code", "stdout", "stderr")


def _is_script_result(data: Any) -> bool:
    """判断能力返回值是否为脚本执行结果（含 exit_code/stdout/stderr 的字典）。"""
    if not isinstance(data, dict):
        return False
    return all(key in data for key in _SCRIPT_RESULT_KEYS)


def _format_script_result(data: Dict[str, Any]) -> str:
    """把脚本执行结果渲染成人类可读文本（而不是一整坨 JSON）。

    形如::

        exit_code: 0
        duration_ms: 128
        stdout:
        <真实换行的输出>
        stderr:
        <真实换行的错误>

    空输出不打印对应小节；超长输出按 _MAX_PRINT_CHARS 截断。
    """
    lines = [f"exit_code: {data.get('exit_code')}"]
    if data.get("timed_out"):
        lines.append("timed_out: true")
    if data.get("duration_ms") is not None:
        lines.append(f"duration_ms: {data.get('duration_ms')}")
    if data.get("truncated"):
        lines.append("truncated: true")

    for key in ("stdout", "stderr"):
        text = data.get(key) or ""
        if not isinstance(text, str):
            text = str(text)
        if not text:
            continue
        if len(text) > _MAX_PRINT_CHARS:
            text = (
                text[:_MAX_PRINT_CHARS]
                + f"\n...(结果过长，已截断，共 {len(text)} 字符)"
            )
        lines.append(f"{key}:")
        lines.append(text.rstrip("\n"))
    return "\n".join(lines)


def _print_call_result(name: str, stdout: str = "", stderr: str = "") -> None:
    """把远端能力调用结果打印到前台，便于用户直接看到执行结果。

    长文本截断，避免刷屏；失败时打印错误原因。
    """
    try:
        if stderr:
            PrettyOutput.auto_print(f"❌ {name} 执行失败: {stderr}")
            return
        text = stdout if stdout else "执行成功"
        if len(text) > _MAX_PRINT_CHARS:
            text = text[:_MAX_PRINT_CHARS] + f"\n...(结果过长，已截断，共 {len(stdout)} 字符)"
        PrettyOutput.auto_print(f"✅ {name} 执行结果:\n{text}")
    except Exception:
        # 打印失败不影响主流程
        pass


class DaemonCallTool:
    """本机守护进程工具 - 按能力名调用指定 jarvis-daemon 会话的能力。

    典型流程：先 daemon_sessions 拿到 session_id，再 daemon_capabilities
    查看该会话支持哪些能力及其参数，最后本工具按能力名调用。

    **重要提示**：
    - 能力清单是**动态的**：由守护进程自身注册决定，不同机器/不同版本可能不同，
      因此调用前应先 daemon_capabilities 确认能力名与参数，不要凭猜测调用
    - 操作的是用户真实机器，请谨慎执行可能造成不可逆后果的动作
    - **多用户隔离**：只能访问当前用户自己的守护进程会话（网关按 Token 对应的
      user_id 校验会话归属），跨用户会话会被网关拒绝
    """

    name = "daemon_call"

    @staticmethod
    def check() -> bool:
        """检查工具是否可用，仅当 Gateway 存在时启用（通过 agent_id 是否设置判断）。"""
        return jglobals.agent_id is not None

    description = """按能力名调用指定守护进程（jarvis-daemon）会话上的能力（在用户自己机器上执行操作）。
需 session_id、name；可选 params（能力参数对象）、timeout。
能力名与参数应先通过 daemon_capabilities 确认，不要凭猜测调用。
操作的是用户真实机器，请谨慎执行可能造成不可逆后果的动作；只能访问当前用户自己的会话。
典型流程：daemon_sessions 拿 session_id → daemon_capabilities 看能力 → 本工具调用。"""

    parameters = {
        "type": "object",
        "properties": {
            "session_id": {
                "type": "string",
                "description": "守护进程会话 ID（必填）。应先调用 daemon_sessions 获取",
            },
            "name": {
                "type": "string",
                "description": "能力名称（必填），如 fs.read。"
                "应先调用 daemon_capabilities 获取可用能力名",
            },
            "params": {
                "type": "object",
                "description": "能力参数对象（可选），键值由目标能力的 parameters 描述决定",
            },
            "timeout": {
                "type": "number",
                "description": "等待结果的超时秒数（默认 30）",
            },
        },
        "required": ["session_id", "name"],
    }

    def _get_master_url(self, action_name: str = "") -> Optional[Dict[str, Any]]:
        """获取 master_url，未设置时返回错误字典。"""
        if not jglobals.master_url:
            return {
                "success": False,
                "stdout": "",
                "stderr": f"master_url is not set, cannot {action_name}. "
                "Please ensure the agent is started with --master-url option.",
            }
        return None

    def _build_auth_headers(self) -> Dict[str, str]:
        """构建带认证信息的请求头。"""
        headers: Dict[str, str] = {}
        auth_token = os.environ.get("JARVIS_AUTH_TOKEN")
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        return headers

    def _request_gateway(
        self,
        method: str,
        path: str,
        json_data: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, str]] = None,
        error_prefix: str = "Request failed",
        timeout: float = 20.0,
    ) -> Dict[str, Any]:
        """向 Gateway 发送 HTTP 请求。"""
        url = f"{jglobals.master_url}{path}"
        headers = self._build_auth_headers()
        try:
            with httpx.Client(timeout=timeout) as client:
                if method.upper() == "POST":
                    response = client.post(url, json=json_data, headers=headers)
                elif method.upper() == "DELETE":
                    response = client.delete(url, headers=headers, params=params)
                else:
                    response = client.get(url, headers=headers, params=params)
            if response.status_code == 200:
                return {
                    "success": True,
                    "status_code": response.status_code,
                    "data": response.json(),
                }
            return {
                "success": False,
                "status_code": response.status_code,
                "data": None,
                "error": f"{error_prefix}: HTTP {response.status_code} - {response.text}",
            }
        except httpx.ConnectError:
            return {
                "success": False,
                "status_code": None,
                "data": None,
                "error": f"Cannot connect to gateway at {jglobals.master_url}. "
                "Please ensure the gateway is running.",
            }
        except Exception as e:
            return {
                "success": False,
                "status_code": None,
                "data": None,
                "error": f"{error_prefix}: {str(e)}",
            }

    @staticmethod
    def _format_result(action: str, data: Any) -> str:
        """把网关返回的数据格式化为可读文本。

        脚本执行类能力（windows.script.exec / linux.script.exec）按字段逐项
        渲染，stdout/stderr 保留真实换行；其余能力保持 JSON 输出。
        """
        if data is None:
            return f"{action} 执行成功"
        if isinstance(data, str):
            return data
        if _is_script_result(data):
            return _format_script_result(data)
        try:
            return json.dumps(data, ensure_ascii=False, indent=2)
        except Exception:
            return str(data)

    @staticmethod
    def _format_error(error: Any) -> str:
        """把网关返回的 error 字段（可能是 dict 或 str）格式化为文本。"""
        if error is None:
            return "unknown error"
        if isinstance(error, str):
            return error
        try:
            return json.dumps(error, ensure_ascii=False)
        except Exception:
            return str(error)

    def execute(
        self,
        session_id: Optional[str] = None,
        name: str = "",
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
        **kwargs,
    ) -> Dict[str, Any]:
        """按能力名调用指定守护进程会话的能力。

        参数:
            session_id: 守护进程会话 ID（必填）
            name: 能力名称（必填）
            params: 能力参数对象（可选）
            timeout: 等待结果的超时秒数

        返回:
            Dict[str, Any]: {"success": bool, "stdout": str, "stderr": str}
        """
        err = self._get_master_url("call")
        if err is not None:
            return err

        session_id = str(session_id or "").strip()
        if not session_id:
            return {
                "success": False,
                "stdout": "",
                "stderr": "session_id is required. 请先调用 daemon_sessions 获取。",
            }

        name = str(name or "").strip()
        if not name:
            return {
                "success": False,
                "stdout": "",
                "stderr": "name is required. 请先调用 daemon_capabilities 获取可用能力名。",
            }

        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = 30.0

        if params is None:
            params = {}
        if not isinstance(params, dict):
            return {
                "success": False,
                "stdout": "",
                "stderr": "params must be an object",
            }

        result = self._request_gateway(
            "POST",
            "/api/daemon/capability/call",
            json_data={
                "session_id": session_id,
                "name": name,
                "params": params,
                "timeout": timeout,
            },
            error_prefix=f"Failed to call {name}",
            timeout=timeout + 5.0,
        )
        if not result.get("success"):
            error = result.get("error") or "unknown error"
            _print_call_result(name, stderr=error)
            return {
                "success": False,
                "stdout": "",
                "stderr": error,
            }
        data = result.get("data") or {}
        if not data.get("success"):
            error = self._format_error(data.get("error"))
            _print_call_result(name, stderr=error)
            return {
                "success": False,
                "stdout": "",
                "stderr": error,
            }
        # 网关信封：{"success": true, "result": {"success":..., "data":..., "error":...}}
        payload = data.get("result") or {}
        if not payload.get("success"):
            error = self._format_error(payload.get("error")) or f"{name} 执行失败"
            _print_call_result(name, stderr=error)
            return {
                "success": False,
                "stdout": "",
                "stderr": error,
            }
        stdout = self._format_result(name, payload.get("data"))
        _print_call_result(name, stdout=stdout)
        return {
            "success": True,
            "stdout": stdout,
            "stderr": "",
        }
