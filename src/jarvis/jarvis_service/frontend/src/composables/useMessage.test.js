// useMessage 单元测试
// monaco 在 jsdom 不可用，mock 整个 monaco 模块（useMessage 顶层 import monaco-editor 用于 handleEditorOpenFile）
import { describe, it, expect, vi } from 'vitest'
import { ref } from 'vue'
// ---- mock monaco 模块（useMessage 顶层 import monaco-editor 会执行）----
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
const { useMessage } = await import('./useMessage.js')

// 构造测试 harness，注入全部依赖
function makeHarness(overrides = {}) {
  const currentAgentId = ref('agent-1')
  const outputList = ref(null)
  const inputText = ref('')
  const inputBuffers = ref(new Map())
  const panelConfirmData = ref(new Map())
  const inputMode = ref('multi')
  const agentStatuses = ref(new Map())
  const panelInputTexts = ref(new Map())
  const inputRequests = ref(new Map())
  const agentList = ref([])
  const allOutputs = ref(new Map())
  const pendingConfirmAgentId = ref(null)
  const pendingInputAgentId = ref(null)
  const panels = ref([])
  const sockets = ref(new Map())
  const socket = ref(null)
  const inputTip = ref('')
  const panelInputTips = ref(new Map())
  const panelInputModes = ref(new Map())
  const streamingMessages = ref(new Map())
  const bufferPanelAgentId = ref(null)
  const bufferEditText = ref('')
  // 与 App.vue 一致：panelOutputLists 是普通 Map（panelId -> outputList element），非 ref
  const panelOutputLists = new Map()
  const chatName = ref('')
  const username = ref('test-user')
  const showBufferPanel = ref(false)
  const panelInputPasswords = ref(new Map())
  const sessionPanelRefs = ref(new Map())
  const confirmDialog = ref(null)
  const historyOffset = ref(0)
  const hasMoreHistory = ref(true)
  const auth = ref({ password: '' })
  const showConnectModal = ref(false)
  const pipelineStore = ref({})
  const notifyOnExit = ref(true)
  const notifyOnInput = ref(true)

  const isCurrentAgent = vi.fn(() => true)
  const isAutoScrollEnabled = vi.fn(() => true)
  const isAnyModalOpen = vi.fn(() => false)
  const showToast = vi.fn()
  const sendSystemNotification = vi.fn()
  const notifyInputRequest = vi.fn()
  const handleAutoRead = vi.fn()
  const sendMessageToAgent = vi.fn()
  const loadHistoryMessages = vi.fn()
  const getActiveWorkspaceView = vi.fn(() => null)
  const onPipelineEvent = vi.fn()
  const handleChatMessage = vi.fn()
  const resolveAgentRelativePath = vi.fn((path) => path)
  const openWorkspaceFile = vi.fn()
  const getGatewayAddress = vi.fn(() => ({ host: '127.0.0.1', port: '8000' }))
  const buildNodeHttpUrl = vi.fn((host, port, nodeId, path) => `http://${host}:${port}/api/node/${nodeId}/${path}`)
  const fetchWithAuth = vi.fn()
  const showConfirm = vi.fn()
  const connectErrorMessage = ref('')
  const ensureAgentEditorPane = vi.fn()
  const editorModels = new Map()

  const terminalSessions = ref([])
  const appendExecution = vi.fn()
  const getExecutionSessionKey = vi.fn((agentId, executionId) => `${agentId}:${executionId}`)
  const isCreatingTerminalSession = ref(false)
  const terminalCreationTracker = { shouldSwitch: vi.fn(() => true) }
  const activeTerminalId = ref(null)
  const independentTerminalHosts = ref(new Map())
  const initIndependentTerminal = vi.fn()
  const attachTerminalSession = vi.fn()
  const closeTerminal = vi.fn()
  const finalizeStaleExecutionTerminals = vi.fn(() => 0)

  const api = useMessage({
    outputList,
    currentAgentId,
    inputText,
    inputBuffers,
    panelConfirmData,
    inputMode,
    agentStatuses,
    panelInputTexts,
    inputRequests,
    agentList,
    allOutputs,
    pendingConfirmAgentId,
    pendingInputAgentId,
    panels,
    sockets,
    socket,
    inputTip,
    panelInputTips,
    panelInputModes,
    streamingMessages,
    bufferPanelAgentId,
    bufferEditText,
    panelOutputLists,
    chatName,
    username,
    showBufferPanel,
    panelInputPasswords,
    sessionPanelRefs,
    confirmDialog,
    historyOffset,
    hasMoreHistory,
    auth,
    showConnectModal,
    pipelineStore,
    notifyOnExit,
    notifyOnInput,
    isCurrentAgent,
    isAutoScrollEnabled,
    isAnyModalOpen,
    showToast,
    sendSystemNotification,
    notifyInputRequest,
    handleAutoRead,
    sendMessageToAgent,
    loadHistoryMessages,
    getActiveWorkspaceView,
    onPipelineEvent,
    handleChatMessage,
    resolveAgentRelativePath,
    openWorkspaceFile,
    getGatewayAddress,
    buildNodeHttpUrl,
    fetchWithAuth,
    showConfirm,
    terminalSessions,
    appendExecution,
    getExecutionSessionKey,
    isCreatingTerminalSession,
    terminalCreationTracker,
    activeTerminalId,
    independentTerminalHosts,
    initIndependentTerminal,
    attachTerminalSession,
    closeTerminal,
    finalizeStaleExecutionTerminals,
    connectErrorMessageGetter: () => connectErrorMessage,
    ensureAgentEditorPane,
    editorModels,
    ...overrides,
  })
  return {
    api,
    currentAgentId,
    outputList,
    inputText,
    inputBuffers,
    panelConfirmData,
    inputMode,
    agentStatuses,
    panelInputTexts,
    inputRequests,
    agentList,
    allOutputs,
    pendingConfirmAgentId,
    pendingInputAgentId,
    panels,
    sockets,
    socket,
    inputTip,
    panelInputTips,
    panelInputModes,
    streamingMessages,
    bufferPanelAgentId,
    bufferEditText,
    panelOutputLists,
    chatName,
    username,
    showBufferPanel,
    panelInputPasswords,
    sessionPanelRefs,
    confirmDialog,
    historyOffset,
    hasMoreHistory,
    auth,
    showConnectModal,
    notifyOnExit,
    notifyOnInput,
    isCurrentAgent,
    isAutoScrollEnabled,
    isAnyModalOpen,
    showToast,
    sendSystemNotification,
    notifyInputRequest,
    handleAutoRead,
    sendMessageToAgent,
    loadHistoryMessages,
    onPipelineEvent,
    handleChatMessage,
    connectErrorMessage,
    showConfirm,
    terminalSessions,
    finalizeStaleExecutionTerminals,
    appendExecution,
    isCreatingTerminalSession,
    terminalCreationTracker,
    activeTerminalId,
    independentTerminalHosts,
    initIndependentTerminal,
    attachTerminalSession,
    closeTerminal,
  }
}

function makeWs(open = true) {
  return {
    readyState: open ? WebSocket.OPEN : WebSocket.CLOSED,
    sent: [],
    send: vi.fn(function (data) { this.sent.push(data) }),
  }
}

describe('useMessage', () => {
  it('暴露预期接口（32 个符号）', () => {
    const { api } = makeHarness()
    const expected = [
      'syncAgentInputMode', 'handleMessage', 'handleEvalJsRequest', 'handleEditorOpenFile',
      'getEditorSelection', 'sendSelectionToAgent', 'safeSerialize', 'renderMessageHtml',
      'appendOutput', 'scrollSessionToBottom', 'copyToClipboard', 'isCursorAtFirstLine',
      'isCursorAtLastLine', 'pendingFileUploads', 'handleFileUploadResponse', 'uploadImageToNode',
      'insertTextAtCursor', 'closeBufferPanelIfForAgent', 'updateInputBuffer', 'appendToInputBuffer',
      'submitCompletion', 'sendInputDirectly', 'sendInputResult', 'sendBufferedInput',
      'clearBuffer', 'loadBufferToInput', 'saveBufferEdit', 'sendConfirmResult',
      'handlePanelConfirm', 'handlePanelCancelConfirm', 'restoreWaitingConfirmUI', 'sendMessageToAgentById',
    ]
    for (const name of expected) {
      if (name === 'pendingFileUploads') {
        expect(api[name]).toBeInstanceOf(Map)
      } else {
        expect(typeof api[name], name).toBe('function')
      }
    }
  })

  describe('renderMessageHtml', () => {
    it('markdown 消息渲染为 HTML', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({ text: '# 标题', lang: 'markdown' })
      expect(html).toContain('<h1')
    })
    it('diff 消息包装为代码块', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({ text: '--- a\n+++ b', lang: 'diff' })
      expect(html).toContain('diff')
    })
    it('普通文本转义 HTML', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({ text: '<script>alert(1)</script>', lang: 'text' })
      expect(html).not.toContain('<script>')
      expect(html).toContain('&lt;script&gt;')
    })
    it('代码语言包装为 markdown 代码块（语法高亮）', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({ text: 'def hello():\n    print("hi")', lang: 'python' })
      // 应被 marked 渲染为 <pre><code class="language-python"> 代码块
      expect(html).toContain('language-python')
      expect(html).toContain('<pre')
    })
    it('插件渲染器产出的 html 优先于内置渲染（message_renderers 扩展点）', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({
        text: 'raw',
        lang: 'markdown',
        html: '<table><tr><td>插件表格</td></tr></table>',
      })
      expect(html).toBe('<table><tr><td>插件表格</td></tr></table>')
    })
    // 回归：流式消息的 html 是上一帧渲染结果，不能被 payload.html 短路复用。
    // 否则第二帧起直接返回第一帧 html，后续 chunk 全部不渲染（表现为流式卡住，
    // 若首个 chunk 恰为 `<br`，页面只显示一个 `<br`）。
    it('流式消息不复用上一帧 html，每个 chunk 都重新渲染', () => {
      const { api } = makeHarness()
      const msg = { output_type: 'STREAM', text: '', lang: 'markdown', isStreaming: true }
      msg.text += '<br'
      msg.html = api.renderMessageHtml(msg)
      expect(msg.html).toContain('&lt;br')
      // 第二帧：即便 msg.html 已有值（上一帧结果），也必须重新渲染并包含新内容
      msg.text += '后续内容'
      msg.html = api.renderMessageHtml(msg)
      expect(msg.html).toContain('后续内容')
    })
    it('非流式消息仍优先采用插件下发的 html', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({
        output_type: 'stdout',
        text: 'raw',
        lang: 'markdown',
        html: '<div>插件</div>',
      })
      expect(html).toBe('<div>插件</div>')
    })
    it('空 html 视为无效，回退内置渲染', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({ text: '# 标题', lang: 'markdown', html: '   ' })
      expect(html).toContain('<h1')
    })
    it('未知语言保持纯文本转义', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({ text: '# 不是标题', lang: 'unknown_lang' })
      // 未知 lang 不应被当作 markdown 渲染
      expect(html).not.toContain('<h1')
      expect(html).toContain('# 不是标题')
    })
    // 回归：用户多行输入回显必须原样保留换行，不能被当成 markdown 渲染
    it('用户输入回显保留换行（lang=text）', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({
        output_type: 'user_input',
        text: '第一行\n第二行',
        lang: 'text',
      })
      expect(html).toBe('第一行<br>第二行')
    })
    it('用户输入回显不被当作 markdown（即使 lang 被误置为 markdown）', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({
        output_type: 'user_input',
        text: '# 标题\n- 列表项',
        lang: 'markdown',
      })
      expect(html).not.toContain('<h1')
      expect(html).not.toContain('<li>')
      expect(html).toBe('# 标题<br>- 列表项')
    })
    it('用户输入回显中的文件路径仍被链接化', () => {
      const { api } = makeHarness()
      const html = api.renderMessageHtml({
        output_type: 'user_input',
        text: '看下 src/a/b.py\n谢谢',
        lang: 'text',
      })
      expect(html).toContain('data-jarvis-file-path="src/a/b.py"')
      expect(html).toContain('<br>')
    })
  })

  describe('appendOutput', () => {
    it('过滤 __CTRL_C_PRESSED__ 内部控制信号', () => {
      const { api, allOutputs } = makeHarness()
      api.appendOutput({ text: '__CTRL_C_PRESSED__', output_type: 'user_input' }, 'agent-1')
      expect(allOutputs.value.get('agent-1')).toBeUndefined()
    })
    it('追加普通输出到目标 Agent 列表', () => {
      const { api, allOutputs } = makeHarness()
      // 真实行为：allOutputs Map 需预置该 agent 的数组（loadHistoryMessages 会先 set）
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: 'hello', output_type: 'stdout', lang: 'text' }, 'agent-1')
      const items = allOutputs.value.get('agent-1')
      expect(items).toHaveLength(1)
      expect(items[0].text).toBe('hello')
      expect(items[0].agent_id).toBe('agent-1')
      expect(items[0]._stableId).toBeTruthy()
    })
    it('插件渲染器产出的 html 随消息一起进入输出项（message_renderers 扩展点）', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.appendOutput(
        {
          text: 'raw',
          output_type: 'stdout',
          lang: 'text',
          html: '<table><tr><td>插件表格</td></tr></table>',
        },
        'agent-1'
      )
      const items = allOutputs.value.get('agent-1')
      expect(items[0].html).toBe('<table><tr><td>插件表格</td></tr></table>')
    })
    it('未命中插件渲染器时输出项 html 走内置渲染', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: '# 标题', output_type: 'stdout', lang: 'markdown' }, 'agent-1')
      const items = allOutputs.value.get('agent-1')
      expect(items[0].html).toContain('<h1')
    })
    it('markdown 消息的本地图片异步加载后就地替换为 data URL', async () => {
      const fetchWithAuth = vi.fn(async () => ({
        ok: true,
        json: async () => ({ success: true, data: { mime: 'image/png', content_base64: 'AAA' } }),
      }))
      const { api, allOutputs, agentList } = makeHarness({ fetchWithAuth })
      agentList.value = [{ agent_id: 'agent-1', working_dir: '/home/u/proj', node_id: 'master' }]
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: '![a](./imgs/a.png)', output_type: 'stdout', lang: 'markdown' }, 'agent-1')
      const item = allOutputs.value.get('agent-1')[0]
      // 渲染时未命中缓存，保留原始 URL
      expect(item.html).toContain('./imgs/a.png')
      await vi.waitFor(() => {
        expect(item.html).toContain('data:image/png;base64,AAA')
      })
      expect(fetchWithAuth).toHaveBeenCalledTimes(1)
      const [url, options] = fetchWithAuth.mock.calls[0]
      expect(url).toContain('/api/node/master/file-content-base64')
      expect(JSON.parse(options.body).path).toBe('/home/u/proj/imgs/a.png')
    })
    it('非 markdown 消息不发起本地图片请求', () => {
      const fetchWithAuth = vi.fn()
      const { api, allOutputs } = makeHarness({ fetchWithAuth })
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: '![a](./imgs/a.png)', output_type: 'stdout', lang: 'text' }, 'agent-1')
      expect(fetchWithAuth).not.toHaveBeenCalled()
    })
    it('本地图片加载失败时保留原始 URL，不影响正文', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
      const fetchWithAuth = vi.fn(async () => ({ ok: false, json: async () => ({ success: false }) }))
      const { api, allOutputs, agentList } = makeHarness({ fetchWithAuth })
      agentList.value = [{ agent_id: 'agent-1', working_dir: '/home/u/proj', node_id: 'master' }]
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: '![a](./imgs/bad.png)', output_type: 'stdout', lang: 'markdown' }, 'agent-1')
      const item = allOutputs.value.get('agent-1')[0]
      await vi.waitFor(() => expect(fetchWithAuth).toHaveBeenCalledTimes(1))
      expect(item.html).toContain('./imgs/bad.png')
      warn.mockRestore()
    })
    it('execution 消息按 execution_id 去重', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: 'run1', output_type: 'execution', execution_id: 'exec-1' }, 'agent-1')
      api.appendOutput({ text: 'run1-dup', output_type: 'execution', execution_id: 'exec-1' }, 'agent-1')
      const items = allOutputs.value.get('agent-1')
      expect(items).toHaveLength(1)
    })
    it('seq 去重：相同 seq 的消息跳过', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: 'a', output_type: 'stdout', seq: 5 }, 'agent-1')
      api.appendOutput({ text: 'b', output_type: 'stdout', seq: 5 }, 'agent-1')
      const items = allOutputs.value.get('agent-1')
      expect(items).toHaveLength(1)
      expect(items[0].text).toBe('a')
    })
    it('非当前 Agent 且 panel 无独立容器时，不滚动全局 outputList（多 tab 场景）', async () => {
      const { api, allOutputs, panels, panelOutputLists, outputList, isCurrentAgent } = makeHarness()
      // 模拟多 tab：agent-2 的 panel 存在（非激活 tab），但 panelOutputLists 中没有其 DOM
      // （只有激活 tab 的 SessionPanel 被渲染，非激活 tab 的 panelId 取不到 DOM）
      panels.value = [{ id: 'panel-2', agentId: 'agent-2' }]
      // 当前查看的是 agent-1，outputList 是当前激活 tab 的容器
      outputList.value = { scrollTop: 0, scrollHeight: 500 }
      isCurrentAgent.mockReturnValue(false)
      allOutputs.value.set('agent-2', [])
      api.appendOutput({ text: 'background msg', output_type: 'stdout', lang: 'text' }, 'agent-2')
      // 等待 nextTick + requestAnimationFrame
      await new Promise(r => setTimeout(r, 50))
      // 不应把当前激活 tab 的容器滚到底
      expect(outputList.value.scrollTop).toBe(0)
    })
    it('当前 Agent 且无独立 panel 容器时，回退滚动全局 outputList', async () => {
      const { api, allOutputs, panels, outputList, isCurrentAgent } = makeHarness()
      panels.value = []
      outputList.value = { scrollTop: 0, scrollHeight: 500 }
      isCurrentAgent.mockReturnValue(true)
      allOutputs.value.set('agent-1', [])
      api.appendOutput({ text: 'current msg', output_type: 'stdout', lang: 'text' }, 'agent-1')
      await new Promise(r => setTimeout(r, 50))
      expect(outputList.value.scrollTop).toBe(500)
    })
    it('目标 panel 有独立容器时，即使非当前 Agent 也只滚动自身容器，不碰全局 outputList', async () => {
      const { api, allOutputs, panels, panelOutputLists, outputList, isCurrentAgent } = makeHarness()
      const panelEl = { scrollTop: 0, scrollHeight: 300 }
      panels.value = [{ id: 'panel-2', agentId: 'agent-2' }]
      panelOutputLists.set('panel-2', panelEl)
      outputList.value = { scrollTop: 0, scrollHeight: 500 }
      isCurrentAgent.mockReturnValue(false)
      allOutputs.value.set('agent-2', [])
      api.appendOutput({ text: 'panel msg', output_type: 'stdout', lang: 'text' }, 'agent-2')
      await new Promise(r => setTimeout(r, 50))
      expect(panelEl.scrollTop).toBe(300)
      expect(outputList.value.scrollTop).toBe(0)
    })
  })

  describe('handleMessage', () => {
    it('ready：恢复输入请求状态', () => {
      const { api, inputRequests, inputTip, inputMode, pendingInputAgentId, panelInputTips, inputText } = makeHarness()
      inputRequests.value.set('agent-1', { tip: '请回答', mode: 'multi', preset: '默认值' })
      api.handleMessage({ type: 'ready', payload: {}, seq: 1 }, 'agent-1')
      expect(inputTip.value).toBe('请回答')
      expect(inputMode.value).toBe('multi')
      expect(inputText.value).toBe('默认值')
      expect(pendingInputAgentId.value).toBe('agent-1')
      expect(panelInputTips.value.get('agent-1')).toBe('请回答')
    })

    it('output 普通输出：调用 appendOutput', () => {
      const { api, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.handleMessage({ type: 'output', payload: { text: 'hi', output_type: 'stdout' }, seq: 3 }, 'agent-1')
      const items = allOutputs.value.get('agent-1')
      expect(items).toHaveLength(1)
      expect(items[0].text).toBe('hi')
    })

    it('output STREAM_START/CHUNK/END：流式消息合并', () => {
      const { api, allOutputs, streamingMessages } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.handleMessage({ type: 'output', payload: { output_type: 'STREAM_START', text: '' }, seq: 1 }, 'agent-1')
      // STREAM_START 后流式消息进入 allOutputs 与 streamingMessages
      expect(streamingMessages.value.has('agent-1')).toBe(true)
      let items = allOutputs.value.get('agent-1')
      expect(items).toHaveLength(1)
      expect(items[0].output_type).toBe('STREAM')
      // STREAM_CHUNK 累积文本
      api.handleMessage({ type: 'output', payload: { output_type: 'STREAM_CHUNK', text: 'Hello' }, seq: 2 }, 'agent-1')
      api.handleMessage({ type: 'output', payload: { output_type: 'STREAM_CHUNK', text: ' World' }, seq: 3 }, 'agent-1')
      expect(streamingMessages.value.get('agent-1').text).toBe('Hello World')
      // STREAM_END 后流式消息被移除（从 allOutputs 与 streamingMessages）
      api.handleMessage({ type: 'output', payload: { output_type: 'STREAM_END', text: '' }, seq: 4 }, 'agent-1')
      expect(streamingMessages.value.has('agent-1')).toBe(false)
      items = allOutputs.value.get('agent-1')
      expect(items).toHaveLength(0)
    })

    it('input_request：保存输入请求并触发提示音', () => {
      const { api, inputRequests, notifyInputRequest, handleAutoRead, pendingInputAgentId } = makeHarness()
      api.handleMessage({ type: 'input_request', payload: { tip: '输入', mode: 'multi' }, seq: 1 }, 'agent-1')
      expect(pendingInputAgentId.value).toBe('agent-1')
      expect(inputRequests.value.has('agent-1')).toBe(true)
      expect(notifyInputRequest).toHaveBeenCalled()
      expect(handleAutoRead).toHaveBeenCalledWith('agent-1', 'waiting_multi')
    })

    it('input_request（多行）：请求输入前兜底结束残留 xterm', () => {
      const { api, finalizeStaleExecutionTerminals } = makeHarness()
      api.handleMessage({ type: 'input_request', payload: { tip: '输入', mode: 'multi' }, seq: 1 }, 'agent-1')
      expect(finalizeStaleExecutionTerminals).toHaveBeenCalledWith('agent-1')
    })
    it('input_request（单行）：同样兜底结束残留 xterm', () => {
      const { api, finalizeStaleExecutionTerminals } = makeHarness()
      api.handleMessage({ type: 'input_request', payload: { tip: '输入', mode: 'single' }, seq: 1 }, 'agent-1')
      expect(finalizeStaleExecutionTerminals).toHaveBeenCalledWith('agent-1')
    })
    it('confirm：兜底结束残留 xterm', () => {
      const { api, finalizeStaleExecutionTerminals } = makeHarness()
      api.handleMessage({ type: 'confirm', payload: { message: '继续?' }, seq: 1 }, 'agent-1')
      expect(finalizeStaleExecutionTerminals).toHaveBeenCalledWith('agent-1')
    })
    it('input_request：兜底函数抛错不影响输入请求处理', () => {
      const throwing = vi.fn(() => { throw new Error('boom') })
      const { api, inputRequests } = makeHarness({ finalizeStaleExecutionTerminals: throwing })
      api.handleMessage({ type: 'input_request', payload: { tip: 't', mode: 'multi' }, seq: 1 }, 'agent-1')
      expect(inputRequests.value.has('agent-1')).toBe(true)
    })
    it('input_request：缓冲区有内容时直接发送', () => {
      const { api, inputBuffers, sockets } = makeHarness()
      const ws = makeWs(true)
      sockets.value.set('agent-1', ws)
      inputBuffers.value.set('agent-1', '缓冲内容')
      api.handleMessage({ type: 'input_request', payload: { mode: 'multi', request_id: 'req-1' }, seq: 1 }, 'agent-1')
      expect(inputBuffers.value.has('agent-1')).toBe(false)
      expect(ws.sent).toHaveLength(1)
      const sentMsg = JSON.parse(ws.sent[0])
      expect(sentMsg.type).toBe('input_result')
      expect(sentMsg.payload.text).toBe('缓冲内容')
      expect(sentMsg.payload.request_id).toBe('req-1')
    })

    it('confirm：设置确认数据与状态', () => {
      const { api, pendingConfirmAgentId, agentStatuses, panelConfirmData, inputMode, notifyInputRequest } = makeHarness()
      api.handleMessage({ type: 'confirm', payload: { message: '继续?', default: false }, seq: 1 }, 'agent-1')
      expect(pendingConfirmAgentId.value).toBe('agent-1')
      expect(agentStatuses.value.get('agent-1').execution_status).toBe('waiting_confirm')
      expect(panelConfirmData.value.get('agent-1').message).toBe('继续?')
      expect(panelConfirmData.value.get('agent-1').defaultConfirm).toBe(false)
      expect(inputMode.value).toBe('single')
      expect(notifyInputRequest).toHaveBeenCalled()
    })

    it('confirm：用户刚响应过输入时不再重复播放提示音（中断场景，合计 1 次）', () => {
      const { api, notifyInputRequest } = makeHarness()
      // 后端请求补充信息 → 播一次
      api.handleMessage({ type: 'input_request', payload: { tip: 'a', mode: 'multi', request_id: 'r1' }, seq: 1 }, 'agent-1')
      expect(notifyInputRequest).toHaveBeenCalledTimes(1)
      // 用户提交补充信息
      api.sendInputResult('补充信息', 'r1', 'agent-1', 'multi')
      // 后端紧接着请求确认是否执行工具调用 → 同一轮交互，不再播
      api.handleMessage({ type: 'confirm', payload: { message: '是否继续执行工具调用？' }, seq: 2 }, 'agent-1')
      expect(notifyInputRequest).toHaveBeenCalledTimes(1)
    })

    it('confirm：独立到达（无前置输入响应）仍播放提示音', () => {
      const { api, notifyInputRequest } = makeHarness()
      api.handleMessage({ type: 'confirm', payload: { message: '确认?' }, seq: 1 }, 'agent-1')
      expect(notifyInputRequest).toHaveBeenCalledTimes(1)
    })

    it('confirm：用户响应输入后超出时间窗仍播放提示音（合计 2 次）', () => {
      const { api, notifyInputRequest } = makeHarness()
      api.handleMessage({ type: 'input_request', payload: { tip: 'a', mode: 'multi', request_id: 'r1' }, seq: 1 }, 'agent-1')
      api.sendInputResult('补充信息', 'r1', 'agent-1', 'multi')
      const realNow = Date.now
      Date.now = () => realNow() + 6000
      try {
        api.handleMessage({ type: 'confirm', payload: { message: '确认?' }, seq: 2 }, 'agent-1')
      } finally {
        Date.now = realNow
      }
      expect(notifyInputRequest).toHaveBeenCalledTimes(2)
    })

    it('execution：调用 appendExecution 并创建输出项', () => {
      const { api, appendExecution, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      api.handleMessage({ type: 'execution', payload: { execution_id: 'exec-1', status: 'running' }, seq: 1 }, 'agent-1')
      expect(appendExecution).toHaveBeenCalled()
      const items = allOutputs.value.get('agent-1')
      const execItem = items.find(i => i.output_type === 'execution')
      expect(execItem).toBeTruthy()
      expect(execItem.execution_id).toBe('exec-1')
    })

    it('terminal_created：推入会话并初始化终端', () => {
      const { api, terminalSessions, activeTerminalId, independentTerminalHosts, attachTerminalSession, isCreatingTerminalSession } = makeHarness()
      independentTerminalHosts.value.set('term-1', {})
      api.handleMessage({ type: 'terminal_created', payload: { terminal_id: 'term-1', node_id: 'node-1' }, seq: 1 }, 'agent-1')
      expect(isCreatingTerminalSession.value).toBe(false)
      expect(terminalSessions.value).toHaveLength(1)
      expect(terminalSessions.value[0].terminal_id).toBe('term-1')
      expect(activeTerminalId.value).toBe('term-1')
      expect(attachTerminalSession).toHaveBeenCalledWith('term-1')
    })

    it('terminal_closed：关闭已存在的终端', () => {
      const { api, terminalSessions, closeTerminal } = makeHarness()
      terminalSessions.value.push({ terminal_id: 'term-1', node_id: 'node-1' })
      api.handleMessage({ type: 'terminal_closed', payload: { terminal_id: 'term-1' }, seq: 1 }, 'agent-1')
      expect(closeTerminal).toHaveBeenCalledWith('term-1')
    })

    it('error AUTH_FAILED：设置错误信息并打开连接对话框', () => {
      const { api, connectErrorMessage, auth, showConnectModal } = makeHarness()
      api.handleMessage({ type: 'error', payload: { message: '认证失败', code: 'AUTH_FAILED' }, seq: 1 }, 'agent-1')
      expect(connectErrorMessage.value).toBe('认证失败')
      expect(auth.value.password).toBe('')
      expect(showConnectModal.value).toBe(true)
    })

    it('error FORBIDDEN：显示 toast', () => {
      const { api, showToast } = makeHarness()
      api.handleMessage({ type: 'error', payload: { message: '无权限', code: 'FORBIDDEN' }, seq: 1 }, 'agent-1')
      expect(showToast).toHaveBeenCalledWith('无权限', 'error')
    })

    it('pipeline_event：转发给 onPipelineEvent', () => {
      const { api, onPipelineEvent } = makeHarness()
      const payload = { pipeline_id: 'p1', status: 'running' }
      api.handleMessage({ type: 'pipeline_event', payload, seq: 1 }, 'agent-1')
      expect(onPipelineEvent).toHaveBeenCalledWith(payload)
    })

    it('status_update running：清除等待输入/确认状态', () => {
      const { api, agentStatuses, inputRequests, pendingConfirmAgentId, confirmDialog, panelConfirmData } = makeHarness()
      agentStatuses.value.set('agent-1', { execution_status: 'waiting_multi' })
      inputRequests.value.set('agent-1', { tip: 'x' })
      pendingConfirmAgentId.value = 'agent-1'
      confirmDialog.value = { message: '确认' }
      panelConfirmData.value.set('agent-1', { message: '确认' })
      api.handleMessage({ type: 'status_update', payload: { execution_status: 'running' }, seq: 1 }, 'agent-1')
      expect(agentStatuses.value.get('agent-1').execution_status).toBe('running')
      expect(inputRequests.value.has('agent-1')).toBe(false)
      expect(pendingConfirmAgentId.value).toBe(null)
      expect(confirmDialog.value).toBe(null)
      expect(panelConfirmData.value.has('agent-1')).toBe(false)
    })

    it('status_update finished：发送退出通知', () => {
      const { api, agentList, sendSystemNotification } = makeHarness()
      agentList.value = [{ agent_id: 'agent-1', name: '测试Agent' }]
      api.handleMessage({ type: 'status_update', payload: { execution_status: 'finished' }, seq: 1 }, 'agent-1')
      expect(sendSystemNotification).toHaveBeenCalledWith('测试Agent 已退出')
    })

    it('chat_ 前缀消息：转发给 handleChatMessage', () => {
      const { api, handleChatMessage } = makeHarness()
      const payload = { text: 'hi' }
      api.handleMessage({ type: 'chat_message', payload, seq: 1 }, 'agent-1')
      expect(handleChatMessage).toHaveBeenCalledWith('chat_message', payload)
    })

    it('file_upload_response：转发给 handleFileUploadResponse', () => {
      const { api } = makeHarness()
      const resolve = vi.fn()
      api.pendingFileUploads.set('msg-1', resolve)
      api.handleMessage({ type: 'file_upload_response', payload: { message_id: 'msg-1', success: true, file_path: '/tmp/x.png' }, seq: 1 }, 'agent-1')
      expect(resolve).toHaveBeenCalledWith('/tmp/x.png')
    })

    it('file_tree_change：payload 透传给 onFileTreeChange（目录实时同步）', () => {
      const onFileTreeChange = vi.fn()
      const { api } = makeHarness({ onFileTreeChange })
      const payload = {
        agent_id: 'agent-1',
        dir_path: '/home/user/proj',
        events: [{ type: 'created', name: 'a.txt' }],
      }
      api.handleMessage({ type: 'file_tree_change', payload, seq: 1 }, null)
      expect(onFileTreeChange).toHaveBeenCalledTimes(1)
      expect(onFileTreeChange).toHaveBeenCalledWith(payload)
    })

    it('file_tree_change：未注入 onFileTreeChange 时不抛异常', () => {
      const { api } = makeHarness()
      expect(() => {
        api.handleMessage({ type: 'file_tree_change', payload: { agent_id: 'agent-1', dir_path: '/x' }, seq: 1 }, null)
      }).not.toThrow()
    })

    it('file_tree_change：onFileTreeChange 抛异常时不打断消息分发', () => {
      const onFileTreeChange = vi.fn(() => { throw new Error('boom') })
      const { api, allOutputs } = makeHarness({ onFileTreeChange })
      allOutputs.value.set('agent-1', [])
      expect(() => {
        api.handleMessage({ type: 'file_tree_change', payload: { agent_id: 'agent-1', dir_path: '/x' }, seq: 1 }, null)
      }).not.toThrow()
      // 后续消息仍能正常处理
      api.handleMessage({ type: 'output', payload: { text: 'hi', output_type: 'stdout' }, seq: 2 }, 'agent-1')
      expect(allOutputs.value.get('agent-1')).toHaveLength(1)
    })
  })

  describe('sendInputResult / sendConfirmResult / sendMessageToAgentById', () => {
    it('sendInputResult：向 Agent socket 发送 input_result', () => {
      const { api, sockets, inputRequests, pendingInputAgentId } = makeHarness()
      const ws = makeWs(true)
      sockets.value.set('agent-1', ws)
      inputRequests.value.set('agent-1', { tip: 'x' })
      pendingInputAgentId.value = 'agent-1'
      api.sendInputResult('我的回答', 'req-1', 'agent-1', 'multi')
      expect(ws.sent).toHaveLength(1)
      const sentMsg = JSON.parse(ws.sent[0])
      expect(sentMsg.type).toBe('input_result')
      expect(sentMsg.payload.text).toBe('我的回答')
      expect(sentMsg.payload.request_id).toBe('req-1')
      expect(inputRequests.value.has('agent-1')).toBe(false)
      expect(pendingInputAgentId.value).toBe(null)
    })

    it('sendConfirmResult：发送 confirm_result 并恢复状态', () => {
      const { api, sockets, agentStatuses, panelConfirmData, inputMode, pendingConfirmAgentId } = makeHarness()
      const ws = makeWs(true)
      sockets.value.set('agent-1', ws)
      agentStatuses.value.set('agent-1', { execution_status: 'waiting_confirm' })
      panelConfirmData.value.set('agent-1', { message: '确认' })
      pendingConfirmAgentId.value = 'agent-1'
      api.sendConfirmResult(true, 'agent-1')
      expect(ws.sent).toHaveLength(1)
      const sentMsg = JSON.parse(ws.sent[0])
      expect(sentMsg.type).toBe('confirm_result')
      expect(sentMsg.payload.confirmed).toBe(true)
      expect(agentStatuses.value.get('agent-1').execution_status).toBe('running')
      expect(panelConfirmData.value.has('agent-1')).toBe(false)
      expect(inputMode.value).toBe('multi')
      expect(pendingConfirmAgentId.value).toBe(null)
    })

    it('sendMessageToAgentById：向指定 Agent socket 发送消息', () => {
      const { api, sockets } = makeHarness()
      const ws = makeWs(true)
      sockets.value.set('agent-1', ws)
      api.sendMessageToAgentById('agent-1', { type: 'interrupt', payload: {} })
      expect(ws.sent).toHaveLength(1)
      expect(JSON.parse(ws.sent[0]).type).toBe('interrupt')
    })
  })

  describe('缓冲区操作', () => {
    it('updateInputBuffer / appendToInputBuffer', () => {
      const { api, inputBuffers, bufferEditText } = makeHarness()
      api.updateInputBuffer('agent-1', '第一行')
      api.appendToInputBuffer('agent-1', '第二行')
      expect(inputBuffers.value.get('agent-1')).toBe('第一行\n第二行')
      expect(bufferEditText.value).toBe('第一行\n第二行')
    })

    it('sendBufferedInput：发送并清空缓冲区', () => {
      const { api, inputBuffers, sendMessageToAgent, showBufferPanel, bufferPanelAgentId } = makeHarness()
      inputBuffers.value.set('agent-1', '缓冲内容')
      bufferPanelAgentId.value = 'agent-1'
      showBufferPanel.value = true
      api.sendBufferedInput('agent-1')
      expect(inputBuffers.value.has('agent-1')).toBe(false)
      expect(sendMessageToAgent).toHaveBeenCalledTimes(1)
      const [msg, agentId] = sendMessageToAgent.mock.calls[0]
      expect(msg.type).toBe('input_result')
      expect(msg.payload.text).toBe('缓冲内容')
      expect(agentId).toBe('agent-1')
      expect(showBufferPanel.value).toBe(false)
    })

    it('clearBuffer：清空并关闭面板', () => {
      const { api, inputBuffers, bufferPanelAgentId, showBufferPanel, allOutputs } = makeHarness()
      allOutputs.value.set('agent-1', [])
      inputBuffers.value.set('agent-1', '内容')
      bufferPanelAgentId.value = 'agent-1'
      showBufferPanel.value = true
      api.clearBuffer()
      expect(inputBuffers.value.has('agent-1')).toBe(false)
      expect(showBufferPanel.value).toBe(false)
      const items = allOutputs.value.get('agent-1')
      expect(items.some(i => i.text.includes('缓冲区已清空'))).toBe(true)
    })
  })

  describe('safeSerialize / 光标判断', () => {
    it('safeSerialize：undefined 转 null', () => {
      const { api } = makeHarness()
      expect(api.safeSerialize(undefined)).toBe(null)
    })
    it('safeSerialize：可序列化对象原样返回', () => {
      const { api } = makeHarness()
      expect(api.safeSerialize({ a: 1, b: 'x' })).toEqual({ a: 1, b: 'x' })
    })
    it('safeSerialize：循环引用降级为字符串', () => {
      const { api } = makeHarness()
      const obj = {}
      obj.self = obj
      const result = api.safeSerialize(obj)
      expect(typeof result).toBe('string')
    })
    it('isCursorAtFirstLine / isCursorAtLastLine', () => {
      const { api } = makeHarness()
      const ta = { value: 'line1\nline2\nline3', selectionStart: 3, selectionEnd: 3 }
      expect(api.isCursorAtFirstLine(ta)).toBe(true)
      ta.selectionStart = 8
      ta.selectionEnd = 8
      expect(api.isCursorAtFirstLine(ta)).toBe(false)
      const ta2 = { value: 'line1\nline2', selectionStart: 6, selectionEnd: 6 }
      expect(api.isCursorAtLastLine(ta2)).toBe(true)
      ta2.selectionEnd = 3
      expect(api.isCursorAtLastLine(ta2)).toBe(false)
    })
  })

  describe('handlePanelConfirm / handlePanelCancelConfirm', () => {
    it('有 onConfirm 回调时调用并清理', () => {
      const { api, panelConfirmData, panelInputTexts, inputText } = makeHarness()
      const onConfirm = vi.fn()
      panelConfirmData.value.set('agent-1', { message: '确认', onConfirm })
      api.handlePanelConfirm({ agentId: 'agent-1' })
      expect(onConfirm).toHaveBeenCalled()
      expect(panelConfirmData.value.has('agent-1')).toBe(false)
      expect(panelInputTexts.value.get('agent-1')).toBe('')
      expect(inputText.value).toBe('')
    })

    it('无回调时走 sendConfirmResult(true)', () => {
      const { api, sockets, panelConfirmData } = makeHarness()
      const ws = makeWs(true)
      sockets.value.set('agent-1', ws)
      panelConfirmData.value.set('agent-1', { message: '确认' })
      api.handlePanelConfirm({ agentId: 'agent-1' })
      expect(JSON.parse(ws.sent[0]).payload.confirmed).toBe(true)
    })

    it('handlePanelCancelConfirm：无回调时走 sendConfirmResult(false)', () => {
      const { api, sockets, panelConfirmData } = makeHarness()
      const ws = makeWs(true)
      sockets.value.set('agent-1', ws)
      panelConfirmData.value.set('agent-1', { message: '确认' })
      api.handlePanelCancelConfirm({ agentId: 'agent-1' })
      expect(JSON.parse(ws.sent[0]).payload.confirmed).toBe(false)
    })
  })

  describe('submitCompletion', () => {
    it('waiting_multi 时直接发送 Ctrl+C', () => {
      const h = makeHarness()
      h.agentStatuses.value.set('agent-1', { execution_status: 'waiting_multi' })
      h.showConfirm.mockImplementation((msg, onOk) => { onOk() })
      h.api.submitCompletion()
      expect(h.sendMessageToAgent).toHaveBeenCalledTimes(1)
      const [msg, agentId] = h.sendMessageToAgent.mock.calls[0]
      expect(msg.type).toBe('input_result')
      expect(msg.payload.text).toBe('__CTRL_C_PRESSED__')
      expect(agentId).toBe('agent-1')
    })
  })
})
