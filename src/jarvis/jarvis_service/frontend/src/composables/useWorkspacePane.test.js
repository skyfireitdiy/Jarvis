// useWorkspacePane 单元测试
// 覆盖：workspace 面板状态、pane 树核心（split/close/collapse/activate/move）、
// 视图路由（ensureAgentEditorPane/ensurePaneForView/setActivePaneView）、
// 布局持久化（sanitize/restore/persist）、内容恢复（restoreWorkspacePaneContents）、
// 插件扩展透传（usePlugins 返回符号）。
// mock usePlugins（内部调用）与 pluginExtensions 加载器，其余依赖注入直传/getter。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref, computed, nextTick, reactive } from 'vue'

// ---- mock usePlugins 模块（useWorkspacePane 内部调用）----
// 注意：vi.hoisted 内不能使用 ref/computed（尚未初始化），故 pluginState 在 hoisted 里只放
// 可序列化的 mock 函数与空壳，真正的 ref/computed 由 makeHarness 在运行时重建。
const { usePluginsMock, pluginStateShell } = vi.hoisted(() => {
  const pluginStateShell = {
    pluginExtensions: null,
    pluginAdminTabs: null,
    pluginSidebarViews: null,
    pluginToolPanels: null,
    pluginPaneViews: null,
    pluginContextMenuItems: null,
    pluginSidebarTitle: vi.fn((view) => ''),
    pluginToolPanelTitle: vi.fn((view) => ''),
    pluginPaneTitle: vi.fn((view) => ''),
    WORKSPACE_SIDEBAR_TITLES: {},
    workspaceSidebarTitle: null,
    loadPluginExtensionsForUi: vi.fn(async () => {}),
    resolvePluginExtensionComponent: vi.fn(() => null),
    isPluginSidebarView: vi.fn(() => false),
    isPluginToolView: vi.fn(() => false),
    isPluginPaneView: vi.fn(() => false),
    pluginSidebarCompCache: new Map(),
    activePluginSidebarComp: null,
    activePluginToolPanelComp: null,
    resolvePluginPaneComp: vi.fn(() => null),
    activePluginPaneComp: null,
  }
  const usePluginsMock = vi.fn(() => pluginStateShell)
  return { usePluginsMock, pluginStateShell }
})
vi.mock('./usePlugins.js', () => ({ usePlugins: usePluginsMock }))
// ---- mock pluginExtensions 加载器 ----
const { fetchPluginExtensionsMock, loadExtensionComponentMock } = vi.hoisted(() => {
  return {
    fetchPluginExtensionsMock: vi.fn(async () => []),
    loadExtensionComponentMock: vi.fn(async () => null),
  }
})
vi.mock('../pluginExtensions.js', () => ({
  fetchPluginExtensions: fetchPluginExtensionsMock,
  loadExtensionComponent: loadExtensionComponentMock,
}))

// ---- 引入被测模块（须在 mock 之后）----
const { useWorkspacePane } = await import('./useWorkspacePane.js')

// ---- mock 全局环境 ----
function setupGlobals() {
  globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0)
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock-url')
  globalThis.URL.revokeObjectURL = vi.fn()
}

// 构造 useWorkspacePane 依赖注入 harness
function makeHarness(overrides = {}) {
  // —— 重建 pluginState 的 ref/computed（vi.hoisted 内无法使用 ref/computed）——
  const pluginState = {
    ...pluginStateShell,
    pluginExtensions: ref([]),
    pluginAdminTabs: computed(() => pluginState.pluginExtensions.value.filter(e => e.extType === 'admin_tabs')),
    pluginSidebarViews: computed(() => pluginState.pluginExtensions.value.filter(e => e.extType === 'sidebar_views')),
    pluginToolPanels: computed(() => pluginState.pluginExtensions.value.filter(e => e.extType === 'tool_panels')),
    pluginPaneViews: computed(() => pluginState.pluginExtensions.value.filter(e => e.extType === 'pane_views')),
    pluginContextMenuItems: computed(() => pluginState.pluginExtensions.value.filter(e => e.extType === 'context_menu_items')),
    workspaceSidebarTitle: computed(() => ''),
    activePluginSidebarComp: computed(() => null),
    activePluginToolPanelComp: computed(() => null),
    activePluginPaneComp: computed(() => null),
  }
  usePluginsMock.mockReturnValue(pluginState)
  // —— 直传依赖（定义在调用点之前）——
  const fetchWithAuth = vi.fn()
  const getGatewayAddress = vi.fn(() => ({ host: '127.0.0.1', port: '8000' }))
  const getHttpProtocol = vi.fn(() => 'http')
  const hasAuthToken = vi.fn(() => true)
  const windowWidth = ref(1200)
  const clamp = vi.fn((v, min, max) => Math.min(Math.max(v, min), max))
  const focusWindow = vi.fn()
  const getWorkspaceTabByPath = vi.fn(() => null)
  const activeWorkspaceTab = ref(null)
  const editorViews = new Map()
  const workspaceViewPanes = reactive(new Map())
  const syncPaneViewPath = (paneId, path) => {
    if (!paneId) return
    if (path) { if (workspaceViewPanes.get(paneId) !== path) workspaceViewPanes.set(paneId, path) }
    else if (workspaceViewPanes.has(paneId)) workspaceViewPanes.delete(paneId)
  }
  const diffEditorViews = new Map()
  const workspacePaneTabs = new Map()
  const workspacePaneTabsVersion = ref(0)
  const remountMonacoEditor = vi.fn()
  const scheduleWorkspaceLayout = vi.fn()
  const layoutMonacoEditor = vi.fn()
  const activateWorkspaceTab = vi.fn()
  const openWorkspaceFile = vi.fn(async () => {})
  const layoutGitDiffEditor = vi.fn()
  const disposeDiffEditorForPane = vi.fn()
  const disposeAllDiffEditors = vi.fn()
  const loadDiffForPane = vi.fn(async () => {})
  // —— getter 注入依赖（定义在调用点之后，内部 xxx() 二次求值）——
  const panels = ref([])
  const activePanelId = ref(null)
  const closePanel = vi.fn()
  const getPanelAgent = vi.fn(() => null)
  const workspaceSessionPanelId = ref(null)
  const agentList = ref([])
  const gitAgentId = ref(null)
  const switchAgent = vi.fn(async () => {})
  const activeTerminalId = ref(null)
  const terminalSessions = ref([])
  const restoreTerminalSessions = vi.fn(() => vi.fn(async () => {}))
  // 关闭 pane / 切走视图时释放终端（App.vue 以 getter 注入）
  const closeTerminal = vi.fn()
  // 终端 attach 失败订阅（useTerminal 提供）：useWorkspacePane 顶部据此订阅 downgradeTerminalPanes
  const terminalUnavailableListeners = new Set()
  const onTerminalUnavailable = vi.fn((listener) => {
    if (typeof listener !== 'function') return () => {}
    terminalUnavailableListeners.add(listener)
    return () => terminalUnavailableListeners.delete(listener)
  })
  const notifyTerminalUnavailable = (terminalId) => {
    for (const listener of Array.from(terminalUnavailableListeners)) listener(terminalId)
  }
  const focusFirstIn = vi.fn()

  const api = useWorkspacePane({
    fetchWithAuth,
    getGatewayAddress,
    getHttpProtocol,
    hasAuthToken,
    windowWidth,
    // getter 注入（useWorkspaceEditor B 域符号，useWorkspacePane 内部 xxx() 二次求值）
    clamp: () => clamp,
    focusWindow: () => focusWindow,
    getWorkspaceTabByPath: () => getWorkspaceTabByPath,
    activeWorkspaceTab: () => activeWorkspaceTab,
    editorViews: () => editorViews,
    workspaceViewPanes: () => workspaceViewPanes,
    syncPaneViewPath: () => syncPaneViewPath,
    diffEditorViews: () => diffEditorViews,
    workspacePaneTabs: () => workspacePaneTabs,
    workspacePaneTabsVersion: () => workspacePaneTabsVersion,
    remountMonacoEditor: () => remountMonacoEditor,
    scheduleWorkspaceLayout: () => scheduleWorkspaceLayout,
    layoutMonacoEditor: () => layoutMonacoEditor,
    activateWorkspaceTab: () => activateWorkspaceTab,
    openWorkspaceFile: () => openWorkspaceFile,
    // getter 注入（useWorkspacePane 内部 xxx()() 二次求值）
    layoutGitDiffEditor: () => layoutGitDiffEditor,
    disposeDiffEditorForPane: () => disposeDiffEditorForPane,
    disposeAllDiffEditors: () => disposeAllDiffEditors,
    loadDiffForPane: () => loadDiffForPane,
    // getter 注入
    panels: () => panels,
    activePanelId: () => activePanelId,
    closePanel: () => closePanel,
    getPanelAgent: () => getPanelAgent,
    workspaceSessionPanelId: () => workspaceSessionPanelId,
    agentList: () => agentList,
    gitAgentId: () => gitAgentId,
    switchAgent: () => switchAgent,
    activeTerminalId: () => activeTerminalId,
    terminalSessions: () => terminalSessions,
    restoreTerminalSessions: () => restoreTerminalSessions,
    // 与 App.vue 一致：getter 注入（useWorkspacePane 内部二次求值）
    onTerminalUnavailable: () => onTerminalUnavailable,
    closeTerminal: () => closeTerminal,
    focusFirstIn: () => focusFirstIn,
    ...overrides,
  })
  return {
    api,
    fetchWithAuth,
    getGatewayAddress,
    getHttpProtocol,
    hasAuthToken,
    windowWidth,
    clamp,
    focusWindow,
    getWorkspaceTabByPath,
    activeWorkspaceTab,
    editorViews,
    workspaceViewPanes,
    diffEditorViews,
    workspacePaneTabs,
    workspacePaneTabsVersion,
    remountMonacoEditor,
    scheduleWorkspaceLayout,
    layoutMonacoEditor,
    activateWorkspaceTab,
    openWorkspaceFile,
    layoutGitDiffEditor,
    disposeDiffEditorForPane,
    disposeAllDiffEditors,
    loadDiffForPane,
    panels,
    activePanelId,
    closePanel,
    getPanelAgent,
    workspaceSessionPanelId,
    agentList,
    gitAgentId,
    switchAgent,
    activeTerminalId,
    terminalSessions,
    restoreTerminalSessions,
    closeTerminal,
    onTerminalUnavailable,
    notifyTerminalUnavailable,
    focusFirstIn,
  }
}

// 统计 pane 树 leaf 数量
function countLeaves(tree) {
  if (!tree) return 0
  if (tree.type === 'leaf') return 1
  return (tree.children || []).reduce((acc, c) => acc + countLeaves(c), 0)
}

beforeEach(() => {
  setupGlobals()
  localStorage.clear()
  usePluginsMock.mockClear()
  fetchPluginExtensionsMock.mockClear()
  loadExtensionComponentMock.mockClear()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useWorkspacePane', () => {
  it('暴露预期接口（refs / computed / 函数 / 插件符号）', () => {
    const { api } = makeHarness()
    // refs
    expect(typeof api.workspacePaneTree).toBe('object')
    expect(typeof api.activePaneId).toBe('object')
    expect(typeof api.workspaceSessions).toBe('object')
    expect(typeof api.workspaceTabs).toBe('object')
    expect(typeof api.workspaceMainView).toBe('object')
    expect(typeof api.workspacePaneCount).toBe('object')
    expect(typeof api.activePane).toBe('object')
    expect(typeof api.workspaceSidebarView).toBe('object')
    // 函数
    expect(typeof api.findWorkspacePaneById).toBe('function')
    expect(typeof api.activateWorkspacePane).toBe('function')
    expect(typeof api.splitWorkspacePane).toBe('function')
    expect(typeof api.closeWorkspacePane).toBe('function')
    expect(typeof api.collapseWorkspacePanes).toBe('function')
    expect(typeof api.restoreWorkspacePaneLayout).toBe('function')
    expect(typeof api.restoreWorkspacePaneContents).toBe('function')
    // 插件符号
    expect(typeof api.pluginExtensions).toBe('object')
    expect(typeof api.loadPluginExtensionsForUi).toBe('function')
    expect(typeof api.workspaceSidebarTitle).toBe('object')
  })

  it('初始状态：单 leaf file 视图，workspaceMainView 派生', () => {
    const { api } = makeHarness()
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.workspacePaneTree.value.type).toBe('leaf')
    expect(api.workspacePaneTree.value.view).toBe('file')
    expect(api.activePaneId.value).toBe(api.workspacePaneTree.value.id)
    expect(api.workspaceMainView.value).toBe('file')
    expect(api.activePane.value.id).toBe(api.workspacePaneTree.value.id)
  })

  it('splitWorkspacePane：切分单 leaf 为 row split，新 leaf 激活', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    expect(tree.type).toBe('split')
    expect(tree.direction).toBe('row')
    expect(tree.ratio).toBe(0.5)
    expect(countLeaves(tree)).toBe(2)
    // 新 leaf 是激活 pane，view 为 empty
    expect(api.activePane.value.view).toBe('empty')
    expect(api.activePaneId.value).not.toBe(rootId)
    // 原 leaf 保留在首位
    expect(tree.children[0].id).toBe(rootId)
    // 首次分割：全局标签固化到原 pane
    expect(api.workspacePaneCount.value).toBe(2)
  })

  it('splitWorkspacePane：column 方向', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'column')
    expect(api.workspacePaneTree.value.direction).toBe('column')
  })

  it('splitWorkspacePane：windowWidth <= 768 时返回（移动端不支持）', () => {
    const { api, windowWidth } = makeHarness()
    windowWidth.value = 700
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('closeWorkspacePane：关闭一个 leaf 后回到单 leaf', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    expect(api.workspacePaneCount.value).toBe(2)
    // 关闭新 leaf（激活 pane）
    const newId = api.activePaneId.value
    api.closeWorkspacePane(newId)
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.workspacePaneTree.value.type).toBe('leaf')
    expect(api.workspacePaneTree.value.id).toBe(rootId)
  })

  it('closeWorkspacePane：仅剩一个 leaf 时不允许关闭', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.closeWorkspacePane(rootId)
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.workspacePaneTree.value.id).toBe(rootId)
  })

  it('collapseWorkspacePanes：收起所有分割回到单 file leaf', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    api.splitWorkspacePane(api.activePaneId.value, 'column')
    expect(api.workspacePaneCount.value).toBe(3)
    api.collapseWorkspacePanes()
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.workspacePaneTree.value.type).toBe('leaf')
    expect(api.workspacePaneTree.value.view).toBe('file')
  })

  it('activateWorkspacePane：激活存在的 pane，忽略不存在的', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const newId = api.activePaneId.value
    // 激活原 leaf
    api.activateWorkspacePane(rootId)
    expect(api.activePaneId.value).toBe(rootId)
    // 激活新 leaf
    api.activateWorkspacePane(newId)
    expect(api.activePaneId.value).toBe(newId)
    // 不存在的 pane 忽略
    api.activateWorkspacePane('pane-nonexistent')
    expect(api.activePaneId.value).toBe(newId)
  })

  it('activateWorkspacePane：激活 session pane 同步 activePanelId，即使 activePaneId 已指向该 pane（Issue #160 回归）', () => {
    const { api, activePanelId, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }]
    // 构造 session pane 承载 panel-1
    api.setActivePaneView('session', 'panel-1')
    // 首次激活：同步 activePanelId
    api.activateWorkspacePane(rootId)
    expect(activePanelId.value).toBe('panel-1')
    // 模拟其它路径把 activePanelId 改乱（点击面板只更新 activePaneId 不同步 activePanelId 的旧缺陷）
    activePanelId.value = 'other-panel'
    // 再次激活同一 pane（触发早退路径），activePanelId 仍须被同步回 panel-1
    api.activateWorkspacePane(rootId)
    expect(activePanelId.value).toBe('panel-1')
  })

  it('moveActivePaneInDirection：未分割时返回 false', () => {
    const { api } = makeHarness()
    expect(api.moveActivePaneInDirection('right')).toBe(false)
  })

  it('moveActivePaneInDirection：row split 时向右切换到另一 pane', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    // 新 leaf 是激活的（右侧），向左切换回 root
    expect(api.moveActivePaneInDirection('left')).toBe(true)
    expect(api.activePaneId.value).toBe(rootId)
    // 再向右切回新 leaf
    expect(api.moveActivePaneInDirection('right')).toBe(true)
    expect(api.activePaneId.value).not.toBe(rootId)
  })

  it('toggleMaximizeWorkspacePane：最大化/还原', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.toggleMaximizeWorkspacePane(rootId)
    expect(api.maximizedPaneId.value).toBe(rootId)
    api.toggleMaximizeWorkspacePane(rootId)
    expect(api.maximizedPaneId.value).toBeNull()
  })

  it('setActivePaneView：切换激活 pane 视图', () => {
    const { api } = makeHarness()
    const ok = api.setActivePaneView('terminal')
    expect(ok).toBe(true)
    expect(api.activePane.value.view).toBe('terminal')
    // 切到 session 需要 sessionPanelId
    expect(api.setActivePaneView('session')).toBe(false)
    expect(api.setActivePaneView('session', 'panel-1')).toBe(true)
    expect(api.activePane.value.view).toBe('session')
    expect(api.activePane.value.sessionPanelId).toBe('panel-1')
  })

  it('setActivePaneView：session 面板去重（同一 panel 只允许一个 pane）', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    // 两个 pane 都承载 panel-1
    api.setActivePaneViewForPane(api.workspacePaneTree.value.children[0], 'session', 'panel-1')
    api.setActivePaneViewForPane(api.workspacePaneTree.value.children[1], 'session', 'panel-1')
    // 第二个 pane 设置时，第一个被清空
    const first = api.workspacePaneTree.value.children[0]
    const second = api.workspacePaneTree.value.children[1]
    expect(first.view).toBe('empty')
    expect(second.view).toBe('session')
    expect(second.sessionPanelId).toBe('panel-1')
  })

  it('ensureAgentEditorPane：Agent 已有 file pane 时复用', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.ensureAgentEditorPane('agent-1')
    // 未分割时当前是 file view，直接复用
    expect(api.activePane.value.view).toBe('file')
    expect(api.activePane.value.agentId).toBe('agent-1')
    expect(api.activePaneId.value).toBe(rootId)
  })

  it('ensureAgentEditorPane：当前非 file 视图时分割出新 pane', () => {
    const { api } = makeHarness()
    api.setActivePaneView('terminal')
    const paneId = api.ensureAgentEditorPane('agent-1')
    expect(paneId).toBeTruthy()
    expect(api.workspacePaneCount.value).toBe(2)
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, paneId)
    expect(pane.view).toBe('file')
    expect(pane.agentId).toBe('agent-1')
  })

  it('ensurePaneForView：chat host 单例复用', () => {
    const { api } = makeHarness()
    const id1 = api.ensurePaneForView('chat')
    expect(id1).toBeTruthy()
    // 再次打开 chat：复用同一 pane，不新增
    const id2 = api.ensurePaneForView('chat')
    expect(id2).toBe(id1)
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('ensurePaneForView：terminal 复用已有终端 pane（不分割，避免新建终端时无限分割）', () => {
    const { api } = makeHarness()
    // 首次打开 terminal：当前区域为空 → 原地承载
    const id1 = api.ensurePaneForView('terminal')
    expect(id1).toBeTruthy()
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, id1).view).toBe('terminal')
    // 再次打开 terminal：复用已有 pane（标签页模式），不得分割出新 pane。
    // 这是「新建终端」的必经路径（createTerminal* → showWorkspaceHostView('terminal')
    // → ensurePaneForView('terminal')），若在此分割会导致每建一个终端多切一个 pane。
    const id2 = api.ensurePaneForView('terminal')
    expect(id2).toBe(id1)
    expect(api.workspacePaneCount.value).toBe(1)
    // 第三次同样复用
    const id3 = api.ensurePaneForView('terminal')
    expect(id3).toBe(id1)
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('setActivePaneViewForPane：terminal 不再清除其它 terminal pane', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'terminal')
    // 分割出第二个 pane 并也设为 terminal
    api.splitWorkspacePane(rootId, 'row')
    const secondId = api.activePaneId.value
    api.setActivePaneViewForPane(api.findWorkspacePaneById(api.workspacePaneTree.value, secondId), 'terminal')
    // 两个 terminal pane 并存，互不清除
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, rootId).view).toBe('terminal')
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, secondId).view).toBe('terminal')
    expect(api.workspacePaneCount.value).toBe(2)
  })

  it('setActivePaneViewForPane：chat 仍保持 host 单例（会清除其它 chat pane）', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'chat')
    api.splitWorkspacePane(rootId, 'row')
    const secondId = api.activePaneId.value
    api.setActivePaneViewForPane(api.findWorkspacePaneById(api.workspacePaneTree.value, secondId), 'chat')
    // 原 chat pane 被降级为 empty（host 单例约束保留）
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, rootId).view).toBe('empty')
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, secondId).view).toBe('chat')
  })

  it('canSplitWorkspacePane：已分割时仅激活 pane 为 terminal 才允许继续切分', () => {
    const { api } = makeHarness()
    // 未分割：file 视图可切分
    expect(api.canSplitWorkspacePane.value).toBe(true)
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    // 已分割且激活 pane 为 empty（新分割出的空 leaf）→ 不允许再切分（旧行为）
    expect(api.canSplitWorkspacePane.value).toBe(false)
    // 把激活 pane 设为 terminal → 允许继续切分（分屏终端）
    api.setActivePaneViewForPane(api.activePane.value, 'terminal')
    expect(api.canSplitWorkspacePane.value).toBe(true)
    // 切回 file → 又不允许
    api.setActivePaneViewForPane(api.activePane.value, 'file')
    expect(api.canSplitWorkspacePane.value).toBe(false)
  })

  it('ensurePaneForView：plugin-pane 视图 host 单例复用', () => {
    const { api } = makeHarness()
    // 模拟 isPluginPaneView 识别 plugin-pane: 前缀
    pluginStateShell.isPluginPaneView.mockImplementation((view) => typeof view === 'string' && view.startsWith('plugin-pane:'))
    const id1 = api.ensurePaneForView('plugin-pane:p1')
    expect(id1).toBeTruthy()
    // 再次打开同一插件 pane：复用同一 pane，不新增
    const id2 = api.ensurePaneForView('plugin-pane:p1')
    expect(id2).toBe(id1)
    expect(api.workspacePaneCount.value).toBe(1)
    // 不同 id 的插件 pane：分割新建
    const id3 = api.ensurePaneForView('plugin-pane:p2')
    expect(id3).toBeTruthy()
    expect(id3).not.toBe(id1)
    expect(api.workspacePaneCount.value).toBe(2)
  })

  it('getWorkspacePaneTitle：preview 视图按注入的标题生成器取标题（getter 注入）', () => {
    // 注入形式与 App.vue 一致：getter 返回「函数本体」，内部需二次求值后调用
    const { api } = makeHarness({ previewPaneTitle: () => (pane) => `Markdown 预览：${pane.id}` })
    const pane = api.workspacePaneTree.value
    pane.view = 'preview'
    expect(api.getWorkspacePaneTitle(pane)).toBe(`Markdown 预览：${pane.id}`)
  })
  it('getWorkspacePaneTitle：preview 视图未注入生成器时回退「预览」', () => {
    const { api } = makeHarness()
    const pane = api.workspacePaneTree.value
    pane.view = 'preview'
    expect(api.getWorkspacePaneTitle(pane)).toBe('预览')
  })
  it('ensurePaneForView：preview 视图全局单例复用', () => {
    const { api } = makeHarness()
    // 首次停靠预览：当前区域为空 → 原地承载，不分割
    const id1 = api.ensurePaneForView('preview')
    expect(id1).toBeTruthy()
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, id1).view).toBe('preview')
    // 再次停靠（Markdown / 图片共用）：复用同一 pane，不新增
    const id2 = api.ensurePaneForView('preview')
    expect(id2).toBe(id1)
    expect(api.workspacePaneCount.value).toBe(1)
  })
  it('ensurePaneForView：已有会话时停靠预览会分割出新 pane 并保留会话', () => {
    const { api } = makeHarness()
    // 模拟当前区域正在显示 Agent 会话
    const rootId = api.workspacePaneTree.value.id
    // 模拟当前区域正在显示 Agent 会话（setActivePaneViewForPane 的 session 视图需带 panel id）
    api.workspacePaneTree.value.view = 'session'
    api.workspacePaneTree.value.sessionPanelId = 'panel-1'
    expect(api.workspacePaneTree.value.view).toBe('session')
    const previewId = api.ensurePaneForView('preview')
    expect(previewId).toBeTruthy()
    expect(previewId).not.toBe(rootId)
    expect(api.workspacePaneCount.value).toBe(2)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, previewId).view).toBe('preview')
    // 原会话 pane 仍在（预览与会话并排共存）
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, rootId).view).toBe('session')
  })
  it('setActivePaneViewForPane：从 preview 切走时通知宿主清掉停靠记录', () => {
    const onPreviewPaneClosed = vi.fn()
    // 该依赖是「回调」而非 getter：直接传函数本体
    const { api } = makeHarness({ onPreviewPaneClosed })
    const pane = api.workspacePaneTree.value
    api.setActivePaneViewForPane(pane, 'preview')
    expect(onPreviewPaneClosed).not.toHaveBeenCalled()
    api.setActivePaneViewForPane(pane, 'file')
    expect(onPreviewPaneClosed).toHaveBeenCalledWith(pane.id)
  })
  it('closeWorkspacePane：关闭 preview pane 时通知宿主清掉停靠记录', () => {
    const onPreviewPaneClosed = vi.fn()
    // 该依赖是「回调」而非 getter：直接传函数本体
    const { api } = makeHarness({ onPreviewPaneClosed })
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const previewId = api.activePaneId.value
    api.setActivePaneViewForPane(api.findWorkspacePaneById(api.workspacePaneTree.value, previewId), 'preview')
    onPreviewPaneClosed.mockClear()
    api.closeWorkspacePane(previewId)
    expect(api.workspacePaneCount.value).toBe(1)
    expect(onPreviewPaneClosed).toHaveBeenCalledWith(previewId)
  })
  it('dockPreviewToPane：同一时刻只有一个预览占用 preview pane，切换类型时清掉另一类预览', async () => {
    const { api } = makeHarness()
    // 模拟 App 侧状态：两类预览与各自的停靠记录
    const mdPreview = ref(null)
    const imagePreview = ref(null)
    const mdPreviewPaneId = ref(null)
    const imagePreviewPaneId = ref(null)
    // 与 App.vue dockPreviewToPane 一致的最小实现（依赖 ensurePaneForView / findWorkspacePaneById）
    const dock = (kind) => {
      const paneId = api.ensurePaneForView('preview')
      if (!paneId) return null
      if (kind === 'image') {
        mdPreview.value = null
        mdPreviewPaneId.value = null
        imagePreviewPaneId.value = paneId
      } else {
        imagePreview.value = null
        imagePreviewPaneId.value = null
        mdPreviewPaneId.value = paneId
      }
      return paneId
    }
    // 先停靠 Markdown
    mdPreview.value = { path: '/tmp/a.md' }
    const mdPaneId = dock('markdown')
    expect(mdPreviewPaneId.value).toBe(mdPaneId)
    expect(imagePreviewPaneId.value).toBe(null)
    // 再停靠图片：复用同一 pane，Markdown 状态被清掉，不会出现两个 paneId 同时非空
    imagePreview.value = { path: '/tmp/a.png' }
    const imgPaneId = dock('image')
    expect(imgPaneId).toBe(mdPaneId)
    expect(imagePreviewPaneId.value).toBe(imgPaneId)
    expect(mdPreviewPaneId.value).toBe(null)
    expect(mdPreview.value).toBe(null)
  })
  it('autoDockPreview：preview pane 已存在时默认嵌入（不再弹浮窗），用户浮动后不强行拉回', () => {
    const { api } = makeHarness()
    // 与 App.vue autoDockPreview 一致的最小实现
    const mdPreviewPaneId = ref(null)
    const imagePreviewPaneId = ref(null)
    const autoDock = (kind) => {
      if (kind === 'image' ? imagePreviewPaneId.value : mdPreviewPaneId.value) return false
      const paneId = api.ensurePaneForView('preview')
      if (!paneId) return false
      if (kind === 'image') imagePreviewPaneId.value = paneId
      else mdPreviewPaneId.value = paneId
      return true
    }
    // 首次预览：当前区域为空 → 原地承载，不分割、不弹浮窗
    expect(autoDock('markdown')).toBe(true)
    const paneId = mdPreviewPaneId.value
    expect(paneId).toBeTruthy()
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, paneId).view).toBe('preview')
    // 再次预览（另一种类型）：复用同一 pane
    mdPreviewPaneId.value = null
    expect(autoDock('image')).toBe(true)
    expect(imagePreviewPaneId.value).toBe(paneId)
    expect(api.workspacePaneCount.value).toBe(1)
    // 用户主动浮动（pane 切走）后再预览：不会强行拉回停靠态，而是按需重新承载
    imagePreviewPaneId.value = null
    api.setActivePaneViewForPane(api.findWorkspacePaneById(api.workspacePaneTree.value, paneId), 'file')
    expect(autoDock('markdown')).toBe(true)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, mdPreviewPaneId.value).view).toBe('preview')
  })
  it('restoreWorkspacePaneLayout：preview pane 只恢复类型不恢复内容', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-2',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'preview', content: { previewKind: 'image' } },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneCount.value).toBe(2)
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-2')
    expect(pane.view).toBe('preview')
    expect(pane.content).toEqual({ previewKind: 'image' })
    // 运行时字段 leaf.previewKind 必须一并回填：序列化（serializeWorkspacePaneTree）读的是
    // leaf.previewKind，而 content 在内容恢复结束后会被清空，只留 content 会让刷新后
    // 预览类型永远落回 'markdown'（PDF / 图片停靠态丢失）。
    expect(pane.previewKind).toBe('image')
  })
  it('restoreWorkspacePaneLayout：previewKind=pdf 可恢复（白名单含 pdf）', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-2',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'preview', content: { previewKind: 'pdf' } },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-2')
    expect(pane.view).toBe('preview')
    expect(pane.content).toEqual({ previewKind: 'pdf' })
    expect(pane.previewKind).toBe('pdf')
  })
  it('restoreWorkspacePaneLayout：非法 previewKind 回退 markdown', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-2',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'preview', content: { previewKind: 'video' } },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-2')
    expect(pane.content).toEqual({ previewKind: 'markdown' })
    expect(pane.previewKind).toBe('markdown')
  })
  it('serializeWorkspacePaneTree：leaf.previewKind 随布局持久化（PDF 停靠态不丢）', () => {
    const { api } = makeHarness()
    // 构造一个承载 PDF 预览的 preview pane（运行时 leaf 上带 previewKind）
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-2',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'preview', content: { previewKind: 'pdf' } },
        ],
      },
    }))
    api.restoreWorkspacePaneLayout()
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-2')
    pane.previewKind = 'pdf'
    api.persistWorkspacePaneLayout()
    const saved = JSON.parse(localStorage.getItem('jarvis_workspace_pane_layout'))
    const savedPane = saved.tree.children.find(c => c.id === 'pane-2')
    expect(savedPane.content).toEqual({ previewKind: 'pdf' })
  })
  it('restoreWorkspacePaneLayout 后仍可分割（恢复的树必须是响应式对象）', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-1',
      tree: { type: 'leaf', id: 'pane-1', view: 'file' },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneCount.value).toBe(1)
    // 恢复后分割必须生效（否则桌面端点「上下分」静默无反应）
    api.splitWorkspacePane('pane-1', 'column')
    expect(api.workspacePaneCount.value).toBe(2)
    expect(api.workspacePaneTree.value.type).toBe('split')
    expect(api.workspacePaneTree.value.direction).toBe('column')
  })
  it('getWorkspacePaneTitle：plugin-pane 视图标题', () => {
    const { api } = makeHarness()
    const pane = api.workspacePaneTree.value
    pane.view = 'plugin-pane:p1'
    // 未找到插件 → 回退通用文案
    expect(api.getWorkspacePaneTitle(pane)).toBe('插件面板')
    // 找到插件 → 返回声明的 title
    pluginStateShell.pluginPaneTitle.mockReturnValue('我的插件面板')
    expect(api.getWorkspacePaneTitle(pane)).toBe('我的插件面板')
  })
  it('getWorkspacePaneTitle：plugin-pane 动态标题（pluginPaneTitleGetter 注入，内部二次求值）', () => {
    // 与 App.vue 一致：getter 注入，返回「函数本体」，useWorkspacePane 内部二次求值
    const dynamicTitles = { 'plugin-pane:p1': '动态标题A' }
    const pluginPaneTitleGetter = () => (pane) => dynamicTitles[pane.view] || ''
    const { api } = makeHarness({ pluginPaneTitleGetter })
    const pane = api.workspacePaneTree.value
    pane.view = 'plugin-pane:p1'
    // 动态标题优先于插件声明的静态 title
    pluginStateShell.pluginPaneTitle.mockReturnValue('静态标题')
    expect(api.getWorkspacePaneTitle(pane)).toBe('动态标题A')
    // 动态标题为空 → 回退静态 title
    delete dynamicTitles['plugin-pane:p1']
    expect(api.getWorkspacePaneTitle(pane)).toBe('静态标题')
    // 静态 title 也为空 → 回退通用文案
    pluginStateShell.pluginPaneTitle.mockReturnValue('')
    expect(api.getWorkspacePaneTitle(pane)).toBe('插件面板')
  })
  it('getWorkspacePaneTitle：未注入 pluginPaneTitleGetter 时回退静态 title（兼容旧调用方）', () => {
    const { api } = makeHarness()
    const pane = api.workspacePaneTree.value
    pane.view = 'plugin-pane:p1'
    pluginStateShell.pluginPaneTitle.mockReturnValue('静态标题')
    expect(api.getWorkspacePaneTitle(pane)).toBe('静态标题')
  })

  it('getWorkspacePaneTitle：各视图标题', () => {
    const { api } = makeHarness()
    const pane = api.workspacePaneTree.value
    // file 无绑定文件 → 空区域
    expect(api.getWorkspacePaneTitle(pane)).toBe('空区域')
    // file 绑定文件 → 固定「编辑器」
    api.workspaceViewPanes().set(pane.id, '/home/user/a.js')
    expect(api.getWorkspacePaneTitle(pane)).toBe('编辑器')
    api.workspaceViewPanes().delete(pane.id)
    pane.view = 'chat'
    expect(api.getWorkspacePaneTitle(pane)).toBe('聊天室')
    pane.view = 'terminal'
    expect(api.getWorkspacePaneTitle(pane)).toBe('终端')
    pane.view = 'empty'
    expect(api.getWorkspacePaneTitle(pane)).toBe('空区域')
    // diff
    pane.view = 'diff'
    pane.diff = { filePath: '/home/user/a.js' }
    expect(api.getWorkspacePaneTitle(pane)).toBe('diff: a.js')
    // session：找到 panel agent
    pane.view = 'session'
    pane.sessionPanelId = 'panel-1'
    expect(api.getWorkspacePaneTitle(pane)).toBe('会话')
  })

  it('getWorkspacePaneStatus：file pane 状态', () => {
    const { api, getWorkspaceTabByPath } = makeHarness()
    const pane = api.workspacePaneTree.value
    pane.view = 'file'
    // 无绑定文件 → ''
    expect(api.getWorkspacePaneStatus(pane)).toBe('')
    // 绑定文件但无 tab → ''
    api.workspaceSessions.value = [{ agent_id: 'agent-1', tabs: [], activeTabPath: '/a.js' }]
    api.activeWorkspaceSessionId.value = 'agent-1'
    getWorkspaceTabByPath.mockReturnValue(null)
    expect(api.getWorkspacePaneStatus(pane)).toBe('')
    // 有 tab：dirty / saved / loading / error
    getWorkspaceTabByPath.mockReturnValue({ isDirty: true })
    expect(api.getWorkspacePaneStatus(pane)).toBe('未保存修改')
    getWorkspaceTabByPath.mockReturnValue({ isDirty: false })
    expect(api.getWorkspacePaneStatus(pane)).toBe('已保存')
    getWorkspaceTabByPath.mockReturnValue({ loading: true })
    expect(api.getWorkspacePaneStatus(pane)).toBe('加载中...')
    getWorkspaceTabByPath.mockReturnValue({ error: 'boom' })
    expect(api.getWorkspacePaneStatus(pane)).toBe('boom')
  })

  it('isPaneActive：判断 pane 是否激活', () => {
    const { api } = makeHarness()
    const pane = api.workspacePaneTree.value
    expect(api.isPaneActive(pane)).toBe(true)
    const other = { id: 'pane-other', type: 'leaf', view: 'file' }
    expect(api.isPaneActive(other)).toBe(false)
  })

  it('persistWorkspacePaneLayout：未分割时不写入 localStorage', () => {
    const { api } = makeHarness()
    api.persistWorkspacePaneLayout()
    expect(localStorage.getItem('jarvis_workspace_pane_layout')).toBeNull()
  })

  it('persistWorkspacePaneLayout：分割后写入并恢复', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    api.persistWorkspacePaneLayout()
    const raw = localStorage.getItem('jarvis_workspace_pane_layout')
    expect(raw).toBeTruthy()
    const payload = JSON.parse(raw)
    expect(payload.version).toBe(3)
    expect(payload.tree.type).toBe('split')
    // 恢复到新 harness
    const { api: api2 } = makeHarness()
    api2.restoreWorkspacePaneLayout()
    expect(api2.workspacePaneCount.value).toBe(2)
    expect(api2.workspacePaneTree.value.type).toBe('split')
  })

  // ===== 终端标签归属持久化（多 pane 多 tab）=====
  it('persistWorkspacePaneLayout：按标签记录 paneOf，恢复时各自回到原 pane', () => {
    const { api, terminalSessions } = makeHarness()
    terminalSessions.value = [
      { terminal_id: 't1', interpreter: 'bash' },
      { terminal_id: 't2', interpreter: 'bash' },
      { terminal_id: 't3', interpreter: 'bash' },
    ]
    // 两个 terminal pane
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const panes = []
    const walk = (n) => {
      if (!n) return
      if (n.type === 'leaf') { panes.push(n); return }
      ;(n.children || []).forEach(walk)
    }
    walk(api.workspacePaneTree.value)
    expect(panes.length).toBe(2)
    panes[0].view = 'terminal'
    panes[1].view = 'terminal'
    // pane1 两个标签，pane2 一个标签
    api.addTerminalTabToPane(panes[0].id, 't1')
    api.addTerminalTabToPane(panes[0].id, 't2')
    api.addTerminalTabToPane(panes[1].id, 't3')
    api.setPaneActiveTerminalId(panes[0].id, 't2')
    api.setPaneActiveTerminalId(panes[1].id, 't3')
    api.persistWorkspacePaneLayout()
    const payload = JSON.parse(localStorage.getItem('jarvis_workspace_pane_layout'))
    // 标签清单是全局唯一的，paneOf 记录每个标签落在哪个 pane
    expect(payload.terminalTabs.tabs.sort()).toEqual(['t1', 't2', 't3'])
    expect(payload.terminalTabs.paneOf.t1).toBe(panes[0].id)
    expect(payload.terminalTabs.paneOf.t3).toBe(panes[1].id)
    // 恢复到新 harness（模拟刷新）：会话此时已就绪
    const { api: api2, terminalSessions: sessions2 } = makeHarness()
    sessions2.value = [
      { terminal_id: 't1', interpreter: 'bash' },
      { terminal_id: 't2', interpreter: 'bash' },
      { terminal_id: 't3', interpreter: 'bash' },
    ]
    api2.restoreWorkspacePaneLayout()
    expect(api2.paneTerminalTabIds(panes[0].id).sort()).toEqual(['t1', 't2'])
    expect(api2.paneTerminalTabIds(panes[1].id)).toEqual(['t3'])
    // 激活项按 pane 各自恢复
    expect(api2.paneActiveTerminalIdOf(panes[0].id)).toBe('t2')
    expect(api2.paneActiveTerminalIdOf(panes[1].id)).toBe('t3')
  })
  it('restoreWorkspacePaneLayout：会话尚未恢复时也先登记标签归属（不丢标签）', () => {
    const { api, terminalSessions } = makeHarness()
    terminalSessions.value = [{ terminal_id: 't1', interpreter: 'bash' }]
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const panes = []
    const walk = (n) => {
      if (!n) return
      if (n.type === 'leaf') { panes.push(n); return }
      ;(n.children || []).forEach(walk)
    }
    walk(api.workspacePaneTree.value)
    panes[0].view = 'terminal'
    panes[1].view = 'terminal'
    api.addTerminalTabToPane(panes[0].id, 't1')
    api.addTerminalTabToPane(panes[1].id, 't2')
    api.persistWorkspacePaneLayout()
    // 刷新：terminalSessions 还是空的（restoreTerminalSessions 尚未完成）
    const { api: api2, terminalSessions: sessions2 } = makeHarness()
    sessions2.value = []
    api2.restoreWorkspacePaneLayout()
    expect(api2.paneTerminalTabIds(panes[0].id)).toEqual(['t1'])
    expect(api2.paneTerminalTabIds(panes[1].id)).toEqual(['t2'])
    // 会话恢复后标签栏即可显示（paneTerminalTabsOf 按会话过滤）
    sessions2.value = [
      { terminal_id: 't1', interpreter: 'bash' },
      { terminal_id: 't2', interpreter: 'bash' },
    ]
    expect(api2.paneTerminalTabsOf(panes[0].id).map(t => t.terminal_id)).toEqual(['t1'])
    expect(api2.paneTerminalTabsOf(panes[1].id).map(t => t.terminal_id)).toEqual(['t2'])
  })
  it('terminalPaneOfId：关闭标签后仍记住原 pane（供「同步」放回原处）', () => {
    const { api, terminalSessions } = makeHarness()
    terminalSessions.value = [{ terminal_id: 't1', interpreter: 'bash' }]
    api.addTerminalTabToPane('pane-1', 't1')
    expect(api.terminalPaneOfId('t1')).toBe('pane-1')
    api.removeTerminalTabFromPane('pane-1', 't1')
    expect(api.paneTerminalTabIds('pane-1')).toEqual([])
    expect(api.terminalPaneOfId('t1')).toBe('pane-1')
  })
  it('restoreWorkspacePaneLayout：脏数据回退默认单 leaf', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({ version: 2, activePaneId: 'x', tree: { type: 'split', direction: 'row', ratio: 0.5, children: [{ type: 'leaf', id: 'pane-1', view: 'file' }, { type: 'leaf', id: 'pane-1', view: 'file' }] } }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    // 重复 leaf id → 非法 → 回退默认
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('restoreWorkspacePaneLayout：非法 JSON 回退默认', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', '{invalid json')
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('restoreWorkspacePaneLayout：plugin-pane 视图布局恢复', () => {
    // 分割树：一个 file leaf + 一个 plugin-pane leaf
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-2',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'plugin-pane:p1' },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneCount.value).toBe(2)
    // 找到 plugin-pane leaf
    const pluginPane = api.findWorkspacePaneByView('plugin-pane:p1')
    expect(pluginPane).toBeTruthy()
    expect(pluginPane.view).toBe('plugin-pane:p1')
  })

  it('restoreWorkspacePaneLayout：多个 terminal pane 视为合法（分屏终端）', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-2',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'terminal', content: { terminalId: 'term-1' } },
          { type: 'leaf', id: 'pane-2', view: 'terminal', content: { terminalId: 'term-2' } },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    // 两个 terminal leaf 合法，不回退默认单 leaf
    expect(api.workspacePaneCount.value).toBe(2)
    expect(api.workspacePaneTree.value.type).toBe('split')
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-1').view).toBe('terminal')
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-2').view).toBe('terminal')
  })

  it('restoreWorkspacePaneLayout：多个 chat pane 仍视为非法回退（chat host 单例保留）', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-1',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'chat' },
          { type: 'leaf', id: 'pane-2', view: 'chat' },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    // 两个 chat leaf 违反单例 → 回退默认单 leaf
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('terminalId 持久化与恢复往返一致（多 terminal pane）', () => {
    const { api } = makeHarness()
    // 构造两个 terminal pane，各自绑定不同 terminalId
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'terminal')
    api.workspacePaneTree.value.terminalId = 'term-1'
    api.splitWorkspacePane(rootId, 'row')
    const secondId = api.activePaneId.value
    api.setActivePaneViewForPane(api.findWorkspacePaneById(api.workspacePaneTree.value, secondId), 'terminal')
    api.findWorkspacePaneById(api.workspacePaneTree.value, secondId).terminalId = 'term-2'
    api.persistWorkspacePaneLayout()
    // 持久化内容应包含两个不同的 terminalId
    const raw = localStorage.getItem('jarvis_workspace_pane_layout')
    expect(raw).toBeTruthy()
    const payload = JSON.parse(raw)
    const leafContents = []
    const walk = (n) => {
      if (!n) return
      if (n.type === 'leaf') { leafContents.push(n.content); return }
      ;(n.children || []).forEach(walk)
    }
    walk(payload.tree)
    const ids = leafContents.filter(c => c && c.terminalId).map(c => c.terminalId).sort()
    expect(ids).toEqual(['term-1', 'term-2'])
    // 恢复到新 harness：两个 terminal pane 与各自 terminalId 一致
    const { api: api2 } = makeHarness()
    api2.restoreWorkspacePaneLayout()
    expect(api2.workspacePaneCount.value).toBe(2)
    const restored = []
    const walk2 = (n) => {
      if (!n) return
      if (n.type === 'leaf') { restored.push(n.content?.terminalId || null); return }
      ;(n.children || []).forEach(walk2)
    }
    walk2(api2.workspacePaneTree.value)
    expect(restored.filter(Boolean).sort()).toEqual(['term-1', 'term-2'])
  })

  it('restoreWorkspacePaneLayout：重复 plugin-pane 同 id 视为非法回退', () => {
    // 两个 leaf 都是 plugin-pane:p1（违反 host 单例）→ 非法 → 回退默认
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-1',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'plugin-pane:p1' },
          { type: 'leaf', id: 'pane-2', view: 'plugin-pane:p1' },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('restoreWorkspacePaneContents：agentList 为空时不恢复', async () => {
    const { api } = makeHarness()
    await api.restoreWorkspacePaneContents()
    // 未置位，后续 agentList 就绪后可再调用
    expect(api.workspacePaneCount.value).toBe(1)
  })

  it('restoreWorkspacePaneContents：恢复 session pane', async () => {
    const { api, agentList, panels, activePanelId, workspaceSessionPanelId, switchAgent } = makeHarness()
    // 构造一个带 content 的 session leaf 树
    const tree = {
      type: 'split',
      direction: 'row',
      ratio: 0.5,
      children: [
        { type: 'leaf', id: 'pane-1', view: 'file', sessionPanelId: null, agentId: null, content: null },
        { type: 'leaf', id: 'pane-2', view: 'session', sessionPanelId: null, agentId: 'agent-1', content: { agentId: 'agent-1' } },
      ],
    }
    api.workspacePaneTree.value = tree
    api.activePaneId.value = 'pane-2'
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    await api.restoreWorkspacePaneContents()
    const pane = api.findWorkspacePaneById(tree, 'pane-2')
    expect(pane.view).toBe('session')
    expect(pane.sessionPanelId).toBeTruthy()
    expect(panels.value.length).toBe(1)
    expect(activePanelId.value).toBe(pane.sessionPanelId)
    expect(workspaceSessionPanelId.value).toBe(pane.sessionPanelId)
    expect(switchAgent).toHaveBeenCalled()
    // content 已清空
    expect(pane.content).toBeNull()
  })

  it('restoreWorkspacePaneContents：session Agent 不存在时降级为空 pane', async () => {
    const { api, agentList } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'session',
      sessionPanelId: null,
      agentId: 'agent-gone',
      content: { agentId: 'agent-gone' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    await api.restoreWorkspacePaneContents()
    expect(tree.view).toBe('empty')
    expect(tree.agentId).toBeNull()
  })

  it('restoreWorkspacePaneContents：恢复 file pane 的 tabs', async () => {
    const { api, agentList, openWorkspaceFile, activateWorkspaceTab } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'file',
      sessionPanelId: null,
      agentId: 'agent-1',
      content: { tabs: ['/a.js', '/b.js'], activePath: '/a.js', agentId: 'agent-1' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    await api.restoreWorkspacePaneContents()
    expect(openWorkspaceFile).toHaveBeenCalledTimes(2)
    expect(openWorkspaceFile).toHaveBeenCalledWith('/a.js', 'agent-1')
    expect(openWorkspaceFile).toHaveBeenCalledWith('/b.js', 'agent-1')
    expect(activateWorkspaceTab).toHaveBeenCalledWith('/a.js')
    expect(tree.content).toBeNull()
  })

  it('restoreWorkspacePaneContents：恢复 diff pane，失败降级为空', async () => {
    const { api, agentList, loadDiffForPane, gitAgentId } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'diff',
      sessionPanelId: null,
      agentId: 'agent-1',
      diff: null,
      content: { commitHash: 'abc123', filePath: '/a.js', agentId: 'agent-1' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    loadDiffForPane.mockImplementation(async () => {
      const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-1')
      pane.diff = { error: 'commit not found' }
    })
    await api.restoreWorkspacePaneContents()
    expect(loadDiffForPane).toHaveBeenCalledWith('pane-1', 'abc123', '/a.js')
    // diff 拉取失败 → 降级为空 pane
    expect(tree.view).toBe('empty')
    expect(tree.diff).toBeNull()
    expect(gitAgentId.value).toBeNull()
  })

  it('restoreWorkspacePaneContents：恢复 terminal pane', async () => {
    const { api, agentList, terminalSessions, activeTerminalId } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'terminal',
      sessionPanelId: null,
      agentId: null,
      content: { terminalId: 'term-1' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    terminalSessions.value = [{ terminal_id: 'term-1' }]
    await api.restoreWorkspacePaneContents()
    expect(activeTerminalId.value).toBe('term-1')
    expect(tree.view).toBe('terminal')
    // content 清空，但运行时归属 terminalId 保留（供 downgradeTerminalPanes 定位）
    expect(tree.content).toBeNull()
    expect(tree.terminalId).toBe('term-1')
  })

  it('restoreWorkspacePaneContents：多标签 terminal pane 按标签清单判存活（不只认 content.terminalId）', async () => {
    const { api, agentList, terminalSessions, activeTerminalId } = makeHarness()
    // 模拟刷新恢复后的状态：标签归属已由 restorePersistedTerminalTabs 重建，
    // 但 content 只记了「激活的那一个」（t2），非激活标签 t1 只能从标签清单得知。
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'terminal',
      sessionPanelId: null,
      agentId: null,
      terminalId: 't2',
      content: { terminalId: 't2' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    api.adoptTerminalTabsForPane('pane-1', ['t1', 't2'], 't2')
    // 只有非激活标签 t1 存活（t2 已死）：仍应保持 terminal 视图，不能整块降级
    terminalSessions.value = [{ terminal_id: 't1' }]
    await api.restoreWorkspacePaneContents()
    expect(tree.view).toBe('terminal')
    expect(tree.content).toBeNull()
    expect(activeTerminalId.value).toBe('t1')
    expect(api.paneTerminalTabIds('pane-1')).toEqual(['t1', 't2'])
  })
  it('restoreWorkspacePaneContents：terminal 标签全部不存活时降级为空并清掉标签归属', async () => {
    const { api, agentList, terminalSessions } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'terminal',
      sessionPanelId: null,
      agentId: null,
      content: { terminalId: 'term-gone' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    api.adoptTerminalTabsForPane('pane-1', ['term-gone'], null)
    terminalSessions.value = []
    await api.restoreWorkspacePaneContents()
    expect(tree.view).toBe('empty')
    expect(tree.terminalId).toBeNull()
    expect(api.paneTerminalTabIds('pane-1')).toEqual([])
    // 已确认不存活的终端不再占着 pane 标签列表（避免刷新后反复降级 / 残留死标签）
    expect(api.paneActiveTerminalIdOf('pane-1')).toBeNull()
  })
  it('restoreWorkspacePaneContents：terminal 标签全部不存活且 paneOf 已丢失时仍降级为空', async () => {
    const { api, agentList, terminalSessions } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'terminal',
      sessionPanelId: null,
      agentId: null,
      content: { terminalId: 'term-gone' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    terminalSessions.value = []
    await api.restoreWorkspacePaneContents()
    expect(tree.view).toBe('empty')
    expect(tree.terminalId).toBeNull()
  })
  it('restoreWorkspacePaneContents：terminal 会话不存在时降级为空', async () => {
    const { api, agentList, terminalSessions } = makeHarness()
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'terminal',
      sessionPanelId: null,
      agentId: null,
      content: { terminalId: 'term-gone' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    terminalSessions.value = []
    await api.restoreWorkspacePaneContents()
    expect(tree.view).toBe('empty')
    expect(tree.terminalId).toBeNull()
  })
  it('downgradeTerminalPanes：按运行时 terminalId 或 content.terminalId 降级并清空激活终端', () => {
    const { api, activeTerminalId } = makeHarness()
    const tree = {
      type: 'split',
      id: 'split-1',
      direction: 'horizontal',
      ratio: 0.5,
      children: [
        { type: 'leaf', id: 'pane-1', view: 'terminal', sessionPanelId: null, agentId: null, terminalId: 'term-1', content: null },
        { type: 'leaf', id: 'pane-2', view: 'terminal', sessionPanelId: null, agentId: null, content: { terminalId: 'term-2' } },
      ],
    }
    api.workspacePaneTree.value = tree
    activeTerminalId.value = 'term-1'
    api.downgradeTerminalPanes('term-1')
    expect(tree.children[0].view).toBe('empty')
    expect(tree.children[0].terminalId).toBeNull()
    expect(activeTerminalId.value).toBeNull()
    // 其它终端的 pane 不受影响
    expect(tree.children[1].view).toBe('terminal')
    // 再次按 content.terminalId 匹配
    api.downgradeTerminalPanes('term-2')
    expect(tree.children[1].view).toBe('empty')
    expect(tree.children[1].content).toBeNull()
  })

  it('onTerminalUnavailable：注入后 attach 失败会把承载该终端的 pane 降级', () => {
    const { api, notifyTerminalUnavailable } = makeHarness()
    // 订阅已改为延迟执行（避免 setup 期求值 getter 触发 TDZ），需显式触发一次。
    api.subscribeTerminalUnavailable()
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'terminal')
    api.workspacePaneTree.value.terminalId = 'term-x'
    notifyTerminalUnavailable('term-x')
    const leaf = api.findWorkspacePaneById(api.workspacePaneTree.value, rootId)
    expect(leaf.view).toBe('empty')
    expect(leaf.terminalId).toBeNull()
  })

  it('closeWorkspacePane：关闭 terminal pane 时仅 detach 其绑定的终端（不 kill 后端进程）', () => {
    const { api, closeTerminal } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'terminal')
    api.workspacePaneTree.value.terminalId = 'term-1'
    api.splitWorkspacePane(rootId, 'row')
    const secondId = api.activePaneId.value
    api.setActivePaneViewForPane(api.findWorkspacePaneById(api.workspacePaneTree.value, secondId), 'terminal')
    api.findWorkspacePaneById(api.workspacePaneTree.value, secondId).terminalId = 'term-2'
    api.closeWorkspacePane(secondId)
    expect(closeTerminal).toHaveBeenCalledWith('term-2')
    // 原 pane 的终端不受影响
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, rootId).terminalId).toBe('term-1')
  })

  it('closeWorkspacePane：仅剩一个 terminal leaf 时降级为空并 detach 终端', () => {
    const { api, closeTerminal } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'terminal')
    api.workspacePaneTree.value.terminalId = 'term-only'
    api.closeWorkspacePane(rootId)
    expect(api.workspacePaneCount.value).toBe(1)
    const leaf = api.findWorkspacePaneById(api.workspacePaneTree.value, rootId)
    expect(leaf.view).toBe('empty')
    expect(leaf.terminalId).toBeNull()
    expect(closeTerminal).toHaveBeenCalledWith('term-only')
  })

  it('setActivePaneViewForPane：从 terminal 切走时 detach 该 pane 绑定的终端', () => {
    const { api, closeTerminal } = makeHarness()
    const pane = api.workspacePaneTree.value
    api.setActivePaneViewForPane(pane, 'terminal')
    pane.terminalId = 'term-leave'
    api.setActivePaneViewForPane(pane, 'file')
    expect(pane.view).toBe('file')
    expect(pane.terminalId).toBeNull()
    expect(closeTerminal).toHaveBeenCalledWith('term-leave')
  })

  it('setActivePaneViewForPane：切到 terminal 自身时不释放终端（新建终端后不得被杀）', () => {
    const { api, closeTerminal } = makeHarness()
    const pane = api.workspacePaneTree.value
    api.setActivePaneViewForPane(pane, 'terminal')
    pane.terminalId = 'term-new'
    // 新建终端回包后 showWorkspaceHostView('terminal') 会把承载 pane 重新置为 terminal 视图
    api.setActivePaneViewForPane(pane, 'terminal')
    expect(pane.view).toBe('terminal')
    expect(pane.terminalId).toBe('term-new')
    expect(closeTerminal).not.toHaveBeenCalled()
  })
  it('sanitizeWorkspacePaneNode：恢复后回填运行时 leaf.terminalId（避免刷新后误补建终端）', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-1',
      tree: { type: 'leaf', id: 'pane-1', view: 'terminal', content: { terminalId: 'term-restored' } },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    const leaf = api.workspacePaneTree.value
    expect(leaf.view).toBe('terminal')
    expect(leaf.terminalId).toBe('term-restored')
    expect(leaf.content).toStrictEqual({ terminalId: 'term-restored' })
  })

  it('setSplitWorkspaceContainerRef：注册/移除容器并触发 scheduleWorkspaceLayout', () => {
    const { api, scheduleWorkspaceLayout } = makeHarness()
    const el = { isConnected: true }
    api.setSplitWorkspaceContainerRef('pane-1', el)
    // Vue 深响应式代理 Map：get 返回代理对象，用 toStrictEqual 比较内容
    expect(api.splitWorkspaceContainerRefs.value.get('pane-1')).toStrictEqual(el)
    expect(scheduleWorkspaceLayout).toHaveBeenCalled()
    api.setSplitWorkspaceContainerRef('pane-1', null)
    expect(api.splitWorkspaceContainerRefs.value.has('pane-1')).toBe(false)
  })

  it('saveWorkspacePanelRect / workspacePanelRect 持久化', () => {
    const { api } = makeHarness()
    api.workspacePanelRect.value = { top: 10, left: 20, width: 800, height: 600 }
    api.saveWorkspacePanelRect()
    const raw = localStorage.getItem('jarvis_workspace_panel_rect')
    expect(raw).toBeTruthy()
    expect(JSON.parse(raw).width).toBe(800)
  })

  it('usePlugins 被调用且返回符号透传', () => {
    const { api } = makeHarness()
    expect(usePluginsMock).toHaveBeenCalledTimes(1)
    // 透传符号：pluginState 是 makeHarness 内部重建的，这里通过 usePluginsMock 的返回值校验
    const returned = usePluginsMock.mock.results[0].value
    expect(api.pluginExtensions).toBe(returned.pluginExtensions)
    expect(api.pluginAdminTabs).toBe(returned.pluginAdminTabs)
    expect(api.pluginContextMenuItems).toBe(returned.pluginContextMenuItems)
    expect(api.loadPluginExtensionsForUi).toBe(returned.loadPluginExtensionsForUi)
  })

  it('透传 pluginContextMenuItems：context_menu_items 扩展点可被过滤出来', () => {
    const { api } = makeHarness()
    const returned = usePluginsMock.mock.results[0].value
    // 写入 context_menu_items 扩展，校验 computed 过滤生效（回归：曾漏透传导致目录树右键菜单无插件项）
    returned.pluginExtensions.value = [
      { extType: 'admin_tabs', plugin: 'x', id: 'tab1' },
      { extType: 'context_menu_items', plugin: 'md-preview', id: 'preview' },
    ]
    expect(api.pluginContextMenuItems.value).toEqual([
      { extType: 'context_menu_items', plugin: 'md-preview', id: 'preview' },
    ])
  })

  it('workspaceSidebarView 默认 agents，可切换', () => {
    const { api } = makeHarness()
    expect(api.workspaceSidebarView.value).toBe('agents')
    api.workspaceSidebarView.value = 'git'
    expect(api.workspaceSidebarView.value).toBe('git')
  })

  it('workspaceMainView：分割后返回 file（兼容历史读点）', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    expect(api.workspaceMainView.value).toBe('file')
  })

  it('startWorkspacePaneResize：拖拽调整 split ratio', () => {
    const { api, clamp } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const splitNode = api.workspacePaneTree.value
    const event = {
      currentTarget: { parentElement: { getBoundingClientRect: () => ({ width: 1000, height: 600 }) } },
      clientX: 500,
      clientY: 0,
      preventDefault: vi.fn(),
      stopPropagation: vi.fn(),
    }
    api.startWorkspacePaneResize(event, splitNode)
    // 模拟 mousemove：clientX 600 → ratio 0.5 + 100/1000 = 0.6
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 600 }))
    expect(splitNode.ratio).toBeCloseTo(0.6, 5)
    // 模拟 mouseup：结束拖拽，ratio 保持不变
    document.dispatchEvent(new MouseEvent('mouseup'))
    // 拖拽结束后再 mousemove 不应再改 ratio（上下文已清空）
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 800 }))
    expect(splitNode.ratio).toBeCloseTo(0.6, 5)
  })

  // ===== 拖动吸附换位（moveWorkspacePane）=====
  it('moveWorkspacePane：拖到目标右侧 → 目标所在位置变为 row split，源在右', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    // 把右侧 pane 拖到左侧 pane 的右边：结构仍是 row split，但顺序变为 [root, right]
    expect(api.moveWorkspacePane(rightId, rootId, 'right')).toBe(true)
    const tree = api.workspacePaneTree.value
    expect(tree.type).toBe('split')
    expect(tree.direction).toBe('row')
    expect(tree.children.map(c => c.id)).toEqual([rootId, rightId])
    expect(api.activePaneId.value).toBe(rightId)
  })
  it('moveWorkspacePane：拖到目标上方 → column split，源在上', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    expect(api.moveWorkspacePane(rightId, rootId, 'up')).toBe(true)
    const tree = api.workspacePaneTree.value
    expect(tree.type).toBe('split')
    expect(tree.direction).toBe('column')
    expect(tree.children[0].id).toBe(rightId)
    expect(tree.children[1].id).toBe(rootId)
  })
  it('moveWorkspacePane：center 与目标互换位置', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    const r = api.moveWorkspacePane(rightId, rootId, 'center')
    expect(r).toBe(true)
    const tree = api.workspacePaneTree.value
    expect(tree.type).toBe('split')
    expect(tree.children.map(c => c.id)).toEqual([rightId, rootId])
    expect(api.workspacePaneCount.value).toBe(2)
  })
  it('moveWorkspacePane：pane 级状态（标签列表）随 leaf 一起迁移', () => {
    const { api, workspacePaneTabs } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    workspacePaneTabs.set(rightId, ['/a.js'])
    api.moveWorkspacePane(rightId, rootId, 'down')
    expect(workspacePaneTabs.get(rightId)).toEqual(['/a.js'])
    expect(api.workspacePaneCount.value).toBe(2)
  })
  it('moveWorkspacePane：非法参数 / 同一 pane / 移动端返回 false', () => {
    const { api, windowWidth } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    expect(api.moveWorkspacePane(rootId, rootId, 'left')).toBe(false)
    expect(api.moveWorkspacePane(rootId, rightId, 'diagonal')).toBe(false)
    expect(api.moveWorkspacePane('pane-not-exist', rightId, 'left')).toBe(false)
    windowWidth.value = 600
    expect(api.moveWorkspacePane(rightId, rootId, 'left')).toBe(false)
  })
  it('moveWorkspacePane：三 pane 时摘除源 pane 会压缩冗余 split 层级', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    api.splitWorkspacePane(rightId, 'column')
    const bottomId = api.activePaneId.value
    expect(api.workspacePaneCount.value).toBe(3)
    // 把底部 pane 拖到最左 pane 的左侧
    const r2 = api.moveWorkspacePane(bottomId, rootId, 'left')
    expect(r2).toBe(true)
    // 三个 pane 全部保留（不丢失）
    const collectIds = (node) => (node.type === 'leaf' ? [node.id] : node.children.flatMap(collectIds))
    const tree = api.workspacePaneTree.value
    expect(collectIds(tree).sort()).toEqual([bottomId, rightId, rootId].sort())
    expect(api.workspacePaneCount.value).toBe(3)
    // 源 pane 落在根 split 的最左侧
    expect(tree.type).toBe('split')
    expect(tree.direction).toBe('row')
    expect(tree.children[0].id).toBe(bottomId)
  })

  it('moveWorkspacePane：三 pane（左列 session/terminal + 右 md）把 terminal 拖到 session 右侧 → 三栏并排', () => {
    const { api } = makeHarness()
    const sessionId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(sessionId, 'column')
    const terminalId = api.activePaneId.value
    api.splitWorkspacePane(sessionId, 'row')
    const mdId = api.activePaneId.value
    const collectIds = (node) => (node.type === 'leaf' ? [node.id] : node.children.flatMap(collectIds))
    expect(collectIds(api.workspacePaneTree.value).sort()).toEqual([sessionId, terminalId, mdId].sort())
    expect(api.moveWorkspacePane(terminalId, sessionId, 'right')).toBe(true)
    // 三个 pane 全部保留，且根为 row split、三个 leaf 并排（不再残留 column 嵌套）
    const tree = api.workspacePaneTree.value
    expect(collectIds(tree).sort()).toEqual([sessionId, terminalId, mdId].sort())
    expect(api.workspacePaneCount.value).toBe(3)
    expect(tree.type).toBe('split')
    expect(tree.direction).toBe('row')
    expect(tree.children.every(c => c.type === 'leaf')).toBe(true)
    expect(tree.children.map(c => c.id)).toEqual([sessionId, terminalId, mdId])
  })
  // 回归：三 pane 同向合并后根 split 有 3 个 children，渲染层必须全部渲染（曾硬编码只渲染前两个，
  // 导致第三个 pane 在树里存在但 DOM 中不可见）。此处直接挂载 WorkspacePaneTree 校验渲染。
  it('WorkspacePaneTree：根 split 有 3 个 children 时全部渲染（三栏并排）', async () => {
    const { mount } = await import('@vue/test-utils')
    const { default: WorkspacePaneTree } = await import('../components/WorkspacePaneTree.vue')
    const { api } = makeHarness()
    const sessionId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(sessionId, 'column')
    const terminalId = api.activePaneId.value
    api.splitWorkspacePane(sessionId, 'row')
    const mdId = api.activePaneId.value
    expect(api.moveWorkspacePane(terminalId, sessionId, 'right')).toBe(true)
    const tree = api.workspacePaneTree.value
    expect(tree.children.length).toBe(3)
    const wrapper = mount(WorkspacePaneTree, {
      props: { node: tree, activePaneId: api.activePaneId.value },
      global: { stubs: { WorkspacePaneHeader: true } },
    })
    const leaves = wrapper.findAll('.workspace-pane-leaf')
    expect(leaves.length).toBe(3)
    const ids = leaves.map(el => el.attributes('data-pane-id'))
    expect(ids.sort()).toEqual([sessionId, terminalId, mdId].sort())
    // 3 个子项之间应有 2 条分隔条
    expect(wrapper.findAll('.workspace-pane-divider').length).toBe(2)
    // 每个子项按等分渲染（flexBasis 约 33.33%）
    const children = wrapper.findAll('.workspace-pane-split-child')
    expect(children.length).toBe(3)
    for (const child of children) {
      expect(parseFloat(child.element.style.flexBasis)).toBeCloseTo(100 / 3, 5)
    }
    wrapper.unmount()
  })
  it('sanitizeWorkspacePaneNode：多子项 split 可持久化恢复（含 sizes）', async () => {
    const { api } = makeHarness()
    const layout = {
      version: 3,
      activePaneId: 'pane-3',
      tree: {
        type: 'split', direction: 'row', ratio: 0.5, sizes: [0.2, 0.3, 0.5],
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file', sessionPanelId: null, agentId: null, content: null },
          { type: 'leaf', id: 'pane-2', view: 'terminal', sessionPanelId: null, agentId: null, content: null },
          { type: 'leaf', id: 'pane-3', view: 'preview', sessionPanelId: null, agentId: null, content: { previewKind: 'markdown' } },
        ],
      },
    }
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify(layout))
    api.restoreWorkspacePaneLayout()
    const tree = api.workspacePaneTree.value
    expect(tree.type).toBe('split')
    expect(tree.children.length).toBe(3)
    expect(tree.children.map(c => c.id)).toEqual(['pane-1', 'pane-2', 'pane-3'])
    expect(tree.sizes).toEqual([0.2, 0.3, 0.5])
    expect(api.workspacePaneCount.value).toBe(3)
  })

  // ===== tab 拖出/并入（detachTabToNewPane / moveTabToPane）=====
  it('detachTabToNewPane：session tab 拆出新 session pane，源 pane 保留剩余 tab', () => {
    const { api, panels } = makeHarness()
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const source = api.workspacePaneTree.value
    api.addSessionTabToPane(source, 'panel-2')
    const newId = api.detachTabToNewPane(source.id, 'session', { panelId: 'panel-2' }, 'right')
    expect(newId).toBeTruthy()
    // 源 pane 只剩 panel-1
    expect(source.sessionPanelIds).toEqual(['panel-1'])
    expect(source.view).toBe('session')
    // 新 pane 承载 panel-2
    const newPane = api.findWorkspacePaneById(api.workspacePaneTree.value, newId)
    expect(newPane.view).toBe('session')
    expect(newPane.sessionPanelIds).toEqual(['panel-2'])
    expect(api.workspacePaneCount.value).toBe(2)
    expect(api.activePaneId.value).toBe(newId)
  })

  it('detachTabToNewPane：session 源 pane 唯一 tab 被拆出后降级为 empty', () => {
    const { api, panels } = makeHarness()
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }]
    api.setActivePaneView('session', 'panel-1')
    const source = api.workspacePaneTree.value
    const newId = api.detachTabToNewPane(source.id, 'session', { panelId: 'panel-1' }, 'right')
    expect(newId).toBeTruthy()
    expect(source.view).toBe('empty')
    expect(source.sessionPanelIds).toEqual([])
    const newPane = api.findWorkspacePaneById(api.workspacePaneTree.value, newId)
    expect(newPane.sessionPanelIds).toEqual(['panel-1'])
  })

  it('detachTabToNewPane：file tab 拆出新 file pane，绑定文件迁移', () => {
    const { api, workspacePaneTabs, workspaceViewPanes } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const source = api.findWorkspacePaneById(api.workspacePaneTree.value, rootId)
    workspacePaneTabs.set(rootId, ['/a.js', '/b.js'])
    workspaceViewPanes.set(rootId, '/a.js')
    const newId = api.detachTabToNewPane(rootId, 'file', { path: '/b.js' }, 'right')
    expect(newId).toBeTruthy()
    // 源 pane 移除 /b.js，绑定仍是 /a.js
    expect(workspacePaneTabs.get(rootId)).toEqual(['/a.js'])
    expect(workspaceViewPanes.get(rootId)).toBe('/a.js')
    // 新 pane 承载 /b.js
    expect(workspacePaneTabs.get(newId)).toEqual(['/b.js'])
    expect(workspaceViewPanes.get(newId)).toBe('/b.js')
    const newPane = api.findWorkspacePaneById(api.workspacePaneTree.value, newId)
    expect(newPane.view).toBe('file')
  })

  it('detachTabToNewPane：非同类 pane / 不存在的 tab 返回 null', () => {
    const { api, workspacePaneTabs } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    // 根是 file pane，用 session kind 拆出应失败
    expect(api.detachTabToNewPane(rootId, 'session', { panelId: 'p' }, 'right')).toBeNull()
    // file kind 但 tab 不存在
    expect(api.detachTabToNewPane(rootId, 'file', { path: '/nope.js' }, 'right')).toBeNull()
    expect(workspacePaneTabs.has(rootId)).toBe(false)
  })

  it('moveTabToPane：session tab 并入同类 session pane', () => {
    const { api, panels } = makeHarness()
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const source = api.workspacePaneTree.value
    api.addSessionTabToPane(source, 'panel-2')
    // 拆出一个 session pane 作为目标
    const targetId = api.detachTabToNewPane(source.id, 'session', { panelId: 'panel-2' }, 'right')
    const target = api.findWorkspacePaneById(api.workspacePaneTree.value, targetId)
    // 再把 panel-2 从 target 移回 source
    expect(api.moveTabToPane(targetId, source.id, 'session', { panelId: 'panel-2' })).toBe(true)
    expect(source.sessionPanelIds).toEqual(['panel-1', 'panel-2'])
    expect(source.activeSessionPanelId).toBe('panel-2')
    // 目标 pane 变空
    expect(target.view).toBe('empty')
  })

  it('moveTabToPane：file tab 并入同类 file pane', () => {
    const { api, workspacePaneTabs, workspaceViewPanes } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    // 分割出的新 pane 默认 empty，显式设为 file 视图作为并入目标
    api.findWorkspacePaneById(api.workspacePaneTree.value, rightId).view = 'file'
    workspacePaneTabs.set(rootId, ['/a.js'])
    workspacePaneTabs.set(rightId, ['/b.js'])
    workspaceViewPanes.set(rightId, '/b.js')
    expect(api.moveTabToPane(rootId, rightId, 'file', { path: '/a.js' })).toBe(true)
    expect(workspacePaneTabs.get(rightId)).toEqual(['/b.js', '/a.js'])
    expect(workspaceViewPanes.get(rightId)).toBe('/a.js')
    // 源 pane 无 tab → 变空
    const source = api.findWorkspacePaneById(api.workspacePaneTree.value, rootId)
    expect(source.view).toBe('empty')
  })

  it('moveTabToPane：非同类 pane 返回 false 且不改动', () => {
    const { api, workspacePaneTabs } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    // 目标 right 设为 session pane（非 file 同类）→ 失败
    api.findWorkspacePaneById(api.workspacePaneTree.value, rightId).view = 'session'
    workspacePaneTabs.set(rootId, ['/a.js'])
    expect(api.moveTabToPane(rootId, rightId, 'file', { path: '/a.js' })).toBe(false)
    expect(workspacePaneTabs.get(rootId)).toEqual(['/a.js'])
  })

  it('moveTabToPane：file tab 拖入空 pane，空 pane 转为 file 并承载该 tab', () => {
    const { api, workspacePaneTabs, workspaceViewPanes } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const rightId = api.activePaneId.value
    // 分割出的新 pane 默认 empty
    const right = api.findWorkspacePaneById(api.workspacePaneTree.value, rightId)
    expect(right.view).toBe('empty')
    workspacePaneTabs.set(rootId, ['/a.js'])
    expect(api.moveTabToPane(rootId, rightId, 'file', { path: '/a.js' })).toBe(true)
    expect(right.view).toBe('file')
    expect(workspacePaneTabs.get(rightId)).toEqual(['/a.js'])
    expect(workspaceViewPanes.get(rightId)).toBe('/a.js')
    // 源 pane 无 tab → 变空
    const source = api.findWorkspacePaneById(api.workspacePaneTree.value, rootId)
    expect(source.view).toBe('empty')
  })

  it('moveTabToPane：session tab 拖入空 pane，空 pane 转为 session 并承载该 tab', () => {
    const { api, panels } = makeHarness()
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const source = api.workspacePaneTree.value
    api.addSessionTabToPane(source, 'panel-2')
    // 分割出一个空 pane 作为目标
    api.splitWorkspacePane(source.id, 'row')
    const rightId = api.activePaneId.value
    const right = api.findWorkspacePaneById(api.workspacePaneTree.value, rightId)
    expect(right.view).toBe('empty')
    expect(api.moveTabToPane(source.id, rightId, 'session', { panelId: 'panel-2' })).toBe(true)
    expect(right.view).toBe('session')
    expect(right.sessionPanelIds).toEqual(['panel-2'])
    expect(right.activeSessionPanelId).toBe('panel-2')
    // session pane 的 agentId 字段为 null（与 setActivePaneView 一致）；标题显示由 getPanelAgent(activePanel) 推导
    expect(right.agentId).toBeNull()
    // 源 pane 保留 panel-1
    expect(source.sessionPanelIds).toEqual(['panel-1'])
  })

  // ===== session 多 tab（Issue #287）=====
  it('addSessionTabToPane：非 session pane 返回 false', () => {
    const { api } = makeHarness()
    const root = api.workspacePaneTree.value
    expect(api.addSessionTabToPane(root, 'panel-1')).toBe(false)
  })

  it('addSessionTabToPane：向 session pane 追加 tab，激活新 tab 并同步兼容字段', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    expect(pane.sessionPanelIds).toEqual(['panel-1'])
    // 追加第二个 tab
    panels.value.push({ id: 'panel-2', agentId: 'agent-2' })
    expect(api.addSessionTabToPane(pane, 'panel-2')).toBe(true)
    expect(pane.sessionPanelIds).toEqual(['panel-1', 'panel-2'])
    expect(pane.activeSessionPanelId).toBe('panel-2')
    expect(pane.sessionPanelId).toBe('panel-2') // 兼容字段同步
    // 重复追加不生效
    expect(api.addSessionTabToPane(pane, 'panel-2')).toBe(true)
    expect(pane.sessionPanelIds).toEqual(['panel-1', 'panel-2'])
  })

  it('activateSessionTabInPane：激活已有 tab，忽略不存在的 tab', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    api.addSessionTabToPane(pane, 'panel-2')
    expect(api.activateSessionTabInPane(pane, 'panel-1')).toBe(true)
    expect(pane.activeSessionPanelId).toBe('panel-1')
    expect(pane.sessionPanelId).toBe('panel-1')
    expect(api.activateSessionTabInPane(pane, 'panel-gone')).toBe(false)
    expect(pane.activeSessionPanelId).toBe('panel-1')
  })

  it('closeSessionTabInPane：关闭非激活 tab 不影响激活 tab', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    api.addSessionTabToPane(pane, 'panel-2')
    // 激活 panel-2，关闭 panel-1（非激活）
    api.activateSessionTabInPane(pane, 'panel-2')
    api.closeSessionTabInPane(pane, 'panel-1')
    expect(pane.sessionPanelIds).toEqual(['panel-2'])
    expect(pane.activeSessionPanelId).toBe('panel-2')
    expect(pane.view).toBe('session')
  })

  it('closeSessionTabInPane：关闭激活 tab 自动切到相邻 tab', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    api.addSessionTabToPane(pane, 'panel-2')
    // 激活 panel-1，关闭它 → 切到 panel-2
    api.closeSessionTabInPane(pane, 'panel-1')
    expect(pane.sessionPanelIds).toEqual(['panel-2'])
    expect(pane.activeSessionPanelId).toBe('panel-2')
    expect(pane.sessionPanelId).toBe('panel-2')
  })

  it('closeSessionTabInPane：全部关闭后 pane 清成 empty', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    api.closeSessionTabInPane(pane, 'panel-1')
    expect(pane.view).toBe('empty')
    expect(pane.sessionPanelIds).toEqual([])
    expect(pane.activeSessionPanelId).toBeNull()
    expect(pane.sessionPanelId).toBeNull()
    expect(pane.agentId).toBeNull()
  })

  it('setActivePaneViewForPane：session pane 上追加 tab（不关闭旧 panel）', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    // 在已是 session 的 pane 上再放 panel-2 → 追加 tab
    expect(api.setActivePaneViewForPane(pane, 'session', 'panel-2')).toBe(true)
    expect(pane.sessionPanelIds).toEqual(['panel-1', 'panel-2'])
    expect(pane.activeSessionPanelId).toBe('panel-2')
  })

  it('setActivePaneViewForPane：从 session 切到 file 清空多 tab 字段', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    api.setActivePaneViewForPane(pane, 'file')
    expect(pane.view).toBe('file')
    expect(pane.sessionPanelIds).toEqual([])
    expect(pane.activeSessionPanelId).toBeNull()
    expect(pane.sessionPanelId).toBeNull()
  })

  it('paneSessionPanelIds：兼容单 tab 的 sessionPanelId 字段', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }]
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    // 模拟旧结构：只有 sessionPanelId，无 sessionPanelIds
    delete pane.sessionPanelIds
    delete pane.activeSessionPanelId
    expect(api.paneSessionPanelIds(pane)).toEqual(['panel-1'])
    expect(api.paneActiveSessionPanelId(pane)).toBe('panel-1')
  })

  it('persistWorkspacePaneLayout：version 3 序列化 session 多 tab agentIds', () => {
    const { api, panels } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    api.splitWorkspacePane(rootId, 'row')
    // 左 pane 承载两个 tab
    api.setActivePaneViewForPane(api.workspacePaneTree.value.children[0], 'session', 'panel-1')
    api.setActivePaneViewForPane(api.workspacePaneTree.value.children[0], 'session', 'panel-2')
    api.persistWorkspacePaneLayout()
    const raw = localStorage.getItem('jarvis_workspace_pane_layout')
    expect(raw).toBeTruthy()
    const parsed = JSON.parse(raw)
    expect(parsed.version).toBe(3)
    // 找到 session leaf 的 content.agentIds
    const sessionLeaf = parsed.tree.children.find(c => c.view === 'session')
    expect(sessionLeaf.content.agentIds).toEqual(['agent-1', 'agent-2'])
  })

  it('persistWorkspacePaneLayout：未分割但唯一 leaf 是 session 时也写入（多 tab 刷新恢复）', () => {
    const { api, panels } = makeHarness()
    panels.value = [{ id: 'panel-1', agentId: 'agent-1' }, { id: 'panel-2', agentId: 'agent-2' }]
    // 未分割：唯一 leaf 直接承载两个 tab
    api.setActivePaneView('session', 'panel-1')
    const pane = api.workspacePaneTree.value
    api.addSessionTabToPane(pane, 'panel-2')
    api.persistWorkspacePaneLayout()
    const raw = localStorage.getItem('jarvis_workspace_pane_layout')
    expect(raw).toBeTruthy()
    const parsed = JSON.parse(raw)
    expect(parsed.version).toBe(3)
    expect(parsed.tree.type).toBe('leaf')
    expect(parsed.tree.view).toBe('session')
    expect(parsed.tree.content.agentIds).toEqual(['agent-1', 'agent-2'])
  })

  it('persistWorkspacePaneLayout：未分割且非 session 时不写入', () => {
    const { api } = makeHarness()
    api.persistWorkspacePaneLayout()
    expect(localStorage.getItem('jarvis_workspace_pane_layout')).toBeNull()
  })

  it('restoreWorkspacePaneLayout：恢复未分割单 leaf session 布局', async () => {
    const { api, agentList, panels } = makeHarness()
    const layout = {
      version: 3,
      activePaneId: 'pane-1',
      tree: { type: 'leaf', id: 'pane-1', view: 'session', sessionPanelId: null, agentId: 'agent-1', content: { agentIds: ['agent-1', 'agent-2'] } },
    }
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify(layout))
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneTree.value.type).toBe('leaf')
    expect(api.workspacePaneTree.value.view).toBe('session')
    agentList.value = [
      { agent_id: 'agent-1', name: 'Agent 1' },
      { agent_id: 'agent-2', name: 'Agent 2' },
    ]
    await api.restoreWorkspacePaneContents()
    const pane = api.workspacePaneTree.value
    expect(pane.sessionPanelIds.length).toBe(2)
    expect(panels.value.length).toBe(2)
  })

  it('restoreWorkspacePaneLayout：旧版单 agentId 迁移到多 tab agentIds', async () => {
    const { api, agentList, panels } = makeHarness()
    // 写入 version 2 旧布局：session leaf 只有 content.agentId
    const oldLayout = {
      version: 2,
      activePaneId: 'pane-2',
      tree: {
        type: 'split',
        direction: 'row',
        ratio: 0.5,
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file', sessionPanelId: null, agentId: null, content: null },
          { type: 'leaf', id: 'pane-2', view: 'session', sessionPanelId: null, agentId: 'agent-1', content: { agentId: 'agent-1' } },
        ],
      },
    }
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify(oldLayout))
    api.restoreWorkspacePaneLayout()
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    await api.restoreWorkspacePaneContents()
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, 'pane-2')
    expect(pane.view).toBe('session')
    expect(pane.sessionPanelIds).toEqual([pane.sessionPanelId])
    expect(panels.value.length).toBe(1)
    expect(panels.value[0].agentId).toBe('agent-1')
  })

  it('restoreWorkspacePaneContents：恢复多 tab session pane（agentIds 列表）', async () => {
    const { api, agentList, panels } = makeHarness()
    const tree = {
      type: 'split',
      direction: 'row',
      ratio: 0.5,
      children: [
        { type: 'leaf', id: 'pane-1', view: 'file', sessionPanelId: null, agentId: null, content: null },
        { type: 'leaf', id: 'pane-2', view: 'session', sessionPanelId: null, agentId: 'agent-1', content: { agentIds: ['agent-1', 'agent-2'] } },
      ],
    }
    api.workspacePaneTree.value = tree
    api.activePaneId.value = 'pane-2'
    agentList.value = [
      { agent_id: 'agent-1', name: 'Agent 1' },
      { agent_id: 'agent-2', name: 'Agent 2' },
    ]
    await api.restoreWorkspacePaneContents()
    const pane = api.findWorkspacePaneById(tree, 'pane-2')
    expect(pane.view).toBe('session')
    expect(pane.sessionPanelIds.length).toBe(2)
    expect(panels.value.length).toBe(2)
    // 激活第一个 tab
    expect(pane.activeSessionPanelId).toBe(pane.sessionPanelIds[0])
    expect(pane.sessionPanelId).toBe(pane.sessionPanelIds[0])
    expect(pane.content).toBeNull()
  })
  // ===== 临时折叠（隐藏）=====
  it('togglePaneCollapse：折叠记录父 split 的 side/size，pane 与内容不销毁', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    tree.ratio = 0.3
    const collapsed = api.togglePaneCollapse(rootId)
    expect(collapsed).toBe(true)
    expect(tree.collapsed).toEqual({ side: 0, size: 0.3 })
    // leaf 仍在树中（内容不销毁），只是不可见
    expect(api.findWorkspacePaneById(tree, rootId)).toBeTruthy()
    expect(api.workspacePaneCount.value).toBe(2)
    expect(api.visibleWorkspacePaneCount.value).toBe(1)
    expect(api.isWorkspacePaneCollapsed(rootId)).toBe(true)
    expect(api.isCollapsedSide(tree, 0)).toBe(true)
    expect(api.isCollapsedSide(tree, 1)).toBe(false)
  })
  it('togglePaneCollapse：再次调用展开并恢复折叠前 ratio', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    tree.ratio = 0.25
    api.togglePaneCollapse(rootId)
    const expanded = api.togglePaneCollapse(rootId)
    expect(expanded).toBe(false)
    expect(tree.collapsed).toBeNull()
    expect(tree.ratio).toBe(0.25)
    expect(api.visibleWorkspacePaneCount.value).toBe(2)
    // 展开后激活态交给被展开的 pane
    expect(api.activePaneId.value).toBe(rootId)
  })
  it('togglePaneCollapse：折叠激活 pane 时激活态转移到兄弟子树', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const newId = api.activePaneId.value
    expect(newId).not.toBe(rootId)
    api.togglePaneCollapse(newId)
    expect(api.activePaneId.value).toBe(rootId)
    expect(api.isWorkspacePaneCollapsed(newId)).toBe(true)
  })
  it('togglePaneCollapse：未分割（无父 split）返回 null', () => {
    const { api } = makeHarness()
    expect(api.togglePaneCollapse(api.workspacePaneTree.value.id)).toBeNull()
  })
  it('togglePaneCollapse：折叠时清除该 pane 的最大化', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const newId = api.activePaneId.value
    api.toggleMaximizeWorkspacePane(newId)
    expect(api.maximizedPaneId.value).toBe(newId)
    api.togglePaneCollapse(newId)
    expect(api.maximizedPaneId.value).toBeNull()
  })
  it('togglePaneCollapse：折叠状态持久化并在恢复后保留', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'column')
    const tree = api.workspacePaneTree.value
    tree.ratio = 0.4
    api.togglePaneCollapse(rootId)
    const payload = JSON.parse(localStorage.getItem('jarvis_workspace_pane_layout'))
    expect(payload.tree.collapsed).toEqual({ side: 0, size: 0.4 })
    const { api: api2 } = makeHarness()
    api2.restoreWorkspacePaneLayout()
    expect(api2.workspacePaneTree.value.collapsed).toEqual({ side: 0, size: 0.4 })
    expect(api2.isWorkspacePaneCollapsed(rootId)).toBe(true)
  })
  it('restoreWorkspacePaneLayout：非法 collapsed 被丢弃', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-1',
      tree: {
        type: 'split',
        direction: 'row',
        ratio: 0.5,
        collapsed: { side: 5, size: 'bad' },
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'file' },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneTree.value.collapsed).toBeUndefined()
    expect(api.visibleWorkspacePaneCount.value).toBe(2)
  })
  it('restoreWorkspacePaneLayout：collapsed.size 越界时 clamp 到合法区间', () => {
    localStorage.setItem('jarvis_workspace_pane_layout', JSON.stringify({
      version: 3,
      activePaneId: 'pane-1',
      tree: {
        type: 'split',
        direction: 'row',
        ratio: 0.5,
        collapsed: { side: 1, size: 0.99 },
        children: [
          { type: 'leaf', id: 'pane-1', view: 'file' },
          { type: 'leaf', id: 'pane-2', view: 'file' },
        ],
      },
    }))
    const { api } = makeHarness()
    api.restoreWorkspacePaneLayout()
    expect(api.workspacePaneTree.value.collapsed).toEqual({ side: 1, size: 0.85 })
  })
  it('expandAllCollapsedPanes：展开所有折叠区域并恢复尺寸', () => {
    const { api } = makeHarness()
    expect(api.expandAllCollapsedPanes()).toBe(false)
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    tree.ratio = 0.2
    api.togglePaneCollapse(rootId)
    expect(api.visibleWorkspacePaneCount.value).toBe(1)
    expect(api.expandAllCollapsedPanes()).toBe(true)
    expect(tree.collapsed).toBeNull()
    expect(tree.ratio).toBe(0.2)
    expect(api.visibleWorkspacePaneCount.value).toBe(2)
  })
  it('moveActivePaneInDirection：目标区域折叠时先展开再激活', () => {
    const { api } = makeHarness()
    const leftId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(leftId, 'row')
    const rightId = api.activePaneId.value
    // 折叠右侧（激活态转移到左侧）
    api.togglePaneCollapse(rightId)
    expect(api.activePaneId.value).toBe(leftId)
    expect(api.isWorkspacePaneCollapsed(rightId)).toBe(true)
    const moved = api.moveActivePaneInDirection('right')
    expect(moved).toBe(true)
    expect(api.isWorkspacePaneCollapsed(rightId)).toBe(false)
    expect(api.activePaneId.value).toBe(rightId)
  })
  // ===== togglePaneCollapseSide：直接以 split + side 折叠（折叠条点击路径）=====
  it('togglePaneCollapseSide：嵌套 split 时折叠条点击折叠的是渲染它的 split，而非边缘 leaf 的父 split', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row') // 根：row split [pane-1, pane-2]
    const tree = api.workspacePaneTree.value
    const rightId = api.activePaneId.value // pane-2
    // 再对右侧 pane 做 column 分割 → 右侧子树成为嵌套 split（tree.children[1]）
    api.splitWorkspacePane(rightId, 'column')
    const rightSplit = tree.children[1]
    expect(rightSplit.type).toBe('split')
    expect(rightSplit.direction).toBe('column')
    // 嵌套 split：children[0] = pane-2（原 rightId），children[1] = pane-3（激活）
    const pane2Id = rightSplit.children[0].id
    const pane3Id = rightSplit.children[1].id
    expect(api.activePaneId.value).toBe(pane3Id)
    // 折叠「嵌套 split」的 side 0（pane-2 所在侧）：直接操作该 split 节点
    const result = api.togglePaneCollapseSide(rightSplit, 0)
    expect(result).toBe(true)
    expect(rightSplit.collapsed).toEqual({ side: 0, size: 0.5 })
    // 根 split 不受影响
    expect(tree.collapsed).toBeUndefined()
    // 被折叠的是 pane-2（side 0），pane-3（side 1）不受影响
    expect(api.isWorkspacePaneCollapsed(pane2Id)).toBe(true)
    expect(api.isWorkspacePaneCollapsed(pane3Id)).toBe(false)
    // 展开：恢复 ratio 并激活该侧边缘 leaf（pane-2）
    const expanded = api.togglePaneCollapseSide(rightSplit, 0)
    expect(expanded).toBe(false)
    expect(rightSplit.collapsed).toBeNull()
    expect(api.activePaneId.value).toBe(pane2Id)
  })
  it('togglePaneCollapseSide：折叠侧子树含激活 pane 时激活态转移到兄弟子树', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    const rightId = api.activePaneId.value
    api.splitWorkspacePane(rightId, 'column')
    const rightSplit = tree.children[1]
    const pane2Id = rightSplit.children[0].id
    const pane3Id = rightSplit.children[1].id
    expect(api.activePaneId.value).toBe(pane3Id)
    // 折叠含激活 pane 的 side 1（pane-3 所在侧）→ 激活态转移到 side 0（pane-2）
    api.togglePaneCollapseSide(rightSplit, 1)
    expect(api.isWorkspacePaneCollapsed(pane3Id)).toBe(true)
    expect(api.activePaneId.value).toBe(pane2Id)
    expect(api.isWorkspacePaneCollapsed(pane2Id)).toBe(false)
  })
  it('togglePaneCollapseSide：非法参数返回 null', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    expect(api.togglePaneCollapseSide(tree, 5)).toBeNull()
    expect(api.togglePaneCollapseSide({ type: 'leaf' }, 0)).toBeNull()
    expect(api.togglePaneCollapseSide(null, 0)).toBeNull()
  })
  it('moveActivePaneInDirection：嵌套 split 中目标侧折叠时展开的是外层 split 而非边缘 leaf 的父 split', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row') // 根 row [pane-1, pane-2]
    const tree = api.workspacePaneTree.value
    const rightId = api.activePaneId.value // pane-2
    api.splitWorkspacePane(rightId, 'column') // 右侧嵌套 column [pane-2, pane-3]
    const rightSplit = tree.children[1]
    const pane2Id = rightSplit.children[0].id
    const pane3Id = rightSplit.children[1].id
    // 折叠根 split 的右侧（side 1 = 嵌套 split 整棵子树）
    api.togglePaneCollapseSide(tree, 1)
    expect(tree.collapsed).toEqual({ side: 1, size: 0.5 })
    expect(api.isCollapsedSide(tree, 1)).toBe(true)
    // 激活态转移到根 split 左侧（pane-1）
    expect(api.activePaneId.value).toBe(rootId)
    // 向右导航：应展开「根 split 的 side 1」（而非嵌套 split 内层），并激活其边缘 leaf（pane-2）
    const moved = api.moveActivePaneInDirection('right')
    expect(moved).toBe(true)
    expect(tree.collapsed).toBeNull()
    expect(rightSplit.collapsed).toBeUndefined()
    expect(api.isWorkspacePaneCollapsed(pane2Id)).toBe(false)
    expect(api.activePaneId.value).toBe(pane2Id)
  })
  it('findEmptyWorkspacePane：能识别 view=file 但未绑定文件的空 pane（回归：仅按 empty 查找会漏掉）', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    const left = tree.children[0]
    const right = tree.children[1]
    // 左侧承载 session（非空区域）
    left.view = 'session'
    left.sessionPanelId = 'panel-1'
    // 右侧是 file 视图但未绑定文件（关闭文件后遗留的空 file pane，标题显示「空区域」）
    right.view = 'file'
    // 不应把 session pane 当空区域；应找到右侧 file 空 pane
    expect(api.findEmptyWorkspacePane()).toBe(right)
    // 一旦右侧绑定文件（进入 workspaceViewPanes），就不再是空区域
    api.workspaceViewPanes().set(right.id, '/a.js')
    expect(api.findEmptyWorkspacePane()).toBeNull()
  })

  it('findEmptyWorkspacePane：优先返回 view=empty 的显式空 pane，且跳过承载 session 的 pane', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.splitWorkspacePane(rootId, 'row')
    const tree = api.workspacePaneTree.value
    const left = tree.children[0]
    const right = tree.children[1]
    // 两个都是 empty 时返回第一个
    expect(api.findEmptyWorkspacePane()).toBe(left)
    // 左侧设为 session 后，返回右侧 empty
    left.view = 'session'
    left.sessionPanelId = 'panel-1'
    expect(api.findEmptyWorkspacePane()).toBe(right)
  })
  // ===== 侧边栏视图 / 显隐 持久化 =====
  it('workspaceSidebarView：变更即写入 localStorage', async () => {
    const { api } = makeHarness()
    api.workspaceSidebarView.value = 'git'
    await nextTick()
    expect(localStorage.getItem('jarvis_workspace_sidebar_view')).toBe('git')
  })
  it('showWorkspaceSidebar：变更即写入 localStorage（1/0）', async () => {
    const { api } = makeHarness()
    api.showWorkspaceSidebar.value = false
    await nextTick()
    expect(localStorage.getItem('jarvis_workspace_sidebar_visible')).toBe('0')
    api.showWorkspaceSidebar.value = true
    await nextTick()
    expect(localStorage.getItem('jarvis_workspace_sidebar_visible')).toBe('1')
  })
  it('侧边栏视图：刷新后从 localStorage 恢复（含插件视图）', () => {
    localStorage.setItem('jarvis_workspace_sidebar_view', 'files')
    expect(makeHarness().api.workspaceSidebarView.value).toBe('files')
    localStorage.setItem('jarvis_workspace_sidebar_view', 'plugin-tool:my-tool')
    expect(makeHarness().api.workspaceSidebarView.value).toBe('plugin-tool:my-tool')
    localStorage.setItem('jarvis_workspace_sidebar_view', 'plugin:my-sidebar')
    expect(makeHarness().api.workspaceSidebarView.value).toBe('plugin:my-sidebar')
  })
  it('侧边栏视图：非法值回退 agents；显隐非法值回退 true', () => {
    localStorage.setItem('jarvis_workspace_sidebar_view', 'not-a-view')
    localStorage.setItem('jarvis_workspace_sidebar_visible', 'whatever')
    const { api } = makeHarness()
    expect(api.workspaceSidebarView.value).toBe('agents')
    expect(api.showWorkspaceSidebar.value).toBe(true)
  })
  it('侧边栏显隐：刷新后恢复为隐藏', () => {
    localStorage.setItem('jarvis_workspace_sidebar_visible', '0')
    expect(makeHarness().api.showWorkspaceSidebar.value).toBe(false)
  })
  // ===== 内容恢复前置条件（socket / agentList） =====
  it('canRestoreWorkspacePaneContents：socket 未连接时返回 false', () => {
    const socket = ref(null)
    const { api, agentList } = makeHarness({ socket: () => socket })
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    expect(api.canRestoreWorkspacePaneContents()).toBe(false)
    socket.value = {}
    expect(api.canRestoreWorkspacePaneContents()).toBe(true)
  })
  it('restoreWorkspacePaneContents：socket 未连接时不恢复、不消耗一次性标志', async () => {
    const socket = ref(null)
    const { api, agentList } = makeHarness({ socket: () => socket })
    const tree = {
      type: 'leaf',
      id: 'pane-1',
      view: 'session',
      sessionPanelId: null,
      agentId: 'agent-1',
      content: { agentId: 'agent-1' },
    }
    api.workspacePaneTree.value = tree
    agentList.value = [{ agent_id: 'agent-1', name: 'Agent 1' }]
    await api.restoreWorkspacePaneContents()
    // 未恢复：content 仍保留
    expect(tree.content).toEqual({ agentId: 'agent-1' })
    // 连接就绪后补触发即可恢复
    socket.value = {}
    await api.restoreWorkspacePaneContents()
    expect(tree.view).toBe('session')
    expect(tree.content).toBeNull()
  })
  // ===== 终端标签登记（「同步」恢复会话后必须能被标签栏看到） =====
  it('addTerminalTabToPane：登记后 paneTerminalTabsOf 能查到该会话，且幂等', () => {
    const { api, terminalSessions } = makeHarness()
    terminalSessions.value = [{ terminal_id: 't1', interpreter: 'bash' }]
    api.addTerminalTabToPane('pane-1', 't1')
    api.addTerminalTabToPane('pane-1', 't1')
    expect(api.paneTerminalTabsOf('pane-1').map(t => t.terminal_id)).toEqual(['t1'])
  })
  it('paneTerminalTabsOf：会话不在 terminalSessions 中时被过滤（关闭标签后标签消失）', () => {
    const { api, terminalSessions } = makeHarness()
    terminalSessions.value = [{ terminal_id: 't1', interpreter: 'bash' }]
    api.addTerminalTabToPane('pane-1', 't1')
    // 关闭标签 = 从 terminalSessions 移除（detach，后端进程仍存活）
    terminalSessions.value = []
    expect(api.paneTerminalTabsOf('pane-1')).toEqual([])
    // 「同步」把会话加回全局列表后，重新登记即可恢复显示
    terminalSessions.value = [{ terminal_id: 't1', interpreter: 'bash' }]
    api.addTerminalTabToPane('pane-1', 't1')
    expect(api.paneTerminalTabsOf('pane-1').map(t => t.terminal_id)).toEqual(['t1'])
  })
  // ===== 首次打开终端：树上没有 terminal pane 时 ensurePaneForView 必须建出承载 pane =====
  // 回归背景：右键 Agent / 节点「打开终端」首次点击只开面板不建终端，需二次操作。
  // 根因是 bindNewTerminalToTerminalPane 找不到 terminal pane 时直接返回 false，
  // 调用方兜底走 createTerminalForNode/Agent（不登记 pane 绑定）→ 回包终端无 pane 承载。
  // 修复后该函数先 showWorkspaceHostView('terminal') → ensurePaneForView('terminal') 建出 pane 再绑定。
  it('ensurePaneForView：无 terminal pane 且当前区域为空 → 原地建出 terminal pane', () => {
    const { api } = makeHarness()
    expect(api.findWorkspacePaneByView('terminal')).toBeNull()
    const paneId = api.ensurePaneForView('terminal')
    expect(paneId).toBeTruthy()
    expect(api.workspacePaneCount.value).toBe(1)
    const pane = api.findWorkspacePaneById(api.workspacePaneTree.value, paneId)
    expect(pane.view).toBe('terminal')
    // 建出的 pane 可被 findWorkspacePaneByView 再次定位（绑定路径依赖它取 pane）
    expect(api.findWorkspacePaneByView('terminal').id).toBe(paneId)
  })
  it('ensurePaneForView：无 terminal pane 且当前区域已被会话占用 → 分割出新 terminal pane', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.workspacePaneTree.value.view = 'session'
    api.workspacePaneTree.value.sessionPanelId = 'panel-1'
    const paneId = api.ensurePaneForView('terminal')
    expect(paneId).toBeTruthy()
    expect(paneId).not.toBe(rootId)
    expect(api.workspacePaneCount.value).toBe(2)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, paneId).view).toBe('terminal')
    // 原会话 pane 保留（终端与会话并排共存）
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, rootId).view).toBe('session')
  })
  it('ensurePaneForView：terminal pane 被降级为 empty 后再次打开终端 → 原地复用该 pane', () => {
    const { api } = makeHarness()
    const rootId = api.workspacePaneTree.value.id
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'terminal')
    // 关闭最后一个终端标签后 pane 降级为空区域
    api.setActivePaneViewForPane(api.workspacePaneTree.value, 'empty')
    expect(api.findWorkspacePaneByView('terminal')).toBeNull()
    const paneId = api.ensurePaneForView('terminal')
    expect(paneId).toBe(rootId)
    expect(api.workspacePaneCount.value).toBe(1)
    expect(api.findWorkspacePaneById(api.workspacePaneTree.value, paneId).view).toBe('terminal')
  })
})
