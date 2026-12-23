<template>
  <!-- PDF 预览头部操作按钮：浮动弹窗与停靠 pane 共用（与 MdPreviewActions /
       ImagePreviewActions 同一套约定：内联 SVG 图标、docked 决定「停靠/浮动」、
       浮动态下「关闭」实为停靠到面板）。
       PDF 的缩放/旋转/翻页交给浏览器内置阅读器自身的工具栏，故这里只有
       刷新 / 导出 PDF / 停靠(浮动) / 关闭 四个按钮。 -->
  <button class="icon-btn" @click="$emit('refresh')" title="重新加载（磁盘文件可能已变更）" v-if="pdfPreview?.path && !pdfPreview?.loading">
    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M21 12a9 9 0 1 1-2.64-6.36"></path>
      <path d="M21 3v6h-6"></path>
    </svg>
  </button>
  <button class="icon-btn" @click="$emit('export-pdf')" title="导出 PDF（浏览器打印）" v-if="pdfPreview?.src && !pdfPreview?.loading">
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
  // 预览状态 { title, path, mime, size, nodeId, src, loading, error } | null
  pdfPreview: { type: Object, default: null },
  docked: { type: Boolean, default: false },
  // 是否显示「停靠」按钮（停靠态下恒显示「浮动」按钮；浮动态可按需隐藏）
  showDock: { type: Boolean, default: true },
})
defineEmits(['refresh', 'export-pdf', 'dock', 'undock', 'close'])
</script>
<style scoped>
/* 与 MdPreviewActions / ImagePreviewActions 一致：预览头部按钮收敛为 24×24、透明底、
   hover 才显底色（全局 .icon-btn 为 36×36 灰底，对预览头部偏大）。 */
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
