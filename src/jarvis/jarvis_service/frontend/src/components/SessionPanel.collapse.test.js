// SessionPanel 消息折叠测试（vitest + @vue/test-utils + jsdom）。
//
// 覆盖点：
// - 默认折叠：每条消息只显示折叠栏，正文隐藏；
// - 单条展开/折叠切换；
// - 顶部「全部展开 / 全部折叠」按钮；
// - 折叠栏显示类型标签与单行摘要。
import { describe, test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import SessionPanel from './SessionPanel.vue'

const MESSAGES = [
  { _stableId: 'm1', output_type: 'user_input', text: '你好\n第二行内容' },
  { _stableId: 'm2', output_type: 'STREAM', text: 'Agent 回复的第一行\n更多内容' },
]

function mountPanel(overrides = {}) {
  return mount(SessionPanel, {
    props: {
      agent: { agent_id: 'a1', name: 'A1', working_dir: '/work/a' },
      messages: MESSAGES,
      embedded: true,
      active: true,
      ...overrides,
    },
    attachTo: document.body,
  })
}

describe('SessionPanel 消息折叠', () => {
  test('默认全部折叠，正文不显示', () => {
    const wrapper = mountPanel()
    const articles = wrapper.findAll('article.message')
    expect(articles).toHaveLength(2)
    articles.forEach(article => {
      expect(article.classes()).toContain('message-collapsed')
      // 正文容器存在但被 v-show 隐藏
      const content = article.find('.message-content')
      expect(content.exists()).toBe(true)
      expect(content.isVisible()).toBe(false)
    })
    wrapper.unmount()
  })

  test('折叠栏显示类型标签与首行摘要', () => {
    const wrapper = mountPanel()
    const tags = wrapper.findAll('.message-type-tag').map(t => t.text())
    expect(tags).toEqual(['用户', 'Agent'])
    const previews = wrapper.findAll('.message-preview').map(p => p.text())
    expect(previews[0]).toBe('你好')
    expect(previews[1]).toBe('Agent 回复的第一行')
    wrapper.unmount()
  })

  test('点击折叠栏展开单条消息，再次点击折叠', async () => {
    const wrapper = mountPanel()
    const first = wrapper.findAll('article.message')[0]
    await first.find('.message-collapse-bar').trigger('click')
    expect(first.classes()).not.toContain('message-collapsed')
    expect(first.find('.message-content').isVisible()).toBe(true)
    // 展开时摘要隐藏，避免与正文重复
    expect(first.find('.message-preview').isVisible()).toBe(false)

    await first.find('.message-collapse-bar').trigger('click')
    expect(first.classes()).toContain('message-collapsed')
    expect(first.find('.message-content').isVisible()).toBe(false)
    // 折叠时摘要重新显示
    expect(first.find('.message-preview').isVisible()).toBe(true)
    wrapper.unmount()
  })

  test('全部展开 / 全部折叠按钮生效', async () => {
    const wrapper = mountPanel()
    const buttons = wrapper.findAll('.session-collapse-all-btn')
    expect(buttons).toHaveLength(2)

    await buttons[0].trigger('click') // 全部展开
    wrapper.findAll('article.message').forEach(a => {
      expect(a.classes()).not.toContain('message-collapsed')
      expect(a.find('.message-content').isVisible()).toBe(true)
    })

    await buttons[1].trigger('click') // 全部折叠
    wrapper.findAll('article.message').forEach(a => {
      expect(a.classes()).toContain('message-collapsed')
      expect(a.find('.message-content').isVisible()).toBe(false)
    })
    wrapper.unmount()
  })

  test('全部展开后新到消息仍默认折叠', async () => {
    const wrapper = mountPanel()
    await wrapper.findAll('.session-collapse-all-btn')[0].trigger('click')
    await wrapper.setProps({
      messages: [...MESSAGES, { _stableId: 'm3', output_type: 'STREAM', text: '新消息' }],
    })
    const articles = wrapper.findAll('article.message')
    expect(articles[2].classes()).toContain('message-collapsed')
    wrapper.unmount()
  })

  test('含活跃 xterm 终端的执行消息默认展开', () => {
    const wrapper = mountPanel({
      messages: [
        { _stableId: 't1', output_type: 'execution', execution_id: 'exec-1', is_finished: false, terminal_content: '' },
      ],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    expect(article.find('.message-content').isVisible()).toBe(true)
    wrapper.unmount()
  })

  test('已结束或无活跃终端的执行消息仍默认折叠', () => {
    const wrapper = mountPanel({
      messages: [
        { _stableId: 't2', output_type: 'execution', execution_id: 'exec-2', is_finished: true, terminal_content: 'done' },
      ],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).toContain('message-collapsed')
    wrapper.unmount()
  })

  test('含活跃终端的消息可被手动折叠', async () => {
    const wrapper = mountPanel({
      messages: [
        { _stableId: 't3', output_type: 'execution', execution_id: 'exec-3', is_finished: false, terminal_content: '' },
      ],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    await article.find('.message-collapse-bar').trigger('click')
    expect(article.classes()).toContain('message-collapsed')
    expect(article.find('.message-content').isVisible()).toBe(false)
    wrapper.unmount()
  })

  test('DIFF 消息折叠预览显示文件名而非 JSON 左花括号', () => {
    const diffText = JSON.stringify({
      file_path: 'src/foo/bar.py', additions: 3, deletions: 1, diff_type: 'side_by_side', rows: [],
    })
    const wrapper = mountPanel({
      messages: [{ _stableId: 'd1', output_type: 'DIFF', text: diffText }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).toContain('message-collapsed')
    expect(article.find('.message-type-tag').text()).toBe('Diff')
    const preview = article.find('.message-preview').text()
    expect(preview).toContain('src/foo/bar.py')
    expect(preview).not.toBe('{')
    wrapper.unmount()
  })

  test('正在流式输出的 STREAM 消息默认展开', () => {
    const wrapper = mountPanel({
      messages: [{ _stableId: 's1', output_type: 'STREAM', text: '流式内容', isStreaming: true }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    expect(article.find('.message-content').isVisible()).toBe(true)
    wrapper.unmount()
  })

  test('非流式（已结束）的 STREAM 消息仍默认折叠', () => {
    const wrapper = mountPanel({
      messages: [{ _stableId: 's2', output_type: 'STREAM', text: '已完成内容', isStreaming: false }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).toContain('message-collapsed')
    wrapper.unmount()
  })

  test('正在流式输出的消息可被手动折叠', async () => {
    const wrapper = mountPanel({
      messages: [{ _stableId: 's3', output_type: 'STREAM', text: '流式内容', isStreaming: true }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    await article.find('.message-collapse-bar').trigger('click')
    expect(article.classes()).toContain('message-collapsed')
    expect(article.find('.message-content').isVisible()).toBe(false)
    wrapper.unmount()
  })

  test('全部折叠对流式输出消息同样生效', async () => {
    const wrapper = mountPanel({
      messages: [{ _stableId: 's4', output_type: 'STREAM', text: '流式内容', isStreaming: true }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    await wrapper.findAll('.session-collapse-all-btn')[1].trigger('click') // 全部折叠
    expect(article.classes()).toContain('message-collapsed')
    expect(article.find('.message-content').isVisible()).toBe(false)
    wrapper.unmount()
  })

  test('进入输入模式（waiting_multi）时最后一条消息默认展开', () => {
    const wrapper = mountPanel({
      agentStatus: { execution_status: 'waiting_multi' },
      messages: [
        { _stableId: 'w1', output_type: 'user_input', text: '第一行' },
        { _stableId: 'w2', output_type: 'STREAM', text: '最后一条' },
      ],
    })
    const articles = wrapper.findAll('article.message')
    // 非最后一条仍默认折叠
    expect(articles[0].classes()).toContain('message-collapsed')
    // 最后一条默认展开
    expect(articles[1].classes()).not.toContain('message-collapsed')
    expect(articles[1].find('.message-content').isVisible()).toBe(true)
    wrapper.unmount()
  })

  test('进入输入模式（waiting_single）时最后一条消息默认展开', () => {
    const wrapper = mountPanel({
      agentStatus: { execution_status: 'waiting_single' },
      messages: [{ _stableId: 'w3', output_type: 'STREAM', text: '最后一条' }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    wrapper.unmount()
  })

  test('非等待输入状态时最后一条消息仍默认折叠', () => {
    const wrapper = mountPanel({
      agentStatus: { execution_status: 'running' },
      messages: [{ _stableId: 'w4', output_type: 'STREAM', text: '最后一条' }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).toContain('message-collapsed')
    wrapper.unmount()
  })

  test('等待输入时最后一条消息可被手动折叠', async () => {
    const wrapper = mountPanel({
      agentStatus: { execution_status: 'waiting_multi' },
      messages: [{ _stableId: 'w5', output_type: 'STREAM', text: '最后一条' }],
    })
    const article = wrapper.find('article.message')
    expect(article.classes()).not.toContain('message-collapsed')
    await article.find('.message-collapse-bar').trigger('click')
    expect(article.classes()).toContain('message-collapsed')
    expect(article.find('.message-content').isVisible()).toBe(false)
    wrapper.unmount()
  })
  test('关闭「消息默认折叠」后全部消息默认展开', () => {
    const wrapper = mountPanel({ collapseMessagesByDefault: false })
    wrapper.findAll('article.message').forEach(article => {
      expect(article.classes()).not.toContain('message-collapsed')
      expect(article.find('.message-content').isVisible()).toBe(true)
    })
    wrapper.unmount()
  })
  test('关闭「消息默认折叠」后仍可手动折叠单条消息', async () => {
    const wrapper = mountPanel({ collapseMessagesByDefault: false })
    const first = wrapper.findAll('article.message')[0]
    expect(first.classes()).not.toContain('message-collapsed')
    await first.find('.message-collapse-bar').trigger('click')
    expect(first.classes()).toContain('message-collapsed')
    expect(first.find('.message-content').isVisible()).toBe(false)
    wrapper.unmount()
  })
})
