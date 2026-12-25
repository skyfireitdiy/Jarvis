<template>
  <!-- PDF 预览舞台：浮动弹窗与停靠 pane 共用。
       PDF 是二进制，不适合塞进 function-call 的 JSON 响应：插件回调只返回元信息
       （kind: 'pdf', path, title, mime, size），字节由宿主经节点接口
       POST /api/node/{node_id}/file-content-base64 读取后组装成 data URL，
       再交给浏览器内置 PDF 阅读器（<iframe src="data:application/pdf;base64,...">）渲染。
       故这里不做缩放/旋转等几何变换（交给阅读器自身的工具栏），只负责加载态与错误态。 -->
  <div class="pdf-preview-body">
    <div v-if="pdfPreview && pdfPreview.loading" class="diff-loading">加载中...</div>
    <div v-else-if="pdfPreview && pdfPreview.error" class="diff-error">{{ pdfPreview.error }}</div>
    <iframe
      v-else-if="pdfPreview && pdfPreview.src"
      class="pdf-preview-frame"
      :src="pdfPreview.src"
      :title="pdfPreview.title || 'PDF 预览'"
    ></iframe>
    <div v-else class="diff-empty">暂无内容</div>
  </div>
</template>
<script setup>
defineProps({
  // 预览状态（由 App.vue 持有，组件内只读）：
  // { title, path, mime, size, nodeId, src, loading, error } | null
  pdfPreview: { type: Object, default: null },
})
</script>
<style scoped>
/* 本组件的布局样式必须写在组件内（scoped）：宿主 App.vue 的 scoped 样式
   只能命中子组件根元素（.pdf-preview-body），命中不了内部的 iframe——
   写在宿主侧的 .pdf-preview-frame 规则从不生效，iframe 会塌陷到浏览器
   默认尺寸（300x150），表现为预览区「中间矮矮一横条」。
   iframe 用绝对定位填满容器：高度只由容器决定，与 flex 分配解耦
   （flex 链任何一环失效也不会塌陷）。 */
.pdf-preview-body {
  /* flex 居中仅作用于加载/错误/空态文案；iframe 绝对定位脱离文档流，不受影响 */
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
  min-height: 0;
  overflow: hidden;
  background: var(--color-bg-tertiary);
}
.pdf-preview-frame {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  border: 0;
  background: var(--color-bg-tertiary);
}
</style>
