# -*- coding: utf-8 -*-
"""
sub_code_agent 工具
将子任务交给 CodeAgent 执行，并返回执行结果。

约定：
- 必填参数：task
- 可选参数：background
- 不依赖父 Agent，所有配置使用系统默认与全局变量
- 子Agent必须自动完成(auto_complete=True)且需要summary(need_summary=True)
- 非交互模式：默认继承父 Agent 的交互设置；调用方可通过 force_non_interactive=True 强制子 Agent 非交互（工具调用场景应强制，避免并行子 Agent 抢占终端输入）
"""

from typing import Any, Dict, List

from jarvis.jarvis_code_agent.code_agent import CodeAgent
from jarvis.jarvis_utils.exception_utils import save_exception

_MAX_CHILD_MESSAGES = 60
_MAX_CHILD_MSG_CHARS = 8000


def _trim_child_context(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """裁剪继承给子 Agent 的父上下文，避免大工具输出/长历史被逐个子代理重复计费。

    只保留最近若干条消息，并把单条超长文本内容截断。
    """
    out: List[Dict[str, Any]] = []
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


class SubCodeAgentTool:
    """
    使用 CodeAgent 托管执行子任务，执行完立即清理 CodeAgent 实例。
    - 不注册至全局
    - 使用系统默认/全局配置
    - 启用自动完成与总结
    """

    # 必须与文件名一致，供 ToolRegistry 自动注册
    name = "sub_code_agent"
    description = (
        "把相对独立的编码子任务交给新的 CodeAgent 在隔离会话中执行并返回总结。"
        "【解决什么问题】上下文污染——编码过程中的大量读文件、试错、构建日志都在"
        "子 Agent 的隔离会话里，只把最终总结回传给父 Agent，主对话保持干净；"
        "子代理内禁止再嵌套。"
        "【不擅长什么】不解决并发：子 Agent 会继承父上下文副本、各自独立消耗模型调用，"
        "并发派发会成倍放大 token 开销与限流风险，因此被强制串行（一次只派一个）。"
        "【何时用】需要隔离一段编码/调试工作、不想让中间过程污染主上下文时。"
        "【何时改用别的】需要并发跑多个任务 → pipeline_runner（前端可视化、带门禁）或 "
        "orchestrator（后台静默批量跑）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "要执行的子任务内容（必填）",
            },
            "background": {
                "type": "string",
                "description": "任务背景与已知信息（可选，将与任务一并提供给子Agent）",
            },
            "name": {
                "type": "string",
                "description": "子Agent的名称（可选，用于标识和区分不同的子Agent）",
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
        "required": ["task"],
    }

    def execute(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        执行代码子任务并返回结果（由 CodeAgent 托管执行）。
        返回:
          - success: 是否成功
          - stdout: CodeAgent 执行结果（字符串；若为 None 则返回“任务执行完成”）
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
                    "stderr": "子Agent内禁止嵌套调用 sub_code_agent",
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

            # 读取子 Agent 名称（可选）
            agent_name: str = str(args.get("name", "")).strip()

            # 继承父 Agent 的模型组与工具使用集（用于覆盖默认值）
            parent_agent = args.get("agent")

            # 权限检查：仅 CodeAgent 可调用此工具
            if parent_agent is not None:
                if not isinstance(parent_agent, CodeAgent):
                    return {
                        "success": False,
                        "stdout": "",
                        "stderr": "sub_code_agent 工具仅支持 CodeAgent 调用，当前 Agent 类型不支持此工具。",
                    }

            # 获取父 Agent 的对话历史（在创建 CodeAgent 之前）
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
            # 如未注入父 Agent，尝试从全局获取当前或任一已注册 Agent
            if parent_agent is None:
                try:
                    from jarvis.jarvis_utils import globals as G  # 延迟导入避免循环

                    curr = G.get_current_agent_name()
                    if curr:
                        parent_agent = getattr(G, "global_agents", {}).get(curr)
                    if parent_agent is None and getattr(G, "global_agents", {}):
                        try:
                            parent_agent = next(iter(G.global_agents.values()))
                        except Exception:
                            parent_agent = None
                except Exception:
                    parent_agent = None

            use_tools: List[str] = []
            try:
                if parent_agent is not None:
                    parent_registry = parent_agent.get_tool_registry()
                    if parent_registry:
                        for t in parent_registry.get_all_tools():
                            if isinstance(t, dict) and t.get("name"):
                                use_tools.append(str(t["name"]))
            except Exception as e:
                save_exception(
                    e, module="jarvis_tools.sub_code_agent", function="execute"
                )
                pass

            # 创建 CodeAgent：参数优先使用父Agent的配置（若可获取），否则使用默认
            # 推断/继承 tool_group
            tool_group = None
            try:
                if parent_agent is not None:
                    tool_group = getattr(parent_agent, "tool_group", tool_group)
            except Exception as e:
                save_exception(
                    e, module="jarvis_tools.sub_code_agent", function="execute"
                )
                pass

            # 依据父Agent已启用工具集，推导 append_tools（作为在 CodeAgent 基础工具上的增量）
            # 禁用 sub_agent 和 sub_code_agent，避免无限递归
            forbidden_tools = {"sub_agent", "sub_code_agent"}
            append_tools = None
            try:
                base_tools = [
                    "execute_script",
                    "read_code",
                    "edit_file",
                    "write_file",
                ]
                if use_tools:
                    # 过滤掉基础工具和禁止的工具
                    extras = [
                        t
                        for t in use_tools
                        if t not in base_tools and t not in forbidden_tools
                    ]
                    append_tools = ",".join(extras) if extras else None
            except Exception:
                append_tools = None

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

            # 继承父 Agent 的非交互模式设置
            # 当父Agent设置了auto_complete=True或non_interactive=True时，子Agent强制非交互模式
            parent_non_interactive = None
            parent_auto_complete = None
            try:
                if parent_agent is not None:
                    parent_non_interactive = getattr(
                        parent_agent, "non_interactive", None
                    )
                    parent_auto_complete = getattr(parent_agent, "auto_complete", None)
            except Exception:
                parent_non_interactive = None
                parent_auto_complete = None

            # 继承父 Agent 的交互配置：父Agent非交互或自动完成时，子Agent强制非交互；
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

            # 自动禁用review功能
            disable_review = True

            # 创建 CodeAgent，捕获 SystemExit 异常（如 git 配置不完整）
            try:
                code_agent = CodeAgent(
                    name=agent_name,
                    need_summary=True,
                    append_tools=append_tools,
                    tool_group=tool_group,
                    non_interactive=force_non_interactive,
                    rule_names=rule_names,
                    disable_review=disable_review,
                    auto_complete=True,
                )
                # 标记当前 agent 为 sub_agent，禁止其创建 sub 类型任务或嵌套 sub_agent
                code_agent.set_user_data("__is_sub_agent__", True)
            except SystemExit as se:
                # 将底层 sys.exit 转换为工具错误，避免终止进程
                return {
                    "success": False,
                    "stdout": "",
                    "stderr": f"初始化 CodeAgent 失败（可能未配置 git 或当前非 git 仓库）: {se}",
                }

            # 子 Agent 需要自动完成
            try:
                # 同步父 Agent 工具使用集（如可用），但禁用 sub_agent 和 sub_code_agent 避免无限递归
                if use_tools:
                    forbidden_tools = {"sub_agent", "sub_code_agent"}
                    filtered_tools = [t for t in use_tools if t not in forbidden_tools]
                    if filtered_tools:
                        code_agent.set_use_tools(filtered_tools)
                # 不再从父 Agent 获取模型名，使用系统默认配置（符合"不依赖父 Agent"的约定）
            except Exception as e:
                save_exception(
                    e, module="jarvis_tools.sub_code_agent", function="execute"
                )
                pass

            # 设置继承的对话历史到 CodeAgent（在 CodeAgent 创建后）
            if parent_messages and hasattr(code_agent, "model"):
                try:
                    # 在第一个用户消息前插入角色切换说明
                    role_switch_note = """【角色切换说明】
你现在是子Agent（sub_code_agent），已集成父Agent的完整对话历史与上下文。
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
                    code_agent.model.set_messages(modified_messages)
                    # 已继承父Agent历史记录，跳过首次运行初始化（规则选择等流程）
                    code_agent.first = False
                except Exception:
                    # 设置失败不影响主流程
                    pass

            # 执行子任务（无提交信息前后缀）
            ret = code_agent.run(enhanced_task)

            # 合并子 agent 的记忆标签到父 agent
            if parent_agent and hasattr(parent_agent, "add_memory_tags"):
                try:
                    child_tags = code_agent.get_memory_tags()
                    if child_tags:
                        parent_agent.add_memory_tags(child_tags)
                except Exception:
                    # 合并标签失败不影响主要功能
                    pass

            return {
                "success": True,
                "stdout": ret,
                "stderr": "",
            }
        except Exception as e:
            return {
                "success": False,
                "stdout": "",
                "stderr": f"执行子任务失败: {str(e)}",
            }
