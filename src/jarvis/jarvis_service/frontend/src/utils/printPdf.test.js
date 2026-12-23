import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  collectPageStyles,
  buildPrintHtml,
  waitForImages,
  printHtmlAsPdf,
  exportMarkdownAsPdf,
  exportImageAsPdf,
  exportPdfAsPdf,
  PRINT_OVERRIDE_CSS,
} from './printPdf.js'

describe('buildPrintHtml', () => {
  it('生成完整 HTML 文档并内联样式', () => {
    const html = buildPrintHtml({ title: '标题', bodyHtml: '<p>正文</p>', styles: '.a{color:red}' })
    expect(html.startsWith('<!DOCTYPE html>')).toBe(true)
    expect(html).toContain('<title>标题</title>')
    expect(html).toContain('<style>.a{color:red}</style>')
    expect(html).toContain('<p>正文</p>')
    expect(html).toContain('class="message-body markdown-content"')
  })

  it('标题中的 HTML 特殊字符被转义', () => {
    const html = buildPrintHtml({ title: '<script>&', bodyHtml: '' })
    expect(html).toContain('&lt;script&gt;&amp;')
    expect(html).not.toContain('<title><script>')
  })

  it('可自定义正文容器 class（图片场景传空）', () => {
    const html = buildPrintHtml({ bodyHtml: '<img>', bodyClass: '' })
    expect(html).toContain('<div class="">')
  })

  it('缺省标题为 Jarvis', () => {
    expect(buildPrintHtml({})).toContain('<title>Jarvis</title>')
  })
})

describe('collectPageStyles', () => {
  afterEach(() => {
    document.head.innerHTML = ''
  })

  it('收集页面内 <style> 内容', () => {
    const style = document.createElement('style')
    style.textContent = '.x{color:blue}'
    document.head.appendChild(style)
    expect(collectPageStyles()).toContain('.x{color:blue}')
  })

  it('styleSelector 只收集匹配的 <style>', () => {
    const a = document.createElement('style')
    a.className = 'keep'
    a.textContent = '.keep-me{}'
    const b = document.createElement('style')
    b.className = 'skip'
    b.textContent = '.skip-me{}'
    document.head.appendChild(a)
    document.head.appendChild(b)
    const css = collectPageStyles('style.keep')
    expect(css).toContain('.keep-me{}')
    expect(css).not.toContain('.skip-me{}')
  })

  it('无样式时返回空串', () => {
    expect(collectPageStyles()).toBe('')
  })
})

describe('waitForImages', () => {
  it('无图片时立即 resolve', async () => {
    const doc = document.implementation.createHTMLDocument('t')
    await expect(waitForImages(doc, 100)).resolves.toBeUndefined()
  })

  it('doc 为空时立即 resolve', async () => {
    await expect(waitForImages(null, 100)).resolves.toBeUndefined()
  })

  it('图片加载完成后 resolve', async () => {
    const doc = document.implementation.createHTMLDocument('t')
    const img = doc.createElement('img')
    doc.body.appendChild(img)
    // jsdom 中 img.complete 默认为 true（无 src），这里手动模拟未完成
    Object.defineProperty(img, 'complete', { value: false, configurable: true })
    const p = waitForImages(doc, 200)
    img.dispatchEvent(new Event('load'))
    await expect(p).resolves.toBeUndefined()
  })

  it('图片报错也 resolve（不阻塞打印）', async () => {
    const doc = document.implementation.createHTMLDocument('t')
    const img = doc.createElement('img')
    doc.body.appendChild(img)
    Object.defineProperty(img, 'complete', { value: false, configurable: true })
    const p = waitForImages(doc, 200)
    img.dispatchEvent(new ErrorEvent('error'))
    await expect(p).resolves.toBeUndefined()
  })

  it('超时后 resolve', async () => {
    vi.useFakeTimers()
    const doc = document.implementation.createHTMLDocument('t')
    const img = doc.createElement('img')
    doc.body.appendChild(img)
    Object.defineProperty(img, 'complete', { value: false, configurable: true })
    const p = waitForImages(doc, 50)
    vi.advanceTimersByTime(60)
    await expect(p).resolves.toBeUndefined()
    vi.useRealTimers()
  })
})

describe('printHtmlAsPdf', () => {
  let printSpy
  let originalPrint

  beforeEach(() => {
    // jsdom 的 iframe contentWindow 没有 print，这里在原型上补一个
    originalPrint = window.HTMLIFrameElement.prototype.print
    printSpy = vi.fn()
    // 通过 contentWindow 拿到的是 window 对象，直接在 window 上打桩不可靠，
    // 因此拦截 HTMLIFrameElement 的 contentWindow 访问
    Object.defineProperty(window.HTMLIFrameElement.prototype, 'contentWindow', {
      configurable: true,
      get() {
        const win = {
          document: this._doc || (this._doc = document.implementation.createHTMLDocument('print')),
          print: printSpy,
          focus: vi.fn(),
          addEventListener: vi.fn(),
        }
        return win
      },
    })
  })

  afterEach(() => {
    delete window.HTMLIFrameElement.prototype.contentWindow
    if (originalPrint) window.HTMLIFrameElement.prototype.print = originalPrint
    document.body.innerHTML = ''
  })

  it('空 html 返回失败', async () => {
    const r = await printHtmlAsPdf({ html: '' })
    expect(r.ok).toBe(false)
    expect(r.error).toBeTruthy()
  })

  it('正常打印：调用 print 并清理 iframe', async () => {
    vi.useFakeTimers()
    const r = await printHtmlAsPdf({ html: '<html><body>x</body></html>', cleanupDelayMs: 100 })
    expect(r.ok).toBe(true)
    expect(printSpy).toHaveBeenCalledTimes(1)
    // 清理是延迟执行的（部分浏览器 print() 异步），推进定时器后 iframe 被移除
    vi.advanceTimersByTime(150)
    expect(document.body.querySelector('iframe')).toBeNull()
    vi.useRealTimers()
  })
})

describe('exportMarkdownAsPdf / exportImageAsPdf', () => {
  beforeEach(() => {
    Object.defineProperty(window.HTMLIFrameElement.prototype, 'contentWindow', {
      configurable: true,
      get() {
        const win = {
          document: this._doc || (this._doc = document.implementation.createHTMLDocument('print')),
          print: vi.fn(),
          focus: vi.fn(),
          addEventListener: vi.fn(),
        }
        return win
      },
    })
  })

  afterEach(() => {
    delete window.HTMLIFrameElement.prototype.contentWindow
    document.body.innerHTML = ''
  })

  it('覆盖样式解除宿主页面的高度/溢出约束（否则只能打印一页）', () => {
    // 预览弹窗的容器规则（max-height:90vh + overflow:hidden）被复制进 iframe 时
    // 会把正文裁成一屏，必须被 !important 覆盖
    expect(PRINT_OVERRIDE_CSS).toContain('max-height: none !important')
    expect(PRINT_OVERRIDE_CSS).toContain('overflow: visible !important')
    expect(PRINT_OVERRIDE_CSS).toContain('.md-preview-content')
    expect(PRINT_OVERRIDE_CSS).toContain('@page')
  })

  it('Markdown 导出会带上白底覆盖样式', async () => {
    const r = await exportMarkdownAsPdf({ html: '<h1>标题</h1>', title: 't' })
    expect(r.ok).toBe(true)
    expect(PRINT_OVERRIDE_CSS).toContain('background: #ffffff')
  })

  it('图片导出缺 src 时失败', async () => {
    const r = await exportImageAsPdf({ src: '' })
    expect(r.ok).toBe(false)
  })

  it('图片导出正常', async () => {
    const r = await exportImageAsPdf({ src: 'data:image/png;base64,AAA', title: '图', imageTimeoutMs: 10 })
    expect(r.ok).toBe(true)
  })
  it('PDF 导出缺 src 时失败', async () => {
    const r = await exportPdfAsPdf({ src: '' })
    expect(r.ok).toBe(false)
  })
  it('PDF 导出正常（原样 embed，不重排）', async () => {
    const r = await exportPdfAsPdf({ src: 'data:application/pdf;base64,AAA', title: '文档', imageTimeoutMs: 10 })
    expect(r.ok).toBe(true)
  })
})
