# -*- coding: utf-8 -*-
"""本地 master 节点 code-update 的 cwd 回归测试。

背景：网关进程的工作目录是用户启动时的目录（可能是任意非仓库目录）。
``POST /api/nodes/{node_id}/code-update`` 在本地节点分支曾直接执行
``git pull origin main`` 且未指定 cwd，导致 git 在非仓库目录下执行并报
"不是git仓库（或者直至挂载点/的任何父目录）"。

本测试锁定：本地分支的 git pull 必须显式指定 cwd 为 Jarvis 源码目录。
"""
import os

# 必须在导入 jarvis 模块之前设置环境变量，避免触发交互式配置
os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from jarvis.jarvis_web_gateway.app import create_app


def _client(auth_token):
    app = create_app()
    return TestClient(app), {"Authorization": f"Bearer {auth_token}"}


def _fake_run(returncode=0, stdout="", stderr=""):
    def _run(*args, **kwargs):
        result = MagicMock()
        result.returncode = returncode
        result.stdout = stdout
        result.stderr = stderr
        return result

    return _run


def _fake_reinstall(uv_success=True, npm_success=True):
    return {
        "uv": {
            "attempted": True,
            "method": "uv_tool_install",
            "success": uv_success,
            "detail": "uv tool install -e . --force 执行成功"
            if uv_success
            else "uv tool install 失败",
        },
        "npm": {
            "attempted": True,
            "success": npm_success,
            "detail": "npm install 执行成功" if npm_success else "npm install 失败",
        },
    }


def test_local_code_update_uses_jarvis_src_dir_as_cwd(auth_token):
    """本地节点 git pull 必须带 cwd=Jarvis 源码目录，成功后重装依赖。"""
    client, headers = _client(auth_token)
    with patch(
        "jarvis.jarvis_utils.template_utils.get_jarvis_src_dir",
        return_value="/repo/jarvis",
    ), patch(
        "subprocess.run", side_effect=_fake_run(stdout="Already up to date.")
    ) as mock_run, patch(
        "jarvis.jarvis_utils.git_utils.reinstall_deps_after_update",
        return_value=_fake_reinstall(),
    ) as mock_reinstall:
        resp = client.post("/api/nodes/master/code-update", headers=headers)

    body = resp.json()
    assert body["success"] is True, body
    assert mock_run.call_count == 1
    args, kwargs = mock_run.call_args
    assert args[0] == ["git", "pull", "origin", "main"]
    assert kwargs.get("cwd") == "/repo/jarvis"
    # 本地节点 git 成功后同样自动重装依赖（uv + 前端 npm install）
    mock_reinstall.assert_called_once()
    r_args, r_kwargs = mock_reinstall.call_args
    assert r_args[0] == "/repo/jarvis"
    assert r_kwargs.get("include_frontend") is True
    assert body["data"]["deps_reinstall"]["uv"]["success"] is True
    assert body["data"]["deps_reinstall"]["npm"]["success"] is True


def test_local_code_update_reinstall_failure_does_not_affect_success(auth_token):
    """本地节点依赖重装失败不影响外层 success。"""
    client, headers = _client(auth_token)
    with patch(
        "jarvis.jarvis_utils.template_utils.get_jarvis_src_dir",
        return_value="/repo/jarvis",
    ), patch(
        "subprocess.run", side_effect=_fake_run(stdout="Already up to date.")
    ), patch(
        "jarvis.jarvis_utils.git_utils.reinstall_deps_after_update",
        return_value=_fake_reinstall(uv_success=False, npm_success=False),
    ):
        resp = client.post("/api/nodes/master/code-update", headers=headers)

    body = resp.json()
    assert body["success"] is True, body
    deps = body["data"]["deps_reinstall"]
    assert deps["uv"]["success"] is False
    assert deps["npm"]["success"] is False


def test_local_code_update_reports_git_error(auth_token):
    """git 失败时返回 UPDATE_FAILED 并透出 stderr，不调用依赖重装。"""
    client, headers = _client(auth_token)
    with patch(
        "jarvis.jarvis_utils.template_utils.get_jarvis_src_dir",
        return_value="/repo/jarvis",
    ), patch(
        "subprocess.run",
        side_effect=_fake_run(returncode=128, stderr="fatal: not a git repository"),
    ), patch(
        "jarvis.jarvis_utils.git_utils.reinstall_deps_after_update",
        return_value={},
    ) as mock_reinstall:
        resp = client.post("/api/nodes/master/code-update", headers=headers)

    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "UPDATE_FAILED"
    assert "not a git repository" in body["error"]["message"]
    mock_reinstall.assert_not_called()
