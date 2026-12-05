<template>
  <!-- 图片预览头部操作按钮：浮动弹窗与停靠 pane 共用。
       docked 为 true 时「停靠」按钮改为「浮动」。 -->
  <button class="icon-btn" @click="$emit('zoom-out')" title="缩小" v-if="imagePreview?.src">−</button>
  <button class="icon-btn" @click="$emit('zoom-in')" title="放大" v-if="imagePreview?.src">＋</button>
  <button class="icon-btn" @click="$emit('fit')" title="适应窗口" v-if="imagePreview?.src">⤢</button>
  <button class="icon-btn" @click="$emit('reset')" title="1:1 原始尺寸" v-if="imagePreview?.src">1:1</button>
  <button class="icon-btn" @click="$emit('rotate', -90)" title="逆时针旋转 90°" v-if="imagePreview?.src">⟲</button>
  <button class="icon-btn" @click="$emit('rotate', 90)" title="顺时针旋转 90°" v-if="imagePreview?.src">⟳</button>
  <button class="icon-btn" @click="$emit('copy-image')" title="复制图片" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect>
      <circle cx="8.5" cy="8.5" r="1.5"></circle>
      <path d="M21 15l-5-5L5 21"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('export-pdf')" title="导出 PDF（浏览器打印）" v-if="imagePreview?.src && !imagePreview?.loading">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M6 9V2h12v7"></path>
      <path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"></path>
      <rect x="6" y="14" width="12" height="8"></rect>
    </svg>
  </button>
  <button
    v-if="docked || showDock"
    class="icon-btn"
    @click="$emit(docked ? 'undock' : 'dock')"
    :title="docked ? '浮动显示预览' : '停靠到面板（与 Agent 面板并排）'"
  >{{ docked ? '⧈' : '⧉' }}</button>
  <button class="icon-btn" @click="$emit('close')" title="关闭">✕</button>
</template>
<script setup>

defineProps({
  // 预览状态 { title, path, src, loading, error, scale, ... } | null
  imagePreview: { type: Object, default: null },
  docked: { type: Boolean, default: false },
  // 是否显示「停靠」按钮（停靠态下恒显示「浮动」按钮；浮动态可按需隐藏）
  showDock: { type: Boolean, default: true },
})
defineEmits(['zoom-in', 'zoom-out', 'fit', 'reset', 'rotate', 'copy-image', 'export-pdf', 'dock', 'undock', 'close'])
</script>
