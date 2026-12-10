from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.db.trace_store import compute_sha256_bytes
from app.schemas.domain import (
    PenaltyCase,
    PresetSample,
    RegulationClause,
    RuleDefinition,
    SceneProfile,
)

BASELINE_SNAPSHOT_ID = "KBS-BASELINE-V1"
BASELINE_VERSION_TAG = "KB-2026.12.v1.0-baseline"


@dataclass(frozen=True)
class KnowledgeBundle:
    snapshot_id: str
    version_tag: str
    content_sha256: str
    scene: SceneProfile
    clauses_by_id: dict[str, RegulationClause]
    penalties_by_id: dict[str, PenaltyCase]
    rules: list[RuleDefinition]
    preset_samples: list[PresetSample]
    canonical_payload: dict[str, Any]

    def get_scoped_effective_clauses(self) -> list[RegulationClause]:
        allowed = set(self.scene.allowed_scopes)
        return [
            c
            for c in self.clauses_by_id.values()
            if c.effective_status == "effective" and bool(set(c.applicable_scopes) & allowed)
        ]

    def is_clause_applicable(self, clause_id: str | None) -> tuple[bool, str]:
        if not clause_id:
            return False, "empty_clause_id"
        clause = self.clauses_by_id.get(clause_id)
        if clause is None:
            return False, "non_existent_clause"
        if clause.effective_status != "effective":
            return False, f"non_effective_status:{clause.effective_status}"
        if not (set(clause.applicable_scopes) & set(self.scene.allowed_scopes)):
            return False, f"inapplicable_scope:{clause.applicable_scopes}"
        return True, "ok"

    def format_legal_basis(self, clause_id: str) -> str:
        c = self.clauses_by_id[clause_id]
        return f"{c.doc_title}（{c.doc_no}）{c.article_label}"

    def match_scoped_penalty_for_clause(self, clause_id: str | None) -> PenaltyCase | None:
        if not clause_id:
            return None
        allowed = set(self.scene.allowed_scopes)
        for p in self.penalties_by_id.values():
            if clause_id in p.related_clause_ids and bool(set(p.business_scopes) & allowed):
                return p
        return None


def load_and_validate_knowledge_bundle(seeds_dir: Path) -> KnowledgeBundle:
    """
    L0: Load Git-versioned seeds (excluding eval_assertions.json so gold labels
    never leak into online review or /api/bootstrap) and enforce cross-file FK integrity.
    """
    reg_raw = json.loads((seeds_dir / "regulations.json").read_text(encoding="utf-8"))
    pen_raw = json.loads((seeds_dir / "penalties.json").read_text(encoding="utf-8"))
    sr_raw = json.loads((seeds_dir / "scenes_and_rules.json").read_text(encoding="utf-8"))
    samples_raw = json.loads((seeds_dir / "preset_samples.json").read_text(encoding="utf-8"))

    clauses = [RegulationClause.model_validate(item) for item in reg_raw]
    penalties = [PenaltyCase.model_validate(item) for item in pen_raw]
    scene = SceneProfile.model_validate(sr_raw["scene"])
    rules = [RuleDefinition.model_validate(item) for item in sr_raw["rules"]]
    samples = [PresetSample.model_validate(item) for item in samples_raw]

    clauses_by_id = {c.clause_id: c for c in clauses}
    penalties_by_id = {p.penalty_id: p for p in penalties}
    if len(clauses_by_id) != len(clauses):
        raise ValueError("Duplicate clause_id detected in regulations.json")

    allowed_scopes = set(scene.allowed_scopes)

    # Cross-file reference integrity verification
    for p in penalties:
        for cid in p.related_clause_ids:
            if cid not in clauses_by_id:
                raise ValueError(f"Penalty {p.penalty_id} references unknown clause_id {cid}")

    for r in rules:
        if r.scene_id != scene.scene_id:
            raise ValueError(f"Rule {r.rule_id} scene_id {r.scene_id} mismatches {scene.scene_id}")
        target_clause = clauses_by_id.get(r.target_clause_id)
        if target_clause is None:
            raise ValueError(f"Rule {r.rule_id} references non-existent clause {r.target_clause_id}")
        if target_clause.effective_status != "effective":
            raise ValueError(f"Rule {r.rule_id} references non-effective clause {r.target_clause_id}")
        if not (set(target_clause.applicable_scopes) & allowed_scopes):
            raise ValueError(f"Rule {r.rule_id} clause {r.target_clause_id} out of scene allowed_scopes")
        if r.related_penalty_id:
            pen = penalties_by_id.get(r.related_penalty_id)
            if pen is None:
                raise ValueError(f"Rule {r.rule_id} references unknown penalty {r.related_penalty_id}")
            if not (set(pen.business_scopes) & allowed_scopes):
                raise ValueError(
                    f"Rule {r.rule_id} links cross-domain penalty {r.related_penalty_id} outside allowed_scopes"
                )

    canonical_payload = {
        "scene": scene.model_dump(),
        "regulations": [c.model_dump() for c in clauses],
        "penalties": [p.model_dump() for p in penalties],
        "rules": [r.model_dump() for r in rules],
    }
    canonical_bytes = json.dumps(canonical_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    content_sha256 = compute_sha256_bytes(canonical_bytes)

    return KnowledgeBundle(
        snapshot_id=BASELINE_SNAPSHOT_ID,
        version_tag=BASELINE_VERSION_TAG,
        content_sha256=content_sha256,
        scene=scene,
        clauses_by_id=clauses_by_id,
        penalties_by_id=penalties_by_id,
        rules=rules,
        preset_samples=samples,
        canonical_payload=canonical_payload,
    )
