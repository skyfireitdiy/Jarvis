# -*- coding: utf-8 -*-
"""
任务分析器模块
负责处理任务分析和方法论生成功能
"""

from typing import Any, List

from jarvis.jarvis_agent.events import AFTER_TOOL_CALL
from jarvis.jarvis_agent.events import BEFORE_TOOL_CALL
from jarvis.jarvis_agent.prompts import get_task_analysis_prompt
from jarvis.jarvis_agent.utils import join_prompts
from jarvis.jarvis_utils.globals import get_interrupt
from jarvis.jarvis_utils.globals import set_interrupt
from jarvis.jarvis_utils.output import PrettyOutput
from jarvis.jarvis_utils.exception_utils import save_exception

def get_native_task_analysis_prompt(
    has_memory_tool: bool = True, has_generate_new_tool: bool = True
) -> str:
    """原生 function calling 激活时的任务分析提示（按工具可用性动态降级）

    参数:
        has_memory_tool: 是否有 memory 工具
        has_generate_new_tool: 是否有 meta_agent 工具
    """
    if has_memory_tool:
        memory_step = """2. **记忆沉淀（memory）**：用 memory(action=save) 保存值得长期留存的信息。
   注意 memory 的参数是**两个正交维度**：`memory_type`（作用域）+ `nature`（性质），
   不要写成 project_long_term 这种拼接值：
   - 项目相关（架构决策、关键约定、重要实现）：`memory_type=project`，`nature=long_term`
   - 通用经验、方法技巧：`memory_type=global`，`nature=long_term`
   - 踩坑经验 / how-to：用 `nature=procedural`
   - 用户特有信息（喜好/行为）：`memory_type=user` 且**必须提供 user_name**
     （从对话上下文提取当前用户身份），不污染全局共享记忆
   每条记忆还需 `tags`（字符串数组）与 `content`；没有值得存的就不存。
   需要保存多条时在**一次** memory 调用中批量提交，不要分多次调用。"""
    else:
        memory_step = """2. **记忆沉淀（memory）**：当前环境不支持 memory 工具，无法保存记忆。
   若识别到值得留存的关键信息，直接说明即可，不要尝试调用 memory。"""

    if has_generate_new_tool:
        tool_step = """3. **工具生成（meta_agent）**：仅当现有规则/工具都无法覆盖、且该任务确实值得自动化时：
   - 用 meta_agent 生成（function_description 写清目标功能与预期行为；工具须含参数定义与错误处理）。
   - 若现有工具已能覆盖，直接用即可，不要生成。"""
    else:
        tool_step = """3. **工具生成（meta_agent）**：当前环境不支持 meta_agent 工具，不要尝试生成工具。
   - 若现有规则/工具都无法覆盖，直接说明理由即可。"""

    return f"""对刚结束的任务做一次复盘。需要操作时**直接调用工具**，不要输出 JSON 文本。按以下顺序判断：

1. **规则分析（rule）**：先检查现有规则是否已覆盖本任务解法——
   - 检查项目级规则是否有缺口，规则来源按优先级为：
     `.jarvis/rules/` > `.agents/skills/` > `.claude/skills/`（不含 builtin/rules/ 内置规则）。
     查看规则索引可用 `jri` 命令。
   - 若现有规则已能覆盖：直接说明用哪个即可，不需要新建。
   - 若确有明显缺口、且值得补充：简述建议即可（可选），没有就不提。
{memory_step}
{tool_step}
4. 最后用一句话总结本次复盘结论。

重要提示：一次响应只做一类操作，不要混用（如同时保存记忆与生成工具）；
记忆保存与工具生成请分轮进行：先保存记忆，下一轮再生成或说明工具。

规则：以事实为准、不编造；宁缺毋滥；rule/memory 优先，meta_agent 仅在真正值得时用，不为了生成而生成。"""


# 向后兼容常量（默认假设 memory / meta_agent 工具均可用）
_NATIVE_TASK_ANALYSIS_PROMPT = get_native_task_analysis_prompt()


class TaskAnalyzer:
    """任务分析器，负责任务分析和满意度反馈处理"""

    def __init__(self, agent: Any) -> None:
        """
        初始化任务分析器

        参数:
            agent: Agent实例
        """
        self.agent: Any = agent
        self._analysis_done: bool = False
        # 收集任务执行过程中的信息，用于方法论提取
        self._execution_steps: List[str] = []
        self._tool_calls: List[str] = []

    def analysis_task(self, satisfaction_feedback: str = "") -> None:
        """分析任务并生成方法论"""

        try:
            # 准备分析提示
            self.agent.session.prompt = self._prepare_analysis_prompt(
                satisfaction_feedback
            )

            if not self.agent.model:
                raise RuntimeError("Model not initialized")

            # 循环处理工具调用，直到没有工具调用为止
            self._process_analysis_loop()

        except Exception:
            PrettyOutput.auto_print("❌ 分析失败")
        finally:
            # 标记已完成一次分析，避免事件回调重复执行
            self._analysis_done = True
            try:
                self.agent.set_user_data("__task_analysis_done__", True)
            except Exception as e:
                save_exception(
                    e, module="jarvis_agent.task_analyzer", function="analysis_task"
                )
                pass

    def _prepare_analysis_prompt(self, satisfaction_feedback: str) -> str:
        """准备分析提示"""
        # 检查是否有 memory 工具（工具可用性）
        has_memory_tool = False
        # 检查是否有 meta_agent 工具（原 generate_new_tool，自举式工具生成器）
        has_generate_new_tool = False
        try:
            tool_registry = self.agent.get_tool_registry()
            if tool_registry:
                # 检查 memory 工具
                memory_tool = tool_registry.get_tool("memory")
                has_memory_tool = memory_tool is not None

                # 检查 meta_agent 工具
                generate_tool = tool_registry.get_tool("meta_agent")
                has_generate_new_tool = generate_tool is not None
        except Exception as e:
            save_exception(
                e,
                module="jarvis_agent.task_analyzer",
                function="_prepare_analysis_prompt",
            )
            pass

        # 原生 function calling 激活时用简洁现代提示（工具直接调用，不走文本 JSON）
        if self.agent._native_active():
            analysis_prompt = get_native_task_analysis_prompt(
                has_memory_tool=has_memory_tool,
                has_generate_new_tool=has_generate_new_tool,
            )
        else:
            # 文本协议路径：使用带 JSON 调用格式说明的历史提示词
            analysis_prompt = get_task_analysis_prompt(
                has_memory_tool=has_memory_tool,
                has_generate_new_tool=has_generate_new_tool,
            )

        # 插件任务分析钩子（task_analysis_hooks 扩展点）：替换/追加分析提示词
        hook_result = getattr(self, "_plugin_hook_result", None)
        if hook_result:
            if hook_result.get("prompt") is not None:
                analysis_prompt = str(hook_result["prompt"])
            if hook_result.get("append"):
                analysis_prompt = join_prompts(
                    [analysis_prompt, str(hook_result["append"])]
                )

        # 全 str 输入，join_prompts 必然返回 str
        return join_prompts([analysis_prompt, satisfaction_feedback])  # ty: ignore[invalid-return-type]

    def _process_analysis_loop(self) -> None:
        """处理分析循环"""
        while True:
            # 原生 function calling 激活时，走 Agent._invoke_model 的原生通道：
            # 工具（memory/meta_agent 等）由内部原生循环执行并触发 AFTER_TOOL_CALL，
            # 不再用文本 JSON 解析。
            if (
                self.agent._native_active()
                and isinstance(self.agent.session.prompt, str)
                and self.agent.session.prompt.strip()
            ):
                try:
                    self.agent._run_native_until_content(self.agent.session.prompt)
                finally:
                    self.agent.session.prompt = ""
                return

            response = self.agent.model.chat_until_success(self.agent.session.prompt)
            self.agent.session.prompt = ""

            # 处理用户中断
            if get_interrupt():
                if not self._handle_analysis_interrupt(response):
                    break

            # 执行工具调用（补充事件：before_tool_call/after_tool_call）
            try:
                self.agent.event_bus.emit(
                    BEFORE_TOOL_CALL,
                    agent=self.agent,
                    current_response=response,
                )
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_agent.task_analyzer",
                    function="_process_analysis_loop",
                )
                pass
            need_return, tool_prompt = self.agent._call_tools(response)
            self.agent.session.prompt = tool_prompt
            try:
                self.agent.event_bus.emit(
                    AFTER_TOOL_CALL,
                    agent=self.agent,
                    current_response=response,
                    need_return=need_return,
                    tool_prompt=tool_prompt,
                )
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_agent.task_analyzer",
                    function="_process_analysis_loop",
                )
                pass

            # 如果没有工具调用或者没有新的提示，退出循环
            if not self.agent.session.prompt:
                break

    def _handle_analysis_interrupt(self, response: str) -> bool:
        """处理分析过程中的用户中断

        返回:
            bool: True 继续分析，False 退出分析
        """
        set_interrupt(False)
        user_input = self.agent._multiline_input(
            "分析期间被中断，请输入干预信息", False
        )

        if not user_input:
            # 用户输入为空，退出分析
            return False

        if self._has_tool_calls(response):
            self.agent.session.prompt = self._handle_interrupt_with_tool_calls(
                user_input
            )
        else:
            self.agent.session.prompt = f"任务被用户中断，用户补充信息为：{user_input}"

        return True

    def _has_tool_calls(self, response: str) -> bool:
        """检查响应中是否有工具调用"""
        return any(
            handler.can_handle(response) for handler in self.agent.output_handler
        )

    def _handle_interrupt_with_tool_calls(self, user_input: str) -> str:
        """处理有工具调用时的中断"""
        if self.agent.confirm_callback("检测到工具调用，是否继续执行？", False):
            # 全 str 输入，join_prompts 必然返回 str
            return join_prompts(  # ty: ignore[invalid-return-type]
                [
                    f"任务被用户中断，用户补充信息为：{user_input}",
                    "用户允许继续工具调用。",
                ]
            )
        else:
            # 全 str 输入，join_prompts 必然返回 str
            return join_prompts(  # ty: ignore[invalid-return-type]
                [
                    f"任务被用户中断，用户补充信息为：{user_input}",
                    "检测到工具调用，但被用户拒绝。请根据用户的补充信息重新考虑下一步操作。",
                ]
            )

    def _should_confirm_task_analysis(self) -> bool:
        """任务分析前是否需要询问用户确认（默认不询问）。"""
        try:
            from jarvis.jarvis_utils.config import is_confirm_task_analysis

            return bool(is_confirm_task_analysis())
        except Exception as e:
            save_exception(
                e,
                module="jarvis_agent.task_analyzer",
                function="_should_confirm_task_analysis",
            )
            return False

    def collect_satisfaction_feedback(self, auto_completed: bool) -> str:
        """收集满意度反馈"""
        satisfaction_feedback: str = ""

        # 如果当前是 CodeAgent，跳过满意度收集
        if self.agent.agent_type() == "code_agent":
            return ""

        if not auto_completed and self.agent.use_analysis:
            if not self._should_confirm_task_analysis():
                # 默认不询问用户，避免结束时的交互噪音；不臆断满意度
                satisfaction_feedback = "用户未提供满意度反馈。"
            elif self.agent.confirm_callback("本次任务完成，您是否满意？", True):
                satisfaction_feedback = "用户对本次任务的完成表示满意。"
            else:
                feedback = self.agent._multiline_input(
                    "请提供改进反馈（可直接回车跳过）", False
                )
                if feedback:
                    satisfaction_feedback = (
                        f"用户对本次任务的完成不满意，反馈如下：\n{feedback}"
                    )
                else:
                    satisfaction_feedback = (
                        "用户对本次任务的完成不满意，未提供具体反馈。"
                    )
        elif auto_completed and self.agent.use_analysis:
            # 自动完成模式下，仍然执行分析，但不收集用户反馈
            satisfaction_feedback = "任务已自动完成，无需用户反馈。"

        return satisfaction_feedback

    def trigger_task_analysis(self, auto_completed: bool = False) -> None:
        """触发任务分析和满意度收集

        该方法将替代原有的事件驱动机制，直接由Agent调用

        参数:
            auto_completed: 是否为自动完成模式
        """
        if self._analysis_done:
            return
        # 避免重复执行
        try:
            if bool(self.agent.get_user_data("__task_analysis_done__")):
                self._analysis_done = True
                return
        except Exception as e:
            save_exception(
                e, module="jarvis_agent.task_analyzer", function="trigger_task_analysis"
            )
            pass

        # 插件任务分析钩子（task_analysis_hooks 扩展点）：可跳过分析或改提示词
        # 未注册任何钩子时零开销跳过，行为与引入前完全一致
        self._plugin_hook_result: dict = {"skip": False, "prompt": None, "append": ""}
        try:
            from jarvis.jarvis_agent.task_analysis_hooks import (
                TaskAnalysisHookRegistry,
            )

            hook_registry = TaskAnalysisHookRegistry.instance()
            if hook_registry.has_hooks():
                self._plugin_hook_result = hook_registry.before_analysis(
                    {"agent": self.agent, "auto_completed": auto_completed}
                )
                if self._plugin_hook_result.get("skip"):
                    self._analysis_done = True
                    return
        except Exception as e:
            save_exception(
                e, module="jarvis_agent.task_analyzer", function="trigger_task_analysis"
            )

        # 任务完成后统一默认启用任务分析（默认True），不再区分场景
        # 默认不询问用户确认，直接进入分析；可通过 confirm_task_analysis 配置恢复确认
        if self._should_confirm_task_analysis() and not self.agent.confirm_callback(
            "任务已完成，是否进行任务分析（保存记忆、生成方法论等）？",
            True,
        ):
            self._analysis_done = True
            return

        # 非交互模式或用户确认后执行任务分析
        try:
            feedback = self.collect_satisfaction_feedback(auto_completed)
            self.analysis_task(feedback)
        except Exception:
            # 忽略异常，保证主流程
            self._analysis_done = True

    def _collect_execution_steps(self) -> List[str]:
        """从对话历史中收集执行步骤"""
        steps: List[str] = []
        try:
            # 尝试从模型的对话历史中提取
            if hasattr(self.agent, "model") and self.agent.model:
                history = getattr(self.agent.model, "_history", [])
                for msg in history:
                    if isinstance(msg, dict):
                        role = msg.get("role", "")
                        content = msg.get("content", "")
                        if role == "assistant" and content:
                            # 提取关键步骤（简化处理）
                            lines = content.split("\n")
                            for line in lines:
                                line = line.strip()
                                # 识别步骤标记
                                if line and (
                                    line.startswith(("1.", "2.", "3.", "4.", "5."))
                                    or line.startswith(("-", "*", "•"))
                                    or "步骤" in line
                                    or "执行" in line
                                ):
                                    if len(line) > 10 and len(line) < 200:
                                        steps.append(line)
        except Exception as e:
            save_exception(
                e,
                module="jarvis_agent.task_analyzer",
                function="_collect_execution_steps",
            )
            pass
        return steps[:20]  # 限制步骤数量
