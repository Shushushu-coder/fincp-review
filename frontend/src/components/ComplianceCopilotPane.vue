<template>
  <section class="copilot">
    <!-- Top Utility Bar -->
    <header class="cp-header">
      <div class="cp-title-wrap">
        <h2>{{ publicDemo ? '演示研判助手' : 'AI 合规研判助手' }}</h2>
        <span v-if="publicDemo" class="adv-badge">预置说明</span>
        <span v-else class="adv-badge" title="采用独立于初筛的对抗复核视角，辅助检验误报并润色整改措辞">独立复核</span>
      </div>
      <div class="cp-tools">
        <el-popover v-model:visible="historyOpen" placement="bottom-end" :width="280" trigger="click">
          <template #reference>
            <button type="button" class="tool-icon-btn" title="本单历史研判记录" aria-label="历史研判记录">
              <el-icon><Clock /></el-icon>
            </button>
          </template>
          <div class="history-pop">
            <div class="pop-title">本单研判记录</div>
            <div v-if="!archivedThreads.length" class="pop-empty">暂无已归档研判记录</div>
            <button
              v-for="thread in archivedThreads"
              :key="thread.id"
              type="button"
              class="history-item"
              @click="restoreThread(thread.id)"
            >
              <span class="history-label">{{ thread.title }}</span>
              <span class="history-meta">{{ thread.messages.length }} 条消息</span>
            </button>
          </div>
        </el-popover>

        <button
          type="button"
          class="tool-icon-btn"
          title="新建研判对话"
          aria-label="新建研判对话"
          :disabled="!messages.length || sending"
          @click="startNewThread"
        >
          <el-icon><ChatDotSquare /></el-icon>
        </button>

        <button
          type="button"
          class="tool-icon-btn"
          title="收起研判助手"
          aria-label="收起研判助手"
          @click="$emit('close')"
        >
          <el-icon><Close /></el-icon>
        </button>
      </div>
    </header>

    <!-- Main Scroll Area: Empty Guidance OR Message Thread -->
    <div ref="messageList" class="messages scroll-box" aria-live="polite">
      <!-- Empty State (Modeled on Reference Screenshot) -->
      <div v-if="!messages.length" class="empty-hero">
        <h3 class="hero-title">{{ executionId ? '合规研判，从描述疑点开始' : '选择送审会话后开始研判' }}</h3>
        <p v-if="executionId" class="hero-sub">
          独立复核初筛结论，支持单项聚焦、整单通览与同文件夹口径比对
        </p>

        <template v-if="executionId">
          <!-- Scenario Category Pills -->
          <div class="cat-pills" role="tablist" aria-label="研判场景分类">
            <button
              v-for="cat in categories"
              :key="cat.id"
              type="button"
              role="tab"
              class="cat-pill"
              :class="{ active: activeCategory === cat.id }"
              :aria-selected="activeCategory === cat.id"
              @click="selectCategory(cat.id)"
            >
              <el-icon class="cat-icon"><component :is="cat.icon" /></el-icon>
              <span>{{ cat.label }}</span>
            </button>
          </div>

          <!-- Prompt List with Top-Right Arrows -->
          <div class="prompt-list">
            <button
              v-for="(item, idx) in visiblePrompts"
              :key="`${activeCategory}-${promptPage}-${idx}`"
              type="button"
              class="prompt-row"
              :disabled="sending || locked"
              @click="triggerPresetPrompt(item)"
            >
              <span class="prompt-text">{{ item.label }}</span>
              <el-icon class="prompt-arrow"><TopRight /></el-icon>
            </button>
          </div>

          <button
            v-if="currentCategoryPrompts.length > 4"
            type="button"
            class="shuffle-btn"
            @click="cyclePrompts"
          >
            <el-icon><Refresh /></el-icon>
            <span>换一换</span>
          </button>
        </template>
      </div>

      <!-- Active Conversation Messages -->
      <template v-else>
        <article v-for="(message, index) in messages" :key="index" class="message" :class="message.role">
          <div class="msg-head">
            <strong>{{ message.role === 'user' ? '审查员' : '独立研判助手' }}</strong>
            <span v-if="message.scopeTag" class="msg-scope-tag">{{ message.scopeTag }}</span>
          </div>

          <div
            v-if="message.role === 'assistant'"
            class="reply"
            @click="followReference"
            v-html="markdown.render(message.content)"
          />
          <p v-else class="user-text">{{ message.content }}</p>

          <div v-if="message.role === 'assistant'" class="msg-actions">
            <button
              v-if="message.reply?.draft_fix_candidate && message.reply.target_finding_id"
              type="button"
              class="act-chip primary-chip"
              :disabled="locked"
              @click="$emit('fill-draft', message.reply.target_finding_id, message.reply.draft_fix_candidate)"
            >
              ↵ 回填至 {{ message.reply.target_display_code }} 编辑框（待人工确认）
            </button>
            <button type="button" class="act-chip" @click="copyReply(message.content)">
              <el-icon><CopyDocument /></el-icon>
              <span>复制话术</span>
            </button>
          </div>
        </article>

        <div v-if="sending" class="thinking-row">
          <span class="pulse-dot" />
          <span>独立复核研判中…</span>
        </div>
      </template>
    </div>

    <!-- Bottom Composite Composer Card (Reference Screenshot Layout) -->
    <form class="composer-wrap" @submit.prevent="submit">
      <div class="composer-card">
        <!-- Row 1: Interactive Scope Selector -->
        <div class="composer-scope-bar">
          <span class="scope-prefix">研判范围：</span>
          <el-dropdown trigger="click" placement="top-start" :disabled="!executionId || locked" @command="handleScopeCommand">
            <button type="button" class="scope-trigger" :disabled="!executionId || locked">
              <span class="scope-current">{{ currentScopeLabel }}</span>
              <el-icon><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="document">
                  当前送审件（整单通览）
                </el-dropdown-item>
                <el-dropdown-item command="folder">
                  当前文件夹全局（{{ folderName }} · {{ folderSessions.length || 1 }} 份）
                </el-dropdown-item>
                <el-dropdown-item
                  v-for="f in bundle?.findings ?? []"
                  :key="f.finding_id"
                  :command="`finding:${f.finding_id}`"
                  :divided="f === bundle?.findings[0]"
                >
                  聚焦 {{ f.display_code }} · {{ findingShortLabel(f.finding_type) }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>

        <!-- Row 2: Textarea -->
        <textarea
          ref="input"
          v-model="inputText"
          class="composer-input"
          maxlength="4000"
          rows="2"
          aria-label="研判问题"
          placeholder="描述你的合规研判需求，点击 @ 添加发现项上下文，Enter 发送"
          :disabled="!executionId || locked"
          @keydown.enter.exact="onEnter"
        />

        <!-- Row 3: Bottom Toolbar (@, Depth Mode, Guardrail Badge, Polish, Send) -->
        <div class="composer-toolbar">
          <div class="toolbar-left">
            <el-popover v-model:visible="mentionOpen" placement="top-start" :width="260" trigger="click">
              <template #reference>
                <button
                  type="button"
                  class="mini-tool-btn"
                  title="引用发现项或文件夹上下文"
                  :disabled="!executionId || locked"
                >
                  @
                </button>
              </template>
              <div class="mention-pop">
                <div class="pop-title">插入上下文引用</div>
                <button
                  v-for="f in bundle?.findings ?? []"
                  :key="f.finding_id"
                  type="button"
                  class="mention-item"
                  @click="insertMention(`[${f.display_code}] `, f.finding_id)"
                >
                  <span class="mention-code">{{ f.display_code }}</span>
                  <span class="mention-quote">{{ f.exact_quote }}</span>
                </button>
                <button
                  type="button"
                  class="mention-item"
                  @click="insertFolderMention()"
                >
                  <span class="mention-code">文件夹</span>
                  <span class="mention-quote">{{ folderName }}（{{ folderSessions.length || 1 }} 份送审件）</span>
                </button>
              </div>
            </el-popover>

            <span class="toolbar-divider" />

            <el-dropdown trigger="click" placement="top-start" @command="(cmd: CopilotDepth) => reviewDepth = cmd">
              <button type="button" class="mode-btn" title="切换研判深度">
                <el-icon><Compass /></el-icon>
                <span>{{ reviewDepth === 'deep' ? '深度法规比对' : '标准对抗复核' }}</span>
                <el-icon class="caret"><ArrowDown /></el-icon>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="standard">标准对抗复核（快速）</el-dropdown-item>
                  <el-dropdown-item command="deep">深度法规比对（详尽）</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>

            <span class="guard-pill" title="研判助手仅提供复核意见与措辞草稿，需人工点击确认后方可生效">
              <el-icon><Lock /></el-icon>
              <span>人工确认生效</span>
            </span>
          </div>

          <div class="toolbar-right">
            <button
              type="button"
              class="mini-tool-btn sparkle-btn"
              title="规范化当前提问"
              :disabled="!executionId || !inputText.trim() || sending || locked"
              @click="polishPrompt"
            >
              ✦
            </button>
            <button
              v-if="sending"
              type="button"
              class="send-circle stop-btn"
              title="停止生成"
              aria-label="停止生成"
              @click="stop"
            >
              ■
            </button>
            <button
              v-else
              type="submit"
              class="send-circle"
              title="发送研判问题"
              aria-label="发送研判问题"
              :disabled="!executionId || !inputText.trim() || locked"
            >
              <el-icon><Promotion /></el-icon>
            </button>
          </div>
        </div>
      </div>
    </form>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch, type Component } from 'vue'
import { ElMessage } from 'element-plus'
import {
  ArrowDown,
  ChatDotSquare,
  Clock,
  Close,
  Compass,
  CopyDocument,
  DocumentChecked,
  EditPen,
  FolderOpened,
  Lock,
  Promotion,
  Refresh,
  ScaleToOriginal,
  Star,
  TopRight,
} from '@element-plus/icons-vue'
import MarkdownIt from 'markdown-it'
import { callCopilot } from '../api/client'
import type {
  CopilotAction,
  CopilotDepth,
  CopilotReply,
  CopilotScope,
  CopilotTurn,
  ExecutionBundleResponse,
  FindingType,
  SessionMeta,
} from '../types/audit'

const props = defineProps<{
  executionId: string | null
  bundle: ExecutionBundleResponse | null
  focusedFindingId: string | null
  folderName: string
  folderSessions: SessionMeta[]
  locked: boolean
  publicDemo?: boolean
}>()

const emit = defineEmits<{
  'fill-draft': [findingId: string, text: string]
  'select-finding': [findingId: string]
  'focus-finding': [findingId: string]
  'clear-anchor': []
  close: []
}>()

interface Message extends CopilotTurn {
  reply?: CopilotReply
  scopeTag?: string
}
interface ArchivedThread {
  id: string
  title: string
  messages: Message[]
}
type CategoryId = 'hot' | 'rewrite' | 'adversarial' | 'evidence' | 'folder'
interface PromptPreset {
  label: string
  action: CopilotAction
  preferScope?: CopilotScope
}

const history = new Map<string, Message[]>()
const threadArchive = new Map<string, ArchivedThread[]>()

const messages = ref<Message[]>([])
const archivedThreads = ref<ArchivedThread[]>([])
const inputText = ref('')
const input = ref<HTMLTextAreaElement | null>(null)
const messageList = ref<HTMLElement | null>(null)
const sending = ref(false)
const historyOpen = ref(false)
const mentionOpen = ref(false)
const activeCategory = ref<CategoryId>('hot')
const promptPage = ref(0)
const reviewDepth = ref<CopilotDepth>('standard')
const manualScope = ref<'document' | 'folder'>('document')
let controller: AbortController | null = null

const focused = computed(() => props.bundle?.findings.find(f => f.finding_id === props.focusedFindingId) ?? null)

const effectiveScope = computed<CopilotScope>(() => {
  if (focused.value) return 'finding'
  return manualScope.value
})

const currentScopeLabel = computed(() => {
  if (focused.value) return `聚焦 ${focused.value.display_code}`
  if (manualScope.value === 'folder') return `${props.folderName}（全局 ${props.folderSessions.length || 1} 份）`
  return '当前送审件（整单）'
})

const categories: Array<{ id: CategoryId; label: string; icon: Component }> = [
  { id: 'hot', label: '高频研判', icon: Star },
  { id: 'rewrite', label: '措辞改写', icon: EditPen },
  { id: 'adversarial', label: '误报复核', icon: ScaleToOriginal },
  { id: 'evidence', label: '补件核验', icon: DocumentChecked },
  { id: 'folder', label: '文件夹全局', icon: FolderOpened },
]

const promptBank: Record<CategoryId, PromptPreset[]> = {
  hot: [
    { label: '对当前发现项做独立对抗复核，判断初筛是否过严或存在误报', action: 'check_false_positive' },
    { label: '起草既守住合规底线、又便于业务直接替换上线的整改意见措辞', action: 'draft_rectification' },
    { label: '列明需申请部门补交的底层合同条款与收费公示表核验清单', action: 'list_evidence_checklist' },
    { label: '综合整篇推文，评估建议给出「有条件同意」还是「退回修改」', action: 'free_query', preferScope: 'document' },
    { label: '横向比对本文件夹下多份送审件，排查审查尺度是否一致', action: 'free_query', preferScope: 'folder' },
    { label: '提炼本单核心风险点与高层汇报摘要（3 条以内）', action: 'list_evidence_checklist', preferScope: 'document' },
  ],
  rewrite: [
    { label: '把当前发现项改写为可直接写入《消保审查意见书》的规范整改要求', action: 'draft_rectification' },
    { label: '提供一版语气更柔和、兼顾营销转化与消保合规的替换文案建议', action: 'draft_rectification' },
    { label: '针对利率/日息表述，起草符合年化利率明示要求的合规改写示例', action: 'draft_rectification' },
    { label: '针对免收违约金等优惠承诺，补充清晰的适用条件与免责边界措辞', action: 'draft_rectification' },
  ],
  adversarial: [
    { label: '如果业务部门辩称该句属于免责或活动说明，监管口径能否站得住？', action: 'check_false_positive' },
    { label: '逐字核查前后文语境，检验当前发现项是否存在否定豁免误判', action: 'check_false_positive' },
    { label: '从二线复核视角检查：除已检出项外，原文是否还遗漏隐蔽误导表述？', action: 'free_query', preferScope: 'document' },
    { label: '对比监管条文要件，评估该项是否应由「明确不合规」降级为「依据不足」', action: 'check_false_positive' },
  ],
  evidence: [
    { label: '列明需业务部门补充核验的《借款合同》具体条款与核对要点', action: 'list_evidence_checklist' },
    { label: '生成发给申请部门的补件沟通清单（含核验重点与反馈要求）', action: 'list_evidence_checklist' },
    { label: '核查当前缺失附件会对哪些宣传承诺造成无法验证的合规风险', action: 'list_evidence_checklist', preferScope: 'document' },
    { label: '说明上线前页面版式显著性（字号、位置、链接跳转）的人工复核要点', action: 'free_query', preferScope: 'document' },
  ],
  folder: [
    { label: '汇总本文件夹内所有送审件的共性违规问题与高频触发红线', action: 'free_query', preferScope: 'folder' },
    { label: '比对当前件与同文件夹其他送审件的裁决口径，提示潜在尺度偏差', action: 'free_query', preferScope: 'folder' },
    { label: '梳理本文件夹尚未完成裁决的送审件优先级，建议优先复核顺序', action: 'free_query', preferScope: 'folder' },
    { label: '基于本文件夹多份营销推文，提炼向零售信贷部宣导的共性合规提示', action: 'free_query', preferScope: 'folder' },
  ],
}

const currentCategoryPrompts = computed(() => promptBank[activeCategory.value])
const visiblePrompts = computed(() => {
  const list = currentCategoryPrompts.value
  const start = (promptPage.value * 4) % list.length
  const result: PromptPreset[] = []
  for (let i = 0; i < Math.min(4, list.length); i++) {
    result.push(list[(start + i) % list.length])
  }
  return result
})

const markdown = new MarkdownIt({ html: false, breaks: true })
markdown.disable(['link', 'image', 'autolink'])
markdown.renderer.rules.text = (tokens, index) =>
  markdown.utils
    .escapeHtml(tokens[index].content)
    .replace(/\[(F-\d+)\]/g, '<button type="button" class="inline-anchor" data-code="$1">[$1]</button>')

function findingShortLabel(t: FindingType): string {
  if (t === 'non_compliant') return '明确不合规'
  if (t === 'needs_evidence') return '依据不足'
  return '审查提示'
}

function selectCategory(id: CategoryId) {
  activeCategory.value = id
  promptPage.value = 0
  if (id === 'folder') {
    emit('clear-anchor')
    manualScope.value = 'folder'
  }
}

function cyclePrompts() {
  promptPage.value += 1
}

function handleScopeCommand(cmd: string) {
  if (cmd === 'document') {
    manualScope.value = 'document'
    emit('clear-anchor')
  } else if (cmd === 'folder') {
    manualScope.value = 'folder'
    emit('clear-anchor')
  } else if (cmd.startsWith('finding:')) {
    const id = cmd.slice('finding:'.length)
    emit('focus-finding', id)
  }
}

function insertMention(token: string, findingId: string) {
  mentionOpen.value = false
  emit('focus-finding', findingId)
  inputText.value = `${inputText.value}${token}`
  input.value?.focus()
}

function insertFolderMention() {
  mentionOpen.value = false
  emit('clear-anchor')
  manualScope.value = 'folder'
  inputText.value = `${inputText.value}【文件夹：${props.folderName}】`
  input.value?.focus()
}

function polishPrompt() {
  const raw = inputText.value.trim()
  if (!raw) return
  inputText.value = `请站在独立二线消保复核立场，对照现行适用监管条款，围绕「${raw}」给出清晰结论、依据说明及可直接落地的合规建议。`
  input.value?.focus()
}

function startNewThread() {
  const id = props.executionId
  if (!id || !messages.value.length || sending.value) return
  const existing = threadArchive.get(id) ?? []
  const firstUser = messages.value.find(m => m.role === 'user')?.content ?? '研判记录'
  const nextList = [
    { id: `${Date.now()}`, title: firstUser.slice(0, 26), messages: [...messages.value] },
    ...existing,
  ].slice(0, 8)
  threadArchive.set(id, nextList)
  archivedThreads.value = nextList
  messages.value = []
  history.set(id, [])
}

function restoreThread(threadId: string) {
  const id = props.executionId
  if (!id) return
  const list = threadArchive.get(id) ?? []
  const target = list.find(t => t.id === threadId)
  if (!target) return
  messages.value = [...target.messages]
  history.set(id, messages.value)
  historyOpen.value = false
}

async function copyReply(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success('已复制研判话术')
  } catch {
    ElMessage.warning('当前浏览器不支持自动复制，请手动选取')
  }
}

function followReference(event: MouseEvent) {
  if (props.locked || !(event.target instanceof HTMLElement)) return
  const code = event.target.closest<HTMLElement>('button[data-code]')?.dataset.code
  if (!code) return
  const finding = props.bundle?.findings.find(f => f.display_code === code)
  if (finding) emit('select-finding', finding.finding_id)
}

function stop() {
  controller?.abort()
  controller = null
  sending.value = false
}

watch(
  () => props.executionId,
  id => {
    stop()
    messages.value = id ? history.get(id) ?? [] : []
    archivedThreads.value = id ? threadArchive.get(id) ?? [] : []
    inputText.value = ''
  },
  { immediate: true },
)
watch(
  () => props.locked,
  locked => {
    if (locked) stop()
  },
)
onBeforeUnmount(stop)
watch(
  () => [messages.value, messages.value.length],
  async () => {
    await nextTick()
    if (messageList.value) messageList.value.scrollTop = messageList.value.scrollHeight
  },
)

function onEnter(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  submit()
}

function triggerPresetPrompt(item: PromptPreset) {
  if (item.preferScope === 'folder') {
    emit('clear-anchor')
    manualScope.value = 'folder'
  } else if (item.preferScope === 'document') {
    emit('clear-anchor')
    manualScope.value = 'document'
  }
  void send(item.label, item.action, item.preferScope)
}

function submit() {
  const prompt = inputText.value.trim()
  if (!prompt || sending.value || props.locked || !props.executionId) return
  inputText.value = ''
  void send(prompt, 'free_query')
}

async function send(prompt: string, action: CopilotAction, scopeOverride?: CopilotScope) {
  const id = props.executionId
  if (!id || sending.value || props.locked) return
  const scope: CopilotScope = scopeOverride ?? effectiveScope.value
  const scopeTag =
    scope === 'finding' && focused.value
      ? `聚焦 ${focused.value.display_code}`
      : scope === 'folder'
        ? `文件夹全局 · ${props.folderName}`
        : '整单通览'

  const request = new AbortController()
  controller = request
  sending.value = true
  const turns = messages.value.slice(-10).map(({ role, content }) => ({ role, content }))
  messages.value.push({ role: 'user', content: prompt, scopeTag })
  history.set(id, messages.value)
  try {
    const reply = await callCopilot(
      id,
      {
        prompt,
        focused_finding_id: scope === 'finding' ? props.focusedFindingId : null,
        quick_action: action,
        scope,
        review_depth: reviewDepth.value,
        folder_name: scope === 'folder' ? props.folderName : null,
        folder_sibling_ids:
          scope === 'folder' ? props.folderSessions.map(s => s.execution_id) : [],
        history: turns,
      },
      request,
    )
    if (controller !== request || props.executionId !== id) return
    messages.value.push({ role: 'assistant', content: reply.reply_markdown, reply })
  } catch (error) {
    if (controller !== request) return
    ElMessage.error(
      request.signal.reason?.name === 'TimeoutError'
        ? '研判请求超时，请重试'
        : error instanceof Error
          ? error.message
          : '研判助手调用失败',
    )
  } finally {
    if (controller === request) {
      controller = null
      sending.value = false
    }
  }
}

defineExpose({ focusInput: () => input.value?.focus() })
</script>

<style scoped>
.copilot {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--bg-surface);
}

/* Top Utility Bar */
.cp-header {
  padding: 0 14px 0 16px;
  height: 48px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid var(--border-hairline);
}
.cp-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
h2 {
  margin: 0;
  font-size: var(--text-heading);
  font-weight: 600;
  white-space: nowrap;
}
.adv-badge {
  font-size: 11px;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--tint-blue-bg);
  color: var(--accent-blue);
  white-space: nowrap;
}
.cp-tools {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.tool-icon-btn {
  width: 30px;
  height: 30px;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
}
.tool-icon-btn:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.tool-icon-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

/* Scroll Body */
.messages {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 0 16px;
  display: flex;
  flex-direction: column;
}

/* Empty Hero (Reference Screenshot Inspired) */
.empty-hero {
  margin: auto 0;
  padding: 20px 2px 12px;
  display: flex;
  flex-direction: column;
  align-items: center;
}
.hero-title {
  margin: 0 0 6px;
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
  text-align: center;
}
.hero-sub {
  margin: 0 0 18px;
  font-size: var(--text-sm);
  color: var(--text-muted);
  text-align: center;
  line-height: 1.55;
}

.cat-pills {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px;
  margin-bottom: 14px;
  width: 100%;
}
.cat-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border-radius: 999px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all 140ms ease;
}
.cat-pill:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.cat-pill.active {
  border-color: var(--accent-blue);
  background: var(--tint-blue-bg);
  color: var(--accent-blue);
  font-weight: 600;
}
.cat-icon {
  font-size: 13px;
}

.prompt-list {
  width: 100%;
  border-top: 1px solid var(--border-hairline);
}
.prompt-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 8px;
  border: 0;
  border-bottom: 1px solid var(--border-hairline);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--text-sm);
  text-align: left;
  line-height: 1.5;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.prompt-row:hover:not(:disabled) {
  background: var(--bg-canvas);
  color: var(--text-primary);
}
.prompt-row:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.prompt-text {
  flex: 1;
  min-width: 0;
}
.prompt-arrow {
  flex-shrink: 0;
  color: var(--text-muted);
  font-size: 14px;
}
.prompt-row:hover .prompt-arrow {
  color: var(--accent-blue);
}

.shuffle-btn {
  margin-top: 10px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 0;
  background: transparent;
  color: var(--text-muted);
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 6px;
  cursor: pointer;
}
.shuffle-btn:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

/* Conversation Messages */
.message {
  padding: 12px 0;
  border-bottom: 1px solid var(--border-hairline);
  overflow-wrap: anywhere;
  line-height: 1.7;
}
.msg-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.msg-head strong {
  font-size: var(--text-sm);
  color: var(--text-muted);
}
.msg-scope-tag {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.message.user .user-text {
  background: var(--bg-subtle);
  padding: 8px 12px;
  border-radius: 10px;
}
.user-text {
  white-space: pre-wrap;
  margin: 4px 0 0;
}
.reply :deep(pre) {
  white-space: pre-wrap;
}
.reply :deep(.inline-anchor) {
  border: 0;
  border-radius: 4px;
  padding: 0 4px;
  background: var(--tint-blue-bg);
  color: var(--tint-blue-text);
  font: inherit;
  cursor: pointer;
}

.msg-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.act-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
}
.act-chip:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.primary-chip {
  border-color: var(--tint-blue-border);
  background: var(--tint-blue-bg);
  color: var(--tint-blue-text);
  font-weight: 500;
}
.primary-chip:hover:not(:disabled) {
  background: var(--tint-blue-bg-strong);
  color: var(--tint-blue-text);
}

.thinking-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 0;
  font-size: var(--text-sm);
  color: var(--text-muted);
}
.pulse-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-blue);
  animation: pulse 1.2s ease-in-out infinite;
}
@keyframes pulse {
  50% { opacity: 0.3; }
}

/* Bottom Composite Composer Card */
.composer-wrap {
  flex-shrink: 0;
  padding: 10px 14px 14px;
  border-top: 1px solid var(--border-hairline);
  background: var(--bg-surface);
}
.composer-card {
  container-type: inline-size;
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  background: var(--bg-canvas);
  overflow: hidden;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}
.composer-card:focus-within {
  border-color: var(--accent-blue);
  box-shadow: 0 0 0 3px var(--tint-blue-bg);
  background: var(--bg-surface);
}

.composer-scope-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 7px 12px;
  border-bottom: 1px solid var(--border-hairline);
  font-size: 12px;
  color: var(--text-muted);
}
.scope-prefix {
  flex-shrink: 0;
}
.scope-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
  padding: 2px 6px;
  border-radius: 5px;
  cursor: pointer;
}
.scope-trigger:hover:not(:disabled) {
  background: var(--bg-hover);
}
.scope-current {
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.composer-input {
  width: 100%;
  display: block;
  resize: none;
  border: 0;
  outline: none;
  background: transparent;
  padding: 10px 12px 6px;
  font: inherit;
  font-size: var(--text-body);
  line-height: 1.6;
  color: var(--text-primary);
  max-height: 20vh;
}

.composer-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 10px 8px;
}
.toolbar-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
  overflow: hidden;
}
.toolbar-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
@container (max-width: 330px) {
  .guard-pill span {
    display: none;
  }
}
.toolbar-divider {
  width: 1px;
  height: 14px;
  background: var(--border-hairline);
}

.mini-tool-btn {
  width: 26px;
  height: 26px;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
}
.mini-tool-btn:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.mini-tool-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}
.sparkle-btn {
  color: var(--accent-blue);
}

.mode-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 7px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}
.mode-btn:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}
.mode-btn .caret {
  font-size: 11px;
  color: var(--text-muted);
}

.guard-pill {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 11px;
  color: var(--text-muted);
  white-space: nowrap;
}

.send-circle {
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 50%;
  background: var(--accent-blue);
  color: #fff;
  cursor: pointer;
  transition: background-color 140ms ease, opacity 140ms ease;
}
.send-circle:hover:not(:disabled) {
  background: var(--accent-blue-hover);
}
.send-circle:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}
.stop-btn {
  background: var(--tint-red-text);
  font-size: 11px;
}

/* Popovers */
.pop-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted);
  margin-bottom: 8px;
}
.pop-empty {
  font-size: var(--text-sm);
  color: var(--text-muted);
  padding: 12px 0;
  text-align: center;
}
.history-item,
.mention-item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.history-item:hover,
.mention-item:hover {
  background: var(--bg-hover);
}
.history-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  color: var(--text-primary);
}
.history-meta {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--text-muted);
}
.mention-code {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--accent-blue);
  background: var(--tint-blue-bg);
  padding: 1px 6px;
  border-radius: 4px;
}
.mention-quote {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--text-secondary);
}
</style>
