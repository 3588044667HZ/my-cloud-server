<template>
  <el-dialog
    :model-value="modelValue"
    :title="file ? file.name : '预览'"
    width="88%"
    top="5vh"
    append-to-body
    class="preview-dialog"
    @update:model-value="onVisible"
    @closed="reset"
  >
    <div v-if="file" class="preview-head">
      <el-tag size="small" :type="kindTagType">{{ kindLabel }}</el-tag>
      <span class="preview-meta">{{ fmtSize(file.size) }} · 更新于 {{ fmtTime(file.updatedAt) }}</span>
    </div>

    <div v-loading="loading" element-loading-text="正在加载预览..." class="preview-body">
      <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" class="preview-error">
        <div class="preview-error-actions">
          <el-button size="small" @click="load">重试</el-button>
        </div>
      </el-alert>

      <iframe
        v-else-if="kind === 'pdf' && pdfUrl"
        :src="pdfUrl"
        class="pdf-frame"
        title="PDF 预览"
      ></iframe>

      <pre v-else-if="kind === 'text' && !loading" class="text-view">{{ textContent }}</pre>

      <div v-else-if="kind === 'markdown' && !loading" class="md-view" v-html="mdHtml"></div>

      <el-empty
        v-else-if="!loading && kind !== 'pdf'"
        description="该文件类型不支持在线预览，请下载后查看"
      />
    </div>
  </el-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../shared/client'
import { fmtBytes } from '../shared/util'
import { previewKindOf, fmtTime, errorText } from './fileMeta'
import { renderMarkdown } from './markdown'
import { decodeBytes } from './decode'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  file: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const fmtSize = fmtBytes
const loading = ref(false)
const error = ref('')
const pdfUrl = ref('')
const textContent = ref('')
const mdHtml = ref('')

const kind = computed(() => previewKindOf(props.file))
const kindLabel = computed(() => {
  if (kind.value === 'pdf') return 'PDF'
  if (kind.value === 'text') return '纯文本'
  if (kind.value === 'markdown') return 'Markdown'
  return '仅下载'
})
const kindTagType = computed(() => {
  if (kind.value === 'pdf') return 'danger'
  if (kind.value === 'markdown') return 'success'
  if (kind.value === 'text') return 'info'
  return 'info'
})

let reqSeq = 0
let activeUrl = ''

function revoke() {
  if (activeUrl) {
    URL.revokeObjectURL(activeUrl)
    activeUrl = ''
  }
  pdfUrl.value = ''
}

function reset() {
  reqSeq++
  loading.value = false
  error.value = ''
  textContent.value = ''
  mdHtml.value = ''
  revoke()
}

function onVisible(v) {
  emit('update:modelValue', v)
}

async function load() {
  const f = props.file
  if (!f) return
  const k = previewKindOf(f)
  const myReq = ++reqSeq
  error.value = ''
  textContent.value = ''
  mdHtml.value = ''
  revoke()

  if (k !== 'pdf' && k !== 'text' && k !== 'markdown') {
    loading.value = false
    error.value = '该文件类型仅支持下载，不支持在线预览'
    return
  }

  loading.value = true
  try {
    const res = await api.fetchBinary(`/api/library/files/${encodeURIComponent(f.id)}/content`)
    if (myReq !== reqSeq) return
    if (!res.ok) {
      let msg = `加载预览失败（${res.status}）`
      try {
        const j = await res.json()
        if (j && j.msg) msg = j.msg
      } catch {
        // 非 JSON 错误体
      }
      throw new Error(msg)
    }
    if (k === 'pdf') {
      const blob = await res.blob()
      if (myReq !== reqSeq) return
      activeUrl = URL.createObjectURL(new Blob([blob], { type: 'application/pdf' }))
      pdfUrl.value = activeUrl
    } else {
      const buf = await res.arrayBuffer()
      if (myReq !== reqSeq) return
      const text = decodeBytes(buf)
      if (k === 'text') {
        textContent.value = text
      } else {
        const html = renderMarkdown(text)
        mdHtml.value = html || '<p class="md-empty">（空文档）</p>'
      }
    }
  } catch (e) {
    if (myReq !== reqSeq) return
    error.value = errorText(e, '加载预览失败')
  } finally {
    if (myReq === reqSeq) loading.value = false
  }
}

watch(
  () => [props.modelValue, props.file ? props.file.id : null],
  ([visible]) => {
    if (visible && props.file) load()
    else reset()
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  reqSeq++
  revoke()
})
</script>

<style scoped>
.preview-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.preview-meta { font-size: 13px; color: #909399; }
.preview-body { min-height: 240px; max-height: 76vh; overflow: auto; border-radius: 6px; background: #f7f9fc; }
.pdf-frame { width: 100%; height: 76vh; border: 0; display: block; background: #fff; }
.text-view {
  margin: 0;
  padding: 16px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Microsoft YaHei', monospace;
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
  color: #1f2d3d;
}
.md-view { padding: 18px 22px; background: #fff; line-height: 1.75; font-size: 14px; color: #1f2d3d; word-break: break-word; }
.md-view :deep(h1) { font-size: 24px; margin: 0.6em 0 0.4em; padding-bottom: 6px; border-bottom: 1px solid #ebeef5; }
.md-view :deep(h2) { font-size: 20px; margin: 0.8em 0 0.4em; }
.md-view :deep(h3) { font-size: 17px; margin: 0.8em 0 0.4em; }
.md-view :deep(h4), .md-view :deep(h5), .md-view :deep(h6) { font-size: 15px; margin: 0.8em 0 0.4em; }
.md-view :deep(p) { margin: 0.5em 0; }
.md-view :deep(a) { color: #409eff; text-decoration: underline; }
.md-view :deep(code) { background: #f0f2f5; padding: 1px 5px; border-radius: 3px; font-family: ui-monospace, Consolas, monospace; font-size: 13px; }
.md-view :deep(pre) { background: #f5f7fa; padding: 12px 14px; border-radius: 6px; overflow-x: auto; }
.md-view :deep(pre code) { background: transparent; padding: 0; }
.md-view :deep(blockquote) { margin: 0.6em 0; padding: 4px 14px; border-left: 3px solid #dcdfe6; color: #606266; background: #fafafa; }
.md-view :deep(blockquote p) { margin: 0.3em 0; }
.md-view :deep(ul), .md-view :deep(ol) { padding-left: 1.6em; margin: 0.5em 0; }
.md-view :deep(li) { margin: 0.2em 0; }
.md-view :deep(hr) { border: 0; border-top: 1px solid #ebeef5; margin: 1em 0; }
.preview-error { margin: 12px; }
.preview-error-actions { margin-top: 8px; }
@media (max-width: 768px) {
  .pdf-frame { height: 68vh; }
  .preview-body { max-height: 70vh; }
  .md-view { padding: 12px 14px; }
}
</style>
