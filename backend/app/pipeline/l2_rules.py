from __future__ import annotations

import re
from app.pipeline.l1_ingest import CanonicalSubmission
from app.schemas.domain import RuleDefinition, RuleSignal

# Strict sub-clause delimiters: commas, periods, exclamations, questions, semicolons, newlines.
# Note: '、' (enumeration pause) and quotes are intentionally NOT delimiters so
# "从不承诺“低门槛、秒到账、无条件放款”" stays within the same sub-clause,
# while "无需抵押，秒到账" splits cleanly at '，' and never leaks negation across sub-clauses!
SUBCLAUSE_BOUNDARY_CHARS = set("，。！？；\n")


def _extract_same_subclause(raw_text: str, match_start: int, match_end: int) -> tuple[str, str]:
    """Return (prefix_within_same_subclause, full_subclause_text)."""
    left = match_start
    while left > 0 and raw_text[left - 1] not in SUBCLAUSE_BOUNDARY_CHARS:
        left -= 1
    right = match_end
    n = len(raw_text)
    while right < n and raw_text[right] not in SUBCLAUSE_BOUNDARY_CHARS:
        right += 1
    return raw_text[left:match_start], raw_text[left:right]


def run_rule_sieve(
    submission: CanonicalSubmission,
    rules: list[RuleDefinition],
    *,
    include_prerequisite_rules: bool = True,
) -> list[RuleSignal]:
    """
    L2: Deterministic rule sieve.
    - In Baseline-1 (rule_only): include_prerequisite_rules=False (pure traditional keyword & APR check,
      and negation_suspected is NOT used to suppress hits).
    - In Ours (controlled_harness): include_prerequisite_rules=True, and negation_suspected is passed
      to L3 purely as a contextual verification cue (L2 never self-exempts prohibited words).
    """
    raw_text = submission.raw_text
    signals: list[RuleSignal] = []

    for rule in rules:
        if not rule.is_enabled:
            continue

        if rule.operator_type == "lexicon":
            keywords: list[str] = rule.pattern_config.get("keywords", [])
            neg_cues: list[str] = rule.pattern_config.get("subclause_negation_cues", [])

            # Avoid duplicate overlapping matches like "超低利率" and "低利率" at the exact same tail
            occupied_spans: list[tuple[int, int]] = []
            sorted_keywords = sorted(keywords, key=len, reverse=True)

            for kw in sorted_keywords:
                for occ_idx, m in enumerate(re.finditer(re.escape(kw), raw_text)):
                    s, e = m.start(), m.end()
                    if any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied_spans):
                        continue
                    occupied_spans.append((s, e))
                    prefix_in_clause, full_subclause = _extract_same_subclause(raw_text, s, e)
                    has_neg_cue = any(cue in prefix_in_clause for cue in neg_cues)
                    signals.append(
                        RuleSignal(
                            rule_id=rule.rule_id,
                            rule_name=rule.rule_name,
                            operator_type="lexicon",
                            matched_text=kw,
                            start_offset=s,
                            end_offset=e,
                            occurrence_index=occ_idx,
                            target_clause_id=rule.target_clause_id,
                            related_penalty_id=rule.related_penalty_id,
                            default_finding_type=rule.default_finding_type,
                            severity=rule.severity,
                            negation_suspected=has_neg_cue,
                            subclause_snippet=full_subclause.strip(),
                            reason_hint=(
                                f"命中禁用/敏感词“{kw}”（同分句检测到否定/免责线索，需模型核查语境）"
                                if has_neg_cue
                                else f"命中监管明确禁用诱导/绝对化表述“{kw}”"
                            ),
                        )
                    )

        elif rule.operator_type == "disclosure":
            trigger_patterns: list[str] = rule.pattern_config.get("trigger_patterns", [])
            required_patterns: list[str] = rule.pattern_config.get("required_patterns", [])
            has_required = any(re.search(req_pat, raw_text) for req_pat in required_patterns)
            if not has_required:
                for trig_pat in trigger_patterns:
                    m = re.search(trig_pat, raw_text)
                    if m:
                        s, e = m.start(), m.end()
                        _, full_subclause = _extract_same_subclause(raw_text, s, e)
                        signals.append(
                            RuleSignal(
                                rule_id=rule.rule_id,
                                rule_name=rule.rule_name,
                                operator_type="disclosure",
                                matched_text=m.group(0),
                                start_offset=s,
                                end_offset=e,
                                occurrence_index=0,
                                target_clause_id=rule.target_clause_id,
                                related_penalty_id=rule.related_penalty_id,
                                default_finding_type=rule.default_finding_type,
                                severity=rule.severity,
                                negation_suspected=False,
                                subclause_snippet=full_subclause.strip(),
                                reason_hint=f"宣传具体日/月息费（“{m.group(0)}”），但全文未按规定明示年化利率",
                            )
                        )
                        break

        elif rule.operator_type == "prerequisite":
            if not include_prerequisite_rules:
                continue
            if submission.has_verifiable_contract_text:
                continue
            bound_patterns: list[str] = rule.pattern_config.get("contract_bound_patterns", [])
            for pat in bound_patterns:
                m = re.search(pat, raw_text)
                if m:
                    s, e = m.start(), m.end()
                    _, full_subclause = _extract_same_subclause(raw_text, s, e)
                    signals.append(
                        RuleSignal(
                            rule_id=rule.rule_id,
                            rule_name=rule.rule_name,
                            operator_type="prerequisite",
                            matched_text=m.group(0),
                            start_offset=s,
                            end_offset=e,
                            occurrence_index=0,
                            target_clause_id=rule.target_clause_id,
                            related_penalty_id=rule.related_penalty_id,
                            default_finding_type="needs_evidence",
                            severity=rule.severity,
                            negation_suspected=False,
                            subclause_snippet=full_subclause.strip(),
                            reason_hint=(
                                f"文案涉及具体息费减免或合同约定参数（“{m.group(0)}”），但本次送审未随附底层贷款合同及收费表原文，需触发 needs_evidence 核验合同一致性"
                            ),
                        )
                    )
                    break

    signals.sort(key=lambda item: (item.start_offset, item.end_offset))
    return signals
