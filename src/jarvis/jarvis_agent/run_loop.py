# -*- coding: utf-8 -*-
"""
AgentRunLoop: 承载 Agent 的主运行循环逻辑。

阶段一目标（最小变更）：
- 复制现有 _main_loop 逻辑到独立类，使用传入的 agent 实例进行委派调用
- 暂不变更外部调用入口，后续在 Agent._main_loop 中委派到该类
- 保持与现有异常处理、工具调用、用户交互完全一致
"""

import datetime
import os
import re
from enum import Enum
from typing import TYPE_CHECKING
from typing import Any
from typing import List
from typing import Optional
from typing import Union


from jarvis.jarvis_agent.events import AFTER_SUMMARY
from jarvis.jarvis_agent.events import AFTER_TOOL_CALL
from jarvis.jarvis_agent.events import BEFORE_SUMMARY
from jarvis.jarvis_agent.utils import is_auto_complete
from jarvis.jarvis_agent.utils import join_prompts
from jarvis.jarvis_agent.utils import normalize_next_action
from jarvis.jarvis_platform.content_types import ContentBlock
from jarvis.jarvis_utils.config import get_conversation_turn_threshold
from jarvis.jarvis_utils.exception_utils import save_exception
from jarvis.jarvis_utils.config import get_max_input_token_count
from jarvis.jarvis_utils.output import PrettyOutput
from jarvis.jarvis_utils.tag import ot
from jarvis.jarvis_utils.utils import get_context_token_count


def ensure_str(content: Union[str, List[ContentBlock]]) -> str:
    """确保内容为字符串，如果是多模态列表则提取文本部分"""
    if isinstance(content, str):
        return content
    # 提取文本部分
    text_parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text_parts.append(block.get("text", ""))
    return "\n".join(text_parts)


if TYPE_CHECKING:
    # 仅用于类型标注，避免运行时循环依赖
    from . import Agent


class AgentRunLoop:
    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.tool_reminder_rounds = int(os.environ.get("tool_reminder_rounds", 20))
        self.conversation_turn_threshold = get_conversation_turn_threshold()

        # Git diff相关属性
        self._git_diff: Optional[str] = None  # 缓存git diff内容

    def _preprocess_user_input(self, user_input: str) -> str:
        """预处理用户输入（直接返回）

        Args:
            user_input: 原始用户输入

        Returns:
            原始用户输入
        """
        return user_input

    def _postprocess_response(self, response: str) -> str:
        """后处理响应：提取并删除阶段标识，更新到agent属性

        Args:
            response: 原始响应

        Returns:
            处理后的响应（删除阶段标识）
        """
        # 提取阶段标识 [MODE: xxx]
        import re

        # 匹配 [MODE: xxx] 及其后面的连续空行
        mode_pattern = r"^\[MODE:\s*([A-Z_]+)\]\s*\n(\s*\n)*"
        match = re.match(mode_pattern, response, re.MULTILINE)

        if match:
            # 从响应中删除阶段标识及周围的连续空行
            response = re.sub(mode_pattern, "", response, count=1)

        return response

    def _filter_tool_calls_from_response(self, response: str) -> str:
        """从响应中过滤掉工具调用内容

        参数:
            response: 原始响应内容

        返回:
            str: 过滤后的响应内容（不包含工具调用部分）
        """
        from jarvis.jarvis_utils.utils import extract_json_from_text
        from jarvis.jarvis_utils.jsonnet_compat import loads as json_loads

        # 首先移除 <tool_call>工具名称 参数JSON 格式
        tool_call_pattern = r"<tool_call>\s*\w+\s+"
        matches = list(re.finditer(tool_call_pattern, response))

        # 从后往前删除，避免索引变化
        for match in reversed(matches):
            json_start = match.end()
            # 跳过空白字符，找到 { 的位置
            while json_start < len(response) and response[json_start].isspace():
                json_start += 1

            if json_start < len(response) and response[json_start] == "{":
                # 使用 extract_json_from_text 提取完整的JSON对象
                json_str, end_pos = extract_json_from_text(response, json_start)
                if json_str:
                    # 删除从 <tool_call> 到 JSON 结束的整段内容
                    response = response[: match.start()] + response[end_pos:]

        # 纯JSON协议：扫描并移除所有包含name和arguments字段的JSON对象
        # 同时清理周围的 ```json 或 ``` 标记
        filtered = ""
        last_end = 0
        i = 0
        while i < len(response):
            if response[i] == "{":
                json_str, end_pos = extract_json_from_text(response, i)
                if json_str:
                    try:
                        parsed = json_loads(json_str)
                        if (
                            isinstance(parsed, dict)
                            and "name" in parsed
                            and "arguments" in parsed
                        ):
                            # 跳过这个工具调用JSON
                            filtered += response[last_end:i]
                            last_end = end_pos
                            i = end_pos
                            continue
                    except Exception as e:
                        save_exception(
                            e,
                            module="jarvis_agent.run_loop",
                            function="_filter_tool_calls_from_response",
                        )
                        pass
                i += 1
            elif response[i : i + 3] == "```":
                # 检测 ``` 或 ```json 标记，如果是工具调用JSON前后的标记则跳过
                fence_end = i + 3
                # 跳过可选的 "json" 关键字
                if (
                    fence_end < len(response)
                    and response[fence_end : fence_end + 4].lower() == "json"
                ):
                    fence_end += 4
                # 跳过 ``` 后的空白和换行
                while fence_end < len(response) and response[fence_end] in (
                    " ",
                    "\t",
                    "\n",
                    "\r",
                ):
                    fence_end += 1
                # 检查 ``` 之后是否紧跟一个工具调用JSON
                if fence_end < len(response) and response[fence_end] == "{":
                    json_str, json_end = extract_json_from_text(response, fence_end)
                    if json_str:
                        try:
                            parsed = json_loads(json_str)
                            if (
                                isinstance(parsed, dict)
                                and "name" in parsed
                                and "arguments" in parsed
                            ):
                                # 跳过整个 ```json
                                # {...}
                                # ``` 块
                                filtered += response[last_end:i]
                                last_end = json_end
                                i = json_end
                                # 检查结尾是否有 ``` 标记
                                while i < len(response) and response[i] in (
                                    " ",
                                    "\t",
                                    "\n",
                                    "\r",
                                ):
                                    i += 1
                                if i < len(response) and response[i : i + 3] == "```":
                                    i += 3
                                last_end = i
                                continue
                        except Exception as e:
                            save_exception(
                                e,
                                module="jarvis_agent.run_loop",
                                function="_filter_tool_calls_from_response",
                            )
                            pass
                i += 1
            else:
                i += 1
        filtered += response[last_end:]

        # 清理可能留下的多余空行（超过2个连续换行符替换为2个）
        filtered = re.sub(r"\n{3,}", "\n\n", filtered)
        return filtered.strip()

    def _handle_interrupt_with_input(self) -> Optional[str]:
        """处理中断并获取用户补充信息

        返回:
            Optional[str]: 如果用户输入了补充信息，返回格式化字符串；否则返回 None
        """
        from jarvis.jarvis_utils.input import get_multiline_input
        from jarvis.jarvis_utils.input import get_single_line_input

        try:
            user_input = get_multiline_input(
                "⚠ 检测到中断，请输入补充信息（Ctrl+J/Ctrl+]确认，直接回车跳过）",
                print_on_empty=False,
            )
            if user_input and user_input.strip():
                return f"[用户中断] 补充信息：{user_input.strip()}"
        except (KeyboardInterrupt, EOFError):
            # 用户再次中断，询问是否要完全退出
            PrettyOutput.auto_print("🔄 再次检测到中断，请选择操作：")
            PrettyOutput.auto_print("  1. 跳过补充信息，继续执行")
            PrettyOutput.auto_print("  2. 完全退出程序")
            try:
                choice = get_single_line_input("请输入选项（1/2，直接回车默认跳过）：")
                if choice and choice.strip() == "2":
                    raise  # 重新抛出KeyboardInterrupt，让外层处理退出
            except (KeyboardInterrupt, EOFError):
                raise  # 用户再次中断，直接退出
        return None

    def _recover_interrupt_addon(self, ag) -> None:
        """KeyboardInterrupt 恢复。

        文本协议：把用户补充信息并入 addon，置下一轮运行 input handler。
        原生 function calling：补充信息**直接作为下一轮用户输入**交给模型——
        不能放 addon，因为 _call_model 在 run_input_handlers 时若 message 为空会
        `if not message: return ""`，导致消息根本发不出去、又回到输入提示；
        同时清理待执行的工具状态（_pending_native_tool_calls / _native_continue）。
        """
        addon_info = self._handle_interrupt_with_input()

        if ag._native_active():
            ag._pending_native_tool_calls = None
            ag._native_continue = False
            ag.session.prompt = ensure_str(addon_info or "")
            ag.run_input_handlers_next_turn = False
            return

        if addon_info:
            ag.session.addon_prompt = ensure_str(
                join_prompts([ag.session.addon_prompt, addon_info])
            )
        ag.run_input_handlers_next_turn = True

    def _augment_round_prompt(self, prompt) -> Any:
        """组装本轮模型输入：追加全局输入缓冲、并在非空时前置当前时间。

        统一 str / 多模态 List[ContentBlock] 两种形态的注入逻辑。
        全局缓冲区里的消息同样是用户输入（网关/定时器/io_sources 注入），
        注入前需逐条走一遍 input_handler（如 shell 命令、特殊标签），
        被处理器消费（need_return=True）的消息不再注入。
        """
        from jarvis.jarvis_utils.globals import get_input_buffer

        buffered_messages = get_input_buffer()
        if buffered_messages:
            processed_messages = self._process_buffered_messages(buffered_messages)
            if processed_messages:
                supplement = "\n\n[用户补充]\n" + "\n".join(processed_messages)
                if isinstance(prompt, str):
                    prompt = prompt + supplement
                else:
                    prompt = list(prompt) + [{"type": "text", "text": supplement}]

        has_prompt_content = (
            bool(prompt.strip()) if isinstance(prompt, str) else len(prompt) > 0
        )
        if has_prompt_content:
            current_time_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            time_prompt = f"[当前时间：{current_time_str}]\n\n"
            # 插件 prompt 片段（prompt_segments 扩展点，Issue #379）：
            # round_prefix 锚点插在本轮消息最前面（内置「当前时间」之后）。
            # 无插件注册时为空串，行为与引入该扩展点前完全一致。
            plugin_prefix = self._render_plugin_segments("round_prefix", prompt)
            if plugin_prefix:
                time_prompt = f"[当前时间：{current_time_str}]\n\n{plugin_prefix}\n\n"
            if isinstance(prompt, str):
                prompt = time_prompt + prompt
            else:
                prompt = [{"type": "text", "text": time_prompt}] + prompt
        return prompt

    def _process_buffered_messages(self, messages: List[str]) -> List[str]:
        """对全局缓冲区消息逐条执行 input_handler。

        与用户直接输入一致：命中处理器（need_return=True，如 shell 命令、
        特殊标签）的消息视为已处理，不再注入模型；其余返回处理后的文本。
        """
        processed: List[str] = []
        for message in messages:
            try:
                result = self.agent._process_input(message)
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_agent.run_loop",
                    function="_process_buffered_messages",
                )
                processed.append(message)
                continue
            if self.agent._last_handler_returned:
                # 已被输入处理器消费（如执行了 shell 命令），不再注入
                continue
            if result:
                processed.append(ensure_str(result))
        return processed

    def _render_plugin_segments(self, anchor: str, prompt) -> str:
        """渲染指定锚点下的插件 prompt 片段（prompt_segments 扩展点）。

        未注册任何片段或渲染失败时返回空字符串，保证无插件时行为不变。

        参数:
            anchor: 插入锚点，取值见 ``jarvis_agent.prompt_segments.ANCHORS``
            prompt: 本轮待发送的消息（str 或多模态内容块列表）

        返回:
            str: 拼接后的片段文本；无片段时为空字符串
        """
        try:
            from jarvis.jarvis_agent.prompt_segments import PromptSegmentRegistry

            registry = PromptSegmentRegistry.instance()
            if not registry.has_segments():
                return ""
            return registry.render(
                anchor,
                {
                    "agent": self.agent,
                    "model": getattr(self.agent, "model", None),
                    "messages": prompt,
                    "tools": self.agent.get_tool_registry(),
                },
            )
        except Exception:
            return ""

    def _resolve_compressor_trigger_ratio(
        self,
        model_instance,
        max_input_tokens: int,
        remaining_tokens: int,
    ) -> float:
        """解析上下文压缩触发阈值（已用比例）。

        插件可通过 ``context_compressors`` 声明 ``trigger_ratio`` 覆盖默认阈值；
        未声明任何插件策略或未命中时返回内置默认值，保证行为与引入前一致。

        Args:
            model_instance: 平台模型实例
            max_input_tokens: 上下文窗口大小
            remaining_tokens: 当前剩余 token 数

        Returns:
            float: 触发阈值（已用比例），默认 0.90
        """
        default_ratio = 0.90
        try:
            if max_input_tokens <= 0:
                return default_ratio
            from jarvis.jarvis_agent.context_compressors import (
                ContextCompressorRegistry,
            )

            registry = ContextCompressorRegistry.instance()
            if not registry.has_compressors():
                return default_ratio
            used_ratio = 1.0 - (remaining_tokens / max_input_tokens)
            model_name = str(getattr(model_instance, "model_name", "") or "")
            override = registry.should_trigger(model_name, used_ratio)
            if override is None:
                return default_ratio
            return float(override)
        except Exception:
            return default_ratio

    def _apply_plugin_compression(
        self,
        model_instance,
        max_input_tokens: int,
        remaining_tokens: int,
        trigger_reason: str,
    ) -> bool:
        """尝试用插件声明的上下文压缩策略压缩历史（context_compressors 扩展点）。

        插件策略按优先级依次尝试，首个返回合法消息列表的策略生效并写回模型
        历史；无插件策略、全部返回 None 或结果非法时返回 False，由调用方
        降级到内置压缩流程（行为与引入本扩展点前一致）。

        Args:
            model_instance: 平台模型实例
            max_input_tokens: 上下文窗口大小
            remaining_tokens: 当前剩余 token 数
            trigger_reason: 触发原因描述

        Returns:
            bool: 是否已由插件策略完成压缩
        """
        try:
            from jarvis.jarvis_agent.context_compressors import (
                ContextCompressorRegistry,
            )

            registry = ContextCompressorRegistry.instance()
            if not registry.has_compressors():
                return False
            messages = model_instance.get_messages() or []
            if not messages:
                return False
            used_ratio = (
                1.0 - (remaining_tokens / max_input_tokens)
                if max_input_tokens > 0
                else 0.0
            )
            ctx = {
                "agent": self.agent,
                "model": model_instance,
                "model_name": str(getattr(model_instance, "model_name", "") or ""),
                "context_window": max_input_tokens,
                "token_count": max(0, max_input_tokens - remaining_tokens),
                "remaining_tokens": remaining_tokens,
                "used_ratio": used_ratio,
                "trigger_reason": trigger_reason,
                "messages": messages,
            }
            compressed = registry.compress(messages, ctx)
            if compressed is None:
                return False
            model_instance.set_messages(compressed)
            return True
        except Exception:
            return False

    def check_and_compress_context(
        self,
        model_instance,
        current_message_tokens: int = 0,
    ) -> None:
        """检查并压缩对话上下文

        自动压缩触发检查：在调用模型前检查（基于剩余token数量或对话轮次）

        Args:
            model_instance: 平台模型实例（BasePlatform子类实例）
            current_message_tokens: 当前消息的token数
        """
        conversation_turn = model_instance.get_conversation_turn()
        try:
            # 获取剩余token数量
            remaining_tokens = model_instance.get_remaining_token_count()
            max_input_tokens = model_instance._get_platform_max_input_token_count()

            # 从剩余token中减去当前消息的token数
            remaining_tokens -= current_message_tokens

            # 插件可声明 trigger_ratio 覆盖默认触发阈值（context_compressors
            # 扩展点，Issue #380）。未声明时沿用内置 90% 阈值，行为不变。
            trigger_ratio = self._resolve_compressor_trigger_ratio(
                model_instance, max_input_tokens, remaining_tokens
            )

            # 检查是否满足压缩触发条件
            # 条件1：剩余token低于 (1 - trigger_ratio)（默认即已使用超过 90%）
            token_limit_triggered = max_input_tokens > 0 and remaining_tokens <= int(
                max_input_tokens * (1.0 - trigger_ratio)
            )

            # 条件2：对话轮次超过阈值（检查当前轮次+1，因为本次调用会增加一轮）
            # 阈值按当前模型上下文大小动态计算：max_input_tokens / 1000
            conversation_turn_threshold = get_conversation_turn_threshold(
                max_input_tokens
            )
            turn_limit_triggered = (conversation_turn + 1) > conversation_turn_threshold

            # 预压缩触发条件：剩余token低于25%（即已使用超过75%）
            # 在后台启动预压缩，提前生成摘要，90%真正触发时直接使用
            pre_compress_triggered = (
                max_input_tokens > 0
                and remaining_tokens <= int(max_input_tokens * 0.25)
                and not token_limit_triggered
            )
            # 预压缩触发条件2：对话轮次达到阈值的 80%（检查当前轮次+1，因为本次调用会增加一轮）
            # 与 token 预压缩同源，提前在后台生成摘要，轮次真正到顶触发压缩时直接使用
            turn_pre_compress_triggered = (
                conversation_turn + 1
            ) >= int(conversation_turn_threshold * 0.8) and not turn_limit_triggered
            if pre_compress_triggered or turn_pre_compress_triggered:
                # 启动后台预压缩（静默执行，不阻塞主流程）
                self.agent._start_background_pre_compression()

            should_compress = token_limit_triggered or turn_limit_triggered

            # 后台预压缩已完成：立即应用摘要压缩上下文，无需等到 90% 阈值
            # （90% 触发时 _adaptive_compression 内部也会应用，此处处理未到 90% 的情况）
            if (
                not should_compress
                and self.agent._pre_compressed_summary
                and not self.agent._pre_compressing
            ):
                if self.agent._check_and_use_pre_compressed_summary():
                    return

            if should_compress:
                # 检查是否由当前消息过长导致
                current_prompt = self.agent.session.prompt
                if current_prompt and current_message_tokens > 0:
                    # 计算当前消息占总token的比例
                    total_tokens = (
                        max_input_tokens - remaining_tokens + current_message_tokens
                    )
                    message_ratio = (
                        current_message_tokens / total_tokens if total_tokens > 0 else 0
                    )

                    # 如果当前消息超过总token的30%，进行截断处理
                    if message_ratio > 0.3:
                        # 截断策略：保留前后20%
                        # 注意：current_prompt 可能是字符串或多模态列表
                        if isinstance(current_prompt, str):
                            content_length = len(current_prompt)
                            keep_start = int(content_length * 0.2)
                            keep_end = max(1, int(content_length * 0.2))

                            truncated_prompt = (
                                current_prompt[:keep_start]
                                + "\n...[中间部分已省略]...\n"
                                + current_prompt[-keep_end:]
                            )
                        else:
                            # 对于多模态内容，暂时跳过截断
                            truncated_prompt = current_prompt

                        # 更新prompt并重新计算token
                        self.agent.session.prompt = truncated_prompt
                        # 注意：truncated_prompt 可能是字符串或多模态列表
                        if isinstance(truncated_prompt, str):
                            current_message_tokens = get_context_token_count(
                                truncated_prompt
                            )
                        else:
                            # 对于多模态内容，暂时设为0
                            # TODO: 实现更精确的多模态token计算
                            current_message_tokens = 0

                        # 重新计算剩余token并判断是否还需要压缩
                        remaining_tokens = model_instance.get_remaining_token_count()
                        remaining_tokens -= current_message_tokens
                        token_limit_triggered = (
                            max_input_tokens > 0
                            and remaining_tokens
                            <= int(max_input_tokens * (1.0 - trigger_ratio))
                        )
                        should_compress = token_limit_triggered or turn_limit_triggered

                        if not should_compress:
                            return  # 直接返回，不执行压缩

                # 确定触发原因
                if token_limit_triggered and turn_limit_triggered:
                    trigger_reason = "Token和轮次双重限制触发"
                elif token_limit_triggered:
                    trigger_reason = "Token限制触发"
                else:
                    trigger_reason = "对话轮次限制触发"

                try:
                    # 优先交给插件声明的上下文压缩策略（context_compressors
                    # 扩展点，Issue #380）：首个返回非 None 的策略生效；
                    # 无插件策略或全部返回 None 时走内置压缩，行为不变。
                    if self._apply_plugin_compression(
                        model_instance,
                        max_input_tokens,
                        remaining_tokens,
                        trigger_reason,
                    ):
                        return

                    # 使用自适应压缩：根据任务类型动态选择压缩策略
                    compression_success = self.agent._adaptive_compression()

                    if compression_success:
                        # 自适应压缩成功，摘要已作为消息插入到历史中
                        pass
                    else:
                        # 自适应压缩失败，回退到完整摘要压缩
                        summary_text = self.agent._summarize_and_clear_history(
                            trigger_reason=trigger_reason
                        )

                        if summary_text:
                            # 将摘要加入addon_prompt，维持上下文连续性
                            self.agent.session.addon_prompt = ensure_str(
                                join_prompts(
                                    [self.agent.session.addon_prompt, summary_text]
                                )
                            )
                            # 全量压缩清空了 session.prompt，设置强制继续标志，
                            # 使后续轮次即使无工具调用也不落入 _get_next_user_action 交还用户
                            self.agent._force_continue_after_compress = True
                except Exception:
                    # 压缩失败不影响对话流程
                    pass
        except Exception:
            # 压缩检查失败不影响对话流程
            pass

    def _handle_summary(self, ag, current_response: str) -> tuple[bool, str]:
        """处理SUMMARY标记

        参数:
            ag: agent实例
            current_response: 当前响应内容

        返回:
            tuple[bool, str]: (是否继续下一轮, 处理后的响应内容)
        """

        if ot("!!!SUMMARY!!!") not in current_response:
            return False, current_response

        # 移除标记，避免在后续处理中出现
        current_response = current_response.replace(ot("!!!SUMMARY!!!"), "").strip()
        # 在总结前获取git diff（仅对CodeAgent类型）
        try:
            if hasattr(ag, "start_commit") and ag.start_commit:
                self._git_diff = self.get_git_diff()
            else:
                self._git_diff = None
        except KeyboardInterrupt:
            raise
        except Exception as e:
            self._git_diff = f"获取git diff失败: {str(e)}"
        # 广播总结前事件（手动触发总结场景，不影响主流程）
        # 注意：此场景为用户主动请求总结，auto_completed=False
        # 与 _complete_task 中的自动总结场景（auto_completed=True）互补
        try:
            ag.event_bus.emit(
                BEFORE_SUMMARY,
                agent=ag,
                prompt=current_response,
                auto_completed=False,
            )
        except Exception as e:
            save_exception(
                e, module="jarvis_agent.run_loop", function="_handle_summary"
            )
            pass
        # 直接使用全量总结
        summary_text = ag._summarize_and_clear_history(trigger_reason="手动触发")
        # 广播总结后事件（手动触发总结场景，不影响主流程）
        try:
            ag.event_bus.emit(
                AFTER_SUMMARY,
                agent=ag,
                summary=summary_text,
            )
        except Exception as e:
            save_exception(
                e, module="jarvis_agent.run_loop", function="_handle_summary"
            )
            pass
        if summary_text:
            # 将摘要作为下一轮的附加提示加入，从而维持上下文连续性
            ag.session.addon_prompt = ensure_str(
                join_prompts([ag.session.addon_prompt, summary_text])
            )
        # 如果响应中还有其他内容，继续处理；否则继续下一轮
        if not current_response:
            return True, current_response
        return False, current_response

    def _handle_tool_calls(self, ag, current_response: str) -> tuple[bool, Any, str]:
        """处理工具调用

        参数:
            ag: agent实例
            current_response: 当前响应内容

        返回:
            tuple[bool, Any, str]: (是否需要返回结果, 返回的结果或None, safe_tool_prompt)
                - 如果工具要求立即返回结果，返回 (True, tool_prompt, safe_tool_prompt)
                - 如果需要继续下一轮，返回 (True, None, safe_tool_prompt)
                - 否则返回 (False, None, safe_tool_prompt) 继续执行后续逻辑
        """
        # 重复工具调用检测（文本协议）：先记录再执行，便于按级别阻断本次执行
        repeat_tip: Optional[str] = None
        repeat_level = "none"
        try:
            from jarvis.jarvis_agent.tool_executor import _parse_tool_call_args

            parsed_calls = _parse_tool_call_args(current_response or "")
            repeat_tip = ag._record_tool_call_for_repeat(parsed_calls)
            repeat_level = ag._get_same_tool_call_repeat_level()
        except Exception:
            pass

        if repeat_level == "abort":
            # 硬终止：不执行工具，直接返回结果终止当前循环
            abort_msg = ag._abort_for_repeated_tool_call()
            ag.session.prompt = join_prompts([ag.session.prompt, abort_msg])
            return True, abort_msg, abort_msg

        if repeat_level in ("warn", "block", "compress"):
            # 阻断本次执行：回填提示让模型自行脱困
            if repeat_level == "warn":
                block_msg = (
                    f"该工具调用因连续 {ag._same_tool_call_count} 次以相同参数重复调用已被阻断，"
                    "未执行。请停止重复调用：重新审视已有结果，改变参数或换用其他工具，"
                    "或直接给出结论。"
                )
            else:
                block_msg = (
                    f"该工具调用因连续 {ag._same_tool_call_count} 次以相同参数重复调用已被阻断，"
                    "未执行。请改变参数、换用其他工具，或直接给出结论。"
                )
            ag.session.prompt = join_prompts([ag.session.prompt, block_msg])
            if repeat_level == "compress":
                ag._compress_for_repeated_tool_call()
            return True, None, block_msg

        try:
            need_return, tool_prompt = ag._call_tools(current_response)
        except KeyboardInterrupt:
            # 获取用户补充信息并继续执行
            self._recover_interrupt_addon(ag)
            need_return = False
            tool_prompt = ""

        # 如果工具要求立即返回结果（例如 SEND_MESSAGE 需要将字典返回给上层），直接返回该结果
        if need_return:
            ag._no_tool_call_count = 0
            safe_tool_prompt = tool_prompt if isinstance(tool_prompt, str) else ""
            return True, tool_prompt, safe_tool_prompt

        # 将上一个提示和工具提示安全地拼接起来（仅当工具结果为字符串时）
        safe_tool_prompt = tool_prompt if isinstance(tool_prompt, str) else ""

        # 二次泄露防护：工具输出可能含真实敏感值，回填历史前脱敏
        if safe_tool_prompt:
            safe_tool_prompt = ag._sanitize_tool_output(safe_tool_prompt)

        ag.session.prompt = join_prompts([ag.session.prompt, safe_tool_prompt])

        # 重复工具调用检测（文本协议）已在执行前完成，此处仅注入防重复提示词
        if repeat_tip:
            ag.session.prompt = join_prompts([ag.session.prompt, repeat_tip])

        # 广播工具调用后的事件：emit 会按优先级调用所有订阅回调
        # （此前先手动遍历 _listeners 再 emit，导致同一批回调被派发两次）
        try:
            ag.event_bus.emit(
                AFTER_TOOL_CALL,
                agent=ag,
                current_response=current_response,
                need_return=need_return,
                tool_prompt=tool_prompt,
            )
        except Exception as e:
            save_exception(
                e, module="jarvis_agent.run_loop", function="_handle_tool_calls"
            )
            pass

        # 检查是否需要继续
        if ag.session.prompt or ag.session.addon_prompt:
            ag._no_tool_call_count = 0
            return True, None, safe_tool_prompt

        return False, None, safe_tool_prompt

    def _collect_auto_complete_context(self, ag) -> str:
        """收集自动完成所需的上下文信息

        参数:
            ag: agent实例

        返回:
            str: 格式化的上下文信息字符串
        """
        context_parts = []

        # 0. 检查当前目标（goal_content 非空时作为完成判断条件之一）
        goal_content = getattr(ag, "goal_content", "")
        if goal_content and goal_content.strip():
            context_parts.append(f"🎯 当前目标：{goal_content.strip()}")

        # 1. 检查代码修改情况
        try:
            if hasattr(ag, "start_commit") and ag.start_commit:
                from jarvis.jarvis_utils.git_utils import get_latest_commit_hash

                current_commit = get_latest_commit_hash()
                if current_commit and ag.start_commit != current_commit:
                    context_parts.append("✅ 检测到代码修改。")
                else:
                    context_parts.append("⚠ 未检测到代码修改。")
        except Exception:
            context_parts.append("❓ 无法检测代码修改情况。")

        # 2. 检查未完成任务情况
        all_unfinished_tasks = []
        try:
            if hasattr(ag, "task_list_manager") and ag.task_list_manager.task_lists:
                for task_list_id, task_list in ag.task_list_manager.task_lists.items():
                    summary = ag.task_list_manager.get_task_list_summary(task_list_id)
                    if summary:
                        for task in summary.get("tasks", []):
                            if task.get("status") in ["pending", "running"]:
                                all_unfinished_tasks.append(
                                    {
                                        "task_id": task.get("task_id"),
                                        "task_name": task.get("task_name"),
                                        "task_desc": task.get("task_desc", "")[:100]
                                        + "..."
                                        if len(task.get("task_desc", "")) > 100
                                        else task.get("task_desc", ""),
                                        "status": task.get("status"),
                                        "task_list_id": task_list_id,
                                        "main_goal": summary.get("main_goal", ""),
                                    }
                                )
        except Exception as e:
            save_exception(
                e,
                module="jarvis_agent.run_loop",
                function="_collect_auto_complete_context",
            )
            pass

        if all_unfinished_tasks:
            context_parts.append(
                f"📋 检测到 {len(all_unfinished_tasks)} 个未完成任务："
            )
            for task in all_unfinished_tasks[:5]:  # 最多显示5个
                context_parts.append(
                    f"  - {task.get('task_name', 'Unknown')}: {task.get('status', 'Unknown')}"
                )
        else:
            context_parts.append("✅ 没有未完成的任务。")

        return "\n".join(context_parts)

    def _execute_auto_complete(self, ag, current_response: str) -> tuple[bool, Any]:
        """执行自动完成操作

        参数:
            ag: agent实例
            current_response: 当前响应内容

        返回:
            tuple[bool, Any]: (是否继续下一轮, 返回的结果或None)
                - 如果需要继续下一轮，返回 (True, None)
                - 如果需要返回结果，返回 (False, result)
        """
        # 自动完成时，执行commit流程（参考builtin_input_handler中commit命令实现）
        if (
            hasattr(ag, "git_manager")
            and hasattr(ag, "start_commit")
            and ag.start_commit
        ):
            try:
                from jarvis.jarvis_utils.git_utils import get_latest_commit_hash

                end_commit = get_latest_commit_hash()
                commits = ag.git_manager.show_commit_between(
                    ag.start_commit, end_commit
                )
                ag.git_manager.handle_commit_confirmation(
                    commits,
                    ag.start_commit,
                    prefix=getattr(ag, "prefix", ""),
                    suffix=getattr(ag, "suffix", ""),
                    agent=ag,
                    post_process_func=getattr(
                        getattr(ag, "post_process_manager", None),
                        "post_process_modified_files",
                        None,
                    ),
                    skip_confirm=True,
                )
                # 标记自动完成已提交，避免 CodeAgent.run 再次提交
                try:
                    ag._auto_commit_done = True
                except Exception:
                    pass
            except Exception as e:
                save_exception(
                    e, module="jarvis_agent.run_loop", function="_execute_auto_complete"
                )

        if ag.return_control_on_auto_complete:
            ag.return_control_on_auto_complete = False
            if ag.non_interactive:
                ag.set_non_interactive(False)
            ag.run_input_handlers_next_turn = True
            return True, None
        else:
            # 完成校验 Hook：自动完成时、生成总结之前执行（仅拦截自动完成链路）
            # 任一校验回调返回 False/(False, reason) 即阻止完成，把拒绝原因作为
            # 提示词注入对话，返回 (True, None) 让 agent 回到主循环继续执行。
            try:
                rejected_reason = ag._run_before_complete_check(
                    auto_completed=True,
                    need_summary=getattr(ag, "need_summary", True),
                )
            except Exception:
                # 校验异常不阻塞主流程，视为通过
                rejected_reason = None
            if rejected_reason is not None:
                ag.set_addon_prompt(
                    f"[完成校验未通过] 本次任务未能完成，原因：{rejected_reason}。"
                    "请根据原因修正后继续执行，直到校验通过。"
                )
                return True, None
            # 先运行_complete_task，触发记忆整理/事件等副作用，再决定返回值
            # 非交互模式下完成任务时生成总结：返回 _complete_task 的总结结果，
            # 而非退化为 current_response（!!!COMPLETE!!! 标记）。
            # 总结失败/为空时回退「任务完成」，不抛异常阻塞主流程。
            try:
                result = ag._complete_task(auto_completed=True)
            except Exception:
                return False, "任务完成"
            if getattr(ag, "non_interactive", False) and getattr(
                ag, "_summary_on_complete", False
            ):
                try:
                    if not result or not str(result).strip():
                        return False, "任务完成"
                    return False, result
                except Exception:
                    return False, "任务完成"
            # 若不需要summary，则将最后一条LLM输出作为返回值
            if not getattr(ag, "need_summary", True):
                return False, current_response
            return False, result

    def _track_no_tool_call(
        self, ag, safe_tool_prompt: str, current_response: str
    ) -> tuple[bool, Any]:
        """跟踪无工具调用情况并在必要时尝试修复

        核心逻辑：
        - 首轮检测：若为首轮且无工具调用，触发 cheap LLM 判断是否应调用工具
        - 后续轮次：沿用原有逻辑（连续2次无工具调用时修复）

        参数:
            ag: agent实例
            safe_tool_prompt: 安全的工具提示内容
            current_response: 当前响应内容

        返回:
            tuple[bool, Any]: (是否继续下一轮, 返回的结果或None)
                - 如果需要继续下一轮，返回 (True, None)
                - 如果需要返回结果，返回 (False, result)
                - 否则返回 (False, None) 继续执行后续逻辑
        """
        # 检查是否有工具调用：如果tool_prompt不为空，说明有工具被调用
        has_tool_call = bool(safe_tool_prompt and safe_tool_prompt.strip())
        # 保存当前响应内容供用户手动修复工具调用
        ag._last_response_content = current_response

        # 【新增】首轮检测：若为首轮且无工具调用，触发cheap LLM判断
        # 注意：无论首轮是否有工具调用，都需重置标志，避免后续轮次误触发
        is_first_run = getattr(ag, "_first_run_occurred", False)
        ag._first_run_occurred = False
        if is_first_run and not has_tool_call:
            try:
                from jarvis.jarvis_platform.registry import PlatformRegistry
                from jarvis.jarvis_agent.utils import build_fix_prompt

                # 创建临时cheap LLM，避免额外成本
                platform_registry = PlatformRegistry()
                cheap_model = platform_registry.get_cheap_platform()

                # 构建询问提示词：含用户原始输入、LLM响应、工具列表摘要
                tool_list_summary = ag.get_tool_usage_prompt()
                # 截取工具列表摘要，避免过长
                if len(tool_list_summary) > 2000:
                    tool_list_summary = (
                        tool_list_summary[:2000] + "\n...(工具列表过长，已截断)"
                    )

                ask_prompt = (
                    "以下是Agent首轮的输出，请判断是否需要调用工具。\n\n"
                    f"用户输入：{ag.original_user_input}\n\n"
                    f"Agent响应：{current_response[:1000]}\n\n"
                    f"可用工具摘要：{tool_list_summary}\n\n"
                    "请判断：Agent是否应该调用工具来完成此任务？\n"
                    "如果应该调用工具，请回复 <!!!YES!!!>\n"
                    "如果不需要调用工具（如纯对话、问候等），请回复 <!!!NO!!!>"
                )

                # 调用cheap LLM获取判断结果
                judgment = cheap_model.chat_until_success(ask_prompt)

                if "<!!!YES!!!>" in judgment:
                    # 应调用工具，注入FixToolCall提示词
                    fix_prompt = build_fix_prompt(
                        content=current_response,
                        error_msg="首轮未调用工具，请据工具说明修正输出",
                        tool_usage=ag.get_tool_usage_prompt(),
                    )
                    ag.set_addon_prompt(fix_prompt)
                    ag._no_tool_call_count = 0
                    # 注入修复提示后立即继续下一轮，与LLM交互
                    return True, None
                else:
                    # 不应调用工具或判断不明确，静默跳过
                    ag._no_tool_call_count = 0
                    return False, None

            except Exception:
                # 异常时静默跳过，不影响主流程
                ag._no_tool_call_count = 0
                return False, None

        # 【原有逻辑】非首轮或已有工具调用时，沿用原有逻辑
        # 在非交互模式下，跟踪连续没有工具调用的次数
        if ag.non_interactive:
            if has_tool_call:
                # 有工具调用，重置计数器
                ag._no_tool_call_count = 0
            else:
                # 没有工具调用，增加计数器
                ag._no_tool_call_count += 1
                # 如果连续2次没有工具调用，尝试使用大模型修复
                if ag._no_tool_call_count >= 2:
                    from jarvis.jarvis_agent.utils import fix_tool_call_with_llm

                    error_msg = "连续2次对话无工具调用，请使用工具来完成当前任务"

                    # 尝试使用大模型修复
                    fixed_content = fix_tool_call_with_llm(
                        current_response, ag, error_msg
                    )

                    if fixed_content:
                        # 修复成功，直接重新解析并执行工具调用
                        need_return, tool_prompt = ag._call_tools(fixed_content)

                        # 如果工具要求立即返回结果，直接返回该结果
                        if need_return:
                            ag._no_tool_call_count = 0
                            return False, tool_prompt

                        # 将上一个提示和工具提示安全地拼接起来
                        safe_tool_prompt = (
                            tool_prompt if isinstance(tool_prompt, str) else ""
                        )

                        ag.session.prompt = join_prompts(
                            [ag.session.prompt, safe_tool_prompt]
                        )
                    else:
                        # 修复失败，发送工具使用提示
                        tool_usage_prompt = ag.get_tool_usage_prompt()
                        ag.set_addon_prompt(tool_usage_prompt)

                    # 重置计数器，避免重复添加
                    ag._no_tool_call_count = 0

        # 默认不继续，走主循环后续逻辑
        return False, None

    @staticmethod
    def _parse_verdict(text: str) -> Optional[bool]:
        """解析核查结论。

        严格匹配独立行 ``[结论] YES`` / ``[结论] NO``（允许行首空白与大小写），
        避免正文中顺带提及 ``YES``/``NO`` 造成误判。

        返回:
            Optional[bool]: True=完成，False=未完成，None=无法确定
        """
        if not text:
            return None
        pattern = re.compile(
            r"^\s*\[结论\]\s*(YES|NO)\s*$", re.IGNORECASE | re.MULTILINE
        )
        matches = pattern.findall(text)
        if not matches:
            return None
        # 取最后一次出现，尊重模型最终的结论
        return matches[-1].upper() == "YES"

    def _verify_completion_with_tools(
        self, ag, confirm_prompt: str, max_rounds: int
    ) -> Optional[bool]:
        """在确认阶段运行可调工具的核查子循环，返回结构化结论。

        模型可在核查期间调用工具（跑测试、看 git diff、查任务列表等）核实是否
        真正完成，每轮执行工具后把结果回填，直到模型给出 ``[结论] YES/NO`` 或
        达到轮次上限。核查过程使用独立的对话历史，结束后恢复，不污染主会话。

        参数:
            ag: agent 实例
            confirm_prompt: 核查起始提示词
            max_rounds: 最大核查轮次（<=0 时退化为单次文本确认，不调工具）

        返回:
            Optional[bool]: True=完成，False=未完成，None=无法确定（fail-closed）
        """
        model = getattr(ag, "model", None)
        if model is None:
            return None

        # 隔离：保存主会话历史，核查结束后恢复（异常也保证恢复）
        saved_messages = None
        can_restore = hasattr(model, "get_messages") and hasattr(model, "set_messages")
        if can_restore:
            try:
                saved_messages = model.get_messages()
            except Exception:
                can_restore = False

        try:
            if max_rounds <= 0:
                # 退回旧的单次文本确认（不允许调工具）
                resp = ag._call_model(confirm_prompt, False, False)
                return self._parse_verdict(resp)

            if ag._native_active():
                return self._verify_native_loop(ag, confirm_prompt, max_rounds)
            return self._verify_text_loop(ag, confirm_prompt, max_rounds)
        finally:
            if can_restore and saved_messages is not None:
                try:
                    model.set_messages(saved_messages)
                except Exception:
                    pass
            # 清理核查残留状态，避免影响主循环
            try:
                ag._pending_native_tool_calls = None
                ag._native_continue = False
            except Exception:
                pass

    def _verify_native_loop(
        self, ag, confirm_prompt: str, max_rounds: int
    ) -> Optional[bool]:
        """原生 function calling 下的核查子循环。"""
        from jarvis.jarvis_utils.globals import get_interrupt

        model = ag.model
        tools = ag._native_tools()
        content, calls = model.chat_native_once(confirm_prompt, tools, append_user=True)
        # rounds 记录已完成的模型调用轮次（首轮已调用一次）
        rounds = 1
        while True:
            if not calls:
                verdict = self._parse_verdict(content or "")
                if verdict is not None:
                    return verdict
                # 无工具调用且无结论：已无法进一步核实，fail-closed
                return None
            if rounds >= max_rounds or get_interrupt():
                return None
            rounds += 1
            ag._pending_native_tool_calls = calls
            ag._execute_pending_native_calls()
            content, calls = model.chat_native_once(None, tools, append_user=False)

    def _verify_text_loop(
        self, ag, confirm_prompt: str, max_rounds: int
    ) -> Optional[bool]:
        """文本协议下的核查子循环：调模型 → 执行工具 → 结果回填 prompt。"""
        from jarvis.jarvis_utils.globals import get_interrupt

        prompt = confirm_prompt
        rounds = 0
        while True:
            # 达轮次上限（max_rounds 表示最多模型调用轮次）：不再调用，fail-closed
            if rounds >= max_rounds or get_interrupt():
                return None
            rounds += 1
            resp = ag._call_model(prompt, False, False)
            verdict = self._parse_verdict(resp or "")
            if verdict is not None:
                return verdict
            # 尝试执行文本协议工具调用
            try:
                _need_return, tool_result = ag._call_tools(resp or "")
            except Exception:
                return None
            tool_text = tool_result if isinstance(tool_result, str) else ""
            if not tool_text.strip():
                # 无工具调用且无结论：无法进一步核实，fail-closed
                return None
            prompt = join_prompts(
                [
                    "以下是工具执行结果，请据此继续核实任务是否真正完成。\n",
                    tool_text,
                    "\n请继续：如需更多信息可继续调用工具；"
                    "核实完毕后，在独立行输出 [结论] YES 或 [结论] NO。",
                ]
            )

    def _check_auto_complete(self, ag, current_response: str) -> tuple[bool, Any]:
        """检查并处理自动完成

        参数:
            ag: agent实例
            current_response: 当前响应内容

        返回:
            tuple[bool, Any]: (是否继续下一轮, 返回的结果或None)
                - 如果需要继续下一轮，返回 (True, None)
                - 如果需要返回结果，返回 (False, result)
                - 否则返回 (False, None) 继续执行后续逻辑
        """
        if not (ag.auto_complete and is_auto_complete(current_response)):
            return False, None

        ag._no_tool_call_count = 0

        if ag.non_interactive:
            # 非交互模式：必须经过LLM二次确认
            # 收集上下文信息
            context = self._collect_auto_complete_context(ag)

            # 构建确认提示
            confirm_prompt_parts = ["检测到自动完成标记，请确认是否完成当前任务。\n"]
            confirm_prompt_parts.append(context)
            confirm_prompt_parts.append(
                "\n⚠️ 重要：在确认完成之前，必须验证所有验收准则都已通过："
            )
            # 【Goal】当前目标非空时，要求先核对目标是否已达成
            goal_content = getattr(ag, "goal_content", "")
            if goal_content and goal_content.strip():
                confirm_prompt_parts.append(
                    f"\n🎯 当前目标：{goal_content.strip()}\n"
                    "请先核对当前目标是否已达成；"
                    "若目标尚未达成，请回复 <!!!NO!!!> 并继续执行任务。"
                )
            confirm_prompt_parts.append("1. 检查任务目标是否完全达成")
            confirm_prompt_parts.append("2. 验证所有交付物是否符合要求")
            confirm_prompt_parts.append("3. 确认没有遗漏或未完成的工作项")
            confirm_prompt_parts.append("4. 确保结果质量符合预期标准")
            confirm_prompt_parts.append(
                "\n你可以在核实期间调用工具（如运行测试、查看 git diff、检查任务列表）"
                "来确认是否真正完成。"
            )
            confirm_prompt_parts.append(
                "核实完毕后，请在独立的一行输出结论："
                "全部通过则输出 [结论] YES，否则输出 [结论] NO。"
            )

            confirm_prompt = "\n".join(confirm_prompt_parts)

            # 注入当前时间日期到确认提示词（仅当提示词非空时注入）
            if confirm_prompt.strip():
                current_time_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                confirm_prompt = f"[当前时间：{current_time_str}]\n\n" + confirm_prompt

            # 核查子循环：允许模型调工具核实，返回结构化结论
            try:
                from jarvis.jarvis_utils.config import get_auto_complete_verify_rounds

                max_rounds = get_auto_complete_verify_rounds()
                verdict = self._verify_completion_with_tools(
                    ag, confirm_prompt, max_rounds
                )
            except KeyboardInterrupt:
                self._recover_interrupt_addon(ag)
                return True, None
            except Exception as e:
                # 核查异常不阻塞主流程，按“未确认”处理（fail-closed）
                save_exception(
                    e,
                    module="jarvis_agent.run_loop",
                    function="_check_auto_complete",
                )
                verdict = None

            # 解析结论
            if verdict is False:
                ag.set_addon_prompt("LLM选择继续执行任务。")
                return True, None
            elif verdict is True:
                pass
            else:
                ag.set_addon_prompt("请续行任务。")
                return True, None

        # 执行自动完成（交互模式直接执行，非交互模式LLM确认后执行）
        return self._execute_auto_complete(ag, current_response)

    def run(self) -> Any:
        """主运行循环（委派到传入的 agent 实例的方法与属性）"""
        # 检查输入处理器是否已在外部运行过（如 CodeAgent.run 或 jarvis.py）
        # 如果已运行，则首次调用 _call_model 时不再运行 input_handler
        run_input_handlers = not getattr(
            self.agent, "_input_handlers_already_run", False
        )

        # 导入状态管理器
        from jarvis.jarvis_agent.jarvis import get_agent_status_manager

        status_manager = get_agent_status_manager()

        while True:
            # 任务开始，设置为运行状态
            status_manager.set_running()
            ag = self.agent
            try:
                current_round = self.agent.model.get_conversation_turn()
                # 原生 function calling 激活时不注入文本工具清单/提醒（工具由 API tools 提供）。
                # 完整工具清单已在系统提示词 <actions> 中，这里只发轻量提醒，避免每
                # tool_reminder_rounds 轮重复注入整份清单。
                if (
                    current_round <= 1 or current_round % self.tool_reminder_rounds == 0
                ) and not self.agent._native_active():
                    self.agent.session.addon_prompt = ensure_str(
                        join_prompts(
                            [
                                self.agent.session.addon_prompt,
                                "工具名、参数与调用格式见系统提示词中的 <actions> 清单。请使用工具来推进当前任务。",
                            ]
                        )
                    )

                ag = self.agent

                # 更新输入处理器标志
                if ag.run_input_handlers_next_turn:
                    run_input_handlers = True
                    ag.run_input_handlers_next_turn = False

                # 在调用模型前检查并执行压缩
                # 计算当前消息的token数
                # 注意：ag.session.prompt 可能是字符串或多模态列表
                if isinstance(ag.session.prompt, str):
                    current_message_tokens = (
                        get_context_token_count(ag.session.prompt)
                        if ag.session.prompt
                        else 0
                    )
                else:
                    # 对于多模态内容，暂时简单估算或设为0
                    # TODO: 实现更精确的多模态token计算
                    current_message_tokens = 0
                self.check_and_compress_context(
                    model_instance=ag.model,
                    current_message_tokens=current_message_tokens,
                )

                # 组装本轮输入：追加全局输入缓冲 + 前置当前时间（str/多模态统一处理）
                ag.session.prompt = self._augment_round_prompt(ag.session.prompt)

                # 调用模型获取响应
                try:
                    current_response = ag._call_model(
                        ag.session.prompt, True, run_input_handlers
                    )
                except KeyboardInterrupt:
                    # 获取用户补充信息并继续下一轮
                    self._recover_interrupt_addon(ag)
                    continue

                ag.session.prompt = ""
                run_input_handlers = False

                # 重复响应检测：连续3次相同响应时判定为重复
                if current_response and current_response.strip():
                    filtered_for_detect = self._filter_tool_calls_from_response(
                        current_response
                    ).strip()
                    if filtered_for_detect:
                        if (
                            ag._last_responses
                            and ag._last_responses[-1] == filtered_for_detect
                        ):
                            ag._repeat_count += 1
                        else:
                            ag._repeat_count = 1
                        ag._last_responses.append(filtered_for_detect)
                        # 只保留最近10条响应，避免无限增长
                        if len(ag._last_responses) > 10:
                            ag._last_responses = ag._last_responses[-10:]

                        # 连续3次相同响应，判定为重复，按升级级别递进处理
                        if ag._repeat_count >= 3 and not ag._repeat_detected:
                            ag._repeat_detected = True
                            ag._repeat_count = 0
                            level = ag._repeat_escalation_level
                            if level == 0:
                                # 第1级：加提示词 + 截断最近重复轮次
                                ag.session.prompt = join_prompts(
                                    [
                                        ag.session.prompt,
                                        "你刚才重复了同样的回答，请停止复述，给出新的回答。",
                                    ]
                                )
                                # 截断最近重复的assistant消息，切断模型自我反馈
                                try:
                                    history = ag.model.get_messages()
                                    if history:
                                        # 从末尾向前移除连续重复的assistant消息
                                        new_history = list(history)
                                        removed = 0
                                        while new_history and removed < 3:
                                            last_msg = new_history[-1]
                                            if (
                                                last_msg.get("role", "").lower()
                                                == "assistant"
                                            ):
                                                new_history.pop()
                                                removed += 1
                                            else:
                                                break
                                        if removed > 0 and hasattr(
                                            ag.model, "set_messages"
                                        ):
                                            ag.model.set_messages(new_history)
                                except Exception:
                                    pass
                                PrettyOutput.auto_print(
                                    f"⚠ 检测到LLM连续{3}次重复响应（第1级），已截断重复轮次并添加勿重复提示"
                                )
                            elif level == 1:
                                # 第2级：滑窗压缩 + 更强指令
                                try:
                                    ag._sliding_window_compression()
                                except Exception:
                                    pass
                                ag.session.prompt = join_prompts(
                                    [
                                        ag.session.prompt,
                                        "你已多次重复同样的回答。我已压缩上下文来帮助你脱离循环。请仔细审视当前任务，给出全新的回答，不要复述之前的输出。",
                                    ]
                                )
                                PrettyOutput.auto_print(
                                    f"⚠ 检测到LLM连续{3}次重复响应（第2级），已压缩上下文并加强指令"
                                )
                            else:
                                # 第3级：终止循环，请求用户介入
                                PrettyOutput.auto_print(
                                    f"⚠ 检测到LLM连续{3}次重复响应（第3级），终止循环，请求用户介入"
                                )
                                ag.session.prompt = join_prompts(
                                    [
                                        ag.session.prompt,
                                        "你已多次重复且无法自行脱困。请停止当前输出，等待用户指示。",
                                    ]
                                )
                            ag._repeat_escalation_level += 1

                # 打印LLM输出（过滤掉工具调用内容，在智能增强处理之前）
                if current_response and current_response.strip():
                    # 先移除阶段标识 [MODE: xxx]
                    current_response = self._postprocess_response(current_response)
                    # 过滤掉 <TOOL_CALL>...</TOOL_CALL> 标签及其内容
                    filtered_response = self._filter_tool_calls_from_response(
                        current_response
                    )
                    # 只有在过滤后仍有内容时才打印
                    if filtered_response:
                        # 不显示标题，直接打印内容
                        PrettyOutput.print_markdown(
                            filtered_response, border_style="bright_blue"
                        )

                # 处理SUMMARY标记
                should_continue, current_response = self._handle_summary(
                    ag, current_response
                )
                if should_continue:
                    continue

                # 处理中断
                interrupt_result = ag._handle_run_interrupt(current_response)
                if (
                    isinstance(interrupt_result, Enum)
                    and getattr(interrupt_result, "value", None) == "skip_turn"
                ):
                    # 中断处理器请求跳过本轮剩余部分，直接开始下一次循环
                    continue
                elif interrupt_result is not None and not isinstance(
                    interrupt_result, Enum
                ):
                    # 中断处理器返回了最终结果，任务结束
                    return interrupt_result

                # 处理工具调用
                if ag._native_active():
                    # 原生模式：模型调用层只做一次调用，tool_calls 存于 _pending_native_tool_calls。
                    # 若有待执行工具，则执行并回填 role=tool，然后 continue 回主循环顶部，
                    # 使下一轮经过上下文压缩 / input_buffer 注入 / 轮次检查（与文本协议一致）。
                    if getattr(ag, "_pending_native_tool_calls", None):
                        ag._execute_pending_native_calls()
                        # 重复工具调用硬终止：走返回结果，不抛异常
                        abort_result = getattr(
                            ag, "_repeat_tool_call_abort_result", None
                        )
                        if abort_result:
                            ag._repeat_tool_call_abort_result = None
                            ag._pending_native_tool_calls = None
                            ag._native_continue = False
                            return abort_result
                        should_return, result, safe_tool_prompt = True, None, ""
                    else:
                        should_return, result, safe_tool_prompt = False, None, ""
                else:
                    should_return, result, safe_tool_prompt = self._handle_tool_calls(
                        ag, current_response
                    )
                if should_return:
                    # 首轮检测标志已消费（无论是否有工具调用），避免后续轮次误触发
                    ag._first_run_occurred = False
                    if result is not None:
                        # 工具要求立即返回结果
                        return result
                    else:
                        # 需要继续下一轮
                        continue

                # 检查自动完成
                should_continue, result = self._check_auto_complete(
                    ag, current_response
                )
                if should_continue:
                    continue
                if result is not None:
                    return result

                # 跟踪无工具调用情况（原生模式已无文本 JSON，启发式不再适用）
                if not ag._native_active():
                    should_continue, track_result = self._track_no_tool_call(
                        ag, safe_tool_prompt, current_response
                    )
                    if should_continue:
                        continue
                    if track_result is not None:
                        return track_result

                # 全量压缩后强制继续：压缩清空了 session.prompt（摘要已放入 addon_prompt），
                # 若模型本轮未调用工具，跳过 _get_next_user_action，避免把控制权交还用户导致任务中断。
                # 标志在消费后立即清除，仅对压缩后的下一轮生效，不影响交互模式正常行为。
                if ag._force_continue_after_compress:
                    ag._force_continue_after_compress = False
                    continue

                # 获取下一步用户输入
                try:
                    next_action = ag._get_next_user_action()
                except KeyboardInterrupt:
                    # 获取用户补充信息并继续下一轮
                    self._recover_interrupt_addon(ag)
                    continue
                action = normalize_next_action(next_action)
                if action == "continue":
                    run_input_handlers = True
                    continue
                elif action == "complete":
                    return ag._complete_task(auto_completed=False)

            except KeyboardInterrupt:
                # 获取用户补充信息并继续执行
                self._recover_interrupt_addon(ag)
                continue
            except Exception as e:
                PrettyOutput.auto_print(f"❌ 任务失败: {str(e)}")
                from jarvis.jarvis_utils.input import get_multiline_input
                from jarvis.jarvis_agent.builtin_input_handler import (
                    builtin_input_handler,
                )

                while True:
                    try:
                        user_input = get_multiline_input(
                            "⚠ API调用失败，请输入操作（直接回车重试，可输入 '<SwitchModelGroup>'/'<SwitchModel>' 切换模型，Ctrl+C退出）",
                            print_on_empty=False,
                        )
                        if not user_input or not user_input.strip():
                            # 直接回车 = 用原始prompt重试（ag.session.prompt仍保留着）
                            ag.run_input_handlers_next_turn = True
                            break
                        # 处理用户输入（可能包含特殊标签）
                        processed_input, need_return = builtin_input_handler(
                            user_input, ag
                        )
                        if need_return:
                            # 特殊标签已处理（如切换模型），继续让用户输入更多操作或重试
                            continue
                        if processed_input and processed_input.strip():
                            # 非特殊标签内容，作为补充信息
                            ag.session.addon_prompt = ensure_str(
                                join_prompts(
                                    [
                                        ag.session.addon_prompt,
                                        f"[API错误恢复] {processed_input.strip()}",
                                    ]
                                )
                            )
                            ag.run_input_handlers_next_turn = True
                            break
                    except (KeyboardInterrupt, EOFError):
                        return f"Task failed: {str(e)}"
                continue

    def get_git_diff_stat(self) -> str:
        """获取从起始commit到当前commit的git diff统计信息

        返回:
            str: git diff统计信息，如果无法获取则返回错误信息
        """
        try:
            from jarvis.jarvis_utils.git_utils import get_diff_stat_between_commits
            from jarvis.jarvis_utils.git_utils import get_latest_commit_hash

            # 获取agent实例
            agent = self.agent

            # 检查agent是否有start_commit属性
            if not hasattr(agent, "start_commit") or not agent.start_commit:
                return "无法获取起始commit哈希值"

            start_commit = agent.start_commit
            current_commit = get_latest_commit_hash()

            if not current_commit:
                return "无法获取当前commit哈希值"

            if start_commit == current_commit:
                return "没有检测到代码变更"

            # 获取diff统计
            stat_content = get_diff_stat_between_commits(start_commit, current_commit)
            return stat_content

        except Exception as e:
            return f"获取git diff统计失败: {str(e)}"

    def get_git_diff(self) -> str:
        """获取从起始commit到当前commit的git diff

        返回:
            str: git diff内容，如果无法获取则返回错误信息
        """
        try:
            from jarvis.jarvis_utils.git_utils import get_diff_between_commits
            from jarvis.jarvis_utils.git_utils import get_latest_commit_hash

            # 获取agent实例
            agent = self.agent

            # 检查agent是否有start_commit属性
            if not hasattr(agent, "start_commit") or not agent.start_commit:
                return "无法获取起始commit哈希值"

            start_commit = agent.start_commit
            current_commit = get_latest_commit_hash()

            if not current_commit:
                return "无法获取当前commit哈希值"

            if start_commit == current_commit:
                return (
                    "# 没有检测到代码变更\n\n起始commit和当前commit相同，没有代码变更。"
                )

            # 获取diff
            diff_content = get_diff_between_commits(start_commit, current_commit)

            return self._check_diff_token_limit(diff_content)

        except Exception as e:
            return f"获取git diff失败: {str(e)}"

    def get_cached_git_diff(self) -> Optional[str]:
        """获取已缓存的git diff信息

        返回:
            Optional[str]: 已缓存的git diff内容，如果尚未获取则返回None
        """
        return self._git_diff

    def has_git_diff(self) -> bool:
        """检查是否有可用的git diff信息

        返回:
            bool: 如果有可用的git diff信息返回True，否则返回False
        """
        return self._git_diff is not None and bool(self._git_diff.strip())

    def _check_diff_token_limit(self, diff_content: str) -> str:
        """检查diff内容的token限制并返回适当的diff内容

        参数:
            diff_content: 原始的diff内容

        返回:
            str: 处理后的diff内容（可能是原始内容或截断后的内容）
        """
        from jarvis.jarvis_utils.embedding import get_context_token_count

        # 检查token数量限制
        max_input_tokens = get_max_input_token_count()
        # 预留一部分token用于其他内容，使用10%作为diff的限制
        max_diff_tokens = int(max_input_tokens * 0.1)

        diff_token_count = get_context_token_count(diff_content)

        if diff_token_count <= max_diff_tokens:
            return diff_content

        # 如果diff内容太大，进行截断
        lines = diff_content.split("\n")
        truncated_lines = []
        current_tokens = 0

        for line in lines:
            line_tokens = get_context_token_count(line)
            if current_tokens + line_tokens > max_diff_tokens:
                # 添加截断提示
                truncated_lines.append("")
                truncated_lines.append("# ⚠️ diff内容过大，已截断显示")
                truncated_lines.append(
                    f"# 原始diff共 {len(lines)} 行，{diff_token_count} tokens"
                )
                truncated_lines.append(
                    f"# 显示前 {len(truncated_lines)} 行，约 {current_tokens} tokens"
                )
                break

            truncated_lines.append(line)
            current_tokens += line_tokens

        return "\n".join(truncated_lines)
