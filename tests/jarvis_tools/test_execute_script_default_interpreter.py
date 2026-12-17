# -*- coding: utf-8 -*-
"""execute_script 单参数（无 interpreter）相关测试"""

from unittest.mock import MagicMock

from jarvis.jarvis_tools.execute_script import ScriptTool


def test_parameters_has_no_interpreter():
    props = ScriptTool.parameters["properties"]
    assert "interpreter" not in props
    assert "content" in props
    assert ScriptTool.parameters["required"] == ["content"]


def test_default_interpreter_windows(monkeypatch):
    monkeypatch.setattr(ScriptTool, "_is_windows", classmethod(lambda cls: True))
    assert ScriptTool._default_interpreter() == "powershell"


def test_default_interpreter_unix_prefers_bash(monkeypatch):
    monkeypatch.setattr(ScriptTool, "_is_windows", classmethod(lambda cls: False))
    monkeypatch.setattr(
        "jarvis.jarvis_tools.execute_script.shutil.which",
        lambda name: "/bin/bash" if name == "bash" else None,
    )
    assert ScriptTool._default_interpreter() == "bash"


def test_default_interpreter_unix_falls_back_to_sh(monkeypatch):
    monkeypatch.setattr(ScriptTool, "_is_windows", classmethod(lambda cls: False))
    monkeypatch.setattr(
        "jarvis.jarvis_tools.execute_script.shutil.which", lambda name: None
    )
    assert ScriptTool._default_interpreter() == "sh"


def test_execute_uses_default_interpreter(monkeypatch):
    captured = {}

    def fake_exec(interpreter, content, *args, **kwargs):
        captured["interpreter"] = interpreter
        captured["content"] = content
        return {"success": True, "stdout": "ok", "stderr": ""}

    monkeypatch.setattr(ScriptTool, "_is_windows", classmethod(lambda cls: False))
    monkeypatch.setattr(
        "jarvis.jarvis_tools.execute_script.shutil.which",
        lambda name: "/bin/bash" if name == "bash" else None,
    )
    tool = ScriptTool()
    monkeypatch.setattr(tool, "_execute_script_with_interpreter", fake_exec)
    result = tool.execute({"content": "echo hi"})
    assert result["success"] is True
    assert captured["interpreter"] == "bash"
    assert captured["content"] == "echo hi"


def test_execute_ignores_legacy_interpreter_arg(monkeypatch):
    captured = {}

    def fake_exec(interpreter, content, *args, **kwargs):
        captured["interpreter"] = interpreter
        return {"success": True, "stdout": "ok", "stderr": ""}

    monkeypatch.setattr(ScriptTool, "_is_windows", classmethod(lambda cls: False))
    monkeypatch.setattr(
        "jarvis.jarvis_tools.execute_script.shutil.which",
        lambda name: "/bin/bash" if name == "bash" else None,
    )
    tool = ScriptTool()
    monkeypatch.setattr(tool, "_execute_script_with_interpreter", fake_exec)
    result = tool.execute({"content": "echo hi", "interpreter": "python"})
    assert result["success"] is True
    # 旧模型传入的 interpreter 被忽略，仍走默认解释器
    assert captured["interpreter"] == "bash"


def test_tool_call_help_has_no_want():
    from jarvis.jarvis_tools.registry import tool_call_help

    assert '"want"' not in tool_call_help


def test_handle_tool_calls_ignores_want(monkeypatch):
    from jarvis.jarvis_tools.registry import ToolRegistry

    reg = ToolRegistry()
    captured = {}

    def fake_execute(name, args, agent=None):
        captured["args"] = args
        return {"success": True, "stdout": "ok", "stderr": ""}

    monkeypatch.setattr(reg, "execute_tool", fake_execute)
    agent = MagicMock()
    out = reg.handle_tool_calls(
        {"name": "read_code", "want": "看看", "arguments": {"path": "a.py"}}, agent
    )
    assert "ok" in out
    assert captured["args"] == {"path": "a.py"}
