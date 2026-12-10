from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import time
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from app.config import Settings
from app.llm.base import LLMCompletionResult, LLMProvider
from app.schemas.domain import CopilotResponse, MaterialInput, SubmissionCreateRequest


class ReplayProvider(LLMProvider):
    provider_name = "demo-replay"
    default_model = "demo-replay"

    def __init__(self, path: Path):
        self.payload = path.read_text(encoding="utf-8")

    def complete_json(self, **kwargs) -> LLMCompletionResult:
        return LLMCompletionResult(
            parsed_json=json.loads(self.payload),
            raw_content=self.payload,
            reasoning_content="",
            requested_model=self.default_model,
            response_model=self.default_model,
            latency_ms=0,
        )


def demo_submission(req: SubmissionCreateRequest, samples) -> SubmissionCreateRequest:
    if req.source_type != "preset_sample":
        return req.model_copy(update={"preset_sample_code": None, "execution_mode": "controlled_harness"})

    sample = next((item for item in samples if item.sample_code == req.preset_sample_code), None)
    if sample is None:
        raise HTTPException(422, "演示样本不存在")

    return SubmissionCreateRequest(
        title=sample.title,
        applicant_dept=sample.applicant_dept,
        channel_desc=sample.channel_desc,
        source_type="preset_sample",
        preset_sample_code=sample.sample_code,
        materials=[MaterialInput(name=f"{sample.sample_code}.txt", content_text=sample.raw_text)],
    )


def demo_copilot(execution: dict, findings: list[dict], focused: dict | None) -> CopilotResponse:
    if execution["response_model"] != "demo-replay":
        return CopilotResponse(reply_markdown="**规则初审** · 本送审件可继续人工裁决。预置研判示例可在「基准样本审查」的综合送审件中查看。")

    if focused is not None:
        code = focused["display_code"]
        return CopilotResponse(
            reply_markdown=f"**预置研判示例** · [{code}]\n\n"
            f"{focused['analysis']}\n\n**建议复核**\n\n{focused['suggested_fix']}",
            target_finding_id=focused["finding_id"],
            target_display_code=code,
            draft_fix_candidate=focused["suggested_fix"],
            referenced_display_codes=[code],
        )

    lines = ["**预置研判示例** · 请逐项核对原文、依据与整改要求。"]
    for finding in findings:
        lines.append(f"- [{finding['display_code']}] {finding['suggested_fix']}")
    return CopilotResponse(
        reply_markdown="\n\n".join(lines),
        referenced_display_codes=[finding["display_code"] for finding in findings],
    )


@dataclass
class Visitor:
    settings: Settings
    expires: float
    last_seen: float
    active_requests: int = 0
    submissions: int = 0
    mutations: int = 0


class DemoWorkspaces:
    """Keep anonymous demo data separate and bounded within one service process."""

    cookie = "fincp_demo_visitor"
    lifetime = 3600
    max_visitors = 128
    max_submissions = 24
    max_mutations = 240
    max_body_bytes = 128 * 1024
    admissions_per_minute = 30
    idle_eviction_seconds = 300

    def __init__(self, baseline: Settings, root: Path, secure_cookie: bool):
        self.baseline = baseline
        self.root = root
        self.secure_cookie = secure_cookie
        self.visitors: dict[str, Visitor] = {}
        self.admission_budget = float(self.admissions_per_minute)
        self.budget_updated = time.monotonic()

    def remove(self, token: str) -> None:
        shutil.rmtree(self.visitors[token].settings.data_dir)
        del self.visitors[token]

    def remove_expired(self, now: float) -> None:
        for token, visitor in tuple(self.visitors.items()):
            if visitor.expires <= now and not visitor.active_requests:
                self.remove(token)

    async def clean_periodically(self) -> None:
        while True:
            await asyncio.sleep(30)
            self.remove_expired(time.monotonic())

    def admit(self, now: float) -> bool:
        rate = self.admissions_per_minute / 60
        self.admission_budget = min(self.admissions_per_minute, self.admission_budget + (now - self.budget_updated) * rate)
        self.budget_updated = now
        if self.admission_budget < 1:
            return False
        if len(self.visitors) >= self.max_visitors:
            idle = [
                (visitor.last_seen, token) for token, visitor in self.visitors.items()
                if not visitor.active_requests and now - visitor.last_seen >= self.idle_eviction_seconds
            ]
            if not idle:
                return False
            self.remove(min(idle)[1])
        self.admission_budget -= 1
        return True

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)
        if path.startswith("/api/settings/ai"):
            return JSONResponse({"detail": "公开演示使用固定配置"}, status_code=403)
        if request.method in {"POST", "PUT", "PATCH"}:
            length = request.headers.get("content-length", "")
            if not length.isascii() or not length.isdecimal():
                return JSONResponse({"detail": "请求需要有效的 Content-Length"}, status_code=411)
            if int(length) > self.max_body_bytes:
                return JSONResponse({"detail": "公开演示请求大小上限为 128 KB"}, status_code=413)

        now = time.monotonic()
        token = request.cookies.get(self.cookie)
        self.remove_expired(now)

        visitor = self.visitors.get(token) if token else None
        created = visitor is None or visitor.expires <= now
        if created:
            if path != "/api/bootstrap" or request.method != "GET":
                if path == "/api/sessions" and request.method == "GET":
                    return JSONResponse({"sessions": []}, headers={"Cache-Control": "no-store"})
                status = 404 if request.method == "GET" else 403
                return JSONResponse({"detail": "请从演示首页开始或刷新页面"}, status_code=status)
            if not self.admit(now):
                return JSONResponse(
                    {"detail": "演示服务繁忙，请稍后刷新重试"},
                    status_code=503,
                    headers={"Retry-After": "30"},
                )
            token = secrets.token_urlsafe(24)
            folder = self.root / token
            folder.mkdir()
            settings = replace(
                self.baseline,
                data_dir=folder,
                db_path=folder / "fincp_audit.db",
                traces_dir=folder / "traces",
            )
            shutil.copyfile(self.baseline.db_path, settings.db_path)
            visitor = Visitor(settings=settings, expires=now + self.lifetime, last_seen=now)
            self.visitors[token] = visitor

        assert visitor is not None
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if visitor.mutations >= self.max_mutations:
                return JSONResponse({"detail": "当前演示会话已达到操作次数上限"}, status_code=429)
            visitor.mutations += 1
        if request.method == "POST" and path in {"/api/submissions/audit", "/api/submissions/upload"}:
            if visitor.submissions >= self.max_submissions:
                return JSONResponse({"detail": "当前演示会话已达到送审次数上限"}, status_code=429)
            visitor.submissions += 1

        request.state.demo_settings = visitor.settings
        visitor.last_seen = now
        visitor.active_requests += 1
        try:
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            if created:
                response.set_cookie(
                    self.cookie, token, max_age=self.lifetime, path="/api",
                    httponly=True, secure=self.secure_cookie, samesite="strict",
                )
            return response
        finally:
            visitor.active_requests -= 1
