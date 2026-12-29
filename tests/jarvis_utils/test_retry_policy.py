# -*- coding: utf-8 -*-
"""get_retry_policy 配置解析单元测试

覆盖 llms.<name>.retry_policy 的解析分支：
未配置、两种合法类型、非法类型/字段回退、模型组引用链路（llm_group →
llm_groups.<组>.<type>_llm → llms.<名>.retry_policy）。
真实链路读取 GLOBAL_CONFIG_DATA（llm_group/llm_groups/llms），测试通过
patch get_llm_group 与直接写 GLOBAL_CONFIG_DATA 构造配置。
"""
from unittest.mock import patch

import pytest

import jarvis.jarvis_utils.config as config_module
from jarvis.jarvis_utils.config import get_retry_policy


def _install_config(monkeypatch, llms, llm_groups, llm_group="ds"):
    """把测试配置写入 GLOBAL_CONFIG_DATA（CaseInsensitiveDict，原地更新）"""
    data = {"llm_group": llm_group, "llms": llms, "llm_groups": llm_groups}
    monkeypatch.setattr(config_module, "GLOBAL_CONFIG_DATA", config_module.CaseInsensitiveDict(data))


class TestGetRetryPolicy:
    """get_retry_policy 解析分支测试（真实链路：模型组引用 → llms）"""

    def test_no_retry_policy_returns_none(self, monkeypatch):
        """引用的 llm 未配置 retry_policy 时返回 None"""
        _install_config(
            monkeypatch,
            llms={"m1": {"platform": "openai", "model": "gpt"}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") is None

    def test_missing_llm_returns_none(self, monkeypatch):
        """引用的 llm 在 llms 中不存在时返回 None"""
        _install_config(
            monkeypatch,
            llms={},
            llm_groups={"ds": {"normal_llm": "ghost"}},
        )
        assert get_retry_policy("normal") is None

    def test_llm_not_dict_returns_none(self, monkeypatch):
        """llm 条目不是字典时返回 None"""
        _install_config(
            monkeypatch,
            llms={"m1": "not-a-dict"},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") is None

    def test_no_llm_group_returns_none(self, monkeypatch):
        """未指定模型组时返回 None（无法定位引用）"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "fixed", "delay": 1}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
            llm_group="",
        )
        assert get_retry_policy("normal") is None

    def test_group_not_found_returns_none(self, monkeypatch):
        """当前组不在 llm_groups 中时返回 None"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "fixed", "delay": 1}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
            llm_group="ghost-group",
        )
        assert get_retry_policy("normal") is None

    def test_group_not_dict_returns_none(self, monkeypatch):
        """组配置不是字典时返回 None"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "fixed", "delay": 1}}},
            llm_groups={"ds": "broken"},
        )
        assert get_retry_policy("normal") is None

    def test_ref_key_missing_returns_none(self, monkeypatch):
        """组内未配置对应引用键（如 cheap_llm）时返回 None"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "fixed", "delay": 1}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("cheap") is None

    def test_exponential_policy_valid(self, monkeypatch):
        """合法 exponential 策略原样归一化返回"""
        policy = {"type": "exponential", "base_delay": 2, "max_retries": 5}
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": policy}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") == policy

    def test_fixed_policy_valid(self, monkeypatch):
        """合法 fixed 策略原样归一化返回（字段名是 delay，非 base_delay）"""
        policy = {"type": "fixed", "delay": 3, "max_retries": 4}
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": policy}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") == policy

    def test_policy_fields_use_defaults_when_missing(self, monkeypatch):
        """缺省字段回退默认值（exponential base_delay=1.0/max_retries=7；fixed delay=5.0/max_retries=7）"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "exponential"}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") == {
            "type": "exponential",
            "base_delay": 1.0,
            "max_retries": 7,
        }
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "fixed"}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") == {
            "type": "fixed",
            "delay": 5.0,
            "max_retries": 7,
        }

    def test_invalid_type_returns_none(self, monkeypatch):
        """非法 type 返回 None（按默认策略执行）"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "linear"}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") is None

    def test_non_dict_policy_returns_none(self, monkeypatch):
        """retry_policy 非字典时返回 None"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": "fast"}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") is None

    def test_invalid_field_falls_back_to_default(self, monkeypatch):
        """非法字段值（非数字/负数）按字段回退默认值"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "fixed", "delay": "abc", "max_retries": -1}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") == {
            "type": "fixed",
            "delay": 5.0,
            "max_retries": 7,
        }

    def test_bool_field_falls_back_to_default(self, monkeypatch):
        """bool 是 int 子类，必须视为非法并回退默认值"""
        _install_config(
            monkeypatch,
            llms={"m1": {"retry_policy": {"type": "exponential", "base_delay": True}}},
            llm_groups={"ds": {"normal_llm": "m1"}},
        )
        assert get_retry_policy("normal") == {
            "type": "exponential",
            "base_delay": 1.0,
            "max_retries": 7,
        }

    def test_exception_returns_none(self, monkeypatch):
        """底层配置读取异常时兜底返回 None"""
        monkeypatch.setattr(
            config_module,
            "GLOBAL_CONFIG_DATA",
            config_module.CaseInsensitiveDict(),
        )
        with patch(
            "jarvis.jarvis_utils.config.get_llm_group",
            side_effect=RuntimeError("config broken"),
        ):
            assert get_retry_policy("normal") is None

    def test_platform_type_scoping(self, monkeypatch):
        """不同 platform_type 各自读取组内对应引用键指向的 llm 策略"""
        _install_config(
            monkeypatch,
            llms={
                "m1": {"retry_policy": {"type": "fixed", "delay": 2, "max_retries": 3}},
                "m2": {},
            },
            llm_groups={"ds": {"normal_llm": "m1", "cheap_llm": "m2"}},
        )
        assert get_retry_policy("normal") == {
            "type": "fixed",
            "delay": 2,
            "max_retries": 3,
        }
        assert get_retry_policy("cheap") is None

    def test_eval_type_supported(self, monkeypatch):
        """eval 类型走 eval_llm 引用键"""
        policy = {"type": "fixed", "delay": 1, "max_retries": 2}
        _install_config(
            monkeypatch,
            llms={"m1": {}, "m2": {"retry_policy": policy}},
            llm_groups={"ds": {"normal_llm": "m1", "eval_llm": "m2"}},
        )
        assert get_retry_policy("eval") == policy


@pytest.mark.parametrize(
    "func_name",
    ["while_success", "while_true"],
)
class TestWhileFuncsWithPolicy:
    """while_success / while_true 的 retry_policy 参数行为"""

    def _reset(self, func_name):
        from jarvis.jarvis_utils.utils import _reset_retry_count

        _reset_retry_count()

    def _run(self, func_name, func, policy=None):
        from jarvis.jarvis_utils.utils import while_success, while_true

        impl = while_success if func_name == "while_success" else while_true
        if policy is None:
            return impl(func)
        return impl(func, policy)

    def test_fixed_policy_constant_wait(self, func_name):
        """fixed 策略每次重试固定等待 delay"""
        from unittest.mock import patch

        self._reset(func_name)
        calls = [0]

        def flaky():
            calls[0] += 1
            if calls[0] < 3:
                if func_name == "while_success":
                    raise ValueError("fail")
                return False
            return "ok" if func_name == "while_success" else True

        with patch("jarvis.jarvis_utils.utils.time.sleep") as mock_sleep:
            self._run(func_name, flaky, {"type": "fixed", "delay": 5.0, "max_retries": 3})
        sleeps = [c.args[0] for c in mock_sleep.call_args_list]
        assert sleeps == [5.0, 5.0]

    def test_exponential_policy_scales_base_delay(self, func_name):
        """exponential 策略等待为 base_delay * 2**(count-1)"""
        from unittest.mock import patch

        self._reset(func_name)
        calls = [0]

        def flaky():
            calls[0] += 1
            if calls[0] < 3:
                if func_name == "while_success":
                    raise ValueError("fail")
                return False
            return "ok" if func_name == "while_success" else True

        with patch("jarvis.jarvis_utils.utils.time.sleep") as mock_sleep:
            self._run(
                func_name,
                flaky,
                {"type": "exponential", "base_delay": 2.0, "max_retries": 7},
            )
        sleeps = [c.args[0] for c in mock_sleep.call_args_list]
        assert sleeps == [2.0, 4.0]

    def test_max_retries_respected(self, func_name):
        """max_retries 控制总调用次数"""
        from unittest.mock import patch

        self._reset(func_name)
        calls = [0]

        def always_fail():
            calls[0] += 1
            if func_name == "while_success":
                raise ValueError("boom")
            return False

        with patch("jarvis.jarvis_utils.utils.time.sleep"):
            if func_name == "while_success":
                with pytest.raises(ValueError, match="boom"):
                    self._run(
                        func_name,
                        always_fail,
                        {"type": "fixed", "delay": 1.0, "max_retries": 2},
                    )
            else:
                ret = self._run(
                    func_name,
                    always_fail,
                    {"type": "fixed", "delay": 1.0, "max_retries": 2},
                )
                assert ret is False
        assert calls[0] == 2

    def test_none_policy_keeps_default_behavior(self, func_name):
        """未传策略时保持现有行为：6 次调用、指数等待 1,2,4,8,16"""
        from unittest.mock import patch

        self._reset(func_name)
        calls = [0]

        def flaky5():
            calls[0] += 1
            if calls[0] < 6:
                if func_name == "while_success":
                    raise ValueError("x")
                return False
            return "ok" if func_name == "while_success" else True

        with patch("jarvis.jarvis_utils.utils.time.sleep") as mock_sleep:
            self._run(func_name, flaky5)
        sleeps = [c.args[0] for c in mock_sleep.call_args_list]
        assert sleeps == [1, 2, 4, 8, 16]
        assert calls[0] == 6


class TestBasePlatformRetryHelpers:
    """BasePlatform._retry_max_attempts / _retry_wait 分支测试"""

    @staticmethod
    def _call(method, policy, *args):
        """用简单对象借用未绑定方法，避免构造完整平台实例"""
        holder = type("H", (), {})
        instance = holder()
        instance._retry_policy = policy
        return method(instance, *args)

    def test_fixed_policy(self):
        from jarvis.jarvis_platform.base import BasePlatform

        policy = {"type": "fixed", "delay": 5.0, "max_retries": 3}
        assert self._call(BasePlatform._retry_max_attempts, policy, 7) == 3
        assert self._call(BasePlatform._retry_wait, policy, 2, 4) == 5.0

    def test_exponential_policy(self):
        from jarvis.jarvis_platform.base import BasePlatform

        policy = {"type": "exponential", "base_delay": 2.0, "max_retries": 9}
        assert self._call(BasePlatform._retry_max_attempts, policy, 7) == 9
        assert self._call(BasePlatform._retry_wait, policy, 0, 1) == 2.0
        assert self._call(BasePlatform._retry_wait, policy, 2, 1) == 8.0

    def test_none_policy_keeps_defaults(self):
        from jarvis.jarvis_platform.base import BasePlatform

        assert self._call(BasePlatform._retry_max_attempts, None, 7) == 7
        assert self._call(BasePlatform._retry_wait, None, 3, 8) == 8

    def test_missing_attr_keeps_defaults(self):
        """绕过 __init__ 构造的实例（无 _retry_policy 属性）不崩溃"""
        from jarvis.jarvis_platform.base import BasePlatform

        holder = type("H", (), {})
        instance = holder()
        assert BasePlatform._retry_max_attempts(instance, 4) == 4
        assert BasePlatform._retry_wait(instance, 1, 2) == 2

    def test_invalid_max_retries_falls_back(self):
        from jarvis.jarvis_platform.base import BasePlatform

        policy = {"type": "fixed", "delay": 1.0, "max_retries": "bad"}
        assert self._call(BasePlatform._retry_max_attempts, policy, 7) == 7
