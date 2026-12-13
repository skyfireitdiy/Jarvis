<template>
  <!-- 图片预览头部操作按钮：浮动弹窗与停靠 pane 共用。
       docked 为 true 时「停靠」按钮改为「浮动」。
       图标统一为内联 SVG（24×24 viewBox，与其它操作按钮同一套线性风格）。 -->
  <button class="icon-btn" @click="$emit('refresh')" title="重新加载（磁盘文件可能已变更）" v-if="imagePreview?.path && !imagePreview?.loading">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M21 12a9 9 0 1 1-2.64-6.36"></path>
      <path d="M21 3v6h-6"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('zoom-out')" title="缩小" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="11" cy="11" r="7"></circle>
      <path d="M8 11h6"></path>
      <path d="M20 20l-3.5-3.5"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('zoom-in')" title="放大" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="11" cy="11" r="7"></circle>
      <path d="M8 11h6"></path>
      <path d="M11 8v6"></path>
      <path d="M20 20l-3.5-3.5"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('fit')" title="适应窗口" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M4 9V5a1 1 0 0 1 1-1h4"></path>
      <path d="M15 4h4a1 1 0 0 1 1 1v4"></path>
      <path d="M20 15v4a1 1 0 0 1-1 1h-4"></path>
      <path d="M9 20H5a1 1 0 0 1-1-1v-4"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('reset')" title="1:1 原始尺寸" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="2"></rect>
      <path d="M8 15V9h1.5L11 10.5 12.5 9H14v6"></path>
      <path d="M16 9h1.5v6"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('rotate', -90)" title="逆时针旋转 90°" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M3 5v5h5"></path>
      <path d="M3.5 10a8.5 8.5 0 1 1 2.1 8.6"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('rotate', 90)" title="顺时针旋转 90°" v-if="imagePreview?.src">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M21 5v5h-5"></path>
      <path d="M20.5 10a8.5 8.5 0 1 0-2.1 8.6"></path>
    </svg>
  </button>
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
  >
    <!-- 停靠：右侧分栏 + 箭头指向分栏（并排布局）；浮动：层叠窗口 -->
    <svg v-if="docked" xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="4" width="18" height="16" rx="2"></rect>
      <path d="M14 4v16"></path>
      <path d="M7 9h4"></path>
      <path d="M9 7l-2 2 2 2"></path>
    </svg>
    <svg v-else xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="4" width="18" height="16" rx="2"></rect>
      <path d="M10 4v16"></path>
      <path d="M14 10h4"></path>
      <path d="M16 8l2 2-2 2"></path>
    </svg>
  </button>
  <!-- 浮动态下「关闭」实为停靠到面板（不真正关闭预览），停靠态下才是真正关闭 -->
  <button
    class="icon-btn"
    @click="$emit('close')"
    :title="docked ? '关闭预览' : '停靠到面板（不关闭预览）'"
  >
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M18 6L6 18"></path>
      <path d="M6 6l12 12"></path>
    </svg>
  </button>
</template>
<script setup>

defineProps({
  // 预览状态 { title, path, src, loading, error, scale, ... } | null
  imagePreview: { type: Object, default: null },
  docked: { type: Boolean, default: false },
  // 是否显示「停靠」按钮（停靠态下恒显示「浮动」按钮；浮动态可按需隐藏）
  showDock: { type: Boolean, default: true },
})
defineEmits(['refresh', 'zoom-in', 'zoom-out', 'fit', 'reset', 'rotate', 'copy-image', 'export-pdf', 'dock', 'undock', 'close'])
</script>

<style scoped>
/* 预览头部操作按钮收敛尺寸：全局 .icon-btn 为 36×36 灰底，对预览头部偏大，
   这里改为 24×24、透明底、hover 才显底色。scoped 直接命中组件自身按钮，
   避免经由 App.vue 的 scoped 样式表无法穿透子组件的问题。 */
.icon-btn {
  width: 24px;
  height: 24px;
  min-width: 24px;
  min-height: 24px;
  padding: 0;
  border-radius: 6px;
  background: transparent;
  font-size: 14px;
}
.icon-btn:hover:not(:disabled) {
  background: var(--color-bg-hover);
  transform: none;
}
.icon-btn svg {
  width: 14px;
  height: 14px;
}
</style>
