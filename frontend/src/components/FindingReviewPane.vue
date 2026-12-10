<template>
  <div class="findings-box" @keydown="onKey">
    <!-- Single Compact Header Bar -->
    <div class="box-header">
      <div class="header-left">
        <h2 class="box-title">审查发现</h2>
        <div v-if="findings.length" class="steps" role="tablist" aria-label="审查发现项">
          <button
            v-for="(f, i) in findings"
            :key="f.finding_id"
            type="button"
            role="tab"
            class="step"
            :class="[`step-${f.human_decision}`, { current: i === currentIndex }]"
            :aria-selected="i === currentIndex"
            :title="`${f.display_code} · ${findingTypeLabel(f.finding_type)} · ${decisionLabel(f.human_decision)}`"
            @click="$emit('select-finding', f.finding_id)"
          >
            <i class="step-dot" />{{ f.display_code }}
          </button>
        </div>
      </div>

      <div class="header-right">
        <span
          class="progress-text"
          :title="`采纳 ${counts.accepted} · 编辑 ${counts.edited} · 驳回 ${counts.rejected} · 待处理 ${counts.pending}`"
        >
          已裁决 <strong>{{ resolvedCount }}</strong>/{{ findings.length }}
        </span>
        <div v-if="findings.length > 1" class="pager-nav">
          <button type="button" class="nav-btn" aria-label="上一项" :disabled="currentIndex <= 0" @click="go(-1)">
            <el-icon><ArrowLeft /></el-icon>
          </button>
          <button type="button" class="nav-btn" aria-label="下一项" :disabled="currentIndex >= findings.length - 1" @click="go(1)">
            <el-icon><ArrowRight /></el-icon>
          </button>
        </div>
      </div>
    </div>

    <!-- Independent Internal Scroll Container -->
    <div ref="scrollContainerRef" class="findings-scroll scroll-box">
      <div v-if="findings.length === 0" class="clean-result">
        <span class="status-pill pill-green">初审未见异常</span>
        <h3>未检出违反禁止性规定或缺失合同依据事项</h3>
        <p>
          送审文本已完成消保合规规则与法规语境核查（免责及否定表述的自动豁免记录详见上方原文区）。您可点击右上角「出具审查意见书」确认审查结论。
        </p>
      </div>

      <article
        v-for="f in currentList"
        :id="`finding-card-${f.finding_id}`"
        :key="f.finding_id"
        class="finding-item"
        :class="{ 'item-rejected': f.human_decision === 'rejected' }"
      >
        <!-- Anchored Quote (Single subtle neutral quote surface) -->
        <section class="block">
          <h4 class="block-label">涉及原句</h4>
          <div v-if="f.quote_verified && f.start_offset >= 0" class="quote-box">
            <p class="quote-content">“{{ f.exact_quote }}”</p>
          </div>
          <div v-else class="quote-box quote-unanchored">
            <p>原文未精确定位，请人工通览。</p>
            <p class="sub">参考摘录：“{{ f.exact_quote || '无' }}”</p>
          </div>
        </section>

        <!-- Legal Basis & Expandable Clause -->
        <section class="block plain-block">
          <h4 class="block-label">
            法条依据
            <span class="block-links">
              <button v-if="f.clause_official_text" type="button" class="text-toggle-btn" @click="toggleClause(f.finding_id)">
                {{ expandedClauses[f.finding_id] ? '收起条文' : '查看条文' }}
              </button>
              <button v-if="f.penalty_warning_text" type="button" class="text-toggle-btn" @click="togglePenalty(f.finding_id)">
                {{ expandedPenalties[f.finding_id] ? '收起案例' : '同业处罚参考' }}
              </button>
            </span>
          </h4>
          <div class="plain-body">
            <p class="legal-title">{{ f.legal_basis_label }}</p>
            <p v-if="expandedClauses[f.finding_id] && f.clause_official_text" class="sub expanded">{{ f.clause_official_text }}</p>
            <p v-if="expandedPenalties[f.finding_id] && f.penalty_warning_text" class="sub expanded">{{ f.penalty_warning_text }}</p>
          </div>
        </section>

        <!-- Analysis -->
        <section class="block plain-block">
          <h4 class="block-label">风险说明</h4>
          <div class="plain-body">
            <p v-for="(line, i) in splitSentences(f.analysis)" :key="i">{{ line }}</p>
          </div>
        </section>

        <!-- Suggestion -->
        <section class="block plain-block">
          <h4 class="block-label">整改 / 补件建议 <span class="label-hint">初筛参考</span></h4>
          <div class="plain-body">
            <p v-for="(line, i) in splitSentences(f.suggested_fix)" :key="i">{{ line }}</p>
          </div>
        </section>

        <section v-if="f.human_decision === 'edited' && f.human_final_fix" class="block plain-block">
          <h4 class="block-label">审查员修订意见 <span class="label-hint">将写入意见书</span></h4>
          <div class="plain-body revised-body"><p>{{ f.human_final_fix }}</p></div>
        </section>

        <section v-if="f.human_decision === 'rejected'" class="block plain-block">
          <h4 class="block-label">人工驳回记录</h4>
          <div class="plain-body muted-body"><p>{{ f.human_note || '经人工复核判定不构成违规，不纳入意见书' }}</p></div>
        </section>

        <!-- Inline Edit Panel with Dual-AI Draft Version Switcher -->
        <div v-if="editingId === f.finding_id" class="inline-form" @click.stop>
          <div class="draft-version-bar">
            <div class="draft-source-info">
              <span class="form-caption">修订意见草稿（保存后写入意见书）</span>
              <span class="status-pill" :class="draftSourcePillClass">{{ draftSourceLabel }}</span>
            </div>
            <div class="version-pills">
              <button
                type="button"
                class="ver-btn"
                :class="{ active: draftSource === 'initial' }"
                @click="applyDraftVersion('initial', f.suggested_fix)"
              >
                初筛原建议
              </button>
              <button
                v-if="copilotDrafts[f.finding_id]"
                type="button"
                class="ver-btn"
                :class="{ active: draftSource === 'copilot' }"
                @click="applyDraftVersion('copilot', copilotDrafts[f.finding_id])"
              >
                研判助手改写
              </button>
              <button
                v-if="f.human_decision === 'edited' && f.human_final_fix"
                type="button"
                class="ver-btn"
                :class="{ active: draftSource === 'saved' }"
                @click="applyDraftVersion('saved', f.human_final_fix)"
              >
                已定稿 v{{ f.decision_version }}
              </button>
            </div>
          </div>
          <el-input
            v-model="editDraftText"
            type="textarea"
            :rows="3"
            placeholder="请核对并修订最终审查要求文本"
            @input="draftSource = 'manual'"
          />
          <div class="form-btns">
            <el-button size="small" @click="editingId = null">取消</el-button>
            <el-button
              size="small"
              type="primary"
              :loading="submittingId === f.finding_id"
              @click="submitEdit(f)"
            >
              保存并采纳
            </el-button>
          </div>
        </div>

        <!-- Inline Reject Panel (Business Flaw #2 Fix: NO pre-selected default reason!) -->
        <div v-if="rejectingId === f.finding_id" class="inline-form" @click.stop>
          <div class="form-caption">请主动选择驳回原因分类（必填，该项将被过滤不入意见书）：</div>
          <div class="reject-row">
            <el-select
              v-model="rejectReason"
              size="small"
              placeholder="请选择驳回原因（必选）"
              style="width: 220px"
            >
              <el-option value="negation_exempt" label="否定或免责风险提示语境" />
              <el-option value="clause_mismatch" label="引用法条不适用该表述" />
              <el-option value="missing_context" label="线下已核对产品合同一致" />
              <el-option value="over_strict" label="审查口径过严" />
              <el-option value="duplicate" label="与其他发现项合并整改" />
              <el-option value="other" label="其他原因" />
            </el-select>
            <el-input
              v-model="rejectNote"
              size="small"
              placeholder="补充复核说明（选填）"
              style="flex: 1"
            />
          </div>
          <div class="form-btns">
            <el-button size="small" @click="rejectingId = null">取消</el-button>
            <el-button
              size="small"
              type="primary"
              plain
              :disabled="!rejectReason"
              :loading="submittingId === f.finding_id"
              @click="submitReject(f)"
            >
              确认驳回
            </el-button>
          </div>
        </div>

      </article>
    </div>

    <!-- Sticky action row for the current finding -->
    <div v-if="current" class="action-bar">
      <button
        type="button"
        class="act-btn act-primary"
        :class="{ 'act-accepted': current.human_decision === 'accepted' }"
        :disabled="submittingId === current.finding_id"
        @click="directAccept(current)"
      >
        采纳原建议
      </button>
      <button
        type="button"
        class="act-btn"
        :class="{ 'act-edited': current.human_decision === 'edited' }"
        :disabled="submittingId === current.finding_id"
        @click="openEditor(current)"
      >
        编辑后采纳
      </button>
      <button
        type="button"
        class="act-btn"
        :class="{ 'act-rejected': current.human_decision === 'rejected' }"
        :disabled="submittingId === current.finding_id"
        @click="openReject(current)"
      >
        驳回误报
      </button>
      <button type="button" class="act-btn act-copilot" @click="$emit('copilot-anchor', current.finding_id)">
        ✦ AI 协同研判
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import type { AuditFinding, FindingType, HumanDecision, RejectReasonTag } from '../types/audit'

const props = defineProps<{
  findings: AuditFinding[]
  activeFindingId: string | null
  submittingId: string | null
}>()

const emit = defineEmits<{
  (e: 'copilot-anchor', findingId: string): void
  (e: 'select-finding', findingId: string): void
  (
    e: 'adjudicate',
    finding: AuditFinding,
    payload: {
      decision: HumanDecision
      human_final_fix?: string | null
      reject_reason_tag?: RejectReasonTag | null
      human_note?: string | null
    },
  ): void
}>()

type DraftSource = 'initial' | 'copilot' | 'saved' | 'manual'

const scrollContainerRef = ref<HTMLElement | null>(null)
const expandedClauses = reactive<Record<string, boolean>>({})
const expandedPenalties = reactive<Record<string, boolean>>({})
const copilotDrafts = reactive<Record<string, string>>({})
const editingId = ref<string | null>(null)
const editDraftText = ref('')
const draftSource = ref<DraftSource>('initial')
const rejectingId = ref<string | null>(null)
// Business Flaw #2 Fix: Never default to 'negation_exempt'; require explicit human selection!
const rejectReason = ref<RejectReasonTag | ''>('')
const rejectNote = ref('')

const draftSourceLabel = computed(() => {
  if (draftSource.value === 'copilot') return '来源：研判助手改写（待确认）'
  if (draftSource.value === 'saved') return '来源：审查员已定稿'
  if (draftSource.value === 'manual') return '来源：人工编辑中'
  return '来源：初筛原建议'
})

const draftSourcePillClass = computed(() => {
  if (draftSource.value === 'copilot') return 'pill-blue'
  if (draftSource.value === 'saved') return 'pill-green'
  return 'pill-gray'
})

function applyDraftVersion(source: DraftSource, text: string) {
  draftSource.value = source
  editDraftText.value = text
}

const counts = computed(() => {
  const c = { pending: 0, accepted: 0, edited: 0, rejected: 0 }
  for (const f of props.findings) {
    c[f.human_decision] = (c[f.human_decision] || 0) + 1
  }
  return c
})

const resolvedCount = computed(
  () => counts.value.accepted + counts.value.edited + counts.value.rejected,
)

const currentIndex = computed(() => {
  const i = props.findings.findIndex(f => f.finding_id === props.activeFindingId)
  return i >= 0 ? i : 0
})
const current = computed<AuditFinding | null>(() => props.findings[currentIndex.value] ?? null)
const currentList = computed(() => (current.value ? [current.value] : []))

function go(step: number) {
  const target = props.findings[currentIndex.value + step]
  if (target) emit('select-finding', target.finding_id)
}

function onKey(e: KeyboardEvent) {
  const el = e.target as HTMLElement
  if (el.closest('textarea, input, [contenteditable="true"], .el-select')) return
  if (e.key === 'ArrowLeft') { e.preventDefault(); go(-1) }
  else if (e.key === 'ArrowRight') { e.preventDefault(); go(1) }
}

function splitSentences(text: string | null | undefined): string[] {
  if (!text) return []
  const parts = text.split(/(?<=[。；！？])/).map(s => s.trim()).filter(Boolean)
  return parts.length ? parts : [text]
}

function toggleClause(id: string) {
  expandedClauses[id] = !expandedClauses[id]
}

function togglePenalty(id: string) {
  expandedPenalties[id] = !expandedPenalties[id]
}

function findingTypeLabel(t: FindingType): string {
  if (t === 'non_compliant') return '明确不合规'
  if (t === 'needs_evidence') return '依据不足 · 需补合同核验'
  return '待人工核定依据'
}

function decisionLabel(d: HumanDecision): string {
  if (d === 'accepted') return '原建议已采纳'
  if (d === 'edited') return '人工编辑采纳'
  if (d === 'rejected') return '人工已驳回'
  return '待人工裁决'
}

// Business Flaw #2 Fix: Plain 'accepted' carries NO custom text; backend strictly takes AI original suggested_fix.
function directAccept(f: AuditFinding) {
  editingId.value = null
  rejectingId.value = null
  emit('adjudicate', f, {
    decision: 'accepted',
  })
}

function openEditor(f: AuditFinding) {
  rejectingId.value = null
  editingId.value = f.finding_id
  if (f.human_decision === 'edited' && f.human_final_fix) {
    editDraftText.value = f.human_final_fix
    draftSource.value = 'saved'
  } else {
    editDraftText.value = f.suggested_fix
    draftSource.value = 'initial'
  }
}

function submitEdit(f: AuditFinding) {
  const cleaned = editDraftText.value.trim()
  if (!cleaned) {
    ElMessage.warning('编辑后采纳的意见内容不能为空')
    return
  }
  emit('adjudicate', f, {
    decision: 'edited',
    human_final_fix: cleaned,
  })
}

function closeSavedEditor(findingId: string, savedText: string | null | undefined) {
  if (editingId.value === findingId && editDraftText.value.trim() === savedText) editingId.value = null
}

function openReject(f: AuditFinding) {
  editingId.value = null
  rejectingId.value = f.finding_id
  rejectReason.value = ''
  rejectNote.value = ''
}

function submitReject(f: AuditFinding) {
  if (!rejectReason.value) {
    ElMessage.warning('请主动选择驳回原因分类')
    return
  }
  const reasonLabels: Record<RejectReasonTag, string> = {
    negation_exempt: '否定或免责风险提示语境',
    clause_mismatch: '引用法条不适用该表述',
    missing_context: '线下已核对产品合同一致',
    over_strict: '审查口径过严',
    duplicate: '与其他发现项合并整改',
    other: '其他原因',
  }
  const notePrefix = `[${reasonLabels[rejectReason.value]}]`
  const detail = rejectNote.value.trim()
  emit('adjudicate', f, {
    decision: 'rejected',
    reject_reason_tag: rejectReason.value,
    human_note: detail ? `${notePrefix} ${detail}` : notePrefix,
  })
  rejectingId.value = null
}

function scrollToCard(_findingId: string) {
  const container = scrollContainerRef.value
  if (!container) return
  // Only one finding is shown at a time: reset the reading position to its top.
  container.scrollTo({ top: 0 })
}

async function openEditorWithDraft(findingId: string, text: string) {
  const finding = props.findings.find(item => item.finding_id === findingId)
  if (!finding) return
  copilotDrafts[findingId] = text
  openEditor(finding)
  editDraftText.value = text
  draftSource.value = 'copilot'
  await nextTick()
  scrollToCard(findingId)
  document.getElementById(`finding-card-${findingId}`)?.querySelector('textarea')?.focus({ preventScroll: true })
}

async function revealCard(findingId: string) {
  await nextTick()
  scrollToCard(findingId)
}

defineExpose({
  closeSavedEditor,
  openEditorWithDraft,
  revealCard,
  scrollToCard,
})
</script>

<style scoped>
.findings-box {
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.box-header {
  flex-shrink: 0;
  height: 48px;
  padding: 0 18px 0 20px;
  border-bottom: 1px solid var(--border-hairline);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  flex: 1;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.box-title {
  margin: 0;
  font-size: var(--text-heading);
  font-weight: 600;
  color: var(--text-primary);
  white-space: nowrap;
}

.progress-text {
  font-size: var(--text-sm);
  color: var(--text-muted);
  white-space: nowrap;
}
.progress-text strong { color: var(--text-primary); font-weight: 600; }

.pager-nav { display: inline-flex; align-items: center; gap: 2px; flex-shrink: 0; }
.nav-btn {
  width: 26px; height: 26px; flex-shrink: 0; display: grid; place-items: center;
  border: 0; border-radius: 6px; background: transparent;
  color: var(--text-secondary); cursor: pointer;
}
.nav-btn:hover:not(:disabled) { background: var(--bg-hover); color: var(--text-primary); }
.nav-btn:disabled { opacity: .35; cursor: not-allowed; }

.steps { display: flex; align-items: center; gap: 4px; min-width: 0; overflow-x: auto; scrollbar-width: none; }
.step {
  display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 10px;
  border: 0; border-radius: 6px; background: transparent;
  color: var(--text-muted); font-size: var(--text-sm); font-weight: 500; cursor: pointer; white-space: nowrap;
  transition: background-color 140ms ease, color 140ms ease;
}
.step:hover { background: var(--bg-hover); color: var(--text-primary); }
.step.current { background: var(--bg-subtle); color: var(--text-primary); font-weight: 600; }
.step-dot { width: 6px; height: 6px; border-radius: 50%; background: transparent; border: 1.5px solid var(--border-strong); }
.step-accepted .step-dot, .step-edited .step-dot { background: var(--tint-green-text); border-color: var(--tint-green-text); }
.step-rejected .step-dot { background: var(--text-muted); border-color: var(--text-muted); }

.findings-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 18px 22px 28px;
}

.clean-result { padding: 24px 4px; }
.clean-result h3 { margin: 10px 0 6px; font-size: var(--text-heading); font-weight: 600; }
.clean-result p { margin: 0; color: var(--text-secondary); line-height: 1.7; }

.finding-item { width: 100%; }
.item-rejected .plain-body,
.item-rejected .quote-box { opacity: .65; }

.block { margin-bottom: 16px; }
.plain-block {
  padding-top: 14px;
  border-top: 1px solid #f1f5f9;
}
.block-label {
  display: flex; align-items: baseline; gap: 8px;
  margin: 0 0 6px; font-size: 12px; font-weight: 600; color: var(--text-muted);
}
.label-hint { font-weight: 400; color: var(--text-muted); font-size: 12px; }
.block-links { margin-left: auto; display: inline-flex; gap: 14px; }

.quote-box {
  padding: 11px 14px;
  background: #f8fafc;
  border-left: 2px solid var(--border-strong);
  border-radius: 0 6px 6px 0;
  color: var(--text-primary);
}
.quote-unanchored {
  border-left-color: var(--tint-red-text);
}
.quote-box p { margin: 0; line-height: 1.7; }
.quote-content { font-size: 15px; font-weight: 500; }

.plain-body {
  font-size: var(--text-body);
  line-height: 1.75;
  color: var(--text-secondary);
}
.plain-body p { margin: 0; }
.plain-body p + p { margin-top: 6px; }
.legal-title { color: var(--text-primary); font-weight: 500; }
.revised-body { color: var(--text-primary); }
.muted-body { color: var(--text-muted); }
.sub { color: var(--text-muted); font-size: var(--text-sm); }
.expanded {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: 6px;
  background: #f8fafc;
  color: var(--text-secondary);
  white-space: pre-wrap;
}

.text-toggle-btn {
  border: none;
  background: transparent;
  color: var(--accent-blue);
  font-size: var(--text-sm);
  font-weight: 400;
  cursor: pointer;
  padding: 0;
}
.text-toggle-btn:hover { text-decoration: underline; }

.inline-form {
  margin-top: 4px;
  padding: 14px 16px;
  border: 1px solid var(--border-hairline);
  border-radius: 8px;
  background: var(--bg-canvas);
}
.draft-version-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}
.draft-source-info {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.draft-source-info .form-caption { margin-bottom: 0; }
.version-pills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: var(--bg-subtle);
  padding: 2px;
  border-radius: 6px;
}
.ver-btn {
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  padding: 3px 8px;
  border-radius: 5px;
  cursor: pointer;
}
.ver-btn:hover { color: var(--text-primary); }
.ver-btn.active {
  background: var(--bg-surface);
  color: var(--accent-blue);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(17, 24, 39, 0.08);
}
.form-caption { font-size: var(--text-sm); color: var(--text-secondary); margin-bottom: 8px; font-weight: 500; }
.reject-row { display: flex; gap: 8px; }
.form-btns { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; }

.action-bar {
  flex-shrink: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 20px;
  border-top: 1px solid var(--border-hairline);
  background: var(--bg-surface);
}

.act-btn {
  height: 32px;
  padding: 0 14px;
  border-radius: 8px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  cursor: pointer;
  transition: background-color 150ms cubic-bezier(0.22, 1, 0.36, 1), border-color 150ms cubic-bezier(0.22, 1, 0.36, 1), color 150ms cubic-bezier(0.22, 1, 0.36, 1);
}
.act-btn:hover:not(:disabled) { background: var(--bg-subtle); border-color: var(--border-strong); color: var(--text-primary); }
.act-btn:disabled { opacity: .5; cursor: not-allowed; }
.act-btn.act-primary { background: var(--accent-blue); border-color: var(--accent-blue); color: #fff; }
.act-btn.act-primary:hover:not(:disabled) { background: var(--accent-blue-hover); border-color: var(--accent-blue-hover); color: #fff; }
.act-btn.act-accepted { background: var(--tint-green-bg); border-color: var(--tint-green-border); color: var(--tint-green-text); font-weight: 600; }
.act-btn.act-accepted:hover:not(:disabled) { background: var(--tint-green-bg); color: var(--tint-green-text); }
.act-btn.act-edited { background: var(--tint-blue-bg); border-color: var(--tint-blue-border); color: var(--tint-blue-text); font-weight: 600; }
.act-btn.act-rejected { background: var(--tint-gray-bg); border-color: var(--tint-gray-border); color: var(--tint-gray-text); font-weight: 600; }
.act-copilot { margin-left: auto; color: var(--accent-blue); }
</style>
