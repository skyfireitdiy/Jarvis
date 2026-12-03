# -*- coding: utf-8 -*-
"""
image-preview 插件私有功能层（运行于 gateway，供前端 function-call 代理调用）。
本模块演示 context_menu_items / file_link_handlers / file_link_menu_items
扩展点用于**二进制文件**的场景：目录树右键图片、点击会话消息中的图片路径、
右键菜单选择「图片预览」时，前端经 POST /api/plugins/{node_id}/function-call
调用本模块的 preview_image 函数。

与 md-preview（返回 Markdown 文本，前端用会话渲染管线渲染）不同，图片是二进制，
不适合塞进 function-call 的 JSON 响应。因此本函数只做**路径校验 + 元信息返回**，
返回 data.kind = "image"；前端识别 kind 后打开图片预览弹窗，图片字节由前端经
节点接口 POST /api/node/{node}/file-content-base64 读取（权限 file:read）。

安全边界：
  - 只允许读取图片后缀的文件（避免任意文件读取）；
  - 只允许读取绝对路径（拒绝相对路径/空路径）；
  - 仅 PUBLIC_FUNCTIONS 白名单内的函数可被 gateway 前端代理调用。
"""
import mimetypes
import os
from pathlib import Path

# 允许的图片后缀（小写）
_ALLOWED_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".bmp",
    ".ico",
    ".avif",
)

# 预览数据类别：前端据此选择「图片预览弹窗」而非 Markdown 预览弹窗
_KIND_IMAGE = "image"


def _is_safe_image_path(path):
    """校验路径是否为可预览的图片文件绝对路径。

    规则：非空、绝对路径、后缀在白名单内、文件存在且为普通文件。
    """
    if not path or not isinstance(path, str):
        return False
    path = path.strip()
    if not path:
        return False
    # 只允许绝对路径
    if not os.path.isabs(path):
        return False
    # 只允许图片后缀
    if not path.lower().endswith(_ALLOWED_SUFFIXES):
        return False
    p = Path(path)
    if not p.is_file():
        return False
    return True


def preview_image(path: str = "", **_kwargs):
    """校验图片路径并返回元信息（图片字节由前端经 file-content-base64 读取）。

    参数（由前端 runPluginFileTreeContextAction / callFileLinkHandler /
    runFileLinkContextPluginItem 传入）：
        path: 目标图片文件绝对路径

    返回：{ success, data: { kind, path, title, mime, size } }
    """
    if not _is_safe_image_path(path):
        return {
            "success": False,
            "error": {
                "code": "INVALID_PATH",
                "message": "仅支持预览 .png/.jpg/.jpeg/.gif/.webp/.svg/.bmp/.ico/.avif 图片文件",
            },
        }
    file_path = Path(str(path).strip())
    try:
        size = file_path.stat().st_size
    except Exception as e:
        return {
            "success": False,
            "error": {
                "code": "STAT_FAILED",
                "message": f"读取文件信息失败: {e}",
            },
        }
    mime, _ = mimetypes.guess_type(str(file_path))
    return {
        "success": True,
        "data": {
            "kind": _KIND_IMAGE,
            "path": str(file_path),
            "title": file_path.name,
            "mime": mime or "application/octet-stream",
            "size": size,
        },
    }


# 可被 gateway 前端代理调用的白名单（function-call 端点只允许这些函数）
PUBLIC_FUNCTIONS = [
    "preview_image",
]
