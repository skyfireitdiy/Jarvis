// 工作区 pane 树 / 自由分割 / 侧边栏 组合式函数。
//
// 从 App.vue 的 <script setup> 中拆出（Issue #118 Step 10 PR-2，原 2948-4098 行），
// 保持行为完全一致：
// - workspace 面板状态：workspacePanelRect / workspacePanelInteraction / workspacePanelRef /
//   isWorkspaceMaximized / workspacePanelRectBeforeMaximize / splitWorkspaceContainerRefs /
//   editorContainerRef / workspaceSessions / activeWorkspaceSessionId / workspaceTabs /
//   activeWorkspaceTabPath / activeWorkspaceSession / virtualWorkspaceSessions / editorModels /
//   workspaceFileHeartbeatTimer / isWorkspaceEditable / EDITOR_FILE_HEARTBEAT_INTERVAL /
//   globalSearch* / fileSearchResults / showWorkspaceSidebar / workspaceSidebarView / workspaceMainView
//   （showWorkspaceSidebar / workspaceSidebarView 持久化到 localStorage：jarvis_workspace_sidebar_visible /
//     jarvis_workspace_sidebar_view，刷新后恢复）
// - pane 树核心：workspacePaneTree / activePaneId / maximizedPaneId / workspacePaneCount /
//   canSplitWorkspacePane / activePane / findWorkspacePaneById / ... / restoreWorkspacePaneLayout /
//   restoreWorkspacePaneContents
// - 插件前端扩展：内部调用 usePlugins（返回 pluginExtensions 等供模板/外部使用）
//
// 依赖注入（调用方在 setup 中传入，须在其定义之后调用）：
// - 直传（定义在本 composable 调用点之前）：fetchWithAuth / getGatewayAddress / getHttpProtocol /
//   hasAuthToken / windowWidth / clamp / focusWindow / getWorkspaceTabByPath / activeWorkspaceTab /
//   editorViews / workspaceViewPanes /
//   diffEditorViews / workspacePaneTabs / workspacePaneTabsVersion / remountMonacoEditor /
//   scheduleWorkspaceLayout / layoutMonacoEditor / activateWorkspaceTab / openWorkspaceFile /
//   layoutGitDiffEditor / disposeDiffEditorForPane / disposeAllDiffEditors / loadDiffForPane（getter 注入）
// - getter 注入（定义在调用点之后，内部通过 xxx() 二次求值）：panels / activePanelId /
//   getPanelAgent / workspaceSessionPanelId / agentList / gitAgentId / switchAgent /
//   activeTerminalId / terminalSessions / restoreTerminalSessions / onTerminalUnavailable /
//   closeTerminal（getter）/ focusFirstIn
import { computed, nextTick, reactive, ref, triggerRef, watch } from 'vue'
import { usePlugins } from './usePlugins.js'
import { fetchPluginExtensions, loadExtensionComponent } from '../pluginExtensions.js'
export function useWorkspacePane({
  fetchWithAuth,
  getGatewayAddress,
  getHttpProtocol,
  hasAuthToken,
  windowWidth,
  // 以下符号由 useWorkspaceEditor（B 域）定义，本 composable 调用点在其之前，
  // 故 getter 注入（内部通过 xxx() 二次求值；函数类型经安全包装后调用点不变）。
  clamp: clampGetter,
  focusWindow: focusWindowGetter,
  getWorkspaceTabByPath: getWorkspaceTabByPathGetter,
  activeWorkspaceTab: activeWorkspaceTabGetter,
  editorViews: editorViewsGetter,
  diffEditorViews: diffEditorViewsGetter,
  workspacePaneTabs: workspacePaneTabsGetter,
  workspacePaneTabsVersion: workspacePaneTabsVersionGetter,
  remountMonacoEditor: remountMonacoEditorGetter,
  scheduleWorkspaceLayout: scheduleWorkspaceLayoutGetter,
  layoutMonacoEditor: layoutMonacoEditorGetter,
  activateWorkspaceTab: activateWorkspaceTabGetter,
  openWorkspaceFile: openWorkspaceFileGetter,
  layoutGitDiffEditor,
  disposeDiffEditorForPane,
  disposeAllDiffEditors,
  loadDiffForPane,
  panels,
  activePanelId,
  getPanelAgent,
  workspaceSessionPanelId,
  agentList,
  gitAgentId,
  switchAgent,
  activeTerminalId,
  terminalSessions,
  restoreTerminalSessions,
  // 终端 attach 失败订阅（useTerminal 提供）。App.vue 以 getter 注入（该符号定义在调用点之后，
  // 直接传值会触发 TDZ：Cannot access 'xxx' before initialization），内部二次求值。
  onTerminalUnavailable: onTerminalUnavailableGetter = null,
  // 关闭 pane 时释放其绑定的终端（从标签栏移除）。App.vue 以 getter 注入（定义在调用点之后）。
  closeTerminal: closeTerminalGetter = null,
  focusFirstIn,
  // pane -> 绑定文件（useWorkspaceEditor 内的 reactive Map）。
  // 编辑器侧所有写入都经 setPaneViewPath 写这份 Map，模板直读即可响应式更新标签高亮。
  workspaceViewPanes: workspaceViewPanesGetter,
  // 写入 pane -> 文件 绑定的统一入口（来自 useWorkspaceEditor 的 setPaneViewPath，保证响应式更新）
  syncPaneViewPath: syncPaneViewPathGetter,
  // 预览 pane 标题生成器（App 侧按当前预览内容提供；未提供时标题回退「预览」）
  previewPaneTitle: previewPaneTitleGetter = null,
  // 插件 pane 动态标题 getter（App 侧提供；插件经 window.__jarvisSetPluginPaneTitle 上报）。
  // 与 previewPaneTitle 同理：getter 返回「函数本体」，内部需二次求值。
  pluginPaneTitleGetter: pluginPaneTitleGetterFn = null,
  // 预览 pane 被关闭 / 切走时的回调：宿主据此清掉「停靠记录」，
  // 否则预览会误判为仍处于停靠态（浮动弹窗不显示、pane 已不再渲染预览）。
  onPreviewPaneClosed: onPreviewPaneClosedCb = null,
  // 预览 pane 内容恢复完成时的回调：宿主据此把「停靠记录」重新指向该 pane，
  // 否则刷新后预览 pane 存在但停靠记录为空，导致预览既不显示浮窗也不渲染在 pane 里。
  onPreviewPaneRestored: onPreviewPaneRestoredCb = null,
  // 网关 WebSocket（socket.value 非空即已连接）。内容恢复依赖鉴权能力，
  // 必须等连接就绪；用于在「拉列表早于连接」时于连接建立后补触发恢复。
  socket,
}) {
  // —— getter 化依赖的安全包装（函数类型：调用点不变；Map/ref 类型：调用点改 xxx().get()/xxx().value）——
  const clamp = (...args) => clampGetter()(...args)
  const focusWindow = (...args) => focusWindowGetter()(...args)
  const getWorkspaceTabByPath = (...args) => getWorkspaceTabByPathGetter()(...args)
  const editorViews = () => editorViewsGetter()
  // paneId -> 该 pane 当前绑定的文件 path。
  // 由 useWorkspaceEditor 注入（reactive Map）：编辑器侧所有写入都经 setPaneViewPath，
  // 因此这里直读同一份响应式数据即可，标签高亮会随写入立即重算。
  const workspaceViewPanes = () => workspaceViewPanesGetter()
  const syncPaneViewPath = (...args) => { const fn = syncPaneViewPathGetter(); if (fn) fn(...args) }
  const diffEditorViews = () => diffEditorViewsGetter()
  const workspacePaneTabs = () => workspacePaneTabsGetter()
  const workspacePaneTabsVersion = () => workspacePaneTabsVersionGetter()
  const remountMonacoEditor = () => { const fn = remountMonacoEditorGetter(); if (fn) fn() }
  const scheduleWorkspaceLayout = () => { const fn = scheduleWorkspaceLayoutGetter(); if (fn) fn() }
  const layoutMonacoEditor = () => { const fn = layoutMonacoEditorGetter(); if (fn) fn() }
  const activateWorkspaceTab = (...args) => { const fn = activateWorkspaceTabGetter(); if (fn) return fn(...args) }
  const openWorkspaceFile = (...args) => { const fn = openWorkspaceFileGetter(); if (fn) return fn(...args) }
  const activeWorkspaceTab = () => activeWorkspaceTabGetter()
  // 预览 pane 标题生成器：App 侧以 getter 形式注入（可选）。
  // 注意：getter 返回的是「函数本体」，调用点用 previewPaneTitle(pane)，
  // 因此这里必须二次求值拿到函数，不能直接拿 getter 本身（否则标题会变成函数源码）。
  const previewPaneTitle = typeof previewPaneTitleGetter === 'function'
    ? (pane) => {
      const fn = previewPaneTitleGetter()
      return typeof fn === 'function' ? fn(pane) : ''
    }
    : null
  // 插件 pane 动态标题：App 侧以 getter 形式注入（可选）。
  // 与 previewPaneTitle 同理，getter 返回「函数本体」，需二次求值。
  const resolvePluginPaneDynamicTitle = typeof pluginPaneTitleGetterFn === 'function'
    ? (pane) => {
      const fn = pluginPaneTitleGetterFn()
      return typeof fn === 'function' ? fn(pane) : ''
    }
    : null
  const notifyPreviewPaneClosed = typeof onPreviewPaneClosedCb === 'function'
    ? (paneId) => { try { onPreviewPaneClosedCb(paneId) } catch (e) { console.warn('[workspace-pane] onPreviewPaneClosed failed', e) } }
    : () => {}
  const notifyPreviewPaneRestored = typeof onPreviewPaneRestoredCb === 'function'
    ? (paneId) => { try { onPreviewPaneRestoredCb(paneId) } catch (e) { console.warn('[workspace-pane] onPreviewPaneRestored failed', e) } }
    : () => {}
  // 终端「已不可用」订阅（来自 useTerminal）：attach 失败（进程已死 / 节点离线）时把承载该终端的
  // pane 降级为空，避免 pane 停在 terminal 视图反复渲染空 XTerm。
  // ⚠️ 依赖以 getter 注入（App.vue 的 useTerminal 解构在 useWorkspacePane 调用点之后），
  // 且**绝不能在 setup 期间立即求值**：此时 useTerminal 尚未执行，getter 返回的绑定仍处于
  // TDZ（Cannot access 'zy' before initialization），会直接让整个 App 挂载失败白屏。
  // 因此订阅动作延迟到首次真正需要时（restoreTerminalSessions 触发 notify 之前）执行。
  let terminalUnavailableSubscribed = false
  // 「终端已不可用」回调（降级 + 释放）的幂等订阅：两个回调共用同一次订阅动作。
  // 注意：订阅失败（getter 尚未就绪）时不置位标志，允许后续调用再试一次。
  let terminalUnavailableCallbacks = null
  function ensureTerminalUnavailableSubscribed() {
    if (terminalUnavailableSubscribed) return
    const fn = typeof onTerminalUnavailableGetter === 'function' ? onTerminalUnavailableGetter() : null
    if (typeof fn !== 'function') return
    terminalUnavailableSubscribed = true
    terminalUnavailableCallbacks = {
      onUnavailable: (terminalId) => {
        downgradeTerminalPanes(terminalId)
        // 同步释放该 pane 绑定的终端（从标签栏移除 + 结束后端进程）：
        // 只降级不释放的话，pane 变成空区域，但那个已死的终端仍留在标签栏里，
        // 点它又会挂载 host → attach 失败 → 再降级，形成「标签栏 ↔ 空 pane」的反复抖动。
        try { closeTerminal()?.(terminalId, { kill: true }) } catch (e) { console.warn('[workspace-pane] close unavailable terminal failed:', e) }
      },
    }
    try { fn(terminalUnavailableCallbacks.onUnavailable) } catch (e) { console.warn('[workspace-pane] subscribe onTerminalUnavailable failed', e) }
  }
  // 关闭 pane 时释放终端：getter 可能尚未就绪（调用点之后定义），故二次求值 + 存在性判断。
  // 注意：这里返回的是「终端关闭函数」本身（调用方写 closeTerminal()(id, opts)），
  // 不能写成 (...args) => fn(...args) 的转发器 —— 那样 closeTerminal() 会直接执行关闭，
  // 返回值 undefined 再被当作函数调用，导致 TypeError 且终端从未真正关闭。
  const closeTerminal = () => {
    const fn = typeof closeTerminalGetter === 'function' ? closeTerminalGetter() : null
    return typeof fn === 'function' ? fn : null
  }

const EDITOR_PANEL_MIN_WIDTH = 360
const EDITOR_PANEL_MIN_HEIGHT = 260
const EDITOR_PANEL_STORAGE_KEY = 'jarvis_workspace_panel_rect'
const workspaceResizeDirections = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']
const PANEL_DRAG_ACTIVATION_DISTANCE = 4

// 窗口最大化状态
const isWorkspaceMaximized = ref(false)
const workspacePanelRectBeforeMaximize = ref(null)

function getDefaultWorkspacePanelRect() {
  return {
    top: 88,
    left: Math.max(window.innerWidth - 824, 16),
    width: 800,
    height: 600,
  }
}

function loadWorkspacePanelRect() {
  const defaultWorkspacePanelRect = getDefaultWorkspacePanelRect()
  const savedValue = localStorage.getItem(EDITOR_PANEL_STORAGE_KEY)
  if (!savedValue) {
    return defaultWorkspacePanelRect
  }

  try {
    const parsedValue = JSON.parse(savedValue)
    if (
      typeof parsedValue.top !== 'number' ||
      typeof parsedValue.left !== 'number' ||
      typeof parsedValue.width !== 'number' ||
      typeof parsedValue.height !== 'number'
    ) {
      return defaultWorkspacePanelRect
    }

    return parsedValue
  } catch {
    return defaultWorkspacePanelRect
  }
}

function saveWorkspacePanelRect() {
  localStorage.setItem(EDITOR_PANEL_STORAGE_KEY, JSON.stringify(workspacePanelRect.value))
}

const workspacePanelRect = ref(loadWorkspacePanelRect())
const workspacePanelInteraction = ref({
  active: false,
  mode: null,
  direction: null,
  startX: 0,
  startY: 0,
  startTop: 0,
  startLeft: 0,
  startWidth: 0,
  startHeight: 0,
})
const workspacePanelRef = ref(null)
// 自由分割：每个 file pane 各有一个 Monaco 容器（paneId -> hostEl）。
// 注意：容器的 ref 回调在 Vue 渲染提交阶段执行，可能晚于 splitWorkspacePane 里的 nextTick，
// 因此这里在容器挂载后主动调度一次实例补齐（scheduleWorkspaceLayout 用 rAF 合并），
// 不能只依赖调用方在 nextTick 里调 remountMonacoEditor。
const splitWorkspaceContainerRefs = ref(new Map())
function setSplitWorkspaceContainerRef(paneId, el) {
  if (!paneId) return
  if (el) {
    if (splitWorkspaceContainerRefs.value.get(paneId) === el) return
    splitWorkspaceContainerRefs.value.set(paneId, el)
  } else {
    if (!splitWorkspaceContainerRefs.value.has(paneId)) return
    splitWorkspaceContainerRefs.value.delete(paneId)
  }
  triggerRef(splitWorkspaceContainerRefs)
  // 容器挂载/卸载后主动补齐实例。此处不判断 pane 数量：ref 回调可能早于
  // workspacePaneTree 变更引起的 computed 重算，判断会漏掉「首次分割」这一次。
  scheduleWorkspaceLayout()
}
// 激活 pane 的 Monaco 容器；激活 pane 非 file 时回退到任一 file pane 容器，
// 保证「打开文件」等操作仍有可用容器。优先取文档中真实挂载的元素（ref 元素可能是
// 渲染中间态，已脱离文档）。
const splitWorkspaceContainerRef = computed(() => {
  const active = splitWorkspaceContainerRefs.value.get(activePaneId.value)
  if (active && active.isConnected) return active
  for (const paneId of splitWorkspaceContainerRefs.value.keys()) {
    const live = document.querySelector(`.workspace-monaco-container[data-pane-id="${paneId}"]`)
    if (live && live.isConnected) return live
  }
  if (active) return active
  for (const [, hostEl] of splitWorkspaceContainerRefs.value) return hostEl
  return null
})
// 工作区恒为 pane 树：Monaco 容器一律由各 file pane 的 setSplitWorkspaceContainerRef 注册。
const editorContainerRef = computed(() => splitWorkspaceContainerRef.value)
// 编辑器多实例管理（类似 terminalSessions）
const workspaceSessions = ref([])  // [{ agent_id, agent_name, tabs: [], activeTabPath: null, editorModels: new Map() }]
const activeWorkspaceSessionId = ref(null)  // 当前激活的编辑器会话 agent_id

// 保持向后兼容的计算属性
const workspaceTabs = computed(() => {
  const session = workspaceSessions.value.find(s => s.agent_id === activeWorkspaceSessionId.value)
  return session ? session.tabs : []
})
const activeWorkspaceTabPath = computed(() => {
  const session = workspaceSessions.value.find(s => s.agent_id === activeWorkspaceSessionId.value)
  return session ? session.activeTabPath : null
})
const activeWorkspaceSession = computed(() => {
  return workspaceSessions.value.find(s => s.agent_id === activeWorkspaceSessionId.value) || null
})
// 虚拟目录会话（未创建 Agent 时直接打开的目录），供目录树额外渲染
const virtualWorkspaceSessions = computed(() => {
  return workspaceSessions.value.filter(s => s.agent?.virtual === true)
})
const editorModels = new Map() // path -> { model: ITextModel, content: string, language: string }
const workspaceFileHeartbeatTimer = ref(null)
const isWorkspaceEditable = ref(false)  // 编辑器可编辑开关，默认只读
const EDITOR_FILE_HEARTBEAT_INTERVAL = 3000
const globalSearchQuery = ref('')
const globalSearchFileGlob = ref('')
const globalSearchCaseSensitive = ref(false)
const globalSearchWholeWord = ref(false)
const globalSearchLoading = ref(false)
const globalSearchError = ref('')
const globalSearchResults = ref([])
const globalSearchTotalFiles = ref(0)
const globalSearchTotalMatches = ref(0)
const globalSearchExecuted = ref(false)
// 搜索模式：'content' 搜文件内容，'filename' 按文件名模糊搜索
const globalSearchMode = ref('content')
const fileSearchResults = ref([])
// ===== 侧边栏视图 / 显隐 持久化 =====
// 刷新后恢复用户上次停留的侧边栏视图（agents/files/git/search/plugins/插件视图…）与显隐状态。
// 视图白名单：内置视图固定；插件视图（plugin:<id> / plugin-tool:<id> / plugin-pane:<id>）
// 由 usePlugins 动态注册，这里只做前缀校验，插件卸载后由渲染层降级（无匹配分支则不渲染内容）。
const WORKSPACE_SIDEBAR_STORAGE_KEY = 'jarvis_workspace_sidebar_view'
const WORKSPACE_SIDEBAR_VISIBLE_STORAGE_KEY = 'jarvis_workspace_sidebar_visible'
const BUILTIN_SIDEBAR_VIEWS = ['agents', 'files', 'search', 'git', 'timers', 'plugins', 'orchestration']
function isValidWorkspaceSidebarView(view) {
  if (typeof view !== 'string' || !view) return false
  if (BUILTIN_SIDEBAR_VIEWS.includes(view)) return true
  // 插件扩展视图（侧边栏 plugin:<id> / 工具面板 plugin-tool:<id> / pane 视图 plugin-pane:<id>）
  return /^plugin(-tool|-pane)?:/.test(view)
}
function loadWorkspaceSidebarView() {
  try {
    const saved = localStorage.getItem(WORKSPACE_SIDEBAR_STORAGE_KEY)
    return isValidWorkspaceSidebarView(saved) ? saved : 'agents'
  } catch (e) {
    return 'agents'
  }
}
function loadWorkspaceSidebarVisible() {
  try {
    const saved = localStorage.getItem(WORKSPACE_SIDEBAR_VISIBLE_STORAGE_KEY)
    if (saved === '0') return false
    if (saved === '1') return true
  } catch (e) {
    // localStorage 不可用：回退默认
  }
  return true
}
function persistWorkspaceSidebarView() {
  try {
    localStorage.setItem(WORKSPACE_SIDEBAR_STORAGE_KEY, workspaceSidebarView.value)
  } catch (e) {
    // 忽略：隐私模式 / 配额满
  }
}
function persistWorkspaceSidebarVisible() {
  try {
    localStorage.setItem(WORKSPACE_SIDEBAR_VISIBLE_STORAGE_KEY, showWorkspaceSidebar.value ? '1' : '0')
  } catch (e) {
    // 忽略：隐私模式 / 配额满
  }
}
const showWorkspaceSidebar = ref(loadWorkspaceSidebarVisible())
// 默认展示 Agent 列表（而非文件目录树）
const workspaceSidebarView = ref(loadWorkspaceSidebarView())

// ===== 右侧副侧边栏（与主侧边栏并存，可同时看 Agent 列表 + 目录树）=====
// 副栏只承载「内置侧边栏视图」（agents/files/search/git/timers/orchestration），
// 插件视图仍只在主侧栏渲染（usePlugins 只跟踪单个 view）。
const WORKSPACE_SECONDARY_SIDEBAR_STORAGE_KEY = 'jarvis_workspace_secondary_sidebar_view'
const WORKSPACE_SECONDARY_SIDEBAR_VISIBLE_STORAGE_KEY = 'jarvis_workspace_secondary_sidebar_visible'
const SECONDARY_SIDEBAR_VIEWS = ['agents', 'files', 'search', 'git', 'timers', 'orchestration']
function isValidSecondarySidebarView(view) {
  return typeof view === 'string' && SECONDARY_SIDEBAR_VIEWS.includes(view)
}
function loadWorkspaceSecondarySidebarView() {
  try {
    const saved = localStorage.getItem(WORKSPACE_SECONDARY_SIDEBAR_STORAGE_KEY)
    return isValidSecondarySidebarView(saved) ? saved : 'files'
  } catch (e) {
    return 'files'
  }
}
function loadWorkspaceSecondarySidebarVisible() {
  try {
    const saved = localStorage.getItem(WORKSPACE_SECONDARY_SIDEBAR_VISIBLE_STORAGE_KEY)
    if (saved === '0') return false
    if (saved === '1') return true
  } catch (e) {
    // localStorage 不可用：回退默认
  }
  return false
}
function persistWorkspaceSecondarySidebarView() {
  try {
    localStorage.setItem(WORKSPACE_SECONDARY_SIDEBAR_STORAGE_KEY, workspaceSecondarySidebarView.value)
  } catch (e) {
    // 忽略：隐私模式 / 配额满
  }
}
function persistWorkspaceSecondarySidebarVisible() {
  try {
    localStorage.setItem(WORKSPACE_SECONDARY_SIDEBAR_VISIBLE_STORAGE_KEY, showWorkspaceSecondarySidebar.value ? '1' : '0')
  } catch (e) {
    // 忽略：隐私模式 / 配额满
  }
}
// 副栏默认隐藏、默认展示目录树（与主栏默认 Agent 列表互补）
const showWorkspaceSecondarySidebar = ref(loadWorkspaceSecondarySidebarVisible())
const workspaceSecondarySidebarView = ref(loadWorkspaceSecondarySidebarView())
// 插件前端扩展（拆自 composable usePlugins，见下方 usePlugins 调用处）
const {
  pluginExtensions,
  pluginAdminTabs,
  pluginSidebarViews,
  pluginToolPanels,
  pluginPaneViews,
  pluginContextMenuItems,
  pluginFileLinkHandlers,
  pluginFileLinkMenuItems,
  pluginMessageRenderers,
  pluginSidebarTitle,
  pluginToolPanelTitle,
  pluginPaneTitle,
  WORKSPACE_SIDEBAR_TITLES,
  workspaceSidebarTitle,
  loadPluginExtensionsForUi,
  resolvePluginExtensionComponent,
  isPluginSidebarView,
  isPluginToolView,
  isPluginPaneView,
  pluginSidebarCompCache,
  activePluginSidebarComp,
  activePluginToolPanelComp,
  resolvePluginSidebarComp,
  resolvePluginToolComp,
  resolvePluginPaneComp,
  activePluginPaneComp,
  pluginExtensionsLoaded,
  isPluginView,
  pluginSidebarState,
  pluginSidebarStateFor,
} = usePlugins({
  workspaceSidebarView,
  fetchPluginExtensions,
  loadExtensionComponent,
  fetchWithAuth,
  getHttpProtocol,
  hasAuthToken,
  getGatewayAddress,
})
// 编辑器主区域视图：'file' 显示代码编辑器/diff，'chat' 显示聊天室，'terminal' 显示终端。
// 已统一为 pane 树模型：唯一 leaf 就是主区域，故主区域视图 = 唯一 leaf 的 view（派生）。
// 已分割时主区域语义由各 pane 承载，这里返回 'file' 以兼容历史读点。
const workspaceMainView = computed(() => {
  const root = workspacePaneTree.value
  if (root && root.type === 'leaf') return root.view
  return 'file'
})

// ===== 编辑器主工作区「自由分割」（VS Code split 同款）=====
// 布局模型：树形节点
//   split: { type:'split', direction:'row'|'column', ratio:number, children:[node, node] }
//   leaf : { type:'leaf', id:string, view:'file'|'session'|'chat'|'terminal'|'diff', sessionPanelId:string|null, diff?:object }
// 阶段3 起 chat / terminal 也可作为 leaf 的 view。
// chat 为 host 单例（同一时刻只允许一个 pane 承载）；
// terminal 支持多实例（分屏终端）：每个 terminal leaf 通过 leaf.terminalId 绑定各自的终端会话，
// 允许多个 terminal pane 并存，各自独立渲染 xterm 实例。
// diff 作为 leaf 的 view：每个 diff pane 一个独立 Monaco DiffEditor 实例（可多实例，无 host 单例约束），
// diff 数据（commitHash/filePath 等）挂在 leaf.diff 上，不参与持久化（刷新后降级为 file）。
const EDITOR_PANE_MIN_RATIO = 0.15
const EDITOR_PANE_MAX_RATIO = 0.85
let workspacePaneSeq = 0
function createWorkspacePaneLeaf(view = 'file', sessionPanelId = null, agentId = null) {
  workspacePaneSeq += 1
  // session leaf 支持多 tab：sessionPanelIds 记录该 pane 承载的所有 panel id，
  // activeSessionPanelId 记录当前激活的 tab；sessionPanelId 为兼容字段（单 tab 时同步）。
  const leaf = { type: 'leaf', id: `pane-${workspacePaneSeq}`, view, sessionPanelId, agentId }
  if (view === 'session') {
    leaf.sessionPanelIds = sessionPanelId ? [sessionPanelId] : []
    leaf.activeSessionPanelId = sessionPanelId || null
  }
  return leaf
}
// 根默认单 leaf：未分割时行为与改动前完全一致
const workspacePaneTree = ref(createWorkspacePaneLeaf('file'))
const activePaneId = ref(workspacePaneTree.value.id)
// 处于「临时最大化」的 leaf id：该 leaf 用 CSS 提升为全屏浮层（DOM 不移动，Monaco/xterm 实例零重建），
// 再次点击还原即移除 class 嵌回原布局。null 表示无最大化。
const maximizedPaneId = ref(null)
// 是否已发生分割（>1 个 leaf）。未分割时模板走原有渲染路径，保证零回归。
// 折叠的 leaf 仍计入（折叠不销毁 pane，只是视觉隐藏），否则折叠后会被误判为「未分割」。
const workspacePaneCount = computed(() => {
  let count = 0
  const walk = (node) => {
    if (!node) return
    if (node.type === 'leaf') {
      count += 1
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return count
})
// 当前可见（未折叠）的 leaf 数量：用于判断「是否还有可见 pane 可选」等交互
const visibleWorkspacePaneCount = computed(() => {
  let count = 0
  const walk = (node) => {
    if (!node) return
    if (node.type === 'leaf') {
      count += 1
      return
    }
    ;(node.children || []).forEach((child, index) => {
      if (isCollapsedSide(node, index)) return
      walk(child)
    })
  }
  walk(workspacePaneTree.value)
  return count
})
// 是否显示「分屏」按钮：文件视图与会话/聊天/终端视图都允许切分
// （切分时会把当前主视图固化到原 pane，新 pane 为文件，见 splitWorkspacePane；
//  chat 是 host 单例，新 pane 一律为 file，不会出现两个 pane 争抢同一 host；
//  terminal 已支持多实例，可在已分割的终端 pane 上继续切分出新的终端 pane）。
const canSplitWorkspacePane = computed(() => {
  // 移动端不支持分割（分割条拖拽与多 pane 布局在窄屏不可用），隐藏分屏按钮
  if (windowWidth.value <= 768) return false
  // 已分割时：仅「当前激活 pane 是终端」允许继续切分（分屏终端可无限嵌套分割）；
  // 其它视图沿用「仅未分割时可切分」的旧行为。
  // 注意：不能用 workspaceMainView（已分割时恒为 'file'），必须看激活 pane 的 view。
  if (workspacePaneCount.value > 1) {
    return activePane.value?.view === 'terminal'
  }
  return ['file', 'session', 'chat', 'terminal'].includes(workspaceMainView.value)
})
const activePane = computed(() => findWorkspacePaneById(workspacePaneTree.value, activePaneId.value))
function findWorkspacePaneById(node, paneId) {
  if (!node) return null
  if (node.type === 'leaf') return node.id === paneId ? node : null
  for (const child of node.children || []) {
    const found = findWorkspacePaneById(child, paneId)
    if (found) return found
  }
  return null
}
// 找到某个 leaf 的父 split 节点
function findWorkspacePaneParent(node, paneId) {
  if (!node || node.type === 'leaf') return null
  for (const child of node.children || []) {
    if (child.type === 'leaf' && child.id === paneId) return node
    const found = findWorkspacePaneParent(child, paneId)
    if (found) return found
  }
  return null
}

// ===== 临时折叠（隐藏）=====
// 模型：折叠信息记录在「父 split」上，而不是 leaf 上：
//   split.collapsed = { side: 0|1, size: number }
//   - side：被折叠的子项下标（0 = 左/上，1 = 右/下）；
//   - size：折叠前的 ratio（折叠前该子项占父 split 的比例），用于展开时恢复原尺寸。
// 这样 leaf 本身（view / sessionPanelIds / agentId / content）完全不变，
// 折叠只是「父 split 不再渲染该子树」，内容与运行时状态（Monaco / xterm / Session）零销毁。
// 折叠状态随布局一起持久化（见 serializeWorkspacePaneTree / sanitizeWorkspacePaneNode）。
function isCollapsedSide(splitNode, index) {
  return !!splitNode && !!splitNode.collapsed && splitNode.collapsed.side === index
}
// 某个 leaf 是否处于折叠态（其父 split 折叠了它所在的一侧）
function isWorkspacePaneCollapsed(paneId) {
  const parent = findWorkspacePaneParent(workspacePaneTree.value, paneId)
  if (!parent) return false
  const index = (parent.children || []).findIndex(c => c.type === 'leaf' && c.id === paneId)
  return index >= 0 && isCollapsedSide(parent, index)
}
// 找出所有折叠的 leaf（用于「全部展开」）
function collectCollapsedPaneIds(node = workspacePaneTree.value, acc = []) {
  if (!node || node.type === 'leaf') return acc
  ;(node.children || []).forEach((child, index) => {
    if (isCollapsedSide(node, index)) {
      const walkLeaf = (n) => {
        if (!n) return
        if (n.type === 'leaf') { acc.push(n.id); return }
        ;(n.children || []).forEach(walkLeaf)
      }
      walkLeaf(child)
      return
    }
    collectCollapsedPaneIds(child, acc)
  })
  return acc
}
// 折叠后激活态兜底：被折叠的 pane 不可见，需把激活态转移到同 split 的兄弟子树的边缘 leaf。
// 返回新的激活 pane id（无需转移时返回原 id）。
function fallbackActivePaneAfterCollapse(parent, collapsedIndex) {
  const children = parent.children || []
  // 多子项：优先取折叠侧之后的兄弟，其次之前的兄弟（取最靠近折叠条的一侧）
  const sibling = children[collapsedIndex + 1] || children[collapsedIndex - 1]
  if (!sibling) return null
  const target = findWorkspacePaneEdgeLeaf(sibling, parent.direction === 'row' ? 'left' : 'up')
  return target ? target.id : null
}
// 折叠 / 展开指定 leaf（toggle）。返回折叠后是否处于折叠态；无法折叠（未分割 / 找不到父 split）返回 null。
function togglePaneCollapse(paneId) {
  const parent = findWorkspacePaneParent(workspacePaneTree.value, paneId)
  if (!parent) return null
  const index = (parent.children || []).findIndex(c => c.type === 'leaf' && c.id === paneId)
  if (index < 0) return null
  return togglePaneCollapseSide(parent, index)
}
// 折叠 / 展开某个 split 的指定一侧（toggle）。Header 折叠按钮与折叠条点击共用核心逻辑；
// 直接以 split 节点为操作对象，避免嵌套 split 时按 leaf id 反查父 split 定位到内层 split 的错误。
// 返回折叠后是否处于折叠态；参数非法返回 null。
function togglePaneCollapseSide(splitNode, index) {
  if (!splitNode || splitNode.type !== 'split') return null
  const childCount = (splitNode.children || []).length
  if (!Number.isInteger(index) || index < 0 || index >= childCount) return null
  // 折叠需要至少一个兄弟子项（split 恒有 >=2 个子项）
  if (childCount < 2) return null
  const collapsed = isCollapsedSide(splitNode, index)
  if (collapsed) {
    // 展开：恢复折叠前的尺寸。两子项恢复 ratio；多子项恢复 sizes（缺省等分）
    if (childCount > 2) {
      if (Array.isArray(splitNode.collapsed?.sizes) && splitNode.collapsed.sizes.length === childCount) {
        splitNode.sizes = splitNode.collapsed.sizes.slice()
      } else {
        splitNode.sizes = new Array(childCount).fill(1 / childCount)
      }
    } else {
      const size = Number(splitNode.collapsed?.size)
      splitNode.ratio = Number.isFinite(size) ? clamp(size, EDITOR_PANE_MIN_RATIO, EDITOR_PANE_MAX_RATIO) : 0.5
    }
    splitNode.collapsed = null
    // 展开后把激活态交给被展开侧子树的边缘 leaf（用户点开它就是为了用它）
    const edge = findWorkspacePaneEdgeLeaf(splitNode.children[index], splitNode.direction === 'row' ? 'left' : 'up')
    if (edge) activateWorkspacePane(edge.id)
  } else {
    // 折叠：兄弟子树必须存在且非空（split 恒有 >=2 个子项）
    const sibling = splitNode.children[index + 1] || splitNode.children[index - 1]
    if (!sibling) return null
    // 记录折叠前的尺寸作为原尺寸（两子项记 ratio，多子项记 sizes）
    if (childCount > 2) {
      const sizes = Array.isArray(splitNode.sizes) && splitNode.sizes.length === childCount
        ? splitNode.sizes.slice()
        : new Array(childCount).fill(1 / childCount)
      splitNode.collapsed = { side: index, sizes }
    } else {
      splitNode.collapsed = { side: index, size: Number.isFinite(Number(splitNode.ratio)) ? splitNode.ratio : 0.5 }
    }
    // 收集折叠侧子树内所有 leaf：折叠侧含被最大化的 pane 时清除最大化；含激活 pane 时转移激活态
    const collapsedLeafIds = []
    const walkLeaf = (n) => {
      if (!n) return
      if (n.type === 'leaf') { collapsedLeafIds.push(n.id); return }
      ;(n.children || []).forEach(walkLeaf)
    }
    walkLeaf(splitNode.children[index])
    if (maximizedPaneId.value && collapsedLeafIds.includes(maximizedPaneId.value)) {
      maximizedPaneId.value = null
    }
    if (activePaneId.value && collapsedLeafIds.includes(activePaneId.value)) {
      const nextId = fallbackActivePaneAfterCollapse(splitNode, index)
      if (nextId) activePaneId.value = nextId
    }
  }
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
  return !collapsed
}
// 展开全部折叠的 pane（快捷键 Space p u）
function expandAllCollapsedPanes() {
  const ids = collectCollapsedPaneIds()
  if (ids.length === 0) return false
  const walk = (node) => {
    if (!node || node.type === 'leaf') return
    if (node.collapsed) {
      const size = Number(node.collapsed.size)
      node.ratio = Number.isFinite(size) ? clamp(size, EDITOR_PANE_MIN_RATIO, EDITOR_PANE_MAX_RATIO) : 0.5
      node.collapsed = null
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
  return true
}
function activateWorkspacePane(paneId, { moveFocus = false } = {}) {
  if (!findWorkspacePaneById(workspacePaneTree.value, paneId)) return
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  // 激活会话 pane 时同步 activePanelId（App 侧 panels 数组的激活状态），
  // 使 getCurrentPanel()/命令面板「当前 Agent」组能定位到当前聚焦的面板，
  // 而不是回退到列表最后一个 Agent（Issue #160：Space a 操作作用到错误 Agent）。
  // 放在早退之前：即使 activePaneId 已指向该 pane（经其它路径设置），也须保证 activePanelId 一致。
  // 多 tab：同步的是当前激活的 tab（activeSessionPanelId）。
  if (pane && pane.view === 'session' && paneActiveSessionPanelId(pane)) {
    const activePanelIdValue = paneActiveSessionPanelId(pane)
    activePanelId().value = activePanelIdValue
    const panel = panels().value.find(p => p.id === activePanelIdValue)
    const agent = panel?.agentId ? agentList().value.find(a => a.agent_id === panel.agentId) : null
    if (agent) switchAgent()(agent)
  }
  if (activePaneId.value === paneId) return
  activePaneId.value = paneId
  // 激活 pane 会切换 Monaco 容器（只有激活 pane 渲染真实容器），需重建视图
  nextTick(() => {
    remountMonacoEditor()
    // 方向键切换时，把键盘焦点也移到新 pane 的内容上（否则焦点停留在旧 pane）
    if (moveFocus) focusWorkspacePane(paneId)
  })
}
// 临时最大化/还原指定 leaf：最大化时该 leaf 由 CSS 提升为全屏浮层（DOM 不移动，
// Monaco/xterm 实例不重建），还原即移除 class 嵌回原布局。
function toggleMaximizeWorkspacePane(paneId) {
  if (!findWorkspacePaneById(workspacePaneTree.value, paneId)) return
  if (maximizedPaneId.value === paneId) {
    maximizedPaneId.value = null
  } else {
    // 最大化前先激活该 pane，并让 workspace 面板置顶，避免被其它更高层面板遮挡。
    activateWorkspacePane(paneId)
    focusWindow('workspace')
    maximizedPaneId.value = paneId
  }
  // 布局尺寸变化，通知 Monaco/diff 重新 layout
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
}
// 把键盘焦点移到指定 pane 的内容上（用于方向键切换激活区域后让焦点跟随）
// file/diff pane 聚焦其 Monaco 编辑器实例；其它（session/chat/terminal/empty）聚焦 pane 内首个可聚焦元素
function focusWorkspacePane(paneId) {
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!pane) return
  if (pane.view === 'file') {
    const view = editorViews().get(paneId)
    if (view && typeof view.focus === 'function') {
      view.focus()
      return
    }
  }
  if (pane.view === 'diff') {
    const entry = diffEditorViews().get(paneId)
    if (entry && entry.editor && typeof entry.editor.focus === 'function') {
      entry.editor.focus()
      return
    }
  }
  const leafEl = document.querySelector(`.workspace-pane-leaf[data-pane-id="${paneId}"]`)
  if (leafEl) focusFirstIn()(leafEl)
}
// 在 pane 树中找到从根到指定 leaf 的路径（含根与 leaf 的所有节点）
function findWorkspacePanePath(node, paneId, path = []) {
  if (!node) return null
  if (node.type === 'leaf') {
    return node.id === paneId ? [...path, node] : null
  }
  for (const child of node.children || []) {
    const result = findWorkspacePanePath(child, paneId, [...path, node])
    if (result) return result
  }
  return null
}
// 返回 node 子树中在 dir 方向上最边缘的 leaf（用于方向导航落到目标子树内的具体 pane）
function findWorkspacePaneEdgeLeaf(node, dir) {
  if (!node) return null
  if (node.type === 'leaf') return node
  const row = node.direction === 'row'
  const col = node.direction === 'column'
  const children = node.children || []
  let childIdx = 0
  if ((dir === 'left' && row) || (dir === 'up' && col)) childIdx = 0
  else if ((dir === 'right' && row) || (dir === 'down' && col)) childIdx = children.length - 1
  return findWorkspacePaneEdgeLeaf(children[childIdx], dir)
}
// 用 Ctrl+Alt+方向键在分割 pane 之间切换激活区域
// dir: 'left'|'right'|'up'|'down'；返回是否已切换（未分割或无可切换 pane 时返回 false）
function moveActivePaneInDirection(dir) {
  if (workspacePaneCount.value <= 1) return false
  const path = findWorkspacePanePath(workspacePaneTree.value, activePaneId.value)
  if (!path || path.length < 2) return false
  const leaf = path[path.length - 1]
  // 从 leaf 的父 split 起向上回溯，找第一个满足方向条件的 split
  for (let i = path.length - 2; i >= 0; i--) {
    const node = path[i]
    if (node.type !== 'split') continue
    const childIdx = node.children.findIndex(c => !!findWorkspacePaneById(c, leaf.id))
    if (childIdx < 0) continue
    const row = node.direction === 'row'
    const col = node.direction === 'column'
    // 多子项：左侧/上方为「存在更靠前的兄弟」，右侧/下方为「存在更靠后的兄弟」
    const match =
      (dir === 'left' && row && childIdx > 0) ||
      (dir === 'right' && row && childIdx < node.children.length - 1) ||
      (dir === 'up' && col && childIdx > 0) ||
      (dir === 'down' && col && childIdx < node.children.length - 1)
    if (!match) continue
    const targetIdx = (dir === 'left' || dir === 'up') ? childIdx - 1 : childIdx + 1
    const targetChild = node.children[targetIdx]
    // 目标子树整体处于折叠态：先展开它（折叠只是临时隐藏，导航到它就是「要用它」）。
    // 直接以「折叠该侧的 split + side」展开，避免嵌套 split 时按边缘 leaf 反查父 split 定位到内层。
    if (isCollapsedSide(node, targetIdx)) {
      togglePaneCollapseSide(node, targetIdx)
    }
    const targetLeaf = findWorkspacePaneEdgeLeaf(targetChild, dir)
    if (targetLeaf) {
      activateWorkspacePane(targetLeaf.id, { moveFocus: true })
      return true
    }
  }
  return false
}
// 找出「面积最大」的 pane（作为程序化分割的目标）：遍历所有 leaf，用其 DOM 的
// getBoundingClientRect 计算面积（宽×高），返回面积最大的 leaf id。
// 拿不到任何 DOM（未分割 / 尚未挂载）时回退当前激活 pane，保持与旧行为一致。
function findLargestWorkspacePaneId() {
  let largestId = activePaneId.value
  let largestArea = -1
  const walk = (node) => {
    if (!node) return
    if (node.type === 'leaf') {
      const el = document.querySelector(`.workspace-pane-leaf[data-pane-id="${node.id}"]`)
      if (el) {
        const rect = el.getBoundingClientRect()
        if (rect) {
          const area = rect.width * rect.height
          if (area > largestArea) {
            largestArea = area
            largestId = node.id
          }
        }
      }
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return largestId
}
// 计算「自动分割」的方向：取「面积最大」pane 的宽高，高大于宽则上下分（column），否则左右分（row）。
// 用于点击侧边文件 / 打开面板等程序化分割（用户显式指定方向的快捷键不受影响）。
// 拿不到 pane 的 DOM（未分割 / 尚未挂载）时回退 'row'，保持与旧行为一致。
function computeSplitDirection() {
  const paneId = findLargestWorkspacePaneId()
  if (paneId) {
    const el = document.querySelector(`.workspace-pane-leaf[data-pane-id="${paneId}"]`)
    if (el) {
      const rect = el.getBoundingClientRect()
      if (rect && rect.height > rect.width) return 'column'
    }
  }
  return 'row'
}

// 以 direction 方向切分指定 leaf：把该 leaf 替换为 split，原 leaf 保留在首位，
// 新 leaf 成为激活 pane。
// 注意：session / chat / terminal leaf 不能把承载内容复制给新 leaf（否则同一 Panel 或同一
// host 单例被两个 pane 承载，xterm / chat 状态会争抢），因此切分时新 leaf 一律为 file leaf。
function splitWorkspacePane(paneId, direction) {
  // 移动端保护：windowWidth 明确 <= 768 时拒绝；windowWidth 尚未初始化（0）时
  // 用「布局已恢复」作为放行依据，避免桌面端首次点击分屏被静默拒绝（看起来像卡死）。
  if (windowWidth.value > 0 && windowWidth.value <= 768) return
  if (!(windowWidth.value > 768) && !workspacePaneSplitAllowed) return
  const parent = findWorkspacePaneParent(workspacePaneTree.value, paneId)
  const target = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!target) return
  // 已统一为 pane 树模型：未分割时唯一 leaf 就是主区域，其 view/内容由该 leaf 承载。
  // 切分时 target 即该 leaf，内容自然保留，无需迁移。
  // 新 pane 一律为「空」leaf：不带 file/session/chat/terminal 任何属性，
  // 用户需显式打开文件/会话才会赋予内容（避免新 pane 凭空显示文件或会话）。
  const newLeaf = createWorkspacePaneLeaf('empty')
  // 新 leaf 保持 'empty'（与其它视图分割语义一致：新区域是中性空区域）。
  // 唯一例外是 terminal：splitTerminalPane 会在分割后立刻把新 leaf 改成 terminal 并新建终端，
  // 若这里先渲染一次 empty 占位再切换，会多一次子树卸载/重建（xterm 容器抖动），
  // 因此仅对 terminal 让新 leaf 直接继承视图（内容不继承，terminalId 仍为空：
  // 同一终端 host 绝不能被两个 pane 同时承载）。
  if (target.view === 'terminal') newLeaf.view = 'terminal'
  const splitNode = {
    type: 'split',
    direction: direction === 'column' ? 'column' : 'row',
    ratio: 0.5,
    children: [target, newLeaf],
  }
  if (!parent) {
    workspacePaneTree.value = splitNode
  } else {
    const index = parent.children.indexOf(target)
    parent.children.splice(index, 1, splitNode)
  }
  // 首次分割：把当前全局标签列表固化到「原 pane」，新 pane 从空开始。
  // 这样两个 pane 的标签栏各自独立，互不影响。
  if (!workspacePaneTabs().has(target.id)) {
    workspacePaneTabs().set(target.id, workspaceTabs.value.map(t => t.path))
    workspacePaneTabsVersion().value += 1
  }
  // 首次分割时把当前打开的文件绑到原 pane 的 workspaceViewPanes；
  // 否则两个 pane 的实例都会 setModel(null) → 都看不到文件。
  if (target.view === 'file' && !workspaceViewPanes().has(target.id)) {
    const currentPath = activeWorkspaceTabPath.value
    if (currentPath) syncPaneViewPath(target.id, currentPath)
  }
  activePaneId.value = newLeaf.id
  // 终端 pane 首次分割：把原 pane 的终端标签复制给新 pane（各自独立的标签栏）。
  // 与 file pane 的 workspacePaneTabs 语义一致：分割后两边互不影响，可各自增删标签。
  if (target.view === 'terminal') {
    // ⚠ 不能把原 pane 的终端标签复制给新 pane：
    // 同一终端只能被一个 pane 承载。复制后两个 pane 的标签栏都指向同一个 terminal_id，
    // 调用方（splitTerminalPane）随后给新 pane 新建终端，新 pane 就变成「原终端 + 新终端」两个标签；
    // 而原终端在另一个 pane 里正被渲染，两个 TerminalPanel 争抢同一 hostEl
    // （setHostRef 互相覆盖 → xterm 反复 dispose/重建）→ 整页卡死。
    // 正确语义：新 pane 从「无标签」开始，只承载它自己新建的终端。
    // 新 pane 尚无自己的终端：激活项显式置空，避免回退到全局 activeTerminalId。
    setPaneActiveTerminalId(newLeaf.id, null)
    // 原 pane 若还没有运行时激活项，用它的 leaf.terminalId 补齐
    if (!paneActiveTerminalIdOf(target.id) && target.terminalId) {
      setPaneActiveTerminalId(target.id, target.terminalId)
    }
  }
  // 分割会改变布局，若此前处于最大化则先还原
  maximizedPaneId.value = null
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
}
// 关闭指定 leaf：兄弟节点顶替；仅剩一个 leaf 时不允许关闭。
function closeWorkspacePane(paneId) {
  // 仅剩一个 leaf 时不允许「关闭 pane」，但若该 leaf 承载终端，仍应释放它绑定的终端：
  // 否则该终端会从标签栏消失却继续占用后端进程（且 leaf.terminalId 残留，下次切回误判已绑定）。
  // 语义：关闭最后一个 terminal pane = 关掉这个终端，pane 本身降级为空区域。
  if (workspacePaneCount.value <= 1) {
    const only = findWorkspacePaneById(workspacePaneTree.value, paneId)
    if (only && only.view === 'terminal') {
      const terminalId = only.terminalId
      only.view = 'empty'
      only.agentId = null
      only.sessionPanelId = null
      only.terminalId = null
      only.content = null
      setPaneActiveTerminalId(paneId, null)
      if (terminalId) {
        // 仅 detach：关闭 pane 不杀后端进程，终端仍可被「同步」重新拉回。
        try { closeTerminal()?.(terminalId) } catch (e) { console.warn('[workspace-pane] close terminal for last pane failed:', e) }
      }
      persistWorkspacePaneLayout()
    }
    return
  }
  const parent = findWorkspacePaneParent(workspacePaneTree.value, paneId)
  if (!parent) return
  const index = parent.children.findIndex(child => child.type === 'leaf' && child.id === paneId)
  if (index < 0) return
  // 摘除前先留存该 leaf（关闭后无法再从树上定位，terminalId 需据此释放）
  const closedLeaf = parent.children[index]
  parent.children.splice(index, 1)
  // 该 pane 的独立标签列表一并丢弃（其文件若仍被其他 pane 引用则保持）
  workspacePaneTabs().delete(paneId)
  workspacePaneTabsVersion().value += 1
  // 终端 pane 的标签归属同样丢弃（终端本身由下面的释放逻辑处理）
  paneTerminalTabs.delete(paneId)
  paneTerminalTabsVersion.value += 1
  setPaneActiveTerminalId(paneId, null)
  // 该 pane 若承载 diff，释放其独立 diff 实例
  disposeDiffEditorForPane()(paneId)
  // 该 pane 若承载预览，通知宿主清掉停靠记录（预览状态一并关闭）
  if (!findWorkspacePaneById(workspacePaneTree.value, paneId)) notifyPreviewPaneClosed(paneId)
  // 该 pane 若承载终端：关闭 pane 即释放它绑定的终端（从标签栏移除，语义与标签页的 ✕ 一致）。
  // 必须在从树上摘除前取到 terminalId —— 摘除后无法再定位该 leaf。
  const closedTerminals = new Set()
  if (closedLeaf && closedLeaf.view === 'terminal') {
    for (const t of paneTerminalTabsOf(paneId)) closedTerminals.add(t.terminal_id)
    const activeClosed = paneActiveTerminalIdOf(paneId)
    if (activeClosed) closedTerminals.add(activeClosed)
    if (closedLeaf.terminalId) closedTerminals.add(closedLeaf.terminalId)
  }
  if (closedTerminals.size > 0) {
    // 先断开关联再释放：closeTerminal 会触发 terminalSessions 变化，App 侧 watch 若看到
    // 「terminal pane + terminalId 指向一个已不存在的会话」就会自动补建终端，
    // 在 pane 已关闭的场景下会凭空多建一个终端（甚至反复补建）。清空 terminalId 后
    // 该 pane 已不在树上，watch 也不会再命中它。
    closedLeaf.terminalId = null
    closedLeaf.content = null
    // 仅 detach：关闭 pane 不杀后端进程。终端进程继续存活，可用「同步」重新拉回
    // （关闭 = 关掉视图，不是终止进程）。
    for (const terminalId of closedTerminals) {
      try { closeTerminal()?.(terminalId) } catch (e) { console.warn('[workspace-pane] close terminal for closed pane failed:', e) }
    }
  }
  // 父节点只剩一个 child 时，用该 child 顶替父节点（压缩冗余层级）
  if (parent.children.length === 1) {
    const only = parent.children[0]
    if (parent === workspacePaneTree.value) {
      workspacePaneTree.value = only
    } else {
      // 在树上定位 parent 并替换为 only
      const replaceNode = (node) => {
        if (!node || node.type === 'leaf') return false
        const idx = node.children.indexOf(parent)
        if (idx >= 0) {
          node.children.splice(idx, 1, only)
          return true
        }
        return (node.children || []).some(replaceNode)
      }
      replaceNode(workspacePaneTree.value)
    }
  }
  if (!findWorkspacePaneById(workspacePaneTree.value, activePaneId.value)) {
    activePaneId.value = findFirstWorkspacePaneId(workspacePaneTree.value)
  }
  // 被关闭的 pane 若正处于最大化，清除最大化状态
  if (maximizedPaneId.value && !findWorkspacePaneById(workspacePaneTree.value, maximizedPaneId.value)) {
    maximizedPaneId.value = null
  }
  // 已统一为 pane 树模型：关闭后回到未分割（只剩一个 leaf）时，该 leaf 就是主区域，
  // 其 view/内容自然保留，无需迁回 workspaceMainView。
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
}
// 从树中摘除指定 leaf，并把因此只剩一个子项的 split 压缩为兄弟节点。
// 与 closeWorkspacePane 的区别：只做结构变更，不清理该 leaf 的运行时状态（调用方负责迁移/释放）。
// 返回是否成功摘除。
function detachWorkspacePaneLeaf(paneId) {
  const parent = findWorkspacePaneParent(workspacePaneTree.value, paneId)
  if (!parent) return false
  const index = parent.children.findIndex(child => child.type === 'leaf' && child.id === paneId)
  if (index < 0) return false
  parent.children.splice(index, 1)
  if (parent.children.length === 1) {
    const only = parent.children[0]
    if (parent === workspacePaneTree.value) {
      workspacePaneTree.value = only
    } else {
      const replaceNode = (node) => {
        if (!node || node.type === 'leaf') return false
        const idx = node.children.indexOf(parent)
        if (idx >= 0) {
          node.children.splice(idx, 1, only)
          return true
        }
        return (node.children || []).some(replaceNode)
      }
      replaceNode(workspacePaneTree.value)
    }
  }
  return true
}
// 节点是否仍在树中（按对象引用判断；用于识别摘除 leaf 后被压缩脱离树的 split）
function isNodeInTree(root, node) {
  if (!root || !node) return false
  if (root === node) return true
  if (root.type === 'leaf') return false
  return (root.children || []).some(child => isNodeInTree(child, node))
}
// 把 leaf 插入到目标 leaf 的指定方向（left/right/up/down）：目标 leaf 被替换为 split，
// 原目标保留在首位，插入的 leaf 放在对应一侧。
function insertWorkspacePaneBeside(leafNode, targetId, position) {
  const parent = findWorkspacePaneParent(workspacePaneTree.value, targetId)
  const target = findWorkspacePaneById(workspacePaneTree.value, targetId)
  if (!target) return false
  const horizontal = position === 'left' || position === 'right'
  const splitNode = {
    type: 'split',
    direction: horizontal ? 'row' : 'column',
    ratio: 0.5,
    children: position === 'left' || position === 'up' ? [leafNode, target] : [target, leafNode],
  }
  if (!parent) {
    workspacePaneTree.value = splitNode
  } else {
    const index = parent.children.indexOf(target)
    parent.children.splice(index, 1, splitNode)
  }
  return true
}
// 拖动 pane 吸附换位（VS Code 式）：把 sourcePaneId 的 leaf 移动到 targetPaneId 的
// left/right/up/down 一侧（分割），或 center（与目标互换位置）。
// 说明：leaf 对象整体移动（id 不变），因此 pane 级状态（标签列表、绑定文件、session tab、
// agentId、diff/terminal 等）随 leaf 一起迁移，无需逐项复制；Monaco 实例按 paneId 复用，
// 容器被 Vue 重建后由 scheduleWorkspaceLayout 差分重建。
// 返回是否发生了移动。
function moveWorkspacePane(sourcePaneId, targetPaneId, position) {
  if (windowWidth.value <= 768) return false
  if (!sourcePaneId || !targetPaneId || sourcePaneId === targetPaneId) return false
  if (!['left', 'right', 'up', 'down', 'center'].includes(position)) return false
  const source = findWorkspacePaneById(workspacePaneTree.value, sourcePaneId)
  const target = findWorkspacePaneById(workspacePaneTree.value, targetPaneId)
  if (!source || !target) return false
  // 目标位于源 pane 的子树内？leaf 无子项，此处仅防御性校验
  // 记录源 pane 摘除前的位置（父 split + 下标），center 互换时把 target 放回这里
  const sourceParent = findWorkspacePaneParent(workspacePaneTree.value, sourcePaneId)
  const sourceIndex = sourceParent ? sourceParent.children.indexOf(source) : -1
  // 目标在源摘除前的位置：用于 center 互换时把 target 放回源原来的位置。
  // 必须在 detach 之前按对象引用记录，因为 detach 可能压缩掉 target 的父 split。
  const targetParentBefore = findWorkspacePaneParent(workspacePaneTree.value, targetPaneId)
  const targetIndexBefore = targetParentBefore ? targetParentBefore.children.indexOf(target) : -1
  // 同父 center（如相邻两个 pane）：直接交换两者在父 split 中的位置，无需 detach/重新插入，
  // 避免 detach 压缩父 split 导致结构被破坏。
  if (position === 'center' && sourceParent && sourceParent === targetParentBefore && sourceIndex >= 0 && targetIndexBefore >= 0) {
    sourceParent.children[sourceIndex] = target
    sourceParent.children[targetIndexBefore] = source
  } else {
    if (!detachWorkspacePaneLeaf(sourcePaneId)) return false
    if (!placeMovedWorkspacePane(source, targetPaneId, position, sourceParent, sourceIndex, targetParentBefore, targetIndexBefore)) return false
  }
  // 移动后源 pane 处于新位置，保持其激活态；布局变化会取消最大化
  activePaneId.value = sourcePaneId
  maximizedPaneId.value = null
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
  return true
}
// 摘除 source 之后的落位：center 互换 / 四向分割。
// sourceParent/targetParentBefore 为 detach 前记录的父 split 引用，用于判断是否已被压缩脱离树。
function placeMovedWorkspacePane(source, targetPaneId, position, sourceParent, sourceIndex, targetParentBefore, targetIndexBefore) {
  // 摘除后目标可能被压缩替换，但 leaf 对象本身仍在树中，按 id 重新定位
  const targetAfter = findWorkspacePaneById(workspacePaneTree.value, targetPaneId)
  if (!targetAfter) {
    // 理论上不会发生（摘除 source 不会移除 target）；兜底把 source 放回根
    workspacePaneTree.value = { type: 'split', direction: 'row', ratio: 0.5, children: [workspacePaneTree.value, source] }
    return true
  }
  if (position !== 'center') {
    if (!insertWorkspacePaneBeside(source, targetPaneId, position)) return false
    // 插入后新 split 可能与其父 split 同向（如三 pane 场景：根为 row，插入 source 后又套一层
    // row split），此时把新 split 展开合并进父 split，消除冗余嵌套层级（对齐 VS Code 行为）。
    const newParent = findWorkspacePaneParent(workspacePaneTree.value, targetPaneId)
    if (newParent && newParent.type === 'split') {
      const findParentOf = (node, child) => {
        if (!node || node.type === 'leaf') return null
        if ((node.children || []).includes(child)) return node
        for (const c of node.children || []) {
          const found = findParentOf(c, child)
          if (found) return found
        }
        return null
      }
      const grandParent = findParentOf(workspacePaneTree.value, newParent)
      if (grandParent && grandParent.type === 'split' && grandParent.direction === newParent.direction) {
        const idx = grandParent.children.indexOf(newParent)
        if (idx >= 0) grandParent.children.splice(idx, 1, ...newParent.children)
      }
    }
    return true
  }
  // 异父 center：source 放到 target 原位，target 放回 source 原位。
  // 两个父 split 都按 detach 前的引用记录；若某个父 split 已被压缩脱离树，
  // 则退化为把对应 leaf 插到另一侧，保证两个 leaf 都不丢失。
  const targetParentAlive = !!targetParentBefore && targetIndexBefore >= 0 && isNodeInTree(workspacePaneTree.value, targetParentBefore)
  if (!targetParentAlive) {
    // 目标父 split 已脱离树（理论上不会发生）：退化为把 source 插到目标右侧
    return insertWorkspacePaneBeside(source, targetPaneId, 'right')
  }
  targetParentBefore.children.splice(targetIndexBefore, 1, source)
  const sourceParentAlive = !!sourceParent && sourceIndex >= 0 && isNodeInTree(workspacePaneTree.value, sourceParent)
  if (sourceParentAlive) {
    sourceParent.children.splice(Math.min(sourceIndex, sourceParent.children.length), 0, targetAfter)
    return true
  }
  // 源父 split 已压缩：把 target 插到 source 右侧
  if (!insertWorkspacePaneBeside(targetAfter, source.id, 'right')) {
    // 兜底：插入失败时把 source 放回 target 原位，避免丢失
    targetParentBefore.children.splice(targetIndexBefore, 1, targetAfter)
    return false
  }
  return true
}
// ===== tab 拖出/并入（C 方案）=====
// 判定两种 pane 是否「同类」，仅同类才允许 tab 并入：
// session tab 只能并入 session pane，file tab 只能并入 file pane。
function isSameTabPaneKind(pane, kind) {
  if (!pane || pane.type !== 'leaf') return false
  if (kind === 'session') return pane.view === 'session'
  if (kind === 'file') return pane.view === 'file'
  if (kind === 'terminal') return pane.view === 'terminal'
  return false
}
// 从源 pane 移除一个 tab（session 或 file）。返回是否成功。
// 源 pane 若因此变空（session 无 tab / file 无 tab），则降级为 empty。
function removeTabFromPane(sourcePane, kind, payload) {
  if (!sourcePane) return false
  if (kind === 'session') {
    const panelId = payload.panelId
    if (!panelId) return false
    const ids = paneSessionPanelIds(sourcePane)
    const idx = ids.indexOf(panelId)
    if (idx < 0) return false
    ids.splice(idx, 1)
    if (sourcePane.activeSessionPanelId === panelId) {
      sourcePane.activeSessionPanelId = ids.length > 0 ? ids[Math.min(idx, ids.length - 1)] : null
    }
    if (ids.length === 0) {
      sourcePane.view = 'empty'
      sourcePane.sessionPanelIds = []
      sourcePane.activeSessionPanelId = null
      sourcePane.sessionPanelId = null
      sourcePane.agentId = null
    } else {
      syncPaneSessionPanelId(sourcePane)
    }
    return true
  }
  if (kind === 'file') {
    const path = payload.path
    if (!path) return false
    const paths = workspacePaneTabs().get(sourcePane.id)
    if (!paths) return false
    const idx = paths.indexOf(path)
    if (idx < 0) return false
    paths.splice(idx, 1)
    workspacePaneTabsVersion().value += 1
    // 源 pane 绑定的正是被移走的文件：切到剩余 tab（或清空绑定）
    if (workspaceViewPanes().get(sourcePane.id) === path) {
      const nextPath = paths.length > 0 ? paths[Math.min(idx, paths.length - 1)] : null
      syncPaneViewPath(sourcePane.id, nextPath)
    }
    if (paths.length === 0) {
      sourcePane.view = 'empty'
    }
    return true
  }
  if (kind === 'terminal') {
    const terminalId = payload.terminalId
    if (!terminalId) return false
    const ids = paneTerminalTabs.get(sourcePane.id)
    if (!ids) return false
    const idx = ids.indexOf(terminalId)
    if (idx < 0) return false
    ids.splice(idx, 1)
    paneTerminalTabsVersion.value += 1
    const remaining = ids.slice()
    const wasActive = paneActiveTerminalIdOf(sourcePane.id) === terminalId
    // 源 pane 的激活项指向被移走的终端：切到剩余标签（或清空）
    if (wasActive) {
      const next = remaining.length > 0 ? remaining[Math.min(idx, remaining.length - 1)] : null
      setPaneActiveTerminalId(sourcePane.id, next)
      sourcePane.terminalId = next
      sourcePane.content = next ? { terminalId: next } : null
    }
    // ⚠ 终端本身不销毁：它只是换了承载它的 pane（同一终端绝不能被两个 pane 同时渲染）。
    if (remaining.length === 0) {
      sourcePane.view = 'empty'
      sourcePane.terminalId = null
      sourcePane.content = null
      setPaneActiveTerminalId(sourcePane.id, null)
    }
    return true
  }
  return false
}
// 把源 pane 的某个 tab 拆成新 pane：在源 pane 的 position 侧分割出新 leaf 承载该 tab。
// 仅支持多实例类型（session / file）。返回新 pane 的 id，失败返回 null。
function detachTabToNewPane(sourcePaneId, kind, payload, position = 'right') {
  if (windowWidth.value <= 768) return null
  const source = findWorkspacePaneById(workspacePaneTree.value, sourcePaneId)
  if (!source) return null
  if (!isSameTabPaneKind(source, kind)) return null
  const pos = ['left', 'right', 'up', 'down'].includes(position) ? position : 'right'
  // 先构造新 leaf 并插入，再从源 pane 移除 tab（保证失败时源 pane 不被破坏）
  let newLeaf
  if (kind === 'terminal') {
    const terminalId = payload.terminalId
    if (!terminalId) return null
    if (!(paneTerminalTabs.get(source.id) || []).includes(terminalId)) return null
    newLeaf = createWorkspacePaneLeaf('terminal')
  } else if (kind === 'session') {
    const panelId = payload.panelId
    if (!panelId) return null
    if (!paneSessionPanelIds(source).includes(panelId)) return null
    newLeaf = createWorkspacePaneLeaf('session', panelId, source.agentId || null)
  } else {
    const path = payload.path
    if (!path) return null
    const paths = workspacePaneTabs().get(source.id)
    if (!paths || !paths.includes(path)) return null
    newLeaf = createWorkspacePaneLeaf('file')
  }
  if (!insertWorkspacePaneBeside(newLeaf, sourcePaneId, pos)) return null
  // 终端标签迁移到新 pane：必须在 removeTabFromPane 之前登记归属，
  // 否则源 pane 被移空降级为 empty 时，removeTabFromPane 会按「已无标签」清掉 terminalId，
  // 而那一刻新 pane 还没登记，标签会变成无人承载的孤儿（从标签栏消失）。
  if (kind === 'terminal') {
    paneTerminalTabs.set(newLeaf.id, [payload.terminalId])
    paneTerminalTabsVersion.value += 1
    setTerminalPaneOf(payload.terminalId, newLeaf.id)
  }
  // 插入成功后再从源 pane 移除该 tab
  if (!removeTabFromPane(source, kind, payload)) {
    // 理论上不会发生（前面已校验存在）；兜底回滚新 leaf
    detachWorkspacePaneLeaf(newLeaf.id)
    return null
  }
  if (kind === 'file') {
    const path = payload.path
    workspacePaneTabs().set(newLeaf.id, [path])
    workspacePaneTabsVersion().value += 1
    syncPaneViewPath(newLeaf.id, path)
  } else if (kind === 'terminal') {
    const terminalId = payload.terminalId
    setPaneActiveTerminalId(newLeaf.id, terminalId)
    newLeaf.terminalId = terminalId
    newLeaf.content = { terminalId }
  }
  activePaneId.value = newLeaf.id
  maximizedPaneId.value = null
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
  return newLeaf.id
}
// 把源 pane 的某个 tab 并入目标 pane（仅同类或空 pane）。返回是否成功。
function moveTabToPane(sourcePaneId, targetPaneId, kind, payload) {
  if (!sourcePaneId || !targetPaneId || sourcePaneId === targetPaneId) return false
  const source = findWorkspacePaneById(workspacePaneTree.value, sourcePaneId)
  const target = findWorkspacePaneById(workspacePaneTree.value, targetPaneId)
  if (!source || !target) return false
  // 源必须是同类 pane；目标可以是同类 pane，也可以是空 pane（拖入后转为对应类型）
  if (!isSameTabPaneKind(source, kind)) return false
  const targetIsEmpty = target.type === 'leaf' && target.view === 'empty'
  if (!isSameTabPaneKind(target, kind) && !targetIsEmpty) return false
  if (kind === 'session') {
    const panelId = payload.panelId
    if (!panelId) return false
    if (!paneSessionPanelIds(source).includes(panelId)) return false
    // 目标已承载该 panel：忽略（去重）
    if (paneSessionPanelIds(target).includes(panelId)) return false
    if (!removeTabFromPane(source, kind, payload)) return false
    // 空 pane 转为 session pane 后再放入
    if (targetIsEmpty) {
      target.view = 'session'
      target.sessionPanelIds = []
      target.activeSessionPanelId = null
      target.sessionPanelId = null
      target.agentId = null
    }
    addSessionTabToPane(target, panelId)
    activateSessionTabInPane(target, panelId)
  } else if (kind === 'file') {
    const path = payload.path
    if (!path) return false
    const paths = workspacePaneTabs().get(source.id)
    if (!paths || !paths.includes(path)) return false
    if (!removeTabFromPane(source, kind, payload)) return false
    // 空 pane 转为 file pane 后再放入
    if (targetIsEmpty) target.view = 'file'
    const targetPaths = workspacePaneTabs().get(target.id) || []
    if (!targetPaths.includes(path)) {
      targetPaths.push(path)
      workspacePaneTabs().set(target.id, targetPaths)
      workspacePaneTabsVersion().value += 1
    }
    syncPaneViewPath(target.id, path)
  } else if (kind === 'terminal') {
    const terminalId = payload.terminalId
    if (!terminalId) return false
    const ids = paneTerminalTabs.get(source.id)
    if (!ids || !ids.includes(terminalId)) return false
    // 目标已承载该终端：忽略（同一终端只能被一个 pane 渲染）
    if ((paneTerminalTabs.get(target.id) || []).includes(terminalId)) return false
    // 空 pane 先转为 terminal pane（必须在 removeTabFromPane 之前完成：
    // 源 pane 被移空时会降级为 empty 并清掉 terminalId，若目标尚未就绪，标签会变成孤儿）
    if (targetIsEmpty) {
      target.view = 'terminal'
      target.terminalId = null
      target.content = null
    }
    addTerminalTabToPane(target.id, terminalId)
    setPaneActiveTerminalId(target.id, terminalId)
    target.terminalId = terminalId
    target.content = { terminalId }
    if (!removeTabFromPane(source, kind, payload)) {
      // 兜底回滚（前面已校验存在，理论上不会发生）
      removeTerminalTabFromPane(target.id, terminalId)
      target.terminalId = null
      target.content = null
      setPaneActiveTerminalId(target.id, null)
      return false
    }
  } else {
    return false
  }
  activePaneId.value = targetPaneId
  persistWorkspacePaneLayout()
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
  return true
}
// 终端进程已死（terminal_closed 事件 / 恢复时 attach 失败）：把承载该终端的 pane 降级为空。
// 若该 pane 是唯一 leaf（未分割），降级后只剩一个空 leaf，persist 会直接删除持久化记录，
// 下次刷新不会再把已死的终端恢复出来。
function closePaneForTerminal(terminalId) {
  if (!terminalId) return
  // ⚠️ 这里绝不能「降级 pane」。
  // terminal pane 现在是标签页模式：一个 pane 同时承载多个终端标签，leaf.terminalId 只是
  // 「当前激活终端」。某个终端 exit（terminal_closed）时若把 pane 降级为 empty，
  // 整个标签栏连同其它还活着的终端会一起消失 —— 即「一个标签 exit，整个面板被销毁」。
  // 正确语义：只把该 pane 的激活项切到其它存活终端；仅当该 pane 已无任何终端可显示时才降级。
  const tree = workspacePaneTree.value
  if (!tree) return
  const hitIds = []
  const walk = (n) => {
    if (!n) return
    if (n.type === 'leaf') {
      if (n.view === 'terminal' && (
        n.terminalId === terminalId
        || n.content?.terminalId === terminalId
        || paneActiveTerminalIdOf(n.id) === terminalId
      )) {
        hitIds.push(n.id)
      }
      return
    }
    ;(n.children || []).forEach(walk)
  }
  walk(tree)
  if (hitIds.length === 0) return
  // 该终端已死：先从所有 pane 的标签列表里剔除，避免标签栏残留死标签
  pruneTerminalTabEverywhere(terminalId)
  for (const id of hitIds) {
    const leaf = findWorkspacePaneById(workspacePaneTree.value, id)
    if (!leaf) continue
    // 优先切到「本 pane 自己标签列表里」仍存活的终端（多实例：各 pane 标签互不共享）；
    // 优先回到用户上次选中的标签，而不是列表第一个（避免一个后台终端 exit 就把视图跳走）
    const ownTabs = paneTerminalTabsOf(id).filter(t => t.terminal_id !== terminalId)
    const preferred = panePreferredTerminalIdOf(id)
    const next = ownTabs.find(t => t.terminal_id === preferred) || ownTabs[0] || null
    if (next) {
      leaf.terminalId = next.terminal_id
      leaf.content = { terminalId: next.terminal_id }
      setPaneActiveTerminalId(id, next.terminal_id)
      setPanePreferredTerminalId(id, next.terminal_id)
      continue
    }
    // 本 pane 已无终端可显示：降级为空 pane（此时标签栏本就为空，降级不损失信息）
    leaf.view = 'empty'
    leaf.agentId = null
    leaf.sessionPanelId = null
    leaf.terminalId = null
    leaf.content = null
    paneTerminalTabs.delete(id)
    setPaneActiveTerminalId(id, null)
    setPanePreferredTerminalId(id, null)
  }
  paneTerminalTabsVersion.value += 1
  persistWorkspacePaneLayout()
}

// 终端 pane 的「标签归属」：paneId -> [terminal_id]。
// 终端面板支持多实例：每个 terminal pane 各自维护自己的标签列表，互不共享
// （与 file pane 的 workspacePaneTabs 同构）。此 Map 是响应式的（reactive），
// 模板读 paneTerminalTabs(pane.id) 即可随增删自动重渲染。
// 不持久化：终端会话本身由后端持有，刷新后由 restoreTerminalSessions 重新拉取，
// 各 pane 的归属在恢复时按 leaf.terminalId 重建（见 adoptTerminalTabsForPane）。
const paneTerminalTabs = reactive(new Map())
// 版本号：Map 的增删（非值修改）不一定被模板追踪，变更后 +1 强制重算
const paneTerminalTabsVersion = ref(0)
// 每个 terminal pane 自己的「激活终端」：paneId -> terminal_id。
// 为什么不能直接用 leaf.terminalId：leaf.terminalId 参与布局持久化，每次切换标签都会触发
// persistWorkspacePaneLayout（序列化整棵树 + 写 localStorage），而持久化本身又会触发
// workspacePaneTree 的 deep watch（补登记标签 / 清理补建标记），形成「切标签 → 写盘 → watch
// → 再渲染」的放大回路；分屏时两个 pane 交替写入更易把主线程拖住（表现为「一分割就卡死」）。
// 因此运行时激活项放在这个不参与持久化的 Map 里，只在必要时（分割 / 关闭 / 恢复）同步到 leaf。
const paneActiveTerminal = reactive(new Map())
const paneActiveTerminalVersion = ref(0)
// 每个 terminal pane 的「用户显式选中的标签」：paneId -> terminal_id。
// 与 paneActiveTerminal 的区别：paneActiveTerminal 是「当前渲染的终端」，会随会话消失被清空；
// 这里记录的是「用户点名要哪个标签」，即使该终端暂时不在 terminalSessions 里（刷新恢复中 /
// 刚 detach 完）也保留，用于刷新后精确恢复用户选中的标签，而不是回退到列表第一个。
const panePreferredTerminal = reactive(new Map())
const panePreferredTerminalVersion = ref(0)
function panePreferredTerminalIdOf(paneId) {
  void panePreferredTerminalVersion.value
  return panePreferredTerminal.get(paneId) || null
}
function setPanePreferredTerminalId(paneId, terminalId) {
  if (!paneId) return
  if (terminalId) panePreferredTerminal.set(paneId, terminalId)
  else panePreferredTerminal.delete(paneId)
  panePreferredTerminalVersion.value += 1
}
function paneActiveTerminalIdOf(paneId) {
  void paneActiveTerminalVersion.value
  return paneActiveTerminal.get(paneId) || null
}
function setPaneActiveTerminalId(paneId, terminalId) {
  if (!paneId) return
  if (terminalId) paneActiveTerminal.set(paneId, terminalId)
  else paneActiveTerminal.delete(paneId)
  paneActiveTerminalVersion.value += 1
}
// 读取某 pane 的终端标签列表（按全局会话顺序过滤，保证标签顺序稳定）
function paneTerminalTabsOf(paneId) {
  // 依赖版本号，确保 Map 增删后模板重算
  void paneTerminalTabsVersion.value
  const ids = paneTerminalTabs.get(paneId)
  if (!ids || ids.length === 0) return []
  const list = terminalSessions().value || []
  return ids.map(id => list.find(t => t.terminal_id === id)).filter(Boolean)
}
// 读取某 pane 的终端标签 id 列表（不按 terminalSessions 过滤）。
// 用于「持久化 / 恢复」：关闭标签后会话已从 terminalSessions 移除，但标签归属仍需保留，
// 否则刷新后无法把该终端恢复到原来的 pane（只能靠「同步」手工拉回）。
function paneTerminalTabIds(paneId) {
  void paneTerminalTabsVersion.value
  const ids = paneTerminalTabs.get(paneId)
  return Array.isArray(ids) ? ids.slice() : []
}
// 按「持久化的标签 id 列表」重建某 pane 的标签归属（刷新恢复专用）。
// 注意：此时 terminalSessions 可能还没恢复（restoreTerminalSessions 是异步的），
// 所以这里**不按存活过滤**——标签是唯一实体，先登记归属，等会话恢复后自然显示；
// 真正已死的终端会由 onTerminalUnavailable → downgradeTerminalPanes 剔除。
// 激活项优先沿用 persistedActiveId，否则取第一个标签。
function adoptTerminalTabsForPane(paneId, terminalIds, persistedActiveId = null) {
  if (!paneId || !Array.isArray(terminalIds)) return
  const ids = terminalIds.filter(id => typeof id === 'string' && id)
  if (ids.length === 0) return
  paneTerminalTabs.set(paneId, ids.slice())
  paneTerminalTabsVersion.value += 1
  // 激活项优先级：持久化的 activeId（布局里记录的）→ 用户上次显式选中的标签 → 列表第一个
  const preferred = panePreferredTerminalIdOf(paneId)
  const active = (persistedActiveId && ids.includes(persistedActiveId))
    ? persistedActiveId
    : ((preferred && ids.includes(preferred)) ? preferred : ids[0])
  setPaneActiveTerminalId(paneId, active)
  const leaf = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (leaf) {
    leaf.terminalId = active
    leaf.content = { terminalId: active }
  }
}
// 记录「标签当前落在哪个 pane」（terminal_id -> paneId）。
// tab 是唯一实体、pane 只是容器：关闭标签 / 换 pane 承载时都更新这里，
// 「同步」据此把后端存活但前端未承载的标签放回它原来的 pane。
const terminalPaneOf = reactive(new Map())
function setTerminalPaneOf(terminalId, paneId) {
  if (!terminalId) return
  if (paneId) terminalPaneOf.set(terminalId, paneId)
  else terminalPaneOf.delete(terminalId)
}
function terminalPaneOfId(terminalId) {
  return terminalId ? (terminalPaneOf.get(terminalId) || null) : null
}
// 把某个终端登记到某 pane 的标签列表（幂等，已存在则忽略）
function addTerminalTabToPane(paneId, terminalId) {
  if (!paneId || !terminalId) return
  setTerminalPaneOf(terminalId, paneId)
  const ids = paneTerminalTabs.get(paneId)
  if (!ids) {
    paneTerminalTabs.set(paneId, [terminalId])
    paneTerminalTabsVersion.value += 1
    return
  }
  if (ids.includes(terminalId)) return
  ids.push(terminalId)
  paneTerminalTabsVersion.value += 1
}
// 从某 pane 的标签列表移除终端（关闭标签 / 终端 exit 时调用）
function removeTerminalTabFromPane(paneId, terminalId) {
  const ids = paneTerminalTabs.get(paneId)
  if (!ids) return
  const idx = ids.indexOf(terminalId)
  if (idx < 0) return
  ids.splice(idx, 1)
  paneTerminalTabsVersion.value += 1
  // 标签被关闭：它不再被任何 pane 承载，但「原来在哪个 pane」要记住，
  // 这样「同步」能把后端仍存活的它放回原处（tab 唯一，pane 只是容器）。
  // 因此这里**不清** terminalPaneOf 记录。
}
// 终端会话消失后，把它从所有 pane 的标签列表里剔除（防止残留死标签）
function pruneTerminalTabEverywhere(terminalId) {
  if (!terminalId) return
  for (const ids of paneTerminalTabs.values()) {
    const idx = ids.indexOf(terminalId)
    if (idx >= 0) ids.splice(idx, 1)
  }
  paneTerminalTabsVersion.value += 1
}
// 初始化新分割出的 terminal pane 的标签列表（空）。
// 注意：绝不复制原 pane 的标签 —— 同一终端只能被一个 pane 承载，复制会让两个 pane
// 同时渲染同一 terminal 的 host（互相覆盖 hostEl → 反复 dispose/重建 → 卡死），
// 且新 pane 会凭空多出「原终端」标签。新 pane 只承载它自己新建的终端。
function seedTerminalTabsForSplit(sourcePaneId, newPaneId) {
  paneTerminalTabs.set(newPaneId, [])
  paneTerminalTabsVersion.value += 1
}

function findFirstWorkspacePaneId(node) {
  if (!node) return null
  if (node.type === 'leaf') return node.id
  for (const child of node.children || []) {
    const found = findFirstWorkspacePaneId(child)
    if (found) return found
  }
  return null
}
// 收起所有分割，回到单个 file leaf（切到 chat/terminal 或需要重置时调用）
function collapseWorkspacePanes() {
  const leaf = createWorkspacePaneLeaf('file')
  workspacePaneTree.value = leaf
  activePaneId.value = leaf.id
  maximizedPaneId.value = null
  // 收起分割：回到全局标签栏，清空各 pane 的独立列表
  workspacePaneTabs().clear()
  workspacePaneTabsVersion().value += 1
  // 收起分割：释放所有 diff pane 的独立实例
  disposeAllDiffEditors()()
}

// ===== 阶段2：左侧点击路由到「激活 pane」=====
// 设计：每个 leaf 持有自己的 view（'file' | 'session'）与 sessionPanelId。
// 左侧点击（文件树 / Agent 列表 / 搜索结果）在已分割时改写「激活 pane」的 view，
// 未分割时走原有 workspaceMainView 路径（保证零回归）。
// 约束：同一个 sessionPanelId 不允许同时出现在两个 pane 中（终端 host 单例，会争抢），
// 因此路由到 session 时会先把其他 pane 上相同的 sessionPanelId 清空。

// 找出除 exceptPaneId 之外、正在承载指定 sessionPanelId 的 leaf（用于去重）。
// 兼容多 tab：session leaf 的 sessionPanelIds 列表中包含该 panel id 即视为承载。
function findWorkspacePaneBySessionPanelId(sessionPanelId, exceptPaneId = null) {
  if (!sessionPanelId) return null
  let found = null
  const walk = (node) => {
    if (!node || found) return
    if (node.type === 'leaf') {
      if (node.id !== exceptPaneId && node.view === 'session' && paneSessionPanelIds(node).includes(sessionPanelId)) {
        found = node
      }
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return found
}

// ===== session 多 tab 辅助函数 =====
// 获取 session leaf 承载的所有 panel id 列表（兼容单 tab 的 sessionPanelId 字段）。
function paneSessionPanelIds(pane) {
  if (!pane || pane.view !== 'session') return []
  if (Array.isArray(pane.sessionPanelIds)) return pane.sessionPanelIds
  return pane.sessionPanelId ? [pane.sessionPanelId] : []
}
// 获取 session leaf 当前激活的 panel id（兼容单 tab：回退到 sessionPanelId）。
function paneActiveSessionPanelId(pane) {
  if (!pane || pane.view !== 'session') return null
  if (pane.activeSessionPanelId && paneSessionPanelIds(pane).includes(pane.activeSessionPanelId)) {
    return pane.activeSessionPanelId
  }
  return paneSessionPanelIds(pane)[0] || null
}
// 同步兼容字段：sessionPanelId 始终指向当前激活的 tab（单 tab 语义下与旧代码一致）。
function syncPaneSessionPanelId(pane) {
  if (!pane || pane.view !== 'session') return
  pane.sessionPanelId = paneActiveSessionPanelId(pane)
}
// 在 session leaf 中追加一个 tab（panel id）。返回是否成功。
function addSessionTabToPane(pane, sessionPanelId) {
  if (!pane || pane.view !== 'session' || !sessionPanelId) return false
  if (!Array.isArray(pane.sessionPanelIds)) {
    pane.sessionPanelIds = pane.sessionPanelId ? [pane.sessionPanelId] : []
  }
  if (!pane.sessionPanelIds.includes(sessionPanelId)) {
    pane.sessionPanelIds.push(sessionPanelId)
  }
  pane.activeSessionPanelId = sessionPanelId
  syncPaneSessionPanelId(pane)
  persistWorkspacePaneLayout()
  return true
}
// 激活 session leaf 中的某个 tab（panel id）。返回是否成功。
function activateSessionTabInPane(pane, sessionPanelId) {
  if (!pane || pane.view !== 'session' || !sessionPanelId) return false
  if (!paneSessionPanelIds(pane).includes(sessionPanelId)) return false
  pane.activeSessionPanelId = sessionPanelId
  syncPaneSessionPanelId(pane)
  persistWorkspacePaneLayout()
  return true
}
// 关闭 session leaf 中的某个 tab（panel id）。若关闭的是激活 tab，自动切换到相邻 tab；
// 全部关闭后把 pane 清成 empty。返回是否成功。
function closeSessionTabInPane(pane, sessionPanelId) {
  if (!pane || pane.view !== 'session' || !sessionPanelId) return false
  const ids = paneSessionPanelIds(pane)
  const idx = ids.indexOf(sessionPanelId)
  if (idx < 0) return false
  ids.splice(idx, 1)
  if (pane.activeSessionPanelId === sessionPanelId) {
    pane.activeSessionPanelId = ids.length > 0 ? ids[Math.min(idx, ids.length - 1)] : null
  }
  if (ids.length === 0) {
    // 全部 tab 关闭：pane 清成 empty
    pane.view = 'empty'
    pane.sessionPanelIds = []
    pane.activeSessionPanelId = null
    pane.sessionPanelId = null
    pane.agentId = null
  } else {
    syncPaneSessionPanelId(pane)
  }
  persistWorkspacePaneLayout()
  return true
}

// 找出除 exceptPaneId 之外、正在承载指定 view 的 leaf。
// host 单例：chat 同一时刻只允许一个 pane 承载，切换前需先卸载旧的；
// terminal 已支持多实例，调用方（ensurePaneForView / setActivePaneViewForPane）不再对 terminal 使用本函数做去重。
function findWorkspacePaneByView(view, exceptPaneId = null) {
  let found = null
  const walk = (node) => {
    if (!node || found) return
    if (node.type === 'leaf') {
      if (node.id !== exceptPaneId && node.view === view) found = node
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return found
}
// 找出正在承载指定 Agent 的「文件编辑器」pane（view==='file' 且记录了该 agent_id）。
// 用于 editor_open_file：Agent 打开文件时应复用其已有的编辑器面板，而非覆盖当前会话区域。
function findAgentFilePane(agentId) {
  if (!agentId) return null
  let found = null
  const walk = (node) => {
    if (!node || found) return
    if (node.type === 'leaf') {
      if (node.view === 'file' && node.agentId === agentId) found = node
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return found
}

// 为 editor_open_file 定位目标编辑器 pane，返回其 paneId（并确保它被激活且为 file 视图）：
// 1) 该 Agent 已有文件编辑器面板 → 复用它（激活）；
// 2) 当前激活 pane 已是 file 视图 → 直接复用它（记录 agentId）；
// 3) 否则分割当前面板，在新 file 面板中打开（保留当前会话/聊天/终端不被覆盖）。
function ensureAgentEditorPane(agentId) {
  const existing = findAgentFilePane(agentId)
  if (existing) {
    activateWorkspacePane(existing.id)
    return existing.id
  }
  // 已统一为 pane 树：activePane 就是当前激活区域（未分割时即唯一 leaf），
  // 只有当前确实是「文件视图」才直接复用；否则（会话/聊天/终端）需分割出新面板，避免覆盖。
  const isFileView = activePane.value && activePane.value.view === 'file'
  if (isFileView) {
    const cur = activePane.value
    if (cur) {
      cur.agentId = agentId
      return cur.id
    }
  }
  splitWorkspacePane(findLargestWorkspacePaneId(), computeSplitDirection())
  const newPane = activePane.value
  if (newPane) {
    newPane.view = 'file'
    newPane.agentId = agentId
    return newPane.id
  }
  return null
}

// 判断某个 pane 是否可视为「空区域」（点击侧边文件时优先在空区域原地创建编辑器）：
// - view === 'empty'：显式空 pane；
// - view === 'file' 但未绑定任何文件：新分割出的空 file pane / 刚打开编辑器（标题显示「空区域」）。
function isPaneEmptyForFileOpen(pane) {
  if (!pane) return false
  if (pane.view === 'empty') return true
  if (pane.view === 'file') {
    return !workspaceViewPanes().has(pane.id) && !(pane.id === activePaneId.value && activeWorkspaceTabPath.value)
  }
  return false
}
// 找出第一个可视为「空区域」的 pane（深度优先）：
// 既包含 view === 'empty'，也包含 view === 'file' 但未绑定文件的空 pane。
// 用于「打开 Agent 时优先利用空白区域」：仅按 view === 'empty' 查找会漏掉
// 关闭文件后遗留的空 file pane，导致空白区域未被利用。
function findEmptyWorkspacePane(exceptPaneId = null) {
  let found = null
  const walk = (node) => {
    if (!node || found) return
    if (node.type === 'leaf') {
      if (node.id !== exceptPaneId && isPaneEmptyForFileOpen(node)) found = node
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return found
}
// 找出「已打开的编辑器面板」：优先该 Agent 的 file pane，其次任意 file pane。
// 用于点击侧边文件时复用已有编辑器面板，而非覆盖当前会话/聊天/终端区域。
function findAnyFilePane(agentId) {
  if (agentId) {
    const agentPane = findAgentFilePane(agentId)
    if (agentPane) return agentPane
  }
  let found = null
  const walk = (node) => {
    if (!node || found) return
    if (node.type === 'leaf') {
      if (node.view === 'file') found = node
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(workspacePaneTree.value)
  return found
}

// 为「点击侧边文件打开」定位目标编辑器 pane（返回 paneId）：
// 1) 当前活动区域为空 → 直接在当前区域创建编辑器（不分割）；
// 2) 否则找已打开的编辑器面板 → 复用它（不打扰当前活动区域）；
// 3) 否则分割当前区域，在新 pane 创建编辑器。
// 已统一为 pane 树：未分割时 activePane 就是唯一 leaf，逻辑与已分割一致。
function ensureEditorPaneForFileOpen(agentId) {
  const active = activePane.value
  // 1. 当前活动区域为空 → 在当前区域创建编辑器
  if (isPaneEmptyForFileOpen(active)) {
    active.view = 'file'
    if (agentId) active.agentId = agentId
    activateWorkspacePane(active.id)
    return active.id
  }
  // 2. 找已打开的编辑器面板 → 复用
  const filePane = findAnyFilePane(agentId)
  if (filePane) {
    activateWorkspacePane(filePane.id)
    return filePane.id
  }
  // 3. 分割当前区域创建编辑器
  splitWorkspacePane(findLargestWorkspacePaneId(), computeSplitDirection())
  const newPane = activePane.value
  if (newPane) {
    newPane.view = 'file'
    if (agentId) newPane.agentId = agentId
    return newPane.id
  }
  return null
}
// workspaceMainView 派生自 leaf.view，故直接改写唯一 leaf 的 view 即可。
function setMainViewOnLeaf(view, sessionPanelId = null) {
  const root = workspacePaneTree.value
  if (root && root.type === 'leaf') {
    root.view = view
    root.sessionPanelId = view === 'session' ? sessionPanelId : null
    if (view === 'session') {
      root.sessionPanelIds = sessionPanelId ? [sessionPanelId] : []
      root.activeSessionPanelId = sessionPanelId || null
    } else {
      root.sessionPanelIds = []
      root.activeSessionPanelId = null
    }
  }
}

// 为「打开面板视图」定位目标 pane（返回 paneId；未分割且原地打开时返回 null）：
// 1) 当前活动区域为空 → 直接在当前区域创建（不分割）；
// 2) 已存在承载该视图的 pane（chat / terminal 复用、session 按 panel 复用）→ 激活它；
//    terminal 复用已有 pane（标签页模式），分屏新 pane 只由显式分割操作创建；
// 3) 否则分割当前区域，在新 pane 承载目标视图。
function ensurePaneForView(view, sessionPanelId, direction) {
  // 2. 已存在承载该视图的 pane → 复用（chat host 单例、session 按 panel 复用、
  //    插件 pane 视图按 plugin-pane:<id> 单例复用）。
  //    terminal 也复用：这是「打开终端视图」的入口（新建终端 / 切到终端视图），
  //    语义是「把当前已有终端显示出来」，必须复用已有 terminal pane 走标签页模式，
  //    绝不能在此分割出新 pane —— 否则每次新建终端都会多切一个 pane，导致无限分割/卡死。
  //    分屏终端的新 pane 只由显式的分割操作（splitTerminalPane / 分割按钮）创建。
  if (view === 'chat' || view === 'terminal') {
    const existing = findWorkspacePaneByView(view)
    if (existing) {
      activateWorkspacePane(existing.id)
      return existing.id
    }
  } else if (view === 'session' && sessionPanelId) {
    const existing = findWorkspacePaneBySessionPanelId(sessionPanelId)
    if (existing) {
      activateWorkspacePane(existing.id)
      return existing.id
    }
  } else if (view === 'diff') {
    // diff 每个 pane 一个独立实例（无 host 单例约束）：已存在 diff pane 则复用，避免覆盖当前区域。
    const existing = findWorkspacePaneByView('diff')
    if (existing) {
      activateWorkspacePane(existing.id)
      return existing.id
    }
  } else if (isPluginPaneView(view)) {
    // 插件 pane 视图：host 单例（同 plugin-pane:<id> 至多一个 pane 承载），已存在则复用
    const existing = findWorkspacePaneByView(view)
    if (existing) {
      activateWorkspacePane(existing.id)
      return existing.id
    }
  } else if (view === 'preview') {
    // 预览 pane：全局单例（Markdown / 图片预览共用同一个停靠区域），已存在则复用
    const existing = findWorkspacePaneByView('preview')
    if (existing) {
      activateWorkspacePane(existing.id)
      return existing.id
    }
  }
  // 已统一为 pane 树：未分割时 activePane 就是唯一 leaf，逻辑与已分割一致。
  const active = activePane.value
  // 1. 当前活动区域为空 → 在当前区域创建
  if (isPaneEmptyForFileOpen(active)) {
    setActivePaneViewForPane(active, view, sessionPanelId)
    activateWorkspacePane(active.id)
    return active.id
  }
  // 3. 分割当前区域创建
  splitWorkspacePane(findLargestWorkspacePaneId(), direction || computeSplitDirection())
  const newPane = activePane.value
  if (newPane) {
    setActivePaneViewForPane(newPane, view, sessionPanelId)
    return newPane.id
  }
  return null
}

// 把「激活 pane」的视图切换为 view（file / session / chat / terminal / diff）。
// 已统一为 pane 树：activePane 就是当前激活区域（未分割时即唯一 leaf）。
function setActivePaneView(view, sessionPanelId = null) {
  const pane = activePane.value
  if (!pane) return false
  return setActivePaneViewForPane(pane, view, sessionPanelId)
}

// 把「指定 pane」的视图切换为 view（file / session / chat / terminal / diff / empty）。
// 与 setActivePaneView 的区别：作用于传入的 pane，而非当前激活 pane（用于「收起」时定位承载 host 的 pane）。
function setActivePaneViewForPane(pane, view, sessionPanelId = null) {
  if (!pane) return false
  if (view === 'session') {
    if (!sessionPanelId) return false
    // 同一 panel 不允许同时被两个 pane 承载：清掉其他 pane 上的相同 panel
    const duplicated = findWorkspacePaneBySessionPanelId(sessionPanelId, pane.id)
    if (duplicated) {
      duplicated.view = 'empty'
      duplicated.sessionPanelId = null
      duplicated.sessionPanelIds = []
      duplicated.activeSessionPanelId = null
      duplicated.agentId = null
    }
    // 需求：Panel 一律落在「激活 pane」里（不再重定向到其他空闲 file pane）。
    // 多 tab：若 pane 已是 session 视图，则把新 panel 作为 tab 追加（不关闭旧 panel）；
    // 否则把 pane 切换为 session 视图并承载该 panel。
    if (pane.view === 'session') {
      addSessionTabToPane(pane, sessionPanelId)
      // 追加 tab 后同步激活状态（activePanelId / switchAgent）
      activateSessionTabInPane(pane, sessionPanelId)
      return true
    }
    // 非 session pane：切换为 session 视图，初始化多 tab 字段
    pane.view = 'session'
    pane.sessionPanelIds = [sessionPanelId]
    pane.activeSessionPanelId = sessionPanelId
    pane.sessionPanelId = sessionPanelId
    pane.agentId = null
    persistWorkspacePaneLayout()
    return true
  } else if (view === 'chat') {
    // host 单例：先卸载其他 pane 上同类型的承载，再交给激活 pane。
    // terminal 不在此列：分屏终端允许多个 pane 同时承载终端，互不干扰。
    const duplicated = findWorkspacePaneByView(view, pane.id)
    if (duplicated) {
      duplicated.view = 'empty'
      duplicated.sessionPanelId = null
      duplicated.sessionPanelIds = []
      duplicated.activeSessionPanelId = null
      duplicated.agentId = null
    }
  }
  // 从 diff 切走时释放该 pane 的 diff 实例（diff 数据一并清空）
  if (pane.view === 'diff' && view !== 'diff') {
    disposeDiffEditorForPane()(pane.id)
    pane.diff = null
  }
  // 从 preview 切走时通知宿主清掉停靠记录（预览内容随之关闭）
  if (pane.view === 'preview' && view !== 'preview') {
    notifyPreviewPaneClosed(pane.id)
  }
  // 从 terminal 切走时释放该 pane 绑定的终端：pane 不再承载它，终端会从标签栏消失
  // （且 leaf.terminalId 残留会让下次切回时误判「已绑定」）。
  // 与「关闭 pane」语义一致：仅 detach（不 kill 后端进程），终端进程继续存活，可用「同步」重新拉回。
  // ⚠️ 例外：切到 'terminal' 自身（新建终端后 showWorkspaceHostView('terminal') 会把承载 pane
  // 重新置为 terminal 视图）绝不能释放 —— 否则刚创建的终端会被立刻关掉，表现为「一新建就没标签」。
  // 该分支已由下面的 view !== 'terminal' 条件排除，此处保持显式判断以免后续改动误伤。
  if (pane.view === 'terminal' && view !== 'terminal') {
    // 释放本 pane 的全部终端（标签页模式下一个 pane 可能承载多个终端）：
    // 只看 leaf.terminalId 会漏掉非激活标签，它们会继续占着后端进程且从标签栏消失。
    const leaving = new Set(paneTerminalTabsOf(pane.id).map(t => t.terminal_id))
    if (pane.terminalId) leaving.add(pane.terminalId)
    const activeLeaving = paneActiveTerminalIdOf(pane.id)
    if (activeLeaving) leaving.add(activeLeaving)
    pane.terminalId = null
    paneTerminalTabs.delete(pane.id)
    paneTerminalTabsVersion.value += 1
    setPaneActiveTerminalId(pane.id, null)
    setPanePreferredTerminalId(pane.id, null)
    for (const terminalId of leaving) {
      // 仅 detach：切走视图不杀后端进程，终端仍可被「同步」重新拉回。
      try { closeTerminal()?.(terminalId) } catch (e) { console.warn('[workspace-pane] close terminal for pane view switch failed:', e) }
    }
  }
  pane.view = view
  pane.sessionPanelId = view === 'session' ? sessionPanelId : null
  // 非 session 视图：清空多 tab 字段，避免残留脏数据（sessionPanelIds 只在 session 视图有效）
  if (view !== 'session') {
    pane.sessionPanelIds = []
    pane.activeSessionPanelId = null
  }
  persistWorkspacePaneLayout()
  // 切换激活 pane 的内容类型后，Monaco 容器可能被替换/移除，需要重建视图
  nextTick(() => {
    remountMonacoEditor()
    layoutGitDiffEditor()()
  })
  return true
}

// pane 标题：file 显示当前文件名（仅激活 pane，因为 Monaco 单实例只渲染激活 pane），
// session 显示 Agent 名（找不到时回退到通用文案）
function getWorkspacePaneTitle(pane) {
  if (!pane) return ''
  if (pane.view === 'empty') return '空区域'
  if (pane.view === 'chat') return '聊天室'
  if (pane.view === 'terminal') return '终端'
  if (isPluginPaneView(pane.view)) {
    // 插件 pane 视图：优先用 App 侧按插件上报的动态标题（getter 注入，内部二次求值），
    // 其次取插件声明的静态 title，最后回退通用文案。
    const dynamic =
      typeof resolvePluginPaneDynamicTitle === 'function' ? resolvePluginPaneDynamicTitle(pane) : ''
    if (dynamic) return dynamic
    return pluginPaneTitle(pane.view) || '插件面板'
  }
  if (pane.view === 'diff') {
    const path = pane.diff?.filePath
    return path ? `diff: ${path.split('/').pop() || path}` : 'diff'
  }
  if (pane.view === 'preview') {
    // 预览 pane：标题由 App 侧按当前预览内容生成（getPreviewPaneTitle），未提供时回退通用文案
    return (typeof previewPaneTitle === 'function' && previewPaneTitle(pane)) || '预览'
  }
  if (pane.view === 'session') {
    const panel = panels().value.find(p => p.id === paneActiveSessionPanelId(pane))
    const agent = panel ? getPanelAgent()(panel) : null
    return agent ? (agent.name || agent.agent_id) : '会话'
  }
  // 每个 file pane 都有独立编辑器实例，标题固定为「编辑器」（具体文件名见 pane 内的标签栏）
  const panePath = workspaceViewPanes().get(pane.id) || (pane.id === activePaneId.value ? activeWorkspaceTabPath.value : null)
  if (panePath) return '编辑器'
  // 文件视图但未绑定任何文件（如刚打开编辑器、或分割出的空 pane）：
  // 内容区是空占位符，标题也应显示「空区域」，与 view='empty' 的语义保持一致。
  return '空区域'
}

// pane 状态文案（原顶部工具栏的状态提示，现随 pane 标题栏展示）：
// 只对 file pane 有意义——取该 pane 自己绑定的文件对应的标签状态。
function getWorkspacePaneStatus(pane) {
  if (!pane || pane.view !== 'file') return ''
  const path = workspaceViewPanes().get(pane.id) || (pane.id === activePaneId.value ? activeWorkspaceTabPath.value : null)
  if (!path) return ''
  const tab = getWorkspaceTabByPath(path)
  if (!tab) return ''
  if (tab.loading) return '加载中...'
  if (tab.error) return tab.error
  return tab.isDirty ? '未保存修改' : '已保存'
}

// 非激活 file pane 的只读预览文本：取当前激活文件的内容，截断到合理长度，
// 避免大文件把 DOM 撑爆（只读快照仅用于「让用户看到内容还在」，不追求完整）。
const EDITOR_PANE_PREVIEW_MAX_CHARS = 20000
function getWorkspacePreviewText() {
  const path = activeWorkspaceTabPath.value
  if (!path) return ''
  const modelData = editorModels.get(path)
  const content = modelData?.content ?? activeWorkspaceTab().value?.content ?? ''
  if (content.length <= EDITOR_PANE_PREVIEW_MAX_CHARS) return content
  return `${content.slice(0, EDITOR_PANE_PREVIEW_MAX_CHARS)}\n\n…（预览已截断，激活后可查看完整内容）`
}

// pane 承载的 Panel 对象（session leaf 用；多 tab 时取当前激活的 tab）
function getPanePanel(pane) {
  if (!pane || pane.view !== 'session') return null
  const activeId = paneActiveSessionPanelId(pane)
  if (!activeId) return null
  return panels().value.find(p => p.id === activeId) || null
}

// pane 是否应被视为「激活」（用于 SessionPanel 的 active 态）
function isPaneActive(pane) {
  return !!pane && pane.id === activePaneId.value
}
// 拖拽分隔条调整比例（限 0.15~0.85）
// 说明：split 节点是 workspacePaneTree 内的可变对象，拖拽时直接改它的 ratio，
// 由 Vue 的深层响应式驱动重渲染；拖拽期间不调用 layout()，结束后才重排一次，避免尺寸震荡。
// 多子项 split（>=3，同向合并产生）：模板按等分渲染，拖拽时改写 split.sizes（各子项占比），
// 只调整分隔条两侧的相邻两项，其余保持不变。
let workspacePaneResizeContext = null
const workspacePaneResizing = ref(false)
// 多子项 split 的等分占比（与 WorkspacePaneTree 的 childStyle 保持一致）
function getSplitSizes(splitNode) {
  const count = (splitNode.children || []).length
  if (Array.isArray(splitNode.sizes) && splitNode.sizes.length === count) return splitNode.sizes.slice()
  return new Array(count).fill(1 / count)
}
function startWorkspacePaneResize(event, splitNode) {
  if (windowWidth.value <= 768) return
  const containerEl = event.currentTarget?.parentElement
  const rect = containerEl?.getBoundingClientRect?.() || { width: 0, height: 0 }
  const containerSize = splitNode.direction === 'row' ? rect.width : rect.height
  if (!containerSize) return
  const multi = (splitNode.children || []).length > 2
  workspacePaneResizeContext = {
    splitNode,
    direction: splitNode.direction,
    startPos: splitNode.direction === 'row' ? event.clientX : event.clientY,
    startRatio: splitNode.ratio,
    containerSize,
    multi,
    // 多子项：记录拖拽起点时各子项占比，以及分隔条左侧子项下标
    startSizes: multi ? getSplitSizes(splitNode) : null,
    dividerIndex: multi ? Number(event.currentTarget?.dataset?.dividerIndex) : -1,
  }
  workspacePaneResizing.value = true
  document.addEventListener('mousemove', onWorkspacePaneResize)
  document.addEventListener('mouseup', stopWorkspacePaneResize)
  event.preventDefault()
  event.stopPropagation()
}
function onWorkspacePaneResize(event) {
  const ctx = workspacePaneResizeContext
  if (!ctx) return
  const current = ctx.direction === 'row' ? event.clientX : event.clientY
  const delta = current - ctx.startPos
  if (ctx.multi && ctx.startSizes) {
    // 只调整分隔条两侧相邻两项：左侧增加 delta，右侧减少 delta（占比按容器尺寸换算）
    const i = ctx.dividerIndex
    if (i < 0 || i + 1 >= ctx.startSizes.length) return
    const deltaRatio = delta / ctx.containerSize
    const pair = ctx.startSizes[i] + ctx.startSizes[i + 1]
    const minSize = 0.05
    let left = ctx.startSizes[i] + deltaRatio
    left = Math.max(minSize, Math.min(pair - minSize, left))
    const sizes = ctx.startSizes.slice()
    sizes[i] = left
    sizes[i + 1] = pair - left
    ctx.splitNode.sizes = sizes
    return
  }
  const nextRatio = ctx.startRatio + delta / ctx.containerSize
  ctx.splitNode.ratio = clamp(nextRatio, EDITOR_PANE_MIN_RATIO, EDITOR_PANE_MAX_RATIO)
}
function stopWorkspacePaneResize() {
  const wasActive = !!workspacePaneResizeContext
  workspacePaneResizeContext = null
  workspacePaneResizing.value = false
  document.removeEventListener('mousemove', onWorkspacePaneResize)
  document.removeEventListener('mouseup', stopWorkspacePaneResize)
  if (wasActive) {
    persistWorkspacePaneLayout()
    nextTick(() => {
      layoutMonacoEditor()
      layoutGitDiffEditor()()
    })
  }
}

// ===== 阶段4：布局持久化（localStorage）+ 合法性校验 =====
// 设计：把 workspacePaneTree 序列化到 localStorage；刷新后恢复。
// 任何解析/校验失败都回退到默认单 leaf，绝不因脏数据导致白屏。
const EDITOR_PANE_LAYOUT_KEY = 'jarvis_workspace_pane_layout'

// 递归校验并规范化一个节点；非法返回 null（调用方据此回退）
// 说明：leaf 上允许携带 content 字段（各视图的内容恢复信息，见 persistWorkspacePaneLayout），
// 该字段仅用于「刷新后恢复内容」，不参与渲染；恢复完成后由 restoreWorkspacePaneContents 移除。
function sanitizeWorkspacePaneNode(raw) {
  if (!raw || typeof raw !== 'object') return null
  if (raw.type === 'split') {
    if (raw.direction !== 'row' && raw.direction !== 'column') return null
    if (!Array.isArray(raw.children) || raw.children.length < 2) return null
    const children = raw.children.map(sanitizeWorkspacePaneNode)
    if (children.some(child => !child)) return null
    let ratio = Number(raw.ratio)
    if (!Number.isFinite(ratio)) ratio = 0.5
    ratio = clamp(ratio, EDITOR_PANE_MIN_RATIO, EDITOR_PANE_MAX_RATIO)
    // 折叠信息：side 必须是合法子项下标，size 必须是有限数并 clamp 到合法比例区间；
    // 非法则丢弃折叠信息（回退展开态），绝不因脏数据导致白屏或 0 尺寸布局。
    let collapsed = null
    if (raw.collapsed && typeof raw.collapsed === 'object') {
      const side = Number(raw.collapsed.side)
      if (Number.isInteger(side) && side >= 0 && side < children.length) {
        let size = Number(raw.collapsed.size)
        if (!Number.isFinite(size)) size = 0.5
        collapsed = { side, size: clamp(size, EDITOR_PANE_MIN_RATIO, EDITOR_PANE_MAX_RATIO) }
        // 多子项：折叠前尺寸以 sizes 记录，合法则一并保留
        if (children.length > 2 && Array.isArray(raw.collapsed.sizes) && raw.collapsed.sizes.length === children.length) {
          const sizes = raw.collapsed.sizes.map(Number)
          if (sizes.every(s => Number.isFinite(s) && s > 0)) collapsed.sizes = sizes
        }
      }
    }
    const node = { type: 'split', direction: raw.direction, ratio, children }
    // 多子项 split 的占比：仅当长度与子项数一致且均为正数时保留，否则渲染层回退等分
    if (children.length > 2 && Array.isArray(raw.sizes) && raw.sizes.length === children.length) {
      const sizes = raw.sizes.map(Number)
      if (sizes.every(s => Number.isFinite(s) && s > 0)) node.sizes = sizes
    }
    if (collapsed) node.collapsed = collapsed
    return node
  }
  if (raw.type === 'leaf') {
    const validViews = ['file', 'session', 'chat', 'terminal', 'diff', 'preview', 'empty']
    // 插件 pane 视图：view 形如 plugin-pane:<id>，格式合法即保留（插件未安装时由渲染层降级）
    const isPluginPane = typeof raw.view === 'string' && raw.view.startsWith('plugin-pane:')
    if (!validViews.includes(raw.view) && !isPluginPane) return null
    if (typeof raw.id !== 'string' || !raw.id) return null
    const content = raw.content && typeof raw.content === 'object' ? raw.content : null
    if (raw.view === 'diff') {
      // diff 内容恢复信息：commitHash + filePath（最小信息，diff 文本不持久化）+ agentId（工作目录来源）。
      // 合法则保留 diff 视图，恢复时重新拉取；非法（如 commit 已失效）降级为空 pane，
      // 而不是 file pane，避免误导用户以为是文件区域。
      if (content && typeof content.commitHash === 'string' && content.commitHash
        && typeof content.filePath === 'string' && content.filePath) {
        const agentId = typeof content.agentId === 'string' && content.agentId ? content.agentId : null
        return { type: 'leaf', id: raw.id, view: 'diff', sessionPanelId: null, agentId, content: { commitHash: content.commitHash, filePath: content.filePath, agentId } }
      }
      return { type: 'leaf', id: raw.id, view: 'empty', sessionPanelId: null, agentId: null, content: null }
    }
    if (raw.view === 'session') {
      // 校验持久化的 agentId 列表（用于刷新后重建 panel）；sessionPanelId 是刷新前的
      // panel id，刷新后 panels 重建必然失效，故不再据此校验（由 restoreWorkspacePaneContents
      // 按 agentId 重建 panel 后回填）。无 agentId 时回退为 file leaf（保持旧行为）。
      // 多 tab（version 3）：content.agentIds 记录该 pane 的所有 Agent 会话。
      const agentIds = Array.isArray(content?.agentIds)
        ? content.agentIds.filter(a => typeof a === 'string' && a)
        : (content && typeof content.agentId === 'string' && content.agentId ? [content.agentId] : [])
      if (agentIds.length > 0) {
        return { type: 'leaf', id: raw.id, view: 'session', sessionPanelId: null, agentId: agentIds[0], content: { agentIds } }
      }
      return { type: 'leaf', id: raw.id, view: 'file', sessionPanelId: null, agentId: null, content: null }
    }
    if (raw.view === 'file') {
      // 文件编辑器 pane：持久化打开的文件列表（tabs）、当前绑定文件（activePath）与 agentId（文件系统来源）。
      let tabs = Array.isArray(content?.tabs) ? content.tabs.filter(t => typeof t === 'string' && t) : []
      const activePath = typeof content?.activePath === 'string' && content.activePath ? content.activePath : null
      const agentId = typeof content?.agentId === 'string' && content.agentId ? content.agentId : null
      return { type: 'leaf', id: raw.id, view: 'file', sessionPanelId: null, agentId, content: { tabs, activePath, agentId } }
    }
    if (raw.view === 'terminal') {
      // 终端 pane：持久化终端会话 id（刷新后由 restoreTerminalSessions 恢复的会话列表中匹配）。
      const terminalId = typeof content?.terminalId === 'string' && content.terminalId ? content.terminalId : null
      const leaf = { type: 'leaf', id: raw.id, view: 'terminal', sessionPanelId: null, agentId: null, content: terminalId ? { terminalId } : null }
      // 同时回填运行时字段 leaf.terminalId：渲染层（TerminalPanel 的 pinnedTerminalId）与
      // 持久化（serialize 只读 leaf.terminalId）都依赖它。若只留 content，恢复后 leaf.terminalId
      // 为 null，pane 会被误判为「未绑定终端」而自动补建，刷新后凭空多出终端。
      if (terminalId) leaf.terminalId = terminalId
      return leaf
    }
    if (raw.view === 'preview') {
      // 预览 pane：只恢复「预览类型」（markdown / image / pdf），不恢复具体内容
      // （Markdown HTML、图片 data URL 与 PDF base64 体积大且随文件变化，刷新后由用户重新触发预览）。
      const kind = ['image', 'pdf'].includes(content?.previewKind) ? content.previewKind : 'markdown'
      const leaf = { type: 'leaf', id: raw.id, view: 'preview', sessionPanelId: null, agentId: null, content: { previewKind: kind } }
      // 同时回填运行时字段 leaf.previewKind：与 terminal 的 leaf.terminalId 同理 ——
      // 序列化（serializeWorkspacePaneTree）读的是 leaf.previewKind，而 content 只在恢复期
      // 存在（restoreWorkspacePaneContents 结束即清空），只留 content 会让刷新后预览类型
      // 永远落回 'markdown'（PDF / 图片停靠态丢失）。
      leaf.previewKind = kind
      return leaf
    }
    // chat / empty：无内容恢复信息
    return { type: 'leaf', id: raw.id, view: raw.view, sessionPanelId: null, agentId: null, content: null }
  }
  return null
}

// 校验整棵树：必须是合法节点，且 leaf 数 >= 1；chat 至多一个（host 单例约束），
// terminal 允许多个（分屏终端：每个 pane 独立承载一个终端实例），
// 插件 pane 视图（plugin-pane:<id>）同 id 至多一个。
function sanitizeWorkspacePaneTree(raw) {
  const node = sanitizeWorkspacePaneNode(raw)
  if (!node) return null
  const leafIds = new Set()
  const viewCount = { chat: 0 }
  const pluginPaneCount = new Map()
  let valid = true
  const walk = (n) => {
    if (!valid || !n) return
    if (n.type === 'leaf') {
      if (leafIds.has(n.id)) { valid = false; return }
      leafIds.add(n.id)
      if (n.view === 'chat') {
        viewCount[n.view] += 1
        if (viewCount[n.view] > 1) { valid = false; return }
      }
      if (typeof n.view === 'string' && n.view.startsWith('plugin-pane:')) {
        pluginPaneCount.set(n.view, (pluginPaneCount.get(n.view) || 0) + 1)
        if (pluginPaneCount.get(n.view) > 1) { valid = false; return }
      }
      return
    }
    ;(n.children || []).forEach(walk)
  }
  walk(node)
  if (!valid || leafIds.size < 1) return null
  return node
}

// 同步 workspacePaneSeq，避免恢复后新建 leaf 的 id 与已有 id 冲突
function syncWorkspacePaneSeq(tree) {
  let maxSeq = 0
  const walk = (n) => {
    if (!n) return
    if (n.type === 'leaf') {
      const m = /^pane-(\d+)$/.exec(n.id)
      if (m) maxSeq = Math.max(maxSeq, parseInt(m[1], 10))
      return
    }
    ;(n.children || []).forEach(walk)
  }
  walk(tree)
  workspacePaneSeq = Math.max(workspacePaneSeq, maxSeq)
}
// 从持久化数据恢复布局后，把「恢复出来的 leaf 对象」重新挂到响应式树上。
// 原因：restoreWorkspacePaneLayout 在 onMounted 里执行，若此时 workspacePaneTree 仍是
// 初始的默认 leaf（未被任何响应式副作用读取过，Vue 3.5 的响应式对象惰性转换），
// 直接赋值 workspacePaneTree.value = tree 会让这棵树**永远不是响应式对象**：
// 之后 splitWorkspacePane 往 children 里 splice 新 leaf 不会触发任何渲染，
// 界面上看不到新 pane，而 activePaneId 已指向它 —— 表现为「点了分屏整页无响应」。
// 这里做一次「写回自身」的赋值：值变化（新对象）→ 触发响应式系统的深度转换，保证树一定被代理。
function reattachRestoredPaneTree(tree) {
  if (!tree || typeof tree !== 'object') return
  workspacePaneTree.value = null
  workspacePaneTree.value = tree
}
// 分割许可：splitWorkspacePane 的移动端保护用的是「windowWidth 或 DOM 实测宽度 < 768」。
// 但 DOM 尺寸在首帧/布局未完成时可能为 0，导致桌面端点分屏被静默拒绝（表现为「点了没反应」）。
// 一旦布局恢复完成（restoreWorkspacePaneLayout）或窗口宽度明确 > 768，即视为允许分割。
let workspacePaneSplitAllowed = false

// 写入 localStorage（失败静默，不影响功能）
function persistWorkspacePaneLayout() {
  try {
    const tree = workspacePaneTree.value
    // 未分割时默认不写（等价于清空），避免把默认态持久化成「已分割」的错觉；
    // 例外：唯一 leaf 是 session 且承载了会话（多 tab 或单 tab）时仍写入，
    // 否则刷新后会话 tab 会丢失（Issue #287 多 tab 需在刷新后恢复）。
    if (!tree) return
    const singleSessionLeaf = workspacePaneCount.value <= 1 && tree.type === 'leaf' && tree.view === 'session'
    if (workspacePaneCount.value <= 1 && !singleSessionLeaf) {
      localStorage.removeItem(EDITOR_PANE_LAYOUT_KEY)
      return
    }
    // version 3：除布局外，每个 leaf 额外携带 content（各视图的内容恢复信息）；
    // session leaf 的 content 记录多 tab 的 agentIds 列表（旧版单 agentId 兼容迁移）。
    const payload = {
      version: 3,
      activePaneId: activePaneId.value,
      tree: serializeWorkspacePaneTree(tree),
      // 每个 terminal pane 的标签归属（多 tab）：leaf.content 只记「激活终端」，
      // 不记整份标签列表，刷新后非激活标签会全部丢失（表现为「只恢复了第一个 pane 的标签」）。
      terminalTabs: serializePaneTerminalTabs(tree),
    }
    localStorage.setItem(EDITOR_PANE_LAYOUT_KEY, JSON.stringify(payload))
  } catch (e) {
    // 忽略：localStorage 不可用（隐私模式 / 配额满）时静默降级
  }
}

// 序列化 pane 树：为每个 leaf 附加 content 字段（内容恢复信息），供刷新后恢复
function serializeWorkspacePaneTree(tree) {
  const clone = (node) => {
    if (!node) return node
    if (node.type === 'split') {
      // 折叠信息随布局持久化：collapsed = { side, size }（size 为折叠前的 ratio）
      const out = { type: 'split', direction: node.direction, ratio: node.ratio, children: node.children.map(clone) }
      // 多子项 split 的占比随布局持久化（缺省等分）
      if (Array.isArray(node.sizes) && node.sizes.length === node.children.length) {
        out.sizes = node.sizes.slice()
      }
      if (node.collapsed && Number.isInteger(node.collapsed.side) && node.collapsed.side >= 0 && node.collapsed.side < node.children.length) {
        const collapsed = { side: node.collapsed.side }
        if (Array.isArray(node.collapsed.sizes) && node.collapsed.sizes.length === node.children.length) {
          collapsed.sizes = node.collapsed.sizes.slice()
        } else {
          collapsed.size = node.collapsed.size
        }
        out.collapsed = collapsed
      }
      return out
    }
    // leaf：按视图提取内容恢复信息（不序列化运行时状态如 diff 文本、Monaco 实例）
    let content = null
    if (node.view === 'session') {
      // 多 tab：记录该 pane 承载的所有 Agent 会话（agentIds），供刷新后重建
      const agentIds = paneSessionPanelIds(node)
        .map(id => panels().value.find(p => p.id === id)?.agentId)
        .filter(a => typeof a === 'string' && a)
      content = { agentIds }
    } else if (node.view === 'file') {
      content = {
        tabs: workspacePaneTabs().get(node.id) || [],
        activePath: workspaceViewPanes().get(node.id) || null,
        agentId: node.agentId || null,
      }
    } else if (node.view === 'diff') {
      content = node.diff ? { commitHash: node.diff.commitHash || null, filePath: node.diff.filePath || null, agentId: node.agentId || null } : null
    } else if (node.view === 'terminal') {
      // 只持久化本 pane 自己绑定的终端 id（leaf.terminalId 在 terminal_created 回包后写入）。
      // 禁止兜底全局 activeTerminalId：分屏终端下新 pane 在回包前 terminalId 为 null，
      // 兜底会把「另一个 pane 的终端 id」写进本 pane，刷新后两个 pane 指向同一会话，
      // 两个 TerminalPanel 争抢同一 hostEl → setHostRef 互相覆盖 → 无限递归更新卡死页面。
      content = { terminalId: node.terminalId || null }
    } else if (node.view === 'preview') {
      // 预览 pane：只记录预览类型，刷新后由 App 侧决定是否重新打开预览
      content = { previewKind: ['image', 'pdf'].includes(node.previewKind) ? node.previewKind : 'markdown' }
    }
    return { type: 'leaf', id: node.id, view: node.view, sessionPanelId: node.sessionPanelId, agentId: node.agentId, content }
  }
  return clone(tree)
}
// 序列化终端标签归属。
// 语义：tab（terminal_id）是唯一实体，pane 只是「当前承载它的容器」，二者不是强绑定关系。
// 因此持久化的是「标签清单 + 每个标签当前落在哪个 pane」，而不是「pane 拥有哪些标签」：
//   { tabs: [terminalId...], activeId, paneOf: { [terminalId]: paneId } }
// 恢复时按 paneOf 把标签放回原 pane；pane 已不存在 / 已不是 terminal 视图的标签
// 交给「同步」按后端存活列表重新分配，绝不因为 pane 消失而丢掉标签。
function serializePaneTerminalTabs(tree) {
  const tabs = []
  const paneOf = {}
  let activeId = null
  const walk = (node) => {
    if (!node) return
    if (node.type !== 'leaf') {
      ;(node.children || []).forEach(walk)
      return
    }
    if (node.view !== 'terminal') return
    const ids = paneTerminalTabIds(node.id)
    for (const id of ids) {
      if (tabs.includes(id)) continue // 同一标签只属于一个 pane（唯一性兜底）
      tabs.push(id)
      paneOf[id] = node.id
    }
    const paneActive = paneActiveTerminalIdOf(node.id) || node.terminalId || null
    if (!activeId && paneActive && ids.includes(paneActive)) activeId = paneActive
  }
  walk(tree)
  if (tabs.length === 0) return null
  return { tabs, activeId, paneOf }
}
// 从 localStorage 恢复（setup 阶段调用）；失败回退默认单 leaf
function restoreWorkspacePaneLayout() {
  let raw = null
  try {
    raw = localStorage.getItem(EDITOR_PANE_LAYOUT_KEY)
  } catch (e) {
    return
  }
  if (!raw) return
  let parsed = null
  try {
    parsed = JSON.parse(raw)
  } catch (e) {
    try { localStorage.removeItem(EDITOR_PANE_LAYOUT_KEY) } catch (e2) {}
    return
  }
  const tree = sanitizeWorkspacePaneTree(parsed && parsed.tree)
  if (!tree) {
    try { localStorage.removeItem(EDITOR_PANE_LAYOUT_KEY) } catch (e) {}
    return
  }
  workspacePaneTree.value = tree
  syncWorkspacePaneSeq(tree)
  // 保证恢复后的树是响应式对象（见 reattachRestoredPaneTree 注释：否则后续分割不触发渲染）
  reattachRestoredPaneTree(tree)
  // 恢复后的树一定已渲染（DOM 尺寸可测），此前未分割时 splitWorkspacePane 会走
  // 「DOM 尺寸 < 768 则拒绝分割」的移动端保护；这里显式放行，避免宽度探测误判导致点分屏无反应。
  workspacePaneSplitAllowed = true
  const wantActive = parsed && parsed.activePaneId
  activePaneId.value = findWorkspacePaneById(tree, wantActive)
    ? wantActive
    : findFirstWorkspacePaneId(tree)
  // 终端标签归属（多 tab）随布局持久化：恢复时把每个 terminal pane 的标签列表重建出来。
  // 必须在树挂上之后做（adoptTerminalTabsForPane 需要按 id 定位 leaf 回填 terminalId）。
  // 此时 terminalSessions 可能还没恢复（restoreTerminalSessions 是异步的），
  // adopt 只登记「当前已存在」的会话，剩下的由后续同步（syncTerminalsIntoPane）补齐。
  restorePersistedTerminalTabs(parsed)
}
// 从持久化数据重建终端标签归属（刷新恢复 / 布局恢复共用）。
// 数据形如 { tabs: [terminalId...], activeId, paneOf: { [terminalId]: paneId } }。
// 语义：tab 唯一，pane 只是容器 —— 按 paneOf 把每个标签放回它原来的 pane；
// pane 已不存在 / 已不是 terminal 视图的标签不丢弃，留给「同步」按后端存活列表重新分配。
function restorePersistedTerminalTabs(parsed) {
  const info = parsed && parsed.terminalTabs
  if (!info || typeof info !== 'object') return
  const tabs = Array.isArray(info.tabs) ? info.tabs.filter(id => typeof id === 'string' && id) : []
  if (tabs.length === 0) return
  const paneOf = info.paneOf && typeof info.paneOf === 'object' ? info.paneOf : {}
  const activeId = typeof info.activeId === 'string' ? info.activeId : null
  // 按 pane 分组（保持持久化顺序）
  const byPane = new Map()
  for (const terminalId of tabs) {
    const paneId = paneOf[terminalId]
    if (!paneId) continue
    const leaf = findWorkspacePaneById(workspacePaneTree.value, paneId)
    if (!leaf || leaf.view !== 'terminal') continue
    if (!byPane.has(paneId)) byPane.set(paneId, [])
    byPane.get(paneId).push(terminalId)
  }
  for (const [paneId, ids] of byPane) {
    // 激活项只对「它所在的那个 pane」有意义
    adoptTerminalTabsForPane(paneId, ids, ids.includes(activeId) ? activeId : null)
  }
}

// 终端已不可用（进程已死 / 所属 daemon 节点已离线）：把承载该终端的 pane 降级为空 pane。
// 由 useTerminal.restoreTerminalSessions 在 attach 失败时通知，避免 pane 停在 terminal
// 视图却等不到会话（反复兜底拉取 / 创建无后端支撑的 XTerm 导致页面卡死）。
function downgradeTerminalPanes(terminalId) {
  const tree = workspacePaneTree.value
  if (!tree || !terminalId) return
  const hitIds = []
  const walk = (n) => {
    if (!n) return
    if (n.type === 'leaf') {
      // 兼容两种来源：内容恢复期 leaf.content.terminalId，或运行时 leaf.terminalId
      if (n.view === 'terminal' && (
        n.content?.terminalId === terminalId
        || n.terminalId === terminalId
        || paneActiveTerminalIdOf(n.id) === terminalId
      )) {
        hitIds.push(n.id)
      }
      return
    }
    ;(n.children || []).forEach(walk)
  }
  walk(tree)
  if (hitIds.length === 0) return
  for (const id of hitIds) {
    const leaf = findWorkspacePaneById(workspacePaneTree.value, id)
    if (!leaf) continue
    leaf.view = 'empty'
    leaf.agentId = null
    leaf.sessionPanelId = null
    leaf.terminalId = null
    leaf.content = null
    setPaneActiveTerminalId(id, null)
  }
  if (activeTerminalId().value === terminalId) {
    activeTerminalId().value = null
  }
  console.warn('[workspace-pane] terminal unavailable, downgraded panes:', hitIds)
  persistWorkspacePaneLayout()
}

// 终端 pane 降级判定：终端会话已不存在（进程已死 / 所属节点已离线 / 恢复超时）。
// 保留 terminal 视图会让 TerminalPanel 渲染出没有后端支撑的 XTerm（输入无响应、
// 反复兜底拉取），必须降级为空 pane。返回是否发生了降级。
function downgradeTerminalPaneIfMissing(leaf, terminalId) {
  if (!leaf || leaf.view !== 'terminal') return false
  if (terminalId && terminalSessions().value.some(t => t.terminal_id === terminalId)) return false
  leaf.view = 'empty'
  leaf.agentId = null
  leaf.sessionPanelId = null
  leaf.terminalId = null
  leaf.content = null
  console.warn('[workspace-pane] terminal session missing, downgraded pane:', leaf.id, terminalId)
  return true
}

// ===== 阶段 B：恢复每个 pane 的内容（session 会话 / 文件 / diff / terminal） =====
// 在 agentList 首次就绪后调用（socket 已连、agentList 已加载、restoreTerminalSessions 已执行）。
// 幂等：只执行一次；无法恢复的 leaf 降级为空 pane（与 Issue #82 补充说明一致）。
let workspacePaneContentsRestored = false
// 订阅终端不可用事件（restoreTerminalSessions 内 attach 失败时触发）
// 订阅动作在 useWorkspacePane 顶部完成（依赖可能存在性判断，见 onTerminalUnavailable 包装处）。
// 内容恢复的前置条件：网关已连接（鉴权能力就绪）且 Agent 列表非空。
// 两者缺一都不得恢复——否则 session pane 会因找不到 Agent 被误降级为空 pane，
// 且 leaf.content 被一次性清空后不再重试。
function canRestoreWorkspacePaneContents() {
  if (typeof socket === 'function' && !socket().value) return false
  return agentList().value.length > 0
}
async function restoreWorkspacePaneContents() {
  if (workspacePaneContentsRestored) return
  // 前置条件未满足时提前返回，且不消耗一次性标志（等条件就绪后再触发）。
  if (!canRestoreWorkspacePaneContents()) return
  const tree = workspacePaneTree.value
  if (!tree) return
  workspacePaneContentsRestored = true
  // 此刻 useTerminal 已执行完毕，getter 可安全求值：完成 onTerminalUnavailable 订阅。
  ensureTerminalUnavailableSubscribed()
  const leaves = []
  const walk = (n) => {
    if (!n) return
    if (n.type === 'leaf') leaves.push(n)
    else (n.children || []).forEach(walk)
  }
  walk(tree)
  for (const leaf of leaves) {
    const content = leaf.content
    if (!content) continue
    try {
      if (leaf.view === 'session' && (content.agentIds || content.agentId)) {
        // 多 tab：恢复该 pane 的所有 Agent 会话（agentIds）；旧版单 agentId 兼容迁移。
        const agentIds = Array.isArray(content.agentIds) ? content.agentIds : (content.agentId ? [content.agentId] : [])
        const restoredPanelIds = []
        let anyFailed = false
        for (const agentId of agentIds) {
          const agent = agentList().value.find(a => a.agent_id === agentId)
          if (!agent) {
            // Agent 已不存在：跳过该 tab
            anyFailed = true
            continue
          }
          // 复用已有 Panel（同一 Agent 只允许一个 Panel），否则新建
          let panel = panels().value.find(p => p.agentId === agent.agent_id)
          if (!panel) {
            panel = { id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, agentId: agent.agent_id }
            panels().value.push(panel)
          }
          restoredPanelIds.push(panel.id)
          if (!leaf.sessionPanelIds) leaf.sessionPanelIds = []
          if (!leaf.sessionPanelIds.includes(panel.id)) leaf.sessionPanelIds.push(panel.id)
          if (leaf.agentId === agent.agent_id) {
            // 第一个 agentId 视为激活 tab
            leaf.activeSessionPanelId = panel.id
            leaf.sessionPanelId = panel.id
          }
        }
        if (restoredPanelIds.length === 0) {
          // 所有 Agent 均已不存在：降级为空 pane
          leaf.view = 'empty'
          leaf.sessionPanelId = null
          leaf.sessionPanelIds = []
          leaf.activeSessionPanelId = null
          leaf.agentId = null
        } else {
          leaf.agentId = agentIds[0] || null
          // 激活第一个恢复的 tab（与持久化时 agentIds 顺序一致）
          leaf.activeSessionPanelId = restoredPanelIds[0]
          leaf.sessionPanelId = restoredPanelIds[0]
          activePanelId().value = restoredPanelIds[0]
          workspaceSessionPanelId().value = restoredPanelIds[0]
          const firstAgent = agentList().value.find(a => a.agent_id === agentIds[0])
          if (firstAgent) await switchAgent()(firstAgent)
        }
      } else if (leaf.view === 'file') {
        const tabs = content.tabs || []
        // 逐个打开到本 pane（先激活目标 pane，openWorkspaceFile 会登记到激活 pane 的标签列表）
        for (const path of tabs) {
          activateWorkspacePane(leaf.id)
          await openWorkspaceFile(path, content.agentId)
        }
        // 恢复当前绑定文件（activePath 在 tabs 中时激活它）
        if (content.activePath && tabs.includes(content.activePath)) {
          activateWorkspacePane(leaf.id)
          activateWorkspaceTab(content.activePath)
        }
      } else if (leaf.view === 'diff' && content.commitHash && content.filePath) {
        // 临时把 Git 目标切到该 Agent（确保 getGitWorkingDir 命中其工作目录），恢复后还原
        const savedGitAgentId = gitAgentId().value
        if (content.agentId) gitAgentId().value = content.agentId
        try {
          await loadDiffForPane()(leaf.id, content.commitHash, content.filePath)
        } finally {
          gitAgentId().value = savedGitAgentId
        }
        const pane = findWorkspacePaneById(workspacePaneTree.value, leaf.id)
        if (pane && pane.view === 'diff' && pane.diff && pane.diff.error) {
          // diff 拉取失败（如 commit 已失效）：降级为空 pane
          pane.view = 'empty'
          pane.diff = null
          pane.agentId = null
        }
      } else if (leaf.view === 'terminal') {
        // 终端标签归属已由 restorePersistedTerminalTabs 按「标签清单 + paneOf」重建
        // （见 restoreWorkspacePaneLayout），这里只负责「确认会话是否存活」：
        //   - 有存活标签：保持 terminal 视图，激活项沿用 adopt 的结果（不覆盖）；
        //   - 全部不存活：降级为空 pane（保留 paneOf 记录，供「同步」放回原处）。
        // 注意：不能只按 content.terminalId 判断 —— 它只记「激活的那一个」，
        // 非激活标签（多 tab）会被漏掉，表现为「只恢复了第一个 pane 的标签」。
        const tabIds = paneTerminalTabIds(leaf.id)
        const candidates = tabIds.length > 0
          ? tabIds
          : (content.terminalId ? [content.terminalId] : [])
        if (candidates.length === 0) continue
        const alive = () => candidates.filter(id => terminalSessions().value.some(t => t.terminal_id === id))
        let live = alive()
        if (live.length === 0) {
          // 兜底：再尝试拉取一次存活终端（可能 restoreTerminalSessions 尚未完成）。
          // 注意：restoreTerminalSessions 自身幂等（已恢复的会话会被跳过），但这里仍只兜底一次，
          // 避免「终端已死」时反复拉取形成请求风暴。
          await restoreTerminalSessions()()
          live = alive()
        }
        if (live.length > 0) {
          // 只在「当前激活终端」尚未确定时接管：分屏终端下多个 pane 各自绑定不同终端，
          // 逐个覆盖会让最后恢复的 pane 抢走激活态（标签页模式的高亮/焦点错乱）。
          if (!activeTerminalId().value) activeTerminalId().value = live[0]
          // 运行时激活项缺失时补一个（adopt 已设置过则不覆盖）
          if (!paneActiveTerminalIdOf(leaf.id)) setPaneActiveTerminalId(leaf.id, live[0])
          // 记录运行时归属，供 downgradeTerminalPanes 按 terminalId 定位（content 已清空后）
          leaf.terminalId = paneActiveTerminalIdOf(leaf.id) || live[0]
        } else {
          // 终端会话已不存在（进程已死 / 所属 daemon 节点已离线）：降级为空 pane，
          // 不能保留 terminal 视图，否则 TerminalPanel 仍会渲染 host 并创建空 XTerm。
          // 标签归属（paneOf）不清：后端若重新出现该终端，「同步」可放回原 pane。
          leaf.view = 'empty'
          leaf.agentId = null
          leaf.terminalId = null
          leaf.content = null
          paneTerminalTabs.delete(leaf.id)
          paneTerminalTabsVersion.value += 1
          setPaneActiveTerminalId(leaf.id, null)
        }
      } else if (leaf.view === 'preview') {
        // 预览 pane：内容（HTML / 图片）不持久化，但必须把「停靠记录」重新指向该 pane，
        // 否则预览既不显示浮窗（认为已停靠）也不渲染在 pane 里（宿主停靠记录为空）。
        notifyPreviewPaneRestored(leaf.id)
      }
    } catch (e) {
      console.warn('[workspace-pane] restore content failed for pane', leaf.id, e)
      // 恢复失败：降级为空 pane，避免残留半初始化状态
      leaf.view = 'empty'
      leaf.sessionPanelId = null
      leaf.agentId = null
      leaf.diff = null
    } finally {
      // 内容恢复信息用完即清，避免残留到运行时 leaf 上
      leaf.content = null
    }
  }
  // 确保当前 Agent 与激活 pane 一致（若激活 pane 是 session）
  const activeLeaf = findWorkspacePaneById(workspacePaneTree.value, activePaneId.value)
  if (activeLeaf && activeLeaf.view === 'session' && activeLeaf.sessionPanelId) {
    const panel = panels().value.find(p => p.id === activeLeaf.sessionPanelId)
    const agent = panel?.agentId ? agentList().value.find(a => a.agent_id === panel.agentId) : null
    if (agent) await switchAgent()(agent)
  }
  // 写回规范化后的布局（content 已清空）
  persistWorkspacePaneLayout()
}

// 每次 DOM 提交后（激活 pane / 分割树变化 / 标签变化）都重新补齐一次实例：
// Vue 在 patch 时可能清掉容器里「它不认识的」Monaco DOM，导致实例 DOM 脱离文档；
// 这里在 post flush 阶段检测并重建，保证每个 file pane 始终有可见的编辑器。
// 注意：immediate 首次触发发生在 setup 同步阶段，此时 useWorkspaceEditor 尚未执行，
// scheduleWorkspaceLayout 的 getter 求值会 TDZ（Cannot access before initialization）；
// 故首次触发用 nextTick 推迟到 setup 完成后（useWorkspaceEditor 已执行）再调度。
let firstWorkspaceLayoutRun = true
watch(
  [activePaneId, workspacePaneTree, () => workspaceTabs.value.length, activeWorkspaceTabPath],
  () => {
    if (firstWorkspaceLayoutRun) {
      firstWorkspaceLayoutRun = false
      nextTick(() => scheduleWorkspaceLayout())
    } else {
      scheduleWorkspaceLayout()
    }
  },
  { flush: 'post', immediate: true },
)
// 侧边栏视图 / 显隐 持久化：变化即写 localStorage（刷新后恢复上次停留的视图）。
watch([workspaceSidebarView, showWorkspaceSidebar], () => {
  persistWorkspaceSidebarView()
  persistWorkspaceSidebarVisible()
})
// 副侧边栏视图 / 显隐 持久化
watch([workspaceSecondarySidebarView, showWorkspaceSecondarySidebar], () => {
  persistWorkspaceSecondarySidebarView()
  persistWorkspaceSecondarySidebarVisible()
})
  return {
    EDITOR_PANEL_MIN_WIDTH,
    EDITOR_PANEL_MIN_HEIGHT,
    workspaceResizeDirections,
    PANEL_DRAG_ACTIVATION_DISTANCE,
    isWorkspaceMaximized,
    workspacePanelRectBeforeMaximize,
    saveWorkspacePanelRect,
    workspacePanelRect,
    workspacePanelInteraction,
    workspacePanelRef,
    splitWorkspaceContainerRefs,
    setSplitWorkspaceContainerRef,
    editorContainerRef,
    workspaceSessions,
    activeWorkspaceSessionId,
    workspaceTabs,
    activeWorkspaceTabPath,
    activeWorkspaceSession,
    virtualWorkspaceSessions,
    editorModels,
    workspaceFileHeartbeatTimer,
    isWorkspaceEditable,
    EDITOR_FILE_HEARTBEAT_INTERVAL,
    globalSearchQuery,
    globalSearchFileGlob,
    globalSearchCaseSensitive,
    globalSearchWholeWord,
    globalSearchLoading,
    globalSearchError,
    globalSearchResults,
    globalSearchTotalFiles,
    globalSearchTotalMatches,
    globalSearchExecuted,
    globalSearchMode,
    fileSearchResults,
    showWorkspaceSidebar,
    workspaceSidebarView,
    persistWorkspaceSidebarView,
    persistWorkspaceSidebarVisible,
    showWorkspaceSecondarySidebar,
    workspaceSecondarySidebarView,
    persistWorkspaceSecondarySidebarView,
    persistWorkspaceSecondarySidebarVisible,
    workspaceMainView,
    workspacePaneTree,
    activePaneId,
    maximizedPaneId,
    workspacePaneCount,
    activePane,
    findWorkspacePaneById,
    activateWorkspacePane,
    toggleMaximizeWorkspacePane,
    togglePaneCollapse,
    togglePaneCollapseSide,
    expandAllCollapsedPanes,
    isWorkspacePaneCollapsed,
    isCollapsedSide,
    visibleWorkspacePaneCount,
    moveActivePaneInDirection,
    canSplitWorkspacePane,
    splitWorkspacePane,
    moveWorkspacePane,
    detachTabToNewPane,
    moveTabToPane,
    closeWorkspacePane,
    closePaneForTerminal,
    // 终端 pane 多实例标签：每个 pane 各自维护自己的终端标签列表
    paneTerminalTabsOf,
    paneTerminalTabIds,
    adoptTerminalTabsForPane,
    terminalPaneOfId,
    paneActiveTerminalIdOf,
    setPaneActiveTerminalId,
    panePreferredTerminalIdOf,
    setPanePreferredTerminalId,
    addTerminalTabToPane,
    removeTerminalTabFromPane,
    pruneTerminalTabEverywhere,
    seedTerminalTabsForSplit,
    collapseWorkspacePanes,
    findWorkspacePaneBySessionPanelId,
    findWorkspacePaneByView,
    findEmptyWorkspacePane,
    ensureAgentEditorPane,
    ensureEditorPaneForFileOpen,
    setMainViewOnLeaf,
    ensurePaneForView,
    setActivePaneView,
    setActivePaneViewForPane,
    getWorkspacePaneTitle,
    getWorkspacePaneStatus,
    // pane -> 绑定文件（reactive Map 的 getter，模板据此判断标签高亮）
    workspaceViewPanes,
    syncPaneViewPath,
    getPanePanel,
    isPaneActive,
    paneSessionPanelIds,
    paneActiveSessionPanelId,
    addSessionTabToPane,
    activateSessionTabInPane,
    closeSessionTabInPane,
    startWorkspacePaneResize,
    persistWorkspacePaneLayout,
    downgradeTerminalPanes,
    subscribeTerminalUnavailable: ensureTerminalUnavailableSubscribed,
    restoreWorkspacePaneLayout,
    restoreWorkspacePaneContents,
    canRestoreWorkspacePaneContents,
    pluginExtensions,
    pluginAdminTabs,
    pluginSidebarViews,
    pluginToolPanels,
    pluginPaneViews,
    pluginContextMenuItems,
    pluginFileLinkHandlers,
    pluginFileLinkMenuItems,
    pluginMessageRenderers,
    pluginSidebarTitle,
    pluginToolPanelTitle,
    pluginPaneTitle,
    WORKSPACE_SIDEBAR_TITLES,
    workspaceSidebarTitle,
    loadPluginExtensionsForUi,
    resolvePluginExtensionComponent,
    isPluginSidebarView,
    isPluginToolView,
    isPluginPaneView,
    pluginSidebarCompCache,
    activePluginSidebarComp,
    activePluginToolPanelComp,
    resolvePluginSidebarComp,
    resolvePluginToolComp,
    resolvePluginPaneComp,
    activePluginPaneComp,
    pluginExtensionsLoaded,
    isPluginView,
    pluginSidebarState,
    pluginSidebarStateFor,
  }
}
