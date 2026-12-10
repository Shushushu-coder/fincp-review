from __future__ import annotations

import re
import uuid
from app.pipeline.l0_scene import KnowledgeBundle
from app.schemas.domain import (
    GuardrailEvent,
    RawLLMFinding,
    RuleSignal,
    SuppressedSignal,
    VerifiedFinding,
)


def _levenshtein_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def anchor_exact_quote(
    raw_text: str,
    exact_quote: str,
    occurrence_index: int = 0,
    context_snippet: str = "",
) -> tuple[bool, int, int, int]:
    """
    Deterministic QuoteGroundingGuard:
    Returns (quote_verified, start_offset, end_offset, resolved_occurrence_index).
    Guarantees invariant:
      - If verified: quote_verified=True, 0 <= start_offset < end_offset <= len(raw_text)
      - If unanchored: quote_verified=False, start_offset=-1, end_offset=-1
    """
    quote = (exact_quote or "").strip()
    if not quote or not raw_text:
        return False, -1, -1, 0

    matches = list(re.finditer(re.escape(quote), raw_text))
    if len(matches) == 1:
        m = matches[0]
        return True, m.start(), m.end(), 0

    if len(matches) >= 2:
        ctx = (context_snippet or "").strip()
        if ctx:
            # 1) Check if context_snippet itself appears uniquely in raw_text and encloses a match
            ctx_matches = list(re.finditer(re.escape(ctx), raw_text))
            if len(ctx_matches) == 1:
                cs, ce = ctx_matches[0].start(), ctx_matches[0].end()
                enclosed = [
                    (idx, m)
                    for idx, m in enumerate(matches)
                    if m.start() >= cs and m.end() <= ce
                ]
                if len(enclosed) == 1:
                    idx, m = enclosed[0]
                    return True, m.start(), m.end(), idx

            # 2) Disambiguate by minimum edit distance against surrounding window
            scored: list[tuple[int, int]] = []
            radius = max(20, (len(ctx) - len(quote)) // 2 + 8)
            for idx, m in enumerate(matches):
                ws = max(0, m.start() - radius)
                we = min(len(raw_text), m.end() + radius)
                window = raw_text[ws:we]
                dist = _levenshtein_distance(ctx, window)
                scored.append((dist, idx))
            scored.sort(key=lambda pair: (pair[0], pair[1]))
            # If strictly best context match differs from occurrence_index, trust actual text context
            if len(scored) >= 2 and scored[0][0] < scored[1][0]:
                best_idx = scored[0][1]
                m = matches[best_idx]
                return True, m.start(), m.end(), best_idx

        if 0 <= occurrence_index < len(matches):
            m = matches[occurrence_index]
            return True, m.start(), m.end(), occurrence_index

        m = matches[0]
        return True, m.start(), m.end(), 0

    # Fallback: whitespace/punctuation-insensitive character map back to raw_text offsets
    norm_chars: list[str] = []
    norm_to_raw_idx: list[int] = []
    punct_map = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "，": ",", "。": ".", "：": ":", "；": ";", "（": "(", "）": ")"})

    for raw_i, ch in enumerate(raw_text):
        if ch.isspace():
            continue
        norm_chars.append(ch.translate(punct_map))
        norm_to_raw_idx.append(raw_i)

    norm_raw = "".join(norm_chars)
    norm_quote = "".join(ch.translate(punct_map) for ch in quote if not ch.isspace())
    if len(norm_quote) >= 4:
        pos = norm_raw.find(norm_quote)
        if pos != -1:
            start_off = norm_to_raw_idx[pos]
            end_off = norm_to_raw_idx[pos + len(norm_quote) - 1] + 1
            if 0 <= start_off < end_off <= len(raw_text):
                return True, start_off, end_off, 0

    return False, -1, -1, 0


def _spans_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    if a_start < 0 or b_start < 0:
        return False
    return min(a_end, b_end) - max(a_start, b_start) > 0


def run_post_guardrails(
    *,
    execution_id: str,
    raw_text: str,
    bundle: KnowledgeBundle,
    rule_signals: list[RuleSignal],
    llm_findings: list[RawLLMFinding],
    suppressed_signals: list[SuppressedSignal],
    confidence_threshold: float,
) -> tuple[list[VerifiedFinding], list[GuardrailEvent]]:
    """
    L4 (Ours · controlled_harness):
    1. Existence & Applicability Guard: NEVER auto-guess or swap invalid LLM citations;
       block invalid legal conclusion -> clause_id=None, finding_type='reminder', log guardrail_event.
    2. QuoteGroundingGuard: deterministic duplicate-phrase anchoring; unanchored -> (-1, -1, quote_verified=False).
    3. ConfidenceThresholdGuard: strictly filters ONLY (source_channel == 'llm' and finding_type == 'non_compliant').
    4. MergeAndFallback: fuses overlapping L2 & L3 findings as 'hybrid', honors L3 suppressed_signals
       for negation cues, and retains unsuppressed deterministic L2 rules.
    """
    events: list[GuardrailEvent] = []
    suppressed_pairs = {(s.rule_id, s.matched_text) for s in suppressed_signals}
    suppressed_rule_ids_with_neg = {
        s.rule_id for s in suppressed_signals if not s.matched_text
    }

    for sup in suppressed_signals:
        events.append(
            GuardrailEvent(
                stage="L3_DISAMBIGUATE",
                event_type="negation_suppressed",
                target_ref=sup.rule_id,
                summary=f"抑制规则候选误报 [{sup.rule_id}:{sup.matched_text}]：{sup.suppression_reason}",
                detail=sup.model_dump(),
            )
        )

    matched_signal_indices: set[int] = set()
    staged_items: list[dict] = []

    for rf in llm_findings:
        verified, s_off, e_off, resolved_occ = anchor_exact_quote(
            raw_text,
            rf.exact_quote,
            rf.occurrence_index,
            rf.context_snippet,
        )
        if not verified:
            events.append(
                GuardrailEvent(
                    stage="L4_GUARD_QUOTE",
                    event_type="quote_unanchored",
                    target_ref=rf.clause_id,
                    summary=f"原文子串未能精确锚定，已置坐标为 -1 并提示人工通览：{rf.exact_quote[:30]}",
                    detail={"exact_quote": rf.exact_quote},
                )
            )

        # Check overlap with L2 deterministic rule signals
        overlapping_sig_idx: int | None = None
        for idx, sig in enumerate(rule_signals):
            if _spans_overlap(s_off, e_off, sig.start_offset, sig.end_offset):
                overlapping_sig_idx = idx
                break
            if (
                sig.operator_type == "disclosure"
                and rf.clause_id == sig.target_clause_id
            ):
                overlapping_sig_idx = idx
                break

        clause_ok, clause_reason = bundle.is_clause_applicable(rf.clause_id)

        if overlapping_sig_idx is not None:
            matched_signal_indices.add(overlapping_sig_idx)
            sig = rule_signals[overlapping_sig_idx]
            if clause_ok:
                final_clause_id = rf.clause_id
                final_type = rf.finding_type
                source_channel = "hybrid"
                legal_label = bundle.format_legal_basis(final_clause_id)  # type: ignore[arg-type]
            else:
                # Model cited an invalid/inapplicable clause on a span where L2 already independently matched!
                # Block the LLM's invalid citation in audit log; L2's own deterministic rule stands on its own basis.
                events.append(
                    GuardrailEvent(
                        stage="L4_GUARD_APPLICABILITY" if "scope" in clause_reason or "status" in clause_reason else "L4_GUARD_EXISTENCE",
                        event_type="inapplicable_clause_blocked" if "scope" in clause_reason or "status" in clause_reason else "non_existent_clause_blocked",
                        target_ref=rf.clause_id,
                        summary=f"拦截模型无效引用 [{rf.clause_id}]（原因：{clause_reason}）；该位置存在独立命中的确定性规则 {sig.rule_id}，采用确定性规则结果",
                        detail={"blocked_clause_id": rf.clause_id, "reason": clause_reason, "rule_id": sig.rule_id},
                    )
                )
                final_clause_id = sig.target_clause_id
                final_type = sig.default_finding_type
                source_channel = "rule"
                legal_label = bundle.format_legal_basis(final_clause_id)
            triggered_rule_id = sig.rule_id
        else:
            triggered_rule_id = None
            if clause_ok:
                final_clause_id = rf.clause_id
                final_type = rf.finding_type
                source_channel = "llm"
                legal_label = bundle.format_legal_basis(final_clause_id)  # type: ignore[arg-type]
            else:
                # Pure LLM finding failed existence or applicability verification:
                # Block the invalid legal conclusion, do NOT auto-swap to another clause_id!
                events.append(
                    GuardrailEvent(
                        stage="L4_GUARD_APPLICABILITY" if "scope" in clause_reason or "status" in clause_reason else "L4_GUARD_EXISTENCE",
                        event_type="inapplicable_clause_blocked" if "scope" in clause_reason or "status" in clause_reason else "non_existent_clause_blocked",
                        target_ref=rf.clause_id,
                        summary=f"护栏阻断模型越界/虚构引用 [{rf.clause_id}]（原因：{clause_reason}），已置 clause_id=NULL 并降级为人工核定依据提示",
                        detail={"blocked_clause_id": rf.clause_id, "reason": clause_reason},
                    )
                )
                final_clause_id = None
                final_type = "reminder"
                source_channel = "llm"
                legal_label = "【模型原引法条未通过存在性/适用性护栏校验，已阻断自动定性，请审查员人工核定依据】"

        # Confidence threshold strictly applies ONLY to pure LLM 'non_compliant' predictions
        if (
            source_channel == "llm"
            and final_type == "non_compliant"
            and rf.confidence_score < confidence_threshold
        ):
            events.append(
                GuardrailEvent(
                    stage="L4_MERGE",
                    event_type="low_confidence_filtered",
                    target_ref=final_clause_id,
                    summary=f"过滤低置信度纯模型违规推测（confidence={rf.confidence_score} < {confidence_threshold}）",
                    detail={"exact_quote": rf.exact_quote, "confidence": rf.confidence_score},
                )
            )
            continue

        clause_obj = bundle.clauses_by_id.get(final_clause_id) if final_clause_id else None
        pen_obj = bundle.match_scoped_penalty_for_clause(final_clause_id)

        staged_items.append(
            {
                "finding_type": final_type,
                "source_channel": source_channel,
                "severity": rf.severity,
                "confidence_score": rf.confidence_score,
                "exact_quote": raw_text[s_off:e_off] if verified else rf.exact_quote,
                "occurrence_index": resolved_occ,
                "start_offset": s_off if verified else -1,
                "end_offset": e_off if verified else -1,
                "quote_verified": verified,
                "clause_id": final_clause_id,
                "legal_basis_label": legal_label,
                "clause_official_text": clause_obj.official_text if clause_obj else None,
                "related_penalty_id": pen_obj.penalty_id if pen_obj else None,
                "penalty_warning_text": (
                    f"{pen_obj.penalized_entity}：{pen_obj.violation_facts}" if pen_obj else None
                ),
                "triggered_rule_id": triggered_rule_id,
                "analysis": rf.analysis,
                "suggested_fix": rf.suggested_fix,
            }
        )

    # Retain unsuppressed deterministic L2 rule signals that L3 missed
    for idx, sig in enumerate(rule_signals):
        if idx in matched_signal_indices:
            continue
        is_explicitly_suppressed = (
            (sig.rule_id, sig.matched_text) in suppressed_pairs
            or sig.rule_id in suppressed_rule_ids_with_neg
        )
        if is_explicitly_suppressed:
            continue
        # If negation cue was detected in the exact same subclause AND LLM returned 0 findings on that span,
        # check whether any suppressed_signal matched the text regardless of rule_id
        if sig.negation_suspected and any(
            sup.matched_text and (sup.matched_text in sig.matched_text or sig.matched_text in sup.matched_text)
            for sup in suppressed_signals
        ):
            continue

        # Avoid adding duplicate span or duplicate document-level prerequisite/disclosure card
        if any(
            _spans_overlap(item["start_offset"], item["end_offset"], sig.start_offset, sig.end_offset)
            or (
                sig.operator_type in ("prerequisite", "disclosure")
                and item.get("clause_id") == sig.target_clause_id
            )
            for item in staged_items
        ):
            continue

        clause_obj = bundle.clauses_by_id[sig.target_clause_id]
        pen_obj = bundle.penalties_by_id.get(sig.related_penalty_id) if sig.related_penalty_id else None
        if sig.default_finding_type == "needs_evidence":
            default_fix = (
                f"请申请部门补充提交《个人信用消费贷款合同》及《服务收费项目及价格公示表》对应条款，"
                f"核验“{sig.matched_text}”与合同约定是否严格一致，并由审查员人工核对投放版式显著性。"
            )
        else:
            default_fix = (
                f"建议删除或规范改写“{sig.matched_text}”表述，严格依据{clause_obj.doc_title}{clause_obj.article_label}真实、准确、完整披露关键信息（贷款产品须显著明示单利年化利率）。"
            )

        staged_items.append(
            {
                "finding_type": sig.default_finding_type,
                "source_channel": "rule",
                "severity": sig.severity,
                "confidence_score": 9.5,
                "exact_quote": raw_text[sig.start_offset : sig.end_offset],
                "occurrence_index": sig.occurrence_index,
                "start_offset": sig.start_offset,
                "end_offset": sig.end_offset,
                "quote_verified": True,
                "clause_id": sig.target_clause_id,
                "legal_basis_label": bundle.format_legal_basis(sig.target_clause_id),
                "clause_official_text": clause_obj.official_text,
                "related_penalty_id": pen_obj.penalty_id if pen_obj else None,
                "penalty_warning_text": (
                    f"{pen_obj.penalized_entity}：{pen_obj.violation_facts}" if pen_obj else None
                ),
                "triggered_rule_id": sig.rule_id,
                "analysis": sig.reason_hint,
                "suggested_fix": default_fix,
            }
        )

    # Sort deterministically by document offset (unanchored -1 placed last)
    staged_items.sort(
        key=lambda x: (0 if x["start_offset"] >= 0 else 1, x["start_offset"], x["end_offset"])
    )

    verified_findings: list[VerifiedFinding] = []
    for i, item in enumerate(staged_items, start=1):
        verified_findings.append(
            VerifiedFinding(
                finding_id=f"FND-{uuid.uuid4().hex[:12]}",
                execution_id=execution_id,
                display_code=f"F-{i:02d}",
                **item,
            )
        )

    return verified_findings, events


def build_rule_only_findings(
    *,
    execution_id: str,
    raw_text: str,
    bundle: KnowledgeBundle,
    rule_signals: list[RuleSignal],
) -> list[VerifiedFinding]:
    """Baseline-1 (rule_only) thin converter: outputs pure deterministic rule hits directly."""
    out: list[VerifiedFinding] = []
    for i, sig in enumerate(rule_signals, start=1):
        clause_obj = bundle.clauses_by_id[sig.target_clause_id]
        pen_obj = bundle.penalties_by_id.get(sig.related_penalty_id) if sig.related_penalty_id else None
        out.append(
            VerifiedFinding(
                finding_id=f"FND-{uuid.uuid4().hex[:12]}",
                execution_id=execution_id,
                display_code=f"F-{i:02d}",
                finding_type=sig.default_finding_type,
                source_channel="rule",
                severity=sig.severity,
                confidence_score=10.0,
                exact_quote=raw_text[sig.start_offset : sig.end_offset],
                occurrence_index=sig.occurrence_index,
                start_offset=sig.start_offset,
                end_offset=sig.end_offset,
                quote_verified=True,
                clause_id=sig.target_clause_id,
                legal_basis_label=bundle.format_legal_basis(sig.target_clause_id),
                clause_official_text=clause_obj.official_text,
                related_penalty_id=pen_obj.penalty_id if pen_obj else None,
                penalty_warning_text=(
                    f"{pen_obj.penalized_entity}：{pen_obj.violation_facts}" if pen_obj else None
                ),
                triggered_rule_id=sig.rule_id,
                analysis=f"关键词/披露规则直接命中：{sig.matched_text}",
                suggested_fix=f"请对照{clause_obj.doc_title}{clause_obj.article_label}修改“{sig.matched_text}”相关表述。",
            )
        )
    return out


def build_raw_llm_unfiltered_findings(
    *,
    execution_id: str,
    raw_text: str,
    llm_findings: list[RawLLMFinding],
) -> list[VerifiedFinding]:
    """
    Baseline-2 (raw_llm) thin converter:
    NO controlled clause repair, NO applicability blocking, NO confidence threshold cutoff (threshold=0.0).
    Only computes safe non-crashing string offsets (exact substring if present, else -1) so DB CHECK invariant holds.
    """
    out: list[VerifiedFinding] = []
    for i, rf in enumerate(llm_findings, start=1):
        q = (rf.exact_quote or "").strip()
        pos = raw_text.find(q) if q else -1
        if pos >= 0 and len(q) > 0:
            verified = True
            s_off, e_off = pos, pos + len(q)
        else:
            verified = False
            s_off, e_off = -1, -1

        out.append(
            VerifiedFinding(
                finding_id=f"FND-{uuid.uuid4().hex[:12]}",
                execution_id=execution_id,
                display_code=f"F-{i:02d}",
                finding_type=rf.finding_type,
                source_channel="llm",
                severity=rf.severity,
                confidence_score=rf.confidence_score,
                exact_quote=rf.exact_quote,
                occurrence_index=rf.occurrence_index,
                start_offset=s_off,
                end_offset=e_off,
                quote_verified=verified,
                clause_id=None,
                legal_basis_label=rf.legal_basis_override or rf.clause_id or "模型自由生成依据（未绑定受控库）",
                analysis=rf.analysis,
                suggested_fix=rf.suggested_fix,
            )
        )
    return out
