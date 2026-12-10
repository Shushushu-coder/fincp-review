
<template>
  <div class="app-shell">
    <SessionTopBar
      :collapsed="sidebarCollapsed" :copilot-open="copilotOpen" :bundle="bundle" :folder-name="folderName"
      :auditing="auditing" :kb-version="activeKbSnapshot?.version_tag"
      :public-demo="bootstrap?.public_demo"
      @toggle="sidebarCollapsed = !sidebarCollapsed" @toggle-copilot="copilotOpen = !copilotOpen"
      @policy="showKbDrawer = true" @opinion="openOpinionDialog"
    />
    <main
      class="main-stage"
      :class="{
        'sidebar-collapsed': sidebarCollapsed,
        'copilot-closed': !copilotOpen,
        'is-resizing': resizingCopilot,
      }"
      :style="{ '--copilot-width': `${copilotWidth}px` }"
    >
      <SessionSidebar
        v-show="!sidebarCollapsed" :sessions="sessions" :current-execution-id="currentExecutionId"
        :presets="bootstrap?.preset_samples ?? []" :locked="auditing" :applicant-dept="pasteForm.applicant_dept"
        :kb-version="activeKbSnapshot?.version_tag" @policy="showKbDrawer = true"
        @folder-name="folderName = $event" @folder-sessions="folderSessions = $event"
        @select-session="loadSession"
        @register-new="showPasteModal = true" @preset="runPresetSample" @imported="handleImported"
      />
      <section class="center-col" :class="{ 'is-locked': auditing }" :inert="auditing">
        <template v-if="bundle">
          <DocumentHighlightPane
            :key="currentExecutionId ?? ''" ref="docPaneRef"
            :submission="bundle.submission" :execution="bundle.execution" :findings="bundle.findings"
            :required-attachments="bootstrap?.scene.required_attachments ?? []" :active-finding-id="activeFindingId"
            @select-finding="selectFinding"
          />
          <FindingReviewPane
            :key="currentExecutionId ?? ''" ref="findingPaneRef" :findings="bundle.findings"
            :active-finding-id="activeFindingId" :submitting-id="submittingFindingId"
            @select-finding="selectFromCard" @copilot-anchor="anchorCopilot" @adjudicate="handleAdjudicate"
          />
        </template>
        <div v-else class="empty-stage">
          {{ auditing ? '正在载入审查会话…' : '选择会话或登记送审材料' }}
        </div>
      </section>
      <div
        v-show="copilotOpen"
        class="resize-handle"
        role="separator"
        aria-orientation="vertical"
        aria-label="调节右侧研判助手宽度"
        title="拖动调节宽度（双击恢复默认）"
        @pointerdown="startCopilotResize"
        @dblclick="resetCopilotWidth"
      />
      <ComplianceCopilotPane
        v-show="copilotOpen"
        ref="copilotRef"
        :execution-id="currentExecutionId"
        :bundle="bundle"
        :focused-finding-id="copilotFocusedFindingId"
        :folder-name="folderName"
        :folder-sessions="folderSessions"
        :locked="auditing"
        :public-demo="bootstrap?.public_demo"
        @clear-anchor="copilotFocusedFindingId = null"
        @focus-finding="copilotFocusedFindingId = $event"
        @select-finding="selectFromCard"
        @fill-draft="handleFillDraft"
        @close="copilotOpen = false"
      />
    </main>
    <!-- Paste Text Registration Dialog -->
    <el-dialog v-model="showPasteModal" title="登记送审营销文本" width="620px">
      <el-form label-position="top">
        <div class="dialog-grid">
          <el-form-item label="送审材料名称" style="flex: 1">
            <el-input v-model="pasteForm.title" placeholder="例如：关于个人消费贷公众号推文的消保送审件" />
          </el-form-item>
          <el-form-item label="送审申请部门" style="width: 200px">
            <el-select v-model="pasteForm.applicant_dept" style="width: 100%">
              <el-option value="总行零售信贷部" label="总行零售信贷部" />
              <el-option value="总行个人金融部" label="总行个人金融部" />
              <el-option value="信用卡中心" label="信用卡中心" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="营销宣传正文（至少 20 个有效字符；未随附产品合同时，涉合同条款承诺将提示补充核验）">
          <p v-if="bootstrap?.public_demo">公开演示对自填材料执行规则初审，请仅使用虚构文案。</p>
          <el-input
            v-model="pasteForm.raw_text"
            type="textarea"
            :rows="7"
            placeholder="在此粘贴已收件的个人消费贷推文、短信或活动页文案..."
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showPasteModal = false">取消</el-button>
        <el-button type="primary" :loading="auditing" @click="submitPastedText">
          开始合规初审
        </el-button>
      </template>
    </el-dialog>

    <!-- Opinion Document Modal -->
    <OpinionDrawerModal
      v-if="bundle"
      v-model:visible="showOpinionModal"
      :opinion="bundle.opinion"
      :confirmed-count="confirmedCount"
      :submission-title="bundle.submission.title"
      :kb-version-tag="activeKbSnapshot?.version_tag || 'KB-2026.12.v1.0-baseline'"
      :default-deadline="bootstrap?.scene.default_rectification_deadline || '3 个工作日'"
      :loading="opinionLoading"
      :public-demo="bootstrap?.public_demo"
      @generate="handleGenerateOpinion"
    />

    <!-- Full-page Policy Package View -->
    <KbSnapshotDrawer
      v-model:visible="showKbDrawer"
      :snapshot="bootstrap?.kb_snapshot || activeKbSnapshot"
      :execution="bundle?.execution || null"
      :scene="bootstrap?.scene || null"
      :public-demo="bootstrap?.public_demo"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  buildOrSignOpinion,
  fetchBootstrap,
  fetchExecutionBundle,
  getCurrentSeq,
  nextRequestSeq,
  patchFindingDecision,
  submitTextAudit,
  fetchSessions,
} from './api/client'
import type {
  AuditFinding,
  BootstrapResponse,
  ExecutionBundleResponse,
  HumanDecision,
  OpinionConclusion,
  PresetSample,
  RejectReasonTag,
  SessionMeta,
} from './types/audit'
import DocumentHighlightPane from './components/DocumentHighlightPane.vue'
import FindingReviewPane from './components/FindingReviewPane.vue'
import OpinionDrawerModal from './components/OpinionDrawerModal.vue'
import KbSnapshotDrawer from './components/KbSnapshotDrawer.vue'

import SessionTopBar from './components/SessionTopBar.vue'
import SessionSidebar from './components/SessionSidebar.vue'
import ComplianceCopilotPane from './components/ComplianceCopilotPane.vue'

const sidebarCollapsed = ref(false)
const copilotOpen = ref(false)
const COPILOT_WIDTH_KEY = 'fincp.copilotWidth'
const DEFAULT_COPILOT_WIDTH = 360
const MIN_COPILOT_WIDTH = 280
const MAX_COPILOT_WIDTH = 720
const MIN_CENTER_WIDTH = 380

function clampCopilotWidth(width: number): number {
  const sidebarW = sidebarCollapsed.value ? 0 : 280
  const maxByViewport = Math.max(MIN_COPILOT_WIDTH, window.innerWidth - sidebarW - MIN_CENTER_WIDTH)
  return Math.round(Math.min(Math.max(width, MIN_COPILOT_WIDTH), Math.min(MAX_COPILOT_WIDTH, maxByViewport)))
}

function loadCopilotWidth(): number {
  try {
    const saved = Number(window.localStorage.getItem(COPILOT_WIDTH_KEY))
    if (Number.isFinite(saved) && saved >= MIN_COPILOT_WIDTH) return clampCopilotWidth(saved)
  } catch {
    // ignore storage errors
  }
  return DEFAULT_COPILOT_WIDTH
}

const copilotWidth = ref(loadCopilotWidth())
const resizingCopilot = ref(false)
let resizeStartX = 0
let resizeStartWidth = DEFAULT_COPILOT_WIDTH

function onCopilotResize(e: PointerEvent) {
  if (!resizingCopilot.value) return
  const delta = resizeStartX - e.clientX
  copilotWidth.value = clampCopilotWidth(resizeStartWidth + delta)
}

function stopCopilotResize() {
  if (!resizingCopilot.value) return
  resizingCopilot.value = false
  window.removeEventListener('pointermove', onCopilotResize)
  window.removeEventListener('pointerup', stopCopilotResize)
  window.removeEventListener('pointercancel', stopCopilotResize)
  document.body.style.cursor = ''
  document.body.style.userSelect = ''
  try {
    window.localStorage.setItem(COPILOT_WIDTH_KEY, String(copilotWidth.value))
  } catch {
    // ignore storage errors
  }
}

function startCopilotResize(e: PointerEvent) {
  if (e.button !== 0) return
  e.preventDefault()
  resizingCopilot.value = true
  resizeStartX = e.clientX
  resizeStartWidth = copilotWidth.value
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
  window.addEventListener('pointermove', onCopilotResize)
  window.addEventListener('pointerup', stopCopilotResize)
  window.addEventListener('pointercancel', stopCopilotResize)
}

function resetCopilotWidth() {
  copilotWidth.value = clampCopilotWidth(DEFAULT_COPILOT_WIDTH)
  try {
    window.localStorage.setItem(COPILOT_WIDTH_KEY, String(copilotWidth.value))
  } catch {
    // ignore storage errors
  }
}

function handleWindowResize() {
  copilotWidth.value = clampCopilotWidth(copilotWidth.value)
}

watch(sidebarCollapsed, () => {
  copilotWidth.value = clampCopilotWidth(copilotWidth.value)
})

const folderName = ref('日常送审收件夹')
const folderSessions = ref<SessionMeta[]>([])
const sessions = ref<SessionMeta[]>([])
const copilotFocusedFindingId = ref<string | null>(null)
const copilotRef = ref<InstanceType<typeof ComplianceCopilotPane> | null>(null)
let sessionListSeq = 0
let pendingImportedSession: ExecutionBundleResponse | null = null

const bootstrap = ref<BootstrapResponse | null>(null)
const bundle = ref<ExecutionBundleResponse | null>(null)
const auditing = ref(false)
const currentExecutionId = computed(() => bundle.value?.execution.execution_id ?? null)
const activeFindingId = ref<string | null>(null)
const submittingFindingId = ref<string | null>(null)

const showKbDrawer = ref(false)
const showPasteModal = ref(false)
const showOpinionModal = ref(false)
const opinionLoading = ref(false)

const docPaneRef = ref<InstanceType<typeof DocumentHighlightPane> | null>(null)
const findingPaneRef = ref<InstanceType<typeof FindingReviewPane> | null>(null)

const pasteForm = reactive({
  title: '关于个人消费贷营销推文的消保送审件',
  applicant_dept: '总行零售信贷部',
  channel_desc: '手机银行 App / 微信公众号推文',
  raw_text: '',
})

const activeKbSnapshot = computed(() => bundle.value?.kb_snapshot || bootstrap.value?.kb_snapshot || null)

const pendingCount = computed(() =>
  (bundle.value?.findings || []).filter((f) => f.human_decision === 'pending').length,
)

const confirmedCount = computed(() =>
  (bundle.value?.findings || []).filter(
    (f) => f.human_decision === 'accepted' || f.human_decision === 'edited',
  ).length,
)

onMounted(async () => {
  window.addEventListener('resize', handleWindowResize)
  const initialSeq = getCurrentSeq()
  const [bootstrapResult, sessionResult] = await Promise.allSettled([fetchBootstrap(), refreshSessions()])
  if (bootstrapResult.status === 'fulfilled') bootstrap.value = bootstrapResult.value
  else ElMessage.error('初始化策略包失败')
  if (sessionResult.status !== 'fulfilled' || !sessionResult.value || initialSeq !== getCurrentSeq()) return
  const previous = sessions.value.find(session => session.business_status !== 'auditing')
  if (previous) await loadSession(previous.execution_id)
  else if (bootstrap.value?.preset_samples[0]) await runPresetSample(bootstrap.value.preset_samples[0])
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleWindowResize)
  stopCopilotResize()
})

async function refreshSessions() {
  const seq = ++sessionListSeq
  try {
    const result = await fetchSessions()
    if (seq === sessionListSeq) sessions.value = result.sessions
  } catch (error) {
    if (seq === sessionListSeq) ElMessage.error(error instanceof Error ? error.message : '载入会话列表失败')
    return false
  }
  return true
}

function showBundle(result: ExecutionBundleResponse) {
  bundle.value = result
  activeFindingId.value = result.findings[0]?.finding_id ?? null
  copilotFocusedFindingId.value = null
  showOpinionModal.value = false
}

async function loadSession(id: string) {
  if (auditing.value || currentExecutionId.value === id) return
  const seq = nextRequestSeq()
  auditing.value = true
  try {
    const result = await fetchExecutionBundle(id)
    if (seq === getCurrentSeq()) showBundle(result)
  } catch (error) {
    if (seq === getCurrentSeq()) ElMessage.error(error instanceof Error ? error.message : '载入送审会话失败')
  } finally {
    if (seq === getCurrentSeq()) auditing.value = false
  }
}

function handleImported(result: ExecutionBundleResponse, first: boolean) {
  if (first) {
    if (auditing.value) pendingImportedSession = result
    else {
      nextRequestSeq()
      showBundle(result)
    }
  }
  void refreshSessions()
}

watch(auditing, locked => {
  if (locked || !pendingImportedSession) return
  const result = pendingImportedSession
  pendingImportedSession = null
  nextRequestSeq()
  showBundle(result)
})

async function runPresetSample(sample: PresetSample) {
  const mySeq = nextRequestSeq()
  auditing.value = true
  try {
    const res = await submitTextAudit({
      title: sample.title,
      applicant_dept: sample.applicant_dept,
      channel_desc: sample.channel_desc,
      source_type: 'preset_sample',
      preset_sample_code: sample.sample_code,
      raw_text: sample.raw_text,
    })
    if (mySeq !== getCurrentSeq()) return
    showBundle(res)
    void refreshSessions()
  } catch (err: any) {
    if (mySeq === getCurrentSeq()) {
      ElMessage.error(err?.message || '送审件审查失败')
    }
  } finally {
    if (mySeq === getCurrentSeq()) {
      auditing.value = false
    }
  }
}

async function submitPastedText() {
  const mySeq = nextRequestSeq()
  auditing.value = true
  try {
    const res = await submitTextAudit({
      title: pasteForm.title || '登记送审营销文案',
      applicant_dept: pasteForm.applicant_dept,
      channel_desc: pasteForm.channel_desc,
      source_type: 'paste',
      raw_text: pasteForm.raw_text,
    })
    if (mySeq !== getCurrentSeq()) return
    showBundle(res)
    void refreshSessions()
    showPasteModal.value = false
    ElMessage.success('送审文本合规初审完成')
  } catch (err: any) {
    if (mySeq === getCurrentSeq()) {
      ElMessage.error(err?.message || '提交审查失败')
    }
  } finally {
    if (mySeq === getCurrentSeq()) {
      auditing.value = false
    }
  }
}

// P1-2 Fix: Coordinate independent container scrolls & notify when span is unanchored/overlapped
async function selectFinding(findingId: string) {
  if (auditing.value) return
  activeFindingId.value = findingId
  await nextTick()
  const [highlighted] = await Promise.all([
    docPaneRef.value?.revealFinding(findingId),
    findingPaneRef.value?.revealCard(findingId),
  ])
  if (!highlighted) ElMessage.info('该发现项原文区间存在重叠或未独立锚定，请结合上方原文人工通览')
}

function selectFromCard(findingId: string) {
  copilotFocusedFindingId.value = findingId
  void selectFinding(findingId)
}

function anchorCopilot(findingId: string) {
  selectFromCard(findingId)
  copilotOpen.value = true
  void nextTick(() => copilotRef.value?.focusInput())
}

function handleFillDraft(findingId: string, text: string) {
  if (auditing.value) return
  activeFindingId.value = findingId
  void findingPaneRef.value?.openEditorWithDraft(findingId, text)
}

async function handleAdjudicate(
  finding: AuditFinding,
  payload: {
    decision: HumanDecision
    human_final_fix?: string | null
    reject_reason_tag?: RejectReasonTag | null
    human_note?: string | null
  },
) {
  if (!bundle.value || auditing.value) return
  const targetExecId = bundle.value.execution.execution_id
  const snapSeq = getCurrentSeq()
  submittingFindingId.value = finding.finding_id
  try {
    const res = await patchFindingDecision(finding.finding_id, {
      ...payload,
      expected_version: finding.decision_version,
    })
    void refreshSessions()
    // P0-3 Fix: Discard response if user switched to another submission mid-flight
    if (snapSeq !== getCurrentSeq() || bundle.value?.execution.execution_id !== targetExecId) {
      return
    }
    const idx = bundle.value.findings.findIndex((x) => x.finding_id === finding.finding_id)
    if (idx !== -1) {
      bundle.value.findings[idx] = res.finding
    }
    if (payload.decision === 'edited') {
      findingPaneRef.value?.closeSavedEditor(finding.finding_id, payload.human_final_fix)
    }
    advanceToNextPending(finding.finding_id, targetExecId)
    if (res.opinion_invalidated && bundle.value.opinion) {
      bundle.value.opinion.is_invalidated = true
      bundle.value.opinion.invalidation_reason = '审查员已更新裁决状态，原意见书版本已归档失效'
      ElMessage.warning('裁决状态已变更，原意见书版本已归档失效，请重新生成新版本')
    }
  } catch (err: any) {
    if (snapSeq !== getCurrentSeq() || bundle.value?.execution.execution_id !== targetExecId) {
      return
    }
    if (err?.status === 409) {
      ElMessage.error('检测到并发版本冲突，正在同步最新裁决状态...')
      const refreshed = await fetchExecutionBundle(targetExecId)
      if (snapSeq === getCurrentSeq() && bundle.value?.execution.execution_id === targetExecId) {
        bundle.value = refreshed
      }
    } else {
      ElMessage.error(err?.message || '保存裁决失败')
    }
  } finally {
    if (submittingFindingId.value === finding.finding_id) {
      submittingFindingId.value = null
    }
  }
}

// After a decision, move the reviewer to the next pending finding (keeps the one-at-a-time flow).
function advanceToNextPending(fromId: string, execId: string) {
  window.setTimeout(() => {
    const list = bundle.value?.findings
    if (!list || bundle.value?.execution.execution_id !== execId || activeFindingId.value !== fromId) return
    const start = list.findIndex(f => f.finding_id === fromId)
    const ordered = [...list.slice(start + 1), ...list.slice(0, Math.max(start, 0))]
    const next = ordered.find(f => f.human_decision === 'pending')
    if (next) void selectFinding(next.finding_id)
  }, 350)
}

// Business Flaw #3.1 Fix: Block modal/preview generation completely when pendingCount > 0
async function openOpinionDialog() {
  if (!bundle.value || auditing.value) return
  if (pendingCount.value > 0) {
    ElMessage.warning(`尚有 ${pendingCount.value} 项审查发现未完成人工裁决，全部裁决完毕后方可生成或预览意见书`)
    return
  }
  showOpinionModal.value = true
  // Only auto-create initial draft if no opinion exists yet (never touch active dispatched or invalidated opinion automatically)
  if (!bundle.value.opinion) {
    await handleGenerateOpinion({
      rectification_deadline: bootstrap.value?.scene.default_rectification_deadline || '3 个工作日',
      override_conclusion: null,
      finalize_signoff: false,
    })
  }
}

async function handleGenerateOpinion(payload: {
  rectification_deadline: string
  override_conclusion: OpinionConclusion | null
  finalize_signoff: boolean
}) {
  if (!bundle.value || auditing.value || pendingCount.value > 0 || opinionLoading.value) return
  const targetExecId = bundle.value.execution.execution_id
  const snapSeq = getCurrentSeq()
  opinionLoading.value = true
  try {
    const res = await buildOrSignOpinion(targetExecId, payload)
    if (snapSeq !== getCurrentSeq() || bundle.value?.execution.execution_id !== targetExecId) {
      return
    }
    bundle.value.opinion = res.opinion
    void refreshSessions()
    if (payload.finalize_signoff) {
      ElMessage.success(`《消保审查意见书》（${res.opinion.doc_no}）已正式签发并锁定只读`)
    }
  } catch (err: any) {
    ElMessage.error(err?.message || '生成意见书失败')
  } finally {
    opinionLoading.value = false
  }
}
</script>

<style scoped>
.app-shell { height: 100vh; display: flex; flex-direction: column; overflow: hidden; background: var(--bg-canvas); }
.main-stage { flex: 1; min-height: 0; display: grid; overflow: hidden; grid-template-columns: 280px minmax(0, 1fr) 6px var(--copilot-width, 360px); }
.main-stage.sidebar-collapsed { grid-template-columns: 0 minmax(0, 1fr) 6px var(--copilot-width, 360px); }
.main-stage.copilot-closed { grid-template-columns: 280px minmax(0, 1fr); }
.main-stage.sidebar-collapsed.copilot-closed { grid-template-columns: 0 minmax(0, 1fr); }
.sidebar-collapsed .center-col { grid-column: 2; }
.center-col { min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; border-left: 1px solid var(--border-hairline); background: var(--bg-canvas); padding: 12px; gap: 12px; }
.resize-handle { position: relative; cursor: col-resize; background: var(--bg-canvas); touch-action: none; }
.resize-handle::before { content: ''; position: absolute; inset: 0 2px; background: var(--border-hairline); width: 1px; margin: 0 auto; transition: background-color 150ms ease, width 150ms ease; }
.resize-handle:hover::before, .is-resizing .resize-handle::before { background: var(--accent-blue); width: 2px; }
.center-col :deep(.findings-box) { flex: 1; }
.is-locked { pointer-events: none; opacity: .55; }
.empty-stage { display: grid; flex: 1; place-items: center; color: var(--text-secondary); }
.dialog-grid { display: flex; gap: 12px; }
@media (max-width: 850px) {
  .app-shell { height: auto; min-height: 100vh; overflow: visible; }
  .main-stage, .main-stage.sidebar-collapsed { display: flex; flex-direction: column; overflow: visible; }
  .center-col { height: 640px; border-left: 0; }
  .resize-handle { display: none; }
  .main-stage :deep(.copilot) { min-height: 410px; max-height: 75vh; }
  .main-stage :deep(.sidebar) { max-height: 42vh; }
}
</style>
