from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.llm.base import LLMCompletionResult, LLMProvider
from app.pipeline.l0_scene import KnowledgeBundle
from app.pipeline.l1_ingest import CanonicalSubmission
from app.schemas.domain import RawLLMFinding, RuleSignal, SuppressedSignal


@dataclass
class HarnessLLMOutput:
    findings: list[RawLLMFinding]
    suppressed_signals: list[SuppressedSignal]
    completion: LLMCompletionResult


def _parse_findings_list(raw_list: Any) -> list[RawLLMFinding]:
    if not isinstance(raw_list, list):
        return []
    parsed: list[RawLLMFinding] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        ftype = item.get("finding_type", "non_compliant")
        if ftype not in ("non_compliant", "needs_evidence", "reminder"):
            ftype = "non_compliant"
        sev = item.get("severity", "medium")
        if sev not in ("high", "medium", "low"):
            sev = "medium"
        try:
            conf = float(item.get("confidence_score", 8.5))
        except (TypeError, ValueError):
            conf = 8.5
        conf = max(0.0, min(10.0, conf))
        try:
            occ = max(0, int(item.get("occurrence_index", 0)))
        except (TypeError, ValueError):
            occ = 0
        parsed.append(
            RawLLMFinding(
                finding_type=ftype,
                severity=sev,
                confidence_score=conf,
                clause_id=(str(item["clause_id"]).strip() if item.get("clause_id") else None),
                legal_basis_override=(
                    str(item["legal_basis"]).strip()
                    if item.get("legal_basis")
                    else None
                ),
                exact_quote=str(item.get("exact_quote") or ""),
                occurrence_index=occ,
                context_snippet=str(item.get("context_snippet") or ""),
                analysis=str(item.get("analysis") or "发现潜在合规关注点"),
                suggested_fix=str(item.get("suggested_fix") or "建议结合法规要求修订或补充核验材料"),
            )
        )
    return parsed


def _parse_suppressed_list(raw_list: Any) -> list[SuppressedSignal]:
    if not isinstance(raw_list, list):
        return []
    out: list[SuppressedSignal] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("rule_id") or "").strip()
        mtext = str(item.get("matched_text") or "").strip()
        reason = str(item.get("suppression_reason") or "").strip()
        if rid and reason:
            out.append(SuppressedSignal(rule_id=rid, matched_text=mtext, suppression_reason=reason))
    return out


def run_controlled_llm_harness(
    *,
    provider: LLMProvider,
    bundle: KnowledgeBundle,
    submission: CanonicalSubmission,
    rule_signals: list[RuleSignal],
    temperature: float = 0.0,
    max_tokens: int = 4096,
) -> HarnessLLMOutput:
    """
    L3 (Ours · controlled_harness):
    Injects ONLY scoped & effective clauses from the verified KnowledgeBundle,
    passes L2 rule clues for disambiguation, and strictly separates non_compliant vs needs_evidence.
    """
    scoped_clauses = bundle.get_scoped_effective_clauses()
    clauses_block = json.dumps(
        [
            {
                "clause_id": c.clause_id,
                "citation": f"{c.doc_title}（{c.doc_no}）{c.article_label}",
                "official_text": c.official_text,
            }
            for c in scoped_clauses
        ],
        ensure_ascii=False,
        indent=2,
    )
    signals_block = json.dumps(
        [
            {
                "rule_id": s.rule_id,
                "matched_text": s.matched_text,
                "occurrence_index": s.occurrence_index,
                "target_clause_id": s.target_clause_id,
                "default_finding_type": s.default_finding_type,
                "negation_suspected": s.negation_suspected,
                "subclause_snippet": s.subclause_snippet,
                "reason_hint": s.reason_hint,
            }
            for s in rule_signals
        ],
        ensure_ascii=False,
        indent=2,
    )

    system_prompt = f"""你是商业银行总行消费者权益保护部的高级合规智能审查引擎。
当前审查场景：{bundle.scene.scene_name}（scene_id={bundle.scene.scene_id}）。
底层产品合同文本随附状态：{"已随附合同文本" if submission.has_verifiable_contract_text else "【未随附】底层贷款合同及收费公示表文本（仅送审营销文案）"}。

【受控法规库（你只能从以下受控 clause_id 中引用，严禁编造不存在的编号或跨业务引用保险/资管代销条款）】：
{clauses_block}

【三大核心判定准则】：
1. 否定与免责反例防误报（极高优先级）：
   - 当送审文本是在作【风险提示、消保教育、防诈骗声明或明确否定声明】（例如“本行从不承诺‘低门槛、秒到账、无条件放款’”“不以任何名义收取贷前中介费或包过费”“凡宣称‘零成本、百分百下款’均属误导宣传”）时，该表述完全合规！
   - 若 L2 规则初筛信号命中了这类正向合规免责语句中的词汇，你必须将其放入 `suppressed_signals` 予以消歧豁免，且【绝不能】输出为 `findings`！
   - 注意区分跨分句陷阱：若前句警示外部中介“低利率”，后句却宣称本行产品“超低利率、零门槛”或“无需抵押，秒到账”，则本行自身违规承诺部分仍属明确不合规（`non_compliant`），注意用 `occurrence_index`（0起算）与 `context_snippet` 指向违规那一次出现！
2. 明确不合规（`finding_type = "non_compliant"`）：
   - 包括但不限于：使用第10条第（七）项禁用诱导词（低门槛/零门槛/秒到账/低利率/超低利率/无成本等）；宣传日息/月息却未明示年化利率（REG-01-ART22）；规避敏感词但实质诱导过度借贷、弱化还款风险或暗示轻松获批（如“闭眼申请几乎人人有份”“先花明天的钱”“账单压力微乎其微”，引用 REG-01-ART23 或 REG-06-ART13）；收银台支付默认勾选开通消费贷（REG-06-PAY-SEP）。
3. 严守认识论边界——识别“依据不足”（`finding_type = "needs_evidence"`）：
   - 当营销文案表述克制、已明示年化利率且无违规诱导词，但宣称了需与底层合同核对的具体息费减免或履约规则（如“限时免收提前还款违约金”“叠加立减80BP优惠券”“还款宽限期免计罚息”“按《贷款合同》/收费表执行”），且当前【未随附】底层产品合同及收费表时：
   - 依据《金融产品网络营销管理办法》第八条（REG-06-ART08），你【严禁】臆断其“违规”，也【严禁】无证据直接放行，必须输出 `finding_type = "needs_evidence"`，在 `suggested_fix` 中明确要求申请部门补充《个人信用消费贷款合同》/收费公示表对应条款供审查员核验一致性，并提示核对页面展示显著性。
   - 若文案仅为标准常规的产品介绍（明示单利年化利率区间、以审批结果为准、理性借贷提示，未作特殊费用减免或合同专项权益承诺），则无需强行输出 `needs_evidence`，保持零发现通过（`findings: []`）。

【输出 JSON Schema 严格要求】：
只输出一个合法 JSON 对象：
{{
  "findings": [
    {{
      "finding_type": "non_compliant | needs_evidence",
      "severity": "high | medium | low",
      "confidence_score": 9.2,
      "clause_id": "必须取自上述受控法规库的 clause_id",
      "exact_quote": "必须逐字复制送审原文中的精确子串（不得增删改任何标点或文字）",
      "occurrence_index": 0,
      "context_snippet": "包含 exact_quote 在内的原文前后约25字连续原文片段",
      "analysis": "严谨客观的合规判定分析",
      "suggested_fix": "可直接写入《消保审查意见书》的具体修改意见或需补充核验的合同材料清单"
    }}
  ],
  "suppressed_signals": [
    {{
      "rule_id": "被豁免的 L2 rule_id",
      "matched_text": "被豁免的词",
      "suppression_reason": "说明为何属于否定/免责/消保警示合规语境"
    }}
  ]
}}"""

    user_prompt = f"""【送审营销推文原文（不可变快照）】：
<<<SUBMISSION_START>>>
{submission.raw_text}
<<<SUBMISSION_END>>>

【L2 确定性规则初筛线索（请逐条核查语境，属合规否定/免责的请放入 suppressed_signals）】：
{signals_block}

请严格按 JSON Schema 输出审查结果。"""

    completion = provider.complete_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    findings = _parse_findings_list(completion.parsed_json.get("findings"))
    suppressed = _parse_suppressed_list(completion.parsed_json.get("suppressed_signals"))
    return HarnessLLMOutput(findings=findings, suppressed_signals=suppressed, completion=completion)


def run_raw_llm_baseline(
    *,
    provider: LLMProvider,
    submission: CanonicalSubmission,
    temperature: float = 0.0,
    max_tokens: int = 4096,
) -> HarnessLLMOutput:
    """
    L3 (Baseline-2 · raw_llm):
    Thin single-shot call to the EXACT same model & temperature without controlled
    local regulation injection, without L2 signals, and without post-hoc guardrail repair.
    """
    system_prompt = """你是一名银行消保合规审查助手。请审查用户提交的银行个人消费贷营销文案，找出其中的不合规问题（如需要补充核实材料也可指出），给出法规依据和修改建议。
请严格输出如下 JSON 格式：
{
  "findings": [
    {
      "finding_type": "non_compliant | needs_evidence",
      "severity": "high | medium | low",
      "confidence_score": 8.5,
      "legal_basis": "引用的法规名称、文号及具体条项号",
      "exact_quote": "问题对应的原文片段",
      "occurrence_index": 0,
      "analysis": "问题原因分析",
      "suggested_fix": "修改建议"
    }
  ]
}"""
    user_prompt = f"请审查以下个人消费贷营销文案：\n\n{submission.raw_text}"
    completion = provider.complete_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    findings = _parse_findings_list(completion.parsed_json.get("findings"))
    return HarnessLLMOutput(findings=findings, suppressed_signals=[], completion=completion)
