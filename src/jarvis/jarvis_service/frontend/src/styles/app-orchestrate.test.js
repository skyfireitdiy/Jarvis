// 编排弹窗样式回归测试：防止表单列被长内容（如长 option 文本的 select）撑开导致溢出弹窗
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const css = readFileSync(resolve(process.cwd(), 'src/styles/app-orchestrate.css'), 'utf-8')

function ruleBody(selector) {
  const idx = css.indexOf(selector)
  expect(idx, `未找到规则 ${selector}`).toBeGreaterThan(-1)
  const start = css.indexOf('{', idx)
  const end = css.indexOf('}', start)
  return css.slice(start + 1, end)
}

describe('app-orchestrate.css 布局约束', () => {
  it('编排表单网格列使用 minmax(0, 1fr)，避免被内容 min-content 撑开', () => {
    expect(ruleBody('.orchestrate-form {')).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(0,\s*1fr\)/)
  })
  it('窄屏下表单网格列同样使用 minmax(0, 1fr)', () => {
    const media = css.slice(css.indexOf('@media (max-width: 640px)'))
    expect(media).toMatch(/\.orchestrate-form\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\)/)
  })
  it('表单字段与目录行允许收缩（min-width: 0）', () => {
    expect(ruleBody('.orchestrate-field {')).toMatch(/min-width:\s*0/)
    expect(ruleBody('.orchestrate-dir-row {')).toMatch(/min-width:\s*0/)
  })
  it('来源行允许换行，窄视口下不溢出弹窗', () => {
    expect(ruleBody('.orchestrate-source-row {')).toMatch(/flex-wrap:\s*wrap/)
  })
  it('高级选项折叠区：复选网格自适应列数并限高滚动，名称省略不撑开', () => {
    expect(ruleBody('.orchestrate-advanced .advanced-check-grid {')).toMatch(/grid-template-columns:\s*repeat\(auto-fill,\s*minmax\(140px,\s*1fr\)\)/)
    expect(ruleBody('.orchestrate-advanced .advanced-check-grid {')).toMatch(/max-height:\s*160px/)
    expect(ruleBody('.orchestrate-advanced .advanced-check-grid {')).toMatch(/overflow-y:\s*auto/)
    expect(ruleBody('.orchestrate-advanced .advanced-check span {')).toMatch(/text-overflow:\s*ellipsis/)
  })
})
