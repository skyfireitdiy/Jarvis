<template>
  <!-- 工作区区域标题栏：已分割时由每个 leaf 渲染，未分割时由 App.vue 为唯一区域渲染。
       统一两处的标题/状态/分屏/关闭按钮，避免出现「未分割没有分屏入口」的割裂。 -->
  <div class="workspace-pane-leaf-header">
    <!-- session 多 tab：该 pane 承载多个 Agent 会话时渲染 tab 栏 -->
    <div v-if="node.view === 'session' && sessionTabs && sessionTabs.length > 0" class="workspace-pane-session-tabs-wrap" @mousedown.stop>
      <!-- 左溢出箭头：有标签被滚出左侧时出现 -->
      <button
        v-if="hiddenLeft"
        class="workspace-pane-session-tab-arrow"
        tabindex="-1"
        title="向左滚动标签"
        @mousedown.prevent
        @click.stop="scrollByStep(-1)"
      >‹</button>
      <div
        ref="stripRef"
        class="workspace-pane-session-tabs"
        @wheel="onWheel"
        @scroll="updateOverflow"
      >
        <div
          v-for="tab in sessionTabs"
          :key="tab.panelId"
          class="workspace-pane-session-tab"
          :class="[
            { active: tab.panelId === activeSessionPanelId },
            tab.status ? `status-${tab.status}` : '',
          ]"
          :data-tab-key="tab.panelId"
          :title="tab.label"
          draggable="true"
          @dragstart.stop="onSessionTabDragStart($event, tab.panelId)"
          @dragend.stop="onSessionTabDragEnd"
          @click.stop="$emit('activate-session-tab', node.id, tab.panelId)"
          @contextmenu.prevent.stop="$emit('session-tab-context-menu', node.id, tab.panelId, $event)"
        >
          <span class="workspace-pane-session-tab-name">{{ tab.label }}</span>
          <button
            class="workspace-pane-session-tab-close"
            tabindex="-1"
            :title="`关闭 ${tab.label}`"
            @mousedown.prevent
            @click.stop="$emit('close-session-tab', node.id, tab.panelId)"
          >✕</button>
        </div>
      </div>
      <!-- 右溢出箭头：有标签被滚出右侧时出现 -->
      <button
        v-if="hiddenRight"
        class="workspace-pane-session-tab-arrow"
        tabindex="-1"
        title="向右滚动标签"
        @mousedown.prevent
        @click.stop="scrollByStep(1)"
      >›</button>

      <button
        class="workspace-pane-session-tab-add"
        tabindex="-1"
        title="追加空标签页（从侧边栏选择 Agent 放入）"
        @mousedown.prevent
        @click.stop="$emit('add-session-tab', node.id)"
      >+</button>
    </div>
    <template v-else>
      <span class="workspace-pane-leaf-title">{{ getTitle ? getTitle(node) : (node.view === 'session' ? '会话' : '文件') }}</span>
      <span v-if="getStatus && getStatus(node)" class="workspace-pane-leaf-status">{{ getStatus(node) }}</span>
    </template>
    <div class="workspace-pane-leaf-actions">
      <button
        v-if="canMaximize"
        tabindex="-1"
        class="workspace-pane-leaf-btn"
        :title="maximized ? '还原区域' : '最大化区域'"
        @mousedown.prevent
        @click.stop="$emit('maximize', node.id)"
      >{{ maximized ? '⤡' : '⛶' }}</button>
      <button
        v-if="canCollapse"
        tabindex="-1"
        class="workspace-pane-leaf-btn"
        title="折叠此区域（内容保留，Space p c 可切换）"
        @mousedown.prevent
        @click.stop="$emit('collapse', node.id)"
      >⏷</button>
      <button v-if="canSplit" tabindex="-1" class="workspace-pane-leaf-btn" title="左右分" @mousedown.prevent @click.stop="$emit('split', node.id, 'row')">◫</button>
      <button v-if="canSplit" tabindex="-1" class="workspace-pane-leaf-btn" title="上下分" @mousedown.prevent @click.stop="$emit('split', node.id, 'column')">⬓</button>
      <button
        v-if="canClose"
        tabindex="-1"
        class="workspace-pane-leaf-btn"
        title="关闭此区域"
        @mousedown.prevent
        @click.stop="$emit('close', node.id)"
      >✕</button>
    </div>
  </div>
</template>

<script setup>
import { defineProps, defineEmits, watch, nextTick } from 'vue'
import { useTabStripScroll } from '../composables/useTabStripScroll.js'

const props = defineProps({
  node: { type: Object, required: true },
  canSplit: { type: Boolean, default: true },
  canClose: { type: Boolean, default: true },
  canMaximize: { type: Boolean, default: true },
  canCollapse: { type: Boolean, default: true },
  maximized: { type: Boolean, default: false },
  getTitle: { type: Function, default: null },
  getStatus: { type: Function, default: null },
  // session 多 tab：tab 列表 [{ panelId, label }] 与当前激活 tab
  sessionTabs: { type: Array, default: null },
  activeSessionPanelId: { type: String, default: null },
})

const emit = defineEmits(['split', 'close', 'maximize', 'collapse', 'activate-session-tab', 'close-session-tab', 'add-session-tab', 'session-tab-context-menu', 'session-tab-drag-start', 'session-tab-drag-end'])

// ===== session tab 拖动（拖出成新 pane / 并入同类 pane）=====
const SESSION_TAB_DRAG_MIME = 'application/x-jarvis-workspace-session-tab'
function onSessionTabDragStart(event, panelId) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  try {
    event.dataTransfer.setData(SESSION_TAB_DRAG_MIME, panelId)
    event.dataTransfer.setData('text/plain', panelId)
  } catch (e) { /* 忽略：dataTransfer 受限时仍可通过 App 状态传递 */ }
  emit('session-tab-drag-start', props.node.id, panelId)
}
function onSessionTabDragEnd() {
  emit('session-tab-drag-end')
}

// ===== session 标签栏横向滚动 / 溢出箭头 =====
const {
  stripRef,
  hiddenLeft,
  hiddenRight,
  onWheel,
  updateOverflow,
  scrollByStep,
  scrollActiveIntoView,
} = useTabStripScroll({ activeKey: () => props.activeSessionPanelId })

// 点击内容区（会话正文/编辑器）时，把当前激活标签滚入可视区，
// 避免激活标签藏在标签栏视野外（标签多时尤其明显）。
function scrollActiveTabIntoView() {
  if (!props.sessionTabs || props.sessionTabs.length === 0) return
  scrollActiveIntoView()
}
defineExpose({ scrollActiveTabIntoView })

// 标签集合或激活项变化后，重算溢出并把激活标签滚入可视区。
// 注意：必须比较「标签集合 + 激活标签」，不能只看标签数量。
// 标签数量不变但内容变化（如 Agent 状态刷新导致 label 更新）时不应触发滚动，
// 否则会把用户手动滚到的位置强行拉回激活标签（表现为「滚一下就自动滚回来」）。
watch(
  () => {
    const ids = (props.sessionTabs || []).map(t => t.panelId).join('\n')
    return `${props.activeSessionPanelId || ''}\u0000${ids}`
  },
  () => {
    nextTick(() => {
      updateOverflow()
      scrollActiveIntoView()
    })
  },
  { immediate: true },
)

</script>

<style scoped>
.workspace-pane-leaf-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 8px;
  min-height: 24px;
  background: var(--color-bg-primary);
  border-bottom: 1px solid var(--color-border-subtle);
  flex-shrink: 0;
}

.workspace-pane-leaf-title {
  font-size: 12px;
  color: var(--color-text-secondary);
}

.workspace-pane-leaf-status {
  margin-left: auto;
  margin-right: 8px;
  font-size: 11px;
  color: var(--color-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.workspace-pane-leaf-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.workspace-pane-leaf-btn {
  border: none;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
  padding: 2px 4px;
  border-radius: 3px;
}

.workspace-pane-leaf-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

/* session 多 tab 栏：外层容器负责箭头/下拉/加号固定，内层只负责滚动 */
.workspace-pane-session-tabs-wrap {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}

.workspace-pane-session-tabs {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
  scroll-behavior: smooth;
}

.workspace-pane-session-tabs::-webkit-scrollbar {
  display: none;
}

.workspace-pane-session-tab {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: 3px;
  font-size: 12px;
  color: var(--color-text-secondary);
  cursor: pointer;
  white-space: nowrap;
  max-width: 160px;
  flex-shrink: 0;
}

.workspace-pane-session-tab:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.workspace-pane-session-tab.active {
  background: var(--color-accent-glow);
  color: var(--color-accent);
  font-weight: 600;
  box-shadow:
    inset 0 0 0 1px var(--color-border),
    inset 0 -2px 0 var(--color-accent);
}

.workspace-pane-session-tab-name {
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 状态背景色：不打开侧边栏即可从 tab 颜色判断 Agent 状态。
   running=绿（运行中）、waiting_*=橙（等待输入/确认）、stopped=红（已退出）。
   左侧 3px 状态色条强化辨识；等待输入额外脉冲以吸引注意。 */
.workspace-pane-session-tab.status-running {
  background: rgba(63, 185, 80, 0.18);
  box-shadow: inset 3px 0 0 #36ff7c;
}

.workspace-pane-session-tab.status-waiting_multi,
.workspace-pane-session-tab.status-waiting_single,
.workspace-pane-session-tab.status-waiting_confirm {
  background: rgba(255, 133, 32, 0.22);
  box-shadow: inset 3px 0 0 #ff8520;
  animation: session-tab-waiting-pulse 1.6s ease-in-out infinite;
}

.workspace-pane-session-tab.status-stopped {
  background: rgba(255, 60, 72, 0.15);
  box-shadow: inset 3px 0 0 #ff3c48;
  opacity: 0.85;
}

/* active 态叠加状态色：保留 accent 下边框与文字高亮，状态背景仍可见 */
.workspace-pane-session-tab.active.status-running,
.workspace-pane-session-tab.active.status-waiting_multi,
.workspace-pane-session-tab.active.status-waiting_single,
.workspace-pane-session-tab.active.status-waiting_confirm,
.workspace-pane-session-tab.active.status-stopped {
  color: var(--color-accent);
  box-shadow:
    inset 0 0 0 1px var(--color-border),
    inset 0 -2px 0 var(--color-accent);
}

.workspace-pane-session-tab.active.status-running { background: rgba(63, 185, 80, 0.28); }
.workspace-pane-session-tab.active.status-waiting_multi,
.workspace-pane-session-tab.active.status-waiting_single,
.workspace-pane-session-tab.active.status-waiting_confirm { background: rgba(255, 133, 32, 0.32); }
.workspace-pane-session-tab.active.status-stopped { background: rgba(255, 60, 72, 0.22); }

@keyframes session-tab-waiting-pulse {
  0%, 100% { background-color: rgba(255, 133, 32, 0.22); }
  50% { background-color: rgba(255, 133, 32, 0.4); }
}

.workspace-pane-session-tab-close {
  border: none;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 10px;
  line-height: 1;
  padding: 1px 2px;
  border-radius: 2px;
}

.workspace-pane-session-tab-close:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.workspace-pane-session-tab-add {
  border: none;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  padding: 1px 4px;
  border-radius: 3px;
  flex-shrink: 0;
}

.workspace-pane-session-tab-add:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

/* 溢出滚动箭头（左/右） */
.workspace-pane-session-tab-arrow {
  border: none;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  padding: 0 3px;
  border-radius: 3px;
  flex-shrink: 0;
}

.workspace-pane-session-tab-arrow:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}
</style>
