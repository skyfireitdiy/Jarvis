<template>
  <!-- Markdown 预览头部操作按钮：浮动弹窗与停靠 pane 共用，避免两处重复维护。
       docked 为 true 时隐藏「停靠」按钮（已停靠），改为显示「浮动」按钮。
       图标统一为内联 SVG（24×24 viewBox，与其它操作按钮同一套线性风格）。 -->
  <button class="icon-btn" @click="$emit('refresh')" title="重新加载（磁盘文件可能已变更）" v-if="mdPreview?.path && !mdPreview?.loading">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M21 12a9 9 0 1 1-2.64-6.36"></path>
      <path d="M21 3v6h-6"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('copy-text')" title="复制文字" v-if="mdPreview.html">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('export-image', $event)" title="复制为图片" v-if="mdPreview.html">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect>
      <circle cx="8.5" cy="8.5" r="1.5"></circle>
      <path d="M21 15l-5-5L5 21"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('export-pdf')" title="导出 PDF（浏览器打印）" v-if="mdPreview.html && !mdPreview.loading">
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
  // 预览状态 { title, path, html, loading, error } | null
  mdPreview: { type: Object, default: null },
  // 是否已停靠到工作区 pane
  docked: { type: Boolean, default: false },
  // 是否显示「停靠」按钮（停靠态下恒显示「浮动」按钮；浮动态可按需隐藏）
  showDock: { type: Boolean, default: true },
})
defineEmits(['refresh', 'copy-text', 'export-image', 'export-pdf', 'dock', 'undock', 'close'])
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
