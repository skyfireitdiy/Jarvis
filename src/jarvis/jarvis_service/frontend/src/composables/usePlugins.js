// 插件前端扩展 组合式函数。
//
// 从 App.vue 的 <script setup> 中拆出（Issue #118 Step 8），保持行为完全一致：
// - 状态：pluginExtensions / pluginAdminTabs / pluginSidebarViews / pluginToolPanels / pluginPaneViews
//   / pluginContextMenuItems / pluginFileLinkHandlers / pluginMessageRenderers
// - 标题映射：pluginSidebarTitle / pluginToolPanelTitle / pluginPaneTitle / WORKSPACE_SIDEBAR_TITLES / workspaceSidebarTitle
// - 加载：loadPluginExtensionsForUi / resolvePluginExtensionComponent
// - 判断：isPluginSidebarView / isPluginToolView / isPluginPaneView
// - 异步组件缓存与激活：pluginSidebarCompCache / activePluginSidebarComp / activePluginToolPanelComp / activePluginPaneComp
//
// 依赖注入（调用方在 setup 中传入，须在其定义之后调用）：
// - workspaceSidebarView：侧边栏当前 view 的 ref（App.vue 创建，早于本 composable 调用点）
// - fetchPluginExtensions / loadExtensionComponent：插件扩展加载器（外部模块导入后传入）
// - fetchWithAuth / getHttpProtocol / hasAuthToken / getGatewayAddress：网关访问函数
import { computed, defineAsyncComponent, ref, watch } from 'vue'
export function usePlugins({
  workspaceSidebarView,
  fetchPluginExtensions,
  loadExtensionComponent,
  fetchWithAuth,
  getHttpProtocol,
  hasAuthToken,
  getGatewayAddress,
}) {
  // 插件前端扩展清单（方案2）：从各插件 config.yaml 的 frontend 声明解析而来。
  // 每项：{ nodeId, plugin, extType, id, title, entry, url }
  const pluginExtensions = ref([])
  // 按扩展点类型过滤
  const pluginAdminTabs = computed(() => pluginExtensions.value.filter(e => e.extType === 'admin_tabs'))
  const pluginSidebarViews = computed(() => pluginExtensions.value.filter(e => e.extType === 'sidebar_views'))
  const pluginToolPanels = computed(() => pluginExtensions.value.filter(e => e.extType === 'tool_panels'))
  const pluginPaneViews = computed(() => pluginExtensions.value.filter(e => e.extType === 'pane_views'))
  const pluginContextMenuItems = computed(() => pluginExtensions.value.filter(e => e.extType === 'context_menu_items'))
  // 文件链接处理器（file_link_handlers 扩展点）：会话消息 / diff 标题中点击文件路径时，
  // 按 match 条件（如扩展名）匹配到的插件回调优先执行；无匹配时默认在编辑器打开。
  const pluginFileLinkHandlers = computed(() => pluginExtensions.value.filter(e => e.extType === 'file_link_handlers'))
  // 文件路径右键菜单条目（file_link_menu_items 扩展点）：会话消息中右键文件路径时，
  // 按 match 条件（如扩展名）追加到右键菜单；点击后调用插件回调。
  const pluginFileLinkMenuItems = computed(() => pluginExtensions.value.filter(e => e.extType === 'file_link_menu_items'))
  // 消息渲染器（message_renderers 扩展点）：按消息类型接管渲染。渲染结果由后端
  // 插件渲染器生成并随消息 payload.html 下发，前端无需再调用；此处仅暴露声明清单。
  const pluginMessageRenderers = computed(() => pluginExtensions.value.filter(e => e.extType === 'message_renderers'))
  // 动态侧边栏 view 的标题映射：view 名 = `plugin:${id}`
  function pluginSidebarTitle(view) {
    const ext = pluginSidebarViews.value.find(e => `plugin:${e.id}` === view)
    return ext ? ext.title : ''
  }
  // tool_panels 扩展点复用侧边栏渲染：view 名 = `plugin-tool:${id}`
  function pluginToolPanelTitle(view) {
    const ext = pluginToolPanels.value.find(e => `plugin-tool:${e.id}` === view)
    return ext ? ext.title : ''
  }
  // pane_views 扩展点：view 名 = `plugin-pane:${id}`
  function pluginPaneTitle(view) {
    const ext = pluginPaneViews.value.find(e => `plugin-pane:${e.id}` === view)
    return ext ? ext.title : ''
  }
  // 侧边栏标题：按当前 view 映射；插件动态 view 走 pluginSidebarTitle / pluginToolPanelTitle
  const WORKSPACE_SIDEBAR_TITLES = {
    search: '全局搜索',
    git: 'Git',
    agents: 'Agent 列表',
    timers: '定时任务',
    plugins: '插件管理',
    orchestration: '编排查看',
  }
  const workspaceSidebarTitle = computed(() => {
    const view = workspaceSidebarView.value
    if (isPluginSidebarView(view)) return pluginSidebarTitle(view)
    if (isPluginToolView(view)) return pluginToolPanelTitle(view)
    return WORKSPACE_SIDEBAR_TITLES[view] || '目录树'
  })
  // 插件扩展清单是否已成功加载过（无论结果是否为空）。
  // 用于区分「尚未加载」与「已加载但确实没有该扩展」：
  // 刷新后 workspaceSidebarView 可能恢复成 plugin:xxx，此时清单还没回来，
  // 不能立刻判定「插件不存在」并回退，否则会把合法的插件视图误清掉。
  const pluginExtensionsLoaded = ref(false)
  // 加载插件扩展清单（登录后调用）；失败静默，不影响主界面
  async function loadPluginExtensionsForUi() {
    if (!hasAuthToken()) return
    const { host, port } = getGatewayAddress()
    const exts = await fetchPluginExtensions({
      fetchWithAuth,
      nodeId: 'master',
      baseUrl: `${host}:${port}`,
      getHttpProtocol,
    })
    pluginExtensions.value = exts
    pluginExtensionsLoaded.value = true
  }
  // 异步加载插件扩展组件（供侧边栏/管理面板渲染）
  function resolvePluginExtensionComponent(ext) {
    return loadExtensionComponent(ext, { fetchWithAuth, getHttpProtocol })
  }
  // 判断某个侧边栏 view 是否为插件扩展 view
  function isPluginSidebarView(view) {
    return typeof view === 'string' && view.startsWith('plugin:')
  }
  // 判断某个侧边栏 view 是否为插件 tool_panel 扩展 view
  function isPluginToolView(view) {
    return typeof view === 'string' && view.startsWith('plugin-tool:')
  }
  // 判断某个 pane view 是否为插件 pane_views 扩展 view
  function isPluginPaneView(view) {
    return typeof view === 'string' && view.startsWith('plugin-pane:')
  }
  // 缓存插件侧边栏的异步组件实例，避免 computed 每次返回新的 defineAsyncComponent。
  // 若每次返回新实例，Vue 重渲染 <component :is> 时会视为不同组件反复卸载/重载，
  // 导致插件组件"先渲染正常、随后被清空为空"。
  const pluginSidebarCompCache = new Map()
  // 按 view 解析插件 sidebar_views 异步组件（主栏/副栏各自按自己的 view 调用，避免共用主栏视图）
  function resolvePluginSidebarComp(view) {
    if (!isPluginSidebarView(view)) return null
    const ext = pluginSidebarViews.value.find(e => `plugin:${e.id}` === view)
    if (!ext) return null
    if (!pluginSidebarCompCache.has(ext.id)) {
      pluginSidebarCompCache.set(ext.id, defineAsyncComponent(() => resolvePluginExtensionComponent(ext)))
    }
    return pluginSidebarCompCache.get(ext.id)
  }
  // 按 view 解析插件 tool_panels 异步组件（复用 pluginSidebarCompCache 缓存，
  // 但用 plugin-tool: 前缀作 key，避免与同名 sidebar_views 扩展互相覆盖）
  function resolvePluginToolComp(view) {
    if (!isPluginToolView(view)) return null
    const ext = pluginToolPanels.value.find(e => `plugin-tool:${e.id}` === view)
    if (!ext) return null
    const cacheKey = `plugin-tool:${ext.id}`
    if (!pluginSidebarCompCache.has(cacheKey)) {
      pluginSidebarCompCache.set(cacheKey, defineAsyncComponent(() => resolvePluginExtensionComponent(ext)))
    }
    return pluginSidebarCompCache.get(cacheKey)
  }
  // 当前激活的插件侧边栏 view 对应的异步组件（用于 <component :is> 渲染）
  const activePluginSidebarComp = computed(() => resolvePluginSidebarComp(workspaceSidebarView.value))
  // 当前激活的插件 tool_panel view 对应的异步组件
  const activePluginToolPanelComp = computed(() => resolvePluginToolComp(workspaceSidebarView.value))
  // 按 view 解析插件 pane 异步组件（供 pane 渲染按 pane.view 解析；复用 pluginSidebarCompCache
  // 缓存，但用 plugin-pane: 前缀作 key，避免与同名 sidebar_views / tool_panels 扩展互相覆盖）
  function resolvePluginPaneComp(view) {
    if (!isPluginPaneView(view)) return null
    const ext = pluginPaneViews.value.find(e => `plugin-pane:${e.id}` === view)
    if (!ext) return null
    const cacheKey = `plugin-pane:${ext.id}`
    if (!pluginSidebarCompCache.has(cacheKey)) {
      pluginSidebarCompCache.set(cacheKey, defineAsyncComponent(() => resolvePluginExtensionComponent(ext)))
    }
    return pluginSidebarCompCache.get(cacheKey)
  }
  // 当前激活的插件 pane view 对应的异步组件（基于 workspaceSidebarView，向后兼容）
  const activePluginPaneComp = computed(() => resolvePluginPaneComp(workspaceSidebarView.value))
  // 当前侧边栏 view 是否为插件视图（含 sidebar / tool_panel / pane 三种前缀）
  function isPluginView(view) {
    return isPluginSidebarView(view) || isPluginToolView(view) || isPluginPaneView(view)
  }
  // 侧边栏插件视图的渲染状态：'none' 非插件视图 / 'loading' 清单未加载完 /
  // 'unavailable' 清单已加载但找不到该扩展（插件已卸载或扩展被移除） / 'ready' 可渲染。
  // 渲染层据此区分「加载中」与「插件不可用」，避免恢复出纯空白侧边栏。
  const pluginSidebarState = computed(() => pluginSidebarStateFor(workspaceSidebarView.value))
  // 按指定 view 计算插件视图渲染状态（主栏/副栏各自按自己的 view 调用）
  function pluginSidebarStateFor(view) {
    if (!isPluginView(view)) return 'none'
    if (!pluginExtensionsLoaded.value) return 'loading'
    const ready = isPluginSidebarView(view)
      ? !!resolvePluginSidebarComp(view)
      : isPluginToolView(view)
        ? !!resolvePluginToolComp(view)
        : !!resolvePluginPaneComp(view)
    return ready ? 'ready' : 'unavailable'
  }
  // 插件扩展清单加载完成后校验恢复出来的侧边栏视图：
  // 若持久化的 plugin:xxx 对应的插件已卸载（或扩展被移除），回退到内置的 agent 列表，
  // 否则侧边栏会一直停在一个渲染不出来的视图上（内容区空白）。
  // 只在清单「首次加载完成」时判定一次，之后用户主动切换视图不再干预。
  watch(pluginExtensionsLoaded, (loaded) => {
    if (!loaded) return
    const view = workspaceSidebarView.value
    if (!isPluginView(view)) return
    if (pluginSidebarState.value !== 'unavailable') return
    workspaceSidebarView.value = 'agents'
  })
  return {
    pluginExtensions,
    pluginExtensionsLoaded,
    isPluginView,
    pluginSidebarState,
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
    pluginSidebarStateFor,
  }
}
