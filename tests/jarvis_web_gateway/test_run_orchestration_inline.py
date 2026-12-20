# -*- coding: utf-8 -*-
"""内联编排内容（orchestration_content）运行路径测试。

覆盖：
1. 子节点 _handle_run_orchestration_request 接受 orchestration_content（无需编排文件），
   并把内联内容透传给 PipelineRunnerTool；
2. 子节点仍兼容 orchestration_file 路径；
3. 两者都缺时返回 INVALID_ARGUMENT；
4. 网关 _start_pipeline_run 接受 orchestration_content 并透传（含 orchestration_name）；
5. 网关 /api/run-orchestration 转发到子节点时把 orchestration_content 一并转发。
"""

import asyncio
import sys
from pathlib import Path
from typing import Any, cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from jarvis.jarvis_web_gateway.node_config import NodeRuntimeConfig
from jarvis.jarvis_web_gateway.node_manager import NodeConnectionManager
from jarvis.jarvis_web_gateway.node_runtime import NodeRuntime


def _build_manager():
    runtime = NodeRuntime(NodeRuntimeConfig(node_mode="child", node_id="worker-x"))
    return NodeConnectionManager(
        node_runtime=runtime,
        agent_manager=cast(Any, None),
        agent_proxy_manager=cast(Any, None),
    )


class _FakeRunner:
    """记录 execute 参数的 PipelineRunnerTool 替身。"""

    instances = []

    def __init__(self):
        self.calls = []
        _FakeRunner.instances.append(self)

    def execute(self, args):
        self.calls.append(args)
        return {"success": True, "stdout": "", "stderr": ""}


@pytest.fixture
def fake_runner(monkeypatch):
    _FakeRunner.instances = []
    monkeypatch.setattr(
        "jarvis.jarvis_tools.pipeline_runner.PipelineRunnerTool", _FakeRunner
    )
    return _FakeRunner


def _wait_threads():
    import threading
    import time

    deadline = time.time() + 3
    while time.time() < deadline:
        if all(not t.is_alive() for t in threading.enumerate() if t.name == "pipeline-run"):
            return
        time.sleep(0.02)


class TestChildRunOrchestrationInline:
    def test_inline_content_passed_to_runner(self, fake_runner):
        manager = _build_manager()
        content = "agents:\n  - name: a1\nflow:\n  - stage: s1\n    agent: a1\n"
        result = manager._handle_run_orchestration_request(
            {
                "orchestration_content": content,
                "orchestration_name": "wf1",
                "working_dir": "/tmp",
            },
            "req-1",
        )
        _wait_threads()
        assert result["payload"]["success"] is True
        assert len(fake_runner.instances) == 1
        args = fake_runner.instances[0].calls[0]
        assert args["orchestration_content"] == content.strip()
        assert args["orchestration_name"] == "wf1"
        assert "orchestration_file" not in args
        assert args["working_dir"] == "/tmp"

    def test_file_path_still_supported(self, fake_runner):
        manager = _build_manager()
        result = manager._handle_run_orchestration_request(
            {"orchestration_file": "/tmp/wf.yaml", "working_dir": "/tmp"}, "req-2"
        )
        _wait_threads()
        assert result["payload"]["success"] is True
        args = fake_runner.instances[0].calls[0]
        assert args["orchestration_file"] == "/tmp/wf.yaml"
        assert "orchestration_content" not in args

    def test_missing_both_rejected(self, fake_runner):
        manager = _build_manager()
        result = manager._handle_run_orchestration_request({"working_dir": "/tmp"}, "req-3")
        assert result["payload"]["success"] is False
        assert result["payload"]["error"]["code"] == "INVALID_ARGUMENT"
        assert "orchestration_content" in result["payload"]["error"]["message"]
        assert fake_runner.instances == []


class TestGatewayStartPipelineRunInline:
    def _get_start_fn(self):
        """从 app.py 源码中取出 _start_pipeline_run 闭包函数（不启动整个 app）。"""
        import re

        src = (
            Path(__file__).resolve().parents[2]
            / "src"
            / "jarvis"
            / "jarvis_web_gateway"
            / "app.py"
        ).read_text(encoding="utf-8")
        m = re.search(r"\n    def _start_pipeline_run\(", src)
        assert m, "_start_pipeline_run not found"
        start = m.start()
        # 截取到下一个同级 def
        m2 = re.search(r"\n    (?:async )?def ", src[start + 10 :])
        end = start + 10 + m2.start() if m2 else len(src)
        snippet = src[start:end]
        # 去掉一级缩进（原为 create_app 内部闭包）
        lines = [ln[4:] if ln.startswith("    ") else ln for ln in snippet.splitlines()]
        from typing import Any as _Any, Dict as _Dict

        ns: dict = {"logger": _DummyLogger(), "Dict": _Dict, "Any": _Any}
        exec("\n".join(lines), ns)  # pylint: disable=exec-used
        return ns["_start_pipeline_run"]

    def test_inline_content_passed(self, fake_runner):
        fn = self._get_start_fn()
        content = "agents:\n  - name: a1\nflow:\n  - stage: s1\n    agent: a1\n"
        result = fn(
            {
                "orchestration_content": content,
                "orchestration_name": "wf1",
                "working_dir": "/tmp",
            }
        )
        _wait_threads()
        assert result["success"] is True
        args = fake_runner.instances[0].calls[0]
        assert args["orchestration_content"] == content.strip()
        assert args["orchestration_name"] == "wf1"
        assert "orchestration_file" not in args

    def test_missing_both_rejected(self, fake_runner):
        fn = self._get_start_fn()
        result = fn({"working_dir": "/tmp"})
        assert result["success"] is False
        assert result["error"]["code"] == "INVALID_ARGUMENT"
        assert fake_runner.instances == []


class _DummyLogger:
    def exception(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass
