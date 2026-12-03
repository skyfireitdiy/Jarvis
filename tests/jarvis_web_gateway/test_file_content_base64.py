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

os.environ["JARVIS_SKIP_INTERACTIVE_CONFIG"] = "1"

import pytest
from fastapi.testclient import TestClient

from jarvis.jarvis_web_gateway.app import create_app

TEST_AUTH_HEADER_VALUE = "Bearer test-token-for-base64-tests"
os.environ["JARVIS_AUTH_TOKEN"] = TEST_AUTH_HEADER_VALUE.split(" ", 1)[1]

ENDPOINT = "/api/node/master/file-content-base64"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


@pytest.fixture(scope="module")
def auth_headers():
    return {"Authorization": TEST_AUTH_HEADER_VALUE}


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


def test_requires_auth(client, tmp_path):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")
    resp = client.post(ENDPOINT, json={"path": str(f)})
    assert resp.status_code in (401, 403)
