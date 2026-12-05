<template>
  <!-- 图片预览舞台：浮动弹窗与停靠 pane 共用。
       几何计算全部来自 imagePreviewState.js（纯函数，可单测）：
       - 外层 stage 只负责平移（图片中心 = 容器中心 + offset）；
       - 内层 img 只做 rotate + scale（origin 在图片中心）。
       容器（.image-preview-body）是滚轮/拖拽事件的锚点，故 ref 挂在它上面。 -->
  <div
    ref="bodyRef"
    class="image-preview-body"
    :class="{ dragging: !!imagePreview?.dragging }"
    @wheel.prevent="onWheel"
    @mousedown="onMouseDown"
    @dblclick="onDblClick"
  >
    <div v-if="imagePreview && imagePreview.loading" class="diff-loading">加载中...</div>
    <div v-else-if="imagePreview && imagePreview.error" class="diff-error">{{ imagePreview.error }}</div>
    <div v-else-if="imagePreview && imagePreview.src" class="image-preview-stage" :style="stageStyle">
      <img
        class="image-preview-img"
        :src="imagePreview.src"
        :alt="imagePreview.title || '图片预览'"
        :style="imgStyle"
        draggable="false"
        @load="onImgLoad"
      >
    </div>
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
import {
  clampScale,
  computeFitScale,
  rotatedDimensions,
  stageTransform,
  zoomAt,
} from '../../imagePreviewState.js'

const props = defineProps({
  // 预览状态（由 App.vue 持有，组件内只读；交互通过 emit 回传新的视图参数）
  imagePreview: { type: Object, default: null },
})
const emit = defineEmits(['update-view', 'load-size'])

const bodyRef = ref(null)
const ZOOM_STEP = 1.25

// 当前旋转后的固有尺寸
function naturalSize() {
  const s = props.imagePreview
  if (!s) return { width: 0, height: 0 }
  return rotatedDimensions(s.naturalWidth, s.naturalHeight, s.rotation)
}
// 容器可用尺寸
function boxSize() {
  const el = bodyRef.value
  if (!el) return { width: 0, height: 0 }
  return { width: el.clientWidth, height: el.clientHeight }
}
function fitScale() {
  const { width, height } = naturalSize()
  const box = boxSize()
  return computeFitScale(width, height, box.width, box.height)
}

const stageStyle = computed(() => {
  const s = props.imagePreview
  if (!s) return {}
  return { transform: stageTransform(s.offsetX, s.offsetY) }
})
const imgStyle = computed(() => {
  const s = props.imagePreview
  if (!s) return {}
  return {
    transform: `rotate(${s.rotation}deg) scale(${s.scale})`,
    cursor: s.dragging ? 'grabbing' : 'grab',
  }
})

// 滚轮缩放：以鼠标位置为锚点
function onWheel(event) {
  const s = props.imagePreview
  if (!s || !s.src) return
  const el = bodyRef.value
  const rect = el ? el.getBoundingClientRect() : null
  const anchorX = rect ? event.clientX - (rect.left + rect.width / 2) : 0
  const anchorY = rect ? event.clientY - (rect.top + rect.height / 2) : 0
  const factor = event.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP
  const next = zoomAt(s, s.scale * factor, anchorX, anchorY)
  emit('update-view', { ...next, fitMode: false })
}

// 拖拽平移（mousemove/mouseup 挂 window，避免移出容器后丢失）
let drag = null
function onMouseDown(event) {
  const s = props.imagePreview
  if (!s || !s.src || event.button !== 0) return
  event.preventDefault()
  drag = { startX: event.clientX, startY: event.clientY, offsetX: s.offsetX, offsetY: s.offsetY }
  emit('update-view', { scale: s.scale, offsetX: s.offsetX, offsetY: s.offsetY, fitMode: s.fitMode, dragging: true })
  window.addEventListener('mousemove', onMouseMove)
  window.addEventListener('mouseup', onMouseUp)
}
function onMouseMove(event) {
  const s = props.imagePreview
  if (!s || !drag) return
  emit('update-view', {
    scale: s.scale,
    offsetX: drag.offsetX + (event.clientX - drag.startX),
    offsetY: drag.offsetY + (event.clientY - drag.startY),
    fitMode: false,
    dragging: true,
  })
}
function onMouseUp() {
  window.removeEventListener('mousemove', onMouseMove)
  window.removeEventListener('mouseup', onMouseUp)
  drag = null
  const s = props.imagePreview
  if (s) emit('update-view', { scale: s.scale, offsetX: s.offsetX, offsetY: s.offsetY, fitMode: s.fitMode, dragging: false })
}

// 双击在「适应窗口」与「1:1」之间切换
function onDblClick() {
  const s = props.imagePreview
  if (!s || !s.src) return
  if (s.fitMode) {
    emit('update-view', { scale: 1, offsetX: 0, offsetY: 0, fitMode: false })
  } else {
    emit('update-view', { scale: clampScale(fitScale()), offsetX: 0, offsetY: 0, fitMode: true })
  }
}

// 图片加载完成：上报固有尺寸，由 App.vue 记录后按「适应窗口」展示
function onImgLoad(event) {
  const img = event?.target
  emit('load-size', { naturalWidth: img?.naturalWidth || 0, naturalHeight: img?.naturalHeight || 0 })
}

// 供父组件（App.vue）在旋转/适应窗口等操作时读取容器尺寸
defineExpose({ bodyRef, fitScale })
</script>
