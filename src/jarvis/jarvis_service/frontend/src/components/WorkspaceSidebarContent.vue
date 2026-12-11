<template>
  <div class="workspace-sidebar-content-root">
            <div v-if="view === 'files'" class="workspace-sidebar-content">
              <div class="workspace-file-tree-panel">
                <!-- 按节点打开任意目录（无需创建 Agent 即可浏览/编辑文件） -->
                <button class="workspace-open-dir-btn" @click="ctx.openOpenDirDialog" title="选择节点与目录并打开">
                  <span class="workspace-open-dir-icon" v-html="ctx.UI_ICONS.folder"></span>
                  <span>打开目录</span>
                </button>
                <!-- 目录树浮动过滤框：焦点在目录树时输入字母自动弹出 -->
                <div v-if="ctx.fileTreeFilter.visible" class="workspace-file-tree-filter">
                  <span class="workspace-file-tree-filter-icon" v-html="ctx.UI_ICONS.search"></span>
                  <input
                    class="workspace-file-tree-filter-input"
                    type="text"
                    :value="ctx.fileTreeFilter.query"
                    placeholder="按名称过滤文件/目录…"
                    @input="ctx.onFileTreeFilterInput($event.target.value)"
                    @keydown="ctx.handleFileTreeFilterKeydown"
                  />
                  <button class="workspace-file-tree-filter-clear" title="清除过滤 (Esc)" @mousedown.prevent @click="ctx.closeFileTreeFilter()">✕</button>
                </div>
                <!-- 活跃 Agent 节点列表 -->
                <div
                  v-for="agent in ctx.activeAgents"
                  :key="agent.agent_id"
                  class="workspace-agent-node"
                  :class="{
                    'selected': ctx.selectedAgentId === agent.agent_id,
                    'waiting-input': ctx.isWaitingInput(agent)
                  }"
                >
                  <div
                    class="tree-node-content agent-node-content"
                    @click.stop="ctx.toggleAgentExpanded(agent.agent_id)"
                  >
                    <span
                      class="tree-node-icon expand-arrow"
                      :class="{ expanded: ctx.expandedAgents.has(agent.agent_id) }"
                    >▶</span>
                    <span class="tree-node-icon agent-icon">
                      <svg v-if="agent.agent_type === 'code_agent'" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <path d="M5.5 4.5 2.5 8l3 3.5M10.5 4.5l3 3.5-3 3.5"/>
                        <path d="M9.5 3.5l-3 9"/>
                      </svg>
                      <svg v-else viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <rect x="3" y="5" width="10" height="7" rx="2"/>
                        <circle cx="5.5" cy="8.5" r="0.7" fill="currentColor" stroke="none"/>
                        <circle cx="10.5" cy="8.5" r="0.7" fill="currentColor" stroke="none"/>
                        <path d="M6 3.5 8 5l2-1.5"/>
                        <path d="M5 12v1.5M11 12v1.5"/>
                        <path d="M3 10H1.5M14.5 10H13"/>
                      </svg>
                    </span>
                    <span class="tree-node-text agent-name">{{ agent.name || agent.agent_id }}</span>
                    <span class="agent-status" :class="ctx.getStatusClass(agent)">{{ ctx.getStatusClass(agent) === 'stopped' ? '⏹' : ctx.getStatusClass(agent) === 'running' ? '▶' : '⏸' }}</span>
                    <span class="agent-node-id">{{ ctx.getNodeDisplayName(agent.node_id) }}</span>
                  </div>
                  <!-- Agent 的文件树 -->
                  <div v-if="ctx.expandedAgents.has(agent.agent_id)" class="agent-file-tree">
                    <div
                      class="workspace-file-tree-root"
                      :class="{ 'drag-drop-target': ctx.fileTreeDropTargetPath === String(agent.working_dir || '').replace(/\/+$/, '') }"
                      @click.stop="ctx.ensureWorkspaceSidebarFileTree(agent)"
                      @contextmenu.prevent.stop="ctx.openFileTreeContextMenu(agent, null, $event)"
                      @dragover="ctx.handleFileTreeDragOver($event, agent.working_dir)"
                      @dragleave="ctx.handleFileTreeDragLeave(agent.working_dir)"
                      @drop="ctx.handleFileTreeDrop($event, agent.agent_id, agent.working_dir)"
                    >
                      {{ ctx.getWorkingDirDisplay(agent.working_dir) }}
                    </div>
                    <div v-if="!(ctx.fileTreeState.get(agent.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                      当前工作目录下暂无可显示内容
                    </div>
                    <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="agent.agent_id" @keydown="ctx.handleFileTreeKeydown($event, agent.agent_id)">
                      <div
                        v-for="visibleNode in ctx.getFilteredFileTreeNodes(agent.agent_id)"
                        :key="visibleNode.node.path"
                        class="tree-node workspace-tree-node"
                        :data-node-path="visibleNode.node.path"
                      >
                        <div
                          class="tree-node-content"
                          :class="{
                            'keyboard-selected': ctx.fileTreeSelectedAgentId === agent.agent_id && ctx.fileTreeSelectedPath === visibleNode.node.path,
                            'filter-match': !!visibleNode.filtered,
                            'drag-drop-target': visibleNode.node.type === 'directory' && ctx.fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                          }"
                          :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                          draggable="true"
                          @click.stop="ctx.selectFileTreeNode(agent.agent_id, visibleNode.node); ctx.handleFileTreeNodeClick(agent.agent_id, visibleNode.node)"
                          @contextmenu.prevent.stop="ctx.openFileTreeContextMenu(agent, visibleNode.node, $event)"
                          @dragstart="ctx.handleFileTreeDragStart($event, agent.agent_id, visibleNode.node)"
                          @dragend="ctx.handleFileTreeDragEnd"
                          @dragover="visibleNode.node.type === 'directory' && ctx.handleFileTreeDragOver($event, visibleNode.node.path)"
                          @dragleave="visibleNode.node.type === 'directory' && ctx.handleFileTreeDragLeave(visibleNode.node.path)"
                          @drop="visibleNode.node.type === 'directory' && ctx.handleFileTreeDrop($event, agent.agent_id, visibleNode.node.path)"
                        >
                          <span
                            v-if="visibleNode.node.type === 'directory'"
                            class="tree-node-icon expand-arrow"
                            :class="{ expanded: visibleNode.node.expanded }"
                          >▶</span>
                          <span v-else class="tree-node-icon"></span>
                          <span
                            class="tree-node-icon"
                            :class="visibleNode.node.type === 'directory' ? 'folder-icon' : 'file-icon'"
                            v-html="ctx.getFileTypeIcon(visibleNode.node)"
                          ></span>
                          <span
                            class="tree-node-text"
                            :class="visibleNode.node.type === 'directory' ? 'directory' : 'file'"
                          >{{ visibleNode.node.name }}</span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
                <!-- 虚拟目录会话（未创建 Agent 时直接打开的目录） -->
                <div
                  v-for="session in ctx.virtualWorkspaceSessions"
                  :key="session.agent_id"
                  class="workspace-agent-node virtual-dir"
                >
                  <div class="tree-node-content agent-node-content" @click.stop="ctx.toggleAgentExpanded(session.agent_id)">
                    <span
                      class="tree-node-icon expand-arrow"
                      :class="{ expanded: ctx.expandedAgents.has(session.agent_id) }"
                    >▶</span>
                    <span class="tree-node-icon agent-icon" v-html="ctx.UI_ICONS.monitor"></span>
                    <span class="tree-node-text agent-name">{{ session.agent.name }}</span>
                    <span class="agent-node-id">{{ ctx.getWorkingDirDisplay(session.agent.working_dir) }}</span>
                    <button
                      class="agent-node-remove"
                      title="移除该目录"
                      @click.stop="ctx.removeWorkspaceDir(session.agent_id)"
                    >✕</button>
                  </div>
                  <div v-if="ctx.expandedAgents.has(session.agent_id)" class="agent-file-tree">
                    <div class="workspace-file-tree-root"
                      :class="{ 'drag-drop-target': ctx.fileTreeDropTargetPath === String(session.agent.working_dir || '').replace(/\/+$/, '') }"
                      @click.stop="ctx.ensureWorkspaceSidebarFileTree(session.agent)" @contextmenu.prevent.stop="ctx.openFileTreeContextMenu(session.agent, null, $event)"
                      @dragover="ctx.handleFileTreeDragOver($event, session.agent.working_dir)"
                      @dragleave="ctx.handleFileTreeDragLeave(session.agent.working_dir)"
                      @drop="ctx.handleFileTreeDrop($event, session.agent_id, session.agent.working_dir)">
                      {{ ctx.getWorkingDirDisplay(session.agent.working_dir) }}
                    </div>
                    <div v-if="!(ctx.fileTreeState.get(session.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                      当前工作目录下暂无可显示内容
                    </div>
                    <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="session.agent_id" @keydown="ctx.handleFileTreeKeydown($event, session.agent_id)">
                      <div
                        v-for="visibleNode in ctx.getFilteredFileTreeNodes(session.agent_id)"
                        :key="visibleNode.node.path"
                        class="tree-node workspace-tree-node"
                        :data-node-path="visibleNode.node.path"
                      >
                        <div
                          class="tree-node-content"
                          :class="{
                            'keyboard-selected': ctx.fileTreeSelectedAgentId === session.agent_id && ctx.fileTreeSelectedPath === visibleNode.node.path,
                            'filter-match': !!visibleNode.filtered,
                            'drag-drop-target': visibleNode.node.type === 'directory' && ctx.fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                          }"
                          :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                          draggable="true"
                          @click.stop="ctx.selectFileTreeNode(session.agent_id, visibleNode.node); ctx.handleFileTreeNodeClick(session.agent_id, visibleNode.node)"
                          @contextmenu.prevent.stop="ctx.openFileTreeContextMenu(session.agent, visibleNode.node, $event)"
                          @dragstart="ctx.handleFileTreeDragStart($event, session.agent_id, visibleNode.node)"
                          @dragend="ctx.handleFileTreeDragEnd"
                          @dragover="visibleNode.node.type === 'directory' && ctx.handleFileTreeDragOver($event, visibleNode.node.path)"
                          @dragleave="visibleNode.node.type === 'directory' && ctx.handleFileTreeDragLeave(visibleNode.node.path)"
                          @drop="visibleNode.node.type === 'directory' && ctx.handleFileTreeDrop($event, session.agent_id, visibleNode.node.path)"
                        >
                          <span
                            v-if="visibleNode.node.type === 'directory'"
                            class="tree-node-icon expand-arrow"
                            :class="{ expanded: visibleNode.node.expanded }"
                          >▶</span>
                          <span v-else class="tree-node-icon"></span>
                          <span
                            class="tree-node-icon"
                            :class="visibleNode.node.type === 'directory' ? 'folder-icon' : 'file-icon'"
                            v-html="ctx.getFileTypeIcon(visibleNode.node)"
                          ></span>
                          <span
                            class="tree-node-text"
                            :class="visibleNode.node.type === 'directory' ? 'directory' : 'file'"
                          >{{ visibleNode.node.name }}</span>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
                <!-- 已停止 Agent 按节点分组 -->
                <template v-for="(agents, nodeId) in ctx.stoppedAgentsByNode" :key="nodeId">
                  <div class="stopped-agents-group">
                    <div
                      class="stopped-agents-header"
                      @click="ctx.toggleStoppedNodeCollapse(nodeId)"
                    >
                      <span class="expand-arrow" :class="{ expanded: !ctx.isStoppedNodeCollapsed(nodeId) }">▶</span>
                      <span class="stopped-agents-title">{{ ctx.getNodeDisplayName(nodeId) }}已停止的Agent ({{ agents.length }})</span>
                    </div>
                    <div v-if="!ctx.isStoppedNodeCollapsed(nodeId)" class="stopped-agents-list">
                      <div
                        v-for="agent in agents"
                        :key="agent.agent_id"
                        class="workspace-agent-node stopped"
                        :class="{ 'selected': ctx.selectedAgentId === agent.agent_id }"
                      >
                        <div
                          class="tree-node-content agent-node-content"
                          @click.stop="ctx.toggleAgentExpanded(agent.agent_id)"
                        >
                          <span
                            class="tree-node-icon expand-arrow"
                            :class="{ expanded: ctx.expandedAgents.has(agent.agent_id) }"
                          >▶</span>
                          <span class="tree-node-icon agent-icon">
                            <svg v-if="agent.agent_type === 'code_agent'" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                              <path d="M5.5 4.5 2.5 8l3 3.5M10.5 4.5l3 3.5-3 3.5"/>
                              <path d="M9.5 3.5l-3 9"/>
                            </svg>
                            <svg v-else viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                              <rect x="3" y="5" width="10" height="7" rx="2"/>
                              <circle cx="5.5" cy="8.5" r="0.7" fill="currentColor" stroke="none"/>
                              <circle cx="10.5" cy="8.5" r="0.7" fill="currentColor" stroke="none"/>
                              <path d="M6 3.5 8 5l2-1.5"/>
                              <path d="M5 12v1.5M11 12v1.5"/>
                              <path d="M3 10H1.5M14.5 10H13"/>
                            </svg>
                          </span>
                          <span class="tree-node-text agent-name">{{ agent.name || agent.agent_id }}</span>
                          <span class="agent-status" :class="ctx.getStatusClass(agent)">{{ ctx.getStatusClass(agent) === 'stopped' ? '⏹' : ctx.getStatusClass(agent) === 'running' ? '▶' : '⏸' }}</span>
                          <span class="agent-node-id">{{ ctx.getNodeDisplayName(agent.node_id) }}</span>
                        </div>
                        <!-- Agent 的文件树 -->
                        <div v-if="ctx.expandedAgents.has(agent.agent_id)" class="agent-file-tree">
                          <div
                            class="workspace-file-tree-root"
                            :class="{ 'drag-drop-target': ctx.fileTreeDropTargetPath === String(agent.working_dir || '').replace(/\/+$/, '') }"
                            @click.stop="ctx.ensureWorkspaceSidebarFileTree(agent)"
                            @contextmenu.prevent.stop="ctx.openFileTreeContextMenu(agent, null, $event)"
                            @dragover="ctx.handleFileTreeDragOver($event, agent.working_dir)"
                            @dragleave="ctx.handleFileTreeDragLeave(agent.working_dir)"
                            @drop="ctx.handleFileTreeDrop($event, agent.agent_id, agent.working_dir)"
                          >
                            {{ ctx.getWorkingDirDisplay(agent.working_dir) }}
                          </div>
                          <div v-if="!(ctx.fileTreeState.get(agent.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                            当前工作目录下暂无可显示内容
                          </div>
                          <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="agent.agent_id" @keydown="ctx.handleFileTreeKeydown($event, agent.agent_id)">
                            <div
                              v-for="visibleNode in ctx.getFilteredFileTreeNodes(agent.agent_id)"
                              :key="visibleNode.node.path"
                              class="tree-node workspace-tree-node"
                              :data-node-path="visibleNode.node.path"
                            >
                              <div
                                class="tree-node-content"
                                :class="{
                                  'keyboard-selected': ctx.fileTreeSelectedAgentId === agent.agent_id && ctx.fileTreeSelectedPath === visibleNode.node.path,
                                  'filter-match': !!visibleNode.filtered,
                                  'drag-drop-target': visibleNode.node.type === 'directory' && ctx.fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                                }"
                                :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                                draggable="true"
                                @click.stop="ctx.selectFileTreeNode(agent.agent_id, visibleNode.node); ctx.handleFileTreeNodeClick(agent.agent_id, visibleNode.node)"
                                @contextmenu.prevent.stop="ctx.openFileTreeContextMenu(agent, visibleNode.node, $event)"
                                @dragstart="ctx.handleFileTreeDragStart($event, agent.agent_id, visibleNode.node)"
                                @dragend="ctx.handleFileTreeDragEnd"
                                @dragover="visibleNode.node.type === 'directory' && ctx.handleFileTreeDragOver($event, visibleNode.node.path)"
                                @dragleave="visibleNode.node.type === 'directory' && ctx.handleFileTreeDragLeave(visibleNode.node.path)"
                                @drop="visibleNode.node.type === 'directory' && ctx.handleFileTreeDrop($event, agent.agent_id, visibleNode.node.path)"
                              >
                                <span
                                  v-if="visibleNode.node.type === 'directory'"
                                  class="tree-node-icon expand-arrow"
                                  :class="{ expanded: visibleNode.node.expanded }"
                                >▶</span>
                                <span v-else class="tree-node-icon"></span>
                                <span
                                  class="tree-node-icon"
                                  :class="visibleNode.node.type === 'directory' ? 'folder-icon' : 'file-icon'"
                                  v-html="ctx.getFileTypeIcon(visibleNode.node)"
                                ></span>
                                <span
                                  class="tree-node-text"
                                  :class="visibleNode.node.type === 'directory' ? 'directory' : 'file'"
                                >{{ visibleNode.node.name }}</span>
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                </template>
                <!-- 无 Agent 提示（已通过「打开目录」打开虚拟目录时不再提示） -->
                <div v-if="ctx.agentList.length === 0 && ctx.virtualWorkspaceSessions.length === 0" class="workspace-file-tree-empty">
                  暂无 Agent，请先创建 Agent，或点击上方「打开目录」
                </div>
              </div>
            </div>
            <div v-else-if="view === 'search'" class="workspace-sidebar-content">
              <div class="workspace-global-search-panel">
                <select
                  v-if="ctx.activeAgents.length"
                  class="workspace-sidebar-agent-select"
                  :value="ctx.effectiveGlobalSearchAgentId || ''"
                  title="选择搜索的 Agent"
                  @change="ctx.globalSearchAgentId = $event.target.value"
                >
                  <option value="" disabled>选择 Agent</option>
                  <option v-for="agent in ctx.activeAgents" :key="agent.agent_id" :value="agent.agent_id">
                    {{ agent.name || agent.agent_id }}
                  </option>
                </select>
                <div class="workspace-global-search-mode-tabs">
                  <button
                    class="workspace-global-search-mode-tab"
                    :class="{ active: ctx.globalSearchMode === 'content' }"
                    :disabled="ctx.globalSearchLoading"
                    @click="ctx.setGlobalSearchMode('content')"
                  >内容</button>
                  <button
                    class="workspace-global-search-mode-tab"
                    :class="{ active: ctx.globalSearchMode === 'filename' }"
                    :disabled="ctx.globalSearchLoading"
                    @click="ctx.setGlobalSearchMode('filename')"
                  >文件名</button>
                </div>
                <input
                  v-model="ctx.globalSearchQuery"
                  class="workspace-global-search-input"
                  type="text"
                  :placeholder="ctx.globalSearchMode === 'filename' ? '按文件名模糊搜索...' : '全局搜索文件内容...'"
                  :disabled="ctx.globalSearchLoading || !ctx.effectiveGlobalSearchAgentId"
                  @keydown.enter.prevent="ctx.runGlobalSearch"
                >
                <input
                  v-model="ctx.globalSearchFileGlob"
                  class="workspace-global-search-input workspace-global-search-glob-input"
                  type="text"
                  placeholder="文件过滤，如 *.py,!tests/**"
                  :disabled="ctx.globalSearchLoading || !ctx.effectiveGlobalSearchAgentId"
                  @keydown.enter.prevent="ctx.runGlobalSearch"
                >
                <div class="workspace-global-search-toolbar">
                  <label class="workspace-global-search-toggle">
                    <input v-model="ctx.globalSearchCaseSensitive" type="checkbox">
                    <span>区分大小写</span>
                  </label>
                  <label v-if="ctx.globalSearchMode === 'content'" class="workspace-global-search-toggle">
                    <input v-model="ctx.globalSearchWholeWord" type="checkbox">
                    <span>全词匹配</span>
                  </label>
                  <div class="workspace-global-search-actions">
                    <button class="icon-btn workspace-global-search-btn" @click="ctx.runGlobalSearch" :disabled="ctx.globalSearchLoading || !ctx.effectiveGlobalSearchAgentId || !ctx.globalSearchQuery.trim()" :title="ctx.globalSearchMode === 'filename' ? '文件名搜索' : '全局搜索'" v-html="ctx.UI_ICONS.search"></button>
                    <button class="icon-btn workspace-global-search-btn" @click="ctx.clearGlobalSearch" :disabled="ctx.globalSearchLoading" title="清空搜索">✕</button>
                  </div>
                </div>
              </div>
              <div class="workspace-global-search-results">
                <div class="workspace-global-search-summary">
                  <span v-if="ctx.globalSearchLoading">搜索中...</span>
                  <span v-else-if="ctx.globalSearchError" class="error">{{ ctx.globalSearchError }}</span>
                  <span v-else-if="ctx.globalSearchExecuted && ctx.globalSearchMode === 'filename'">找到 {{ ctx.fileSearchResults.length }} 个文件（共扫描 {{ ctx.globalSearchTotalFiles }} 个）</span>
                  <span v-else-if="ctx.globalSearchExecuted">找到 {{ ctx.globalSearchTotalMatches }} 处匹配，分布在 {{ ctx.globalSearchTotalFiles }} 个文件</span>
                  <span v-else>{{ ctx.globalSearchMode === 'filename' ? '输入关键词并回车，可按文件名模糊搜索' : '输入关键词并回车，可在当前 Agent 工作目录中全局搜索' }}</span>
                </div>
                <template v-if="ctx.globalSearchMode === 'filename'">
                  <div v-if="!ctx.globalSearchLoading && ctx.globalSearchExecuted && ctx.fileSearchResults.length === 0 && !ctx.globalSearchError" class="workspace-global-search-empty">
                    未找到匹配文件
                  </div>
                  <button
                    v-for="result in ctx.fileSearchResults"
                    :key="result.file_path"
                    class="workspace-global-search-file-result"
                    @click="ctx.openFileSearchResult(result.file_path)"
                  >
                    <span class="workspace-global-search-file-result-name">{{ result.name }}</span>
                    <span class="workspace-global-search-file-result-path">{{ result.file_path }}</span>
                  </button>
                </template>
                <template v-else>
                  <div v-if="!ctx.globalSearchLoading && ctx.globalSearchExecuted && ctx.globalSearchResults.length === 0 && !ctx.globalSearchError" class="workspace-global-search-empty">
                    未找到匹配结果
                  </div>
                  <div v-for="result in ctx.globalSearchResults" :key="result.file_path" class="workspace-global-search-file-group">
                    <div class="workspace-global-search-file-path" @click="ctx.openWorkspaceFile(ctx.resolveAgentRelativePath(result.file_path, ctx.effectiveGlobalSearchAgentId))">
                      {{ result.file_path }}
                      <span class="workspace-global-search-file-count">({{ result.matches.length }})</span>
                    </div>
                    <button
                      v-for="match in result.matches"
                      :key="`${result.file_path}:${match.line_number}:${match.match_start}`"
                      class="workspace-global-search-match"
                      @click="ctx.openGlobalSearchResult(result.file_path, match.line_number, match.match_start, match.match_end)"
                    >
                      <span class="workspace-global-search-line">{{ match.line_number }}</span>
                      <span class="workspace-global-search-text">
                        {{ match.line_content.slice(0, match.match_start) }}<mark>{{ match.line_content.slice(match.match_start, match.match_end) }}</mark>{{ match.line_content.slice(match.match_end) }}
                      </span>
                    </button>
                  </div>
                </template>
              </div>
            </div>
            <div v-else-if="view === 'timers'" class="workspace-sidebar-content">
              <ManageSidebar
                :timers="ctx.manageTimers"
                :getNodeDisplayName="ctx.getNodeDisplayName"
                @delete-timer="ctx.deleteTimer"
              />
            </div>
            <div v-else-if="view === 'plugins'" class="workspace-sidebar-content">
              <PluginSidebar
                :fetchWithAuth="ctx.fetchWithAuth"
                :gatewayUrl="ctx.gatewayUrl"
                :getHttpProtocol="ctx.getHttpProtocol"
                :showToast="ctx.showToast"
                :showConfirm="ctx.showConfirm"
                :availableNodeOptions="ctx.availableNodeOptions"
              />
            </div>
            <div v-else-if="ctx.isPluginSidebarView(view) && ctx.resolvePluginSidebarComp(view)" class="workspace-sidebar-content workspace-sidebar-plugin">
              <component
                :is="ctx.resolvePluginSidebarComp(view)"
                :workingDir="ctx.pluginSidebarWorkingDir"
                :agentInfo="ctx.pluginActiveAgentInfo"
                :userInfo="ctx.auth.userInfo || null"
                :nodes="ctx.availableNodeOptions"
                :gatewayUrl="ctx.gatewayUrl"
                :fetchWithAuth="ctx.fetchWithAuth"
                :getHttpProtocol="ctx.getHttpProtocol"
                :showToast="ctx.showToast"
              />
            </div>
            <div v-else-if="ctx.isPluginToolView(view) && ctx.resolvePluginToolComp(view)" class="workspace-sidebar-content workspace-sidebar-plugin">
              <component
                :is="ctx.resolvePluginToolComp(view)"
                :workingDir="ctx.pluginSidebarWorkingDir"
                :agentInfo="ctx.pluginActiveAgentInfo"
                :userInfo="ctx.auth.userInfo || null"
                :nodes="ctx.availableNodeOptions"
                :gatewayUrl="ctx.gatewayUrl"
                :fetchWithAuth="ctx.fetchWithAuth"
                :getHttpProtocol="ctx.getHttpProtocol"
                :showToast="ctx.showToast"
              />
            </div>
            <!-- 插件视图占位：刷新后恢复的 plugin:xxx / plugin-tool:xxx / plugin-pane:xxx
                 在插件清单未加载完时显示「加载中」，清单已加载但找不到扩展（插件已卸载）
                 时显示「不可用」，避免侧边栏内容区纯空白且无任何提示。 -->
            <div
              v-else-if="ctx.isPluginView(view) && ctx.pluginSidebarStateFor(view) !== 'ready'"
              class="workspace-sidebar-content workspace-sidebar-plugin-state"
            >
              <div class="workspace-pane-placeholder">
                <div class="workspace-placeholder-icon">
                  🧩
                </div>
                <div class="workspace-placeholder-title">
                  {{ ctx.pluginSidebarStateFor(view) === 'loading' ? '插件面板加载中…' : '插件面板不可用' }}
                </div>
                <div class="workspace-placeholder-text">
                  {{ ctx.pluginSidebarStateFor(view) === 'loading'
                    ? '正在加载插件扩展清单，请稍候。'
                    : '该插件未安装或已卸载，请到「插件管理」中安装后重试。' }}
                </div>
              </div>
            </div>
            <div v-else-if="view === 'orchestration'" class="workspace-sidebar-content workspace-sidebar-orchestration">
              <OrchestrationView
                :pipelines="ctx.pipelineList"
                :activeId="ctx.activePipelineId"
                mode="compact"
                :fetchFileContent="ctx.fetchPipelineFile"
                @select="ctx.selectPipeline"
                @jump-agent="ctx.onOrchestrationJumpAgent"
                @expand="ctx.openOrchestrationOverlay"
                @remove="ctx.removePipeline"
                @approve="ctx.handleApproval('approve', $event)"
                @reject="ctx.handleApproval('reject', $event)"
                @retry="ctx.handleApproval('retry', $event)"
              />
            </div>
            <div v-else class="workspace-sidebar-content">
              <div class="workspace-git-panel">
                <select
                  v-if="ctx.activeAgents.length"
                  class="workspace-sidebar-agent-select"
                  :value="ctx.effectiveGitAgentId || ''"
                  title="选择 Git 的 Agent；选「跟随当前会话」则随编辑器会话联动"
                  @change="ctx.onGitAgentChange($event.target.value)"
                >
                  <option value="">跟随当前会话</option>
                  <option v-for="agent in ctx.activeAgents" :key="agent.agent_id" :value="agent.agent_id">
                    {{ agent.name || agent.agent_id }}
                  </option>
                </select>
                <!-- Git 管理目录：默认 Agent 根目录，也可指定任意 Git 目录（复用「打开目录」选择） -->
                <div class="workspace-git-dir-row">
                  <button class="workspace-open-dir-btn workspace-git-dir-btn" @click="ctx.openGitDirDialog" title="选择节点与目录作为 Git 管理目标">
                    <span class="workspace-open-dir-icon" v-html="ctx.UI_ICONS.folder"></span>
                    <span>选择 Git 目录</span>
                  </button>
                  <div v-if="ctx.gitCustomDir" class="workspace-git-dir-current" :title="ctx.gitCustomDir.path">
                    <span class="workspace-git-dir-label">目录</span>
                    <span class="workspace-git-dir-path">{{ ctx.gitCustomDir.path }}</span>
                    <button class="icon-btn-small" @click="ctx.clearGitCustomDir" title="清除自定义目录，回到 Agent 根目录">✕</button>
                  </div>
                </div>
                <div class="workspace-git-toolbar">
                  <span class="workspace-git-branch" :title="ctx.gitCurrentBranch || '未知分支'">
                    <svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M9.5 3.25a2.25 2.25 0 1 1 3 2.122V6A2.5 2.5 0 0 1 10 8.5H6a1 1 0 0 0-1 1v1.128a2.251 2.251 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.5 0v1.836A2.492 2.492 0 0 1 6 7h4a1 1 0 0 0 1-1v-.628A2.25 2.25 0 0 1 9.5 3.25Zm-6 0a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Zm8.25-.75a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM4.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z"/></svg>
                    <span class="workspace-git-branch-name">{{ ctx.gitCurrentBranch || '无分支' }}</span>
                  </span>
                  <div class="workspace-git-toolbar-actions">
                    <template v-if="ctx.gitRangeSelectMode">
                      <span class="workspace-git-range-count" :title="'已选 ' + ctx.gitSelectedCommits.size + ' 个提交'">已选 {{ ctx.gitSelectedCommits.size }}</span>
                      <button class="icon-btn-small" @click="ctx.downloadGitPatch" :disabled="!ctx.gitSelectedCommits.size || ctx.gitPatchLoading" title="下载补丁（1 个为 .patch，多个为 .tar.gz）">⬇</button>
                      <button class="icon-btn-small" @click="ctx.exitGitRangeSelect" title="退出范围选择">✕</button>
                    </template>
                    <template v-else>
                      <button class="icon-btn-small" @click="ctx.commitGitChanges" title="提交（压缩 CheckPoint 并生成正式提交）">✔</button>
                      <button class="icon-btn-small" @click="ctx.viewGitTargetDiff" title="查看变更（当前 Git 目标 Agent 的 diff）">⇄</button>
                      <button class="icon-btn-small" @click="ctx.enterGitRangeSelect" title="选择范围生成下载补丁">☑</button>
                      <button class="icon-btn-small" @click="ctx.refreshGitView" :disabled="ctx.gitLogLoading" title="刷新">⟳</button>
                    </template>
                  </div>
                </div>
                <div class="workspace-git-summary">
                  <span v-if="ctx.gitLogLoading && !ctx.gitLog.length">加载中...</span>
                  <span v-else-if="ctx.gitLogError" class="error">{{ ctx.gitLogError }}</span>
                  <span v-else>{{ ctx.gitLogTotal !== null ? ctx.gitLogTotal : ctx.gitLog.length }} 个提交<span v-if="ctx.gitBranches.length"> · {{ ctx.gitBranches.length }} 分支</span><span v-if="ctx.gitTags.length"> · {{ ctx.gitTags.length }} 标签</span></span>
                </div>
                <div class="workspace-git-commit-list">
                  <template v-for="commit in ctx.gitLog" :key="commit.hash">
                    <div
                      class="workspace-git-commit"
                      :class="{ selected: ctx.gitSelectedCommit === commit.hash, 'range-selected': ctx.gitRangeSelectMode && ctx.gitSelectedCommits.has(commit.hash) }"
                      @click="ctx.gitRangeSelectMode ? ctx.toggleGitRangeSelect(commit) : ctx.toggleGitCommitDetail(commit)"
                      @contextmenu.prevent.stop="ctx.openGitCommitContextMenu(commit, $event)"
                    >
                      <div class="workspace-git-graph">
                        <svg viewBox="0 0 20 40" width="20" height="40" aria-hidden="true">
                          <line x1="10" y1="0" x2="10" y2="40" stroke="currentColor" stroke-width="1.5" class="git-graph-line" />
                          <circle cx="10" cy="20" :r="commit.parents && commit.parents.length > 1 ? 5 : 4" class="git-graph-dot" :class="{ 'git-graph-merge': commit.parents && commit.parents.length > 1 }" />
                        </svg>
                      </div>
                      <div class="workspace-git-commit-body">
                        <div class="workspace-git-commit-subject" :title="ctx.formatGitCommitTooltip(commit)">{{ commit.subject }}</div>
                        <div class="workspace-git-commit-meta">
                          <span class="workspace-git-refs" v-if="commit.refs && commit.refs.length">
                            <span v-for="ref in commit.refs" :key="ref" class="git-ref" :class="ctx.gitRefClass(ref)">{{ ref }}</span>
                          </span>
                          <span class="workspace-git-author">{{ commit.author }}</span>
                          <span class="workspace-git-hash">{{ ctx.shortGitHash(commit.hash) }}</span>
                          <span class="workspace-git-time">{{ ctx.formatGitRelativeTime(commit.date) }}</span>
                          <button
                            v-if="ctx.windowWidth < 768"
                            class="workspace-git-detail-btn"
                            title="查看完整 commit 信息"
                            @click.stop="ctx.showGitCommitInfoModal(commit)"
                          >详情</button>
                        </div>
                        <div v-if="ctx.gitSelectedCommit === commit.hash" class="workspace-git-commit-detail" @click.stop>
                          <div v-if="ctx.gitCommitDetailLoading" class="workspace-git-detail-empty">加载文件列表...</div>
                          <div v-else-if="!ctx.gitCommitFiles.length" class="workspace-git-detail-empty">无文件变更</div>
                          <template v-else>
                            <div class="workspace-git-detail-summary">共 {{ ctx.gitCommitFiles.length }} 个文件变更</div>
                            <button
                              v-for="file in ctx.gitCommitFiles"
                              :key="file.path"
                              class="workspace-git-file"
                              :class="{ active: ctx.gitSelectedFile === file.path }"
                              @click="ctx.viewGitFileDiff(commit.hash, file.path)"
                            >
                              <span class="workspace-git-file-status" :class="'git-status-' + ctx.gitFileStatus(file)">{{ ctx.gitFileStatus(file) }}</span>
                              <span class="workspace-git-file-path" :title="file.path">{{ file.path }}</span>
                              <span class="workspace-git-file-stat">
                                <span v-if="file.additions" class="git-add-stat">+{{ file.additions }}</span>
                                <span v-if="file.deletions" class="git-del-stat">-{{ file.deletions }}</span>
                              </span>
                            </button>

                          </template>
                        </div>
                      </div>
                    </div>
                  </template>
                  <div v-if="!ctx.gitLogLoading && !ctx.gitLogError && !ctx.gitLog.length" class="workspace-git-empty">暂无提交记录</div>
                  <button
                    v-if="ctx.gitLogHasMore && !ctx.gitLogLoading"
                    class="workspace-git-load-more"
                    @click="ctx.fetchGitLog(true)"
                  >加载更多</button>
                </div>
              </div>
            </div>
  </div>
</template>

<script setup>
import ManageSidebar from './ManageSidebar.vue'
import PluginSidebar from './PluginSidebar.vue'
import OrchestrationView from './OrchestrationView.vue'

defineProps({
  // 当前要渲染的内置视图：files / search / timers / plugins / orchestration / git
  view: { type: String, required: true },
  // 侧边栏依赖的 workspace 状态与操作（由 App.vue 构造后通过 prop 传入）。
  // 本组件位于 WorkspacePanel 的具名 slot 内，slot 内容组件的 parent 是宿主
  // WorkspacePanel 而非 App，provide/inject 无法跨 slot 边界，故改用 props 传递。
  ctx: { type: Object, required: true },
})
</script>

<!-- 侧边栏内容原本渲染在 App.vue 内，依赖 App.vue 的 scoped 样式；
    抽成组件后元素带的是本组件的 data-v，App.vue 的 scoped 选择器无法命中，
    故在此以 scoped 方式重新引入所需的共享样式（选择器编译为本组件 data-v，命中组件内元素）。 -->
<style scoped src="../styles/app-editor-sidebar.css"></style>
<style scoped src="../styles/app-git-view.css"></style>
<style scoped src="../styles/app-agent-window.css"></style>
<style scoped src="../styles/app-split-pane.css"></style>
<style scoped src="../styles/app-toggle-switch.css"></style>
<style scoped src="../styles/app-orchestrate.css"></style>
<style scoped src="../styles/app-chat.css"></style>
<style scoped src="../styles/app-session-panel.css"></style>
<style scoped src="../styles/app-responsive.css"></style>
