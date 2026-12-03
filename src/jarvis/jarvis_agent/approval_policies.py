# -*- coding: utf-8 -*-
"""插件审批策略注册表（approval_policies 扩展点，Issue #382）。

背景：
    工具执行的安全模型此前只有一档——``before_tool_call`` 回调返回 ``False``
    就拦截，否则放行。插件无法表达「什么操作需要什么级别的审批」：
    ``ls``/``cat`` 应直接放行，``git push``/``rm -rf`` 应每次确认，
    ``curl`` 到外部域名应告警但放行，生产库写操作应强制审批。
    多 Agent 场景下子 Agent 的危险操作主 Agent 也未必能看到。

本扩展点让插件以**声明式**方式提供分级审批策略：

插件 config.yaml 通过 ``approval_policies`` 字段声明策略实现目录：
    approval_policies:
      - "{{plugin_dir}}/policies"

目录内每个 .py 文件（跳过 ``__init__.py``）按以下约定注册：

- 模块级 ``POLICY``：字典，声明策略元数据
    POLICY = {
        "id": "dangerous_shell",        # 策略 ID（缺省用文件名 stem）
        "priority": 100,                # 越小越先求值（缺省 100）
        "match": {"tool": "execute_script"},  # 可选：工具名通配（fnmatch）
        "description": "危险命令每次确认",
    }
- 模块级函数 ``evaluate(tool_name, arguments, ctx) -> dict | None``：
  返回审批决策字典；返回 ``None`` 表示本策略不处理，交给下一个策略。
  决策字典字段：
      {
        "decision": "allow" | "deny" | "ask" | "log_only",
        "reason": "说明",
        "timeout": 60,             # 可选：ask 时的等待秒数
        "escalate_sandbox": True,  # 可选：是否升级到沙箱执行（仅记录）
      }
- 可选 ``register_approval_policies()`` 工厂：返回
  ``(id, evaluate[, priority[, match[, description]]])`` 列表，
  单文件注册多个策略。

执行语义：
1. 策略按 ``priority`` 升序（同优先级按 ID 升序）依次求值；
2. 仅 ``match.tool`` 命中当前工具的策略参与求值（fnmatch 通配，缺省匹配全部）；
3. **fail-closed 汇总**：任一策略返回 ``deny`` 即最终 ``deny``；
   否则任一策略返回 ``ask`` 即最终 ``ask``；否则任一策略返回 ``allow``
   即最终 ``allow``；否则任一策略返回 ``log_only`` 即最终 ``log_only``；
   全部返回 ``None`` 时**不干预**（沿用原有 ``execute_tool_confirm`` 行为）；
4. 策略抛异常、返回非 dict 或 ``decision`` 非法时被隔离（记录后跳过），
   不影响后续策略与主流程；
5. ``ctx`` 至少含 ``agent`` / ``agent_name`` / ``tool_name`` / ``arguments``
   / ``cwd`` / ``session_id`` 等键；
6. **未声明任何插件策略时，行为与引入本扩展点前完全一致**。

与 ``prompt_segments`` / ``context_compressors`` 等扩展点一样遵循可逆效应：
加载时登记到 PluginRegistry，卸载时精确撤销。
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
import types
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional

# 合法决策值（按 fail-closed 强度从强到弱排序）
DECISION_DENY = "deny"
DECISION_ASK = "ask"
DECISION_ALLOW = "allow"
DECISION_LOG_ONLY = "log_only"

VALID_DECISIONS = (
    DECISION_DENY,
    DECISION_ASK,
    DECISION_ALLOW,
    DECISION_LOG_ONLY,
)

# 汇总优先级：越靠前越强（deny > ask > allow > log_only）
_DECISION_STRENGTH = {
    DECISION_DENY: 0,
    DECISION_ASK: 1,
    DECISION_ALLOW: 2,
    DECISION_LOG_ONLY: 3,
}

# ask 决策的默认等待秒数（策略未声明 timeout 时使用）
DEFAULT_ASK_TIMEOUT = 60.0


@dataclass
class ApprovalPolicy:
    """插件注册的审批策略定义。"""

    id: str
    evaluate: Callable[[str, Dict[str, Any], Dict[str, Any]], Optional[Dict[str, Any]]]
    priority: int = 100
    match: Dict[str, Any] = field(default_factory=dict)
    description: str = ""
    plugin: Optional[str] = None

    def matches_tool(self, tool_name: str) -> bool:
        """判断本策略是否匹配给定工具名。

        ``match.tool`` 支持字符串或字符串列表，元素可用 ``fnmatch`` 通配
        （如 ``mcp_*``）；未声明或为空列表时匹配全部工具。
        """
        patterns = (self.match or {}).get("tool")
        if isinstance(patterns, str):
            patterns = [patterns]
        if not isinstance(patterns, (list, tuple)):
            return True
        cleaned = [str(p).strip() for p in patterns if str(p).strip()]
        if not cleaned:
            return True
        target = str(tool_name or "")
        if not target:
            return False
        return any(fnmatch.fnmatchcase(target, pattern) for pattern in cleaned)


class ApprovalPolicyRegistry:
    """插件审批策略注册表（进程内全局单例）。

    维护「策略 ID -> ApprovalPolicy」映射，提供注册、查询、撤销、目录加载
    与审批决策求值接口。
    """

    _instance: Optional["ApprovalPolicyRegistry"] = None

    def __init__(self) -> None:
        self._policies: Dict[str, ApprovalPolicy] = {}
        # 策略 ID -> 来源插件名（可逆效应，供卸载撤销）
        self._plugin_policy_sources: Dict[str, str] = {}

    @classmethod
    def instance(cls) -> "ApprovalPolicyRegistry":
        """获取全局单例。"""
        if cls._instance is None:
            cls._instance = ApprovalPolicyRegistry()
        return cls._instance

    # ------------------------------------------------------------------
    # 注册 / 撤销
    # ------------------------------------------------------------------
    def register(
        self,
        policy_id: str,
        evaluate: Callable[
            [str, Dict[str, Any], Dict[str, Any]], Optional[Dict[str, Any]]
        ],
        priority: int = 100,
        match: Optional[Dict[str, Any]] = None,
        description: str = "",
        plugin: Optional[str] = None,
    ) -> None:
        """注册单个审批策略。

        参数:
            policy_id: 策略 ID（需全局唯一，重名后者覆盖前者）
            evaluate: 求值函数，签名 ``evaluate(tool_name, arguments, ctx)``
            priority: 求值顺序，小的先试
            match: 匹配条件字典，支持 ``{"tool": "execute_script"}``
            description: 策略描述
            plugin: 来源插件名（可逆效应来源追踪）
        """
        try:
            priority_int = int(priority)
        except (TypeError, ValueError):
            priority_int = 100
        self._policies[policy_id] = ApprovalPolicy(
            id=policy_id,
            evaluate=evaluate,
            priority=priority_int,
            match=dict(match or {}),
            description=description,
            plugin=plugin,
        )
        if plugin:
            self._plugin_policy_sources[policy_id] = plugin

    def unregister(self, policy_id: str) -> bool:
        """撤销单个策略。"""
        if policy_id not in self._policies:
            return False
        del self._policies[policy_id]
        self._plugin_policy_sources.pop(policy_id, None)
        return True

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, policy_id: str) -> Optional[ApprovalPolicy]:
        """按策略 ID 查询。"""
        return self._policies.get(policy_id)

    def has_policies(self) -> bool:
        """是否存在任何已注册策略。"""
        return bool(self._policies)

    def list_policies(self) -> List[Dict[str, Any]]:
        """列出全部已注册策略的可序列化信息（按优先级排序）。"""
        return [
            {
                "id": policy.id,
                "priority": policy.priority,
                "match": dict(policy.match),
                "description": policy.description,
                "plugin": policy.plugin,
            }
            for policy in self._sorted_policies()
        ]

    def get_plugin_policies(self, plugin: str) -> List[str]:
        """返回指定插件注册的策略 ID 列表。"""
        return sorted(
            pid for pid, src in self._plugin_policy_sources.items() if src == plugin
        )

    def _sorted_policies(self) -> List[ApprovalPolicy]:
        """按 priority 升序、ID 升序排列，保证确定性。"""
        return sorted(self._policies.values(), key=lambda p: (p.priority, p.id))

    def _candidates(self, tool_name: str) -> List[ApprovalPolicy]:
        """返回匹配当前工具的策略（已排序）。"""
        return [p for p in self._sorted_policies() if p.matches_tool(tool_name)]

    # ------------------------------------------------------------------
    # 审批求值
    # ------------------------------------------------------------------
    def evaluate(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """按优先级依次求值插件审批策略，返回 fail-closed 汇总后的决策。

        参数:
            tool_name: 工具名
            arguments: 工具参数
            ctx: 求值上下文（至少含 ``agent`` 等键）

        返回:
            Optional[Dict[str, Any]]: 汇总后的决策字典（含 ``decision`` /
            ``reason`` / ``timeout`` / ``escalate_sandbox`` / ``policy`` 键）；
            无策略命中或全部返回 ``None`` 时返回 ``None``（不干预）。
        """
        if not self._policies:
            return None
        from jarvis.jarvis_utils.output import PrettyOutput

        context: Dict[str, Any] = dict(ctx or {})
        context.setdefault("tool_name", tool_name)
        context.setdefault("arguments", arguments or {})

        best: Optional[Dict[str, Any]] = None
        for policy in self._candidates(tool_name):
            try:
                raw = policy.evaluate(tool_name, dict(arguments or {}), context)
            except Exception as e:
                PrettyOutput.auto_print(f"⚠ 审批策略 {policy.id} 执行失败，已跳过: {e}")
                continue
            if raw is None:
                continue
            normalized = self._normalize_decision(raw, policy.id)
            if normalized is None:
                PrettyOutput.auto_print(
                    f"⚠ 审批策略 {policy.id} 返回值非法"
                    f"（期望含合法 decision 的字典，实际 {type(raw).__name__}），已跳过"
                )
                continue
            if (
                best is None
                or _DECISION_STRENGTH[normalized["decision"]]
                < (_DECISION_STRENGTH[best["decision"]])
            ):
                best = normalized
            # deny 已是最强决策，无需继续求值
            if best["decision"] == DECISION_DENY:
                break
        return best

    @staticmethod
    def _normalize_decision(raw: Any, policy_id: str) -> Optional[Dict[str, Any]]:
        """规范化策略返回的决策字典；非法时返回 ``None``。"""
        if not isinstance(raw, dict):
            return None
        decision = str(raw.get("decision") or "").strip().lower()
        if decision not in VALID_DECISIONS:
            return None
        timeout: Optional[float]
        try:
            timeout = None if raw.get("timeout") is None else float(raw.get("timeout"))
        except (TypeError, ValueError):
            timeout = None
        if timeout is not None and timeout <= 0:
            timeout = None
        return {
            "decision": decision,
            "reason": str(raw.get("reason") or ""),
            "timeout": timeout,
            "escalate_sandbox": bool(raw.get("escalate_sandbox", False)),
            "policy": policy_id,
        }

    # ------------------------------------------------------------------
    # 目录加载（approval_policies 扩展点）
    # ------------------------------------------------------------------
    @staticmethod
    def _infer_source_plugin(directory: str) -> Optional[str]:
        """从策略目录路径反推来源插件名（可逆效应来源追踪）。"""
        try:
            normalized = directory.replace("\\", "/")
            marker = "/plugins/"
            if marker in normalized:
                return normalized.split(marker, 1)[1].split("/", 1)[0]
        except Exception:
            pass
        return None

    @staticmethod
    def _unique_module_name(plugin_name: Optional[str], file_path: str) -> str:
        """为策略源文件构造唯一模块名，避免跨插件同名文件缓存碰撞。"""
        safe_plugin = re.sub(r"\W+", "_", plugin_name or "plugin")
        safe_stem = re.sub(
            r"\W+",
            "_",
            os.path.splitext(os.path.basename(file_path))[0] or "policy",
        )
        return f"jarvis_approval_policy_{safe_plugin}_{safe_stem}"

    @staticmethod
    def _load_module_from_file(file_path: str, module_name: str) -> Any:
        """从文件路径加载 Python 模块（不依赖 sys.path / 顶层模块名）。

        直接读取源码编译执行，**不读写 ``__pycache__`` 字节码缓存**：
        插件升级/文件改写后若 mtime+size 恰好未变（或文件系统时间精度不足），
        importlib 会命中旧 ``.pyc``，导致重载仍拿到旧实现。

        参数:
            file_path: 策略源文件路径
            module_name: 注入 ``sys.modules`` 的模块名

        返回:
            Any: 已执行的模块对象
        """
        with open(file_path, "r", encoding="utf-8") as f:
            source = f.read()
        module = types.ModuleType(module_name)
        module.__file__ = file_path
        # 覆盖 sys.modules 中的旧条目，保证模块内自引用拿到新对象
        sys.modules[module_name] = module
        try:
            code = compile(source, file_path, "exec")
            # 加载插件/用户提供的 Python 模块（功能本身即执行源码），非不可信输入
            exec(code, module.__dict__)  # nosec B102
        except Exception:
            sys.modules.pop(module_name, None)
            raise
        return module

    def load_plugin_policies(self) -> None:
        """从插件声明的策略目录加载审批策略。

        加载成功后登记到 PluginRegistry（可逆效应），供卸载时精确撤销。
        单个模块加载失败仅告警，不影响其他模块。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry
        from jarvis.jarvis_utils.config import get_plugin_approval_policy_dirs
        from jarvis.jarvis_utils.output import PrettyOutput

        registry = PluginRegistry.instance()
        for directory in get_plugin_approval_policy_dirs():
            if (
                not directory
                or not os.path.exists(directory)
                or not os.path.isdir(directory)
            ):
                continue
            source_plugin = self._infer_source_plugin(directory)
            for filename in sorted(os.listdir(directory)):
                if not filename.endswith(".py") or filename.startswith("__"):
                    continue
                file_path = os.path.join(directory, filename)
                module_name = self._unique_module_name(source_plugin, file_path)
                try:
                    module = self._load_module_from_file(file_path, module_name)
                    registered = self._register_from_module(
                        module, filename[:-3], source_plugin
                    )
                    if source_plugin and registered:
                        registry.register_approval_policies(source_plugin, registered)
                except Exception as e:
                    PrettyOutput.auto_print(f"⚠ 从 {file_path} 加载审批策略失败: {e}")

    def _register_from_module(
        self,
        module: Any,
        module_name: str,
        source_plugin: Optional[str],
    ) -> List[str]:
        """从单个模块注册策略，返回注册的策略 ID 列表。"""
        from jarvis.jarvis_utils.output import PrettyOutput

        registered: List[str] = []

        # 工厂方法：register_approval_policies() 返回
        # (id, evaluate[, priority[, match[, description]]]) 列表
        factory = getattr(module, "register_approval_policies", None)
        if callable(factory):
            try:
                for entry in factory() or []:
                    policy_id, evaluate, priority, match, description = (
                        self._normalize_factory_entry(entry)
                    )
                    if policy_id and callable(evaluate):
                        self.register(
                            policy_id,
                            evaluate,
                            priority=priority,
                            match=match,
                            description=description,
                            plugin=source_plugin,
                        )
                        registered.append(policy_id)
            except Exception as e:
                PrettyOutput.auto_print(
                    f"⚠ 审批策略模块 {module_name} 工厂执行失败: {e}"
                )
            return registered

        # 单策略：POLICY 字典 + evaluate(tool_name, arguments, ctx) 函数
        evaluate = getattr(module, "evaluate", None)
        policy_meta = getattr(module, "POLICY", None)
        if not callable(evaluate) or not isinstance(policy_meta, dict):
            PrettyOutput.auto_print(
                f"⚠ 审批策略模块 {module_name} 未定义 evaluate 函数与 POLICY 字典"
                f"（或 register_approval_policies 工厂），已跳过"
            )
            return registered

        policy_id = str(policy_meta.get("id") or module_name)
        priority = policy_meta.get("priority", 100)
        match = policy_meta.get("match")
        description = str(policy_meta.get("description") or "")
        self.register(
            policy_id,
            evaluate,
            priority=priority,
            match=match if isinstance(match, dict) else None,
            description=description,
            plugin=source_plugin,
        )
        registered.append(policy_id)
        return registered

    @staticmethod
    def _normalize_factory_entry(entry: Any):
        """规范化工厂返回的单个条目
        ``(id, evaluate[, priority[, match[, description]]])``。
        """
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return None, None, 100, None, ""
        policy_id = entry[0]
        evaluate = entry[1]
        priority = entry[2] if len(entry) > 2 else 100
        match = entry[3] if len(entry) > 3 else None
        description = entry[4] if len(entry) > 4 else ""
        return (
            policy_id,
            evaluate,
            priority,
            match if isinstance(match, dict) else None,
            description,
        )

    # ------------------------------------------------------------------
    # 插件变更重载
    # ------------------------------------------------------------------
    def unregister_policies_by_plugin(self, plugin: str) -> int:
        """撤销指定插件注册的全部策略（可逆效应）。

        返回被撤销的策略数量。
        """
        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        count = 0
        for policy_id in self.get_plugin_policies(plugin):
            if self.unregister(policy_id):
                count += 1
        registry.clear_approval_policies(plugin)
        return count

    def reload_plugin_policies(self) -> None:
        """插件变更后免重启重载插件审批策略（approval_policies 扩展点）。

        先撤销当前已注册的全部插件策略，再按最新配置重新加载，使插件安装/
        卸载/升级后的策略声明立即生效。失败仅告警，不阻断调用方。
        """
        from jarvis.jarvis_utils.output import PrettyOutput

        # 按策略自身的来源插件撤销（而非查 PluginRegistry 登记）：
        # 加载时会先清空并重建登记，若按登记撤销，重载前已存在的策略会漏撤，
        # 导致旧策略（旧代码）残留、新策略被同名覆盖后仍指向旧实现。
        plugins = set(self._plugin_policy_sources.values())
        for plugin_name in sorted(plugins):
            try:
                self.unregister_policies_by_plugin(plugin_name)
            except Exception as e:
                PrettyOutput.auto_print(f"⚠ 撤销插件 {plugin_name} 的审批策略失败: {e}")
        try:
            self.load_plugin_policies()
        except Exception as e:
            PrettyOutput.auto_print(f"⚠ 重载审批策略失败: {e}")

    def clear(self) -> None:
        """清空全部登记（主要用于测试隔离）。"""
        self._policies.clear()
        self._plugin_policy_sources.clear()


# ----------------------------------------------------------------------
# 执行点接入辅助
# ----------------------------------------------------------------------
def _build_eval_context(
    agent: Any, tool_name: str, arguments: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """构造传给策略 ``evaluate`` 的上下文（``ctx``）。

    策略实现可据此判断工作目录、会话、Agent 名等环境信息；缺失字段一律
    降级为空值，保证策略侧不会因上下文缺键而异常。
    """
    ctx: Dict[str, Any] = {
        "agent": agent,
        "tool_name": tool_name,
        "arguments": dict(arguments or {}),
    }
    try:
        ctx["agent_name"] = str(getattr(agent, "name", "") or "")
    except Exception:
        ctx["agent_name"] = ""
    try:
        ctx["cwd"] = os.getcwd()
    except Exception:
        ctx["cwd"] = ""
    try:
        ctx["session_id"] = str(getattr(agent, "session_id", "") or "")
    except Exception:
        ctx["session_id"] = ""
    try:
        ctx["non_interactive"] = bool(getattr(agent, "non_interactive", False))
    except Exception:
        ctx["non_interactive"] = False
    return ctx


def _audit_decision(
    agent: Any, tool_name: str, decision: Dict[str, Any], phase: str
) -> None:
    """把审批决策写入审计日志（``log_only`` 与所有非 allow 决策均记录）。

    审计默认关闭时零开销（``_audit_log`` 内部短路）；异常一律吞掉，
    审计失败不得影响工具执行。
    """
    logger = getattr(agent, "_audit_log", None)
    if not callable(logger):
        return
    try:
        logger(
            "tool_approval",
            tool_name=tool_name,
            decision=decision.get("decision"),
            policy=decision.get("policy"),
            reason=decision.get("reason"),
            escalate_sandbox=decision.get("escalate_sandbox", False),
            phase=phase,
        )
    except Exception:
        pass


def _ask_user(
    agent: Any, tool_name: str, decision: Dict[str, Any], timeout: float
) -> bool:
    """就 ``ask`` 决策向用户确认；超时或异常一律按拒绝（fail-closed）。

    交互路径：
    - 网关/前端：``user_confirm`` 走 Gateway 确认流程，``timeout`` 经
      ``GatewayConfirmRequest.metadata`` 透传，超时抛
      ``InputProviderTimeoutError``，此处捕获后返回 False；
    - 终端：本地输入无超时语义，用户不确认即拒绝；
    - 非交互模式：``user_confirm`` 返回默认值 False（拒绝）。
    """
    from jarvis.jarvis_utils.input import user_confirm

    reason = str(decision.get("reason") or "").strip()
    tip = f"工具 {tool_name} 需要审批"
    if reason:
        tip = f"{tip}：{reason}"
    try:
        return bool(user_confirm(tip + "，是否允许执行？", False, timeout=timeout))
    except Exception:
        # 超时（InputProviderTimeoutError）或其它异常：fail-closed 拒绝
        return False


def evaluate_tool_approval(
    agent: Any,
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    phase: str = "execute",
) -> Optional[Dict[str, Any]]:
    """在工具执行前求值插件审批策略（无策略时零开销直接返回 None）。

    该函数只做「求值 + 审计」，不改变执行流程；调用方按返回的
    ``decision`` 字段分流：
    - ``deny``：拒绝执行；
    - ``ask``：调用 :func:`resolve_ask_decision` 向用户确认；
    - ``allow``：直接放行；
    - ``log_only``：放行并已写审计。

    参数:
        agent: Agent 实例（可为 None，此时不做审计）
        tool_name: 工具名
        arguments: 工具参数
        phase: 求值阶段标记（写入审计，便于区分文本/原生协议）

    返回:
        Optional[Dict[str, Any]]: 决策字典；无策略或全部返回 None 时返回 None。
    """
    registry = ApprovalPolicyRegistry.instance()
    if not registry.has_policies():
        return None
    decision = registry.evaluate(
        tool_name, arguments, _build_eval_context(agent, tool_name, arguments)
    )
    if decision is None:
        return None
    if decision.get("decision") != DECISION_ALLOW:
        _audit_decision(agent, tool_name, decision, phase)
    return decision


def resolve_ask_decision(agent: Any, tool_name: str, decision: Dict[str, Any]) -> bool:
    """处理 ``ask`` 决策：向用户确认，超时/拒绝/异常均按 deny（fail-closed）。

    返回:
        bool: 用户确认允许返回 True，否则 False。
    """
    timeout = decision.get("timeout")
    if timeout is None:
        timeout = DEFAULT_ASK_TIMEOUT
    allowed = _ask_user(agent, tool_name, decision, float(timeout))
    if not allowed:
        denied = dict(decision)
        denied["decision"] = DECISION_DENY
        denied["reason"] = (
            str(decision.get("reason") or "") + "（用户拒绝或确认超时）"
        ).strip()
        _audit_decision(agent, tool_name, denied, "ask_timeout_or_denied")
    return allowed


__all__ = [
    "DEFAULT_ASK_TIMEOUT",
    "DECISION_ALLOW",
    "DECISION_ASK",
    "DECISION_DENY",
    "DECISION_LOG_ONLY",
    "VALID_DECISIONS",
    "ApprovalPolicy",
    "ApprovalPolicyRegistry",
    "evaluate_tool_approval",
    "resolve_ask_decision",
]
