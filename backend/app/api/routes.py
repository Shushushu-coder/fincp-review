from __future__ import annotations

import json
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from app.db.connection import create_connection
from app.db.repositories import (
    OpinionReadOnlyError,
    OptimisticLockConflictError,
    adjudicate_finding_atomic,
    get_execution_bundle,
    get_kb_snapshot_by_id,
    get_sessions_list,
)
from app.llm.base import LLMProviderError
from app.pipeline.l6_copilot import run_copilot
from app.pipeline.l1_ingest import SubmissionValidationError
from app.pipeline.l5_adjudication import (
    InvalidConclusionError,
    PendingFindingsBlockError,
    generate_or_refresh_opinion,
)
from app.pipeline.orchestrator import (
    enrich_finding_dict,
    execute_audit_pipeline,
    format_execution_response,
)
from app.schemas.domain import (
    AISettingsPublic,
    AISettingsTestRequest,
    AISettingsTestResponse,
    AISettingsUpdateRequest,
    AdjudicateRequest,
    CopilotRequest,
    CopilotResponse,
    MaterialInput,
    OpinionGenerateRequest,
    SubmissionCreateRequest,
)
from app.services.ai_settings import (
    RuntimeAIConfig,
    build_providers,
    load_runtime_ai_config,
    save_runtime_ai_config,
    test_deepseek_connection,
    to_public_dict,
)
from app.services.public_demo import demo_copilot, demo_submission

api_router = APIRouter()


def _request_settings(request: Request):
    return getattr(request.state, "demo_settings", request.app.state.settings)


def _decode_uploaded_txt(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    raise SubmissionValidationError("上传文件编码无法识别，请上传 UTF-8 或 GBK/GB18030 编码的 .txt 纯文本文件")


@api_router.get("/bootstrap")
def get_bootstrap(request: Request) -> dict:
    """
    Workbench initialization endpoint:
    Reads ONLY preset_samples.json and read-only baseline KB provenance (Option A).
    Never reads or exposes eval_assertions.json gold labels.
    """
    settings = _request_settings(request)
    bundle = request.app.state.kb_bundle
    conn = create_connection(settings.db_path)
    try:
        snap = get_kb_snapshot_by_id(conn, bundle.snapshot_id) or {}
    finally:
        conn.close()

    scoped_clauses = bundle.get_scoped_effective_clauses()
    return {
        "public_demo": request.app.state.public_demo,
        "scene": bundle.scene.model_dump(),
        "kb_snapshot": {
            "snapshot_id": bundle.snapshot_id,
            "version_tag": bundle.version_tag,
            "content_sha256": bundle.content_sha256,
            "lifecycle_status": snap.get("lifecycle_status", "dispatched"),
            "marked_at": snap.get("marked_at"),
            "dispatched_at": snap.get("dispatched_at"),
            "dispatched_by": snap.get("dispatched_by", "总行消费者权益保护部"),
            "dispatch_notice_no": snap.get("dispatch_notice_no", "消保智审基线〔2026〕01号"),
            "target_departments": json.loads(snap.get("target_departments_json") or '["总行零售信贷部"]'),
            "scoped_effective_clause_count": len(scoped_clauses),
            "total_catalog_clause_count": len(bundle.clauses_by_id),
            "active_rule_count": len([r for r in bundle.rules if r.is_enabled]),
            "scoped_clauses": [c.model_dump() for c in scoped_clauses],
            "active_rules": [
                {
                    "rule_id": r.rule_id,
                    "rule_name": r.rule_name,
                    "operator_type": r.operator_type,
                    "target_clause_id": r.target_clause_id,
                    "default_finding_type": r.default_finding_type,
                }
                for r in bundle.rules
                if r.is_enabled
            ],
        },
        "preset_samples": [s.model_dump() for s in bundle.preset_samples],
    }


@api_router.post("/submissions/audit")
def submit_and_audit(req: SubmissionCreateRequest, request: Request) -> dict:
    settings = _request_settings(request)
    bundle = request.app.state.kb_bundle
    provider = request.app.state.llm_provider
    if request.app.state.public_demo:
        req = demo_submission(req, bundle.preset_samples)
        if req.preset_sample_code == "SAMPLE_01":
            provider = request.app.state.demo_replay

    conn = create_connection(settings.db_path)
    try:
        return execute_audit_pipeline(
            conn=conn,
            settings=settings,
            bundle=bundle,
            provider=provider,
            req=req,
            demo_rule_only=request.app.state.public_demo and provider is None,
        )
    except SubmissionValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "SUBMISSION_TEXT_TOO_SHORT", "message": str(exc)},
        ) from exc
    finally:
        conn.close()


@api_router.post("/submissions/upload")
def upload_txt_and_audit(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form("上传营销文案送审稿", max_length=200),
    applicant_dept: str = Form("总行零售信贷部", max_length=100),
    channel_desc: str = Form("手机银行 App / 微信公众号推文", max_length=150),
) -> dict:
    filename = file.filename or "uploaded.txt"
    if not filename.lower().endswith(".txt"):
        raise HTTPException(
            status_code=422,
            detail={"code": "UNSUPPORTED_FILE_TYPE", "message": "P0 工作台当前仅接收 .txt 纯文本文件上传"},
        )
    raw_bytes = file.file.read(512 * 1024 + 1)
    if len(raw_bytes) > 512 * 1024:
        raise HTTPException(
            status_code=422,
            detail={"code": "FILE_TOO_LARGE", "message": "上传文本文件大小不得超过 512KB"},
        )

    try:
        decoded_text = _decode_uploaded_txt(raw_bytes)
        req = SubmissionCreateRequest(
            title=title.strip() or filename[:200],
            applicant_dept=applicant_dept.strip() or "总行零售信贷部",
            channel_desc=channel_desc.strip() or "手机银行 App / 微信公众号推文",
            source_type="upload_txt",
            materials=[
                MaterialInput(
                    role="primary_marketing_text",
                    name=filename,
                    content_text=decoded_text,
                )
            ],
            execution_mode="controlled_harness",
        )
        settings = _request_settings(request)
        bundle = request.app.state.kb_bundle
        provider = request.app.state.llm_provider
        conn = create_connection(settings.db_path)
        try:
            return execute_audit_pipeline(
                conn=conn,
                settings=settings,
                bundle=bundle,
                provider=provider,
                req=req,
                demo_rule_only=request.app.state.public_demo,
            )
        finally:
            conn.close()
    except SubmissionValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "SUBMISSION_TEXT_TOO_SHORT", "message": str(exc)},
        ) from exc


@api_router.get("/executions/{execution_id}")
def get_execution_detail(execution_id: str, request: Request) -> dict:
    settings = _request_settings(request)
    bundle = request.app.state.kb_bundle
    conn = create_connection(settings.db_path)
    try:
        raw = get_execution_bundle(conn, execution_id)
        if raw is None:
            raise HTTPException(status_code=404, detail=f"Execution {execution_id} not found")
        return format_execution_response(raw, bundle)
    finally:
        conn.close()


@api_router.patch("/findings/{finding_id}/adjudicate")
def adjudicate_finding_endpoint(
    finding_id: str,
    req: AdjudicateRequest,
    request: Request,
) -> dict:
    settings = _request_settings(request)
    bundle = request.app.state.kb_bundle
    conn = create_connection(settings.db_path)
    try:
        res = adjudicate_finding_atomic(conn, finding_id=finding_id, req=req)
        return {
            "finding": enrich_finding_dict(res["finding"], bundle),
            "opinion_invalidated": res["opinion_invalidated"],
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OptimisticLockConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "DECISION_VERSION_CONFLICT", "message": str(exc)},
        ) from exc
    finally:
        conn.close()


@api_router.post("/executions/{execution_id}/opinion")
def generate_opinion_endpoint(
    execution_id: str,
    req: OpinionGenerateRequest,
    request: Request,
) -> dict:
    settings = _request_settings(request)
    bundle = request.app.state.kb_bundle
    conn = create_connection(settings.db_path)
    try:
        opinion = generate_or_refresh_opinion(
            conn,
            execution_id=execution_id,
            bundle=bundle,
            req=req,
        )
        return {"opinion": opinion}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PendingFindingsBlockError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "PENDING_FINDINGS_REMAIN", "message": str(exc)},
        ) from exc
    except InvalidConclusionError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_OPINION_CONCLUSION", "message": str(exc)},
        ) from exc
    except OpinionReadOnlyError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "OPINION_ALREADY_DISPATCHED_READONLY", "message": str(exc)},
        ) from exc
    finally:
        conn.close()


@api_router.get("/sessions")
def list_sessions(request: Request) -> dict:
    """
    GET /api/sessions
    返回所有 controlled_harness 会话（排除 eval sandbox）及计算好的 business_status。
    仅读，零 DB 写入。
    """
    settings = _request_settings(request)
    conn = create_connection(settings.db_path)
    try:
        sessions = get_sessions_list(conn)
        return {"sessions": sessions}
    finally:
        conn.close()


@api_router.post("/executions/{execution_id}/copilot", response_model=CopilotResponse)
def copilot_query(
    execution_id: str,
    req_body: CopilotRequest,
    request: Request,
) -> CopilotResponse:
    """
    POST /api/executions/{execution_id}/copilot
    只读受控合规研判接口。严禁修改任何业务表（仅追加审计 trace）。
    """
    settings = _request_settings(request)
    bundle = request.app.state.kb_bundle
    primary_provider = request.app.state.llm_provider
    copilot_provider = getattr(request.app.state, "copilot_provider", None) or primary_provider

    if copilot_provider is None and not request.app.state.public_demo:
        raise HTTPException(
            status_code=503,
            detail={"code": "LLM_PROVIDER_UNAVAILABLE", "message": "研判服务未配置，暂不可用"},
        )

    folder_context: list[dict] = []
    conn = create_connection(settings.db_path)
    try:
        raw_bundle = get_execution_bundle(conn, execution_id)
        if raw_bundle is None or raw_bundle["execution"]["execution_mode"] != "controlled_harness":
            raise HTTPException(status_code=404, detail=f"Execution {execution_id} not found")

        sub = raw_bundle["submission"]
        if sub is None or (sub["applicant_dept"] == "评测基准沙箱" and sub["title"].startswith("[EVAL-")):
            raise HTTPException(status_code=404, detail=f"Execution {execution_id} not found")
        if raw_bundle["execution"]["task_status"] not in ("completed", "degraded_fallback"):
            raise HTTPException(status_code=409, detail="请等待初审完成后发起研判")

        focused_finding: dict | None = None
        if req_body.focused_finding_id:
            matched = [
                f for f in raw_bundle["findings"]
                if f["finding_id"] == req_body.focused_finding_id
            ]
            focused_finding = matched[0] if matched else None

        if req_body.scope == "folder" and req_body.folder_sibling_ids:
            seen_ids: set[str] = set()
            for sib_id in req_body.folder_sibling_ids[:12]:
                if sib_id in seen_ids:
                    continue
                seen_ids.add(sib_id)
                sib_bundle = raw_bundle if sib_id == execution_id else get_execution_bundle(conn, sib_id)
                if not sib_bundle or not sib_bundle.get("submission"):
                    continue
                sib_sub = sib_bundle["submission"]
                if sib_sub["applicant_dept"] == "评测基准沙箱":
                    continue
                folder_context.append(
                    {
                        "execution_id": sib_id,
                        "is_current": sib_id == execution_id,
                        "title": sib_sub["title"],
                        "applicant_dept": sib_sub["applicant_dept"],
                        "channel_desc": sib_sub["channel_desc"],
                        "findings": [
                            {
                                "display_code": f["display_code"],
                                "finding_type": f["finding_type"],
                                "human_decision": f["human_decision"],
                                "exact_quote": f["exact_quote"],
                            }
                            for f in sib_bundle.get("findings", [])
                        ],
                    }
                )

    finally:
        conn.close()

    if req_body.focused_finding_id and focused_finding is None:
        raise HTTPException(status_code=404, detail="Finding not found in this execution")

    if request.app.state.public_demo:
        return demo_copilot(raw_bundle["execution"], raw_bundle["findings"], focused_finding)

    try:
        return run_copilot(
            execution_id=execution_id,
            bundle=bundle,
            provider=copilot_provider,
            req=req_body,
            traces_dir=settings.traces_dir,
            raw_text=sub["raw_text"],
            focused_finding=focused_finding,
            findings=raw_bundle["findings"],
            folder_context=folder_context or None,
        )
    except LLMProviderError as exc:
        # Graceful fallback to primary provider if enabled and the distinct secondary model endpoint is unavailable
        allow_fallback = getattr(request.app.state, "ai_allow_fallback", True)
        if allow_fallback and primary_provider is not None and primary_provider is not copilot_provider:
            try:
                return run_copilot(
                    execution_id=execution_id,
                    bundle=bundle,
                    provider=primary_provider,
                    req=req_body,
                    traces_dir=settings.traces_dir,
                    raw_text=sub["raw_text"],
                    focused_finding=focused_finding,
                    findings=raw_bundle["findings"],
                    folder_context=folder_context or None,
                )
            except LLMProviderError as fallback_exc:
                raise HTTPException(status_code=503, detail="合规研判服务暂不可用") from fallback_exc
        raise HTTPException(status_code=503, detail="合规研判服务暂不可用") from exc


@api_router.get("/settings/ai", response_model=AISettingsPublic)
def get_ai_settings_endpoint(request: Request) -> AISettingsPublic:
    settings = request.app.state.settings
    cfg = getattr(request.app.state, "ai_config", None) or load_runtime_ai_config(settings)
    return AISettingsPublic(**to_public_dict(cfg))


@api_router.put("/settings/ai", response_model=AISettingsPublic)
def update_ai_settings_endpoint(
    req_body: AISettingsUpdateRequest,
    request: Request,
) -> AISettingsPublic:
    settings = request.app.state.settings
    current_cfg = getattr(request.app.state, "ai_config", None) or load_runtime_ai_config(settings)
    base_url = req_body.base_url.strip().rstrip("/")
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        raise HTTPException(status_code=422, detail="接口地址必须以 http:// 或 https:// 开头")

    next_key = current_cfg.api_key
    if req_body.api_key is not None and req_body.api_key.strip():
        next_key = req_body.api_key.strip()

    updated = RuntimeAIConfig(
        provider=req_body.provider,
        api_key=next_key,
        base_url=base_url,
        audit_model=req_body.audit_model.strip(),
        copilot_model=req_body.copilot_model.strip(),
        timeout_seconds=req_body.timeout_seconds,
        allow_fallback=req_body.allow_fallback,
    )
    save_runtime_ai_config(settings, updated)

    # Hot-reload runtime providers immediately without server restart
    audit_provider, copilot_provider = build_providers(updated)
    request.app.state.ai_config = updated
    request.app.state.llm_provider = audit_provider
    request.app.state.copilot_provider = copilot_provider
    request.app.state.ai_allow_fallback = updated.allow_fallback

    return AISettingsPublic(**to_public_dict(updated))


@api_router.post("/settings/ai/test", response_model=AISettingsTestResponse)
def test_ai_settings_endpoint(
    req_body: AISettingsTestRequest,
    request: Request,
) -> AISettingsTestResponse:
    settings = request.app.state.settings
    current_cfg = getattr(request.app.state, "ai_config", None) or load_runtime_ai_config(settings)
    base_url = req_body.base_url.strip().rstrip("/")
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        raise HTTPException(status_code=422, detail="接口地址必须以 http:// 或 https:// 开头")

    effective_key = (
        req_body.api_key.strip()
        if req_body.api_key is not None and req_body.api_key.strip()
        else current_cfg.api_key
    )
    res = test_deepseek_connection(
        api_key=effective_key,
        base_url=base_url,
        model=req_body.model.strip(),
        timeout_seconds=req_body.timeout_seconds,
    )
    return AISettingsTestResponse(**res)
