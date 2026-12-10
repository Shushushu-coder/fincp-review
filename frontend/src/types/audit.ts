export type FindingType = 'non_compliant' | 'needs_evidence' | 'reminder'
export type SourceChannel = 'rule' | 'llm' | 'hybrid'
export type SeverityLevel = 'high' | 'medium' | 'low'
export type HumanDecision = 'pending' | 'accepted' | 'edited' | 'rejected'
export type RejectReasonTag =
  | 'negation_exempt'
  | 'clause_mismatch'
  | 'missing_context'
  | 'over_strict'
  | 'duplicate'
  | 'other'
export type OpinionConclusion = 'approve' | 'conditional_approve' | 'return_for_revision'
export type ZeroConfirmedMode = 'initially_clean' | 'all_rejected_by_human' | 'has_confirmed_items'

export interface RegulationClause {
  clause_id: string
  doc_code: string
  doc_title: string
  doc_no: string
  issuer: string
  effective_date?: string | null
  article_label: string
  article_title?: string | null
  official_text: string
  effective_status: string
  applicable_scopes: string[]
  violation_category: string
}

export interface RequiredAttachmentSpec {
  code: string
  name: string
}

export interface KbSnapshotMeta {
  snapshot_id: string
  version_tag: string
  content_sha256: string
  lifecycle_status: string
  marked_at?: string | null
  dispatched_at?: string | null
  dispatched_by: string
  dispatch_notice_no?: string | null
  target_departments: string[]
  scoped_effective_clause_count?: number
  total_catalog_clause_count?: number
  active_rule_count?: number
  scoped_clauses?: RegulationClause[]
  active_rules?: Array<{
    rule_id: string
    rule_name: string
    operator_type: string
    target_clause_id: string
    default_finding_type: FindingType
  }>
}

export interface PresetSample {
  sample_code: string
  title: string
  applicant_dept: string
  channel_desc: string
  highlight_tag: string
  raw_text: string
}

export interface BootstrapResponse {
  public_demo: boolean
  scene: {
    scene_id: string
    scene_name: string
    required_attachments: RequiredAttachmentSpec[]
    default_rectification_deadline: string
    manual_check_notice: string
    confidence_threshold: number
  }
  kb_snapshot: KbSnapshotMeta
  preset_samples: PresetSample[]
}

export interface GuardrailEvent {
  stage: string
  event_type: string
  target_ref?: string | null
  summary: string
  detail?: Record<string, unknown>
}

export interface AuditFinding {
  finding_id: string
  execution_id: string
  display_code: string
  finding_type: FindingType
  source_channel: SourceChannel
  severity: SeverityLevel
  confidence_score: number
  exact_quote: string
  occurrence_index: number
  start_offset: number
  end_offset: number
  quote_verified: boolean
  clause_id: string | null
  legal_basis_label: string
  clause_official_text?: string | null
  related_penalty_id?: string | null
  penalty_warning_text?: string | null
  triggered_rule_id?: string | null
  analysis: string
  suggested_fix: string
  human_decision: HumanDecision
  human_final_fix?: string | null
  human_note?: string | null
  decision_version: number
}

export interface ConfirmedOpinionItem {
  item_no: number
  finding_id: string
  display_code: string
  finding_type: FindingType
  severity: SeverityLevel
  exact_quote: string
  legal_basis_label: string
  analysis: string
  final_rectification_requirement: string
  decision_source: 'accepted' | 'edited'
}

export interface OpinionDocument {
  opinion_id: string
  doc_no: string
  opinion_version_no: number
  version_tag: string
  submission_id: string
  execution_id: string
  kb_snapshot_id: string
  applicant_dept: string
  review_dept: string
  conclusion: OpinionConclusion
  recommended_conclusion?: OpinionConclusion
  zero_confirmed_mode?: ZeroConfirmedMode
  pending_count_at_issue: number
  accepted_count_at_issue: number
  edited_count_at_issue: number
  rejected_count_at_issue: number
  confirmed_items: ConfirmedOpinionItem[]
  rectification_deadline: string
  manual_check_reminder: string
  is_invalidated: boolean
  invalidated_at?: string | null
  invalidation_reason?: string | null
  dispatch_status: 'draft' | 'marked' | 'dispatched' | 'acknowledged'
  dispatched_at?: string | null
  dispatched_target_depts: string[]
}

export interface MaterialMetaItem {
  role: string
  name: string
  char_length: number
  effective_length: number
}

export interface ExecutionBundleResponse {
  execution: {
    execution_id: string
    submission_id: string
    kb_snapshot_id: string
    execution_mode: string
    task_status: string
    degraded_mode: boolean
    requested_model: string
    response_model?: string | null
    temperature: number
    applied_confidence_threshold: number
    input_tokens: number
    reasoning_tokens: number
    output_tokens: number
    total_tokens: number
    l2_signal_count: number
    l3_suppressed_count: number
    l4_guard_action_count: number
    final_finding_count: number
    latency_ms: number
    guardrail_summary: GuardrailEvent[]
    error_message?: string | null
  }
  submission: {
    submission_id: string
    version_tag: string
    title: string
    applicant_dept: string
    channel_desc: string
    source_type: string
    preset_sample_code?: string | null
    raw_text: string
    content_sha256: string
    has_product_contract: boolean
    materials_meta?: MaterialMetaItem[]
    created_at: string
  }
  kb_snapshot: KbSnapshotMeta
  findings: AuditFinding[]
  opinion: OpinionDocument | null
}


export interface SessionMeta {
  execution_id: string
  submission_id: string
  source_type: string
  title: string
  applicant_dept: string
  channel_desc: string
  created_at: string
  total_findings: number
  pending_count: number
  confirmed_count: number
  rejected_count: number
  opinion_status: string | null
  opinion_version_no: number | null
  opinion_is_invalidated: boolean
  business_status: 'auditing' | 'pending_review' | 'ready_for_opinion' | 'opinion_stale' | 'opinion_dispatched'
}

export type CopilotAction = 'draft_rectification' | 'check_false_positive' | 'list_evidence_checklist' | 'free_query'
export type CopilotScope = 'finding' | 'document' | 'folder'
export type CopilotDepth = 'standard' | 'deep'
export interface CopilotTurn {
  role: 'user' | 'assistant'
  content: string
}
export interface CopilotReply {
  reply_markdown: string
  target_finding_id: string | null
  target_display_code: string | null
  draft_fix_candidate: string | null
  referenced_display_codes: string[]
  cited_clause_ids: string[]
}

export interface AISettingsPublic {
  provider: 'deepseek'
  has_api_key: boolean
  api_key_masked: string
  base_url: string
  audit_model: string
  copilot_model: string
  timeout_seconds: number
  allow_fallback: boolean
}

export interface AISettingsTestResult {
  ok: boolean
  latency_ms: number
  model: string
  message: string
}
