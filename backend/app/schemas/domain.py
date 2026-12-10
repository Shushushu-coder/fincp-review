from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

# Global unified enums across backend, DB, frontend, and evaluation
FindingType = Literal["non_compliant", "needs_evidence", "reminder"]
SourceChannel = Literal["rule", "llm", "hybrid"]
SeverityLevel = Literal["high", "medium", "low"]
HumanDecision = Literal["pending", "accepted", "edited", "rejected"]
RejectReasonTag = Literal[
    "negation_exempt",
    "clause_mismatch",
    "missing_context",
    "over_strict",
    "duplicate",
    "other",
]
OpinionConclusion = Literal["approve", "conditional_approve", "return_for_revision"]
ExecutionMode = Literal["controlled_harness", "raw_llm", "rule_only"]
MaterialRole = Literal["primary_marketing_text", "product_contract", "fee_schedule"]


class RegulationClause(BaseModel):
    clause_id: str
    doc_code: str
    doc_title: str
    doc_no: str
    issuer: str
    publish_date: str | None = None
    effective_date: str | None = None
    article_label: str
    article_title: str | None = None
    official_text: str
    effective_status: Literal["effective", "draft_reference", "repealed"]
    applicable_scopes: list[str]
    violation_category: str


class PenaltyCase(BaseModel):
    penalty_id: str
    decision_doc_no: str | None = None
    penalized_entity: str
    authority: str
    public_date: str
    penalty_amount_wanyuan: float | None = None
    violation_facts: str
    business_scopes: list[str]
    related_clause_ids: list[str]


class RequiredAttachmentSpec(BaseModel):
    code: str
    name: str


class SceneProfile(BaseModel):
    scene_id: str
    scene_name: str
    business_domain: str
    channel_type: str
    allowed_scopes: list[str]
    required_attachments: list[RequiredAttachmentSpec]
    default_rectification_deadline: str = "3 个工作日"
    manual_check_notice: str
    confidence_threshold: float = 8.0


class RuleDefinition(BaseModel):
    rule_id: str
    scene_id: str
    rule_name: str
    operator_type: Literal["lexicon", "disclosure", "prerequisite"]
    pattern_config: dict[str, Any]
    target_clause_id: str
    related_penalty_id: str | None = None
    default_finding_type: FindingType
    severity: SeverityLevel
    is_enabled: bool = True


class PresetSample(BaseModel):
    sample_code: str
    title: str
    applicant_dept: str
    channel_desc: str
    highlight_tag: str
    raw_text: str


class MaterialInput(BaseModel):
    role: MaterialRole = "primary_marketing_text"
    name: str = "营销送审正文.txt"
    content_text: str


class SubmissionCreateRequest(BaseModel):
    title: str = Field(default="个人消费贷营销推文送审稿", min_length=1, max_length=200)
    applicant_dept: str = Field(default="总行零售信贷部", min_length=1, max_length=100)
    channel_desc: str = Field(default="手机银行 App / 微信公众号推文", max_length=150)
    source_type: Literal["upload_txt", "paste", "preset_sample"] = "paste"
    preset_sample_code: str | None = None
    materials: list[MaterialInput] = Field(min_length=1)
    execution_mode: ExecutionMode = "controlled_harness"


class RuleSignal(BaseModel):
    rule_id: str
    rule_name: str
    operator_type: Literal["lexicon", "disclosure", "prerequisite"]
    matched_text: str
    start_offset: int
    end_offset: int
    occurrence_index: int = 0
    target_clause_id: str
    related_penalty_id: str | None = None
    default_finding_type: FindingType
    severity: SeverityLevel
    negation_suspected: bool = False
    subclause_snippet: str = ""
    reason_hint: str = ""


class RawLLMFinding(BaseModel):
    finding_type: FindingType
    severity: SeverityLevel = "medium"
    confidence_score: float = 8.5
    clause_id: str | None = None
    legal_basis_override: str | None = None
    exact_quote: str = ""
    occurrence_index: int = 0
    context_snippet: str = ""
    analysis: str
    suggested_fix: str


class SuppressedSignal(BaseModel):
    rule_id: str
    matched_text: str
    suppression_reason: str


class GuardrailEvent(BaseModel):
    stage: str
    event_type: str
    target_ref: str | None = None
    summary: str
    detail: dict[str, Any] = Field(default_factory=dict)


class VerifiedFinding(BaseModel):
    finding_id: str
    execution_id: str
    display_code: str
    finding_type: FindingType
    source_channel: SourceChannel
    severity: SeverityLevel
    confidence_score: float = 9.0
    exact_quote: str = ""
    occurrence_index: int = 0
    start_offset: int = -1
    end_offset: int = -1
    quote_verified: bool = False
    clause_id: str | None = None
    legal_basis_label: str
    clause_official_text: str | None = None
    related_penalty_id: str | None = None
    penalty_warning_text: str | None = None
    triggered_rule_id: str | None = None
    analysis: str
    suggested_fix: str
    human_decision: HumanDecision = "pending"
    human_final_fix: str | None = None
    human_note: str | None = None
    decision_version: int = 0


class AdjudicateRequest(BaseModel):
    decision: Literal["accepted", "edited", "rejected", "pending"]
    expected_version: int = Field(ge=0)
    human_final_fix: str | None = None
    reject_reason_tag: RejectReasonTag | None = None
    human_note: str | None = None
    reviewer_name: str = "消保审查岗"


class OpinionGenerateRequest(BaseModel):
    review_dept: str = "总行消费者权益保护部"
    rectification_deadline: str = "3 个工作日"
    override_conclusion: OpinionConclusion | None = None
    finalize_signoff: bool = False


class ConfirmedOpinionItem(BaseModel):
    item_no: int
    finding_id: str
    display_code: str
    finding_type: FindingType
    severity: SeverityLevel
    exact_quote: str
    legal_basis_label: str
    analysis: str
    final_rectification_requirement: str
    decision_source: Literal["accepted", "edited"]


class CopilotRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    focused_finding_id: str | None = None
    quick_action: Literal[
        "draft_rectification",
        "check_false_positive",
        "list_evidence_checklist",
        "free_query",
    ] = "free_query"
    scope: Literal["finding", "document", "folder"] = "document"
    review_depth: Literal["standard", "deep"] = "standard"
    folder_name: str | None = Field(default=None, max_length=120)
    folder_sibling_ids: list[str] = Field(default_factory=list, max_length=20)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=20)


class CopilotResponse(BaseModel):
    reply_markdown: str
    target_finding_id: str | None = None
    target_display_code: str | None = None
    draft_fix_candidate: str | None = None
    referenced_display_codes: list[str] = Field(default_factory=list)
    cited_clause_ids: list[str] = Field(default_factory=list)


class AISettingsPublic(BaseModel):
    provider: Literal["deepseek"] = "deepseek"
    has_api_key: bool
    api_key_masked: str
    base_url: str
    audit_model: str
    copilot_model: str
    timeout_seconds: int
    allow_fallback: bool


class AISettingsUpdateRequest(BaseModel):
    provider: Literal["deepseek"] = "deepseek"
    api_key: str | None = Field(default=None, max_length=512)
    base_url: str = Field(min_length=4, max_length=500)
    audit_model: str = Field(min_length=1, max_length=120)
    copilot_model: str = Field(min_length=1, max_length=120)
    timeout_seconds: int = Field(default=90, ge=15, le=180)
    allow_fallback: bool = True


class AISettingsTestRequest(BaseModel):
    api_key: str | None = Field(default=None, max_length=512)
    base_url: str = Field(min_length=4, max_length=500)
    model: str = Field(min_length=1, max_length=120)
    timeout_seconds: int = Field(default=30, ge=5, le=120)


class AISettingsTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    model: str
    message: str
