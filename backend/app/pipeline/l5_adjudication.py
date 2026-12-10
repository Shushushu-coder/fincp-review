from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.repositories import (
    OpinionReadOnlyError,
    get_execution_bundle,
    upsert_opinion_document,
)
from app.pipeline.l0_scene import KnowledgeBundle
from app.schemas.domain import ConfirmedOpinionItem, OpinionConclusion, OpinionGenerateRequest


class PendingFindingsBlockError(ValueError):
    """Raised when attempting draft preview or final sign-off while pending findings remain."""


class InvalidConclusionError(ValueError):
    """Raised when conclusion conflicts with confirmed risks or lacks explicit reviewer confirmation."""


def compute_opinion_recommendation(
    total_findings: int,
    counts: dict[str, int],
    confirmed_items: list[ConfirmedOpinionItem],
) -> tuple[OpinionConclusion, str]:
    """
    Returns (recommended_conclusion, zero_confirmed_mode).
    zero_confirmed_mode distinguishes:
      - 'initially_clean': system found 0 issues initially
      - 'all_rejected_by_human': system flagged N issues, all explicitly rejected after human review
      - 'has_confirmed_items': >= 1 confirmed rectification / evidence items
    """
    if len(confirmed_items) == 0:
        mode = "initially_clean" if total_findings == 0 else "all_rejected_by_human"
        return "approve", mode

    has_high_non_compliant = any(
        item.finding_type == "non_compliant" and item.severity == "high"
        for item in confirmed_items
    )
    rec: OpinionConclusion = "return_for_revision" if has_high_non_compliant else "conditional_approve"
    return rec, "has_confirmed_items"


def generate_or_refresh_opinion(
    conn: sqlite3.Connection,
    *,
    execution_id: str,
    bundle: KnowledgeBundle,
    req: OpinionGenerateRequest,
) -> dict[str, Any]:
    """
    L5 Hardened OpinionBuilder:
    1. Strict Pending Gate: Blocks BOTH draft preview AND final sign-off if pending > 0.
    2. Fidelity Whitelist: 'accepted' uses AI original suggested_fix; 'edited' uses human_final_fix.
    3. Conclusion Guard:
       - Blocks 'approve' whenever confirmed_items > 0 (cannot pass unrectified confirmed risks);
       - Requires explicit override_conclusion when finalize_signoff=True (no silent auto-pass);
       - Distinguishes 'initially_clean' vs 'all_rejected_by_human'.
    4. Dispatched Read-Only Protection: Active signed versions cannot be overwritten back to draft.
    """
    data = get_execution_bundle(conn, execution_id)
    if data is None or data["submission"] is None:
        raise KeyError(f"Execution {execution_id} not found")

    exec_row = data["execution"]
    if exec_row["task_status"] not in ("completed", "degraded_fallback"):
        raise PendingFindingsBlockError("初审尚未完成，无法出具审查意见书")
    sub_row = data["submission"]
    findings = data["findings"]

    counts = {"pending": 0, "accepted": 0, "edited": 0, "rejected": 0}
    confirmed_ids: list[str] = []
    confirmed_items: list[ConfirmedOpinionItem] = []

    for row in findings:
        decision = row["human_decision"]
        counts[decision] = counts.get(decision, 0) + 1
        if decision == "accepted":
            confirmed_ids.append(row["finding_id"])
            confirmed_items.append(
                ConfirmedOpinionItem(
                    item_no=len(confirmed_items) + 1,
                    finding_id=row["finding_id"],
                    display_code=row["display_code"],
                    finding_type=row["finding_type"],
                    severity=row["severity"],
                    exact_quote=row["exact_quote"],
                    legal_basis_label=row["legal_basis_label"],
                    analysis=row["analysis"],
                    final_rectification_requirement=row["suggested_fix"],
                    decision_source="accepted",
                )
            )
        elif decision == "edited":
            confirmed_ids.append(row["finding_id"])
            confirmed_items.append(
                ConfirmedOpinionItem(
                    item_no=len(confirmed_items) + 1,
                    finding_id=row["finding_id"],
                    display_code=row["display_code"],
                    finding_type=row["finding_type"],
                    severity=row["severity"],
                    exact_quote=row["exact_quote"],
                    legal_basis_label=row["legal_basis_label"],
                    analysis=row["analysis"],
                    final_rectification_requirement=(row["human_final_fix"] or "").strip(),
                    decision_source="edited",
                )
            )

    # Gate 1: Block BOTH preview draft generation and final sign-off if any pending finding remains
    if counts["pending"] > 0:
        raise PendingFindingsBlockError(
            f"尚有 {counts['pending']} 项审查发现处于“待处理”状态，请完成全部人工裁决后再预览或签发《消保审查意见书》。"
        )

    recommended_conclusion, zero_mode = compute_opinion_recommendation(
        len(findings), counts, confirmed_items
    )

    # Gate 2: Require explicit reviewer conclusion confirmation on final sign-off
    if req.finalize_signoff and req.override_conclusion is None:
        raise InvalidConclusionError("正式签发意见书前，请审查员显式选定并确认整单审查结论。")

    chosen_conclusion: OpinionConclusion = (
        req.override_conclusion if req.override_conclusion is not None else recommended_conclusion
    )

    # Gate 3: Physically block 'approve' if any confirmed risk / evidence gap item exists
    if chosen_conclusion == "approve" and len(confirmed_items) > 0:
        raise InvalidConclusionError(
            f"当前存在 {len(confirmed_items)} 项已确认的不合规或待补证事项，未整改完结前严禁出具“同意上线”结论。"
        )

    dispatch_status = "dispatched" if req.finalize_signoff else "draft"
    deadline = (req.rectification_deadline or "").strip() or bundle.scene.default_rectification_deadline

    saved = upsert_opinion_document(
        conn,
        submission_id=sub_row["submission_id"],
        execution_id=execution_id,
        kb_snapshot_id=exec_row["kb_snapshot_id"],
        applicant_dept=sub_row["applicant_dept"],
        review_dept=req.review_dept,
        conclusion=chosen_conclusion,
        counts=counts,
        confirmed_finding_ids=confirmed_ids,
        confirmed_items=[item.model_dump() for item in confirmed_items],
        rectification_deadline=deadline,
        manual_check_reminder=bundle.scene.manual_check_notice,
        dispatch_status=dispatch_status,
    )
    saved["is_invalidated"] = bool(saved["is_invalidated"])
    saved["confirmed_items"] = json.loads(saved["confirmed_items_snapshot_json"])
    saved["confirmed_finding_ids"] = json.loads(saved["confirmed_finding_ids_json"])
    saved["dispatched_target_depts"] = json.loads(saved["dispatched_target_depts_json"])
    saved["recommended_conclusion"] = recommended_conclusion
    saved["zero_confirmed_mode"] = zero_mode
    return saved
