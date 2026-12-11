<template>
  <aside
    v-show="visible"
    class="workspace-panel"
    :class="{ 'workspace-panel-dragging': interaction.active, 'workspace-panel-active': active, 'workspace-panel-embedded': embedded }"
    :style="panelStyle"
    @mousedown="$emit('focus', 'workspace')"
  >
    <div
      class="workspace-panel-header"
      @mousedown="!embedded && $emit('startMove', $event)"
    >
      <div class="workspace-panel-title-group">
        <h3>工作区</h3>
      </div>
      <div class="workspace-panel-actions">
        <button class="icon-btn close-btn" tabindex="-1" @mousedown.prevent @click.stop="$emit('close')" title="关闭">✕</button>
      </div>
    </div>
    <div class="workspace-main">
      <div ref="activityBarRef" class="workspace-activity-bar">
        <button
          v-for="icon in mainIcons"
          :key="icon.id"
          class="workspace-activity-button"
          :class="{ active: isActive(icon, { showSidebar, sidebarView, showSecondarySidebar, secondarySidebarView, mainView }), 'active-main': iconActiveIn(icon) === 'main', 'active-secondary': iconActiveIn(icon) === 'secondary' }"
          tabindex="-1"
          :title="icon.title"
          @mousedown.prevent
          @click="handleIconClick(icon)"
          @contextmenu.prevent.stop="handleIconRightClick(icon)"
        >
          <span v-if="icon.isPlugin" class="workspace-activity-plugin-icon" v-html="icon.icon"></span>
          <span v-else class="workspace-activity-inline-icon" v-html="icon.icon"></span>
        </button>
        <button
          class="workspace-activity-button workspace-activity-more"
          :class="{ active: showMoreMenu }"
          tabindex="-1"
          title="更多"
          @mousedown.prevent
          @click.stop="showMoreMenu = !showMoreMenu"
        >
          <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="8" cy="4" r="1.5"/>
            <circle cx="8" cy="8" r="1.5"/>
            <circle cx="8" cy="12" r="1.5"/>
          </svg>
        </button>
      </div>
      <!-- 更多菜单：收纳图标 + 自定义入口 -->
      <div v-if="showMoreMenu" class="workspace-activity-menu" @click.stop>
        <button
          v-for="icon in moreIcons"
          :key="icon.id"
          class="workspace-activity-menu-item"
          :class="{ active: isActive(icon, { showSidebar, sidebarView, showSecondarySidebar, secondarySidebarView, mainView }) }"
          @click="handleIconClick(icon)"
        >
          <span v-if="icon.isPlugin" class="workspace-activity-plugin-icon" v-html="icon.icon"></span>
          <span v-else class="workspace-activity-inline-icon" v-html="icon.icon"></span>
          <span class="workspace-activity-menu-label">{{ icon.title }}</span>
        </button>
        <div v-if="moreIcons.length > 0" class="workspace-activity-menu-divider"></div>
        <button class="workspace-activity-menu-item" @click="showCustomize = true; showMoreMenu = false">
          <span class="workspace-activity-inline-icon">
            <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="8" cy="8" r="1.5"/><circle cx="8" cy="8" r="4.2"/><g stroke-width="2.4"><path d="M8 3.8v-2M10.97 5.03l1.41-1.41M12.2 8h2M10.97 10.97l1.41 1.41M8 12.2v2M5.03 10.97l-1.41 1.41M3.8 8h-2M5.03 5.03l-1.41-1.41"/></g>
            </svg>
          </span>
          <span class="workspace-activity-menu-label">自定义活动栏...</span>
        </button>
      </div>
      <!-- 自定义面板：排序 + 显示/隐藏 -->
      <div v-if="showCustomize" class="workspace-activity-customize" @click.stop>
        <div class="workspace-activity-customize-header">
          <span>自定义活动栏</span>
          <button class="workspace-activity-customize-close" tabindex="-1" @click="showCustomize = false">✕</button>
        </div>
        <div class="workspace-activity-customize-list">
          <div
            v-for="(icon, idx) in orderedIcons"
            :key="icon.id"
            class="workspace-activity-customize-row"
            :class="{ 'drag-over': dragOverIndex === idx }"
            draggable="true"
            @dragstart="onDragStart(icon.id, $event)"
            @dragend="onDragEnd"
            @dragover.prevent="onDragOver(idx)"
            @dragleave="onDragLeave(idx)"
            @drop.prevent="onDrop(idx)"
          >
            <span class="workspace-activity-customize-grip" title="拖拽排序">⠿</span>
            <span v-if="icon.isPlugin" class="workspace-activity-plugin-icon" v-html="icon.icon"></span>
            <span v-else class="workspace-activity-inline-icon" v-html="icon.icon"></span>
            <span class="workspace-activity-customize-name">{{ icon.title }}</span>
            <div class="workspace-activity-customize-actions">
              <button class="workspace-activity-customize-btn" tabindex="-1" :disabled="idx === 0" @click="move(icon.id, -1)" title="上移">↑</button>
              <button class="workspace-activity-customize-btn" tabindex="-1" :disabled="idx === orderedIcons.length - 1" @click="move(icon.id, 1)" title="下移">↓</button>
              <button
                class="workspace-activity-customize-btn"
                tabindex="-1"
                :class="{ 'is-hidden': hiddenIds.has(icon.id) }"
                @click="toggleHidden(icon.id)"
                :title="hiddenIds.has(icon.id) ? '显示' : '隐藏'"
              >{{ hiddenIds.has(icon.id) ? '显示' : '隐藏' }}</button>
            </div>
          </div>
        </div>
        <div class="workspace-activity-customize-footer">
          <button class="workspace-activity-customize-reset" @click="resetLayout">恢复默认</button>
        </div>
      </div>
      <slot name="sidebar"></slot>
      <div class="workspace-panel-content workspace-panel-content-main">
        <!-- 文件标签：只属于「文件视图」，放在主区域顶部（不横跨活动栏/侧边栏）。
             自由分割模式下改由各 file pane 内部渲染（见 App.vue #pane-content），
             此处不再渲染，避免标签栏横跨整个工作区宽度。 -->
        <div class="workspace-tabs" v-if="!$slots['pane-tree'] && mainView === 'file' && tabs.length > 0">
          <div
            v-for="tab in tabs"
            :key="tab.path"
            class="workspace-tab"
            :class="{ active: activeTabPath === tab.path }"
            @click="$emit('activateTab', tab.path)"
            @contextmenu.prevent.stop="$emit('tabContextMenu', tab.path, $event)"
          >
            <span class="workspace-tab-name">{{ tab.name }}</span>
            <span v-if="tab.isDirty" class="workspace-tab-dirty">●</span>
            <button class="workspace-tab-close" tabindex="-1" @mousedown.prevent @click.stop="$emit('closeTab', tab.path)">✕</button>
          </div>
          <!-- 未分割态同样提供保存 / 只读开关（作用于当前激活文件），
               与已分割态各 pane 的工具栏保持一致，避免「未分割时无法切换可编辑」。 -->
          <div class="workspace-pane-actions">
            <button
              class="workspace-pane-action"
              :disabled="!hasActiveTab"
              tabindex="-1"
              @mousedown.prevent
              @click.stop="$emit('save')"
              title="保存当前文件"
            ><span v-html="WORKSPACE_ICONS.save"></span></button>
            <button
              class="workspace-pane-action"
              :class="{ editable: isEditable }"
              :disabled="!hasActiveTab"
              tabindex="-1"
              @mousedown.prevent
              @click.stop="$emit('toggleEditable')"
              :title="isEditable ? '切换到只读模式' : '切换到编辑模式'"
            ><span v-html="isEditable ? WORKSPACE_ICONS.unlock : WORKSPACE_ICONS.lock"></span></button>
          </div>
        </div>
        <!-- 自由分割模式：由 App.vue 提供整棵 pane 树（含每个 leaf 的内容），
             此时不再渲染原有的单视图内容，避免两套渲染路径并存。 -->
        <slot name="pane-tree"></slot>
        <template v-if="!$slots['pane-tree']">
        <!-- 未分割态的区域标题栏：与已分割时各 pane 的标题栏同源（WorkspacePaneHeader），
             保证「未分割也有分屏入口」。由 App.vue 传入（含根 leaf 与分屏回调）。 -->
        <slot name="main-view-header"></slot>
        <slot name="main-view"></slot>
        <div v-show="mainView === 'file'" class="workspace-main-file-view">
          <div v-if="tabs.length === 0" class="workspace-placeholder">
            <div class="workspace-placeholder-icon" v-html="WORKSPACE_ICONS.placeholder"></div>
            <div class="workspace-placeholder-title">点击文件树中的文件打开代码编辑器</div>
            <div class="workspace-placeholder-text">支持 Monaco 语法高亮、智能提示、代码折叠、多标签切换与保存。</div>
          </div>
          <div v-else ref="editorContainerRef" class="workspace-monaco-container"></div>
        </div>
        </template>
      </div>
      <slot name="secondary-sidebar"></slot>
    </div>
    <div
      v-for="direction in resizeDirections"
      :key="direction"
      :class="['workspace-resize-handle', `workspace-resize-${direction}`]"
      @mousedown="$emit('startResize', $event, direction)"
    ></div>
  </aside>
</template>

<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount, defineProps, defineEmits } from 'vue'
import { useActivityBarLayout } from '../composables/useActivityBarLayout'

// 自绘 16x16 stroke 线性 SVG 图标（currentColor 继承主题色），与全局风格一致
const WORKSPACE_ICONS = {
  save: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 2.5h9l1.5 1.5v9.5a1 1 0 0 1-1 1h-10a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M5 2.5v4h5v-4M5 13.5v-5h6v5"/></svg>',
  lock: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"/></svg>',
  unlock: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="7" width="10" height="7" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 0 1 4.9-.8"/></svg>',
  placeholder: '<svg viewBox="0 0 16 16" width="48" height="48" fill="none" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 1.5h8v13l-1.5-1-1.5 1-1.5-1-1.5 1-1.5-1z"/><path d="M6 5.5h4M6 8h4M6 10.5h2.5"/></svg>',
}

const props = defineProps({
  visible: Boolean,
  active: Boolean,
  embedded: Boolean,
  interaction: Object,
  panelStyle: Object,
  agentName: String,
  activeTab: Object,
  activeTabPath: String,
  tabs: Array,
  isMaximized: Boolean,
  showSidebar: Boolean,
  sidebarView: String,
  showSecondarySidebar: Boolean,
  secondarySidebarView: String,
  mainView: { type: String, default: 'file' },
  resizeDirections: Array,
  isAdmin: { type: Boolean, default: false },
  isEditable: { type: Boolean, default: false },
  hasActiveTab: { type: Boolean, default: false },
  pluginSidebarViews: { type: Array, default: () => [] },
  pluginToolPanels: { type: Array, default: () => [] },
  pluginPaneViews: { type: Array, default: () => [] }
})

const emit = defineEmits([
  'focus',
  'startMove',
  'toggleMaximize',
  'save',
  'close',
  'activateTab',
  'closeTab',
  'tabContextMenu',
  'toggleEditable',
  'setSidebarView',
  'setMainView',
  'openSecondarySidebar',
  'focusSecondarySidebar',
  'closeSecondarySidebar',
  'openPane',
  'startResize',
  'closeSidebar',
  'openSettings',
  'openDocs',
  'openAdmin',
  'openAbout',
  'openTopology'
])

const editorContainerRef = ref(null)

// 活动栏数据驱动渲染 + 用户偏好排序/隐藏/收纳（Issue #222）
const activityLayout = useActivityBarLayout({
  pluginSidebarViews: computed(() => props.pluginSidebarViews),
  pluginToolPanels: computed(() => props.pluginToolPanels),
  pluginPaneViews: computed(() => props.pluginPaneViews),
  isAdmin: computed(() => props.isAdmin),
})
const { mainIcons, moreIcons, orderedIcons, hiddenIds, isActive, activeIn, dispatch, move, moveTo, reset, maxVisible, visibleIcons } = activityLayout

// 活动栏图标激活态上下文（主栏/副栏显示状态），用于计算高亮位置
const activeCtx = computed(() => ({ showSidebar: props.showSidebar, sidebarView: props.sidebarView, showSecondarySidebar: props.showSecondarySidebar, secondarySidebarView: props.secondarySidebarView, mainView: props.mainView }))
// 图标激活位置：'main' | 'secondary' | null，用于区分主/副栏高亮样式
function iconActiveIn(icon) {
  return activeIn(icon, activeCtx.value)
}

// 「更多」菜单与自定义面板开关
const showMoreMenu = ref(false)
const showCustomize = ref(false)

// 分发图标 action 到 emit（composable 的 dispatch 需传入 emit）
function handleIconClick(icon) {
  // 若该视图已在副侧边栏显示，点击图标只聚焦副栏该视图，不再在主栏重复打开
  if (icon?.action?.kind === 'sidebar'
    && props.showSecondarySidebar
    && props.secondarySidebarView === icon.action.view) {
    emit('focusSecondarySidebar', icon.action.view)
    showMoreMenu.value = false
    return
  }
  dispatch(icon, emit)
  // 点击菜单内图标执行跳转后自动关闭「更多」菜单（Issue #225）
  showMoreMenu.value = false
}

// 切换某图标的显示/隐藏
function toggleHidden(id) {
  activityLayout.setHidden(id, !hiddenIds.value.has(id))
}
// 恢复默认布局
function resetLayout() {
  reset()
}

// ---- 活动栏图标右键：直接在右侧副侧边栏打开该视图 ----
// 所有侧边栏视图（kind==='sidebar'，含内置与插件 plugin:/plugin-tool:）都可放到副栏；
// pane 类图标（plugin-pane:）不是侧栏视图，副栏不渲染，右键忽略。
function handleIconRightClick(icon) {
  if (!icon) return
  if (icon.action?.kind !== 'sidebar') return
  showMoreMenu.value = false
  showCustomize.value = false
  const view = icon.action.view
  // toggle：该视图已在副栏显示时，右键隐藏副栏；否则在副栏打开该视图
  if (props.showSecondarySidebar && props.secondarySidebarView === view) {
    emit('closeSecondarySidebar')
    return
  }
  emit('openSecondarySidebar', view)
}

// ---- 自定义面板拖拽排序（Issue #260）----
// 用 HTML5 拖拽替代逐次 ↑/↓ 按钮：dragStartId 记录被拖图标，dragOverIndex
// 记录当前悬停行下标（用于高亮），drop 时调用 moveTo 移到目标下标。
const dragStartId = ref(null)
const dragOverIndex = ref(-1)

function onDragStart(id, event) {
  dragStartId.value = id
  dragOverIndex.value = -1
  if (event.dataTransfer) {
    // 部分浏览器要求设置数据才会触发 drop
    event.dataTransfer.effectAllowed = 'move'
    try { event.dataTransfer.setData('text/plain', id) } catch (e) { /* 忽略 */ }
  }
}

function onDragOver(idx) {
  if (dragStartId.value === null) return
  dragOverIndex.value = idx
}

function onDragLeave(idx) {
  if (dragOverIndex.value === idx) dragOverIndex.value = -1
}

function onDrop(idx) {
  const id = dragStartId.value
  dragOverIndex.value = -1
  if (id === null) return
  moveTo(id, idx)
}

function onDragEnd() {
  dragStartId.value = null
  dragOverIndex.value = -1
}

// ---- 活动栏动态收纳（Issue #225）----
// 依据侧边栏实际可用高度动态计算主栏可容纳图标数，而非硬编码 10 个。
// 活动栏容器高度变化（窗口/侧边栏尺寸变化）时实时调整 maxVisible。
const activityBarRef = ref(null)
let activityBarObserver = null

// 活动栏按钮尺寸常量（与 CSS 保持一致）：
// button 高 32px、纵向 gap 8px、容器 padding 上下各 8px
const BUTTON_HEIGHT = 32
const BUTTON_GAP = 8
const BAR_V_PADDING = 8

function updateMaxVisible() {
  const el = activityBarRef.value
  if (!el) return
  const height = el.clientHeight
  if (height <= 0) return
  // 可容纳的按钮总数（含「更多」按钮）
  const maxButtons = Math.max(1, Math.floor((height - BAR_V_PADDING * 2 + BUTTON_GAP) / (BUTTON_HEIGHT + BUTTON_GAP)))
  const total = visibleIcons.value.length
  // 「更多」按钮常驻（含「自定义活动栏」入口，Issue #246），始终预留 1 个位置；
  // 图标较少时主栏显示全部，较多时留位给「更多」，其余收纳
  maxVisible.value = Math.min(total, maxButtons - 1)
}

// 点击菜单外部空白区域时关闭「更多」菜单与自定义面板（Issue #225）
function onDocumentClick() {
  showMoreMenu.value = false
  showCustomize.value = false
  iconContextMenu.value = null
}

onMounted(() => {
  activityBarObserver = new ResizeObserver(updateMaxVisible)
  if (activityBarRef.value) activityBarObserver.observe(activityBarRef.value)
  updateMaxVisible()
  // 初始布局可能未完全稳定（父容器高度/异步插件图标未就绪），延迟再算一次
  // 纠正「有空间却误收纳」的初始值（Issue #245）。
  requestAnimationFrame(() => {
    nextTick(updateMaxVisible)
  })
  // 插件图标异步到达导致 visibleIcons 变化时重算，确保 total 与最终图标数一致
  watch(visibleIcons, updateMaxVisible)
  // 窗口 load 兜底：图片/字体等资源加载完成后布局可能变化，强制重算一次
  window.addEventListener('load', updateMaxVisible)
  document.addEventListener('click', onDocumentClick)
})

onBeforeUnmount(() => {
  if (activityBarObserver) {
    activityBarObserver.disconnect()
    activityBarObserver = null
  }
  window.removeEventListener('load', updateMaxVisible)
  document.removeEventListener('click', onDocumentClick)
})

defineExpose({
  editorContainerRef
})
</script>

<style scoped>
.workspace-panel {
  position: fixed;
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius);
  box-shadow: var(--tile-shadow);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  user-select: none;
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.workspace-panel-active {
  border-color: var(--color-accent);
  box-shadow: 0 0 0 1px var(--color-accent), 0 0 12px color-mix(in srgb, var(--color-accent) 15%, transparent);
}

.workspace-panel-dragging {
  transition: none;
}

.workspace-panel-embedded {
  position: relative !important;
  width: 100% !important;
  height: 100% !important;
  top: auto !important;
  left: auto !important;
  border-radius: 4px;
}

.workspace-panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 4px 10px;
  border-bottom: 1px solid var(--color-border-subtle);
  background: var(--color-bg-primary);
  cursor: move;
  gap: 8px;
  min-height: 28px;
}

.workspace-panel-title-group {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.workspace-panel-header h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
}

.workspace-panel-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.workspace-panel-actions .close-btn {
  width: 22px;
  height: 22px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--color-bg-hover);
  border: none;
  border-radius: var(--tile-radius-xs);
  color: #8ba3b8;
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
  flex-shrink: 0;
}

.workspace-panel-actions .close-btn:hover {
  background: var(--color-bg-tertiary);
  color: #e6edf3;
}

.workspace-tabs {
  display: flex;
  align-items: stretch;
  gap: 2px;
  padding: 4px 4px 0;
  background: var(--color-bg-primary);
  overflow-x: auto;
  flex-shrink: 0;
}

.workspace-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: 220px;
  padding: 6px 10px;
  border: none;
  border-bottom: none;
  border-radius: var(--tile-radius-xs) var(--tile-radius-xs) 0 0;
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 12px;
  line-height: 1.2;
}

.workspace-tab.active {
  background: var(--color-bg-primary);
  color: var(--color-text-primary);
}

.workspace-tab-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.workspace-tab-dirty {
  color: #ff8520;
  font-size: 10px;
}

.workspace-tab-close {
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  font-size: 12px;
  line-height: 1;
  padding: 0;
}
/* 未分割态标签栏右侧的保存 / 只读按钮（与已分割态 pane 工具栏同款） */
.workspace-pane-actions {
  position: sticky;
  right: 0;
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 2px;
  padding-left: 6px;
  background: var(--color-bg-secondary, #1e1e1e);
}
.workspace-pane-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
}
.workspace-pane-action:hover:not(:disabled) {
  background: var(--color-bg-hover, rgba(255, 255, 255, 0.08));
}
.workspace-pane-action.editable {
  color: var(--color-accent, #4a9eff);
}
.workspace-pane-action:disabled {
  opacity: 0.4;
  cursor: default;
}

.workspace-main {
  flex: 1;
  min-height: 0;
  display: flex;
  background: var(--color-bg-primary);
}

.workspace-activity-bar {
  width: 44px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 8px 4px;
  border-right: 1px solid var(--color-border-subtle);
  background: var(--color-bg-primary);
}

.workspace-activity-button {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  line-height: 1;
  border: 1px solid transparent;
  border-radius: var(--tile-radius);
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  transition: all 0.15s ease-out;
}

.workspace-activity-button:hover,
.workspace-activity-button.active {
  color: var(--color-text-primary);
  background: var(--color-accent-subtle);
  border-color: var(--color-border-active);
}

/* 主栏激活：实心强调底色（沿用默认 active 外观） */
.workspace-activity-button.active-main {
  color: var(--color-text-primary);
  background: var(--color-accent-subtle);
  border-color: var(--color-border-active);
}

/* 副栏激活：透明底 + 左侧强调条 + 描边，与主栏激活区分 */
.workspace-activity-button.active-secondary {
  color: var(--color-accent);
  background: transparent;
  border-color: var(--color-accent);
  box-shadow: inset 3px 0 0 var(--color-accent);
}

/* Agent 图标：使用主图标（Jarvis 吉祥物），需缩放到与 emoji 图标视觉一致。
   agent 图标通过 v-html 注入（无 data-v 属性），scoped 的 [data-v] 选择器匹配不到，
   必须用 :deep() 穿透 scoped，否则 img 会以固有尺寸 64x64 + fill 显示并被容器裁切。 */
.workspace-activity-inline-icon :deep(.workspace-activity-icon) {
  width: 20px;
  height: 20px;
  display: block;
  object-fit: contain;
}

.workspace-activity-plugin-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
}
.workspace-activity-plugin-icon svg {
  width: 16px;
  height: 16px;
}

/* 内置图标（内联 SVG/img），缩放到与插件图标视觉一致 */
.workspace-activity-inline-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
}
.workspace-activity-inline-icon svg,
.workspace-activity-inline-icon img {
  width: 16px;
  height: 16px;
}

/* 活动栏溢出收纳「更多」按钮 */
.workspace-activity-more {
  margin-top: auto;
}

/* 「更多」下拉菜单 */
.workspace-activity-menu {
  position: absolute;
  top: 52px;
  left: 48px;
  z-index: 60;
  min-width: 200px;
  max-height: 70vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  padding: 4px;
  background: var(--color-bg-primary);
  border: 1px solid var(--color-border-active);
  border-radius: var(--tile-radius);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.18);
}
.workspace-activity-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: none;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 13px;
  text-align: left;
  border-radius: var(--tile-radius);
  cursor: pointer;
}
.workspace-activity-menu-item:hover,
.workspace-activity-menu-item.active {
  background: var(--color-accent-subtle);
  color: var(--color-text-primary);
}
.workspace-activity-menu-label {
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.workspace-activity-menu-divider {
  height: 1px;
  margin: 4px 0;
  background: var(--color-border-subtle);
}
/* 自定义活动栏面板 */
.workspace-activity-customize {
  position: absolute;
  top: 52px;
  left: 48px;
  z-index: 60;
  width: 300px;
  max-height: 70vh;
  display: flex;
  flex-direction: column;
  background: var(--color-bg-primary);
  border: 1px solid var(--color-border-active);
  border-radius: var(--tile-radius);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.18);
}
.workspace-activity-customize-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  font-weight: 600;
  font-size: 13px;
  color: var(--color-text-primary);
  border-bottom: 1px solid var(--color-border-subtle);
}
.workspace-activity-customize-close {
  border: none;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 14px;
  cursor: pointer;
  line-height: 1;
  padding: 2px 4px;
}
.workspace-activity-customize-close:hover {
  color: var(--color-text-primary);
}
.workspace-activity-customize-list {
  flex: 1;
  overflow-y: auto;
  padding: 4px;
}
.workspace-activity-customize-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 6px;
  border-radius: var(--tile-radius);
  cursor: grab;
}
.workspace-activity-customize-row:hover {
  background: var(--color-accent-subtle);
}
.workspace-activity-customize-row:active {
  cursor: grabbing;
}
.workspace-activity-customize-row.drag-over {
  outline: 1px dashed var(--color-accent);
  outline-offset: -1px;
  background: var(--color-accent-subtle);
}
.workspace-activity-customize-grip {
  color: var(--color-text-tertiary);
  font-size: 13px;
  line-height: 1;
  user-select: none;
  cursor: grab;
}
.workspace-activity-customize-name {
  flex: 1;
  font-size: 13px;
  color: var(--color-text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.workspace-activity-customize-actions {
  display: flex;
  gap: 4px;
}
.workspace-activity-customize-btn {
  min-width: 26px;
  height: 24px;
  padding: 0 6px;
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius);
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}
.workspace-activity-customize-btn:hover:not(:disabled) {
  color: var(--color-text-primary);
  border-color: var(--color-border-active);
}
.workspace-activity-customize-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
.workspace-activity-customize-btn.is-hidden {
  color: var(--color-text-tertiary);
}
.workspace-activity-customize-footer {
  display: flex;
  justify-content: flex-end;
  padding: 6px 10px;
  border-top: 1px solid var(--color-border-subtle);
}
.workspace-activity-customize-reset {
  border: none;
  background: transparent;
  color: var(--color-accent);
  font-size: 13px;
  cursor: pointer;
  padding: 2px 4px;
}
.workspace-activity-customize-reset:hover {
  text-decoration: underline;
}

.workspace-panel-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.workspace-panel-content-main {
  /* 标签固定在顶部，内容区各自滚动（Monaco/嵌入视图内部都有自己的滚动容器），
     因此这里不整体滚动，避免标签随内容一起滚走。 */
  overflow: hidden;
}

/* 主区域文件视图：占满主区域，内部由占位 / Monaco 容器各自撑开 */
.workspace-main-file-view {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.workspace-placeholder {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 40px 20px;
  color: var(--color-text-secondary);
  text-align: center;
}

.workspace-placeholder-icon {
  font-size: 48px;
  opacity: 0.6;
}

.workspace-placeholder-title {
  font-size: 16px;
  font-weight: 500;
  color: var(--color-text-primary);
}

.workspace-placeholder-text {
  font-size: 13px;
  line-height: 1.6;
  max-width: 320px;
}

.workspace-monaco-container {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.workspace-resize-handle {
  position: absolute;
  background: transparent;
  z-index: 10;
}

.workspace-resize-n,
.workspace-resize-s {
  left: 10px;
  right: 10px;
  height: 6px;
  cursor: ns-resize;
}

.workspace-resize-n {
  top: 0;
}

.workspace-resize-s {
  bottom: 0;
}

.workspace-resize-e,
.workspace-resize-w {
  top: 10px;
  bottom: 10px;
  width: 6px;
  cursor: ew-resize;
}

.workspace-resize-e {
  right: 0;
}

.workspace-resize-w {
  left: 0;
}

.workspace-resize-ne,
.workspace-resize-nw,
.workspace-resize-se,
.workspace-resize-sw {
  width: 14px;
  height: 14px;
}

.workspace-resize-ne {
  top: 0;
  right: 0;
  cursor: nesw-resize;
}

.workspace-resize-nw {
  top: 0;
  left: 0;
  cursor: nwse-resize;
}

.workspace-resize-se {
  bottom: 0;
  right: 0;
  cursor: nwse-resize;
}

.workspace-resize-sw {
  bottom: 0;
  left: 0;
  cursor: nesw-resize;
}
</style>