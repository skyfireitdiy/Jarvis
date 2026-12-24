# -*- coding: utf-8 -*-
"""jarvis_utils.config 模块插件功能单元测试"""

import os
import pathlib

import yaml
import pytest

from jarvis.jarvis_utils.config import (
    get_plugin_dirs,
    get_plugin_config,
    get_all_plugin_configs,
    get_replace_map,
    set_global_config_data,
    GLOBAL_CONFIG_DATA,
)
from jarvis.jarvis_utils.utils import _load_plugin_configs
from jarvis.jarvis_utils.utils import _is_api_version_compatible
from jarvis.jarvis_utils import globals as jglobals


@pytest.fixture
def disable_auto_discover(monkeypatch):
    """禁用自动发现功能，避免测试时加载真实的 ~/.jarvis/plugins 目录"""
    monkeypatch.setenv("JARVIS_DISABLE_AUTO_DISCOVER", "1")


class TestGetPluginDirs:
    """测试 get_plugin_dirs 函数"""

    def test_default_empty_list(self):
        """测试默认返回空列表"""
        # 当 GLOBAL_CONFIG_DATA 中没有 plugin_dirs 时，应返回空列表
        try:
            # 清空配置
            if "plugin_dirs" in GLOBAL_CONFIG_DATA:
                del GLOBAL_CONFIG_DATA["plugin_dirs"]
            result = get_plugin_dirs()
            assert result == []
        finally:
            # 恢复原始配置（如果可能）
            pass

    def test_returns_configured_dirs(self):
        """测试返回配置的插件目录"""
        # 当配置了 plugin_dirs 时，应返回配置的列表
        original_value = GLOBAL_CONFIG_DATA.get("plugin_dirs", None)
        try:
            GLOBAL_CONFIG_DATA["plugin_dirs"] = ["/path/to/plugin1", "/path/to/plugin2"]
            result = get_plugin_dirs()
            assert result == ["/path/to/plugin1", "/path/to/plugin2"]
        finally:
            # 恢复原始配置
            if original_value is None:
                GLOBAL_CONFIG_DATA.pop("plugin_dirs", None)
            else:
                GLOBAL_CONFIG_DATA["plugin_dirs"] = original_value


class TestLoadPluginConfigs:
    """测试 _load_plugin_configs 函数"""

    @pytest.fixture(autouse=True)
    def setup(self, disable_auto_discover):
        """为所有测试禁用自动发现"""
        pass

    def test_empty_plugin_dirs(self):
        """测试空插件目录列表"""
        # 当 plugin_dirs 为空时，配置不应改变
        base_config = {"model": "test-model", "plugin_dirs": []}
        result = _load_plugin_configs(base_config)
        assert result == base_config

    def test_single_plugin_loading(self, tmp_path):
        """测试单个插件加载"""
        # 创建临时插件目录和 config.yaml
        plugin_dir = tmp_path / "plugin1"
        plugin_dir.mkdir()

        plugin_config = {"model": "plugin-model", "custom_key": "custom_value"}
        config_file = plugin_dir / "config.yaml"
        with open(config_file, "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 测试加载（model/custom_key 是插件私有字段，应隔离到 plugin_configs）
        base_config = {"plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 私有字段不再污染全局配置顶层，而是隔离到 plugin_configs.<plugin_name>
        assert "model" not in result
        assert "custom_key" not in result
        assert result["plugin_configs"]["plugin1"]["model"] == "plugin-model"
        assert result["plugin_configs"]["plugin1"]["custom_key"] == "custom_value"
        assert str(plugin_dir) in result["plugin_dirs"]  # plugin_dirs 保持不变

    def test_multiple_plugins_loading(self, tmp_path):
        """测试多个插件加载"""
        # 创建两个临时插件目录
        plugin_dir1 = tmp_path / "plugin1"
        plugin_dir1.mkdir()
        plugin_config1 = {"model": "plugin1-model", "key1": "value1"}
        with open(plugin_dir1 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config1, f)

        plugin_dir2 = tmp_path / "plugin2"
        plugin_dir2.mkdir()
        plugin_config2 = {"model": "plugin2-model", "key2": "value2"}
        with open(plugin_dir2 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config2, f)

        # 测试加载（model/key1/key2 是插件私有字段，应隔离到各自的 plugin_configs）
        base_config = {"plugin_dirs": [str(plugin_dir1), str(plugin_dir2)]}
        result = _load_plugin_configs(base_config)

        # 私有字段按插件名隔离，互不覆盖、不污染全局顶层
        assert "model" not in result
        assert "key1" not in result
        assert "key2" not in result
        assert result["plugin_configs"]["plugin1"]["model"] == "plugin1-model"
        assert result["plugin_configs"]["plugin2"]["model"] == "plugin2-model"
        assert result["plugin_configs"]["plugin1"]["key1"] == "value1"
        assert result["plugin_configs"]["plugin2"]["key2"] == "value2"

    def test_nonexistent_plugin_dir(self, tmp_path):
        """测试不存在的插件目录"""
        # 插件目录不存在时应警告但不报错
        nonexistent_dir = tmp_path / "nonexistent"
        base_config = {"model": "base-model", "plugin_dirs": [str(nonexistent_dir)]}

        # 应该不抛出异常
        result = _load_plugin_configs(base_config)

        # 配置应保持不变（除了 plugin_dirs）
        assert result["model"] == "base-model"

    def test_missing_config_yaml(self, tmp_path):
        """测试缺少 config.yaml 的插件目录"""
        # 创建插件目录但不创建 config.yaml
        plugin_dir = tmp_path / "plugin_no_config"
        plugin_dir.mkdir()

        base_config = {"model": "base-model", "plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 配置应保持不变
        assert result["model"] == "base-model"

    def test_invalid_yaml_format(self, tmp_path):
        """测试无效的 YAML 文件"""
        # 创建插件目录和无效的 config.yaml
        plugin_dir = tmp_path / "plugin_invalid"
        plugin_dir.mkdir()

        config_file = plugin_dir / "config.yaml"
        with open(config_file, "w", encoding="utf-8") as f:
            f.write("invalid: yaml: content: [")  # 无效的 YAML

        base_config = {"model": "base-model", "plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 配置应保持不变（加载失败）
        assert result["model"] == "base-model"

    def test_relative_path_resolution(self, tmp_path):
        """测试相对路径解析"""
        # 创建插件目录
        plugin_dir = tmp_path / "plugin_relative"
        plugin_dir.mkdir()

        plugin_config = {"custom_key": "relative_value"}
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 使用相对路径（相对于配置文件所在目录）
        # 配置文件目录为 tmp_path，相对路径为 'plugin_relative'
        base_config = {"plugin_dirs": ["plugin_relative"]}
        result = _load_plugin_configs(base_config, str(tmp_path))

        # 验证相对路径正确解析（私有字段隔离到 plugin_configs）
        assert (
            result["plugin_configs"]["plugin_relative"]["custom_key"]
            == "relative_value"
        )


class TestEffectiveScope:
    """测试 _load_plugin_configs 的 effective_scope 生效范围过滤"""

    @pytest.fixture(autouse=True)
    def setup(self, disable_auto_discover):
        """为所有测试禁用自动发现"""
        pass

    @pytest.fixture
    def make_plugin(self, tmp_path):
        """创建带指定 config 的插件目录，返回 (plugin_dir, config)"""

        def _make(name, config):
            plugin_dir = tmp_path / name
            plugin_dir.mkdir()
            with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
                yaml.dump(config, f)
            return plugin_dir

        return _make

    def test_default_no_scope_all_effective(self, tmp_path, make_plugin):
        """未声明 effective_scope 时在所有节点/角色下均生效（向后兼容）"""
        plugin_dir = make_plugin(
            "plugin_default",
            {"mcp": [{"type": "stdio", "name": "default-mcp", "command": "npx"}]},
        )
        base_config = {"plugin_dirs": [str(plugin_dir)]}

        for node_mode, agent_role in [
            ("master", "gateway"),
            ("child", "agent"),
            ("child", "code_agent"),
        ]:
            jglobals.node_mode = node_mode
            jglobals.agent_role = agent_role
            result = _load_plugin_configs(base_config)
            mcp_names = [item["name"] for item in result["mcp"]]
            assert mcp_names == ["default-mcp"], (node_mode, agent_role)

    def test_nodes_filter(self, tmp_path, make_plugin):
        """nodes 限定仅 master 时，child 节点不生效"""
        plugin_dir = make_plugin(
            "plugin_master_only",
            {
                "effective_scope": {"nodes": ["master"]},
                "mcp": [{"type": "stdio", "name": "master-mcp", "command": "npx"}],
            },
        )
        base_config = {"plugin_dirs": [str(plugin_dir)]}

        jglobals.node_mode = "master"
        jglobals.agent_role = "agent"
        result = _load_plugin_configs(base_config)
        assert [i["name"] for i in result["mcp"]] == ["master-mcp"]

        jglobals.node_mode = "child"
        jglobals.agent_role = "agent"
        result = _load_plugin_configs(base_config)
        assert "mcp" not in result

    def test_roles_filter(self, tmp_path, make_plugin):
        """roles 限定仅 gateway 时，agent/code_agent 进程不生效"""
        plugin_dir = make_plugin(
            "plugin_gateway_only",
            {
                "effective_scope": {"roles": ["gateway"]},
                "mcp": [{"type": "stdio", "name": "gw-mcp", "command": "npx"}],
            },
        )
        base_config = {"plugin_dirs": [str(plugin_dir)]}

        jglobals.node_mode = "master"
        jglobals.agent_role = "gateway"
        result = _load_plugin_configs(base_config)
        assert [i["name"] for i in result["mcp"]] == ["gw-mcp"]

        for role in ["agent", "code_agent"]:
            jglobals.agent_role = role
            result = _load_plugin_configs(base_config)
            assert "mcp" not in result, role

    def test_nodes_roles_combination(self, tmp_path, make_plugin):
        """nodes 与 roles 组合限定，须同时满足才生效"""
        plugin_dir = make_plugin(
            "plugin_combined",
            {
                "effective_scope": {"nodes": ["master"], "roles": ["code_agent"]},
                "mcp": [{"type": "stdio", "name": "comb-mcp", "command": "npx"}],
            },
        )
        base_config = {"plugin_dirs": [str(plugin_dir)]}

        # 同时满足：master + code_agent → 生效
        jglobals.node_mode = "master"
        jglobals.agent_role = "code_agent"
        result = _load_plugin_configs(base_config)
        assert [i["name"] for i in result["mcp"]] == ["comb-mcp"]

        # 仅满足其一 → 不生效
        jglobals.node_mode = "master"
        jglobals.agent_role = "agent"
        assert "mcp" not in _load_plugin_configs(base_config)

        jglobals.node_mode = "child"
        jglobals.agent_role = "code_agent"
        assert "mcp" not in _load_plugin_configs(base_config)

    def test_filtered_plugin_not_merged_not_kept(self, tmp_path, make_plugin):
        """被过滤插件：不合并扩展点、不保留私有配置、不登记 PluginRegistry"""
        plugin_dir = make_plugin(
            "plugin_filtered",
            {
                "effective_scope": {"nodes": ["child"]},
                "mcp": [{"type": "stdio", "name": "filtered-mcp", "command": "npx"}],
                "code_agent_tools": True,
                "custom_key": "custom_value",
            },
        )
        base_config = {"plugin_dirs": [str(plugin_dir)]}

        from jarvis.jarvis_tools.plugin_registry import PluginRegistry

        registry = PluginRegistry.instance()
        registry.clear()

        jglobals.node_mode = "master"
        jglobals.agent_role = "agent"
        result = _load_plugin_configs(base_config)

        # 扩展点不合并进全局配置
        assert "mcp" not in result
        # 私有配置不保留
        assert "plugin_filtered" not in result.get("plugin_configs", {})
        # 不登记 PluginRegistry
        assert "plugin_filtered" not in registry.get_code_agent_tool_plugins()

    def test_matched_plugin_normal_merge(self, tmp_path, make_plugin):
        """匹配的插件正常合并扩展点并保留私有配置"""
        plugin_dir = make_plugin(
            "plugin_matched",
            {
                "effective_scope": {"nodes": ["master"], "roles": ["agent"]},
                "mcp": [{"type": "stdio", "name": "ok-mcp", "command": "npx"}],
                "custom_key": "custom_value",
            },
        )
        base_config = {"plugin_dirs": [str(plugin_dir)]}

        jglobals.node_mode = "master"
        jglobals.agent_role = "agent"
        result = _load_plugin_configs(base_config)

        assert [i["name"] for i in result["mcp"]] == ["ok-mcp"]
        assert result["plugin_configs"]["plugin_matched"]["custom_key"] == "custom_value"


class TestConfigPriority:
    """测试配置优先级"""

    @pytest.fixture(autouse=True)
    def setup(self, disable_auto_discover):
        """为所有测试禁用自动发现"""
        pass

    def test_project_config_priority_over_plugin(self, tmp_path):
        """测试项目配置不会被插件私有字段覆盖"""
        # 创建插件
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        plugin_config = {"model": "plugin-model", "plugin_only_key": "plugin_value"}
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置（base_config）
        base_config = {"model": "project-model", "plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 插件私有字段隔离到 plugin_configs，不会覆盖项目配置
        assert result["model"] == "project-model"  # 项目配置保留
        assert "plugin_only_key" not in result  # 插件私有字段不进全局顶层
        assert result["plugin_configs"]["plugin"]["model"] == "plugin-model"
        assert result["plugin_configs"]["plugin"]["plugin_only_key"] == "plugin_value"

    def test_multiple_plugins_priority(self, tmp_path):
        """测试多个插件的私有字段按插件名隔离（互不覆盖）"""
        # 创建两个插件
        plugin_dir1 = tmp_path / "plugin1"
        plugin_dir1.mkdir()
        with open(plugin_dir1 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"key": "value1"}, f)

        plugin_dir2 = tmp_path / "plugin2"
        plugin_dir2.mkdir()
        with open(plugin_dir2 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"key": "value2"}, f)

        # 按顺序加载
        base_config = {"plugin_dirs": [str(plugin_dir1), str(plugin_dir2)]}
        result = _load_plugin_configs(base_config)

        # 同名私有字段按插件名隔离，后加载的不会覆盖前面的
        assert "key" not in result
        assert result["plugin_configs"]["plugin1"]["key"] == "value1"
        assert result["plugin_configs"]["plugin2"]["key"] == "value2"

    def test_deep_merge_nested_dict(self, tmp_path):
        """测试嵌套字典私有字段隔离（项目配置不受影响）"""
        # 创建插件
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        # 插件配置
        plugin_config = {
            "llm": {"model": "plugin-model", "plugin_only_key": "plugin_value"}
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置包含嵌套字典
        base_config = {
            "llm": {"model": "project-model", "temperature": 0.7, "max_tokens": 2000},
            "plugin_dirs": [str(plugin_dir)],
        }
        result = _load_plugin_configs(base_config)

        # 插件私有 llm 字段隔离，项目配置的 llm 不受影响
        assert result["llm"] == {
            "model": "project-model",
            "temperature": 0.7,
            "max_tokens": 2000,
        }
        assert result["plugin_configs"]["plugin"]["llm"]["model"] == "plugin-model"
        assert (
            result["plugin_configs"]["plugin"]["llm"]["plugin_only_key"]
            == "plugin_value"
        )

    def test_deep_merge_multiple_levels(self, tmp_path):
        """测试多级嵌套字典私有字段隔离"""
        # 创建插件
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        plugin_config = {
            "level1": {
                "level2": {"level3_key": "plugin-value", "plugin_only": "plugin_data"}
            }
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置有多级嵌套
        base_config = {
            "level1": {
                "level1_key": "project-value",
                "level2": {
                    "level2_key": "project-value",
                    "level3_key": "project-value",
                },
            },
            "plugin_dirs": [str(plugin_dir)],
        }
        result = _load_plugin_configs(base_config)

        # 插件私有 level1 隔离，项目配置的 level1 不受影响
        assert result["level1"]["level1_key"] == "project-value"
        assert result["level1"]["level2"]["level2_key"] == "project-value"
        assert result["level1"]["level2"]["level3_key"] == "project-value"
        assert "plugin_only" not in result["level1"]["level2"]
        assert (
            result["plugin_configs"]["plugin"]["level1"]["level2"]["level3_key"]
            == "plugin-value"
        )
        assert (
            result["plugin_configs"]["plugin"]["level1"]["level2"]["plugin_only"]
            == "plugin_data"
        )

    def test_deep_merge_list_append(self, tmp_path):
        """测试扩展点列表追加合并 + 私有列表隔离"""
        # 创建插件
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        plugin_config = {
            "tool_load_dirs": ["/plugin/tools"],  # 扩展点：合并进全局
            "methodology_dirs": ["/plugin/methods"],  # 私有：隔离
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置包含列表
        base_config = {
            "tool_load_dirs": ["/project/tools"],
            "methodology_dirs": ["/project/methods"],
            "plugin_dirs": [str(plugin_dir)],
        }
        result = _load_plugin_configs(base_config)

        # 扩展点 tool_load_dirs 追加合并；私有 methodology_dirs 隔离
        assert result["tool_load_dirs"] == ["/project/tools", "/plugin/tools"]
        assert result["methodology_dirs"] == ["/project/methods"]  # 项目私有保留
        assert result["plugin_configs"]["plugin"]["methodology_dirs"] == [
            "/plugin/methods"
        ]

    def test_plugin_mcp_merged_into_global_mcp(self, tmp_path):
        """测试插件 mcp 扩展点被合并进全局 mcp 列表"""
        # 创建插件，声明 mcp 扩展点
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        plugin_config = {
            "mcp": [
                {
                    "type": "stdio",
                    "name": "plugin-mcp",
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-filesystem"],
                }
            ]
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置本身有 mcp 列表
        base_config = {
            "mcp": [{"type": "sse", "name": "project-mcp", "base_url": "http://x"}],
            "plugin_dirs": [str(plugin_dir)],
        }
        result = _load_plugin_configs(base_config)

        # 插件 mcp 合并进全局 mcp（项目列表在前、插件列表在后）
        mcp_names = [item["name"] for item in result["mcp"]]
        assert mcp_names == ["project-mcp", "plugin-mcp"]

    def test_multiple_plugins_mcp_merge(self, tmp_path):
        """测试多个插件各自声明 mcp 互不冲突、全部合并"""
        plugin_dir1 = tmp_path / "plugin1"
        plugin_dir1.mkdir()
        with open(plugin_dir1 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {"mcp": [{"type": "stdio", "name": "mcp1", "command": "cmd1"}]},
                f,
            )

        plugin_dir2 = tmp_path / "plugin2"
        plugin_dir2.mkdir()
        with open(plugin_dir2 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {"mcp": [{"type": "stdio", "name": "mcp2", "command": "cmd2"}]},
                f,
            )

        base_config = {"plugin_dirs": [str(plugin_dir1), str(plugin_dir2)]}
        result = _load_plugin_configs(base_config)

        # 后加载的插件列表在前（与 _deep_merge 列表追加语义一致）
        mcp_names = [item["name"] for item in result["mcp"]]
        assert mcp_names == ["mcp2", "mcp1"]

    def test_plugin_lsp_merged_into_global_languages(self, tmp_path):
        """测试插件 lsp 扩展点按语言深度合并进全局 lsp.languages"""
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        plugin_config = {
            "lsp": {
                "languages": {
                    "python": {
                        "command": "pyright-langserver",
                        "args": ["--stdio"],
                        "file_extensions": [".py"],
                    }
                }
            }
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置本身有 lsp.languages（含另一语言）
        base_config = {
            "lsp": {
                "languages": {
                    "go": {"command": "gopls", "file_extensions": [".go"]}
                }
            },
            "plugin_dirs": [str(plugin_dir)],
        }
        result = _load_plugin_configs(base_config)

        # 插件 python 语言合并进全局，项目 go 语言保留
        assert result["lsp"]["languages"]["go"]["command"] == "gopls"
        assert (
            result["lsp"]["languages"]["python"]["command"]
            == "pyright-langserver"
        )
        assert result["lsp"]["languages"]["python"]["args"] == ["--stdio"]
        assert result["lsp"]["languages"]["python"]["file_extensions"] == [".py"]

    def test_multiple_plugins_lsp_different_languages(self, tmp_path):
        """测试多个插件声明不同语言互不覆盖、全部合并"""
        plugin_dir1 = tmp_path / "plugin1"
        plugin_dir1.mkdir()
        with open(plugin_dir1 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "lsp": {
                        "languages": {
                            "python": {"command": "pyright-langserver"}
                        }
                    }
                },
                f,
            )

        plugin_dir2 = tmp_path / "plugin2"
        plugin_dir2.mkdir()
        with open(plugin_dir2 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "lsp": {
                        "languages": {
                            "rust": {"command": "rust-analyzer"}
                        }
                    }
                },
                f,
            )

        base_config = {"plugin_dirs": [str(plugin_dir1), str(plugin_dir2)]}
        result = _load_plugin_configs(base_config)

        languages = result["lsp"]["languages"]
        assert languages["python"]["command"] == "pyright-langserver"
        assert languages["rust"]["command"] == "rust-analyzer"

    def test_multiple_plugins_lsp_same_language_merge(self, tmp_path):
        """测试多个插件声明同一语言时按语言深度合并、列表字段追加"""
        plugin_dir1 = tmp_path / "plugin1"
        plugin_dir1.mkdir()
        with open(plugin_dir1 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "lsp": {
                        "languages": {
                            "python": {
                                "command": "pyright-langserver",
                                "file_extensions": [".py"],
                            }
                        }
                    }
                },
                f,
            )

        plugin_dir2 = tmp_path / "plugin2"
        plugin_dir2.mkdir()
        with open(plugin_dir2 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "lsp": {
                        "languages": {
                            "python": {
                                "command": "pylsp",
                                "root_markers": ["pyproject.toml"],
                            }
                        }
                    }
                },
                f,
            )

        base_config = {"plugin_dirs": [str(plugin_dir1), str(plugin_dir2)]}
        result = _load_plugin_configs(base_config)

        # 后加载插件（plugin2）的 command 覆盖前者；列表字段追加合并
        python_lang = result["lsp"]["languages"]["python"]
        assert python_lang["command"] == "pylsp"
        assert python_lang["file_extensions"] == [".py"]
        assert python_lang["root_markers"] == ["pyproject.toml"]

    def test_is_api_version_compatible(self):
        """测试接口版本兼容性判断"""
        # 兼容：声明版本 <= 当前支持版本
        assert _is_api_version_compatible("1.0") is True
        assert _is_api_version_compatible("1.5") is True
        # 不兼容：声明更高 major
        assert _is_api_version_compatible("2.0") is False
        assert _is_api_version_compatible("3.1") is False
        # 无法解析的版本号视为兼容（不阻断加载）
        assert _is_api_version_compatible("abc") is True
        assert _is_api_version_compatible("") is True

    def test_plugin_api_version_compatible_loads(self, tmp_path, capsys):
        """测试插件声明兼容的 api_version 时正常加载、无警告"""
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {"api_version": "1.0", "tool_load_dirs": ["/plugin/tools"]}, f
            )

        result = _load_plugin_configs({"plugin_dirs": [str(plugin_dir)]})
        assert result["tool_load_dirs"] == ["/plugin/tools"]
        # 不兼容警告不应出现
        out = capsys.readouterr().out
        assert "接口版本" not in out

    def test_plugin_api_version_incompatible_warns(self, tmp_path, capsys):
        """测试插件声明更高 api_version 时降级警告但仍加载"""
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {"api_version": "2.0", "tool_load_dirs": ["/plugin/tools"]}, f
            )

        result = _load_plugin_configs({"plugin_dirs": [str(plugin_dir)]})
        # 仍正常加载（降级而非拒绝）
        assert result["tool_load_dirs"] == ["/plugin/tools"]
        out = capsys.readouterr().out
        assert "接口版本" in out
        assert "2.0" in out

    def test_deep_mixed_types(self, tmp_path):
        """测试混合类型：扩展点合并 + 私有字段隔离"""
        # 创建插件
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        plugin_config = {
            "llm": {
                "model": "plugin-model",
                "plugin_key": "plugin_val",
            },  # 私有字典：隔离
            "tool_load_dirs": ["/plugin/tools"],  # 扩展点：追加合并
            "execute_tool_confirm": True,  # 私有标量：隔离
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        # 项目配置
        base_config = {
            "llm": {"model": "project-model", "temperature": 0.7},
            "tool_load_dirs": ["/project/tools"],
            "execute_tool_confirm": False,
            "plugin_dirs": [str(plugin_dir)],
        }
        result = _load_plugin_configs(base_config)

        # 项目配置的 llm/execute_tool_confirm 不受插件影响
        assert result["llm"]["model"] == "project-model"
        assert result["llm"]["temperature"] == 0.7
        assert "plugin_key" not in result["llm"]
        # 扩展点 tool_load_dirs 追加合并
        assert result["tool_load_dirs"] == ["/project/tools", "/plugin/tools"]
        assert result["execute_tool_confirm"] is False
        # 插件私有字段隔离
        assert result["plugin_configs"]["plugin"]["llm"]["model"] == "plugin-model"
        assert result["plugin_configs"]["plugin"]["llm"]["plugin_key"] == "plugin_val"
        assert result["plugin_configs"]["plugin"]["execute_tool_confirm"] is True

    def test_plugin_dirs_not_list(self):
        """测试 plugin_dirs 格式错误（非列表类型）"""
        # plugin_dirs 为字符串而非列表
        base_config = {"model": "test-model", "plugin_dirs": "/invalid/path"}
        result = _load_plugin_configs(base_config)

        # 应返回原配置并输出警告
        assert result["model"] == "test-model"
        assert result["plugin_dirs"] == "/invalid/path"

    def test_plugin_dir_item_not_str(self, tmp_path):
        """测试插件目录路径格式错误（非字符串类型）"""
        # 创建有效插件
        valid_plugin_dir = tmp_path / "valid_plugin"
        valid_plugin_dir.mkdir()
        with open(valid_plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"valid_key": "valid_value"}, f)

        # plugin_dirs 包含非字符串元素（数字）
        base_config = {
            "model": "test-model",
            "plugin_dirs": [123, str(valid_plugin_dir)],  # 第一个无效，第二个有效
        }
        result = _load_plugin_configs(base_config)

        # 应跳过无效项，加载有效项
        assert result["model"] == "test-model"
        assert result["plugin_configs"]["valid_plugin"]["valid_key"] == "valid_value"

    def test_plugin_dir_template_variable(self, tmp_path):
        """测试插件配置中的 {{plugin_dir}} 模板变量"""
        # 创建临时插件目录
        plugin_dir = tmp_path / "my_plugin"
        plugin_dir.mkdir()

        # 创建包含 {{plugin_dir}} 变量的配置文件
        config_content = """model: plugin-model
tool_load_dirs:
  - {{plugin_dir}}/tools
data_path: {{plugin_dir}}/data
"""
        config_file = plugin_dir / "config.yaml"
        with open(config_file, "w", encoding="utf-8") as f:
            f.write(config_content)

        # 测试加载
        base_config = {"plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 验证模板变量已正确渲染：扩展点 tool_load_dirs 进全局，私有字段隔离
        expected_path = str(plugin_dir)
        assert result["tool_load_dirs"] == [f"{expected_path}/tools"]
        assert "model" not in result
        assert "data_path" not in result
        assert result["plugin_configs"]["my_plugin"]["model"] == "plugin-model"
        assert (
            result["plugin_configs"]["my_plugin"]["data_path"]
            == f"{expected_path}/data"
        )

    def test_plugin_dir_template_in_nested_dict(self, tmp_path):
        """测试嵌套字典中的 {{plugin_dir}} 模板变量"""
        # 创建临时插件目录
        plugin_dir = tmp_path / "nested_plugin"
        plugin_dir.mkdir()

        # 创建包含嵌套字典的配置文件
        config_content = """model: plugin-model
llm:
  model: nested-model
  cache_dir: {{plugin_dir}}/cache
  tools:
    path: {{plugin_dir}}/tools
"""
        config_file = plugin_dir / "config.yaml"
        with open(config_file, "w", encoding="utf-8") as f:
            f.write(config_content)

        # 测试加载
        base_config = {"plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 私有字段隔离到 plugin_configs，模板变量已正确渲染
        expected_path = str(plugin_dir)
        assert "llm" not in result
        assert "model" not in result
        assert (
            result["plugin_configs"]["nested_plugin"]["llm"]["cache_dir"]
            == f"{expected_path}/cache"
        )
        assert (
            result["plugin_configs"]["nested_plugin"]["llm"]["tools"]["path"]
            == f"{expected_path}/tools"
        )

    def test_plugin_dir_template_multiple_occurrences(self, tmp_path):
        """测试配置中多次使用 {{plugin_dir}} 模板变量"""
        # 创建临时插件目录
        plugin_dir = tmp_path / "multi_plugin"
        plugin_dir.mkdir()

        # 创建多次使用 {{plugin_dir}} 的配置文件
        config_content = """model: plugin-model
path1: {{plugin_dir}}/path1
path2: {{plugin_dir}}/path2
path3: {{plugin_dir}}/path3
"""
        config_file = plugin_dir / "config.yaml"
        with open(config_file, "w", encoding="utf-8") as f:
            f.write(config_content)

        # 测试加载
        base_config = {"plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # 私有字段隔离到 plugin_configs，所有模板变量都已正确渲染
        expected_path = str(plugin_dir)
        assert "path1" not in result
        assert (
            result["plugin_configs"]["multi_plugin"]["path1"]
            == f"{expected_path}/path1"
        )
        assert (
            result["plugin_configs"]["multi_plugin"]["path2"]
            == f"{expected_path}/path2"
        )
        assert (
            result["plugin_configs"]["multi_plugin"]["path3"]
            == f"{expected_path}/path3"
        )

def _make_git_repo(path, config_content: str, branch: str = "main"):
    """在 path 下创建一个本地 git 仓库，写入 config.yaml 并提交。

    返回仓库目录路径。用于测试 install_plugin 的 git 安装路径。
    """
    import subprocess

    path = pathlib.Path(path)
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.yaml").write_text(config_content, encoding="utf-8")

    def _git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=str(path),
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )

    _git("init", "-q")
    _git("checkout", "-q", "-b", branch)
    _git("add", "-A")
    _git("commit", "-q", "-m", "init")
    return path


def _git_repo_url(repo_path) -> str:
    """返回本地 git 仓库的 file:// 克隆地址。"""
    return f"file://{repo_path}"


class TestInstallPlugin:
    """测试 install_plugin 函数（git 来源，Issue #213）"""

    def test_install_from_git_repo(self, tmp_path, monkeypatch):
        """测试从 git 仓库安装插件，保留 .git 元数据并记录来源"""
        from jarvis.jarvis_agent.utils import install_plugin

        # 创建本地 git 仓库插件源
        config_content = """name: test-plugin
model: plugin-model
tool_load_dirs:
  - '{{plugin_dir}}/tools'
"""
        repo = _make_git_repo(tmp_path / "my_plugin", config_content)

        # Mock 数据目录到临时目录
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 安装插件（git 来源）
        result = install_plugin(_git_repo_url(repo))

        # 验证安装成功
        assert result is True
        target_dir = test_data_dir / "plugins" / "test-plugin"
        assert target_dir.exists()
        assert (target_dir / "config.yaml").exists()
        # 保留 .git 元数据（供更新检测/升级）
        assert (target_dir / ".git").exists()
        # 记录来源与分支
        assert (target_dir / ".source").exists()
        assert (target_dir / ".git-branch").read_text(encoding="utf-8") == "main"
        # 元数据文件应被加入 .git/info/exclude，不出现在插件仓库的 git status 中
        exclude_text = (target_dir / ".git" / "info" / "exclude").read_text(
            encoding="utf-8"
        )
        exclude_lines = {line.strip() for line in exclude_text.splitlines()}
        assert ".source" in exclude_lines
        assert ".git-branch" in exclude_lines
        import subprocess as _sp

        status = _sp.run(
            ["git", "status", "--porcelain"],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
        ).stdout
        assert ".source" not in status
        assert ".git-branch" not in status

    def test_install_from_local_directory(self, tmp_path, monkeypatch):
        """本地目录（无 .git）安装成功，建立软链接（Issue #213）"""
        from jarvis.jarvis_agent.utils import install_plugin

        plugin_source = tmp_path / "plain_dir"
        plugin_source.mkdir()
        (plugin_source / "config.yaml").write_text(
            "name: plain\nversion: 1.0\n", encoding="utf-8"
        )

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        result = install_plugin(str(plugin_source))
        assert result is True
        target_dir = test_data_dir / "plugins" / "plain"
        assert target_dir.exists()
        assert target_dir.is_symlink()
        # 软链接安装不写 .source（避免跟随链接污染源码目录）
        assert not (target_dir / ".source").exists()

    def test_install_from_git_repo_default_branch_master(self, tmp_path, monkeypatch):
        """本地 git 仓库默认分支为 master（无 remote）时安装成功。

        回归：未显式指定分支时不应硬编码 main，否则默认分支非 main 的
        本地仓库会报 "Remote branch main not found in upstream origin"。
        """
        from jarvis.jarvis_agent.utils import install_plugin, _read_plugin_branch

        config_content = """name: master-branch-plugin
version: 1.0.0
"""
        repo = _make_git_repo(tmp_path / "master_plugin", config_content, branch="master")

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        result = install_plugin(str(repo))
        assert result is True
        target_dir = test_data_dir / "plugins" / "master-branch-plugin"
        assert target_dir.exists()
        assert (target_dir / "config.yaml").exists()
        # 保留 .git 元数据，且记录的实际分支为 master（而非硬编码 main）
        assert (target_dir / ".git").exists()
        assert _read_plugin_branch(target_dir) == "master"

    def test_install_reject_http_non_git_url(self, tmp_path, monkeypatch):
        """http(s) 链接仅支持 git 仓库，非 git 的 http 下载链接被拒绝（Issue #213）"""
        from jarvis.jarvis_agent.utils import install_plugin

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 普通 http 下载链接（非 git 仓库）应被拒绝
        result = install_plugin("https://example.com/plugin.zip")
        assert result is False

    def test_install_from_directory(self, tmp_path, monkeypatch):
        """测试从目录安装插件"""
        from jarvis.jarvis_agent.utils import install_plugin

        # 创建临时插件目录
        plugin_source = tmp_path / "my_plugin"
        plugin_source.mkdir()

        # 创建插件配置文件
        config_content = """name: test-plugin
model: plugin-model
tool_load_dirs:
  - '{{plugin_dir}}/tools'
"""
        with open(plugin_source / "config.yaml", "w", encoding="utf-8") as f:
            f.write(config_content)

        # Mock 数据目录到临时目录
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 安装插件
        result = install_plugin(str(plugin_source))

        # 验证安装成功
        assert result is True
        # 插件名从 config.yaml 的 name 字段读取
        assert (test_data_dir / "plugins" / "test-plugin").exists()
        assert (test_data_dir / "plugins" / "test-plugin" / "config.yaml").exists()

    def test_install_from_zip(self, tmp_path, monkeypatch):
        """测试从 zip 文件安装插件"""
        import zipfile
        from jarvis.jarvis_agent.utils import install_plugin

        # 创建临时插件目录
        plugin_source = tmp_path / "zip_plugin"
        plugin_source.mkdir()

        config_content = "name: zip-plugin\nmodel: zip-model\n"
        with open(plugin_source / "config.yaml", "w", encoding="utf-8") as f:
            f.write(config_content)

        # 创建 zip 文件
        zip_file = tmp_path / "plugin.zip"
        with zipfile.ZipFile(zip_file, "w") as zf:
            zf.write(plugin_source / "config.yaml", "config.yaml")

        # Mock 数据目录
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 安装插件
        result = install_plugin(str(zip_file))

        # 验证安装成功
        assert result is True
        assert (test_data_dir / "plugins" / "zip-plugin").exists()

    def test_install_from_directory_creates_symlink(self, tmp_path, monkeypatch):
        """本地目录安装建立软链接而非复制（Issue #95）"""
        import os
        from jarvis.jarvis_agent.utils import install_plugin

        plugin_source = tmp_path / "linked_plugin"
        plugin_source.mkdir()
        with open(plugin_source / "config.yaml", "w", encoding="utf-8") as f:
            f.write("name: linked-plugin\nversion: 1.0\n")

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        result = install_plugin(str(plugin_source))
        assert result is True

        target_dir = test_data_dir / "plugins" / "linked-plugin"
        assert target_dir.is_symlink()
        assert os.path.realpath(target_dir) == str(plugin_source)
        # 软链接安装不写 .source（避免跟随链接污染源码目录）
        assert not (target_dir / ".source").exists()

    def test_install_from_directory_updates_take_effect(self, tmp_path, monkeypatch):
        """本地源码更新后经软链接立即生效（Issue #95）"""
        from jarvis.jarvis_agent.utils import install_plugin

        plugin_source = tmp_path / "live_plugin"
        plugin_source.mkdir()
        config_path = plugin_source / "config.yaml"
        config_path.write_text("name: live-plugin\nversion: 1.0\n", encoding="utf-8")

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(str(plugin_source)) is True
        target_dir = test_data_dir / "plugins" / "live-plugin"

        # 修改本地源码，经软链接应读到新内容（无需重装）
        config_path.write_text("name: live-plugin\nversion: 2.0\n", encoding="utf-8")
        content = (target_dir / "config.yaml").read_text(encoding="utf-8")
        assert "version: 2.0" in content

    def test_install_overwrite_symlink_preserves_source(self, tmp_path, monkeypatch):
        """覆盖软链接安装时不报错且不删本地源码（Issue #95）"""
        from jarvis.jarvis_agent.utils import install_plugin

        plugin_source = tmp_path / "ow_plugin"
        plugin_source.mkdir()
        with open(plugin_source / "config.yaml", "w", encoding="utf-8") as f:
            f.write("name: ow-plugin\nversion: 1.0\n")

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(str(plugin_source)) is True
        target_dir = test_data_dir / "plugins" / "ow-plugin"
        assert target_dir.is_symlink()

        # 强制覆盖安装：不报错，软链接被替换，本地源码仍在
        assert install_plugin(str(plugin_source), force=True) is True
        assert target_dir.is_symlink()
        assert plugin_source.exists()
        assert (plugin_source / "config.yaml").exists()

    def test_uninstall_symlink_preserves_source(self, tmp_path, monkeypatch):
        """卸载软链接安装的插件只删链接不删本地源码（Issue #95）"""
        from jarvis.jarvis_agent.utils import install_plugin, uninstall_plugin

        plugin_source = tmp_path / "unlink_plugin"
        plugin_source.mkdir()
        with open(plugin_source / "config.yaml", "w", encoding="utf-8") as f:
            f.write("name: unlink-plugin\nversion: 1.0\n")

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(str(plugin_source)) is True
        target_dir = test_data_dir / "plugins" / "unlink-plugin"
        assert target_dir.is_symlink()

        assert uninstall_plugin("unlink-plugin") is True
        # 软链接已删除，本地源码目录仍完整存在
        assert not target_dir.exists()
        assert plugin_source.exists()
        assert (plugin_source / "config.yaml").exists()

    def test_install_from_zip_is_copy(self, tmp_path, monkeypatch):
        """压缩包安装仍是真实目录复制（非软链接）"""
        import zipfile
        from jarvis.jarvis_agent.utils import install_plugin

        plugin_source = tmp_path / "zip_plugin_copy"
        plugin_source.mkdir()
        with open(plugin_source / "config.yaml", "w", encoding="utf-8") as f:
            f.write("name: zip-plugin-copy\nversion: 1.0\n")

        zip_file = tmp_path / "plugin_copy.zip"
        with zipfile.ZipFile(zip_file, "w") as zf:
            zf.write(plugin_source / "config.yaml", "config.yaml")

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(str(zip_file)) is True
        target_dir = test_data_dir / "plugins" / "zip-plugin-copy"
        assert target_dir.exists()
        assert not target_dir.is_symlink()
        assert (target_dir / "config.yaml").exists()

    def test_install_missing_config_yaml(self, tmp_path, monkeypatch):
        """测试安装缺少 config.yaml 的插件"""
        from jarvis.jarvis_agent.utils import install_plugin

        # 创建 git 仓库（无 config.yaml）
        repo = _make_git_repo(
            tmp_path / "invalid_plugin", "# not a plugin\n"
        )
        # 删除 config.yaml，只留 readme
        (repo / "config.yaml").unlink()
        (repo / "readme.txt").write_text("not a plugin", encoding="utf-8")
        # 重新提交
        import subprocess
        subprocess.run(["git", "add", "-A"], cwd=str(repo), capture_output=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "no config"],
            cwd=str(repo),
            capture_output=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 安装插件应失败
        result = install_plugin(_git_repo_url(repo))
        assert result is False

    def test_install_auto_install_plugin_dep_with_url(self, tmp_path, monkeypatch):
        """测试依赖插件缺失但带 url 时自动安装（git 来源）"""
        from jarvis.jarvis_agent import utils

        # 主插件依赖 depA（带 url + branch）
        config_content = """name: main-plugin
model: plugin-model
dependencies:
  plugins:
    depA:
      url: https://github.com/owner/repoA
      branch: main
"""
        repo = _make_git_repo(tmp_path / "main_plugin", config_content)

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        calls = {}
        orig_install = utils.install_plugin

        def fake_install(src, force=False, source_url=None, _installing_deps=None):
            calls["src"] = src
            calls["source_url"] = source_url
            # 模拟依赖安装成功：创建 depA 目录
            dep_dir = test_data_dir / "plugins" / "depA"
            dep_dir.mkdir(parents=True, exist_ok=True)
            (dep_dir / "config.yaml").write_text(
                "name: depA\nversion: 1.0\n", encoding="utf-8"
            )
            return True

        monkeypatch.setattr(utils, "install_plugin", fake_install)

        result = orig_install(_git_repo_url(repo))

        # 自动安装触发，且 URL 按 branch 解析为 git 克隆地址（url#branch）
        assert result is True
        assert calls["src"] == "https://github.com/owner/repoA#main"
        assert calls["source_url"] == calls["src"]
        assert (test_data_dir / "plugins" / "main-plugin").exists()

    def test_install_reject_plugin_dep_without_url(self, tmp_path, monkeypatch):
        """测试依赖插件缺失且无 url 时拒绝安装"""
        from jarvis.jarvis_agent import utils

        config_content = """name: p2
model: plugin-model
dependencies:
  plugins:
    depB: ">=1.0"
"""
        repo = _make_git_repo(tmp_path / "p2", config_content)

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        result = utils.install_plugin(_git_repo_url(repo))
        assert result is False
        assert not (test_data_dir / "plugins" / "p2").exists()

    def test_install_cycle_dependency_guard(self, tmp_path, monkeypatch):
        """测试循环依赖时终止，避免死循环"""
        from jarvis.jarvis_agent import utils

        config_content = """name: p3
model: plugin-model
dependencies:
  plugins:
    depC:
      url: https://github.com/c/d
"""
        repo = _make_git_repo(tmp_path / "p3", config_content)

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        orig_install = utils.install_plugin

        def fake_install(src, force=False, source_url=None, _installing_deps=None):
            # 模拟 depC 又依赖回 p3，触发循环
            if _installing_deps is None:
                _installing_deps = set()
            _installing_deps.add("depC")
            return orig_install(_git_repo_url(repo), _installing_deps=_installing_deps)

        monkeypatch.setattr(utils, "install_plugin", fake_install)

        result = orig_install(_git_repo_url(repo))
        assert result is False

    def test_resolve_plugin_dep_url(self):
        """测试 _resolve_plugin_dep_url 的 git 地址解析"""
        from jarvis.jarvis_agent.utils import _resolve_plugin_dep_url

        # GitHub 仓库 + branch -> url#branch
        assert (
            _resolve_plugin_dep_url("https://github.com/owner/repo", None, "main")
            == "https://github.com/owner/repo#main"
        )
        # GitHub 仓库 + tag -> url#tag
        assert (
            _resolve_plugin_dep_url("https://github.com/owner/repo", "v1.0", None)
            == "https://github.com/owner/repo#v1.0"
        )
        # .git 后缀 + branch
        assert (
            _resolve_plugin_dep_url("https://github.com/owner/repo.git", None, "dev")
            == "https://github.com/owner/repo.git#dev"
        )
        # 无 tag/branch 原样返回
        assert (
            _resolve_plugin_dep_url("https://github.com/owner/repo", None, None)
            == "https://github.com/owner/repo"
        )
        # 非 git 地址（http 下载链接）原样返回（由安装逻辑拒绝）
        assert (
            _resolve_plugin_dep_url("https://example.com/x.tar.gz", "v1", None)
            == "https://example.com/x.tar.gz"
        )
        # 空 url 原样返回
        assert _resolve_plugin_dep_url("", "v1", None) == ""

    def test_check_plugin_update_no_update(self, tmp_path, monkeypatch):
        """git 插件本地与远端一致时无更新"""
        from jarvis.jarvis_agent.utils import (
            check_plugin_update,
            install_plugin,
        )

        repo = _make_git_repo(
            tmp_path / "upd_plugin", "name: upd-plugin\nversion: 1.0\n"
        )
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(_git_repo_url(repo)) is True
        # 本地与远端（同一仓库）一致，无更新
        assert check_plugin_update("upd-plugin") is False

    def test_check_plugin_update_has_update(self, tmp_path, monkeypatch):
        """远端有新提交时检测到更新"""
        import subprocess
        from jarvis.jarvis_agent.utils import (
            check_plugin_update,
            install_plugin,
        )

        repo = _make_git_repo(
            tmp_path / "upd2_plugin", "name: upd2-plugin\nversion: 1.0\n"
        )
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(_git_repo_url(repo)) is True

        # 在源仓库新增提交（远端领先本地）
        (repo / "config.yaml").write_text(
            "name: upd2-plugin\nversion: 2.0\n", encoding="utf-8"
        )
        subprocess.run(["git", "add", "-A"], cwd=str(repo), capture_output=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "bump"],
            cwd=str(repo),
            capture_output=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )

        # 检测到更新
        assert check_plugin_update("upd2-plugin") is True

    def test_check_plugin_update_non_git(self, tmp_path, monkeypatch):
        """非 git 插件（无 .git 元数据）无更新"""
        from jarvis.jarvis_agent.utils import check_plugin_update

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        plugin_dir = test_data_dir / "plugins" / "non-git"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "config.yaml").write_text(
            "name: non-git\nversion: 1.0\n", encoding="utf-8"
        )

        assert check_plugin_update("non-git") is False

    def test_upgrade_plugin_git(self, tmp_path, monkeypatch):
        """git 插件升级到远端最新"""
        import subprocess
        from jarvis.jarvis_agent.utils import (
            install_plugin,
            upgrade_plugin,
        )

        repo = _make_git_repo(
            tmp_path / "upg_plugin", "name: upg-plugin\nversion: 1.0\n"
        )
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(_git_repo_url(repo)) is True
        target_dir = test_data_dir / "plugins" / "upg-plugin"

        # 源仓库更新版本
        (repo / "config.yaml").write_text(
            "name: upg-plugin\nversion: 2.0\n", encoding="utf-8"
        )
        subprocess.run(["git", "add", "-A"], cwd=str(repo), capture_output=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "bump"],
            cwd=str(repo),
            capture_output=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )

        assert upgrade_plugin("upg-plugin") is True
        # 升级后 config.yaml 版本更新
        content = (target_dir / "config.yaml").read_text(encoding="utf-8")
        assert "version: 2.0" in content

    def test_check_all_plugins_update_cache(self, tmp_path, monkeypatch):
        """check_all_plugins_update 写入更新缓存，list_plugins_info 读取 has_update"""
        import json
        import subprocess
        from jarvis.jarvis_agent.utils import (
            check_all_plugins_update,
            install_plugin,
            list_plugins_info,
        )

        repo = _make_git_repo(
            tmp_path / "cache_plugin", "name: cache-plugin\nversion: 1.0\n"
        )
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert install_plugin(_git_repo_url(repo)) is True

        # 源仓库新增提交（远端领先）
        (repo / "config.yaml").write_text(
            "name: cache-plugin\nversion: 2.0\n", encoding="utf-8"
        )
        subprocess.run(["git", "add", "-A"], cwd=str(repo), capture_output=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "bump"],
            cwd=str(repo),
            capture_output=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
        )

        updates = check_all_plugins_update()
        assert updates.get("cache-plugin") is True

        # 缓存文件已写入
        cache_file = test_data_dir / "plugin_updates.json"
        assert cache_file.exists()
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        assert data.get("cache-plugin") is True

        # list_plugins_info 读取缓存标记 hasUpdate
        infos = list_plugins_info()
        cache_info = next(i for i in infos if i["name"] == "cache-plugin")
        assert cache_info["hasUpdate"] is True

    def test_install_reject_same_id_different_dirname(self, tmp_path, monkeypatch):
        """同 ID 插件不允许安装：已安装插件目录名不同但 config id 相同则拒绝（Issue #311）"""
        from jarvis.jarvis_agent.utils import install_plugin

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 已安装插件：目录名 legacy-dir，id 为 shared-id-311（目录名与 id 不同）
        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        legacy = plugins_dir / "legacy-dir"
        legacy.mkdir()
        (legacy / "config.yaml").write_text(
            "id: shared-id-311\nname: Legacy\nversion: 1.0\n",
            encoding="utf-8",
        )

        # 新插件：目录名 new-dir，id 相同 → 拒绝（目标目录与已安装目录不同）
        src = tmp_path / "new-dir"
        src.mkdir()
        (src / "config.yaml").write_text(
            "id: shared-id-311\nname: New\nversion: 1.0\n",
            encoding="utf-8",
        )
        assert install_plugin(str(src)) is False
        assert not (plugins_dir / "shared-id-311").exists()

    def test_install_allow_different_id_same_dirname(self, tmp_path, monkeypatch):
        """id 不同则允许安装：已安装插件目录名相同但 id 不同不冲突（id 才是唯一标识）"""
        from jarvis.jarvis_agent.utils import install_plugin

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 已安装插件：目录名 plugin-311，id 为 id-a-311
        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        existing = plugins_dir / "plugin-311"
        existing.mkdir()
        (existing / "config.yaml").write_text(
            "id: id-a-311\nname: Plugin A\nversion: 1.0\n",
            encoding="utf-8",
        )

        # 新插件：源目录名也是 plugin-311，但 id 不同 → 允许安装
        src = tmp_path / "plugin-311"
        src.mkdir()
        (src / "config.yaml").write_text(
            "id: id-b-311\nname: Plugin B\nversion: 1.0\n",
            encoding="utf-8",
        )
        assert install_plugin(str(src)) is True
        assert (plugins_dir / "id-b-311").exists()

    def test_disable_plugin_validates_existence(self, tmp_path, monkeypatch):
        """disable_plugin 对不存在的插件 ID 返回 False（Issue #311）"""
        from jarvis.jarvis_agent.utils import disable_plugin

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        assert disable_plugin("no-such-plugin") is False

    def test_disable_enable_plugin_roundtrip(self, tmp_path, monkeypatch):
        """disable_plugin/enable_plugin 往返：禁用后写入文件，启用后清除（Issue #311）"""
        from jarvis.jarvis_agent.utils import disable_plugin, enable_plugin
        from jarvis.jarvis_utils.utils import get_disabled_plugins

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 先安装一个插件（id 为 roundtrip-311）
        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        plugin = plugins_dir / "roundtrip-dir"
        plugin.mkdir()
        (plugin / "config.yaml").write_text(
            "id: roundtrip-311\nname: Roundtrip\nversion: 1.0\n",
            encoding="utf-8",
        )

        assert disable_plugin("roundtrip-311") is True
        assert "roundtrip-311" in get_disabled_plugins()

        assert enable_plugin("roundtrip-311") is True
        assert enable_plugin("roundtrip-311") is True
        assert "roundtrip-311" not in get_disabled_plugins()

    def test_list_plugins_info_disabled_field(self, tmp_path, monkeypatch):
        """list_plugins_info 的 disabled 字段反映插件禁用状态（Issue #311）"""
        from jarvis.jarvis_agent.utils import disable_plugin, list_plugins_info
        from jarvis.jarvis_utils.utils import set_plugin_disabled

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        plugin = plugins_dir / "info-dir"
        plugin.mkdir()
        (plugin / "config.yaml").write_text(
            "id: info-311\nname: Info Plugin\nversion: 1.0\n",
            encoding="utf-8",
        )

        # 未禁用时 disabled=False
        infos = list_plugins_info()
        info = next(i for i in infos if i["id"] == "info-311")
        assert info["disabled"] is False

        # 禁用后 disabled=True
        assert disable_plugin("info-311") is True
        infos2 = list_plugins_info()
        info2 = next(i for i in infos2 if i["id"] == "info-311")
        assert info2["disabled"] is True

        # 重新启用后 disabled=False
        assert set_plugin_disabled("info-311", False) is True
        infos3 = list_plugins_info()
        info3 = next(i for i in infos3 if i["id"] == "info-311")
        assert info3["disabled"] is False

class TestAutoDiscoverPlugins:

    """测试自动发现插件功能"""

    def test_auto_discover_plugins(self, tmp_path, monkeypatch):
        """测试自动发现 plugins 目录下的插件"""
        from jarvis.jarvis_utils.utils import _load_plugin_configs

        # Mock 数据目录
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 创建插件目录
        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)

        plugin1 = plugins_dir / "plugin1"
        plugin1.mkdir()
        with open(plugin1 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"model": "plugin1-model", "key1": "value1"}, f)

        plugin2 = plugins_dir / "plugin2"
        plugin2.mkdir()
        with open(plugin2 / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"model": "plugin2-model", "key2": "value2"}, f)

        # 加载配置（不指定 plugin_dirs）
        base_config = {}
        result = _load_plugin_configs(base_config)

        # 自动发现的插件已加载，私有字段隔离到各自的 plugin_configs
        assert "model" not in result
        assert "key1" not in result
        assert "key2" not in result
        assert result["plugin_configs"]["plugin1"]["model"] == "plugin1-model"
        assert result["plugin_configs"]["plugin2"]["model"] == "plugin2-model"
        assert result["plugin_configs"]["plugin1"]["key1"] == "value1"
        assert result["plugin_configs"]["plugin2"]["key2"] == "value2"

    def test_auto_discover_with_config_dirs(self, tmp_path, monkeypatch):
        """测试配置指定的插件目录和自动发现的插件目录合并"""
        from jarvis.jarvis_utils.utils import _load_plugin_configs

        # Mock 数据目录
        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        # 创建配置指定的插件
        config_plugin = tmp_path / "config_plugin"
        config_plugin.mkdir()
        with open(config_plugin / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"model": "config-model", "config_key": "config_value"}, f)

        # 创建自动发现的插件
        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        auto_plugin = plugins_dir / "auto_plugin"
        auto_plugin.mkdir()
        with open(auto_plugin / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"auto_key": "auto_value"}, f)

        # 加载配置（指定 plugin_dirs）
        base_config = {"plugin_dirs": [str(config_plugin)]}
        result = _load_plugin_configs(base_config)

        # 两种插件都已加载，私有字段隔离到各自的 plugin_configs
        assert "model" not in result
        assert "config_key" not in result
        assert "auto_key" not in result
        assert result["plugin_configs"]["config_plugin"]["model"] == "config-model"
        assert result["plugin_configs"]["config_plugin"]["config_key"] == "config_value"
        assert result["plugin_configs"]["auto_plugin"]["auto_key"] == "auto_value"

    def test_disabled_plugin_skips_extension_points(self, tmp_path, monkeypatch):
        """禁用的插件不合并扩展点，但保留私有配置。"""
        from jarvis.jarvis_utils.utils import (
            _load_plugin_configs,
            set_plugin_disabled,
        )

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        plugin = plugins_dir / "dis-plugin"
        plugin.mkdir()
        with open(plugin / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "id": "dis-plugin",
                    "name": "Dis Plugin",
                    "tool_load_dirs": ["{{plugin_dir}}/tools"],
                    "private_key": "private-value",
                },
                f,
            )

        # 未禁用时扩展点合并（tool_load_dirs 渲染 {{plugin_dir}} 为实际路径）
        result = _load_plugin_configs({})
        assert result.get("tool_load_dirs") == [str(plugin / "tools")]
        assert result["plugin_configs"]["dis-plugin"]["private_key"] == "private-value"

        # 禁用后扩展点不合并，私有配置保留
        assert set_plugin_disabled("dis-plugin", True) is True
        result2 = _load_plugin_configs({})
        assert "tool_load_dirs" not in result2
        assert result2["plugin_configs"]["dis-plugin"]["private_key"] == "private-value"

        # 重新启用后扩展点恢复
        assert set_plugin_disabled("dis-plugin", False) is True
        result3 = _load_plugin_configs({})
        assert result3.get("tool_load_dirs") == [str(plugin / "tools")]

    def test_disabled_plugin_by_id_not_dirname(self, tmp_path, monkeypatch):
        """禁用按 config.yaml 的 id 字段判断，目录名不同也生效。"""
        from jarvis.jarvis_utils.utils import (
            _load_plugin_configs,
            set_plugin_disabled,
        )

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        plugin = plugins_dir / "some-dir-name"
        plugin.mkdir()
        with open(plugin / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "id": "real-plugin-id",
                    "name": "Real Name",
                    "tool_load_dirs": ["{{plugin_dir}}/tools"],
                },
                f,
            )

        # 用 id（非目录名）禁用
        assert set_plugin_disabled("real-plugin-id", True) is True
        result = _load_plugin_configs({})
        assert "tool_load_dirs" not in result

        # 用目录名禁用不生效（id 才是唯一标识）
        assert set_plugin_disabled("real-plugin-id", False) is True
        assert set_plugin_disabled("some-dir-name", True) is True
        result2 = _load_plugin_configs({})
        assert result2.get("tool_load_dirs") == [str(plugin / "tools")]

    def test_disabled_plugins_file_corrupt_fallback(self, tmp_path, monkeypatch):
        """禁用状态文件损坏时降级为空集合，不阻断加载。"""
        from jarvis.jarvis_utils.utils import (
            _load_plugin_configs,
            get_disabled_plugins,
        )

        test_data_dir = tmp_path / ".jarvis"
        monkeypatch.setenv("JARVIS_DATA_DIR", str(test_data_dir))

        plugins_dir = test_data_dir / "plugins"
        plugins_dir.mkdir(parents=True)
        plugin = plugins_dir / "p1"
        plugin.mkdir()
        with open(plugin / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"id": "p1", "tool_load_dirs": ["{{plugin_dir}}/tools"]}, f)

        # 写入损坏文件
        disabled_file = test_data_dir / "disabled_plugins.json"
        disabled_file.write_text("{not-valid-json", encoding="utf-8")

        assert get_disabled_plugins() == set()
        result = _load_plugin_configs({})
        assert result.get("tool_load_dirs") == [str(plugin / "tools")]


class TestPluginConfigIsolation:
    """测试插件私有配置隔离到单独配置项的行为"""

    @pytest.fixture(autouse=True)
    def setup(self, disable_auto_discover):
        """为所有测试禁用自动发现"""
        pass

    def test_private_configs_isolated_by_plugin_name(self, tmp_path):
        """测试两个插件声明同名私有字段时互不覆盖"""
        # 插件 A 和 B 声明同名私有 dict 字段 private_cfg
        pa = tmp_path / "pluginA"
        pa.mkdir()
        with open(pa / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"private_cfg": {"mode": "fast", "retries": 3}}, f)

        pb = tmp_path / "pluginB"
        pb.mkdir()
        with open(pb / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"private_cfg": {"mode": "slow", "level": 5}}, f)

        base_config = {"plugin_dirs": [str(pa), str(pb)]}
        result = _load_plugin_configs(base_config)

        # 同名私有字段按插件名隔离，后加载的不会覆盖前面的
        assert "private_cfg" not in result  # 不污染全局顶层
        assert result["plugin_configs"]["pluginA"]["private_cfg"] == {
            "mode": "fast",
            "retries": 3,
        }
        assert result["plugin_configs"]["pluginB"]["private_cfg"] == {
            "mode": "slow",
            "level": 5,
        }

    def test_extension_fields_still_merged(self, tmp_path):
        """测试扩展点字段仍合并进全局配置，供 getter 消费"""
        pa = tmp_path / "pluginA"
        pa.mkdir()
        with open(pa / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"tool_load_dirs": ["/A/tools"], "private_key": "pv"}, f)

        pb = tmp_path / "pluginB"
        pb.mkdir()
        with open(pb / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"rules_load_dirs": ["/B/rules"]}, f)

        base_config = {"plugin_dirs": [str(pa), str(pb)]}
        result = _load_plugin_configs(base_config)

        # 扩展点字段合并进全局
        assert result["tool_load_dirs"] == ["/A/tools"]
        assert result["rules_load_dirs"] == ["/B/rules"]
        # 私有字段隔离
        assert result["plugin_configs"]["pluginA"]["private_key"] == "pv"

    def test_get_plugin_config(self, tmp_path):
        """测试 get_plugin_config / get_all_plugin_configs getter"""
        pa = tmp_path / "pluginA"
        pa.mkdir()
        with open(pa / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump({"name": "pluginA", "custom": {"k": "v"}}, f)

        base_config = {"plugin_dirs": [str(pa)]}
        result = _load_plugin_configs(base_config)
        set_global_config_data(result)

        # get_plugin_config 返回指定插件私有配置
        assert get_plugin_config("pluginA")["custom"] == {"k": "v"}
        assert get_plugin_config("pluginA")["name"] == "pluginA"
        # 不存在的插件返回空字典
        assert get_plugin_config("nonexistent") == {}
        # get_all_plugin_configs 返回全部
        assert "pluginA" in get_all_plugin_configs()

    def test_private_configs_not_pollute_global(self, tmp_path):
        """测试插件私有字段不污染全局配置顶层"""
        pa = tmp_path / "pluginA"
        pa.mkdir()
        with open(pa / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "name": "pluginA",
                    "description": "desc",
                    "version": "1.0",
                    "builtin": False,
                    "license": "MIT",
                    "custom_field": "custom",
                },
                f,
            )

        base_config = {"plugin_dirs": [str(pa)]}
        result = _load_plugin_configs(base_config)

        # 元数据字段不污染全局顶层
        for key in (
            "name",
            "description",
            "version",
            "builtin",
            "license",
            "custom_field",
        ):
            assert key not in result, f"{key} 不应出现在全局配置顶层"
        # 全部隔离到 plugin_configs
        assert result["plugin_configs"]["pluginA"]["name"] == "pluginA"
        assert result["plugin_configs"]["pluginA"]["custom_field"] == "custom"

    def test_replace_map_merged_as_extension_field(self, tmp_path):
        """测试 replace_map 作为扩展点字段合并进全局，且 get_replace_map 能消费"""
        pa = tmp_path / "pluginA"
        pa.mkdir()
        with open(pa / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(
                {
                    "replace_map": {
                        "MyTag": {
                            "append": False,
                            "template": "hello {{current_dir}}",
                            "description": "自定义标记",
                        }
                    },
                    "private_key": "pv",
                },
                f,
            )

        base_config = {"plugin_dirs": [str(pa)]}
        result = _load_plugin_configs(base_config)

        # replace_map 作为扩展点字段合并进全局顶层
        assert "replace_map" in result
        assert result["replace_map"]["MyTag"]["description"] == "自定义标记"
        # 私有字段仍隔离
        assert result["plugin_configs"]["pluginA"]["private_key"] == "pv"

        # get_replace_map 能消费插件声明的 replace_map（清缓存后生效）
        set_global_config_data(result)
        get_replace_map.cache_clear()
        merged = get_replace_map()
        assert merged["MyTag"]["description"] == "自定义标记"

    def test_replace_map_from_private_config(self, tmp_path):
        """auto_load: false 插件的 replace_map 保留在私有配置，也应被 get_replace_map 消费"""
        from jarvis.jarvis_utils.config import get_plugin_replace_map

        try:
            set_global_config_data(
                {
                    "plugin_configs": {
                        "orchestrator": {
                            "replace_map": {
                                "Orchestrator": {
                                    "append": False,
                                    "template": "'<rule:orchestrator>'",
                                    "description": "快速加载通用编排器规则",
                                }
                            }
                        }
                    }
                }
            )
            get_replace_map.cache_clear()

            # 私有配置中的 replace_map 被收集
            assert "Orchestrator" in get_plugin_replace_map()
            # get_replace_map 合并了私有配置中的 replace_map
            merged = get_replace_map()
            assert merged["Orchestrator"]["description"] == "快速加载通用编排器规则"
            assert merged["Orchestrator"]["template"] == "'<rule:orchestrator>'"
        finally:
            get_replace_map.cache_clear()


class TestGetEventCallbacks:
    """测试 get_event_callbacks 解析（event_callbacks 扩展点）"""

    @pytest.fixture(autouse=True)
    def setup(self, disable_auto_discover):
        """为所有测试禁用自动发现"""
        pass

    def _set(self, value):
        """写入 event_callbacks 配置并返回原始值（供 finally 恢复）"""
        original = GLOBAL_CONFIG_DATA.get("event_callbacks", None)
        GLOBAL_CONFIG_DATA["event_callbacks"] = value
        return original

    def _restore(self, original):
        if original is None:
            GLOBAL_CONFIG_DATA.pop("event_callbacks", None)
        else:
            GLOBAL_CONFIG_DATA["event_callbacks"] = original

    def test_default_empty(self):
        """未配置 event_callbacks 时返回空列表"""
        original = self._set([])
        try:
            from jarvis.jarvis_utils.config import get_event_callbacks

            assert get_event_callbacks() == []
        finally:
            self._restore(original)

    def test_string_entry_normalized(self, tmp_path):
        """字符串目录：自动探测事件、默认 event_bus"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        cb_dir = tmp_path / "callbacks"
        cb_dir.mkdir()
        original = self._set([str(cb_dir)])
        try:
            result = get_event_callbacks()
            assert len(result) == 1
            assert result[0]["dir"] == str(cb_dir)
            assert result[0]["events"] is None
            assert result[0]["target"] == "event_bus"
        finally:
            self._restore(original)

    def test_dict_entry_normalized(self, tmp_path):
        """dict 条目：dir/events/target 规范化"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        cb_dir = tmp_path / "callbacks"
        cb_dir.mkdir()
        original = self._set(
            [
                {
                    "dir": str(cb_dir),
                    "events": ["task_started", "task_completed"],
                    "target": "event_bus",
                }
            ]
        )
        try:
            result = get_event_callbacks()
            assert len(result) == 1
            assert result[0]["dir"] == str(cb_dir)
            assert result[0]["events"] == ["task_started", "task_completed"]
            assert result[0]["target"] == "event_bus"
        finally:
            self._restore(original)

    def test_dict_entry_defaults(self, tmp_path):
        """dict 条目缺省 events/target：events=None、target=event_bus"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        cb_dir = tmp_path / "callbacks"
        cb_dir.mkdir()
        original = self._set([{"dir": str(cb_dir)}])
        try:
            result = get_event_callbacks()
            assert len(result) == 1
            assert result[0]["events"] is None
            assert result[0]["target"] == "event_bus"
        finally:
            self._restore(original)

    def test_expanduser_expandvars(self, tmp_path, monkeypatch):
        """dir 支持 ~ 与 $VAR 展开"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        monkeypatch.setenv("JARVIS_TEST_CB_DIR", str(tmp_path))
        original = self._set(["$JARVIS_TEST_CB_DIR/callbacks"])
        try:
            result = get_event_callbacks()
            assert result[0]["dir"] == str(tmp_path / "callbacks")
        finally:
            self._restore(original)

    def test_invalid_root_type_warns(self, capsys):
        """event_callbacks 非列表时告警并返回空"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        original = self._set("not-a-list")
        try:
            assert get_event_callbacks() == []
            captured = capsys.readouterr()
            assert "event_callbacks" in (captured.out + captured.err)
        finally:
            self._restore(original)

    def test_invalid_entry_type_skipped(self, capsys):
        """非法条目类型（非字符串/字典）被跳过并告警"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        original = self._set([123])
        try:
            assert get_event_callbacks() == []
            captured = capsys.readouterr()
            assert "event_callbacks" in (captured.out + captured.err)
        finally:
            self._restore(original)

    def test_dict_missing_dir_skipped(self, capsys):
        """dict 缺 dir 或 dir 非字符串被跳过并告警"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        original = self._set([{"events": ["task_started"]}, {"dir": 123}])
        try:
            assert get_event_callbacks() == []
            captured = capsys.readouterr()
            assert "event_callbacks" in (captured.out + captured.err)
        finally:
            self._restore(original)

    def test_dict_invalid_events_skipped(self, capsys):
        """dict 的 events 非列表被跳过并告警"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        original = self._set([{"dir": "/tmp/x", "events": "task_started"}])
        try:
            assert get_event_callbacks() == []
            captured = capsys.readouterr()
            assert "event_callbacks" in (captured.out + captured.err)
        finally:
            self._restore(original)

    def test_dict_invalid_target_skipped(self, capsys):
        """dict 的 target 非法值被跳过并告警"""
        from jarvis.jarvis_utils.config import get_event_callbacks

        original = self._set([{"dir": "/tmp/x", "target": "bogus"}])
        try:
            assert get_event_callbacks() == []
            captured = capsys.readouterr()
            assert "event_callbacks" in (captured.out + captured.err)
        finally:
            self._restore(original)

    def test_plugin_event_callbacks_merged_as_extension_field(self, tmp_path):
        """插件 config.yaml 的 event_callbacks 作为扩展点合并进全局配置"""
        plugin_dir = tmp_path / "plugin"
        plugin_dir.mkdir()
        cb_dir = plugin_dir / "callbacks"
        cb_dir.mkdir()
        plugin_config = {
            "event_callbacks": [
                {"dir": str(cb_dir), "events": ["task_started"], "target": "event_bus"}
            ],
            "private_key": "pv",
        }
        with open(plugin_dir / "config.yaml", "w", encoding="utf-8") as f:
            yaml.dump(plugin_config, f)

        base_config = {"plugin_dirs": [str(plugin_dir)]}
        result = _load_plugin_configs(base_config)

        # event_callbacks 作为扩展点字段合并进全局顶层
        assert "event_callbacks" in result
        assert result["event_callbacks"][0]["dir"] == str(cb_dir)
        assert result["event_callbacks"][0]["events"] == ["task_started"]
        # 私有字段仍隔离
        assert result["plugin_configs"]["plugin"]["private_key"] == "pv"


class TestMcpConfigCompat:
    """mcp 配置为字典时的向后兼容（如插件声明 mcp.config_file）"""

    def test_get_mcp_config_returns_empty_for_dict(self, monkeypatch):
        from jarvis.jarvis_utils import config as config_mod

        monkeypatch.setitem(
            config_mod.GLOBAL_CONFIG_DATA,
            "mcp",
            {"config_file": "/plugin/03-mcp/mcp.json"},
        )
        assert config_mod.get_mcp_config() == []

    def test_get_mcp_config_returns_list_as_is(self, monkeypatch):
        from jarvis.jarvis_utils import config as config_mod

        items = [{"type": "stdio", "name": "a", "command": "x"}]
        monkeypatch.setitem(config_mod.GLOBAL_CONFIG_DATA, "mcp", items)
        assert config_mod.get_mcp_config() == items
