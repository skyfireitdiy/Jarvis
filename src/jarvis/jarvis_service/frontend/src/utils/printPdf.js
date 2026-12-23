/**
 * 浏览器打印导出 PDF 工具模块
 *
 * 需求：Markdown 预览 / 图片预览支持「导出 PDF」，且明确要求使用浏览器自带打印功能
 * （不引入 jsPDF / html2canvas 之类的库），PDF 由打印对话框里的「另存为 PDF」产生。
 *
 * 实现思路：
 * 1. 把待打印内容包成一份**自包含 HTML**（内联样式 + 图片 data URL），
 *    写入一个隐藏 iframe（同源 about:blank），避免污染当前页面、也避免 window.open
 *    被弹窗拦截。
 * 2. 等 iframe 内的图片全部加载完（或超时）后再调用 contentWindow.print()，
 *    否则图片可能还没解码，打印出来是空白。
 * 3. 打印结束（afterprint）或超时后移除 iframe，释放资源。
 *
 * 样式来源：
 * - 运行时把当前页面里匹配 `styleSelector` 的 <style> / <link rel=stylesheet> 原样复制
 *   到 iframe，保证与会话/预览完全一致的排版（含 highlight.js 主题、mermaid 样式等）。
 * - 但页面样式表里大量规则依赖运行时 CSS 变量（--color-bg-secondary 等，定义在
 *   :root/.app 上），且部分规则带 !important 且是深色底，直接照搬会出现
 *   「深色底 + 深色字」不可打印的问题。因此再追加一份 `PRINT_OVERRIDE_CSS`，
 *   用 !important 把正文改成白底深字，并给代码块/表格/引用补上浅色底。
 */

// 打印专用覆盖样式：白底、深色字、分页友好。
const PRINT_OVERRIDE_CSS = `
:root {
  color-scheme: light;
}
html, body {
  margin: 0 !important;
  padding: 0 !important;
  background: #ffffff !important;
  color: #1f2328 !important;
}
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
    "Hiragino Sans GB", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif !important;
  font-size: 14px !important;
  line-height: 1.7 !important;
  -webkit-print-color-adjust: exact !important;
  print-color-adjust: exact !important;
}
/* 正文容器：覆盖页面里 .message-body 的深色底与等宽字体，改为可打印的浅色排版 */
.message-body,
.message-body.markdown-content,
.markdown-content {
  color: #1f2328 !important;
  background: transparent !important;
  font-family: inherit !important;
  font-size: 14px !important;
  line-height: 1.7 !important;
}
.message-body.markdown-content h1,
.message-body.markdown-content h2,
.message-body.markdown-content h3,
.message-body.markdown-content h4,
.message-body.markdown-content h5,
.message-body.markdown-content h6,
.markdown-content h1,
.markdown-content h2,
.markdown-content h3,
.markdown-content h4,
.markdown-content h5,
.markdown-content h6 {
  color: #111827 !important;
  border-bottom: 1px solid #e5e7eb;
  padding-bottom: 4px;
}
.message-body.markdown-content strong,
.markdown-content strong {
  color: #111827 !important;
}
.message-body.markdown-content em,
.markdown-content em {
  color: #374151 !important;
}
.message-body.markdown-content a,
.markdown-content a {
  color: #0b62c4 !important;
  text-decoration: underline !important;
  border-bottom: none !important;
}
.message-body.markdown-content pre,
.markdown-content pre {
  background: #f6f8fa !important;
  border: 1px solid #d0d7de !important;
  border-left: 3px solid #9ca3af !important;
  border-radius: 6px !important;
  color: #1f2328 !important;
  overflow: visible !important;
  white-space: pre-wrap !important;
  word-break: break-word !important;
  page-break-inside: avoid;
}
.message-body.markdown-content pre code,
.markdown-content pre code {
  color: #1f2328 !important;
  background: transparent !important;
  border: none !important;
  padding: 0 !important;
}
.message-body.markdown-content code:not(pre code),
.markdown-content code:not(pre code) {
  background: #f1f3f5 !important;
  border: 1px solid #d0d7de !important;
  color: #b3306b !important;
  border-radius: 4px !important;
}
.message-body.markdown-content table:not(.diff-table),
.markdown-content table:not(.diff-table) {
  border-collapse: collapse !important;
  width: 100% !important;
  page-break-inside: auto;
}
.message-body.markdown-content table:not(.diff-table) th,
.message-body.markdown-content table:not(.diff-table) td,
.markdown-content table:not(.diff-table) th,
.markdown-content table:not(.diff-table) td {
  border: 1px solid #d0d7de !important;
  padding: 6px 10px !important;
  color: #1f2328 !important;
  background: transparent !important;
}
.message-body.markdown-content table:not(.diff-table) th,
.markdown-content table:not(.diff-table) th {
  background: #f6f8fa !important;
  color: #111827 !important;
  font-weight: 600 !important;
}
.message-body.markdown-content table:not(.diff-table) tr:nth-child(even),
.markdown-content table:not(.diff-table) tr:nth-child(even) {
  background: #fafbfc !important;
}
.message-body.markdown-content blockquote,
.markdown-content blockquote {
  color: #4b5563 !important;
  background: #f6f8fa !important;
  border-left: 3px solid #9ca3af !important;
}
.message-body.markdown-content li::marker,
.markdown-content li::marker {
  color: #4b5563 !important;
}
.message-body.markdown-content img,
.markdown-content img {
  max-width: 100% !important;
  page-break-inside: avoid;
}
.message-body.markdown-content hr,
.markdown-content hr {
  background: #d0d7de !important;
}
/* 图片预览场景：单张图片居中，尽量占满一页 */
.pdf-image-page {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 90vh;
  padding: 0;
}
.pdf-image-page img {
  max-width: 100%;
  max-height: 90vh;
  object-fit: contain;
}
/* 关键：解绑宿主页面带来的高度/溢出约束。
   预览弹窗内的内容容器（如 .md-preview-content）位于 .diff-modal-overflow:hidden
   + .diff-modal-body{flex:1;min-height:0;overflow:hidden} 的滚动容器里，
   这些规则被复制进 iframe 后会把正文限制成「一屏高度 + 内部滚动」，
   打印结果就只有一页（其余内容被裁掉）。这里统一放开高度与溢出。 */
html, body,
body > div,
.message-body,
.message-body.markdown-content,
.markdown-content,
.md-preview-content,
.md-preview-body {
  height: auto !important;
  max-height: none !important;
  min-height: 0 !important;
  overflow: visible !important;
  position: static !important;
  flex: none !important;
}
/* 列表：页面里 li 用 list-style-position: inside + 蓝色 marker，打印时统一成常规缩进 */
.message-body.markdown-content ol,
.message-body.markdown-content ul,
.markdown-content ol,
.markdown-content ul {
  padding-left: 24px !important;
  margin: 8px 0 !important;
}
.message-body.markdown-content li,
.markdown-content li {
  list-style-position: outside !important;
  color: #1f2328 !important;
}
.message-body.markdown-content li::marker,
.markdown-content li::marker {
  color: #4b5563 !important;
}
/* 表格行内允许跨页，避免整张大表被推到下一页或截断 */
.message-body.markdown-content table:not(.diff-table) tr,
.markdown-content table:not(.diff-table) tr {
  page-break-inside: avoid;
}
.message-body.markdown-content h1,
.message-body.markdown-content h2,
.message-body.markdown-content h3,
.markdown-content h1,
.markdown-content h2,
.markdown-content h3 {
  page-break-after: avoid;
}
/* 打印时隐藏一切交互控件（复制/导出按钮等） */
button,
.icon-btn,
.copy-message-btn,
.export-message-btn {
  display: none !important;
}
@page {
  margin: 14mm 12mm;
}
`
// PDF 原样打印的覆盖样式：PDF 自带版式，不能再叠加页边距；embed 占满整页。
// 追加在 PRINT_OVERRIDE_CSS 之后，用 !important 覆盖上面的 @page margin。
const PDF_PRINT_CSS = `
@page {
  margin: 0 !important;
}
html, body {
  margin: 0 !important;
  padding: 0 !important;
}
.pdf-print-embed {
  display: block;
  width: 100%;
  height: 100vh;
  border: 0;
}
`

/**
 * 从当前页面收集可复用的样式表（<style> 与同源 <link rel=stylesheet>）。
 *
 * @param {string} styleSelector 仅复制匹配该选择器的 <style> 元素；传空串表示全部复制
 * @returns {string} 可直接内联进 iframe 的 CSS 文本
 */
export function collectPageStyles(styleSelector = '') {
  if (typeof document === 'undefined') return ''
  const parts = []
  const nodes = document.querySelectorAll('style, link[rel="stylesheet"]')
  nodes.forEach((node) => {
    if (node.tagName === 'STYLE') {
      if (styleSelector && !node.matches(styleSelector)) return
      parts.push(node.textContent || '')
      return
    }
    // <link rel=stylesheet>：只处理同源可读的（跨域样式表无法读取 cssRules）
    const href = node.getAttribute('href') || ''
    if (!href) return
    try {
      const sheet = node.sheet
      if (!sheet || !sheet.cssRules) return
      const rules = []
      for (let i = 0; i < sheet.cssRules.length; i += 1) {
        rules.push(sheet.cssRules[i].cssText)
      }
      parts.push(rules.join('\n'))
    } catch (err) {
      // 跨域样式表读取失败：退化为 <link> 引用（iframe 同源，浏览器仍可加载）
      console.warn('[PRINT-PDF] 读取样式表失败，降级为 link 引用:', href, err)
      parts.push(`@import url("${href}");`)
    }
  })
  return parts.join('\n')
}

/**
 * 拼装一份完整的、自包含的打印 HTML 文档。
 *
 * @param {Object} opts
 * @param {string} opts.title 文档标题（同时用作打印页眉标题）
 * @param {string} opts.bodyHtml 正文 HTML（已渲染好的内容，图片应为可访问的 URL/data URL）
 * @param {string} [opts.styles] 额外样式（页面样式表 + 覆盖样式）
 * @param {string} [opts.bodyClass] 正文容器 class，默认 message-body markdown-content
 * @returns {string}
 */
export function buildPrintHtml({ title = 'Jarvis', bodyHtml = '', styles = '', bodyClass = 'message-body markdown-content' } = {}) {
  const safeTitle = String(title || 'Jarvis').replace(/[<>&]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;' })[c])
  return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>${safeTitle}</title>
<style>${styles}</style>
</head>
<body>
<div class="${bodyClass}">${bodyHtml}</div>
</body>
</html>`
}

/**
 * 等待 iframe 内所有图片加载完成（或超时）。
 * 图片未加载完就 print() 会打出空白/半截内容。
 *
 * @param {Document} doc iframe 的 document
 * @param {number} timeoutMs 最长等待时间
 * @returns {Promise<void>}
 */
export function waitForImages(doc, timeoutMs = 3000) {
  return new Promise((resolve) => {
    if (!doc) {
      resolve()
      return
    }
    const images = Array.from(doc.images || [])
    const pending = images.filter((img) => !img.complete)
    if (pending.length === 0) {
      resolve()
      return
    }
    let remaining = pending.length
    let done = false
    const finish = () => {
      if (done) return
      done = true
      resolve()
    }
    const timer = setTimeout(finish, timeoutMs)
    const onSettle = () => {
      remaining -= 1
      if (remaining <= 0) {
        clearTimeout(timer)
        finish()
      }
    }
    pending.forEach((img) => {
      img.addEventListener('load', onSettle, { once: true })
      img.addEventListener('error', onSettle, { once: true })
    })
  })
}

/**
 * 用浏览器打印功能把 HTML 打印成 PDF（用户在打印对话框里选「另存为 PDF」）。
 *
 * @param {Object} opts
 * @param {string} opts.html 完整 HTML 文档（通常由 buildPrintHtml 生成）
 * @param {number} [opts.imageTimeoutMs] 等待图片加载的最长时间
 * @param {number} [opts.cleanupDelayMs] 调用 print() 后移除 iframe 的延迟（部分浏览器
 *   print() 是异步的，过早移除会导致打印空白）
 * @returns {Promise<{ok: boolean, error?: string}>}
 */
export async function printHtmlAsPdf({ html, imageTimeoutMs = 3000, cleanupDelayMs = 1500 } = {}) {
  if (typeof document === 'undefined') {
    return { ok: false, error: '当前环境不支持打印' }
  }
  if (!html) {
    return { ok: false, error: '没有可导出的内容' }
  }
  const iframe = document.createElement('iframe')
  iframe.setAttribute('aria-hidden', 'true')
  iframe.setAttribute('title', 'print-frame')
  // 隐藏但仍参与渲染：display:none 的 iframe 在部分浏览器里无法打印，
  // 因此用「移出可视区 + 0 尺寸」的方式隐藏。
  iframe.style.position = 'fixed'
  iframe.style.right = '0'
  iframe.style.bottom = '0'
  iframe.style.width = '0'
  iframe.style.height = '0'
  iframe.style.border = '0'
  iframe.style.visibility = 'hidden'
  document.body.appendChild(iframe)

  let cleaned = false
  const cleanup = () => {
    if (cleaned) return
    cleaned = true
    try {
      if (iframe.parentNode) iframe.parentNode.removeChild(iframe)
    } catch (err) {
      console.warn('[PRINT-PDF] 移除打印 iframe 失败:', err)
    }
  }

  try {
    const doc = iframe.contentDocument || iframe.contentWindow?.document
    if (!doc) {
      cleanup()
      return { ok: false, error: '无法创建打印文档' }
    }
    doc.open()
    doc.write(html)
    doc.close()

    await waitForImages(doc, imageTimeoutMs)
    // 打印前确认内容高度已放开（宿主页面的 max-height/overflow 规则若被复制进来
    // 会把正文裁成一屏，导致只打印出第一页）。
    try {
      const body = doc.body
      if (body) {
        body.style.height = 'auto'
        body.style.maxHeight = 'none'
        body.style.overflow = 'visible'
        const h = Math.max(body.scrollHeight || 0, body.offsetHeight || 0)
        // 诊断用：若高度明显偏小（如 < 1500px），说明宿主页面的高度约束仍在生效
        console.info('[PRINT-PDF] 打印内容高度:', h, 'px')
      }
    } catch (err) {
      console.warn('[PRINT-PDF] 打印前调整正文高度失败:', err)
    }

    const win = iframe.contentWindow
    if (!win || typeof win.print !== 'function') {
      cleanup()
      return { ok: false, error: '当前浏览器不支持打印' }
    }
    // 打印结束后自动清理；部分浏览器不支持 afterprint，用超时兜底
    try {
      win.addEventListener('afterprint', cleanup, { once: true })
    } catch (err) {
      console.warn('[PRINT-PDF] 注册 afterprint 失败:', err)
    }
    win.focus()
    win.print()
    setTimeout(cleanup, cleanupDelayMs)
    return { ok: true }
  } catch (err) {
    console.error('[PRINT-PDF] 打印失败:', err)
    cleanup()
    return { ok: false, error: err?.message || '打印失败' }
  }
}

/**
 * 导出 Markdown 预览为 PDF（白底可打印排版）。
 *
 * @param {Object} opts
 * @param {string} opts.html 已渲染的 Markdown HTML
 * @param {string} [opts.title] 标题（文件名/文档标题）
 * @param {string} [opts.styleSelector] 需要复制的页面样式选择器（默认全部）
 * @returns {Promise<{ok: boolean, error?: string}>}
 */
export async function exportMarkdownAsPdf({ html, title = '', styleSelector = '', imageTimeoutMs } = {}) {
  const styles = [collectPageStyles(styleSelector), PRINT_OVERRIDE_CSS].join('\n')
  const doc = buildPrintHtml({ title: title || 'Markdown 预览', bodyHtml: html || '', styles })
  return printHtmlAsPdf({ html: doc, imageTimeoutMs })
}

/**
 * 导出图片预览为 PDF（一页一张原图，居中）。
 *
 * 说明：图片预览里的缩放/旋转只是查看状态（CSS transform），导出时输出**原图**，
 * 不带上用户当前的缩放与旋转。
 *
 * @param {Object} opts
 * @param {string} opts.src 图片 URL（data URL 或 http(s) URL）
 * @param {string} [opts.title] 标题
 * @param {string} [opts.styleSelector] 需要复制的页面样式选择器（默认全部）
 * @returns {Promise<{ok: boolean, error?: string}>}
 */
export async function exportImageAsPdf({ src, title = '', styleSelector = '', imageTimeoutMs } = {}) {
  if (!src) {
    return { ok: false, error: '没有可导出的图片' }
  }
  const styles = [collectPageStyles(styleSelector), PRINT_OVERRIDE_CSS].join('\n')
  const safeAlt = String(title || 'image').replace(/[<>&"]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' })[c])
  const bodyHtml = `<div class="pdf-image-page"><img src="${src}" alt="${safeAlt}"></div>`
  const doc = buildPrintHtml({ title: title || '图片预览', bodyHtml, styles, bodyClass: '' })
  return printHtmlAsPdf({ html: doc, imageTimeoutMs })
}
/**
 * 导出 PDF 预览为 PDF（浏览器打印，原样输出）。
 *
 * 说明：PDF 预览本身已是 PDF，这里不做任何转换/重排，只是把同一份字节塞进
 * 隐藏 iframe 的 <embed type="application/pdf">，由浏览器内置阅读器渲染后
 * 走打印对话框「另存为 PDF」（用于合并/重排/加水印等场景）。
 * 注意：部分浏览器对 iframe 内 <embed> 的打印支持有限（可能打出空白），
 * 此时提示用户改用阅读器自带的下载/打印入口。
 *
 * @param {Object} opts
 * @param {string} opts.src PDF 的 data URL（data:application/pdf;base64,...）
 * @param {string} [opts.title] 标题
 * @param {string} [opts.styleSelector] 需要复制的页面样式选择器（默认全部）
 * @returns {Promise<{ok: boolean, error?: string}>}
 */
export async function exportPdfAsPdf({ src, title = '', styleSelector = '', imageTimeoutMs } = {}) {
  if (!src) {
    return { ok: false, error: '没有可导出的 PDF' }
  }
  const styles = [collectPageStyles(styleSelector), PRINT_OVERRIDE_CSS, PDF_PRINT_CSS].join('\n')
  const safeTitle = String(title || 'PDF').replace(/[<>&"]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' })[c])
  const bodyHtml = `<embed class="pdf-print-embed" type="application/pdf" src="${src}" title="${safeTitle}">`
  const doc = buildPrintHtml({ title: title || 'PDF 预览', bodyHtml, styles, bodyClass: '' })
  return printHtmlAsPdf({ html: doc, imageTimeoutMs })
}
export { PRINT_OVERRIDE_CSS }
