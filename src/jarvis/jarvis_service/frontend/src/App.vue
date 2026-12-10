<template>
  <div
    class="app"
    :class="{
      'not-connected': showConnectModal,
      'has-wallpaper': !!wallpaperUrl,
      'ui-translucent': uiOpacity < 100
    }"
    :style="appearanceStyle"
  >
    <!-- 工作区壁纸层：根级固定层，位于所有内容之下（z-index:-1），不拦截交互 -->
    <div v-if="wallpaperAbsoluteUrl" class="jarvis-wallpaper-layer" aria-hidden="true"></div>
    <!-- 主宠物挂件：全局浮动宠物（放技能/拖拽/贴边），长按可一句话创建 Agent -->
    <PetWidget
      ref="petWidgetRef"
      :isConnected="!!socket && !showConnectModal"
      :windowWidth="windowWidth"
      :agentList="agentList"
      :agentStatuses="agentStatuses"
      :isWaitingInput="isWaitingInput"
      :currentAgentId="currentAgentId"
      :nodes="availableNodeOptions"
      :getStatusClass="getStatusClass"
      :extensionSessions="topologyExtensionSessions"
      :daemonSessions="topologyDaemonSessions"
      :localDaemonOnline="localDaemonOnline"
      @petSyncStatus="petSyncAllStatus"
      @petInterruptCurrent="petInterruptCurrent"
      @petGotoWaiting="petGotoWaitingAgent"
      @petToggleSidebar="openWorkspaceAgentList"
      @petOpenTopology="openTopologyOverlay"
      @petOpenCommandPalette="openCommandPalette()"
      @openQuickCreate="openQuickCreateAgent"
    />

    <!-- 主内容区 -->

    <!-- 主内容区 -->

    <!-- 主内容区 -->
    <div class="main-content-wrapper">
    <!-- Panel 网格布局 -->
    <main class="panel-grid" :style="panelGridStyle">
      <!-- 唯一容器：编辑器面板（所有 panel 都在编辑器内部打开，不再平铺渲染） -->
      <!-- 内嵌编辑器面板 -->
      <WorkspacePanel
        v-if="showWorkspacePanel"
        ref="workspacePanelRef"
        :visible="showWorkspacePanel"
        :active="activeWindow === 'workspace'"
        :interaction="workspacePanelInteraction"
        :panelStyle="workspacePanelStyle"
        :agentName="activeWorkspaceSession?.agent_name"
        :activeTab="activeWorkspaceTab"
        :activeTabPath="activeWorkspaceTabPath"
        :tabs="workspaceTabs"
        :isMaximized="isWorkspaceMaximized"
        :showSidebar="showWorkspaceSidebar"
        :sidebarView="workspaceSidebarView"
        :mainView="workspaceMainView"
        :resizeDirections="workspaceResizeDirections"
        :embedded="true"
        :isAdmin="!!auth.userInfo?.is_admin"
        :isEditable="isWorkspaceEditable"
        :hasActiveTab="!!activeWorkspaceTabPath"
        :pluginSidebarViews="pluginSidebarViews"
        :pluginToolPanels="pluginToolPanels"
        :pluginPaneViews="pluginPaneViews"
        @focus="focusWindow('workspace')"
        @startMove="startWorkspacePanelMove"
        @toggleMaximize="toggleWorkspaceMaximize"
        @save="saveActiveWorkspaceTab"
        @close="closeWorkspacePanel"
        @activateTab="activateWorkspaceTab"
        @closeTab="closeWorkspaceTab"
        @tabContextMenu="(path, event) => openTabContextMenu(null, path, event)"
        @toggleEditable="toggleWorkspaceEditable"
        @setSidebarView="toggleWorkspaceSidebarView"
        @setMainView="toggleWorkspaceMainView"
        @openSecondarySidebar="moveWorkspaceSidebarViewToSecondary"
        @openPane="openPluginPane"
        @startResize="startWorkspacePanelResize"
        @openSettings="showSettingsModal = true; pushOverlayState()"
        @openDocs="openDocs()"
        @openAdmin="showAdminPanel = true; pushOverlayState()"
        @openAbout="openAbout()"
        @openTopology="openTopologyOverlay()"
      >
        <template #sidebar>
          <aside v-if="showWorkspaceSidebar" class="workspace-sidebar" :style="{ width: workspaceSidebarWidth + 'px' }">
            <div class="workspace-sidebar-resize-handle" @mousedown="startWorkspaceSidebarResize($event)"></div>
            <div class="workspace-sidebar-header">
              <span class="workspace-sidebar-title">{{ workspaceSidebarTitle }}</span>
              <button class="icon-btn-small workspace-sidebar-close-mobile" tabindex="-1" @mousedown.prevent @click="closeWorkspaceSidebar" title="关闭侧边栏">✕</button>
              <button class="icon-btn-small workspace-sidebar-close-desktop" tabindex="-1" @mousedown.prevent @click="closeWorkspaceSidebar" title="关闭侧边栏">✕</button>
            </div>
            <div v-if="workspaceSidebarView === 'agents'" class="workspace-sidebar-content workspace-sidebar-agents">
              <AgentSidebar
                :visible="true"
                :embedded="true"
                :resizeState="{ active: false }"
                :sidebarStyle="{ width: '100%' }"
                :isBatchMode="isBatchMode"
                :displayGroups="agentDisplayGroups"
                :currentAgentId="currentAgentId"
                :selectedCount="selectedAgents.size"
                :agentList="agentList"
                :windowWidth="windowWidth"
                :isAllSelected="isAllSelected"
                :agentStatuses="agentStatuses"
                :getStatusClass="getStatusClass"
                :getStatusText="getStatusText"
                :getNodeLabel="getAgentNodeLabel"
                :getNodeDisplayLabel="getAgentNodeDisplayLabel"
                :getProxyNodeLabel="getAgentProxyNodeLabel"
                :getWorkingDirDisplay="getWorkingDirDisplay"
                :isSelected="isAgentSelected"
                :isWaitingInput="isWaitingInput"
                :agentGroups="agentGroups"
                :nodes="availableNodeOptions"
                :currentUserId="auth.userInfo?.user_id || ''"
                :currentUserName="auth.userInfo?.display_name || auth.userInfo?.username || ''"
                :isConnected="!!socket && !showConnectModal"
                @close="setWorkspaceSidebarView('files')"
                @toggleBatchMode="toggleBatchMode"
                @createAgent="openCreateAgentModal"
                @orchestrate="openOrchestrateModal"
                @agentClick="onWorkspaceSidebarAgentClick"
                @agentContextMenu="onSidebarAgentContextMenu"
                @toggleSelectAgent="toggleSelectAgent"
                @renameAgent="renameAgent"
                @copyAgent="copyAgent"
                @deleteAgent="deleteAgent"
                @regenerateAgent="regenerateAgent"
                @toggleSelectAll="toggleSelectAll"
                @batchCopy="batchCopyAgents"
                @batchDelete="batchDeleteAgents"
                @addToGroup="addSelectedToGroup"
                @createGroupWithAgents="createGroupWithAgents"
                @renameGroup="renameAgentGroup"
                @deleteGroup="deleteAgentGroup"
                @editAccess="editAgentAccess"
              />
            </div>
            <div v-else-if="workspaceSidebarView === 'files'" class="workspace-sidebar-content">
              <div class="workspace-file-tree-panel">
                <!-- 按节点打开任意目录（无需创建 Agent 即可浏览/编辑文件） -->
                <button class="workspace-open-dir-btn" @click="openOpenDirDialog" title="选择节点与目录并打开">
                  <span class="workspace-open-dir-icon" v-html="UI_ICONS.folder"></span>
                  <span>打开目录</span>
                </button>
                <!-- 目录树浮动过滤框：焦点在目录树时输入字母自动弹出 -->
                <div v-if="fileTreeFilter.visible" class="workspace-file-tree-filter">
                  <span class="workspace-file-tree-filter-icon" v-html="UI_ICONS.search"></span>
                  <input
                    class="workspace-file-tree-filter-input"
                    type="text"
                    :value="fileTreeFilter.query"
                    placeholder="按名称过滤文件/目录…"
                    @input="onFileTreeFilterInput($event.target.value)"
                    @keydown="handleFileTreeFilterKeydown"
                  />
                  <button class="workspace-file-tree-filter-clear" title="清除过滤 (Esc)" @mousedown.prevent @click="closeFileTreeFilter()">✕</button>
                </div>
                <!-- 活跃 Agent 节点列表 -->
                <div
                  v-for="agent in activeAgents"
                  :key="agent.agent_id"
                  class="workspace-agent-node"
                  :class="{
                    'selected': selectedAgentId === agent.agent_id,
                    'waiting-input': isWaitingInput(agent)
                  }"
                >
                  <div
                    class="tree-node-content agent-node-content"
                    @click.stop="toggleAgentExpanded(agent.agent_id)"
                  >
                    <span
                      class="tree-node-icon expand-arrow"
                      :class="{ expanded: expandedAgents.has(agent.agent_id) }"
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
                    <span class="agent-status" :class="getStatusClass(agent)">{{ getStatusClass(agent) === 'stopped' ? '⏹' : getStatusClass(agent) === 'running' ? '▶' : '⏸' }}</span>
                    <span class="agent-node-id">{{ getNodeDisplayName(agent.node_id) }}</span>
                  </div>
                  <!-- Agent 的文件树 -->
                  <div v-if="expandedAgents.has(agent.agent_id)" class="agent-file-tree">
                    <div
                      class="workspace-file-tree-root"
                      :class="{ 'drag-drop-target': fileTreeDropTargetPath === String(agent.working_dir || '').replace(/\/+$/, '') }"
                      @click.stop="ensureWorkspaceSidebarFileTree(agent)"
                      @contextmenu.prevent.stop="openFileTreeContextMenu(agent, null, $event)"
                      @dragover="handleFileTreeDragOver($event, agent.working_dir)"
                      @dragleave="handleFileTreeDragLeave(agent.working_dir)"
                      @drop="handleFileTreeDrop($event, agent.agent_id, agent.working_dir)"
                    >
                      {{ getWorkingDirDisplay(agent.working_dir) }}
                    </div>
                    <div v-if="!(fileTreeState.get(agent.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                      当前工作目录下暂无可显示内容
                    </div>
                    <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="agent.agent_id" @keydown="handleFileTreeKeydown($event, agent.agent_id)">
                      <div
                        v-for="visibleNode in getFilteredFileTreeNodes(agent.agent_id)"
                        :key="visibleNode.node.path"
                        class="tree-node workspace-tree-node"
                        :data-node-path="visibleNode.node.path"
                      >
                        <div
                          class="tree-node-content"
                          :class="{
                            'keyboard-selected': fileTreeSelectedAgentId === agent.agent_id && fileTreeSelectedPath === visibleNode.node.path,
                            'filter-match': !!visibleNode.filtered,
                            'drag-drop-target': visibleNode.node.type === 'directory' && fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                          }"
                          :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                          draggable="true"
                          @click.stop="selectFileTreeNode(agent.agent_id, visibleNode.node); handleFileTreeNodeClick(agent.agent_id, visibleNode.node)"
                          @contextmenu.prevent.stop="openFileTreeContextMenu(agent, visibleNode.node, $event)"
                          @dragstart="handleFileTreeDragStart($event, agent.agent_id, visibleNode.node)"
                          @dragend="handleFileTreeDragEnd"
                          @dragover="visibleNode.node.type === 'directory' && handleFileTreeDragOver($event, visibleNode.node.path)"
                          @dragleave="visibleNode.node.type === 'directory' && handleFileTreeDragLeave(visibleNode.node.path)"
                          @drop="visibleNode.node.type === 'directory' && handleFileTreeDrop($event, agent.agent_id, visibleNode.node.path)"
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
                            v-html="getFileTypeIcon(visibleNode.node)"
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
                  v-for="session in virtualWorkspaceSessions"
                  :key="session.agent_id"
                  class="workspace-agent-node virtual-dir"
                >
                  <div class="tree-node-content agent-node-content" @click.stop="toggleAgentExpanded(session.agent_id)">
                    <span
                      class="tree-node-icon expand-arrow"
                      :class="{ expanded: expandedAgents.has(session.agent_id) }"
                    >▶</span>
                    <span class="tree-node-icon agent-icon" v-html="UI_ICONS.monitor"></span>
                    <span class="tree-node-text agent-name">{{ session.agent.name }}</span>
                    <span class="agent-node-id">{{ getWorkingDirDisplay(session.agent.working_dir) }}</span>
                    <button
                      class="agent-node-remove"
                      title="移除该目录"
                      @click.stop="removeWorkspaceDir(session.agent_id)"
                    >✕</button>
                  </div>
                  <div v-if="expandedAgents.has(session.agent_id)" class="agent-file-tree">
                    <div class="workspace-file-tree-root"
                      :class="{ 'drag-drop-target': fileTreeDropTargetPath === String(session.agent.working_dir || '').replace(/\/+$/, '') }"
                      @click.stop="ensureWorkspaceSidebarFileTree(session.agent)" @contextmenu.prevent.stop="openFileTreeContextMenu(session.agent, null, $event)"
                      @dragover="handleFileTreeDragOver($event, session.agent.working_dir)"
                      @dragleave="handleFileTreeDragLeave(session.agent.working_dir)"
                      @drop="handleFileTreeDrop($event, session.agent_id, session.agent.working_dir)">
                      {{ getWorkingDirDisplay(session.agent.working_dir) }}
                    </div>
                    <div v-if="!(fileTreeState.get(session.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                      当前工作目录下暂无可显示内容
                    </div>
                    <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="session.agent_id" @keydown="handleFileTreeKeydown($event, session.agent_id)">
                      <div
                        v-for="visibleNode in getFilteredFileTreeNodes(session.agent_id)"
                        :key="visibleNode.node.path"
                        class="tree-node workspace-tree-node"
                        :data-node-path="visibleNode.node.path"
                      >
                        <div
                          class="tree-node-content"
                          :class="{
                            'keyboard-selected': fileTreeSelectedAgentId === session.agent_id && fileTreeSelectedPath === visibleNode.node.path,
                            'filter-match': !!visibleNode.filtered,
                            'drag-drop-target': visibleNode.node.type === 'directory' && fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                          }"
                          :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                          draggable="true"
                          @click.stop="selectFileTreeNode(session.agent_id, visibleNode.node); handleFileTreeNodeClick(session.agent_id, visibleNode.node)"
                          @contextmenu.prevent.stop="openFileTreeContextMenu(session.agent, visibleNode.node, $event)"
                          @dragstart="handleFileTreeDragStart($event, session.agent_id, visibleNode.node)"
                          @dragend="handleFileTreeDragEnd"
                          @dragover="visibleNode.node.type === 'directory' && handleFileTreeDragOver($event, visibleNode.node.path)"
                          @dragleave="visibleNode.node.type === 'directory' && handleFileTreeDragLeave(visibleNode.node.path)"
                          @drop="visibleNode.node.type === 'directory' && handleFileTreeDrop($event, session.agent_id, visibleNode.node.path)"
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
                            v-html="getFileTypeIcon(visibleNode.node)"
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
                <template v-for="(agents, nodeId) in stoppedAgentsByNode" :key="nodeId">
                  <div class="stopped-agents-group">
                    <div
                      class="stopped-agents-header"
                      @click="toggleStoppedNodeCollapse(nodeId)"
                    >
                      <span class="expand-arrow" :class="{ expanded: !isStoppedNodeCollapsed(nodeId) }">▶</span>
                      <span class="stopped-agents-title">{{ getNodeDisplayName(nodeId) }}已停止的Agent ({{ agents.length }})</span>
                    </div>
                    <div v-if="!isStoppedNodeCollapsed(nodeId)" class="stopped-agents-list">
                      <div
                        v-for="agent in agents"
                        :key="agent.agent_id"
                        class="workspace-agent-node stopped"
                        :class="{ 'selected': selectedAgentId === agent.agent_id }"
                      >
                        <div
                          class="tree-node-content agent-node-content"
                          @click.stop="toggleAgentExpanded(agent.agent_id)"
                        >
                          <span
                            class="tree-node-icon expand-arrow"
                            :class="{ expanded: expandedAgents.has(agent.agent_id) }"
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
                          <span class="agent-status" :class="getStatusClass(agent)">{{ getStatusClass(agent) === 'stopped' ? '⏹' : getStatusClass(agent) === 'running' ? '▶' : '⏸' }}</span>
                          <span class="agent-node-id">{{ getNodeDisplayName(agent.node_id) }}</span>
                        </div>
                        <!-- Agent 的文件树 -->
                        <div v-if="expandedAgents.has(agent.agent_id)" class="agent-file-tree">
                          <div
                            class="workspace-file-tree-root"
                            :class="{ 'drag-drop-target': fileTreeDropTargetPath === String(agent.working_dir || '').replace(/\/+$/, '') }"
                            @click.stop="ensureWorkspaceSidebarFileTree(agent)"
                            @contextmenu.prevent.stop="openFileTreeContextMenu(agent, null, $event)"
                            @dragover="handleFileTreeDragOver($event, agent.working_dir)"
                            @dragleave="handleFileTreeDragLeave(agent.working_dir)"
                            @drop="handleFileTreeDrop($event, agent.agent_id, agent.working_dir)"
                          >
                            {{ getWorkingDirDisplay(agent.working_dir) }}
                          </div>
                          <div v-if="!(fileTreeState.get(agent.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                            当前工作目录下暂无可显示内容
                          </div>
                          <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="agent.agent_id" @keydown="handleFileTreeKeydown($event, agent.agent_id)">
                            <div
                              v-for="visibleNode in getFilteredFileTreeNodes(agent.agent_id)"
                              :key="visibleNode.node.path"
                              class="tree-node workspace-tree-node"
                              :data-node-path="visibleNode.node.path"
                            >
                              <div
                                class="tree-node-content"
                                :class="{
                                  'keyboard-selected': fileTreeSelectedAgentId === agent.agent_id && fileTreeSelectedPath === visibleNode.node.path,
                                  'filter-match': !!visibleNode.filtered,
                                  'drag-drop-target': visibleNode.node.type === 'directory' && fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                                }"
                                :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                                draggable="true"
                                @click.stop="selectFileTreeNode(agent.agent_id, visibleNode.node); handleFileTreeNodeClick(agent.agent_id, visibleNode.node)"
                                @contextmenu.prevent.stop="openFileTreeContextMenu(agent, visibleNode.node, $event)"
                                @dragstart="handleFileTreeDragStart($event, agent.agent_id, visibleNode.node)"
                                @dragend="handleFileTreeDragEnd"
                                @dragover="visibleNode.node.type === 'directory' && handleFileTreeDragOver($event, visibleNode.node.path)"
                                @dragleave="visibleNode.node.type === 'directory' && handleFileTreeDragLeave(visibleNode.node.path)"
                                @drop="visibleNode.node.type === 'directory' && handleFileTreeDrop($event, agent.agent_id, visibleNode.node.path)"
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
                                  v-html="getFileTypeIcon(visibleNode.node)"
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
                <div v-if="agentList.length === 0 && virtualWorkspaceSessions.length === 0" class="workspace-file-tree-empty">
                  暂无 Agent，请先创建 Agent，或点击上方「打开目录」
                </div>
              </div>
            </div>
            <div v-else-if="workspaceSidebarView === 'search'" class="workspace-sidebar-content">
              <div class="workspace-global-search-panel">
                <select
                  v-if="activeAgents.length"
                  class="workspace-sidebar-agent-select"
                  :value="effectiveGlobalSearchAgentId || ''"
                  title="选择搜索的 Agent"
                  @change="globalSearchAgentId = $event.target.value"
                >
                  <option value="" disabled>选择 Agent</option>
                  <option v-for="agent in activeAgents" :key="agent.agent_id" :value="agent.agent_id">
                    {{ agent.name || agent.agent_id }}
                  </option>
                </select>
                <div class="workspace-global-search-mode-tabs">
                  <button
                    class="workspace-global-search-mode-tab"
                    :class="{ active: globalSearchMode === 'content' }"
                    :disabled="globalSearchLoading"
                    @click="setGlobalSearchMode('content')"
                  >内容</button>
                  <button
                    class="workspace-global-search-mode-tab"
                    :class="{ active: globalSearchMode === 'filename' }"
                    :disabled="globalSearchLoading"
                    @click="setGlobalSearchMode('filename')"
                  >文件名</button>
                </div>
                <input
                  v-model="globalSearchQuery"
                  class="workspace-global-search-input"
                  type="text"
                  :placeholder="globalSearchMode === 'filename' ? '按文件名模糊搜索...' : '全局搜索文件内容...'"
                  :disabled="globalSearchLoading || !effectiveGlobalSearchAgentId"
                  @keydown.enter.prevent="runGlobalSearch"
                >
                <input
                  v-model="globalSearchFileGlob"
                  class="workspace-global-search-input workspace-global-search-glob-input"
                  type="text"
                  placeholder="文件过滤，如 *.py,!tests/**"
                  :disabled="globalSearchLoading || !effectiveGlobalSearchAgentId"
                  @keydown.enter.prevent="runGlobalSearch"
                >
                <div class="workspace-global-search-toolbar">
                  <label class="workspace-global-search-toggle">
                    <input v-model="globalSearchCaseSensitive" type="checkbox">
                    <span>区分大小写</span>
                  </label>
                  <label v-if="globalSearchMode === 'content'" class="workspace-global-search-toggle">
                    <input v-model="globalSearchWholeWord" type="checkbox">
                    <span>全词匹配</span>
                  </label>
                  <div class="workspace-global-search-actions">
                    <button class="icon-btn workspace-global-search-btn" @click="runGlobalSearch" :disabled="globalSearchLoading || !effectiveGlobalSearchAgentId || !globalSearchQuery.trim()" :title="globalSearchMode === 'filename' ? '文件名搜索' : '全局搜索'" v-html="UI_ICONS.search"></button>
                    <button class="icon-btn workspace-global-search-btn" @click="clearGlobalSearch" :disabled="globalSearchLoading" title="清空搜索">✕</button>
                  </div>
                </div>
              </div>
              <div class="workspace-global-search-results">
                <div class="workspace-global-search-summary">
                  <span v-if="globalSearchLoading">搜索中...</span>
                  <span v-else-if="globalSearchError" class="error">{{ globalSearchError }}</span>
                  <span v-else-if="globalSearchExecuted && globalSearchMode === 'filename'">找到 {{ fileSearchResults.length }} 个文件（共扫描 {{ globalSearchTotalFiles }} 个）</span>
                  <span v-else-if="globalSearchExecuted">找到 {{ globalSearchTotalMatches }} 处匹配，分布在 {{ globalSearchTotalFiles }} 个文件</span>
                  <span v-else>{{ globalSearchMode === 'filename' ? '输入关键词并回车，可按文件名模糊搜索' : '输入关键词并回车，可在当前 Agent 工作目录中全局搜索' }}</span>
                </div>
                <template v-if="globalSearchMode === 'filename'">
                  <div v-if="!globalSearchLoading && globalSearchExecuted && fileSearchResults.length === 0 && !globalSearchError" class="workspace-global-search-empty">
                    未找到匹配文件
                  </div>
                  <button
                    v-for="result in fileSearchResults"
                    :key="result.file_path"
                    class="workspace-global-search-file-result"
                    @click="openFileSearchResult(result.file_path)"
                  >
                    <span class="workspace-global-search-file-result-name">{{ result.name }}</span>
                    <span class="workspace-global-search-file-result-path">{{ result.file_path }}</span>
                  </button>
                </template>
                <template v-else>
                  <div v-if="!globalSearchLoading && globalSearchExecuted && globalSearchResults.length === 0 && !globalSearchError" class="workspace-global-search-empty">
                    未找到匹配结果
                  </div>
                  <div v-for="result in globalSearchResults" :key="result.file_path" class="workspace-global-search-file-group">
                    <div class="workspace-global-search-file-path" @click="openWorkspaceFile(resolveAgentRelativePath(result.file_path, effectiveGlobalSearchAgentId.value))">
                      {{ result.file_path }}
                      <span class="workspace-global-search-file-count">({{ result.matches.length }})</span>
                    </div>
                    <button
                      v-for="match in result.matches"
                      :key="`${result.file_path}:${match.line_number}:${match.match_start}`"
                      class="workspace-global-search-match"
                      @click="openGlobalSearchResult(result.file_path, match.line_number, match.match_start, match.match_end)"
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
            <div v-else-if="workspaceSidebarView === 'timers'" class="workspace-sidebar-content">
              <ManageSidebar
                :timers="manageTimers"
                :getNodeDisplayName="getNodeDisplayName"
                @delete-timer="deleteTimer"
              />
            </div>
            <div v-else-if="workspaceSidebarView === 'plugins'" class="workspace-sidebar-content">
              <PluginSidebar
                :fetchWithAuth="fetchWithAuth"
                :gatewayUrl="gatewayUrl"
                :getHttpProtocol="getHttpProtocol"
                :showToast="showToast"
                :showConfirm="showConfirm"
                :availableNodeOptions="availableNodeOptions"
              />
            </div>
            <div v-else-if="isPluginSidebarView(workspaceSidebarView) && activePluginSidebarComp" class="workspace-sidebar-content workspace-sidebar-plugin">
              <component
                :is="activePluginSidebarComp"
                :workingDir="pluginSidebarWorkingDir"
                :agentInfo="pluginActiveAgentInfo"
                :userInfo="auth.userInfo || null"
                :nodes="availableNodeOptions"
                :gatewayUrl="gatewayUrl"
                :fetchWithAuth="fetchWithAuth"
                :getHttpProtocol="getHttpProtocol"
                :showToast="showToast"
              />
            </div>
            <div v-else-if="isPluginToolView(workspaceSidebarView) && activePluginToolPanelComp" class="workspace-sidebar-content workspace-sidebar-plugin">
              <component
                :is="activePluginToolPanelComp"
                :workingDir="pluginSidebarWorkingDir"
                :agentInfo="pluginActiveAgentInfo"
                :userInfo="auth.userInfo || null"
                :nodes="availableNodeOptions"
                :gatewayUrl="gatewayUrl"
                :fetchWithAuth="fetchWithAuth"
                :getHttpProtocol="getHttpProtocol"
                :showToast="showToast"
              />
            </div>
            <!-- 插件视图占位：刷新后恢复的 plugin:xxx / plugin-tool:xxx / plugin-pane:xxx
                 在插件清单未加载完时显示「加载中」，清单已加载但找不到扩展（插件已卸载）
                 时显示「不可用」，避免侧边栏内容区纯空白且无任何提示。 -->
            <div
              v-else-if="isPluginView(workspaceSidebarView) && pluginSidebarState !== 'ready'"
              class="workspace-sidebar-content workspace-sidebar-plugin-state"
            >
              <div class="workspace-pane-placeholder">
                <div class="workspace-placeholder-icon">
                  🧩
                </div>
                <div class="workspace-placeholder-title">
                  {{ pluginSidebarState === 'loading' ? '插件面板加载中…' : '插件面板不可用' }}
                </div>
                <div class="workspace-placeholder-text">
                  {{ pluginSidebarState === 'loading'
                    ? '正在加载插件扩展清单，请稍候。'
                    : '该插件未安装或已卸载，请到「插件管理」中安装后重试。' }}
                </div>
              </div>
            </div>
            <div v-else-if="workspaceSidebarView === 'orchestration'" class="workspace-sidebar-content workspace-sidebar-orchestration">
              <OrchestrationView
                :pipelines="pipelineList"
                :activeId="activePipelineId"
                mode="compact"
                :fetchFileContent="fetchPipelineFile"
                @select="selectPipeline"
                @jump-agent="onOrchestrationJumpAgent"
                @expand="openOrchestrationOverlay"
                @remove="removePipeline"
                @approve="handleApproval('approve', $event)"
                @reject="handleApproval('reject', $event)"
                @retry="handleApproval('retry', $event)"
              />
            </div>
            <div v-else class="workspace-sidebar-content">
              <div class="workspace-git-panel">
                <select
                  v-if="activeAgents.length"
                  class="workspace-sidebar-agent-select"
                  :value="effectiveGitAgentId || ''"
                  title="选择 Git 的 Agent；选「跟随当前会话」则随编辑器会话联动"
                  @change="onGitAgentChange($event.target.value)"
                >
                  <option value="">跟随当前会话</option>
                  <option v-for="agent in activeAgents" :key="agent.agent_id" :value="agent.agent_id">
                    {{ agent.name || agent.agent_id }}
                  </option>
                </select>
                <!-- Git 管理目录：默认 Agent 根目录，也可指定任意 Git 目录（复用「打开目录」选择） -->
                <div class="workspace-git-dir-row">
                  <button class="workspace-open-dir-btn workspace-git-dir-btn" @click="openGitDirDialog" title="选择节点与目录作为 Git 管理目标">
                    <span class="workspace-open-dir-icon" v-html="UI_ICONS.folder"></span>
                    <span>选择 Git 目录</span>
                  </button>
                  <div v-if="gitCustomDir" class="workspace-git-dir-current" :title="gitCustomDir.path">
                    <span class="workspace-git-dir-label">目录</span>
                    <span class="workspace-git-dir-path">{{ gitCustomDir.path }}</span>
                    <button class="icon-btn-small" @click="clearGitCustomDir" title="清除自定义目录，回到 Agent 根目录">✕</button>
                  </div>
                </div>
                <div class="workspace-git-toolbar">
                  <span class="workspace-git-branch" :title="gitCurrentBranch || '未知分支'">
                    <svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M9.5 3.25a2.25 2.25 0 1 1 3 2.122V6A2.5 2.5 0 0 1 10 8.5H6a1 1 0 0 0-1 1v1.128a2.251 2.251 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.5 0v1.836A2.492 2.492 0 0 1 6 7h4a1 1 0 0 0 1-1v-.628A2.25 2.25 0 0 1 9.5 3.25Zm-6 0a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Zm8.25-.75a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM4.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z"/></svg>
                    <span class="workspace-git-branch-name">{{ gitCurrentBranch || '无分支' }}</span>
                  </span>
                  <div class="workspace-git-toolbar-actions">
                    <template v-if="gitRangeSelectMode">
                      <span class="workspace-git-range-count" :title="'已选 ' + gitSelectedCommits.size + ' 个提交'">已选 {{ gitSelectedCommits.size }}</span>
                      <button class="icon-btn-small" @click="downloadGitPatch" :disabled="!gitSelectedCommits.size || gitPatchLoading" title="下载补丁（1 个为 .patch，多个为 .tar.gz）">⬇</button>
                      <button class="icon-btn-small" @click="exitGitRangeSelect" title="退出范围选择">✕</button>
                    </template>
                    <template v-else>
                      <button class="icon-btn-small" @click="commitGitChanges" title="提交（压缩 CheckPoint 并生成正式提交）">✔</button>
                      <button class="icon-btn-small" @click="viewGitTargetDiff" title="查看变更（当前 Git 目标 Agent 的 diff）">⇄</button>
                      <button class="icon-btn-small" @click="enterGitRangeSelect" title="选择范围生成下载补丁">☑</button>
                      <button class="icon-btn-small" @click="refreshGitView" :disabled="gitLogLoading" title="刷新">⟳</button>
                    </template>
                  </div>
                </div>
                <div class="workspace-git-summary">
                  <span v-if="gitLogLoading && !gitLog.length">加载中...</span>
                  <span v-else-if="gitLogError" class="error">{{ gitLogError }}</span>
                  <span v-else>{{ gitLogTotal !== null ? gitLogTotal : gitLog.length }} 个提交<span v-if="gitBranches.length"> · {{ gitBranches.length }} 分支</span><span v-if="gitTags.length"> · {{ gitTags.length }} 标签</span></span>
                </div>
                <div class="workspace-git-commit-list">
                  <template v-for="commit in gitLog" :key="commit.hash">
                    <div
                      class="workspace-git-commit"
                      :class="{ selected: gitSelectedCommit === commit.hash, 'range-selected': gitRangeSelectMode && gitSelectedCommits.has(commit.hash) }"
                      @click="gitRangeSelectMode ? toggleGitRangeSelect(commit) : toggleGitCommitDetail(commit)"
                      @contextmenu.prevent.stop="openGitCommitContextMenu(commit, $event)"
                    >
                      <div class="workspace-git-graph">
                        <svg viewBox="0 0 20 40" width="20" height="40" aria-hidden="true">
                          <line x1="10" y1="0" x2="10" y2="40" stroke="currentColor" stroke-width="1.5" class="git-graph-line" />
                          <circle cx="10" cy="20" :r="commit.parents && commit.parents.length > 1 ? 5 : 4" class="git-graph-dot" :class="{ 'git-graph-merge': commit.parents && commit.parents.length > 1 }" />
                        </svg>
                      </div>
                      <div class="workspace-git-commit-body">
                        <div class="workspace-git-commit-subject" :title="formatGitCommitTooltip(commit)">{{ commit.subject }}</div>
                        <div class="workspace-git-commit-meta">
                          <span class="workspace-git-refs" v-if="commit.refs && commit.refs.length">
                            <span v-for="ref in commit.refs" :key="ref" class="git-ref" :class="gitRefClass(ref)">{{ ref }}</span>
                          </span>
                          <span class="workspace-git-author">{{ commit.author }}</span>
                          <span class="workspace-git-hash">{{ shortGitHash(commit.hash) }}</span>
                          <span class="workspace-git-time">{{ formatGitRelativeTime(commit.date) }}</span>
                          <button
                            v-if="windowWidth < 768"
                            class="workspace-git-detail-btn"
                            title="查看完整 commit 信息"
                            @click.stop="showGitCommitInfoModal(commit)"
                          >详情</button>
                        </div>
                        <div v-if="gitSelectedCommit === commit.hash" class="workspace-git-commit-detail" @click.stop>
                          <div v-if="gitCommitDetailLoading" class="workspace-git-detail-empty">加载文件列表...</div>
                          <div v-else-if="!gitCommitFiles.length" class="workspace-git-detail-empty">无文件变更</div>
                          <template v-else>
                            <div class="workspace-git-detail-summary">共 {{ gitCommitFiles.length }} 个文件变更</div>
                            <button
                              v-for="file in gitCommitFiles"
                              :key="file.path"
                              class="workspace-git-file"
                              :class="{ active: gitSelectedFile === file.path }"
                              @click="viewGitFileDiff(commit.hash, file.path)"
                            >
                              <span class="workspace-git-file-status" :class="'git-status-' + gitFileStatus(file)">{{ gitFileStatus(file) }}</span>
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
                  <div v-if="!gitLogLoading && !gitLogError && !gitLog.length" class="workspace-git-empty">暂无提交记录</div>
                  <button
                    v-if="gitLogHasMore && !gitLogLoading"
                    class="workspace-git-load-more"
                    @click="fetchGitLog(true)"
                  >加载更多</button>
                </div>
              </div>
            </div>
          </aside>
        </template>
        <!-- 工作区恒为 pane 树（分割数量≥1）：唯一 leaf 承载主区域视图，
             WorkspacePanel 恒走 pane 树渲染路径，不再存在未分割单例渲染。 -->
        <template #pane-tree>
          <WorkspacePaneTree
            :node="workspacePaneTree"
            :activePaneId="activePaneId"
            :maximizedPaneId="maximizedPaneId"
            :canSplit="windowWidth > 768"
            :canCollapse="workspacePaneCount > 1"
            :getTitle="getWorkspacePaneTitle"
            :getStatus="getWorkspacePaneStatus"
            :getSessionTabs="getPaneSessionTabs"
            :dragSourceId="paneDragSourceId"
            :dropTarget="paneDropTarget"
            :tabDragActive="!!tabDragInfo"
            @activate="activateWorkspacePane"
            @split="splitWorkspacePane"
            @close="closeWorkspacePane"
            @maximize="toggleMaximizeWorkspacePane"
            @collapse="togglePaneCollapse"
            @toggle-collapse="togglePaneCollapseSide"
            @startResize="startWorkspacePaneResize"
            @activate-session-tab="onActivateSessionTab"
            @close-session-tab="onCloseSessionTab"
            @add-session-tab="onAddSessionTab"
            @session-tab-context-menu="openSessionTabContextMenu"
            @content-mousedown="onPaneContentMousedown"
            @header-ref="setPaneHeaderRef"
            @pane-drag-start="onPaneDragStart"
            @pane-drag-end="onPaneDragEnd"
            @pane-drop="onPaneDrop"
            @pane-drop-commit="onPaneDropCommit"
            @session-tab-drag-start="onSessionTabDragStart"
            @session-tab-drag-end="onTabDragEnd"
            @tab-drop="onTabDrop"
          >
            <template #pane-content="{ pane }">
              <div class="workspace-pane-content-slot">
                <template v-if="pane.view === 'empty'">
                  <!-- 空 pane：新分割出来的区域不带任何属性（既非文件也非会话），
                       仅显示中性占位，等待用户显式打开文件/会话。 -->
                  <div class="workspace-pane-placeholder" @click="activateWorkspacePane(pane.id)">
                    <div class="workspace-placeholder-icon">▢</div>
                    <div class="workspace-placeholder-title">空区域</div>
                    <div class="workspace-placeholder-text">在左侧打开文件或点击 Agent，即可在此区域显示内容。</div>
                  </div>
                </template>
                <template v-else-if="pane.view === 'file'">
                  <!-- 文件标签：渲染在本 pane 内部顶部（不再横跨整个工作区）。
                       已分割时每个 pane 用自己独立的标签列表（getPaneTabs），
                       关闭某个 pane 的标签不会影响其他 pane。 -->
                  <!-- 标签栏：标签多时横向滚动（滚轮/溢出箭头），保存/只读按钮固定在最右侧不随滚动 -->
                  <div
                    v-if="getPaneTabs(pane.id).length > 0"
                    class="workspace-tabs workspace-pane-tabs"
                    @mousedown="activateWorkspacePane(pane.id)"
                  >
                    <button
                      v-if="paneTabStrip(pane.id).hiddenLeft.value"
                      class="workspace-pane-tab-arrow"
                      tabindex="-1"
                      title="向左滚动标签"
                      @mousedown.prevent
                      @click.stop="paneTabStrip(pane.id).scrollByStep(-1)"
                    >‹</button>
                    <div
                      :ref="el => setPaneTabStripRef(pane.id, el)"
                      class="workspace-tabs-strip"
                      @wheel="paneTabStrip(pane.id).onWheel"
                      @scroll="paneTabStrip(pane.id).updateOverflow"
                    >
                      <div
                        v-for="tab in getPaneTabs(pane.id)"
                        :key="tab.path"
                        class="workspace-tab"
                        :class="{ active: workspaceViewPanes.get(pane.id) === tab.path }"
                        :title="tab.path"
                        :data-tab-key="tab.path"
                        draggable="true"
                        @dragstart="onEditorTabDragStart($event, pane.id, tab.path)"
                        @dragend="onTabDragEnd"
                        @click="activateWorkspacePane(pane.id); activateWorkspaceTab(tab.path)"
                        @contextmenu.prevent.stop="openTabContextMenu(pane.id, tab.path, $event)"
                      >
                        <span class="workspace-tab-name">{{ tab.name }}</span>
                        <span v-if="tab.isDirty" class="workspace-tab-dirty">●</span>
                        <button class="workspace-tab-close" tabindex="-1" @mousedown.prevent @click.stop="closeWorkspaceTab(tab.path, pane.id)">✕</button>
                      </div>
                    </div>
                    <button
                      v-if="paneTabStrip(pane.id).hiddenRight.value"
                      class="workspace-pane-tab-arrow"
                      tabindex="-1"
                      title="向右滚动标签"
                      @mousedown.prevent
                      @click.stop="paneTabStrip(pane.id).scrollByStep(1)"
                    >›</button>
                    <!-- 每个 pane 自己的保存 / 只读开关：作用于本 pane 当前文件 -->
                    <div class="workspace-pane-actions">
                      <button
                        class="workspace-pane-action"
                        :disabled="!workspaceViewPanes.get(pane.id)"
                        tabindex="-1"
                        @mousedown.prevent
                        @click.stop="savePaneWorkspaceFile(pane.id)"
                        title="保存本区域文件"
                      ><span v-html="UI_ICONS.save"></span></button>
                      <button
                        class="workspace-pane-action"
                        :class="{ editable: isWorkspaceEditable }"
                        :disabled="!workspaceViewPanes.get(pane.id)"
                        tabindex="-1"
                        @mousedown.prevent
                        @click.stop="toggleWorkspaceEditable()"
                        :title="isWorkspaceEditable ? '切换到只读模式' : '切换到编辑模式'"
                      ><span v-html="isWorkspaceEditable ? UI_ICONS.unlock : UI_ICONS.lock"></span></button>
                    </div>
                  </div>
                  <!-- Monaco 多实例：每个 file pane 各渲染一个真实编辑器容器（可编辑），
                       非激活 pane 只是没有焦点，不再是只读快照。 -->
                  <div
                    :ref="el => setSplitWorkspaceContainerRef(pane.id, el)"
                    :data-pane-id="pane.id"
                    class="workspace-monaco-container"
                    @mousedown="activateWorkspacePane(pane.id)"
                  ></div>
                </template>
                <template v-else-if="pane.view === 'diff'">
                  <!-- diff leaf：Git 提交文件 diff 作为独立 pane 内容（每个 pane 一个独立 DiffEditor 实例） -->
                  <div class="workspace-pane-diff-wrap" @mousedown="activateWorkspacePane(pane.id)">
                    <div v-if="pane.diff" class="workspace-diff-view">
                      <div class="workspace-diff-header">
                        <span class="workspace-diff-title" :title="(pane.diff.filePath || '') + '（点击可在编辑器中打开）'" @click="onDiffTitleClick($event, pane)">{{ pane.diff.filePath }}</span>
                        <span v-if="pane.diff.commitHash" class="workspace-diff-hash">{{ pane.diff.commitHash.slice(0, 7) }}</span>
                        <span v-if="pane.diff.truncated" class="workspace-diff-truncated">（已截断）</span>
                        <button class="workspace-diff-nav" @click.stop="navigatePaneDiff(pane.id, 'prev')" title="上一个差异">▲</button>
                        <button class="workspace-diff-nav" @click.stop="navigatePaneDiff(pane.id, 'next')" title="下一个差异">▼</button>
                        <button class="workspace-diff-toggle" @click.stop="togglePaneDiffShowFull(pane.id)" :title="pane.diff.showFull ? '只显示变更上下文区域' : '显示文件全文'">
                          {{ pane.diff.showFull ? '仅上下文' : '全文' }}
                        </button>
                        <button class="workspace-diff-toggle" @click.stop="togglePaneDiffSideBySide(pane.id)">
                          {{ pane.diff.sideBySide ? '内联' : '并排' }}
                        </button>
                        <button class="workspace-diff-close" @click.stop="closePaneDiff(pane.id)" title="关闭 diff">✕</button>
                      </div>
                      <div v-if="pane.diff.loading" class="workspace-diff-status">加载 diff...</div>
                      <div v-else-if="pane.diff.error" class="workspace-diff-status error">{{ pane.diff.error }}</div>
                      <div
                        v-else
                        :ref="el => setDiffContainerRef(pane.id, el)"
                        :data-diff-pane-id="pane.id"
                        class="workspace-diff-monaco"
                      ></div>
                    </div>
                    <div v-else class="workspace-pane-placeholder" @click="activateWorkspacePane(pane.id)">
                      <div class="workspace-placeholder-icon" v-html="UI_ICONS.receipt"></div>
                      <div class="workspace-placeholder-title">空 diff 区域</div>
                      <div class="workspace-placeholder-text">在左侧「Git」视图中点击提交里的文件，即可在此区域查看 diff。</div>
                    </div>
                  </div>
                </template>
                <template v-else-if="pane.view === 'chat'">
                  <!-- chat leaf：复用编辑器主区域 chat 的完整接线（host 单例，至多一个 pane 承载） -->
                  <div class="workspace-pane-embed-wrap" @mousedown="activateWorkspacePane(pane.id)">
                    <ChatPanel
                      :visible="true"
                      :interaction="chatPanelInteraction"
                      :panelStyle="{}"
                      :socket="socket"
                      :rooms="chatRooms"
                      :clients="chatClients"
                      :roomMembers="chatRoomMembers"
                      :myClientId="myClientId"
                      :isAdmin="auth.userInfo?.is_admin"
                      :currentUserId="auth.userInfo?.user_id"
                      :activeRoomId="activeChatRoomId"
                      :activePrivateId="activePrivateClientId"
                      :resizeDirections="[]"
                      :unreadCount="chatUnreadCount" :unreadMap="chatUnreadMap" :joinedRooms="chatJoinedRooms"
                      :myName="chatName"
                      :collapsed="chatPanelCollapsed"
                      :sidebarWidth="chatSidebarWidth"
                      :messages="activePrivateClientId ? (chatMessages['private_' + activePrivateClientId] || []) : (chatMessages[activeChatRoomId] || [])"
                      :embedded="true"
                      @focus="focusWindow"
                      @startMove="startChatPanelMove"
                      @close="setActivePaneView('file')"
                      @createRoom="createChatRoom"
                      @joinRoom="joinChatRoom"
                      @sendMessage="sendChatMessage"
                      @selectPrivate="selectPrivateClient"
                      @startResize="startChatPanelResize"
                      @toggleCollapse="toggleChatPanelCollapse"
                      @leaveRoom="leaveChatRoom"
                      @deleteRoom="deleteChatRoom"
                      @renameRoom="renameChatRoom"
                      @startSidebarResize="startChatSidebarResize"
                      @clearMessages="clearChatMessages"
                    />
                  </div>
                </template>
                <template v-else-if="pane.view === 'terminal'">
                  <!-- terminal leaf：复用编辑器主区域 terminal 的完整接线（host 单例，至多一个 pane 承载） -->
                  <div class="workspace-pane-embed-wrap" @mousedown="activateWorkspacePane(pane.id)">
                    <TerminalPanel
                      :visible="true"
                      :active="isPaneActive(pane)"
                      :interaction="terminalPanelInteraction"
                      :panelStyle="{}"
                      :nodeOptions="terminalNodeOptions"
                      :selectedNodeId="selectedTerminalNodeId"
                      :socket="socket"
                      :sessions="terminalSessions"
                      :activeId="activeTerminalId"
                      :resizeDirections="[]"
                      :formatNodeLabel="formatNodeOptionLabel"
                      :embedded="true"
                      @focus="focusWindow"
                      @startMove="startTerminalPanelMove"
                      @update:selectedNodeId="selectedTerminalNodeId = $event"
                      @createTerminal="createTerminalForSelectedNode"
                      @syncTerminals="restoreTerminalSessions"
                      @close="setActivePaneView('file')"
                      @switch="switchTerminal"
                      @closeTerminal="closeTerminal"
                      @shareTerminal="openTerminalShareDialog"
                      @setHostRef="setTerminalHostRef"
                      @startResize="startTerminalPanelResize"
                    />
                  </div>
                </template>
                <template v-else-if="pane.view === 'preview'">
                  <!-- 预览 leaf：承载 Markdown / 图片预览（停靠形态，可与 Agent 面板并排共存）。
                       标题与「水平/垂直分割、最大化、关闭」等操作由 pane 头部统一提供（与其它视图一致），
                       预览自身的操作按钮收在正文顶部的紧凑工具条里。 -->
                  <div class="workspace-pane-preview-wrap" @mousedown="activateWorkspacePane(pane.id)">
                    <template v-if="isPreviewPaneShowingMarkdown(pane)">
                      <div class="workspace-pane-preview-toolbar">
                        <MdPreviewActions
                          :mdPreview="mdPreview"
                          :docked="true"
                          :showDock="false"
                          @refresh="refreshMarkdownPreview"
                          @copy-text="copyMarkdownPreviewText"
                          @export-image="exportMarkdownPreviewImage($event)"
                          @export-pdf="exportMarkdownPreviewPdf"
                          @undock="floatMarkdownPreview"
                          @close="closePreviewPane"
                        />
                      </div>
                      <div class="diff-modal-body md-preview-body">
                        <MdPreviewContent :mdPreview="mdPreview" />
                      </div>
                    </template>
                    <template v-else-if="isPreviewPaneShowingImage(pane)">
                      <div class="workspace-pane-preview-toolbar">
                        <ImagePreviewActions
                          :imagePreview="imagePreview"
                          :docked="true"
                          :showDock="false"
                          @refresh="refreshImagePreview"
                          @zoom-in="zoomImagePreview(1)"
                          @zoom-out="zoomImagePreview(-1)"
                          @fit="fitImagePreviewToWindow"
                          @reset="resetImagePreviewZoom"
                          @rotate="rotateImagePreview"
                          @copy-image="copyImagePreviewToClipboard"
                          @export-pdf="exportImagePreviewPdf"
                          @undock="floatImagePreview"
                          @close="closePreviewPane"
                        />
                      </div>
                      <ImagePreviewStage
                        ref="imagePreviewStageRef"
                        :imagePreview="imagePreview"
                        @update-view="applyImagePreviewView"
                        @load-size="onImagePreviewImgLoad"
                      />
                      <ImagePreviewFooter :imagePreview="imagePreview" />
                    </template>
                    <div v-else class="workspace-pane-placeholder">
                      <div class="workspace-placeholder-icon">👁</div>
                      <div class="workspace-placeholder-title">预览区域</div>
                      <div class="workspace-placeholder-text">在目录树右键文件选择「预览」，即可在此区域查看 Markdown 或图片。</div>
                    </div>
                  </div>
                </template>
                <template v-else-if="isPluginPaneView(pane.view)">
                  <!-- 插件 pane leaf：用 <component :is> 渲染插件异步组件（复用 usePlugins 的
                       Blob URL import 加载机制；resolvePluginPaneComp 按 pane.view 解析并缓存）。
                       插件未安装/未找到时降级为空占位。 -->
                  <div class="workspace-pane-plugin-wrap" @mousedown="activateWorkspacePane(pane.id)">
                    <component
                      :is="resolvePluginPaneComp(pane.view)"
                      v-if="resolvePluginPaneComp(pane.view)"
                      class="workspace-pane-plugin"
                    />
                    <div v-else class="workspace-pane-placeholder" @click="activateWorkspacePane(pane.id)">
                      <div class="workspace-placeholder-icon">🧩</div>
                      <div class="workspace-placeholder-title">插件面板不可用</div>
                      <div class="workspace-placeholder-text">该插件未安装或已卸载，请到「插件管理」中安装后重试。</div>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <!-- session leaf：渲染真实会话面板（复用与 #main-view 相同的接线） -->
                  <div v-if="getPanePanel(pane)" class="workspace-pane-session-wrap" @mousedown="activateWorkspacePane(pane.id)">
                    <SessionPanel
                      :ref="el => setSessionPanelRef(getPanePanel(pane)?.id, el)"
                      :embedded="true"
                      :agent="getPanelAgent(getPanePanel(pane))"
                      :get-node-display-name="getNodeDisplayName"
                      :messages="getPanelMessages(getPanePanel(pane))"
                      :input-text="getPanelInputText(getPanePanel(pane))"
                      :input-mode="getPanelInputMode(getPanePanel(pane))"
                      :input-tip="getPanelInputTip(getPanePanel(pane))"
                      :is-password="getPanelInputPassword(getPanePanel(pane))"
                      :is-input-disabled="getPanelInputDisabled(getPanePanel(pane))"
                      :is-waiting-multi-disabled="getPanelWaitingMultiDisabled(getPanePanel(pane))"
                      :has-buffered-input="getPanelHasBufferedInput(getPanePanel(pane))"
                      :agent-status="getPanelAgentStatus(getPanePanel(pane))"
                      :collapse-messages-by-default="collapseMessagesByDefault"
                      :active="isPaneActive(pane)"
                      :confirm-data="getPanelConfirmData(getPanePanel(pane))"
                      :interaction="{ active: false }"
                      :resizeDirections="[]"
                      :panelStyle="{}"
                      @confirm="handlePanelConfirm(getPanePanel(pane))"
                      @cancel-confirm="handlePanelCancelConfirm(getPanePanel(pane))"
                      @activate="activateWorkspacePane(pane.id)"
                      @close-agent="closeAgentInPanel(getPanePanel(pane).id)"
                      @close-panel="setActivePaneView('file')"
                      @send="sendFromPanel(getPanePanel(pane))"
                      @complete="completeFromPanel(getPanePanel(pane))"
                      @open-completions="openCompletionsFromPanel(getPanePanel(pane))"
                      @input-change="handlePanelInputChange(getPanePanel(pane), $event)"
                      @keydown="handlePanelKeydown(getPanePanel(pane), $event)"
                      @paste="handlePanelPaste(getPanePanel(pane), $event)"
                      @show-buffer="openBufferPanel(getPanePanel(pane))"
                      @clear-buffer="clearBufferFromPanel(getPanePanel(pane))"
                      @set-output-list="setPanelOutputList(getPanePanel(pane), $event)"
                      @save-scroll-top="savePanelScrollTop(getPanePanel(pane), $event)"
                      @set-terminal-ref="(executionId, el, agentId) => setPanelTerminalRef(getPanePanel(pane), executionId, el, agentId)"
                      @show-toast="showToast"
                      @context-menu="onPanelContextMenu(getPanePanel(pane), $event)"
                      @open-diff-file="onOpenDiffFileFromMessage"
                      @file-link-context-menu="onFileLinkContextMenu"
                    />
                  </div>
                  <div v-else class="workspace-pane-placeholder" @click="activateWorkspacePane(pane.id)">
                    <div class="workspace-placeholder-icon" v-html="UI_ICONS.folderStack"></div>
                    <div class="workspace-placeholder-title">空会话区域</div>
                    <div class="workspace-placeholder-text">在左侧「Agent 列表」中点击一个 Agent，即可在此区域打开会话。</div>
                  </div>
                </template>
              </div>
            </template>
          </WorkspacePaneTree>
        </template>
        <!-- 右侧副侧边栏：与主侧边栏并存，可同时看 Agent 列表 + 目录树。
             只承载内置视图（agents/files/search/git/timers/orchestration），插件视图仍只在主侧栏。 -->
        <aside v-if="showWorkspaceSecondarySidebar && windowWidth > 768" class="workspace-sidebar workspace-sidebar-secondary" :style="{ width: workspaceSecondarySidebarWidth + 'px' }">
          <div class="workspace-sidebar-resize-handle workspace-sidebar-secondary-resize-handle" @mousedown="startWorkspaceSecondarySidebarResize($event)"></div>
          <div class="workspace-sidebar-header">
            <span class="workspace-sidebar-title">{{ workspaceSecondarySidebarTitle }}</span>
            <button class="icon-btn-small workspace-sidebar-close-desktop" tabindex="-1" @mousedown.prevent @click="closeWorkspaceSecondarySidebar" title="关闭副侧边栏">✕</button>
          </div>
              <div v-if="workspaceSecondarySidebarView === 'files'" class="workspace-sidebar-content">
                <div class="workspace-file-tree-panel">
                  <!-- 按节点打开任意目录（无需创建 Agent 即可浏览/编辑文件） -->
                  <button class="workspace-open-dir-btn" @click="openOpenDirDialog" title="选择节点与目录并打开">
                    <span class="workspace-open-dir-icon" v-html="UI_ICONS.folder"></span>
                    <span>打开目录</span>
                  </button>
                  <!-- 目录树浮动过滤框：焦点在目录树时输入字母自动弹出 -->
                  <div v-if="fileTreeFilter.visible" class="workspace-file-tree-filter">
                    <span class="workspace-file-tree-filter-icon" v-html="UI_ICONS.search"></span>
                    <input
                      class="workspace-file-tree-filter-input"
                      type="text"
                      :value="fileTreeFilter.query"
                      placeholder="按名称过滤文件/目录…"
                      @input="onFileTreeFilterInput($event.target.value)"
                      @keydown="handleFileTreeFilterKeydown"
                    />
                    <button class="workspace-file-tree-filter-clear" title="清除过滤 (Esc)" @mousedown.prevent @click="closeFileTreeFilter()">✕</button>
                  </div>
                  <!-- 活跃 Agent 节点列表 -->
                  <div
                    v-for="agent in activeAgents"
                    :key="agent.agent_id"
                    class="workspace-agent-node"
                    :class="{
                      'selected': selectedAgentId === agent.agent_id,
                      'waiting-input': isWaitingInput(agent)
                    }"
                  >
                    <div
                      class="tree-node-content agent-node-content"
                      @click.stop="toggleAgentExpanded(agent.agent_id)"
                    >
                      <span
                        class="tree-node-icon expand-arrow"
                        :class="{ expanded: expandedAgents.has(agent.agent_id) }"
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
                      <span class="agent-status" :class="getStatusClass(agent)">{{ getStatusClass(agent) === 'stopped' ? '⏹' : getStatusClass(agent) === 'running' ? '▶' : '⏸' }}</span>
                      <span class="agent-node-id">{{ getNodeDisplayName(agent.node_id) }}</span>
                    </div>
                    <!-- Agent 的文件树 -->
                    <div v-if="expandedAgents.has(agent.agent_id)" class="agent-file-tree">
                      <div
                        class="workspace-file-tree-root"
                        :class="{ 'drag-drop-target': fileTreeDropTargetPath === String(agent.working_dir || '').replace(/\/+$/, '') }"
                        @click.stop="ensureWorkspaceSidebarFileTree(agent)"
                        @contextmenu.prevent.stop="openFileTreeContextMenu(agent, null, $event)"
                        @dragover="handleFileTreeDragOver($event, agent.working_dir)"
                        @dragleave="handleFileTreeDragLeave(agent.working_dir)"
                        @drop="handleFileTreeDrop($event, agent.agent_id, agent.working_dir)"
                      >
                        {{ getWorkingDirDisplay(agent.working_dir) }}
                      </div>
                      <div v-if="!(fileTreeState.get(agent.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                        当前工作目录下暂无可显示内容
                      </div>
                      <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="agent.agent_id" @keydown="handleFileTreeKeydown($event, agent.agent_id)">
                        <div
                          v-for="visibleNode in getFilteredFileTreeNodes(agent.agent_id)"
                          :key="visibleNode.node.path"
                          class="tree-node workspace-tree-node"
                          :data-node-path="visibleNode.node.path"
                        >
                          <div
                            class="tree-node-content"
                            :class="{
                              'keyboard-selected': fileTreeSelectedAgentId === agent.agent_id && fileTreeSelectedPath === visibleNode.node.path,
                              'filter-match': !!visibleNode.filtered,
                              'drag-drop-target': visibleNode.node.type === 'directory' && fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                            }"
                            :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                            draggable="true"
                            @click.stop="selectFileTreeNode(agent.agent_id, visibleNode.node); handleFileTreeNodeClick(agent.agent_id, visibleNode.node)"
                            @contextmenu.prevent.stop="openFileTreeContextMenu(agent, visibleNode.node, $event)"
                            @dragstart="handleFileTreeDragStart($event, agent.agent_id, visibleNode.node)"
                            @dragend="handleFileTreeDragEnd"
                            @dragover="visibleNode.node.type === 'directory' && handleFileTreeDragOver($event, visibleNode.node.path)"
                            @dragleave="visibleNode.node.type === 'directory' && handleFileTreeDragLeave(visibleNode.node.path)"
                            @drop="visibleNode.node.type === 'directory' && handleFileTreeDrop($event, agent.agent_id, visibleNode.node.path)"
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
                              v-html="getFileTypeIcon(visibleNode.node)"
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
                    v-for="session in virtualWorkspaceSessions"
                    :key="session.agent_id"
                    class="workspace-agent-node virtual-dir"
                  >
                    <div class="tree-node-content agent-node-content" @click.stop="toggleAgentExpanded(session.agent_id)">
                      <span
                        class="tree-node-icon expand-arrow"
                        :class="{ expanded: expandedAgents.has(session.agent_id) }"
                      >▶</span>
                      <span class="tree-node-icon agent-icon" v-html="UI_ICONS.monitor"></span>
                      <span class="tree-node-text agent-name">{{ session.agent.name }}</span>
                      <span class="agent-node-id">{{ getWorkingDirDisplay(session.agent.working_dir) }}</span>
                      <button
                        class="agent-node-remove"
                        title="移除该目录"
                        @click.stop="removeWorkspaceDir(session.agent_id)"
                      >✕</button>
                    </div>
                    <div v-if="expandedAgents.has(session.agent_id)" class="agent-file-tree">
                      <div class="workspace-file-tree-root"
                        :class="{ 'drag-drop-target': fileTreeDropTargetPath === String(session.agent.working_dir || '').replace(/\/+$/, '') }"
                        @click.stop="ensureWorkspaceSidebarFileTree(session.agent)" @contextmenu.prevent.stop="openFileTreeContextMenu(session.agent, null, $event)"
                        @dragover="handleFileTreeDragOver($event, session.agent.working_dir)"
                        @dragleave="handleFileTreeDragLeave(session.agent.working_dir)"
                        @drop="handleFileTreeDrop($event, session.agent_id, session.agent.working_dir)">
                        {{ getWorkingDirDisplay(session.agent.working_dir) }}
                      </div>
                      <div v-if="!(fileTreeState.get(session.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                        当前工作目录下暂无可显示内容
                      </div>
                      <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="session.agent_id" @keydown="handleFileTreeKeydown($event, session.agent_id)">
                        <div
                          v-for="visibleNode in getFilteredFileTreeNodes(session.agent_id)"
                          :key="visibleNode.node.path"
                          class="tree-node workspace-tree-node"
                          :data-node-path="visibleNode.node.path"
                        >
                          <div
                            class="tree-node-content"
                            :class="{
                              'keyboard-selected': fileTreeSelectedAgentId === session.agent_id && fileTreeSelectedPath === visibleNode.node.path,
                              'filter-match': !!visibleNode.filtered,
                              'drag-drop-target': visibleNode.node.type === 'directory' && fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                            }"
                            :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                            draggable="true"
                            @click.stop="selectFileTreeNode(session.agent_id, visibleNode.node); handleFileTreeNodeClick(session.agent_id, visibleNode.node)"
                            @contextmenu.prevent.stop="openFileTreeContextMenu(session.agent, visibleNode.node, $event)"
                            @dragstart="handleFileTreeDragStart($event, session.agent_id, visibleNode.node)"
                            @dragend="handleFileTreeDragEnd"
                            @dragover="visibleNode.node.type === 'directory' && handleFileTreeDragOver($event, visibleNode.node.path)"
                            @dragleave="visibleNode.node.type === 'directory' && handleFileTreeDragLeave(visibleNode.node.path)"
                            @drop="visibleNode.node.type === 'directory' && handleFileTreeDrop($event, session.agent_id, visibleNode.node.path)"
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
                              v-html="getFileTypeIcon(visibleNode.node)"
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
                  <template v-for="(agents, nodeId) in stoppedAgentsByNode" :key="nodeId">
                    <div class="stopped-agents-group">
                      <div
                        class="stopped-agents-header"
                        @click="toggleStoppedNodeCollapse(nodeId)"
                      >
                        <span class="expand-arrow" :class="{ expanded: !isStoppedNodeCollapsed(nodeId) }">▶</span>
                        <span class="stopped-agents-title">{{ getNodeDisplayName(nodeId) }}已停止的Agent ({{ agents.length }})</span>
                      </div>
                      <div v-if="!isStoppedNodeCollapsed(nodeId)" class="stopped-agents-list">
                        <div
                          v-for="agent in agents"
                          :key="agent.agent_id"
                          class="workspace-agent-node stopped"
                          :class="{ 'selected': selectedAgentId === agent.agent_id }"
                        >
                          <div
                            class="tree-node-content agent-node-content"
                            @click.stop="toggleAgentExpanded(agent.agent_id)"
                          >
                            <span
                              class="tree-node-icon expand-arrow"
                              :class="{ expanded: expandedAgents.has(agent.agent_id) }"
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
                            <span class="agent-status" :class="getStatusClass(agent)">{{ getStatusClass(agent) === 'stopped' ? '⏹' : getStatusClass(agent) === 'running' ? '▶' : '⏸' }}</span>
                            <span class="agent-node-id">{{ getNodeDisplayName(agent.node_id) }}</span>
                          </div>
                          <!-- Agent 的文件树 -->
                          <div v-if="expandedAgents.has(agent.agent_id)" class="agent-file-tree">
                            <div
                              class="workspace-file-tree-root"
                              :class="{ 'drag-drop-target': fileTreeDropTargetPath === String(agent.working_dir || '').replace(/\/+$/, '') }"
                              @click.stop="ensureWorkspaceSidebarFileTree(agent)"
                              @contextmenu.prevent.stop="openFileTreeContextMenu(agent, null, $event)"
                              @dragover="handleFileTreeDragOver($event, agent.working_dir)"
                              @dragleave="handleFileTreeDragLeave(agent.working_dir)"
                              @drop="handleFileTreeDrop($event, agent.agent_id, agent.working_dir)"
                            >
                              {{ getWorkingDirDisplay(agent.working_dir) }}
                            </div>
                            <div v-if="!(fileTreeState.get(agent.agent_id)?.length > 0)" class="workspace-file-tree-empty">
                              当前工作目录下暂无可显示内容
                            </div>
                            <div v-else class="workspace-file-tree-list" tabindex="0" :data-agent-id="agent.agent_id" @keydown="handleFileTreeKeydown($event, agent.agent_id)">
                              <div
                                v-for="visibleNode in getFilteredFileTreeNodes(agent.agent_id)"
                                :key="visibleNode.node.path"
                                class="tree-node workspace-tree-node"
                                :data-node-path="visibleNode.node.path"
                              >
                                <div
                                  class="tree-node-content"
                                  :class="{
                                    'keyboard-selected': fileTreeSelectedAgentId === agent.agent_id && fileTreeSelectedPath === visibleNode.node.path,
                                    'filter-match': !!visibleNode.filtered,
                                    'drag-drop-target': visibleNode.node.type === 'directory' && fileTreeDropTargetPath === String(visibleNode.node.path).replace(/\/+$/, '')
                                  }"
                                  :style="{ paddingLeft: `${6 + visibleNode.depth * 16}px` }"
                                  draggable="true"
                                  @click.stop="selectFileTreeNode(agent.agent_id, visibleNode.node); handleFileTreeNodeClick(agent.agent_id, visibleNode.node)"
                                  @contextmenu.prevent.stop="openFileTreeContextMenu(agent, visibleNode.node, $event)"
                                  @dragstart="handleFileTreeDragStart($event, agent.agent_id, visibleNode.node)"
                                  @dragend="handleFileTreeDragEnd"
                                  @dragover="visibleNode.node.type === 'directory' && handleFileTreeDragOver($event, visibleNode.node.path)"
                                  @dragleave="visibleNode.node.type === 'directory' && handleFileTreeDragLeave(visibleNode.node.path)"
                                  @drop="visibleNode.node.type === 'directory' && handleFileTreeDrop($event, agent.agent_id, visibleNode.node.path)"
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
                                    v-html="getFileTypeIcon(visibleNode.node)"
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
                  <div v-if="agentList.length === 0 && virtualWorkspaceSessions.length === 0" class="workspace-file-tree-empty">
                    暂无 Agent，请先创建 Agent，或点击上方「打开目录」
                  </div>
                </div>
              </div>
              <div v-else-if="workspaceSecondarySidebarView === 'search'" class="workspace-sidebar-content">
                <div class="workspace-global-search-panel">
                  <select
                    v-if="activeAgents.length"
                    class="workspace-sidebar-agent-select"
                    :value="effectiveGlobalSearchAgentId || ''"
                    title="选择搜索的 Agent"
                    @change="globalSearchAgentId = $event.target.value"
                  >
                    <option value="" disabled>选择 Agent</option>
                    <option v-for="agent in activeAgents" :key="agent.agent_id" :value="agent.agent_id">
                      {{ agent.name || agent.agent_id }}
                    </option>
                  </select>
                  <div class="workspace-global-search-mode-tabs">
                    <button
                      class="workspace-global-search-mode-tab"
                      :class="{ active: globalSearchMode === 'content' }"
                      :disabled="globalSearchLoading"
                      @click="setGlobalSearchMode('content')"
                    >内容</button>
                    <button
                      class="workspace-global-search-mode-tab"
                      :class="{ active: globalSearchMode === 'filename' }"
                      :disabled="globalSearchLoading"
                      @click="setGlobalSearchMode('filename')"
                    >文件名</button>
                  </div>
                  <input
                    v-model="globalSearchQuery"
                    class="workspace-global-search-input"
                    type="text"
                    :placeholder="globalSearchMode === 'filename' ? '按文件名模糊搜索...' : '全局搜索文件内容...'"
                    :disabled="globalSearchLoading || !effectiveGlobalSearchAgentId"
                    @keydown.enter.prevent="runGlobalSearch"
                  >
                  <input
                    v-model="globalSearchFileGlob"
                    class="workspace-global-search-input workspace-global-search-glob-input"
                    type="text"
                    placeholder="文件过滤，如 *.py,!tests/**"
                    :disabled="globalSearchLoading || !effectiveGlobalSearchAgentId"
                    @keydown.enter.prevent="runGlobalSearch"
                  >
                  <div class="workspace-global-search-toolbar">
                    <label class="workspace-global-search-toggle">
                      <input v-model="globalSearchCaseSensitive" type="checkbox">
                      <span>区分大小写</span>
                    </label>
                    <label v-if="globalSearchMode === 'content'" class="workspace-global-search-toggle">
                      <input v-model="globalSearchWholeWord" type="checkbox">
                      <span>全词匹配</span>
                    </label>
                    <div class="workspace-global-search-actions">
                      <button class="icon-btn workspace-global-search-btn" @click="runGlobalSearch" :disabled="globalSearchLoading || !effectiveGlobalSearchAgentId || !globalSearchQuery.trim()" :title="globalSearchMode === 'filename' ? '文件名搜索' : '全局搜索'" v-html="UI_ICONS.search"></button>
                      <button class="icon-btn workspace-global-search-btn" @click="clearGlobalSearch" :disabled="globalSearchLoading" title="清空搜索">✕</button>
                    </div>
                  </div>
                </div>
                <div class="workspace-global-search-results">
                  <div class="workspace-global-search-summary">
                    <span v-if="globalSearchLoading">搜索中...</span>
                    <span v-else-if="globalSearchError" class="error">{{ globalSearchError }}</span>
                    <span v-else-if="globalSearchExecuted && globalSearchMode === 'filename'">找到 {{ fileSearchResults.length }} 个文件（共扫描 {{ globalSearchTotalFiles }} 个）</span>
                    <span v-else-if="globalSearchExecuted">找到 {{ globalSearchTotalMatches }} 处匹配，分布在 {{ globalSearchTotalFiles }} 个文件</span>
                    <span v-else>{{ globalSearchMode === 'filename' ? '输入关键词并回车，可按文件名模糊搜索' : '输入关键词并回车，可在当前 Agent 工作目录中全局搜索' }}</span>
                  </div>
                  <template v-if="globalSearchMode === 'filename'">
                    <div v-if="!globalSearchLoading && globalSearchExecuted && fileSearchResults.length === 0 && !globalSearchError" class="workspace-global-search-empty">
                      未找到匹配文件
                    </div>
                    <button
                      v-for="result in fileSearchResults"
                      :key="result.file_path"
                      class="workspace-global-search-file-result"
                      @click="openFileSearchResult(result.file_path)"
                    >
                      <span class="workspace-global-search-file-result-name">{{ result.name }}</span>
                      <span class="workspace-global-search-file-result-path">{{ result.file_path }}</span>
                    </button>
                  </template>
                  <template v-else>
                    <div v-if="!globalSearchLoading && globalSearchExecuted && globalSearchResults.length === 0 && !globalSearchError" class="workspace-global-search-empty">
                      未找到匹配结果
                    </div>
                    <div v-for="result in globalSearchResults" :key="result.file_path" class="workspace-global-search-file-group">
                      <div class="workspace-global-search-file-path" @click="openWorkspaceFile(resolveAgentRelativePath(result.file_path, effectiveGlobalSearchAgentId.value))">
                        {{ result.file_path }}
                        <span class="workspace-global-search-file-count">({{ result.matches.length }})</span>
                      </div>
                      <button
                        v-for="match in result.matches"
                        :key="`${result.file_path}:${match.line_number}:${match.match_start}`"
                        class="workspace-global-search-match"
                        @click="openGlobalSearchResult(result.file_path, match.line_number, match.match_start, match.match_end)"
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
              <div v-else-if="workspaceSecondarySidebarView === 'timers'" class="workspace-sidebar-content">
                <ManageSidebar
                  :timers="manageTimers"
                  :getNodeDisplayName="getNodeDisplayName"
                  @delete-timer="deleteTimer"
                />
              </div>
              <div v-else-if="workspaceSecondarySidebarView === 'orchestration'" class="workspace-sidebar-content workspace-sidebar-orchestration">
                <OrchestrationView
                  :pipelines="pipelineList"
                  :activeId="activePipelineId"
                  mode="compact"
                  :fetchFileContent="fetchPipelineFile"
                  @select="selectPipeline"
                  @jump-agent="onOrchestrationJumpAgent"
                  @expand="openOrchestrationOverlay"
                  @remove="removePipeline"
                  @approve="handleApproval('approve', $event)"
                  @reject="handleApproval('reject', $event)"
                  @retry="handleApproval('retry', $event)"
                />
              </div>
              <div v-else class="workspace-sidebar-content">
                <div class="workspace-git-panel">
                  <select
                    v-if="activeAgents.length"
                    class="workspace-sidebar-agent-select"
                    :value="effectiveGitAgentId || ''"
                    title="选择 Git 的 Agent；选「跟随当前会话」则随编辑器会话联动"
                    @change="onGitAgentChange($event.target.value)"
                  >
                    <option value="">跟随当前会话</option>
                    <option v-for="agent in activeAgents" :key="agent.agent_id" :value="agent.agent_id">
                      {{ agent.name || agent.agent_id }}
                    </option>
                  </select>
                  <!-- Git 管理目录：默认 Agent 根目录，也可指定任意 Git 目录（复用「打开目录」选择） -->
                  <div class="workspace-git-dir-row">
                    <button class="workspace-open-dir-btn workspace-git-dir-btn" @click="openGitDirDialog" title="选择节点与目录作为 Git 管理目标">
                      <span class="workspace-open-dir-icon" v-html="UI_ICONS.folder"></span>
                      <span>选择 Git 目录</span>
                    </button>
                    <div v-if="gitCustomDir" class="workspace-git-dir-current" :title="gitCustomDir.path">
                      <span class="workspace-git-dir-label">目录</span>
                      <span class="workspace-git-dir-path">{{ gitCustomDir.path }}</span>
                      <button class="icon-btn-small" @click="clearGitCustomDir" title="清除自定义目录，回到 Agent 根目录">✕</button>
                    </div>
                  </div>
                  <div class="workspace-git-toolbar">
                    <span class="workspace-git-branch" :title="gitCurrentBranch || '未知分支'">
                      <svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M9.5 3.25a2.25 2.25 0 1 1 3 2.122V6A2.5 2.5 0 0 1 10 8.5H6a1 1 0 0 0-1 1v1.128a2.251 2.251 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.5 0v1.836A2.492 2.492 0 0 1 6 7h4a1 1 0 0 0 1-1v-.628A2.25 2.25 0 0 1 9.5 3.25Zm-6 0a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Zm8.25-.75a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM4.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z"/></svg>
                      <span class="workspace-git-branch-name">{{ gitCurrentBranch || '无分支' }}</span>
                    </span>
                    <div class="workspace-git-toolbar-actions">
                      <template v-if="gitRangeSelectMode">
                        <span class="workspace-git-range-count" :title="'已选 ' + gitSelectedCommits.size + ' 个提交'">已选 {{ gitSelectedCommits.size }}</span>
                        <button class="icon-btn-small" @click="downloadGitPatch" :disabled="!gitSelectedCommits.size || gitPatchLoading" title="下载补丁（1 个为 .patch，多个为 .tar.gz）">⬇</button>
                        <button class="icon-btn-small" @click="exitGitRangeSelect" title="退出范围选择">✕</button>
                      </template>
                      <template v-else>
                        <button class="icon-btn-small" @click="commitGitChanges" title="提交（压缩 CheckPoint 并生成正式提交）">✔</button>
                        <button class="icon-btn-small" @click="viewGitTargetDiff" title="查看变更（当前 Git 目标 Agent 的 diff）">⇄</button>
                        <button class="icon-btn-small" @click="enterGitRangeSelect" title="选择范围生成下载补丁">☑</button>
                        <button class="icon-btn-small" @click="refreshGitView" :disabled="gitLogLoading" title="刷新">⟳</button>
                      </template>
                    </div>
                  </div>
                  <div class="workspace-git-summary">
                    <span v-if="gitLogLoading && !gitLog.length">加载中...</span>
                    <span v-else-if="gitLogError" class="error">{{ gitLogError }}</span>
                    <span v-else>{{ gitLogTotal !== null ? gitLogTotal : gitLog.length }} 个提交<span v-if="gitBranches.length"> · {{ gitBranches.length }} 分支</span><span v-if="gitTags.length"> · {{ gitTags.length }} 标签</span></span>
                  </div>
                  <div class="workspace-git-commit-list">
                    <template v-for="commit in gitLog" :key="commit.hash">
                      <div
                        class="workspace-git-commit"
                        :class="{ selected: gitSelectedCommit === commit.hash, 'range-selected': gitRangeSelectMode && gitSelectedCommits.has(commit.hash) }"
                        @click="gitRangeSelectMode ? toggleGitRangeSelect(commit) : toggleGitCommitDetail(commit)"
                        @contextmenu.prevent.stop="openGitCommitContextMenu(commit, $event)"
                      >
                        <div class="workspace-git-graph">
                          <svg viewBox="0 0 20 40" width="20" height="40" aria-hidden="true">
                            <line x1="10" y1="0" x2="10" y2="40" stroke="currentColor" stroke-width="1.5" class="git-graph-line" />
                            <circle cx="10" cy="20" :r="commit.parents && commit.parents.length > 1 ? 5 : 4" class="git-graph-dot" :class="{ 'git-graph-merge': commit.parents && commit.parents.length > 1 }" />
                          </svg>
                        </div>
                        <div class="workspace-git-commit-body">
                          <div class="workspace-git-commit-subject" :title="formatGitCommitTooltip(commit)">{{ commit.subject }}</div>
                          <div class="workspace-git-commit-meta">
                            <span class="workspace-git-refs" v-if="commit.refs && commit.refs.length">
                              <span v-for="ref in commit.refs" :key="ref" class="git-ref" :class="gitRefClass(ref)">{{ ref }}</span>
                            </span>
                            <span class="workspace-git-author">{{ commit.author }}</span>
                            <span class="workspace-git-hash">{{ shortGitHash(commit.hash) }}</span>
                            <span class="workspace-git-time">{{ formatGitRelativeTime(commit.date) }}</span>
                            <button
                              v-if="windowWidth < 768"
                              class="workspace-git-detail-btn"
                              title="查看完整 commit 信息"
                              @click.stop="showGitCommitInfoModal(commit)"
                            >详情</button>
                          </div>
                          <div v-if="gitSelectedCommit === commit.hash" class="workspace-git-commit-detail" @click.stop>
                            <div v-if="gitCommitDetailLoading" class="workspace-git-detail-empty">加载文件列表...</div>
                            <div v-else-if="!gitCommitFiles.length" class="workspace-git-detail-empty">无文件变更</div>
                            <template v-else>
                              <div class="workspace-git-detail-summary">共 {{ gitCommitFiles.length }} 个文件变更</div>
                              <button
                                v-for="file in gitCommitFiles"
                                :key="file.path"
                                class="workspace-git-file"
                                :class="{ active: gitSelectedFile === file.path }"
                                @click="viewGitFileDiff(commit.hash, file.path)"
                              >
                                <span class="workspace-git-file-status" :class="'git-status-' + gitFileStatus(file)">{{ gitFileStatus(file) }}</span>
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
                    <div v-if="!gitLogLoading && !gitLogError && !gitLog.length" class="workspace-git-empty">暂无提交记录</div>
                    <button
                      v-if="gitLogHasMore && !gitLogLoading"
                      class="workspace-git-load-more"
                      @click="fetchGitLog(true)"
                    >加载更多</button>
                  </div>
                </div>
              </div>
        </aside>
      </WorkspacePanel>

      <!-- 空状态：无任何可见 Panel 时的宠物大厅（所有 Agent 的迷你宠物自由游动） -->
      <div v-if="hasNoPanel" class="empty-stage">
        <PetLobby
          ref="petLobbyRef"
          :agents="agentList"
          :agentsLoaded="agentListLoaded"
          :nodes="availableNodeOptions"
          :getStatusClass="getStatusClass"
          :getInputState="getLobbyInputState"
          :getLatestOutput="getLobbyLatestOutput"
          :historyNav="onLobbyHistoryNav"
          :getNodeDisplayName="getNodeDisplayName"
          :getWorkingDirDisplay="getWorkingDirDisplay"
          :gatewayAddress="gatewayAddressDisplay"
          :connectionStatus="connectionStatus"
          :connectionLabel="connectionLabel"
          :currentUserName="auth.userInfo?.display_name || auth.userInfo?.username || ''"
          :downloadExtension="downloadBrowserExtension"
          :checkExtensionVersion="fetchBrowserExtensionVersion"
          :checkDaemonSessions="fetchDaemonSessions"
          :checkExtensionSessions="fetchBrowserExtensionSessions"
          :localDaemonOnline="localDaemonOnline"
          :contextActions="lobbyContextActions"
          :agentGroups="agentGroups"
          @selectAgent="onLobbySelectAgent"
          @sendInput="sendLobbyInput"
          @complete="onLobbyComplete"
          @openCompletions="onLobbyOpenCompletions"
          @activePetChange="lobbyActiveAgentId = $event"
          @activeNodeChange="lobbyActiveNodeId = $event"
          @createAgentOnNode="onLobbyCreateAgentOnNode"
          @openOnboarding="(tourId) => startOnboarding(tourId || 'welcome')"
          @contextAgent="onLobbyContextAgent"
          @contextRun="onLobbyContextRun"
          @nodeContextRun="onLobbyNodeContextRun"
          @renameNode="onLobbyRenameNode"
          @addAgentToGroup="onLobbyAddAgentToGroup"
          @removeAgentFromGroup="onLobbyRemoveAgentFromGroup"
        />
      </div>
    </main>

    <!-- 确认对话框（弹出式）：Teleport 到 body，避免被 .app 的 isolation 层叠上下文困住，确保高于其他弹窗 -->
    <Teleport to="body">
      <ConfirmDialog
        :visible="!!confirmDialog"
        :message="confirmDialog?.message || ''"
        :defaultConfirm="confirmDialog?.defaultConfirm ?? true"
        @confirm="handleConfirmDialogConfirm"
        @cancel="handleConfirmDialogCancel"
      />
    </Teleport>

    <!-- 底部输入区 -->

    </div> <!-- 结束 main-content-wrapper -->

    <!-- 缓存管理弹窗 -->
    <BufferPanel
      :visible="showBufferPanel"
      :hasBufferedInput="hasBufferedInput"
      :editText="bufferEditText"
      @update:editText="bufferEditText = $event"
      @close="showBufferPanel = false"
      @load="loadBufferToInput"
      @clear="clearBuffer"
      @save="saveBufferEdit"
    />

    <!-- 补全列表弹窗 -->
    <CompletionsModal
      ref="completionsModalRef"
      :visible="showCompletions"
      :searchText="completionSearch"
      :filteredCompletions="filteredCompletions"
      :selectedIndex="selectedIndex"
      @update:searchText="completionSearch = $event"
      @close="closeCompletionsWithoutSelect()"
      @select="(item) => insertCompletion(item, completionAgentId)"
      @keydown="handleCompletionKeydown"
    />

    <!-- 创建 Agent 弹窗 -->
    <CreateAgentModal
      :visible="showCreateAgentModal"
      :nodeOptions="filteredNodeOptionsForCreateAgent"
      :nodeId="newAgentNodeId"
      @update:nodeId="newAgentNodeId = $event"
      :agentType="newAgentType"
      @update:agentType="newAgentType = $event"
      :agentName="newAgentName"
      @update:agentName="newAgentName = $event"
      :modelGroups="modelGroups"
      :modelGroup="newAgentModelGroup"
      @update:modelGroup="newAgentModelGroup = $event"
      :workDir="newAgentDir"
      @update:workDir="newAgentDir = $event"
      :codeAgentWorktree="newCodeAgentWorktree"
      @update:codeAgentWorktree="newCodeAgentWorktree = $event"
      :quickMode="newAgentQuickMode"
      @update:quickMode="newAgentQuickMode = $event"
      :restoreSession="newAgentRestoreSession"
      @update:restoreSession="newAgentRestoreSession = $event"
      :noInteractionMode="newAgentNoInteractionMode"
      @update:noInteractionMode="newAgentNoInteractionMode = $event"
      :taskDescription="newAgentTaskDescription"
      @update:taskDescription="newAgentTaskDescription = $event"
      :proxyNode="newAgentProxyNode"
      @update:proxyNode="newAgentProxyNode = $event"
      :formatNodeLabel="formatNodeOptionLabel"
      :noNodeAccess="userAccessibleNodes !== null && userAccessibleNodes.length === 0"
      :createError="newAgentCreateError"
      :accessAclRead="newAgentAccessAclRead"
      @update:accessAclRead="newAgentAccessAclRead = $event"
      :accessAclInteract="newAgentAccessAclInteract"
      :userOptions="availableUserOptions.filter(u => !u.is_admin && u.user_id !== auth.userInfo?.user_id)"
      :recentWorkDirs="recentWorkDirs"
      :currentNodeId="newAgentNodeId"
      :dirDialogOpen="showDirDialog"
      @cancel="closeCreateAgentModal"
      @create="createAgentFromModal"
      @selectDir="openDirDialog"
    />

    <!-- 一句话创建 Agent 弹窗 -->
    <QuickCreateAgentModal
      :visible="showQuickCreateAgentModal"
      :loading="quickCreateAgentLoading"
      :error="quickCreateAgentError"
      @close="showQuickCreateAgentModal = false"
      @submit="submitQuickCreateAgent"
      @open-full="openFullCreateAgentFromQuick"
    />

    <!-- 重命名 Agent 弹窗 -->
    <RenameAgentModal
      :visible="showRenameAgentModal"
      :name="renameAgentName"
      @update:name="renameAgentName = $event"
      @cancel="showRenameAgentModal = false"
      @confirm="confirmRename"
    />

    <!-- 通用输入弹窗（如新建文件/文件夹命名） -->
    <InputPromptModal
      :visible="inputPrompt.visible"
      :title="inputPrompt.title"
      :label="inputPrompt.label"
      :placeholder="inputPrompt.placeholder"
      :model-value="inputPrompt.value"
      :error="inputPrompt.error"
      @update:model-value="inputPrompt.value = $event"
      @cancel="cancelInputPrompt"
      @confirm="confirmInputPrompt"
    />

    <!-- Agent ACL编辑弹窗 -->
    <div v-if="showEditAccessModal" class="modal-overlay" @click.self="showEditAccessModal = false">
      <div class="modal-content" style="max-width: 480px;">
        <h3>权限管理 - {{ editingAccessAgent?.name || editingAccessAgent?.agent_id }}</h3>
        <div class="form-group">
          <label>可查看用户 (read)</label>
          <div class="acl-user-list">
            <label v-for="user in filteredUserOptionsForAcl" :key="user.user_id" class="checkbox-label">
              <input type="checkbox" :value="user.user_id" v-model="editAccessRead" />
              {{ user.display_name || user.user_id }}
            </label>
            <div v-if="filteredUserOptionsForAcl.length === 0" class="form-help">暂无可选用户</div>
          </div>
        </div>
        <div class="form-group">
          <label>可交互用户 (interact)</label>
          <div class="acl-user-list">
            <label v-for="user in filteredUserOptionsForAcl" :key="user.user_id" class="checkbox-label">
              <input type="checkbox" :value="user.user_id" v-model="editAccessInteract" />
              {{ user.display_name || user.user_id }}
            </label>
            <div v-if="filteredUserOptionsForAcl.length === 0" class="form-help">暂无可选用户</div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="btn secondary" @click="showEditAccessModal = false">取消</button>
          <button class="btn primary" @click="saveAgentAccess">保存</button>
        </div>
      </div>
    </div>

    <!-- 终端分享弹窗：owner 分享终端给其他用户（只读 read / 可交互 interact） -->
    <div v-if="showTerminalShareModal" class="modal-overlay" @click.self="showTerminalShareModal = false">
      <div class="modal-content" style="max-width: 480px;">
        <h3>分享终端</h3>
        <div class="form-group">
          <label>可查看用户 (read)</label>
          <div class="acl-user-list">
            <label v-for="user in filteredUserOptionsForTerminalShare" :key="user.user_id" class="checkbox-label">
              <input type="checkbox" :value="user.user_id" v-model="terminalShareRead" />
              {{ user.display_name || user.user_id }}
            </label>
            <div v-if="filteredUserOptionsForTerminalShare.length === 0" class="form-help">暂无可选用户</div>
          </div>
        </div>
        <div class="form-group">
          <label>可交互用户 (interact)</label>
          <div class="acl-user-list">
            <label v-for="user in filteredUserOptionsForTerminalShare" :key="user.user_id" class="checkbox-label">
              <input type="checkbox" :value="user.user_id" v-model="terminalShareInteract" />
              {{ user.display_name || user.user_id }}
            </label>
            <div v-if="filteredUserOptionsForTerminalShare.length === 0" class="form-help">暂无可选用户</div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="btn secondary" @click="showTerminalShareModal = false">取消</button>
          <button class="btn primary" @click="saveTerminalShare">保存</button>
        </div>
      </div>
    </div>

    <!-- 目录选择对话框 -->
    <DirectoryDialog
      ref="dirDialogRef"
      :class="{ 'dir-dialog-above-orchestrate': dirDialogContext === 'orchestrate' }"
      :visible="showDirDialog"
      :currentPath="currentDirPath"
      :selectedDir="selectedDir"
      :searchText="dirSearchText"
      :filteredDirs="filteredDirList"
      @update:searchText="dirSearchText = $event"
      @cancel="cancelDirDialog"
      @confirm="confirmDirectory"
      @refresh="fetchDirectories"
      @go-parent="goToParentDir"
      @select="selectDirectory"
      @enter="enterDirectory"
      @search-keydown="handleDirSearchKeydown"
    />
    <!-- 目录树：按节点打开目录（无需创建 Agent） -->
    <!-- 单弹窗布局：上方选节点 + 路径，下方内嵌目录筛选（复用创建 Agent 的 DirectoryDialog 逻辑） -->
    <div v-if="showOpenDirDialog" class="open-dir-overlay" @click.self="closeOpenDirDialog">
      <div class="open-dir-modal">
        <div class="open-dir-header">
          <h2>{{ openDirSource === 'git' ? '选择 Git 目录' : (openDirSource === 'plugin' ? '选择目录' : '打开目录') }}</h2>
          <button class="open-dir-close" @click="closeOpenDirDialog">×</button>
        </div>
        <div class="open-dir-body">
          <label class="open-dir-label">节点</label>
          <select
            class="open-dir-node-select"
            :value="openDirNodeId"
            @change="onOpenDirNodeChange($event.target.value)"
          >
            <option v-if="!filteredNodeOptionsForCreateAgent.length" value="" disabled>暂无可用节点</option>
            <option v-for="node in filteredNodeOptionsForCreateAgent" :key="node.node_id" :value="node.node_id">
              {{ getNodeDisplayName(node.node_id) }}
            </option>
          </select>
          <label class="open-dir-label">目录路径</label>
          <input
            ref="openDirInput"
            v-model="openDirPath"
            class="open-dir-path-input"
            type="text"
            placeholder="绝对路径，如 /home/user/project；也可在下方浏览选择"
            @keydown.enter.prevent="confirmOpenDir"
          >
          <!-- 目录筛选：内嵌 DirectoryDialog（与创建 Agent 的目录选择逻辑完全一致） -->
          <div class="open-dir-browse-wrap">
            <DirectoryDialog
              ref="openDirDialogRef"
              embedded
              :visible="showOpenDirDialog"
              :currentPath="currentDirPath"
              :selectedDir="selectedDir"
              :searchText="dirSearchText"
              :filteredDirs="filteredDirList"
              @update:searchText="dirSearchText = $event"
              @refresh="fetchDirectories"
              @go-parent="goToParentDir"
              @select="onOpenDirSelect"
              @enter="enterDirectory"
              @search-keydown="handleDirSearchKeydown"
            />
          </div>
        </div>
        <div class="open-dir-actions">
          <button class="btn secondary" @click="closeOpenDirDialog">取消</button>
          <button class="btn primary" @click="confirmOpenDir">{{ openDirSource === 'git' ? '确定' : (openDirSource === 'plugin' ? '选择' : '打开') }}</button>
        </div>
      </div>
    </div>
    <!-- 连接弹窗 -->
    <ConnectModal
      :visible="showConnectModal"
      :connecting="connecting"
      :errorMessage="connectErrorMessage"
      :gatewayUrl="gatewayUrl"
      :password="auth.password"
      :username="username"
      @update:gatewayUrl="gatewayUrl = $event"
      @update:password="auth.password = $event"
      @update:username="username = $event"
      @connect="connect"
    />

    <!-- 设置弹窗 -->
    <SettingsModal
      :visible="showSettingsModal"
      :autoLoginEnabled="autoLoginEnabled"
      :notifyOnExit="notifyOnExit"
      :notifyOnInput="notifyOnInput"
      :historyStorage="historyStorage"
      :socket="socket"
      :auth="auth"
      :fetchWithAuth="fetchWithAuth"
      :getToken="getAuthToken"
      :gatewayUrl="gatewayUrl"
      :getHttpProtocol="getHttpProtocol"
      :showToast="showToast"
      :nodeOptions="availableNodeOptions"
      :nodeDisplayNames="nodeDisplayNames"
      :hideWorkingDir="hideWorkingDir"
      :autoInstallBrowserExt="autoInstallBrowserExt"
      :collapseMessagesByDefault="collapseMessagesByDefault"
      :terminalName="terminalName"
      :daemonPort="daemonPort"
      :wallpaperUrl="wallpaperUrl"
      :uiOpacity="uiOpacity"
      :themeColor="themeColor"
      :themeColorPresets="THEME_COLOR_PRESETS"
      :defaultThemeColor="DEFAULT_THEME_COLOR"
      @update:visible="showSettingsModal = $event"
      @update:autoLoginEnabled="autoLoginEnabled = $event"
      @saveAutoLoginSetting="saveAutoLoginSetting"
      @update:notifyOnExit="notifyOnExit = $event"
      @update:notifyOnInput="notifyOnInput = $event"
      @saveNotifySettings="saveNotifySettings"
      @saveNodeDisplayNames="saveNodeDisplayNames"
      @update:hideWorkingDir="hideWorkingDir = $event"
      @saveHideWorkingDirSetting="saveHideWorkingDirSetting"
      @update:autoInstallBrowserExt="autoInstallBrowserExt = $event"
      @saveAutoInstallBrowserExtSetting="saveAutoInstallBrowserExtSetting"
      @update:collapseMessagesByDefault="collapseMessagesByDefault = $event"
      @saveCollapseMessagesByDefaultSetting="saveCollapseMessagesByDefaultSetting"
      @update:terminalName="terminalName = $event"
      @saveTerminalNameSetting="saveTerminalNameSetting"
      @update:daemonPort="daemonPort = $event"
      @saveDaemonPortSetting="saveDaemonPortSetting"
      @saveWallpaperSetting="saveWallpaperSetting"
      @update:uiOpacity="uiOpacity = $event"
      @saveUiOpacitySetting="saveUiOpacitySetting"
      @saveThemeColorSetting="saveThemeColorSetting"
      @confirmClearHistory="confirmClearHistory"
      @disconnectAll="disconnectAll"
    />

    <!-- 关于弹窗 -->
    <AboutModal
      :visible="showAboutModal"
      :frontendVersion="APP_VERSION"
      :backendVersion="aboutBackendVersion"
      :nodes="aboutNodes"
      :daemonSessions="aboutDaemonSessions"
      :browserExtSessions="aboutBrowserExtSessions"
      :getNodeDisplayName="getNodeDisplayName"
      @update:visible="showAboutModal = $event"
    />

    <!-- 管理面板 -->
    <AdminPanel
      :visible="showAdminPanel"
      ref="adminPanelRef"
      :auth="auth"
      :fetchWithAuth="fetchWithAuth"
      :gatewayUrl="gatewayUrl"
      :showToast="showToast"
      :getHttpProtocol="getHttpProtocol"
      :availableNodeOptions="availableNodeOptions"
      :isRestartingGateway="isRestartingGateway"
      :isSyncingConfig="isSyncingConfig"
      :isUpdatingCode="isUpdatingCode"
      :isUpdatingSystem="isUpdatingSystem"
      :getToken="getAuthToken"
      :pluginAdminTabs="pluginAdminTabs"
      :pluginExtensions="pluginExtensions"
      :getNodeDisplayName="getNodeDisplayName"
      @update:visible="showAdminPanel = $event"
      @confirmRestartGateway="handleRestartGateway"
      @confirmRestartAllNodes="confirmRestartAllNodes"
      @syncConfig="handleSyncConfig"
      @updateCodeToMain="handleUpdateCodeToMain"
      @confirmUpdateCodeToMain="confirmUpdateCodeToMain"
      @confirmUpdateSystem="confirmUpdateSystem"
    />

    <!-- Session 选择对话框 -->
    <SessionDialog
      :visible="showSessionDialog"
      :sessions="availableSessions"
      :selectedSession="selectedSession"
      @update:selectedSession="selectedSession = $event"
      @restore="restoreSession"
      @cancel="cancelSessionDialog"
    />

    <!-- Diff 浮动窗口：左侧文件列表 + 右侧选中文件的 diff 对比 -->
    <div v-if="showDiffModal" class="diff-modal-overlay" @click.self="showDiffModal = false">
      <div class="diff-modal">
        <div class="diff-modal-header">
          <h3>代码变更<span v-if="diffFiles.length" class="diff-modal-count">（{{ diffFiles.length }} 个文件）</span></h3>
          <button class="icon-btn" @click="showDiffModal = false" title="关闭">✕</button>
        </div>
        <div v-if="diffLoading" class="diff-loading">加载中...</div>
        <div v-else-if="diffError" class="diff-error">{{ diffError }}</div>
        <div v-else-if="diffFiles.length === 0" class="diff-empty">暂无变更</div>
        <div v-else class="diff-modal-body" :class="{ 'mobile-detail': diffMobileShowDetail }">
          <div class="diff-file-list">
            <div
              v-for="(file, index) in diffFiles"
              :key="file.file_path || index"
              class="diff-file-item"
              :class="{ active: index === diffActiveIndex }"
              :title="file.file_path"
              @click="selectDiffFile(index)"
            >
              <span class="diff-file-item-path">{{ file.file_path || 'Unknown' }}</span>
              <span class="diff-file-item-stats">
                <span class="diff-additions">+{{ file.additions || 0 }}</span>
                <span class="diff-deletions">-{{ file.deletions || 0 }}</span>
              </span>
            </div>
          </div>
          <div class="diff-file-view">
            <button class="diff-mobile-back" @click="diffMobileShowDetail = false">
              <span class="diff-mobile-back-icon">‹</span>
              <span class="diff-mobile-back-text">{{ diffFiles[diffActiveIndex]?.file_path || '文件列表' }}</span>
            </button>
            <div v-html="diffActiveHtml"></div>
          </div>
        </div>
      </div>
    </div>

    <!-- Markdown 预览（目录树右键菜单插件回调，复用会话渲染管线）。
         两种形态：浮动（全屏模态）/ 停靠（嵌入工作区 pane，可与 Agent 面板并排共存）。 -->
    <div
      v-if="mdPreview && !mdPreviewPaneId"
      class="diff-modal-overlay md-preview-overlay"
      @click.self="closeMarkdownPreview"
    >
      <div class="diff-modal md-preview-modal">
        <div class="diff-modal-header">
          <h3>Markdown 预览<span v-if="mdPreview.title" class="diff-modal-count">（{{ mdPreview.title }}）</span></h3>
          <div class="diff-modal-header-actions">
            <MdPreviewActions
              :mdPreview="mdPreview"
              :docked="false"
              @refresh="refreshMarkdownPreview"
              @copy-text="copyMarkdownPreviewText"
              @export-image="exportMarkdownPreviewImage($event)"
              @export-pdf="exportMarkdownPreviewPdf"
              @dock="dockMarkdownPreview"
              @close="closeMarkdownPreview"
            />
          </div>
        </div>
        <div class="diff-modal-body md-preview-body">
          <MdPreviewContent :mdPreview="mdPreview" />
        </div>
      </div>
    </div>
    <!-- 图片预览（目录树右键 / 会话文件路径 插件回调，display: preview + kind: image）。
         两种形态：浮动（全屏模态）/ 停靠（嵌入工作区 pane）。 -->
    <div
      v-if="imagePreview && !imagePreviewPaneId"
      class="diff-modal-overlay image-preview-overlay"
      @click.self="closeImagePreview"
    >
      <div class="diff-modal image-preview-modal">
        <div class="diff-modal-header">
          <h3>图片预览<span v-if="imagePreview.title" class="diff-modal-count">（{{ imagePreview.title }}）</span></h3>
          <div class="diff-modal-header-actions">
            <ImagePreviewActions
              :imagePreview="imagePreview"
              :docked="false"
              @refresh="refreshImagePreview"
              @zoom-in="zoomImagePreview(1)"
              @zoom-out="zoomImagePreview(-1)"
              @fit="fitImagePreviewToWindow"
              @reset="resetImagePreviewZoom"
              @rotate="rotateImagePreview"
              @copy-image="copyImagePreviewToClipboard"
              @export-pdf="exportImagePreviewPdf"
              @dock="dockImagePreview"
              @close="closeImagePreview"
            />
          </div>
        </div>
        <ImagePreviewStage
          ref="imagePreviewStageRef"
          :imagePreview="imagePreview"
          @update-view="applyImagePreviewView"
          @load-size="onImagePreviewImgLoad"
        />
        <ImagePreviewFooter :imagePreview="imagePreview" />
      </div>
    </div>

    <!-- Rules 浮动窗口 -->
    <div v-if="showRulesModal" class="diff-modal-overlay" @click.self="showRulesModal = false">
      <div class="diff-modal rules-modal">
        <div class="diff-modal-header">
          <h3>规则信息</h3>
          <button class="icon-btn" @click="showRulesModal = false" title="关闭">✕</button>
        </div>
        <div class="diff-modal-content">
          <div v-if="rulesLoading" class="diff-loading">加载中...</div>
          <div v-else-if="rulesContent.length === 0" class="diff-empty">暂无规则</div>
          <table v-else class="rules-table">
            <thead>
              <tr>
                <th>规则名称</th>
                <th>状态</th>
                <th>文件路径</th>
                <th>预览</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="rule in rulesContent" :key="rule.name" :title="rule.preview">
                <td>{{ rule.name }}</td>
                <td>
                  <span :class="rule.is_loaded ? 'rule-loaded' : 'rule-not-loaded'">
                    {{ rule.is_loaded ? '已加载' : '未加载' }}
                  </span>
                </td>
                <td class="rule-file-path">{{ rule.file_path || '--' }}</td>
                <td class="rule-preview">{{ rule.preview }}</td>
              </tr>
            </tbody>
          </table>
          <!-- 已加载规则内容 -->
          <div v-if="rulesLoadedContent" class="rules-loaded-content-section">
            <h4 class="rules-section-title">已加载规则内容</h4>
            <pre class="rules-loaded-content">{{ rulesLoadedContent }}</pre>
          </div>
        </div>
      </div>
    </div>

    <!-- Tools 浮动窗口 -->
    <div v-if="showToolsModal" class="diff-modal-overlay" @click.self="showToolsModal = false">
      <div class="diff-modal rules-modal">
        <div class="diff-modal-header">
          <h3>工具信息</h3>
          <button class="icon-btn" @click="showToolsModal = false" title="关闭">✕</button>
        </div>
        <div class="diff-modal-content">
          <div v-if="toolsLoading" class="diff-loading">加载中...</div>
          <div v-else>
            <h4 class="tools-section-title">允许使用的工具</h4>
            <div v-if="!toolsContent.allowed_tools" class="diff-empty">使用全部工具</div>
            <table v-else-if="toolsContent.allowed_tools.length > 0" class="rules-table">
              <thead>
                <tr>
                  <th>工具名称</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="tool in toolsContent.allowed_tools" :key="tool">
                  <td>{{ tool }}</td>
                </tr>
              </tbody>
            </table>
            <div v-else class="diff-empty">无允许的工具</div>

            <h4 class="tools-section-title">全量工具 ({{ toolsContent.all_tools.length }})</h4>
            <div v-if="toolsContent.all_tools.length === 0" class="diff-empty">暂无工具</div>
            <table v-else class="rules-table">
              <thead>
                <tr>
                  <th>工具名称</th>
                  <th>描述</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="tool in toolsContent.all_tools" :key="tool.name" :title="tool.description">
                  <td>{{ tool.name }}</td>
                  <td class="rule-preview">{{ tool.description }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <!-- 网络拓扑大图 -->
    <TopologyOverlay
      :visible="showTopologyOverlay"
      :nodes="availableNodeOptions"
      :agents="agentList"
      :getStatusClass="getStatusClass"
      :nodeDisplayNames="nodeDisplayNames"
      :extensionSessions="topologyExtensionSessions"
      :daemonSessions="topologyDaemonSessions"
      @update:visible="showTopologyOverlay = $event"
      @close="closeTopologyOverlay"
    />

    <!-- 流水线编排大图 -->
    <OrchestrationOverlay
      :visible="showOrchestrationOverlay"
      :pipelines="pipelineList"
      :activeId="activePipelineId"
      :fetchFileContent="fetchPipelineFile"
      @update:visible="showOrchestrationOverlay = $event"
      @close="closeOrchestrationOverlay"
      @select="selectPipeline"
      @jump-agent="onOrchestrationJumpAgent"
      @approve="handleApproval('approve', $event)"
      @reject="handleApproval('reject', $event)"
      @retry="handleApproval('retry', $event)"
    />

    <!-- 命令面板（Ctrl+P） -->
    <CommandPalette
      :visible="showCommandPalette"
      :actions="appActions"
      :ctx="commandPaletteCtx"
      :initial-query="commandPaletteInitialQuery"
      :agent-filter="commandPaletteAgentFilter"
      @update:visible="showCommandPalette = $event"
      @run="onCommandRun"
      @close="showCommandPalette = false"
    />

    <!-- 空格 Leader 序列提示浮窗：按空格进入后逐级显示下一级操作 -->
    <div v-if="spaceSeq.active" class="space-seq-popover" @mousedown.prevent>
      <div class="space-seq-title">
        <span class="space-seq-key">Space</span>
        <template v-for="(p, i) in spaceSeq.path" :key="i">
          <span class="space-seq-arrow">›</span>
          <span class="space-seq-key">{{ p }}</span>
        </template>
        <span class="space-seq-hint">选择下一级操作，ESC 取消</span>
      </div>
      <div class="space-seq-grid">
        <div
          v-for="group in spaceSeqOptions"
          :key="group.key"
          class="space-seq-group"
          :class="{ active: group.active }"
        >
          <div class="space-seq-group-head">
            <span class="space-seq-item-key">{{ group.key }}</span>
            <span class="space-seq-item-label">{{ group.label }}</span>
          </div>
          <div class="space-seq-children">
            <div
              v-for="cmd in group.children"
              :key="cmd.key"
              class="space-seq-item"
              :class="{ active: cmd.active }"
            >
              <span class="space-seq-item-key">{{ cmd.key }}</span>
              <span class="space-seq-item-label">{{ cmd.label }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Panel 右键菜单：与宠物右键一致，列出「当前 Agent」操作 -->
    <div
      v-if="panelContextMenu.visible"
      class="panel-context-menu"
      :style="{ left: panelContextMenu.x + 'px', top: panelContextMenu.y + 'px' }"
      @pointerdown.stop
      @click.stop
      @contextmenu.prevent.stop
    >
      <div class="panel-context-title">{{ panelContextMenu.name }}</div>
      <div class="panel-context-items">
        <button
          v-for="act in lobbyContextActions"
          :key="act.id"
          class="panel-context-item"
          :disabled="act.enabled === false"
          @click="onPanelContextAction(act)"
        >
          <span class="panel-context-icon" v-html="act.icon"></span>
          <span class="panel-context-label">{{ act.label }}</span>
        </button>
      </div>
    </div>

    <!-- 编辑器目录树右键菜单 -->
    <div
      v-if="fileTreeContextMenu.visible"
      class="file-tree-context-menu"
      :style="{ left: fileTreeContextMenu.x + 'px', top: fileTreeContextMenu.y + 'px' }"
      @pointerdown.stop
      @click.stop
      @contextmenu.prevent.stop
    >
      <button
        v-for="act in fileTreeContextActions"
        :key="act.id"
        class="file-tree-context-item"
        :disabled="act.enabled === false"
        @click="runFileTreeContextAction(act)"
      >
        <span class="file-tree-context-icon" v-html="act.icon"></span>
        <span class="file-tree-context-label">{{ act.label }}</span>
      </button>
    </div>

    <!-- Git 提交右键菜单 -->
    <div
      v-if="gitCommitContextMenu.visible"
      class="file-tree-context-menu"
      :style="{ left: gitCommitContextMenu.x + 'px', top: gitCommitContextMenu.y + 'px' }"
      @pointerdown.stop
      @click.stop
      @contextmenu.prevent.stop
    >
      <button
        class="file-tree-context-item"
        @click="copyGitCommit(gitCommitContextMenu.commit)"
      >
        <span class="file-tree-context-icon" v-html="UI_ICONS.copy"></span>
        <span class="file-tree-context-label">复制 commit 信息</span>
      </button>
      <button
        class="file-tree-context-item"
        @click="copyGitCommitId(gitCommitContextMenu.commit)"
      >
        <span class="file-tree-context-icon" v-html="UI_ICONS.copy"></span>
        <span class="file-tree-context-label">复制 commit ID</span>
      </button>
    </div>

    <!-- Git 提交完整信息弹窗（移动端无 hover，用「详情」按钮查看） -->
    <div v-if="gitCommitInfoModal" class="diff-modal-overlay" @click.self="gitCommitInfoModal = null">
      <div class="diff-modal git-commit-info-modal">
        <div class="diff-modal-header">
          <h3>Commit 信息</h3>
          <button class="icon-btn" @click="gitCommitInfoModal = null" title="关闭">✕</button>
        </div>
        <div class="diff-modal-content">
          <pre class="git-commit-info-pre">{{ formatGitCommitInfo(gitCommitInfoModal) }}</pre>
        </div>
      </div>
    </div>

    <!-- 目录树「上传」用的隐藏文件选择框 -->
    <input
      ref="fileTreeUploadInput"
      type="file"
      multiple
      style="display: none"
      @change="onFileTreeUploadInputChange"
    >

    <!-- 编辑器标签栏右键菜单：在文件树中显示 / 关闭右侧所有 / 关闭所有 / 仅保留当前 -->
    <div
      v-if="tabContextMenu.visible"
      class="file-tree-context-menu"
      :style="{ left: tabContextMenu.x + 'px', top: tabContextMenu.y + 'px' }"
      @pointerdown.stop
      @click.stop
      @contextmenu.prevent.stop
    >
      <button
        v-for="act in tabContextActions"
        :key="act.id"
        class="file-tree-context-item"
        :disabled="act.enabled === false"
        @click="runTabContextAction(act)"
      >
        <span class="file-tree-context-icon">{{ act.icon }}</span>
        <span class="file-tree-context-label">{{ act.label }}</span>
      </button>
    </div>

    <!-- 会话消息「文件路径」右键菜单：内置「在编辑器中打开」+ 插件 file_link_menu_items 条目 -->
    <div
      v-if="fileLinkContextMenu.visible"
      class="file-tree-context-menu"
      :style="{ left: fileLinkContextMenu.x + 'px', top: fileLinkContextMenu.y + 'px' }"
      @pointerdown.stop
      @click.stop
      @contextmenu.prevent.stop
    >
      <button
        class="file-tree-context-item"
        @click="openFileLinkFromContextMenu"
      >
        <span class="file-tree-context-icon" v-html="UI_ICONS.folderStack"></span>
        <span class="file-tree-context-label">在编辑器中打开</span>
      </button>
      <button
        v-for="item in fileLinkContextPluginItems"
        :key="`${item.plugin}:${item.id}`"
        class="file-tree-context-item"
        @click="runFileLinkContextPluginItem(item)"
      >
        <span class="file-tree-context-icon" v-html="item.iconSvg || UI_ICONS.copy"></span>
        <span class="file-tree-context-label">{{ item.title || item.id }}</span>
      </button>
    </div>
    <!-- Session 标签栏右键菜单：关闭右侧所有 / 关闭除当前所有 / 关闭所有 -->
    <div
      v-if="sessionTabContextMenu.visible"
      class="file-tree-context-menu"
      :style="{ left: sessionTabContextMenu.x + 'px', top: sessionTabContextMenu.y + 'px' }"
      @pointerdown.stop
      @click.stop
      @contextmenu.prevent.stop
    >
      <button
        v-for="act in sessionTabContextActions"
        :key="act.id"
        class="file-tree-context-item"
        :disabled="act.enabled === false"
        @click="runSessionTabContextAction(act)"
      >
        <span class="file-tree-context-icon">{{ act.icon }}</span>
        <span class="file-tree-context-label">{{ act.label }}</span>
      </button>
    </div>

    <!-- 新手引导（按场景首次触发，可随时从命令面板重新查看） -->
    <OnboardingTour
      v-model:visible="showOnboarding"
      :steps="activeTourSteps"
      @close="finishTour"
      @finish="finishTour"
    />
    <!-- 编排弹窗：选节点 + 编排文件 → 解析出 Agent 列表（每个一个标签页，可编辑）→ 一键创建 -->
    <div v-if="showOrchestrateModal" class="orchestrate-overlay">
      <div class="orchestrate-modal">
        <div class="orchestrate-header">
          <h2>编排：批量创建 Agent</h2>
          <button class="orchestrate-close" @click="closeOrchestrateModal">×</button>
        </div>
        <div class="orchestrate-body">
          <!-- 顶部：节点 + 编排文件路径 + 解析 -->
          <div class="orchestrate-source">
            <div class="orchestrate-source-row">
              <label class="orchestrate-label">节点</label>
              <select v-model="orchestrateNodeId" class="orchestrate-node-select" @change="onOrchestrateNodeChange">
                <option v-if="!filteredNodeOptionsForCreateAgent.length" value="" disabled>暂无可用节点</option>
                <option v-for="node in filteredNodeOptionsForCreateAgent" :key="node.node_id" :value="node.node_id">
                  {{ getNodeDisplayName(node.node_id) }}
                </option>
              </select>
            </div>
            <div class="orchestrate-source-row">
              <label class="orchestrate-label">编排文件</label>
              <input
                v-model="orchestrateFilePath"
                class="orchestrate-path-input"
                type="text"
                placeholder="节点上的编排文件绝对路径（.yaml/.yml=组织编排，.flow=流程编排），如 /home/user/pipeline.flow"
                @keydown.enter.prevent="parseOrchestrationFile"
              >
              <button class="btn secondary" @click="toggleOrchestrateBrowser">
                {{ orchestrateShowBrowser ? '收起' : '浏览' }}
              </button>
              <button class="btn secondary" @click="onOrchestrateLocalSelect">
                本地选择
              </button>
              <button class="btn primary" :disabled="orchestrateLoading" @click="parseOrchestrationFile">
                {{ orchestrateLoading ? '解析中…' : '解析' }}
              </button>
            </div>
            <!-- 从本机选择编排文件用的隐藏文件选择框（选中后上传到所选节点并回填路径） -->
            <input
              ref="orchestrateLocalFileInput"
              type="file"
              accept=".yaml,.yml,.flow"
              style="display: none"
              @change="onOrchestrateLocalFileChange"
            >
            <!-- 最近使用过的编排文件：点击快速复用，hover 显示删除按钮 -->
            <div v-if="orchestrateRecentFiles.length" class="orchestrate-recent">
              <div class="orchestrate-recent-title">最近使用</div>
              <div class="orchestrate-recent-list">
                <button
                  v-for="(item, index) in orchestrateRecentFiles"
                  :key="index"
                  class="orchestrate-recent-tag"
                  :class="{ active: orchestrateFilePath === item.path }"
                  :title="item.path"
                  @click="selectOrchestrateRecentFile(item)"
                >
                  <span class="orchestrate-recent-name">{{ item.path }}</span>
                  <span class="orchestrate-recent-node">[{{ getNodeDisplayName(item.nodeId) }}]</span>
                  <span class="orchestrate-recent-remove" title="从最近使用中移除" @click.stop="removeOrchestrateRecentFile(item.path, item.nodeId)">✕</span>
                </button>
              </div>
            </div>
            <!-- 插件编排模板：自动发现已装插件声明的编排模板，点击直接选用 -->
            <div v-if="orchestratePluginTemplates.length" class="orchestrate-templates">
              <div class="orchestrate-templates-title">插件编排模板</div>
              <div class="orchestrate-templates-list">
                <button
                  v-for="(tpl, index) in orchestratePluginTemplates"
                  :key="index"
                  class="orchestrate-template-tag"
                  :class="{ active: orchestrateFilePath === tpl.file }"
                  :title="tpl.file"
                  @click="selectOrchestratePluginTemplate(tpl)"
                >
                  <span class="orchestrate-template-name">{{ tpl.name }}</span>
                  <span class="orchestrate-template-plugin">[{{ tpl.plugin }}]</span>
                  <span v-if="tpl.description" class="orchestrate-template-desc">{{ tpl.description }}</span>
                </button>
              </div>
            </div>
            <div v-else-if="orchestratePluginTemplatesLoading" class="orchestrate-templates-loading">正在加载插件编排模板…</div>
            <!-- 文件浏览面板：内嵌 DirectoryDialog（目录 + .yaml/.yml 文件，逻辑与「打开目录」一致） -->
            <div v-if="orchestrateShowBrowser" class="orchestrate-browse-wrap">
              <DirectoryDialog
                ref="orchestrateDialogRef"
                embedded
                :visible="orchestrateShowBrowser"
                :currentPath="orchestrateCurrentDirPath"
                :selectedDir="orchestrateHighlightedDir"
                :searchText="orchestrateDirSearchText"
                :filteredDirs="orchestrateFilteredDirs"
                fileSelectable
                :fileList="orchestrateFilteredFiles"
                :selectedFile="orchestrateHighlightedFile"
                @update:searchText="orchestrateDirSearchText = $event"
                @refresh="fetchOrchestrateEntries"
                @go-parent="goToOrchestrateParentDir"
                @enter="enterOrchestrateDir"
                @select-file="onOrchestrateSelectFile"
                @search-keydown="handleOrchestrateSearchKeydown"
              />
            </div>
          </div>

          <div v-if="orchestrateError" class="orchestrate-error">{{ orchestrateError }}</div>

          <!-- 标签页：每个 Agent 一个 -->
          <div v-if="orchestrateAgents.length" class="orchestrate-tabs">
            <button
              v-for="(agent, index) in orchestrateAgents"
              :key="index"
              class="orchestrate-tab"
              :class="{ active: index === orchestrateActiveIndex }"
              @click="orchestrateActiveIndex = index"
            >
              <span class="orchestrate-tab-name">{{ agent.name || ('Agent ' + (index + 1)) }}</span>
              <span class="orchestrate-tab-close" @click.stop="removeOrchestrateAgent(index)">×</span>
            </button>
            <button v-if="!orchestrateHasFlow" class="orchestrate-tab-add" title="新增一个 Agent" @click="addOrchestrateAgent">＋</button>
          </div>

          <!-- 当前标签页的表单 -->
          <div v-if="orchestrateAgents[orchestrateActiveIndex]" class="orchestrate-form">
            <div class="orchestrate-field">
              <label class="orchestrate-label">名称</label>
              <input v-model="orchestrateAgents[orchestrateActiveIndex].name" class="orchestrate-input" type="text" placeholder="留空自动生成">
            </div>
            <div class="orchestrate-field orchestrate-field-wide">
              <label class="orchestrate-label">工作目录</label>
              <div class="orchestrate-dir-row">
                <input v-model="orchestrateAgents[orchestrateActiveIndex].workingDir" class="orchestrate-input" type="text" placeholder="绝对路径">
                <button class="btn secondary" @click="openOrchestrateDirDialog">选择目录</button>
              </div>
            </div>
            <div class="orchestrate-field">
              <label class="orchestrate-label">模型组</label>
              <select v-model="orchestrateAgents[orchestrateActiveIndex].llmGroup" class="orchestrate-input">
                <option v-for="group in modelGroups" :key="group.name" :value="group.name">
                  {{ group.name }} ({{ group.smart_model }}, {{ group.normal_model }}, {{ group.cheap_model }})
                </option>
              </select>
            </div>
            <div class="orchestrate-field">
              <label class="orchestrate-label">目标节点</label>
              <select v-model="orchestrateAgents[orchestrateActiveIndex].nodeId" class="orchestrate-input">
                <option v-for="node in filteredNodeOptionsForCreateAgent" :key="node.node_id" :value="node.node_id">
                  {{ getNodeDisplayName(node.node_id) }}
                </option>
              </select>
            </div>
            <div class="orchestrate-field">
              <label class="orchestrate-label">代理节点</label>
              <select v-model="orchestrateAgents[orchestrateActiveIndex].proxyNode" class="orchestrate-input">
                <option value="">无代理（直接调用）</option>
                <option v-for="node in filteredNodeOptionsForCreateAgent" :key="node.node_id" :value="node.node_id">
                  {{ getNodeDisplayName(node.node_id) }}
                </option>
              </select>
            </div>
            <div class="orchestrate-field orchestrate-field-wide">
              <label class="orchestrate-label">任务描述</label>
              <textarea v-model="orchestrateAgents[orchestrateActiveIndex].task" class="orchestrate-textarea" rows="3" placeholder="无交互模式下必填"></textarea>
            </div>
            <div class="orchestrate-field orchestrate-field-wide orchestrate-checks">
              <label class="orchestrate-check"><input v-model="orchestrateAgents[orchestrateActiveIndex].quickMode" type="checkbox"> 极速模式</label>
              <label class="orchestrate-check"><input v-model="orchestrateAgents[orchestrateActiveIndex].restoreSession" type="checkbox"> 恢复会话</label>
              <label class="orchestrate-check"><input v-model="orchestrateAgents[orchestrateActiveIndex].noInteractionMode" type="checkbox"> 无交互模式</label>
            </div>
          </div>
          <div v-else class="orchestrate-empty">选择编排文件并解析，或点击 ＋ 新增 Agent</div>

          <!-- 创建结果 -->
          <div v-if="orchestrateResults.length" class="orchestrate-results">
            <div
              v-for="(r, index) in orchestrateResults"
              :key="index"
              class="orchestrate-result"
              :class="r.ok ? 'ok' : 'fail'"
            >
              <span>{{ r.ok ? '✓' : '✕' }}</span>
              <span class="orchestrate-result-name">{{ r.name }}</span>
              <span v-if="!r.ok" class="orchestrate-result-error">{{ r.error }}</span>
            </div>
          </div>

          <!-- 运行流水线：编排文件含 flow 时显示。与 Agent 调用 pipeline_runner 同一路径，运行进度驱动「编排查看」DAG 可视化 -->
          <div v-if="orchestrateHasFlow" class="orchestrate-run">
            <div class="orchestrate-run-title">运行流水线</div>
            <div class="orchestrate-run-hint">该编排文件含 flow 字段，将按流水线调度执行；运行进度将在「编排查看」中实时展示。</div>
            <div class="orchestrate-field orchestrate-field-wide">
              <label class="orchestrate-label">工作目录</label>
              <input
                v-model="orchestrateRunWorkingDir"
                class="orchestrate-input"
                type="text"
                placeholder="留空默认当前目录，产物 .jarvis/artifacts/ 在其中创建"
              >
            </div>
          </div>
        </div>
        <div class="orchestrate-actions">
          <button class="btn secondary" @click="closeOrchestrateModal">取消</button>
          <!-- 含 flow：提供「预览」静态 DAG 与「运行流水线」两个操作；否则一键创建 Agent -->
          <button
            v-if="orchestrateHasFlow"
            class="btn secondary"
            :disabled="!orchestrateFilePath || !orchestrateNodes.length"
            @click="previewOrchestration"
          >
            预览
          </button>
          <button
            v-if="orchestrateHasFlow"
            class="btn primary orchestrate-run-btn"
            :disabled="orchestrateRunning || !orchestrateFilePath"
            @click="runOrchestration"
          >
            {{ orchestrateRunning ? '启动中…' : '运行流水线' }}
          </button>
          <button
            v-else
            class="btn primary"
            :disabled="orchestrateCreating || !orchestrateAgents.length"
            @click="createAllOrchestrateAgents"
          >
            {{ orchestrateCreating ? '创建中…' : `一键创建（${orchestrateAgents.length}）` }}
          </button>
        </div>
      </div>
    </div>
    <!-- 用户协议弹窗（首次打开页面时展示；不同意则不能使用软件） -->
    <UserAgreementModal :visible="showAgreement" @agree="onAgreementAgree" />
    <!-- 强制改密弹窗：初始 admin 无密码，首次登录后必须设置密码 -->
    <ForcePasswordChangeModal
      :visible="showForcePasswordChange"
      :loading="forcePasswordChangeLoading"
      :errorMessage="forcePasswordChangeError"
      @submit="changePasswordForced"
    />
    <!-- Toast 提示 -->
    <transition name="toast-fade">
      <div v-if="toast.show" class="toast" :class="`toast-${toast.type}`">
        <span class="toast-icon">{{ toast.type === 'success' ? '✓' : toast.type === 'error' ? '✕' : 'ℹ' }}</span>
        <span class="toast-message">{{ toast.message }}</span>
      </div>
    </transition>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, reactive, ref, triggerRef, watch } from 'vue'
// 必须用 ESM 版入口：包根路径在打包时会被解析到 min/（AMD 格式），
// 拿不到 monaco.lsp（Monaco 内置的 LSP 客户端），也无法按 ESM 方式使用。
import * as monaco from 'monaco-editor/esm/vs/editor/editor.main.js'
import editorWorker from 'monaco-editor/esm/vs/editor/editor.worker.js?worker'
import jsonWorker from 'monaco-editor/esm/vs/language/json/json.worker.js?worker'
import cssWorker from 'monaco-editor/esm/vs/language/css/css.worker.js?worker'
import htmlWorker from 'monaco-editor/esm/vs/language/html/html.worker.js?worker'
import tsWorker from 'monaco-editor/esm/vs/language/typescript/ts.worker.js?worker'
// LSP 接入：语言清单来自后端 /api/lsp/servers，前端不含任何语言硬编码
import { loadLspServers, getServerByLanguage, getServerByPath } from './lsp/registry.js'
import { ensureClient, disposeClient, disposeAll as disposeAllLspClients, getDefinition } from './lsp/manager.js'

// Monaco 在 vite 下必须显式提供 worker 工厂，否则编辑器无法启动
self.MonacoEnvironment = {
  getWorker(_workerId, label) {
    if (label === 'json') return new jsonWorker()
    if (label === 'css' || label === 'scss' || label === 'less') return new cssWorker()
    if (label === 'html' || label === 'handlebars' || label === 'razor') return new htmlWorker()
    if (label === 'typescript' || label === 'javascript') return new tsWorker()
    return new editorWorker()
  },
}
import { marked } from 'marked'
import { openLinksInNewTab } from './filePathLinks.js'
import hljs from 'highlight.js'
import 'highlight.js/styles/github-dark.css'
import 'xterm/css/xterm.css'
import './diff.css'
import historyStorage from './historyStorage.js'
import ConnectModal from './components/ConnectModal.vue'
import BufferPanel from './components/BufferPanel.vue'
import DirectoryDialog from './components/DirectoryDialog.vue'
import SessionDialog from './components/SessionDialog.vue'
import AgentSidebar from './components/AgentSidebar.vue'
import PetWidget from './components/PetWidget.vue'
import CompletionsModal from './components/CompletionsModal.vue'
import TerminalPanel from './components/TerminalPanel.vue'
import ChatPanel from './components/ChatPanel.vue'
import WorkspacePanel from './components/WorkspacePanel.vue'
import WorkspacePaneTree from './components/WorkspacePaneTree.vue'
import WorkspacePaneHeader from './components/WorkspacePaneHeader.vue'
import SettingsModal from './components/SettingsModal.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import CreateAgentModal from './components/CreateAgentModal.vue'
import QuickCreateAgentModal from './components/QuickCreateAgentModal.vue'
import SessionPanel from './components/SessionPanel.vue'
import { renderSideBySideDiff, escapeHtml } from './diffRenderer.js'
import { parseUnifiedDiff, extractDiffContext } from './gitDiffParser.js'
import { exportElementAsImage } from './utils/exportImage.js'
import { exportMarkdownAsPdf, exportImageAsPdf } from './utils/printPdf.js'
import { useDiff } from './composables/useDiff.js'
import RenameAgentModal from './components/RenameAgentModal.vue'
import InputPromptModal from './components/InputPromptModal.vue'
import AdminPanel from './components/AdminPanel.vue'
import AboutModal from './components/AboutModal.vue'
import CommandPalette from './components/CommandPalette.vue'
import TopologyOverlay from './components/TopologyOverlay.vue'
import OrchestrationView from './components/OrchestrationView.vue'
import OrchestrationOverlay from './components/OrchestrationOverlay.vue'
import { PipelineStore } from './stores/pipelineStore.js'
import PetLobby from './components/PetLobby.vue'
import OnboardingTour from './components/OnboardingTour.vue'
import ManageSidebar from './components/ManageSidebar.vue'
import PluginSidebar from './components/PluginSidebar.vue'
import { fetchPluginExtensions, loadExtensionComponent } from './pluginExtensions.js'
import { ACTIONS as actionDefs, SPACE_COMMANDS } from './actions/registry.js'
import { resolveCurrentAgentId } from './utils/currentAgentResolver.js'
import {
  DEFAULT_THEME_COLOR,
  THEME_COLOR_PRESETS,
  normalizeHexColor,
  buildThemeColorVars
} from './utils/themeColor.js'
import { useAudioNotifications } from './composables/useAudioNotifications.js'
import { useInputHistory } from './composables/useInputHistory.js'
import { useAuthBridge } from './composables/useAuthBridge.js'
import { useDaemonSync } from './composables/useDaemonSync.js'
import { useTerminal, useTerminalName } from './composables/useTerminal.js'
import { useDiagramRender } from './composables/useDiagramRender.js'
import {
  collectLocalImageUrls,
  replaceLocalImageUrls,
  resolveImagePath,
  toDataUrl,
} from './markdownLocalImages.js'
import {
  applyCachedImages,
  replaceImagesInHtml,
  loadImageDataUrl,
} from './sessionLocalImages.js'
import {
  isImagePreviewData,
  clampScale,
  zoomAt,
  normalizeRotation,
  previewPaneTitle,
} from './imagePreviewState.js'
import { useSession } from './composables/useSession.js'
import { useChat } from './composables/useChat.js'
import { useFileTree } from './composables/useFileTree.js'
import { useTour } from './composables/useTour.js'
import { usePlugins } from './composables/usePlugins.js'
import { useTopology } from './composables/useTopology.js'
import { useSettings } from './composables/useSettings.js'
import { useGatewayConnection } from './composables/useGatewayConnection.js'
import { useAgents } from './composables/useAgents.js'
import { useOrchestrate } from './composables/useOrchestrate.js'
import { useGitView } from './composables/useGitView.js'
import { useWorkspacePane } from './composables/useWorkspacePane.js'
import { useWorkspaceEditor } from './composables/useWorkspaceEditor.js'
import { useTabStripScroll } from './composables/useTabStripScroll.js'
import { useMessage } from './composables/useMessage.js'
import { usePanel } from './composables/usePanel.js'
import { useSessionPanel } from './composables/useSessionPanel.js'
import { useFocus } from './composables/useFocus.js'
import { useUserAgreement } from './composables/useUserAgreement.js'
import MdPreviewActions from './components/preview/MdPreviewActions.vue'
import MdPreviewContent from './components/preview/MdPreviewContent.vue'
import ImagePreviewActions from './components/preview/ImagePreviewActions.vue'
import ImagePreviewStage from './components/preview/ImagePreviewStage.vue'
import ImagePreviewFooter from './components/preview/ImagePreviewFooter.vue'
import UserAgreementModal from './components/UserAgreementModal.vue'
import ForcePasswordChangeModal from './components/ForcePasswordChangeModal.vue'

// 图表渲染（plantuml/mermaid/dot），拆自独立 composable
const {
  encodePlantUmlText,
  isPlantUmlLanguage,
  isPlantUmlComplete,
  renderPlantUmlBlock,
  isDotLanguage,
  isMermaidLanguage,
  renderDotBlock,
  renderMermaidBlock,
  renderMermaidDiagrams,
  renderDotDiagrams,
} = useDiagramRender()

// 前端版本号：由 vite.config.js 的 define 在构建时注入（与主版本保持一致）
const APP_VERSION = __APP_VERSION__

// 格式化消息时间 - 直接显示后端传递的时间戳
function formatMessageTime(timestamp) {
  if (!timestamp) return ''
  return timestamp
}

const markedRenderer = new marked.Renderer()
const defaultCodeRenderer = markedRenderer.code.bind(markedRenderer)

markedRenderer.code = function(code, language, isEscaped) {
  if (isPlantUmlLanguage(language)) {
    return renderPlantUmlBlock(code)
  }
  if (isDotLanguage(language)) {
    return renderDotBlock(code)
  }
  if (isMermaidLanguage(language)) {
    return renderMermaidBlock(code)
  }
  return defaultCodeRenderer(code, language, isEscaped)
}

// 配置 marked 使用 highlight.js 进行语法高亮
marked.setOptions({
  renderer: markedRenderer,
  breaks: true, // 将单个换行符转换为 <br> 标签
  highlight: function(code, lang) {
    // vue SFC 降级为 xml 高亮
    const effectiveLang = (lang === 'vue') ? 'xml' : lang
    if (effectiveLang && hljs.getLanguage(effectiveLang)) {
      try {
        return hljs.highlight(code, { language: effectiveLang }).value
      } catch (e) {
        console.error('[highlight.js] Error highlighting code:', e)
      }
    }
    return hljs.highlightAuto(code).value
  }
})

// 计算终端历史显示样式（高度自适应）
function getTerminalStyle(terminalContent) {
  if (!terminalContent) return {}
  
  const lineCount = terminalContent.split('\n').length
  const fontSize = 12
  const lineHeight = 1.4
  const maxLines = 30
  const headerHeight = 41 // header的高度
  const contentPadding = 32 // content的padding
  
  const baseStyle = {
    fontFamily: "'Consolas', 'Microsoft YaHei', monospace",
    fontSize: `${fontSize}px`,
    lineHeight: lineHeight
  }
  
  const contentHeight = lineCount * fontSize * lineHeight
  const totalHeight = contentHeight + headerHeight + contentPadding

  if (lineCount <= maxLines) {
    // 行数少时，计算实际高度：内容高度 + header高度 + padding
    return { ...baseStyle, height: `${totalHeight}px` }
  } else {
    // 行数多时，使用最大高度
    const maxHeight = maxLines * fontSize * lineHeight + headerHeight + contentPadding
    return { ...baseStyle, height: `${maxHeight}px` }
  }
}




// 拖拽相关函数
function startDragSidebar(event) {
  isDraggingSidebar.value = true
  dragOffset.value = {
    x: event.clientX - sidebarPosition.value.x,
    y: event.clientY - sidebarPosition.value.y
  }
  document.addEventListener('mousemove', onDragSidebar)
  document.addEventListener('mouseup', stopDragSidebar)
}

function onDragSidebar(event) {
  if (!isDraggingSidebar.value) return
  sidebarPosition.value = {
    x: event.clientX - dragOffset.value.x,
    y: event.clientY - dragOffset.value.y
  }
}

function stopDragSidebar() {
  isDraggingSidebar.value = false
  document.removeEventListener('mousemove', onDragSidebar)
  document.removeEventListener('mouseup', stopDragSidebar)
}

// 根据文件扩展名推断语言
function getLanguageFromFilename(filename) {
  if (!filename) return 'plaintext'
  const ext = filename.split('.').pop().toLowerCase()
  const langMap = {
    'py': 'python',
    'js': 'javascript',
    'ts': 'typescript',
    'vue': 'vue',
    'java': 'java',
    'c': 'c',
    'cpp': 'cpp',
    'h': 'cpp',
    'hpp': 'cpp',
    'go': 'go',
    'rs': 'rust',
    'rb': 'ruby',
    'php': 'php',
    'swift': 'swift',
    'kt': 'kotlin',
    'scala': 'scala',
    'sql': 'sql',
    'sh': 'bash',
    'bash': 'bash',
    'zsh': 'bash',
    'yaml': 'yaml',
    'yml': 'yaml',
    'json': 'json',
    'toml': 'toml',
    'ini': 'ini',
    'cfg': 'ini',
    'conf': 'ini',
    'xml': 'xml',
    'html': 'html',
    'css': 'css',
    'scss': 'scss',
    'less': 'less',
    'md': 'markdown',
    'txt': 'plaintext',
    'log': 'plaintext'
  }
  return langMap[ext] || 'plaintext'
}

// Monaco 语言 ID 映射：Monaco 内置语言与 getLanguageFromFilename 基本同名，
// 仅少数需要归一化（如 vue 无内置支持，退回 html）。
const MONACO_LANGUAGE_ALIAS = {
  'vue': 'html',
  'toml': 'ini',
  'plaintext': 'plaintext',
}

function getLanguageExtension(language) {
  const normalized = MONACO_LANGUAGE_ALIAS[language] || language
  if (monaco.languages.getLanguages().some(lang => lang.id === normalized)) {
    return normalized
  }
  return 'plaintext'
}

// 认证和连接配置
const auth = ref({
  password: '',
  token: '',
  userInfo: null
})
const username = ref(localStorage.getItem('jarvis_username') || '')
const socket = ref(null) // Gateway 连接
const sockets = ref(new Map()) // 多 Agent 连接存储：agent_id -> WebSocket
const autoLoginEnabled = ref(localStorage.getItem('jarvis_auto_login') === 'true')  // 免登录开关
const switchGeneration = ref(0) // 切换代数，用于取消旧的switchAgent操作

// 登录函数：使用用户名+密码获取 JWT Token
async function loginWithPassword(password) {
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetch(`${getHttpProtocol()}://${host}:${port}/api/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: username.value, password })
    })

    const result = await response.json()
    if (!response.ok || !result.success || !result.data?.token) {
      throw new Error(result.error?.message || '登录失败')
    }

    // 保存 Token（仅在内存中保存，页面刷新后会失效，需要重新登录）
    auth.value.token = result.data.token

    // 保存用户信息
    if (result.data.user) {
      auth.value.userInfo = result.data.user
      localStorage.setItem('jarvis_user_info', JSON.stringify(result.data.user))
    }

    // 如果免登录开启，将 Token 保存到 localStorage
    if (autoLoginEnabled.value) {
      localStorage.setItem('jarvis_auth_token', result.data.token)
    }

    // 登录成功后立即清除密码（安全最佳实践：密码只用一次，后续使用 Token）
    auth.value.password = ''

    return true
  } catch (error) {
    console.error('[AUTH] Login failed:', error)
    throw error
  }
}

// 通用的带认证的 fetch 函数
function hasAuthToken() {
  return Boolean(auth.value.token)
}

// 获取当前有效的 Token（优先返回内存中的，其次返回 localStorage 的）
function getAuthToken() {
  // 优先返回内存中的 Token
  if (auth.value.token) {
    return auth.value.token
  }
  // 其次尝试从 localStorage 获取
  const savedToken = localStorage.getItem('jarvis_auth_token')
  if (savedToken) {
    auth.value.token = savedToken
    return savedToken
  }
  return null
}

// 刷新用户信息（确保display_name等字段最新）
async function refreshUserInfo() {
  if (!hasAuthToken()) return
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetchWithAuth(`${getHttpProtocol()}://${host}:${port}/api/auth/me`)
    if (response.ok) {
      const result = await response.json()
      if (result.success && result.data) {
        const userData = result.data.user || result.data
        auth.value.userInfo = userData
        localStorage.setItem('jarvis_user_info', JSON.stringify(userData))
      }
    }
  } catch (e) {
    console.warn('[AUTH] Failed to refresh user info:', e)
  }
}

// 尝试从 localStorage 加载已保存的 token 和用户信息
function loadSavedToken() {
  const savedToken = localStorage.getItem('jarvis_auth_token')
  if (savedToken) {
    auth.value.token = savedToken
    // 加载用户信息
    const savedUserInfo = localStorage.getItem('jarvis_user_info')
    if (savedUserInfo) {
      try {
        auth.value.userInfo = JSON.parse(savedUserInfo)
        if (auth.value.userInfo?.username) {
          username.value = auth.value.userInfo.username
        }
      } catch (e) {
        console.warn('[AUTH] Failed to parse saved user info')
      }
    }
    return true
  }
  return false
}

async function fetchWithAuth(url, options = {}) {
  if (!hasAuthToken()) {
    // 返回模拟401响应，触发统一401处理流程
    return new Response(
      JSON.stringify({success: false, error: {message: '未登录', code: 'UNAUTHORIZED'}}),
      {
        status: 401,
        headers: { 'Content-Type': 'application/json' }
      }
    )
  }

  // 复制 options 避免修改原始对象
  const fetchOptions = {
    ...options,
    headers: {
      ...options.headers,
      'Content-Type': 'Content-Type' in (options.headers || {}) ? options.headers['Content-Type'] : 'application/json'
    }
  }
  
  // 如果有 Token，添加到 Authorization Header
  if (auth.value.token) {
    fetchOptions.headers['Authorization'] = `Bearer ${auth.value.token}`
  }
  
  const response = await fetch(url, fetchOptions)
  
  // 检查401未授权错误
  if (response.status === 401) {
    auth.value.token = ''
    auth.value.userInfo = null
    userAccessibleNodes.value = null
    userPermissions.value = null
    localStorage.removeItem('jarvis_auth_token')
    localStorage.removeItem('jarvis_user_info')
    showConnectModal.value = true
    connectErrorMessage.value = '登录已过期，请重新登录'
    stopAgentListRefresh()
    stopNodeStatusRefresh()
  }
  
  return response
}

// 暴露统一的带认证请求函数给插件前端扩展（动态加载的独立 ES module）。
// 插件侧边栏/面板组件无法访问本组件的 auth.value.token，也不应直接接触 token，
// 故通过 window.__jarvisFetch 提供统一的认证请求入口：插件只需调用
//   window.__jarvisFetch(url, options)
// 即可自动携带 jarvis 认证信息，token 不暴露给插件。
try {
  window.__jarvisFetch = (url, options) => fetchWithAuth(url, options)
} catch (e) {
  /* ignore */
}

// 暴露「向当前活跃 Agent 发送提示词」的钩子给插件前端扩展（如 gh 插件的右键「处理」）。
// 目标 Agent 与插件侧边栏的工作目录保持一致：Git 目标 Agent（gitAgentId || currentAgentId），
// 保证提示词发给正在展示该仓库的 Agent。发送复用既有 input_result 通道：Agent 等待输入时
// 立即提交，否则进入输入缓冲区，待其下次请求输入时消费。
// 返回 { success, agentId } 或 { success: false, error }，供插件给出明确反馈。
try {
  window.__jarvisSendToActiveAgent = (text, options = {}) => {
    const content = String(text || '').trim()
    if (!content) return { success: false, error: '提示词为空' }
    const agentId = options.agentId || effectiveGitAgentId.value || currentAgentId.value
    if (!agentId) return { success: false, error: '当前没有活跃的 Agent' }
    const ws = sockets.value.get(agentId)
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return { success: false, error: '目标 Agent 未连接，请先在会话面板中打开该 Agent' }
    }
    sendInputDirectly(content, 'multi', agentId)
    return { success: true, agentId }
  }
} catch (e) {
  /* ignore */
}

// 暴露「获取当前活跃 Agent 信息」的钩子给插件前端扩展（如 gh 插件顶部展示目标 Agent）。
// 目标 Agent 与 __jarvisSendToActiveAgent 完全一致：Git 目标 Agent（gitAgentId || currentAgentId），
// 保证插件展示的 Agent 就是提示词实际发送的对象。
// 返回 { agentId, agentName, workingDir }；无活跃 Agent 时返回 null。
try {
  window.__jarvisGetActiveAgentInfo = () => {
    const agentId = effectiveGitAgentId.value
    const agent = agentId ? (agentList.value.find(a => a.agent_id === agentId) || null) : null
    return agent
      ? {
          agentId: agent.agent_id,
          agentName: agent.name || agent.agent_id,
          workingDir: agent.working_dir || '',
        }
      : null
  }
} catch (e) {
  /* ignore */
}

// 暴露「按名称向指定 Agent 发送提示词」的钩子给插件前端扩展（如 autoworker 右键「交给执行 Agent」）。
// 与 __jarvisSendToActiveAgent 的区别：目标 Agent 由调用方按名称匹配得到，而非当前活跃 Agent。
// 传 agentName 时按名称精确匹配（不存在则视为未找到，不兜底到当前 Agent）；不传时沿用活跃 Agent。
// 发送前会把该 Agent 打开到编辑器会话区（openAgentInPanel），确保其 WebSocket 已连接，
// 否则未打开的 Agent 无连接会发送失败。
// 返回 { success, agentId, agentName } 或 { success: false, error }。
try {
  window.__jarvisSendToAgentByName = (text, agentName = '', options = {}) => {
    const content = String(text || '').trim()
    if (!content) return { success: false, error: '提示词为空' }
    const name = String(agentName || '').trim()
    let agent = null
    if (name) {
      agent = (agentList.value || []).find(a => a && (a.name || a.agent_id) === name) || null
      if (!agent) return { success: false, error: `未找到名为「${name}」的 Agent` }
    } else {
      const agentId = effectiveGitAgentId.value
      agent = agentId ? (agentList.value.find(a => a.agent_id === agentId) || null) : null
      if (!agent) return { success: false, error: '当前没有活跃的 Agent' }
    }
    if (agent.status === 'stopped') {
      return { success: false, error: `Agent「${agent.name || agent.agent_id}」已停止，无法发送` }
    }
    // 打开该 Agent 以确保 WebSocket 已连接（复用编辑器会话区承载）
    try { openAgentInPanel(agent) } catch (e) { /* ignore */ }
    // 连接建立是异步的：轮询等待 WebSocket OPEN 后再发送（最多约 3s）
    const agentId = agent.agent_id
    const agentLabel = agent.name || agent.agent_id
    let attempts = 0
    const trySend = () => {
      const ws = sockets.value.get(agentId)
      if (ws && ws.readyState === WebSocket.OPEN) {
        sendInputDirectly(content, 'multi', agentId)
        return true
      }
      return false
    }
    if (trySend()) return { success: true, agentId, agentName: agentLabel }
    const timer = setInterval(() => {
      attempts += 1
      if (trySend()) {
        clearInterval(timer)
      } else if (attempts >= 30) {
        clearInterval(timer)
        try { window.__jarvisShowToast(`Agent「${agentLabel}」连接超时，发送失败`, 'error') } catch (e) { /* ignore */ }
      }
    }, 100)
    return { success: true, agentId, agentName: agentLabel, pending: true }
  }
} catch (e) {
  /* ignore */
}

// 暴露「按名称切换到指定 Agent」的钩子给插件前端扩展（如 autoworker 右键「换到执行 Agent」）。
// 仅切换视图（打开该 Agent 到编辑器会话区并设为当前 Agent），不发送任何提示词。
// 传 agentName 时按名称精确匹配（不存在则视为未找到，不兜底到当前 Agent）。
// 返回 { success, agentId, agentName } 或 { success: false, error }。
try {
  window.__jarvisSwitchToAgentByName = (agentName = '') => {
    const name = String(agentName || '').trim()
    if (!name) return { success: false, error: 'Agent 名称为空' }
    const agent = (agentList.value || []).find(a => a && (a.name || a.agent_id) === name) || null
    if (!agent) return { success: false, error: `未找到名为「${name}」的 Agent` }
    try { openAgentInPanel(agent) } catch (e) { /* ignore */ }
    return { success: true, agentId: agent.agent_id, agentName: agent.name || agent.agent_id }
  }
} catch (e) {
  /* ignore */
}

// 暴露「创建新普通 Agent 处理任务」的钩子给插件前端扩展（如 gh 插件的右键「创建新 Agent 处理」）。
// 使用普通 Agent（agent_type='agent'）而非代码 Agent，避免同工作目录下代码 Agent 的互斥限制。
// 以交互模式创建并把提示词作为初始任务，用户可随时干预；创建后自动打开该 Agent 面板。
// options.agentType 可指定 agent 类型（默认 'agent'，向后兼容；传 'code_agent' 时创建代码 Agent）。
// options.runTask 为 false 时表示「只创建不运行」：不要求 task（可为空），创建空闲 Agent，
// 不发送任何初始提示词，运行留给用户自行触发（默认 true，保持原有行为）。
// 返回 { success, agentId } 或 { success: false, error }。
try {
  window.__jarvisCreateAgentForTask = async (options = {}) => {
    const workingDir = String(options.workingDir || '').trim()
    const task = String(options.task || '').trim()
    const runTask = options.runTask !== false
    if (!workingDir) return { success: false, error: '工作目录为空' }
    if (runTask && !task) return { success: false, error: '任务提示词为空' }
    const agentType = String(options.agentType || 'agent').trim() || 'agent'
    // 目标节点：未指定时默认 master（向后兼容）
    const nodeId = String(options.nodeId || 'master').trim() || 'master'
    const result = await createAgentWithOptions({
      agentType,
      workingDir,
      name: options.name || '',
      task,
      noInteractionMode: false,
      nodeId,
      worktree: options.worktree === true,
    })
    if (!result.ok) return { success: false, error: result.error }
    await afterAgentCreated(result.agent)
    return { success: true, agentId: result.agent.agent_id }
  }
} catch (e) {
  /* ignore */
}

// 暴露「打开创建 Agent 弹窗（带预填参数）」的钩子给插件前端扩展（如 gh 插件）。
// 复用宿主已有的 CreateAgentModal 弹窗，把 prefill 预填进去，让用户确认/编辑后再提交。
// 返回 Promise<{ confirmed: boolean, agent?: object }>：
// 用户点「创建」成功 → { confirmed: true, agent }；取消/关闭 → { confirmed: false }。
// prefill 字段契约（宿主 openCreateAgentModal 均兼容以下两组字段名）：
//   工作目录   workDir / workingDir
//   任务描述   taskDescription / task
//   Agent 名称 agentName / name
//   其余       nodeId / agentType / modelGroup / proxyNode / quickMode / restoreSession /
//              noInteractionMode / worktree / accessAclRead / accessAclInteract
try {
  window.__jarvisOpenCreateAgentModal = (prefill = {}) => {
    return new Promise((resolve) => {
      // 已有未结束的请求时，先以 { confirmed: false } 结束上一个，避免 Promise 悬挂
      if (pluginCreateAgentResolver) {
        const prev = pluginCreateAgentResolver
        pluginCreateAgentResolver = null
        prev({ confirmed: false })
      }
      pluginCreateAgentResolver = resolve
      openCreateAgentModal('', prefill)
    })
  }
} catch (e) {
  /* ignore */
}

// 暴露「选择目录」的钩子给插件前端扩展（如 gh 插件的「Fork 并创建 CodeAgent 处理」需先选目录）。
// 复用宿主已有的「打开目录」弹窗（含节点选择 + 目录浏览）；用户确认后返回选中的绝对路径，
// 取消则返回 null。返回 Promise<string|null>。
try {
  window.__jarvisPickDirectory = () => {
    return new Promise((resolve) => {
      // 已有未结束的选择请求时，先以 null 结束上一个，避免 Promise 悬挂
      if (pluginPickDirResolver) {
        const prev = pluginPickDirResolver
        pluginPickDirResolver = null
        prev(null)
      }
      pluginPickDirResolver = resolve
      pluginPickDirWithNode = false
      openDirSource.value = 'plugin'
      openOpenDirDialog()
    })
  }
} catch (e) {
  /* ignore */
}

// 暴露「选择目录（含节点）」的钩子给插件前端扩展（需同时拿到节点与目录）。
// 复用宿主「打开目录」弹窗；用户确认后返回 { path, nodeId }，取消则返回 null。
// 返回 Promise<{ path: string, nodeId: string } | null>。
try {
  window.__jarvisPickDirectoryWithNode = () => {
    return new Promise((resolve) => {
      // 已有未结束的选择请求时，先以 null 结束上一个，避免 Promise 悬挂
      if (pluginPickDirResolver) {
        const prev = pluginPickDirResolver
        pluginPickDirResolver = null
        prev(null)
      }
      pluginPickDirResolver = resolve
      pluginPickDirWithNode = true
      openDirSource.value = 'plugin'
      openOpenDirDialog()
    })
  }
} catch (e) {
  /* ignore */
}
// ========== 插件统一接口族（Issue #97）==========
// 在既有 __jarvis* 单点接口之上，补齐一套「信息查询 + UI 控制」的统一接口族，
// 让插件扩展（sidebar_views / admin_tabs / tool_panels）不再依赖宿主逐个补函数。
// 所有接口沿用 try/catch 包裹模式：宿主环境异常时静默降级，不影响主界面。
// 事件订阅（__jarvisOn/__jarvisOff）见下方「插件事件订阅机制」小节。

// 获取当前登录用户信息（auth.userInfo）；未登录或未加载时返回 null。
try {
  window.__jarvisGetUserInfo = () => auth.value.userInfo || null
} catch (e) {
  /* ignore */
}

// 获取节点列表（availableNodeOptions，含 node_id/status 等字段；master 恒在列）。
// 返回数组副本，避免插件直接改动宿主响应式状态；并为每个节点附加 display_name
// （宿主设置的节点别名，未设置时回退 node_id），供插件 nodeLabel 直接取用。
try {
  window.__jarvisGetNodes = () => (Array.isArray(availableNodeOptions.value)
    ? availableNodeOptions.value.map(node => ({ ...node, display_name: getNodeDisplayName(node.node_id) }))
    : [])
} catch (e) {
  /* ignore */
}

// 显示 toast 通知（复用宿主 showToast）。
// message: 文本；type: 'success' | 'error' | 'info'（默认 success）。
try {
  window.__jarvisShowToast = (message, type = 'success') => showToast(String(message || ''), type)
} catch (e) {
  /* ignore */
}

// 显示确认对话框（复用宿主 showConfirm 与 ConfirmDialog 组件），供插件前端扩展做确认类弹窗，
// 替代原生 window.confirm。message: 提示文本；options.defaultConfirm: 默认高亮按钮
// （true=确认在前，false=取消在前，默认 true）。返回 Promise<boolean>：确认 resolve(true)，
// 取消/关闭 resolve(false)。已有未结束的确认请求时，先以 false 结束上一个，避免 Promise 悬挂。
try {
  window.__jarvisConfirm = (message, options = {}) => {
    return new Promise((resolve) => {
      if (pluginConfirmResolver) {
        const prev = pluginConfirmResolver
        pluginConfirmResolver = null
        prev(false)
      }
      pluginConfirmResolver = resolve
      showConfirm(
        String(message || ''),
        () => {
          if (pluginConfirmResolver) {
            const r = pluginConfirmResolver
            pluginConfirmResolver = null
            r(true)
          }
        },
        () => {
          if (pluginConfirmResolver) {
            const r = pluginConfirmResolver
            pluginConfirmResolver = null
            r(false)
          }
        },
        options.defaultConfirm !== false
      )
    })
  }
} catch (e) {
  /* ignore */
}

// 切换工作区侧边栏视图（复用宿主 setWorkspaceSidebarView）。
// view: 内置视图名（agents/files/search/git/manage/timers/plugins/orchestration）
//       或插件视图（'plugin:<id>' / 'plugin-tool:<id>'）。
try {
  window.__jarvisSwitchSidebarView = (view) => {
    const target = String(view || '').trim()
    if (!target) return { success: false, error: '视图名为空' }
    setWorkspaceSidebarView(target)
    return { success: true }
  }
} catch (e) {
  /* ignore */
}

// 打开宿主面板/导航（复用宿主既有入口）。
// kind 支持：
//   'admin'        打开管理面板
//   'settings'     打开设置
//   'workspace'    打开工作区（并切到 Agent 列表）
//   'git'          打开工作区并切到 Git 侧边栏
//   'plugins'      打开工作区并切到插件管理侧边栏
//   'topology'     打开网络拓扑
//   'docs'         打开使用文档
// 返回 { success } 或 { success: false, error }。
try {
  window.__jarvisOpenPanel = (kind) => {
    const target = String(kind || '').trim()
    switch (target) {
      case 'admin':
        showAdminPanel.value = true
        pushOverlayState()
        return { success: true }
      case 'settings':
        showSettingsModal.value = true
        return { success: true }
      case 'workspace':
        openWorkspaceAgentList()
        return { success: true }
      case 'git':
        if (!showWorkspacePanel.value) {
          showWorkspacePanel.value = true
          if (windowWidth.value <= 768) pushOverlayState()
        }
        setWorkspaceSidebarView('git')
        return { success: true }
      case 'plugins':
        if (!showWorkspacePanel.value) {
          showWorkspacePanel.value = true
          if (windowWidth.value <= 768) pushOverlayState()
        }
        setWorkspaceSidebarView('plugins')
        return { success: true }
      case 'topology':
        openTopologyOverlay()
        return { success: true }
      case 'docs':
        openDocs()
        return { success: true }
      default:
        return { success: false, error: `未知面板: ${target}` }
    }
  }
} catch (e) {
  /* ignore */
}

// 在工作区打开插件 pane（pane_views 扩展点）。
// view: 'plugin-pane:<id>'（须为已声明的 pane_views 扩展）。
// 已存在则复用并激活，否则在当前区域承载或分割出新 pane。
// 返回 { success } 或 { success: false, error }。
try {
  window.__jarvisOpenPane = (view) => {
    const target = String(view || '').trim()
    if (!isPluginPaneView(target)) return { success: false, error: `非法插件 pane 视图: ${target}` }
    openPluginPane(target)
    return { success: true }
  }
} catch (e) {
  /* ignore */
}

// 获取当前网关信息（host/port/protocol），供插件构造 API 地址。
// 返回 { host, port, protocol }；解析失败时回退默认值。
try {
  window.__jarvisGetGatewayInfo = () => {
    const { host, port } = getGatewayAddress()
    return {
      host,
      port,
      protocol: getHttpProtocol(),
    }
  }
} catch (e) {
  /* ignore */
}

// ========== 插件事件订阅机制（Issue #97）==========
// 宿主在关键状态变化处 emit 事件，插件通过 window.__jarvisOn(event, handler) 订阅、
// window.__jarvisOff(event, handler) 取消订阅。handler 收到 (payload) 参数。
// 事件清单：
//   'agent_changed'  当前活跃 Agent 变化（payload: { agentId, agentName, workingDir } 或 null）
//   'token_changed'  token 变化（payload: { token }，登出为 null）
//   'user_changed'   当前用户信息变化（payload: { userInfo } 或 null）
//   'nodes_changed'  节点列表变化（payload: { nodes }）
const __jarvisEventListeners = new Map()
try {
  window.__jarvisOn = (event, handler) => {
    if (typeof handler !== 'function') return () => {}
    const key = String(event || '')
    if (!key) return () => {}
    if (!__jarvisEventListeners.has(key)) __jarvisEventListeners.set(key, new Set())
    __jarvisEventListeners.get(key).add(handler)
    // 返回取消订阅函数，便于插件在组件卸载时清理
    return () => window.__jarvisOff(key, handler)
  }
  window.__jarvisOff = (event, handler) => {
    const key = String(event || '')
    const set = __jarvisEventListeners.get(key)
    if (!set) return
    if (handler) {
      set.delete(handler)
    } else {
      set.clear()
    }
  }
} catch (e) {
  /* ignore */
}
// 宿主内部 emit 辅助函数（不暴露给插件，供本文件状态变化处调用）
function __jarvisEmit(event, payload) {
  try {
    const set = __jarvisEventListeners.get(String(event || ''))
    if (!set) return
    set.forEach((handler) => {
      try {
        handler(payload)
      } catch (e) {
        console.warn(`[PluginEvents] handler for "${event}" failed:`, e)
      }
    })
  } catch (e) {
    /* ignore */
  }
}

// URL 解析辅助函数：支持 HTTPS 协议和域名

// 获取当前页面的 HTTP 协议（http:// 或 https://）
function getHttpProtocol() {
  return window.location.protocol === 'https:' ? 'https' : 'http'
}

// 获取当前页面的 WebSocket 协议（ws:// 或 wss://）
function getWebSocketProtocol() {
  return window.location.protocol === 'https:' ? 'wss' : 'ws'
}

// 解析网关地址，支持完整URL格式（如 ws://example.com:8080/ws 或 example.com:8080）
function parseGatewayAddress(address) {
  // 移除首尾空格
  address = address.trim()
  
  // 如果是完整URL（包含协议）
  if (address.includes('://')) {
    try {
      const url = new URL(address)
      return {
        protocol: url.protocol.replace(':', ''),  // 'ws', 'wss', 'http', 'https'
        host: url.hostname,
        port: url.port || (url.protocol === 'https:' || url.protocol === 'wss:' ? '443' : '80'),
        path: url.pathname
      }
    } catch (e) {
      console.error('[URL] Failed to parse address:', address, e)
      return null
    }
  }
  
  // 如果是 host:port 格式
  if (address.includes(':')) {
    const parts = address.split(':')
    if (parts.length === 2) {
      return {
        protocol: null,  // 使用默认协议
        host: parts[0],
        port: parts[1],
        path: ''
      }
    }
  }
  
  // 如果只有主机名（使用默认端口）
  return {
    protocol: null,
    host: address,
    port: '8000',
    path: ''
  }
}

// 构建节点 HTTP 基础路径
function buildNodeHttpUrl(host, port, nodeId = 'master', path = '', protocol = null) {
  const httpProtocol = protocol || getHttpProtocol()
  const normalizedNodeId = String(nodeId || 'master').trim() || 'master'
  const normalizedPath = `/${String(path || '').replace(/^\/+/, '')}`
  return `${httpProtocol}://${host}:${port}/api/node/${encodeURIComponent(normalizedNodeId)}${normalizedPath}`
}

// 构建节点 WebSocket 基础路径
function buildNodeWebSocketUrl(host, port, nodeId = 'master', path = '', protocol = null) {
  const wsProtocol = protocol || getWebSocketProtocol()
  const normalizedNodeId = String(nodeId || 'master').trim() || 'master'
  const normalizedPath = `/${String(path || '').replace(/^\/+/, '')}`
  return `${wsProtocol}://${host}:${port}/api/node/${encodeURIComponent(normalizedNodeId)}${normalizedPath}`
}

// 构建 WebSocket URL（用于网关连接）
function buildWebSocketUrl(host, port, protocol = null) {
  return buildNodeWebSocketUrl(host, port, 'master', 'ws', protocol)
}

// 构建 Agent WebSocket URL（通过统一节点代理）
function buildAgentWebSocketUrl(host, agentId, protocol = null, port = null, nodeId = '') {
  const normalizedNodeId = String(nodeId || 'master').trim() || 'master'
  return buildNodeWebSocketUrl(host, port, normalizedNodeId, `agent/${agentId}/ws`, protocol)
}

// 构建 HTTP URL
function buildHttpUrl(host, port, path, protocol = null) {
  const normalizedPath = String(path || '').replace(/^\/+/, '')
  return buildNodeHttpUrl(host, port, 'master', normalizedPath, protocol)
}

function buildWebSocketProtocols() {
  const token = String(auth.value?.token || '').trim()
  if (!token) {
    return ['jarvis-ws']
  }
  return ['jarvis-ws', `jarvis-token.${encodeURIComponent(token)}`]
}

// 获取网关地址（host和port）
function getGatewayAddress() {
  const parsed = parseGatewayAddress(gatewayUrl.value)
  if (!parsed) {
    return {
      host: '127.0.0.1',
      port: '8000'
    }
  }
  return {
    host: parsed.host || '127.0.0.1',
    port: parsed.port || '8000'
  }
}
// 网关地址展示串（host:port），供大厅左上角仪表显示
const gatewayAddressDisplay = computed(() => {
  const { host, port } = getGatewayAddress()
  return `${host}:${port}`
})

// 下载浏览器扩展 zip 包：请求网关动态打包接口，触发浏览器下载
async function downloadBrowserExtension() {
  const { host, port } = getGatewayAddress()
  const url = `${getHttpProtocol()}://${host}:${port}/api/browser-ext/download`
  const response = await fetchWithAuth(url)
  if (!response.ok) {
    throw new Error(`下载失败（HTTP ${response.status}）`)
  }
  // 优先使用后端 Content-Disposition 中的文件名
  let filename = 'jarvis-browser-bridge.zip'
  const disposition = response.headers.get('Content-Disposition') || ''
  const matched = disposition.match(/filename="?([^";]+)"?/i)
  if (matched && matched[1]) filename = matched[1]
  const blob = await response.blob()
  const objectUrl = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  window.URL.revokeObjectURL(objectUrl)
}

// 查询浏览器扩展版本信息：返回网关打包版本与在线扩展版本，供前端提示升级
async function fetchBrowserExtensionVersion() {
  try {
    const { host, port } = getGatewayAddress()
    const url = `${getHttpProtocol()}://${host}:${port}/api/browser-ext/version`
    const response = await fetchWithAuth(url)
    if (!response.ok) return null
    const result = await response.json()
    if (!result || !result.success) return null
    return {
      latestVersion: result.latest_version || '',
      sessions: Array.isArray(result.sessions) ? result.sessions : []
    }
  } catch (e) {
    // 版本查询失败不应影响弹层展示
    return null
  }
}

// 查询本机后台服务（daemon）在线会话：返回会话数组，供大厅拓扑图展示接入的 daemon 节点。
// 非管理员仅返回自己（token 对应用户）的会话，由网关侧限制。
// 默认只返回精简能力名（capability_names），避免每个会话数十个能力的完整 schema
// 把响应撑到数十万字符；能力清单视图需要完整 schema 时传 includeCapabilities=true。
async function fetchDaemonSessions(options = {}) {
  try {
    const { host, port } = getGatewayAddress()
    const query = options.includeCapabilities ? '?include_capabilities=true' : ''
    const url = `${getHttpProtocol()}://${host}:${port}/api/daemon/sessions${query}`
    const response = await fetchWithAuth(url)
    if (!response.ok) return []
    const result = await response.json()
    if (!result || !result.success) return []
    return Array.isArray(result.sessions) ? result.sessions : []
  } catch (e) {
    // 查询失败不应影响拓扑图渲染，视为无在线 daemon
    return []
  }
}

// 查询定时任务列表（只读展示，任务由 Agent 直接控制）。
// 优先调 GET /api/timers/all 汇总各节点（master + 子节点）任务，每项含 node_id；
// 旧版网关无该接口时回退 GET /api/timers（仅本节点）。
// 返回 {success, data:[{task_id, run_at, interval_seconds, node_id,
//   is_recurring, cancelled, metadata:{action:{type,params}, schedule}}]}
async function fetchTimers() {
  try {
    const { host, port } = getGatewayAddress()
    const baseUrl = `${getHttpProtocol()}://${host}:${port}`
    let response = await fetchWithAuth(`${baseUrl}/api/timers/all`)
    if (!response.ok) {
      // 汇总接口不可用时回退本节点接口
      response = await fetchWithAuth(`${baseUrl}/api/timers`)
    }
    if (!response.ok) return []
    const result = await response.json()
    if (!result || !result.success) return []
    return Array.isArray(result.data) ? result.data : []
  } catch (e) {
    return []
  }
}

// 刷新管理侧边栏的定时任务列表
async function refreshManageTimers() {
  manageTimers.value = await fetchTimers()
}

// 删除定时任务：master 任务走 /api/timers/{id}，子节点任务走 /api/node/{node_id}/timers/{id}
async function deleteTimer(task) {
  if (!task || !task.task_id) return
  const nodeId = String(task.node_id || '').trim() || 'master'
  const displayName = getNodeDisplayName(nodeId)
  showConfirm(
    `确定要删除节点「${displayName}」上的定时任务「${task.task_id}」吗？此操作不可撤销。`,
    async () => {
      try {
        const { host, port } = getGatewayAddress()
        const baseUrl = `${getHttpProtocol()}://${host}:${port}`
        const url = nodeId === 'master'
          ? `${baseUrl}/api/timers/${encodeURIComponent(task.task_id)}`
          : `${baseUrl}/api/node/${encodeURIComponent(nodeId)}/timers/${encodeURIComponent(task.task_id)}`
        const response = await fetchWithAuth(url, { method: 'DELETE' })
        const result = await response.json()
        if (!response.ok || !result || !result.success) {
          const message = result?.error?.message || result?.error || '删除失败'
          showToast(`删除定时任务失败：${message}`, 'error')
          return
        }
        showToast('定时任务已删除', 'success')
        await refreshManageTimers()
      } catch (e) {
        console.error('[TIMERS] Failed to delete timer:', e)
        showToast(`删除定时任务失败：${e.message || e}`, 'error')
      }
    }
  )
}

// 供拓扑图为每个接入的扩展渲染一个节点并显示名称。
// 注意：/api/browser-ext/version 的 sessions 只含 session_id/extension_version，
// 不含 name，故这里单独调 /api/browser-ext/sessions。
// 非管理员仅返回自己（token 对应用户）的会话，由网关侧限制。
// 默认只返回精简能力名（capability_names）；能力清单视图需要完整 schema 时
// 传 includeCapabilities=true。
async function fetchBrowserExtensionSessions(options = {}) {
  try {
    const { host, port } = getGatewayAddress()
    const query = options.includeCapabilities ? '?include_capabilities=true' : ''
    const url = `${getHttpProtocol()}://${host}:${port}/api/browser-ext/sessions${query}`
    const response = await fetchWithAuth(url)
    if (!response.ok) return []
    const result = await response.json()
    if (!result || !result.success) return []
    return Array.isArray(result.sessions) ? result.sessions : []
  } catch (e) {
    // 查询失败不应影响拓扑图渲染，视为无在线扩展
    return []
  }
}

// 打开「关于」弹窗并刷新版本信息（后端版本 / 节点 / daemon / 浏览器扩展）
async function openAbout() {
  showAboutModal.value = true
  pushOverlayState()
  const { host, port } = getGatewayAddress()
  // 后端版本与各节点版本
  try {
    const resp = await fetchWithAuth(buildNodeHttpUrl(host, port, 'master', 'node/status'))
    if (resp.ok) {
      const result = await resp.json()
      const data = result?.data
      aboutBackendVersion.value = data?.version || ''
      aboutNodes.value = Array.isArray(data?.nodes) ? data.nodes : []
    }
  } catch (e) {
    // 忽略，保持已有值
  }
  // daemon 与浏览器扩展版本
  aboutDaemonSessions.value = await fetchDaemonSessions()
  aboutBrowserExtSessions.value = await fetchBrowserExtensionSessions()
}

// 网络拓扑大图（拆自 composable useTopology，见下方 useTopology 调用处）
const {
  topologyExtensionSessions,
  topologyDaemonSessions,
  refreshTopologyAccessSessions,
  startTopologyAccessPolling,
  stopTopologyAccessPolling,
  showTopologyOverlay,
  openTopologyOverlay,
  closeTopologyOverlay,
} = useTopology({
  fetchBrowserExtensionSessions,
  fetchDaemonSessions,
})
// 区域焦点导航（几何方向键移动 + 焦点区域推断），从 App.vue 拆出到 composables/useFocus.js
// 依赖 panels/sessionPanelRefs/showTerminalPanel/showWorkspacePanel/showChatPanel/activeWindow/
// focusWindow/getActiveWorkspaceView/activatePanel/isAnyModalOpen/focusCurrentPanelInput/
// getCurrentPanel/terminalSessions/activeTerminalId 均定义在本调用点之后，
// 故统一以 getter 形式注入（内部二次求值，避免 TDZ）。
// 注意：focusFirstIn 被 useWorkspacePane（本调用点之后）的 getter 引用，故本调用点须在其之前。
const {
  focusFirstIn,
  getFocusedZoneKey,
  moveFocusInDirection,
} = useFocus({
  // getter 注入（定义在调用点之后，useFocus 内部以 xxx() 二次求值）
  panels: () => panels,
  sessionPanelRefs: () => sessionPanelRefs,
  showTerminalPanel: () => showTerminalPanel,
  showWorkspacePanel: () => showWorkspacePanel,
  showChatPanel: () => showChatPanel,
  activeWindow: () => activeWindow,
  focusWindow: () => focusWindow,
  getActiveWorkspaceView: () => getActiveWorkspaceView,
  activatePanel: () => activatePanel,
  isAnyModalOpen: () => isAnyModalOpen,
  focusCurrentPanelInput: () => focusCurrentPanelInput,
  getCurrentPanel: () => getCurrentPanel,
  terminalSessions: () => terminalSessions,
  activeTerminalId: () => activeTerminalId,
})
// 管理侧边栏展示的定时任务列表（只读，由 Agent 直接控制）
const manageTimers = ref([])

// 弹窗控制
const showConnectModal = ref(true)  // 首次打开显示欢迎界面
const showSettingsModal = ref(false) // 设置弹窗
const showAdminPanel = ref(false) // 管理面板
const showAboutModal = ref(false) // 关于弹窗
// 用户协议（首次打开页面时弹出；不同意则不能使用软件）
const {
  showAgreement,
  hasAccepted: agreementAccepted,
  agree: agreeAgreement,
} = useUserAgreement()
// 用户同意协议：放行界面（关闭协议弹窗并进入正常流程）
function onAgreementAgree() {
  agreeAgreement()
  // 未登录时恢复欢迎/登录界面（已登录场景 onMounted 已自动连接，无需恢复）
  if (!hasAuthToken()) {
    showConnectModal.value = true
  }
}
// 强制改密：初始 admin 为无密码状态，登录后必须设置密码才能使用（后端会拦截其它请求）
const showForcePasswordChange = computed(() => Boolean(auth.value.userInfo?.must_change_password))
const forcePasswordChangeLoading = ref(false)
const forcePasswordChangeError = ref('')
// 提交强制改密：初始无密码用户无需旧密码，old_password 传空字符串
async function changePasswordForced({ new_password }) {
  const userId = auth.value.userInfo?.user_id
  if (!userId) {
    forcePasswordChangeError.value = '用户信息缺失，请重新登录'
    return
  }
  forcePasswordChangeLoading.value = true
  forcePasswordChangeError.value = ''
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetchWithAuth(
      `${getHttpProtocol()}://${host}:${port}/api/users/${encodeURIComponent(userId)}/change-password`,
      { method: 'POST', body: JSON.stringify({ old_password: '', new_password }) }
    )
    const result = await response.json().catch(() => ({}))
    if (!response.ok || !result.success) {
      forcePasswordChangeError.value = result.error?.message || '密码设置失败，请重试'
      return
    }
    // 改密成功：强制登出并要求用新密码重新登录。
    // 原因：当前 JWT 是改密前（空密码登录时）签发的，且 WS 连接早于改密完成，
    // 连接阶段发起的权限/可访问节点请求已被后端 403 拦截并置空；改密后即使旧 token
    // 仍有效，前端也残留着空权限状态（管理界面为空、创建 Agent 提示无权限）。
    // 重新登录会走完整 connect 流程，按新密码签发干净 token 并重新加载全部数据。
    showToast('密码设置成功，请使用新密码重新登录', 'success')
    logoutAndPromptRelogin()
  } catch (error) {
    forcePasswordChangeError.value = error.message || '密码设置失败，请重试'
  } finally {
    forcePasswordChangeLoading.value = false
  }
}
// 强制改密后登出：清除认证信息与本地缓存，回到登录界面要求重新登录。
// 不调用 disconnectAll（其含 confirm 弹窗且会清空免登录开关），这里静默清理并刷新。
function logoutAndPromptRelogin() {
  try {
    if (socket.value) {
      socket.value.close()
      socket.value = null
    }
    sockets.value.forEach((ws) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.close()
      }
    })
    sockets.value.clear()
  } catch (e) {
    // 连接清理失败不应阻断登出流程
  }
  localStorage.removeItem('jarvis_auth_token')
  localStorage.removeItem('jarvis_user_info')
  auth.value.token = ''
  auth.value.userInfo = null
  // 通过 sessionStorage 把提示带到刷新后的登录界面（reload 后组件状态会重置）
  try {
    sessionStorage.setItem('jarvis_login_notice', '密码设置成功，请使用新密码重新登录')
  } catch (e) {
    // sessionStorage 不可用时静默降级
  }
  // 刷新页面：无 token 时 onMounted 会停留在登录界面
  window.location.reload()
}
// 「关于」面板数据：后端版本 / 节点 / daemon / 浏览器扩展
const aboutBackendVersion = ref('')
const aboutNodes = ref([])
const aboutDaemonSessions = ref([])
const aboutBrowserExtSessions = ref([])
const adminPanelRef = ref(null) // 管理面板组件引用（用于命令面板定位到系统配置）
const petWidgetRef = ref(null)        // 主宠物挂件组件引用（用于调用宠物显隐）
const showTerminalPanel = ref(false)  // 终端面板
const showChatPanel = ref(false)     // 聊天室面板
// 编辑器面板：唯一容器，默认打开。初始值取决于是否已有 Agent：
// 无 Agent 时保持关闭，露出宠物大厅（空状态）作为欢迎页；有 Agent 时打开编辑器承载会话。
const showWorkspacePanel = ref(false)
// 是否已因「首次拉取到 Agent」自动打开过编辑器（只自动打开一次，之后尊重用户手动关闭）
let workspaceAutoOpened = false
const sessionPanelRefs = new Map()  // panelId -> SessionPanel 组件实例

// 注册/注销 SessionPanel 组件实例（供 App 侧调用其暴露的 focusInput 等能力）。
// 说明：模板中同一 panel 可能由不同宿主（pane 叶子 / 编辑器主区域）渲染，
// 且 :ref 内联函数每次重渲染都会先以 null 注销、再以实例注册，故这里做幂等处理：
// - el 为空时仅当当前登记项确为该 panel 时才删除，避免误删其它宿主的有效引用；
// - panelId 为空（宿主已卸载、panel 已不存在）时直接忽略。
function setSessionPanelRef(panelId, el) {
  if (!panelId) return
  if (el) {
    sessionPanelRefs.set(panelId, el)
  } else if (sessionPanelRefs.has(panelId)) {
    sessionPanelRefs.delete(panelId)
  }
}

const showMobileMenu = ref(false)     // 移动端菜单
const activeWindow = ref(null)        // 当前焦点窗口: 'terminal' | 'workspace' | 'chat' | 'session' | null



// Rules 浮动窗口状态
const showRulesModal = ref(false)     // 显示rules浮动窗口
const rulesContent = ref([])          // rules内容（规则列表）
const rulesLoading = ref(false)       // 加载状态
const rulesLoadedContent = ref('')    // 已加载规则的具体内容

// 窗口z-index常量
const BASE_Z_INDEX = 1000
const ACTIVE_Z_INDEX = 1100

const EDITOR_SIDEBAR_DEFAULT_WIDTH = 360
const EDITOR_SIDEBAR_MIN_WIDTH = 200
// 侧边栏最大宽度的「兜底」上限（用于恢复持久化宽度时 clamp）。
// 拖拽时的真实上限由 useWorkspaceEditor 按「面板宽度 - 活动栏 - 主编辑区最小宽度」动态计算，
// 这里仅作为加载时的宽松上限，避免把之前拖宽后的值钳回 560。
const EDITOR_SIDEBAR_MAX_WIDTH = 1600
const EDITOR_SIDEBAR_STORAGE_KEY = 'jarvis_workspace_sidebar_width'

function normalizeWorkspaceSidebarWidth(width, maxWidth = EDITOR_SIDEBAR_MAX_WIDTH) {
  // 内联 clamp（不依赖 useWorkspaceEditor 返回的 clamp，避免 setup 顶层 TDZ：
  // 本函数在 useWorkspaceEditor 调用点之前定义，且 loadWorkspaceSidebarWidth 在顶层立即执行）
  const min = EDITOR_SIDEBAR_MIN_WIDTH
  const max = maxWidth
  if (max < min) return min
  return Math.min(Math.max(width, min), max)
}

function loadWorkspaceSidebarWidth() {
  const savedValue = localStorage.getItem(EDITOR_SIDEBAR_STORAGE_KEY)
  if (!savedValue) {
    return EDITOR_SIDEBAR_DEFAULT_WIDTH
  }

  const parsedWidth = Number(savedValue)
  if (!Number.isFinite(parsedWidth)) {
    return EDITOR_SIDEBAR_DEFAULT_WIDTH
  }

  return normalizeWorkspaceSidebarWidth(parsedWidth)
}

function saveWorkspaceSidebarWidth() {
  localStorage.setItem(EDITOR_SIDEBAR_STORAGE_KEY, String(workspaceSidebarWidth.value))
}

const workspaceSidebarWidth = ref(loadWorkspaceSidebarWidth())
const workspaceSidebarResizeState = ref({
  active: false,
  startX: 0,
  startWidth: EDITOR_SIDEBAR_DEFAULT_WIDTH,
})
// ===== 右侧副侧边栏宽度（独立持久化，默认 300）=====
const EDITOR_SECONDARY_SIDEBAR_DEFAULT_WIDTH = 300
const EDITOR_SECONDARY_SIDEBAR_STORAGE_KEY = 'jarvis_workspace_secondary_sidebar_width'
function loadWorkspaceSecondarySidebarWidth() {
  const savedValue = localStorage.getItem(EDITOR_SECONDARY_SIDEBAR_STORAGE_KEY)
  if (!savedValue) {
    return EDITOR_SECONDARY_SIDEBAR_DEFAULT_WIDTH
  }
  const parsedWidth = Number(savedValue)
  if (!Number.isFinite(parsedWidth)) {
    return EDITOR_SECONDARY_SIDEBAR_DEFAULT_WIDTH
  }
  return normalizeWorkspaceSidebarWidth(parsedWidth)
}
function saveWorkspaceSecondarySidebarWidth() {
  localStorage.setItem(EDITOR_SECONDARY_SIDEBAR_STORAGE_KEY, String(workspaceSecondarySidebarWidth.value))
}
const workspaceSecondarySidebarWidth = ref(loadWorkspaceSecondarySidebarWidth())
const workspaceSecondarySidebarResizeState = ref({
  active: false,
  startX: 0,
  startWidth: EDITOR_SECONDARY_SIDEBAR_DEFAULT_WIDTH,
})


const windowWidth = ref(window.innerWidth)  // 窗口宽度，用于响应式检测
const showCreateAgentModal = ref(false) // 创建 Agent 弹窗
const showQuickCreateAgentModal = ref(false) // 一句话创建 Agent 弹窗
const quickCreateAgentLoading = ref(false) // 一句话创建：请求中
const quickCreateAgentError = ref('') // 一句话创建：错误提示
const showRenameAgentModal = ref(false) // 重命名 Agent 弹窗
const renamingAgent = ref(null)          // 正在重命名的 Agent
const renameAgentName = ref('')           // 重命名的新名称
const selectedSession = ref(null)         // 选中的 session
const showBufferPanel = ref(false)        // 缓存管理面板显示状态
const bufferPanelAgentId = ref(null)      // 缓存管理面板对应的目标 Agent（点击的 Panel 所属 Agent）
const bufferEditText = ref('')            // 缓存编辑文本
const showDirDialog = ref(false)           // 目录选择对话框
let handleResize = null
let handlePopState = null
let visualViewportResizeHandler = null
let diagramObserver = null

function updateViewportHeight() {
  const viewportHeight = window.visualViewport?.height || window.innerHeight
  document.documentElement.style.setProperty('--app-height', `${viewportHeight}px`)
}
const currentDirPath = ref('')             // 当前浏览的目录路径
const dirList = ref([])                    // 目录列表
const selectedDir = ref(null)              // 选中的目录
const dirSearchText = ref('')              // 目录搜索文本
const dirSearchInput = ref(null)           // 目录搜索输入框引用
const selectedDirIndex = ref(-1)           // 当前选中的目录索引，-1 表示未选中

const recentWorkDirs = ref([])             // 最近使用的工作目录列表（最多20个，去重）
const renameInput = ref(null)               // 重命名输入框引用
// ===== 目录树：按节点打开任意目录（无需创建 Agent 即可浏览/编辑文件） =====
// 弹窗状态：节点 + 目录路径（手填或浏览选择）
const showOpenDirDialog = ref(false)
const openDirNodeId = ref('master')         // 目标节点
const openDirPath = ref('')                 // 目标目录（绝对路径）
const openDirInput = ref(null)              // 手填路径输入框引用
const openDirDialogRef = ref(null)          // 「打开目录」弹窗内嵌的 DirectoryDialog 引用
// 打开目录弹窗的来源：'workspace'=目录树打开工作区 / 'git'=Git 面板选择 Git 管理目录 / 'plugin'=插件请求选择目录
const openDirSource = ref('workspace')
// 插件请求选择目录时的 Promise resolver：确认时 resolve(路径)，取消时 resolve(null)
let pluginPickDirResolver = null
// 插件请求选择目录时是否返回 { path, nodeId }（true）还是纯路径字符串（false，兼容旧插件）
let pluginPickDirWithNode = false
// 插件请求「打开创建 Agent 弹窗并预填参数」时的 Promise resolver：
// 用户确认创建时 resolve({ confirmed: true, agent })，取消/关闭时 resolve({ confirmed: false })
let pluginCreateAgentResolver = null
// 插件请求「确认对话框」时的 Promise resolver：确认时 resolve(true)，取消/关闭时 resolve(false)
let pluginConfirmResolver = null
// Git 面板自定义 Git 管理目录（用户指定，优先于 Agent 根目录）：{ nodeId, path }
const gitCustomDir = ref(null)
// 自定义 Git 目录的持久化 key：刷新后自动恢复
const GIT_CUSTOM_DIR_STORAGE_KEY = 'jarvis_git_custom_dir'
function loadGitCustomDir() {
  try {
    const raw = localStorage.getItem(GIT_CUSTOM_DIR_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || !parsed.nodeId || !parsed.path) return null
    return { nodeId: String(parsed.nodeId), path: String(parsed.path) }
  } catch (e) {
    return null
  }
}
function saveGitCustomDir() {
  try {
    if (gitCustomDir.value?.nodeId && gitCustomDir.value?.path) {
      localStorage.setItem(GIT_CUSTOM_DIR_STORAGE_KEY, JSON.stringify(gitCustomDir.value))
    } else {
      localStorage.removeItem(GIT_CUSTOM_DIR_STORAGE_KEY)
    }
  } catch (e) {
    // localStorage 不可用（隐私模式 / 配额满）时静默降级
  }
}
// 目录浏览复用创建 Agent 的目录筛选状态（currentDirPath/dirList/selectedDir/dirSearchText）与逻辑
// 打开「按节点打开目录」弹窗（单弹窗：上选节点，下内嵌目录筛选）
// 目录浏览复用创建 Agent 的目录筛选逻辑（DirectoryDialog + fetchDirectories 等），仅节点来源不同
async function openOpenDirDialog() {
  showOpenDirDialog.value = true
  // 节点选项可能尚未加载（如未打开过创建 Agent 弹窗），这里补一次
  if (!availableNodeOptions.value.length) {
    try { await fetchNodeStatus() } catch (error) { /* 失败时保持空列表，弹窗内会提示 */ }
  }
  const allowed = filteredNodeOptionsForCreateAgent.value
  const preferred = allowed.some(n => n.node_id === openDirNodeId.value)
    ? openDirNodeId.value
    : (allowed[0]?.node_id || 'master')
  openDirNodeId.value = preferred
  openDirPath.value = ''
  // 内嵌目录筛选：从根目录开始浏览（不再弹独立弹窗）
  dirDialogContext.value = 'open-dir'
  selectedDir.value = '~'
  dirSearchText.value = ''
  selectedDirIndex.value = -1
  await fetchDirectories('~')
}
// 打开 Git 面板的「选择 Git 目录」弹窗（复用打开目录弹窗的节点+目录选择逻辑）
async function openGitDirDialog() {
  openDirSource.value = 'git'
  await openOpenDirDialog()
}
function closeOpenDirDialog() {
  showOpenDirDialog.value = false
  // 插件请求选择目录场景：取消时以 null 结束 Promise
  if (openDirSource.value === 'plugin' && pluginPickDirResolver) {
    const resolve = pluginPickDirResolver
    pluginPickDirResolver = null
    pluginPickDirWithNode = false
    resolve(null)
  }
  // 复位场景，避免后续创建 Agent 的「选择目录」被误判为「打开目录」场景
  dirDialogContext.value = 'create-agent'
  openDirSource.value = 'workspace'
  resetDirectorySelectionState()
}
// 清除 Git 面板的自定义 Git 管理目录，回到按 Agent 根目录管理
function clearGitCustomDir() {
  gitCustomDir.value = null
  saveGitCustomDir()
  if (workspaceSidebarView.value === 'git') refreshGitView()
}
// Git 面板选择 Agent：清除自定义 Git 目录（回到按该 Agent 根目录管理），并刷新 Git 视图。
// 选择「跟随当前会话」（空值）时重置为 null，恢复随编辑器会话联动。
function onGitAgentChange(agentId) {
  gitAgentId.value = agentId ? agentId : null
  if (gitCustomDir.value) {
    gitCustomDir.value = null
    saveGitCustomDir()
  }
  if (workspaceSidebarView.value === 'git') refreshGitView()
}
// 切换目标节点：重新按新节点浏览目录
async function onOpenDirNodeChange(nodeId) {
  openDirNodeId.value = nodeId
  openDirPath.value = ''
  selectedDir.value = '~'
  dirSearchText.value = ''
  selectedDirIndex.value = -1
  await fetchDirectories('~')
}
// 在目录筛选列表中选中某项：同步到路径输入框（复用创建 Agent 的 selectDirectory）
function onOpenDirSelect(path) {
  selectDirectory(path)
  openDirPath.value = path
}
// 确认打开：以「手填路径」优先，其次「浏览选中目录」
async function confirmOpenDir() {
  const nodeId = String(openDirNodeId.value || 'master').trim() || 'master'
  const targetPath = String(openDirPath.value || selectedDir.value || '').trim()
  if (!targetPath) {
    showToast('请选择或输入目录路径', 'error')
    return
  }
  showOpenDirDialog.value = false
  // 复位场景，避免后续创建 Agent 的「选择目录」被误判为「打开目录」场景
  dirDialogContext.value = 'create-agent'
  resetDirectorySelectionState()
  if (openDirSource.value === 'plugin') {
    // 插件请求选择目录：以选中路径结束 Promise（不打开工作区）
    openDirSource.value = 'workspace'
    if (pluginPickDirResolver) {
      const resolve = pluginPickDirResolver
      pluginPickDirResolver = null
      const withNode = pluginPickDirWithNode
      pluginPickDirWithNode = false
      resolve(withNode ? { path: targetPath, nodeId } : targetPath)
    }
    return
  }
  if (openDirSource.value === 'git') {
    // Git 面板：把选中的目录设为 Git 管理目标，并刷新 Git 视图
    openDirSource.value = 'workspace'
    gitCustomDir.value = { nodeId, path: targetPath }
    saveGitCustomDir()
    if (workspaceSidebarView.value === 'git') refreshGitView()
    return
  }
  await openWorkspaceDir(nodeId, targetPath)
}

// 最近使用的工作目录管理（localStorage持久化存储）
// 元素格式：{ path: string, nodeId: string }，按节点区分
function loadRecentWorkDirs() {
  try {
    const stored = localStorage.getItem('jarvis_recent_work_dirs')
    if (stored) {
      const parsed = JSON.parse(stored)
      // 兼容旧数据：旧格式为纯字符串数组，类型不匹配则清空
      const isValid = Array.isArray(parsed) && parsed.every(item =>
        item && typeof item === 'object' && typeof item.path === 'string' && typeof item.nodeId === 'string'
      )
      recentWorkDirs.value = isValid ? parsed : []
    } else {
      recentWorkDirs.value = []
    }
  } catch (error) {
    console.error('[HISTORY DIR] 加载历史记录失败:', error)
    recentWorkDirs.value = []
  }
}

function saveRecentWorkDir(path, nodeId) {
  try {
    const normalizedNodeId = String(nodeId || '').trim() || 'master'
    // 去重：过滤掉已存在的同节点同路径
    const filtered = recentWorkDirs.value.filter(item =>
      !(item.path === path && item.nodeId === normalizedNodeId)
    )
    // 新路径加到最前面
    const updated = [{ path, nodeId: normalizedNodeId }, ...filtered]
    // 只保留最近20个
    recentWorkDirs.value = updated.slice(0, 20)
    // 保存到localStorage
    localStorage.setItem('jarvis_recent_work_dirs', JSON.stringify(recentWorkDirs.value))
  } catch (error) {
    console.error('[HISTORY DIR] 保存历史记录失败:', error)
  }
}


// 过滤后的目录列表（支持模糊搜索）
const filteredDirList = computed(() => {
  if (!dirSearchText.value.trim()) {
    return dirList.value
  }
  const searchText = dirSearchText.value.toLowerCase().trim()
  return dirList.value.filter(dir => 
    dir.name.toLowerCase().includes(searchText) ||
    dir.path.toLowerCase().includes(searchText)
  )
})

// 浮动窗口位置
const sidebarPosition = ref({ x: 20, y: 100 }) // 侧边栏浮动位置
const isDraggingSidebar = ref(false) // 是否正在拖拽侧边栏
const dragOffset = ref({ x: 0, y: 0 }) // 拖拽偏移量



// ===== 工作区 pane 树 / 自由分割 / 侧边栏（从 App.vue 拆出到 composables/useWorkspacePane.js）=====
const {
  // 常量
  EDITOR_PANEL_MIN_WIDTH, EDITOR_PANEL_MIN_HEIGHT, workspaceResizeDirections, PANEL_DRAG_ACTIVATION_DISTANCE,
  // workspace 面板状态
  isWorkspaceMaximized, workspacePanelRectBeforeMaximize, saveWorkspacePanelRect,
  workspacePanelRect, workspacePanelInteraction, workspacePanelRef,
  splitWorkspaceContainerRefs, setSplitWorkspaceContainerRef, editorContainerRef,
  // 会话/标签
  workspaceSessions, activeWorkspaceSessionId, workspaceTabs, activeWorkspaceTabPath,
  activeWorkspaceSession, virtualWorkspaceSessions, editorModels,
  workspaceFileHeartbeatTimer, isWorkspaceEditable, EDITOR_FILE_HEARTBEAT_INTERVAL,
  // 全局搜索
  globalSearchQuery, globalSearchFileGlob, globalSearchCaseSensitive, globalSearchWholeWord,
  globalSearchLoading, globalSearchError, globalSearchResults, globalSearchTotalFiles,
  globalSearchTotalMatches, globalSearchExecuted, globalSearchMode, fileSearchResults,
  // 侧边栏
  showWorkspaceSidebar, workspaceSidebarView, workspaceMainView,
  showWorkspaceSecondarySidebar, workspaceSecondarySidebarView,
  // pane 树核心
  workspacePaneTree, activePaneId, maximizedPaneId, workspacePaneCount, activePane,
  findWorkspacePaneById, activateWorkspacePane, toggleMaximizeWorkspacePane,
  togglePaneCollapse, expandAllCollapsedPanes, togglePaneCollapseSide,
  moveActivePaneInDirection, splitWorkspacePane, moveWorkspacePane, detachTabToNewPane, moveTabToPane, closeWorkspacePane, closePaneForTerminal, collapseWorkspacePanes,
  findWorkspacePaneBySessionPanelId, findWorkspacePaneByView, findEmptyWorkspacePane, ensureAgentEditorPane,
  ensureEditorPaneForFileOpen, setMainViewOnLeaf, ensurePaneForView, setActivePaneView,
  setActivePaneViewForPane, getWorkspacePaneTitle, getWorkspacePaneStatus, getPanePanel,
  syncPaneViewPath,
  isPaneActive, paneSessionPanelIds, paneActiveSessionPanelId,
  addSessionTabToPane, activateSessionTabInPane, closeSessionTabInPane,
  startWorkspacePaneResize, persistWorkspacePaneLayout,
  restoreWorkspacePaneLayout, restoreWorkspacePaneContents, canRestoreWorkspacePaneContents,
  // 插件扩展（usePlugins 返回透传）
  pluginExtensions, pluginAdminTabs, pluginSidebarViews, pluginToolPanels, pluginPaneViews, pluginContextMenuItems,
  pluginFileLinkHandlers,
  pluginFileLinkMenuItems,
  pluginMessageRenderers,
  pluginSidebarTitle, pluginToolPanelTitle, pluginPaneTitle, WORKSPACE_SIDEBAR_TITLES, workspaceSidebarTitle,
  loadPluginExtensionsForUi, resolvePluginExtensionComponent, isPluginSidebarView,
  isPluginToolView, isPluginPaneView, pluginSidebarCompCache, activePluginSidebarComp,
  activePluginToolPanelComp, resolvePluginPaneComp, activePluginPaneComp,
  isPluginView, pluginSidebarState,
} = useWorkspacePane({
  // 直传（定义在本调用点之前）
  fetchWithAuth,
  getGatewayAddress,
  getHttpProtocol,
  hasAuthToken,
  windowWidth,
  // getter 注入（B 域 useWorkspaceEditor 拆分后这些符号将由该 composable 定义，
  // 本调用点在其之前，故以 getter 形式传入，内部通过 xxx() 二次求值，避免 TDZ）
  clamp: () => clamp,
  focusWindow: () => focusWindow,
  getWorkspaceTabByPath: () => getWorkspaceTabByPath,
  activeWorkspaceTab: () => activeWorkspaceTab,
  editorViews: () => editorViews,
  workspaceViewPanes: () => workspaceViewPanes,
  diffEditorViews: () => diffEditorViews,
  workspacePaneTabs: () => workspacePaneTabs,
  workspacePaneTabsVersion: () => workspacePaneTabsVersion,
  remountMonacoEditor: () => remountMonacoEditor,
  scheduleWorkspaceLayout: () => scheduleWorkspaceLayout,
  layoutMonacoEditor: () => layoutMonacoEditor,
  activateWorkspaceTab: () => activateWorkspaceTab,
  openWorkspaceFile: () => openWorkspaceFile,
  // getter 注入（来自 useGitView 解构，定义在本调用点之后，useWorkspacePane 内部以 xxx()() 二次求值）
  layoutGitDiffEditor: () => layoutGitDiffEditor,
  disposeDiffEditorForPane: () => disposeDiffEditorForPane,
  disposeAllDiffEditors: () => disposeAllDiffEditors,
  loadDiffForPane: () => loadDiffForPane,
  // getter 注入（定义在调用点之后，useWorkspacePane 内部以 xxx() 二次求值）
  panels: () => panels,
  activePanelId: () => activePanelId,
  getPanelAgent: () => getPanelAgent,
  workspaceSessionPanelId: () => workspaceSessionPanelId,
  agentList: () => agentList,
  gitAgentId: () => gitAgentId,
  switchAgent: () => switchAgent,
  activeTerminalId: () => activeTerminalId,
  terminalSessions: () => terminalSessions,
  restoreTerminalSessions: () => restoreTerminalSessions,
  focusFirstIn: () => focusFirstIn,
  // getter 注入：网关 WebSocket（socket 定义在 2269 行，早于本调用点，仍以 getter 传入保持一致）
  socket: () => socket,
  // 预览 pane 标题：按当前停靠的预览内容生成（Markdown 文件名 / 图片文件名）。
  // 注意这是「getter」而非回调：useWorkspacePane 内部以 previewPaneTitle(pane) 调用，
  // 故这里必须返回函数本体（不能包成 () => getPreviewPaneTitle）。
  previewPaneTitle: () => getPreviewPaneTitle,
  // 预览 pane 被关闭 / 切走：清掉停靠记录与预览状态
  onPreviewPaneClosed: (paneId) => onPreviewPaneClosed(paneId),
  // 预览 pane 内容恢复完成：把停靠记录重新指向该 pane（刷新后预览 pane 才能继续承载预览）
  onPreviewPaneRestored: (paneId) => onPreviewPaneRestored(paneId),
})

// ===== 工作区编辑器 / 文件操作（从 App.vue 拆出到 composables/useWorkspaceEditor.js）=====
const {
  EDITOR_FONT_FAMILY,
  UI_ICONS,
  activateWorkspaceTab,
  activeWorkspaceTab,
  bindWorkspaceViewEvents,
  clamp,
  clearGlobalSearch,
  closeWorkspacePanel,
  closeWorkspaceSidebar,
  closeWorkspaceSecondarySidebar,
  moveWorkspaceSidebarViewToSecondary,
  openWorkspaceSecondarySidebar,
  startWorkspaceSecondarySidebarResize,
  closeWorkspaceTab,
  createWorkspaceForAgent,
  diffContainerRefs,
  diffEditorViews,
  editorViews,
  ensureMonacoEditor,
  ensureWorkspacePanelInViewport,
  ensureWorkspaceSidebarFileTree,
  fetchFileContent,
  fetchFileStat,
  fetchFileSearchResults,
  focusWindow,
  getActiveWorkspaceView,
  getPaneTabs,
  getVirtualWorkspaceAgent,
  getWorkspaceTabByPath,
  hideWorkspaceHostedPanelState,
  layoutMonacoEditor,
  lspBindings,
  ensureVirtualWorkspaceSession,
  openFileSearchResult,
  openGlobalSearchResult,
  openFileLink,
  openTabContextMenu,
  openWorkspaceDir,
  openWorkspaceFile,
  openWorkspaceGlobalSearch,
  remountMonacoEditor,
  resolveEditorTheme,
  applyEditorThemeToAll,
  removeWorkspaceDir,
  resolveAgentForPath,
  resolveAgentRelativePath,
  resolveDiffContainer,
  resolveFileTreeAgent,
  restoreVirtualWorkspaceDirs,
  runGlobalSearch,
  runTabContextAction,
  saveActiveWorkspaceTab,
  savePaneWorkspaceFile,
  scheduleWorkspaceLayout,
  setDiffContainerRef,
  setGlobalSearchMode,
  setWorkspaceMainView,
  setWorkspaceSidebarView,
  showWorkspaceHostView,
  startWorkspaceFileHeartbeat,
  startWorkspacePanelMove,
  startWorkspacePanelResize,
  startWorkspaceSidebarResize,
  stopWorkspaceFileHeartbeat,
  stopWorkspacePanelInteraction,
  tabContextActions,
  tabContextMenu,
  toggleWorkspaceEditable,
  toggleWorkspaceMainView,
  toggleWorkspaceMaximize,
  toggleWorkspaceSidebarView,
  workspacePaneTabs,
  workspacePaneTabsVersion,
  workspacePanelStyle,
  workspaceViewPanes,
} = useWorkspaceEditor({
  // 直传（定义在本调用点之前）
  fetchWithAuth,
  getGatewayAddress,
  getHttpProtocol,
  buildNodeHttpUrl,
  getWebSocketProtocol,
  buildWebSocketProtocols,
  getLanguageFromFilename,
  getLanguageExtension,
  closePanel: () => closePanel,
  refreshManageTimers,
  windowWidth,
  activeWindow,
  showWorkspacePanel,
  showTerminalPanel,
  showChatPanel,
  workspaceSidebarWidth,
  workspaceSidebarResizeState,
  workspaceSecondarySidebarWidth,
  workspaceSecondarySidebarResizeState,
  showWorkspaceSecondarySidebar,
  workspaceSecondarySidebarView,
  saveWorkspaceSecondarySidebarWidth,
  agentList: () => agentList,
  socket,
  panels: () => panels,
  workspaceSessionPanelId: () => workspaceSessionPanelId,
  normalizeWorkspaceSidebarWidth,
  saveWorkspaceSidebarWidth,
  ACTIVE_Z_INDEX,
  BASE_Z_INDEX,
  getDefinition,
  loadLspServers,
  getServerByLanguage,
  getServerByPath,
  ensureClient,
  disposeClient,
  // 直传（useWorkspacePane 返回，定义在本调用点之前）
  activePaneId,
  workspaceSessions,
  activeWorkspaceSessionId,
  workspaceTabs,
  activeWorkspaceTabPath,
  activeWorkspaceSession,
  virtualWorkspaceSessions,
  editorModels,
  workspaceFileHeartbeatTimer,
  isWorkspaceEditable,
  EDITOR_FILE_HEARTBEAT_INTERVAL,
  globalSearchQuery,
  globalSearchFileGlob,
  globalSearchCaseSensitive,
  globalSearchWholeWord,
  globalSearchLoading,
  globalSearchError,
  globalSearchResults,
  globalSearchTotalFiles,
  globalSearchTotalMatches,
  globalSearchExecuted,
  globalSearchMode,
  fileSearchResults,
  showWorkspaceSidebar,
  workspaceSidebarView,
  workspaceMainView,
  workspacePaneCount,
  workspacePanelInteraction,
  workspacePanelRect,
  workspacePanelRectBeforeMaximize,
  isWorkspaceMaximized,
  saveWorkspacePanelRect,
  splitWorkspaceContainerRefs,
  editorContainerRef,
  EDITOR_PANEL_MIN_WIDTH,
  EDITOR_PANEL_MIN_HEIGHT,
  PANEL_DRAG_ACTIVATION_DISTANCE,
  collapseWorkspacePanes,
  findWorkspacePaneByView,
  ensureEditorPaneForFileOpen,
  ensurePaneForView,
  setMainViewOnLeaf,
  setActivePaneView,
  setActivePaneViewForPane,
  // getter 注入（定义在调用点之后，useWorkspaceEditor 内部以 xxx() 二次求值）
  showToast: () => showToast,
  showConfirm: () => showConfirm,
  pushOverlayState: () => pushOverlayState,
  getNodeDisplayName: () => getNodeDisplayName,
  getCurrentAgentOrNull: () => getCurrentAgentOrNull,
  isStoppedAgent: () => isStoppedAgent,
  currentAgent: () => currentAgent,
  workspaceHostsChat: () => workspaceHostsChat,
  workspaceHostsTerminal: () => workspaceHostsTerminal,
  editorShortcutLocked: () => editorShortcutLocked,
  effectiveGlobalSearchAgentId: () => effectiveGlobalSearchAgentId,
  fileTreeState: () => fileTreeState,
  initFileTree: () => initFileTree,
  getVisibleFileTreeNodes: () => getVisibleFileTreeNodes,
  expandedAgents: () => expandedAgents,
  fileTreeExpanded: () => fileTreeExpanded,
  fileTreeLoading: () => fileTreeLoading,
  fileTreeSelectedAgentId: () => fileTreeSelectedAgentId,
  fileTreeSelectedPath: () => fileTreeSelectedPath,
  selectedAgentId: () => selectedAgentId,
  revealTabInFileTree: () => revealTabInFileTree,
  gitLogLoading: () => gitLogLoading,
  refreshGitView: () => refreshGitView,
  layoutGitDiffEditor: () => layoutGitDiffEditor,
  renderDiffForPane: () => renderDiffForPane,
  scheduleDiffLayout: () => scheduleDiffLayout,
  topologyDaemonSessions: () => topologyDaemonSessions,
  topologyExtensionSessions: () => topologyExtensionSessions,
  getWorkspaceTargetNodeId: () => getWorkspaceTargetNodeId,
  pluginFileLinkHandlers: () => pluginFileLinkHandlers,
})
// 副侧边栏标题（只承载内置视图，插件视图不进副栏）
const workspaceSecondarySidebarTitle = computed(() => {
  const view = workspaceSecondarySidebarView.value
  return WORKSPACE_SIDEBAR_TITLES[view] || '目录树'
})
// 暴露「在编辑器中打开文件」的钩子给插件前端扩展。
// 插件常需要展示自己产出的文件（如黑灯工厂的 _reversa_sdd/ 产物），侧边栏内嵌预览
// 既占空间又无法获得语法高亮/跳转，故提供该通道复用宿主的编辑器打开逻辑。
// 参数：
//   path   文件绝对路径（也接受相对路径，按 agentId/当前 Agent 的 working_dir 解析）
//   options.agentId  已有 Agent 的 id（真实 Agent 或虚拟目录会话）
//   options.nodeId   目标节点；未给 agentId 时据此建立/复用虚拟目录会话
//   options.workingDir 与 nodeId 配合，虚拟目录会话的工作目录
// 返回 { success, path, agentId } 或 { success: false, error }。
try {
  window.__jarvisOpenFile = async (path, options = {}) => {
    const raw = String(path || '').trim()
    if (!raw) return { success: false, error: '文件路径为空' }
    let agentId = options.agentId || null
    // 未指定 Agent 时：优先按路径反查已打开的目录树（真实 Agent 或虚拟目录会话），
    // 找不到再用 nodeId + workingDir 建一个虚拟目录会话，保证文件能落到正确的节点上。
    if (!agentId) {
      const resolved = resolveAgentForPath(raw)
      if (resolved) {
        agentId = resolved.agentId
      } else if (options.nodeId && options.workingDir) {
        const created = ensureVirtualWorkspaceSession(options.nodeId, options.workingDir)
        if (!created) return { success: false, error: '无法建立工作目录会话' }
        agentId = created.agentId
      }
    }
    if (!agentId) {
      return { success: false, error: '未找到可用的工作目录，请先打开该目录所在的工作区' }
    }
    const absPath = resolveAgentRelativePath(raw, agentId)
    if (!absPath.startsWith('/')) {
      return { success: false, error: `无法解析为绝对路径: ${raw}` }
    }
    await openWorkspaceFile(absPath, agentId)
    return { success: true, path: absPath, agentId }
  }
} catch (e) {
  /* ignore */
}
// ===== 编辑器侧边栏 Git 视图（只读：提交历史/详情/diff/分支） =====
const {
  // refs
  gitLog, gitLogLoading, gitLogError, gitLogHasMore, gitLogTotal,
  gitBranches, gitTags, gitCurrentBranch, gitSelectedCommit,
  gitRangeSelectMode, gitSelectedCommits, gitPatchLoading,
  gitCommitFiles, gitCommitDetailLoading, gitSelectedFile,
  gitDiffText, gitDiffLoading, gitDiffError, gitDiffTruncated,
  gitDiffSideBySide, gitDiffShowFull,
  pluginSidebarWorkingDir, pluginActiveAgentInfo,
  gitCommitContextMenu, gitCommitInfoModal,
  // 常量
  GIT_LOG_PAGE_SIZE,
  // 函数
  isNarrowGitDiffViewport, getGitTargetAgent, getGitTargetNodeId, getGitWorkingDir,
  callGitApi, fetchGitLog, fetchGitBranches, refreshGitView,
  toggleGitCommitDetail, enterGitRangeSelect, exitGitRangeSelect, toggleGitRangeSelect,
  downloadGitPatch, viewGitTargetDiff, commitGitChanges, onDiffTitleClick, onOpenDiffFileFromMessage,
  viewGitFileDiff, ensureGitDiffFullText, layoutGitDiffEditor,
  disposeDiffEditorForPane, disposeAllDiffEditors, ensureDiffEditorForPane,
  renderDiffForPane, loadDiffForPane, togglePaneDiffSideBySide, togglePaneDiffShowFull,
  navigatePaneDiff, closePaneDiff, scheduleDiffLayout,
  gitRefClass, gitFileStatus, formatGitRelativeTime, shortGitHash,
  closeGitCommitContextMenu, openGitCommitContextMenu, copyGitCommit, copyGitCommitId,
  formatGitCommitInfo, formatGitCommitTooltip, showGitCommitInfoModal,
} = useGitView({
  EDITOR_FONT_FAMILY,
  resolveEditorTheme,
  buildNodeHttpUrl,
  fetchWithAuth,
  getGatewayAddress,
  getLanguageExtension,
  getLanguageFromFilename,
  windowWidth,
  activeWorkspaceSessionId,
  ensurePaneForView,
  findWorkspacePaneById,
  gitCustomDir,
  persistWorkspacePaneLayout,
  resolveDiffContainer,
  scheduleWorkspaceLayout,
  showWorkspacePanel,
  workspacePaneTree,
  workspaceSidebarView,
  diffContainerRefs,
  diffEditorViews,
  openWorkspaceFile,
  openFileLink,
  activePane,
  getPanePanel,
  // getter 注入（定义在调用点之后，useGitView 内部以 xxx() 二次求值）
  effectiveGitAgentId: () => effectiveGitAgentId,
  agentList: () => agentList,
  showToast: () => showToast,
  viewDiff: () => viewDiff,
  copyTextToClipboard: () => copyTextToClipboard,
  getPanelAgent: () => getPanelAgent,
  getCurrentAgentOrNull: () => getCurrentAgentOrNull,
  openMarkdownPreview: (...args) => openMarkdownPreview(...args),
  openImagePreview: (...args) => openImagePreview(...args),
})

// 目录树右键菜单项

// 触发隐藏 file input，选择要上传到指定目录的本地文件

// 调用后端创建文件/目录接口（不覆盖已存在路径）

// ===== 目录树复制/剪切/粘贴 =====

// 列出目录下的直接子项（复用 directories 接口）

// ===== 目录树拖放（HTML5 DnD）：普通拖放=移动，按住 Ctrl/⌘=复制 =====
// 硬约束：只允许在同一个目录树内操作（同一 node_id），跨 Agent/跨节点一律拒绝。
// 拖放状态：{ agentId, nodeId, path, name, kind }，仅存活于一次拖拽过程。

// 由绝对路径找到对应的已加载目录树节点（找不到返回 null，表示刷新工作目录根）

// 消息和终端
const allOutputs = ref(new Map()) // 按 agent_id 存储消息：agent_id -> outputs array
const outputs = computed(() => allOutputs.value.get(currentAgentId.value) || []) // 当前 Agent 的消息
const outputList = ref(null)
const panelOutputLists = new Map() // panelId -> outputList element
// 历史滚动监听状态：普通对象（非响应式）。渲染期间（函数 ref 回调链）对其赋值不会触发
// Vue 响应式重渲染，避免无限渲染循环（Issue #94 点击 Agent 卡死根因）。
const historyScrollState = { listenerEl: null, handler: null, debounceTimer: null }

// 从历史记录中获取指定 agent 的最后一条消息的 seq
function getAgentLastSeq(agentId) {
  try {
    const messages = historyStorage.getHistoryForAgent(agentId)
    if (messages.length === 0) return -1
    // 消息已按时间排序，取最后一条有 seq 的消息
    for (let i = messages.length - 1; i >= 0; i--) {
      if (typeof messages[i].seq === 'number') {
        return messages[i].seq
      }
    }
    return -1
  } catch (error) {
    console.error('[SYNC] Failed to get last seq for agent:', agentId, error)
    return -1
  }
}
// 输入控制
const inputText = ref('')
const inputMode = ref('multi') // 当前显示Agent的输入模式
const inputRequests = ref(new Map()) // 每个 Agent 的输入请求（key: agentId, value: {tip, mode, preset, request_id}）
const inputTip = ref('') // 当前显示Agent的输入提示
const panelInputTexts = ref(new Map()) // 每个 Panel 的输入文本（key: agentId, value: string）
const panelInputModes = ref(new Map()) // 每个 Panel 的输入模式（key: agentId, value: 'multi'|'single'）
const panelInputTips = ref(new Map()) // 每个 Panel 的输入提示（key: agentId, value: string）
const panelInputPasswords = ref(new Map()) // 每个 Panel 的密码输入标志（key: agentId, value: boolean）

const pendingInputAgentId = ref(null) // 当前待响应输入请求所属 Agent（用于聚焦正确的输入框）
const pendingConfirmAgentId = ref(null) // 当前待响应确认请求所属 Agent
const panelConfirmData = ref(new Map()) // 每个 Panel 的确认数据（key: agentId, value: {message, defaultConfirm}）
const panelAutoScrolls = ref(new Map()) // 每个 Panel 的自动滚动开关（key: agentId, value: boolean，默认 true）
const panelAutoReads = ref(new Map()) // 每个 Panel 的自动朗读开关（key: agentId, value: boolean，默认 false）
const inputBuffers = ref(new Map()) // 每个 Agent 的输入缓冲区（key: agentId, value：内容）

const COMPLETION_USAGE_STORAGE_KEY = 'jarvis_completion_usage_stats'

function loadCompletionUsageStats() {
  const savedValue = localStorage.getItem(COMPLETION_USAGE_STORAGE_KEY)
  if (!savedValue) {
    return {}
  }

  try {
    const parsedValue = JSON.parse(savedValue)
    if (!parsedValue || typeof parsedValue !== 'object' || Array.isArray(parsedValue)) {
      return {}
    }

    return Object.fromEntries(
      Object.entries(parsedValue).filter(([, count]) => Number.isInteger(count) && count > 0)
    )
  } catch {
    return {}
  }
}

function saveCompletionUsageStats(completionUsageStats) {
  localStorage.setItem(COMPLETION_USAGE_STORAGE_KEY, JSON.stringify(completionUsageStats))
}

function getCompletionUsageKey(item) {
  if (!item || typeof item.value !== 'string') {
    return ''
  }

  const normalizedValue = item.value.trim()
  if (!normalizedValue) {
    return ''
  }

  const normalizedType = typeof item.type === 'string' && item.type.trim()
    ? item.type.trim()
    : 'unknown'

  return `${normalizedType}:${normalizedValue}`
}

function getCompletionUsageCount(item) {
  const completionUsageKey = getCompletionUsageKey(item)
  if (!completionUsageKey) {
    return 0
  }

  return completionUsageStats.value[completionUsageKey] || 0
}

function getCompletionRecommendationScore(item, originalIndex = 0) {
  if (!item || typeof item !== 'object') {
    return -originalIndex
  }

  const scoreMatch = typeof item.display === 'string'
    ? item.display.match(/\((\d+)%\)$/)
    : null

  if (scoreMatch) {
    return Number(scoreMatch[1])
  }

  return -originalIndex
}

function sortCompletionItems(items = []) {
  return items
    .map((item, index) => ({
      item,
      usageCount: getCompletionUsageCount(item),
      recommendationScore: getCompletionRecommendationScore(item, index),
      originalIndex: index,
    }))
    .sort((leftItem, rightItem) => {
      if (rightItem.usageCount !== leftItem.usageCount) {
        return rightItem.usageCount - leftItem.usageCount
      }

      if (rightItem.recommendationScore !== leftItem.recommendationScore) {
        return rightItem.recommendationScore - leftItem.recommendationScore
      }

      return leftItem.originalIndex - rightItem.originalIndex
    })
    .map(({ item }) => item)
}

function recordCompletionSelection(item) {
  const completionUsageKey = getCompletionUsageKey(item)
  if (!completionUsageKey) {
    return
  }

  const nextCompletionUsageStats = {
    ...completionUsageStats.value,
    [completionUsageKey]: (completionUsageStats.value[completionUsageKey] || 0) + 1,
  }

  completionUsageStats.value = nextCompletionUsageStats
  saveCompletionUsageStats(nextCompletionUsageStats)
}

// Toast 提示
const toast = ref({
  show: false,
  message: '',
  type: 'success' // success | error | info
})

let toastTimer = null

function showToast(message, type = 'success') {
  toast.value = {
    show: true,
    message,
    type
  }
  
  if (toastTimer) {
    clearTimeout(toastTimer)
  }
  
  toastTimer = setTimeout(() => {
    toast.value.show = false
  }, 2000)
}

// 打开缓存管理面板，记录目标 Agent（点击的 Panel 所属 Agent）
function openBufferPanel(panel) {
  bufferPanelAgentId.value = panel?.agentId ?? null
  showBufferPanel.value = true
}

const hasBufferedInput = computed(() => {
  const agentId = bufferPanelAgentId.value
  return agentId ? inputBuffers.value.has(agentId) : false
})

// 监听缓存面板打开，自动加载缓存内容
watch(showBufferPanel, (newVal) => {
  if (newVal && hasBufferedInput.value) {
    const agentId = bufferPanelAgentId.value
    if (agentId && inputBuffers.value.has(agentId)) {
      bufferEditText.value = inputBuffers.value.get(agentId)
    }
  }
})

// 监听设置面板打开，自动获取节点状态
watch(showSettingsModal, (newVal) => {
  if (newVal) {
    fetchNodeStatus()
  }
})

// Panel 布局管理
const panels = ref([]) // [{ id, agentId: null }]
const activePanelId = ref(null)

// 创建新 Panel
function createPanel() {
  const panel = {
    id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    agentId: null
  }
  panels.value.push(panel)
  activePanelId.value = panel.id
}

// 关闭 Panel
function closePanel(panelId) {
  const index = panels.value.findIndex(p => p.id === panelId)
  if (index === -1) return
  const panel = panels.value[index]
  // 如果 Panel 中有 Agent，关闭 Agent 会话
  if (panel.agentId) {
    closeAgentInPanel(panelId)
  }
  panels.value.splice(index, 1)
  panelOutputLists.delete(panelId)
  sessionPanelRefs.delete(panelId)
  // 若被关闭的 Panel 正被编辑器承载，需清理悬空引用，否则编辑器会指向一个已不存在的
  // Panel（会话视图空白）。已统一为 pane 树：找到承载它的 pane，从多 tab 中移除该 tab；
  // 找不到（未分割且主区域是 session 的兜底）则回退到文件视图。
  // 注意：无论该 panel 是否为当前激活 tab，只要它被某个 pane 承载，都要从多 tab 中移除，
  // 否则会残留悬空 tab（关闭非激活 tab 时尤其明显）。
  const hostingPane = findWorkspacePaneBySessionPanelId(panelId)
  if (hostingPane) {
    // 多 tab：关闭的是该 pane 的一个 tab，从 sessionPanelIds 中移除；
    // 若该 pane 还有其他 tab 则切到相邻 tab，否则清空为 empty。
    closeSessionTabInPane(hostingPane, panelId)
  }
  if (workspaceSessionPanelId.value === panelId) {
    // 若承载 pane 还有其他 tab（已切到相邻 tab），workspaceSessionPanelId 跟随新激活 tab；
    // 否则置 null（未承载时回退文件视图）。
    const nextPanelId = hostingPane ? paneActiveSessionPanelId(hostingPane) : null
    if (nextPanelId) {
      workspaceSessionPanelId.value = nextPanelId
    } else {
      workspaceSessionPanelId.value = null
      if (!hostingPane && workspaceMainView.value === 'session') {
        setMainViewOnLeaf('file')
      }
    }
  }
  // 如果关闭的是当前激活的 Panel，激活相邻 Panel
  if (activePanelId.value === panelId) {
    if (panels.value.length > 0) {
      const newIndex = Math.min(index, panels.value.length - 1)
      const nextPanel = panels.value[newIndex]
      activePanelId.value = nextPanel.id
      // 关闭当前 Panel 时 currentAgentId 会被清空，需切回新激活 Panel 的 Agent
      if (nextPanel.agentId && currentAgentId.value !== nextPanel.agentId) {
        const nextAgent = agentList.value.find(a => a.agent_id === nextPanel.agentId)
        if (nextAgent) switchAgent(nextAgent)
      }
    } else {
      activePanelId.value = null
    }
  }
}

// 移动端返回键：关闭当前所有可见的内嵌 Panel（含终端/聊天/编辑器），回到宠物大厅。
// 移动端只允许一个内嵌 Panel，故直接关闭全部可见项即可。
function closeVisiblePanelsOnMobile() {
  if (showTerminalPanel.value) showTerminalPanel.value = false
  if (showChatPanel.value) showChatPanel.value = false
  if (showWorkspacePanel.value) closeWorkspacePanel()
  for (const panel of [...panels.value]) {
    closePanel(panel.id)
  }
}

// 关闭 Panel 中的 Agent（保留 Panel）
function closeAgentInPanel(panelId) {
  const panel = panels.value.find(p => p.id === panelId)
  if (!panel || !panel.agentId) return
  const agentId = panel.agentId
  panel.agentId = null
  panelOutputLists.delete(panelId)
  // 清除该 Agent 的 Panel 内嵌确认数据
  panelConfirmData.value.delete(agentId)
  // 清除该 Agent 的 Panel 自动滚动开关
  panelAutoScrolls.value.delete(agentId)
  // 清除该 Agent 的 Panel 自动朗读开关
  panelAutoReads.value.delete(agentId)
  // 清除该 Agent 的 Panel 输入状态
  panelInputTexts.value.delete(agentId)
  panelInputTips.value.delete(agentId)
  panelInputModes.value.delete(agentId)
  // 如果关闭的是当前 Agent，清空当前 Agent ID
  if (currentAgentId.value === agentId) {
    currentAgentId.value = null
  }
}

// 激活 Panel
function activatePanel(panelId) {
  activePanelId.value = panelId
  const panel = panels.value.find(p => p.id === panelId)
  if (panel && panel.agentId) {
    // 如果 Panel 中有 Agent，切换当前 Agent
    const agent = agentList.value.find(a => a.agent_id === panel.agentId)
    if (agent) {
      switchAgent(agent)
    }
  }
}

// 已分割时把 Agent 打开到「激活 pane」中（需求：新建 Panel 落在激活区域；
// 多 tab：若该区域已是 session 视图，则追加新 tab，不破坏布局）。
// 返回 true 表示已处理。
// 说明：只操作激活 pane，绝不动其他 pane 承载的 Panel（否则会把别的区域的会话清掉）。
// 注意：激活 pane 已承载 Agent 会话时不再覆盖，而是追加 tab（多 tab 语义），
// 避免命令面板/侧边栏切换 Agent 时把当前会话覆盖掉。
// 优先在「空白区域」打开 Agent：若存在 empty pane，把该 pane 切换为 session 视图承载 Agent。
// 返回是否成功（无 empty pane 时返回 false，由调用方走原有逻辑）。
function openAgentInEmptyPane(agent) {
  if (!agent) return false
  const emptyPane = findEmptyWorkspacePane()
  if (!emptyPane) return false
  const targetPanel = {
    id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    agentId: agent.agent_id
  }
  panels.value.push(targetPanel)
  activePanelId.value = targetPanel.id
  workspaceSessionPanelId.value = targetPanel.id
  setActivePaneViewForPane(emptyPane, 'session', targetPanel.id)
  activateWorkspacePane(emptyPane.id)
  switchAgent(agent)
  nextTick(() => maybeStartTour('panel'))
  return true
}

function openAgentInActivePane(agent) {
  // 优先利用已有空白区域（empty pane），避免在 session 面板追加标签
  if (openAgentInEmptyPane(agent)) return true
  const activePaneLeaf = activePane.value
  if (!activePaneLeaf) return false
  // 激活 pane 已承载的 Panel
  const hostedPanel = activePaneLeaf.view === 'session' && paneActiveSessionPanelId(activePaneLeaf)
    ? panels.value.find(p => p.id === paneActiveSessionPanelId(activePaneLeaf))
    : null
  // 激活 pane 已承载 Agent 会话：不覆盖。承载的正是该 Agent 则无需操作（已显示）；
  // 否则追加新 tab（多 tab 语义），保留当前会话。
  if (hostedPanel) {
    if (hostedPanel.agentId === agent.agent_id) {
      activateWorkspacePane(activePaneLeaf.id)
      return true
    }
    // 空 tab（agentId 为 null，如「+」新建的空标签页）：把 Agent 放入该 tab，而非追加新 tab
    if (!hostedPanel.agentId) {
      hostedPanel.agentId = agent.agent_id
      activePanelId.value = hostedPanel.id
      workspaceSessionPanelId.value = hostedPanel.id
      activateSessionTabInPane(activePaneLeaf, hostedPanel.id)
      activateWorkspacePane(activePaneLeaf.id)
      switchAgent(agent)
      nextTick(() => maybeStartTour('panel'))
      return true
    }
    // 追加 tab：新建 Panel 并作为 tab 加入激活 pane
    const targetPanel = {
      id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      agentId: agent.agent_id
    }
    panels.value.push(targetPanel)
    activePanelId.value = targetPanel.id
    workspaceSessionPanelId.value = targetPanel.id
    addSessionTabToPane(activePaneLeaf, targetPanel.id)
    activateSessionTabInPane(activePaneLeaf, targetPanel.id)
    switchAgent(agent)
    nextTick(() => maybeStartTour('panel'))
    return true
  }
  // 激活 pane 已是 session 视图（如空 tab / 空 session pane）：直接追加 tab，不分割
  if (activePaneLeaf.view === 'session') {
    const targetPanel = {
      id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      agentId: agent.agent_id
    }
    panels.value.push(targetPanel)
    activePanelId.value = targetPanel.id
    workspaceSessionPanelId.value = targetPanel.id
    addSessionTabToPane(activePaneLeaf, targetPanel.id)
    activateSessionTabInPane(activePaneLeaf, targetPanel.id)
    switchAgent(agent)
    nextTick(() => maybeStartTour('panel'))
    return true
  }
  // 激活 pane 是文件/空区域：新建 Panel 落在激活 pane（覆盖文件视图是合理的）
  const targetPanel = {
    id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    agentId: agent.agent_id
  }
  panels.value.push(targetPanel)
  activePanelId.value = targetPanel.id
  workspaceSessionPanelId.value = targetPanel.id
  // 空则原地、已有承载该 Panel 的 pane 则复用、否则分割（不覆盖当前区域）
  ensurePaneForView('session', targetPanel.id)
  switchAgent(agent)
  nextTick(() => maybeStartTour('panel'))
  return true
}

// 已分割且激活 pane 已承载 Agent 会话时：开新面板（新 pane），保留当前会话。
// 新建 Panel 并让 ensurePaneForView 分割新 pane 承载它（不覆盖激活 pane 的会话）。
// 调用方需保证 agent 不在任何既有 Panel 中（openAgentInActivePane 的各调用点均已提前处理）。
function openAgentInNewPane(agent, direction) {
  if (!agent) return
  const targetPanel = {
    id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    agentId: agent.agent_id
  }
  panels.value.push(targetPanel)
  activePanelId.value = targetPanel.id
  workspaceSessionPanelId.value = targetPanel.id
  // 空则原地、已有承载该 Panel 的 pane 则复用、否则分割（不覆盖当前区域）
  ensurePaneForView('session', targetPanel.id, direction)
  switchAgent(agent)
  nextTick(() => maybeStartTour('panel'))
}

// 在 Panel 中打开 Agent（替代 switchAgent）
function openAgentInPanel(agent, panelId = null) {
  // 所有内嵌 Panel 都只在编辑器内部渲染：从宠物大厅等入口打开 Agent 时，
  // 必须确保编辑器处于打开状态，否则 Panel 会失去宿主而不可见。
  showWorkspacePanel.value = true
  // 移动端不支持多 Panel，直接切换
  if (windowWidth.value <= 768) {
    // 从大厅进入 Panel 时推送一条历史状态，使移动端返回键能关闭 Panel 回到大厅
    // （已有可见 Panel 时不重复推送，避免返回键需要多按几次）
    if (hasNoPanel.value) {
      pushOverlayState()
    }
    // 确保至少有一个 Panel 存在
    if (panels.value.length === 0) {
      createPanel()
    }
    // 将 Agent 放入当前激活的 Panel
    const targetPanel = panels.value.find(p => p.id === activePanelId.value) || panels.value[0]
    if (targetPanel) {
      targetPanel.agentId = agent.agent_id
      // 内嵌 Panel 只在编辑器内部渲染：必须把该 Panel 交给编辑器主区域的会话视图承载，
      // 否则 Panel 失去宿主而不可见（移动端从大厅双击宠物即此路径）。
      workspaceSessionPanelId.value = targetPanel.id
      setWorkspaceMainView('session')
    }
    switchAgent(agent)
    return
  }
  // 已统一为 pane 树：把 Agent 路由到「激活 pane」中打开（未分割时 activePane 即唯一 leaf）。
  // 否则 Panel 会作为 panel-grid 的整格子项渲染到编辑器外面，用户感知为「Agent 的 panel 跑出编辑器」。
  const existingPanel = panels.value.find(p => p.agentId === agent.agent_id)
  if (existingPanel) {
    const hostingPane = findWorkspacePaneBySessionPanelId(existingPanel.id)
    if (hostingPane) {
      // 多 tab：先把目标 tab 设为该 pane 的激活 tab，再激活 pane
      activateSessionTabInPane(hostingPane, existingPanel.id)
      activateWorkspacePane(hostingPane.id)
    } else {
      // 空则原地、否则分割（不覆盖当前区域）
      ensurePaneForView('session', existingPanel.id)
    }
    activePanelId.value = existingPanel.id
    switchAgent(agent)
    workspaceSessionPanelId.value = existingPanel.id
    return
  }
  // 显式指定 panelId（如命令面板）：直接把它放到激活 pane。
  if (panelId) {
    const targetPanel = panels.value.find(p => p.id === panelId)
    if (targetPanel) {
      targetPanel.agentId = agent.agent_id
      activePanelId.value = targetPanel.id
      workspaceSessionPanelId.value = targetPanel.id
      // 空则原地、已有承载该 Panel 的 pane 则复用、否则分割（不覆盖当前区域）
      ensurePaneForView('session', targetPanel.id)
      switchAgent(agent)
      return
    }
  }
  // 需求：新建的 Panel 落在「激活 pane」里；若该 pane 已有 Panel，则关闭旧的、新的覆盖。
  openAgentInActivePane(agent)
}

// 「在当前 Panel 中打开 Agent」：命令面板按 Enter 时使用
// - Agent 已在某个 Panel 中：激活该 Panel
// - 否则放入当前激活的 Panel（覆盖其中已有的 Agent）；没有 Panel 时创建
function openAgentInCurrentPanel(agent) {
  if (!agent) return
  // 移动端不支持多 Panel，直接切换
  if (windowWidth.value <= 768) {
    openAgentInPanel(agent)
    return
  }
  // 内嵌 Panel 只在编辑器内部渲染：必须确保编辑器打开、且 Panel 被编辑器承载，
  // 否则 Panel 失去宿主而不可见（编辑器停在文件视图或已分割时尤其明显）。
  showWorkspacePanel.value = true
  const existingPanel = panels.value.find(p => p.agentId === agent.agent_id)
  if (existingPanel) {
    // 已统一为 pane 树：把承载该 Panel 的 pane 设为激活；未承载则放进激活 pane。
    const hostingPane = findWorkspacePaneBySessionPanelId(existingPanel.id)
    if (hostingPane) {
      // 多 tab：先把目标 tab 设为该 pane 的激活 tab，再激活 pane
      activateSessionTabInPane(hostingPane, existingPanel.id)
      activateWorkspacePane(hostingPane.id)
    } else {
      // 空则原地、否则分割（不覆盖当前区域）
      ensurePaneForView('session', existingPanel.id)
    }
    activePanelId.value = existingPanel.id
    workspaceSessionPanelId.value = existingPanel.id
    switchAgent(agent)
    return
  }
  // 已统一为 pane 树：把 Agent 放进「激活 pane」。
  // 多 tab 语义：命令面板 Enter = 在当前 tab 覆盖打开（保持现状），
  // 即替换激活 pane 的「激活 tab」承载的 Agent，tab 数量不变、其他 tab 不受影响。
  const activePaneLeaf = activePane.value
  if (activePaneLeaf && activePaneLeaf.view === 'session') {
    // 优先利用已有空白区域（empty pane），避免覆盖激活 tab 的会话
    if (openAgentInEmptyPane(agent)) return
    const activeTabPanelId = paneActiveSessionPanelId(activePaneLeaf)
    if (activeTabPanelId) {
      const activeTabPanel = panels.value.find(p => p.id === activeTabPanelId)
      if (activeTabPanel) {
        // 覆盖激活 tab：替换其 agentId（会话容器复用，Agent 会话本身仍在后台）
        activeTabPanel.agentId = agent.agent_id
        activePanelId.value = activeTabPanelId
        workspaceSessionPanelId.value = activeTabPanelId
        activateWorkspacePane(activePaneLeaf.id)
        switchAgent(agent)
        return
      }
    }
  }
  // 激活 pane 是文件/空区域：新建 Panel 落在激活 pane（覆盖文件视图是合理的）
  openAgentInActivePane(agent)
}

// 「在新的 Panel 中打开 Agent」：命令面板按 Tab 时使用（显式分屏入口）
// - Agent 已在某个 Panel 中：激活它（避免重复打开同一 Agent）
// - 否则新建 Panel 并分割新 pane 承载（分屏，不破坏当前布局）
function openAgentInNewPanel(agent, direction) {
  if (!agent) return
  if (windowWidth.value <= 768) {
    openAgentInPanel(agent)
    return
  }
  const existingPanel = panels.value.find(p => p.agentId === agent.agent_id)
  if (existingPanel) {
    // 已统一为 pane 树：把承载该 Panel 的 pane 设为激活；未承载（如该 pane 已被关闭、
    // 但 Panel 仍残留在 panels 中）则重新分割/复用 pane 承载，避免「点了没反应」。
    const hostingPane = findWorkspacePaneBySessionPanelId(existingPanel.id)
    if (hostingPane) {
      // 多 tab：先把目标 tab 设为该 pane 的激活 tab，再激活 pane
      activateSessionTabInPane(hostingPane, existingPanel.id)
      activateWorkspacePane(hostingPane.id)
    } else {
      // 空则原地、否则分割（不覆盖当前区域）
      ensurePaneForView('session', existingPanel.id)
    }
    activePanelId.value = existingPanel.id
    workspaceSessionPanelId.value = existingPanel.id
    switchAgent(agent)
    return
  }
  openAgentInNewPane(agent, direction)
}

// 「水平拆分打开 Agent」：与 openAgentInNewPanel 一致，但强制左右分屏（row 方向）
function openAgentInNewPanelHorizontal(agent) {
  openAgentInNewPanel(agent, 'row')
}
// 「垂直拆分打开 Agent」：与 openAgentInNewPanel 一致，但强制上下分屏（column 方向）
function openAgentInNewPanelVertical(agent) {
  openAgentInNewPanel(agent, 'column')
}

// 获取 Panel 中的 Agent
function getPanelAgent(panel) {
  if (!panel || !panel.agentId) return null
  return agentList.value.find(a => a.agent_id === panel.agentId) || null
}

// 文件标签栏：每个 pane 一个独立的滚动控制器（与 session 标签栏共用 useTabStripScroll）。
// 标签多时支持滚轮横向滚动 + 左右溢出箭头，并保证「激活标签始终在可视区内」。
// 控制器按 paneId 惰性创建并缓存在普通 Map 中（内部状态是 ref，模板读取仍响应式）。
const paneTabStrips = new Map()  // paneId -> useTabStripScroll 实例
const paneTabStripRefs = new Map()  // paneId -> 标签滚动容器 DOM
function paneTabStrip(paneId) {
  let strip = paneTabStrips.get(paneId)
  if (!strip) {
    strip = useTabStripScroll({
      activeKey: () => workspaceViewPanes.get(paneId) || null,
      getElement: () => paneTabStripRefs.get(paneId) || null,
    })
    paneTabStrips.set(paneId, strip)
  }
  return strip
}
function setPaneTabStripRef(paneId, el) {
  if (el) paneTabStripRefs.set(paneId, el)
  else paneTabStripRefs.delete(paneId)
}
// 收集所有 file pane 的 id（深度优先）
function collectFilePaneIds(node, out = []) {
  if (!node) return out
  if (node.type === 'split') {
    for (const child of node.children || []) collectFilePaneIds(child, out)
  } else if (node.view === 'file') {
    out.push(node.id)
  }
  return out
}
// 标签集合 / 激活标签变化后：重算溢出状态，并把激活标签滚入可视区。
// 这样无论「点击标签」「点击编辑器内容」「关闭标签后落到相邻标签」，高亮标签都不会藏在视野外。
// 注意：必须按 pane 精确比较，只在「该 pane 的标签集合或激活标签」真正变化时才滚动。
// 若只依赖标签数量，标签重命名/Agent 状态刷新等会改变标签内容却不改变数量，
// 每次都会触发 scrollActiveIntoView 把用户手动滚到的位置强行拉回激活标签。
const paneTabSignatures = new Map()  // paneId -> 标签集合 + 激活标签签名
watch(
  () => {
    const ids = collectFilePaneIds(workspacePaneTree.value)
    const sigs = new Map()
    for (const paneId of ids) {
      const tabs = workspacePaneTabs.has(paneId) ? workspacePaneTabs.get(paneId) : []
      const paths = tabs.map(t => t.path).join('\n')
      sigs.set(paneId, `${workspaceViewPanes.get(paneId) || ''}\u0000${paths}`)
    }
    return sigs
  },
  (sigs) => {
    const changed = []
    for (const [paneId, sig] of sigs) {
      if (paneTabSignatures.get(paneId) !== sig) changed.push(paneId)
    }
    // 清理已不存在的 pane，避免 Map 无限增长
    for (const paneId of [...paneTabSignatures.keys()]) {
      if (!sigs.has(paneId)) paneTabSignatures.delete(paneId)
    }
    for (const [paneId, sig] of sigs) paneTabSignatures.set(paneId, sig)
    if (changed.length === 0) return
    nextTick(() => {
      for (const paneId of changed) {
        const strip = paneTabStrips.get(paneId)
        if (!strip) continue
        strip.updateOverflow()
        strip.scrollActiveIntoView()
      }
    })
  },
)

// ===== session 多 tab：tab 栏数据与事件 =====
// 生成某 pane 的 session tab 列表（[{ panelId, label }]），供 WorkspacePaneHeader 渲染。
function getPaneSessionTabs(pane) {
  if (!pane || pane.view !== 'session') return null
  return paneSessionPanelIds(pane)
    .map(panelId => {
      const panel = panels.value.find(p => p.id === panelId)
      const agent = panel ? getPanelAgent(panel) : null
      return {
        panelId,
        label: agent ? (agent.name || agent.agent_id) : '会话',
        // 状态用于 tab 背景色：running / stopped / waiting_*（无 agent 时为 null）
        status: agent ? getStatusClass(agent) : null,
      }
    })
    .filter(tab => tab.panelId)
}

// 点击 pane 内容区（编辑器 / 会话正文）时，把该 pane 的激活标签滚入标签栏可视区。
// 编辑器标签栏由 App 侧的 paneTabStrip 管理；session 标签栏在 WorkspacePaneHeader 内部，
// 通过 ref 直接调用其暴露的 scrollActiveTabIntoView。
const paneHeaderRefs = new Map()  // paneId -> WorkspacePaneHeader 组件实例
function setPaneHeaderRef(paneId, comp) {
  if (comp) paneHeaderRefs.set(paneId, comp)
  else paneHeaderRefs.delete(paneId)
}
function onPaneContentMousedown(paneId) {
  const strip = paneTabStrips.get(paneId)
  if (strip) strip.scrollActiveIntoView()
  const header = paneHeaderRefs.get(paneId)
  if (header && typeof header.scrollActiveTabIntoView === 'function') header.scrollActiveTabIntoView()
}

// ===== 拖动吸附（VS Code 式）：拖动 pane 标题栏到另一 pane 的边缘/中心 =====
// 拖动源与落点由 App 统一维护，经 props 递归透传给 WorkspacePaneTree 渲染高亮。
const paneDragSourceId = ref(null)
const paneDropTarget = ref(null)
function onPaneDragStart(paneId) {
  paneDragSourceId.value = paneId
  paneDropTarget.value = null
}
function onPaneDragEnd() {
  paneDragSourceId.value = null
  paneDropTarget.value = null
}
// 落点变化（dragover 持续触发）：仅更新高亮，不执行移动（移动只在 drop 时发生）
function onPaneDrop() {
  const [sourcePaneId, targetPaneId, position] = arguments
  if (!sourcePaneId || !targetPaneId) {
    paneDropTarget.value = null
    return
  }
  const cur = paneDropTarget.value
  if (cur && cur.paneId === targetPaneId && cur.position === position) return
  paneDropTarget.value = { paneId: targetPaneId, position }
}
// drop：执行移动并清理拖拽状态
function onPaneDropCommit(sourcePaneId, targetPaneId, position) {
  onPaneDragEnd()
  if (!sourcePaneId || !targetPaneId || sourcePaneId === targetPaneId) return
  moveWorkspacePane(sourcePaneId, targetPaneId, position)
}

// ===== tab 拖动（拖出成新 pane / 并入同类 pane）=====
// tabDragInfo: { kind: 'session'|'file', sourcePaneId, payload: { panelId }|{ path } }
const tabDragInfo = ref(null)
function onEditorTabDragStart(event, paneId, path) {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  try {
    event.dataTransfer.setData('application/x-jarvis-workspace-file-tab', path)
    event.dataTransfer.setData('text/plain', path)
  } catch (e) { /* 忽略：dataTransfer 受限时仍可通过 tabDragInfo 传递 */ }
  tabDragInfo.value = { kind: 'file', sourcePaneId: paneId, payload: { path } }
}
function onSessionTabDragStart(paneId, panelId) {
  tabDragInfo.value = { kind: 'session', sourcePaneId: paneId, payload: { panelId } }
}
function onTabDragEnd() {
  tabDragInfo.value = null
}
// tab 落点：拖到同类 pane 或空 pane 上并入；否则（非同类）拆成新 pane。
function onTabDrop(targetPaneId, position) {
  const info = tabDragInfo.value
  onTabDragEnd()
  if (!info || !targetPaneId) return
  const { kind, sourcePaneId, payload } = info
  const target = findWorkspacePaneById(workspacePaneTree.value, targetPaneId)
  // 同类 pane 或空 pane 且非源 pane 自身 → 并入（空 pane 转为对应类型）；否则拆新 pane（默认分割到源 pane 右侧）
  const targetIsEmpty = target && target.type === 'leaf' && target.view === 'empty'
  const sameKind = target && target.type === 'leaf' && target.view === (kind === 'session' ? 'session' : 'file')
  if ((sameKind || targetIsEmpty) && targetPaneId !== sourcePaneId) {
    if (moveTabToPane(sourcePaneId, targetPaneId, kind, payload)) return
  }
  // 拖回源 pane 自身：不处理
  if (targetPaneId === sourcePaneId) return
  detachTabToNewPane(sourcePaneId, kind, payload, 'right')
}

// 点击 tab：激活该 pane 的对应 tab，并同步 activePanelId / switchAgent
function onActivateSessionTab(paneId, panelId) {
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!pane) return
  activateSessionTabInPane(pane, panelId)
  activateWorkspacePane(paneId)
  const panel = panels.value.find(p => p.id === panelId)
  if (panel) {
    activePanelId.value = panelId
    workspaceSessionPanelId.value = panelId
    if (panel.agentId) {
      const agent = agentList.value.find(a => a.agent_id === panel.agentId)
      if (agent) switchAgent(agent)
    }
  }
}

// 关闭 tab：关闭该 pane 的对应 tab（Agent 会话仍在后台，可从侧边栏重新打开）
function onCloseSessionTab(paneId, panelId) {
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!pane) return
  // 若关闭的是激活 tab，closeSessionTabInPane 会自动切到相邻 tab
  const wasActive = paneActiveSessionPanelId(pane) === panelId
  closeSessionTabInPane(pane, panelId)
  if (wasActive) {
    // 关闭激活 tab 后，切到新激活 tab 对应的 Agent
    const nextPanelId = paneActiveSessionPanelId(pane)
    if (nextPanelId) {
      activePanelId.value = nextPanelId
      workspaceSessionPanelId.value = nextPanelId
      const nextPanel = panels.value.find(p => p.id === nextPanelId)
      if (nextPanel && nextPanel.agentId) {
        const nextAgent = agentList.value.find(a => a.agent_id === nextPanel.agentId)
        if (nextAgent) switchAgent(nextAgent)
      }
    } else {
      // 该 pane 已无任何 tab：清空激活状态
      activePanelId.value = null
      workspaceSessionPanelId.value = null
    }
  }
}

// ===== session 标签栏右键菜单：关闭右侧所有 / 关闭除当前所有 / 关闭所有 =====
const sessionTabContextMenu = ref({ visible: false, x: 0, y: 0, paneId: null, panelId: null })

function closeSessionTabContextMenu() {
  if (sessionTabContextMenu.value.visible) {
    sessionTabContextMenu.value = { ...sessionTabContextMenu.value, visible: false }
  }
}

function openSessionTabContextMenu(paneId, panelId, event) {
  if (!panelId) return
  const MENU_W = 220
  const MENU_H = 200
  let x = event?.clientX || 0
  let y = event?.clientY || 0
  if (x + MENU_W > window.innerWidth) x = Math.max(window.innerWidth - MENU_W, 0)
  if (y + MENU_H > window.innerHeight) y = Math.max(window.innerHeight - MENU_H, 0)
  sessionTabContextMenu.value = {
    visible: true,
    x,
    y,
    paneId: paneId || null,
    panelId,
  }
  // 点击空白处关闭（与编辑器标签栏右键菜单同款：pointerdown 一次即解绑）
  document.addEventListener('pointerdown', closeSessionTabContextMenu, { once: true })
}

// 当前右键菜单对应的 session tab panelId 列表（按显示顺序）
function getSessionTabContextPanelIds() {
  const menu = sessionTabContextMenu.value
  if (!menu.paneId) return []
  const pane = findWorkspacePaneById(workspacePaneTree.value, menu.paneId)
  return pane ? paneSessionPanelIds(pane) : []
}

const sessionTabContextActions = computed(() => {
  const ids = getSessionTabContextPanelIds()
  const index = ids.indexOf(sessionTabContextMenu.value.panelId)
  const hasRight = index >= 0 && index < ids.length - 1
  const hasOthers = ids.length > 1
  const hasStopped = ids.some(pid => isSessionPanelAgentStopped(pid))
  return [
    { id: 'close-right', icon: '⇥', label: '关闭右侧所有', enabled: hasRight },
    { id: 'close-others', icon: '◎', label: '关闭除当前所有', enabled: hasOthers },
    { id: 'close-stopped', icon: '⏹', label: '关闭已停止', enabled: hasStopped },
    { id: 'close-all', icon: '✕', label: '关闭所有', enabled: hasOthers },
  ]
})

// 判断某个 session panel 对应的 Agent 是否已停止（用于「关闭已停止」）
function isSessionPanelAgentStopped(panelId) {
  const panel = panels.value.find(p => p.id === panelId)
  const agent = panel ? getPanelAgent(panel) : null
  return Boolean(agent) && getStatusClass(agent) === 'stopped'
}

function runSessionTabContextAction(act) {
  if (!act || act.enabled === false) return
  const menu = { ...sessionTabContextMenu.value }
  const pane = menu.paneId ? findWorkspacePaneById(workspacePaneTree.value, menu.paneId) : null
  if (!pane) {
    closeSessionTabContextMenu()
    return
  }
  const ids = paneSessionPanelIds(pane)
  const index = ids.indexOf(menu.panelId)
  if (index === -1) {
    closeSessionTabContextMenu()
    return
  }

  let targets = []
  if (act.id === 'close-right') {
    targets = ids.slice(index + 1)
  } else if (act.id === 'close-others') {
    targets = ids.filter(p => p !== menu.panelId)
  } else if (act.id === 'close-stopped') {
    targets = ids.filter(pid => isSessionPanelAgentStopped(pid))
  } else if (act.id === 'close-all') {
    targets = ids.slice()
  }
  closeSessionTabContextMenu()
  if (!targets.length) return

  // 逐个关闭（closeSessionTabInPane 内部已处理激活 tab 切换与 pane 清空）
  for (const panelId of targets) {
    closeSessionTabInPane(pane, panelId)
  }
  // 批量关闭后同步激活状态到新激活 tab（若 pane 已空则清空）
  const nextPanelId = paneActiveSessionPanelId(pane)
  if (nextPanelId) {
    activePanelId.value = nextPanelId
    workspaceSessionPanelId.value = nextPanelId
    const nextPanel = panels.value.find(p => p.id === nextPanelId)
    if (nextPanel && nextPanel.agentId) {
      const nextAgent = agentList.value.find(a => a.agent_id === nextPanel.agentId)
      if (nextAgent) switchAgent(nextAgent)
    }
  } else {
    activePanelId.value = null
    workspaceSessionPanelId.value = null
  }
}

// 追加空 tab：在当前 pane 创建一个空 panel 并作为新 tab，然后打开命令面板
// 列出「未打开的 Agent」供选择放入该 tab（一步到位，不再需要手动从侧边栏拖）。
function onAddSessionTab(paneId) {
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!pane) return
  const targetPanel = {
    id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    agentId: null
  }
  panels.value.push(targetPanel)
  activePanelId.value = targetPanel.id
  workspaceSessionPanelId.value = targetPanel.id
  addSessionTabToPane(pane, targetPanel.id)
  activateSessionTabInPane(pane, targetPanel.id)
  activateWorkspacePane(paneId)
  // 记录目标空 tab，命令面板选中 Agent 后放入它
  pendingAddSessionPanelId = targetPanel.id
  openCommandPalette('a>', 'unopened')
}

// 「+」新建空 tab 后，命令面板选中的 Agent 要放入的目标 tab（选中后清空）
let pendingAddSessionPanelId = null

// 获取 Panel 的消息列表
function getPanelMessages(panel) {
  if (!panel || !panel.agentId) return []
  return allOutputs.value.get(panel.agentId) || []
}

// 获取 Panel 的输入文本
function getPanelInputText(panel) {
  if (!panel || !panel.agentId) return ''
  return panelInputTexts.value.get(panel.agentId) || ''
}

// 获取 Panel 的输入模式
function getPanelInputMode(panel) {
  if (!panel || !panel.agentId) return 'multi'
  return panelInputModes.value.get(panel.agentId) || 'multi'
}

// 获取 Panel 的输入提示
function getPanelInputTip(panel) {
  if (!panel || !panel.agentId) return ''
  return panelInputTips.value.get(panel.agentId) || ''
}

// 获取 Panel 的密码输入标志
function getPanelInputPassword(panel) {
  if (!panel || !panel.agentId) return false
  return panelInputPasswords.value.get(panel.agentId) || false
}

// 获取 Panel 的输入请求
function getPanelInputRequest(panel) {
  if (!panel || !panel.agentId) return null
  return inputRequests.value.get(panel.agentId) || null
}

// 获取 Panel 的 Agent 状态
function getPanelAgentStatus(panel) {
  if (!panel || !panel.agentId) return null
  return agentStatuses.value.get(panel.agentId) || null
}

// 获取 Panel 的确认数据
function getPanelConfirmData(panel) {
  if (!panel || !panel.agentId) return null
  return panelConfirmData.value.get(panel.agentId) || null
}

// 获取 Panel 的自动滚动开关状态
function getPanelAutoScroll(panel) {
  if (!panel || !panel.agentId) return true
  return panelAutoScrolls.value.get(panel.agentId) !== false
}

// 切换 Panel 的自动滚动开关
function togglePanelAutoScroll(panel, value) {
  if (!panel || !panel.agentId) return
  panelAutoScrolls.value.set(panel.agentId, value)
}

// 判断指定 Agent 是否启用自动滚动（默认 true）
function isAutoScrollEnabled(agentId) {
  if (!agentId) return true
  return panelAutoScrolls.value.get(agentId) !== false
}

// 获取 Panel 的自动朗读开关状态（默认 false）
function getPanelAutoRead(panel) {
  if (!panel || !panel.agentId) return false
  return panelAutoReads.value.get(panel.agentId) === true
}

// 切换 Panel 的自动朗读开关
function togglePanelAutoRead(panel, value) {
  if (!panel || !panel.agentId) return
  panelAutoReads.value.set(panel.agentId, value)
  if (!value) {
    stopAutoRead()
  }
}

// 判断指定 Agent 是否启用自动朗读（默认 false）
function isAutoReadEnabled(agentId) {
  if (!agentId) return false
  return panelAutoReads.value.get(agentId) === true
}
// 音频提示 / 自动朗读 / 系统通知（拆自独立 composable）
const {
  autoReadSupported,
  notifyInputRequest,
  playChatNotificationSound,
  stopAutoRead,
  handleAutoRead,
  sendSystemNotification,
} = useAudioNotifications({
  sessionPanelRefs,
  allOutputs,
  panelInputTips,
  panels,
  isAutoReadEnabled,
})
// 历史输入管理（拆自独立 composable）
const {
  inputHistory,
  lobbyHistoryIndex,
  lobbyHistoryTemp,
  loadInputHistory,
  saveToHistory,
  navigateHistory,
  onLobbyHistoryNav,
} = useInputHistory({
  inputText,
  panelInputTexts,
})
// Panel 会话面板（状态 + 交互），从 App.vue 拆出到 composables/usePanel.js
// 依赖 showWorkspacePanel/sessionPanelRefs/panels/activePanelId/historyScroll*/inputMode/inputText/
// panelInputTexts/inputBuffers/getPanelAgent/getPanelInputMode/saveToHistory/navigateHistory 等，
// 须在其定义之后调用；sendMessageToAgent/loadHistoryMessages/agentList/currentAgentId/agentStatuses/
// completion*/streamingMessages/isLoadingHistory/hasMoreHistory/terminals/terminalHosts/setTerminalRef/
// appendOutput/uploadImageToNode/closeBufferPanelIfForAgent/sendBufferedInput/sendConfirmResult/
// handlePanelConfirm/handlePanelCancelConfirm/isCursorAtFirstLine/isCursorAtLastLine/maybeStartTour/chatName
// 定义在调用点之后，以 getter 形式注入（内部二次求值）。
const {
  getPanelTerminals,
  getPanelTerminalHosts,
  getPanelInputDisabled,
  getPanelWaitingMultiDisabled,
  getPanelStreamingMessages,
  getPanelHistoryState,
  getPanelLayout,
  getPanelHasBufferedInput,
  sendFromPanel,
  completeFromPanel,
  openCompletionsFromPanel,
  onLobbyOpenCompletions,
  handlePanelInputChange,
  handlePanelKeydown,
  handlePanelPaste,
  clearBufferFromPanel,
  setupHistoryScrollListener,
  setPanelOutputList,
  savePanelScrollTop,
  setPanelTerminalRef,
  workspaceHostsChat,
  workspaceHostsTerminal,
  workspaceHostsSession,
  workspaceSessionPanelId,
  workspaceHostedPanel,
  workspaceSessionPanel,
  visibleSessionAgentIds,
  embeddedPanelCount,
  hasNoPanel,
  agentListLoaded,
  panelGridStyle,
} = usePanel({
  // 直传（定义在本调用点之前）
  showWorkspacePanel,
  sessionPanelRefs,
  panels,
  activePanelId,
  historyScrollState,
  panelOutputLists,
  outputList,
  inputMode,
  inputText,
  inputRequests,
  panelInputTexts,
  inputTip,
  panelInputModes,
  panelInputTips,
  panelConfirmData,
  inputBuffers,
  sortCompletionItems,
  getPanelAgent,
  getPanelInputMode,
  saveToHistory,
  navigateHistory,
  username,
  getGatewayAddress,
  buildNodeHttpUrl,
  fetchWithAuth,
  windowWidth,
  findWorkspacePaneByView,
  findWorkspacePaneBySessionPanelId,
  workspaceMainView,
  workspacePaneTree,
  // getter 注入（定义在调用点之后，usePanel 内部以 xxx() 二次求值）
  sendMessageToAgentGetter: () => sendMessageToAgent,
  loadHistoryMessagesGetter: () => loadHistoryMessages,
  agentListGetter: () => agentList,
  currentAgentIdGetter: () => currentAgentId,
  agentStatusesGetter: () => agentStatuses,
  maybeStartTourGetter: () => maybeStartTour,
  chatNameGetter: () => chatName,
  completionAgentIdGetter: () => completionAgentId,
  completionSourceGetter: () => completionSource,
  completionCursorPosGetter: () => completionCursorPos,
  completionHasAtSymbolGetter: () => completionHasAtSymbol,
  completionSearchGetter: () => completionSearch,
  showCompletionsGetter: () => showCompletions,
  completionsGetter: () => completions,
  completionSearchInputGetter: () => completionSearchInput,
  selectedIndexGetter: () => selectedIndex,
  streamingMessagesGetter: () => streamingMessages,
  isLoadingHistoryGetter: () => isLoadingHistory,
  hasMoreHistoryGetter: () => hasMoreHistory,
  terminalsGetter: () => terminals,
  terminalHostsGetter: () => terminalHosts,
  setTerminalRefGetter: () => setTerminalRef,
  appendOutputGetter: () => appendOutput,
  uploadImageToNodeGetter: () => uploadImageToNode,
  closeBufferPanelIfForAgentGetter: () => closeBufferPanelIfForAgent,
  sendBufferedInputGetter: () => sendBufferedInput,
  sendConfirmResultGetter: () => sendConfirmResult,
  handlePanelConfirmGetter: () => handlePanelConfirm,
  handlePanelCancelConfirmGetter: () => handlePanelCancelConfirm,
  isCursorAtFirstLineGetter: () => isCursorAtFirstLine,
  isCursorAtLastLineGetter: () => isCursorAtLastLine,
  getPanelAutoScrollGetter: () => getPanelAutoScroll,
})

// 发送消息到指定 Agent
function sendMessageToAgent(message, agentId = null) {
  const targetAgentId = agentId || currentAgentId.value
  if (!targetAgentId) {
    console.warn('[SEND] No agent ID, cannot send message')
    return
  }

  const ws = sockets.value.get(targetAgentId)
  if (!ws) {
    console.warn(`[SEND] No WebSocket connection for agent ${targetAgentId}`)
    return
  }

  if (ws.readyState !== WebSocket.OPEN) {
    console.warn(`[SEND] WebSocket for agent ${targetAgentId} is not open, state: ${ws.readyState}`)
    return
  }

  ws.send(JSON.stringify(message))
}

// 加载指定 Agent 的历史消息
async function loadHistoryMessages(prepend = false, agentId = null) {
  const targetAgentId = agentId || currentAgentId.value
  // 没有激活的 agent 时，不加载历史记录
  if (!targetAgentId) {
    return
  }

  if (isLoadingHistory.value) {
    return
  }

  if (!hasMoreHistory.value) {
    return
  }

  isLoadingHistory.value = true

  try {
    const historyMessages = historyStorage.loadHistory(historyStorage.MAX_MESSAGES_PER_PAGE, historyOffset.value, targetAgentId)

    if (historyMessages.length === 0) {
      hasMoreHistory.value = false
      isLoadingHistory.value = false
      return
    }

    // 保存当前的滚动位置（用于 prepend 时）
    let scrollPosition = 0
    if (prepend && outputList.value) {
      scrollPosition = outputList.value.scrollHeight - outputList.value.scrollTop
    }

    // stream 消息合并：将 STREAM_START/STREAM_CHUNK/STREAM_END 合并为一条消息
    const streamAccumulator = new Map() // agent_id -> accumulated message
    const mergedHistoryMessages = []
    for (const msg of historyMessages) {
          // 过滤内部控制信号，防止在 UI 中显示
          if (msg.text === '__CTRL_C_PRESSED__') {
            continue;
          }
      const outputType = msg.output_type
      if (outputType === 'STREAM_START') {
        const msgAgentId = msg.agent_id || targetAgentId
        streamAccumulator.set(msgAgentId, {
          ...msg,
          output_type: 'STREAM',
          text: '',
          isStreaming: false,
        })
        continue
      } else if (outputType === 'STREAM_CHUNK') {
        const msgAgentId = msg.agent_id || targetAgentId
        const acc = streamAccumulator.get(msgAgentId)
        if (acc) {
          acc.text += msg.text || ''
          if (typeof msg.seq === 'number') acc.seq = msg.seq
        } else {
          // 孤立的 CHUNK（没有 STREAM_START），保留为独立消息
          mergedHistoryMessages.push(msg)
        }
        continue
      } else if (outputType === 'STREAM_END') {
        const msgAgentId = msg.agent_id || targetAgentId
        const acc = streamAccumulator.get(msgAgentId)
        if (acc) {
          if (typeof msg.seq === 'number') acc.seq = msg.seq
          mergedHistoryMessages.push(acc)
          streamAccumulator.delete(msgAgentId)
        }
        continue
      }
      mergedHistoryMessages.push(msg)
    }

    // 处理未收到 STREAM_END 的残留流式消息（异常情况）
    for (const acc of streamAccumulator.values()) {
      mergedHistoryMessages.push(acc)
    }
    historyMessages.length = 0
    historyMessages.push(...mergedHistoryMessages)

    // 不再过滤 execution 类型，因为它现在带有 is_finished 标记，可以显示历史内容
    // 修复execution消息的is_finished标记：终端执行是串行的，同一agent同一时间只有一个execution在运行
    // 从后往前扫描：最后一条execution信任历史中的is_finished值；前面所有execution强制is_finished=true
    const executionIndices = []
    historyMessages.forEach((msg, idx) => {
      if (msg.output_type === 'execution') executionIndices.push(idx)
    })
    const processedMessages = historyMessages.map((msg, idx) => {
        if (msg.output_type === 'execution') {
          const isLast = executionIndices.length > 0 && idx === executionIndices[executionIndices.length - 1]
          if (!isLast && !msg.is_finished) {
            // 非最后一条execution：强制标记为已完成
            msg.is_finished = true
            // 如果没有terminal_content（且无execution_chunks可回退），添加占位文本，避免显示空白区域
            if (!msg.terminal_content && !(msg.execution_chunks?.length > 0)) {
              msg.terminal_content = '(终端输出未保存或执行被中断)'
            }
          }
          // 对于最后一条execution：不强制标记为已完成，保留原始状态
          // 只有在收到后端的tool_stream_end事件时才会标记为已完成
          // 这样切换回Agent时，如果执行还在进行中，xterm可以正常渲染
        }
        const html = renderMessageHtml(msg)
        // 生成稳定ID，避免v-for使用index作为key导致DOM重建
        const stableId = msg.execution_id
          ? `exec_${msg.execution_id}`
          : msg._stableId || `msg_${msg.timestamp || Date.now()}_${Math.random().toString(36).slice(2, 8)}`
        return {
          ...msg,
          html,
          timestamp: msg.timestamp || '',
          agent_name: msg.agent_name || '',
          non_interactive: msg.non_interactive !== undefined ? msg.non_interactive : false,
          agent_list: msg.agent_list || msg.context?.agent_list || '',
          _stableId: stableId,
        }
      })
    // 历史消息的本地图片：渲染时只替换了缓存命中的图片，这里对未命中的异步加载，
    // 就绪后对已渲染 HTML 做字符串级替换（不整段重渲染，避免打断 mermaid/dot 图表）。
    loadHistoryLocalImages(processedMessages, targetAgentId)

    // 获取目标 Agent 的消息列表
    const currentOutputs = allOutputs.value.get(targetAgentId) || []
    if (prepend) {
      // 插入到消息列表开头
      allOutputs.value.set(targetAgentId, [...processedMessages, ...currentOutputs])
    } else {
      // 合并历史消息与现有消息，去重（避免重复）
      // 历史记录是持久化的完整序列且为正序，故以它为主干；现有消息中历史没有的部分
      // （如刚收到、尚未落盘的推送）追加到末尾。这样 execution（Xterm）等无 seq 的消息
      // 也能落在正确位置，不会被排到列表末尾。
      const existingIds = new Set()
      for (const msg of processedMessages) {
        if (msg.execution_id) existingIds.add('exec_' + msg.execution_id)
        if (typeof msg.seq === 'number') existingIds.add('seq_' + msg.seq)
      }
      let merged = [...processedMessages]
      for (const msg of currentOutputs) {
        const execKey = msg.execution_id ? 'exec_' + msg.execution_id : null
        const seqKey = typeof msg.seq === 'number' ? 'seq_' + msg.seq : null
        if ((execKey && existingIds.has(execKey)) || (seqKey && existingIds.has(seqKey))) continue
        merged.push(msg)
        if (execKey) existingIds.add(execKey)
        if (seqKey) existingIds.add(seqKey)
      }
      // 兜底排序：若现有消息带有比历史更小的 seq（历史存储被截断等异常情况），
      // 仅对带 seq 的消息按 seq 归位；无 seq 的消息保持其在原序列中的相对位置。
      if (merged.some(msg => typeof msg.seq === 'number')) {
        let lastSeq = null
        merged = merged
          .map((msg, idx) => {
            if (typeof msg.seq === 'number') {
              lastSeq = msg.seq
              return { msg, idx, key: msg.seq, sub: 0 }
            }
            return { msg, idx, key: lastSeq === null ? -Infinity : lastSeq, sub: 1 }
          })
          .sort((a, b) => {
            if (a.key !== b.key) return a.key - b.key
            if (a.sub !== b.sub) return a.sub - b.sub
            return a.idx - b.idx
          })
          .map(item => item.msg)
      }
      allOutputs.value.set(targetAgentId, merged)
    }

    // 更新偏移量
    historyOffset.value += historyMessages.length

    // 检查是否还有更多历史
    const totalCount = historyStorage.getTotalCount(targetAgentId)
    hasMoreHistory.value = historyOffset.value < totalCount


    // 恢复滚动位置
    if (prepend && outputList.value) {
      nextTick(() => {
        requestAnimationFrame(() => {
          const newScrollHeight = outputList.value.scrollHeight
          outputList.value.scrollTop = newScrollHeight - scrollPosition
        })
      })
    } else {
      // 首次加载历史，滚动到底部（仅当自动滚动开启时）
      nextTick(() => {
        if (outputList.value && isAutoScrollEnabled(targetAgentId)) {
          outputList.value.scrollTop = outputList.value.scrollHeight
        }
      })
    }
  } catch (error) {
    console.error('[HISTORY] Failed to load history:', error)
  } finally {
    isLoadingHistory.value = false
  }
}

// Agent 管理
const agentList = ref([])        // Agent 列表
const currentAgentId = ref(null) // 当前连接的 Agent ID
const agentStatuses = ref(new Map()) // Agent 状态映射 (agent_id -> {execution_status, agent_status})
function isStoppedAgent(agent) {
  if (!agent) return false
  return getStatusClass(agent) === 'stopped'
}

const activeAgents = computed(() => {
  return agentList.value.filter(agent => !isStoppedAgent(agent))
})
// 全局搜索 / Git 侧边栏各自的 Agent 选择（互不影响，也不影响编辑器会话与文件树）。
// 未显式选择时（null）跟随全局当前 Agent；用户选择后保持自己的选择，不被 currentAgentId 覆盖。
const globalSearchAgentId = ref(null)
const gitAgentId = ref(null)
const effectiveGlobalSearchAgentId = computed(() => globalSearchAgentId.value || currentAgentId.value)
const effectiveGitAgentId = computed(() => gitAgentId.value || currentAgentId.value)

// Git 视图作用的目标 Agent 变化时，若当前停留在 Git 视图，则按新 Agent 的工作目录重新拉取。
// 监听 effectiveGitAgentId（而非仅 activeWorkspaceSessionId）：点击 session 面板切换 Agent
// 会更新 currentAgentId（进而改变 effectiveGitAgentId），但不会改变 activeWorkspaceSessionId，
// 否则 Git 面板的 commit 列表不会跟随新 Agent 刷新。
watch(effectiveGitAgentId, () => {
  if (!showWorkspacePanel.value || workspaceSidebarView.value !== 'git') return
  nextTick(() => {
    refreshGitView()
  })
})

const stoppedAgents = computed(() => {
  return agentList.value.filter(agent => isStoppedAgent(agent))
})
// 排序后的 Agent 列表（活跃的在前，停止的在后）
const sortedAgentList = computed(() => {
  return [...activeAgents.value, ...stoppedAgents.value]
})
// 按节点分组的已停止 Agent（保留用于其他可能的引用）
const stoppedAgentsByNode = computed(() => {
  const grouped = {}
  stoppedAgents.value.forEach(agent => {
    const nodeId = getAgentNodeLabel(agent)
    if (!grouped[nodeId]) {
      grouped[nodeId] = []
    }
    grouped[nodeId].push(agent)
  })
  return grouped
})
// 按节点分组所有 Agent，每个节点组内非停止 Agent 置顶
const agentsByNode = computed(() => {
  const grouped = {}
  // 创建 agent_id 到索引的映射，用于保持时间倒序
  const agentIndexMap = new Map()
  agentList.value.forEach((agent, index) => {
    agentIndexMap.set(agent.agent_id, index)
  })
  
  agentList.value.forEach(agent => {
    const nodeId = getAgentNodeLabel(agent)
    if (!grouped[nodeId]) {
      grouped[nodeId] = { active: [], stopped: [] }
    }
    if (isStoppedAgent(agent)) {
      grouped[nodeId].stopped.push(agent)
    } else {
      grouped[nodeId].active.push(agent)
    }
  })
  
  // 对每个分组的 agent 按照在 agentList 中的索引排序（保持时间倒序，最新的在顶部）
  Object.keys(grouped).forEach(nodeId => {
    grouped[nodeId].active.sort((a, b) => agentIndexMap.get(a.agent_id) - agentIndexMap.get(b.agent_id))
    grouped[nodeId].stopped.sort((a, b) => agentIndexMap.get(a.agent_id) - agentIndexMap.get(b.agent_id))
  })
  
  return grouped
})
const agentDisplayGroups = computed(() => {
  const groups = []

  // 已分组的 agent_id 集合（去重，保持定义顺序）
  const groupedAgentIds = new Set()

  // 先收集自定义分组中的 agent_id，用于排除
  agentGroups.value.forEach(group => {
    if (!group.agentIds) group.agentIds = []
    group.agentIds.forEach(id => groupedAgentIds.add(id))
  })

  const sortedNodeIds = Object.keys(agentsByNode.value).sort()

  // 第一轮：所有节点的活跃 Agent（排除已分组的）
  sortedNodeIds.forEach(nodeId => {
    const nodeAgents = agentsByNode.value[nodeId]
    const active = nodeAgents.active.filter(agent => !groupedAgentIds.has(agent.agent_id))
    if (active.length > 0) {
      groups.push({
        key: `node-${nodeId}`,
        title: nodeId,
        agents: active,
        isCollapsible: false,
      })
    }
  })

  // 第二轮：自定义分组（可折叠）
  agentGroups.value.forEach(group => {
    if (!group.agentIds) group.agentIds = []
    const agents = agentList.value.filter(agent =>
      group.agentIds.includes(agent.agent_id) && !isStoppedAgent(agent)
    )
    if (agents.length > 0) {
      agents.forEach(agent => groupedAgentIds.add(agent.agent_id))
      groups.push({
        key: `group-${group.id}`,
        title: group.name,
        agents,
        isCollapsible: true,
      })
    }
  })

  // 第三轮：所有节点的已停止 Agent（排除已分组的）
  sortedNodeIds.forEach(nodeId => {
    const nodeAgents = agentsByNode.value[nodeId]
    const stopped = nodeAgents.stopped.filter(agent => !groupedAgentIds.has(agent.agent_id))
    if (stopped.length > 0) {
      groups.push({
        key: `stopped-${nodeId}`,
        title: `${nodeId}已停止的 Agent`,
        agents: stopped,
        isCollapsible: true,
      })
    }
  })

  return groups
})
const currentAgent = computed(() => {
  return agentList.value.find(agent => agent.agent_id === currentAgentId.value) || null
})

// 注意：已停止Agent的折叠状态现在由AgentSidebar组件内部管理

watch([showWorkspacePanel, currentAgentId, workspaceSidebarView], ([isWorkspacePanelVisible, agentId, sidebarView]) => {
  if (!isWorkspacePanelVisible || !agentId || sidebarView !== 'files') {
    return
  }

  nextTick(() => {
    ensureWorkspaceSidebarFileTree()
  })
})

// 定时任务侧边栏：视图激活时定时刷新定时任务列表（只读展示，任务会变化）
let manageTimersTimer = null
watch([showWorkspaceSidebar, workspaceSidebarView], ([sidebarVisible, sidebarView]) => {
  const active = sidebarVisible && sidebarView === 'timers'
  if (manageTimersTimer) {
    clearInterval(manageTimersTimer)
    manageTimersTimer = null
  }
  if (active) {
    refreshManageTimers()
    manageTimersTimer = setInterval(refreshManageTimers, 5000)
  }
})

// Agent 分组管理
const AGENT_GROUPS_STORAGE_KEY = 'jarvis_agent_groups'
const agentGroups = ref([]) // 自定义分组 [{ id, name, agentIds: [] }]

function loadAgentGroups() {
  try {
    const saved = localStorage.getItem(AGENT_GROUPS_STORAGE_KEY)
    if (saved) {
      const parsed = JSON.parse(saved)
      if (Array.isArray(parsed)) {
        agentGroups.value = parsed
        return
      }
    }
  } catch (e) {
    console.warn('[AGENT_GROUPS] Failed to load groups:', e)
  }
  agentGroups.value = []
}

function saveAgentGroups() {
  try {
    localStorage.setItem(AGENT_GROUPS_STORAGE_KEY, JSON.stringify(agentGroups.value))
  } catch (e) {
    console.warn('[AGENT_GROUPS] Failed to save groups:', e)
  }
}

function removeStoppedAgentsFromGroups() {
  let changed = false
  agentGroups.value.forEach(group => {
    if (!group.agentIds) group.agentIds = []
    const before = group.agentIds.length
    group.agentIds = group.agentIds.filter(agentId => {
      const agent = agentList.value.find(a => a.agent_id === agentId)
      return !agent || !isStoppedAgent(agent)
    })
    if (group.agentIds.length !== before) changed = true
  })
  if (changed) saveAgentGroups()
}

// 监听 agent 状态/列表变化，自动移除已停止或已删除的 agent
watch(
  [agentStatuses, agentList],
  () => {
    removeStoppedAgentsFromGroups()
  },
  { deep: true }
)

// 初始化加载
loadAgentGroups()

// Agent 批量选择管理
const selectedAgents = ref(new Set()) // 选中的 Agent ID 集合
const isBatchMode = ref(false)        // 是否处于批量选择模式

// 切换批量选择模式
function toggleBatchMode() {
  isBatchMode.value = !isBatchMode.value
  if (!isBatchMode.value) {
    // 退出批量模式时清空选中状态
    selectedAgents.value.clear()
  }
}


// 编辑器侧边栏 Agent 列表点击：把该 Agent 的会话显示到编辑器主区域（一次一个）
// 编辑器会话视图是单会话的：切换 Agent 时复用同一个 Panel 覆盖 agentId，
// 而不是每次新建 Panel（否则旧 Panel 会留在网格里，把编辑器挤成半屏）。
function onWorkspaceSidebarAgentClick(agent) {
  if (isBatchMode.value) {
    toggleSelectAgent(agent.agent_id)
    return
  }
  // 移动端不支持多 Panel，沿用既有逻辑（复用当前激活 Panel）
  if (windowWidth.value <= 768) {
    openAgentInPanel(agent)
    const mobilePanel = panels.value.find(p => p.agentId === agent.agent_id)
    if (mobilePanel) {
      workspaceSessionPanelId.value = mobilePanel.id
      setWorkspaceMainView('session')
    }
    // 移动端侧栏是覆盖主区域的底部抽屉（占 55% 高度），点选后自动收起，
    // 让用户立刻看到会话内容，体验更好。
    closeWorkspaceSidebar()
    return
  }
  // 该 Agent 已在某个 Panel 中：直接显示那个 Panel（不新建）
  const existingPanel = panels.value.find(p => p.agentId === agent.agent_id)
  if (existingPanel) {
    // 已统一为 pane 树：优先把「激活 pane」切到该 Panel；若该 Panel 已被别的 pane 承载，
    // 则聚焦到那个 pane（避免同一 panel 出现在两个 pane 中）。
    const hostingPane = findWorkspacePaneBySessionPanelId(existingPanel.id)
    if (hostingPane) {
      // 多 tab：先把目标 tab 设为该 pane 的激活 tab，再激活 pane，
      // 使 activateWorkspacePane 内部同步到目标 tab（而非旧激活 tab）
      activateSessionTabInPane(hostingPane, existingPanel.id)
      activateWorkspacePane(hostingPane.id)
    } else {
      // 该 Panel 未被任何 pane 承载（如承载它的 pane 已被关闭但 Panel 残留）：
      // 优先利用空白区域（empty pane），把该 Panel 放入空区域，避免挤占已有 session 面板。
      const emptyPane = findEmptyWorkspacePane()
      if (emptyPane) {
        setActivePaneViewForPane(emptyPane, 'session', existingPanel.id)
        activateSessionTabInPane(emptyPane, existingPanel.id)
        activateWorkspacePane(emptyPane.id)
      } else {
        // 无空区域：优先复用已打开的 session 面板（把该 Panel 追加为 tab），找不到才分割。
        const sessionPane = findWorkspacePaneByView('session')
        if (sessionPane) {
          addSessionTabToPane(sessionPane, existingPanel.id)
          activateSessionTabInPane(sessionPane, existingPanel.id)
          activateWorkspacePane(sessionPane.id)
        } else {
          // 空则原地、否则分割（不覆盖当前区域）
          ensurePaneForView('session', existingPanel.id)
        }
      }
    }
    activePanelId.value = existingPanel.id
    switchAgent(agent)
    workspaceSessionPanelId.value = existingPanel.id
    setWorkspaceMainView('session')
    return
  }
  // agent 不在任何既有 Panel 中：优先复用已打开的 session 面板（追加 tab），
  // 找不到才交给 openAgentInActivePane 分割。用户反馈：多次点击 agent 不应每次都拆分新区域，
  // 应先找已打开的 session 面板复用；激活 pane 是 file/empty 时尤其如此（即使视觉上
  // 有 session 区域，activePaneId 也可能指向 file pane）。
  const activePaneLeaf = activePane.value
  if (activePaneLeaf && activePaneLeaf.view !== 'session') {
    // 优先利用已有空白区域（empty pane），避免在 session 面板追加标签
    if (openAgentInEmptyPane(agent)) return
    const sessionPane = findWorkspacePaneByView('session')
    if (sessionPane) {
      const targetPanel = {
        id: `panel-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        agentId: agent.agent_id
      }
      panels.value.push(targetPanel)
      activePanelId.value = targetPanel.id
      workspaceSessionPanelId.value = targetPanel.id
      addSessionTabToPane(sessionPane, targetPanel.id)
      activateSessionTabInPane(sessionPane, targetPanel.id)
      activateWorkspacePane(sessionPane.id)
      switchAgent(agent)
      nextTick(() => maybeStartTour('panel'))
      return
    }
  }
  // 已统一为 pane 树：把 Agent 打开到「激活 pane」中（若该区域已有 Panel 则覆盖），
  // 绝不复用其他 pane 承载的 Panel，否则会把那个区域的会话清掉。
  openAgentInActivePane(agent)
}

// ========== 宠物网关操作 ==========
// 同步所有已连接 Agent 的状态
function petSyncAllStatus() {
  let count = 0
  sockets.value.forEach((ws) => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'get_status', payload: {} }))
      count++
    }
  })
  if (count > 0) {
    showToast(`已同步 ${count} 个 Agent 的状态`, 'success')
  } else {
    showToast('没有已连接的 Agent', 'error')
  }
}

// 中断当前 Agent（人工介入）
function petInterruptCurrent() {
  const agentId = currentAgentId.value
  if (!agentId) {
    showToast('没有选中的 Agent', 'error')
    return
  }
  sendMessageToAgent({ type: 'manual_interrupt', payload: {} }, agentId)
  showToast('已发送中断信号', 'success')
}

// 奔赴等待输入的 Agent
function petGotoWaitingAgent() {
  const list = agentList.value || []
  const waiting = list.filter(a => isWaitingInput(a))
  if (waiting.length === 0) {
    showToast('没有等待输入的 Agent', 'info')
    return
  }
  // 循环切换：从当前 Agent 之后找下一个等待的，找不到则回到第一个
  const currentIdx = waiting.findIndex(a => a.agent_id === currentAgentId.value)
  const target = currentIdx >= 0 ? waiting[(currentIdx + 1) % waiting.length] : waiting[0]
  openAgentInPanel(target)
  showToast(`已切换到等待输入的 Agent：${target.name || target.agent_id}`, 'success')
}
// ---- 流水线编排可视化 ----
// 选择某个流程（Tab 切换）
function selectPipeline(id) {
  activePipelineId.value = id
}
// 删除某条编排记录，并连带删除该流水线运行时创建的所有 Agent
async function removePipeline(id) {
  if (!id) return
  const pipeline = pipelineStore.getPipeline(id)
  // 收集该流水线创建的所有 Agent（pipeline_agents 事件回填到 stage.agentId）
  const agentIds = []
  if (pipeline && pipeline.stages) {
    for (const [, node] of pipeline.stages) {
      if (node && node.agentId) agentIds.push(node.agentId)
    }
  }
  // 有要删除的 Agent 时，先让用户确认再删
  if (agentIds.length) {
    showConfirm(
      `该流水线创建了 ${agentIds.length} 个 Agent，删除流水线将一并删除这些 Agent，确认删除？`,
      () => removePipelineWithAgents(id, agentIds),
      null,
      false
    )
    return
  }
  // 无关联 Agent：直接删除流水线记录
  pipelineStore.removePipeline(id)
  pipelineVersion.value++ // 刷新 pipelineList
  if (activePipelineId.value === id) activePipelineId.value = ''
}

// 用户确认后：删除流水线及其创建的 Agent
async function removePipelineWithAgents(id, agentIds) {
  // 删除流水线创建的 Agent（pipeline_runner 在 master 节点创建）
  if (agentIds.length) {
    const { host, port } = getGatewayAddress()
    const targetNodeId = 'master'
    let failed = 0
    for (const agentId of agentIds) {
      try {
        const resp = await fetchWithAuth(
          buildNodeHttpUrl(host, port, targetNodeId, `agents/${agentId}`),
          { method: 'DELETE' }
        )
        const result = await resp.json()
        if (!resp.ok || !result.success) {
          failed++
          console.warn('[PIPELINE] 删除流水线 Agent 失败', agentId, result.error?.message || '')
        }
      } catch (e) {
        failed++
        console.warn('[PIPELINE] 删除流水线 Agent 失败', agentId, e.message)
      }
    }
    if (failed) {
      showToast(`已删除流水线记录，但 ${failed}/${agentIds.length} 个 Agent 删除失败`, 'warning')
    } else {
      showToast(`已删除流水线记录及其 ${agentIds.length} 个 Agent`, 'success')
    }
  } else {
    showToast('已删除该流水线记录', 'success')
  }
  pipelineStore.removePipeline(id)
  pipelineVersion.value++ // 刷新 pipelineList
  if (activePipelineId.value === id) activePipelineId.value = ''
}
// 点击 DAG 节点：有 agent_id 时跳转到对应 Agent 面板，否则仅选中流程
function onOrchestrationJumpAgent(payload) {
  const agentId = payload && payload.agentId
  if (!agentId) return
  const target = agentList.value.find(a => a.agent_id === agentId)
  if (target) {
    openAgentInPanel(target)
  } else {
    showToast('该阶段对应 Agent 已不存在', 'info')
  }
}
// 打开/关闭编排大图浮层
function openOrchestrationOverlay() {
  showOrchestrationOverlay.value = true
}
function closeOrchestrationOverlay() {
  showOrchestrationOverlay.value = false
}
// 收到后端 pipeline_event：归并进 store 并触发视图刷新
function onPipelineEvent(payload) {
  if (!payload) return
  pipelineStore.applyEvent(payload)
  pipelineStore.pruneFinished(20)
  pipelineVersion.value++
  if (!activePipelineId.value && payload.pipeline_id) {
    activePipelineId.value = payload.pipeline_id
  }
}

// 公网使用文档站点（MkDocs 发布到 GitHub Pages）
const DOCS_URL = 'https://skyfireitdiy.github.io/Jarvis/'
// 打开使用文档（新标签页，不阻塞当前界面）
function openDocs() {
  window.open(DOCS_URL, '_blank', 'noopener')
}

// 打开命令面板时，记录"打开前"焦点所在的面板区域
// （命令面板会抢走焦点，导致执行关闭/分离时无法从活动元素推断目标）
let commandPaletteFocusKey = null
// 打开命令面板（双击宠物触发）；可传入预输入内容（如 'a>' 直接进入 Agent 列表）。
// agentFilter：命令面板 Agent 模式的过滤方式（'all' 显示全部 / 'unopened' 仅显示未打开的 Agent，
// 由「+」新建标签页时传入，选中后放入该空 tab）。
function openCommandPalette(initialQuery = '', agentFilter = 'all') {
  if (showConnectModal.value) return
  commandPaletteFocusKey = getFocusedZoneKey()
  commandPaletteInitialQuery.value = initialQuery
  commandPaletteAgentFilter.value = agentFilter
  showCommandPalette.value = true
}

// 打开命令面板并预输入 a>，直接展示 Agent 列表
function openAgentListPalette() {
  openCommandPalette('a>')
}

// 打开命令面板并预输入 f>，直接展示文件搜索
function openCommandPaletteFileSearch() {
  openCommandPalette('f>')
}

// 切换宠物显示/隐藏（命令面板触发，代理到 PetWidget 内部逻辑）
function togglePetVisibility() {
  petWidgetRef.value?.togglePet?.()
}

// ===== 当前 Agent 菜单动作（命令面板「当前 Agent」组）=====
// 取当前激活 Panel，回退到承载当前 Agent 的 Panel
function getCurrentPanel() {
  const activePanel = panels.value.find(p => p.id === activePanelId.value)
  if (activePanel && activePanel.agentId) return activePanel
  return panels.value.find(p => p.agentId === currentAgentId.value)
    || panels.value.find(p => p.agentId)
    || activePanel
    || null
}
// 命令面板「当前 Agent」组使用的 Agent ID：
// 优先右键菜单锁定的 Agent；其次当前激活 Panel 内的 Agent；再次宠物大厅中选中的宠物对应的 Agent；最后回退到 currentAgentId
// 解析逻辑抽到 utils/currentAgentResolver.js（纯函数，可单测），此处只负责收集各状态快照。
const commandPaletteCurrentAgentId = computed(() => resolveCurrentAgentId({
  // 右键菜单（侧边栏 / Panel）锁定期间，菜单动作一律作用于被右键的那个 Agent（不改动面板与当前 Agent）。
  // 注意：只看 contextMenuAgentId，不能叠加 panelContextMenu.visible——
  // 菜单项被点击时菜单会先收起（visible=false），若依赖 visible 就会回退到「当前活动 Agent」，
  // 导致删除/重命名等操作作用到错误的 Agent。
  contextMenuAgentId: contextMenuAgentId.value,
  lobbyActiveAgentId: lobbyActiveAgentId.value,
  hasNoPanel: hasNoPanel.value,
  activePanelAgentId: getCurrentPanel()?.agentId || null,
  currentAgentId: currentAgentId.value,
}))
// 当前 Agent 对象（无选中时为 null）
function getCurrentAgentOrNull() {
  const agentId = commandPaletteCurrentAgentId.value
  if (agentId) {
    const agent = agentList.value.find(a => a.agent_id === agentId)
    if (agent) return agent
  }
  return currentAgent.value || null
}
// 切换当前 Agent 面板的自动滚动
function toggleCurrentAutoScroll() {
  const panel = getCurrentPanel()
  if (!panel || !panel.agentId) {
    showToast('没有可操作的 Agent 面板', 'error')
    return
  }
  const next = !getPanelAutoScroll(panel)
  togglePanelAutoScroll(panel, next)
  showToast(next ? '自动滚动已开启' : '自动滚动已关闭', 'success')
}
// 切换当前 Agent 面板的自动朗读
function toggleCurrentAutoRead() {
  const panel = getCurrentPanel()
  if (!panel || !panel.agentId) {
    showToast('没有可操作的 Agent 面板', 'error')
    return
  }
  const next = !getPanelAutoRead(panel)
  if (next && !autoReadSupported) {
    showToast('当前浏览器不支持自动朗读', 'error')
    return
  }
  togglePanelAutoRead(panel, next)
  showToast(next ? '自动朗读已开启' : '自动朗读已关闭', 'success')
}
// 退出当前 Agent 的非交互模式
function exitCurrentNonInteractive() {
  const agent = getCurrentAgentOrNull()
  if (agent) exitNonInteractiveMode(agent)
}
// 对当前 Agent 发送人工介入信号
function interruptCurrentAgent() {
  const panel = getCurrentPanel()
  if (panel && panel.agentId) {
    sendManualInterruptToPanel(panel)
  } else {
    petInterruptCurrent()
  }
}

// 判断某个焦点区域 key 当前是否有效（面板仍存在/可见）
function isFocusKeyAvailable(key) {
  if (!key) return false
  if (key === 'terminal') return !!(showTerminalPanel.value && document.querySelector('.terminal-panel'))
  if (key === 'workspace') return !!(showWorkspacePanel.value && document.querySelector('.workspace-panel'))
  if (key === 'chat') return !!(showChatPanel.value && document.querySelector('.chat-panel'))
  if (key.startsWith('session:')) {
    const panelId = key.slice('session:'.length)
    return panels.value.some(p => p.id === panelId && p.agentId)
  }
  return false
}

// 命名面板（terminal/workspace/chat）的焦点 key：
// 优先依据真实 DOM 焦点；焦点不在任何可聚焦元素上时（如仅鼠标点击过面板空白处，
// activeElement 为 body），回退到最近一次交互的命名面板（activeWindow，由面板的
// mousedown 更新），并用 isFocusKeyAvailable 过滤掉已关闭的残留值。
function getNamedPanelFocusKey() {
  const focusedKey = getFocusedZoneKey()
  if (focusedKey === 'terminal' || focusedKey === 'workspace' || focusedKey === 'chat') {
    return focusedKey
  }
  if (activeWindow.value && isFocusKeyAvailable(activeWindow.value)) {
    return activeWindow.value
  }
  return null
}

// 当前焦点所处面板的 key（session:<id> / terminal / workspace / chat）
// 命令面板打开时会抢走焦点，此时优先用"打开前"记录的快照（且该面板须仍有效）；
// 否则依据真实 DOM 焦点，最后回退到当前激活 Panel
function getFocusedPanelKey() {
  if (showCommandPalette.value && isFocusKeyAvailable(commandPaletteFocusKey)) {
    return commandPaletteFocusKey
  }
  const focusedKey = getFocusedZoneKey()
  if (focusedKey) return focusedKey
  const namedKey = getNamedPanelFocusKey()
  if (namedKey) return namedKey
  if (isFocusKeyAvailable(commandPaletteFocusKey)) return commandPaletteFocusKey
  const panel = getCurrentPanel()
  if (panel && panel.agentId) return `session:${panel.id}`
  return null
}
// 编辑器面板的 Ctrl+W 语义（VS Code 同款）：关闭「当前激活 pane」的文件；
// 无文件可关时，分割态关闭该 pane、未分割态返回 false（由调用方关闭整个面板）。
// 返回是否已处理（关闭了文件或 pane）。
function handleWorkspaceCloseShortcut() {
  if (!showWorkspacePanel.value) return false
  // 已统一为 pane 树：activePane 就是当前激活区域（未分割时即唯一 leaf）。
  const pane = activePane.value
  // file pane 有文件 → 关闭该文件（只影响激活 pane，不影响其他 pane）
  if (pane && pane.view === 'file') {
    const path = workspaceViewPanes.get(activePaneId.value)
    if (path) {
      closeWorkspaceTab(path, activePaneId.value)
      return true
    }
  }
  // 无文件可关：关闭该 pane（仅剩一个 pane 时不允许关闭，回退到关闭整个面板）
  if (workspacePaneCount.value > 1) {
    closeWorkspacePane(activePaneId.value)
    return true
  }
  return false
}

// 关闭当前焦点所在的面板（会话/终端/编辑器/聊天）
function closeFocusedPanel() {
  const key = getFocusedPanelKey()
  if (!key) return
  if (key === 'terminal') {
    showTerminalPanel.value = false
  } else if (key === 'workspace') {
    // 编辑器面板：Ctrl+W 优先关闭当前文件（VS Code 语义）；无文件时关闭整个面板
    if (handleWorkspaceCloseShortcut()) return
    // 与 closeWorkspacePanel 一致：关闭只是隐藏，保留状态以便再次打开时恢复
    hideWorkspaceHostedPanelState()
    showWorkspacePanel.value = false
  } else if (key === 'chat') {
    showChatPanel.value = false
  } else if (key.startsWith('session:')) {
    closePanel(key.slice('session:'.length))
  }
}
// ===== 新手引导（拆自 composable useTour）=====
const {
  activeTourId,
  activeTourSteps,
  showOnboarding,
  maybeStartTour,
  finishTour,
  startOnboarding,
  resetOnboardingMarks,
  clearOnboardingTimer,
} = useTour({
  showToast: () => showToast,
  openWorkspaceAgentList: () => openWorkspaceAgentList,
})
// 命令面板上下文：统一暴露宠物菜单与命令面板共用的动作回调
const commandPaletteCtx = computed(() => ({
  currentAgentId: commandPaletteCurrentAgentId.value,
  agentList: agentList.value,
  waitingAgents: (agentList.value || []).filter(a => isWaitingInput(a)),
  currentAgent: getCurrentAgentOrNull(),
  petInterruptCurrent,
  petGotoWaitingAgent,
  syncAllStatus: petSyncAllStatus,
  openCreateAgentModal,
  openQuickCreateAgent,
  refreshAgentList: fetchAgentList,
  restartGateway,
  restartAllNodes,
  confirmRestartAllNodes,
  // 管理类动作（需 admin 权限，registry 中通过 hasPermission 判定）
  hasPermission,
  confirmUpdateCodeToMain,
  confirmUpdateSystem,
  openAdminPanel: () => { showAdminPanel.value = true; pushOverlayState() },
  openAdminRestartService: () => openAdminSystemAction('restart'),
  openAdminSyncConfig: () => openAdminSystemAction('sync-config'),
  openAdminNodeSecret: () => openAdminSystemAction('node-secret'),
  openAdminConfigFile: () => openAdminSystemAction('config-file'),
  openWorkspaceAgentList,
  // 打开工作区并切换到 Git 侧边栏视图（侧边活动栏「Git」按钮 / Ctrl+Alt+Shift+V）
  openWorkspaceGit: () => {
    if (!showWorkspacePanel.value) {
      showWorkspacePanel.value = true
      if (windowWidth.value <= 768) pushOverlayState()
    }
    setWorkspaceSidebarView('git')
  },
  // 打开工作区并切换到「插件管理」侧边栏视图（侧边活动栏「插件」按钮 / Space m p）
  openWorkspacePlugins: () => {
    if (!showWorkspacePanel.value) {
      showWorkspacePanel.value = true
      if (windowWidth.value <= 768) pushOverlayState()
    }
    setWorkspaceSidebarView('plugins')
  },
  toggleTerminalPanel,
  toggleChatPanel,
  // 打开编辑器侧边栏的「管理分组」弹窗（重命名 / 删除）
  manageGroups: () => { workspacePanelRef.value?.openManageGroups?.() },
  openTopology: openTopologyOverlay,
  openSettings: () => { showSettingsModal.value = true },
  openDocs: openDocs,
  togglePetVisibility,
  openAgentList: openAgentListPalette,
  openCommandPaletteFileSearch: openCommandPaletteFileSearch,
  // 重新打开新手引导（首次登录后自动展示过一次，可随时重看）
  startOnboarding: (tourId) => startOnboarding(tourId || 'welcome'),
  // 重置新手引导标记：下次进入对应场景会重新触发
  resetOnboarding: () => {
    resetOnboardingMarks()
    activeTourId.value = null
    showToast('新手引导已重置，进入对应界面时会重新提示', 'success')
  },
  // 打开宠物大厅的「安装浏览器插件」弹层
  openInstallExtension: () => { petLobbyRef.value?.openInstallExtensionDialog?.() },
  // 打开宠物大厅的「安装本地后台服务（daemon）」弹层
  openDaemonInstall: () => { petLobbyRef.value?.openDaemonDialog?.() },
  // 退出登录：断开所有连接并清除认证信息（复用设置面板的断开逻辑）
  logout: disconnectAll,
  // 当前 Agent 组
  viewCurrentDiff: () => { const a = getCurrentAgentOrNull(); if (a) viewDiff(a) },
  viewCurrentRules: () => { const a = getCurrentAgentOrNull(); if (a) viewRules(a) },
  viewCurrentTools: () => { const a = getCurrentAgentOrNull(); if (a) viewTools(a) },
  createTerminalForCurrent: () => { const a = getCurrentAgentOrNull(); if (a) createTerminalForAgent(a) },
  openWorkspaceForCurrent: () => { const a = getCurrentAgentOrNull(); if (a) createWorkspaceForAgent(a) },
  // 全局：打开/隐藏编辑器面板（与 Ctrl+E 分支行为一致，不依赖当前 Agent）
  toggleWorkspacePanel,
  // 全局：快速抵达编辑器侧边栏的「内容搜索」（与 Ctrl+Shift+F 分支行为一致，编辑器未打开时不响应）
  openWorkspaceGlobalSearch: () => openWorkspaceGlobalSearch('content'),
  // 全局：快速抵达编辑器侧边栏的「文件名搜索」（与 Ctrl+Shift+P 分支行为一致，编辑器未打开时不响应）
  openWorkspaceFileSearch: () => openWorkspaceGlobalSearch('filename'),
  // 全局：快速抵达编辑器侧边栏的目录树（与 Ctrl+Shift+E 分支行为一致，编辑器未打开时不响应）
  openWorkspaceFileTree: () => {
    if (!showWorkspacePanel.value) return
    setWorkspaceSidebarView('files')
    focusFileTreeContainer()
  },
  // 当前 Agent：直达该 Agent 在文件树中的位置（切到文件视图 + 展开该 Agent 节点）。
  // 与上面的 openWorkspaceFileTree 不同，这里作用于右键/命令面板选中的那个 Agent，
  // 且工作区面板未打开时会自动打开，而不是静默不响应。
  openCurrentAgentFileTree: async () => {
    const a = getCurrentAgentOrNull()
    if (!a) return
    const ok = await revealAgentInFileTree(a.agent_id)
    if (!ok) showToast('该 Agent 没有可浏览的工作目录', 'error')
  },
  toggleCurrentAutoScroll,
  toggleCurrentAutoRead,
  exitCurrentNonInteractive,
  interruptCurrentAgent,
  // 当前 Agent 侧边栏操作（重命名/复制/权限管理/无损重生/删除）
  renameCurrentAgent: () => { const a = getCurrentAgentOrNull(); if (a) renameAgent(a) },
  copyCurrentAgent: () => { const a = getCurrentAgentOrNull(); if (a) copyAgent(a) },
  editCurrentAgentAccess: () => { const a = getCurrentAgentOrNull(); if (a) editAgentAccess(a) },
  regenerateCurrentAgent: () => { const a = getCurrentAgentOrNull(); if (a) regenerateAgent(a) },
  deleteCurrentAgent: () => { const a = getCurrentAgentOrNull(); if (a) deleteAgent(a.agent_id) },
  // 编辑器选中内容 → 当前 Agent（命令面板动作 editor-send-selection-to-agent）
  getEditorSelection,
  sendSelectionToAgent,
  // 隐藏/显示当前 Agent 在大厅中的输出气泡（持久化在 PetLobby 内）
  toggleCurrentAgentOutput: () => {
    const a = getCurrentAgentOrNull()
    const lobby = petLobbyRef.value
    if (a && lobby && typeof lobby.toggleAgentOutput === 'function') {
      lobby.toggleAgentOutput(a.agent_id)
    }
  },
  isCurrentAgentOutputHidden: () => {
    const a = getCurrentAgentOrNull()
    const lobby = petLobbyRef.value
    return !!(a && lobby && typeof lobby.isOutputHidden === 'function' && lobby.isOutputHidden(a.agent_id))
  },
  // 当前焦点面板：关闭（面板头部图标保留不变）
  closeFocusedPanel,
  // 命令面板「f> 搜索文件」：对当前 Agent 工作区按文件名做后端模糊搜索，结果只含文件
  fileSearchResults: commandPaletteFileResults.value,
  fileSearchLoading: commandPaletteFileSearching.value,
  fileSearchError: commandPaletteFileError.value,
  searchWorkspaceFiles,
  clearWorkspaceFileSearch,
  openFileResult: openCommandPaletteFileResult,
  // 全局：打开命令面板（与 Ctrl+P 分支行为一致）
  openCommandPalette: () => { showCommandPalette.value = true },
  // 全局：保存编辑器当前标签（与 Ctrl+S 分支行为一致）
  saveActiveWorkspaceTab: () => saveActiveWorkspaceTab(),
  // 全局：左右/上下分割编辑器工作区（与 Ctrl+\ / Ctrl+Shift+\ 分支行为一致）
  splitWorkspacePane: (paneId, direction) => splitWorkspacePane(paneId, direction),
  // 停靠当前预览到工作区面板（Space p d / 命令面板「停靠预览到面板」）。
  // 优先停靠已打开的图片预览，其次 Markdown 预览；都没有时提示。
  dockPreview: () => {
    if (imagePreview.value) return dockImagePreview()
    if (mdPreview.value) return dockMarkdownPreview()
    showToast('当前没有打开的预览', 'error')
    return null
  },
  activePaneId: activePaneId.value,
  // 全局：折叠/展开当前激活区域、展开全部折叠区域（与 Space p c / Space p u 行为一致）
  toggleCollapseWorkspacePane: () => togglePaneCollapse(activePaneId.value),
  expandAllCollapsedPanes: () => expandAllCollapsedPanes(),
  // 全局：发送缓冲输入（与 Ctrl+Alt+Enter 分支行为一致）
  sendBufferedInput: () => sendBufferedInput(),
  // 大厅：删除选中的 Agent（与 Delete 分支行为一致）
  lobbyActiveAgentId: lobbyActiveAgentId.value,
  deleteLobbyAgent: (agentId) => {
    const agent = agentList.value.find(a => a.agent_id === agentId)
    if (agent) deleteAgent(agent.agent_id)
  },
  // 侧边栏中「权限管理」「无损重生」仅对 Agent 属主可见，这里保持一致
  isCurrentAgentOwner: (() => {
    const a = getCurrentAgentOrNull()
    return !!a && a.owner_id === (auth.value.userInfo?.user_id || '')
  })(),
  // 命令面板「切换 Agent」（a> / A> 前缀）所需
  // Enter（不带 openMode / 'current'）：在当前 Panel 中打开
  switchToAgent: (agent, openMode) => {
    if (!agent) return
    if (openMode === 'new') {
      openAgentInNewPanel(agent)
    } else {
      openAgentInCurrentPanel(agent)
    }
  },
  // 在「新的区域」中打开 Agent（命令面板 Tab / 右键菜单「在新区域中打开」动作）
  openAgentInNewPanel,
  // 右键菜单「水平拆分打开 / 垂直拆分打开」动作：强制左右 / 上下分屏
  openAgentInNewPanelHorizontal,
  openAgentInNewPanelVertical,
  // 「+」新建空 tab 后，命令面板选中的 Agent 放入该空 tab（选中后清空 pending）
  onAgentPick: (agent) => {
    if (!agent) return
    const targetPanelId = pendingAddSessionPanelId
    pendingAddSessionPanelId = null
    if (targetPanelId) {
      const targetPanel = panels.value.find(p => p.id === targetPanelId)
      if (targetPanel) {
        targetPanel.agentId = agent.agent_id
        activePanelId.value = targetPanel.id
        workspaceSessionPanelId.value = targetPanel.id
        // 空则原地、已有承载该 Panel 的 pane 则复用、否则分割（不覆盖当前区域）
        ensurePaneForView('session', targetPanel.id)
        switchAgent(agent)
        nextTick(() => maybeStartTour('panel'))
        return
      }
    }
    // 目标空 tab 已不存在（如被关闭）：回退到在当前面板打开
    openAgentInCurrentPanel(agent)
  },
  getAgentNodeLabel,
  getStatusClass,
  isWaitingInput,
  // 当前「可见」的 Agent 会话（用于把激活的 Agent 排在列表上方，并判断是否置灰）
  openedAgentIds: visibleSessionAgentIds.value,
  // 节点组：作用于大厅中选中的节点（lobbyActiveNodeId）
  currentNodeId: lobbyActiveNodeId.value,
  createAgentOnNode: (nodeId) => onLobbyCreateAgentOnNode(nodeId),
  openTerminalOnNode: (nodeId) => createTerminalForNode(nodeId),
  updateNodeCode: (nodeId) => confirmUpdateNodeCode(nodeId),
  restartNodeService: (nodeId) => confirmRestartNodeService(nodeId),
  renameNode: (nodeId) => { petLobbyRef.value?.renameActiveNode?.(nodeId) },
  // 大厅方向选中（Ctrl+Alt+方向键）：仅在大厅有 Agent 时可用
  hasLobbyAgents: (agentList.value || []).some(a => a && a.status !== 'stopped'),
  selectLobbyAgentInDirection: (dir) => { petLobbyRef.value?.selectAgentInDirection?.(dir) },
  // 大厅节点方向选中（Ctrl+Shift+方向键）：仅在大厅有节点时可用
  hasLobbyNodes: (availableNodeOptions.value || []).length > 0,
  selectLobbyNodeInDirection: (dir) => { petLobbyRef.value?.selectNodeInDirection?.(dir) },
  // 大厅全部输出显隐（Ctrl+Alt+A）：仅在大厅有 Agent 时可用
  hasLobbyAgentsForOutput: (agentList.value || []).some(a => a && a.status !== 'stopped'),
  toggleAllLobbyOutputs: () => { petLobbyRef.value?.toggleAllOutputs?.() },
}))

// 命令面板动作清单（来自统一注册表，个别动作按当前状态动态调整文案/图标）
const appActions = computed(() => {
  const ctx = commandPaletteCtx.value
  return actionDefs.map(a => {
    const label = resolveActionLabel(a, ctx)
    const icon = resolveActionIcon(a, ctx)
    if (label === a.label && icon === a.icon) return a
    return { ...a, label, icon }
  })
})

// 动态菜单文案/图标：默认取注册表静态值，个别动作按当前状态调整
function resolveActionLabel(action, ctx) {
  if (action.id === 'current-toggle-output') {
    return ctx.isCurrentAgentOutputHidden && ctx.isCurrentAgentOutputHidden() ? '显示输出' : '隐藏输出'
  }
  return action.label
}
function resolveActionIcon(action, ctx) {
  if (action.id === 'current-toggle-output') {
    return ctx.isCurrentAgentOutputHidden && ctx.isCurrentAgentOutputHidden() ? UI_ICONS.eye : UI_ICONS.eyeOff
  }
  return action.icon
}
// 大厅中在 Agent 宠物上右键：把「当前 Agent」切到该宠物，菜单动作随之刷新
function onLobbyContextAgent(agentId) {
  if (agentId) lobbyActiveAgentId.value = agentId
}
// 大厅宠物右键菜单动作：复用命令面板「当前 Agent」组
const lobbyContextActions = computed(() => {
  const ctx = commandPaletteCtx.value
  return actionDefs
    .filter(a => a.group === '当前 Agent')
    .map(a => ({
      id: a.id,
      label: resolveActionLabel(a, ctx),
      icon: resolveActionIcon(a, ctx),
      enabled: typeof a.enabled === 'function' ? a.enabled(ctx) : true,
    }))
})

// 大厅宠物右键菜单点击：按命令面板同款逻辑执行
function onLobbyContextRun(action) {
  if (!action) return
  const def = actionDefs.find(a => a.id === action.id)
  if (def) onCommandRun(def)
}

// ===== Panel 右键菜单（与宠物右键同款动作） =====
// 菜单坐标使用视口坐标（position: fixed），name 用作标题
const panelContextMenu = ref({ visible: false, x: 0, y: 0, name: '' })
// 右键菜单锁定的 Agent：菜单打开期间，「当前 Agent」组动作作用于它，而非当前激活面板
const contextMenuAgentId = ref(null)

// ===== 会话消息「文件路径」右键菜单（file_link_menu_items 扩展点）=====
// 右键消息中被识别出的文件路径时弹出：内置「在编辑器中打开」+ 插件声明的菜单条目。
// 未注册任何插件条目时，仍弹出内置单条菜单（不再是 Agent 操作菜单）。
const fileLinkContextMenu = ref({ visible: false, x: 0, y: 0, filePath: '', agentId: null })

function closeFileLinkContextMenu() {
  if (fileLinkContextMenu.value.visible) {
    fileLinkContextMenu.value = { ...fileLinkContextMenu.value, visible: false }
  }
}

// 判断插件条目声明的 match 条件是否命中该路径（当前支持 ext，大小写不敏感）
function matchFileLinkMenuItem(item, filePath) {
  const match = item?.match
  if (!match || typeof match !== 'object') return true
  if (Array.isArray(match.ext) && match.ext.length > 0) {
    const lower = String(filePath || '').toLowerCase()
    if (!match.ext.some((ext) => lower.endsWith(String(ext).toLowerCase()))) return false
  }
  return true
}

// 当前右键路径下可用的插件菜单条目
const fileLinkContextPluginItems = computed(() => {
  const path = fileLinkContextMenu.value.filePath
  if (!path) return []
  return (pluginFileLinkMenuItems.value || []).filter((item) => matchFileLinkMenuItem(item, path))
})

// 在会话消息中右键文件路径：记录路径与所属 Agent，就地弹出菜单
function onFileLinkContextMenu(payload) {
  const filePath = String(payload?.filePath || '').trim()
  if (!filePath) return
  const event = payload?.event
  const agent = getPanelAgent(getPanePanel(activePanelId.value)) || getCurrentAgentOrNull()
  const MENU_W = 220
  const MENU_H = Math.min(44 + (1 + fileLinkContextPluginItems.value.length) * 33, window.innerHeight * 0.6)
  let x = event?.clientX || 0
  let y = event?.clientY || 0
  if (x + MENU_W > window.innerWidth) x = Math.max(window.innerWidth - MENU_W, 0)
  if (y + MENU_H > window.innerHeight) y = Math.max(window.innerHeight - MENU_H, 0)
  fileLinkContextMenu.value = {
    visible: true,
    x,
    y,
    filePath,
    agentId: agent?.agent_id || null,
  }
  nextTick(() => {
    document.addEventListener('pointerdown', closeFileLinkContextMenu, { once: true })
  })
}

// 内置动作：在编辑器中打开该文件。
// 语义明确——用户已显式选择「在编辑器中打开」，因此**不**再走插件 file_link_handlers
// 接管（否则 .md 会被 md-preview 抢走又弹一次预览，与菜单项名称不符）。
// 仍保留存在性校验：文件不存在时提示，避免打开空白标签页。
async function openFileLinkFromContextMenu() {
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
}

// 插件菜单条目：调用插件私有功能代理端点（PUBLIC_FUNCTIONS 白名单）
async function runFileLinkContextPluginItem(item) {
  const { filePath, agentId } = fileLinkContextMenu.value
  closeFileLinkContextMenu()
  if (!item || !filePath) return
  const plugin = item.plugin
  const functionName = item.callback || item.id
  if (!plugin || !functionName) {
    showToast('插件菜单项缺少回调配置', 'error')
    return
  }
  const agent = agentId ? agentList.value.find((a) => a.agent_id === agentId) : null
  const nodeId = String(agent?.node_id || '').trim() || getWorkspaceTargetNodeId() || 'master'
  const { host, port } = getGatewayAddress()
  const url = buildNodeHttpUrl(host, port, nodeId, `plugins/${encodeURIComponent(nodeId)}/function-call`)
  try {
    const response = await fetchWithAuth(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        plugin,
        function: functionName,
        arguments: {
          nodeId,
          agentId: agentId || '',
          path: filePath,
          workingDir: String(agent?.working_dir || '').trim(),
          plugin,
          itemId: item.id,
        },
      }),
    })
    let result = null
    try {
      result = await response.json()
    } catch {
      result = null
    }
    if (!response.ok || !result || !result.success) {
      const err = (result && result.error) || {}
      const fallback = response.ok
        ? '插件回调失败'
        : `插件回调失败（HTTP ${response.status}）`
      throw new Error(err.message || err.code || fallback)
    }
    let data = result.result !== undefined ? result.result : result.data
    if (data && typeof data === 'object' && 'data' in data && !('content' in data) && !('html' in data)) {
      data = data.data
    }
    if (item.display === 'preview' && typeof openMarkdownPreview === 'function') {
      // 透传 nodeId：预览里的本地图片要从该节点读取（与读取 .md 的是同一节点）
      const payload = { data: { ...(data || {}), node_id: nodeId } }
      // 插件回调声明 kind: 'image' 时走图片预览弹窗，否则维持原有 Markdown 预览
      if (isImagePreviewData(payload.data)) openImagePreview(payload)
      else openMarkdownPreview(payload)
    } else {
      showToast('操作完成', 'success')
    }
  } catch (error) {
    showToast(error?.message || '插件回调失败', 'error')
  }
}

function closePanelContextMenu() {
  if (panelContextMenu.value.visible) panelContextMenu.value.visible = false
  contextMenuAgentId.value = null
}

// 在 Panel 内右键（未选中文字）：先激活该 Panel 使「当前 Agent」指向它，再就地弹出菜单
function onPanelContextMenu(panel, event) {
  if (!panel || !panel.agentId) return
  activatePanel(panel.id)
  contextMenuAgentId.value = panel.agentId
  const agent = agentList.value.find(a => a.agent_id === panel.agentId)
  const MENU_W = 320
  const rows = Math.max(1, Math.ceil(lobbyContextActions.value.length / 2))
  const MENU_H = Math.min(44 + rows * 33, window.innerHeight * 0.6)
  let x = event.clientX
  let y = event.clientY
  if (x + MENU_W > window.innerWidth) x = Math.max(window.innerWidth - MENU_W, 0)
  if (y + MENU_H > window.innerHeight) y = Math.max(window.innerHeight - MENU_H, 0)
  panelContextMenu.value = {
    visible: true,
    x,
    y,
    name: (agent && (agent.name || agent.agent_id)) || panel.agentId,
  }
}

// 点击菜单项：先收起菜单（避免确认框被菜单遮挡），再复用宠物右键的执行链路。
// 关键：菜单动作通过 commandPaletteCurrentAgentId 定位「被右键的 Agent」，而该 computed
// 依赖 contextMenuAgentId；closePanelContextMenu() 会把它清空，故这里先快照、
// 收起菜单后恢复，动作执行完再复位——保证删除/重命名等始终作用于被右键的 Agent。
function onPanelContextAction(action) {
  if (!action || action.enabled === false) return
  const targetAgentId = contextMenuAgentId.value
  closePanelContextMenu()
  contextMenuAgentId.value = targetAgentId
  try {
    onLobbyContextRun(action)
  } finally {
    contextMenuAgentId.value = null
  }
}

// 侧边栏 Agent 项右键：锁定该 Agent 为菜单作用对象，就地弹出操作菜单（不改变当前面板布局）
function onSidebarAgentContextMenu(agent, event) {
  if (!agent || !event) return
  contextMenuAgentId.value = agent.agent_id
  const MENU_W = 320
  const rows = Math.max(1, Math.ceil(lobbyContextActions.value.length / 2))
  const MENU_H = Math.min(44 + rows * 33, window.innerHeight * 0.6)
  let x = event.clientX
  let y = event.clientY
  if (x + MENU_W > window.innerWidth) x = Math.max(window.innerWidth - MENU_W, 0)
  if (y + MENU_H > window.innerHeight) y = Math.max(window.innerHeight - MENU_H, 0)
  panelContextMenu.value = {
    visible: true,
    x,
    y,
    name: agent.name || agent.agent_id,
  }
}

// 大厅节点右键菜单点击：创建 Agent / 打开终端 / 更新代码 / 重启服务（后续可在此扩展更多节点操作）
function onLobbyNodeContextRun({ action, nodeId }) {
  if (!action) return
  if (action.id === 'node-create-agent') {
    onLobbyCreateAgentOnNode(nodeId)
  } else if (action.id === 'node-open-terminal') {
    createTerminalForNode(nodeId)
  } else if (action.id === 'node-update-code') {
    confirmUpdateNodeCode(nodeId)
  } else if (action.id === 'node-restart-service') {
    confirmRestartNodeService(nodeId)
  }
}

// 大厅节点右键「更新代码」：二次确认后调用单节点代码更新接口
function confirmUpdateNodeCode(nodeId) {
  const normalizedNodeId = String(nodeId || '').trim()
  if (!normalizedNodeId) return
  showConfirm(
    `确定要更新节点 "${normalizedNodeId}" 的代码吗？\n\n此操作将：\n1. 切换该节点到 main 分支\n2. 拉取最新代码\n3. 可能需要重启该节点服务`,
    () => {
      updateNodeCode(normalizedNodeId)
    },
    () => {},
    false
  )
}

async function updateNodeCode(nodeId) {
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetchWithAuth(
      `${getHttpProtocol()}://${host}:${port}/api/nodes/${encodeURIComponent(nodeId)}/code-update`,
      { method: 'POST' }
    )
    const result = await response.json().catch(() => ({}))
    if (response.ok && result.success) {
      showToast(result.data?.message || `已向节点 "${nodeId}" 发送更新请求`, 'success')
    } else {
      showToast(`节点 "${nodeId}" 更新失败：${result.error?.message || `HTTP ${response.status}`}`, 'error')
    }
  } catch (error) {
    console.error(`[LOBBY] Failed to update code for node ${nodeId}:`, error)
    showToast(`节点 "${nodeId}" 更新失败：${error.message || '未知错误'}`, 'error')
  }
}

// 大厅节点右键「重启服务」：二次确认后调用单节点服务重启接口
function confirmRestartNodeService(nodeId) {
  const normalizedNodeId = String(nodeId || '').trim()
  if (!normalizedNodeId) return
  showConfirm(
    `确认重启节点 "${normalizedNodeId}" 的服务吗？这将短暂中断该节点的连接。`,
    () => {
      restartNodeService(normalizedNodeId)
    },
    () => {},
    false
  )
}

async function restartNodeService(nodeId) {
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetchWithAuth(buildNodeHttpUrl(host, port, nodeId, 'service/restart'), {
      method: 'POST',
      body: JSON.stringify({
        node_id: nodeId,
        restart_frontend: restartFrontendService.value
      })
    })
    const data = await response.json().catch(() => ({}))
    if (response.ok) {
      if (data.success === false) {
        showToast(data.error?.message || `节点 "${nodeId}" 重启失败`, 'error')
      } else {
        showToast(data.data?.message || `已向节点 "${nodeId}" 发送重启请求`, 'success')
      }
    } else {
      showToast(`节点 "${nodeId}" 重启失败：HTTP ${response.status}`, 'error')
    }
  } catch (error) {
    console.error(`[LOBBY] Failed to restart node ${nodeId}:`, error)
    showToast(`节点 "${nodeId}" 重启失败：${error.message || '未知错误'}`, 'error')
  }
}

// 大厅节点重命名：写入节点名称映射（与设置界面同一份数据，留空则恢复为节点 ID）
function onLobbyRenameNode({ nodeId, name }) {
  const normalizedNodeId = String(nodeId || '').trim()
  if (!normalizedNodeId) return
  const next = { ...nodeDisplayNames.value }
  const trimmed = String(name || '').trim()
  if (trimmed) next[normalizedNodeId] = trimmed
  else delete next[normalizedNodeId]
  saveNodeDisplayNames(next)
}

// 执行命令面板中的动作
function onCommandRun(action, openMode) {
  // 需要弹层输入的动作（如节点重命名）先关闭面板让出焦点，避免弹层被面板遮挡/抢焦点
  if (!action?.closePaletteOnRun) showCommandPalette.value = false
  if (!action || typeof action.run !== 'function') return
  try {
    action.run(commandPaletteCtx.value, openMode)
  } catch (err) {
    console.error('命令执行失败', err)
    showToast('命令执行失败', 'error')
  }
}

// 切换单个 Agent 的选中状态
function toggleSelectAgent(agentId) {
  if (selectedAgents.value.has(agentId)) {
    selectedAgents.value.delete(agentId)
  } else {
    selectedAgents.value.add(agentId)
  }
  // 触发响应式更新
  selectedAgents.value = new Set(selectedAgents.value)
}

// 判断 Agent 是否被选中
function isAgentSelected(agentId) {
  return selectedAgents.value.has(agentId)
}

// 判断是否全选
const isAllSelected = computed(() => {
  return agentList.value.length > 0 && agentList.value.every(agent => selectedAgents.value.has(agent.agent_id))
})

// 切换全选/取消全选
function toggleSelectAll() {
  if (isAllSelected.value) {
    // 取消全选
    selectedAgents.value.clear()
  } else {
    // 全选
    agentList.value.forEach(agent => {
      selectedAgents.value.add(agent.agent_id)
    })
  }
  // 触发响应式更新
  selectedAgents.value = new Set(selectedAgents.value)
}

function isCurrentAgent(agentId) {
  return agentId === currentAgentId.value
}

// 弹窗刚关闭后的静默窗口：这段时间内抑制自动聚焦。
// 弹窗关闭后，此前挂起的异步状态同步（如 fetchAgentStatus）可能才 resolve，
// 若此时直接聚焦输入框，会把焦点从用户刚操作完的位置抢走。
let modalAutoFocusSuppressUntil = 0
const MODAL_AUTOFOCUS_SUPPRESS_MS = 600
// useAgents 通过此 setter 写入静默窗口截止时间（App.vue 保留变量所有权，composable 只赋值）
function setModalAutoFocusSuppressUntil(timestamp) {
  modalAutoFocusSuppressUntil = timestamp
}

// 是否有任何模态弹窗/浮层处于打开状态。
// 用于阻止 Agent 推送的 input_request/confirm/ready 抢占用户焦点：
// 用户正在弹窗中操作（如创建 Agent）时，焦点不应被自动聚焦逻辑夺走。
function isAutoFocusSuppressed() {
  return isAnyModalOpen() || Date.now() < modalAutoFocusSuppressUntil
}

function isAnyModalOpen() {
  return Boolean(
    showAgreement.value ||
    showForcePasswordChange.value ||
    showConnectModal.value ||
    showSettingsModal.value ||
    showDiffModal.value ||
    showRulesModal.value ||
    showCreateAgentModal.value ||
    showQuickCreateAgentModal.value ||
    showRenameAgentModal.value ||
    inputPrompt.value.visible ||
    showSessionDialog.value ||
    showDirDialog.value ||
    showCommandPalette.value ||
    showToolsModal.value ||
    showEditAccessModal.value ||
    showTopologyOverlay.value ||
    showOrchestrateModal.value ||
    confirmDialog.value
  )
}

// 判断输入框是否应该禁用（没有激活的 agent 或 agent 状态不是 running）
const isInputDisabled = computed(() => {
  if (!currentAgentId.value) {
    return true // 没有激活的 agent
  }
  if (!currentAgent.value || currentAgent.value.status !== 'running') {
    return true // agent 状态不是 running
  }
  return false
})

// 判断完成和补全按钮是否应该禁用（只在等待多行输入时使能）
const isWaitingMultiDisabled = computed(() => {
  // @ 按钮永远启用，不再根据输入模式禁用
  if (!currentAgentId.value) {
    return true // 没有激活的 agent
  }
  return false // 永远启用
})
const newAgentType = ref('agent') // 新 Agent 类型（默认通用 Agent，避免误建 git 仓库）
const newAgentDir = ref('~')       // 新 Agent 工作目录（默认用户目录）
const newAgentName = ref('通用Agent') // 新 Agent 名称（可选，默认为'通用Agent'）
const modelGroups = ref([])        // 模型组列表
const newAgentModelGroup = ref('default') // 新 Agent 模型组（默认为 default）
const newCodeAgentWorktree = ref(false) // 新代码 Agent 是否启用 worktree
const newAgentQuickMode = ref(false) // 新 Agent 是否启用极速模式
const newAgentRestoreSession = ref(false) // 新 Agent 是否启用恢复会话
const newAgentNoInteractionMode = ref(false) // 新 Agent 是否启用无交互模式
const newAgentTaskDescription = ref('') // 新 Agent 任务描述
const newAgentCreateError = ref('') // 创建 Agent 时的错误信息
const newAgentProxyNode = ref('') // 新 Agent 代理节点
const defaultProxyNode = ref('') // 配置文件中 default_proxy_node 指定的默认代理节点（创建 Agent 时默认选中）
const newAgentAccessAclRead = ref([]) // 新 Agent ACL read用户ID数组
const newAgentAccessAclInteract = ref([]) // 新 Agent ACL interact用户ID数组
const availableUserOptions = ref([]) // 用户列表（用于ACL选择）
// ACL用户列表：排除owner和admin用户（他们有完全控制权限，无需ACL授权）
const filteredUserOptionsForAcl = computed(() => {
  const agent = editingAccessAgent.value
  const ownerId = agent?.owner_id || ''
  // 从用户列表中过滤掉owner和所有管理员（管理员有完全控制权限，无需ACL授权）
  return availableUserOptions.value.filter(user => {
    if (user.user_id === ownerId) return false
    if (user.is_admin) return false
    return true
  })
})

const availableNodeOptions = ref([])
const userAccessibleNodes = ref(null) // null=未加载, []=无权限, ["*"]=所有, ["id1","id2"]=限定节点
const userPermissions = ref(null) // null=未加载, {allowed:[pattern],denied:[pattern]}=已加载

// 节点显示名映射（仅前端本地）：nodeId -> 自定义显示名，未设置时回退到原始 nodeId
const NODE_DISPLAY_NAMES_STORAGE_KEY = 'jarvis_node_display_names'
function loadNodeDisplayNames() {
  try {
    const savedValue = localStorage.getItem(NODE_DISPLAY_NAMES_STORAGE_KEY)
    if (!savedValue) return {}
    const parsedValue = JSON.parse(savedValue)
    if (!parsedValue || typeof parsedValue !== 'object' || Array.isArray(parsedValue)) return {}
    return Object.fromEntries(
      Object.entries(parsedValue).filter(([, name]) => typeof name === 'string' && name.trim())
    )
  } catch (error) {
    console.warn('[NODE] Failed to load node display names:', error)
    return {}
  }
}
const nodeDisplayNames = ref(loadNodeDisplayNames())
function saveNodeDisplayNames(nextNames = nodeDisplayNames.value) {
  nodeDisplayNames.value = nextNames
  localStorage.setItem(NODE_DISPLAY_NAMES_STORAGE_KEY, JSON.stringify(nextNames))
}
// 获取节点的展示名：优先自定义名，否则回退原始 nodeId
function getNodeDisplayName(nodeId) {
  const normalizedNodeId = String(nodeId || '').trim() || 'master'
  const customName = nodeDisplayNames.value[normalizedNodeId]
  return typeof customName === 'string' && customName.trim() ? customName.trim() : normalizedNodeId
}
// 隐藏工作目录（录屏/截图时避免暴露目录）
const HIDE_WORKING_DIR_STORAGE_KEY = 'jarvis_hide_working_dir'
function loadHideWorkingDir() {
  try {
    return localStorage.getItem(HIDE_WORKING_DIR_STORAGE_KEY) === '1'
  } catch (error) {
    console.warn('[WORKDIR] Failed to load hide working dir setting:', error)
    return false
  }
}
const hideWorkingDir = ref(loadHideWorkingDir())
function saveHideWorkingDirSetting(nextValue = hideWorkingDir.value) {
  hideWorkingDir.value = !!nextValue
  try {
    localStorage.setItem(HIDE_WORKING_DIR_STORAGE_KEY, hideWorkingDir.value ? '1' : '0')
  } catch (error) {
    console.warn('[WORKDIR] Failed to save hide working dir setting:', error)
  }
}
// 工作区外观：壁纸（存网关，URL 记在 localStorage）与界面透明度（0~100）
// 壁纸只保存网关返回的相对 URL（/uploads/wallpaper/xxx），渲染时拼网关地址；
// 透明度用 CSS 变量驱动底色 alpha，不使用 opacity（会让 backdrop-filter 失效）。
const WALLPAPER_STORAGE_KEY = 'jarvis_wallpaper_url'
const UI_OPACITY_STORAGE_KEY = 'jarvis_ui_opacity'
const UI_OPACITY_MIN = 20
// 主题色：用户选一个基础色，由 buildThemeColorVars 推导整套强调色变量
const THEME_COLOR_STORAGE_KEY = 'jarvis_theme_color'
function loadThemeColor() {
  try {
    return normalizeHexColor(localStorage.getItem(THEME_COLOR_STORAGE_KEY)) || DEFAULT_THEME_COLOR
  } catch (error) {
    console.warn('[APPEARANCE] Failed to load theme color:', error)
    return DEFAULT_THEME_COLOR
  }
}
function normalizeUiOpacity(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 100
  return Math.min(100, Math.max(UI_OPACITY_MIN, Math.round(num)))
}
function loadWallpaperUrl() {
  try {
    return String(localStorage.getItem(WALLPAPER_STORAGE_KEY) || '').trim()
  } catch (error) {
    console.warn('[APPEARANCE] Failed to load wallpaper setting:', error)
    return ''
  }
}
function loadUiOpacity() {
  try {
    const raw = localStorage.getItem(UI_OPACITY_STORAGE_KEY)
    return raw === null ? 100 : normalizeUiOpacity(raw)
  } catch (error) {
    console.warn('[APPEARANCE] Failed to load ui opacity setting:', error)
    return 100
  }
}
const wallpaperUrl = ref(loadWallpaperUrl())
const uiOpacity = ref(loadUiOpacity())
const themeColor = ref(loadThemeColor())
// 壁纸绝对地址（相对路径拼网关地址；网关地址变化时自动重算）
// 注意：本段代码位于 setup 顶层，而 gatewayUrl 由 useGatewayConnection 在更后面才定义
// （const 声明，存在 TDZ）。若这里直接调用 getGatewayAddress()（内部读 gatewayUrl.value），
// 压缩后就会抛 "Cannot access 'xxx' before initialization" 导致整页白屏。
// 故这里只依赖「本段之前已定义」的符号：gatewayUrl 改为在 onMounted 后再求值（见下方
// wallpaperGatewayReady），并额外 watch 网关地址变化。
const wallpaperGatewayReady = ref(false)
const wallpaperAbsoluteUrl = computed(() => {
  const raw = String(wallpaperUrl.value || '').trim()
  if (!raw) return ''
  if (/^(https?:|data:|blob:)/i.test(raw)) return raw
  if (!wallpaperGatewayReady.value) return ''
  const { host, port } = getGatewayAddress()
  const path = raw.startsWith('/') ? raw : `/${raw}`
  return `${getHttpProtocol()}://${host}:${port}${path}`
})
// 注入到根元素的 CSS 变量：壁纸层、透明度与主题色（主题色推导整套强调色变量）
const appearanceStyle = computed(() => ({
  '--jarvis-wallpaper': wallpaperAbsoluteUrl.value ? `url("${wallpaperAbsoluteUrl.value}")` : 'none',
  '--jarvis-ui-opacity': String(uiOpacity.value / 100),
  ...buildThemeColorVars(themeColor.value)
}))
function saveWallpaperSetting(nextUrl = wallpaperUrl.value) {
  wallpaperUrl.value = String(nextUrl || '').trim()
  try {
    if (wallpaperUrl.value) {
      localStorage.setItem(WALLPAPER_STORAGE_KEY, wallpaperUrl.value)
    } else {
      localStorage.removeItem(WALLPAPER_STORAGE_KEY)
    }
  } catch (error) {
    console.warn('[APPEARANCE] Failed to save wallpaper setting:', error)
  }
}
function saveUiOpacitySetting(nextValue = uiOpacity.value) {
  uiOpacity.value = normalizeUiOpacity(nextValue)
  try {
    localStorage.setItem(UI_OPACITY_STORAGE_KEY, String(uiOpacity.value))
  } catch (error) {
    console.warn('[APPEARANCE] Failed to save ui opacity setting:', error)
  }
}
function saveThemeColorSetting(nextValue = themeColor.value) {
  themeColor.value = normalizeHexColor(nextValue) || DEFAULT_THEME_COLOR
  try {
    localStorage.setItem(THEME_COLOR_STORAGE_KEY, themeColor.value)
  } catch (error) {
    console.warn('[APPEARANCE] Failed to save theme color setting:', error)
  }
}
// 主题色变化后，已存在的 xterm 终端需重新读取强调色（canvas 绘制，CSS 变量不生效）。
// 与壁纸 watch 同理，applyTerminalThemeToAll 定义在更后面，推迟到微任务执行避免 TDZ。
watch(themeColor, () => {
  nextTick(() => {
    if (typeof applyTerminalThemeToAll === 'function') applyTerminalThemeToAll()
  })
})
// 有壁纸时给 body 加类名，让 body 的渐变背景透明（否则会遮住壁纸层），
// 同时把已创建的 Monaco 编辑器切换到透明主题，让壁纸从编辑器区域透出。
watch(
  wallpaperAbsoluteUrl,
  (url) => {
    if (typeof document === 'undefined') return
    document.body.classList.toggle('jarvis-has-wallpaper', !!url)
    // 已存在的 Monaco 编辑器（含 diff 编辑器）同步切换主题
    applyEditorThemeToAll()
    // 已存在的 xterm 终端同步切换主题（canvas 绘制，CSS 覆盖不到）
    // 注意：applyTerminalThemeToAll 由 useTerminal 在更后面才定义（const 解构），
    // 本 watch 是 immediate 的、会在 setup 同步阶段执行，直接调用会踩 TDZ
    // （Cannot access 'xxx' before initialization 白屏）。故推迟到微任务里执行。
    nextTick(() => {
      if (typeof applyTerminalThemeToAll === 'function') applyTerminalThemeToAll()
    })
  },
  { immediate: true }
)
// 网关地址就绪后（onMounted，此时 useGatewayConnection 已执行完、gatewayUrl 已初始化）
// 再允许壁纸地址求值；之后网关地址变化时自动重算壁纸绝对地址。
// 注意：watch 的 getter 会在 setup 同步阶段立即求值一次，若直接写 gatewayUrl.value
// 仍会踩 TDZ（Cannot access 'xxx' before initialization），故必须用 ready 守卫。
onMounted(() => {
  wallpaperGatewayReady.value = true
})
watch(
  () => (wallpaperGatewayReady.value ? gatewayUrl.value : ''),
  () => {
    if (wallpaperGatewayReady.value) wallpaperGatewayReady.value = true
  }
)
// 自动安装/更新浏览器扩展：默认关闭。开启后本机 daemon 会在网关扩展版本变化时
// 自动下载并覆盖本地扩展目录（不会重启浏览器）。状态只存浏览器 localStorage，
// 随登录态一并推送给 daemon（daemon 只保留内存态，不落盘）。
const AUTO_INSTALL_BROWSER_EXT_STORAGE_KEY = 'jarvis_auto_install_browser_ext'
function loadAutoInstallBrowserExt() {
  try {
    return localStorage.getItem(AUTO_INSTALL_BROWSER_EXT_STORAGE_KEY) === '1'
  } catch (error) {
    console.warn('[BROWSER_EXT] Failed to load auto install setting:', error)
    return false
  }
}
const autoInstallBrowserExt = ref(loadAutoInstallBrowserExt())
function saveAutoInstallBrowserExtSetting(nextValue = autoInstallBrowserExt.value) {
  autoInstallBrowserExt.value = !!nextValue
  try {
    localStorage.setItem(AUTO_INSTALL_BROWSER_EXT_STORAGE_KEY, autoInstallBrowserExt.value ? '1' : '0')
  } catch (error) {
    console.warn('[BROWSER_EXT] Failed to save auto install setting:', error)
  }
  // 开关变化后立即重新推送一次给本机 daemon（与终端名称一致的做法）
  syncTokenToDaemon(auth.value.token, window.__jarvisAuthBridge.getGateway())
}
// 会话消息默认折叠：开启时每条消息只显示一行摘要，关闭时默认展开（仅本机浏览器生效）
const COLLAPSE_MESSAGES_STORAGE_KEY = 'jarvis_collapse_messages_by_default'
function loadCollapseMessagesByDefault() {
  try {
    return localStorage.getItem(COLLAPSE_MESSAGES_STORAGE_KEY) !== '0'
  } catch (error) {
    console.warn('[SESSION] Failed to load collapse messages setting:', error)
    return true
  }
}
const collapseMessagesByDefault = ref(loadCollapseMessagesByDefault())
function saveCollapseMessagesByDefaultSetting(nextValue = collapseMessagesByDefault.value) {
  collapseMessagesByDefault.value = !!nextValue
  try {
    localStorage.setItem(COLLAPSE_MESSAGES_STORAGE_KEY, collapseMessagesByDefault.value ? '1' : '0')
  } catch (error) {
    console.warn('[SESSION] Failed to save collapse messages setting:', error)
  }
}
// 工作目录展示：开启隐藏时返回占位符，否则返回原始目录
const WORKING_DIR_HIDDEN_PLACEHOLDER = '••••••'
function getWorkingDirDisplay(workingDir) {
  if (hideWorkingDir.value) return WORKING_DIR_HIDDEN_PLACEHOLDER
  return workingDir || ''
}
// 终端名称 / 节点（拆自 composable useTerminalName）。
// terminalName 需在 useDaemonSync/useAuthBridge 之前创建（二者读取 terminalName.value）；
// getDaemonUrl / syncTokenToDaemon 来自 useDaemonSync（在其后定义），故以 getter 形式传入，
// useTerminalName 内部调用时才求值，避免 TDZ。
const { terminalName, saveTerminalNameSetting, initTerminalNameFromDaemon, selectedTerminalNodeId } = useTerminalName({
  auth,
  getDaemonUrl: () => getDaemonUrl,
  syncTokenToDaemon: (token, gw) => syncTokenToDaemon(token, gw),
})
// 本机 daemon 登录态同步（拆自独立 composable）
const {
  daemonPort,
  localDaemonOnline,
  getDaemonUrl,
  saveDaemonPortSetting,
  startLocalDaemonProbe,
  stopLocalDaemonProbe,
  syncTokenToDaemon,
} = useDaemonSync({
  auth,
  terminalName,
  autoInstallBrowserExt,
  getGateway: () => window.__jarvisAuthBridge?.getGateway?.(),
})
// 浏览器扩展登录态桥接（拆自独立 composable）
// gatewayUrl 由 useGatewayConnection 定义（本调用点在其之前），故以 getter 形式传入，
// useAuthBridge 内部调用时才求值，避免 TDZ。
const { installAuthBridge } = useAuthBridge({
  auth,
  terminalName,
  gatewayUrl: () => gatewayUrl,
  parseGatewayAddress,
  syncTokenToDaemon,
})
installAuthBridge()
const newAgentNodeId = ref('master')

// 创建Agent弹窗：按用户可访问节点过滤节点选项
const filteredNodeOptionsForCreateAgent = computed(() => {
  const accessible = userAccessibleNodes.value
  // null=未加载（权限系统未启用或未获取），显示全部节点
  if (accessible === null) return availableNodeOptions.value
  // ["*"]=所有节点权限
  if (accessible.includes('*')) return availableNodeOptions.value
  // 限定节点列表：只显示有权限的节点
  return availableNodeOptions.value.filter(node => accessible.includes(node.node_id))
})

// 创建 Agent 的默认节点：优先 master，其次第一个可用节点
function getDefaultCreateAgentNodeId() {
  const options = filteredNodeOptionsForCreateAgent.value
  if (options.some(node => node.node_id === 'master')) return 'master'
  return options[0]?.node_id || ''
}

// 生成 Agent 名称：Agent类型-创建时间（如：代码Agent-20261213-140013）
function generateAgentName(agentType) {
  const typeName = agentType === 'agent' ? '通用Agent' : '代码Agent'
  const now = new Date()
  const date = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}`
  const time = `${String(now.getHours()).padStart(2, '0')}${String(now.getMinutes()).padStart(2, '0')}${String(now.getSeconds()).padStart(2, '0')}`
  return `${username.value}-${typeName}-${date}-${time}`
}

// 复制 Agent 时跳过 watch 中的名称设置
const skipNameWatch = ref(false)

// 监听 Agent 类型变化，自动填充默认名称
watch(newAgentType, (newType) => {
  if (skipNameWatch.value) return
  if (newType === 'agent') {
    newAgentName.value = generateAgentName('agent')
    newCodeAgentWorktree.value = false
  } else if (newType === 'code_agent') {
    newAgentName.value = generateAgentName('code_agent')
  }
}, { immediate: true, flush: 'sync' })

// 确认对话框
const confirmDialog = ref(null) // { message, confirmCallback, cancelCallback, defaultConfirm }


// 显示确认对话框（自动滚动到底部）
function showConfirm(message, confirmCallback, cancelCallback, defaultConfirm = true) {
  confirmDialog.value = {
    message,
    defaultConfirm,
    confirmCallback,
    cancelCallback
  }

  // 等待 DOM 更新后滚动到底部，确保用户能看到确认对话框
  nextTick(() => {
    if (outputList.value) {
      outputList.value.scrollTop = outputList.value.scrollHeight
    }
  })
}

// 处理确认对话框确认事件
function handleConfirmDialogConfirm() {
  if (confirmDialog.value?.confirmCallback) {
    confirmDialog.value.confirmCallback()
  }
  confirmDialog.value = null
}

// 处理确认对话框取消事件
function handleConfirmDialogCancel() {
  if (confirmDialog.value?.cancelCallback) {
    confirmDialog.value.cancelCallback()
  }
  confirmDialog.value = null
}

// 聊天室（状态 + 消息收发/面板交互），从 App.vue 拆出到 composables/useChat.js
// 依赖 socket/auth/username/windowWidth/activeWindow/showChatPanel/focusWindow/showToast/showConfirm/
// playChatNotificationSound/getGatewayAddress/workspaceHostsChat/setWorkspaceMainView/showWorkspaceHostView/
// clamp/PANEL_DRAG_ACTIVATION_DISTANCE/ACTIVE_Z_INDEX/BASE_Z_INDEX，须在其定义之后调用
const {
  chatPanelRect,
  chatPanelCollapsed,
  chatPanelInteraction,
  chatPanelStyle,
  chatRooms,
  chatMessages,
  chatClients,
  chatRoomMembers,
  myClientId,
  activeChatRoomId,
  activePrivateClientId,
  chatUnreadCount,
  chatName,
  myUserId,
  chatSidebarWidth,
  chatUnreadMap,
  chatJoinedRooms,
  startChatSidebarResize,
  startChatPanelMove,
  startChatPanelResize,
  toggleChatPanel,
  toggleChatPanelCollapse,
  sendChatMessageToServer,
  createChatRoom,
  joinChatRoom,
  leaveChatRoom,
  deleteChatRoom,
  renameChatRoom,
  clearChatMessages,
  sendChatMessage,
  selectPrivateClient,
  handleChatMessage,
  getOrCreateClientId,
  restoreChatRoomsFromServer,
} = useChat({
  socket,
  auth,
  username,
  windowWidth,
  activeWindow,
  showChatPanel,
  focusWindow,
  showToast,
  showConfirm,
  playChatNotificationSound,
  getGatewayAddress,
  workspaceHostsChat,
  setWorkspaceMainView,
  showWorkspaceHostView,
  clamp,
  PANEL_DRAG_ACTIVATION_DISTANCE,
  ACTIVE_Z_INDEX,
  BASE_Z_INDEX,
})
// Markdown 预览弹窗状态（目录树右键菜单插件回调填充）
const mdPreview = ref(null) // { title, path, content, html, loading, error } | null
// ===== 预览停靠（嵌入工作区 pane，与 Agent 面板并排共存）=====
// 记录当前承载预览的 pane id：非空表示处于停靠态（浮动弹窗隐藏），
// 为空表示浮动态。Markdown 与图片共用同一个 preview pane（单例）。
const mdPreviewPaneId = ref(null)
const imagePreviewPaneId = ref(null)
// ImagePreviewStage 组件实例（读取容器尺寸做「适应窗口」）
const imagePreviewStageRef = ref(null)
const IMAGE_PREVIEW_ZOOM_STEP = 1.25
// 把预览停靠到工作区：确保存在 preview pane 并切到该视图，记录 pane id。
// 已有 preview pane 时复用（ensurePaneForView 内部单例），不重复创建。
function dockPreviewToPane(kind) {
  // ensurePaneForView 返回 pane id（已存在则复用并激活；否则分割出新 pane）
  const paneId = ensurePaneForView('preview')
  if (!paneId) return null
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (pane && pane.view !== 'preview') setActivePaneViewForPane(pane, 'preview')
  persistWorkspacePaneLayout()
  // 同一时刻只有一个预览占用 preview pane：记录当前类型，并清掉另一类型的预览状态，
  // 否则两种预览会同时「存活」，造成 pane 内容与记录不一致（切换文件后状态混乱）。
  if (kind === 'image') {
    mdPreview.value = null
    mdPreviewPaneId.value = null
    imagePreviewPaneId.value = paneId
  } else {
    imagePreview.value = null
    imagePreviewPaneId.value = null
    mdPreviewPaneId.value = paneId
  }
  return pane
}
function dockMarkdownPreview() {
  if (!mdPreview.value) return
  dockPreviewToPane('markdown')
}
function dockImagePreview() {
  if (!imagePreview.value) return
  dockPreviewToPane('image')
}
// 从停靠态切回浮动态（pane 保留为空预览区，不销毁布局）
function floatMarkdownPreview() {
  mdPreviewPaneId.value = null
  persistWorkspacePaneLayout()
}
function floatImagePreview() {
  imagePreviewPaneId.value = null
  persistWorkspacePaneLayout()
}
// 关闭预览：清预览状态与停靠记录（浮动/停靠两态通用）
function closeMarkdownPreview() {
  mdPreview.value = null
  mdPreviewPaneId.value = null
}
// 打开新预览前重置「停靠记录」：pane 已不存在（被关闭/切走）时不再认为处于停靠态，
// 否则新预览会既不显示浮窗（认为已停靠）也不渲染在 pane 里（pane 已不是 preview 视图）。
function resetStalePreviewDock() {
  const paneStillPreview = (paneId) => {
    const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
    return !!pane && pane.view === 'preview'
  }
  if (mdPreviewPaneId.value && !paneStillPreview(mdPreviewPaneId.value)) mdPreviewPaneId.value = null
  if (imagePreviewPaneId.value && !paneStillPreview(imagePreviewPaneId.value)) imagePreviewPaneId.value = null
}
// 新预览打开时统一收敛状态：同一时刻只保留一种预览，且停靠记录必须指向真实存在的
// preview pane；否则会出现「pane 里显示旧文件、浮窗不出现、标题不更新」的错乱。
// 返回 true 表示新预览应继续以「停靠」形态展示（已停靠且 pane 仍承载 preview 视图）。
function preparePreviewOpen(kind) {
  resetStalePreviewDock()
  const paneId = kind === 'image' ? imagePreviewPaneId.value : mdPreviewPaneId.value
  if (!paneId) {
    // 浮动态：清掉另一种预览，避免两个浮窗叠在一起
    if (kind === 'image') mdPreview.value = null
    else imagePreview.value = null
    return false
  }
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!pane || pane.view !== 'preview') {
    if (kind === 'image') imagePreviewPaneId.value = null
    else mdPreviewPaneId.value = null
    return false
  }
  // 停靠态：新预览直接替换 pane 内内容
  if (kind === 'image') mdPreview.value = null
  else imagePreview.value = null
  return true
}
// 默认以「嵌入工作区 pane」形态打开预览（用户偏好：预览默认停靠，不再弹浮窗）。
// - 已有 preview pane：直接复用；
// - 没有：ensurePaneForView 会「当前区域为空则原地承载，否则分割出新 pane」，
//   与其它视图（diff / chat / terminal）的打开方式一致，不额外抢占布局。
// 用户主动点「浮动」后，pane 已不是 preview 视图，这里不会强行拉回停靠态。
function autoDockPreview(kind) {
  if (kind === 'image' ? imagePreviewPaneId.value : mdPreviewPaneId.value) return
  dockPreviewToPane(kind)
}
// 预览 pane 标题（供 pane 头部显示）：带类型前缀，便于和其它 pane 区分
function getPreviewPaneTitle() {
  const withKind = (kind) => {
    const name = previewPaneTitle(kind === 'image' ? imagePreview.value : mdPreview.value, kind)
    const prefix = kind === 'image' ? '图片预览' : 'Markdown 预览'
    return name === prefix ? prefix : `${prefix}：${name}`
  }
  if (imagePreviewPaneId.value && imagePreview.value) return withKind('image')
  if (mdPreviewPaneId.value && mdPreview.value) return withKind('markdown')
  return '预览'
}
// 判断某个 preview pane 当前应渲染哪种预览（用于模板分支）
function isPreviewPaneShowingImage(pane) {
  return !!imagePreview.value && imagePreviewPaneId.value === pane.id
}
function isPreviewPaneShowingMarkdown(pane) {
  return !!mdPreview.value && mdPreviewPaneId.value === pane.id
}
// 关闭整个预览 pane（pane 内关闭按钮）：清两个预览状态与停靠记录
function closePreviewPane() {
  mdPreview.value = null
  imagePreview.value = null
  mdPreviewPaneId.value = null
  imagePreviewPaneId.value = null
  persistWorkspacePaneLayout()
}
// 预览 pane 被关闭 / 切走（由 useWorkspacePane 回调）：清停靠记录与预览状态
function onPreviewPaneClosed(paneId) {
  if (mdPreviewPaneId.value === paneId) {
    mdPreviewPaneId.value = null
    mdPreview.value = null
  }
  if (imagePreviewPaneId.value === paneId) {
    imagePreviewPaneId.value = null
    imagePreview.value = null
  }
}
// 预览 pane 内容恢复完成（刷新后）：把停靠记录重新指向该 pane。
// 预览内容（HTML / 图片）不持久化，因此这里只恢复「停靠关系」，正文由用户重新触发预览填充；
// 不恢复的话，pane 存在但停靠记录为空 → 预览既不显示浮窗也不渲染在 pane 里。
function onPreviewPaneRestored(paneId) {
  const pane = findWorkspacePaneById(workspacePaneTree.value, paneId)
  if (!pane || pane.view !== 'preview') return
  const kind = pane.content?.previewKind === 'image' ? 'image' : 'markdown'
  if (kind === 'image') {
    if (!imagePreviewPaneId.value) imagePreviewPaneId.value = paneId
  } else if (!mdPreviewPaneId.value) {
    mdPreviewPaneId.value = paneId
  }
}
// ===== 图片预览（display: preview 且回调 data.kind === 'image'） =====
// 状态：src 为图片 data URL（经节点 /file-content-base64 读字节后组装），
// scale 相对原始像素（1 = 1:1），offset 为图片中心相对容器中心的像素偏移，
// rotation 顺时针角度，fitMode 表示当前是否处于「适应窗口」状态。
// 几何计算与滚轮/拖拽交互已抽到 components/preview/ImagePreviewStage.vue，
// 这里只保留状态与「由外部触发的视图操作」（工具栏按钮、旋转、加载完成）。
const imagePreview = ref(null)
function closeImagePreview() {
  imagePreview.value = null
  imagePreviewPaneId.value = null
}
// 应用一组视图参数（统一入口，保证 fitMode 与 offset 一致）
function applyImagePreviewView({ scale, offsetX = 0, offsetY = 0, fitMode = false, dragging }) {
  const state = imagePreview.value
  if (!state) return
  imagePreview.value = {
    ...state,
    scale: clampScale(scale),
    offsetX,
    offsetY,
    fitMode,
    ...(dragging === undefined ? {} : { dragging }),
  }
}
// 适应窗口：由 ImagePreviewStage 依据自身容器尺寸计算后回传
function fitImagePreviewToWindow() {
  const state = imagePreview.value
  if (!state || !state.src) return
  const stage = imagePreviewStageRef.value
  const scale = stage ? stage.fitScale() : 1
  applyImagePreviewView({ scale, fitMode: true })
}
// 重置为 1:1（原始像素），居中
function resetImagePreviewZoom() {
  if (!imagePreview.value) return
  applyImagePreviewView({ scale: 1, fitMode: false })
}
// 缩放（direction > 0 放大，< 0 缩小），以容器中心为锚点
function zoomImagePreview(direction) {
  const state = imagePreview.value
  if (!state || !state.src) return
  const factor = direction > 0 ? IMAGE_PREVIEW_ZOOM_STEP : 1 / IMAGE_PREVIEW_ZOOM_STEP
  const next = zoomAt(state, state.scale * factor, 0, 0)
  applyImagePreviewView({ ...next, fitMode: false })
}
// 旋转（±90°）：旋转后若处于适应模式则重新适应，否则保持缩放
function rotateImagePreview(delta) {
  const state = imagePreview.value
  if (!state) return
  const rotation = normalizeRotation(state.rotation + delta)
  imagePreview.value = { ...state, rotation, offsetX: 0, offsetY: 0 }
  if (state.fitMode) fitImagePreviewToWindow()
}
// 图片加载完成：记录固有尺寸，默认按「适应窗口」展示（大图不溢出、小图不放大到失真）
function onImagePreviewImgLoad({ naturalWidth = 0, naturalHeight = 0 } = {}) {
  const state = imagePreview.value
  if (!state) return
  imagePreview.value = { ...state, naturalWidth, naturalHeight }
  fitImagePreviewToWindow()
}
// 复制图片到剪贴板：canvas 转 PNG（SVG 也能复制），失败提示
async function copyImagePreviewToClipboard() {
  const state = imagePreview.value
  if (!state || !state.src) {
    showToast('没有可复制的图片', 'error')
    return
  }
  try {
    const img = new Image()
    img.src = state.src
    await (img.decode ? img.decode() : new Promise((resolve, reject) => {
      img.onload = resolve
      img.onerror = reject
    }))
    const canvas = document.createElement('canvas')
    canvas.width = img.naturalWidth || img.width
    canvas.height = img.naturalHeight || img.height
    const ctx = canvas.getContext('2d')
    ctx.drawImage(img, 0, 0)
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'))
    if (!blob) throw new Error('图片编码失败')
    if (typeof ClipboardItem === 'undefined' || !navigator.clipboard?.write) {
      throw new Error('当前浏览器不支持复制图片')
    }
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
    showToast('图片已复制到剪贴板', 'success')
  } catch (err) {
    console.error('[image-preview] 复制图片失败:', err)
    showToast(err?.message || '复制图片失败', 'error')
  }
}
// 打开图片预览弹窗：插件回调只返回元信息（kind/path/title/mime/size），
// 图片字节由前端经节点 /file-content-base64 读取（权限 file:read），
// 组装成 data URL 后交给 <img> 展示。
async function openImagePreview({ data, node_id: explicitNodeId } = {}) {
  const info = data || {}
  const absPath = String(info.path || '').trim()
  const nodeId = resolvePreviewNodeId(info.agent_id || null, info.node_id || explicitNodeId)
  // 收敛上一次预览的残留状态（停靠记录/另一类预览），保证新预览形态明确
  preparePreviewOpen('image')
  // 默认嵌入工作区 pane（preview pane 已存在时）
  autoDockPreview('image')
  imagePreview.value = {
    title: info.title || (absPath ? absPath.split('/').pop() : ''),
    path: absPath,
    mime: info.mime || '',
    size: Number(info.size) || 0,
    nodeId,
    src: '',
    loading: true,
    error: null,
    scale: 1,
    rotation: 0,
    offsetX: 0,
    offsetY: 0,
    fitMode: true,
    dragging: false,
    naturalWidth: 0,
    naturalHeight: 0,
  }
  if (!absPath) {
    imagePreview.value = { ...imagePreview.value, loading: false, error: '插件未返回图片路径' }
    return
  }
  await loadImagePreviewSource(absPath, nodeId)
}

// 按 path+nodeId 读取图片字节并写入 imagePreview.src（openImagePreview 与刷新共用）。
// 读取期间若预览被关闭/替换（path 变化），丢弃结果避免覆盖。
async function loadImagePreviewSource(absPath, nodeId) {
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetchWithAuth(
      buildNodeHttpUrl(host, port, nodeId, 'file-content-base64'),
      {
        method: 'POST',
        body: JSON.stringify({ path: absPath, node_id: nodeId }),
      },
    )
    const result = await response.json()
    if (!response.ok || !result.success || !result.data) {
      const err = (result && result.error) || {}
      throw new Error(err.message || err.code || `读取图片失败（HTTP ${response.status}）`)
    }
    // 预览可能在加载期间被关闭/替换，避免覆盖
    if (!imagePreview.value || imagePreview.value.path !== absPath) return
    imagePreview.value = {
      ...imagePreview.value,
      mime: result.data.mime || imagePreview.value.mime,
      size: Number(result.data.size) || imagePreview.value.size,
      src: toDataUrl(result.data.mime, result.data.content_base64),
      loading: false,
      error: null,
    }
  } catch (err) {
    console.error('[image-preview] 读取图片失败:', absPath, err)
    if (!imagePreview.value || imagePreview.value.path !== absPath) return
    imagePreview.value = {
      ...imagePreview.value,
      loading: false,
      error: err?.message || '读取图片失败',
    }
  }
}

// 刷新图片预览：磁盘文件可能已变更，用已保存的 path+nodeId 重新读取并重新渲染。
// 保留当前缩放/旋转/偏移等视图状态，仅替换图片源。
async function refreshImagePreview() {
  const state = imagePreview.value
  if (!state || !state.path || state.loading) return
  const absPath = state.path
  const nodeId = state.nodeId
  imagePreview.value = { ...state, loading: true, error: null }
  await loadImagePreviewSource(absPath, nodeId)
}
// 复制预览原始 Markdown 文本（照 SessionPanel 复制文字逻辑：clipboard 优先，降级 textarea+execCommand）
async function copyMarkdownPreviewText() {
  const text = mdPreview.value?.content
  if (!text) {
    showToast('没有可复制的文字', 'error')
    return
  }
  try {
    await navigator.clipboard.writeText(text)
    showToast('已复制到剪贴板', 'success')
  } catch (err) {
    console.error('[COPY] Failed to copy text:', err)
    try {
      const textArea = document.createElement('textarea')
      textArea.value = text
      textArea.style.position = 'fixed'
      textArea.style.opacity = '0'
      document.body.appendChild(textArea)
      textArea.select()
      document.execCommand('copy')
      document.body.removeChild(textArea)
      showToast('已复制到剪贴板', 'success')
    } catch (fallbackErr) {
      console.error('[COPY] Fallback also failed:', fallbackErr)
      showToast('复制失败，请手动复制', 'error')
    }
  }
}
// 导出预览内容为图片（照 SessionPanel 导出逻辑：exportElementAsImage 合成带信息条的 PNG，优先复制剪贴板）
async function exportMarkdownPreviewImage(event) {
  const contentEl = event?.currentTarget?.closest('.md-preview-modal')?.querySelector('.md-preview-content')
  if (!contentEl) return
  const title = mdPreview.value?.title || ''
  const path = mdPreview.value?.path || ''
  const result = await exportElementAsImage(contentEl, {
    title: title || 'Markdown 预览',
    subtitle: path,
    time: new Date().toLocaleString(),
    filename: `jarvis-md-preview-${Date.now()}`,
  })
  if (!result.ok) {
    showToast(result.error || '导出失败', 'error')
    return
  }
  const tip = result.mode === 'clipboard'
    ? '图片已复制到剪贴板'
    : result.mode === 'clipboard+download'
      ? '图片已复制并下载'
      : '已下载图片'
  showToast(tip, 'success')
}
// 导出 Markdown 预览为 PDF：走浏览器打印（打印对话框里选「另存为 PDF」）。
// 内容取预览里已渲染好的 HTML（含已内联的本地图片 data URL），
// 样式从当前页面复制并在 printPdf 里追加白底可打印覆盖样式。
async function exportMarkdownPreviewPdf() {
  const state = mdPreview.value
  if (!state || !state.html) {
    showToast('没有可导出的内容', 'error')
    return
  }
  const result = await exportMarkdownAsPdf({
    html: state.html,
    title: state.title || state.path || 'Markdown 预览',
  })
  if (!result.ok) {
    showToast(result.error || '导出 PDF 失败', 'error')
    return
  }
  showToast('已打开打印对话框，选择「另存为 PDF」即可导出', 'success')
}
// 导出图片预览为 PDF：走浏览器打印，输出原图（不带当前缩放/旋转视图状态）。
async function exportImagePreviewPdf() {
  const state = imagePreview.value
  if (!state || !state.src) {
    showToast('没有可导出的图片', 'error')
    return
  }
  const result = await exportImageAsPdf({
    src: state.src,
    title: state.title || state.path || '图片预览',
  })
  if (!result.ok) {
    showToast(result.error || '导出 PDF 失败', 'error')
    return
  }
  showToast('已打开打印对话框，选择「另存为 PDF」即可导出', 'success')
}
// 读取 Agent 本地图片并转成 data URL（Markdown 预览用）。
// 相对路径以 Markdown 文件所在目录为基准解析为绝对路径，再经节点
// /file-content-base64 接口读取字节。失败时静默返回 null（保留原始 URL，
// 由浏览器按原样加载，表现为图片裂开，不影响正文渲染）。
async function loadLocalImageAsDataUrl(url, baseDir, agentId, explicitNodeId) {
  const absPath = resolveImagePath(baseDir, url)
  if (!absPath) return null
  try {
    const { host, port } = getGatewayAddress()
    const targetNodeId = resolvePreviewNodeId(agentId, explicitNodeId)
    const response = await fetchWithAuth(
      buildNodeHttpUrl(host, port, targetNodeId, 'file-content-base64'),
      {
        method: 'POST',
        body: JSON.stringify({ path: absPath, node_id: targetNodeId }),
      },
    )
    const result = await response.json()
    if (!response.ok || !result.success || !result.data) return null
    return toDataUrl(result.data.mime, result.data.content_base64)
  } catch (e) {
    console.warn('[md-preview] 本地图片加载失败:', url, e)
    return null
  }
}

// 解析 Markdown 预览要访问的节点：优先用插件回调透传的 node_id，
// 其次用 agentId 对应节点，最后回退到当前工作区目标节点
// （与 fetchFileContent 同一套逻辑）。
function resolvePreviewNodeId(agentId, explicitNodeId) {
  const explicit = String(explicitNodeId || '').trim()
  if (explicit) return explicit
  if (agentId) {
    const agent = agentList.value.find((a) => a.agent_id === agentId)
    if (agent && agent.node_id) return String(agent.node_id).trim()
  }
  return getWorkspaceTargetNodeId()
}

// 历史消息里的本地图片（![](相对路径)）异步加载。
// 基准目录取该消息所属 Agent 的 working_dir（会话消息没有文件目录锚点），
// 节点取该 Agent 的 node_id。图片就绪后直接改写 processedMessages 中对应项的
// html 字符串（不重渲染），因此不影响 mermaid/dot 图表与滚动位置。
// 无本地图片时零开销：applyCachedImages 返回空 pending 即直接返回。
function loadHistoryLocalImages(messages, agentId) {
  const agent = agentList.value.find((a) => a.agent_id === agentId)
  const baseDir = String(agent?.working_dir || '').trim()
  const nodeId = String(agent?.node_id || '').trim() || 'master'
  const tasks = []
  for (const item of messages) {
    if (item?.lang !== 'markdown') continue
    const { pending } = applyCachedImages(item.text || '', baseDir)
    for (const { url, absPath } of pending) {
      tasks.push(
        loadImageDataUrl(absPath, (abs) => loadLocalImageAsDataUrl(abs, '', agentId, nodeId))
          .then((dataUrl) => (dataUrl ? { item, url, dataUrl } : null)),
      )
    }
  }
  if (tasks.length === 0) return
  Promise.all(tasks).then((results) => {
    for (const r of results) {
      if (!r) continue
      r.item.html = replaceImagesInHtml(r.item.html, new Map([[r.url, r.dataUrl]]))
    }
  })
}

// 插件目录树右键菜单回调结果处理：条目声明 display: preview 时，插件回调返回
// 原始 Markdown 文本（data.content），这里用与会话消息一致的渲染管线
// （marked + 自定义 renderer，含 mermaid/dot/plantuml 图表）渲染为 HTML 展示。
// 本函数不感知具体插件，任何声明 display: preview 的 context_menu_items 均可复用。
// 本地图片（![](相对路径)）会先解析成 data URL 再渲染，否则浏览器会相对网关
// URL 请求而 404。
async function openMarkdownPreview({ data }) {
  const content = data && (data.content || data.html)
  if (typeof content !== 'string') {
    mdPreview.value = { title: '', error: '插件未返回可预览内容' }
    return
  }
  const mdPath = (data && data.path) || ''
  const agentId = (data && data.agent_id) || null
  const explicitNodeId = (data && data.node_id) || null
  // Markdown 文件所在目录，用于解析图片相对路径
  const baseDir = mdPath ? mdPath.replace(/\/[^/]*$/, '') : ''
  // 解析实际访问节点，供刷新时重读文件复用（与图片加载同一套解析）
  const nodeId = resolvePreviewNodeId(agentId, explicitNodeId)
  // 收敛上一次预览的残留状态（停靠记录/另一类预览），保证新预览形态明确
  preparePreviewOpen('markdown')
  // 默认嵌入工作区 pane（preview pane 已存在时）
  autoDockPreview('markdown')
  mdPreview.value = {
    title: (data && data.title) || '',
    path: mdPath,
    content,
    html: '',
    loading: true,
    error: null,
    agentId,
    nodeId,
    baseDir,
  }

  // 先把本地图片读成 data URL，再渲染（避免图片 404）
  let renderSource = content
  const { urls } = collectLocalImageUrls(content)
  if (urls.length > 0) {
    const replacements = new Map()
    await Promise.all(
      urls.map(async (url) => {
        const dataUrl = await loadLocalImageAsDataUrl(url, baseDir, agentId, explicitNodeId)
        if (dataUrl) replacements.set(url, dataUrl)
      }),
    )
    renderSource = replaceLocalImageUrls(content, replacements)
  }

  // 预览可能在加载期间被关闭/替换，避免旧请求覆盖新内容
  if (!mdPreview.value || mdPreview.value.path !== mdPath) return
  mdPreview.value = {
    title: (data && data.title) || '',
    path: mdPath,
    content,
    // 外链在新标签页打开（与会话消息一致，避免把预览弹窗整页替换掉）
    html: openLinksInNewTab(marked.parse(renderSource, { breaks: true })),
    loading: false,
    error: null,
    agentId,
    nodeId,
    baseDir,
  }
  // 弹窗 DOM 挂载后渲染 mermaid/dot 图表（与会话消息一致）
  nextTick(() => {
    const el = document.querySelector('.md-preview-content')
    if (!el) return
    if (el.querySelector('.mermaid-container[data-mermaid-source]')) {
      renderMermaidDiagrams(el)
    }
    if (el.querySelector('.dot-container[data-dot-source]')) {
      renderDotDiagrams(el)
    }
  })
}

// 刷新 Markdown 预览：磁盘文件可能已变更，用已保存的 path+nodeId 重新从磁盘读取，
// 再走与 openMarkdownPreview 一致的渲染管线（本地图片内联 + marked + 图表）。
async function refreshMarkdownPreview() {
  const state = mdPreview.value
  if (!state || !state.path || state.loading) return
  const mdPath = state.path
  const { agentId, nodeId, baseDir } = state
  mdPreview.value = { ...state, loading: true, error: null }
  let content
  try {
    const { host, port } = getGatewayAddress()
    const response = await fetchWithAuth(
      buildNodeHttpUrl(host, port, nodeId, 'file-content'),
      {
        method: 'POST',
        body: JSON.stringify({ path: mdPath, node_id: nodeId }),
      },
    )
    const result = await response.json()
    if (!response.ok || !result.success || !result.data) {
      const err = (result && result.error) || {}
      throw new Error(err.message || err.code || `读取文件失败（HTTP ${response.status}）`)
    }
    content = result.data.content || ''
  } catch (err) {
    console.error('[md-preview] 刷新读取失败:', mdPath, err)
    if (!mdPreview.value || mdPreview.value.path !== mdPath) return
    mdPreview.value = { ...mdPreview.value, loading: false, error: err?.message || '读取文件失败' }
    return
  }

  // 先把本地图片读成 data URL，再渲染（避免图片 404）
  let renderSource = content
  const { urls } = collectLocalImageUrls(content)
  if (urls.length > 0) {
    const replacements = new Map()
    await Promise.all(
      urls.map(async (url) => {
        const dataUrl = await loadLocalImageAsDataUrl(url, baseDir, agentId, nodeId)
        if (dataUrl) replacements.set(url, dataUrl)
      }),
    )
    renderSource = replaceLocalImageUrls(content, replacements)
  }

  // 预览可能在加载期间被关闭/替换，避免旧请求覆盖新内容
  if (!mdPreview.value || mdPreview.value.path !== mdPath) return
  mdPreview.value = {
    ...mdPreview.value,
    content,
    html: openLinksInNewTab(marked.parse(renderSource, { breaks: true })),
    loading: false,
    error: null,
  }
  nextTick(() => {
    const el = document.querySelector('.md-preview-content')
    if (!el) return
    if (el.querySelector('.mermaid-container[data-mermaid-source]')) {
      renderMermaidDiagrams(el)
    }
    if (el.querySelector('.dot-container[data-dot-source]')) {
      renderDotDiagrams(el)
    }
  })
}

// 文件树（状态 + 节点交互/键盘导航/右键菜单/上传下载/文件CRUD/复制粘贴/拖拽/核心加载），
// 从 App.vue 拆出到 composables/useFileTree.js
// 依赖 agentList/getVirtualWorkspaceAgent/resolveFileTreeAgent/resolveAgentForPath/openWorkspaceFile/
// setWorkspaceSidebarView/removeWorkspaceDir/fetchFileContent/fetchWithAuth/buildNodeHttpUrl/
// getGatewayAddress/showToast/showConfirm/globalSearchFileGlob/ensureWorkspaceSidebarFileTree，
// 须在其定义之后调用
const {
  // 状态（供 App.vue 保留代码/template 访问）
  fileTreeState,
  fileTreeExpanded,
  fileTreeLoading,
  expandedAgents,
  selectedAgentId,
  fileTreeSelectedPath,
  fileTreeSelectedAgentId,
  fileTreeContextMenu,
  fileTreeUploadInput,
  inputPrompt,
  fileTreeDropTargetPath,
  fileTreeFilter,
  // 节点交互
  getFileTypeIcon,
  handleFileTreeNodeClick,
  selectFileTreeNode,
  focusFileTreeContainer,
  revealTabInFileTree,
  revealAgentInFileTree,
  toggleAgentExpanded,
  toggleStoppedNodeCollapse,
  isStoppedNodeCollapsed,
  // 键盘导航
  handleFileTreeKeydown,
  // 目录树浮动过滤框
  getFilteredFileTreeNodes,
  openFileTreeFilter,
  closeFileTreeFilter,
  onFileTreeFilterInput,
  handleFileTreeFilterKeydown,
  // 右键菜单
  copyTextToClipboard,
  openFileTreeContextMenu,
  cancelInputPrompt,
  confirmInputPrompt,
  fileTreeContextActions,
  runFileTreeContextAction,
  // 上传下载
  readFileAsDataUrl,
  onFileTreeUploadInputChange,
  // 拖拽
  handleFileTreeDragStart,
  handleFileTreeDragEnd,
  handleFileTreeDragOver,
  handleFileTreeDragLeave,
  handleFileTreeDrop,
  // 核心加载
  initFileTree,
  getVisibleFileTreeNodes,
} = useFileTree({
  agentList,
  getVirtualWorkspaceAgent,
  resolveFileTreeAgent,
  resolveAgentForPath,
  openWorkspaceFile,
  setWorkspaceSidebarView,
  removeWorkspaceDir,
  fetchFileContent,
  fetchWithAuth,
  buildNodeHttpUrl,
  getGatewayAddress,
  getHttpProtocol,
  showToast,
  showConfirm,
  globalSearchFileGlob,
  ensureWorkspaceSidebarFileTree,
  pluginContextMenuItems,
  onPluginContextMenuResult: (payload) =>
    // 插件回调 data.kind === 'image' 时打开图片预览弹窗，否则维持 Markdown 预览
    (isImagePreviewData(payload?.data) ? openImagePreview(payload) : openMarkdownPreview(payload)),
})

// 读取流水线工作目录下的文件（如审批报告 .df/approval.md）。
// 有 flow 的编排强制单节点（阶段间共享文件系统），流水线经 master 网关启动，
// 故审批报告等产物在 master 节点上，这里固定用 master 读取。
async function fetchPipelineFile(path) {
  const { host, port } = getGatewayAddress()
  const response = await fetchWithAuth(buildNodeHttpUrl(host, port, 'master', 'file-content'), {
    method: 'POST',
    body: JSON.stringify({ path, node_id: 'master' }),
  })
  const result = await response.json().catch(() => ({}))
  if (!response.ok || !result.success || !result.data) {
    throw new Error(result.error?.message || '读取文件失败')
  }
  return result.data.content || ''
}

// 补全列表
const showCompletions = ref(false) // 是否显示补全列表
const completionCursorPos = ref(-1) // 记录打开补全列表时的光标位置
const completionHasAtSymbol = ref(false) // 打开补全时输入框中是否已存在待替换的 @ 符号
const completionAgentId = ref(null) // 记录打开补全列表时的 Panel agentId
const completionSource = ref('panel') // 补全来源：'panel' 或 'lobby'（宠物大厅）
const petLobbyRef = ref(null) // 宠物大厅组件引用（用于写回大厅输入框补全文本）
const lobbyActiveAgentId = ref(null) // 宠物大厅中当前选中的宠物对应的 agentId
const lobbyActiveNodeId = ref(null) // 宠物大厅中当前选中的节点 id（节点操作快捷键据此作用）
const completions = ref([]) // 补全列表数据
const completionSearch = ref('') // 补全搜索关键词
const fileCompletions = ref([]) // 文件补全搜索结果
const completionUsageStats = ref(loadCompletionUsageStats()) // 补全项本地使用统计

// 监听搜索输入变化，触发文件搜索
watch(completionSearch, async (newSearch) => {
  selectedIndex.value = -1
  
  // 如果有搜索内容，加载文件补全
  if (newSearch.trim()) {
    try {
      const { host, port } = getGatewayAddress()
      // 优先使用打开补全时记录的 agent（可能是宠物大厅中的 agent），否则回退到当前 agent
      const searchAgentId = completionAgentId.value || currentAgent.value?.agent_id
      if (!searchAgentId) {
        fileCompletions.value = []
        return
      }
      const searchAgent = agentList.value.find(a => a.agent_id === searchAgentId)
      const targetNodeId = String(searchAgent?.node_id || getCurrentAgentNodeId() || 'master').trim() || 'master'
      const response = await fetchWithAuth(
        buildNodeHttpUrl(host, port, targetNodeId, `completions/${searchAgentId}/search?query=${encodeURIComponent(newSearch)}`)
      )
      
      const result = await response.json()
      
      if (response.ok && result.success && result.data) {
        fileCompletions.value = sortCompletionItems(result.data)
      } else {
        fileCompletions.value = []
      }
    } catch (error) {
      console.error('[FILE COMPLETIONS] Fetch failed:', error)
      fileCompletions.value = []
    }
  } else {
    fileCompletions.value = []
  }
})
const completionSearchInput = ref(null) // 补全搜索输入框引用
const completionsModalRef = ref(null) // CompletionsModal组件引用
const dirDialogRef = ref(null) // DirectoryDialog组件引用
const selectedIndex = ref(-1) // 当前选中的补全条目索引，-1 表示未选中

// 流式消息跟踪
const streamingMessages = ref(new Map()) // 按 agent_id 跟踪当前流式消息

// 命令面板（Ctrl+P）
const showCommandPalette = ref(false)
// 命令面板打开时的预输入内容（如 'a>' 直接展示 Agent 列表）
const commandPaletteInitialQuery = ref('')
// 命令面板 Agent 模式过滤：'all' 显示全部；'unopened' 仅显示未打开的 Agent（「+」新建标签页时使用）
const commandPaletteAgentFilter = ref('all')
// 命令面板 f> 文件搜索：结果 / 加载 / 错误（由 CommandPalette 的输入变化驱动）
const commandPaletteFileResults = ref([])
const commandPaletteFileSearching = ref(false)
const commandPaletteFileError = ref('')
// 搜索请求序号：丢弃过期响应（快速输入时后发先至）
let commandPaletteFileSearchToken = 0

// f> 文件搜索：对「当前 Agent 的工作区」按文件名做后端模糊搜索（结果只含文件）
async function searchWorkspaceFiles(rawQuery) {
  const query = String(rawQuery || '').trim()
  const token = ++commandPaletteFileSearchToken
  if (!query) {
    commandPaletteFileResults.value = []
    commandPaletteFileError.value = ''
    commandPaletteFileSearching.value = false
    return
  }
  const agentId = commandPaletteCurrentAgentId.value
  if (!agentId) {
    commandPaletteFileResults.value = []
    commandPaletteFileError.value = '没有当前 Agent'
    commandPaletteFileSearching.value = false
    return
  }
  commandPaletteFileSearching.value = true
  commandPaletteFileError.value = ''
  try {
    const data = await fetchFileSearchResults(agentId, { query, max_results: 50 })
    if (token !== commandPaletteFileSearchToken) return
    const results = Array.isArray(data.results) ? data.results : []
    commandPaletteFileResults.value = results
      .filter(item => item && item.file_path)
      .map(item => ({ name: item.name || '', file_path: item.file_path }))
  } catch (error) {
    if (token !== commandPaletteFileSearchToken) return
    commandPaletteFileResults.value = []
    commandPaletteFileError.value = error.message || '文件名搜索失败'
  } finally {
    if (token === commandPaletteFileSearchToken) commandPaletteFileSearching.value = false
  }
}

// 离开 f> 模式 / 关闭面板时清理搜索结果
function clearWorkspaceFileSearch() {
  commandPaletteFileSearchToken += 1
  commandPaletteFileResults.value = []
  commandPaletteFileError.value = ''
  commandPaletteFileSearching.value = false
}

// f> 选中文件：关闭面板并在编辑器中打开（后端返回相对工作目录的路径，需转绝对路径）
function openCommandPaletteFileResult(item) {
  if (!item || !item.file_path) return
  const agentId = commandPaletteCurrentAgentId.value
  showCommandPalette.value = false
  openWorkspaceFile(resolveAgentRelativePath(item.file_path, agentId), agentId)
}
// ---- 流水线编排可视化 ----
// 开启 localStorage 持久化：刷新页面后仍能恢复历史编排（事件广播是纯内存、不落盘）
const pipelineStore = new PipelineStore(20, 'orchestration')
const pipelineVersion = ref(0) // 事件到达后自增，触发 computed 重算
const pipelineList = computed(() => {
  void pipelineVersion.value
  return pipelineStore.listPipelines()
})
const activePipelineId = ref('')
const showOrchestrationOverlay = ref(false)

// 命令面板关闭后，若没有其它弹窗接管焦点，则把焦点交还给当前 Agent 的输入框
function focusCurrentPanelInput(force = false) {
  const panel = getCurrentPanel()
  if (!panel || !panel.agentId) return
  const sessionPanel = sessionPanelRefs.get(panel.id)
  if (sessionPanel?.focusInput) {
    sessionPanel.focusInput(force)
  }
}

watch(showCommandPalette, (visible, wasVisible) => {
  if (visible || !wasVisible) return
  // 面板关闭：清理 f> 文件搜索结果，避免下次打开残留
  clearWorkspaceFileSearch()
  // 面板关闭动作可能同时打开了其它弹窗（如命令执行打开设置/拓扑），此时不抢焦点
  if (isAnyModalOpen()) return
  nextTick(() => {
    if (isAnyModalOpen()) return
    focusCurrentPanelInput()
  })
})

// 执行状态
const isExecuting = ref(false)


const inputModeLabel = computed(() => (inputMode.value === 'multi' ? '多行' : '单行'))

// 历史消息加载状态
const isLoadingHistory = ref(false)
const historyOffset = ref(0)
const hasMoreHistory = ref(true)

// 保存免登录设置
function saveAutoLoginSetting() {
  localStorage.setItem('jarvis_auto_login', autoLoginEnabled.value)
  // 如果关闭免登录，清除已保存的 token
  if (!autoLoginEnabled.value) {
    localStorage.removeItem('jarvis_auth_token')
  }
}

// 系统设置（通知开关/配置同步/代码更新/节点重启/管理面板定位），拆自独立 composable
// 依赖 showAdminPanel/adminPanelRef/availableNodeOptions/getGatewayAddress/getHttpProtocol/
// fetchWithAuth/buildNodeHttpUrl/showToast/showConfirm；pushOverlayState/isRestartingGateway/
// restartFrontendService 定义在调用点之后，用 getter 注入
const {
  notifyOnExit,
  notifyOnInput,
  syncConfigSourceNode,
  syncConfigTargetNodes,
  syncConfigSections,
  isSyncingConfig,
  isUpdatingCode,
  isUpdatingSystem,
  saveNotifySettings,
  handleSyncConfig,
  handleUpdateCodeToMain,
  openAdminSystemAction,
  confirmUpdateCodeToMain,
  confirmRestartAllNodes,
  confirmUpdateSystem,
  restartAllNodes,
  syncConfig,
  updateCodeToMain,
  updateSystem,
} = useSettings({
  showAdminPanel,
  adminPanelRef,
  pushOverlayState: () => pushOverlayState,
  getGatewayAddress,
  getHttpProtocol,
  fetchWithAuth,
  buildNodeHttpUrl,
  showToast,
  showConfirm,
  availableNodeOptions,
  isRestartingGateway: () => isRestartingGateway,
  restartFrontendService: () => restartFrontendService,
})



// ========== Agent 管理方法（从 App.vue 拆出到 composables/useAgents.js）==========
const {
  // 域内 ref（App.vue 解构共享）
  dirDialogContext,
  showToolsModal,
  toolsContent,
  toolsLoading,
  showEditAccessModal,
  editingAccessAgent,
  editAccessRead,
  editAccessInteract,
  // 函数
  getStatusText,
  getStatusClass,
  isWaitingInput,
  fetchAgentStatus,
  syncOnlineAgentStatuses,
  getCreateAgentDirectoryNodeId,
  resetDirectorySelectionState,
  openDirDialog,
  fetchDirectories,
  selectDirectory,
  handleDirSearchKeydown,
  enterDirectory,
  goToParentDir,
  confirmDirectory,
  cancelDirDialog,
  openCreateAgentModal,
  onLobbyCreateAgentOnNode,
  fetchModelGroups,
  fetchUserAccessibleNodes,
  fetchUserPermissions,
  matchPermissionPattern,
  hasPermission,
  fetchNodeStatus,
  startNodeStatusRefresh,
  stopNodeStatusRefresh,
  fetchUserList,
  formatNodeOptionLabel,
  getDefaultTerminalNodeId,
  getAgentNodeLabel,
  getAgentNodeDisplayLabel,
  getAgentProxyNodeLabel,
  getCurrentAgentNodeId,
  getWorkspaceTargetNodeId,
  checkCodeAgentDirConflict,
  createAgentWithOptions,
  afterAgentCreated,
  createAgent,
  openQuickCreateAgent,
  openFullCreateAgentFromQuick,
  submitQuickCreateAgent,
  openCompletions,
  closeCompletionsWithoutSelect,
  handleCompletionKeydown,
  scrollToSelected,
  scrollToDirSelected,
  findVisiblePanelTextarea,
  insertAtPosition,
  filteredCompletions,
  insertCompletion,
  fetchAgentList,
  buildCopiedAgentPayload,
  copyAgent,
  batchCopyAgents,
  onLobbyAddAgentToGroup,
  onLobbyRemoveAgentFromGroup,
  addSelectedToGroup,
  createGroupWithAgents,
  renameAgentGroup,
  deleteAgentGroup,
  viewRules,
  exitNonInteractiveMode,
  viewTools,
  renameAgent,
  confirmRename,
  editAgentAccess,
  saveAgentAccess,
  deleteAgent,
  regenerateAgent,
  batchDeleteAgents,
  onLobbySelectAgent,
  getLobbyInputState,
  sendLobbyInput,
  getLobbyLatestOutput,
  onLobbyComplete,
  switchAgent,
  startAgentListRefresh,
  stopAgentListRefresh,
  // daemon 会话（接入端）与终端节点候选：与 availableNodeOptions（网关节点）
  // 严格分离，仅终端节点选择器使用 terminalNodeOptions。
  daemonNodeOptions,
  terminalNodeOptions,
} = useAgents({
  agentList,
  currentAgentId,
  agentStatuses,
  isStoppedAgent,
  currentAgent,
  agentGroups,
  selectedAgents,
  isBatchMode,
  inputText,
  inputMode,
  inputRequests,
  inputTip,
  panelInputTexts,
  panelInputModes,
  panelInputTips,
  panelConfirmData,
  pendingInputAgentId,
  pendingConfirmAgentId,
  inputBuffers,
  allOutputs,
  outputs,
  outputList,
  panelOutputLists,
  panels,
  sessionPanelRefs,
  showToast,
  showConfirm,
  showSettingsModal,
  showWorkspacePanel,
  activeWorkspaceSession,
  hasNoPanel,
  isAutoFocusSuppressed,
  isAnyModalOpen,
  socket,
  sockets,
  auth,
  username,
  getHttpProtocol,
  buildNodeHttpUrl,
  getGatewayAddress,
  fetchWithAuth,
  escapeHtml,
  historyStorage,
  loadHistoryMessages,
  sendMessageToAgent,
  setupHistoryScrollListener,
  openAgentInPanel,
  closePanel,
  closeAgentInPanel,
  closeOpenDirDialog,
  confirmOpenDir,
  restoreWorkspacePaneContents,
  canRestoreWorkspacePaneContents,
  saveRecentWorkDir,
  loadRecentWorkDirs,
  filteredDirList,
  sortCompletionItems,
  recordCompletionSelection,
  switchGeneration,
  windowWidth,
  agentListLoaded,
  setModalAutoFocusSuppressUntil,
  MODAL_AUTOFOCUS_SUPPRESS_MS,
  hasMoreHistory,
  historyOffset,
  showCompletions,
  completionCursorPos,
  completionHasAtSymbol,
  completionAgentId,
  completionSource,
  petLobbyRef,
  completions,
  completionSearch,
  fileCompletions,
  completionSearchInput,
  completionsModalRef,
  selectedIndex,
  showCreateAgentModal,
  showQuickCreateAgentModal,
  quickCreateAgentLoading,
  quickCreateAgentError,
  showRenameAgentModal,
  renamingAgent,
  renameAgentName,
  showDirDialog,
  currentDirPath,
  dirList,
  selectedDir,
  dirSearchText,
  dirSearchInput,
  selectedDirIndex,
  dirDialogRef,
  saveAgentGroups,
  renameInput,
  openDirNodeId,
  openDirPath,
  openDirDialogRef,
  newAgentType,
  newAgentDir,
  newAgentName,
  modelGroups,
  newAgentModelGroup,
  newCodeAgentWorktree,
  newAgentQuickMode,
  newAgentRestoreSession,
  newAgentNoInteractionMode,
  newAgentTaskDescription,
  newAgentCreateError,
  newAgentProxyNode,
  defaultProxyNode,
  newAgentAccessAclRead,
  newAgentAccessAclInteract,
  availableUserOptions,
  availableNodeOptions,
  userAccessibleNodes,
  userPermissions,
  getNodeDisplayName,
  newAgentNodeId,
  filteredNodeOptionsForCreateAgent,
  getDefaultCreateAgentNodeId,
  generateAgentName,
  skipNameWatch,
  rulesLoading,
  showRulesModal,
  rulesContent,
  rulesLoadedContent,
  selectedTerminalNodeId,
  chatName,
  saveToHistory,
  lobbyHistoryIndex,
  lobbyHistoryTemp,
  maybeStartTour,
  fileTreeState,
  fileTreeExpanded,
  fileTreeLoading,
  orchestrateAgents: () => orchestrateAgents,
  orchestrateActiveIndex: () => orchestrateActiveIndex,
  orchestrateNodeId: () => orchestrateNodeId,
  terminals: () => terminals,
  terminalHosts: () => terminalHosts,
  disposeExecutionTerminal: () => disposeExecutionTerminal,
  connectToAgent: () => connectToAgent,
  autoConnectToOnlineAgents: () => autoConnectToOnlineAgents,
  renderMessageHtml: () => renderMessageHtml,
  appendOutput: () => appendOutput,
  sendInputDirectly: () => sendInputDirectly,
  sendBufferedInput: () => sendBufferedInput,
  sendConfirmResult: () => sendConfirmResult,
  restoreWaitingConfirmUI: () => restoreWaitingConfirmUI,
  pushOverlayState: () => pushOverlayState,
})
// 包装 createAgent：创建成功时结束插件请求的 Promise（resolve { confirmed: true, agent }）。
// 供 CreateAgentModal 的 @create 绑定使用；非插件请求场景下行为与 createAgent 完全一致。
async function createAgentFromModal() {
  const agent = await createAgent()
  if (agent && pluginCreateAgentResolver) {
    const resolve = pluginCreateAgentResolver
    pluginCreateAgentResolver = null
    resolve({ confirmed: true, agent })
  }
  return agent
}
// 关闭创建 Agent 弹窗：若存在插件请求（__jarvisOpenCreateAgentModal），以 { confirmed: false } 结束 Promise。
// 供 @cancel、ESC、移动端返回键等所有关闭路径统一调用。
function closeCreateAgentModal() {
  showCreateAgentModal.value = false
  if (pluginCreateAgentResolver) {
    const resolve = pluginCreateAgentResolver
    pluginCreateAgentResolver = null
    resolve({ confirmed: false })
  }
}
// Diff 浮动窗口（状态 + 获取/渲染/文件导航），从 App.vue 拆出到 composables/useDiff.js
// 依赖 getGatewayAddress/getCurrentAgentNodeId/fetchWithAuth/buildNodeHttpUrl/windowWidth，须在其定义之后调用
const {
  showDiffModal,
  diffFiles,
  diffActiveIndex,
  diffLoading,
  diffError,
  diffMobileShowDetail,
  diffActiveHtml,
  selectDiffFile,
  viewDiff
} = useDiff({
  windowWidth,
  getGatewayAddress,
  getCurrentAgentNodeId,
  fetchWithAuth,
  buildNodeHttpUrl
})
// Session 恢复（状态 + 恢复/取消），从 App.vue 拆出到 composables/useSession.js
// 依赖 currentAgentId/getGatewayAddress/getCurrentAgentNodeId/fetchWithAuth/buildNodeHttpUrl/loadHistoryMessages，须在其定义之后调用
const {
  showSessionDialog,
  availableSessions,
  restoreSession,
  cancelSessionDialog
} = useSession({
  currentAgentId,
  getGatewayAddress,
  getCurrentAgentNodeId,
  fetchWithAuth,
  buildNodeHttpUrl,
  loadHistoryMessages
})
// 编排（状态 + 解析/创建/文件浏览），从 App.vue 拆出到 composables/useOrchestrate.js
const {
  showOrchestrateModal,
  orchestrateNodeId,
  orchestrateFilePath,
  orchestratePluginTemplates,
  orchestratePluginTemplatesLoading,
  orchestrateRecentFiles,
  ORCHESTRATE_RECENT_KEY,
  ORCHESTRATE_RECENT_MAX,
  orchestrateAgents,
  orchestrateHasFlow,
  orchestrateNodes,
  orchestrateActiveIndex,
  orchestrateLoading,
  orchestrateError,
  orchestrateCreating,
  orchestrateResults,
  orchestrateRunWorkingDir,
  orchestrateRunning,
  orchestrateFileEntries,
  orchestrateSelectedFile,
  orchestrateDialogRef,
  orchestrateShowBrowser,
  orchestrateCurrentDirPath,
  orchestrateLocalFileInput,
  orchestrateDirSearchText,
  orchestrateSelectedIndex,
  orchestrateFilteredDirs,
  orchestrateFilteredFiles,
  orchestrateNavItems,
  orchestrateHighlightedDir,
  orchestrateHighlightedFile,
  ORCHESTRATE_FILE_EXTENSIONS,
  buildOrchestrateAgentForm,
  openOrchestrateModal,
  closeOrchestrateModal,
  loadOrchestrateRecentFiles,
  saveOrchestrateRecentFile,
  removeOrchestrateRecentFile,
  selectOrchestrateRecentFile,
  loadOrchestratePluginTemplates,
  selectOrchestratePluginTemplate,
  parseOrchestrationFile,
  addOrchestrateAgent,
  removeOrchestrateAgent,
  createAllOrchestrateAgents,
  openOrchestrateDirDialog,
  runOrchestration,
  previewOrchestration,
  handleApproval,
  isOrchestrateFile,
  filterOrchestrateEntries,
  fetchOrchestrateEntries,
  toggleOrchestrateBrowser,
  orchestrateInitialBrowsePath,
  enterOrchestrateDir,
  goToOrchestrateParentDir,
  onOrchestrateSelectFile,
  onOrchestrateLocalSelect,
  onOrchestrateLocalFileChange,
  handleOrchestrateSearchKeydown,
  syncOrchestrateKeyboardSelection,
  scrollToOrchestrateSelected,
  onOrchestrateNodeChange,
} = useOrchestrate({
  agentList,
  availableNodeOptions,
  buildNodeHttpUrl,
  fetchWithAuth,
  filteredNodeOptionsForCreateAgent,
  getDefaultCreateAgentNodeId,
  getGatewayAddress,
  hasNoPanel,
  openAgentInPanel,
  pipelineStore,
  pipelineVersion,
  setWorkspaceSidebarView,
  showToast,
  showWorkspaceSidebar,
  readFileAsDataUrl,
  createAgentWithOptions,
  fetchAgentList,
  fetchNodeStatus,
  dirDialogContext,
  openDirDialog,
  startAgentListRefresh,
  defaultProxyNode,
  modelGroups,
  fetchModelGroups,
})
// 切换当前工作的 Agent

// 同步指定 Agent 的输入模式与提示到全局/面板状态
// 用于 input_request 到达时更新 UI（多行 textarea 与单行 input 的切换依据）


// 终端域（拆自 composable useTerminal）：xterm 实例管理、独立终端会话、
// 终端浮动面板、终端共享、execution chunks 重建。依赖注入与 App.vue 保持一致。
const {
  terminalHosts,
  terminals,
  getExecutionSessionKey,
  terminalSessions,
  activeTerminalId,
  independentTerminalHosts,
  isCreatingTerminalSession,
  terminalCreationTracker,
  _debouncedSaveExecHistory,
  appendExecution,
  disposeExecutionTerminal,
  finalizeStaleExecutionTerminals,
  setTerminalRef,
  setTerminalHostRef,
  initIndependentTerminal,
  attachTerminalSession,
  restoreTerminalSessions,
  applyTerminalThemeToAll,
  createTerminalForSelectedNode,
  createTerminalForNode,
  createTerminalForAgent,
  closeTerminal,
  saveTerminalPanelRect,
  terminalPanelInteraction,
  ensureTerminalPanelInViewport,
  startTerminalPanelMove,
  startTerminalPanelResize,
  switchTerminal,
  sendTerminalResize,
  showTerminalShareModal,
  terminalShareRead,
  terminalShareInteract,
  openTerminalShareDialog,
  saveTerminalShare,
  filteredUserOptionsForTerminalShare,
} = useTerminal({
  socket,
  sockets,
  currentAgentId,
  currentAgent,
  allOutputs,
  isExecuting,
  windowWidth,
  activeWindow,
  auth,
  showTerminalPanel,
  selectedTerminalNodeId,
  getGatewayAddress,
  fetchWithAuth,
  getHttpProtocol,
  sendMessageToAgentByIdGetter: () => sendMessageToAgentById,
  scrollSessionToBottomGetter: () => scrollSessionToBottom,
  getCurrentAgentNodeId,
  showWorkspaceHostView,
  clamp,
  PANEL_DRAG_ACTIVATION_DISTANCE,
  BASE_Z_INDEX,
  ACTIVE_Z_INDEX,
  focusWindow,
  fetchUserList,
  showToast,
  availableUserOptions,
  historyStorage,
})
// 消息处理（拆自 composable useMessage）：WebSocket 消息分发、输入处理、缓冲区、消息渲染。
// 依赖注入与 App.vue 保持一致。connectErrorMessage 定义在调用点之后（useGatewayConnection），
// 以 getter 形式注入；其余依赖均定义在调用点之前可直传。
const {
  syncAgentInputMode,
  handleMessage,
  handleEvalJsRequest,
  handleEditorOpenFile,
  getEditorSelection,
  sendSelectionToAgent,
  safeSerialize,
  renderMessageHtml,
  appendOutput,
  scrollSessionToBottom,
  copyToClipboard,
  isCursorAtFirstLine,
  isCursorAtLastLine,
  pendingFileUploads,
  handleFileUploadResponse,
  uploadImageToNode,
  insertTextAtCursor,
  closeBufferPanelIfForAgent,
  updateInputBuffer,
  appendToInputBuffer,
  submitCompletion,
  sendInputDirectly,
  sendInputResult,
  sendBufferedInput,
  clearBuffer,
  loadBufferToInput,
  saveBufferEdit,
  sendConfirmResult,
  handlePanelConfirm,
  handlePanelCancelConfirm,
  restoreWaitingConfirmUI,
  sendMessageToAgentById,
} = useMessage({
  outputList,
  currentAgentId,
  inputText,
  inputBuffers,
  panelConfirmData,
  inputMode,
  agentStatuses,
  panelInputTexts,
  inputRequests,
  agentList,
  allOutputs,
  pendingConfirmAgentId,
  pendingInputAgentId,
  panels,
  sockets,
  socket,
  inputTip,
  panelInputTips,
  panelInputModes,
  streamingMessages,
  bufferPanelAgentId,
  bufferEditText,
  panelOutputLists,
  chatName,
  username,
  showBufferPanel,
  panelInputPasswords,
  sessionPanelRefs,
  confirmDialog,
  historyOffset,
  hasMoreHistory,
  auth,
  showConnectModal,
  pipelineStore,
  notifyOnExit,
  notifyOnInput,
  isCurrentAgent,
  isAutoScrollEnabled,
  isAnyModalOpen,
  showToast,
  sendSystemNotification,
  notifyInputRequest,
  handleAutoRead,
  sendMessageToAgent,
  loadHistoryMessages,
  getActiveWorkspaceView,
  onPipelineEvent,
  handleChatMessage,
  resolveAgentRelativePath,
  openWorkspaceFile,
  getGatewayAddress,
  buildNodeHttpUrl,
  fetchWithAuth,
  showConfirm,
  terminalSessions,
  appendExecution,
  getExecutionSessionKey,
  isCreatingTerminalSession,
  terminalCreationTracker,
  activeTerminalId,
  independentTerminalHosts,
  initIndependentTerminal,
  attachTerminalSession,
  closeTerminal,
  closePaneForTerminal,
  finalizeStaleExecutionTerminals,
  connectErrorMessageGetter: () => connectErrorMessage,
  ensureAgentEditorPane,
  editorModels,
})
let heartbeatTimer = null // 心跳定时器（App.vue 管理生命周期：onMounted 启动 / onUnmounted 清理）
// 网关连接（Gateway WebSocket 连接 + 多 Agent 连接 + 心跳检测），拆自独立 composable
// 依赖 socket/sockets（App.vue 顶层创建）/auth/username/myClientId/terminalSessions/allOutputs/
// currentAgentId/agentList/agentStatuses/showConnectModal/showSettingsModal/userAccessibleNodes/
// gitCustomDir/parseGatewayAddress/buildWebSocketUrl/buildWebSocketProtocols/buildAgentWebSocketUrl/
// getGatewayAddress/buildNodeHttpUrl/fetchWithAuth/loginWithPassword/hasAuthToken/
// startAgentListRefresh/startNodeStatusRefresh/restoreVirtualWorkspaceDirs/loadGitCustomDir/
// refreshUserInfo/fetchUserPermissions/fetchModelGroups/fetchNodeStatus/fetchUserAccessibleNodes/
// restoreTerminalSessions/getOrCreateClientId/sendChatMessageToServer/loadHistoryMessages/
// closeTerminal/handleMessage/getAgentLastSeq/showToast/showConfirm，
// 须在 useChat/useTerminal 之后调用（依赖其返回的 myClientId/terminalSessions 等）
const {
  gatewayUrl,
  lastPongTime,
  HEARTBEAT_INTERVAL,
  HEARTBEAT_TIMEOUT,
  connecting,
  agentConnecting,
  connectingAgents,
  connectErrorMessage,
  isRestartingGateway,
  restartNodeId,
  restartFrontendService,
  reconnecting,
  reconnectAttempts,
  reconnectTimer,
  reconnectInterval,
  userDisconnected,
  isAutoConnecting,
  connectionStatus,
  connectionLabel,
  connect,
  disconnect,
  reconnect,
  disconnectAll,
  handleRestartGateway,
  confirmRestartGateway,
  restartGateway,
  connectToAgent,
  autoConnectToOnlineAgents,
  checkHeartbeatTimeout,
  sendHeartbeat,
} = useGatewayConnection({
  socket,
  sockets,
  auth,
  username,
  myClientId,
  terminalSessions,
  allOutputs,
  currentAgentId,
  agentList,
  agentStatuses,
  showConnectModal,
  showSettingsModal,
  autoLoginEnabled,
  userAccessibleNodes,
  gitCustomDir,
  parseGatewayAddress,
  buildWebSocketUrl,
  buildWebSocketProtocols,
  buildAgentWebSocketUrl,
  getGatewayAddress,
  buildNodeHttpUrl,
  fetchWithAuth,
  loginWithPassword,
  hasAuthToken,
  startAgentListRefresh,
  startNodeStatusRefresh,
  restoreVirtualWorkspaceDirs,
  loadGitCustomDir,
  refreshUserInfo,
  fetchUserPermissions,
  fetchModelGroups,
  fetchNodeStatus,
  fetchUserAccessibleNodes,
  restoreTerminalSessions,
  getOrCreateClientId,
  sendChatMessageToServer,
  loadHistoryMessages,
  closeTerminal,
  handleMessage,
  getAgentLastSeq,
  showToast,
  showConfirm,
  loadPluginExtensionsForUi,
  restoreWorkspacePaneContentsOnConnect,
})
// 连接建立后补触发编辑器 pane 内容恢复（useGatewayConnection 在 ws.onopen 时调用）。
// 场景：首次 fetchAgentList 早于网关连接建立，useAgents 内的恢复因缺鉴权被跳过。
// 幂等：restoreWorkspacePaneContents 内部有一次性标志，且前置条件不满足时不消耗标志。
function restoreWorkspacePaneContentsOnConnect() {
  if (canRestoreWorkspacePaneContents()) {
    restoreWorkspacePaneContents()
  }
}
function sendInterrupt() {
  const message = {
    type: 'interrupt',
    payload: {},
  }
  sendMessageToAgent(message)
}

function sendManualInterruptToPanel(panel) {
  if (!panel || !panel.agentId) {
    console.warn('[SEND] Invalid panel for manual interrupt')
    return
  }
  const message = {
    type: 'manual_interrupt',
    payload: {},
  }
  sendMessageToAgentById(panel.agentId, message)
}

function confirmClearHistory() {
  // 先关闭设置弹窗
  showSettingsModal.value = false
  
  showConfirm(
    '确定要清除所有历史记录吗？此操作不可撤销。',
    () => {
      if (historyStorage.clearHistory()) {
        // 清除当前 Agent 的消息
        allOutputs.value.set(currentAgentId.value, [])
        // 重置历史加载状态
        historyOffset.value = 0
        hasMoreHistory.value = true
        // seq 由 getAgentLastSeq() 从历史记录获取，清除历史后自动返回 -1
      } else {
        console.error('[HISTORY] Failed to clear history')
      }
      // 无论清除是否成功，都关闭设置弹窗
      showSettingsModal.value = false
    }
  )
}






// SessionPanel 浮动面板（状态 + 拖拽/缩放交互），从 App.vue 拆出到 composables/useSessionPanel.js
// 依赖 activeWindow/ACTIVE_Z_INDEX/BASE_Z_INDEX/clamp/windowWidth/PANEL_DRAG_ACTIVATION_DISTANCE/focusWindow，
// 均定义在本调用点之前，以直传方式注入。
// 说明：会话面板现统一由 pane 树承载（SessionPanel 以 embedded=true 内嵌渲染，位置/尺寸由
// pane 分割布局决定），故浮动模式的位置持久化（jarvis_session_panel_rect_*）已无消费方：
// 不再接回 sessionPanelRects / getSessionPanelStyle，避免维护一条永远不生效的恢复链路。
useSessionPanel({
  // 直传（定义在本调用点之前）
  activeWindow,
  ACTIVE_Z_INDEX,
  BASE_Z_INDEX,
  clamp,
  windowWidth,
  PANEL_DRAG_ACTIVATION_DISTANCE,
  focusWindow,
})




// 监听面板显示状态
watch(showWorkspacePanel, (visible) => {
  if (visible) {
    startWorkspaceFileHeartbeat()
    return
  }

  stopWorkspaceFileHeartbeat()
})

watch(activeWorkspaceTabPath, () => {
  startWorkspaceFileHeartbeat()
})

// 把注册表中的快捷键字符串（如 "Ctrl+Alt+Shift+D" / "F2"）解析为匹配条件

// 把注册表中的快捷键字符串（如 "Ctrl+Alt+Shift+D" / "F2"）解析为匹配条件

// 把注册表中的快捷键字符串（如 "Ctrl+Alt+Shift+D" / "F2"）解析为匹配条件
function parseShortcut(shortcut) {
  if (!shortcut || typeof shortcut !== 'string') return null
  const parts = shortcut.split('+').map(p => p.trim()).filter(Boolean)
  if (!parts.length) return null
  const cond = { ctrl: false, alt: false, shift: false, key: '' }
  for (const part of parts) {
    const lower = part.toLowerCase()
    if (lower === 'ctrl' || lower === 'cmd' || lower === 'meta') cond.ctrl = true
    else if (lower === 'alt' || lower === 'option') cond.alt = true
    else if (lower === 'shift') cond.shift = true
    else cond.key = part
  }
  return cond.key ? cond : null
}

// 判断键盘事件是否命中某个快捷键（基于 event.code，避免受输入法/键盘布局影响）
function matchShortcut(shortcut, event) {
  const cond = parseShortcut(shortcut)
  if (!cond) return false
  const ctrlPressed = event.ctrlKey || event.metaKey
  if (ctrlPressed !== cond.ctrl) return false
  if (event.altKey !== cond.alt) return false
  if (event.shiftKey !== cond.shift) return false
  const key = cond.key
  if (/^[a-z]$/i.test(key)) return event.code === 'Key' + key.toUpperCase()
  if (/^[0-9]$/.test(key)) return event.code === 'Digit' + key
  if (key === '`') return event.code === 'Backquote'
  if (key === ',') return event.code === 'Comma'
  if (key === '/') return event.code === 'Slash'
  if (key === '\\') return event.code === 'Backslash'
  if (key === 'Backspace') return event.code === 'Backspace'
  if (/^F[0-9]{1,2}$/i.test(key)) return event.code === key.toUpperCase()
  return event.key === key
}

// 判断事件目标是否是可编辑元素（输入框 / 文本域 / contentEditable）
// 用于全局快捷键避让：在可编辑元素中按键应保留原生行为
function isEditableElement(target) {
  if (!target || typeof target !== 'object') return false
  const tagName = String(target.tagName || '').toLowerCase()
  if (tagName === 'input' || tagName === 'textarea' || tagName === 'select') return true
  if (target.isContentEditable) return true
  return false
}

// 判断焦点是否在 Monaco 编辑器内部（含其隐藏输入框 textarea.ime-text-area）
// 用于全局快捷键避让：编辑器聚焦时，Monaco 自带键位（多光标 / 跳转括号 / 重命名符号）
// 应优先于全局快捷键生效，避免全局分支抢先 preventDefault 把编辑器原生行为吃掉
function isMonacoEditorFocused() {
  const el = document.activeElement
  if (!el || typeof el.closest !== 'function') return false
  return !!el.closest('.monaco-editor')
}

// 判断焦点是否在终端（xterm）内部。xterm 通过隐藏的 <textarea class="xterm-helper-textarea">
// 接收键盘输入，其 tagName 已是 textarea（isEditableElement 可覆盖）；这里再按 .xterm 容器
// 显式兜底，避免依赖 xterm 内部 DOM 结构变化，确保终端聚焦时空格序列不生效。
function isTerminalFocused() {
  const el = document.activeElement
  if (!el || typeof el.closest !== 'function') return false
  return !!el.closest('.xterm')
}

// 编辑器是否已「脱离」全局快捷键控制：在 Monaco 编辑器里按 ESC 后置 true，
// 使 Ctrl+A 不再被编辑器全选吃掉，而是触发命令面板（列出 Agent）。
// 重新点击/聚焦编辑器时自动恢复为 false（见 bindWorkspaceViewEvents 的 onDidFocusEditorText）。
const editorShortcutLocked = ref(false)

// ===== 空格 Leader 按键序列 =====
// 整体重设计：用「空格 + 领域键 + 动作键」的两级按键序列替代大量 Ctrl+Alt(+Shift)+字母 组合键。
// 语义键一律用无修饰键的单字母，绝对不被系统/浏览器拦截（用户环境 Ctrl+Alt+Shift 被系统软件拦截）。
// 流程：按空格进入序列 → 弹浮窗显示领域 → 按领域键(如 a) → 弹浮窗显示该领域动作 → 按动作键执行。
// ESC 中断；浮窗一直显示直到用户按键或 ESC 中断（不设超时自动退出）；
// 焦点在输入框/编辑器/终端时空格保留为正常输入。
// 序列状态：active 是否激活；path 为已输入的键序列（[]=待选领域，['a']=已选领域等待动作）
const spaceSeq = ref({ active: false, path: [] })

// 空格序列激活期间锁定焦点：防止焦点转移到可编辑元素（含多行输入框/编辑器/终端），
// 否则后续序列按键会被输入框捕获而不是推进序列。
function handleSpaceSeqFocusIn(e) {
  if (!spaceSeq.value.active) return
  const target = e.target
  if (isEditableElement(target) || isMonacoEditorFocused() || isTerminalFocused()) {
    // 阻止焦点落入可编辑元素：blur 回 body，让按键继续走全局 keydown 推进序列
    if (target && typeof target.blur === 'function') target.blur()
  }
}

function enterSpaceSeq() {
  spaceSeq.value = { active: true, path: [] }
  // 进入序列时若焦点在可编辑元素，立即移开，避免后续按键被输入框捕获
  const el = document.activeElement
  if (el && (isEditableElement(el) || isMonacoEditorFocused() || isTerminalFocused())) {
    el.blur()
  }
}
function exitSpaceSeq() {
  spaceSeq.value = { active: false, path: [] }
}
// 当前空格序列对应的命令分组（供浮窗渲染）：每一级都按「领域前缀」分组展示。一级（未选领域）
// 显示完整序列（如 ad=显示变更）；选定领域后（如 Space a）组内命令只显示动作键（如 d 显示变更），
// 不再重复领域前缀。只保留当前前缀对应的分组，让用户看到「当前前缀」下的全部可选项。
const spaceSeqOptions = computed(() => {
  const path = spaceSeq.value.path || []
  const prefix = path.join('')
  const showPrefix = path.length === 0
  return Object.entries(SPACE_COMMANDS)
    .filter(([gKey]) => path.length === 0 || gKey === prefix)
    .map(([gKey, g]) => ({
      key: gKey,
      label: g.label,
      active: path[0] === gKey,
      children: Object.entries(g.children || {}).map(([ck, leaf]) => ({
        key: showPrefix ? gKey + ck : ck,
        label: leaf.label,
        active: path.length === 2 && prefix === gKey + ck,
      })),
    }))
})

// 弹窗焦点陷阱：返回当前可见的弹窗容器（多个弹窗同时打开时取最顶层）
function getActiveOverlay() {
  const overlays = document.querySelectorAll('.modal-overlay, .palette-overlay')
  for (let i = overlays.length - 1; i >= 0; i--) {
    const el = overlays[i]
    // 仅取真正渲染且可见的（v-if 控制的弹窗关闭后不在 DOM 中；再排除 display:none）
    if (el.offsetParent !== null || el.getClientRects().length > 0) return el
  }
  return null
}

// 弹窗焦点恢复：记录弹窗打开前的焦点元素，弹窗关闭后恢复
let overlayReturnFocusEl = null
let overlayObserver = null

// 收集弹窗内可聚焦元素（Tab 循环目标）
function getFocusableElements(container) {
  const selector = [
    'button:not([disabled])',
    'input:not([disabled]):not([type="hidden"])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    'a[href]',
    '[tabindex]:not([tabindex="-1"])'
  ].join(', ')
  return Array.from(container.querySelectorAll(selector)).filter(
    (el) => el.offsetParent !== null || el.getClientRects().length > 0
  )
}

// 全局键盘事件处理
function handleGlobalKeydown(event) {
  const isModifierPressed = event.ctrlKey || event.metaKey

  // ===== 弹窗焦点陷阱：Tab/Shift+Tab 在弹窗内循环，不跳出到背后页面 =====
  if (event.key === 'Tab') {
    const overlay = getActiveOverlay()
    if (overlay) {
      // 记录弹窗打开前的焦点（供关闭后恢复）；若焦点已在弹窗内则不重复记录
      if (!overlayReturnFocusEl && !overlay.contains(document.activeElement)) {
        overlayReturnFocusEl = document.activeElement
      }
      const focusables = getFocusableElements(overlay)
      if (focusables.length) {
        const first = focusables[0]
        const last = focusables[focusables.length - 1]
        const active = document.activeElement
        if (event.shiftKey) {
          // Shift+Tab：从第一个（或弹窗外的焦点）回绕到最后一个
          if (active === first || !overlay.contains(active)) {
            event.preventDefault()
            last.focus()
          }
        } else {
          // Tab：从最后一个（或弹窗外的焦点）回绕到第一个
          if (active === last || !overlay.contains(active)) {
            event.preventDefault()
            first.focus()
          }
        }
      }
      return
    }
  }

  // ===== 空格 Leader 按键序列（优先于其他所有分支）=====
  if (spaceSeq.value.active) {
    // ESC 中断序列
    if (event.key === 'Escape') {
      event.preventDefault()
      exitSpaceSeq()
      return
    }
    // 空格再次按下：重置到第一级（重新选择领域）
    if (event.code === 'Space') {
      event.preventDefault()
      spaceSeq.value = { active: true, path: [] }
      return
    }
    // 无修饰键字母：推进序列
    if (!event.ctrlKey && !event.altKey && !event.metaKey && /^[a-z]$/i.test(event.key)) {
      const key = event.key.toLowerCase()
      const path = spaceSeq.value.path
      if (path.length === 0) {
        // 第一级：选择领域
        if (SPACE_COMMANDS[key]) {
          event.preventDefault()
          spaceSeq.value = { active: true, path: [key] }
        } else {
          exitSpaceSeq()
        }
      } else {
        // 第二级：选择动作
        const group = SPACE_COMMANDS[path[0]]
        const leaf = group?.children?.[key]
        if (leaf) {
          const action = actionDefs.find(a => a.id === leaf.actionId)
          exitSpaceSeq()
          event.preventDefault()
          if (action && typeof action.run === 'function') {
            onCommandRun(action)
          }
        } else {
          exitSpaceSeq()
        }
      }
      return
    }
    // 其他键（含修饰键组合）：退出序列并继续正常流程
    exitSpaceSeq()
  }

  // 进入空格序列：空格键（无修饰键、焦点不在输入框/编辑器/终端）
  if (event.code === 'Space' && !event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey) {
    if (isEditableElement(event.target) || isMonacoEditorFocused() || isTerminalFocused()) return
    event.preventDefault()
    enterSpaceSeq()
    return
  }

  // Ctrl/Cmd + P：编辑器聚焦时让位给 Monaco（其内置命令面板 editor.action.quickCommand 由
  // 我们额外绑定的 Ctrl+P addAction 触发）；否则打开 Jarvis 命令面板（登录界面不响应）
  // 排除 Shift：Ctrl+Shift+P 走下方「文件名搜索」分支（open-editor-file-search）
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyP') {
    if (showConnectModal.value) return
    // 编辑器聚焦时让位，让事件继续传播到 Monaco 触发其命令面板 addAction
    if (isMonacoEditorFocused()) return
    event.preventDefault()
    if (!showCommandPalette.value) {
      // 打开前记录焦点所在区域，供"关闭/分离当前焦点面板"使用
      commandPaletteFocusKey = getFocusedZoneKey()
      // 快捷键打开时清空预输入，避免沿用上次宠物菜单带入的查询
      commandPaletteInitialQuery.value = ''
    }
    showCommandPalette.value = !showCommandPalette.value
    return
  }

  // Ctrl/Cmd + A 打开命令面板并直接展示 Agent 列表（预输入 a>）
  // 注意：Ctrl+A 是「全选」的通用快捷键，焦点在 Monaco 编辑器或输入框时须让位，
  // 否则会把编辑器/输入框的全选行为吃掉。
  // 例外：编辑器已按 ESC「脱离」快捷键控制（editorShortcutLocked）时不再让位，
  // 让 Ctrl+A 触发命令面板，而不是在编辑器里全选。
  // 普通输入框（textarea/input/contentEditable）无条件让位：即使 editorShortcutLocked
  // 为 true（曾按 ESC 脱离编辑器），进入输入框后 Ctrl+A 仍应恢复为原生全选。
  // 排除 Shift：Ctrl+Shift+A 不触发本分支（避免误拦截）
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyA') {
    if (showConnectModal.value) return
    if (isEditableElement(event.target) || (!editorShortcutLocked.value && isMonacoEditorFocused())) return
    event.preventDefault()
    commandPaletteFocusKey = getFocusedZoneKey()
    commandPaletteInitialQuery.value = 'a>'
    showCommandPalette.value = true
    return
  }

  // Ctrl/Cmd + F 打开命令面板并直接进入文件搜索（预输入 f>）
  // 注意：Ctrl+F 是「查找」的通用快捷键，焦点在 Monaco 编辑器或输入框时须让位，
  // 否则会把编辑器/输入框的原生查找行为吃掉。
  // 例外：编辑器已按 ESC「脱离」快捷键控制（editorShortcutLocked）时不再让位。
  // 普通输入框（textarea/input/contentEditable）无条件让位：即使 editorShortcutLocked
  // 为 true（曾按 ESC 脱离编辑器），进入输入框后 Ctrl+F 仍应恢复为原生查找。
  // 排除 Shift：Ctrl+Shift+F 走下方「内容搜索」分支（open-editor-global-search）
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyF') {
    if (showConnectModal.value) return
    if (isEditableElement(event.target) || (!editorShortcutLocked.value && isMonacoEditorFocused())) return
    event.preventDefault()
    commandPaletteFocusKey = getFocusedZoneKey()
    commandPaletteInitialQuery.value = 'f>'
    showCommandPalette.value = true
    return
  }

  // Ctrl/Cmd + Alt + Shift + 方向键：在大厅中按方向选中节点（相对当前选中节点的位置，
  // 无选中时从该方向的反向边缘开始，如 → 取最左侧的第一个节点）。
  // 与节点操作快捷键（Ctrl+Alt+Shift+字母）保持一致的「加 Shift 即作用于节点」约定。
  if (event.ctrlKey && event.altKey && event.shiftKey &&
      (event.key === 'ArrowLeft' || event.key === 'ArrowRight' || event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
    // 编辑器聚焦时让位给 Monaco 原生键位（Ctrl+Alt+↑/↓ 为插入光标，Shift 变体为选区变体）
    if (isMonacoEditorFocused()) return
    event.preventDefault()
    showCommandPalette.value = false
    const dirMap = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' }
    const lobby = petLobbyRef.value
    if (lobby && typeof lobby.selectNodeInDirection === 'function' && lobby.selectNodeInDirection(dirMap[event.key])) {
      return
    }
    return
  }

  // Ctrl/Cmd + Alt + 方向键：优先在大厅中按方向选中 Agent（相对当前选中宠物的位置，
  // 无选中时从该方向最靠边的一只开始）；大厅无宠物时回退为区域级焦点跳转
  // （Session Panel / 集成终端 / 编辑器）。使用 Ctrl+Alt 组合，避免与输入框/其它控件的方向键行为冲突
  if (event.ctrlKey && event.altKey && !event.shiftKey &&
      (event.key === 'ArrowLeft' || event.key === 'ArrowRight' || event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
    const dirMap = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' }
    const dir = dirMap[event.key]
    // 编辑器聚焦时让位给 Monaco 的 addAction（Ctrl+Alt+←/→ 为「上一次/下一次编辑位置」跳转，
    // Ctrl+Alt+↑/↓ 为「在上/下方插入光标」多光标编辑）。左右方向键在只读模式下同样让位，
    // 保证编辑位置跳转始终可用；上下方向键仅在可编辑模式让位（只读时多光标本就不生效，继续切 pane）。
    if (isMonacoEditorFocused()) {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') return
      if (isWorkspaceEditable.value) return
    }
    event.preventDefault()
    showCommandPalette.value = false
    const inWorkspace = getFocusedZoneKey() === 'workspace' || getNamedPanelFocusKey() === 'workspace'
    // 工作区：切换激活的分割区域（pane）
    if (inWorkspace && showWorkspacePanel.value) {
      if (moveActivePaneInDirection(dir)) return
      return
    }
    // 大厅：切换 Agent
    const lobby = petLobbyRef.value
    if (lobby && typeof lobby.selectAgentInDirection === 'function' && lobby.selectAgentInDirection(dir)) {
      return
    }
    moveFocusInDirection(dir)
    return
  }

  // Ctrl/Cmd + S 保存当前编辑器标签
  // 仅当焦点确实落在编辑器工作区（含 Monaco 编辑器 / 标签栏 / 侧边栏）时才保存；
  // 否则不拦截，避免在前端主界面误触发「文件已保存」提示。
  if (isModifierPressed && !event.altKey && event.key === 's') {
    if (getFocusedZoneKey() === 'workspace' &&
        showWorkspacePanel.value && activeWorkspaceTab.value && !activeWorkspaceTab.value.loading) {
      event.preventDefault()
      saveActiveWorkspaceTab()
    }
    return
  }

  // Ctrl/Cmd + Shift + F 快速抵达编辑器侧边栏的「内容搜索」（编辑器未打开时不响应）
  if (isModifierPressed && !event.altKey && event.shiftKey && event.code === 'KeyF') {
    if (!showWorkspacePanel.value) return
    // 输入框内保留默认行为（避免打断输入）；编辑器内例外——允许在编辑器里选中文字后直接搜索
    if (isEditableElement(event.target) && !isMonacoEditorFocused()) return
    event.preventDefault()
    openWorkspaceGlobalSearch('content')
    return
  }

  // Ctrl/Cmd + Shift + P 快速抵达编辑器侧边栏的「文件名搜索」（编辑器未打开时不响应）
  if (isModifierPressed && !event.altKey && event.shiftKey && event.code === 'KeyP') {
    if (!showWorkspacePanel.value) return
    // 输入框内保留默认行为（避免打断输入）；编辑器内例外——允许在编辑器里选中文字后直接搜索
    if (isEditableElement(event.target) && !isMonacoEditorFocused()) return
    event.preventDefault()
    openWorkspaceGlobalSearch('filename')
    return
  }

  // Ctrl/Cmd + Shift + E 快速抵达编辑器侧边栏的目录树（编辑器未打开时不响应）
  if (isModifierPressed && !event.altKey && event.shiftKey && event.code === 'KeyE') {
    if (!showWorkspacePanel.value) return
    // 输入框内保留默认行为（避免打断输入）
    if (isEditableElement(event.target)) return
    event.preventDefault()
    setWorkspaceSidebarView('files')
    focusFileTreeContainer()
    return
  }

  // Ctrl/Cmd + E 打开/隐藏编辑器面板
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyE') {
    event.preventDefault()
    if (showWorkspacePanel.value) {
      closeWorkspacePanel()
    } else {
      showWorkspacePanel.value = true
    }
    return
  }

  // Ctrl/Cmd + L 打开命令面板并直接展示 Agent 列表（预输入 a>）
  // 与 registry 的 open-agent-list（Ctrl+L）保持一致；浏览器默认聚焦地址栏需拦截
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyL') {
    if (showConnectModal.value) return
    // 输入框内保留默认行为（避免打断输入）
    if (isEditableElement(event.target)) return
    event.preventDefault()
    commandPaletteFocusKey = getFocusedZoneKey()
    commandPaletteInitialQuery.value = 'a>'
    showCommandPalette.value = true
    return
  }
  // Ctrl/Cmd + N 打开创建 Agent 弹窗（拦截浏览器新建窗口）
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyN') {
    // 登录界面不响应
    if (showConnectModal.value) return
    // 输入框内保留默认行为（避免打断输入）
    if (isEditableElement(event.target)) return
    event.preventDefault()
    openCreateAgentModal()
    return
  }

  // Ctrl + ` 打开/隐藏终端面板
  if (event.ctrlKey && !event.altKey && event.key === '`') {
    event.preventDefault()
    if (socket.value) {
      toggleTerminalPanel()
    }
  }



  // Ctrl + Alt + Enter 发送缓冲区内容（当缓冲区有内容时生效）
  if (event.ctrlKey && event.altKey && event.key === 'Enter') {
    if (hasBufferedInput.value) {
      event.preventDefault()
      sendBufferedInput()
    }
  }

  // F2 重命名：同一物理键在不同场景下复用，按 registry 的 shortcutScope 分派
  // - global 场景：重命名当前 Agent（优先级高于节点）
  // - node 场景：无当前 Agent 时，大厅中选中节点则重命名该节点
  // 已打开 Agent 重命名弹窗时不重复触发
  if (event.key === 'F2') {
    if (showRenameAgentModal.value) return
    // 编辑器聚焦时让位给 Monaco 的「重命名符号」（F2）
    if (isMonacoEditorFocused()) return
    const agent = getCurrentAgentOrNull()
    if (agent) {
      event.preventDefault()
      renameAgent(agent)
      return
    }
    const lobby = petLobbyRef.value
    if (lobby && typeof lobby.renameActiveNode === 'function' && lobby.renameActiveNode()) {
      event.preventDefault()
    }
    return
  }

  // Delete 删除宠物大厅中选中的 Agent（需二次确认）
  // 仅在宠物大厅有选中宠物、且焦点不在可编辑元素时生效，避免影响正常的删除字符操作
  if (event.key === 'Delete' && !isModifierPressed && !event.altKey && !event.shiftKey) {
    if (!isEditableElement(event.target) && lobbyActiveAgentId.value) {
      const agent = agentList.value.find(a => a.agent_id === lobbyActiveAgentId.value)
      if (agent) {
        event.preventDefault()
        deleteAgent(agent.agent_id)
        return
      }
    }
  }

  // Ctrl/Cmd + \ 左右分割当前激活 pane；Ctrl/Cmd + - 上下分割
  // 只要工作区打开（不再限定编辑器 file 视图）且非移动端即生效；未分割时先分割激活 pane。
  // 上下分割改用 Ctrl+-（替代原 Ctrl+Shift+\，避免与 Monaco「跳转到匹配括号」冲突；
  // 同时覆盖 Monaco 的 Ctrl+- 缩小字号，用户不需要缩放）。
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'Backslash') {
    if (showWorkspacePanel.value && windowWidth.value > 768) {
      event.preventDefault()
      splitWorkspacePane(activePaneId.value, 'row')
      return
    }
  }
  // Ctrl/Cmd + - 上下分割（主键盘减号 Minus / 小键盘减号 NumpadSubtract）
  if (isModifierPressed && !event.altKey && !event.shiftKey &&
      (event.code === 'Minus' || event.code === 'NumpadSubtract')) {
    if (showWorkspacePanel.value && windowWidth.value > 768) {
      event.preventDefault()
      splitWorkspacePane(activePaneId.value, 'column')
      return
    }
  }

  // Ctrl/Cmd + W 关闭当前焦点所在的面板（需拦截浏览器原生关闭标签页行为）
  // 焦点在面板内（终端/编辑器/聊天/会话面板）时优先关闭该面板；
  // 焦点不在任何面板内（即处于宠物大厅）且有激活宠物时，改为「隐藏该 Agent 输出并取消选中」
  // 排除 Shift：Ctrl+Shift+W 不触发本分支（避免误拦截浏览器/其它行为）
  if (isModifierPressed && !event.altKey && !event.shiftKey && event.code === 'KeyW') {
    event.preventDefault()
    // 编辑器处于分割态且焦点在编辑器工作区内：Ctrl+W 优先关闭「激活 pane 的文件」
    // （VS Code 语义）；无文件则关闭该 pane。未分割态由 closeFocusedPanel 统一处理。
    if (workspacePaneCount.value > 1 && workspaceMainView.value === 'file' && windowWidth.value > 768) {
      const editorZone = getFocusedZoneKey()
      const namedKey = getNamedPanelFocusKey()
      if (editorZone === 'workspace' || namedKey === 'workspace') {
        if (handleWorkspaceCloseShortcut()) return
        closeFocusedPanel()
        return
      }
    }
    // 命名面板（terminal/workspace/chat）内：即使焦点未落在可聚焦元素上（仅鼠标点击过面板），
    // 也应关闭该面板，而不是被大厅逻辑拦截
    if (!getFocusedZoneKey() && !getNamedPanelFocusKey()) {
      const lobby = petLobbyRef.value
      if (lobby && typeof lobby.hideActiveOutputAndClose === 'function' && lobby.hideActiveOutputAndClose()) {
        return
      }
    }
    closeFocusedPanel()
    return
  }

  // ESC 键关闭所有对话框
  if (event.key === 'Escape') {
    // Panel 右键菜单打开时优先关闭它
    if (panelContextMenu.value.visible) {
      closePanelContextMenu()
      return
    }
    // 补全面板打开时优先关闭它（焦点可能仍在输入框，需在此统一处理）
    if (showCompletions.value) {
      closeCompletionsWithoutSelect()
      return
    }
    // 命令面板打开时优先关闭它
    if (showCommandPalette.value) {
      showCommandPalette.value = false
      return
    }
    // 网络拓扑大图打开时优先关闭它
    if (showTopologyOverlay.value) {
      showTopologyOverlay.value = false
      return
    }
    // 管理面板打开时优先关闭它
    if (showAdminPanel.value) {
      showAdminPanel.value = false
      return
    }
    // 关于弹窗打开时优先关闭它
    if (showAboutModal.value) {
      showAboutModal.value = false
      return
    }
    // 弹出面板（diff/rules/tools/缓存/重命名/权限管理）：Esc 关闭
    if (showDiffModal.value) {
      // 移动端详情态：Esc 先退回文件列表，再按一次才关闭弹窗
      if (diffMobileShowDetail.value) {
        diffMobileShowDetail.value = false
        return
      }
      showDiffModal.value = false
      return
    }
    if (showRulesModal.value) {
      showRulesModal.value = false
      return
    }
    if (showToolsModal.value) {
      showToolsModal.value = false
      return
    }
    if (showRenameAgentModal.value) {
      showRenameAgentModal.value = false
      return
    }
    if (showEditAccessModal.value) {
      showEditAccessModal.value = false
      return
    }
    if (showBufferPanel.value) {
      showBufferPanel.value = false
      return
    }
    // 如果对话框打开，关闭对话框
    if (showSettingsModal.value) {
      showSettingsModal.value = false
    } else if (showCreateAgentModal.value) {
      closeCreateAgentModal()
    } else if (showQuickCreateAgentModal.value) {
      showQuickCreateAgentModal.value = false
    } else if (showSessionDialog.value) {
      cancelSessionDialog()
    } else if (showDirDialog.value) {
      cancelDirDialog()
    } else if (showOpenDirDialog.value) {
      closeOpenDirDialog()
    }
    
    // ESC 键也关闭移动端菜单
    if (showMobileMenu.value) {
      showMobileMenu.value = false
    }
    
    // ESC 键也关闭终端面板（移动端）
    if (showTerminalPanel.value && windowWidth.value <= 768) {
      showTerminalPanel.value = false
    }

    // 最低优先级：退出宠物大厅中已选中的宠物（无选中时不做任何事）
    if (petLobbyRef.value && typeof petLobbyRef.value.closeActivePanel === 'function') {
      petLobbyRef.value.closeActivePanel()
    }

    // 有 pane 处于临时最大化时，Esc 还原回原布局
    if (maximizedPaneId.value) {
      maximizedPaneId.value = null
      nextTick(() => {
        remountMonacoEditor()
        layoutGitDiffEditor()
      })
      return
    }

    // 焦点在 Monaco 编辑器或可编辑输入框（无对话框/菜单需要关闭）时，按 ESC 移除焦点，
    // 让编辑器/输入框「脱离」快捷键控制：之后 Ctrl+A 不再被全选/输入框吃掉，
    // 而是触发命令面板（列出 Agent）。
    // - Monaco 编辑器：置 editorShortcutLocked 兜底（其隐藏 textarea blur 后 isMonacoEditorFocused
    //   可能仍为 true），重新聚焦编辑器时自动恢复（见 bindWorkspaceViewEvents 的 onDidFocusEditorText）。
    // - 普通输入框（textarea/input/contentEditable）：直接 blur，焦点移出后 event.target 即不再是输入框。
    const ae = document.activeElement
    if (isMonacoEditorFocused()) {
      editorShortcutLocked.value = true
      if (ae && typeof ae.blur === 'function') ae.blur()
    } else if (ae && isEditableElement(ae)) {
      if (typeof ae.blur === 'function') ae.blur()
    }
  }

  // 注册表快捷键统一分发：命中 registry 中带 shortcut 的动作则执行
  // 登录界面不响应；Ctrl+Alt 组合在输入框内也生效（不与输入框原生编辑冲突），
  // 仅登录界面与未启用动作被跳过
  if ((event.ctrlKey || event.metaKey) && event.altKey) {
    if (showConnectModal.value) return
    const matched = actionDefs.find(a => a.shortcut && matchShortcut(a.shortcut, event))
    if (matched) {
      const ctx = commandPaletteCtx.value
      const isEnabled = typeof matched.enabled === 'function' ? matched.enabled(ctx) : true
      if (isEnabled) {
        event.preventDefault()
        onCommandRun(matched)
      }
      return
    }
  }
}



// 移动端历史管理变量
let historyStateCount = 0

// 移动端：打开浮层时推送历史状态
const pushOverlayState = () => {
  if (windowWidth.value <= 768) {
    window.history.pushState({ overlay: true }, '', '')
    historyStateCount++
  }
}

// 打开编辑器面板并切到「Agent 列表」视图（原全局 Agent 侧边栏的唯一入口）
const openWorkspaceAgentList = () => {
  if (!showWorkspacePanel.value) {
    showWorkspacePanel.value = true
    if (windowWidth.value <= 768) {
      pushOverlayState()
    }
  }
  setWorkspaceSidebarView('agents')
}

// 在工作区打开插件 pane（pane_views 扩展点，view 形如 plugin-pane:<id>）。
// 确保工作区面板已打开，再交给 ensurePaneForView 定位承载 pane
// （已存在则复用并激活，否则在当前区域承载或分割出新 pane）。
const openPluginPane = (view) => {
  if (!isPluginPaneView(view)) return
  if (!showWorkspacePanel.value) {
    showWorkspacePanel.value = true
    if (windowWidth.value <= 768) {
      pushOverlayState()
    }
  }
  ensurePaneForView(view)
}

// 打开/关闭终端面板（移动端处理history）
const toggleTerminalPanel = () => {
  // 工作区正在显示终端时，语义为「收起」：切回文件视图
  if (workspaceHostsTerminal.value) {
    setWorkspaceMainView('file')
    return
  }
  showWorkspaceHostView('terminal')
}
// 打开/关闭编辑器面板（移动端处理history；不依赖当前 Agent，与 Ctrl+E 行为一致）
const toggleWorkspacePanel = () => {
  if (showWorkspacePanel.value) {
    closeWorkspacePanel()
    return
  }
  showWorkspacePanel.value = true
  if (windowWidth.value <= 768) {
    pushOverlayState()
  }
}

watch(showWorkspacePanel, async (visible) => {
  if (visible) {
    ensureWorkspacePanelInViewport()
    await nextTick()
    ensureMonacoEditor()
    if (activeWorkspaceTabPath.value) {
      activateWorkspaceTab(activeWorkspaceTabPath.value)
    }
    nextTick(() => layoutMonacoEditor())
  } else {
    stopWorkspacePanelInteraction()
  }
})

watch(activeWorkspaceTabPath, async (path) => {
  if (!path) return
  await nextTick()
  ensureMonacoEditor()
  activateWorkspaceTab(path)
})


watch(
  () => auth.value.token,
  (newToken) => {
    try {
      window.postMessage({ type: 'jarvis_token_changed', token: newToken || null }, '*')
    } catch (e) {
      console.warn('[AUTH] broadcast token change failed:', e)
    }
    // 通知插件订阅者 token 变化
    __jarvisEmit('token_changed', { token: newToken || null })
    // token 变化（含登出置空）时同步给本机 daemon
    syncTokenToDaemon(newToken, window.__jarvisAuthBridge.getGateway())
  }
)

// 用户信息变化时通知插件订阅者（登录/刷新/登出统一走这里）
watch(
  () => auth.value.userInfo,
  (newUserInfo) => {
    __jarvisEmit('user_changed', { userInfo: newUserInfo || null })
  }
)

// 当前 Agent 切换时通知插件订阅者（payload 与 __jarvisGetActiveAgentInfo 结构一致）
watch(
  () => currentAgentId.value,
  (newAgentId) => {
    const agent = agentList.value.find(a => a.agent_id === newAgentId) || null
    __jarvisEmit('agent_changed', agent
      ? { agentId: agent.agent_id, agentName: agent.name || agent.agent_id, workingDir: agent.working_dir || '' }
      : null)
  }
)

// 节点列表变化时通知插件订阅者
watch(
  () => availableNodeOptions.value,
  (nodes) => {
    __jarvisEmit('nodes_changed', { nodes: Array.isArray(nodes) ? [...nodes] : [] })
  }
)

onMounted(() => {
  // 阶段0：用户协议检查——首次打开且未同意时，弹出协议并锁死界面（不同意则不能使用软件）
  if (!agreementAccepted()) {
    showAgreement.value = true
    // 锁死欢迎/登录界面，避免在协议弹窗背后出现可操作界面
    showConnectModal.value = false
  }
  // 阶段4：恢复上次的编辑器分割布局（非法数据自动回退默认单 leaf）
  restoreWorkspacePaneLayout()
  // 终端名称：用户从未配置过时，用本机 daemon 上报的计算机名作为默认值
  initTerminalNameFromDaemon()
  // 不再在页面加载时创建终端，改为动态创建

  // 启动心跳机制
  heartbeatTimer = setInterval(sendHeartbeat, HEARTBEAT_INTERVAL)

  // seq 由 getAgentLastSeq() 从历史记录动态获取，无需初始化加载

  // 尝试从 localStorage 加载已保存的 token（免登录功能）
  loadSavedToken()

  // 消费「强制改密后登出」留下的登录提示（sessionStorage，仅本次会话有效）
  try {
    const loginNotice = sessionStorage.getItem('jarvis_login_notice')
    if (loginNotice) {
      sessionStorage.removeItem('jarvis_login_notice')
      if (!hasAuthToken()) {
        connectErrorMessage.value = loginNotice
      }
    }
  } catch (e) {
    // sessionStorage 不可用时忽略
  }

  // 如果 token 加载成功，隐藏登录框并自动连接
  if (hasAuthToken()) {
    showConnectModal.value = false
    isAutoConnecting.value = true
    connect()
    // 页面加载时已有 token（loadSavedToken 回填路径不会触发 watch），补推一次给本机 daemon，
    // 保证 daemon 与页面登录态一致；失败静默，不影响连接主流程。
    syncTokenToDaemon(auth.value.token, window.__jarvisAuthBridge.getGateway())
    // 加载插件声明的前端扩展点（admin_tabs / sidebar_views / tool_panels）
    loadPluginExtensionsForUi()
  }

  updateViewportHeight()
  visualViewportResizeHandler = () => {
    updateViewportHeight()
  }
  window.visualViewport?.addEventListener('resize', visualViewportResizeHandler)

  inputHistory.value = loadInputHistory()
  
  // 已登录时才启动 Agent 列表刷新，避免未获取 token 前向后端发送请求
  if (hasAuthToken()) {
    startAgentListRefresh()
  }

  // 接入端会话轮询（浏览器扩展 / 后台服务）：迷你拓扑常驻显示，需在挂载后即开始拉取，
  // 否则要等用户打开一次拓扑大图才会出现接入端节点。
  if (hasAuthToken()) {
    startTopologyAccessPolling()
  }

  // 本机 daemon 是否在线探测：与登录态无关（daemon 无需鉴权即可应答 /api/status），
  // 用于隐藏大厅的「安装本地后台服务」引导入口。
  startLocalDaemonProbe()
  
  // 添加滚动事件监听，实现滚动到顶部时加载更多历史
  setupHistoryScrollListener(outputList.value)
  
  // 添加全局键盘事件监听（在捕获阶段处理 Ctrl+T 等快捷键）
  document.addEventListener('keydown', handleGlobalKeydown, { capture: true })

  // 空格序列激活期间锁定焦点，防止焦点落入输入框/编辑器/终端
  document.addEventListener('focusin', handleSpaceSeqFocusIn)

  // 点击菜单外任意处关闭 Panel 右键菜单（菜单自身已 stop 冒泡）
  document.addEventListener('pointerdown', closePanelContextMenu)
  
  // 监听窗口resize事件
  handleResize = () => {
    windowWidth.value = window.innerWidth
    updateViewportHeight()
    ensureWorkspacePanelInViewport()
    ensureTerminalPanelInViewport()
    saveWorkspacePanelRect()
    saveTerminalPanelRect()
    // 已分割时每个 Monaco 实例自带 automaticLayout(ResizeObserver)，会自行跟随容器尺寸，
    // 此处不再逐个 layout()（否则 resize → layout → 尺寸变化 → 再 layout 会形成震荡）。
    if (workspacePaneCount.value <= 1) {
      layoutMonacoEditor()
    }

    const activeSession = terminalSessions.value.find(session => session.terminal_id === activeTerminalId.value)
    if (activeSession && activeSession.fitAddon && activeSession.terminal) {
      activeSession.fitAddon.fit()
      sendTerminalResize(activeSession.terminal_id, activeSession.terminal.rows, activeSession.terminal.cols)
    }
  }
  window.addEventListener('resize', handleResize)

  // 移动端：监听返回键（popstate事件）
  handlePopState = () => {
    
    if (historyStateCount > 0) {
      // 有推送的历史状态，只是关闭浮层，不做真正的后退
      historyStateCount--
      
      // 关闭所有打开的浮层
      if (showSettingsModal.value) {
        showSettingsModal.value = false
      } else if (showCreateAgentModal.value) {
        closeCreateAgentModal()
      } else if (showSessionDialog.value) {
        cancelSessionDialog()
      } else if (showDirDialog.value) {
        cancelDirDialog()
      } else if (showTerminalPanel.value && windowWidth.value <= 768) {
        showTerminalPanel.value = false
      } else if (showMobileMenu.value) {
        showMobileMenu.value = false
      } else if (windowWidth.value <= 768 && !hasNoPanel.value) {
        // 移动端：关闭当前可见的 Panel，回到宠物大厅
        closeVisiblePanelsOnMobile()
      }
    }
    // 没有推送的历史状态，允许默认后退行为
  }
  window.addEventListener('popstate', handlePopState)

  // MutationObserver: 监听 outputList DOM 变化，自动渲染 mermaid/dot 图表
  if (outputList.value) {
    let diagramRenderTimer = null
    diagramObserver = new MutationObserver(() => {
      // 防抖：避免流式更新时频繁触发
      if (diagramRenderTimer) clearTimeout(diagramRenderTimer)
      diagramRenderTimer = setTimeout(async () => {
        const hasMermaid = outputList.value?.querySelector('.mermaid-container[data-mermaid-source]')
        const hasDot = outputList.value?.querySelector('.dot-container[data-dot-source]')
        if (hasMermaid) await renderMermaidDiagrams(outputList.value)
        if (hasDot) await renderDotDiagrams(outputList.value)
      }, 50)
    })
    diagramObserver.observe(outputList.value, { childList: true, subtree: true })
  }

  // 弹窗焦点恢复：弹窗出现时记录打开前焦点，弹窗从 DOM 移除（任意关闭方式）时恢复焦点
  overlayObserver = new MutationObserver(() => {
    const overlay = document.querySelector('.modal-overlay, .palette-overlay')
    if (overlay) {
      // 弹窗出现：记录打开前焦点（若焦点不在弹窗内）
      const active = document.activeElement
      if (!overlayReturnFocusEl && active && !overlay.contains(active)) {
        overlayReturnFocusEl = active
      }
    } else if (overlayReturnFocusEl) {
      // 弹窗消失：恢复焦点到打开前元素
      const target = overlayReturnFocusEl
      overlayReturnFocusEl = null
      // 目标元素仍存在且可聚焦时才恢复，避免焦点落到已销毁元素
      if (target && document.body.contains(target) && typeof target.focus === 'function') {
        target.focus()
      }
    }
  })
  overlayObserver.observe(document.body, { childList: true, subtree: true })
})

onUnmounted(() => {

  // 清理新手引导延迟展示定时器
  clearOnboardingTimer()

  // 清理滚动监听
  if (historyScrollState.listenerEl && historyScrollState.handler) {
    historyScrollState.listenerEl.removeEventListener('scroll', historyScrollState.handler)
    historyScrollState.listenerEl = null
    historyScrollState.handler = null
  }
  if (historyScrollState.debounceTimer) {
    clearTimeout(historyScrollState.debounceTimer)
    historyScrollState.debounceTimer = null
  }
  
  // 清理心跳定时器
  if (heartbeatTimer) {
    clearInterval(heartbeatTimer)
    heartbeatTimer = null
  }
  
  stopWorkspacePanelInteraction()
  stopWorkspaceFileHeartbeat()
  // 停止接入端会话轮询
  stopTopologyAccessPolling()
  // 停止本机 daemon 在线探测
  stopLocalDaemonProbe()
  window.visualViewport?.removeEventListener('resize', visualViewportResizeHandler)

  for (const [, view] of editorViews) {
    view.dispose()
  }
  editorViews.clear()
  workspaceViewPanes.clear()
  for (const modelData of editorModels.values()) {
    if (modelData.model && !modelData.model.isDisposed()) {
      modelData.model.dispose()
    }
  }
  editorModels.clear()
  // 释放全部 LSP 连接，避免 WS 泄漏
  disposeAllLspClients()
  lspBindings.clear()

  // 移除全局键盘事件监听
  document.removeEventListener('keydown', handleGlobalKeydown, { capture: true })

  // 移除空格序列焦点锁定监听
  document.removeEventListener('focusin', handleSpaceSeqFocusIn)

  // 移除 Panel 右键菜单的全局关闭监听
  document.removeEventListener('pointerdown', closePanelContextMenu)
  
  // 移除窗口resize监听
  window.removeEventListener('resize', handleResize)

  // 移除返回键监听
  window.removeEventListener('popstate', handlePopState)

  // 断开图表渲染 MutationObserver
  if (diagramObserver) {
    diagramObserver.disconnect()
    diagramObserver = null
  }

  // 断开弹窗焦点恢复 MutationObserver
  if (overlayObserver) {
    overlayObserver.disconnect()
    overlayObserver = null
  }
  overlayReturnFocusEl = null
})


</script>

<style>
/* 全局样式 */
* {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}

/* Agent 等待输入状态的背景高亮 */
.workspace-agent-node.waiting-input {
  background: rgba(210, 153, 34, 0.15);
}

html,
body {
  width: 100vw;
  height: var(--app-height, 100vh);
  min-height: 100vh;
  min-height: 100dvh;
  margin: 0;
  padding: 0;
  overflow: hidden;
  scrollbar-width: none;
  -ms-overflow-style: none;
}

#app {
  width: 100vw;
  height: var(--app-height, 100vh);
  min-height: 100vh;
  min-height: 100dvh;
  margin: 0;
  padding: 0;
}

/* 全局滚动条样式 - 适用于所有可滚动元素 */
*::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}

*::-webkit-scrollbar-track {
  background: var(--color-bg-primary);
  border-radius: 3px;
}

*::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.15);
  border-radius: 3px;
}

*::-webkit-scrollbar-thumb:hover {
  background: rgba(255, 255, 255, 0.25);
}

*::-webkit-scrollbar-thumb:active {
  background: rgba(255, 255, 255, 0.3);
}

*::-webkit-scrollbar-corner {
  background: transparent;
}

/* html 和 body 不显示滚动条（使用应用内部滚动） */
html::-webkit-scrollbar,
body::-webkit-scrollbar {
  display: none;
}

/* 目录选择弹窗从「编排」弹窗内打开时，需盖在编排弹窗（z-index:3000）之上 */
.palette-overlay.dir-dialog-above-orchestrate {
  z-index: 3100;
}

/* PWA 全屏/独立模式：内容延伸到屏幕最顶部，去掉状态栏/挖孔安全边距（实现真正全屏）。
   注意：仅在 PWA 安装模式下生效；浏览器标签页模式仍保留安全边距，避免被浏览器顶栏遮挡。
   此块必须放在全局 <style>（非 scoped）中，否则 html/body/#app 会被加上 data-v 属性而无法命中。 */
@media (display-mode: fullscreen), (display-mode: standalone) {
  /* 移动端 PWA 全屏时 --app-height 取 visualViewport.height（不含系统状态栏），
     导致 .app 高度不足、顶部状态栏/挖孔区域露出 body 深色背景形成黑边。
     这里让 html/body/#app/.app 高度补上 safe-area-inset-top，使页面覆盖到屏幕最顶部。 */
  html, body, #app, .app {
    height: calc(var(--app-height, 100vh) + env(safe-area-inset-top, 0px));
  }
  .app {
    padding-top: 0;
    padding-left: 0;
    padding-right: 0;
  }
}

</style>

<style scoped src="./styles/app-layout.css"></style>
<style scoped src="./styles/app-split-pane.css"></style>
<style scoped src="./styles/app-editor-sidebar.css"></style>
<style scoped src="./styles/app-git-view.css"></style>
<style scoped src="./styles/app-agent-window.css"></style>
<style scoped src="./styles/app-session-panel.css"></style>
<style scoped src="./styles/app-panel-grid.css"></style>
<style scoped src="./styles/app-chat.css"></style>
<style scoped src="./styles/app-terminal-input.css"></style>
<style scoped src="./styles/app-buffer-buttons.css"></style>
<style scoped src="./styles/app-modals.css"></style>
<style scoped src="./styles/app-context-menus.css"></style>
<style scoped src="./styles/app-toast.css"></style>
<style scoped src="./styles/app-responsive.css"></style>
<style scoped src="./styles/app-toggle-switch.css"></style>
<style scoped src="./styles/app-diff-rules.css"></style>
<style scoped src="./styles/app-orchestrate.css"></style>
