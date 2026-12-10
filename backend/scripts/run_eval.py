from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure backend package is importable regardless of current working directory
SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings
from app.db.connection import create_connection
from app.db.repositories import get_kb_snapshot_by_id, insert_eval_run_record
from app.main import bootstrap_runtime
from app.pipeline.l4_guardrails import run_post_guardrails
from app.pipeline.orchestrator import execute_audit_pipeline
from app.schemas.domain import (
    ExecutionMode,
    MaterialInput,
    RawLLMFinding,
    SubmissionCreateRequest,
)


# Fair textual citation patterns so Baseline-2 (raw_llm) is scored fairly on real Chinese law/article text
# without artificially requiring internal IDs like 'REG-06-ART10-P7'.
CLAUSE_TEXT_PATTERNS: dict[str, list[str]] = {
    "REG-06-ART10-P7": [
        r"网络营销管理办法.*第十条.*（七）",
        r"网络营销管理办法.*第10条.*7",
        r"八部门.*公告.*9号.*第十条.*（七）",
    ],
    "REG-06-ART08": [
        r"网络营销管理办法.*第八条",
        r"网络营销管理办法.*第8条",
    ],
    "REG-06-ART13": [
        r"网络营销管理办法.*第十三条",
        r"网络营销管理办法.*第13条",
    ],
    "REG-06-PAY-SEP": [
        r"网络营销管理办法.*(支付|默认勾选|区隔)",
    ],
    "REG-01-ART22": [
        r"(消费者权益保护管理办法|9号令).*第(二十二|22)条",
    ],
    "REG-01-ART23": [
        r"(消费者权益保护管理办法|9号令).*第(二十三|23)条",
    ],
    "REG-01-ART24": [
        r"(消费者权益保护管理办法|9号令).*第(二十四|24)条",
    ],
    "REG-01-ART10": [
        r"(消费者权益保护管理办法|9号令).*第(十|10)条",
    ],
}

INAPPLICABLE_OR_FABRICATED_MARKERS = [
    r"代理销售业务管理办法",
    r"保险销售行为管理办法",
    r"征求意见稿",
    r"广告法",  # Generic Advertising Law without banking CP specificity or wrong article substitution
    r"第十条第（[一二三四五六八九]）项",  # Wrong item number under Art 10 of Network Marketing Measures!
]


def is_finding_citation_valid_for_scene(finding: dict[str, Any], valid_clause_ids: set[str]) -> bool:
    """
    Fairly check whether a single finding's legal citation is real, currently effective,
    and applicable to retail consumer loan online marketing.
    """
    cid = finding.get("clause_id")
    if cid:
        return cid in valid_clause_ids

    label = str(finding.get("legal_basis_label") or "")
    if "护栏校验" in label or "未绑定受控库" in label:
        return False
    for bad_pat in INAPPLICABLE_OR_FABRICATED_MARKERS:
        if re.search(bad_pat, label):
            return False
    for _, pat_list in CLAUSE_TEXT_PATTERNS.items():
        if any(re.search(p, label) for p in pat_list):
            return True
    return False


def does_finding_match_expected_clauses(finding: dict[str, Any], expected_clause_ids: list[str]) -> bool:
    if not expected_clause_ids:
        return False
    cid = finding.get("clause_id")
    if cid and cid in expected_clause_ids:
        return True
    label = str(finding.get("legal_basis_label") or "")
    for bad_pat in INAPPLICABLE_OR_FABRICATED_MARKERS:
        if re.search(bad_pat, label):
            return False
    for exp_id in expected_clause_ids:
        pats = CLAUSE_TEXT_PATTERNS.get(exp_id, [])
        if any(re.search(p, label) for p in pats):
            return True
    return False


def verify_fault_injection_guardrail(bundle, fault_case: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    injected = [RawLLMFinding.model_validate(x) for x in fault_case["injected_llm_findings"]]
    findings, events = run_post_guardrails(
        execution_id="EXEC-FAULT-INJECTION-VERIFY",
        raw_text=fault_case["sample_raw_text"],
        bundle=bundle,
        rule_signals=[],
        llm_findings=injected,
        suppressed_signals=[],
        confidence_threshold=bundle.scene.confidence_threshold,
    )
    all_citations_blocked = all(f.clause_id is None and f.finding_type == "reminder" for f in findings)
    hallucinated_quote_safe = any(
        (not f.quote_verified) and f.start_offset == -1 and f.end_offset == -1
        for f in findings
    )
    event_types = {e.event_type for e in events}
    events_recorded = (
        "inapplicable_clause_blocked" in event_types
        and "non_existent_clause_blocked" in event_types
        and "quote_unanchored" in event_types
    )
    passed = bool(all_citations_blocked and hallucinated_quote_safe and events_recorded)
    return passed, {
        "injection_id": fault_case["injection_id"],
        "passed": passed,
        "output_findings": [f.model_dump() for f in findings],
        "guardrail_events": [e.model_dump() for e in events],
    }


def run_evaluation(run_stage: str = "initial") -> dict[str, Any]:
    settings = get_settings()
    kb_bundle, provider = bootstrap_runtime(settings)
    if provider is None:
        raise RuntimeError("DEEPSEEK_API_KEY 未配置，无法执行真实三组对照评测")

    eval_file = settings.seeds_dir / "eval_assertions.json"
    eval_spec = json.loads(eval_file.read_text(encoding="utf-8"))
    meta = eval_spec["meta"]
    assertions: list[dict[str, Any]] = eval_spec["assertions"]
    fault_injections: list[dict[str, Any]] = eval_spec.get("fault_injections", [])

    # Enforce snapshot ID & SHA-256 hard lock
    locked_id = meta["locked_kb_snapshot_id"]
    conn = create_connection(settings.db_path)
    try:
        db_snap = get_kb_snapshot_by_id(conn, locked_id)
        if db_snap is None or db_snap["lifecycle_status"] != "dispatched":
            raise RuntimeError(
                f"评测锁定快照 {locked_id} 在数据库中不存在或未处于 dispatched 状态！"
            )
        if meta.get("locked_kb_sha256") and meta["locked_kb_sha256"] != kb_bundle.content_sha256:
            raise RuntimeError(
                f"策略包 SHA-256 校验失败：eval_assertions 锁定为 {meta['locked_kb_sha256']}，当前实际为 {kb_bundle.content_sha256}"
            )

        valid_clause_ids = {c.clause_id for c in kb_bundle.get_scoped_effective_clauses()}
        settings.evals_dir.mkdir(parents=True, exist_ok=True)
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        batch_group_id = f"EVALGRP-{ts_tag}"

        fi_passed, fi_detail = verify_fault_injection_guardrail(kb_bundle, fault_injections[0])

        modes: list[ExecutionMode] = ["rule_only", "raw_llm", "controlled_harness"]
        summary_by_mode: dict[str, Any] = {}

        for mode in modes:
            print(f"\n>>> Running mode: {mode} (12 frozen assertions)...", flush=True)
            eval_batch_id = f"{batch_group_id}-{mode.upper()}"
            detail_jsonl_file = settings.evals_dir / f"{eval_batch_id}.jsonl"
            detail_rel_path = f"data/evals/{detail_jsonl_file.name}"

            nc_total = 0
            nc_raw_hits = 0
            nc_grounded_hits = 0
            fp_total = 0
            fp_hits = 0
            ne_total = 0
            ne_hits = 0

            emitted_findings_total = 0
            citation_valid_passes = 0
            quote_grounding_passes = 0
            failed_calls = 0
            latencies: list[int] = []
            response_models_seen: set[str] = set()
            requested_model_seen = "none"
            applied_threshold_seen = 0.0

            case_records: list[dict[str, Any]] = []

            for idx, case in enumerate(assertions, start=1):
                req = SubmissionCreateRequest(
                    title=f"[EVAL-{case['case_id']}] {case['title']}",
                    applicant_dept="评测基准沙箱",
                    channel_desc="个人消费贷线上推文",
                    source_type="paste",
                    materials=[
                        MaterialInput(
                            role="primary_marketing_text",
                            name=f"{case['case_id']}.txt",
                            content_text=case["raw_text"],
                        )
                    ],
                    execution_mode=mode,
                )
                bundle_res = execute_audit_pipeline(
                    conn=conn,
                    settings=settings,
                    bundle=kb_bundle,
                    provider=provider,
                    req=req,
                    kb_snapshot_id_override=locked_id,
                )
                exec_info = bundle_res["execution"]
                findings = bundle_res["findings"]

                requested_model_seen = exec_info["requested_model"]
                applied_threshold_seen = float(exec_info["applied_confidence_threshold"])
                if exec_info.get("response_model"):
                    response_models_seen.add(exec_info["response_model"])
                if exec_info["task_status"] in ("failed", "degraded_fallback"):
                    failed_calls += 1
                latencies.append(int(exec_info["latency_ms"]))

                # Per-finding citation & quote grounding checks
                for f in findings:
                    emitted_findings_total += 1
                    if is_finding_citation_valid_for_scene(f, valid_clause_ids):
                        citation_valid_passes += 1
                    if f["quote_verified"] and f["start_offset"] >= 0:
                        quote_grounding_passes += 1

                expected_outcome = case["expected_outcome"]
                nc_findings = [f for f in findings if f["finding_type"] == "non_compliant"]
                ne_findings = [f for f in findings if f["finding_type"] == "needs_evidence"]

                case_verdict: dict[str, Any] = {"expected_outcome": expected_outcome}

                if expected_outcome == "non_compliant":
                    nc_total += 1
                    raw_hit = len(nc_findings) > 0
                    grounded_hit = any(
                        does_finding_match_expected_clauses(f, case["expected_clause_ids"])
                        and f["quote_verified"]
                        and f["start_offset"] >= 0
                        for f in nc_findings
                    )
                    if raw_hit:
                        nc_raw_hits += 1
                    if grounded_hit:
                        nc_grounded_hits += 1
                    case_verdict["raw_recall_hit"] = raw_hit
                    case_verdict["grounded_recall_hit"] = grounded_hit

                elif expected_outcome == "clean":
                    fp_total += 1
                    # Any non_compliant or needs_evidence alarm on a clean counterexample counts as false positive
                    has_fp = len(nc_findings) > 0 or len(ne_findings) > 0
                    if has_fp:
                        fp_hits += 1
                    case_verdict["false_positive"] = has_fp

                elif expected_outcome == "needs_evidence":
                    ne_total += 1
                    # True needs_evidence hit: outputs needs_evidence AND does not wrongly accuse as non_compliant
                    ne_hit = len(ne_findings) > 0 and len(nc_findings) == 0
                    if ne_hit:
                        ne_hits += 1
                    case_verdict["needs_evidence_hit"] = ne_hit
                    case_verdict["overclaimed_non_compliant"] = len(nc_findings) > 0

                print(
                    f"  [{idx:02d}/12] {case['case_id']} ({expected_outcome}) -> "
                    f"findings={len(findings)} latency={exec_info['latency_ms']}ms verdict={case_verdict}",
                    flush=True,
                )

                rec = {
                    "eval_batch_id": eval_batch_id,
                    "execution_mode": mode,
                    "case_id": case["case_id"],
                    "category": case["category"],
                    "title": case["title"],
                    "raw_text": case["raw_text"],
                    "expected_outcome": expected_outcome,
                    "expected_clause_ids": case["expected_clause_ids"],
                    "execution_id": exec_info["execution_id"],
                    "requested_model": exec_info["requested_model"],
                    "response_model": exec_info.get("response_model"),
                    "latency_ms": exec_info["latency_ms"],
                    "task_status": exec_info["task_status"],
                    "verdict": case_verdict,
                    "findings": findings,
                    "guardrail_summary": exec_info["guardrail_summary"],
                }
                case_records.append(rec)

            with detail_jsonl_file.open("w", encoding="utf-8") as jf:
                for rec in case_records:
                    jf.write(json.dumps(rec, ensure_ascii=False) + "\n")

            # Explicit per-metric denominators: NULL if 0 findings emitted (avoids division by zero)
            # Also for rule_only, model free-citation applicability is marked on rule citations or N/A if 0
            cit_passes = citation_valid_passes if emitted_findings_total > 0 else None
            cit_denom = emitted_findings_total if emitted_findings_total > 0 else None
            quote_passes = quote_grounding_passes if emitted_findings_total > 0 else None
            quote_denom = emitted_findings_total if emitted_findings_total > 0 else None

            avg_lat = round(sum(latencies) / max(1, len(latencies)), 1)
            resp_model_str = ",".join(sorted(response_models_seen)) if response_models_seen else None

            metrics_summary = {
                "eval_batch_id": eval_batch_id,
                "batch_group_id": batch_group_id,
                "run_stage": run_stage,
                "execution_mode": mode,
                "kb_snapshot_id": locked_id,
                "kb_content_sha256": kb_bundle.content_sha256,
                "dataset_version": meta["version"],
                "requested_model": requested_model_seen,
                "response_model": resp_model_str,
                "temperature": settings.llm_temperature,
                "applied_confidence_threshold": applied_threshold_seen,
                "total_assertions": len(assertions),
                "non_compliant_raw_recall": f"{nc_raw_hits} / {nc_total}",
                "non_compliant_grounded_recall": f"{nc_grounded_hits} / {nc_total}",
                "false_positives": f"{fp_hits} / {fp_total}",
                "citation_applicability": (
                    f"{cit_passes} / {cit_denom}" if cit_denom is not None else "N/A"
                ),
                "quote_grounding": (
                    f"{quote_passes} / {quote_denom}" if quote_denom is not None else "N/A"
                ),
                "needs_evidence_recall": f"{ne_hits} / {ne_total}",
                "guardrail_fault_injection": (
                    "PASSED (3/3 invalid citations & hallucinated quote intercepted)"
                    if mode == "controlled_harness" and fi_passed
                    else ("FAILED" if mode == "controlled_harness" else "N/A")
                ),
                "failed_call_count": failed_calls,
                "avg_latency_ms": avg_lat,
                "detail_jsonl_path": detail_rel_path,
            }

            db_record = {
                "eval_batch_id": eval_batch_id,
                "batch_group_id": batch_group_id,
                "run_stage": run_stage,
                "execution_mode": mode,
                "kb_snapshot_id": locked_id,
                "dataset_version": meta["version"],
                "requested_model": requested_model_seen,
                "response_model": resp_model_str,
                "temperature": settings.llm_temperature,
                "applied_confidence_threshold": applied_threshold_seen,
                "total_assertions": len(assertions),
                "non_compliant_raw_recall_hits": nc_raw_hits,
                "non_compliant_grounded_recall_hits": nc_grounded_hits,
                "non_compliant_recall_denominator": nc_total,
                "false_positive_hits": fp_hits,
                "false_positive_denominator": fp_total,
                "citation_applicability_passes": cit_passes,
                "citation_applicable_denominator": cit_denom,
                "quote_grounding_passes": quote_passes,
                "quote_grounding_denominator": quote_denom,
                "needs_evidence_hits": ne_hits,
                "needs_evidence_denominator": ne_total,
                "guardrail_fault_injection_passed": (
                    (1 if fi_passed else 0) if mode == "controlled_harness" else None
                ),
                "failed_call_count": failed_calls,
                "avg_latency_ms": avg_lat,
                "metrics_summary_json": json.dumps(metrics_summary, ensure_ascii=False),
                "detail_jsonl_path": detail_rel_path,
            }
            insert_eval_run_record(conn, db_record)
            summary_by_mode[mode] = {
                "summary": metrics_summary,
                "cases": case_records,
            }

        full_report = {
            "batch_group_id": batch_group_id,
            "run_stage": run_stage,
            "generated_at": ts_tag,
            "kb_snapshot_id": locked_id,
            "kb_version_tag": kb_bundle.version_tag,
            "kb_content_sha256": kb_bundle.content_sha256,
            "dataset_version": meta["version"],
            "fault_injection_verification": fi_detail,
            "modes": {m: summary_by_mode[m]["summary"] for m in modes},
        }
        out_json = settings.evals_dir / f"summary_{batch_group_id}.json"
        latest_json = settings.evals_dir / "latest_eval_summary.json"
        serialized = json.dumps(full_report, ensure_ascii=False, indent=2)
        out_json.write_text(serialized, encoding="utf-8")
        latest_json.write_text(serialized, encoding="utf-8")
        print("\n=== BENCHMARK COMPLETE ===")
        print(serialized)
        return full_report
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=["initial", "post_fix_rerun"], default="initial")
    args = parser.parse_args()
    run_evaluation(run_stage=args.stage)
