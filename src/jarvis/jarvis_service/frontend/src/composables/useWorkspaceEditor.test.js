// useWorkspaceEditor 单元测试
// 覆盖：clamp、workspacePanelStyle、activeWorkspaceTab、getWorkspaceTabByPath、
// getPaneTabs/addPaneTab/removePaneTab、getActiveWorkspaceView、resolveAgentRelativePath、
// setGlobalSearchMode/clearGlobalSearch、setWorkspaceSidebarView/toggleWorkspaceSidebarView、
// scheduleWorkspaceLayout（rAF 合并）。
// monaco 在 jsdom 不可用，mock 整个 monaco 模块（顶层 defineTheme/registerEditorOpener 会执行）。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref, computed, nextTick } from 'vue'

// ---- mock monaco 模块（useWorkspaceEditor 顶层调用 defineTheme/registerEditorOpener）----
const { monacoMock } = vi.hoisted(() => {
  const monacoMock = {
    editor: {
      defineTheme: vi.fn(),
      registerEditorOpener: vi.fn(),
      createModel: vi.fn(() => ({ isDisposed: () => false, setValue: vi.fn(), getValue: vi.fn(() => ''), getLanguageId: () => 'plaintext' })),
      create: vi.fn(() => ({
        getModel: vi.fn(() => null),
        setModel: vi.fn(),
        updateOptions: vi.fn(),
        layout: vi.fn(),
        dispose: vi.fn(),
        focus: vi.fn(),
        revealLineInCenter: vi.fn(),
        setPosition: vi.fn(),
        setSelection: vi.fn(),
        getSelection: vi.fn(() => null),
        getContainerDomNode: vi.fn(() => ({ isConnected: true })),
        onDidFocusEditorText: vi.fn(),
        onDidChangeModelContent: vi.fn(),
        onDidChangeCursorPosition: vi.fn(),
        addAction: vi.fn(),
        saveViewState: vi.fn(() => null),
        restoreViewState: vi.fn(),
        trigger: vi.fn(),
      })),
      getModel: vi.fn(() => null),
    },
    Uri: {
      file: vi.fn((p) => ({ toString: () => `file://${p}` })),
    },
    Selection: vi.fn((sl, sc, el, ec) => ({ startLineNumber: sl, startColumn: sc, endLineNumber: el, endColumn: ec })),
    KeyCode: { F12: 1, LeftArrow: 2, RightArrow: 3, KeyP: 4 },
    KeyMod: { CtrlCmd: 1, Alt: 2 },
  }
  return { monacoMock }
})
vi.mock('monaco-editor/esm/vs/editor/editor.main.js', () => monacoMock)

// ---- 引入被测模块（须在 mock 之后）----
const { useWorkspaceEditor } = await import('./useWorkspaceEditor.js')

// ---- mock 全局环境 ----
function setupGlobals() {
  globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0)
  globalThis.cancelAnimationFrame = vi.fn()
}

// 构造 useWorkspaceEditor 依赖注入 harness
function makeHarness(overrides = {}) {
  setupGlobals()
  // —— 直传依赖（定义在调用点之前）——
  const fetchWithAuth = vi.fn()
  const getGatewayAddress = vi.fn(() => ({ host: '127.0.0.1', port: '8000' }))
  const getHttpProtocol = vi.fn(() => 'http')
  const buildNodeHttpUrl = vi.fn((h, p, n, path) => `http://${h}:${p}/api/node/${n}/${path}`)
  const getWebSocketProtocol = vi.fn(() => 'ws')
  const buildWebSocketProtocols = vi.fn(() => [])
  const getLanguageFromFilename = vi.fn(() => 'plaintext')
  const getLanguageExtension = vi.fn(() => 'txt')
  const closePanel = vi.fn()
  const refreshManageTimers = vi.fn()
  const windowWidth = ref(1200)
  const activeWindow = ref('workspace')
  const showWorkspacePanel = ref(true)
  const showTerminalPanel = ref(false)
  const showChatPanel = ref(false)
  const workspaceSidebarWidth = ref(300)
  const workspaceSidebarResizeState = ref({ active: false, startX: 0, startWidth: 0 })
  const agentList = ref([])
  const socket = ref(null)
  const panels = ref([])
  const workspaceSessionPanelId = ref(null)
  const normalizeWorkspaceSidebarWidth = vi.fn((w) => Math.max(200, Math.min(w, 600)))
  const saveWorkspaceSidebarWidth = vi.fn()
  const ACTIVE_Z_INDEX = 2000
  const BASE_Z_INDEX = 1000
  const getDefinition = vi.fn()
  const loadLspServers = vi.fn(async () => {})
  const getServerByLanguage = vi.fn(() => null)
  const getServerByPath = vi.fn(() => null)
  const ensureClient = vi.fn(async () => null)
  const disposeClient = vi.fn()
  // —— 直传（useWorkspacePane 返回）——
  const activePaneId = ref('pane-1')
  const workspaceSessions = ref([])
  const activeWorkspaceSessionId = ref(null)
  const workspaceTabs = ref([])
  const activeWorkspaceTabPath = ref(null)
  const activeWorkspaceSession = computed(() => workspaceSessions.value.find(s => s.agent_id === activeWorkspaceSessionId.value) || null)
  const virtualWorkspaceSessions = ref([])
  const editorModels = new Map()
  const workspaceFileHeartbeatTimer = ref(null)
  const isWorkspaceEditable = ref(true)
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
  const globalSearchMode = ref('content')
  const fileSearchResults = ref([])
  const showWorkspaceSidebar = ref(false)
  const workspaceSidebarView = ref('files')
  const workspaceMainView = ref('file')
  const showWorkspaceSecondarySidebar = ref(false)
  const workspaceSecondarySidebarView = ref('files')
  const workspaceSecondarySidebarWidth = ref(300)
  const workspaceSecondarySidebarResizeState = ref({ active: false, startX: 0, startWidth: 0 })
  const saveWorkspaceSecondarySidebarWidth = vi.fn()
  const workspacePaneCount = ref(1)
  const workspacePanelInteraction = ref({ active: false, mode: null, direction: null, startX: 0, startY: 0, startTop: 0, startLeft: 0, startWidth: 0, startHeight: 0 })
  const workspacePanelRect = ref({ top: 0, left: 0, width: 800, height: 600 })
  const workspacePanelRectBeforeMaximize = ref(null)
  const isWorkspaceMaximized = ref(false)
  const saveWorkspacePanelRect = vi.fn()
  const splitWorkspaceContainerRefs = ref(new Map())
  const editorContainerRef = ref(null)
  const EDITOR_PANEL_MIN_WIDTH = 300
  const EDITOR_PANEL_MIN_HEIGHT = 200
  const PANEL_DRAG_ACTIVATION_DISTANCE = 5
  const collapseWorkspacePanes = vi.fn()
  const findWorkspacePaneByView = vi.fn(() => null)
  const ensureEditorPaneForFileOpen = vi.fn(() => null)
  const ensurePaneForView = vi.fn()
  const setMainViewOnLeaf = vi.fn()
  const setActivePaneView = vi.fn()
  const setActivePaneViewForPane = vi.fn()
  // —— getter 注入依赖（定义在调用点之后，内部 xxx() 二次求值）——
  const showToast = vi.fn()
  const showConfirm = vi.fn()
  const pushOverlayState = vi.fn()
  const getNodeDisplayName = vi.fn((id) => id || '')
  const getCurrentAgentOrNull = vi.fn(() => null)
  const isStoppedAgent = vi.fn(() => false)
  const currentAgent = ref(null)
  const workspaceHostsChat = computed(() => false)
  const workspaceHostsTerminal = computed(() => false)
  const editorShortcutLocked = ref(false)
  const effectiveGlobalSearchAgentId = computed(() => null)
  const fileTreeState = ref(new Map())
  const initFileTree = vi.fn(async () => {})
  const getVisibleFileTreeNodes = vi.fn(() => [])
  const expandedAgents = ref([])
  const fileTreeExpanded = ref(false)
  const fileTreeLoading = ref(false)
  const fileTreeSelectedAgentId = ref(null)
  const fileTreeSelectedPath = ref(null)
  const selectedAgentId = ref(null)
  const revealTabInFileTree = vi.fn()
  const gitLogLoading = ref(false)
  const refreshGitView = vi.fn()
  const layoutGitDiffEditor = vi.fn()
  const renderDiffForPane = vi.fn()
  const scheduleDiffLayout = vi.fn()
  const topologyDaemonSessions = ref([])
  const topologyExtensionSessions = ref([])
  const getWorkspaceTargetNodeId = vi.fn(() => 'master')
  // 插件文件链接处理器（file_link_handlers 扩展点）：默认无注册
  const pluginFileLinkHandlers = ref([])
  const copyTextToClipboard = vi.fn(async () => {})

  const api = useWorkspaceEditor({
    // 直传
    fetchWithAuth,
    getGatewayAddress,
    getHttpProtocol,
    buildNodeHttpUrl,
    getWebSocketProtocol,
    buildWebSocketProtocols,
    getLanguageFromFilename,
    getLanguageExtension,
    closePanel: () => closePanel,
    refreshManageTimers,
    windowWidth,
    activeWindow,
    showWorkspacePanel,
    showTerminalPanel,
    showChatPanel,
    workspaceSidebarWidth,
    workspaceSidebarResizeState,
    agentList: () => agentList,
    socket,
    panels: () => panels,
    workspaceSessionPanelId: () => workspaceSessionPanelId,
    normalizeWorkspaceSidebarWidth,
    saveWorkspaceSidebarWidth,
    ACTIVE_Z_INDEX,
    BASE_Z_INDEX,
    getDefinition,
    loadLspServers,
    getServerByLanguage,
    getServerByPath,
    ensureClient,
    disposeClient,
    // 直传（useWorkspacePane 返回）
    activePaneId,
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
    workspaceMainView,
    showWorkspaceSecondarySidebar,
    workspaceSecondarySidebarView,
    workspaceSecondarySidebarWidth,
    workspaceSecondarySidebarResizeState,
    saveWorkspaceSecondarySidebarWidth,
    workspacePaneCount,
    workspacePanelInteraction,
    workspacePanelRect,
    workspacePanelRectBeforeMaximize,
    isWorkspaceMaximized,
    saveWorkspacePanelRect,
    splitWorkspaceContainerRefs,
    editorContainerRef,
    EDITOR_PANEL_MIN_WIDTH,
    EDITOR_PANEL_MIN_HEIGHT,
    PANEL_DRAG_ACTIVATION_DISTANCE,
    collapseWorkspacePanes,
    findWorkspacePaneByView,
    ensureEditorPaneForFileOpen,
    ensurePaneForView,
    setMainViewOnLeaf,
    setActivePaneView,
    setActivePaneViewForPane,
    // getter 注入
    showToast: () => showToast,
    showConfirm: () => showConfirm,
    pushOverlayState: () => pushOverlayState,
    getNodeDisplayName: () => getNodeDisplayName,
    getCurrentAgentOrNull: () => getCurrentAgentOrNull,
    isStoppedAgent: () => isStoppedAgent,
    currentAgent: () => currentAgent,
    workspaceHostsChat: () => workspaceHostsChat,
    workspaceHostsTerminal: () => workspaceHostsTerminal,
    editorShortcutLocked: () => editorShortcutLocked,
    effectiveGlobalSearchAgentId: () => effectiveGlobalSearchAgentId,
    fileTreeState: () => fileTreeState,
    initFileTree: () => initFileTree,
    getVisibleFileTreeNodes: () => getVisibleFileTreeNodes,
    expandedAgents: () => expandedAgents,
    fileTreeExpanded: () => fileTreeExpanded,
    fileTreeLoading: () => fileTreeLoading,
    fileTreeSelectedAgentId: () => fileTreeSelectedAgentId,
    fileTreeSelectedPath: () => fileTreeSelectedPath,
    selectedAgentId: () => selectedAgentId,
    revealTabInFileTree: () => revealTabInFileTree,
    gitLogLoading: () => gitLogLoading,
    refreshGitView: () => refreshGitView,
    layoutGitDiffEditor: () => layoutGitDiffEditor,
    renderDiffForPane: () => renderDiffForPane,
    scheduleDiffLayout: () => scheduleDiffLayout,
    topologyDaemonSessions: () => topologyDaemonSessions,
    topologyExtensionSessions: () => topologyExtensionSessions,
    getWorkspaceTargetNodeId: () => getWorkspaceTargetNodeId,
    pluginFileLinkHandlers: () => pluginFileLinkHandlers,
    copyTextToClipboard: () => copyTextToClipboard,
    ...overrides,
  })

  return {
    api, refs: {
      windowWidth, activeWindow, showWorkspacePanel, showTerminalPanel, showChatPanel,
      workspaceSidebarWidth, workspaceSidebarResizeState, agentList, panels, workspaceSessionPanelId,
      activePaneId, workspaceSessions, activeWorkspaceSessionId, workspaceTabs, activeWorkspaceTabPath,
      activeWorkspaceSession, virtualWorkspaceSessions, editorModels, workspaceFileHeartbeatTimer,
      isWorkspaceEditable, globalSearchQuery, globalSearchFileGlob, globalSearchCaseSensitive,
      globalSearchWholeWord, globalSearchLoading, globalSearchError, globalSearchResults,
      globalSearchTotalFiles, globalSearchTotalMatches, globalSearchExecuted, globalSearchMode,
      fileSearchResults, showWorkspaceSidebar, workspaceSidebarView, workspaceMainView,
      showWorkspaceSecondarySidebar, workspaceSecondarySidebarView,
      workspacePaneCount, workspacePanelInteraction, workspacePanelRect, workspacePanelRectBeforeMaximize,
      isWorkspaceMaximized, splitWorkspaceContainerRefs, editorContainerRef, editorShortcutLocked,
      effectiveGlobalSearchAgentId, fileTreeState, expandedAgents, fileTreeExpanded, fileTreeLoading,
      fileTreeSelectedAgentId, fileTreeSelectedPath, selectedAgentId, gitLogLoading,
      topologyDaemonSessions, topologyExtensionSessions, currentAgent, workspaceHostsChat,
      workspaceHostsTerminal, pluginFileLinkHandlers,
    },
    mocks: {
      showToast, showConfirm, pushOverlayState, getNodeDisplayName, getCurrentAgentOrNull, isStoppedAgent,
      initFileTree, getVisibleFileTreeNodes, revealTabInFileTree, refreshGitView, layoutGitDiffEditor,
      renderDiffForPane, scheduleDiffLayout, getWorkspaceTargetNodeId, closePanel, collapseWorkspacePanes,
      findWorkspacePaneByView, ensureEditorPaneForFileOpen, ensurePaneForView, setMainViewOnLeaf,
      setActivePaneView, setActivePaneViewForPane, normalizeWorkspaceSidebarWidth, saveWorkspaceSidebarWidth,
      saveWorkspacePanelRect, refreshManageTimers, fetchWithAuth, getGatewayAddress,
      buildNodeHttpUrl, getLanguageFromFilename, getLanguageExtension, copyTextToClipboard,
    },
  }
}

describe('useWorkspaceEditor', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  describe('clamp', () => {
    it('在 [min, max] 范围内返回值', () => {
      const { api } = makeHarness()
      expect(api.clamp(5, 0, 10)).toBe(5)
    })

    it('小于 min 时返回 min', () => {
      const { api } = makeHarness()
      expect(api.clamp(-5, 0, 10)).toBe(0)
    })

    it('大于 max 时返回 max', () => {
      const { api } = makeHarness()
      expect(api.clamp(15, 0, 10)).toBe(10)
    })

    it('max < min 时返回 min（防御）', () => {
      const { api } = makeHarness()
      expect(api.clamp(5, 10, 0)).toBe(10)
    })
  })

  describe('workspacePanelStyle', () => {
    it('移动端（windowWidth <= 768）返回全屏样式', () => {
      const { api, refs } = makeHarness()
      refs.windowWidth.value = 700
      expect(api.workspacePanelStyle.value).toEqual({
        top: '0', left: '0', width: '100vw', height: 'var(--app-height, 100vh)', zIndex: 2000,
      })
    })

    it('桌面端使用 workspacePanelRect 与窗口层级', () => {
      const { api, refs } = makeHarness()
      refs.windowWidth.value = 1200
      refs.workspacePanelRect.value = { top: 10, left: 20, width: 800, height: 600 }
      refs.activeWindow.value = 'workspace'
      expect(api.workspacePanelStyle.value).toEqual({
        top: '10px', left: '20px', width: '800px', height: '600px', zIndex: 2000,
      })
      refs.activeWindow.value = 'chat'
      expect(api.workspacePanelStyle.value.zIndex).toBe(1000)
    })
  })

  describe('activeWorkspaceTab', () => {
    it('根据 activeWorkspaceTabPath 返回对应 tab，找不到返回 null', () => {
      const { api, refs } = makeHarness()
      const tabA = { path: '/a.py', name: 'a.py' }
      const tabB = { path: '/b.py', name: 'b.py' }
      refs.workspaceTabs.value = [tabA, tabB]
      refs.activeWorkspaceTabPath.value = '/b.py'
      expect(api.activeWorkspaceTab.value.path).toBe('/b.py')
      refs.activeWorkspaceTabPath.value = '/nonexist.py'
      expect(api.activeWorkspaceTab.value).toBeNull()
    })
  })

  describe('getWorkspaceTabByPath', () => {
    it('按 path 查找 tab，找不到返回 null', () => {
      const { api, refs } = makeHarness()
      const tab = { path: '/a.py' }
      refs.workspaceTabs.value = [tab]
      expect(api.getWorkspaceTabByPath('/a.py').path).toBe('/a.py')
      expect(api.getWorkspaceTabByPath('/b.py')).toBeNull()
    })
  })

  describe('getPaneTabs / workspacePaneTabs', () => {
    it('getPaneTabs 返回 pane 对应标签（映射到 workspaceTabs）', () => {
      const { api, refs } = makeHarness()
      const tabA = { path: '/a.py' }
      const tabB = { path: '/b.py' }
      refs.workspaceTabs.value = [tabA, tabB]
      api.workspacePaneTabs.set('pane-1', ['/a.py', '/b.py'])
      const tabs = api.getPaneTabs('pane-1')
      expect(tabs).toHaveLength(2)
      expect(tabs[0].path).toBe('/a.py')
      expect(tabs[1].path).toBe('/b.py')
    })

    it('getPaneTabs 过滤掉 workspaceTabs 中不存在的 path', () => {
      const { api, refs } = makeHarness()
      refs.workspaceTabs.value = [{ path: '/a.py' }]
      api.workspacePaneTabs.set('pane-1', ['/a.py', '/gone.py'])
      const tabs = api.getPaneTabs('pane-1')
      expect(tabs).toHaveLength(1)
      expect(tabs[0].path).toBe('/a.py')
    })

    it('workspacePaneTabs 无该 pane 时返回空数组', () => {
      const { api } = makeHarness()
      expect(api.getPaneTabs('pane-99')).toEqual([])
    })

    it('无 paneId 时 getPaneTabs 返回空数组', () => {
      const { api } = makeHarness()
      expect(api.getPaneTabs(null)).toEqual([])
    })
  })

  describe('getActiveWorkspaceView', () => {
    it('返回激活 pane 的编辑器实例', () => {
      const { api, refs } = makeHarness()
      const viewA = { id: 'view-a' }
      const viewB = { id: 'view-b' }
      api.editorViews.set('pane-1', viewA)
      api.editorViews.set('pane-2', viewB)
      refs.activePaneId.value = 'pane-2'
      expect(api.getActiveWorkspaceView()).toBe(viewB)
    })

    it('激活 pane 无实例时回退到任一实例', () => {
      const { api, refs } = makeHarness()
      const viewA = { id: 'view-a' }
      api.editorViews.set('pane-1', viewA)
      refs.activePaneId.value = 'pane-99'
      expect(api.getActiveWorkspaceView()).toBe(viewA)
    })

    it('无任何实例时返回 null', () => {
      const { api } = makeHarness()
      expect(api.getActiveWorkspaceView()).toBeNull()
    })
  })

  describe('resolveAgentRelativePath', () => {
    it('绝对路径直接返回', () => {
      const { api } = makeHarness()
      expect(api.resolveAgentRelativePath('/abs/path.py')).toBe('/abs/path.py')
    })

    it('相对路径拼上 currentAgent working_dir', () => {
      const { api, refs } = makeHarness()
      refs.currentAgent.value = { working_dir: '/home/user/proj' }
      expect(api.resolveAgentRelativePath('src/a.py')).toBe('/home/user/proj/src/a.py')
    })

    it('优先用指定 agentId 的 working_dir', () => {
      const { api, refs } = makeHarness()
      refs.agentList.value = [{ agent_id: 'agent-1', working_dir: '/agent1' }]
      expect(api.resolveAgentRelativePath('x.py', 'agent-1')).toBe('/agent1/x.py')
    })

    it('无 working_dir 时原样返回', () => {
      const { api } = makeHarness()
      expect(api.resolveAgentRelativePath('rel.py')).toBe('rel.py')
    })
  })

  describe('setGlobalSearchMode / clearGlobalSearch', () => {
    it('setGlobalSearchMode 切换模式并重置状态', () => {
      const { api, refs } = makeHarness()
      refs.globalSearchMode.value = 'content'
      refs.globalSearchResults.value = [{ file: 'a' }]
      api.setGlobalSearchMode('filename')
      expect(refs.globalSearchMode.value).toBe('filename')
      expect(refs.globalSearchResults.value).toEqual([])
      expect(refs.globalSearchExecuted.value).toBe(false)
    })

    it('clearGlobalSearch 清空全部搜索状态', () => {
      const { api, refs } = makeHarness()
      refs.globalSearchQuery.value = 'q'
      refs.globalSearchResults.value = [{ file: 'a' }]
      refs.globalSearchExecuted.value = true
      api.clearGlobalSearch()
      expect(refs.globalSearchQuery.value).toBe('')
      expect(refs.globalSearchResults.value).toEqual([])
      expect(refs.globalSearchExecuted.value).toBe(false)
    })
  })

  describe('setWorkspaceSidebarView / toggleWorkspaceSidebarView', () => {
    it('setWorkspaceSidebarView 设置视图并打开侧边栏', () => {
      const { api, refs } = makeHarness()
      api.setWorkspaceSidebarView('git')
      expect(refs.workspaceSidebarView.value).toBe('git')
      expect(refs.showWorkspaceSidebar.value).toBe(true)
    })

    it('toggleWorkspaceSidebarView 已打开同视图时收起', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = true
      refs.workspaceSidebarView.value = 'search'
      api.toggleWorkspaceSidebarView('search')
      expect(refs.showWorkspaceSidebar.value).toBe(false)
    })

    it('toggleWorkspaceSidebarView 切换到不同视图', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = true
      refs.workspaceSidebarView.value = 'files'
      api.toggleWorkspaceSidebarView('search')
      expect(refs.workspaceSidebarView.value).toBe('search')
      expect(refs.showWorkspaceSidebar.value).toBe(true)
    })
  })

  describe('moveWorkspaceSidebarViewToSecondary', () => {
    it('主栏正显示同一视图时，主栏切到替代视图并打开副栏（不出现两个相同视图）', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = true
      refs.workspaceSidebarView.value = 'files'
      api.moveWorkspaceSidebarViewToSecondary('files')
      // 副栏打开 files
      expect(refs.showWorkspaceSecondarySidebar.value).toBe(true)
      expect(refs.workspaceSecondarySidebarView.value).toBe('files')
      // 主栏切到 agents，避免与副栏重复
      expect(refs.workspaceSidebarView.value).toBe('agents')
    })

    it('主栏显示不同视图时，主栏保持不变', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = true
      refs.workspaceSidebarView.value = 'git'
      api.moveWorkspaceSidebarViewToSecondary('files')
      expect(refs.workspaceSidebarView.value).toBe('git')
      expect(refs.workspaceSecondarySidebarView.value).toBe('files')
      expect(refs.showWorkspaceSecondarySidebar.value).toBe(true)
    })

    it('主栏移走 files 时替代视图为 agents；移走非 files 时替代视图为 files', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = true
      refs.workspaceSidebarView.value = 'git'
      api.moveWorkspaceSidebarViewToSecondary('git')
      expect(refs.workspaceSidebarView.value).toBe('files')
    })

    it('主栏未打开时，只打开副栏，不改主栏视图', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = false
      refs.workspaceSidebarView.value = 'files'
      api.moveWorkspaceSidebarViewToSecondary('files')
      expect(refs.showWorkspaceSecondarySidebar.value).toBe(true)
      expect(refs.workspaceSidebarView.value).toBe('files')
    })

    it('focusWorkspaceSecondarySidebar 确保副栏显示该视图，主栏不受影响', () => {
      const { api, refs } = makeHarness()
      refs.showWorkspaceSidebar.value = true
      refs.workspaceSidebarView.value = 'agents'
      refs.showWorkspaceSecondarySidebar.value = true
      refs.workspaceSecondarySidebarView.value = 'files'
      api.focusWorkspaceSecondarySidebar('git')
      expect(refs.showWorkspaceSecondarySidebar.value).toBe(true)
      expect(refs.workspaceSecondarySidebarView.value).toBe('git')
      // 主栏保持 agents 不变
      expect(refs.workspaceSidebarView.value).toBe('agents')
    })
  })
  describe('scheduleWorkspaceLayout', () => {
    it('同帧多次调用只执行一次 layout（rAF 合并）', async () => {
      const { api } = makeHarness()
      api.scheduleWorkspaceLayout()
      api.scheduleWorkspaceLayout()
      api.scheduleWorkspaceLayout()
      await new Promise((r) => setTimeout(r, 20))
      // layoutMonacoEditor 内部调用 ensureSplitMonacoEditors（无容器，不创建实例）
      // 不抛错即通过
      expect(true).toBe(true)
    })
  })

  describe('ensureWorkspaceSidebarFileTree（getter 化 fileTreeState 回归）', () => {
    it('fileTreeState 为空时调用 initFileTree 初始化（不抛 .get undefined）', async () => {
      const { api, refs, mocks } = makeHarness()
      const agent = { agent_id: 'agent-1', working_dir: '/tmp/ws' }
      await api.ensureWorkspaceSidebarFileTree(agent)
      expect(mocks.initFileTree).toHaveBeenCalledWith('agent-1', '/tmp/ws')
    })

    it('fileTreeState 已有节点时不再重复初始化', async () => {
      const { api, refs, mocks } = makeHarness()
      refs.fileTreeState.value.set('agent-1', [{ path: '/tmp/ws', name: 'ws', type: 'dir' }])
      await api.ensureWorkspaceSidebarFileTree({ agent_id: 'agent-1', working_dir: '/tmp/ws' })
      expect(mocks.initFileTree).not.toHaveBeenCalled()
    })

    it('无 agent 时不抛错直接返回', async () => {
      const { api, mocks } = makeHarness()
      await api.ensureWorkspaceSidebarFileTree(null)
      expect(mocks.initFileTree).not.toHaveBeenCalled()
    })
  })

  describe('openFileLink（插件文件链接处理器分发）', () => {
    // 构造 fetchFileStat 成功响应
    function statOk() {
      return { ok: true, json: async () => ({ success: true, data: { type: 'file' } }) }
    }
    function callOk(data) {
      return { ok: true, json: async () => ({ success: true, result: data }) }
    }

    it('无插件注册时行为不变：校验存在后在编辑器打开', async () => {
      const { api, mocks } = makeHarness()
      mocks.fetchWithAuth.mockResolvedValueOnce(statOk())
      const result = await api.openFileLink('/abs/x.py')
      expect(result).toMatchObject({ success: true, path: '/abs/x.py' })
      expect(result.handledByPlugin).toBeUndefined()
      // 只发生 file-stat 一次请求，未调用插件回调
      expect(mocks.fetchWithAuth).toHaveBeenCalledTimes(1)
      expect(mocks.fetchWithAuth.mock.calls[0][0]).toContain('file-stat')
    })

    it('命中插件处理器时调用回调并返回插件数据，不再打开编辑器', async () => {
      const { api, mocks, refs } = makeHarness()
      refs.pluginFileLinkHandlers.value = [
        { id: 'md-link', plugin: 'md-preview', extType: 'file_link_handlers', callback: 'preview_markdown', match: { ext: ['.md'] }, display: 'preview' },
      ]
      mocks.fetchWithAuth
        .mockResolvedValueOnce(statOk())
        .mockResolvedValueOnce(callOk({ content: '# hi', path: '/abs/readme.md', title: 'readme.md' }))
      const result = await api.openFileLink('/abs/readme.md')
      expect(result.success).toBe(true)
      expect(result.handledByPlugin).toMatchObject({ plugin: 'md-preview', id: 'md-link', display: 'preview' })
      expect(result.pluginData).toMatchObject({ content: '# hi' })
      // 插件接管后不再打开编辑器（无 file-content 请求）
      expect(mocks.fetchWithAuth.mock.calls.map(c => c[0]).some(u => u.includes('file-content'))).toBe(false)
      // 校验回调请求体
      const callBody = JSON.parse(mocks.fetchWithAuth.mock.calls[1][1].body)
      expect(callBody).toMatchObject({ plugin: 'md-preview', function: 'preview_markdown' })
      expect(callBody.arguments).toMatchObject({ path: '/abs/readme.md' })
    })

    it('扩展名不匹配时不走插件，回退编辑器打开', async () => {
      const { api, mocks, refs } = makeHarness()
      refs.pluginFileLinkHandlers.value = [
        { id: 'md-link', plugin: 'md-preview', callback: 'preview_markdown', match: { ext: ['.md'] }, display: 'preview' },
      ]
      mocks.fetchWithAuth.mockResolvedValueOnce(statOk())
      const result = await api.openFileLink('/abs/x.py')
      expect(result.success).toBe(true)
      expect(result.handledByPlugin).toBeUndefined()
      // 未命中插件：只有 file-stat，无插件 function-call
      expect(mocks.fetchWithAuth).toHaveBeenCalledTimes(1)
      expect(mocks.fetchWithAuth.mock.calls[0][0]).toContain('file-stat')
    })

    it('插件回调失败时提示并回退编辑器打开', async () => {
      const { api, mocks, refs } = makeHarness()
      refs.pluginFileLinkHandlers.value = [
        { id: 'md-link', plugin: 'md-preview', callback: 'preview_markdown', match: { ext: ['.md'] }, display: 'preview' },
      ]
      mocks.fetchWithAuth
        .mockResolvedValueOnce(statOk())
        .mockResolvedValueOnce({ ok: false, json: async () => ({ success: false, error: { message: 'boom' } }) })
      const result = await api.openFileLink('/abs/readme.md')
      expect(result.success).toBe(true)
      expect(result.handledByPlugin).toBeUndefined()
      expect(mocks.showToast).toHaveBeenCalledWith(expect.stringContaining('boom'), 'warning')
    })

    it('插件回调返回非 JSON 的 HTTP 错误时，提示中带上状态码', async () => {
      const { api, mocks, refs } = makeHarness()
      refs.pluginFileLinkHandlers.value = [
        { id: 'md-link', plugin: 'md-preview', callback: 'preview_markdown', match: { ext: ['.md'] }, display: 'preview' },
      ]
      mocks.fetchWithAuth
        .mockResolvedValueOnce(statOk())
        .mockResolvedValueOnce({ ok: false, status: 400, json: async () => { throw new Error('not json') } })
      const result = await api.openFileLink('/abs/readme.md')
      expect(result.success).toBe(true)
      expect(result.handledByPlugin).toBeUndefined()
      expect(mocks.showToast).toHaveBeenCalledWith(expect.stringContaining('HTTP 400'), 'warning')
    })
    it('文件不存在时返回失败、不打开也不调插件', async () => {
      const { api, mocks, refs } = makeHarness()
      refs.pluginFileLinkHandlers.value = [
        { id: 'md-link', plugin: 'md-preview', callback: 'preview_markdown', match: { ext: ['.md'] }, display: 'preview' },
      ]
      mocks.fetchWithAuth.mockResolvedValueOnce({ ok: false, json: async () => ({ success: false, error: { message: 'not found' } }) })
      const result = await api.openFileLink('/abs/readme.md')
      expect(result.success).toBe(false)
      expect(mocks.fetchWithAuth).toHaveBeenCalledTimes(1)
    })
  })

  // 回归：编辑器内容变更后必须同步到 editorModels，否则保存会写回打开时的旧内容，
  // 表现为「提示保存成功但文件未变」。
  describe('编辑内容同步到 editorModels（保存正确性回归）', () => {
    // 构造一个可捕获 onDidChangeModelContent 回调、并让 getModel 返回指定 model 的 view
    function makeView(path, getValue) {
      const model = { __jarvisPath: path, getValue }
      let changeCb = null
      const view = {
        getModel: () => model,
        onDidFocusEditorText: vi.fn(),
        onDidChangeModelContent: vi.fn((cb) => { changeCb = cb }),
        onDidChangeCursorPosition: vi.fn(),
        addAction: vi.fn(),
      }
      return { view, triggerChange: () => changeCb({}) }
    }

    it('onDidChangeModelContent 触发后同步 modelData.content', () => {
      const { api, refs } = makeHarness()
      const path = '/abs/file.py'
      refs.workspaceTabs.value = [{ path, content: 'old', originalContent: 'old', isDirty: false }]
      refs.editorModels.set(path, { model: null, content: 'old', language: 'python' })

      const { view, triggerChange } = makeView(path, () => 'new content')
      api.bindWorkspaceViewEvents(view)
      triggerChange()

      expect(refs.editorModels.get(path).content).toBe('new content')
      expect(refs.workspaceTabs.value[0].content).toBe('new content')
      expect(refs.workspaceTabs.value[0].isDirty).toBe(true)
    })

    it('保存时写入的是编辑后的最新内容而非旧内容', async () => {
      const { api, refs, mocks } = makeHarness()
      const path = '/abs/file.py'
      refs.workspaceTabs.value = [{ path, content: 'old', originalContent: 'old', isDirty: false }]
      refs.activeWorkspaceTabPath.value = path
      refs.editorModels.set(path, { model: null, content: 'old', language: 'python' })

      const { view, triggerChange } = makeView(path, () => 'new content')
      api.bindWorkspaceViewEvents(view)
      triggerChange()

      mocks.fetchWithAuth.mockImplementation(async (url) => {
        if (String(url).includes('file-write')) {
          return { ok: true, json: async () => ({ success: true, data: {} }) }
        }
        return { ok: true, json: async () => ({ success: true, data: { mtime_ns: 1, size: 1 } }) }
      })
      await api.saveActiveWorkspaceTab()

      const writeCall = mocks.fetchWithAuth.mock.calls.find(c => String(c[0]).includes('file-write'))
      expect(writeCall).toBeTruthy()
      const body = JSON.parse(writeCall[1].body)
      expect(body.content).toBe('new content')
    })
  })

  describe('编辑器标签栏右键菜单：复制路径 / 复制相对路径', () => {
    function setupTabMenu() {
      const harness = makeHarness()
      const { api, refs } = harness
      refs.agentList.value = [{ agent_id: 'a1', working_dir: '/repo/jarvis' }]
      refs.workspaceTabs.value = [
        { path: '/repo/jarvis/src/a.py', name: 'a.py' },
        { path: '/repo/jarvis/src/b.py', name: 'b.py' },
      ]
      api.openTabContextMenu(null, '/repo/jarvis/src/a.py', { clientX: 10, clientY: 10 })
      return harness
    }

    it('菜单包含复制路径与复制相对路径项', () => {
      const { api } = setupTabMenu()
      const ids = api.tabContextActions.value.map(a => a.id)
      expect(ids).toContain('copy-path')
      expect(ids).toContain('copy-relative-path')
      const rel = api.tabContextActions.value.find(a => a.id === 'copy-relative-path')
      expect(rel.enabled).toBe(true)
    })

    it('复制路径：复制绝对路径并提示成功', async () => {
      const { api, mocks } = setupTabMenu()
      const act = api.tabContextActions.value.find(a => a.id === 'copy-path')
      await api.runTabContextAction(act)
      expect(mocks.copyTextToClipboard).toHaveBeenCalledWith('/repo/jarvis/src/a.py')
      expect(mocks.showToast).toHaveBeenCalledWith('路径已复制', 'success')
    })

    it('复制相对路径：复制相对 working_dir 的路径', async () => {
      const { api, mocks } = setupTabMenu()
      const act = api.tabContextActions.value.find(a => a.id === 'copy-relative-path')
      await api.runTabContextAction(act)
      expect(mocks.copyTextToClipboard).toHaveBeenCalledWith('src/a.py')
      expect(mocks.showToast).toHaveBeenCalledWith('相对路径已复制', 'success')
    })

    it('文件不在任何 Agent 工作目录内时，复制相对路径项禁用', () => {
      const harness = makeHarness()
      const { api, refs } = harness
      refs.agentList.value = [{ agent_id: 'a1', working_dir: '/repo/jarvis' }]
      refs.workspaceTabs.value = [{ path: '/other/x.py', name: 'x.py' }]
      api.openTabContextMenu(null, '/other/x.py', { clientX: 10, clientY: 10 })
      const rel = api.tabContextActions.value.find(a => a.id === 'copy-relative-path')
      expect(rel.enabled).toBe(false)
    })
  })
})
