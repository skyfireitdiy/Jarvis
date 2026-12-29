# -*- coding: utf-8 -*-
import copy
import os
from typing import Any
from typing import Dict
from typing import Optional
from typing import Generator
from typing import List
from typing import Tuple
from typing import Union

from anthropic import Anthropic
from anthropic import APIConnectionError
from anthropic import APITimeoutError
from anthropic import InternalServerError
from anthropic.types import MessageParam

from jarvis.jarvis_platform.base import BasePlatform
from jarvis.jarvis_platform.content_types import ContentBlock
from jarvis.jarvis_platform.native_tools import sanitize_message, to_anthropic_messages
from jarvis.jarvis_utils.output import PrettyOutput
import jarvis.jarvis_utils.globals as jglobals


def _is_rate_limit_error(e: Exception) -> bool:
    """判断异常是否为限流/过载错误（HTTP 429 或 529）。

    兼容 anthropic SDK 的 RateLimitError 及任何带 status_code 的异常。
    """
    try:
        from anthropic import RateLimitError as _AnthropicRateLimitError

        _rate_limit_cls: Any = _AnthropicRateLimitError
    except Exception:
        _rate_limit_cls = None
    if _rate_limit_cls is not None and isinstance(e, _rate_limit_cls):
        return True
    status = getattr(e, "status_code", None)
    if status in (429, 529):
        return True
    body = getattr(e, "response", None)
    if body is not None and hasattr(body, "status_code"):
        return getattr(body, "status_code", None) in (429, 529)
    return False


def _is_retryable_error(e: Exception) -> bool:
    """判断异常是否为可重试的临时性错误。

    可重试：限流/过载（429/529）、服务端错误（5xx）、网络连接/超时。
    不可重试：鉴权/权限/参数等确定性错误（4xx）、普通业务异常（如 tools unsupported）。
    """
    # 网络层/超时错误：可重试
    if isinstance(e, (APIConnectionError, APITimeoutError)):
        return True
    # 限流/过载：可重试
    if _is_rate_limit_error(e):
        return True
    # 服务端错误（5xx）：可重试
    if isinstance(e, InternalServerError):
        return True
    # 其它带 status_code 的异常：5xx 可重试，4xx 不可重试
    status = getattr(e, "status_code", None)
    if isinstance(status, int):
        return status >= 500
    body = getattr(e, "response", None)
    if body is not None and hasattr(body, "status_code"):
        body_status = getattr(body, "status_code", None)
        return isinstance(body_status, int) and body_status >= 500
    # 无状态码的普通异常（如 RuntimeError "tools unsupported"）：默认不可重试
    return False


class ClaudeModel(BasePlatform):
    def __init__(
        self,
        platform_type: str = "normal",
        agent: Optional[Any] = None,
    ):
        """
        Initialize Claude model

        参数:
            platform_type: 平台类型，可选值为 'normal'、'cheap' 或 'smart'
        """
        super().__init__(platform_type=platform_type, agent=agent)
        self.system_message = ""
        llm_config = self._llm_config or {}

        # 如果传入了 llm_config（非空字典），优先从 llm_config 读取，避免环境变量污染
        # 只有在 llm_config 中没有对应键时才从环境变量读取（向后兼容）
        # 注意：如果 llm_config 中某个键存在但值为 None 或空字符串，也使用该值，不从环境变量读取
        if llm_config:
            # 传入了 llm_config，优先使用 llm_config 中的值
            # 使用 get() 方法，如果键不存在返回 None，然后才从环境变量读取
            # 但是，如果 llm_config 是空字典 {}，说明是显式传入的空配置，应该从环境变量读取
            # 如果 llm_config 中有键但值为 None，也应该使用 None，不从环境变量读取
            if "anthropic_api_key" in llm_config:
                # 键存在，使用 llm_config 中的值（即使为 None 或空字符串）
                self.api_key = llm_config.get("anthropic_api_key")
            else:
                # 键不存在，从环境变量读取（向后兼容）
                self.api_key = os.getenv("ANTHROPIC_API_KEY")

            if "anthropic_base_url" in llm_config:
                # 键存在，使用 llm_config 中的值（即使为 None 或空字符串）
                self.base_url = llm_config.get("anthropic_base_url")
            else:
                # 键不存在，从环境变量读取（向后兼容）
                self.base_url = os.getenv("ANTHROPIC_BASE_URL")
        else:
            # 没有传入 llm_config，从环境变量读取（向后兼容）
            self.api_key = os.getenv("ANTHROPIC_API_KEY")
            self.base_url = os.getenv("ANTHROPIC_BASE_URL")

        # Normalize api_key to api_keys list for round-robin support
        # Support: single string, comma-separated string, or list
        self.api_keys: List[str] = []
        if isinstance(self.api_key, list):
            self.api_keys = self.api_key
        elif isinstance(self.api_key, str) and self.api_key:
            # Support comma-separated keys in string format
            self.api_keys = [k.strip() for k in self.api_key.split(",") if k.strip()]
        else:
            self.api_keys = [self.api_key] if self.api_key else []
        # Set current api_key to the first one for backward compatibility
        if self.api_keys:
            self.api_key = self.api_keys[0]
        self._api_key_index = 0

        # 如果设置了代理节点，将 base_url 转为 Gateway 代理 URL
        if jglobals.proxy_node and jglobals.master_url and self.base_url:
            # 将原始 base_url 作为目标 URL，拼接为代理格式
            # 注意：需要添加 /api/node/{node_id}/ 前缀以匹配 FastAPI 路由
            self.base_url = f"{jglobals.master_url}/api/node/{jglobals.proxy_node}/http_proxy/{self.base_url}"

            # 注意：X-Jarvis-Token 不在此处静态缓存，改为每次 API 调用时
            # 通过 _get_proxy_extra_headers() 动态注入，避免主网关重启后 Token 失效

        # 只有当 llm_config 不为空但其中没有 anthropic_api_key，且环境变量也没有设置时，才打印警告
        # 如果 llm_config 为空字典，说明可能是配置还未加载完成，不打印警告（避免第一轮误报）
        if not self.api_key and llm_config:
            PrettyOutput.auto_print(
                "⚠️ 未找到 Anthropic API Key，请在 llm_config 中设置 anthropic_api_key 或设置 ANTHROPIC_API_KEY 环境变量"
            )
        # model_name 已在基类 BasePlatform.__init__ 中根据 platform_type 设置

        # 初始化 Anthropic 客户端
        self.client = None
        try:
            # 注意：X-Jarvis-Token 不再通过 default_headers 静态注入，
            # 改为每次 API 调用时通过 extra_headers 动态注入
            from jarvis.jarvis_utils.config import get_request_timeout

            _req_timeout = get_request_timeout()

            def _build_client(**overrides: Any) -> Anthropic:
                # 用 Dict[str, Any] 承载可选参数，避免类型检查器对 **kwargs 展开的误报
                params: Dict[str, Any] = {
                    "api_key": self.api_key,
                }
                if self.base_url:
                    params["base_url"] = self.base_url
                if _req_timeout is not None:
                    params["timeout"] = _req_timeout
                params.update(overrides)
                return Anthropic(**params)

            self.client = _build_client()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ Anthropic 客户端初始化失败: {e}")
        # 采样参数：llm_config 可覆盖 max_tokens / temperature。
        # 默认 temperature=0.7：不依赖服务端 1.0，改为温和且偏收敛的显式值，
        # 也不像 0.x 低值那样容易在大段重复中越陷越深。设 None 则请求不携带。
        self.max_tokens: int = llm_config.get("max_tokens", 16000)
        self.temperature: Optional[float] = llm_config.get("temperature", 0.7)
        # 消息历史
        self.messages: List[Dict[str, Any]] = []
        self.system_message = ""

    def _get_next_api_key(self) -> Optional[str]:
        """Get next API key using round-robin rotation.

        Returns the next key in the api_keys list, advancing the index.
        If only one key is available, returns that key without rotation.
        If no keys are available, returns None.
        """
        if not self.api_keys:
            return None
        if len(self.api_keys) == 1:
            return self.api_keys[0]
        # Round-robin: get next key and advance index
        key = self.api_keys[self._api_key_index]
        self._api_key_index = (self._api_key_index + 1) % len(self.api_keys)
        return key

    def set_messages(self, messages: List[Dict[str, Any]]) -> None:
        """替换对话历史

        参数:
            messages: 新的对话历史列表，每个元素包含 role 和 content

        注意:
            - 会根据 messages 重新计算 conversation_turn（统计非 system 消息中的 user 消息数量）
            - 如果消息列表包含系统消息，会同时更新 system_message 属性
            - 深拷贝入参，避免调用方后续修改污染本模型的历史
        """
        self.messages = copy.deepcopy(messages)

        # 如果消息列表包含系统消息，更新 system_message 属性
        for msg in messages:
            if msg.get("role") == "system":
                content = msg.get("content", "")
                # 多模态消息的 content 可能是 list，提取文本部分
                if isinstance(content, list):
                    text_parts = [
                        block.get("text", "")
                        for block in content
                        if isinstance(block, dict) and block.get("type") == "text"
                    ]
                    self.system_message = " ".join(text_parts)
                else:
                    self.system_message = content
                break

        # 计算 conversation_turn：统计非 system 消息中的 user 消息数量
        non_system_messages = [msg for msg in messages if msg.get("role") != "system"]
        self._conversation_turn = sum(
            1 for msg in non_system_messages if msg.get("role") == "user"
        )

    def get_messages(self) -> List[Dict[str, Any]]:
        """获取对话历史

        返回:
            List[Dict[str, Any]]: 对话历史列表，每个元素包含 role 和 content
        """
        return copy.deepcopy(self.messages)

    def get_model_list(self) -> List[Tuple[str, str]]:
        """
        获取可用的 Claude 模型列表

        返回:
            List[Tuple[str, str]]: 模型ID和名称的元组列表

        异常:
            当API调用失败时会打印错误信息并返回空列表
        """
        if not self.client:
            PrettyOutput.auto_print("❌ Anthropic 客户端未初始化")
            return []

        try:
            # 尝试使用models API获取实际的模型列表
            proxy_headers = self._get_proxy_extra_headers()
            model_response = (
                self.client.models.list(extra_headers=proxy_headers)
                if proxy_headers
                else self.client.models.list()
            )
            models = []
            for model in model_response.data:
                model_id = model.id if hasattr(model, "id") else str(model)
                model_name = model.id if hasattr(model, "id") else str(model)
                models.append((model_id, model_name))

            if models:
                PrettyOutput.auto_print("✅ 成功从API获取模型列表")
                return models
            else:
                PrettyOutput.auto_print("⚠️ 未从API获取到模型列表")
                return []
        except AttributeError:
            # models API 不存在或不支持
            PrettyOutput.auto_print("❌ 模型列表API不可用")
            return []
        except Exception as e:
            PrettyOutput.auto_print(f"❌ 获取模型列表失败: {e}")
            return []

    def set_model_name(self, model_name: str):
        """
        设置当前使用的模型名称

        参数:
            model_name: 要设置的模型名称
        """
        self.model_name = model_name

    def set_system_prompt(self, message: str):
        """
        设置系统消息(角色设定)

        参数:
            message: 系统消息内容

        说明:
            设置后会立即添加到消息历史中
        """
        self.messages = []
        self.system_message = message
        self.messages.append({"role": "system", "content": self.system_message})

    def chat(
        self, message: Union[str, List[ContentBlock]]
    ) -> Generator[Tuple[str, str], None, None]:
        """
        执行对话并返回生成器

        参数:
            message: 用户输入的消息内容，支持纯文本(str)或多模态内容(List[ContentBlock])

        返回:
            Generator[Tuple[str, str], None, None]: 生成器，逐块返回 (类型, 内容) 元组
            类型: "reason" 表示推理过程，"content" 表示正文内容
            注意: Claude 模型没有 reasoning_content，所有内容都是 content 类型

        异常:
            当API调用失败时会抛出异常并打印错误信息
        """
        if not self.client:
            PrettyOutput.auto_print("❌ Anthropic 客户端未初始化")
            raise Exception("Anthropic client not initialized")

        # 记录添加用户消息前的消息列表长度，用于失败时回滚
        messages_before_user = len(self.messages)

        # Rotate API key for round-robin support
        next_key = self._get_next_api_key()
        if next_key:
            self.api_key = next_key
            self.client.api_key = next_key

        try:
            # 转换消息格式为 Anthropic 格式（兼容 role=tool / assistant tool_calls 规范消息），同时提取系统消息
            system_content, anthropic_messages = to_anthropic_messages(self.messages)
            if system_content:
                self.system_message = system_content

            # 添加当前用户消息
            # 处理多模态消息
            if isinstance(message, str):
                user_message_content = message
            else:
                # 检查多模态支持，如果不支持则降级为纯文本
                if not self.supports_multimodal():
                    PrettyOutput.auto_print(
                        "⚠️ 当前模型不支持多模态输入，已自动降级为纯文本模式"
                    )
                    # 只保留文本内容
                    text_parts = [
                        block["text"] for block in message if block["type"] == "text"
                    ]
                    user_message_content = (
                        "\n".join(text_parts) if text_parts else "[多模态内容已跳过]"
                    )
                else:
                    # 将 List[ContentBlock] 转换为 Claude API 期望的格式
                    user_message_content = []
                    for block in message:
                        if block["type"] == "text":
                            user_message_content.append(
                                {"type": "text", "text": block["text"]}
                            )
                        elif block["type"] == "image_url":
                            # Claude API 期望 image 类型，并且需要 source 字段
                            # 这里假设 image_url 是 base64 编码的数据 URL 或普通 URL
                            # 如果是普通 URL，可能需要先下载并转换为 base64
                            # 这里简化处理，假设是 base64 数据 URL
                            image_url_data = block["image_url"]
                            if isinstance(image_url_data, str):
                                # 如果是数据 URL (data:image/jpeg;base64,...)
                                if image_url_data.startswith("data:image"):
                                    # 解析数据 URL
                                    header, data = image_url_data.split(",", 1)
                                    media_type = header.split(":")[1].split(";")[0]
                                    user_message_content.append(
                                        {
                                            "type": "image",
                                            "source": {
                                                "type": "base64",
                                                "media_type": media_type,
                                                "data": data,
                                            },
                                        }
                                    )
                                else:
                                    # 如果是普通 URL，暂时转换为文本描述
                                    # 实际实现可能需要下载图片并转换为 base64
                                    user_message_content.append(
                                        {
                                            "type": "text",
                                            "text": f"[Image URL: {image_url_data}]",
                                        }
                                    )
                            elif isinstance(image_url_data, dict):
                                # 如果已经是 dict 格式，假设符合 Claude API 格式
                                user_message_content.append(image_url_data)
                    else:
                        # 未知类型，忽略或报错
                        pass

            anthropic_messages.append(
                sanitize_message({"role": "user", "content": user_message_content})
            )

            # 累计完整响应
            accumulated_response = ""

            # 准备 system 参数：后端期望数组格式，而不是字符串
            system_param = None
            if system_content:
                # 将字符串转换为数组格式：[{"type": "text", "text": "系统消息内容"}]
                system_param = [{"type": "text", "text": system_content}]

            # 调用 Anthropic API
            from typing import Union

            stream_kwargs: Dict[
                str,
                Union[
                    str,
                    List[MessageParam],
                    int,
                    float,
                    List[List[Dict[str, str]]],
                    List[Dict[str, str]],
                    Dict[str, str],
                ],
            ] = {
                "model": self.model_name,
                "messages": anthropic_messages,
                "max_tokens": getattr(self, "max_tokens", None) or 16000,
            }
            _temperature = getattr(self, "temperature", 0.7)
            if _temperature is not None:
                stream_kwargs["temperature"] = _temperature
            if system_param:
                stream_kwargs["system"] = system_param

            # 动态注入代理认证头，确保主网关重启后 Token 更新生效
            proxy_headers = self._get_proxy_extra_headers()
            if proxy_headers:
                stream_kwargs["extra_headers"] = proxy_headers
            with self.client.messages.stream(**stream_kwargs) as stream:  # type: ignore
                full_response = ""
                for text in stream.text_stream:
                    full_response += text
                    accumulated_response += text
                    yield ("content", text)

            # 将响应添加到消息历史
            if accumulated_response:
                # 将多模态消息转换为字符串表示形式存储在历史中
                user_content = message if isinstance(message, str) else "[多模态消息]"
                self.messages.append(
                    sanitize_message({"role": "user", "content": user_content})
                )
                self.messages.append(
                    {"role": "assistant", "content": accumulated_response}
                )
            else:
                raise Exception("No response from model")

        except Exception as e:
            # 失败时回滚：移除已添加的用户消息（如果存在）
            if len(self.messages) > messages_before_user:
                self.messages = self.messages[:messages_before_user]
            raise Exception(f"Chat failed: {str(e)}")

    def supports_native_tool_calls(self) -> bool:
        return True

    def chat_native_once(
        self,
        message: Optional[Union[str, List[ContentBlock]]],
        tools: List[Dict[str, Any]],
        append_user: bool = True,
    ) -> Tuple[Optional[str], Optional[List[Dict[str, Any]]]]:
        """带原生 tools 的流式对话，返回 (content, tool_calls)。

        - tool_calls 为规范格式 [{"id","name","arguments": <dict>}]；无工具调用时为 None
        - 成功会以规范消息追加 assistant（含 tool_calls）进历史
        - 端点不支持 tools 时降级为纯文本并置 _native_disabled
        """
        if self._native_disabled or not tools:
            content, _ = self._claude_fallback_text(message, append_user)
            return content, None
        if not self.client:
            raise Exception("Anthropic client not initialized")

        # 多模态列表消息暂不走原生（主路径为纯文本）；None 表示工具续轮，仍需原生
        if message is not None and not isinstance(message, str):
            content, _ = self._claude_fallback_text(message, append_user)
            return content, None

        next_key = self._get_next_api_key()
        if next_key:
            self.api_key = next_key
            self.client.api_key = next_key

        # 追加用户消息（工具后续轮 append_user=False，避免重复加空消息）
        # 同时清理孤立代理字符，避免 SDK 编码请求体时抛 UnicodeEncodeError
        if append_user and message:
            self.messages.append(sanitize_message({"role": "user", "content": message}))

        system_text, anthropic_messages = to_anthropic_messages(self.messages)
        if append_user and message:
            anthropic_messages.append(
                sanitize_message({"role": "user", "content": message})
            )

        stream_kwargs: Dict[str, Any] = {
            "model": self.model_name,
            "messages": anthropic_messages,
            "max_tokens": getattr(self, "max_tokens", None) or 16000,
            "tools": tools,
        }
        _temperature = getattr(self, "temperature", 0.7)
        if _temperature is not None:
            stream_kwargs["temperature"] = _temperature
        if system_text:
            stream_kwargs["system"] = [{"type": "text", "text": system_text}]
        proxy_headers = self._get_proxy_extra_headers()
        if proxy_headers:
            stream_kwargs["extra_headers"] = proxy_headers

        # 复用文本协议路径的流式渲染管线（pretty/simple/suppressed 三模式）
        import time
        from jarvis.jarvis_utils.config import get_pretty_output
        from jarvis.jarvis_utils.globals import get_interrupt

        # 工具续轮 message 可能为 None，渲染层需要非 None 的展示消息（中断时保存历史用）
        render_message: Union[str, List[ContentBlock]] = (
            message if message is not None else ""
        )

        # 重试循环：渲染管线检测到输出陷入重复（返回空 content 且无 tool_calls）时重试，
        # 与文本协议路径 chat_until_success 的 while_true 重试机制对齐。
        # 配置了 retry_policy 时次数与等待按策略执行，未配置保持既有 7 次指数退避。
        max_retries = self._retry_max_attempts(7)
        for attempt in range(max_retries):
            # 与文本协议路径 while_true/while_success 对齐：每轮开始前检查中断信号，
            # 用户点击“人工介入”后立即停止重试，避免继续空转重试。
            if get_interrupt() > 0:
                break
            try:
                # 累积器：content 逐块 yield 供流式渲染；final_message 在流结束后存入闭包供外部解析 tool_calls
                content_parts: List[str] = []
                final_message = None
                # 流式异常（如 tools unsupported）被渲染层吞掉后返回空 content，
                # 若不记录，外层会误判为"输出为空/重复"而做无谓的指数退避重试。
                gen_error: Optional[Exception] = None

                def _gen() -> Generator[Tuple[str, str], None, None]:
                    nonlocal final_message, gen_error
                    try:
                        with self.client.messages.stream(**stream_kwargs) as stream:  # type: ignore
                            for text in stream.text_stream:
                                content_parts.append(text)
                                yield ("content", text)
                            final_message = stream.get_final_message()
                    except Exception as _e:
                        gen_error = _e

                start_time = time.time()
                gen = _gen()
                # 已确认支持原生工具的模型：流式异常需向上抛出，交由外层决定，
                # 避免渲染管线吞掉异常后误判为"成功但空输出"而静默降级。
                _raise_on_error = getattr(self, "_native_confirmed", False)
                # 首 token 时间：suppressed 渲染路径不返回该值，先给默认 0.0，
                # 保证类型系统与后续 _print_response_stats 均有定义。
                _ft = 0.0
                if not self.suppress_output:
                    if get_pretty_output():
                        content, _reasoning, _ft = self._chat_with_pretty_output(
                            render_message,
                            start_time,
                            chat_iterator=gen,
                            raise_on_error=_raise_on_error,
                        )
                    else:
                        content, _reasoning, _ft = self._chat_with_simple_output(
                            render_message,
                            start_time,
                            chat_iterator=gen,
                            raise_on_error=_raise_on_error,
                        )
                else:
                    content, _reasoning = self._chat_with_suppressed_output(
                        render_message,
                        chat_iterator=gen,
                        raise_on_error=_raise_on_error,
                    )
                # 渲染层可能提前 break 未耗尽生成器，此处显式耗尽以触发 get_final_message 与 tool_calls 解析
                for _ in gen:
                    pass

                # 从 final_message 解析规范 tool_calls
                tool_calls: List[Dict[str, Any]] = []
                for block in getattr(final_message, "content", None) or []:
                    if getattr(block, "type", None) == "tool_use":
                        tool_calls.append(
                            {
                                "id": getattr(block, "id", ""),
                                "name": getattr(block, "name", ""),
                                "arguments": getattr(block, "input", None) or {},
                            }
                        )

                # 流式异常（如 tools unsupported）被渲染层吞掉后返回空 content，
                # 若不在此向上抛出，外层会误判为"输出为空/重复"而做无谓的指数退避重试。
                # 交由外层 except 按可重试性决定重试或降级。
                if gen_error is not None:
                    raise gen_error

                # 渲染管线检测到输出陷入重复时返回空 content；若同时无 tool_calls，
                # 判定为重复导致空输出，回滚本轮并重试（与文本协议路径一致）。
                if not content and not tool_calls:
                    if attempt < max_retries - 1:
                        sleep_time = self._retry_wait(attempt, 2**attempt)
                        PrettyOutput.auto_print(
                            f"⚠️ 模型输出为空或陷入重复，重试中 ({attempt + 1}/{max_retries})，等待 {sleep_time}s..."
                        )
                        # 分段睡眠以便及时响应中断信号
                        # _retry_wait 返回 float，range() 不接受 float，必须取整
                        for _ in range(int(sleep_time)):
                            if get_interrupt() > 0:
                                break
                            time.sleep(1)
                        if get_interrupt() > 0:
                            break
                        continue
                    # 重试耗尽仍未获得有效输出，跳出循环统一回滚
                    break

                assistant_msg: Dict[str, Any] = {
                    "role": "assistant",
                    "content": content or None,
                }
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                self.messages.append(assistant_msg)
                # 与文本协议 _chat 对齐：打印模型响应统计信息（含工具调用 token）
                if not self.suppress_output:
                    self._print_response_stats(
                        content or "",
                        _reasoning or "",
                        _ft,
                        start_time,
                        tool_calls=tool_calls or None,
                    )
                # 原生请求成功返回，说明该端点确实支持 tools：记录该模型支持原生，
                # 之后即使遇到临时错误也不再降级为纯文本协议。
                self.mark_native_supported()
                return (content or None), (tool_calls or None)
            except Exception as e:
                # 仅可重试的临时性错误才重试（复用外层 7 次循环，指数退避）。
                # 429 限流/过载优先尊重 retry-after 头；重试耗尽后再走原逻辑。
                # 不可重试的确定性错误（如鉴权失败、tools unsupported）直接走下方原逻辑。
                if _is_retryable_error(e) and attempt < max_retries - 1:
                    wait = self._retry_wait(attempt, 2**attempt)
                    if _is_rate_limit_error(e):
                        retry_after = getattr(e, "headers", None)
                        if retry_after:
                            try:
                                wait = max(
                                    wait, float(retry_after.get("retry-after", 0))
                                )
                            except (ValueError, TypeError):
                                pass
                    PrettyOutput.auto_print(
                        f"⚠️ 模型调用失败（{str(e)}），{wait:.0f}s 后重试 ({attempt + 1}/{max_retries})"
                    )
                    for _ in range(int(wait)):
                        if get_interrupt() > 0:
                            break
                        time.sleep(1)
                    if get_interrupt() > 0:
                        break
                    continue
                if getattr(self, "_native_confirmed", False):
                    # 该模型曾被确认支持原生工具调用，不再降级到纯文本协议，
                    # 直接向上抛出，避免静默退化为弱能力路径。
                    raise
                PrettyOutput.auto_print(
                    f"⚠️ 原生工具调用不可用（{str(e)}），本模型将回退纯文本协议"
                )
                self._native_disabled = True
                # 回滚本轮已追加的用户消息，交给纯文本路径重新处理
                if (
                    append_user
                    and message
                    and self.messages
                    and self.messages[-1].get("role") == "user"
                ):
                    self.messages.pop()
                content, _ = self._claude_fallback_text(message, append_user)
                return content, None

        # 重试耗尽仍未获得有效输出，回滚用户消息并返回空
        if (
            append_user
            and message
            and self.messages
            and self.messages[-1].get("role") == "user"
        ):
            self.messages.pop()
        return None, None

    def _claude_fallback_text(
        self,
        message: Optional[Union[str, List[ContentBlock]]],
        append_user: bool,
    ) -> Tuple[Optional[str], Optional[List[Dict[str, Any]]]]:
        """原生失败后的纯文本回退：复用既有 chat() 文本协议。"""
        if message is None:
            return None, None
        parts: List[str] = []
        for typ, text in self.chat(message):
            if typ == "content":
                parts.append(text)
        joined = "".join(parts)
        return (joined or None), None

    def name(self) -> str:
        """
        获取当前使用的模型名称

        返回:
            str: 当前配置的模型名称
        """
        return self.model_name

    @classmethod
    def platform_name(cls) -> str:
        """
        获取当前平台的名称

        返回:
            str: 当前平台的名称
        """
        return "claude"

    def delete_chat(self) -> bool:
        """
        删除当前对话历史

        返回:
            bool: 操作是否成功

        说明:
            如果设置了系统消息，会保留系统消息
        """
        if self.system_message:
            self.messages = [{"role": "system", "content": self.system_message}]
        else:
            self.messages = []
        return True

    def trim_messages(self) -> bool:
        """裁剪消息历史以腾出token空间

        保留所有system消息，并丢弃开头的10条非system消息。

        返回:
            bool: 如果成功腾出空间返回True，否则返回False
        """
        if not self.messages:
            return False

        # 分离system消息和非system消息
        system_messages = [msg for msg in self.messages if msg.get("role") == "system"]
        non_system_messages = [
            msg for msg in self.messages if msg.get("role") != "system"
        ]

        # 如果非system消息少于等于10条，无法裁剪
        if len(non_system_messages) <= 10:
            PrettyOutput.auto_print("⚠️ 非系统消息数量不足，无法裁剪")
            return False

        # 丢弃开头的10条非system消息
        trimmed_messages = non_system_messages[10:]
        trimmed_count = len(non_system_messages) - len(trimmed_messages)

        # 重新组装消息列表：system消息 + 裁剪后的非system消息
        self.messages = system_messages + trimmed_messages

        # 检查裁剪后是否有剩余token
        remaining_tokens = self.get_remaining_token_count()
        if remaining_tokens > 0:
            PrettyOutput.auto_print(
                f"✅ 裁剪成功：丢弃了{trimmed_count}条非system消息，剩余token: {remaining_tokens}"
            )
            return True
        else:
            PrettyOutput.auto_print(f"⚠️ 裁剪失败：剩余token {remaining_tokens} 不足")
            return False

    @classmethod
    def get_required_env_keys(cls) -> List[str]:
        """
        获取Claude平台所需的配置键列表

        返回:
            List[str]: 配置键的列表（对应 llm_config 中的 anthropic_api_key）
        """
        return ["ANTHROPIC_API_KEY"]

    @classmethod
    def get_env_config_guide(cls) -> Dict[str, str]:
        """
        获取配置指导

        返回:
            Dict[str, str]: 配置键名到配置指导的映射
        """
        return {
            "ANTHROPIC_API_KEY": (
                "请输入您的 Anthropic API Key:\n"
                "获取方式:\n"
                "1. 登录 Anthropic 控制台: https://console.anthropic.com/\n"
                "2. 进入 API Keys 页面\n"
                "3. 创建新的 API Key\n"
                "4. 复制 API Key"
            ),
        }

    @classmethod
    def get_env_defaults(cls) -> Dict[str, str]:
        """
        获取Claude平台环境变量的默认值

        返回:
            Dict[str, str]: 环境变量默认值的字典
        """
        return {}
