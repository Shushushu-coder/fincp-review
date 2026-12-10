from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any

from app.config import Settings
from app.db.repositories import (
    create_execution_record,
    finalize_execution_and_findings,
    get_execution_bundle,
    insert_submission_snapshot,
)
from app.db.trace_store import TraceLogger
from app.llm.base import LLMProvider, LLMProviderError
from app.pipeline.l0_scene import KnowledgeBundle
from app.pipeline.l1_ingest import ingest_materials
from app.pipeline.l2_rules import run_rule_sieve
from app.pipeline.l3_harness import run_controlled_llm_harness, run_raw_llm_baseline
from app.pipeline.l4_guardrails import (
    build_raw_llm_unfiltered_findings,
    build_rule_only_findings,
    run_post_guardrails,
)
from app.schemas.domain import GuardrailEvent, SubmissionCreateRequest, VerifiedFinding


def enrich_finding_dict(row: dict[str, Any], bundle: KnowledgeBundle) -> dict[str, Any]:
    out = dict(row)
    out["quote_verified"] = bool(row["quote_verified"])
    cid = row.get("clause_id")
    clause_obj = bundle.clauses_by_id.get(cid) if cid else None
    out["clause_official_text"] = clause_obj.official_text if clause_obj else None
    pid = row.get("related_penalty_id")
    pen_obj = bundle.penalties_by_id.get(pid) if pid else None
    out["penalty_warning_text"] = (
        f"【同业处罚参考 · {pen_obj.penalized_entity}（{pen_obj.decision_doc_no}）】{pen_obj.violation_facts}"
        if pen_obj
        else None
    )
    return out


def format_execution_response(raw_bundle: dict[str, Any], kb_bundle: KnowledgeBundle) -> dict[str, Any]:
    exec_dict = dict(raw_bundle["execution"])
    exec_dict["degraded_mode"] = bool(exec_dict["degraded_mode"])
    exec_dict["guardrail_summary"] = json.loads(exec_dict.get("guardrail_summary_json") or "[]")

    sub_dict = dict(raw_bundle["submission"]) if raw_bundle["submission"] else {}
    if sub_dict:
        sub_dict["has_product_contract"] = bool(sub_dict["has_product_contract"])
        sub_dict["materials_meta"] = json.loads(sub_dict.get("materials_meta_json") or "[]")

    kb_dict = dict(raw_bundle["kb_snapshot"]) if raw_bundle["kb_snapshot"] else {}
    if kb_dict:
        kb_dict["target_departments"] = json.loads(kb_dict.get("target_departments_json") or "[]")
        kb_dict["diff_stat"] = json.loads(kb_dict.get("diff_stat_json") or "{}")

    opinion_dict = None
    if raw_bundle["opinion"]:
        op = dict(raw_bundle["opinion"])
        op["is_invalidated"] = bool(op["is_invalidated"])
        op["confirmed_items"] = json.loads(op.get("confirmed_items_snapshot_json") or "[]")
        op["confirmed_finding_ids"] = json.loads(op.get("confirmed_finding_ids_json") or "[]")
        op["dispatched_target_depts"] = json.loads(op.get("dispatched_target_depts_json") or "[]")
        opinion_dict = op

    findings = [enrich_finding_dict(f, kb_bundle) for f in raw_bundle["findings"]]

    if opinion_dict is not None:
        c_items = opinion_dict["confirmed_items"]
        if len(c_items) == 0:
            opinion_dict["zero_confirmed_mode"] = (
                "initially_clean" if len(findings) == 0 else "all_rejected_by_human"
            )
            opinion_dict["recommended_conclusion"] = "approve"
        else:
            opinion_dict["zero_confirmed_mode"] = "has_confirmed_items"
            has_high_nc = any(
                it.get("finding_type") == "non_compliant" and it.get("severity") == "high"
                for it in c_items
            )
            opinion_dict["recommended_conclusion"] = (
                "return_for_revision" if has_high_nc else "conditional_approve"
            )

    return {
        "execution": exec_dict,
        "submission": sub_dict,
        "kb_snapshot": kb_dict,
        "findings": findings,
        "opinion": opinion_dict,
    }


def execute_audit_pipeline(
    *,
    conn: sqlite3.Connection,
    settings: Settings,
    bundle: KnowledgeBundle,
    provider: LLMProvider | None,
    req: SubmissionCreateRequest,
    kb_snapshot_id_override: str | None = None,
    demo_rule_only: bool = False,
) -> dict[str, Any]:
    """
    Unified audit orchestrator shared by the online workbench and offline EvalRunner.
    Supports:
      - controlled_harness (Ours: L1 -> L2 -> L3 -> L4 + fallback protection)
      - rule_only (Baseline-1: L1 -> L2 pure keyword & disclosure rules)
      - raw_llm (Baseline-2: L1 -> single-shot raw LLM, threshold=0.0, no controlled clauses/repair)
    """
    t0 = time.perf_counter()

    # L1: Material ingestion & >= 20 effective chars guard
    canonical = ingest_materials(req.materials)

    sub_uid = uuid.uuid4().hex[:10].upper()
    submission_id = f"SUB-{sub_uid}"
    submission_group_id = f"SUBGRP-{sub_uid}"
    version_tag = f"{submission_id}@v1-init"

    insert_submission_snapshot(
        conn,
        submission_id=submission_id,
        submission_group_id=submission_group_id,
        revision_no=1,
        version_tag=version_tag,
        scene_id=bundle.scene.scene_id,
        title=req.title,
        applicant_dept=req.applicant_dept,
        channel_desc=req.channel_desc,
        source_type=req.source_type,
        preset_sample_code=req.preset_sample_code,
        raw_text=canonical.raw_text,
        content_sha256=canonical.content_sha256,
        has_product_contract=canonical.has_verifiable_contract_text,
        materials_meta=canonical.materials_meta,
    )

    kb_snapshot_id = kb_snapshot_id_override or bundle.snapshot_id
    execution_id = f"EXEC-{uuid.uuid4().hex[:12].upper()}"
    trace_logger = TraceLogger(settings.traces_dir, execution_id, bundle.version_tag)
    trace_rel_path = f"data/traces/{execution_id}.jsonl"

    mode = req.execution_mode
    if mode == "rule_only":
        requested_model = "none"
        applied_threshold = 0.0
    elif mode == "raw_llm":
        requested_model = provider.default_model if provider else settings.deepseek_model
        applied_threshold = 0.0
    else:
        requested_model = "none" if demo_rule_only else (provider.default_model if provider else settings.deepseek_model)
        applied_threshold = bundle.scene.confidence_threshold

    create_execution_record(
        conn,
        execution_id=execution_id,
        submission_id=submission_id,
        kb_snapshot_id=kb_snapshot_id,
        execution_mode=mode,
        requested_model=requested_model,
        temperature=settings.llm_temperature,
        max_tokens_budget=settings.llm_max_tokens,
        applied_confidence_threshold=applied_threshold,
        trace_rel_path=trace_rel_path,
    )

    trace_logger.append(
        "L1_INGEST",
        "submission_canonicalized",
        {
            "submission_id": submission_id,
            "content_sha256": canonical.content_sha256,
            "char_length": len(canonical.raw_text),
            "has_verifiable_contract_text": canonical.has_verifiable_contract_text,
            "execution_mode": mode,
        },
    )

    findings: list[VerifiedFinding] = []
    events: list[GuardrailEvent] = []
    usage: dict[str, int] = {}
    response_model: str | None = None
    degraded_mode = False
    task_status = "completed"
    error_code: str | None = None
    error_message: str | None = None
    l2_count = 0
    l3_suppressed_count = 0

    if mode == "rule_only":
        rule_signals = run_rule_sieve(
            canonical,
            bundle.rules,
            include_prerequisite_rules=False,
        )
        l2_count = len(rule_signals)
        trace_logger.append(
            "L2_RULE",
            "rule_only_signals",
            {"signals": [s.model_dump() for s in rule_signals]},
        )
        findings = build_rule_only_findings(
            execution_id=execution_id,
            raw_text=canonical.raw_text,
            bundle=bundle,
            rule_signals=rule_signals,
        )

    elif mode == "raw_llm":
        if provider is None:
            raise LLMProviderError("LLMProvider 未初始化，无法运行 raw_llm 模式")
        try:
            llm_out = run_raw_llm_baseline(
                provider=provider,
                submission=canonical,
                temperature=settings.llm_temperature,
                max_tokens=settings.llm_max_tokens,
            )
            response_model = llm_out.completion.response_model
            usage = llm_out.completion.usage
            trace_logger.append(
                "L3_RAW_LLM",
                "llm_raw_completion",
                {
                    "requested_model": llm_out.completion.requested_model,
                    "response_model": response_model,
                    "reasoning_content": llm_out.completion.reasoning_content,
                    "raw_content": llm_out.completion.raw_content,
                    "usage": usage,
                },
            )
            findings = build_raw_llm_unfiltered_findings(
                execution_id=execution_id,
                raw_text=canonical.raw_text,
                llm_findings=llm_out.findings,
            )
        except Exception as exc:
            task_status = "failed"
            error_code = "RAW_LLM_CALL_FAILED"
            error_message = str(exc)
            trace_logger.append("FALLBACK", "raw_llm_failed", {"error": error_message})

    else:
        # Mode 3: controlled_harness (Ours)
        rule_signals = run_rule_sieve(
            canonical,
            bundle.rules,
            include_prerequisite_rules=True,
        )
        l2_count = len(rule_signals)
        trace_logger.append(
            "L2_RULE",
            "rule_sieve_completed",
            {"signal_count": l2_count, "signals": [s.model_dump() for s in rule_signals]},
        )

        if demo_rule_only:
            findings = build_rule_only_findings(
                execution_id=execution_id,
                raw_text=canonical.raw_text,
                bundle=bundle,
                rule_signals=rule_signals,
            )
        elif provider is None:
            degraded_mode = True
            task_status = "degraded_fallback"
            error_code = "LLM_PROVIDER_MISSING"
            error_message = "未配置模型密钥，已自动降级为 L2 确定性规则保底审查"
            findings = build_rule_only_findings(
                execution_id=execution_id,
                raw_text=canonical.raw_text,
                bundle=bundle,
                rule_signals=rule_signals,
            )
            events.append(
                GuardrailEvent(
                    stage="FALLBACK",
                    event_type="degraded_to_rule_only",
                    summary=error_message,
                )
            )
        else:
            try:
                llm_out = run_controlled_llm_harness(
                    provider=provider,
                    bundle=bundle,
                    submission=canonical,
                    rule_signals=rule_signals,
                    temperature=settings.llm_temperature,
                    max_tokens=settings.llm_max_tokens,
                )
                response_model = llm_out.completion.response_model
                usage = llm_out.completion.usage
                l3_suppressed_count = len(llm_out.suppressed_signals)
                trace_logger.append(
                    "L3_LLM_REASON",
                    "llm_controlled_completion",
                    {
                        "requested_model": llm_out.completion.requested_model,
                        "response_model": response_model,
                        "injected_clause_ids": [c.clause_id for c in bundle.get_scoped_effective_clauses()],
                        "reasoning_content": llm_out.completion.reasoning_content,
                        "raw_content": llm_out.completion.raw_content,
                        "usage": usage,
                    },
                )
                findings, events = run_post_guardrails(
                    execution_id=execution_id,
                    raw_text=canonical.raw_text,
                    bundle=bundle,
                    rule_signals=rule_signals,
                    llm_findings=llm_out.findings,
                    suppressed_signals=llm_out.suppressed_signals,
                    confidence_threshold=applied_threshold,
                )
                trace_logger.append(
                    "L4_GUARDRAILS",
                    "post_guardrails_completed",
                    {
                        "guardrail_events": [e.model_dump() for e in events],
                        "verified_finding_count": len(findings),
                    },
                )
            except Exception as exc:
                degraded_mode = True
                task_status = "degraded_fallback"
                error_code = "LLM_HARNESS_DEGRADED"
                error_message = f"模型服务异常，已平滑切换至确定性规则保底：{exc}"
                findings = build_rule_only_findings(
                    execution_id=execution_id,
                    raw_text=canonical.raw_text,
                    bundle=bundle,
                    rule_signals=rule_signals,
                )
                events.append(
                    GuardrailEvent(
                        stage="FALLBACK",
                        event_type="degraded_to_rule_only",
                        summary=error_message,
                    )
                )
                trace_logger.append("FALLBACK", "degraded_to_rule_only", {"error": error_message})

    total_latency_ms = int((time.perf_counter() - t0) * 1000)
    trace_sha256 = trace_logger.finalize_sha256()

    l4_action_count = sum(1 for e in events if e.stage.startswith("L4_"))
    finalize_execution_and_findings(
        conn,
        execution_id=execution_id,
        task_status=task_status,
        degraded_mode=degraded_mode,
        response_model=response_model,
        usage=usage,
        l2_signal_count=l2_count,
        l3_suppressed_count=l3_suppressed_count,
        l4_guard_action_count=l4_action_count,
        latency_ms=total_latency_ms,
        guardrail_summary=[e.model_dump() for e in events],
        trace_sha256=trace_sha256,
        findings=findings,
        error_code=error_code,
        error_message=error_message,
    )

    saved_bundle = get_execution_bundle(conn, execution_id)
    assert saved_bundle is not None
    return format_execution_response(saved_bundle, bundle)
