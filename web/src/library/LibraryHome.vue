<template>
  <div class="library">
    <header class="top">
      <el-button text class="back-btn" @click="goCloud">
        <el-icon><ArrowLeft /></el-icon>
        <span class="btn-text">云服务</span>
      </el-button>
      <span class="page-title">资料库</span>
      <div class="search-box">
        <el-input
          v-model="searchInput"
          placeholder="搜索文件名或内容，回车搜索"
          clearable
          :prefix-icon="Search"
          @keyup.enter="submitSearch"
          @input="onSearchInput"
          @clear="clearSearch"
        />
      </div>
      <div class="top-actions">
        <template v-if="view === 'files'">
          <el-button type="primary" @click="openMkdir">
            <el-icon><FolderAdd /></el-icon><span class="btn-text">新建文件夹</span>
          </el-button>
          <el-button type="primary" plain @click="pickUpload">
            <el-icon><Upload /></el-icon><span class="btn-text">上传</span>
          </el-button>
        </template>
        <el-button :loading="refreshing" @click="reloadCurrent">
          <el-icon v-if="!refreshing"><Refresh /></el-icon><span class="btn-text">刷新</span>
        </el-button>
      </div>
    </header>

    <div class="layout">
      <aside class="sidebar">
        <nav class="nav-list">
          <button
            v-for="item in navItems"
            :key="item.key"
            type="button"
            class="nav-item"
            :class="{ active: activeNav === item.key }"
            @click="switchView(item.key)"
          >
            <el-icon><component :is="item.icon" /></el-icon>
            <span>{{ item.label }}</span>
          </button>
        </nav>
      </aside>

      <main class="main">
        <!-- 上传 / 替换任务队列 -->
        <div v-if="tasks.length" class="tasks-card">
          <div class="tasks-head">
            <span class="tasks-title">传输任务</span>
            <el-button link type="primary" size="small" @click="clearFinished">清除已完成</el-button>
          </div>
          <div v-for="t in tasks" :key="t.id" class="task-row">
            <div class="task-info">
              <div class="task-line">
                <span class="task-name" :title="t.name">{{ t.name }}</span>
                <el-tag v-if="t.mode === 'replace'" size="small" type="warning" effect="plain">替换</el-tag>
                <span class="task-status" :class="'st-' + t.status">{{ statusText(t) }}</span>
              </div>
              <el-progress :percentage="t.progress" :stroke-width="6" :status="progressStatus(t)" />
              <div v-if="t.error" class="task-error">{{ t.error }}</div>
            </div>
            <el-button
              v-if="t.status === 'pending' || t.status === 'uploading'"
              size="small"
              text
              type="danger"
              @click="cancelTask(t)"
            >取消</el-button>
            <el-button v-else size="small" text @click="dismissTask(t)">移除</el-button>
          </div>
        </div>

        <!-- 全部文件 -->
        <template v-if="view === 'files'">
          <div class="crumb-row">
            <div class="crumb">
              <a v-if="crumbs.length" class="crumb-link" @click="enterFolder(null)">全部文件</a>
              <span v-else class="crumb-cur">全部文件</span>
              <template v-for="(seg, idx) in crumbs" :key="seg.id || idx">
                <span class="sep">/</span>
                <a
                  v-if="idx < crumbs.length - 1"
                  class="crumb-link"
                  @click="enterFolder(seg.id)"
                >{{ seg.name }}</a>
                <span v-else class="crumb-cur">{{ seg.name }}</span>
              </template>
            </div>
          </div>

          <div v-loading="loading" class="list-area">
            <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="loadError" class="state-block">
              <div class="state-actions">
                <el-button size="small" @click="reloadCurrent">重试</el-button>
              </div>
            </el-alert>
            <template v-else>
              <div v-if="folders.length" class="table-card">
                <el-table :data="folders" class="folder-table" @row-click="onFolderRow">
                  <el-table-column label="名称" min-width="240">
                    <template #default="{ row }">
                      <span class="entry">
                        <el-icon class="ic-dir"><Folder /></el-icon>
                        <span class="name link" :title="row.name" @click.stop="enterFolder(row.id)">{{ row.name }}</span>
                      </span>
                    </template>
                  </el-table-column>
                  <el-table-column label="内容" width="170">
                    <template #default="{ row }">
                      {{ row.folderCount != null ? row.folderCount : 0 }} 个文件夹 · {{ row.fileCount != null ? row.fileCount : 0 }} 个文件
                    </template>
                  </el-table-column>
                  <el-table-column label="修改时间" width="150">
                    <template #default="{ row }">{{ fmtTime(row.updatedAt) }}</template>
                  </el-table-column>
                  <el-table-column label="操作" width="220">
                    <template #default="{ row }">
                      <div class="actions">
                        <el-button link type="primary" size="small" @click.stop="enterFolder(row.id)">打开</el-button>
                        <el-button link type="primary" size="small" @click.stop="openRenameFolder(row)">重命名</el-button>
                        <el-button link type="primary" size="small" @click.stop="openMoveFolder(row)">移动</el-button>
                        <el-button link type="danger" size="small" @click.stop="deleteFolder(row)">删除</el-button>
                      </div>
                    </template>
                  </el-table-column>
                </el-table>
              </div>

              <div v-if="files.length" class="table-card">
                <FileTable
                  :files="files"
                  mode="files"
                  :loading="false"
                  empty-text="此文件夹暂无文件"
                  @open="onFileOpen"
                  @download="downloadFile"
                  @toggle-favorite="toggleFavorite"
                  @rename="openRenameFile"
                  @move="openMoveFile"
                  @replace="openReplace"
                  @delete="deleteFile"
                />
              </div>

              <el-empty
                v-if="!loading && !folders.length && !files.length"
                description="此文件夹为空，可上传文件或新建文件夹"
              />
              <div v-else-if="!loading && folders.length && !files.length" class="no-files-hint">此文件夹暂无文件</div>
            </template>
          </div>
        </template>

        <!-- 收藏 -->
        <template v-else-if="view === 'favorites'">
          <div class="view-head">
            <h3 class="view-title">收藏</h3>
            <span v-if="!favLoading && !favError" class="view-sub">共 {{ favFiles.length }} 个文件</span>
          </div>
          <div v-loading="favLoading" class="list-area">
            <el-alert v-if="favError" type="error" :closable="false" show-icon :title="favError" class="state-block">
              <div class="state-actions">
                <el-button size="small" @click="loadFavorites">重试</el-button>
              </div>
            </el-alert>
            <div v-else-if="favFiles.length" class="table-card">
              <FileTable
                :files="favFiles"
                mode="favorites"
                :loading="false"
                @open="onFileOpen"
                @download="downloadFile"
                @toggle-favorite="toggleFavorite"
                @rename="openRenameFile"
                @move="openMoveFile"
                @replace="openReplace"
                @delete="deleteFile"
              />
            </div>
            <el-empty v-else-if="!favLoading" description="还没有收藏的文件，可在文件操作中点击“收藏”" />
          </div>
        </template>

        <!-- 最近 -->
        <template v-else-if="view === 'recent'">
          <div class="view-head">
            <h3 class="view-title">最近</h3>
            <span v-if="!recentLoading && !recentError" class="view-sub">最近打开过的文件</span>
          </div>
          <div v-loading="recentLoading" class="list-area">
            <el-alert v-if="recentError" type="error" :closable="false" show-icon :title="recentError" class="state-block">
              <div class="state-actions">
                <el-button size="small" @click="loadRecent">重试</el-button>
              </div>
            </el-alert>
            <div v-else-if="recentFiles.length" class="table-card">
              <FileTable
                :files="recentFiles"
                mode="recent"
                :loading="false"
                @open="onFileOpen"
                @download="downloadFile"
                @toggle-favorite="toggleFavorite"
                @rename="openRenameFile"
                @move="openMoveFile"
                @replace="openReplace"
                @delete="deleteFile"
              />
            </div>
            <el-empty v-else-if="!recentLoading" description="暂无最近打开的文件（预览或下载后会出现在这里）" />
          </div>
        </template>

        <!-- 搜索结果 -->
        <template v-else-if="view === 'search'">
          <div class="view-head">
            <h3 class="view-title">搜索“{{ searchResult.query || lastQuery }}”</h3>
            <span v-if="!searchLoading && !searchError" class="view-sub">
              找到 {{ searchResult.folders.length }} 个文件夹、{{ searchResult.files.length }} 个文件
            </span>
          </div>
          <el-alert v-if="searchError" type="error" :closable="false" show-icon :title="searchError" class="state-block">
            <div class="state-actions">
              <el-button size="small" @click="performSearch(lastQuery)">重试</el-button>
              <el-button size="small" @click="clearSearch">返回当前文件夹</el-button>
            </div>
          </el-alert>
          <div v-else v-loading="searchLoading" class="list-area">
            <template v-if="searchResult.folders.length">
              <div class="section-label">文件夹</div>
              <div class="table-card">
                <div
                  v-for="f in searchResult.folders"
                  :key="f.id"
                  class="search-folder"
                  @click="enterFolder(f.id)"
                >
                  <el-icon class="ic-dir"><Folder /></el-icon>
                  <div class="search-folder-main">
                    <span class="name link">{{ f.name }}</span>
                    <span class="search-path">{{ f.path || '/' }}</span>
                  </div>
                  <el-button link type="primary" size="small" @click.stop="enterFolder(f.id)">进入</el-button>
                </div>
              </div>
            </template>

            <template v-if="searchResult.files.length">
              <div class="section-label">文件</div>
              <div class="table-card">
                <FileTable
                  :files="searchResult.files"
                  mode="search"
                  :loading="false"
                  @open="onFileOpen"
                  @download="downloadFile"
                  @toggle-favorite="toggleFavorite"
                  @rename="openRenameFile"
                  @move="openMoveFile"
                  @replace="openReplace"
                  @delete="deleteFile"
                />
              </div>
            </template>

            <el-empty
              v-if="!searchLoading && !searchResult.folders.length && !searchResult.files.length"
              :description="`未找到与“${lastQuery}”相关的文件或文件夹，换个关键词试试`"
            />
          </div>
        </template>

        <!-- 回收站 -->
        <template v-else-if="view === 'trash'">
          <div class="view-head">
            <h3 class="view-title">回收站</h3>
            <el-button
              type="danger"
              plain
              size="small"
              :disabled="!trashItems.length || trashLoading"
              @click="emptyTrash"
            >
              <el-icon><Delete /></el-icon> 清空回收站
            </el-button>
          </div>
          <div v-loading="trashLoading" class="list-area">
            <el-alert v-if="trashError" type="error" :closable="false" show-icon :title="trashError" class="state-block">
              <div class="state-actions">
                <el-button size="small" @click="loadTrash">重试</el-button>
              </div>
            </el-alert>
            <div v-else-if="trashItems.length" class="table-card">
              <el-table :data="trashItems" class="trash-table">
                <el-table-column label="类型" width="88">
                  <template #default="{ row }">
                    <el-tag :type="row.type === 'folder' ? 'warning' : 'info'" size="small" effect="plain">
                      {{ row.type === 'folder' ? '文件夹' : '文件' }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="名称" min-width="200">
                  <template #default="{ row }">
                    <span class="entry">
                      <el-icon :class="row.type === 'folder' ? 'ic-dir' : 'ic-file'">
                        <Folder v-if="row.type === 'folder'" />
                        <Document v-else />
                      </el-icon>
                      <span class="name" :title="row.name">{{ row.name }}</span>
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="大小 / 内容" width="180">
                  <template #default="{ row }">
                    <template v-if="row.type === 'folder'">
                      {{ row.fileCount != null ? row.fileCount : 0 }} 个文件 · {{ row.folderCount != null ? row.folderCount : 0 }} 个文件夹
                    </template>
                    <template v-else>{{ fmtSize(row.size) }}</template>
                  </template>
                </el-table-column>
                <el-table-column label="删除时间" width="150">
                  <template #default="{ row }">{{ fmtTime(row.deletedAt) }}</template>
                </el-table-column>
                <el-table-column label="剩余天数" width="96">
                  <template #default="{ row }">{{ row.remainDays != null ? `${row.remainDays} 天` : '-' }}</template>
                </el-table-column>
                <el-table-column label="操作" width="160">
                  <template #default="{ row }">
                    <div class="actions">
                      <el-button link type="primary" size="small" @click="restoreTrash(row)">恢复</el-button>
                      <el-button link type="danger" size="small" @click="purgeTrash(row)">彻底删除</el-button>
                    </div>
                  </template>
                </el-table-column>
              </el-table>
            </div>
            <el-empty v-else-if="!trashLoading" description="回收站为空" />
          </div>
        </template>

        <!-- 隐藏的文件选择器 -->
        <input
          ref="uploadInput"
          type="file"
          multiple
          class="hidden-input"
          :accept="ACCEPT"
          @change="onPickUpload"
        />
        <input
          ref="replaceInput"
          type="file"
          class="hidden-input"
          :accept="replaceAccept"
          @change="onPickReplace"
        />
      </main>
    </div>

    <!-- 新建文件夹 -->
    <el-dialog v-model="mkdirVisible" title="新建文件夹" width="400px">
      <p class="dialog-hint">将创建在：{{ currentPathLabel }}</p>
      <el-input
        v-model="mkdirName"
        placeholder="文件夹名称"
        maxlength="255"
        show-word-limit
        @keyup.enter="submitMkdir"
      />
      <template #footer>
        <el-button @click="mkdirVisible = false">取消</el-button>
        <el-button type="primary" :loading="mkdirSubmitting" @click="submitMkdir">确定</el-button>
      </template>
    </el-dialog>

    <!-- 重命名 -->
    <el-dialog v-model="renameVisible" :title="renameTitle" width="400px">
      <el-input
        v-model="renameName"
        placeholder="新名称"
        maxlength="255"
        show-word-limit
        @keyup.enter="submitRename"
      />
      <p v-if="renameHint" class="dialog-hint subtle">{{ renameHint }}</p>
      <template #footer>
        <el-button @click="renameVisible = false">取消</el-button>
        <el-button type="primary" :loading="renameSubmitting" @click="submitRename">确定</el-button>
      </template>
    </el-dialog>

    <!-- 移动 -->
    <MoveDialog v-model="moveVisible" :target="moveTarget" @moved="onMoved" />

    <!-- 预览 -->
    <PreviewDialog v-model="previewVisible" :file="previewFile" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ArrowLeft,
  Clock,
  Delete,
  Document,
  Files,
  Folder,
  FolderAdd,
  Refresh,
  Search,
  Star,
  Upload,
} from '@element-plus/icons-vue'
import { api, getToken } from '../shared/client'
import { fmtBytes } from '../shared/util'
import FileTable from './FileTable.vue'
import MoveDialog from './MoveDialog.vue'
import PreviewDialog from './PreviewDialog.vue'
import { errorText, extOf, fmtTime, previewKindOf } from './fileMeta'

const ACCEPT = '.doc,.docx,.ppt,.pptx,.pdf,.txt,.md,.markdown'
const ALLOWED_EXT = ['doc', 'docx', 'ppt', 'pptx', 'pdf', 'txt', 'md', 'markdown']
const MAX_FILE_SIZE = 500 * 1024 * 1024
const DEFAULT_CHUNK = 4 * 1024 * 1024

const fmtSize = fmtBytes
const navItems = [
  { key: 'files', label: '全部文件', icon: Files },
  { key: 'favorites', label: '收藏', icon: Star },
  { key: 'recent', label: '最近', icon: Clock },
  { key: 'trash', label: '回收站', icon: Delete },
]

/* ---------- 全局视图状态 ---------- */
const view = ref('files') // files | favorites | recent | search | trash
const activeNav = computed(() => (view.value === 'search' ? 'files' : view.value))
const refreshing = computed(() => {
  if (view.value === 'files') return loading.value
  if (view.value === 'favorites') return favLoading.value
  if (view.value === 'recent') return recentLoading.value
  if (view.value === 'trash') return trashLoading.value
  if (view.value === 'search') return searchLoading.value
  return false
})

/* ---------- 文件列表状态 ---------- */
const currentFolderId = ref(null)
const folder = ref(null)
const breadcrumb = ref([])
const folders = ref([])
const files = ref([])
const loading = ref(false)
const loadError = ref('')
let folderReqSeq = 0

const crumbs = computed(() => {
  // 过滤掉可能代表根目录的空 id 项（根目录由前端固定渲染）
  const list = (breadcrumb.value || [])
    .filter((x) => x && x.id)
    .map((x) => ({ id: x.id, name: x.name }))
  const cur = folder.value
  if (cur && cur.id && (!list.length || list[list.length - 1].id !== cur.id)) {
    list.push({ id: cur.id, name: cur.name })
  }
  return list
})

const currentPathLabel = computed(() => {
  if (!crumbs.value.length) return '根目录（/）'
  return '根目录 / ' + crumbs.value.map((c) => c.name).join(' / ')
})

/* ---------- 收藏 / 最近 / 搜索 / 回收站 ---------- */
const favFiles = ref([])
const favLoading = ref(false)
const favError = ref('')
let favReqSeq = 0

const recentFiles = ref([])
const recentLoading = ref(false)
const recentError = ref('')
let recentReqSeq = 0

const searchInput = ref('')
const lastQuery = ref('')
const searchResult = ref({ query: '', files: [], folders: [] })
const searchLoading = ref(false)
const searchError = ref('')
let searchSeq = 0
let searchTimer = null

const trashItems = ref([])
const trashLoading = ref(false)
const trashError = ref('')
let trashReqSeq = 0

/* ---------- 对话框状态 ---------- */
const mkdirVisible = ref(false)
const mkdirName = ref('')
const mkdirSubmitting = ref(false)

const renameVisible = ref(false)
const renameTarget = ref(null) // { type: 'folder' | 'file', item }
const renameName = ref('')
const renameSubmitting = ref(false)
const renameTitle = computed(() => (renameTarget.value?.type === 'folder' ? '重命名文件夹' : '重命名文件'))
const renameHint = computed(() => {
  const t = renameTarget.value
  if (!t || t.type !== 'file') return ''
  const ext = extOf(t.item)
  return ext ? `将保留原扩展名 .${ext}（若未填写会自动补全）` : ''
})

const moveVisible = ref(false)
const moveTarget = ref(null)

const previewVisible = ref(false)
const previewFile = ref(null)

/* ---------- 上传队列 ---------- */
const tasks = ref([])
const uploadInput = ref(null)
const replaceInput = ref(null)
const replaceTarget = ref(null)
const replaceAccept = ref(ACCEPT)
let taskSeq = 0
let queue = []
let pumping = false
let reloadTimer = null

function goCloud() {
  window.location.href = '/'
}

/* ---------- 数据加载 ---------- */
async function loadFolder(id) {
  const myReq = ++folderReqSeq
  loading.value = true
  loadError.value = ''
  try {
    const r = await api.get('/api/library/list', { folderId: id || '' })
    if (myReq !== folderReqSeq) return
    if (r.code === 0) {
      const data = r.data || {}
      folder.value = data.folder || null
      breadcrumb.value = Array.isArray(data.breadcrumb) ? data.breadcrumb : []
      folders.value = Array.isArray(data.folders) ? data.folders : []
      files.value = Array.isArray(data.files) ? data.files : []
      currentFolderId.value = data.folder && data.folder.id ? data.folder.id : null
    } else {
      folder.value = null
      breadcrumb.value = []
      folders.value = []
      files.value = []
      if (id && (r.code === 10404 || /不存在/.test(r.msg || ''))) {
        ElMessage.warning(r.msg || '文件夹不存在或已被删除，已返回根目录')
        currentFolderId.value = null
        loadFolder(null)
        return
      }
      loadError.value = r.msg || '加载目录失败'
    }
  } catch (e) {
    if (myReq !== folderReqSeq) return
    folders.value = []
    files.value = []
    loadError.value = errorText(e, '网络异常，加载目录失败')
  } finally {
    if (myReq === folderReqSeq) loading.value = false
  }
}

async function loadFavorites() {
  const myReq = ++favReqSeq
  favLoading.value = true
  favError.value = ''
  try {
    const r = await api.get('/api/library/favorites')
    if (myReq !== favReqSeq) return
    if (r.code === 0) {
      const d = r.data
      favFiles.value = Array.isArray(d) ? d : Array.isArray(d?.files) ? d.files : []
    } else {
      favFiles.value = []
      favError.value = r.msg || '加载收藏失败'
    }
  } catch (e) {
    if (myReq !== favReqSeq) return
    favFiles.value = []
    favError.value = errorText(e, '网络异常，加载收藏失败')
  } finally {
    if (myReq === favReqSeq) favLoading.value = false
  }
}

async function loadRecent() {
  const myReq = ++recentReqSeq
  recentLoading.value = true
  recentError.value = ''
  try {
    const r = await api.get('/api/library/recent')
    if (myReq !== recentReqSeq) return
    if (r.code === 0) {
      const d = r.data
      recentFiles.value = Array.isArray(d) ? d : Array.isArray(d?.files) ? d.files : []
    } else {
      recentFiles.value = []
      recentError.value = r.msg || '加载最近文件失败'
    }
  } catch (e) {
    if (myReq !== recentReqSeq) return
    recentFiles.value = []
    recentError.value = errorText(e, '网络异常，加载最近文件失败')
  } finally {
    if (myReq === recentReqSeq) recentLoading.value = false
  }
}

async function loadTrash() {
  const myReq = ++trashReqSeq
  trashLoading.value = true
  trashError.value = ''
  try {
    const r = await api.get('/api/library/trash')
    if (myReq !== trashReqSeq) return
    if (r.code === 0) {
      const d = r.data
      trashItems.value = Array.isArray(d) ? d : Array.isArray(d?.items) ? d.items : []
    } else {
      trashItems.value = []
      trashError.value = r.msg || '加载回收站失败'
    }
  } catch (e) {
    if (myReq !== trashReqSeq) return
    trashItems.value = []
    trashError.value = errorText(e, '网络异常，加载回收站失败')
  } finally {
    if (myReq === trashReqSeq) trashLoading.value = false
  }
}

async function performSearch(q) {
  const query = String(q || '').trim()
  if (!query) {
    exitSearch()
    return
  }
  const myReq = ++searchSeq
  lastQuery.value = query
  view.value = 'search'
  searchLoading.value = true
  searchError.value = ''
  searchResult.value = { query, files: [], folders: [] }
  try {
    const r = await api.get('/api/library/search', { q: query, limit: 50 })
    if (myReq !== searchSeq) return
    if (r.code === 0) {
      const d = r.data || {}
      searchResult.value = {
        query: d.query || query,
        files: Array.isArray(d.files) ? d.files : [],
        folders: Array.isArray(d.folders) ? d.folders : [],
      }
    } else {
      searchError.value = r.msg || '搜索失败'
    }
  } catch (e) {
    if (myReq !== searchSeq) return
    searchError.value = errorText(e, '网络异常，搜索失败')
  } finally {
    if (myReq === searchSeq) searchLoading.value = false
  }
}

function reloadCurrent() {
  if (view.value === 'files') return loadFolder(currentFolderId.value)
  if (view.value === 'favorites') return loadFavorites()
  if (view.value === 'recent') return loadRecent()
  if (view.value === 'trash') return loadTrash()
  if (view.value === 'search') return performSearch(lastQuery.value || searchInput.value.trim())
  return Promise.resolve()
}

function scheduleReload() {
  if (reloadTimer) clearTimeout(reloadTimer)
  reloadTimer = setTimeout(() => {
    reloadTimer = null
    reloadCurrent()
  }, 250)
}

/* ---------- 导航 ---------- */
function cancelSearchTimer() {
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
}

function resetSearchState() {
  cancelSearchTimer()
  searchSeq++
  searchLoading.value = false
  searchError.value = ''
  lastQuery.value = ''
  searchInput.value = ''
  searchResult.value = { query: '', files: [], folders: [] }
}

function switchView(key) {
  if (key === 'search') return
  resetSearchState()
  view.value = key
  if (key === 'files') loadFolder(currentFolderId.value)
  else if (key === 'favorites') loadFavorites()
  else if (key === 'recent') loadRecent()
  else if (key === 'trash') loadTrash()
}

function enterFolder(id) {
  resetSearchState()
  view.value = 'files'
  currentFolderId.value = id || null
  loadFolder(currentFolderId.value)
}

function onFolderRow(row) {
  enterFolder(row.id)
}

/* ---------- 搜索 ---------- */
function onSearchInput(val) {
  cancelSearchTimer()
  const q = String(val ?? searchInput.value ?? '').trim()
  if (!q) {
    exitSearch()
    return
  }
  searchTimer = setTimeout(() => {
    searchTimer = null
    performSearch(q)
  }, 350)
}

function submitSearch() {
  cancelSearchTimer()
  const q = searchInput.value.trim()
  if (!q) {
    exitSearch()
    return
  }
  performSearch(q)
}

function clearSearch() {
  cancelSearchTimer()
  searchInput.value = ''
  exitSearch()
}

function exitSearch() {
  cancelSearchTimer()
  searchSeq++
  searchLoading.value = false
  searchError.value = ''
  lastQuery.value = ''
  searchResult.value = { query: '', files: [], folders: [] }
  if (view.value === 'search') {
    view.value = 'files'
    loadFolder(currentFolderId.value)
  }
}

/* ---------- 文件夹操作 ---------- */
function openMkdir() {
  mkdirName.value = ''
  mkdirVisible.value = true
}

async function submitMkdir() {
  const name = mkdirName.value.trim()
  if (!name) {
    ElMessage.warning('文件夹名称不能为空')
    return
  }
  if (/[\/\\]/.test(name) || name === '.' || name === '..') {
    ElMessage.warning('名称不合法：不能包含 / 或 \\，且不能为 . 或 ..')
    return
  }
  mkdirSubmitting.value = true
  try {
    const r = await api.post('/api/library/folders', { name, parentId: currentFolderId.value || null })
    if (r.code === 0) {
      ElMessage.success('已创建文件夹')
      mkdirVisible.value = false
      reloadCurrent()
    } else {
      ElMessage.error(r.msg || '创建文件夹失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '创建文件夹失败'))
  } finally {
    mkdirSubmitting.value = false
  }
}

async function deleteFolder(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除文件夹「${row.name}」？文件夹及其内部所有文件、子文件夹将整体移入回收站。`,
      '删除文件夹',
      { type: 'warning', confirmButtonText: '移入回收站', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    const r = await api.del(`/api/library/folders/${encodeURIComponent(row.id)}`)
    if (r.code === 0) {
      ElMessage.success('已移入回收站')
      reloadCurrent()
    } else {
      ElMessage.error(r.msg || '删除失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '删除失败'))
  }
}

function openRenameFolder(row) {
  renameTarget.value = { type: 'folder', item: row }
  renameName.value = row.name
  renameVisible.value = true
}

function openRenameFile(file) {
  renameTarget.value = { type: 'file', item: file }
  renameName.value = file.name
  renameVisible.value = true
}

async function submitRename() {
  const t = renameTarget.value
  if (!t || !t.item) return
  let name = renameName.value.trim()
  if (!name) {
    ElMessage.warning('名称不能为空')
    return
  }
  if (/[\/\\]/.test(name) || name === '.' || name === '..') {
    ElMessage.warning('名称不合法：不能包含 / 或 \\，且不能为 . 或 ..')
    return
  }
  if (t.type === 'file') {
    const ext = extOf(t.item)
    if (ext && !name.toLowerCase().endsWith('.' + ext.toLowerCase())) {
      name = `${name}.${ext}`
    }
  }
  if (name === t.item.name) {
    renameVisible.value = false
    return
  }
  renameSubmitting.value = true
  try {
    let r
    if (t.type === 'folder') {
      r = await api.put(`/api/library/folders/${encodeURIComponent(t.item.id)}`, { name })
    } else {
      const body = t.item.rev != null ? { name, rev: t.item.rev } : { name }
      r = await api.put(`/api/library/files/${encodeURIComponent(t.item.id)}`, body)
    }
    if (r.code === 0) {
      ElMessage.success('已重命名')
      renameVisible.value = false
      reloadCurrent()
    } else {
      ElMessage.error(r.msg || '重命名失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '重命名失败'))
  } finally {
    renameSubmitting.value = false
  }
}

function openMoveFolder(row) {
  moveTarget.value = { type: 'folder', item: row }
  moveVisible.value = true
}

function openMoveFile(file) {
  moveTarget.value = { type: 'file', item: file }
  moveVisible.value = true
}

function onMoved() {
  reloadCurrent()
}

/* ---------- 文件操作 ---------- */
function onFileOpen(file) {
  const kind = previewKindOf(file)
  if (kind === 'pdf' || kind === 'text' || kind === 'markdown') openPreview(file)
  else downloadFile(file)
}

function openPreview(file) {
  recordOpen(file)
  previewFile.value = file
  previewVisible.value = true
}

async function recordOpen(file) {
  if (!file || !file.id) return
  try {
    const r = await api.post(`/api/library/files/${encodeURIComponent(file.id)}/open`, {})
    if (r && r.code === 0 && r.data && r.data.openedAt) file.openedAt = r.data.openedAt
  } catch {
    // 记录最近失败不阻塞预览/下载
  }
}

async function downloadFile(file) {
  if (!file || !file.id) return
  recordOpen(file)
  try {
    const res = await api.fetchBinary(`/api/library/files/${encodeURIComponent(file.id)}/content?download=1`)
    if (!res.ok) {
      let msg = `下载失败（${res.status}）`
      try {
        const j = await res.json()
        if (j && j.msg) msg = j.msg
      } catch {
        // 非 JSON 错误体
      }
      throw new Error(msg)
    }
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = file.name || 'download'
    a.style.display = 'none'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
    if (view.value === 'recent') scheduleReload()
  } catch (e) {
    ElMessage.error(errorText(e, '下载失败'))
  }
}

async function toggleFavorite(file) {
  if (!file || !file.id) return
  const next = !file.favorite
  try {
    const r = await api.put(`/api/library/files/${encodeURIComponent(file.id)}`, { favorite: next })
    if (r.code === 0) {
      const updated = r.data && typeof r.data === 'object' ? r.data : {}
      const apply = (f) => {
        f.favorite = updated.favorite != null ? !!updated.favorite : next
        if (updated.rev != null) f.rev = updated.rev
        if (updated.updatedAt) f.updatedAt = updated.updatedAt
      }
      for (const arr of [files.value, favFiles.value, recentFiles.value, searchResult.value.files]) {
        for (const f of arr) if (f && f.id === file.id) apply(f)
      }
      apply(file)
      ElMessage.success(next ? '已收藏' : '已取消收藏')
      if (view.value === 'favorites') scheduleReload()
    } else {
      ElMessage.error(r.msg || '操作失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '操作失败'))
  }
}

async function deleteFile(file) {
  if (!file || !file.id) return
  try {
    await ElMessageBox.confirm(
      `确定删除「${file.name}」？将移入回收站，可在回收站中恢复。`,
      '删除文件',
      { type: 'warning', confirmButtonText: '移入回收站', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    const r = await api.del(`/api/library/files/${encodeURIComponent(file.id)}`)
    if (r.code === 0) {
      ElMessage.success('已移入回收站')
      reloadCurrent()
    } else {
      ElMessage.error(r.msg || '删除失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '删除失败'))
  }
}

/* ---------- 回收站操作 ---------- */
async function restoreTrash(row) {
  try {
    const r = await api.post('/api/library/trash/restore', { id: row.id })
    if (r.code === 0) {
      const name = r.data && r.data.name ? r.data.name : row.name
      ElMessage.success(`已恢复「${name}」`)
      loadTrash()
    } else {
      ElMessage.error(r.msg || '恢复失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '恢复失败'))
  }
}

async function purgeTrash(row) {
  const isFolder = row.type === 'folder'
  const text = isFolder
    ? `永久删除文件夹记录「${row.name}」？文件夹内的文件会保留为未归档（移至根目录），此操作不可恢复。`
    : `永久删除文件「${row.name}」？此操作不可恢复。`
  try {
    await ElMessageBox.confirm(text, '彻底删除', {
      type: 'warning',
      confirmButtonText: '永久删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    const r = await api.del(`/api/library/trash/${encodeURIComponent(row.id)}`)
    if (r.code === 0) {
      const d = r.data || {}
      const released = Array.isArray(d.releasedFiles) ? d.releasedFiles.length : Number(d.releasedFiles || 0)
      if (isFolder && released > 0) {
        ElMessage.success(`已永久删除文件夹记录，${released} 个文件已保留为未归档`)
      } else {
        ElMessage.success('已永久删除')
      }
      loadTrash()
    } else {
      ElMessage.error(r.msg || '彻底删除失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '彻底删除失败'))
  }
}

async function emptyTrash() {
  try {
    await ElMessageBox.confirm(
      '确定清空回收站？全部项目将被永久删除（文件夹内的文件会保留为未归档），此操作不可恢复。',
      '清空回收站',
      { type: 'warning', confirmButtonText: '清空', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    const r = await api.post('/api/library/trash/empty', {})
    if (r.code === 0) {
      const removed = r.data && r.data.removed != null ? r.data.removed : ''
      ElMessage.success(`回收站已清空${removed !== '' ? `（${removed} 项）` : ''}`)
      loadTrash()
    } else {
      ElMessage.error(r.msg || '清空回收站失败')
    }
  } catch (e) {
    ElMessage.error(errorText(e, '清空回收站失败'))
  }
}

/* ---------- 上传 / 替换上传 ---------- */
function pickUpload() {
  if (uploadInput.value) {
    uploadInput.value.value = ''
    uploadInput.value.click()
  }
}

function validatePick(file) {
  if (!file) return '无效文件'
  const ext = extOf({ name: file.name })
  if (!ALLOWED_EXT.includes(ext)) {
    return '不支持的文件类型（仅支持 doc/docx/ppt/pptx/pdf/txt/md/markdown）'
  }
  if (!file.size || file.size <= 0) return '不能上传空文件'
  if (file.size > MAX_FILE_SIZE) return '文件超过 500MB 上限'
  return ''
}

function onPickUpload(e) {
  const picked = Array.from(e.target.files || [])
  e.target.value = ''
  if (!picked.length) return
  const added = []
  for (const f of picked) {
    const bad = validatePick(f)
    if (bad) {
      ElMessage.warning(`${f.name}：${bad}`)
      continue
    }
    const t = reactive({
      id: `t${++taskSeq}`,
      name: f.name,
      file: f,
      mode: 'create',
      folderId: currentFolderId.value || null,
      rev: null,
      targetId: null,
      status: 'pending',
      progress: 0,
      error: '',
      canceled: false,
    })
    tasks.value.push(t)
    added.push(t)
  }
  for (const t of added) enqueueTask(t)
}

function openReplace(file) {
  const ext = extOf(file)
  if (!ext) {
    ElMessage.warning('无法识别该文件的扩展名，不能替换上传')
    return
  }
  ElMessageBox.confirm(
    `替换上传将用新文件覆盖「${file.name}」的原内容，仅支持同扩展名（.${ext}），原内容不可恢复。是否继续？`,
    '替换上传',
    { type: 'warning', confirmButtonText: '选择文件', cancelButtonText: '取消' }
  ).then(() => {
    replaceTarget.value = file
    replaceAccept.value = '.' + ext
    if (replaceInput.value) {
      replaceInput.value.value = ''
      replaceInput.value.click()
    }
  }).catch(() => {})
}

function onPickReplace(e) {
  const f = (e.target.files || [])[0]
  e.target.value = ''
  const target = replaceTarget.value
  if (!f || !target) return
  const want = extOf(target)
  const got = extOf({ name: f.name })
  if (want && got.toLowerCase() !== want.toLowerCase()) {
    ElMessage.error(`替换文件的扩展名必须与原文件一致（.${want}）`)
    return
  }
  if (!f.size || f.size <= 0) {
    ElMessage.error('不能使用空文件替换')
    return
  }
  if (f.size > MAX_FILE_SIZE) {
    ElMessage.error('文件超过 500MB 上限')
    return
  }
  const t = reactive({
    id: `t${++taskSeq}`,
    name: target.name,
    file: f,
    mode: 'replace',
    folderId: target.folderId || null,
    rev: target.rev != null ? target.rev : null,
    targetId: target.id,
    status: 'pending',
    progress: 0,
    error: '',
    canceled: false,
  })
  tasks.value.push(t)
  enqueueTask(t)
}

function enqueueTask(task) {
  queue.push(task)
  pump()
}

async function pump() {
  if (pumping) return
  pumping = true
  try {
    while (queue.length) {
      const t = queue.shift()
      if (t.canceled) {
        t.status = 'canceled'
        continue
      }
      await runTask(t)
    }
  } finally {
    pumping = false
  }
}

async function runTask(t) {
  if (t.canceled) {
    t.status = 'canceled'
    return
  }
  t.status = 'uploading'
  t.progress = 0
  t.error = ''
  try {
    const initBody = t.mode === 'replace'
      ? {
          mode: 'replace',
          fileId: t.targetId,
          totalSize: t.file.size,
          ...(t.rev != null ? { rev: t.rev } : {}),
        }
      : {
          mode: 'create',
          folderId: t.folderId,
          name: t.name,
          totalSize: t.file.size,
        }
    const init = await api.post('/api/library/upload/init', initBody)
    if (!init || init.code !== 0) throw new Error((init && init.msg) || '初始化上传失败')
    const data = init.data || {}

    // 秒传
    if (data.exists) {
      if (!data.file) throw new Error('秒传响应缺少文件信息')
      t.status = 'instant'
      t.progress = 100
      afterTaskDone(t, true)
      return
    }

    const uploadId = data.uploadId
    if (!uploadId) throw new Error('初始化上传失败：缺少 uploadId')
    const chunkSize = Number(data.chunkSize) > 0 ? Number(data.chunkSize) : DEFAULT_CHUNK
    const totalChunks = Number(data.totalChunks) > 0
      ? Number(data.totalChunks)
      : Math.max(1, Math.ceil(t.file.size / chunkSize))
    const have = new Set((Array.isArray(data.haveBlocks) ? data.haveBlocks : []).map((x) => Number(x)))
    let uploaded = 0
    for (const seq of have) {
      if (seq >= 0 && seq < totalChunks) uploaded++
    }
    t.progress = Math.min(99, Math.round((uploaded / totalChunks) * 100))

    for (let seq = 0; seq < totalChunks; seq++) {
      if (t.canceled) {
        t.status = 'canceled'
        return
      }
      if (have.has(seq)) continue
      const start = seq * chunkSize
      const part = t.file.slice(start, Math.min(t.file.size, start + chunkSize))
      const res = await api.putBinary(
        `/api/library/upload/${encodeURIComponent(uploadId)}/${seq}`,
        part,
        { 'Content-Type': 'application/octet-stream' }
      )
      if (!res.ok) {
        let msg = `分片 ${seq + 1}/${totalChunks} 上传失败（${res.status}）`
        try {
          const j = await res.json()
          if (j && j.msg) msg = j.msg
        } catch {
          // 非 JSON 错误体
        }
        throw new Error(msg)
      }
      uploaded++
      t.progress = Math.min(99, Math.round((uploaded / totalChunks) * 100))
    }

    if (t.canceled) {
      t.status = 'canceled'
      return
    }
    const done = await api.post('/api/library/upload/complete', { uploadId })
    if (!done || done.code !== 0) throw new Error((done && done.msg) || '合并文件失败')
    t.status = 'done'
    t.progress = 100
    afterTaskDone(t, false)
  } catch (e) {
    if (t.canceled) {
      t.status = 'canceled'
      return
    }
    t.status = 'error'
    t.error = errorText(e, '上传失败')
    ElMessage.error(`${t.name} ${t.mode === 'replace' ? '替换' : '上传'}失败：${t.error}`)
  }
}

function afterTaskDone(t, instant) {
  if (t.mode === 'replace') {
    ElMessage.success(instant ? `${t.name} 秒传替换成功` : `${t.name} 替换成功`)
  } else {
    ElMessage.success(instant ? `${t.name} 秒传完成` : `${t.name} 上传成功`)
  }
  scheduleReload()
}

function cancelTask(t) {
  t.canceled = true
  if (t.status === 'pending' || t.status === 'uploading') t.status = 'canceled'
}

function dismissTask(t) {
  const idx = tasks.value.indexOf(t)
  if (idx >= 0) tasks.value.splice(idx, 1)
}

function clearFinished() {
  tasks.value = tasks.value.filter((t) => t.status === 'pending' || t.status === 'uploading')
}

function statusText(t) {
  const replacing = t.mode === 'replace'
  switch (t.status) {
    case 'pending':
      return '等待中'
    case 'uploading':
      return `${replacing ? '替换中' : '上传中'} ${t.progress}%`
    case 'instant':
      return replacing ? '秒传替换完成' : '秒传完成'
    case 'done':
      return replacing ? '替换完成' : '上传完成'
    case 'error':
      return '失败'
    case 'canceled':
      return '已取消'
    default:
      return ''
  }
}

function progressStatus(t) {
  if (t.status === 'done' || t.status === 'instant') return 'success'
  if (t.status === 'error') return 'exception'
  if (t.status === 'canceled') return 'warning'
  return ''
}

/* ---------- 生命周期 ---------- */
onMounted(() => {
  if (!getToken()) {
    window.location.href = '/portal/pair.html'
    return
  }
  loadFolder(null)
})

onBeforeUnmount(() => {
  cancelSearchTimer()
  if (reloadTimer) {
    clearTimeout(reloadTimer)
    reloadTimer = null
  }
  queue = []
})
</script>

<style scoped>
.library { min-height: 100vh; display: flex; flex-direction: column; }

.top {
  min-height: 56px;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 20px;
  background: #fff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.06);
  position: sticky;
  top: 0;
  z-index: 10;
  flex-wrap: wrap;
}
.back-btn { padding: 6px 4px; }
.page-title { font-weight: 700; font-size: 17px; white-space: nowrap; }
.search-box { flex: 1 1 240px; max-width: 440px; margin-left: 12px; }
.top-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.top-actions .el-button + .el-button { margin-left: 0; }

.layout {
  flex: 1;
  width: 100%;
  max-width: 1240px;
  margin: 0 auto;
  padding: 16px 20px 32px;
  display: flex;
  align-items: flex-start;
  gap: 16px;
  box-sizing: border-box;
}
.sidebar {
  width: 176px;
  flex: none;
  background: #fff;
  border-radius: 10px;
  padding: 8px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
  position: sticky;
  top: 72px;
  box-sizing: border-box;
}
.nav-list { display: flex; flex-direction: column; gap: 4px; }
.nav-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  border: 0;
  background: transparent;
  padding: 10px 12px;
  border-radius: 8px;
  cursor: pointer;
  font-size: 14px;
  color: #303133;
  text-align: left;
  transition: background 0.15s, color 0.15s;
}
.nav-item:hover { background: #f5f7fa; }
.nav-item.active { background: #ecf5ff; color: #409eff; font-weight: 600; }
.main { flex: 1; min-width: 0; }

/* 任务队列 */
.tasks-card {
  background: #fff;
  border-radius: 10px;
  padding: 12px 16px;
  margin-bottom: 12px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
}
.tasks-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px; }
.tasks-title { font-size: 14px; font-weight: 600; color: #303133; }
.task-row { display: flex; align-items: flex-start; gap: 10px; padding: 8px 0; border-top: 1px solid #f2f3f5; }
.task-row:first-of-type { border-top: 0; }
.task-info { flex: 1; min-width: 0; }
.task-line { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; flex-wrap: wrap; }
.task-name { font-size: 13px; color: #303133; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.task-status { font-size: 12px; color: #909399; margin-left: auto; white-space: nowrap; }
.task-status.st-done, .task-status.st-instant { color: #67c23a; }
.task-status.st-error { color: #f56c6c; }
.task-status.st-canceled { color: #e6a23c; }
.task-error { font-size: 12px; color: #f56c6c; margin-top: 4px; word-break: break-all; }

/* 面包屑 / 标题 */
.crumb-row { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.crumb { font-size: 15px; min-height: 24px; line-height: 24px; word-break: break-all; }
.crumb-link { color: #409eff; cursor: pointer; }
.crumb-link:hover { text-decoration: underline; }
.crumb-cur { color: #303133; font-weight: 600; }
.sep { color: #c0c4cc; margin: 0 6px; }
.view-head { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.view-title { margin: 0; font-size: 16px; font-weight: 600; color: #303133; word-break: break-all; }
.view-sub { font-size: 13px; color: #909399; }
.section-label { font-size: 13px; font-weight: 600; color: #606266; margin: 12px 0 6px; }
.section-label:first-child { margin-top: 0; }

.list-area { min-height: 180px; position: relative; }
.table-card {
  background: #fff;
  border-radius: 10px;
  overflow: hidden;
  margin-bottom: 12px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
}
.folder-table, .file-table, .trash-table { width: 100%; background: #fff; }
:deep(.el-table th.el-table__cell) { background: #fafbfc; }

.entry { display: flex; align-items: center; gap: 8px; min-width: 0; }
.ic-dir { color: #e6a23c; font-size: 18px; flex: none; }
.ic-file { color: #909399; font-size: 18px; flex: none; }
.name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.link { cursor: pointer; }
.link:hover { color: #409eff; text-decoration: underline; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0 2px; }
.actions .el-button + .el-button { margin-left: 6px; }
.no-files-hint { text-align: center; color: #909399; font-size: 13px; padding: 18px 0 4px; }

/* 搜索文件夹行 */
.search-folder {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  cursor: pointer;
  border-bottom: 1px solid #f2f3f5;
}
.search-folder:last-child { border-bottom: 0; }
.search-folder:hover { background: #f5f7fa; }
.search-folder-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.search-path { font-size: 12px; color: #909399; word-break: break-all; }

/* 状态块 */
.state-block { margin: 12px 0; }
.state-actions { display: flex; align-items: center; gap: 10px; margin-top: 8px; flex-wrap: wrap; }

/* 对话框 */
.dialog-hint { margin: 0 0 10px; font-size: 13px; color: #606266; word-break: break-all; }
.dialog-hint.subtle { margin: 8px 0 0; font-size: 12px; color: #909399; }

.hidden-input { display: none; }

/* 窄屏适配 */
@media (max-width: 768px) {
  .top { padding: 8px 12px; gap: 8px; }
  .page-title { font-size: 16px; }
  .search-box { order: 3; flex: 1 1 100%; max-width: none; margin-left: 0; }
  .top-actions { margin-left: auto; gap: 6px; }
  .layout { padding: 10px; display: block; }
  .sidebar {
    width: auto;
    position: static;
    margin-bottom: 10px;
    padding: 6px;
    overflow-x: auto;
  }
  .nav-list { flex-direction: row; gap: 4px; }
  .nav-item { width: auto; white-space: nowrap; padding: 8px 12px; }
  .main { width: 100%; }
  .top-actions .btn-text { display: none; }
}
</style>
