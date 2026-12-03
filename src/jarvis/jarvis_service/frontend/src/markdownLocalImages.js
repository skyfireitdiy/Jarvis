// Markdown 预览中的「本地图片」解析。
//
// 背景：md-preview 插件把 .md 原文交给前端渲染，`![](./imgs/a.png)` 这类相对路径
// 在浏览器里是相对当前页面 URL 解析的，指向网关而非 Agent 本地文件，因此必然 404。
//
// 做法：
// 1) 收集 Markdown 里所有图片引用（行内 ![]() 与引用式 ![][id]）；
// 2) 以 Markdown 文件所在目录为基准，把相对路径解析成绝对路径；
// 3) 通过 /api/node/{node}/file-content-base64 读取字节，转成 data URL；
// 4) 把 Markdown 中该图片的 URL 替换为 data URL，再交给 marked 渲染。
//
// 只处理本地路径：http(s)://、data:、//host 等远程/内联 URL 原样保留。

// 行内图片：![alt](url "title")，alt 允许为空，url 允许含尖括号与空格外的字符
const INLINE_IMAGE_RE = /!\[([^\]]*)\]\(\s*([^)\s]+)(?:\s+"([^"]*)")?\s*\)/g
// 引用式图片定义：[id]: url "title"
const IMAGE_DEF_RE = /^[ \t]{0,3}\[([^\]]+)\]:[ \t]*(\S+)(?:[ \t]+"([^"]*)")?[ \t]*$/gm

// 是否为「需要本地读取」的路径：排除远程/内联/协议相对 URL
export function isLocalImagePath(url) {
  const u = String(url || '').trim()
  if (!u) return false
  if (/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(u)) return false // http:// https:// //host
  if (/^data:/i.test(u)) return false
  if (/^[a-z][a-z0-9+.-]*:/i.test(u)) return false // 其它协议（file:、ftp: 等）不处理
  return true
}

// 把相对路径按 baseDir 解析为绝对路径；已是绝对路径则原样返回。
// 仅做字符串层面的规范化（处理 . 与 ..），不访问文件系统。
export function resolveImagePath(baseDir, url) {
  const raw = decodeURIComponentSafe(String(url || '').trim())
  if (!raw) return ''
  // 去掉 Markdown 里可能出现的 <...> 包裹
  const cleaned = raw.replace(/^<|>$/g, '')
  if (cleaned.startsWith('/')) return normalizePosix(cleaned)
  const base = String(baseDir || '').replace(/\/+$/, '')
  if (!base) return normalizePosix(cleaned)
  return normalizePosix(`${base}/${cleaned}`)
}

function decodeURIComponentSafe(s) {
  try {
    return decodeURIComponent(s)
  } catch {
    return s
  }
}

// 规范化 POSIX 路径：折叠 //、处理 . 与 ..（不越过根）
function normalizePosix(p) {
  const parts = String(p || '').split('/')
  const out = []
  for (const part of parts) {
    if (!part || part === '.') continue
    if (part === '..') {
      if (out.length > 1) out.pop()
      continue
    }
    out.push(part)
  }
  const joined = '/' + out.join('/')
  // 保留末尾斜杠语义无需处理（图片不会是目录）
  return joined
}

// 收集 Markdown 中所有本地图片的原始 URL（去重）。
// 返回 { urls: string[], defs: Map<id, url> }
export function collectLocalImageUrls(markdown) {
  const source = String(markdown || '')
  const urls = new Set()

  INLINE_IMAGE_RE.lastIndex = 0
  let m
  while ((m = INLINE_IMAGE_RE.exec(source)) !== null) {
    const url = m[2]
    if (isLocalImagePath(url)) urls.add(url)
  }

  const defs = new Map()
  IMAGE_DEF_RE.lastIndex = 0
  while ((m = IMAGE_DEF_RE.exec(source)) !== null) {
    const id = m[1].trim().toLowerCase()
    const url = m[2]
    defs.set(id, url)
    if (isLocalImagePath(url)) urls.add(url)
  }

  return { urls: [...urls], defs }
}

// 把 Markdown 中的本地图片 URL 替换为 data URL。
// replacements: Map<原始 url, dataUrl>
// baseDir: Markdown 文件所在目录（用于把相对路径映射回原始 url key）
export function replaceLocalImageUrls(markdown, replacements) {
  let out = String(markdown || '')
  if (!replacements || replacements.size === 0) return out

  const lookup = (url) => replacements.get(url) || null

  out = out.replace(INLINE_IMAGE_RE, (whole, alt, url, title) => {
    const dataUrl = lookup(url)
    if (!dataUrl) return whole
    const titlePart = title ? ` "${title}"` : ''
    return `![${alt}](${dataUrl}${titlePart})`
  })

  out = out.replace(IMAGE_DEF_RE, (whole, id, url, title) => {
    const dataUrl = lookup(url)
    if (!dataUrl) return whole
    const titlePart = title ? ` "${title}"` : ''
    return `[${id}]: ${dataUrl}${titlePart}`
  })

  return out
}

// 组装 data URL
export function toDataUrl(mime, base64) {
  const m = String(mime || 'application/octet-stream')
  return `data:${m};base64,${String(base64 || '')}`
}
