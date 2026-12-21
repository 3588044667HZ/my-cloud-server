<template>
  <el-table
    :data="files"
    v-loading="loading"
    class="file-table"
    :empty-text="emptyText"
    @row-click="onRow"
  >
    <el-table-column label="名称" min-width="240">
      <template #default="{ row }">
        <div class="file-cell">
          <el-icon class="ic-file"><Document /></el-icon>
          <div class="file-main">
            <div class="file-name-line">
              <span class="name link" :title="row.name" @click.stop="onOpen(row)">{{ row.name }}</span>
              <el-tag v-if="kindOf(row) === 'download'" size="small" type="info" effect="plain">仅下载</el-tag>
              <el-tag v-else-if="kindOf(row) === 'pdf'" size="small" type="danger" effect="plain">PDF</el-tag>
              <el-tag v-else-if="kindOf(row) === 'markdown'" size="small" type="success" effect="plain">MD</el-tag>
              <el-tag v-else-if="kindOf(row) === 'text'" size="small" type="primary" effect="plain">TXT</el-tag>
            </div>
            <div v-if="mode === 'search' && row.excerpt" class="excerpt">{{ row.excerpt }}</div>
            <div v-else-if="kindOf(row) === 'download'" class="sub-hint">Office 文档暂无在线预览，点击名称可直接下载</div>
          </div>
        </div>
      </template>
    </el-table-column>

    <el-table-column v-if="mode === 'search'" label="所在位置" min-width="140">
      <template #default="{ row }">
        <span class="path-text">{{ row.folderPath || '/' }}</span>
      </template>
    </el-table-column>

    <el-table-column label="大小" width="100">
      <template #default="{ row }">{{ fmtSize(row.size) }}</template>
    </el-table-column>

    <el-table-column v-if="mode === 'recent'" label="最近打开" width="150">
      <template #default="{ row }">{{ fmtTime(row.openedAt) }}</template>
    </el-table-column>

    <el-table-column v-if="mode === 'files' || mode === 'favorites'" label="修改时间" width="150">
      <template #default="{ row }">{{ fmtTime(row.updatedAt) }}</template>
    </el-table-column>

    <el-table-column label="操作" width="340">
      <template #default="{ row }">
        <div class="actions">
          <el-button
            v-if="kindOf(row) !== 'download'"
            link
            type="primary"
            size="small"
            @click.stop="emit('open', row)"
          >预览</el-button>
          <el-button link type="primary" size="small" @click.stop="emit('download', row)">下载</el-button>
          <el-button link type="primary" size="small" @click.stop="emit('toggle-favorite', row)">
            {{ row.favorite ? '取消收藏' : '收藏' }}
          </el-button>
          <el-button link type="primary" size="small" @click.stop="emit('rename', row)">重命名</el-button>
          <el-button link type="primary" size="small" @click.stop="emit('move', row)">移动</el-button>
          <el-button link type="primary" size="small" @click.stop="emit('replace', row)">替换</el-button>
          <el-button link type="danger" size="small" @click.stop="emit('delete', row)">删除</el-button>
        </div>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import { Document } from '@element-plus/icons-vue'
import { fmtBytes } from '../shared/util'
import { fmtTime, previewKindOf } from './fileMeta'

const props = defineProps({
  files: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无文件' },
  mode: { type: String, default: 'files' }, // files | favorites | recent | search
})
const emit = defineEmits(['open', 'download', 'toggle-favorite', 'rename', 'move', 'replace', 'delete'])

const fmtSize = fmtBytes
const kindOf = (row) => previewKindOf(row)

function onOpen(row) {
  emit('open', row)
}
function onRow(row) {
  emit('open', row)
}
</script>

<style scoped>
.file-table { width: 100%; }
.file-cell { display: flex; align-items: flex-start; gap: 8px; min-width: 0; }
.ic-file { color: #909399; font-size: 18px; margin-top: 2px; flex: none; }
.file-main { min-width: 0; flex: 1; }
.file-name-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.link { cursor: pointer; }
.link:hover { color: #409eff; text-decoration: underline; }
.excerpt {
  font-size: 12px;
  color: #909399;
  margin-top: 2px;
  line-height: 1.5;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  word-break: break-all;
}
.sub-hint { font-size: 12px; color: #c0c4cc; margin-top: 2px; }
.path-text { font-size: 13px; color: #606266; word-break: break-all; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0 2px; }
.actions .el-button + .el-button { margin-left: 6px; }
</style>
