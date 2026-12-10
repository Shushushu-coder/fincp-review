from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.llm.base import LLMProvider
from app.llm.deepseek import DeepSeekProvider


@dataclass
class RuntimeAIConfig:
    provider: str = "deepseek"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    audit_model: str = "deepseek-chat"
    copilot_model: str = "deepseek-reasoner"
    timeout_seconds: int = 90
    allow_fallback: bool = True


def mask_api_key(api_key: str) -> str:
    key = (api_key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "••••••••"
    prefix = key[:3] if key.startswith("sk-") else key[:2]
    return f"{prefix}••••••••{key[-4:]}"


def settings_file_path(settings: Settings) -> Path:
    return settings.data_dir / "ai_settings.json"


def _default_from_env(settings: Settings) -> RuntimeAIConfig:
    audit_model = settings.deepseek_model or "deepseek-chat"
    copilot_model = settings.copilot_model or (
        "deepseek-chat" if audit_model == "deepseek-reasoner" else "deepseek-reasoner"
    )
    return RuntimeAIConfig(
        provider="deepseek",
        api_key=settings.deepseek_api_key or "",
        base_url=(settings.deepseek_base_url or "https://api.deepseek.com").rstrip("/"),
        audit_model=audit_model,
        copilot_model=copilot_model,
        timeout_seconds=int(settings.llm_timeout_seconds or 90),
        allow_fallback=True,
    )


def load_runtime_ai_config(settings: Settings) -> RuntimeAIConfig:
    base = _default_from_env(settings)
    path = settings_file_path(settings)
    if not path.exists():
        return base
    try:
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return RuntimeAIConfig(
            provider=str(raw.get("provider") or base.provider),
            api_key=str(raw.get("api_key") if raw.get("api_key") is not None else base.api_key).strip(),
            base_url=str(raw.get("base_url") or base.base_url).strip().rstrip("/"),
            audit_model=str(raw.get("audit_model") or base.audit_model).strip(),
            copilot_model=str(raw.get("copilot_model") or base.copilot_model).strip(),
            timeout_seconds=max(15, min(180, int(raw.get("timeout_seconds") or base.timeout_seconds))),
            allow_fallback=bool(raw.get("allow_fallback", base.allow_fallback)),
        )
    except Exception:
        return base


def save_runtime_ai_config(settings: Settings, config: RuntimeAIConfig) -> RuntimeAIConfig:
    path = settings_file_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "provider": config.provider,
        "api_key": config.api_key,
        "base_url": config.base_url.rstrip("/"),
        "audit_model": config.audit_model,
        "copilot_model": config.copilot_model,
        "timeout_seconds": config.timeout_seconds,
        "allow_fallback": config.allow_fallback,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return config


def to_public_dict(config: RuntimeAIConfig) -> dict[str, Any]:
    return {
        "provider": config.provider,
        "has_api_key": bool(config.api_key),
        "api_key_masked": mask_api_key(config.api_key),
        "base_url": config.base_url,
        "audit_model": config.audit_model,
        "copilot_model": config.copilot_model,
        "timeout_seconds": config.timeout_seconds,
        "allow_fallback": config.allow_fallback,
    }


def build_providers(config: RuntimeAIConfig) -> tuple[LLMProvider | None, LLMProvider | None]:
    if not config.api_key:
        return None, None
    audit_provider = DeepSeekProvider(
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.audit_model,
        timeout_seconds=float(config.timeout_seconds),
    )
    copilot_provider = DeepSeekProvider(
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.copilot_model,
        timeout_seconds=float(config.timeout_seconds),
    )
    return audit_provider, copilot_provider


def test_deepseek_connection(
    *,
    api_key: str,
    base_url: str,
    model: str,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    if not api_key.strip():
        return {
            "ok": False,
            "latency_ms": 0,
            "model": model,
            "message": "请先填写 DeepSeek API Key 后再测试连接。",
        }

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model.strip(),
        "messages": [{"role": "user", "content": "回复 OK"}],
        "max_tokens": 16,
    }

    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=float(min(timeout_seconds, 30))) as client:
            resp = client.post(url, headers=headers, json=payload)
        latency_ms = int((time.perf_counter() - t0) * 1000)

        if resp.status_code == 200:
            body = resp.json()
            actual_model = body.get("model") or model
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "model": actual_model,
                "message": f"连接正常（响应耗时 {latency_ms} ms）",
            }
        if resp.status_code == 401:
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "model": model,
                "message": "认证失败（HTTP 401）：请检查 API Key 是否正确或已过期。",
            }
        if resp.status_code == 402:
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "model": model,
                "message": "账户余额不足（HTTP 402）：请检查 DeepSeek 开放平台账单余额。",
            }
        if resp.status_code == 404:
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "model": model,
                "message": f"接口或模型不存在（HTTP 404）：请核对接口地址与模型名称「{model}」。",
            }
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model": model,
            "message": f"服务返回异常（HTTP {resp.status_code}）：{resp.text[:160]}",
        }
    except httpx.TimeoutException:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model": model,
            "message": "连接超时：请检查网络连通性或代理接口地址。",
        }
    except httpx.HTTPError as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "model": model,
            "message": f"无法连接到接口地址：{exc}",
        }
