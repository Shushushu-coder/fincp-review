from __future__ import annotations

import json
import sqlite3
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db.connection import create_connection
from app.llm.base import LLMCompletionResult, LLMProvider
from app.main import create_app
from app.pipeline.l0_scene import load_and_validate_knowledge_bundle
from app.pipeline.l1_ingest import ingest_materials
from app.pipeline.l2_rules import run_rule_sieve
from app.pipeline.l4_guardrails import anchor_exact_quote, run_post_guardrails
from app.schemas.domain import MaterialInput, RawLLMFinding


class StubLLMProvider(LLMProvider):
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    @property
    def provider_name(self) -> str:
        return "stub"

    @property
    def default_model(self) -> str:
        return "deepseek-flash"

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> LLMCompletionResult:
        raw = json.dumps(self._payload, ensure_ascii=False)
        return LLMCompletionResult(
            parsed_json=self._payload,
            raw_content=raw,
            reasoning_content="stub reasoning trace",
            requested_model="deepseek-flash",
            response_model="deepseek-flash",
            latency_ms=12,
            usage={
                "input_tokens": 100,
                "cached_tokens": 0,
                "reasoning_tokens": 20,
                "output_tokens": 50,
                "total_tokens": 170,
            },
        )


def test_l0_seed_integrity_and_scope_isolation():
    settings = get_settings()
    bundle = load_and_validate_knowledge_bundle(settings.seeds_dir)
    scoped_ids = {c.clause_id for c in bundle.get_scoped_effective_clauses()}

    assert "REG-06-ART10-P7" in scoped_ids
    assert "REG-06-ART08" in scoped_ids
    assert "REG-01-ART22" in scoped_ids
    # Cross-domain and draft clauses must NOT enter retail consumer loan scope
    assert "REG-02-ART43-P2" not in scoped_ids
    assert "REG-06-ART10-P4" not in scoped_ids
    assert "REG-05-DRAFT" not in scoped_ids
    assert "REG-07-ART31" not in scoped_ids


def test_l1_empty_and_short_txt_rejected_422(tmp_path: Path):
    app = create_app(custom_data_dir=tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/submissions/upload",
            files={"file": ("blank.txt", "\r\n   \t  \r\n".encode("utf-8"), "text/plain")},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"]["code"] == "SUBMISSION_TEXT_TOO_SHORT"

        # Unknown /api/* route must return JSON 404, never HTML
        not_found = client.get("/api/does-not-exist")
        assert not_found.status_code == 404
        assert not_found.json()["detail"]["code"] == "API_ROUTE_NOT_FOUND"


def test_l2_subclause_bounded_negation_no_cross_comma_leak():
    settings = get_settings()
    bundle = load_and_validate_knowledge_bundle(settings.seeds_dir)

    # Case 1: "无需抵押，秒到账！" -> comma splits sub-clauses, "秒到账" MUST NOT inherit negation!
    sub1 = ingest_materials(
        [MaterialInput(content_text="【闪电贷】无需抵押，秒到账！单利年化利率4.5%—12.0%，请理性借贷。")]
    )
    sigs1 = run_rule_sieve(sub1, bundle.rules)
    miao_sigs = [s for s in sigs1 if s.matched_text == "秒到账"]
    assert len(miao_sigs) == 1
    assert miao_sigs[0].negation_suspected is False

    # Case 2: "本行从不承诺“低门槛、秒到账、无条件放款”" -> enumeration inside same sub-clause
    sub2 = ingest_materials(
        [MaterialInput(content_text="本行个人消费贷年化利率（单利）3.8%—12.6%，本行从不承诺“低门槛、秒到账、无条件放款”，请理性借贷。")]
    )
    sigs2 = run_rule_sieve(sub2, bundle.rules)
    assert len(sigs2) >= 3
    assert all(s.negation_suspected is True for s in sigs2)


def test_l4_duplicate_phrase_anchoring_and_minus_one_invariant():
    text = "近期谨防外部虚假低利率诈骗；本行官方App享真正低利率急速借款福利！"
    # Second occurrence of "低利率" starts after "真正"
    second_pos = text.rfind("低利率")
    verified, s, e, occ = anchor_exact_quote(
        text,
        "低利率",
        occurrence_index=1,
        context_snippet="本行官方App享真正低利率急速借款福利",
    )
    assert verified is True
    assert s == second_pos
    assert e == second_pos + 3
    assert occ == 1

    # Unanchored hallucinated quote must return (-1, -1, False)
    v_bad, s_bad, e_bad, _ = anchor_exact_quote(text, "完全不存在的原文句子")
    assert (v_bad, s_bad, e_bad) == (False, -1, -1)


def test_l4_fault_injection_blocks_invalid_citations_without_auto_swap():
    settings = get_settings()
    bundle = load_and_validate_knowledge_bundle(settings.seeds_dir)
    eval_data = json.loads((settings.seeds_dir / "eval_assertions.json").read_text(encoding="utf-8"))
    fi = eval_data["fault_injections"][0]

    injected = [RawLLMFinding.model_validate(item) for item in fi["injected_llm_findings"]]
    findings, events = run_post_guardrails(
        execution_id="EXEC-TEST-FI",
        raw_text=fi["sample_raw_text"],
        bundle=bundle,
        rule_signals=[],
        llm_findings=injected,
        suppressed_signals=[],
        confidence_threshold=8.0,
    )

    assert len(findings) == 3
    # Every invalid citation must be blocked (clause_id=None, downgraded to reminder, never swapped to another clause)
    for f in findings:
        assert f.clause_id is None
        assert f.finding_type == "reminder"
        assert "护栏校验" in f.legal_basis_label

    # Hallucinated quote item must have (-1, -1, quote_verified=False)
    hallucinated = [f for f in findings if "幻觉保本承诺" in f.exact_quote][0]
    assert hallucinated.quote_verified is False
    assert hallucinated.start_offset == -1
    assert hallucinated.end_offset == -1

    event_types = {e.event_type for e in events}
    assert "inapplicable_clause_blocked" in event_types
    assert "non_existent_clause_blocked" in event_types
    assert "quote_unanchored" in event_types


def test_l4_confidence_threshold_only_filters_pure_llm_non_compliant():
    settings = get_settings()
    bundle = load_and_validate_knowledge_bundle(settings.seeds_dir)
    raw_text = "本行个人消费贷单利年化利率4.0%—11.0%，满6个月免收提前还款违约金，具体按《贷款合同》执行。"

    llm_items = [
        # 1) Pure LLM non_compliant below 8.0 -> MUST be filtered out
        RawLLMFinding(
            finding_type="non_compliant",
            severity="low",
            confidence_score=6.8,
            clause_id="REG-01-ART23",
            exact_quote="单利年化利率4.0%—11.0%",
            analysis="低置信误测",
            suggested_fix="无需修改",
        ),
        # 2) Pure LLM needs_evidence below 8.0 -> MUST be EXEMPT and retained!
        RawLLMFinding(
            finding_type="needs_evidence",
            severity="medium",
            confidence_score=7.2,
            clause_id="REG-06-ART08",
            exact_quote="免收提前还款违约金",
            analysis="需补充贷款合同核验免违约金条款",
            suggested_fix="补充《贷款合同》核验",
        ),
    ]
    findings, events = run_post_guardrails(
        execution_id="EXEC-THRESH",
        raw_text=raw_text,
        bundle=bundle,
        rule_signals=[],
        llm_findings=llm_items,
        suppressed_signals=[],
        confidence_threshold=8.0,
    )
    assert len(findings) == 1
    assert findings[0].finding_type == "needs_evidence"
    assert any(e.event_type == "low_confidence_filtered" for e in events)


def test_l5_four_state_adjudication_optimistic_lock_and_opinion_invalidation(tmp_path: Path):
    stub_payload = {
        "findings": [
            {
                "finding_type": "non_compliant",
                "severity": "high",
                "confidence_score": 9.5,
                "clause_id": "REG-06-ART10-P7",
                "exact_quote": "低门槛",
                "occurrence_index": 0,
                "context_snippet": "真正做到低门槛、秒到账",
                "analysis": "禁用诱导用语1",
                "suggested_fix": "AI原建议1：删除低门槛",
            },
            {
                "finding_type": "non_compliant",
                "severity": "high",
                "confidence_score": 9.5,
                "clause_id": "REG-06-ART10-P7",
                "exact_quote": "秒到账",
                "occurrence_index": 0,
                "context_snippet": "真正做到低门槛、秒到账",
                "analysis": "禁用诱导用语2",
                "suggested_fix": "AI原建议2：删除秒到账",
            },
            {
                "finding_type": "needs_evidence",
                "severity": "medium",
                "confidence_score": 9.0,
                "clause_id": "REG-06-ART08",
                "exact_quote": "免收提前还款违约金",
                "occurrence_index": 0,
                "context_snippet": "限时免收提前还款违约金，按贷款合同执行",
                "analysis": "未附合同核验一致性",
                "suggested_fix": "AI原建议3：补充贷款合同",
            },
            {
                "finding_type": "non_compliant",
                "severity": "medium",
                "confidence_score": 8.5,
                "clause_id": "REG-01-ART23",
                "exact_quote": "立即申请",
                "occurrence_index": 0,
                "context_snippet": "点击链接立即申请体验",
                "analysis": "疑似催促",
                "suggested_fix": "AI原建议4：平实表述",
            },
        ],
        "suppressed_signals": [],
    }
    app = create_app(custom_data_dir=tmp_path, llm_provider_override=StubLLMProvider(stub_payload))
    with TestClient(app) as client:
        audit_resp = client.post(
            "/api/submissions/audit",
            json={
                "title": "四态混合门禁测试稿",
                "applicant_dept": "总行零售信贷部",
                "materials": [
                    {
                        "role": "primary_marketing_text",
                        "content_text": "本行消费贷真正做到低门槛、秒到账，限时免收提前还款违约金，按贷款合同执行，单利年化利率4.2%起，点击链接立即申请体验！",
                    }
                ],
            },
        )
        assert audit_resp.status_code == 200
        data = audit_resp.json()
        exec_id = data["execution"]["execution_id"]
        findings = data["findings"]
        assert len(findings) == 4

        # 0) Fidelity guards:
        # - 'accepted' carrying tampered text MUST be rejected with 422!
        r_tamper = client.patch(
            f"/api/findings/{findings[0]['finding_id']}/adjudicate",
            json={"decision": "accepted", "expected_version": 0, "human_final_fix": "试图伪装成原建议的篡改文本"},
        )
        assert r_tamper.status_code == 422

        # - 'rejected' without explicit reject_reason_tag MUST be rejected with 422!
        r_no_reason = client.patch(
            f"/api/findings/{findings[2]['finding_id']}/adjudicate",
            json={"decision": "rejected", "expected_version": 0},
        )
        assert r_no_reason.status_code == 422

        # Set mixed 4 states: F-01 accepted (pure original fix), F-02 edited, F-03 rejected (explicit tag), F-04 left pending!
        r1 = client.patch(
            f"/api/findings/{findings[0]['finding_id']}/adjudicate",
            json={"decision": "accepted", "expected_version": 0},
        )
        assert r1.status_code == 200
        assert r1.json()["finding"]["human_final_fix"] == findings[0]["suggested_fix"]

        # Optimistic lock conflict test on F-01 with stale expected_version=0 -> 409!
        r_conflict = client.patch(
            f"/api/findings/{findings[0]['finding_id']}/adjudicate",
            json={"decision": "rejected", "expected_version": 0, "reject_reason_tag": "other"},
        )
        assert r_conflict.status_code == 409

        r2 = client.patch(
            f"/api/findings/{findings[1]['finding_id']}/adjudicate",
            json={
                "decision": "edited",
                "expected_version": 0,
                "human_final_fix": "审查员核定终稿：删除“秒到账”，改为“放款时效以实际审批及清算为准”。",
            },
        )
        assert r2.status_code == 200

        r3 = client.patch(
            f"/api/findings/{findings[2]['finding_id']}/adjudicate",
            json={
                "decision": "rejected",
                "expected_version": 0,
                "reject_reason_tag": "missing_context",
                "human_note": "已线下核对合同第十二条无误",
            },
        )
        assert r3.status_code == 200

        # F-04 is still pending!
        # 1) BOTH finalize_signoff=True AND draft preview (finalize_signoff=False) MUST be blocked while pending > 0!
        op_fail_sign = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": True, "override_conclusion": "return_for_revision"},
        )
        assert op_fail_sign.status_code == 400
        assert op_fail_sign.json()["detail"]["code"] == "PENDING_FINDINGS_REMAIN"

        op_fail_draft = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": False},
        )
        assert op_fail_draft.status_code == 400
        assert op_fail_draft.json()["detail"]["code"] == "PENDING_FINDINGS_REMAIN"

        # 2) Adjudicate remaining F-04 as rejected -> now pending == 0!
        r4 = client.patch(
            f"/api/findings/{findings[3]['finding_id']}/adjudicate",
            json={"decision": "rejected", "expected_version": 0, "reject_reason_tag": "over_strict"},
        )
        assert r4.status_code == 200

        # 3) Draft preview now succeeds, ONLY contains F-01 (AI original) & F-02 (human edited final text)
        op_draft = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": False},
        )
        assert op_draft.status_code == 200
        draft_doc = op_draft.json()["opinion"]
        assert draft_doc["conclusion"] == "return_for_revision"
        assert draft_doc["zero_confirmed_mode"] == "has_confirmed_items"
        items = draft_doc["confirmed_items"]
        assert len(items) == 2
        assert items[0]["final_rectification_requirement"] == findings[0]["suggested_fix"]
        assert "审查员核定终稿" in items[1]["final_rectification_requirement"]

        # 4) Confirmed high-risk items MUST block manual override to 'approve'!
        op_bad_approve = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": True, "override_conclusion": "approve"},
        )
        assert op_bad_approve.status_code == 400
        assert op_bad_approve.json()["detail"]["code"] == "INVALID_OPINION_CONCLUSION"

        # 5) Sign-off without explicit override_conclusion MUST be rejected (no silent auto-pass)!
        op_no_explicit = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": True, "override_conclusion": None},
        )
        assert op_no_explicit.status_code == 400

        # 6) Explicit conclusion sign-off succeeds (v1 dispatched)
        op_final = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={
                "finalize_signoff": True,
                "override_conclusion": "return_for_revision",
                "rectification_deadline": "5 个工作日",
            },
        )
        assert op_final.status_code == 200
        final_doc = op_final.json()["opinion"]
        assert final_doc["opinion_version_no"] == 1
        assert final_doc["dispatch_status"] == "dispatched"
        assert final_doc["is_invalidated"] is False

        # 7) Active dispatched v1 MUST be strictly read-only (refreshing draft returns 409, never reverts to draft!)
        op_overwrite_attempt = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": False},
        )
        assert op_overwrite_attempt.status_code == 409
        assert op_overwrite_attempt.json()["detail"]["code"] == "OPINION_ALREADY_DISPATCHED_READONLY"

        # 8) Re-adjudicating F-01 & F-02 to 'rejected' invalidates v1 WITHOUT erasing v1's dispatched record,
        #    and generating a new opinion creates v2 with zero_confirmed_mode == 'all_rejected_by_human'!
        r_rej1 = client.patch(
            f"/api/findings/{findings[0]['finding_id']}/adjudicate",
            json={"decision": "rejected", "expected_version": 1, "reject_reason_tag": "other"},
        )
        assert r_rej1.status_code == 200
        assert r_rej1.json()["opinion_invalidated"] is True

        r_rej2 = client.patch(
            f"/api/findings/{findings[1]['finding_id']}/adjudicate",
            json={"decision": "rejected", "expected_version": 1, "reject_reason_tag": "other"},
        )
        assert r_rej2.status_code == 200

        op_v2 = client.post(
            f"/api/executions/{exec_id}/opinion",
            json={"finalize_signoff": True, "override_conclusion": "approve"},
        )
        assert op_v2.status_code == 200
        v2_doc = op_v2.json()["opinion"]
        assert v2_doc["opinion_version_no"] == 2
        assert v2_doc["zero_confirmed_mode"] == "all_rejected_by_human"
        assert v2_doc["dispatch_status"] == "dispatched"

    # Verify DB retained BOTH v1 (dispatched + invalidated=1) and v2 (dispatched + invalidated=0)!
    conn_check = create_connection(tmp_path / "fincp_audit.db")
    try:
        rows = conn_check.execute(
            "SELECT opinion_version_no, dispatch_status, is_invalidated, dispatched_at FROM opinion_documents WHERE execution_id = ? ORDER BY opinion_version_no ASC",
            (exec_id,),
        ).fetchall()
        assert len(rows) == 2
        assert (rows[0]["opinion_version_no"], rows[0]["dispatch_status"], rows[0]["is_invalidated"]) == (1, "dispatched", 1)
        assert rows[0]["dispatched_at"] is not None
        assert (rows[1]["opinion_version_no"], rows[1]["dispatch_status"], rows[1]["is_invalidated"]) == (2, "dispatched", 0)
    finally:
        conn_check.close()

    # Verify SQLite CHECK constraint physically blocks NULL or mismatched start_offset
    conn = create_connection(tmp_path / "fincp_audit.db")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO audit_findings (
                    finding_id, execution_id, display_code, finding_type,
                    source_channel, severity, confidence_score, exact_quote,
                    occurrence_index, start_offset, end_offset, quote_verified,
                    legal_basis_label, analysis, suggested_fix
                ) VALUES ('BAD-1', ?, 'F-99', 'non_compliant', 'llm', 'high', 9.0, 'abc', 0, -1, -1, 1, 'x', 'y', 'z')
                """,
                (exec_id,),
            )
    finally:
        conn.close()


def test_get_sessions_returns_correct_structure(tmp_path: Path):
    app = create_app(custom_data_dir=tmp_path, llm_provider_override=StubLLMProvider({}))
    with TestClient(app) as client:
        # 空库时返回空列表
        resp = client.get("/api/sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert "sessions" in data
        assert isinstance(data["sessions"], list)
        assert len(data["sessions"]) == 0

        # 新建一个 controlled_harness 会话
        audit_resp = client.post(
            "/api/submissions/audit",
            json={
                "title": "sessions接口测试",
                "applicant_dept": "总行零售信贷部",
                "materials": [{"role": "primary_marketing_text", "content_text": "本行消费贷低门槛秒到账年化利率4.5%，申请前请详阅活动条款。"}],
            },
        )
        assert audit_resp.status_code == 200

        # 现在应有 1 条会话
        resp2 = client.get("/api/sessions")
        assert resp2.status_code == 200
        sessions = resp2.json()["sessions"]
        assert len(sessions) == 1
        s = sessions[0]
        audited = audit_resp.json()
        assert s["execution_id"] == audited["execution"]["execution_id"]
        assert s["submission_id"] == audited["submission"]["submission_id"]
        assert s["title"] == "sessions接口测试"
        assert s["source_type"] == "paste"
        assert s["created_at"]
        assert s["pending_count"] == s["total_findings"] == len(audited["findings"]) > 0
        assert s["confirmed_count"] == s["rejected_count"] == 0
        assert s["opinion_status"] is None
        assert s["opinion_version_no"] is None
        assert s["opinion_is_invalidated"] is False
        assert s["business_status"] == "pending_review"

        sandbox = client.post(
            "/api/submissions/audit",
            json={
                "title": "[EVAL-01] 沙箱送审件",
                "applicant_dept": "评测基准沙箱",
                "materials": [{"role": "primary_marketing_text", "content_text": "本行消费贷低门槛秒到账，申请前请详阅活动条款。"}],
            },
        )
        assert sandbox.status_code == 200
        assert client.get("/api/sessions").json()["sessions"] == sessions
        sandbox_id = sandbox.json()["execution"]["execution_id"]
        assert client.post(f"/api/executions/{sandbox_id}/copilot", json={"prompt": "分析风险"}).status_code == 404


def test_copilot_readonly_no_db_mutation(tmp_path: Path):
    stub_payload = {
        "findings": [
            {
                "finding_type": "non_compliant",
                "severity": "high",
                "confidence_score": 9.5,
                "clause_id": "REG-06-ART10-P7",
                "exact_quote": "低门槛",
                "occurrence_index": 0,
                "context_snippet": "低门槛秒到账",
                "analysis": "禁用诱导用语",
                "suggested_fix": "删除低门槛",
            }
        ],
        "suppressed_signals": [],
        "reply_markdown": "请复核 [F-01]（REG-06-ART10-P7）。\nDRAFT_FIX: 请删除低门槛宣传用语",
    }
    app = create_app(custom_data_dir=tmp_path, llm_provider_override=StubLLMProvider(stub_payload))
    with TestClient(app) as client:
        audit_resp = client.post(
            "/api/submissions/audit",
            json={
                "title": "copilot只读测试",
                "applicant_dept": "总行零售信贷部",
                "materials": [{"role": "primary_marketing_text", "content_text": "本行消费贷低门槛秒到账，申请前请详阅产品条款。"}],
            },
        )
        assert audit_resp.status_code == 200
        exec_id = audit_resp.json()["execution"]["execution_id"]
        finding = audit_resp.json()["findings"][0]
        finding_id = finding["finding_id"]
        assert finding["human_decision"] == "pending"
        settings = get_settings(tmp_path)
        trace_path = settings.traces_dir / f"{exec_id}.jsonl"
        before_trace = trace_path.read_bytes()
        conn = create_connection(settings.db_path)
        try:
            before_db = list(conn.iterdump())
        finally:
            conn.close()

        copilot_resp = client.post(
            f"/api/executions/{exec_id}/copilot",
            json={
                "prompt": "请分析低门槛的合规风险",
                "focused_finding_id": finding_id,
                "quick_action": "draft_rectification",
                "history": [],
            },
        )
        assert copilot_resp.status_code == 200
        assert copilot_resp.json() == {
            "reply_markdown": "请复核 [F-01]（REG-06-ART10-P7）。",
            "target_finding_id": finding_id,
            "target_display_code": "F-01",
            "draft_fix_candidate": "请删除低门槛宣传用语",
            "referenced_display_codes": ["F-01"],
            "cited_clause_ids": ["REG-06-ART10-P7"],
        }

        conn = create_connection(settings.db_path)
        try:
            assert list(conn.iterdump()) == before_db
        finally:
            conn.close()

        after_trace = trace_path.read_bytes()
        assert after_trace.startswith(before_trace)
        entry = json.loads(after_trace[len(before_trace):])
        assert entry["stage"] == "COPILOT_ASSIST"
        assert entry["parent_uuid"] == json.loads(before_trace.splitlines()[-1])["uuid"]
        assert entry["payload"]["focused_finding_id"] == finding_id

        stub_payload["reply_markdown"] = "DRAFT_FIX: 请按照 REG-05-DRAFT 修改。"
        rejected = client.post(
            f"/api/executions/{exec_id}/copilot",
            json={"prompt": "起草整改要求", "focused_finding_id": finding_id, "quick_action": "draft_rectification"},
        )
        assert rejected.status_code == 503
        assert trace_path.read_bytes() == after_trace
