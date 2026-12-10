<template>
  <div class="doc-box">
    <div class="box-header">
      <div class="doc-heading">
        <h2 class="box-title" :title="prettyQuotes(submission.title)">{{ prettyQuotes(submission.title) }}</h2>
        <el-popover :visible="!!metaOpen" placement="bottom-end" :width="340">
          <template #reference>
            <button type="button" class="meta-btn" :class="{ warn: missingCount > 0 }" aria-label="查看送审信息"
              :aria-expanded="!!metaOpen" @click="metaOpen = metaOpen ? null : true">
              <el-icon><Warning v-if="missingCount > 0" /><InfoFilled v-else /></el-icon>
              <span v-if="missingCount > 0">缺 {{ missingCount }} 项附件</span>
            </button>
          </template>
          <div class="meta-pop">
            <dl>
              <dt>申请部门</dt><dd>{{ submission.applicant_dept }}</dd>
              <dt>投放渠道</dt><dd>{{ submission.channel_desc }}</dd>
              <dt>收件附件</dt>
              <dd class="att-list">
                <span class="att ok"><el-icon><CircleCheckFilled /></el-icon>营销宣传正文</span>
                <span v-for="att in attachmentReceiptList" :key="att.code" class="att" :class="att.received ? 'ok' : 'miss'">
                  <el-icon><CircleCheckFilled v-if="att.received" /><WarningFilled v-else /></el-icon>
                  {{ att.name }}<small v-if="!att.received">未随附 · 涉条款项需补件核验</small>
                </span>
              </dd>
              <dt>高亮图例</dt>
              <dd class="legend">
                <span class="legend-entry"><i class="swatch swatch-red" />明确不合规</span>
                <span class="legend-entry"><i class="swatch swatch-blue" />依据不足</span>
                <span class="legend-entry"><i class="swatch swatch-gray" />已驳回</span>
              </dd>
            </dl>
          </div>
        </el-popover>
        <button type="button" class="collapse-toggle" :aria-expanded="!localCollapsed" @click="localCollapsed = !localCollapsed">
          <el-icon><ArrowUp v-if="!localCollapsed" /><ArrowDown v-else /></el-icon>
          {{ localCollapsed ? '展开原文' : '收起' }}
        </button>
      </div>
    </div>

    <!-- Unanchored OR Overlapping Span Notice (P0-1 & P0-2 fix) -->
    <div v-if="!localCollapsed && nonRenderedFindings.length > 0" class="unanchored-banner">
      {{ nonRenderedFindings.map((f) => f.display_code).join('、') }} 原文区间重叠或未精确定位，请对照下方发现项人工通览
    </div>

    <!-- Independent Internal Scroll Container -->
    <div v-show="!localCollapsed" ref="scrollContainerRef" class="doc-scroll scroll-box" :class="{ 'has-more': hasMore }" @scroll="updateHasMore">
      <div class="raw-prose">
        <template v-for="(seg, idx) in segmentedResult.segments" :key="idx">
          <span v-if="!seg.finding">{{ seg.text }}</span>
          <span
            v-else
            :id="`doc-hl-${seg.finding.finding_id}`"
            :data-code="seg.finding.display_code"
            class="hl-span"
            :class="[
              `hl-${seg.finding.finding_type}`,
              {
                'hl-rejected': seg.finding.human_decision === 'rejected',
                'hl-active': activeFindingId === seg.finding.finding_id,
              },
            ]"
            @click="$emit('select-finding', seg.finding.finding_id)"
          >{{ seg.text }}</span>
        </template>
      </div>

      <div v-if="execution.guardrail_summary && execution.guardrail_summary.length > 0" class="audit-log-section">
        <h3 class="log-heading">免责语境豁免与复核记录（{{ execution.guardrail_summary.length }}）</h3>
        <ul class="log-items">
          <li v-for="(ev, i) in execution.guardrail_summary" :key="i">
            <span
              class="status-pill"
              :class="ev.event_type === 'negation_suppressed' ? 'pill-green' : 'pill-blue'"
            >
              {{ ev.event_type === 'negation_suppressed' ? '免责语境豁免' : '合规复核' }}
            </span>
            <span class="log-text">{{ ev.summary }}</span>
          </li>
        </ul>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, CircleCheckFilled, InfoFilled, Warning, WarningFilled } from '@element-plus/icons-vue'
import type { AuditFinding, ExecutionBundleResponse, RequiredAttachmentSpec } from '../types/audit'
import { prettyQuotes } from '../utils/text'
import { useDismiss } from '../utils/useDismiss'

const props = defineProps<{
  collapsed?: boolean
  submission: ExecutionBundleResponse['submission']
  execution: ExecutionBundleResponse['execution']
  findings: AuditFinding[]
  requiredAttachments: RequiredAttachmentSpec[]
  activeFindingId: string | null
}>()

defineEmits<{
  (e: 'select-finding', findingId: string): void
}>()

const localCollapsed = ref(props.collapsed ?? false)

async function revealFinding(findingId: string): Promise<boolean> {
  localCollapsed.value = false
  await nextTick()
  return scrollToFinding(findingId)
}

const scrollContainerRef = ref<HTMLElement | null>(null)
const metaOpen = ref<true | null>(null)
useDismiss(metaOpen, '.meta-btn')
const hasMore = ref(false)

function updateHasMore() {
  const el = scrollContainerRef.value
  hasMore.value = !!el && el.scrollTop + el.clientHeight < el.scrollHeight - 4
}
onMounted(() => nextTick(updateHasMore))
watch(localCollapsed, () => nextTick(updateHasMore))

interface TextSegment {
  text: string
  finding: AuditFinding | null
}

/**
 * P0-1 Fix: Locate exact_quote in JS UTF-16 string coordinate space directly
 * instead of trusting Python Unicode code-point start_offset/end_offset.
 * Immune to emoji surrogate pairs (🎉🔥💰), CRLF, and multi-byte drift.
 */
function locateInJsString(raw: string, f: AuditFinding): [number, number] | null {
  if (!f.quote_verified) return null
  const q = f.exact_quote
  if (!q) return null
  let pos = -1
  const targetOcc = Math.max(0, f.occurrence_index ?? 0)
  for (let i = 0; i <= targetOcc; i++) {
    pos = raw.indexOf(q, i === 0 ? 0 : pos + q.length)
    if (pos < 0) return null
  }
  return [pos, pos + q.length]
}

const attachmentReceiptList = computed(() => {
  const receivedRoles = new Set(
    (props.submission.materials_meta || [])
      .filter((m) => m.effective_length >= 20)
      .map((m) => m.role),
  )
  return props.requiredAttachments.map((spec) => ({
    code: spec.code,
    name: spec.name,
    received: receivedRoles.has(spec.code) || (spec.code === 'product_contract' && props.submission.has_product_contract),
  }))
})

const missingCount = computed(() => attachmentReceiptList.value.filter(a => !a.received).length)

const segmentedResult = computed(() => {
  const raw = props.submission.raw_text || ''
  const len = raw.length
  const segments: TextSegment[] = []
  const nonRendered: AuditFinding[] = []
  const renderedIds = new Set<string>()

  if (!len) {
    return { segments, nonRendered: props.findings.slice(), renderedIds }
  }

  const located: Array<{ f: AuditFinding; start: number; end: number }> = []
  for (const f of props.findings) {
    const span = locateInJsString(raw, f)
    if (!span) {
      nonRendered.push(f)
    } else {
      located.push({ f, start: span[0], end: span[1] })
    }
  }

  located.sort((a, b) => a.start - b.start || b.end - a.end)

  let cursor = 0
  for (const item of located) {
    // P0-2 Fix: Any span completely inside OR partially overlapping an already rendered span
    // is NOT silently dropped or sliced into a half-quote; it is surfaced in nonRendered banner!
    if (item.start < cursor) {
      nonRendered.push(item.f)
      continue
    }
    if (item.start > cursor) {
      segments.push({ text: raw.slice(cursor, item.start), finding: null })
    }
    segments.push({ text: raw.slice(item.start, item.end), finding: item.f })
    renderedIds.add(item.f.finding_id)
    cursor = item.end
  }

  if (cursor < len) {
    segments.push({ text: raw.slice(cursor), finding: null })
  }

  return { segments, nonRendered, renderedIds }
})

const nonRenderedFindings = computed(() => segmentedResult.value.nonRendered)

// P1-2 Fix: Deterministic container scrollTop positioning without dead clicks
function scrollToFinding(findingId: string): boolean {
  const container = scrollContainerRef.value
  if (!container) return false
  if (!segmentedResult.value.renderedIds.has(findingId)) {
    container.scrollTop = 0
    return false
  }
  const el = document.getElementById(`doc-hl-${findingId}`)
  if (!el) {
    container.scrollTop = 0
    return false
  }
  const containerRect = container.getBoundingClientRect()
  const elRect = el.getBoundingClientRect()
  const targetTop = container.scrollTop + (elRect.top - containerRect.top) - container.clientHeight / 3
  container.scrollTo({ top: Math.max(0, targetTop), behavior: 'smooth' })
  return true
}

defineExpose({
  scrollToFinding,
  revealFinding,
})
</script>

<style scoped>
.doc-box {
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  height: auto;
  max-height: 34vh;
  flex: 0 0 auto;
  min-height: 0;
  overflow: hidden;
}

.box-header {
  flex-shrink: 0;
  padding: 12px 16px 12px 20px;
  border-bottom: 1px solid var(--border-hairline);
}

.box-title {
  margin: 0;
  font-size: var(--text-heading);
  font-weight: 600;
  color: var(--text-primary);
  flex: 1;
}

.meta-btn, .collapse-toggle {
  flex-shrink: 0; display: inline-flex; align-items: center; gap: 5px; height: 28px; padding: 0 8px;
  border: 0; border-radius: 6px; background: transparent; color: var(--text-muted); cursor: pointer; font-size: var(--text-sm);
}
.meta-btn:hover, .collapse-toggle:hover { background: var(--bg-hover); color: var(--text-primary); }
.meta-btn .el-icon { font-size: 16px; }
.meta-btn.warn { background: var(--tint-amber-bg); color: var(--tint-amber-text); }

.meta-pop { font-size: var(--text-sm); }
.meta-pop dl { display: grid; grid-template-columns: 64px 1fr; gap: 10px 12px; margin: 0; }
.meta-pop dt { color: var(--text-muted); }
.meta-pop dd { margin: 0; color: var(--text-primary); min-width: 0; }
.att-list { display: grid; gap: 6px; }
.att { display: flex; align-items: flex-start; gap: 6px; line-height: 1.45; flex-wrap: wrap; }
.att .el-icon { margin-top: 2px; }
.att.ok .el-icon { color: var(--tint-green-text); }
.att.miss { color: var(--tint-amber-text); }
.att small { flex-basis: 100%; padding-left: 20px; color: var(--text-muted); font-size: 12px; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 14px; }

.unanchored-banner {
  flex-shrink: 0;
  margin: 10px 20px 0;
  padding: 7px 12px;
  border-radius: 6px;
  background: var(--tint-amber-bg);
  border-left: 3px solid var(--tint-amber-border);
  color: var(--tint-amber-text);
  font-size: var(--text-sm);
}

.legend-entry {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
}

.swatch {
  width: 12px;
  height: 12px;
  border-radius: 3px;
  display: inline-block;
}

.swatch-red {
  background: rgba(220, 38, 38, 0.18);
  border-bottom: 2px solid rgba(220, 38, 38, 0.6);
}

.swatch-blue {
  background: rgba(37, 99, 235, 0.18);
  border-bottom: 2px solid rgba(37, 99, 235, 0.6);
}

.swatch-gray {
  background: var(--tint-gray-bg);
  border: 1px dashed var(--border-strong);
}

.doc-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 16px 20px;
}
.doc-scroll.has-more {
  -webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - 40px), transparent);
  mask-image: linear-gradient(to bottom, #000 calc(100% - 40px), transparent);
}

.raw-prose {
  font-size: var(--text-body);
  line-height: 1.9;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--text-primary);
}

.audit-log-section {
  margin-top: 20px;
  padding-top: 14px;
  border-top: 1px solid var(--border-hairline);
}

.log-heading {
  margin: 0 0 8px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-secondary);
}

.log-items {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.log-items li {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: var(--text-sm);
  line-height: 1.55;
  color: var(--text-secondary);
}

.log-text {
  flex: 1;
}

.doc-heading { display: flex; align-items: center; gap: 6px; }
.doc-heading h2 { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.collapse-toggle .el-icon { font-size: 14px; }
@media (max-width: 850px) {
  .meta-btn span { display: none; }
}
</style>
