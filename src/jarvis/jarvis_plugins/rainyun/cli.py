# -*- coding: utf-8 -*-
"""雨云（RainYun）CLI——内置插件 ``rainyun`` 的命令行入口。

用法::

    rainyun list [--rgpu] [--json]          # 列出云服务器
    rainyun show <id> [--json]              # 查看实例详情
    rainyun start <id>                      # 启动
    rainyun stop <id>                       # 关闭
    rainyun reboot <id>                     # 重启
    rainyun monitor <id> [--minutes N]      # 历史监控（默认最近 60 分钟）
    rainyun password <id>                   # 查看机器密码

API key 从环境变量 ``RAINYUN_API_KEY`` 读取。``pyproject.toml`` 中登记
``rainyun = jarvis.jarvis_plugins.rainyun.cli:main``，安装 Jarvis 即得到命令。
也可用 ``python -m jarvis.jarvis_plugins.rainyun`` 运行。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Dict, List

from . import client


def _fmt_time(ts: Any) -> str:
    """Unix 秒 → 本地时间字符串（无效值原样返回）。"""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
    except (TypeError, ValueError, OSError):
        return str(ts) if ts is not None else "-"


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _print_table(rows: List[Dict[str, Any]]) -> None:
    """打印实例列表表格。"""
    if not rows:
        print("（无云服务器）")
        return
    headers = ["ID", "状态", "备注", "CPU", "内存MB", "磁盘GB", "主IPv4", "系统", "到期"]
    table = []
    for r in rows:
        table.append(
            [
                str(r.get("ID", "-")),
                str(r.get("Status", "-")),
                str(r.get("Tag", "") or "-"),
                str(r.get("CPU", "-")),
                str(r.get("Memory", "-")),
                str(r.get("Disk", "-")),
                str(r.get("MainIPv4", "") or "-"),
                str(r.get("OsName", "") or "-"),
                _fmt_time(r.get("ExpDate")),
            ]
        )
    widths = [len(h) for h in headers]
    for row in table:
        for i, cell in enumerate(row):
            # 中文按 2 宽度粗略估算
            w = sum(2 if ord(ch) > 127 else 1 for ch in cell)
            widths[i] = max(widths[i], w)

    def _pad(text: str, width: int) -> str:
        w = sum(2 if ord(ch) > 127 else 1 for ch in text)
        return text + " " * max(0, width - w)

    print("  ".join(_pad(h, widths[i]) for i, h in enumerate(headers)))
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in table:
        print("  ".join(_pad(c, widths[i]) for i, c in enumerate(row)))


def _fail(result: Dict[str, Any]) -> int:
    """打印错误并返回非 0 退出码。"""
    err = result.get("error") or {}
    print(f"✗ {err.get('message') or '操作失败'}", file=sys.stderr)
    return 1


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rainyun",
        description="雨云（RainYun）云服务器管理 CLI（API key 读环境变量 RAINYUN_API_KEY）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    ls = sub.add_parser("list", help="列出云服务器")
    ls.add_argument("--rgpu", action="store_true", help="查询 GPU 云服务器")
    ls.add_argument("--json", action="store_true", help="以 JSON 输出")

    sh = sub.add_parser("show", help="查看实例详情")
    sh.add_argument("id", type=int)
    sh.add_argument("--json", action="store_true", help="以 JSON 输出")

    for name, help_text in (("start", "启动"), ("stop", "关闭"), ("reboot", "重启")):
        sp = sub.add_parser(name, help=f"{help_text}云服务器")
        sp.add_argument("id", type=int)

    mon = sub.add_parser("monitor", help="查询历史监控")
    mon.add_argument("id", type=int)
    mon.add_argument("--minutes", type=int, default=60, help="回溯分钟数（默认 60，最长 30 天）")
    mon.add_argument("--json", action="store_true", help="以 JSON 输出")

    pw = sub.add_parser("password", help="查看机器登录密码")
    pw.add_argument("id", type=int)

    return p


def main(argv: List[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.cmd == "list":
        if args.json:
            result = client.list_servers(is_rgpu=args.rgpu)
            if not result.get("success"):
                return _fail(result)
            _print_json(result["data"])
            return 0
        try:
            rows = client.list_servers_all(is_rgpu=args.rgpu)
        except client.RainYunError as e:
            print(f"✗ {e.message}", file=sys.stderr)
            return 1
        _print_table(rows)
        return 0

    if args.cmd == "show":
        result = client.get_server(args.id)
        if not result.get("success"):
            return _fail(result)
        data = result["data"]
        if args.json:
            _print_json(data)
        else:
            print(f"ID:        {data.get('ID', '-')}")
            print(f"状态:      {data.get('Status', '-')}")
            print(f"备注:      {data.get('Tag', '') or '-'}")
            print(f"CPU/内存:  {data.get('CPU', '-')} 核 / {data.get('Memory', '-')} MB")
            print(f"磁盘:      {data.get('Disk', '-')} GB")
            print(f"主IPv4:    {data.get('MainIPv4', '') or '-'}")
            print(f"内网IPv4:  {data.get('IntIPv4', '') or '-'}")
            print(f"系统:      {data.get('OsName', '') or '-'}")
            print(f"创建:      {_fmt_time(data.get('CreateDate'))}")
            print(f"到期:      {_fmt_time(data.get('ExpDate'))}")
            print(f"自动续费:  {'是' if data.get('AutoRenew') else '否'}")
        return 0

    if args.cmd in ("start", "stop", "reboot"):
        fn = {
            "start": client.start_server,
            "stop": client.stop_server,
            "reboot": client.reboot_server,
        }[args.cmd]
        result = fn(args.id)
        if not result.get("success"):
            return _fail(result)
        print(f"✓ 已提交 {args.cmd} 操作（实例 {args.id}）")
        return 0

    if args.cmd == "monitor":
        end = int(time.time())
        start = end - max(1, args.minutes) * 60
        result = client.get_monitor(args.id, start_date=start, end_date=end)
        if not result.get("success"):
            return _fail(result)
        data = result["data"]
        if args.json:
            _print_json(data)
            return 0
        cols = data.get("Columns") or []
        values = data.get("Values") or []
        if not cols:
            print("（无监控数据）")
            return 0
        print("  ".join(str(c) for c in cols))
        for row in values:
            cells = []
            for i, v in enumerate(row):
                if i < len(cols) and cols[i] == "time":
                    cells.append(_fmt_time(v))
                else:
                    cells.append(str(v))
            print("  ".join(cells))
        return 0

    if args.cmd == "password":
        result = client.get_password(args.id)
        if not result.get("success"):
            return _fail(result)
        print((result["data"] or {}).get("password") or "（未设置密码）")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
