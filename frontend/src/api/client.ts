import type {
  AISettingsPublic,
  AISettingsTestResult,
  AuditFinding,
  CopilotAction,
  CopilotDepth,
  CopilotScope,
  CopilotTurn,
  CopilotReply,
  SessionMeta,
  BootstrapResponse,
  ExecutionBundleResponse,
  HumanDecision,
  OpinionConclusion,
  OpinionDocument,
  RejectReasonTag,
} from '../types/audit'

// Monotonic sequence token to discard stale responses across concurrent actions (P0-3 fix)
let activeSeq = 0
let activeAuditController: AbortController | null = null

export function nextRequestSeq(): number {
  return ++activeSeq
}

export function getCurrentSeq(): number {
  return activeSeq
}

async function apiRequest<T>(
  url: string,
  init: RequestInit = {},
  timeoutMs = 15_000,
  externalController?: AbortController,
): Promise<T> {
  const controller = externalController ?? new AbortController()
  const timer = window.setTimeout(() => controller.abort(new DOMException('Timeout', 'TimeoutError')), timeoutMs)

  try {
    const resp = await fetch(url, {
      ...init,
      signal: controller.signal,
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      const detail = data?.detail
      const msg =
        typeof detail === 'string'
          ? detail
          : detail?.message || `请求失败 (HTTP ${resp.status})`
      const err = new Error(msg) as Error & { status?: number; code?: string }
      err.status = resp.status
      err.code = detail?.code
      throw err
    }
    return data as T
  } catch (err: any) {
    if (
      err?.name === 'TimeoutError' ||
      err?.name === 'AbortError' ||
      controller.signal.reason?.name === 'TimeoutError'
    ) {
      const timeoutErr = new Error('审查请求超时或已取消，请重试或切换送审件') as Error & {
        isAbort?: boolean
      }
      timeoutErr.isAbort = true
      throw timeoutErr
    }
    throw err
  } finally {
    window.clearTimeout(timer)
  }
}

export async function fetchBootstrap(): Promise<BootstrapResponse> {
  return apiRequest<BootstrapResponse>('/api/bootstrap', {}, 15_000)
}

export async function submitTextAudit(payload: {
  title: string
  applicant_dept: string
  channel_desc: string
  source_type: 'paste' | 'preset_sample'
  preset_sample_code?: string | null
  raw_text: string
}): Promise<ExecutionBundleResponse> {
  if (activeAuditController) {
    activeAuditController.abort()
  }
  activeAuditController = new AbortController()
  return apiRequest<ExecutionBundleResponse>(
    '/api/submissions/audit',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: payload.title,
        applicant_dept: payload.applicant_dept,
        channel_desc: payload.channel_desc,
        source_type: payload.source_type,
        preset_sample_code: payload.preset_sample_code || null,
        materials: [
          {
            role: 'primary_marketing_text',
            name: `${payload.title}.txt`,
            content_text: payload.raw_text,
          },
        ],
        execution_mode: 'controlled_harness',
      }),
    },
    65_000,
    activeAuditController,
  )
}

export async function uploadTxtAudit(payload: {
  file: File
  title: string
  applicant_dept: string
  channel_desc: string
}): Promise<ExecutionBundleResponse> {
  const form = new FormData()
  form.append('file', payload.file)
  form.append('title', payload.title)
  form.append('applicant_dept', payload.applicant_dept)
  form.append('channel_desc', payload.channel_desc)

  return apiRequest<ExecutionBundleResponse>(
    '/api/submissions/upload',
    {
      method: 'POST',
      body: form,
    },
    65_000,
  )
}

export async function fetchExecutionBundle(executionId: string): Promise<ExecutionBundleResponse> {
  return apiRequest<ExecutionBundleResponse>(
    `/api/executions/${encodeURIComponent(executionId)}`,
    {},
    15_000,
  )
}

export async function patchFindingDecision(
  findingId: string,
  payload: {
    decision: HumanDecision
    expected_version: number
    human_final_fix?: string | null
    reject_reason_tag?: RejectReasonTag | null
    human_note?: string | null
  },
): Promise<{ finding: AuditFinding; opinion_invalidated: boolean }> {
  return apiRequest<{ finding: AuditFinding; opinion_invalidated: boolean }>(
    `/api/findings/${encodeURIComponent(findingId)}/adjudicate`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    15_000,
  )
}

export async function buildOrSignOpinion(
  executionId: string,
  payload: {
    review_dept?: string
    rectification_deadline: string
    override_conclusion?: OpinionConclusion | null
    finalize_signoff: boolean
  },
): Promise<{ opinion: OpinionDocument }> {
  return apiRequest<{ opinion: OpinionDocument }>(
    `/api/executions/${encodeURIComponent(executionId)}/opinion`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    15_000,
  )
}


export async function fetchSessions(): Promise<{ sessions: SessionMeta[] }> {
  return apiRequest('/api/sessions')
}

export async function callCopilot(
  executionId: string,
  payload: {
    prompt: string
    focused_finding_id: string | null
    quick_action: CopilotAction
    scope?: CopilotScope
    review_depth?: CopilotDepth
    folder_name?: string | null
    folder_sibling_ids?: string[]
    history: CopilotTurn[]
  },
  controller: AbortController,
): Promise<CopilotReply> {
  return apiRequest(
    `/api/executions/${encodeURIComponent(executionId)}/copilot`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    45_000,
    controller,
  )
}

export async function fetchAISettings(): Promise<AISettingsPublic> {
  return apiRequest<AISettingsPublic>('/api/settings/ai', {}, 15_000)
}

export async function saveAISettings(payload: {
  provider: 'deepseek'
  api_key?: string | null
  base_url: string
  audit_model: string
  copilot_model: string
  timeout_seconds: number
  allow_fallback: boolean
}): Promise<AISettingsPublic> {
  return apiRequest<AISettingsPublic>(
    '/api/settings/ai',
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    15_000,
  )
}

export async function testAISettings(payload: {
  api_key?: string | null
  base_url: string
  model: string
  timeout_seconds?: number
}): Promise<AISettingsTestResult> {
  return apiRequest<AISettingsTestResult>(
    '/api/settings/ai/test',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    35_000,
  )
}
