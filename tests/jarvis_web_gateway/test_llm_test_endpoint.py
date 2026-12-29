# -*- coding: utf-8 -*-
"""POST /api/llms/{name}/test（测试 LLM 连接）端点测试。

关键隔离点：
1. 配置隔离：monkeypatch 替换 config 模块的 GLOBAL_CONFIG_DATA（引用交换，
   对 get_global_config_data() 的所有读者生效），不触碰真实 ~/.jarvis/config.yaml。
2. 平台 mock：把 registry.platforms 中的目标平台类替换为 FakePlatform（鸭子类型，
   端点只调用 set_model_name/suppress_output/_retry_policy/chat），避免真实调用付费 API。
3. 权限用例复用 test_permission_checks 的模式：create_app 之前创建用户。
"""
import pytest
from jarvis.jarvis_utils.collections import CaseInsensitiveDict


class FakePlatform:
    """鸭子类型假平台：记录构造参数与调用，chat 返回固定内容或抛异常。"""

    instances: list = []
    chat_behavior: str = "ok"  # ok / fail / empty

    def __init__(self, platform_type: str = "normal"):
        self.platform_type = platform_type
        self.suppress_output = False
        self._retry_policy = None
        self.model_name = None
        self.chat_messages: list = []
        FakePlatform.instances.append(self)

    def set_model_name(self, model_name: str):
        self.model_name = model_name

    def chat(self, message):
        self.chat_messages.append(message)
        if FakePlatform.chat_behavior == "fail":
            raise RuntimeError("boom: connection refused")
        if FakePlatform.chat_behavior == "empty":
            return iter(())
        yield ("content", "pong")


def _install_config(monkeypatch, llm_name="test_llm", **llm_extra):
    """替换全局配置为仅含被测 LLM 的最小配置。"""
    from jarvis.jarvis_utils import config as config_module

    llm_def = {
        "platform": "openai",
        "model": "model-x",
        "llm_config": {
            "openai_api_key": "sk-test",
            "openai_api_base": "https://example.invalid/v1",
        },
    }
    llm_def.update(llm_extra)
    data = {
        "llm_group": "group-a",
        "llms": {llm_name: llm_def},
        "llm_groups": {"group-a": {"normal_llm": llm_name}},
    }
    monkeypatch.setattr(
        config_module, "GLOBAL_CONFIG_DATA", CaseInsensitiveDict(data)
    )
    return data


def _install_fake_platform(monkeypatch, platform_name="openai"):
    """把 registry 中的平台类替换为 FakePlatform。"""
    from jarvis.jarvis_platform.registry import PlatformRegistry

    FakePlatform.instances = []
    registry = PlatformRegistry.get_global_platform_registry()
    monkeypatch.setitem(registry.platforms, platform_name, FakePlatform)
    return registry


@pytest.fixture(autouse=True)
def _reset_fake_platform_state():
    """每个用例前后重置 FakePlatform 类级状态，避免用例间串扰。"""
    FakePlatform.instances = []
    FakePlatform.chat_behavior = "ok"
    yield
    FakePlatform.instances = []
    FakePlatform.chat_behavior = "ok"


def test_llm_test_success(monkeypatch, auth_token):
    """存在的 LLM + 平台可用 + chat 正常 → success，返回耗时/模型/响应预览。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app

    _install_config(monkeypatch)
    _install_fake_platform(monkeypatch)
    client = TestClient(create_app())
    resp = client.post(
        "/api/llms/test_llm/test",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True, body
    data = body["data"]
    assert data["model"] == "model-x"
    assert data["platform"] == "openai"
    assert data["response_preview"] == "pong"
    assert isinstance(data["elapsed_ms"], int)
    assert data["elapsed_ms"] >= 0
    # 平台实例确实按被测 LLM 构造并设置了模型名
    assert len(FakePlatform.instances) == 1
    assert FakePlatform.instances[0].model_name == "model-x"
    assert FakePlatform.instances[0].chat_messages == ["ping"]
    assert FakePlatform.instances[0].suppress_output is True
    # 配置在构造完成后应恢复原样（llm_group 不残留临时组）
    from jarvis.jarvis_utils.config import get_global_config_data

    assert get_global_config_data().get("llm_group") == "group-a"


def test_llm_test_chat_failure_returns_test_failed(monkeypatch, auth_token):
    """chat 抛异常 → success=False，code=TEST_FAILED，message 含异常信息。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app

    _install_config(monkeypatch)
    _install_fake_platform(monkeypatch)
    FakePlatform.chat_behavior = "fail"
    client = TestClient(create_app())
    resp = client.post(
        "/api/llms/test_llm/test",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "TEST_FAILED"
    assert "boom" in body["error"]["message"]


def test_llm_test_empty_response_returns_test_failed(monkeypatch, auth_token):
    """chat 无任何 content 输出 → success=False，code=TEST_FAILED。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app

    _install_config(monkeypatch)
    _install_fake_platform(monkeypatch)
    FakePlatform.chat_behavior = "empty"
    client = TestClient(create_app())
    resp = client.post(
        "/api/llms/test_llm/test",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "TEST_FAILED"


def test_llm_test_llm_not_found(monkeypatch, auth_token):
    """LLM 定义不存在 → success=False，code=LLM_NOT_FOUND，不构造平台。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app

    _install_config(monkeypatch)
    _install_fake_platform(monkeypatch)
    client = TestClient(create_app())
    resp = client.post(
        "/api/llms/nonexistent/test",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "LLM_NOT_FOUND"
    assert FakePlatform.instances == []


def test_llm_test_platform_not_available(monkeypatch, auth_token):
    """LLM 引用的平台未注册 → success=False，code=PLATFORM_NOT_AVAILABLE。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app

    _install_config(monkeypatch, platform="no_such_platform")
    _install_fake_platform(monkeypatch)
    client = TestClient(create_app())
    resp = client.post(
        "/api/llms/test_llm/test",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "PLATFORM_NOT_AVAILABLE"
    assert FakePlatform.instances == []


def test_llm_test_requires_admin_config_permission(monkeypatch):
    """无 admin:config 权限的普通用户应被拒（403 PERMISSION_DENIED）。"""
    from fastapi.testclient import TestClient
    from jarvis.jarvis_web_gateway.app import create_app
    from jarvis.jarvis_web_gateway.permission_manager import PermissionManager
    from jarvis.jarvis_web_gateway.user_manager import UserManager
    from jarvis.jarvis_utils.config import get_data_dir

    _install_config(monkeypatch)
    _install_fake_platform(monkeypatch)
    data_dir = get_data_dir()
    um = UserManager(data_dir)
    pm = PermissionManager(data_dir)
    pm.set_user_manager(um)
    um.create_user("noperm", "NoPermPass1!")
    client = TestClient(create_app())
    login_resp = client.post(
        "/api/auth/login",
        json={"username": "noperm", "password": "NoPermPass1!"},
    )
    assert login_resp.status_code == 200, login_resp.text
    token = login_resp.json()["data"]["token"]
    resp = client.post(
        "/api/llms/test_llm/test",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    body = resp.json()
    detail = body.get("detail", body)
    assert detail["code"] == "PERMISSION_DENIED"
    assert FakePlatform.instances == []
