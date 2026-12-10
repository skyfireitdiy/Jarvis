<template>
  <aside class="plugin-sidebar">
    <div class="plugin-sidebar-header">
      <h3 class="plugin-sidebar-title">插件管理</h3>
      <button
        class="plugin-sidebar-refresh"
        tabindex="-1"
        title="刷新插件列表"
        :disabled="loadingPlugins"
        @click="loadPlugins"
      >⟳</button>
    </div>
    <div class="plugin-sidebar-tabs">
      <button
        class="plugin-sidebar-tab"
        :class="{ active: activeTab === 'installed' }"
        @click="switchTab('installed')"
      >已安装</button>
      <button
        class="plugin-sidebar-tab"
        :class="{ active: activeTab === 'market' }"
        @click="switchTab('market')"
      >市场</button>
    </div>

    <div class="plugin-sidebar-content">
      <!-- 节点选择 -->
      <div v-if="activeTab === 'installed' || activeTab === 'market'" class="plugin-node-select">
        <select v-model="pluginNodeId" class="plugin-node-select-input" @change="onNodeChange">
          <option value="master">本节点 (master)</option>
          <option v-for="node in availableNodeOptions" :key="node.node_id" :value="node.node_id">
            {{ formatNodeOptionLabel(node) }}
          </option>
        </select>
      </div>

      <!-- 安装插件 -->
      <div v-if="activeTab === 'installed'" class="plugin-install">
        <div class="plugin-install-title">安装插件</div>
        <input
          v-model="installSource"
          class="plugin-install-input"
          placeholder="插件来源：git 仓库地址、本地目录或压缩文件"
          @keyup.enter="installPlugin"
        />
        <div class="plugin-install-row">
          <label class="plugin-force-label">
            <input type="checkbox" v-model="installForce" />
            <span>强制覆盖</span>
          </label>
          <button class="plugin-btn plugin-btn-primary" :disabled="installingPlugin || !installSource" @click="installPlugin">
            {{ installingPlugin ? '安装中...' : '安装' }}
          </button>
        </div>
      </div>

      <!-- 手动检查更新 -->
      <div v-if="activeTab === 'installed'" class="plugin-check-update">
        <button
          class="plugin-btn plugin-btn-sm"
          :disabled="checkingUpdate || loadingPlugins"
          @click="checkPluginUpdates"
        >
          {{ checkingUpdate ? '检查中...' : '手动检查更新' }}
        </button>
        <span class="plugin-check-update-hint">检查 git 插件是否有新版本</span>
      </div>

      <!-- 插件列表 -->
      <div v-if="activeTab === 'installed'" class="plugin-list">
        <div v-if="loadingPlugins" class="plugin-empty">加载中...</div>
        <div v-else-if="plugins.length === 0" class="plugin-empty">该节点暂无已安装插件</div>
        <div v-else class="plugin-list-inner">
          <div
            v-for="plugin in plugins"
            :key="plugin.id || plugin.name"
            class="plugin-item"
            @contextmenu.prevent="openCapMenu(plugin, $event)"
          >
            <div class="plugin-item-head">
              <span class="plugin-item-head-left">
                <span
                  v-if="plugin.logo"
                  class="plugin-item-logo"
                  v-html="plugin.logo"
                ></span>
                <span class="plugin-item-text">
                  <span class="plugin-item-name" :title="plugin.name">{{ plugin.name }}</span>
                  <span v-if="plugin.description" class="plugin-item-desc" :title="plugin.description">{{ plugin.description }}</span>
                </span>
              </span>
              <span class="plugin-item-head-right">
                <button
                  v-if="!plugin.disabled && plugin.capabilities && plugin.capabilities.length"
                  class="plugin-btn plugin-btn-sm plugin-cap-btn"
                  @click.stop="openCapModal(plugin)"
                >能力</button>
                <span class="plugin-item-version">
                  {{ plugin.version || '-' }}
                  <span v-if="plugin.builtin" class="plugin-item-badge">内置</span>
                  <span v-if="plugin.disabled" class="plugin-item-badge plugin-item-badge-disabled">已禁用</span>
                  <button
                    v-if="!plugin.builtin && plugin.hasUpdate"
                    class="plugin-btn plugin-btn-sm plugin-update-btn"
                    :disabled="pluginBusy[plugin.id || plugin.name]"
                    @click.stop="upgradePlugin(plugin)"
                  >更新</button>
                  <button
                    v-if="plugin.disabled"
                    class="plugin-btn plugin-btn-sm plugin-enable-btn"
                    :disabled="pluginBusy[plugin.id || plugin.name]"
                    @click.stop="enablePlugin(plugin)"
                  >启用</button>
                  <button
                    v-else
                    class="plugin-btn plugin-btn-sm plugin-disable-btn"
                    :disabled="pluginBusy[plugin.id || plugin.name]"
                    @click.stop="disablePlugin(plugin)"
                  >禁用</button>
                </span>
              </span>
            </div>
            <div v-if="formatDependencies(plugin.dependencies) !== '-'" class="plugin-item-meta">
              <span class="plugin-item-meta-label">依赖</span> {{ formatDependencies(plugin.dependencies) }}
            </div>
            <div class="plugin-item-meta">
              <span class="plugin-item-meta-label">前端扩展</span> {{ plugin.frontend ? '是' : '否' }}
            </div>
          </div>
        </div>
      </div>

      <!-- 市场浏览 -->
      <div v-if="activeTab === 'market'" class="plugin-market">
        <div class="plugin-market-header">
          <span class="plugin-market-title">插件市场</span>
          <button
            class="plugin-sidebar-refresh"
            tabindex="-1"
            title="刷新市场"
            :disabled="loadingMarket"
            @click="loadMarket"
          >⟳</button>
        </div>
        <!-- 搜索 + 过滤 -->
        <div class="plugin-market-toolbar">
          <input
            v-model="marketKeyword"
            class="plugin-market-search"
            placeholder="搜索插件名称/描述/作者"
            @input="onMarketQueryChange"
          />
          <select
            v-model="marketCategory"
            class="plugin-market-filter"
            @change="onMarketQueryChange"
          >
            <option value="">全部分类</option>
            <option v-for="c in marketCategories" :key="c" :value="c">{{ c }}</option>
          </select>
          <select
            v-model="marketRepoFilter"
            class="plugin-market-filter"
            @change="onMarketQueryChange"
          >
            <option value="">全部来源</option>
            <option v-for="r in marketRepos" :key="r" :value="r">{{ r }}</option>
          </select>
          <label class="plugin-market-installed-label">
            <input type="checkbox" v-model="marketInstalledOnly" @change="onMarketQueryChange" />
            <span>只看已安装</span>
          </label>
        </div>
        <div v-if="loadingMarket" class="plugin-empty">加载中...</div>
        <div v-else-if="marketPlugins.length === 0" class="plugin-empty">市场暂无可用插件</div>
        <div v-else class="plugin-list-inner">
          <div
            v-for="mp in marketPlugins"
            :key="mp.id || mp.repo"
            class="plugin-item plugin-market-item"
          >
            <div class="plugin-item-head">
              <span class="plugin-item-head-left">
                <span v-if="mp.logo" class="plugin-item-logo" v-html="mp.logo"></span>
                <span class="plugin-item-text">
                  <span class="plugin-item-name" :title="mp.name">{{ mp.name }}</span>
                  <span v-if="mp.description" class="plugin-item-desc" :title="mp.description">{{ mp.description }}</span>
                </span>
              </span>
              <button
                v-if="!mp.installed"
                class="plugin-btn plugin-btn-sm plugin-btn-primary"
                :disabled="marketBusy[mp.id || mp.repo]"
                @click="installFromMarket(mp)"
              >{{ marketBusy[mp.id || mp.repo] ? '安装中...' : '安装' }}</button>
              <span v-else class="plugin-item-installed-badge">已安装</span>
            </div>
            <div class="plugin-item-meta">
              <span class="plugin-item-meta-label">作者</span> {{ mp.author || '-' }}
              <span v-if="mp.categories && mp.categories.length" class="plugin-market-cats">
                <span class="plugin-item-meta-label">分类</span> {{ mp.categories.join(', ') }}
              </span>
              <span class="plugin-market-cats">
                <span class="plugin-item-meta-label">版本</span> {{ mp.version || '-' }}
              </span>
            </div>
          </div>
        </div>
        <!-- 分页 -->
        <div v-if="marketTotalPages > 1" class="plugin-market-pagination">
          <button
            class="plugin-btn plugin-btn-sm"
            :disabled="marketPage <= 1 || loadingMarket"
            @click="goMarketPage(marketPage - 1)"
          >上一页</button>
          <span class="plugin-market-pageinfo">第 {{ marketPage }} / {{ marketTotalPages }} 页 · 共 {{ marketTotal }} 个</span>
          <button
            class="plugin-btn plugin-btn-sm"
            :disabled="marketPage >= marketTotalPages || loadingMarket"
            @click="goMarketPage(marketPage + 1)"
          >下一页</button>
        </div>
      </div>
    </div>

    <!-- 右键菜单 -->
    <div
      v-if="capMenuVisible"
      class="plugin-cap-menu"
      :style="capMenuStyle"
      @click.stop
    >
      <button
        v-if="capMenuPlugin && capMenuPlugin.capabilities && capMenuPlugin.capabilities.length"
        class="plugin-cap-menu-item"
        @click="openCapModal(capMenuPlugin)"
      >能力详情</button>
      <button
        v-if="capMenuPlugin && capMenuPlugin.disabled"
        class="plugin-cap-menu-item"
        @click="enablePluginFromMenu(capMenuPlugin)"
      >启用</button>
      <button
        v-else-if="capMenuPlugin"
        class="plugin-cap-menu-item"
        @click="disablePluginFromMenu(capMenuPlugin)"
      >禁用</button>
      <button
        v-if="capMenuPlugin && !capMenuPlugin.builtin"
        class="plugin-cap-menu-item plugin-cap-menu-item-danger"
        @click="uninstallPluginFromMenu(capMenuPlugin)"
      >卸载</button>
    </div>

    <!-- 能力详情弹窗 -->
    <div v-if="capModalPlugin" class="cap-modal-overlay" @click.self="closeCapModal">
      <div class="cap-modal">
        <div class="cap-modal-header">
          <span class="cap-modal-title">{{ capModalPlugin.name }} · 能力详情</span>
          <button class="cap-modal-close" @click="closeCapModal">✕</button>
        </div>
        <div class="cap-modal-body">
          <div
            v-for="(cap, idx) in capModalPlugin.capabilities"
            :key="idx"
            class="cap-modal-item"
          >
            <span class="cap-modal-name">{{ cap.name }}</span>
            <span v-if="cap.description" class="cap-modal-desc">：{{ cap.description }}</span>
          </div>
        </div>
      </div>
    </div>
  </aside>
</template>



<script setup>
import { ref, onMounted, onUnmounted } from 'vue'

const props = defineProps({
  fetchWithAuth: { type: Function, required: true },
  gatewayUrl: { type: String, default: '127.0.0.1:8000' },
  showToast: { type: Function, default: () => {} },
  showConfirm: { type: Function, default: () => {} },
  getHttpProtocol: { type: Function, default: () => 'http' },
  availableNodeOptions: { type: Array, default: () => [] },
})

// 状态
const pluginNodeId = ref('master')
const plugins = ref([])
const loadingPlugins = ref(false)
const checkingUpdate = ref(false)

const installingPlugin = ref(false)
const installSource = ref('')
const installForce = ref(false)
const pluginBusy = ref({})

// 市场浏览
const activeTab = ref('installed')
const marketPlugins = ref([])
const loadingMarket = ref(false)
const marketBusy = ref({})
// 市场搜索 / 过滤 / 分页
const marketKeyword = ref('')
const marketCategory = ref('')
const marketRepoFilter = ref('')
const marketInstalledOnly = ref(false)
const marketCategories = ref([])
const marketRepos = ref([])
const marketPage = ref(1)
const marketTotal = ref(0)
const marketTotalPages = ref(1)
const marketPageSize = ref(20)

// 能力详情：右键菜单 + 弹窗
const capMenuVisible = ref(false)
const capMenuStyle = ref({})
const capMenuPlugin = ref(null)
const capModalPlugin = ref(null)

function openCapMenu(plugin, event) {
  capMenuPlugin.value = plugin
  const menuWidth = 140
  const menuHeight = 36
  let left = event.clientX
  let top = event.clientY
  // 不超出视口右下缘
  if (left + menuWidth > window.innerWidth - 8) left = window.innerWidth - menuWidth - 8
  if (left < 8) left = 8
  if (top + menuHeight > window.innerHeight - 8) top = window.innerHeight - menuHeight - 8
  if (top < 8) top = 8
  capMenuStyle.value = { left: left + 'px', top: top + 'px' }
  capMenuVisible.value = true
}

function closeCapMenu() {
  capMenuVisible.value = false
  capMenuPlugin.value = null
}

function openCapModal(plugin) {
  closeCapMenu()
  if (!plugin || !plugin.capabilities || !plugin.capabilities.length) return
  capModalPlugin.value = plugin
}

function closeCapModal() {
  capModalPlugin.value = null
}

function getGatewayAddress() {

  const raw = (props.gatewayUrl || '127.0.0.1:8000').trim()
  if (raw.includes('://')) {
    try {
      const url = new URL(raw)
      const isTls = url.protocol === 'https:' || url.protocol === 'wss:'
      return {
        host: url.hostname || '127.0.0.1',
        port: url.port || (isTls ? '443' : '80'),
      }
    } catch (e) {
      return { host: '127.0.0.1', port: '8000' }
    }
  }
  const parts = raw.split(':')
  return { host: parts[0] || '127.0.0.1', port: parts[1] || '8000' }
}

function buildApiUrl(path) {
  const { host, port } = getGatewayAddress()
  const proto = props.getHttpProtocol ? props.getHttpProtocol() : 'http'
  return `${proto}://${host}:${port}${path}`
}

function formatNodeOptionLabel(node) {
  const nodeId = String(node?.node_id || '').trim()
  const status = String(node?.status || node?.runtime_status || '').trim()
  const label = String(node?.label || node?.agent_label || '').trim()
  const isStopped = !status || status === 'stopped' || status === 'stop' || status === 'terminated'
  if (!isStopped && label) return `${nodeId} (${status}) - ${label}`
  return status ? `${nodeId} (${status})` : nodeId
}

function formatDependencies(deps) {
  if (!deps) return '-'
  if (Array.isArray(deps)) return deps.length ? deps.join(', ') : '-'
  if (typeof deps === 'object') {
    const parts = []
    if (deps.plugins) {
      const p = deps.plugins
      if (Array.isArray(p)) parts.push(p.map(x => x.name || x).join(', '))
      else if (typeof p === 'object') parts.push(Object.keys(p).join(', '))
      else parts.push(String(p))
    }
    if (deps.python) {
      const py = deps.python
      if (Array.isArray(py)) parts.push(py.join(', '))
      else if (typeof py === 'object') parts.push(Object.keys(py).join(', '))
      else parts.push(String(py))
    }
    if (deps.commands) {
      const c = deps.commands
      parts.push(Array.isArray(c) ? c.join(', ') : String(c))
    }
    return parts.length ? parts.join('; ') : '-'
  }
  return String(deps)
}

async function loadPlugins() {
  loadingPlugins.value = true
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins`))
    const result = await resp.json()
    if (result.success) plugins.value = result.data?.plugins || []
    else props.showToast(result.error?.message || '加载插件失败', 'error')
  } catch (e) { props.showToast('加载插件失败: ' + e.message, 'error') }
  finally { loadingPlugins.value = false }
}

async function checkPluginUpdates() {
  checkingUpdate.value = true
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/check-update`), {
      method: 'POST',
      body: JSON.stringify({}),
    })
    const result = await resp.json()
    if (result.success) {
      const updates = result.data?.updates || {}
      const pending = Object.keys(updates).filter(k => updates[k])
      props.showToast(pending.length ? `发现 ${pending.length} 个插件有更新` : '所有插件已是最新', 'success')
      loadPlugins()
    } else props.showToast(result.error?.message || '检查更新失败', 'error')
  } catch (e) { props.showToast('检查更新失败: ' + e.message, 'error') }
  finally { checkingUpdate.value = false }
}

// 插件安装失败时提取可展示的错误信息：优先后端 error.message，
// 其次用 data.output（插件管理函数内部捕获的详细输出）兜底，避免只显示笼统的「安装失败」。
function pluginInstallError(result) {
  if (result?.error?.message) return result.error.message
  const output = result?.data?.output
  if (Array.isArray(output) && output.length) return output.join('\n')
  if (typeof output === 'string' && output.trim()) return output
  return ''
}

async function installPlugin() {
  if (!installSource.value) { props.showToast('请填写插件来源', 'warning'); return }
  installingPlugin.value = true
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/install`), {
      method: 'POST',
      body: JSON.stringify({
        source: installSource.value,
        force: installForce.value,
      }),
    })
    const result = await resp.json()
    if (result.success) {
      props.showToast('插件安装成功', 'success')
      installSource.value = ''
      installForce.value = false
      loadPlugins()
    } else props.showToast(pluginInstallError(result) || '插件安装失败', 'error')
  } catch (e) { props.showToast('插件安装失败: ' + e.message, 'error') }
  finally { installingPlugin.value = false }
}

function switchTab(tab) {
  activeTab.value = tab
  if (tab === 'market' && marketPlugins.value.length === 0 && !loadingMarket.value) {
    loadMarket()
  }
}

function onNodeChange() {
  // 已安装页切换节点需重新加载该节点插件；市场页的 installed 标记也依赖当前节点已安装插件
  if (activeTab.value === 'installed') loadPlugins()
  else if (activeTab.value === 'market') loadMarket()
}

// 市场查询参数变化：重置到第一页并重新加载
function onMarketQueryChange() {
  marketPage.value = 1
  loadMarket()
}

function goMarketPage(page) {
  if (page < 1 || page > marketTotalPages.value) return
  marketPage.value = page
  loadMarket()
}

async function loadMarket() {
  loadingMarket.value = true
  try {
    const params = new URLSearchParams()
    if (marketKeyword.value.trim()) params.set('keyword', marketKeyword.value.trim())
    if (marketCategory.value) params.set('category', marketCategory.value)
    if (marketRepoFilter.value) params.set('market_repo', marketRepoFilter.value)
    // 已安装插件 id 集合：以当前节点已安装插件为准（后端据此为市场插件打 installed 标记）
    const installedNames = plugins.value.map(p => p.id || p.name).filter(Boolean)
    if (installedNames.length) params.set('installed_names', installedNames.join(','))
    if (marketInstalledOnly.value) params.set('installed', 'true')
    params.set('page', String(marketPage.value))
    params.set('page_size', String(marketPageSize.value))
    const qs = params.toString()
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/plugins/market${qs ? '?' + qs : ''}`))
    const result = await resp.json()
    if (result.success) {
      marketPlugins.value = result.data?.plugins || []
      marketTotal.value = result.data?.total ?? marketPlugins.value.length
      marketTotalPages.value = result.data?.total_pages ?? 1
      marketCategories.value = result.data?.filters?.categories || []
      marketRepos.value = result.data?.filters?.market_repos || []
    } else props.showToast(result.error?.message || '加载插件市场失败', 'error')
  } catch (e) { props.showToast('加载插件市场失败: ' + e.message, 'error') }
  finally { loadingMarket.value = false }
}

async function installFromMarket(mp) {
  const key = mp.id || mp.repo
  const source = `${mp.repo}${mp.branch ? '#' + mp.branch : ''}`
  props.showConfirm(`确定从市场安装插件 ${mp.name}？\n来源：${source}`, () => {
    marketBusy.value = { ...marketBusy.value, [key]: true }
    doInstallFromMarket(mp, key, source)
  })
}

async function doInstallFromMarket(mp, key, source) {
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/install`), {
      method: 'POST',
      body: JSON.stringify({ source, force: false }),
    })
    const result = await resp.json()
    if (result.success) {
      props.showToast(`插件 ${mp.name} 安装成功`, 'success')
      activeTab.value = 'installed'
      loadPlugins()
    } else props.showToast(pluginInstallError(result) || '插件安装失败', 'error')
  } catch (e) { props.showToast('插件安装失败: ' + e.message, 'error') }
  finally { marketBusy.value = { ...marketBusy.value, [key]: false } }
}

async function upgradePlugin(plugin) {
  props.showConfirm(`确定升级插件 ${plugin.name}？`, () => {
    pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: true }
    doUpgradePlugin(plugin)
  })
}

async function doUpgradePlugin(plugin) {
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/${encodeURIComponent(plugin.id || plugin.name)}/upgrade`), {
      method: 'POST',
      body: JSON.stringify({}),
    })
    const result = await resp.json()
    if (result.success) { props.showToast(`插件 ${plugin.name} 已升级`, 'success'); loadPlugins() }
    else props.showToast(result.error?.message || '插件升级失败', 'error')
  } catch (e) { props.showToast('插件升级失败: ' + e.message, 'error') }
  finally { pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: false } }
}

async function uninstallPlugin(plugin) {
  props.showConfirm(`确定卸载插件 ${plugin.name}？\n此操作不可恢复，插件目录将被删除。`, () => {
    pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: true }
    doUninstallPlugin(plugin)
  })
}

async function disablePlugin(plugin) {
  props.showConfirm(`确定禁用插件 ${plugin.name}？\n禁用后该插件的工具/规则/前端等扩展点将不再注册，可随时重新启用。`, () => {
    pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: true }
    doDisablePlugin(plugin)
  })
}

async function enablePlugin(plugin) {
  pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: true }
  doEnablePlugin(plugin)
}

async function doDisablePlugin(plugin) {
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/${encodeURIComponent(plugin.id || plugin.name)}/disable`), {
      method: 'POST',
      body: JSON.stringify({}),
    })
    const result = await resp.json()
    if (result.success) { props.showToast(`插件 ${plugin.name} 已禁用`, 'success'); loadPlugins() }
    else props.showToast(result.error?.message || '插件禁用失败', 'error')
  } catch (e) { props.showToast('插件禁用失败: ' + e.message, 'error') }
  finally { pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: false } }
}

async function doEnablePlugin(plugin) {
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/${encodeURIComponent(plugin.id || plugin.name)}/enable`), {
      method: 'POST',
      body: JSON.stringify({}),
    })
    const result = await resp.json()
    if (result.success) { props.showToast(`插件 ${plugin.name} 已启用`, 'success'); loadPlugins() }
    else props.showToast(result.error?.message || '插件启用失败', 'error')
  } catch (e) { props.showToast('插件启用失败: ' + e.message, 'error') }
  finally { pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: false } }
}

// 右键菜单卸载：先关闭菜单再执行卸载（避免 capMenuPlugin 被清空后取不到插件）
function uninstallPluginFromMenu(plugin) {
  closeCapMenu()
  uninstallPlugin(plugin)
}

// 右键菜单禁用：先关闭菜单再执行禁用
function disablePluginFromMenu(plugin) {
  closeCapMenu()
  disablePlugin(plugin)
}

// 右键菜单启用：先关闭菜单再执行启用
function enablePluginFromMenu(plugin) {
  closeCapMenu()
  enablePlugin(plugin)
}

async function doUninstallPlugin(plugin) {
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/node/${encodeURIComponent(pluginNodeId.value)}/plugins/${encodeURIComponent(plugin.id || plugin.name)}/uninstall`), {
      method: 'POST',
      body: JSON.stringify({}),
    })
    const result = await resp.json()
    if (result.success) { props.showToast(`插件 ${plugin.name} 已卸载`, 'success'); loadPlugins() }
    else props.showToast(result.error?.message || '插件卸载失败', 'error')
  } catch (e) { props.showToast('插件卸载失败: ' + e.message, 'error') }
  finally { pluginBusy.value = { ...pluginBusy.value, [plugin.id || plugin.name]: false } }
}

onMounted(() => {
  loadPlugins()
  document.addEventListener('click', closeCapMenu)
  document.addEventListener('keydown', onCapKeydown)
})

onUnmounted(() => {
  document.removeEventListener('click', closeCapMenu)
  document.removeEventListener('keydown', onCapKeydown)
})

function onCapKeydown(event) {
  if (event.key === 'Escape') {
    closeCapMenu()
    closeCapModal()
  }
}

defineExpose({ loadPlugins })
</script>

<style scoped>
.plugin-sidebar {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--bg-secondary, #0b1424);
  color: var(--text-primary, #d6e4f0);
  font-size: 13px;
}
.plugin-sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border-color, #1a2a3a);
  flex-shrink: 0;
}
.plugin-sidebar-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary, #d6e4f0);
}
.plugin-sidebar-refresh {
  background: none;
  border: none;
  color: var(--text-secondary, #8ba3b8);
  font-size: 15px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
  transition: all 0.2s;
}
.plugin-sidebar-refresh:hover:not(:disabled) {
  color: var(--accent, var(--color-accent));
  background: color-mix(in srgb, var(--color-accent) 10%, transparent);
}
.plugin-sidebar-refresh:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.plugin-sidebar-tabs {
  display: flex;
  gap: 4px;
  padding: 8px 12px 10px;
  border-bottom: 1px solid var(--border-color, #1a2a3a);
  flex-shrink: 0;
}
.plugin-sidebar-tab {
  padding: 5px 14px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: none;
  color: var(--text-secondary, #8ba3b8);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s;
}
.plugin-sidebar-tab:hover {
  color: var(--accent, var(--color-accent));
  background: color-mix(in srgb, var(--color-accent) 8%, transparent);
}
.plugin-sidebar-tab.active {
  color: var(--accent, var(--color-accent));
  background: color-mix(in srgb, var(--color-accent) 12%, transparent);
  border-color: color-mix(in srgb, var(--color-accent) 30%, transparent);
}
.plugin-sidebar-content {
  flex: 1;
  overflow-y: auto;
  padding: 10px 12px;
  min-height: 0;
}
.plugin-node-select {
  margin-bottom: 12px;
}
.plugin-node-select-input {
  width: 100%;
  padding: 7px 10px;
  background: var(--bg-primary, #080c16);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
  color: var(--text-primary, #d6e4f0);
  font-size: 13px;
  cursor: pointer;
  outline: none;
  transition: border-color 0.2s;
}
.plugin-node-select-input:focus {
  border-color: var(--accent, var(--color-accent));
}
.plugin-install {
  margin-bottom: 14px;
  padding: 10px;
  background: var(--bg-primary, #080c16);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
}
.plugin-install-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary, #8ba3b8);
  margin-bottom: 8px;
}
.plugin-install-input {
  width: 100%;
  padding: 6px 10px;
  background: var(--bg-secondary, #0b1424);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
  color: var(--text-primary, #d6e4f0);
  font-size: 12px;
  outline: none;
  transition: border-color 0.2s;
  box-sizing: border-box;
}
.plugin-install-input:focus {
  border-color: var(--accent, var(--color-accent));
}
.plugin-install-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 8px;
}
.plugin-check-update {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}
.plugin-check-update-hint {
  font-size: 11px;
  color: var(--text-secondary, #888);
}
.plugin-force-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary, #8ba3b8);
  cursor: pointer;
  flex-shrink: 0;
}
.plugin-force-label input[type="checkbox"] {
  width: 14px;
  height: 14px;
  cursor: pointer;
  accent-color: var(--accent, var(--color-accent));
}
.plugin-list {
  min-height: 0;
}
.plugin-empty {
  text-align: center;
  padding: 20px 0;
  color: var(--text-secondary, #888);
  font-size: 12px;
}
.plugin-list-inner {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.plugin-item {
  padding: 10px;
  background: var(--bg-primary, #080c16);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
  transition: border-color 0.2s;
}
.plugin-item:hover {
  border-color: var(--accent, var(--color-accent));
}
.plugin-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.plugin-item-head-left {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}
.plugin-item-text {
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-width: 0;
  flex: 1;
}
.plugin-item-logo {
  width: 60px;
  height: 60px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: var(--bg-secondary, #0b1424);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 8px;
  padding: 6px;
  box-sizing: border-box;
}
.plugin-item-logo :deep(svg) {
  width: 100%;
  height: 100%;
  display: block;
}
.plugin-item-logo :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}
.plugin-item-name {
  font-weight: 600;
  color: var(--accent, var(--color-accent));
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.plugin-item-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
/* 能力入口按钮：桌面端用右键菜单，默认隐藏；移动端点击直接打开能力详情弹窗时显示 */
.plugin-cap-btn {
  display: none;
}
.plugin-item-version {
  font-size: 12px;
  color: var(--text-secondary, #8ba3b8);
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}
.plugin-update-btn {
  padding: 2px 8px;
  font-size: 11px;
  line-height: 1.4;
}
.plugin-disable-btn,
.plugin-enable-btn {
  padding: 2px 8px;
  font-size: 11px;
  line-height: 1.4;
}
.plugin-disable-btn {
  color: var(--text-secondary, #8ba3b8);
  border-color: rgba(139, 163, 184, 0.3);
}
.plugin-disable-btn:hover:not(:disabled) {
  color: #f87171;
  border-color: rgba(248, 113, 113, 0.5);
}
.plugin-enable-btn {
  color: #4ade80;
  border-color: rgba(74, 222, 128, 0.4);
}
.plugin-enable-btn:hover:not(:disabled) {
  color: #4ade80;
  background: rgba(74, 222, 128, 0.1);
}
.plugin-item-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 3px;
  background: color-mix(in srgb, var(--color-accent) 12%, transparent);
  color: var(--accent, var(--color-accent));
  border: 1px solid color-mix(in srgb, var(--color-accent) 30%, transparent);
  flex-shrink: 0;
}
.plugin-item-badge-disabled {
  background: rgba(248, 113, 113, 0.12);
  color: #f87171;
  border-color: rgba(248, 113, 113, 0.3);
}
/* 市场列表「已安装」徽章：替代安装按钮 */
.plugin-item-installed-badge {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 4px;
  background: rgba(74, 222, 128, 0.1);
  color: #4ade80;
  border: 1px solid rgba(74, 222, 128, 0.3);
  flex-shrink: 0;
}
/* 右键菜单：能力详情入口 */
.plugin-cap-menu {
  position: fixed;
  z-index: 10000;
  min-width: 120px;
  background: var(--bg-secondary, #0b1424);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.45);
  padding: 4px;
}
.plugin-cap-menu-item {
  display: block;
  width: 100%;
  text-align: left;
  padding: 8px 12px;
  border: none;
  background: none;
  color: var(--text-primary, #d6e4f0);
  font-size: 13px;
  border-radius: 4px;
  cursor: pointer;
  transition: background 0.15s;
}
.plugin-cap-menu-item:hover {
  background: color-mix(in srgb, var(--color-accent) 10%, transparent);
}
.plugin-cap-menu-item-danger {
  color: var(--color-error, #ff3c48);
}
.plugin-cap-menu-item-danger:hover {
  background: rgba(255, 60, 72, 0.1);
}
/* 能力详情弹窗 */
.cap-modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 3100 !important;
}
.cap-modal {
  background: var(--bg-secondary, #0b1424);
  color: var(--text-primary, #d6e4f0);
  border-radius: 12px;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.3);
  width: 520px;
  max-width: calc(100vw - 32px);
  max-height: calc(100vh - 64px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.cap-modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid var(--border-color, #1a2a3a);
}
.cap-modal-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--accent, var(--color-accent));
}
.cap-modal-close {
  border: none;
  background: none;
  color: var(--text-secondary, #8ba3b8);
  font-size: 16px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}
.cap-modal-close:hover {
  background: rgba(255, 60, 72, 0.1);
  color: var(--color-error, #ff3c48);
}
.cap-modal-body {
  padding: 10px 18px 18px;
  overflow-y: auto;
}
.cap-modal-item {
  margin-top: 10px;
  font-size: 13px;
  line-height: 1.5;
  word-break: break-word;
}
.cap-modal-item:first-child {
  margin-top: 0;
}
.cap-modal-name {
  color: var(--text-primary, #d6e4f0);
  font-weight: 500;
}
.cap-modal-desc {
  color: var(--text-tertiary, #5a6b7d);
}
.plugin-item-desc {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-secondary, #8ba3b8);
  line-height: 1.4;
  word-break: break-word;
  /* 多行截断：最多显示 2 行，超出省略，悬停通过 title 查看完整内容 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.plugin-item-meta {
  margin-top: 4px;
  font-size: 11px;
  color: var(--text-secondary, #8ba3b8);
  word-break: break-word;
}
.plugin-item-meta-label {
  color: var(--text-tertiary, #5a6b7d);
}
.plugin-market-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.plugin-market-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary, #8ba3b8);
}
.plugin-market-toolbar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
}
.plugin-market-search {
  width: 100%;
  padding: 6px 10px;
  background: var(--bg-secondary, #0b1424);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
  color: var(--text-primary, #d6e4f0);
  font-size: 12px;
  outline: none;
  transition: border-color 0.2s;
  box-sizing: border-box;
}
.plugin-market-search:focus {
  border-color: var(--accent, var(--color-accent));
}
.plugin-market-filter {
  width: 100%;
  padding: 6px 10px;
  background: var(--bg-secondary, #0b1424);
  border: 1px solid var(--border-color, #1a2a3a);
  border-radius: 6px;
  color: var(--text-primary, #d6e4f0);
  font-size: 12px;
  outline: none;
  cursor: pointer;
}
.plugin-market-installed-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary, #8ba3b8);
  cursor: pointer;
}
.plugin-market-installed-label input[type="checkbox"] {
  width: 14px;
  height: 14px;
  cursor: pointer;
  accent-color: var(--accent, var(--color-accent));
}
.plugin-market-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-top: 12px;
}
.plugin-market-pageinfo {
  font-size: 12px;
  color: var(--text-secondary, #8ba3b8);
}
.plugin-market-cats {
  margin-left: 12px;
}
.plugin-market-item .plugin-item-name {
  white-space: normal;
  word-break: break-word;
}
.plugin-btn {
  padding: 4px 10px;
  border-radius: 4px;
  border: 1px solid var(--border-color, #1a2a3a);
  background: none;
  color: var(--text-primary, #d6e4f0);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s;
}
.plugin-btn:hover:not(:disabled) {
  background: color-mix(in srgb, var(--color-accent) 10%, transparent);
  border-color: var(--accent, var(--color-accent));
}
.plugin-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.plugin-btn-primary {
  border-color: var(--accent, var(--color-accent));
  color: var(--accent, var(--color-accent));
  flex-shrink: 0;
}
.plugin-btn-danger {
  color: var(--color-error, #ff3c48);
  border-color: rgba(255, 60, 72, 0.3);
}
.plugin-btn-danger:hover:not(:disabled) {
  background: rgba(255, 60, 72, 0.1);
}
/* 移动端：无 hover，用“能力”按钮点击展开内联面板，隐藏 fixed 悬浮框 */
@media (max-width: 768px) {
  .plugin-cap-btn {
    display: inline-block;
  }
}
</style>
