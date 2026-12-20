// 角色工坊（role-studio）活动栏侧边栏视图组件（sidebar_views 扩展点）。
//
// 约定：纯浏览器 ES module，用 window.Vue 渲染，导出 default 组件，不要 import 'vue'。
// 宿主（WorkspaceSidebarContent.vue）传入的 props：
//   userInfo / nodes / gatewayUrl / fetchWithAuth / getHttpProtocol / showToast
// 普通登录用户即可打开（活动栏图标不做 admin 权限限制）。
//
// 功能：
//   1. 角色管理：角色列表 + 新建/编辑表单（system_prompt、工具白/黑名单、规则白/黑名单）
//   2. 从角色创建 Agent：复用宿主统一的「创建 Agent」弹窗（window.__jarvisOpenCreateAgentModal，
//      预填 role/roleName），创建成功后切换到新 Agent（window.__jarvisSwitchToAgentByName）；
//      宿主钩子不可用时回退到插件 function-call -> create_agent_from_role。
//   3. 可视化工作流编排：阶段（stage + 角色 + 依赖 + 任务 + 输出）+ 保存/导出/运行
//
// 后端调用统一走插件私有功能代理端点：
//   POST /api/plugins/{node_id}/function-call  body: {plugin, function, arguments}
// 返回 {success, result: {success, data|error}}，这里统一解包为 data 或抛错。
const PLUGIN_NAME = "role-studio";

// 侧边栏样式：插件 JS 经 Blob URL import 加载，无法引用相对路径 CSS，
// 这里用 <style> 标签注入到 document.head（按 id 去重，重复加载组件不会重复注入）。
// 颜色优先取宿主主题变量（--color-*），带 fallback，深色/浅色主题都能看。
const STYLE_ELEMENT_ID = "role-studio-sidebar-style";
const SIDEBAR_CSS = `
.role-studio-tab {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px 12px 16px;
  min-width: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--color-text-primary, #d6e4f0);
  box-sizing: border-box;
}
.role-studio-tab *,
.role-studio-tab *::before,
.role-studio-tab *::after {
  box-sizing: border-box;
}
.role-studio-tab .rs-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
}
.role-studio-tab .rs-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.role-studio-tab .rs-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 5px 10px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: var(--tile-radius-xs, 6px);
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  color: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
  line-height: 1.4;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}
.role-studio-tab .rs-btn:hover:not(:disabled) {
  background: var(--color-bg-hover, rgba(32, 200, 255, 0.08));
  border-color: var(--color-border-active, #20c8ff);
  color: var(--color-accent, #20c8ff);
}
.role-studio-tab .rs-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.role-studio-tab .rs-btn.active {
  background: var(--color-accent-subtle, rgba(32, 200, 255, 0.08));
  border-color: var(--color-accent, #20c8ff);
  color: var(--color-accent, #20c8ff);
  font-weight: 600;
}
.role-studio-tab .rs-btn.primary {
  border-color: var(--color-accent, #20c8ff);
  color: var(--color-accent, #20c8ff);
  background: var(--color-accent-subtle, rgba(32, 200, 255, 0.08));
}
.role-studio-tab .rs-btn.primary:hover:not(:disabled) {
  background: color-mix(in srgb, var(--color-accent, #20c8ff) 18%, transparent);
}
.role-studio-tab .rs-btn.sm {
  padding: 2px 7px;
  font-size: 11px;
  border-radius: 4px;
}
.role-studio-tab .rs-btn.danger {
  color: var(--color-error, #ff3c48);
  border-color: color-mix(in srgb, var(--color-error, #ff3c48) 35%, transparent);
}
.role-studio-tab .rs-btn.danger:hover:not(:disabled) {
  background: color-mix(in srgb, var(--color-error, #ff3c48) 12%, transparent);
  border-color: var(--color-error, #ff3c48);
  color: var(--color-error, #ff3c48);
}
.role-studio-tab .rs-btn.icon {
  width: 24px;
  height: 22px;
  padding: 0;
  font-size: 13px;
  line-height: 1;
}
.role-studio-tab .rs-btn.icon svg {
  width: 13px;
  height: 13px;
  display: block;
}
.role-studio-tab .rs-hint {
  font-size: 11px;
  color: var(--color-text-secondary, #8ba3b8);
}
.role-studio-tab .rs-table-wrap {
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: var(--tile-radius-xs, 6px);
  background: var(--color-bg-secondary, rgba(11, 20, 36, 0.78));
}
.role-studio-tab .rs-table {
  width: 100%;
  border-collapse: collapse;
  table-layout: auto;
  font-size: 12px;
}
.role-studio-tab .rs-table tr {
  border-bottom: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
}
.role-studio-tab .rs-table tr:last-child {
  border-bottom: none;
}
.role-studio-tab .rs-table th {
  padding: 6px 8px;
  text-align: left;
  font-weight: 600;
  font-size: 11px;
  color: var(--color-text-secondary, #8ba3b8);
  white-space: nowrap;
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  border-bottom: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
}
.role-studio-tab .rs-table td {
  padding: 6px 8px;
  vertical-align: top;
  color: var(--color-text-primary, #d6e4f0);
  word-break: break-word;
}
.role-studio-tab .rs-table tbody tr:hover td {
  background: var(--color-bg-hover, rgba(32, 200, 255, 0.08));
}
.role-studio-tab .rs-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.role-studio-tab .rs-run-node {
  padding: 2px 4px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
  color: var(--color-text-primary, #d6e4f0);
  font-size: 11px;
  font-family: inherit;
  max-width: 110px;
  outline: none;
}
.role-studio-tab .rs-run-node:focus {
  border-color: var(--color-border-active, #20c8ff);
}
.role-studio-tab .rs-empty {
  padding: 14px 8px;
  text-align: center;
  color: var(--color-text-secondary, #8ba3b8);
  font-size: 12px;
}
.role-studio-tab .rs-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 12px;
  padding: 10px 12px 12px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: var(--tile-radius-sm, 8px);
  background: var(--color-bg-secondary, rgba(11, 20, 36, 0.78));
}
.role-studio-tab .rs-panel-title {
  padding-bottom: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-accent, #20c8ff);
  border-bottom: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  word-break: break-word;
}
.role-studio-tab .rs-form-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.role-studio-tab .rs-form-row > label {
  font-size: 11px;
  color: var(--color-text-secondary, #8ba3b8);
}
.role-studio-tab .rs-form-row > input,
.role-studio-tab .rs-form-row > select,
.role-studio-tab .rs-form-row > textarea,
.role-studio-tab .rs-filter-block > input {
  width: 100%;
  min-width: 0;
  padding: 5px 8px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
  color: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
  font-family: inherit;
  line-height: 1.5;
  outline: none;
  transition: border-color 0.15s;
}
.role-studio-tab .rs-form-row > input:focus,
.role-studio-tab .rs-form-row > select:focus,
.role-studio-tab .rs-form-row > textarea:focus,
.role-studio-tab .rs-filter-block > input:focus {
  border-color: var(--color-border-active, #20c8ff);
}
.role-studio-tab .rs-form-row > input:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.role-studio-tab .rs-form-row > textarea {
  resize: vertical;
  min-height: 60px;
}
.role-studio-tab .rs-filter-block {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.role-studio-tab .rs-filter-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-secondary, #8ba3b8);
  line-height: 1.4;
}
.role-studio-tab .rs-quick-filter {
  width: 100%;
  min-width: 0;
  padding: 4px 8px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
  color: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
  font-family: inherit;
  line-height: 1.5;
  outline: none;
  transition: border-color 0.15s;
}
.role-studio-tab .rs-quick-filter:focus {
  border-color: var(--color-border-active, #20c8ff);
}
.role-studio-tab .rs-check-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 4px 8px;
  max-height: 160px;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
}
.role-studio-tab .rs-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  font-size: 12px;
  color: var(--color-text-primary, #d6e4f0);
  cursor: pointer;
}
.role-studio-tab .rs-check input[type="checkbox"] {
  flex-shrink: 0;
  width: 13px;
  height: 13px;
  margin: 0;
  accent-color: var(--color-accent, #20c8ff);
  cursor: pointer;
}
.role-studio-tab .rs-check span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.role-studio-tab .rs-dag-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.role-studio-tab .rs-stage-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 10px;
  padding: 8px 10px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: var(--tile-radius-xs, 6px);
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
}
.role-studio-tab .rs-stage-form-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
}
.role-studio-tab .rs-stage-form-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-accent, #20c8ff);
}
.role-studio-tab .rs-stage-advanced {
  border: 1px dashed var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: var(--tile-radius-xs, 6px);
  padding: 6px 8px;
}
.role-studio-tab .rs-stage-advanced-title {
  cursor: pointer;
  font-size: 11px;
  color: var(--color-text-secondary, #8ba3b8);
}
.role-studio-tab .rs-stage-advanced[open] > .rs-stage-advanced-title {
  margin-bottom: 6px;
}
.role-studio-tab .rs-stage-form .rs-form-row {
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}
.role-studio-tab .rs-stage-form .rs-form-row > label {
  flex: 0 0 auto;
  min-width: 60px;
}
.role-studio-tab .rs-stage-form .rs-form-row > input,
.role-studio-tab .rs-stage-form .rs-form-row > select,
.role-studio-tab .rs-stage-form .rs-form-row > textarea {
  flex: 1 1 140px;
  width: auto;
}
.role-studio-tab .rs-when-builder {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px 8px;
  border: 1px dashed var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: var(--tile-radius-xs, 6px);
}
.role-studio-tab .rs-when-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.role-studio-tab .rs-when-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-accent, #20c8ff);
}
.role-studio-tab .rs-when-joiner {
  padding: 3px 6px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
  color: var(--color-text-primary, #d6e4f0);
  font-size: 11px;
}
.role-studio-tab .rs-when-clause {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.role-studio-tab .rs-when-clause > input {
  padding: 4px 6px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
  color: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
  min-width: 0;
  outline: none;
}
.role-studio-tab .rs-when-ref { flex: 2 1 140px; }
.role-studio-tab .rs-when-op { flex: 0 0 auto; }
.role-studio-tab .rs-when-val { flex: 1 1 90px; }
.role-studio-tab .rs-when-clause > select {
  padding: 4px 6px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
  color: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
}
.role-studio-tab .rs-when-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.role-studio-tab .rs-dag-wrap {
  width: 100%;
  overflow: auto;
  border: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: var(--tile-radius-xs, 6px);
  background: var(--color-bg-secondary, rgba(11, 20, 36, 0.78));
  padding: 4px;
}
.role-studio-tab .rs-dag-empty {
  padding: 10px;
}
.role-studio-tab .rs-dag {
  display: block;
  min-width: 100%;
}
.role-studio-tab .rs-dag-edge {
  fill: none;
  stroke: var(--color-border, rgba(120, 150, 190, 0.55));
  stroke-width: 1.6;
}
.role-studio-tab .rs-dag-node {
  cursor: pointer;
}
.role-studio-tab .rs-dag-node-bg {
  fill: var(--color-bg-tertiary, rgba(22, 32, 48, 0.95));
  stroke: var(--color-border, rgba(90, 120, 160, 0.45));
  stroke-width: 1.2;
  transition: stroke 0.15s, stroke-width 0.15s;
}
.role-studio-tab .rs-dag-node:hover .rs-dag-node-bg {
  stroke: var(--color-border-active, #20c8ff);
}
.role-studio-tab .rs-dag-node.is-drag-over .rs-dag-node-bg {
  stroke: #37d67a;
  stroke-width: 2;
}
.role-studio-tab .rs-dag-node {
  touch-action: none;
}
.role-studio-tab .rs-dag.is-connecting {
  cursor: crosshair;
}
.role-studio-tab .rs-dag-edge-temp {
  stroke: var(--color-accent, #20c8ff);
  stroke-dasharray: 4 3;
  pointer-events: none;
}
.role-studio-tab .rs-dag-node.is-selected .rs-dag-node-bg {
  stroke: var(--color-accent, #20c8ff);
  stroke-width: 2;
}
.role-studio-tab .rs-dag-node-accent {
  fill: var(--color-accent, #5a6b80);
}
.role-studio-tab .rs-dag-node-stage {
  fill: var(--color-text-primary, #eaf2ff);
  font-size: 12px;
  font-weight: 600;
}
.role-studio-tab .rs-dag-node-role {
  fill: var(--color-text-secondary, #8b9cb3);
  font-size: 10px;
}
.role-studio-tab .rs-dag-node-loop {
  fill: #b98cff;
  font-size: 12px;
}
.role-studio-tab .rs-dag-node-del {
  cursor: pointer;
}
.role-studio-tab .rs-dag-node-del circle {
  fill: var(--color-bg-secondary, rgba(11, 20, 36, 0.78));
  stroke: var(--color-border, rgba(90, 120, 160, 0.45));
  stroke-width: 1;
}
.role-studio-tab .rs-dag-node-del text {
  fill: var(--color-text-secondary, #8b9cb3);
  font-size: 11px;
}
.role-studio-tab .rs-dag-node-del:hover circle {
  stroke: var(--color-error, #ff3c48);
}
.role-studio-tab .rs-dag-node-del:hover text {
  fill: var(--color-error, #ff3c48);
}
.role-studio-tab .rs-panel > .rs-actions {
  padding-top: 4px;
  justify-content: flex-end;
}
.role-studio-tab .rs-loop-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}
.role-studio-tab .rs-loop-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border: 1px dashed var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: var(--tile-radius-xs, 6px);
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
}
.role-studio-tab .rs-loop-card-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.role-studio-tab .rs-loop-card-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-accent, #20c8ff);
}
.role-studio-tab .rs-loop-card-meta {
  font-size: 11px;
  color: var(--color-text-secondary, #8ba3b8);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.role-studio-tab .rs-loop-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: var(--tile-radius-xs, 6px);
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
}
.role-studio-tab .rs-loop-form .rs-form-row {
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}
.role-studio-tab .rs-loop-form .rs-form-row > label {
  flex: 0 0 auto;
  min-width: 60px;
}
.role-studio-tab .rs-loop-form .rs-form-row > input,
.role-studio-tab .rs-loop-form .rs-form-row > select {
  flex: 1 1 140px;
  width: auto;
}
`;
function ensureSidebarStyle() {
  try {
    if (typeof document === "undefined") return;
    if (document.getElementById(STYLE_ELEMENT_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ELEMENT_ID;
    style.textContent = SIDEBAR_CSS;
    (document.head || document.documentElement).appendChild(style);
  } catch (e) {
    /* ignore */
  }
}
ensureSidebarStyle();

// 把 gatewayUrl（完整 URL 或 host:port）解析为 {host, port}
function parseGatewayAddress(raw) {
  const text = String(raw || "127.0.0.1:8000").trim();
  if (text.includes("://")) {
    try {
      const url = new URL(text);
      const isTls = url.protocol === "https:" || url.protocol === "wss:";
      return {
        host: url.hostname || "127.0.0.1",
        port: url.port || (isTls ? "443" : "80"),
      };
    } catch (e) {
      return { host: "127.0.0.1", port: "8000" };
    }
  }
  const parts = text.split(":");
  return { host: parts[0] || "127.0.0.1", port: parts[1] || "8000" };
}

// 空过滤器
function emptyFilter() {
  return { allow: [], deny: [] };
}

// 新建角色表单的默认值
function emptyRole() {
  return {
    id: "",
    name: "",
    description: "",
    system_prompt: "",
    tools: emptyFilter(),
    rules: emptyFilter(),
  };
}

// 新建工作流表单的默认值
function emptyWorkflow() {
  return {
    id: "",
    name: "",
    description: "",
    spec: "",
    working_dir: ".",
    default_on_error: "abort",
    stages: [],
    loops: [],
  };
}
// 新建循环表单的默认值
function emptyLoop() {
  return {
    loop: "",
    body: [],
    until: "",
    max_iterations: 5,
  };
}

// 新建阶段表单的默认值
function emptyStage() {
  return {
    stage: "",
    role: "",
    task: "",
    depends_on: [],
    output: "",
    when: "",
  };
}
// 工作流 DAG 布局（内联简化版，逻辑同宿主 dagLayout.js）。
// 插件 JS 经 Blob URL 加载，无法 import 宿主相对路径模块，故内联。
const RS_DAG_LAYOUT = {
  NODE_W: 170,
  NODE_H: 56,
  GAP_X: 70,
  GAP_Y: 24,
  PAD_X: 20,
  PAD_Y: 20,
};
function rsComputeLevels(stages) {
  const list = (stages || []).filter((s) => s && s.stage);
  const byStage = new Map(list.map((s) => [String(s.stage), s]));
  const cache = new Map();
  function levelOf(stage, visiting) {
    if (cache.has(stage)) return cache.get(stage);
    if (visiting.has(stage)) return 0; // 环防御
    const node = byStage.get(stage);
    if (!node) return 0;
    visiting.add(stage);
    let maxDep = -1;
    for (const d of node.depends_on || []) {
      const key = String(d);
      if (!byStage.has(key)) continue;
      maxDep = Math.max(maxDep, levelOf(key, visiting));
    }
    visiting.delete(stage);
    const level = maxDep < 0 ? 0 : maxDep + 1;
    cache.set(stage, level);
    return level;
  }
  const levels = new Map();
  for (const s of list) levels.set(String(s.stage), levelOf(String(s.stage), new Set()));
  return levels;
}
function rsLayoutDag(stages) {
  const list = (stages || []).filter((s) => s && s.stage);
  const levels = rsComputeLevels(list);
  const columns = new Map();
  for (const s of list) {
    const lv = levels.get(String(s.stage)) || 0;
    if (!columns.has(lv)) columns.set(lv, []);
    columns.get(lv).push(String(s.stage));
  }
  const maxLevel = columns.size ? Math.max(...columns.keys()) : 0;
  const maxRows = columns.size ? Math.max(...[...columns.values()].map((c) => c.length)) : 0;
  const positions = {};
  for (const [lv, names] of columns.entries()) {
    const colH = names.length * RS_DAG_LAYOUT.NODE_H + (names.length - 1) * RS_DAG_LAYOUT.GAP_Y;
    const totalH = maxRows * RS_DAG_LAYOUT.NODE_H + Math.max(maxRows - 1, 0) * RS_DAG_LAYOUT.GAP_Y;
    const startY = RS_DAG_LAYOUT.PAD_Y + (totalH - colH) / 2;
    names.forEach((name, i) => {
      positions[name] = {
        x: RS_DAG_LAYOUT.PAD_X + lv * (RS_DAG_LAYOUT.NODE_W + RS_DAG_LAYOUT.GAP_X),
        y: startY + i * (RS_DAG_LAYOUT.NODE_H + RS_DAG_LAYOUT.GAP_Y),
        level: lv,
      };
    });
  }
  const edges = [];
  for (const s of list) {
    for (const d of s.depends_on || []) {
      const key = String(d);
      if (positions[key] && positions[String(s.stage)]) {
        edges.push({ from: key, to: String(s.stage) });
      }
    }
  }
  const width =
    RS_DAG_LAYOUT.PAD_X * 2 +
    (maxLevel + 1) * RS_DAG_LAYOUT.NODE_W +
    maxLevel * RS_DAG_LAYOUT.GAP_X;
  const height =
    RS_DAG_LAYOUT.PAD_Y * 2 +
    Math.max(maxRows, 1) * RS_DAG_LAYOUT.NODE_H +
    Math.max(maxRows - 1, 0) * RS_DAG_LAYOUT.GAP_Y;
  return { width, height, positions, edges, levels };
}
function rsEdgePath(fromPos, toPos) {
  const x1 = fromPos.x + RS_DAG_LAYOUT.NODE_W;
  const y1 = fromPos.y + RS_DAG_LAYOUT.NODE_H / 2;
  const x2 = toPos.x;
  const y2 = toPos.y + RS_DAG_LAYOUT.NODE_H / 2;
  const dx = Math.max((x2 - x1) / 2, 20);
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

// 条件表达式（when）可视化构建器用的内联工具。
// 插件 JS 经 Blob URL 加载，不能 import 宿主模块，故这里内联最小实现。
const RS_WHEN_OPS = ["==", "!=", ">=", "<=", ">", "<"];
const RS_WHEN_LITERAL_OPS = ["==", "!=", ">=", "<=", ">", "<", "contains"];
// 把任意值格式化为表达式字面量：数字/布尔原样，其它加单引号（内部单引号转义）
function rsWhenLiteral(value) {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value === "boolean") return value ? "true" : "false";
  const text = String(value == null ? "" : value).trim();
  if (text === "true" || text === "false") return text;
  if (/^-?\d+(\.\d+)?$/.test(text)) return text;
  return "'" + text.replace(/'/g, "\\'") + "'";
}
// 把字面量文本还原为可编辑文本（去引号）
function rsWhenUnquote(text) {
  let t = String(text == null ? "" : text).trim();
  if (t.length >= 2 && ((t[0] === "'" && t[t.length - 1] === "'") || (t[0] === '"' && t[t.length - 1] === '"'))) {
    t = t.slice(1, -1).replace(/\\(['"])/g, "$1");
  }
  return t;
}
// 解析单个条件子句（如 "verify.pass_rate >= 0.9"）为可视化数据
function rsParseClause(text) {
  const raw = String(text || "").trim();
  const clause = { raw, ref: "", field: "", op: "==", value: "" };
  if (!raw) return clause;
  const contains = /^contains\(\s*([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\s*,\s*(.+?)\s*\)$/.exec(raw);
  if (contains) {
    clause.ref = contains[1];
    clause.op = "contains";
    clause.value = rsWhenUnquote(contains[2]);
    return clause;
  }
  for (const op of RS_WHEN_OPS) {
    const idx = raw.indexOf(op);
    if (idx > 0) {
      const left = raw.slice(0, idx).trim();
      const right = raw.slice(idx + op.length).trim();
      if (/^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$/.test(left)) {
        clause.ref = left;
        clause.op = op;
        clause.value = rsWhenUnquote(right);
        return clause;
      }
    }
  }
  // 不是标准子句（如 !a.b、嵌套括号等）→ 原样保留，由用户编辑
  return clause;
}
// 把可视化数据拼回单个条件子句
function rsBuildClause(clause) {
  const ref = String((clause && clause.ref) || "").trim();
  if (!ref) return "";
  const op = (clause && clause.op) || "==";
  const value = (clause && clause.value) || "";
  if (op === "contains") return `contains(${ref}, ${rsWhenLiteral(value)})`;
  return `${ref} ${op} ${rsWhenLiteral(value)}`;
}
// 把 when 表达式拆为顶层子句（按 && 或 || 分割，忽略引号/括号内）
function rsSplitClauses(expr) {
  const text = String(expr || "").trim();
  if (!text) return [];
  const parts = [];
  let depth = 0;
  let quote = "";
  let cur = "";
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (quote) {
      cur += ch;
      if (ch === quote) quote = "";
      i += 1;
      continue;
    }
    if (ch === "'" || ch === '"') {
      quote = ch;
      cur += ch;
      i += 1;
      continue;
    }
    if (ch === "(") {
      depth += 1;
      cur += ch;
      i += 1;
      continue;
    }
    if (ch === ")") {
      depth -= 1;
      cur += ch;
      i += 1;
      continue;
    }
    if (depth === 0 && (text.startsWith("&&", i) || text.startsWith("||", i))) {
      parts.push(cur.trim());
      cur = "";
      i += 2;
      continue;
    }
    cur += ch;
    i += 1;
  }
  parts.push(cur.trim());
  return parts.filter(Boolean);
}
// 把逗号分隔/数组文本规整为去重字符串数组
function toList(value) {
  if (Array.isArray(value)) {
    return value.map((v) => String(v || "").trim()).filter(Boolean);
  }
  return String(value || "")
    .split(/[,，\n]/)
    .map((v) => v.trim())
    .filter(Boolean);
}

const { ref, reactive, computed, onMounted, watch } = window.Vue;

export default {
  name: "RoleStudioSidebarView",
  props: {
    userInfo: { type: Object, default: null },
    nodes: { type: Array, default: () => [] },
    gatewayUrl: { type: String, default: "127.0.0.1:8000" },
    fetchWithAuth: { type: Function, required: true },
    getHttpProtocol: { type: Function, default: () => "http" },
    showToast: { type: Function, default: () => {} },
  },
  setup(props) {
    // ---------------- 通用：地址与请求 ----------------
    const gatewayAddress = computed(() => parseGatewayAddress(props.gatewayUrl));
    const protocol = computed(() => {
      try {
        return typeof props.getHttpProtocol === "function"
          ? props.getHttpProtocol()
          : "http";
      } catch (e) {
        return "http";
      }
    });
    const nodeOptions = computed(() => {
      const list = Array.isArray(props.nodes) ? props.nodes : [];
      const ids = list
        .map((n) => (typeof n === "string" ? n : n && (n.node_id || n.id)))
        .filter(Boolean);
      if (!ids.includes("master")) ids.unshift("master");
      return ids;
    });

    function toast(message, type = "success") {
      try {
        if (typeof props.showToast === "function") props.showToast(message, type);
      } catch (e) {
        /* ignore */
      }
    }

    // 调用插件私有功能：POST /api/plugins/{node_id}/function-call
    async function callPluginFunction(fnName, args = {}, nodeId = "master") {
      const { host, port } = gatewayAddress.value;
      const nid = String(nodeId || "master").trim() || "master";
      const url = `${protocol.value}://${host}:${port}/api/plugins/${encodeURIComponent(nid)}/function-call`;
      const resp = await props.fetchWithAuth(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          plugin: PLUGIN_NAME,
          function: fnName,
          arguments: args,
        }),
      });
      let payload = null;
      try {
        payload = await resp.json();
      } catch (e) {
        payload = null;
      }
      if (!resp.ok || !payload || !payload.success) {
        const err = (payload && payload.error) || {};
        throw new Error(err.message || err.code || `调用 ${fnName} 失败`);
      }
      // 网关返回 {success, result: <插件函数返回值>}
      const inner = payload.result || payload.data || {};
      if (inner && inner.success === false) {
        throw new Error(inner.error || inner.message || `${fnName} 执行失败`);
      }
      return inner && inner.data !== undefined ? inner.data : inner;
    }

    // ---------------- 状态 ----------------
    const activeSection = ref("roles"); // roles | workflows
    const loading = ref(false);

    // 角色
    const roles = ref([]);
    const availableTools = ref([]);
    const availableRules = ref([]);
    const editingRole = ref(null); // 表单对象（null 表示不显示表单）
    const isNewRole = ref(false);
    // 工具/规则白黑名单候选的快速过滤关键词
    const toolAllowFilter = ref("");
    const toolDenyFilter = ref("");
    const ruleAllowFilter = ref("");
    const ruleDenyFilter = ref("");

    // 从角色创建 Agent：优先复用宿主统一弹窗（__jarvisOpenCreateAgentModal），
    // 宿主钩子不可用时回退到插件自建表单（createAgentRole 非 null 时显示）。
    const createAgentRole = ref(null);
    const createAgentForm = reactive({
      working_dir: ".",
      agent_type: "agent",
      name: "",
      task: "",
      node_id: "master",
      quick_mode: false,
      no_interaction_mode: false,
    });

    // 工作流
    const workflows = ref([]);
    const editingWorkflow = ref(null);
    const isNewWorkflow = ref(false);
    const stageDraft = reactive(emptyStage());
    // 运行时循环（loop）：body 子图整段重跑直到 until 满足或达 max_iterations。
    // 循环定义存 wf.loops，导出编排时转成 pipeline_runner 的 loop 项。
    const loopDraft = reactive(emptyLoop());
    const editingLoop = ref(null); // 正在编辑的 loop 名（null 表示新增）
    const showLoopForm = ref(false);
    function openLoopForm() {
      editingLoop.value = null;
      Object.assign(loopDraft, emptyLoop());
      showLoopForm.value = true;
    }
    function closeLoopForm() {
      editingLoop.value = null;
      showLoopForm.value = false;
      Object.assign(loopDraft, emptyLoop());
    }
    function selectLoop(name) {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const lp = (wf.loops || []).find((l) => String(l.loop) === String(name));
      if (!lp) return;
      editingLoop.value = String(lp.loop);
      showLoopForm.value = true;
      Object.assign(loopDraft, {
        loop: String(lp.loop),
        body: (lp.body || []).slice(),
        until: lp.until || "",
        max_iterations: Number(lp.max_iterations) || 5,
      });
    }
    function toggleLoopBody(name) {
      const list = (loopDraft.body || []).slice();
      const idx = list.indexOf(name);
      if (idx >= 0) list.splice(idx, 1);
      else list.push(name);
      loopDraft.body = list;
    }
    function saveLoopDraft() {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const name = String(loopDraft.loop || "").trim();
      if (!name) {
        toast("循环名不能为空", "error");
        return;
      }
      const editing = editingLoop.value;
      const loops = wf.loops || [];
      if (loops.some((l) => String(l.loop) === name && String(l.loop) !== String(editing))) {
        toast(`循环名已存在: ${name}`, "error");
        return;
      }
      const stageNames = (wf.stages || []).map((s) => String(s.stage));
      if (stageNames.includes(name)) {
        toast(`循环名与阶段名冲突: ${name}`, "error");
        return;
      }
      const body = (loopDraft.body || []).map(String).filter(Boolean);
      if (!body.length) {
        toast("循环体至少选择一个阶段", "error");
        return;
      }
      const missing = body.filter((b) => !stageNames.includes(b));
      if (missing.length) {
        toast(`循环体阶段不存在: ${missing.join(", ")}`, "error");
        return;
      }
      // 同一阶段只能属于一个循环
      const conflict = loops.find(
        (l) =>
          String(l.loop) !== String(editing) &&
          (l.body || []).some((b) => body.includes(String(b)))
      );
      if (conflict) {
        toast(`阶段已属于循环 ${conflict.loop}，同一阶段只能属于一个循环`, "error");
        return;
      }
      const until = String(loopDraft.until || "").trim();
      if (!until) {
        toast("请填写 until 退出条件", "error");
        return;
      }
      const maxIter = parseInt(loopDraft.max_iterations, 10);
      if (!Number.isFinite(maxIter) || maxIter < 1) {
        toast("最大迭代轮数须为正整数", "error");
        return;
      }
      // body 内阶段不得依赖 body 外阶段（整段重跑语义不清）
      const bodySet = new Set(body);
      for (const st of wf.stages || []) {
        if (!bodySet.has(String(st.stage))) continue;
        for (const d of st.depends_on || []) {
          if (!bodySet.has(String(d))) {
            toast(`循环体阶段 ${st.stage} 依赖了循环外的阶段 ${d}，请把该依赖移入循环或移除`, "error");
            return;
          }
        }
      }
      const payload = { loop: name, body, until, max_iterations: maxIter };
      if (editing) {
        const idx = loops.findIndex((l) => String(l.loop) === String(editing));
        if (idx >= 0) {
          loops.splice(idx, 1, payload);
          wf.loops = loops;
          editingLoop.value = name;
          Object.assign(loopDraft, payload);
          toast(`循环已更新: ${name}`, "success");
          return;
        }
      }
      loops.push(payload);
      wf.loops = loops;
      closeLoopForm();
      toast(`循环已添加: ${name}`, "success");
    }
    function removeLoop(index) {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const removed = (wf.loops || [])[index];
      wf.loops.splice(index, 1);
      if (removed && String(editingLoop.value) === String(removed.loop)) closeLoopForm();
    }
    // 条件（when）可视化构建器：把 when 拆成子句列表（字段/运算符/值），
    // 修改任一子句即拼回 stageDraft.when；用户也可直接手写 when 表达式。
    const whenBuilder = reactive({ clauses: [], joiner: "&&" });
    // 常用条件模板（一键填入）
    const whenTemplates = [
      { label: "上游成功 (status == completed)", value: "{stage}.status == 'completed'" },
      { label: "上游失败 (status == failed)", value: "{stage}.status == 'failed'" },
      { label: "字段为 true", value: "{stage}.ok == true" },
      { label: "字段包含文本", value: "contains({stage}.output, '关键词')" },
    ];
    function syncWhenBuilderFromText(expr) {
      const text = String(expr || "").trim();
      // 检测顶层连接符（默认 &&；若全是 || 则用 ||）
      let joiner = "&&";
      if (text && !text.includes("&&") && text.includes("||")) joiner = "||";
      whenBuilder.joiner = joiner;
      whenBuilder.clauses = rsSplitClauses(text).map((part) => rsParseClause(part));
    }
    function syncWhenTextFromBuilder() {
      const parts = whenBuilder.clauses.map((c) => rsBuildClause(c)).filter(Boolean);
      const text = parts.join(whenBuilder.joiner === "||" ? " || " : " && ");
      stageDraft.when = text;
    }
    function addWhenClause() {
      whenBuilder.clauses.push({ raw: "", ref: "", field: "", op: "==", value: "" });
    }
    function removeWhenClause(index) {
      whenBuilder.clauses.splice(index, 1);
      syncWhenTextFromBuilder();
    }
    function onWhenClauseChange() {
      syncWhenTextFromBuilder();
    }
    function onWhenJoinerChange() {
      syncWhenTextFromBuilder();
    }
    function applyWhenTemplate(tpl) {
      // 模板里的 {stage} 用第一个可选阶段（或已选依赖）替换
      const deps = toList(stageDraft.depends_on);
      const fallback = deps[0] || stageNameOptions.value[0] || "stage";
      stageDraft.when = String(tpl.value || "").replace("{stage}", fallback);
      syncWhenBuilderFromText(stageDraft.when);
    }
    function onWhenTextInput() {
      syncWhenBuilderFromText(stageDraft.when);
    }
    // 宿主 DAG 编辑器组件（window.__jarvisDagEditor 由宿主暴露；不存在时回退内联 SVG 画布）
    const hostDagEditor = typeof window !== "undefined" && typeof window.__jarvisDagEditor === "function"
      ? window.__jarvisDagEditor()
      : null;
    // 传给宿主编辑器的节点列表（stage/id 双字段兼容，sublabel 显示角色）
    const dagNodes = computed(() => {
      const wf = editingWorkflow.value;
      if (!wf) return [];
      return (wf.stages || []).map((st) => {
        const lp = loopOfStage(st.stage);
        return {
          id: String(st.stage),
          label: String(st.stage),
          sublabel: (lp ? "🔁 " + lp + " · " : "") + roleLabel(st.role),
          dependsOn: (st.depends_on || []).map(String),
        };
      });
    });
    // 宿主编辑器节点变更：回写 wf.stages（保留 role/task/output/when 等业务字段）
    function onHostDagNodes(nextNodes) {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const byId = new Map((wf.stages || []).map((st) => [String(st.stage), st]));
      const next = (nextNodes || []).map((n) => {
        const id = String(n.id != null ? n.id : n.stage);
        const deps = Array.isArray(n.dependsOn) ? n.dependsOn.map(String) : [];
        const old = byId.get(id);
        if (old) {
          old.depends_on = deps;
          return old;
        }
        return { stage: id, role: "", task: "", depends_on: deps, output: "", when: "" };
      });
      // 若阶段被删/改名，同步清理 selectedStage
      const ids = new Set(next.map((st) => String(st.stage)));
      if (selectedStage.value && !ids.has(String(selectedStage.value))) {
        resetStageDraft();
      }
      wf.stages = next;
    }
    // 宿主编辑器新增节点后：该节点是空阶段（nodeN），打开配置面板让用户补全角色/任务，
    // 并切到新增模式（selectedStage 置空，保存时按 stageDraft.stage 写入）。
    function onHostDagNodeAdd(ev) {
      const id = ev && ev.id ? String(ev.id) : "";
      if (!id) return;
      // 画布新增的节点已写入 wf.stages（空阶段），按「编辑该节点」打开面板：
      // 阶段名输入框可改，保存时按改名逻辑同步依赖引用。
      selectStage(id);
    }
    // 内联画布的新增节点：生成不重名的 nodeN，push 进 wf.stages 后同样按编辑模式打开面板
    function addStageNode() {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const used = new Set((wf.stages || []).map((s) => String(s.stage)));
      let i = 1;
      let id = "node" + i;
      while (used.has(id)) {
        i += 1;
        id = "node" + i;
      }
      wf.stages.push({ stage: id, role: "", task: "", depends_on: [], output: "", when: "" });
      selectStage(id);
    }
    function onHostDagEdgeAdd(ev) {
      if (!ev) return;
      if (ev.ok === false) {
        toast(`会形成循环依赖: ${ev.to} 已依赖 ${ev.from}`, "error");
      } else {
        toast(`已添加依赖: ${ev.from} -> ${ev.to}`, "success");
      }
    }
    // 图形化画布：当前选中的阶段（null 表示新增模式）
    const selectedStage = ref(null);
    // 新增节点面板是否展开（Dify 风格：默认只显示画布，点节点/添加节点才弹配置面板）
    const showStageForm = ref(false);
    const stageLayout = computed(() => {
      const wf = editingWorkflow.value;
      if (!wf) return { width: 0, height: 0, positions: {}, edges: [], levels: new Map() };
      return rsLayoutDag(wf.stages || []);
    });
    function stageEdgePath(edge) {
      const pos = stageLayout.value.positions;
      const from = pos[edge.from];
      const to = pos[edge.to];
      if (!from || !to) return "";
      return rsEdgePath(from, to);
    }
    const dagViewBox = computed(() => {
      const l = stageLayout.value;
      return `0 0 ${l.width || 1} ${l.height || 1}`;
    });
    function nodeTransform(stageName) {
      const pos = stageLayout.value.positions[String(stageName)];
      const x = pos ? pos.x : 0;
      const y = pos ? pos.y : 0;
      return `translate(${x}, ${y})`;
    }
    // 阶段所属循环名（未加入循环返回空串）
    function loopOfStage(stageName) {
      const wf = editingWorkflow.value;
      if (!wf) return "";
      const name = String(stageName);
      const lp = (wf.loops || []).find((l) => (l.body || []).map(String).includes(name));
      return lp ? String(lp.loop) : "";
    }
    function stageIndex(stageName) {
      const wf = editingWorkflow.value;
      if (!wf) return -1;
      return (wf.stages || []).findIndex((s) => String(s.stage) === String(stageName));
    }
    function selectStage(stageName) {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const st = (wf.stages || []).find((s) => String(s.stage) === String(stageName));
      if (!st) return;
      selectedStage.value = String(st.stage);
      showStageForm.value = true;
      Object.assign(stageDraft, {
        stage: String(st.stage),
        role: st.role || "",
        task: st.task || "",
        depends_on: (st.depends_on || []).slice(),
        output: st.output || "",
        when: st.when || "",
      });
      syncWhenBuilderFromText(stageDraft.when);
    }
    function resetStageDraft() {
      selectedStage.value = null;
      showStageForm.value = false;
      Object.assign(stageDraft, emptyStage());
      syncWhenBuilderFromText("");
    }
    // 画布拖拽连线（pointer 事件）：dragFrom 记录被拖拽的源阶段，dragPointer 为指针位置（SVG 坐标）
    const dragFrom = ref(null);
    const dragOverStage = ref("");
    const dragPointer = ref(null);
    function dagPointerToSvg(ev) {
      const el = ev && ev.currentTarget;
      const svg = el && el.tagName === "svg" ? el : el && el.ownerSVGElement;
      if (!svg) return null;
      const rect = svg.getBoundingClientRect();
      const l = stageLayout.value;
      const sx = rect.width ? (l.width || 1) / rect.width : 1;
      const sy = rect.height ? (l.height || 1) / rect.height : 1;
      return { x: (ev.clientX - rect.left) * sx, y: (ev.clientY - rect.top) * sy };
    }
    function dagStageAtPoint(pt) {
      if (!pt) return "";
      const pos = stageLayout.value.positions;
      const wf = editingWorkflow.value;
      for (const st of (wf && wf.stages) || []) {
        const p = pos[String(st.stage)];
        if (!p) continue;
        if (pt.x >= p.x && pt.x <= p.x + RS_DAG_LAYOUT.NODE_W && pt.y >= p.y && pt.y <= p.y + RS_DAG_LAYOUT.NODE_H) {
          return String(st.stage);
        }
      }
      return "";
    }
    function onNodePointerDown(stageName, ev) {
      if (ev && typeof ev.button === "number" && ev.button !== 0) return;
      // 阻止浏览器默认的文本选择/拖拽，否则拖拽中会触发 pointercancel 中断
      if (ev && ev.preventDefault) ev.preventDefault();
      dragFrom.value = String(stageName);
      dragOverStage.value = "";
      const p = dagPointerToSvg(ev);
      const pos = stageLayout.value.positions[String(stageName)];
      dragPointer.value = p || (pos ? { x: pos.x + RS_DAG_LAYOUT.NODE_W / 2, y: pos.y + RS_DAG_LAYOUT.NODE_H / 2 } : null);
      // 不用 setPointerCapture：捕获到 svg 后，拖拽中节点会被重渲染（Vue 替换 DOM），
      // Chromium 会因此触发 pointercancel 中断拖拽。改为在 window 上监听 pointermove/pointerup。
      bindDagWindowPointerListeners();
      if (typeof window !== "undefined") {
        window.addEventListener("pointermove", onNodePointerMove);
      }
    }
    function onNodePointerMove(ev) {
      if (!dragFrom.value) return;
      const p = dagPointerToSvg(ev);
      if (!p) return;
      dragPointer.value = p;
      const hit = dagStageAtPoint(p);
      dragOverStage.value = hit && hit !== dragFrom.value ? hit : "";
    }
    function onNodePointerUp(ev) {
      const from = dragFrom.value;
      if (!from) return;
      const p = dagPointerToSvg(ev) || dragPointer.value;
      const hit = dagStageAtPoint(p);
      dragFrom.value = null;
      dragOverStage.value = "";
      dragPointer.value = null;
      if (typeof window !== "undefined") {
        window.removeEventListener("pointermove", onNodePointerMove);
      }
      if (hit && hit !== from) connectStages(from, hit);
    }
    function onNodePointerCancel() {
      dragFrom.value = null;
      dragOverStage.value = "";
      dragPointer.value = null;
      if (typeof window !== "undefined") {
        window.removeEventListener("pointermove", onNodePointerMove);
      }
    }
    // 兜底：在画布外松开时 svg 收不到 pointerup，监听 window 保证状态清理（只绑一次）
    let dagWindowBound = false;
    function bindDagWindowPointerListeners() {
      if (dagWindowBound || typeof window === "undefined") return;
      dagWindowBound = true;
      window.addEventListener("pointerup", onNodePointerUp);
      window.addEventListener("pointercancel", onNodePointerCancel);
    }
    // 拖拽中的临时连线：源节点右侧中心 → 指针位置
    const tempEdgePath = computed(() => {
      if (!dragFrom.value || !dragPointer.value) return "";
      const pos = stageLayout.value.positions[String(dragFrom.value)];
      if (!pos) return "";
      return rsEdgePath({ x: pos.x + RS_DAG_LAYOUT.NODE_W, y: pos.y + RS_DAG_LAYOUT.NODE_H / 2 }, dragPointer.value);
    });
    // 在画布上拖拽：把 fromStage 拖到 toStage 上，表示 fromStage 依赖 toStage（fromStage 成为 toStage 的下游）
    function connectStages(fromStage, toStage) {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const from = String(fromStage || "");
      const to = String(toStage || "");
      if (!from || !to) return;
      if (from === to) {
        toast("阶段不能依赖自身", "error");
        return;
      }
      const source = (wf.stages || []).find((s) => String(s.stage) === from);
      if (!source) return;
      const deps = (source.depends_on || []).map(String);
      if (deps.includes(to)) {
        toast(`${from} 已依赖 ${to}`, "info");
        return;
      }
      // 防环：若 to 已（传递）依赖 from，则不能再让 from 依赖 to
      if (dependsTransitively(wf.stages, to, from)) {
        toast(`会形成循环依赖: ${to} 已依赖 ${from}`, "error");
        return;
      }
      source.depends_on = [...deps, to];
      if (selectedStage.value === from) {
        stageDraft.depends_on = [...deps, to];
      }
      toast(`已添加依赖: ${from} -> ${to}`, "success");
    }
    function dependsTransitively(stages, from, target) {
      // from 是否（直接或间接）依赖 target
      const byStage = new Map((stages || []).map((s) => [String(s.stage), s]));
      const seen = new Set();
      const stack = [String(from)];
      while (stack.length) {
        const cur = stack.pop();
        if (cur === String(target)) return true;
        if (seen.has(cur)) continue;
        seen.add(cur);
        const node = byStage.get(cur);
        if (!node) continue;
        for (const d of node.depends_on || []) stack.push(String(d));
      }
      return false;
    }

    // ---------------- 角色加载与 CRUD ----------------
    async function loadRoles() {
      loading.value = true;
      try {
        const data = await callPluginFunction("list_roles");
        roles.value = (data && data.roles) || [];
      } catch (e) {
        toast(`加载角色失败: ${e.message}`, "error");
      } finally {
        loading.value = false;
      }
    }

    async function loadAvailable() {
      try {
        const [toolsData, rulesData] = await Promise.all([
          callPluginFunction("get_available_tools"),
          callPluginFunction("get_available_rules"),
        ]);
        availableTools.value = (toolsData && toolsData.tools) || [];
        availableRules.value = (rulesData && rulesData.rules) || [];
      } catch (e) {
        toast(`加载工具/规则列表失败: ${e.message}`, "error");
      }
    }

    function resetQuickFilters() {
      toolAllowFilter.value = "";
      toolDenyFilter.value = "";
      ruleAllowFilter.value = "";
      ruleDenyFilter.value = "";
    }

    function openNewRole() {
      editingRole.value = emptyRole();
      isNewRole.value = true;
      resetQuickFilters();
    }

    function openEditRole(role) {
      const copy = JSON.parse(JSON.stringify(role || {}));
      editingRole.value = {
        id: copy.id || "",
        name: copy.name || "",
        description: copy.description || "",
        system_prompt: copy.system_prompt || "",
        tools: {
          allow: toList(copy.tools && copy.tools.allow),
          deny: toList(copy.tools && copy.tools.deny),
        },
        rules: {
          allow: toList(copy.rules && copy.rules.allow),
          deny: toList(copy.rules && copy.rules.deny),
        },
      };
      isNewRole.value = false;
      resetQuickFilters();
    }

    function closeRoleForm() {
      editingRole.value = null;
      isNewRole.value = false;
      resetQuickFilters();
    }

    async function saveRole() {
      const form = editingRole.value;
      if (!form) return;
      if (!String(form.id || "").trim()) {
        toast("角色 id 不能为空", "error");
        return;
      }
      const payload = {
        ...form,
        tools: { allow: form.tools.allow, deny: form.tools.deny },
        rules: { allow: form.rules.allow, deny: form.rules.deny },
      };
      try {
        await callPluginFunction("save_role", { role: payload });
        toast("角色已保存", "success");
        closeRoleForm();
        await loadRoles();
      } catch (e) {
        toast(`保存角色失败: ${e.message}`, "error");
      }
    }

    function isBuiltinRole(role) {
      return !!(role && (role.builtin || role.id === "default"));
    }

    async function deleteRole(role) {
      if (isBuiltinRole(role)) {
        toast("内置默认角色不可删除", "error");
        return;
      }
      const ok = await confirmAction(`确认删除角色「${role.name || role.id}」？`);
      if (!ok) return;
      try {
        await callPluginFunction("delete_role", { role_id: role.id });
        toast("角色已删除", "success");
        await loadRoles();
      } catch (e) {
        toast(`删除角色失败: ${e.message}`, "error");
      }
    }

    // 确认对话框：优先宿主 window.__jarvisConfirm，回退原生 confirm
    function confirmAction(message) {
      try {
        if (typeof window !== "undefined" && typeof window.__jarvisConfirm === "function") {
          return Promise.resolve(window.__jarvisConfirm(message));
        }
      } catch (e) {
        /* ignore */
      }
      return Promise.resolve(window.confirm(message));
    }

    // 工具/规则候选勾选：把候选名列表转成 {name, checked} 视图，勾选结果写回 allow/deny。
    // keyword 为快速过滤关键词（名称子串匹配，大小写不敏感）。
    function filterCandidates(names, filter, keyword = "", field = "allow") {
      const picked = new Set((filter && filter[field]) || []);
      const kw = String(keyword || "").trim().toLowerCase();
      return names
        .filter((name) => !kw || String(name || "").toLowerCase().includes(kw))
        .map((name) => ({ name, checked: picked.has(name) }));
    }

    function togglePick(filter, field, name, checked) {
      const picked = new Set((filter && filter[field]) || []);
      if (checked) picked.add(name);
      else picked.delete(name);
      filter[field] = Array.from(picked);
    }

    function toggleAllow(filter, name, checked) {
      togglePick(filter, "allow", name, checked);
    }

    function toggleDeny(filter, name, checked) {
      togglePick(filter, "deny", name, checked);
    }

    // ---------------- 从角色创建 Agent ----------------
    // 优先复用宿主统一的「创建 Agent」弹窗（与宿主入口体验一致：节点/模型组/代理/ACL 等全量字段），
    // 预填 role / roleName，创建时由宿主写入 additional_args={"role": id}。
    // 宿主钩子不存在时（旧版宿主）回退到插件自建表单。
    function getHostCreateAgentModal() {
      if (typeof window === "undefined") return null;
      return typeof window.__jarvisOpenCreateAgentModal === "function"
        ? window.__jarvisOpenCreateAgentModal
        : null;
    }
    async function openCreateAgent(role) {
      if (!role) return;
      const openModal = getHostCreateAgentModal();
      if (!openModal) {
        createAgentRole.value = role;
        createAgentForm.working_dir = ".";
        createAgentForm.agent_type = "agent";
        createAgentForm.name = role.name || role.id || "";
        createAgentForm.task = "";
        createAgentForm.node_id = "master";
        createAgentForm.quick_mode = false;
        createAgentForm.no_interaction_mode = false;
        return;
      }
      try {
        const result = await openModal({
          role: role.id,
          roleName: role.name || role.id,
          name: role.name || role.id,
          agentType: "agent",
          workDir: ".",
          nodeId: "master",
        });
        if (!result || !result.confirmed || !result.agent) return;
        const agent = result.agent;
        const agentName = agent.name || agent.agent_id || "";
        toast(`已从角色「${role.name || role.id}」创建 Agent`, "success");
        // 切换到新 Agent：宿主 afterAgentCreated 在编辑器已打开时已自动切换，
        // 这里兜底（如从大厅创建、或切换被其它面板抢占），按名称精确匹配，找不到则忽略。
        if (agentName && typeof window.__jarvisSwitchToAgentByName === "function") {
          try {
            window.__jarvisSwitchToAgentByName(agentName);
          } catch (e) {
            /* ignore */
          }
        }
      } catch (e) {
        toast(`创建 Agent 失败: ${e && e.message ? e.message : e}`, "error");
      }
    }

    function closeCreateAgent() {
      createAgentRole.value = null;
    }

    async function pickWorkingDir() {
      try {
        if (typeof window !== "undefined" && typeof window.__jarvisPickDirectory === "function") {
          const picked = await window.__jarvisPickDirectory();
          if (picked) createAgentForm.working_dir = picked;
        }
      } catch (e) {
        /* ignore */
      }
    }

    async function submitCreateAgent() {
      const role = createAgentRole.value;
      if (!role) return;
      if (!String(createAgentForm.working_dir || "").trim()) {
        toast("工作目录不能为空", "error");
        return;
      }
      if (createAgentForm.no_interaction_mode && !String(createAgentForm.task || "").trim()) {
        toast("无交互模式下 task 必填", "error");
        return;
      }
      try {
        await callPluginFunction("create_agent_from_role", {
          role_id: role.id,
          working_dir: createAgentForm.working_dir,
          agent_type: createAgentForm.agent_type,
          name: createAgentForm.name,
          task: createAgentForm.task,
          node_id: createAgentForm.node_id,
          quick_mode: createAgentForm.quick_mode,
          no_interaction_mode: createAgentForm.no_interaction_mode,
        });
        toast(`已从角色「${role.name || role.id}」创建 Agent`, "success");
        closeCreateAgent();
        // 回退路径创建成功后同样切换到新 Agent（按名称匹配，找不到则忽略）
        const fallbackAgentName = createAgentForm.name || role.name || role.id || "";
        if (fallbackAgentName && typeof window.__jarvisSwitchToAgentByName === "function") {
          try {
            window.__jarvisSwitchToAgentByName(fallbackAgentName);
          } catch (e) {
            /* ignore */
          }
        }
      } catch (e) {
        toast(`创建 Agent 失败: ${e.message}`, "error");
      }
    }

    // ---------------- 工作流加载与 CRUD ----------------
    async function loadWorkflows() {
      loading.value = true;
      try {
        const data = await callPluginFunction("list_workflows");
        workflows.value = (data && data.workflows) || [];
      } catch (e) {
        toast(`加载工作流失败: ${e.message}`, "error");
      } finally {
        loading.value = false;
      }
    }

    function openNewWorkflow() {
      editingWorkflow.value = emptyWorkflow();
      isNewWorkflow.value = true;
      resetStageDraft();
      closeLoopForm();
    }

    function openEditWorkflow(wf) {
      const copy = JSON.parse(JSON.stringify(wf || {}));
      editingWorkflow.value = {
        id: copy.id || "",
        name: copy.name || "",
        description: copy.description || "",
        spec: copy.spec || "",
        working_dir: copy.working_dir || ".",
        default_on_error: copy.default_on_error || "abort",
        stages: Array.isArray(copy.stages) ? copy.stages : [],
        loops: Array.isArray(copy.loops) ? copy.loops : [],
      };
      isNewWorkflow.value = false;
      resetStageDraft();
      closeLoopForm();
    }

    function closeWorkflowForm() {
      editingWorkflow.value = null;
      isNewWorkflow.value = false;
      resetStageDraft();
      closeLoopForm();
    }

    // 保存当前阶段草稿：selectedStage 为 null 时新增，否则更新选中阶段
    function saveStageDraft() {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const name = String(stageDraft.stage || "").trim();
      if (!name) {
        toast("阶段名不能为空", "error");
        return;
      }
      const editing = selectedStage.value;
      const others = wf.stages.filter((s) => String(s.stage) !== String(editing));
      if (others.some((s) => String(s.stage) === name)) {
        toast(`阶段名已存在: ${name}`, "error");
        return;
      }
      const deps = toList(stageDraft.depends_on);
      const existingNames = wf.stages.map((s) => String(s.stage));
      const missing = deps.filter((d) => !existingNames.includes(d));
      if (missing.length) {
        toast(`依赖阶段不存在: ${missing.join(", ")}`, "error");
        return;
      }
      if (deps.includes(name)) {
        toast(`阶段不能依赖自身: ${name}`, "error");
        return;
      }
      // 防环：不能依赖（传递）依赖自己的阶段
      if (editing && deps.some((d) => dependsTransitively(wf.stages, d, editing))) {
        toast(`会形成循环依赖: ${editing}`, "error");
        return;
      }
      const payload = {
        stage: name,
        role: String(stageDraft.role || "").trim(),
        task: String(stageDraft.task || ""),
        depends_on: deps,
        output: String(stageDraft.output || "").trim(),
        when: String(stageDraft.when || "").trim(),
      };
      if (editing) {
        const idx = wf.stages.findIndex((s) => String(s.stage) === String(editing));
        if (idx >= 0) {
          wf.stages.splice(idx, 1, payload);
          // 阶段改名时同步其它阶段的依赖引用
          if (String(editing) !== name) {
            for (const st of wf.stages) {
              if (st === payload) continue;
              st.depends_on = (st.depends_on || []).map((d) =>
                String(d) === String(editing) ? name : d
              );
            }
          }
          selectedStage.value = name;
          Object.assign(stageDraft, { ...payload, depends_on: deps.slice() });
          toast(`阶段已更新: ${name}`, "success");
          return;
        }
      }
      wf.stages.push(payload);
      resetStageDraft();
    }

    function addStage() {
      selectedStage.value = null;
      saveStageDraft();
      showStageForm.value = false;
    }

    function removeStage(index) {
      const wf = editingWorkflow.value;
      if (!wf) return;
      const removed = wf.stages[index];
      wf.stages.splice(index, 1);
      // 清理对被删阶段的依赖引用
      if (removed) {
        for (const st of wf.stages) {
          st.depends_on = (st.depends_on || []).filter((d) => d !== removed.stage);
        }
        // 从循环体中移除被删阶段；循环体为空时一并删除该循环
        for (let i = (wf.loops || []).length - 1; i >= 0; i--) {
          const lp = wf.loops[i];
          const body = (lp.body || []).filter((b) => String(b) !== String(removed.stage));
          if (!body.length) {
            wf.loops.splice(i, 1);
          } else {
            lp.body = body;
          }
        }
        if (String(selectedStage.value) === String(removed.stage)) {
          resetStageDraft();
        }
      }
    }

    async function saveWorkflow() {
      const wf = editingWorkflow.value;
      if (!wf) return;
      if (!String(wf.id || "").trim()) {
        toast("工作流 id 不能为空", "error");
        return;
      }
      const stageNames = (wf.stages || []).map((s) => String(s.stage));
      const badDeps = [];
      for (const st of wf.stages || []) {
        for (const d of st.depends_on || []) {
          if (!stageNames.includes(String(d))) {
            badDeps.push(`${st.stage} -> ${d}`);
          }
        }
      }
      if (badDeps.length) {
        toast(`依赖阶段不存在: ${badDeps.join(", ")}`, "error");
        return;
      }
      // 循环校验：循环体阶段必须存在且不得依赖循环外阶段
      for (const lp of wf.loops || []) {
        const body = (lp.body || []).map(String);
        if (!body.length) {
          toast(`循环 ${lp.loop} 的循环体不能为空`, "error");
          return;
        }
        const bodySet = new Set(body);
        for (const b of body) {
          if (!stageNames.includes(b)) {
            toast(`循环 ${lp.loop} 的循环体阶段不存在: ${b}`, "error");
            return;
          }
          const st = (wf.stages || []).find((s) => String(s.stage) === b);
          for (const d of (st && st.depends_on) || []) {
            if (!bodySet.has(String(d))) {
              toast(`循环体阶段 ${b} 依赖了循环外的阶段 ${d}`, "error");
              return;
            }
          }
        }
      }
      try {
        await callPluginFunction("save_workflow", { workflow: wf });
        toast("工作流已保存", "success");
        await loadWorkflows();
      } catch (e) {
        toast(`保存工作流失败: ${e.message}`, "error");
      }
    }

    async function deleteWorkflow(wf) {
      const ok = await confirmAction(`确认删除工作流「${wf.name || wf.id}」？`);
      if (!ok) return;
      try {
        await callPluginFunction("delete_workflow", { workflow_id: wf.id });
        toast("工作流已删除", "success");
        await loadWorkflows();
      } catch (e) {
        toast(`删除工作流失败: ${e.message}`, "error");
      }
    }

    // 导出编排文件：返回 { file, content, orchestration }
    // content 为编排 YAML 文本，运行工作流时随请求内联传递，无需在目标节点落盘编排文件。
    async function exportWorkflowData(wf) {
      const data = await callPluginFunction("export_workflow", { workflow_id: wf.id });
      return {
        file: (data && data.file) || "",
        content: (data && data.content) || "",
        orchestration: (data && data.orchestration) || null,
      };
    }
    // 导出编排文件：返回编排文件绝对路径
    async function exportWorkflow(wf) {
      const data = await exportWorkflowData(wf);
      return data.file;
    }

    async function exportWorkflowForUser(wf) {
      try {
        const file = await exportWorkflow(wf);
        toast(`已导出编排文件: ${file}`, "success");
      } catch (e) {
        toast(`导出失败: ${e.message}`, "error");
      }
    }

    // 运行目标节点：每个工作流独立选择（默认 master），工作流数据仍保存在 master。
    const runNodeIds = ref({});
    function runNodeId(wf) {
      const id = wf && wf.id;
      return (id && runNodeIds.value[id]) || "master";
    }
    function setRunNodeId(wf, nodeId) {
      const id = wf && wf.id;
      if (!id) return;
      runNodeIds.value = { ...runNodeIds.value, [id]: String(nodeId || "master") };
    }

    // 运行工作流：导出编排内容后走网关 /api/run-orchestration（立即返回、事件驱动可视化）。
    // 编排内容随请求内联传递（orchestration_content），目标节点无需本地存在编排文件；
    // node_id 指定执行节点（默认 master），非 master 时由网关转发到目标节点执行。
    async function runWorkflow(wf, nodeId) {
      try {
        const targetNode = String(nodeId || runNodeId(wf) || "master").trim() || "master";
        const exported = await exportWorkflowData(wf);
        const content = exported.content;
        if (!content) {
          toast("导出编排内容失败", "error");
          return;
        }
        const { host, port } = gatewayAddress.value;
        const url = `${protocol.value}://${host}:${port}/api/run-orchestration`;
        const resp = await props.fetchWithAuth(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            orchestration_content: content,
            orchestration_name: wf.id || "inline",
            working_dir: wf.working_dir || ".",
            node_id: targetNode,
          }),
        });
        const payload = await resp.json().catch(() => ({}));
        if (!resp.ok || !payload.success) {
          const err = (payload && payload.error) || {};
          throw new Error(err.message || "运行工作流失败");
        }
        toast(
          `工作流已在节点「${targetNode}」启动，可在「编排查看」中查看进度`,
          "success"
        );
      } catch (e) {
        toast(e.message || "运行工作流失败", "error");
      }
    }

    // ---------------- 生命周期 ----------------
    onMounted(async () => {
      await Promise.all([loadRoles(), loadAvailable(), loadWorkflows()]);
    });

    // 角色列表变化时，刷新工作流阶段里的角色下拉候选（角色名展示用）
    const roleNameMap = computed(() => {
      const map = {};
      for (const r of roles.value) {
        map[r.id] = r.name || r.id;
      }
      return map;
    });

    function roleLabel(roleId) {
      if (!roleId) return "（默认）";
      return roleNameMap.value[roleId] || roleId;
    }

    // 阶段依赖候选：当前工作流里其它阶段
    const stageNameOptions = computed(() => {
      const wf = editingWorkflow.value;
      if (!wf) return [];
      return (wf.stages || []).map((s) => s.stage).filter(Boolean);
    });

    function toggleStageDep(name) {
      const list = toList(stageDraft.depends_on);
      const idx = list.indexOf(name);
      if (idx >= 0) list.splice(idx, 1);
      else list.push(name);
      stageDraft.depends_on = list.join(", ");
    }

    return {
      // 状态
      activeSection,
      loading,
      roles,
      availableTools,
      availableRules,
      editingRole,
      isNewRole,
      createAgentRole,
      createAgentForm,
      workflows,
      editingWorkflow,
      isNewWorkflow,
      stageDraft,
      loopDraft,
      editingLoop,
      showLoopForm,
      openLoopForm,
      closeLoopForm,
      selectLoop,
      toggleLoopBody,
      saveLoopDraft,
      removeLoop,
      whenBuilder,
      whenTemplates,
      addWhenClause,
      removeWhenClause,
      onWhenClauseChange,
      onWhenJoinerChange,
      applyWhenTemplate,
      onWhenTextInput,
      selectedStage,
      showStageForm,
      addStageNode,
      hostDagEditor,
      dagNodes,
      onHostDagNodes,
      onHostDagNodeAdd,
      onHostDagEdgeAdd,
      stageLayout,
      RS_DAG_NODE_W: RS_DAG_LAYOUT.NODE_W,
      RS_DAG_NODE_H: RS_DAG_LAYOUT.NODE_H,
      dragFrom,
      dragOverStage,
      dragPointer,
      tempEdgePath,
      onNodePointerDown,
      onNodePointerMove,
      onNodePointerUp,
      onNodePointerCancel,
      stageEdgePath,
      dagViewBox,
      nodeTransform,
      stageIndex,
      loopOfStage,
      selectStage,
      resetStageDraft,
      connectStages,
      saveStageDraft,
      nodeOptions,
      stageNameOptions,
      toggleStageDep,
      // 方法
      loadRoles,
      loadWorkflows,
      openNewRole,
      openEditRole,
      closeRoleForm,
      saveRole,
      deleteRole,
      isBuiltinRole,
      openCreateAgent,
      closeCreateAgent,
      pickWorkingDir,
      submitCreateAgent,
      openNewWorkflow,
      openEditWorkflow,
      closeWorkflowForm,
      addStage,
      removeStage,
      saveWorkflow,
      deleteWorkflow,
      exportWorkflowForUser,
      runWorkflow,
      runNodeId,
      setRunNodeId,
      filterCandidates,
      toggleAllow,
      toggleDeny,
      toolAllowFilter,
      toolDenyFilter,
      ruleAllowFilter,
      ruleDenyFilter,
      toList,
      roleLabel,
    };
  },
  template: `
    <div class="role-studio-tab">
      <div class="rs-toolbar">
        <button class="rs-btn" :class="{ active: activeSection === 'roles' }" @click="activeSection = 'roles'">角色管理</button>
        <button class="rs-btn" :class="{ active: activeSection === 'workflows' }" @click="activeSection = 'workflows'">工作流编排</button>
        <span v-if="loading" class="rs-hint">加载中...</span>
      </div>

      <!-- ============ 角色管理 ============ -->
      <div v-if="activeSection === 'roles'">
        <div class="rs-section-head">
          <button class="rs-btn primary" @click="openNewRole">+ 新建角色</button>
        </div>

        <div class="rs-table-wrap">
        <table class="rs-table">
          <thead>
            <tr><th>ID</th><th>名称</th><th>描述</th><th>工具过滤</th><th>规则过滤</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="role in roles" :key="role.id">
              <td>{{ role.id }}</td>
              <td>{{ role.name || '-' }}</td>
              <td>{{ role.description || '-' }}</td>
              <td>{{ summarizeFilter(role.tools) }}</td>
              <td>{{ summarizeFilter(role.rules) }}</td>
              <td class="rs-actions">
                <button class="rs-btn sm icon" title="编辑" aria-label="编辑" @click="openEditRole(role)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg></button>
                <button class="rs-btn sm icon" title="创建 Agent" aria-label="创建 Agent" @click="openCreateAgent(role)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/></svg></button>
                <button class="rs-btn sm icon danger" :disabled="isBuiltinRole(role)" :title="isBuiltinRole(role) ? '内置默认角色不可删除' : '删除'" aria-label="删除" @click="deleteRole(role)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/></svg></button>
              </td>
            </tr>
            <tr v-if="roles.length === 0">
              <td colspan="6" class="rs-empty">暂无角色，点击「新建角色」开始定义</td>
            </tr>
          </tbody>
        </table>
        </div>

        <!-- 角色编辑表单 -->
        <div v-if="editingRole" class="rs-panel">
          <div class="rs-panel-title">{{ isNewRole ? '新建角色' : '编辑角色' }} - {{ editingRole.id || '(未命名)' }}</div>
          <div class="rs-form-row">
            <label>角色 ID</label>
            <input v-model="editingRole.id" :disabled="!isNewRole" placeholder="字母数字及 _ . -，如 reviewer" />
          </div>
          <div class="rs-form-row">
            <label>名称</label>
            <input v-model="editingRole.name" placeholder="角色显示名" />
          </div>
          <div class="rs-form-row">
            <label>描述</label>
            <input v-model="editingRole.description" placeholder="角色用途描述" />
          </div>
          <div class="rs-form-row">
            <label>System Prompt</label>
            <textarea v-model="editingRole.system_prompt" rows="6" placeholder="覆盖 Agent 默认 system_prompt（留空则不覆盖）"></textarea>
          </div>

          <div class="rs-filter-block">
            <div class="rs-filter-title">工具白名单（勾选即只保留；不勾选则全部可用）</div>
            <input v-model="toolAllowFilter" class="rs-quick-filter" placeholder="快速过滤工具..." autocomplete="off" />
            <div class="rs-check-grid">
              <label v-for="c in filterCandidates(availableTools, editingRole.tools, toolAllowFilter, 'allow')" :key="'t-allow-' + c.name" class="rs-check">
                <input type="checkbox" :checked="c.checked" @change="toggleAllow(editingRole.tools, c.name, $event.target.checked)" />
                <span>{{ c.name }}</span>
              </label>
              <span v-if="availableTools.length === 0" class="rs-hint">无可用工具</span>
              <span v-else-if="filterCandidates(availableTools, editingRole.tools, toolAllowFilter, 'allow').length === 0" class="rs-hint">无匹配工具</span>
            </div>
          </div>
          <div class="rs-filter-block">
            <div class="rs-filter-title">工具黑名单（勾选即从结果中剔除）</div>
            <input v-model="toolDenyFilter" class="rs-quick-filter" placeholder="快速过滤工具..." autocomplete="off" />
            <div class="rs-check-grid">
              <label v-for="c in filterCandidates(availableTools, editingRole.tools, toolDenyFilter, 'deny')" :key="'t-deny-' + c.name" class="rs-check">
                <input type="checkbox" :checked="c.checked" @change="toggleDeny(editingRole.tools, c.name, $event.target.checked)" />
                <span>{{ c.name }}</span>
              </label>
              <span v-if="availableTools.length === 0" class="rs-hint">无可用工具</span>
              <span v-else-if="filterCandidates(availableTools, editingRole.tools, toolDenyFilter, 'deny').length === 0" class="rs-hint">无匹配工具</span>
            </div>
          </div>

          <div class="rs-filter-block">
            <div class="rs-filter-title">规则白名单（勾选即只加载；不勾选则按默认）</div>
            <input v-model="ruleAllowFilter" class="rs-quick-filter" placeholder="快速过滤规则..." autocomplete="off" />
            <div class="rs-check-grid">
              <label v-for="c in filterCandidates(availableRules, editingRole.rules, ruleAllowFilter, 'allow')" :key="'r-allow-' + c.name" class="rs-check">
                <input type="checkbox" :checked="c.checked" @change="toggleAllow(editingRole.rules, c.name, $event.target.checked)" />
                <span>{{ c.name }}</span>
              </label>
              <span v-if="availableRules.length === 0" class="rs-hint">无可用规则</span>
              <span v-else-if="filterCandidates(availableRules, editingRole.rules, ruleAllowFilter, 'allow').length === 0" class="rs-hint">无匹配规则</span>
            </div>
          </div>
          <div class="rs-filter-block">
            <div class="rs-filter-title">规则黑名单（勾选即从结果中剔除）</div>
            <input v-model="ruleDenyFilter" class="rs-quick-filter" placeholder="快速过滤规则..." autocomplete="off" />
            <div class="rs-check-grid">
              <label v-for="c in filterCandidates(availableRules, editingRole.rules, ruleDenyFilter, 'deny')" :key="'r-deny-' + c.name" class="rs-check">
                <input type="checkbox" :checked="c.checked" @change="toggleDeny(editingRole.rules, c.name, $event.target.checked)" />
                <span>{{ c.name }}</span>
              </label>
              <span v-if="availableRules.length === 0" class="rs-hint">无可用规则</span>
              <span v-else-if="filterCandidates(availableRules, editingRole.rules, ruleDenyFilter, 'deny').length === 0" class="rs-hint">无匹配规则</span>
            </div>
          </div>

          <div class="rs-actions">
            <button class="rs-btn primary" @click="saveRole">保存角色</button>
            <button class="rs-btn" @click="closeRoleForm">取消</button>
          </div>
        </div>

        <!-- 从角色创建 Agent -->
        <div v-if="createAgentRole" class="rs-panel">
          <div class="rs-panel-title">从角色创建 Agent - {{ createAgentRole.name || createAgentRole.id }}</div>
          <div class="rs-form-row">
            <label>Agent 类型</label>
            <select v-model="createAgentForm.agent_type">
              <option value="agent">agent (jvs)</option>
              <option value="code_agent">code_agent (jca)</option>
            </select>
          </div>
          <div class="rs-form-row">
            <label>名称</label>
            <input v-model="createAgentForm.name" placeholder="Agent 名称" />
          </div>
          <div class="rs-form-row">
            <label>工作目录</label>
            <input v-model="createAgentForm.working_dir" placeholder="工作目录" />
            <button class="rs-btn sm" @click="pickWorkingDir">选择目录</button>
          </div>
          <div class="rs-form-row">
            <label>目标节点</label>
            <select v-model="createAgentForm.node_id">
              <option v-for="n in nodeOptions" :key="n" :value="n">{{ n }}</option>
            </select>
          </div>
          <div class="rs-form-row">
            <label>初始任务</label>
            <textarea v-model="createAgentForm.task" rows="3" placeholder="可选：Agent 启动后的初始任务"></textarea>
          </div>
          <div class="rs-form-row">
            <label>选项</label>
            <label class="rs-check"><input type="checkbox" v-model="createAgentForm.quick_mode" /><span>快速模式</span></label>
            <label class="rs-check"><input type="checkbox" v-model="createAgentForm.no_interaction_mode" /><span>无交互模式</span></label>
          </div>
          <div class="rs-actions">
            <button class="rs-btn primary" @click="submitCreateAgent">创建 Agent</button>
            <button class="rs-btn" @click="closeCreateAgent">取消</button>
          </div>
        </div>
      </div>

      <!-- ============ 工作流编排 ============ -->
      <div v-if="activeSection === 'workflows'">
        <div class="rs-section-head">
          <button class="rs-btn primary" @click="openNewWorkflow">+ 新建工作流</button>
        </div>

        <div class="rs-table-wrap">
        <table class="rs-table">
          <thead>
            <tr><th>ID</th><th>名称</th><th>阶段数</th><th>工作目录</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="wf in workflows" :key="wf.id">
              <td>{{ wf.id }}</td>
              <td>{{ wf.name || '-' }}</td>
              <td>{{ (wf.stages || []).length }}</td>
              <td>{{ wf.working_dir || '.' }}</td>
              <td class="rs-actions">
                <button class="rs-btn sm icon" title="编辑" aria-label="编辑" @click="openEditWorkflow(wf)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg></button>
                <button class="rs-btn sm icon" title="导出" aria-label="导出" @click="exportWorkflowForUser(wf)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg></button>
                <select class="rs-run-node" title="运行节点" aria-label="运行节点" :value="runNodeId(wf)" @change="setRunNodeId(wf, $event.target.value)">
                  <option v-for="n in nodeOptions" :key="n" :value="n">{{ n }}</option>
                </select>
                <button class="rs-btn sm icon" title="运行" aria-label="运行" @click="runWorkflow(wf)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="6 3 20 12 6 21 6 3"/></svg></button>
                <button class="rs-btn sm icon danger" title="删除" aria-label="删除" @click="deleteWorkflow(wf)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/></svg></button>
              </td>
            </tr>
            <tr v-if="workflows.length === 0">
              <td colspan="5" class="rs-empty">暂无工作流，点击「新建工作流」开始编排</td>
            </tr>
          </tbody>
        </table>
        </div>

        <!-- 工作流编辑面板 -->
        <div v-if="editingWorkflow" class="rs-panel">
          <div class="rs-panel-title">{{ isNewWorkflow ? '新建工作流' : '编辑工作流' }} - {{ editingWorkflow.id || '(未命名)' }}</div>
          <div class="rs-form-row">
            <label>工作流 ID</label>
            <input v-model="editingWorkflow.id" :disabled="!isNewWorkflow" placeholder="如 code-review" />
          </div>
          <div class="rs-form-row">
            <label>名称</label>
            <input v-model="editingWorkflow.name" placeholder="工作流显示名" />
          </div>
          <div class="rs-form-row">
            <label>描述</label>
            <input v-model="editingWorkflow.description" placeholder="工作流用途描述" />
          </div>
          <div class="rs-form-row">
            <label>Spec</label>
            <input v-model="editingWorkflow.spec" placeholder="编排背景说明（顶层 spec）" />
          </div>
          <div class="rs-form-row">
            <label>工作目录</label>
            <input v-model="editingWorkflow.working_dir" placeholder="." />
          </div>
          <div class="rs-form-row">
            <label>默认 on_error</label>
            <select v-model="editingWorkflow.default_on_error">
              <option value="abort">abort</option>
              <option value="continue">continue</option>
              <option value="skip_dependents">skip_dependents</option>
            </select>
          </div>

          <div class="rs-filter-title rs-dag-title">
            <span>工作流画布（DAG 图形化编排）</span>
            <button v-if="!hostDagEditor" class="rs-btn sm" @click="addStageNode">+ 添加节点</button>
          </div>
          <component
            v-if="hostDagEditor"
            :is="hostDagEditor"
            :nodes="dagNodes"
            :selected="selectedStage || ''"
            @update:nodes="onHostDagNodes"
            @update:selected="selectStage"
            @edge-add="onHostDagEdgeAdd"
            @node-remove="resetStageDraft"
            @node-add="onHostDagNodeAdd"
          />
          <div v-else class="rs-dag-wrap">
            <div v-if="(editingWorkflow.stages || []).length === 0" class="rs-hint rs-dag-empty">
              暂无阶段。点击「+ 添加节点」开始编排。
            </div>
            <!-- SVG 元素不支持 HTML5 drag-and-drop，拖拽连线用 pointer 事件实现 -->
            <svg
              v-else
              class="rs-dag"
              :class="{ 'is-connecting': !!dragFrom }"
              :width="stageLayout.width"
              :height="stageLayout.height"
              :viewBox="dagViewBox"
              @pointermove="onNodePointerMove"
              @pointerup="onNodePointerUp"
              @pointercancel="onNodePointerCancel"
            >
              <path
                v-for="e in stageLayout.edges"
                :key="'e-' + e.from + '-' + e.to"
                class="rs-dag-edge"
                :d="stageEdgePath(e)"
              />
              <path
                v-if="dragFrom && dragPointer"
                class="rs-dag-edge rs-dag-edge-temp"
                :d="tempEdgePath"
              />
              <g
                v-for="st in editingWorkflow.stages"
                :key="'n-' + st.stage"
                class="rs-dag-node"
                :class="{ 'is-selected': selectedStage === st.stage, 'is-drag-over': dragOverStage === st.stage }"
                :data-stage="st.stage"
                :transform="nodeTransform(st.stage)"
                @pointerdown="onNodePointerDown(st.stage, $event)"
                @click="selectStage(st.stage)"
              >
                <rect class="rs-dag-node-bg" :width="RS_DAG_NODE_W" :height="RS_DAG_NODE_H" rx="8" />
                <rect class="rs-dag-node-accent" x="0" y="0" width="4" :height="RS_DAG_NODE_H" rx="2" />
                <text class="rs-dag-node-stage" x="12" y="22">{{ st.stage }}</text>
                <text class="rs-dag-node-role" x="12" y="40">{{ roleLabel(st.role) }}</text>
                <text v-if="loopOfStage(st.stage)" class="rs-dag-node-loop" :x="RS_DAG_NODE_W - 30" y="22">🔁</text>
                <g class="rs-dag-node-del" @click.stop="removeStage(stageIndex(st.stage))">
                  <circle :cx="RS_DAG_NODE_W - 12" cy="12" r="8" />
                  <text :x="RS_DAG_NODE_W - 12" y="16" text-anchor="middle">×</text>
                </g>
              </g>
            </svg>
          </div>
          <div class="rs-hint">
            点击节点弹出配置面板；把节点拖到另一个节点上表示「该节点依赖目标节点」。
          </div>
          <div class="rs-filter-title rs-dag-title">
            <span>循环（loop，可选）：把一组阶段整段重跑，直到 until 满足或达最大轮数</span>
            <button class="rs-btn sm" @click="openLoopForm">+ 添加循环</button>
          </div>
          <div v-if="(editingWorkflow.loops || []).length" class="rs-loop-list">
            <div v-for="(lp, li) in editingWorkflow.loops" :key="'lp-' + lp.loop" class="rs-loop-card">
              <div class="rs-loop-card-main">
                <span class="rs-loop-card-title">🔁 {{ lp.loop }}</span>
                <span class="rs-loop-card-meta">循环体：{{ (lp.body || []).join(' → ') }} ｜ until：{{ lp.until }} ｜ 最多 {{ lp.max_iterations }} 轮</span>
              </div>
              <div class="rs-actions">
                <button class="rs-btn sm" @click="selectLoop(lp.loop)">编辑</button>
                <button class="rs-btn sm icon danger" title="删除循环" aria-label="删除循环" @click="removeLoop(li)">×</button>
              </div>
            </div>
          </div>
          <div v-if="showLoopForm" class="rs-loop-form">
            <div class="rs-stage-form-head">
              <span class="rs-stage-form-title">{{ editingLoop ? '编辑循环：' + editingLoop : '新增循环' }}</span>
              <button class="rs-btn sm" @click="closeLoopForm">关闭</button>
            </div>
            <div class="rs-form-row">
              <label>循环名</label>
              <input v-model="loopDraft.loop" :disabled="!!editingLoop" placeholder="如 refine" />
            </div>
            <div class="rs-form-row">
              <label>循环体阶段</label>
              <div v-if="stageNameOptions.length" class="rs-check-grid">
                <label v-for="name in stageNameOptions" :key="'lb-' + name" class="rs-check">
                  <input
                    type="checkbox"
                    :checked="(loopDraft.body || []).includes(name)"
                    @change="toggleLoopBody(name)"
                  />
                  <span>{{ name }}</span>
                </label>
              </div>
              <span v-else class="rs-hint">暂无阶段可选（先添加阶段）</span>
            </div>
            <div class="rs-form-row">
              <label>until 退出条件</label>
              <input v-model="loopDraft.until" placeholder="如 contains(file('check.md'), 'OK') 或 check.status == 'completed'" />
              <span class="rs-hint">每轮循环体跑完后求值，满足即结束；支持 阶段.字段 引用、比较/逻辑运算，以及 file(&quot;产物路径&quot;) 读产物正文、contains(text, substr)</span>
            </div>
            <div class="rs-form-row">
              <label>最大轮数</label>
              <input v-model.number="loopDraft.max_iterations" type="number" min="1" step="1" />
              <span class="rs-hint">达到上限仍未满足 until 时循环按完成处理（不会无限循环）</span>
            </div>
            <div class="rs-actions">
              <button class="rs-btn primary" @click="saveLoopDraft">{{ editingLoop ? '保存循环修改' : '+ 添加循环' }}</button>
              <button class="rs-btn" @click="closeLoopForm">取消</button>
            </div>
          </div>

          <div v-if="selectedStage || showStageForm" class="rs-stage-form">
            <div class="rs-stage-form-head">
              <span class="rs-stage-form-title">{{ selectedStage ? '节点配置：' + selectedStage : '新增节点' }}</span>
              <button class="rs-btn sm" @click="resetStageDraft">关闭</button>
            </div>
            <div class="rs-form-row">
              <label>阶段名</label>
              <input v-model="stageDraft.stage" placeholder="如 plan" />
            </div>
            <div class="rs-form-row">
              <label>角色</label>
              <select v-model="stageDraft.role">
                <option value="">（默认）</option>
                <option v-for="r in roles" :key="r.id" :value="r.id">{{ r.name || r.id }}{{ r.builtin ? '（内置，不可删除）' : '' }}</option>
              </select>
            </div>
            <div class="rs-form-row">
              <label>任务</label>
              <textarea v-model="stageDraft.task" rows="2" placeholder="该阶段的任务描述"></textarea>
            </div>
            <div class="rs-form-row">
              <label>依赖阶段</label>
              <div v-if="stageNameOptions.length" class="rs-check-grid">
                <label v-for="name in stageNameOptions" :key="name" class="rs-check">
                  <input
                    type="checkbox"
                    :checked="toList(stageDraft.depends_on).includes(name)"
                    :disabled="selectedStage === name"
                    @change="toggleStageDep(name)"
                  />
                  <span>{{ name }}</span>
                </label>
              </div>
              <span v-else class="rs-hint">暂无其它阶段可选（先添加被依赖的阶段）</span>
            </div>
            <details class="rs-stage-advanced" :open="!!stageDraft.output || !!stageDraft.when">
              <summary class="rs-stage-advanced-title">高级选项（输出产物 / 条件 when）</summary>
              <div class="rs-form-row">
                <label>输出产物</label>
                <input v-model="stageDraft.output" placeholder="可选：产物路径（须唯一）" />
              </div>
              <div class="rs-form-row">
                <label>条件（when，可选）</label>
                <input v-model="stageDraft.when" @input="onWhenTextInput" placeholder="如 verify.status == 'completed' && verify.pass_rate >= 0.9" />
                <span class="rs-hint">引用上游阶段名.字段（status_file 或产物 JSON），支持 == != >= <= > < 与 && || !；不满足则跳过本阶段及其下游</span>
              </div>
              <div class="rs-when-builder">
                <div class="rs-when-head">
                  <span class="rs-when-title">可视化条件（不懂表达式就用这里）</span>
                  <select class="rs-when-joiner" :value="whenBuilder.joiner" @change="whenBuilder.joiner = $event.target.value; onWhenJoinerChange()">
                    <option value="&&">满足全部（且）</option>
                    <option value="||">满足任一（或）</option>
                  </select>
                </div>
                <div v-for="(c, i) in whenBuilder.clauses" :key="'wc-' + i" class="rs-when-clause">
                  <input class="rs-when-ref" v-model="c.ref" @input="onWhenClauseChange" placeholder="上游阶段.字段，如 verify.status" />
                  <select class="rs-when-op" v-model="c.op" @change="onWhenClauseChange">
                    <option v-for="op in ['==','!=','>=','<=','>','<','contains']" :key="op" :value="op">{{ op }}</option>
                  </select>
                  <input class="rs-when-val" v-model="c.value" @input="onWhenClauseChange" placeholder="值，如 completed 或 0.9" />
                  <button class="rs-btn sm icon" title="删除条件" aria-label="删除条件" @click="removeWhenClause(i)">×</button>
                </div>
                <div class="rs-when-actions">
                  <button class="rs-btn sm" @click="addWhenClause">+ 添加条件</button>
                  <span class="rs-hint">常用模板：</span>
                  <button v-for="(t, ti) in whenTemplates" :key="'wt-' + ti" class="rs-btn sm" @click="applyWhenTemplate(t)">{{ t.label }}</button>
                </div>
                <span class="rs-hint">字段来源：上游阶段的 status_file 或产物 JSON 中的字段（如 status、output）；可在该阶段任务里要求 Agent 输出对应字段。</span>
              </div>
            </details>
            <div class="rs-actions">
              <button v-if="selectedStage" class="rs-btn primary" @click="saveStageDraft">保存阶段修改</button>
              <button v-else class="rs-btn primary" @click="addStage">+ 添加阶段</button>
              <button v-if="selectedStage" class="rs-btn" @click="resetStageDraft">取消</button>
            </div>
          </div>

          <div class="rs-actions">
            <button class="rs-btn primary" @click="saveWorkflow">保存工作流</button>
            <button class="rs-btn" @click="closeWorkflowForm">关闭</button>
          </div>
        </div>
      </div>
    </div>
  `,
  methods: {
    summarizeFilter(filter) {
      const allow = (filter && filter.allow) || [];
      const deny = (filter && filter.deny) || [];
      const parts = [];
      if (allow.length) parts.push(`白名单 ${allow.length}`);
      if (deny.length) parts.push(`黑名单 ${deny.length}`);
      return parts.length ? parts.join(' / ') : '全部';
    },
  },
};
