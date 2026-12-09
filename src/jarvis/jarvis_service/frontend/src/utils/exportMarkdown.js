/**
 * 导出会话消息为 Markdown 工具模块
 * 把消息数组（可已按过滤条件筛选）转换为 Markdown 文本并触发浏览器下载。
 */

// output_type 中文名（与 SessionPanel 的类型标签保持一致）
const TYPE_LABELS = {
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

function typeLabel(item) {
  const t = String(item.output_type || '').toLowerCase()
  return TYPE_LABELS[t] || item.output_type || '消息'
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

// 单条消息转 Markdown 片段
function messageToMarkdown(item) {
  const label = typeLabel(item)
  const time = formatTime(item.timestamp)
  const agent = item.agent_name ? ` · ${item.agent_name}` : ''
  const meta = time ? ` · ${time}` : ''

  const isDiff = String(item.output_type || '').toUpperCase() === 'DIFF'
  let body = isDiff ? diffToMarkdown(item.text) : String(item.text || '')
  body = body.replace(/\s+$/, '')

  const header = `### ${label}${agent}${meta}`
  return `${header}\n\n${body || '_（无文本内容）_'}\n`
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
  if (!list.length) {
    lines.push('\n_（没有可导出的消息）_\n')
    return lines.join('\n')
  }
  lines.push('\n---\n')
  for (const item of list) {
    lines.push(messageToMarkdown(item))
    lines.push('---\n')
  }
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
