# -*- coding: utf-8 -*-
"""插件管理 HTTP API 集成测试（master 本地节点）。"""

import json
import os
from pathlib import Path

# 必须在导入 jarvis 模块之前设置环境变量，避免触发交互式配置
os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, patch

from jarvis.jarvis_web_gateway.app import create_app

TEST_AUTH_TOKEN = "test-token-for-unit-tests"
os.environ["JARVIS_AUTH_TOKEN"] = TEST_AUTH_TOKEN


@pytest.fixture()
def isolated_data_dir(tmp_path, monkeypatch):
    """把 JARVIS_DATA_DIR 指向临时目录，隔离插件安装副作用。"""
    data_dir = tmp_path / "jarvis-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))
    return data_dir


@pytest.fixture()
def client(isolated_data_dir):
    app = create_app()
    return TestClient(app)


def _auth_headers(token: str = TEST_AUTH_TOKEN):
    return {"Authorization": f"Bearer {token}"}


def _make_plugin(plugin_dir: Path, name: str, version: str = "1.0.0") -> Path:
    """构造一个最小插件目录（含 config.yaml + 前端资源），返回目录路径。"""
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "config.yaml").write_text(
        json.dumps(
            {
                "name": name,
                "version": version,
                "description": "test plugin",
                "frontend": {
                    "admin_tabs": [
                        {
                            "id": "my-tab",
                            "label": "My Tab",
                            "entry": "admin.js",
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    (plugin_dir / "admin.js").write_text(
        "window.__pluginTest__ = true;", encoding="utf-8"
    )
    return plugin_dir


def _make_git_plugin_repo(plugin_dir: Path, name: str, version: str = "1.0.0") -> Path:
    """创建一个本地 git 仓库插件源，返回仓库目录路径（用于 git 安装）。"""
    import subprocess

    _make_plugin(plugin_dir, name, version)

    def _git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=str(plugin_dir),
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )

    _git("init", "-q")
    _git("checkout", "-q", "-b", "main")
    _git("add", "-A")
    _git("commit", "-q", "-m", "init")
    return plugin_dir


def test_list_plugins_empty(client):
    """无外部插件时 list 只返回内置插件（builtin 均为 True）。

    内置插件可能为 0（如 gh 已迁移为外部插件后），因此不假设数量下限，
    只校验返回的插件均为内置。
    """
    resp = client.get("/api/plugins", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    plugins = body["data"]["plugins"]
    assert all(p["builtin"] is True for p in plugins)


def test_list_plugins_with_installed(client, isolated_data_dir):
    """已安装插件时 list 返回结构化信息（含内置插件）。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "my-plugin", "my-plugin", "2.1.0")

    resp = client.get("/api/plugins", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    plugins = {p["name"]: p for p in body["data"]["plugins"]}
    assert plugins["my-plugin"]["name"] == "my-plugin"
    assert plugins["my-plugin"]["version"] == "2.1.0"
    assert plugins["my-plugin"]["installed"] is True
    assert plugins["my-plugin"]["builtin"] is False
    assert plugins["my-plugin"]["frontend"]["admin_tabs"][0]["id"] == "my-tab"


def test_list_plugins_node_id_query(client, isolated_data_dir):
    """list 支持 node_id 查询参数（master 本地节点）。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "p1", "p1")

    resp = client.get("/api/plugins?node_id=master", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["node_id"] == "master"
    names = {p["name"] for p in body["data"]["plugins"]}
    assert "p1" in names


def test_install_plugin(client, isolated_data_dir):
    """install 从 git 仓库安装插件。"""
    source = _make_git_plugin_repo(
        Path(isolated_data_dir) / "src-plugin", "installed-plugin", "1.0.0"
    )
    source_url = f"file://{source}"

    resp = client.post(
        "/api/plugins/install",
        json={"node_id": "master", "source": source_url},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True

    installed = Path(isolated_data_dir) / "plugins" / "installed-plugin"
    assert installed.exists()
    assert (installed / "config.yaml").exists()
    assert (installed / ".git").exists()


def test_install_plugin_from_local_directory(client, isolated_data_dir):
    """install 从本地目录安装插件（软链接，Issue #213）。"""
    source = _make_plugin(
        Path(isolated_data_dir) / "local-src", "local-installed", "1.0.0"
    )

    resp = client.post(
        "/api/plugins/install",
        json={"node_id": "master", "source": str(source)},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True

    installed = Path(isolated_data_dir) / "plugins" / "local-installed"
    assert installed.exists()
    assert installed.is_symlink()
    assert (installed / "config.yaml").exists()


def test_install_plugin_from_zip(client, isolated_data_dir):
    """install 从压缩文件安装插件（解压复制，Issue #213）。"""
    import zipfile

    source = _make_plugin(
        Path(isolated_data_dir) / "zip-src", "zip-installed", "1.0.0"
    )
    zip_file = Path(isolated_data_dir) / "plugin.zip"
    with zipfile.ZipFile(zip_file, "w") as zf:
        zf.write(source / "config.yaml", "config.yaml")
        zf.write(source / "admin.js", "admin.js")

    resp = client.post(
        "/api/plugins/install",
        json={"node_id": "master", "source": str(zip_file)},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True

    installed = Path(isolated_data_dir) / "plugins" / "zip-installed"
    assert installed.exists()
    assert not installed.is_symlink()
    assert (installed / "config.yaml").exists()


def test_install_plugin_missing_source(client):
    """install 缺少 source 时返回 INVALID_REQUEST。"""
    resp = client.post(
        "/api/plugins/install",
        json={"node_id": "master", "source": ""},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "INVALID_REQUEST"


def test_uninstall_plugin(client, isolated_data_dir):
    """uninstall 卸载已安装插件。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "to-remove", "to-remove")

    resp = client.post(
        "/api/plugins/to-remove/uninstall",
        json={"node_id": "master"},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert not (plugins_dir / "to-remove").exists()


def test_uninstall_nonexistent_plugin(client):
    """卸载不存在的插件返回失败。"""
    resp = client.post(
        "/api/plugins/nope/uninstall",
        json={"node_id": "master"},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False


def test_serve_plugin_frontend(client, isolated_data_dir):
    """serve_frontend 读取插件前端资源。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "fe-plugin", "fe-plugin")

    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/admin.js",
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["content"] == "window.__pluginTest__ = true;"
    assert body["data"]["content_type"] == "application/javascript"


def test_serve_plugin_frontend_not_found(client, isolated_data_dir):
    """serve_frontend 请求不存在的文件返回失败。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "fe-plugin", "fe-plugin")

    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/missing.js",
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False


def test_permission_denied_for_non_admin(client, isolated_data_dir):
    """非 admin 用户访问插件管理 API 被拒绝。"""
    resp = client.get("/api/plugins", headers=_auth_headers("wrong-token"))
    assert resp.status_code == 401


def _make_builtin_plugin(plugin_dir: Path, name: str) -> None:
    """构造一个内置插件目录（config.yaml 含 builtin: true + capabilities）。"""
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "config.yaml").write_text(
        json.dumps(
            {
                "name": name,
                "version": "1.0.0",
                "description": "builtin plugin",
                "builtin": True,
                "rules_load_dirs": ["{{plugin_dir}}/rules"],
                "capabilities": [
                    {"name": "事件钩子 on_task_start", "description": "任务开始触发"},
                    {"name": "@mycmd", "description": "内置命令"},
                ],
            }
        ),
        encoding="utf-8",
    )


def test_list_plugins_builtin_flag(client, isolated_data_dir):
    """list 返回 builtin 标记与 capabilities 能力清单。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "normal", "normal")
    _make_builtin_plugin(plugins_dir / "builtin-p", "builtin-p")

    resp = client.get("/api/plugins", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    plugins = {p["name"]: p for p in body["data"]["plugins"]}

    assert plugins["normal"]["builtin"] is False
    assert plugins["builtin-p"]["builtin"] is True
    caps = plugins["builtin-p"]["capabilities"]
    assert any(c["type"] == "rules" for c in caps)
    assert any(c["type"] == "custom" and c["name"] == "@mycmd" for c in caps)


def test_uninstall_builtin_plugin_rejected(client, isolated_data_dir):
    """卸载内置插件被拒绝，目录保留。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_builtin_plugin(plugins_dir / "builtin-p", "builtin-p")

    resp = client.post(
        "/api/plugins/builtin-p/uninstall",
        json={"node_id": "master"},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert (plugins_dir / "builtin-p").exists()


def test_upgrade_builtin_plugin_rejected(client, isolated_data_dir):
    """升级内置插件被拒绝。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_builtin_plugin(plugins_dir / "builtin-p", "builtin-p")

    resp = client.post(
        "/api/plugins/builtin-p/upgrade",
        json={"node_id": "master"},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert (plugins_dir / "builtin-p").exists()


def _make_plugin_with_api(plugin_dir: Path, name: str) -> None:
    """构造一个含 plugin/api.py 私有功能层的插件。"""
    _make_plugin(plugin_dir, name)
    api_dir = plugin_dir / "plugin"
    api_dir.mkdir(parents=True, exist_ok=True)
    (api_dir / "api.py").write_text(
        """def hello(name="world"):
    return {"success": True, "message": f"hello {name}"}

def secret():
    return {"success": True, "message": "secret"}

PUBLIC_FUNCTIONS = ["hello"]
""",
        encoding="utf-8",
    )


def test_list_plugin_functions(client, isolated_data_dir):
    """列出插件私有功能（PUBLIC_FUNCTIONS 白名单）。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin_with_api(plugins_dir / "fn-plugin", "fn-plugin")

    resp = client.get("/api/plugins/master/functions", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    plugins = body["data"]["plugins"]
    fn_plugin = next((p for p in plugins if p["plugin"] == "fn-plugin"), None)
    assert fn_plugin is not None
    assert "hello" in fn_plugin["functions"]
    assert "secret" not in fn_plugin["functions"]


def test_call_plugin_function(client, isolated_data_dir):
    """调用插件私有功能（白名单内）。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin_with_api(plugins_dir / "fn-plugin", "fn-plugin")

    resp = client.post(
        "/api/plugins/master/function-call",
        json={
            "plugin": "fn-plugin",
            "function": "hello",
            "arguments": {"name": "jarvis"},
        },
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["result"]["success"] is True
    assert body["result"]["message"] == "hello jarvis"


def test_call_plugin_function_not_in_whitelist(client, isolated_data_dir):
    """调用不在白名单内的函数被拒绝。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin_with_api(plugins_dir / "fn-plugin", "fn-plugin")

    resp = client.post(
        "/api/plugins/master/function-call",
        json={
            "plugin": "fn-plugin",
            "function": "secret",
            "arguments": {},
        },
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "FUNCTION_NOT_ALLOWED"


def test_call_plugin_function_via_node_proxy(client, isolated_data_dir):
    """经节点 HTTP 代理路径调用插件私有功能（前端实际使用的 URL）。

    回归背景：前端 buildNodeHttpUrl 生成
    /api/node/{node_id}/plugins/{node_id}/function-call，该请求落到通配节点代理后
    曾被插件管理分发当成未知管理动作返回 INVALID_ACTION（HTTP 400），
    导致会话消息里点击 .md 文件链接无法预览。
    """
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin_with_api(plugins_dir / "fn-plugin", "fn-plugin")
    resp = client.post(
        "/api/node/master/plugins/master/function-call",
        json={
            "plugin": "fn-plugin",
            "function": "hello",
            "arguments": {"name": "proxy"},
        },
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["result"]["message"] == "hello proxy"


def test_call_plugin_function_via_node_proxy_not_in_whitelist(
    client, isolated_data_dir
):
    """节点代理路径同样受 PUBLIC_FUNCTIONS 白名单约束，且业务失败仍返回 200。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin_with_api(plugins_dir / "fn-plugin", "fn-plugin")
    resp = client.post(
        "/api/node/master/plugins/master/function-call",
        json={"plugin": "fn-plugin", "function": "secret", "arguments": {}},
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "FUNCTION_NOT_ALLOWED"


def test_call_plugin_function_passes_user_info(client, isolated_data_dir):
    """插件函数声明了 user_info 参数时，调用者认证信息被注入（用于 owner 归属）。"""
    from jarvis.jarvis_web_gateway.jwt_utils import generate_jwt_token

    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin_with_api(plugins_dir / "fn-plugin", "fn-plugin")
    api_file = plugins_dir / "fn-plugin" / "plugin" / "api.py"
    api_file.write_text(
        """def whoami(user_info=None):
    return {"success": True, "user_id": (user_info or {}).get("user_id")}
PUBLIC_FUNCTIONS = ["whoami"]
""",
        encoding="utf-8",
    )
    token = generate_jwt_token("alice", "alice", False)
    resp = client.post(
        "/api/plugins/master/function-call",
        json={"plugin": "fn-plugin", "function": "whoami", "arguments": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["result"]["user_id"] == "alice"
    resp = client.post(
        "/api/node/master/plugins/master/function-call",
        json={"plugin": "fn-plugin", "function": "whoami", "arguments": {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["result"]["user_id"] == "alice"


def test_call_plugin_function_plugin_not_found(client, isolated_data_dir):
    resp = client.post(
        "/api/plugins/master/function-call",
        json={
            "plugin": "no-such-plugin",
            "function": "hello",
            "arguments": {},
        },
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "FUNCTION_API_NOT_FOUND"


def test_list_market_plugins_api(client, monkeypatch):
    """市场浏览 API 返回解析后的市场插件列表。"""
    import jarvis.jarvis_agent.utils as agent_utils

    fake_plugins = [
        {
            "id": "market-p",
            "name": "市场插件",
            "description": "来自市场的插件",
            "repo": "https://github.com/owner/market-p",
            "branch": "main",
            "author": "作者甲",
            "license": "MIT",
            "logo": "",
            "categories": ["工具"],
            "market_repo": "https://github.com/skyfireitdiy/plugin-market",
        }
    ]
    monkeypatch.setattr(agent_utils, "list_market_plugins", lambda: fake_plugins)

    resp = client.get("/api/plugins/market", headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    plugins = body["data"]["plugins"]
    assert len(plugins) == 1
    assert plugins[0]["id"] == "market-p"
    assert plugins[0]["name"] == "市场插件"
    assert plugins[0]["repo"] == "https://github.com/owner/market-p"
    assert plugins[0]["branch"] == "main"


def test_list_market_plugins_api_pagination_and_filters(client, monkeypatch):
    """市场浏览 API 支持分页与搜索过滤参数（Issue #247）。"""
    import jarvis.jarvis_agent.utils as agent_utils

    fake_plugins = [
        {
            "id": f"p{i}",
            "name": f"插件{i}",
            "description": f"第{i}个插件",
            "repo": f"https://github.com/owner/p{i}",
            "branch": "main",
            "author": "作者甲" if i % 2 == 0 else "作者乙",
            "license": "MIT",
            "logo": "",
            "categories": ["工具"] if i % 2 == 0 else ["集成"],
            "market_repo": "https://github.com/skyfireitdiy/plugin-market",
        }
        for i in range(5)
    ]
    monkeypatch.setattr(agent_utils, "list_market_plugins", lambda: fake_plugins)

    # 默认返回全部（无分页参数时 page_size=20 一页装下）
    resp = client.get("/api/plugins/market", headers=_auth_headers())
    body = resp.json()
    assert body["success"] is True
    data = body["data"]
    assert data["total"] == 5
    assert len(data["plugins"]) == 5
    assert data["page"] == 1
    assert data["page_size"] == 20
    assert data["total_pages"] == 1
    assert data["filters"]["categories"] == ["工具", "集成"]

    # 分页：page_size=2 取第一页
    resp = client.get(
        "/api/plugins/market?page=1&page_size=2", headers=_auth_headers()
    )
    data = resp.json()["data"]
    assert data["total"] == 5
    assert data["total_pages"] == 3
    assert [p["id"] for p in data["plugins"]] == ["p0", "p1"]

    # 分页第二页
    resp = client.get(
        "/api/plugins/market?page=2&page_size=2", headers=_auth_headers()
    )
    data = resp.json()["data"]
    assert [p["id"] for p in data["plugins"]] == ["p2", "p3"]

    # 搜索关键字（匹配 name/description/author）
    resp = client.get(
        "/api/plugins/market?keyword=作者乙", headers=_auth_headers()
    )
    data = resp.json()["data"]
    assert data["total"] == 2
    assert {p["id"] for p in data["plugins"]} == {"p1", "p3"}

    # 按分类过滤
    resp = client.get(
        "/api/plugins/market?category=工具", headers=_auth_headers()
    )
    data = resp.json()["data"]
    assert data["total"] == 3
    assert {p["id"] for p in data["plugins"]} == {"p0", "p2", "p4"}

    # 按来源市场仓库过滤（不匹配返回空）
    resp = client.get(
        "/api/plugins/market?market_repo=https://github.com/other/market",
        headers=_auth_headers(),
    )
    data = resp.json()["data"]
    assert data["total"] == 0
    assert data["plugins"] == []

    # 按已安装过滤：installed_names + installed=true（installed_names 传插件 id）
    resp = client.get(
        "/api/plugins/market?installed=true&installed_names=p0,p2",
        headers=_auth_headers(),
    )
    data = resp.json()["data"]
    assert data["total"] == 2
    assert {p["id"] for p in data["plugins"]} == {"p0", "p2"}

    # 非法分页参数回退默认
    resp = client.get(
        "/api/plugins/market?page=abc&page_size=xyz", headers=_auth_headers()
    )
    data = resp.json()["data"]
    assert data["page"] == 1
    assert data["page_size"] == 20


# ---------------------------------------------------------------------------
# admin:plugins 权限路径（admin 放行 / 非 admin 拒绝）
# ---------------------------------------------------------------------------
def _make_plugin_client(data_dir, setup=None):
    """先创建用户/权限，再 create_app，返回 (client, um, pm)。

    必须在 create_app() 之前创建用户，否则 app 闭包内的
    UserManager / PermissionManager 内存状态不会加载新数据。
    """
    from jarvis.jarvis_web_gateway.user_manager import UserManager
    from jarvis.jarvis_web_gateway.permission_manager import PermissionManager

    um = UserManager(data_dir)
    pm = PermissionManager(data_dir)
    pm.set_user_manager(um)
    if setup:
        setup(um, pm)
    return TestClient(create_app()), um, pm


def _login_user(client, username, password):
    resp = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True, body
    return {"Authorization": f"Bearer {body['data']['token']}"}


def test_admin_can_access_plugin_apis(monkeypatch, isolated_data_dir):
    """admin 用户（is_admin=true）访问插件管理 API 应放行（不返回 403）。"""
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "AdminStrongPass1!")

    client, _, _ = _make_plugin_client(isolated_data_dir)
    headers = _login_user(client, "admin", "AdminStrongPass1!")

    # 本地节点插件列表（/api/plugins 与 /api/node/master/plugins 两条路径）
    resp = client.get("/api/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True

    resp = client.get("/api/node/master/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True

    # 插件市场
    resp = client.get("/api/plugins/market", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True


def test_non_admin_user_denied_plugin_apis(monkeypatch, isolated_data_dir):
    """非 admin 且无 admin:plugins 权限的用户：可读插件列表/前端资源，管理操作被拒。"""
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "AdminStrongPass1!")

    def setup(um, pm):
        um.create_user("noperm", "NoPermPass1!")

    client, _, _ = _make_plugin_client(isolated_data_dir, setup)
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "fe-plugin", "fe-plugin")
    headers = _login_user(client, "noperm", "NoPermPass1!")

    # 读路径：登录用户即可（活动栏插件图标需要普通用户也能加载）
    resp = client.get("/api/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True

    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/admin.js", headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["content"] == "window.__pluginTest__ = true;"

    # 节点级读路径同样放行
    resp = client.get("/api/node/master/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True

    # 管理操作仍需 admin:plugins
    resp = client.post("/api/plugins/fe-plugin/uninstall", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "PERMISSION_DENIED"
    assert "admin:plugins" in body["error"]["message"]

    resp = client.post("/api/plugins/fe-plugin/disable", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "PERMISSION_DENIED"

    # 节点代理路径的管理操作同样被 master 拒绝（HTTP 403）
    resp = client.post(
        "/api/node/master/plugins/fe-plugin/uninstall", json={}, headers=headers
    )
    assert resp.status_code == 403, resp.text
    assert "Permission denied: admin:plugins" in resp.text


def test_operator_with_admin_plugins_perm_can_access(monkeypatch, isolated_data_dir):
    """拥有 admin:plugins 权限的非 admin 用户可访问插件管理 API。"""
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "AdminStrongPass1!")

    def setup(um, pm):
        op = um.create_user("plugop", "PlugOpPass1!")
        pm.set_user_overrides(op["user_id"], {"admin:plugins": "allow"})

    client, _, _ = _make_plugin_client(isolated_data_dir, setup)
    headers = _login_user(client, "plugop", "PlugOpPass1!")

    resp = client.get("/api/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True


# ---------------------------------------------------------------------------
# 跨节点插件管理：master 转发到子节点时同样把关 admin:plugins
# ---------------------------------------------------------------------------
def _register_online_node(client, node_id="worker-test"):
    """向 node_runtime 注册一个在线子节点，使跨节点代理路径可达。"""
    from jarvis.jarvis_web_gateway.node_runtime import NodeInfo

    node_runtime = client.app.state.node_runtime
    node_runtime.node_registry.upsert(NodeInfo(node_id=node_id, status="online"))


def test_cross_node_plugin_denied_for_non_admin(monkeypatch, isolated_data_dir):
    """非 admin 用户跨节点：可读子节点插件列表，管理操作被 master 拒绝（403）。"""
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "AdminStrongPass1!")

    def setup(um, pm):
        # 有节点访问权限、但无 admin:plugins 权限的用户
        user = um.create_user("noperm", "NoPermPass1!")
        group = pm.create_group(
            "node-only", "Node Only", "node access without plugin admin"
        )
        pm.update_group(group["group_id"], accessible_nodes=["*"])
        pm.set_user_groups(user["user_id"], [group["group_id"]])

    client, _, _ = _make_plugin_client(isolated_data_dir, setup)
    _register_online_node(client)
    headers = _login_user(client, "noperm", "NoPermPass1!")

    # 读路径（插件列表）放行并转发到子节点
    fake_payload = {
        "success": True,
        "payload": {
            "body": json.dumps(
                {"success": True, "data": {"node_id": "worker-test", "plugins": []}}
            ),
            "status_code": 200,
        },
    }
    with patch.object(
        client.app.state.node_connection_manager,
        "send_request_to_node",
        new_callable=AsyncMock,
        return_value=fake_payload,
    ) as mock_send:
        resp = client.get("/api/node/worker-test/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert mock_send.await_count == 1

    # 管理操作（卸载）仍被 master 拒绝（不触发转发）
    with patch.object(
        client.app.state.node_connection_manager,
        "send_request_to_node",
        new_callable=AsyncMock,
    ) as mock_send:
        resp = client.post(
            "/api/node/worker-test/plugins/fe-plugin/uninstall", json={}, headers=headers
        )
    assert resp.status_code == 403, resp.text
    assert "Permission denied: admin:plugins" in resp.text
    assert mock_send.await_count == 0


def test_cross_node_plugin_allowed_for_admin(monkeypatch, isolated_data_dir):
    """admin 用户跨节点访问子节点插件管理应放行并转发到子节点。"""
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "AdminStrongPass1!")

    client, _, _ = _make_plugin_client(isolated_data_dir)
    _register_online_node(client)
    headers = _login_user(client, "admin", "AdminStrongPass1!")

    # mock 转发，返回子节点成功响应
    fake_payload = {
        "success": True,
        "payload": {
            "body": json.dumps(
                {"success": True, "data": {"node_id": "worker-test", "plugins": []}}
            ),
            "status_code": 200,
        },
    }
    with patch.object(
        client.app.state.node_connection_manager,
        "send_request_to_node",
        new_callable=AsyncMock,
        return_value=fake_payload,
    ) as mock_send:
        resp = client.get("/api/node/worker-test/plugins", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert mock_send.called


def test_disable_plugin_api(client, isolated_data_dir):
    """禁用插件 API：禁用后列表显示 disabled 状态。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "dis-plugin", "dis-plugin", "1.0.0")

    resp = client.post(
        "/api/plugins/dis-plugin/disable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["disabled"] is True

    # 禁用状态文件已写入
    disabled_file = Path(isolated_data_dir) / "disabled_plugins.json"
    assert disabled_file.exists()
    assert json.loads(disabled_file.read_text(encoding="utf-8")) == ["dis-plugin"]

    # 列表显示 disabled
    resp = client.get("/api/plugins", headers=_auth_headers())
    plugins = {p["name"]: p for p in resp.json()["data"]["plugins"]}
    assert plugins["dis-plugin"]["disabled"] is True


def test_enable_plugin_api(client, isolated_data_dir):
    """启用插件 API：从禁用集合移除，列表恢复。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "dis-plugin", "dis-plugin", "1.0.0")

    client.post(
        "/api/plugins/dis-plugin/disable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    resp = client.post(
        "/api/plugins/dis-plugin/enable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is True
    assert resp.json()["data"]["disabled"] is False

    # 禁用状态文件已清空
    disabled_file = Path(isolated_data_dir) / "disabled_plugins.json"
    assert json.loads(disabled_file.read_text(encoding="utf-8")) == []

    resp = client.get("/api/plugins", headers=_auth_headers())
    plugins = {p["name"]: p for p in resp.json()["data"]["plugins"]}
    assert plugins["dis-plugin"]["disabled"] is False


def test_disable_nonexistent_plugin_api(client, isolated_data_dir):
    """禁用不存在的插件应失败。"""
    resp = client.post(
        "/api/plugins/nonexistent/disable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["success"] is False


def test_disable_plugin_requires_auth(client, isolated_data_dir):
    """禁用/启用插件 API 需要认证（无 token 401）。"""
    resp = client.post("/api/plugins/foo/disable", json={"node_id": "master"})
    assert resp.status_code == 401
    resp = client.post("/api/plugins/foo/enable", json={"node_id": "master"})
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# 节点代理路径 /api/node/{node_id}/plugins/{name}/disable|enable
# （前端 PluginSidebar 使用的路径，经 _handle_plugin_manage_dispatch 分发）
# ---------------------------------------------------------------------------
def test_node_proxy_disable_plugin_api(client, isolated_data_dir):
    """节点代理路径禁用插件：/api/node/master/plugins/{name}/disable。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "dis-plugin", "dis-plugin", "1.0.0")

    resp = client.post(
        "/api/node/master/plugins/dis-plugin/disable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["node_id"] == "master"

    # 禁用状态文件已写入
    disabled_file = Path(isolated_data_dir) / "disabled_plugins.json"
    assert disabled_file.exists()
    assert json.loads(disabled_file.read_text(encoding="utf-8")) == ["dis-plugin"]

    # 列表显示 disabled
    resp = client.get("/api/plugins", headers=_auth_headers())
    plugins = {p["name"]: p for p in resp.json()["data"]["plugins"]}
    assert plugins["dis-plugin"]["disabled"] is True


def test_node_proxy_enable_plugin_api(client, isolated_data_dir):
    """节点代理路径启用插件：/api/node/master/plugins/{name}/enable。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    _make_plugin(plugins_dir / "dis-plugin", "dis-plugin", "1.0.0")

    client.post(
        "/api/node/master/plugins/dis-plugin/disable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    resp = client.post(
        "/api/node/master/plugins/dis-plugin/enable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["node_id"] == "master"

    # 禁用状态文件已清空
    disabled_file = Path(isolated_data_dir) / "disabled_plugins.json"
    assert json.loads(disabled_file.read_text(encoding="utf-8")) == []

    resp = client.get("/api/plugins", headers=_auth_headers())
    plugins = {p["name"]: p for p in resp.json()["data"]["plugins"]}
    assert plugins["dis-plugin"]["disabled"] is False


def test_node_proxy_disable_nonexistent_plugin_api(client, isolated_data_dir):
    """节点代理路径禁用不存在的插件应失败（success=False，不再报 unsupported path）。"""
    resp = client.post(
        "/api/node/master/plugins/nonexistent/disable",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    # 节点代理路径失败时返回 HTTP 400（与 /api/plugins 路径恒 200 不同）
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert body["success"] is False
    assert body["data"]["node_id"] == "master"


def test_node_proxy_check_update_api(client, isolated_data_dir, monkeypatch):
    """节点代理路径手动检查更新：/api/node/master/plugins/check-update。

    手动触发 check_all_plugins_update 刷新 plugin_updates.json 缓存，
    返回 {插件名: 是否有更新} 结构供前端统计待更新数量。
    """
    from jarvis.jarvis_agent import utils as agent_utils

    fake_updates = {"plugin-a": True, "plugin-b": False}
    monkeypatch.setattr(
        agent_utils, "check_all_plugins_update", lambda: dict(fake_updates)
    )

    resp = client.post(
        "/api/node/master/plugins/check-update",
        headers=_auth_headers(),
        json={"node_id": "master"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["node_id"] == "master"
    assert body["data"]["updates"] == fake_updates


def test_node_proxy_install_plugin_failure_returns_detail(client, isolated_data_dir):
    """节点代理路径安装插件失败时返回详细错误信息（error.message 含内部输出）。

    前端 PluginSidebar 使用 /api/node/{node_id}/plugins/install 路径，此前失败时
    只返回 success=False 而无 error 字段，前端只能显示笼统的「插件安装失败」。
    修复后 error.message 应包含 install_plugin 内部捕获的详细原因（如源路径不存在）。
    """
    resp = client.post(
        "/api/node/master/plugins/install",
        headers=_auth_headers(),
        json={"node_id": "master", "source": "/nonexistent/plugin/source"},
    )
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert body["success"] is False
    assert body["data"]["node_id"] == "master"
    # error.message 应包含具体失败原因，而非空/笼统文案
    assert body["error"]["code"] == "INSTALL_PLUGIN_FAILED"
    assert "不存在" in body["error"]["message"]


# ---------------------------------------------------------------------------
# 安装失败时清理残留插件目录（install_plugin 的 except 分支）
# ---------------------------------------------------------------------------
def test_install_plugin_failure_cleans_partial_target_dir(
    isolated_data_dir, monkeypatch
):
    """copy 安装写入中途抛异常时，应清理本次安装创建的目标目录，避免残留。

    模拟 shutil.copytree 先创建目标目录再抛异常（如磁盘满/权限不足），
    断言 install_plugin 返回 False 且 target_dir 已被清理。
    """
    import shutil
    import zipfile

    import jarvis.jarvis_agent.utils as agent_utils

    # 构造 zip 插件源（copy 模式）
    source = _make_plugin(
        Path(isolated_data_dir) / "zip-src", "partial-plugin", "1.0.0"
    )
    zip_file = Path(isolated_data_dir) / "plugin.zip"
    with zipfile.ZipFile(zip_file, "w") as zf:
        zf.write(source / "config.yaml", "config.yaml")
        zf.write(source / "admin.js", "admin.js")

    target_dir = Path(isolated_data_dir) / "plugins" / "partial-plugin"

    def _fake_copytree(src, dst, *args, **kwargs):
        # 模拟写入中途失败：先创建目标目录与部分文件，再抛异常
        Path(dst).mkdir(parents=True, exist_ok=True)
        (Path(dst) / "partial.txt").write_text("partial", encoding="utf-8")
        raise OSError("模拟磁盘写入失败")

    # install_plugin 内部 import shutil 拿到的是全局 shutil 模块，patch 全局生效
    monkeypatch.setattr(shutil, "copytree", _fake_copytree)

    ok = agent_utils.install_plugin(str(zip_file))
    assert ok is False
    # 本次安装创建的目标目录应被清理，不残留半成品插件
    assert not target_dir.exists()


def test_install_plugin_failure_does_not_remove_existing_plugin(
    isolated_data_dir, monkeypatch
):
    """安装失败发生在写入前时，不应误删已存在的旧插件目录。

    模拟 pre-install 钩子抛异常（target_created 仍为 False），
    断言已存在的插件目录被完整保留。
    """
    import jarvis.jarvis_agent.utils as agent_utils

    plugins_dir = Path(isolated_data_dir) / "plugins"
    existing = plugins_dir / "keep-plugin"
    _make_plugin(existing, "keep-plugin", "1.0.0")
    sentinel = existing / "sentinel.txt"
    sentinel.write_text("keep me", encoding="utf-8")

    source = _make_plugin(
        Path(isolated_data_dir) / "local-src", "keep-plugin", "2.0.0"
    )

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟 pre-install 钩子异常")

    monkeypatch.setattr(agent_utils, "_run_plugin_hooks", _boom)

    ok = agent_utils.install_plugin(str(source))
    assert ok is False
    # 已存在的旧插件目录必须保留（未被误删）
    assert existing.exists()
    assert sentinel.exists()


def test_serve_plugin_frontend_rejects_plugin_root_files(client, isolated_data_dir):
    """serve_frontend 只允许读取 frontend/ 目录（或插件根目录的前端文件），
    不允许读取 config.yaml 等插件内部文件。"""
    plugins_dir = Path(isolated_data_dir) / "plugins"
    plugin_dir = _make_plugin(plugins_dir / "fe-plugin", "fe-plugin")
    # config.yaml 位于插件根目录，但不是前端资源，应被拒绝
    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/config.yaml",
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "FRONTEND_NOT_FOUND"

    # 路径穿越同样被拒绝（路由层归一化后 404，或文件层拒绝）
    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/../config.yaml",
        headers=_auth_headers(),
    )
    assert resp.status_code in (200, 404)
    if resp.status_code == 200:
        assert resp.json()["success"] is False

    # frontend/ 子目录下的文件可读
    fe_dir = plugin_dir / "frontend"
    fe_dir.mkdir(exist_ok=True)
    (fe_dir / "view.js").write_text("export default {};", encoding="utf-8")
    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/view.js",
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["content"] == "export default {};"

    # 插件 config.yaml 里的 icon 写成 frontend/icon.svg（相对插件根目录），
    # 必须能读到；相对 frontend/ 子目录的 icon.svg 同样可读
    (fe_dir / "icon.svg").write_text("<svg></svg>", encoding="utf-8")
    for icon_path in ("frontend/icon.svg", "icon.svg"):
        resp = client.get(
            f"/api/plugins/master/fe-plugin/frontend/{icon_path}",
            headers=_auth_headers(),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True, body
        assert body["data"]["content"] == "<svg></svg>"

    # plugin/api.py 同样不是前端资源，应被拒绝
    api_dir = plugin_dir / "plugin"
    api_dir.mkdir(exist_ok=True)
    (api_dir / "api.py").write_text("secret = 1", encoding="utf-8")
    resp = client.get(
        "/api/plugins/master/fe-plugin/frontend/plugin/api.py",
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "FRONTEND_NOT_FOUND"
