# role-studio —— 角色工坊插件

可视化定义、管理与编排 Agent 角色（Role Profile）的 Jarvis 内置插件。

- **角色**：自定义 `system_prompt`、可用工具（白/黑名单）、可加载规则（白/黑名单）
- **从角色创建 Agent**：`jvs --role <id>` / `jca --role <id>`，或管理页一键创建
- **可视化工作流编排**：把角色编排成 DAG 工作流，导出编排文件并交给
  `pipeline_runner` 运行（复用网关 `/api/run-orchestration` 与事件总线）

> **内置插件**：`role-studio` 已内置到 Jarvis 源码（`builtin/plugins/role-studio/`），
> 随 Jarvis 分发、无需安装、不可卸载/升级。

## 目录结构

```text
role-studio/
├── config.yaml              # 插件配置（rules_load_dirs + frontend.sidebar_views + capabilities）
├── rules/
│   └── role-studio.md       # 规则：何时用角色工坊、角色数据结构、编排约定
├── frontend/
│   ├── icon.svg             # 插件图标
│   └── sidebar_view.js      # 活动栏侧边栏视图（角色管理 + 工作流编排，window.Vue 组件）
├── plugin/
│   └── api.py               # 插件私有功能层（CRUD / 创建 Agent / 导出 / 运行）
└── tests/
    └── test_role_studio.py  # 角色读取/过滤/应用 + 插件 API 测试
```

## 角色数据结构

角色数据通过 `plugin_context` 持久化在插件命名空间 `role-studio` 下
（`<data_dir>/plugin_context/role-studio/data.json`，key 为 `role:<id>`）：

```json
{
  "id": "reviewer",
  "name": "代码审查员",
  "description": "只做代码审查，不改代码",
  "system_prompt": "你是严格的代码审查员……",
  "tools": {"allow": ["read_code", "search_web"], "deny": []},
  "rules": {"allow": ["orchestrator"], "deny": []}
}
```

语义（实现见 `src/jarvis/jarvis_agent/role_profiles.py`）：

- `tools.allow` 非空时只保留这些工具（交集），`tools.deny` 从中剔除；
  必选工具 `execute_script` 始终保留。
- `rules.allow` 非空时只加载这些规则，`rules.deny` 从中剔除。
- `system_prompt` 非空时覆盖 Agent 默认 system_prompt。

角色 id 仅允许字母数字及 `_ . -`（`^[A-Za-z0-9][A-Za-z0-9_.-]*$`）。

**内置默认角色**：`default`（名称「默认角色」，`builtin: true`）始终存在于角色列表中，
等价于不做任何过滤的默认 Agent 配置；不可删除（`delete_role` 会拒绝），可编辑，
用户无需先建角色即可直接编排工作流。

## 使用方式

### 1. 活动栏「角色工坊」图标

登录后点击左侧活动栏的「角色工坊」图标（若图标被收进「更多」菜单，点开即可找到；
普通登录用户即可使用，不受 `admin:plugins` 权限限制）：

- **角色管理**：新建/编辑/删除角色；编辑表单可填 `system_prompt`，工具/规则的
  白名单与黑名单均以勾选网格选择，且各自带一个快速过滤框（按名称子串过滤）。
- **从角色创建 Agent**：角色行点「创建 Agent」，选 agent 类型（`agent`=jvs /
  `code_agent`=jca）、名称、工作目录、目标节点、初始任务。
- **工作流编排**：新建工作流 → 逐条添加阶段（阶段名、角色、依赖阶段、任务、
  输出产物）→ 保存 / 导出 / 运行。

### 2. 命令行 `--role`

```bash
jvs --role reviewer            # 从角色创建 agent 类型的 Agent
jca --role reviewer            # 从角色创建 code_agent 类型的 Agent
```

角色在 Agent 初始化完成后应用：覆盖 system_prompt → 裁剪工具 → 裁剪规则。

### 3. 编排工作流

工作流数据存 `plugin_context`（key 为 `workflow:<id>`），结构：

```json
{
  "id": "code-review",
  "name": "代码审查流水线",
  "spec": "编排背景说明",
  "working_dir": ".",
  "default_on_error": "abort",
  "stages": [
    {"stage": "plan", "role": "planner", "task": "拆解任务", "depends_on": [], "output": "plan.md"},
    {"stage": "review", "role": "reviewer", "task": "审查代码", "depends_on": ["plan"], "output": "review.md"}
  ]
}
```

导出为编排 YAML（`<data_dir>/role_studio_workflows/<id>.yaml`）：

```yaml
agents:
  - name: plan__planner
    working_dir: .
    task: 拆解任务
    role: planner
  - name: review__reviewer
    working_dir: .
    task: 审查代码
    role: reviewer
flow:
  - stage: plan
    agent: plan__planner
    output: plan.md
  - stage: review
    agent: review__reviewer
    depends_on: [plan]
    output: review.md
```

`pipeline_runner._build_create_agent_kwargs` 会把 agent 定义里的 `role` 合并进
`additional_args`（`{"role": <role_id>}`），网关 `_build_command` 转成
`--role <role_id>` 传给 jvs/jca。

## 插件私有功能（`plugin/api.py`）

gateway 通过 `POST /api/plugins/{node_id}/function-call` 调用，仅允许
`PUBLIC_FUNCTIONS` 白名单内函数。插件函数若声明了 `user_info` 参数，gateway 会把
当前调用者的认证信息（含 `user_id`）注入该参数：

| 函数 | 说明 |
|---|---|
| `list_roles` / `get_role` / `save_role` / `delete_role` | 角色 CRUD |
| `create_agent_from_role` | 从角色创建 Agent（透传 `additional_args={"role": id}`；声明 `user_info` 参数，取 `user_id` 作为新 Agent 的 `owner_id`） |
| `list_workflows` / `get_workflow` / `save_workflow` / `delete_workflow` | 工作流 CRUD |
| `export_workflow` | 导出编排 YAML 文件 |
| `run_workflow` | 导出后同步运行（阻塞至 DAG 完成；前端优先用 `/api/run-orchestration`） |
| `get_available_tools` | 当前可用工具名列表 |
| `get_available_rules` | 当前可用规则名列表 |

## 规则

`rules/role-studio.md`（带 YAML frontmatter）指导 Agent 何时使用角色工坊、
角色数据结构、编排约定。
