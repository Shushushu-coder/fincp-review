from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.db.trace_store import compute_sha256_text
from app.schemas.domain import MaterialInput

MIN_EFFECTIVE_CHARS = 20


class SubmissionValidationError(ValueError):
    """Raised when submission fails L1 intake validation (maps to HTTP 422)."""


@dataclass(frozen=True)
class CanonicalSubmission:
    raw_text: str
    content_sha256: str
    has_verifiable_contract_text: bool
    contract_text: str | None
    materials_meta: list[dict[str, Any]]


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def ingest_materials(materials: list[MaterialInput]) -> CanonicalSubmission:
    """
    L1: Normalize newlines, enforce >= 20 effective characters guard,
    and determine whether verifiable underlying contract text was actually supplied
    (no fake boolean toggle bypass).
    """
    primary_texts: list[str] = []
    contract_texts: list[str] = []
    meta: list[dict[str, Any]] = []

    for item in materials:
        norm = normalize_newlines(item.content_text or "")
        meta.append(
            {
                "role": item.role,
                "name": item.name,
                "char_length": len(norm),
                "effective_length": len(norm.strip()),
            }
        )
        if item.role == "primary_marketing_text":
            primary_texts.append(norm)
        elif item.role == "product_contract" and len(norm.strip()) >= MIN_EFFECTIVE_CHARS:
            contract_texts.append(norm)

    if not primary_texts:
        raise SubmissionValidationError("送审材料缺少主营销文本（primary_marketing_text）")

    raw_text = "\n\n".join(primary_texts)
    effective_len = len(raw_text.strip())
    if effective_len < MIN_EFFECTIVE_CHARS:
        raise SubmissionValidationError(
            f"送审文本有效字符数为 {effective_len}，不足最低审查门槛（{MIN_EFFECTIVE_CHARS} 字符），请检查上传文件是否为空白。"
        )

    joined_contract = "\n\n".join(contract_texts) if contract_texts else None
    return CanonicalSubmission(
        raw_text=raw_text,
        content_sha256=compute_sha256_text(raw_text),
        has_verifiable_contract_text=bool(joined_contract),
        contract_text=joined_contract,
        materials_meta=meta,
    )
