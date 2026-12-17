# -*- coding: utf-8 -*-
"""
PromptManager: 统一管理 Agent 之系统提示词与附加提示词之构建逻辑。

设计目标（阶段一，最小变更）：
- 提供独立之提示构建类，不改现有行为
- 先行落地构建逻辑，后续在 Agent 中逐步委派使用
- 保持与现有工具/记忆系统兼容
"""

from typing import TYPE_CHECKING
from typing import Any

from jarvis.jarvis_tools.registry import ToolRegistry
from jarvis.jarvis_utils.tag import ot

if TYPE_CHECKING:
    # 避免运行时循环依赖，仅用于类型标注
    from . import Agent


class PromptManager:
    """
    提示管理器：负责构建系统提示与默认附加提示。
    注意：此类不直接访问模型，只负责拼装字符串。
    """

    def __init__(self, agent: "Agent"):
        self.agent = agent

    # ----------------------------
    # 系统提示词构建
    # ----------------------------
    def build_system_prompt(self, agent_: Any) -> str:
        """
        构建系统提示词，复用现有之工具使用提示生成逻辑，保持行为一致。
        原生 function calling 激活时不再注入文本工具清单/JSON 帮助（工具由 API tools 提供）。
        """
        if self.agent._native_active():
            # 原生 function calling：工具清单由 API tools 提供，不再注入文本工具清单/JSON 帮助，
            # 但保留"按需加载规则/技能"的指引，让模型在任务中途也能主动用 auto_select_rule / load_rule。
            action_prompt = """
<rules>
# ❗ 重要规则（严格遵守，违反易出错）
- **技能/规则不足时**：如果当前工具无法胜任或缺少相关知识，用 `auto_select_rule` 加载相关规则与技能——它会根据任务自动挑选最合适的规则（最多 5 个）；也可用 `load_rule` 按路径加载指定规则文件。
</rules>
"""
        else:
            action_prompt = self.agent.get_tool_usage_prompt()

        # 规则索引已移除，现在使用自动选择规则功能

        # 检查 task_list_manager 工具是否可用
        task_list_manager_note = ""
        tool_registry = self.agent.get_tool_registry()
        if isinstance(tool_registry, ToolRegistry):
            task_list_tool = tool_registry.get_tool("task_list_manager")
            if task_list_tool:
                task_list_manager_note = """
<task_list_manager_guide>
任务需要 2 步以上（跨多文件/多阶段）时，先用 `task_list_manager` 的 `add_tasks` 一次建好任务清单（含 `main_goal` 与 `tasks_info`），再用 `execute_task` 逐项推进（每次必须提供 `additional_info`）；简单任务直接做，不要拆。
</task_list_manager_guide>
"""

        system_tools_info = self._get_system_tools_info()

        # 插件 prompt 片段（prompt_segments 扩展点，Issue #379）：
        # 无插件注册时为空串，拼接后与引入该扩展点前完全一致。
        plugin_segments = self._render_plugin_segments("system_prompt")
        if plugin_segments:
            plugin_segments = "\n" + plugin_segments + "\n"

        return f"""
{self.agent.system_prompt}

{action_prompt}

{task_list_manager_note}

{system_tools_info}
{plugin_segments}"""

    # ----------------------------
    # 插件 prompt 片段
    # ----------------------------
    def _render_plugin_segments(self, anchor: str) -> str:
        """渲染指定锚点下的插件 prompt 片段（prompt_segments 扩展点）。

        未注册任何片段或渲染失败时返回空字符串，保证无插件时行为不变。

        参数:
            anchor: 插入锚点，取值见 ``jarvis_agent.prompt_segments.ANCHORS``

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
                    "messages": None,
                    "tools": self.agent.get_tool_registry(),
                },
            )
        except Exception:
            return ""

    # ----------------------------
    # 系统工具信息
    # ----------------------------
    def _get_system_tools_info(self) -> str:
        """
        返回系统工具信息。

        返回:
            str: 格式化之系统工具信息字符串，供AI助手了解可用工具
        """
        import os
        import platform

        current_work_dir = os.getcwd()
        os_type = platform.system()  # Linux, Darwin, Windows
        os_release = (
            platform.freedesktop_os_release().get("PRETTY_NAME", platform.release())
            if os_type == "Linux"
            else platform.version()
        )

        # 当前时间由 run_loop._augment_round_prompt 每轮前置注入，此处不再重复
        return f"""
<system_info>
- 当前工作目录: {current_work_dir}
- 系统类型: {os_type}
- 系统发行版: {os_release}
</system_info>"""

    def build_default_addon_prompt(self, need_complete: bool) -> str:
        """
        构建默认附加提示词（与 Agent.make_default_addon_prompt 行为保持一致）。
        仅进行字符串拼装，不操作会话状态。
        """
        # 结构化系统指令
        action_handlers = ", ".join(
            [handler.name() for handler in self.agent.output_handler]
        )

        # 任务完成提示
        complete_prompt = (
            f"- 若整个任务已完成，只输出 {ot('!!!COMPLETE!!!')}，不要输出其他内容；任务总结将在后续交互中询问。"
            if need_complete and self.agent.auto_complete
            else ""
        )

        # 原生 function calling 激活时不注入文本 JSON/操作清单指令；文本协议模式保留
        native = bool(self.agent._native_active())

        # 获取当前模型类型和模式提示
        mode_hint = ""
        try:
            from jarvis.jarvis_agent.builtin_input_handler import (
                get_platform_type_from_agent,
            )

            current_model_type = get_platform_type_from_agent(self.agent)
            model_type_display = {
                "smart": "Smart",
                "normal": "Normal",
                "cheap": "Cheap",
            }.get(current_model_type, current_model_type)

            # 根据模型类型推断可能的模式
            mode_hint = f"\n    - 当前使用 {model_type_display} 模型"
        except Exception:
            # 如果获取失败，不添加模式提示
            pass

        if native:
            tool_lines = (
                "    - 需要执行操作时，直接发起工具调用；工具名与参数以当前上下文给出的工具定义为准"
                "\n        - 一次可调用一个或多个互不依赖的工具；有依赖则先等前一个结果再调用下一个"
            )
            actions_line = mode_hint
        else:
            tool_registry = self.agent.get_tool_registry()
            memory_prompts = self.agent.memory_manager.add_memory_prompts_to_addon(
                "", tool_registry if isinstance(tool_registry, ToolRegistry) else None
            )
            tool_lines = (
                "    - 工具调用直接输出 JSON 对象，无需任何标签包裹"
                "\n        - 一次可调用一个或多个工具，但多个工具之间必须**互不依赖**"
                "（前者的结果/副作用不能作为后者的输入）；存在依赖时先调用被依赖的工具，等结果后再调下一个"
            )
            actions_line = f"- 可用操作：{action_handlers}{memory_prompts}{mode_hint}"

        addon_prompt = f"""
<system_prompt>
    先判断整个任务是否已完成：

    - 若已完成：
        {complete_prompt if complete_prompt else "- 说明完成原因并停止，不要再发起新的工具调用"}
    - 若未完成，继续推进下一步：
        - 写文件等大段内容时不要一次性写满，应分多次写入，以免被长度上限截断
        - 需求或信息不明确时，先向用户询问补充
        - 连续 5 次执行失败时，停止并向用户询问应如何继续
        {tool_lines}
        {actions_line}

    补充：若当前这阶段的任务已完成、之前上下文价值不大，可输出 {ot("!!!SUMMARY!!!")} 触发压缩并清空历史，以便开启新阶段。
</system_prompt>

请继续。
"""
        return addon_prompt
