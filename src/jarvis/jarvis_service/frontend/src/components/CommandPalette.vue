<template>
  <transition name="cmd-fade">
    <div v-if="visible" class="cmd-overlay" @click.self="close" @keydown.stop>
      <div class="cmd-panel" role="dialog" aria-label="命令面板">
        <div class="cmd-search">
          <span class="cmd-search-ico">⌘</span>
          <input
            ref="inputEl"
            class="cmd-input"
            v-model="query"
            type="text"
            :placeholder="placeholder"
            autocomplete="off"
            spellcheck="false"
            @keydown="onInputKeydown"
            @blur="onInputBlur"
          />
          <span class="cmd-esc-hint">Esc</span>
        </div>

        <div class="cmd-list">
          <template v-if="groups.length > 0">
            <div v-for="g in groups" :key="g.group" class="cmd-group">
              <div class="cmd-group-title">{{ g.group }}</div>
              <button
                v-for="entry in g.actions"
                :key="entry.action.id"
                class="cmd-item"
                :class="{ 'is-active': entry.flatIndex === activeIndex, 'is-disabled': entry.disabled, 'agent-running': entry.action.statusClass === 'running', 'agent-stopped': entry.action.statusClass === 'stopped' }"
                :disabled="entry.disabled"
                :ref="el => setItemRef(el, entry.flatIndex)"
                @click="run(entry.action)"
                @mousemove="onItemHover(entry.flatIndex)"
              >
                <span class="cmd-item-ico" v-html="entry.action.icon"></span>
                <span class="cmd-item-label">
                  <span class="cmd-item-title">{{ entry.action.label }}<span v-if="entry.action.en" class="cmd-item-en">{{ entry.action.en }}</span></span>
                  <span v-if="entry.action.shortcut && entry.action.condition" class="cmd-item-meta">{{ entry.action.condition }}</span>
                  <span v-else-if="Array.isArray(entry.action.meta)" class="cmd-item-meta"><template v-for="(m, i) in entry.action.meta" :key="i"><span v-if="m.icon" class="cmd-meta-icon" v-html="m.icon"></span>{{ m.text }}<span v-if="i < entry.action.meta.length - 1" class="cmd-meta-sep">　</span></template></span>
                  <span v-else-if="entry.action.meta" class="cmd-item-meta">{{ entry.action.meta }}</span>
                </span>
                <span v-if="entry.action.shortcut" class="cmd-item-shortcut">{{ entry.action.shortcut }}</span>
              </button>
            </div>
          </template>
          <div v-else class="cmd-empty">{{ emptyText }}</div>
        </div>

        <div class="cmd-footer">
          <span><b>↑↓</b> 选择</span>
          <span><b>Enter</b> {{ isAgentMode ? '打开' : isFileMode ? '打开文件' : '执行' }}</span>
          <span v-if="isFileMode"><b>⌫</b> 返回命令</span>
          <span v-else-if="!isAgentMode"><b>a&gt;</b> 切换 Agent　<b>f&gt;</b> 搜索文件</span>
          <span v-else><b>⌫</b> 返回命令 <b>Tab</b> 新区域打开</span>
          <span><b>Esc</b> 关闭</span>
        </div>
      </div>
    </div>
  </transition>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { filterActions, groupActions } from '../actions/registry.js'

const props = defineProps({
  visible: { type: Boolean, default: false },
  actions: { type: Array, default: () => [] },
  ctx: { type: Object, default: () => ({}) },
  title: { type: String, default: '搜索命令…' },
  // 打开时的预输入内容（如 'a>' 直接进入 Agent 列表）
  initialQuery: { type: String, default: '' },
  // Agent 模式过滤：'all' 显示全部；'unopened' 仅显示未打开的 Agent（「+」新建标签页时使用）
  agentFilter: { type: String, default: 'all' },
})

const emit = defineEmits(['update:visible', 'run', 'close'])

const query = ref('')
const activeIndex = ref(0)
const inputEl = ref(null)
const itemRefs = new Map()

// ===== 最近使用：记录执行过的命令 id（最多 5 个，最近在前），持久化到 localStorage =====
const RECENT_STORAGE_KEY = 'jarvis_cmd_palette_recent'
const RECENT_LIMIT = 5

function loadRecentIds() {
  try {
    const raw = localStorage.getItem(RECENT_STORAGE_KEY)
    const parsed = JSON.parse(raw || '[]')
    return Array.isArray(parsed) ? parsed.filter(id => typeof id === 'string').slice(0, RECENT_LIMIT) : []
  } catch (err) {
    return []
  }
}

const recentIds = ref(loadRecentIds())

function recordRecent(actionId) {
  if (!actionId) return
  const next = [actionId, ...recentIds.value.filter(id => id !== actionId)].slice(0, RECENT_LIMIT)
  recentIds.value = next
  try {
    localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next))
  } catch (err) {
    /* 忽略写入失败（如隐私模式） */
  }
}

function isDisabled(action) {
  if (typeof action.enabled === 'function') return !action.enabled(props.ctx || {})
  // Agent 切换条目直接携带布尔 disabled，避免与上面的 enabled 回调判断冲突
  return action?.disabled === true
}

// ===== Agent 切换模式：输入 a> 或 A> 时，列表改为展示 Agent =====
const AGENT_PREFIX = /^\s*a>\s*/i
const isAgentMode = computed(() => AGENT_PREFIX.test(query.value))
const agentQuery = computed(() => query.value.replace(AGENT_PREFIX, ''))

// ===== 文件搜索模式：输入 f> 或 F> 时，列表改为展示「当前 Agent 工作区」的文件 =====
// 搜索由 App.vue 调后端接口完成（结果经 ctx.fileSearchResults 回传），这里只负责前缀识别与渲染。
const FILE_PREFIX = /^\s*f>\s*/i
const isFileMode = computed(() => FILE_PREFIX.test(query.value))
const fileQuery = computed(() => query.value.replace(FILE_PREFIX, ''))

const placeholder = computed(() => {
  if (isAgentMode.value) return '搜索 Agent…'
  if (isFileMode.value) return '搜索文件…'
  return props.title
})

const emptyText = computed(() => {
  if (isAgentMode.value) return '无匹配 Agent'
  if (isFileMode.value) {
    if (props.ctx?.fileSearchLoading) return '搜索中…'
    if (props.ctx?.fileSearchError) return props.ctx.fileSearchError
    if (!fileQuery.value.trim()) return '输入文件名以搜索当前 Agent 工作区'
    return '无匹配文件'
  }
  return '无匹配命令'
})

// Agent 图标：仅按类型区分（code_agent / 普通 agent），与大厅/树节点约定一致，
// 均为 16x16 stroke 线性 SVG（currentColor 继承颜色）。
// 运行状态用颜色区分（见 agentEntries 的 statusClass 与 .cmd-item-ico 的颜色样式）。
// Agent 元信息图标（命令面板 meta 标签）：16x16 stroke 线性 SVG（currentColor 继承颜色）
const COMMAND_META_ICONS = {
  monitor: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="2.5" width="12" height="8.5" rx="1.5"/><path d="M6 13.5h4M8 11v2.5"/></svg>',
  proxy: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="4" cy="4" r="1.8"/><circle cx="12" cy="4" r="1.8"/><circle cx="8" cy="12" r="1.8"/><path d="M5.5 5 7 10.5M10.5 5 9 10.5M5.5 4h5"/></svg>',
  brain: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 2.5a2 2 0 0 0-2 2v.5a2 2 0 0 0-2 2 2 2 0 0 0-1 1.7 2 2 0 0 0 1 1.7 2 2 0 0 0 2 2v.6a2 2 0 0 0 4 0v-.6a2 2 0 0 0 2-2 2 2 0 0 0 1-1.7 2 2 0 0 0-1-1.7 2 2 0 0 0-2-2V4.5a2 2 0 0 0-2-2z"/><path d="M8 2.5v11"/></svg>',
  bolt: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 1.5 3 9h4l-1 5.5 6-7.5H8z"/></svg>',
  leaf: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 13C3 6 7 2.5 13 2.5c.5 5-2 9.5-8 10.5z"/><path d="M3 13c2-3 5-5.5 8-7"/></svg>',
  folder: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.5 4.5v7a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1H8.2L6.7 4.5H2.5a1 1 0 0 0-1 1z"/></svg>',
  file: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 2.5h7l3 3v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M10 2.5v3h3"/></svg>',
}
const AGENT_ICON_SVG = {
  code: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5.5 4.5 2.5 8l3 3.5M10.5 4.5l3 3.5-3 3.5"/><path d="M9.5 3.5l-3 9"/></svg>',
  agent: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="10" height="7" rx="2"/><circle cx="5.5" cy="8.5" r="0.7" fill="currentColor" stroke="none"/><circle cx="10.5" cy="8.5" r="0.7" fill="currentColor" stroke="none"/><path d="M6 3.5 8 5l2-1.5"/><path d="M5 12v1.5M11 12v1.5"/><path d="M3 10H1.5M14.5 10H13"/></svg>'
}
function agentTypeIcon(agent) {
  return agent?.agent_type === 'code_agent' ? AGENT_ICON_SVG.code : AGENT_ICON_SVG.agent
}

// 将 Agent 列表转换为动作对象，复用命令面板的渲染与键盘导航
const agentEntries = computed(() => {
  const ctx = props.ctx || {}
  const list = Array.isArray(ctx.agentList) ? ctx.agentList : []
  const opened = ctx.openedAgentIds instanceof Set ? ctx.openedAgentIds : new Set()
  const q = agentQuery.value.trim().toLowerCase()
  const isOpened = agent => opened.has(agent?.agent_id)
  // 运行中：agent.status 非 stopped（与大厅/状态图标判断保持一致）
  const isRunning = agent => !!agent && agent.status !== 'stopped'
  return list
    .filter(agent => {
      if (props.agentFilter === 'unopened' && isOpened(agent)) return false
      if (!q) return true
      const nodeLabel = typeof ctx.getAgentNodeLabel === 'function' ? ctx.getAgentNodeLabel(agent) : ''
      const haystack = [agent?.name, agent?.agent_id, nodeLabel].filter(Boolean).join(' ').toLowerCase()
      return haystack.includes(q)
    })
    // 运行中的 Agent 排在前面；其次面板已打开的排在前面；其余保持原顺序
    .sort((a, b) => {
      const runningDiff = (isRunning(b) ? 1 : 0) - (isRunning(a) ? 1 : 0)
      if (runningDiff !== 0) return runningDiff
      return (isOpened(b) ? 1 : 0) - (isOpened(a) ? 1 : 0)
    })
    .map(agent => {
      const nodeLabel = typeof ctx.getAgentNodeLabel === 'function' ? ctx.getAgentNodeLabel(agent) : ''
      const metaParts = []
      if (nodeLabel) metaParts.push({ icon: COMMAND_META_ICONS.monitor, text: nodeLabel })
      if (agent?.proxy_node) metaParts.push({ icon: COMMAND_META_ICONS.proxy, text: `代理 ${agent.proxy_node}` })
      if (agent?.llm_group) metaParts.push({ icon: COMMAND_META_ICONS.brain, text: agent.llm_group })
      if (agent?.quick_mode) metaParts.push({ icon: COMMAND_META_ICONS.bolt, text: '极速' })
      if (agent?.worktree) metaParts.push({ icon: COMMAND_META_ICONS.leaf, text: 'worktree' })
      if (agent?.working_dir) metaParts.push({ icon: COMMAND_META_ICONS.folder, text: agent.working_dir })
      return {
        id: `agent-switch:${agent.agent_id}`,
        label: agent?.name || agent?.agent_id,
        en: agent?.agent_id,
        group: '切换 Agent',
        icon: agentTypeIcon(agent),
        // 运行状态：用于图标颜色区分（运行中暗绿 / 非运行暗红），与排序的 isRunning 一致
        statusClass: isRunning(agent) ? 'running' : 'stopped',
        keywords: [nodeLabel],
        meta: metaParts.length ? metaParts : undefined,
        // 所有 Agent 都可选：可见的切过去（激活），不可见的在当前区域创建 Panel 并打开。
        // 因此不置灰——即使选中「当前 Agent 自身」也有意义（把焦点切回它的会话）。
        disabled: false,
        isAgentEntry: true,
        // 优先走 ctx.onAgentPick（「+」新建标签页时把 Agent 放入目标 tab）；
        // 否则走默认 switchToAgent（openMode 由 Enter/Tab 决定）
        run: (c, openMode) => c.onAgentPick
          ? c.onAgentPick(agent)
          : c.switchToAgent && c.switchToAgent(agent, openMode),
      }
    })
})

// 文件条目：由 App.vue 调后端模糊搜索的结果（ctx.fileSearchResults）映射而来，
// 复用命令面板的渲染与键盘导航。结果只含文件，不含规则/自定义命令。
const fileEntries = computed(() => {
  const ctx = props.ctx || {}
  const list = Array.isArray(ctx.fileSearchResults) ? ctx.fileSearchResults : []
  return list.map(item => {
    const filePath = item?.file_path || ''
    const name = item?.name || filePath.split('/').pop() || filePath
    return {
      id: `file-open:${filePath}`,
      label: name,
      group: '文件',
      icon: COMMAND_META_ICONS.file,
      keywords: [filePath],
      meta: filePath,
      isFileEntry: true,
      run: c => c.openFileResult && c.openFileResult(item),
    }
  })
})

// 「最近使用」条目：把记录的命令 id 映射为动作对象；仅在无搜索词、非 Agent 模式下展示
const recentActions = computed(() => {
  if (isAgentMode.value || isFileMode.value || query.value.trim()) return []
  const byId = new Map((props.actions || []).map(a => [a.id, a]))
  return recentIds.value.map(id => byId.get(id)).filter(Boolean)
})

// 过滤 + 扁平化（用连续索引做键盘导航，与分组展示解耦）
const flatEntries = computed(() => {
  let flatIndex = 0
  const matched = isAgentMode.value
    ? agentEntries.value
    : isFileMode.value
      ? fileEntries.value
      : filterActions(props.actions, query.value)
  // 最近使用条目置顶（group 标记为「最近使用」，由 groupActions 聚合成最顶部分组），并从常规列表中剔除避免重复
  const recentIdSet = new Set(recentActions.value.map(a => a.id))
  const recentEntries = recentActions.value.map(action => ({
    action: { ...action, group: '最近使用' },
    disabled: isDisabled(action),
    flatIndex: flatIndex++,
  }))
  const restEntries = matched
    .filter(action => !recentIdSet.has(action.id))
    .map(action => ({
      action,
      disabled: isDisabled(action),
      flatIndex: flatIndex++,
    }))
  return isAgentMode.value || isFileMode.value ? restEntries : [...recentEntries, ...restEntries]
})

const entryById = computed(() => new Map(flatEntries.value.map(e => [e.action.id, e])))

// 按分组组织，元素引用扁平条目（保留 flatIndex）
const groups = computed(() =>
  groupActions(flatEntries.value.map(e => e.action)).map(g => ({
    group: g.group,
    actions: g.actions.map(a => entryById.value.get(a.id)).filter(Boolean),
  }))
)

function setItemRef(el, index) {
  if (el) itemRefs.set(index, el)
  else itemRefs.delete(index)
}

function move(delta) {
  const total = flatEntries.value.length
  if (total === 0) return
  let next = activeIndex.value
  for (let i = 0; i < total; i++) {
    next = (next + delta + total) % total
    if (!flatEntries.value[next]?.disabled) break
  }
  activeIndex.value = next
  scrollActiveIntoView()
}

function scrollActiveIntoView() {
  nextTick(() => {
    const el = itemRefs.get(activeIndex.value)
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest' })
    }
  })
}

function onItemHover(index) {
  activeIndex.value = index
}

function run(action, openMode = 'current') {
  if (!action || isDisabled(action)) return
  // Agent / 文件条目不是命令，不记入「最近使用」
  if (!action.isAgentEntry && !action.isFileEntry) recordRecent(action.id)
  emit('run', action, openMode)
}

function close() {
  emit('update:visible', false)
  emit('close')
}

// 全局 Escape：无论焦点在输入框还是面板其它位置，一次 Esc 即关闭。
// 使用 window 捕获阶段，确保先于其它 keydown 处理，且不受 overlay @keydown.stop 影响。
function handleGlobalEscape(event) {
  if (!props.visible) return
  if (event.key === 'Escape' || event.code === 'Escape' || event.keyCode === 27) {
    event.preventDefault()
    event.stopPropagation()
    close()
  }
}

onMounted(() => window.addEventListener('keydown', handleGlobalEscape, true))
onBeforeUnmount(() => window.removeEventListener('keydown', handleGlobalEscape, true))

// 输入框失焦：某些输入法/浏览器在输入框聚焦时按 Esc 不会派发 keydown，
// 只触发 blur（用户表现为“第一次 Esc 焦点消失”）。因此在焦点真正离开面板时关闭，
// 确保一次 Esc 即关闭。延迟到事件循环末检查，避免点击面板内选项时误关。
function onInputBlur() {
  setTimeout(() => {
    if (!props.visible) return
    const overlay = document.querySelector('.cmd-overlay')
    const active = document.activeElement
    if (overlay && active && overlay.contains(active)) return
    close()
  }, 0)
}

function onInputKeydown(event) {
  // 带 Ctrl/Alt/Meta 修饰键时交由全局快捷键处理，不做列表导航
  if (event.ctrlKey || event.altKey || event.metaKey) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    move(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    move(-1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const entry = flatEntries.value[activeIndex.value]
    if (entry && !entry.disabled) run(entry.action, 'current')
  } else if (event.key === 'Tab') {
    // Agent 模式：Tab 在「新的区域」中打开（openMode='new'，显式分屏入口）；
    // 其他模式保持浏览器默认焦点行为（不拦截）。
    if (isAgentMode.value) {
      event.preventDefault()
      event.stopPropagation()
      const entry = flatEntries.value[activeIndex.value]
      if (entry && !entry.disabled) run(entry.action, 'new')
    }
  } else if (event.key === 'Escape') {
    event.preventDefault()
    close()
  }
}

watch(
  () => props.visible,
  visible => {
    if (visible) {
      query.value = props.initialQuery || ''
      activeIndex.value = 0
      itemRefs.clear()
      nextTick(() => inputEl.value?.focus())
    } else {
      itemRefs.clear()
    }
  },
  { immediate: true }
)

watch(query, () => {
  activeIndex.value = 0
  // 文件模式：输入即搜（由 App.vue 调后端模糊搜索）；离开文件模式时清理结果
  if (isFileMode.value) {
    if (typeof props.ctx?.searchWorkspaceFiles === 'function') {
      props.ctx.searchWorkspaceFiles(fileQuery.value)
    }
  } else if (typeof props.ctx?.clearWorkspaceFileSearch === 'function') {
    props.ctx.clearWorkspaceFileSearch()
  }
})

defineExpose({ focus: () => inputEl.value?.focus() })
</script>

<style scoped>
.cmd-overlay {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding-top: 12vh;
  background: rgba(4, 8, 16, 0.55);
  backdrop-filter: blur(2px);
}

.cmd-panel {
  width: min(560px, 92vw);
  max-height: 62vh;
  display: flex;
  flex-direction: column;
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius, 10px);
  box-shadow: var(--tile-shadow, 0 8px 30px rgba(0, 120, 190, 0.25));
  overflow: hidden;
}

.cmd-search {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--color-border-subtle);
}

.cmd-search-ico {
  color: var(--color-accent);
  font-size: 14px;
  opacity: 0.85;
}

.cmd-input {
  flex: 1;
  min-width: 0;
  background: transparent;
  border: none;
  outline: none;
  color: var(--color-text-primary);
  font-size: 14px;
  font-family: inherit;
}

.cmd-input::placeholder {
  color: var(--color-text-secondary);
}

.cmd-esc-hint {
  font-size: 10px;
  color: var(--color-text-secondary);
  border: 1px solid var(--color-border-subtle);
  border-radius: 4px;
  padding: 1px 5px;
  opacity: 0.8;
}

.cmd-list {
  flex: 1;
  overflow-y: auto;
  padding: 6px;
}

.cmd-group-title {
  padding: 6px 8px 2px;
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--color-text-secondary);
  opacity: 0.75;
}

.cmd-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  background: transparent;
  border: none;
  border-radius: var(--tile-radius-sm, 6px);
  color: var(--color-text-primary);
  font-size: 13px;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.cmd-item.is-active {
  background: var(--color-bg-hover);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--color-accent) 35%, transparent);
}

.cmd-item.is-disabled {
  color: var(--color-text-secondary);
  opacity: 0.45;
  cursor: not-allowed;
}

.cmd-item-ico {
  width: 18px;
  text-align: center;
  font-size: 14px;
  flex: none;
}

/* Agent 运行状态的整体颜色区分：运行中亮绿、非运行亮红（作用于整个列表项文字，
   含标题与 meta/en 副文本，避免被 .cmd-item-meta/.cmd-item-en 的次级颜色覆盖） */
.cmd-item.agent-running,
.cmd-item.agent-running .cmd-item-meta,
.cmd-item.agent-running .cmd-item-en {
  color: #4ade80;
}

.cmd-item.agent-stopped,
.cmd-item.agent-stopped .cmd-item-meta,
.cmd-item.agent-stopped .cmd-item-en {
  color: #f87171;
}

.cmd-item-label {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.cmd-item-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cmd-item-meta {
  font-size: 11px;
  color: var(--color-text-secondary);
  opacity: 0.8;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cmd-item-en {
  margin-left: 8px;
  font-size: 11px;
  color: var(--color-text-secondary);
  opacity: 0.7;
}

.cmd-item-shortcut {
  font-size: 10px;
  color: var(--color-text-secondary);
  border: 1px solid var(--color-border-subtle);
  border-radius: 4px;
  padding: 1px 5px;
  flex: none;
}

.cmd-empty {
  padding: 24px 12px;
  text-align: center;
  color: var(--color-text-secondary);
  font-size: 13px;
}

.cmd-footer {
  display: flex;
  gap: 14px;
  padding: 7px 12px;
  border-top: 1px solid var(--color-border-subtle);
  font-size: 11px;
  color: var(--color-text-secondary);
}

.cmd-footer b {
  color: var(--color-text-primary);
  font-weight: 600;
}

.cmd-fade-enter-active,
.cmd-fade-leave-active {
  transition: opacity 0.14s ease;
}

.cmd-fade-enter-from,
.cmd-fade-leave-to {
  opacity: 0;
}
</style>
