# -*- coding: utf-8 -*-
"""敏感凭据扫描器（共享模块）。

本模块是「凭据检测规则」的唯一来源，供以下三处复用，避免规则漂移：
- Git 提交前钩子：.githooks/scan_staged_secrets.py（扫描暂存区新增行）
- 分享前闸门：jarvis_agent/share_manager.py 的 commit_and_push（扫描待共享文件）
- secret-guard 插件：builtin/plugins/secret-guard/callbacks/*（模型交互脱敏）

检测规则由两部分组成，二者并列、结果合并去重：
1. 自研规则 ``SECRET_PATTERNS``：少量「高置信度、低误报」的通用形态，
   重点覆盖 Gitleaks 默认规则未覆盖的「通用赋值型口令」。
2. Gitleaks 官方规则 ``gitleaks_rules.RULES``：内嵌的 Gitleaks 默认规则集
   （约 220 条），经 Go RE2 -> Python re 适配后复用，无需外部 gitleaks 二进制。
   命中后按 ``keywords`` 关键词粗筛、``entropy`` 香农熵过滤、规则级 allowlist
   过滤，尽量贴近 Gitleaks 原生行为、控制误报。

设计原则：
- 只保留「高置信度、低误报」的真实凭据形态。
- 已知测试样本/占位符走白名单，避免误报。
- 绝不输出完整凭据：一律脱敏（保留首尾少量字符）。
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import Any
from typing import Dict
from typing import Iterable
from typing import List
from typing import Optional
from typing import Tuple

# 加载 Gitleaks 规则数据模块。
#
# 注意：本模块会被 scripts/scan_secrets_ci.py 以「文件路径独立加载」的方式复用
# （绕过包初始化，保持零第三方依赖）。那种场景下 ``jarvis`` 包可能不可导入，
# 因此这里优先按同目录文件路径加载 gitleaks_rules，失败再回退到正常包导入。
def _load_gitleaks_rules() -> Any:
    import importlib.util
    import os

    try:  # 正常包导入（Agent/插件运行时）
        from jarvis.jarvis_agent import gitleaks_rules as _mod

        return _mod
    except Exception:
        # 独立加载：按同目录文件路径加载
        _path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gitleaks_rules.py")
        _spec = importlib.util.spec_from_file_location("_gitleaks_rules_standalone", _path)
        if _spec is None or _spec.loader is None:
            raise ImportError(f"无法加载 gitleaks_rules：{_path}")
        _m = importlib.util.module_from_spec(_spec)
        import sys as _sys

        _sys.modules[_spec.name] = _m
        _spec.loader.exec_module(_m)
        return _m


_gitleaks_rules_mod = _load_gitleaks_rules()
GLOBAL_ALLOWLIST = _gitleaks_rules_mod.GLOBAL_ALLOWLIST
GITLEAKS_RULES = _gitleaks_rules_mod.RULES

# ---------------------------------------------------------------------------
# 检测规则：(名称, 正则)
# 只保留「高置信度、低误报」的真实凭据形态。
# ---------------------------------------------------------------------------
# 私钥块头/尾行（供 SECRET_PATTERNS 与 extract_secrets 复用，避免规则漂移）
_PRIVATE_KEY_BEGIN_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
)
_PRIVATE_KEY_END_RE = re.compile(
    r"-----END (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
)

SECRET_PATTERNS: List[Tuple[str, re.Pattern]] = [
    # OpenAI / 类 OpenAI 的 sk- 密钥（真实长度远大于示例）
    ("OpenAI/通用 sk- 密钥", re.compile(r"\bsk-[A-Za-z0-9_-]{32,}\b")),
    # GitHub token
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b")),
    # AWS Access Key（真实 AKIA 后跟 16 位大写字母数字；排除官方示例）
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    # Slack token
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    # Google API key
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    # 私钥块
    ("私钥文件内容", _PRIVATE_KEY_BEGIN_RE),
    # 通用「赋值型」密钥：key/secret/token/password = 长随机串
    # 注意：前缀边界用 (?<![A-Za-z0-9]) 而非 \b——下划线属于 \w，若用 \b，
    # db_password / DB_PASSWORD / my_api_key 等常见命名会因「_ 与 p 之间无词边界」而漏检。
    # 命名组 value 供 extract_secrets 提取引号内实际值。
    (
        "疑似硬编码密钥/口令",
        re.compile(
            r"""(?ix)
            (?<![A-Za-z0-9])
            (?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|
               private[_-]?key|client[_-]?secret|passwd|password)
            \b
            \s*[:=]\s*
            ["'](?P<value>[A-Za-z0-9_\-/+=]{20,})["']
            """
        ),
    ),
]

# ---------------------------------------------------------------------------
# 白名单：明确是测试样本/占位符的片段，命中则忽略该行。
# 每个条目是正则，匹配到即视为安全。
# ---------------------------------------------------------------------------
WHITELIST_PATTERNS: List[re.Pattern] = [
    re.compile(r"AKIAIOSFODNN7EXAMPLE"),  # AWS 官方文档示例
    re.compile(r"wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),  # AWS 示例 secret
    re.compile(r"sk-1234567890abcdef"),  # 明显假值
    re.compile(r"sk-xxx+", re.IGNORECASE),
    re.compile(r"your[-_]?(?:secret|api|token|key)", re.IGNORECASE),
    re.compile(r"placeholder", re.IGNORECASE),
    re.compile(r"example[-_]?(?:key|token|secret)", re.IGNORECASE),
    re.compile(r"<[^>]*(?:key|token|secret|password)[^>]*>", re.IGNORECASE),
    re.compile(r"\$\{[^}]*(?:KEY|TOKEN|SECRET|PASSWORD)[^}]*\}"),  # ${ENV_VAR}
    re.compile(r"os\.environ|getenv|process\.env|System\.getenv"),  # 从环境变量读取
    re.compile(
        r"-for-unit-tests"
    ),  # 单元测试占位 token（如 test-token-for-unit-tests）
    re.compile(
        r"test-token-for-[a-z0-9-]+"
    ),  # 单元测试占位 token 的通用形态（如 test-token-for-base64-tests）
]

# 二进制/资源文件后缀直接跳过，避免误报与性能浪费
SKIP_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".jar",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".mp3",
    ".wasm",
    ".so",
    ".dll",
    ".dylib",
    ".exe",
    ".bin",
    ".db",
)


@dataclass
class Finding:
    """一条命中记录（片段已脱敏）。"""

    file: str
    line_no: int
    rule_name: str
    masked_snippet: str


def mask(value: str) -> str:
    """脱敏：只保留首尾少量字符，绝不输出完整凭据。"""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}(len={len(value)})"


def is_whitelisted(line: str) -> bool:
    """判断整行是否命中白名单（测试样本/占位符）。"""
    return any(p.search(line) for p in WHITELIST_PATTERNS)


def scan_text(text: str, file_label: str) -> List[Finding]:
    """逐行扫描文本，返回全部命中记录。

    Args:
        text: 待扫描的文本内容。
        file_label: 报告中展示的文件标识（路径或占位名）。
    """
    findings: List[Finding] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if is_whitelisted(line):
            continue
        for name, pattern in SECRET_PATTERNS:
            m = pattern.search(line)
            if m:
                findings.append(
                    Finding(
                        file=file_label,
                        line_no=idx,
                        rule_name=name,
                        masked_snippet=mask(m.group(0)),
                    )
                )
    return findings


def _extract_builtin_secrets(text: str) -> List[str]:
    """用自研规则 ``SECRET_PATTERNS`` 提取敏感值（含私钥块整块提取）。"""
    secrets: List[str] = []
    seen: set[str] = set()
    lines = text.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if is_whitelisted(line):
            i += 1
            continue
        # 私钥块：整块提取
        begin = _PRIVATE_KEY_BEGIN_RE.search(line)
        if begin:
            block_lines = [line]
            j = i + 1
            while j < n and not _PRIVATE_KEY_END_RE.search(lines[j]):
                block_lines.append(lines[j])
                j += 1
            if j < n:
                block_lines.append(lines[j])
                i = j + 1
            else:
                i = n
            block = "\n".join(block_lines)
            if block not in seen:
                seen.add(block)
                secrets.append(block)
            continue
        # 普通规则：逐条匹配，赋值型取命名组 value
        for _name, pattern in SECRET_PATTERNS:
            for m in pattern.finditer(line):
                value = m.group("value") if "value" in m.groupdict() else m.group(0)
                if value and value not in seen:
                    seen.add(value)
                    secrets.append(value)
        i += 1
    return secrets


# ---------------------------------------------------------------------------
# Gitleaks 规则集成（内嵌规则，无需外部 gitleaks 二进制）
# ---------------------------------------------------------------------------
def shannon_entropy(data: str) -> float:
    """计算字符串的香农熵（bits/char），用于 Gitleaks 的 entropy 阈值过滤。"""
    if not data:
        return 0.0
    counts: Dict[str, int] = {}
    for ch in data:
        counts[ch] = counts.get(ch, 0) + 1
    length = len(data)
    entropy = 0.0
    for cnt in counts.values():
        p = cnt / length
        entropy -= p * math.log2(p)
    return entropy


# 预编译 Gitleaks 规则：把字符串正则编译成 Pattern，避免每次扫描重复编译。
# 同时预编译规则级/全局 allowlist 的正则，降低运行时开销。
def _compile_gitleaks_rules() -> List[Dict[str, Any]]:
    compiled: List[Dict[str, Any]] = []
    for rule in GITLEAKS_RULES:
        try:
            pattern = re.compile(rule["regex"])
        except re.error:
            # 理论上不会发生（生成脚本已校验），防御性跳过
            continue
        allowlists = []
        for al in rule.get("allowlists", []):
            allowlists.append(
                {
                    "regexes": [re.compile(x) for x in al.get("regexes", [])],
                    "stopwords": [s.lower() for s in al.get("stopwords", [])],
                    "regex_target": al.get("regex_target"),
                    "condition": al.get("condition"),
                    "paths": [re.compile(x) for x in al.get("paths", [])],
                }
            )
        compiled.append(
            {
                "id": rule.get("id", ""),
                "pattern": pattern,
                "secret_group": rule.get("secret_group"),
                "entropy": rule.get("entropy"),
                "keywords": rule.get("keywords", []),
                "path": re.compile(rule["path"]) if rule.get("path") else None,
                "allowlists": allowlists,
            }
        )
    return compiled


_GITLEAKS_COMPILED = _compile_gitleaks_rules()
_GLOBAL_ALLOWLIST_REGEXES = [
    re.compile(x) for x in GLOBAL_ALLOWLIST.get("regexes", [])
]
_GLOBAL_ALLOWLIST_PATHS = [re.compile(x) for x in GLOBAL_ALLOWLIST.get("paths", [])]


def _allowlist_hit(
    allowlist: Dict[str, Any],
    match_text: str,
    line_text: str,
    secret_value: str,
) -> bool:
    """判断一次命中是否被某条 allowlist 排除（贴近 Gitleaks 语义）。

    - regex_target: 白名单正则作用于哪段文本（match=命中片段 / line=整行，缺省 secret）
    - regexes: 正则命中即排除
    - stopwords: 敏感值包含任一 stopword（小写）即排除
    - condition=AND: regexes 全部命中才排除；否则任一命中即排除
    """
    target = allowlist.get("regex_target") or "secret"
    if target == "match":
        subject = match_text
    elif target == "line":
        subject = line_text
    else:
        subject = secret_value

    regexes = allowlist.get("regexes") or []
    if regexes:
        hits = [bool(rx.search(subject)) for rx in regexes]
        if allowlist.get("condition") == "AND":
            if hits and all(hits):
                return True
        elif any(hits):
            return True

    stopwords = allowlist.get("stopwords") or []
    if stopwords:
        low = secret_value.lower()
        if any(sw in low for sw in stopwords):
            return True

    return False


def _extract_gitleaks_secrets(text: str, file_path: Optional[str] = None) -> List[str]:
    """用内嵌 Gitleaks 规则提取敏感值。

    行为尽量贴近 Gitleaks：
    - keywords 粗筛：文本（小写）不含该规则任一关键词时跳过（性能优化）。
    - path 规则：仅当提供 ``file_path`` 且路径匹配时生效（纯文本扫描忽略）。
    - 命中后按 secret_group 取精确值（缺省 group(0)）。
    - entropy 阈值：命中值香农熵低于阈值视为误报。
    - allowlist：规则级 + 全局，命中即排除。
    """
    if not text:
        return []
    low_text = text.lower()
    lines = text.splitlines()
    secrets: List[str] = []
    seen: set[str] = set()

    for rule in _GITLEAKS_COMPILED:
        # path 规则：文本扫描（无 file_path）时跳过
        if rule["path"] is not None:
            if not file_path or not rule["path"].search(file_path):
                continue
        # keywords 粗筛：不含任一关键词则跳过
        keywords = rule["keywords"]
        if keywords and not any(kw in low_text for kw in keywords):
            continue

        pattern = rule["pattern"]
        for line in lines:
            if is_whitelisted(line):
                continue
            for m in pattern.finditer(line):
                group = rule["secret_group"]
                try:
                    value = m.group(group) if group is not None else m.group(0)
                except IndexError:
                    value = m.group(0)
                if not value:
                    continue
                # entropy 过滤
                if rule["entropy"] is not None and shannon_entropy(value) < rule["entropy"]:
                    continue
                # allowlist 过滤（规则级）
                if any(
                    _allowlist_hit(al, m.group(0), line, value)
                    for al in rule["allowlists"]
                ):
                    continue
                # allowlist 过滤（全局）
                if any(rx.search(value) for rx in _GLOBAL_ALLOWLIST_REGEXES):
                    continue
                if value not in seen:
                    seen.add(value)
                    secrets.append(value)
    return secrets


def extract_secrets(text: str, file_path: Optional[str] = None) -> List[str]:
    """提取文本中的完整敏感值列表（去重、保持出现顺序）。

    规则来源（二者并列、结果合并去重）：
    - 自研规则 ``SECRET_PATTERNS`` + 白名单；
    - 内嵌 Gitleaks 规则 ``gitleaks_rules.RULES``（keywords/entropy/allowlist 过滤）。

    返回**完整未脱敏**的值，供 secret-guard 插件生成替换映射使用。
    绝不用于日志/报告输出。

    特殊处理：
    - 私钥块：从 ``BEGIN`` 行开始到 ``END`` 行结束的整块内容作为一条敏感值。
    - 赋值型密钥：提取引号内的实际值（``password = "xxx"`` → ``xxx``），
      而非含变量名的整行。
    - ``file_path``：可选，供 Gitleaks 的 path 规则判断（纯文本扫描可省略）。
    """
    secrets: List[str] = []
    seen: set[str] = set()
    for value in _extract_builtin_secrets(text):
        if value not in seen:
            seen.add(value)
            secrets.append(value)
    for value in _extract_gitleaks_secrets(text, file_path):
        if value not in seen:
            seen.add(value)
            secrets.append(value)
    return secrets


def _should_skip(path: str) -> bool:
    """按后缀判断是否跳过（二进制/资源文件）。"""
    return path.lower().endswith(SKIP_SUFFIXES)


def scan_files(paths: Iterable[str]) -> List[Finding]:
    """扫描给定文件列表，返回全部命中记录。

    文件不存在、无权限、读取失败或为二进制后缀时静默跳过，绝不抛异常。
    """
    findings: List[Finding] = []
    for path in paths:
        if _should_skip(path):
            continue
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except OSError:
            continue
        findings.extend(scan_text(text, path))
    return findings


def format_findings(findings: List[Finding]) -> str:
    """把命中记录格式化为脱敏报告文本（每行一条）。"""
    return "\n".join(
        f"  {f.file}:{f.line_no}  [{f.rule_name}]  {f.masked_snippet}" for f in findings
    )
