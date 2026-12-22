# -*- coding: utf-8 -*-
"""轮次预压缩触发测试：对话轮次达到阈值 80% 时启动后台预压缩"""

from unittest.mock import Mock

from jarvis.jarvis_agent.run_loop import AgentRunLoop


class _FakeSession:
    def __init__(self):
        self.prompt = ""
        self.addon_prompt = ""


def _make_agent():
    ag = Mock()
    ag.session = _FakeSession()
    ag._pre_compressed_summary = None
    ag._pre_compress_snapshot_count = 0
    ag._pre_compressing = False
    ag._force_continue_after_compress = False
    ag._adaptive_compression = Mock(return_value=False)
    ag._summarize_and_clear_history = Mock(return_value="【摘要】")
    ag._start_background_pre_compression = Mock()
    ag._check_and_use_pre_compressed_summary = Mock(return_value=False)
    return ag


def _make_model(turn, remaining=1900, max_tokens=2000):
    model = Mock()
    model.get_conversation_turn = Mock(return_value=turn)
    model.get_remaining_token_count = Mock(return_value=remaining)
    model._get_platform_max_input_token_count = Mock(return_value=max_tokens)
    return model


def test_turn_reaches_80_percent_starts_background_pre_compress():
    """阈值 2 轮（2000//1000），80% = 1.6 → int 为 1；turn+1=1 即触发"""
    ag = _make_agent()
    loop = AgentRunLoop(ag)
    loop.check_and_compress_context(model_instance=_make_model(turn=0))
    assert ag._start_background_pre_compression.called is True


def test_turn_below_80_percent_does_not_start_pre_compress():
    """阈值 10 轮（10000//1000），80% = 8；turn+1=7 不触发"""
    ag = _make_agent()
    loop = AgentRunLoop(ag)
    loop.check_and_compress_context(
        model_instance=_make_model(turn=6, remaining=9900, max_tokens=10000)
    )
    assert ag._start_background_pre_compression.called is False


def test_turn_at_80_percent_starts_pre_compress():
    """阈值 10 轮，80% = 8；turn+1=8 触发"""
    ag = _make_agent()
    loop = AgentRunLoop(ag)
    loop.check_and_compress_context(
        model_instance=_make_model(turn=7, remaining=9900, max_tokens=10000)
    )
    assert ag._start_background_pre_compression.called is True


def test_turn_limit_triggered_does_not_start_pre_compress():
    """轮次已到顶（触发正式压缩）时不再启动预压缩"""
    ag = _make_agent()
    loop = AgentRunLoop(ag)
    loop.check_and_compress_context(
        model_instance=_make_model(turn=10, remaining=9900, max_tokens=10000)
    )
    assert ag._start_background_pre_compression.called is False
