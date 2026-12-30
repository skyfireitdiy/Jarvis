<template>
  <!-- 设置弹窗 -->
  <div class="modal-overlay" v-if="visible">
    <div class="modal settings-modal">
      <div class="modal-header">
        <h2>设置</h2>
        <button class="close-btn" @click="close">×</button>
      </div>
      <div class="settings-body">
        <nav class="settings-nav" role="tablist" aria-label="设置分类">
          <button
            v-for="tab in settingsTabs"
            :key="tab.id"
            type="button"
            class="settings-tab"
            :class="{ active: activeTab === tab.id }"
            role="tab"
            :aria-selected="activeTab === tab.id"
            @click="activeTab = tab.id"
          >
            <span class="settings-tab-icon" aria-hidden="true">{{ tab.icon }}</span>
            <span class="settings-tab-label">{{ tab.label }}</span>
          </button>
        </nav>
        <div class="settings-content">
      <!-- 通用 -->
      <div v-show="activeTab === 'general'" class="settings-panel" role="tabpanel" :aria-hidden="activeTab !== 'general'">
        <div class="form-group">
          <div class="toggle-wrapper">
            <label class="toggle-switch">
              <input type="checkbox" v-model="localAutoLoginEnabled" @change="handleAutoLoginChange" class="toggle-input" />
              <span class="toggle-slider"></span>
            </label>
            <div class="toggle-info">
              <span class="toggle-label-text">免登录（记住Token）</span>
              <span class="form-help">启用后，登录成功时将Token保存在浏览器本地，下次打开时自动尝试连接。</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <div class="toggle-wrapper">
            <label class="toggle-switch">
              <input type="checkbox" v-model="localNotifyOnExit" @change="handleNotifyOnExitChange" class="toggle-input" />
              <span class="toggle-slider"></span>
            </label>
            <div class="toggle-info">
              <span class="toggle-label-text">Agent 退出时弹出通知</span>
              <span class="form-help">启用后，Agent 结束运行时弹出系统通知提醒（不影响提示音）。</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <div class="toggle-wrapper">
            <label class="toggle-switch">
              <input type="checkbox" v-model="localNotifyOnInput" @change="handleNotifyOnInputChange" class="toggle-input" />
              <span class="toggle-slider"></span>
            </label>
            <div class="toggle-info">
              <span class="toggle-label-text">需要输入时弹出通知</span>
              <span class="form-help">启用后，Agent 等待输入时弹出系统通知提醒（不影响提示音）。</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <div class="toggle-wrapper">
            <label class="toggle-switch">
              <input type="checkbox" v-model="localCollapseMessagesByDefault" @change="handleCollapseMessagesByDefaultChange" class="toggle-input" />
              <span class="toggle-slider"></span>
            </label>
            <div class="toggle-info">
              <span class="toggle-label-text">消息默认折叠</span>
              <span class="form-help">开启后，会话中的每条消息只显示一行摘要，点击可展开；关闭后消息默认全部展开（仅本机浏览器生效）。</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <div class="toggle-wrapper">
            <label class="toggle-switch">
              <input type="checkbox" v-model="localHideWorkingDir" @change="handleHideWorkingDirChange" class="toggle-input" />
              <span class="toggle-slider"></span>
            </label>
            <div class="toggle-info">
              <span class="toggle-label-text">隐藏工作目录</span>
              <span class="form-help">启用后，界面上的 Agent 工作目录将显示为占位符，适合录屏或截图时使用（仅本机浏览器生效）。</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <div class="history-info">
            <div class="history-stat">
              <span class="history-stat-label">历史消息数量:</span>
              <span class="history-stat-value">{{ historyStorage.getTotalCount() }}</span>
            </div>
            <div class="history-stat">
              <span class="history-stat-label">存储空间:</span>
              <span class="history-stat-value">{{ historyStorage.getStorageInfo().totalSizeFormatted }}</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <button class="danger-btn" @click="confirmClearHistory" :disabled="historyStorage.getTotalCount() === 0">
            清除历史记录
          </button>
        </div>
      </div>

      <!-- 外观 -->
      <div v-show="activeTab === 'appearance'" class="settings-panel" role="tabpanel" :aria-hidden="activeTab !== 'appearance'">
        <div class="form-group">
          <label>工作区壁纸</label>
          <div class="form-help" style="margin-bottom:10px">上传图片作为工作区背景（支持 png / jpeg / webp / gif，单张不超过 8MB，最多 {{ WALLPAPER_MAX_COUNT }} 张）。壁纸保存在网关，所有终端共享同一套。</div>
          <div class="wallpaper-row">
            <div class="wallpaper-preview" :class="{ empty: !wallpaperPreviewUrl }">
              <img v-if="wallpaperPreviewUrl" :src="wallpaperPreviewUrl" alt="壁纸预览" />
              <span v-else>未设置壁纸</span>
            </div>
            <div class="wallpaper-actions">
              <button class="ghost-btn" @click="triggerWallpaperPick" :disabled="wallpaperUploading || !canUploadMore">
                {{ wallpaperUploading ? '上传中…' : '添加图片' }}
              </button>
              <button class="ghost-btn" @click="fetchGatewayWallpaper" :disabled="wallpaperUploading || wallpaperLoading">
                {{ wallpaperLoading ? '读取中…' : '使用网关壁纸' }}
              </button>
              <button class="danger-btn" @click="removeWallpaper" :disabled="wallpaperUploading || !wallpaperUrl">
                移除壁纸
              </button>
              <input
                ref="wallpaperInputRef"
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                multiple
                class="wallpaper-file-input"
                @change="handleWallpaperFileChange"
              />
            </div>
          </div>
          <!-- 网关壁纸库：所有终端共享，点击缩略图切换当前壁纸 -->
          <div v-if="gatewayWallpapers.length" class="wallpaper-gallery">
            <div
              v-for="item in gatewayWallpapers"
              :key="item.url"
              class="wallpaper-thumb"
              :class="{ active: item.url === wallpaperUrl }"
              :title="item.url === wallpaperUrl ? '当前壁纸' : '点击使用这张壁纸'"
              @click="useGatewayWallpaper(item.url)"
            >
              <img :src="buildWallpaperAbsoluteUrl(item.url)" :alt="item.name || '壁纸'" />
              <button
                class="wallpaper-thumb-remove"
                title="从网关删除这张壁纸"
                :disabled="wallpaperUploading"
                @click.stop="deleteGatewayWallpaper(item.url)"
              >×</button>
            </div>
          </div>
          <!-- 网关壁纸状态：本机未启用但网关已有壁纸时，提示可一键启用 -->
          <div v-if="gatewayWallpapers.length && !wallpaperUrl" class="wallpaper-hint">
            网关已保存 {{ gatewayWallpapers.length }} 张壁纸，本机尚未启用。点击缩略图或「使用网关壁纸」即可启用。
          </div>
          <div v-else-if="wallpaperUrl && gatewayWallpapers.length && !gatewayWallpapers.some((item) => item.url === wallpaperUrl)" class="wallpaper-hint">
            本机壁纸与网关当前壁纸不一致（网关壁纸可能已被其他终端更新）。
          </div>
          <div v-else-if="wallpaperChecked && !gatewayWallpapers.length" class="wallpaper-hint">
            网关尚未保存任何壁纸。
          </div>
        </div>

        <div class="form-group">
          <label>界面透明度</label>
          <div class="form-help" style="margin-bottom:10px">调整工作区各面板与控件的背景透明度，数值越低越透明（壁纸透出越明显），100 为完全不透明。</div>
          <div class="opacity-row">
            <input
              type="range"
              min="20"
              max="100"
              step="1"
              class="opacity-slider"
              :value="localUiOpacity"
              @input="onUiOpacityInput($event.target.value)"
              @change="onUiOpacityCommit"
            />
            <span class="opacity-value">{{ localUiOpacity }}%</span>
          </div>
        </div>

        <div class="form-group">
          <label>会话消息字号</label>
          <div class="form-help" style="margin-bottom:10px">调整会话消息正文的字体大小（像素），不同用户可依习惯设置，默认 11px。</div>
          <div class="opacity-row">
            <input
              type="range"
              min="9"
              max="20"
              step="1"
              class="opacity-slider"
              :value="localMessageFontSize"
              @input="onMessageFontSizeInput($event.target.value)"
              @change="onMessageFontSizeCommit"
            />
            <span class="opacity-value">{{ localMessageFontSize }}px</span>
          </div>
        </div>

        <div class="form-group">
          <label>主题色</label>
          <div class="form-help" style="margin-bottom:10px">选择一个基础色，界面强调色、边框、光晕等会自动推导出一整套配色。</div>
          <div class="theme-color-row">
            <button
              v-for="preset in themeColorPresets"
              :key="preset.value"
              type="button"
              class="theme-color-swatch"
              :class="{ active: preset.value === localThemeColor }"
              :style="{ background: preset.value }"
              :title="preset.name || preset.value"
              @click="selectThemeColor(preset.value)"
            ></button>
            <label class="theme-color-custom" title="自定义颜色">
              <input
                type="color"
                :value="localThemeColor"
                @input="selectThemeColor($event.target.value)"
              />
              <span>自定义</span>
            </label>
            <button
              type="button"
              class="ghost-btn theme-color-reset"
              @click="selectThemeColor(defaultThemeColor)"
            >恢复默认</button>
          </div>
        </div>
      </div>

      <!-- 模型 -->
      <div v-show="activeTab === 'models'" class="settings-panel" role="tabpanel" :aria-hidden="activeTab !== 'models'">
        <div class="form-group">
          <label>模型组</label>
          <div class="form-help" style="margin-bottom:10px">网关当前使用的模型组。切换后立即热生效（无需重启网关），新对话即使用新模型组；已在运行的 Agent 不受影响。{{ canSwitchModelGroup ? '' : '切换需要 admin:config 权限。' }}</div>
          <div v-if="modelGroupsLoading" class="form-help">加载中…</div>
          <template v-else>
            <div v-if="!modelGroups.length" class="form-help">未配置任何模型组（请检查 ~/.jarvis/config.yaml 的 llm_groups）。</div>
            <div v-else class="model-group-list">
              <div
                v-for="group in modelGroups"
                :key="group.name"
                class="model-group-row"
                :class="{ active: group.name === currentLlmGroup }"
              >
                <div class="model-group-info">
                  <span class="model-group-name">{{ group.name }}</span>
                  <span class="model-group-models" :title="modelGroupModelsText(group)">{{ modelGroupModelsText(group) }}</span>
                </div>
                <span v-if="group.name === currentLlmGroup" class="model-group-current">当前</span>
                <button
                  v-else-if="canSwitchModelGroup"
                  class="ghost-btn model-group-switch-btn"
                  :disabled="switchingGroup"
                  @click="switchModelGroup(group.name)"
                >切换</button>
              </div>
            </div>
          </template>
        </div>

        <!-- 模型定义管理（llms 增删改查，需 admin:config 权限） -->
        <div class="form-group llm-manage-section">
          <label>模型定义</label>
          <div class="form-help" style="margin-bottom:10px">llms 中可复用的模型配置（供下方模型组引用）。平台可选 openai / claude / jev 或自定义平台名。{{ canSwitchModelGroup ? '' : '编辑需要 admin:config 权限。' }}</div>
          <template v-if="canSwitchModelGroup">
            <div v-if="llmsLoading" class="form-help">加载中…</div>
            <div v-else-if="!Object.keys(llmsConfig).length" class="form-help">未定义任何模型（请检查 ~/.jarvis/config.yaml 的 llms）。</div>
            <div v-else class="model-group-list">
              <div v-for="(llm, name) in llmsConfig" :key="name" class="model-group-row">
                <div class="model-group-info">
                  <span class="model-group-name">{{ name }}</span>
                  <span class="model-group-models" :title="llmSummaryText(llm)">{{ llmSummaryText(llm) }}</span>
                </div>
                <button
                  class="ghost-btn model-group-switch-btn"
                  :disabled="configSaving || llmTesting === name"
                  @click="testLlmConnection(name)"
                >{{ llmTesting === name ? '测试中…' : '测试' }}</button>
                <button class="ghost-btn model-group-switch-btn" :disabled="configSaving" @click="startEditLlm(name)">编辑</button>
                <button
                  class="ghost-btn model-group-switch-btn model-delete-btn"
                  :disabled="configSaving"
                  :title="llmDeleteBlockReason(name) || ''"
                  @click="deleteLlm(name)"
                >删除</button>
              </div>
            </div>
            <button class="ghost-btn model-add-btn" :disabled="configSaving" @click="startAddLlm">+ 新增模型</button>
          </template>
          <div v-else class="form-help">无 admin:config 权限，模型定义只读。</div>
        </div>

        <!-- 模型组管理（llm_groups 增删改查，需 admin:config 权限） -->
        <div class="form-group group-manage-section">
          <label>模型组管理</label>
          <div class="form-help" style="margin-bottom:10px">模型组通过名称引用上方「模型定义」中的模型。删除模型组前请确认它不是网关当前生效的组。{{ canSwitchModelGroup ? '' : '编辑需要 admin:config 权限。' }}</div>
          <template v-if="canSwitchModelGroup">
            <div v-if="llmGroupsLoading" class="form-help">加载中…</div>
            <div v-else-if="!Object.keys(llmGroupsConfig).length" class="form-help">未配置任何模型组（请检查 ~/.jarvis/config.yaml 的 llm_groups）。</div>
            <div v-else class="model-group-list">
              <div
                v-for="(group, name) in llmGroupsConfig"
                :key="name"
                class="model-group-row"
                :class="{ active: name === currentLlmGroup }"
              >
                <div class="model-group-info">
                  <span class="model-group-name">{{ name }}<span v-if="name === currentLlmGroup" class="model-group-current" style="margin-left:8px">当前</span></span>
                  <span class="model-group-models" :title="llmGroupSummaryText(group)">{{ llmGroupSummaryText(group) }}</span>
                </div>
                <button class="ghost-btn model-group-switch-btn" :disabled="configSaving" @click="startEditLlmGroup(name)">编辑</button>
                <button
                  class="ghost-btn model-group-switch-btn model-delete-btn"
                  :disabled="configSaving"
                  :title="llmGroupDeleteBlockReason(name) || ''"
                  @click="deleteLlmGroup(name)"
                >删除</button>
              </div>
            </div>
            <button class="ghost-btn model-add-btn" :disabled="configSaving" @click="startAddLlmGroup">+ 新增模型组</button>
          </template>
          <div v-else class="form-help">无 admin:config 权限，模型组只读。</div>
        </div>

        <!-- 模型/模型组编辑表单（行内展开，保存时整节提交 llms/llm_groups） -->
        <div v-if="configEditor.visible" class="config-editor-overlay" @click.self="cancelConfigEditor">
          <div class="config-editor-modal">
            <div class="config-editor-title">{{ configEditorTitle }}</div>
            <template v-if="configEditor.type === 'llm'">
              <div class="config-editor-field">
                <label>名称</label>
                <input v-model="configEditor.name" type="text" placeholder="如 deepseek-main" :disabled="configEditor.isEdit" />
              </div>
              <div v-if="!configEditor.isEdit && llmsConfig[configEditor.name]" class="form-help" style="color:#e08080">该名称已存在，请换一个。</div>
              <div class="config-editor-field">
                <label>平台</label>
                <input v-model="configEditor.data.platform" type="text" list="model-platform-options" placeholder="openai" />
                <datalist id="model-platform-options">
                  <option v-for="p in knownPlatformOptions" :key="p" :value="p" />
                </datalist>
              </div>
              <div class="config-editor-field">
                <label>模型名</label>
                <input v-model="configEditor.data.model" type="text" placeholder="如 deepseek-chat" />
              </div>
              <div class="config-editor-field">
                <label>最大输入 token 数（可选）</label>
                <input
                  :value="configEditor.data.max_input_token_count"
                  type="number"
                  min="1"
                  placeholder="200000"
                  @input="onMaxTokensInput($event.target.value)"
                />
              </div>
              <div class="config-editor-field">
                <label>重试策略类型（可选）</label>
                <select v-model="configEditor.data.retry_policy.type" class="config-editor-select">
                  <option value="">不配置（使用默认重试行为）</option>
                  <option value="exponential">exponential（指数退避）</option>
                  <option value="fixed">fixed（固定间隔）</option>
                </select>
              </div>
              <template v-if="configEditor.data.retry_policy.type === 'exponential'">
                <div class="config-editor-field">
                  <label>基础延迟（秒）</label>
                  <input :value="configEditor.data.retry_policy.base_delay" type="number" min="0" step="0.1" placeholder="1.0" @input="onRetryNumberInput('base_delay', $event.target.value)" />
                </div>
                <div class="config-editor-field">
                  <label>最大重试次数</label>
                  <input :value="configEditor.data.retry_policy.max_retries" type="number" min="0" placeholder="7" @input="onRetryNumberInput('max_retries', $event.target.value)" />
                </div>
              </template>
              <template v-else-if="configEditor.data.retry_policy.type === 'fixed'">
                <div class="config-editor-field">
                  <label>固定延迟（秒）</label>
                  <input :value="configEditor.data.retry_policy.delay" type="number" min="0" step="0.1" placeholder="5.0" @input="onRetryNumberInput('delay', $event.target.value)" />
                </div>
                <div class="config-editor-field">
                  <label>最大重试次数</label>
                  <input :value="configEditor.data.retry_policy.max_retries" type="number" min="0" placeholder="7" @input="onRetryNumberInput('max_retries', $event.target.value)" />
                </div>
              </template>
            </template>
            <template v-else>
              <div class="config-editor-field">
                <label>名称</label>
                <input v-model="configEditor.name" type="text" placeholder="如 ds" :disabled="configEditor.isEdit" />
              </div>
              <div v-if="!configEditor.isEdit && llmGroupsConfig[configEditor.name]" class="form-help" style="color:#e08080">该名称已存在，请换一个。</div>
              <div class="config-editor-field">
                <label>常规模型 normal_llm（必需）</label>
                <select v-model="configEditor.data.normal_llm" class="config-editor-select">
                  <option value="" disabled>请选择模型</option>
                  <option v-for="n in llmNames" :key="n" :value="n">{{ n }}</option>
                </select>
              </div>
              <div class="config-editor-field">
                <label>廉价模型 cheap_llm（可选）</label>
                <select v-model="configEditor.data.cheap_llm" class="config-editor-select">
                  <option value="">不配置</option>
                  <option v-for="n in llmNames" :key="n" :value="n">{{ n }}</option>
                </select>
              </div>
              <div class="config-editor-field">
                <label>智能模型 smart_llm（可选）</label>
                <select v-model="configEditor.data.smart_llm" class="config-editor-select">
                  <option value="">不配置</option>
                  <option v-for="n in llmNames" :key="n" :value="n">{{ n }}</option>
                </select>
              </div>
              <div class="config-editor-field">
                <label>评估模型 eval_llm（可选）</label>
                <select v-model="configEditor.data.eval_llm" class="config-editor-select">
                  <option value="">不配置</option>
                  <option v-for="n in llmNames" :key="n" :value="n">{{ n }}</option>
                </select>
              </div>
              <div class="config-editor-field">
                <label>备用模型组 fallback_group（可选）</label>
                <select v-model="configEditor.data.fallback_group" class="config-editor-select">
                  <option value="">不配置</option>
                  <option v-for="g in llmGroupNames" :key="g" :value="g">{{ g }}</option>
                </select>
              </div>
            </template>
            <div class="config-editor-actions">
              <button class="ghost-btn" :disabled="configSaving" @click="cancelConfigEditor">取消</button>
              <button class="ghost-btn config-editor-save-btn" :disabled="configSaving" @click="saveConfigEditor">{{ configSaving ? '保存中…' : '保存' }}</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 连接 -->
      <div v-show="activeTab === 'connection'" class="settings-panel" role="tabpanel" :aria-hidden="activeTab !== 'connection'">
        <div class="form-group">
          <label>终端名称</label>
          <div class="form-help" style="margin-bottom:10px">用于在网关侧区分不同终端（如「家里的台式机」「办公笔记本」）。留空则使用默认名称；修改后会自动同步给浏览器扩展与本机 daemon，Agent 即可按名称定位到这台机器。</div>
          <input
            class="node-name-input"
            :value="localTerminalName"
            placeholder="例如：办公笔记本"
            @input="onTerminalNameInput($event.target.value)"
            @keydown.enter="$event.target.blur()"
          />
        </div>

        <div class="form-group">
          <label>本机后台服务端口</label>
          <div class="form-help" style="margin-bottom:10px">本机 jarvis-daemon 的监听端口（默认 17800）。若默认端口被占用、daemon 改用了其它端口，请在此填写新端口号，浏览器将据此连接本机后台服务（地址恒为本机 127.0.0.1）。留空或填默认端口即恢复默认。</div>
          <input
            class="node-name-input"
            :value="localDaemonPort"
            placeholder="17800"
            inputmode="numeric"
            @input="onDaemonPortInput($event.target.value)"
            @change="onDaemonPortCommit"
            @keydown.enter="$event.target.blur()"
            @blur="onDaemonPortCommit"
          />
        </div>

        <div class="form-group">
          <label>节点显示名</label>
          <div class="form-help" style="margin-bottom:10px">为节点自定义显示名称（仅本机浏览器生效，留空则显示原始节点 ID）。</div>
          <div v-if="nodeList.length === 0" class="form-help">暂无可用节点。</div>
          <div v-for="node in nodeList" :key="node.value" class="node-name-row">
            <span class="node-name-origin" :title="node.value">{{ node.value }}</span>
            <input
              class="node-name-input"
              :value="localNodeDisplayNames[node.value] || ''"
              :placeholder="'自定义显示名'"
              @input="onNodeNameInput(node.value, $event.target.value)"
              @keydown.enter="$event.target.blur()"
            />
          </div>
        </div>

        <div class="form-group">
          <div class="toggle-wrapper">
            <label class="toggle-switch">
              <input type="checkbox" v-model="localAutoInstallBrowserExt" @change="handleAutoInstallBrowserExtChange" class="toggle-input" />
              <span class="toggle-slider"></span>
            </label>
            <div class="toggle-info">
              <span class="toggle-label-text">自动安装/更新浏览器扩展</span>
              <span class="form-help">默认关闭。开启后，本机 daemon 会在网关上的扩展版本变化时自动下载并覆盖本地扩展目录；不会重启浏览器，需在 chrome://extensions 点击「刷新」使新版本生效。</span>
            </div>
          </div>
        </div>

        <div class="form-group">
          <label>连接管理</label>
          <div class="connection-management-section">
            <button class="danger-btn" @click="disconnectAll" :disabled="!socket">
              断开连接
            </button>
            <span class="form-help">断开所有 WebSocket 连接并刷新页面</span>
          </div>
        </div>
      </div>

      <!-- 账户 -->
      <div v-show="activeTab === 'account'" class="settings-panel" role="tabpanel" :aria-hidden="activeTab !== 'account'">
        <div class="form-group">
          <label>当前用户</label>
          <div style="font-size:14px">{{ currentUserInfo?.username || '-' }}<span v-if="currentUserInfo?.display_name" style="color:var(--text-secondary,#8ba3b8);margin-left:8px">({{ currentUserInfo.display_name }})</span></div>
        </div>

        <div class="form-group">
          <label>修改密码</label>
          <div class="form-row"><label>旧密码</label><input v-model="changePasswordForm.old_password" type="password" placeholder="输入旧密码" /></div>
          <div class="form-row"><label>新密码</label><input v-model="changePasswordForm.new_password" type="password" placeholder="输入新密码" /></div>
          <div class="form-row"><label>确认密码</label><input v-model="changePasswordForm.confirm_password" type="password" placeholder="再次输入新密码" /></div>
          <button class="ghost-btn" @click="changePassword" :disabled="loading">修改密码</button>
        </div>
      </div>
        </div>
      </div>
      <div class="modal-actions">
        <button class="ghost-btn" @click="close">关闭</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'

const props = defineProps({
  visible: {
    type: Boolean,
    default: false
  },
  historyStorage: {
    type: Object,
    required: true
  },
  socket: {
    type: Object,
    default: null
  },
  autoLoginEnabled: {
    type: Boolean,
    default: false
  },
  notifyOnExit: {
    type: Boolean,
    default: false
  },
  notifyOnInput: {
    type: Boolean,
    default: false
  },
  auth: { type: Object, default: () => ({}) },
  fetchWithAuth: { type: Function, default: null },
  // 权限判断函数（来自 useAgents.hasPermission），用于控制模型组切换按钮显隐
  hasPermission: { type: Function, default: null },
  // 取当前有效 token（会从 localStorage 回填到内存），用于跨终端发现网关壁纸
  getToken: { type: Function, default: null },
  gatewayUrl: { type: String, default: '127.0.0.1:8000' },
  getHttpProtocol: { type: Function, default: () => 'http' },
  showToast: { type: Function, default: () => {} },
  nodeOptions: { type: Array, default: () => [] },
  nodeDisplayNames: { type: Object, default: () => ({}) },
  hideWorkingDir: { type: Boolean, default: false },
  autoInstallBrowserExt: { type: Boolean, default: false },
  // 会话消息默认折叠（仅显示一行摘要），关闭时默认展开
  collapseMessagesByDefault: { type: Boolean, default: true },
  terminalName: { type: String, default: '' },
  daemonPort: { type: String, default: '' },
  // 工作区壁纸 URL（网关 /uploads/wallpaper/... 相对路径，空串表示未设置）
  wallpaperUrl: { type: String, default: '' },
  // 界面透明度（20~100，100 表示完全不透明）
  uiOpacity: { type: Number, default: 100 },
  // 会话消息正文字号（px）
  messageFontSize: { type: Number, default: 11 },
  // 主题色（十六进制，如 #20c8ff），用于推导整套强调色变量
  themeColor: { type: String, default: '#20c8ff' },
  // 预设主题色列表
  themeColorPresets: { type: Array, default: () => [] },
  // 默认主题色（用于「恢复默认」）
  defaultThemeColor: { type: String, default: '#20c8ff' }
})

const emit = defineEmits([
  'update:visible',
  'confirmClearHistory',
  'disconnectAll',
  'update:autoLoginEnabled',
  'saveAutoLoginSetting',
  'update:notifyOnExit',
  'update:notifyOnInput',
  'saveNotifySettings',
  'saveNodeDisplayNames',
  'update:hideWorkingDir',
  'saveHideWorkingDirSetting',
  'update:autoInstallBrowserExt',
  'saveAutoInstallBrowserExtSetting',
  'update:collapseMessagesByDefault',
  'saveCollapseMessagesByDefaultSetting',
  'update:terminalName',
  'saveTerminalNameSetting',
  'update:daemonPort',
  'saveDaemonPortSetting',
  'saveWallpaperSetting',
  'update:uiOpacity',
  'saveUiOpacitySetting',
  'saveThemeColorSetting',
  'update:messageFontSize',
  'saveMessageFontSizeSetting'
])

// ===== Tab 导航 =====
// 设置分类：通用（本机行为）/ 外观 / 模型 / 连接（本机与网关、扩展）/ 账户
const settingsTabs = [
  { id: 'general', label: '通用', icon: '⚙' },
  { id: 'appearance', label: '外观', icon: '🎨' },
  { id: 'models', label: '模型', icon: '🧠' },
  { id: 'connection', label: '连接', icon: '🔌' },
  { id: 'account', label: '账户', icon: '👤' },
]
const activeTab = ref('general')

// 本地状态
const localAutoLoginEnabled = ref(props.autoLoginEnabled)
const localNotifyOnExit = ref(props.notifyOnExit)
const localNotifyOnInput = ref(props.notifyOnInput)
const localHideWorkingDir = ref(props.hideWorkingDir)
const localAutoInstallBrowserExt = ref(props.autoInstallBrowserExt)
const localCollapseMessagesByDefault = ref(props.collapseMessagesByDefault)
const localTerminalName = ref(props.terminalName)
const localDaemonPort = ref(props.daemonPort)
// 壁纸：预览用绝对 URL（相对路径需拼网关地址），上传中标记
const wallpaperInputRef = ref(null)
const wallpaperUploading = ref(false)
const wallpaperPreviewUrl = ref(buildWallpaperAbsoluteUrl(props.wallpaperUrl))
// 网关侧壁纸库（与「本机是否启用」无关）：用于跨终端发现已上传的壁纸
const gatewayWallpapers = ref([])
// 网关当前生效壁纸 URL（列表第一张 / 最近上传的那张）
const gatewayWallpaperUrl = computed(() => gatewayWallpapers.value[0]?.url || '')
const wallpaperLoading = ref(false)
const wallpaperChecked = ref(false)
// 壁纸库上限，与网关 /api/wallpaper/upload 保持一致
const WALLPAPER_MAX_COUNT = 20
const canUploadMore = computed(() => gatewayWallpapers.value.length < WALLPAPER_MAX_COUNT)
// 界面透明度（20~100）
const localUiOpacity = ref(normalizeOpacity(props.uiOpacity))
// 会话消息正文字号（px）
const localMessageFontSize = ref(normalizeMessageFontSize(props.messageFontSize))
// 主题色（本地副本，选择后立即向上同步并持久化）
const localThemeColor = ref(normalizeThemeColor(props.themeColor))
const changePasswordForm = ref({ old_password: '', new_password: '', confirm_password: '' })
const loading = ref(false)
// 节点显示名本地副本（编辑中，input 时即时更新并向上同步）
const localNodeDisplayNames = ref({ ...(props.nodeDisplayNames || {}) })

// ===== 模型组 =====
// 模型组列表（GET /api/model-groups：免 admin，每次请求网关重读磁盘，天然反映最新配置）
const modelGroups = ref([])
const modelGroupsLoading = ref(false)
// 网关当前生效模型组（接口返回的 default_llm_group）
const currentLlmGroup = ref('')
// 是否可切换模型组（需 admin:config 权限，走 POST /api/nodes/master/config）
const canSwitchModelGroup = computed(() => {
  try {
    return typeof props.hasPermission === 'function' && props.hasPermission('admin:config')
  } catch (e) {
    return false
  }
})
const switchingGroup = ref(false)

// 各组模型映射展示文本（smart/normal/cheap 去重后拼接）
function modelGroupModelsText(group) {
  const parts = [group?.smart_model, group?.normal_model, group?.cheap_model]
    .map((m) => String(m || '').trim())
    .filter((m) => m && m !== '-')
  return [...new Set(parts)].join(' / ') || '-'
}

// 查询模型组列表与当前生效组
async function fetchModelGroupsForSettings() {
  if (modelGroupsLoading.value) return
  modelGroupsLoading.value = true
  try {
    // fetchWithAuth 在内存 token 为空时直接返回模拟 401，先回填 token
    try {
      if (typeof props.getToken === 'function') props.getToken()
    } catch (e) {
      // 忽略：token 回填失败时按未登录处理
    }
    const response = await props.fetchWithAuth(buildApiUrl('/api/model-groups'))
    const result = await response.json()
    if (!response.ok || !result?.success) {
      // 未登录或接口异常时静默忽略（不打扰用户）
      return
    }
    modelGroups.value = Array.isArray(result.data) ? result.data : []
    currentLlmGroup.value = String(result.default_llm_group || '')
  } catch (error) {
    console.warn('[MODEL GROUP] Failed to fetch model groups:', error)
  } finally {
    modelGroupsLoading.value = false
  }
}

// 切换模型组：仅提交 llm_group 单节（保留配置文件其余内容），后端保存后热重载
async function switchModelGroup(groupName) {
  const target = String(groupName || '').trim()
  if (!target || switchingGroup.value) return
  if (target === currentLlmGroup.value) return
  switchingGroup.value = true
  try {
    const response = await props.fetchWithAuth(buildApiUrl('/api/nodes/master/config'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        config_sections: ['llm_group'],
        config_data: { llm_group: target },
      }),
    })
    const result = await response.json()
    if (!response.ok || !result?.success) {
      const message = result?.error?.message || result?.error?.detail?.message || `切换失败（HTTP ${response.status}）`
      props.showToast(message, 'error')
      return
    }
    const data = result.data || {}
    currentLlmGroup.value = target
    if (data.config_reloaded === false) {
      // 配置已落盘但热重载失败：提示需重启网关
      const detail = data.reload_error ? `：${data.reload_error}` : ''
      props.showToast(`模型组已保存但热重载失败${detail}，请重启网关后生效`, 'error')
    } else {
      props.showToast(`已切换到模型组「${target}」（热生效）`, 'success')
    }
  } catch (error) {
    console.warn('[MODEL GROUP] Switch failed:', error)
    props.showToast('切换模型组失败，请检查网络或权限', 'error')
  } finally {
    switchingGroup.value = false
  }
}

// ===== 模型定义（llms）与模型组（llm_groups）管理 =====
// 读写走 GET/POST /api/nodes/master/config（需 admin:config 权限）。
// POST 是「整节替换」语义：必须先 GET 全量、内存改写、再提交完整节，
// 绝不能只提交单个条目，否则会覆盖同节其余配置。
const llmsConfig = ref({})
const llmGroupsConfig = ref({})
const llmsLoading = ref(false)
const llmGroupsLoading = ref(false)
// 正在测试连接的模型名（null 表示无进行中的测试）
const llmTesting = ref(null)
// 配置是否已成功加载：未加载成功时禁止任何写操作（防止用空对象覆盖整节）
const llmConfigLoaded = ref(false)
const configSaving = ref(false)
// 平台提示项（内置平台；平台是动态注册的，仍允许输入任意自定义平台名）
const knownPlatformOptions = ['openai', 'claude', 'jev']
// 编辑器状态：type='llm'|'group'，isEdit 区分新增/编辑，data 为表单副本，original 为编辑前的完整条目（保留未知字段）
const configEditor = ref({ visible: false, type: 'llm', name: '', isEdit: false, data: {}, original: null })
const configEditorTitle = computed(() => {
  if (configEditor.value.type === 'llm') return configEditor.value.isEdit ? '编辑模型' : '新增模型'
  return configEditor.value.isEdit ? '编辑模型组' : '新增模型组'
})
// 可选模型/模型组名称（模型组编辑表单的下拉选项）
const llmNames = computed(() => Object.keys(llmsConfig.value))
const llmGroupNames = computed(() => Object.keys(llmGroupsConfig.value))

// 模型定义摘要文本（平台 + 模型名 + 重试策略标记）
function llmSummaryText(llm) {
  const parts = []
  if (llm?.platform) parts.push(String(llm.platform))
  if (llm?.model) parts.push(String(llm.model))
  if (llm?.retry_policy?.type) parts.push(`重试:${llm.retry_policy.type}`)
  return parts.join(' · ') || '-'
}

// 模型组摘要文本（引用的模型名去重拼接）
function llmGroupSummaryText(group) {
  const parts = [group?.smart_llm, group?.normal_llm, group?.cheap_llm, group?.eval_llm]
    .map((m) => String(m || '').trim())
    .filter((m) => m)
  return [...new Set(parts)].join(' / ') || '-'
}

// 查询完整配置中的 llms / llm_groups 两节（需 admin:config，无权限时不请求）
async function fetchLlmConfig() {
  if (!canSwitchModelGroup.value) return
  if (llmsLoading.value || llmGroupsLoading.value) return
  llmsLoading.value = true
  llmGroupsLoading.value = true
  try {
    // fetchWithAuth 在内存 token 为空时直接返回模拟 401，先回填 token
    try {
      if (typeof props.getToken === 'function') props.getToken()
    } catch (e) {
      // 忽略：token 回填失败时按未登录处理
    }
    const response = await props.fetchWithAuth(buildApiUrl('/api/nodes/master/config'))
    const result = await response.json()
    if (!response.ok || !result?.success) {
      // 无权限或接口异常时静默忽略（界面由权限分支兜底展示只读提示）
      return
    }
    const config = result?.data?.config || {}
    llmsConfig.value = config.llms && typeof config.llms === 'object' ? config.llms : {}
    llmGroupsConfig.value = config.llm_groups && typeof config.llm_groups === 'object' ? config.llm_groups : {}
    llmConfigLoaded.value = true
  } catch (error) {
    console.warn('[MODEL CONFIG] Failed to fetch llm config:', error)
  } finally {
    llmsLoading.value = false
    llmGroupsLoading.value = false
  }
}

// 测试模型连接：调用后端真实连通性测试端点（需 admin:config 权限）
async function testLlmConnection(name) {
  if (llmTesting.value) return
  llmTesting.value = name
  try {
    // fetchWithAuth 在内存 token 为空时直接返回模拟 401，先回填 token
    try {
      if (typeof props.getToken === 'function') props.getToken()
    } catch (e) {
      // 忽略：token 回填失败时按未登录处理
    }
    const response = await props.fetchWithAuth(buildApiUrl(`/api/llms/${encodeURIComponent(name)}/test`), {
      method: 'POST',
    })
    const result = await response.json()
    if (!response.ok || !result?.success) {
      const message = result?.error?.message || result?.error?.detail?.message || `测试失败（HTTP ${response.status}）`
      props.showToast(`模型「${name}」连接测试失败：${message}`, 'error')
      return
    }
    const data = result.data || {}
    const preview = String(data.response_preview || '').trim()
    const previewText = preview ? `，响应：${preview.slice(0, 60)}` : ''
    props.showToast(`模型「${name}」连接正常（${data.elapsed_ms ?? '?'}ms${previewText}）`, 'success')
  } catch (error) {
    console.warn('[LLM TEST] Test connection failed:', error)
    props.showToast(`模型「${name}」连接测试失败，请检查网络或权限`, 'error')
  } finally {
    llmTesting.value = null
  }
}
// 删除模型前的引用检查：被任何模型组引用时不允许删除（防悬空引用）
function llmDeleteBlockReason(name) {
  const referencing = Object.keys(llmGroupsConfig.value).filter((g) => {
    const group = llmGroupsConfig.value[g] || {}
    return [group.normal_llm, group.cheap_llm, group.smart_llm, group.eval_llm]
      .some((ref) => String(ref || '').trim() === name)
  })
  if (referencing.length) return `被模型组引用：${referencing.join('、')}`
  return ''
}

// 删除模型组前的检查：不允许删除当前生效组
function llmGroupDeleteBlockReason(name) {
  if (name === currentLlmGroup.value) return '当前生效的模型组，不可删除'
  return ''
}

// 提交 llms + llm_groups 两节的完整内容（整节替换，先确认配置已加载）
async function submitLlmConfigSections(actionLabel) {
  if (!llmConfigLoaded.value) {
    props.showToast('配置尚未加载完成，请稍后重试', 'error')
    return false
  }
  configSaving.value = true
  try {
    const response = await props.fetchWithAuth(buildApiUrl('/api/nodes/master/config'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        config_sections: ['llms', 'llm_groups'],
        config_data: {
          llms: JSON.parse(JSON.stringify(llmsConfig.value)),
          llm_groups: JSON.parse(JSON.stringify(llmGroupsConfig.value)),
        },
      }),
    })
    const result = await response.json()
    if (!response.ok || !result?.success) {
      const details = Array.isArray(result?.error?.details) && result.error.details.length
        ? `：${result.error.details.map((d) => d?.message || '').filter(Boolean).join('; ')}`
        : ''
      const message = (result?.error?.message || result?.error?.detail?.message || `${actionLabel}失败（HTTP ${response.status}）`) + details
      props.showToast(message, 'error')
      return false
    }
    const data = result.data || {}
    if (data.config_reloaded === false) {
      // 配置已落盘但热重载失败：提示需重启网关
      const detail = data.reload_error ? `：${data.reload_error}` : ''
      props.showToast(`${actionLabel}已保存但热重载失败${detail}，请重启网关后生效`, 'error')
    } else {
      props.showToast(`${actionLabel}（热生效）`, 'success')
    }
    // 保存后重新拉取：网关每次请求重读磁盘，能反映最新配置（含其他终端的并发修改）
    fetchLlmConfig()
    fetchModelGroupsForSettings()
    return true
  } catch (error) {
    console.warn('[MODEL CONFIG] Save failed:', error)
    props.showToast(`${actionLabel}失败，请检查网络或权限`, 'error')
    return false
  } finally {
    configSaving.value = false
  }
}

// 构造模型编辑表单副本（retry_policy 拍平便于表单绑定：exponential 用 base_delay，fixed 用 delay）
function makeLlmEditorData(source) {
  const src = source || {}
  const rp = src.retry_policy && typeof src.retry_policy === 'object' ? src.retry_policy : {}
  const type = rp.type === 'exponential' || rp.type === 'fixed' ? rp.type : ''
  return {
    platform: String(src.platform || ''),
    model: String(src.model || ''),
    max_input_token_count: src.max_input_token_count == null ? '' : String(src.max_input_token_count),
    retry_policy: {
      type,
      base_delay: rp.base_delay == null ? '' : String(rp.base_delay),
      delay: rp.delay == null ? '' : String(rp.delay),
      max_retries: rp.max_retries == null ? '' : String(rp.max_retries),
    },
  }
}

// 构造模型组编辑表单副本（空引用统一为 ''，对应「不配置」选项）
function makeGroupEditorData(source) {
  const src = source || {}
  return {
    normal_llm: String(src.normal_llm || ''),
    cheap_llm: String(src.cheap_llm || ''),
    smart_llm: String(src.smart_llm || ''),
    eval_llm: String(src.eval_llm || ''),
    fallback_group: String(src.fallback_group || ''),
  }
}

function startAddLlm() {
  if (configSaving.value) return
  configEditor.value = { visible: true, type: 'llm', name: '', isEdit: false, data: makeLlmEditorData(null), original: null }
}
function startEditLlm(name) {
  if (configSaving.value) return
  const entry = llmsConfig.value[name]
  if (!entry) return
  configEditor.value = { visible: true, type: 'llm', name, isEdit: true, data: makeLlmEditorData(entry), original: JSON.parse(JSON.stringify(entry)) }
}
function startAddLlmGroup() {
  if (configSaving.value) return
  configEditor.value = { visible: true, type: 'group', name: '', isEdit: false, data: makeGroupEditorData(null), original: null }
}
function startEditLlmGroup(name) {
  if (configSaving.value) return
  const entry = llmGroupsConfig.value[name]
  if (!entry) return
  configEditor.value = { visible: true, type: 'group', name, isEdit: true, data: makeGroupEditorData(entry), original: JSON.parse(JSON.stringify(entry)) }
}
function cancelConfigEditor() {
  if (configSaving.value) return
  configEditor.value = { visible: false, type: 'llm', name: '', isEdit: false, data: {}, original: null }
}

// 数字输入：空串回填 null（写回时删除该字段），非法输入忽略
function onMaxTokensInput(value) {
  const trimmed = String(value || '').trim()
  configEditor.value.data.max_input_token_count = trimmed === '' ? null : trimmed
}
function onRetryNumberInput(field, value) {
  const trimmed = String(value || '').trim()
  configEditor.value.data.retry_policy[field] = trimmed === '' ? null : trimmed
}

// 由表单副本构造要写回的模型条目（保留编辑前条目中的未知字段如 llm_config/ENV）
function buildLlmEntryFromEditor() {
  const form = configEditor.value.data
  const entry = { ...(configEditor.value.original || {}) }
  entry.platform = String(form.platform || '').trim()
  entry.model = String(form.model || '').trim()
  const tokens = Number(form.max_input_token_count)
  if (form.max_input_token_count != null && String(form.max_input_token_count).trim() !== '' && Number.isFinite(tokens) && tokens > 0) {
    entry.max_input_token_count = tokens
  } else {
    delete entry.max_input_token_count
  }
  if (form.retry_policy.type === 'exponential' || form.retry_policy.type === 'fixed') {
    const policy = { type: form.retry_policy.type }
    // 字段名随类型：exponential 用 base_delay（指数退避基数），fixed 用 delay（固定间隔）
    const delayField = form.retry_policy.type === 'fixed' ? 'delay' : 'base_delay'
    const delayRaw = form.retry_policy[delayField]
    if (delayRaw != null && String(delayRaw).trim() !== '') {
      const delay = Number(delayRaw)
      if (Number.isFinite(delay) && delay >= 0) policy[delayField] = delay
    }
    if (form.retry_policy.max_retries != null && String(form.retry_policy.max_retries).trim() !== '') {
      const retries = Number(form.retry_policy.max_retries)
      if (Number.isFinite(retries) && retries >= 0) policy.max_retries = retries
    }
    entry.retry_policy = policy
  } else {
    delete entry.retry_policy
  }
  return entry
}

// 由表单副本构造要写回的模型组条目（空引用字段删除，保留未知字段如 ENV）
function buildGroupEntryFromEditor() {
  const form = configEditor.value.data
  const entry = { ...(configEditor.value.original || {}) }
  const fields = ['normal_llm', 'cheap_llm', 'smart_llm', 'eval_llm', 'fallback_group']
  for (const field of fields) {
    const value = String(form[field] || '').trim()
    if (value) {
      entry[field] = value
    } else {
      delete entry[field]
    }
  }
  return entry
}

// 保存编辑器：校验 → 内存改写对应节 → 整节提交
async function saveConfigEditor() {
  if (configSaving.value) return
  const editor = configEditor.value
  const name = String(editor.name || '').trim()
  if (!name) {
    props.showToast('请填写名称', 'error')
    return
  }
  if (!editor.isEdit && editor.type === 'llm' && llmsConfig.value[name]) {
    props.showToast(`模型「${name}」已存在`, 'error')
    return
  }
  if (!editor.isEdit && editor.type === 'group' && llmGroupsConfig.value[name]) {
    props.showToast(`模型组「${name}」已存在`, 'error')
    return
  }
  if (editor.type === 'llm') {
    if (!String(editor.data.platform || '').trim() || !String(editor.data.model || '').trim()) {
      props.showToast('请填写平台与模型名', 'error')
      return
    }
    llmsConfig.value = { ...llmsConfig.value, [name]: buildLlmEntryFromEditor() }
  } else {
    if (!String(editor.data.normal_llm || '').trim()) {
      props.showToast('请选择常规模型 normal_llm', 'error')
      return
    }
    llmGroupsConfig.value = { ...llmGroupsConfig.value, [name]: buildGroupEntryFromEditor() }
  }
  const label = editor.type === 'llm' ? (editor.isEdit ? '模型已更新' : '模型已新增') : (editor.isEdit ? '模型组已更新' : '模型组已新增')
  const ok = await submitLlmConfigSections(label)
  if (ok) {
    configEditor.value = { visible: false, type: 'llm', name: '', isEdit: false, data: {}, original: null }
  }
}

// 删除模型：被模型组引用时阻止；确认后内存删除并整节提交
async function deleteLlm(name) {
  if (configSaving.value) return
  const blockReason = llmDeleteBlockReason(name)
  if (blockReason) {
    props.showToast(`无法删除模型「${name}」：${blockReason}`, 'error')
    return
  }
  if (!window.confirm(`确定删除模型「${name}」吗？`)) return
  const next = { ...llmsConfig.value }
  delete next[name]
  llmsConfig.value = next
  const ok = await submitLlmConfigSections(`模型「${name}」已删除`)
  if (!ok) {
    // 保存失败时回滚本地状态（以网关磁盘为准重新拉取）
    fetchLlmConfig()
  }
}

// 删除模型组：当前生效组阻止；确认后内存删除并整节提交
async function deleteLlmGroup(name) {
  if (configSaving.value) return
  const blockReason = llmGroupDeleteBlockReason(name)
  if (blockReason) {
    props.showToast(`无法删除模型组「${name}」：${blockReason}`, 'error')
    return
  }
  if (!window.confirm(`确定删除模型组「${name}」吗？`)) return
  const next = { ...llmGroupsConfig.value }
  delete next[name]
  llmGroupsConfig.value = next
  const ok = await submitLlmConfigSections(`模型组「${name}」已删除`)
  if (!ok) {
    fetchLlmConfig()
  }
}

// 节点列表（去重，value 为原始 node_id）
const nodeList = computed(() => {
  const seen = new Set()
  const list = []
  for (const opt of props.nodeOptions || []) {
    const value = String(opt?.node_id || opt?.value || '').trim()
    if (!value || seen.has(value)) continue
    seen.add(value)
    list.push({ value })
  }
  return list
})

// 计算属性
const currentUserInfo = computed(() => props.auth?.userInfo || null)
const currentUserId = computed(() => props.auth?.userInfo?.user_id || '')

// 辅助函数
function getGatewayAddress() {
  const raw = (props.gatewayUrl || '127.0.0.1:8000').trim()
  // 完整 URL（如 wss://jvs-ai.cn）需用 URL 解析，避免 split(':') 误判
  if (raw.includes('://')) {
    try {
      const url = new URL(raw)
      const isTls = url.protocol === 'https:' || url.protocol === 'wss:'
      return {
        host: url.hostname || '127.0.0.1',
        port: url.port || (isTls ? '443' : '80'),
      }
    } catch (e) {
      return { host: '127.0.0.1', port: '8000' }
    }
  }
  const parts = raw.split(':')
  return { host: parts[0] || '127.0.0.1', port: parts[1] || '8000' }
}

function buildApiUrl(path) {
  const { host, port } = getGatewayAddress()
  const proto = props.getHttpProtocol ? props.getHttpProtocol() : 'http'
  return `${proto}://${host}:${port}${path}`
}

// 壁纸 URL 归一化：后端返回 /uploads/wallpaper/xxx 相对路径，需拼网关地址才能作为 img src
function buildWallpaperAbsoluteUrl(url) {
  const raw = String(url || '').trim()
  if (!raw) return ''
  if (/^(https?:|data:|blob:)/i.test(raw)) return raw
  return buildApiUrl(raw.startsWith('/') ? raw : `/${raw}`)
}

// 透明度归一化到 20~100 的整数
function normalizeOpacity(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 100
  return Math.min(100, Math.max(20, Math.round(num)))
}

// 会话消息正文字号归一化到 9~20 的整数
function normalizeMessageFontSize(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 11
  return Math.min(20, Math.max(9, Math.round(num)))
}

// 主题色归一化为 #rrggbb（非法输入回退到默认色）
function normalizeThemeColor(value) {
  const raw = String(value || '').trim()
  if (/^#[0-9a-fA-F]{6}$/.test(raw)) return raw.toLowerCase()
  if (/^#[0-9a-fA-F]{3}$/.test(raw)) {
    return '#' + raw.slice(1).split('').map((c) => c + c).join('').toLowerCase()
  }
  return normalizeThemeColor(props.defaultThemeColor)
}

// 壁纸单文件上限，与网关 /api/wallpaper/upload 保持一致
const WALLPAPER_MAX_BYTES = 8 * 1024 * 1024

// 把网关返回的壁纸列表归一化为 [{url, name}]，过滤掉非法项
function normalizeWallpaperList(list) {
  if (!Array.isArray(list)) return []
  const seen = new Set()
  const result = []
  for (const item of list) {
    const url = String((typeof item === 'string' ? item : item?.url) || '').trim()
    if (!url || seen.has(url)) continue
    seen.add(url)
    result.push({ url, name: String(item?.name || '') })
  }
  return result
}

function triggerWallpaperPick() {
  wallpaperInputRef.value?.click()
}

// 查询网关当前保存的壁纸（跨终端共享）：新电脑/新浏览器打开设置时，
// 即使本机 localStorage 里没有壁纸记录，也能看到网关已有壁纸并一键启用。
async function fetchGatewayWallpaper() {
  if (wallpaperLoading.value) return
  wallpaperLoading.value = true
  try {
    // fetchWithAuth 在内存 token 为空时直接返回模拟 401（不会真发请求）。
    // 新电脑/新浏览器刚打开页面时 token 可能只在 localStorage 里，这里先回填。
    try {
      if (typeof props.getToken === 'function') props.getToken()
    } catch (e) {
      // 忽略：token 回填失败时按未登录处理
    }
    const response = await props.fetchWithAuth(buildApiUrl('/api/wallpaper'))
    const result = await response.json()
    if (!response.ok || !result?.success) {
      // 未登录（401）或权限不足时不打扰用户，静默忽略
      return
    }
    // 兼容两种返回：{wallpapers:[...]}（壁纸库）与 {url}（旧版单张）
    gatewayWallpapers.value = normalizeWallpaperList(
      Array.isArray(result.wallpapers) ? result.wallpapers : result.url ? [result.url] : []
    )
    wallpaperChecked.value = true
    // 本机尚未启用壁纸但网关已有：直接启用，让用户「打开设置就看到壁纸」
    if (gatewayWallpaperUrl.value && !props.wallpaperUrl) {
      wallpaperPreviewUrl.value = buildWallpaperAbsoluteUrl(gatewayWallpaperUrl.value)
      emit('saveWallpaperSetting', gatewayWallpaperUrl.value)
    }
  } catch (error) {
    console.warn('[WALLPAPER] Failed to fetch gateway wallpaper:', error)
  } finally {
    wallpaperLoading.value = false
  }
}

// 读取文件为 base64（去掉 dataURL 前缀，网关兼容两种格式但这里保持精简）
function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result || '')
      const commaIndex = result.indexOf(',')
      resolve(commaIndex >= 0 ? result.slice(commaIndex + 1) : result)
    }
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'))
    reader.readAsDataURL(file)
  })
}

// 选择图片后上传到网关（支持一次多选），最后一张上传成功的壁纸自动启用
async function handleWallpaperFileChange(event) {
  const input = event.target
  const files = Array.from(input?.files || [])
  // 允许重复选择同一文件（否则 change 不再触发）
  if (input) input.value = ''
  if (!files.length) return
  const validFiles = []
  for (const file of files) {
    if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) {
      props.showToast(`「${file.name}」不是支持的图片格式（png / jpeg / webp / gif）`, 'error')
      continue
    }
    if (file.size > WALLPAPER_MAX_BYTES) {
      props.showToast(`「${file.name}」超过 8MB`, 'error')
      continue
    }
    validFiles.push(file)
  }
  if (!validFiles.length) return
  const remaining = WALLPAPER_MAX_COUNT - gatewayWallpapers.value.length
  if (remaining <= 0) {
    props.showToast(`壁纸库最多 ${WALLPAPER_MAX_COUNT} 张，请先删除部分壁纸`, 'error')
    return
  }
  if (validFiles.length > remaining) {
    props.showToast(`壁纸库最多 ${WALLPAPER_MAX_COUNT} 张，本次只上传前 ${remaining} 张`, 'error')
    validFiles.length = remaining
  }
  wallpaperUploading.value = true
  let lastUrl = ''
  let uploaded = 0
  try {
    for (const file of validFiles) {
      const data = await readFileAsBase64(file)
      const response = await props.fetchWithAuth(buildApiUrl('/api/wallpaper/upload'), {
        method: 'POST',
        body: JSON.stringify({ data, filename: file.name })
      })
      const result = await response.json()
      if (!response.ok || !result?.success) {
        const message = result?.error?.message || `上传失败（HTTP ${response.status}）`
        props.showToast(`「${file.name}」${message}`, 'error')
        continue
      }
      uploaded += 1
      lastUrl = String(result.url || '')
    }
    if (uploaded > 0) {
      // 上传后刷新壁纸库列表（网关按最近上传排序）
      await fetchGatewayWallpaper()
      if (lastUrl) {
        wallpaperPreviewUrl.value = buildWallpaperAbsoluteUrl(lastUrl)
        emit('saveWallpaperSetting', lastUrl)
      }
      props.showToast(uploaded > 1 ? `已上传 ${uploaded} 张壁纸` : '壁纸已更新', 'success')
    }
  } catch (error) {
    console.warn('[WALLPAPER] Upload failed:', error)
    props.showToast('壁纸上传失败，请检查网络或权限', 'error')
  } finally {
    wallpaperUploading.value = false
  }
}

// 点击缩略图：把该壁纸设为当前壁纸（只改本机 localStorage，不动网关）
function useGatewayWallpaper(url) {
  const target = String(url || '').trim()
  if (!target) return
  wallpaperPreviewUrl.value = buildWallpaperAbsoluteUrl(target)
  emit('saveWallpaperSetting', target)
}

// 从网关删除指定壁纸；若删的是当前壁纸，自动切到剩余第一张（无剩余则清空）
async function deleteGatewayWallpaper(url) {
  const target = String(url || '').trim()
  if (!target || wallpaperUploading.value) return
  wallpaperUploading.value = true
  try {
    const response = await props.fetchWithAuth(
      buildApiUrl(`/api/wallpaper?url=${encodeURIComponent(target)}`),
      { method: 'DELETE' }
    )
    const result = await response.json()
    if (!response.ok || !result?.success) {
      const message = result?.error?.message || `删除失败（HTTP ${response.status}）`
      props.showToast(message, 'error')
      return
    }
    const wasActive = target === props.wallpaperUrl
    await fetchGatewayWallpaper()
    if (wasActive) {
      const nextUrl = gatewayWallpaperUrl.value || ''
      wallpaperPreviewUrl.value = buildWallpaperAbsoluteUrl(nextUrl)
      emit('saveWallpaperSetting', nextUrl)
    }
    props.showToast('壁纸已删除', 'success')
  } catch (error) {
    console.warn('[WALLPAPER] Delete one failed:', error)
    props.showToast('删除壁纸失败，请检查网络或权限', 'error')
  } finally {
    wallpaperUploading.value = false
  }
}

// 移除壁纸：删除网关文件并清空本地设置
async function removeWallpaper() {
  wallpaperUploading.value = true
  try {
    const response = await props.fetchWithAuth(buildApiUrl('/api/wallpaper'), { method: 'DELETE' })
    const result = await response.json()
    if (!response.ok || !result?.success) {
      const message = result?.error?.message || `删除失败（HTTP ${response.status}）`
      props.showToast(message, 'error')
      return
    }
    wallpaperPreviewUrl.value = ''
    gatewayWallpapers.value = []
    wallpaperChecked.value = true
    emit('saveWallpaperSetting', '')
    props.showToast('壁纸已移除', 'success')
  } catch (error) {
    console.warn('[WALLPAPER] Remove failed:', error)
    props.showToast('移除壁纸失败，请检查网络或权限', 'error')
  } finally {
    wallpaperUploading.value = false
  }
}

// 透明度滑块：拖动时实时预览（不落盘），松手后持久化
function onUiOpacityInput(value) {
  localUiOpacity.value = normalizeOpacity(value)
  emit('update:uiOpacity', localUiOpacity.value)
}

function onUiOpacityCommit() {
  emit('saveUiOpacitySetting', localUiOpacity.value)
}

// 消息字号滑块：拖动时实时预览（不落盘），松手后持久化
function onMessageFontSizeInput(value) {
  localMessageFontSize.value = normalizeMessageFontSize(value)
  emit('update:messageFontSize', localMessageFontSize.value)
}

function onMessageFontSizeCommit() {
  emit('saveMessageFontSizeSetting', localMessageFontSize.value)
}

// 主题色选择：立即生效并持久化（父组件负责推导整套强调色变量）
function selectThemeColor(value) {
  localThemeColor.value = normalizeThemeColor(value)
  emit('saveThemeColorSetting', localThemeColor.value)
}

// 监听props变化
watch(() => props.autoLoginEnabled, (newVal) => {
  localAutoLoginEnabled.value = newVal
})

watch(() => props.notifyOnExit, (newVal) => {
  localNotifyOnExit.value = newVal
})

watch(() => props.notifyOnInput, (newVal) => {
  localNotifyOnInput.value = newVal
})

watch(() => props.nodeDisplayNames, (newVal) => {
  localNodeDisplayNames.value = { ...(newVal || {}) }
}, { deep: true })

watch(() => props.hideWorkingDir, (newVal) => {
  localHideWorkingDir.value = newVal
})
watch(() => props.autoInstallBrowserExt, (newVal) => {
  localAutoInstallBrowserExt.value = newVal
})
watch(() => props.collapseMessagesByDefault, (newVal) => {
  localCollapseMessagesByDefault.value = newVal
})

watch(() => props.terminalName, (newVal) => {
  localTerminalName.value = newVal
})

watch(() => props.daemonPort, (newVal) => {
  localDaemonPort.value = newVal
})
watch(() => props.wallpaperUrl, (newVal) => {
  // 外部（其他终端）更新壁纸时同步预览
  if (wallpaperUploading.value) return
  wallpaperPreviewUrl.value = buildWallpaperAbsoluteUrl(newVal)
})
watch(() => props.uiOpacity, (newVal) => {
  // 上传/拖动过程中避免被父组件回写覆盖
  if (wallpaperUploading.value) return
  localUiOpacity.value = normalizeOpacity(newVal)
})
watch(() => props.messageFontSize, (newVal) => {
  localMessageFontSize.value = normalizeMessageFontSize(newVal)
})
watch(() => props.themeColor, (newVal) => {
  localThemeColor.value = normalizeThemeColor(newVal)
})
// 设置弹窗打开时查询网关壁纸：换电脑/换浏览器后本机 localStorage 没有记录，
// 但网关已保存壁纸，需要让用户看到并启用（否则会以为壁纸丢了）。
watch(() => props.visible, (visible) => {
  if (visible) {
    // 每次打开都回到第一个 tab，避免上次停留位置造成困惑
    activeTab.value = 'general'
    fetchGatewayWallpaper()
    // 同时刷新模型组列表（网关每次请求重读磁盘，能反映其他终端的修改）
    fetchModelGroupsForSettings()
    // 有 admin:config 权限时同时加载 llms/llm_groups 完整配置（供模型/模型组管理区块）
    fetchLlmConfig()
  }
}, { immediate: true })

// 本机后台服务端口输入：更新本地副本并向上同步（父组件负责持久化到 localStorage）。
// 输入过程中不即时持久化，避免用户逐字符输入时反复写入半成品端口；失焦/回车时提交。
function onDaemonPortInput(value) {
  localDaemonPort.value = String(value || '').trim()
  emit('update:daemonPort', localDaemonPort.value)
}
function onDaemonPortCommit() {
  emit('saveDaemonPortSetting', localDaemonPort.value)
}

// 终端名称输入：更新本地副本并向上同步（父组件负责持久化与同步到扩展/daemon）
function onTerminalNameInput(value) {
  const trimmed = String(value || '').trim()
  localTerminalName.value = trimmed
  emit('update:terminalName', trimmed)
  emit('saveTerminalNameSetting', trimmed)
}

// 隐藏工作目录开关变更
function handleHideWorkingDirChange() {
  emit('update:hideWorkingDir', localHideWorkingDir.value)
  emit('saveHideWorkingDirSetting', localHideWorkingDir.value)
}
// 自动安装/更新浏览器扩展开关变更（父组件负责持久化到 localStorage 并推送给本机 daemon）
function handleAutoInstallBrowserExtChange() {
  emit('update:autoInstallBrowserExt', localAutoInstallBrowserExt.value)
  emit('saveAutoInstallBrowserExtSetting', localAutoInstallBrowserExt.value)
}
// 消息默认折叠开关变更（父组件负责持久化到 localStorage）
function handleCollapseMessagesByDefaultChange() {
  emit('update:collapseMessagesByDefault', localCollapseMessagesByDefault.value)
  emit('saveCollapseMessagesByDefaultSetting', localCollapseMessagesByDefault.value)
}

// 节点显示名输入：更新本地副本并向上同步（父组件负责持久化）
function onNodeNameInput(nodeId, value) {
  const next = { ...localNodeDisplayNames.value }
  const trimmed = String(value || '').trim()
  if (trimmed) next[nodeId] = trimmed
  else delete next[nodeId]
  localNodeDisplayNames.value = next
  emit('saveNodeDisplayNames', next)
}

// 关闭弹窗
function close() {
  emit('update:visible', false)
}

// 处理免登录设置变更
function handleAutoLoginChange() {
  emit('update:autoLoginEnabled', localAutoLoginEnabled.value)
  emit('saveAutoLoginSetting')
}

// 处理 Agent 退出通知开关变更
function handleNotifyOnExitChange() {
  emit('update:notifyOnExit', localNotifyOnExit.value)
  emit('saveNotifySettings')
}

// 处理需要输入通知开关变更
function handleNotifyOnInputChange() {
  emit('update:notifyOnInput', localNotifyOnInput.value)
  emit('saveNotifySettings')
}



// 确认清除历史
function confirmClearHistory() {
  emit('confirmClearHistory')
}



// 断开所有连接
function disconnectAll() {
  emit('disconnectAll')
}



// 修改密码
async function changePassword() {
  const form = changePasswordForm.value
  if (!form.old_password || !form.new_password) { props.showToast('旧密码和新密码不能为空', 'error'); return }
  if (form.new_password !== form.confirm_password) { props.showToast('两次输入的新密码不一致', 'error'); return }
  loading.value = true
  try {
    const resp = await props.fetchWithAuth(buildApiUrl(`/api/users/${currentUserId.value}/change-password`), {
      method: 'POST', body: JSON.stringify({ old_password: form.old_password, new_password: form.new_password })
    })
    const result = await resp.json()
    if (result.success) { props.showToast('密码修改成功', 'success'); changePasswordForm.value = { old_password: '', new_password: '', confirm_password: '' } }
    else props.showToast(result.error?.message || '修改失败', 'error')
  } catch (e) { props.showToast('修改失败: ' + e.message, 'error') }
  finally { loading.value = false }
}




</script>

<style scoped>

/* 模态框遮罩层 */
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: var(--color-overlay);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 3000;
  padding: 20px;
}

/* 模态框基础样式 */
.modal-overlay .modal {
  background: var(--color-bg-modal);
  border: 1px solid var(--color-border-subtle);
  border-radius: 14px;
  padding: 20px 22px;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55), 0 0 0 1px color-mix(in srgb, var(--color-accent) 6%, transparent),
    inset 0 1px 0 rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
}

/* ========== Form Group 样式（从 App.vue 全局样式迁移） ========== */
.form-group {
  margin-bottom: 10px;
  padding: 10px 12px;
  background: var(--color-bg-secondary);
  border: none;
  border-radius: var(--tile-radius-sm);
  box-shadow: 0 2px 8px var(--color-shadow);
}

.form-group.inline {
  display: flex;
  gap: 12px;
}

.form-group.inline .form-item {
  flex: 1;
}

.form-group label {
  display: block;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-secondary);
  letter-spacing: 0.01em;
}

.form-group input {
  width: 100%;
  padding: 11px 14px;
  background: var(--color-bg-primary);
  border: 0.5px solid var(--color-border);
  border-radius: var(--tile-radius);
  color: var(--color-text-primary);
  font-size: 14px;
}

.form-group input:focus {
  outline: none;
  border-color: var(--color-accent);
  background: var(--color-bg-primary);
}

.form-group select {
  width: 100%;
  padding: 11px 14px;
  background: var(--color-bg-primary);
  border: 0.5px solid var(--color-border);
  border-radius: var(--tile-radius);
  color: var(--color-text-primary);
  font-size: 14px;
  cursor: pointer;
  appearance: none;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'%3E%3Cpath fill='%239ca3af' d='M6 8L1 3h10z'/%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: right 14px center;
  padding-right: 36px;
}

.form-group select:focus {
  outline: none;
  border-color: var(--color-accent);
  background-color: var(--color-bg-primary);
}

.form-group select option {
  background: var(--color-bg-secondary);
  color: var(--color-text-primary);
  padding: 8px;
}

/* ========== Toggle Switch 样式（从 App.vue 全局样式迁移） ========== */
.toggle-wrapper {
  display: flex !important;
  align-items: center !important;
  justify-content: flex-start;
  gap: 12px;
  padding: 8px 10px;
  background: transparent;
  backdrop-filter: none;
  -webkit-backdrop-filter: none;
  border: none;
  outline: none;
  border-radius: 0;
  box-shadow: none;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}

.toggle-wrapper:hover {

  border-color: var(--color-accent);
  outline-color: var(--color-accent-subtle);
}

.toggle-wrapper:active {
  transform: scale(0.98);
}

.toggle-switch {
  position: relative;
  display: block;
  width: 52px;
  height: 30px;
  flex-shrink: 0;
  cursor: pointer;
  margin: 0;
  padding: 0;
  line-height: 0;
}

.toggle-input {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
}

.toggle-slider {
  position: absolute;
  cursor: pointer;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-color: var(--color-bg-secondary);

  border: none;
  box-shadow: var(--tile-shadow);
  border-radius: var(--tile-radius-sm);
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  /* 外描边效果 */
  outline: none;
  outline-offset: -1px;
}

.toggle-slider:before {
  position: absolute;
  content: "";
  height: 24px;
  width: 24px;
  left: 3px;
  bottom: 3px;
  background-color: var(--color-text-secondary);

  border-radius: 50%;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  box-shadow: 0 2px 8px var(--color-shadow);
  border: none;
}

.toggle-input:checked + .toggle-slider {
  background: linear-gradient(135deg, var(--color-accent) 0%, var(--color-accent-secondary) 100%);
  border-color: var(--color-accent);
  box-shadow: var(--tile-shadow);
  outline-color: var(--color-accent-subtle);
}

.toggle-input:checked + .toggle-slider:before {
  transform: translateX(22px);
  background-color: var(--color-text-primary);
  box-shadow: 0 2px 8px var(--color-shadow);
  border-color: var(--color-accent-subtle);
}

/* Hover 状态 */
.toggle-switch:hover .toggle-slider {

}

.toggle-switch:hover .toggle-slider:before {
  background-color: var(--color-text-primary);
}

/* Active 状态 - 物理回弹反馈 */
.toggle-switch:active .toggle-slider {
  transform: scale(0.95);
}

.toggle-switch:active .toggle-slider:before {
  transform: translateX(22px) scale(0.95);
}

/* 禁用状态 */
.toggle-input:disabled + .toggle-slider {
  opacity: 0.5;
  cursor: not-allowed;
}

.toggle-info {
  flex: 1 !important;
  display: flex !important;
  flex-direction: column !important;
  justify-content: center !important;
  gap: 4px;
}

.toggle-label-text {
  display: block;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
  letter-spacing: -0.01em;
  line-height: 1.4;
  margin: 0;
  padding: 0;
}

.form-help {
  display: block;
  margin: 0;
  padding: 0;
  font-size: 12px;
  color: var(--color-text-secondary);
  line-height: 1.4;
}

/* ========== SettingsModal 特有样式 ========== */
.settings-modal {
  max-width: 720px;
  width: 720px;
  height: 86vh;
  max-height: 86vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 20px 22px 14px;
}

.settings-modal h2 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
  color: var(--color-text-primary);
  letter-spacing: -0.03em;
}

/* ========== 双栏布局：左 tab 导航 + 右内容区 ========== */
.settings-body {
  display: flex;
  gap: 14px;
  flex: 1;
  min-height: 0;
}
.settings-nav {
  flex: 0 0 132px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px;
  background: var(--color-bg-secondary);
  border-radius: var(--tile-radius-sm);
  box-shadow: 0 2px 8px var(--color-shadow);
  align-self: flex-start;
}
.settings-tab {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 12px;
  background: transparent;
  border: none;
  border-radius: var(--tile-radius-sm);
  color: var(--color-text-secondary);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  text-align: left;
  transition: background 0.15s ease, color 0.15s ease;
}
.settings-tab:hover {
  background: var(--color-bg-tertiary);
  color: var(--color-text-primary);
}
.settings-tab.active {
  background: color-mix(in srgb, var(--color-accent) 16%, transparent);
  color: var(--color-text-primary);
}
.settings-tab-icon {
  font-size: 15px;
  line-height: 1;
}
.settings-tab-label {
  letter-spacing: 0.01em;
}
.settings-content {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 2px 4px 2px 0;
}

.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
  padding: 8px 12px;
  border-left: 2px solid var(--color-accent);
  border-radius: 10px;
  background: linear-gradient(160deg, color-mix(in srgb, var(--color-accent) 10%, transparent) 0%, transparent 46%),
    var(--color-bg-tertiary);
}

.modal-header h2 {
  margin: 0;
  font-size: 21px;
  font-weight: 600;
  color: var(--color-text-primary);
  letter-spacing: -0.02em;
}

.close-btn {
  background: var(--color-bg-tertiary);
  border: 0.5px solid var(--color-border);
  border-radius: var(--tile-radius);
  font-size: 22px;
  color: var(--color-text-secondary);
  cursor: pointer;
  padding: 0;
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.close-btn:hover {
  background: var(--color-error-subtle);
  color: var(--color-error);
  transform: rotate(90deg);
}

.modal-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  margin-top: 16px;
}

.danger-btn {
  padding: 10px 20px;
  background: var(--color-error);
  border: 0.5px solid var(--color-border);
  border-radius: var(--tile-radius);
  color: var(--color-text-primary);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  width: 100%;
}

.danger-btn:hover:not(:disabled) {
  background: var(--color-error);
  transform: translateY(-1px);
}

.danger-btn:active:not(:disabled) {
  transform: translateY(0);
}

.danger-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.history-info {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  background: var(--color-bg-primary);
  border: none;
  border-radius: var(--tile-radius);
}

.history-stat {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.history-stat-label {
  font-size: 13px;
  color: var(--color-text-secondary);
  font-weight: 500;
}

.history-stat-value {
  font-size: 14px;
  color: var(--color-text-primary);
  font-weight: 600;
  font-family: 'Consolas', 'Microsoft YaHei', monospace;
}

.ghost-btn {
  padding: 10px 20px;
  background: var(--color-bg-tertiary);
  border: 0.5px solid var(--color-border);
  border-radius: var(--tile-radius);
  color: var(--color-text-primary);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
}

.ghost-btn:hover {
  background: var(--color-bg-tertiary);
  border-color: var(--color-border-subtle);
  transform: translateY(-1px);
}

.config-sync-section {
  margin-top: 16px;
  padding: 16px;
  background: transparent;
  border-radius: var(--tile-radius);
  border: none;
}

.config-sync-row {
  margin-bottom: 16px;
}

.config-sync-row:last-child {
  margin-bottom: 0;
}

.config-sync-label {
  display: block;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 500;
  color: var(--color-text-primary);
}

.config-sync-section .node-select {
  width: 100%;
  padding: 8px 12px;
  background: var(--color-bg-secondary);
  border: none;
  border-radius: var(--tile-radius);
  color: var(--color-text-primary);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s ease;
}

.config-sync-section .node-select:hover {
  border-color: var(--color-border-subtle);
}

.config-sync-section .node-select:focus {
  outline: none;
  border-color: var(--color-accent);
  box-shadow: var(--tile-shadow);
}

.checkbox-label {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--color-bg-secondary);
  border-radius: var(--tile-radius);
  cursor: pointer;
  transition: all 0.2s ease;
  font-size: 13px;
  color: var(--color-text-primary);
}

.checkbox-label:hover {
  background: var(--color-bg-secondary);
}

.checkbox-label input[type="checkbox"] {
  width: 16px;
  height: 16px;
  cursor: pointer;
  accent-color: var(--color-accent);
}

/* ========== 节点显示名映射样式 ========== */
.node-name-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}

.node-name-row:last-child {
  margin-bottom: 0;
}

.node-name-origin {
  flex: 0 0 40%;
  font-family: 'Consolas', 'Microsoft YaHei', monospace;
  font-size: 12px;
  color: var(--color-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-name-input {
  flex: 1;
  min-width: 0;
}

/* ========== 外观设置：壁纸与透明度 ========== */
.wallpaper-row {
  display: flex;
  gap: 14px;
  align-items: flex-start;
}

.wallpaper-preview {
  flex: 0 0 168px;
  width: 168px;
  height: 96px;
  border-radius: var(--tile-radius-xs, 8px);
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  border: 1px solid var(--color-border, color-mix(in srgb, var(--color-accent) 18%, transparent));
  color: var(--text-secondary, #8ba3b8);
  font-size: 12px;
}

.wallpaper-preview img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.wallpaper-actions {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.wallpaper-actions .ghost-btn,
.wallpaper-actions .danger-btn {
  width: auto;
  margin: 0;
  padding: 5px 12px;
  font-size: 12px;
  border-radius: var(--tile-radius-xs);
}

/* 原生 file input 隐藏，由「选择图片」按钮触发 */
.wallpaper-file-input {
  display: none;
}

/* ========== 模型组 ========== */
.model-group-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.model-group-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: var(--tile-radius-xs, 8px);
  background: var(--color-bg-primary);
  border: 1px solid var(--color-border, color-mix(in srgb, var(--color-accent) 12%, transparent));
}

.model-group-row.active {
  border-color: color-mix(in srgb, var(--color-accent) 55%, transparent);
  background: color-mix(in srgb, var(--color-accent) 8%, var(--color-bg-primary));
}

.model-group-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.model-group-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-text-primary);
}

.model-group-models {
  font-size: 11px;
  color: var(--text-secondary, #8ba3b8);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.model-group-current {
  flex: none;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--color-accent);
  border: 1px solid color-mix(in srgb, var(--color-accent) 45%, transparent);
}

.model-group-switch-btn {
  flex: none;
  width: auto;
  margin: 0;
  padding: 4px 12px;
  font-size: 12px;
  border-radius: var(--tile-radius-xs);
}
/* 模型/模型组管理：新增按钮与删除按钮 */
.model-add-btn {
  width: auto;
  margin: 10px 0 0;
  padding: 6px 14px;
  font-size: 12px;
  border-radius: var(--tile-radius-xs);
}
.model-delete-btn {
  color: #e08080;
  border-color: color-mix(in srgb, #e08080 35%, transparent);
}
/* 模型/模型组编辑弹层 */
.config-editor-overlay {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.45);
}
.config-editor-modal {
  width: min(480px, calc(100vw - 48px));
  max-height: calc(100vh - 96px);
  overflow-y: auto;
  padding: 18px;
  border-radius: var(--tile-radius);
  background: var(--color-bg-secondary);
  border: 1px solid var(--color-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.config-editor-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-text-primary);
}
.config-editor-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.config-editor-field label {
  font-size: 12px;
  color: var(--text-secondary, #8ba3b8);
}
.config-editor-field input,
.config-editor-select {
  width: 100%;
  padding: 7px 10px;
  font-size: 13px;
  border-radius: var(--tile-radius-xs, 8px);
  border: 1px solid var(--color-border);
  background: var(--color-bg-primary);
  color: var(--color-text-primary);
  box-sizing: border-box;
}
.config-editor-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}
.config-editor-actions .ghost-btn {
  width: auto;
  margin: 0;
  padding: 6px 16px;
  font-size: 12px;
}
.config-editor-save-btn {
  border-color: color-mix(in srgb, var(--color-accent) 55%, transparent);
  color: var(--color-accent);
}

/* 网关壁纸库缩略图 */
.wallpaper-gallery {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.wallpaper-thumb {
  position: relative;
  width: 88px;
  height: 52px;
  border-radius: var(--tile-radius-xs, 8px);
  overflow: hidden;
  cursor: pointer;
  border: 2px solid transparent;
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.wallpaper-thumb:hover {
  transform: translateY(-1px);
  border-color: var(--color-border-subtle, color-mix(in srgb, var(--color-accent) 35%, transparent));
}

.wallpaper-thumb.active {
  border-color: var(--color-accent, var(--color-accent));
  box-shadow: 0 0 0 1px var(--color-accent, var(--color-accent));
}

.wallpaper-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.wallpaper-thumb-remove {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 18px;
  height: 18px;
  padding: 0;
  line-height: 16px;
  font-size: 14px;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.wallpaper-thumb:hover .wallpaper-thumb-remove {
  opacity: 1;
}

.wallpaper-thumb-remove:hover {
  background: var(--color-error, #e5484d);
}

/* 网关壁纸状态提示 */
.wallpaper-hint {
  margin-top: 10px;
  padding: 8px 12px;
  border-radius: var(--tile-radius-xs, 8px);
  background: color-mix(in srgb, var(--color-accent) 8%, transparent);
  border-left: 2px solid var(--color-accent, var(--color-accent));
  color: var(--text-secondary, #8ba3b8);
  font-size: 12px;
  line-height: 1.5;
}

.opacity-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.opacity-slider {
  flex: 1;
  min-width: 0;
  accent-color: var(--color-accent, var(--color-accent));
  cursor: pointer;
}

.opacity-value {
  flex: 0 0 48px;
  text-align: right;
  font-variant-numeric: tabular-nums;
  color: var(--text-secondary, #8ba3b8);
  font-size: 13px;
}

/* 主题色选择 */
.theme-color-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.theme-color-swatch {
  width: 28px;
  height: 28px;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 50%;
  cursor: pointer;
  box-shadow: 0 0 0 1px var(--color-border, rgba(255, 255, 255, 0.15));
  transition: transform 0.15s ease, border-color 0.15s ease;
}

.theme-color-swatch:hover {
  transform: scale(1.1);
}

.theme-color-swatch.active {
  border-color: var(--color-text-primary, #fff);
  box-shadow: 0 0 0 2px var(--color-accent, var(--color-accent));
}

.theme-color-custom {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--tile-radius-xs, 8px);
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  border: 1px solid var(--color-border, color-mix(in srgb, var(--color-accent) 18%, transparent));
  cursor: pointer;
  font-size: 12px;
  color: var(--color-text-secondary, #8ba3b8);
}

.theme-color-custom input[type="color"] {
  width: 22px;
  height: 22px;
  padding: 0;
  border: none;
  background: transparent;
  cursor: pointer;
}

.theme-color-reset {
  margin-left: auto;
  padding: 5px 12px;
  font-size: 12px;
  border-radius: var(--tile-radius-xs, 8px);
}

/* ========== 私钥显示区域样式 ========== */
.node-secret-section {
  margin-top: 12px;
  padding: 16px;
  background: transparent;
  border-radius: var(--tile-radius);
  border: none;
}

.secret-display {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
  padding: 12px;
  background: var(--color-bg-primary);
  border-radius: var(--tile-radius);
  border: none;
}

.secret-code {
  flex: 1;
  font-family: 'Consolas', 'Microsoft YaHei', monospace;
  font-size: 13px;
  color: var(--color-text-primary);
  word-break: break-all;
  min-width: 0;
}

.secret-placeholder {
  flex: 1;
  font-size: 13px;
  color: var(--color-text-secondary);
  font-style: italic;
}

.copy-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 6px;
  background: var(--color-bg-tertiary);
  border: 0.5px solid var(--color-border);
  border-radius: var(--tile-radius-xs);
  color: var(--color-text-secondary);
  cursor: pointer;
  transition: all 0.2s ease;
  flex-shrink: 0;
}

.copy-btn:hover:not(:disabled) {
  background: var(--color-bg-secondary);
  color: var(--color-accent);
  border-color: var(--color-accent);
}

.copy-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.secret-actions {
  display: flex;
  gap: 8px;
}

.secret-actions .ghost-btn {
  flex: 1;
  padding: 8px 16px;
  font-size: 13px;
}

/* ========== 重启节点服务区域样式 ========== */
.restart-service-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.restart-service-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

/* ========== 配置同步按钮样式 ========== */
.config-sync-button {
  margin-top: 16px;
}

/* ========== 移动端适配 ========== */
@media (max-width: 768px) {
  /* 弹窗全屏：窄屏下不再留 20px 遮罩边距，充分利用空间 */
  .modal-overlay {
    padding: 0;
  }

  .settings-modal {
    width: 100%;
    max-width: none;
    height: 100vh;
    max-height: 100vh;
    border-radius: 0;
    padding: 14px 14px 10px;
  }

  .settings-modal h2 {
    font-size: 20px;
  }

  /* 导航由左侧竖排改为顶部横向滚动条：避免 132px 侧栏挤占窄屏内容区 */
  .settings-body {
    flex-direction: column;
    gap: 10px;
  }

  .settings-nav {
    flex: 0 0 auto;
    flex-direction: row;
    align-self: stretch;
    gap: 6px;
    padding: 6px;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    /* 侧边 tab 导航不透明：移动端弹窗近全屏，半透明背景会透出下层内容 */
    background: var(--color-bg-base);
    backdrop-filter: none;
    -webkit-backdrop-filter: none;
  }

  .settings-nav::-webkit-scrollbar {
    display: none;
  }

  .settings-tab {
    width: auto;
    flex: 0 0 auto;
    padding: 9px 12px;
    white-space: nowrap;
    text-align: center;
  }

  .settings-content {
    padding: 0;
  }
}
</style>
