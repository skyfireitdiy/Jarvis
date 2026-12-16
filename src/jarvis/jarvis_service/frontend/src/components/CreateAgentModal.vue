<template>
  <div class="modal-overlay" v-if="visible">
    <div class="modal create-agent-modal" ref="modalEl">
      <h2>创建 Agent</h2>
      <div class="create-agent-form">
        <!-- 第一行：节点 / 工作目录 / 模型组 / Agent 类型 -->
        <div class="create-agent-top-row">
          <div class="form-group" v-if="nodeOptions.length > 0">
            <label>目标节点</label>
            <select :value="nodeId" @change="$emit('update:nodeId', $event.target.value)" class="form-control">
              <option v-for="node in nodeOptions" :key="node.node_id" :value="node.node_id">
                {{ formatNodeLabel(node) }}
              </option>
            </select>
          </div>
          <div class="form-group" v-if="noNodeAccess">
            <div class="error-message">当前用户无任何节点访问权限，无法创建 Agent。请联系管理员分配节点权限。</div>
          </div>
          <div class="form-group">
            <label>工作目录</label>
            <div class="input-with-button">
              <div class="combo-field" ref="workDirComboEl">
                <input
                  :value="workDir"
                  @input="onWorkDirInput"
                  @focus="onWorkDirFocus"
                  @keydown.down.prevent="moveActive(1)"
                  @keydown.up.prevent="moveActive(-1)"
                  @keydown.enter.prevent.stop="onWorkDirEnter"
                  @keydown.esc="workDirDropdownOpen = false"
                  type="text"
                  class="form-control"
                  placeholder="/path/to/workspace"
                  autocomplete="off"
                  role="combobox"
                  :aria-expanded="workDirDropdownOpen ? 'true' : 'false'"
                  aria-autocomplete="list" />
                <button
                  v-if="filteredRecentWorkDirs.length > 0"
                  type="button"
                  class="combo-toggle"
                  tabindex="-1"
                  aria-label="展开历史工作目录"
                  @click="toggleWorkDirDropdown">
                  <span class="combo-caret"></span>
                </button>
                <ul v-if="workDirDropdownOpen" class="combo-dropdown">
                  <li
                    v-for="(dir, index) in workDirOptions"
                    :key="dir.path"
                    class="combo-option"
                    :class="{ active: index === activeIndex }"
                    :title="dir.path"
                    @mousedown.prevent="selectWorkDir(dir.path)"
                    @mouseenter="activeIndex = index">
                    {{ dir.path }}
                  </li>
                  <li v-if="workDirOptions.length === 0" class="combo-empty">无匹配的历史工作目录</li>
                </ul>
              </div>
              <button class="select-dir-btn" type="button" title="选择目录" aria-label="选择目录" @click="$emit('selectDir')">
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                </svg>
              </button>
            </div>
          </div>
          <div class="form-group">
            <label>模型组</label>
            <select :value="modelGroup" @change="$emit('update:modelGroup', $event.target.value)" class="form-control">
              <option v-for="group in modelGroups" :key="group.name" :value="group.name">
                {{ group.name }} ({{ group.smart_model }}, {{ group.normal_model }}, {{ group.cheap_model }})
              </option>
            </select>
          </div>
          <div class="form-group">
            <div class="radio-group">
              <label class="radio-label" title="适用于日常任务和通用操作">
                <input type="radio" :checked="agentType === 'agent'" @change="$emit('update:agentType', 'agent')" />
                <span class="radio-dot"></span>
                <span class="radio-text">通用 Agent</span>
              </label>
              <label class="radio-label" title="专注于代码分析和开发任务">
                <input type="radio" :checked="agentType === 'code_agent'" @change="$emit('update:agentType', 'code_agent')" />
                <span class="radio-dot"></span>
                <span class="radio-text">代码 Agent</span>
              </label>
            </div>
          </div>
        </div>

        <!-- 角色提示：由插件（如 role-studio）预填角色时显示，创建时写入 additional_args={"role": id} -->
        <div class="form-group create-agent-role-hint" v-if="role">
          <label>角色</label>
          <div class="role-hint-text">{{ roleName || role }} <span class="role-hint-id">({{ role }})</span></div>
        </div>
        <!-- 中间：需求输入区（视觉重点） -->
        <div class="form-group create-agent-task-group">
          <label>任务描述 <span v-if="noInteractionMode" class="required">*</span></label>
          <textarea
            ref="taskInput"
            :value="taskDescription"
            @input="$emit('update:taskDescription', $event.target.value)"
            class="form-control create-agent-task-input"
            rows="6"
            placeholder="描述你希望 Agent 完成的需求；填写后 Agent 启动即执行该任务（无交互模式下必填）"
            :class="{ 'error-border': noInteractionMode && !taskDescription.trim() }"></textarea>
          <div class="form-help" v-if="noInteractionMode && !taskDescription.trim()" style="color: var(--color-error);">无交互模式下必须提供任务描述</div>
        </div>

        <!-- 底部：其余选项一行排开 -->
        <div class="create-agent-bottom-row">
          <div class="form-group create-agent-name-group">
            <label>Agent 名称（可选）</label>
            <input ref="nameInput" :value="agentName" @input="$emit('update:agentName', $event.target.value)" type="text" class="form-control" placeholder="例如：开发环境Agent" />
          </div>
          <div class="form-group">
            <label>代理节点（可选）</label>
            <select :value="proxyNode" @change="$emit('update:proxyNode', $event.target.value)" class="form-control">
              <option value="">无代理（直接调用）</option>
              <option v-for="node in nodeOptions" :key="node.node_id" :value="node.node_id">
                {{ formatNodeLabel(node) }}
              </option>
            </select>
          </div>
          <div class="form-group create-agent-toggle-group" v-if="agentType === 'code_agent'">
            <div class="toggle-wrapper">
              <label class="toggle-switch">
                <input :checked="codeAgentWorktree" @change="$emit('update:codeAgentWorktree', $event.target.checked)" type="checkbox" class="toggle-input" />
                <span class="toggle-slider"></span>
              </label>
              <div class="toggle-info">
                <span class="toggle-label-text">Worktree</span>
              </div>
            </div>
          </div>
          <div class="form-group create-agent-toggle-group">
            <div class="toggle-wrapper">
              <label class="toggle-switch">
                <input :checked="quickMode" @change="$emit('update:quickMode', $event.target.checked)" type="checkbox" class="toggle-input" />
                <span class="toggle-slider"></span>
              </label>
              <div class="toggle-info">
                <span class="toggle-label-text">极速模式</span>
              </div>
            </div>
          </div>
          <div class="form-group create-agent-toggle-group">
            <div class="toggle-wrapper">
              <label class="toggle-switch">
                <input :checked="restoreSession" @change="$emit('update:restoreSession', $event.target.checked)" type="checkbox" class="toggle-input" />
                <span class="toggle-slider"></span>
              </label>
              <div class="toggle-info">
                <span class="toggle-label-text">恢复会话</span>
              </div>
            </div>
          </div>
          <div class="form-group create-agent-toggle-group">
            <div class="toggle-wrapper">
              <label class="toggle-switch">
                <input :checked="noInteractionMode" @change="$emit('update:noInteractionMode', $event.target.checked)" type="checkbox" class="toggle-input" />
                <span class="toggle-slider"></span>
              </label>
              <div class="toggle-info">
                <span class="toggle-label-text">无交互模式</span>
              </div>
            </div>
          </div>
        </div>

        <!-- 高级选项（可选，默认折叠）：显式覆盖角色档案/默认配置 -->
        <details class="create-agent-advanced">
          <summary>高级选项（可选）</summary>
          <div class="advanced-section">
            <div class="advanced-field">
              <label class="advanced-label">系统提示词（覆盖默认/角色）</label>
              <textarea
                :value="systemPrompt"
                @input="$emit('update:systemPrompt', $event.target.value)"
                class="form-control advanced-textarea"
                rows="4"
                placeholder="留空则使用默认或角色档案的提示词"></textarea>
            </div>
            <div class="advanced-field" v-for="f in filterFields" :key="f.prop">
              <label class="advanced-label">{{ f.label }}</label>
              <input
                v-model="filterKeywords[f.prop]"
                type="text"
                class="form-control advanced-quick-filter"
                :placeholder="f.placeholder"
                autocomplete="off" />
              <div class="advanced-check-grid">
                <label
                  v-for="c in filterCandidates(f.prop)"
                  :key="f.prop + '-' + c.name"
                  class="advanced-check">
                  <input
                    type="checkbox"
                    :checked="c.checked"
                    @change="toggleFilterValue(f.prop, c.name, $event.target.checked)" />
                  <span>{{ c.name }}</span>
                </label>
                <span v-if="(f.prop.startsWith('rule') ? ruleOptions : toolOptions).length === 0" class="advanced-hint">{{ f.emptyHint }}</span>
                <span v-else-if="filterCandidates(f.prop).length === 0" class="advanced-hint">{{ f.noMatchHint }}</span>
              </div>
            </div>
          </div>
        </details>
        <!-- 访问控制（可选，折叠在底部） -->
        <details class="create-agent-acl">
          <summary>访问控制（可选）</summary>
          <div class="acl-section">
            <div class="acl-field">
              <label class="acl-label">可查看用户 (read)</label>
              <div class="acl-user-list">
                <label v-for="user in userOptions" :key="user.user_id" class="checkbox-label">
                  <input type="checkbox" :value="user.user_id" :checked="accessAclRead.includes(user.user_id)" @change="toggleAclRead(user.user_id, $event)" />
                  {{ user.display_name || user.user_id }}
                </label>
                <div v-if="userOptions.length === 0" class="form-help">暂无可选用户</div>
              </div>
            </div>
            <div class="acl-field">
              <label class="acl-label">可交互用户 (interact)</label>
              <div class="acl-user-list">
                <label v-for="user in userOptions" :key="user.user_id" class="checkbox-label">
                  <input type="checkbox" :value="user.user_id" :checked="accessAclInteract.includes(user.user_id)" @change="toggleAclInteract(user.user_id, $event)" />
                  {{ user.display_name || user.user_id }}
                </label>
                <div v-if="userOptions.length === 0" class="form-help">暂无可选用户</div>
              </div>
            </div>
          </div>
        </details>
      </div>
      <div v-if="createError" class="error-message">{{ createError }}</div>
      <div class="modal-actions">
        <button class="btn secondary" @click="$emit('cancel')">取消</button>
        <button class="btn primary" @click="$emit('create')" :disabled="!workDir.trim() || noNodeAccess">创建</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch, onUnmounted } from 'vue'

const props = defineProps({
  visible: Boolean,
  nodeOptions: { type: Array, default: () => [] },
  nodeId: { type: String, default: '' },
  noNodeAccess: { type: Boolean, default: false },
  agentType: { type: String, default: 'agent' },
  agentName: { type: String, default: '' },
  modelGroups: { type: Array, default: () => [] },
  modelGroup: { type: String, default: 'default' },
  proxyNode: { type: String, default: '' },
  workDir: { type: String, default: '~' },
  codeAgentWorktree: { type: Boolean, default: false },
  quickMode: { type: Boolean, default: false },
  restoreSession: { type: Boolean, default: false },
  noInteractionMode: { type: Boolean, default: false },
  taskDescription: { type: String, default: '' },
  formatNodeLabel: { type: Function, default: (node) => node.node_id },
  createError: { type: String, default: '' },
  accessAclRead: { type: Array, default: () => [] },
  accessAclInteract: { type: Array, default: () => [] },
  role: { type: String, default: '' },
  roleName: { type: String, default: '' },
  systemPrompt: { type: String, default: '' },
  toolAllow: { type: String, default: '' },
  toolDeny: { type: String, default: '' },
  ruleAllow: { type: String, default: '' },
  ruleDeny: { type: String, default: '' },
  // 高级选项候选列表（工具名/规则名，供「快速过滤 + 勾选」）
  toolOptions: { type: Array, default: () => [] },
  ruleOptions: { type: Array, default: () => [] },
  userOptions: { type: Array, default: () => [] },
  recentWorkDirs: { type: Array, default: () => [] },
  currentNodeId: { type: String, default: '' },
  // 目录选择对话框是否已打开：打开时 Enter 应交给目录对话框处理，不能触发创建
  dirDialogOpen: { type: Boolean, default: false }
})

const emit = defineEmits([
  'update:nodeId',
  'update:agentType',
  'update:agentName',
  'update:modelGroup',
  'update:proxyNode',
  'update:workDir',
  'update:codeAgentWorktree',
  'update:quickMode',
  'update:restoreSession',
  'update:noInteractionMode',
  'update:taskDescription',
  'update:accessAclRead',
  'update:accessAclInteract',
  'update:systemPrompt',
  'update:toolAllow',
  'update:toolDeny',
  'update:ruleAllow',
  'update:ruleDeny',
  'cancel',
  'create',
  'selectDir'
])

// Agent 名称输入框引用：打开弹窗时自动聚焦
const nameInput = ref(null)

// 任务描述输入框引用：打开弹窗时优先聚焦（需求输入为视觉重点）
const taskInput = ref(null)

// 弹窗容器引用：仅响应来自弹窗内部的回车，避免误触（如目录选择对话框打开时按回车直接创建）
const modalEl = ref(null)

// 按当前节点过滤最近使用的工作目录
const filteredRecentWorkDirs = computed(() => {
  if (!props.currentNodeId) return []
  return (props.recentWorkDirs || []).filter(d => d && d.nodeId === props.currentNodeId)
})

// 工作目录可编辑下拉：展开状态、容器引用与键盘高亮项
const workDirDropdownOpen = ref(false)
const workDirComboEl = ref(null)
const activeIndex = ref(-1)

// 按输入内容从历史工作目录中筛选（不区分大小写，匹配路径任意位置）
const workDirOptions = computed(() => {
  const q = (props.workDir || '').trim().toLowerCase()
  if (!q) return filteredRecentWorkDirs.value
  return filteredRecentWorkDirs.value.filter(d => (d.path || '').toLowerCase().includes(q))
})

function onWorkDirInput(event) {
  emit('update:workDir', event.target.value)
  activeIndex.value = -1
  workDirDropdownOpen.value = true
}

function onWorkDirFocus() {
  workDirDropdownOpen.value = true
  activeIndex.value = -1
}

function toggleWorkDirDropdown() {
  workDirDropdownOpen.value = !workDirDropdownOpen.value
  activeIndex.value = -1
}

function moveActive(step) {
  if (!workDirDropdownOpen.value) {
    workDirDropdownOpen.value = true
    return
  }
  const len = workDirOptions.value.length
  if (len === 0) return
  activeIndex.value = (activeIndex.value + step + len) % len
}

// 工作目录下拉内按 Enter：只回填选中的历史目录并收起下拉，绝不触发创建。
// 注意：下拉展开时即使没有高亮项，Enter 也只用于收起下拉，不能冒泡到 document 的
// handleKeydown（否则会被误判为「创建 Agent」）。
function onWorkDirEnter(event) {
  event?.stopPropagation?.()
  if (!workDirDropdownOpen.value) return
  const opt = workDirOptions.value[activeIndex.value]
  if (opt) selectWorkDir(opt.path)
  else workDirDropdownOpen.value = false
}

function selectWorkDir(path) {
  emit('update:workDir', path)
  workDirDropdownOpen.value = false
  activeIndex.value = -1
}

// 点击下拉外部时收起
function handleDocClick(event) {
  if (workDirComboEl.value && !workDirComboEl.value.contains(event.target)) {
    workDirDropdownOpen.value = false
    activeIndex.value = -1
  }
}

function toggleAclRead(userId, event) {
  const current = [...props.accessAclRead]
  if (event.target.checked) {
    if (!current.includes(userId)) current.push(userId)
  } else {
    const idx = current.indexOf(userId)
    if (idx > -1) current.splice(idx, 1)
  }
  emit('update:accessAclRead', current)
}

function toggleAclInteract(userId, event) {
  const current = [...props.accessAclInteract]
  if (event.target.checked) {
    if (!current.includes(userId)) current.push(userId)
  } else {
    const idx = current.indexOf(userId)
    if (idx > -1) current.splice(idx, 1)
  }
  emit('update:accessAclInteract', current)
}

// ---- 高级选项：工具/规则白黑名单的「快速过滤 + 勾选」 ----
// 四个字段共用一套逻辑：勾选结果仍以逗号分隔字符串 emit（与父级/后端契约一致）。
const filterFields = [
  { prop: 'toolAllow', label: '工具白名单（勾选即只保留；不勾选则全部可用）', placeholder: '快速过滤工具...', emptyHint: '无可用工具', noMatchHint: '无匹配工具' },
  { prop: 'toolDeny', label: '工具黑名单（勾选即从结果中剔除）', placeholder: '快速过滤工具...', emptyHint: '无可用工具', noMatchHint: '无匹配工具' },
  { prop: 'ruleAllow', label: '规则白名单（勾选即只加载；不勾选则按默认）', placeholder: '快速过滤规则...', emptyHint: '无可用规则', noMatchHint: '无匹配规则' },
  { prop: 'ruleDeny', label: '规则黑名单（勾选即从结果中剔除）', placeholder: '快速过滤规则...', emptyHint: '无可用规则', noMatchHint: '无匹配规则' }
]
// 每个字段的快速过滤关键词
const filterKeywords = ref({ toolAllow: '', toolDeny: '', ruleAllow: '', ruleDeny: '' })
// 把 props 上的逗号分隔字符串解析为已选名称数组（去重、去空白）
function parseFilterValue(value) {
  const seen = new Set()
  const result = []
  for (const part of String(value || '').split(',')) {
    const name = part.trim()
    if (name && !seen.has(name)) {
      seen.add(name)
      result.push(name)
    }
  }
  return result
}
// 候选视图：候选列表按关键词过滤（名称子串、不区分大小写），并带上勾选状态；
// 已选但不在候选列表中的值（如插件预填/候选未加载）也一并展示，便于取消勾选。
function filterCandidates(prop) {
  const options = prop.startsWith('rule') ? props.ruleOptions : props.toolOptions
  const picked = parseFilterValue(props[prop])
  const pickedSet = new Set(picked)
  const kw = String(filterKeywords.value[prop] || '').trim().toLowerCase()
  const names = []
  const seen = new Set()
  for (const name of options || []) {
    if (typeof name !== 'string' || !name || seen.has(name)) continue
    seen.add(name)
    names.push(name)
  }
  for (const name of picked) {
    if (!seen.has(name)) {
      seen.add(name)
      names.push(name)
    }
  }
  return names
    .filter(name => !kw || name.toLowerCase().includes(kw))
    .map(name => ({ name, checked: pickedSet.has(name) }))
}
// 勾选/取消勾选：写回逗号分隔字符串（保持已选顺序，新勾选的追加到末尾）
function toggleFilterValue(prop, name, checked) {
  const picked = parseFilterValue(props[prop])
  const idx = picked.indexOf(name)
  if (checked && idx === -1) picked.push(name)
  if (!checked && idx > -1) picked.splice(idx, 1)
  emit(`update:${prop}`, picked.join(','))
}
// 纯键盘支持：在输入框（非多行 textarea）内按 Enter 提交创建，Esc 关闭（父级全局 Esc 兜底）
function handleKeydown(event) {
  if (!props.visible) return
  // 目录选择对话框打开时，Enter 应交给目录对话框处理（选择/进入目录），不能触发创建
  if (props.dirDialogOpen) return
  if (event.key === 'Enter') {
    // 仅响应来自本弹窗内部的回车；焦点在弹窗之外（如目录选择对话框）时不提交，
    // 避免「选择目录后按回车确认」被误判为「创建 Agent」
    if (modalEl.value && !modalEl.value.contains(event.target)) return
    const tag = event.target?.tagName?.toLowerCase()
    // textarea 内 Enter 用于换行，不拦截；按钮聚焦时浏览器原生处理
    if (tag === 'textarea' || tag === 'button' || tag === 'select') return
    // 勾选框内 Enter 用于切换勾选，不触发创建
    if (tag === 'input' && event.target?.type === 'checkbox') return
    if (props.noNodeAccess || !props.workDir.trim()) return
    event.preventDefault()
    emit('create')
  }
}

watch(
  () => props.visible,
  (val) => {
    if (val) {
      document.addEventListener('keydown', handleKeydown)
      document.addEventListener('mousedown', handleDocClick)
      // 打开弹窗时自动聚焦任务描述输入框，突出需求输入
      nextTick(() => (taskInput.value || nameInput.value)?.focus())
    } else {
      document.removeEventListener('keydown', handleKeydown)
      document.removeEventListener('mousedown', handleDocClick)
      workDirDropdownOpen.value = false
    }
  }
)

onUnmounted(() => {
  document.removeEventListener('keydown', handleKeydown)
  document.removeEventListener('mousedown', handleDocClick)
})
</script>

<style scoped>
/* 历史工作目录样式 */
.recent-dirs-section {
  margin-top: 8px;
}
.recent-dirs-title {
  font-size: 0.85em;
  color: var(--color-text-secondary, #8ba3b8);
  margin-bottom: 6px;
  font-weight: 500;
}
.recent-dirs-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.recent-dir-tag {
  display: inline-block;
  padding: 4px 8px;
  background-color: var(--color-bg-tertiary, #16263a);
  border-radius: 4px;
  font-size: 0.85em;
  color: var(--color-text-primary, #d6e4f0);
  cursor: pointer;
  transition: all 0.2s;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.recent-dir-tag:hover {
  background-color: var(--color-primary, var(--color-accent));
  color: white;
}

/* ACL配置区样式 */
.acl-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.acl-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.acl-label {
  font-size: 0.85em;
  color: var(--color-text-secondary, #8ba3b8);
  font-weight: 500;
}
.acl-user-list {
  max-height: 150px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px 0;
}
.acl-user-list .checkbox-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 0.9em;
  cursor: pointer;
}
.acl-user-list .checkbox-label input[type="checkbox"] {
  margin: 0;
  cursor: pointer;
}

/* 模态框遮罩层 */
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: var(--color-overlay);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 3000;
  padding: 20px;
}

/* 模态框基础样式 */
.modal-overlay .modal {
  background: var(--color-bg-modal);
  border: 1px solid var(--color-border-subtle);
  border-radius: 14px;
  padding: 28px;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55), 0 0 0 1px color-mix(in srgb, var(--color-accent) 6%, transparent),
    inset 0 1px 0 rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.modal-overlay .modal.create-agent-modal {
  max-width: min(80vw, 1440px) !important;
  width: min(80vw, 1440px);
  max-height: calc(var(--app-height, 100vh) - 40px);
  overflow-y: auto;
}

.create-agent-modal h2 {
  margin: 0 0 20px 0;
  font-size: 18px;
  color: var(--color-text-primary);
}

/* 表单容器：纵向排列三块 */
.create-agent-modal .create-agent-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 第一行：节点 / 工作目录 / 模型组 / Agent 类型 横排（工作目录更宽） */
.create-agent-modal .create-agent-top-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.5fr) minmax(0, 1.15fr) minmax(0, 1.2fr);
  gap: 14px;
  align-items: start;
}

/* 行内表单项：标签在左、控件在右，同一行 */
.create-agent-modal .create-agent-top-row > .form-group,
.create-agent-modal .create-agent-bottom-row > .form-group {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.create-agent-modal .create-agent-top-row > .form-group > label,
.create-agent-modal .create-agent-bottom-row > .form-group > label {
  flex: 0 0 auto;
  margin: 0;
  white-space: nowrap;
}

.create-agent-modal .create-agent-top-row > .form-group > .form-control,
.create-agent-modal .create-agent-top-row > .form-group > .input-with-button,
.create-agent-modal .create-agent-bottom-row > .form-group > .form-control {
  flex: 1 1 auto;
  min-width: 0;
  width: auto;
}

/* 底部行：其余选项一行排开（名称/代理节点更宽，开关紧凑） */
.create-agent-modal .create-agent-bottom-row {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 1.4fr) repeat(4, minmax(0, 1.25fr));
  gap: 10px;
  align-items: start;
}

.create-agent-modal .create-agent-name-group {
  grid-column: span 1;
}

/* 角色提示（插件预填角色时显示） */
.create-agent-modal .create-agent-role-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--tile-radius-xs);
  background: var(--color-bg-tertiary);
  border: 1px solid var(--color-border-subtle);
  font-size: 13px;
}
.create-agent-modal .create-agent-role-hint > label {
  margin: 0;
  color: var(--color-text-secondary);
}
.create-agent-modal .create-agent-role-hint .role-hint-text {
  color: var(--color-text-primary);
  font-weight: 600;
}
.create-agent-modal .create-agent-role-hint .role-hint-id {
  color: var(--color-text-tertiary);
  font-weight: 400;
}
/* 中间需求输入区：视觉重点 */
.create-agent-modal .create-agent-task-group {
  margin-bottom: 0;
}

.create-agent-modal .create-agent-task-input {
  min-height: 150px;
  padding: 16px 18px;
  font-size: 15px;
  line-height: 1.6;
  resize: vertical;
  border-radius: var(--tile-radius);
  border: 1px solid var(--color-border-subtle);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--color-accent) 10%, transparent),
    0 8px 24px rgba(0, 0, 0, 0.18);
}

.create-agent-modal .create-agent-task-input:focus {
  border-color: var(--color-accent);
  box-shadow: 0 0 0 2px var(--color-accent-subtle),
    0 0 18px color-mix(in srgb, var(--color-accent) 22%, transparent);
}

/* 高级选项折叠区 */
.create-agent-modal .create-agent-advanced {
  border-top: 1px solid var(--color-border-subtle);
  padding-top: 12px;
}
.create-agent-modal .create-agent-advanced summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-secondary);
  user-select: none;
}
.create-agent-modal .create-agent-advanced .advanced-section {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.create-agent-modal .create-agent-advanced .advanced-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.create-agent-modal .create-agent-advanced .advanced-label {
  font-size: 0.85em;
  color: var(--color-text-secondary, #8ba3b8);
  font-weight: 500;
}
.create-agent-modal .create-agent-advanced .advanced-textarea {
  resize: vertical;
  min-height: 80px;
}
.create-agent-modal .create-agent-advanced .advanced-quick-filter {
  font-size: 12px;
}
.create-agent-modal .create-agent-advanced .advanced-check-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 4px 8px;
  max-height: 160px;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: 4px;
  background: var(--color-bg-primary, #060911);
}
.create-agent-modal .create-agent-advanced .advanced-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  font-size: 12px;
  color: var(--color-text-primary, #d6e4f0);
  cursor: pointer;
}
.create-agent-modal .create-agent-advanced .advanced-check input[type="checkbox"] {
  flex-shrink: 0;
  width: 13px;
  height: 13px;
  margin: 0;
  accent-color: var(--color-accent, #20c8ff);
  cursor: pointer;
}
.create-agent-modal .create-agent-advanced .advanced-check span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.create-agent-modal .create-agent-advanced .advanced-hint {
  grid-column: 1 / -1;
  font-size: 12px;
  color: var(--color-text-secondary, #8ba3b8);
}
/* 访问控制折叠区 */
.create-agent-modal .create-agent-acl {
  border-top: 1px solid var(--color-border-subtle);
  padding-top: 12px;
}

.create-agent-modal .create-agent-acl summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-secondary);
  user-select: none;
}

.create-agent-modal .create-agent-acl .acl-section {
  margin-top: 12px;
}

/* 平板及以下：顶部/底部行改为两列 */
@media (max-width: 1023px) {
  .modal-overlay .modal.create-agent-modal {
    width: 90%;
    max-width: 900px !important;
  }

  .create-agent-modal .create-agent-top-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .create-agent-modal .create-agent-bottom-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

/* 移动端：单列布局 */
@media (max-width: 768px) {
  .modal-overlay .modal.create-agent-modal {
    width: 100%;
    max-width: 100% !important;
  }

  .create-agent-modal .create-agent-top-row,
  .create-agent-modal .create-agent-bottom-row {
    grid-template-columns: 1fr;
  }
}

.create-agent-modal .form-control {
  width: 100%;
  padding: 7px 10px;
  background: var(--color-bg-tertiary);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius-xs);
  color: var(--color-text-primary);
  font-size: 13px;
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
}

.create-agent-modal .form-control:focus {
  outline: none;
  border-color: var(--color-accent);
  background: var(--color-bg-tertiary);
  box-shadow: 0 0 0 2px var(--color-accent-subtle),
    0 0 12px color-mix(in srgb, var(--color-accent) 20%, transparent);
}

.create-agent-modal select.form-control option {
  background: var(--color-bg-secondary);
  color: var(--color-text-primary);
}

.create-agent-modal .modal-actions {
  display: flex;
  gap: 10px;
  margin-top: 20px;
}

.create-agent-modal .btn {
  flex: 1;
  padding: 10px;
  border-radius: 6px;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  border: none;
}

.create-agent-modal .btn.secondary {
  background: var(--color-bg-tertiary);
  color: var(--color-text-primary);
  border: 1px solid var(--color-border-subtle);
}

.create-agent-modal .btn.secondary:hover {
  background: var(--color-bg-hover);
  border-color: var(--color-accent);
}

.create-agent-modal .btn.primary {
  background: linear-gradient(135deg, #0a3a5c 0%, var(--color-accent) 100%);
  color: #060911;
  font-weight: 600;
  border: 1px solid color-mix(in srgb, var(--color-accent) 30%, transparent);
  box-shadow: 0 4px 12px rgba(0, 120, 190, 0.25);
  transition: all 0.2s ease;
}

.create-agent-modal .btn.primary:hover {
  transform: translateY(-1px);
  box-shadow: 0 4px 16px color-mix(in srgb, var(--color-accent) 35%, transparent);
}

.create-agent-modal .btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
  transform: none !important;
}

/* 错误消息样式 */
.error-message {
  margin-top: 16px;
  padding: 12px 16px;
  background: rgba(255, 60, 72, 0.1);
  border: 1px solid var(--color-error);
  border-radius: var(--tile-radius);
  color: var(--color-error);
  font-size: 14px;
  line-height: 1.5;
  white-space: pre-line;
}

/* 单选框组样式 */
.create-agent-modal .radio-group {
  display: flex;
  flex-direction: row;
  gap: 8px;
}

.create-agent-modal .radio-label {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  padding: 7px 9px;
  background: var(--color-bg-secondary);
  border: none;
  border-radius: var(--tile-radius);
  cursor: pointer;
}

.create-agent-modal .radio-label:hover {
  background: var(--color-bg-primary);
  border-color: var(--color-border-subtle);
  transform: translateY(-1px);
}

.create-agent-modal .radio-label:has(input:checked) {
  background: var(--color-accent-subtle);
  border-color: var(--color-accent);
}

/* 原生 radio 隐藏，仅保留可访问性与键盘焦点 */
.create-agent-modal .radio-label input[type="radio"] {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
  margin: 0;
  padding: 0;
  pointer-events: none;
}

/* 自绘圆点：直径 9px，略小于 13px 文字 */
.create-agent-modal .radio-dot {
  flex: 0 0 auto;
  box-sizing: border-box;
  width: 9px;
  height: 9px;
  border: 1.5px solid var(--color-border-subtle);
  border-radius: 50%;
  background: var(--color-bg-primary);
  position: relative;
  line-height: 0;
}

.create-agent-modal .radio-label:hover .radio-dot {
  border-color: var(--color-accent);
}

.create-agent-modal .radio-label:has(input:checked) .radio-dot {
  border-color: var(--color-accent);
  background: var(--color-accent-subtle);
}

.create-agent-modal .radio-label:has(input:checked) .radio-dot::before {
  content: '';
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  width: 4px;
  height: 4px;
  background: var(--color-accent);
  border-radius: 50%;
}

.create-agent-modal .radio-label:has(input:focus-visible) .radio-dot {
  box-shadow: 0 0 0 2px var(--color-accent-subtle);
}

.create-agent-modal .radio-text {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.create-agent-modal .radio-desc {
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.4;
}

/* 表单帮助文字样式 */
.form-help {
  display: block;
  margin: 0;
  padding: 0;
  font-size: 12px;
  color: var(--color-text-secondary);
}

/* 表单组样式 */
.form-group {
  margin-bottom: 0;
}

.form-group label {
  display: block;
  margin-bottom: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
  letter-spacing: 0.01em;
}

/* 输入框带按钮样式 */
.input-with-button {
  display: flex;
  gap: 10px;
}

.input-with-button .form-control {
  flex: 1;
  width: auto;
}

/* 工作目录：可编辑下拉（combobox） */
.combo-field {
  position: relative;
  flex: 1;
  min-width: 0;
}

.combo-field .form-control {
  width: 100%;
  padding-right: 30px;
}

.combo-toggle {
  position: absolute;
  top: 0;
  right: 0;
  height: 100%;
  width: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: none;
  cursor: pointer;
  color: var(--color-text-secondary);
}

.combo-caret {
  width: 0;
  height: 0;
  border-left: 4px solid transparent;
  border-right: 4px solid transparent;
  border-top: 5px solid currentColor;
}

.combo-dropdown {
  position: absolute;
  z-index: 20;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  max-height: 220px;
  overflow-y: auto;
  margin: 0;
  padding: 4px;
  list-style: none;
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius-xs);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
}

.combo-option {
  padding: 7px 10px;
  font-size: 13px;
  color: var(--color-text-primary);
  border-radius: 4px;
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.combo-option:hover,
.combo-option.active {
  background: var(--color-accent-subtle);
  color: var(--color-accent);
}

.combo-empty {
  padding: 8px 10px;
  font-size: 12px;
  color: var(--color-text-secondary);
  text-align: center;
}

.select-dir-btn {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  padding: 0;
  align-self: stretch;
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius-xs);
  cursor: pointer;
  transition: all 0.2s ease;
}

.select-dir-btn:hover {
  color: var(--color-accent);
  border-color: var(--color-accent);
}

/* Toggle 开关样式 */
.toggle-wrapper {
  display: flex !important;
  flex-direction: row !important;
  align-items: center !important;
  justify-content: center !important;
  gap: 6px;
  padding: 7px 6px;
  min-height: 34px;
  background: var(--color-bg-secondary);
  border: none;
  outline: none;
  outline-offset: -1px;
  border-radius: var(--tile-radius-sm);
  box-shadow: var(--tile-shadow);
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}

.toggle-wrapper:hover {
  border-color: var(--color-accent);
  outline-color: var(--color-accent);
}

.toggle-wrapper:active {
  transform: scale(0.98);
}

.toggle-switch {
  position: relative;
  display: block;
  width: 36px;
  height: 21px;
  flex-shrink: 0;
  cursor: pointer;
  margin: 0;
  padding: 0;
  line-height: 0;
}

.toggle-input {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
}

.toggle-slider {
  position: absolute;
  cursor: pointer;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-color: var(--color-bg-secondary);
  border: none;
  box-shadow: var(--tile-shadow);
  border-radius: var(--tile-radius-sm);
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  outline: none;
  outline-offset: -1px;
}

.toggle-slider:before {
  position: absolute;
  content: "";
  height: 15px;
  width: 15px;
  left: 3px;
  bottom: 3px;
  background-color: var(--color-text-primary);

  border-radius: 50%;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  box-shadow: var(--tile-shadow);
  border: none;
}

.toggle-input:checked + .toggle-slider {
  background: linear-gradient(135deg, var(--color-accent) 0%, var(--color-accent-dark) 100%);
  border-color: var(--color-accent);
  box-shadow: var(--tile-shadow);
  outline-color: var(--color-accent);
}

.toggle-input:checked + .toggle-slider:before {
  transform: translateX(15px);
  background-color: var(--color-text-primary);
  box-shadow: var(--tile-shadow);
  border-color: var(--color-accent);
}

.toggle-switch:hover .toggle-slider:before {
  background-color: var(--color-text-primary);
}

.toggle-switch:active .toggle-slider {
  transform: scale(0.95);
}

.toggle-switch:active .toggle-slider:before {
  transform: translateX(15px) scale(0.95);
}

.toggle-input:disabled + .toggle-slider {
  opacity: 0.5;
  cursor: not-allowed;
}

.toggle-info {
  flex: 0 0 auto !important;
  display: flex !important;
  flex-direction: row !important;
  align-items: center !important;
  justify-content: center !important;
  gap: 2px;
  min-width: 0;
  overflow: hidden;
}

.toggle-label-text {
  display: block;
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-primary);
  letter-spacing: -0.01em;
  line-height: 1.25;
  margin: 0;
  padding: 0;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
