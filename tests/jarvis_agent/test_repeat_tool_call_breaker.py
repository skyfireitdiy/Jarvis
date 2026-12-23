# -*- coding: utf-8 -*-
"""重复工具调用分级熔断（warn/block/compress/abort）单元测试"""

from jarvis.jarvis_agent import Agent


def _make_agent():
    a = object.__new__(Agent)
    a._last_tool_call_sig = ""
    a._same_tool_call_count = 0
    a._same_tool_call_warned = False
    a._repeat_tool_call_abort_result = None
    return a


def _calls(name="execute_script", args=None):
    return [{"id": "1", "name": name, "arguments": args or {"content": "ls"}}]


def test_thresholds_are_escalating():
    assert Agent.SAME_TOOL_CALL_REPEAT_THRESHOLD == 3
    assert (
        Agent.SAME_TOOL_CALL_REPEAT_THRESHOLD
        < Agent.SAME_TOOL_CALL_BLOCK_THRESHOLD
        < Agent.SAME_TOOL_CALL_COMPRESS_THRESHOLD
        < Agent.SAME_TOOL_CALL_ABORT_THRESHOLD
    )


def test_levels_escalate_with_identical_calls():
    a = _make_agent()
    levels = []
    tips = []
    for _ in range(10):
        tips.append(a._record_tool_call_for_repeat(_calls()))
        levels.append(a._get_same_tool_call_repeat_level())
    assert levels[0] == "none"
    assert levels[1] == "none"
    assert levels[2] == "warn"
    assert levels[3] == "warn"
    assert levels[4] == "block"
    assert levels[6] == "compress"
    assert levels[9] == "abort"
    # 提示词仅在首次达到 warn 阈值时注入一次
    assert tips[2] is not None
    assert all(t is None for i, t in enumerate(tips) if i != 2)


def test_signature_change_resets_counter():
    a = _make_agent()
    for _ in range(6):
        a._record_tool_call_for_repeat(_calls())
    assert a._get_same_tool_call_repeat_level() == "block"
    # 参数变化 → 重置
    a._record_tool_call_for_repeat(_calls(args={"content": "pwd"}))
    assert a._same_tool_call_count == 1
    assert a._get_same_tool_call_repeat_level() == "none"
    # 工具名变化 → 重置
    for _ in range(5):
        a._record_tool_call_for_repeat(_calls(args={"content": "pwd"}))
    assert a._get_same_tool_call_repeat_level() == "block"
    a._record_tool_call_for_repeat(_calls(name="read_code", args={"content": "pwd"}))
    assert a._same_tool_call_count == 1


def test_argument_key_order_is_normalized():
    a = _make_agent()
    a._record_tool_call_for_repeat(
        [{"name": "t", "arguments": {"a": 1, "b": 2}}]
    )
    a._record_tool_call_for_repeat(
        [{"name": "t", "arguments": {"b": 2, "a": 1}}]
    )
    assert a._same_tool_call_count == 2


def test_empty_calls_do_not_change_state():
    a = _make_agent()
    a._record_tool_call_for_repeat(_calls())
    a._record_tool_call_for_repeat([])
    assert a._same_tool_call_count == 1


def test_should_block_repeated_tool_call():
    a = _make_agent()
    for _ in range(2):
        a._record_tool_call_for_repeat(_calls())
    assert a._should_block_repeated_tool_call() is False
    # 第 3 次（warn 级别）起即阻断
    a._record_tool_call_for_repeat(_calls())
    assert a._should_block_repeated_tool_call() is True
    for _ in range(4):
        a._record_tool_call_for_repeat(_calls())
    assert a._should_block_repeated_tool_call() is True


def test_native_warn_level_blocks_without_executing():
    """原生路径：warn 级别不执行工具，回填阻断提示并续轮。"""
    a = _make_agent()
    a._pending_native_tool_calls = None
    a._native_continue = False
    a._same_tool_call_compressed = False
    a.session = type("S", (), {"prompt": ""})()
    results = []
    a.model = type(
        "M",
        (),
        {
            "append_native_tool_result": staticmethod(
                lambda cid, name, content: results.append((cid, name, content))
            )
        },
    )()
    executed = []
    a._execute_native_batch = lambda calls: executed.append(calls) or ["ok"]
    a._audit_log = lambda *args, **kwargs: None
    a._sanitize_tool_output = lambda out: out
    a._fire_after_tool_call = lambda: None
    a._compress_for_repeated_tool_call = lambda: None

    calls = _calls()
    for _ in range(2):
        a._pending_native_tool_calls = calls
        a._execute_pending_native_calls()
    assert len(executed) == 2
    results.clear()

    # 第 3 次：warn 级别 → 阻断
    a._pending_native_tool_calls = calls
    a._execute_pending_native_calls()
    assert len(executed) == 2
    assert len(results) == 1
    assert "已被阻断" in results[0][2]
    assert a._native_continue is True
    assert a._pending_native_tool_calls is None

    # 第 4 次：仍为 warn（warned=True），继续阻断
    results.clear()
    a._pending_native_tool_calls = calls
    a._execute_pending_native_calls()
    assert len(executed) == 2
    assert len(results) == 1
    assert "已被阻断" in results[0][2]


def test_text_warn_level_blocks_without_executing():
    """文本路径：warn 级别不执行工具，返回阻断提示。"""
    from jarvis.jarvis_agent.run_loop import AgentRunLoop

    rl = object.__new__(AgentRunLoop)
    handle = rl._handle_tool_calls

    a = _make_agent()
    a._same_tool_call_compressed = False
    a.session = type("S", (), {"prompt": "", "addon_prompt": ""})()
    a._compress_for_repeated_tool_call = lambda: None
    a._sanitize_tool_output = lambda out: out
    a.event_bus = type("E", (), {"emit": staticmethod(lambda *a, **k: None)})()
    called = []
    a._call_tools = lambda resp: called.append(resp) or (False, "tool out")

    response = '{"name": "execute_script", "arguments": {"content": "ls"}}'
    for _ in range(2):
        handle(a, response)
    assert len(called) == 2

    need_return, result, safe_prompt = handle(a, response)
    assert len(called) == 2
    assert need_return is True
    assert result is None
    assert "已被阻断" in safe_prompt
