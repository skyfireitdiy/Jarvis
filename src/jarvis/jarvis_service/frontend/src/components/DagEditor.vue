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
      <span class="dag-editor-hint">点击节点选中；把节点拖到另一节点上表示「该节点依赖目标节点」</span>
    </div>
    <div class="dag-editor-canvas">
      <div
        v-if="!normalizedNodes.length"
        class="dag-editor-empty"
      >
        暂无节点，点击「+ 添加节点」开始
      </div>
      <!-- SVG 元素不支持 HTML5 drag-and-drop（Chromium 中 <g draggable> 不触发 drag 事件），
           故拖拽连线改用 pointer 事件实现：按下节点开始，移动时画临时连线，松开在目标节点上建立依赖。 -->
      <svg
        v-else
        ref="svgRef"
        class="dag-editor-svg"
        :class="{ 'is-connecting': !!dragFrom }"
        :width="layout.width"
        :height="layout.height"
        :viewBox="`0 0 ${layout.width} ${layout.height}`"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerCancel"
      >
        <path
          v-for="e in layout.edges"
          :key="'e-' + e.from + '-' + e.to"
          class="dag-editor-edge"
          :d="edgePath(layout.positions[e.from], layout.positions[e.to])"
        />
        <path
          v-if="dragFrom && pointer"
          class="dag-editor-edge dag-editor-edge-temp"
          :d="tempEdgePath"
        />
        <g
          v-for="n in normalizedNodes"
          :key="'n-' + n.id"
          class="dag-editor-node"
          :class="{ 'is-selected': selectedId === n.id, 'is-drag-over': dragOverId === n.id }"
          :data-node-id="n.id"
          :transform="`translate(${nodePos(n.id).x}, ${nodePos(n.id).y})`"
          @pointerdown="onNodePointerDown(n.id, $event)"
          @click="$emit('update:selected', n.id)"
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
// 拖拽中的指针位置（SVG 坐标系）与起点（源节点中心）
const pointer = ref(null)
const svgRef = ref(null)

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

// 把指针事件坐标转换为 SVG 用户坐标（viewBox 与像素尺寸一致时近似等比例缩放）
function pointerToSvg(ev) {
  const cur = ev && ev.currentTarget
  const svg = cur && cur.ownerSVGElement
    ? cur.ownerSVGElement
    : cur && cur.tagName === 'svg'
      ? cur
      : svgRef.value
  if (!svg) return null
  const rect = svg.getBoundingClientRect()
  const vb = svg.viewBox && svg.viewBox.baseVal
  const vw = (vb && vb.width) || layout.value.width || 1
  const vh = (vb && vb.height) || layout.value.height || 1
  const sx = rect.width ? vw / rect.width : 1
  const sy = rect.height ? vh / rect.height : 1
  return { x: (ev.clientX - rect.left) * sx, y: (ev.clientY - rect.top) * sy }
}

function onNodePointerDown(id, ev) {
  // 只响应主键（左键 / 触摸）
  if (ev && typeof ev.button === 'number' && ev.button !== 0) return
  // 阻止浏览器默认的文本选择/拖拽，否则拖拽中会触发 pointercancel 中断
  if (ev && ev.preventDefault) ev.preventDefault()
  dragFrom.value = String(id)
  dragOverId.value = ''
  const p = pointerToSvg(ev)
  pointer.value = p || nodeCenter(id)
  // 不用 setPointerCapture：捕获到 svg 后，拖拽中节点会被重渲染（Vue 替换 DOM），
  // Chromium 会因此触发 pointercancel 中断拖拽。改为在 window 上监听 pointermove/pointerup，
  // 指针移出画布也能持续更新临时连线与目标高亮。
  bindWindowPointerListeners()
  if (typeof window !== 'undefined') {
    window.addEventListener('pointermove', onPointerMove)
  }
}

function nodeCenter(id) {
  const pos = nodePos(id)
  return { x: pos.x + NODE_W.value / 2, y: pos.y + NODE_H.value / 2 }
}

// 命中测试：指针位置落在哪个节点上（按布局矩形判断，不依赖 SVG 事件冒泡）
function nodeAtPoint(pt) {
  if (!pt) return ''
  for (const n of normalizedNodes.value) {
    const pos = nodePos(n.id)
    if (
      pt.x >= pos.x &&
      pt.x <= pos.x + NODE_W.value &&
      pt.y >= pos.y &&
      pt.y <= pos.y + NODE_H.value
    ) {
      return n.id
    }
  }
  return ''
}

function onPointerMove(ev) {
  if (!dragFrom.value) return
  const p = pointerToSvg(ev)
  if (!p) return
  pointer.value = p
  const hit = nodeAtPoint(p)
  dragOverId.value = hit && hit !== dragFrom.value ? hit : ''
}

function onPointerUp(ev) {
  // 注意：pointer capture 在 svg 上时，事件 target 为 svg，currentTarget 也是 svg；
  // window 兜底监听触发时 currentTarget 为 window，pointerToSvg 会回退到 svgRef。
  const from = dragFrom.value
  if (!from) return
  const p = pointerToSvg(ev) || pointer.value
  const hit = nodeAtPoint(p)
  dragFrom.value = ''
  dragOverId.value = ''
  pointer.value = null
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onPointerMove)
  }
  if (hit && hit !== from) connect(from, hit)
}

function onPointerCancel() {
  dragFrom.value = ''
  dragOverId.value = ''
  pointer.value = null
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', onPointerMove)
  }
}

// 兜底：指针捕获在 svg 上时，若在画布外/窗口外松开，svg 收不到 pointerup，
// 监听 window 的 pointerup/pointercancel 保证拖拽状态一定被清理（只绑一次）。
let windowBound = false
function bindWindowPointerListeners() {
  if (windowBound || typeof window === 'undefined') return
  windowBound = true
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('pointercancel', onPointerCancel)
}

// 拖拽中的临时连线：从源节点右侧中心到指针位置
const tempEdgePath = computed(() => {
  if (!dragFrom.value || !pointer.value) return ''
  const pos = nodePos(dragFrom.value)
  const from = { x: pos.x + NODE_W.value, y: pos.y + NODE_H.value / 2 }
  return buildEdgePath(from, pointer.value)
})

// 建立依赖：把节点 fromId 拖到节点 toId 上，表示 fromId 依赖 toId（fromId 成为 toId 的下游）
function connect(fromId, toId) {
  const from = String(fromId || '')
  const to = String(toId || '')
  if (!from || !to || from === to) return
  const source = normalizedNodes.value.find((n) => n.id === from)
  if (!source) return
  if (source.dependsOn.includes(to)) return
  // 防环：若 to 已（传递）依赖 from，则不能再让 from 依赖 to
  if (dependsTransitively(to, from)) {
    emit('edge-add', { from, to, ok: false, reason: 'cycle' })
    return
  }
  const next = normalizedNodes.value.map((n) =>
    n.id === from ? { ...n, dependsOn: [...n.dependsOn, to] } : { ...n, dependsOn: n.dependsOn.slice() }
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
  touch-action: none;
}
.dag-editor-svg.is-connecting {
  cursor: crosshair;
}
.dag-editor-edge-temp {
  stroke: var(--color-accent, #20c8ff);
  stroke-dasharray: 4 3;
  pointer-events: none;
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
