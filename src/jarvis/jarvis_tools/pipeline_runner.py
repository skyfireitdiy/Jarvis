# -*- coding: utf-8 -*-
"""pipeline_runner 工具：内置多 Agent 编排执行引擎（通用基础设施）。

把编排文件（含 `agents` 定义与可选 `flow` 顺序）解析后，按 `flow` 声明的
阶段构建 DAG（有向无环图），用常驻 `jvs` Agent 并行调度各阶段，通过
`status_file` 同步等待每个阶段完成、校验产物落盘、把上阶段产物路径传入
下阶段，实现"规划 → 生成 → 验证 → 门禁"这类多 Agent 流水线的自动编排。

设计取向（详见 docs/design/ai-dark-factory-orchestration-engine.md）：
- **只协调不执行**（sw-controller 模式）：本工具不写码、不测试，只负责按
  依赖关系调度与产物传递，具体阶段/产物/门禁由使用方的编排文件声明。
- **通用性**：不依赖任何插件业务。任何插件/用户都能用它定义自己的多 Agent
  流水线，黑灯工厂只是使用者之一。
- **DAG 编排**：`flow` 支持 `depends_on`/`input`(多输入)/`when`(条件)/
  `on_error`(失败策略)/`retry`(重试)，并行度 `max_workers` 默认 4。
- **复用现有机制**：阶段 Agent 统一为常驻 `jvs` Agent（无仓库文件锁，可并行），
  通过 `send_to_agent(wait=true, status_file=...)` 同步等待完成。
- **保持人工审批关口**：`gate: true` 的阶段完成后停住，默认 `approve=false`，
  必须人工确认才放行（不完全无人值守）。

编排文件 `flow` 为可选字段；无 `flow` 时本工具报错提示（此时应由
`@OrganizeAgents` 负责只创建 agent，行为不变）。
"""

import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from pathlib import Path
from typing import Any
from typing import Dict
from typing import List
from typing import Optional

from jarvis.jarvis_tools.gateway_manager import GatewayManagerTool
from jarvis.jarvis_tools.orchestration_loader import load_orchestration
from jarvis.jarvis_tools.orchestration_loader import load_orchestration_from_content
from jarvis.jarvis_tools.pipeline_events import emit_remote
from jarvis.jarvis_tools.pipeline_events import get_event_bus
from jarvis.jarvis_tools.pipeline_events import should_emit_remote
from jarvis.jarvis_utils.output import PrettyOutput

# 状态文件轮询间隔（秒）
_POLL_INTERVAL = 2.0
# 单阶段默认超时（秒）：30 分钟
_DEFAULT_STAGE_TIMEOUT = 30 * 60
# 工作产物目录名（相对 working_dir，收进 .jarvis 隐藏目录统一管理）
_ARTIFACT_DIR = ".jarvis/artifacts"
# 默认并行度
_DEFAULT_MAX_WORKERS = 4


class PipelineRunnerTool:
    """内置多 Agent 编排执行引擎。

    读取编排文件（agents + flow），把 flow 解析为 DAG，用常驻 jvs Agent 并行
    调度各阶段，poll status_file 等待完成，传递产物，门禁停住。
    """

    name = "pipeline_runner"
    description = (
        "内置多 Agent 编排执行引擎：读取编排文件（YAML 或 .flow Python DSL，"
        "含 agents + flow），按 flow 声明的"
        "依赖关系构建 DAG，用常驻 jvs Agent 并行驱动各阶段，同步等待每个阶段完成、"
        "校验产物落盘、把上阶段产物路径传入下阶段，实现多 Agent 流水线的自动编排。"
        "支持并行（max_workers 默认 4）、多输入（input 列表）、条件（when）、失败"
        "策略（on_error: abort/continue/skip_dependents）、重试（retry）。门禁阶段"
        "（gate: true）完成后停住，默认 approve=false，需人工审批确认才放行。"
        "注意：有 flow 的编排不支持跨节点，agent 定义中的 node_id/proxy_node 会被"
        "拒绝（阶段间需共享文件系统）；如需跨节点创建 Agent 请用 @OrganizeAgents。"
        ".flow DSL 还支持运行时循环原语 loop(name, body, until, max_iterations)："
        "body 为已声明 stage 名组成的子图，整段重跑直到 until 满足或达上限；until "
        "可用白名单函数 file(path)（读 work_dir 内产物正文）与 contains(text, substr)。"
        "【解决什么问题】并发编排——把规划→生成→验证→门禁这类多阶段工作并行调度，"
        "阶段间自动传产物、按依赖推进，人不盯也能跑完。"
        "【与人交互方式】可交互：进度实时推送到前端可视化（阶段状态、产物、日志），"
        "门禁阶段停住等人在界面上点「放行/拒绝/重试」，适合需要人中途把关的流水线。"
        "【何时用】多阶段、有门禁、要产物传递、要条件分支或循环的流水线。"
        "【何时改用别的】单个独立子任务 → sub_agent；"
        "一堆平铺任务要后台静默批量跑、不需要前端可视化 → orchestrator。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "orchestration_file": {
                "type": "string",
                "description": "编排文件路径（.yaml/.yml 或 .flow，含 agents 定义与可选 flow 顺序）",
            },
            "orchestration_content": {
                "type": "string",
                "description": (
                    "内联编排内容（YAML 字符串），与 orchestration_file 二选一；"
                    "提供时无需在目标节点落盘编排文件。"
                ),
            },
            "orchestration_name": {
                "type": "string",
                "description": (
                    "内联编排的名称（可选），用于生成 pipeline_id 与事件中的 "
                    "orchestration_file 展示名（默认 inline）"
                ),
            },
            "working_dir": {
                "type": "string",
                "description": "工作目录（默认当前目录），产物 .jarvis/artifacts/ 在其中创建",
            },
            "approve": {
                "type": "boolean",
                "description": "门禁阶段是否已获人工审批（默认 false，需人工确认）",
            },
            "max_workers": {
                "type": "integer",
                "description": "并行度上限（默认 4），限制同时执行的阶段 Agent 数",
            },
            "dry_run": {
                "type": "boolean",
                "description": (
                    "仅预演编排计划（默认 false）：解析+校验+拓扑排序，输出将要"
                    "执行的 DAG（阶段/依赖/并行批次/产物/门禁/条件/重试/失败策略），"
                    "不创建 Agent、不派发任务。用于校验动态生成的编排文件。"
                ),
            },
        },
        "required": [],
    }
    # 说明：orchestration_file 与 orchestration_content 二选一（运行时校验）

    def execute(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """按编排文件 flow 驱动多 Agent 流水线（DAG 调度）。"""
        args = args or {}
        orchestration_file = str(args.get("orchestration_file") or "").strip()
        orchestration_content = args.get("orchestration_content")
        if isinstance(orchestration_content, str):
            orchestration_content = orchestration_content.strip()
        else:
            orchestration_content = ""
        orchestration_name = str(args.get("orchestration_name") or "").strip()
        working_dir = str(args.get("working_dir") or "").strip() or "."
        approve = bool(args.get("approve", False))
        dry_run = bool(args.get("dry_run", False))
        max_workers = int(
            args.get("max_workers", _DEFAULT_MAX_WORKERS) or _DEFAULT_MAX_WORKERS
        )

        # 1. 校验参数：orchestration_file（路径）与 orchestration_content（内联内容）二选一
        if not orchestration_file and not orchestration_content:
            return self._error(
                "缺少必填参数 orchestration_file（编排 YAML 路径）或 "
                "orchestration_content（内联编排内容）"
            )

        orch_path: Optional[Path] = None
        if not orchestration_content:
            orch_path = Path(orchestration_file)
            if not orch_path.exists() or not orch_path.is_file():
                return self._error(f"编排文件不存在: {orchestration_file}")

        work_dir = Path(working_dir).resolve()
        if not work_dir.is_dir():
            return self._error(f"工作目录不存在: {working_dir}")

        if max_workers < 1:
            max_workers = 1

        # 2. 读取编排（统一加载器：路径按后缀分发 YAML / Python DSL；内联内容按 YAML 解析）
        try:
            if orchestration_content:
                orch = load_orchestration_from_content(orchestration_content)
            else:
                orch = load_orchestration(orch_path)
        except Exception as e:  # pylint: disable=broad-except
            return self._error(f"编排文件解析失败: {e}")

        agents = orch.get("agents") or []
        flow = orch.get("flow") or []
        if not agents:
            return self._error("编排文件缺少 agents 定义")
        if not flow:
            return self._error(
                "编排文件缺少 flow 字段（阶段顺序）。无 flow 时请用 @OrganizeAgents "
                "只创建 agent，本工具仅驱动带 flow 的流水线。"
            )

        agents_by_name = {a.get("name"): a for a in agents if a.get("name")}

        # 有 flow 的编排不支持跨节点：阶段间产物路径与 status_file 均基于 work_dir，
        # 跨节点无法共享文件系统。agent 定义中的 node_id/proxy_node 会被静默忽略，
        # 这里显式报错而非静默吞掉，避免用户误以为编排真的跨节点执行了。
        for _agent in agents:
            if _agent.get("node_id") or _agent.get("proxy_node"):
                return self._error(
                    "有 flow 的编排不支持跨节点：agent 定义中的 node_id/proxy_node "
                    "会被忽略，因阶段间需共享文件系统（产物与状态文件均基于 work_dir）。"
                    "如需跨节点创建 Agent，请使用 @OrganizeAgents（无 flow 编排）。"
                )

        default_on_error = str(orch.get("default_on_error") or "abort").strip()

        # 3. 初始化产物目录（按 pipeline_id 隔离，避免多条流水线同目录冲突）
        # 内联内容无文件路径：用 orchestration_name（默认 inline）作为 pipeline_id 的 stem
        pipeline_id = self._make_pipeline_id(
            orchestration_file or (orchestration_name or "inline")
        )
        if dry_run:
            # dry-run 仅预演不落盘，用公共目录展示即可
            artifact_dir = work_dir / _ARTIFACT_DIR
        else:
            artifact_dir = work_dir / _ARTIFACT_DIR / pipeline_id
        try:
            artifact_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # pylint: disable=broad-except
            return self._error(f"无法创建产物目录 {artifact_dir}: {e}")

        # 4. 构建 DAG（解析 + 校验 + 环检测）
        dag_build = self._build_dag(flow, agents_by_name, default_on_error)
        if not dag_build["success"]:
            return self._error(dag_build["error"])
        nodes = dag_build["nodes"]

        # 读取编排文件顶层 spec 字段作为各阶段背景（可选；没有则不注入）
        inline_spec = orch.get("spec")
        spec_summary = (
            str(inline_spec).strip()
            if isinstance(inline_spec, str) and str(inline_spec).strip()
            else ""
        )

        # 4.5 dry-run：仅预演编排计划，不创建 Agent、不派发任务
        if dry_run:
            return self._dry_run_plan(
                nodes=nodes,
                agents_by_name=agents_by_name,
                default_on_error=default_on_error,
                max_workers=max_workers,
                approve=approve,
                artifact_dir=artifact_dir,
            )

        # 4.6 广播起始事件（供前端可视化），pipeline_id 已在第 3 步生成
        # 内联内容无文件路径：orchestration_file 用 "<inline>:<name>" 展示
        orch_display = (
            str(orch_path)
            if orch_path is not None
            else f"<inline>:{orchestration_name or 'inline'}"
        )
        self._emit(
            pipeline_id,
            "pipeline_start",
            orchestration_file=orch_display,
            working_dir=str(work_dir),
            max_workers=max_workers,
            approve=approve,
            default_on_error=default_on_error,
            nodes=[self._node_event_payload(n) for n in nodes],
        )

        # 5. 惰性创建常驻 jvs Agent：不在调度前全量创建，改为阶段即将执行时
        #    才创建该阶段的 Agent（见 _ensure_agent / _schedule）。
        #    agent_map 运行时增量填充：{stage: agent_id} 在 stage 首次执行前写入。
        agent_map: Dict[str, str] = {}

        # 6. 调度执行（并行 DAG）
        return self._schedule(
            nodes=nodes,
            agent_map=agent_map,
            agents_by_name=agents_by_name,
            work_dir=work_dir,
            artifact_dir=artifact_dir,
            spec_summary=spec_summary,
            approve=approve,
            max_workers=max_workers,
            pipeline_id=pipeline_id,
        )

    # ------------------------------------------------------------------
    # 进度事件（供前端可视化，纯副作用，不影响执行语义）
    # ------------------------------------------------------------------
    def _emit(self, pipeline_id: str, event_type: str, **fields: Any) -> None:
        """向全局事件总线写入一条流水线进度事件。

        纯副作用：任何异常都被吞掉，绝不影响流水线执行。

        pipeline_runner 可能运行在 web_gateway 进程内（如前端「运行流水线」），
        也可能运行在 Agent 进程内（如用户对话 Agent 调用本工具）。前端连的是
        master 网关，因此事件必须能到达 master 进程的事件泵：
        - master 网关进程内（本地泵已激活）：只写本地总线即可；
        - child 网关进程内：除写本地总线外，还通过 HTTP 上报到 master 网关
          （child 本地泵广播不到前端）；
        - Agent 进程（本地泵未激活）：同样上报 master。
        是否上报由 pipeline_events.should_emit_remote() 统一判断。
        """
        try:
            event: Dict[str, Any] = {"pipeline_id": pipeline_id, "type": event_type}
            event.update(fields)
            get_event_bus().emit(event)
            if should_emit_remote():
                emit_remote(event)
        except Exception:  # pylint: disable=broad-except
            pass

    @staticmethod
    def _node_event_payload(n: Dict[str, Any]) -> Dict[str, Any]:
        """把 DAG 节点转为事件负载（含 loop 复合节点字段，供前端可视化）。"""
        payload: Dict[str, Any] = {
            "stage": n["stage"],
            "agent": n["agent"],
            "depends_on": list(n["depends_on"]),
            "input": list(n["input"]),
            "output": n["output"],
            "gate": n["gate"],
            "when": n["when"],
            "retry": n["retry"],
            "on_error": n["on_error"],
        }
        if n.get("kind") == "loop":
            payload["kind"] = "loop"
            payload["until"] = n.get("until", "")
            payload["max_iterations"] = n.get("max_iterations", 0)
            payload["body_stages"] = [
                b["stage"] for b in n.get("body_stages", [])
            ]
        return payload

    def _emit_approval(
        self,
        pipeline_id: str,
        action: str,
        approver: str = "",
        note: str = "",
        gate_stage: str = "",
        approval_path: str = "",
    ) -> None:
        """广播一条门禁人工审批事件（pipeline_approval）。

        纯副作用（同 _emit）：任何异常都被吞掉，绝不影响流水线执行。
        事件字段：pipeline_id / type=pipeline_approval / action / approver /
        note / gate_stage / approval_path / ts（时间戳）。
        action 取值：pending（门禁停住等待审批）、approve、reject、retry。
        """
        self._emit(
            pipeline_id,
            "pipeline_approval",
            action=action,
            approver=str(approver or ""),
            note=str(note or ""),
            gate_stage=str(gate_stage or ""),
            approval_path=str(approval_path or ""),
            ts=time.time(),
        )

    def record_approval(
        self,
        pipeline_id: str,
        action: str,
        approver: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """记录一条门禁人工审批决定并广播审批事件（供前端/API 调用）。

        门禁停住后，人工对 gate 阶段做出放行(approve)/拒绝(reject)/重试(retry)
        决定。本方法只负责**记录决定并广播审计事件**（谁、何时、动作、备注），
        不直接驱动流水线续跑——放行/重试由调用方以 approve=true 重跑流水线完成，
        拒绝则流水线终止。纯记录与事件广播，幂等、无副作用、不抛异常。

        参数:
            pipeline_id: 目标流水线 ID（gate_blocked 事件中的 pipeline_id）。
            action: 审批动作，须为 APPROVAL_ACTIONS 之一。
            approver: 审批人（display_name/username/user_id，可为空）。
            note: 审批备注（可为空）。

        返回:
            {"success": True, "data": {...}} 或 {"success": False, "error": str}
        """
        try:
            from jarvis.jarvis_tools.pipeline_events import APPROVAL_ACTIONS

            action = str(action or "").strip().lower()
            if action not in APPROVAL_ACTIONS:
                return {
                    "success": False,
                    "error": (
                        f"无效审批动作 '{action}'，须为 {', '.join(APPROVAL_ACTIONS)}"
                    ),
                }
            if not str(pipeline_id or "").strip():
                return {"success": False, "error": "缺少必填参数 pipeline_id"}
            self._emit_approval(
                pipeline_id,
                action=action,
                approver=approver,
                note=note,
            )
            return {
                "success": True,
                "data": {
                    "pipeline_id": str(pipeline_id).strip(),
                    "action": action,
                    "approver": str(approver or ""),
                    "note": str(note or ""),
                    "ts": time.time(),
                },
            }
        except Exception as e:  # pylint: disable=broad-except
            return {"success": False, "error": f"记录审批失败: {e}"}

    @staticmethod
    def _make_pipeline_id(orchestration_file: str) -> str:
        """生成稳定唯一的 pipeline_id：<编排文件名>-<时间戳>-<短随机>。"""
        stem = Path(orchestration_file).stem or "pipeline"
        return f"{stem}-{int(time.time())}-{uuid.uuid4().hex[:6]}"

    # ------------------------------------------------------------------
    # DAG 构建
    # ------------------------------------------------------------------
    def _build_dag(
        self,
        flow: List[Dict[str, Any]],
        agents_by_name: Dict[str, Any],
        default_on_error: str = "abort",
    ) -> Dict[str, Any]:
        """解析 flow 为 DAG 节点列表，补全 depends_on/input，环检测。

        - `depends_on` 缺省 = 上一个 stage（线性兼容）。
        - `input` 单字符串自动转单元素列表。
        - `on_error` 缺省回退到编排文件顶层 `default_on_error`，再缺省 abort。
        - 校验 agent 引用、重复 stage 名、output 唯一、环检测。

        返回:
            {"success": True, "nodes": [...]} 或 {"success": False, "error": str}
        """
        if default_on_error not in ("abort", "continue", "skip_dependents"):
            default_on_error = "abort"

        # 先展开 loop 项为普通 stage 列表，并记录 loop 归属。
        # loop 项形如 {"loop": name, "body": [stage名...], "until": expr,
        #             "max_iterations": n, "on_error": ...}
        flat_flow: List[Dict[str, Any]] = []
        loop_defs: Dict[str, Dict[str, Any]] = {}
        stage_to_loop: Dict[str, str] = {}
        for idx, item in enumerate(flow):
            if not isinstance(item, dict):
                return {"success": False, "error": f"flow 第 {idx + 1} 项不是对象"}
            loop_name = str(item.get("loop") or "").strip()
            if not loop_name:
                flat_flow.append(item)
                continue
            if loop_name in loop_defs:
                return {
                    "success": False,
                    "error": f"flow 中存在重复 loop 名: {loop_name}",
                }
            body = item.get("body")
            if isinstance(body, str):
                body = [body]
            body = [str(b).strip() for b in (body or []) if str(b).strip()]
            if not body:
                return {
                    "success": False,
                    "error": f"loop '{loop_name}' 的 body 不能为空",
                }
            until = str(item.get("until") or "").strip()
            if not until:
                return {
                    "success": False,
                    "error": f"loop '{loop_name}' 缺少 until 条件",
                }
            try:
                max_iterations = int(item.get("max_iterations", 5))
            except (TypeError, ValueError):
                max_iterations = 0
            if max_iterations < 1:
                return {
                    "success": False,
                    "error": f"loop '{loop_name}' 的 max_iterations 必须为正整数",
                }
            loop_defs[loop_name] = {
                "until": until,
                "max_iterations": max_iterations,
                "body": body,
                "on_error": item.get("on_error"),
            }

        nodes: List[Dict[str, Any]] = []
        stage_names: List[str] = []
        output_owners: Dict[str, str] = {}
        for idx, stage in enumerate(flat_flow):
            stage_name = str(stage.get("stage") or f"stage_{idx}").strip()
            if not stage_name:
                return {"success": False, "error": f"flow 第 {idx + 1} 项缺少 stage 名"}
            if stage_name in stage_names:
                return {
                    "success": False,
                    "error": f"flow 中存在重复 stage 名: {stage_name}",
                }
            if stage_name in loop_defs:
                return {
                    "success": False,
                    "error": f"stage 名 '{stage_name}' 与 loop 名冲突",
                }
            stage_names.append(stage_name)

            agent_name = str(stage.get("agent") or "").strip()
            if agent_name not in agents_by_name:
                return {
                    "success": False,
                    "error": f"flow 阶段 '{stage_name}' 引用了未定义的 agent '{agent_name}'",
                }

            # depends_on 缺省 = 上一个 stage
            depends_on = stage.get("depends_on")
            if depends_on is None:
                depends_on = [stage_names[idx - 1]] if idx > 0 else []
            elif isinstance(depends_on, str):
                depends_on = [depends_on]
            depends_on = [str(d).strip() for d in (depends_on or [])]
            for d in depends_on:
                if d not in stage_names:
                    return {
                        "success": False,
                        "error": f"flow 阶段 '{stage_name}' 依赖了不存在的 stage '{d}'",
                    }

            # input 单字符串自动转单元素列表
            input_ref = stage.get("input")
            if input_ref is None:
                input_list: List[str] = []
            elif isinstance(input_ref, str):
                input_list = [input_ref.strip()] if input_ref.strip() else []
            elif isinstance(input_ref, list):
                input_list = [str(i).strip() for i in input_ref if str(i).strip()]
            else:
                input_list = []

            on_error = str(stage.get("on_error") or default_on_error).strip()
            if on_error not in ("abort", "continue", "skip_dependents"):
                on_error = default_on_error

            output = str(stage.get("output") or "").strip()
            if output:
                if output in output_owners:
                    return {
                        "success": False,
                        "error": (
                            f"flow 阶段 '{stage_name}' 与 '{output_owners[output]}' "
                            f"声明了相同的产物路径 '{output}'（产物须唯一）"
                        ),
                    }
                output_owners[output] = stage_name

            nodes.append(
                {
                    "stage": stage_name,
                    "agent": agent_name,
                    "depends_on": depends_on,
                    "input": input_list,
                    "output": output,
                    "gate": bool(stage.get("gate", False)),
                    "when": str(stage.get("when") or "").strip() or None,
                    "retry": int(stage.get("retry", 0) or 0),
                    "on_error": on_error,
                }
            )
            for lname, ldef in loop_defs.items():
                if stage_name in ldef["body"]:
                    stage_to_loop[stage_name] = lname

        if loop_defs:
            result = self._fold_loops_into_dag(nodes, loop_defs, stage_to_loop)
            if not result["success"]:
                return result
            nodes = result["nodes"]

        # 环检测（Kahn 拓扑排序，有环返回 None）
        if self._topo_sort(nodes) is None:
            return {
                "success": False,
                "error": "flow 依赖存在环，无法执行（请检查 depends_on）",
            }
        return {"success": True, "nodes": nodes}

    def _fold_loops_into_dag(
        self,
        nodes: List[Dict[str, Any]],
        loop_defs: Dict[str, Dict[str, Any]],
        stage_to_loop: Dict[str, str],
    ) -> Dict[str, Any]:
        """把 body stage 折叠进 loop 复合节点，返回不含 body stage 的顶层节点列表。

        - body 内 stage 从顶层移除，作为 loop 节点的 ``body_stages`` 保留。
        - loop 节点 ``depends_on`` = body 内 stage 对外部（非 body）stage 的依赖并集。
        - 顶层其它 stage 若依赖 body 内 stage，改写为依赖对应 loop 节点。
        - body 内 stage 之间互相依赖允许（在 loop 内顺序执行），但 body 内 stage
          不得依赖 body 外的 stage（否则重跑语义不清），也不得跨 loop。
        """
        node_by_stage = {n["stage"]: n for n in nodes}

        # 校验 body 引用存在、不跨 loop
        for lname, ldef in loop_defs.items():
            for b in ldef["body"]:
                if b not in node_by_stage:
                    return {
                        "success": False,
                        "error": f"loop '{lname}' 的 body 引用了不存在的 stage '{b}'",
                    }
                owner = stage_to_loop.get(b)
                if owner != lname:
                    return {
                        "success": False,
                        "error": (
                            f"loop '{lname}' 的 body 中 stage '{b}' "
                            f"不属于该 loop（可能被多个 loop 引用）"
                        ),
                    }

        folded: List[Dict[str, Any]] = []
        for lname, ldef in loop_defs.items():
            body = ldef["body"]
            body_set = set(body)
            external_deps: List[str] = []
            for b in body:
                for d in node_by_stage[b]["depends_on"]:
                    if d in body_set:
                        continue
                    if d in stage_to_loop:
                        return {
                            "success": False,
                            "error": (
                                f"loop '{lname}' 的 body stage '{b}' "
                                f"依赖了其它 loop '{stage_to_loop[d]}' 的 stage '{d}'"
                            ),
                        }
                    if d not in external_deps:
                        external_deps.append(d)
            body_stages = [node_by_stage[b] for b in body]
            # body 内 stage 的 depends_on 只保留 body 内引用（loop 内执行时用）
            for bs in body_stages:
                bs["depends_on"] = [d for d in bs["depends_on"] if d in body_set]
            loop_node = {
                "stage": lname,
                "kind": "loop",
                "agent": None,
                "depends_on": external_deps,
                "input": [],
                "output": "",
                "gate": False,
                "when": None,
                "retry": 0,
                "on_error": str(ldef.get("on_error") or "abort").strip()
                if str(ldef.get("on_error") or "abort").strip()
                in ("abort", "continue", "skip_dependents")
                else "abort",
                "until": ldef["until"],
                "max_iterations": ldef["max_iterations"],
                "body_stages": body_stages,
            }
            folded.append(loop_node)

        # 顶层 stage：去掉 body stage，依赖改写为 loop 节点
        stage_to_loop_node = {b: lname for lname, ldef in loop_defs.items() for b in ldef["body"]}
        for n in nodes:
            if n["stage"] in stage_to_loop_node:
                continue
            new_deps: List[str] = []
            for d in n["depends_on"]:
                mapped = stage_to_loop_node.get(d, d)
                if mapped not in new_deps:
                    new_deps.append(mapped)
            n["depends_on"] = new_deps
            folded.append(n)

        return {"success": True, "nodes": folded}

    def _topo_sort(self, nodes: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
        """Kahn 拓扑排序；有环返回 None。"""
        by_stage = {n["stage"]: n for n in nodes}
        indegree = {n["stage"]: len(n["depends_on"]) for n in nodes}
        dependents: Dict[str, List[str]] = {n["stage"]: [] for n in nodes}
        for n in nodes:
            for d in n["depends_on"]:
                dependents[d].append(n["stage"])

        queue = [s for s, deg in indegree.items() if deg == 0]
        order: List[str] = []
        while queue:
            s = queue.pop(0)
            order.append(s)
            for child in dependents[s]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if len(order) != len(nodes):
            return None
        return [by_stage[s] for s in order]

    # ------------------------------------------------------------------
    # dry-run 预演
    # ------------------------------------------------------------------
    def _dry_run_plan(
        self,
        nodes: List[Dict[str, Any]],
        agents_by_name: Dict[str, Any],
        default_on_error: str,
        max_workers: int,
        approve: bool,
        artifact_dir: Path,
    ) -> Dict[str, Any]:
        """仅预演编排计划：输出 DAG 执行计划，不创建 Agent、不派发任务。

        用于校验动态生成的编排文件：解析 + 校验 + 拓扑排序 + 分批，
        打印阶段/依赖/并行批次/产物/门禁/条件/重试/失败策略。
        """
        lines: List[str] = []
        lines.append("🧪 dry-run：编排计划预演（不创建 Agent、不派发任务）")
        lines.append(f"  产物目录: {artifact_dir}")
        lines.append(f"  并行度上限: {max_workers}")
        lines.append(f"  顶层 default_on_error: {default_on_error}")
        lines.append(f"  门禁 approve: {approve}")
        lines.append(f"  阶段总数: {len(nodes)}")

        # 拓扑排序（_build_dag 已做环检测，此处再取一次顺序）
        order = self._topo_sort(nodes)
        if order is None:
            return self._error("dry-run 失败：编排存在环，无法拓扑排序")

        # 按"依赖层级"分批：每批为可并行执行的阶段集合
        batches = self._plan_batches(nodes)
        lines.append("")
        lines.append("📋 执行计划（按并行批次）：")
        for i, batch in enumerate(batches, 1):
            parallel = len(batch) > 1
            tag = "并行" if parallel else "串行"
            lines.append(f"  批次 {i} [{tag}]（{len(batch)} 个阶段）:")
            for n in batch:
                lines.append(self._format_stage_plan(n, agents_by_name))

        # 阶段清单（拓扑序）
        lines.append("")
        lines.append("🔗 拓扑序: " + " → ".join(n["stage"] for n in order))

        gate_stages = [n["stage"] for n in nodes if n["gate"]]
        if gate_stages:
            lines.append(
                f"🚧 门禁阶段: {', '.join(gate_stages)}（完成后停住等人工审批）"
            )

        return {"success": True, "stdout": "\n".join(lines), "stderr": ""}

    def _plan_batches(self, nodes: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        """按依赖层级把节点分批（同批可并行），用于 dry-run 展示。

        与 `_schedule` 的 ready 批次语义一致：每批 = 依赖都在更早批次完成的节点。
        """
        by_stage = {n["stage"]: n for n in nodes}
        remaining = {n["stage"]: set(n["depends_on"]) for n in nodes}
        done: set = set()
        batches: List[List[Dict[str, Any]]] = []
        while remaining:
            ready = [s for s, deps in remaining.items() if deps.issubset(done)]
            if not ready:
                break  # 有环时 _build_dag 已拦截，此处仅防御
            batch = [by_stage[s] for s in ready]
            batches.append(batch)
            for s in ready:
                done.add(s)
                del remaining[s]
        return batches

    def _format_stage_plan(
        self, node: Dict[str, Any], agents_by_name: Dict[str, Any]
    ) -> str:
        """格式化单个阶段的计划行。"""
        agent_def = agents_by_name.get(node["agent"], {})
        working_dir = agent_def.get("working_dir") or "."
        parts = [f"    - {node['stage']} (agent={node['agent']}, dir={working_dir})"]
        if node["depends_on"]:
            parts.append(f"依赖={','.join(node['depends_on'])}")
        if node["input"]:
            parts.append(f"输入={','.join(node['input'])}")
        parts.append(f"产物={node['output'] or '（无）'}")
        if node["gate"]:
            parts.append("门禁")
        if node["when"]:
            parts.append(f"when={node['when']}")
        if node["retry"]:
            parts.append(f"retry={node['retry']}")
        parts.append(f"on_error={node['on_error']}")
        return "  ".join(parts)

    # ------------------------------------------------------------------
    # 常驻 Agent 创建
    # ------------------------------------------------------------------
    def _iter_agent_nodes(
        self, nodes: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """展开节点列表为「需要创建 Agent 的节点」：普通 stage + loop 的 body stage。

        loop 复合节点自身无 agent，其 body_stages 才是真正执行任务的节点。
        """
        out: List[Dict[str, Any]] = []
        for n in nodes:
            if n.get("kind") == "loop":
                out.extend(n.get("body_stages", []))
            else:
                out.append(n)
        return out

    def _create_stage_agents(
        self,
        nodes: List[Dict[str, Any]],
        agents_by_name: Dict[str, Any],
        work_dir: Path,
        pipeline_id: str = "",
    ) -> Dict[str, Any]:
        """为每个 stage 创建常驻 jvs Agent（type: agent）。

        返回:
            {"success": True, "agent_map": {stage: agent_id}} 或错误
        """
        gw = GatewayManagerTool()
        agent_map: Dict[str, str] = {}
        for node in self._iter_agent_nodes(nodes):
            stage_name = node["stage"]
            agent_def = agents_by_name[node["agent"]]
            working_dir = str(agent_def.get("working_dir") or str(work_dir))
            agent_id, last_error = self._create_agent_with_retry(
                gw,
                stage_name,
                working_dir,
                pipeline_id=pipeline_id,
                agent_def=agent_def,
            )
            if not agent_id:
                return {
                    "success": False,
                    "error": (
                        f"创建阶段 [{stage_name}] 常驻 Agent 失败（已重试）: "
                        f"{last_error}"
                    ),
                    "agent_map": agent_map,
                }
            # 先记录已创建的 Agent，供失败时清理（含就绪超时场景）
            agent_map[stage_name] = agent_id
            # 创建 Agent 后进程刚启动、web-gateway 端口尚未监听，立即派发任务会 502；
            # 这里等待 Agent 就绪（可响应 /status）后再进入调度。
            ready, ready_err = self._wait_agent_ready(gw, agent_id)
            if not ready:
                return {
                    "success": False,
                    "error": (
                        f"阶段 [{stage_name}] 常驻 Agent 就绪等待超时: {ready_err}"
                    ),
                    "agent_map": agent_map,
                }
            PrettyOutput.auto_print(
                f"  🛠 阶段 [{stage_name}] 常驻 Agent 就绪: {agent_id}"
            )
        return {"success": True, "agent_map": agent_map}

    def _ensure_agent(
        self,
        stage_name: str,
        agent_def: Dict[str, Any],
        work_dir: Path,
        pipeline_id: str,
        agent_map: Dict[str, str],
    ) -> tuple:
        """确保某 stage 的常驻 Agent 已创建（惰性创建核心）。

        - 若 agent_map 已有该 stage 的 agent_id（首次执行已创建），直接复用；
        - 否则创建（`_create_agent_with_retry`，最多 3 次）+ 就绪等待
          （`_wait_agent_ready`），成功后写入 agent_map 并广播增量
          `pipeline_agents` 事件（payload 含 stage/agent_id/pipeline_id）。

        返回:
            (agent_id, error): agent_id 非空表示就绪可用；失败时为空字符串，
            error 为错误信息。
        """
        existing = agent_map.get(stage_name)
        if existing:
            return existing, ""
        gw = GatewayManagerTool()
        agent_def = agent_def or {}
        working_dir = str(agent_def.get("working_dir") or str(work_dir))
        agent_id, last_error = self._create_agent_with_retry(
            gw,
            stage_name,
            working_dir,
            pipeline_id=pipeline_id,
            agent_def=agent_def,
        )
        if not agent_id:
            return "", (
                f"创建阶段 [{stage_name}] 常驻 Agent 失败（已重试）: {last_error}"
            )
        ready, ready_err = self._wait_agent_ready(gw, agent_id)
        if not ready:
            return "", (
                f"阶段 [{stage_name}] 常驻 Agent 就绪等待超时: {ready_err}"
            )
        # 先记录已创建的 Agent，供失败时清理（含就绪超时场景）
        agent_map[stage_name] = agent_id
        PrettyOutput.auto_print(
            f"  🛠 阶段 [{stage_name}] 常驻 Agent 就绪: {agent_id}"
        )
        # 增量广播：每个 stage 创建时单独发一条 pipeline_agents 事件
        self._emit(
            pipeline_id,
            "pipeline_agents",
            stage=stage_name,
            agent_id=agent_id,
        )
        return agent_id, ""

    def _wait_agent_ready(
        self, gw: Any, agent_id: str, timeout: float = 60.0, poll_interval: float = 0.5
    ) -> tuple:
        """等待 Agent 的 web-gateway 就绪（可响应 /status 请求）。

        创建 Agent 后进程刚启动、端口尚未监听，网关代理请求会 502；
        这里轮询 /api/agent/{id}/status 直到网关代理成功（非 502）即视为就绪。

        返回:
            (ok, error): ok=True 表示就绪，否则为 False 并附错误信息。
        """
        # 测试桩（FakeGW）可能未实现 _request_gateway，直接视为就绪
        request_gateway = getattr(gw, "_request_gateway", None)
        if request_gateway is None:
            return True, ""
        deadline = time.time() + timeout
        last_err = ""
        while time.time() < deadline:
            result = request_gateway(
                method="GET",
                path=f"/api/agent/{agent_id}/status",
                error_prefix=f"Failed to query status of agent {agent_id}",
            )
            if result["success"]:
                return True, ""
            last_err = str(result.get("error") or "")
            time.sleep(poll_interval)
        return False, f"等待 Agent 就绪超时（>{int(timeout)} 秒）: {last_err}"

    def _build_create_agent_kwargs(
        self, agent_def: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """从编排 agent 定义中提取创建 Agent 时需要透传的可选参数。

        仅包含非空字段，保证不传时 _create_agent 的默认行为不变。
        支持字段：llm_group / tool_group / quick_mode / restore_session /
        no_interaction_mode / access_acl / additional_args / role。
        其中 role 会合并进 additional_args（{"role": <role_id>}），由
        agent_manager._build_command 转成 ``--role <id>`` 传给 jvs/jca。
        """
        if not isinstance(agent_def, dict):
            return {}
        kwargs: Dict[str, Any] = {}
        for key in (
            "llm_group",
            "tool_group",
            "quick_mode",
            "restore_session",
            "no_interaction_mode",
            "access_acl",
        ):
            value = agent_def.get(key)
            if value not in (None, "", False, {}):
                kwargs[key] = value
        # additional_args：dict 或 JSON 字符串
        extra: Dict[str, Any] = {}
        raw_extra = agent_def.get("additional_args")
        if isinstance(raw_extra, dict):
            extra.update(raw_extra)
        elif isinstance(raw_extra, str) and raw_extra.strip():
            try:
                parsed = json.loads(raw_extra)
                if isinstance(parsed, dict):
                    extra.update(parsed)
            except (json.JSONDecodeError, TypeError):
                pass
        # role：角色 id → --role <id>
        role = agent_def.get("role")
        if isinstance(role, str) and role.strip():
            extra.setdefault("role", role.strip())
        if extra:
            kwargs["additional_args"] = extra
        return kwargs

    def _create_agent_with_retry(
        self,
        gw: Any,
        stage_name: str,
        working_dir: str,
        pipeline_id: str = "",
        max_attempts: int = 3,
        agent_def: Optional[Dict[str, Any]] = None,
    ) -> tuple:
        """创建常驻 Agent，失败时重试（间隔递增）。

        返回:
            (agent_id, error): agent_id 非空表示成功；失败时 agent_id 为空字符串，
            error 为最后一次错误信息。
        """
        last_error = ""
        # Agent 名加 pipeline_id 前缀，避免多条流水线同目录创建同名 Agent 冲突
        agent_name = (
            f"df_{pipeline_id}_{stage_name}" if pipeline_id else f"df_{stage_name}"
        )
        create_kwargs = self._build_create_agent_kwargs(agent_def)
        for attempt in range(1, max_attempts + 1):
            create_result = gw._create_agent(
                agent_type="agent",
                working_dir=working_dir,
                name=agent_name,
                **create_kwargs,
            )
            if create_result.get("success"):
                try:
                    agent_info = json.loads(create_result["stdout"])
                    agent_id = str(agent_info.get("agent_id") or "")
                except (json.JSONDecodeError, AttributeError, TypeError):
                    agent_id = ""
                if agent_id:
                    if attempt > 1:
                        PrettyOutput.auto_print(
                            f"  ♻️ 阶段 [{stage_name}] 第 {attempt} 次创建 Agent 成功"
                        )
                    return agent_id, ""
                last_error = "创建成功但无法获取 agent_id"
            else:
                last_error = str(create_result.get("stderr") or "未知错误")
            if attempt < max_attempts:
                PrettyOutput.auto_print(
                    f"  ⚠️ 阶段 [{stage_name}] 创建 Agent 失败"
                    f"（第 {attempt}/{max_attempts} 次）: {last_error}，"
                    f"{attempt} 秒后重试"
                )
                time.sleep(attempt)
        return "", last_error

    # ------------------------------------------------------------------
    # 单阶段执行
    # ------------------------------------------------------------------
    def _run_stage(
        self,
        node: Dict[str, Any],
        agent_id: str,
        agents_by_name: Dict[str, Any],
        work_dir: Path,
        artifact_dir: Path,
        spec_summary: str,
        approve: bool,
    ) -> Dict[str, Any]:
        """执行单个 stage：组装任务消息 → send_to_agent(wait=true, status_file) → 校验产物。

        返回:
            {
              "stage": str, "status": "completed"|"failed",
              "output": str, "result": {...}, "error": str,
              "gate_blocked": bool, "approval_path": str,
            }
        """
        stage_name = node["stage"]
        agent_def = agents_by_name[node["agent"]]
        task_desc = str(agent_def.get("task") or agent_def.get("task_desc") or "")
        output = node["output"]
        input_list = node["input"]

        suffix = str(node.get("_status_suffix") or "").strip()
        status_file = artifact_dir / (
            f"{stage_name}.{suffix}.status" if suffix else f"{stage_name}.status"
        )
        # 清空旧 status_file（支持重试）
        if status_file.exists():
            try:
                status_file.unlink()
            except OSError:
                pass

        # 组装任务消息
        message = self._build_stage_message(
            task_desc=task_desc,
            stage=stage_name,
            input_list=input_list,
            output=output,
            spec_summary=spec_summary,
            status_file=str(status_file),
        )

        PrettyOutput.auto_print(
            f"▶ 阶段 [{stage_name}] agent={node['agent']} 启动（send_to_agent wait）"
        )

        gw = GatewayManagerTool()
        send_result = gw._send_to_agent(
            agent_id=agent_id,
            message=message,
            wait=True,
            status_file=str(status_file),
        )

        if not send_result["success"]:
            return {
                "stage": stage_name,
                "status": "failed",
                "output": output,
                "result": {},
                "error": send_result["stderr"] or "阶段 Agent 任务失败",
                "gate_blocked": False,
                "approval_path": "",
            }

        # 读取 status_file 内容作为结构化结果（供 when 表达式引用）
        result = self._read_status(status_file)

        # 校验产物落盘
        if output:
            output_path = work_dir / output
            if not output_path.exists():
                return {
                    "stage": stage_name,
                    "status": "failed",
                    "output": output,
                    "result": result,
                    "error": f"阶段 [{stage_name}] 声明产物 {output} 未落盘",
                    "gate_blocked": False,
                    "approval_path": "",
                }
            # 若产物是 JSON，读取其字段合并进 result（status_file 字段优先），
            # 供下游 when 表达式引用产物内容（如 report.pass_rate）。
            artifact_json = self._read_artifact_json(output_path)
            if artifact_json:
                merged = dict(artifact_json)
                merged.update(result)
                result = merged

        # 门禁：停住等人工审批
        if node["gate"]:
            if not approve:
                approval_path = work_dir / (output or f"{stage_name}.approval.md")
                return {
                    "stage": stage_name,
                    "status": "completed",
                    "output": output,
                    "result": result,
                    "error": "",
                    "gate_blocked": True,
                    "approval_path": str(approval_path),
                }
            return {
                "stage": stage_name,
                "status": "completed",
                "output": output,
                "result": result,
                "error": "",
                "gate_blocked": False,
                "approval_path": "",
            }

        return {
            "stage": stage_name,
            "status": "completed",
            "output": output,
            "result": result,
            "error": "",
            "gate_blocked": False,
            "approval_path": "",
        }

    def _run_loop(
        self,
        node: Dict[str, Any],
        agent_map: Dict[str, str],
        agents_by_name: Dict[str, Any],
        work_dir: Path,
        artifact_dir: Path,
        spec_summary: str,
        approve: bool,
        pipeline_id: str = "",
    ) -> Dict[str, Any]:
        """执行 loop 复合节点：整段重跑 body_stages 直到 until 满足或达上限。

        body 内 stage 按内部依赖顺序执行；每轮迭代结束求值 until（可读产物文件）。
        返回与 `_run_stage` 同构的 stage_result（stage=loop 名）。
        """
        loop_name = node["stage"]
        body_stages: List[Dict[str, Any]] = node.get("body_stages", [])
        until = node.get("until", "")
        max_iterations = int(node.get("max_iterations", 5) or 5)
        order = self._topo_sort(body_stages) or body_stages

        last_results: Dict[str, Dict[str, Any]] = {}
        for iteration in range(1, max_iterations + 1):
            self._emit(
                pipeline_id,
                "loop_iteration",
                stage=loop_name,
                iteration=iteration,
                max_iterations=max_iterations,
            )
            PrettyOutput.auto_print(
                f"🔁 loop [{loop_name}] 第 {iteration}/{max_iterations} 轮"
            )
            iter_results: Dict[str, Dict[str, Any]] = {}
            for bs in order:
                bs_name = bs["stage"]
                # 惰性创建：body stage 的 Agent 在 loop 首次执行该 stage 前创建，
                # 之后整个 loop 复用（_ensure_agent 查 agent_map 已有则直接复用）。
                agent_id, agent_err = self._ensure_agent(
                    bs_name,
                    agents_by_name.get(bs["agent"]),
                    work_dir,
                    pipeline_id,
                    agent_map,
                )
                if not agent_id:
                    return {
                        "stage": loop_name,
                        "status": "failed",
                        "output": "",
                        "result": {"iterations": iteration},
                        "error": (
                            f"loop [{loop_name}] 第 {iteration} 轮阶段 "
                            f"[{bs_name}] Agent 创建失败: {agent_err}"
                        ),
                        "gate_blocked": False,
                        "approval_path": "",
                    }
                # 每轮使用独立 status_file，避免上一轮结果干扰
                bs_run = dict(bs)
                bs_run["_status_suffix"] = f"iter{iteration}"
                stage_result = self._run_stage(
                    bs_run,
                    agent_id,
                    agents_by_name,
                    work_dir,
                    artifact_dir,
                    spec_summary,
                    approve,
                )
                iter_results[bs_name] = stage_result
                self._emit(
                    pipeline_id,
                    "stage_update",
                    stage=bs_name,
                    status=stage_result["status"],
                    agent_id=agent_id,
                    output=bs["output"],
                    artifact=stage_result.get("output", ""),
                    loop=loop_name,
                    iteration=iteration,
                )
                if stage_result["status"] != "completed":
                    # body 内阶段失败：按 loop 的 on_error 决定
                    return {
                        "stage": loop_name,
                        "status": "failed",
                        "output": "",
                        "result": {"iterations": iteration},
                        "error": (
                            f"loop [{loop_name}] 第 {iteration} 轮阶段 "
                            f"[{bs_name}] 失败: {stage_result.get('error', '')}"
                        ),
                        "gate_blocked": False,
                        "approval_path": "",
                    }
            last_results = iter_results
            ok, err = self._eval_until(until, iter_results, work_dir)
            if ok:
                PrettyOutput.auto_print(
                    f"🔁 loop [{loop_name}] 第 {iteration} 轮满足 until，结束循环"
                )
                return {
                    "stage": loop_name,
                    "status": "completed",
                    "output": "",
                    "result": {
                        "iterations": iteration,
                        "until_satisfied": True,
                    },
                    "error": "",
                    "gate_blocked": False,
                    "approval_path": "",
                }
            if err:
                PrettyOutput.auto_print(f"⚠ loop [{loop_name}] until 求值异常: {err}")

        # 达到上限仍未满足 until：视为完成（不再无限循环），但标注未满足
        PrettyOutput.auto_print(
            f"🔁 loop [{loop_name}] 已达最大迭代 {max_iterations} 轮，until 未满足"
        )
        return {
            "stage": loop_name,
            "status": "completed",
            "output": "",
            "result": {
                "iterations": max_iterations,
                "until_satisfied": False,
                "body_results": {
                    k: {"status": v.get("status")} for k, v in last_results.items()
                },
            },
            "error": "",
            "gate_blocked": False,
            "approval_path": "",
        }

    def _build_stage_message(
        self,
        task_desc: str,
        stage: str,
        input_list: List[str],
        output: str,
        spec_summary: str,
        status_file: str,
    ) -> str:
        """组装本阶段任务消息（含写 status_file 的完成指示）。"""
        parts: List[str] = []
        task = task_desc.strip()
        if task:
            parts.append(task)
        if spec_summary:
            parts.append(f"流水线背景:\n{spec_summary}")
        if input_list:
            parts.append("本阶段输入产物:\n" + "\n".join(f"- {i}" for i in input_list))
        parts.append(
            f"请完成本阶段职责后，将产物写入 {output or '（本阶段无产物要求）'}。"
            f"完成后，把结果写入状态文件 {status_file}，内容为 JSON："
            f'{{"status": "completed", "output": "<产物路径>"}}；'
            f'若失败则写 {{"status": "failed", "error": "<原因>"}}。'
        )
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # 并行调度
    # ------------------------------------------------------------------
    def _schedule(
        self,
        nodes: List[Dict[str, Any]],
        agent_map: Dict[str, str],
        agents_by_name: Dict[str, Any],
        work_dir: Path,
        artifact_dir: Path,
        spec_summary: str,
        approve: bool,
        max_workers: int,
        pipeline_id: str = "",
    ) -> Dict[str, Any]:
        """并行调度 DAG：每轮收集依赖已满足的 ready 节点，线程池并发执行。

        处理 when（条件跳过）、on_error（失败策略）、retry（重试）、门禁。
        """
        state: Dict[str, str] = {n["stage"]: "pending" for n in nodes}
        results: Dict[str, Dict[str, Any]] = {}
        stdout_lines: List[str] = []
        gate_blocked_stage: Optional[str] = None
        gate_approval_path = ""

        def _deps_satisfied(n: Dict[str, Any]) -> bool:
            for d in n["depends_on"]:
                if state.get(d) != "completed":
                    return False
            return True

        def _deps_blocked(n: Dict[str, Any]) -> bool:
            # 任一依赖失败/跳过则该节点无法执行
            return any(state.get(d) in ("failed", "skipped") for d in n["depends_on"])

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            while True:
                # 依赖被阻塞的节点直接跳过
                for n in nodes:
                    if state[n["stage"]] == "pending" and _deps_blocked(n):
                        state[n["stage"]] = "skipped"
                        results[n["stage"]] = {
                            "stage": n["stage"],
                            "status": "skipped",
                            "output": n["output"],
                            "result": {},
                            "error": "依赖失败/跳过，本阶段被跳过",
                        }
                        stdout_lines.append(f"  ⏭ 阶段 [{n['stage']}] 因依赖失败被跳过")
                        self._emit(
                            pipeline_id,
                            "stage_update",
                            stage=n["stage"],
                            status="skipped",
                            agent_id=agent_map.get(n["stage"], ""),
                            output=n["output"],
                            error="依赖失败/跳过，本阶段被跳过",
                        )

                # 收集 ready 节点
                ready = [
                    n
                    for n in nodes
                    if state[n["stage"]] == "pending"
                    and _deps_satisfied(n)
                    and not _deps_blocked(n)
                ]

                if not ready:
                    # 无 ready 节点：检查是否全部结束
                    if all(
                        s in ("completed", "failed", "skipped") for s in state.values()
                    ):
                        break
                    # 有 pending 但无 ready 且无 running：死锁保护
                    if all(s != "running" for s in state.values()):
                        break
                    continue

                # when 条件评估（不满足的节点标记 skipped）
                effective_ready: List[Dict[str, Any]] = []
                for n in ready:
                    if n["when"]:
                        ok, err = self._eval_when(n["when"], results)
                        if not ok:
                            state[n["stage"]] = "skipped"
                            results[n["stage"]] = {
                                "stage": n["stage"],
                                "status": "skipped",
                                "output": n["output"],
                                "result": {},
                                "error": (
                                    f"when 条件不满足: {n['when']}"
                                    + (f"（{err}）" if err else "")
                                ),
                            }
                            stdout_lines.append(
                                f"  ⏭ 阶段 [{n['stage']}] 因 when 条件不满足被跳过"
                            )
                            self._emit(
                                pipeline_id,
                                "stage_update",
                                stage=n["stage"],
                                status="skipped",
                                agent_id=agent_map.get(n["stage"], ""),
                                output=n["output"],
                                error=f"when 条件不满足: {n['when']}",
                            )
                            continue
                    effective_ready.append(n)

                if not effective_ready:
                    continue

                # 并发执行 ready 节点
                futures = {}
                for n in effective_ready:
                    state[n["stage"]] = "running"
                    # 惰性创建：阶段即将执行时才创建该阶段的 Agent。
                    # - 普通 stage：派发前确保其 Agent 已创建；
                    # - loop 节点：自身无 agent，其 body stage 的 Agent 在
                    #   _run_loop 内首次执行前创建（之后整个 loop 复用）。
                    if n.get("kind") == "loop":
                        agent_id = ""
                    else:
                        agent_id, agent_err = self._ensure_agent(
                            n["stage"],
                            agents_by_name.get(n["agent"]),
                            work_dir,
                            pipeline_id,
                            agent_map,
                        )
                        if not agent_id:
                            # 创建失败：清理已创建的部分 Agent，避免残留
                            self._cleanup_agents(agent_map)
                            self._emit(
                                pipeline_id,
                                "pipeline_done",
                                success=False,
                                final_status="failed",
                                failed_stage=n["stage"],
                            )
                            return {
                                "success": False,
                                "stdout": "\n".join(stdout_lines),
                                "stderr": agent_err,
                            }
                    self._emit(
                        pipeline_id,
                        "stage_update",
                        stage=n["stage"],
                        status="running",
                        agent_id=agent_id,
                        output=n["output"],
                    )
                    if n.get("kind") == "loop":
                        futures[
                            pool.submit(
                                self._run_loop,
                                n,
                                agent_map,
                                agents_by_name,
                                work_dir,
                                artifact_dir,
                                spec_summary,
                                approve,
                                pipeline_id,
                            )
                        ] = n
                    else:
                        futures[
                            pool.submit(
                                self._run_stage,
                                n,
                                agent_id,
                                agents_by_name,
                                work_dir,
                                artifact_dir,
                                spec_summary,
                                approve,
                            )
                        ] = n

                for fut in as_completed(futures):
                    n = futures[fut]
                    try:
                        stage_result = fut.result()
                    except Exception as e:  # pylint: disable=broad-except
                        stage_result = {
                            "stage": n["stage"],
                            "status": "failed",
                            "output": n["output"],
                            "result": {},
                            "error": f"阶段执行异常: {e}",
                            "gate_blocked": False,
                            "approval_path": "",
                        }
                    self._handle_stage_result(
                        n=n,
                        stage_result=stage_result,
                        state=state,
                        results=results,
                        stdout_lines=stdout_lines,
                        work_dir=work_dir,
                        pipeline_id=pipeline_id,
                    )
                    # 门禁停住
                    if stage_result.get("gate_blocked"):
                        gate_blocked_stage = n["stage"]
                        gate_approval_path = stage_result.get("approval_path", "")
                    # abort 中止（仅当该阶段最终失败；重试中不中止）
                    if state[n["stage"]] == "failed" and n["on_error"] == "abort":
                        self._emit(
                            pipeline_id,
                            "pipeline_done",
                            success=False,
                            final_status="aborted",
                            failed_stage=n["stage"],
                        )
                        # 清理已创建的常驻 Agent，避免残留
                        self._cleanup_agents(agent_map)
                        return self._abort_result(
                            stage_name=n["stage"],
                            error=str(stage_result.get("error", "") or ""),
                            stdout_lines=stdout_lines,
                            artifact_dir=artifact_dir,
                        )

        # 全部调度完成
        if gate_blocked_stage:
            stdout_lines.append(
                f"  ⛔ 门禁阶段 [{gate_blocked_stage}] 已产出审批报告: {gate_approval_path}"
            )
            stdout_lines.append(
                "  ⛔ 待人工审批：请确认审批报告后，以 approve=true 重跑门禁确认。"
            )
            self._emit(
                pipeline_id,
                "pipeline_done",
                success=True,
                final_status="gate_blocked",
                gate_stage=gate_blocked_stage,
                approval_path=gate_approval_path,
            )
            # 广播一条「等待审批」事件，供前端弹出审批浮层（放行/拒绝/重试）
            self._emit_approval(
                pipeline_id,
                action="pending",
                gate_stage=gate_blocked_stage,
                approval_path=str(gate_approval_path or ""),
            )
            return {
                "success": True,
                "stdout": "\n".join(stdout_lines),
                "stderr": "",
            }

        # 检查是否有 failed 阶段
        failed = [s for s, st in state.items() if st == "failed"]
        if failed:
            errs = [results[s].get("error", "") for s in failed if results.get(s)]
            stdout_lines.append("❌ 流水线存在失败阶段")
            self._emit(
                pipeline_id,
                "pipeline_done",
                success=False,
                final_status="failed",
                failed_stages=failed,
            )
            # 清理已创建的常驻 Agent，避免残留
            self._cleanup_agents(agent_map)
            return {
                "success": False,
                "stdout": "\n".join(stdout_lines),
                "stderr": (
                    "失败阶段: "
                    + ", ".join(failed)
                    + "；"
                    + "；".join(e for e in errs if e)
                ),
            }

        stdout_lines.append("🏁 流水线全部阶段完成")
        self._emit(
            pipeline_id,
            "pipeline_done",
            success=True,
            final_status="completed",
        )
        return {"success": True, "stdout": "\n".join(stdout_lines), "stderr": ""}

    def _handle_stage_result(
        self,
        n: Dict[str, Any],
        stage_result: Dict[str, Any],
        state: Dict[str, str],
        results: Dict[str, Dict[str, Any]],
        stdout_lines: List[str],
        work_dir: Path,
        pipeline_id: str = "",
    ) -> None:
        """处理单个 stage 的执行结果（含 retry 重试）。"""
        stage_name = n["stage"]
        status = stage_result["status"]

        if status == "completed":
            state[stage_name] = "completed"
            results[stage_name] = stage_result
            if stage_result.get("output"):
                stdout_lines.append(
                    f"  ✅ 阶段 [{stage_name}] 完成，产物: {stage_result['output']}"
                )
            else:
                stdout_lines.append(f"  ✅ 阶段 [{stage_name}] 完成")
            self._emit(
                pipeline_id,
                "stage_update",
                stage=stage_name,
                status="completed",
                output=n["output"],
                artifact=stage_result.get("output", ""),
            )
            return

        # failed：处理 retry 重试
        retry = n["retry"]
        if retry > 0:
            retry_count = results.get(stage_name, {}).get("_retry_count", 0) + 1
            if retry_count <= retry:
                stage_result["_retry_count"] = retry_count
                results[stage_name] = stage_result
                state[stage_name] = "pending"
                stdout_lines.append(
                    f"  🔁 阶段 [{stage_name}] 失败，重试 {retry_count}/{retry}"
                )
                self._emit(
                    pipeline_id,
                    "stage_update",
                    stage=stage_name,
                    status="retry",
                    output=n["output"],
                    retry_count=retry_count,
                    retry_max=retry,
                    error=str(stage_result.get("error", "") or ""),
                )
                return
            # 重试耗尽，按失败处理
            state[stage_name] = "failed"
            results[stage_name] = stage_result
            stdout_lines.append(
                f"  ❌ 阶段 [{stage_name}] 失败（重试耗尽）: "
                f"{stage_result.get('error', '')}"
            )
            self._emit(
                pipeline_id,
                "stage_update",
                stage=stage_name,
                status="failed",
                output=n["output"],
                error=str(stage_result.get("error", "") or ""),
            )
            return

        # 无重试，直接失败
        state[stage_name] = "failed"
        results[stage_name] = stage_result
        stdout_lines.append(
            f"  ❌ 阶段 [{stage_name}] 失败: {stage_result.get('error', '')}"
        )
        self._emit(
            pipeline_id,
            "stage_update",
            stage=stage_name,
            status="failed",
            output=n["output"],
            error=str(stage_result.get("error", "") or ""),
        )
        # on_error=skip_dependents/continue：失败但不中止，
        # 依赖它的节点会在下一轮被 _deps_blocked 跳过。

    def _cleanup_agents(self, agent_map: Dict[str, str]) -> None:
        """流水线失败/中止时清理已创建的常驻 Agent（尽力而为、幂等）。

        遍历 agent_map 删除各阶段创建的 Agent，避免残留进程占用资源。
        - 幂等：重复删除已不存在的 Agent 不报错；
        - 尽力而为：任何异常/失败都被吞掉，绝不影响流水线结果；
        - 只删 Agent，不删产物（artifacts 保留）。
        是否清理受配置 is_pipeline_cleanup_on_failure() 控制。
        """
        try:
            from jarvis.jarvis_utils.config import is_pipeline_cleanup_on_failure

            if not is_pipeline_cleanup_on_failure():
                return
        except Exception:  # pylint: disable=broad-except
            return

        agent_ids = [str(aid) for aid in agent_map.values() if aid]
        if not agent_ids:
            return
        try:
            gw = GatewayManagerTool()
            # 测试桩（FakeGW）可能未实现 _delete_agent，直接跳过
            delete_agent = getattr(gw, "_delete_agent", None)
            if delete_agent is None:
                return
            delete_agent(agent_id=agent_ids)
        except Exception:  # pylint: disable=broad-except
            pass

    def _abort_result(
        self,
        stage_name: str,
        error: str,
        stdout_lines: List[str],
        artifact_dir: Path,
    ) -> Dict[str, Any]:
        """构造 abort 中止结果。"""
        stdout_lines.append(
            f"⛔ 流水线因阶段 [{stage_name}] 失败而中止（on_error=abort）"
        )
        return {
            "success": False,
            "stdout": "\n".join(stdout_lines),
            "stderr": (
                f"阶段 [{stage_name}] 失败: {error}。"
                f"产物保留在 {artifact_dir} 便于排查。"
            ),
        }

    # ------------------------------------------------------------------
    # when 受限表达式解析
    # ------------------------------------------------------------------
    def _eval_when(self, expr: str, results: Dict[str, Dict[str, Any]]) -> tuple:
        """受限表达式求值（白名单，不 eval 任意代码）。

        支持语法：`stage.field` 引用上游 stage 的 status_file 字段；
        比较 `==`/`!=`/`>=`/`<=`/`>`/`<`；逻辑 `&&`/`||`/`!`；字面量数字/字符串/布尔。

        返回:
            (ok, error): ok=True 表示条件满足，否则为 False 并附错误信息
        """
        try:
            substituted = self._substitute_refs(expr, results)
            value = self._eval_boolean(substituted)
            return bool(value), ""
        except Exception as e:  # pylint: disable=broad-except
            return False, f"when 表达式解析失败: {e}"

    def _eval_until(
        self,
        expr: str,
        results: Dict[str, Dict[str, Any]],
        work_dir: Optional[Path] = None,
    ) -> tuple:
        """求值 loop 的 until 条件（在 _eval_when 基础上增加 file()/contains()）。

        白名单函数：
        - `file("相对产物路径")`：读取 work_dir 下产物文件正文（限 work_dir 内、≤1MB、
          不存在返回空串）。**惰性求值**：仅在比较/contains 时读取，不把文件正文
          拼进表达式字符串（避免大文件拖慢解析）。
        - `contains(text, substr)`：text 是否包含 substr（大小写敏感）。

        返回:
            (ok, error): ok=True 表示条件满足。
        """
        try:
            substituted = self._substitute_refs(expr, results)
            value = self._eval_boolean(substituted, work_dir=work_dir)
            return bool(value), ""
        except Exception as e:  # pylint: disable=broad-except
            return False, f"until 表达式解析失败: {e}"

    def _read_artifact_text(
        self, rel_path: str, work_dir: Optional[Path], max_bytes: int = 1024 * 1024
    ) -> str:
        """读取 work_dir 下产物文件正文；限目录内、限大小，异常返回空串。"""
        if work_dir is None or not rel_path:
            return ""
        try:
            base = Path(work_dir).resolve()
            target = (base / rel_path).resolve()
            # 防越界：目标必须位于 work_dir 内
            if base != target and base not in target.parents:
                return ""
            if not target.is_file():
                return ""
            with open(target, "rb") as fh:
                data = fh.read(max_bytes)
            return data.decode("utf-8", errors="replace")
        except (OSError, ValueError):
            return ""

    def _substitute_refs(self, expr: str, results: Dict[str, Dict[str, Any]]) -> str:
        """把 `stage.field` 引用替换为对应 stage 结果中的字段值（字符串形式）。

        跳过引号内的内容（如 `file("report.md")` 的路径字面量不应被当作 stage 引用）。
        """

        def _lookup(match: "re.Match") -> str:
            stage_name = match.group(1)
            field = match.group(2)
            stage_result = results.get(stage_name, {})
            result_data = stage_result.get("result") or {}
            value = result_data.get(field)
            if value is None:
                return "None"
            if isinstance(value, bool):
                return "true" if value else "false"
            if isinstance(value, (int, float)):
                return str(value)
            return json.dumps(str(value), ensure_ascii=False)

        # 先按引号切分，只替换引号外的片段
        segments = re.split(r'("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')', expr)
        for i in range(0, len(segments), 2):
            segments[i] = re.sub(
                r"([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)",
                _lookup,
                segments[i],
            )
        return "".join(segments)

    def _eval_boolean(self, expr: str, work_dir: Optional[Path] = None) -> Any:
        """安全求值布尔表达式（只支持比较、逻辑、字面量，不 eval 任意代码）。"""
        expr = expr.strip()
        # 处理 ||
        parts = self._split_top_level(expr, "||")
        if len(parts) > 1:
            return any(self._eval_boolean(p, work_dir=work_dir) for p in parts)
        # 处理 &&
        parts = self._split_top_level(expr, "&&")
        if len(parts) > 1:
            return all(self._eval_boolean(p, work_dir=work_dir) for p in parts)
        e = parts[0].strip()
        if e.startswith("!"):
            return not self._eval_boolean(e[1:], work_dir=work_dir)
        if e.startswith("(") and e.endswith(")"):
            return self._eval_boolean(e[1:-1], work_dir=work_dir)
        # 白名单函数 contains(text, substr)
        contains_val = self._eval_contains(e, work_dir=work_dir)
        if contains_val is not None:
            return contains_val
        # 比较表达式
        return self._eval_comparison(e, work_dir=work_dir)

    def _eval_contains(self, e: str, work_dir: Optional[Path] = None) -> Optional[bool]:
        """求值 `contains(text, substr)`；非该形式返回 None。"""
        e = e.strip()
        if not e.startswith("contains(") or not e.endswith(")"):
            return None
        inner = e[len("contains(") : -1]
        args = self._split_top_level(inner, ",")
        if len(args) != 2:
            raise ValueError(f"contains() 需要 2 个参数: {e}")
        text = self._coerce(args[0].strip(), work_dir=work_dir)
        sub = self._coerce(args[1].strip(), work_dir=work_dir)
        return str(sub) in str(text)

    def _split_top_level(self, expr: str, op: str) -> List[str]:
        """按顶层操作符分割（忽略括号内与引号内的）。"""
        parts: List[str] = []
        depth = 0
        in_quote: Optional[str] = None
        current = ""
        i = 0
        while i < len(expr):
            ch = expr[i]
            if in_quote:
                current += ch
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                current += ch
                i += 1
                continue
            if ch == "(":
                depth += 1
                current += ch
                i += 1
                continue
            if ch == ")":
                depth -= 1
                current += ch
                i += 1
                continue
            if depth == 0 and expr[i : i + len(op)] == op:
                parts.append(current)
                current = ""
                i += len(op)
                continue
            current += ch
            i += 1
        parts.append(current)
        return parts

    def _find_top_level_op(self, expr: str, op: str) -> int:
        """在顶层查找操作符位置（忽略括号与引号内），找不到返回 -1。"""
        depth = 0
        in_quote: Optional[str] = None
        i = 0
        while i < len(expr):
            ch = expr[i]
            if in_quote:
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                i += 1
                continue
            if ch == "(":
                depth += 1
                i += 1
                continue
            if ch == ")":
                depth -= 1
                i += 1
                continue
            if depth == 0 and expr[i : i + len(op)] == op:
                return i
            i += 1
        return -1

    def _eval_comparison(self, e: str, work_dir: Optional[Path] = None) -> bool:
        """求值单个比较表达式（或布尔/数值字面量）。"""
        e = e.strip()
        if e in ("true", "True"):
            return True
        if e in ("false", "False"):
            return False
        if e == "None":
            return False
        # 数值/字符串比较
        for op in ("==", "!=", ">=", "<=", ">", "<"):
            idx = self._find_top_level_op(e, op)
            if idx >= 0:
                left_s = e[:idx].strip()
                right_s = e[idx + len(op) :].strip()
                left = self._coerce(left_s, work_dir=work_dir)
                right = self._coerce(right_s, work_dir=work_dir)
                if op == "==":
                    return bool(left == right)
                if op == "!=":
                    return bool(left != right)
                if op == ">=":
                    return bool(left >= right)
                if op == "<=":
                    return bool(left <= right)
                if op == ">":
                    return bool(left > right)
                if op == "<":
                    return bool(left < right)
        # 无比较符：尝试数值/布尔字面量
        num = self._coerce(e, work_dir=work_dir)
        if isinstance(num, bool):
            return num
        if isinstance(num, (int, float)):
            return num != 0
        return bool(num)

    def _coerce(self, s: str, work_dir: Optional[Path] = None) -> Any:
        """把字面量字符串转为数值/布尔/字符串（用于比较）。

        额外支持白名单函数 `file("相对产物路径")`：惰性读取 work_dir 下产物正文。
        """
        s = s.strip()
        if s in ("true", "True"):
            return True
        if s in ("false", "False"):
            return False
        if s == "None":
            return None
        # 白名单函数 file("...")
        file_match = re.fullmatch(r'file\(\s*"([^"]*)"\s*\)', s)
        if file_match:
            return self._read_artifact_text(file_match.group(1), work_dir)
        # 带引号的字符串
        if (s.startswith('"') and s.endswith('"')) or (
            s.startswith("'") and s.endswith("'")
        ):
            return s[1:-1]
        # 数值
        try:
            if "." in s:
                return float(s)
            return int(s)
        except ValueError:
            return s

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    def _read_status(self, status_file: Path) -> Dict[str, Any]:
        """读取 status_file 内容（JSON），失败返回空 dict。"""
        try:
            if status_file.exists():
                data = json.loads(status_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except (json.JSONDecodeError, OSError):
            pass
        return {}

    def _read_artifact_json(self, artifact_path: Path) -> Dict[str, Any]:
        """若产物为 JSON 对象则读取其内容，否则返回空 dict。

        仅接受顶层为 dict 的 JSON，供 when 表达式引用产物字段。
        """
        try:
            if artifact_path.suffix.lower() != ".json":
                return {}
            data = json.loads(artifact_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, OSError, ValueError):
            pass
        return {}

    def _error(self, msg: str) -> Dict[str, Any]:
        """构造错误返回。"""
        return {"success": False, "stdout": "", "stderr": msg}
