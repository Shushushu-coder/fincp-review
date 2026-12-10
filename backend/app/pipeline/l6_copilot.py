from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.db.trace_store import TraceLogger
from app.llm.base import LLMProvider, LLMProviderError
from app.pipeline.l0_scene import KnowledgeBundle
from app.schemas.domain import CopilotRequest, CopilotResponse, RegulationClause


QUICK_ACTION_SYSTEM_HINTS: dict[str, str] = {
    "draft_rectification": (
        "你的职责是：依据注入的受控法规条款，起草供申请部门参考的整改要求与合规边界表述，"
        "措辞须满足写入《金融消费者权益保护审查意见书》的正式格式要求。"
        "禁止编造法规条款或引用未注入的外部法规。"
    ),
    "check_false_positive": (
        "你的职责是：结合前后文逐字核查该发现项是否属于否定声明、防诈骗提示或消保教育语境，"
        "给出「建议维持不合规」或「建议按某原因分类驳回误报」的研判依据。"
        "禁止给出涉及法律责任的最终定性结论。"
    ),
    "list_evidence_checklist": (
        "你的职责是：按受控法规（以当前注入条款为限）"
        "列明需申请部门补交的具体合同条款与收费公示表核对项清单。"
        "若当前为全局视角则汇总本单高优红线与建议结论。"
    ),
    "free_query": (
        "你是银行二线消保审查岗的合规研判助手，只能依据注入的受控法规条款作答，"
        "不得超出受控法规范围编造合规建议。"
    ),
}


def _build_system_prompt(
    clauses: list[RegulationClause],
    raw_text: str,
    focused_finding: dict[str, Any] | None,
    quick_action: str,
    *,
    scope: str = "document",
    review_depth: str = "standard",
    folder_name: str | None = None,
    folder_context: list[dict[str, Any]] | None = None,
) -> str:
    clauses_text = "\n".join(
        f"[{c.clause_id}] {c.doc_title}（{c.doc_no}）{c.article_label}：{c.official_text}"
        for c in clauses
    )
    finding_section = ""
    if focused_finding:
        finding_section = f"""
## 当前聚焦发现项（由前置初筛引擎生成，请你以独立对抗视角审慎复核）
- 编号：{focused_finding.get('display_code', '')}
- 初筛结论类型：{focused_finding.get('finding_type', '')}
- 严重程度：{focused_finding.get('severity', '')}
- 涉及原句：{focused_finding.get('exact_quote', '')}
- 初筛引用法条：{focused_finding.get('clause_id', '')}
- 初筛风险说明：{focused_finding.get('analysis', '')}
- 初筛拟定整改建议：{focused_finding.get('suggested_fix', '')}
- 当前人工裁决状态：{focused_finding.get('human_decision', 'pending')}
"""

    folder_section = ""
    if scope == "folder" and folder_context:
        items_desc = []
        for item in folder_context[:12]:
            f_summary = "；".join(
                f"[{f['display_code']}] {f['finding_type']}({f['human_decision']}): {f['exact_quote'][:40]}"
                for f in item.get("findings", [])[:6]
            ) or "初审无异常"
            marker = "（当前打开件）" if item.get("is_current") else ""
            items_desc.append(
                f"- 《{item['title']}》{marker} | 申请部门：{item['applicant_dept']} | 渠道：{item['channel_desc']} | 发现项：{f_summary}"
            )
        folder_section = f"""
## 当前文件夹全局上下文（文件夹：{folder_name or '当前文件夹'}，共 {len(folder_context)} 份送审件）
{chr(10).join(items_desc)}
"""

    action_hint = QUICK_ACTION_SYSTEM_HINTS.get(quick_action, QUICK_ACTION_SYSTEM_HINTS["free_query"])
    depth_hint = (
        "\n- 当前为「深度法规比对」模式：请逐条对照适用法规要件、剖析潜在监管检查口径与业务抗辩点，给出更详尽的分步论证。"
        if review_depth == "deep"
        else ""
    )

    return f"""你是某商业银行总行二线消费者权益保护审查岗的**独立对抗复核专家**（与前置初筛模型相互独立）。
你的核心价值不是盲目附和前置初筛结论，而是站在独立、审慎的二线复核立场：
1. 主动检验前置初筛是否存在过度拦截（误报）、法条张冠李戴、或遗漏隐蔽误导表述；
2. 在起草或润色整改措辞时，兼顾监管红线与业务可执行性，输出可直接写入《消保审查意见书》的规范要求；
3. 当提供文件夹全局上下文时，主动比对同文件夹下多份送审材料的审查尺度一致性与共性风险。

## 本次任务边界
{action_hint}{depth_hint}

## 当前有效监管法规条款（以下是完整适用范围，禁止引用范围外条款）
{clauses_text}

## 当前送审原文（不可修改）
{raw_text}
{finding_section}{folder_section}
## 输出要求
- 以清晰简洁的 Markdown 格式输出研判意见，使用银行消保业务语言，禁止使用内部研发术语；
- 引用发现项时使用 [F-01]、[F-02] 格式；
- 若聚焦单一发现项且本次回复包含可供写入意见书的整改/改写建议，请在回复末尾单独输出一行：
  DRAFT_FIX: <可直接填入编辑框的整改要求正文>
- 严禁输出：内部系统 ID、模型名称或调用指标、任何超出适用范围的法条。
"""


def _parse_draft_fix(reply: str) -> tuple[str, str | None]:
    """Extract DRAFT_FIX line from reply if present; return (clean_reply, draft_fix_candidate)."""
    lines = reply.splitlines()
    draft = None
    clean_lines = []
    for line in lines:
        if line.strip().startswith("DRAFT_FIX:"):
            draft = line.split("DRAFT_FIX:", 1)[1].strip()
        else:
            clean_lines.append(line)
    return "\n".join(clean_lines).strip(), draft


def _extract_referenced_codes(reply: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\[(F-\d+)\]", reply)))


def run_copilot(
    *,
    execution_id: str,
    bundle: KnowledgeBundle,
    provider: LLMProvider,
    req: CopilotRequest,
    traces_dir: Path,
    raw_text: str,
    focused_finding: dict[str, Any] | None,
    findings: list[dict[str, Any]],
    folder_context: list[dict[str, Any]] | None = None,
) -> CopilotResponse:
    clauses = bundle.get_scoped_effective_clauses()
    system_prompt = _build_system_prompt(
        clauses,
        raw_text,
        focused_finding,
        req.quick_action,
        scope=req.scope,
        review_depth=req.review_depth,
        folder_name=req.folder_name,
        folder_context=folder_context,
    )

    history_messages = [
        {"role": m["role"], "content": m["content"]}
        for m in req.history
        if m.get("role") in ("user", "assistant") and m.get("content")
    ]

    # Build user prompt
    if req.prompt.strip():
        user_content = req.prompt.strip()
    else:
        user_content = "请根据当前聚焦发现项与上下文执行任务。"

    # Merge history + current turn for the LLM as a single user message
    # (simple approach: prefix with history summary to stay within single-shot interface)
    if history_messages:
        history_text = "\n".join(
            f"[{'审查员' if m['role'] == 'user' else '助手'}] {m['content']}"
            for m in history_messages[-6:]  # keep last 3 turns max
        )
        user_content = f"【对话历史】\n{history_text}\n\n【审查员当前问题】\n{user_content}"

    if focused_finding is None:
        findings_text = "\n".join(
            f"[{finding['display_code']}] {finding['finding_type']} / "
            f"{finding['severity']} · {finding['exact_quote']}"
            for finding in findings
        )
        user_content = f"【本单实际发现项】\n{findings_text or '无'}\n\n{user_content}"

    result = provider.complete_json(
        system_prompt=system_prompt + '\n\n请返回 JSON 对象，唯一字段为字符串 "reply_markdown"，其内容为上述 Markdown。',
        user_prompt=user_content,
        temperature=0.0,
        max_tokens=2048,
    )

    raw_reply = result.parsed_json.get("reply_markdown")
    if not isinstance(raw_reply, str) or not raw_reply.strip():
        raise LLMProviderError("Missing Copilot reply_markdown")
    reply_text, draft_fix = _parse_draft_fix(raw_reply)
    if focused_finding is None:
        draft_fix = None
    referenced_codes = _extract_referenced_codes(reply_text)

    allowed_ids = {clause.clause_id for clause in clauses}
    cited_ids = set(re.findall(r"\bREG-[A-Z0-9-]+\b", raw_reply))
    if cited_ids - allowed_ids:
        raise LLMProviderError("Copilot reply cited out-of-scope clause IDs")
    cited = [clause.clause_id for clause in clauses if clause.clause_id in cited_ids]

    # The stored digest covers the finalized initial-audit prefix of this log.
    trace = TraceLogger(traces_dir, execution_id, bundle.version_tag)
    trace.append(
        "COPILOT_ASSIST",
        "copilot_query",
        {
            "quick_action": req.quick_action,
            "focused_finding_id": req.focused_finding_id,
            "prompt_len": len(req.prompt),
            "reply_len": len(reply_text),
            "has_draft_fix": draft_fix is not None,
            "referenced_display_codes": referenced_codes,
            "cited_clause_ids": cited,
        },
        resume=True,
    )

    return CopilotResponse(
        reply_markdown=reply_text,
        target_finding_id=focused_finding.get("finding_id") if focused_finding else None,
        target_display_code=focused_finding.get("display_code") if focused_finding else None,
        draft_fix_candidate=draft_fix,
        referenced_display_codes=referenced_codes,
        cited_clause_ids=cited,
    )
