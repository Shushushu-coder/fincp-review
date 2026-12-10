<template>
  <Teleport to="body">
    <Transition name="policy-fade">
      <div
        v-if="visible"
        class="policy-page"
        role="dialog"
        aria-modal="true"
        aria-label="系统设置"
      >
        <!-- Left Navigation Sidebar (System Settings Style) -->
        <aside class="policy-nav">
          <div class="nav-head">
            <button type="button" class="back-btn" @click="close">
              <el-icon><ArrowLeft /></el-icon>
              <span>返回审查工作台</span>
            </button>
            <h1 class="nav-title">设置</h1>
          </div>

          <nav class="nav-scroll scroll-box" aria-label="设置分类">
            <div v-for="group in navGroups" :key="group.title" class="nav-group">
              <div class="nav-group-title">{{ group.title }}</div>
              <button
                v-for="item in group.items"
                :key="item.id"
                type="button"
                class="nav-item"
                :class="{ active: activeSection === item.id }"
                @click="activeSection = item.id"
              >
                <el-icon class="nav-icon"><component :is="item.icon" /></el-icon>
                <span class="nav-label">{{ item.label }}</span>
                <span v-if="item.badge !== undefined" class="nav-badge">{{ item.badge }}</span>
              </button>
            </div>
          </nav>
        </aside>

        <!-- Right Detail Pane -->
        <main class="policy-main scroll-box">
          <div class="main-inner">
            <div class="main-topbar">
              <div class="main-heading">
                <h2>{{ currentNav.label }}</h2>
                <p>{{ currentNav.desc }}</p>
              </div>
              <button type="button" class="close-btn" aria-label="关闭策略包页面" @click="close">
                <el-icon><Close /></el-icon>
                <span>关闭</span>
              </button>
            </div>

            <!-- Section 0A: AI 服务接入 (v1 DeepSeek API) -->
            <section v-if="activeSection === 'ai_service'" class="detail-section">
              <div class="provider-banner">
                <div class="provider-left">
                  <div class="provider-icon">DS</div>
                  <div>
                    <div class="provider-name">DeepSeek API 服务</div>
                    <div class="row-desc">v1 接入官方或兼容 DeepSeek 协议的代理网关；密钥仅保存在本地后端，前端脱敏展示。</div>
                  </div>
                </div>
                <span class="status-pill" :class="aiState?.has_api_key ? 'pill-green' : 'pill-red'">
                  {{ aiState?.has_api_key ? '已配置密钥' : '未配置密钥' }}
                </span>
              </div>

              <div class="setting-row form-row">
                <div class="row-info">
                  <div class="row-label">API Key</div>
                  <div class="row-desc">
                    <template v-if="aiState?.has_api_key">
                      当前已保存密钥：<code>{{ aiState.api_key_masked }}</code>（留空直接保存则保持原密钥不变）
                    </template>
                    <template v-else>
                      请填写您的 DeepSeek API Key，保存后立即热更新生效，无需重启服务。
                    </template>
                  </div>
                </div>
                <div class="row-control">
                  <el-input
                    v-model="aiForm.api_key"
                    type="password"
                    show-password
                    clearable
                    :placeholder="aiState?.has_api_key ? '输入新 Key 以替换，留空保持不变' : 'sk-...'"
                  />
                </div>
              </div>

              <div class="setting-row form-row">
                <div class="row-info">
                  <div class="row-label">接口地址（Base URL）</div>
                  <div class="row-desc">默认官方地址 https://api.deepseek.com，也可填写行内代理或中转网关地址。</div>
                </div>
                <div class="row-control">
                  <el-input
                    v-model="aiForm.base_url"
                    clearable
                    placeholder="https://api.deepseek.com"
                  />
                </div>
              </div>

              <div class="setting-row form-row">
                <div class="row-info">
                  <div class="row-label">请求超时时间</div>
                  <div class="row-desc">单次智能初审或深度对抗研判的最大等待时长。</div>
                </div>
                <div class="row-control narrow-control">
                  <el-select v-model="aiForm.timeout_seconds" style="width: 100%">
                    <el-option :value="45" label="45 秒" />
                    <el-option :value="60" label="60 秒" />
                    <el-option :value="90" label="90 秒（推荐）" />
                    <el-option :value="120" label="120 秒" />
                  </el-select>
                </div>
              </div>

              <div v-if="testResult" class="test-feedback" :class="testResult.ok ? 'fb-ok' : 'fb-err'">
                <strong>{{ testResult.ok ? '连通性测试通过' : '连通性测试失败' }}：</strong>
                <span>{{ testResult.message }}</span>
              </div>

              <div class="action-footer">
                <el-button :loading="aiTesting" @click="handleTestAI">测试连接</el-button>
                <el-button type="primary" :loading="aiSaving" @click="handleSaveAI">保存并立即生效</el-button>
              </div>
            </section>

            <!-- Section 0B: AI 业务分配 (初筛 vs 独立对抗双轨) -->
            <section v-else-if="activeSection === 'ai_dispatch'" class="detail-section">
              <div v-if="aiForm.audit_model.trim() && aiForm.audit_model.trim() === aiForm.copilot_model.trim()" class="warn-banner">
                当前「消保初筛」与「独立对抗复核」选用了同一模型，建议区分配置以保证二线对抗复核的独立性。
              </div>

              <div class="setting-row form-row">
                <div class="row-info">
                  <div class="row-label">通道一 · 消保初筛分析（中间发现卡片）</div>
                  <div class="row-desc">负责快速通读送审文案、识别合规红线与缺证线索，建议选用响应快、结构化稳定的模型。</div>
                </div>
                <div class="row-control">
                  <el-select
                    v-model="aiForm.audit_model"
                    filterable
                    allow-create
                    default-first-option
                    style="width: 100%"
                  >
                    <el-option value="deepseek-chat" label="deepseek-chat（推荐 · 快速稳定）" />
                    <el-option value="deepseek-flash" label="deepseek-flash（轻量高速）" />
                    <el-option value="deepseek-reasoner" label="deepseek-reasoner（深度推理）" />
                  </el-select>
                </div>
              </div>

              <div class="setting-row form-row">
                <div class="row-info">
                  <div class="row-label">通道二 · 独立对抗复核（右侧研判助手）</div>
                  <div class="row-desc">以独立视角质询初筛结论、排查误报、起草整改措辞与跨件比对，建议与初筛选用不同模型。</div>
                </div>
                <div class="row-control">
                  <el-select
                    v-model="aiForm.copilot_model"
                    filterable
                    allow-create
                    default-first-option
                    style="width: 100%"
                  >
                    <el-option value="deepseek-reasoner" label="deepseek-reasoner（推荐 · 独立强推理）" />
                    <el-option value="deepseek-chat" label="deepseek-chat（标准对话）" />
                  </el-select>
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">独立通道异常时自动回退至初筛通道</div>
                  <div class="row-desc">当独立复核通道因限流或暂未开通不可用时，自动切换至通道一保障研判助手不中断。</div>
                </div>
                <div class="row-value">
                  <el-switch v-model="aiForm.allow_fallback" />
                </div>
              </div>

              <div class="action-footer">
                <el-button type="primary" :loading="aiSaving" @click="handleSaveAI">保存业务分配</el-button>
              </div>
            </section>

            <div v-else-if="!snapshot" class="empty-state">
              暂未加载到当前生效的审查策略包，请稍后重试。
            </div>

            <!-- Section 1: 基本信息与适用范围 -->
            <section v-else-if="activeSection === 'overview'" class="detail-section">
              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">当前生效版本</div>
                  <div class="row-desc">所有新建送审件与复核任务均自动采用此版本审查标准。</div>
                </div>
                <div class="row-value">
                  <span class="status-pill pill-blue">{{ snapshot.version_tag }}</span>
                  <span class="status-pill pill-green">{{ lifecycleLabel(snapshot.lifecycle_status) }}</span>
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">适用审查场景</div>
                  <div class="row-desc">当前策略包所覆盖的营销宣传业务类型与渠道。</div>
                </div>
                <div class="row-value text-val">
                  {{ scene?.scene_name || '银行自营渠道 · 个人消费贷网络营销宣传' }}
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">策略管理与发布部门</div>
                  <div class="row-desc">负责本套消保审查标准制定、修订及下发的主管部门。</div>
                </div>
                <div class="row-value text-val">
                  {{ snapshot.dispatched_by || '总行消费者权益保护部' }}
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">适用送审部门</div>
                  <div class="row-desc">须按本策略标准执行消保前置审查的业务申请部门。</div>
                </div>
                <div class="row-value tag-wrap">
                  <span v-for="dept in snapshot.target_departments" :key="dept" class="soft-tag">
                    {{ dept }}
                  </span>
                  <span v-if="!snapshot.target_departments?.length" class="text-muted">全行个人信贷及营销相关部门</span>
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">默认整改反馈时限</div>
                  <div class="row-desc">出具《消保审查意见书》时默认带入的整改回复期限，可按需调整。</div>
                </div>
                <div class="row-value text-val">
                  {{ scene?.default_rectification_deadline || '3 个工作日' }}
                </div>
              </div>

              <div v-if="scene?.required_attachments?.length" class="setting-block">
                <div class="row-label">核验随附材料清单</div>
                <div class="row-desc">
                  若宣传文案涉及息费减免、利率优惠、活动期限等合同承诺，须对照以下材料核验一致性；未随附时将提示「依据不足 · 需补合同核验」。
                </div>
                <div class="chip-grid">
                  <div v-for="att in scene.required_attachments" :key="att.code" class="att-card">
                    <el-icon class="att-icon"><DocumentChecked /></el-icon>
                    <span>{{ att.name }}</span>
                  </div>
                </div>
              </div>

              <div v-if="scene?.manual_check_notice" class="setting-block">
                <div class="row-label">人工复核提示口径</div>
                <div class="notice-card">{{ scene.manual_check_notice }}</div>
              </div>
            </section>

            <!-- Section 2: 重点审查规则 -->
            <section v-else-if="activeSection === 'rules'" class="detail-section">
              <div class="filter-bar">
                <button
                  type="button"
                  class="seg-btn"
                  :class="{ active: ruleFilter === 'all' }"
                  @click="ruleFilter = 'all'"
                >
                  全部规则 ({{ rulesList.length }})
                </button>
                <button
                  type="button"
                  class="seg-btn"
                  :class="{ active: ruleFilter === 'non_compliant' }"
                  @click="ruleFilter = 'non_compliant'"
                >
                  明确不合规红线 ({{ nonCompliantRuleCount }})
                </button>
                <button
                  type="button"
                  class="seg-btn"
                  :class="{ active: ruleFilter === 'needs_evidence' }"
                  @click="ruleFilter = 'needs_evidence'"
                >
                  需补件核验项 ({{ needsEvidenceRuleCount }})
                </button>
              </div>

              <div class="card-list">
                <article v-for="(r, idx) in filteredRules" :key="r.rule_id" class="info-card">
                  <div class="card-head">
                    <div class="card-title-wrap">
                      <span class="card-index">{{ String(idx + 1).padStart(2, '0') }}</span>
                      <h3 class="card-title">{{ r.rule_name }}</h3>
                    </div>
                    <span
                      class="status-pill"
                      :class="r.default_finding_type === 'non_compliant' ? 'pill-red' : 'pill-blue'"
                    >
                      {{ r.default_finding_type === 'non_compliant' ? '明确不合规红线' : '需补件核验' }}
                    </span>
                  </div>
                  <div class="card-meta">
                    <span>判定方式：{{ ruleCheckTypeLabel(r.default_finding_type) }}</span>
                    <span class="meta-sep">·</span>
                    <span>
                      对应法规：
                      <button
                        v-if="clauseMap.get(r.target_clause_id)"
                        type="button"
                        class="link-btn"
                        @click="jumpToClause(r.target_clause_id)"
                      >
                        {{ formatClauseTitle(clauseMap.get(r.target_clause_id)!) }}
                      </button>
                      <template v-else>{{ r.target_clause_id }}</template>
                    </span>
                  </div>
                </article>
              </div>
            </section>

            <!-- Section 3: 适用法规条款 -->
            <section v-else-if="activeSection === 'clauses'" class="detail-section">
              <div class="toolbar-row">
                <el-input
                  v-model="clauseKeyword"
                  placeholder="搜索法规名称、条文编号或正文关键词…"
                  clearable
                  class="search-input"
                />
                <span class="count-hint">
                  当前场景适用 {{ filteredClauses.length }} 条（法规库共收录 {{ snapshot.total_catalog_clause_count || clausesList.length }} 条）
                </span>
              </div>

              <div v-if="!filteredClauses.length" class="empty-state">
                未找到匹配「{{ clauseKeyword }}」的法规条文。
              </div>

              <div v-else class="card-list">
                <article
                  v-for="c in filteredClauses"
                  :id="`policy-clause-${c.clause_id}`"
                  :key="c.clause_id"
                  class="info-card clause-card"
                  :class="{ highlighted: highlightedClauseId === c.clause_id }"
                >
                  <div class="card-head">
                    <div class="card-title-wrap">
                      <h3 class="card-title">{{ c.doc_title }} {{ c.article_label }}</h3>
                      <span v-if="c.article_title" class="clause-subtitle">{{ c.article_title }}</span>
                    </div>
                    <span class="status-pill pill-green">现行有效</span>
                  </div>
                  <div class="card-meta">
                    <span>{{ c.doc_no }}</span>
                    <template v-if="c.issuer">
                      <span class="meta-sep">·</span>
                      <span>发文机关：{{ c.issuer }}</span>
                    </template>
                    <template v-if="c.effective_date">
                      <span class="meta-sep">·</span>
                      <span>施行日期：{{ c.effective_date }}</span>
                    </template>
                  </div>
                  <p class="clause-text">{{ c.official_text }}</p>
                </article>
              </div>
            </section>

            <!-- Section 4: 本次初审概况 -->
            <section v-else-if="activeSection === 'execution'" class="detail-section">
              <div v-if="!execution" class="empty-state">
                当前尚未打开任何送审件，请先在工作台选择一份送审材料后查看本次初审概况。
              </div>
              <template v-else>
                <div class="stat-grid">
                  <div class="stat-card">
                    <div class="stat-num">{{ execution.final_finding_count }}</div>
                    <div class="stat-label">最终检出待复核项</div>
                  </div>
                  <div class="stat-card">
                    <div class="stat-num">{{ execution.l2_signal_count }}</div>
                    <div class="stat-label">命中审查规则线索</div>
                  </div>
                  <div class="stat-card">
                    <div class="stat-num">{{ execution.l3_suppressed_count }}</div>
                    <div class="stat-label">自动豁免免责/否定表述</div>
                  </div>
                  <div class="stat-card">
                    <div class="stat-num">{{ (execution.latency_ms / 1000).toFixed(2) }}s</div>
                    <div class="stat-label">智能初审耗时</div>
                  </div>
                </div>

                <div class="setting-row">
                  <div class="row-info">
                    <div class="row-label">初审执行状态</div>
                    <div class="row-desc">系统已完成规则匹配、语境辨析与合规复核，结果待人工最终裁决。</div>
                  </div>
                  <div class="row-value">
                    <span class="status-pill" :class="execution.degraded_mode ? 'pill-red' : 'pill-green'">
                      {{ publicDemo ? (execution.response_model === 'demo-replay' ? '演示回放' : '规则初审') : (execution.degraded_mode ? '降级规则初审（建议重点人工复核）' : '全流程正常完成') }}
                    </span>
                  </div>
                </div>

                <div v-if="execution.guardrail_summary?.length" class="setting-block">
                  <div class="row-label">免责语境豁免与复核说明（{{ execution.guardrail_summary.length }}）</div>
                  <div class="row-desc">以下表述经语境复核确认属于风险提示、否定说明或已合规表达，已自动排除误报。</div>
                  <div class="card-list">
                    <div v-for="(ev, idx) in execution.guardrail_summary" :key="idx" class="info-card compact-card">
                      <span
                        class="status-pill"
                        :class="ev.event_type === 'negation_suppressed' ? 'pill-green' : 'pill-blue'"
                      >
                        {{ ev.event_type === 'negation_suppressed' ? '免责语境豁免' : '合规复核' }}
                      </span>
                      <span class="ev-text">{{ ev.summary }}</span>
                    </div>
                  </div>
                </div>
              </template>
            </section>

            <!-- Section 5: 版本与审计存证 -->
            <section v-else-if="activeSection === 'audit'" class="detail-section">
              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">下发依据 / 发文号</div>
                  <div class="row-desc">本版本审查策略的行内正式下发通知文号或标准基线。</div>
                </div>
                <div class="row-value text-val">
                  {{ snapshot.dispatch_notice_no || '行内现行消保审查基线' }}
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">发布时间</div>
                  <div class="row-desc">本策略版本生效并启用为默认审查口径的时间。</div>
                </div>
                <div class="row-value text-val">
                  {{ formatDateTime(snapshot.dispatched_at || snapshot.marked_at) }}
                </div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">审计留痕编号</div>
                  <div class="row-desc">供监管检查或内部合规审计调阅本版策略快照的唯一编号。</div>
                </div>
                <div class="row-value mono-val">{{ snapshot.snapshot_id }}</div>
              </div>

              <div class="setting-row">
                <div class="row-info">
                  <div class="row-label">防篡改存证校验码</div>
                  <div class="row-desc">用于核验策略条款与规则内容在签发审查意见书前后未被篡改。</div>
                </div>
                <div class="row-value mono-val hash-val">{{ snapshot.content_sha256 }}</div>
              </div>
            </section>
          </div>
        </main>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch, type Component } from 'vue'
import { ElMessage } from 'element-plus'
import {
  ArrowLeft,
  Close,
  Cpu,
  DataAnalysis,
  DocumentChecked,
  Lock,
  Notebook,
  Odometer,
  Reading,
  SetUp,
} from '@element-plus/icons-vue'
import { fetchAISettings, saveAISettings, testAISettings } from '../api/client'
import type {
  AISettingsPublic,
  AISettingsTestResult,
  BootstrapResponse,
  ExecutionBundleResponse,
  KbSnapshotMeta,
  RegulationClause,
} from '../types/audit'

type SectionId = 'ai_service' | 'ai_dispatch' | 'overview' | 'rules' | 'clauses' | 'execution' | 'audit'
interface NavItem {
  id: SectionId
  label: string
  desc: string
  icon: Component
  badge?: number
}
interface NavGroup {
  title: string
  items: NavItem[]
}

const props = defineProps<{
  visible: boolean
  snapshot: KbSnapshotMeta | null
  execution?: ExecutionBundleResponse['execution'] | null
  scene?: BootstrapResponse['scene'] | null
  publicDemo?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:visible', val: boolean): void
}>()

const activeSection = ref<SectionId>('ai_service')
const ruleFilter = ref<'all' | 'non_compliant' | 'needs_evidence'>('all')
const clauseKeyword = ref('')
const highlightedClauseId = ref<string | null>(null)

const aiState = ref<AISettingsPublic | null>(null)
const aiSaving = ref(false)
const aiTesting = ref(false)
const testResult = ref<AISettingsTestResult | null>(null)
const aiForm = reactive({
  provider: 'deepseek' as const,
  api_key: '',
  base_url: 'https://api.deepseek.com',
  audit_model: 'deepseek-chat',
  copilot_model: 'deepseek-reasoner',
  timeout_seconds: 90,
  allow_fallback: true,
})

async function loadAISettings() {
  try {
    const data = await fetchAISettings()
    aiState.value = data
    aiForm.api_key = ''
    aiForm.base_url = data.base_url || 'https://api.deepseek.com'
    aiForm.audit_model = data.audit_model || 'deepseek-chat'
    aiForm.copilot_model = data.copilot_model || 'deepseek-reasoner'
    aiForm.timeout_seconds = data.timeout_seconds || 90
    aiForm.allow_fallback = data.allow_fallback
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载 AI 配置失败')
  }
}

async function handleSaveAI() {
  const baseUrl = aiForm.base_url.trim().replace(/\/+$/, '')
  if (!/^https?:\/\//i.test(baseUrl)) {
    ElMessage.warning('接口地址必须以 http:// 或 https:// 开头')
    return
  }
  if (!aiForm.audit_model.trim() || !aiForm.copilot_model.trim()) {
    ElMessage.warning('初筛模型与独立复核模型名称均不能为空')
    return
  }
  aiSaving.value = true
  try {
    const updated = await saveAISettings({
      provider: 'deepseek',
      api_key: aiForm.api_key.trim() || null,
      base_url: baseUrl,
      audit_model: aiForm.audit_model.trim(),
      copilot_model: aiForm.copilot_model.trim(),
      timeout_seconds: aiForm.timeout_seconds,
      allow_fallback: aiForm.allow_fallback,
    })
    aiState.value = updated
    aiForm.api_key = ''
    aiForm.base_url = updated.base_url
    ElMessage.success('AI 配置已保存并立即热更新生效')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '保存 AI 配置失败')
  } finally {
    aiSaving.value = false
  }
}

async function handleTestAI() {
  const baseUrl = aiForm.base_url.trim().replace(/\/+$/, '')
  if (!/^https?:\/\//i.test(baseUrl)) {
    ElMessage.warning('接口地址必须以 http:// 或 https:// 开头')
    return
  }
  aiTesting.value = true
  testResult.value = null
  try {
    testResult.value = await testAISettings({
      api_key: aiForm.api_key.trim() || null,
      base_url: baseUrl,
      model: aiForm.audit_model.trim() || 'deepseek-chat',
      timeout_seconds: Math.min(aiForm.timeout_seconds, 30),
    })
  } catch (err) {
    testResult.value = {
      ok: false,
      latency_ms: 0,
      model: aiForm.audit_model,
      message: err instanceof Error ? err.message : '连通性测试失败',
    }
  } finally {
    aiTesting.value = false
  }
}

const rulesList = computed(() => props.snapshot?.active_rules ?? [])
const clausesList = computed(() => props.snapshot?.scoped_clauses ?? [])

const nonCompliantRuleCount = computed(
  () => rulesList.value.filter(r => r.default_finding_type === 'non_compliant').length,
)
const needsEvidenceRuleCount = computed(
  () => rulesList.value.filter(r => r.default_finding_type !== 'non_compliant').length,
)

const filteredRules = computed(() => {
  if (ruleFilter.value === 'all') return rulesList.value
  if (ruleFilter.value === 'non_compliant') {
    return rulesList.value.filter(r => r.default_finding_type === 'non_compliant')
  }
  return rulesList.value.filter(r => r.default_finding_type !== 'non_compliant')
})

const clauseMap = computed(() => {
  const map = new Map<string, RegulationClause>()
  for (const c of clausesList.value) map.set(c.clause_id, c)
  return map
})

const filteredClauses = computed(() => {
  const kw = clauseKeyword.value.trim().toLowerCase()
  if (!kw) return clausesList.value
  return clausesList.value.filter(c =>
    [c.doc_title, c.doc_no, c.article_label, c.article_title ?? '', c.issuer, c.official_text]
      .join(' ')
      .toLowerCase()
      .includes(kw),
  )
})

const navGroups = computed<NavGroup[]>(() => {
  const groups: NavGroup[] = [
  {
    title: 'AI 模型配置',
    items: [
      {
        id: 'ai_service',
        label: 'AI 服务接入',
        desc: '配置 DeepSeek API 密钥、接口地址与请求超时，支持在线测试连接并即时热更新生效。',
        icon: Cpu,
      },
      {
        id: 'ai_dispatch',
        label: 'AI 业务分配',
        desc: '分别指定「消保初筛」与「独立对抗复核」所用模型，保障二线研判独立性。',
        icon: SetUp,
      },
    ],
  },
  {
    title: '策略与标准',
    items: [
      {
        id: 'overview',
        label: '基本信息与适用范围',
        desc: '查看当前生效的消保审查策略版本、适用业务范围与核验随附材料要求。',
        icon: Odometer,
      },
      {
        id: 'rules',
        label: '重点审查规则',
        desc: '自动识别禁止性违规宣传与需补充合同核验的重点风险项。',
        icon: Notebook,
        badge: rulesList.value.length,
      },
      {
        id: 'clauses',
        label: '适用法规条款',
        desc: '当前个人消费贷营销宣传场景下适用的现行有效监管条文。',
        icon: Reading,
        badge: clausesList.value.length,
      },
      {
        id: 'execution',
        label: '本次初审概况',
        desc: '查看当前送审件的规则命中、免责语境豁免与初审复核摘要。',
        icon: DataAnalysis,
      },
    ],
  },
  {
    title: '合规留痕',
    items: [
      {
        id: 'audit',
        label: '版本与审计存证',
        desc: '供内部合规检查与监管审计核验的策略下发依据及防篡改存证信息。',
        icon: Lock,
      },
    ],
  },
  ]
  return props.publicDemo ? groups.slice(1) : groups
})

const currentNav = computed(() => {
  for (const group of navGroups.value) {
    const found = group.items.find(item => item.id === activeSection.value)
    if (found) return found
  }
  return navGroups.value[0].items[0]
})

function close() {
  emit('update:visible', false)
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && props.visible) close()
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))

watch(
  () => props.visible,
  open => {
    if (open) {
      highlightedClauseId.value = null
      testResult.value = null
      if (props.publicDemo) activeSection.value = 'overview'
      else void loadAISettings()
    }
  },
)

function lifecycleLabel(status?: string): string {
  if (!status || status === 'active' || status === 'dispatched' || status === 'published') return '已生效'
  if (status === 'draft') return '草稿'
  if (status === 'archived') return '已归档'
  return status
}

function ruleCheckTypeLabel(type: string): string {
  return type === 'non_compliant' ? '触及禁令红线，需整改表述' : '涉及具体条款承诺，需核对底层合同与收费表'
}

function formatClauseTitle(c: RegulationClause): string {
  return `${c.doc_title} ${c.article_label}`
}

async function jumpToClause(clauseId: string) {
  activeSection.value = 'clauses'
  clauseKeyword.value = ''
  highlightedClauseId.value = clauseId
  await nextTick()
  document.getElementById(`policy-clause-${clauseId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

function formatDateTime(iso?: string | null): string {
  if (!iso) return '随当前基线生效'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}
</script>

<style scoped>
.policy-page {
  position: fixed;
  inset: 0;
  z-index: 2000;
  display: grid;
  grid-template-columns: 248px minmax(0, 1fr);
  background: var(--bg-surface);
  color: var(--text-primary);
}

.policy-fade-enter-active,
.policy-fade-leave-active {
  transition: opacity 160ms ease;
}
.policy-fade-enter-from,
.policy-fade-leave-to {
  opacity: 0;
}

/* Left Sidebar */
.policy-nav {
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--bg-sidebar);
  border-right: 1px solid var(--border-hairline);
}

.nav-head {
  padding: 18px 18px 10px;
  flex-shrink: 0;
}

.back-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 8px 0 4px;
  margin: 0 0 12px -4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-muted);
  font-size: var(--text-sm);
  cursor: pointer;
}
.back-btn:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.nav-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: var(--text-primary);
  letter-spacing: -0.01em;
}

.nav-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px 10px 24px;
}

.nav-group {
  margin-bottom: 18px;
}

.nav-group-title {
  padding: 6px 12px;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-muted);
}

.nav-item {
  position: relative;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 38px;
  padding: 0 12px;
  margin-bottom: 2px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--text-body);
  text-align: left;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.nav-item.active {
  background: var(--tint-blue-bg);
  color: var(--accent-blue);
  font-weight: 600;
}
.nav-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: var(--accent-blue);
}

.nav-icon {
  font-size: 16px;
  flex-shrink: 0;
}

.nav-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nav-badge {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-muted);
  background: var(--bg-subtle);
  padding: 1px 7px;
  border-radius: 10px;
}
.nav-item.active .nav-badge {
  background: rgba(29, 78, 216, 0.12);
  color: var(--accent-blue);
}

/* Right Content Pane */
.policy-main {
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  background: var(--bg-surface);
}

.main-inner {
  max-width: 920px;
  padding: 32px 44px 56px;
}

.main-topbar {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--border-hairline);
  margin-bottom: 8px;
}

.main-heading h2 {
  margin: 0 0 6px;
  font-size: 20px;
  font-weight: 600;
  color: var(--text-primary);
}
.main-heading p {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-muted);
  line-height: 1.5;
}

.close-btn {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--border-hairline);
  border-radius: 8px;
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  cursor: pointer;
}
.close-btn:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

/* Setting Rows (Matching Reference Screenshot) */
.detail-section {
  display: flex;
  flex-direction: column;
}

.setting-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 24px;
  padding: 18px 0;
  border-bottom: 1px solid var(--border-hairline);
}

.setting-block {
  padding: 18px 0;
  border-bottom: 1px solid var(--border-hairline);
}
.setting-block:last-child,
.setting-row:last-child {
  border-bottom: none;
}

.row-info {
  min-width: 0;
  flex: 1;
}

.row-label {
  font-size: var(--text-body);
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 4px;
}

.row-desc {
  font-size: var(--text-sm);
  color: var(--text-muted);
  line-height: 1.55;
}

.row-value {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  max-width: 52%;
  justify-content: flex-end;
  text-align: right;
}

.text-val {
  font-size: var(--text-body);
  color: var(--text-primary);
  font-weight: 500;
}

.mono-val {
  font-family: Consolas, monospace;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.hash-val {
  word-break: break-all;
}

.tag-wrap {
  flex-wrap: wrap;
}

.soft-tag {
  padding: 3px 10px;
  border-radius: 6px;
  background: var(--bg-subtle);
  border: 1px solid var(--border-hairline);
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.text-muted {
  color: var(--text-muted);
  font-size: var(--text-sm);
}

.chip-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
}

.att-card {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  border-radius: 8px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-canvas);
  font-size: var(--text-sm);
  color: var(--text-primary);
}
.att-icon {
  color: var(--accent-blue);
  font-size: 16px;
}

.notice-card {
  margin-top: 10px;
  padding: 12px 16px;
  border-radius: 0 6px 6px 0;
  border-left: 3px solid var(--tint-amber-border);
  background: var(--tint-amber-bg);
  font-size: var(--text-sm);
  line-height: 1.7;
  color: var(--text-primary);
}

/* Filter & Search Toolbars */
.filter-bar {
  display: inline-flex;
  align-self: flex-start;
  gap: 4px;
  padding: 3px;
  margin: 16px 0 18px;
  border-radius: 8px;
  background: var(--bg-subtle);
}

.seg-btn {
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--text-sm);
  padding: 5px 14px;
  border-radius: 6px;
  cursor: pointer;
}
.seg-btn.active {
  background: var(--bg-surface);
  color: var(--text-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(17, 24, 39, 0.08);
}

.toolbar-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin: 16px 0 18px;
  flex-wrap: wrap;
}
.search-input {
  max-width: 340px;
}
.count-hint {
  font-size: var(--text-sm);
  color: var(--text-muted);
}

/* Cards */
.card-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.info-card {
  padding: 14px 18px;
  border: 1px solid var(--border-hairline);
  border-radius: 10px;
  background: var(--bg-canvas);
  transition: border-color 180ms ease, box-shadow 180ms ease;
}

.clause-card.highlighted {
  border-color: var(--accent-blue);
  box-shadow: 0 0 0 2px var(--tint-blue-bg);
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 6px;
}

.card-title-wrap {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}

.card-index {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.card-title {
  margin: 0;
  font-size: var(--text-body);
  font-weight: 600;
  color: var(--text-primary);
}

.clause-subtitle {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.meta-sep {
  color: var(--border-strong);
}

.link-btn {
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--accent-blue);
  font-size: var(--text-sm);
  cursor: pointer;
}
.link-btn:hover {
  text-decoration: underline;
}

.clause-text {
  margin: 10px 0 0;
  padding-top: 10px;
  border-top: 1px dashed var(--border-hairline);
  font-size: var(--text-sm);
  line-height: 1.75;
  color: var(--text-secondary);
}

/* Execution Stats */
.stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin: 18px 0 8px;
}

.stat-card {
  padding: 16px;
  border: 1px solid var(--border-hairline);
  border-radius: 10px;
  background: var(--bg-canvas);
}

.stat-num {
  font-size: 24px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: 4px;
}

.stat-label {
  font-size: var(--text-sm);
  color: var(--text-muted);
}

.compact-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-top: 10px;
}

.ev-text {
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--text-secondary);
}

.empty-state {
  padding: 48px 16px;
  text-align: center;
  color: var(--text-muted);
  font-size: var(--text-body);
}

/* AI Settings Form Styles */
.provider-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 16px 18px;
  margin: 16px 0 6px;
  border: 1px solid var(--border-hairline);
  border-radius: 10px;
  background: var(--bg-canvas);
}
.provider-left {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}
.provider-icon {
  width: 40px;
  height: 40px;
  flex-shrink: 0;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: var(--tint-blue-bg);
  color: var(--accent-blue);
  font-weight: 700;
  font-size: 14px;
}
.provider-name {
  font-size: var(--text-body);
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 3px;
}
.form-row {
  align-items: flex-start;
}
.row-control {
  width: 340px;
  max-width: 100%;
  flex-shrink: 0;
}
.narrow-control {
  width: 200px;
}
.row-desc code {
  font-family: Consolas, monospace;
  background: var(--bg-subtle);
  padding: 1px 6px;
  border-radius: 4px;
  color: var(--text-primary);
}
.test-feedback {
  margin-top: 16px;
  padding: 10px 14px;
  border-radius: 8px;
  font-size: var(--text-sm);
  line-height: 1.55;
}
.fb-ok {
  background: var(--tint-green-bg);
  border: 1px solid var(--tint-green-border);
  color: var(--tint-green-text);
}
.fb-err {
  background: var(--tint-red-bg);
  border: 1px solid var(--tint-red-border);
  color: var(--tint-red-text);
}
.warn-banner {
  margin: 16px 0 4px;
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--tint-amber-bg);
  border-left: 3px solid var(--tint-amber-border);
  color: var(--tint-amber-text);
  font-size: var(--text-sm);
  line-height: 1.55;
}
.action-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 20px;
}

@media (max-width: 850px) {
  .policy-page {
    grid-template-columns: 1fr;
    grid-template-rows: auto minmax(0, 1fr);
  }
  .policy-nav {
    border-right: 0;
    border-bottom: 1px solid var(--border-hairline);
  }
  .nav-scroll {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    padding: 0 12px 12px;
  }
  .nav-group {
    display: flex;
    gap: 4px;
    margin: 0;
  }
  .nav-group-title {
    display: none;
  }
  .nav-item {
    width: auto;
    white-space: nowrap;
  }
  .main-inner {
    padding: 20px;
  }
  .setting-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
  }
  .row-value {
    max-width: 100%;
    justify-content: flex-start;
    text-align: left;
  }
  .stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
