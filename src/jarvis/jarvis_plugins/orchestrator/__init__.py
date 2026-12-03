"""通用编排器（generic engine）——内置插件 ``orchestrator`` 的 Python 实现。

与领域无关的执行引擎：输入 plan（unit 清单 + 每个 unit 的完整提示词），
输出 result（每个 unit 的执行结果）。不认识 stage、不读写领域状态文件。

本包是内置插件 ``builtin/plugins/orchestrator/`` 的可执行入口实现，
``pyproject.toml`` 中登记 ``orchestrator = jarvis.jarvis_plugins.orchestrator.cli:main``，
安装 Jarvis 即得到 ``orchestrator`` 命令，无需额外安装步骤。

对外主要入口：
    from jarvis.jarvis_plugins.orchestrator import Engine, load_plan, PlanSpec, UnitSpec

也可用 ``python -m jarvis.jarvis_plugins.orchestrator`` 直接运行 CLI。
"""
from .models import (
    PlanError,
    PlanSpec,
    RunResult,
    UnitResult,
    UnitSpec,
    load_plan,
    load_result,
    save_result,
)
from .engine import Engine, EngineOptions
from .tmux_driver import TmuxDriver, TmuxError
from .dispatcher import (
    build_jvs_command,
    build_task_json,
    log_path,
    script_path,
    status_path,
    task_json_path,
    write_task_json,
)

__all__ = [
    "Engine",
    "EngineOptions",
    "PlanError",
    "PlanSpec",
    "RunResult",
    "TmuxDriver",
    "TmuxError",
    "UnitResult",
    "UnitSpec",
    "build_jvs_command",
    "build_task_json",
    "load_plan",
    "load_result",
    "log_path",
    "save_result",
    "script_path",
    "status_path",
    "task_json_path",
    "write_task_json",
]
