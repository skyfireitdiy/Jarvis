// exportMarkdown 单元测试（node --test）
import { test } from 'node:test'
import assert from 'node:assert'
import { messagesToMarkdown } from './exportMarkdown.js'

test('生成包含标题、消息数与各消息的 Markdown', () => {
  const messages = [
    { output_type: 'user_input', text: '你好', timestamp: 1700000000000 },
    { output_type: 'STREAM', agent_name: 'A1', text: '# 标题\n正文', timestamp: 1700000001000 },
  ]
  const md = messagesToMarkdown(messages, { title: '测试会话' })
  assert.ok(md.includes('# 测试会话'))
  assert.ok(md.includes('消息数：2'))
  assert.ok(md.includes('## 👤 用户'))
  assert.ok(md.includes('> 你好'))
  assert.ok(md.includes('## 🤖 Agent（A1）'))
  assert.ok(md.includes('# 标题\n正文'))
})

test('空消息列表给出提示', () => {
  const md = messagesToMarkdown([], { title: '空会话' })
  assert.ok(md.includes('没有可导出的消息'))
})

test('DIFF 消息解析为文件路径', () => {
  const messages = [
    { output_type: 'DIFF', text: JSON.stringify({ file_path: 'a/b.js', additions: 3, deletions: 1 }) },
  ]
  const md = messagesToMarkdown(messages)
  assert.ok(md.includes('`a/b.js`'))
  assert.ok(md.includes('+3 / -1'))
})

test('运行状态噪音（success/info/progress 等）默认被过滤', () => {
  const messages = [
    { output_type: 'user_input', text: '做点什么' },
    { output_type: 'success', text: '✅ 模型响应完成: 1.2秒' },
    { output_type: 'progress', text: '50%' },
    { output_type: 'result', text: '完成了' },
  ]
  const md = messagesToMarkdown(messages)
  assert.ok(md.includes('做点什么'))
  assert.ok(md.includes('完成了'))
  assert.ok(!md.includes('模型响应完成'))
  assert.ok(!md.includes('50%'))
})

test('工具调用以紧凑步骤呈现', () => {
  const messages = [
    { output_type: 'tool', text: '🔧 执行工具 read_file\n    path = a.js\n    line = 1' },
  ]
  const md = messagesToMarkdown(messages)
  assert.ok(md.includes('🔧 工具调用'))
  assert.ok(md.includes('🔧 执行工具 read_file'))
})

test('未知类型显示原值', () => {
  const messages = [{ output_type: 'CUSTOM_TYPE', text: 'x' }]
  const md = messagesToMarkdown(messages)
  assert.ok(md.includes('**CUSTOM_TYPE**'))
  assert.ok(md.includes('x'))
})
