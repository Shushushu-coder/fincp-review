
<template>
  <aside id="session-sidebar" class="sidebar" aria-label="送审会话">
    <div class="sb-top">
      <button type="button" class="primary-row" :disabled="locked" @click="$emit('register-new')">
        <el-icon><Plus /></el-icon><span>登记新送审</span>
      </button>
      <button type="button" class="nav-row" :disabled="locked || running" @click="filesInput?.click()">
        <el-icon><Upload /></el-icon><span>批量导入 .txt</span>
      </button>
      <el-dropdown trigger="click" placement="bottom-start" :disabled="locked || !presets.length" @command="choosePreset">
        <button type="button" class="nav-row" :disabled="locked || !presets.length">
          <el-icon><Collection /></el-icon><span>基准样本审查</span>
        </button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="sample in presets" :key="sample.sample_code" :command="sample.sample_code">
              {{ sample.highlight_tag }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <input ref="filesInput" type="file" accept=".txt" multiple hidden @change="importFiles" />
    </div>

    <div class="sb-scroll scroll-box">
      <section v-if="queue.length" class="queue" aria-label="导入进度">
        <div class="section-label">
          <span aria-live="polite">{{ running ? '后台初审中' : '导入队列' }} {{ completed }}/{{ queue.length }}</span>
          <button v-if="queue.some(item => item.status === 'queued')" type="button" class="text-btn" @click="cancelQueued">取消</button>
        </div>
        <div v-for="(item, index) in queue" :key="index" class="queue-row" :title="item.error || ''">
          <span class="ellipsis">{{ item.file.name }}</span>
          <span class="meta" :class="{ err: item.status === 'error' }">{{ queueLabels[item.status] }}</span>
        </div>
      </section>

      <div class="section-label">
        <span>文件夹</span>
        <button type="button" class="icon-btn" aria-label="新建文件夹" title="新建文件夹" @click="editFolder()">
          <el-icon><FolderAdd /></el-icon>
        </button>
      </div>

      <section v-for="folder in folders" :key="folder.folder_id" class="folder">
        <div class="folder-row" :class="{ selected: selectedFolder === folder.folder_id }">
          <button type="button" class="folder-label" :title="folder.name" :aria-expanded="!collapsedFolders[folder.folder_id]"
            @click="toggleFolder(folder.folder_id)">
            <el-icon class="folder-icon"><FolderOpened v-if="!collapsedFolders[folder.folder_id]" /><Folder v-else /></el-icon>
            <span class="ellipsis">{{ folder.name }}</span>
            <span class="count">{{ folder.session_ids.length || '' }}</span>
          </button>
          <el-dropdown trigger="click" placement="bottom-end" @command="(cmd: string) => folderCommand(cmd, folder)">
            <button type="button" class="icon-btn hover-only" :aria-label="folder.name + ' 更多操作'">
              <el-icon><MoreFilled /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">重命名</el-dropdown-item>
                <el-dropdown-item command="delete" :disabled="!!folder.session_ids.length || running">删除空文件夹</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>

        <div v-show="!collapsedFolders[folder.folder_id]" class="session-list">
          <div v-for="session in sessions.filter(item => folder.session_ids.includes(item.execution_id))"
            :key="session.execution_id" class="session-row" :class="{ active: currentExecutionId === session.execution_id }">
            <button type="button" :disabled="locked || session.business_status === 'auditing'" class="session-link"
              :title="session.title"
              :aria-current="currentExecutionId === session.execution_id ? 'true' : undefined"
              @click="selectSession(session.execution_id, folder.folder_id)">
              <i class="dot" :class="`dot-${session.business_status}`" :aria-label="statusLabels[session.business_status]" />
              <span class="ellipsis">{{ prettyQuotes(session.title) }}</span>
            </button>
            <span class="meta time">{{ relativeTime(session.created_at) }}</span>
            <el-popover :visible="openInfoId === session.execution_id" placement="right-start" :width="280" popper-class="session-info-pop">
              <template #reference>
                <button type="button" class="icon-btn hover-only info-btn" :aria-label="'查看 ' + session.title + ' 详情'"
                  :aria-expanded="openInfoId === session.execution_id"
                  @click="openInfoId = openInfoId === session.execution_id ? null : session.execution_id">
                  <el-icon><InfoFilled /></el-icon>
                </button>
              </template>
              <div class="info-pop">
                <div class="info-title">{{ prettyQuotes(session.title) }}</div>
                <dl>
                  <dt>状态</dt><dd><i class="dot" :class="`dot-${session.business_status}`" />{{ statusLabels[session.business_status] }}</dd>
                  <dt>申请部门</dt><dd>{{ session.applicant_dept }}</dd>
                  <dt>投放渠道</dt><dd>{{ session.channel_desc }}</dd>
                  <dt>审查发现</dt><dd>共 {{ session.total_findings }} 项 · 待裁决 {{ session.pending_count }}</dd>
                  <dt>登记时间</dt><dd>{{ formatTime(session.created_at) }}</dd>
                  <dt>所在文件夹</dt>
                  <dd>
                    <el-select size="small" :model-value="folder.folder_id" style="width: 100%"
                      @update:model-value="(v: string) => moveSession(session.execution_id, v)">
                      <el-option v-for="destination in folders" :key="destination.folder_id" :value="destination.folder_id" :label="destination.name" />
                    </el-select>
                  </dd>
                </dl>
              </div>
            </el-popover>
          </div>
          <div v-if="!folder.session_ids.length" class="empty-row">暂无送审件</div>
        </div>
      </section>
    </div>

    <div class="sb-bottom">
      <button type="button" class="nav-row" :title="kbVersion ? `设置 · 策略 ${kbVersion}` : '设置'" @click="$emit('policy')">
        <el-icon><Setting /></el-icon><span class="ellipsis">设置 <small v-if="kbVersion">{{ kbVersion }}</small></span>
      </button>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Collection, Folder, FolderAdd, FolderOpened, InfoFilled, MoreFilled, Plus, Setting, Upload } from '@element-plus/icons-vue'
import { prettyQuotes } from '../utils/text'
import { useDismiss } from '../utils/useDismiss'
import { uploadTxtAudit } from '../api/client'
import type { ExecutionBundleResponse, PresetSample, SessionMeta } from '../types/audit'

interface FolderNode { folder_id: string; name: string; session_ids: string[] }
interface QueueItem {
  file: File
  status: 'queued' | 'running' | 'done' | 'error' | 'cancelled'
  error?: string
}
const props = defineProps<{
  sessions: SessionMeta[]
  currentExecutionId: string | null
  presets: PresetSample[]
  locked: boolean
  applicantDept: string
  kbVersion?: string
}>()
const emit = defineEmits<{
  'select-session': [id: string]
  'register-new': []
  preset: [sample: PresetSample]
  imported: [bundle: ExecutionBundleResponse, first: boolean]
  'folder-name': [name: string]
  'folder-sessions': [sessions: SessionMeta[]]
  policy: []
}>()
const storageKey = 'fincp_folder_tree_v1'
const defaults = { folder_inbox: '日常送审收件夹', folder_presets: '基准对照送审件' }
const folders = ref<FolderNode[]>(loadFolders())
const selectedFolder = ref('folder_inbox')
const collapsedFolders = reactive<Record<string, boolean>>({})
const openInfoId = ref<string | null>(null)
useDismiss(openInfoId, '.info-btn')

function toggleFolder(id: string) {
  selectedFolder.value = id
  collapsedFolders[id] = !collapsedFolders[id]
}

function folderCommand(cmd: string, folder: FolderNode) {
  if (cmd === 'rename') void editFolder(folder)
  else if (cmd === 'delete' && !folder.session_ids.length && !running.value) {
    folders.value = folders.value.filter(item => item !== folder)
  }
}

function relativeTime(iso: string): string {
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  const min = Math.max(0, Math.round((Date.now() - t) / 60000))
  if (min < 1) return '刚刚'
  if (min < 60) return `${min}m`
  const h = Math.round(min / 60)
  if (h < 24) return `${h}h`
  return `${Math.round(h / 24)}d`
}

function formatTime(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}
const filesInput = ref<HTMLInputElement | null>(null)
const queue = ref<QueueItem[]>([])
const running = ref(false)
const completed = computed(() => queue.value.filter(item => item.status !== 'queued' && item.status !== 'running').length)
const queueLabels = { queued: '排队中', running: '初审中', done: '已完成', error: '失败', cancelled: '已取消' }
const statusLabels = {
  auditing: '初审中', pending_review: '待复核', ready_for_opinion: '待出具', opinion_stale: '待另存新版', opinion_dispatched: '已签发',
}

function loadFolders(): FolderNode[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(storageKey) ?? 'null')
    if (Array.isArray(saved) && saved.every(item => item && typeof item.folder_id === 'string'
      && typeof item.name === 'string' && Array.isArray(item.session_ids))) return saved
  } catch {
    // Restore default folders when saved preferences are unavailable.
  }
  return Object.entries(defaults).map(([folder_id, name]) => ({ folder_id, name, session_ids: [] }))
}

function defaultFolder(id: keyof typeof defaults): FolderNode {
  let folder = folders.value.find(item => item.folder_id === id)
  if (!folder) {
    folders.value.push({ folder_id: id, name: defaults[id], session_ids: [] })
    folder = folders.value[folders.value.length - 1]
  }
  return folder
}

watch(folders, value => {
  try {
    localStorage.setItem(storageKey, JSON.stringify(value))
  } catch {
    ElMessage.warning('浏览器无法保存文件夹设置')
  }
}, { deep: true })

watch(() => props.sessions, sessions => {
  const assigned = new Set(folders.value.flatMap(folder => folder.session_ids))
  for (const session of sessions) {
    if (assigned.has(session.execution_id)) continue
    const id = session.source_type === 'preset_sample' ? 'folder_presets' : 'folder_inbox'
    defaultFolder(id).session_ids.push(session.execution_id)
  }
}, { immediate: true })

watch(
  () => {
    const activeFolder = folders.value.find(folder => folder.session_ids.includes(props.currentExecutionId ?? ''))
    return {
      name: activeFolder?.name ?? defaults.folder_inbox,
      ids: activeFolder?.session_ids ?? [],
      sessions: props.sessions,
    }
  },
  ({ name, ids, sessions }) => {
    emit('folder-name', name)
    emit('folder-sessions', sessions.filter(s => ids.includes(s.execution_id)))
  },
  { immediate: true, deep: true },
)

function selectSession(id: string, folderId: string) {
  selectedFolder.value = folderId
  emit('select-session', id)
}

function choosePreset(code: string) {
  const sample = props.presets.find(item => item.sample_code === code)
  if (sample) emit('preset', sample)
}

async function editFolder(folder?: FolderNode) {
  try {
    const { value } = await ElMessageBox.prompt('请输入文件夹名称', folder ? '重命名文件夹' : '新建文件夹', {
      inputValue: folder?.name,
      inputValidator: value => !!value.trim() || '请输入文件夹名称',
    })
    if (folder) {
      folder.name = value.trim()
      return
    }
    const folder_id = crypto.randomUUID()
    folders.value.push({ folder_id, name: value.trim(), session_ids: [] })
    selectedFolder.value = folder_id
  } catch {
    // Dialog dismissed.
  }
}

function moveSession(id: string, folderId: string) {
  const destination = folders.value.find(folder => folder.folder_id === folderId)
  if (!destination) return
  for (const folder of folders.value) folder.session_ids = folder.session_ids.filter(sessionId => sessionId !== id)
  destination.session_ids.push(id)
}

function cancelQueued() {
  for (const item of queue.value) if (item.status === 'queued') item.status = 'cancelled'
}

async function importFiles(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (running.value || !files.length) return
  if (files.length > 10 || files.some(file => !/\.txt$/i.test(file.name))) {
    ElMessage.warning('每批最多可导入 10 个 .txt 文件')
    return
  }
  const folder = folders.value.find(item => item.folder_id === selectedFolder.value) ?? defaultFolder('folder_inbox')
  const applicantDept = props.applicantDept
  queue.value = files.map(file => ({ file, status: 'queued' }))
  running.value = true
  let first = true
  try {
    for (const item of queue.value) {
      if (item.status !== 'queued') continue
      item.status = 'running'
      try {
        const bundle = await uploadTxtAudit({
          file: item.file,
          title: item.file.name.replace(/\.txt$/i, ''),
          applicant_dept: applicantDept,
          channel_desc: '登记收件 (.txt)',
        })
        folder.session_ids.push(bundle.execution.execution_id)
        item.status = 'done'
        emit('imported', bundle, first)
        first = false
      } catch (error) {
        item.status = 'error'
        item.error = error instanceof Error ? error.message : '初审失败'
      }
    }
  } finally {
    running.value = false
  }
}
</script>

<style scoped>
.sidebar { min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--bg-sidebar); font-size: var(--text-body); color: var(--text-primary); }
button { font: inherit; color: inherit; background: transparent; border: 0; padding: 0; }
button:not(:disabled) { cursor: pointer; }
button:disabled { opacity: .5; cursor: not-allowed; }
.ellipsis { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.sb-top { display: grid; gap: 2px; padding: 10px 10px 6px; }
.sb-top :deep(.el-dropdown) { display: block; }
.primary-row, .nav-row { width: 100%; display: flex; align-items: center; gap: 10px; height: 36px; padding: 0 10px; border-radius: 8px; text-align: left; }
.primary-row { background: var(--bg-surface); box-shadow: 0 0 0 1px var(--border-hairline), 0 1px 2px rgba(17, 24, 39, .06); font-weight: 500; margin-bottom: 4px; }
.primary-row:hover:not(:disabled) { box-shadow: 0 0 0 1px var(--border-strong), 0 1px 3px rgba(17, 24, 39, .08); }
.nav-row:hover:not(:disabled) { background: var(--bg-hover); }
.nav-row small { color: var(--text-muted); font-size: 12px; margin-left: 2px; }
.el-icon { font-size: 16px; flex-shrink: 0; color: var(--text-secondary); }

.sb-scroll { flex: 1; min-height: 0; overflow-y: auto; padding: 4px 10px 12px; }
.section-label { display: flex; align-items: center; justify-content: space-between; height: 32px; padding: 0 4px 0 10px; margin-top: 10px; color: var(--text-muted); font-size: var(--text-sm); }
.icon-btn { width: 26px; height: 26px; display: inline-grid; place-items: center; border-radius: 6px; flex-shrink: 0; }
.icon-btn:hover { background: var(--bg-hover); }
.icon-btn .el-icon { font-size: 15px; color: var(--text-muted); }
.text-btn { color: var(--accent-blue); font-size: var(--text-sm); }

.folder-row { display: flex; align-items: center; gap: 2px; height: 34px; padding-right: 4px; border-radius: 8px; }
.folder-row:hover { background: var(--bg-hover); }
.folder-label { flex: 1; min-width: 0; height: 100%; display: flex; align-items: center; gap: 8px; padding: 0 10px; color: var(--text-secondary); text-align: left; }
.folder-icon { color: var(--text-muted); }
.count { margin-left: auto; color: var(--text-muted); font-size: 12px; }

.session-list { margin: 2px 0 6px; }
.session-row { position: relative; display: flex; align-items: center; height: 34px; padding-right: 4px; border-radius: 8px; }
.session-row:hover { background: var(--bg-hover); }
.session-row.active { background: var(--bg-active); }
.session-row.active .session-link { font-weight: 500; }
.session-link { flex: 1; min-width: 0; height: 100%; display: flex; align-items: center; gap: 8px; padding: 0 6px 0 30px; text-align: left; }
.meta { flex-shrink: 0; color: var(--text-muted); font-size: 12px; padding: 0 4px; }
.meta.err { color: var(--tint-red-text); }
.hover-only { opacity: 0; transition: opacity 120ms; }
.session-row:hover .hover-only, .folder-row:hover .hover-only, .session-row.active .hover-only, .hover-only:focus-visible, .hover-only[aria-expanded="true"] { opacity: 1; }
.session-row:hover .time, .session-row.active .time { display: none; }
.session-row:not(:hover):not(.active) .info-btn:not([aria-expanded="true"]):not(:focus-visible) { display: none; }
.empty-row { padding: 6px 0 6px 40px; color: var(--text-muted); font-size: var(--text-sm); }

.dot { width: 6px; height: 6px; border-radius: 50%; flex-shrink: 0; display: inline-block; background: var(--border-strong); }
.dot-pending_review { background: #3b82f6; }
.dot-ready_for_opinion { background: #f59e0b; }
.dot-opinion_stale { background: #ef4444; }
.dot-opinion_dispatched { background: #22c55e; }
.dot-auditing { background: #9ca3af; animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: .3; } }

.queue-row { display: flex; align-items: center; height: 28px; padding: 0 10px 0 30px; font-size: var(--text-sm); color: var(--text-secondary); }
.queue-row .ellipsis { flex: 1; }

.sb-bottom { padding: 6px 10px 10px; border-top: 1px solid var(--border-hairline); }

.info-pop { font-size: var(--text-sm); }
.info-title { font-weight: 600; font-size: var(--text-body); line-height: 1.45; margin-bottom: 10px; color: var(--text-primary); }
.info-pop dl { display: grid; grid-template-columns: 72px 1fr; gap: 8px 10px; margin: 0; align-items: center; }
.info-pop dt { color: var(--text-muted); }
.info-pop dd { margin: 0; color: var(--text-primary); display: flex; align-items: center; gap: 6px; min-width: 0; overflow-wrap: anywhere; }
</style>
