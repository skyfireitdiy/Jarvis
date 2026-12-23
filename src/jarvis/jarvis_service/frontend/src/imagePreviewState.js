// 图片预览弹窗的纯逻辑（无 Vue / DOM 依赖，便于单测）。
//
// 背景：内置插件 image-preview 的 display: preview 回调返回
// { kind: 'image', path, title, mime, size }，宿主据此打开图片预览弹窗。
// 弹窗需要缩放、以鼠标位置为锚点缩放、拖拽平移、旋转、适应窗口等交互，
// 这些几何计算与状态归一化放在本模块，App.vue 只负责渲染与事件绑定。
//
// 约定：
// - scale 为相对「原始像素」的缩放倍数（1 = 1:1）；
// - offsetX/offsetY 为图片中心相对容器中心的像素偏移（拖拽平移量）；
// - rotation 为顺时针旋转角度，归一化到 [0, 360)。
// 可预览的图片后缀（与 builtin/plugins/image-preview/config.yaml 的 match.ext 保持一致）
export const IMAGE_EXTENSIONS = [
  '.png',
  '.jpg',
  '.jpeg',
  '.gif',
  '.webp',
  '.svg',
  '.bmp',
  '.ico',
  '.avif',
]
// 缩放范围：过小会看不清、过大在 4K 屏上会拖爆内存
export const MIN_SCALE = 0.1
export const MAX_SCALE = 8
// 判断插件回调数据是否为「图片预览」数据（kind 由插件显式声明，避免误判 Markdown）
export function isImagePreviewData(data) {
  return !!data && typeof data === 'object' && data.kind === 'image'
}
// 判断插件回调数据是否为「PDF 预览」数据（kind 由插件显式声明）。
// PDF 与图片同属「按路径读字节」的二进制预览：回调只返回元信息
// （{ kind: 'pdf', path, title, mime, size }），字节由前端经节点
// /file-content-base64 读取后交给浏览器内置 PDF 阅读器（<iframe src=dataURL>）渲染。
export function isPdfPreviewData(data) {
  return !!data && typeof data === 'object' && data.kind === 'pdf'
}
// 是否为可预览的图片路径（按后缀判断，供前端提示/兜底使用）
export function isImagePath(path) {
  const p = String(path || '').trim().toLowerCase()
  if (!p) return false
  return IMAGE_EXTENSIONS.some((ext) => p.endsWith(ext))
}
// 缩放倍数归一化：非数字/NaN/Infinity 回落到 1，再夹到 [min, max]
export function clampScale(scale, min = MIN_SCALE, max = MAX_SCALE) {
  const n = Number(scale)
  if (!Number.isFinite(n) || n <= 0) return 1
  return Math.min(max, Math.max(min, n))
}
// 计算「适应窗口」的缩放倍数：容器为空/图片尺寸未知时返回 1（即 1:1）
export function computeFitScale(naturalWidth, naturalHeight, boxWidth, boxHeight) {
  const nw = Number(naturalWidth)
  const nh = Number(naturalHeight)
  const bw = Number(boxWidth)
  const bh = Number(boxHeight)
  if (!(nw > 0) || !(nh > 0) || !(bw > 0) || !(bh > 0)) return 1
  return clampScale(Math.min(bw / nw, bh / nh))
}
// 计算「适应窗口」的缩放倍数（不放大）：小图保持 1:1 居中，大图缩到刚好放下。
// 与 computeFitScale 的区别仅在于上限为 1——小图被放大到铺满容器既失真也不符合
// 「初始居中展示」的预期，故初始/适应窗口一律用本函数。
export function computeContainScale(naturalWidth, naturalHeight, boxWidth, boxHeight) {
  const fit = computeFitScale(naturalWidth, naturalHeight, boxWidth, boxHeight)
  return clampScale(Math.min(fit, 1))
}
// 以容器内某点为锚点缩放：缩放前后锚点下的图片像素保持不动。
// view: { scale, offsetX, offsetY }；anchorX/anchorY 为锚点相对容器中心的偏移。
// 推导：图片点 p 在容器上的位置 = offset + p * scale，令其不变即可解出新 offset。
export function zoomAt(view, nextScale, anchorX = 0, anchorY = 0) {
  const current = clampScale(view && view.scale)
  const target = clampScale(nextScale)
  const offsetX = Number(view && view.offsetX) || 0
  const offsetY = Number(view && view.offsetY) || 0
  const ax = Number(anchorX) || 0
  const ay = Number(anchorY) || 0
  if (target === current) return { scale: target, offsetX, offsetY }
  const ratio = target / current
  return {
    scale: target,
    offsetX: ax - (ax - offsetX) * ratio,
    offsetY: ay - (ay - offsetY) * ratio,
  }
}
// 外层 stage 的 transform：把图片中心对齐容器中心（-50%），再叠加像素偏移。
// 与 zoomAt 的坐标系一致——图片中心 = 容器中心 + (offsetX, offsetY)，
// 平移为纯像素位移，不会被 scale 放大。
export function stageTransform(offsetX, offsetY) {
  const x = Number(offsetX) || 0
  const y = Number(offsetY) || 0
  return `translate(calc(-50% + ${x}px), calc(-50% + ${y}px))`
}
// 旋转角度归一化到 [0, 360)
export function normalizeRotation(deg) {
  const n = Number(deg)
  if (!Number.isFinite(n)) return 0
  const r = n % 360
  return r < 0 ? r + 360 : r
}
// 旋转 90° 后，原图宽高互换，用于「旋转后重新适应窗口」的尺寸换算
export function rotatedDimensions(width, height, rotation) {
  const w = Number(width) || 0
  const h = Number(height) || 0
  const deg = normalizeRotation(rotation)
  const swapped = deg === 90 || deg === 270
  return swapped ? { width: h, height: w } : { width: w, height: h }
}
// 文件大小展示（B / KB / MB / GB），非法值返回空串
export function formatFileSize(bytes) {
  const n = Number(bytes)
  if (!Number.isFinite(n) || n < 0) return ''
  if (n < 1024) return `${Math.round(n)} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let value = n / 1024
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[i]}`
}
// 缩放百分比展示（0.1 → "10%"）
export function formatScalePercent(scale) {
  return `${Math.round(clampScale(scale) * 100)}%`
}
// 预览停靠 pane 的标题：优先文件名（title），其次路径末段，最后给默认文案。
// preview 为当前停靠的预览状态（Markdown / 图片 / PDF 共用），kind 决定默认文案。
export function previewPaneTitle(preview, kind = 'markdown') {
  const fallback = kind === 'image' ? '图片预览'
    : kind === 'pdf' ? 'PDF 预览'
      : 'Markdown 预览'
  if (!preview || typeof preview !== 'object') return fallback
  const title = String(preview.title || '').trim()
  if (title) return title
  const path = String(preview.path || '').trim()
  if (path) {
    const name = path.split('/').filter(Boolean).pop()
    if (name) return name
  }
  return fallback
}
