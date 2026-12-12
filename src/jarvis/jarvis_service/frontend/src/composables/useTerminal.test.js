// useTerminal 单元测试
// 覆盖：useTerminalName（终端名称/节点）、useTerminal（execution 终端、独立终端、
// 浮动面板、共享、execution chunks 重建）。mock xterm/WebSocket/ResizeObserver/
// localStorage/DOM，与 useDiff.test.js 风格一致。
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref, nextTick } from 'vue'
import { useTerminal, useTerminalName } from './useTerminal.js'

// ---- mock xterm（用 vi.hoisted 让工厂可引用，且测试内可访问同一实例）----
const { MockTerminal, MockFitAddon } = vi.hoisted(() => {
  class MockTerminal {
    constructor() {
      this.cols = 80
      this.rows = 24
      this.buffer = {
        active: {
          length: 0,
          getLine: () => null,
        },
      }
      this._handlers = {}
      this._keyHandler = null
      this._addons = []
      this.opened = false
      this.disposed = false
      this.focused = false
      this._written = []
    }
    open() { this.opened = true }
    // 模拟真实 xterm AddonManager 的 loadAddon：
    // 1) 把 addon 加入 _addons 数组
    // 2) 把 addon.dispose 替换为 _wrappedAddonDispose（闭包捕获原始 addon）
    // 3) _wrappedAddonDispose 用 _addons[i] === loadedAddon 引用比较，找不到则抛错
    // 这样能真实复现 Vue reactive 深度代理导致的 "Could not dispose an addon that has not been loaded"
    loadAddon(addon) {
      this._addons.push(addon)
      const loadedAddon = addon
      addon.dispose = () => {
        // 模拟 xterm 的 isDisposed 保护：已 dispose 的 addon 直接返回
        if (addon.disposed) return
        // 引用比较：在 _addons 中查找原始 loadedAddon
        // 若 addon 被 Vue 深度代理（Proxy !== 原始对象），永远找不到 → 抛错
        const found = this._addons.some(item => item === loadedAddon)
        if (!found) {
          throw new Error('Could not dispose an addon that has not been loaded')
        }
        addon.disposed = true
        const idx = this._addons.indexOf(loadedAddon)
        if (idx !== -1) this._addons.splice(idx, 1)
      }
    }
    write(data) { this._written.push(data) }
    writeln(data) { this._written.push(data + '\r\n') }
    // 模拟 xterm AddonManager：terminal.dispose() 连带 dispose 已加载的 addon 并从 _addons 移除，
    // 已 dispose 的 addon 再次 dispose 会抛 "Could not dispose an addon that has not been loaded"
    dispose() {
      this.disposed = true
      this._addons.forEach((addon) => {
        addon.disposed = true
        addon.dispose = () => {
          throw new Error('Could not dispose an addon that has not been loaded')
        }
      })
      this._addons = []
    }
    focus() { this.focused = true }
    onData(handler) { this._handlers.onData = handler }
    attachCustomKeyEventHandler(handler) { this._keyHandler = handler }
    getSelection() { return '' }
    getLine() { return null }
  }

  class MockFitAddon {
    constructor() { this.fitted = 0; this.disposed = false }
    fit() { this.fitted += 1 }
    dispose() { this.disposed = true }
  }

  return { MockTerminal, MockFitAddon }
})

vi.mock('xterm', () => ({
  Terminal: MockTerminal,
}))

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: MockFitAddon,
}))
// ---- mock 全局环境 ----
function setupGlobals() {
  // WebSocket
  class MockWebSocket {
    constructor() { this.readyState = 1 } // OPEN
    send = vi.fn()
    close = vi.fn()
  }
  MockWebSocket.OPEN = 1
  MockWebSocket.CONNECTING = 0
  MockWebSocket.CLOSED = 3
  globalThis.WebSocket = MockWebSocket

  // ResizeObserver
  globalThis.ResizeObserver = class {
    constructor(cb) { this.cb = cb }
    observe = vi.fn()
    disconnect = vi.fn()
  }

  // requestAnimationFrame
  globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0)

  // navigator.clipboard
  if (!globalThis.navigator) globalThis.navigator = {}
  globalThis.navigator.clipboard = { writeText: vi.fn().mockResolvedValue(undefined) }

  // window.__jarvisAuthBridge（saveTerminalNameSetting 推送 daemon 时读取 gateway）
  globalThis.__jarvisAuthBridge = { getGateway: () => 'http://127.0.0.1:8000' }

  // window.innerWidth/innerHeight
  Object.defineProperty(globalThis, 'innerWidth', { value: 1400, writable: true, configurable: true })
  Object.defineProperty(globalThis, 'innerHeight', { value: 900, writable: true, configurable: true })
}

function makeHarness() {
  setupGlobals()
  const socket = ref(null)
  const sockets = ref(new Map())
  const currentAgentId = ref('agent-1')
  const currentAgent = ref({ node_id: 'node-1', working_dir: '/tmp' })
  const allOutputs = ref(new Map())
  const isExecuting = ref(false)
  const windowWidth = ref(1400)
  const activeWindow = ref('chat')
  const auth = ref({ token: 'tok', userInfo: { user_id: 'me' } })
  const showTerminalPanel = ref(false)
  const selectedTerminalNodeId = ref('master')
  const availableUserOptions = ref([])

  const getGatewayAddress = vi.fn(() => ({ host: '127.0.0.1', port: '8000' }))
  const fetchWithAuth = vi.fn()
  const getHttpProtocol = vi.fn(() => 'http')
  const sendMessageToAgentById = vi.fn()
  const scrollSessionToBottom = vi.fn()
  const getCurrentAgentNodeId = vi.fn(() => 'node-1')
  const showWorkspaceHostView = vi.fn()
  const clamp = (v, min, max) => Math.min(Math.max(v, min), max)
  const PANEL_DRAG_ACTIVATION_DISTANCE = 5
  const BASE_Z_INDEX = 100
  const ACTIVE_Z_INDEX = 200
  const focusWindow = vi.fn()
  const fetchUserList = vi.fn()
  const showToast = vi.fn()
  const historyStorage = { saveMessage: vi.fn() }

  const api = useTerminal({
    socket,
    sockets,
    currentAgentId,
    currentAgent,
    allOutputs,
    isExecuting,
    windowWidth,
    activeWindow,
    auth,
    showTerminalPanel,
    selectedTerminalNodeId,
    getGatewayAddress,
    fetchWithAuth,
    getHttpProtocol,
    sendMessageToAgentByIdGetter: () => sendMessageToAgentById,
    scrollSessionToBottomGetter: () => scrollSessionToBottom,
    getCurrentAgentNodeId,
    showWorkspaceHostView,
    clamp,
    PANEL_DRAG_ACTIVATION_DISTANCE,
    BASE_Z_INDEX,
    ACTIVE_Z_INDEX,
    focusWindow,
    fetchUserList,
    showToast,
    availableUserOptions,
    historyStorage,
  })

  return {
    api, socket, sockets, currentAgentId, currentAgent, allOutputs, isExecuting,
    windowWidth, activeWindow, auth, showTerminalPanel, selectedTerminalNodeId,
    availableUserOptions, getGatewayAddress, fetchWithAuth, getHttpProtocol,
    sendMessageToAgentById, scrollSessionToBottom, getCurrentAgentNodeId,
    showWorkspaceHostView, focusWindow, fetchUserList, showToast, historyStorage,
  }
}

function makeNameHarness() {
  setupGlobals()
  const auth = ref({ token: 'tok', userInfo: { user_id: 'me' } })
  // getDaemonUrl/syncTokenToDaemon 以 getter 形式传入（返回函数的函数），
  // 与 useTerminalName 内部 getDaemonUrl()() / syncTokenToDaemon()() 调用方式一致
  const getDaemonUrl = vi.fn(() => () => 'http://127.0.0.1:17800')
  const syncTokenToDaemon = vi.fn(() => vi.fn())
  const api = useTerminalName({ auth, getDaemonUrl, syncTokenToDaemon })
  return { api, auth, getDaemonUrl, syncTokenToDaemon }
}

describe('useTerminalName', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('暴露预期接口', () => {
    const { api } = makeNameHarness()
    expect(typeof api.terminalName).toBe('object')
    expect(typeof api.saveTerminalNameSetting).toBe('function')
    expect(typeof api.initTerminalNameFromDaemon).toBe('function')
    expect(typeof api.selectedTerminalNodeId).toBe('object')
  })

  it('selectedTerminalNodeId 默认为 master', () => {
    const { api } = makeNameHarness()
    expect(api.selectedTerminalNodeId.value).toBe('master')
  })

  it('saveTerminalNameSetting 保存并写入 localStorage', () => {
    const { api, syncTokenToDaemon } = makeNameHarness()
    api.saveTerminalNameSetting('my-host')
    expect(api.terminalName.value).toBe('my-host')
    expect(localStorage.getItem('jarvis_terminal_name')).toBe('my-host')
    expect(syncTokenToDaemon).toHaveBeenCalled()
  })

  it('saveTerminalNameSetting 空值回退为空串', () => {
    const { api } = makeNameHarness()
    api.saveTerminalNameSetting('  ')
    expect(api.terminalName.value).toBe('')
  })

  it('initTerminalNameFromDaemon：已有配置时不覆盖', async () => {
    localStorage.setItem('jarvis_terminal_name', 'custom')
    const { api, getDaemonUrl } = makeNameHarness()
    await api.initTerminalNameFromDaemon()
    expect(getDaemonUrl).not.toHaveBeenCalled()
    expect(api.terminalName.value).toBe('custom')
  })

  it('initTerminalNameFromDaemon：无配置时从 daemon 拉取主机名', async () => {
    const { api } = makeNameHarness()
    globalThis.fetch = vi.fn().mockResolvedValue({
      json: vi.fn().mockResolvedValue({ hostname: 'daemon-host' }),
    })
    await api.initTerminalNameFromDaemon()
    expect(api.terminalName.value).toBe('daemon-host')
    expect(localStorage.getItem('jarvis_terminal_name')).toBe('daemon-host')
  })

  it('initTerminalNameFromDaemon：daemon 不可用时保持为空', async () => {
    const { api } = makeNameHarness()
    globalThis.fetch = vi.fn().mockRejectedValue(new Error('down'))
    await api.initTerminalNameFromDaemon()
    expect(api.terminalName.value).toBe('')
  })
})

describe('useTerminal', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
  })
  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('暴露预期接口', () => {
    const { api } = makeHarness()
    expect(typeof api.terminalHosts).toBe('object')
    expect(typeof api.terminals).toBe('object')
    expect(typeof api.getExecutionSessionKey).toBe('function')
    expect(typeof api.terminalSessions).toBe('object')
    expect(typeof api.activeTerminalId).toBe('object')
    expect(typeof api.appendExecution).toBe('function')
    expect(typeof api.setTerminalRef).toBe('function')
    expect(typeof api.closeTerminal).toBe('function')
    expect(typeof api.createTerminal).toBe('function')
    expect(typeof api.switchTerminal).toBe('function')
    expect(typeof api.sendTerminalInput).toBe('function')
    expect(typeof api.sendTerminalResize).toBe('function')
    expect(typeof api.terminalPanelRect).toBe('object')
    expect(typeof api.terminalPanelStyle).toBe('object')
    expect(typeof api.startTerminalPanelMove).toBe('function')
    expect(typeof api.openTerminalShareDialog).toBe('function')
    expect(typeof api.saveTerminalShare).toBe('function')
  })

  describe('getExecutionSessionKey', () => {
    it('拼接 agentId 与 executionId', () => {
      const { api } = makeHarness()
      expect(api.getExecutionSessionKey('agent-1', 'exec-1')).toBe('agent-1:exec-1')
    })
    it('空值回退到默认', () => {
      const { api } = makeHarness()
      expect(api.getExecutionSessionKey('', '')).toBe('unknown-agent:default')
    })
  })

  describe('getTerminalBufferContent', () => {
    it('无 buffer 时返回空串', () => {
      const { api } = makeHarness()
      expect(api.getTerminalBufferContent(null)).toBe('')
      expect(api.getTerminalBufferContent({})).toBe('')
    })
    it('拼接多行内容', () => {
      const { api } = makeHarness()
      const terminal = {
        buffer: {
          active: {
            length: 2,
            getLine: (i) => (i === 0 ? { translateToString: () => 'hello' } : { translateToString: () => 'world' }),
          },
        },
      }
      expect(api.getTerminalBufferContent(terminal)).toBe('hello\nworld')
    })
    it('trimTrailingWhitespace 去除末尾空白', () => {
      const { api } = makeHarness()
      const terminal = {
        buffer: {
          active: {
            length: 1,
            getLine: () => ({ translateToString: () => 'hello   ' }),
          },
        },
      }
      expect(api.getTerminalBufferContent(terminal, true)).toBe('hello')
    })
  })

  describe('clearTerminalCache', () => {
    it('清空指定 agent 的终端缓存', () => {
      const { api } = makeHarness()
      api.terminals.value = [
        { agentId: 'agent-1', sessionKey: 'a' },
        { agentId: 'agent-2', sessionKey: 'b' },
      ]
      api.clearTerminalCache('agent-1')
      expect(api.terminals.value).toEqual([{ agentId: 'agent-2', sessionKey: 'b' }])
    })
    it('无 agentId 时不操作', () => {
      const { api } = makeHarness()
      api.terminals.value = [{ agentId: 'agent-1' }]
      api.clearTerminalCache('')
      expect(api.terminals.value).toHaveLength(1)
    })
  })

  describe('disposeExecutionTerminal', () => {
    it('先 dispose terminal（连带处理已加载的 fitAddon），不单独 dispose fitAddon', () => {
      const { api } = makeHarness()
      const terminal = new MockTerminal()
      const fitAddon = new MockFitAddon()
      terminal.loadAddon(fitAddon)
      const termInfo = {
        terminal,
        fitAddon,
        resizeObserver: { disconnect: vi.fn() },
        hostEl: {},
      }
      api.disposeExecutionTerminal(termInfo)
      expect(terminal.disposed).toBe(true)
      expect(fitAddon.disposed).toBe(true)
      expect(termInfo.terminal).toBeNull()
      expect(termInfo.fitAddon).toBeNull()
      expect(termInfo.hostEl).toBeNull()
    })

    it('重复 dispose（组件重建后 tool_stream_end 再次触发）不抛错', () => {
      const { api } = makeHarness()
      const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
      const terminal = new MockTerminal()
      const fitAddon = new MockFitAddon()
      terminal.loadAddon(fitAddon)
      const termInfo = {
        terminal,
        fitAddon,
        resizeObserver: { disconnect: vi.fn() },
        hostEl: {},
      }
      // 第一次 dispose：terminal.dispose() 连带移除已加载的 fitAddon
      api.disposeExecutionTerminal(termInfo)
      // 第二次 dispose：termInfo.fitAddon 引用指向已被移除的 addon，
      // 修复前会抛 "Could not dispose an addon that has not been loaded"
      expect(() => api.disposeExecutionTerminal(termInfo)).not.toThrow()
      warnSpy.mockRestore()
    })

    it('terminal 为 null 但 fitAddon 残留（异常残留）时单独 dispose fitAddon', () => {
      const { api } = makeHarness()
      const fitAddon = new MockFitAddon()
      const termInfo = {
        terminal: null,
        fitAddon,
        resizeObserver: { disconnect: vi.fn() },
        hostEl: {},
      }
      api.disposeExecutionTerminal(termInfo)
      expect(fitAddon.disposed).toBe(true)
      expect(termInfo.fitAddon).toBeNull()
    })

    it('resizeObserver 断开连接并置空', () => {
      const { api } = makeHarness()
      const resizeObserver = { disconnect: vi.fn() }
      const termInfo = {
        terminal: null,
        fitAddon: null,
        resizeObserver,
        hostEl: {},
      }
      api.disposeExecutionTerminal(termInfo)
      expect(resizeObserver.disconnect).toHaveBeenCalled()
      expect(termInfo.resizeObserver).toBeNull()
    })

    // Issue #251 回归测试：Vue reactive 深度代理会破坏 xterm 内部
    // _addons[i] === loadedAddon 引用比较，导致任何一次 dispose 都抛
    // "Could not dispose an addon that has not been loaded"。
    // 修复：initExecutionTerminal 用 markRaw 包裹 Terminal/FitAddon，避免被深度代理。
    // 本测试走真实 setTerminalRef → initExecutionTerminal 链路，若去掉 markRaw 会红。
    it('真实链路（terminals ref 深度代理场景）dispose 不抛错', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      const el = { parentElement: null, isConnected: true, offsetParent: {} }
      api.setTerminalRef('exec-1', el, 'agent-1')
      const termInfo = api.terminals.value[0]
      // termInfo 来自 reactive 数组（深度代理），但 terminal/fitAddon 应被 markRaw 保护
      expect(termInfo.terminal).toBeInstanceOf(MockTerminal)
      expect(termInfo.fitAddon).toBeInstanceOf(MockFitAddon)
      // dispose 不抛错（markRaw 保证引用比较正常）
      expect(() => api.disposeExecutionTerminal(termInfo)).not.toThrow()
      expect(termInfo.terminal).toBeNull()
      expect(termInfo.fitAddon).toBeNull()
    })

    // Issue #251 回归测试：独立终端（terminalSessions）同样用 markRaw 保护
    it('独立终端真实链路 dispose 不抛错', () => {
      const { api } = makeHarness()
      api.terminalSessions.value.push({
        terminal_id: 't1',
        node_id: 'node-1',
        interpreter: 'bash',
        working_dir: '/tmp',
        terminal: null,
        hostEl: null,
        fitAddon: null,
        resizeObserver: null,
        history: [],
      })
      // 通过 setTerminalHostRef 触发 initIndependentTerminal
      const el = { parentElement: null, isConnected: true, offsetParent: null }
      api.setTerminalHostRef('t1', el)
      const updated = api.terminalSessions.value[0]
      expect(updated.terminal).toBeInstanceOf(MockTerminal)
      // closeTerminal 内部 dispose，不应抛错
      expect(() => api.closeTerminal('t1')).not.toThrow()
      expect(api.terminalSessions.value).toHaveLength(0)
    })
  })

  describe('decodeTerminalBase64', () => {
    it('解码 base64 UTF-8', () => {
      const { api } = makeHarness()
      expect(api.decodeTerminalBase64(btoa('hello'))).toBe('hello')
    })
    it('非法 base64 返回空串', () => {
      const { api } = makeHarness()
      expect(api.decodeTerminalBase64('!!!not-base64!!!')).toBe('')
    })
  })

  describe('createTerminal / createTerminalForSelectedNode / createTerminalForNode / createTerminalForAgent', () => {
    it('createTerminal 无 socket 时跳过', () => {
      const { api, showWorkspaceHostView } = makeHarness()
      api.createTerminal()
      expect(showWorkspaceHostView).not.toHaveBeenCalled()
    })
    it('createTerminal 发送 terminal_create 并显示工作区终端', () => {
      const { api, socket, showWorkspaceHostView } = makeHarness()
      socket.value = new globalThis.WebSocket()
      api.createTerminal()
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_create',
        payload: { node_id: 'node-1', working_dir: '/tmp' },
      }))
      expect(showWorkspaceHostView).toHaveBeenCalledWith('terminal')
    })
    it('createTerminalForSelectedNode 发送所选节点', () => {
      const { api, socket, selectedTerminalNodeId, showWorkspaceHostView } = makeHarness()
      socket.value = new globalThis.WebSocket()
      selectedTerminalNodeId.value = 'node-9'
      api.createTerminalForSelectedNode()
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_create',
        payload: { node_id: 'node-9' },
      }))
      expect(showWorkspaceHostView).toHaveBeenCalledWith('terminal')
    })
    it('createTerminalForNode 发送指定节点', () => {
      const { api, socket, showWorkspaceHostView } = makeHarness()
      socket.value = new globalThis.WebSocket()
      api.createTerminalForNode('node-7')
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_create',
        payload: { node_id: 'node-7' },
      }))
      expect(showWorkspaceHostView).toHaveBeenCalledWith('terminal')
    })
    it('createTerminalForAgent 使用 agent 的 node_id 与 working_dir', () => {
      const { api, socket, showWorkspaceHostView } = makeHarness()
      socket.value = new globalThis.WebSocket()
      api.createTerminalForAgent({ node_id: 'node-3', working_dir: '/home/x' })
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_create',
        payload: { node_id: 'node-3', working_dir: '/home/x' },
      }))
      expect(showWorkspaceHostView).toHaveBeenCalledWith('terminal')
    })
  })

  describe('sendTerminalInput / sendTerminalResize', () => {
    it('sendTerminalInput 发送 terminal_session_input（含 node_id）', () => {
      const { api, socket } = makeHarness()
      socket.value = new globalThis.WebSocket()
      api.terminalSessions.value.push({ terminal_id: 't1', node_id: 'node-1' })
      api.sendTerminalInput('t1', 'ls')
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_session_input',
        payload: { terminal_id: 't1', data: 'ls', node_id: 'node-1' },
      }))
    })
    it('sendTerminalInput 无 socket 时跳过', () => {
      const { api, socket } = makeHarness()
      api.sendTerminalInput('t1', 'ls')
      expect(socket.value).toBeNull()
    })
    it('sendTerminalResize 发送 terminal_session_resize', () => {
      const { api, socket } = makeHarness()
      socket.value = new globalThis.WebSocket()
      api.terminalSessions.value.push({ terminal_id: 't1', node_id: 'node-1' })
      api.sendTerminalResize('t1', 24, 80)
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_session_resize',
        payload: { terminal_id: 't1', rows: 24, cols: 80, node_id: 'node-1' },
      }))
    })
  })

  describe('switchTerminal / closeTerminal', () => {
    it('switchTerminal 切换激活终端并聚焦', async () => {
      const { api } = makeHarness()
      const term = new MockTerminal()
      api.terminalSessions.value.push({ terminal_id: 't1', terminal: term })
      api.switchTerminal('t1')
      expect(api.activeTerminalId.value).toBe('t1')
      await nextTick()
      expect(term.focused).toBe(true)
    })
    it('closeTerminal 移除会话并切换激活', () => {
      const { api } = makeHarness()
      const term = new MockTerminal()
      api.terminalSessions.value.push(
        { terminal_id: 't1', terminal: term },
        { terminal_id: 't2', terminal: new MockTerminal() },
      )
      api.activeTerminalId.value = 't1'
      api.closeTerminal('t1')
      expect(api.terminalSessions.value).toHaveLength(1)
      expect(api.terminalSessions.value[0].terminal_id).toBe('t2')
      expect(api.activeTerminalId.value).toBe('t2')
      expect(term.disposed).toBe(true)
    })
    it('closeTerminal 关闭最后一个终端时 activeTerminalId 置空', () => {
      const { api } = makeHarness()
      api.terminalSessions.value.push({ terminal_id: 't1', terminal: new MockTerminal() })
      api.activeTerminalId.value = 't1'
      api.closeTerminal('t1')
      expect(api.terminalSessions.value).toHaveLength(0)
      expect(api.activeTerminalId.value).toBeNull()
    })
  })

  describe('浮动面板（loadTerminalPanelRect / saveTerminalPanelRect / 交互）', () => {
    it('无保存值时使用默认 rect', () => {
      const { api } = makeHarness()
      expect(api.terminalPanelRect.value).toEqual({
        top: 88,
        left: Math.max(1400 - 824, 16),
        width: 800,
        height: 500,
      })
    })
    it('读取 localStorage 保存的 rect', () => {
      localStorage.setItem('jarvis_terminal_panel_rect', JSON.stringify({ top: 10, left: 20, width: 600, height: 400 }))
      const { api } = makeHarness()
      expect(api.terminalPanelRect.value).toEqual({ top: 10, left: 20, width: 600, height: 400 })
    })
    it('损坏的 localStorage 值回退默认', () => {
      localStorage.setItem('jarvis_terminal_panel_rect', 'not-json')
      const { api } = makeHarness()
      expect(api.terminalPanelRect.value.width).toBe(800)
    })
    it('saveTerminalPanelRect 写入 localStorage', () => {
      const { api } = makeHarness()
      api.terminalPanelRect.value = { top: 5, left: 6, width: 700, height: 300 }
      api.saveTerminalPanelRect()
      expect(JSON.parse(localStorage.getItem('jarvis_terminal_panel_rect'))).toEqual({ top: 5, left: 6, width: 700, height: 300 })
    })
    it('terminalPanelStyle 计算 z-index（激活窗口）', () => {
      const { api, activeWindow } = makeHarness()
      activeWindow.value = 'terminal'
      expect(api.terminalPanelStyle.value.zIndex).toBe(200)
      activeWindow.value = 'chat'
      expect(api.terminalPanelStyle.value.zIndex).toBe(100)
    })
    it('startTerminalPanelMove 移动端忽略', () => {
      const { api, windowWidth } = makeHarness()
      windowWidth.value = 500
      api.startTerminalPanelMove({ target: { closest: () => null }, clientX: 0, clientY: 0 })
      expect(api.terminalPanelInteraction.value.mode).toBeNull()
    })
    it('startTerminalPanelMove 记录起始位置并监听事件', () => {
      const { api } = makeHarness()
      const addSpy = vi.spyOn(document, 'addEventListener')
      api.startTerminalPanelMove({ target: { closest: () => null }, clientX: 100, clientY: 50 })
      expect(api.terminalPanelInteraction.value.mode).toBe('move')
      expect(api.terminalPanelInteraction.value.startX).toBe(100)
      expect(addSpy).toHaveBeenCalledWith('mousemove', expect.any(Function))
      expect(addSpy).toHaveBeenCalledWith('mouseup', expect.any(Function))
    })
    it('onTerminalPanelPointerMove 移动面板', () => {
      const { api } = makeHarness()
      api.startTerminalPanelMove({ target: { closest: () => null }, clientX: 100, clientY: 50 })
      // 先超过激活距离
      api.onTerminalPanelPointerMove({ clientX: 120, clientY: 60, preventDefault: () => {} })
      expect(api.terminalPanelInteraction.value.active).toBe(true)
      expect(api.terminalPanelRect.value.left).toBeGreaterThan(0)
    })
    it('stopTerminalPanelInteraction 重置并保存', () => {
      const { api } = makeHarness()
      api.startTerminalPanelMove({ target: { closest: () => null }, clientX: 100, clientY: 50 })
      api.stopTerminalPanelInteraction()
      expect(api.terminalPanelInteraction.value.active).toBe(false)
      expect(api.terminalPanelInteraction.value.mode).toBeNull()
      // saveTerminalPanelRect 是闭包内部函数，验证其写入 localStorage 的副作用
      expect(localStorage.getItem('jarvis_terminal_panel_rect')).toBeTruthy()
    })
  })

  describe('setTerminalRef（execution 终端绑定）', () => {
    it('无 terminal_content/is_finished 时创建并初始化 xterm', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      const el = { parentElement: null, isConnected: true, offsetParent: {} }
      api.setTerminalRef('exec-1', el, 'agent-1')
      expect(api.terminalHosts.value.has('agent-1:exec-1')).toBe(true)
      expect(api.terminals.value).toHaveLength(1)
      const termInfo = api.terminals.value[0]
      expect(termInfo.terminal).toBeInstanceOf(MockTerminal)
      expect(termInfo.terminal.opened).toBe(true)
    })
    it('execution 已有 terminal_content 时不创建 xterm', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', terminal_content: 'done' },
      ])
      const el = { parentElement: null, isConnected: true }
      api.setTerminalRef('exec-1', el, 'agent-1')
      expect(api.terminals.value).toHaveLength(0)
    })
    it('execution 已 finished 且无 content 时不创建 xterm', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', is_finished: true },
      ])
      const el = { parentElement: null, isConnected: true }
      api.setTerminalRef('exec-1', el, 'agent-1')
      expect(api.terminals.value).toHaveLength(0)
    })
    it('元素卸载时清理 host 引用', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      // isConnected=false 表示元素已脱离文档（卸载场景）
      const el = { parentElement: null, isConnected: false }
      api.setTerminalRef('exec-1', el, 'agent-1')
      expect(api.terminalHosts.value.size).toBe(1)
      // 卸载：传 null 且原 host 已脱离文档时清除
      api.setTerminalRef('exec-1', null, 'agent-1')
      expect(api.terminalHosts.value.size).toBe(0)
    })
  })

  describe('appendExecution', () => {
    it('独立终端输出（terminal_ 前缀）写入会话', () => {
      const { api } = makeHarness()
      const term = new MockTerminal()
      api.terminalSessions.value.push({ terminal_id: 't1', terminal: term, history: [] })
      api.appendExecution({ execution_id: 'terminal_t1', event_type: 'stdout', data: 'hi' })
      expect(term._written).toContain('hi')
      expect(api.terminalSessions.value[0].history).toEqual([{ type: 'stdout', data: 'hi' }])
    })
    it('独立终端输出无会话时跳过', () => {
      const { api } = makeHarness()
      api.appendExecution({ execution_id: 'terminal_none', event_type: 'stdout', data: 'hi' })
      expect(api.terminalSessions.value).toHaveLength(0)
    })
    it('execution 输出写入 xterm 并追加 execution_chunks', () => {
      const { api, allOutputs } = makeHarness()
      const term = new MockTerminal()
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', execution_chunks: [] },
      ])
      api.terminals.value.push({
        sessionKey: 'agent-1:exec-1', agentId: 'agent-1', executionId: 'exec-1',
        terminal: term, active: true, ended: false,
      })
      api.appendExecution({ execution_id: 'exec-1', event_type: 'stdout', data: 'out' })
      expect(term._written).toContain('out')
      expect(allOutputs.value.get('agent-1')[0].execution_chunks).toEqual(['out'])
    })
    it('base64 编码数据被解码', () => {
      const { api, allOutputs } = makeHarness()
      const term = new MockTerminal()
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', execution_chunks: [] },
      ])
      api.terminals.value.push({
        sessionKey: 'agent-1:exec-1', agentId: 'agent-1', executionId: 'exec-1',
        terminal: term, active: true, ended: false,
      })
      api.appendExecution({ execution_id: 'exec-1', event_type: 'stdout', data: btoa('decoded'), encoded: true })
      expect(term._written).toContain('decoded')
    })
    it('tool_stream_end 标记结束并保存 terminal_content', () => {
      const { api, allOutputs, isExecuting } = makeHarness()
      const term = new MockTerminal()
      term.buffer = {
        active: {
          length: 1,
          getLine: () => ({ translateToString: () => 'final output' }),
        },
      }
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', execution_chunks: [] },
      ])
      api.terminals.value.push({
        sessionKey: 'agent-1:exec-1', agentId: 'agent-1', executionId: 'exec-1',
        terminal: term, active: true, ended: false,
      })
      isExecuting.value = true
      api.appendExecution({ execution_id: 'exec-1', event_type: 'stdout', message_type: 'tool_stream_end' })
      const msg = allOutputs.value.get('agent-1')[0]
      expect(msg.is_finished).toBe(true)
      expect(msg.terminal_content).toBe('final output')
      expect(isExecuting.value).toBe(false)
      expect(api.terminals.value[0].ended).toBe(true)
    })
  })
  describe('finalizeStaleExecutionTerminals（请求输入时兜底结束残留 xterm）', () => {
    it('把该 Agent 未结束的终端标记完成、保存内容并销毁 xterm', () => {
      const { api, allOutputs, scrollSessionToBottom, historyStorage } = makeHarness()
      const term = new MockTerminal()
      term.buffer = {
        active: {
          length: 1,
          getLine: () => ({ translateToString: () => 'stale output' }),
        },
      }
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', execution_chunks: ['chunk'] },
      ])
      api.terminals.value.push({
        sessionKey: 'agent-1:exec-1', agentId: 'agent-1', executionId: 'exec-1',
        terminal: term, active: true, ended: false,
      })
      api.terminalHosts.value.set('agent-1:exec-1', {})
      const count = api.finalizeStaleExecutionTerminals('agent-1')
      expect(count).toBe(1)
      const msg = allOutputs.value.get('agent-1')[0]
      expect(msg.is_finished).toBe(true)
      expect(msg.terminal_content).toBe('stale output')
      const termInfo = api.terminals.value[0]
      expect(termInfo.ended).toBe(true)
      expect(termInfo.active).toBe(false)
      expect(termInfo.terminal).toBe(null)
      expect(term.disposed).toBe(true)
      expect(api.terminalHosts.value.has('agent-1:exec-1')).toBe(false)
      expect(historyStorage.saveMessage).toHaveBeenCalled()
      expect(scrollSessionToBottom).toHaveBeenCalledWith('agent-1')
    })
    it('buffer 为空时回退到 execution_chunks', () => {
      const { api, allOutputs } = makeHarness()
      const term = new MockTerminal()
      allOutputs.value.set('agent-1', [
        { output_type: 'execution', execution_id: 'exec-1', execution_chunks: ['a', 'b'] },
      ])
      api.terminals.value.push({
        sessionKey: 'agent-1:exec-1', agentId: 'agent-1', executionId: 'exec-1',
        terminal: term, active: true, ended: false,
      })
      api.finalizeStaleExecutionTerminals('agent-1')
      expect(allOutputs.value.get('agent-1')[0].terminal_content).toBe('ab')
    })
    it('不动其他 Agent 的终端', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-2', [
        { output_type: 'execution', execution_id: 'exec-2', execution_chunks: [] },
      ])
      api.terminals.value.push({
        sessionKey: 'agent-2:exec-2', agentId: 'agent-2', executionId: 'exec-2',
        terminal: new MockTerminal(), active: true, ended: false,
      })
      const count = api.finalizeStaleExecutionTerminals('agent-1')
      expect(count).toBe(0)
      expect(api.terminals.value[0].ended).toBe(false)
      expect(api.terminals.value[0].terminal).not.toBe(null)
    })
    it('已结束或未实例化 terminal 的终端不重复处理', () => {
      const { api } = makeHarness()
      api.terminals.value.push(
        {
          sessionKey: 'agent-1:done', agentId: 'agent-1', executionId: 'done',
          terminal: new MockTerminal(), active: false, ended: true,
        },
        {
          sessionKey: 'agent-1:bg', agentId: 'agent-1', executionId: 'bg',
          terminal: null, active: true, ended: false,
        },
      )
      expect(api.finalizeStaleExecutionTerminals('agent-1')).toBe(0)
    })
    it('无 agentId 时安全返回', () => {
      const { api } = makeHarness()
      expect(api.finalizeStaleExecutionTerminals('')).toBe(0)
      expect(api.finalizeStaleExecutionTerminals(null)).toBe(0)
    })
  })
  describe('共享（openTerminalShareDialog / saveTerminalShare）', () => {
    it('openTerminalShareDialog 打开弹窗并拉取用户列表', async () => {
      const { api, fetchUserList, availableUserOptions } = makeHarness()
      availableUserOptions.value = [{ user_id: 'u1', is_admin: false }]
      await api.openTerminalShareDialog('t1')
      expect(api.showTerminalShareModal.value).toBe(true)
      expect(api.editingShareTerminalId.value).toBe('t1')
      expect(fetchUserList).toHaveBeenCalled()
    })
    it('filteredUserOptionsForTerminalShare 排除 owner 与 admin', () => {
      const { api, availableUserOptions } = makeHarness()
      availableUserOptions.value = [
        { user_id: 'me', is_admin: false },
        { user_id: 'admin1', is_admin: true },
        { user_id: 'u2', is_admin: false },
      ]
      const ids = api.filteredUserOptionsForTerminalShare.value.map(u => u.user_id)
      expect(ids).toEqual(['u2'])
    })
    it('saveTerminalShare 无 terminalId 时返回', async () => {
      const { api, fetchWithAuth } = makeHarness()
      await api.saveTerminalShare()
      expect(fetchWithAuth).not.toHaveBeenCalled()
    })
    it('saveTerminalShare 发送 ACL 更新', async () => {
      const { api, fetchWithAuth, showToast } = makeHarness()
      api.editingShareTerminalId.value = 't1'
      api.terminalShareRead.value = ['u1']
      api.terminalShareInteract.value = ['u2']
      fetchWithAuth.mockResolvedValue({ ok: true })
      await api.saveTerminalShare()
      expect(fetchWithAuth).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/terminals/t1/acl',
        expect.objectContaining({ method: 'PUT' })
      )
      expect(showToast).toHaveBeenCalledWith('分享设置已保存', 'success')
      expect(api.showTerminalShareModal.value).toBe(false)
    })
  })
  describe('分屏终端：pane 绑定队列（requestTerminalForPane / consume / cancel）', () => {
    it('暴露分屏终端相关接口', () => {
      const { api } = makeHarness()
      expect(typeof api.requestTerminalForPane).toBe('function')
      expect(typeof api.consumePendingTerminalPaneBinding).toBe('function')
      expect(typeof api.cancelTerminalPaneBinding).toBe('function')
      expect(typeof api.createTerminalForPane).toBe('function')
    })
    it('createTerminalForPane 发送 terminal_create（指定节点），不切换工作区视图', () => {
      const { api, socket, showWorkspaceHostView } = makeHarness()
      socket.value = new globalThis.WebSocket()
      expect(api.createTerminalForPane('pane-2', 'node-5')).toBe(true)
      expect(socket.value.send).toHaveBeenCalledWith(JSON.stringify({
        type: 'terminal_create',
        payload: { node_id: 'node-5' },
      }))
      // 分屏终端由 pane 承载，不需要再切主区域视图
      expect(showWorkspaceHostView).not.toHaveBeenCalled()
    })
    it('createTerminalForPane 无 socket 时返回 false', () => {
      const { api } = makeHarness()
      expect(api.createTerminalForPane('pane-2', 'node-5')).toBe(false)
    })
    it('terminal_created 回包按 FIFO 绑定到登记的 pane', () => {
      const { api } = makeHarness()
      const got = []
      api.requestTerminalForPane('pane-a', (terminalId, paneId) => got.push([paneId, terminalId]))
      api.requestTerminalForPane('pane-b', (terminalId, paneId) => got.push([paneId, terminalId]))
      expect(api.consumePendingTerminalPaneBinding('t1')).toBe(true)
      expect(api.consumePendingTerminalPaneBinding('t2')).toBe(true)
      expect(got).toEqual([['pane-a', 't1'], ['pane-b', 't2']])
    })
    it('队列为空时 consume 返回 false', () => {
      const { api } = makeHarness()
      expect(api.consumePendingTerminalPaneBinding('t1')).toBe(false)
    })
    it('cancelTerminalPaneBinding 撤销指定 pane 的待兑现绑定', () => {
      const { api } = makeHarness()
      const got = []
      api.requestTerminalForPane('pane-a', (terminalId, paneId) => got.push([paneId, terminalId]))
      api.requestTerminalForPane('pane-b', (terminalId, paneId) => got.push([paneId, terminalId]))
      expect(api.cancelTerminalPaneBinding('pane-a')).toBe(true)
      // pane-a 的请求已撤销：下一个回包应绑定到 pane-b
      expect(api.consumePendingTerminalPaneBinding('t1')).toBe(true)
      expect(got).toEqual([['pane-b', 't1']])
      expect(api.consumePendingTerminalPaneBinding('t2')).toBe(false)
    })
    it('createTerminalForPane 无 socket 时撤销已登记的绑定', () => {
      const { api } = makeHarness()
      let called = false
      api.requestTerminalForPane('pane-a', () => { called = true })
      api.createTerminalForPane('pane-a', 'node-5')
      // 绑定已被撤销：后续回包不应命中该 pane
      expect(api.consumePendingTerminalPaneBinding('t1')).toBe(false)
      expect(called).toBe(false)
    })
    it('超时未兑现的绑定被丢弃（不误绑后续终端）', () => {
      vi.useFakeTimers()
      const { api } = makeHarness()
      let called = false
      api.requestTerminalForPane('pane-a', () => { called = true })
      // 超过 PANE_BINDING_TIMEOUT_MS（15s）后才收到回包
      vi.advanceTimersByTime(16000)
      expect(api.consumePendingTerminalPaneBinding('t1')).toBe(false)
      expect(called).toBe(false)
    })
    it('多个 terminal pane 各自持有独立 xterm 实例（多 host 并存）', () => {
      const { api } = makeHarness()
      api.terminalSessions.value.push(
        { terminal_id: 't1', node_id: 'n1', interpreter: 'bash', working_dir: '.', access: 'owner', terminal: null, hostEl: null, fitAddon: null, resizeObserver: null, history: [], pending_output: [] },
        { terminal_id: 't2', node_id: 'n1', interpreter: 'bash', working_dir: '.', access: 'owner', terminal: null, hostEl: null, fitAddon: null, resizeObserver: null, history: [], pending_output: [] },
      )
      const el1 = document.createElement('div')
      const el2 = document.createElement('div')
      document.body.append(el1, el2)
      // 模拟两个 pane 的 host 均已挂载且可见
      for (const el of [el1, el2]) {
        Object.defineProperty(el, 'isConnected', { value: true })
        Object.defineProperty(el, 'clientWidth', { value: 400 })
        Object.defineProperty(el, 'clientHeight', { value: 300 })
        Object.defineProperty(el, 'offsetParent', { value: document.body })
      }
      api.setTerminalHostRef('t1', el1)
      api.setTerminalHostRef('t2', el2)
      const s1 = api.terminalSessions.value.find(t => t.terminal_id === 't1')
      const s2 = api.terminalSessions.value.find(t => t.terminal_id === 't2')
      expect(s1.terminal).toBeTruthy()
      expect(s2.terminal).toBeTruthy()
      // 两个 pane 的 xterm 必须是不同实例，且各自 host 独立
      expect(s1.terminal).not.toBe(s2.terminal)
      // hostEl 存于 independentTerminalHosts（Map，不写入响应式 session，
      // 避免 ref 回调写响应式状态引发重渲染死循环）
      expect(api.independentTerminalHosts.value.get('t1')).toBe(el1)
      expect(api.independentTerminalHosts.value.get('t2')).toBe(el2)
      el1.remove()
      el2.remove()
    })
  })
})

