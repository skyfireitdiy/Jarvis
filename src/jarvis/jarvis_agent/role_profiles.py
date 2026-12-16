# -*- coding: utf-8 -*-
"""角色档案（role profile）读取与应用。

「角色工坊」插件（``builtin/plugins/role-studio``）负责角色的可视化增删改查，
角色数据通过 ``plugin_context`` 持久化在插件命名空间下。本模块提供**只读**
的角色读取能力，以及把角色应用到 Agent 的通用逻辑，供 jvs / jca 的
``--role <id>`` 参数使用。

角色数据结构（存在 plugin_context 的 ``role:<id>`` key 下）::

    {
        "id": "reviewer",
        "name": "代码审查员",
        "description": "...",
        "system_prompt": "你是...",
        "tools": {"allow": [...], "deny": [...]},
        "rules": {"allow": [...], "deny": [...]},
    }

语义：
- ``tools.allow`` 非空时，只保留这些工具（交集）；``tools.deny`` 从中剔除。
- ``rules.allow`` 非空时，只加载这些规则；``rules.deny`` 从中剔除。
- ``system_prompt`` 非空时覆盖 Agent 默认 system_prompt。

本模块不依赖插件目录（agent 进程无法保证插件代码可 import），只通过
``jarvis_agent.plugin_context`` 读取数据，因此 jvs / jca 均可直接使用。
"""
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
import re
# 角色工坊插件在 plugin_context 中的命名空间（与插件目录名一致）
ROLE_STUDIO_PLUGIN = "role-studio"
# 角色 key 前缀：role:<id>
_ROLE_KEY_PREFIX = "role:"
# 角色 id 允许的字符（与插件 api.py 校验保持一致）
_ROLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# 内置默认角色 id：始终存在、不可删除，等价于「不指定角色」的默认 Agent 配置
DEFAULT_ROLE_ID = "default"


def build_default_role() -> Dict[str, Any]:
    """构造内置默认角色（无任何过滤，即默认 Agent 配置）。"""
    return {
        "id": DEFAULT_ROLE_ID,
        "name": "默认角色",
        "description": "内置默认角色（不可删除）：使用默认 Agent 配置，不做任何过滤",
        "system_prompt": "",
        "tools": {"allow": [], "deny": []},
        "rules": {"allow": [], "deny": []},
        "builtin": True,
    }
def validate_role_id(role_id: str) -> Optional[str]:
    """校验角色 id；合法返回 None，非法返回错误信息。"""
    rid = str(role_id or "").strip()
    if not rid:
        return "角色 id 不能为空"
    if not _ROLE_ID_RE.match(rid):
        return f"角色 id 非法: {role_id!r}（仅允许字母数字及 _ . -）"
    return None
def _role_key(role_id: str) -> str:
    return f"{_ROLE_KEY_PREFIX}{role_id}"
def load_role(role_id: str) -> Optional[Dict[str, Any]]:
    """按 id 读取角色；不存在或非法时返回 None。"""
    rid = str(role_id or "").strip()
    if validate_role_id(rid) is not None:
        return None
    try:
        from jarvis.jarvis_agent.plugin_context import get_plugin_data
        data = get_plugin_data(ROLE_STUDIO_PLUGIN, _role_key(rid))
    except Exception:
        data = None
    if not isinstance(data, dict):
        return build_default_role() if rid == DEFAULT_ROLE_ID else None
    role = dict(data)
    role.setdefault("id", rid)
    if rid == DEFAULT_ROLE_ID:
        role["builtin"] = True
    return role
def list_roles() -> List[Dict[str, Any]]:
    """列出全部角色（按 id 排序）。"""
    try:
        from jarvis.jarvis_agent.plugin_context import list_plugin_data_keys
        from jarvis.jarvis_agent.plugin_context import get_plugin_data
        keys = list_plugin_data_keys(ROLE_STUDIO_PLUGIN)
    except Exception:
        return []
    roles: List[Dict[str, Any]] = []
    for key in keys:
        if not key.startswith(_ROLE_KEY_PREFIX):
            continue
        rid = key[len(_ROLE_KEY_PREFIX):]
        try:
            data = get_plugin_data(ROLE_STUDIO_PLUGIN, key)
        except Exception:
            continue
        if isinstance(data, dict):
            role = dict(data)
            role.setdefault("id", rid)
            roles.append(role)
    if not any(str(r.get("id", "")) == DEFAULT_ROLE_ID for r in roles):
        roles.append(build_default_role())
    for role in roles:
        if str(role.get("id", "")) == DEFAULT_ROLE_ID:
            role["builtin"] = True
    roles.sort(key=lambda r: str(r.get("id", "")))
    return roles
def _as_str_list(value: Any) -> List[str]:
    """把任意值规整为去空白的字符串列表。"""
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        return []
    out: List[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out
def _filter_block(block: Any) -> Dict[str, List[str]]:
    """规整 {allow: [...], deny: [...]} 结构。"""
    if not isinstance(block, dict):
        return {"allow": [], "deny": []}
    return {
        "allow": _as_str_list(block.get("allow")),
        "deny": _as_str_list(block.get("deny")),
    }
def get_role_system_prompt(role: Optional[Dict[str, Any]]) -> Optional[str]:
    """取角色的 system_prompt（空则返回 None）。"""
    if not isinstance(role, dict):
        return None
    prompt = str(role.get("system_prompt") or "").strip()
    return prompt or None
def get_role_tool_filter(role: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    """取角色的工具白黑名单。"""
    if not isinstance(role, dict):
        return {"allow": [], "deny": []}
    return _filter_block(role.get("tools"))
def get_role_rule_filter(role: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    """取角色的规则白黑名单。"""
    if not isinstance(role, dict):
        return {"allow": [], "deny": []}
    return _filter_block(role.get("rules"))
def filter_tool_names(
    all_names: List[str], tool_filter: Dict[str, List[str]]
) -> List[str]:
    """按白黑名单过滤工具名列表。

    - allow 非空：只保留 allow 中的（保持 all_names 顺序）；
    - deny：从结果中剔除。
    """
    allow = set(tool_filter.get("allow") or [])
    deny = set(tool_filter.get("deny") or [])
    result: List[str] = []
    for name in all_names:
        if allow and name not in allow:
            continue
        if name in deny:
            continue
        result.append(name)
    return result
def filter_rule_names(
    rule_names: List[str], rule_filter: Dict[str, List[str]]
) -> List[str]:
    """按白黑名单过滤规则名列表（语义同 filter_tool_names）。"""
    return filter_tool_names(rule_names, rule_filter)
def apply_system_prompt_to_agent(agent: Any, system_prompt: Optional[str]) -> bool:
    """用显式 system_prompt 覆盖 Agent 默认值（空则不改动）。返回是否生效。"""
    prompt = str(system_prompt or "").strip()
    if not prompt:
        return False
    agent.system_prompt = prompt
    try:
        agent._setup_system_prompt()
    except Exception:
        pass
    return True


def apply_tool_filter_to_agent(
    agent: Any, tool_filter: Optional[Dict[str, List[str]]]
) -> bool:
    """把显式工具白黑名单应用到 Agent（空过滤不改动）。返回是否生效。"""
    if not isinstance(tool_filter, dict):
        return False
    block = _filter_block(tool_filter)
    if not block["allow"] and not block["deny"]:
        return False
    _apply_tool_filter_to_agent(agent, block)
    return True


def apply_rule_filter_to_agent(
    agent: Any, rule_filter: Optional[Dict[str, List[str]]]
) -> bool:
    """把显式规则白黑名单应用到 Agent（空过滤不改动）。返回是否生效。"""
    if not isinstance(rule_filter, dict):
        return False
    block = _filter_block(rule_filter)
    if not block["allow"] and not block["deny"]:
        return False
    _apply_rule_filter_to_agent(agent, block)
    return True


def apply_explicit_overrides_to_agent(
    agent: Any,
    system_prompt: Optional[str] = None,
    tool_filter: Optional[Dict[str, List[str]]] = None,
    rule_filter: Optional[Dict[str, List[str]]] = None,
) -> None:
    """应用显式传入的 system_prompt / 工具过滤 / 规则过滤（优先级高于角色档案）。"""
    apply_system_prompt_to_agent(agent, system_prompt)
    apply_tool_filter_to_agent(agent, tool_filter)
    apply_rule_filter_to_agent(agent, rule_filter)


def apply_role_to_agent(agent: Any, role_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """把角色应用到已初始化的 Agent 上。

    必须在 Agent 初始化**之后**调用（工具注册表与规则管理器已就绪）：
    1. 覆盖 system_prompt 并重建系统提示词；
    2. 按 tools 白黑名单裁剪 ToolRegistry 的工具；
    3. 按 rules 白黑名单裁剪已加载规则（加载 allow 中未加载的，卸载 deny 中的）。

    返回角色字典；角色不存在时返回 None（不改动 Agent）。
    """
    if not role_id:
        return None
    role = load_role(role_id)
    if role is None:
        return None
    # 1) system_prompt
    apply_system_prompt_to_agent(agent, get_role_system_prompt(role))
    # 2) 工具白黑名单
    apply_tool_filter_to_agent(agent, get_role_tool_filter(role))
    # 3) 规则白黑名单
    apply_rule_filter_to_agent(agent, get_role_rule_filter(role))
    return role
def _get_tool_registry(agent: Any) -> Any:
    """取 Agent 的 ToolRegistry（无则返回 None）。

    按鸭子类型识别（有 ``tools`` 与 ``_all_tools`` 属性），避免强依赖
    ToolRegistry 具体类型，便于测试替身与扩展。
    """
    for handler in getattr(agent, "output_handler", None) or []:
        if hasattr(handler, "tools") and hasattr(handler, "_all_tools"):
            return handler
    return None
def _apply_tool_filter_to_agent(agent: Any, tool_filter: Dict[str, List[str]]) -> None:
    """把工具白黑名单应用到 Agent 的 ToolRegistry。"""
    registry = _get_tool_registry(agent)
    if registry is None:
        return
    all_tools = getattr(registry, "_all_tools", None) or registry.tools
    all_names = list(all_tools.keys())
    kept = filter_tool_names(all_names, tool_filter)
    # 必选工具始终保留（与 ToolRegistry 语义一致）
    for required in getattr(registry, "_required_tools", []) or []:
        if required in all_names and required not in kept:
            kept.append(required)
    registry.tools = {
        name: all_tools[name] for name in kept if name in all_tools
    }
    try:
        agent.use_tools = kept
    except Exception:
        pass
def _apply_rule_filter_to_agent(agent: Any, rule_filter: Dict[str, List[str]]) -> None:
    """把规则白黑名单应用到 Agent 的 RulesManager。"""
    rules_manager = getattr(agent, "rules_manager", None)
    if rules_manager is None:
        return
    loaded = list(getattr(rules_manager, "loaded_rules", set()) or set())
    allow = rule_filter.get("allow") or []
    deny = rule_filter.get("deny") or []
    # 需要卸载的：deny 中的 + allow 非空时不在 allow 中的
    allow_set = set(allow)
    for name in loaded:
        if name in deny or (allow_set and name not in allow_set):
            try:
                rules_manager.unload_rule(name)
            except Exception:
                pass
    # 需要加载的：allow 中尚未加载的
    for name in allow:
        if name in deny:
            continue
        if name not in getattr(rules_manager, "loaded_rules", set()):
            try:
                rules_manager.load_rule(name)
            except Exception:
                pass
    try:
        merged = rules_manager.get_loaded_rules_content()
        agent.loaded_rules = merged
        agent.loaded_rule_names = set(getattr(rules_manager, "loaded_rules", set()))
    except Exception:
        pass
__all__ = [
    "ROLE_STUDIO_PLUGIN",
    "DEFAULT_ROLE_ID",
    "build_default_role",
    "validate_role_id",
    "load_role",
    "list_roles",
    "get_role_system_prompt",
    "get_role_tool_filter",
    "get_role_rule_filter",
    "filter_tool_names",
    "filter_rule_names",
    "apply_system_prompt_to_agent",
    "apply_tool_filter_to_agent",
    "apply_rule_filter_to_agent",
    "apply_explicit_overrides_to_agent",
    "apply_role_to_agent",
]
