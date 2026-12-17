# -*- coding: utf-8 -*-
from typing import List
from typing import Optional

from jarvis.jarvis_agent.protocols import OutputHandlerProtocol
from jarvis.jarvis_tools.registry import ToolRegistry


def get_tool_registry(
    output_handlers: List[OutputHandlerProtocol],
) -> Optional[ToolRegistry]:
    """Get the ToolRegistry instance from output handlers."""
    for handler in output_handlers:
        if isinstance(handler, ToolRegistry):
            return handler
    return None


def build_action_prompt(
    output_handlers: List[OutputHandlerProtocol],
    task_context: Optional[str] = None,
) -> str:
    """
    Builds the action prompt string from a list of output handlers.

    Args:
        output_handlers: A list of output handler instances.
        task_context: Optional task context text, passed to ToolRegistry.prompt()
            for tool pre-selection when the tool count is large.

    Returns:
        A formatted string containing the action prompt.
    """
    action_prompt = """
<actions>
# 🧰 可用操作
以下是你可用的操作：
"""

    # Add tool list overview
    action_prompt += "\n<overview>\n## Action List\n"
    action_prompt += (
        "[" + ", ".join([handler.name() for handler in output_handlers]) + "]"
    )
    action_prompt += "\n</overview>"

    # Add details for each tool
    action_prompt += "\n\n<details>\n# 📝 Action Details\n"
    for handler in output_handlers:
        action_prompt += f"\n<tool>\n## {handler.name()}\n"
        # Get the handler's prompt and ensure correct formatting
        if isinstance(handler, ToolRegistry):
            handler_prompt = handler.prompt(task_context).strip()
        else:
            handler_prompt = handler.prompt().strip()
        # Adjust indentation to maintain hierarchy
        handler_prompt = "\n".join(
            "   " + line if line.strip() else line
            for line in handler_prompt.split("\n")
        )
        action_prompt += handler_prompt + "\n</tool>\n"

    # Add tool usage summary
    action_prompt += """
</details>

<rules>
# ❗ 重要规则（严格遵守，违反易出错）
1. **遵守各工具的格式**：按每个工具要求的格式调用，包括参数类型、必填字段等。
2. **禁止虚构结果**：一切结论以工具实际返回为准，禁止推测、假设或编造。
3. **技能/规则不足时**：用 `auto_select_rule` 自动挑选最合适的规则（最多 5 个），或用 `load_rule` 按路径加载指定规则文件。
"""

    action_prompt += "</rules>\n</actions>\n"
    return action_prompt
