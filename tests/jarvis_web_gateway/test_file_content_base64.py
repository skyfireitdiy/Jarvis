# -*- coding: utf-8 -*-
"""file-content-base64 接口测试。

背景：Markdown 预览需要显示 `![](相对路径)` 引用的 Agent 本地图片。
/file-content 只返回 UTF-8 文本、遇二进制直接拒绝，故新增
/file-content-base64 返回 base64，供前端拼 data URL。

这里走真实 HTTP 路径（/api/node/{node}/file-content-base64），
验证权限、路径校验、二进制读取与 base64 编码。
"""
import base64
import os
from contextlib import contextmanager

os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import pytest
from fastapi.testclient import TestClient

from jarvis.jarvis_web_gateway.app import create_app

# 测试用占位 token（非真实凭据），命名遵循 *-for-*-tests 约定供凭据扫描器识别
AUTH_TOKEN = "test-token-for-base64-tests"

ENDPOINT = "/api/node/master/file-content-base64"


@pytest.fixture
def client():
    # 注意：必须是函数级（默认）fixture。
    # conftest 的 isolated_data_dir 是 function 级 autouse fixture，它把
    # JARVIS_DATA_DIR 指向本测试的 tmp_path；若这里用 module 级 fixture，
    # client 会在任何 function 级 fixture（含 isolated_data_dir）之前求值，
    # 此时环境变量尚未设置，create_app() 会落到真实 ~/.jarvis 并改写线上
    # auth/group_permissions.json 等数据。
    with _app_with_token(AUTH_TOKEN) as c:
        yield c


@contextmanager
def _app_with_token(token):
    """在指定 token 下构造 TestClient，退出时还原环境变量。

    create_app() 会用当前 JARVIS_AUTH_TOKEN 覆盖环境变量；必须在建 app 之前
    同步设置，否则请求携带的 token 与建 app 时实际生效的值不一致，导致 401。
    用临时环境变量包裹，避免把本模块 token 遗留到后续测试模块。
    """
    prev_token = os.environ.get("JARVIS_AUTH_TOKEN")
    os.environ["JARVIS_AUTH_TOKEN"] = token
    try:
        yield TestClient(create_app())
    finally:
        if prev_token is None:
            os.environ.pop("JARVIS_AUTH_TOKEN", None)
        else:
            os.environ["JARVIS_AUTH_TOKEN"] = prev_token


@pytest.fixture
def auth_headers(client):
    return {"Authorization": f"Bearer {AUTH_TOKEN}"}


def _post(client, headers, payload):
    return client.post(ENDPOINT, json=payload, headers=headers)


def test_png_returns_base64(client, auth_headers, tmp_path):
    """二进制图片应返回 base64 与正确 mime。"""
    raw = bytes(range(256))
    f = tmp_path / "a.png"
    f.write_bytes(raw)

    resp = _post(client, auth_headers, {"path": str(f)})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    data = body["data"]
    assert data["mime"] == "image/png"
    assert data["size"] == len(raw)
    assert base64.b64decode(data["content_base64"]) == raw


def test_svg_mime(client, auth_headers, tmp_path):
    f = tmp_path / "a.svg"
    f.write_text("<svg/>", encoding="utf-8")
    body = _post(client, auth_headers, {"path": str(f)}).json()
    assert body["success"] is True
    assert body["data"]["mime"] == "image/svg+xml"


def test_unknown_suffix_falls_back_to_octet_stream(client, auth_headers, tmp_path):
    f = tmp_path / "a.unknownext"
    f.write_bytes(b"\x01\x02")
    body = _post(client, auth_headers, {"path": str(f)}).json()
    assert body["success"] is True
    assert body["data"]["mime"] == "application/octet-stream"


def test_relative_path_rejected(client, auth_headers):
    body = _post(client, auth_headers, {"path": "imgs/a.png"}).json()
    assert body["success"] is False
    assert body["error"]["code"] == "INVALID_PATH"


def test_missing_file_rejected(client, auth_headers, tmp_path):
    body = _post(client, auth_headers, {"path": str(tmp_path / "nope.png")}).json()
    assert body["success"] is False
    assert body["error"]["code"] == "NOT_FOUND"


def test_directory_rejected(client, auth_headers, tmp_path):
    body = _post(client, auth_headers, {"path": str(tmp_path)}).json()
    assert body["success"] is False
    assert body["error"]["code"] == "NOT_A_FILE"


def test_requires_auth(tmp_path):
    """无 Authorization 头时拒绝访问。

    单独建一个不带 token 的 app，避免依赖模块级 client 的环境变量状态。
    """
    f = tmp_path / "a.png"
    f.write_bytes(b"x")
    with _app_with_token("") as no_token_client:
        resp = no_token_client.post(ENDPOINT, json={"path": str(f)})
    assert resp.status_code in (401, 403)
