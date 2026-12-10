from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.routes import api_router
from app.config import Settings, get_settings
from app.db.connection import create_connection, init_database
from app.db.repositories import ensure_baseline_snapshot
from app.db.trace_store import write_frozen_snapshot_file
from app.llm.base import LLMProvider
from app.pipeline.l0_scene import load_and_validate_knowledge_bundle
from app.services.ai_settings import build_providers, load_runtime_ai_config
from app.services.public_demo import DemoWorkspaces, ReplayProvider


def bootstrap_runtime(settings: Settings, llm_provider_override: LLMProvider | None = None):
    init_database(settings.db_path, settings.schema_sql_path)
    kb_bundle = load_and_validate_knowledge_bundle(settings.seeds_dir)

    snap_path, verified_sha = write_frozen_snapshot_file(
        settings.snapshots_dir,
        kb_bundle.version_tag,
        kb_bundle.canonical_payload,
    )
    rel_snap_path = f"data/snapshots/{snap_path.name}"

    conn = create_connection(settings.db_path)
    try:
        ensure_baseline_snapshot(
            conn,
            snapshot_id=kb_bundle.snapshot_id,
            version_tag=kb_bundle.version_tag,
            scene_id=kb_bundle.scene.scene_id,
            snapshot_rel_path=rel_snap_path,
            content_sha256=kb_bundle.content_sha256,
            diff_stat={
                "regulations_count": len(kb_bundle.clauses_by_id),
                "scoped_effective_count": len(kb_bundle.get_scoped_effective_clauses()),
                "penalties_count": len(kb_bundle.penalties_by_id),
                "rules_count": len(kb_bundle.rules),
                "snapshot_file_sha256": verified_sha,
            },
        )
    finally:
        conn.close()

    ai_config = load_runtime_ai_config(settings)
    if llm_provider_override is not None:
        provider: LLMProvider | None = llm_provider_override
        copilot_provider: LLMProvider | None = llm_provider_override
    else:
        provider, copilot_provider = build_providers(ai_config)

    return kb_bundle, provider, copilot_provider, ai_config


def create_app(
    custom_data_dir: Path | None = None,
    llm_provider_override: LLMProvider | None = None,
    public_demo: bool | None = None,
) -> FastAPI:
    if public_demo is None:
        public_demo = os.getenv("FINCP_PUBLIC_DEMO") == "1"
    settings = get_settings(custom_data_dir)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        if public_demo:
            with TemporaryDirectory(prefix="fincp-demo-") as root:
                root_path = Path(root)
                baseline = get_settings(root_path / "baseline")
                replay = ReplayProvider(baseline.seeds_dir / "demo_replay_sample_01.json")
                kb_bundle, _, _, _ = bootstrap_runtime(baseline, replay)
                conn = create_connection(baseline.db_path)
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    conn.close()
                app_instance.state.settings = baseline
                app_instance.state.kb_bundle = kb_bundle
                app_instance.state.llm_provider = None
                app_instance.state.copilot_provider = None
                app_instance.state.demo_replay = replay
                workspaces = DemoWorkspaces(
                    baseline, root_path, os.getenv("FINCP_DEMO_INSECURE_COOKIE") != "1",
                )
                app_instance.state.demo_workspaces = workspaces
                cleanup = asyncio.create_task(workspaces.clean_periodically())
                try:
                    yield
                finally:
                    cleanup.cancel()
                    with suppress(asyncio.CancelledError):
                        await cleanup
            return

        kb_bundle, provider, copilot_provider, ai_config = bootstrap_runtime(settings, llm_provider_override)
        app_instance.state.settings = settings
        app_instance.state.kb_bundle = kb_bundle
        app_instance.state.llm_provider = provider
        app_instance.state.copilot_provider = copilot_provider
        app_instance.state.ai_config = ai_config
        app_instance.state.ai_allow_fallback = ai_config.allow_fallback
        yield

    app = FastAPI(
        title="银行金融消保分层智能审查框架 API",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.public_demo = public_demo

    if public_demo:
        @app.middleware("http")
        async def isolate_demo_request(request, call_next):
            return await app.state.demo_workspaces.dispatch(request, call_next)
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.get("/healthz", include_in_schema=False)
    def healthcheck() -> dict:
        return {"status": "ok"}

    # IMPORTANT: API routers MUST be registered before StaticFiles mount
    app.include_router(api_router, prefix="/api")

    # Explicit catch-all for unknown /api/* paths so they return JSON 404 instead of SPA index.html
    @app.api_route(
        "/api/{unmatched_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    )
    async def api_not_found(unmatched_path: str) -> None:
        raise HTTPException(
            status_code=404,
            detail={"code": "API_ROUTE_NOT_FOUND", "message": f"Unknown API endpoint: /api/{unmatched_path}"},
        )

    # StaticFiles MUST come strictly last, resolved via __file__-anchored settings.frontend_dist_dir
    dist_path = settings.frontend_dist_dir
    if dist_path.exists() and (dist_path / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(dist_path), html=True), name="frontend")

    return app


app = create_app()
