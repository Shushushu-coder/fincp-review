from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from app.db.connection import immediate_transaction
from app.schemas.domain import AdjudicateRequest, VerifiedFinding


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class OptimisticLockConflictError(Exception):
    """Raised when decision_version CAS fails due to concurrent update."""


class OpinionReadOnlyError(Exception):
    """Raised when attempting to overwrite an active dispatched opinion document."""


def ensure_baseline_snapshot(
    conn: sqlite3.Connection,
    *,
    snapshot_id: str,
    version_tag: str,
    scene_id: str,
    snapshot_rel_path: str,
    content_sha256: str,
    diff_stat: dict[str, Any],
) -> dict[str, Any]:
    now = _utc_iso()
    with immediate_transaction(conn) as cur:
        row = cur.execute(
            "SELECT * FROM kb_version_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        if row is None:
            cur.execute(
                """
                INSERT INTO kb_version_snapshots (
                    snapshot_id, version_tag, parent_snapshot_id, scene_id,
                    sublibrary_scope, authored_by_type, authored_by_name,
                    change_summary, diff_stat_json, snapshot_file_path,
                    content_sha256, lifecycle_status, marked_at, dispatched_at,
                    dispatched_by, dispatch_notice_no, target_departments_json, created_at
                ) VALUES (?, ?, NULL, ?, 'full_bundle', 'system_seed', 'GitSeedLoader',
                          ?, ?, ?, ?, 'dispatched', ?, ?, '总行消费者权益保护部',
                          '消保智审基线〔2026〕01号', ?, ?)
                """,
                (
                    snapshot_id,
                    version_tag,
                    scene_id,
                    "Git 受控法规/罚单/消费贷规则基线策略包（启动引用完整性强校验通过）",
                    json.dumps(diff_stat, ensure_ascii=False),
                    snapshot_rel_path,
                    content_sha256,
                    now,
                    now,
                    json.dumps(["总行零售信贷部", "总行个人金融部", "信用卡中心"], ensure_ascii=False),
                    now,
                ),
            )
        else:
            cur.execute(
                """
                UPDATE kb_version_snapshots
                   SET snapshot_file_path = ?, content_sha256 = ?, diff_stat_json = ?
                 WHERE snapshot_id = ?
                """,
                (
                    snapshot_rel_path,
                    content_sha256,
                    json.dumps(diff_stat, ensure_ascii=False),
                    snapshot_id,
                ),
            )
        updated = cur.execute(
            "SELECT * FROM kb_version_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
    return dict(updated)


def get_kb_snapshot_by_id(conn: sqlite3.Connection, snapshot_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM kb_version_snapshots WHERE snapshot_id = ?",
        (snapshot_id,),
    ).fetchone()
    return dict(row) if row else None


def insert_submission_snapshot(
    conn: sqlite3.Connection,
    *,
    submission_id: str,
    submission_group_id: str,
    revision_no: int,
    version_tag: str,
    scene_id: str,
    title: str,
    applicant_dept: str,
    channel_desc: str,
    source_type: str,
    preset_sample_code: str | None,
    raw_text: str,
    content_sha256: str,
    has_product_contract: bool,
    materials_meta: list[dict[str, Any]],
) -> dict[str, Any]:
    now = _utc_iso()
    with immediate_transaction(conn) as cur:
        cur.execute(
            """
            INSERT INTO submissions (
                submission_id, submission_group_id, parent_submission_id, revision_no,
                version_tag, scene_id, title, applicant_dept, channel_desc, source_type,
                preset_sample_code, raw_text, content_sha256, has_product_contract,
                materials_meta_json, authored_by_type, agent_contribution_ratio,
                marked_at, created_at
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'applicant', 0.0, ?, ?)
            """,
            (
                submission_id,
                submission_group_id,
                revision_no,
                version_tag,
                scene_id,
                title,
                applicant_dept,
                channel_desc,
                source_type,
                preset_sample_code,
                raw_text,
                content_sha256,
                1 if has_product_contract else 0,
                json.dumps(materials_meta, ensure_ascii=False),
                now,
                now,
            ),
        )
        row = cur.execute(
            "SELECT * FROM submissions WHERE submission_id = ?",
            (submission_id,),
        ).fetchone()
    return dict(row)


def create_execution_record(
    conn: sqlite3.Connection,
    *,
    execution_id: str,
    submission_id: str,
    kb_snapshot_id: str,
    execution_mode: str,
    requested_model: str,
    temperature: float,
    max_tokens_budget: int,
    applied_confidence_threshold: float,
    trace_rel_path: str,
) -> None:
    now = _utc_iso()
    with immediate_transaction(conn) as cur:
        cur.execute(
            """
            INSERT INTO agent_executions (
                execution_id, submission_id, kb_snapshot_id, execution_mode,
                task_status, degraded_mode, requested_model, temperature,
                max_tokens_budget, applied_confidence_threshold, trace_jsonl_path, started_at
            ) VALUES (?, ?, ?, ?, 'running', 0, ?, ?, ?, ?, ?, ?)
            """,
            (
                execution_id,
                submission_id,
                kb_snapshot_id,
                execution_mode,
                requested_model,
                temperature,
                max_tokens_budget,
                applied_confidence_threshold,
                trace_rel_path,
                now,
            ),
        )


def finalize_execution_and_findings(
    conn: sqlite3.Connection,
    *,
    execution_id: str,
    task_status: str,
    degraded_mode: bool,
    response_model: str | None,
    usage: dict[str, int],
    l2_signal_count: int,
    l3_suppressed_count: int,
    l4_guard_action_count: int,
    latency_ms: int,
    guardrail_summary: list[dict[str, Any]],
    trace_sha256: str,
    findings: list[VerifiedFinding],
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    now = _utc_iso()
    with immediate_transaction(conn) as cur:
        cur.execute(
            """
            UPDATE agent_executions
               SET task_status = ?,
                   degraded_mode = ?,
                   response_model = ?,
                   input_tokens = ?,
                   cached_tokens = ?,
                   reasoning_tokens = ?,
                   output_tokens = ?,
                   total_tokens = ?,
                   l2_signal_count = ?,
                   l3_suppressed_count = ?,
                   l4_guard_action_count = ?,
                   final_finding_count = ?,
                   latency_ms = ?,
                   guardrail_summary_json = ?,
                   trace_sha256 = ?,
                   error_code = ?,
                   error_message = ?,
                   finished_at = ?
             WHERE execution_id = ?
            """,
            (
                task_status,
                1 if degraded_mode else 0,
                response_model,
                usage.get("input_tokens", 0),
                usage.get("cached_tokens", 0),
                usage.get("reasoning_tokens", 0),
                usage.get("output_tokens", 0),
                usage.get("total_tokens", 0),
                l2_signal_count,
                l3_suppressed_count,
                l4_guard_action_count,
                len(findings),
                latency_ms,
                json.dumps(guardrail_summary, ensure_ascii=False),
                trace_sha256,
                error_code,
                error_message,
                now,
                execution_id,
            ),
        )
        for f in findings:
            cur.execute(
                """
                INSERT INTO audit_findings (
                    finding_id, execution_id, display_code, finding_type,
                    source_channel, severity, confidence_score, exact_quote,
                    occurrence_index, start_offset, end_offset, quote_verified,
                    clause_id, legal_basis_label, related_penalty_id, triggered_rule_id,
                    analysis, suggested_fix, human_decision, human_final_fix,
                    human_note, decision_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f.finding_id,
                    execution_id,
                    f.display_code,
                    f.finding_type,
                    f.source_channel,
                    f.severity,
                    f.confidence_score,
                    f.exact_quote,
                    f.occurrence_index,
                    f.start_offset,
                    f.end_offset,
                    1 if f.quote_verified else 0,
                    f.clause_id,
                    f.legal_basis_label,
                    f.related_penalty_id,
                    f.triggered_rule_id,
                    f.analysis,
                    f.suggested_fix,
                    f.human_decision,
                    f.human_final_fix,
                    f.human_note,
                    f.decision_version,
                    now,
                    now,
                ),
            )


def get_execution_bundle(conn: sqlite3.Connection, execution_id: str) -> dict[str, Any] | None:
    exec_row = conn.execute(
        "SELECT * FROM agent_executions WHERE execution_id = ?",
        (execution_id,),
    ).fetchone()
    if exec_row is None:
        return None
    sub_row = conn.execute(
        "SELECT * FROM submissions WHERE submission_id = ?",
        (exec_row["submission_id"],),
    ).fetchone()
    kb_row = conn.execute(
        "SELECT * FROM kb_version_snapshots WHERE snapshot_id = ?",
        (exec_row["kb_snapshot_id"],),
    ).fetchone()
    finding_rows = conn.execute(
        "SELECT * FROM audit_findings WHERE execution_id = ? ORDER BY display_code ASC",
        (execution_id,),
    ).fetchall()
    opinion_row = conn.execute(
        "SELECT * FROM opinion_documents WHERE execution_id = ? ORDER BY opinion_version_no DESC LIMIT 1",
        (execution_id,),
    ).fetchone()
    return {
        "execution": dict(exec_row),
        "submission": dict(sub_row) if sub_row else None,
        "kb_snapshot": dict(kb_row) if kb_row else None,
        "findings": [dict(r) for r in finding_rows],
        "opinion": dict(opinion_row) if opinion_row else None,
    }


def adjudicate_finding_atomic(
    conn: sqlite3.Connection,
    *,
    finding_id: str,
    req: AdjudicateRequest,
) -> dict[str, Any]:
    now = _utc_iso()
    with immediate_transaction(conn) as cur:
        current = cur.execute(
            "SELECT * FROM audit_findings WHERE finding_id = ?",
            (finding_id,),
        ).fetchone()
        if current is None:
            raise KeyError(f"Finding {finding_id} not found")

        if req.decision == "accepted":
            # Fidelity guard: plain 'accepted' MUST ONLY use AI's original suggested_fix.
            # Any custom modification text MUST go through 'edited'.
            if req.human_final_fix is not None and req.human_final_fix.strip() not in ("", current["suggested_fix"].strip()):
                raise ValueError("直接采纳（accepted）不得携带改写文本，修改意见请走“编辑后采纳”（edited）")
            final_fix = current["suggested_fix"]
            reject_tag = None
            note_val = req.human_note
        elif req.decision == "edited":
            cleaned = (req.human_final_fix or "").strip()
            if not cleaned:
                raise ValueError("编辑后采纳必须填写审查员确认的修改意见文本")
            final_fix = cleaned
            reject_tag = None
            note_val = req.human_note
        elif req.decision == "rejected":
            if req.reject_reason_tag is None:
                raise ValueError("驳回误报必须主动选择驳回原因分类")
            final_fix = None
            reject_tag = req.reject_reason_tag
            note_val = (req.human_note or "").strip() or None
        else:
            final_fix = None
            reject_tag = None
            note_val = None

        cur.execute(
            """
            UPDATE audit_findings
               SET human_decision = ?,
                   human_final_fix = ?,
                   human_note = ?,
                   decision_version = decision_version + 1,
                   updated_at = ?
             WHERE finding_id = ?
               AND decision_version = ?
            """,
            (
                req.decision,
                final_fix,
                note_val,
                now,
                finding_id,
                req.expected_version,
            ),
        )
        if cur.rowcount != 1:
            raise OptimisticLockConflictError(
                f"并发版本冲突：当前版本已变为 {current['decision_version']}，请求预期版本为 {req.expected_version}"
            )

        new_version = req.expected_version + 1
        cur.execute(
            """
            INSERT INTO adjudication_logs (
                log_id, finding_id, execution_id, reviewer_name,
                prev_decision, new_decision, decision_version_after,
                ai_original_fix, human_edited_fix, reject_reason_tag,
                reviewer_comment, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"ADJL-{uuid.uuid4().hex[:12]}",
                finding_id,
                current["execution_id"],
                req.reviewer_name,
                current["human_decision"],
                req.decision,
                new_version,
                current["suggested_fix"],
                final_fix,
                reject_tag,
                note_val,
                now,
            ),
        )

        # Invalidate active opinion for this execution WITHOUT clobbering historical 'dispatched' status/timestamp
        cur.execute(
            """
            UPDATE opinion_documents
               SET is_invalidated = 1,
                   invalidated_at = ?,
                   invalidation_reason = '审查员已变更发现项裁决结果，原意见书版本已归档失效，请重新生成新版本',
                   updated_at = ?
             WHERE execution_id = ?
               AND is_invalidated = 0
            """,
            (now, now, current["execution_id"]),
        )
        opinion_invalidated = cur.rowcount > 0

        updated = cur.execute(
            "SELECT * FROM audit_findings WHERE finding_id = ?",
            (finding_id,),
        ).fetchone()
    return {"finding": dict(updated), "opinion_invalidated": opinion_invalidated}


def upsert_opinion_document(
    conn: sqlite3.Connection,
    *,
    submission_id: str,
    execution_id: str,
    kb_snapshot_id: str,
    applicant_dept: str,
    review_dept: str,
    conclusion: str,
    counts: dict[str, int],
    confirmed_finding_ids: list[str],
    confirmed_items: list[dict[str, Any]],
    rectification_deadline: str,
    manual_check_reminder: str,
    dispatch_status: str,
) -> dict[str, Any]:
    now = _utc_iso()
    date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
    with immediate_transaction(conn) as cur:
        existing = cur.execute(
            """
            SELECT * FROM opinion_documents
             WHERE execution_id = ?
             ORDER BY opinion_version_no DESC
             LIMIT 1
            """,
            (execution_id,),
        ).fetchone()

        # Dispatched & non-invalidated opinions are strictly READ-ONLY!
        if existing is not None and existing["dispatch_status"] == "dispatched" and int(existing["is_invalidated"]) == 0:
            raise OpinionReadOnlyError("当前《消保审查意见书》已正式签发并锁定只读，不可覆盖回草稿态。")

        # Insert a brand-new version row when no opinion exists OR when previous dispatched version was invalidated
        if existing is None or existing["dispatch_status"] == "dispatched":
            opinion_id = f"OPN-{uuid.uuid4().hex[:12]}"
            version_no = 1 if existing is None else int(existing["opinion_version_no"]) + 1
            short_code = execution_id[-6:].upper()
            v_suffix = "" if version_no == 1 else f"-V{version_no}"
            doc_no = f"消保审意〔2026〕第{date_part}-{short_code}{v_suffix}号"
            version_tag = f"{opinion_id}@v{version_no}"
            marked_at = now if dispatch_status in ("marked", "dispatched") else None
            dispatched_at = now if dispatch_status == "dispatched" else None
            target_depts = [applicant_dept] if dispatch_status == "dispatched" else []
            cur.execute(
                """
                INSERT INTO opinion_documents (
                    opinion_id, doc_no, opinion_version_no, version_tag,
                    submission_id, execution_id, kb_snapshot_id, applicant_dept,
                    review_dept, conclusion, pending_count_at_issue,
                    accepted_count_at_issue, edited_count_at_issue, rejected_count_at_issue,
                    confirmed_finding_ids_json, confirmed_items_snapshot_json,
                    rectification_deadline, manual_check_reminder,
                    is_invalidated, invalidated_at, invalidation_reason,
                    dispatch_status, marked_at, dispatched_at,
                    dispatched_target_depts_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, ?, ?, ?, ?, ?, ?)
                """,
                (
                    opinion_id,
                    doc_no,
                    version_no,
                    version_tag,
                    submission_id,
                    execution_id,
                    kb_snapshot_id,
                    applicant_dept,
                    review_dept,
                    conclusion,
                    counts["pending"],
                    counts["accepted"],
                    counts["edited"],
                    counts["rejected"],
                    json.dumps(confirmed_finding_ids, ensure_ascii=False),
                    json.dumps(confirmed_items, ensure_ascii=False),
                    rectification_deadline,
                    manual_check_reminder,
                    dispatch_status,
                    marked_at,
                    dispatched_at,
                    json.dumps(target_depts, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        else:
            # Updating an existing un-dispatched draft row (never had a dispatched_at receipt)
            opinion_id = existing["opinion_id"]
            version_no = int(existing["opinion_version_no"])
            version_tag = existing["version_tag"]
            marked_at = now if dispatch_status in ("marked", "dispatched") else None
            dispatched_at = now if dispatch_status == "dispatched" else None
            target_depts = [applicant_dept] if dispatch_status == "dispatched" else []
            cur.execute(
                """
                UPDATE opinion_documents
                   SET review_dept = ?,
                       conclusion = ?,
                       pending_count_at_issue = ?,
                       accepted_count_at_issue = ?,
                       edited_count_at_issue = ?,
                       rejected_count_at_issue = ?,
                       confirmed_finding_ids_json = ?,
                       confirmed_items_snapshot_json = ?,
                       rectification_deadline = ?,
                       manual_check_reminder = ?,
                       is_invalidated = 0,
                       invalidated_at = NULL,
                       invalidation_reason = NULL,
                       dispatch_status = ?,
                       marked_at = ?,
                       dispatched_at = ?,
                       dispatched_target_depts_json = ?,
                       updated_at = ?
                 WHERE opinion_id = ?
                """,
                (
                    review_dept,
                    conclusion,
                    counts["pending"],
                    counts["accepted"],
                    counts["edited"],
                    counts["rejected"],
                    json.dumps(confirmed_finding_ids, ensure_ascii=False),
                    json.dumps(confirmed_items, ensure_ascii=False),
                    rectification_deadline,
                    manual_check_reminder,
                    dispatch_status,
                    marked_at,
                    dispatched_at,
                    json.dumps(target_depts, ensure_ascii=False),
                    now,
                    opinion_id,
                ),
            )

        saved = cur.execute(
            "SELECT * FROM opinion_documents WHERE opinion_id = ?",
            (opinion_id,),
        ).fetchone()
    return dict(saved)


def insert_eval_run_record(conn: sqlite3.Connection, record: dict[str, Any]) -> None:
    now = _utc_iso()
    with immediate_transaction(conn) as cur:
        cur.execute(
            """
            INSERT OR REPLACE INTO eval_runs (
                eval_batch_id, batch_group_id, run_stage, execution_mode,
                kb_snapshot_id, dataset_version, requested_model, response_model,
                temperature, applied_confidence_threshold, total_assertions,
                non_compliant_raw_recall_hits, non_compliant_grounded_recall_hits,
                non_compliant_recall_denominator, false_positive_hits,
                false_positive_denominator, citation_applicability_passes,
                citation_applicable_denominator, quote_grounding_passes,
                quote_grounding_denominator, needs_evidence_hits,
                needs_evidence_denominator, guardrail_fault_injection_passed,
                failed_call_count, avg_latency_ms, metrics_summary_json,
                detail_jsonl_path, created_at
            ) VALUES (
                :eval_batch_id, :batch_group_id, :run_stage, :execution_mode,
                :kb_snapshot_id, :dataset_version, :requested_model, :response_model,
                :temperature, :applied_confidence_threshold, :total_assertions,
                :non_compliant_raw_recall_hits, :non_compliant_grounded_recall_hits,
                :non_compliant_recall_denominator, :false_positive_hits,
                :false_positive_denominator, :citation_applicability_passes,
                :citation_applicable_denominator, :quote_grounding_passes,
                :quote_grounding_denominator, :needs_evidence_hits,
                :needs_evidence_denominator, :guardrail_fault_injection_passed,
                :failed_call_count, :avg_latency_ms, :metrics_summary_json,
                :detail_jsonl_path, :created_at
            )
            """,
            {**record, "created_at": now},
        )


def get_sessions_list(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """
    GET /api/sessions 聚合查询：
    返回所有 controlled_harness 会话（排除 eval sandbox），
    附带 pending/confirmed/rejected 计数与计算好的 business_status。
    """
    rows = conn.execute(
        """
        SELECT
            ae.execution_id,
            ae.submission_id,
            ae.started_at   AS created_at,
            ae.task_status,
            s.title,
            s.applicant_dept,
            s.channel_desc,
            s.source_type,
            COUNT(af.finding_id)                                        AS total_findings,
            SUM(CASE WHEN af.human_decision = 'pending'  THEN 1 ELSE 0 END) AS pending_count,
            SUM(CASE WHEN af.human_decision IN ('accepted','edited') THEN 1 ELSE 0 END) AS confirmed_count,
            SUM(CASE WHEN af.human_decision = 'rejected' THEN 1 ELSE 0 END) AS rejected_count,
            od.dispatch_status      AS opinion_status,
            od.opinion_version_no,
            od.is_invalidated       AS opinion_is_invalidated
        FROM agent_executions ae
        JOIN submissions s ON s.submission_id = ae.submission_id
        LEFT JOIN audit_findings af ON af.execution_id = ae.execution_id
        LEFT JOIN (
            SELECT execution_id, dispatch_status, opinion_version_no, is_invalidated
            FROM opinion_documents
            WHERE (execution_id, opinion_version_no) IN (
                SELECT execution_id, MAX(opinion_version_no)
                FROM opinion_documents GROUP BY execution_id
            )
        ) od ON od.execution_id = ae.execution_id
        WHERE ae.execution_mode = 'controlled_harness'
          AND NOT (s.applicant_dept = '评测基准沙箱' AND s.title LIKE '[EVAL-%] %')
        GROUP BY ae.execution_id
        ORDER BY ae.started_at DESC
        """,
    ).fetchall()

    result = []
    for r in rows:
        d = dict(r)
        d["opinion_is_invalidated"] = bool(d["opinion_is_invalidated"]) if d["opinion_is_invalidated"] is not None else False
        # Compute business_status
        if d["task_status"] in ("running", "pending"):
            bs = "auditing"
        elif (d["pending_count"] or 0) > 0:
            bs = "pending_review"
        elif d["opinion_status"] == "dispatched" and not d["opinion_is_invalidated"]:
            bs = "opinion_dispatched"
        elif d["opinion_is_invalidated"]:
            bs = "opinion_stale"
        else:
            bs = "ready_for_opinion"
        d["business_status"] = bs
        result.append(d)
    return result
