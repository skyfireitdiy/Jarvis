// useFileTree 单元测试
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { ref } from 'vue'
import { useFileTree } from './useFileTree.js'

// 构造 useFileTree 依赖注入 harness
function makeAgent({ id = 'agent-1', nodeId = 'node-1', workingDir = '/home/user/proj', virtual = false } = {}) {
  return { agent_id: id, node_id: nodeId, working_dir: workingDir, virtual }
}

function makeHarness({ agent = null, directoryItems = [], fetchImpl, pluginContextMenuItems = [], onPluginContextMenuResult } = {}) {
  const agentList = ref(agent ? [agent] : [])
  const getVirtualWorkspaceAgent = vi.fn((agentId) => (agent && agent.agent_id === agentId ? agent : null))
  const resolveFileTreeAgent = vi.fn((agentId) => (agent && agent.agent_id === agentId ? agent : null))
  const resolveAgentForPath = vi.fn((_path) => (agent ? { agentId: agent.agent_id, agent } : null))
  const openWorkspaceFile = vi.fn()
  const setWorkspaceSidebarView = vi.fn()
  const removeWorkspaceDir = vi.fn()
  const fetchFileContent = vi.fn(async (path) => `content-of-${path}`)
  const fetchWithAuth = vi.fn(
    fetchImpl ||
      (async (url) => {
        const path = String(url).split('/').pop()
        if (path.startsWith('directories?')) {
          // directoryItems 支持传函数，便于模拟「删除后目录内容变化」
          const items = typeof directoryItems === 'function' ? directoryItems(url) : directoryItems
          return { ok: true, json: async () => ({ success: true, data: { items } }) }
        }
        return { ok: true, json: async () => ({ success: true, data: {} }) }
      })
  )
  const buildNodeHttpUrl = vi.fn((host, port, nodeId, path) => `http://${host}:${port}/api/node/${nodeId}/${path}`)
  const getGatewayAddress = vi.fn(() => ({ host: '127.0.0.1', port: '8000' }))
  const getHttpProtocol = vi.fn(() => 'http')
  const pluginContextMenuItemsRef = ref(pluginContextMenuItems)
  const showToast = vi.fn()
  const showConfirm = vi.fn((msg, onOk) => onOk && onOk())
  const globalSearchFileGlob = ref('')
  const ensureWorkspaceSidebarFileTree = vi.fn()
  const api = useFileTree({
    agentList,
    getVirtualWorkspaceAgent,
    resolveFileTreeAgent,
    resolveAgentForPath,
    openWorkspaceFile,
    setWorkspaceSidebarView,
    removeWorkspaceDir,
    fetchFileContent,
    fetchWithAuth,
    buildNodeHttpUrl,
    getGatewayAddress,
    getHttpProtocol,
    showToast,
    showConfirm,
    globalSearchFileGlob,
    ensureWorkspaceSidebarFileTree,
    pluginContextMenuItems: pluginContextMenuItemsRef,
    onPluginContextMenuResult,
  })
  return {
    api,
    agentList,
    getVirtualWorkspaceAgent,
    resolveFileTreeAgent,
    resolveAgentForPath,
    openWorkspaceFile,
    setWorkspaceSidebarView,
    removeWorkspaceDir,
    fetchFileContent,
    fetchWithAuth,
    buildNodeHttpUrl,
    getGatewayAddress,
    getHttpProtocol,
    showToast,
    showConfirm,
    globalSearchFileGlob,
    ensureWorkspaceSidebarFileTree,
    pluginContextMenuItems: pluginContextMenuItemsRef,
  }
}

// 等待所有微任务/宏任务完成（内部 async 链）
const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

describe('useFileTree', () => {
  beforeEach(() => {
    // jsdom 中 CSS.escape 可能缺失，mock 掉避免 scrollFileTreeNodeIntoView 报错
    globalThis.CSS = globalThis.CSS || {}
    globalThis.CSS.escape = globalThis.CSS.escape || ((s) => s)
  })

  it('暴露预期接口', () => {
    const { api } = makeHarness()
    // 状态 ref
    expect(typeof api.fileTreeState).toBe('object')
    expect(typeof api.fileTreeExpanded).toBe('object')
    expect(typeof api.fileTreeLoading).toBe('object')
    expect(typeof api.expandedAgents).toBe('object')
    expect(typeof api.selectedAgentId).toBe('object')
    expect(typeof api.fileTreeSelectedPath).toBe('object')
    expect(typeof api.fileTreeSelectedAgentId).toBe('object')
    expect(typeof api.fileTreeContextMenu).toBe('object')
    expect(typeof api.fileTreeUploadInput).toBe('object')
    expect(typeof api.inputPrompt).toBe('object')
    expect(typeof api.fileTreeDropTargetPath).toBe('object')
    // 函数
    expect(typeof api.initFileTree).toBe('function')
    expect(typeof api.getVisibleFileTreeNodes).toBe('function')
    expect(typeof api.toggleAgentExpanded).toBe('function')
    expect(typeof api.handleFileTreeKeydown).toBe('function')
    expect(typeof api.runFileTreeContextAction).toBe('function')
    expect(typeof api.handleFileTreeDrop).toBe('function')
  })

  it('初始状态', () => {
    const { api } = makeHarness()
    expect(api.fileTreeState.value.size).toBe(0)
    expect(api.expandedAgents.value.size).toBe(0)
    expect(api.selectedAgentId.value).toBeNull()
    expect(api.fileTreeSelectedPath.value).toBeNull()
    expect(api.fileTreeSelectedAgentId.value).toBeNull()
    expect(api.fileTreeContextMenu.value.visible).toBe(false)
    expect(api.inputPrompt.value.visible).toBe(false)
    expect(api.fileTreeDropTargetPath.value).toBe('')
  })

  describe('initFileTree', () => {
    it('初始化状态并创建根节点', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth } = makeHarness({ agent })
      await api.initFileTree('agent-1', '/home/user/proj')
      expect(api.fileTreeState.value.has('agent-1')).toBe(true)
      expect(api.fileTreeExpanded.value.has('agent-1')).toBe(true)
      expect(api.fileTreeLoading.value.has('agent-1')).toBe(true)
      const roots = api.fileTreeState.value.get('agent-1')
      expect(roots.length).toBe(1)
      const root = roots[0]
      expect(root.name).toBe('proj')
      expect(root.path).toBe('/home/user/proj')
      expect(root.type).toBe('directory')
      expect(root.expanded).toBe(false)
      expect(fetchWithAuth).toHaveBeenCalled()
    })

    it('根目录加载子节点：文件节点无 children/loaded，目录节点有', async () => {
      const agent = makeAgent()
      const { api } = makeHarness({
        agent,
        directoryItems: [
          { name: 'main.js', path: '/home/user/proj/main.js', type: 'file' },
          { name: 'src', path: '/home/user/proj/src', type: 'directory' },
        ],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      expect(root.loaded).toBe(true)
      const fileNode = root.children.find((c) => c.name === 'main.js')
      expect(fileNode.type).toBe('file')
      expect(fileNode.children).toBeUndefined()
      expect(fileNode.loaded).toBeUndefined()
      const dirNode = root.children.find((c) => c.name === 'src')
      expect(dirNode.type).toBe('directory')
      expect(dirNode.children).toEqual([])
      expect(dirNode.loaded).toBe(false)
      expect(dirNode.expanded).toBe(false)
    })
  })

  describe('toggleNodeExpand（经 handleFileTreeNodeClick 触发）/ getVisibleFileTreeNodes', () => {
    it('展开未加载节点时加载子节点，再次调用收缩', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth } = makeHarness({
        agent,
        directoryItems: [{ name: 'src', path: '/home/user/proj/src', type: 'directory' }],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      // 根已由 initFileTree 加载；src 子目录尚未加载
      const root = api.fileTreeState.value.get('agent-1')[0]
      const srcNode = root.children.find((c) => c.name === 'src')
      expect(srcNode.loaded).toBe(false)
      const callsBefore = fetchWithAuth.mock.calls.length
      // 展开 src（内部调用 toggleNodeExpand → loadFileTreeNode）
      await api.handleFileTreeNodeClick('agent-1', srcNode)
      expect(srcNode.expanded).toBe(true)
      expect(api.fileTreeExpanded.value.get('agent-1').has(srcNode.path)).toBe(true)
      expect(fetchWithAuth.mock.calls.length).toBeGreaterThan(callsBefore) // 加载了子节点
      expect(srcNode.loaded).toBe(true)
      // 收缩
      await api.handleFileTreeNodeClick('agent-1', srcNode)
      expect(srcNode.expanded).toBe(false)
      expect(api.fileTreeExpanded.value.get('agent-1').has(srcNode.path)).toBe(false)
    })

    it('已加载节点再次展开不再请求后端', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth } = makeHarness({
        agent,
        directoryItems: [{ name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      const callsAfterFirstExpand = fetchWithAuth.mock.calls.length
      await api.handleFileTreeNodeClick('agent-1', root) // 收缩
      await api.handleFileTreeNodeClick('agent-1', root) // 再展开（已 loaded）
      expect(fetchWithAuth.mock.calls.length).toBe(callsAfterFirstExpand)
    })

    it('getVisibleFileTreeNodes 按展开状态展平', async () => {
      const agent = makeAgent()
      const { api } = makeHarness({
        agent,
        directoryItems: [
          { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' },
          { name: 'src', path: '/home/user/proj/src', type: 'directory' },
        ],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      // 折叠时只有根
      expect(api.getVisibleFileTreeNodes('agent-1').map((x) => x.node.path)).toEqual(['/home/user/proj'])
      // 展开根后出现子节点
      await api.handleFileTreeNodeClick('agent-1', root)
      const visible = api.getVisibleFileTreeNodes('agent-1').map((x) => x.node.path)
      expect(visible).toEqual(['/home/user/proj', '/home/user/proj/a.js', '/home/user/proj/src'])
      // 深度：根 0，子节点 1
      const depths = api.getVisibleFileTreeNodes('agent-1').map((x) => x.depth)
      expect(depths).toEqual([0, 1, 1])
    })
  })

  describe('getFileTypeIcon', () => {
    it('目录返回文件夹 SVG', () => {
      const { api } = makeHarness()
      const icon = api.getFileTypeIcon({ name: 'src', path: '/x/src', type: 'directory' })
      expect(icon).toContain('<svg')
    })
    it('按扩展名映射图标', () => {
      const { api } = makeHarness()
      expect(api.getFileTypeIcon({ name: 'main.js', path: '/x/main.js', type: 'file' })).toContain('/file-icons/javascript.svg')
      expect(api.getFileTypeIcon({ name: 'app.py', path: '/x/app.py', type: 'file' })).toContain('/file-icons/python.svg')
      expect(api.getFileTypeIcon({ name: 'readme.md', path: '/x/readme.md', type: 'file' })).toContain('/file-icons/markdown.svg')
    })
    it('未知扩展名回退通用文件图标', () => {
      const { api } = makeHarness()
      expect(api.getFileTypeIcon({ name: 'unknown.zzz', path: '/x/unknown.zzz', type: 'file' })).toContain('/file-icons/document.svg')
    })
    it('按完整文件名匹配（.gitignore）', () => {
      const { api } = makeHarness()
      expect(api.getFileTypeIcon({ name: '.gitignore', path: '/x/.gitignore', type: 'file' })).toContain('/file-icons/git.svg')
    })
  })

  describe('handleFileTreeNodeClick / selectFileTreeNode', () => {
    it('点击目录切换展开', async () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      expect(root.expanded).toBe(true)
    })
    it('点击文件打开工作区文件', async () => {
      const agent = makeAgent()
      const { api, openWorkspaceFile } = makeHarness({ agent })
      const fileNode = { name: 'main.js', path: '/home/user/proj/main.js', type: 'file' }
      await api.handleFileTreeNodeClick('agent-1', fileNode)
      expect(openWorkspaceFile).toHaveBeenCalledWith('/home/user/proj/main.js', 'agent-1')
    })
    it('selectFileTreeNode 记录光标选中', () => {
      const { api } = makeHarness()
      api.selectFileTreeNode('agent-1', { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' })
      expect(api.fileTreeSelectedAgentId.value).toBe('agent-1')
      expect(api.fileTreeSelectedPath.value).toBe('/home/user/proj/a.js')
    })
  })

  describe('toggleAgentExpanded', () => {
    it('展开 Agent 并初始化文件树', async () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      api.toggleAgentExpanded('agent-1')
      expect(api.selectedAgentId.value).toBe('agent-1')
      expect(api.expandedAgents.value.has('agent-1')).toBe(true)
      await flush()
      expect(api.fileTreeState.value.has('agent-1')).toBe(true)
    })
    it('再次调用收缩 Agent', () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      api.toggleAgentExpanded('agent-1')
      api.toggleAgentExpanded('agent-1')
      expect(api.expandedAgents.value.has('agent-1')).toBe(false)
    })
  })

  describe('toggleStoppedNodeCollapse / isStoppedNodeCollapsed', () => {
    it('已停止 Agent 分组默认折叠', () => {
      const { api } = makeHarness()
      expect(api.isStoppedNodeCollapsed('n1')).toBe(true)
    })
    it('切换折叠状态', () => {
      const { api } = makeHarness()
      expect(api.isStoppedNodeCollapsed('n1')).toBe(true)
      api.toggleStoppedNodeCollapse('n1')
      expect(api.isStoppedNodeCollapsed('n1')).toBe(false)
      api.toggleStoppedNodeCollapse('n1')
      expect(api.isStoppedNodeCollapsed('n1')).toBe(true)
    })
  })

  describe('目录树浮动过滤框', () => {
    async function setupTree() {
      const agent = makeAgent()
      const { api } = makeHarness({
        agent,
        directoryItems: [
          { name: 'src', path: '/home/user/proj/src', type: 'directory' },
          { name: 'main.js', path: '/home/user/proj/main.js', type: 'file' },
          { name: 'README.md', path: '/home/user/proj/README.md', type: 'file' },
        ],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      // 展开根目录，加载 src / main.js / README.md
      await api.handleFileTreeNodeClick('agent-1', root)
      return api
    }

    it('可打印字符唤起过滤框并写入初始字符', async () => {
      const api = await setupTree()
      const evt = { key: 'm', preventDefault: vi.fn() }
      await api.handleFileTreeKeydown(evt, 'agent-1')
      expect(evt.preventDefault).toHaveBeenCalled()
      expect(api.fileTreeFilter.value.visible).toBe(true)
      expect(api.fileTreeFilter.value.agentId).toBe('agent-1')
      expect(api.fileTreeFilter.value.query).toBe('m')
    })

    it('方向键/回车不会唤起过滤框', async () => {
      const api = await setupTree()
      await api.handleFileTreeKeydown({ key: 'ArrowDown', preventDefault: vi.fn() }, 'agent-1')
      await api.handleFileTreeKeydown({ key: 'Enter', preventDefault: vi.fn() }, 'agent-1')
      expect(api.fileTreeFilter.value.visible).toBe(false)
    })

    it('Ctrl 组合键不唤起过滤框', async () => {
      const api = await setupTree()
      await api.handleFileTreeKeydown({ key: 'c', ctrlKey: true, preventDefault: vi.fn() }, 'agent-1')
      expect(api.fileTreeFilter.value.visible).toBe(false)
    })

    it('过滤结果只保留命中节点及其祖先链', async () => {
      const api = await setupTree()
      api.openFileTreeFilter('agent-1', 'main')
      const paths = api.getFilteredFileTreeNodes('agent-1').map((item) => item.node.path)
      expect(paths).toContain('/home/user/proj/main.js')
      expect(paths).toContain('/home/user/proj') // 祖先链
      expect(paths).not.toContain('/home/user/proj/README.md')
      expect(paths).not.toContain('/home/user/proj/src')
    })

    it('模糊匹配：字符按顺序出现即命中', async () => {
      const api = await setupTree()
      api.openFileTreeFilter('agent-1', 'rmd')
      const paths = api.getFilteredFileTreeNodes('agent-1').map((item) => item.node.path)
      expect(paths).toContain('/home/user/proj/README.md')
    })

    it('输入后自动选中第一个命中节点', async () => {
      const api = await setupTree()
      api.openFileTreeFilter('agent-1', 'main')
      await flush()
      expect(api.fileTreeSelectedPath.value).toBe('/home/user/proj')
      api.onFileTreeFilterInput('readme')
      await flush()
      expect(api.fileTreeSelectedPath.value).toBe('/home/user/proj')
      const nodes = api.getFilteredFileTreeNodes('agent-1')
      expect(nodes.some((item) => item.node.path === '/home/user/proj/README.md')).toBe(true)
    })

    it('Esc 关闭过滤框并清空查询', async () => {
      const api = await setupTree()
      api.openFileTreeFilter('agent-1', 'main')
      await api.handleFileTreeFilterKeydown({ key: 'Escape', preventDefault: vi.fn() })
      expect(api.fileTreeFilter.value.visible).toBe(false)
      expect(api.fileTreeFilter.value.query).toBe('')
    })

    it('关闭过滤框后恢复完整可见节点列表', async () => {
      const api = await setupTree()
      api.openFileTreeFilter('agent-1', 'main')
      expect(api.getFilteredFileTreeNodes('agent-1').length).toBeLessThan(
        api.getVisibleFileTreeNodes('agent-1').length
      )
      api.closeFileTreeFilter(false)
      expect(api.getFilteredFileTreeNodes('agent-1').length).toBe(
        api.getVisibleFileTreeNodes('agent-1').length
      )
    })

    it('回车打开命中文件并关闭过滤框', async () => {
      const agent = makeAgent()
      const { api, openWorkspaceFile } = makeHarness({
        agent,
        directoryItems: [{ name: 'main.js', path: '/home/user/proj/main.js', type: 'file' }],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      api.openFileTreeFilter('agent-1', 'main')
      api.onFileTreeFilterInput('main.js')
      api.selectFileTreeNode('agent-1', { name: 'main.js', path: '/home/user/proj/main.js', type: 'file' })
      await api.handleFileTreeFilterKeydown({ key: 'Enter', preventDefault: vi.fn() })
      expect(openWorkspaceFile).toHaveBeenCalledWith('/home/user/proj/main.js', 'agent-1')
      expect(api.fileTreeFilter.value.visible).toBe(false)
    })
  })

  describe('handleFileTreeKeydown', () => {
    it('ArrowDown 移动光标到下一个可见节点', async () => {
      const agent = makeAgent()
      const { api } = makeHarness({
        agent,
        directoryItems: [
          { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' },
          { name: 'b.js', path: '/home/user/proj/b.js', type: 'file' },
        ],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      // 初始无选中 → ArrowDown 选中第一个可见节点（根）
      const evt = { key: 'ArrowDown', preventDefault: vi.fn() }
      await api.handleFileTreeKeydown(evt, 'agent-1')
      expect(evt.preventDefault).toHaveBeenCalled()
      expect(api.fileTreeSelectedPath.value).toBe('/home/user/proj')
      // 再按 ArrowDown → 选中 a.js
      const evt2 = { key: 'ArrowDown', preventDefault: vi.fn() }
      await api.handleFileTreeKeydown(evt2, 'agent-1')
      expect(api.fileTreeSelectedPath.value).toBe('/home/user/proj/a.js')
    })
    it('Enter 打开选中的文件', async () => {
      const agent = makeAgent()
      const { api, openWorkspaceFile } = makeHarness({
        agent,
        directoryItems: [{ name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }],
      })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      api.selectFileTreeNode('agent-1', { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' })
      const evt = { key: 'Enter', preventDefault: vi.fn() }
      await api.handleFileTreeKeydown(evt, 'agent-1')
      expect(evt.preventDefault).toHaveBeenCalled()
      expect(openWorkspaceFile).toHaveBeenCalledWith('/home/user/proj/a.js', 'agent-1')
    })
  })

  describe('inputPrompt', () => {
    it('confirmInputPrompt 校验失败时保留弹窗', () => {
      const { api } = makeHarness()
      api.inputPrompt.value = {
        visible: true,
        title: 't',
        label: 'l',
        placeholder: 'p',
        value: '',
        error: '',
        onConfirm: () => '名称不能为空',
      }
      api.confirmInputPrompt()
      expect(api.inputPrompt.value.visible).toBe(true)
      expect(api.inputPrompt.value.error).toBe('名称不能为空')
    })
    it('confirmInputPrompt 成功时关闭弹窗', () => {
      const { api } = makeHarness()
      const onConfirm = vi.fn(() => null)
      api.inputPrompt.value = {
        visible: true,
        title: 't',
        label: 'l',
        placeholder: 'p',
        value: 'x',
        error: '',
        onConfirm,
      }
      api.confirmInputPrompt()
      expect(onConfirm).toHaveBeenCalledWith('x')
      expect(api.inputPrompt.value.visible).toBe(false)
    })
    it('cancelInputPrompt 关闭弹窗', () => {
      const { api } = makeHarness()
      api.inputPrompt.value = { ...api.inputPrompt.value, visible: true, onConfirm: () => null }
      api.cancelInputPrompt()
      expect(api.inputPrompt.value.visible).toBe(false)
    })
  })

  describe('openFileTreeContextMenu', () => {
    it('在视口内弹出菜单并记录坐标', () => {
      const { api } = makeHarness()
      const agent = makeAgent()
      const event = { clientX: 100, clientY: 100 }
      api.openFileTreeContextMenu(agent, null, event)
      expect(api.fileTreeContextMenu.value.visible).toBe(true)
      expect(api.fileTreeContextMenu.value.agentId).toBe('agent-1')
      expect(api.fileTreeContextMenu.value.node).toBeNull()
      expect(api.fileTreeContextMenu.value.x).toBe(100)
      expect(api.fileTreeContextMenu.value.y).toBe(100)
    })
    it('无 agent 或 event 时不弹出', () => {
      const { api } = makeHarness()
      api.openFileTreeContextMenu(null, null, { clientX: 0, clientY: 0 })
      api.openFileTreeContextMenu(makeAgent(), null, null)
      expect(api.fileTreeContextMenu.value.visible).toBe(false)
    })
  })

  describe('fileTreeContextActions', () => {
    it('根节点（无 node）时仅 Agent 级动作可用', () => {
      const { api } = makeHarness({ agent: makeAgent() })
      api.openFileTreeContextMenu(makeAgent(), null, { clientX: 0, clientY: 0 })
      const actions = api.fileTreeContextActions.value
      const ids = actions.filter((a) => a.enabled).map((a) => a.id)
      // 无 node：新建/查找/刷新/上传/复制路径/相对路径可用；下载/复制/剪切/重命名/删除不可用
      expect(ids).toContain('new-file')
      expect(ids).toContain('refresh')
      expect(ids).toContain('upload')
      expect(ids).toContain('copy-path')
      expect(ids).not.toContain('download')
      expect(ids).not.toContain('copy')
      expect(ids).not.toContain('rename')
      expect(ids).not.toContain('delete')
    })
    it('文件节点时下载/复制/剪切/重命名/删除可用', () => {
      const { api } = makeHarness({ agent: makeAgent() })
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      api.openFileTreeContextMenu(makeAgent(), fileNode, { clientX: 0, clientY: 0 })
      const actions = api.fileTreeContextActions.value
      const ids = actions.filter((a) => a.enabled).map((a) => a.id)
      expect(ids).toContain('download')
      expect(ids).toContain('copy')
      expect(ids).toContain('cut')
      expect(ids).toContain('rename')
      expect(ids).toContain('delete')
    })
    it('插件菜单项：有 Agent 时启用，并携带 plugin/pluginExt 信息', () => {
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
        iconSvg: '<svg></svg>',
      }
      const { api } = makeHarness({ agent: makeAgent(), pluginContextMenuItems: [pluginMenuExt] })
      api.openFileTreeContextMenu(makeAgent(), null, { clientX: 0, clientY: 0 })
      const actions = api.fileTreeContextActions.value
      const pluginAction = actions.find((a) => a.id === 'plugin:md-preview:preview')
      expect(pluginAction).toBeTruthy()
      expect(pluginAction.label).toBe('Markdown 预览')
      expect(pluginAction.icon).toBe('<svg></svg>')
      expect(pluginAction.enabled).toBe(true)
      expect(pluginAction.plugin).toBe('md-preview')
      expect(pluginAction.pluginExt).toEqual(pluginMenuExt)
    })
    it('插件菜单项：无 Agent（未选中）时禁用', () => {
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
      }
      const { api } = makeHarness({ agent: makeAgent(), pluginContextMenuItems: [pluginMenuExt] })
      // 未 openFileTreeContextMenu：无 agentId
      const actions = api.fileTreeContextActions.value
      const pluginAction = actions.find((a) => a.id === 'plugin:md-preview:preview')
      expect(pluginAction).toBeTruthy()
      expect(pluginAction.enabled).toBe(false)
    })
    it('插件菜单项：match 条件匹配时显示（.md 文件）', () => {
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
        match: { nodeType: 'file', ext: ['.md', '.markdown'] },
      }
      const { api } = makeHarness({ agent: makeAgent(), pluginContextMenuItems: [pluginMenuExt] })
      const mdNode = { name: 'README.md', path: '/home/user/proj/README.md', type: 'file' }
      api.openFileTreeContextMenu(makeAgent(), mdNode, { clientX: 0, clientY: 0 })
      const actions = api.fileTreeContextActions.value
      expect(actions.find((a) => a.id === 'plugin:md-preview:preview')).toBeTruthy()
    })
    it('插件菜单项：match 条件不匹配时隐藏（非 .md 文件）', () => {
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
        match: { nodeType: 'file', ext: ['.md', '.markdown'] },
      }
      const { api } = makeHarness({ agent: makeAgent(), pluginContextMenuItems: [pluginMenuExt] })
      const jsNode = { name: 'app.js', path: '/home/user/proj/app.js', type: 'file' }
      api.openFileTreeContextMenu(makeAgent(), jsNode, { clientX: 0, clientY: 0 })
      const actions = api.fileTreeContextActions.value
      expect(actions.find((a) => a.id === 'plugin:md-preview:preview')).toBeFalsy()
    })
  })

  describe('runFileTreeContextAction', () => {
    it('新建文件：打开输入弹窗，确认后调用后端并刷新', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth, showToast, openWorkspaceFile } = makeHarness({ agent })
      api.openFileTreeContextMenu(agent, null, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'new-file')
      await api.runFileTreeContextAction(action)
      expect(api.inputPrompt.value.visible).toBe(true)
      expect(api.inputPrompt.value.title).toContain('新建文件')
      // 确认
      api.inputPrompt.value.value = 'hello.txt'
      api.confirmInputPrompt()
      await flush()
      // 创建请求
      const createCall = fetchWithAuth.mock.calls.find((c) => String(c[0]).includes('file-create'))
      expect(createCall).toBeTruthy()
      const body = JSON.parse(createCall[1].body)
      expect(body.path).toBe('/home/user/proj/hello.txt')
      expect(body.kind).toBe('file')
      expect(openWorkspaceFile).toHaveBeenCalledWith('/home/user/proj/hello.txt', 'agent-1')
      expect(showToast).toHaveBeenCalledWith('文件已创建', 'success')
    })
    it('新建文件：名称为空时校验失败', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth } = makeHarness({ agent })
      api.openFileTreeContextMenu(agent, null, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'new-file')
      await api.runFileTreeContextAction(action)
      api.inputPrompt.value.value = '   '
      api.confirmInputPrompt()
      expect(api.inputPrompt.value.visible).toBe(true)
      expect(api.inputPrompt.value.error).toBe('名称不能为空')
      expect(fetchWithAuth).not.toHaveBeenCalled()
    })
    it('删除文件：确认后调用后端并刷新', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth, showToast, showConfirm } = makeHarness({ agent })
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      api.openFileTreeContextMenu(agent, fileNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'delete')
      await api.runFileTreeContextAction(action)
      expect(showConfirm).toHaveBeenCalled()
      await flush()
      const deleteCall = fetchWithAuth.mock.calls.find((c) => String(c[0]).includes('file-delete'))
      expect(deleteCall).toBeTruthy()
      const body = JSON.parse(deleteCall[1].body)
      expect(body.path).toBe('/home/user/proj/a.js')
      expect(showToast).toHaveBeenCalledWith('已删除', 'success')
    })
    it('复制路径：调用剪贴板并提示', async () => {
      const agent = makeAgent()
      const { api, showToast } = makeHarness({ agent })
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      api.openFileTreeContextMenu(agent, fileNode, { clientX: 0, clientY: 0 })
      // mock navigator.clipboard
      const writeText = vi.fn().mockResolvedValue(undefined)
      Object.defineProperty(globalThis.navigator, 'clipboard', { value: { writeText }, configurable: true })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'copy-path')
      await api.runFileTreeContextAction(action)
      expect(writeText).toHaveBeenCalledWith('/home/user/proj/a.js')
      expect(showToast).toHaveBeenCalledWith('路径已复制', 'success')
    })
    it('remove-dir：调用 removeWorkspaceDir', async () => {
      const agent = makeAgent({ virtual: true })
      const { api, removeWorkspaceDir } = makeHarness({ agent })
      api.openFileTreeContextMenu(agent, null, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'remove-dir')
      expect(action.enabled).toBe(true)
      await api.runFileTreeContextAction(action)
      expect(removeWorkspaceDir).toHaveBeenCalledWith('agent-1')
    })
    it('find-in-folder：设置搜索 glob 并切换搜索视图', async () => {
      const agent = makeAgent()
      const { api, globalSearchFileGlob, setWorkspaceSidebarView } = makeHarness({ agent })
      const dirNode = { name: 'src', path: '/home/user/proj/src', type: 'directory' }
      api.openFileTreeContextMenu(agent, dirNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'find-in-folder')
      await api.runFileTreeContextAction(action)
      expect(globalSearchFileGlob.value).toBe('src/**')
      expect(setWorkspaceSidebarView).toHaveBeenCalledWith('search')
    })
    it('插件菜单项：调用 function-call 回调并提示成功', async () => {
      const agent = makeAgent()
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
      }
      const fetchImpl = vi.fn(async () => ({ ok: true, json: async () => ({ success: true, data: {} }) }))
      const { api, fetchWithAuth, showToast } = makeHarness({
        agent,
        pluginContextMenuItems: [pluginMenuExt],
        fetchImpl,
      })
      const fileNode = { name: 'a.md', path: '/home/user/proj/a.md', type: 'file' }
      api.openFileTreeContextMenu(agent, fileNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'plugin:md-preview:preview')
      await api.runFileTreeContextAction(action)
      expect(fetchWithAuth).toHaveBeenCalled()
      const call = fetchWithAuth.mock.calls.find((c) => String(c[0]).includes('/api/plugins/node-1/function-call'))
      expect(call).toBeTruthy()
      const body = JSON.parse(call[1].body)
      expect(body.plugin).toBe('md-preview')
      expect(body.function).toBe('preview')
      expect(body.arguments.nodeId).toBe('node-1')
      expect(body.arguments.agentId).toBe('agent-1')
      expect(body.arguments.path).toBe('/home/user/proj/a.md')
      expect(body.arguments.dirPath).toBe('/home/user/proj')
      expect(body.arguments.nodeType).toBe('file')
      expect(body.arguments.workingDir).toBe('/home/user/proj')
      expect(body.arguments.plugin).toBe('md-preview')
      expect(body.arguments.itemId).toBe('preview')
      expect(showToast).toHaveBeenCalledWith('操作完成', 'success')
    })
    it('插件菜单项：回调失败时提示错误', async () => {
      const agent = makeAgent()
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
      }
      const fetchImpl = vi.fn(async () => ({
        ok: false,
        json: async () => ({ success: false, error: { message: '权限不足' } }),
      }))
      const { api, fetchWithAuth, showToast } = makeHarness({
        agent,
        pluginContextMenuItems: [pluginMenuExt],
        fetchImpl,
      })
      const fileNode = { name: 'a.md', path: '/home/user/proj/a.md', type: 'file' }
      api.openFileTreeContextMenu(agent, fileNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'plugin:md-preview:preview')
      await api.runFileTreeContextAction(action)
      expect(fetchWithAuth).toHaveBeenCalled()
      expect(showToast).toHaveBeenCalledWith('权限不足', 'error')
    })
    it('插件菜单项：display: preview 时把回调 data 交给 onPluginContextMenuResult', async () => {
      const agent = makeAgent()
      const pluginMenuExt = {
        nodeId: 'node-1',
        plugin: 'md-preview',
        extType: 'context_menu_items',
        id: 'preview',
        title: 'Markdown 预览',
        display: 'preview',
      }
      const fetchImpl = vi.fn(async () => ({
        ok: true,
        json: async () => ({ success: true, data: { content: '# hi', title: 'a.md' } }),
      }))
      const onPluginContextMenuResult = vi.fn()
      const { api, fetchWithAuth, showToast } = makeHarness({
        agent,
        pluginContextMenuItems: [pluginMenuExt],
        fetchImpl,
        onPluginContextMenuResult,
      })
      const fileNode = { name: 'a.md', path: '/home/user/proj/a.md', type: 'file' }
      api.openFileTreeContextMenu(agent, fileNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'plugin:md-preview:preview')
      await api.runFileTreeContextAction(action)
      expect(fetchWithAuth).toHaveBeenCalled()
      expect(onPluginContextMenuResult).toHaveBeenCalledWith({
        plugin: 'md-preview',
        itemId: 'preview',
        data: { content: '# hi', title: 'a.md' },
      })
      // 走了预览分支，不应再提示「操作完成」
      expect(showToast).not.toHaveBeenCalled()
    })
  })

  describe('删除后目录树刷新（父目录刷新）', () => {
    // 构造：根 /home/user/proj 下有 a.js 与 src/，src 下有 b.js
    function makeTreeHarness() {
      const agent = makeAgent()
      const directoryItems = (url) => {
        const dir = decodeURIComponent(String(url).split('path=')[1] || '')
        if (dir === '/home/user/proj') {
          return [
            { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' },
            { name: 'src', path: '/home/user/proj/src', type: 'directory' },
          ]
        }
        if (dir === '/home/user/proj/src') {
          return [{ name: 'b.js', path: '/home/user/proj/src/b.js', type: 'file' }]
        }
        return []
      }
      return makeHarness({ agent, directoryItems })
    }
    // 模拟后端：file-delete 成功后父目录内容变化
    function mockDeleteThenList(fetchWithAuth, { parentDir, itemsAfter }) {
      let deleted = false
      fetchWithAuth.mockImplementation(async (url) => {
        const path = String(url).split('/').pop()
        if (path.startsWith('file-delete')) {
          deleted = true
          return { ok: true, json: async () => ({ success: true, data: {} }) }
        }
        if (path.startsWith('directories?')) {
          const dir = decodeURIComponent(String(url).split('path=')[1] || '')
          const items = deleted && dir === parentDir
            ? itemsAfter
            : [
                { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' },
                { name: 'src', path: '/home/user/proj/src', type: 'directory' },
              ]
          return { ok: true, json: async () => ({ success: true, data: { items } }) }
        }
        return { ok: true, json: async () => ({ success: true, data: {} }) }
      })
    }
    it('删除文件后刷新父目录：父目录 children 中不再包含被删文件', async () => {
      const { api, fetchWithAuth } = makeTreeHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root) // 展开根
      expect(root.children.map((c) => c.name)).toEqual(['a.js', 'src'])
      const fileNode = root.children.find((c) => c.name === 'a.js')
      mockDeleteThenList(fetchWithAuth, {
        parentDir: '/home/user/proj',
        itemsAfter: [{ name: 'src', path: '/home/user/proj/src', type: 'directory' }],
      })
      api.openFileTreeContextMenu(makeAgent(), fileNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'delete')
      await api.runFileTreeContextAction(action)
      await flush()
      // 关键断言：父目录（根）被重新加载，被删文件从树中消失
      expect(root.children.map((c) => c.name)).toEqual(['src'])
      expect(root.loaded).toBe(true)
      expect(api.getVisibleFileTreeNodes('agent-1').map((x) => x.node.path))
        .not.toContain('/home/user/proj/a.js')
    })
    it('删除已展开的子目录后，其展开状态与选中态被清理', async () => {
      const { api, fetchWithAuth } = makeTreeHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      const srcNode = root.children.find((c) => c.name === 'src')
      await api.handleFileTreeNodeClick('agent-1', srcNode) // 展开 src
      api.selectFileTreeNode('agent-1', srcNode)
      expect(api.fileTreeExpanded.value.get('agent-1').has('/home/user/proj/src')).toBe(true)
      expect(api.fileTreeSelectedPath.value).toBe('/home/user/proj/src')
      mockDeleteThenList(fetchWithAuth, {
        parentDir: '/home/user/proj',
        itemsAfter: [{ name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }],
      })
      api.openFileTreeContextMenu(makeAgent(), srcNode, { clientX: 0, clientY: 0 })
      const action = api.fileTreeContextActions.value.find((a) => a.id === 'delete')
      await api.runFileTreeContextAction(action)
      await flush()
      expect(root.children.map((c) => c.name)).toEqual(['a.js'])
      expect(api.fileTreeExpanded.value.get('agent-1').has('/home/user/proj/src')).toBe(false)
      expect(api.fileTreeSelectedPath.value).toBeNull()
    })
    it('findFileTreeDirNodeByPath：精确命中已加载目录，未加载时回退最深已加载祖先', async () => {
      const { api } = makeTreeHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      const srcNode = root.children.find((c) => c.name === 'src')
      expect(api.findFileTreeDirNodeByPath('agent-1', '/home/user/proj/src')).toBe(srcNode)
      expect(api.findFileTreeDirNodeByPath('agent-1', '/home/user/proj')).toBe(root)
      expect(api.findFileTreeDirNodeByPath('agent-1', '/home/user/proj/src/deep/nested')).toBe(srcNode)
      expect(api.findFileTreeDirNodeByPath('agent-1', '/other/place')).toBeNull()
    })
  })

  describe('拖拽', () => {
    it('handleFileTreeDragStart 记录源节点', () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      const event = { dataTransfer: { effectAllowed: '', setData: vi.fn() } }
      api.handleFileTreeDragStart(event, 'agent-1', fileNode)
      expect(event.dataTransfer.effectAllowed).toBe('copyMove')
      expect(event.dataTransfer.setData).toHaveBeenCalledWith('text/plain', '/home/user/proj/a.js')
    })
    it('handleFileTreeDragOver 拒绝非法目标（自身/源所在目录/子孙目录）', () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      const dirNode = { name: 'src', path: '/home/user/proj/src', type: 'directory' }
      const startEvent = { dataTransfer: { effectAllowed: '', setData: vi.fn() } }
      api.handleFileTreeDragStart(startEvent, 'agent-1', dirNode)
      // 不能拖到自己
      const selfEvent = { preventDefault: vi.fn(), dataTransfer: { dropEffect: '' } }
      api.handleFileTreeDragOver(selfEvent, '/home/user/proj/src')
      expect(selfEvent.preventDefault).not.toHaveBeenCalled()
      expect(api.fileTreeDropTargetPath.value).toBe('')
      // 不能拖到源所在目录
      const parentEvent = { preventDefault: vi.fn(), dataTransfer: { dropEffect: '' } }
      api.handleFileTreeDragOver(parentEvent, '/home/user/proj')
      expect(parentEvent.preventDefault).not.toHaveBeenCalled()
      // 目录不能拖进自己的子孙目录
      const childEvent = { preventDefault: vi.fn(), dataTransfer: { dropEffect: '' } }
      api.handleFileTreeDragOver(childEvent, '/home/user/proj/src/sub')
      expect(childEvent.preventDefault).not.toHaveBeenCalled()
    })
    it('handleFileTreeDragOver 合法目标高亮并设置 dropEffect', () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      const startEvent = { dataTransfer: { effectAllowed: '', setData: vi.fn() } }
      api.handleFileTreeDragStart(startEvent, 'agent-1', fileNode)
      const overEvent = { preventDefault: vi.fn(), dataTransfer: { dropEffect: '' }, ctrlKey: true }
      api.handleFileTreeDragOver(overEvent, '/home/user/proj/src')
      expect(overEvent.preventDefault).toHaveBeenCalled()
      expect(overEvent.dataTransfer.dropEffect).toBe('copy')
      expect(api.fileTreeDropTargetPath.value).toBe('/home/user/proj/src')
      // 离开清除高亮
      api.handleFileTreeDragLeave('/home/user/proj/src')
      expect(api.fileTreeDropTargetPath.value).toBe('')
    })
    it('handleFileTreeDragEnd 清理拖拽状态', () => {
      const agent = makeAgent()
      const { api } = makeHarness({ agent })
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      const startEvent = { dataTransfer: { effectAllowed: '', setData: vi.fn() } }
      api.handleFileTreeDragStart(startEvent, 'agent-1', fileNode)
      api.handleFileTreeDragEnd()
      expect(api.fileTreeDropTargetPath.value).toBe('')
    })
  })

  describe('复制粘贴', () => {
    it('复制文件后粘贴到另一目录（调用 file-rename 为移动 / file-write 为复制）', async () => {
      const agent = makeAgent()
      const { api, fetchWithAuth, fetchFileContent, showToast } = makeHarness({ agent })
      // 复制：通过右键菜单 copy
      const fileNode = { name: 'a.js', path: '/home/user/proj/a.js', type: 'file' }
      api.openFileTreeContextMenu(agent, fileNode, { clientX: 0, clientY: 0 })
      const copyAction = api.fileTreeContextActions.value.find((a) => a.id === 'copy')
      await api.runFileTreeContextAction(copyAction)
      expect(fetchFileContent).toHaveBeenCalledWith('/home/user/proj/a.js', 'agent-1')
      expect(showToast).toHaveBeenCalledWith('已复制，可在目标目录粘贴', 'success')
      // 粘贴到 src 目录
      const dirNode = { name: 'src', path: '/home/user/proj/src', type: 'directory' }
      api.openFileTreeContextMenu(agent, dirNode, { clientX: 0, clientY: 0 })
      const pasteAction = api.fileTreeContextActions.value.find((a) => a.id === 'paste')
      expect(pasteAction.enabled).toBe(true)
      await api.runFileTreeContextAction(pasteAction)
      await flush()
      const writeCall = fetchWithAuth.mock.calls.find((c) => String(c[0]).includes('file-write'))
      expect(writeCall).toBeTruthy()
      const body = JSON.parse(writeCall[1].body)
      expect(body.path).toBe('/home/user/proj/src/a.js')
      expect(body.content).toBe('content-of-/home/user/proj/a.js')
    })
  })

  describe('revealAgentInFileTree', () => {
    it('切到文件视图、展开该 Agent 并初始化文件树', async () => {
      const agent = makeAgent({ id: 'agent-1', workingDir: '/home/user/proj' })
      const { api, setWorkspaceSidebarView, ensureWorkspaceSidebarFileTree } = makeHarness({ agent })
      const ok = await api.revealAgentInFileTree('agent-1')
      await flush()
      expect(ok).toBe(true)
      expect(setWorkspaceSidebarView).toHaveBeenCalledWith('files')
      expect(api.expandedAgents.value.has('agent-1')).toBe(true)
      expect(api.selectedAgentId.value).toBe('agent-1')
      expect(ensureWorkspaceSidebarFileTree).toHaveBeenCalledWith(agent)
    })

    it('已展开的 Agent 不会被误收起', async () => {
      const agent = makeAgent({ id: 'agent-1', workingDir: '/home/user/proj' })
      const { api } = makeHarness({ agent })
      api.expandedAgents.value.add('agent-1')
      const ok = await api.revealAgentInFileTree('agent-1')
      await flush()
      expect(ok).toBe(true)
      expect(api.expandedAgents.value.has('agent-1')).toBe(true)
    })

    it('Agent 不存在或无工作目录时返回 false 且不切换视图', async () => {
      const { api, setWorkspaceSidebarView } = makeHarness()
      expect(await api.revealAgentInFileTree('missing')).toBe(false)
      expect(await api.revealAgentInFileTree('')).toBe(false)
      expect(setWorkspaceSidebarView).not.toHaveBeenCalled()
    })

    it('Agent 没有 working_dir 时返回 false', async () => {
      const agent = makeAgent({ id: 'agent-1', workingDir: '' })
      const { api, setWorkspaceSidebarView } = makeHarness({ agent })
      expect(await api.revealAgentInFileTree('agent-1')).toBe(false)
      expect(setWorkspaceSidebarView).not.toHaveBeenCalled()
    })
  })

  describe('目录实时监听（事件驱动，非轮询）', () => {
    // 构造：根 /home/user/proj 下有 src/，src 下有 b.js
    const treeItems = (url) => {
      const dir = decodeURIComponent(String(url).split('path=')[1] || '')
      if (dir === '/home/user/proj') {
        return [{ name: 'src', path: '/home/user/proj/src', type: 'directory' }]
      }
      if (dir === '/home/user/proj/src') {
        return [{ name: 'b.js', path: '/home/user/proj/src/b.js', type: 'file' }]
      }
      return []
    }
    // 包装 fetchWithAuth：拦截 file-tree/watch 与 file-tree/unwatch，记录调用。
    // 注意：URL 末段是动作名（watch / unwatch），不能按 'file-tree/watch' 匹配。
    function makeWatchHarness({ watching = true, agent = makeAgent() } = {}) {
      const watchCalls = []
      const harness = makeHarness({ agent, directoryItems: treeItems })
      harness.fetchWithAuth.mockImplementation(async (url, options) => {
        const path = String(url).split('/').pop()
        if (path === 'watch' || path === 'unwatch') {
          const body = JSON.parse(options.body)
          watchCalls.push({ action: path, ...body })
          return {
            ok: true,
            json: async () => ({ success: true, data: { watching: path === 'watch' ? watching : false } }),
          }
        }
        if (path.startsWith('directories?')) {
          return { ok: true, json: async () => ({ success: true, data: { items: treeItems(url) } }) }
        }
        return { ok: true, json: async () => ({ success: true, data: {} }) }
      })
      return { ...harness, watchCalls }
    }

    it('展开目录时注册监听（携带 agent_id 与 dir_path，支持跨节点路由）', async () => {
      const { api, watchCalls, fetchWithAuth } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      expect(watchCalls).toEqual([
        { action: 'watch', agent_id: 'agent-1', dir_path: '/home/user/proj', node_id: 'node-1' },
      ])
      // 请求必须打到 Agent 归属节点（跨节点路由），而不是字面量 'file-tree'
      const watchUrl = fetchWithAuth.mock.calls
        .map(([url]) => String(url))
        .find((url) => url.endsWith('/file-tree/watch'))
      expect(watchUrl).toContain('/api/node/node-1/file-tree/watch')
    })

    it('折叠目录时注销监听（释放后端 inotify 句柄）', async () => {
      const { api, watchCalls } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root) // 展开
      await flush()
      await api.handleFileTreeNodeClick('agent-1', root) // 折叠
      await flush()
      expect(watchCalls.map((c) => c.action)).toEqual(['watch', 'unwatch'])
      expect(watchCalls[1]).toMatchObject({ agent_id: 'agent-1', dir_path: '/home/user/proj' })
    })

    it('重复展开同一目录不重复注册', async () => {
      const { api, watchCalls } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      await api.handleFileTreeNodeClick('agent-1', root) // 折叠
      await flush()
      await api.handleFileTreeNodeClick('agent-1', root) // 再展开
      await flush()
      expect(watchCalls.filter((c) => c.action === 'watch')).toHaveLength(2)
      // 但同一时刻不会重复注册（展开→折叠→展开是两次独立注册）
      await api.watchFileTreeDir('agent-1', '/home/user/proj')
      expect(watchCalls.filter((c) => c.action === 'watch')).toHaveLength(2)
    })

    it('后端不支持监听时静默降级（不抛异常、不重复请求）', async () => {
      const { api, watchCalls } = makeWatchHarness({ watching: false })
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      expect(watchCalls.filter((c) => c.action === 'watch')).toHaveLength(1)
      // 再次注册：已知 unsupported，不再请求
      expect(await api.watchFileTreeDir('agent-1', '/home/user/proj')).toBe(false)
      expect(watchCalls.filter((c) => c.action === 'watch')).toHaveLength(1)
      // 手动刷新逻辑仍然可用
      expect(root.children.map((c) => c.name)).toEqual(['src'])
    })

    it('收起 Agent 时注销其全部目录监听', async () => {
      const { api, watchCalls } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      api.toggleAgentExpanded('agent-1') // 展开 Agent
      api.toggleAgentExpanded('agent-1') // 收起 Agent
      await flush()
      expect(watchCalls.filter((c) => c.action === 'unwatch')).toEqual([
        { action: 'unwatch', agent_id: 'agent-1', dir_path: '/home/user/proj', node_id: 'node-1' },
      ])
    })

    it('收到推送后只刷新对应目录节点', async () => {
      const { api, fetchWithAuth } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      const before = fetchWithAuth.mock.calls.length
      api.refreshFileTreeDirByPush('agent-1', '/home/user/proj')
      await new Promise((resolve) => setTimeout(resolve, 300)) // 等前端防抖窗口
      await flush()
      // 只发了一次 directories 请求（刷新该目录），没有刷新整棵树
      const dirCalls = fetchWithAuth.mock.calls.slice(before)
        .filter(([url]) => String(url).includes('directories?'))
      expect(dirCalls).toHaveLength(1)
      expect(decodeURIComponent(String(dirCalls[0][0]))).toContain('/home/user/proj')
      expect(root.loaded).toBe(true)
    })

    it('推送到达时目录已折叠则不刷新', async () => {
      const { api, fetchWithAuth } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      await api.handleFileTreeNodeClick('agent-1', root) // 折叠
      await flush()
      const before = fetchWithAuth.mock.calls.length
      api.refreshFileTreeDirByPush('agent-1', '/home/user/proj')
      await new Promise((resolve) => setTimeout(resolve, 300))
      await flush()
      expect(fetchWithAuth.mock.calls.length).toBe(before)
    })

    it('同一目录的连续推送被合并为一次刷新', async () => {
      const { api, fetchWithAuth } = makeWatchHarness()
      await api.initFileTree('agent-1', '/home/user/proj')
      const root = api.fileTreeState.value.get('agent-1')[0]
      await api.handleFileTreeNodeClick('agent-1', root)
      await flush()
      const before = fetchWithAuth.mock.calls.length
      api.refreshFileTreeDirByPush('agent-1', '/home/user/proj')
      api.refreshFileTreeDirByPush('agent-1', '/home/user/proj')
      api.refreshFileTreeDirByPush('agent-1', '/home/user/proj')
      await new Promise((resolve) => setTimeout(resolve, 300))
      await flush()
      const dirCalls = fetchWithAuth.mock.calls.slice(before)
        .filter(([url]) => String(url).includes('directories?'))
      expect(dirCalls).toHaveLength(1)
    })

    it('Agent 无 node_id 时不发监听请求（避免无意义 404）', async () => {
      const agent = { agent_id: 'agent-1', node_id: '', working_dir: '/home/user/proj' }
      const { api, watchCalls } = makeWatchHarness({ agent })
      expect(await api.watchFileTreeDir('agent-1', '/home/user/proj')).toBe(false)
      expect(watchCalls).toHaveLength(0)
    })
  })
})
