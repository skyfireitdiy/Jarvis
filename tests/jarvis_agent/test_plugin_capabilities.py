# -*- coding: utf-8 -*-
"""_build_plugin_capabilities 插件能力清单构建测试。

覆盖：
- 既有字段（rules/tools/agents/orchestration/frontend/replace_map/custom）不受影响
- Issue #257：mcp 扩展点声明的 MCP 服务应纳入能力清单（type=mcp）
"""

from jarvis.jarvis_agent.utils import _build_plugin_capabilities


def _build(config):
    """调用被测函数，返回 capabilities 列表。"""
    return _build_plugin_capabilities(config)


def test_empty_config_returns_empty_list():
    """空配置返回空能力清单。"""
    assert _build({}) == []


def test_mcp_append_mcp_capability():
    """插件声明 mcp 时，能力清单包含 type=mcp 的能力项。"""
    caps = _build(
        {
            "mcp": [
                {
                    "type": "stdio",
                    "name": "filesystem",
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-filesystem"],
                }
            ]
        }
    )
    mcp_caps = [c for c in caps if c["type"] == "mcp"]
    assert len(mcp_caps) == 1
    assert mcp_caps[0]["name"] == "MCP：filesystem"
    assert "stdio" in mcp_caps[0]["description"]


def test_mcp_multiple_and_description():
    """多个 MCP server 各自生成能力项，description 透传插件声明。"""
    caps = _build(
        {
            "mcp": [
                {
                    "type": "sse",
                    "name": "mcp-a",
                    "base_url": "http://a",
                    "description": "服务 A",
                },
                {"type": "streamable", "name": "mcp-b", "base_url": "http://b"},
            ]
        }
    )
    mcp_caps = [c for c in caps if c["type"] == "mcp"]
    assert [c["name"] for c in mcp_caps] == ["MCP：mcp-a", "MCP：mcp-b"]
    assert "服务 A" in mcp_caps[0]["description"]
    assert "streamable" in mcp_caps[1]["description"]


def test_mcp_disabled_skipped():
    """enable=false 的 MCP server 不进入能力清单。"""
    caps = _build(
        {
            "mcp": [
                {"type": "stdio", "name": "enabled", "command": "cmd"},
                {
                    "type": "stdio",
                    "name": "disabled",
                    "command": "cmd",
                    "enable": False,
                },
            ]
        }
    )
    mcp_caps = [c for c in caps if c["type"] == "mcp"]
    assert [c["name"] for c in mcp_caps] == ["MCP：enabled"]


def test_mcp_missing_name_skipped():
    """缺少 name 的 MCP server 项被跳过，不崩溃。"""
    caps = _build({"mcp": [{"type": "stdio", "command": "cmd"}, "not-a-dict"]})
    assert all(c["type"] != "mcp" for c in caps)


def test_existing_fields_still_work():
    """既有能力字段（rules/tools/frontend/replace_map/custom）不受影响。"""
    caps = _build(
        {
            "rules_load_dirs": ["rules"],
            "tool_load_dirs": ["tools"],
            "frontend": {"sidebar_views": [{"id": "s1"}]},
            "replace_map": {"greet": {"description": "打招呼"}},
            "capabilities": [{"name": "事件钩子", "description": "监听事件"}],
            "mcp": [{"type": "stdio", "name": "mcp-x", "command": "cmd"}],
        }
    )
    types = [c["type"] for c in caps]
    assert "rules" in types
    assert "tools" in types
    assert "frontend" in types
    assert "replace_map" in types
    assert "custom" in types
    assert "mcp" in types
    # mcp 能力项存在
    mcp_caps = [c for c in caps if c["type"] == "mcp"]
    assert mcp_caps[0]["name"] == "MCP：mcp-x"


def test_lsp_append_lsp_capability():
    """插件声明 lsp.languages 时，能力清单包含 type=lsp 的能力项。"""
    caps = _build(
        {
            "lsp": {
                "languages": {
                    "python": {
                        "command": "pyright-langserver",
                        "args": ["--stdio"],
                        "file_extensions": [".py"],
                    }
                }
            }
        }
    )
    lsp_caps = [c for c in caps if c["type"] == "lsp"]
    assert len(lsp_caps) == 1
    assert lsp_caps[0]["name"] == "LSP：python"
    assert "pyright-langserver" in lsp_caps[0]["description"]
    # 安全提示：command 会执行外部程序
    assert "外部程序" in lsp_caps[0]["description"]


def test_lsp_multiple_languages_and_description():
    """多个语言各自生成能力项，description 透传插件声明。"""
    caps = _build(
        {
            "lsp": {
                "languages": {
                    "python": {
                        "command": "pyright-langserver",
                        "description": "Python 语言服务",
                    },
                    "rust": {"command": "rust-analyzer"},
                }
            }
        }
    )
    lsp_caps = [c for c in caps if c["type"] == "lsp"]
    assert [c["name"] for c in lsp_caps] == ["LSP：python", "LSP：rust"]
    assert "Python 语言服务" in lsp_caps[0]["description"]


def test_lsp_disabled_skipped():
    """enable=false 的语言服务不进入能力清单。"""
    caps = _build(
        {
            "lsp": {
                "languages": {
                    "python": {"command": "pyright-langserver"},
                    "rust": {"command": "rust-analyzer", "enable": False},
                }
            }
        }
    )
    lsp_caps = [c for c in caps if c["type"] == "lsp"]
    assert [c["name"] for c in lsp_caps] == ["LSP：python"]


def test_lsp_missing_command_still_shown():
    """缺少 command 的语言项仍展示（含安全提示），不崩溃。"""
    caps = _build({"lsp": {"languages": {"python": {"description": "无命令"}}}})
    lsp_caps = [c for c in caps if c["type"] == "lsp"]
    assert len(lsp_caps) == 1
    assert "无命令" in lsp_caps[0]["description"]
    assert "外部程序" in lsp_caps[0]["description"]


def test_frontend_context_menu_items_capability():
    """context_menu_items 扩展点生成具体右键菜单能力项。"""
    caps = _build(
        {
            "frontend": {
                "context_menu_items": [
                    {"id": "preview", "title": "Markdown 预览", "display": "preview"},
                    {"id": "export", "title": "导出"},
                ]
            }
        }
    )
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert len(frontend_caps) == 2
    assert frontend_caps[0]["name"] == "右键菜单：Markdown 预览"
    assert "预览弹窗" in frontend_caps[0]["description"]
    # display: preview 的文案不绑定具体格式（Markdown / 图片 / PDF 共用同一弹窗分发）
    assert "Markdown / 图片 / PDF" in frontend_caps[0]["description"]
    assert frontend_caps[1]["name"] == "右键菜单：导出"
    assert "回调" in frontend_caps[1]["description"]


def test_frontend_file_link_handlers_capability():
    """file_link_handlers 扩展点生成具体文件链接处理器能力项。"""
    caps = _build(
        {
            "frontend": {
                "file_link_handlers": [
                    {
                        "id": "preview-file-link",
                        "title": "Markdown 预览",
                        "callback": "preview_markdown",
                        "match": {"ext": [".md", ".markdown"]},
                        "display": "preview",
                    },
                    {"id": "open-any", "title": "通用打开"},
                ]
            }
        }
    )
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert len(frontend_caps) == 2
    assert frontend_caps[0]["name"] == "文件链接：Markdown 预览"
    assert "预览弹窗" in frontend_caps[0]["description"]
    assert ".md/.markdown" in frontend_caps[0]["description"]
    assert frontend_caps[1]["name"] == "文件链接：通用打开"
    assert "回调" in frontend_caps[1]["description"]
    assert "任意文件" in frontend_caps[1]["description"]


def test_frontend_file_link_handlers_missing_id_skipped():
    """file_link_handlers 缺少 id 或非 dict 的项被跳过。"""
    caps = _build(
        {
            "frontend": {
                "file_link_handlers": [
                    {"title": "无 id"},
                    "not-a-dict",
                    {"id": "ok", "title": "正常"},
                ]
            }
        }
    )
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert [c["name"] for c in frontend_caps] == ["文件链接：正常"]


def test_frontend_file_link_menu_items_capability():
    """file_link_menu_items 扩展点生成文件路径右键菜单能力项。"""
    caps = _build(
        {
            "frontend": {
                "file_link_menu_items": [
                    {
                        "id": "preview-on-right-click",
                        "title": "Markdown 预览",
                        "callback": "preview_markdown",
                        "match": {"ext": [".md", ".markdown"]},
                        "display": "preview",
                    },
                    {"id": "explain-file", "title": "解释此文件"},
                ]
            }
        }
    )
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert len(frontend_caps) == 2
    assert frontend_caps[0]["name"] == "路径右键菜单：Markdown 预览"
    assert "预览弹窗" in frontend_caps[0]["description"]
    assert ".md/.markdown" in frontend_caps[0]["description"]
    assert frontend_caps[1]["name"] == "路径右键菜单：解释此文件"
    assert "回调" in frontend_caps[1]["description"]
    assert "任意文件" in frontend_caps[1]["description"]


def test_frontend_file_link_menu_items_missing_id_skipped():
    """file_link_menu_items 缺少 id 或非 dict 的项被跳过。"""
    caps = _build(
        {
            "frontend": {
                "file_link_menu_items": [
                    {"title": "无 id"},
                    "not-a-dict",
                    {"id": "ok", "title": "正常"},
                ]
            }
        }
    )
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert [c["name"] for c in frontend_caps] == ["路径右键菜单：正常"]


def test_frontend_pane_views_counts_as_extension():
    """仅声明 pane_views 的插件也计入前端扩展能力。"""
    caps = _build({"frontend": {"pane_views": [{"id": "p1"}]}})
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert len(frontend_caps) == 1
    assert "前端扩展" in frontend_caps[0]["name"]
    assert "pane_views" in frontend_caps[0]["description"]


def test_frontend_context_menu_items_missing_id_skipped():
    """context_menu_items 缺少 id 或非 dict 的项被跳过。"""
    caps = _build(
        {
            "frontend": {
                "context_menu_items": [
                    {"title": "无 id"},
                    "not-a-dict",
                    {"id": "ok", "title": "正常"},
                ]
            }
        }
    )
    frontend_caps = [c for c in caps if c["type"] == "frontend"]
    assert [c["name"] for c in frontend_caps] == ["右键菜单：正常"]
