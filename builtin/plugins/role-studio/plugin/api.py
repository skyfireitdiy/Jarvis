# -*- coding: utf-8 -*-
"""角色工坊插件私有功能层（运行在 gateway，供前端代理调用；不暴露给 Agent）。

本模块不声明在 tool_load_dirs，因此不会被 ToolRegistry 加载，Agent 看不到、调不到；
gateway 通过插件功能代理端点（POST /api/plugins/{node_id}/function-call）动态加载并调用。

约定：
- 每个功能是纯函数，返回 dict：{"success": bool, "data": ... / "message": ... / "error": ...}。
- 模块末尾定义 PUBLIC_FUNCTIONS 白名单，gateway 只允许调用白名单内函数。

角色数据通过 plugin_context 持久化（命名空间 role-studio，key 为 ``role:<id>``）；
工作流数据同样存 plugin_context（key 为 ``workflow:<id>``）。角色/工作流的读取与
应用逻辑在 ``jarvis.jarvis_agent.role_profiles``（Agent 进程侧共用，避免两处实现漂移）。
"""
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

PLUGIN_NAME = "role-studio"
ROLE_KEY_PREFIX = "role:"
WORKFLOW_KEY_PREFIX = "workflow:"
_ROLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

# ---------------------------------------------------------------------------
# 数据读写（plugin_context）
# ---------------------------------------------------------------------------


def _get_data(key: str) -> Any:
    from jarvis.jarvis_agent.plugin_context import get_plugin_data

    return get_plugin_data(PLUGIN_NAME, key)


def _set_data(key: str, value: Any) -> bool:
    from jarvis.jarvis_agent.plugin_context import set_plugin_data

    return set_plugin_data(PLUGIN_NAME, key, value)


def _delete_data(key: str) -> bool:
    from jarvis.jarvis_agent.plugin_context import delete_plugin_data

    return delete_plugin_data(PLUGIN_NAME, key)


def _list_keys() -> List[str]:
    from jarvis.jarvis_agent.plugin_context import list_plugin_data_keys

    return list_plugin_data_keys(PLUGIN_NAME)


def _validate_id(value: str, what: str = "id") -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return f"{what} 不能为空"
    if not _ROLE_ID_RE.match(text):
        return f"{what} 非法: {value!r}（仅允许字母数字及 _ . -）"
    return None


def _as_str_list(value: Any) -> List[str]:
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


def _normalize_filter(block: Any) -> Dict[str, List[str]]:
    if not isinstance(block, dict):
        return {"allow": [], "deny": []}
    return {
        "allow": _as_str_list(block.get("allow")),
        "deny": _as_str_list(block.get("deny")),
    }


def _normalize_role(payload: Dict[str, Any], role_id: str) -> Dict[str, Any]:
    return {
        "id": role_id,
        "name": str(payload.get("name") or role_id).strip(),
        "description": str(payload.get("description") or "").strip(),
        "system_prompt": str(payload.get("system_prompt") or ""),
        "tools": _normalize_filter(payload.get("tools")),
        "rules": _normalize_filter(payload.get("rules")),
    }


def _list_by_prefix(prefix: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    try:
        keys = _list_keys()
    except Exception:
        return items
    for key in keys:
        if not key.startswith(prefix):
            continue
        item_id = key[len(prefix):]
        try:
            data = _get_data(key)
        except Exception:
            continue
        if isinstance(data, dict):
            item = dict(data)
            item.setdefault("id", item_id)
            items.append(item)
    items.sort(key=lambda x: str(x.get("id", "")))
    return items


# ---------------------------------------------------------------------------
# 角色 CRUD
# ---------------------------------------------------------------------------


def _default_role() -> Dict[str, Any]:
    """内置默认角色（始终存在、不可删除，等价于默认 Agent 配置）。"""
    from jarvis.jarvis_agent.role_profiles import build_default_role

    return build_default_role()


def _is_default_role(role_id: str) -> bool:
    from jarvis.jarvis_agent.role_profiles import DEFAULT_ROLE_ID

    return str(role_id or "").strip() == DEFAULT_ROLE_ID


def list_roles() -> Dict[str, Any]:
    """列出全部角色（始终包含内置默认角色）。"""
    roles = _list_by_prefix(ROLE_KEY_PREFIX)
    for role in roles:
        if _is_default_role(str(role.get("id", ""))):
            role["builtin"] = True
            break
    else:
        roles.append(_default_role())
    return {"success": True, "data": {"roles": roles}}


def get_role(role_id: str = "") -> Dict[str, Any]:
    """读取单个角色。"""
    err = _validate_id(role_id, "角色 id")
    if err:
        return {"success": False, "error": err}
    data = _get_data(f"{ROLE_KEY_PREFIX}{role_id}")
    if not isinstance(data, dict):
        if _is_default_role(role_id):
            return {"success": True, "data": {"role": _default_role()}}
        return {"success": False, "error": f"角色不存在: {role_id}"}
    role = dict(data)
    role.setdefault("id", role_id)
    if _is_default_role(role_id):
        role["builtin"] = True
    return {"success": True, "data": {"role": role}}


def save_role(role: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Dict[str, Any]:
    """新增或更新角色（按 id upsert）。

    参数:
        role: 角色字典（id/name/description/system_prompt/tools/rules）
    """
    payload: Dict[str, Any] = dict(role or {})
    payload.update({k: v for k, v in kwargs.items() if v is not None})
    role_id = str(payload.get("id") or "").strip()
    err = _validate_id(role_id, "角色 id")
    if err:
        return {"success": False, "error": err}
    normalized = _normalize_role(payload, role_id)
    ok = _set_data(f"{ROLE_KEY_PREFIX}{role_id}", normalized)
    if not ok:
        return {"success": False, "error": "角色保存失败"}
    return {"success": True, "data": {"role": normalized}}


def delete_role(role_id: str = "") -> Dict[str, Any]:
    """删除角色（内置默认角色不可删除）。"""
    err = _validate_id(role_id, "角色 id")
    if err:
        return {"success": False, "error": err}
    if _is_default_role(role_id):
        return {"success": False, "error": "内置默认角色不可删除"}
    if not isinstance(_get_data(f"{ROLE_KEY_PREFIX}{role_id}"), dict):
        return {"success": False, "error": f"角色不存在: {role_id}"}
    ok = _delete_data(f"{ROLE_KEY_PREFIX}{role_id}")
    if not ok:
        return {"success": False, "error": "角色删除失败"}
    return {"success": True, "data": {"deleted": role_id}}


# ---------------------------------------------------------------------------
# 从角色创建 Agent
# ---------------------------------------------------------------------------


def create_agent_from_role(
    role_id: str = "",
    working_dir: str = ".",
    agent_type: str = "agent",
    name: str = "",
    task: str = "",
    llm_group: str = "",
    tool_group: str = "",
    node_id: str = "",
    quick_mode: bool = False,
    no_interaction_mode: bool = False,
    user_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """从角色创建 Agent（经网关 POST /api/agents，透传 additional_args={"role": id}）。

    参数:
        role_id: 角色 id（必填）
        working_dir: 工作目录
        agent_type: Agent 类型（agent=jvs / code_agent=jca）
        name: Agent 名称（缺省用角色名）
        task: 初始任务（可选）
        llm_group/tool_group: 模型组/工具组（可选）
        node_id: 目标节点（可选）
        quick_mode/no_interaction_mode: 透传开关
        user_info: 调用者的认证信息（gateway 在插件函数声明该参数时自动注入），
            用于把新 Agent 的 owner_id 设为当前登录用户，使其拥有权限管理与无损重生能力
    """
    err = _validate_id(role_id, "角色 id")
    if err:
        return {"success": False, "error": err}
    role = _get_data(f"{ROLE_KEY_PREFIX}{role_id}")
    if not isinstance(role, dict):
        if not _is_default_role(role_id):
            return {"success": False, "error": f"角色不存在: {role_id}"}
        role = _default_role()
    if agent_type not in ("agent", "code_agent"):
        return {"success": False, "error": f"不支持的 agent_type: {agent_type}"}
    if not working_dir:
        return {"success": False, "error": "working_dir 不能为空"}
    agent_name = str(name or role.get("name") or role_id).strip()
    additional_args: Dict[str, Any] = {"role": role_id}
    owner_id = None
    if isinstance(user_info, dict):
        owner_id = str(user_info.get("user_id") or "").strip() or None
    try:
        from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool

        gw = GatewayManagerTool()
        result = gw._create_agent(
            agent_type=agent_type,
            working_dir=working_dir,
            name=agent_name,
            llm_group=llm_group or None,
            tool_group=tool_group or None,
            task=task or None,
            additional_args=additional_args,
            quick_mode=bool(quick_mode),
            no_interaction_mode=bool(no_interaction_mode),
            node_id=node_id or None,
            owner_id=owner_id,
        )
    except Exception as e:  # pylint: disable=broad-except
        return {"success": False, "error": f"创建 Agent 失败: {e}"}
    if not result.get("success"):
        return {
            "success": False,
            "error": str(result.get("stderr") or "创建 Agent 失败"),
        }
    try:
        agent_info = json.loads(result.get("stdout") or "{}")
    except (json.JSONDecodeError, TypeError):
        agent_info = {}
    return {
        "success": True,
        "data": {
            "agent": agent_info,
            "role_id": role_id,
            "additional_args": additional_args,
        },
    }


# ---------------------------------------------------------------------------
# 工作流（角色编排）CRUD + 生成编排文件
# ---------------------------------------------------------------------------


def _normalize_workflow(payload: Dict[str, Any], wf_id: str) -> Dict[str, Any]:
    stages: List[Dict[str, Any]] = []
    raw_stages = payload.get("stages")
    if isinstance(raw_stages, list):
        for i, st in enumerate(raw_stages):
            if not isinstance(st, dict):
                continue
            stage_name = str(st.get("stage") or st.get("name") or f"s{i + 1}").strip()
            if not stage_name:
                continue
            item: Dict[str, Any] = {
                "stage": stage_name,
                "role": str(st.get("role") or "").strip(),
                "task": str(st.get("task") or ""),
                "depends_on": _as_str_list(st.get("depends_on")),
                "output": str(st.get("output") or "").strip(),
            }
            when_expr = str(st.get("when") or "").strip()
            if when_expr:
                item["when"] = when_expr
            if st.get("working_dir"):
                item["working_dir"] = str(st.get("working_dir")).strip()
            stages.append(item)
    loops = _normalize_loops(payload.get("loops"))
    wf: Dict[str, Any] = {
        "id": wf_id,
        "name": str(payload.get("name") or wf_id).strip(),
        "description": str(payload.get("description") or "").strip(),
        "spec": str(payload.get("spec") or ""),
        "working_dir": str(payload.get("working_dir") or ".").strip() or ".",
        "stages": stages,
        "default_on_error": str(payload.get("default_on_error") or "abort").strip()
        or "abort",
    }
    if loops:
        wf["loops"] = loops
    return wf


def _normalize_loops(raw_loops: Any) -> List[Dict[str, Any]]:
    """规整工作流 loop 定义：{loop, body[], until, max_iterations, on_error?}。"""
    loops: List[Dict[str, Any]] = []
    if not isinstance(raw_loops, list):
        return loops
    for i, lp in enumerate(raw_loops):
        if not isinstance(lp, dict):
            continue
        name = str(lp.get("loop") or lp.get("name") or f"loop{i + 1}").strip()
        if not name:
            continue
        item: Dict[str, Any] = {
            "loop": name,
            "body": _as_str_list(lp.get("body")),
            "until": str(lp.get("until") or "").strip(),
        }
        raw_max = lp.get("max_iterations", 5)
        try:
            max_iter = int(raw_max)
        except (TypeError, ValueError):
            max_iter = 0
        # 非法值原样保留（0/非整数），由 _validate_workflow_loops 报错
        item["max_iterations"] = max_iter
        on_error = str(lp.get("on_error") or "").strip()
        if on_error:
            item["on_error"] = on_error
        loops.append(item)
    return loops


def list_workflows() -> Dict[str, Any]:
    """列出全部工作流。"""
    return {
        "success": True,
        "data": {"workflows": _list_by_prefix(WORKFLOW_KEY_PREFIX)},
    }


def get_workflow(workflow_id: str = "") -> Dict[str, Any]:
    """读取单个工作流。"""
    err = _validate_id(workflow_id, "工作流 id")
    if err:
        return {"success": False, "error": err}
    data = _get_data(f"{WORKFLOW_KEY_PREFIX}{workflow_id}")
    if not isinstance(data, dict):
        return {"success": False, "error": f"工作流不存在: {workflow_id}"}
    wf = dict(data)
    wf.setdefault("id", workflow_id)
    return {"success": True, "data": {"workflow": wf}}


def _validate_workflow_deps(stages: List[Dict[str, Any]]) -> Optional[str]:
    """校验阶段依赖：不得引用不存在的阶段、不得依赖自身、不得成环。"""
    names = [str(st.get("stage") or "") for st in stages]
    name_set = set(names)
    if len(name_set) != len(names):
        return "阶段名重复"
    deps_map: Dict[str, List[str]] = {}
    for st in stages:
        stage_name = str(st.get("stage") or "")
        deps = [str(d) for d in (st.get("depends_on") or [])]
        for d in deps:
            if d not in name_set:
                return f"阶段 '{stage_name}' 依赖了不存在的阶段 '{d}'"
            if d == stage_name:
                return f"阶段 '{stage_name}' 不能依赖自身"
        deps_map[stage_name] = deps
    # 环检测（DFS 三色标记）
    state: Dict[str, int] = {}

    def _has_cycle(node: str) -> bool:
        state[node] = 1
        for dep in deps_map.get(node, []):
            if state.get(dep) == 1:
                return True
            if state.get(dep) is None and _has_cycle(dep):
                return True
        state[node] = 2
        return False

    for name in names:
        if state.get(name) is None and _has_cycle(name):
            return "阶段依赖存在环"
    return None


def _validate_workflow_loops(
    stages: List[Dict[str, Any]], loops: List[Dict[str, Any]]
) -> Optional[str]:
    """校验 loop 定义：名唯一且不与阶段冲突；body 非空且引用存在的阶段；
    until 非空；max_iterations 为正整数；body 内 stage 不得依赖 body 外 stage
    （整段重跑语义不清）；同一 stage 不得属于多个 loop。"""
    stage_names = [str(st.get("stage") or "") for st in stages]
    stage_set = set(stage_names)
    dep_map = {
        str(st.get("stage") or ""): [str(d) for d in (st.get("depends_on") or [])]
        for st in stages
    }
    loop_names: set = set()
    stage_owner: Dict[str, str] = {}
    for lp in loops:
        name = str(lp.get("loop") or "")
        if not name:
            return "loop 名不能为空"
        if name in loop_names:
            return f"loop 名重复: {name}"
        if name in stage_set:
            return f"loop 名与阶段名冲突: {name}"
        loop_names.add(name)
        body = [str(b) for b in (lp.get("body") or [])]
        if not body:
            return f"loop '{name}' 的 body 不能为空"
        for b in body:
            if b not in stage_set:
                return f"loop '{name}' 的 body 引用了不存在的阶段 '{b}'"
            if b in stage_owner and stage_owner[b] != name:
                return f"阶段 '{b}' 同时属于多个 loop（'{stage_owner[b]}' 与 '{name}'）"
            stage_owner[b] = name
        if not str(lp.get("until") or "").strip():
            return f"loop '{name}' 缺少 until 退出条件"
        max_iter = lp.get("max_iterations")
        if not isinstance(max_iter, int) or max_iter < 1:
            return f"loop '{name}' 的 max_iterations 须为正整数"
        body_set = set(body)
        for b in body:
            for d in dep_map.get(b, []):
                if d not in body_set:
                    return (
                        f"loop '{name}' 的 body 阶段 '{b}' 依赖了 body 外的阶段 '{d}'"
                        "（循环体整段重跑，不允许依赖外部阶段）"
                    )
    return None


def save_workflow(workflow: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Dict[str, Any]:
    """新增或更新工作流（按 id upsert）。"""
    payload: Dict[str, Any] = dict(workflow or {})
    payload.update({k: v for k, v in kwargs.items() if v is not None})
    wf_id = str(payload.get("id") or "").strip()
    err = _validate_id(wf_id, "工作流 id")
    if err:
        return {"success": False, "error": err}
    normalized = _normalize_workflow(payload, wf_id)
    dep_err = _validate_workflow_deps(normalized["stages"])
    if dep_err:
        return {"success": False, "error": dep_err}
    loop_err = _validate_workflow_loops(normalized["stages"], normalized.get("loops") or [])
    if loop_err:
        return {"success": False, "error": loop_err}
    ok = _set_data(f"{WORKFLOW_KEY_PREFIX}{wf_id}", normalized)
    if not ok:
        return {"success": False, "error": "工作流保存失败"}
    return {"success": True, "data": {"workflow": normalized}}


def delete_workflow(workflow_id: str = "") -> Dict[str, Any]:
    """删除工作流。"""
    err = _validate_id(workflow_id, "工作流 id")
    if err:
        return {"success": False, "error": err}
    if not isinstance(_get_data(f"{WORKFLOW_KEY_PREFIX}{workflow_id}"), dict):
        return {"success": False, "error": f"工作流不存在: {workflow_id}"}
    ok = _delete_data(f"{WORKFLOW_KEY_PREFIX}{workflow_id}")
    if not ok:
        return {"success": False, "error": "工作流删除失败"}
    return {"success": True, "data": {"deleted": workflow_id}}


def _workflow_to_orchestration(wf: Dict[str, Any]) -> Dict[str, Any]:
    """把工作流转换为编排结构（agents + flow，与 pipeline_runner 同构）。"""
    stages = wf.get("stages") or []
    agents: List[Dict[str, Any]] = []
    flow: List[Dict[str, Any]] = []
    seen_agents: set = set()
    for st in stages:
        stage_name = str(st.get("stage") or "").strip()
        role_id = str(st.get("role") or "").strip()
        if not stage_name:
            continue
        agent_name = f"{stage_name}__{role_id or 'default'}"
        if agent_name not in seen_agents:
            seen_agents.add(agent_name)
            agent_def: Dict[str, Any] = {
                "name": agent_name,
                "working_dir": str(wf.get("working_dir") or "."),
                "task": str(st.get("task") or ""),
            }
            if role_id:
                agent_def["role"] = role_id
            agents.append(agent_def)
        flow_item: Dict[str, Any] = {
            "stage": stage_name,
            "agent": agent_name,
        }
        depends_on = st.get("depends_on") or []
        if isinstance(depends_on, str):
            depends_on = [depends_on] if depends_on else []
        if depends_on:
            flow_item["depends_on"] = list(depends_on)
        if st.get("output"):
            flow_item["output"] = str(st.get("output"))
        if st.get("when"):
            flow_item["when"] = str(st.get("when"))
        flow.append(flow_item)
    # loop 定义转换为 pipeline_runner 的 flow loop 项（body 引用已声明的 stage）
    for lp in wf.get("loops") or []:
        if not isinstance(lp, dict):
            continue
        loop_name = str(lp.get("loop") or "").strip()
        body = _as_str_list(lp.get("body"))
        until = str(lp.get("until") or "").strip()
        if not loop_name or not body or not until:
            continue
        loop_item: Dict[str, Any] = {
            "loop": loop_name,
            "body": body,
            "until": until,
            "max_iterations": int(lp.get("max_iterations") or 5),
        }
        if lp.get("on_error"):
            loop_item["on_error"] = str(lp.get("on_error"))
        flow.append(loop_item)
    return {
        "agents": agents,
        "flow": flow,
        "spec": str(wf.get("spec") or ""),
        "default_on_error": str(wf.get("default_on_error") or "abort"),
    }


def export_workflow(workflow_id: str = "", output_file: str = "") -> Dict[str, Any]:
    """把工作流导出为编排 YAML 文件（供 pipeline_runner 运行）。

    参数:
        workflow_id: 工作流 id
        output_file: 输出文件路径（缺省写到 <data_dir>/role_studio_workflows/<id>.yaml）
    """
    err = _validate_id(workflow_id, "工作流 id")
    if err:
        return {"success": False, "error": err}
    wf = _get_data(f"{WORKFLOW_KEY_PREFIX}{workflow_id}")
    if not isinstance(wf, dict):
        return {"success": False, "error": f"工作流不存在: {workflow_id}"}
    orch = _workflow_to_orchestration(wf)
    if not orch["agents"] or not orch["flow"]:
        return {"success": False, "error": "工作流没有可导出的阶段"}
    if not output_file:
        from jarvis.jarvis_utils.config import get_data_dir

        out_dir = Path(get_data_dir()) / "role_studio_workflows"
        out_dir.mkdir(parents=True, exist_ok=True)
        output_file = str(out_dir / f"{workflow_id}.yaml")
    try:
        import yaml

        content = yaml.safe_dump(orch, allow_unicode=True, sort_keys=False)
        Path(output_file).parent.mkdir(parents=True, exist_ok=True)
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(content)
    except Exception as e:  # pylint: disable=broad-except
        return {"success": False, "error": f"导出失败: {e}"}
    return {
        "success": True,
        "data": {
            "file": os.path.abspath(output_file),
            "orchestration": orch,
            # 编排 YAML 文本：前端运行工作流时随请求内联传给 /api/run-orchestration，
            # 无需在目标节点落盘编排文件（工作流数据仍保存在 master 的 plugin_context）。
            "content": content,
        },
    }


def run_workflow(
    workflow_id: str = "",
    working_dir: str = "",
    approve: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """运行工作流：导出编排文件后调用 pipeline_runner 执行（阻塞至 DAG 完成）。

    注意：gateway 的 function-call 在 asyncio.to_thread 中执行，不会阻塞事件循环；
    但同步等待整个 DAG 完成可能耗时较长，前端也可改用 /api/run-orchestration。
    """
    exported = export_workflow(workflow_id=workflow_id)
    if not exported.get("success"):
        return exported
    orch_file = exported["data"]["file"]
    wf = _get_data(f"{WORKFLOW_KEY_PREFIX}{workflow_id}") or {}
    wd = working_dir or str(wf.get("working_dir") or ".")
    try:
        from jarvis.jarvis_tools.pipeline_runner import PipelineRunnerTool

        result = PipelineRunnerTool().execute(
            {
                "orchestration_file": orch_file,
                "working_dir": wd,
                "approve": bool(approve),
                "dry_run": bool(dry_run),
            }
        )
    except Exception as e:  # pylint: disable=broad-except
        return {"success": False, "error": f"运行工作流失败: {e}"}
    return {
        "success": bool(result.get("success", True)) if isinstance(result, dict) else True,
        "data": {
            "orchestration_file": orch_file,
            "result": result,
        },
    }


def get_available_tools() -> Dict[str, Any]:
    """获取当前可用工具名列表（供前端角色编辑时勾选）。"""
    try:
        from jarvis.jarvis_tools.registry import ToolRegistry

        registry = ToolRegistry()
        names = sorted(registry.tools.keys())
        return {"success": True, "data": {"tools": names}}
    except Exception as e:  # pylint: disable=broad-except
        return {"success": False, "error": f"获取工具列表失败: {e}"}


def get_available_rules() -> Dict[str, Any]:
    """获取当前可用规则名列表（供前端角色编辑时勾选）。"""
    try:
        from jarvis.jarvis_agent.rules_manager import RulesManager

        manager = RulesManager(os.getcwd())
        available = manager.get_all_available_rule_names()
        names: List[str] = []
        for group in available.values():
            if isinstance(group, list):
                for name in group:
                    text = str(name)
                    if text and text not in names:
                        names.append(text)
        return {"success": True, "data": {"rules": sorted(names)}}
    except Exception as e:  # pylint: disable=broad-except
        return {"success": False, "error": f"获取规则列表失败: {e}"}


# gateway 只允许调用白名单内的功能（防任意函数被调用）
PUBLIC_FUNCTIONS: list[str] = [
    "list_roles",
    "get_role",
    "save_role",
    "delete_role",
    "create_agent_from_role",
    "list_workflows",
    "get_workflow",
    "save_workflow",
    "delete_workflow",
    "export_workflow",
    "run_workflow",
    "get_available_tools",
    "get_available_rules",
]
