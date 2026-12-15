---
name: plugin-development
description: 当需要开发、编写或维护 Jarvis 插件时触发。每当用户提及"插件开发"、"编写插件"、"开发插件"、"内置插件"、"新建插件"、"jarvis插件"、"gh插件"时触发。不触发：仅安装/卸载已有插件（用 CLI 命令即可）；开发 Skill（用 skill-development 规则）；开发 Agent（不涉及插件）。
---

# Jarvis 插件开发规则

此规则定义了 Jarvis 插件的标准化开发流程与规范，确保插件符合加载约定、可被正确注册与卸载、具备可维护性。

## 插件系统概述

Jarvis 插件是**按目录组织的可扩展单元**，通过 `config.yaml` 声明各扩展点（工具/规则/Agent/编排/前端），运行时由 Jarvis 自动加载并注册。插件资源遵循**可逆效应**（Cordis 理念）：加载时显式登记到 `PluginRegistry`，卸载时按登记精确撤销，实现 register/unregister 完全对称。

**两类插件：**

- **内置插件**：位于源码 `builtin/plugins/<name>/`，config.yaml 声明 `builtin: true`，不复制、不可卸载/升级。
- **外部插件**：位于 `<data_dir>/plugins/<name>/`（默认 `~/.jarvis/plugins/`），可安装/升级/卸载。

## 插件目录结构

```text
<plugin_name>/
├── config.yaml          # 必填：插件配置（name/version + 扩展点声明）
├── README.md            # 推荐：开发者文档
├── plugin/              # 可选：插件私有功能（运行在 gateway，不暴露给 Agent）
├── rules/               # 可选：规则（Markdown，带 YAML front matter）
├── tools/               # 可选：Agent 工具（Python 模块，class XxxTool）
├── agents/              # 可选：Agent 定义（YAML）
├── orchestration/       # 可选：编排流水线（YAML）
└── frontend/            # 可选：前端扩展（纯浏览器 ES module，用 window.Vue）
```

> **工具分两类，物理隔离**：`plugin/` 是插件私有功能（运行在 gateway，供前端代理调用，**不暴露给 Agent**）；`tools/` 是 Agent 工具（运行在 agent 进程，供 Agent 调用）。详见下文「工具（tools/）」与「插件私有功能（plugin/）」。

## config.yaml 字段规范

```yaml
---
name: my-plugin # 必填：插件唯一标识（目录名、工具/规则命名依据）
description: 插件描述。 # 必填：功能说明
version: 0.1.0 # 版本号（安装时做版本比较）
license: MIT # 开源协议
builtin: true # 内置插件标记（外部插件不写）
# auto_load: true # 可选：是否随 Agent 启动自动加载全部扩展点（默认 true，向后兼容）。
#                 # 设为 false 时扩展点不自动加载，需通过 '<plugin:插件名>' 手动加载（见「config.yaml 字段规范」auto_load 说明）
# --- 扩展点（路径用 {% raw %}{{plugin_dir}}{% endraw %} 占位，运行时由 jinja2 自动渲染为插件绝对路径）---
rules_load_dirs:
  - "{% raw %}{{plugin_dir}}{% endraw %}/rules"
tool_load_dirs:
  - "{% raw %}{{plugin_dir}}{% endraw %}/tools"
# agent_definition_dirs:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/agents"
# approval_policies: # 可选：工具审批策略目录（见「扩展点开发规范 14」）
#   - "{% raw %}{{plugin_dir}}{% endraw %}/policies"
# session_stores: # 可选：会话存储后端目录（见「扩展点开发规范 15」）
#   - "{% raw %}{{plugin_dir}}{% endraw %}/session_stores"
# rule_selectors: # 可选：规则选择器目录（见「扩展点开发规范 16」）
#   - "{% raw %}{{plugin_dir}}{% endraw %}/selectors"
# tool_filters: # 可选：工具过滤器目录（见「扩展点开发规范 17」）
#   - "{% raw %}{{plugin_dir}}{% endraw %}/filters"
# task_analysis_hooks: # 可选：任务分析钩子目录（见「扩展点开发规范 18」）
#   - "{% raw %}{{plugin_dir}}{% endraw %}/hooks"
# plugin_context: # 可选：上下文数据存储后端目录（见「扩展点开发规范 19」）
#   - "{% raw %}{{plugin_dir}}{% endraw %}/context_stores"
# --- 编排流水线声明（配合 OrganizeAgents + --task-file 消费）---
orchestration:
  - name: "my-pipeline"
    description: "流水线描述"
    file: "{% raw %}{{plugin_dir}}{% endraw %}/orchestration/my_pipeline.yaml"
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
# --- LSP 语言服务扩展点（可选，按语言合并进全局 lsp.languages）---
# lsp:
#   languages:
#     python:
#       command: "pyright-langserver"
#       args: ["--stdio"]
#       file_extensions: [".py"]
#       root_markers: ["pyproject.toml", "setup.py"]
# --- 事件回调扩展点（可选，声明插件自带的事件回调目录，见「8. 事件回调」）---
# event_callbacks:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/callbacks"          # 字符串：目录内 .py 按文件名自动匹配事件，默认 event_bus
#   - dir: "{% raw %}{{plugin_dir}}{% endraw %}/callbacks"     # 字典：显式声明事件与注册目标
#     events: ["task_started", "task_completed"]
#     target: "event_bus"                 # event_bus（默认）/ hook / modifier
# --- 工具调用解析器扩展点（可选，接口版本 1.2，见「9. 工具调用解析器」）---
# tool_call_parsers:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/tool_call_parsers"
# --- 工具结果渲染器扩展点（可选，接口版本 1.3，见「10. 工具结果渲染器」）---
# tool_result_renderers:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/tool_result_renderers"
# --- Prompt 片段扩展点（可选，接口版本 1.4，见「11. Prompt 片段」）---
# prompt_segments:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/prompt_segments"
# --- 上下文压缩策略扩展点（可选，接口版本 1.5，见「12. 上下文压缩器」）---
# context_compressors:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/compressors"
# --- 消息渲染器扩展点（可选，接口版本 1.6，见「13. 消息渲染器」）---
# message_renderers:
#   - "{% raw %}{{plugin_dir}}{% endraw %}/renderers"
# --- 依赖声明（可选，三类：plugins/python/commands）---
# dependencies:
#   plugins:
#     - name: other-plugin
#       version: ">=1.0.0"
#   python:
#     requests: ">=2.0"
#   commands:
#     - git
# --- 自定义能力清单（可选，前端展示用）---
# capabilities:
#   - name: "事件钩子 xxx"
#     description: "说明该能力"
---
```

**字段要点：**

- `{% raw %}{{plugin_dir}}{% endraw %}` 是 jinja2 模板变量，运行时被渲染为插件目录绝对路径（见 `render_plugin_config_template`），**勿**写死绝对路径。
- `orchestration` 每项含 `name`/`description`/`file`，file 路径含 `plugins/<name>/` 时自动反推来源插件名。
- `capabilities` 顶层字段用于声明事件钩子、@内置命令等自定义能力，与自动推导的能力（rules/tools/agents/orchestration/frontend）合并展示。
- 插件 config 会被 `_load_plugin_configs` 读取、渲染并 `_deep_merge` 进全局配置，因此 `rules_load_dirs`/`tool_load_dirs`/`replace_map`/`lsp` 等字段会被 `get_rules_load_dirs()`/`get_tool_load_dirs()`/`get_replace_map()`/`get_lsp_config()` 等消费。
- **扩展点声明表（改 Jarvis 本体时看）**：全部扩展点定义收敛在 `src/jarvis/jarvis_utils/plugin_extensions.py` 的 `EXTENSIONS`（`PluginExtension` frozen dataclass 列表），是唯一事实来源。`_PLUGIN_EXTENSION_FIELDS`（字段白名单）与 `_PLUGIN_EXTENSION_FIELD_API_VERSION`（字段→引入版本）由它派生，`PluginRegistry` 的登记类别与撤销器标识也按表驱动。字段含义：`field`（config.yaml 键）/`api_version`（引入版本）/`kind`（`dir` 或 `structured`）/`registry`（PluginRegistry 登记类别，`None` 表示不登记）/`revoker`（撤销器标识，对应 `set_<revoker>_revoker`）/`loader`/`description`/`revoke_note`（非空表示由调用方显式撤销、不走撤销器，如 `input_sources`/`output_sources`）。**新增扩展点只需在 `EXTENSIONS` 追加一条**；若需卸载撤销，同时在 `PluginRegistry` 加登记容器与 `set_<revoker>_revoker` 并在注册方注册撤销器。网关启动时 `validate_extensions()` 自检一致性（kind 非法 / registry 未知 / revoker 未知 / 登记了却既无 revoker 又无 revoke_note），失败经 `save_exception` 记录。
- **私有配置隔离**：插件 config.yaml 中**除扩展点字段**（`tool_load_dirs`/`rules_load_dirs`/`agent_definition_dirs`/`orchestration`/`roles_dirs`/`before_tool_call_cb_dirs`/`after_tool_call_cb_dirs`/`before_model_call_cb_dirs`/`after_model_call_cb_dirs`/`summary_cb_dirs`/`tool_output_sanitizer_dirs`/`builtin_input_handler_dirs`/`replace_map`/`mcp`/`lsp`/`event_callbacks`/`tool_call_parsers`/`tool_result_renderers`）外的其余字段（`name`/`description`/`version`/`builtin`/`license`/`dependencies`/`capabilities`/`frontend`/自定义业务字段）会被隔离到全局配置的 `plugin_configs.<plugin_name>` 单独配置项，**不污染全局配置顶层、多个插件同名私有字段互不覆盖**。插件可通过 `get_plugin_config(plugin_name)` / `get_all_plugin_configs()`（`jarvis.jarvis_utils.config`）读取自己的私有配置。
- **`auto_load`（可选，默认 `true`）**：控制插件的全部扩展点是否随 Agent 启动自动加载。默认 `true` 行为与以往一致（向后兼容）；设为 `false` 时，该插件扩展点**不随 Agent 启动自动加载**，需在对话中输入 `'<plugin:插件名>'` 标记手动加载（插件名取 config.yaml 的 `name` 或目录名）。手动加载仅对 **Agent 会话**生效；**网关（gateway）进程始终加载全部插件的全部扩展点**，不受 `auto_load` 影响。同一插件不会重复加载。

## 扩展点开发规范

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
            # 实现逻辑
            return {"success": True, "stdout": "...", "stderr": ""}
        except Exception as e:
            return {"success": False, "stdout": "", "stderr": f"执行异常: {e}"}
```

**要点：**

- 类需具备 `name`/`description`/`parameters`/`execute` 属性，且 `item.name == 文件名 stem` 才会被 `register_tool_by_file` 加载。
- 可选 `protocol_version`（默认 "1.0"）、`interactive`（True 时要求串行执行）。
- 工具路径含 `plugins/<name>/` 时，`_infer_source_plugin` 自动反推来源插件名并登记到 `PluginRegistry`，卸载时精确撤销。
- **运行环境**：Agent 工具运行在 **agent 进程**，由 ToolRegistry 加载，供 Agent 调用。工具类应尽量是私有功能的薄封装（见下节）。

### 2. 插件私有功能（plugin/，可选）

插件自己使用的功能实现（如 API 封装、token 管理、业务纯函数）放在 `plugin/` 目录（如 `plugin/api.py`）。

**关键约束：**

- `plugin/` **不声明在 `tool_load_dirs`**，因此不会被 ToolRegistry 加载，**Agent 看不到、调不到**。
- **运行环境**：插件私有功能运行在 **gateway**（master 进程），供前端代理调用。
- gateway 前端代理通过 `POST /api/plugins/{node_id}/function-call` 调用私有功能（请求体 `{plugin, function, arguments}`），**只允许**调用模块内 `PUBLIC_FUNCTIONS` 白名单里的函数。
- Agent 工具（tools/）是私有功能的**薄封装**：只做参数解析、调用私有功能、格式化返回 `{"success","stdout","stderr"}`。

**api.py 约定：**

- 每个功能是纯函数，返回 dict：`{"success": bool, "data": ... / "message": ... / "error": ...}`。
- 模块末尾定义 `PUBLIC_FUNCTIONS: list[str]` 白名单，gateway 只允许调用白名单内函数（防任意函数被调用）。
- 工具类通过 importlib 按文件路径加载 `plugin/api.py`（因 `plugin/` 不在 sys.path），用 `importlib.util.spec_from_file_location` 加载并缓存，供工具类薄封装调用。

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

YAML 格式，需在 config.yaml 启用 `agent_definition_dirs`：

```yaml
name: my_agent
description: Agent 角色描述。
system_prompt: |
  你是 my-plugin 插件的专用 Agent。
```

### 5. 编排（orchestration/，可选）

YAML 编排流水线，配合 `OrganizeAgents` 与 `jca -n --task-file` 消费。参考 `builtin/agent_orchestration/` 下的示例格式。

### 6. 前端扩展（frontend/，可选）

前端 JS 是**纯浏览器 ES module**：用 `window.Vue` 渲染，导出 default 组件，**不要 `import 'vue'`**。在 config.yaml 的 `frontend` 字段声明 `admin_tabs`/`sidebar_views`/`tool_panels`，每项含 `id`/`title`/`entry`（entry 为 JS 文件名，相对插件 frontend 目录）。

前端通过 `GET /api/plugins/{node_id}/{name}/frontend/{path}` 动态加载插件 JS（后端返回 JSON 包裹的 content），用 Blob URL `import()` 加载为 Vue 组件。插件 JS 应**单文件自包含**（不引用相对路径资源），否则 Blob module 无法解析。

**声明式扩展点（不加载组件）**：`context_menu_items`（目录树右键菜单）、`file_link_handlers`（消息文件路径点击）与 `file_link_menu_items`（消息文件路径右键菜单）不加载前端 JS，只声明「条目 + 回调函数」，回调实现在 `plugin/api.py` 的 `PUBLIC_FUNCTIONS` 白名单内，前端经 `POST /api/plugins/{node_id}/function-call` 调用。三者都支持 `display: preview`（回调返回 Markdown 文本，由宿主的预览弹窗渲染）。

`file_link_handlers` 用于接管「点击会话/终端消息中的文件路径」：默认行为是在编辑器中打开；插件可用 `match.ext`（扩展名数组，大小写不敏感）声明只处理特定文件，回调失败自动回退编辑器打开。示例：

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

`file_link_menu_items` 用于往「会话消息中右键文件路径」的菜单追加条目：菜单首项固定为内置「在编辑器中打开」，其后按扩展清单顺序列出 `match` 命中的插件条目，点击后调用回调（`display: preview` 时以预览弹窗展示返回的 Markdown）。示例：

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

### 7. LSP 语言服务（lsp/，可选）

插件可在 config.yaml 声明 `lsp.languages`，为指定语言注册 LSP 服务器。声明会按语言名**深度合并**进全局 `lsp.languages`（与用户手动写全局 `~/.jarvis/config.yaml` 等效），插件安装后免重启生效、卸载后自动撤销。

```yaml
lsp:
  languages:
    python:
      command: "pyright-langserver"
      args: ["--stdio"]
      file_extensions: [".py"]
      root_markers: ["pyproject.toml", "setup.py"]
```

- `command` 必填，其余字段可选；`enable: false` 可禁用该语言服务。
- **合并语义**：多插件声明同一语言时按语言名深度合并（`file_extensions`/`args`/`root_markers` 等列表字段追加合并），不同语言互不覆盖；优先级为「项目配置 > 后加载插件 > 前加载插件 > 内置默认」。
- **⚠️ 安全提示**：`command` 会在本机启动外部语言服务器进程（与 `mcp` 的 `command` 同级别）。安装插件前请确认插件来源可信、`command` 指向预期程序。

### 8. 事件回调（event_callbacks/，可选）

插件可在 config.yaml 声明 `event_callbacks`，注册插件自带的事件回调，在 Agent 生命周期事件被触发时执行。声明合并进全局配置，插件安装后免重启生效、卸载后自动撤销。

```yaml
event_callbacks:
  # 形式一：字符串目录（自动探测事件，默认 event_bus）
  - "{% raw %}{{plugin_dir}}{% endraw %}/callbacks"
  # 形式二：字典（显式声明事件与注册目标）
  - dir: "{% raw %}{{plugin_dir}}{% endraw %}/callbacks"
    events: ["task_started", "task_completed"]
    target: "event_bus"
```

**回调文件约定**：目录内每个 `.py` 文件（跳过 `__init__.py`）按文件名前缀匹配事件短名，如 `task_started_cb.py` → `task_started`。文件内按优先级提供回调（任一命中即注册）：模块级可调用对象 `<event>_cb`；工厂方法 `get_<event>_cb()` / `register_<event>_cb()`。

```python
# callbacks/task_started_cb.py
def task_started_cb(agent, **kwargs):
    """任务开始时被调用（event_bus 通知型）。"""
    print(f"任务开始: {kwargs.get('name', '')}")
```

**target 约束**：

- `event_bus`（通知型，默认）：全部 14 个事件均支持，回调在事件触发时被调用，返回值不参与逻辑。
- `hook`（拦截型）：仅支持 `before_tool_call`，回调返回 `False` 可拦截工具执行；同时订阅 EventBus 作为通知。
- `modifier`（修改型）：仅支持 `before_model_call` / `before_summary`，回调返回修改后的值。
- target 与事件不匹配时（如 `hook` + `task_started`）会**显式告警并跳过**，不会静默降级。

**事件短名**：`before_tool_call` / `after_tool_call` / `task_started` / `task_completed` / `before_summary` / `after_summary` / `before_addon_prompt` / `after_addon_prompt` / `before_history_clear` / `after_history_clear` / `before_model_call` / `after_model_call` / `interrupt_triggered` / `before_tool_filter` / `tool_filtered`。

> **与旧字段的关系**：`before_tool_call_cb_dirs` / `after_tool_call_cb_dirs` / `before_model_call_cb_dirs` / `summary_cb_dirs` 四个旧字段仍受支持（向后兼容），`event_callbacks` 是新增的统一入口，两者可共存。

### 9. 工具调用解析器（tool_call_parsers/，可选，接口版本 1.2）

插件可在 config.yaml 声明 `tool_call_parsers`，注册插件自带的**工具调用解析器**，让 Jarvis 识别新的 tool_call 文本格式而无需改内核（Issue #377）。安装后自动注册进 `ToolCallParserRegistry`，卸载后精确撤销。

```yaml
tool_call_parsers:
  - "{% raw %}{{plugin_dir}}{% endraw %}/tool_call_parsers"
```

**解析器文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一导出，任一命中即注册：

```python
# 形式一：模块级函数 + 模块级常量
TOOL_CALL_PARSER_NAME = "my_fmt"              # 解析器名（缺省用文件名 stem）
TOOL_CALL_PARSER_PRIORITY = 10                # 优先级（缺省 0，越大越先执行）
TOOL_CALL_PARSER_DESCRIPTION = "自定义格式"    # 描述（可选）

def parse_tool_calls(content):
    """返回 [{"name": 工具名, "arguments": {...}}, ...]；未命中返回 []，不要抛异常。"""
    return []

# 形式二：工厂函数（单文件注册多个解析器）
def register_tool_call_parsers():
    return [("fmt_a", _parse_a, 20, "格式A"), ("fmt_b", _parse_b, 10)]
```

**执行语义**：

- 插件解析器按 `priority` **降序**、同优先级按名字升序执行，结果与内置解析器合并后统一按「是否为已注册工具名」过滤。
- **异常隔离**：单个解析器抛异常或返回非列表时记录告警并跳过，不影响其他解析器与内置解析器，不中断主流程。
- **内置兜底不变**：`ToolRegistry._extract_tool_calls` 的内置解析器与模糊 JSON 兜底全部保留；**未声明插件解析器时行为与引入前完全一致**。
- **撤销可逆**：`revoke_plugin` 返回 `tool_call_parsers` 撤销数量，只移除该插件的解析器，其他插件与非插件解析器保留。


**消费与重载**：`ToolRegistry._extract_tool_calls` 解析入口最先调用 `ToolCallParserRegistry.instance().parse(content)`；网关启动时 `load_plugin_parsers()` 并注册撤销器，插件安装/卸载/启用/禁用时 `reload_plugin_parsers()` 免重启生效。

### 10. 工具结果渲染器（tool_result_renderers/，可选，接口版本 1.3）
插件可在 config.yaml 声明 `tool_result_renderers`，注册插件自带的**工具结果渲染器**，接管工具结果的呈现方式而无需改内核（Issue #378）。安装后自动注册进 `ToolResultRendererRegistry`，卸载后精确撤销。
```yaml
tool_result_renderers:
  - "{% raw %}{{plugin_dir}}{% endraw %}/tool_result_renderers"
```
**渲染器文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一导出，任一命中即注册：
```python
# 形式一：模块级函数 + 模块级常量
TOOL_NAMES = ["web_search"]                  # 负责的工具名；空/不声明表示匹配所有工具，支持 "*" 通配
TOOL_RESULT_RENDERER_NAME = "my_renderer"    # 渲染器名（缺省用文件名 stem）
TOOL_RESULT_RENDERER_PRIORITY = 10           # 优先级（缺省 0，越大越先执行）
TOOL_RESULT_RENDERER_DESCRIPTION = "摘要"     # 描述（可选）
def render(tool_name, result, context):
    """返回渲染后的文本；返回 None 表示不处理，交给下一个渲染器/内置默认。

    result:  {"success": bool, "stdout": str, "stderr": str}
    context: {"agent": Agent, "arguments": dict, "elapsed_time": float, "platform": ...}
    """
    return None
# 形式二：工厂函数（单文件注册多个渲染器）
def register_tool_result_renderers():
    return [("r_a", _render_a, ["tool_a"], 20, "工具A"), ("r_b", _render_b, ["*"], 10)]
```
**执行语义**：
- **匹配顺序**：`TOOL_NAMES` 精确匹配 → 通配（`*`/空列表）→ 内置默认；同档内按 `priority` 降序、名字升序。
- **链式降级**：返回 `None` 交给下一个渲染器；全部返回 `None` 回退内置默认呈现，**未声明插件渲染器时行为与引入前完全一致**。
- **异常隔离**：单个渲染器抛异常或返回非 `str` 且非 `None` 时记录告警并跳过，不中断工具调用。
- **与 sanitizer 的关系**：渲染结果仍走 `_compress_output`、追加 `<execution_time>`、超长输出落盘；`tool_output_sanitizer` 在**渲染之后**执行，清洗最终文本。
- **撤销可逆**：`revoke_plugin` 返回 `tool_result_renderers` 撤销数量，只移除该插件的渲染器。
**消费与重载**：原生协议（`execute_native_tool_call`）与文本协议（`handle_tool_calls`）统一经 `ToolRegistry._render_tool_output` 调用；网关启动时 `load_plugin_renderers()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_renderers()` 免重启生效。
### 11. Prompt 片段（prompt_segments/，可选，接口版本 1.4）
插件可在 config.yaml 声明 `prompt_segments`，以**声明式**方式参与 prompt 组装：注册「命名片段 + 插入锚点」，把插件说明/动态上下文注入 system prompt 或本轮消息，无需改内核（Issue #379）。安装后自动注册进 `PromptSegmentRegistry`，卸载后精确撤销。
```yaml
prompt_segments:
  - "{% raw %}{{plugin_dir}}{% endraw %}/prompt_segments"
```
**片段文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册，任一命中即注册：
```python
# 形式一：模块级 SEGMENT + render(ctx)
SEGMENT = {
    "id": "my_plugin_context",     # 片段 ID（缺省用文件名 stem）
    "anchor": "system_prompt",     # 锚点，见下表（缺省 system_prompt）
    "priority": 100,               # 同锚点内排序，小的在前（缺省 100）
    "enabled": lambda ctx: True,   # 可选：按运行时条件启用
    "description": "说明",          # 可选
}
def render(ctx):
    """返回要插入的文本；返回 None 表示本轮不插入。
    ctx: {"agent", "anchor", "model", "messages", "tools", "variables"}
    """
    return "当前工作目录：{% raw %}{{cwd}}{% endraw %}"
# 形式二：工厂函数（单文件注册多个片段）
def register_prompt_segments():
    return [("seg_a", _render_a, "system_prompt", 10), ("seg_b", _render_b, "user_suffix", 100)]
```
**锚点**：`system_prompt`（system prompt 末尾）/ `user_prefix`（本轮用户消息之前）/ `user_suffix`（本轮用户消息之后）/ `round_prefix`（本轮消息最前面，内置「当前时间」之后）。
**变量插值**：渲染结果中的 `{% raw %}{{变量名}}{% endraw %}` 由框架替换，内置 `cwd`/`model`/`date`/`time`/`llm_group`/`agent_name`；插件可实现 `register_prompt_variables()` 返回 `(name, getter)` 列表注册自定义变量；未知变量原样保留。
**执行语义**：
- **排序**：同锚点内按 `priority` 升序（同优先级按片段 ID 升序）；片段间以空行连接。
- **条件启用**：`enabled(ctx)` 返回假值跳过。
- **异常隔离**：片段抛异常、返回非 `str`/`None` 时记录告警并跳过，不影响其他片段与主流程。
- **向后兼容**：**未声明插件片段时行为与引入前完全一致**（system prompt 逐字符不变）。
- **撤销可逆**：`revoke_plugin` 返回 `prompt_segments` 撤销数量，只移除该插件的片段与变量。
**消费与重载**：`PromptManager.build_system_prompt`（`system_prompt`）、`Agent._add_addon_prompt`（`user_prefix`/`user_suffix`）、`run_loop._augment_round_prompt`（`round_prefix`）在组装时调用 `_render_plugin_segments(anchor, ...)`；网关启动时 `load_plugin_segments()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_segments()` 免重启生效。

**消费与重载**：`ToolRegistry._extract_tool_calls` 解析入口最先调用 `ToolCallParserRegistry.instance().parse(content)`；网关启动时 `load_plugin_parsers()` 并注册撤销器，插件安装/卸载/启用/禁用时 `reload_plugin_parsers()` 免重启生效。

### 12. 上下文压缩器（context_compressors/，可选，接口版本 1.5）
插件可在 config.yaml 声明 `context_compressors`，以**声明式**方式提供上下文压缩策略，替换内置压缩流程而无需改内核（Issue #380）。安装后自动注册进 `ContextCompressorRegistry`，卸载后精确撤销。
```yaml
context_compressors:
  - "{% raw %}{{plugin_dir}}{% endraw %}/compressors"
```
**策略文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 STRATEGY + compress(messages, ctx)
STRATEGY = {
    "id": "keep_recent",           # 策略 ID（缺省用文件名 stem）
    "priority": 100,               # 尝试顺序，小的先试（缺省 100）
    "match": {"model": "gpt-*"},   # 可选：模型名 fnmatch 通配，缺省匹配全部
    "trigger_ratio": 0.75,         # 可选：覆盖默认触发阈值（已用比例）
    "description": "说明",          # 可选
}
def compress(messages, ctx):
    """返回压缩后的消息列表；返回 None 表示不处理，交给下一个策略。
    ctx: {"agent", "model", "model_name", "context_window", "token_count",
          "remaining_tokens", "used_ratio", "trigger_reason", "messages"}
    """
    system = [m for m in messages if m.get("role") == "system"]
    kept = [m for m in messages if m.get("role") != "system"][-20:]
    while kept and kept[0].get("role") == "tool":  # 不切断工具调用配对
        kept.pop(0)
    return system + kept
# 形式二：工厂函数（单文件注册多个策略）
def register_context_compressors():
    return [("aggressive", _aggressive, 10, {"model": "deepseek*"}, 0.7), ("conservative", _conservative, 200)]
```
**执行语义**：
- **顺序**：按 `priority` 升序尝试（同优先级按策略 ID 升序）；`match.model` 用 fnmatch 通配，缺省匹配全部。
- **生效规则**：首个返回非 `None` 的策略生效（结果写回模型历史），全部 `None` 时走内置压缩。
- **异常隔离**：抛异常、返回非 `list`、元素非 `dict` 或空列表时记录告警并跳过，不影响后续策略与主流程。
- **触发阈值**：`trigger_ratio` 覆盖内置默认 0.90（已用比例），由 `run_loop._resolve_compressor_trigger_ratio` 在触发判定前查询。
- **⚠ 压缩有损**：返回的消息列表必须合法，`tool_calls` 与工具结果消息必须成对保留，不能被打断。
- **向后兼容**：**未声明插件策略时行为与引入前完全一致**。
- **撤销可逆**：`revoke_plugin` 返回 `context_compressors` 撤销数量，只移除该插件的策略。
**消费与重载**：`run_loop.check_and_compress_context` 在压缩触发时先调用 `_apply_plugin_compression()`，未命中再走内置 `_adaptive_compression()` / `_summarize_and_clear_history()`；网关启动时 `load_plugin_compressors()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_compressors()` 免重启生效。

### 13. 消息渲染器（message_renderers/，可选，接口版本 1.6）
插件可在 config.yaml 声明 `message_renderers`，以**声明式**方式按消息类型接管消息渲染，让插件不仅能「造消息」还能「管呈现」（Issue #381）。安装后自动注册进 `MessageRendererRegistry`，卸载后精确撤销。
```yaml
message_renderers:
  - "{% raw %}{{plugin_dir}}{% endraw %}/renderers"
```
**渲染器文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 RENDERER + render(message, ctx)
RENDERER = {
    "id": "my_json_table",                                  # 渲染器 ID（缺省用文件名 stem）
    "priority": 100,                                        # 尝试顺序，小的先试（缺省 100）
    "match": {"message_type": ["my_plugin_query_result"]},  # 可选：消息类型匹配
    "description": "把查询结果渲染成表格",                    # 可选
}
def render(message, ctx):
    """返回渲染后的 HTML 字符串；返回 None 表示不处理，交给下一个渲染器。
    ctx: {"message_type", "text", "lang", "context", "message"}
    """
    rows = (message.get("context") or {}).get("rows") or []
    cells = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table>{cells}</table>"
# 形式二：工厂函数（单文件注册多个渲染器）
def register_message_renderers():
    return [("query_table", _render_table, 10, {"message_type": ["my_plugin_query_result"]}), ("query_chart", _render_chart, 20)]
```
**执行语义**：
- **顺序**：按 `priority` 升序尝试（同优先级按 ID 升序）；`match.message_type` 支持字符串/列表，元素用 fnmatch 通配（如 `my_plugin_*`），缺省匹配全部。
- **生效规则**：首个返回非空字符串的渲染器生效，结果作为该条消息的 HTML 下发；全部 `None` 时前端走内置渲染。
- **异常隔离**：抛异常、返回非 `str` 或空字符串时记录告警并跳过，不影响后续渲染器与主流程。
- **渲染位置**：渲染在**后端**执行——`jarvis_utils/output.py` 的 `emit_output()` 命中插件渲染器时把结果写入 `GatewayOutputEvent.html`，网关作为 `payload.html` 下发，前端 `renderMessageHtml()`（`useMessage.js`）优先采用。
- **⚠ 流式输出（`STREAM_*`）不参与插件渲染**：chunk 只带增量文本，无法整体渲染。
- **⚠ 安全边界**：结果由前端 `v-html` 注入，**插件被视为可信代码**，必须自行 `html.escape()` 转义外部数据，宿主不做额外清洗。
- **向后兼容**：**未声明插件渲染器时行为与引入前完全一致**（payload 不含 `html`，前端走原渲染路径）。
- **撤销可逆**：`revoke_plugin` 返回 `message_renderers` 撤销数量，只移除该插件的渲染器。
**消费与重载**：网关启动时 `load_plugin_renderers()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_renderers()` 免重启生效。
### 14. 工具审批策略（approval_policies/，可选，接口版本 1.7）
插件可在 config.yaml 声明 `approval_policies`，以**声明式**方式提供工具执行的**分级审批**策略（Issue #382）。安装后自动注册进 `ApprovalPolicyRegistry`，卸载后精确撤销。
```yaml
approval_policies:
  - "{% raw %}{{plugin_dir}}{% endraw %}/policies"
```
**策略文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 POLICY + evaluate(tool_name, arguments, ctx)
POLICY = {
    "id": "dangerous_shell",              # 策略 ID（缺省用文件名 stem）
    "priority": 100,                      # 求值顺序，小的先求值（缺省 100）
    "match": {"tool": "execute_script"},  # 可选：工具名匹配（fnmatch 通配，缺省匹配全部）
    "description": "危险命令每次确认",     # 可选
}
def evaluate(tool_name, arguments, ctx):
    """返回决策字典；返回 None 表示不处理，交给下一个策略。
    ctx: {"agent", "agent_name", "tool_name", "arguments", "cwd", "session_id", "non_interactive"}
    """
    script = str((arguments or {}).get("content") or "")
    if "rm -rf" in script:
        return {"decision": "ask", "reason": "命令包含 rm -rf", "timeout": 60, "escalate_sandbox": False}
    return None

# 形式二：工厂函数（单文件注册多个策略）
def register_approval_policies():
    return [("allow_read", _allow_read, 10, {"tool": "read_*"}), ("log_curl", _log_curl, 20, {"tool": "curl"})]
```
**决策取值**：`allow`（放行）/ `deny`（拒绝，不执行）/ `ask`（用户确认，**超时或拒绝按 deny**）/ `log_only`（放行并写审计）。
**执行语义**：
- **顺序**：按 `priority` 升序求值（同优先级按 ID 升序）；`match.tool` 支持字符串/列表，元素用 fnmatch 通配（如 `mcp_*`），缺省匹配全部。
- **fail-closed 汇总**：按强度 `deny > ask > allow > log_only` 取最强决策，遇 `deny` 提前结束；全部 `None` 时**不干预**（沿用原有 `execute_tool_confirm` 行为）。
- **异常隔离**：抛异常、返回非 `dict` 或 `decision` 非法时记录告警并跳过，不影响后续策略与主流程。
- **两条交互路径**：`ask` 统一经 `user_confirm(tip, False, timeout=...)` —— 网关模式经 `GatewayConfirmRequest.metadata.timeout` 透传等待秒数，超时按 **deny**；终端模式用户不确认即拒绝；非交互模式默认拒绝。
- **执行点**：文本协议（`tool_executor.execute_tool_call`）与原生协议（`Agent._exec_native_one`）在原有确认门控**之前**求值；存在任何已注册策略时原生协议的并行批次自动降级为串行。
- **向后兼容**：**未声明插件策略时行为与引入前完全一致**（求值零开销直接返回 `None`）。
- **⚠ `escalate_sandbox` 当前仅记录**（写入审计），宿主尚无沙箱执行设施，不做实际沙箱切换。
- **撤销可逆**：`revoke_plugin` 返回 `approval_policies` 撤销数量，只移除该插件的策略。
**消费与重载**：网关启动时 `load_plugin_policies()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_policies()` 免重启生效。

### 15. 会话存储（session_stores/，可选，接口版本 1.8）
插件可在 config.yaml 声明 `session_stores`，把会话的**保存 / 读取 / 列举 / 删除**交给自定义后端（PostgreSQL、Redis、对象存储、远端会话服务等），实现**可插拔的会话存储后端**（Issue #383）。安装后自动注册进 `SessionStoreRegistry`，卸载后精确撤销。
```yaml
session_stores:
  - "{% raw %}{{plugin_dir}}{% endraw %}/session_stores"
```
**后端文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 STORE + 能力函数（四个能力均可选，只实现需要的）
STORE = {
    "id": "pg",                # 后端 ID（缺省用文件名 stem）
    "priority": 100,           # 优先级，小的优先（缺省 100）
    "is_default": True,        # 是否声明为默认后端（缺省 False）
    "description": "PG 会话存储",  # 可选
}
def save(session_id, data, ctx):
    """保存会话，返回 True/False。session_id 为会话文件路径。"""
def load(session_id, ctx):
    """返回 {"messages": [...], "platform_type": ..., "session_meta": {...}} 或 None。"""
def list_sessions(ctx):
    """返回 [{"id","name","timestamp","commit_status","auto_save"}, ...] 或 None。"""
def delete(session_id, ctx):
    """删除会话，返回 True/False。"""
# 形式二：工厂函数（单文件注册多个后端）
def register_session_stores():
    return [("pg", {"save": _pg_save, "load": _pg_load}, 10, True, "PG"), ("s3", {"save": _s3_save}, 50, False, "S3 备份")]
```
**执行语义**：
- **内置后端始终存在**：无插件默认后端时行为与引入前**逐字符一致**（零开销直接走原 `SessionManager` 逻辑）。
- **默认后端选择**：`is_default: True` 的后端成为默认；多个默认时按 `priority` 升序、同优先级按 ID 升序取第一个并告警。
- **默认后端接管**：默认后端实现了某能力时该能力由它处理，内置逻辑不再执行。
- **双写（best-effort）**：非默认后端实现 `save`/`delete` 时同样被调用（备份/镜像），失败仅告警。
- **fail-open 降级**：默认后端 `save`/`load`/`list_sessions`/`delete` 抛异常、返回 `False` 或非法类型（`load` 非 `dict`、`list_sessions` 非 `list`）时自动回落内置 JSON 并告警——**插件后端故障不会导致会话丢失**。
- **异常隔离**：模块加载/工厂执行抛异常仅告警跳过，不影响其它后端与主流程。
- **`ctx` 字段**：`{"agent", "agent_name", "cwd", "session_id", "session_dir"}`。
- **已知边界**：`session_id` 使用会话文件路径（插件需自行映射主键）；`session_daemon` 的实时落盘兜底仍只写本地 JSON；内置 JSON 后端保留在 `SessionManager` 原路径中作为回退，未抽成独立类。
**消费与重载**：网关启动时 `load_plugin_stores()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_stores()` 免重启生效（按后端来源插件精确撤销旧后端，含来源未知目录）。
**撤销可逆**：`revoke_plugin` 返回 `session_stores` 撤销数量，只移除该插件的后端。

### 16. 规则选择（rule_selectors/，可选，接口版本 1.9）
插件可在 config.yaml 声明 `rule_selectors`，干预规则的**自动选择**：过滤候选规则、改写选择结果，或用自定义策略替换内置选择方法。安装后自动注册进 `RuleSelectorRegistry`，卸载后精确撤销。
```yaml
rule_selectors:
  - "{% raw %}{{plugin_dir}}{% endraw %}/selectors"
```
**选择器文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 SELECTOR + 函数（select / filter_rules 均可选）
SELECTOR = {
    "id": "my_sel",            # 选择器 ID（缺省用文件名 stem）
    "priority": 100,           # 优先级，小的先执行（缺省 100）
    "description": "自定义规则选择",  # 可选
}
def select(task_description, ctx):
    """返回规则名列表表示替换内置选择结果；None 表示不处理。"""
    return ["builtin:my_rule.md"]  # 或 ["__NO_RULES_NEEDED__"] 表示任务无需规则
def filter_rules(task_description, rule_names, ctx):
    """对已选出的规则做过滤/修改；返回列表为新结果，None 表示不修改。"""
    return [n for n in rule_names if n != "builtin:noise.md"]
# 形式二：工厂函数（单文件注册多个选择器，handlers 含 select / filter_rules 键）
def register_rule_selectors():
    return [("my_sel", {"select": _select, "filter_rules": _filter}, 10, "多选择器")]
```
**执行语义**：
- **未声明零开销**：无任何插件选择器时 `select_rule_by_task` / `match_task_cheap` 行为与引入前**逐字符一致**。
- **`select` 链**：按 `priority` 升序（同优先级按 ID 升序）依次执行；第一个返回非 `None` 列表的选择器**替换**内置选择结果，后续选择器与内置 LLM 选择不再执行；全部返回 `None` 时走内置逻辑。
- **`filter_rules` 链**：内置逻辑选出规则后按顺序过滤，返回 `None` 的选择器不修改列表，返回列表则作为新结果传给下一个。
- **`__NO_RULES_NEEDED__` 标记**：`select` 返回 `["__NO_RULES_NEEDED__"]` 表示任务无需规则（`match_task_cheap` 转为空列表）。
- **异常隔离**：选择器抛异常或返回非法类型（非 `list`/`str` 或元素非字符串）时仅告警跳过，不影响后续选择器与主流程。
- **`ctx` 字段**：`{"task_description", "rules_manager"}`，`match_task_cheap` 链路额外带 `"mode": "cheap"`。
**消费与重载**：网关启动时 `load_plugin_selectors()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_selectors()` 免重启生效。
**撤销可逆**：`revoke_plugin` 返回 `rule_selectors` 撤销数量，只移除该插件的选择器。
### 17. 工具过滤（tool_filters/，可选，接口版本 1.9）
插件可在 config.yaml 声明 `tool_filters`，按策略**过滤可用工具**（例如按任务类型隐藏危险工具、按环境禁用某些工具）。安装后自动注册进 `ToolFilterRegistry`，卸载后精确撤销。
```yaml
tool_filters:
  - "{% raw %}{{plugin_dir}}{% endraw %}/filters"
```
**过滤器文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 FILTER + filter_tools 函数
FILTER = {
    "id": "my_filter",         # 过滤器 ID（缺省用文件名 stem）
    "priority": 100,           # 优先级，小的先执行（缺省 100）
    "description": "按策略过滤工具",  # 可选
}
def filter_tools(task, tools, ctx):
    """返回过滤后的工具名列表；None 表示不修改。"""
    return [t for t in tools if t != "dangerous_tool"]
# 形式二：工厂函数（单文件注册多个过滤器）
def register_tool_filters():
    return [("my_filter", _filter, 10, "多过滤器")]
```
**执行语义**：
- **未声明零开销**：无任何插件过滤器时 `Agent._filter_tools_if_needed` 行为与引入前**逐字符一致**。
- **链式过滤**：按 `priority` 升序（同优先级按 ID 升序）依次执行；每个过滤器返回列表则作为新工具名列表传给下一个，返回 `None` 则不修改；全部返回 `None` 时原样返回。
- **必选工具始终保留**：`execute_script` 等 `_required_tools` 在过滤后仍会被补回，不会被插件过滤掉。
- **空列表**：过滤器返回 `[]` 表示过滤掉全部可选工具（必选工具仍保留）。
- **异常隔离**：过滤器抛异常或返回非法类型时仅告警跳过，不影响后续过滤器与主流程。
- **`ctx` 字段**：`{"task", "agent", "tool_registry"}`。
**消费与重载**：网关启动时 `load_plugin_filters()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_filters()` 免重启生效。
**撤销可逆**：`revoke_plugin` 返回 `tool_filters` 撤销数量，只移除该插件的过滤器。
### 18. 任务分析钩子（task_analysis_hooks/，可选，接口版本 1.9）
插件可在 config.yaml 声明 `task_analysis_hooks`，在**任务分析（复盘）之前**介入：跳过分析，或替换/追加分析提示词。安装后自动注册进 `TaskAnalysisHookRegistry`，卸载后精确撤销。
```yaml
task_analysis_hooks:
  - "{% raw %}{{plugin_dir}}{% endraw %}/hooks"
```
**钩子文件约定**：目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 HOOK + before_analysis 函数
HOOK = {
    "id": "my_hook",           # 钩子 ID（缺省用文件名 stem）
    "priority": 100,           # 优先级，小的先执行（缺省 100）
    "description": "跳过简单任务的分析",  # 可选
}
def before_analysis(ctx):
    """返回 dict 干预分析流程；None 表示不干预。"""
    return {"skip": True}      # 或 {"prompt": "..."} 替换 / {"append": "..."} 追加
# 形式二：工厂函数（单文件注册多个钩子）
def register_task_analysis_hooks():
    return [("my_hook", _hook, 10, "多钩子")]
```
**执行语义**：
- **未声明零开销**：无任何插件钩子时 `TaskAnalyzer.trigger_task_analysis` / `_prepare_analysis_prompt` 行为与引入前**逐字符一致**。
- **`skip`**：任一钩子返回 `{"skip": True}` 时立即跳过分析（标记 `_analysis_done` 并返回，不再询问用户），后续钩子不再执行。
- **`prompt`**：返回 `{"prompt": "..."}` 会**替换**分析提示词；多个钩子时后执行的覆盖先执行的。
- **`append`**：返回 `{"append": "..."}` 会**追加**到提示词末尾；多个钩子的 `append` 按执行顺序以空行连接。
- **异常隔离**：钩子抛异常或返回非法类型（非 `dict`）时仅告警跳过，不影响后续钩子与主流程。
- **`ctx` 字段**：`{"agent", "auto_completed"}`。
**消费与重载**：网关启动时 `load_plugin_hooks()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_hooks()` 免重启生效。
**撤销可逆**：`revoke_plugin` 返回 `task_analysis_hooks` 撤销数量，只移除该插件的钩子。
### 19. 插件上下文数据（plugin_context/，可选，接口版本 1.10）
插件只能通过 `plugin_configs` 读取静态配置（只读），没有可写的上下文数据存储。`plugin_context` 扩展点提供**带命名空间隔离的持久化 KV 存储**，让插件可以保存与读取自己的上下文数据（运行状态、缓存、计数器、用户偏好等），并支持插件提供自定义存储后端。
**开箱即用（无需声明扩展点）**：内置 JSON 文件存储按插件名隔离，所有插件的数据统一存放在 `<data_dir>/plugin_context/data.json`（结构 `{plugin_name: {key: value}}`，原子写入）：
```python
from jarvis.jarvis_agent.plugin_context import (
    get_plugin_data, set_plugin_data, delete_plugin_data, list_plugin_data_keys,
)
set_plugin_data("my_plugin", "counter", 1)   # 写入（value 需可 JSON 序列化）
get_plugin_data("my_plugin", "counter")      # 读取（不存在返回 None）
list_plugin_data_keys("my_plugin")           # 列出全部 key（升序）
delete_plugin_data("my_plugin", "counter")   # 删除（key 不存在返回 False）
```
**命名空间隔离**：读写以插件名为命名空间，插件只能读写自己的数据；插件名非法（空、含路径分隔符或 `..`）时抛 `ValueError`。
**自定义存储后端**：config.yaml 声明 `plugin_context` 字段指向后端实现目录：
```yaml
plugin_context:
  - "{% raw %}{{plugin_dir}}{% endraw %}/context_stores"
```
目录内每个 `.py`（跳过 `__init__.py`）按以下两种形式之一注册：
```python
# 形式一：模块级 CONTEXT_STORE + 能力函数（get/set/delete/list_keys 均可选）
CONTEXT_STORE = {
    "id": "redis",             # 后端 ID（缺省用文件名 stem）
    "priority": 100,           # 越小越优先（缺省 100）
    "is_default": False,       # 是否作为默认后端
    "description": "上下文数据落 Redis",
}
def get(plugin_name, key, ctx): ...      # 读取；不存在返回 None
def set(plugin_name, key, value, ctx): ...   # 写入；成功返回 True
def delete(plugin_name, key, ctx): ...   # 删除；成功返回 True
def list_keys(plugin_name, ctx): ...     # 列出该插件全部 key
# 形式二：工厂函数（单文件注册多个后端）
def register_context_stores():
    return [("redis", {"get": _get, "set": _set}, 10, True, "Redis 后端")]
```
**执行语义**：
- **默认后端**：内置 JSON 后端始终存在；插件以 `is_default: True` 声明默认后端时改用该后端（多个声明默认时取 `priority` 最小者）。
- **多后端并存（双写）**：非默认后端 best-effort 接收写/删操作，失败只告警。
- **失败降级（fail-open）**：默认后端抛异常或返回失败时自动回落到内置 JSON 后端并告警。
- **异常隔离**：后端函数抛异常、返回非法类型时记录告警并降级。
- **未声明任何插件后端时，行为与内置 JSON 存储一致**（零额外开销）。
**消费与重载**：网关启动时 `load_plugin_stores()` 并注册撤销器，插件安装/卸载/启用/禁用及 `<plugin:插件名>` 手动加载时 `reload_plugin_stores()` 免重启生效。
**撤销可逆**：`revoke_plugin` 返回 `plugin_context` 撤销数量，只移除该插件的后端注册，**不删除已持久化的数据**。
## 开发流程

1. **生成脚手架**：`jarvis --new-plugin <name>`（可加 `--plugin-output-dir <dir>`），生成符合加载约定的完整骨架（config.yaml/README/rules/tools/agents/orchestration/frontend）。
2. **按需实现扩展点**：编辑 config.yaml 声明扩展点，在对应目录实现工具/规则/Agent/编排/前端。
3. **本地验证**：
   - 工具类名与文件名 stem 一致；`execute` 返回 `{"success","stdout","stderr"}`。
   - 规则带 YAML front matter（name/description）。
   - config.yaml 可被 yaml 解析，`{% raw %}{{plugin_dir}}{% endraw %}` 占位正确。
   - 用 `py_compile` 或实际导入验证工具模块语法正确。
4. **安装**：`jarvis --install-plugin <path>`（path 可为目录、tar/tar.gz/tgz/zip 或 http(s) URL）。带 URL 安装会记录来源，供 `--upgrade-plugin` 升级。
5. **查看**：`jarvis --list-plugins` 列出已安装插件。
6. **卸载**：`jarvis --uninstall-plugin <name>`（内置插件不可卸载，会拒绝）。

## 上架插件市场

插件开发完成后，可上架到**插件市场**供全体用户发现与一键安装。市场机制见 #217（建立 Jarvis 插件市场仓库）与 `docs/plugin_development_guide.md`「七·五、插件市场」章节，本规则与之保持一致。

### 1. 市场清单格式

市场仓库含 `plugins/` 目录，**每个插件一个 YAML 文件**（文件名为 `<id>.yaml`），`_` 开头的文件会被客户端当作模板/占位文件跳过（如 `_example.yaml`）：

```text
plugin-market/
├── README.md
└── plugins/
    ├── _example.yaml      # 模板（被跳过）
    ├── my-plugin.yaml     # 真实插件清单
    └── ...
```

清单字段规范（与 `list_market_plugins` 解析一致）：

```yaml
# plugins/my-plugin.yaml
id: my-plugin          # 唯一标识（必填，缺省用文件名）
name: 我的插件          # 展示名（可选，缺省用 id）
description: 插件功能说明
repo: https://github.com/<owner>/my-plugin   # 插件源码仓库（git 来源，必填）
branch: main            # 发布分支（可选，默认 main）
author: 作者名
license: MIT
logo: ""                # 图标（可选，URL 或内联 SVG）
categories:             # 分类标签（可选）
  - 工具
  - 效率
```

> **设计原则**：市场清单**不记录版本号**。客户端从插件仓库的 git HEAD 获取最新版本（与升级检测机制自洽），避免清单与仓库版本不同步。
>
### 2. 上架流程

1. 在官方市场仓库（`skyfireitdiy/plugin-market`）`plugins/` 目录下新增 `<id>.yaml`；
2. 通过 PR 提交，经审核合并后即对全体用户可见；
3. 客户端每次打开「市场」页签会拉取市场仓库最新清单（有本地缓存，离线可用）。

### 3. 上架前检查清单

- [ ] 清单字段完整：`id`/`repo` 必填，`name`/`description`/`author`/`license` 建议齐全
- [ ] `repo`/`branch` 指向正确的插件源码仓库与发布分支
- [ ] 插件 README 完善，含安装与使用说明
- [ ] 插件可正常安装（`jarvis --install-plugin <repo>` 验证通过）
- [ ] 清单**不记录版本号**（客户端从 git HEAD 获取）
- [ ] 文件名 `<id>.yaml` 与 `id` 字段一致，且不以 `_` 开头

## 依赖规范

config.yaml 的 `dependencies` 字段支持三类（见 `_check_dependencies`）：

- **plugins**：其他 Jarvis 插件，含 `name`/`version`/可选 `url`/`tag`/`branch`。带 url 的插件依赖未安装时自动下载安装。
- **python**：Python 包，dict `{包名: 版本约束}` 或 list `[{"name":..., "version":...}]`。
- **commands**：系统命令，list `["git", "jq"]` 或 dict。

依赖不满足时安装会被拒绝；带 url 的插件依赖会尝试自动安装。

## 内置插件规范

- 位于 `builtin/plugins/<name>/`，config.yaml 声明 `builtin: true`。
- 内置插件**不可卸载、不可升级**（`uninstall_plugin` 会防御性拒绝）。
- 若某插件名同时存在于内置目录与数据目录，以内置为准（跳过数据目录副本）。

## 验证检查清单

- [ ] config.yaml 存在且含 `name`/`description`/`version`
- [ ] 扩展点路径用 `{% raw %}{{plugin_dir}}{% endraw %}` 占位，未写死绝对路径
- [ ] 工具类 `name` 等于文件名 stem，实现 `check()` 与 `execute()`
- [ ] 规则文件带 YAML front matter（name/description）
- [ ] 前端 JS 用 `window.Vue`，未 `import 'vue'`，单文件自包含
- [ ] LSP 声明 `command` 必填，确认来源可信（command 会执行外部程序）
- [ ] 依赖声明格式正确（plugins/python/commands）
- [ ] `py_compile` 通过，config.yaml 可解析
- [ ] 安装成功：`jarvis --install-plugin <path>`
- [ ] 卸载可逆：`jarvis --uninstall-plugin <name>` 能撤销注册的资源

## 相关代码位置

- 插件注册追踪：`src/jarvis/jarvis_tools/plugin_registry.py`（PluginRegistry，可逆效应事实来源）
- 工具加载：`src/jarvis/jarvis_tools/registry.py`（`register_tool_by_file`/`_infer_source_plugin`）
- 插件脚手架/安装/卸载/列表：`src/jarvis/jarvis_agent/utils.py`（`scaffold_plugin`/`install_plugin`/`uninstall_plugin`/`list_plugins`/`list_plugins_info`）
- 插件 config 合并：`src/jarvis/jarvis_utils/utils.py`（`_load_plugin_configs`）
- 模板渲染：`src/jarvis/jarvis_utils/template_utils.py`（`render_plugin_config_template`）
- 扩展点目录读取：`src/jarvis/jarvis_utils/config.py`（`get_tool_load_dirs`/`get_rules_load_dirs`/`get_agent_definition_dirs`/`get_plugin_orchestrations`/`get_plugin_tool_call_parser_dirs`）
- 工具调用解析器注册表：`src/jarvis/jarvis_tools/tool_call_parsers.py`（`ToolCallParserRegistry`），消费点 `src/jarvis/jarvis_tools/registry.py`（`_extract_tool_calls`）
- LSP 配置读取：`src/jarvis/jarvis_lsp/config.py`（`LSPConfigReader`，读取全局 `lsp.languages`）
- 消息渲染器注册表：`src/jarvis/jarvis_agent/message_renderers.py`（`MessageRendererRegistry`），消费点 `src/jarvis/jarvis_utils/output.py`（`emit_output` / `_render_plugin_message_html`）
- 上下文压缩策略注册表：`src/jarvis/jarvis_agent/context_compressors.py`（`ContextCompressorRegistry`），消费点 `src/jarvis/jarvis_agent/run_loop.py`（`_resolve_compressor_trigger_ratio` / `_apply_plugin_compression`）
- Prompt 片段注册表：`src/jarvis/jarvis_agent/prompt_segments.py`（`PromptSegmentRegistry`），消费点 `src/jarvis/jarvis_agent/prompt_manager.py`（`build_system_prompt`）/`src/jarvis/jarvis_agent/__init__.py`（`_add_addon_prompt`）/`src/jarvis/jarvis_agent/run_loop.py`（`_augment_round_prompt`）
- 前端扩展加载：`src/jarvis/jarvis_service/frontend/src/pluginExtensions.js`
- CLI 命令：`src/jarvis/jarvis_agent/jarvis.py`
