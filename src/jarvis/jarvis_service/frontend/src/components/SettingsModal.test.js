// SettingsModal 外观设置（壁纸 + 界面透明度）单元测试（vitest + @vue/test-utils + jsdom）
// 覆盖：
// 1. 壁纸区块渲染：预览图、选择/移除按钮
// 2. 透明度滑块渲染与初始值
// 3. 拖动滑块 emit update:uiOpacity（实时预览）与 saveUiOpacitySetting（松手持久化）
// 4. 选择图片后调用网关上传接口，成功 emit saveWallpaperSetting(url)
// 5. 上传失败时提示错误且不 emit
// 6. 移除壁纸调用 DELETE 接口并 emit 空 URL
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import SettingsModal from './SettingsModal.vue'

function makeFetchMock({ ok = true, body = { success: true, url: '/uploads/wallpaper/wallpaper.png' } } = {}) {
  return vi.fn().mockResolvedValue({
    ok,
    status: ok ? 200 : 500,
    json: async () => body,
  })
}

// 打开弹窗时会自动 GET /api/wallpaper 查询网关壁纸（跨终端发现）。
// 默认 mock 让该查询返回「网关无壁纸」，避免干扰上传/移除用例的调用计数。
function makeGatewayWallpaperMock({ url = '', wallpapers = null } = {}) {
  const list = wallpapers || (url ? [{ url, name: url.split('/').pop() }] : [])
  return vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => ({ success: true, url: url || null, wallpapers: list }),
  })
}
function mountModal(props = {}) {
  const fetchWithAuth = props.fetchWithAuth || makeGatewayWallpaperMock()
  const wrapper = mount(SettingsModal, {
    props: {
      visible: true,
      historyStorage: {
        getTotalCount: () => 0,
        getStorageInfo: () => ({ totalSizeFormatted: '0 B' }),
      },
      showToast: vi.fn(),
      ...props,
      fetchWithAuth,
    },
  })
  return wrapper
}
// 取出指定 HTTP 方法的调用（跳过弹窗打开时的 GET 查询）
function callsOfMethod(fetchWithAuth, method) {
  return fetchWithAuth.mock.calls.filter(([, options]) => (options?.method || 'GET') === method)
}

describe('SettingsModal 外观设置 - 渲染', () => {
  it('渲染壁纸区块与透明度滑块', () => {
    const wrapper = mountModal()
    expect(wrapper.text()).toContain('工作区壁纸')
    expect(wrapper.text()).toContain('界面透明度')
    expect(wrapper.find('.wallpaper-actions').exists()).toBe(true)
    expect(wrapper.find('.opacity-slider').exists()).toBe(true)
  })

  it('未设置壁纸时预览区显示占位文案', () => {
    const wrapper = mountModal({ wallpaperUrl: '' })
    const preview = wrapper.find('.wallpaper-preview')
    expect(preview.classes()).toContain('empty')
    expect(preview.text()).toContain('未设置壁纸')
    expect(preview.find('img').exists()).toBe(false)
  })

  it('已设置壁纸时渲染预览图，并把相对路径拼成网关绝对地址', () => {
    const wrapper = mountModal({
      wallpaperUrl: '/uploads/wallpaper/wallpaper.png',
      gatewayUrl: '127.0.0.1:8000',
      getHttpProtocol: () => 'http',
    })
    const img = wrapper.find('.wallpaper-preview img')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('http://127.0.0.1:8000/uploads/wallpaper/wallpaper.png')
  })

  it('透明度滑块采用传入的初始值', () => {
    const wrapper = mountModal({ uiOpacity: 45 })
    expect(wrapper.find('.opacity-slider').element.value).toBe('45')
    expect(wrapper.find('.opacity-value').text()).toBe('45%')
  })

  it('透明度低于下限时被归一化到 20', () => {
    const wrapper = mountModal({ uiOpacity: 5 })
    expect(wrapper.find('.opacity-value').text()).toBe('20%')
  })
})

describe('SettingsModal 外观设置 - 透明度交互', () => {
  it('拖动滑块实时 emit update:uiOpacity，松手 emit saveUiOpacitySetting', async () => {
    const wrapper = mountModal({ uiOpacity: 100 })
    const slider = wrapper.find('.opacity-slider')
    await slider.setValue('60')
    expect(wrapper.emitted('update:uiOpacity')?.at(-1)).toEqual([60])
    await slider.trigger('change')
    expect(wrapper.emitted('saveUiOpacitySetting')?.at(-1)).toEqual([60])
  })
})

describe('SettingsModal 外观设置 - 壁纸上传与移除', () => {
  beforeEach(() => {
    // jsdom 未实现 FileReader.readAsDataURL，这里补一个最小实现
    class FakeFileReader {
      readAsDataURL() {
        this.result = 'data:image/png;base64,iVBORw0KGgo='
        setTimeout(() => this.onload && this.onload(), 0)
      }
    }
    globalThis.FileReader = FakeFileReader
  })

  it('选择图片后调用上传接口并 emit 返回的 URL', async () => {
    const fetchWithAuth = makeFetchMock()
    const wrapper = mountModal({ fetchWithAuth })
    const file = new File([new Uint8Array([1, 2, 3])], 'a.png', { type: 'image/png' })
    const input = wrapper.find('.wallpaper-file-input')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    // 等待 FileReader 回调 + fetch 完成
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.vm.$nextTick()

    const uploadCalls = callsOfMethod(fetchWithAuth, 'POST')
    expect(uploadCalls).toHaveLength(1)
    const [url, options] = uploadCalls[0]
    expect(url).toContain('/api/wallpaper/upload')
    expect(options.method).toBe('POST')
    expect(wrapper.emitted('saveWallpaperSetting')?.at(-1)).toEqual([
      '/uploads/wallpaper/wallpaper.png',
    ])
  })

  it('一次选择多个文件时逐个上传，并启用最后一张', async () => {
    let seq = 0
    const fetchWithAuth = vi.fn().mockImplementation(async (url) => {
      if (String(url).includes('/api/wallpaper/upload')) {
        seq += 1
        return {
          ok: true,
          status: 200,
          json: async () => ({
            success: true,
            url: `/uploads/wallpaper/wallpaper_${seq}.png`,
          }),
        }
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          success: true,
          url: '/uploads/wallpaper/wallpaper_2.png',
          wallpapers: [
            { url: '/uploads/wallpaper/wallpaper_2.png' },
            { url: '/uploads/wallpaper/wallpaper_1.png' },
          ],
        }),
      }
    })
    const wrapper = mountModal({ fetchWithAuth, wallpaperUrl: '' })
    await new Promise((r) => setTimeout(r, 20))
    const files = [
      new File([new Uint8Array([1])], 'a.png', { type: 'image/png' }),
      new File([new Uint8Array([2])], 'b.png', { type: 'image/png' }),
    ]
    const input = wrapper.find('.wallpaper-file-input')
    expect(input.attributes('multiple')).toBeDefined()
    Object.defineProperty(input.element, 'files', { value: files, configurable: true })
    await input.trigger('change')
    await new Promise((r) => setTimeout(r, 30))

    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(2)
    expect(wrapper.emitted('saveWallpaperSetting')?.at(-1)).toEqual([
      '/uploads/wallpaper/wallpaper_2.png',
    ])
    // 上传后壁纸库列表刷新为 2 张
    expect(wrapper.findAll('.wallpaper-thumb')).toHaveLength(2)
  })

  it('非图片类型直接提示错误且不发起请求', async () => {
    const fetchWithAuth = makeFetchMock()
    const showToast = vi.fn()
    // 本机已有壁纸，避免弹窗打开时的自动发现流程 emit saveWallpaperSetting 干扰断言
    const wrapper = mountModal({
      fetchWithAuth,
      showToast,
      wallpaperUrl: '/uploads/wallpaper/wallpaper.png',
    })
    const file = new File(['x'], 'a.txt', { type: 'text/plain' })
    const input = wrapper.find('.wallpaper-file-input')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await new Promise((r) => setTimeout(r, 20))

    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
    expect(showToast).toHaveBeenCalled()
    expect(wrapper.emitted('saveWallpaperSetting')).toBeFalsy()
  })

  it('上传失败时提示错误且不 emit', async () => {
    const fetchWithAuth = makeFetchMock({
      ok: false,
      body: { success: false, error: { message: 'Permission denied: file:upload' } },
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast })
    const file = new File([new Uint8Array([1])], 'a.png', { type: 'image/png' })
    const input = wrapper.find('.wallpaper-file-input')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await new Promise((r) => setTimeout(r, 20))

    // 多选上传时错误提示带文件名前缀
    expect(showToast).toHaveBeenCalledWith('「a.png」Permission denied: file:upload', 'error')
    expect(wrapper.emitted('saveWallpaperSetting')).toBeFalsy()
  })

  it('点击移除壁纸调用 DELETE 接口并 emit 空 URL', async () => {
    const fetchWithAuth = makeFetchMock({ body: { success: true, removed: true } })
    const wrapper = mountModal({
      fetchWithAuth,
      wallpaperUrl: '/uploads/wallpaper/wallpaper.png',
    })
    const removeBtn = wrapper
      .findAll('.wallpaper-actions button')
      .find((b) => b.text().includes('移除壁纸'))
    await removeBtn.trigger('click')
    await new Promise((r) => setTimeout(r, 20))

    const deleteCalls = callsOfMethod(fetchWithAuth, 'DELETE')
    expect(deleteCalls).toHaveLength(1)
    const [url, options] = deleteCalls[0]
    expect(url).toContain('/api/wallpaper')
    expect(options.method).toBe('DELETE')
    expect(wrapper.emitted('saveWallpaperSetting')?.at(-1)).toEqual([''])
  })
})

describe('SettingsModal 外观设置 - 跨终端发现网关壁纸', () => {
  it('本机未设置壁纸时，打开弹窗自动拉取网关壁纸并启用', async () => {
    const fetchWithAuth = makeGatewayWallpaperMock({ url: '/uploads/wallpaper/wallpaper.png' })
    const wrapper = mountModal({ fetchWithAuth, wallpaperUrl: '' })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.vm.$nextTick()

    const [url] = fetchWithAuth.mock.calls[0]
    expect(url).toContain('/api/wallpaper')
    expect(wrapper.emitted('saveWallpaperSetting')?.at(-1)).toEqual([
      '/uploads/wallpaper/wallpaper.png',
    ])
    const img = wrapper.find('.wallpaper-preview img')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('http://127.0.0.1:8000/uploads/wallpaper/wallpaper.png')
  })

  it('本机已设置壁纸时，自动拉取不会覆盖本机设置', async () => {
    const fetchWithAuth = makeGatewayWallpaperMock({ url: '/uploads/wallpaper/other.png' })
    const wrapper = mountModal({
      fetchWithAuth,
      wallpaperUrl: '/uploads/wallpaper/mine.png',
    })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('saveWallpaperSetting')).toBeFalsy()
    // 本机与网关当前壁纸不一致时给出提示
    expect(wrapper.text()).toContain('本机壁纸与网关当前壁纸不一致')
  })

  it('网关无壁纸时提示「尚未保存任何壁纸」', async () => {
    const wrapper = mountModal({ wallpaperUrl: '' })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('网关尚未保存任何壁纸')
  })

  it('渲染网关壁纸库缩略图，点击缩略图切换当前壁纸', async () => {
    const fetchWithAuth = makeGatewayWallpaperMock({
      wallpapers: [
        { url: '/uploads/wallpaper/wallpaper_2.png' },
        { url: '/uploads/wallpaper/wallpaper_1.png' },
      ],
    })
    const wrapper = mountModal({
      fetchWithAuth,
      wallpaperUrl: '/uploads/wallpaper/wallpaper_2.png',
    })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.vm.$nextTick()

    const thumbs = wrapper.findAll('.wallpaper-thumb')
    expect(thumbs).toHaveLength(2)
    // 当前壁纸高亮
    expect(thumbs[0].classes()).toContain('active')

    await thumbs[1].trigger('click')
    expect(wrapper.emitted('saveWallpaperSetting')?.at(-1)).toEqual([
      '/uploads/wallpaper/wallpaper_1.png',
    ])
  })

  it('点击缩略图上的删除按钮只删除该张壁纸', async () => {
    const fetchWithAuth = vi.fn().mockImplementation(async (url, options) => {
      if ((options?.method || 'GET') === 'DELETE') {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            success: true,
            removed: true,
            url: '/uploads/wallpaper/wallpaper_2.png',
            wallpapers: [{ url: '/uploads/wallpaper/wallpaper_2.png' }],
          }),
        }
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          success: true,
          url: '/uploads/wallpaper/wallpaper_2.png',
          wallpapers: [
            { url: '/uploads/wallpaper/wallpaper_2.png' },
            { url: '/uploads/wallpaper/wallpaper_1.png' },
          ],
        }),
      }
    })
    const wrapper = mountModal({
      fetchWithAuth,
      wallpaperUrl: '/uploads/wallpaper/wallpaper_1.png',
    })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.vm.$nextTick()

    const removeBtn = wrapper.findAll('.wallpaper-thumb-remove')[1]
    await removeBtn.trigger('click')
    await new Promise((r) => setTimeout(r, 30))

    const deleteCalls = callsOfMethod(fetchWithAuth, 'DELETE')
    expect(deleteCalls).toHaveLength(1)
    expect(deleteCalls[0][0]).toContain('url=%2Fuploads%2Fwallpaper%2Fwallpaper_1.png')
    // 删掉的是当前壁纸，自动切到剩余第一张
    expect(wrapper.emitted('saveWallpaperSetting')?.at(-1)).toEqual([
      '/uploads/wallpaper/wallpaper_2.png',
    ])
  })

  it('点击「使用网关壁纸」按钮启用网关壁纸', async () => {
    const fetchWithAuth = makeGatewayWallpaperMock({ url: '/uploads/wallpaper/wallpaper.png' })
    const wrapper = mountModal({ fetchWithAuth, wallpaperUrl: '' })
    await new Promise((r) => setTimeout(r, 20))
    const btn = wrapper
      .findAll('.wallpaper-actions button')
      .find((b) => b.text().includes('使用网关壁纸'))
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    expect(callsOfMethod(fetchWithAuth, 'GET').length).toBeGreaterThanOrEqual(2)
  })

  it('调用网关接口前先回填 token（getToken）', async () => {
    const getToken = vi.fn()
    const fetchWithAuth = makeGatewayWallpaperMock({ url: '' })
    mountModal({ fetchWithAuth, getToken, wallpaperUrl: '' })
    await new Promise((r) => setTimeout(r, 20))
    expect(getToken).toHaveBeenCalled()
  })
})

// ===== 模型组区块 =====
// fetchWithAuth 通用 mock：按 URL 分发响应
function makeRoutedFetchMock(routes) {
  return vi.fn().mockImplementation((url, options) => {
    for (const [pattern, body] of Object.entries(routes)) {
      if (url.includes(pattern)) {
        return Promise.resolve({ ok: true, status: 200, json: async () => body })
      }
    }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({ success: true }) })
  })
}
const MODEL_GROUPS_BODY = {
  success: true,
  data: [
    { name: 'ds', smart_model: 'deepseek-flash', normal_model: 'deepseek-flash', cheap_model: 'deepseek-flash' },
    { name: 'nvidia', smart_model: 'nemotron', normal_model: 'nemotron', cheap_model: 'nemotron' },
  ],
  default_llm_group: 'ds',
}

describe('SettingsModal 模型组 - 渲染与权限', () => {
  it('渲染模型组列表并高亮当前组', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
    })
    const wrapper = mountModal({ fetchWithAuth })
    await new Promise((r) => setTimeout(r, 20))
    expect(wrapper.text()).toContain('模型组')
    const rows = wrapper.findAll('.model-group-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('ds')
    expect(rows[0].classes()).toContain('active')
    expect(rows[0].text()).toContain('当前')
    // 当前组不显示切换按钮
    expect(rows[0].findAll('button').length).toBe(0)
  })

  it('有 admin:config 权限时非当前组显示切换按钮', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
    })
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const rows = wrapper.findAll('.model-group-row')
    expect(rows[1].find('button').exists()).toBe(true)
  })

  it('无权限时不显示切换按钮，提示需要权限', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
    })
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => false })
    await new Promise((r) => setTimeout(r, 20))
    expect(wrapper.findAll('.model-group-row button').length).toBe(0)
    expect(wrapper.text()).toContain('admin:config')
  })
})

describe('SettingsModal 模型组 - 切换', () => {
  it('点击切换按钮提交 llm_group 单节并提示热生效', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
      '/api/nodes/master/config': { success: true, data: { config_reloaded: true } },
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const rows = wrapper.findAll('.model-group-row')
    const switchBtn = rows[1].find('button')
    await switchBtn.trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const postCalls = callsOfMethod(fetchWithAuth, 'POST')
    expect(postCalls).toHaveLength(1)
    expect(postCalls[0][0]).toContain('/api/nodes/master/config')
    const payload = JSON.parse(postCalls[0][1].body)
    expect(payload.config_sections).toEqual(['llm_group'])
    expect(payload.config_data).toEqual({ llm_group: 'nvidia' })
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('热生效'), 'success')
    // 切换后当前组高亮转移
    expect(rows[1].classes()).toContain('active')
  })

  it('后端热重载失败时提示需重启网关', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
      '/api/nodes/master/config': {
        success: true,
        data: { config_reloaded: false, reload_error: '配置加载失败' },
      },
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const switchBtn = wrapper.findAll('.model-group-row')[1].find('button')
    await switchBtn.trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('热重载失败'), 'error')
  })

  it('切换接口失败时提示错误且不高亮转移', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
    })
    // 覆盖 POST 分支返回失败
    fetchWithAuth.mockImplementation((url, options) => {
      if (url.includes('/api/nodes/master/config')) {
        return Promise.resolve({
          ok: false,
          status: 403,
          json: async () => ({ success: false, error: { message: 'Permission denied' } }),
        })
      }
      if (url.includes('/api/model-groups')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => MODEL_GROUPS_BODY })
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ success: true, url: null, wallpapers: [] }) })
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const switchBtn = wrapper.findAll('.model-group-row')[1].find('button')
    await switchBtn.trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Permission denied'), 'error')
    // 当前组仍是 ds
    const rows = wrapper.findAll('.model-group-row')
    expect(rows[0].classes()).toContain('active')
    expect(rows[1].classes()).not.toContain('active')
  })
})

describe('SettingsModal Tab 导航', () => {
  it('渲染 5 个 tab（通用/外观/模型/连接/账户），默认激活通用', () => {
    const wrapper = mountModal()
    const tabs = wrapper.findAll('.settings-tab')
    expect(tabs).toHaveLength(5)
    expect(tabs.map((t) => t.text())).toEqual(['⚙通用', '🎨外观', '🧠模型', '🔌连接', '👤账户'])
    expect(tabs[0].classes()).toContain('active')
    expect(tabs[0].attributes('aria-selected')).toBe('true')
    // 默认只显示通用面板
    const visiblePanels = wrapper.findAll('.settings-panel').filter((p) => p.attributes('aria-hidden') !== 'true')
    expect(visiblePanels).toHaveLength(1)
    // 通用面板包含免登录开关
    expect(visiblePanels[0].find('.toggle-switch').exists()).toBe(true)
  })

  it('点击 tab 切换面板显隐与激活态', async () => {
    const wrapper = mountModal()
    const tabs = wrapper.findAll('.settings-tab')
    // 切到外观：壁纸区块可见，通用开关所在面板隐藏
    await tabs[1].trigger('click')
    let visiblePanels = wrapper.findAll('.settings-panel').filter((p) => p.attributes('aria-hidden') !== 'true')
    expect(visiblePanels).toHaveLength(1)
    expect(visiblePanels[0].find('.wallpaper-preview').exists()).toBe(true)
    expect(tabs[1].classes()).toContain('active')
    expect(tabs[0].classes()).not.toContain('active')
    // 切到模型：模型组列表可见
    await tabs[2].trigger('click')
    visiblePanels = wrapper.findAll('.settings-panel').filter((p) => p.attributes('aria-hidden') !== 'true')
    expect(visiblePanels[0].find('.model-group-list, .form-help').exists()).toBe(true)
    // 切到连接：终端名称输入可见
    await tabs[3].trigger('click')
    visiblePanels = wrapper.findAll('.settings-panel').filter((p) => p.attributes('aria-hidden') !== 'true')
    expect(visiblePanels[0].find('.node-name-input').exists()).toBe(true)
    // 切到账户：修改密码表单可见
    await tabs[4].trigger('click')
    visiblePanels = wrapper.findAll('.settings-panel').filter((p) => p.attributes('aria-hidden') !== 'true')
    expect(visiblePanels[0].find('input[type="password"]').exists()).toBe(true)
  })

  it('重新打开弹窗时重置到通用 tab', async () => {
    const wrapper = mountModal()
    await wrapper.findAll('.settings-tab')[4].trigger('click')
    expect(wrapper.findAll('.settings-tab')[4].classes()).toContain('active')
    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })
    expect(wrapper.findAll('.settings-tab')[0].classes()).toContain('active')
    expect(wrapper.findAll('.settings-tab')[4].classes()).not.toContain('active')
  })
})
