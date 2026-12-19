# -*- coding: utf-8 -*-
import json
import os
import queue
import subprocess
import threading
import time
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import cast

from jarvis.jarvis_mcp import McpClient
from jarvis.jarvis_utils.output import PrettyOutput


class StdioMcpClient(McpClient):
    """本地MCP客户端实现

    参数:
        config: 配置字典（command、args、env）
    """

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.process: Optional[subprocess.Popen] = None
        self.protocol_version = "2025-03-26"  # MCP协议版本
        # 请求超时（秒），可通过 config["timeout"] 覆盖
        timeout_config = config.get("timeout", 30)
        self.timeout = float(timeout_config)
        self.request_id_counter = 0
        self._stdout_queue: Optional[queue.Queue] = None
        self._start_process()
        self._initialize()

    def _start_process(self) -> None:
        """启动MCP进程"""
        try:
            # 构建命令和参数
            command = self.config.get("command", "")
            if not command:
                raise ValueError("No command specified in config")

            # 获取参数列表
            args = self.config.get("args", [])
            if not isinstance(args, list):
                args = [str(args)]

            # 获取环境变量
            env = os.environ.copy()
            env.update(self.config.get("env", {}))

            # 启动进程
            self.process = subprocess.Popen(
                [command] + args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                text=True,
            )

        except Exception as e:
            PrettyOutput.auto_print(f"❌ 启动MCP进程失败: {str(e)}")
            raise

    def _initialize(self) -> None:
        """初始化MCP连接"""
        try:
            # 发送初始化请求
            response = self._send_request(
                "initialize",
                {
                    "processId": os.getpid(),
                    "clientInfo": {"name": "jarvis", "version": "1.0.0"},
                    "capabilities": {},
                    "protocolVersion": self.protocol_version,
                },
            )

            # 验证服务器响应
            if "result" not in response:
                raise RuntimeError(
                    f"初始化失败: {response.get('error', 'Unknown error')}"
                )

            # 发送initialized通知 - 使用正确的方法名格式
            self._send_notification("notifications/initialized", {})

        except Exception as e:
            PrettyOutput.auto_print(f"❌ MCP初始化失败: {str(e)}")
            raise

    def _send_request(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """发送请求到MCP进程

        参数:
            method: 请求方法
            params: 请求参数

        返回:
            Dict[str, Any]: 响应结果
        """
        if not self.process:
            raise RuntimeError("MCP process not started")

        try:
            # 构建请求（自增 id，避免并发/乱序响应无法区分）
            self.request_id_counter += 1
            request = {
                "jsonrpc": "2.0",
                "method": method,
                "params": params,
                "id": self.request_id_counter,
            }

            # 发送请求
            assert self.process.stdin is not None
            assert self.process.stdout is not None
            self.process.stdin.write(json.dumps(request) + "\n")
            self.process.stdin.flush()

            # 读取响应（带超时，避免子进程不响应时永久阻塞）
            response = self._read_line_with_timeout(self.timeout)
            if response is None:
                raise TimeoutError(f"等待响应超时: {method}")

            # 跳过服务端主动推送的通知（无 id 或 id 不匹配）
            expected_id = request["id"]
            deadline = time.time() + self.timeout
            while True:
                try:
                    data = json.loads(response)
                except json.JSONDecodeError:
                    data = None
                if isinstance(data, dict) and data.get("id") == expected_id:
                    return cast(Dict[str, Any], data)
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TimeoutError(f"等待响应超时: {method}")
                response = self._read_line_with_timeout(remaining)
                if response is None:
                    raise TimeoutError(f"等待响应超时: {method}")

        except Exception as e:
            PrettyOutput.auto_print(f"❌ 发送请求失败: {str(e)}")
            raise

    def _read_line_with_timeout(self, timeout: float) -> Optional[str]:
        """带超时地从子进程 stdout 读取一行

        注意：不能用 select + buffered readline 混用（readline 会预读多行到
        Python 缓冲区，select 只看内核 fd 是否就绪，导致缓冲区里已有的行被漏读）。
        这里用后台线程逐行读入队列，主线程带超时取。

        返回:
            Optional[str]: 读取到的行；超时返回 None
        """
        if not self.process or not self.process.stdout:
            return None
        if self._stdout_queue is None:
            out_queue: queue.Queue = queue.Queue()
            self._stdout_queue = out_queue
            stdout = self.process.stdout

            def _reader() -> None:
                try:
                    for line in stdout:
                        out_queue.put(line)
                except Exception:
                    pass
                finally:
                    out_queue.put(None)

            threading.Thread(target=_reader, daemon=True).start()
        try:
            return self._stdout_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def _send_notification(self, method: str, params: Dict[str, Any]) -> None:
        """发送通知到MCP进程（不需要响应）

        参数:
            method: 通知方法
            params: 通知参数
        """
        if not self.process:
            raise RuntimeError("MCP process not started")

        try:
            # 构建通知
            notification = {"jsonrpc": "2.0", "method": method, "params": params}
            # 发送通知
            assert self.process.stdin is not None
            self.process.stdin.write(json.dumps(notification) + "\n")
            self.process.stdin.flush()

        except Exception as e:
            # 静默处理管道断开错误（进程退出时的正常情况）
            if isinstance(e, (BrokenPipeError, OSError)):
                return
            PrettyOutput.auto_print(f"❌ 发送通知失败: {str(e)}")
            raise

    def get_tool_list(self) -> List[Dict[str, Any]]:
        """获取工具列表

        返回:
            List[Dict[str, Any]]: 工具列表，每个工具包含以下字段：
                - name: str - 工具名称
                - description: str - 工具描述
                - parameters: Dict - 工具参数
        """
        try:
            response = self._send_request("tools/list", {})
            if "result" in response and "tools" in response["result"]:
                # 注意这里: 响应结构是 response['result']['tools']
                tools = response["result"]["tools"]
                # 将MCP协议字段转换为内部格式
                formatted_tools = []
                for tool in tools:
                    # 直接使用完整的 inputSchema（合法 JSON Schema），
                    # 保留 $defs/$ref 等结构，避免只取 properties 导致 $ref 悬空。
                    input_schema = tool.get("inputSchema", {})
                    parameters = input_schema if isinstance(input_schema, dict) else {}

                    formatted_tools.append(
                        {
                            "name": tool.get("name", ""),
                            "description": tool.get("description", ""),
                            "parameters": parameters,
                        }
                    )
                return formatted_tools
            else:
                error_msg = "获取工具列表失败"
                if "error" in response:
                    error_msg += f": {response['error']}"
                elif "result" in response:
                    error_msg += f": 响应格式不正确 - {response['result']}"
                else:
                    error_msg += ": 未知错误"

                PrettyOutput.auto_print(f"❌ {error_msg}")
                return []
        except Exception as e:
            PrettyOutput.auto_print(f"❌ 获取工具列表失败: {str(e)}")
            return []

    def execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """执行工具

        参数:
            tool_name: 工具名称
            arguments: 参数字典，包含工具执行所需的参数

        返回:
            Dict[str, Any]: 执行结果，包含以下字段：
                - success: bool - 是否执行成功
                - stdout: str - 标准输出
                - stderr: str - 标准错误
        """
        try:
            response = self._send_request(
                "tools/call", {"name": tool_name, "arguments": arguments}
            )
            if "result" in response:
                result = response["result"]
                # 从content中提取输出信息
                stdout = ""
                stderr = ""
                for content in result.get("content", []):
                    if content.get("type") == "text":
                        stdout += content.get("text", "")
                    elif content.get("type") == "error":
                        stderr += content.get("text", "")

                return {"success": True, "stdout": stdout, "stderr": stderr}
            else:
                return {
                    "success": False,
                    "stdout": "",
                    "stderr": response.get("error", "Unknown error"),
                }
        except Exception as e:
            PrettyOutput.auto_print(f"❌ 执行工具失败: {str(e)}")
            return {"success": False, "stdout": "", "stderr": str(e)}

    def get_resource_list(self) -> List[Dict[str, Any]]:
        """获取资源列表

        返回:
            List[Dict[str, Any]]: 资源列表，每个资源包含以下字段：
                - uri: str - 资源的唯一标识符
                - name: str - 资源的名称
                - description: str - 资源的描述（可选）
                - mimeType: str - 资源的MIME类型（可选）
        """
        try:
            response = self._send_request("resources/list", {})
            if "result" in response and "resources" in response["result"]:
                return cast(List[Dict[str, Any]], response["result"]["resources"])
            else:
                error_msg = "获取资源列表失败"
                if "error" in response:
                    error_msg += f": {response['error']}"
                else:
                    error_msg += ": 未知错误"
                PrettyOutput.auto_print(f"❌ {error_msg}")
                return []
        except Exception as e:
            PrettyOutput.auto_print(f"❌ 获取资源列表失败: {str(e)}")
            return []

    def get_resource(self, uri: str) -> Dict[str, Any]:
        """获取指定资源的内容

        参数:
            uri: str - 资源的URI标识符

        返回:
            Dict[str, Any]: 执行结果，包含以下字段：
                - success: bool - 是否执行成功
                - stdout: str - 资源内容（文本或base64编码的二进制内容）
                - stderr: str - 错误信息
        """
        try:
            response = self._send_request("resources/read", {"uri": uri})
            if "result" in response and "contents" in response["result"]:
                contents = response["result"]["contents"]
                if contents:
                    content = contents[0]  # 获取第一个资源内容
                    # 根据资源类型返回内容
                    if "text" in content:
                        return {
                            "success": True,
                            "stdout": content["text"],
                            "stderr": "",
                        }
                    elif "blob" in content:
                        return {
                            "success": True,
                            "stdout": content["blob"],
                            "stderr": "",
                        }
                return {"success": False, "stdout": "", "stderr": "资源内容为空"}
            else:
                error_msg = "获取资源内容失败"
                if "error" in response:
                    error_msg += f": {response['error']}"
                else:
                    error_msg += ": 未知错误"
                PrettyOutput.auto_print(f"❌ {error_msg}")
                return {"success": False, "stdout": "", "stderr": error_msg}
        except Exception as e:
            error_msg = f"获取资源内容失败: {str(e)}"
            PrettyOutput.auto_print(f"❌ {error_msg}")
            return {"success": False, "stdout": "", "stderr": error_msg}

    def __del__(self):
        """清理资源"""
        process = getattr(self, "process", None)
        if process:
            try:
                # 发送退出通知 - 使用通知而非请求
                self._send_notification("notifications/exit", {})
                # 等待进程结束
                process.wait(timeout=1)
            except Exception:
                # 如果进程没有正常退出，强制终止
                try:
                    process.kill()
                except Exception:
                    pass
