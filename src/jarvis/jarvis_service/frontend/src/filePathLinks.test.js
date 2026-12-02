import { describe, it, expect } from 'vitest'
import { Marked } from 'marked'
import { linkifyFilePaths, createFileLinkMarkedExtension } from './filePathLinks.js'

// 从 html 中抽出所有被识别为文件链接的路径
function links(html) {
  const out = []
  const re = /data-jarvis-file-path="([^"]*)"/g
  let m
  while ((m = re.exec(html)) !== null) out.push(m[1])
  return out
}

describe('linkifyFilePaths', () => {
  it('识别绝对路径', () => {
    const { html, count } = linkifyFilePaths('见 /home/u/a/b.py 文件')
    expect(count).toBe(1)
    expect(links(html)).toEqual(['/home/u/a/b.py'])
    expect(html).toContain('class="jarvis-file-link"')
  })

  it('识别相对路径（含已知扩展名）', () => {
    const { html, count } = linkifyFilePaths('修改 src/jarvis/app.py 即可')
    expect(count).toBe(1)
    expect(links(html)).toEqual(['src/jarvis/app.py'])
  })

  it('识别 ./ 与 ../ 前缀', () => {
    expect(links(linkifyFilePaths('./a/b.md').html)).toEqual(['./a/b.md'])
    expect(links(linkifyFilePaths('../x/y.json').html)).toEqual(['../x/y.json'])
  })

  it('保留 :行号[:列号] 后缀在链接之外', () => {
    const { html } = linkifyFilePaths('看 src/a/b.py:12:5 处')
    expect(links(html)).toEqual(['src/a/b.py'])
    expect(html).toContain('</span>:12:5')
  })

  it('不把 URL 内部路径当作文件', () => {
    const { count } = linkifyFilePaths('访问 https://example.com/api/v1/users.json 看看')
    expect(count).toBe(0)
  })

  it('无扩展名的相对路径不识别', () => {
    const { count } = linkifyFilePaths('路径 a/b 不是文件')
    expect(count).toBe(0)
  })

  it('未知扩展名的相对路径不识别', () => {
    const { count } = linkifyFilePaths('a/b.unknownext 不识别')
    expect(count).toBe(0)
  })

  // 回归：纯文本消息不走 markdown 渲染，换行必须显式转 <br>，
  // 否则多行内容（markdown 表格、用户多行输入回显）会被压成一行。
  it('保留换行（无路径匹配时）', () => {
    const { html } = linkifyFilePaths('第一行\n第二行\r\n第三行')
    expect(html).toBe('第一行<br>第二行<br>第三行')
  })

  it('保留换行（含路径匹配时）', () => {
    const { html, count } = linkifyFilePaths('| a | b |\n| --- | --- |\n| x | src/a/b.py |')
    expect(count).toBe(1)
    expect(html.split('<br>').length).toBe(3)
    expect(links(html)).toEqual(['src/a/b.py'])
  })

  it('HTML 特殊字符被转义', () => {
    const { html } = linkifyFilePaths('<script>x</script> src/a.py')
    expect(html).toContain('&lt;script&gt;')
    expect(html).not.toContain('<script>')
    expect(links(html)).toEqual(['src/a.py'])
  })

  it('无路径时返回纯转义文本且 count 为 0', () => {
    const { html, count } = linkifyFilePaths('a < b && c > d')
    expect(count).toBe(0)
    expect(html).toBe('a &lt; b &amp;&amp; c &gt; d')
  })

  // 回归：路径里的占位符尖括号（decrypted/<wxid>/shadow.db）必须被 HTML 转义。
  // 早先 < 被当作路径边界字符，导致 <wxid> 原样输出成裸 < >，被 v-html 当标签吞掉。
  it('路径中的占位符尖括号被转义', () => {
    const { html, count } = linkifyFilePaths('影子库只有一个：decrypted/<wxid>/shadow.db（含 messages 等）。')
    expect(count).toBe(0)
    expect(html).toBe('影子库只有一个：decrypted/&lt;wxid&gt;/shadow.db（含 messages 等）。')
    expect(html).not.toContain('<wxid>')
  })

  it('路径段内含尖括号时整段不被识别为链接', () => {
    const { html, count } = linkifyFilePaths('详见 decrypted/<wxid>/shadow.db 文件')
    expect(count).toBe(0)
    expect(html).toContain('&lt;wxid&gt;')
    expect(links(html)).toEqual([])
  })

  it('路径紧邻结束标签时标签仍被转义', () => {
    const { html } = linkifyFilePaths('路径 src/a.py</div>')
    // < 不再作为路径边界，故该段整体不识别为链接（宁可少链不可错链），
    // 但标签必须完整转义，不能残留裸 </div> 破坏 v-html 结构
    expect(html).toContain('&lt;/div&gt;')
    expect(html).not.toContain('</div>')
  })

  it('空输入安全', () => {
    expect(linkifyFilePaths('')).toEqual({ html: '', count: 0 })
    expect(linkifyFilePaths(null)).toEqual({ html: '', count: 0 })
  })

  it('一条消息内多个路径都被识别', () => {
    const { count } = linkifyFilePaths('改 /a/b.py 和 src/c/d.js 两处')
    expect(count).toBe(2)
  })

  it('行尾中文标点不被吞进路径', () => {
    const { html } = linkifyFilePaths('参见 src/a/b.py，以及其它')
    expect(links(html)).toEqual(['src/a/b.py'])
  })
  it('识别含中文目录与文件名的相对路径', () => {
    const { html, count } = linkifyFilePaths('见 对象库/软件单元/组件/lcm.md 文件')
    expect(count).toBe(1)
    expect(links(html)).toEqual(['对象库/软件单元/组件/lcm.md'])
  })
  it('识别含中文的绝对路径', () => {
    expect(links(linkifyFilePaths('见 /home/u/对象库/lcm.md 文件').html)).toEqual([
      '/home/u/对象库/lcm.md',
    ])
  })
  it('中文路径带 :行号 后缀时后缀不并入链接', () => {
    const { html } = linkifyFilePaths('看 对象库/组件/lcm.md:12 处')
    expect(links(html)).toEqual(['对象库/组件/lcm.md'])
    expect(html).toContain('</span>:12')
  })
  it('无扩展名的中文路径不识别', () => {
    expect(linkifyFilePaths('对象库/软件单元/组件/lcm 不是文件').count).toBe(0)
  })
})

describe('createFileLinkMarkedExtension', () => {
  // 用独立的 marked 实例，避免污染其它用例
  function render(md) {
    const instance = new Marked()
    instance.use(createFileLinkMarkedExtension())
    return instance.parse(md, { breaks: true })
  }

  it('Markdown 正文中的行内代码路径被链接化', () => {
    const html = render('见 `/home/u/a/b.md` 文件')
    expect(links(html)).toEqual(['/home/u/a/b.md'])
    expect(html).toContain('class="jarvis-file-link"')
  })

  it('行内代码不是路径时保持 <code>', () => {
    const html = render('执行 `npm run build` 即可')
    expect(links(html)).toEqual([])
    expect(html).toContain('<code>npm run build</code>')
  })

  it('行内代码带行号后缀也识别为路径', () => {
    expect(links(render('`src/a/b.py:12`'))).toEqual(['src/a/b.py:12'])
  })

  it('代码块内的路径不被链接化', () => {
    const html = render('```bash\ncat /home/u/a/b.md\n```')
    expect(links(html)).toEqual([])
    expect(html).toContain('<pre><code')
  })

  it('Markdown 正文中的裸路径被链接化', () => {
    expect(links(render('路径 /home/u/a/b.md 结束'))).toEqual(['/home/u/a/b.md'])
  })
  it('行内代码中的中文路径被链接化', () => {
    expect(links(render('见 `对象库/软件单元/组件/lcm.md` 文件'))).toEqual([
      '对象库/软件单元/组件/lcm.md',
    ])
  })
  it('Markdown 正文中的裸中文路径被链接化', () => {
    expect(links(render('见 对象库/软件单元/组件/lcm.md 文件'))).toEqual([
      '对象库/软件单元/组件/lcm.md',
    ])
  })

  it('普通文本与特殊字符仍被正确转义', () => {
    const html = render('a < b && c > d')
    expect(links(html)).toEqual([])
    expect(html).toContain('&lt;')
    expect(html).toContain('&amp;&amp;')
  })

  // 回归：行内代码里的尖括号曾被双重转义（&amp;lt;），页面上直接看到字面 &lt;
  it('行内代码中的尖括号只转义一次（不出现 &amp;lt;）', () => {
    const html = render('影子库只有一个：`decrypted/<wxid>/shadow.db`（含 `messages` 等）。')
    expect(html).toContain('<code>decrypted/&lt;wxid&gt;/shadow.db</code>')
    expect(html).not.toContain('&amp;lt;')
    expect(html).not.toContain('&amp;gt;')
  })

  it('行内代码中的 & 也只转义一次', () => {
    const html = render('`a < b && c > d`')
    expect(html).toContain('<code>a &lt; b &amp;&amp; c &gt; d</code>')
    expect(html).not.toContain('&amp;lt;')
    expect(html).not.toContain('&amp;amp;')
  })

  it('行内代码中的脚本标签仍被转义，不产生 XSS', () => {
    const html = render('`<script>alert(1)</script>`')
    expect(html).not.toContain('<script>')
    expect(html).toContain('&lt;script&gt;')
    expect(html).not.toContain('&amp;lt;')
  })
})
