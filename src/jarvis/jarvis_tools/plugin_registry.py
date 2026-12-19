# -*- coding: utf-8 -*-
"""插件资源注册追踪器（可逆效应的事实来源）。

借鉴 Cordis 的 reversible effects 理念：插件在加载时显式登记它注册了哪些
资源（工具、规则等），卸载时按登记精确撤销，实现 register/unregister 完全对称。

PluginRegistry 是进程内全局单例，被 ToolRegistry / RulesManager 在加载插件
资源时写入，被 uninstall_plugin 在卸载时读取并撤销。它是插件可逆效应的唯一
事实来源，不依赖路径反推，而是显式登记。
"""

from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional
from typing import Set


class PluginRegistry:
    """插件资源注册追踪器。

    维护「插件名 -> 该插件注册的工具名/规则名集合」的映射，提供登记、查询与
    整体撤销接口。卸载插件时调用 revoke_plugin 即可精确撤销该插件注册的
    全部资源。

    同时持有全局撤销器（由 ToolRegistry / RulesManager 实例注册），
    revoke_plugin 据此实际执行卸载。

    登记类别与撤销器的「事实来源」是 ``jarvis_utils/plugin_extensions.py`` 的
    ``EXTENSIONS`` 声明表（Issue #384）：``REGISTRY_KINDS`` / ``REVOKER_IDS``
    由该表派生，``register_extension`` 与 ``revoke_plugin`` 按表驱动，
    新增扩展点无需再改本类的撤销逻辑。
    """

    _instance: Optional["PluginRegistry"] = None

    # 登记类别 -> 内部登记容器属性名（由 EXTENSIONS 声明表的 registry 字段引用）
    _REGISTRY_STORAGE: Dict[str, str] = {
        "tools": "_plugin_tools",
        "rules": "_plugin_rules",
        "platforms": "_plugin_platforms",
        "timer_actions": "_plugin_timer_actions",
        "audit": "_plugin_audit_sinks",
        "message_types": "_plugin_message_types",
        "agent_types": "_plugin_agent_types",
        "gateway": "_plugin_gateway_routes",
        "input_sources": "_plugin_input_sources",
        "output_sources": "_plugin_output_sources",
        "tool_call_parsers": "_plugin_tool_call_parsers",
        "tool_result_renderers": "_plugin_tool_result_renderers",
        "prompt_segments": "_plugin_prompt_segments",
        "context_compressors": "_plugin_context_compressors",
        "message_renderers": "_plugin_message_renderers",
        "approval_policies": "_plugin_approval_policies",
        "session_stores": "_plugin_session_stores",
        "rule_selectors": "_plugin_rule_selectors",
        "tool_filters": "_plugin_tool_filters",
        "task_analysis_hooks": "_plugin_task_analysis_hooks",
        "plugin_context": "_plugin_context_stores",
    }

    # 撤销器标识 -> 撤销器持有属性名（由 EXTENSIONS 声明表的 revoker 字段引用）
    _REVOKER_STORAGE: Dict[str, str] = {
        "tool": "_tool_revoker",
        "rules": "_rules_revoker",
        "platform": "_platform_revoker",
        "timer_action": "_timer_action_revoker",
        "audit": "_audit_revoker",
        "message_type": "_message_type_revoker",
        "agent_type": "_agent_type_revoker",
        "gateway": "_gateway_revoker",
        "tool_call_parser": "_tool_call_parser_revoker",
        "tool_result_renderer": "_tool_result_renderer_revoker",
        "prompt_segment": "_prompt_segment_revoker",
        "context_compressor": "_context_compressor_revoker",
        "message_renderer": "_message_renderer_revoker",
        "approval_policy": "_approval_policy_revoker",
        "session_store": "_session_store_revoker",
        "rule_selector": "_rule_selector_revoker",
        "tool_filter": "_tool_filter_revoker",
        "task_analysis_hook": "_task_analysis_hook_revoker",
        "plugin_context": "_plugin_context_revoker",
    }

    # 登记类别 -> revoke_plugin 返回值中的键名（保持既有契约不变）
    _REVOKE_RESULT_KEY: Dict[str, str] = {
        "tools": "tools",
        "rules": "rules",
        "platforms": "platforms",
        "timer_actions": "timer_actions",
        "audit": "audit_sinks",
        "message_types": "message_types",
        "agent_types": "agent_types",
        "gateway": "gateway_routes",
        "input_sources": "input_sources",
        "output_sources": "output_sources",
        "tool_call_parsers": "tool_call_parsers",
        "tool_result_renderers": "tool_result_renderers",
        "prompt_segments": "prompt_segments",
        "context_compressors": "context_compressors",
        "message_renderers": "message_renderers",
        "approval_policies": "approval_policies",
        "session_stores": "session_stores",
        "rule_selectors": "rule_selectors",
        "tool_filters": "tool_filters",
        "task_analysis_hooks": "task_analysis_hooks",
        "plugin_context": "plugin_context",
    }

    @classmethod
    def known_registry_kinds(cls) -> Set[str]:
        """已知登记类别集合（供声明表自检）。"""
        return set(cls._REGISTRY_STORAGE)

    @classmethod
    def known_revoker_ids(cls) -> Set[str]:
        """已知撤销器标识集合（供声明表自检）。"""
        return set(cls._REVOKER_STORAGE)

    def __init__(self) -> None:
        self._plugin_tools: Dict[str, Set[str]] = {}
        self._plugin_rules: Dict[str, Set[str]] = {}
        # 插件名 -> 是否应用于 code_agent（由插件 config 的 code_agent_tools 字段声明）
        self._plugin_code_agent_tools: Dict[str, bool] = {}
        self._plugin_platforms: Dict[str, Set[str]] = {}
        self._plugin_timer_actions: Dict[str, Set[str]] = {}
        self._plugin_audit_sinks: Dict[str, Set[str]] = {}
        self._plugin_audit_event_types: Dict[str, Set[str]] = {}
        self._plugin_message_types: Dict[str, Set[str]] = {}
        # 插件名 -> {Agent 类型名 -> {"entry_point": str, "description": str,
        #                              "args": List[str], "env": Dict[str, str]}}
        self._plugin_agent_types: Dict[str, Dict[str, Dict[str, Any]]] = {}
        # 插件名 -> {路由键("METHOD path") -> {"path": str, "method": str, "handler": str}}
        self._plugin_gateway_routes: Dict[str, Dict[str, Dict[str, str]]] = {}
        # 插件名 -> {中间件名 -> {"handler": str}}
        self._plugin_gateway_middleware: Dict[str, Dict[str, Dict[str, str]]] = {}
        # 插件名 -> 输入源/输出源名集合（io_sources 扩展点）
        self._plugin_input_sources: Dict[str, Set[str]] = {}
        self._plugin_output_sources: Dict[str, Set[str]] = {}
        # 插件名 -> 工具调用解析器名集合（tool_call_parsers 扩展点）
        self._plugin_tool_call_parsers: Dict[str, Set[str]] = {}
        # 插件名 -> 工具结果渲染器名集合（tool_result_renderers 扩展点）
        self._plugin_tool_result_renderers: Dict[str, Set[str]] = {}
        # 插件名 -> prompt 片段 ID 集合（prompt_segments 扩展点）
        self._plugin_prompt_segments: Dict[str, Set[str]] = {}
        # 插件名 -> 上下文压缩策略 ID 集合（context_compressors 扩展点）
        self._plugin_context_compressors: Dict[str, Set[str]] = {}
        # 插件名 -> 消息渲染器 ID 集合（message_renderers 扩展点）
        self._plugin_message_renderers: Dict[str, Set[str]] = {}
        # 插件名 -> 审批策略 ID 集合（approval_policies 扩展点）
        self._plugin_approval_policies: Dict[str, Set[str]] = {}
        # 插件名 -> 会话存储后端 ID 集合（session_stores 扩展点）
        self._plugin_session_stores: Dict[str, Set[str]] = {}
        # 插件名 -> 规则选择器 ID 集合（rule_selectors 扩展点）
        self._plugin_rule_selectors: Dict[str, Set[str]] = {}
        # 插件名 -> 工具过滤器 ID 集合（tool_filters 扩展点）
        self._plugin_tool_filters: Dict[str, Set[str]] = {}
        # 插件名 -> 任务分析钩子 ID 集合（task_analysis_hooks 扩展点）
        self._plugin_task_analysis_hooks: Dict[str, Set[str]] = {}
        # 插件名 -> 上下文数据存储后端 ID 集合（plugin_context 扩展点）
        self._plugin_context_stores: Dict[str, Set[str]] = {}
        self._tool_revoker: Optional[Callable[[str], int]] = None
        self._rules_revoker: Optional[Callable[[str], int]] = None
        self._platform_revoker: Optional[Callable[[str], int]] = None
        self._timer_action_revoker: Optional[Callable[[str], int]] = None
        self._audit_revoker: Optional[Callable[[str], int]] = None
        self._message_type_revoker: Optional[Callable[[str], int]] = None
        self._agent_type_revoker: Optional[Callable[[str], int]] = None
        self._gateway_revoker: Optional[Callable[[str], int]] = None
        self._tool_call_parser_revoker: Optional[Callable[[str], int]] = None
        self._tool_result_renderer_revoker: Optional[Callable[[str], int]] = None
        self._prompt_segment_revoker: Optional[Callable[[str], int]] = None
        self._context_compressor_revoker: Optional[Callable[[str], int]] = None
        self._message_renderer_revoker: Optional[Callable[[str], int]] = None
        self._approval_policy_revoker: Optional[Callable[[str], int]] = None
        self._session_store_revoker: Optional[Callable[[str], int]] = None
        self._rule_selector_revoker: Optional[Callable[[str], int]] = None
        self._tool_filter_revoker: Optional[Callable[[str], int]] = None
        self._task_analysis_hook_revoker: Optional[Callable[[str], int]] = None
        self._plugin_context_revoker: Optional[Callable[[str], int]] = None

    @classmethod
    def instance(cls) -> "PluginRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = PluginRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 撤销器注册
    # ------------------------------------------------------------------
    def set_tool_revoker(self, revoker: Optional[Callable[[str], int]]) -> None:
        """注册/清除全局工具撤销器（由 ToolRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的工具数量。
        """
        self._tool_revoker = revoker

    def set_rules_revoker(self, revoker: Optional[Callable[[str], int]]) -> None:
        """注册/清除全局规则撤销器（由 RulesManager 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的规则数量。
        """
        self._rules_revoker = revoker

    def set_platform_revoker(self, revoker: Optional[Callable[[str], int]]) -> None:
        """注册/清除全局平台撤销器（由 PlatformRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的平台数量。
        """
        self._platform_revoker = revoker

    def set_timer_action_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局定时动作撤销器（由 TimerActionRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的定时动作数量。
        """
        self._timer_action_revoker = revoker

    def set_audit_revoker(self, revoker: Optional[Callable[[str], int]]) -> None:
        """注册/清除全局审计扩展撤销器（由 AuditSinkRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的审计 sink 数量。
        """
        self._audit_revoker = revoker

    def set_message_type_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局消息类型撤销器（由 MessageTypeRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的消息类型数量。
        """
        self._message_type_revoker = revoker

    def set_agent_type_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局 Agent 类型撤销器（由 AgentTypeRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的 Agent 类型数量。
        """
        self._agent_type_revoker = revoker

    def set_gateway_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局网关扩展撤销器（由 GatewayExtensionRegistry 实例注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的路由+中间件数量。
        """
        self._gateway_revoker = revoker

    def set_tool_call_parser_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局工具调用解析器撤销器（由 ToolCallParserRegistry 注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的解析器数量。
        """
        self._tool_call_parser_revoker = revoker

    def set_tool_result_renderer_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局工具结果渲染器撤销器（由 ToolResultRendererRegistry 注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的渲染器数量。
        """
        self._tool_result_renderer_revoker = revoker

    def set_prompt_segment_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局 prompt 片段撤销器（由 PromptSegmentRegistry 注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的片段数量。
        """
        self._prompt_segment_revoker = revoker

    def set_context_compressor_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局上下文压缩策略撤销器（由 ContextCompressorRegistry 注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的策略数量。
        """
        self._context_compressor_revoker = revoker

    def set_message_renderer_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局消息渲染器撤销器（由 MessageRendererRegistry 注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的渲染器数量。
        """
        self._message_renderer_revoker = revoker

    def set_approval_policy_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局审批策略撤销器（由 ApprovalPolicyRegistry 注册）。

        撤销器签名：revoker(plugin_name) -> 被撤销的策略数量。
        """
        self._approval_policy_revoker = revoker

    def set_session_store_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局会话存储后端撤销器（由 SessionStoreRegistry 注册）。
        撤销器签名：revoker(plugin_name) -> 被撤销的后端数量。
        """
        self._session_store_revoker = revoker

    def set_rule_selector_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局规则选择器撤销器（由 RuleSelectorRegistry 注册）。
        撤销器签名：revoker(plugin_name) -> 被撤销的选择器数量。
        """
        self._rule_selector_revoker = revoker

    def set_tool_filter_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局工具过滤器撤销器（由 ToolFilterRegistry 注册）。
        撤销器签名：revoker(plugin_name) -> 被撤销的过滤器数量。
        """
        self._tool_filter_revoker = revoker

    def set_task_analysis_hook_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局任务分析钩子撤销器（由 TaskAnalysisHookRegistry 注册）。
        撤销器签名：revoker(plugin_name) -> 被撤销的钩子数量。
        """
        self._task_analysis_hook_revoker = revoker

    def set_plugin_context_revoker(
        self, revoker: Optional[Callable[[str], int]]
    ) -> None:
        """注册/清除全局上下文存储后端撤销器（由 PluginContextRegistry 注册）。
        撤销器签名：revoker(plugin_name) -> 被撤销的后端数量。
        """
        self._plugin_context_revoker = revoker

    # ------------------------------------------------------------------
    # 登记
    # ------------------------------------------------------------------
    def register_tool(self, plugin_name: str, tool_name: str) -> None:
        """登记插件注册的单个工具。"""
        self._plugin_tools.setdefault(plugin_name, set()).add(tool_name)

    def register_tools(self, plugin_name: str, tool_names: List[str]) -> None:
        """登记插件注册的一批工具。"""
        if not tool_names:
            return
        self._plugin_tools.setdefault(plugin_name, set()).update(tool_names)

    def register_rule(self, plugin_name: str, rule_name: str) -> None:
        """登记插件注册的单个规则。"""
        self._plugin_rules.setdefault(plugin_name, set()).add(rule_name)

    def register_rules(self, plugin_name: str, rule_names: List[str]) -> None:
        """登记插件注册的一批规则。"""
        if not rule_names:
            return
        self._plugin_rules.setdefault(plugin_name, set()).update(rule_names)

    def register_platform(self, plugin_name: str, platform_name: str) -> None:
        """登记插件注册的单个平台。"""
        self._plugin_platforms.setdefault(plugin_name, set()).add(platform_name)

    def register_platforms(self, plugin_name: str, platform_names: List[str]) -> None:
        """登记插件注册的一批平台。"""
        if not platform_names:
            return
        self._plugin_platforms.setdefault(plugin_name, set()).update(platform_names)

    def register_timer_action(self, plugin_name: str, action_name: str) -> None:
        """登记插件注册的单个定时动作。"""
        self._plugin_timer_actions.setdefault(plugin_name, set()).add(action_name)

    def register_timer_actions(
        self, plugin_name: str, action_names: List[str]
    ) -> None:
        """登记插件注册的一批定时动作。"""
        if not action_names:
            return
        self._plugin_timer_actions.setdefault(plugin_name, set()).update(action_names)

    def register_audit_sink(self, plugin_name: str, sink_name: str) -> None:
        """登记插件注册的单个审计 sink。"""
        self._plugin_audit_sinks.setdefault(plugin_name, set()).add(sink_name)

    def register_audit_sinks(
        self, plugin_name: str, sink_names: List[str]
    ) -> None:
        """登记插件注册的一批审计 sink。"""
        if not sink_names:
            return
        self._plugin_audit_sinks.setdefault(plugin_name, set()).update(sink_names)

    def register_audit_event_type(
        self, plugin_name: str, event_type: str
    ) -> None:
        """登记插件注册的单个自定义审计事件类型。"""
        self._plugin_audit_event_types.setdefault(plugin_name, set()).add(event_type)

    def register_audit_event_types(
        self, plugin_name: str, event_types: List[str]
    ) -> None:
        """登记插件注册的一批自定义审计事件类型。"""
        if not event_types:
            return
        self._plugin_audit_event_types.setdefault(plugin_name, set()).update(
            event_types
        )

    def register_message_type(self, plugin_name: str, message_type: str) -> None:
        """登记插件注册的单个自定义消息类型。"""
        self._plugin_message_types.setdefault(plugin_name, set()).add(message_type)

    def register_message_types(
        self, plugin_name: str, message_types: List[str]
    ) -> None:
        """登记插件注册的一批自定义消息类型。"""
        if not message_types:
            return
        self._plugin_message_types.setdefault(plugin_name, set()).update(
            message_types
        )

    def register_message_renderers(
        self, plugin_name: str, renderer_ids: List[str]
    ) -> None:
        """登记插件注册的一批消息渲染器（message_renderers 扩展点）。"""
        if not renderer_ids:
            return
        self._plugin_message_renderers.setdefault(plugin_name, set()).update(
            renderer_ids
        )

    def register_agent_type(
        self,
        plugin_name: str,
        agent_type: str,
        entry_point: str = "",
        description: str = "",
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        """登记插件注册的单个 Agent 类型（含入口点与描述元数据）。

        参数:
            plugin_name: 来源插件名
            agent_type: Agent 类型名（创建 Agent 时 agent_type 使用）
            entry_point: 可执行入口（可执行文件/命令名）
            description: 类型描述
            args: 启动参数（拼在可执行入口之后）
            env: 子进程环境变量
        """
        self._plugin_agent_types.setdefault(plugin_name, {})[agent_type] = {
            "entry_point": entry_point,
            "description": description,
            "args": list(args or []),
            "env": dict(env or {}),
        }

    def register_agent_types(
        self, plugin_name: str, agent_types: List[Dict[str, str]]
    ) -> None:
        """登记插件注册的一批 Agent 类型。

        参数:
            plugin_name: 来源插件名
            agent_types: 类型声明列表，每项为含 name/entry_point/description 的字典
                （可选 args/env）
        """
        if not agent_types:
            return
        for entry in agent_types:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not name:
                continue
            raw_args = entry.get("args")
            raw_env = entry.get("env")
            self.register_agent_type(
                plugin_name,
                str(name),
                entry_point=str(entry.get("entry_point") or ""),
                description=str(entry.get("description") or ""),
                args=raw_args if isinstance(raw_args, list) else None,
                env=raw_env if isinstance(raw_env, dict) else None,
            )

    def register_gateway_route(
        self,
        plugin_name: str,
        path: str,
        method: str,
        handler: str = "",
    ) -> None:
        """登记插件注册的单个网关路由（含方法/路径/实现目录元数据）。

        参数:
            plugin_name: 来源插件名
            path: 路由路径
            method: HTTP 方法（大写）
            handler: 实现目录路径
        """
        method = (method or "GET").upper()
        key = f"{method} {path}"
        self._plugin_gateway_routes.setdefault(plugin_name, {})[key] = {
            "path": path,
            "method": method,
            "handler": handler,
        }

    def register_gateway_routes(
        self, plugin_name: str, routes: List[Dict[str, str]]
    ) -> None:
        """登记插件注册的一批网关路由。

        参数:
            plugin_name: 来源插件名
            routes: 路由声明列表，每项为含 path/method/handler 的字典
        """
        if not routes:
            return
        for entry in routes:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path")
            if not path:
                continue
            self.register_gateway_route(
                plugin_name,
                str(path),
                str(entry.get("method") or "GET"),
                handler=str(entry.get("handler") or ""),
            )

    def register_gateway_middleware(
        self,
        plugin_name: str,
        name: str,
        handler: str = "",
    ) -> None:
        """登记插件注册的单个网关中间件（含实现目录元数据）。

        参数:
            plugin_name: 来源插件名
            name: 中间件名
            handler: 实现目录路径
        """
        self._plugin_gateway_middleware.setdefault(plugin_name, {})[name] = {
            "handler": handler,
        }

    def register_gateway_middleware_list(
        self, plugin_name: str, middleware: List[Dict[str, str]]
    ) -> None:
        """登记插件注册的一批网关中间件。

        参数:
            plugin_name: 来源插件名
            middleware: 中间件声明列表，每项为含 name/handler 的字典
        """
        if not middleware:
            return
        for entry in middleware:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not name:
                continue
            self.register_gateway_middleware(
                plugin_name,
                str(name),
                handler=str(entry.get("handler") or ""),
            )

    def register_input_source(self, plugin_name: str, source_name: str) -> None:
        """登记插件注册的单个输入源。"""
        self._plugin_input_sources.setdefault(plugin_name, set()).add(source_name)

    def register_input_sources(
        self, plugin_name: str, source_names: List[str]
    ) -> None:
        """登记插件注册的一批输入源。"""
        if not source_names:
            return
        self._plugin_input_sources.setdefault(plugin_name, set()).update(source_names)

    def register_output_source(self, plugin_name: str, source_name: str) -> None:
        """登记插件注册的单个输出源。"""
        self._plugin_output_sources.setdefault(plugin_name, set()).add(source_name)

    def register_output_sources(
        self, plugin_name: str, source_names: List[str]
    ) -> None:
        """登记插件注册的一批输出源。"""
        if not source_names:
            return
        self._plugin_output_sources.setdefault(plugin_name, set()).update(source_names)

    def register_tool_call_parser(self, plugin_name: str, parser_name: str) -> None:
        """登记插件注册的单个工具调用解析器（tool_call_parsers 扩展点）。"""
        self._plugin_tool_call_parsers.setdefault(plugin_name, set()).add(parser_name)

    def register_tool_call_parsers(
        self, plugin_name: str, parser_names: List[str]
    ) -> None:
        """登记插件注册的一批工具调用解析器。"""
        if not parser_names:
            return
        self._plugin_tool_call_parsers.setdefault(plugin_name, set()).update(
            parser_names
        )

    def register_tool_result_renderer(
        self, plugin_name: str, renderer_name: str
    ) -> None:
        """登记插件注册的单个工具结果渲染器（tool_result_renderers 扩展点）。"""
        self._plugin_tool_result_renderers.setdefault(plugin_name, set()).add(
            renderer_name
        )

    def register_tool_result_renderers(
        self, plugin_name: str, renderer_names: List[str]
    ) -> None:
        """登记插件注册的一批工具结果渲染器。"""
        if not renderer_names:
            return
        self._plugin_tool_result_renderers.setdefault(plugin_name, set()).update(
            renderer_names
        )

    def register_prompt_segment(self, plugin_name: str, segment_id: str) -> None:
        """登记插件注册的单个 prompt 片段（prompt_segments 扩展点）。"""
        self._plugin_prompt_segments.setdefault(plugin_name, set()).add(segment_id)

    def register_prompt_segments(
        self, plugin_name: str, segment_ids: List[str]
    ) -> None:
        """登记插件注册的一批 prompt 片段。"""
        if not segment_ids:
            return
        self._plugin_prompt_segments.setdefault(plugin_name, set()).update(
            segment_ids
        )

    def register_context_compressor(
        self, plugin_name: str, compressor_id: str
    ) -> None:
        """登记插件注册的单个上下文压缩策略（context_compressors 扩展点）。"""
        self._plugin_context_compressors.setdefault(plugin_name, set()).add(
            compressor_id
        )

    def register_context_compressors(
        self, plugin_name: str, compressor_ids: List[str]
    ) -> None:
        """登记插件注册的一批上下文压缩策略。"""
        if not compressor_ids:
            return
        self._plugin_context_compressors.setdefault(plugin_name, set()).update(
            compressor_ids
        )

    def register_approval_policies(
        self, plugin_name: str, policy_ids: List[str]
    ) -> None:
        """登记插件注册的一批审批策略（approval_policies 扩展点）。"""
        if not policy_ids:
            return
        self._plugin_approval_policies.setdefault(plugin_name, set()).update(
            policy_ids
        )

    def register_session_stores(
        self, plugin_name: str, store_ids: List[str]
    ) -> None:
        """登记插件注册的一批会话存储后端（session_stores 扩展点）。"""
        if not store_ids:
            return
        self._plugin_session_stores.setdefault(plugin_name, set()).update(store_ids)
    def register_rule_selectors(
        self, plugin_name: str, selector_ids: List[str]
    ) -> None:
        """登记插件注册的一批规则选择器（rule_selectors 扩展点）。"""
        if not selector_ids:
            return
        self._plugin_rule_selectors.setdefault(plugin_name, set()).update(
            selector_ids
        )
    def register_tool_filters(
        self, plugin_name: str, filter_ids: List[str]
    ) -> None:
        """登记插件注册的一批工具过滤器（tool_filters 扩展点）。"""
        if not filter_ids:
            return
        self._plugin_tool_filters.setdefault(plugin_name, set()).update(filter_ids)
    def register_task_analysis_hooks(
        self, plugin_name: str, hook_ids: List[str]
    ) -> None:
        """登记插件注册的一批任务分析钩子（task_analysis_hooks 扩展点）。"""
        if not hook_ids:
            return
        self._plugin_task_analysis_hooks.setdefault(plugin_name, set()).update(
            hook_ids
        )
    def register_plugin_context(
        self, plugin_name: str, store_ids: List[str]
    ) -> None:
        """登记插件注册的一批上下文数据存储后端（plugin_context 扩展点）。"""
        if not store_ids:
            return
        self._plugin_context_stores.setdefault(plugin_name, set()).update(store_ids)

    # ------------------------------------------------------------------
    # 声明表驱动的统一登记（Issue #384）
    # ------------------------------------------------------------------
    def register_extension(
        self, plugin_name: str, registry_kind: str, names: List[str]
    ) -> None:
        """按声明表的登记类别统一登记插件资源。

        这是 ``register_tool`` / ``register_platform`` 等专用方法的通用入口，
        由 ``jarvis_utils/plugin_extensions.py`` 的 ``EXTENSIONS`` 声明表驱动，
        新增扩展点时无需再为本类添加登记逻辑。

        参数:
            plugin_name: 插件名
            registry_kind: 登记类别（见 ``_REGISTRY_STORAGE``，如 ``tools``）
            names: 资源名列表（如工具名 / 平台名）

        异常:
            ValueError: 登记类别未知（fail loud，避免静默丢弃登记导致资源泄漏）
        """
        attr = self._REGISTRY_STORAGE.get(registry_kind)
        if attr is None:
            raise ValueError(
                f"未知的插件扩展点登记类别: {registry_kind}；"
                f"已知类别: {sorted(self._REGISTRY_STORAGE)}"
            )
        if not names:
            return
        storage = getattr(self, attr)
        if isinstance(storage, dict):
            # 结构化登记（agent_types / gateway 等）：值由专用 register_* 写入，
            # 此处仅保证插件键存在，不覆盖已有条目。
            storage.setdefault(plugin_name, {})
        else:
            storage.setdefault(plugin_name, set()).update(names)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_plugin_tools(self, plugin_name: str) -> List[str]:
        """返回插件注册的工具名列表。"""
        return sorted(self._plugin_tools.get(plugin_name, set()))

    def get_plugin_rules(self, plugin_name: str) -> List[str]:
        """返回插件注册的规则名列表。"""
        return sorted(self._plugin_rules.get(plugin_name, set()))

    def get_plugin_platforms(self, plugin_name: str) -> List[str]:
        """返回插件注册的平台名列表。"""
        return sorted(self._plugin_platforms.get(plugin_name, set()))

    def get_plugin_timer_actions(self, plugin_name: str) -> List[str]:
        """返回插件注册的定时动作名列表。"""
        return sorted(self._plugin_timer_actions.get(plugin_name, set()))

    def get_plugin_audit_sinks(self, plugin_name: str) -> List[str]:
        """返回插件注册的审计 sink 名列表。"""
        return sorted(self._plugin_audit_sinks.get(plugin_name, set()))

    def get_plugin_audit_event_types(self, plugin_name: str) -> List[str]:
        """返回插件登记的自定义审计事件类型列表。"""
        return sorted(self._plugin_audit_event_types.get(plugin_name, set()))

    def get_plugin_message_types(self, plugin_name: str) -> List[str]:
        """返回插件登记的自定义消息类型列表。"""
        return sorted(self._plugin_message_types.get(plugin_name, set()))

    def get_plugin_agent_types(self, plugin_name: str) -> List[str]:
        """返回插件登记的 Agent 类型名列表。"""
        return sorted(self._plugin_agent_types.get(plugin_name, {}).keys())

    def get_plugin_agent_type_entry_point(
        self, plugin_name: str, agent_type: str
    ) -> str:
        """返回插件登记的 Agent 类型的可执行入口。"""
        return str(
            self._plugin_agent_types.get(plugin_name, {}).get(agent_type, {}).get(
                "entry_point", ""
            )
        )

    def get_plugin_agent_type_description(
        self, plugin_name: str, agent_type: str
    ) -> str:
        """返回插件登记的 Agent 类型的描述。"""
        return str(
            self._plugin_agent_types.get(plugin_name, {}).get(agent_type, {}).get(
                "description", ""
            )
        )

    def get_plugin_agent_type_args(
        self, plugin_name: str, agent_type: str
    ) -> List[str]:
        """返回插件登记的 Agent 类型的启动参数。"""
        raw = self._plugin_agent_types.get(plugin_name, {}).get(agent_type, {}).get(
            "args", []
        )
        return [str(a) for a in raw] if isinstance(raw, list) else []

    def get_plugin_agent_type_env(
        self, plugin_name: str, agent_type: str
    ) -> Dict[str, str]:
        """返回插件登记的 Agent 类型的环境变量。"""
        raw = self._plugin_agent_types.get(plugin_name, {}).get(agent_type, {}).get(
            "env", {}
        )
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

    def get_plugin_gateway_routes(self, plugin_name: str) -> List[str]:
        """返回插件登记的网关路由键列表（"METHOD path"）。"""
        return sorted(self._plugin_gateway_routes.get(plugin_name, {}).keys())

    def get_plugin_gateway_route(self, plugin_name: str, route_key: str) -> Dict[str, str]:
        """返回插件登记的单个网关路由元数据。"""
        return dict(
            self._plugin_gateway_routes.get(plugin_name, {}).get(route_key, {})
        )

    def get_plugin_gateway_middleware(self, plugin_name: str) -> List[str]:
        """返回插件登记的网关中间件名列表。"""
        return sorted(self._plugin_gateway_middleware.get(plugin_name, {}).keys())

    def get_plugin_gateway_middleware_handler(
        self, plugin_name: str, middleware_name: str
    ) -> str:
        """返回插件登记的网关中间件的实现目录。"""
        return str(
            self._plugin_gateway_middleware.get(plugin_name, {}).get(
                middleware_name, {}
            ).get("handler", "")
        )

    def get_plugin_input_sources(self, plugin_name: str) -> List[str]:
        """返回插件登记的输入源名列表。"""
        return sorted(self._plugin_input_sources.get(plugin_name, set()))

    def get_plugin_output_sources(self, plugin_name: str) -> List[str]:
        """返回插件登记的输出源名列表。"""
        return sorted(self._plugin_output_sources.get(plugin_name, set()))

    def get_plugin_tool_call_parsers(self, plugin_name: str) -> List[str]:
        """返回插件登记的工具调用解析器名列表（tool_call_parsers 扩展点）。"""
        return sorted(self._plugin_tool_call_parsers.get(plugin_name, set()))

    def get_plugin_tool_result_renderers(self, plugin_name: str) -> List[str]:
        """返回插件登记的工具结果渲染器名列表（tool_result_renderers 扩展点）。"""
        return sorted(self._plugin_tool_result_renderers.get(plugin_name, set()))

    def get_plugin_prompt_segments(self, plugin_name: str) -> List[str]:
        """返回插件登记的 prompt 片段 ID 列表（prompt_segments 扩展点）。"""
        return sorted(self._plugin_prompt_segments.get(plugin_name, set()))

    def get_plugin_context_compressors(self, plugin_name: str) -> List[str]:
        """返回插件登记的上下文压缩策略 ID 列表（context_compressors 扩展点）。"""
        return sorted(self._plugin_context_compressors.get(plugin_name, set()))

    def get_plugin_message_renderers(self, plugin_name: str) -> List[str]:
        """返回插件登记的消息渲染器 ID 列表（message_renderers 扩展点）。"""
        return sorted(self._plugin_message_renderers.get(plugin_name, set()))

    def get_plugin_approval_policies(self, plugin_name: str) -> List[str]:
        """返回插件登记的审批策略 ID 列表（approval_policies 扩展点）。"""
        return sorted(self._plugin_approval_policies.get(plugin_name, set()))

    def get_plugin_session_stores(self, plugin_name: str) -> List[str]:
        """返回插件登记的会话存储后端 ID 列表（session_stores 扩展点）。"""
        return sorted(self._plugin_session_stores.get(plugin_name, set()))
    def get_plugin_rule_selectors(self, plugin_name: str) -> List[str]:
        """返回插件登记的规则选择器 ID 列表（rule_selectors 扩展点）。"""
        return sorted(self._plugin_rule_selectors.get(plugin_name, set()))
    def get_plugin_tool_filters(self, plugin_name: str) -> List[str]:
        """返回插件登记的工具过滤器 ID 列表（tool_filters 扩展点）。"""
        return sorted(self._plugin_tool_filters.get(plugin_name, set()))
    def get_plugin_task_analysis_hooks(self, plugin_name: str) -> List[str]:
        """返回插件登记的任务分析钩子 ID 列表（task_analysis_hooks 扩展点）。"""
        return sorted(self._plugin_task_analysis_hooks.get(plugin_name, set()))
    def get_plugin_context_stores(self, plugin_name: str) -> List[str]:
        """返回插件登记的上下文存储后端 ID 列表（plugin_context 扩展点）。"""
        return sorted(self._plugin_context_stores.get(plugin_name, set()))

    def registered_plugins(self) -> List[str]:
        """返回已登记资源的插件名列表。"""
        return sorted(
            set(self._plugin_tools.keys())
            | set(self._plugin_rules.keys())
            | set(self._plugin_platforms.keys())
            | set(self._plugin_timer_actions.keys())
            | set(self._plugin_audit_sinks.keys())
            | set(self._plugin_audit_event_types.keys())
            | set(self._plugin_message_types.keys())
            | set(self._plugin_agent_types.keys())
            | set(self._plugin_gateway_routes.keys())
            | set(self._plugin_gateway_middleware.keys())
            | set(self._plugin_input_sources.keys())
            | set(self._plugin_output_sources.keys())
            | set(self._plugin_tool_call_parsers.keys())
            | set(self._plugin_tool_result_renderers.keys())
            | set(self._plugin_prompt_segments.keys())
            | set(self._plugin_context_compressors.keys())
            | set(self._plugin_message_renderers.keys())
            | set(self._plugin_approval_policies.keys())
            | set(self._plugin_session_stores.keys())
            | set(self._plugin_rule_selectors.keys())
            | set(self._plugin_tool_filters.keys())
            | set(self._plugin_task_analysis_hooks.keys())
            | set(self._plugin_context_stores.keys())
        )

    # ------------------------------------------------------------------
    # code_agent 适用性登记
    # ------------------------------------------------------------------
    def set_plugin_code_agent_tools(self, plugin_name: str, enabled: bool) -> None:
        """登记/清除插件是否应用于 code_agent。

        由插件 config 的 code_agent_tools 字段声明（加载插件配置时登记）。
        enabled 为 False 时移除登记，表示该插件不应用于 code_agent。
        """
        if enabled:
            self._plugin_code_agent_tools[plugin_name] = True
        else:
            self._plugin_code_agent_tools.pop(plugin_name, None)

    def get_code_agent_tool_plugins(self) -> List[str]:
        """返回声明了应用于 code_agent 的插件名列表。"""
        return sorted(
            name for name, enabled in self._plugin_code_agent_tools.items() if enabled
        )

    # ------------------------------------------------------------------
    # 撤销
    # ------------------------------------------------------------------
    def unregister_plugin(self, plugin_name: str) -> Dict[str, List[str]]:
        """撤销指定插件注册的全部资源，并返回被撤销的内容。

        返回:
            {"tools": [...], "rules": [...], "platforms": [...],
             "timer_actions": [...], "audit_sinks": [...],
             "audit_event_types": [...], "message_types": [...],
             "agent_types": [...]}：该插件登记的
            工具名、规则名、平台名、定时动作名、审计 sink 名、自定义审计事件
            类型、自定义消息类型与 Agent 类型。调用方需据此实际执行卸载（从
            ToolRegistry / RulesManager / PlatformRegistry / TimerActionRegistry /
            AuditSinkRegistry / MessageTypeRegistry / AgentTypeRegistry 移除）。
        """
        tools = list(self._plugin_tools.pop(plugin_name, set()))
        rules = list(self._plugin_rules.pop(plugin_name, set()))
        platforms = list(self._plugin_platforms.pop(plugin_name, set()))
        timer_actions = list(self._plugin_timer_actions.pop(plugin_name, set()))
        audit_sinks = list(self._plugin_audit_sinks.pop(plugin_name, set()))
        audit_event_types = list(
            self._plugin_audit_event_types.pop(plugin_name, set())
        )
        message_types = list(self._plugin_message_types.pop(plugin_name, set()))
        agent_types = list(self._plugin_agent_types.pop(plugin_name, {}).keys())
        gateway_routes = list(self._plugin_gateway_routes.pop(plugin_name, {}).keys())
        gateway_middleware = list(
            self._plugin_gateway_middleware.pop(plugin_name, {}).keys()
        )
        input_sources = list(self._plugin_input_sources.pop(plugin_name, set()))
        output_sources = list(self._plugin_output_sources.pop(plugin_name, set()))
        tool_call_parsers = list(
            self._plugin_tool_call_parsers.pop(plugin_name, set())
        )
        tool_result_renderers = list(
            self._plugin_tool_result_renderers.pop(plugin_name, set())
        )
        prompt_segments = list(self._plugin_prompt_segments.pop(plugin_name, set()))
        context_compressors = list(
            self._plugin_context_compressors.pop(plugin_name, set())
        )
        message_renderers = list(
            self._plugin_message_renderers.pop(plugin_name, set())
        )
        approval_policies = list(
            self._plugin_approval_policies.pop(plugin_name, set())
        )
        session_stores = list(self._plugin_session_stores.pop(plugin_name, set()))
        rule_selectors = list(
            self._plugin_rule_selectors.pop(plugin_name, set())
        )
        tool_filters = list(self._plugin_tool_filters.pop(plugin_name, set()))
        task_analysis_hooks = list(
            self._plugin_task_analysis_hooks.pop(plugin_name, set())
        )
        plugin_context = list(self._plugin_context_stores.pop(plugin_name, set()))
        return {
            "tools": tools,
            "rules": rules,
            "platforms": platforms,
            "timer_actions": timer_actions,
            "audit_sinks": audit_sinks,
            "audit_event_types": audit_event_types,
            "message_types": message_types,
            "agent_types": agent_types,
            "gateway_routes": gateway_routes,
            "gateway_middleware": gateway_middleware,
            "input_sources": input_sources,
            "output_sources": output_sources,
            "tool_call_parsers": tool_call_parsers,
            "tool_result_renderers": tool_result_renderers,
            "prompt_segments": prompt_segments,
            "context_compressors": context_compressors,
            "message_renderers": message_renderers,
            "approval_policies": approval_policies,
            "session_stores": session_stores,
            "rule_selectors": rule_selectors,
            "tool_filters": tool_filters,
            "task_analysis_hooks": task_analysis_hooks,
            "plugin_context": plugin_context,
        }

    def clear_tools(self, plugin_name: str) -> None:
        """仅清理指定插件的工具登记（不影响规则登记）。"""
        self._plugin_tools.pop(plugin_name, None)

    def clear_rules(self, plugin_name: str) -> None:
        """仅清理指定插件的规则登记（不影响工具登记）。"""
        self._plugin_rules.pop(plugin_name, None)

    def clear_platforms(self, plugin_name: str) -> None:
        """仅清理指定插件的平台登记（不影响工具/规则登记）。"""
        self._plugin_platforms.pop(plugin_name, None)

    def clear_timer_actions(self, plugin_name: str) -> None:
        """仅清理指定插件的定时动作登记（不影响工具/规则/平台登记）。"""
        self._plugin_timer_actions.pop(plugin_name, None)

    def clear_audit_sinks(self, plugin_name: str) -> None:
        """仅清理指定插件的审计 sink 登记（不影响其它登记）。"""
        self._plugin_audit_sinks.pop(plugin_name, None)

    def clear_audit_event_types(self, plugin_name: str) -> None:
        """仅清理指定插件的自定义审计事件类型登记（不影响其它登记）。"""
        self._plugin_audit_event_types.pop(plugin_name, None)

    def clear_message_types(self, plugin_name: str) -> None:
        """仅清理指定插件的自定义消息类型登记（不影响其它登记）。"""
        self._plugin_message_types.pop(plugin_name, None)

    def clear_message_renderers(self, plugin_name: str) -> None:
        """仅清理指定插件的消息渲染器登记（不影响其它登记）。"""
        self._plugin_message_renderers.pop(plugin_name, None)

    def clear_approval_policies(self, plugin_name: str) -> None:
        """仅清理指定插件的审批策略登记（不影响其它登记）。"""
        self._plugin_approval_policies.pop(plugin_name, None)

    def clear_session_stores(self, plugin_name: str) -> None:
        """仅清理指定插件的会话存储后端登记（不影响其它登记）。"""
        self._plugin_session_stores.pop(plugin_name, None)
    def clear_rule_selectors(self, plugin_name: str) -> None:
        """仅清理指定插件的规则选择器登记（不影响其它登记）。"""
        self._plugin_rule_selectors.pop(plugin_name, None)
    def clear_tool_filters(self, plugin_name: str) -> None:
        """仅清理指定插件的工具过滤器登记（不影响其它登记）。"""
        self._plugin_tool_filters.pop(plugin_name, None)
    def clear_task_analysis_hooks(self, plugin_name: str) -> None:
        """仅清理指定插件的任务分析钩子登记（不影响其它登记）。"""
        self._plugin_task_analysis_hooks.pop(plugin_name, None)
    def clear_plugin_context(self, plugin_name: str) -> None:
        """仅清理指定插件的上下文存储后端登记（不影响其它登记）。"""
        self._plugin_context_stores.pop(plugin_name, None)

    def clear_agent_types(self, plugin_name: str) -> None:
        """仅清理指定插件的 Agent 类型登记（不影响其它登记）。"""
        self._plugin_agent_types.pop(plugin_name, None)

    def clear_gateway_routes(self, plugin_name: str) -> None:
        """仅清理指定插件的网关路由登记（不影响其它登记）。"""
        self._plugin_gateway_routes.pop(plugin_name, None)

    def clear_gateway_middleware(self, plugin_name: str) -> None:
        """仅清理指定插件的网关中间件登记（不影响其它登记）。"""
        self._plugin_gateway_middleware.pop(plugin_name, None)

    def clear_input_sources(self, plugin_name: str) -> None:
        """仅清理指定插件的输入源登记（不影响其它登记）。"""
        self._plugin_input_sources.pop(plugin_name, None)

    def clear_output_sources(self, plugin_name: str) -> None:
        """仅清理指定插件的输出源登记（不影响其它登记）。"""
        self._plugin_output_sources.pop(plugin_name, None)

    def clear_tool_call_parsers(self, plugin_name: str) -> None:
        """仅清理指定插件的工具调用解析器登记（不影响其它登记）。"""
        self._plugin_tool_call_parsers.pop(plugin_name, None)

    def clear_tool_result_renderers(self, plugin_name: str) -> None:
        """仅清理指定插件的工具结果渲染器登记（不影响其它登记）。"""
        self._plugin_tool_result_renderers.pop(plugin_name, None)

    def clear_prompt_segments(self, plugin_name: str) -> None:
        """仅清理指定插件的 prompt 片段登记（不影响其它登记）。"""
        self._plugin_prompt_segments.pop(plugin_name, None)

    def clear_context_compressors(self, plugin_name: str) -> None:
        """仅清理指定插件的上下文压缩策略登记（不影响其它登记）。"""
        self._plugin_context_compressors.pop(plugin_name, None)

    def revoke_plugin(self, plugin_name: str) -> Dict[str, int]:
        """撤销指定插件注册的全部资源并实际执行卸载。

        通过已注册的全局撤销器（ToolRegistry / RulesManager / PlatformRegistry
        / TimerActionRegistry / AuditSinkRegistry / MessageTypeRegistry /
        AgentTypeRegistry / GatewayExtensionRegistry / ToolCallParserRegistry
        实例）实际移除该插件注册的资源，并清理登记。

        撤销流程由 ``jarvis_utils/plugin_extensions.py`` 的 ``EXTENSIONS``
        声明表驱动（Issue #384）：遍历声明表中每个带 ``registry`` 的扩展点，
        取出其登记的资源名，调用对应撤销器（``revoker``），再清理登记。
        新增扩展点无需修改本方法。

        返回:
            字典，键名与既有契约保持一致：
            ``tools`` / ``rules`` / ``platforms`` / ``timer_actions`` /
            ``audit_sinks`` / ``audit_event_types`` / ``message_types`` /
            ``agent_types`` / ``gateway_routes`` / ``gateway_middleware`` /
            ``input_sources`` / ``output_sources`` / ``tool_call_parsers`` /
            ``tool_result_renderers`` / ``prompt_segments`` /
            ``context_compressors`` / ``message_renderers`` /
            ``approval_policies`` / ``session_stores``，
            值为被撤销（或清理）的数量。
        """
        from jarvis.jarvis_utils.plugin_extensions import EXTENSIONS

        result: Dict[str, int] = {}

        for ext in EXTENSIONS:
            kind = ext.registry
            if kind is None:
                continue
            result_key = self._REVOKE_RESULT_KEY.get(kind, kind)

            # 取出该登记类别下本插件登记的条目（用于判断是否有内容需要撤销）
            storage = getattr(self, self._REGISTRY_STORAGE[kind], None)
            entries = list((storage or {}).get(plugin_name, {}) or [])

            revoked = 0
            revoker = (
                getattr(self, self._REVOKER_STORAGE[ext.revoker], None)
                if ext.revoker
                else None
            )
            if entries and revoker is not None:
                try:
                    revoked = int(revoker(plugin_name))
                except Exception:
                    revoked = 0

            # 撤销器未注册的扩展点（如 io_sources，由调用方显式撤销）返回 0，
            # 与既有契约一致；实际清理数量由调用方（uninstall_plugin）自行统计。
            effective = revoked

            # 无撤销器的扩展点（input_sources / output_sources 由调用方显式撤销），
            # 沿用旧实现语义：按登记条目数计为已清理数量。
            # 注意：仅这两个类别适用；其余类别无撤销器时一律返回 0。
            if revoker is None and kind in ("input_sources", "output_sources"):
                effective = len(entries)

            if kind == "audit":
                # 审计扩展点同时登记 sink 与自定义事件类型，撤销器一次撤销两者，
                # 返回值落在 audit_sinks，audit_event_types 保持既有契约（0）。
                result["audit_sinks"] = effective
                result["audit_event_types"] = 0
            elif kind == "gateway":
                # 网关扩展点同时登记路由与中间件，撤销器一次撤销两者，
                # 返回值落在 gateway_routes，gateway_middleware 保持既有契约（0）。
                result["gateway_routes"] = effective
                result["gateway_middleware"] = 0
            else:
                result[result_key] = effective

        # 清理登记（撤销器内部也会清理，这里兜底）
        self.unregister_plugin(plugin_name)

        # 补齐未出现在声明表 registry 中的历史键，保证返回契约完整
        for key in (
            "tools",
            "rules",
            "platforms",
            "timer_actions",
            "audit_sinks",
            "audit_event_types",
            "message_types",
            "agent_types",
            "gateway_routes",
            "gateway_middleware",
            "input_sources",
            "output_sources",
            "tool_call_parsers",
            "tool_result_renderers",
            "prompt_segments",
            "context_compressors",
            "message_renderers",
            "approval_policies",
            "session_stores",
            "rule_selectors",
            "tool_filters",
            "task_analysis_hooks",
            "plugin_context",
        ):
            result.setdefault(key, 0)
        return result

    def has_plugin(self, plugin_name: str) -> bool:
        """判断插件是否已登记资源。"""
        return (
            plugin_name in self._plugin_tools
            or plugin_name in self._plugin_rules
            or plugin_name in self._plugin_platforms
            or plugin_name in self._plugin_timer_actions
            or plugin_name in self._plugin_audit_sinks
            or plugin_name in self._plugin_audit_event_types
            or plugin_name in self._plugin_message_types
            or plugin_name in self._plugin_agent_types
            or plugin_name in self._plugin_gateway_routes
            or plugin_name in self._plugin_gateway_middleware
            or plugin_name in self._plugin_input_sources
            or plugin_name in self._plugin_output_sources
            or plugin_name in self._plugin_tool_call_parsers
            or plugin_name in self._plugin_tool_result_renderers
            or plugin_name in self._plugin_prompt_segments
            or plugin_name in self._plugin_context_compressors
            or plugin_name in self._plugin_message_renderers
            or plugin_name in self._plugin_approval_policies
            or plugin_name in self._plugin_session_stores
            or plugin_name in self._plugin_rule_selectors
            or plugin_name in self._plugin_tool_filters
            or plugin_name in self._plugin_task_analysis_hooks
            or plugin_name in self._plugin_context_stores
        )

    def clear(self) -> None:
        """清空全部登记与撤销器（主要用于测试隔离）。"""
        self._plugin_tools.clear()
        self._plugin_rules.clear()
        self._plugin_code_agent_tools.clear()
        self._plugin_platforms.clear()
        self._plugin_timer_actions.clear()
        self._plugin_audit_sinks.clear()
        self._plugin_audit_event_types.clear()
        self._plugin_message_types.clear()
        self._plugin_agent_types.clear()
        self._plugin_gateway_routes.clear()
        self._plugin_gateway_middleware.clear()
        self._plugin_input_sources.clear()
        self._plugin_output_sources.clear()
        self._plugin_tool_call_parsers.clear()
        self._plugin_tool_result_renderers.clear()
        self._plugin_prompt_segments.clear()
        self._plugin_context_compressors.clear()
        self._plugin_message_renderers.clear()
        self._plugin_approval_policies.clear()
        self._plugin_session_stores.clear()
        self._plugin_rule_selectors.clear()
        self._plugin_tool_filters.clear()
        self._plugin_task_analysis_hooks.clear()
        self._plugin_context_stores.clear()
        self._tool_revoker = None
        self._rules_revoker = None
        self._platform_revoker = None
        self._timer_action_revoker = None
        self._audit_revoker = None
        self._message_type_revoker = None
        self._agent_type_revoker = None
        self._gateway_revoker = None
        self._tool_call_parser_revoker = None
        self._tool_result_renderer_revoker = None
        self._prompt_segment_revoker = None
        self._context_compressor_revoker = None
        self._message_renderer_revoker = None
        self._approval_policy_revoker = None
        self._session_store_revoker = None
        self._rule_selector_revoker = None
        self._tool_filter_revoker = None
        self._task_analysis_hook_revoker = None
        self._plugin_context_revoker = None


__all__ = ["PluginRegistry"]
