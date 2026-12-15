"""CodeAgent 规则管理模块"""

import os
import re
import subprocess
import threading
from pathlib import Path

from jarvis.jarvis_utils.output import PrettyOutput

# -*- coding: utf-8 -*-
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import Set
from typing import Tuple

from jarvis.jarvis_agent.builtin_rules import get_builtin_rule
from jarvis.jarvis_agent.builtin_rules import get_builtin_rule_path
from jarvis.jarvis_platform.registry import PlatformRegistry
from jarvis.jarvis_tools.plugin_registry import PluginRegistry
from jarvis.jarvis_utils.template_utils import render_rule_template
from jarvis.jarvis_utils.config import get_central_rules_repo
from jarvis.jarvis_utils.exception_utils import save_exception
from jarvis.jarvis_utils.config import get_data_dir
from jarvis.jarvis_utils.config import get_rules_load_dirs
from jarvis.jarvis_utils.decision import decide_choice
from jarvis.jarvis_utils.utils import daily_check_git_updates

# 注入上下文的单条规则体上限：超过则截断并提示用 load_rule 补取完整文本。
# 完整规则内容仍完整保留在 _loaded_rules，供 load_rule/load_all_rules 等按需读取。
_RULE_INJECT_LIMIT = 4000


def _limit_rule_body(rule_name: str, body: str) -> str:
    """把过长的规则体截短为上下文友好的摘要，避免一次注入打爆窗口。

    保留首部要点与结构；需要完整内容时模型可用 load_rule 读取原文。
    """
    if len(body) <= _RULE_INJECT_LIMIT:
        return body
    head = body[:_RULE_INJECT_LIMIT]
    newline = head.rfind("\n")
    if newline > _RULE_INJECT_LIMIT * 0.7:
        head = body[:newline]
    return (
        head + f"\n\n[注：规则 {rule_name} 内容较长，以上为前部摘要；"
        "涉及具体执行细节前，请先用 `load_rule` 工具加载其完整文本]"
    )


# 预筛候选上限：避免规则上千时把全量规则名+描述塞给 LLM，只保留最相关的 Top-N
_RULE_PRESELECT_TOP_N = 50

# 预筛停用词（单字/无意义词，jieba 分词后过滤）
_RULE_PRESELECT_STOP_WORDS = {
    "的",
    "了",
    "和",
    "与",
    "及",
    "或",
    "在",
    "是",
    "有",
    "我",
    "你",
    "他",
    "她",
    "它",
    "这",
    "那",
    "一个",
    "如何",
    "怎么",
    "怎样",
    "什么",
    "为什么",
    "the",
    "a",
    "an",
    "is",
    "are",
    "to",
    "of",
    "and",
    "or",
    "for",
    "with",
}


def _preselect_rules(
    task_description: str,
    rule_names: List[str],
    desc_by_name: Dict[str, str],
    top_n: int = _RULE_PRESELECT_TOP_N,
) -> List[str]:
    """基于任务描述关键词对规则做粗筛，只保留最相关的 Top-N 候选。

    用 jieba 分词提取任务描述关键词，与每个规则的"名称 + 描述"做子串匹配打分，
    按分数降序取 top_n 条。这是为降低"选择阶段塞给 LLM 的候选量"而做的粗筛，
    最终相关性仍由 LLM 从预筛后的候选里判定。

    返回：
        预筛后的规则名列表。若无法预筛（无关键词 / 无任何匹配 / 异常），
        回退返回全量，避免漏选正确规则。
    """
    try:
        import jieba

        # 提取任务描述关键词（过滤停用词与单字）
        keywords = [
            w.strip()
            for w in jieba.cut(task_description)
            if len(w.strip()) > 1
            and w.strip().lower() not in _RULE_PRESELECT_STOP_WORDS
        ]
        if not keywords:
            return rule_names

        # 对每个规则做关键词匹配打分（名称 + 描述）
        scored: List[Tuple[int, str]] = []
        for rule_name in rule_names:
            haystack = (rule_name + " " + desc_by_name.get(rule_name, "")).lower()
            score = sum(1 for kw in keywords if kw.lower() in haystack)
            scored.append((score, rule_name))

        # 按分数降序排序，再只保留有匹配的候选
        scored.sort(key=lambda x: x[0], reverse=True)
        matched = [rule_name for score, rule_name in scored if score > 0]
        if not matched:
            return rule_names  # 无任何匹配，回退全量

        # 取 Top-N（matched 已按分数降序排列）
        return matched[:top_n]
    except Exception:
        return rule_names  # 异常时回退全量，保证不改变现有行为


class RulesManager:
    """规则管理器，负责加载和管理各种规则"""

    def __init__(self, root_dir: str):
        self.root_dir = root_dir
        # 初始化规则目录列表
        self._init_rules_dirs()
        # 跟踪已加载的规则名称
        self.loaded_rules: Set[str] = set()

        # 私有属性：状态管理
        self._loaded_rules: Dict[
            str, str
        ] = {}  # {rule_name: rule_content} - 已加载的规则内容缓存
        self._merged_rules: str = ""  # 合并后的规则字符串（已加载的规则内容）

        # 自动加载项目 .jarvis/rule.md 文件（项目综述）
        self._load_project_rule_file()
        # 注册为全局规则撤销器（可逆效应），供 PluginRegistry.revoke_plugin 调用
        PluginRegistry.instance().set_rules_revoker(self.unregister_rules_by_plugin)

    def _load_project_rule_file(self) -> None:
        """自动加载项目级综述规则（项目综述）

        依次加载：
        1. `.jarvis/rules/rule.md`（项目综述，优先级最高）
        2. 仓库根 `AGENTS.md`（无则 `CLAUDE.md`，社区通用约定，作为补充来源）

        两者共存时不冲突，合并注入。
        """
        # 使用 load_rule 方法加载，与其他规则一致
        self.load_rule("project:rule")
        # 兼容社区约定：读取仓库根 AGENTS.md / CLAUDE.md，作为项目综述补充
        self.load_rule("project:agents")

    def _read_project_agents_file(self) -> Optional[str]:
        """读取仓库根 AGENTS.md（无则 CLAUDE.md）作为项目综述补充。

        优先级：AGENTS.md > CLAUDE.md。内容按模型最大输入 token 的 80% 预算
        做截断，避免超大文件一次注入打爆上下文窗口。

        返回：
            处理后的内容字符串，若文件不存在或为空则返回 None。
        """
        for filename in ("AGENTS.md", "CLAUDE.md"):
            file_path = os.path.join(self.root_dir, filename)
            if not os.path.isfile(file_path):
                continue
            try:
                with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
                if not content:
                    return None
                # token 预算截断：预算 = 模型最大输入 token 的 80%
                try:
                    from jarvis.jarvis_utils.config import get_max_input_token_count
                    from jarvis.jarvis_utils.embedding import get_context_token_count

                    budget = int(get_max_input_token_count() * 0.8)
                    if get_context_token_count(content) > budget:
                        # 按预算截断到最近换行，保留首部要点
                        head = content[: budget * 4]
                        newline = head.rfind("\n")
                        if newline > budget * 2:
                            head = content[:newline]
                        content = (
                            head
                            + f"\n\n[注：{filename} 内容较长，已按 token 预算截断；"
                            "完整内容请用 `read_code` 工具读取原文]"
                        )
                except Exception:
                    # 截断失败时忽略，保留完整内容
                    pass
                return content
            except Exception:
                # 读取失败时忽略，不影响主流程
                return None
        return None

    def _add_path_comment(self, rule_name: str, rule_content: str) -> str:
        """在规则内容前添加路径注释

        参数:
            rule_name: 规则名称
            rule_content: 规则内容

        返回:
            str: 添加路径注释后的规则内容
        """
        if not rule_content:
            return rule_content

        rule_file_path = self.get_rule_file_path(rule_name)
        if rule_file_path and rule_file_path != "--":
            path_comment = f"<!-- 规则文件路径: {rule_file_path} -->\n"
            return path_comment + rule_content
        return rule_content

    def _init_rules_dirs(self) -> None:
        """初始化规则目录列表，包括配置的目录和中心库"""
        # 基础目录：全局数据目录下的 rules 目录
        self.rules_dirs: List[str] = [os.path.join(get_data_dir(), "rules")]

        # 添加配置的规则加载目录
        self.rules_dirs.extend(get_rules_load_dirs())

        # 中心规则仓库路径（单独存储，优先级最高）
        self.central_repo_path: Optional[str] = None
        central_repo = get_central_rules_repo()
        if central_repo:
            # 支持本地目录路径或Git仓库URL
            expanded = os.path.expanduser(os.path.expandvars(central_repo))
            if os.path.isdir(expanded):
                # 直接使用本地目录（支持Git仓库的子目录）
                self.central_repo_path = expanded
            else:
                # 中心规则仓库存储在数据目录下的特定位置
                self.central_repo_path = os.path.join(
                    get_data_dir(), "central_rules_repo"
                )

                # 确保中心规则仓库被克隆/更新
                if not os.path.exists(self.central_repo_path):
                    try:
                        PrettyOutput.auto_print(
                            f"ℹ️ 正在克隆中心规则仓库: {central_repo}"
                        )
                        subprocess.run(
                            ["git", "clone", central_repo, self.central_repo_path],
                            check=True,
                        )
                    except Exception as e:
                        PrettyOutput.auto_print(f"❌ 克隆中心规则仓库失败: {str(e)}")

        # 执行每日更新检查（后台线程执行，避免阻塞）
        all_dirs_for_update = self.rules_dirs.copy()
        if self.central_repo_path:
            all_dirs_for_update.append(self.central_repo_path)

        def check_rules_updates() -> None:
            try:
                daily_check_git_updates(all_dirs_for_update, "rules")
            except Exception:
                # 静默失败，不影响正常使用
                pass

        threading.Thread(target=check_rules_updates, daemon=True).start()

    def _read_rule_from_dir(self, rules_dir: str, rule_name: str) -> Optional[str]:
        """从 rules 目录中读取指定名称的规则文件

        参数:
            rules_dir: rules 目录路径
            rule_name: 规则名称（支持相对路径，如 deployment/version_release.md）

        返回:
            str: 规则内容，如果未找到则返回 None
        """
        try:
            # 只支持 .md 后缀的文件
            if not rule_name.endswith(".md"):
                rule_name = rule_name + ".md"
            # 支持相对路径（如 deployment/version_release.md）
            rule_file_path = os.path.join(rules_dir, rule_name)
            if os.path.exists(rule_file_path) and os.path.isfile(rule_file_path):
                with open(rule_file_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()

                # 去除 YAML Front Matter 头部
                if content.startswith("---"):
                    lines = content.split("\n")
                    found_first = False
                    found_second = False
                    new_lines = []
                    for line in lines:
                        if not found_second:
                            if line.strip() == "---":
                                if not found_first:
                                    # 找到第一个 ---
                                    found_first = True
                                else:
                                    # 找到第二个 ---，开始收集内容
                                    found_second = True
                            continue
                        new_lines.append(line)
                    content = "\n".join(new_lines).strip()
                else:
                    content = content.strip()

                # 使用jinja2渲染规则模板
                if content:
                    # 使用规则文件所在目录作为模板渲染的上下文
                    content = render_rule_template(
                        content, os.path.dirname(rule_file_path)
                    )
                return content if content else None
        except Exception:
            # 读取规则失败时忽略，不影响主流程
            pass
        return None

    def _get_all_rules_index(self) -> Optional[str]:
        """获取所有可用规则的索引

        扫描所有规则来源（内置、项目、全局、中心库等），
        生成包含描述和路径的索引内容。

        返回:
            str: 索引内容，如果未找到规则则返回 None
        """
        try:
            # 获取所有可用规则
            all_rules = self.get_all_available_rule_names()

            if not all_rules:
                return None

            # 调用内部方法格式化输出
            return self._format_rules_index(all_rules)

        except Exception as e:
            # 生成索引失败时忽略，不影响主流程
            PrettyOutput.auto_print(f"⚠️ 生成规则索引失败: {e}")
            return None

    def _format_rules_index(self, index: dict) -> str:
        """格式化规则索引为 Markdown 输出

        Args:
            index: 规则索引字典（来自 get_all_available_rule_names）

        Returns:
            格式化后的 Markdown 字符串
        """

        if not index:
            return "❌ 未找到任何规则"

        # 格式化为 Markdown 输出
        output_lines = ["# Jarvis 规则索引\n"]

        # 内置规则
        if index.get("builtin"):
            output_lines.append("## 📦 内置规则 (builtin)\n")
            for rule_name in index["builtin"]:
                # 去掉 builtin: 前缀
                name = rule_name.split(":", 1)[1] if ":" in rule_name else rule_name
                # 获取内置规则路径
                rule_path = get_builtin_rule_path(name)
                description = (
                    self._extract_rule_description(rule_path) if rule_path else ""
                )
                if description:
                    output_lines.append(f"- [{description}]({rule_path})")
            output_lines.append("")

        # 文件规则（项目、全局、中心库等）
        if index.get("files"):
            output_lines.append("## 📁 规则文件 (files)\n")
            # 按来源分组
            by_source: dict[str, list[tuple[str, str]]] = {}
            for rule_name in index["files"]:
                if ":" in rule_name:
                    prefix = rule_name.split(":", 1)[0]
                    name = rule_name.split(":", 1)[1]
                else:
                    prefix = "unknown"
                    name = rule_name

                source_labels = {
                    "project": "项目",
                    "global": "全局",
                    "central": "中心库",
                }
                # configN 前缀统一归为"配置目录"
                label = (
                    "配置目录"
                    if prefix.startswith("config")
                    else source_labels.get(prefix, prefix)
                )
                if label not in by_source:
                    by_source[label] = []
                by_source[label].append((rule_name, name))

            # 按来源输出
            for source, rules_list in sorted(by_source.items()):
                output_lines.append(f"### {source}\n")
                for full_name, rel_name in sorted(rules_list, key=lambda x: x[1]):
                    # 根据前缀确定实际文件路径
                    rule_path = ""
                    if full_name.startswith("project:"):
                        rule_path = os.path.join(
                            self.root_dir, ".jarvis", "rules", rel_name
                        )
                    elif full_name.startswith("global:"):
                        rule_path = os.path.join(get_data_dir(), "rules", rel_name)
                    elif full_name.startswith("central:") and self.central_repo_path:
                        rule_path = os.path.join(
                            self.central_repo_path, "rules", rel_name
                        )
                    else:
                        # configN 前缀统一用 get_rule_file_path 解析（避免索引错位）
                        rule_path = self.get_rule_file_path(full_name)

                    description = (
                        self._extract_rule_description(rule_path) if rule_path else ""
                    )
                    if description:
                        output_lines.append(f"- [{description}]({rule_path})")
                output_lines.append("")

        return "\n".join(output_lines)

    def _read_rule_head(self, rule_path: str, max_bytes: int = 4096) -> str:
        """只读取规则文件头部（前 max_bytes 字节），提取描述

        用于 BM25 粗筛，避免读取完整文件内容。

        Args:
            rule_path: 规则文件的绝对路径
            max_bytes: 最大读取字节数，默认 4096

        Returns:
            描述字符串，如果未找到则返回空字符串
        """
        try:
            if not os.path.exists(rule_path):
                return ""
            with open(rule_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(max_bytes)
            # 提取 YAML Front Matter 中的 description
            if content.startswith("---"):
                lines = content.split("\n")
                for i, line in enumerate(lines[1:], 1):
                    if line.strip() == "---":
                        break
                    if line.startswith("description:"):
                        description = line.split(":", 1)[1].strip()
                        return description
            return ""
        except Exception:
            return ""

    def _extract_rule_description(self, rule_path: str) -> str:
        """从规则文件中提取描述

        Args:
            rule_path: 规则文件的绝对路径

        Returns:
            描述字符串，如果未找到则返回空字符串
        """
        try:
            if not os.path.exists(rule_path):
                return ""
            with open(rule_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            # 提取 YAML Front Matter 中的 description
            if content.startswith("---"):
                lines = content.split("\n")
                for i, line in enumerate(lines[1:], 1):
                    if line.strip() == "---":
                        break
                    if line.startswith("description:"):
                        description = line.split(":", 1)[1].strip()
                        return description
            return ""
        except Exception:
            return ""

    def _get_builtin_rules_index(self) -> Optional[str]:
        """自动从规则文件生成索引（规则名：描述）

        扫描 builtin/rules/ 目录，从每个 .md 文件的 YAML Front Matter
        头部提取 description 字段，生成索引内容。

        返回:
            str: 索引内容，如果未找到规则则返回 None
        """
        try:
            from jarvis.jarvis_utils.template_utils import _get_builtin_dir

            # 获取 builtin 目录路径
            builtin_dir = _get_builtin_dir()
            if builtin_dir is None:
                return None

            builtin_rules_dir = builtin_dir / "rules"
            if not builtin_rules_dir.exists() or not builtin_rules_dir.is_dir():
                return None

            # 扫描所有 .md 文件
            index_lines = []
            for root, dirs, files in os.walk(builtin_rules_dir):
                for filename in files:
                    if not filename.endswith(".md"):
                        continue

                    file_path = os.path.join(root, filename)

                    try:
                        with open(
                            file_path, "r", encoding="utf-8", errors="replace"
                        ) as f:
                            content = f.read()

                        # 提取 YAML Front Matter 中的 description
                        description = None
                        if content.startswith("---"):
                            lines = content.split("\n")
                            for i, line in enumerate(lines[1:], 1):
                                if line.strip() == "---":
                                    break
                                if line.startswith("description:"):
                                    description = line.split(":", 1)[1].strip()
                                    break

                        if not description:
                            # 如果没有 description，跳过该规则
                            continue

                        # 使用实际的绝对路径
                        abs_path = os.path.abspath(file_path)

                        # 格式: - [description](absolute_path)
                        index_lines.append(f"- [{description}]({abs_path})")
                    except Exception as e:
                        save_exception(
                            e,
                            module="jarvis_agent.rules_manager",
                            function="_get_builtin_rules_index",
                        )
                        continue

            if not index_lines:
                return None

            # 添加标题和分类
            index_content = "# Jarvis 内置规则列表\n\n"
            index_content += "\n".join(index_lines)

            return index_content

        except Exception as e:
            # 生成索引失败时忽略，不影响主流程
            PrettyOutput.auto_print(f"⚠️ 生成规则索引失败: {e}")
            return None

    def _get_rule_from_builtin_index(self, rule_name: str) -> Optional[str]:
        """从 builtin/rules/ 目录中查找并加载指定名称的规则

        支持两种查找方式：
        1. 直接路径：如 deployment/version_release.md
        2. 短名称：如 solid，会搜索所有规则文件名匹配

        参数:
            rule_name: 规则名称（相对路径或短名称）

        返回:
            str: 规则内容，如果未找到则返回 None
        """
        try:
            from jarvis.jarvis_utils.template_utils import _get_builtin_dir

            # 获取 builtin 目录路径
            builtin_dir = _get_builtin_dir()
            if builtin_dir is None:
                return None

            builtin_rules_dir = builtin_dir / "rules"
            if not builtin_rules_dir.exists() or not builtin_rules_dir.is_dir():
                return None

            # 构造规则文件路径
            if not rule_name.endswith(".md"):
                rule_name = rule_name + ".md"
            rule_file_path = builtin_rules_dir / rule_name

            # 检查规则文件是否存在（支持直接路径）
            if not rule_file_path.exists() or not rule_file_path.is_file():
                # 如果直接路径不存在，尝试搜索文件名匹配
                # 去掉 .md 后缀进行匹配
                search_name = rule_name.replace(".md", "")
                for root, dirs, files in os.walk(builtin_rules_dir):
                    for filename in files:
                        if not filename.endswith(".md"):
                            continue
                        # 检查文件名是否匹配（支持短名称）
                        file_stem = os.path.splitext(filename)[0]
                        if search_name.lower() in file_stem.lower():
                            rule_file_path = Path(root) / filename
                            break
                    else:
                        continue
                    break
                else:
                    return None

            if not rule_file_path.exists() or not rule_file_path.is_file():
                return None

            # 读取规则文件内容
            with open(rule_file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            # 去除 YAML Front Matter 头部
            if content.startswith("---"):
                lines = content.split("\n")
                found_first = False
                found_second = False
                new_lines = []
                for line in lines:
                    if not found_second:
                        if line.strip() == "---":
                            if not found_first:
                                # 找到第一个 ---
                                found_first = True
                            else:
                                # 找到第二个 ---，开始收集内容
                                found_second = True
                        continue
                    new_lines.append(line)
                content = "\n".join(new_lines).strip()
            else:
                content = content.strip()

            # 使用jinja2渲染规则模板
            if content:
                content = render_rule_template(content, str(rule_file_path.parent))

            return content if content else None

        except Exception as e:
            # 读取失败时忽略，不影响主流程
            PrettyOutput.auto_print(f"⚠️ 从规则目录加载规则失败: {e}")
            return None

    def _get_all_rules_dirs(self) -> List[str]:
        """获取所有规则目录（包括项目目录和配置的目录）

        返回:
            List[str]: 规则目录列表，按优先级排序（中心库 > 项目 > 配置目录）
        """
        all_dirs = []
        # 优先级 1: 中心规则仓库（如果有同名规则，以中心仓库为准）
        if (
            self.central_repo_path
            and os.path.exists(self.central_repo_path)
            and os.path.isdir(self.central_repo_path)
        ):
            # 检查中心仓库中是否有 rules 子目录
            central_rules_dir = os.path.join(self.central_repo_path, "rules")
            if os.path.exists(central_rules_dir) and os.path.isdir(central_rules_dir):
                all_dirs.append(central_rules_dir)
            else:
                # 如果没有 rules 子目录，直接使用中心仓库根目录
                all_dirs.append(self.central_repo_path)
        # 优先级 2: 项目 rules 目录
        project_rules_dir = os.path.join(self.root_dir, ".jarvis", "rules")
        if os.path.exists(project_rules_dir) and os.path.isdir(project_rules_dir):
            all_dirs.append(project_rules_dir)
        # 优先级 3-N: 配置的规则目录（不包括中心库）
        all_dirs.extend(self.rules_dirs)
        return all_dirs

    def _get_project_rule_dirs(self) -> List[str]:
        """返回项目级规则目录（按优先级排序，仅返回存在的目录）。

        优先级：.jarvis/rules > .agents/skills > .claude/skills。
        .agents/skills 与 .claude/skills 是社区通用 skill 目录约定，
        其下每个子目录含 SKILL.md（如 .agents/skills/<agent>/SKILL.md），
        作为项目级规则来源与 .jarvis/rules 合并注入。
        """
        dirs = []
        for d in (
            os.path.join(self.root_dir, ".jarvis", "rules"),
            os.path.join(self.root_dir, ".agents", "skills"),
            os.path.join(self.root_dir, ".claude", "skills"),
        ):
            if os.path.exists(d) and os.path.isdir(d):
                dirs.append(d)
        return dirs

    def get_named_rule(self, rule_name: str) -> Optional[str]:
        """从 rules 目录中获取指定名称的规则

        规则名称格式：前缀:规则名
        前缀说明：
        - builtin: - 内置规则目录（jarvis源码/builtin/rules）
        - project: - 项目 .jarvis/rules 目录文件
        - global: - 全局 ~/.jarvis/rules 目录文件
        - central: - 中心规则仓库文件
        - config1:, config2: - 配置的规则目录文件
        - 无前缀 - builtin/rules/rule.md 索引或内置规则

        参数:
            rule_name: 规则名称（可能包含前缀）

        返回:
            str: 规则内容，如果未找到则返回 None
        """
        try:
            # 解析前缀
            if ":" in rule_name:
                prefix, actual_name = rule_name.split(":", 1)
                if not actual_name:
                    return None

                # 处理 builtin 前缀
                if prefix == "builtin":
                    try:
                        from jarvis.jarvis_utils.template_utils import _get_builtin_dir

                        builtin_dir = _get_builtin_dir()
                        if builtin_dir is not None:
                            builtin_rules_dir = builtin_dir / "rules"
                            if (
                                builtin_rules_dir.exists()
                                and builtin_rules_dir.is_dir()
                            ):
                                rule_content = self._read_rule_from_dir(
                                    str(builtin_rules_dir), actual_name
                                )
                                if rule_content:
                                    return self._add_path_comment(
                                        rule_name, rule_content
                                    )
                                return None
                    except Exception as e:
                        save_exception(
                            e,
                            module="jarvis_agent.rules_manager",
                            function="get_named_rule",
                        )
                        pass
                    return None

                # 处理 project 前缀
                if prefix == "project":
                    # 特殊规则：project:agents 读取仓库根 AGENTS.md/CLAUDE.md
                    if actual_name == "agents":
                        agents_content = self._read_project_agents_file()
                        if agents_content:
                            return self._add_path_comment(rule_name, agents_content)
                        return None
                    # 按优先级查找项目级规则目录（.jarvis/rules > .agents/skills > .claude/skills）
                    for project_rules_dir in self._get_project_rule_dirs():
                        rule_content = self._read_rule_from_dir(
                            project_rules_dir, actual_name
                        )
                        if rule_content:
                            return self._add_path_comment(rule_name, rule_content)
                    return None

                # 处理 global 前缀
                if prefix == "global":
                    global_rules_dir = os.path.join(get_data_dir(), "rules")
                    if os.path.exists(global_rules_dir) and os.path.isdir(
                        global_rules_dir
                    ):
                        rule_content = self._read_rule_from_dir(
                            global_rules_dir, actual_name
                        )
                        if rule_content:
                            return self._add_path_comment(rule_name, rule_content)
                    return None

                # 处理 central 和 config 前缀
                if prefix == "central" or prefix.startswith("config"):
                    all_rules_dirs = self._get_all_rules_dirs()
                    target_idx = -1
                    if prefix == "central" and len(all_rules_dirs) > 0:
                        target_idx = 0
                    elif prefix.startswith("config"):
                        try:
                            config_num = int(prefix[6:])
                            # configN 对应 rules_dirs[N]（N>=1，rules_dirs[0] 为全局目录）
                            if 1 <= config_num < len(self.rules_dirs):
                                target_idx = (
                                    len(all_rules_dirs) - len(self.rules_dirs)
                                ) + config_num
                        except ValueError:
                            pass

                    if 0 <= target_idx < len(all_rules_dirs):
                        rules_dir = all_rules_dirs[target_idx]
                        if os.path.exists(rules_dir) and os.path.isdir(rules_dir):
                            rule_content = self._read_rule_from_dir(
                                rules_dir, actual_name
                            )
                            if rule_content:
                                return self._add_path_comment(rule_name, rule_content)
                    return None

                # 未知前缀
                return None

            # 无前缀：按优先级查找（rule.md 索引 > 内置规则 > 配置规则目录）
            # 优先级 1: 从 rule.md 索引文件中查找
            indexed_rule = self._get_rule_from_builtin_index(rule_name)
            if indexed_rule:
                return self._add_path_comment(rule_name, indexed_rule)

            # 优先级 2: 从内置规则中查找
            builtin_rule = get_builtin_rule(rule_name)
            if builtin_rule:
                return self._add_path_comment(rule_name, builtin_rule)

            # 优先级 3: 从配置的规则目录中按文件名查找
            # 支持插件规则（rules_load_dirs）用短名直接加载，如 '<rule:orchestrator>'
            for rules_dir in self._get_all_rules_dirs():
                if not (os.path.exists(rules_dir) and os.path.isdir(rules_dir)):
                    continue
                rule_content = self._read_rule_from_dir(rules_dir, rule_name)
                if rule_content:
                    return self._add_path_comment(rule_name, rule_content)

            return None
        except Exception as e:
            # 读取规则失败时忽略，不影响主流程
            PrettyOutput.auto_print(f"⚠️ 读取规则失败: {e}")
            return None

    def get_all_available_rule_names(self) -> dict[str, List[str]]:
        """获取所有可用的规则名称，按来源分类

        返回:
            dict[str, List[str]]: 按来源分类的规则名称字典
                - "builtin": 内置规则列表
                - "files": 规则目录中的文件规则列表（带来源前缀）
        """
        from jarvis.jarvis_agent.builtin_rules import list_builtin_rule_entries

        # 自动选择候选只取"入口"规则（SKILL.md / 顶层 .md），伴生文档不作独立可选规则
        result = {
            "builtin": [f"builtin:{rule}" for rule in list_builtin_rule_entries()],
            "files": [],
        }

        # 收集规则目录中的文件规则（支持递归遍历子目录）
        all_rules_dirs = self._get_all_rules_dirs()
        # 追加项目级社区 skill 目录（.agents/skills、.claude/skills），与 .jarvis/rules 同用 project: 前缀
        # 注意去重：.jarvis/rules 已在 _get_all_rules_dirs 中，避免重复扫描
        for d in self._get_project_rule_dirs():
            if d not in all_rules_dirs:
                all_rules_dirs.append(d)
        for idx, rules_dir in enumerate(all_rules_dirs):
            if os.path.exists(rules_dir) and os.path.isdir(rules_dir):
                # 确定来源前缀（根据实际来源动态判断）
                # 检查是否为中心规则仓库
                is_central = False
                if self.central_repo_path:
                    central_rules_dir = os.path.join(self.central_repo_path, "rules")
                    if (
                        rules_dir == central_rules_dir
                        or rules_dir == self.central_repo_path
                    ):
                        is_central = True

                # 检查是否为项目规则目录（.jarvis/rules 或社区 skill 目录）
                is_project = rules_dir in self._get_project_rule_dirs()

                # 根据实际来源分配前缀
                global_rules_dir = os.path.join(get_data_dir(), "rules")

                if is_central:
                    prefix = "central:"
                elif is_project:
                    prefix = "project:"
                elif rules_dir == global_rules_dir:
                    # 全局规则目录
                    prefix = "global:"
                else:
                    # 配置的规则目录：按 rules_dirs 中的实际索引编号
                    # （rules_dirs[0] 为全局目录用 global: 前缀，故 config 从 1 开始）
                    try:
                        config_num = self.rules_dirs.index(rules_dir)
                    except ValueError:
                        config_num = -1
                    prefix = f"config{config_num}:" if config_num >= 1 else "config0:"

                try:
                    for root, dirs, files in os.walk(rules_dir, topdown=True):
                        # 若当前目录含 skill.md（不区分大小写），则不再遍历子层
                        if any(
                            f.lower() == "skill.md"
                            for f in os.listdir(root)
                            if os.path.isfile(os.path.join(root, f))
                        ):
                            dirs.clear()
                        for filename in files:
                            if filename.endswith(".md"):
                                file_path = os.path.join(root, filename)
                                if os.path.isfile(file_path):
                                    # 计算相对于规则目录的路径作为规则名称
                                    rel_path = os.path.relpath(file_path, rules_dir)
                                    # 规则名称带来源前缀（如 project:deployment/version_release.md）
                                    prefixed_name = prefix + rel_path
                                    result["files"].append(prefixed_name)
                except Exception as e:
                    save_exception(
                        e,
                        module="jarvis_agent.rules_manager",
                        function="get_all_available_rule_names",
                    )
                    continue

        return result

    def load_all_rules(self, rule_names: Optional[str] = None) -> Tuple[str, Set[str]]:
        """加载所有规则并合并

        向后兼容方法：内部使用新的状态管理机制

        参数:
            rule_names: 规则名称列表（逗号分隔）

        返回:
            (merged_rules, loaded_rule_names): 合并后的规则字符串和已加载的规则名称列表
        """
        loaded_rule_names: Set[str] = set()

        # 如果指定了 rule_names，加载这些规则
        if rule_names:
            rule_list = [name.strip() for name in rule_names.split(",") if name.strip()]
            for rule_name in rule_list:
                if self.load_rule(rule_name):
                    loaded_rule_names.add(rule_name)

        # 获取合并后的规则内容
        merged_rules = self.get_loaded_rules_content()

        if merged_rules:
            return merged_rules, loaded_rule_names
        return "", set()

    def load_rule(self, name: str) -> bool:
        """加载指定名称的规则

        参数:
            name: 规则名称

        返回:
            bool: 是否成功加载
        """
        # 如果规则已经加载，直接返回True
        if name in self.loaded_rules:
            return True

        # 尝试获取规则内容
        rule_content = self.get_named_rule(name)
        if rule_content is None:
            return False

        # 加载规则到缓存
        self._loaded_rules[name] = rule_content
        # 标记规则为已加载
        self.loaded_rules.add(name)
        # 重新合并已加载的规则
        self._merge_loaded_rules()

        # 可逆效应登记：若规则来自插件目录，登记到 PluginRegistry，
        # 供插件卸载时精确撤销。
        plugin_name = self._infer_source_plugin(self.get_rule_file_path(name))
        if plugin_name:
            PluginRegistry.instance().register_rule(plugin_name, name)

        return True

    @staticmethod
    def _infer_source_plugin(file_path: str) -> Optional[str]:
        """从规则文件路径反推来源插件名（可逆效应来源识别）。

        当路径形如 <...>/plugins/<plugin_name>/rules/xxx.md 时返回插件名，
        否则返回 None（表示非插件来源的规则）。
        """
        try:
            p = Path(file_path)
            parts = p.parts
            for i, part in enumerate(parts):
                if part == "plugins" and i + 1 < len(parts):
                    return parts[i + 1]
        except Exception:
            pass
        return None

    def unregister_rules_by_plugin(self, plugin_name: str) -> int:
        """撤销指定插件注册的全部规则（可逆效应）。

        从 PluginRegistry 读取该插件登记的规则名并逐个卸载，同时清理
        PluginRegistry 中该插件的登记。

        参数:
            plugin_name: 插件名

        返回:
            int: 被撤销的规则数量
        """
        registry = PluginRegistry.instance()
        rule_names = registry.get_plugin_rules(plugin_name)
        count = 0
        for name in rule_names:
            if self.unload_rule(name):
                count += 1
        # 仅清理 PluginRegistry 中该插件的规则登记（不影响工具登记）
        registry.clear_rules(plugin_name)
        return count

    def unload_rule(self, name: str) -> bool:
        """卸载指定名称的规则

        参数:
            name: 规则名称

        返回:
            bool: 是否成功卸载
        """
        # 如果规则未加载，返回False
        if name not in self.loaded_rules:
            return False

        # 卸载规则
        self.loaded_rules.remove(name)
        # 同时从规则内容缓存中移除
        if name in self._loaded_rules:
            del self._loaded_rules[name]
        # 重新合并已加载的规则
        self._merge_loaded_rules()

        return True

    def get_loaded_rules_content(self) -> str:
        """获取所有已加载规则的合并内容

        返回:
            str: 合并后的规则内容
        """
        return self._merged_rules

    def get_injectable_rules_content(self) -> str:
        """返回注入提示词用的规则内容。

        策略（自动/强触发载入的规则）：
        - 有描述：只注入描述 + 建议，正文不进上下文，由模型按需用 load_rule 取全文；
        - 无描述：注入正文（单条超过 _RULE_INJECT_LIMIT 时截短为摘要）。

        显式指定（@rule:xxx）的规则不走此法，由调用方直接取完整正文。
        API 展示等场景仍用 get_loaded_rules_content 的完整内容。
        """
        parts = []
        for rule_name in sorted(self.loaded_rules):
            body = self._loaded_rules.get(rule_name)
            if body is None:
                continue
            rule_path = self.get_rule_file_path(rule_name)
            description = ""
            if rule_path and rule_path != "--":
                description = self._extract_rule_description(rule_path) or ""
            if description:
                parts.append(
                    f"**规则描述**: {description}\n\n"
                    f"[注：规则 {rule_path} 已载入但正文未注入；"
                    "若与本任务相关，请先用 `load_rule` 工具加载其完整文本]"
                )
            else:
                parts.append(_limit_rule_body(rule_name, body))
        return "\n\n".join(parts)

    def get_rule_status(self, name: str) -> str:
        """获取规则的状态

        参数:
            name: 规则名称

        返回:
            str: 规则状态（"loaded", "not_loaded"）
        """
        if name in self.loaded_rules or name in self._loaded_rules:
            return "loaded"
        else:
            return "not_loaded"

    def _merge_loaded_rules(self) -> None:
        """合并所有已加载的规则内容"""
        if not self.loaded_rules:
            self._merged_rules = ""
            return

        combined_parts = []
        # 遍历所有已加载的规则
        for rule_name in sorted(self.loaded_rules):
            if rule_name in self._loaded_rules:
                # 获取规则文件路径
                rule_path = self.get_rule_file_path(rule_name)
                # 提取规则描述
                description = ""
                if rule_path and rule_path != "--":
                    description = self._extract_rule_description(rule_path)
                # 格式化规则内容（路径已在 _add_path_comment 中添加）
                if description:
                    # 在规则内容前添加描述（路径注释已由 _add_path_comment 添加）
                    rule_content = f"**规则描述**: {description}\n\n{self._loaded_rules[rule_name]}"
                else:
                    rule_content = self._loaded_rules[rule_name]
                combined_parts.append(rule_content)

        if combined_parts:
            self._merged_rules = "\n\n".join(combined_parts)
        else:
            self._merged_rules = ""

    def get_rule_file_path(self, rule_name: str) -> str:
        """获取规则文件的绝对路径

        参数:
            rule_name: 规则名称（可能包含前缀，如 builtin:, project:, global: 等）

        返回:
            str: 规则文件的绝对路径，如果无法获取则返回 "--"
        """
        try:
            # 解析前缀
            if ":" in rule_name:
                prefix, actual_name = rule_name.split(":", 1)

                # 处理 builtin 前缀
                if prefix == "builtin":
                    try:
                        from jarvis.jarvis_utils.template_utils import _get_builtin_dir

                        builtin_dir = _get_builtin_dir()
                        if builtin_dir is not None:
                            builtin_rules_dir = builtin_dir / "rules"
                            return str(builtin_rules_dir / actual_name)
                    except Exception as e:
                        save_exception(
                            e,
                            module="jarvis_agent.rules_manager",
                            function="get_rule_file_path",
                        )
                        pass

                # 处理 project 前缀
                elif prefix == "project":
                    # 特殊规则：project:agents 对应仓库根 AGENTS.md/CLAUDE.md
                    if actual_name == "agents":
                        for filename in ("AGENTS.md", "CLAUDE.md"):
                            p = os.path.join(self.root_dir, filename)
                            if os.path.isfile(p):
                                return p
                        return "--"
                    # 按优先级返回项目级规则目录下的路径（.jarvis/rules > .agents/skills > .claude/skills）
                    # 兼容不带 .md 后缀的规则名：用补 .md 的路径判断存在性，
                    # 但返回 actual_name 原样（与 central/config 分支一致，不补后缀）
                    for project_rules_dir in self._get_project_rule_dirs():
                        probe = os.path.join(project_rules_dir, actual_name)
                        if os.path.isfile(probe) or os.path.isfile(probe + ".md"):
                            return probe
                    return "--"

                # 处理 global 前缀
                elif prefix == "global":
                    return os.path.join(get_data_dir(), "rules", actual_name)

                # 处理 central 和 config 前缀
                elif prefix == "central" or prefix.startswith("config"):
                    all_rules_dirs = self._get_all_rules_dirs()
                    target_idx = -1
                    if prefix == "central" and len(all_rules_dirs) > 0:
                        target_idx = 0
                    elif prefix.startswith("config"):
                        try:
                            config_num = int(prefix[6:])
                            # configN 对应 rules_dirs[N]（N>=1，rules_dirs[0] 为全局目录）
                            if 1 <= config_num < len(self.rules_dirs):
                                target_idx = (
                                    len(all_rules_dirs) - len(self.rules_dirs)
                                ) + config_num
                        except ValueError:
                            pass

                    if 0 <= target_idx < len(all_rules_dirs):
                        return os.path.join(all_rules_dirs[target_idx], actual_name)

            # 对于内置规则，尝试获取路径
            try:
                from jarvis.jarvis_agent.builtin_rules import get_builtin_rule_path

                path = get_builtin_rule_path(rule_name)
                if path:
                    return path
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_agent.rules_manager",
                    function="get_rule_file_path",
                )
                pass

            return "--"
        except Exception:
            return "--"

    def get_rule_preview(self, rule_name: str) -> str:
        """获取规则内容的前100个字符作为预览

        参数:
            rule_name: 规则名称

        返回:
            str: 规则内容的前100个字符，如果读取失败则返回 "--"
        """
        try:
            # 优先从缓存中获取
            if rule_name in self._loaded_rules:
                content: str | None = self._loaded_rules[rule_name]
            else:
                # 从文件或内置规则中获取
                content = self.get_named_rule(rule_name)

            if content:
                # 移除换行符和多余空格，保留前100个字符
                preview = content.replace("\n", " ").strip()
                return preview[:100] + "..." if len(preview) > 100 else preview
            return "--"
        except Exception:
            return "--"

    def get_all_rules_with_status(self) -> List[Tuple[str, str, bool, str]]:
        """获取所有规则及其加载状态

        返回:
            List[Tuple[str, str, bool, str]]: (规则名称, 内容预览, 是否已加载, 文件路径) 列表
        """
        rules_info = []
        available_rules = self.get_all_available_rule_names()

        # 处理内置规则
        for rule_name in available_rules.get("builtin", []):
            # 从带前缀的名称中提取实际规则名称（去掉 "builtin:" 前缀）
            actual_rule_name = (
                rule_name.split(":", 1)[1] if ":" in rule_name else rule_name
            )
            # 对于内置规则，直接使用 get_builtin_rule() 获取预览
            # 因为新格式的规则名称（如 architecture_design:clean_code.md）
            # 会被 get_named_rule() 误解析为带前缀的规则
            try:
                from jarvis.jarvis_agent.builtin_rules import get_builtin_rule

                rule_content = get_builtin_rule(actual_rule_name)
                if rule_content:
                    # 移除换行符和多余空格，保留前100个字符
                    preview = rule_content.replace("\n", " ").strip()
                    preview = preview[:100] + "..." if len(preview) > 100 else preview
                else:
                    preview = "--"
            except Exception:
                preview = "--"
            # 检查状态：只有明确加载的规则才显示为已加载
            # 同时检查带前缀和不带前缀的名称，向后兼容
            is_loaded = (
                rule_name in self.loaded_rules or actual_rule_name in self.loaded_rules
            )
            # 获取内置规则的实际文件路径
            try:
                from jarvis.jarvis_agent.builtin_rules import get_builtin_rule_path

                file_path = get_builtin_rule_path(actual_rule_name) or "内置规则"
            except Exception:
                file_path = self.get_rule_file_path(rule_name)
            rules_info.append((rule_name, preview, is_loaded, file_path))

        # 处理文件规则
        for rule_name in available_rules.get("files", []):
            preview = self.get_rule_preview(rule_name)
            file_path = self.get_rule_file_path(rule_name)
            # 检查状态：只有明确加载的规则才显示为已加载
            is_loaded = rule_name in self.loaded_rules
            rules_info.append((rule_name, preview, is_loaded, file_path))

        # 处理内置规则索引文件 builtin/rules/rule.md
        try:
            from jarvis.jarvis_utils.template_utils import _get_builtin_dir

            builtin_dir = _get_builtin_dir()
            if builtin_dir is not None:
                builtin_rule_path = builtin_dir / "rules" / "rule.md"
                if builtin_rule_path.exists() and builtin_rule_path.is_file():
                    preview = self.get_rule_preview("builtin_rules")
                    # 检查状态：使用新的状态管理机制
                    is_loaded = "builtin_rules" in self.loaded_rules
                    rules_info.append(
                        ("builtin_rules", preview, is_loaded, str(builtin_rule_path))
                    )
        except Exception as e:
            save_exception(
                e,
                module="jarvis_agent.rules_manager",
                function="get_all_rules_with_status",
            )
            pass

        # 处理动态加载的规则（通过 load_rule 工具加载的规则）
        # 这些规则可能不在 available_rules 中，但需要显示在侧边栏
        existing_rule_names = {info[0] for info in rules_info}
        for rule_name, rule_content in self._loaded_rules.items():
            if rule_name not in existing_rule_names:
                # 生成预览
                preview = rule_content.replace("\n", " ").strip()
                preview = preview[:100] + "..." if len(preview) > 100 else preview
                # 检查状态：动态加载的规则默认为已加载
                is_loaded = True
                # 尝试从规则内容中提取文件路径
                file_path = "动态加载"
                if rule_content.startswith("## 规则文件路径:"):
                    # 从规则内容中提取文件路径
                    first_line = rule_content.split("\n")[0]
                    path_part = first_line.replace("## 规则文件路径:", "").strip()
                    if path_part:
                        file_path = path_part
                rules_info.append((rule_name, preview, is_loaded, file_path))

        # 排序：已加载的规则放在最底部，未加载的规则按目录排序
        # 使用 (is_loaded, rule_name) 作为排序键，确保 False(未加载) 在前，True(已加载) 在后
        rules_info.sort(key=lambda x: (x[2], x[0]))

        return rules_info

    def select_rule_by_task(self, task_description: str) -> Optional[List[str]]:
        """根据任务描述，让模型自动选择最合适的规则（最多3个）

        参数:
            task_description: 任务描述字符串

        返回:
            Optional[List[str]]: 推荐的规则名称列表（带前缀，如 builtin:xxx.md），
                                如果无法选择则返回 None，最多返回3个规则
        """
        # 自动选择上限：宁可让模型中途用 load_rule 补载，也不要一次注入太多规则体
        MAX_AUTO_RULES = 3
        try:
            # 插件规则选择器（rule_selectors 扩展点）：无选择器时零开销直接跳过
            from jarvis.jarvis_agent.rule_selectors import RuleSelectorRegistry

            selector_registry = RuleSelectorRegistry.instance()
            if selector_registry.has_selectors():
                replaced = selector_registry.select(
                    task_description, {"rules_manager": self}
                )
                if replaced is not None:
                    return replaced
            # 获取所有可用规则
            all_rules_dict = self.get_all_available_rule_names()
            if not all_rules_dict:
                PrettyOutput.auto_print("⚠️  无法获取规则索引")
                return None

            # 将所有规则扁平化为列表，用于编号
            all_rules_list = []
            for category, rules in all_rules_dict.items():
                all_rules_list.extend(rules)

            if not all_rules_list:
                PrettyOutput.auto_print("⚠️  没有可用的规则")
                return None

            # 预取全部候选描述，供两级选择复用（描述优先取 YAML Front Matter）
            desc_by_name = {}
            for rule_name in all_rules_list:
                rule_path = self.get_rule_file_path(rule_name)
                description = ""
                if rule_path and rule_path != "--":
                    description = self._extract_rule_description(rule_path) or ""
                if not description:
                    preview = self.get_rule_preview(rule_name)
                    description = (
                        f"（内容预览: {preview}）"
                        if preview and preview != "--"
                        else "（无描述）"
                    )
                desc_by_name[rule_name] = description

            # 直接对全量候选做一次 normal 选择（不再经 cheap 窄化，避免弱模型筛丢正确规则）
            # 先做关键词粗筛，只保留最相关的 Top-N 候选，降低塞给 LLM 的候选量；
            # 预筛无匹配/无关键词/异常时回退全量，保证不改变现有行为。
            prescreened = _preselect_rules(
                task_description, all_rules_list, desc_by_name
            )
            if len(prescreened) < len(all_rules_list):
                PrettyOutput.auto_print(
                    f"🔍 规则预筛: {len(all_rules_list)} → {len(prescreened)} 个候选"
                )
            top_rules = prescreened

            # 构造编号列表（全量候选）
            numbered_rules = ""
            for i, rule_name in enumerate(top_rules, 1):
                description = desc_by_name.get(rule_name, "（无描述）")
                numbered_rules += f"{i}. {rule_name}\n   描述: {description}\n"

            # 构造 prompt，要求模型返回编号
            prompt = f"""请根据以下任务描述，从可用规则中选出最合适的规则。

<task_description>
{task_description}
</task_description>

<available_rules>
{numbered_rules}
</available_rules>

要求：
一、仔细分析任务描述，选出与之匹配的规则
二、**数量限制**：最多选 1 到 {MAX_AUTO_RULES} 条，不要超过 {MAX_AUTO_RULES} 条
三、如有多个相关规则，只选最相关的 1 到 {MAX_AUTO_RULES} 条，不要选太多
四、**重要**：如果没有合适规则、或规则与任务无关，可返回 "NONE" 或 "none"
五、**任务不需要规则**：如果任务非常简单（如寒暄、简单计算、查询时间等），不需要任何规则/技能就能完成，请返回 "__NO_RULES_NEEDED__"
六、请按下式返回序号：<NUM>序号1,序号2,序号3,序号4,序号5</NUM>
七、示例：<NUM>5</NUM> 或 <NUM>2,3,5,7,9</NUM> 或 <NUM>none</NUM> 或 <NUM>__NO_RULES_NEEDED__</NUM>
八、多个序号之间用逗号分隔，不要留空格
九、只返回 <NUM> 标签内的内容，不要有其他任何输出

所选规则序号："""

            def _select_with_normal_model() -> str:
                """现有流程：用 normal 模型选择规则编号。"""
                registry = PlatformRegistry.get_global_platform_registry()
                model = registry.create_platform(platform_type="normal")
                if model is None:
                    PrettyOutput.auto_print("⚠️  无法创建 normal 类型模型")
                    return ""
                # 调用模型选择规则（关闭输出抑制，允许模型输出分析过程）
                model.set_suppress_output(False)
                try:
                    return model.chat_until_success(prompt).strip()
                finally:
                    model.set_suppress_output(True)

            # 优先用结构化评估模型做候选选择：它只接受 JSON 协议，
            # 无法消费自然语言提示词，故走 decide_choice 做协议转换。
            # 未配置评估模型或调用失败时，decide_choice 内部会回退到现有流程。
            picked_rules = decide_choice(
                task_description,
                {
                    rule_name: desc_by_name.get(rule_name, "（无描述）")
                    for rule_name in top_rules
                },
                lambda: None,
                max_select=MAX_AUTO_RULES,
            )
            if picked_rules:
                PrettyOutput.auto_print(
                    f"✅ 结构化评估模型选出 {len(picked_rules)} 个规则"
                )
                return picked_rules

            # 结构化评估模型未选出候选（未配置/失败/无匹配）时，走现有 normal 流程。
            # 注意：这里不能再用 decide()，因为该 prompt 是自然语言协议，
            # 结构化评估模型无法消费，只会白白失败一次。
            response = _select_with_normal_model()
            if not response:
                return None
            # 从响应中提取<NUM>标签内的内容
            import re

            num_match = re.search(r"<NUM>(.*?)</NUM>", response, re.DOTALL)

            if not num_match:
                # 如果没有找到<NUM>标签，尝试直接解析响应
                selected_index_str = response.strip()
            else:
                selected_index_str = num_match.group(1).strip()
            # 验证返回值
            if selected_index_str and selected_index_str == "__NO_RULES_NEEDED__":
                PrettyOutput.auto_print("✅ 任务简单，无需安装技能即可直接完成")
                return ["__NO_RULES_NEEDED__"]

            if not selected_index_str or selected_index_str.lower() == "none":
                PrettyOutput.auto_print("⚠️  本地规则匹配：没有合适的规则")
                return None

            # 解析编号（支持多个编号，用逗号分隔）
            try:
                # 尝试按逗号分割编号
                index_strings = selected_index_str.split(",")
                selected_indices = []
                for idx_str in index_strings:
                    idx = int(idx_str.strip())
                    # 验证编号范围
                    if 1 <= idx <= len(top_rules):
                        selected_indices.append(idx)
                    else:
                        PrettyOutput.auto_print(f"⚠️  模型返回的编号超出范围: {idx}")

                # 如果没有有效编号，返回None
                if not selected_indices:
                    return None

                # 限制最多返回 MAX_AUTO_RULES 个规则
                selected_indices = selected_indices[:MAX_AUTO_RULES]
            except ValueError:
                PrettyOutput.auto_print(
                    f"⚠️  模型返回的编号格式错误: {selected_index_str}"
                )
                return None

            # 获取规则名称列表（带前缀）
            rule_names = []
            for index in selected_indices:
                rule_name = top_rules[index - 1]
                # 验证规则是否存在
                if self.get_named_rule(rule_name):
                    rule_names.append(rule_name)
                else:
                    PrettyOutput.auto_print(f"⚠️  选中的规则不存在: {rule_name}")

            # 返回规则名称列表前，进行内容过滤
            if rule_names:
                PrettyOutput.auto_print(f"🔍 初始选择的规则: {', '.join(rule_names)}")
                # 加载规则内容并进行过滤
                filtered_rules = self._filter_rules_by_content(
                    task_description, rule_names
                )
                # 插件规则选择器（rule_selectors 扩展点）：对过滤结果做二次过滤/修改
                if filtered_rules and selector_registry.has_selectors():
                    filtered_rules = selector_registry.filter_rules(
                        task_description,
                        filtered_rules,
                        {"rules_manager": self},
                    )
                if filtered_rules:
                    PrettyOutput.auto_print(
                        f"✅ 过滤后的规则: {', '.join(filtered_rules)}"
                    )
                    return filtered_rules

            return None

        except Exception as e:
            PrettyOutput.auto_print(f"⚠️  根据任务选择规则失败: {e}")
            return None

    def _filter_rules_by_content(
        self, task_description: str, rule_names: List[str]
    ) -> List[str]:
        """根据规则内容过滤掉不相关的规则

        参数:
            task_description: 任务描述字符串
            rule_names: 待过滤的规则名称列表

        返回:
            List[str]: 过滤后的相关规则名称列表
        """
        try:
            # 加载所有选中规则的内容
            rules_content = []
            for rule_name in rule_names:
                rule_content = self.get_named_rule(rule_name)
                if rule_content:
                    # 只使用前 2000 个字符，避免上下文过长
                    content_preview = (
                        rule_content[:2000] + "..."
                        if len(rule_content) > 2000
                        else rule_content
                    )
                    rules_content.append(
                        f"规则名称：{rule_name}\n规则内容：\n{content_preview}"
                    )
                else:
                    PrettyOutput.auto_print(f"⚠️  无法加载规则内容: {rule_name}")

            if not rules_content:
                return rule_names  # 如果无法加载内容，返回原始规则

            # 构造过滤 prompt
            all_rules_text = "\n\n".join(
                [f"规则{i + 1}:\n{content}" for i, content in enumerate(rules_content)]
            )

            prompt = f"""请根据任务描述，从下面的规则中选出真正相关的规则。

<task_description>
{task_description}
</task_description>

<candidate_rules>
{all_rules_text}
</candidate_rules>

要求：
一、仔细阅读每条规则的完整内容，判断它是否真的与任务相关
二、**保守策略**：如果不确定某条规则是否相关，倾向保留它
三、只选内容确实与任务匹配的规则
四、如果没有相关规则，返回 "none"
五、**任务不需要规则**：如果任务非常简单（如寒暄、简单计算、查询时间等），不需要任何规则/技能就能完成，请返回 "__NO_RULES_NEEDED__"
六、请按下式返回规则名称：<VALID>规则名称1,规则名称2</VALID>
七、示例：<VALID>builtin:xxx.md</VALID> 或 <VALID>project:yyy.md,global:zzz.md</VALID> 或 <VALID>__NO_RULES_NEEDED__</VALID>
八、多个规则名称之间用逗号分隔，不要留空格
九、只返回 <VALID> 标签内的内容，不要有其他任何输出

所选规则名称："""

            # 调用模型进行过滤
            registry = PlatformRegistry.get_global_platform_registry()
            model = registry.create_platform(platform_type="normal")
            if model is None:
                PrettyOutput.auto_print("⚠️  无法创建 normal 类型模型，跳过过滤")
                return rule_names

            # 调用模型过滤规则（关闭输出抑制，允许模型输出分析过程）
            model.set_suppress_output(False)
            response = model.chat_until_success(prompt).strip()
            model.set_suppress_output(True)

            # 从响应中提取<VALID>标签内的内容
            import re

            valid_match = re.search(r"<VALID>(.*?)</VALID>", response, re.DOTALL)

            if not valid_match:
                # 如果没有找到<VALID>标签，尝试直接解析响应
                valid_rules_str = response.strip()
            else:
                valid_rules_str = valid_match.group(1).strip()
            # 验证返回值
            if valid_rules_str and valid_rules_str == "__NO_RULES_NEEDED__":
                PrettyOutput.auto_print("✅ 任务简单，无需安装技能即可直接完成")
                return ["__NO_RULES_NEEDED__"]

            if not valid_rules_str or valid_rules_str.lower() == "none":
                return []

            # 解析规则名称
            valid_rule_names = []
            for rule_name in valid_rules_str.split(","):
                rule_name = rule_name.strip()
                # 验证规则名称是否在原始列表中
                if rule_name in rule_names:
                    valid_rule_names.append(rule_name)
                else:
                    PrettyOutput.auto_print(f"⚠️  规则 '{rule_name}' 不在候选列表中")

            return valid_rule_names if valid_rule_names else rule_names

        except Exception as e:
            PrettyOutput.auto_print(f"⚠️  过滤规则失败：{e}")
            return rule_names  # 发生异常时返回原始规则列表

    def _build_entry_catalog(self) -> List[list]:
        """构建（规则名, 描述）候选目录，供强触发 cheap 判定使用。"""
        all_rules_dict = self.get_all_available_rule_names()
        names: List[str] = []
        for rules in all_rules_dict.values():
            names.extend(rules)
        rows: List[list] = []
        for name in names:
            rule_path = self.get_rule_file_path(name)
            desc = ""
            if rule_path and rule_path != "--":
                desc = (self._extract_rule_description(rule_path) or "").strip()
            if not desc:
                preview = self.get_rule_preview(name)
                desc = preview if preview and preview != "--" else ""
            rows.append([name, desc[:200]])
        return rows

    def match_task_cheap(self, task_description: str, max_rules: int = 3) -> List[str]:
        """强触发：用 cheap 模型对新任务做"可能相关"的宽松判定。

        只要判定可能与某规则相关即返回其名（供 Agent 强制载入），以对齐
        "≥1% 命中就载入"的语义。无 cheap 平台 / 判定失败 / 明显无关时返回空。
        """
        # 插件规则选择器（rule_selectors 扩展点）：提供 select 的选择器可替换 cheap 判定
        try:
            from jarvis.jarvis_agent.rule_selectors import RuleSelectorRegistry

            selector_registry = RuleSelectorRegistry.instance()
            if selector_registry.has_selectors():
                replaced = selector_registry.select(
                    task_description, {"rules_manager": self, "mode": "cheap"}
                )
                if replaced is not None:
                    if replaced == ["__NO_RULES_NEEDED__"]:
                        return []
                    return replaced[:max_rules]
        except Exception:
            pass
        try:
            registry = PlatformRegistry.get_global_platform_registry()
            cheap_model = registry.create_platform(platform_type="cheap")
        except Exception:
            cheap_model = None
        if cheap_model is None:
            return []

        if not hasattr(self, "_catalog_cache") or self._catalog_cache is None:
            self._catalog_cache = self._build_entry_catalog()
        rows = self._catalog_cache
        if not rows:
            return []

        import re

        compact_lines = "\n".join(
            f"{i}. {name}：{desc}" for i, (name, desc) in enumerate(rows, 1)
        )
        prompt = f"""判断下面的任务是否需要载入专项规则/技能。

<task_description>
{task_description}
</task_description>

<candidate_rules>
{compact_lines}
</candidate_rules>

要求：
一、若任务与某些规则【可能】相关（哪怕可能性不高），列出其编号，至多 {max_rules} 个；宁可多选
二、明显无关或只是寒暄/闲聊时返回 none
三、按下式返回：<NUM>编号1,编号2</NUM> 或 <NUM>none</NUM>

结果："""
        try:
            cheap_model.set_suppress_output(False)
            response = cheap_model.chat_until_success(prompt).strip()
        except Exception:
            # cheap 不可用/失败时不强行载入规则，保持安静降级
            try:
                cheap_model.set_suppress_output(True)
            except Exception:
                pass
            return []
        cheap_model.set_suppress_output(True)

        num_match = re.search(r"<NUM>(.*?)</NUM>", response, re.DOTALL)
        raw = num_match.group(1).strip() if num_match else response.strip()
        if not raw or raw.lower() == "none":
            return []

        picked: List[str] = []
        seen = set()
        for part in raw.split(","):
            try:
                idx = int(part.strip())
            except ValueError:
                continue
            if 1 <= idx <= len(rows):
                name = rows[idx - 1][0]
                if name not in seen:
                    seen.add(name)
                    picked.append(name)
                    if len(picked) >= max_rules:
                        break
        return picked

    def match_rules_to_task(self, task_description: str) -> List[str]:
        """
        为任务匹配规则（扩展现有方法，支持远程技能搜索）

        流程：
        1. 先匹配本地规则
        2. 如果匹配度低，触发远程技能搜索
        3. 自动下载并加载高匹配度的技能
        4. 重新匹配（包含新安装的规则）

        参数:
            task_description: 任务描述

        返回:
            匹配的规则名称列表
        """
        # === 步骤 1: 现有本地匹配逻辑 ===
        local_matches = self.select_rule_by_task(task_description)
        local_matches = local_matches or []

        # 检查是否标记为"不需要规则"
        if local_matches == ["__NO_RULES_NEEDED__"]:
            PrettyOutput.auto_print("✅ 任务简单，无需安装技能即可直接完成")
            return []

        # 如果本地已有高匹配规则，直接返回
        if local_matches:
            PrettyOutput.auto_print(f"✅ 本地匹配到 {len(local_matches)} 个规则")
            return local_matches

        # === 步骤 2: 触发远程技能搜索 ===
        PrettyOutput.auto_print("🔍 本地规则不足，正在搜索远程技能...")
        remote_skills = self._search_remote_skills(task_description)

        if not remote_skills:
            PrettyOutput.auto_print("⚠️  未找到匹配的远程技能")
            return []

        # === 步骤 3: 直接安装搜索到的技能 ===
        skills_to_install = remote_skills[:3]
        PrettyOutput.auto_print(f"📦 正在安装 {len(skills_to_install)} 个远程技能...")

        PrettyOutput.auto_print(f"✅ 搜索到 {len(skills_to_install)} 个技能:")
        for i, skill in enumerate(skills_to_install, 1):
            PrettyOutput.auto_print(f"   {i}. {skill.name}")

        # === 步骤 4: 安装搜索到的技能 ===
        installed = self._auto_install_skills(skills_to_install)
        if installed:
            PrettyOutput.auto_print(
                f"✅ 已自动安装 {len(installed)} 个技能：{', '.join(installed)}"
            )
            # 重新匹配（现在包含新安装的规则）
            PrettyOutput.auto_print("🔄 重新匹配规则...")
            return self.select_rule_by_task(task_description) or []

        PrettyOutput.auto_print("⚠️  未找到匹配的远程技能")
        return []

    def _generate_search_keywords(self, query: str) -> List[str]:
        """使用LLM根据任务描述生成精准的搜索关键词

        参数:
            query: 任务描述字符串

        返回:
            List[str]: 生成的3-5个搜索关键词列表，如果LLM不可用则返回空列表
        """
        try:
            # 构造生成关键词的prompt
            prompt = f"""请根据以下任务描述，生成三至五个精准的英文搜索关键词，用于在技能库中搜索相关技能。

<task_description>
{query}
</task_description>

要求：
一、关键词应为英文单词或短语
二、关键词应能准确反映任务的核心需求
三、避免过于宽泛的词（如'tool', 'helper'）
四、优先使用技术术语与具体功能描述
五、按照相关性从高到低排序
六、只返回关键词列表，每行一个，不要有其他任何输出

示例格式：
python file processing
automation script
data parsing

关键词："""

            # 调用LLM生成关键词（使用cheap模型以降低成本）
            # 注：此处是"生成"而非"从候选中选择"，结构化评估模型无法胜任，
            # 故不接入 decide/decide_choice，保持原有 cheap 模型流程。
            registry = PlatformRegistry.get_global_platform_registry()
            model = registry.get_cheap_platform()
            if model is None:
                PrettyOutput.auto_print("⚠️ cheap模型不可用，无法生成搜索关键词")
                return []

            # 关闭输出抑制，允许模型输出分析过程
            model.set_suppress_output(False)
            response = model.chat_until_success(prompt).strip()
            model.set_suppress_output(True)

            # 解析响应，提取关键词
            keywords = []
            for line in response.split("\n"):
                line = line.strip()
                if line and not line.startswith("关键词"):
                    # 清理可能的编号或标记
                    cleaned = re.sub(r"^[\d\.\-\*]+\s*", "", line)
                    if cleaned:
                        keywords.append(cleaned)

            # 限制最多5个关键词
            result = keywords[:5]

            if result:
                PrettyOutput.auto_print(f"✅ LLM生成了 {len(result)} 个搜索关键词")
            else:
                PrettyOutput.auto_print("⚠️ LLM未能生成有效的关键词")

            return result

        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 生成搜索关键词失败：{str(e)}")
            return []

    def _search_remote_skills(self, query: str) -> List[Any]:
        """搜索远程技能市场"""
        try:
            from jarvis.jarvis_agent.skill_discovery.search_engine import (
                SkillSearchEngine,
            )

            # 步骤1: 使用LLM生成精准的搜索关键词
            search_keywords = self._generate_search_keywords(query)
            if not search_keywords:
                PrettyOutput.auto_print("⚠️ LLM生成关键词失败，无法进行搜索")
                return []

            PrettyOutput.auto_print(
                f"🔍 根据任务描述生成搜索关键词：{', '.join(search_keywords)}"
            )

            # 步骤2: 使用生成的关键词进行搜索
            engine = SkillSearchEngine(
                min_relevance=0.5, min_quality=5.0, max_results=10
            )
            PrettyOutput.auto_print(
                f"🔍 搜索源：{len(engine.sources)} 个 (SkillHub, GitHub)"
            )
            # 使用第一个（最相关）的关键词进行搜索
            results = engine.search(search_keywords[0])
            PrettyOutput.auto_print(f"🔍 搜索完成，原始结果：{len(results)} 个技能")

            # 显示搜索到的技能概览
            if results:
                for i, r in enumerate(results[:5], 1):
                    PrettyOutput.auto_print(
                        f"   {i}. {r.name} (相关度：{r.relevance_score:.2f}, 质量：{r.quality_score:.1f})"
                    )

            # 过滤：只保留相关度 (>0.3) 且质量 (>4.0) 的技能
            filtered = [
                r for r in results if r.relevance_score > 0.3 and r.quality_score > 4.0
            ]
            PrettyOutput.auto_print(
                f"🔍 过滤后保留：{len(filtered)} 个技能 (阈值：相关度>0.3, 质量>4.0)"
            )

            return filtered
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️ 搜索远程技能失败：{str(e)}")
            return []

    def _auto_install_skills(self, skills: List[Any]) -> List[str]:
        """自动安装技能"""
        try:
            from jarvis.jarvis_agent.skill_discovery.installer import SkillInstaller

            installer = SkillInstaller(rules_manager=self)
            installed_names = []

            for skill in skills:
                try:
                    # 下载并保存 SKILL.md (不转换，原样保存)
                    installer.install(skill)
                    installed_names.append(skill.name)
                except Exception as e:
                    PrettyOutput.auto_print(f"⚠️ 安装技能 '{skill.name}' 失败：{e}")

            return installed_names
        except Exception as e:
            PrettyOutput.auto_print(f"⚠️  安装器初始化失败：{e}")
            return []
