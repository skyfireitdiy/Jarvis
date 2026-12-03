import { describe, it, expect, beforeEach, vi } from 'vitest'
import {
  applyCachedImages,
  replaceImagesInHtml,
  loadImageDataUrl,
  clearSessionImageCache,
  getCachedImageDataUrl,
  isImageUnavailable,
} from './sessionLocalImages.js'

beforeEach(() => {
  clearSessionImageCache()
})

describe('applyCachedImages', () => {
  it('无本地图片时原样返回且无待加载项', () => {
    const md = '# 标题\n\n![x](https://a.com/b.png)'
    const { markdown, pending } = applyCachedImages(md, '/home/u/proj')
    expect(markdown).toBe(md)
    expect(pending).toEqual([])
  })

  it('缓存未命中时保留原 URL 并登记待加载（相对路径按 baseDir 解析）', () => {
    const md = '![a](./imgs/a.png)'
    const { markdown, pending } = applyCachedImages(md, '/home/u/proj')
    expect(markdown).toBe(md)
    expect(pending).toEqual([{ url: './imgs/a.png', absPath: '/home/u/proj/imgs/a.png' }])
  })

  it('缓存命中时替换为 data URL', async () => {
    await loadImageDataUrl('/home/u/proj/imgs/a.png', async () => 'data:image/png;base64,AAA')
    const { markdown, pending } = applyCachedImages('![a](./imgs/a.png)', '/home/u/proj')
    expect(markdown).toBe('![a](data:image/png;base64,AAA)')
    expect(pending).toEqual([])
  })

  it('绝对路径图片不依赖 baseDir', async () => {
    await loadImageDataUrl('/opt/x.png', async () => 'data:image/png;base64,BBB')
    const { markdown } = applyCachedImages('![a](/opt/x.png)', '')
    expect(markdown).toContain('data:image/png;base64,BBB')
  })

  it('引用式图片定义也会被替换', async () => {
    await loadImageDataUrl('/home/u/proj/a.png', async () => 'data:image/png;base64,CCC')
    const md = '![x][id]\n\n[id]: ./a.png'
    const { markdown } = applyCachedImages(md, '/home/u/proj')
    expect(markdown).toContain('[id]: data:image/png;base64,CCC')
  })

  it('已失败的图片不再登记待加载', async () => {
    await loadImageDataUrl('/home/u/proj/bad.png', async () => null)
    const { pending } = applyCachedImages('![a](./bad.png)', '/home/u/proj')
    expect(pending).toEqual([])
  })

  it('空 markdown 安全返回', () => {
    expect(applyCachedImages('', '/x')).toEqual({ markdown: '', pending: [] })
    expect(applyCachedImages(null, '/x')).toEqual({ markdown: '', pending: [] })
  })
})

describe('replaceImagesInHtml', () => {
  it('替换 HTML 中的原始 URL', () => {
    const html = '<p><img src="./imgs/a.png" alt="a"></p>'
    const out = replaceImagesInHtml(html, new Map([['./imgs/a.png', 'data:image/png;base64,AAA']]))
    expect(out).toBe('<p><img src="data:image/png;base64,AAA" alt="a"></p>')
  })

  it('同时兼容 HTML 转义后的 URL（& → &amp;）', () => {
    const html = '<img src="a.png?x=1&amp;y=2">'
    const out = replaceImagesInHtml(html, new Map([['a.png?x=1&y=2', 'data:image/png;base64,AAA']]))
    expect(out).toBe('<img src="data:image/png;base64,AAA">')
  })

  it('空 replacements 或空 html 原样返回', () => {
    expect(replaceImagesInHtml('<p>x</p>', new Map())).toBe('<p>x</p>')
    expect(replaceImagesInHtml('', new Map([['a', 'b']]))).toBe('')
  })

  it('忽略空 url / 空 dataUrl 项', () => {
    const html = '<img src="a.png">'
    expect(replaceImagesInHtml(html, new Map([['', 'data:x']]))).toBe(html)
    expect(replaceImagesInHtml(html, new Map([['a.png', '']]))).toBe(html)
  })
})

describe('loadImageDataUrl', () => {
  it('成功时写入缓存并返回 data URL', async () => {
    const fetchImage = vi.fn(async () => 'data:image/png;base64,AAA')
    const out = await loadImageDataUrl('/a.png', fetchImage)
    expect(out).toBe('data:image/png;base64,AAA')
    expect(getCachedImageDataUrl('/a.png')).toBe('data:image/png;base64,AAA')
    expect(fetchImage).toHaveBeenCalledTimes(1)
  })

  it('第二次调用命中缓存，不再请求', async () => {
    const fetchImage = vi.fn(async () => 'data:image/png;base64,AAA')
    await loadImageDataUrl('/a.png', fetchImage)
    await loadImageDataUrl('/a.png', fetchImage)
    expect(fetchImage).toHaveBeenCalledTimes(1)
  })

  it('并发调用合并为一次请求', async () => {
    let resolveFetch
    const fetchImage = vi.fn(() => new Promise((r) => { resolveFetch = r }))
    const p1 = loadImageDataUrl('/a.png', fetchImage)
    const p2 = loadImageDataUrl('/a.png', fetchImage)
    resolveFetch('data:image/png;base64,AAA')
    expect(await p1).toBe('data:image/png;base64,AAA')
    expect(await p2).toBe('data:image/png;base64,AAA')
    expect(fetchImage).toHaveBeenCalledTimes(1)
  })

  it('失败返回 null 并标记不可用，后续不再重试', async () => {
    const fetchImage = vi.fn(async () => null)
    expect(await loadImageDataUrl('/bad.png', fetchImage)).toBeNull()
    expect(isImageUnavailable('/bad.png')).toBe(true)
    expect(await loadImageDataUrl('/bad.png', fetchImage)).toBeNull()
    expect(fetchImage).toHaveBeenCalledTimes(1)
  })

  it('抛异常时降级为失败，不向上抛出', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const fetchImage = vi.fn(async () => { throw new Error('boom') })
    expect(await loadImageDataUrl('/err.png', fetchImage)).toBeNull()
    expect(isImageUnavailable('/err.png')).toBe(true)
    warn.mockRestore()
  })

  it('空路径直接返回 null 且不请求', async () => {
    const fetchImage = vi.fn()
    expect(await loadImageDataUrl('', fetchImage)).toBeNull()
    expect(fetchImage).not.toHaveBeenCalled()
  })
})
