<template>
  <!-- Markdown 预览正文：浮动弹窗与停靠 pane 共用同一份渲染结构。
       图表（mermaid/dot）由 App.openMarkdownPreview 在 nextTick 里按 .md-preview-content 查询渲染，
       因此该类名必须保留；停靠态下同页面可能有多个 .md-preview-content（浮动 + 停靠互斥，实际只有一个）。 -->
  <div v-if="mdPreview && mdPreview.loading" class="diff-loading">加载中...</div>
  <div v-else-if="mdPreview && mdPreview.error" class="diff-error">{{ mdPreview.error }}</div>
  <div v-else-if="mdPreview && mdPreview.html" class="md-preview-content" v-html="mdPreview.html"></div>
  <div v-else class="diff-empty">暂无内容</div>
</template>
<script setup>

defineProps({
  // 预览状态 { title, path, content, html, loading, error } | null
  mdPreview: { type: Object, default: null },
})
</script>
