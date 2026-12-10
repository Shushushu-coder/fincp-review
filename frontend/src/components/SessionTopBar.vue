
<template>
  <header class="top-bar">
    <button class="toggle" type="button" :aria-expanded="!collapsed" aria-controls="session-sidebar"
      :aria-label="collapsed ? '展开会话边栏' : '收起会话边栏'" :title="collapsed ? '展开边栏' : '收起边栏'" @click="$emit('toggle')">
      <el-icon><Expand v-if="collapsed" /><Fold v-else /></el-icon>
    </button>
    <h1>金融消保智能审查工作台</h1>
    <span v-if="publicDemo" class="breadcrumb" title="会话最多保留一小时，请勿提交真实客户资料。">
      {{ bundle?.execution.response_model === 'demo-replay' ? '演示回放' : bundle ? '规则初审' : '公开演示' }}
    </span>
    <span v-if="bundle" class="breadcrumb" :title="folderName">{{ folderName }}</span>
    <span class="spacer" />
    <span v-if="status" class="header-status" :class="`st-${status.tone}`">
      <i class="st-dot" />{{ status.label }}
    </span>
    <button v-if="collapsed" class="kb" type="button" @click="$emit('policy')">设置</button>
    <el-tooltip :disabled="!pending" :content="`尚有 ${pending} 项待人工裁决，全部裁决后可出具`" placement="bottom-end">
      <span class="opinion-wrap">
        <button type="button" class="opinion" :class="{ stale: bundle?.opinion?.is_invalidated }"
          :disabled="!bundle || auditing || pending > 0" @click="$emit('opinion')">
          <el-icon v-if="pending > 0"><Lock /></el-icon><el-icon v-else><Document /></el-icon>{{ opinionLabel }}
        </button>
      </span>
    </el-tooltip>
    <button
      type="button"
      class="ai-pill-btn"
      :class="{ active: copilotOpen }"
      :aria-expanded="copilotOpen"
      title="展开或收起 AI 合规研判助手"
      @click="$emit('toggle-copilot')"
    >
      <svg class="ai-mark" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
        <path d="M12 3.2c1.6 0 3.1.4 4.4 1.2" stroke="#22d3ee" stroke-width="2.6" stroke-linecap="round" fill="none" />
        <path d="M18.8 7.6c.8 1.3 1.2 2.8 1.2 4.4" stroke="#3b82f6" stroke-width="2.6" stroke-linecap="round" fill="none" />
        <path d="M18.8 16.4c-.8 1.3-1.9 2.4-3.2 3.2" stroke="#a855f7" stroke-width="2.6" stroke-linecap="round" fill="none" />
        <path d="M12 20.8c-1.6 0-3.1-.4-4.4-1.2" stroke="#ec4899" stroke-width="2.6" stroke-linecap="round" fill="none" />
        <path d="M5.2 16.4C4.4 15.1 4 13.6 4 12" stroke="#f59e0b" stroke-width="2.6" stroke-linecap="round" fill="none" />
        <path d="M5.2 7.6c.8-1.3 1.9-2.4 3.2-3.2" stroke="#10b981" stroke-width="2.6" stroke-linecap="round" fill="none" />
        <circle cx="12" cy="12" r="2.2" fill="#4f46e5" />
      </svg>
      <span>{{ publicDemo ? '演示研判助手' : 'AI 研判助手' }}</span>
    </button>
  </header>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { Document, Expand, Fold, Lock } from '@element-plus/icons-vue'
import type { ExecutionBundleResponse } from '../types/audit'

const props = defineProps<{
  collapsed: boolean
  copilotOpen: boolean
  bundle: ExecutionBundleResponse | null
  folderName: string
  auditing: boolean
  kbVersion?: string
  publicDemo?: boolean
}>()
defineEmits<{ toggle: []; 'toggle-copilot': []; policy: []; opinion: [] }>()

const pending = computed(() => props.bundle?.findings.filter(f => f.human_decision === 'pending').length ?? 0)
const opinion = computed(() => props.bundle?.opinion)
const status = computed(() => {
  if (props.auditing) return { tone: 'blue', label: '智能初审中…' }
  if (!props.bundle) return null
  if (pending.value) return { tone: 'muted', label: `尚有 ${pending.value} 项待裁决` }
  if (opinion.value?.is_invalidated) return { tone: 'red', label: '裁决已变更 · 需另存新版' }
  if (opinion.value?.dispatch_status === 'dispatched') {
    return { tone: 'green', label: `已签发 v${opinion.value.opinion_version_no}` }
  }
  return { tone: 'green', label: '裁决完毕 · 可出具意见书' }
})
const opinionLabel = computed(() => {
  if (pending.value) return '出具审查意见书'
  if (opinion.value?.is_invalidated) return '另存新版意见书'
  if (opinion.value?.dispatch_status === 'dispatched') return '查看已签发意见书（只读）'
  return '出具审查意见书'
})
</script>

<style scoped>
.top-bar { height: 46px; flex: 0 0 46px; display: flex; align-items: center; gap: 10px; padding: 0 14px 0 10px; background: var(--bg-surface); border-bottom: 1px solid var(--border-hairline); }
h1 { margin: 0; font-size: 15px; font-weight: 600; white-space: nowrap; color: var(--text-primary); }
.breadcrumb { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-muted); font-size: var(--text-sm); }
.breadcrumb::before { content: '/'; margin-right: 10px; color: var(--border-strong); }
.spacer { flex: 1; }
.header-status { display: inline-flex; align-items: center; gap: 6px; font-size: var(--text-sm); color: var(--text-muted); white-space: nowrap; }
.st-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--border-strong); }
.st-blue .st-dot { background: var(--accent-blue); }
.st-green { color: var(--tint-green-text); }
.st-green .st-dot { background: var(--tint-green-text); }
.st-red { color: var(--tint-red-text); }
.st-red .st-dot { background: var(--tint-red-text); }
button { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 12px; border: 1px solid var(--border-hairline); border-radius: 7px; background: var(--bg-surface); color: var(--text-secondary); cursor: pointer; font-size: var(--text-sm); white-space: nowrap; }
button:hover:not(:disabled) { background: var(--bg-hover); color: var(--text-primary); }
.toggle { width: 32px; padding: 0; justify-content: center; border-color: transparent; flex-shrink: 0; }
.toggle .el-icon { font-size: 17px; }
.opinion-wrap { display: inline-flex; }
.opinion { background: var(--accent-blue); border-color: var(--accent-blue); color: white; font-weight: 500; }
.opinion:hover:not(:disabled) { background: var(--accent-blue-hover); color: white; }
.opinion.stale { background: var(--tint-red-bg); border-color: var(--tint-red-border); color: var(--tint-red-text); }
.opinion:disabled { background: var(--bg-subtle); border-color: var(--border-hairline); color: var(--text-muted); opacity: 1; cursor: not-allowed; }
.ai-pill-btn {
  position: relative;
  height: 30px;
  padding: 0 12px 0 10px;
  border-radius: 999px;
  border: 1.5px solid transparent;
  background:
    linear-gradient(var(--bg-surface), var(--bg-surface)) padding-box,
    linear-gradient(100deg, #a855f7, #3b82f6 52%, #06b6d4) border-box;
  color: var(--text-primary);
  font-weight: 500;
  gap: 6px;
  transition: box-shadow 150ms ease, background 150ms ease;
}
.ai-pill-btn:hover {
  background:
    linear-gradient(#f8fafc, #f8fafc) padding-box,
    linear-gradient(100deg, #9333ea, #2563eb 52%, #0891b2) border-box;
  box-shadow: 0 2px 8px rgba(59, 130, 246, 0.18);
}
.ai-pill-btn.active {
  background:
    linear-gradient(#eff6ff, #eff6ff) padding-box,
    linear-gradient(100deg, #9333ea, #1d4ed8 52%, #06b6d4) border-box;
  color: var(--accent-blue);
}
.ai-mark { flex-shrink: 0; display: block; }
@media (max-width: 850px) {
  .top-bar { height: auto; flex-basis: auto; flex-wrap: wrap; padding: 8px; }
  .breadcrumb { display: none; }
}
</style>
