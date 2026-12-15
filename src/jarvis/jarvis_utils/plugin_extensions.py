# -*- coding: utf-8 -*-
"""插件扩展点声明表（扩展点定义的唯一事实来源）。

背景（Issue #384）：
    此前新增一个插件扩展点需要同时改 4 处——
      1. ``jarvis_utils/utils.py`` 的 ``_PLUGIN_EXTENSION_FIELDS``
      2. 同文件 ``_PLUGIN_EXTENSION_FIELD_API_VERSION``
      3. ``jarvis_tools/plugin_registry.py`` 的 ``register_*`` 方法
      4. 同文件 ``revoke_plugin()`` 里的撤销器列表
    漏改的后果是**静默的**：字段能被解析但不会登记 → 卸载时撤不掉 → 资源泄漏。

本模块把这些定义收敛成一张声明表 ``EXTENSIONS``，由它派生：
    - ``_PLUGIN_EXTENSION_FIELDS`` / ``_PLUGIN_EXTENSION_FIELD_API_VERSION``
      （见 ``jarvis_utils/utils.py``，由本表派生，保持向后兼容的 frozenset/dict 类型）
    - ``PluginRegistry`` 的登记类别与撤销器（见 ``jarvis_tools/plugin_registry.py``）

新增扩展点只需在 ``EXTENSIONS`` 里加一条，其余全部自动派生。

设计要点：
    - 本模块**不导入** ``jarvis_utils.utils`` / ``jarvis_tools.plugin_registry``，
      避免循环导入（utils 与 plugin_registry 反向导入本模块）。
    - ``revoker`` 为撤销器标识（字符串），对应 ``PluginRegistry.set_<revoker>_revoker``
      注册的全局撤销器；启动时 ``validate_extensions()`` 自检其存在性，缺失 fail loud。
    - ``registry`` 为 ``PluginRegistry`` 的登记类别（字符串），``None`` 表示该字段
      不登记到 ``PluginRegistry``（如 ``ENV`` / ``replace_map`` 等纯配置合并型字段）。
    - ``kind`` 描述字段值的形态：``dir``（目录列表）/ ``structured``（结构化声明）。
"""

from dataclasses import dataclass
from typing import Dict
from typing import FrozenSet
from typing import List
from typing import Optional
from typing import Tuple


@dataclass(frozen=True)
class PluginExtension:
    """单个插件扩展点的声明。

    属性:
        field: config.yaml 中的字段名（扩展点白名单键）
        api_version: 该字段首次引入的插件接口版本
        kind: 字段值形态，``dir``（目录路径列表）或 ``structured``（结构化声明）
        registry: ``PluginRegistry`` 的登记类别标识；``None`` 表示不登记
        revoker: 撤销器标识，对应 ``PluginRegistry.set_<revoker>_revoker``；
            ``None`` 表示该扩展点无独立撤销器
        loader: 加载器可读标识（描述由谁消费该字段），仅用于文档与自检展示
        description: 人类可读说明（用于自动生成扩展点清单）
        revoke_note: 撤销方式说明；非空表示该扩展点**不由 PluginRegistry 撤销器
            撤销**（而是由调用方显式撤销），此时允许 ``registry`` 非空而
            ``revoker`` 为空，且自检会校验说明非空（避免「忘了写 revoker」被
            说明掩盖）
    """

    field: str
    api_version: str
    kind: str
    registry: Optional[str] = None
    revoker: Optional[str] = None
    loader: Optional[str] = None
    description: str = ""
    revoke_note: str = ""


# ----------------------------------------------------------------------
# 扩展点声明表（唯一事实来源）
#
# 新增扩展点：在此追加一条 PluginExtension 即可，无需再改 utils.py /
# plugin_registry.py。若该扩展点需要「卸载时撤销」，请同时：
#   1. 在 PluginRegistry 增加对应的登记容器与 set_<revoker>_revoker；
#   2. 在注册方（如网关启动处）调用 set_<revoker>_revoker 注册撤销器；
# 否则 validate_extensions() 会在启动自检时 fail loud。
# ----------------------------------------------------------------------
EXTENSIONS: Tuple[PluginExtension, ...] = (
    # ---------------- 目录类扩展点（1.0） ----------------
    PluginExtension(
        field="tool_load_dirs",
        api_version="1.0",
        kind="dir",
        registry="tools",
        revoker="tool",
        loader="ToolRegistry",
        description="Agent 工具目录",
    ),
    PluginExtension(
        field="rules_load_dirs",
        api_version="1.0",
        kind="dir",
        registry="rules",
        revoker="rules",
        loader="RulesManager",
        description="规则（Markdown）目录",
    ),
    PluginExtension(
        field="agent_definition_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="AgentDefinitionLoader",
        description="Agent 定义（YAML）目录",
    ),
    PluginExtension(
        field="roles_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="RolesManager",
        description="角色定义目录",
    ),
    PluginExtension(
        field="orchestration",
        api_version="1.0",
        kind="structured",
        registry=None,
        revoker=None,
        loader="get_plugin_orchestrations",
        description="编排流水线声明",
    ),
    PluginExtension(
        field="after_tool_call_cb_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="EventCallbackLoader",
        description="工具调用后回调目录（旧字段，向后兼容）",
    ),
    PluginExtension(
        field="builtin_input_handler_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="builtin_input_handler",
        description="内置输入处理器目录",
    ),
    PluginExtension(
        field="before_tool_call_cb_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="EventCallbackLoader",
        description="工具调用前回调目录（旧字段，向后兼容）",
    ),
    PluginExtension(
        field="before_model_call_cb_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="EventCallbackLoader",
        description="模型调用前回调目录（旧字段，向后兼容）",
    ),
    PluginExtension(
        field="after_model_call_cb_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="EventCallbackLoader",
        description="模型调用后回调目录（旧字段，向后兼容）",
    ),
    PluginExtension(
        field="tool_output_sanitizer_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="ToolOutputSanitizer",
        description="工具输出脱敏器目录",
    ),
    PluginExtension(
        field="summary_cb_dirs",
        api_version="1.0",
        kind="dir",
        registry=None,
        revoker=None,
        loader="EventCallbackLoader",
        description="摘要回调目录（旧字段，向后兼容）",
    ),
    PluginExtension(
        field="replace_map",
        api_version="1.0",
        kind="structured",
        registry=None,
        revoker=None,
        loader="get_replace_map",
        description="模板替换映射",
    ),
    PluginExtension(
        field="mcp",
        api_version="1.0",
        kind="structured",
        registry=None,
        revoker=None,
        loader="MCPLoader",
        description="MCP 服务器声明",
    ),
    # ---------------- 结构化扩展点（1.1） ----------------
    PluginExtension(
        field="event_callbacks",
        api_version="1.1",
        kind="structured",
        registry=None,
        revoker=None,
        loader="EventCallbackLoader",
        description="事件回调声明（统一入口）",
    ),
    PluginExtension(
        field="lsp",
        api_version="1.1",
        kind="structured",
        registry=None,
        revoker=None,
        loader="LSPConfigReader",
        description="LSP 语言服务声明",
    ),
    PluginExtension(
        field="platforms",
        api_version="1.1",
        kind="structured",
        registry="platforms",
        revoker="platform",
        loader="PlatformRegistry",
        description="模型平台提供商",
    ),
    PluginExtension(
        field="timer_actions",
        api_version="1.1",
        kind="structured",
        registry="timer_actions",
        revoker="timer_action",
        loader="TimerActionRegistry",
        description="定时任务动作类型",
    ),
    PluginExtension(
        field="audit",
        api_version="1.1",
        kind="structured",
        registry="audit",
        revoker="audit",
        loader="AuditSinkRegistry",
        description="审计 sink 与自定义审计事件类型",
    ),
    PluginExtension(
        field="message_types",
        api_version="1.1",
        kind="structured",
        registry="message_types",
        revoker="message_type",
        loader="MessageTypeRegistry",
        description="网关自定义消息类型",
    ),
    PluginExtension(
        field="agent_types",
        api_version="1.1",
        kind="structured",
        registry="agent_types",
        revoker="agent_type",
        loader="AgentTypeRegistry",
        description="Agent 类型",
    ),
    PluginExtension(
        field="gateway",
        api_version="1.1",
        kind="structured",
        registry="gateway",
        revoker="gateway",
        loader="GatewayExtensionRegistry",
        description="网关路由与中间件",
    ),
    PluginExtension(
        field="input_sources",
        api_version="1.1",
        kind="structured",
        registry="input_sources",
        # 撤销由 stop_input_sources 显式完成（需调用回调 stop() 钩子），
        # 不走 PluginRegistry 撤销器，故此处 revoker 为 None 并给出 revoke_note。
        revoker=None,
        revoke_note="由 jarvis_agent.io_sources.stop_input_sources 显式撤销（需调用回调 stop() 钩子）",
        loader="IOSourceRegistry",
        description="输入源（io_sources 扩展点）",
    ),
    PluginExtension(
        field="output_sources",
        api_version="1.1",
        kind="structured",
        registry="output_sources",
        revoker=None,
        revoke_note="由 jarvis_agent.io_sources.stop_output_sources 显式撤销",
        loader="IOSourceRegistry",
        description="输出源（io_sources 扩展点）",
    ),
    # ---------------- 结构化扩展点（1.2） ----------------
    PluginExtension(
        field="tool_call_parsers",
        api_version="1.2",
        kind="dir",
        registry="tool_call_parsers",
        revoker="tool_call_parser",
        loader="ToolCallParserRegistry",
        description="工具调用解析器目录",
    ),
    # ---------------- 结构化扩展点（1.3） ----------------
    PluginExtension(
        field="tool_result_renderers",
        api_version="1.3",
        kind="dir",
        registry="tool_result_renderers",
        revoker="tool_result_renderer",
        loader="ToolResultRendererRegistry",
        description="工具结果渲染器目录",
    ),
    # ---------------- 目录类扩展点（1.4） ----------------
    PluginExtension(
        field="prompt_segments",
        api_version="1.4",
        kind="dir",
        registry="prompt_segments",
        revoker="prompt_segment",
        loader="PromptSegmentRegistry",
        description="Prompt 片段目录",
    ),
    PluginExtension(
        field="context_compressors",
        api_version="1.5",
        kind="dir",
        registry="context_compressors",
        revoker="context_compressor",
        loader="ContextCompressorRegistry",
        description="上下文压缩策略目录",
    ),
    # ---------------- 目录类扩展点（1.6） ----------------
    PluginExtension(
        field="message_renderers",
        api_version="1.6",
        kind="dir",
        registry="message_renderers",
        revoker="message_renderer",
        loader="MessageRendererRegistry",
        description="消息渲染器目录",
    ),
    # ---------------- 目录类扩展点（1.7） ----------------
    PluginExtension(
        field="approval_policies",
        api_version="1.7",
        kind="dir",
        registry="approval_policies",
        revoker="approval_policy",
        loader="ApprovalPolicyRegistry",
        description="工具审批策略目录",
    ),
    # ---------------- 目录类扩展点（1.8） ----------------
    PluginExtension(
        field="session_stores",
        api_version="1.8",
        kind="dir",
        registry="session_stores",
        revoker="session_store",
        loader="SessionStoreRegistry",
        description="会话存储后端目录",
    ),
    # ---------------- 目录类扩展点（1.9） ----------------
    PluginExtension(
        field="rule_selectors",
        api_version="1.9",
        kind="dir",
        registry="rule_selectors",
        revoker="rule_selector",
        loader="RuleSelectorRegistry",
        description="规则选择器目录（过滤/修改/替换规则选择结果）",
    ),
    PluginExtension(
        field="tool_filters",
        api_version="1.9",
        kind="dir",
        registry="tool_filters",
        revoker="tool_filter",
        loader="ToolFilterRegistry",
        description="工具过滤器目录（按策略过滤工具）",
    ),
    PluginExtension(
        field="task_analysis_hooks",
        api_version="1.9",
        kind="dir",
        registry="task_analysis_hooks",
        revoker="task_analysis_hook",
        loader="TaskAnalysisHookRegistry",
        description="任务分析钩子目录（跳过分析/修改分析提示词）",
    ),
    # ---------------- 目录类扩展点（1.10） ----------------
    PluginExtension(
        field="plugin_context",
        api_version="1.10",
        kind="dir",
        registry="plugin_context",
        revoker="plugin_context",
        loader="PluginContextRegistry",
        description="插件上下文数据存储后端目录（插件上下文数据持久化 KV）",
    ),
    # ---------------- 纯配置合并型字段（不登记、不撤销） ----------------
    PluginExtension(
        field="ENV",
        api_version="1.0",
        kind="structured",
        registry=None,
        revoker=None,
        loader="get_plugin_env",
        description="插件注入的环境变量",
    ),
)


# ----------------------------------------------------------------------
# 派生数据
# ----------------------------------------------------------------------
_PLUGIN_EXTENSION_FIELDS: FrozenSet[str] = frozenset(e.field for e in EXTENSIONS)

_PLUGIN_EXTENSION_FIELD_API_VERSION: Dict[str, str] = {
    e.field: e.api_version for e in EXTENSIONS
}

# 字段 -> 声明（便于按字段名快速查表）
_EXTENSION_BY_FIELD: Dict[str, PluginExtension] = {e.field: e for e in EXTENSIONS}

# 需要登记到 PluginRegistry 的扩展点（registry 非空）
_REGISTRY_EXTENSIONS: Tuple[PluginExtension, ...] = tuple(
    e for e in EXTENSIONS if e.registry is not None
)

# 全部撤销器标识（去重，保序）
REVOKER_IDS: Tuple[str, ...] = tuple(
    dict.fromkeys(e.revoker for e in EXTENSIONS if e.revoker is not None)
)


def get_extension(field: str) -> Optional[PluginExtension]:
    """按字段名取扩展点声明；不存在返回 None。"""
    return _EXTENSION_BY_FIELD.get(field)


def list_extension_fields() -> List[str]:
    """返回全部扩展点字段名（按声明顺序）。"""
    return [e.field for e in EXTENSIONS]


def validate_extensions() -> List[str]:
    """启动自检：校验声明表自身的一致性。

    检查项：
        1. 字段名唯一（重复声明会导致派生集合静默丢失其一）；
        2. ``registry`` 非空时 ``revoker`` 必须非空（登记了却撤不掉 = 资源泄漏）；
        3. ``registry`` 必须是 PluginRegistry 已知的登记类别；
        4. ``revoker`` 必须是 PluginRegistry 已知的撤销器标识；
        5. ``kind`` 取值合法。

    返回:
        问题描述列表；为空表示校验通过。调用方应 fail loud（记录错误日志），
        而不是静默忽略——这正是 Issue #384 要消除的失败模式。
    """
    problems: List[str] = []

    seen: Dict[str, int] = {}
    for ext in EXTENSIONS:
        seen[ext.field] = seen.get(ext.field, 0) + 1
    for field, count in seen.items():
        if count > 1:
            problems.append(f"扩展点字段重复声明: {field}（出现 {count} 次）")

    known_registries = _known_registry_kinds()
    known_revokers = _known_revoker_ids()

    for ext in EXTENSIONS:
        if ext.kind not in ("dir", "structured"):
            problems.append(f"扩展点 {ext.field} 的 kind 非法: {ext.kind}")
        if ext.registry is not None:
            if ext.revoker is None and not ext.revoke_note:
                problems.append(
                    f"扩展点 {ext.field} 声明了 registry={ext.registry} "
                    f"但缺少 revoker（登记了却无法撤销，会导致资源泄漏）；"
                    f"若确实由调用方显式撤销，请填写 revoke_note 说明"
                )
            if known_registries is not None and ext.registry not in known_registries:
                problems.append(
                    f"扩展点 {ext.field} 的 registry={ext.registry} "
                    f"不是 PluginRegistry 已知的登记类别"
                )
        if ext.revoker is not None:
            if known_revokers is not None and ext.revoker not in known_revokers:
                problems.append(
                    f"扩展点 {ext.field} 的 revoker={ext.revoker} "
                    f"不是 PluginRegistry 已知的撤销器标识"
                )
    return problems


def _known_registry_kinds() -> Optional[FrozenSet[str]]:
    """从 PluginRegistry 读取已知登记类别；不可用（循环导入期）时返回 None。"""
    try:
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
    except Exception:  # pragma: no cover - 循环导入兜底
        return None
    return frozenset(PluginRegistry.known_registry_kinds())


def _known_revoker_ids() -> Optional[FrozenSet[str]]:
    """从 PluginRegistry 读取已知撤销器标识；不可用时返回 None。"""
    try:
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
    except Exception:  # pragma: no cover - 循环导入兜底
        return None
    return frozenset(PluginRegistry.known_revoker_ids())


__all__ = [
    "EXTENSIONS",
    "PluginExtension",
    "REVOKER_IDS",
    "_EXTENSION_BY_FIELD",
    "_PLUGIN_EXTENSION_FIELD_API_VERSION",
    "_PLUGIN_EXTENSION_FIELDS",
    "_REGISTRY_EXTENSIONS",
    "get_extension",
    "list_extension_fields",
    "validate_extensions",
]
