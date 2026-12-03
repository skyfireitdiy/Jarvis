// 会话消息中的「本地图片」渲染。
//
// 背景：会话消息（Agent 回复的 markdown）里出现 `![](./imgs/a.png)` 时，浏览器会
// 相对当前页面 URL 解析，指向网关而非 Agent 本地文件，必然 404。md-preview 已在
// 渲染前把本地图片替换成 data URL（见 markdownLocalImages.js），会话渲染是同步的
// （renderMessageHtml 每帧都可能被调用），不能在里面 await 图片。
//
// 做法：
// 1) 渲染阶段（同步）：用 replaceLocalImageUrls 把已在缓存中的图片换成 data URL，
//    未命中的保持原样，并登记「待加载」；
// 2) 加载阶段（异步）：对登记的图片按 Agent 工作目录解析绝对路径、经节点
//    /file-content-base64 读取字节，成功后写入缓存并回调；
// 3) 回调方（useMessage / App.vue）用 replaceImagesInHtml 对已渲染的 HTML 做
//    字符串级替换，避免整段重渲染（重渲染会打断 mermaid/dot 图表与选中状态）。
//
// 只处理本地路径（远程 / data: / 其它协议原样保留），复用 markdownLocalImages 的
// 正则与路径规范化逻辑，保证与 md-preview 行为一致。
import {
  isLocalImagePath,
  resolveImagePath,
  collectLocalImageUrls,
  replaceLocalImageUrls,
  toDataUrl,
} from './markdownLocalImages.js'

// data URL 缓存：key 为绝对路径。图片内容在会话生命周期内不会变，
// 缓存可避免同一张图在流式重渲染 / 历史重载时反复请求。
const dataUrlCache = new Map()
// 进行中的请求：key 为绝对路径，value 为 Promise<dataUrl|null>，用于合并并发请求
const inflight = new Map()
// 读取失败的路径：记录后不再重试，避免每次渲染都打一次必然失败的请求
const failed = new Set()

// 清空缓存（测试用）
export function clearSessionImageCache() {
  dataUrlCache.clear()
  inflight.clear()
  failed.clear()
}

// 读取缓存中的 data URL，未命中返回 null
export function getCachedImageDataUrl(absPath) {
  return dataUrlCache.get(absPath) || null
}

// 是否已确定不可用（加载失败过）
export function isImageUnavailable(absPath) {
  return failed.has(absPath)
}

// 把 Markdown 中已在缓存里的本地图片替换为 data URL。
// 返回 { markdown, pending }：
// - markdown：替换后的 Markdown（未命中缓存的图片保持原样）
// - pending：[{ url, absPath }]，需要异步加载的图片
export function applyCachedImages(markdown, baseDir) {
  const source = String(markdown || '')
  const { urls } = collectLocalImageUrls(source)
  if (urls.length === 0) return { markdown: source, pending: [] }
  const replacements = new Map()
  const pending = []
  for (const url of urls) {
    const absPath = resolveImagePath(baseDir, url)
    if (!absPath) continue
    const cached = dataUrlCache.get(absPath)
    if (cached) {
      replacements.set(url, cached)
      continue
    }
    if (failed.has(absPath) || inflight.has(absPath)) continue
    pending.push({ url, absPath })
  }
  return {
    markdown: replaceLocalImageUrls(source, replacements),
    pending,
  }
}

// 对已渲染的 HTML 做 data URL 替换（字符串级，不重新渲染）。
// replacements: Map<原始 url, dataUrl>；同时兼容 HTML 转义后的写法
// （marked 会把 url 里的 & 转成 &amp;）。
export function replaceImagesInHtml(html, replacements) {
  let out = String(html || '')
  if (!replacements || replacements.size === 0) return out
  for (const [url, dataUrl] of replacements) {
    if (!url || !dataUrl) continue
    out = out.split(url).join(dataUrl)
    const escaped = url.replace(/&/g, '&amp;')
    if (escaped !== url) out = out.split(escaped).join(dataUrl)
  }
  return out
}

// 异步加载一张本地图片为 data URL，带缓存与并发合并。
// fetchImage(absPath) 由调用方提供（负责鉴权、节点路由），返回 data URL 或 null。
export async function loadImageDataUrl(absPath, fetchImage) {
  if (!absPath) return null
  const cached = dataUrlCache.get(absPath)
  if (cached) return cached
  if (failed.has(absPath)) return null
  const existing = inflight.get(absPath)
  if (existing) return existing
  const task = (async () => {
    try {
      const dataUrl = await fetchImage(absPath)
      if (dataUrl) {
        dataUrlCache.set(absPath, dataUrl)
        return dataUrl
      }
      failed.add(absPath)
      return null
    } catch (e) {
      console.warn('[session-image] 本地图片加载失败:', absPath, e)
      failed.add(absPath)
      return null
    } finally {
      inflight.delete(absPath)
    }
  })()
  inflight.set(absPath, task)
  return task
}

// 组装 data URL（透出，便于调用方复用）
export { isLocalImagePath, resolveImagePath, toDataUrl }
