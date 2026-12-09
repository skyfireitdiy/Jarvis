// SessionPanel 消息过滤测试（vitest + @vue/test-utils + jsdom）。
//
// 覆盖点：
// - 类型过滤（多选）；
// - 关键词过滤（子串 + 通配符 * ?）；
// - 时间范围过滤；
// - 多条件 AND 组合；
// - 无匹配时显示空提示；
// - 重置后恢复全部消息。
import { describe, test, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import SessionPanel from './SessionPanel.vue'

// 固定时间戳便于时间过滤断言
const T1 = new Date('2026-12-01T10:00:00').getTime()
const T2 = new Date('2026-12-02T10:00:00').getTime()
const T3 = new Date('2026-12-03T10:00:00').getTime()

const MESSAGES = [
  { _stableId: 'm1', output_type: 'user_input', text: '请帮我修复 error 问题', timestamp: T1 },
  { _stableId: 'm2', output_type: 'STREAM', text: '已定位到 timeout 异常', timestamp: T2 },
  { _stableId: 'm3', output_type: 'execution', text: 'npm run build 成功', timestamp: T3 },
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

function visibleCount(wrapper) {
  return wrapper.findAll('article.message').length
}

describe('SessionPanel 消息过滤', () => {
  test('默认无过滤，显示全部消息', () => {
    const wrapper = mountPanel()
    expect(visibleCount(wrapper)).toBe(3)
    wrapper.unmount()
  })

  test('按类型过滤', async () => {
    const wrapper = mountPanel()
    // 打开过滤面板
    await wrapper.find('.message-filter-toggle').trigger('click')
    // 勾选「执行」类型
    const chips = wrapper.findAll('.message-filter-type-chip')
    const execChip = chips.find(c => c.text().includes('执行'))
    await execChip.find('input').setValue(true)
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    expect(wrapper.find('article.message').text()).toContain('npm run build')
    wrapper.unmount()
  })

  test('关键词子串过滤', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.message-filter-toggle').trigger('click')
    const input = wrapper.find('.message-filter-input[type="text"]')
    await input.setValue('timeout')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    expect(wrapper.find('article.message').text()).toContain('timeout')
    wrapper.unmount()
  })

  test('关键词通配符过滤（* 与 ?）', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.message-filter-toggle').trigger('click')
    const input = wrapper.find('.message-filter-input[type="text"]')
    // *error* 应匹配 m1
    await input.setValue('*error*')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    // t?meout 应匹配 timeout
    await input.setValue('t?meout')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    wrapper.unmount()
  })

  test('时间范围过滤', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.message-filter-toggle').trigger('click')
    const timeInputs = wrapper.findAll('.message-filter-input[type="datetime-local"]')
    // 起始时间设为 T2 之后（本地时间字符串）
    const from = new Date(T2).toISOString().slice(0, 16)
    await timeInputs[0].setValue(from)
    await wrapper.vm.$nextTick()
    // 应只剩 T2、T3 两条
    expect(visibleCount(wrapper)).toBe(2)
    wrapper.unmount()
  })

  test('多条件 AND 组合', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.message-filter-toggle').trigger('click')
    // 类型选 Agent + 关键词 timeout
    const chips = wrapper.findAll('.message-filter-type-chip')
    const agentChip = chips.find(c => c.text().includes('Agent'))
    await agentChip.find('input').setValue(true)
    await wrapper.find('.message-filter-input[type="text"]').setValue('timeout')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    expect(wrapper.find('article.message').text()).toContain('timeout')
    wrapper.unmount()
  })

  test('无匹配显示空提示', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.message-filter-toggle').trigger('click')
    await wrapper.find('.message-filter-input[type="text"]').setValue('不存在的关键词xyz')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(0)
    expect(wrapper.find('.message-filter-empty').exists()).toBe(true)
    wrapper.unmount()
  })

  test('真实后端类型（SYSTEM/CODE/SUCCESS/TOOL）动态生成选项并可过滤', async () => {
    const realMessages = [
      { _stableId: 'r1', output_type: 'SYSTEM', text: 'Agent 思考中', timestamp: T1 },
      { _stableId: 'r2', output_type: 'CODE', text: 'print(1)', timestamp: T2 },
      { _stableId: 'r3', output_type: 'SUCCESS', text: '执行成功', timestamp: T3 },
      { _stableId: 'r4', output_type: 'TOOL', text: '调用工具', timestamp: T3 },
    ]
    const wrapper = mountPanel({ messages: realMessages })
    await wrapper.find('.message-filter-toggle').trigger('click')
    const chips = wrapper.findAll('.message-filter-type-chip')
    // 选项应来自实际消息类型，label 为中文映射
    const labels = chips.map(c => c.text())
    expect(labels).toContain('系统')
    expect(labels).toContain('代码')
    expect(labels).toContain('成功')
    expect(labels).toContain('工具')

    // 选「代码」应只剩 CODE 一条
    const codeChip = chips.find(c => c.text().includes('代码'))
    await codeChip.find('input').setValue(true)
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    expect(wrapper.find('article.message').text()).toContain('print(1)')
    wrapper.unmount()
  })

  test('重置后恢复全部消息', async () => {
    const wrapper = mountPanel()
    await wrapper.find('.message-filter-toggle').trigger('click')
    await wrapper.find('.message-filter-input[type="text"]').setValue('timeout')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(1)
    // 点击重置
    const resetBtn = wrapper.findAll('.message-filter-reset')[0]
    await resetBtn.trigger('click')
    await wrapper.vm.$nextTick()
    expect(visibleCount(wrapper)).toBe(3)
    wrapper.unmount()
  })
})
