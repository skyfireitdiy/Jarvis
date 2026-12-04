"""
sub_agent 工具
将子任务交给通用 Agent 执行，并返回执行结果。

约定：
- 必填参数：task, name
- 可选参数：background
- 可选参数：summary_prompt
- 子Agent继承父Agent的对话历史，无需指定system_prompt
- 工具集：默认使用系统工具集（无需传入 use_tools）
- 继承父 Agent 的部分配置：model_group、input_handler、execute_tool_confirm、multiline_inputer、use_methodology；其他参数需显式提供
- 任务分析（use_analysis）默认关闭：子 Agent 是临时执行单元，任务分析/满意度收集/方法论生成对父 Agent 才有意义，且会额外消耗模型调用并打断并行流程
- 非交互模式：默认继承父 Agent 的交互设置；调用方可通过 force_non_interactive=True 强制子 Agent 非交互（工具调用场景应强制，避免并行子 Agent 抢占终端输入）
- 子Agent必须自动完成(auto_complete=True)且需要summary(need_summary=True)
"""

import json
from typing import Any, Dict

# -*- coding: utf-8 -*-

from jarvis.jarvis_agent import Agent
from jarvis.jarvis_utils.config import get_llm_group

_MAX_CHILD_MESSAGES = 60
_MAX_CHILD_MSG_CHARS = 8000


def _trim_child_context(messages):
    """裁剪继承给子 Agent 的父上下文，避免大工具输出/长历史被逐个子代理重复计费。"""
    out = []
    for msg in messages[-_MAX_CHILD_MESSAGES:]:
        if not isinstance(msg, dict):
            out.append(msg)
            continue
        m = dict(msg)
        content = m.get("content")
        if isinstance(content, str) and len(content) > _MAX_CHILD_MSG_CHARS:
            m["content"] = content[:_MAX_CHILD_MSG_CHARS] + "\n...(上下文过长，已截断)"
        out.append(m)
    return out


class SubAgentTool:
    """
    临时创建一个通用 Agent 执行子任务，执行完立即清理。
    - 不注册至全局
    - 使用系统默认/全局配置
    - 启用自动完成与总结
    """

    # 必须与文件名一致，供 ToolRegistry 自动注册
    name = "sub_agent"
    description = (
        "把独立子任务交给新的通用 Agent 在隔离会话中执行并返回总结。"
        "【解决什么问题】上下文污染——子 Agent 在隔离会话里跑，只把总结回传给父 Agent，"
        "中间的大量工具输出、试错过程不会灌进主对话，主上下文保持干净；子代理内禁止再嵌套。"
        "【不擅长什么】不解决并发：子 Agent 会继承父上下文副本、各自独立消耗模型调用，"
        "并发派发会成倍放大 token 开销与限流风险，且结果要回到当前对话里逐条读，"
        "因此应一次只派一个、按需串行使用。"
        "【何时用】需要「隔离一段探索」时：调研某个问题、独立验证一个假设、"
        "避免大段输出污染主上下文。"
        "【何时改用别的】需要同时跑多个任务、要并发 → 用 pipeline_runner（前端可视化、"
        "带门禁/条件/产物传递）或 orchestrator（后台静默批量跑）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "要执行的子任务内容（必填）",
            },
            "name": {
                "type": "string",
                "description": "子Agent名称（可选，用于标识和区分不同的子Agent）",
            },
            "background": {
                "type": "string",
                "description": "任务背景与已知信息（可选，将与任务一并提供给子Agent）",
            },
            "goal": {
                "type": "string",
                "description": "子任务的目标描述（可选，用于明确子Agent的执行目标）",
            },
            "force_non_interactive": {
                "type": "boolean",
                "description": "是否强制子Agent以非交互模式运行（可选）。不传则沿用父Agent的交互设置；工具调用场景应传 true，避免并行子Agent抢占终端输入。",
            },
        },
        "required": [
            "task",
        ],
    }

    def execute(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        执行子任务并返回结果。
        返回:
          - success: 是否成功
          - stdout: 子 Agent 返回的结果（字符串或JSON字符串）
          - stderr: 错误信息（如有）
        """
        try:
            # 禁止子Agent嵌套调用：工具列表过滤只影响模型可见性，
            # 继承的父历史与 _all_tools 仍可能触达本工具，故在入口做运行时拦截。
            caller = args.get("agent")
            if caller is not None and caller.get_user_data("__is_sub_agent__"):
                return {
                    "success": False,
                    "stdout": "",
                    "stderr": "子Agent内禁止嵌套调用 sub_agent",
                }

            task: str = str(args.get("task", "")).strip()
            if not task:
                return {
                    "success": False,
                    "stdout": "",
                    "stderr": "task 不能为空",
                }

            # 读取背景信息并组合任务
            background: str = str(args.get("background", "")).strip()
            goal: str = str(args.get("goal", "")).strip()

            # 组合任务内容
            task_parts = []
            if background:
                task_parts.append(f"背景信息:\n{background}")
            task_parts.append(f"任务:\n{task}")
            if goal:
                task_parts.append(f"目标:\n{goal}")
            enhanced_task = "\n\n".join(task_parts)

            # 不继承父Agent，所有关键参数必须由调用方显式提供
            need_summary = True

            # 读取子Agent名称
            agent_name = str(args.get("name", "")).strip()

            # 如果未提供名称，使用默认名称
            if not agent_name:
                agent_name = "SubAgent"

            # 基于父 Agent（如有）继承部分配置后创建子 Agent
            parent_agent = args.get("agent", None)
            # 获取父 Agent 的对话历史（在创建子 Agent 之前）
            parent_messages = None
            if parent_agent and hasattr(parent_agent, "model"):
                try:
                    all_messages = parent_agent.model.get_messages()
                    # 过滤掉系统消息，只保留对话历史（user/assistant/tool 消息）
                    parent_messages = [
                        msg for msg in all_messages if msg.get("role") != "system"
                    ]
                    if parent_messages:
                        parent_messages = _trim_child_context(parent_messages)
                except Exception:
                    # 获取失败不影响主流程
                    pass
            # 使用当前模型组（不再从 parent_agent 继承）
            get_llm_group()

            # 从父Agent获取工具列表（用于继承）
            use_tools: list = []
            try:
                if parent_agent is not None:
                    parent_registry = parent_agent.get_tool_registry()
                    if parent_registry:
                        for t in parent_registry.get_all_tools():
                            if isinstance(t, dict) and t.get("name"):
                                use_tools.append(str(t["name"]))
            except Exception:
                pass

            # 获取父代理的规则名称列表用于继承
            rule_names = None
            try:
                if parent_agent is not None and hasattr(
                    parent_agent, "loaded_rule_names"
                ):
                    parent_rules = getattr(parent_agent, "loaded_rule_names", [])
                    if parent_rules:
                        rule_names = ",".join(parent_rules)
            except Exception:
                rule_names = None

            parent_execute_tool_confirm = None
            parent_multiline_inputer = None
            parent_use_methodology = None
            parent_non_interactive = None  # 继承父Agent的非交互模式设置
            parent_auto_complete = None  # 继承父Agent的自动完成设置
            try:
                if parent_agent is not None:
                    parent_execute_tool_confirm = getattr(
                        parent_agent, "execute_tool_confirm", None
                    )
                    parent_multiline_inputer = getattr(
                        parent_agent, "multiline_inputer", None
                    )
                    parent_use_methodology = getattr(
                        parent_agent, "use_methodology", None
                    )
                    parent_non_interactive = getattr(
                        parent_agent, "non_interactive", None
                    )
                    parent_auto_complete = getattr(parent_agent, "auto_complete", None)
            except Exception:
                # 安全兜底：无法从父Agent获取配置则保持为None，使用系统默认
                pass

            # 继承父Agent的交互配置：父Agent非交互或自动完成时，子Agent强制非交互；
            # 否则子Agent保持可交互，与父Agent一致。
            # 调用方可通过 force_non_interactive 显式覆盖（工具调用场景传 True，
            # 避免并行子 Agent 抢占终端输入；手动命令不传，保持继承）。
            force_non_interactive_arg = args.get("force_non_interactive")
            if force_non_interactive_arg is None:
                force_non_interactive = (
                    parent_non_interactive is True or parent_auto_complete is True
                )
            else:
                force_non_interactive = bool(force_non_interactive_arg)

            # 过滤掉禁止的工具，避免无限递归
            forbidden_tools = {"sub_agent", "sub_code_agent"}
            filtered_use_tools = (
                [t for t in use_tools if t not in forbidden_tools]
                if use_tools
                else None
            )

            agent = Agent(
                name=agent_name,
                description="Temporary sub agent for executing a subtask",
                auto_complete=parent_auto_complete
                if parent_auto_complete is not None
                else True,
                use_tools=filtered_use_tools,
                execute_tool_confirm=parent_execute_tool_confirm,
                need_summary=need_summary,
                multiline_inputer=parent_multiline_inputer,
                use_methodology=parent_use_methodology,
                # 子 Agent 是临时执行单元，默认关闭任务分析（不继承父 Agent 设置）
                use_analysis=False,
                force_save_memory=None,
                files=None,
                non_interactive=force_non_interactive,
                rule_names=rule_names,
            )
            # 标记当前 agent 为 sub_agent，禁止其创建 sub 类型任务或嵌套 sub_agent
            agent.set_user_data("__is_sub_agent__", True)

            # 设置继承的对话历史到子 Agent（在 Agent 创建后）
            if parent_messages and hasattr(agent, "model"):
                try:
                    # 在第一个用户消息前插入角色切换说明
                    role_switch_note = """【角色切换说明】
你现在是子Agent（sub_agent），已集成父Agent的完整对话历史与上下文。
你了解之前的分析过程和发现的问题，可直接基于此上下文执行任务。

重要说明：
- 你当前已是子Agent，禁止再创建 sub 类型任务或嵌套子Agent
- 任务列表已清空，你不继承父Agent的任务列表
- 专注于完成以下子任务，无需重复已完成的步骤
"""
                    # 找到第一个用户消息，在内容前插入角色切换说明
                    modified_messages = []
                    first_user_inserted = False
                    for msg in parent_messages:
                        if msg.get("role") == "user" and not first_user_inserted:
                            # 第一个用户消息，在内容前插入说明
                            new_msg = msg.copy()
                            new_msg["content"] = (
                                role_switch_note + "\n" + msg.get("content", "")
                            )
                            modified_messages.append(new_msg)
                            first_user_inserted = True
                        else:
                            modified_messages.append(msg)
                    agent.model.set_messages(modified_messages)
                    # 已继承父Agent历史记录，跳过首次运行初始化（规则选择等流程）
                    agent.first = False
                except Exception:
                    # 设置失败不影响主流程
                    pass

            # 禁用 sub_agent 和 sub_code_agent，避免无限递归
            try:
                # 获取当前启用的工具列表
                tool_registry = agent.get_tool_registry()
                if tool_registry:
                    current_tools = [
                        str(t.get("name"))
                        for t in tool_registry.get_all_tools()
                        if isinstance(t, dict) and t.get("name")
                    ]
                    # 过滤掉禁止的工具
                    forbidden_tools = {"sub_agent", "sub_code_agent"}
                    filtered_tools = [
                        t for t in current_tools if t not in forbidden_tools
                    ]
                    if filtered_tools:
                        agent.set_use_tools(filtered_tools)
            except Exception:
                # 如果禁用工具失败，不影响主流程
                pass

            # 执行任务
            result = agent.run(enhanced_task)

            # 合并子 agent 的记忆标签到父 agent
            if parent_agent and hasattr(parent_agent, "add_memory_tags"):
                try:
                    child_tags = agent.get_memory_tags()
                    if child_tags:
                        parent_agent.add_memory_tags(child_tags)
                except Exception:
                    # 合并标签失败不影响主要功能
                    pass

            # 规范化输出
            if isinstance(result, (dict, list)):
                stdout = json.dumps(result, ensure_ascii=False, indent=2)
            else:
                stdout = str(result) if result is not None else "任务执行完成"

            return {
                "success": True,
                "stdout": stdout,
                "stderr": "",
            }

        except Exception as e:
            return {
                "success": False,
                "stdout": "",
                "stderr": f"执行子任务失败: {str(e)}",
            }
