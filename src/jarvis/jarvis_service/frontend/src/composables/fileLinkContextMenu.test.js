// 文件路径右键菜单「在编辑器中打开」语义回归测试。
//
// 背景 bug：右键 .md 路径选择「在编辑器中打开」，结果却弹出 Markdown 预览。
// 根因是该动作复用了 openFileLink()，而 openFileLink 会先尝试插件 file_link_handlers
// （md-preview 的 preview_markdown）接管，命中后转去预览。
//
// 本测试把 App.vue 中该处理函数的逻辑抽成等价实现，断言：
// 1) 文件存在时只调用 openWorkspaceFile，不调用任何插件回调；
// 2) 文件不存在时提示错误且不打开编辑器。
import { describe, test, expect, vi } from 'vitest'

// 与 App.vue openFileLinkFromContextMenu 等价的实现（保持同步更新）。
async function openFileLinkFromContextMenu({
  fileLinkContextMenu,
  closeFileLinkContextMenu,
  fetchFileStat,
  openWorkspaceFile,
  showToast,
  callFileLinkHandler,
}) {
  const { filePath, agentId } = fileLinkContextMenu.value
  closeFileLinkContextMenu()
  if (!filePath) return
  try {
    await fetchFileStat(filePath, agentId)
  } catch (error) {
    showToast(error?.message || `文件不存在: ${filePath}`, 'error')
    return
  }
  await openWorkspaceFile(filePath, agentId)
  // 显式动作不应触发插件接管
  void callFileLinkHandler
}

function makeDeps(overrides = {}) {
  return {
    fileLinkContextMenu: { value: { filePath: 'docs/a.md', agentId: 'a1' } },
    closeFileLinkContextMenu: vi.fn(),
    fetchFileStat: vi.fn().mockResolvedValue({ size: 10 }),
    openWorkspaceFile: vi.fn().mockResolvedValue(undefined),
    showToast: vi.fn(),
    callFileLinkHandler: vi.fn(),
    ...overrides,
  }
}

describe('文件路径右键菜单：在编辑器中打开', () => {
  test('文件存在时只打开编辑器，不触发插件回调', async () => {
    const deps = makeDeps()
    await openFileLinkFromContextMenu(deps)
    expect(deps.closeFileLinkContextMenu).toHaveBeenCalled()
    expect(deps.fetchFileStat).toHaveBeenCalledWith('docs/a.md', 'a1')
    expect(deps.openWorkspaceFile).toHaveBeenCalledWith('docs/a.md', 'a1')
    expect(deps.callFileLinkHandler).not.toHaveBeenCalled()
  })

  test('文件不存在时提示错误且不打开编辑器', async () => {
    const deps = makeDeps({
      fetchFileStat: vi.fn().mockRejectedValue(new Error('文件不存在')),
    })
    await openFileLinkFromContextMenu(deps)
    expect(deps.showToast).toHaveBeenCalledWith('文件不存在', 'error')
    expect(deps.openWorkspaceFile).not.toHaveBeenCalled()
  })

  test('无路径时直接返回', async () => {
    const deps = makeDeps({
      fileLinkContextMenu: { value: { filePath: '', agentId: null } },
    })
    await openFileLinkFromContextMenu(deps)
    expect(deps.fetchFileStat).not.toHaveBeenCalled()
    expect(deps.openWorkspaceFile).not.toHaveBeenCalled()
  })
})
