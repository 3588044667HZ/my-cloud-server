<template>
  <el-dialog
    :model-value="modelValue"
    :title="title"
    width="440px"
    append-to-body
    @update:model-value="onVisible"
    @open="onOpen"
  >
    <div v-loading="loading" class="move-body">
      <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError">
        <div class="move-error-actions">
          <el-button size="small" @click="loadFolders">重试</el-button>
        </div>
      </el-alert>
      <template v-else>
        <p class="hint">选择目标文件夹：</p>
        <el-select
          v-model="targetValue"
          filterable
          placeholder="请选择目标文件夹"
          class="target-select"
          :loading="loading"
        >
          <el-option label="根目录（/）" :value="ROOT" />
          <el-option v-for="opt in options" :key="opt.id" :label="opt.label" :value="opt.id" />
        </el-select>
        <p v-if="isFolderTarget" class="hint subtle">不可移动到自身或其子文件夹中。</p>
      </template>
    </div>
    <template #footer>
      <el-button @click="close">取消</el-button>
      <el-button
        type="primary"
        :loading="submitting"
        :disabled="loading || !!loadError || !targetValue"
        @click="submit"
      >确定移动</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../shared/client'

const ROOT = '__root__'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // { type: 'folder' | 'file', item: Folder | File }
  target: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'moved'])

const folders = ref([])
const loading = ref(false)
const loadError = ref('')
const targetValue = ref(ROOT)
const submitting = ref(false)

const isFolderTarget = computed(() => props.target?.type === 'folder')
const title = computed(() => {
  const t = props.target
  if (!t) return '移动到'
  return `${t.type === 'folder' ? '移动文件夹' : '移动文件'}：${t.item?.name || ''}`
})

const options = computed(() => {
  const list = folders.value
  const map = new Map()
  for (const f of list) map.set(f.id, f)
  const movingFolderId = isFolderTarget.value ? props.target?.item?.id : null
  const out = []
  for (const f of list) {
    const names = []
    const chainIds = []
    const seen = new Set()
    let cur = f
    while (cur && !seen.has(cur.id)) {
      seen.add(cur.id)
      names.unshift(cur.name)
      chainIds.push(cur.id)
      cur = cur.parentId ? map.get(cur.parentId) : null
    }
    if (movingFolderId && chainIds.includes(movingFolderId)) continue
    out.push({ id: f.id, label: names.join(' / ') })
  }
  out.sort((a, b) => a.label.localeCompare(b.label, 'zh-CN'))
  return out
})

function onVisible(v) {
  emit('update:modelValue', v)
}
function close() {
  emit('update:modelValue', false)
}

async function loadFolders() {
  loading.value = true
  loadError.value = ''
  try {
    const r = await api.get('/api/library/folders')
    if (r.code === 0) {
      const d = r.data
      const list = Array.isArray(d) ? d : Array.isArray(d?.folders) ? d.folders : []
      folders.value = list.filter((f) => f && f.id)
      if (targetValue.value !== ROOT && !folders.value.some((f) => f.id === targetValue.value)) {
        targetValue.value = ROOT
      }
    } else {
      folders.value = []
      loadError.value = r.msg || '加载文件夹列表失败'
    }
  } catch (e) {
    folders.value = []
    loadError.value = e?.message === 'unauthorized' ? '登录已失效，请重新配对' : '网络异常，加载文件夹列表失败'
  } finally {
    loading.value = false
  }
}

function onOpen() {
  const t = props.target
  const current = t?.type === 'file' ? t.item?.folderId : t?.item?.parentId
  targetValue.value = current || ROOT
  loadFolders()
}

async function submit() {
  const t = props.target
  if (!t) {
    close()
    return
  }
  const dest = targetValue.value === ROOT ? null : targetValue.value
  submitting.value = true
  try {
    const r = t.type === 'folder'
      ? await api.put(`/api/library/folders/${encodeURIComponent(t.item.id)}`, { parentId: dest })
      : await api.put(`/api/library/files/${encodeURIComponent(t.item.id)}`, { folderId: dest })
    if (r.code === 0) {
      ElMessage.success('已移动')
      emit('moved', r.data)
      close()
    } else {
      ElMessage.error(r.msg || '移动失败')
    }
  } catch (e) {
    ElMessage.error(e?.message === 'unauthorized' ? '登录已失效，请重新配对' : (e?.message || '移动失败'))
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.move-body { min-height: 90px; }
.hint { margin: 0 0 8px; font-size: 13px; color: #606266; }
.hint.subtle { margin: 8px 0 0; color: #909399; font-size: 12px; }
.target-select { width: 100%; }
.move-error-actions { margin-top: 8px; }
</style>
