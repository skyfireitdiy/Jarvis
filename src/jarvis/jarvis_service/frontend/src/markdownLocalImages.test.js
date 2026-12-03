import { describe, it, expect } from 'vitest'
import {
  isLocalImagePath,
  resolveImagePath,
  collectLocalImageUrls,
  replaceLocalImageUrls,
  toDataUrl,
} from './markdownLocalImages.js'

describe('isLocalImagePath', () => {
  it('相对路径与绝对路径视为本地', () => {
    expect(isLocalImagePath('./imgs/a.png')).toBe(true)
    expect(isLocalImagePath('../imgs/a.png')).toBe(true)
    expect(isLocalImagePath('imgs/a.png')).toBe(true)
    expect(isLocalImagePath('/home/u/imgs/a.png')).toBe(true)
  })

  it('远程 / data / 其它协议不视为本地', () => {
    expect(isLocalImagePath('https://x.com/a.png')).toBe(false)
    expect(isLocalImagePath('http://x.com/a.png')).toBe(false)
    expect(isLocalImagePath('//cdn.x.com/a.png')).toBe(false)
    expect(isLocalImagePath('data:image/png;base64,AAA')).toBe(false)
    expect(isLocalImagePath('file:///home/u/a.png')).toBe(false)
    expect(isLocalImagePath('')).toBe(false)
  })
})

describe('resolveImagePath', () => {
  it('相对路径按 baseDir 解析为绝对路径', () => {
    expect(resolveImagePath('/home/u/docs', './imgs/a.png')).toBe('/home/u/docs/imgs/a.png')
    expect(resolveImagePath('/home/u/docs', 'imgs/a.png')).toBe('/home/u/docs/imgs/a.png')
  })

  it('处理 .. 与 . 段', () => {
    expect(resolveImagePath('/home/u/docs', '../imgs/a.png')).toBe('/home/u/imgs/a.png')
    expect(resolveImagePath('/home/u/docs', './a/./b/../c.png')).toBe('/home/u/docs/a/c.png')
  })

  it('绝对路径原样规范化', () => {
    expect(resolveImagePath('/home/u/docs', '/opt/imgs/a.png')).toBe('/opt/imgs/a.png')
    expect(resolveImagePath('/home/u/docs', '/opt//imgs/./a.png')).toBe('/opt/imgs/a.png')
  })

  it('baseDir 末尾斜杠不影响结果', () => {
    expect(resolveImagePath('/home/u/docs/', 'imgs/a.png')).toBe('/home/u/docs/imgs/a.png')
  })

  it('解码 URL 编码字符', () => {
    expect(resolveImagePath('/home/u/docs', 'imgs/%E5%9B%BE.png')).toBe('/home/u/docs/imgs/图.png')
  })

  it('空 url 返回空串', () => {
    expect(resolveImagePath('/home/u/docs', '')).toBe('')
  })
})

describe('collectLocalImageUrls', () => {
  it('收集行内图片中的本地路径，忽略远程', () => {
    const md = [
      '![a](./imgs/1.png)',
      '![b](https://x.com/2.png)',
      '![c](/abs/3.png)',
    ].join('\n')
    const { urls } = collectLocalImageUrls(md)
    expect(urls.sort()).toEqual(['./imgs/1.png', '/abs/3.png'])
  })

  it('收集引用式图片定义中的本地路径', () => {
    const md = '![alt][pic]\n\n[pic]: ./imgs/ref.png "标题"'
    const { urls, defs } = collectLocalImageUrls(md)
    expect(urls).toEqual(['./imgs/ref.png'])
    expect(defs.get('pic')).toBe('./imgs/ref.png')
  })

  it('去重', () => {
    const md = '![a](./i/1.png)\n![b](./i/1.png)'
    expect(collectLocalImageUrls(md).urls).toEqual(['./i/1.png'])
  })

  it('无图片返回空数组', () => {
    expect(collectLocalImageUrls('纯文本').urls).toEqual([])
  })
})

describe('replaceLocalImageUrls', () => {
  it('把行内图片本地 URL 替换为 data URL', () => {
    const md = '前 ![a](./i/1.png) 后'
    const out = replaceLocalImageUrls(md, new Map([['./i/1.png', 'data:image/png;base64,AAA']]))
    expect(out).toBe('前 ![a](data:image/png;base64,AAA) 后')
  })

  it('保留 title', () => {
    const md = '![a](./i/1.png "标题")'
    const out = replaceLocalImageUrls(md, new Map([['./i/1.png', 'data:image/png;base64,AAA']]))
    expect(out).toBe('![a](data:image/png;base64,AAA "标题")')
  })

  it('替换引用式定义', () => {
    const md = '[pic]: ./i/1.png "t"'
    const out = replaceLocalImageUrls(md, new Map([['./i/1.png', 'data:image/png;base64,AAA']]))
    expect(out).toBe('[pic]: data:image/png;base64,AAA "t"')
  })

  it('未命中的 URL 原样保留', () => {
    const md = '![a](./i/1.png) ![b](https://x.com/2.png)'
    const out = replaceLocalImageUrls(md, new Map([['./i/1.png', 'data:image/png;base64,AAA']]))
    expect(out).toContain('data:image/png;base64,AAA')
    expect(out).toContain('https://x.com/2.png')
  })

  it('空 replacements 原样返回', () => {
    const md = '![a](./i/1.png)'
    expect(replaceLocalImageUrls(md, new Map())).toBe(md)
    expect(replaceLocalImageUrls(md, null)).toBe(md)
  })
})

describe('toDataUrl', () => {
  it('组装 data URL', () => {
    expect(toDataUrl('image/png', 'AAA')).toBe('data:image/png;base64,AAA')
  })

  it('缺省 mime 回退 octet-stream', () => {
    expect(toDataUrl('', 'AAA')).toBe('data:application/octet-stream;base64,AAA')
  })
})
