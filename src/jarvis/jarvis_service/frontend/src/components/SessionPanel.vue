<template>
  <div class="session-panel" :class="{ 'active': active, 'session-panel-embedded': embedded, 'session-panel-dragging': interaction?.active }" :style="panelStyle" @click="handlePanelClick" @mousedown="trackTextSelection" @contextmenu="handlePanelContextMenu">
    <!-- 空白占位 -->
    <div v-if="!agent" class="session-panel-empty">
      <div class="empty-icon">▦</div>
      <div class="empty-text">点击左侧 Agent 在此打开</div>
      <button class="empty-close-btn" tabindex="-1" @mousedown.prevent @click.stop="$emit('close-panel')" title="关闭面板">✕</button>
    </div>

    <!-- 有 Agent 的会话 -->
    <template v-else>
      <!-- 会话头部 -->
      <div class="session-panel-header" @mousedown="!embedded && $emit('startMove', $event)">
        <span class="session-agent-name">{{ agent.name || agent.agent_id }}</span>
        <!-- 运行配置汇总：节点 / 模型组 / 代理节点（Issue #200） -->
        <span class="session-meta-tags" v-if="hasMetaInfo">
          <span class="session-meta-tag session-meta-tag-node" v-if="agent.node_id" title="运行节点">
            <span class="session-meta-label">节点</span>{{ getNodeDisplayName ? getNodeDisplayName(agent.node_id) : (agent.node_id || '') }}
          </span>
          <span class="session-meta-tag session-meta-tag-model" v-if="agent.llm_group" title="模型组">
            <span class="session-meta-label">模型</span>{{ agent.llm_group }}
          </span>
          <span class="session-meta-tag session-meta-tag-proxy" v-if="agent.proxy_node" title="代理节点">
            <span class="session-meta-label">代理</span>{{ getNodeDisplayName ? getNodeDisplayName(agent.proxy_node) : agent.proxy_node }}
          </span>
          <span class="session-meta-tag session-meta-tag-dir" v-if="agent.working_dir" title="工作目录">
            <span class="session-meta-label">目录</span>{{ agent.working_dir }}
          </span>
        </span>
        <span class="session-agent-status" :class="getStatusClass(agent)">{{ getStatusLabel(agent) }}</span>
        <!-- 操作图标已迁移至 Ctrl+P 命令面板「当前 Agent」组 -->
        <div class="session-header-actions">
          <button class="session-collapse-all-btn" tabindex="-1" @mousedown.prevent @click.stop="expandAll" title="展开全部消息" aria-label="展开全部消息">
            <svg class="collapse-all-icon" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M7 15l5 5 5-5"></path>
              <path d="M7 9l5-5 5 5"></path>
            </svg>
            <span class="collapse-all-label">全部展开</span>
          </button>
          <button class="session-collapse-all-btn" tabindex="-1" @mousedown.prevent @click.stop="collapseAll" title="折叠全部消息" aria-label="折叠全部消息">
            <svg class="collapse-all-icon" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M7 20l5-5 5 5"></path>
              <path d="M7 4l5 5 5-5"></path>
            </svg>
            <span class="collapse-all-label">全部折叠</span>
          </button>
          <button class="session-close-panel-btn" tabindex="-1" @mousedown.prevent @click.stop="$emit('close-panel')" title="关闭面板">✕</button>
        </div>
      </div>

      <!-- 消息过滤栏（纯前端）：类型 / 关键词（支持通配符 * ?）/ 时间范围，多条件组合 -->
      <div class="message-filter-bar">
        <button
          class="message-filter-toggle"
          :class="{ 'has-filter': filterActive }"
          tabindex="-1"
          @mousedown.prevent
          @click.stop="filterPanelOpen = !filterPanelOpen"
          :title="filterActive ? '过滤已生效，点击编辑' : '过滤消息'"
        >
          <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"></polygon>
          </svg>
          <span class="message-filter-toggle-label">过滤</span>
          <span class="message-filter-count" v-if="filterActive">{{ filteredMessages.length }}/{{ messages.length }}</span>
        </button>
        <button
          v-if="filterActive"
          class="message-filter-clear"
          tabindex="-1"
          @mousedown.prevent
          @click.stop="resetFilter"
          title="清除过滤条件"
        >清除</button>
        <button
          class="message-filter-export"
          tabindex="-1"
          @mousedown.prevent
          @click.stop="exportMarkdown"
          :title="filterActive ? '导出过滤后的消息为 Markdown' : '导出全部消息为 Markdown'"
        >
          <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
            <polyline points="7 10 12 15 17 10"></polyline>
            <line x1="12" y1="15" x2="12" y2="3"></line>
          </svg>
          <span>导出 MD</span>
        </button>
      </div>
      <div class="message-filter-panel" v-if="filterPanelOpen">
        <div class="message-filter-row">
          <label class="message-filter-label">类型</label>
          <div class="message-filter-types">
            <label v-for="opt in filterTypeOptions" :key="opt.value" class="message-filter-type-chip" :class="{ 'checked': filterTypes.includes(opt.value) }">
              <input type="checkbox" :value="opt.value" v-model="filterTypes" />
              <span>{{ opt.label }}</span>
            </label>
          </div>
        </div>
        <div class="message-filter-row">
          <label class="message-filter-label">关键词</label>
          <input
            class="message-filter-input"
            type="text"
            v-model="filterKeyword"
            placeholder="支持通配符 * 和 ?，如 error*、*timeout*"
            @keydown.enter.stop
          />
        </div>
        <div class="message-filter-row">
          <label class="message-filter-label">时间</label>
          <div class="message-filter-time">
            <input class="message-filter-input" type="datetime-local" v-model="filterTimeFrom" title="起始时间" />
            <span class="message-filter-time-sep">~</span>
            <input class="message-filter-input" type="datetime-local" v-model="filterTimeTo" title="结束时间" />
          </div>
        </div>
        <div class="message-filter-actions">
          <span class="message-filter-hint">多条件同时生效（AND）</span>
          <button class="message-filter-reset" tabindex="-1" @mousedown.prevent @click.stop="resetFilter">重置</button>
          <button class="message-filter-apply" tabindex="-1" @mousedown.prevent @click.stop="filterPanelOpen = false">完成</button>
        </div>
      </div>

      <!-- 消息列表 -->
      <div class="messages" :ref="el => setOutputListRef(el)">
        <div v-if="filterActive && filteredMessages.length === 0" class="message-filter-empty">没有符合过滤条件的消息</div>
        <article v-for="entry in displayMessages" :key="entry.item._stableId || entry.index" class="message" :class="[`message-${entry.item.output_type?.toLowerCase()}`, { 'message-collapsed': !isExpanded(entry.item, entry.index) }]">
          <!-- 折叠栏：类型标签 + 单行摘要 + 展开/折叠按钮（始终显示） -->
          <div class="message-collapse-bar" @click="toggleMessage(entry.item, entry.index)">
            <span class="message-type-tag">{{ messageTypeLabel(entry.item) }}</span>
            <span class="message-collapse-time" v-show="!isExpanded(entry.item, entry.index) && entry.item.timestamp">{{ formatMessageTime(entry.item.timestamp) }}</span>
            <span class="message-preview" v-show="!isExpanded(entry.item, entry.index)">{{ messagePreview(entry.item) }}</span>
            <span class="message-bar-spacer" v-show="isExpanded(entry.item, entry.index)"></span>
            <button class="icon-btn copy-message-btn" @click.stop="copyToClipboard(entry.item.text, entry.index)" title="复制到剪贴板" v-if="entry.item.text">
              <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
              </svg>
            </button>
            <button class="icon-btn export-message-btn" @click.stop="exportMessageAsImage(entry.item, entry.index, $event)" title="导出为图片" v-if="entry.item.text">
              <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect>
                <circle cx="8.5" cy="8.5" r="1.5"></circle>
                <path d="M21 15l-5-5L5 21"></path>
              </svg>
            </button>
            <button class="message-collapse-btn" tabindex="-1" @click.stop="toggleMessage(entry.item, entry.index)" :title="isExpanded(entry.item, entry.index) ? '折叠此消息' : '展开此消息'">
              {{ isExpanded(entry.item, entry.index) ? '▲' : '▼' }}
            </button>
          </div>
          <div class="message-content" v-show="isExpanded(entry.item, entry.index)">
            <div class="message-body markdown-content" v-html="entry.item.html" @click="onMessageBodyClick"></div>
            <!-- 流式输出打字机光标（宠物缩略图） -->
            <span v-if="entry.item.isStreaming && entry.item.output_type === 'STREAM'" class="stream-caret" aria-hidden="true">
              <span class="stream-caret-pet">
                <span class="stream-caret-ear l"></span>
                <span class="stream-caret-ear r"></span>
                <span class="stream-caret-eye l"></span>
                <span class="stream-caret-eye r"></span>
              </span>
            </span>
            <div class="message-meta" v-if="entry.item.agent_name || entry.item.timestamp || entry.item.non_interactive || entry.item.agent_list">
              <span class="message-agent" v-if="entry.item.agent_name">{{ entry.item.agent_name }}</span>
              <span class="message-separator" v-if="entry.item.agent_name && entry.item.agent_list"> · </span>
              <span class="message-agent-list" v-if="entry.item.agent_list" title="当前进程内的 Agent 链">{{ entry.item.agent_list }}</span>
              <span class="message-separator" v-if="(entry.item.agent_name || entry.item.agent_list) && entry.item.timestamp"> · </span>
              <span class="message-time" v-if="entry.item.timestamp">{{ formatMessageTime(entry.item.timestamp) }}</span>
              <span class="message-separator" v-if="(entry.item.agent_name || entry.item.agent_list || entry.item.timestamp) && (entry.item.non_interactive !== undefined)"> · </span>
              <span class="message-silent" v-if="entry.item.non_interactive === true" title="静默模式" v-html="SESSION_ICONS.muted"></span>
              <span class="message-silent" v-if="entry.item.non_interactive === false" title="交互模式" v-html="SESSION_ICONS.speaker"></span>
              <button
                v-if="ttsSupported && entry.item.text"
                class="message-speak-btn"
                :class="{ 'speaking': isSpeaking(entry.item) }"
                @click.stop="toggleSpeak(entry.item)"
                :title="isSpeaking(entry.item) ? '停止朗读' : '朗读此消息'"
              ><span v-html="isSpeaking(entry.item) ? '⏹' : SESSION_ICONS.speaker"></span></button>
            </div>
          </div>
          <!-- 终端嵌入：suppressTerminal 为真时（该 panel 已被编辑器主区域承载）不渲染，
               避免同一 execution 出现两个 xterm host 互相争抢导致反复销毁重建 -->
          <div v-if="!suppressTerminal && entry.item.output_type === 'execution' && entry.item.execution_id && !entry.item.is_finished && !entry.item.terminal_content" class="terminal-wrapper" :class="{ 'message-hidden': !isExpanded(entry.item, entry.index) }">
            <div :ref="el => setTerminalRef(entry.item.execution_id, el, entry.item.agent_id)" class="terminal-host"></div>
          </div>
          <!-- 终端内容（历史记录）：仅在没有 xterm 实例时渲染（已结束，或运行中但 terminal_content 已落盘），
               避免与上方 xterm 分支同时显示；terminal_content 缺失时回退用 execution_chunks 拼接，
               避免刷新后落盘数据不完整导致整块不渲染 -->
          <div v-if="entry.item.output_type === 'execution' && showTerminalHistory(entry.item)" class="terminal-history" :class="{ 'message-hidden': !isExpanded(entry.item, entry.index) }" :style="getTerminalStyle(getTerminalHistoryText(entry.item))">
            <div class="terminal-history-header">Terminal Output ({{ entry.item.execution_id }})</div>
            <pre class="terminal-history-content">{{ getTerminalHistoryText(entry.item) }}</pre>
          </div>
        </article>
      </div>

      <!-- 调整大小手柄 -->
      <div
        v-for="direction in resizeDirections"
        :key="direction"
        :class="['session-resize-handle', `session-resize-${direction}`]"
        @mousedown="$emit('startResize', $event, direction)"
      ></div>

      <!-- 内嵌确认区域 -->
      <div v-if="confirmData" class="panel-confirm-bar">
        <div class="panel-confirm-message">{{ confirmData.message }}</div>
        <div class="panel-confirm-actions">
          <button class="panel-confirm-btn panel-confirm-no" :class="{ 'default': confirmData.defaultConfirm === false }" :style="{ order: confirmData.defaultConfirm === false ? 2 : 1 }" @click="$emit('cancel-confirm')">取消</button>
          <button class="panel-confirm-btn panel-confirm-yes" :class="{ 'default': confirmData.defaultConfirm !== false }" :style="{ order: confirmData.defaultConfirm !== false ? 2 : 1 }" @click="$emit('confirm')">确认</button>
        </div>
      </div>

      <!-- 输入区 -->
      <div class="input-area" :class="{ 'collapsed': inputCollapsed }">
        <div class="input-toggle-bar" @click="inputCollapsed = !inputCollapsed" :title="inputCollapsed ? '展开输入框' : '折叠输入框'">
          <!-- Agent 运行中进度指示器（不随输入框折叠） -->
          <div class="agent-thinking-indicator" v-if="agent?.status === 'running' && (agentStatus?.execution_status ?? 'running') === 'running'">
            <div class="thinking-spinner"></div>
            <span class="thinking-text">Agent 正在执行...</span>
          </div>
          <button class="input-toggle-btn">
            {{ inputCollapsed ? '▲' : '▼' }}
          </button>
        </div>
        <div class="input-wrapper" v-show="!inputCollapsed">
          <!-- 多行输入框 -->
          <textarea
            v-if="inputMode === 'multi'"
            ref="multiInputRef"
            :value="inputText"
            :data-agent-id="agent?.agent_id || ''"
            :placeholder="isInputDisabled ? 'Agent 未运行' : (inputTip || '输入内容 (Ctrl+Enter / Ctrl+D 发送，右Ctrl 语音输入)')"
            :disabled="isInputDisabled"
            @input="$emit('input-change', $event)"
            @keydown="handleInputKeydown($event)"
            @keyup="handleInputKeyup($event)"
            @paste="$emit('paste', $event)"
          ></textarea>

          <!-- 单行输入框 -->
          <input
            v-else
            ref="singleInputRef"
            :value="inputText"
            :data-agent-id="agent?.agent_id || ''"
            :type="isPassword ? 'password' : 'text'"
            :placeholder="isInputDisabled ? 'Agent 未运行' : (inputTip || '输入内容 (Enter 发送)')"
            :disabled="isInputDisabled"
            @input="$emit('input-change', $event)"
            @keydown="handleInputKeydown($event)"
            @keyup="handleInputKeyup($event)"
            @paste="$emit('paste', $event)"
          />
          <!-- 缓冲区指示器 -->
          <div class="buffer-indicator" v-if="hasBufferedInput && (agentStatus?.execution_status ?? 'running') !== 'waiting_multi'" @click="$emit('show-buffer', agent?.agent_id)">
            <span class="buffer-icon" v-html="SESSION_ICONS.buffer"></span>
            <span class="buffer-text">缓冲区有内容</span>
          </div>

          <!-- 操作按钮 -->
          <div class="input-actions">
            <button
              v-if="hasBufferedInput && (agentStatus?.execution_status ?? 'running') !== 'waiting_multi'"
              class="action-btn clear-buffer-btn"
              @click="$emit('clear-buffer')"
              :disabled="isInputDisabled"
              title="清空缓冲区"
            >
              清空
            </button>
            <button
              class="complete-btn"
              @click="$emit('complete')"
              :disabled="isWaitingMultiDisabled"
              title="完成（发送空消息）"
            >
              完成
            </button>
            <button
              class="action-btn completion-btn"
              @click="$emit('open-completions')"
              :disabled="isWaitingMultiDisabled"
              title="插入补全 (@)"
            >
              @
            </button>
            <button
              v-if="asrSupported && !isMobileDevice"
              class="action-btn asr-btn"
              :class="{ 'recording': isRecording }"
              @click="toggleRecord"
              @contextmenu.prevent
              :disabled="isInputDisabled"
              :title="isRecording ? '停止语音输入' : '语音输入'"
            >
              <span v-html="isRecording ? '⏹' : SESSION_ICONS.mic"></span>
            </button>
            <button
              class="send-btn"
              @click="$emit('send')"
              :disabled="isInputDisabled || (!inputText.trim() && (!hasBufferedInput || (agentStatus?.execution_status ?? 'running') === 'waiting_multi'))"
            >
              {{ hasBufferedInput && (agentStatus?.execution_status ?? 'running') !== 'waiting_multi' ? '发送缓冲区' : '发送' }}
            </button>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { exportElementAsImage } from '../utils/exportImage.js'
import { exportMessagesAsMarkdown } from '../utils/exportMarkdown.js'
// 自绘 16x16 stroke 线性 SVG 图标（currentColor 继承主题色），与全局风格一致
const SESSION_ICONS = {
  muted: '<svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 6.5v3h2.5L9 13V3L5 6.5z"/><path d="M11 6.5 13.5 9M13.5 6.5 11 9"/></svg>',
  speaker: '<svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 6.5v3h2.5L9 13V3L5 6.5z"/><path d="M11 6.5a3 3 0 0 1 0 3"/></svg>',
  buffer: '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 1.5h8v13l-1.5-1-1.5 1-1.5-1-1.5 1-1.5-1z"/><path d="M6 5.5h4M6 8h4"/></svg>',
  mic: '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5.5" y="2" width="5" height="8" rx="2.5"/><path d="M3.5 8a4.5 4.5 0 0 0 9 0M8 12.5V14"/></svg>',
}

const props = defineProps({

  agent: { type: Object, default: null },
  messages: { type: Array, default: () => [] },
  inputText: { type: String, default: '' },
  inputMode: { type: String, default: 'multi' },
  inputTip: { type: String, default: '' },
  isPassword: { type: Boolean, default: false },
  isInputDisabled: { type: Boolean, default: true },
  isWaitingMultiDisabled: { type: Boolean, default: true },
  hasBufferedInput: { type: Boolean, default: false },
  agentStatus: { type: Object, default: null },
  active: { type: Boolean, default: false },
  confirmData: { type: Object, default: null },
  embedded: { type: Boolean, default: false },
  interaction: { type: Object, default: null },
  resizeDirections: { type: Array, default: () => [] },
  panelStyle: { type: Object, default: null },
  // 把 node_id / proxy_node 转可读节点名的辅助函数（来自 App.vue，Issue #200）
  getNodeDisplayName: { type: Function, default: null },
  // 该 panel 已被编辑器主区域承载时置为 true：不渲染内嵌 xterm host，
  // 避免与编辑器内的同一 execution 终端争抢 host 元素
  suppressTerminal: { type: Boolean, default: false },
  // 消息默认折叠（仅显示一行摘要）；关闭时消息默认展开。由设置页配置，仅存前端。
  collapseMessagesByDefault: { type: Boolean, default: true },
})

// 是否有可展示的运行配置汇总信息（节点 / 模型组 / 代理节点 / 工作目录，Issue #200）
const hasMetaInfo = computed(() => {
  const a = props.agent
  if (!a) return false
  return Boolean(a.node_id || a.llm_group || a.proxy_node || a.working_dir)
})

const emit = defineEmits([
  'activate', 'close-agent', 'close-panel',
  'send', 'complete', 'open-completions',
  'input-change', 'keydown', 'paste',
  'show-buffer', 'clear-buffer',
  'set-output-list', 'set-terminal-ref', 'save-scroll-top',
  'show-toast',
  'confirm', 'cancel-confirm',
  'startMove', 'startResize',
  'context-menu',
  'open-diff-file',
  // 右键消息中的文件路径：携带 { filePath, event }，由 App 弹出文件路径右键菜单
  'file-link-context-menu',
])

// 消息内容点击委托：对话中嵌入的文件路径点击后，冒泡到 App 由其在编辑器面板打开该文件。
// 两类标记：
//   - data-diff-file-path：diff 标题栏里的文件路径（历史能力）；
//   - data-jarvis-file-path：普通文本消息中被识别出的文件路径（filePathLinks.js 生成）。
// 仅处理带这些标记的元素，其余点击照常冒泡。
function onMessageBodyClick(event) {
  const target = event?.target?.closest?.('[data-diff-file-path], [data-jarvis-file-path]')
  if (!target) return
  const filePath =
    target.getAttribute('data-jarvis-file-path') || target.getAttribute('data-diff-file-path')
  if (!filePath) return
  event.preventDefault()
  event.stopPropagation()
  emit('open-diff-file', filePath)
}

function handlePanelClick() {
  // 浮动模式下不触发 activate（不在 grid 内，激活无意义）
  if (!props.embedded) {
    return
  }
  // 当前已激活的 Panel 不重复触发 activate
  if (props.active) {
    return
  }
  // 若用户正在选中文本，不触发 activate
  const selection = window.getSelection()
  if (selection && selection.toString().trim()) {
    return
  }
  emit('activate')
}

// 面板内右键：选中文字时保留浏览器默认菜单（便于复制），否则交给父组件弹出 Agent 操作菜单
function handlePanelContextMenu(event) {
  // 无 Agent 的空面板不提供操作菜单
  if (!props.agent) return
  // 右键落在消息中的文件路径上：交给 App 弹出「文件路径右键菜单」
  // （内置「在编辑器中打开」+ 插件 file_link_menu_items 条目），
  // 而不是弹出 Agent 操作菜单。
  const linkTarget = event?.target?.closest?.('[data-diff-file-path], [data-jarvis-file-path]')
  const linkPath = linkTarget
    ? (linkTarget.getAttribute('data-jarvis-file-path') || linkTarget.getAttribute('data-diff-file-path'))
    : ''
  if (linkPath) {
    event.preventDefault()
    emit('file-link-context-menu', { filePath: linkPath, event })
    return
  }
  // 选中文字时保留浏览器默认菜单（便于复制）。
  // 注意：必须放在文件路径判断之后——右键点击会先清空选区，
  // 若把选区判断前置，在文件路径上选中文字后右键会误弹原生菜单而非文件路径菜单。
  if (hasActiveTextSelection()) {
    return
  }
  event.preventDefault()
  emit('context-menu', event)
}

const outputListRef = ref(null)
const inputCollapsed = ref(false)
const multiInputRef = ref(null)
const singleInputRef = ref(null)

// 判断当前焦点是否允许被本面板输入框接管：
// 无焦点(body)、焦点已在本面板输入框内、或焦点在页面其他非输入控件上时才允许，
// 避免轮询刷新状态时抢走用户正在使用的输入框（如命令面板搜索框）焦点。
function canStealFocus() {
  // 有模态弹窗打开时，用户正在弹窗内操作，不抢焦点
  if (hasVisibleModalOverlay()) return false
  // 用户正在选中文本时，不抢焦点：
  // 选中文本不会改变 document.activeElement（通常仍是 body），
  // 若此时聚焦输入框会清空选区，导致用户来不及复制。
  if (hasActiveTextSelection()) return false
  const active = document.activeElement
  if (!active || active === document.body) return true
  const currentEl = props.inputMode === 'multi' ? multiInputRef.value : singleInputRef.value
  if (currentEl && active === currentEl) return true
  const tagName = String(active.tagName || '').toLowerCase()
  // 用户正在其他输入控件（input/textarea/contenteditable）中操作，不抢焦点
  if (tagName === 'input' || tagName === 'textarea' || active.isContentEditable) return false
  // 焦点在其它面板区域（会话面板/终端/编辑器/聊天室）内时，说明用户已主动把焦点放到该区域，
  // 轮询刷新状态不应把焦点抢回输入框（否则方向键导航会被立刻打断）
  const otherPanel = active.closest && active.closest('.session-panel, .terminal-panel, .workspace-panel, .chat-panel')
  const selfPanel = currentEl && currentEl.closest ? currentEl.closest('.session-panel') : null
  if (otherPanel && otherPanel !== selfPanel) return false
  return true
}

// 检测页面是否存在可见的模态遮罩（Element Plus 弹窗/对话框等）。
// 有弹窗打开时，用户正在弹窗内操作，不应被自动聚焦抢走焦点。
function hasVisibleModalOverlay() {
  const overlays = document.querySelectorAll('.el-overlay, .modal-overlay, .dialog-overlay, .diff-modal-overlay')
  for (const el of overlays) {
    const style = window.getComputedStyle(el)
    if (style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0') {
      return true
    }
  }
  return false
}

// 在 mousedown 阶段快照选区文本：右键（contextmenu）之前浏览器会先清空选区，
// 导致 contextmenu 处理器里无法判断“用户是否选中了文字”。这里在按下时记录，供右键判断使用。
let pendingSelectionText = ''
let pendingSelectionTimer = null
function trackTextSelection() {
  const selection = window.getSelection && window.getSelection()
  pendingSelectionText = selection && !selection.isCollapsed ? String(selection.toString() || '').trim() : ''
  if (pendingSelectionTimer) clearTimeout(pendingSelectionTimer)
  // 一次手势结束后清除快照，避免影响后续无选区的右键
  pendingSelectionTimer = setTimeout(() => { pendingSelectionText = '' }, 1000)
}

// 检测页面是否存在非空的文本选区。
// 用户选中文字时 document.activeElement 通常仍是 body，仅靠 activeElement 无法识别；
// 此时若聚焦输入框会清空选区，导致用户来不及复制。
function hasActiveTextSelection() {
  // 优先使用 mousedown 时快照的选区（见 trackTextSelection），
  // 因为右键点击会先清空选区，事件处理器里再读 getSelection() 往往已为空。
  if (pendingSelectionText) return true
  const selection = window.getSelection && window.getSelection()
  if (!selection || selection.isCollapsed) return false
  return Boolean(selection.toString().trim())
}

// 聚焦输入框
// force=true 时用于显式切换焦点（如切换 Panel），跳过“用户正在其他输入框”这一保护
function focusInput(force = false) {
  // 用户已折叠输入框时尊重折叠状态：不自动展开、不抢焦点。
  // 折叠是用户显式意图，轮询刷新状态（fetchAgentStatus 周期性调用本函数）不应把它展开。
  if (inputCollapsed.value) return
  if (!force && !canStealFocus()) return
  // 等待 DOM 更新后再聚焦
  setTimeout(() => {
    if (!force && !canStealFocus()) return
    const el = props.inputMode === 'multi' ? multiInputRef.value : singleInputRef.value
    if (el) {
      el.focus()
    }
  }, 50)
}

defineExpose({ focusInput, speakMessage, speakText, stopSpeak })

function setOutputListRef(el) {
  outputListRef.value = el
  emit('set-output-list', el)
}

function setTerminalRef(executionId, el, agentId) {
  emit('set-terminal-ref', executionId, el, agentId)
}

async function copyToClipboard(text, index) {
  if (!text) {
    console.warn('[COPY] No text to copy')
    return
  }

  try {
    await navigator.clipboard.writeText(text)

    emit('show-toast', '已复制到剪贴板', 'success')
  } catch (err) {
    console.error('[COPY] Failed to copy text:', err)
    // 降级方案
    try {
      const textArea = document.createElement('textarea')
      textArea.value = text
      textArea.style.position = 'fixed'
      textArea.style.opacity = '0'
      document.body.appendChild(textArea)
      textArea.select()
      document.execCommand('copy')
      document.body.removeChild(textArea)

      emit('show-toast', '已复制到剪贴板', 'success')
    } catch (fallbackErr) {
      console.error('[COPY] Fallback also failed:', fallbackErr)
      emit('show-toast', '复制失败，请手动复制', 'error')
    }
  }
}

// 导出单条消息为图片（带 Agent 名与时间的信息条）
async function exportMessageAsImage(item, index, event) {
  if (!item || !item.text) return
  // 从按钮所在的消息节点内定位 .message-body，避免导出到其它消息
  // （按钮已移到折叠栏，故从 article.message 向上定位）
  const contentEl = event?.currentTarget?.closest('article.message')?.querySelector('.message-body')
  if (!contentEl) return
  const result = await exportElementAsImage(contentEl, {
    title: props.agent?.name || props.agent?.agent_id || 'Agent',
    subtitle: item.agent_name || '',
    time: formatMessageTime(item.timestamp) || new Date().toLocaleString(),
    filename: `jarvis-${props.agent?.name || props.agent?.agent_id || 'agent'}-${Date.now()}`,
  })
  if (!result.ok) {
    emit('show-toast', result.error || '导出失败', 'error')
    return
  }
  const tip = result.mode === 'clipboard'
    ? '图片已复制到剪贴板'
    : result.mode === 'clipboard+download'
      ? '图片已复制并下载'
      : '已下载图片'
  emit('show-toast', tip, 'success')
}

function formatMessageTime(timestamp) {
  return timestamp || ''
}

// ---- 语音朗读（浏览器内置 SpeechSynthesis） ----
const ttsSupported = typeof window !== 'undefined' && 'speechSynthesis' in window
const speakingKey = ref(null)

function messageKey(item, index) {
  return item._stableId != null ? String(item._stableId) : `idx-${index}`
}

// ---- 消息折叠：默认折叠，仅显示一行摘要 ----
// 例外：含活跃 xterm 终端的执行消息、正在流式输出的消息默认展开，
// 除非被手动折叠（这些内容用户需要实时查看/交互）。
// 显式展开/折叠的 key 集合；既不在 expanded 也不在 collapsed 时按默认规则判断。
// 用两个集合而非单一布尔，保证「全部展开」后新到消息仍按默认规则、单条可独立切换。
const expandedKeys = ref(new Set())
const collapsedKeys = ref(new Set())

// 是否渲染了活跃 xterm 终端（与模板中 terminal-wrapper 的渲染条件保持一致）
function hasLiveTerminal(item) {
  return !props.suppressTerminal
    && item.output_type === 'execution'
    && item.execution_id
    && !item.is_finished
    && !item.terminal_content
}

// 是否正在流式输出（与模板中 stream-caret 的判定保持一致）
function isStreamingMessage(item) {
  return item.isStreaming === true && item.output_type === 'STREAM'
}

// 是否处于等待用户输入状态（多行/单行输入模式）
function isWaitingInput() {
  const status = props.agentStatus?.execution_status
  return status === 'waiting_multi' || status === 'waiting_single'
}

// 是否为最后一条消息（进入输入模式时最后一条消息默认展开，方便查看上下文）
function isLastMessage(index) {
  return index === props.messages.length - 1
}

function isExpanded(item, index) {
  const key = messageKey(item, index)
  if (expandedKeys.value.has(key)) return true
  if (collapsedKeys.value.has(key)) return false
  // 关闭「默认折叠」时全部默认展开
  if (!props.collapseMessagesByDefault) return true
  // 含活跃终端 / 正在流式输出 / 等待输入时的最后一条消息默认展开，其余默认折叠
  return hasLiveTerminal(item) || isStreamingMessage(item) || (isWaitingInput() && isLastMessage(index))
}

function toggleMessage(item, index) {
  const key = messageKey(item, index)
  const next = !isExpanded(item, index)
  const exp = new Set(expandedKeys.value)
  const col = new Set(collapsedKeys.value)
  if (next) {
    exp.add(key)
    col.delete(key)
  } else {
    col.add(key)
    exp.delete(key)
  }
  expandedKeys.value = exp
  collapsedKeys.value = col
}

function expandAll() {
  const exp = new Set()
  props.messages.forEach((item, index) => exp.add(messageKey(item, index)))
  expandedKeys.value = exp
  collapsedKeys.value = new Set()
}

function collapseAll() {
  const col = new Set()
  props.messages.forEach((item, index) => col.add(messageKey(item, index)))
  collapsedKeys.value = col
  expandedKeys.value = new Set()
}

// ---- 消息过滤（纯前端）：类型 / 关键词（支持通配符 * ?）/ 时间范围，多条件 AND 组合 ----
const filterPanelOpen = ref(false)
const filterTypes = ref([])        // 选中的 output_type 值（小写）；空数组表示不限类型
const filterKeyword = ref('')      // 关键词，支持 * ? 通配符
const filterTimeFrom = ref('')     // datetime-local 字符串，空表示不限
const filterTimeTo = ref('')

// output_type 中文名映射（后端 OutputType 枚举值为大写，如 SYSTEM/CODE/SUCCESS/TOOL；
// 前端另有 STREAM/execution/user_input/diff/system 等特殊值）
const OUTPUT_TYPE_LABELS = {
  user_input: '用户',
  stream: 'Agent',
  execution: '执行',
  diff: 'Diff',
  system: '系统',
  code: '代码',
  result: '结果',
  error: '错误',
  info: '信息',
  planning: '规划',
  progress: '进度',
  success: '成功',
  warning: '警告',
  debug: '调试',
  user: '用户',
  tool: '工具',
  start: '开始',
  target: '目标',
  stop: '停止',
  retry: '重试',
  rollback: '回滚',
  directory: '目录',
  statistics: '统计',
}

// 类型选项：完全基于当前消息中实际出现的 output_type 动态生成（按出现顺序去重），
// 避免硬编码映射与实际数据不一致（如把 Agent 回复误映射为 stream，实际是 SYSTEM 等）。
const filterTypeOptions = computed(() => {
  const seen = new Set()
  const options = []
  for (const m of props.messages) {
    const raw = m.output_type
    if (!raw) continue
    const value = String(raw).toLowerCase()
    if (seen.has(value)) continue
    seen.add(value)
    options.push({ value, label: OUTPUT_TYPE_LABELS[value] || raw })
  }
  return options
})

// 消息类型集合变化（如切换 Agent）时，清理已不存在的选中类型，避免「选了却无结果」的困惑
watch(filterTypeOptions, (opts) => {
  if (!filterTypes.value.length) return
  const valid = new Set(opts.map(o => o.value))
  const next = filterTypes.value.filter(v => valid.has(v))
  if (next.length !== filterTypes.value.length) {
    filterTypes.value = next
  }
})

// 是否任一过滤条件生效
const filterActive = computed(() => {
  return filterTypes.value.length > 0
    || filterKeyword.value.trim() !== ''
    || filterTimeFrom.value !== ''
    || filterTimeTo.value !== ''
})

// 把通配符模式（* ?）转成正则；无通配符时按子串匹配
function matchWildcard(text, pattern) {
  const p = pattern.trim()
  if (!p) return true
  const hasWildcard = p.includes('*') || p.includes('?')
  if (!hasWildcard) {
    return text.toLowerCase().includes(p.toLowerCase())
  }
  const escaped = p.replace(/[.+^${}()|[\]\\]/g, '\\$&')
    .replace(/\*/g, '.*')
    .replace(/\?/g, '.')
  try {
    return new RegExp(escaped, 'i').test(text)
  } catch (e) {
    return text.toLowerCase().includes(p.toLowerCase())
  }
}

// 解析消息时间戳为毫秒；支持数字、数字字符串、可被 Date 解析的字符串
function parseMsgTime(ts) {
  if (ts == null || ts === '') return null
  if (typeof ts === 'number') return ts
  const n = Number(ts)
  if (!Number.isNaN(n) && String(ts).trim() !== '') return n
  const d = new Date(ts)
  return Number.isNaN(d.getTime()) ? null : d.getTime()
}

// datetime-local 字符串（本地时区）转毫秒
function parseLocalDateTime(s) {
  if (!s) return null
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d.getTime()
}

// 单条消息是否通过过滤（各条件 AND）
function matchMessage(item) {
  // 类型
  if (filterTypes.value.length > 0) {
    const t = (item.output_type || '').toLowerCase()
    if (!filterTypes.value.includes(t)) return false
  }
  // 关键词（匹配正文文本；DIFF 等无 text 的按空串处理）
  const kw = filterKeyword.value.trim()
  if (kw) {
    const text = String(item.text || '')
    if (!matchWildcard(text, kw)) return false
  }
  // 时间范围
  const from = parseLocalDateTime(filterTimeFrom.value)
  const to = parseLocalDateTime(filterTimeTo.value)
  if (from != null || to != null) {
    const t = parseMsgTime(item.timestamp)
    if (t == null) return false
    if (from != null && t < from) return false
    if (to != null && t > to) return false
  }
  return true
}

// 过滤后的消息（保留原始索引，供折叠/展开等按 index 的逻辑使用）
const filteredMessages = computed(() => {
  if (!filterActive.value) return props.messages
  return props.messages.filter(m => matchMessage(m))
})

// 渲染列表：每项携带原始索引，保证 isExpanded / isLastMessage 语义不变
const displayMessages = computed(() => {
  if (!filterActive.value) {
    return props.messages.map((item, index) => ({ item, index }))
  }
  const result = []
  props.messages.forEach((item, index) => {
    if (matchMessage(item)) result.push({ item, index })
  })
  return result
})

function resetFilter() {
  filterTypes.value = []
  filterKeyword.value = ''
  filterTimeFrom.value = ''
  filterTimeTo.value = ''
}

// 导出当前（过滤后的）消息为 Markdown 文件
function exportMarkdown() {
  const list = filterActive.value ? filteredMessages.value : props.messages
  const agentName = props.agent?.name || props.agent?.agent_id || 'agent'
  const subtitleParts = []
  if (filterActive.value) subtitleParts.push('已应用过滤条件')
  const result = exportMessagesAsMarkdown(list, {
    title: `Jarvis 会话 - ${agentName}`,
    subtitle: subtitleParts.join(' · '),
    filename: `jarvis-${agentName}-${Date.now()}`,
  })
  if (!result.ok) {
    emit('show-toast', result.error || '导出失败', 'error')
    return
  }
  emit('show-toast', filterActive.value ? '已导出过滤后的消息' : '已导出全部消息', 'success')
}

// 折叠栏类型标签
function messageTypeLabel(item) {
  const t = (item.output_type || '').toLowerCase()
  if (t === 'user_input') return '用户'
  if (t === 'stream') return 'Agent'
  if (t === 'execution') return '执行'
  if (t === 'diff') return 'Diff'
  return item.output_type || '消息'
}

// 折叠时显示的单行摘要：优先取纯文本首行，execution 无文本时给出提示
function messagePreview(item) {
  // DIFF 消息的 text 是 side_by_side 结构化 JSON，直接取首行只会显示一个左花括号，
  // 这里解析出 file_path 显示文件名（解析失败则回退通用逻辑）。
  if ((item.output_type || '').toUpperCase() === 'DIFF') {
    try {
      const data = JSON.parse(item.text || '{}')
      if (data && data.file_path) {
        const stats = (data.additions != null || data.deletions != null)
          ? ` [+${data.additions || 0} / -${data.deletions || 0}]`
          : ''
        return `${data.file_path}${stats}`
      }
    } catch (e) { /* 回退到通用逻辑 */ }
  }
  const raw = (item.text || '').trim()
  if (raw) {
    const firstLine = raw.split('\n').find(line => line.trim()) || raw
    return firstLine.length > 120 ? firstLine.slice(0, 120) + '…' : firstLine
  }
  if (item.output_type === 'execution') return item.execution_id ? `终端输出 ${item.execution_id}` : '终端输出'
  return ''
}

function isSpeaking(item) {
  if (!ttsSupported || speakingKey.value === null) return false
  return speakingKey.value === messageKey(item, props.messages.indexOf(item))
}

// 从渲染后的 HTML 提取纯文本，避免把 Markdown 标记（##、**、``` 等）念出来
function extractSpeakText(item) {
  if (item.html) {
    const tmp = document.createElement('div')
    tmp.innerHTML = item.html
    return (tmp.textContent || '').replace(/\s+/g, ' ').trim()
  }
  return (item.text || '').trim()
}

function stopSpeak() {
  if (!ttsSupported) return
  window.speechSynthesis.cancel()
  speakingKey.value = null
}

function toggleSpeak(item) {
  if (!ttsSupported) return
  // 再次点击同一条消息：停止
  if (isSpeaking(item)) {
    stopSpeak()
    return
  }
  const text = extractSpeakText(item)
  if (!text) return
  const key = messageKey(item, props.messages.indexOf(item))
  // 先停掉正在播放的
  window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(text)
  utterance.lang = 'zh-CN'
  utterance.rate = 2.0
  utterance.onend = () => {
    if (speakingKey.value === key) speakingKey.value = null
  }
  utterance.onerror = () => {
    if (speakingKey.value === key) speakingKey.value = null
  }
  speakingKey.value = key
  window.speechSynthesis.speak(utterance)
}

// 供外部（如自动朗读）直接朗读指定消息，复用同一套图标状态
function speakMessage(item) {
  if (!ttsSupported || !item) return
  const text = extractSpeakText(item)
  if (!text) return
  const key = messageKey(item, props.messages.indexOf(item))
  window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(text)
  utterance.lang = 'zh-CN'
  utterance.rate = 2.0
  utterance.onend = () => {
    if (speakingKey.value === key) speakingKey.value = null
  }
  utterance.onerror = () => {
    if (speakingKey.value === key) speakingKey.value = null
  }
  speakingKey.value = key
  window.speechSynthesis.speak(utterance)
}

// 供外部直接朗读任意文本（无对应消息时使用），不占用消息图标状态
function speakText(text) {
  if (!ttsSupported) return
  const content = String(text || '').replace(/\s+/g, ' ').trim()
  if (!content) return
  window.speechSynthesis.cancel()
  const utterance = new SpeechSynthesisUtterance(content)
  utterance.lang = 'zh-CN'
  utterance.rate = 2.0
  window.speechSynthesis.speak(utterance)
}


onBeforeUnmount(() => {
  if (ttsSupported) {
    window.speechSynthesis.cancel()
  }
  if (typeof window !== 'undefined') {
    window.removeEventListener('resize', handleAsrResize)
  }
  stopRecord()
  // 保存当前滚动位置，供布局重建后恢复（Issue #191）
  const el = outputListRef.value
  if (el) {
    emit('save-scroll-top', el.scrollTop)
  }
})

// ---- 语音输入（Web Speech API，仅 Chromium 系 + 安全上下文可用） ----
// 麦克风受安全上下文限制：https、localhost、127.0.0.1 可用；http + 其他 IP 会被浏览器拒绝。
// isSecureContext 由浏览器直接判定，比手动解析地址更可靠。
const SpeechRecognitionImpl =
  typeof window !== 'undefined'
    ? window.SpeechRecognition || window.webkitSpeechRecognition
    : null
const asrSupported =
  !!SpeechRecognitionImpl &&
  typeof window !== 'undefined' &&
  window.isSecureContext
const isRecording = ref(false)
let recognizer = null
// 识别前输入框已有内容，作为前缀保留
let recordPrefix = ''
// 标记本次结束是否由用户主动停止（用于区分浏览器自动结束）
let userStopped = false
// 自动重启定时器（移动端 continuous 不生效，需在 onend 后延迟重启）
let restartTimer = null

// 移动端判定：与 PetLobby 一致，用视口宽度判断。
// 移动端浏览器不支持真正的 continuous，识别会自动结束，需要特殊处理。
const isMobileDevice = ref(typeof window !== 'undefined' && window.innerWidth <= 768)
function handleAsrResize() {
  isMobileDevice.value = window.innerWidth <= 768
}
if (typeof window !== 'undefined') {
  window.addEventListener('resize', handleAsrResize)
}

function clearRestartTimer() {
  if (restartTimer) {
    clearTimeout(restartTimer)
    restartTimer = null
  }
}

function stopRecord() {
  userStopped = true
  clearRestartTimer()
  if (recognizer) {
    try {
      recognizer.stop()
    } catch (e) {
      // 忽略重复停止的异常
    }
  }
  isRecording.value = false
}

// 🎤 按钮：点击开始录音，再次点击停止。
// 不用长按：移动端长按会触发原生文本选择/右键菜单，导致录音被中断。
function toggleRecord() {
  if (!asrSupported) return
  if (isRecording.value) {
    stopRecord()
    return
  }
  startRecord()
}

function startRecord() {
  if (!asrSupported || isRecording.value) return
  recordPrefix = props.inputText || ''
  userStopped = false
  clearRestartTimer()
  recognizer = new SpeechRecognitionImpl()
  recognizer.lang = 'zh-CN'
  // 桌面端支持真正的 continuous；移动端该属性无效，识别会自动结束，
  // 由 onend 延迟重启来模拟连续识别。
  recognizer.continuous = !isMobileDevice.value
  recognizer.interimResults = true

  recognizer.onresult = (event) => {
    let finalText = ''
    let interimText = ''
    for (let i = 0; i < event.results.length; i++) {
      const result = event.results[i]
      if (result.isFinal) {
        finalText += result[0].transcript
      } else {
        interimText += result[0].transcript
      }
    }
    const merged = recordPrefix + finalText + interimText
    emit('input-change', { target: { value: merged, selectionStart: merged.length } })
  }

  recognizer.onerror = (event) => {
    const err = event.error
    if (err === 'not-allowed' || err === 'service-not-allowed') {
      // 未授权/服务不可用：无法继续，直接停止
      emit('show-toast', '麦克风未授权，请在浏览器中允许麦克风访问', 'error')
      userStopped = true
      clearRestartTimer()
      isRecording.value = false
      return
    }
    if (err === 'aborted' || err === 'no-speech') {
      // aborted：识别被中断（如自动重启时的正常现象）
      // no-speech：静音超时，移动端很常见
      // 两者都不视为致命错误，交给 onend 的重启逻辑继续
      return
    }
    // 其它错误（network / audio-capture / language-not-supported 等）
    emit('show-toast', `语音识别失败：${err}`, 'error')
    userStopped = true
    clearRestartTimer()
    isRecording.value = false
  }

  recognizer.onend = () => {
    // 用户已主动停止，或已因错误终止，直接结束
    if (userStopped || !isRecording.value) {
      isRecording.value = false
      return
    }
    // 移动端 continuous 不生效，识别会自动结束；延迟重启以模拟连续识别。
    // 立即重启在移动端容易抛 InvalidStateError，故加一点延迟。
    clearRestartTimer()
    restartTimer = setTimeout(() => {
      restartTimer = null
      if (userStopped || !isRecording.value) return
      try {
        recognizer.start()
      } catch (e) {
        // 重启失败（如识别器已失效）：回落到停止状态
        isRecording.value = false
      }
    }, 250)
  }

  try {
    recognizer.start()
    isRecording.value = true
  } catch (e) {
    emit('show-toast', '无法启动语音识别', 'error')
    isRecording.value = false
  }
}

// 右 Ctrl 按住说话：keydown 开始，keyup 停止（左 Ctrl 不生效）
// 右 Ctrl 快速双击：发送
// 输入框已有 keydown 监听（发送等），此处保留原有事件转发
const DOUBLE_TAP_MS = 300 // 双击判定窗口
const QUICK_TAP_MS = 250  // 单次“快速按下”判定（区别于长按说话）
let ctrlDownTime = 0
let lastQuickTapTime = 0

function handleInputKeydown(event) {
  if (event.code === 'ControlRight') {
    event.preventDefault()
    const now = Date.now()
    // 上一轮是快速单击，且间隔在双击窗口内 → 判定为双击发送
    if (lastQuickTapTime && now - lastQuickTapTime < DOUBLE_TAP_MS) {
      lastQuickTapTime = 0
      emit('send')
      return
    }
    ctrlDownTime = now
    if (!isRecording.value) startRecord()
    return
  }
  emit('keydown', event)
}

function handleInputKeyup(event) {
  if (event.code === 'ControlRight') {
    event.preventDefault()
    // 按下时间很短视为“快速单击”，为下一次双击判定做记录
    if (ctrlDownTime && Date.now() - ctrlDownTime < QUICK_TAP_MS) {
      lastQuickTapTime = Date.now()
    } else {
      lastQuickTapTime = 0
    }
    ctrlDownTime = 0
    if (isRecording.value) stopRecord()
  }
}

function getStatusClass(agent) {
  if (!agent) return 'stopped'
  return agent.status || 'stopped'
}

function getStatusLabel(agent) {
  if (!agent) return ''
  const statusMap = {
    running: '运行中',
    stopped: '已停止',
    waiting_multi: '等待输入',
    waiting_single: '等待输入',
    waiting_confirm: '等待确认',
  }
  return statusMap[agent.status] || agent.status || ''
}

// 终端历史文本：优先用 terminal_content；缺失时回退用 execution_chunks 拼接
// （刷新页面时 terminal_content 可能尚未落盘，只有 chunks 落盘）
function getTerminalHistoryText(item) {
  if (!item) return ''
  if (item.terminal_content) return item.terminal_content
  const chunks = item.execution_chunks
  if (Array.isArray(chunks) && chunks.length > 0) {
    return chunks.join('')
  }
  return ''
}

// 是否展示 Terminal Output 文本块：必须与上方 xterm 分支条件严格互补，
// 否则执行中 execution_chunks 已有内容时会与 xterm 同时显示
function showTerminalHistory(item) {
  if (!item || item.output_type !== 'execution') return false
  const hasXterm = Boolean(item.execution_id) && !item.is_finished && !item.terminal_content
  if (hasXterm) return false
  return Boolean(getTerminalHistoryText(item))
}

function getTerminalStyle(terminalContent) {
  if (!terminalContent) return {}
  const lineCount = terminalContent.split('\n').length
  const fontSize = 12
  const lineHeight = 1.4
  const maxLines = 30
  const headerHeight = 41
  const contentPadding = 32
  const contentHeight = lineCount * fontSize * lineHeight
  const totalHeight = contentHeight + headerHeight + contentPadding
  if (lineCount <= maxLines) {
    return { fontFamily: "'Consolas', 'Microsoft YaHei', monospace", fontSize: `${fontSize}px`, lineHeight: lineHeight, height: `${totalHeight}px` }
  }
  const maxHeight = maxLines * fontSize * lineHeight + headerHeight + contentPadding
  return { fontFamily: "'Consolas', 'Microsoft YaHei', monospace", fontSize: `${fontSize}px`, lineHeight: lineHeight, height: `${maxHeight}px` }
}
</script>

<style scoped>
.session-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  position: fixed;
  background: var(--color-bg-modal);
  border: 1px solid var(--color-border-subtle);
  border-radius: 14px;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.2s ease, box-shadow 0.2s ease;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55), 0 0 0 1px color-mix(in srgb, var(--color-accent) 6%, transparent),
    inset 0 1px 0 rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

.session-panel.active {
  border-color: color-mix(in srgb, var(--color-accent) 55%, transparent);
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55), 0 0 0 1px color-mix(in srgb, var(--color-accent) 50%, transparent),
    0 0 24px color-mix(in srgb, var(--color-accent) 25%, transparent), inset 0 1px 0 rgba(255, 255, 255, 0.05);
}

.session-panel-embedded {
  position: relative !important;
  width: 100% !important;
  height: 100% !important;
  top: auto !important;
  left: auto !important;
}

.session-panel-dragging {
  cursor: grabbing !important;
  user-select: none;
}

.session-resize-handle {
  position: absolute;
  z-index: 10;
}

.session-resize-n {
  top: -3px;
  left: 8px;
  right: 8px;
  height: 6px;
  cursor: ns-resize;
}

.session-resize-s {
  bottom: -3px;
  left: 8px;
  right: 8px;
  height: 6px;
  cursor: ns-resize;
}

.session-resize-e {
  right: -3px;
  top: 8px;
  bottom: 8px;
  width: 6px;
  cursor: ew-resize;
}

.session-resize-w {
  left: -3px;
  top: 8px;
  bottom: 8px;
  width: 6px;
  cursor: ew-resize;
}

.session-resize-ne {
  top: -3px;
  right: -3px;
  width: 10px;
  height: 10px;
  cursor: nesw-resize;
}

.session-resize-nw {
  top: -3px;
  left: -3px;
  width: 10px;
  height: 10px;
  cursor: nwse-resize;
}

.session-resize-se {
  bottom: -3px;
  right: -3px;
  width: 10px;
  height: 10px;
  cursor: nwse-resize;
}

.session-resize-sw {
  bottom: -3px;
  left: -3px;
  width: 10px;
  height: 10px;
  cursor: nesw-resize;
}

.session-panel-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--color-text-secondary);
  position: relative;
}

.empty-icon {
  font-size: 36px;
  opacity: 0.4;
}

.empty-text {
  font-size: 13px;
  opacity: 0.6;
}

.empty-close-btn {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 24px;
  height: 24px;
  border: none;
  border-radius: 4px;
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.empty-close-btn:hover {
  background: rgba(255, 60, 72, 0.2);
  color: var(--color-error);
}

.session-panel-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px;
  background:
    linear-gradient(160deg, color-mix(in srgb, var(--color-accent) 10%, transparent) 0%, transparent 46%),
    var(--color-bg-tertiary);
  border-bottom: 1px solid var(--color-border-subtle);
  border-left: 2px solid var(--color-accent);
  flex-shrink: 0;
}

.session-agent-name {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
}

/* 运行配置汇总标签（节点 / 模型组 / 代理节点，Issue #200） */
.session-meta-tags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  min-width: 0;
  max-width: 50%;
  overflow: hidden;
}

.session-meta-tag {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 10px;
  line-height: 1;
  padding: 2px 6px;
  border-radius: 3px;
  background: var(--color-bg-secondary);
  color: var(--color-text-secondary);
  white-space: nowrap;
  max-width: 24ch;
  overflow: hidden;
  text-overflow: ellipsis;
}

.session-meta-tag .session-meta-label {
  opacity: 0.65;
}

/* 模型组标签：优先完整显示模型组名，不设过窄截断；空间不足时由容器收缩兜底 */
.session-meta-tag-model {
  max-width: none;
}

.session-meta-tag-proxy {
  color: var(--color-warning);
}

/* 工作目录标签：放最后，空间足够时完整显示（不设截断宽度）；
   空间不足时不收缩而是整体溢出被容器裁掉（宽度不够则不显示） */
.session-meta-tag-dir {
  flex-shrink: 0;
  max-width: none;
}

.session-agent-status {
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 3px;
  background: var(--color-bg-secondary);
  flex-shrink: 0;
}

.session-agent-status.running {
  background: color-mix(in srgb, var(--color-accent) 20%, transparent);
  color: var(--color-accent);
}

.session-agent-status.stopped {
  background: rgba(255, 60, 72, 0.2);
  color: var(--color-error);
}

.session-agent-status.waiting_multi,
.session-agent-status.waiting_single,
.session-agent-status.waiting_confirm {
  background: rgba(255, 133, 32, 0.2);
  color: var(--color-warning);
}

.session-header-actions {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}

.session-close-agent-btn,
.session-close-panel-btn {
  width: 20px;
  height: 20px;
  border: none;
  border-radius: 3px;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 11px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s ease;
}

.session-close-agent-btn:hover {
  background: rgba(255, 60, 72, 0.2);
  color: var(--color-error);
}

.session-close-panel-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

/* ---- 消息过滤栏 ---- */
.message-filter-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  flex-shrink: 0;
  border-bottom: 1px solid var(--color-border-subtle);
  background: var(--color-bg-secondary);
}

.message-filter-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 3px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.message-filter-toggle:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.message-filter-toggle.has-filter {
  color: var(--color-accent);
  border-color: var(--color-accent);
  background: color-mix(in srgb, var(--color-accent) 10%, transparent);
}

.message-filter-count {
  font-size: 10px;
  opacity: 0.85;
}

.message-filter-clear {
  height: 22px;
  padding: 0 8px;
  border: none;
  border-radius: 3px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.message-filter-clear:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.message-filter-export {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  margin-left: auto;
  border: 1px solid var(--color-border-subtle);
  border-radius: 3px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.message-filter-export:hover {
  background: var(--color-bg-hover);
  color: var(--color-accent);
  border-color: var(--color-accent);
}

.message-filter-panel {
  flex-shrink: 0;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--color-bg-secondary);
  border-bottom: 1px solid var(--color-border-subtle);
}

.message-filter-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.message-filter-label {
  flex-shrink: 0;
  width: 40px;
  font-size: 11px;
  line-height: 24px;
  color: var(--color-text-secondary);
}

.message-filter-types {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.message-filter-type-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 8px;
  border: 1px solid var(--color-border-subtle);
  border-radius: 10px;
  font-size: 11px;
  color: var(--color-text-secondary);
  cursor: pointer;
  user-select: none;
  transition: all 0.15s ease;
}

.message-filter-type-chip input {
  display: none;
}

.message-filter-type-chip.checked {
  color: var(--color-accent);
  border-color: var(--color-accent);
  background: color-mix(in srgb, var(--color-accent) 12%, transparent);
}

.message-filter-input {
  flex: 1;
  min-width: 0;
  height: 24px;
  padding: 0 8px;
  box-sizing: border-box;
  border: 1px solid var(--color-border-subtle);
  border-radius: 3px;
  background: var(--color-bg-tertiary);
  color: var(--color-text-primary);
  font-size: 12px;
}

.message-filter-input:focus {
  outline: none;
  border-color: var(--color-accent);
}

.message-filter-time {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
}

.message-filter-time-sep {
  color: var(--color-text-secondary);
  font-size: 11px;
}

.message-filter-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.message-filter-hint {
  flex: 1;
  font-size: 10px;
  color: var(--color-text-secondary);
  opacity: 0.75;
}

.message-filter-reset,
.message-filter-apply {
  height: 24px;
  padding: 0 12px;
  border-radius: 3px;
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.message-filter-reset {
  border: 1px solid var(--color-border-subtle);
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
}

.message-filter-reset:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.message-filter-apply {
  border: 1px solid var(--color-accent);
  background: color-mix(in srgb, var(--color-accent) 15%, transparent);
  color: var(--color-accent);
}

.message-filter-apply:hover {
  background: color-mix(in srgb, var(--color-accent) 25%, transparent);
}

.message-filter-empty {
  padding: 16px;
  text-align: center;
  font-size: 12px;
  color: var(--color-text-secondary);
  opacity: 0.8;
}

.messages {
  flex: 1;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 2px;
  display: flex;
  flex-direction: column;
  gap: 1px;
  background: var(--color-bg-tile);
  min-height: 0;
  /* 覆盖 .workspace-panel 继承下来的 user-select: none，使消息内容可选中、可 Ctrl+C 复制 */
  user-select: text;
  -webkit-user-select: text;
}

.message {
  position: relative;
  background: color-mix(in srgb, var(--color-bg-tertiary) 45%, transparent);
  border-radius: var(--tile-radius);
  padding: 1px 8px;
  border: 1px solid var(--color-border-subtle);
  border-left: 2px solid var(--color-accent);
  transition: border-color 0.2s ease, box-shadow 0.2s ease, background 0.2s ease;
}

.message:hover {
  border-color: var(--color-border);
  box-shadow: 0 6px 20px color-mix(in srgb, var(--color-accent) 18%, transparent);
}

.message-user_input {
  background: color-mix(in srgb, var(--color-accent) 35%, transparent);
  border-left: 3px solid var(--color-accent);
}

.message-STREAM {
  background: color-mix(in srgb, var(--color-bg-tertiary) 45%, transparent);
  border-left: 3px solid var(--color-border-subtle);
}

.message-content {
  position: relative;
}

/* 折叠栏：类型标签 + 单行摘要 + 展开/折叠按钮 */
.message-collapse-bar {
  display: flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  user-select: none;
  min-height: 14px;
}

.message-type-tag {
  flex-shrink: 0;
  /* 固定最小宽度并居中，使各消息摘要左边缘对齐（CODE/SUCCESS/TOOL 等不同长度标签宽度一致） */
  box-sizing: border-box;
  min-width: 52px;
  text-align: center;
  font-size: 10px;
  line-height: 1;
  padding: 1px 5px;
  border-radius: 3px;
  color: var(--color-text-secondary);
  background: var(--color-bg-hover);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 折叠栏时间戳：折叠态在摘要前显示消息时间，等宽数字避免抖动 */
.message-collapse-time {
  flex-shrink: 0;
  font-size: 10px;
  color: var(--color-text-secondary);
  opacity: 0.6;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.message-preview {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 11px;
  color: var(--color-text-secondary);
}

/* 展开态：摘要隐藏时用占位元素撑开，使右侧按钮保持右对齐 */
.message-bar-spacer {
  flex: 1;
}

.message-collapse-btn {
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  border: none;
  border-radius: 3px;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s ease;
}

.message-collapse-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

/* 折叠态：仅保留折叠栏，隐藏正文与终端。
   摘要文字调灰、降低对比，避免折叠消息抢占视觉焦点；展开后正文正常显示。 */
.message-collapsed .message-preview {
  color: var(--color-text-secondary);
  opacity: 0.6;
}

.message-hidden {
  display: none !important;
}

.session-collapse-all-btn {
  height: 20px;
  padding: 0 6px;
  border: none;
  border-radius: 3px;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  transition: all 0.15s ease;
}

.collapse-all-icon {
  flex-shrink: 0;
  display: none;
}

.session-collapse-all-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.message-body {
  font-size: 11px;
  line-height: 1.6;
  word-break: break-word;
  font-family: 'Consolas', 'Microsoft YaHei', sans-serif;
}

/* 流式输出末尾的打字机光标（宠物缩略图） */
.stream-caret {
  display: inline-block;
  vertical-align: text-bottom;
  margin-left: 2px;
  padding-bottom: 1px;
  animation: stream-caret-blink 1s steps(2, start) infinite;
}

.stream-caret-pet {
  position: relative;
  display: block;
  width: 12px;
  height: 11px;
  border-radius: 50% 50% 46% 46%;
  background: linear-gradient(180deg, #7ee7ff 0%, var(--color-accent) 100%);
  box-shadow: 0 0 6px color-mix(in srgb, var(--color-accent) 65%, transparent), 0 0 2px rgba(126, 231, 255, 0.9);
}

.stream-caret-pet .stream-caret-ear {
  position: absolute;
  top: -3px;
  width: 5px;
  height: 5px;
  background: var(--color-accent);
  border-radius: 2px 2px 0 0;
}

.stream-caret-pet .stream-caret-ear.l {
  left: 0;
  transform: rotate(-18deg);
}

.stream-caret-pet .stream-caret-ear.r {
  right: 0;
  transform: rotate(18deg);
}

.stream-caret-pet .stream-caret-eye {
  position: absolute;
  top: 4px;
  width: 2.5px;
  height: 2.5px;
  background: #08243a;
  border-radius: 50%;
}

.stream-caret-pet .stream-caret-eye.l {
  left: 2px;
}

.stream-caret-pet .stream-caret-eye.r {
  right: 2px;
}

@keyframes stream-caret-blink {
  0%,
  49% {
    opacity: 1;
  }
  50%,
  100% {
    opacity: 0.25;
  }
}

@media (prefers-reduced-motion: reduce) {
  .stream-caret {
    animation: none;
  }
}

.message-meta {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: var(--color-text-secondary);
  margin-top: 4px;
}

.message-agent {
  color: var(--color-accent);
}

.message-agent-list {
  color: var(--color-text-secondary);
  opacity: 0.85;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 40ch;
}

.message-separator {
  opacity: 0.5;
}

.message-silent {
  font-size: 10px;
}

.message-speak-btn {
  background: none;
  border: none;
  padding: 0;
  margin-left: 4px;
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
  color: var(--color-text-secondary);
  opacity: 0.7;
  transition: opacity 0.2s ease;
}

.message-speak-btn:hover {
  opacity: 1;
  color: var(--color-text-primary);
}

.message-speak-btn.speaking {
  opacity: 1;
  color: var(--color-accent, #4a9eff);
}

.copy-message-btn {
  flex-shrink: 0;
  background: transparent;
  border: none;
  border-radius: var(--tile-radius-xs);
  padding: 2px;
  color: var(--color-text-secondary);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s ease;
}

.copy-message-btn svg {
  width: 14px;
  height: 14px;
}

.copy-message-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.export-message-btn {
  flex-shrink: 0;
  background: transparent;
  border: none;
  border-radius: var(--tile-radius-xs);
  padding: 2px;
  color: var(--color-text-secondary);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s ease;
}

.export-message-btn svg {
  width: 14px;
  height: 14px;
}

.export-message-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.terminal-wrapper {
  margin-top: 6px;
}

.terminal-host {
  width: 100%;
  height: 100%;
  user-select: text;
}

.terminal-history {
  margin-top: 6px;
  background: var(--color-bg-primary);
  border-radius: var(--tile-radius-xs);
  overflow: hidden;
  max-height: 400px;
  display: flex;
  flex-direction: column;
}

.terminal-history-header {
  padding: 4px 8px;
  font-size: 11px;
  color: var(--color-text-secondary);
  background: var(--color-bg-tertiary);
  border-bottom: 1px solid var(--color-border-subtle);
}

.terminal-history-content {
  padding: 8px;
  font-size: 12px;
  line-height: 1.4;
  overflow-x: auto;
  overflow-y: auto;
  white-space: pre-wrap;
  word-break: break-all;
  margin: 0;
  flex: 1;
  min-height: 0;
}

.input-area {
  flex-shrink: 0;
  padding: 0;
  background: var(--color-bg-secondary);
  border-top: 1px solid var(--color-border-subtle);
  width: 100%;
}

.input-toggle-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 2px 8px;
}

.input-toggle-btn {
  background: transparent;
  border: none;
  color: var(--color-text-secondary);
  cursor: pointer;
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 3px;
}

.input-toggle-btn:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.input-wrapper {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  padding: 0 8px 8px 8px;
  box-sizing: border-box;
}
.agent-thinking-indicator {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--color-text-secondary);
}

.thinking-spinner {
  width: 12px;
  height: 12px;
  border: 2px solid var(--color-border-subtle);
  border-top-color: var(--color-accent);
  border-radius: 50%;
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.thinking-text {
  font-size: 11px;
}

.input-wrapper textarea,
.input-wrapper input[type="text"] {
  width: 100%;
  padding: 8px 10px;
  background: var(--color-bg-tertiary);
  border: 1px solid var(--color-border-subtle);
  border-radius: var(--tile-radius-xs);
  color: var(--color-text-primary);
  font-size: 14px;
  font-family: 'Consolas', 'Microsoft YaHei', sans-serif;
  box-sizing: border-box;
}

.input-wrapper textarea {
  resize: vertical;
  min-height: 96px;
}

.input-wrapper input[type="text"] {
  min-height: 36px;
}

.input-wrapper textarea:focus,
.input-wrapper input[type="text"]:focus {
  outline: none;
  border-color: var(--color-accent);
}

.input-wrapper textarea::placeholder,
.input-wrapper input[type="text"]::placeholder {
  color: var(--color-text-secondary);
}

.buffer-indicator {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: var(--color-warning);
  cursor: pointer;
}

.buffer-icon {
  font-size: 12px;
}

.buffer-text {
  font-size: 11px;
}

.input-actions {
  display: flex;
  gap: 6px;
  justify-content: flex-end;
}

.action-btn,
.complete-btn,
.send-btn {
  padding: 8px 16px;
  border: none;
  border-radius: var(--tile-radius-xs);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.action-btn {
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
}

.action-btn:hover:not(:disabled) {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.asr-btn {
  /* 防止长按选中按钮文字（录音改为点击切换，不依赖长按手势） */
  user-select: none;
  -webkit-user-select: none;
  -webkit-touch-callout: none;
}

.asr-btn.recording {
  background: rgba(255, 80, 80, 0.2);
  color: #ff5050;
  animation: asr-pulse 1.2s ease-in-out infinite;
}

@keyframes asr-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}

.complete-btn {
  background: rgba(54, 255, 124, 0.15);
  color: var(--color-success);
}

.complete-btn:hover:not(:disabled) {
  background: rgba(54, 255, 124, 0.25);
}

.send-btn {
  background: color-mix(in srgb, var(--color-accent) 15%, transparent);
  color: var(--color-accent);
  border: 1px solid var(--color-accent);
  min-width: 64px;
  min-height: 36px;
}

.send-btn:hover:not(:disabled) {
  background: color-mix(in srgb, var(--color-accent) 25%, transparent);
}

.action-btn:disabled,
.complete-btn:disabled,
.send-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

/* 移动端适配：发送按钮加大 */
@media (max-width: 768px) {
  .send-btn {
    min-width: 144px;
    min-height: 44px;
    padding: 10px 20px;
    font-size: 15px;
  }

  /* 移动端：标题栏保持单行，Agent 名收缩省略，关闭按钮始终与内容同行 */
  .session-panel-header {
    flex-wrap: nowrap;
  }

  .session-agent-name {
    flex: 1 1 auto;
    min-width: 0;
  }

  .session-agent-status {
    flex-shrink: 0;
  }

  .session-header-actions {
    margin-left: auto;
  }

  /* 移动端屏幕窄：全部展开/折叠 只显示图标，隐藏文字，避免被挤压 */
  .session-collapse-all-btn {
    width: 24px;
    height: 24px;
    padding: 0;
    gap: 0;
  }

  .session-collapse-all-btn .collapse-all-label {
    display: none;
  }

  .session-collapse-all-btn .collapse-all-icon {
    display: block;
  }

  /* 移动端屏幕窄：隐藏节点、模型组标签，避免标题栏被挤压 */
  .session-meta-tag-node,
  .session-meta-tag-model {
    display: none;
  }
}

/* 内嵌确认区域 */
.panel-confirm-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  background: color-mix(in srgb, var(--color-accent) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--color-accent) 30%, transparent);
  border-radius: var(--tile-radius-xs);
  margin: 0 8px 8px;
}

.panel-confirm-message {
  flex: 1;
  font-size: 12px;
  color: var(--color-text-primary);
  line-height: 1.4;
  word-break: break-all;
}

.panel-confirm-actions {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.panel-confirm-btn {
  padding: 4px 12px;
  border: none;
  border-radius: var(--tile-radius-xs);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.panel-confirm-yes {
  background: color-mix(in srgb, var(--color-accent) 15%, transparent);
  color: var(--color-accent);
  border: 1px solid var(--color-accent);
}

.panel-confirm-yes:hover {
  background: color-mix(in srgb, var(--color-accent) 25%, transparent);
}

.panel-confirm-no {
  background: var(--color-bg-tertiary);
  color: var(--color-text-secondary);
}

.panel-confirm-no:hover {
  background: var(--color-bg-hover);
  color: var(--color-text-primary);
}

.panel-confirm-btn.default {
  background: var(--color-accent);
  color: #fff;
  border-color: var(--color-accent);
  box-shadow: 0 0 8px color-mix(in srgb, var(--color-accent) 30%, transparent);
}
</style>
