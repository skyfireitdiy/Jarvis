#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从上游 Gitleaks 同步规则，生成 jarvis_agent/gitleaks_rules.py。

用途
----
把 Gitleaks 官方默认规则集（config/gitleaks.toml）转换为纯 Python 可用的
规则数据模块，供 ``share_secret_scanner`` 内嵌复用，从而让 secret-guard 插件、
本地 pre-commit 钩子、CI 扫描器在不依赖 gitleaks 二进制的前提下获得
Gitleaks 的规则覆盖。

转换要点（Go RE2 -> Python re）
------------------------------
1. ``\\z``（Go 的行尾绝对锚点）→ ``\\Z``。
2. 内联全局标志 ``(?i)`` / ``(?m)`` / ``(?s)`` 等若不在表达式开头，Python re 会报
   "global flags not at the start"；统一提取并合并到表达式最前面。
3. 其余语法（``\\b``、``{n,m}``、字符类、命名组）Python re 均兼容。

用法
----
    python3 scripts/sync_gitleaks_rules.py            # 拉取 master 最新并写入
    python3 scripts/sync_gitleaks_rules.py --version v8.30.1
    python3 scripts/sync_gitleaks_rules.py --url <自定义 toml URL>
    python3 scripts/sync_gitleaks_rules.py --check    # 只校验当前模块可编译，不写入

依赖：仅标准库（tomllib 需 Python 3.11+；低版本会给出明确提示）。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.request

DEFAULT_URL = (
    "https://raw.githubusercontent.com/gitleaks/gitleaks/master/config/gitleaks.toml"
)
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_PATH = os.path.join(
    REPO_ROOT, "src", "jarvis", "jarvis_agent", "gitleaks_rules.py"
)


def _load_toml(text: str) -> dict:
    """解析 TOML 文本（优先 tomllib，回退 tomli）。"""
    try:
        import tomllib  # Python 3.11+
    except ModuleNotFoundError:  # pragma: no cover
        try:
            import tomli as tomllib  # type: ignore
        except ModuleNotFoundError:
            raise SystemExit(
                "需要 Python 3.11+（tomllib）或安装 tomli 才能解析 TOML。"
            )
    return tomllib.loads(text)


# POSIX 字符类 -> Python re 等价字符类（Python re 不支持 [[:alnum:]] 语法，
# 会误当成嵌套字符集，必须显式替换）。
_POSIX_CLASSES = {
    "[[:alnum:]]": "[A-Za-z0-9]",
    "[[:alpha:]]": "[A-Za-z]",
    "[[:digit:]]": "[0-9]",
    "[[:xdigit:]]": "[0-9A-Fa-f]",
    "[[:upper:]]": "[A-Z]",
    "[[:lower:]]": "[a-z]",
    "[[:space:]]": "[ \\t\\n\\r\\f\\v]",
    "[[:blank:]]": "[ \\t]",
    "[[:punct:]]": "[!-/:-@\\[-`{-~]",
    "[[:word:]]": "[A-Za-z0-9_]",
}


def fix_go_regex(rx: str) -> str:
    """把 Go RE2 正则调整为 Python re 可编译的等价形式。"""
    # 0) POSIX 字符类替换
    for k, v in _POSIX_CLASSES.items():
        rx = rx.replace(k, v)
    # 1) \z -> \Z
    rx = rx.replace("\\z", "\\Z")
    # 2) 提取所有内联全局标志 (?i)/(?m)/(?s)/(?x)/(?a)/(?L)/(?u)，合并到最前
    flags: set[str] = set()

    def _collect(m: "re.Match[str]") -> str:
        flags.update(m.group(1))
        return ""

    rx2 = re.sub(r"\(\?([aiLmsux]+)\)", _collect, rx)
    if flags:
        rx2 = "(?" + "".join(sorted(flags)) + ")" + rx2
    return rx2


def _convert_allowlist(al: dict) -> dict:
    """转换单条 allowlist（规则级或全局）。

    注意：Gitleaks 官方规则里的 allowlist ``regexes`` 大量是「假凭据样例」
    （如 ``AIzaSy...``、``bedrock-api-key-...``），直接内嵌进本仓库源码会被
    本仓库自己的凭据扫描器（gitleaks / share_secret_scanner）当成真实泄漏而
    误报。这些样例仅用于排除误报，对「检出真实凭据」没有增益，故此处丢弃
    ``regexes``，只保留 paths/stopwords/condition 等元信息。
    """
    out: dict = {}
    if "description" in al:
        out["description"] = al["description"]
    if "condition" in al:
        out["condition"] = al["condition"]
    if "regexTarget" in al:
        out["regex_target"] = al["regexTarget"]
    if "stopwords" in al:
        out["stopwords"] = list(al["stopwords"])
    if "paths" in al:
        out["paths"] = [fix_go_regex(x) for x in al["paths"]]
    return out


def convert(toml_text: str) -> dict:
    """把 Gitleaks toml 转换为规则数据字典。"""
    data = _load_toml(toml_text)
    rules = []
    for r in data.get("rules", []):
        regex = r.get("regex")
        if not regex:
            continue
        fixed_regex = fix_go_regex(regex)
        item: dict = {
            "id": r.get("id", ""),
            "regex": fixed_regex,
        }
        # secret_group 语义（贴近 Gitleaks）：
        # - 显式 secretGroup 优先；
        # - 否则若正则含捕获组，取第一个捕获组（group(1)）；
        # - 否则取整段 group(0)（不写 secret_group）。
        if "secretGroup" in r:
            item["secret_group"] = int(r["secretGroup"])
        else:
            try:
                if re.compile(fixed_regex).groups >= 1:
                    item["secret_group"] = 1
            except re.error:
                pass
        if "entropy" in r:
            item["entropy"] = float(r["entropy"])
        if "keywords" in r:
            item["keywords"] = [k.lower() for k in r["keywords"]]
        if "path" in r:
            item["path"] = fix_go_regex(r["path"])
        allowlists = r.get("allowlists") or []
        if allowlists:
            item["allowlists"] = [_convert_allowlist(a) for a in allowlists]
        rules.append(item)

    global_al = data.get("allowlist") or {}
    global_allowlist = _convert_allowlist(global_al) if global_al else {}
    return {"rules": rules, "global_allowlist": global_allowlist}


def _py_literal(obj: object, indent: int = 0) -> str:
    """把数据渲染为稳定的 Python 字面量（便于 diff）。"""
    import json

    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False)


def render_module(converted: dict, source_url: str) -> str:
    """生成 gitleaks_rules.py 源码文本。"""
    rules = converted["rules"]
    global_al = converted["global_allowlist"]
    header = f'''# -*- coding: utf-8 -*-
"""Gitleaks 规则数据（自动生成，请勿手工编辑）。

来源：{source_url}
生成脚本：scripts/sync_gitleaks_rules.py
许可：MIT License, Copyright (c) 2019 Zachary Rice (gitleaks)

本模块把 Gitleaks 官方默认规则集转换为纯 Python 可用的数据结构，供
``share_secret_scanner`` 内嵌复用。所有正则已做 Go RE2 -> Python re 适配
（``\\\\z`` -> ``\\\\Z``、内联全局标志提到表达式开头）。

字段说明（每条规则）：
- id:           规则标识
- regex:        已适配的正则字符串（预编译在 share_secret_scanner 中完成）
- secret_group: 命中后取该捕获组作为敏感值（缺省取整段 group(0)）
- entropy:      香农熵阈值，命中值熵低于此值视为误报（缺省不做熵过滤）
- keywords:     关键词列表（小写）；文本不含任一关键词则跳过该规则（性能粗筛）
- path:         仅当被扫描对象是文件且路径匹配时生效（文本扫描忽略）
- allowlists:   规则级白名单（regexes/stopwords/regex_target/condition/paths）
"""

# 规则总数：{len(rules)}
RULES = {_py_literal(rules)}

# 全局白名单（对所有规则生效）
GLOBAL_ALLOWLIST = {_py_literal(global_al)}
'''
    return header


def _download(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-sync-gitleaks"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
        return resp.read().decode("utf-8")


def _validate(converted: dict) -> list[str]:
    """校验所有正则可被 Python re 编译，返回失败列表。"""
    fails = []
    for r in converted["rules"]:
        try:
            re.compile(r["regex"])
        except re.error as e:
            fails.append(f"{r['id']}: {e}")
        for al in r.get("allowlists", []):
            for x in al.get("regexes", []) + al.get("paths", []):
                try:
                    re.compile(x)
                except re.error as e:
                    fails.append(f"{r['id']}(allowlist): {e}")
    for x in converted["global_allowlist"].get("regexes", []) + converted[
        "global_allowlist"
    ].get("paths", []):
        try:
            re.compile(x)
        except re.error as e:
            fails.append(f"global_allowlist: {e}")
    return fails


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 Gitleaks 规则到 gitleaks_rules.py")
    parser.add_argument("--version", help="Gitleaks tag，如 v8.30.1（默认 master）")
    parser.add_argument("--url", help="自定义 gitleaks.toml URL（覆盖默认）")
    parser.add_argument("--check", action="store_true", help="只校验现有模块，不写入")
    parser.add_argument("--input", help="从本地 toml 文件读取（离线）")
    args = parser.parse_args()

    if args.check:
        if not os.path.isfile(OUTPUT_PATH):
            print(f"未找到 {OUTPUT_PATH}", file=sys.stderr)
            return 1
        sys.path.insert(0, os.path.dirname(OUTPUT_PATH))
        import importlib.util

        spec = importlib.util.spec_from_file_location("gitleaks_rules_check", OUTPUT_PATH)
        mod = importlib.util.module_from_spec(spec)  # type: ignore
        spec.loader.exec_module(mod)  # type: ignore
        fails = _validate({"rules": mod.RULES, "global_allowlist": mod.GLOBAL_ALLOWLIST})
        if fails:
            print(f"❌ 校验失败 {len(fails)} 条：")
            for f in fails[:20]:
                print("  ", f)
            return 1
        print(f"✅ 校验通过：{len(mod.RULES)} 条规则全部可编译")
        return 0

    if args.input:
        with open(args.input, "r", encoding="utf-8") as f:
            toml_text = f.read()
        source_url = f"file://{os.path.abspath(args.input)}"
    else:
        url = args.url
        if not url:
            url = DEFAULT_URL
            if args.version:
                url = (
                    "https://raw.githubusercontent.com/gitleaks/gitleaks/"
                    f"{args.version}/config/gitleaks.toml"
                )
        print(f"拉取：{url}")
        toml_text = _download(url)
        source_url = url

    converted = convert(toml_text)
    fails = _validate(converted)
    if fails:
        print(f"❌ 转换后仍有 {len(fails)} 条正则无法编译：", file=sys.stderr)
        for f in fails[:20]:
            print("  ", f, file=sys.stderr)
        return 1

    module_src = render_module(converted, source_url)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(module_src)
    print(f"✅ 已写入 {OUTPUT_PATH}（{len(converted['rules'])} 条规则）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
