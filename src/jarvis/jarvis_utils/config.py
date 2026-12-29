# -*- coding: utf-8 -*-
import json
import os
import subprocess
import sys
from functools import lru_cache
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import cast

from jarvis.jarvis_utils.builtin_replace_map import BUILTIN_REPLACE_MAP
from jarvis.jarvis_utils.collections import CaseInsensitiveDict
from jarvis.jarvis_utils.exception_utils import save_exception


# 全局环境变量存储

GLOBAL_CONFIG_DATA: CaseInsensitiveDict = CaseInsensitiveDict()

# 系统默认编码：Windows 使用 gbk，其他平台使用 utf-8
DEFAULT_ENCODING = "gbk" if sys.platform == "win32" else "utf-8"


def get_default_encoding() -> str:
    """获取系统默认编码。Windows 为 gbk，其他为 utf-8"""
    return DEFAULT_ENCODING


# 编码检测：常见编码尝试顺序（utf-8 优先，适配现代文件；gbk 次之，适配 Windows 中文）
# 注意：不包含 'utf-16'，因为 Python 的 utf-16 编码器严格要求 BOM，而 BOM 检测已单独处理
_DETECT_ENCODINGS = ["utf-8", "gbk", "gb2312", "utf-16-le", "utf-16-be", "latin1"]
_DETECT_SAMPLE_SIZE = 16384  # 读取前 16KB 用于检测


def _score_chinese_text(text: str) -> int:
    """评估文本中有效中文字符的数量（用于区分 GBK 和 Big5）"""
    score = 0
    for char in text:
        # 常用中文字符范围：CJK 统一汉字（最常用）
        if "\u4e00" <= char <= "\u9fff":
            score += 10
        # 扩展 A 区汉字
        elif "\u3400" <= char <= "\u4dbf":
            score += 5
        # 其他 CJK 符号和标点
        elif "\u3000" <= char <= "\u303f":
            score += 3
        # 全角字符
        elif "\uff00" <= char <= "\uffef":
            score += 2
        # ASCII 字母数字
        elif char.isascii() and char.isalnum():
            score += 1
    return score


def detect_file_encoding(
    file_path: str, sample_size: int = _DETECT_SAMPLE_SIZE
) -> Optional[str]:
    """根据文件内容检测编码

    使用 file --mime-encoding 命令进行编码检测。

    Args:
        file_path: 文件路径
        sample_size: 未使用，保留参数以保持接口兼容

    Returns:
        检测到的编码名称，若失败则返回 None
    """
    try:
        if not os.path.exists(file_path):
            return None

        result = subprocess.run(
            ["file", "--mime-encoding", "-b", file_path],
            capture_output=True,
            text=True,
            timeout=5,
        )

        if result.returncode == 0 and result.stdout.strip():
            detected = result.stdout.strip().lower()
            # 标准化编码名称
            encoding_map = {
                "gb2312": "gb18030",
                "gbk": "gb18030",
                "ascii": "utf-8",
                "us-ascii": "utf-8",
                "iso-8859-1": "latin1",
                "binary": None,
            }
            detected = encoding_map.get(detected, detected)

            # 对于中文编码统一返回 gb18030
            if detected in ("gb18030", "gbk", "big5", "gb2312"):
                return "gb18030"

            return detected

    except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        pass

    return None


def read_text_file(
    file_path: str,
    *,
    encoding: Optional[str] = None,
    errors: str = "replace",
    detect_encoding: bool = True,
) -> str:
    """读取文本文件，支持自动编码检测

    Args:
        file_path: 文件路径
        encoding: 指定编码，若为 None 则自动检测或使用系统默认
        errors: 解码错误处理方式，默认 "replace"
        detect_encoding: 是否先检测编码，默认 True

    Returns:
        文件文本内容
    """
    enc = encoding
    if enc is None and detect_encoding:
        enc = detect_file_encoding(file_path)
    if enc is None:
        enc = get_default_encoding()
    with open(file_path, "r", encoding=enc, errors=errors) as f:
        return f.read()


# 上下文长度限制常量
MAX_CONTEXT_LENGTH = 64 * 1024  # 64k token绝对上限


def calculate_token_limit(remaining_tokens: int) -> int:
    """
    计算token限制：取剩余token的2/3与MAX_CONTEXT_LENGTH的最小值

    Args:
        remaining_tokens: 剩余token数量

    Returns:
        int: 允许的最大token数（剩余token的2/3或64k，取较小值）
    """
    if remaining_tokens <= 0:
        return 0
    return min(int(remaining_tokens * 2 / 3), MAX_CONTEXT_LENGTH)


def set_global_config_data(env_data: Dict[str, Any]) -> None:
    """设置全局环境变量数据"""
    global GLOBAL_CONFIG_DATA
    # 原地更新，避免其他模块通过 `from ... import GLOBAL_CONFIG_DATA`
    # 持有的旧引用在配置重载后失效。
    GLOBAL_CONFIG_DATA.clear()
    GLOBAL_CONFIG_DATA.update(env_data)


def get_global_config_data() -> CaseInsensitiveDict:
    """获取全局配置数据

    返回:
        CaseInsensitiveDict: 全局配置字典
    """
    global GLOBAL_CONFIG_DATA
    return GLOBAL_CONFIG_DATA


def set_config(key: str, value: Any) -> None:
    """设置配置"""
    GLOBAL_CONFIG_DATA[key] = value


def get_llm_group() -> Optional[str]:
    """获取当前模型组名称

    返回:
        Optional[str]: 模型组名称，如果未设置则返回None
    """
    value = GLOBAL_CONFIG_DATA.get("llm_group")
    return cast(Optional[str], value)


def set_llm_group(llm_group: Optional[str]) -> None:
    """设置当前模型组

    参数:
        llm_group: 模型组名称，如果为 None 则不修改现有配置
    """
    # 只有当 llm_group 不为 None 时才设置，避免覆盖配置文件中的 llm_group
    if llm_group is not None:
        GLOBAL_CONFIG_DATA["llm_group"] = llm_group


def get_fallback_group() -> Optional[str]:
    """获取当前模型组的备用模型组名称

    备用组由 llm_groups 中当前组的 fallback_group 字段指定，用于非交互模式下
    当前组模型连续失败时自动切换。

    返回:
        Optional[str]: 备用模型组名称；未配置当前组、未配置 fallback_group、
            备用组为空或与当前组相同、或备用组不在 llm_groups 中时返回 None
    """
    current_group = get_llm_group()
    if not current_group:
        return None

    model_groups = GLOBAL_CONFIG_DATA.get("llm_groups", {})
    if not isinstance(model_groups, dict):
        return None

    group_config = model_groups.get(current_group)
    if not isinstance(group_config, dict):
        return None

    fallback_group = group_config.get("fallback_group")
    if not isinstance(fallback_group, str):
        return None
    fallback_group = fallback_group.strip()
    if not fallback_group or fallback_group == current_group:
        return None
    if fallback_group not in model_groups:
        return None
    return fallback_group


def switch_to_fallback_group() -> bool:
    """切换到当前模型组的备用模型组

    仅切换全局配置中的 llm_group；调用方需在切换后重建模型实例以使配置生效。

    返回:
        bool: 是否切换成功（无可用备用组时返回 False）
    """
    fallback_group = get_fallback_group()
    if not fallback_group:
        return False
    set_llm_group(fallback_group)
    return True


def get_plugin_dirs() -> List[str]:
    """获取插件目录列表

    返回:
        List[str]: 插件目录路径列表，如果未配置则返回空列表
    """
    value = GLOBAL_CONFIG_DATA.get("plugin_dirs", [])
    return cast(List[str], value)


def get_plugin_config(plugin_name: str) -> Dict[str, Any]:
    """获取指定插件的私有配置（非扩展点字段）。

    插件 config.yaml 中除扩展点字段（tool_load_dirs/rules_load_dirs 等）外的
    其余字段会被隔离到 `plugin_configs.<plugin_name>` 单独配置项，供插件自身
    读取，避免污染全局配置、避免多个插件同名私有字段互相覆盖。

    参数:
        plugin_name: 插件名（目录名或 config.yaml 的 name 字段）

    返回:
        Dict[str, Any]: 插件私有配置字典；未找到时返回空字典
    """
    plugin_configs = GLOBAL_CONFIG_DATA.get("plugin_configs", {})
    if isinstance(plugin_configs, dict):
        config = plugin_configs.get(plugin_name)
        if isinstance(config, dict):
            return config
    return {}


def get_all_plugin_configs() -> Dict[str, Any]:
    """获取所有插件的私有配置。

    返回:
        Dict[str, Any]: 插件名 -> 插件私有配置 的映射
    """
    plugin_configs = GLOBAL_CONFIG_DATA.get("plugin_configs", {})
    return plugin_configs if isinstance(plugin_configs, dict) else {}


"""配置管理模块。

该模块提供了获取Jarvis系统各种配置设置的函数。
所有配置都从环境变量中读取，带有回退默认值。
"""


def get_git_commit_prompt() -> str:
    """
    获取Git提交提示模板

    返回:
        str: Git提交信息生成提示模板，如果未配置则返回空字符串
    """
    return cast(str, GLOBAL_CONFIG_DATA.get("git_commit_prompt", ""))


def get_after_change_tools_config() -> Dict[str, List[str]]:
    """获取文件变更后处理工具命令配置（从 config.yaml 读取）

    配置项 after_change_tools 的键为文件扩展名/文件名，值为命令模板列表。
    支持格式: ["template1", "template2"] 或 [("tool1", "template1"), ("tool2", "template2")]。
    键会统一转为小写。

    返回:
        Dict[str, List[str]]: 文件扩展名/文件名 -> 命令模板列表，未配置时返回空字典
    """
    raw = GLOBAL_CONFIG_DATA.get("after_change_tools", {})
    if not isinstance(raw, dict):
        return {}
    result: Dict[str, List[str]] = {}
    for k, v in raw.items():
        if not isinstance(v, list) or not v:
            continue
        k_lower = str(k).lower()
        if isinstance(v[0], str):
            # 新格式：直接是命令模板列表
            result[k_lower] = v
        elif isinstance(v[0], (list, tuple)) and len(v[0]) == 2:
            # 旧格式：需要提取模板
            result[k_lower] = [template for _, template in v]
    return result


def get_lint_tools_config() -> Dict[str, List[str]]:
    """获取 lint 工具命令配置（从 config.yaml 读取）

    配置项 lint_tools 的键为文件扩展名/文件名，值为命令模板列表。
    支持格式: ["template1", "template2"] 或 [("tool1", "template1"), ("tool2", "template2")]。
    键会统一转为小写。

    返回:
        Dict[str, List[str]]: 文件扩展名/文件名 -> 命令模板列表，未配置时返回空字典
    """
    raw = GLOBAL_CONFIG_DATA.get("lint_tools", {})
    if not isinstance(raw, dict):
        return {}
    result: Dict[str, List[str]] = {}
    for k, v in raw.items():
        if not isinstance(v, list) or not v:
            continue
        k_lower = str(k).lower()
        if isinstance(v[0], str):
            # 新格式：直接是命令模板列表
            result[k_lower] = v
        elif isinstance(v[0], (list, tuple)) and len(v[0]) == 2:
            # 旧格式：需要提取模板
            result[k_lower] = [template for _, template in v]
    return result


def get_jarvis_github_url() -> str:
    """
    获取Jarvis的GitHub仓库地址

    返回:
        str: GitHub仓库地址，如果未配置则返回默认值
    """
    return cast(
        str,
        GLOBAL_CONFIG_DATA.get(
            "jarvis_github_url", "https://github.com/skyfireitdiy/Jarvis.git"
        ),
    )


def get_jarvis_gitee_url() -> str:
    """
    获取Jarvis的Gitee仓库地址

    返回:
        str: Gitee仓库地址，如果未配置则返回默认值
    """
    return cast(
        str,
        GLOBAL_CONFIG_DATA.get(
            "jarvis_gitee_url", "https://gitee.com/skyfireitdiy/Jarvis.git"
        ),
    )


@lru_cache(maxsize=None)
def get_replace_map() -> Dict[str, Any]:
    """
    获取替换映射表。

    优先使用GLOBAL_CONFIG_DATA['replace_map']的配置，
    如果未配置则返回内置替换映射表。

    注意：会对内置替换映射表中的模板内容进行Jinja2渲染，
    将变量占位符替换为实际路径。

    返回:
        dict: 合并后的替换映射表字典(内置+配置中的映射表)
    """
    from jarvis.jarvis_utils.template_utils import render_rule_template

    # 渲染内置替换映射表中的模板
    rendered_builtin_map = {}
    for key, value in BUILTIN_REPLACE_MAP.items():
        if isinstance(value, dict) and "template" in value:
            # 渲染模板内容
            template_str = value["template"]
            if not isinstance(template_str, str):
                rendered_builtin_map[key] = value
                continue
            rendered_template = render_rule_template(template_str, "")
            rendered_builtin_map[key] = {**value, "template": rendered_template}
        else:
            rendered_builtin_map[key] = value

    # 合并插件声明的 replace_map（含 auto_load: false 插件的私有配置）
    plugin_map = get_plugin_replace_map()
    if plugin_map:
        return {**rendered_builtin_map, **plugin_map}

    return rendered_builtin_map


def get_max_input_token_count() -> int:
    """
    获取模型允许的最大输入token数量。

    优先使用环境变量 JARVIS_MAX_INPUT_TOKEN_COUNT，如果未设置则从模型配置获取。

    返回:
        int: 模型能处理的最大输入token数量。
    """
    env_value = os.environ.get("JARVIS_MAX_INPUT_TOKEN_COUNT")
    if env_value:
        try:
            return int(env_value)
        except ValueError:
            pass
    config = _get_resolved_model_config()
    return int(config.get("max_input_token_count", "200000"))


def calculate_content_token_limit(agent: Any = None) -> int:
    """
    基于当前模型配置动态计算内容长度限制（token数）

    参数:
        agent: Agent实例，用于获取模型和剩余token数量

    返回:
        int: 允许的最大token数（基于剩余token计算，保留安全余量）
    """
    try:
        # 优先使用剩余token数量
        if agent and hasattr(agent, "model"):
            try:
                remaining_tokens = agent.model.get_remaining_token_count()
                # 使用剩余token的2/3作为限制，保留1/3作为安全余量
                return calculate_token_limit(remaining_tokens)
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_utils.config",
                    function="calculate_content_token_limit",
                )
                pass

        # 回退方案：使用输入窗口的2/3
        max_input_tokens = get_max_input_token_count()
        # 计算2/3限制的token数
        return int(max_input_tokens * 2 / 3)
    except Exception:
        # 如果所有方法都失败，返回默认值500 token
        return 500


def get_cheap_max_input_token_count() -> int:
    """
    获取廉价模型允许的最大输入token数量。

    返回:
        int: 模型能处理的最大输入token数量，如果未配置则回退到正常配置
    """
    config = _get_resolved_model_config()
    cheap_max_token = config.get("cheap_max_input_token_count")
    if cheap_max_token:
        return int(cheap_max_token)
    return get_max_input_token_count()


def get_smart_max_input_token_count() -> int:
    """
    获取智能模型允许的最大输入token数量。

    返回:
        int: 模型能处理的最大输入token数量，如果未配置则回退到正常配置
    """
    config = _get_resolved_model_config()
    smart_max_token = config.get("smart_max_input_token_count")
    if smart_max_token:
        return int(smart_max_token)
    return get_max_input_token_count()


def get_shell_name() -> str:
    """
    获取系统shell名称。

    返回：
        str: Shell名称（例如bash, zsh, fish），默认为bash
    """
    if os.name == "nt":
        shell_path = os.getenv("COMSPEC", "cmd.exe")
    else:
        shell_path = os.getenv("SHELL", "/bin/bash")
    return os.path.basename(shell_path).lower()


def _apply_llm_config_to_env(resolved_config: Dict[str, Any]) -> None:
    """
    将 resolved_config 中的 llm_config 应用到环境变量。

    参数:
        resolved_config: 解析后的模型配置字典
    """
    # 处理 normal_llm 的 llm_config
    if "llm_config" in resolved_config and isinstance(
        resolved_config["llm_config"], dict
    ):
        for key, value in resolved_config["llm_config"].items():
            if value is not None:
                # 将配置键转换为环境变量格式（大写，下划线分隔）
                env_key = str(key).upper()
                os.environ[env_key] = str(value)

    # 处理 cheap_llm 的 llm_config
    if "cheap_llm_config" in resolved_config and isinstance(
        resolved_config["cheap_llm_config"], dict
    ):
        for key, value in resolved_config["cheap_llm_config"].items():
            if value is not None:
                env_key = str(key).upper()
                os.environ[env_key] = str(value)

    # 处理 smart_llm 的 llm_config
    if "smart_llm_config" in resolved_config and isinstance(
        resolved_config["smart_llm_config"], dict
    ):
        for key, value in resolved_config["smart_llm_config"].items():
            if value is not None:
                env_key = str(key).upper()
                os.environ[env_key] = str(value)


def _resolve_llm_reference(llm_name: str) -> Dict[str, Any]:
    """
    从 llms 配置中解析引用的LLM配置。

    参数:
        llm_name: llms 中定义的LLM配置名称

    返回:
        Dict[str, Any]: 解析后的LLM配置字典，包含 platform, model, max_input_token_count, llm_config
    """
    from jarvis.jarvis_utils.output import PrettyOutput

    llms = GLOBAL_CONFIG_DATA.get("llms", {})
    if not isinstance(llms, dict):
        return {}

    llm_config = llms.get(llm_name)
    if not isinstance(llm_config, dict):
        PrettyOutput.auto_print(f"⚠️ 警告：llms 中未找到名为 '{llm_name}' 的配置")
        return {}

    return llm_config.copy()


def _expand_llm_references(group_config: Dict[str, Any]) -> Dict[str, Any]:
    """
    展开 llm_groups 中的 llm 引用（normal_llm, cheap_llm, smart_llm）到对应的配置字段。

    注意：llm_groups 中不再支持直接定义 platform、model 等参数，只能通过引用 llms 中的配置。

    参数:
        group_config: 模型组配置字典

    返回:
        Dict[str, Any]: 展开后的配置字典

    异常:
        如果组配置中直接定义了 platform、model 等参数，会抛出 ValueError
    """
    expanded_config = group_config.copy()

    # 检查是否直接定义了不允许的参数
    forbidden_keys = [
        "platform",
        "model",
        "max_input_token_count",
        "cheap_platform",
        "cheap_model",
        "cheap_max_input_token_count",
        "smart_platform",
        "smart_model",
        "smart_max_input_token_count",
        "eval_platform",
        "eval_model",
        "eval_max_input_token_count",
    ]
    found_forbidden = [key for key in forbidden_keys if key in expanded_config]
    if found_forbidden:
        raise ValueError(
            f"❌ 错误：llm_groups 中不再支持直接定义以下参数: {', '.join(found_forbidden)}。"
            f"请使用 normal_llm、cheap_llm、smart_llm、eval_llm 引用 llms 中定义的配置。"
        )

    # 验证至少需要 normal_llm 引用
    if "normal_llm" not in expanded_config:
        raise ValueError(
            "❌ 错误：llm_groups 中必须至少定义 normal_llm 引用。"
            "请使用 normal_llm 引用 llms 中定义的配置。"
        )

    # 处理 normal_llm 引用
    llm_ref = _resolve_llm_reference(expanded_config["normal_llm"])
    if not llm_ref:
        raise ValueError(
            f"❌ 错误：normal_llm 引用的 '{expanded_config['normal_llm']}' 在 llms 中不存在。"
        )
    # 直接使用引用的值，不再检查是否已存在
    expanded_config["platform"] = llm_ref.get("platform", "openai")
    expanded_config["model"] = llm_ref.get("model", "gpt-5")
    expanded_config["max_input_token_count"] = llm_ref.get(
        "max_input_token_count", 200000
    )
    # 重试策略（选配）：引用的 llm 配置了 retry_policy 时透传
    if "retry_policy" in llm_ref:
        expanded_config["retry_policy"] = llm_ref["retry_policy"]
    # 合并 llm_config
    if "llm_config" in llm_ref:
        expanded_config["llm_config"] = llm_ref["llm_config"].copy()
    # 移除引用键
    expanded_config.pop("normal_llm", None)

    # 处理 cheap_llm 引用
    if "cheap_llm" in expanded_config:
        # 跳过空值（空字符串或 None）
        if not expanded_config.get("cheap_llm"):
            expanded_config.pop("cheap_llm", None)
        else:
            llm_ref = _resolve_llm_reference(expanded_config["cheap_llm"])
            if not llm_ref:
                raise ValueError(
                    f"❌ 错误：cheap_llm 引用的 '{expanded_config['cheap_llm']}' 在 llms 中不存在。"
                )
            # 直接使用引用的值
            expanded_config["cheap_platform"] = llm_ref.get("platform", "openai")
            expanded_config["cheap_model"] = llm_ref.get("model", "gpt-5")
            expanded_config["cheap_max_input_token_count"] = llm_ref.get(
                "max_input_token_count", 200000
            )
            # 合并 llm_config
            if "llm_config" in llm_ref:
                expanded_config["cheap_llm_config"] = llm_ref["llm_config"].copy()
            expanded_config.pop("cheap_llm", None)

    # 处理 smart_llm 引用
    if "smart_llm" in expanded_config:
        # 跳过空值（空字符串或 None）
        if not expanded_config.get("smart_llm"):
            expanded_config.pop("smart_llm", None)
        else:
            llm_ref = _resolve_llm_reference(expanded_config["smart_llm"])
            if not llm_ref:
                raise ValueError(
                    f"❌ 错误：smart_llm 引用的 '{expanded_config['smart_llm']}' 在 llms 中不存在。"
                )
            # 直接使用引用的值
            expanded_config["smart_platform"] = llm_ref.get("platform", "openai")
            expanded_config["smart_model"] = llm_ref.get("model", "gpt-5")
            expanded_config["smart_max_input_token_count"] = llm_ref.get(
                "max_input_token_count", 200000
            )
            # 合并 llm_config
            if "llm_config" in llm_ref:
                expanded_config["smart_llm_config"] = llm_ref["llm_config"].copy()
            expanded_config.pop("smart_llm", None)

    # 处理 eval_llm 引用（结构化评估模型，可选）
    # 未配置时不展开任何 eval_* 键，调用方据此判断"未配置"并回退现有流程
    if "eval_llm" in expanded_config:
        # 跳过空值（空字符串或 None）
        if not expanded_config.get("eval_llm"):
            expanded_config.pop("eval_llm", None)
        else:
            llm_ref = _resolve_llm_reference(expanded_config["eval_llm"])
            if not llm_ref:
                raise ValueError(
                    f"❌ 错误：eval_llm 引用的 '{expanded_config['eval_llm']}' 在 llms 中不存在。"
                )
            # 直接使用引用的值
            expanded_config["eval_platform"] = llm_ref.get("platform", "openai")
            expanded_config["eval_model"] = llm_ref.get("model", "gpt-5")
            expanded_config["eval_max_input_token_count"] = llm_ref.get(
                "max_input_token_count", 200000
            )
            # 合并 llm_config
            if "llm_config" in llm_ref:
                expanded_config["eval_llm_config"] = llm_ref["llm_config"].copy()
            expanded_config.pop("eval_llm", None)

    return expanded_config


def _get_resolved_model_config() -> Dict[str, Any]:
    """
    解析并合并模型配置，处理模型组。

    注意：
    - llm_groups 格式为对象：{'group_name': {...}, ...}，使用组名作为 key
    - llm_groups 中不再支持直接定义 platform、model 等参数，只能通过 normal_llm、cheap_llm、smart_llm 引用 llms 中定义的配置

    优先级顺序:
    - 当未显式指定组时（使用默认组或未设置）：
        1. 顶层环境变量 (platform, model, max_input_token_count)
        2. llm_group 中通过引用展开的配置
        3. 代码中的默认值

    返回:
        Dict[str, Any]: 解析后的模型配置字典

    异常:
        如果 llm_groups 中直接定义了 platform、model 等参数，或缺少必需的引用，会抛出 ValueError
    """

    group_config = {}
    model_group_name = get_llm_group()
    # The format is an object: {'group_name': {...}, ...}
    model_groups = GLOBAL_CONFIG_DATA.get("llm_groups", {})

    if model_group_name and isinstance(model_groups, dict):
        if model_group_name in model_groups:
            group_config = model_groups[model_group_name]

    # 展开 llm 引用（normal_llm, cheap_llm, smart_llm）
    # 只有当 group_config 不为空时才展开引用（说明使用了 llm_groups）
    if group_config:
        group_config = _expand_llm_references(group_config)

    # Start with group config
    resolved_config = group_config.copy()

    # 覆盖策略：
    # - 保留顶层配置键（platform, model, max_input_token_count）用于直接配置
    # - 必须通过 llms + llm_groups 配置模型
    # - 保留 llm_config 相关键的回退处理（用于 llm_groups 展开后的内部配置）
    override_keys = [
        "platform",
        "model",
        "max_input_token_count",
        "llm_config",
        "cheap_llm_config",
        "smart_llm_config",
        "eval_llm_config",
        # 平台/模型名同样需要顶层覆盖：组内展开得到的 platform/model 若不被
        # 顶层配置覆盖，顶层 platform 与组内 model 会混搭（如 openai 平台 + jev 模型名）
        "cheap_platform",
        "cheap_model",
        "smart_platform",
        "smart_model",
        "eval_platform",
        "eval_model",
    ]
    for key in override_keys:
        if key in GLOBAL_CONFIG_DATA:
            # 未显式指定组：顶层覆盖组
            resolved_config[key] = GLOBAL_CONFIG_DATA[key]

    # 环境变量覆盖（无交互快速配置，便于 CI）：
    # 优先级：环境变量 > config.yaml > 默认值。未设置时不影响现有行为。
    # JARVIS_PLATFORM / JARVIS_MODEL 覆盖平台与模型；base_url 走标准环境变量
    # （OPENAI_API_BASE / ANTHROPIC_BASE_URL），由平台客户端直接读取。
    env_platform = os.environ.get("JARVIS_PLATFORM")
    if env_platform:
        resolved_config["platform"] = env_platform
    env_model = os.environ.get("JARVIS_MODEL")
    if env_model:
        resolved_config["model"] = env_model

    # 不再将 llm_config 应用到环境变量，所有配置通过 llm_config 参数直接传递给 platform
    # _apply_llm_config_to_env(resolved_config)

    return resolved_config


# 重试策略默认值
_RETRY_POLICY_DEFAULTS = {
    "exponential": {"base_delay": 1.0, "max_retries": 7},
    "fixed": {"delay": 5.0, "max_retries": 7},
}


def get_retry_policy(platform_type: str = "normal") -> Optional[Dict[str, Any]]:
    """
    获取指定平台类型的重试策略配置（选配）。

    配置位置：llms.<name>.retry_policy，两种类型：
      - exponential: 指数退避，base_delay 基础延迟单位（秒，默认 1.0）、
        max_retries 最大重试次数（默认 7）
      - fixed: 固定延迟，delay 每次重试延迟秒数（默认 5.0）、
        max_retries 最大重试次数（默认 7）

    查找链路：当前模型组 llm_groups.<组>.<platform_type>_llm 引用名 →
    llms.<引用名>.retry_policy。未指定组或组不存在时按未配置处理。

    未配置或配置非法时返回 None，调用方按现有默认策略执行。

    参数:
        platform_type: 平台类型，可选值为 'normal'、'cheap'、'smart' 或 'eval'

    返回:
        归一化后的策略字典 {'type', ...对应字段}，未配置/非法时为 None
    """
    from jarvis.jarvis_utils.output import PrettyOutput

    try:
        # platform_type 到 llm_groups 引用键的映射：normal→normal_llm、cheap→cheap_llm、
        # smart→smart_llm、eval→eval_llm
        ref_key = f"{platform_type}_llm"
        model_group_name = get_llm_group()
        model_groups = GLOBAL_CONFIG_DATA.get("llm_groups", {})
        if not model_group_name or not isinstance(model_groups, dict):
            return None
        group_config = model_groups.get(model_group_name)
        if not isinstance(group_config, dict):
            return None
        llm_name = group_config.get(ref_key)
        if not llm_name or not isinstance(llm_name, str):
            return None
        llms = GLOBAL_CONFIG_DATA.get("llms", {})
        llm_config = llms.get(llm_name) if isinstance(llms, dict) else None
        if not isinstance(llm_config, dict):
            return None
        policy = llm_config.get("retry_policy")
        if policy is None:
            return None
        if not isinstance(policy, dict):
            PrettyOutput.auto_print(
                f"⚠️ 警告：retry_policy 配置必须是字典，当前为 {type(policy).__name__}，"
                f"已忽略并使用默认重试策略"
            )
            return None
        policy_type = policy.get("type")
        if policy_type not in _RETRY_POLICY_DEFAULTS:
            PrettyOutput.auto_print(
                f"⚠️ 警告：retry_policy.type 必须是 'exponential' 或 'fixed'，"
                f"当前为 {policy_type!r}，已忽略并使用默认重试策略"
            )
            return None
        defaults = _RETRY_POLICY_DEFAULTS[policy_type]
        normalized: Dict[str, Any] = {"type": policy_type}
        for key, default_value in defaults.items():
            value = policy.get(key, default_value)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                PrettyOutput.auto_print(
                    f"⚠️ 警告：retry_policy.{key} 必须是数字，当前为 {value!r}，"
                    f"已回退为默认值 {default_value}"
                )
                value = default_value
            if value < 0:
                PrettyOutput.auto_print(
                    f"⚠️ 警告：retry_policy.{key} 不能为负数，当前为 {value}，"
                    f"已回退为默认值 {default_value}"
                )
                value = default_value
            normalized[key] = value
        return normalized
    except Exception as e:
        PrettyOutput.auto_print(f"⚠️ 警告：读取 retry_policy 配置失败：{e}，使用默认重试策略")
        return None


def get_llm_config(platform_type: str = "normal") -> Dict[str, Any]:
    """
    获取指定平台类型的 llm_config 配置。
    参数:
        platform_type: 平台类型，可选值为 'normal'、'cheap' 或 'smart'

    返回:
        Dict[str, Any]: llm_config 配置字典
    """
    # 不应用配置到环境变量，避免不同 llm 类型的配置互相覆盖
    # 配置会通过 llm_config 参数直接传递给 platform，不依赖环境变量
    config = _get_resolved_model_config()

    if platform_type == "cheap":
        llm_config = dict(config.get("cheap_llm_config", {}))
        # 如果 cheap_llm_config 为空，回退到 normal_llm_config
        if not llm_config:
            llm_config = dict(config.get("llm_config", {}))
        return llm_config
    elif platform_type == "smart":
        llm_config = dict(config.get("smart_llm_config", {}))
        # 如果 smart_llm_config 为空，回退到 normal_llm_config（与 get_smart_platform_name 的回退逻辑一致）
        if not llm_config:
            llm_config = dict(config.get("llm_config", {}))
        return llm_config
    elif platform_type == "eval":
        llm_config = dict(config.get("eval_llm_config", {}))
        # 如果 eval_llm_config 为空，回退到 normal_llm_config（与 get_eval_platform_name 的回退逻辑一致）
        if not llm_config:
            llm_config = dict(config.get("llm_config", {}))
        return llm_config
    else:
        return dict(config.get("llm_config", {}))


def get_normal_platform_name() -> str:
    """
    获取正常操作的平台名称。

    返回：
        str: 平台名称，默认为'openai'
    """
    config = _get_resolved_model_config()
    return cast(str, config.get("platform", "openai"))


def get_normal_model_name() -> str:
    """
    获取正常操作的模型名称。

    返回：
        str: 模型名称，默认为'gpt-5'
    """
    config = _get_resolved_model_config()
    return cast(str, config.get("model", "gpt-5"))


def get_cheap_platform_name() -> str:
    """
    获取廉价操作的平台名称。

    返回：
        str: 平台名称，如果未配置则回退到正常操作平台
    """
    config = _get_resolved_model_config()
    cheap_platform = config.get("cheap_platform")
    if cheap_platform:
        return cast(str, cheap_platform)
    return get_normal_platform_name()


def get_cheap_model_name() -> str:
    """
    获取廉价操作的模型名称。

    返回：
        str: 模型名称，如果未配置则回退到正常操作模型
    """
    config = _get_resolved_model_config()
    cheap_model = config.get("cheap_model")
    if cheap_model:
        return cast(str, cheap_model)
    return get_normal_model_name()


def get_smart_platform_name() -> str:
    """
    获取智能操作的平台名称。

    返回：
        str: 平台名称，如果未配置则回退到正常操作平台
    """
    config = _get_resolved_model_config()
    smart_platform = config.get("smart_platform")
    if smart_platform:
        return cast(str, smart_platform)
    return get_normal_platform_name()


def get_smart_model_name() -> str:
    """
    获取智能操作的模型名称。

    返回：
        str: 模型名称，如果未配置则回退到正常操作模型
    """
    config = _get_resolved_model_config()
    smart_model = config.get("smart_model")
    if smart_model:
        return cast(str, smart_model)
    return get_normal_model_name()


def is_eval_model_configured() -> bool:
    """
    判断是否配置了结构化评估模型（eval_llm）。

    只有显式配置了 eval_llm 才返回 True；未配置时调用方应回退到现有流程。

    返回：
        bool: 是否配置了结构化评估模型
    """
    config = _get_resolved_model_config()
    return bool(config.get("eval_platform") and config.get("eval_model"))


def get_eval_platform_name() -> str:
    """
    获取结构化评估模型的平台名称。

    返回：
        str: 平台名称，如果未配置则回退到正常操作平台
    """
    config = _get_resolved_model_config()
    eval_platform = config.get("eval_platform")
    if eval_platform:
        return cast(str, eval_platform)
    return get_normal_platform_name()


def get_eval_model_name() -> str:
    """
    获取结构化评估模型的模型名称。

    返回：
        str: 模型名称，如果未配置则回退到正常操作模型
    """
    config = _get_resolved_model_config()
    eval_model = config.get("eval_model")
    if eval_model:
        return cast(str, eval_model)
    return get_normal_model_name()


def get_eval_max_input_token_count() -> int:
    """
    获取结构化评估模型允许的最大输入token数量。

    返回:
        int: 模型能处理的最大输入token数量，如果未配置则回退到正常配置
    """
    config = _get_resolved_model_config()
    eval_max_token = config.get("eval_max_input_token_count")
    if eval_max_token:
        return int(eval_max_token)
    return get_max_input_token_count()


def get_eval_llm_config() -> Dict[str, Any]:
    """
    获取结构化评估模型的 llm_config 配置。

    返回：
        Dict[str, Any]: llm_config 配置字典，如果未配置则回退到正常配置
    """
    config = _get_resolved_model_config()
    llm_config = dict(config.get("eval_llm_config", {}))
    if not llm_config:
        llm_config = dict(config.get("llm_config", {}))
    return llm_config


def is_execute_tool_confirm() -> bool:
    """
    检查工具执行是否需要确认。

    返回：
        bool: 如果需要确认则返回True，默认为False
    """
    return cast(bool, GLOBAL_CONFIG_DATA.get("execute_tool_confirm", False))


def is_confirm_before_apply_patch() -> bool:
    """
    检查应用补丁前是否需要确认。

    返回：
        bool: 如果需要确认则返回True，默认为False
    """
    return False


def get_data_dir() -> str:
    """
    获取Jarvis数据存储目录路径。

    返回:
        str: 数据目录路径，默认为 ~/.jarvis，可通过环境变量 JARVIS_DATA_DIR 覆盖
    """
    # 优先使用环境变量
    env_data_dir = os.environ.get("JARVIS_DATA_DIR")
    if env_data_dir:
        return env_data_dir
    # 默认使用 ~/.jarvis
    return os.path.expanduser("~/.jarvis")


def get_continuous_learning_dir() -> str:
    """
    获取持续学习数据存储目录路径。

    返回:
        str: 持续学习数据目录路径，为 ~/.jarvis/continuous_learning
    """
    cl_dir = os.path.join(os.path.expanduser("~/.jarvis"), "continuous_learning")
    # 确保目录存在
    os.makedirs(cl_dir, exist_ok=True)
    return cl_dir


def get_pretty_output() -> bool:
    """
    获取是否启用PrettyOutput。

    返回：
        bool: 如果启用PrettyOutput则返回True，默认为True
    """
    return True


def is_use_analysis() -> bool:
    """
    获取是否启用任务分析。

    可通过 GLOBAL_CONFIG_DATA['use_analysis'] 配置关闭（如 -D/--disable-analysis）。

    返回：
        bool: 如果启用任务分析则返回True，默认为True
    """
    return bool(GLOBAL_CONFIG_DATA.get("use_analysis", True))


def is_confirm_task_analysis() -> bool:
    """
    获取任务分析前是否需要询问用户确认。

    默认关闭：任务完成后直接进入分析，不再弹出确认提示。
    可通过 GLOBAL_CONFIG_DATA['confirm_task_analysis'] 配置为 True 恢复确认。

    返回：
        bool: 如果需要询问确认则返回True，默认为False
    """
    return bool(GLOBAL_CONFIG_DATA.get("confirm_task_analysis", False))


def get_tool_load_dirs() -> List[str]:
    """
    获取工具加载目录。

    返回:
        List[str]: 工具加载目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("tool_load_dirs", [])
        if p
    ]


def get_agent_definition_dirs() -> List[str]:
    """
    获取 agent 定义的加载目录。

    返回:
        List[str]: agent 定义加载目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("agent_definition_dirs", [])
        if p
    ]


def get_plugin_replace_map() -> Dict[str, Any]:
    """获取所有插件声明的替换映射（replace_map 扩展点）。

    插件 config.yaml 通过 `replace_map` 字段声明输入框替换标记：
        replace_map:
          MyTag:
            append: false
            template: "替换模板内容"
            description: "标记说明"

    插件加载时 `replace_map` 已合并进全局配置顶层（见 utils._load_plugin_configs），
    本函数额外从各插件私有配置 `plugin_configs.<plugin>` 中收集 `replace_map`，
    用于 `auto_load: false` 的插件（其 replace_map 保留在私有配置中）。

    返回:
        Dict[str, Any]: 标记名 -> 替换配置 的合并字典（同名标记以全局配置为准）。
    """
    result: Dict[str, Any] = {}
    for cfg in get_all_plugin_configs().values():
        if not isinstance(cfg, dict):
            continue
        plugin_map = cfg.get("replace_map")
        if isinstance(plugin_map, dict):
            for key, value in plugin_map.items():
                result.setdefault(key, value)
    global_map = GLOBAL_CONFIG_DATA.get("replace_map")
    if isinstance(global_map, dict):
        result.update(global_map)
    return result


def get_plugin_orchestrations() -> List[Dict[str, Any]]:
    """获取所有插件声明的编排流水线模板。

    插件 config.yaml 通过 `orchestration` 字段声明可用的编排模板：
        orchestration:
          - name: "demo-pipeline"
            description: "Demo 插件编排流水线"
            file: "{{plugin_dir}}/orchestration/demo-plugin_pipeline.yaml"

    返回:
        List[Dict]: 每项为 {plugin, name, description, file}，
                    file 为绝对路径（{{plugin_dir}} 已渲染），
                    plugin 为来源插件名（从 file 路径反推）。
    """
    result: List[Dict[str, Any]] = []
    for entry in GLOBAL_CONFIG_DATA.get("orchestration", []):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name") or entry.get("id")
        file_path = entry.get("file") or entry.get("path")
        if not name or not file_path:
            continue
        abs_path = os.path.expanduser(os.path.expandvars(str(file_path)))
        # 从路径反推来源插件名（路径含 plugins/<name>/）
        plugin = ""
        try:
            normalized = abs_path.replace("\\", "/")
            marker = "/plugins/"
            if marker in normalized:
                plugin = normalized.split(marker, 1)[1].split("/", 1)[0]
        except Exception:
            plugin = ""
        result.append(
            {
                "plugin": plugin,
                "name": str(name),
                "description": str(entry.get("description", "") or ""),
                "file": abs_path,
            }
        )
    return result


def get_roles_dirs() -> List[str]:
    """
    获取 roles 的加载目录。

    返回:
        List[str]: roles 加载目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("roles_dirs", [])
        if p
    ]


def get_after_tool_call_cb_dirs() -> List[str]:
    """
    获取工具调用后回调函数实现目录。

    返回:
        List[str]: 工具调用后回调函数实现目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("after_tool_call_cb_dirs", [])
        if p
    ]


def get_builtin_input_handler_dirs() -> List[str]:
    """
    获取内置输入处理器扩展脚本目录。

    返回:
        List[str]: 内置输入处理器扩展脚本目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("builtin_input_handler_dirs", [])
        if p
    ]


def get_input_source_dirs() -> List[str]:
    """
    获取输入源扩展脚本目录（input_sources 扩展点）。

    返回:
        List[str]: 输入源扩展脚本目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("input_sources", [])
        if p
    ]


def get_output_source_dirs() -> List[str]:
    """
    获取输出源扩展脚本目录（output_sources 扩展点）。

    返回:
        List[str]: 输出源扩展脚本目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("output_sources", [])
        if p
    ]


def get_before_tool_call_cb_dirs() -> List[str]:
    """
    获取工具调用前回调函数实现目录。

    返回:
        List[str]: 工具调用前回调函数实现目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("before_tool_call_cb_dirs", [])
        if p
    ]


def get_before_model_call_cb_dirs() -> List[str]:
    """
    获取模型调用前回调函数实现目录。

    返回:
        List[str]: 模型调用前回调函数实现目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("before_model_call_cb_dirs", [])
        if p
    ]


def get_after_model_call_cb_dirs() -> List[str]:
    """
    获取模型调用后回调函数实现目录。

    返回:
        List[str]: 模型调用后回调函数实现目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("after_model_call_cb_dirs", [])
        if p
    ]


def get_tool_output_sanitizer_dirs() -> List[str]:
    """
    获取工具输出脱敏器回调函数实现目录。

    返回:
        List[str]: 工具输出脱敏器回调函数实现目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("tool_output_sanitizer_dirs", [])
        if p
    ]


def get_summary_cb_dirs() -> List[str]:
    """
    获取总结回调函数实现目录。

    返回:
        List[str]: 总结回调函数实现目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("summary_cb_dirs", [])
        if p
    ]


def get_event_callbacks() -> List[Dict[str, Any]]:
    """获取插件事件回调声明（event_callbacks 扩展点）。

    插件 config.yaml 通过 ``event_callbacks`` 字段声明回调目录，支持两种形式：

    - 字符串目录：等价于 ``{"dir": <str>, "events": None, "target": "event_bus"}``，
      回调目录内所有 .py 文件按文件名自动匹配事件（如 ``task_started_cb.py`` → ``task_started``）。
    - 字典：``{"dir": <str>, "events": [<短名>...], "target": <event_bus|hook|modifier>}``，
      ``events`` 缺省时自动探测目录内全部事件；``target`` 缺省为 ``event_bus``。

    返回:
        List[Dict[str, Any]]: 规范化后的声明列表，每项含 ``dir``（绝对路径）、
        ``events``（事件短名列表或 None 表示自动探测）、``target``（event_bus/hook/modifier）。
        非法配置项被跳过并告警。
    """
    from jarvis.jarvis_utils.output import PrettyOutput

    result: List[Dict[str, Any]] = []
    raw = GLOBAL_CONFIG_DATA.get("event_callbacks", [])
    if not isinstance(raw, list):
        PrettyOutput.auto_print(
            f"⚠️  event_callbacks 配置格式错误：期望列表，实际 {type(raw).__name__}，已忽略"
        )
        return result
    for entry in raw:
        if isinstance(entry, str):
            # 字符串目录：自动探测事件，默认 event_bus
            result.append(
                {
                    "dir": os.path.expanduser(os.path.expandvars(entry)),
                    "events": None,
                    "target": "event_bus",
                }
            )
        elif isinstance(entry, dict):
            dir_val = entry.get("dir")
            if not isinstance(dir_val, str) or not dir_val.strip():
                PrettyOutput.auto_print(
                    f"⚠️  event_callbacks 配置项缺少有效的 dir 字段，已忽略: {entry}"
                )
                continue
            events = entry.get("events")
            if events is not None and not isinstance(events, list):
                PrettyOutput.auto_print(
                    f"⚠️  event_callbacks 配置项 events 字段应为列表，已忽略: {entry}"
                )
                continue
            target = entry.get("target", "event_bus")
            if target not in ("event_bus", "hook", "modifier"):
                PrettyOutput.auto_print(
                    f"⚠️  event_callbacks 配置项 target 非法（应为 event_bus/hook/modifier），已忽略: {entry}"
                )
                continue
            result.append(
                {
                    "dir": os.path.expanduser(os.path.expandvars(dir_val)),
                    "events": events,
                    "target": target,
                }
            )
        else:
            PrettyOutput.auto_print(
                f"⚠️  event_callbacks 配置项类型非法（应为字符串或字典），已忽略: {entry}"
            )
    return result


def get_plugin_hook_dirs(plugin_name: str) -> Dict[str, Any]:
    """获取指定插件的 hook 类扩展点字段（供 '<plugin:插件名>' 手动加载）。

    当插件 config.yaml 声明 ``auto_load: false`` 且当前为 agent 进程时，其
    hook 类扩展点字段（全部扩展点字段，见 utils._PLUGIN_HOOK_FIELDS）不会合并
    进全局配置（不自动加载），而是保留在私有配置 ``plugin_configs.<plugin_name>``
    中。本函数从私有配置读取这些字段并返回规范化结果，供 input_handler 处理
    ``<plugin:插件名>`` 标记时手动注册。

    参数:
        plugin_name: 插件名（目录名或 config.yaml 的 name/id 字段）

    返回:
        Dict[str, Any]: 该插件的 hook 类扩展点字段字典。仅包含该插件实际声明的
        字段；目录类字段（input_handler/工具/规则/角色/agent 定义等）会展开路径，
        ``event_callbacks`` 会被规范化为 ``[{dir, events, target}, ...]`` 结构
        （与 :func:`get_event_callbacks` 一致），其余字段（replace_map/mcp 等）
        按原样返回。未找到插件或插件无 hook 时返回空字典。
    """
    from jarvis.jarvis_utils.output import PrettyOutput

    config = get_plugin_config(plugin_name)
    if not config:
        return {}

    result: Dict[str, Any] = {}
    # 目录类 hook 字段：直接读取并展开路径
    dir_fields = (
        "builtin_input_handler_dirs",
        "before_tool_call_cb_dirs",
        "after_tool_call_cb_dirs",
        "before_model_call_cb_dirs",
        "after_model_call_cb_dirs",
        "summary_cb_dirs",
        "tool_output_sanitizer_dirs",
        "rules_load_dirs",
        "tool_load_dirs",
        "roles_dirs",
        "agent_definition_dirs",
        "input_sources",
        "output_sources",
        "tool_call_parsers",
        "tool_result_renderers",
        "prompt_segments",
        "context_compressors",
        "message_renderers",
        "approval_policies",
        "session_stores",
        "rule_selectors",
        "tool_filters",
        "task_analysis_hooks",
        "plugin_context",
    )
    for field in dir_fields:
        value = config.get(field)
        if not value:
            continue
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            result[field] = [
                os.path.expanduser(os.path.expandvars(str(p)))
                for p in value
                if p
            ]
    # event_callbacks 字段：规范化（与 get_event_callbacks 一致）
    event_raw = config.get("event_callbacks")
    if event_raw is not None:
        normalized: List[Dict[str, Any]] = []
        if not isinstance(event_raw, list):
            PrettyOutput.auto_print(
                f"⚠️  插件 {plugin_name} 的 event_callbacks 配置格式错误：期望列表，实际 {type(event_raw).__name__}，已忽略"
            )
        else:
            for entry in event_raw:
                if isinstance(entry, str):
                    normalized.append(
                        {
                            "dir": os.path.expanduser(os.path.expandvars(entry)),
                            "events": None,
                            "target": "event_bus",
                        }
                    )
                elif isinstance(entry, dict):
                    dir_val = entry.get("dir")
                    if not isinstance(dir_val, str) or not dir_val.strip():
                        continue
                    events = entry.get("events")
                    if events is not None and not isinstance(events, list):
                        continue
                    target = entry.get("target", "event_bus")
                    if target not in ("event_bus", "hook", "modifier"):
                        continue
                    normalized.append(
                        {
                            "dir": os.path.expanduser(os.path.expandvars(dir_val)),
                            "events": events,
                            "target": target,
                        }
                    )
        if normalized:
            result["event_callbacks"] = normalized
    # 其余 hook 类字段（replace_map / mcp / orchestration / lsp / platforms /
    # timer_actions / audit / message_types / agent_types / gateway / ENV 等）
    # 按原样返回，供手动加载消费。目录类与 event_callbacks 已在上方处理。
    from jarvis.jarvis_utils.utils import _PLUGIN_HOOK_FIELDS

    for field in _PLUGIN_HOOK_FIELDS:
        if field in result or field in dir_fields or field == "event_callbacks":
            continue
        if field in config and config.get(field) is not None:
            result[field] = config[field]
    return result


def get_central_tool_repo() -> str:
    """
    获取中心工具Git仓库地址。

    返回:
        str: 中心工具Git仓库地址，如果未配置则返回空字符串
    """
    return cast(str, GLOBAL_CONFIG_DATA.get("central_tool_repo", ""))


def get_rules_load_dirs() -> List[str]:
    """
    获取规则加载目录。

    返回:
        List[str]: 规则加载目录列表
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("rules_load_dirs", [])
        if p
    ]


def get_central_rules_repo() -> str:
    """
    获取中心规则Git仓库地址。

    返回:
        str: 中心规则Git仓库地址，如果未配置则返回空字符串
    """
    return cast(str, GLOBAL_CONFIG_DATA.get("central_rules_repo", ""))


# Jarvis 官方插件市场仓库地址（未配置 plugin_market_repos 时的默认市场源）
_DEFAULT_PLUGIN_MARKET_REPOS = ["https://github.com/skyfireitdiy/plugin-market"]


def get_plugin_market_repos() -> List[str]:
    """
    获取插件市场Git仓库地址列表（支持多源）。

    每个插件市场仓库内含 `plugins/` 目录，每插件一个 YAML 文件描述插件元数据
    （id/name/description/repo/branch/author/license/categories），供 Jarvis
    客户端浏览与安装社区插件。未配置时默认只使用 Jarvis 官方插件市场仓库。

    返回:
        List[str]: 插件市场Git仓库地址列表
    """
    value = GLOBAL_CONFIG_DATA.get("plugin_market_repos")
    if not value:
        return list(_DEFAULT_PLUGIN_MARKET_REPOS)
    if isinstance(value, str):
        # 兼容单字符串配置，归一化为单元素列表
        return [value] if value.strip() else list(_DEFAULT_PLUGIN_MARKET_REPOS)
    return [str(v) for v in value if str(v).strip()] or list(
        _DEFAULT_PLUGIN_MARKET_REPOS
    )


def get_default_rule_names() -> List[str]:
    """
    获取默认规则名称列表。

    返回:
        List[str]: 默认规则名称列表，如果未配置则返回空列表
    """
    value = GLOBAL_CONFIG_DATA.get("default_rule_names", [])
    # 如果配置是列表，直接返回
    if isinstance(value, list):
        return cast(List[str], value)
    # 如果配置是字符串（兼容旧格式），按逗号分割
    if isinstance(value, str) and value.strip():
        return [name.strip() for name in value.split(",") if name.strip()]
    return []


def set_default_rule_names(rule_names: Optional[List[str]]) -> None:
    """
    设置默认规则名称列表。

    参数:
        rule_names: 规则名称列表，如果为 None 则不修改现有配置
    """
    if rule_names is not None:
        GLOBAL_CONFIG_DATA["default_rule_names"] = rule_names


def is_print_prompt() -> bool:
    """
    获取是否打印提示。

    返回：
        bool: 如果打印提示则返回True，默认为True
    """
    return cast(bool, GLOBAL_CONFIG_DATA.get("print_prompt", False))


def is_print_error_traceback() -> bool:
    """
    获取是否在错误输出时打印回溯调用链。

    返回：
        bool: 如果打印回溯则返回True，默认为False（不打印）
    """
    return False


def is_force_save_memory() -> bool:
    """
    获取是否强制保存记忆。

    返回：
        bool: 如果强制保存记忆则返回True，默认为False
    """
    return False


def is_enable_static_analysis() -> bool:
    """
    获取是否启用静态代码分析。

    返回：
        bool: 如果启用静态代码分析则返回True，默认为True
    """
    return True


def is_enable_build_validation() -> bool:
    """
    获取是否启用构建验证。

    返回：
        bool: 如果启用构建验证则返回True，默认为True
    """
    return True


def is_enable_impact_analysis() -> bool:
    """
    获取是否启用编辑影响范围分析。

    返回：
        bool: 如果启用影响范围分析则返回True，默认为True
    """
    return True


def is_enable_request_classification() -> bool:
    """
    获取是否启用需求分类功能。

    当启用时，CodeAgent 首次运行会对用户需求进行分类，并根据分类结果加载对应的系统提示词。
    默认启用，可通过配置文件设置 enable_request_classification: false 禁用。

    返回：
        bool: 如果启用需求分类则返回True，默认为True
    """
    return bool(GLOBAL_CONFIG_DATA.get("enable_request_classification", True))


def is_enable_quick_mode() -> bool:
    """
    获取是否启用极速模式。

    当启用时，CodeAgent 将跳过任务分类、规则自动加载、上下文推荐、方法论加载等步骤，直接处理用户请求。
    默认关闭，可通过配置文件设置 enable_quick_mode: true 启用。
    命令行参数 -q/--quick 也会启用此模式。

    返回：
        bool: 如果启用极速模式则返回True，默认为False
    """
    return bool(GLOBAL_CONFIG_DATA.get("enable_quick_mode", False))


def is_enable_native_tool_calls() -> bool:
    """
    获取是否启用原生 function calling（向支持 tools 的模型发送结构化工具定义）。

    默认开启；对不支持 tools 的端点，平台会自动降级为纯文本协议，不影响使用。
    可通过配置文件设置 enable_native_tool_calls: false 禁用。

    返回：
        bool: 如果启用原生工具调用则返回 True，默认为 True
    """
    return bool(GLOBAL_CONFIG_DATA.get("enable_native_tool_calls", True))


def is_enable_audit() -> bool:
    """
    获取是否启用审计系统。

    启用后，Agent 的关键行为事件（用户输入、工具调用、任务完成等）会被记录到
    ~/.jarvis/audit/ 目录下的 JSONL 审计日志，供安全审查与行为追踪。
    默认关闭，可通过配置文件设置 enable_audit: true 启用。

    返回：
        bool: 如果启用审计系统则返回 True，默认为 False
    """
    return bool(GLOBAL_CONFIG_DATA.get("enable_audit", False))


def _get_native_support_file() -> str:
    """原生工具调用支持记录文件路径。"""
    return os.path.join(get_data_dir(), "native_tool_support.json")


def is_model_native_supported(model_name: str) -> bool:
    """
    查询某个模型是否曾被确认支持原生 function calling。

    一旦某模型成功完成过一次原生工具调用，即被持久化记录为支持；
    之后即使遇到临时错误也不再降级到纯文本协议。

    返回：
        bool: 该模型是否已被记录为支持原生工具调用
    """
    if not model_name:
        return False
    try:
        with open(_get_native_support_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return bool(isinstance(data, dict) and data.get(model_name))
    except Exception:
        return False


def mark_model_native_supported(model_name: str) -> None:
    """
    持久化记录某个模型支持原生 function calling。

    在模型成功返回原生响应（content 或 tool_calls）后调用。
    写入失败不影响主流程。
    """
    if not model_name:
        return
    try:
        path = _get_native_support_file()
        data: dict = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        if data.get(model_name):
            return
        data[model_name] = True
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_request_timeout() -> Optional[float]:
    """
    获取 SDK 请求超时（秒）。

    request_timeout 配置缺失或为 0/空时返回默认值 300（5 分钟），
    避免因服务器原因导致请求永久阻塞；用户显式配置了有效值则优先使用配置值。

    返回：
        Optional[float]: 请求超时秒数；未配置时返回默认 300 秒
    """
    DEFAULT_REQUEST_TIMEOUT = 300.0
    value = GLOBAL_CONFIG_DATA.get("request_timeout")
    if value is None or value == "":
        return DEFAULT_REQUEST_TIMEOUT
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        return DEFAULT_REQUEST_TIMEOUT
    return timeout if timeout > 0 else DEFAULT_REQUEST_TIMEOUT


def get_build_validation_timeout() -> int:
    """
    获取构建验证的超时时间（秒）。

    返回：
        int: 超时时间，默认为30秒
    """
    return int(GLOBAL_CONFIG_DATA.get("build_validation_timeout", 30))


def get_build_validation_config() -> Dict[str, Any]:
    """
    获取构建验证的静态用户配置。

    静态配置（disable_build_validation / disable_reason / custom_build_command）
    合并进 config.yaml 的 build_validation 配置项，通过 GLOBAL_CONFIG_DATA 读取
    （全局 + 项目级自动合并，项目级覆盖全局）。

    返回：
        Dict[str, Any]: 构建验证静态配置字典，未配置时返回空字典
    """
    config = GLOBAL_CONFIG_DATA.get("build_validation", {})
    if not isinstance(config, dict):
        return {}
    return config


def update_build_validation_config(project_root: str, updates: Dict[str, Any]) -> bool:
    """将构建验证静态配置写回项目级 config.yaml，并同步到 GLOBAL_CONFIG_DATA。

    静态配置写操作（disable_build_validation / enable_build_validation /
    set_custom_build_command）需要持久化到项目级 config.yaml。写入时保留
    schema 注释头（# yaml-language-server: ...），并带 .yaml.bak 备份。

    Args:
        project_root: 项目根目录
        updates: 要更新的 build_validation 配置项（键值对）

    Returns:
        bool: 是否写入成功
    """
    import shutil
    from pathlib import Path

    import yaml  # type: ignore[import-untyped]

    from jarvis.jarvis_utils.output import PrettyOutput

    config_dir = os.path.join(project_root, ".jarvis")
    config_path = os.path.join(config_dir, "config.yaml")

    try:
        os.makedirs(config_dir, exist_ok=True)

        # 读取现有 config.yaml，保留开头的注释行（含 schema 注释头）
        header_comments = ""
        existing: Dict[str, Any] = {}
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                raw = f.read()
            lines = raw.split("\n")
            comment_lines = []
            for line in lines:
                stripped = line.strip()
                if stripped.startswith("#") or stripped == "":
                    comment_lines.append(line)
                else:
                    break
            if comment_lines:
                header_comments = "\n".join(comment_lines) + "\n"
            try:
                parsed = yaml.safe_load(raw)
                if isinstance(parsed, dict):
                    existing = parsed
            except Exception:
                existing = {}

        # 合并 build_validation 配置
        build_validation = existing.get("build_validation")
        if not isinstance(build_validation, dict):
            build_validation = {}
        build_validation.update(updates)
        existing["build_validation"] = build_validation

        # 备份
        if os.path.exists(config_path):
            backup_path = Path(config_path).with_suffix(".yaml.bak")
            shutil.copy(config_path, str(backup_path))

        # 写回（保留开头的注释行）
        content = ""
        if header_comments:
            content += header_comments
        content += yaml.safe_dump(
            existing, allow_unicode=True, default_flow_style=False, sort_keys=False
        )
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(content)

        # 同步到 GLOBAL_CONFIG_DATA，使后续读取立即生效
        set_config("build_validation", build_validation)
        return True
    except Exception as e:
        PrettyOutput.auto_print(f"❌ 保存构建验证配置到 config.yaml 失败: {e}")
        return False


def get_mcp_config() -> List[Dict[str, Any]]:
    """
    获取MCP配置列表。

    返回:
        List[Dict[str, Any]]: MCP配置项列表，如果未配置则返回空列表

    兼容 ``mcp`` 为字典的写法（如插件声明 ``mcp.config_file`` 指向
    mcp.json），此时返回空列表，避免把字典的 key 当作配置项遍历。
    """
    mcp_config = GLOBAL_CONFIG_DATA.get("mcp", [])
    if not isinstance(mcp_config, list):
        return []
    return cast(List[Dict[str, Any]], mcp_config)


def get_plugin_platform_dirs() -> List[str]:
    """获取插件声明的平台实现目录（platforms 扩展点）。

    插件 config.yaml 通过 ``platforms`` 字段声明自带的平台实现目录（目录内为
    ``BasePlatform`` 子类，复用 ``PlatformRegistry.load_platform_from_dir`` 加载）：

        platforms:
          - "{{plugin_dir}}/platforms"

    返回:
        List[str]: 插件平台目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("platforms", [])
        if p
    ]


def get_plugin_timer_action_dirs() -> List[str]:
    """获取插件声明的定时任务动作实现目录（timer_actions 扩展点）。

    插件 config.yaml 通过 ``timer_actions`` 字段声明自带的定时动作实现目录
    （目录内 .py 文件导出 ``timer_action(name, params)`` 函数，见
    ``TimerActionRegistry.load_plugin_actions``）：

        timer_actions:
          - "{{plugin_dir}}/timer_actions"

    返回:
        List[str]: 插件定时动作目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("timer_actions", [])
        if p
    ]


def get_plugin_tool_call_parser_dirs() -> List[str]:
    """获取插件声明的工具调用解析器实现目录（tool_call_parsers 扩展点）。

    插件 config.yaml 通过 ``tool_call_parsers`` 字段声明自带的解析器实现目录
    （目录内 .py 文件导出 ``parse_tool_calls(content) -> list[dict]`` 函数或
    ``register_tool_call_parsers()`` 工厂，见
    ``ToolCallParserRegistry.load_plugin_parsers``）：

        tool_call_parsers:
          - "{{plugin_dir}}/tool_call_parsers"

    返回:
        List[str]: 插件解析器目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("tool_call_parsers", [])
        if p
    ]


def get_plugin_tool_result_renderer_dirs() -> List[str]:
    """获取插件声明的工具结果渲染器实现目录（tool_result_renderers 扩展点）。

    插件 config.yaml 通过 ``tool_result_renderers`` 字段声明自带的渲染器实现目录
    （目录内 .py 文件导出 ``TOOL_NAMES`` 列表与 ``render(tool_name, result, context)``
    函数，见 ``ToolResultRendererRegistry.load_plugin_renderers``）：
        tool_result_renderers:
          - "{{plugin_dir}}/tool_result_renderers"

    返回:
        List[str]: 插件渲染器目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("tool_result_renderers", [])
        if p
    ]


def get_plugin_prompt_segment_dirs() -> List[str]:
    """获取插件声明的 prompt 片段实现目录（prompt_segments 扩展点）。

    插件 config.yaml 通过 ``prompt_segments`` 字段声明自带的 prompt 片段目录
    （目录内 .py 文件导出 ``SEGMENT`` 字典与 ``render(ctx) -> str | None`` 函数，
    或 ``register_prompt_segments()`` 工厂，见
    ``PromptSegmentRegistry.load_plugin_segments``）：

        prompt_segments:
          - "{{plugin_dir}}/prompt_segments"

    返回:
        List[str]: 插件 prompt 片段目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("prompt_segments", [])
        if p
    ]


def get_plugin_context_compressor_dirs() -> List[str]:
    """获取插件声明的上下文压缩策略目录（context_compressors 扩展点）。

    插件 config.yaml 通过 ``context_compressors`` 字段声明自带的压缩策略目录
    （目录内 .py 文件导出 ``STRATEGY`` 字典与 ``compress(messages, ctx)`` 函数，
    或 ``register_context_compressors()`` 工厂，见
    ``ContextCompressorRegistry.load_plugin_compressors``）：
        context_compressors:
          - "{{plugin_dir}}/compressors"

    返回:
        List[str]: 插件压缩策略目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("context_compressors", [])
        if p
    ]


def get_plugin_message_renderer_dirs() -> List[str]:
    """获取插件声明的消息渲染器目录（message_renderers 扩展点）。

    插件 config.yaml 通过 ``message_renderers`` 字段声明自带的消息渲染器目录
    （目录内 .py 文件导出 ``RENDERER`` 字典与 ``render(message, ctx)`` 函数，
    或 ``register_message_renderers()`` 工厂，见
    ``MessageRendererRegistry.load_plugin_renderers``）：
        message_renderers:
          - "{{plugin_dir}}/renderers"

    返回:
        List[str]: 插件消息渲染器目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("message_renderers", [])
        if p
    ]


def get_plugin_approval_policy_dirs() -> List[str]:
    """获取插件声明的工具审批策略目录（approval_policies 扩展点）。

    插件 config.yaml 通过 ``approval_policies`` 字段声明自带的审批策略目录
    （目录内 .py 文件导出 ``POLICY`` 字典与
    ``evaluate(tool_name, arguments, ctx)`` 函数，或
    ``register_approval_policies()`` 工厂，见
    ``ApprovalPolicyRegistry.load_plugin_policies``）：
        approval_policies:
          - "{{plugin_dir}}/policies"

    返回:
        List[str]: 插件审批策略目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("approval_policies", [])
        if p
    ]


def get_plugin_session_store_dirs() -> List[str]:
    """获取插件声明的会话存储后端目录（session_stores 扩展点）。

    插件 config.yaml 通过 ``session_stores`` 字段声明自带的会话存储后端目录
    （目录内 .py 文件导出 ``STORE`` 字典与
    ``save`` / ``load`` / ``list_sessions`` / ``delete`` 函数，或
    ``register_session_stores()`` 工厂，见
    ``SessionStoreRegistry.load_plugin_stores``）：
        session_stores:
          - "{{plugin_dir}}/stores"

    返回:
        List[str]: 插件会话存储后端目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("session_stores", [])
        if p
    ]


def get_plugin_rule_selector_dirs() -> List[str]:
    """获取插件声明的规则选择器目录（rule_selectors 扩展点）。

    插件 config.yaml 通过 ``rule_selectors`` 字段声明自带的规则选择器目录
    （目录内 .py 文件导出 ``SELECTOR`` 字典与 ``select`` / ``filter_rules``
    函数，或 ``register_rule_selectors()`` 工厂，见
    ``RuleSelectorRegistry.load_plugin_selectors``）：
        rule_selectors:
          - "{{plugin_dir}}/selectors"

    返回:
        List[str]: 插件规则选择器目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("rule_selectors", [])
        if p
    ]


def get_plugin_tool_filter_dirs() -> List[str]:
    """获取插件声明的工具过滤器目录（tool_filters 扩展点）。

    插件 config.yaml 通过 ``tool_filters`` 字段声明自带的工具过滤器目录
    （目录内 .py 文件导出 ``FILTER`` 字典与 ``filter_tools`` 函数，或
    ``register_tool_filters()`` 工厂，见
    ``ToolFilterRegistry.load_plugin_filters``）：
        tool_filters:
          - "{{plugin_dir}}/filters"

    返回:
        List[str]: 插件工具过滤器目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("tool_filters", [])
        if p
    ]


def get_plugin_task_analysis_hook_dirs() -> List[str]:
    """获取插件声明的任务分析钩子目录（task_analysis_hooks 扩展点）。

    插件 config.yaml 通过 ``task_analysis_hooks`` 字段声明自带的任务分析
    钩子目录（目录内 .py 文件导出 ``HOOK`` 字典与 ``before_analysis(ctx)``
    函数，或 ``register_task_analysis_hooks()`` 工厂，见
    ``TaskAnalysisHookRegistry.load_plugin_hooks``）：
        task_analysis_hooks:
          - "{{plugin_dir}}/analysis_hooks"

    返回:
        List[str]: 插件任务分析钩子目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("task_analysis_hooks", [])
        if p
    ]


def get_plugin_context_dirs() -> List[str]:
    """获取插件声明的上下文数据存储后端目录（plugin_context 扩展点）。

    插件 config.yaml 通过 ``plugin_context`` 字段声明自带的上下文存储后端
    目录（目录内 .py 文件导出 ``CONTEXT_STORE`` 字典与
    ``get`` / ``set`` / ``delete`` / ``list_keys`` 函数，或
    ``register_context_stores()`` 工厂，见
    ``PluginContextRegistry.load_plugin_stores``）：
        plugin_context:
          - "{{plugin_dir}}/context_stores"

    返回:
        List[str]: 插件上下文存储后端目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("plugin_context", [])
        if p
    ]


def get_plugin_audit_sink_dirs() -> List[str]:
    """获取插件声明的审计 sink 实现目录（audit 扩展点）。

    插件 config.yaml 通过 ``audit.sinks`` 字段声明自带的审计目标实现目录
    （目录内 .py 文件导出 ``audit_sink(event_type, data)`` 函数，见
    ``AuditSinkRegistry.load_plugin_sinks``）：

        audit:
          sinks:
            - "{{plugin_dir}}/audit_sinks"

    返回:
        List[str]: 插件审计 sink 目录绝对路径列表（已展开 ~ 与环境变量）
    """
    audit_config = GLOBAL_CONFIG_DATA.get("audit", {}) or {}
    if not isinstance(audit_config, dict):
        audit_config = {}
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in audit_config.get("sinks", [])
        if p
    ]


def get_plugin_audit_event_types() -> List[str]:
    """获取插件声明的自定义审计事件类型（audit 扩展点）。

    插件 config.yaml 通过 ``audit.event_types`` 字段声明自定义审计事件类型
    （字符串列表），写入审计日志时可用作事件类型：

        audit:
          event_types:
            - "plugin_sync"

    返回:
        List[str]: 插件自定义审计事件类型列表
    """
    audit_config = GLOBAL_CONFIG_DATA.get("audit", {}) or {}
    if not isinstance(audit_config, dict):
        audit_config = {}
    return [str(t) for t in audit_config.get("event_types", []) if t]


def get_plugin_message_type_dirs() -> List[str]:
    """获取插件声明的自定义消息类型实现目录（message_types 扩展点）。

    插件 config.yaml 通过 ``message_types`` 字段声明自带的自定义网关消息类型
    实现目录（目录内 .py 文件导出 ``message_handler(message)`` 函数，见
    ``MessageTypeRegistry.load_plugin_message_types``）：

        message_types:
          - "{{plugin_dir}}/message_types"

    返回:
        List[str]: 插件消息类型目录绝对路径列表（已展开 ~ 与环境变量）
    """
    return [
        os.path.expanduser(os.path.expandvars(str(p)))
        for p in GLOBAL_CONFIG_DATA.get("message_types", [])
        if p
    ]


def get_plugin_agent_types() -> List[Dict[str, Any]]:
    """获取插件声明的自定义 Agent 类型（agent_types 扩展点）。

    插件 config.yaml 通过 ``agent_types`` 字段声明自带的**全新 Agent 类型**
    （对象数组，每项含 name/entry_point/description），创建 Agent 时
    ``agent_type`` 即可选用插件注册的类型，由插件声明的 ``entry_point``
    可执行入口启动：

        agent_types:
          - name: "chat_agent"
            entry_point: "my_plugin_chat_agent"
            description: "专用对话 Agent"

    返回:
        List[Dict[str, Any]]: 插件 Agent 类型声明列表（name/entry_point/description）
    """
    agent_types = GLOBAL_CONFIG_DATA.get("agent_types", [])
    if not isinstance(agent_types, list):
        return []
    result = []
    for entry in agent_types:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not name:
            continue
        raw_args = entry.get("args")
        raw_env = entry.get("env")
        result.append(
            {
                "name": str(name),
                "entry_point": str(entry.get("entry_point") or ""),
                "description": str(entry.get("description") or ""),
                "args": [str(a) for a in raw_args] if isinstance(raw_args, list) else [],
                "env": (
                    {str(k): str(v) for k, v in raw_env.items()}
                    if isinstance(raw_env, dict)
                    else {}
                ),
            }
        )
    return result


def get_plugin_gateway_config() -> Dict[str, Any]:
    """获取插件声明的网关扩展配置（gateway 扩展点）。

    插件 config.yaml 通过 ``gateway`` 字段声明自带的网关扩展：自定义 API
    端点（routes）与网关中间件（middleware），安装后自动挂载到网关：

        gateway:
          routes:
            - path: "/api/plugins/dhttp/webhook"
              method: "POST"
              handler: "{{plugin_dir}}/gateway_routes"
          middleware:
            - name: "audit_middleware"
              handler: "{{plugin_dir}}/gateway_middleware"

    返回:
        Dict[str, Any]: 插件网关扩展配置，含 ``routes``（路径/方法/实现目录
        声明列表）与 ``middleware``（名称/实现目录声明列表）
    """
    gateway_config = GLOBAL_CONFIG_DATA.get("gateway", {}) or {}
    if not isinstance(gateway_config, dict):
        return {}
    routes = gateway_config.get("routes") or []
    middleware = gateway_config.get("middleware") or []
    return {
        "routes": [r for r in routes if isinstance(r, dict)] if isinstance(routes, list) else [],
        "middleware": (
            [m for m in middleware if isinstance(m, dict)]
            if isinstance(middleware, list)
            else []
        ),
    }


def get_gateway_auth_config() -> Dict[str, Any]:
    """
    获取 Gateway 认证配置。

    返回:
        Dict[str, Any]: Gateway 认证配置字典
    """
    config = GLOBAL_CONFIG_DATA.get("gateway_auth", {})
    if not isinstance(config, dict):
        config = {}

    return dict(config)


# ==============================================================================
# Web Search Configuration
# ==============================================================================


def get_web_search_platform_name() -> Optional[str]:
    """
    获取Web搜索使用的平台名称。

    使用 normal_llm 的平台配置。

    返回:
        Optional[str]: 平台名称，如果未配置则返回None
    """
    return get_normal_platform_name()


def get_web_search_model_name() -> Optional[str]:
    """
    获取Web搜索使用的模型名称。

    使用 normal_llm 的模型配置。

    返回:
        Optional[str]: 模型名称，如果未配置则返回None
    """
    return get_normal_model_name()


# ==============================================================================
# Tool Configuration
# ==============================================================================


def _get_resolved_tool_config(
    tool_group_override: Optional[str] = None,
) -> Dict[str, Any]:
    """
    解析并合并工具配置，处理工具组。

    优先级顺序:
    1. tool_group 中定义的组配置
    2. 默认配置（所有工具都启用）

    返回:
        Dict[str, Any]: 解析后的工具配置字典，包含 'use' 和 'dont_use' 列表
    """
    group_config = {}
    tool_group_name = tool_group_override or GLOBAL_CONFIG_DATA.get("tool_group")
    tool_groups = GLOBAL_CONFIG_DATA.get("tool_groups", [])

    if tool_group_name and isinstance(tool_groups, list):
        for group_item in tool_groups:
            if isinstance(group_item, dict) and tool_group_name in group_item:
                group_config = group_item[tool_group_name]
                break

    # 如果没有找到配置组，返回默认配置（空列表表示使用所有工具）
    return group_config.copy() if group_config else {"use": [], "dont_use": []}


def get_tool_use_list() -> List[str]:
    """
    获取要使用的工具列表。

    返回:
        List[str]: 要使用的工具名称列表，空列表表示使用所有工具
    """
    config = _get_resolved_tool_config()
    return cast(List[str], config.get("use", []))


def get_tool_dont_use_list() -> List[str]:
    """
    获取不使用的工具列表。

    返回:
        List[str]: 不使用的工具名称列表
    """
    config = _get_resolved_tool_config()
    return cast(List[str], config.get("dont_use", []))


def get_tool_filter_threshold() -> int:
    """
    获取AI工具筛选的阈值。

    返回:
        int: 当工具数量超过此阈值时，触发AI筛选。默认为500
    """
    return 500


def get_script_execution_timeout() -> int:
    """
    获取脚本执行的超时时间（秒）。

    返回:
        int: 超时时间（180秒/3分钟）
    """
    return 180


def is_save_session_history() -> bool:
    """
    是否保存会话记录。

    返回:
        bool: 如果要保存会话记录则返回True, 默认为False
    """
    return GLOBAL_CONFIG_DATA.get("save_session_history", False) is True


def is_auto_resume_session() -> bool:
    """
    是否启用CodeAgent自动恢复会话。

    返回:
        bool: 如果启用自动恢复会话则返回True, 默认为False
    """
    return GLOBAL_CONFIG_DATA.get("auto_resume_session", False) is True


def is_immediate_abort() -> bool:
    """
    是否启用立即中断：当在对话过程中检测到用户中断信号时，立即停止输出并返回。
    默认关闭
    """
    return True


def is_non_interactive() -> bool:
    """
    获取是否启用非交互模式。

    返回：
        bool: 如果启用非交互模式则返回True，默认为False
    """
    try:
        # 优先基于当前激活的 Agent 状态判断，避免跨 Agent 互相污染
        from jarvis.jarvis_utils import globals as _g

        current_agent_name = _g.get_current_agent_name()
        if current_agent_name:
            agent = _g.get_agent(current_agent_name)
            if agent is not None and hasattr(agent, "non_interactive"):
                try:
                    return bool(getattr(agent, "non_interactive"))
                except Exception:
                    return False
    except Exception:
        # 防御式兜底，保持返回 False 不影响主流程
        return False
    # 无当前 Agent 时默认返回 False，避免依赖全局配置或环境变量
    return False


def is_quiet() -> bool:
    """
    获取是否启用安静模式（quiet）。

    启用后抑制 jca 的富文本控制台输出（仍保留网关/事件输出），
    用于评测等需要减少日志噪音的场景。默认关闭。

    返回：
        bool: 如果启用安静模式则返回True，默认为False
    """
    return GLOBAL_CONFIG_DATA.get("quiet", False) is True


def is_skip_predefined_tasks() -> bool:
    """
    是否跳过预定义任务加载。

    返回：
        bool: 如果跳过预定义任务加载则返回True，默认为False
    """
    return GLOBAL_CONFIG_DATA.get("skip_predefined_tasks", False) is True


def get_auto_complete_verify_rounds() -> int:
    """获取自动完成核查子循环的最大轮次。

    非交互模式下检测到 !!!COMPLETE!!! 标记后，允许模型在确认阶段调用工具
    （跑测试、看 git diff、查任务列表等）核实是否真正完成，最多执行该轮次。
    默认 4；设为 0 时退回旧的单次文本确认（不允许调工具核实）。

    返回:
        int: 最大核查轮次，默认 4
    """
    try:
        value = int(GLOBAL_CONFIG_DATA.get("auto_complete_verify_rounds", 4))
    except (TypeError, ValueError):
        return 4
    return max(value, 0)


def get_addon_prompt_threshold() -> int:
    """
    获取附加提示的触发阈值（字符数）。

    当消息长度超过此阈值时，会自动添加默认的附加提示。

    返回:
        int: 触发阈值，默认为4096
    """
    return 4096


def is_enable_intent_recognition() -> bool:
    """
    获取是否启用意图识别功能。

    返回:
        bool: 是否启用意图识别，默认为True（可通过 GLOBAL_CONFIG_DATA['enable_intent_recognition'] 配置）
    """
    return True


def is_enable_memory_organizer() -> bool:
    """
    获取是否启用自动记忆整理功能。

    返回:
        bool: 是否启用自动记忆整理，默认为False（可通过 GLOBAL_CONFIG_DATA['enable_memory_organizer'] 配置）
    """
    return False


def is_enable_memory_value_filter() -> bool:
    """
    获取是否启用写时记忆价值过滤。

    启用后，save 时对未显式标注 importance 的记忆做启发式价值判断：
    纯客套/过短/无信息量内容将被丢弃，避免污染记忆库。
    默认开启，可通过 GLOBAL_CONFIG_DATA['enable_memory_value_filter'] 配置关闭。

    返回:
        bool: 是否启用写时记忆价值过滤，默认为True
    """
    return bool(GLOBAL_CONFIG_DATA.get("enable_memory_value_filter", True))


def is_enable_memory_compress() -> bool:
    """
    获取是否启用存储前压缩。

    启用后，save 超长记忆（超过阈值）时对内容做规则式摘要压缩后再存储，
    原始完整内容保留在 original_content 字段，控制记忆库体积与检索 token 成本。
    默认开启，可通过 GLOBAL_CONFIG_DATA['enable_memory_compress'] 配置关闭。

    返回:
        bool: 是否启用存储前压缩，默认为True
    """
    return bool(GLOBAL_CONFIG_DATA.get("enable_memory_compress", True))


def get_memory_compress_threshold() -> int:
    """
    获取存储前压缩的 token 阈值。

    记忆内容 token 数超过该阈值时触发压缩。默认 2000。
    可通过 GLOBAL_CONFIG_DATA['memory_compress_threshold'] 配置。

    返回:
        int: 压缩 token 阈值
    """
    return int(GLOBAL_CONFIG_DATA.get("memory_compress_threshold", 2000))


def get_context_budget_usage_ratio() -> float:
    """
    获取上下文总预算使用率。

    上下文总预算 = 模型 max_input_tokens × 使用率（留出余量，避免顶满窗口）。
    默认 0.9，可通过 GLOBAL_CONFIG_DATA['context_budget_usage_ratio'] 配置。

    返回:
        float: 上下文总预算使用率
    """
    return float(GLOBAL_CONFIG_DATA.get("context_budget_usage_ratio", 0.9))


def get_context_layer_ratios() -> Dict[str, float]:
    """
    获取上下文分层注入的预算占比。

    各层占「上下文总预算」的比例，用于把有限的上下文窗口按优先级分配给
    系统提示、记忆检索、工具描述、规则、对话历史、当前任务等组成部分。
    默认值参考方案文档，可通过 GLOBAL_CONFIG_DATA['context_layer_ratios'] 覆盖。

    返回:
        Dict[str, float]: 各层占比（键为层名，值为 0~1 的比例）
    """
    defaults = {
        "system_prompt": 0.20,  # 系统提示（固定）
        "memory_retrieval": 0.20,  # 记忆检索（动态，按相关性截断）
        "tool_description": 0.15,  # 工具描述（随启用工具变化）
        "rules": 0.10,  # 规则/规范
        "conversation_history": 0.25,  # 对话历史（可压缩）
        "current_task": 0.10,  # 当前任务/用户输入（固定保留）
    }
    configured = GLOBAL_CONFIG_DATA.get("context_layer_ratios")
    if isinstance(configured, dict):
        merged = dict(defaults)
        for key, value in configured.items():
            try:
                merged[key] = float(value)
            except (TypeError, ValueError):
                pass
        return merged
    return defaults


def get_context_memory_retrieval_budget() -> int:
    """
    获取单次记忆检索注入的 token 上限。

    检索结果按相关性排序后，累计 token 超过该上限即截断。
    默认 3000，可通过 GLOBAL_CONFIG_DATA['context_memory_retrieval_budget'] 配置。

    返回:
        int: 单次记忆检索注入 token 上限
    """
    return int(GLOBAL_CONFIG_DATA.get("context_memory_retrieval_budget", 3000))


def calculate_layer_token_budget(total_tokens: int) -> Dict[str, int]:
    """
    按分层占比计算各上下文组成部分的 token 预算。

    基于 get_context_layer_ratios() 的占比，把 total_tokens 分配给
    系统提示、记忆检索、工具描述、规则、对话历史、当前任务等层。
    占比为比例（0~1），各层预算 = total_tokens × 占比（向下取整）。

    Args:
        total_tokens: 上下文总预算（token 数）

    Returns:
        Dict[str, int]: 各层 token 预算（键为层名）
    """
    ratios = get_context_layer_ratios()
    budgets: Dict[str, int] = {}
    for layer, ratio in ratios.items():
        budgets[layer] = int(total_tokens * float(ratio))
    return budgets


def is_pipeline_cleanup_on_failure() -> bool:
    """
    获取流水线失败/中止时是否自动清理已创建的常驻 Agent。

    默认开启：流水线因失败或中止结束时，自动删除为各阶段创建的常驻 Agent，
    避免残留进程占用资源。可通过 GLOBAL_CONFIG_DATA['pipeline_cleanup_on_failure']
    关闭（如调试时需要保留 Agent 现场）。

    返回:
        bool: 是否在失败/中止时清理已创建 Agent
    """
    return bool(GLOBAL_CONFIG_DATA.get("pipeline_cleanup_on_failure", True))


def is_enable_autonomous() -> bool:
    """
    获取是否启用智能增强功能（情绪识别、歧义检测、对话管理、主动交互）。

    返回:
        bool: 是否启用智能增强功能，默认为False
    """
    return GLOBAL_CONFIG_DATA.get("enable_autonomous", False) is True


def get_conversation_turn_threshold(max_input_tokens: Optional[int] = None) -> int:
    """
    获取对话轮次阈值，用于触发总结。

    阈值根据上下文大小动态计算：max_input_tokens / 1000。
    例如 200000 token 的上下文窗口对应 200 轮。

    参数:
        max_input_tokens: 上下文窗口大小（token 数）。未传入时取当前默认模型配置。

    返回:
        int: 对话轮次阈值（至少为 1）
    """
    if max_input_tokens is None:
        max_input_tokens = get_max_input_token_count()
    try:
        threshold = int(max_input_tokens) // 1000
    except (TypeError, ValueError):
        threshold = 0
    return max(1, threshold)


def get_sliding_window_size() -> int:
    """
    获取滑动窗口大小，用于滑动窗口压缩策略。

    返回:
        int: 滑动窗口大小（保留最近的用户/工具消息4条和助手消息5条，共9条，奇数以避免连续的同role消息）
    """
    return 5


def get_importance_score_threshold() -> float:
    """
    获取重要性评分阈值，用于重要性评分压缩策略。

    返回:
        float: 重要性评分阈值（低于此阈值的消息将被压缩，默认3.0）
    """
    return 3.0


def get_incremental_summary_chunk_size() -> int:
    """
    获取增量摘要的chunk大小，用于增量摘要压缩策略。

    返回:
        int: chunk大小（每个chunk包含的对话轮数，默认20轮）
    """
    return 20


def get_diff_visualization_mode() -> str:
    """
    获取 diff 可视化模式

    返回:
        str: diff 可视化模式，可选值: "unified", "syntax", "compact", "side_by_side", "default"
        默认为 "unified"
    """
    return "side_by_side"


def get_diff_show_line_numbers() -> bool:
    """
    获取是否在 diff 中显示行号

    返回:
        bool: 是否显示行号，默认为 True
    """
    return True


def get_diff_large_file_threshold() -> int:
    """
    获取大文件阈值（超过此行数只显示统计）

    返回:
        int: 大文件阈值，默认为 300
    """
    return 300


def get_submit_keys() -> List[str]:
    """
    获取多行输入的提交快捷键列表。

    返回:
        List[str]: 提交快捷键列表，默认为 ["c-j", "c-]", "c-d"]（Ctrl+J、Ctrl+] 和 Ctrl+D）
    """
    value = GLOBAL_CONFIG_DATA.get("submit_keys")
    # 如果配置是列表，直接返回
    if isinstance(value, list):
        return [str(k) for k in value if k]
    # 如果配置是字符串（支持逗号分隔），按逗号分割
    if isinstance(value, str) and value.strip():
        return [key.strip() for key in value.split(",") if key.strip()]
    # 默认值
    return ["c-j", "c-]", "c-d"]


# ==============================================================================
# 工具黑名单（dont_use）持久化
# ==============================================================================
def _resolve_tool_config_file() -> str:
    """解析要写回的工具配置文件路径。

    优先使用显式指定的配置文件（g_config_file），否则使用用户全局配置
    ~/.jarvis/config.yaml。
    """
    try:
        from jarvis.jarvis_utils import utils as _utils

        explicit = getattr(_utils, "g_config_file", None)
        if explicit:
            return str(explicit)
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".jarvis", "config.yaml")


def _write_config_updates(config_path: str, updates: Dict[str, Any]) -> bool:
    """把 updates 合并写回指定 config.yaml（保留注释头 + .bak 备份）。"""
    import shutil
    from pathlib import Path

    import yaml  # type: ignore[import-untyped]

    try:
        config_dir = os.path.dirname(config_path)
        if config_dir:
            os.makedirs(config_dir, exist_ok=True)
        header_comments = ""
        existing: Dict[str, Any] = {}
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                raw = f.read()
            lines = raw.split("\n")
            comment_lines = []
            for line in lines:
                stripped = line.strip()
                if stripped.startswith("#") or stripped == "":
                    comment_lines.append(line)
                else:
                    break
            if comment_lines:
                header_comments = "\n".join(comment_lines) + "\n"
            try:
                parsed = yaml.safe_load(raw)
                if isinstance(parsed, dict):
                    existing = parsed
            except Exception:
                existing = {}
        existing.update(updates)
        if os.path.exists(config_path):
            backup_path = Path(config_path).with_suffix(".yaml.bak")
            shutil.copy(config_path, str(backup_path))
        content = header_comments + yaml.safe_dump(
            existing, allow_unicode=True, default_flow_style=False, sort_keys=False
        )
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(content)
        return True
    except Exception as e:
        try:
            from jarvis.jarvis_utils.output import PrettyOutput

            PrettyOutput.auto_print(f"❌ 写回工具配置失败: {e}")
        except Exception:
            pass
        return False


def _current_tool_group_name() -> str:
    """当前生效的工具组名（空字符串表示未配置）。"""
    name = GLOBAL_CONFIG_DATA.get("tool_group") or ""
    return str(name).strip()


def _get_tool_group_entry(
    tool_groups: Any, group_name: str
) -> Dict[str, Any]:
    """在 tool_groups 列表中查找指定组，返回其配置字典（不存在返回空 dict）。"""
    if not group_name or not isinstance(tool_groups, list):
        return {}
    for item in tool_groups:
        if isinstance(item, dict) and group_name in item:
            cfg = item[group_name]
            if isinstance(cfg, dict):
                return cfg
    return {}


def get_tool_dont_use_config() -> Dict[str, Any]:
    """获取当前工具黑名单配置（供前端展示/勾选）。

    返回:
        {"tool_group": 组名, "dont_use": [...], "use": [...]}
    """
    group_name = _current_tool_group_name()
    resolved = _get_resolved_tool_config()
    return {
        "tool_group": group_name,
        "dont_use": list(resolved.get("dont_use", []) or []),
        "use": list(resolved.get("use", []) or []),
    }


def set_tool_dont_use_list(dont_use: List[str]) -> Dict[str, Any]:
    """设置当前工具组的黑名单（dont_use），并持久化到配置文件 + 同步内存。

    Args:
        dont_use: 要禁用的工具名列表

    Returns:
        {"success": bool, "tool_group": str, "dont_use": [...], "error": str}
    """
    group_name = _current_tool_group_name()
    if not group_name:
        return {
            "success": False,
            "tool_group": "",
            "dont_use": [],
            "error": "未配置 tool_group，无法写入黑名单（请先在配置中设置 tool_group）",
        }
    # 规范化：去重、去空白、保序
    cleaned: List[str] = []
    for name in dont_use or []:
        s = str(name).strip()
        if s and s not in cleaned:
            cleaned.append(s)
    # 更新内存中的 tool_groups
    tool_groups = GLOBAL_CONFIG_DATA.get("tool_groups", [])
    if not isinstance(tool_groups, list):
        tool_groups = []
    new_groups: List[Any] = []
    found = False
    for item in tool_groups:
        if isinstance(item, dict) and group_name in item:
            cfg = item[group_name]
            if not isinstance(cfg, dict):
                cfg = {}
            cfg = dict(cfg)
            cfg["dont_use"] = cleaned
            cfg.setdefault("use", [])
            new_item = dict(item)
            new_item[group_name] = cfg
            new_groups.append(new_item)
            found = True
        else:
            new_groups.append(item)
    if not found:
        new_groups.append({group_name: {"use": [], "dont_use": cleaned}})
    set_config("tool_groups", new_groups)
    # 持久化到配置文件
    config_path = _resolve_tool_config_file()
    ok = _write_config_updates(config_path, {"tool_groups": new_groups})
    return {
        "success": ok,
        "tool_group": group_name,
        "dont_use": cleaned,
        "error": "" if ok else f"写入配置文件失败: {config_path}",
    }
