# Jarvis 插件开发指南

> 本文档面向**插件作者与开源贡献者**，介绍如何开发、打包、发布与分发 Jarvis 插件包。
> 若你只是想安装/使用已有插件，见 [使用指南](jarvis_book/4.使用指南.md) 的插件章节。
>
> 相关设计文档：[插件体系工具架构](design/plugin-tool-architecture.md)、[前端插件扩展设计](design/frontend-plugin-extension-design.md)。

## 一、插件是什么

Jarvis 采用**内核 + 插件包**架构：`config.yaml` 支持的任意配置（工具 / 规则 / Agent 定义 / 编排 / 前端扩展 / 回调）都可打包为插件，安装后自动发现并注入，**无需改内核、无需重新部署**。

插件是**按目录组织的可扩展单元**，运行时由 Jarvis 自动加载并注册。插件资源遵循**可逆效应**：加载时显式登记到 `PluginRegistry`，卸载时按登记精确撤销，register / unregister 完全对称。

**两类插件：**

| 类型 | 位置 | 特征 |
| --- | --- | --- |
| 内置插件 | 源码 `builtin/plugins/<name>/` | `config.yaml` 声明 `builtin: true`；不复制、不可卸载/升级 |
| 外部插件 | `<data_dir>/plugins/<name>/`（默认 `~/.jarvis/plugins/`） | 可安装 / 升级 / 卸载 |

> **内置插件需要 CLI / 可执行入口时**：插件目录只放配置、规则、前端资源等数据；
> Python 实现放到 `src/jarvis/jarvis_plugins/<name>/`，并在 Jarvis 根目录
> `pyproject.toml` 的 `[project.scripts]` 中登记入口点
> （如 `orchestrator = "jarvis.jarvis_plugins.orchestrator.cli:main"`）。
> 这样命令随 Jarvis 安装一并生成，**不依赖 `uv tool install` 之类的额外安装步骤**，
> 也无需 `hooks.post-install`（内置插件不经过安装流程，钩子不会执行）。
> 参考实现：`builtin/plugins/orchestrator/` + `src/jarvis/jarvis_plugins/orchestrator/`。

## 二、快速开始

### 1. 生成脚手架

```bash
jarvis --new-plugin my-plugin --plugin-output-dir .
```

生成符合加载约定的完整骨架：

```text
my-plugin/
├── config.yaml          # 必填：插件配置（name/version + 扩展点声明）
├── README.md            # 推荐：开发者文档
├── plugin/              # 可选：插件私有功能（运行在 gateway，不暴露给 Agent）
├── rules/               # 可选：规则（Markdown，带 YAML front matter）
├── tools/               # 可选：Agent 工具（Python 模块，class XxxTool）
├── agents/              # 可选：Agent 定义（YAML）
├── orchestration/       # 可选：编排流水线（YAML）
└── frontend/            # 可选：前端扩展（纯浏览器 ES module，用 window.Vue）
```

### 2. 按需实现扩展点

编辑 `config.yaml` 声明扩展点，在对应目录实现规则 / 工具 / Agent / 编排 / 前端。

### 3. 本地验证

```bash
# 工具模块语法检查
python -m py_compile my-plugin/tools/my_plugin_tool.py

# 安装到本地验证（目录安装）
jarvis --install-plugin ./my-plugin

# 查看已安装插件
jarvis --list-plugins
```

## 三、config.yaml 字段规范

### 三.1 auto_load 与手动加载

插件的全部扩展点（`rules_load_dirs` / `tool_load_dirs` / `builtin_input_handler_dirs` / 各类回调目录 / `event_callbacks` / `replace_map` / `mcp` / `roles_dirs` / `agent_definition_dirs` 等）默认随 Agent 启动自动加载。若希望插件**默认不激活**、由用户在需要时按需启用，可在 `config.yaml` 顶层声明 `auto_load: false`：

```yaml
name: my-plugin
auto_load: false          # 不随 Agent 启动自动加载扩展点
```

- **默认 `true`**（向后兼容）：未声明 `auto_load` 的旧插件行为不变，全部扩展点自动加载。
- **`auto_load: false` 时**：该插件的扩展点不随 Agent 启动合并进全局配置。用户可在对话中输入 `'<plugin:插件名>'` 标记（插件名取 config.yaml 的 `name` 或目录名），手动加载该插件的全部扩展点（输入处理器、工具、规则、回调、脱敏器、`replace_map`、`mcp`、事件回调等）。加载成功/失败均有提示，同一插件不会重复加载。
- **仅对 Agent 生效**：手动加载机制只作用于 Agent 会话。**网关（gateway）进程始终加载全部插件的全部扩展点**，不受 `auto_load` 影响——因此进程级扩展点（`orchestration` / `lsp` / `platforms` / `timer_actions` / `audit` / `message_types` / `agent_types` / `gateway` / `ENV` 等）在网关侧始终可用。

```yaml
---
name: my-plugin            # 必填：插件唯一标识（目录名、工具/规则命名依据）
description: 插件描述。     # 必填：功能说明
version: 0.1.0             # 版本号（安装时做版本比较）
license: MIT               # 开源协议
builtin: true              # 内置插件标记（外部插件不写）
# auto_load: true           # 可选：是否随 Agent 启动自动加载全部扩展点（默认 true，向后兼容）。
#                           #   设为 false 时，插件扩展点不自动加载，需通过 '<plugin:插件名>'
#                           #   标记在对话中手动加载（见「三.1 auto_load 与手动加载」）。
# api_version: "1.0"        # 可选：插件依赖的接口协议版本（默认 "1.0"，向后兼容；见「接口版本」章节）
# --- 扩展点（路径用 {{plugin_dir}} 占位，运行时由 jinja2 自动渲染为插件绝对路径）---
rules_load_dirs:
  - "{{plugin_dir}}/rules"
tool_load_dirs:
  - "{{plugin_dir}}/tools"
# agent_definition_dirs:
#   - "{{plugin_dir}}/agents"
# --- MCP 扩展点（可选，声明插件自带的 MCP 服务，合并进全局 mcp 配置）---
# mcp:
#   - type: "stdio"
#     name: "my-mcp"
#     command: "npx"
#     args:
#       - "-y"
#       - "@modelcontextprotocol/server-filesystem"
#       - "/path/to/dir"
# --- LSP 语言服务扩展点（可选，声明插件自带的 LSP 服务器，按语言合并进全局 lsp.languages）---
# lsp:
#   languages:
#     python:
#       command: "pyright-langserver"
#       args: ["--stdio"]
#       file_extensions: [".py"]
#       root_markers: ["pyproject.toml", "setup.py"]
# --- 事件回调扩展点（可选，声明插件自带的事件回调目录，见「四.8 事件回调」）---
# event_callbacks:
#   - "{{plugin_dir}}/callbacks"          # 字符串：目录内 .py 按文件名自动匹配事件，默认 event_bus
#   - dir: "{{plugin_dir}}/callbacks"     # 字典：显式声明事件与注册目标
#     events: ["task_started", "task_completed"]
#     target: "event_bus"                 # event_bus（默认）/ hook / modifier
# --- 模型调用脱敏扩展点（可选，见「四.22 secret-guard 内置插件」）---
# before_model_call_cb_dirs:              # 模型调用前脱敏（modifier：修改 message）
#   - "{{plugin_dir}}/callbacks"
# after_model_call_cb_dirs:               # 模型调用后还原（modifier：修改 response）
#   - "{{plugin_dir}}/callbacks"
# tool_output_sanitizer_dirs:             # 工具输出二次脱敏（sanitizer：修改 output）
#   - "{{plugin_dir}}/callbacks"
# --- 模型供应商扩展点（可选，声明插件自带的平台实现目录，见「四.9 模型供应商（platforms/）」）---
# platforms:
#   - "{{plugin_dir}}/platforms"
# --- 定时任务动作扩展点（可选，声明插件自带的定时动作实现目录，见「四.10 定时任务动作（timer_actions/）」）---
# timer_actions:
#   - "{{plugin_dir}}/timer_actions"
# --- 审计扩展点（可选，声明插件自定义审计事件类型与审计 sink 目录，见「四.11 审计扩展（audit/）」）---
# audit:
#   event_types:                       # 插件自定义审计事件类型（字符串列表）
#     - "plugin_sync"
#   sinks:                             # 插件审计 sink 实现目录（目录内 .py 导出 audit_sink(event_type, data)）
#     - "{{plugin_dir}}/audit_sinks"
# --- 消息类型扩展点（可选，声明插件自定义网关消息类型实现目录，见「四.12 消息类型扩展（message_types/）」）---
# message_types:
#   - "{{plugin_dir}}/message_types"
# --- Agent 类型扩展点（可选，声明插件自带的全新 Agent 类型，见「四.13 Agent 类型扩展（agent_types/）」）---
# agent_types:
#   - name: "chat_agent"
#     entry_point: "my_plugin_chat_agent"
#     description: "专用对话 Agent"
# --- 网关扩展点（可选，声明插件自定义网关 API 路由与中间件，见「四.14 网关扩展（gateway/）」）---
# gateway:
#   routes:                              # 插件自定义网关 API 路由（path/method/handler）
#     - path: "/api/plugins/dhttp/webhook"
#       method: "POST"
#       handler: "{{plugin_dir}}/gateway_routes"      # 实现目录（目录内 .py 导出 route_handler(request)）
#   middleware:                          # 插件网关中间件（name/handler）
#     - name: "audit_middleware"
#       handler: "{{plugin_dir}}/gateway_middleware"  # 实现目录（目录内 .py 导出 middleware_handler(request, call_next)）
# --- 工具调用解析器扩展点（可选，声明插件自带的工具调用解析器目录，见「四.15 工具调用解析器（tool_call_parsers/）」）---
# tool_call_parsers:
#   - "{{plugin_dir}}/tool_call_parsers"
# --- 工具结果渲染器扩展点（可选，声明插件自带的工具结果渲染器目录，见「四.16 工具结果渲染器（tool_result_renderers/）」）---
# tool_result_renderers:
#   - "{{plugin_dir}}/tool_result_renderers"
# --- Prompt 片段扩展点（可选，声明插件自带的 prompt 片段目录，见「四.17 Prompt 片段（prompt_segments/）」）---
# prompt_segments:
#   - "{{plugin_dir}}/prompt_segments"

# --- 上下文压缩策略扩展点（可选，声明插件自带的压缩策略目录，见「四.18 上下文压缩器（context_compressors/）」）---
# context_compressors:
#   - "{{plugin_dir}}/compressors"
# --- 消息渲染器扩展点（可选，声明插件自带的消息渲染器目录，见「四.19 消息渲染器（message_renderers/）」）---
# message_renderers:
#   - "{{plugin_dir}}/renderers"
# --- 工具审批策略扩展点（可选，声明插件自带的审批策略目录，见「四.20 工具审批策略（approval_policies/）」）---
# approval_policies:
#   - "{{plugin_dir}}/policies"
# --- 会话存储扩展点（可选，声明插件自带的会话存储后端目录，见「四.21 会话存储（session_stores/）」）---
# session_stores:
#   - "{{plugin_dir}}/session_stores"
# --- 规则选择器扩展点（可选，声明插件自带的规则选择器目录，见「四.22 规则选择（rule_selectors/）」）---
# rule_selectors:
#   - "{{plugin_dir}}/selectors"
# --- 工具过滤器扩展点（可选，声明插件自带的工具过滤器目录，见「四.23 工具过滤（tool_filters/）」）---
# tool_filters:
#   - "{{plugin_dir}}/filters"
# --- 任务分析钩子扩展点（可选，声明插件自带的任务分析钩子目录，见「四.24 任务分析钩子（task_analysis_hooks/）」）---
# task_analysis_hooks:
#   - "{{plugin_dir}}/hooks"
# --- 上下文数据存储扩展点（可选，声明插件自带的上下文存储后端目录，见「四.25 插件上下文数据（plugin_context/）」）---
# plugin_context:
#   - "{{plugin_dir}}/context_stores"
# --- 编排流水线声明 ---
orchestration:
  - name: "my-pipeline"
    description: "流水线描述"
    file: "{{plugin_dir}}/orchestration/my_pipeline.yaml"
# --- 前端扩展声明（可选）---
# frontend:
#   admin_tabs:
#     - id: my-admin
#       title: "我的管理"
#       entry: admin_tab.js
#   sidebar_views:
#     - id: my-view
#       title: "我的视图"
#       entry: sidebar_view.js
#   tool_panels:
#     - id: my-tool
#       title: "我的工具"
#       entry: tool.js
#   pane_views:
#     - id: my-pane
#       title: "我的面板"
#       entry: pane.js
#   context_menu_items:
#     - id: preview
#       title: "Markdown 预览"
#       entry: menu.js
#       display: preview
# --- 依赖声明（可选，三类：plugins/python/commands）---
# dependencies:
#   plugins:
#     - name: other-plugin
#       version: ">=1.0.0"
#   python:
#     requests: ">=2.0"
#   commands:
#     - git
# --- 生命周期钩子（可选，安装/升级/卸载前后执行 shell 命令）---
# hooks:
#   pre-install:
#     - "python scripts/prepare.py"
#   post-install:
#     - "echo 'installed'"
#   pre-update:
#     - "git stash"
#   post-update:
#     - "python scripts/migrate.py"
#   pre-uninstall:
#     - "python scripts/cleanup.py"
#   post-uninstall:
#     - "echo 'uninstalled'"
---
```

**要点：**

- 扩展点字段（`rules_load_dirs`/`tool_load_dirs`/`agent_definition_dirs`/`orchestration`/`roles_dirs`/`mcp`/`lsp`/`event_callbacks`/`platforms`/`timer_actions`/`audit`/`message_types`/`agent_types`/`gateway` 等）会被合并进全局配置供 getter 消费；其中 `mcp` 声明的 MCP server 列表会被合并进全局 `mcp` 配置，插件安装后自动注册为 MCP 工具，无需用户在全局 `~/.jarvis/config.yaml` 重复配置；`lsp` 声明的语言服务会按语言名深度合并进全局 `lsp.languages`，插件安装后自动生效，无需重启；`platforms` 声明的平台实现目录会在插件安装后自动注册到 `PlatformRegistry`（见「四.9 模型供应商」）；`timer_actions` 声明的定时动作实现目录会在插件安装后自动注册到 `TimerActionRegistry`（见「四.10 定时任务动作」）；`audit` 声明的自定义审计事件类型与审计 sink 目录会在插件安装后自动注册到 `AuditSinkRegistry`（见「四.11 审计扩展」）；`message_types` 声明的消息类型实现目录会在插件安装后自动注册到 `MessageTypeRegistry`（见「四.12 消息类型扩展」）；`agent_types` 声明的自定义 Agent 类型会在插件安装后自动注册到 `AgentTypeRegistry`（见「四.13 Agent 类型扩展」）；`gateway` 声明的网关路由/中间件会在插件安装后自动挂载到 `GatewayExtensionRegistry`（见「四.14 网关扩展」）；`tool_call_parsers` 声明的工具调用解析器目录会在插件安装后自动注册到 `ToolCallParserRegistry`（见「四.15 工具调用解析器」）；`tool_result_renderers` 声明的工具结果渲染器目录会在插件安装后自动注册到 `ToolResultRendererRegistry`（见「四.16 工具结果渲染器」）；`prompt_segments` 声明的 prompt 片段目录会在插件安装后自动注册到 `PromptSegmentRegistry`（见「四.17 Prompt 片段」）；`context_compressors` 声明的上下文压缩策略目录会在插件安装后自动注册到 `ContextCompressorRegistry`（见「四.18 上下文压缩器」）；`message_renderers` 声明的消息渲染器目录会在插件安装后自动注册到 `MessageRendererRegistry`（见「四.19 消息渲染器」）；`approval_policies` 声明的工具审批策略目录会在插件安装后自动注册到 `ApprovalPolicyRegistry`（见「四.20 工具审批策略」）；`session_stores` 声明的会话存储后端目录会在插件安装后自动注册到 `SessionStoreRegistry`（见「四.21 会话存储」）；`rule_selectors` 声明的规则选择器目录会在插件安装后自动注册到 `RuleSelectorRegistry`（见「四.22 规则选择」）；`tool_filters` 声明的工具过滤器目录会在插件安装后自动注册到 `ToolFilterRegistry`（见「四.23 工具过滤」）；`task_analysis_hooks` 声明的任务分析钩子目录会在插件安装后自动注册到 `TaskAnalysisHookRegistry`（见「四.24 任务分析钩子」）。`plugin_context` 声明的上下文数据存储后端目录会在插件安装后自动注册到 `PluginContextRegistry`（见「四.25 插件上下文数据」）。

- `{{plugin_dir}}` 是 jinja2 模板变量，运行时渲染为插件目录绝对路径（见 `render_plugin_config_template`），**勿**写死绝对路径。
- 除扩展点字段外的其余字段（`name`/`description`/`version`/`builtin`/`license`/`dependencies`/`capabilities`/`frontend`/自定义业务字段）会被隔离到全局配置的 `plugin_configs.<plugin_name>`，**不污染全局配置顶层、多个插件同名私有字段互不覆盖**。插件可通过 `get_plugin_config(plugin_name)` 读取自己的私有配置。
- **`hooks` 生命周期钩子**：可选，声明插件在安装/升级/卸载前后要执行的 shell 命令（见上方示例）。支持 6 个时机：`pre-install` / `post-install` / `pre-update` / `post-update` / `pre-uninstall` / `post-uninstall`，每个时机是命令字符串列表，命令以**插件目录为工作目录**、经 shell 执行（超时 300s）。**`pre-*` 钩子失败会中止对应操作**（安装/升级/卸载不执行，避免半成品状态）；**`post-*` 钩子失败仅警告**，不影响主体操作结果。注意 `post-uninstall` 执行时插件目录已删除，命令工作目录为插件根目录（即 `plugins/`）。
- **安装后免重启生效**：插件安装 / 升级 / 卸载完成后，网关会自动重新扫描 `plugins` 目录并把各插件的扩展点合并进全局配置（`reload_plugin_configs`），因此**无需重启网关进程**，`get_tool_load_dirs` / `get_rules_load_dirs` 等 getter 立即返回最新配置。若因环境异常导致重载失败，仅打印警告，可稍后重启生效。
- **`auto_load`（可选，默认 `true`）**：控制插件的全部扩展点是否随 Agent 启动自动加载。默认 `true` 时行为与以往完全一致（向后兼容）；设为 `false` 时，该插件的扩展点**不随 Agent 启动自动加载**，需通过 `'<plugin:插件名>'` 标记在对话中手动加载（见「三.1 auto_load 与手动加载」）。注意：**手动加载仅对 Agent 进程生效，网关（gateway）进程始终加载全部插件的全部扩展点**，不受 `auto_load` 影响。

### 接口版本与向后兼容

插件接口（config.yaml 扩展点、plugin/api.py 私有功能、前端扩展、工具协议）随 Jarvis 演进。为保持**向后兼容**（新 Jarvis 能加载旧插件），引入统一的接口版本声明机制：

- **`api_version` 字段**（可选）：在 config.yaml 顶层声明插件依赖的接口协议版本，**默认 `"1.0"`**。未声明的旧插件按 `"1.0"` 处理，无需改动即可在新 Jarvis 上运行。
- **与插件自身 `version` 区分**：`version` 是插件版本（安装时做版本比较），`api_version` 是接口协议版本（决定插件与 Jarvis 接口的兼容性）。
- **兼容策略**：以主版本号（major）判断。插件声明的 major 不大于当前 Jarvis 支持的接口版本即兼容；声明更高 major 时 Jarvis **降级警告**（不拒绝加载），提示插件可能依赖未来接口能力。
- **废弃流程**：废弃某扩展点字段时，Jarvis 在加载插件时打印 deprecation 警告，通知开发者迁移；字段本身仍保留（旧插件仍可加载），仅提示尽快迁移。
- **覆盖范围**：config.yaml 扩展点（`tool_load_dirs`/`rules_load_dirs`/`orchestration`/`mcp`/`lsp`/`frontend` 等）、plugin/api.py 私有功能（`PUBLIC_FUNCTIONS` 白名单）、工具协议（`protocol_version`，见「工具（tools/）」）。`lsp` 扩展点由接口版本 `1.1` 引入（旧插件未声明 `api_version` 时按 `"1.0"` 处理，仍可正常加载，只是不识别 `lsp` 字段）。`event_callbacks` 扩展点同样由接口版本 `1.1` 引入。`platforms` 扩展点由接口版本 `1.1` 引入。`timer_actions` 扩展点同样由接口版本 `1.1` 引入。`audit` 扩展点同样由接口版本 `1.1` 引入。`message_types` 扩展点同样由接口版本 `1.1` 引入。`agent_types` 扩展点同样由接口版本 `1.1` 引入。`gateway` 扩展点同样由接口版本 `1.1` 引入。`tool_call_parsers` 扩展点由接口版本 `1.2` 引入。`tool_result_renderers` 扩展点由接口版本 `1.3` 引入。`prompt_segments` 扩展点由接口版本 `1.4` 引入。`context_compressors` 扩展点由接口版本 `1.5` 引入。`message_renderers` 扩展点由接口版本 `1.6` 引入。

### 扩展点声明表（Jarvis 内部开发者）
> 本节面向**修改 Jarvis 本体**的开发者。写插件不需要读本节——插件作者只需在 `config.yaml` 声明字段。
Jarvis 的全部扩展点定义收敛在 `src/jarvis/jarvis_utils/plugin_extensions.py` 的 `EXTENSIONS` 声明表里，它是**唯一事实来源**：
- **派生关系**：`_PLUGIN_EXTENSION_FIELDS`（扩展点字段白名单 frozenset）与 `_PLUGIN_EXTENSION_FIELD_API_VERSION`（字段 → 引入版本）由本表派生，`jarvis_utils/utils.py` 直接引用，不再硬编码；`PluginRegistry` 的登记类别（`_REGISTRY_STORAGE`）与撤销器标识（`_REVOKER_STORAGE`）也按表驱动。
- **`PluginExtension` 字段**：
  | 字段 | 含义 |
  | --- | --- |
  | `field` | `config.yaml` 中的字段名（扩展点白名单键） |
  | `api_version` | 该字段首次引入的插件接口版本（如 `"1.1"`/`"1.2"`） |
  | `kind` | 字段值形态：`dir`（目录路径列表）或 `structured`（结构化声明） |
  | `registry` | `PluginRegistry` 登记类别标识；`None` 表示不登记（如 `ENV`/`replace_map` 等纯配置合并字段） |
  | `revoker` | 撤销器标识，对应 `PluginRegistry.set_<revoker>_revoker`；`None` 表示无独立撤销器 |
  | `loader` | 加载器可读标识（谁消费该字段），仅用于文档与自检展示 |
  | `description` | 人类可读说明 |
  | `revoke_note` | 撤销方式说明。非空表示该扩展点**不由 PluginRegistry 撤销器撤销**，而是由调用方显式撤销（如 `input_sources`/`output_sources` 由 `jarvis_agent/io_sources.py` 的 `stop_input_sources`/`stop_output_sources` 撤销） |
- **新增扩展点的步骤**：
  1. 在 `EXTENSIONS` 追加一条 `PluginExtension`；
  2. 若该扩展点需在卸载时撤销：在 `PluginRegistry` 增加登记容器与 `set_<revoker>_revoker`，并在注册方（如网关启动处）调用它注册撤销器；
  3. 若确实由调用方显式撤销、不走撤销器：填 `revoke_note` 说明原因。
- **启动自检（fail loud）**：网关启动时调用 `validate_extensions()` 校验声明表与 `PluginRegistry` 一致性——`kind` 非法、`registry` 不是已知类别、`revoker` 不是已知标识、或「声明了 `registry` 却既无 `revoker` 又无 `revoke_note`」（登记了却撤不掉 = 静默资源泄漏）都会报错并通过 `save_exception` 记录。新增扩展点后务必启动一次网关确认自检通过。

## 四、扩展点开发规范

### 1. 工具（tools/）

工具文件是 Python 模块。**类名 `name` 必须等于文件名 stem**（否则注册表不加载）。

```python
class MyPluginTool:
    name = "my_plugin_tool"          # 必须等于文件名 stem
    description = "工具描述"
    parameters = {
        "type": "object",
        "properties": {"input": {"type": "string", "description": "输入"}},
        "required": ["input"],
    }

    @staticmethod
    def check() -> bool:
        """工具是否可用（无外部依赖时始终返回 True）。"""
        return True

    def execute(self, args: dict) -> dict:
        """返回 {"success": bool, "stdout": str, "stderr": str}。"""
        try:
            return {"success": True, "stdout": "...", "stderr": ""}
        except Exception as e:
            return {"success": False, "stdout": "", "stderr": f"执行异常: {e}"}
```

- 工具运行在 **agent 进程**，由 ToolRegistry 加载，供 Agent 调用。
- 可选 `protocol_version`（默认 `"1.0"`）、`interactive`（True 时要求串行执行）。

### 2. 插件私有功能（plugin/，可选）

插件自己使用的功能实现（API 封装、token 管理、业务纯函数）放在 `plugin/` 目录。

- `plugin/` **不声明在 `tool_load_dirs`**，因此不会被 ToolRegistry 加载，**Agent 看不到、调不到**。
- 运行在 **gateway**（master 进程），供前端代理通过 `POST /api/plugins/{node_id}/function-call` 调用。
- `api.py` 每个功能是纯函数，返回 `{"success": bool, "data"/"message"/"error": ...}`；模块末尾定义 `PUBLIC_FUNCTIONS: list[str]` 白名单，gateway **只允许**调用白名单内函数。
- Agent 工具（`tools/`）应是私有功能的**薄封装**：只做参数解析、调用私有功能、格式化返回。

### 3. 规则（rules/）

Markdown 文件，开头带 YAML front matter：

```yaml
---
name: my_plugin_rule
description: 何时触发该规则（清晰列出触发关键词/场景）。
---
```

规则会被 Agent 自动发现并加载，用于约束相关场景下的行为。

### 4. Agent 定义（agents/，可选）

YAML 格式，需在 `config.yaml` 启用 `agent_definition_dirs`：

```yaml
name: my_agent
description: Agent 角色描述。
system_prompt: |
  你是 my-plugin 插件的专用 Agent。
```

### 5. 编排（orchestration/，可选）

YAML 编排流水线，配合 `OrganizeAgents` 与 `jca -n --task-file` 消费。参考 `builtin/agent_orchestration/` 下的示例格式。

### 6. 前端扩展（frontend/，可选）

前端 JS 是**纯浏览器 ES module**：用 `window.Vue` 渲染，导出 default 组件，**不要 `import 'vue'`**。在 `config.yaml` 的 `frontend` 字段声明 `admin_tabs`/`sidebar_views`/`tool_panels`/`pane_views`，每项含 `id`/`title`/`entry`（entry 为 JS 文件名，相对插件 frontend 目录）。

前端通过 `GET /api/plugins/{node_id}/{name}/frontend/{path}` 动态加载插件 JS，用 Blob URL `import()` 加载为 Vue 组件。插件 JS 应**单文件自包含**（不引用相对路径资源），否则 Blob module 无法解析。

#### 6.1 七个扩展点

| 扩展点 | 渲染位置 | 说明 |
|--------|----------|------|
| `admin_tabs` | 管理面板 tab | 在管理面板（AdminPanel）新增一个 tab |
| `sidebar_views` | 工作区侧边栏 | 在活动栏新增入口，view 名为 `plugin:<id>`；普通登录用户即可加载（`GET /api/plugins` 与前端资源不做 admin 权限限制） |
| `tool_panels` | 工作区侧边栏 | 在活动栏新增入口，view 名为 `plugin-tool:<id>`，与 `sidebar_views` 独立 |
| `pane_views` | 工作区 pane | 插件 UI 作为工作区自由分割 pane 承载，view 名为 `plugin-pane:<id>`（host 单例，同 id 至多一个 pane）。声明后活动栏「更多」菜单自动出现入口，点击在工作区打开该 pane（已存在则复用激活，否则在当前区域承载或分割出新 pane）；也可调用 `window.__jarvisOpenPane('plugin-pane:<id>')` 主动打开。若该 pane 只由插件自己的入口（如侧边栏点击）打开、不希望活动栏多一个图标，可声明 `activity_bar: false`：只注册 pane、不生成活动栏图标 |
| `context_menu_items` | 目录树右键菜单 | 在目录树右键菜单新增动作条目，点击后调用插件私有功能（`plugin/api.py` 的 `PUBLIC_FUNCTIONS` 白名单函数） |
| `file_link_handlers` | 消息中的文件路径 | 点击会话/终端消息里的文件路径时优先交给插件处理，未注册则默认在编辑器中打开 |
| `file_link_menu_items` | 消息文件路径右键菜单 | 右键会话消息里的文件路径时，在菜单中追加插件条目（内置项为「在编辑器中打开」） |

#### 6.2 context_menu_items（目录树右键菜单）

`context_menu_items` 与前四个扩展点不同：**不加载 Vue 组件**，而是声明"动作条目 + 回调函数"。每项字段：

| 字段 | 必填 | 说明 |
|------|------|------|
| `id` | 是 | 条目唯一标识（同插件内） |
| `title` | 否 | 菜单显示名（缺省用 `id`） |
| `entry` | 是 | 占位 JS 文件路径（相对插件 frontend 目录）。该扩展点不加载组件，但 `entry` 字段必须非空才能通过 `fetchPluginExtensions` 校验，可指向一个导出空对象的占位文件 |
| `icon` | 否 | 图标文件路径（相对插件 frontend 目录） |
| `display` | 否 | 回调结果展示方式。`preview` 表示回调返回的 `data.content` 是原始 Markdown 文本，前端用**会话渲染管线**（marked + mermaid/dot/plantuml 图表）渲染为 HTML 展示在预览弹窗；缺省则仅 toast「操作完成」 |

示例：

```yaml
frontend:
  context_menu_items:
    - id: preview
      title: "Markdown 预览"
      entry: frontend/menu.js
      icon: frontend/icon.svg
      display: preview
```

**回调机制**：点击菜单条目后，前端经 `POST /api/plugins/{node_id}/function-call` 调用插件 `plugin/api.py` 中**同名函数**（函数名 = 条目 `id`，或条目可声明 `callback` 字段指定函数名）。回调参数：

```json
{
  "nodeId": "master",
  "agentId": "agent-id",
  "path": "/abs/path/to/target",
  "dirPath": "/abs/path/to/dir",
  "nodeType": "file | directory | root",
  "workingDir": "/agent/working/dir",
  "plugin": "plugin-name",
  "itemId": "preview"
}
```

回调函数返回 `{"success": true, "data": {...}}`；`display: preview` 时前端按 `data.kind` 选择预览弹窗：

| `data.kind` | 弹窗 | 需要的字段 |
|-------------|------|-----------|
| 缺省（或非 `image`） | Markdown 预览弹窗（复用会话渲染管线，支持 mermaid/dot） | `content`（原始 Markdown 文本） |
| `"image"` | 图片预览弹窗（缩放 / 拖拽平移 / 旋转 / 适应窗口 / 1:1 / 复制图片） | `path`（图片绝对路径）；可选 `title`、`mime`、`size` |

图片是二进制，不适合塞进 function-call 的 JSON 响应：`kind: "image"` 时回调**只需返回元信息**，
图片字节由前端经 `POST /api/node/{node_id}/file-content-base64` 读取（权限 `file:read`）后以 data URL 展示。
内置示例：`builtin/plugins/md-preview/`（Markdown）、`builtin/plugins/image-preview/`（图片）。

#### 6.3 file_link_handlers（消息文件路径点击处理器）

会话消息与终端输出中的文件路径会被渲染为可点击链接。点击时的**默认行为是在编辑器中打开**该文件；
`file_link_handlers` 让插件按条件接管这一行为（例如对 Markdown 文件直接弹预览）。

与 `context_menu_items` 一样是**纯声明式回调**，不加载 Vue 组件，因此 `entry` 可省略。每项字段：

| 字段 | 必填 | 说明 |
|------|------|------|
| `id` | 是 | 处理器唯一标识（同插件内） |
| `title` | 否 | 展示名（缺省用 `id`） |
| `callback` | 否 | 回调函数名（须在 `plugin/api.py` 的 `PUBLIC_FUNCTIONS` 白名单内），缺省用 `id` |
| `match` | 否 | 命中条件。目前支持 `ext`（扩展名数组，含点、大小写不敏感，如 `[".md", ".markdown"]`）。缺省或非对象表示匹配任意文件 |
| `display` | 否 | 回调结果展示方式。`preview` 表示交给宿主的预览弹窗：`data.kind === "image"` 时打开图片预览弹窗，否则把 `data.content` 当 Markdown 渲染；缺省则视为插件已自行处理（宿主不再额外动作） |

示例（内置 `md-preview` 插件）：

```yaml
frontend:
  file_link_handlers:
    - id: preview-file-link
      title: "Markdown 预览"
      callback: preview_markdown
      match:
        ext: [".md", ".markdown"]
      display: preview
```

**分发规则**：

1. 点击路径后先解析为「节点 + 绝对路径」并校验文件存在（不存在只提示、不打开）；
2. 按扩展清单顺序取**第一个** `match` 命中的处理器，经 `POST /api/plugins/{node_id}/function-call` 调用其回调；
3. 回调成功且 `display: preview` 时打开预览弹窗；回调失败/异常则 **toast 提示并回退到编辑器打开**，不会中断用户操作；
4. 未注册任何处理器时，行为与未引入该扩展点完全一致（编辑器打开）。

回调参数：`{ nodeId, agentId, path, workingDir, plugin, itemId }`，返回 `{"success": true, "data": {...}}`。

#### 6.4 file_link_menu_items（消息文件路径右键菜单）

会话消息中的文件路径不仅可点击，还可以**右键**。右键时的菜单固定包含内置项「在编辑器中打开」，
`file_link_menu_items` 让插件按条件往这个菜单里追加自己的条目（例如「用 AI 解释此文件」）。

与 `file_link_handlers` 一样是**纯声明式回调**，不加载 Vue 组件，因此 `entry` 可省略。每项字段：

| 字段 | 必填 | 说明 |
|------|------|------|
| `id` | 是 | 条目唯一标识（同插件内） |
| `title` | 否 | 菜单显示名（缺省用 `id`） |
| `callback` | 否 | 回调函数名（须在 `plugin/api.py` 的 `PUBLIC_FUNCTIONS` 白名单内），缺省用 `id` |
| `match` | 否 | 命中条件。目前支持 `ext`（扩展名数组，含点、大小写不敏感）。缺省或非对象表示对任意文件显示该条目 |
| `icon` | 否 | 图标文件路径（相对插件 frontend 目录），缺省用内置图标 |
| `display` | 否 | 回调结果展示方式。`preview` 表示交给宿主的预览弹窗（`data.kind === "image"` 走图片预览，否则把 `data.content` 当 Markdown 渲染）；缺省则仅 toast「操作完成」 |

示例（内置 `md-preview` 插件）：

```yaml
frontend:
  file_link_menu_items:
    - id: preview-on-right-click
      title: "Markdown 预览"
      callback: preview_markdown
      match:
        ext: [".md", ".markdown"]
      display: preview
```

**分发规则**：

1. 在会话消息中右键文件路径时，弹出「文件路径右键菜单」（不再弹出 Agent 操作菜单）；
2. 菜单首项固定为内置「在编辑器中打开」（走与左键点击相同的解析逻辑，含存在性校验）；
3. 其后按扩展清单顺序列出所有 `match` 命中的插件条目；点击后经 `POST /api/plugins/{node_id}/function-call` 调用回调；
4. 回调成功且 `display: preview` 时打开预览弹窗，否则 toast「操作完成」；回调失败 toast 错误提示；
5. 未注册任何条目时，菜单只有内置「在编辑器中打开」一项。

回调参数：`{ nodeId, agentId, path, workingDir, plugin, itemId }`，返回 `{"success": true, "data": {...}}`。

#### 6.5 统一 props（宿主自动注入）

宿主在渲染插件组件时会自动注入以下 props（插件组件通过 `props` 声明接收，未声明则忽略）：

```js
export default {
  name: 'MyView',
  props: {
    workingDir: String,   // 当前工作目录
    agentInfo: Object,    // 当前活跃 Agent 信息 { agentId, agentName, workingDir } 或 null
    userInfo: Object,     // 当前登录用户信息 { user_id, username, display_name, is_admin } 或 null
    nodes: Array,         // 节点列表 [{ node_id, status, ... }]
    gatewayUrl: String,   // 网关地址
    fetchWithAuth: Function, // 带认证的 fetch(url, options)
    getHttpProtocol: Function, // () => 'http' | 'https'
    showToast: Function,  // (message, type) 显示 toast
  },
  render(h) {
    return h('div', {}, '插件内容');
  },
};
```

#### 6.6 window.__jarvis* 接口族

插件组件也可通过全局 `window.__jarvis*` 接口访问宿主能力（无需声明 props）：

| 接口 | 签名 | 说明 |
|------|------|------|
| `__jarvisFetch` | `(url, options) => Promise<Response>` | 带认证的 fetch，自动携带 token |
| `__jarvisSendToActiveAgent` | `(text, options) => {success, agentId}` | 向当前活跃 Agent 发送提示词 |
| `__jarvisGetActiveAgentInfo` | `() => {agentId, agentName, workingDir} \| null` | 获取当前活跃 Agent 信息 |
| `__jarvisCreateAgentForTask` | `(options) => Promise<{success, agentId}>` | 创建新 Agent 处理任务 |
| `__jarvisPickDirectory` | `() => Promise<string \| null>` | 打开目录选择弹窗 |
| `__jarvisGetUserInfo` | `() => userInfo \| null` | 获取当前登录用户信息 |
| `__jarvisGetNodes` | `() => Array` | 获取节点列表（数组副本） |
| `__jarvisShowToast` | `(message, type='success')` | 显示 toast 通知 |
| `__jarvisSwitchSidebarView` | `(view) => {success}` | 切换工作区侧边栏视图（内置或 `plugin:<id>`/`plugin-tool:<id>`） |
| `__jarvisOpenPanel` | `(kind) => {success}` | 打开面板/导航（admin/settings/workspace/git/plugins/topology/docs） |
| `__jarvisOpenPane` | `(view) => {success}` | 在工作区打开插件 pane（`view` 为 `plugin-pane:<id>`）。已存在则复用激活，否则在当前区域承载或分割出新 pane |
| `__jarvisOpenFile` | `(path, options) => Promise<{success, path, agentId}>` | 在工作区编辑器中打开文件。`options` 可选 `{agentId}` 或 `{nodeId, workingDir}`（未指定时按路径反查已打开目录，或按节点+目录建立虚拟会话） |
| `__jarvisGetGatewayInfo` | `() => {host, port, protocol}` | 获取当前网关信息 |
| `__jarvisDagEditor` | `() => Component` | 获取宿主通用 DAG 编辑器组件（无参数）。props：`nodes: [{id, label, sublabel?, dependsOn?}]`、`selected: string`、`nodeWidth?`、`nodeHeight?`；事件：`update:nodes`、`update:selected`、`node-click`、`node-add`、`node-remove`、`edge-add`（成环时 `{ok:false, reason:'cycle'}`）。插件在模板中用 `<component :is="DagEditor" :nodes="nodes" :selected="sel" @update:nodes="onNodes" @update:selected="onSelect" @edge-add="onEdgeAdd" />` 即可获得点击选中、拖拽建依赖（防环）、节点删除能力；宿主不可用时返回 `null`，插件应保留自身回退实现 |

#### 6.7 事件订阅

插件可通过 `window.__jarvisOn(event, handler)` 订阅宿主事件，返回取消订阅函数；`window.__jarvisOff(event, handler)` 取消订阅（handler 省略则清空该事件全部订阅）。

```js
const off = window.__jarvisOn('agent_changed', (payload) => {
  // payload: { agentId, agentName, workingDir } 或 null
  console.log('当前 Agent 变化', payload);
});
// 组件卸载时清理
// off();
```

| 事件 | payload | 触发时机 |
|------|---------|----------|
| `agent_changed` | `{agentId, agentName, workingDir} \| null` | 当前活跃 Agent 变化 |
| `token_changed` | `{token}` | token 变化（登出为 null） |
| `user_changed` | `{userInfo} \| null` | 当前用户信息变化 |
| `nodes_changed` | `{nodes}` | 节点列表变化 |

### 7. LSP 语言服务（lsp/，可选）

插件可在 `config.yaml` 声明 `lsp.languages`，为指定语言注册 LSP 服务器。声明会按语言名**深度合并**进全局 `lsp.languages` 配置（与用户手动写在全局 `~/.jarvis/config.yaml` 的 `lsp.languages` 等效），插件安装后免重启生效、卸载后自动撤销，无需用户手动配置。

```yaml
lsp:
  languages:
    python:
      command: "pyright-langserver"
      args: ["--stdio"]
      file_extensions: [".py"]
      root_markers: ["pyproject.toml", "setup.py"]
```

字段说明（与全局 `lsp.languages` 一致，见 LSP 配置文档）：

| 字段 | 说明 |
|------|------|
| `command` | 启动 LSP 服务器的可执行命令（必填） |
| `args` | 传给命令的参数列表 |
| `file_extensions` | 触发该语言服务的文件扩展名列表 |
| `root_markers` | 判定项目根目录的标记文件列表 |
| `enable` | 是否启用（默认 true） |

> **⚠️ 安全提示**：`command` 会在本机启动外部语言服务器进程（与 `mcp` 的 `command` 同级别）。安装插件前请确认插件来源可信、`command` 指向的是预期程序。插件能力展示中会明确标注该提示。
>
> **合并语义**：多插件声明同一语言时按语言名深度合并（`file_extensions`/`args`/`root_markers` 等列表字段追加合并），不同语言互不覆盖；优先级为「项目配置 > 后加载插件 > 前加载插件 > 内置默认」。

### 8. 事件回调（event_callbacks/，可选）

插件可在 `config.yaml` 声明 `event_callbacks`，注册插件自带的事件回调，在 Agent 生命周期事件（任务开始/完成、工具调用前后、模型调用前后、总结前后等）被触发时执行。声明会合并进全局配置，插件安装后免重启生效、卸载后自动撤销。

```yaml
event_callbacks:
  # 形式一：字符串目录（自动探测事件，默认 event_bus）
  - "{{plugin_dir}}/callbacks"
  # 形式二：字典（显式声明事件与注册目标）
  - dir: "{{plugin_dir}}/callbacks"
    events: ["task_started", "task_completed"]
    target: "event_bus"
```

字段说明：

| 字段 | 说明 |
|------|------|
| `dir` | 回调目录绝对路径（必填，用 `{{plugin_dir}}` 占位） |
| `events` | 事件短名列表（可选，缺省时自动探测目录内 .py 文件按文件名匹配） |
| `target` | 注册目标（可选，默认 `event_bus`）：`event_bus` 通知型 / `hook` 拦截型 / `modifier` 修改型 |

**回调文件约定**：目录内每个 `.py` 文件（跳过 `__init__.py`）按文件名前缀匹配事件短名，如 `task_started_cb.py` → `task_started`。文件内按优先级提供回调（任一命中即注册）：

- 模块级可调用对象：`<event>_cb`
- 工厂方法返回单个或多个可调用对象：`get_<event>_cb()` / `register_<event>_cb()`

```python
# callbacks/task_started_cb.py
def task_started_cb(agent, **kwargs):
    """任务开始时被调用（event_bus 通知型）。"""
    print(f"任务开始: {kwargs.get('name', '')}")
```

**事件短名与 target 约束**：

| 事件短名 | 触发时机 | 允许 target |
|----------|----------|-------------|
| `before_tool_call` | 工具调用前 | `event_bus` / `hook` |
| `after_tool_call` | 工具调用后 | `event_bus` |
| `task_started` | 任务开始 | `event_bus` |
| `task_completed` | 任务完成 | `event_bus` |
| `before_summary` | 总结前 | `event_bus` / `modifier` |
| `after_summary` | 总结后 | `event_bus` |
| `before_addon_prompt` | 附加提示前 | `event_bus` |
| `after_addon_prompt` | 附加提示后 | `event_bus` |
| `before_history_clear` | 历史清理前 | `event_bus` |
| `after_history_clear` | 历史清理后 | `event_bus` |
| `before_model_call` | 模型调用前 | `event_bus` / `modifier` |
| `after_model_call` | 模型调用后 | `event_bus` / `modifier` |
| `interrupt_triggered` | 中断触发 | `event_bus` |
| `before_tool_filter` | 工具筛选前 | `event_bus` |
| `tool_filtered` | 工具筛选后 | `event_bus` |

- **`hook`（拦截型）**：仅支持 `before_tool_call`，回调返回 `False` 可拦截工具执行；同时订阅 EventBus 作为通知。
- **`modifier`（修改型）**：仅支持 `before_model_call` / `after_model_call` / `before_summary`，回调返回修改后的值。
- **`event_bus`（通知型）**：全部 14 个事件均支持，回调在事件触发时被调用，返回值不参与逻辑。
- target 与事件不匹配时（如 `hook` + `task_started`）会**显式告警并跳过**，不会静默降级。

> **与旧字段的关系**：`before_tool_call_cb_dirs` / `after_tool_call_cb_dirs` / `before_model_call_cb_dirs` / `summary_cb_dirs` 四个旧字段仍受支持（向后兼容），`event_callbacks` 是新增的统一入口，两者可共存。

#### 示例：工具调用白名单门禁（拦截型 hook）

下面是一个完整的示例插件，用 `hook` 目标实现**工具调用白名单门禁**：只允许 Agent 调用白名单内的工具，其余一律拦截。插件目录结构：

```text
tool-whitelist/
├── config.yaml
└── callbacks/
    └── before_tool_call_cb.py
```

`config.yaml`（声明回调目录，`target: hook` 表示拦截型）：

```yaml
name: tool-whitelist
description: 工具调用白名单门禁（event_callbacks hook 示例）
version: 0.1.0
license: MIT
event_callbacks:
  - dir: "{{plugin_dir}}/callbacks"
    events: ["before_tool_call"]
    target: "hook"
```

`callbacks/before_tool_call_cb.py`（hook 回调，返回 `False` 拦截工具执行）：

```python
# 工具调用白名单：仅允许这些工具被 Agent 调用
ALLOWED_TOOLS = {"execute_command", "read_file", "write_file"}


def before_tool_call_cb(agent, **kwargs):
    """工具调用前被调用；返回 False 拦截工具执行。"""
    tool_name = kwargs.get("tool_name", "")
    if tool_name not in ALLOWED_TOOLS:
        print(f"🚫 工具 {tool_name} 不在白名单，已拦截")
        return False
    return True
```

安装该插件后，Agent 调用白名单外的工具会被 `hook` 拦截（返回 `工具 xxx 被 hook 拦截`），实现强制权限门禁。回调文件支持 `# requirements:` 头声明额外依赖（如 `# requirements: requests`），加载时会自动安装。

### 9. 模型供应商（platforms/，可选）

插件可在 `config.yaml` 声明 `platforms`，注册插件自带的**模型供应商（Platform）实现**，安装后自动加载到 `PlatformRegistry`，与内置 `openai`/`claude`/`jev` 平台并列可用：

```yaml
platforms:
  - "{{plugin_dir}}/platforms"
```

`platforms` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内为 `BasePlatform` 子类（每个 `.py` 文件一个平台实现），复用现有 `load_platform_from_dir` + `check_platform_implementation` 校验机制（需实现 `chat`/`name`/`delete_chat`/`set_system_prompt`/`set_model_name`/`get_model_list` 等必需方法）。

**典型场景**：新 LLM API、本地模型、代理网关、私有部署模型。第三方模型供应商可做成插件分发，安装即得新模型供应商。

**与全局平台目录的关系**：`platforms` 扩展点声明的目录会**追加**到 `PlatformRegistry` 扫描路径（用户全局 `~/.jarvis/models/` 目录与内置平台目录仍然生效），插件平台与内置/用户平台重名时插件平台**覆盖**（打印告警）。

**卸载撤销**：插件卸载时，其注册的平台会从 `PlatformRegistry` 精确移除（可逆效应，见 `PluginRegistry`）。

### 10. 定时任务动作（timer_actions/，可选）

插件可在 `config.yaml` 声明 `timer_actions`，注册插件自带的**定时任务动作类型**，安装后自动加载到 `TimerActionRegistry`，创建定时任务时 `action.type` 即可选用插件注册的动作类型，到点后由插件的动作函数执行逻辑：

```yaml
timer_actions:
  - "{{plugin_dir}}/timer_actions"
```

`timer_actions` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一导出动作：

**形式一：模块级 `timer_action(name, params)` 函数**（单个动作）

```python
# timer_actions/sync_action.py
TIMER_ACTION_NAME = "plugin_sync"          # 动作名（可选，缺省用文件名 stem）
TIMER_ACTION_DESCRIPTION = "定时执行插件同步"  # 动作描述（可选）


def timer_action(name, params):
    """到点后由 gateway 调用，name 为动作名、params 为创建定时任务时传入的参数。"""
    return "synced"
```

**形式二：`register_timer_actions()` 工厂**（返回 `(name, function[, description])` 元组列表，可一次注册多个动作）

```python
# timer_actions/multi_actions.py
def register_timer_actions():
    return [
        ("plugin_sync2", lambda name, params: "ok", "第二个动作"),
        ("plugin_sync3", lambda name, params: "ok"),
    ]
```

**动作函数签名**：`timer_action(name, params)`，`name` 为动作名、`params` 为创建定时任务时 `action.params` 传入的字典。动作执行在 gateway 进程内，由 `TimerManager` 到点触发；执行异常会被捕获并打印告警，不影响其它定时任务。

**典型场景**：定时同步、定时清理、定时拉取数据、定时触发外部系统等自定义周期任务。

**与内置动作类型的关系**：内置 `create_agent` / `run_shell_command` / `capability_call` 仍可用；插件注册的动作类型与内置类型重名时插件动作**覆盖**（打印告警）。

**卸载撤销**：插件卸载时，其注册的定时动作会从 `TimerActionRegistry` 精确移除（可逆效应，见 `PluginRegistry`），已创建的引用该动作的定时任务到点执行时会被安全忽略。

### 11. 审计扩展（audit/，可选）

插件可在 `config.yaml` 声明 `audit`，注册插件自带的**审计事件类型**与**审计 sink**，安装后自动加载到 `AuditSinkRegistry`。审计事件写入本地文件后，会同时把**脱敏后**的数据分发到插件注册的 sink（如推送到外部 SIEM / 数据库 / 消息队列）：

```yaml
audit:
  event_types:                 # 插件自定义审计事件类型（字符串列表）
    - "plugin_sync"
  sinks:                       # 插件审计 sink 实现目录（目录列表）
    - "{{plugin_dir}}/audit_sinks"
```

**`event_types`（自定义事件类型）**：字符串列表，声明插件自定义的审计事件类型。声明会按插件名登记到 `PluginRegistry`（来源追踪），插件卸载时精确撤销；插件在审计日志中即可用这些事件类型记录自己的业务动作。

**`sinks`（审计 sink 目录）**：目录列表（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一导出 sink：

**形式一：模块级 `audit_sink(event_type, data)` 函数**（单个 sink）

```python
# audit_sinks/webhook_sink.py
AUDIT_SINK_NAME = "webhook_sink"          # sink 名（可选，缺省用文件名 stem）
AUDIT_SINK_DESCRIPTION = "推送审计事件到外部 webhook"  # sink 描述（可选）


def audit_sink(event_type, data):
    """审计事件写入本地文件后被调用，event_type 为事件类型、data 为脱敏后的字典。"""
    return "pushed"
```

**形式二：`register_audit_sinks()` 工厂**（返回 `(name, function[, description])` 元组列表，可一次注册多个 sink）

```python
# audit_sinks/multi_sinks.py
def register_audit_sinks():
    return [
        ("siem_sink", lambda event_type, data: "ok", "推送审计事件到 SIEM"),
        ("mq_sink", lambda event_type, data: "ok"),
    ]
```

**sink 函数签名**：`audit_sink(event_type, data)`，`event_type` 为审计事件类型、`data` 为**脱敏后**的审计数据字典（敏感字段如密码已被 `***` 替换，插件 sink 不应自行记录未脱敏数据）。sink 执行在审计写入链路内，**异常会被捕获并记录，不影响主审计链路**（降级策略）。

**典型场景**：安全审计对接外部 SIEM、审计事件推送消息队列、审计数据入库、自定义告警通知。

**与内置审计的关系**：`audit` 扩展点仅在审计功能开启时生效（`is_enable_audit()`）；插件注册的 sink 与事件类型不改变内置审计日志的写入行为，仅作为额外分发目标。

**卸载撤销**：插件卸载时，其注册的审计 sink 与自定义事件类型会从 `AuditSinkRegistry` / `PluginRegistry` 精确移除（可逆效应，见 `PluginRegistry`），已注册的 sink 不再接收新的审计事件。

### 12. 消息类型扩展（message_types/，可选）

插件可在 `config.yaml` 声明 `message_types`，注册插件自带的**网关消息类型**，安装后自动加载到 `MessageTypeRegistry`。网关收到节点上报的、未被内置消息类型处理的 `type` 时，会分发到插件注册的处理函数执行，返回值作为响应回传给节点：

```yaml
message_types:
  - "{{plugin_dir}}/message_types"
```

`message_types` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一导出消息处理函数：

**形式一：模块级 `message_handler(message)` 函数**（单个消息类型）

```python
# message_types/sync_handler.py
MESSAGE_TYPE_NAME = "plugin_sync"          # 消息类型名（可选，缺省用文件名 stem）
MESSAGE_TYPE_DESCRIPTION = "处理插件同步消息"  # 消息类型描述（可选）


def message_handler(message):
    """网关收到该类型消息后被调用，message 为节点上报的消息字典。"""
    return {"result": "synced"}
```

**形式二：`register_message_types()` 工厂**（返回 `(name, function[, description])` 元组列表，可一次注册多个消息类型）

```python
# message_types/multi_handlers.py
def register_message_types():
    return [
        ("plugin_sync2", lambda message: {"result": "ok"}, "第二个消息类型"),
        ("plugin_sync3", lambda message: {"result": "ok"}),
    ]
```

**处理函数签名**：`message_handler(message)`，`message` 为节点上报的完整消息字典。处理函数运行在 **gateway 进程内**，返回值作为响应回传给节点：返回裸 dict 时自动包装为节点消息（`type` 取消息类型名、`request_id` 沿用请求的 `request_id`）；返回 `None` 时按未处理走原逻辑。**处理函数异常会被捕获并返回错误响应（`PLUGIN_MESSAGE_HANDLER_FAILED`），不阻断连接**。

**典型场景**：自定义节点与网关间的业务消息协议、插件私有消息类型、节点上报自定义事件等。

**与内置消息类型的关系**：内置消息类型（如 `agent_update` / `node_status` / `tool_result` 等）仍由内置 if-chain 处理；插件注册的消息类型与内置类型重名时**内置类型优先**，插件类型不会覆盖内置处理。

**卸载撤销**：插件卸载时，其注册的消息类型会从 `MessageTypeRegistry` 精确移除（可逆效应，见 `PluginRegistry`），已注册的消息类型不再被分发。

### 13. Agent 类型扩展（agent_types/，可选）

插件可在 `config.yaml` 声明 `agent_types`，注册插件自带的**全新 Agent 类型**（自定义执行入口/运行逻辑），安装后自动加载到 `AgentTypeRegistry`。创建 Agent 时 `agent_type` 即可选用插件注册的类型，由插件声明的 `entry_point` 可执行入口启动：

```yaml
agent_types:
  - name: "chat_agent"
    entry_point: "my_plugin_chat_agent"   # 可执行入口（可执行文件/命令名）
    description: "专用对话 Agent"
    args: ["--mode", "acp"]               # 可选：启动参数（拼在入口之后）
    env:                                  # 可选：子进程环境变量
      ACP_FOO: "1"
```

`agent_types` 声明的是**对象数组**，每项含 `name`（类型名，创建 Agent 时 `agent_type` 使用）、`entry_point`（可执行入口，由 AgentManager 解析启动）与可选 `description`（类型描述）、`args`（启动参数列表，拼在入口之后、网关 flag 之前）、`env`（子进程环境变量，合并到 Agent 子进程环境，不覆盖网关已注入的 `JARVIS_AUTH_TOKEN`/`JARVIS_LLM_GROUP`/`JARVIS_NODE_ID`）。与 `agent_definition_dirs`（定义 Agent 实例）互补：前者是「用现有类型配实例」，后者是「造新类型」。

**主配置入口**：除插件 `config.yaml` 外，主配置 `~/.jarvis/config.yaml` 的顶层 `agent_types` 字段也可声明同构的类型列表（`plugin=None`，不参与插件卸载撤销）。**同名时插件优先**：已被插件声明的类型名，主配置同名项会被跳过。

**消费方式**：`AgentManager` 创建 Agent 时会把插件/主配置注册的 Agent 类型合并到入口点解析（`_get_agent_entry_points`），`agent_type` 传入扩展类型名即可启动对应入口；`_build_command` 会拼接类型声明的 `args`，`create_agent` 会合并类型声明的 `env`。**内置类型（`agent`/`code_agent`）优先，扩展类型不覆盖内置**。

**典型场景**：插件提供专用执行入口（如自定义代码执行器、专用对话 Agent、领域专用 Agent），用户创建 Agent 时选用插件类型。

**卸载撤销**：插件卸载时，其注册的 Agent 类型会从 `AgentTypeRegistry` 精确移除（可逆效应，见 `PluginRegistry`），已注册的 Agent 类型不再可用于创建 Agent；主配置声明的类型不受插件卸载影响。

**ACP 路径（网关内置 ACP client）**：Web Gateway 内置了 ACP（Agent Client Protocol）桥接（`src/jarvis/jarvis_web_gateway/acp_bridge.py`），网关作为 ACP client 通过 stdio 启动外部 ACP agent 子进程（如 Claude Code、Gemini CLI）。声明的 `entry_point`/`args`/`env` 直接作为 ACP agent 的启动命令与参数/环境。相关接口：

- `GET /api/acp/agent-types`：列出可作为 ACP agent 的 agent_types；
- `POST /api/acp/sessions`：创建 ACP 会话（`agent_type` + `working_dir` + 可选 `access_acl` + 可选 `mcp_servers`）；
- `GET /api/acp/sessions`：列出当前用户可读的会话；
- `POST /api/acp/sessions/{id}/prompt`：发送提示并等待完成；
- `POST /api/acp/sessions/{id}/cancel`：取消当前 prompt；
- `DELETE /api/acp/sessions/{id}`：关闭会话（owner/admin）；
- `WS /api/acp/sessions/{id}/ws`：订阅事件并回填 `permission_response` / `elicitation_response` 决策。

**会话级能力路由**（均需 `verify_token`，返回 `{"success": true, "result": ...}` 或 `{"success": false, "error": ...}`；读权限 `read`，其余 `interact`）：

- `POST /api/acp/sessions/{id}/mode`（`mode_id`）：切换会话模式；
- `POST /api/acp/sessions/{id}/config`（`config_id` + `value`）：设置会话配置项；
- `POST /api/acp/sessions/{id}/title`（`title`）：设置会话标题；
- `GET /api/acp/sessions/{id}/status`：查询会话状态；
- `GET /api/acp/sessions/{id}/options`：查询可用模式与配置项；
- `POST /api/acp/sessions/{id}/fork`（`cwd` / `cursor_id`）：fork 会话；
- `POST /api/acp/sessions/{id}/load`（`acp_session_id` / `cwd`）：加载指定 ACP 会话；
- `POST /api/acp/sessions/{id}/resume`（`acp_session_id` / `cwd`）：恢复指定 ACP 会话；
- `GET /api/acp/sessions/{id}/agent-sessions`（query `cwd`/`cursor`/`archived`）：列出 agent 侧会话；
- `DELETE /api/acp/sessions/{id}/agent-sessions`（query `acp_session_id`）：删除 agent 侧会话；
- `POST /api/acp/sessions/{id}/archive`（`unarchive`）：归档/取消归档会话；
- `POST /api/acp/sessions/{id}/close-agent-session`：关闭 agent 侧会话（不销毁网关侧会话记录）；
- `POST /api/acp/sessions/{id}/authenticate`（`method_id`）：触发 agent 认证；
- `GET /api/acp/sessions/{id}/auth-status`：查询 agent 认证状态；
- `POST /api/acp/sessions/{id}/logout`：登出 agent；
- `GET /api/acp/sessions/{id}/providers`：列出 agent 侧 provider；
- `POST /api/acp/sessions/{id}/providers`（`provider_id`/`api_type`/`base_url`/`headers`）：配置 provider；
- `DELETE /api/acp/sessions/{id}/providers/{provider_id}`：禁用 provider。

**客户端能力**（网关作为 ACP client 实现）：

- **文件系统**：`fs/read_text_file`/`fs/write_text_file` 按 ACP 协议由 client（网关）提供，网关侧直接读写并限制在会话 `working_dir` 内（相对路径按 `working_dir` 解析，越界或符号链接逃逸一律拒绝）。
- **终端**：`terminal/create`/`output`/`wait_for_exit`/`kill`/`release` 在网关侧启动子进程（cwd 限制在 `working_dir` 内），输出缓冲默认上限 1 MiB（超限丢头部并置 `truncated`）。
- **MCP**：创建会话时传 `mcp_servers`（`stdio`/`sse`/`streamable`|`http` 配置列表），网关侧创建对应 MCP 客户端并响应 agent 的 `mcp/message`（支持 `ping`/`tools/list`/`tools/call`/`resources/list`/`resources/read`）。
- **elicitation**：agent 的 `elicitation/create` 转发前端（WS 事件 `elicitation_request`），等待前端 `elicitation_response`（`action`: `accept`/`decline`/`cancel`，`content` 为表单值）；超时/取消按 `cancel` 处理；`elicitation/complete` 转发为 `elicitation_complete`。
- **认证状态**：agent 的 `auth/status_update` 转发为 WS 事件 `auth_status_update`（`state` + `accounts`）。

**unstable 协议**：elicitation / auth 状态 / session fork|archive|status|options|title|resume|close / auth status / providers 等 ACP unstable 方法需要 `use_unstable_protocol=True`，网关创建连接时已透传。

会话带 `owner_id`/`access_acl`（`read`/`interact`），语义与 `AgentInfo` 一致。

### 14. 网关扩展（gateway/，可选）

插件可在 `config.yaml` 声明 `gateway`，向网关注册**自定义 API 路由**与**网关中间件**，安装后自动挂载到 `GatewayExtensionRegistry`：

```yaml
gateway:
  routes:
    - path: "/api/plugins/dhttp/webhook"
      method: "POST"
      handler: "{{plugin_dir}}/gateway_routes"      # 实现目录
  middleware:
    - name: "audit_middleware"
      handler: "{{plugin_dir}}/gateway_middleware"  # 实现目录
```

`gateway` 声明的是**对象**，含 `routes`（自定义网关 API 路由对象数组）与 `middleware`（网关中间件对象数组）：

- `routes` 每项含 `path`（路由路径，如 `/api/plugins/dhttp/webhook`）、`method`（HTTP 方法，默认 `GET`）与 `handler`（实现目录，目录内 `.py` 导出 `route_handler(request)` 函数，返回 JSON 可序列化对象）。插件路由**默认带 token 认证**（`verify_token`，支持 `Authorization: Bearer <token>` 与 `X-Jarvis-Token`），与内置路由冲突时不挂载并告警，不覆盖内置路由。
  - **后台执行模式**（可选）：路由项可加 `background: true`，声明该路由为**后台执行**——调用时立即返回 `202 Accepted` + `task_id`，handler 在独立后台线程池执行，**不占用网关默认线程池**，避免耗时操作（如调用外部服务、长任务处理）阻塞网关其他正常请求与流程。后台任务可通过 `GET /api/plugins/tasks/{task_id}`（同样带 token 认证）查询状态（`pending`/`running`/`completed`/`failed`）与结果/错误。
  - **async handler**（可选）：`route_handler` 也可声明为 `async def route_handler(request)`，此时作为 FastAPI async 端点直接执行，不占用线程池，适合 IO 密集型异步操作。
- `middleware` 每项含 `name`（中间件名）与 `handler`（实现目录，目录内 `.py` 导出 `middleware_handler(request, call_next)` 函数，在 `call_next(request)` 前后实现拦截/增强逻辑）。中间件按声明顺序挂载到网关，对所有请求生效。

**消费方式**：网关启动（`create_app`）时 `GatewayExtensionRegistry.load_plugin_gateway(app, verify_token)` 把插件声明的路由/中间件挂载到 FastAPI app；插件安装/卸载时 `reload_plugin_gateway()` 免重启重挂载，使变更立即生效。

**典型场景**：插件提供自定义 HTTP 接口（如 webhook 接收、自定义 API 端点）或对网关请求做统一拦截/审计/改造（如请求日志、响应头注入）。

**卸载撤销**：插件卸载时，其注册的网关路由/中间件会从 `GatewayExtensionRegistry` 精确移除并重挂载剩余扩展（可逆效应，见 `PluginRegistry`），已挂载的插件路由/中间件不再生效。

### 15. 工具调用解析器（tool_call_parsers/，可选）

插件可在 `config.yaml` 声明 `tool_call_parsers`，注册插件自带的**工具调用解析器**，让 Jarvis 能识别新的 tool_call 文本格式，而无需修改内核代码（Issue #377）：

```yaml
tool_call_parsers:
  - "{{plugin_dir}}/tool_call_parsers"
```

`tool_call_parsers` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一导出解析器：

**形式一：模块级 `parse_tool_calls(content)` 函数**（单个解析器）

```python
# tool_call_parsers/my_fmt.py
TOOL_CALL_PARSER_NAME = "my_fmt"            # 解析器名（可选，缺省用文件名 stem）
TOOL_CALL_PARSER_PRIORITY = 10              # 优先级（可选，缺省 0，越大越先执行）
TOOL_CALL_PARSER_DESCRIPTION = "自定义格式"  # 描述（可选）

def parse_tool_calls(content):
    """解析模型原始响应，返回 [{"name": <工具名>, "arguments": <dict>}, ...]；
    未命中返回空列表（不要抛异常）。"""
    return []
```

**形式二：`register_tool_call_parsers()` 工厂**（返回 `(name, function[, priority[, description]])` 元组列表，可一次注册多个解析器）

```python
# tool_call_parsers/multi_fmt.py
def register_tool_call_parsers():
    return [
        ("fmt_a", _parse_a, 20, "格式A"),
        ("fmt_b", _parse_b, 10),
    ]
```

**执行语义**：

- 插件解析器按 `priority` **降序先于内置解析器执行**（同优先级按解析器名升序，保证确定性）；结果与内置解析器结果合并，最后统一按「是否为已注册工具名」过滤。
- **异常隔离**：单个解析器抛异常或返回非列表时被记录告警并跳过，不影响其他解析器与内置解析器，也不会中断主流程。
- **内置兜底不变**：Jarvis 内置的 9 个解析器（`<tool_call>` / `<|tool_call_begin|>` / `工具名(JSON)` / `工具名+JSON` / `arg_key-arg_value` / XML 标签 / XML 参数 / `<tool_calls>` / markdown 代码块）与最后的模糊 JSON 兜底全部保留。**未声明任何插件解析器时，行为与引入本扩展点前完全一致**。
- **典型场景**：新模型输出专有 tool_call 标记、私有协议/网关转发的特殊格式、需要纠偏的畸形输出。

**消费方式**：网关启动（`create_app`）时 `ToolCallParserRegistry.load_plugin_parsers()` 加载插件解析器并注册撤销器；`ToolRegistry._extract_tool_calls` 在解析入口最先调用 `ToolCallParserRegistry.parse(content)`。插件安装/卸载/启用/禁用时 `reload_plugin_parsers()` 免重启重载，使变更立即生效。

**卸载撤销**：插件卸载时，其注册的解析器会从 `ToolCallParserRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件与非插件来源的解析器不受影响。

### 16. 工具结果渲染器（tool_result_renderers/，可选，接口版本 1.3）

插件可在 `config.yaml` 声明 `tool_result_renderers`，注册插件自带的**工具结果渲染器**，接管工具结果的呈现方式，而无需修改内核代码（Issue #378）。

```yaml
tool_result_renderers:
  - "{{plugin_dir}}/tool_result_renderers"
```

`tool_result_renderers` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一导出渲染器：

**形式一：模块级 `render(tool_name, result, context)` 函数**（单个渲染器）

```python
# tool_result_renderers/my_renderer.py
TOOL_NAMES = ["web_search", "fetch_url"]        # 负责的工具名；空列表或不声明表示匹配所有工具，支持 "*" 通配
TOOL_RESULT_RENDERER_NAME = "my_renderer"       # 渲染器名（可选，缺省用文件名 stem）
TOOL_RESULT_RENDERER_PRIORITY = 10              # 优先级（可选，缺省 0，越大越先执行）
TOOL_RESULT_RENDERER_DESCRIPTION = "搜索结果摘要"  # 描述（可选）


def render(tool_name, result, context):
    """返回渲染后的文本；返回 None 表示不处理，交给下一个渲染器/内置默认。

    result:  {"success": bool, "stdout": str, "stderr": str}
    context: {"agent": Agent, "arguments": dict, "elapsed_time": float, "platform": ...}
    """
    return None
```

**形式二：`register_tool_result_renderers()` 工厂**（返回 `(name, function[, tool_names[, priority[, description]]])` 元组列表，可一次注册多个渲染器）

```python
# tool_result_renderers/multi.py
def register_tool_result_renderers():
    return [
        ("render_a", _render_a, ["tool_a"], 20, "工具A渲染器"),
        ("render_b", _render_b, ["*"], 10),
    ]
```

**执行语义**：

- **匹配顺序**：`TOOL_NAMES` 精确匹配的渲染器 → 通配渲染器（`*` 或空列表）→ 内置默认。同一档内按 `priority` 降序（同优先级按渲染器名升序，保证确定性）。
- **链式降级**：渲染器返回 `None` 时交给下一个渲染器；全部返回 `None` 时回退内置默认呈现（`<stdout>`/`<stderr>` 包裹），**未声明任何插件渲染器时行为与引入本扩展点前完全一致**。
- **异常隔离**：单个渲染器抛异常或返回非 `str` 且非 `None` 时被记录告警并跳过，不影响其他渲染器，也不会中断工具调用本身。
- **与 `tool_output_sanitizer` 的关系**：渲染器**替换** `_format_tool_output` 的输出，之后仍会走 `_compress_output`（空白折叠/JSON 压缩/重复行合并）、追加 `<execution_time>`、超长输出落盘；`tool_output_sanitizer` 在**渲染之后**执行，清洗最终文本。
- **典型场景**：把 JSON 结果渲染成精简表格/摘要、把长日志折叠成关键片段、按工具定制更省 token 的呈现格式。

**消费方式**：网关启动（`create_app`）时 `ToolResultRendererRegistry.load_plugin_renderers()` 加载插件渲染器并注册撤销器；`ToolRegistry._render_tool_output` 在原生协议（`execute_native_tool_call`）与文本协议（`handle_tool_calls`）两条结果呈现链路中统一调用。插件安装/卸载/启用/禁用时 `reload_plugin_renderers()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。

**卸载撤销**：插件卸载时，其注册的渲染器会从 `ToolResultRendererRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件与非插件来源的渲染器不受影响。

### 17. Prompt 片段（prompt_segments/，可选，接口版本 1.4）
插件可在 `config.yaml` 声明 `prompt_segments`，以**声明式**方式参与 prompt 组装：注册「命名片段 + 插入锚点」，把插件自己的说明、上下文注入到 system prompt 或本轮消息中，而无需修改内核代码（Issue #379）。
```yaml
prompt_segments:
  - "{{plugin_dir}}/prompt_segments"
```
`prompt_segments` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册片段：
**形式一：模块级 `SEGMENT` + `render(ctx)`**（单个片段）
```python
# prompt_segments/my_context.py
SEGMENT = {
    "id": "my_plugin_context",       # 片段 ID（可选，缺省用文件名 stem）
    "anchor": "system_prompt",       # 锚点，见下表（缺省 system_prompt）
    "priority": 100,                 # 同锚点内排序，小的在前（缺省 100）
    "enabled": lambda ctx: True,     # 可选：按运行时条件启用
    "description": "我的上下文说明",  # 可选
}
def render(ctx):
    """返回要插入的文本；返回 None 表示本轮不插入。
    ctx: {"agent", "anchor", "model", "messages", "tools", "variables"}
    """
    return "当前工作目录：{{cwd}}，模型：{{model}}"
```
**形式二：`register_prompt_segments()` 工厂**（返回 `(id, render[, anchor[, priority[, enabled[, description]]]])` 元组列表，可一次注册多个片段）
```python
# prompt_segments/multi.py
def register_prompt_segments():
    return [
        ("seg_a", _render_a, "system_prompt", 10, None, "片段A"),
        ("seg_b", _render_b, "user_suffix", 100),
    ]
```
**锚点（`ANCHORS`）**：
| 锚点 | 插入位置 |
| --- | --- |
| `system_prompt` | system prompt 末尾（每轮组装时生效） |
| `user_prefix` | 本轮用户消息之前 |
| `user_suffix` | 本轮用户消息之后 |
| `round_prefix` | 本轮消息最前面（内置「当前时间」之后） |

**变量插值**：片段渲染结果中的 `{{变量名}}` 由框架替换。内置变量：`cwd` / `model` / `date` / `time` / `llm_group` / `agent_name`；插件可在模块内实现 `register_prompt_variables()` 返回 `(name, getter)` 列表注册自定义变量（`getter(ctx) -> Any`）。未知变量原样保留，不做替换。
**执行语义**：
- **排序**：同锚点内按 `priority` **升序**（同优先级按片段 ID 升序，保证确定性）；片段间以空行（`\n\n`）连接。
- **条件启用**：`enabled(ctx)` 返回假值时跳过该片段。
- **异常隔离**：片段抛异常、返回非 `str` 或 `None` 时被隔离跳过，不影响其他片段与主流程。
- **向后兼容**：**未声明任何插件片段时，行为与引入本扩展点前完全一致**（system prompt 逐字符不变）。
- **典型场景**：给 system prompt 追加插件专属能力说明、按当前工作目录注入项目约定、把插件维护的动态上下文拼到本轮消息前。
**消费方式**：网关启动（`create_app`）时 `PromptSegmentRegistry.instance().load_plugin_segments()` 加载插件片段并注册撤销器；`PromptManager.build_system_prompt`（`system_prompt` 锚点）、`Agent._add_addon_prompt`（`user_prefix` / `user_suffix`）、`run_loop._augment_round_prompt`（`round_prefix`）在组装时调用 `_render_plugin_segments(anchor, ...)`。插件安装/卸载/启用/禁用时 `reload_plugin_segments()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的片段与自定义变量会从 `PromptSegmentRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件与非插件来源的片段不受影响。
### 18. 上下文压缩器（context_compressors/，可选，接口版本 1.5）
插件可在 `config.yaml` 声明 `context_compressors`，以**声明式**方式提供上下文压缩策略，替换内置的压缩流程而无需修改内核代码（Issue #380）。
```yaml
context_compressors:
  - "{{plugin_dir}}/compressors"
```
**为什么需要它**：内置压缩策略（`history_compressor.py`）把触发阈值、摘要 prompt、「先无模型修剪再摘要」的顺序都写死在代码里。不同模型上下文窗口差异巨大（32K / 128K / 200K / 1M），不同任务对「保留什么」的诉求也不同（代码任务要保留代码片段，对话任务要保留结论），插件此前只能整体接管 `before_model_call`，代价高且易与内置流程冲突。

`context_compressors` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册策略：

**形式一：模块级 `STRATEGY` + `compress(messages, ctx)`**（单个策略）
```python
# compressors/keep_recent.py
STRATEGY = {
    "id": "keep_recent",             # 策略 ID（可选，缺省用文件名 stem）
    "priority": 100,                 # 尝试顺序，小的先试（缺省 100）
    "match": {"model": "gpt-*"},     # 可选：模型名 fnmatch 通配，缺省匹配全部
    "trigger_ratio": 0.75,           # 可选：覆盖默认触发阈值（已用比例）
    "description": "保留 system 与最近若干条消息",  # 可选
}


def compress(messages, ctx):
    """返回压缩后的消息列表；返回 None 表示本策略不处理，交给下一个策略。"""
    system = [m for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    kept = rest[-20:]
    # 关键：不能切断工具调用与工具结果的配对
    while kept and kept[0].get("role") == "tool":
        kept.pop(0)
    return system + kept
```

**形式二：`register_context_compressors()` 工厂**（返回 `(id, compress[, priority[, match[, trigger_ratio[, description]]]])` 元组列表，可一次注册多个策略）
```python
# compressors/multi.py
def register_context_compressors():
    return [
        ("aggressive", _aggressive, 10, {"model": "deepseek*"}, 0.7, "激进修剪"),
        ("conservative", _conservative, 200),
    ]
```

**执行语义**：
- **顺序**：策略按 `priority` **升序**依次尝试（同优先级按策略 ID 升序，保证确定性）。
- **模型匹配**：`match.model` 用 `fnmatch` 通配（如 `deepseek*`、`gpt-*`），缺省/空表示匹配全部模型。
- **生效规则**：**首个返回非 `None` 的策略生效**，其结果经 `model_instance.set_messages()` 写回历史，随后跳过内置压缩；全部返回 `None` 时走内置压缩流程。
- **异常隔离**：策略抛异常、返回非 `list`、元素非 `dict` 或返回空列表时被隔离跳过（记录告警），不影响后续策略与主流程。
- **向后兼容**：**未声明任何插件策略时，行为与引入本扩展点前完全一致**（触发阈值、压缩流程逐字符不变）。

**`ctx` 字段**（`compress(messages, ctx)` 的第二个参数）：
| 键 | 说明 |
| --- | --- |
| `agent` | 当前 Agent 实例 |
| `model` | 平台模型实例 |
| `model_name` | 当前模型名（字符串） |
| `context_window` | 上下文窗口 token 数 |
| `token_count` | 已用 token 数 |
| `remaining_tokens` | 剩余 token 数 |
| `used_ratio` | 已用比例（0~1） |
| `trigger_reason` | 触发原因描述（如「Token限制触发」） |
| `messages` | 当前消息列表（与第一个参数相同） |

**触发阈值覆盖**：策略可声明 `trigger_ratio`（0 < ratio ≤ 1）覆盖内置默认的 **0.90**（已用比例达到该值即触发压缩）。`run_loop._resolve_compressor_trigger_ratio` 在计算触发条件前查询 `ContextCompressorRegistry.should_trigger(model_name, used_ratio)`，命中则用声明的阈值，否则沿用 0.90。

**⚠ 重要约束**：压缩是**有损**操作，策略返回的消息列表必须合法——**工具调用（`tool_calls`）与对应的工具结果消息必须成对保留，不能被打断**，否则模型会因消息结构非法而报错。

**消费方式**：网关启动（`create_app`）时 `ContextCompressorRegistry.instance().load_plugin_compressors()` 加载插件策略并注册撤销器；`run_loop.check_and_compress_context` 在压缩触发时先调用 `_apply_plugin_compression()` 尝试插件策略，未命中再走 `_adaptive_compression()` / `_summarize_and_clear_history()`。插件安装/卸载/启用/禁用时 `reload_plugin_compressors()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。

**卸载撤销**：插件卸载时，其注册的策略会从 `ContextCompressorRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的策略不受影响。

### 19. 消息渲染器（message_renderers/，可选，接口版本 1.6）
插件可在 `config.yaml` 声明 `message_renderers`，以**声明式**方式按消息类型接管消息渲染，让插件不仅能「造消息」还能「管呈现」（Issue #381）。
```yaml
message_renderers:
  - "{{plugin_dir}}/renderers"
```
**为什么需要它**：`message_types` 扩展点只能注册自定义消息类型，但注册完成后前端仍按内置的几种 `output_type` 渲染——插件只能把内容拼成 Markdown 塞进普通消息，无法做结构化呈现（表格、图表、折叠面板）。`message_renderers` 补全「能造消息 → 能管呈现」的闭环。
`message_renderers` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册渲染器：
**形式一：模块级 `RENDERER` + `render(message, ctx)`**（单个渲染器）
```python
# renderers/query_table.py
RENDERER = {
    "id": "my_json_table",                      # 渲染器 ID（可选，缺省用文件名 stem）
    "priority": 100,                            # 尝试顺序，小的先试（缺省 100）
    "match": {"message_type": ["my_plugin_query_result"]},  # 可选：消息类型匹配
    "description": "把查询结果渲染成表格",        # 可选
}
def render(message, ctx):
    """返回渲染后的 HTML 字符串；返回 None 表示本渲染器不处理，交给下一个。"""
    rows = (message.get("context") or {}).get("rows") or []
    cells = "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows
    )
    return f"<table>{cells}</table>"
```
**形式二：`register_message_renderers()` 工厂**（返回 `(id, render[, priority[, match[, description]]])` 元组列表，可一次注册多个渲染器）
```python
# renderers/multi.py
def register_message_renderers():
    return [
        ("query_table", _render_table, 10, {"message_type": ["my_plugin_query_result"]}),
        ("query_chart", _render_chart, 20, {"message_type": ["my_plugin_chart"]}),
    ]
```
**执行语义**：
- **顺序**：渲染器按 `priority` **升序**依次尝试（同优先级按 ID 升序，保证确定性）。
- **类型匹配**：`match.message_type` 支持字符串或字符串列表，元素可用 `fnmatch` 通配（如 `my_plugin_*`）；缺省/空列表表示匹配全部消息类型。消息类型取 `output_type`（如 `RESULT` / `INFO` / `ERROR`，或 `message_types` 注册的自定义类型）。
- **生效规则**：**首个返回非空字符串的渲染器生效**，其结果作为该条消息的 HTML 下发；全部返回 `None` 时前端走内置渲染。
- **异常隔离**：渲染器抛异常、返回非 `str` 或空字符串时被隔离跳过（记录告警），不影响后续渲染器与主流程。
- **向后兼容**：**未声明任何插件渲染器时，行为与引入本扩展点前完全一致**（消息 payload 不含 `html` 字段，前端走原渲染路径）。
**渲染位置（重要）**：渲染在**后端**执行，而非前端。`jarvis_utils/output.py` 的 `emit_output()` 在向网关广播事件前调用插件渲染器，命中时把结果写入 `GatewayOutputEvent.html`，网关组装 payload 时作为 `payload.html` 下发；前端 `renderMessageHtml()` 优先采用 `payload.html`，无则走内置渲染（`useMessage.js`）。
- 渲染器拿到的是**完整消息**（`text` / `output_type` / `lang` / `section` / `context`），因此可基于 `context` 中的结构化数据渲染。
- **流式输出（`STREAM_*`）不参与插件渲染**：流式 chunk 只携带增量文本，无法整体渲染。
**`ctx` 字段**（`render(message, ctx)` 的第二个参数）：
| 键 | 说明 |
| --- | --- |
| `message_type` | 当前消息类型（默认等于 `output_type`） |
| `text` | 消息正文 |
| `lang` | 语言标记（如 `markdown`） |
| `context` | 消息上下文（插件可在此透传结构化数据） |
| `message` | 完整消息 payload 字典 |
**⚠ 安全边界**：渲染结果由前端 `v-html` 直接注入，**插件被视为可信代码**。插件必须自行转义用户/外部数据（如用 `html.escape()`），不得把未转义的外部输入拼进 HTML；宿主不对渲染结果做额外清洗。
**消费与重载**：网关启动时 `MessageRendererRegistry.instance().load_plugin_renderers()` 加载插件渲染器并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_renderers()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的渲染器会从 `MessageRendererRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的渲染器不受影响。

### 20. 工具审批策略（approval_policies/，可选，接口版本 1.7）

插件可在 `config.yaml` 声明 `approval_policies`，以**声明式**方式提供工具执行的**分级审批**策略（Issue #382）。

```yaml
approval_policies:
  - "{{plugin_dir}}/policies"
```

**为什么需要它**：工具执行的安全模型此前只有一档——`before_tool_call` 回调返回 `False` 就拦截，否则放行。插件无法表达「什么操作需要什么级别审批」：`ls`/`cat` 应直接放行，`git push`/`rm -rf` 应每次确认，`curl` 到外部域名应告警但放行，生产库写操作应强制审批。`approval_policies` 让插件把这类策略声明出来，由宿主统一在执行前求值。

`approval_policies` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册策略：

**形式一：模块级 `POLICY` + `evaluate(tool_name, arguments, ctx)`**（单个策略）

```python
# policies/dangerous_shell.py
POLICY = {
    "id": "dangerous_shell",              # 策略 ID（可选，缺省用文件名 stem）
    "priority": 100,                      # 求值顺序，小的先求值（缺省 100）
    "match": {"tool": "execute_script"},  # 可选：工具名匹配（fnmatch 通配）
    "description": "危险命令每次确认",     # 可选
}

def evaluate(tool_name, arguments, ctx):
    """返回审批决策字典；返回 None 表示本策略不处理，交给下一个策略。"""
    script = str((arguments or {}).get("content") or "")
    if "rm -rf" in script:
        return {
            "decision": "ask",            # allow | deny | ask | log_only
            "reason": "命令包含 rm -rf",
            "timeout": 60,                # 可选：ask 等待秒数（缺省 60）
            "escalate_sandbox": False,    # 可选：是否升级到沙箱（当前仅记录）
        }
    return None
```

**形式二：`register_approval_policies()` 工厂**（返回 `(id, evaluate[, priority[, match[, description]]])` 元组列表，可一次注册多个策略）

```python
# policies/multi.py
def register_approval_policies():
    return [
        ("allow_read", _allow_read, 10, {"tool": "read_*"}),
        ("log_external_curl", _log_curl, 20, {"tool": "curl"}),
    ]
```

**决策取值**：

| `decision` | 含义 | 宿主行为 |
| --- | --- | --- |
| `allow` | 明确放行 | 直接执行（不再触发 `execute_tool_confirm` 之外的额外确认） |
| `deny` | 拒绝执行 | 不执行，向模型返回拒绝原因 |
| `ask` | 需要用户确认 | 走确认流程（前端弹窗 / 终端提示），**超时或拒绝按 deny** |
| `log_only` | 放行但记录 | 执行并写入审计日志（`tool_approval` 事件） |

**执行语义**：

- **顺序**：策略按 `priority` **升序**依次求值（同优先级按 ID 升序，保证确定性）。
- **工具匹配**：`match.tool` 支持字符串或字符串列表，元素可用 `fnmatch` 通配（如 `mcp_*`）；缺省/空列表表示匹配全部工具。
- **fail-closed 汇总**：按强度 `deny > ask > allow > log_only` 取最强决策；任一策略返回 `deny` 即提前结束求值。全部返回 `None` 时**不干预**（沿用原有 `execute_tool_confirm` 行为）。
- **异常隔离**：策略抛异常、返回非 `dict` 或 `decision` 非法时被隔离跳过（记录告警），不影响后续策略与主流程。
- **向后兼容**：**未声明任何插件策略时，行为与引入本扩展点前完全一致**（求值函数零开销直接返回 `None`，执行流程逐字符不变）。

**`ctx` 字段**（`evaluate` 的第三个参数）：

| 键 | 说明 |
| --- | --- |
| `agent` | 当前 Agent 实例 |
| `agent_name` | Agent 名 |
| `tool_name` | 工具名 |
| `arguments` | 工具参数（已还原脱敏占位符） |
| `cwd` | 当前工作目录 |
| `session_id` | 会话 ID（若有） |
| `non_interactive` | 是否非交互模式 |

**两条交互路径**：`ask` 决策统一经 `user_confirm(tip, False, timeout=...)` 确认——网关模式下经 `GatewayConfirmRequest.metadata.timeout` 透传等待秒数，超时抛 `InputProviderTimeoutError`，被 `resolve_ask_decision` 捕获后按 **deny** 处理；终端模式本地输入无超时语义，用户不确认即拒绝；非交互模式默认拒绝（fail-closed）。

**执行点**：文本协议（`jarvis_agent/tool_executor.execute_tool_call`）与原生协议（`Agent._exec_native_one`）在原有确认门控**之前**求值；存在任何已注册策略时，原生协议的并行批次自动降级为串行（`ask` 需交互确认，且策略可能依赖求值顺序）。

**与 Issue 原文的差异**：`escalate_sandbox` 字段当前**仅记录**（写入审计），宿主尚无沙箱执行设施，不做实际沙箱切换。

**消费与重载**：网关启动时 `ApprovalPolicyRegistry.instance().load_plugin_policies()` 加载插件策略并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_policies()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。

**卸载撤销**：插件卸载时，其注册的策略会从 `ApprovalPolicyRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的策略不受影响。

### 21. 会话存储（session_stores/，可选，接口版本 1.8）
插件可在 `config.yaml` 声明 `session_stores`，把会话的**保存 / 读取 / 列举 / 删除**交给自定义后端（PostgreSQL、Redis、对象存储、远端会话服务等），实现**可插拔的会话存储后端**（Issue #383）。
```yaml
session_stores:
  - "{{plugin_dir}}/session_stores"
```
**为什么需要它**：会话此前只能落本地 `.jarvis/sessions/*.json`，多机协作、团队共享会话、集中备份都无从谈起。`session_stores` 让插件声明自己的存储后端，由宿主统一在会话生命周期处调用，**内置 JSON 后端始终保留**。

`session_stores` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册后端：

**形式一：模块级 `STORE` + 能力函数**（单个后端）
```python
# session_stores/pg_store.py
STORE = {
    "id": "pg",                 # 后端 ID（可选，缺省用文件名 stem）
    "priority": 100,            # 优先级，小的优先（缺省 100）
    "is_default": True,         # 是否声明为默认后端（缺省 False）
    "description": "PostgreSQL 会话存储",  # 可选
}

def save(session_id, data, ctx):
    """保存会话，返回 True/False。session_id 为会话文件路径。"""
    ...

def load(session_id, ctx):
    """读取会话，返回 {"messages": [...], "platform_type": ..., "session_meta": {...}} 或 None。"""

def list_sessions(ctx):
    """列出会话，返回 [{"id","name","timestamp","commit_status","auto_save"}, ...] 或 None。"""

def delete(session_id, ctx):
    """删除会话，返回 True/False。"""
```
四个能力函数**均可选**，只实现需要的即可（未实现的能力自动回落内置 JSON 行为）。

**形式二：`register_session_stores()` 工厂**（返回 `(id, handlers[, priority[, is_default[, description]]])` 列表，可一次注册多个后端）
```python
# session_stores/multi.py
def register_session_stores():
    return [
        ("pg", {"save": _pg_save, "load": _pg_load, "list_sessions": _pg_list}, 10, True, "PG"),
        ("s3", {"save": _s3_save}, 50, False, "S3 备份"),
    ]
```

**执行语义**：
- **内置后端始终存在**：无插件默认后端时，所有行为与引入前**逐字符一致**（零开销，直接走原 `SessionManager` 逻辑）。
- **默认后端选择**：`is_default: True` 的后端成为默认；多个默认时按 `priority` 升序、同优先级按 ID 升序取第一个并告警。
- **默认后端接管**：默认后端实现了某能力时，该能力由它处理，内置逻辑不再执行。
- **双写（best-effort）**：非默认后端实现 `save`/`delete` 时同样会被调用（备份/镜像用途），失败仅告警，不影响主流程。
- **fail-open 降级**：默认后端 `save`/`load`/`list_sessions`/`delete` 抛异常、返回 `False` 或非法类型（`load` 非 `dict`、`list_sessions` 非 `list`）时，自动回落内置 JSON 行为并告警——**插件后端故障不会导致会话丢失**。
- **异常隔离**：模块加载/工厂执行抛异常时仅告警跳过，不影响其它后端与主流程。

**`ctx` 字段**（能力函数的最后一个参数）：
| 键 | 说明 |
| --- | --- |
| `agent` | 当前 Agent 实例（可能为 `None`） |
| `agent_name` | Agent 名 |
| `cwd` | 当前工作目录 |
| `session_id` | 会话 ID（同样为会话文件路径，便于插件自行映射） |
| `session_dir` | 会话目录路径 |

**已知边界**：
- `session_id` 使用**会话文件路径**，插件后端需自行映射为自己的主键。
- `session_daemon` 的实时落盘（意外退出兜底）仍只写本地 JSON，插件后端不参与该兜底路径。
- 内置 JSON 后端未抽成独立类，仍保留在 `SessionManager` 原路径中作为「内置回退」。

**消费与重载**：网关启动时 `SessionStoreRegistry.instance().load_plugin_stores()` 加载插件后端并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_stores()` 免重启重载（按后端来源插件精确撤销旧后端，含来源未知的目录）；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的后端会从 `SessionStoreRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的后端不受影响。

### 22. 规则选择（rule_selectors/，可选，接口版本 1.9）
插件可在 `config.yaml` 声明 `rule_selectors`，干预规则的**自动选择**：过滤候选规则、改写选择结果，或用自定义策略替换内置选择方法。
```yaml
rule_selectors:
  - "{{plugin_dir}}/selectors"
```
**为什么需要它**：规则自动选择此前完全由内置逻辑（`RulesManager.select_rule_by_task` / `match_task_cheap`）决定，插件不能屏蔽某些规则、不能改写结果，也不能替换整个选择方法。`rule_selectors` 让插件声明自己的选择器，**未声明任何选择器时行为与引入前完全一致**。
`rule_selectors` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册选择器：
**形式一：模块级 `SELECTOR` + 函数**（单个选择器）
```python
# selectors/my_sel.py
SELECTOR = {
    "id": "my_sel",             # 选择器 ID（可选，缺省用文件名 stem）
    "priority": 100,            # 优先级，小的先执行（缺省 100）
    "description": "自定义规则选择",  # 可选
}
def select(task_description, ctx):
    """返回规则名列表表示替换内置选择结果；返回 None 表示不处理。"""
    return ["builtin:my_rule.md"]  # 或 ["__NO_RULES_NEEDED__"] 表示任务无需规则
def filter_rules(task_description, rule_names, ctx):
    """对已选出的规则列表做过滤/修改；返回列表为新结果，返回 None 表示不修改。"""
    return [n for n in rule_names if n != "builtin:noise.md"]
```
`select` 与 `filter_rules` **均可选**，只实现需要的即可。
**形式二：`register_rule_selectors()` 工厂**（返回 `(id, handlers[, priority[, description]]])` 列表，`handlers` 为含 `select` / `filter_rules` 键的字典，可一次注册多个选择器）
```python
# selectors/multi.py
def register_rule_selectors():
    return [
        ("my_sel", {"select": _select, "filter_rules": _filter}, 10, "多选择器"),
    ]
```
**执行语义**：
- **未声明零开销**：无任何插件选择器时，`select_rule_by_task` / `match_task_cheap` 行为与引入前**逐字符一致**（直接跳过插件链路）。
- **`select` 链**：按 `priority` 升序（同优先级按 ID 升序）依次执行；第一个返回非 `None` 列表的选择器**替换**内置选择结果，后续选择器与内置 LLM 选择不再执行；全部返回 `None` 时走内置逻辑。
- **`filter_rules` 链**：内置逻辑选出规则后按顺序过滤，每个返回 `None` 的选择器不修改列表；返回列表则作为新结果传给下一个选择器。
- **`__NO_RULES_NEEDED__` 标记**：`select` 返回 `["__NO_RULES_NEEDED__"]` 表示任务无需规则（`match_task_cheap` 转为空列表）。
- **异常隔离**：选择器抛异常或返回非法类型（非 `list`/`str` 或元素非字符串）时仅告警跳过，不影响后续选择器与主流程。
**`ctx` 字段**（函数的最后一个参数）：
| 键 | 说明 |
| --- | --- |
| `task_description` | 任务描述 |
| `rules_manager` | 当前 `RulesManager` 实例 |
| `mode` | 仅 `match_task_cheap` 链路携带，值为 `"cheap"` |
**消费与重载**：网关启动时 `RuleSelectorRegistry.instance().load_plugin_selectors()` 加载插件选择器并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_selectors()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的选择器会从 `RuleSelectorRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的选择器不受影响。
### 23. 工具过滤（tool_filters/，可选，接口版本 1.9）
插件可在 `config.yaml` 声明 `tool_filters`，按策略**过滤可用工具**（例如按任务类型隐藏危险工具、按环境禁用某些工具）。
```yaml
tool_filters:
  - "{{plugin_dir}}/filters"
```
**为什么需要它**：工具筛选此前只有内置的「数量超阈值时用大模型筛自定义工具」逻辑，插件无法按自己的策略裁剪工具集。`tool_filters` 让插件声明过滤器，**未声明任何过滤器时行为与引入前完全一致**。
`tool_filters` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册过滤器：
**形式一：模块级 `FILTER` + `filter_tools` 函数**（单个过滤器）
```python
# filters/my_filter.py
FILTER = {
    "id": "my_filter",          # 过滤器 ID（可选，缺省用文件名 stem）
    "priority": 100,            # 优先级，小的先执行（缺省 100）
    "description": "按策略过滤工具",  # 可选
}
def filter_tools(task, tools, ctx):
    """返回过滤后的工具名列表；返回 None 表示不修改。"""
    return [t for t in tools if t != "dangerous_tool"]
```
**形式二：`register_tool_filters()` 工厂**（返回 `(id, filter_fn[, priority[, description]]])` 列表，可一次注册多个过滤器）
```python
# filters/multi.py
def register_tool_filters():
    return [("my_filter", _filter, 10, "多过滤器")]
```
**执行语义**：
- **未声明零开销**：无任何插件过滤器时，`Agent._filter_tools_if_needed` 行为与引入前**逐字符一致**。
- **链式过滤**：按 `priority` 升序（同优先级按 ID 升序）依次执行；每个过滤器返回列表则作为新工具名列表传给下一个，返回 `None` 则不修改；全部返回 `None` 时原样返回。
- **必选工具始终保留**：`execute_script` 等 `_required_tools` 在过滤后仍会被补回，不会被插件过滤掉。
- **空列表**：过滤器返回 `[]` 表示过滤掉全部可选工具（必选工具仍保留）。
- **异常隔离**：过滤器抛异常或返回非法类型时仅告警跳过，不影响后续过滤器与主流程。
**`ctx` 字段**（`filter_tools` 的最后一个参数）：
| 键 | 说明 |
| --- | --- |
| `task` | 当前任务描述 |
| `agent` | 当前 `Agent` 实例 |
| `tool_registry` | 当前 `ToolRegistry` 实例 |
**消费与重载**：网关启动时 `ToolFilterRegistry.instance().load_plugin_filters()` 加载插件过滤器并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_filters()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的过滤器会从 `ToolFilterRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的过滤器不受影响。
### 24. 任务分析钩子（task_analysis_hooks/，可选，接口版本 1.9）
插件可在 `config.yaml` 声明 `task_analysis_hooks`，在**任务分析（复盘）之前**介入：跳过分析，或替换/追加分析提示词。
```yaml
task_analysis_hooks:
  - "{{plugin_dir}}/hooks"
```
**为什么需要它**：任务分析流程此前无法被插件干预（不能按条件跳过，也不能定制复盘提示词）。`task_analysis_hooks` 让插件声明钩子，**未声明任何钩子时行为与引入前完全一致**。
`task_analysis_hooks` 声明的是**目录列表**（路径用 `{{plugin_dir}}` 占位），目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册钩子：
**形式一：模块级 `HOOK` + `before_analysis` 函数**（单个钩子）
```python
# hooks/my_hook.py
HOOK = {
    "id": "my_hook",            # 钩子 ID（可选，缺省用文件名 stem）
    "priority": 100,            # 优先级，小的先执行（缺省 100）
    "description": "跳过简单任务的分析",  # 可选
}
def before_analysis(ctx):
    """返回 dict 干预分析流程；返回 None 表示不干预。"""
    # 跳过分析
    return {"skip": True}
    # 或替换分析提示词
    # return {"prompt": "自定义分析提示"}
    # 或追加到提示词末尾
    # return {"append": "额外要求：只总结关键决策"}
```
**形式二：`register_task_analysis_hooks()` 工厂**（返回 `(id, before_analysis[, priority[, description]]])` 列表，可一次注册多个钩子）
```python
# hooks/multi.py
def register_task_analysis_hooks():
    return [("my_hook", _hook, 10, "多钩子")]
```
**执行语义**：
- **未声明零开销**：无任何插件钩子时，`TaskAnalyzer.trigger_task_analysis` / `_prepare_analysis_prompt` 行为与引入前**逐字符一致**。
- **`skip`**：任一钩子返回 `{"skip": True}` 时立即跳过分析（标记 `_analysis_done` 并返回，不再询问用户），后续钩子不再执行。
- **`prompt`**：返回 `{"prompt": "..."}` 会**替换**分析提示词；多个钩子时后执行的覆盖先执行的。
- **`append`**：返回 `{"append": "..."}` 会**追加**到提示词末尾；多个钩子的 `append` 按执行顺序以空行连接。
- **异常隔离**：钩子抛异常或返回非法类型（非 `dict`）时仅告警跳过，不影响后续钩子与主流程。
**`ctx` 字段**（`before_analysis` 的参数）：
| 键 | 说明 |
| --- | --- |
| `agent` | 当前 `Agent` 实例 |
| `auto_completed` | 是否为自动完成模式 |
**消费与重载**：网关启动时 `TaskAnalysisHookRegistry.instance().load_plugin_hooks()` 加载插件钩子并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_hooks()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的钩子会从 `TaskAnalysisHookRegistry` 精确移除（可逆效应，见 `PluginRegistry`），其他插件的钩子不受影响。
### 25. 插件上下文数据（plugin_context/，可选，接口版本 1.10）
插件此前只能通过 `plugin_configs` 读取静态配置（只读），没有可写的上下文数据存储。`plugin_context` 扩展点提供**带命名空间隔离的持久化 KV 存储**，让插件可以保存与读取自己的上下文数据（运行状态、缓存、计数器、用户偏好等），并支持插件以声明式方式提供自定义存储后端。
**开箱即用（无需声明扩展点）**：内置 JSON 文件存储按插件名隔离，数据落在 `<data_dir>/plugin_context/<plugin_name>/data.json`（原子写入），插件直接调用即可：
```python
from jarvis.jarvis_agent.plugin_context import (
    get_plugin_data,
    set_plugin_data,
    delete_plugin_data,
    list_plugin_data_keys,
)

set_plugin_data("my_plugin", "counter", 1)          # 写入（value 需可 JSON 序列化）
get_plugin_data("my_plugin", "counter")             # 读取（不存在返回 None）
list_plugin_data_keys("my_plugin")                  # 列出该插件全部 key（升序）
delete_plugin_data("my_plugin", "counter")          # 删除（key 不存在返回 False）
```
**命名空间隔离**：所有读写都以插件名为命名空间，插件只能读写自己的数据；插件名非法（空、含路径分隔符或 `..`）时直接抛出 `ValueError`。
**自定义存储后端（扩展点）**：插件可在 `config.yaml` 声明 `plugin_context` 字段，指向自带的存储后端实现目录：
```yaml
plugin_context:
  - "{{plugin_dir}}/context_stores"
```
目录内每个 `.py` 文件（跳过 `__init__.py`）按以下两种形式之一注册后端：
**形式一：模块级 `CONTEXT_STORE` + 能力函数**（单个后端，能力函数均为可选）
```python
# context_stores/redis_store.py
CONTEXT_STORE = {
    "id": "redis",              # 后端 ID（可选，缺省用文件名 stem）
    "priority": 100,            # 越小越优先（缺省 100）
    "is_default": False,        # 是否作为默认后端（全局只能有一个默认）
    "description": "上下文数据落 Redis",  # 可选
}

def get(plugin_name, key, ctx):
    """读取；不存在返回 None。"""

def set(plugin_name, key, value, ctx):
    """写入；成功返回 True。"""

def delete(plugin_name, key, ctx):
    """删除；成功返回 True。"""

def list_keys(plugin_name, ctx):
    """列出该插件的全部 key。"""
```
**形式二：`register_context_stores()` 工厂**（返回 `(id, handlers[, priority[, is_default[, description]]])` 列表，`handlers` 为含 `get`/`set`/`delete`/`list_keys` 键的字典或具备同名方法的对象）
```python
# context_stores/multi.py
def register_context_stores():
    return [("redis", {"get": _get, "set": _set}, 10, True, "Redis 后端")]
```
**执行语义**：
- **默认后端**：内置 JSON 后端始终存在；若插件通过 `is_default: True` 声明了默认后端，则改用该插件后端；多个插件同时声明默认时取 `priority` 最小者（同优先级按 ID 升序），并告警。
- **多后端并存（双写）**：非默认后端以 best-effort 方式接收写/删操作，失败只告警、不影响主流程。
- **失败降级（fail-open）**：默认后端抛异常或返回失败时，自动回落到内置 JSON 后端并告警；读取同理。
- **异常隔离**：后端函数抛异常、返回非法类型时记录告警并降级，不影响其它后端与主流程。
- **未声明任何插件后端时，行为与内置 JSON 存储一致**（零额外开销）。
**消费与重载**：网关启动时 `PluginContextRegistry.instance().load_plugin_stores()` 加载插件后端并注册撤销器；插件安装/卸载/启用/禁用时 `reload_plugin_stores()` 免重启重载；agent 会话内 `<plugin:插件名>` 手动加载同样生效。
**卸载撤销**：插件卸载时，其注册的后端会从 `PluginContextRegistry` 精确移除（可逆效应，见 `PluginRegistry`），**但不会删除插件已持久化的上下文数据**，插件重新安装后可继续读取。
### 26. secret-guard 内置插件（模型交互敏感信息脱敏）

Jarvis 内置 `secret-guard` 插件（源码 `builtin/plugins/secret-guard/`），**默认开启、无需任何配置**，对 Agent 与模型之间的交互做敏感信息脱敏，防止 API 密钥、口令等凭据泄露给模型或写入会话历史：

**脱敏链路**（发送前脱敏 → 返回后还原 → 工具输出二次脱敏）：

1. **发送前脱敏**（`before_model_call_cb`，Modifier）：消息发送给模型前，扫描其中命中的敏感凭据（API key、私钥、口令等，规则见 `share_secret_scanner.py`），替换为占位符 `⟦SECRET_<hex>⟧`，同一敏感值复用同一占位符；映射（占位符→真实值）保存在 `agent.secret_guard_mapping`（进程内 dict，随会话保存/恢复）。
2. **返回后还原**（`after_model_call_cb`，Modifier）：模型响应写回会话历史/打印给用户前，把占位符还原为真实值；占位符不在映射中（模型幻觉生成）时原样保留。
3. **工具输出二次脱敏**（`tool_output_sanitizer_cb`，Sanitizer）：工具执行结果回填到会话历史前，把再次出现的真实敏感值替换为**已有占位符**（复用映射，不新建），防止工具输出把敏感信息二次泄露给模型。
4. **会话持久化**：`secret_guard_mapping` 随会话状态保存/恢复（`_build_agent_state` / `_restore_agent_state`），跨会话还原仍可用。

**多模态支持**：`before_model_call_cb` 对 `List[ContentBlock]` 消息只处理 `type == "text"` 的文本块，图片等其它块原样保留。

**回调约定**（与「四.8 事件回调」一致）：`callbacks/` 目录内 `.py` 按文件名匹配——`before_model_call_cb.py` / `after_model_call_cb.py` 分别提供 `before_model_call_cb(agent, message)` / `after_model_call_cb(agent, response)`（Modifier，返回修改后的值）；`tool_output_sanitizer_cb.py` 提供 `tool_output_sanitizer_cb(agent, output)`（Sanitizer，返回脱敏后的字符串）。三个回调均可选，插件可只实现需要的环节。

**第三方插件复用**：外部插件可在 `config.yaml` 声明 `before_model_call_cb_dirs` / `after_model_call_cb_dirs` / `tool_output_sanitizer_dirs` 指向自己的回调目录，实现自定义脱敏/还原逻辑（见「三、config.yaml 字段规范」）。内置 `secret-guard` 与外部声明可共存，按加载顺序依次生效。

## 五、版本管理

### 语义化版本

`config.yaml` 的 `version` 字段使用[语义化版本](https://semver.org/lang/zh-CN/)（如 `1.2.3`），版本比较由 `packaging.version.Version` 完成（见 `_compare_versions`）。

### 覆盖规则

安装到已存在的插件目录时，按版本比较决定是否覆盖：

| 场景 | 行为 |
| --- | --- |
| 新版本 > 已装版本 | 覆盖安装 |
| 新版本 == 已装版本 | 覆盖安装 |
| 新版本 < 已装版本 | **拒绝安装** |
| 任一方无版本号 | 允许覆盖（兼容旧格式插件） |
| `--install-plugin-force` | 忽略版本比较，强制覆盖 |

### 依赖版本约束

`dependencies` 中可声明版本约束（见 `_check_version_constraint`）：

```text
"1.2.0"           精确版本
">=1.2.0"         大于等于
">1.2.0"          大于
"<=1.2.0"         小于等于
"<1.2.0"          小于
"==1.2.0"         精确等于
"*"               任意版本
">=1.0.0,<2.0.0"  区间（逗号分隔，需全部满足）
```

## 六、依赖声明

`config.yaml` 的 `dependencies` 字段支持三类（见 `_check_dependencies`）：

- **plugins**：其他 Jarvis 插件，含 `name`/`version`/可选 `url`/`tag`/`branch`。带 `url` 的插件依赖未安装时**自动下载安装**。
- **python**：Python 包，dict `{包名: 版本约束}` 或 list `[{"name":..., "version":...}]`。
- **commands**：系统命令，list `["git", "jq"]` 或 dict。

依赖不满足时安装会被拒绝；带 `url` 的插件依赖会尝试自动安装（含循环依赖检测）。

## 七、发布流程

### 1. 打包

将插件目录打包为压缩包（支持 `.tar` / `.tar.gz` / `.tgz` / `.zip`）。**压缩包内可直接是插件目录，或包含单个插件目录**（安装时自动识别含 `config.yaml` 的目录）：

```bash
# 推荐：打包插件目录本身，解压后即为 my-plugin/
tar -czf my-plugin-0.1.0.tar.gz -C . my-plugin
```

> 打包前请确认目录内不含 `__pycache__`、`.git` 等无关文件。

### 2. 托管与分发

将压缩包托管到可公开访问的 URL，常见方式：

- **GitHub Release 附件**：`https://github.com/<owner>/<repo>/releases/download/<tag>/my-plugin-0.1.0.tar.gz`
- **GitHub 仓库 archive**：`https://github.com/<owner>/<repo>/archive/refs/tags/<tag>.tar.gz`（tag 触发）
- 任意可下载的 http(s) 直链

### 3. 分发机制（安装时记录来源）

用户通过 URL 安装时，Jarvis 会把来源 URL 写入插件目录的 `.source` 文件，供后续升级使用（见 `install_plugin` / `upgrade_plugin`）：

```bash
jarvis --install-plugin https://github.com/<owner>/<repo>/releases/download/v0.1.0/my-plugin-0.1.0.tar.gz
```

之后用户可一键升级到该来源的最新版：

```bash
jarvis --upgrade-plugin my-plugin
```

> **提示**：若希望升级生效，发布新版本时应更新同一来源 URL 指向的内容（或让 URL 始终指向 latest）。

## 七·五、插件市场

Jarvis 内置「插件市场」浏览功能：客户端从配置的市场仓库拉取结构化插件清单，在插件管理面板的「市场」页签中展示，用户可一键安装社区插件。

### 1. 市场仓库结构

市场仓库含 `plugins/` 目录，**每个插件一个 YAML 文件**（文件名为 `<id>.yaml`），`_` 开头的文件会被客户端当作模板/占位文件跳过（如 `_example.yaml`）：

```text
plugin-market/
├── README.md
└── plugins/
    ├── _example.yaml      # 模板（被跳过）
    ├── my-plugin.yaml     # 真实插件清单
    └── ...
```

### 2. 清单字段规范

```yaml
# plugins/my-plugin.yaml
id: my-plugin          # 唯一标识（必填）
name: 我的插件          # 展示名（可选，缺省用 id）
description: 插件功能说明
repo: https://github.com/<owner>/my-plugin   # 插件源码仓库（git 来源）
branch: main            # 发布分支（可选，默认 main）
author: 作者名
license: MIT
logo: ""                # 图标（可选，URL 或内联 SVG）
categories:             # 分类标签（可选）
  - 工具
  - 效率
```

> **设计原则**：市场清单**不记录版本号**。客户端从插件仓库的 git HEAD 获取最新版本（与升级检测机制自洽），避免清单与仓库版本不同步。

### 3. 提交插件到市场

1. 在官方市场仓库（`skyfireitdiy/plugin-market`）`plugins/` 目录下新增 `<id>.yaml`；
2. 通过 PR 提交，经审核合并后即对全体用户可见；
3. 客户端每次打开「市场」页签会拉取市场仓库最新清单（有本地缓存，离线可用）。

### 4. 配置多市场源

`config.yaml` 的 `plugin_market_repos` 支持配置多个市场仓库（默认仅官方市场）：

```yaml
plugin_market_repos:
  - https://github.com/skyfireitdiy/plugin-market
```

## 八、安装与卸载（用户视角）

| 命令 | 说明 |
| --- | --- |
| `jarvis --install-plugin <路径或URL>` | 安装插件：目录、`.tar`/`.tar.gz`/`.tgz`/`.zip` 或 http(s) URL |
| `jarvis --install-plugin-force <路径或URL>` | 强制覆盖已安装插件（忽略版本比较） |
| `jarvis --upgrade-plugin <名称>` | 升级：重新下载该插件记录来源 URL 的最新版（仅 URL 安装的插件） |
| `jarvis --uninstall-plugin <名称>` | 卸载插件（内置插件不可卸载，会拒绝） |
| `jarvis --list-plugins` | 列出所有已安装插件 |

- 插件名从 `config.yaml` 的 `name` 字段获取，若无则使用目录名/文件名。
- 卸载遵循可逆效应：撤销该插件注册的工具/规则等资源。

## 九、贡献流程（开源协作）

欢迎将你的插件贡献到社区。遵循标准的 Fork & Pull Request 工作流（详见 [参与贡献](jarvis_book/7.参与贡献.md) 与仓库根 `CONTRIBUTING.md`）：

1. **Fork** 本仓库并创建特性分支（如 `feat/plugin-<name>`），**不要直接向 `main` 提交**：

   ```bash
   gh repo fork skyfireitdiy/Jarvis --clone   # fork 并 clone；fork 成为 origin，原仓库变为 upstream
   cd Jarvis
   git checkout -b feat/plugin-<name>
   ```

2. 在分支上新增/修改插件（建议放在 `builtin/plugins/<name>/` 或独立插件仓库）。
3. 本地验证通过后提交，提交信息遵循规范（`feat:` / `fix:` / `docs:` 等）。
4. 推送分支并创建 Pull Request，描述需包含：背景、改动清单、验证方式：

   ```bash
   git push -u origin feat/plugin-<name>
   gh pr create --repo skyfireitdiy/Jarvis --base main \
     --head <你的用户名>:feat/plugin-<name> \
     --title "feat(plugin): 新增 <name> 插件" --body-file <描述文件>
   ```

5. 若解决某个 Issue，在 PR 描述中用 `Closes #<编号>` 关联。
6. 等待维护者审查与合并。

> **保持 fork 同步**：上游有新提交时，可用 `gh repo sync <你的用户名>/Jarvis` 将 fork 与上游同步。

## 十、验证检查清单

- [ ] `config.yaml` 存在且含 `name`/`description`/`version`
- [ ] 扩展点路径用 `{{plugin_dir}}` 占位，未写死绝对路径
- [ ] 工具类 `name` 等于文件名 stem，实现 `check()` 与 `execute()`
- [ ] 规则文件带 YAML front matter（`name`/`description`）
- [ ] 前端 JS 用 `window.Vue`，未 `import 'vue'`，单文件自包含
- [ ] `plugin/api.py` 定义 `PUBLIC_FUNCTIONS` 白名单（若使用私有功能）
- [ ] 依赖声明格式正确（plugins/python/commands）
- [ ] `py_compile` 通过，`config.yaml` 可被 yaml 解析
- [ ] 安装成功：`jarvis --install-plugin <路径>`
- [ ] 卸载可逆：`jarvis --uninstall-plugin <名称>` 能撤销注册的资源

## 相关代码位置

- 插件注册追踪：`src/jarvis/jarvis_tools/plugin_registry.py`（PluginRegistry，可逆效应事实来源）
- 工具加载：`src/jarvis/jarvis_tools/registry.py`（`register_tool_by_file` / `_infer_source_plugin`）
- 工具调用解析器 / 工具结果渲染器：`src/jarvis/jarvis_tools/tool_call_parsers.py` / `src/jarvis/jarvis_tools/tool_result_renderers.py`（结果呈现入口 `ToolRegistry._render_tool_output`）
- 插件脚手架/安装/卸载/列表/升级：`src/jarvis/jarvis_agent/utils.py`（`scaffold_plugin` / `install_plugin` / `uninstall_plugin` / `list_plugins` / `upgrade_plugin`）
- 插件 config 合并：`src/jarvis/jarvis_utils/utils.py`（`_load_plugin_configs`）
- 模板渲染：`src/jarvis/jarvis_utils/template_utils.py`（`render_plugin_config_template`）
- 扩展点目录读取：`src/jarvis/jarvis_utils/config.py`
- 前端扩展加载：`src/jarvis/jarvis_service/frontend/src/pluginExtensions.js`
- CLI 命令：`src/jarvis/jarvis_agent/jarvis.py`
