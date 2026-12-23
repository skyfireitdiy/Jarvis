// 图片预览弹窗纯逻辑单测。
//
// 背景：内置插件 image-preview 的 display: preview 回调返回 kind: 'image' 数据，
// 宿主据此打开图片预览弹窗；弹窗的缩放/锚点缩放/旋转/尺寸展示逻辑都落在
// imagePreviewState.js，这里覆盖其边界（非法输入、夹取范围、锚点不动点）。
import { describe, it, expect } from 'vitest'
import {
  IMAGE_EXTENSIONS,
  MIN_SCALE,
  MAX_SCALE,
  isImagePreviewData,
  isPdfPreviewData,
  isImagePath,
  clampScale,
  computeFitScale,
  computeContainScale,
  zoomAt,
  normalizeRotation,
  rotatedDimensions,
  formatFileSize,
  formatScalePercent,
  previewPaneTitle,
  stageTransform,
} from './imagePreviewState.js'

describe('isImagePreviewData', () => {
  it('kind 为 image 时命中', () => {
    expect(isImagePreviewData({ kind: 'image', path: '/a/b.png' })).toBe(true)
  })
  it('Markdown 预览数据（无 kind / kind 非 image）不命中', () => {
    expect(isImagePreviewData({ content: '# hi', path: '/a/b.md' })).toBe(false)
    expect(isImagePreviewData({ kind: 'markdown' })).toBe(false)
  })
  it('空值安全', () => {
    expect(isImagePreviewData(null)).toBe(false)
    expect(isImagePreviewData(undefined)).toBe(false)
    expect(isImagePreviewData('image')).toBe(false)
  })
})

describe('isPdfPreviewData', () => {
  it('kind 为 pdf 时命中', () => {
    expect(isPdfPreviewData({ kind: 'pdf', path: '/a/b.pdf' })).toBe(true)
  })
  it('图片 / Markdown 预览数据不命中', () => {
    expect(isPdfPreviewData({ kind: 'image', path: '/a/b.png' })).toBe(false)
    expect(isPdfPreviewData({ content: '# hi', path: '/a/b.md' })).toBe(false)
  })
  it('空值安全', () => {
    expect(isPdfPreviewData(null)).toBe(false)
    expect(isPdfPreviewData(undefined)).toBe(false)
    expect(isPdfPreviewData('pdf')).toBe(false)
  })
})
describe('isImagePath', () => {
  it('命中白名单后缀（大小写不敏感）', () => {
    expect(isImagePath('/tmp/a.png')).toBe(true)
    expect(isImagePath('/tmp/a.JPEG')).toBe(true)
    expect(isImagePath('/tmp/a.svg')).toBe(true)
  })
  it('非图片/空值不命中', () => {
    expect(isImagePath('/tmp/a.md')).toBe(false)
    expect(isImagePath('')).toBe(false)
    expect(isImagePath(null)).toBe(false)
  })
  it('后缀白名单与插件声明一致（含常见格式）', () => {
    expect(IMAGE_EXTENSIONS).toContain('.png')
    expect(IMAGE_EXTENSIONS).toContain('.jpg')
    expect(IMAGE_EXTENSIONS).toContain('.webp')
  })
})

describe('clampScale', () => {
  it('夹取到 [MIN_SCALE, MAX_SCALE]', () => {
    expect(clampScale(0.0001)).toBe(MIN_SCALE)
    expect(clampScale(100)).toBe(MAX_SCALE)
    expect(clampScale(1.5)).toBe(1.5)
  })
  it('非法输入回落到 1', () => {
    expect(clampScale(0)).toBe(1)
    expect(clampScale(-2)).toBe(1)
    expect(clampScale(NaN)).toBe(1)
    expect(clampScale(Infinity)).toBe(1)
    expect(clampScale(undefined)).toBe(1)
    expect(clampScale('abc')).toBe(1)
  })
  it('支持自定义范围', () => {
    expect(clampScale(5, 0.5, 2)).toBe(2)
  })
})

describe('computeFitScale', () => {
  it('按较小比例适应（宽受限）', () => {
    expect(computeFitScale(1000, 500, 500, 500)).toBeCloseTo(0.5)
  })
  it('按较小比例适应（高受限）', () => {
    expect(computeFitScale(500, 1000, 500, 500)).toBeCloseTo(0.5)
  })
  it('小图不放大超过 1 的限制？——允许放大但受 MAX_SCALE 夹取', () => {
    expect(computeFitScale(10, 10, 800, 800)).toBe(8)
  })
  it('尺寸缺失时回退 1:1', () => {
    expect(computeFitScale(0, 0, 100, 100)).toBe(1)
    expect(computeFitScale(100, 100, 0, 0)).toBe(1)
    expect(computeFitScale(NaN, 100, 100, 100)).toBe(1)
  })
})

describe('computeContainScale', () => {
  it('大图按比例缩小到刚好放下', () => {
    expect(computeContainScale(1000, 500, 500, 500)).toBeCloseTo(0.5)
    expect(computeContainScale(500, 1000, 500, 500)).toBeCloseTo(0.5)
  })
  it('小图不放大，保持 1:1（初始居中展示）', () => {
    expect(computeContainScale(10, 10, 800, 800)).toBe(1)
    expect(computeContainScale(100, 100, 800, 600)).toBe(1)
  })
  it('尺寸缺失时回退 1:1', () => {
    expect(computeContainScale(0, 0, 100, 100)).toBe(1)
    expect(computeContainScale(100, 100, 0, 0)).toBe(1)
  })
})
describe('zoomAt', () => {
  it('以容器中心为锚点缩放时偏移按比例放大', () => {
    const next = zoomAt({ scale: 1, offsetX: 10, offsetY: -20 }, 2, 0, 0)
    expect(next.scale).toBe(2)
    expect(next.offsetX).toBeCloseTo(20)
    expect(next.offsetY).toBeCloseTo(-40)
  })
  it('锚点下的图片像素保持不动', () => {
    const before = { scale: 1, offsetX: 0, offsetY: 0 }
    const anchor = { x: 100, y: 50 }
    const after = zoomAt(before, 2, anchor.x, anchor.y)
    // 锚点位置上的图片坐标：p = (anchor - offset) / scale
    const pBefore = (anchor.x - before.offsetX) / before.scale
    const pAfter = (anchor.x - after.offsetX) / after.scale
    expect(pAfter).toBeCloseTo(pBefore)
  })
  it('任意偏移与锚点下锚点像素均保持不动（回归：stage/img 两层坐标系）', () => {
    const before = { scale: 1.5, offsetX: 37, offsetY: -12 }
    const anchor = { x: -220, y: 140 }
    for (const target of [0.75, 1, 2.4, 6]) {
      const after = zoomAt(before, target, anchor.x, anchor.y)
      const pBeforeX = (anchor.x - before.offsetX) / before.scale
      const pBeforeY = (anchor.y - before.offsetY) / before.scale
      const pAfterX = (anchor.x - after.offsetX) / after.scale
      const pAfterY = (anchor.y - after.offsetY) / after.scale
      expect(pAfterX).toBeCloseTo(pBeforeX, 6)
      expect(pAfterY).toBeCloseTo(pBeforeY, 6)
    }
  })
  it('缩放倍数不变时原样返回', () => {
    expect(zoomAt({ scale: 1, offsetX: 5, offsetY: 6 }, 1, 10, 10)).toEqual({
      scale: 1,
      offsetX: 5,
      offsetY: 6,
    })
  })
  it('非法视图/目标倍数安全处理', () => {
    const next = zoomAt(null, 2, 0, 0)
    expect(next.scale).toBe(2)
    expect(next.offsetX).toBe(0)
    expect(zoomAt({ scale: 1 }, 0, 0, 0).scale).toBe(1)
  })
})

describe('stageTransform', () => {
  it('以 -50% 居中为基准叠加像素偏移', () => {
    expect(stageTransform(0, 0)).toBe('translate(calc(-50% + 0px), calc(-50% + 0px))')
    expect(stageTransform(12, -8)).toBe('translate(calc(-50% + 12px), calc(-50% + -8px))')
  })
  it('非法输入按 0 处理', () => {
    expect(stageTransform(undefined, null)).toBe(
      'translate(calc(-50% + 0px), calc(-50% + 0px))',
    )
    expect(stageTransform(NaN, 'x')).toBe('translate(calc(-50% + 0px), calc(-50% + 0px))')
  })
})

describe('normalizeRotation', () => {
  it('归一化到 [0, 360)', () => {
    expect(normalizeRotation(0)).toBe(0)
    expect(normalizeRotation(90)).toBe(90)
    expect(normalizeRotation(360)).toBe(0)
    expect(normalizeRotation(450)).toBe(90)
    expect(normalizeRotation(-90)).toBe(270)
  })
  it('非法输入回落 0', () => {
    expect(normalizeRotation(NaN)).toBe(0)
    expect(normalizeRotation(undefined)).toBe(0)
  })
})

describe('rotatedDimensions', () => {
  it('90/270 度宽高互换', () => {
    expect(rotatedDimensions(200, 100, 90)).toEqual({ width: 100, height: 200 })
    expect(rotatedDimensions(200, 100, 270)).toEqual({ width: 100, height: 200 })
  })
  it('0/180 度不变', () => {
    expect(rotatedDimensions(200, 100, 0)).toEqual({ width: 200, height: 100 })
    expect(rotatedDimensions(200, 100, 180)).toEqual({ width: 200, height: 100 })
  })
  it('非法输入安全', () => {
    expect(rotatedDimensions(undefined, undefined, 0)).toEqual({ width: 0, height: 0 })
  })
})

describe('formatFileSize', () => {
  it('按量级换算', () => {
    expect(formatFileSize(0)).toBe('0 B')
    expect(formatFileSize(512)).toBe('512 B')
    expect(formatFileSize(1024)).toBe('1.0 KB')
    expect(formatFileSize(1536)).toBe('1.5 KB')
    expect(formatFileSize(20 * 1024)).toBe('20 KB')
    expect(formatFileSize(5 * 1024 * 1024)).toBe('5.0 MB')
  })
  it('非法输入返回空串', () => {
    expect(formatFileSize(-1)).toBe('')
    expect(formatFileSize(NaN)).toBe('')
    expect(formatFileSize(undefined)).toBe('')
  })
})

describe('formatScalePercent', () => {
  it('输出百分比整数', () => {
    expect(formatScalePercent(1)).toBe('100%')
    expect(formatScalePercent(0.5)).toBe('50%')
    expect(formatScalePercent(1.234)).toBe('123%')
  })
  it('非法输入按 1 处理', () => {
    expect(formatScalePercent(0)).toBe('100%')
  })
})

describe('previewPaneTitle（停靠预览 pane 标题）', () => {
  it('优先使用 title', () => {
    expect(previewPaneTitle({ title: 'README.md', path: '/a/b/README.md' })).toBe('README.md')
  })
  it('无 title 时回退到路径末段', () => {
    expect(previewPaneTitle({ path: '/a/b/logo.png' }, 'image')).toBe('logo.png')
  })
  it('无 title 与 path 时按类型给默认文案', () => {
    expect(previewPaneTitle(null, 'image')).toBe('图片预览')
    expect(previewPaneTitle(null, 'pdf')).toBe('PDF 预览')
    expect(previewPaneTitle({}, 'markdown')).toBe('Markdown 预览')
    expect(previewPaneTitle(undefined)).toBe('Markdown 预览')
  })
  it('空白 title 视为缺失', () => {
    expect(previewPaneTitle({ title: '   ', path: '/x/y.md' })).toBe('y.md')
  })
})
