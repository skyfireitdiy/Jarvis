# -*- coding: utf-8 -*-
"""全局输入缓冲区消息注入前需走一遍 input_handler。"""

from jarvis.jarvis_agent.run_loop import AgentRunLoop
from jarvis.jarvis_utils import globals as jglobals


class _FakeAgent:
    def __init__(self, handlers):
        self.input_handler = handlers
        self._last_handler_returned = False

    def _process_input(self, message):
        for handler in self.input_handler:
            message, need_return = handler(message, self)
            if need_return:
                self._last_handler_returned = True
                return message
        self._last_handler_returned = False
        return message


def _make_loop(handlers):
    rl = object.__new__(AgentRunLoop)
    rl.agent = _FakeAgent(handlers)
    return rl


def test_buffered_message_goes_through_input_handler():
    """缓冲区消息应经过 input_handler（如特殊标签处理）。"""
    seen = []

    def handler(msg, ag):
        seen.append(msg)
        return msg.replace("'<Tag>'", "TAGGED"), False

    rl = _make_loop([handler])
    jglobals.clear_input_buffer()
    jglobals.add_input_buffer("'<Tag>' hello")

    prompt = rl._augment_round_prompt("base")
    assert seen == ["'<Tag>' hello"]
    assert "TAGGED hello" in prompt
    assert "'<Tag>'" not in prompt


def test_consumed_buffered_message_is_not_injected():
    """被 input_handler 消费（need_return=True）的消息不再注入模型。"""

    def handler(msg, ag):
        if msg.startswith("!"):
            return "", True
        return msg, False

    rl = _make_loop([handler])
    jglobals.clear_input_buffer()
    jglobals.add_input_buffer("!ls")
    jglobals.add_input_buffer("正常消息")

    prompt = rl._augment_round_prompt("base")
    assert "正常消息" in prompt
    assert "!ls" not in prompt


def test_all_consumed_no_supplement():
    """缓冲区消息全部被消费时，不追加 [用户补充]。"""

    def handler(msg, ag):
        return "", True

    rl = _make_loop([handler])
    jglobals.clear_input_buffer()
    jglobals.add_input_buffer("!ls")

    prompt = rl._augment_round_prompt("base")
    assert "[用户补充]" not in prompt
    assert prompt.startswith("[当前时间：")


def test_handler_exception_falls_back_to_raw_message():
    """handler 抛异常时回退为原始消息，不丢消息。"""

    def handler(msg, ag):
        raise RuntimeError("boom")

    rl = _make_loop([handler])
    jglobals.clear_input_buffer()
    jglobals.add_input_buffer("原始消息")

    prompt = rl._augment_round_prompt("base")
    assert "原始消息" in prompt


def test_multimodal_prompt_gets_processed_supplement():
    """多模态 prompt 同样追加处理后的补充文本块。"""

    def handler(msg, ag):
        return msg + "!", False

    rl = _make_loop([handler])
    jglobals.clear_input_buffer()
    jglobals.add_input_buffer("hi")

    prompt = rl._augment_round_prompt([{"type": "text", "text": "base"}])
    assert isinstance(prompt, list)
    assert any("hi!" in str(block) for block in prompt)
