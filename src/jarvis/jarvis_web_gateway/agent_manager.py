# -*- coding: utf-8 -*-
"""Agent Manager：管理 Agent 生命周期。

负责创建、停止、监控 Agent 子进程，分配和管理端口。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional
from typing import Union

from jarvis.jarvis_utils.config import get_data_dir
from jarvis.jarvis_utils.exception_utils import save_exception
from jarvis.jarvis_utils.utils import _is_process_alive
import jarvis.jarvis_utils.globals as jglobals


class AgentInfo:
    """Agent 信息。"""

    def __init__(
        self,
        agent_id: str,
        agent_type: str,
        pid: int,
        port: int,
        working_dir: str,
        process: Optional[subprocess.Popen],
        name: Optional[str] = None,
        llm_group: str = "default",
        worktree: bool = False,
        node_id: str = "master",
        quick_mode: bool = False,
        restore_session: Optional[Union[bool, str]] = None,
        no_interaction_mode: bool = False,
        proxy_node: Optional[str] = None,
        owner_id: Optional[str] = None,
        access_acl: Optional[Dict[str, List[str]]] = None,
        tool_group: str = "default",
        config_file: Optional[str] = None,
        task: Optional[str] = None,
        additional_args: Optional[Dict[str, Any]] = None,
        system_prompt: Optional[str] = None,
        tool_allow: Optional[str] = None,
        tool_deny: Optional[str] = None,
        rule_allow: Optional[str] = None,
        rule_deny: Optional[str] = None,
    ) -> None:
        self.agent_id = agent_id
        self.agent_type = agent_type
        self.name = name
        self.pid = pid
        self.port = port
        self.working_dir = os.path.abspath(os.path.expanduser(working_dir))
        self.process = process
        self.llm_group = llm_group
        self.worktree = worktree
        self.quick_mode = quick_mode
        self.restore_session = restore_session
        self.no_interaction_mode = no_interaction_mode
        self.proxy_node = proxy_node
        self.status = "running"
        self.node_id = node_id
        self.owner_id = owner_id
        self.access_acl = access_acl or {}
        self.tool_group = tool_group
        self.config_file = config_file
        self.task = task
        self.additional_args = additional_args
        # 高级选项（创建后透传给子进程 CLI 参数）
        self.system_prompt = system_prompt
        self.tool_allow = tool_allow
        self.tool_deny = tool_deny
        self.rule_allow = rule_allow
        self.rule_deny = rule_deny
        self.created_at = datetime.now().isoformat()
        self._monitor_task: Optional[asyncio.Task] = None

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典。"""
        return {
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "name": self.name,
            "pid": self.pid,
            "port": self.port,
            "status": self.status,
            "working_dir": self.working_dir,
            "llm_group": self.llm_group,
            "worktree": self.worktree,
            "quick_mode": self.quick_mode,
            "restore_session": self.restore_session,
            "no_interaction_mode": self.no_interaction_mode,
            "proxy_node": self.proxy_node,
            "node_id": self.node_id,
            "owner_id": self.owner_id,
            "access_acl": self.access_acl,
            "tool_group": self.tool_group,
            "config_file": self.config_file,
            "task": self.task,
            "additional_args": self.additional_args,
            "system_prompt": self.system_prompt,
            "tool_allow": self.tool_allow,
            "tool_deny": self.tool_deny,
            "rule_allow": self.rule_allow,
            "rule_deny": self.rule_deny,
            "created_at": self.created_at,
        }


class AgentManager:
    """Agent 管理器：管理 Agent 子进程和端口。"""

    # Agent 入口文件路径
    AGENT_ENTRY_POINTS = {
        "agent": "jvs",
        "code_agent": "jca",
    }

    # 随机端口范围
    PORT_RANGE = (10000, 65535)

    # Agent 列表持久化文件路径
    PERSISTENCE_FILE = Path(get_data_dir()) / "gateway" / ".jarvis_agents.json"

    def __init__(
        self, on_status_change: Optional[Callable[[str, str, Any], None]] = None
    ) -> None:
        """初始化 AgentManager。

        Args:
            on_status_change: 状态变更回调函数
        """
        self._agents: Dict[str, AgentInfo] = {}
        self._on_status_change = on_status_change
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None

        # 加载已保存的 Agent 列表
        self._load_agents()

    def set_event_loop(self, event_loop: asyncio.AbstractEventLoop) -> None:
        """绑定用于监控任务的主事件循环。"""
        self._event_loop = event_loop

    def _get_agent_entry_points(self) -> Dict[str, str]:
        """合并内置与插件注册的 Agent 类型入口点（agent_types 扩展点）。

        内置类型（agent/code_agent）优先，插件类型不覆盖内置（安全）。
        """
        entry_points = dict(self.AGENT_ENTRY_POINTS)
        try:
            from jarvis.jarvis_web_gateway.agent_types import AgentTypeRegistry

            for agent_type in AgentTypeRegistry.instance().list_agent_types():
                name = agent_type["name"]
                if name in entry_points:
                    continue  # 内置优先，插件不覆盖
                entry_points[name] = agent_type["entry_point"]
        except Exception:
            pass
        return entry_points

    def _get_agent_type_spec(self, agent_type: str) -> Optional[Dict[str, Any]]:
        """返回扩展 Agent 类型（插件/主配置声明）的完整 spec（含 args/env）。

        内置类型（agent/code_agent）无 spec，返回 None。
        """
        try:
            from jarvis.jarvis_web_gateway.agent_types import AgentTypeRegistry

            for item in AgentTypeRegistry.instance().list_agent_types():
                if item["name"] == agent_type:
                    return item
        except Exception:
            pass
        return None

    def create_agent(
        self,
        agent_type: str,
        working_dir: str,
        name: Optional[str] = None,
        llm_group: str = "default",
        tool_group: str = "default",
        config_file: Optional[str] = None,
        task: Optional[str] = None,
        additional_args: Optional[Dict[str, Any]] = None,
        auth_token: Optional[str] = None,
        worktree: bool = False,
        node_id: str = "master",
        quick_mode: bool = False,
        restore_session: Optional[Union[bool, str]] = None,
        no_interaction_mode: bool = False,
        proxy_node: Optional[str] = None,
        owner_id: Optional[str] = None,
        access_acl: Optional[Dict[str, List[str]]] = None,
        system_prompt: Optional[str] = None,
        tool_allow: Optional[str] = None,
        tool_deny: Optional[str] = None,
        rule_allow: Optional[str] = None,
        rule_deny: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建 Agent。

        Args:
            agent_type: Agent 类型 ("agent" 或 "code_agent")
            working_dir: 工作目录
            name: Agent 名称（可选，用于标识）
            llm_group: LLM 模型组
            tool_group: 工具组
            config_file: 配置文件路径
            task: 任务描述（仅对 code_agent 有效）
            additional_args: 额外参数
            auth_token: 认证 Token，将通过环境变量传递给 Agent
            worktree: 是否为 code_agent 启用 git worktree 模式
            quick_mode: 是否启用极速模式
            restore_session: 是否启动时恢复会话
            no_interaction_mode: 是否启用无交互模式（启用时必须提供 task）
            owner_id: 创建者用户ID
            system_prompt: 覆盖 Agent 的 system_prompt（高级选项）
            tool_allow/tool_deny: 工具白/黑名单（逗号分隔，高级选项）
            rule_allow/rule_deny: 规则白/黑名单（逗号分隔，高级选项）

        Returns:
            Agent 信息字典

        Raises:
            ValueError: 参数无效
            RuntimeError: 启动失败
        """
        # 验证 agent_type
        entry_points = self._get_agent_entry_points()
        if agent_type not in entry_points:
            raise ValueError(
                f"Invalid agent_type: {agent_type}, "
                f"must be one of {list(entry_points.keys())}"
            )

        # 展开工作目录中的 ~ 符号并转为绝对路径
        working_dir = os.path.abspath(os.path.expanduser(working_dir))

        # 验证工作目录：不存在则尝试创建，创建失败则回退到用户主目录
        if not os.path.isdir(working_dir):
            try:
                os.makedirs(working_dir, exist_ok=True)
                logging.getLogger(__name__).info(
                    f"Created working directory: {working_dir}"
                )
            except Exception as e:
                fallback_dir = os.path.expanduser("~")
                logging.getLogger(__name__).warning(
                    f"Failed to create working directory '{working_dir}': {e}. "
                    f"Falling back to home directory: {fallback_dir}"
                )
                working_dir = fallback_dir

        # 生成唯一 ID
        agent_id = str(uuid.uuid4())

        # 分配端口
        port = self._allocate_port()
        if port is None:
            raise RuntimeError("No available port")

        # 验证无交互模式：必须提供 task
        if no_interaction_mode and not task:
            raise ValueError("no_interaction_mode is enabled but task is not provided")

        # 构建命令行参数
        cmd = self._build_command(
            agent_type=agent_type,
            port=port,
            llm_group=llm_group,
            tool_group=tool_group,
            config_file=config_file,
            task=task,
            additional_args=additional_args,
            worktree=worktree,
            quick_mode=quick_mode,
            restore_session=restore_session,
            no_interaction_mode=no_interaction_mode,
            proxy_node=proxy_node,
            agent_id=agent_id,
            system_prompt=system_prompt,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            rule_allow=rule_allow,
            rule_deny=rule_deny,
        )

        # 准备环境变量（包含认证 Token）
        env = os.environ.copy()
        if auth_token:
            env["JARVIS_AUTH_TOKEN"] = auth_token
        # 告知 Agent 网关记录的模型组，便于 Agent 在记录为 default 时上报真实生效模型组
        env["JARVIS_LLM_GROUP"] = llm_group
        # 告知 Agent 它所属的节点 ID，便于 Agent 主动上报配置变更时携带归属节点
        env["JARVIS_NODE_ID"] = node_id or ""
        # 扩展 Agent 类型（插件/主配置声明）声明的环境变量（不覆盖上面已注入的）
        agent_type_spec = self._get_agent_type_spec(agent_type)
        if agent_type_spec:
            for key, value in (agent_type_spec.get("env") or {}).items():
                env.setdefault(str(key), str(value))

        # 启动子进程（不重定向 stdin/stdout/stderr，允许 TTY 环境）
        try:
            process = self._spawn_agent_process(cmd, working_dir, env)
        except Exception as e:
            raise RuntimeError(f"Failed to start agent: {e}")

        # 创建 AgentInfo
        agent_info = AgentInfo(
            agent_id=agent_id,
            agent_type=agent_type,
            pid=process.pid,
            port=port,
            working_dir=working_dir,
            process=process,
            name=name,
            llm_group=llm_group,
            worktree=worktree,
            node_id=node_id,
            quick_mode=quick_mode,
            restore_session=restore_session,
            no_interaction_mode=no_interaction_mode,
            proxy_node=proxy_node,
            owner_id=owner_id,
            access_acl=access_acl,
            tool_group=tool_group,
            config_file=config_file,
            task=task,
            additional_args=additional_args,
            system_prompt=system_prompt,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            rule_allow=rule_allow,
            rule_deny=rule_deny,
        )

        # 保存到内存
        self._agents[agent_id] = agent_info

        # 保存到持久化文件
        self._save_agents()

        # 启动监控任务
        monitor_loop = self._event_loop
        if monitor_loop is None:
            monitor_loop = asyncio.get_running_loop()

        if not monitor_loop.is_running():
            raise RuntimeError("AgentManager event loop is not running")

        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if monitor_loop is current_loop:
            agent_info._monitor_task = monitor_loop.create_task(
                self._monitor_agent(agent_id)
            )
        else:
            monitor_loop.call_soon_threadsafe(
                self._attach_monitor_task,
                agent_id,
            )

        # 返回信息
        return agent_info.to_dict()

    def _attach_monitor_task(self, agent_id: str) -> None:
        """在已绑定的事件循环中附加监控任务。"""
        agent_info = self._agents.get(agent_id)
        if agent_info is None:
            return
        agent_info._monitor_task = asyncio.create_task(self._monitor_agent(agent_id))

    def create_agent_threadsafe(
        self,
        agent_type: str,
        working_dir: str,
        name: Optional[str] = None,
        llm_group: str = "default",
        tool_group: str = "default",
        config_file: Optional[str] = None,
        task: Optional[str] = None,
        additional_args: Optional[Dict[str, Any]] = None,
        auth_token: Optional[str] = None,
        worktree: bool = False,
        proxy_node: Optional[str] = None,
        owner_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        tool_allow: Optional[str] = None,
        tool_deny: Optional[str] = None,
        rule_allow: Optional[str] = None,
        rule_deny: Optional[str] = None,
    ) -> Dict[str, Any]:
        """在线程环境中安全地创建 Agent。"""
        if self._event_loop is None:
            raise RuntimeError("AgentManager event loop is not set")

        future = asyncio.run_coroutine_threadsafe(
            self._create_agent_async(
                agent_type=agent_type,
                working_dir=working_dir,
                name=name,
                llm_group=llm_group,
                tool_group=tool_group,
                config_file=config_file,
                task=task,
                additional_args=additional_args,
                auth_token=auth_token,
                worktree=worktree,
                proxy_node=proxy_node,
                owner_id=owner_id,
                system_prompt=system_prompt,
                tool_allow=tool_allow,
                tool_deny=tool_deny,
                rule_allow=rule_allow,
                rule_deny=rule_deny,
            ),
            self._event_loop,
        )
        return future.result()

    async def _create_agent_async(
        self,
        agent_type: str,
        working_dir: str,
        name: Optional[str] = None,
        llm_group: str = "default",
        tool_group: str = "default",
        config_file: Optional[str] = None,
        task: Optional[str] = None,
        additional_args: Optional[Dict[str, Any]] = None,
        auth_token: Optional[str] = None,
        worktree: bool = False,
        proxy_node: Optional[str] = None,
        owner_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        tool_allow: Optional[str] = None,
        tool_deny: Optional[str] = None,
        rule_allow: Optional[str] = None,
        rule_deny: Optional[str] = None,
    ) -> Dict[str, Any]:
        """在事件循环上下文中创建 Agent。"""
        return self.create_agent(
            agent_type=agent_type,
            working_dir=working_dir,
            name=name,
            llm_group=llm_group,
            tool_group=tool_group,
            config_file=config_file,
            task=task,
            additional_args=additional_args,
            auth_token=auth_token,
            worktree=worktree,
            proxy_node=proxy_node,
            owner_id=owner_id,
            system_prompt=system_prompt,
            tool_allow=tool_allow,
            tool_deny=tool_deny,
            rule_allow=rule_allow,
            rule_deny=rule_deny,
        )

    def stop_agent(self, agent_id: str) -> Dict[str, Any]:
        """停止 Agent。

        Args:
            agent_id: Agent ID

        Returns:
            停止结果

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent not found: {agent_id}")

        agent_info = self._agents[agent_id]

        # 发送 SIGTERM
        if agent_info.process is not None:
            agent_info.process.terminate()

            # 等待进程退出（最多 10 秒）
            try:
                agent_info.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # 强制杀死进程
                agent_info.process.kill()
                agent_info.process.wait()
        elif agent_info.pid:
            # 进程对象为 None 时，通过 PID 杀进程
            try:
                os.kill(agent_info.pid, signal.SIGTERM)
            except ProcessLookupError:
                # 进程已不存在
                pass

        # 取消监控任务
        if agent_info._monitor_task:
            agent_info._monitor_task.cancel()

        # 更新状态
        agent_info.status = "stopped"

        # 保留在内存中（不删除），以便重启后恢复历史记录
        # del self._agents[agent_id]

        # 更新持久化文件
        self._save_agents()

        # 通知状态变更
        if self._on_status_change:
            self._on_status_change(agent_id, "stopped", agent_info.to_dict())

        return {"agent_id": agent_id, "status": "stopped"}

    def delete_agent(self, agent_id: str) -> Dict[str, Any]:
        """删除 Agent。

        Args:
            agent_id: Agent ID

        Returns:
            删除结果

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent not found: {agent_id}")

        agent_info = self._agents[agent_id]

        # 如果正在运行，先停止
        if agent_info.status == "running":
            if agent_info.process is not None:
                agent_info.process.terminate()

                # 等待进程退出（最多 10 秒）
                try:
                    agent_info.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    # 强制杀死进程
                    agent_info.process.kill()
                    agent_info.process.wait()
            elif agent_info.pid:
                # 进程对象为 None 时，通过 PID 杀进程
                try:
                    os.kill(agent_info.pid, signal.SIGTERM)
                except ProcessLookupError:
                    # 进程已不存在
                    pass

        # 取消监控任务
        if agent_info._monitor_task:
            agent_info._monitor_task.cancel()

        # 从内存中删除
        del self._agents[agent_id]

        # 更新持久化文件
        self._save_agents()

        # 通知状态变更
        if self._on_status_change:
            self._on_status_change(agent_id, "deleted", None)

        return {"agent_id": agent_id, "status": "deleted"}

    def _save_agent_session(self, agent_id: str, agent_info: AgentInfo) -> Optional[str]:
        """代理到 Agent 进程的 /sessions/save 接口保存会话。

        保存失败仅记录 warning，不阻断后续流程（返回 None）。
        """
        session_file = None
        try:
            import urllib.request

            req = urllib.request.Request(
                f"http://127.0.0.1:{agent_info.port}/sessions/save",
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:  # nosec B310 - 固定本机 127.0.0.1 URL，非用户可控
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("success"):
                    session_file = data.get("session_file")
        except Exception as e:
            # 保存失败不阻断后续流程，仅跳过会话恢复
            logging.getLogger(__name__).warning(
                f"Failed to save session for agent {agent_id}: {e}"
            )
        return session_file

    def _clone_session_file_for_fork(self, session_file: str) -> str:
        """为 fork 出的新 Agent 复制一份独立的会话文件。

        原 Agent 与新 Agent 若共享同一会话文件，后续各自 save_session 会互相覆盖。
        这里把原会话文件复制为同目录下的独立副本（文件名带 -fork 与唯一后缀），
        新 Agent 从副本恢复，从此各写各的文件。
        复制失败时回退返回原路径（不阻断 fork）。

        Args:
            session_file: 原 Agent 的会话文件路径

        Returns:
            str: 新 Agent 使用的会话文件路径
        """
        try:
            src = os.path.abspath(os.path.expanduser(session_file))
            if not os.path.isfile(src):
                return session_file
            base, ext = os.path.splitext(os.path.basename(src))
            dst = os.path.join(
                os.path.dirname(src),
                f"{base}-fork-{uuid.uuid4().hex[:8]}{ext}",
            )
            shutil.copy2(src, dst)
            return dst
        except Exception as e:
            logging.getLogger(__name__).warning(
                f"Failed to clone session file for fork: {session_file}: {e}"
            )
            return session_file

    def _create_agent_from_info(
        self,
        agent_info: AgentInfo,
        *,
        name: Optional[str],
        restore_session: Optional[Union[bool, str]],
    ) -> Dict[str, Any]:
        """用已有 AgentInfo 的配置创建新 Agent（regenerate / fork 共用）。"""
        return self.create_agent(
            agent_type=agent_info.agent_type,
            working_dir=agent_info.working_dir,
            name=name,
            llm_group=agent_info.llm_group,
            tool_group=agent_info.tool_group,
            config_file=agent_info.config_file,
            # 重建不应携带创建时的初始任务；仅无交互模式（硬约束需 task 才能启动）保留
            task=agent_info.task if agent_info.no_interaction_mode else None,
            additional_args=agent_info.additional_args,
            worktree=agent_info.worktree,
            node_id=agent_info.node_id,
            quick_mode=agent_info.quick_mode,
            restore_session=restore_session,
            no_interaction_mode=agent_info.no_interaction_mode,
            proxy_node=agent_info.proxy_node,
            owner_id=agent_info.owner_id,
            access_acl=agent_info.access_acl,
            system_prompt=agent_info.system_prompt,
            tool_allow=agent_info.tool_allow,
            tool_deny=agent_info.tool_deny,
            rule_allow=agent_info.rule_allow,
            rule_deny=agent_info.rule_deny,
        )

    def regenerate_agent(self, agent_id: str) -> Dict[str, Any]:
        """无损重生指定 Agent。

        在网关侧完成「保存会话 → 删除 → 重建」整个流程，使 Agent 能够
        无损重生自身（不因删除自己导致流程中断）。重建后使用保存的会话
        恢复现场，配置（模型组/工具组/任务等）保持不变。

        Args:
            agent_id: 要重生的 Agent ID

        Returns:
            Dict[str, Any]: 重生结果，含新 Agent 信息与保存的会话文件

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent not found: {agent_id}")

        agent_info = self._agents[agent_id]

        # 1. 保存会话（代理到 Agent 进程的 /sessions/save 接口）
        session_file = self._save_agent_session(agent_id, agent_info)

        # 2. 删除 Agent
        self.delete_agent(agent_id)

        # 3. 用原配置重建（含恢复会话）
        new_agent = self._create_agent_from_info(
            agent_info,
            name=agent_info.name,
            restore_session=session_file if session_file else False,
        )

        return {
            "success": True,
            "new_agent": new_agent,
            "session_file": session_file,
        }

    def fork_agent(
        self, agent_id: str, name: Optional[str] = None
    ) -> Dict[str, Any]:
        """分叉（fork）指定 Agent：保存会话后按原配置新建一个 Agent。

        与 regenerate_agent 类似，但**不删除原 Agent**，原 Agent 继续运行；
        新 Agent 使用保存的会话恢复现场，配置（模型组/工具组/任务等）与原
        Agent 一致，名称默认为「原名-fork」。

        Args:
            agent_id: 要 fork 的源 Agent ID
            name: 新 Agent 名称（可选，默认在原名后追加 -fork）

        Returns:
            Dict[str, Any]: fork 结果，含新 Agent 信息、保存的会话文件与源 Agent ID

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent not found: {agent_id}")

        agent_info = self._agents[agent_id]

        # 1. 保存会话（不删除原 Agent）
        source_session_file = self._save_agent_session(agent_id, agent_info)
        # 2. 复制一份独立的会话文件给新 Agent，避免与原 Agent 互写同一文件
        session_file = (
            self._clone_session_file_for_fork(source_session_file)
            if source_session_file
            else None
        )

        # 3. 用原配置新建 Agent（含恢复会话）
        fork_name = name or (
            f"{agent_info.name}-fork" if agent_info.name else None
        )
        new_agent = self._create_agent_from_info(
            agent_info,
            name=fork_name,
            restore_session=session_file if session_file else False,
        )

        return {
            "success": True,
            "new_agent": new_agent,
            "session_file": session_file,
            "source_agent_id": agent_id,
        }

    def get_agent_list(self) -> List[Dict[str, Any]]:
        """获取 Agent 列表。

        Returns:
            Agent 信息列表
        """
        return [agent.to_dict() for agent in self._agents.values()]

    def get_agent(self, agent_id: str) -> Optional[AgentInfo]:
        """获取 Agent 信息。

        Args:
            agent_id: Agent ID

        Returns:
            Agent 信息，不存在返回 None
        """
        return self._agents.get(agent_id)

    def rename_agent(self, agent_id: str, name: Optional[str]) -> Dict[str, Any]:
        """重命名 Agent。

        Args:
            agent_id: Agent ID
            name: 新名称，None 表示删除名称

        Returns:
            更新后的 Agent 信息字典

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent {agent_id} not found")

        agent = self._agents[agent_id]
        agent.name = name

        # 保存到文件
        self._save_agents()
        return agent.to_dict()

    def update_agent_runtime_config(
        self,
        agent_id: str,
        llm_group: Optional[str] = None,
        proxy_node: Optional[str] = None,
    ) -> Dict[str, Any]:
        """更新 Agent 运行时配置（模型组 / 代理节点）。

        由 Agent 在运行中通过命令修改配置（如 <SetConfig> 切换模型组、切换代理节点）
        后主动上报网关，网关据此更新 AgentInfo，使列表展示的配置与真实运行状态一致。

        Args:
            agent_id: Agent ID
            llm_group: 新的模型组名称（None 表示不修改）
            proxy_node: 新的代理节点 ID（None 表示不修改）

        Returns:
            更新后的 Agent 信息字典

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent {agent_id} not found")

        agent = self._agents[agent_id]
        if llm_group is not None:
            agent.llm_group = llm_group
        if proxy_node is not None:
            agent.proxy_node = proxy_node

        # 保存到文件
        self._save_agents()
        return agent.to_dict()

    def update_agent_access(
        self, agent_id: str, access_acl: Dict[str, List[str]]
    ) -> Dict[str, Any]:
        """更新 Agent 的访问控制列表。

        自动移除 owner 用户和 admin 用户（这两个用户对 agent 有完全控制权限）。

        Args:
            agent_id: Agent ID
            access_acl: 访问控制列表，格式为 {"read": [user_id, ...], "interact": [user_id, ...]}

        Returns:
            更新后的 Agent 信息字典

        Raises:
            KeyError: Agent 不存在
        """
        if agent_id not in self._agents:
            raise KeyError(f"Agent {agent_id} not found")

        agent = self._agents[agent_id]

        # 自动移除 owner 用户和 admin 用户
        from jarvis.jarvis_utils.config import get_data_dir
        from jarvis.jarvis_web_gateway.user_manager import UserManager

        cleaned_acl = {}
        data_dir = get_data_dir()
        for acl_type, user_ids in access_acl.items():
            if not isinstance(user_ids, list):
                continue
            # 过滤掉 owner 用户
            filtered_users = [uid for uid in user_ids if uid != agent.owner_id]
            # 过滤掉 admin 用户
            try:
                user_mgr = UserManager(data_dir)
                admin_user = user_mgr.get_user_by_username("admin")
                admin_user_id = admin_user["user_id"] if admin_user else None
                if admin_user_id:
                    filtered_users = [
                        uid for uid in filtered_users if uid != admin_user_id
                    ]
            except Exception:
                pass  # 忽略异常，保留原逻辑
            if filtered_users:
                cleaned_acl[acl_type] = filtered_users

        # 更新 agent 的 access_acl
        agent.access_acl = cleaned_acl

        # 保存到文件
        self._save_agents()

        return agent.to_dict()

    def _spawn_agent_process(
        self, cmd: List[str], working_dir: str, env: Dict[str, str]
    ) -> subprocess.Popen:
        """启动 Agent 子进程，尽量使其脱离 service 的 cgroup。

        在 Linux 且 systemd 可用时，通过 `systemd-run --user --scope` 把 Agent 放进
        独立的 scope，这样 jarvis-service 被停止/重启（systemd 默认 KillMode=control-group
        会清理整个 cgroup）时，Agent 不会被连带杀死。

        `systemd-run --scope` 是同步等待的，且会 exec 替换为实际命令，因此 Popen 返回的
        pid 就是真实的 Agent 进程 pid。为了让 `systemd-run` 自身也不受父进程会话影响，
        额外用 setsid 使其进入新会话。

        Args:
            cmd: Agent 启动命令
            working_dir: 工作目录
            env: 环境变量

        Returns:
            已启动的子进程

        Raises:
            RuntimeError: 启动失败
        """
        logger = logging.getLogger(__name__)
        systemd_run = shutil.which("systemd-run")
        if sys.platform.startswith("linux") and systemd_run:
            unit_name = f"jarvis-agent-{uuid.uuid4().hex[:12]}"
            scope_cmd = [
                systemd_run,
                "--user",
                "--scope",
                "--collect",
                "--quiet",
                "--unit",
                unit_name,
                *cmd,
            ]
            try:
                process = subprocess.Popen(
                    scope_cmd,
                    cwd=working_dir,
                    env=env,
                    start_new_session=True,
                )
                logger.info(
                    f"Agent started in systemd scope '{unit_name}' (pid={process.pid})"
                )
                return process
            except Exception as e:
                logger.warning(
                    f"Failed to start agent via systemd-run scope, "
                    f"falling back to plain Popen: {e}"
                )

        logger.info("Starting agent with plain Popen (no systemd scope)")
        return subprocess.Popen(
            cmd,
            cwd=working_dir,
            env=env,
            start_new_session=True,
        )

    def _allocate_port(self) -> Optional[int]:
        """分配随机端口。

        Returns:
            可用端口，无可用端口返回 None
        """
        min_port, max_port = self.PORT_RANGE

        # 尝试 10 次随机分配
        for _ in range(10):
            port = int(
                min_port + (max_port - min_port) * (hash(uuid.uuid4()) % 10000) / 10000
            )

            # 检查端口是否被占用
            if self._is_port_available(port):
                return port

        return None

    def _is_port_available(self, port: int) -> bool:
        """检查端口是否可用。

        Args:
            port: 端口号

        Returns:
            True 可用，False 被占用
        """
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return True
        except OSError:
            return False

    def _build_command(
        self,
        agent_type: str,
        port: int,
        llm_group: str,
        tool_group: str,
        config_file: Optional[str],
        task: Optional[str],
        additional_args: Optional[Dict[str, Any]],
        worktree: bool = False,
        quick_mode: bool = False,
        restore_session: Optional[Union[bool, str]] = None,
        no_interaction_mode: bool = False,
        proxy_node: Optional[str] = None,
        agent_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        tool_allow: Optional[str] = None,
        tool_deny: Optional[str] = None,
        rule_allow: Optional[str] = None,
        rule_deny: Optional[str] = None,
    ) -> List[str]:
        """构建 Agent 启动命令。

        Args:
            agent_type: Agent 类型
            port: 端口
            llm_group: LLM 模型组
            tool_group: 工具组
            config_file: 配置文件路径
            task: 任务描述
            additional_args: 额外参数
            worktree: 是否为 code_agent 启用 git worktree 模式
            quick_mode: 是否启用极速模式
            restore_session: 是否启用恢复会话
            no_interaction_mode: 是否启用无交互模式

        Returns:
            命令列表
        """
        # 基础命令（解析完整路径，避免 PATH 问题）
        entry_point = self._get_agent_entry_points()[agent_type]
        resolved = shutil.which(entry_point)
        if resolved is None:
            # 用 bash 加载用户环境查找（覆盖用户 shell PATH）
            try:
                result = subprocess.run(
                    ["bash", "-lc", f"which {entry_point}"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if result.returncode == 0 and result.stdout.strip():
                    resolved = result.stdout.strip()
            except Exception:
                pass
        if resolved is None:
            # 回退到常见用户 bin 目录
            for candidate in [
                Path.home() / ".local" / "bin" / entry_point,
                Path(sys.executable).parent / entry_point,
            ]:
                if candidate.exists():
                    resolved = str(candidate)
                    break
        if resolved is None:
            resolved = entry_point
        base_cmd = [resolved]

        # 添加参数
        cmd = base_cmd.copy()
        # 扩展 Agent 类型（插件/主配置声明）声明的启动参数（拼在入口之后）
        agent_type_spec = self._get_agent_type_spec(agent_type)
        if agent_type_spec:
            for arg in agent_type_spec.get("args") or []:
                cmd.append(str(arg))
        cmd.extend(["--web-gateway-port", str(port)])
        cmd.append("--web-gateway")  # 启动为 WebSocket Gateway 模式

        # 添加 LLM 模型组参数
        if llm_group and llm_group != "default":
            cmd.extend(["-g", llm_group])
        # 添加工具组参数
        if tool_group and tool_group != "default":
            cmd.extend(["-G", tool_group])

        if config_file:
            cmd.extend(["--config-file", config_file])

        if task:
            cmd.extend(["--task", task])

        if agent_type == "code_agent" and worktree:
            cmd.append("-w")

        # 添加极速模式参数
        if quick_mode:
            cmd.append("-q")

        # 添加恢复会话参数
        if restore_session is True:
            cmd.append("-r")  # 交互式选择恢复会话
        elif restore_session:
            cmd.extend(["-R", restore_session])  # 指定会话文件路径

        # 添加非交互模式参数
        if no_interaction_mode:
            cmd.append("--non-interactive")

        # 添加 master URL 参数（如果全局变量中设置了）
        if jglobals.master_url:
            cmd.extend(["--master-url", jglobals.master_url])

        # 添加 agent_id 参数（由 AgentManager 分配的唯一标识符）
        if agent_id:
            cmd.extend(["--agent-id", agent_id])

        # 添加代理节点参数（如果指定了）
        if proxy_node:
            cmd.extend(["--proxy-node", proxy_node])

        # 添加高级选项（system_prompt / 工具白黑名单 / 规则白黑名单）
        if system_prompt:
            cmd.extend(["--system-prompt", str(system_prompt)])
        for flag, value in (
            ("--tool-allow", tool_allow),
            ("--tool-deny", tool_deny),
            ("--rule-allow", rule_allow),
            ("--rule-deny", rule_deny),
        ):
            if value:
                cmd.extend([flag, str(value)])

        # 添加额外参数
        if additional_args:
            for key, value in additional_args.items():
                cmd.extend([f"--{key}", str(value)])

        return cmd

    async def _monitor_agent(self, agent_id: str) -> None:
        """监控 Agent 进程。

        Args:
            agent_id: Agent ID
        """
        agent_info = self._agents.get(agent_id)
        if not agent_info:
            return

        # 如果进程对象为 None（恢复的情况），通过 PID 轮询检测进程存活
        if agent_info.process is None:
            if agent_info.pid:
                try:
                    while True:
                        await asyncio.sleep(5)
                        # 检查进程是否存活
                        try:
                            os.kill(agent_info.pid, 0)
                        except ProcessLookupError:
                            # 进程已不存在
                            agent_info.status = "stopped"
                            self._save_agents()
                            if self._on_status_change:
                                self._on_status_change(
                                    agent_id,
                                    "stopped",
                                    {
                                        "agent_id": agent_id,
                                        "status": "stopped",
                                        "message": "Agent process exited (detected by PID polling)",
                                    },
                                )
                            return
                        except OSError:
                            # 权限不足，无法检查
                            await asyncio.sleep(30)
                except asyncio.CancelledError:
                    pass
            return

        try:
            # 等待进程退出
            return_code = await asyncio.get_event_loop().run_in_executor(
                None, agent_info.process.wait
            )

            # 检查是否异常退出
            if return_code != 0:
                agent_info.status = "error"
                if self._on_status_change:
                    self._on_status_change(
                        agent_id,
                        "error",
                        {
                            "agent_id": agent_id,
                            "status": "error",
                            "return_code": return_code,
                            "message": f"Agent exited with code {return_code}",
                        },
                    )
            else:
                # 正常退出，更新状态为 stopped
                agent_info.status = "stopped"
                # 保存到持久化文件
                self._save_agents()
                # 通知状态变更
                if self._on_status_change:
                    self._on_status_change(
                        agent_id,
                        "stopped",
                        {
                            "agent_id": agent_id,
                            "status": "stopped",
                            "return_code": return_code,
                            "message": "Agent exited normally",
                        },
                    )
        except asyncio.CancelledError:
            # 任务被取消，正常情况
            pass
        except Exception as e:
            # 监控出错
            agent_info.status = "error"
            if self._on_status_change:
                self._on_status_change(
                    agent_id,
                    "error",
                    {
                        "agent_id": agent_id,
                        "status": "error",
                        "message": f"Monitor error: {e}",
                    },
                )

    async def cleanup(self) -> None:
        """清理所有 Agent（只取消监控任务，不kill进程）。"""
        agent_ids = list(self._agents.keys())
        for agent_id in agent_ids:
            agent_info = self._agents.get(agent_id)
            if agent_info:
                # 只取消监控任务，不kill进程
                if agent_info._monitor_task:
                    agent_info._monitor_task.cancel()
                agent_info.status = "orphaned"
            self._save_agents()

    async def start_monitoring_for_running_agents(self) -> None:
        """为所有运行中的 Agent 启动监控任务。

        这个方法需要在异步上下文中调用（在应用启动后）。
        """
        for agent_id, agent_info in list(self._agents.items()):
            if agent_info.status == "running" and agent_info._monitor_task is None:
                agent_info._monitor_task = asyncio.create_task(
                    self._monitor_agent(agent_id)
                )

    def _load_agents(self) -> None:
        """从文件加载已保存的 Agent 列表。"""
        if not self.PERSISTENCE_FILE.exists():
            return

        try:
            with open(self.PERSISTENCE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, list):
                return

            for agent_data in data:
                try:
                    # 恢复 AgentInfo
                    agent_info = AgentInfo(
                        agent_id=agent_data["agent_id"],
                        agent_type=agent_data["agent_type"],
                        pid=agent_data.get("pid", 0),
                        port=agent_data["port"],
                        working_dir=agent_data["working_dir"],
                        process=None,  # 进程对象无法恢复，设为 None
                        name=agent_data.get("name"),
                        llm_group=agent_data.get(
                            "llm_group", "default"
                        ),  # 向后兼容，旧数据使用默认值
                        worktree=agent_data.get("worktree", False),
                        node_id=agent_data.get("node_id", "master"),
                        quick_mode=agent_data.get("quick_mode", False),
                        restore_session=agent_data.get("restore_session", False),
                        no_interaction_mode=agent_data.get(
                            "no_interaction_mode", False
                        ),
                        proxy_node=agent_data.get("proxy_node"),
                        owner_id=agent_data.get("owner_id"),
                        access_acl=agent_data.get("access_acl", {}),
                        tool_group=agent_data.get("tool_group", "default"),
                        config_file=agent_data.get("config_file"),
                        task=agent_data.get("task"),
                        additional_args=agent_data.get("additional_args"),
                    )

                    # 检查进程是否还在运行
                    pid = agent_data.get("pid")
                    if pid and self._is_process_running(pid):
                        # 进程还在运行，恢复为 running 状态
                        agent_info.status = agent_data.get("status", "running")

                        # 重新启动监控任务（需要异步上下文）
                        # 注意：这里不能直接创建异步任务，需要在异步上下文中调用
                        agent_info._monitor_task = None  # 稍后在异步上下文中创建
                    else:
                        # 进程已停止，恢复为 stopped 状态
                        agent_info.status = "stopped"

                    # 恢复创建时间
                    agent_info.created_at = agent_data.get(
                        "created_at", datetime.now().isoformat()
                    )

                    # 保存到内存
                    self._agents[agent_info.agent_id] = agent_info
                except Exception as e:
                    save_exception(
                        e,
                        module="jarvis_web_gateway.agent_manager",
                        function="_load_agents",
                    )
                    pass

        except Exception as e:
            save_exception(
                e, module="jarvis_web_gateway.agent_manager", function="_load_agents"
            )
            pass

    def _save_agents(self) -> None:
        """保存 Agent 列表到文件。"""
        try:
            # 确保目录存在
            self.PERSISTENCE_FILE.parent.mkdir(parents=True, exist_ok=True)

            data = [agent.to_dict() for agent in self._agents.values()]
            with open(self.PERSISTENCE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            save_exception(
                e, module="jarvis_web_gateway.agent_manager", function="_save_agents"
            )
            pass

    def _is_process_running(self, pid: int) -> bool:
        """检查进程是否在运行。

        Args:
            pid: 进程 ID

        Returns:
            True 运行中，False 已停止
        """
        return _is_process_alive(pid)
