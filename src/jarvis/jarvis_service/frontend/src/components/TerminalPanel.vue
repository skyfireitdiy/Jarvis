<template>
  <aside
    v-show="visible"
    class="terminal-panel"
    :class="{ 'terminal-panel-dragging': interaction.active, 'terminal-panel-active': active, 'terminal-panel-embedded': embedded }"
    :style="panelStyle"
    @mousedown="$emit('focus', 'terminal')"
  >
    <div class="terminal-panel-header" @mousedown="!embedded && $emit('startMove', $event)">
      <!-- 终端标签栏与标题栏合一：标签在左，节点选择与新建恒靠右。
           分屏模式（pinnedTerminalId 有值）下不显示标签栏：该 pane 只承载一个终端，
           标签切换由 pane 头部的分割/关闭操作代替。 -->
      <div
        v-if="sessions.length > 0 && !pinned"
        ref="tabsEl"
        class="terminal-tabs"
        @wheel="onTabsWheel"
      >
        <div
          v-for="session in sessions"
          :key="session.terminal_id"
          class="terminal-tab"
          :data-tab-key="session.terminal_id"
          :class="{ active: activeId === session.terminal_id, 'terminal-tab-readonly': session.access === 'read' }"
          :draggable="embedded ? 'true' : 'false'"
          @dragstart.stop="onTabDragStart($event, session.terminal_id)"
          @dragend.stop="$emit('tabDragEnd')"
          @click="$emit('switch', session.terminal_id)"
          @contextmenu.prevent.stop="$emit('tabContextMenu', session.terminal_id, $event)"
        >
          <span class="terminal-tab-title">{{ session.title || session.interpreter }}</span>
          <span v-if="session.access === 'read'" class="terminal-tab-badge" title="只读">👁</span>
          <span v-else-if="session.access === 'interact'" class="terminal-tab-badge" title="可交互">⌨</span>
          <button v-if="session.access === 'owner'" class="terminal-tab-share" tabindex="-1" title="分享终端" @mousedown.prevent @click.stop="$emit('shareTerminal', session.terminal_id)">🔗</button>
          <button v-if="session.access === 'owner'" class="terminal-tab-close" tabindex="-1" @mousedown.prevent @click.stop="$emit('closeTerminal', session.terminal_id)">✕</button>
        </div>
      </div>
      <div class="terminal-panel-actions">
        <select
          v-if="nodeOptions.length > 0"
          :value="selectedNodeId"
          class="terminal-node-select"
          @mousedown.stop
          @click.stop
          @change="$emit('update:selectedNodeId', $event.target.value)"
        >
          <option v-for="node in nodeOptions" :key="node.node_id" :value="node.node_id">
            {{ formatNodeLabel(node) }}
          </option>
        </select>
        <button class="terminal-create-btn" tabindex="-1" @mousedown.prevent @click="$emit('syncTerminals')" :disabled="!socket" title="同步：恢复所有有权限的终端">🔄</button>
        <button class="terminal-create-btn" tabindex="-1" @mousedown.prevent @click="$emit('createTerminal')" :disabled="!socket" title="新建终端">➕</button>
        <!-- 分屏模式：关闭语义由 pane 头部提供（关闭该 pane），这里不再显示「关闭面板」，
             避免把整个工作区的终端视图切走。 -->
        <button v-if="!pinned" class="terminal-create-btn" tabindex="-1" @mousedown.prevent @click="$emit('close')" title="关闭面板">✕</button>
      </div>
    </div>

    <!-- 终端内容区域 -->
    <div class="terminal-content">
      <!-- 一个终端都没有：无论是否嵌入 pane，都显示「暂无终端」。
           必须放在最前 —— 否则嵌入 pane 会落到下面的「正在创建终端…」分支，
           在用户根本没发起创建时误导成「正在创建」。 -->
      <div v-if="sessions.length === 0" class="terminal-empty">
        暂无终端，点击 + 创建
      </div>
      <!-- 嵌入 pane：本 pane 的终端还没就绪（刚分割 / 正在创建 / 已断开）时只显示提示，
           绝不回退渲染「全局激活终端」的 host —— 多个 terminal pane 同时渲染同一个终端的
           host 会互相覆盖 hostEl，触发 xterm 反复 dispose/重建，整页无响应。
           该分支必须放在标签页分支之前：sessions 非空但本 pane 未绑定时，不能落到下面的标签页分支。 -->
      <div v-else-if="embedded && !ownSession" class="terminal-empty">
        {{ pinnedTerminalId ? '终端已断开，请重新创建' : '正在创建终端…' }}
      </div>
      <!-- 分屏模式：pinned 为 true 时本 pane 只承载自己绑定的那一个终端。 -->
      <div v-else-if="pinned && !pinnedSession" class="terminal-empty">
        {{ pinnedTerminalId ? '终端已断开，请重新创建' : '正在创建终端…' }}
      </div>
      <div
        v-else-if="pinnedSession"
        :key="pinnedSession.terminal_id"
        class="terminal-host-wrapper"
      >
        <div :ref="el => $emit('setHostRef', pinnedSession.terminal_id, el)" class="terminal-host"></div>
      </div>
      <!-- 标签页模式（单面板）：只渲染激活终端的 host：非激活终端若也挂载 host，其 wrapper 尺寸为 0，
           会落入 initIndependentTerminal 的「零尺寸推迟创建」轮询，刷新恢复多个终端时
           反复创建/销毁 xterm 并触发尺寸抖动，是页面卡死的主要来源。
           切回某终端时 host 重新挂载，由 setHostRef 按需初始化（会话状态保存在 terminalSessions）。 -->
      <div
        v-else-if="activeSession"
        :key="activeSession.terminal_id"
        class="terminal-host-wrapper"
      >
        <div :ref="el => $emit('setHostRef', activeSession.terminal_id, el)" class="terminal-host"></div>
      </div>
    </div>
    <div
      v-for="direction in resizeDirections"
      :key="direction"
      :class="['terminal-resize-handle', `terminal-resize-${direction}`]"
      @mousedown="$emit('startResize', $event, direction)"
    ></div>
  </aside>
</template>

<script setup>
import { computed, defineProps, defineEmits, ref, watch, nextTick, onBeforeUnmount } from 'vue'

const props = defineProps({
  visible: Boolean,
  active: Boolean,
  embedded: Boolean,
  interaction: Object,
  panelStyle: Object,
  nodeOptions: Array,
  selectedNodeId: String,
  socket: [Object, null],
  sessions: Array,
  activeId: String,
  // 分屏模式：绑定到某个具体终端（terminal pane 的 leaf.terminalId）。
  // 有值时本组件只渲染该终端的 host，不显示标签栏；为空/null 时保持原有标签页行为（单面板零回归）。
  pinnedTerminalId: { type: String, default: null },
  // 是否为「分屏终端 pane」：true 时本组件只以 pinned 语义渲染（绝不回退标签页模式），
  // 即使 pinnedTerminalId 暂时为空也显示「正在创建终端…」，避免多个未绑定 pane 争抢同一 hostEl。
  pinned: { type: Boolean, default: false },
  resizeDirections: Array,
  formatNodeLabel: Function
})

const emit = defineEmits([
  'focus',
  'startMove',
  'update:selectedNodeId',
  'createTerminal',
  'syncTerminals',
  'close',
  'switch',
  'closeTerminal',
  'shareTerminal',
  'setHostRef',
  'startResize',
  'tabDragStart',
  'tabDragEnd',
  'tabContextMenu'
])
// 只渲染激活终端的 host。
// ⚠️ 嵌入 pane（embedded）时禁止回退到「第一个会话」：多个 terminal pane 各自有激活终端，
// 若某个 pane 的 activeId 未命中就回退到 list[0]，两个 pane 会渲染同一个终端的 host，
// 互相覆盖 hostEl → 反复 dispose/重建 xterm → 整页无响应（「点上下分页面卡死」）。
// 嵌入模式下未命中即视为「本 pane 暂无终端」，显示空态/等待提示。
const activeSession = computed(() => {
  const list = props.sessions || []
  if (list.length === 0) return null
  const hit = list.find(s => s.terminal_id === props.activeId)
  if (hit) return hit
  return props.embedded ? null : list[0]
})
// 分屏模式绑定的终端会话：pinnedTerminalId 命中才返回，未命中返回 null
// （模板据此显示「终端已断开」提示，而不是错误地渲染其它终端）。
const pinnedSession = computed(() => {
  if (!props.pinnedTerminalId) return null
  return (props.sessions || []).find(s => s.terminal_id === props.pinnedTerminalId) || null
})
// 「本 pane 自己的激活终端」：只认 activeId 命中的会话，不回退到 list[0]。
// 嵌入 pane 的终端内容区据此判断是否有可渲染的 host（见模板注释）。
const ownSession = computed(() => {
  if (!props.activeId) return null
  return (props.sessions || []).find(s => s.terminal_id === props.activeId) || null
})
// 分屏模式下「已绑定终端但会话不存在」（进程已死 / 刷新后未恢复 / 绑定 id 已失效）。
// 宿主（App）据此决定是否自动补建终端，避免 pane 永久停在「终端已断开」。
const pinnedMissing = computed(() => !!props.pinnedTerminalId && !pinnedSession.value)

// ===== 标签拖动（把终端标签拖到其它 terminal pane，或拖出成新 pane）=====
// 仅在嵌入 pane（embedded）时允许拖动：独立浮窗只有一个标签栏，拖动无意义。
// 落点判定与 session / file 标签一致，由 App 侧统一处理（同类并入 / 空 pane 转入 / 否则拆新 pane）。
const TERMINAL_TAB_DRAG_MIME = 'application/x-jarvis-workspace-terminal-tab'
function onTabDragStart(event, terminalId) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  try {
    event.dataTransfer.setData(TERMINAL_TAB_DRAG_MIME, terminalId)
    event.dataTransfer.setData('text/plain', terminalId)
  } catch (e) { /* 忽略：dataTransfer 受限时仍可通过 App 状态传递 */ }
  emit('tabDragStart', terminalId)
}

// ===== 标签栏横向滚动（与 session / file 标签栏一致的 VS Code 式体验）=====
// 1) 鼠标滚轮 → 横向滚动（普通纵向滚轮也映射为横向）；
// 2) 激活标签变化 / 标签增删时，把激活标签滚入可视区，避免新标签藏在视野外。
const tabsEl = ref(null)
let scrollIntoViewTimer = null
function onTabsWheel(event) {
  const el = tabsEl.value
  if (!el) return
  const maxScroll = el.scrollWidth - el.clientWidth
  if (maxScroll <= 0) return // 未溢出：不拦截，交给外层
  const delta = Math.abs(event.deltaY) > Math.abs(event.deltaX) ? event.deltaY : event.deltaX
  if (!delta) return
  const next = Math.max(0, Math.min(maxScroll, el.scrollLeft + delta))
  if (next === el.scrollLeft) return // 已到边界：不拦截
  event.preventDefault()
  el.scrollLeft = next
}
function scrollActiveTabIntoView() {
  const el = tabsEl.value
  if (!el || !props.activeId) return
  const target = el.querySelector(`[data-tab-key="${CSS.escape(String(props.activeId))}"]`)
  if (!target) return
  const elRect = el.getBoundingClientRect()
  const tabRect = target.getBoundingClientRect()
  if (tabRect.left < elRect.left) {
    el.scrollLeft -= elRect.left - tabRect.left + 8
  } else if (tabRect.right > elRect.right) {
    el.scrollLeft += tabRect.right - elRect.right + 8
  }
}
watch(
  [() => props.activeId, () => (props.sessions || []).length],
  () => {
    // 延迟到 DOM 提交后再量尺寸；连续变化时合并为一次
    if (scrollIntoViewTimer) clearTimeout(scrollIntoViewTimer)
    scrollIntoViewTimer = setTimeout(() => {
      scrollIntoViewTimer = null
      nextTick(scrollActiveTabIntoView)
    }, 0)
  },
  { flush: 'post' }
)
onBeforeUnmount(() => {
  if (scrollIntoViewTimer) clearTimeout(scrollIntoViewTimer)
})
defineExpose({ pinnedMissing })
</script>

<style scoped>
.terminal-panel {
  position: fixed;
  background: var(--color-bg-modal);
  border: 1px solid var(--color-border-subtle);
  border-radius: 14px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55), 0 0 0 1px color-mix(in srgb, var(--color-accent) 6%, transparent),
    inset 0 1px 0 rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.terminal-panel-active {
  border-color: var(--color-accent);
  box-shadow: 0 0 0 1px var(--color-accent), 0 0 12px color-mix(in srgb, var(--color-accent) 15%, transparent);
}

.terminal-panel-dragging {
  user-select: none;
}

.terminal-panel-embedded {
  position: relative !important;
  width: 100% !important;
  height: 100% !important;
  top: auto !important;
  left: auto !important;
  border-radius: 4px;
}

.terminal-panel-header {
  display: flex;
  justify-content: flex-start;
  align-items: center;
  gap: 6px;
  padding: 2px 6px;
  background:
    linear-gradient(160deg, color-mix(in srgb, var(--color-accent) 10%, transparent) 0%, transparent 46%),
    var(--color-bg-tertiary);
  border-bottom: 1px solid var(--color-border-subtle);
  border-left: 2px solid var(--color-accent);
  border-radius: var(--tile-radius-xs) var(--tile-radius-xs) 0 0;
  cursor: move;
  min-height: 24px;
}

.terminal-node-select {
  height: 24px;
  min-width: 140px;
  max-width: 220px;
  padding: 0 24px 0 8px;
  border: none;
  border-radius: var(--tile-radius-xs);
  background: var(--color-bg-tertiary);
  color: var(--color-text-primary);
  font-size: 12px;
  outline: none;
  transition: border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease;
}

.terminal-node-select:hover {
  background: var(--color-bg-hover);
  border-color: var(--color-accent);
}

.terminal-node-select:focus {
  border-color: var(--color-accent);
  box-shadow: var(--tile-shadow);
  background: var(--color-bg-tertiary);
}

.terminal-node-select option {
  background: var(--color-bg-secondary);
  color: var(--color-text-primary);
}

.terminal-panel-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  margin-left: auto;
}

/* 新建终端按钮：与紧凑标题栏同高、同配色 */
.terminal-create-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius-xs);
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.2s ease, color 0.2s ease, border-color 0.2s ease;
}

.terminal-create-btn:hover:not(:disabled) {
  background: var(--color-accent-subtle);
  border-color: var(--color-accent);
  color: var(--color-accent);
}

.terminal-create-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

/* 标签栏与标题栏合一：不再单独占一行 */
.terminal-tabs {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  overflow-y: hidden;
  background: transparent;
  border-bottom: none;
  /* 标签多时横向滚动：隐藏原生滚动条（与 file / session 标签栏观感一致），靠滚轮/触控板滚动 */
  scrollbar-width: none;
}
.terminal-tabs::-webkit-scrollbar {
  display: none;
}
/* 标签不压缩：允许超出容器宽度以触发横向滚动 */
.terminal-tab {
  flex: 0 0 auto;
}

.terminal-tab {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  background: var(--color-bg-secondary);
  border: 1px solid transparent;
  border-radius: var(--tile-radius-xs);
  font-size: 12px;
  color: var(--color-text-secondary);
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.2s ease, color 0.2s ease, border-color 0.2s ease;
}

.terminal-tab:hover {
  background: var(--color-accent-subtle);
  color: var(--color-accent);
}

.terminal-tab.active {
  background: var(--color-accent-subtle);
  color: var(--color-accent);
  border-color: var(--color-accent);
  box-shadow: 0 0 12px color-mix(in srgb, var(--color-accent) 15%, transparent);
}

.terminal-tab-title {
  font-weight: 500;
}

.terminal-tab-readonly {
  opacity: 0.75;
}

.terminal-tab-badge {
  font-size: 11px;
  line-height: 1;
}

.terminal-tab-share {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border: none;
  background: var(--color-accent-subtle);
  color: var(--color-accent);
  border-radius: 3px;
  cursor: pointer;
  font-size: 11px;
  line-height: 1;
}

.terminal-tab-share:hover {
  background: var(--color-accent);
  color: var(--color-text-primary);
}

.terminal-tab-close {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border: none;
  background: var(--color-error-subtle);
  color: var(--color-error);
  border-radius: 3px;
  cursor: pointer;
}

.terminal-tab-close:hover {
  background: var(--color-error);
  color: var(--color-text-primary);
}

.terminal-content {
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  position: relative;
}

.terminal-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--color-text-secondary);
  font-size: 14px;
}

.terminal-host-wrapper {
  flex: 1;
  overflow: hidden;
  min-height: 0;
}

.terminal-host {
  width: 100%;
  height: 100%;
}

/* 终端调整大小手柄 */
.terminal-resize-handle {
  position: absolute;
  z-index: 2;
}

.terminal-resize-n,
.terminal-resize-s {
  left: 8px;
  right: 8px;
  height: 8px;
}

.terminal-resize-n {
  top: -4px;
  cursor: ns-resize;
}

.terminal-resize-s {
  bottom: -4px;
  cursor: ns-resize;
}

.terminal-resize-e,
.terminal-resize-w {
  top: 8px;
  bottom: 8px;
  width: 8px;
}

.terminal-resize-e {
  right: -4px;
  cursor: ew-resize;
}

.terminal-resize-w {
  left: -4px;
  cursor: ew-resize;
}

.terminal-resize-ne,
.terminal-resize-nw,
.terminal-resize-se,
.terminal-resize-sw {
  width: 12px;
  height: 12px;
}

.terminal-resize-ne {
  top: -6px;
  right: -6px;
  cursor: nesw-resize;
}

.terminal-resize-nw {
  top: -6px;
  left: -6px;
  cursor: nwse-resize;
}

.terminal-resize-se {
  right: -6px;
  bottom: -6px;
  cursor: nwse-resize;
}

.terminal-resize-sw {
  left: -6px;
  bottom: -6px;
  cursor: nesw-resize;
}

/* 移动端隐藏调整大小手柄 */
@media (max-width: 768px) {
  .terminal-resize-handle {
    display: none;
  }
}
</style>