/**
 * 导出会话消息为 Markdown 工具模块
 * 把消息数组（可已按过滤条件筛选）转换为人类可读的 Markdown 文本并触发浏览器下载。
 *
 * 设计目标：导出的文档应「像一份对话记录」——用户与 Agent 的原文完整保留，
 * Agent 的每一步工具调用/终端执行以简洁步骤呈现，而运行统计类噪音
 * （模型响应耗时、文件读取成功提示等）默认过滤，避免淹没真正的内容。
 */

// 各 output_type 的归类：决定导出时的呈现方式
// - user：用户输入原文
// - agent：Agent 回复原文（STREAM / RESULT / 其它模型输出）
// - tool：工具调用（一步操作）
// - execution：终端执行
// - diff：代码变更
// - error/warning：错误与警告（保留，提醒问题）
// - noise：纯运行状态/统计，导出时默认跳过
const USER_TYPES = new Set(['user_input', 'user'])
const AGENT_TYPES = new Set(['stream', 'result'])
const TOOL_TYPES = new Set(['tool'])
const EXEC_TYPES = new Set(['execution'])
const DIFF_TYPES = new Set(['diff'])
const ALERT_TYPES = new Set(['error', 'warning'])
// 运行状态/统计类：不是「Agent 做了什么」的实质步骤，默认不导出
const NOISE_TYPES = new Set([
  'success', 'info', 'progress', 'statistics', 'debug',
  'start', 'target', 'stop', 'retry', 'rollback', 'system', 'planning', 'code', 'directory',
])

function normType(item) {
  return String(item?.output_type || '').toLowerCase()
}

// 时间戳格式化为本地可读时间；无法解析时返回空串
function formatTime(ts) {
  if (ts == null || ts === '') return ''
  let ms = null
  if (typeof ts === 'number') ms = ts
  else {
    const n = Number(ts)
    if (!Number.isNaN(n) && String(ts).trim() !== '') ms = n
    else {
      const d = new Date(ts)
      if (!Number.isNaN(d.getTime())) ms = d.getTime()
    }
  }
  if (ms == null) return ''
  const d = new Date(ms)
  const pad = (v) => String(v).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

// DIFF 消息：text 为 side_by_side 结构化 JSON，尽量还原为文件路径 + 统计
function diffToMarkdown(text) {
  try {
    const data = JSON.parse(text || '{}')
    if (data && data.file_path) {
      const stats = (data.additions != null || data.deletions != null)
        ? ` (+${data.additions || 0} / -${data.deletions || 0})`
        : ''
      return `\`${data.file_path}\`${stats}`
    }
  } catch (e) { /* 回退到原文 */ }
  return text || ''
}

// 工具调用：把后端给出的可读文本清理为紧凑的单步骤描述。
// 后端 text 形如「🔧 执行工具 xxx\n   action = ...\n   ...」。
// 导出时保留工具名与关键参数，去掉多余首尾空白，参数缩进统一为两空格。
function toolToMarkdown(text) {
  const raw = String(text || '').trim()
  if (!raw) return ''
  const lines = raw.split('\n').map((l) => l.replace(/\s+$/, ''))
  // 第一行通常是「🔧 执行工具 xxx」，原样保留；其余参数行统一缩进
  return lines.map((l, i) => (i === 0 ? l : `  ${l.trim()}`)).join('\n')
}

// 单条消息转 Markdown 片段；返回 null 表示该消息应被跳过
function messageToMarkdown(item) {
  const t = normType(item)
  if (NOISE_TYPES.has(t)) return null

  const time = formatTime(item.timestamp)
  const timeSuffix = time ? ` · ${time}` : ''
  const agent = item.agent_name ? `（${item.agent_name}）` : ''

  // 用户输入：原文，用引用块突出，保留换行
  if (USER_TYPES.has(t)) {
    const body = String(item.text || '').replace(/\s+$/, '')
    if (!body) return null
    const quoted = body.split('\n').map((l) => `> ${l}`).join('\n')
    return `## 👤 用户${timeSuffix}\n\n${quoted}\n`
  }

  // Agent 回复：原文（Markdown），直接呈现
  if (AGENT_TYPES.has(t)) {
    const body = String(item.text || '').replace(/\s+$/, '')
    if (!body) return null
    return `## 🤖 Agent${agent}${timeSuffix}\n\n${body}\n`
  }

  // 工具调用：紧凑步骤
  if (TOOL_TYPES.has(t)) {
    const body = toolToMarkdown(item.text)
    if (!body) return null
    return `**🔧 工具调用**${timeSuffix}\n\n${body}\n`
  }

  // 终端执行：代码块
  if (EXEC_TYPES.has(t)) {
    const body = String(item.text || '').replace(/\s+$/, '')
    if (!body) return null
    return `**▶ 终端执行**${timeSuffix}\n\n\`\`\`\n${body}\n\`\`\`\n`
  }

  // 代码变更
  if (DIFF_TYPES.has(t)) {
    const body = diffToMarkdown(item.text)
    if (!body) return null
    return `**📝 代码变更**${timeSuffix}\n\n${body}\n`
  }

  // 错误 / 警告：保留，提醒问题
  if (ALERT_TYPES.has(t)) {
    const body = String(item.text || '').replace(/\s+$/, '')
    if (!body) return null
    const icon = t === 'error' ? '❌' : '⚠️'
    const label = t === 'error' ? '错误' : '警告'
    return `**${icon} ${label}**${timeSuffix}\n\n${body}\n`
  }

  // 其它未知类型：保留原文，标注类型，避免信息丢失
  const body = String(item.text || '').replace(/\s+$/, '')
  if (!body) return null
  return `**${item.output_type || '消息'}**${timeSuffix}\n\n${body}\n`
}

/**
 * 把消息数组转换为完整 Markdown 文档
 * @param {Array} messages 消息数组
 * @param {Object} meta { title, subtitle }
 * @returns {string}
 */
export function messagesToMarkdown(messages, meta = {}) {
  const list = Array.isArray(messages) ? messages : []
  const title = meta.title || 'Jarvis 会话'
  const lines = []
  lines.push(`# ${title}`)
  if (meta.subtitle) lines.push(`\n> ${meta.subtitle}`)
  lines.push(`\n> 导出时间：${formatTime(Date.now())}　消息数：${list.length}\n`)

  const blocks = []
  for (const item of list) {
    const block = messageToMarkdown(item)
    if (block) blocks.push(block)
  }

  if (!blocks.length) {
    lines.push('\n_（没有可导出的消息）_\n')
    return lines.join('\n')
  }

  lines.push('\n---\n')
  lines.push(blocks.join('\n---\n'))
  return lines.join('\n')
}

// 触发浏览器下载文本文件
function downloadText(text, filename) {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename || `jarvis-session-${Date.now()}.md`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

/**
 * 导出消息为 Markdown 文件并下载
 * @param {Array} messages 消息数组
 * @param {Object} meta { title, subtitle, filename }
 * @returns {{ok: boolean, error?: string}}
 */
export function exportMessagesAsMarkdown(messages, meta = {}) {
  try {
    const text = messagesToMarkdown(messages, meta)
    const filename = `${meta.filename || `jarvis-session-${Date.now()}`}.md`
    downloadText(text, filename)
    return { ok: true }
  } catch (err) {
    console.error('[EXPORT-MD] 导出失败:', err)
    return { ok: false, error: '导出失败' }
  }
}
