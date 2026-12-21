# -*- coding: utf-8 -*-
"""task_analysis_hooks 扩展点（接口版本 1.9）测试。

覆盖：
- 钩子注册 / 查询 / 撤销 / 优先级排序
- before_analysis 汇总语义（skip / prompt 替换 / append 追加）
- 异常隔离与非法返回值
- 目录加载（HOOK + 函数约定 / register_task_analysis_hooks 工厂）
- 插件变更重载与 PluginRegistry 登记 / 撤销
- 未注册任何钩子时零开销（行为与引入前一致）
- 消费点集成：TaskAnalyzer.trigger_task_analysis / _prepare_analysis_prompt
"""

import textwrap

import pytest

from jarvis.jarvis_agent.task_analysis_hooks import TaskAnalysisHookRegistry
from jarvis.jarvis_tools.plugin_registry import PluginRegistry


@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后清空钩子注册表与插件登记，保证测试隔离。"""
    TaskAnalysisHookRegistry.instance().clear()
    PluginRegistry.instance().clear()
    yield
    TaskAnalysisHookRegistry.instance().clear()
    PluginRegistry.instance().clear()


def _write_module(directory, name, source):
    """在目录下写一个钩子模块文件，返回文件路径。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _patch_dirs(monkeypatch, directory):
    """把插件任务分析钩子目录配置指向测试目录。"""
    monkeypatch.setattr(
        "jarvis.jarvis_utils.config.get_plugin_task_analysis_hook_dirs",
        lambda: [str(directory)],
    )


# ----------------------------------------------------------------------
# 注册 / 查询 / 撤销
# ----------------------------------------------------------------------
def test_register_and_get():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_a", lambda ctx: None)
    hook = reg.get("h_a")
    assert hook is not None
    assert hook.id == "h_a"
    assert hook.priority == 100
    assert reg.has_hooks() is True


def test_register_invalid_priority_falls_back_to_100():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register(
        "h_a",
        lambda ctx: None,
        priority="bad",  # ty: ignore[invalid-argument-type]
    )
    hook = reg.get("h_a")
    assert hook is not None
    assert hook.priority == 100


def test_unregister():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_a", lambda ctx: None)
    assert reg.unregister("h_a") is True
    assert reg.unregister("h_a") is False
    assert reg.has_hooks() is False


def test_list_hooks_sorted_by_priority_then_id():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_b", lambda ctx: None, priority=10)
    reg.register("h_a", lambda ctx: None, priority=10)
    reg.register("h_c", lambda ctx: None, priority=5)
    ids = [item["id"] for item in reg.list_hooks()]
    assert ids == ["h_c", "h_a", "h_b"]


# ----------------------------------------------------------------------
# before_analysis 汇总语义
# ----------------------------------------------------------------------
def test_before_analysis_default_without_hooks():
    reg = TaskAnalysisHookRegistry.instance()
    assert reg.has_hooks() is False
    result = reg.before_analysis({})
    assert result == {"skip": False, "prompt": None, "append": ""}


def test_before_analysis_none_means_no_intervention():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_a", lambda ctx: None)
    result = reg.before_analysis({})
    assert result == {"skip": False, "prompt": None, "append": ""}


def test_before_analysis_skip():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_a", lambda ctx: {"skip": True})
    assert reg.before_analysis({})["skip"] is True


def test_before_analysis_skip_breaks_chain():
    called = []

    def _after(ctx):
        called.append("after")
        return {"append": "should not run"}

    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_skip", lambda ctx: {"skip": True}, priority=1)
    reg.register("h_after", _after, priority=2)
    result = reg.before_analysis({})
    assert result["skip"] is True
    assert called == []


def test_before_analysis_prompt_replacement():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_a", lambda ctx: {"prompt": "自定义分析提示"})
    result = reg.before_analysis({})
    assert result["prompt"] == "自定义分析提示"
    assert result["skip"] is False


def test_before_analysis_append_joined_by_priority():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_1", lambda ctx: {"append": "第一段"}, priority=1)
    reg.register("h_2", lambda ctx: {"append": "第二段"}, priority=2)
    result = reg.before_analysis({})
    assert result["append"] == "第一段\n\n第二段"


def test_before_analysis_later_prompt_overrides_earlier():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_1", lambda ctx: {"prompt": "p1"}, priority=1)
    reg.register("h_2", lambda ctx: {"prompt": "p2"}, priority=2)
    assert reg.before_analysis({})["prompt"] == "p2"


def test_before_analysis_isolates_exception():
    reg = TaskAnalysisHookRegistry.instance()

    def _boom(ctx):
        raise RuntimeError("boom")

    reg.register("h_boom", _boom, priority=1)
    reg.register("h_ok", lambda ctx: {"append": "ok"}, priority=2)
    result = reg.before_analysis({})
    assert result["append"] == "ok"


def test_before_analysis_isolates_invalid_return_type():
    reg = TaskAnalysisHookRegistry.instance()
    reg.register(
        "h_bad",
        lambda ctx: "not a dict",  # ty: ignore[invalid-argument-type]
        priority=1,
    )
    result = reg.before_analysis({})
    assert result == {"skip": False, "prompt": None, "append": ""}


def test_before_analysis_context_passed_through():
    seen = {}

    def _capture(ctx):
        seen.update(ctx)
        return None

    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_capture", _capture)
    reg.before_analysis({"agent": "ag", "auto_completed": True})
    assert seen["agent"] == "ag"
    assert seen["auto_completed"] is True


# ----------------------------------------------------------------------
# 目录加载
# ----------------------------------------------------------------------
def test_load_plugin_hooks_from_directory(tmp_path, monkeypatch):
    hook_dir = tmp_path / "plugins" / "demo" / "hooks"
    _write_module(
        hook_dir,
        "my_hook.py",
        """
        HOOK = {"id": "my_hook", "priority": 5, "description": "demo"}

        def before_analysis(ctx):
            return {"append": "from plugin"}
        """,
    )
    _patch_dirs(monkeypatch, hook_dir)
    reg = TaskAnalysisHookRegistry.instance()
    reg.load_plugin_hooks()
    hook = reg.get("my_hook")
    assert hook is not None
    assert hook.priority == 5
    assert hook.plugin == "demo"
    assert reg.before_analysis({})["append"] == "from plugin"


def test_load_plugin_hooks_factory(tmp_path, monkeypatch):
    hook_dir = tmp_path / "plugins" / "demo" / "hooks"
    _write_module(
        hook_dir,
        "factory.py",
        """
        def _hook(ctx):
            return {"skip": True}

        def register_task_analysis_hooks():
            return [("h_a", _hook, 3, "factory hook")]
        """,
    )
    _patch_dirs(monkeypatch, hook_dir)
    reg = TaskAnalysisHookRegistry.instance()
    reg.load_plugin_hooks()
    hook = reg.get("h_a")
    assert hook is not None
    assert hook.priority == 3
    assert hook.description == "factory hook"
    assert reg.before_analysis({})["skip"] is True


def test_load_plugin_hooks_skips_invalid_module(tmp_path, monkeypatch):
    hook_dir = tmp_path / "plugins" / "demo" / "hooks"
    _write_module(hook_dir, "no_funcs.py", "X = 1\n")
    _patch_dirs(monkeypatch, hook_dir)
    reg = TaskAnalysisHookRegistry.instance()
    reg.load_plugin_hooks()
    assert reg.has_hooks() is False


def test_load_plugin_hooks_isolates_exception(tmp_path, monkeypatch):
    hook_dir = tmp_path / "plugins" / "demo" / "hooks"
    _write_module(hook_dir, "broken.py", "raise RuntimeError('bad')\n")
    _write_module(
        hook_dir,
        "good.py",
        """
        def before_analysis(ctx):
            return {"append": "good"}
        """,
    )
    _patch_dirs(monkeypatch, hook_dir)
    reg = TaskAnalysisHookRegistry.instance()
    reg.load_plugin_hooks()
    assert reg.get("good") is not None


def test_reload_plugin_hooks_unregisters_old(tmp_path, monkeypatch):
    hook_dir = tmp_path / "plugins" / "demo" / "hooks"
    _write_module(
        hook_dir,
        "my_hook.py",
        """
        def before_analysis(ctx):
            return {"append": "x"}
        """,
    )
    _patch_dirs(monkeypatch, hook_dir)
    reg = TaskAnalysisHookRegistry.instance()
    reg.load_plugin_hooks()
    assert reg.get("my_hook") is not None
    (hook_dir / "my_hook.py").unlink()
    reg.reload_plugin_hooks()
    assert reg.get("my_hook") is None


def test_plugin_registry_registration_and_revoke(tmp_path, monkeypatch):
    hook_dir = tmp_path / "plugins" / "myplugin" / "hooks"
    _write_module(
        hook_dir,
        "my_hook.py",
        """
        HOOK = {"id": "my_hook"}

        def before_analysis(ctx):
            return {"append": "x"}
        """,
    )
    _patch_dirs(monkeypatch, hook_dir)
    reg = TaskAnalysisHookRegistry.instance()
    reg.load_plugin_hooks()
    plugin_registry = PluginRegistry.instance()
    assert plugin_registry.get_plugin_task_analysis_hooks("myplugin") == ["my_hook"]
    assert plugin_registry.has_plugin("myplugin")
    plugin_registry.set_task_analysis_hook_revoker(reg.unregister_hooks_by_plugin)
    result = plugin_registry.revoke_plugin("myplugin")
    assert result["task_analysis_hooks"] == 1
    assert reg.get("my_hook") is None


# ----------------------------------------------------------------------
# 消费点集成：TaskAnalyzer
# ----------------------------------------------------------------------
class _FakeAgent:
    """最小 Agent 替身：只提供 TaskAnalyzer 依赖的属性。"""

    def __init__(self):
        self.confirm_callback_called = False
        self.user_data = {}
        self.session = type("S", (), {"prompt": ""})()
        self.model = None

    def get_user_data(self, key):
        return self.user_data.get(key)

    def set_user_data(self, key, value):
        self.user_data[key] = value

    def confirm_callback(self, tip, default=True):
        self.confirm_callback_called = True
        return False

    def agent_type(self):
        return "normal"

    def _native_active(self):
        return False

    def get_tool_registry(self):
        return None


def test_trigger_task_analysis_skipped_by_hook():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_skip", lambda ctx: {"skip": True})
    agent = _FakeAgent()
    analyzer = TaskAnalyzer(agent)
    analyzer.trigger_task_analysis()
    assert analyzer._analysis_done is True
    # skip 后不再询问用户
    assert agent.confirm_callback_called is False


def test_trigger_task_analysis_without_hooks_unchanged():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    agent = _FakeAgent()
    analyzer = TaskAnalyzer(agent)
    analyzer.trigger_task_analysis()
    # 默认不询问用户确认，直接进入分析
    assert agent.confirm_callback_called is False
    assert analyzer._analysis_done is True


def test_trigger_task_analysis_confirms_when_configured():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer
    from jarvis.jarvis_utils.config import set_config

    set_config("confirm_task_analysis", True)
    try:
        agent = _FakeAgent()
        analyzer = TaskAnalyzer(agent)
        analyzer.trigger_task_analysis()
        assert agent.confirm_callback_called is True
        assert analyzer._analysis_done is True
    finally:
        set_config("confirm_task_analysis", False)


def test_prepare_analysis_prompt_prompt_replacement():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_prompt", lambda ctx: {"prompt": "PLUGIN PROMPT"})
    agent = _FakeAgent()
    analyzer = TaskAnalyzer(agent)
    analyzer._plugin_hook_result = reg.before_analysis({})
    prompt = analyzer._prepare_analysis_prompt("")
    assert prompt == "PLUGIN PROMPT"


def test_prepare_analysis_prompt_append():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    reg = TaskAnalysisHookRegistry.instance()
    reg.register("h_append", lambda ctx: {"append": "APPENDED"})
    agent = _FakeAgent()
    analyzer = TaskAnalyzer(agent)
    analyzer._plugin_hook_result = reg.before_analysis({})
    prompt = analyzer._prepare_analysis_prompt("")
    assert "APPENDED" in prompt


def test_prepare_analysis_prompt_without_hook_result_unchanged():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    agent = _FakeAgent()
    analyzer = TaskAnalyzer(agent)
    prompt = analyzer._prepare_analysis_prompt("")
    assert "APPENDED" not in prompt
    assert prompt


class _FakeToolRegistry:
    """最小工具注册表替身：按名字集合模拟工具可用性。"""

    def __init__(self, names):
        self._names = set(names)

    def get_tool(self, name):
        return object() if name in self._names else None


class _NativeFakeAgent(_FakeAgent):
    """原生 function calling 激活的 Agent 替身。"""

    def __init__(self, tool_names=("memory", "meta_agent")):
        super().__init__()
        self._tool_names = tool_names

    def _native_active(self):
        return True

    def get_tool_registry(self):
        return _FakeToolRegistry(self._tool_names)


def test_native_prompt_degrades_without_memory_tool():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    agent = _NativeFakeAgent(tool_names=("meta_agent",))
    analyzer = TaskAnalyzer(agent)
    prompt = analyzer._prepare_analysis_prompt("")
    assert "不支持 memory 工具" in prompt
    assert "memory(action=save)" not in prompt


def test_native_prompt_degrades_without_meta_agent():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    agent = _NativeFakeAgent(tool_names=("memory",))
    analyzer = TaskAnalyzer(agent)
    prompt = analyzer._prepare_analysis_prompt("")
    assert "不支持 meta_agent 工具" in prompt
    # 有 memory 工具时仍给出保存说明
    assert "memory(action=save)" in prompt


def test_native_prompt_has_rule_priority_and_batching_constraints():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    agent = _NativeFakeAgent()
    analyzer = TaskAnalyzer(agent)
    prompt = analyzer._prepare_analysis_prompt("")
    assert ".jarvis/rules/` > `.agents/skills/` > `.claude/skills/" in prompt
    assert "一次响应只做一类操作" in prompt
    assert "批量提交" in prompt


def test_default_satisfaction_feedback_is_neutral():
    from jarvis.jarvis_agent.task_analyzer import TaskAnalyzer

    agent = _NativeFakeAgent()
    setattr(agent, "use_analysis", True)
    analyzer = TaskAnalyzer(agent)
    feedback = analyzer.collect_satisfaction_feedback(auto_completed=False)
    assert feedback == "用户未提供满意度反馈。"
    assert "表示满意" not in feedback
