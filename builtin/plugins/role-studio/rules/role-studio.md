---
name: role-studio
description: 当用户需要定义/管理 Agent 角色（system_prompt、可用工具白黑名单、可加载规则白黑名单）、从角色创建 Agent、或把多个角色编排成可视化工作流时触发。凡用户言及「角色」「角色工坊」「role-studio」「角色档案」「从角色创建 Agent」「角色编排工作流」时触发。不触发：仅讨论单个 Agent 的临时提示词；仅使用 pipeline_runner 手工写编排文件（无角色概念）。
license: MIT
---
# 角色工坊（role-studio）规则
## 规则简介
角色工坊是 Jarvis 的内置插件（`builtin/plugins/role-studio/`），用于：
- **定义角色**（Role Profile）：自定义 `system_prompt`、可用工具（白/黑名单）、
  可加载规则（白/黑名单）；
- **从角色创建 Agent**：jvs / jca 通过 `--role <id>` 在初始化后应用角色；
- **可视化编排角色**：把多个角色编排成 DAG 工作流，导出编排文件并交给
  `pipeline_runner` 运行（复用网关 `/api/run-orchestration` 与事件总线）。
角色数据通过 `plugin_context` 持久化在插件命名空间 `role-studio` 下
（key 为 `role:<id>`），工作流数据 key 为 `workflow:<id>`。
内置默认角色 `default`（`builtin: true`）始终存在且不可删除，等价于默认 Agent 配置。
## 角色数据结构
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
语义：
- `tools.allow` 非空时只保留这些工具（交集），`tools.deny` 从中剔除；
  必选工具 `execute_script` 始终保留。
- `rules.allow` 非空时只加载这些规则，`rules.deny` 从中剔除。
- `system_prompt` 非空时覆盖 Agent 默认 system_prompt。
## 适用场景与分工
| 能力 | 解决什么问题 | 与人交互方式 |
|---|---|---|
| `role-studio` 角色 | 复用同一套提示词/工具/规则配置 | 管理页「角色工坊」Tab 可视化编辑 |
| `jvs --role <id>` / `jca --role <id>` | 从角色直接拉起 Agent | 命令行 / 从角色创建 Agent 按钮 |
| `pipeline_runner` | 多阶段流水线 DAG | 进度推前端可视化，门禁停住等人放行 |
- **用角色工坊当**：同一类任务反复用同一套 system_prompt + 工具/规则约束；
  需要把多个角色按依赖编排成流水线。
- **不要用角色工坊当**：一次性临时提示词（直接写在任务里即可）；单个 Agent
  的普通对话。
## 你必须遵守的原则
- **必须**：角色 id 仅允许字母数字及 `_ . -`（`^[A-Za-z0-9][A-Za-z0-9_.-]*$`）。
- **必须**：编排工作流时，阶段（stage）名唯一、依赖的阶段必须存在、`output`
  产物路径唯一（与 `pipeline_runner._build_dag` 校验一致）。
- **必须**：运行工作流优先走网关 `POST /api/run-orchestration`（立即返回、
  事件驱动可视化），不要在前端同步阻塞等待 `run_workflow`。
- **必须**：运行工作流时编排内容随请求内联传递（`orchestration_content`，
  由 `export_workflow` 返回的 `content` 提供），目标节点无需本地存在编排文件；
  `node_id` 指定执行节点（默认 `master`），工作流数据仍保存在 master 的
  `plugin_context`。
- **禁止**：在角色里把 `execute_script` 放进 `tools.deny`（必选工具始终保留，
  写了也不会生效）。
- **禁止**：在编排文件（flow 存在时）给 agent 定义 `node_id` / `proxy_node`
  （`pipeline_runner` 会拒绝）。
## 你必须执行的操作
### 1. 管理角色（管理页「角色工坊」Tab）
- 角色列表 → 新建/编辑：填 `id`、`name`、`description`、`system_prompt`，
  工具白名单/黑名单、规则白名单/黑名单均以勾选网格选择，每个列表上方有快速
  过滤框（按名称子串过滤）。
- 保存后数据写入 `plugin_context`（`<data_dir>/plugin_context/role-studio/data.json`）。
### 2. 从角色创建 Agent
- 管理页角色行点「创建 Agent」：复用宿主统一「创建 Agent」弹窗，自动预填角色
  （名称默认取角色名，可在弹窗内改 agent 类型、工作目录、目标节点、初始任务）；
  创建成功后自动切换到新 Agent。宿主钩子不可用时回退到插件自建表单。
- 新 Agent 的 `owner_id` 取当前登录用户（经 `user_info` 透传），创建者拥有权限管理
  与无损重生能力。
- 等价命令行：`jvs --role reviewer` / `jca --role reviewer`。
- 角色在 Agent 初始化完成后应用：覆盖 system_prompt → 裁剪工具 → 裁剪规则。
### 3. 编排工作流
- 管理页「工作流编排」Tab → 新建工作流（`id`、`name`、`spec`、`working_dir`、
  `default_on_error`）→ 逐条添加阶段（阶段名、角色、依赖阶段、任务、输出产物）。
- 「保存工作流」写入 `plugin_context`；「导出」生成编排 YAML 到
  `<data_dir>/role_studio_workflows/<id>.yaml`；「运行」前可在行内下拉选择
  目标节点（默认 `master`），运行调用 `POST /api/run-orchestration` 并内联
  编排内容（`orchestration_content`）启动流水线。
- 工作流转编排结构：每个阶段生成 agent `<stage>__<role>`（带 `role: <role_id>`），
  flow 项带 `stage/agent/depends_on/output`，由 `pipeline_runner` 解析为 DAG。
## 实践指导
- 角色是「可复用的 Agent 配置模板」：把稳定的约束（角色定位、可用工具边界、
  必读规则）沉淀成角色，任务本身写在 `task` 里。
- 编排工作流时，阶段划分按产物依赖来：上游阶段用 `output` 声明产物路径，
  下游阶段用 `depends_on` 声明依赖，`pipeline_runner` 会按 DAG 调度。
- 需要人工审批的阶段可在导出的编排文件里给 flow 项加 `gate: true`
  （可视化面板暂不暴露该字段，可导出后手工编辑 YAML）。
