// SessionPanel 右键菜单分发测试（vitest + @vue/test-utils + jsdom）。
//
// 覆盖点：右键落在消息中的文件路径（data-jarvis-file-path / data-diff-file-path）时，
// 应 emit 'file-link-context-menu'（携带 filePath 与 event），而不是 emit 'context-menu'
// ——后者会弹出 Agent 操作菜单，与「文件路径右键菜单」语义冲突。
import { describe, test, expect, afterEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import SessionPanel from './SessionPanel.vue'

function mountPanel(overrides = {}) {
  return mount(SessionPanel, {
    props: {
      agent: { agent_id: 'a1', name: 'A1', working_dir: '/work/a' },
      messages: [],
      embedded: true,
      active: true,
      ...overrides,
    },
    attachTo: document.body,
  })
}

// 在面板内部插入一个带文件路径标记的元素，模拟 filePathLinks.js 生成的 DOM，
// 使 contextmenu 事件能沿组件树冒泡到面板根节点的 @contextmenu 处理器。
function insertLink(wrapper, attrName, path) {
  const span = document.createElement('span')
  span.setAttribute(attrName, path)
  span.textContent = path
  wrapper.element.appendChild(span)
  return span
}

describe('SessionPanel 右键菜单分发', () => {
  test('右键 data-jarvis-file-path 时 emit file-link-context-menu', async () => {
    const wrapper = mountPanel()
    const span = insertLink(wrapper, 'data-jarvis-file-path', 'src/a/b.py')
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 10, clientY: 20 })
    span.dispatchEvent(event)
    await wrapper.vm.$nextTick()

    const emitted = wrapper.emitted('file-link-context-menu')
    expect(emitted).toBeTruthy()
    expect(emitted[0][0].filePath).toBe('src/a/b.py')
    expect(emitted[0][0].event).toBe(event)
    expect(wrapper.emitted('context-menu')).toBeFalsy()
    expect(event.defaultPrevented).toBe(true)
    wrapper.unmount()
  })

  test('右键 data-diff-file-path 时同样 emit file-link-context-menu', async () => {
    const wrapper = mountPanel()
    const span = insertLink(wrapper, 'data-diff-file-path', '/abs/x.md')
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    span.dispatchEvent(event)
    await wrapper.vm.$nextTick()

    const emitted = wrapper.emitted('file-link-context-menu')
    expect(emitted).toBeTruthy()
    expect(emitted[0][0].filePath).toBe('/abs/x.md')
    expect(wrapper.emitted('context-menu')).toBeFalsy()
    wrapper.unmount()
  })

  test('右键非路径区域仍 emit context-menu（Agent 操作菜单）', async () => {
    const wrapper = mountPanel()
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    wrapper.element.dispatchEvent(event)
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('context-menu')).toBeTruthy()
    expect(wrapper.emitted('file-link-context-menu')).toBeFalsy()
    wrapper.unmount()
  })

  test('无 Agent 的空面板不弹出任何菜单', async () => {
    const wrapper = mountPanel({ agent: null })
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    wrapper.element.dispatchEvent(event)
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('context-menu')).toBeFalsy()
    expect(wrapper.emitted('file-link-context-menu')).toBeFalsy()
    wrapper.unmount()
  })

  test('有选中文本时保留浏览器原生菜单（不 preventDefault、不 emit 任何菜单）', async () => {
    const wrapper = mountPanel()
    // 模拟真实时序：mousedown 时选区仍存在，contextmenu 时浏览器已清空选区。
    const getSelection = vi.spyOn(window, 'getSelection')
    getSelection.mockReturnValueOnce({ isCollapsed: false, toString: () => 'selected text' })
    getSelection.mockReturnValue({ isCollapsed: true, toString: () => '' })

    wrapper.element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 2 }))
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    wrapper.element.dispatchEvent(event)
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('context-menu')).toBeFalsy()
    expect(wrapper.emitted('file-link-context-menu')).toBeFalsy()
    expect(event.defaultPrevented).toBe(false)
    wrapper.unmount()
  })
})

afterEach(() => {
  vi.restoreAllMocks()
})
