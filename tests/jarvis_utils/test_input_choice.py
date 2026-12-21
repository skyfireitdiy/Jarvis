# -*- coding: utf-8 -*-
"""jarvis_utils.input.get_choice 的 fzf 降级行为测试。"""

from unittest import mock

from jarvis.jarvis_utils import input as input_mod


def _cli_env():
    """模拟 CLI 交互模式（非 gateway、非非交互）。"""
    return (
        mock.patch.object(
            input_mod, "_is_non_interactive_for_current_agent", return_value=False
        ),
        mock.patch(
            "jarvis.jarvis_gateway.manager.get_current_gateway", return_value=None
        ),
    )


def test_get_choice_falls_back_when_fzf_missing():
    """fzf 不可用时不应返回空串，应回退到单行输入序号方式。"""
    p1, p2 = _cli_env()
    with p1, p2, mock.patch("shutil.which", return_value=None), mock.patch.object(
        input_mod, "get_single_line_input", return_value="2"
    ):
        assert input_mod.get_choice("请选择:", ["A", "B", "C"]) == "B"


def test_get_choice_returns_empty_when_fzf_cancelled():
    """fzf 可用但用户取消时返回空字符串（取消语义）。"""
    p1, p2 = _cli_env()
    with p1, p2, mock.patch("shutil.which", return_value="/usr/bin/fzf"), mock.patch(
        "jarvis.jarvis_utils.fzf.fzf_select", return_value=None
    ):
        assert input_mod.get_choice("请选择:", ["A", "B"]) == ""
