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

// ===== 模型定义（llms）与模型组（llm_groups）管理 =====
const NODE_CONFIG_BODY = {
  success: true,
  data: {
    node_id: 'master',
    config: {
      llms: {
        'deepseek-main': { platform: 'openai', model: 'deepseek-chat', max_input_token_count: 128000, llm_config: { api_key: 'sk-x' } },
        'nemotron-main': { platform: 'claude', model: 'nemotron', retry_policy: { type: 'exponential', base_delay: 2.0, max_retries: 5 } },
        'spare-llm': { platform: 'jev', model: 'spare-model' },
      },
      llm_groups: {
        ds: { normal_llm: 'deepseek-main', cheap_llm: 'deepseek-main', smart_llm: 'deepseek-main', ENV: { K: 'V' } },
        nvidia: { normal_llm: 'nemotron-main', smart_llm: 'nemotron-main' },
      },
      llm_group: 'ds',
      other_section: { keep: true },
    },
  },
}
// 有权限时的通用 mock：壁纸空 + 模型组列表 + 完整配置
function makeAdminFetchMock({ configBody = NODE_CONFIG_BODY, groupsBody = MODEL_GROUPS_BODY } = {}) {
  return makeRoutedFetchMock({
    '/api/wallpaper': { success: true, url: null, wallpapers: [] },
    '/api/model-groups': groupsBody,
    '/api/nodes/master/config': configBody,
  })
}
describe('SettingsModal 模型/模型组管理 - 渲染与权限', () => {
  it('有 admin:config 权限时渲染模型定义与模型组管理列表', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    expect(wrapper.text()).toContain('模型定义')
    expect(wrapper.text()).toContain('模型组管理')
    // 模型定义：三条，摘要含平台与模型名，保留的 llm_config 不展示但存在
    const llmSection = wrapper.find('.llm-manage-section')
    const groupSection = wrapper.find('.group-manage-section')
    expect(llmSection.findAll('.model-group-row')).toHaveLength(3)
    expect(groupSection.findAll('.model-group-row')).toHaveLength(2)
    expect(wrapper.text()).toContain('deepseek-main')
    expect(wrapper.text()).toContain('openai · deepseek-chat')
    expect(wrapper.text()).toContain('claude · nemotron · 重试:exponential')
    // 模型组管理：当前组高亮
    const groupRows = groupSection.findAll('.model-group-row').filter((r) => r.text().includes('ds'))
    expect(groupRows.length).toBeGreaterThan(0)
    expect(groupRows[0].classes()).toContain('active')
    // 有新增按钮
    expect(wrapper.findAll('.model-add-btn').length).toBe(2)
  })
  it('无权限时不请求节点配置，模型/模型组区块只读', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => false })
    await new Promise((r) => setTimeout(r, 20))
    expect(wrapper.text()).toContain('只读')
    const configCalls = fetchWithAuth.mock.calls.filter(([url]) => String(url).includes('/api/nodes/master/config'))
    expect(configCalls).toHaveLength(0)
    expect(wrapper.find('.model-add-btn').exists()).toBe(false)
    expect(wrapper.find('.config-editor-overlay').exists()).toBe(false)
  })
  it('配置加载失败时显示空态文案且无新增按钮可用入口异常', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
      '/api/nodes/master/config': { success: false, error: { message: 'Config file not found' } },
    })
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    expect(wrapper.text()).toContain('未定义任何模型')
    expect(wrapper.text()).toContain('未配置任何模型组')
  })
})
describe('SettingsModal 模型定义 - 新增/编辑/删除', () => {
  it('新增模型：填写表单后提交 llms+llm_groups 完整两节', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.findAll('.model-add-btn')[0].trigger('click')
    expect(wrapper.find('.config-editor-overlay').exists()).toBe(true)
    expect(wrapper.find('.config-editor-title').text()).toBe('新增模型')
    // 填表
    const inputs = wrapper.findAll('.config-editor-field input')
    await inputs[0].setValue('new-llm') // 名称
    await inputs[1].setValue('jev') // 平台
    await inputs[2].setValue('glm-4') // 模型名
    await inputs[3].setValue('99999') // max_input_token_count
    // 重试策略选 fixed
    const select = wrapper.find('.config-editor-select')
    await select.setValue('fixed')
    await wrapper.findAll('.config-editor-field input')[4].setValue('3') // 固定延迟（delay 字段）
    await wrapper.findAll('.config-editor-field input')[5].setValue('4') // 最大重试
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const postCalls = callsOfMethod(fetchWithAuth, 'POST')
    expect(postCalls).toHaveLength(1)
    const payload = JSON.parse(postCalls[0][1].body)
    expect(payload.config_sections).toEqual(['llms', 'llm_groups'])
    // 新条目写入 llms，原有条目保留（含 llm_config 等未知字段）
    // fixed 类型的延迟字段名是 delay（与后端 get_retry_policy 约定一致）
    expect(payload.config_data.llms['new-llm']).toEqual({
      platform: 'jev', model: 'glm-4', max_input_token_count: 99999,
      retry_policy: { type: 'fixed', delay: 3, max_retries: 4 },
    })
    expect(payload.config_data.llms['deepseek-main'].llm_config).toEqual({ api_key: 'sk-x' })
    // llm_groups 原样透传（含 ENV）
    expect(payload.config_data.llm_groups.ds.ENV).toEqual({ K: 'V' })
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('热生效'), 'success')
    // 保存成功后编辑器关闭
    expect(wrapper.find('.config-editor-overlay').exists()).toBe(false)
  })
  it('新增模型缺平台/模型名或重名时提示错误且不提交', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    // 缺模型名
    await wrapper.findAll('.model-add-btn')[0].trigger('click')
    let inputs = wrapper.findAll('.config-editor-field input')
    await inputs[0].setValue('x')
    await inputs[1].setValue('openai')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    expect(showToast).toHaveBeenCalledWith('请填写平台与模型名', 'error')
    // 重名
    await inputs[2].setValue('deepseek-chat')
    await inputs[0].setValue('deepseek-main')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('已存在'), 'error')
    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
  })
  it('编辑模型：回填表单、名称锁定，保存后保留未在表单中的字段', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    // 点击第一条（deepseek-main）的编辑按钮
    const llmRow = wrapper.findAll('.model-group-row').find((r) => r.text().includes('deepseek-main'))
    const editBtn = llmRow.findAll('button').find((b) => b.text() === '编辑')
    await editBtn.trigger('click')
    expect(wrapper.find('.config-editor-title').text()).toBe('编辑模型')
    const inputs = wrapper.findAll('.config-editor-field input')
    expect(inputs[0].element.value).toBe('deepseek-main')
    expect(inputs[0].element.disabled).toBe(true) // 编辑态名称锁定
    expect(inputs[1].element.value).toBe('openai')
    expect(inputs[2].element.value).toBe('deepseek-chat')
    expect(inputs[3].element.value).toBe('128000')
    // exponential 类型的延迟字段是 base_delay
    const select = wrapper.find('.config-editor-select')
    expect(select.element.value).toBe('')
    await select.setValue('exponential')
    const expInputs = wrapper.findAll('.config-editor-field input')
    await expInputs[4].setValue('2.5')
    await expInputs[5].setValue('6')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const payload = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[0][1].body)
    expect(payload.config_data.llms['deepseek-main'].retry_policy).toEqual({
      type: 'exponential', base_delay: 2.5, max_retries: 6,
    })
    // 重新打开编辑器，修改模型名保存
    const llmRow2 = wrapper.findAll('.model-group-row').find((r) => r.text().includes('deepseek-main'))
    await llmRow2.findAll('button').find((b) => b.text() === '编辑').trigger('click')
    await wrapper.findAll('.config-editor-field input')[2].setValue('deepseek-v3')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const payload2 = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[1][1].body)
    expect(payload2.config_data.llms['deepseek-main'].model).toBe('deepseek-v3')
    // 未在表单中的字段保留
    expect(payload2.config_data.llms['deepseek-main'].llm_config).toEqual({ api_key: 'sk-x' })
    expect(payload2.config_data.llms['deepseek-main'].max_input_token_count).toBe(128000)
  })
  it('编辑模型可清除可选字段（max_input_token_count/retry_policy）', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const llmRow = wrapper.findAll('.model-group-row').find((r) => r.text().includes('nemotron-main'))
    await llmRow.findAll('button').find((b) => b.text() === '编辑').trigger('click')
    const inputs = wrapper.findAll('.config-editor-field input')
    expect(inputs[3].element.value).toBe('') // nemotron 无 max_input_token_count
    // 清空 token 输入（先填再清）并把重试类型切回「不配置」
    await inputs[3].setValue('100')
    await inputs[3].setValue('')
    const select = wrapper.find('.config-editor-select')
    expect(select.element.value).toBe('exponential')
    await select.setValue('')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const payload = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[0][1].body)
    expect(payload.config_data.llms['nemotron-main'].max_input_token_count).toBeUndefined()
    expect(payload.config_data.llms['nemotron-main'].retry_policy).toBeUndefined()
  })
  it('删除被引用的模型被阻止并提示引用方', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const llmRow = wrapper.findAll('.model-group-row').find((r) => r.text().includes('deepseek-main'))
    const delBtn = llmRow.findAll('button').find((b) => b.text() === '删除')
    expect(delBtn.attributes('title')).toContain('被模型组引用')
    await delBtn.trigger('click')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('被模型组引用'), 'error')
    expect(confirmSpy).not.toHaveBeenCalled()
    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
    confirmSpy.mockRestore()
  })
  it('删除未被引用的模型：确认后整节提交且条目移除', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    // spare-llm 未被任何模型组引用，可删除
    const llmRow = wrapper.find('.llm-manage-section').findAll('.model-group-row').find((r) => r.text().includes('spare-llm'))
    await llmRow.findAll('button').find((b) => b.text() === '删除').trigger('click')
    expect(confirmSpy).toHaveBeenCalled()
    await new Promise((r) => setTimeout(r, 20))
    const payload = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[0][1].body)
    expect(payload.config_data.llms['spare-llm']).toBeUndefined()
    expect(payload.config_data.llms['deepseek-main']).toBeDefined()
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('已删除'), 'success')
    confirmSpy.mockRestore()
  })
  it('删除确认取消时不提交', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const llmRow = wrapper.find('.llm-manage-section').findAll('.model-group-row').find((r) => r.text().includes('spare-llm'))
    await llmRow.findAll('button').find((b) => b.text() === '删除').trigger('click')
    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
    confirmSpy.mockRestore()
  })
})
describe('SettingsModal 模型定义 - 测试连接', () => {
  it('点击测试按钮调用 /api/llms/{name}/test，成功时提示耗时与响应预览', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
      '/api/nodes/master/config': NODE_CONFIG_BODY,
      '/api/llms/deepseek-main/test': {
        success: true,
        data: { elapsed_ms: 812, model: 'deepseek-chat', platform: 'openai', response_preview: 'pong' },
      },
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true, showToast })
    await new Promise((r) => setTimeout(r, 20))
    const llmRow = wrapper.find('.llm-manage-section').findAll('.model-group-row').find((r) => r.text().includes('deepseek-main'))
    await llmRow.findAll('button').find((b) => b.text() === '测试').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const testCalls = fetchWithAuth.mock.calls.filter(([url, options]) => String(url).includes('/api/llms/deepseek-main/test'))
    expect(testCalls).toHaveLength(1)
    expect(testCalls[0][1].method).toBe('POST')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('连接正常'), 'success')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('812ms'), 'success')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('pong'), 'success')
  })
  it('测试中按钮显示「测试中…」并禁用，完成后恢复', async () => {
    let resolveTest
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
      '/api/nodes/master/config': NODE_CONFIG_BODY,
    })
    const origImpl = fetchWithAuth.getMockImplementation()
    fetchWithAuth.mockImplementation((url, options) => {
      if (String(url).includes('/api/llms/deepseek-main/test')) {
        return new Promise((resolve) => { resolveTest = () => resolve({ ok: true, status: 200, json: async () => ({ success: true, data: { elapsed_ms: 5, response_preview: 'hi' } }) }) })
      }
      return origImpl(url, options)
    })
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true, showToast: vi.fn() })
    await new Promise((r) => setTimeout(r, 20))
    const llmRow = wrapper.find('.llm-manage-section').findAll('.model-group-row').find((r) => r.text().includes('deepseek-main'))
    const testBtn = llmRow.findAll('button').find((b) => b.text() === '测试')
    await testBtn.trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    // 请求挂起中：按钮文案变为「测试中…」
    const pendingBtn = wrapper.find('.llm-manage-section').findAll('button').find((b) => b.text() === '测试中…')
    expect(pendingBtn).toBeDefined()
    expect(pendingBtn.attributes('disabled')).toBeDefined()
    resolveTest()
    await new Promise((r) => setTimeout(r, 20))
    // 完成后恢复
    expect(wrapper.find('.llm-manage-section').findAll('button').find((b) => b.text() === '测试中…')).toBeUndefined()
    expect(wrapper.find('.llm-manage-section').findAll('button').find((b) => b.text() === '测试')).toBeDefined()
  })
  it('后端返回失败时提示错误信息', async () => {
    const fetchWithAuth = makeRoutedFetchMock({
      '/api/wallpaper': { success: true, url: null, wallpapers: [] },
      '/api/model-groups': MODEL_GROUPS_BODY,
      '/api/nodes/master/config': NODE_CONFIG_BODY,
      '/api/llms/deepseek-main/test': {
        success: false,
        error: { code: 'TEST_FAILED', message: 'boom: connection refused' },
      },
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true, showToast })
    await new Promise((r) => setTimeout(r, 20))
    const llmRow = wrapper.find('.llm-manage-section').findAll('.model-group-row').find((r) => r.text().includes('deepseek-main'))
    await llmRow.findAll('button').find((b) => b.text() === '测试').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('连接测试失败'), 'error')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('boom'), 'error')
  })
})
describe('SettingsModal 模型组管理 - 新增/编辑/删除', () => {
  it('新增模型组：下拉引用已有模型，normal_llm 必填', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.findAll('.model-add-btn')[1].trigger('click')
    expect(wrapper.find('.config-editor-title').text()).toBe('新增模型组')
    const selects = wrapper.findAll('.config-editor-select')
    // 填名称但未选 normal_llm 时保存被拦
    const nameInput = wrapper.findAll('.config-editor-field input')[0]
    await nameInput.setValue('new-group')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    expect(showToast).toHaveBeenCalledWith('请选择常规模型 normal_llm', 'error')
    // 选择引用后保存
    await selects[0].setValue('deepseek-main')
    await selects[1].setValue('deepseek-main')
    await selects[2].setValue('nemotron-main') // smart_llm
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const payload = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[0][1].body)
    expect(payload.config_data.llm_groups['']).toBeUndefined()
    const newNames = Object.keys(payload.config_data.llm_groups)
    expect(newNames.length).toBe(3)
    expect(newNames).toContain('new-group')
    expect(payload.config_data.llm_groups['new-group']).toEqual({
      normal_llm: 'deepseek-main', cheap_llm: 'deepseek-main', smart_llm: 'nemotron-main',
    })
    // 未配置的可选字段不写入
    expect(payload.config_data.llm_groups[newNames.find((n) => !['ds', 'nvidia'].includes(n))].eval_llm).toBeUndefined()
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('热生效'), 'success')
  })
  it('新增模型组未填名称时提示且不提交', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.findAll('.model-add-btn')[1].trigger('click')
    const selects = wrapper.findAll('.config-editor-select')
    await selects[0].setValue('deepseek-main')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    expect(showToast).toHaveBeenCalledWith('请填写名称', 'error')
    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
  })
  it('编辑模型组：回填引用并保留 ENV 等未在表单中的字段', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const groupRow = wrapper.find('.group-manage-section').findAll('.model-group-row').find((r) => r.text().includes('nvidia'))
    await groupRow.findAll('button').find((b) => b.text() === '编辑').trigger('click')
    expect(wrapper.find('.config-editor-title').text()).toBe('编辑模型组')
    const selects = wrapper.findAll('.config-editor-select')
    expect(selects[0].element.value).toBe('nemotron-main')
    expect(selects[1].element.value).toBe('') // cheap 未配置
    await selects[1].setValue('nemotron-main') // 补配 cheap
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const payload = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[0][1].body)
    expect(payload.config_data.llm_groups.nvidia.cheap_llm).toBe('nemotron-main')
    // ds 的 ENV 不受影响
    expect(payload.config_data.llm_groups.ds.ENV).toEqual({ K: 'V' })
  })
  it('删除当前生效模型组被阻止', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const groupRow = wrapper.find('.group-manage-section').findAll('.model-group-row').find((r) => r.text().includes('ds'))
    const delBtn = groupRow.findAll('button').find((b) => b.text() === '删除')
    expect(delBtn.attributes('title')).toContain('当前生效')
    await delBtn.trigger('click')
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('当前生效'), 'error')
    expect(confirmSpy).not.toHaveBeenCalled()
    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
    confirmSpy.mockRestore()
  })
  it('删除非当前模型组：确认后整节提交且条目移除', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const showToast = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    const groupRow = wrapper.find('.group-manage-section').findAll('.model-group-row').find((r) => r.text().includes('nvidia'))
    await groupRow.findAll('button').find((b) => b.text() === '删除').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    const payload = JSON.parse(callsOfMethod(fetchWithAuth, 'POST')[0][1].body)
    expect(payload.config_data.llm_groups.nvidia).toBeUndefined()
    expect(payload.config_data.llm_groups.ds).toBeDefined()
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('已删除'), 'success')
    confirmSpy.mockRestore()
  })
  it('保存失败（schema 校验不通过）时提示详情且编辑器不关闭', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    fetchWithAuth.mockImplementation((url, options) => {
      if (String(url).includes('/api/nodes/master/config') && options?.method === 'POST') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            success: false,
            error: { code: 'CONFIG_SCHEMA_VALIDATION_FAILED', message: '配置不符合 Schema 规范，未写入', details: [{ path: 'llms.a', message: 'bad' }] },
          }),
        })
      }
      if (String(url).includes('/api/nodes/master/config')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => NODE_CONFIG_BODY })
      }
      if (String(url).includes('/api/model-groups')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => MODEL_GROUPS_BODY })
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ success: true, url: null, wallpapers: [] }) })
    })
    const showToast = vi.fn()
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.findAll('.model-add-btn')[0].trigger('click')
    const inputs = wrapper.findAll('.config-editor-field input')
    await inputs[0].setValue('bad-llm')
    await inputs[1].setValue('openai')
    await inputs[2].setValue('m')
    await wrapper.find('.config-editor-save-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('bad'), 'error')
    expect(wrapper.find('.config-editor-overlay').exists()).toBe(true)
  })
  it('热重载失败时提示需重启网关', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    fetchWithAuth.mockImplementation((url, options) => {
      if (String(url).includes('/api/nodes/master/config') && options?.method === 'POST') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ success: true, data: { config_reloaded: false, reload_error: '配置加载失败' } }),
        })
      }
      if (String(url).includes('/api/nodes/master/config')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => NODE_CONFIG_BODY })
      }
      if (String(url).includes('/api/model-groups')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => MODEL_GROUPS_BODY })
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ success: true, url: null, wallpapers: [] }) })
    })
    const showToast = vi.fn()
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = mountModal({ fetchWithAuth, showToast, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    // spare-llm 未被引用，可走删除流程触发保存
    const llmRow = wrapper.find('.llm-manage-section').findAll('.model-group-row').find((r) => r.text().includes('spare-llm'))
    await llmRow.findAll('button').find((b) => b.text() === '删除').trigger('click')
    await new Promise((r) => setTimeout(r, 20))
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('热重载失败'), 'error')
    confirmSpy.mockRestore()
  })
  it('取消编辑器不产生提交', async () => {
    const fetchWithAuth = makeAdminFetchMock()
    const wrapper = mountModal({ fetchWithAuth, hasPermission: () => true })
    await new Promise((r) => setTimeout(r, 20))
    await wrapper.findAll('.model-add-btn')[0].trigger('click')
    await wrapper.find('.config-editor-actions .ghost-btn').trigger('click')
    expect(wrapper.find('.config-editor-overlay').exists()).toBe(false)
    expect(callsOfMethod(fetchWithAuth, 'POST')).toHaveLength(0)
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
