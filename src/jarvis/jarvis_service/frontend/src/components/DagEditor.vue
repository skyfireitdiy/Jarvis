<!-- 通用 DAG 编辑器（宿主组件，供插件通过 window.__jarvisDagEditor 使用）。
     纯受控组件：不持有业务状态，节点数据由父级传入，交互通过事件回传：
       - update:nodes  节点变更（新增/删除/改名/依赖变更）
       - update:selected  选中节点变化
     节点结构：{ id, label, sublabel?, dependsOn?: string[] }（也兼容 stage/depends_on） -->
<template>
  <div class="dag-editor">
    <div class="dag-editor-toolbar">
      <button
        class="dag-editor-btn"
        :disabled="!selectedId"
        title="删除选中节点"
        @click="removeSelected"
      >删除选中</button>
      <button
        class="dag-editor-btn"
        title="添加节点"
        @click="addNode"
      >+ 添加节点</button>
      <span class="dag-editor-hint">点击节点选中；拖拽节点到另一节点建立依赖（被拖节点成为目标节点的前置依赖）</span>
    </div>
    <div class="dag-editor-canvas">
      <div
        v-if="!normalizedNodes.length"
        class="dag-editor-empty"
      >
        暂无节点，点击「+ 添加节点」开始
      </div>
      <svg
        v-else
        class="dag-editor-svg"
        :width="layout.width"
        :height="layout.height"
        :viewBox="`0 0 ${layout.width} ${layout.height}`"
        @dragover.prevent
        @drop.prevent="onCanvasDrop"
      >
        <path
          v-for="e in layout.edges"
          :key="'e-' + e.from + '-' + e.to"
          class="dag-editor-edge"
          :d="edgePath(layout.positions[e.from], layout.positions[e.to])"
        />
        <g
          v-for="n in normalizedNodes"
          :key="'n-' + n.id"
          class="dag-editor-node"
          :class="{ 'is-selected': selectedId === n.id, 'is-drag-over': dragOverId === n.id }"
          :transform="`translate(${nodePos(n.id).x}, ${nodePos(n.id).y})`"
          draggable="true"
          @click="$emit('update:selected', n.id)"
          @dragstart="onDragStart(n.id, $event)"
          @dragover.prevent="dragOverId = n.id"
          @dragleave="dragOverId = ''"
          @drop.prevent.stop="onDrop(n.id)"
        >
          <rect
            class="dag-editor-node-bg"
            :width="NODE_W"
            :height="NODE_H"
            rx="8"
          />
          <rect
            class="dag-editor-node-accent"
            x="0"
            y="0"
            width="4"
            :height="NODE_H"
            rx="2"
          />
          <text
            class="dag-editor-node-label"
            x="12"
            y="22"
          >{{ n.label }}</text>
          <text
            v-if="n.sublabel"
            class="dag-editor-node-sublabel"
            x="12"
            y="40"
          >{{ n.sublabel }}</text>
          <g
            class="dag-editor-node-del"
            @click.stop="removeNode(n.id)"
          >
            <circle
              :cx="NODE_W - 12"
              cy="12"
              r="8"
            />
            <text
              :x="NODE_W - 12"
              y="16"
              text-anchor="middle"
            >×</text>
          </g>
        </g>
      </svg>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { layoutDag, edgePath as buildEdgePath, LAYOUT } from './dagLayout.js'

const props = defineProps({
  // 节点列表：{ id, label, sublabel?, dependsOn?: string[] }
  nodes: { type: Array, default: () => [] },
  // 当前选中节点 id
  selected: { type: String, default: '' },
  // 节点尺寸（可选，默认沿用 dagLayout.LAYOUT）
  nodeWidth: { type: Number, default: LAYOUT.NODE_W },
  nodeHeight: { type: Number, default: LAYOUT.NODE_H },
})
const emit = defineEmits(['update:nodes', 'update:selected', 'node-click', 'node-add', 'node-remove', 'edge-add'])

const NODE_W = computed(() => props.nodeWidth)
const NODE_H = computed(() => props.nodeHeight)
const dragFrom = ref('')
const dragOverId = ref('')

// 归一化节点：兼容 id/stage 与 dependsOn/depends_on 两种写法
const normalizedNodes = computed(() =>
  (props.nodes || [])
    .map((n) => {
      if (!n) return null
      const id = String(n.id != null ? n.id : n.stage != null ? n.stage : '').trim()
      if (!id) return null
      const deps = Array.isArray(n.dependsOn)
        ? n.dependsOn
        : Array.isArray(n.depends_on)
          ? n.depends_on
          : []
      return {
        id,
        label: String(n.label != null ? n.label : id),
        sublabel: n.sublabel != null ? String(n.sublabel) : '',
        dependsOn: deps.map(String),
      }
    })
    .filter(Boolean)
)
// dagLayout 只认 stage/dependsOn 字段，这里把归一化节点映射过去
const layout = computed(() =>
  layoutDag(
    normalizedNodes.value.map((n) => ({
      stage: n.id,
      dependsOn: n.dependsOn,
    }))
  )
)
const selectedId = computed(() => String(props.selected || ''))

function nodePos(id) {
  return layout.value.positions[id] || { x: 0, y: 0 }
}
function edgePath(from, to) {
  if (!from || !to) return ''
  return buildEdgePath(from, to)
}

// 依赖是否可达（from 是否直接/间接依赖 target）
function dependsTransitively(from, target) {
  const byId = new Map(normalizedNodes.value.map((n) => [n.id, n]))
  const seen = new Set()
  const stack = [String(from)]
  while (stack.length) {
    const cur = stack.pop()
    if (cur === String(target)) return true
    if (seen.has(cur)) continue
    seen.add(cur)
    const node = byId.get(cur)
    if (!node) continue
    for (const d of node.dependsOn || []) stack.push(String(d))
  }
  return false
}

function emitNodes(next) {
  emit('update:nodes', next)
}

function addNode() {
  const used = new Set(normalizedNodes.value.map((n) => n.id))
  let i = 1
  let id = 'node' + i
  while (used.has(id)) {
    i += 1
    id = 'node' + i
  }
  const next = [
    ...normalizedNodes.value.map((n) => ({ ...n, dependsOn: n.dependsOn.slice() })),
    { id, label: id, sublabel: '', dependsOn: [] },
  ]
  emitNodes(next)
  emit('update:selected', id)
  emit('node-add', { id })
}

function removeNode(id) {
  const target = String(id)
  const next = normalizedNodes.value
    .filter((n) => n.id !== target)
    .map((n) => ({
      ...n,
      dependsOn: n.dependsOn.filter((d) => d !== target),
    }))
  emitNodes(next)
  if (selectedId.value === target) emit('update:selected', '')
  emit('node-remove', { id: target })
}

function removeSelected() {
  if (!selectedId.value) return
  removeNode(selectedId.value)
}

function onDragStart(id, ev) {
  dragFrom.value = String(id)
  if (ev && ev.dataTransfer) {
    ev.dataTransfer.effectAllowed = 'link'
    try {
      ev.dataTransfer.setData('text/plain', String(id))
    } catch (e) {
      // 忽略：部分浏览器在 draggable 元素上限制 setData
    }
  }
}

function onDrop(targetId) {
  const from = dragFrom.value
  dragFrom.value = ''
  dragOverId.value = ''
  if (!from) return
  connect(from, targetId)
}

function onCanvasDrop() {
  dragFrom.value = ''
  dragOverId.value = ''
}

// 建立依赖：to 依赖 from
function connect(fromId, toId) {
  const from = String(fromId || '')
  const to = String(toId || '')
  if (!from || !to || from === to) return
  const target = normalizedNodes.value.find((n) => n.id === to)
  if (!target) return
  if (target.dependsOn.includes(from)) return
  // 防环：若 from 已（传递）依赖 to，则不能再让 to 依赖 from
  if (dependsTransitively(from, to)) {
    emit('edge-add', { from, to, ok: false, reason: 'cycle' })
    return
  }
  const next = normalizedNodes.value.map((n) =>
    n.id === to ? { ...n, dependsOn: [...n.dependsOn, from] } : { ...n, dependsOn: n.dependsOn.slice() }
  )
  emitNodes(next)
  emit('edge-add', { from, to, ok: true })
}
</script>

<style scoped>
.dag-editor {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.dag-editor-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.dag-editor-btn {
  padding: 3px 8px;
  border: 1px solid var(--color-border, rgba(32, 200, 255, 0.25));
  border-radius: 4px;
  background: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  color: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
  cursor: pointer;
}
.dag-editor-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.dag-editor-hint {
  font-size: 11px;
  color: var(--color-text-secondary, #8ba3b8);
}
.dag-editor-canvas {
  width: 100%;
  overflow: auto;
  border: 1px solid var(--color-border-subtle, rgba(32, 200, 255, 0.15));
  border-radius: 6px;
  background: var(--color-bg-secondary, rgba(11, 20, 36, 0.78));
  padding: 4px;
}
.dag-editor-empty {
  padding: 16px;
  text-align: center;
  font-size: 12px;
  color: var(--color-text-secondary, #8ba3b8);
}
.dag-editor-svg {
  display: block;
}
.dag-editor-edge {
  fill: none;
  stroke: rgba(120, 150, 190, 0.7);
  stroke-width: 1.5;
}
.dag-editor-node {
  cursor: pointer;
}
.dag-editor-node-bg {
  fill: var(--color-bg-tertiary, rgba(18, 30, 50, 0.65));
  stroke: rgba(120, 150, 190, 0.4);
  stroke-width: 1;
}
.dag-editor-node.is-selected .dag-editor-node-bg {
  stroke: var(--color-accent, #20c8ff);
  stroke-width: 2;
}
.dag-editor-node.is-drag-over .dag-editor-node-bg {
  stroke: #37d67a;
  stroke-width: 2;
}
.dag-editor-node-accent {
  fill: var(--color-accent, #20c8ff);
}
.dag-editor-node-label {
  fill: var(--color-text-primary, #d6e4f0);
  font-size: 12px;
  font-weight: 600;
}
.dag-editor-node-sublabel {
  fill: var(--color-text-secondary, #8ba3b8);
  font-size: 11px;
}
.dag-editor-node-del circle {
  fill: rgba(255, 93, 108, 0.2);
}
.dag-editor-node-del text {
  fill: #ff5d6c;
  font-size: 12px;
  cursor: pointer;
}
</style>
