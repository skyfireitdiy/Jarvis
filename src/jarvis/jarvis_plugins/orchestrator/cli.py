"""通用编排器 CLI。

用法：
    orchestrator run --plan plan.json --work-dir <dir>
    orchestrator run --plan plan.json --dry-run

本 CLI 做「plan → result」的机械执行。它不构造提示词、不判定业务成功与否
——这两件事通过 launcher / collector 注入。每个 unit 二选一：

- **shell 模式**：unit 带 `command` 字段（要执行的 shell 命令），在 tmux
  pane 里直接执行；
- **Agent 模式**：unit 只有 `task_desc`（无 command），派发给 Jarvis Agent
  （jvs --task-file），Agent 完成后写 status 文件。

判定统一读 status 文件：`{"status": "completed"}` 视为成功。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from .engine import Engine, EngineOptions
from .models import PlanError, UnitResult, UnitSpec, load_plan, load_result

# 后台化时用 `python -m <MODULE_NAME>` 重新拉起自身（必须是可 import 的包路径）
MODULE_NAME = "jarvis.jarvis_plugins.orchestrator"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="orchestrator",
        description="通用编排器：按 plan 派发 unit，输出 result",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="执行 plan")
    r.add_argument("--plan", required=True, help="plan JSON 文件路径")
    r.add_argument("--work-dir", required=True, help="工作目录（重试记录/产物落这里）")
    r.add_argument("--result", default=None, help="result JSON 输出路径（缺省 <work-dir>/result.json）")
    r.add_argument("--dry-run", action="store_true", help="只打印 DAG，不派发")
    r.add_argument("--max-concurrency", type=int, default=4)
    r.add_argument("--poll-interval", type=float, default=2.0)
    r.add_argument("--timeout", type=float, default=3600.0, help="单 unit 超时秒数")
    r.add_argument("--max-retries", type=int, default=2)
    r.add_argument("--tmux-session", default="generic-orchestrate")
    r.add_argument("--tmux-bin", default="tmux")
    r.add_argument("--jvs-bin", default="jvs", help="jvs 可执行文件路径（Agent 模式）")
    r.add_argument("--llm-group", default=None, help="Agent 模式使用的模型组（-g）")
    r.add_argument("--stage", default=None, help="所有 unit 的默认阶段标识（Agent 模式）")

    v = sub.add_parser("validate", help="只校验 plan，不执行")
    v.add_argument("--plan", required=True)

    s = sub.add_parser("show", help="打印 result 摘要")
    s.add_argument("--result", required=True)
    return p


def _print_dag(plan) -> None:
    ordered = plan.topo_order()
    print(f"=== plan（run_id={plan.run_id or '-'}）共 {len(ordered)} 个 unit ===")
    for i, u in enumerate(ordered, 1):
        deps = f" ← {', '.join(u.depends_on)}" if u.depends_on else ""
        grp = f" [group={u.batch_group}]" if u.batch_group else ""
        key = f" key={u.concurrency_key}"
        lim = f" limit={u.concurrency_limit}" if u.concurrency_limit else ""
        to = f" timeout={u.timeout}" if u.timeout else ""
        print(f"  {i:3d}. {u.id}{deps}{grp}{key}{lim}{to}")


def _make_launcher_collector(
    engine: Engine,
    jvs_bin: str = "jvs",
    llm_group: Optional[str] = None,
    default_stage: Optional[str] = None,
):
    """CLI 的通用 launcher/collector：双模式派发。

    - **shell 模式**：unit 带 `command` 字段 → 在 tmux pane 里直接执行该命令。
    - **Agent 模式**：unit 只有 `task_desc`（无 command）→ 生成 jvs 任务
      （task JSON + bash 脚本）派发给 Jarvis Agent，Agent 完成后写 status 文件。

    collector 统一读 status 文件判定：`{"status": "completed"}` 视为成功；
    status 文件带 stage 字段且与 unit.stage 不一致时视为无效（防串台）。
    """

    def launcher(unit: UnitSpec, attempt: int) -> str:
        cmd = getattr(unit, "command", None)
        if cmd:
            # shell 模式：直接执行 unit.command
            return engine.tmux.create_pane(cmd, cwd=str(engine.work_dir))
        # Agent 模式：生成 jvs 命令（bash 脚本包裹，兼容 pane 默认 fish shell）
        from .dispatcher import build_jvs_command

        pane_cmd = build_jvs_command(
            unit,
            engine.work_dir,
            jvs_bin=jvs_bin,
            llm_group=llm_group,
            default_stage=default_stage,
        )
        return engine.tmux.create_pane(pane_cmd, cwd=str(engine.work_dir))

    def collector(unit: UnitSpec, pane: str) -> UnitResult:
        sf = unit.status_file
        if not sf:
            # Agent 模式：status 文件由 dispatcher 自动生成在 .generic/status/
            from .dispatcher import status_path

            sf = str(status_path(unit, engine.work_dir))
        status = None
        if sf:
            p = Path(sf)
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        # stage 串台校验：status 文件带 stage 且与 unit.stage 不一致
                        # → 不是本次产物，视为未产出（防上一次运行/别的阶段遗留）。
                        got_stage = data.get("stage")
                        if got_stage is not None and unit.stage is not None \
                                and str(got_stage) != str(unit.stage):
                            status = None
                        else:
                            status = data.get("status")
                except (json.JSONDecodeError, OSError):
                    status = None
        if status == "completed":
            return UnitResult(id=unit.id, ok=True, status="completed")
        detail = ""
        try:
            detail = (engine.tmux.capture(pane) or "").strip()[-500:]
        except Exception:
            pass
        return UnitResult(
            id=unit.id,
            ok=False,
            status=str(status) if status else "no_status_file",
            detail=detail,
        )

    return launcher, collector


def _detach_and_exit(args, work_dir: Path) -> None:
    """把编排重新拉起为后台进程，父进程立即返回。

    用 subprocess.Popen 以独立会话（start_new_session）重新执行自身，
    脱离当前终端（关终端不杀编排）；stdout/stderr 重定向到
    <work_dir>/.generic/orchestrator.log，方便事后回溯。通过环境变量
    ORCH_DETACHED=1 标记后台子进程，避免无限递归。
    """
    log_path = Path(work_dir) / ".generic" / "orchestrator.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # 句柄需一直持有到子进程结束，故不关闭（交给进程退出时回收）
    log_handle = open(log_path, "a", encoding="utf-8")
    env = dict(os.environ)
    env["ORCH_DETACHED"] = "1"
    argv = [sys.executable, "-m", MODULE_NAME, *sys.argv[1:]]
    subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
    print(f"▶ 编排已在后台启动（PID 见日志），result 将写入 {work_dir / 'result.json'}")
    print(f"  日志：{log_path}")


def main(argv: Optional[List[str]] = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.cmd == "validate":
        try:
            plan = load_plan(args.plan)
        except PlanError as exc:
            print(f"✗ plan 非法：{exc}", file=sys.stderr)
            return 1
        print(f"✓ plan 合法：{len(plan.units)} 个 unit")
        return 0

    if args.cmd == "show":
        res = load_result(args.result)
        if res is None:
            print(f"✗ 读不到 result：{args.result}", file=sys.stderr)
            return 1
        print(f"run_id={res.run_id or '-'} ok={res.ok} "
              f"共 {len(res.results)}，失败 {len(res.failed)}")
        for r in res.results:
            mark = "✓" if r.ok else "✗"
            print(f"  {mark} {r.id}（{r.status or '-'}，{r.attempts} 次）")
        return 0 if res.ok else 1

    # run
    try:
        plan = load_plan(args.plan)
    except PlanError as exc:
        print(f"✗ plan 非法：{exc}", file=sys.stderr)
        return 1
    if args.dry_run:
        _print_dag(plan)
        return 0

    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    # 默认后台化：父进程立即返回，编排在独立会话里继续跑，最后写 result.json。
    # 用环境变量标记后台子进程，避免无限递归；dry-run 不后台化（要立即打印 DAG）。
    if not args.dry_run and os.environ.get("ORCH_DETACHED") != "1":
        _detach_and_exit(args, work_dir)
        return 0

    opts = EngineOptions(
        max_concurrency=args.max_concurrency,
        poll_interval=args.poll_interval,
        unit_timeout=args.timeout,
        max_retries=args.max_retries,
        tmux_session=args.tmux_session,
        tmux_bin=args.tmux_bin,
    )
    engine = Engine(work_dir=work_dir, options=opts, log=lambda m: print(m, flush=True))
    launcher, collector = _make_launcher_collector(
        engine,
        jvs_bin=args.jvs_bin,
        llm_group=args.llm_group,
        default_stage=args.stage,
    )
    # CLI 内部装配：把 launcher/collector 注入引擎（引擎不关心具体派发方式）
    engine._launcher = launcher
    engine._collector = collector
    result_path = args.result or str(work_dir / "result.json")
    run = engine.run(plan, result_path=result_path)
    print(f"\n=== 完成：{len(run.results)} 个 unit，失败 {len(run.failed)}，result={result_path} ===")
    return 0 if run.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
