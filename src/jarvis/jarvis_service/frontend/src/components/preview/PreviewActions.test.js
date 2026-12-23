// 预览头部操作按钮组件测试
// 覆盖：Markdown / 图片预览共用的「停靠 / 浮动」按钮显隐与事件，
// 以及各操作按钮的显隐条件（无内容时不显示操作项）。
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import MdPreviewActions from './MdPreviewActions.vue'
import ImagePreviewActions from './ImagePreviewActions.vue'
import PdfPreviewActions from './PdfPreviewActions.vue'

// 按 title 找按钮（按钮文案多为图标，用 title 定位最稳）
function btnByTitle(wrapper, title) {
  return wrapper.findAll('button').find(b => b.attributes('title') === title)
}

describe('MdPreviewActions', () => {
  const mdPreview = { title: 'a.md', path: '/tmp/a.md', html: '<p>hi</p>', loading: false, error: '' }

  it('浮动态显示「停靠」按钮，点击 emit dock', async () => {
    const wrapper = mount(MdPreviewActions, { props: { mdPreview, docked: false, showDock: true } })
    const dockBtn = btnByTitle(wrapper, '停靠到面板（与 Agent 面板并排）')
    expect(dockBtn).toBeTruthy()
    await dockBtn.trigger('click')
    expect(wrapper.emitted('dock')).toBeTruthy()
    expect(wrapper.emitted('undock')).toBeFalsy()
  })

  it('停靠态显示「浮动」按钮，点击 emit undock', async () => {
    const wrapper = mount(MdPreviewActions, { props: { mdPreview, docked: true, showDock: true } })
    // 停靠态下关闭按钮才真正关闭预览
    expect(btnByTitle(wrapper, '关闭预览')).toBeTruthy()
    const floatBtn = btnByTitle(wrapper, '浮动显示预览')
    expect(floatBtn).toBeTruthy()
    await floatBtn.trigger('click')
    expect(wrapper.emitted('undock')).toBeTruthy()
    expect(wrapper.emitted('dock')).toBeFalsy()
  })

  it('showDock=false 且未停靠时不显示停靠按钮', () => {
    const wrapper = mount(MdPreviewActions, { props: { mdPreview, docked: false, showDock: false } })
    expect(btnByTitle(wrapper, '停靠到面板（与 Agent 面板并排）')).toBeFalsy()
    expect(btnByTitle(wrapper, '浮动显示预览')).toBeFalsy()
  })

  it('无 html 时不显示复制/导出按钮，但关闭按钮始终存在', () => {
    const wrapper = mount(MdPreviewActions, {
      props: { mdPreview: { ...mdPreview, html: '' }, docked: false, showDock: true },
    })
    expect(btnByTitle(wrapper, '复制文字')).toBeFalsy()
    expect(btnByTitle(wrapper, '复制为图片')).toBeFalsy()
    expect(btnByTitle(wrapper, '导出 PDF（浏览器打印）')).toBeFalsy()
    // 浮动态下关闭按钮语义为「停靠到面板」
    expect(btnByTitle(wrapper, '停靠到面板（不关闭预览）')).toBeTruthy()
  })

  it('加载中不显示导出 PDF', () => {
    const wrapper = mount(MdPreviewActions, {
      props: { mdPreview: { ...mdPreview, loading: true }, docked: false, showDock: true },
    })
    expect(btnByTitle(wrapper, '导出 PDF（浏览器打印）')).toBeFalsy()
  })
  it('所有按钮图标均为内联 SVG（不再使用字符图标）', () => {
    const wrapper = mount(MdPreviewActions, { props: { mdPreview, docked: true, showDock: true } })
    const buttons = wrapper.findAll('button')
    expect(buttons.length).toBeGreaterThan(0)
    for (const btn of buttons) {
      expect(btn.find('svg').exists()).toBe(true)
      // 按钮内除 SVG 外不应残留可见字符（字符图标已全部替换）
      expect(btn.text()).toBe('')
    }
  })

  it('有 path 且非加载中时显示刷新按钮，点击 emit refresh', async () => {
    const wrapper = mount(MdPreviewActions, { props: { mdPreview, docked: false, showDock: true } })
    const refreshBtn = btnByTitle(wrapper, '重新加载（磁盘文件可能已变更）')
    expect(refreshBtn).toBeTruthy()
    await refreshBtn.trigger('click')
    expect(wrapper.emitted('refresh')).toBeTruthy()
  })

  it('加载中或无 path 时不显示刷新按钮', () => {
    const loadingWrapper = mount(MdPreviewActions, {
      props: { mdPreview: { ...mdPreview, loading: true }, docked: false, showDock: true },
    })
    expect(btnByTitle(loadingWrapper, '重新加载（磁盘文件可能已变更）')).toBeFalsy()
    const noPathWrapper = mount(MdPreviewActions, {
      props: { mdPreview: { ...mdPreview, path: '' }, docked: false, showDock: true },
    })
    expect(btnByTitle(noPathWrapper, '重新加载（磁盘文件可能已变更）')).toBeFalsy()
  })
})

describe('ImagePreviewActions', () => {
  const imagePreview = { title: 'a.png', path: '/tmp/a.png', src: 'data:image/png;base64,AAA', loading: false, error: '' }

  it('浮动态显示「停靠」按钮，点击 emit dock', async () => {
    const wrapper = mount(ImagePreviewActions, { props: { imagePreview, docked: false, showDock: true } })
    const dockBtn = btnByTitle(wrapper, '停靠到面板（与 Agent 面板并排）')
    expect(dockBtn).toBeTruthy()
    await dockBtn.trigger('click')
    expect(wrapper.emitted('dock')).toBeTruthy()
  })

  it('停靠态显示「浮动」按钮，点击 emit undock', async () => {
    const wrapper = mount(ImagePreviewActions, { props: { imagePreview, docked: true, showDock: true } })
    const floatBtn = btnByTitle(wrapper, '浮动显示预览')
    expect(floatBtn).toBeTruthy()
    await floatBtn.trigger('click')
    expect(wrapper.emitted('undock')).toBeTruthy()
  })

  it('视图操作按钮转发事件（缩放/适应/1:1/旋转）', async () => {
    const wrapper = mount(ImagePreviewActions, { props: { imagePreview, docked: false, showDock: true } })
    await btnByTitle(wrapper, '放大').trigger('click')
    await btnByTitle(wrapper, '缩小').trigger('click')
    await btnByTitle(wrapper, '适应窗口').trigger('click')
    await btnByTitle(wrapper, '1:1 原始尺寸').trigger('click')
    await btnByTitle(wrapper, '顺时针旋转 90°').trigger('click')
    expect(wrapper.emitted('zoom-in')).toBeTruthy()
    expect(wrapper.emitted('zoom-out')).toBeTruthy()
    expect(wrapper.emitted('fit')).toBeTruthy()
    expect(wrapper.emitted('reset')).toBeTruthy()
    expect(wrapper.emitted('rotate')[0]).toEqual([90])
  })

  it('所有按钮图标均为内联 SVG（不再使用字符图标）', () => {
    const wrapper = mount(ImagePreviewActions, { props: { imagePreview, docked: true, showDock: true } })
    const buttons = wrapper.findAll('button')
    expect(buttons.length).toBeGreaterThan(0)
    for (const btn of buttons) {
      expect(btn.find('svg').exists()).toBe(true)
      expect(btn.text()).toBe('')
    }
  })
  it('无 src 时不显示视图操作按钮，关闭按钮始终存在', () => {
    const wrapper = mount(ImagePreviewActions, {
      props: { imagePreview: { ...imagePreview, src: '' }, docked: false, showDock: true },
    })
    expect(btnByTitle(wrapper, '放大')).toBeFalsy()
    expect(btnByTitle(wrapper, '适应窗口')).toBeFalsy()
    // 浮动态下关闭按钮语义为「停靠到面板」
    expect(btnByTitle(wrapper, '停靠到面板（不关闭预览）')).toBeTruthy()
  })

  it('有 path 且非加载中时显示刷新按钮，点击 emit refresh', async () => {
    const wrapper = mount(ImagePreviewActions, { props: { imagePreview, docked: false, showDock: true } })
    const refreshBtn = btnByTitle(wrapper, '重新加载（磁盘文件可能已变更）')
    expect(refreshBtn).toBeTruthy()
    await refreshBtn.trigger('click')
    expect(wrapper.emitted('refresh')).toBeTruthy()
  })

  it('加载中或无 path 时不显示刷新按钮', () => {
    const loadingWrapper = mount(ImagePreviewActions, {
      props: { imagePreview: { ...imagePreview, loading: true }, docked: false, showDock: true },
    })
    expect(btnByTitle(loadingWrapper, '重新加载（磁盘文件可能已变更）')).toBeFalsy()
    const noPathWrapper = mount(ImagePreviewActions, {
      props: { imagePreview: { ...imagePreview, path: '' }, docked: false, showDock: true },
    })
    expect(btnByTitle(noPathWrapper, '重新加载（磁盘文件可能已变更）')).toBeFalsy()
  })
})
describe('PdfPreviewActions', () => {
  const pdfPreview = {
    title: 'a.pdf',
    path: '/tmp/a.pdf',
    src: 'data:application/pdf;base64,AAA',
    loading: false,
    error: null,
  }
  it('浮动态显示「停靠」按钮，点击 emit dock', async () => {
    const wrapper = mount(PdfPreviewActions, { props: { pdfPreview, docked: false, showDock: true } })
    const dockBtn = btnByTitle(wrapper, '停靠到面板（与 Agent 面板并排）')
    expect(dockBtn).toBeTruthy()
    await dockBtn.trigger('click')
    expect(wrapper.emitted('dock')).toBeTruthy()
  })
  it('停靠态显示「浮动」按钮，点击 emit undock', async () => {
    const wrapper = mount(PdfPreviewActions, { props: { pdfPreview, docked: true, showDock: true } })
    const floatBtn = btnByTitle(wrapper, '浮动显示预览')
    expect(floatBtn).toBeTruthy()
    await floatBtn.trigger('click')
    expect(wrapper.emitted('undock')).toBeTruthy()
  })
  it('有 path 且非加载中时显示刷新按钮，点击 emit refresh', async () => {
    const wrapper = mount(PdfPreviewActions, { props: { pdfPreview, docked: false, showDock: true } })
    const refreshBtn = btnByTitle(wrapper, '重新加载（磁盘文件可能已变更）')
    expect(refreshBtn).toBeTruthy()
    await refreshBtn.trigger('click')
    expect(wrapper.emitted('refresh')).toBeTruthy()
  })
  it('有 src 且非加载中时显示导出 PDF，点击 emit export-pdf', async () => {
    const wrapper = mount(PdfPreviewActions, { props: { pdfPreview, docked: false, showDock: true } })
    const exportBtn = btnByTitle(wrapper, '导出 PDF（浏览器打印）')
    expect(exportBtn).toBeTruthy()
    await exportBtn.trigger('click')
    expect(wrapper.emitted('export-pdf')).toBeTruthy()
  })
  it('无 src 时不显示导出 PDF，关闭按钮始终存在', () => {
    const wrapper = mount(PdfPreviewActions, {
      props: { pdfPreview: { ...pdfPreview, src: '' }, docked: false, showDock: true },
    })
    expect(btnByTitle(wrapper, '导出 PDF（浏览器打印）')).toBeFalsy()
    // 浮动态下关闭按钮语义为「停靠到面板」
    expect(btnByTitle(wrapper, '停靠到面板（不关闭预览）')).toBeTruthy()
  })
  it('加载中不显示刷新与导出 PDF', () => {
    const wrapper = mount(PdfPreviewActions, {
      props: { pdfPreview: { ...pdfPreview, loading: true }, docked: false, showDock: true },
    })
    expect(btnByTitle(wrapper, '重新加载（磁盘文件可能已变更）')).toBeFalsy()
    expect(btnByTitle(wrapper, '导出 PDF（浏览器打印）')).toBeFalsy()
  })
  it('所有按钮图标均为内联 SVG（与 Markdown / 图片预览同一套风格）', () => {
    const wrapper = mount(PdfPreviewActions, { props: { pdfPreview, docked: true, showDock: true } })
    const buttons = wrapper.findAll('button')
    expect(buttons.length).toBeGreaterThan(0)
    for (const btn of buttons) {
      expect(btn.find('svg').exists()).toBe(true)
      expect(btn.text()).toBe('')
    }
  })
})
