<template>
  <el-dialog
    :model-value="visible"
    width="800px"
    top="4vh"
    title="《金融消费者权益保护审查意见书》核定与签发"
    @update:model-value="$emit('update:visible', $event)"
  >
    <!-- Banner 1: Post-signoff invalidation notice -->
    <div v-if="opinion && opinion.is_invalidated" class="notice-banner notice-red">
      原版本意见书（v{{ opinion.opinion_version_no }}）因后续裁决变更已归档失效。请点击「生成新版意见书草稿」另存为 v{{ opinion.opinion_version_no + 1 }}，并在正式签发前选择整单结论。
    </div>

    <!-- Banner 2: Read-only notice for active dispatched version (Business Flaw #3.4 fix) -->
    <div v-else-if="isDispatchedReadOnly" class="notice-banner notice-green">
      当前意见书（v{{ opinion?.opinion_version_no }}）已正式签发并锁定只读。如需调整，请先在工作台变更对应发现项裁决，系统将保留历史签发记录并另存新版本。
    </div>

    <!-- Editable Controls ONLY shown when NOT locked as active dispatched -->
    <div v-if="!isDispatchedReadOnly" class="opinion-toolbar">
      <div class="ctrl-group">
        <label>整改反馈时限：</label>
        <el-select v-model="deadlineInput" allow-create filterable size="small" style="width: 175px">
          <el-option value="3 个工作日" label="3 个工作日" />
          <el-option value="5 个工作日" label="5 个工作日" />
          <el-option value="上线投放前完成整改复审" label="上线投放前完成整改复审" />
        </el-select>
      </div>

      <div class="ctrl-group">
        <label>审查员核定结论（必选）：</label>
        <el-select
          v-model="selectedConclusion"
          size="small"
          placeholder="请显式选定整单结论"
          style="width: 270px"
        >
          <el-option
            value="approve"
            :label="confirmedCount > 0 ? '同意上线（存在已确认事项时不可选）' : '同意上线'"
            :disabled="confirmedCount > 0"
          />
          <el-option
            value="conditional_approve"
            label="有条件同意（落实修改/补齐依据后上线）"
          />
          <el-option value="return_for_revision" label="退回修改" />
        </el-select>
      </div>

      <el-button
        size="small"
        :loading="loading"
        @click="triggerBuild(false)"
      >
        {{ opinion && opinion.is_invalidated ? '生成新版意见书草稿' : '刷新草稿预览' }}
      </el-button>
    </div>

    <div v-if="opinion" class="document-sheet">
      <div class="sheet-head">
        <h2>金融消费者权益保护审查意见书</h2>
        <p v-if="publicDemo">演示样本 · 仅供体验</p>
        <div class="sheet-sub">
          <span>文书编号：{{ opinion.doc_no }}</span>
          <span>·</span>
          <span>版本：v{{ opinion.opinion_version_no }}（{{ opinion.version_tag }}）</span>
          <span>·</span>
          <span
            class="status-pill"
            :class="
              opinion.is_invalidated
                ? 'pill-red'
                : opinion.dispatch_status === 'dispatched'
                  ? 'pill-green'
                  : 'pill-gray'
            "
          >
            {{
              opinion.is_invalidated
                ? '历史版本已归档失效'
                : opinion.dispatch_status === 'dispatched'
                  ? '已正式签发（只读锁定）'
                  : '草稿待签发'
            }}
          </span>
        </div>
      </div>

      <table class="doc-table">
        <tbody>
          <tr>
            <th>主送申请部门</th>
            <td>{{ opinion.applicant_dept }}</td>
            <th>消保审查部门</th>
            <td>{{ opinion.review_dept }}</td>
          </tr>
          <tr>
            <th>送审材料名称</th>
            <td>{{ submissionTitle }}</td>
            <th>绑定策略版本</th>
            <td>{{ kbVersionTag }}</td>
          </tr>
          <tr>
            <th>审查结论</th>
            <td>
              <span class="status-pill" :class="conclusionPillClass(opinion.conclusion)">
                {{ conclusionLabel(opinion.conclusion) }}
              </span>
            </td>
            <th>整改反馈时限</th>
            <td>{{ opinion.rectification_deadline }}</td>
          </tr>
        </tbody>
      </table>

      <div class="doc-body">
        <h3>
          一、 经复核确认的整改与补充核验事项（共 {{ opinion.confirmed_items.length }} 项；原建议采纳 {{ opinion.accepted_count_at_issue }} 项、人工修订采纳 {{ opinion.edited_count_at_issue }} 项、人工驳回 {{ opinion.rejected_count_at_issue }} 项）
        </h3>

        <!-- Business Flaw #3.2 Fix: Explicitly distinguish the TWO zero-confirmed scenarios -->
        <div v-if="opinion.confirmed_items.length === 0" class="empty-items">
          <template v-if="opinion.zero_confirmed_mode === 'initially_clean'">
            <strong>【初审零异常复核说明】</strong>本次送审营销宣传文本经现行消保审查规则与法规语境初审未检出违反禁止性规定或缺失依据事项，经消保审查员复核无异议。
          </template>
          <template v-else>
            <strong>【人工复核全部驳回说明】</strong>本次送审系统初审提示 {{ opinion.rejected_count_at_issue }} 项合规关注点，均经消保审查员逐项复核并登记理由予以驳回（详见人工裁决审计台账），确认无须申请部门修改或补件事项。
          </template>
        </div>

        <div v-for="item in opinion.confirmed_items" :key="item.finding_id" class="doc-item">
          <div class="doc-item-head">
            <span class="doc-item-title">
              {{ item.item_no }}. [{{ item.display_code }}]
              {{ item.finding_type === 'needs_evidence' ? '补充底层合同/收费表核验' : '营销表述合规整改' }}
            </span>
            <span class="doc-item-source">
              {{ item.decision_source === 'edited' ? '来源：审查员人工编辑定稿' : '来源：原建议直接采纳' }}
            </span>
          </div>
          <div class="doc-row"><span class="row-label">涉及原句：</span>“{{ item.exact_quote }}”</div>
          <div class="doc-row"><span class="row-label">法规依据：</span>{{ item.legal_basis_label }}</div>
          <div class="doc-row"><span class="row-label">整改/补件要求：</span>{{ item.final_rectification_requirement }}</div>
        </div>
      </div>

      <div class="doc-footnote">
        <strong>二、 签发前版式显著性复核声明：</strong>{{ opinion.manual_check_reminder }}
      </div>

      <div v-if="opinion.dispatch_status === 'dispatched'" class="receipt-bar">
        签发回执：已于 {{ opinion.dispatched_at }} 正式下发至 {{ opinion.dispatched_target_depts.join('、') || opinion.applicant_dept }}
      </div>
    </div>

    <template #footer>
      <div class="modal-actions">
        <el-button @click="$emit('update:visible', false)">关闭</el-button>
        <el-button
          v-if="opinion && !opinion.is_invalidated"
          @click="exportMarkdown"
        >
          导出意见书 (.md)
        </el-button>
        <el-button
          v-if="!isDispatchedReadOnly"
          type="primary"
          :disabled="!selectedConclusion || (opinion !== null && opinion.is_invalidated)"
          :loading="loading"
          @click="triggerBuild(true)"
        >
          {{ !selectedConclusion ? '请先在上方选定审查结论' : '正式签发并下发至申请部门' }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { OpinionConclusion, OpinionDocument } from '../types/audit'

const props = defineProps<{
  visible: boolean
  opinion: OpinionDocument | null
  confirmedCount: number
  submissionTitle: string
  kbVersionTag: string
  defaultDeadline: string
  loading: boolean
  publicDemo?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:visible', val: boolean): void
  (
    e: 'generate',
    payload: {
      rectification_deadline: string
      override_conclusion: OpinionConclusion | null
      finalize_signoff: boolean
    },
  ): void
}>()

const deadlineInput = ref(props.defaultDeadline || '3 个工作日')
// Only the reviewer's choice in this dialog can authorize sign-off.
const selectedConclusion = ref<OpinionConclusion | ''>('')

const isDispatchedReadOnly = computed(
  () =>
    props.opinion !== null &&
    props.opinion.dispatch_status === 'dispatched' &&
    !props.opinion.is_invalidated,
)

watch(
  [() => props.visible, () => props.opinion, () => props.defaultDeadline],
  ([, op, defaultDeadline]) => {
    deadlineInput.value = op?.rectification_deadline || defaultDeadline || '3 个工作日'
  },
  { immediate: true },
)

watch(
  [() => props.visible, () => props.confirmedCount],
  ([visible, count]) => {
    if (!visible || (count > 0 && selectedConclusion.value === 'approve')) {
      selectedConclusion.value = ''
    }
  },
)

function conclusionLabel(c: OpinionConclusion): string {
  if (c === 'approve') return '同意上线'
  if (c === 'return_for_revision') return '退回修改'
  return '有条件同意（落实修改 / 补齐依据后上线）'
}

function conclusionPillClass(c: OpinionConclusion): string {
  if (c === 'approve') return 'pill-green'
  if (c === 'return_for_revision') return 'pill-red'
  return 'pill-blue'
}

function triggerBuild(finalizeSignoff: boolean) {
  if (finalizeSignoff && !selectedConclusion.value) {
    ElMessage.warning('正式签发前请显式选定并确认整单审查结论')
    return
  }
  if (selectedConclusion.value === 'approve' && props.confirmedCount > 0) {
    ElMessage.error('存在已确认的不合规或待补证事项，禁止选择“同意上线”')
    return
  }
  emit('generate', {
    rectification_deadline: deadlineInput.value,
    override_conclusion: selectedConclusion.value || null,
    finalize_signoff: finalizeSignoff,
  })
}

function exportMarkdown() {
  if (!props.opinion || props.opinion.is_invalidated) return
  const op = props.opinion
  const zeroExplanation =
    op.zero_confirmed_mode === 'initially_clean'
      ? '经现行消保审查规则与法规语境初审未检出异常事项，消保审查员复核无异议。'
      : `系统初审提示 ${op.rejected_count_at_issue} 项关注点，均经消保审查员逐项复核登记理由驳回，确认无须申请部门整改或补件事项。`

  const lines: string[] = [
    `# 金融消费者权益保护审查意见书`,
    ``,
    ...(props.publicDemo ? ['> 演示样本 · 仅供体验', ''] : []),
    `- **文书编号**：${op.doc_no}（版本：v${op.opinion_version_no} / ${op.version_tag}）`,
    `- **主送申请部门**：${op.applicant_dept}`,
    `- **消保审查部门**：${op.review_dept}`,
    `- **送审材料名称**：${props.submissionTitle}`,
    `- **绑定策略版本**：${props.kbVersionTag}`,
    `- **审查结论**：**${conclusionLabel(op.conclusion)}**`,
    `- **整改反馈时限**：${op.rectification_deadline}`,
    `- **签发状态**：${op.dispatch_status === 'dispatched' ? `已正式签发下发 (${op.dispatched_at})` : '草稿待签发'}`,
    ``,
    `## 一、 审查确认整改与补充核验事项（共 ${op.confirmed_items.length} 项）`,
    ``,
  ]
  if (op.confirmed_items.length === 0) {
    lines.push(zeroExplanation, ``)
  } else {
    for (const item of op.confirmed_items) {
      lines.push(
        `### ${item.item_no}. [${item.display_code}] ${item.finding_type === 'needs_evidence' ? '补充材料核验' : '营销表述合规整改'}（${item.decision_source === 'edited' ? '人工编辑定稿' : '原建议采纳'}）`,
        `- **涉及原句**：“${item.exact_quote}”`,
        `- **法规依据**：${item.legal_basis_label}`,
        `- **整改/补件要求**：${item.final_rectification_requirement}`,
        ``,
      )
    }
  }
  lines.push(`## 二、 复核声明`, ``, `> ${op.manual_check_reminder}`, ``)

  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${op.doc_no}.md`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.notice-banner {
  padding: 9px 14px;
  border-radius: 6px;
  font-size: var(--text-sm);
  line-height: 1.55;
  margin-bottom: 12px;
}

.notice-red {
  background: var(--tint-red-bg);
  border: 1px solid var(--tint-red-border);
  color: var(--tint-red-text);
}

.notice-green {
  background: var(--tint-green-bg);
  border: 1px solid var(--tint-green-border);
  color: var(--tint-green-text);
}

.opinion-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  background: var(--bg-canvas);
  border: 1px solid var(--border-hairline);
  border-radius: 6px;
  margin-bottom: 14px;
}

.ctrl-group {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.document-sheet {
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 18px 22px;
  background: var(--bg-surface);
  max-height: 58vh;
  overflow-y: auto;
}

.sheet-head {
  text-align: center;
  padding-bottom: 12px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--border-strong);
}

.sheet-head h2 {
  margin: 0 0 8px;
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
}

.sheet-sub {
  display: flex;
  justify-content: center;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.doc-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-sm);
  margin-bottom: 16px;
}

.doc-table th,
.doc-table td {
  border: 1px solid var(--border-hairline);
  padding: 8px 10px;
  text-align: left;
}

.doc-table th {
  background: var(--bg-canvas);
  color: var(--text-secondary);
  width: 18%;
  font-weight: 600;
}

.doc-body h3 {
  margin: 0 0 10px;
  font-size: var(--text-body);
  font-weight: 600;
}

.empty-items {
  padding: 12px;
  background: var(--bg-canvas);
  border-radius: 6px;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--text-secondary);
}

.doc-item {
  padding: 10px 0;
  border-bottom: 1px solid var(--border-hairline);
  font-size: var(--text-body);
  line-height: 1.65;
}

.doc-item:last-child {
  border-bottom: none;
}

.doc-item-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 4px;
}

.doc-item-title {
  font-weight: 600;
  color: var(--text-primary);
}

.doc-item-source {
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.row-label {
  color: var(--text-secondary);
  font-weight: 600;
}

.doc-footnote {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--border-hairline);
  font-size: var(--text-sm);
  color: var(--text-muted);
  line-height: 1.6;
}

.receipt-bar {
  margin-top: 12px;
  padding: 8px 12px;
  background: var(--tint-green-bg);
  border: 1px solid var(--tint-green-border);
  color: var(--tint-green-text);
  border-radius: 6px;
  font-size: var(--text-sm);
  text-align: center;
}

.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
