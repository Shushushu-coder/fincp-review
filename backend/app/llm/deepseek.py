from __future__ import annotations

import json
import re
import time
from typing import Any
import httpx

from app.llm.base import LLMCompletionResult, LLMProvider, LLMProviderError


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty content returned by model")
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Strip markdown code fences if present
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL)
    if fenced:
        obj = json.loads(fenced.group(1))
        if isinstance(obj, dict):
            return obj
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        obj = json.loads(text[first_brace : last_brace + 1])
        if isinstance(obj, dict):
            return obj
    raise ValueError("Unable to parse JSON object from model output")


class DeepSeekProvider(LLMProvider):
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-flash",
        timeout_seconds: float = 45.0,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds

    @property
    def provider_name(self) -> str:
        return "deepseek"

    @property
    def default_model(self) -> str:
        return self._model

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> LLMCompletionResult:
        if not self._api_key:
            raise LLMProviderError("DEEPSEEK_API_KEY 未配置")

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        t0 = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(2):
            payload = {
                "model": self._model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
            }
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    resp = client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400:
                    raise LLMProviderError(
                        f"DeepSeek HTTP {resp.status_code}: {resp.text[:300]}"
                    )
                body = resp.json()
                choice = body["choices"][0]
                msg = choice["message"]
                raw_content = msg.get("content") or ""
                reasoning_content = msg.get("reasoning_content") or ""
                usage_raw = body.get("usage") or {}
                comp_details = usage_raw.get("completion_tokens_details") or {}
                prompt_details = usage_raw.get("prompt_tokens_details") or {}
                usage = {
                    "input_tokens": int(usage_raw.get("prompt_tokens", 0)),
                    "cached_tokens": int(
                        usage_raw.get("prompt_cache_hit_tokens", prompt_details.get("cached_tokens", 0))
                    ),
                    "reasoning_tokens": int(comp_details.get("reasoning_tokens", 0)),
                    "output_tokens": int(usage_raw.get("completion_tokens", 0)),
                    "total_tokens": int(usage_raw.get("total_tokens", 0)),
                }
                parsed = _extract_json_dict(raw_content)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                return LLMCompletionResult(
                    parsed_json=parsed,
                    raw_content=raw_content,
                    reasoning_content=reasoning_content,
                    requested_model=self._model,
                    response_model=body.get("model"),
                    latency_ms=latency_ms,
                    usage=usage,
                )
            except (ValueError, KeyError, json.JSONDecodeError) as parse_exc:
                last_err = parse_exc
                if attempt == 0:
                    messages.append(
                        {
                            "role": "user",
                            "content": "你上一次输出未能解析为合法 JSON 对象。请严格只输出一个符合 Schema 的合法 JSON 对象，不要包含额外文字。",
                        }
                    )
                    continue
            except httpx.HTTPError as http_exc:
                last_err = http_exc
                break

        raise LLMProviderError(f"LLM 调用或 JSON 解析失败: {last_err}")
