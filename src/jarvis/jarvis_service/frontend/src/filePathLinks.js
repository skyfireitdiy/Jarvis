// 会话消息中的「文件路径」识别与链接化。
//
// 目标：会话渲染出来的普通文本里若出现文件路径，点击时在编辑器中打开该文件
// （diff 的文件路径此前已支持点击，这里把能力扩展到所有文件）。
//
// 实现要点：
// - 只处理「纯文本」消息（output_type 非 DIFF、lang 非 markdown/代码语言），
//   代码块与 Markdown 正文不做改写，避免误伤代码内容。
// - 识别两类路径：
//   1) 绝对路径：/a/b/c.py（可带 :行号 / :行号:列号 后缀）；
//   2) 相对路径：src/a/b.py、./a/b.py、a/b/c.md（至少含一个 `/` 且带已知扩展名）。
// - 识别结果包成 <span class="jarvis-file-link" data-jarvis-file-path="...">，
//   点击由 SessionPanel 事件委托捕获（与 diff 的 data-diff-file-path 同一套机制）。
// - 是否真实存在由点击时向后端 file-stat 校验（见 useWorkspaceEditor.openFileLink），
//   不存在的路径不打开、只提示，避免误报。

// 已知文件扩展名（小写，不含点）。用于降低「a/b」这类非路径文本的误判率。
const KNOWN_EXTENSIONS = new Set([
  // 代码
  'py', 'pyi', 'js', 'mjs', 'cjs', 'jsx', 'ts', 'tsx', 'vue', 'java', 'kt', 'kts',
  'c', 'h', 'cc', 'cpp', 'cxx', 'hpp', 'hh', 'cs', 'go', 'rs', 'rb', 'php', 'swift',
  'scala', 'lua', 'pl', 'r', 'dart', 'ex', 'exs', 'erl', 'hs', 'clj', 'groovy',
  // 脚本 / 配置
  'sh', 'bash', 'zsh', 'fish', 'ps1', 'bat', 'cmd',
  'json', 'yaml', 'yml', 'toml', 'ini', 'cfg', 'conf', 'env', 'properties',
  'xml', 'html', 'htm', 'css', 'scss', 'sass', 'less', 'sql', 'graphql', 'proto',
  // 文档 / 数据
  'md', 'markdown', 'rst', 'txt', 'log', 'csv', 'tsv', 'pdf',
  // 构建 / 容器
  'lock', 'gradle', 'cmake', 'mk', 'dockerfile', 'tf', 'tfvars',
  // 其它
  'svg', 'png', 'jpg', 'jpeg', 'gif', 'webp', 'ico', 'ipynb', 'patch', 'diff',
])

// 纯文本消息的换行转 <br>。
// 纯文本消息（lang=text 等）不走 markdown 渲染，HTML 中连续空白会被折叠，
// 因此必须显式把换行转成 <br>，否则多行内容（如 markdown 表格、用户多行输入回显）
// 会被压成一行显示。此前用 diffRenderer.escapeHtml（内部已做 \n -> <br>），
// 改用 linkifyFilePaths 后丢失了该行为，这里补回。
function newlineToBr(html) {
  return String(html ?? '').replace(/\r\n|\r|\n/g, '<br>')
}

// 路径前缀边界：行首或空白/引号/括号/等号/中英文标点，避免把 URL、单词内部当成路径
// 注意：< 不能作为边界（它已用于占位符 <wxid>），故这里不包含 <
const BOUNDARY = '(^|[\\s"\'`(\\[{=,，:：、])'
// 路径字符类：Unicode 字母数字 + 常见路径字符。
// 不能用 \w（只匹配 [A-Za-z0-9_]），否则「对象库/软件单元/组件/lcm.md」这类
// 中文目录/文件名完全无法识别，点击与右键菜单都不会生效。
// 不含 < >：占位符（如 decrypted/<wxid>/shadow.db）里的尖括号必须留给 HTML 转义，
// 否则会被当成路径的一部分输出成裸 < >，破坏 v-html 渲染。
const PATH_CHARS = '\\p{L}\\p{N}_.@+\\-~%'
// 绝对路径：以 / 开头，至少两级（/a/b），允许常见路径字符；可选 :行号[:列号] 后缀。
// 要求至少两级可避免把 HTML 结束标签（</script>）、正则片段（/g）等误判为文件路径。
const ABS_PATH_RE = new RegExp(
  `${BOUNDARY}(\\/[${PATH_CHARS}]+(?:\\/[${PATH_CHARS}]+)+)(:\\d+(?::\\d+)?)?`,
  'gu',
)
// 相对路径：至少一级目录 + 文件名，且带已知扩展名；可选 :行号[:列号] 后缀。
// 段内允许 < >（占位符 <wxid> 这类），但整段必须以字母数字/下划线等收尾，
// 避免把 <script> 之类标签或「a/b<」误判为路径。
const REL_PATH_RE = new RegExp(
  `${BOUNDARY}((?:\\.{1,2}\\/)?[${PATH_CHARS}]+(?:\\/[${PATH_CHARS}<>&]+)*\\/[${PATH_CHARS}]+)(:\\d+(?::\\d+)?)?`,
  'gu',
)

// HTML 转义（与 diffRenderer.escapeHtml 行为一致，这里独立实现避免循环依赖）
function escapeHtml(text) {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

// 取路径最后一段的扩展名（小写，不含点）；无扩展名返回空串
function extOf(path) {
  const base = String(path || '').split('/').pop() || ''
  const idx = base.lastIndexOf('.')
  if (idx <= 0 || idx === base.length - 1) return ''
  return base.slice(idx + 1).toLowerCase()
}

// 判断相对路径是否像「真实文件路径」：必须有已知扩展名
function looksLikeRelativeFilePath(path) {
  return KNOWN_EXTENSIONS.has(extOf(path))
}

// 判断某个位置是否落在 URL（http://、https://、ws://、wss://、file://）内部，
// 避免把 URL 的路径段当成可打开的文件路径。
function isInsideUrl(source, pos) {
  const head = source.slice(0, pos)
  const match = head.match(/(?:https?|wss?|ftp|file):\/\/\S*$/)
  return !!match
}

// 把一段纯文本转成带文件链接的 HTML（其余内容原样转义保留）。
// 返回 { html, count }，count 为识别到的路径数量（0 表示无需改写）。
export function linkifyFilePaths(text) {
  const source = String(text ?? '')
  if (!source) return { html: '', count: 0 }

  // 收集所有候选匹配（绝对路径优先，相对路径不与其重叠）
  const matches = []
  const occupied = []
  const overlaps = (start, end) => occupied.some(([s, e]) => start < e && end > s)

  ABS_PATH_RE.lastIndex = 0
  let m
  while ((m = ABS_PATH_RE.exec(source)) !== null) {
    const path = m[2]
    // 排除纯目录（以 / 结尾已被正则排除）与明显不是文件的片段（如 //）
    if (!path || path === '/' || path.length < 2) continue
    // URL 中的路径段（如 http://host/api/x）不算文件路径
    if (isInsideUrl(source, m.index + m[1].length)) continue
    const start = m.index + m[1].length
    const end = start + path.length
    matches.push({ start, end, path })
    occupied.push([start, end])
  }

  REL_PATH_RE.lastIndex = 0
  while ((m = REL_PATH_RE.exec(source)) !== null) {
    const path = m[2]
    if (!looksLikeRelativeFilePath(path)) continue
    if (isInsideUrl(source, m.index + m[1].length)) continue
    const start = m.index + m[1].length
    const end = start + path.length
    if (overlaps(start, end)) continue
    matches.push({ start, end, path })
    occupied.push([start, end])
  }

  if (matches.length === 0) return { html: newlineToBr(escapeHtml(source)), count: 0 }

  matches.sort((a, b) => a.start - b.start)
  let html = ''
  let cursor = 0
  for (const item of matches) {
    if (item.start < cursor) continue
    html += escapeHtml(source.slice(cursor, item.start))
    html +=
      `<span class="jarvis-file-link" data-jarvis-file-path="${escapeHtml(item.path)}" ` +
      `title="点击在编辑器中打开">${escapeHtml(item.path)}</span>`
    cursor = item.end
  }
  html += escapeHtml(source.slice(cursor))
  return { html: newlineToBr(html), count: matches.length }
}

// ===== Markdown 正文中的路径链接化 =====
// 会话里 Agent 的回复通常是 Markdown（lang=markdown），走 marked 渲染。
// 这里提供一个 marked 扩展：只处理「行内代码」(`...`) 与「纯文本 token」，
// 代码块（fenced/indented）不处理，避免误伤代码内容。
//
// 行内代码规则：内容整体是一个文件路径时才链接化（如 `/a/b/c.md`、
// `src/x/y.py:12`），否则原样保留为 <code>。
const INLINE_CODE_PATH_RE = /^(?:\/[\p{L}\p{N}_.@+\-~%]+(?:\/[\p{L}\p{N}_.@+\-~%]+)+|(?:\.{1,2}\/)?[\p{L}\p{N}_.@+\-~%]+(?:\/[\p{L}\p{N}_.@+\-~%]+)+)(?::\d+(?::\d+)?)?$/u

// ===== 超链接（http/https/mailto 等）在新标签页打开 =====
// 会话消息里的 <a> 点击后默认在当前页跳转，会把整个 Jarvis 界面替换成目标页面，
// 用户只能靠后退键回来（甚至丢失未发送的输入）。这里统一给外链补上
// target="_blank" + rel="noopener noreferrer"，由浏览器在新标签页打开。
// 安全：rel 中的 noopener 防止目标页通过 window.opener 反向操作本页。
// 只对 http/https/mailto/tel 等真正的外链生效；站内锚点（#xxx）与相对链接
// （如 ./docs/a.html）保持原行为，避免把站内导航也弹到新标签页。
const EXTERNAL_LINK_RE = /^(?:https?:|mailto:|tel:)/i
function isExternalHref(href) {
  return EXTERNAL_LINK_RE.test(String(href ?? '').trim())
}
// 给一段 HTML 中的所有外链 <a> 补 target/rel（已带 target 的保持不变）。
// 用于 marked 渲染结果与纯文本消息的最终 HTML 后处理，保证两条渲染路径一致。
export function openLinksInNewTab(html) {
  const source = String(html ?? '')
  if (!source || source.indexOf('<a ') === -1) return source
  return source.replace(/<a\s([^>]*)>/gi, (tag, attrs) => {
    // 已显式声明 target 的链接尊重原声明（如插件自行指定）
    if (/\btarget\s*=/i.test(attrs)) return tag
    const hrefMatch = attrs.match(/\bhref\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))/i)
    const href = hrefMatch ? (hrefMatch[2] ?? hrefMatch[3] ?? hrefMatch[4] ?? '') : ''
    if (!isExternalHref(href)) return tag
    return `<a ${attrs} target="_blank" rel="noopener noreferrer">`
  })
}
// 把一段纯文本中的路径替换为链接 HTML（复用 linkifyFilePaths 的识别规则）
function linkifyPlainTextSegment(text) {
  const { html, count } = linkifyFilePaths(text)
  return count > 0 ? html : null
}

// marked 扩展：返回 { renderer }，由调用方 marked.use() 注册。
// 说明：marked v11 的扩展 API 为 renderer 覆盖，这里覆盖 code（行内）与 text。
export function createFileLinkMarkedExtension() {
  return {
    renderer: {
      // 行内代码：整体是文件路径时输出链接，否则维持原样。
      // 注意：返回 false 让 marked 走默认 codespan 渲染（由 marked 统一转义），
      // 不能自己拼 `<code>${escapeHtml(raw)}</code>`——marked 会对返回的 HTML
      // 再做一次实体转义，导致 `<wxid>` 变成 `&amp;lt;wxid&amp;gt;`（双重转义）。
      // 返回 true 表示「已处理」，此时返回值不再被转义，因此链接 span 需自行转义。
      codespan(token) {
        const raw = String(token ?? '')
        const path = raw.trim()
        if (INLINE_CODE_PATH_RE.test(path)) {
          return (
            `<span class="jarvis-file-link" data-jarvis-file-path="${escapeHtml(path)}" ` +
            `title="点击在编辑器中打开">${escapeHtml(path)}</span>`
          )
        }
        return false
      },
      // 超链接：外链（http/https/mailto/tel）在新标签页打开，避免把整个
      // Jarvis 界面替换成目标页面；站内锚点与相对链接保持默认行为。
      // 返回 false 让 marked 走默认 link 渲染（由 marked 统一转义），
      // 这里只负责改写在标记层面无法表达 target 的场景。
      link(href, title, text) {
        if (!isExternalHref(href)) return false
        const safeHref = escapeHtml(href)
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : ''
        // text 是已渲染的行内 HTML（可能含强调/代码），不能再转义
        return (
          `<a href="${safeHref}"${titleAttr} target="_blank" rel="noopener noreferrer">` +
          `${text}</a>`
        )
      },
      // 纯文本 token：识别其中的路径并链接化（不改变其余文本）。
      // 注意：marked 会对 text token 的输出再做一次实体转义（escape），
      // 因此这里不能预先 escapeHtml，否则会出现 &amp;lt; 双重转义。
      text(token) {
        const raw = String(token ?? '')
        const linked = linkifyPlainTextSegment(raw)
        return linked === null ? raw : linked
      },
    },
  }
}
