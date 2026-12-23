<template>
  <!-- 图片预览底部信息条：文件名 / 尺寸 / 缩放比例 / 旋转角。
       亦被 PDF 预览复用（PDF 状态无 scale/rotation/naturalWidth 字段）：
       故缩放比例与旋转角仅在字段存在时渲染，避免 PDF 下显示无意义的「100%」。 -->
  <div class="image-preview-footer" v-if="imagePreview">
    <span class="image-preview-footer-name" :title="imagePreview.path">{{ imagePreview.title || imagePreview.path || '图片' }}</span>
    <span v-if="imagePreview.naturalWidth && imagePreview.naturalHeight" class="image-preview-footer-meta">
      {{ imagePreview.naturalWidth }}×{{ imagePreview.naturalHeight }}
    </span>
    <span v-if="imagePreview.size" class="image-preview-footer-meta">{{ formatFileSize(imagePreview.size) }}</span>
    <span v-if="imagePreview.scale" class="image-preview-footer-meta">{{ Math.round(imagePreview.scale * 100) }}%</span>
    <span v-if="imagePreview.rotation" class="image-preview-footer-meta">{{ imagePreview.rotation }}°</span>
  </div>
</template>
<script setup>
import { formatFileSize } from '../../imagePreviewState.js'

defineProps({
  imagePreview: { type: Object, default: null },
})
</script>
