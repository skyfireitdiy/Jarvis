"""文件编辑工具公共逻辑：编码检测、备份回滚、引号归一化匹配、diff 预览等。

本模块仅提供可复用的函数，不定义工具类（避免被工具注册表误加载）。
"""

import os
import shutil
import sys
from typing import List
from typing import Optional
from typing import Tuple

from jarvis.jarvis_utils.config import (
    detect_file_encoding,
    get_default_encoding,
    read_text_file,
    save_exception,
)


def get_preferred_encodings() -> List[str]:
    """获取工具级优先编码顺序。Windows 优先 gbk，其他平台优先 utf-8。"""
    if sys.platform == "win32":
        return ["gbk", "utf-8"]
    return ["utf-8", "gbk"]


def _read_preserving_newlines(file_path: str, encoding: str) -> str:
    """以 newline="" 读取，保留文件原始换行符（不做 \\r\\n -> \\n 转换）。"""
    with open(file_path, "r", encoding=encoding, errors="strict", newline="") as f:
        return f.read()


def read_text_with_preferred_encoding(
    file_path: str,
) -> Tuple[str, Optional[str]]:
    """使用 detect_file_encoding 直接识别编码并读取文本文件。

    读取时保留原始换行符（CRLF 文件读出来仍是 CRLF），避免编辑工具
    把整个文件的换行风格悄悄改成 LF。
    """
    detected_encoding = detect_file_encoding(file_path)
    if detected_encoding:
        try:
            content = _read_preserving_newlines(file_path, detected_encoding)
            return content, detected_encoding
        except (UnicodeDecodeError, LookupError):
            pass

    # 回退到默认读取方式
    content = read_text_file(file_path)
    return content, detected_encoding


def read_file_with_backup(
    file_path: str,
) -> Tuple[str, Optional[str], Optional[str]]:
    """读取文件并创建备份

    Args:
        file_path: 文件路径

    Returns:
        (文件内容, 备份文件路径或None, 检测到的编码或None)
    """
    abs_path = os.path.abspath(file_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)

    file_content = ""
    backup_path = None
    detected_encoding = None
    if os.path.exists(abs_path):
        file_content, detected_encoding = read_text_with_preferred_encoding(abs_path)
        # 创建备份文件
        backup_path = abs_path + ".bak"
        try:
            shutil.copy2(abs_path, backup_path)
        except Exception:
            # 备份失败不影响主流程
            backup_path = None

    return file_content, backup_path, detected_encoding


def write_file_with_rollback(
    abs_path: str,
    content: str,
    backup_path: Optional[str],
    encoding: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """写入文件，失败时回滚

    Args:
        abs_path: 文件绝对路径
        content: 要写入的内容
        backup_path: 备份文件路径或None
        encoding: 指定编码，若为None则自动检测

    Returns:
        (是否成功, 错误信息或None)
    """
    enc = encoding or get_default_encoding()
    try:
        # newline="" 保证写入时不对内容中的 \\n 做平台换行转换，
        # 换行风格完全由 content 自身决定（保留原文件的 CRLF/LF）。
        with open(abs_path, "w", encoding=enc, errors="replace", newline="") as f:
            f.write(content)
        return (True, None)
    except Exception as write_error:
        # 写入失败，尝试回滚
        if backup_path and os.path.exists(backup_path):
            try:
                shutil.copy2(backup_path, abs_path)
                os.remove(backup_path)
            except Exception as e:
                save_exception(
                    e,
                    module="jarvis_tools.edit_file",
                    function="write_file_with_rollback",
                )
                pass
        error_msg = f"文件写入失败: {str(write_error)}"
        return (False, error_msg)


def normalize_line_endings(text: str) -> str:
    """统一换行符，便于进行保守的等价匹配。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def normalize_quotes(text: str) -> str:
    """归一化常见引号风格，便于在文件中定位实际匹配文本。"""
    return text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")


def _normalize_with_map(text: str) -> Tuple[str, List[int]]:
    """归一化换行与引号，并返回「归一化后每个字符 -> 原文下标」的映射。

    归一化只做等长或缩短的替换（``\r\n`` -> ``\n``，弯引号 -> 直引号），
    因此不能直接用归一化后的下标去截取原文；这里显式记录映射，
    保证定位到归一化文本后能精确回推原文区间。
    """
    chars: List[str] = []
    index_map: List[int] = []
    length = len(text)
    i = 0
    while i < length:
        char = text[i]
        if char == "\r":
            if i + 1 < length and text[i + 1] == "\n":
                # \r\n 归一化为单个 \n，映射到 \r 的原文下标
                chars.append("\n")
                index_map.append(i)
                i += 2
                continue
            chars.append("\n")
            index_map.append(i)
            i += 1
            continue
        if char in ("“", "”"):
            chars.append('"')
            index_map.append(i)
            i += 1
            continue
        if char in ("‘", "’"):
            chars.append("'")
            index_map.append(i)
            i += 1
            continue
        chars.append(char)
        index_map.append(i)
        i += 1
    return "".join(chars), index_map


def find_actual_search_text(
    content: str, search_text: str
) -> Optional[Tuple[str, int, int]]:
    """查找文件中的实际匹配文本，返回 ``(实际文本, 起始下标, 结束下标)``。

    先尝试精确匹配；若失败，再基于换行和引号归一化定位，并用归一化映射
    回推原文区间（避免 CRLF / 弯引号导致的长度错位）。未找到返回 None。
    """
    if not search_text:
        return (search_text, 0, 0)

    exact_index = content.find(search_text)
    if exact_index != -1:
        return (search_text, exact_index, exact_index + len(search_text))

    normalized_content, index_map = _normalize_with_map(content)
    normalized_search, _ = _normalize_with_map(search_text)
    # 归一化后若 search 以 \n 结尾，说明它覆盖到了某个换行符；原文若是 CRLF，
    # 该换行在原文中占 2 个字符，结束下标需覆盖整个 \r\n，否则会残留孤立的 \r。
    trailing_newline = normalized_search.endswith("\n")
    if trailing_newline:
        normalized_search = normalized_search[:-1]
    if not normalized_search:
        return None
    search_index = normalized_content.find(normalized_search)
    if search_index == -1:
        return None
    start = index_map[search_index]
    end = index_map[search_index + len(normalized_search) - 1] + 1
    if trailing_newline:
        if content[end : end + 2] == "\r\n":
            end += 2
        elif content[end : end + 1] in ("\n", "\r"):
            end += 1
        else:
            return None
    return (content[start:end], start, end)


def is_file_in_workspace_subdir(file_path: str) -> bool:
    """检查文件是否在当前工作目录的子级目录下

    Args:
        file_path: 文件路径（可以是绝对路径或相对路径）

    Returns:
        True 如果文件在当前工作目录的子级目录下，False 否则
    """
    try:
        abs_file_path = os.path.abspath(file_path)
        abs_workspace_path = os.path.abspath(os.getcwd())

        # 检查文件路径是否以工作目录路径开头
        # 使用 os.path.commonpath 来正确处理路径
        try:
            common_path = os.path.commonpath([abs_file_path, abs_workspace_path])
            # 如果公共路径等于工作目录路径，说明文件在工作目录或其子目录下
            return os.path.abspath(common_path) == abs_workspace_path
        except ValueError:
            # 如果路径不在同一驱动器上（Windows），commonpath 会抛出 ValueError
            return False
    except Exception:
        # 如果出现任何异常，默认返回 False
        return False


def generate_diff_preview(
    original_content: str,
    modified_content: str,
    file_path: str,
) -> str:
    """生成修改后的预览diff

    Args:
        original_content: 原始文件内容
        modified_content: 修改后的文件内容
        file_path: 文件路径

    Returns:
        预览diff字符串
    """
    import difflib

    # 生成统一的diff格式
    original_lines = original_content.splitlines(keepends=True)
    modified_lines = modified_content.splitlines(keepends=True)

    # 使用difflib生成统一的diff
    diff = list(
        difflib.unified_diff(
            original_lines,
            modified_lines,
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
            lineterm="",
        )
    )

    diff_preview = "".join(diff)
    return diff_preview
