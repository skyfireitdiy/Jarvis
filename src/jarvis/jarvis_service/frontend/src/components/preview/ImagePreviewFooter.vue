<template>
  <!-- 图片预览底部信息条：文件名 / 尺寸 / 缩放比例 / 旋转角。 -->
  <div class="image-preview-footer" v-if="imagePreview">
    <span class="image-preview-footer-name" :title="imagePreview.path">{{ imagePreview.title || imagePreview.path || '图片' }}</span>
    <span v-if="imagePreview.naturalWidth && imagePreview.naturalHeight" class="image-preview-footer-meta">
      {{ imagePreview.naturalWidth }}×{{ imagePreview.naturalHeight }}
    </span>
    <span v-if="imagePreview.size" class="image-preview-footer-meta">{{ formatFileSize(imagePreview.size) }}</span>
    <span class="image-preview-footer-meta">{{ Math.round((imagePreview.scale || 1) * 100) }}%</span>
    <span v-if="imagePreview.rotation" class="image-preview-footer-meta">{{ imagePreview.rotation }}°</span>
  </div>
</template>
<script setup>
import { formatFileSize } from '../../imagePreviewState.js'

defineProps({
  imagePreview: { type: Object, default: null },
})
</script>
