"""Apply a reviewed Memento candidate as a typed prompt skill.

Review and application are deliberately separate and content-bound:

- ``pending`` is not permission to apply anything;
- ``validated`` means a reviewer approved an exact candidate snapshot;
- ``apply`` reloads the candidate, revalidates the reviewed digest/scope and
  claims the validated revision with a conditional update;
- the default apply writes a prompt-only skill package. Generated executable
  code is never written, imported or run by that path;
- the explicit ``executable=True`` apply is the narrow exception: it requires
  the reviewed code to pass ``core.reviewed_executable``'s benign policy,
  embeds only that exact code in the registry package, and binds the registry
  rows to the review revision/digest and reviewed tenant/workspace/employee.
  Execution stays on the existing registry -> Docker sandbox path.

Prompt-lesson replacement is opt-in through reviewed candidate material:
``failure_pattern["replacement"]`` is the canonical
``atom-reviewed-skill-replacement-1`` object naming the promoted predecessor
candidate and its exact applied review revision/digest. Applying the successor
validates and fences that predecessor, then removes only its workspace
association in the same transaction that publishes the distinct successor
package. The old candidate, Skill/SkillExecution artifact and applied receipt
are retained.

The package, registry execution, Skill row, workspace assignment and candidate
promotion commit in one caller-owned transaction. Filesystem packages use a
deterministic candidate+review identity; a failed application removes only the
package it created.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from core.auto_dev.models import SkillCandidate
from core.reviewed_executable import (
    EXECUTABLE_ENTRYPOINT,
    assess_benign_code,
    executable_binding,
    executable_skill_markdown,
    registered_executable_code,
)

SKILL_APPLY_SCHEMA = "atom-reviewed-skill-apply-1"
REVIEW_SCHEMA = "atom-reviewed-skill-review-1"
REPLACEMENT_SCHEMA = "atom-reviewed-skill-replacement-1"
REPLACEMENT_AUDIT_SCHEMA = "atom-reviewed-skill-replacement-audit-1"
_REPLACEMENT_KEYS = frozenset({
    "schema", "candidate_id", "review_revision", "review_digest",
})


class ReviewedSkillCommitUnknown(ValueError):
    """A commit was attempted; cleanup may not assume it rolled back."""

    def __init__(self, candidate_id, review_revision):
        super().__init__("reviewed_skill_commit_unknown")
        self.detail = {
            "error": {"code": "REVIEWED_SKILL_COMMIT_OUTCOME_UNKNOWN",
                      "message": "The original application requires reconciliation."},
            "candidate_id": candidate_id,
            "review_revision": review_revision,
            "verification": {"effect": "unknown", "status": "effect_unknown",
                             "stage": "commit", "do_not_repeat": True},
        }


def _safe_name(name: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(name or "")).strip("_").lower()
    return safe[:80] or f"reviewed_skill_{uuid.uuid4().hex[:8]}"


def candidate_material(candidate: Any) -> Dict[str, Any]:
    """Canonical reviewed material (never generated executable code bytes)."""
    failure = candidate.failure_pattern or {}
    if isinstance(failure, str):
        failure = {"failure_summary": failure}
    if not isinstance(failure, dict):
        failure = {}
    return {
        "skill_name": str(candidate.skill_name or ""),
        "skill_description": str(candidate.skill_description or ""),
        "failure_pattern": failure,
        "source_episode_id": str(candidate.source_episode_id or ""),
        "agent_id": str(candidate.agent_id or ""),
        "generated_code_sha256": hashlib.sha256(
            str(candidate.generated_code or "").encode("utf-8")).hexdigest(),
    }


def review_digest(candidate: Any) -> str:
    blob = json.dumps(
        candidate_material(candidate), sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


_APPLICABILITY_ABSENT = object()


def candidate_reviewed_applicability(candidate: Any) -> Any:
    """Return ``failure_pattern.applicability`` or the absent sentinel.

    The existing review digest already binds it. A present malformed value is
    preserved for retrieval to reject; only an actually absent field is legacy.
    """
    failure = candidate.failure_pattern
    if isinstance(failure, dict):
        return failure.get("applicability", _APPLICABILITY_ABSENT)
    return _APPLICABILITY_ABSENT


def canonical_reviewed_applicability(scope: Any) -> Optional[Dict[str, Any]]:
    """Validate and normalize a scope with the retrieval-owned parser.

    ``None`` means the payload is not a usable canonical applicability object.
    Stored/fingerprinted values are order-independent for dimensions and
    lower-cased exactly like retrieval matching.
    """
    from core.skill_retrieval_service import (
        REVIEWED_APPLICABILITY_SCHEMA,
        parse_reviewed_applicability,
    )

    parsed = parse_reviewed_applicability(scope)
    if parsed is None:
        return None
    subject, dimensions = parsed
    canonical: Dict[str, Any] = {"schema": REVIEWED_APPLICABILITY_SCHEMA}
    if subject is not None:
        canonical["subject"] = subject
    if dimensions:
        canonical["dimensions"] = {
            name: sorted(values) for name, values in dimensions.items()
        }
    return canonical


def _binding_digest(
    candidate: Any, *, tenant_id: str, workspace_id: str, agent_id: str,
) -> str:
    payload = {
        "material": candidate_material(candidate),
        "tenant_id": str(tenant_id or ""),
        "workspace_id": str(workspace_id or ""),
        "agent_id": str(agent_id or ""),
    }
    blob = json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def review_binding(
    candidate: Any,
    *,
    tenant_id: str,
    workspace_id: str,
    agent_id: str,
    reviewer_id: str,
    review_revision: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the exact scope+material binding a reviewer approves."""
    existing = candidate.validation_result if isinstance(
        candidate.validation_result, dict) else {}
    previous = existing.get("review") if isinstance(
        existing.get("review"), dict) else {}
    revision = int(
        review_revision if review_revision is not None
        else int(previous.get("review_revision") or 0) + 1)
    return {
        "schema": REVIEW_SCHEMA,
        "digest": _binding_digest(
            candidate, tenant_id=tenant_id, workspace_id=workspace_id,
            agent_id=agent_id),
        "review_revision": revision,
        "reviewed_by": str(reviewer_id or ""),
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "tenant_id": str(tenant_id or ""),
        "workspace_id": str(workspace_id or ""),
        "agent_id": str(agent_id or ""),
    }


def mark_reviewed(
    candidate: Any,
    *,
    reviewer_id: str,
    tenant_id: str,
    workspace_id: str,
) -> Dict[str, Any]:
    """Record the exact reviewed snapshot. Does not apply or promote."""
    if candidate.validation_status in ("applying", "promoted"):
        raise ValueError(
            "candidate_state_conflict: a newer application already owns "
            "this candidate")
    existing = candidate.validation_result if isinstance(
        candidate.validation_result, dict) else {}
    review = review_binding(
        candidate, tenant_id=tenant_id, workspace_id=workspace_id,
        agent_id=str(candidate.agent_id or ""), reviewer_id=reviewer_id)
    candidate.validation_result = {**existing, "review": review}
    candidate.validation_status = "validated"
    candidate.validated_at = datetime.now(timezone.utc)
    return review


def _review_snapshot(candidate: Any) -> Dict[str, Any]:
    result = candidate.validation_result if isinstance(
        candidate.validation_result, dict) else {}
    review = result.get("review") if isinstance(
        result.get("review"), dict) else {}
    return review
def review_revision(candidate: Any) -> int:
    try:
        return int(_review_snapshot(candidate).get("review_revision") or 0)
    except (TypeError, ValueError):
        return 0


def review_eligibility(
    candidate: Any, *, tenant_id: str, workspace_id: str,
) -> Dict[str, Any]:
    """Read-only mirror of the review gate ``apply_reviewed_skill`` enforces.

    ``validation_status == "validated"`` is ALSO what machine validation
    writes (``MementoEngine.validate_candidate``), so the status alone does not
    prove a human reviewed the material. This reports whether a review binding
    exists and whether it still matches the CURRENT tenant/workspace/agent
    scope and material digest.

    It is a presentation signal only: it never authorizes or applies anything.
    ``apply_reviewed_skill`` re-runs the same checks atomically at apply time,
    so a client that ignores this signal is still refused.
    """
    review = _review_snapshot(candidate)
    reviewed = bool(review)
    result: Dict[str, Any] = {
        "apply_eligible": False,
        "reviewed": reviewed,
    }
    if (not reviewed
            or str(getattr(candidate, "validation_status", "") or "")
            != "validated"):
        return result
    agent_id = str(getattr(candidate, "agent_id", "") or "")
    if (str(review.get("tenant_id") or "") != str(tenant_id or "")
            or str(review.get("workspace_id") or "") != str(workspace_id or "")
            or str(review.get("agent_id") or "") != agent_id):
        return result
    expected = _binding_digest(
        candidate, tenant_id=str(tenant_id or ""),
        workspace_id=str(workspace_id or ""), agent_id=agent_id)
    result["apply_eligible"] = str(review.get("digest") or "") == expected
    return result


def review_revision_predicate(db: Session, revision: int):
    """DB predicate for the exact review revision; fail closed if unsupported."""
    from sqlalchemy import func, or_

    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "")
    value = int(revision)
    if dialect == "sqlite":
        extracted = func.json_extract(
            SkillCandidate.validation_result, "$.review.review_revision")
        return or_(extracted.is_(None), extracted == 0) if value == 0 \
            else extracted == value
    if dialect in ("postgresql", "postgres"):
        expression = SkillCandidate.validation_result[
            "review"]["review_revision"].as_integer()
        return or_(expression.is_(None), expression == 0) if value == 0 \
            else expression == value
    raise ValueError(
        f"review_revision_predicate_unsupported: dialect {dialect!r}")


def _default_builder():
    from core.skill_builder_service import SkillBuilderService

    # Root precedence (ATOM_WORKSPACE_SKILLS_ROOT → ATOM_DATA_DIR/workspaces →
    # backend-anchored default) lives in the service so the admin Skill Builder
    # and this reviewed-apply path cannot diverge.
    return SkillBuilderService()


def _yaml_frontmatter(frontmatter: Dict[str, Any]) -> str:
    try:
        import yaml

        return yaml.safe_dump(
            frontmatter, sort_keys=False, default_flow_style=False,
            allow_unicode=True).strip()
    except Exception:  # noqa: BLE001 - deterministic fallback
        return "\n".join(
            f"{key}: {json.dumps(value, ensure_ascii=True)}"
            for key, value in frontmatter.items())


def _skill_markdown(candidate: Any) -> str:
    """Typed prompt skill: metadata + instructions, no scripts by design."""
    description = str(candidate.skill_description or "").strip()
    failure = candidate.failure_pattern or {}
    if not isinstance(failure, dict):
        failure = {}
    instructions = (
        description
        or str(failure.get("failure_summary") or "").strip()
        or "Use the reviewed lesson from the failed episode."
    )
    frontmatter = {
        "name": str(candidate.skill_name or ""),
        "description": description or instructions,
        "version": "1.0.0",
        "author": "Memento-Skills",
        "tags": ["memento", "reviewed"],
    }
    return (
        "---\n"
        f"{_yaml_frontmatter(frontmatter)}\n"
        "---\n\n"
        f"# {candidate.skill_name}\n\n"
        f"{description or instructions}\n\n"
        "## Instructions\n"
        f"{instructions}\n\n"
        "## Provenance\n"
        f"- candidate: {candidate.id}\n"
        f"- source episode: {candidate.source_episode_id}\n"
    )


def _package_dir(builder: Any, tenant_id: str, safe_name: str) -> Path:
    return Path(builder.workspace_root) / str(tenant_id) / "skills" / safe_name


def _same_package(path: Path, markdown: str) -> bool:
    skill_md = path / "SKILL.md"
    if not skill_md.is_file():
        return False
    return hashlib.sha256(skill_md.read_bytes()).hexdigest() == hashlib.sha256(
        markdown.encode("utf-8")).hexdigest()


_REPLACEMENT_RECEIPT_FIELDS = (
    "replaces",
    "replacement",
    "predecessor",
    "predecessor_candidate_id",
    "predecessor_skill_id",
    "predecessor_registry_execution_id",
    "predecessor_package_path",
    "predecessor_review_revision",
    "predecessor_review_digest",
    "replaced_candidate_id",
    "replaced_skill_id",
    "replaced_registry_execution_id",
    "replaced_package_path",
    "replaced_review_revision",
    "replaced_review_digest",
)


def _applied_result(candidate: Any) -> Dict[str, Any]:
    result = candidate.validation_result if isinstance(
        candidate.validation_result, dict) else {}
    applied = result.get("applied") if isinstance(
        result.get("applied"), dict) else {}
    replay = {
        "schema": SKILL_APPLY_SCHEMA,
        "status": "promoted",
        "already_applied": True,
        "skill_id": applied.get("skill_id"),
        "package_path": applied.get("package_path"),
        "registry_execution_id": applied.get("registry_execution_id"),
        "review_revision": applied.get("review_revision"),
        "review_digest": applied.get("review_digest"),
        "generated_code_applied": bool(
            applied.get("generated_code_applied") is True),
        "execution_kind": applied.get("execution_kind"),
        "candidate_code_sha256": applied.get("candidate_code_sha256"),
        "executable_code_sha256": applied.get("executable_code_sha256"),
        "candidate_id": str(candidate.id),
    }
    # Preserve the replacement receipt byte-for-byte across replays. Only
    # replacement applications add these fields; ordinary receipts are unchanged.
    for name in _REPLACEMENT_RECEIPT_FIELDS:
        if name in applied:
            replay[name] = applied[name]
    return replay


def _replacement_linkage(candidate: Any) -> Optional[Dict[str, Any]]:
    """Read the optional canonical predecessor link from reviewed material.

    Only ``failure_pattern["replacement"]`` is a replacement switch. It must be
    exactly the versioned ``atom-reviewed-skill-replacement-1`` object; any
    other keys (including legacy containers or flat spellings) are unrelated
    metadata and are ignored. A present but malformed link fails closed.
    """
    failure = candidate.failure_pattern
    if not isinstance(failure, dict) or "replacement" not in failure:
        return None

    raw = failure["replacement"]
    if not isinstance(raw, dict):
        raise ValueError(
            "replacement_linkage_invalid: replacement must be an object")
    if set(raw) != _REPLACEMENT_KEYS:
        raise ValueError(
            "replacement_linkage_invalid: replacement keys are not canonical")
    if raw["schema"] != REPLACEMENT_SCHEMA:
        raise ValueError(
            "replacement_linkage_invalid: unsupported replacement schema")

    candidate_id = raw["candidate_id"]
    review_revision_value = raw["review_revision"]
    review_digest = raw["review_digest"]
    if (not isinstance(candidate_id, str) or not candidate_id.strip()
            or type(review_revision_value) is not int
            or review_revision_value < 0
            or not isinstance(review_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", review_digest) is None):
        raise ValueError(
            "replacement_linkage_invalid: candidate id, revision and digest "
            "are required")
    return {
        "candidate_id": candidate_id.strip(),
        "review_revision": review_revision_value,
        "review_digest": review_digest,
    }


def _validate_replacement_predecessor(
    db: Session, current: Any, link: Dict[str, Any], *,
    tenant_id: str, workspace_id: str,
) -> Dict[str, Any]:
    """Prove the exact promoted prompt predecessor and its live association."""
    from sqlalchemy import Text, cast
    from core.models import Skill, SkillExecution, workspace_skills

    if link["candidate_id"] == str(current.id):
        raise ValueError(
            "replacement_predecessor_invalid: a lesson cannot replace itself")
    predecessor = (
        db.query(SkillCandidate)
        .filter(
            SkillCandidate.id == link["candidate_id"],
            SkillCandidate.tenant_id == tenant_id,
        )
        .populate_existing()
        .first()
    )
    if predecessor is None:
        raise ValueError("replacement_predecessor_missing: predecessor not found")
    if str(predecessor.agent_id or "") != str(current.agent_id or ""):
        raise ValueError(
            "replacement_predecessor_scope: predecessor belongs to another agent")
    if str(predecessor.validation_status or "") != "promoted":
        raise ValueError(
            "replacement_predecessor_not_promoted: predecessor is not applied")

    document = predecessor.validation_result if isinstance(
        predecessor.validation_result, dict) else {}
    applied = document.get("applied") if isinstance(
        document.get("applied"), dict) else {}
    if not applied:
        raise ValueError(
            "replacement_predecessor_missing: predecessor has no applied receipt")
    if (applied.get("candidate_id") is not None
            and str(applied.get("candidate_id")) != str(predecessor.id)):
        raise ValueError(
            "replacement_predecessor_stale: applied receipt names another candidate")
    try:
        applied_revision = int(applied.get("review_revision"))
    except (TypeError, ValueError):
        applied_revision = -1
    if (applied_revision != link["review_revision"]
            or str(applied.get("review_digest") or "") != link["review_digest"]):
        raise ValueError(
            "replacement_predecessor_stale: applied revision/digest changed")
    if (applied.get("generated_code_applied") is not False
            or str(applied.get("execution_kind") or "") != "prompt"):
        raise ValueError(
            "replacement_predecessor_not_prompt: executable lessons cannot "
            "be replaced by a prompt lesson")

    skill_id = str(applied.get("skill_id") or "")
    registry_id = str(applied.get("registry_execution_id") or "")
    if not skill_id or not registry_id:
        raise ValueError(
            "replacement_predecessor_missing: applied artifact identity is incomplete")
    skill = (
        db.query(Skill)
        .filter(Skill.id == skill_id, Skill.tenant_id == tenant_id)
        .populate_existing()
        .first()
    )
    if skill is None:
        raise ValueError(
            "replacement_predecessor_missing: applied Skill artifact is missing")
    if str(skill.type or "") != "prompt" or skill.code is not None:
        raise ValueError(
            "replacement_predecessor_not_prompt: predecessor artifact is not prompt-only")
    execution = (
        db.query(SkillExecution)
        .filter(SkillExecution.id == registry_id)
        .populate_existing()
        .first()
    )
    if execution is None or str(execution.skill_id or "") != skill_id:
        raise ValueError(
            "replacement_predecessor_missing: applied registry execution is missing")
    if (str(execution.tenant_id or "") != str(tenant_id)
            or str(execution.workspace_id or "") != str(workspace_id)
            or str(execution.agent_id or "") != str(current.agent_id or "")):
        raise ValueError(
            "replacement_predecessor_scope: applied artifact moved out of scope")
    if execution.sandbox_enabled is True:
        raise ValueError(
            "replacement_predecessor_not_prompt: predecessor execution is sandboxed")

    association_count = db.query(workspace_skills).filter(
        workspace_skills.c.workspace_id == str(workspace_id),
        workspace_skills.c.skill_id == skill_id,
    ).count()
    if association_count != 1:
        raise ValueError(
            "replacement_predecessor_withdrawn: predecessor workspace "
            "association is not active")

    raw_validation_result = db.query(
        cast(SkillCandidate.validation_result, Text)
    ).filter(
        SkillCandidate.id == predecessor.id,
        SkillCandidate.tenant_id == tenant_id,
    ).scalar()
    return {
        "candidate_id": str(predecessor.id),
        "agent_id": str(predecessor.agent_id or ""),
        "skill_id": skill_id,
        "registry_execution_id": registry_id,
        "package_path": str(applied.get("package_path") or ""),
        "review_revision": applied_revision,
        "review_digest": str(applied.get("review_digest") or ""),
        "raw_validation_result": raw_validation_result,
    }


def _claim_replacement_predecessor(
    db: Session, state: Dict[str, Any], *, tenant_id: str,
) -> None:
    """Fence the predecessor row before removing its workspace association."""
    from sqlalchemy import Text, cast

    raw = state["raw_validation_result"]
    predicates = [
        SkillCandidate.id == state["candidate_id"],
        SkillCandidate.tenant_id == tenant_id,
        SkillCandidate.agent_id == state["agent_id"],
        SkillCandidate.validation_status == "promoted",
        (SkillCandidate.validation_result.is_(None) if raw is None
         else cast(SkillCandidate.validation_result, Text) == raw),
    ]
    claimed = (
        db.query(SkillCandidate)
        .filter(*predicates)
        .update({"id": state["candidate_id"]}, synchronize_session=False)
    )
    if claimed != 1:
        raise ValueError(
            "replacement_predecessor_changed: predecessor changed before revoke")


def _validated_applying_user(db, actor_id, *, tenant_id, workspace_id):
    """Read-only proof of current applying authority; returns the fresh actor."""
    from core.models import User, UserRole
    from core.security.rbac import role_level

    actor = db.query(User).filter(User.id == actor_id).populate_existing().first()
    if (actor is None or actor.is_active is not True
            or actor.status != "active"
            or role_level(actor.role) < role_level(UserRole.TEAM_LEAD)
            or str(actor.tenant_id or "") != str(tenant_id)
            or (role_level(actor.role) < role_level(UserRole.ADMIN)
                and str(actor.workspace_id or "") != str(workspace_id))):
        raise ValueError("applying_authority_changed: current reviewer is not authorized")
    return actor


def _claim_applying_user(db, actor_id, *, tenant_id, workspace_id):
    """Fence current applying authority through the promotion transaction."""
    from core.models import User

    actor = _validated_applying_user(
        db, actor_id, tenant_id=tenant_id, workspace_id=workspace_id)
    frozen = {name: getattr(actor, name) for name in (
        "id", "role", "status", "is_active", "tenant_id", "workspace_id")}
    claimed = db.query(User).filter(*(
        getattr(User, name) == value for name, value in frozen.items()
    )).update({"id": frozen["id"]}, synchronize_session=False)
    if claimed != 1:
        db.rollback()
        raise ValueError("applying_authority_changed: reviewer changed before claim")


def skill_review_material_snapshot(candidate, db=None):
    """Detach the route's observed candidate from later ORM refreshes."""
    import copy
    if candidate is None:
        return None
    snapshot = {name: copy.deepcopy(getattr(candidate, name)) for name in (
        "id", "tenant_id", "agent_id", "source_episode_id", "skill_name",
        "skill_description", "generated_code", "validation_status",
        "validated_at", "promoted_at", "failure_pattern", "validation_result")}
    if db is not None:
        from sqlalchemy import Text, cast
        raw = db.query(cast(SkillCandidate.failure_pattern, Text),
                       cast(SkillCandidate.validation_result, Text)).filter(
                           SkillCandidate.id == snapshot["id"],
                           SkillCandidate.tenant_id == snapshot["tenant_id"]).first()
        if raw is None:
            raise ValueError("stale_review: candidate disappeared during snapshot")
        for name, value in zip(("failure_pattern", "validation_result"), raw):
            if (json.loads(value) if value is not None else None) != snapshot[name]:
                raise ValueError("stale_review: material changed during snapshot")
            snapshot["_raw_" + name] = value
    return snapshot


def claim_skill_review_snapshot(db, candidate, *, actor_id, tenant_id,
                                workspace_id, expected_material=None):
    """Fence reviewer, employee scope and the exact current review material.

    JSON text is read physically so SQL NULL, JSON null and empty objects do
    not become aliases in the conditional update. This is a transaction claim,
    not a receipt or a decision by itself.
    """
    from sqlalchemy import Text, cast
    from core.models import AgentRegistry

    _claim_applying_user(db, str(actor_id), tenant_id=tenant_id,
                         workspace_id=workspace_id)
    expected = (expected_material if expected_material is not None
                else skill_review_material_snapshot(candidate, db))
    agent_id = expected["agent_id"]
    target = db.query(AgentRegistry).filter(
        AgentRegistry.id == agent_id,
        AgentRegistry.tenant_id == tenant_id,
        AgentRegistry.workspace_id == workspace_id,
    ).update({"id": agent_id}, synchronize_session=False)
    if target != 1:
        db.rollback()
        raise ValueError("workspace_mismatch: reviewed employee changed before claim")
    fields = ("id", "tenant_id", "agent_id", "source_episode_id", "skill_name",
              "skill_description", "generated_code", "validation_status",
              "validated_at", "promoted_at")
    predicates = [getattr(SkillCandidate, name) == expected[name]
                  for name in fields]
    raw = db.query(cast(SkillCandidate.failure_pattern, Text),
                   cast(SkillCandidate.validation_result, Text)).filter(
                       SkillCandidate.id == expected["id"],
                       SkillCandidate.tenant_id == tenant_id).first()
    if raw is None:
        db.rollback()
        raise ValueError("stale_review: candidate disappeared before claim")
    for name, value in zip(("failure_pattern", "validation_result"), raw):
        decoded = json.loads(value) if value is not None else None
        if (decoded != expected[name]
                or ("_raw_" + name in expected
                    and value != expected["_raw_" + name])):
            db.rollback()
            raise ValueError("stale_review: candidate material changed before claim")
        column = getattr(SkillCandidate, name)
        predicates.append(column.is_(None) if value is None
                          else cast(column, Text) == value)
    return predicates


def _claim_review_application_receipt(db, candidate, *, tenant_id, workspace_id):
    """Claim the original sealed review before application or applied replay."""
    import copy
    from types import SimpleNamespace
    from sqlalchemy import inspect, Text, cast
    from core.models import AuditLog

    document = candidate.validation_result if isinstance(candidate.validation_result, dict) else {}
    review = _review_snapshot(candidate)
    marked = "review_decision_operation" in document or "decision_operation_id" in review
    try:
        if not marked:
            # Explicit trusted legacy/direct reviews have no operation marker.
            # An existing new receipt must not disappear into that legacy lane.
            prior = db.query(AuditLog.id).filter(
                AuditLog.resource == "skill_candidate:" + str(candidate.id),
                AuditLog.action == "skill_candidate_approve").first()
            if prior is not None:
                raise ValueError("reviewed_receipt_unverified: operation locator missing")
            return
        operation = document.get("review_decision_operation")
        if (type(operation) is not str or not operation
                or review.get("decision_operation_id") != operation):
            raise ValueError("reviewed_receipt_unverified: operation locator mismatch")
        audit = db.query(AuditLog).filter(AuditLog.id == operation).populate_existing().first()
        state, metadata = _skill_review_audit_metadata(audit, operation)
        if state != "verified":
            raise ValueError("reviewed_receipt_unverified: original review audit unavailable")
        if (metadata["decision"] != "approve"
                or metadata["candidate_id"] != str(candidate.id)
                or metadata["tenant_id"] != str(tenant_id)
                or metadata["workspace_id"] != str(workspace_id)
                or metadata["agent_id"] != str(candidate.agent_id)
                or metadata["actor_id"] != review.get("reviewed_by")
                or metadata["review_revision"] != review_revision(candidate)
                or metadata["review_digest"] != review.get("digest")
                or metadata["material_digest"] != _binding_digest(candidate,
                    tenant_id=tenant_id, workspace_id=workspace_id,
                    agent_id=str(candidate.agent_id))):
            raise ValueError("reviewed_receipt_unverified: original review binding refuted")
        # Promotion adds only its applied receipt and promoted timestamp. Rebuild
        # the signed review state for an already-applied reconciliation.
        original = skill_review_material_snapshot(candidate)
        if candidate.validation_status == "promoted":
            original["validation_status"] = "validated"
            original["promoted_at"] = None
            original["validation_result"] = copy.deepcopy(document)
            original["validation_result"].pop("applied", None)
        if _skill_review_state_digest(SimpleNamespace(**original)) != metadata["result_digest"]:
            raise ValueError("reviewed_receipt_unverified: signed review result changed")
        frozen = {c.key: getattr(audit, c.key) for c in inspect(AuditLog).column_attrs
                  if c.key != "timestamp"}
        # SQLite CURRENT_TIMESTAMP omits fractional seconds. ORM DateTime
        # binding adds them, so freeze the physical timestamp representation.
        raw_time = db.query(cast(AuditLog.timestamp, Text)).filter(
            AuditLog.id == operation).scalar()
        predicates = [getattr(AuditLog, name) == value
                      for name, value in frozen.items()]
        predicates.append(AuditLog.timestamp.is_(None) if raw_time is None
                          else cast(AuditLog.timestamp, Text) == raw_time)
        claimed = db.query(AuditLog).filter(*predicates).update(
            {"id": operation}, synchronize_session=False)
        if claimed != 1:
            raise ValueError("reviewed_receipt_unverified: review audit changed before claim")
    except ValueError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise ValueError("reviewed_receipt_unverified: review audit unavailable") from None


async def apply_reviewed_skill(
    db: Session,
    candidate: Any,
    *,
    tenant_id: str,
    workspace_id: str,
    builder: Optional[Any] = None,
    registry: Optional[Any] = None,
    reviewer_id: Optional[str] = None,
    executable: bool = False,
) -> Dict[str, Any]:
    """Apply one validated candidate atomically. Raises ValueError otherwise.

    ``executable=False`` keeps the reviewed *prompt* behaviour (generated code
    is never applied).  ``executable=True`` additionally requires the reviewed
    code to pass the benign deterministic policy, embeds the exact reviewed
    code in the registry package and binds every row to the review revision,
    candidate digest and reviewed tenant/workspace/employee.  Execution still
    goes through the ordinary registry -> Docker sandbox path.

    A prompt candidate may opt into replacing one exact applied predecessor via
    the canonical ``failure_pattern["replacement"]`` object. The predecessor's
    workspace association is revoked by a conditional rowcount in this same
    transaction; its candidate, Skill/SkillExecution artifact and applied
    receipt remain intact.
    """
    if candidate is None:
        raise ValueError("candidate_not_found")
    candidate_id = str(candidate.id)

    # End any stale read snapshot before re-reading the authoritative row.
    try:
        db.rollback()
    except Exception:  # noqa: BLE001 - a fresh reload is still attempted
        pass
    current = (
        db.query(type(candidate))
        .filter(type(candidate).id == candidate_id,
                type(candidate).tenant_id == tenant_id)
        .populate_existing()
        .first()
    )
    if current is None:
        raise ValueError("candidate_not_found")

    review = _review_snapshot(current)
    if not review:
        raise ValueError(
            "candidate_not_reviewed: fresh review is required before apply")
    if (str(review.get("tenant_id") or "") != str(tenant_id)
            or str(review.get("workspace_id") or "") != str(workspace_id)
            or str(review.get("agent_id") or "") != str(
                current.agent_id or "")):
        raise ValueError(
            "stale_review: reviewed scope or target changed")
    expected_digest = _binding_digest(
        current, tenant_id=tenant_id, workspace_id=workspace_id,
        agent_id=str(current.agent_id or ""))
    if str(review.get("digest") or "") != expected_digest:
        raise ValueError(
            "stale_review: reviewed material changed")
    # HTTP supplies the applying principal. Legacy direct callers resolve the
    # saved human reviewer against current durable authority, never a bypass.
    actor_id = str(reviewer_id if reviewer_id is not None
                   else review.get("reviewed_by") or "")
    # Prepare the exact package and registry record read-only before taking
    # any row/write claim. Registry preparation can invoke an external
    # accounting write; doing it here keeps that write outside the apply's
    # database write lock.
    prepared_import: Optional[Dict[str, Any]] = None
    prepared_markdown: Optional[str] = None
    prepared_revision: Optional[int] = None
    prepared_digest: Optional[str] = None
    prepared_predecessor: Optional[Dict[str, Any]] = None
    executable_code: Optional[str] = None
    executable_binding_payload: Optional[Dict[str, Any]] = None

    if current.validation_status == "validated":
        from core.skill_registry_service import SkillRegistryService

        builder = builder or _default_builder()
        registry = registry or SkillRegistryService(db)

        prepared_revision = review_revision(current)
        prepared_digest = expected_digest

        # The optional replacement link is part of the reviewed
        # failure_pattern digest. Prove the exact predecessor before any
        # package/registry/Skill publication; the association delete below
        # remains the concurrency fence.
        replacement_link = _replacement_linkage(current)
        if replacement_link is not None:
            if executable:
                raise ValueError(
                    "replacement_not_prompt: executable lessons keep their "
                    "existing apply path")
            prepared_predecessor = _validate_replacement_predecessor(
                db, current, replacement_link, tenant_id=tenant_id,
                workspace_id=workspace_id)

        if executable:
            assessment = assess_benign_code(current.generated_code)
            if not assessment["eligible"]:
                raise ValueError(
                    "executable_policy_rejected: "
                    + "; ".join(assessment["reasons"][:5]))
            executable_code = registered_executable_code(current.generated_code)
            executable_binding_payload = executable_binding(
                current, review=review, tenant_id=str(tenant_id),
                workspace_id=str(workspace_id),
                agent_id=str(current.agent_id or ""),
                registered_code=executable_code)

        if executable and executable_code is not None:
            prepared_markdown = executable_skill_markdown(
                current, review=review, registered_code=executable_code)
        else:
            prepared_markdown = _skill_markdown(current)

        # Prove current reviewer authority read-only before preparation can
        # invoke model/external work. The atomic claim after preparation still
        # re-reads and fences the actor along with every other write check.
        _validated_applying_user(
            db, actor_id, tenant_id=tenant_id, workspace_id=workspace_id)
        # Do not hold even a read snapshot while preparation may make its
        # independent accounting write. If the transaction cannot be ended,
        # refuse rather than begin external preparation inside it.
        db.rollback()
        prepared_import = await registry.prepare_import_skill(
            "raw_content", prepared_markdown,
            metadata={
                "author": "Memento-Skills",
                "tags": (["memento", "reviewed", "executable"]
                         if executable else ["memento", "reviewed"]),
            })
    elif current.validation_status != "promoted":
        raise ValueError(
            f"candidate_not_reviewed: status is {current.validation_status!r}")

    # End the preparation read snapshot and reload the authoritative row
    # before the short claim. A competing apply, new review revision or
    # changed predecessor since preparation is refused by the checks below.
    try:
        db.rollback()
    except Exception:  # noqa: BLE001 - a fresh reload is still attempted
        pass
    current = (
        db.query(type(candidate))
        .filter(type(candidate).id == candidate_id,
                type(candidate).tenant_id == tenant_id)
        .populate_existing()
        .first()
    )
    if current is None:
        raise ValueError("candidate_not_found")

    review = _review_snapshot(current)
    if not review:
        raise ValueError(
            "candidate_not_reviewed: fresh review is required before apply")
    if (str(review.get("tenant_id") or "") != str(tenant_id)
            or str(review.get("workspace_id") or "") != str(workspace_id)
            or str(review.get("agent_id") or "") != str(
                current.agent_id or "")):
        raise ValueError(
            "stale_review: reviewed scope or target changed")
    expected_digest = _binding_digest(
        current, tenant_id=tenant_id, workspace_id=workspace_id,
        agent_id=str(current.agent_id or ""))
    if str(review.get("digest") or "") != expected_digest:
        raise ValueError(
            "stale_review: reviewed material changed")

    # A legacy caller did not name a reviewer. The reviewer captured from the
    # pre-preparation snapshot must still be the one named by the authoritative
    # review now being claimed.
    if (prepared_revision is not None and reviewer_id is None
            and str(review.get("reviewed_by") or "") != actor_id):
        db.rollback()
        raise ValueError(
            "stale_review: reviewed_by changed during preparation")

    application_material = skill_review_material_snapshot(current, db)
    application_claim = claim_skill_review_snapshot(
        db, current, actor_id=actor_id, tenant_id=tenant_id,
        workspace_id=workspace_id, expected_material=application_material)
    _claim_review_application_receipt(
        db, current, tenant_id=tenant_id, workspace_id=workspace_id)
    if current.validation_status == "promoted":
        replay_claimed = db.query(type(current)).filter(*application_claim).update(
            {"id": candidate_id}, synchronize_session=False)
        if replay_claimed != 1:
            db.rollback()
            raise ValueError("candidate_state_conflict: applied state changed before replay")
        applied_result = _applied_result(current)
        # A promotion that completed while preparation was awaiting may bind a
        # different review revision. Replay is safe only for the exact snapshot
        # this call prepared; an ordinary entry-time replay has no preparation.
        if (prepared_revision is not None
                and (applied_result.get("review_revision") != prepared_revision
                     or applied_result.get("review_digest")
                     != prepared_digest)):
            db.rollback()
            raise ValueError(
                "candidate_state_conflict: the applied review revision or "
                "digest changed during preparation")
        if (executable
                and applied_result.get("execution_kind")
                != "reviewed_executable"):
            raise ValueError(
                "candidate_state_conflict: candidate was already applied as a "
                "prompt skill; apply a fresh reviewed revision for execution")
        return applied_result
    if current.validation_status != "validated":
        raise ValueError(
            f"candidate_not_reviewed: status is {current.validation_status!r}")

    # The preparation must still describe this exact reviewed snapshot.
    if prepared_import is None or prepared_markdown is None:
        db.rollback()
        raise ValueError(
            "candidate_state_conflict: reviewed state changed during preparation")
    reviewed_revision = review_revision(current)
    if (reviewed_revision != prepared_revision
            or expected_digest != prepared_digest):
        db.rollback()
        raise ValueError(
            "stale_review: reviewed revision or digest changed during preparation")

    # Recheck the CURRENT employee, not the route's earlier read: a move after
    # authorization must not redirect the application into another workspace.
    from sqlalchemy import and_, exists
    from core.models import AgentRegistry
    agent = (
        db.query(AgentRegistry)
        .filter(AgentRegistry.id == current.agent_id)
        .populate_existing()
        .first()
    )
    if (agent is None or str(agent.tenant_id) != str(tenant_id)
            or str(agent.workspace_id) != str(workspace_id)):
        raise ValueError(
            "workspace_mismatch: target employee moved or is no longer in "
            "the reviewed workspace")

    # Re-prove the predecessor against the state now fenced by the claim.
    replacement_link = _replacement_linkage(current)
    predecessor_state: Optional[Dict[str, Any]] = None
    if replacement_link is not None:
        if executable:
            raise ValueError(
                "replacement_not_prompt: executable lessons keep their "
                "existing apply path")
        try:
            predecessor_state = _validate_replacement_predecessor(
                db, current, replacement_link, tenant_id=tenant_id,
                workspace_id=workspace_id)
        except ValueError:
            db.rollback()
            raise
        if predecessor_state != prepared_predecessor:
            db.rollback()
            raise ValueError(
                "replacement_predecessor_changed: predecessor changed during "
                "preparation")
    elif prepared_predecessor is not None:
        db.rollback()
        raise ValueError(
            "stale_review: replacement linkage changed during preparation")

    claimed = (
        db.query(type(current))
        .filter(
            *application_claim,
            type(current).validation_status == "validated",
            type(current).validated_at == current.validated_at,
            review_revision_predicate(db, reviewed_revision),
            exists().where(and_(
                AgentRegistry.id == type(current).agent_id,
                AgentRegistry.tenant_id == str(tenant_id),
                AgentRegistry.workspace_id == str(workspace_id),
            )),
        )
        .update({"validation_status": "applying"},
                synchronize_session=False)
    )
    if claimed != 1:
        db.rollback()
        fresh = (
            db.query(type(candidate))
            .filter(type(candidate).id == candidate_id,
                    type(candidate).tenant_id == tenant_id)
            .populate_existing()
            .first()
        )
        if fresh is not None and fresh.validation_status == "promoted":
            applied = _applied_result(fresh)
            if (applied.get("review_revision") == reviewed_revision
                    and applied.get("review_digest") == expected_digest):
                return applied
        raise ValueError(
            "candidate_state_conflict: the reviewed revision changed before "
            "the claim; reload and review again")
    db.flush()

    claimed_revision = reviewed_revision
    safe_name = f"{_safe_name(current.skill_name)}_r{claimed_revision}"
    if predecessor_state is not None:
        # The successor must never reuse the predecessor's package path (or
        # silently overwrite it). Candidate identity makes the package distinct
        # even when the lesson name and review revision are unchanged.
        safe_name = (
            f"{safe_name}_{_safe_name(candidate_id)[:12]}")
    markdown = prepared_markdown
    final_dir = _package_dir(builder, tenant_id, safe_name)
    if (predecessor_state is not None
            and str(final_dir) == predecessor_state["package_path"]):
        raise ValueError(
            "replacement_package_conflict: successor package identity must "
            "differ from the predecessor")
    created = False
    commit_started = False
    package_path = final_dir
    try:
        if final_dir.exists():
            if not _same_package(final_dir, markdown):
                raise ValueError(
                    "package_conflict: existing package content differs")
        else:
            final_dir.mkdir(parents=True, exist_ok=True)
            (final_dir / "SKILL.md").write_text(markdown, encoding="utf-8")
            created = True
            if not _same_package(package_path, markdown):
                raise ValueError(
                    "skill_package_failed: generated package content differs")

        imported = registry.persist_prepared_import(
            prepared_import, commit=False)
        registry_status = str(imported.get("status") or "")
        registry_id = str(imported.get("skill_id") or "")
        if registry_status != "Active" and registry_id:
            registry.promote_skill(registry_id, commit=False)

        from core.models import (
            Skill, SkillExecution, workspace_skills,
        )

        skill_id = str(uuid.uuid4())
        instructions = str(
            (current.failure_pattern or {}).get("failure_summary")
            or current.skill_description or "")[:2000]
        skill_config: Dict[str, Any] = {"instructions": instructions}
        reviewed_applicability = candidate_reviewed_applicability(current)
        if (not executable
                and reviewed_applicability is not _APPLICABILITY_ABSENT):
            skill_config["reviewed_applicability"] = reviewed_applicability
        if executable and executable_binding_payload is not None:
            skill_config.update({
                "entrypoint": EXECUTABLE_ENTRYPOINT,
                "runtime": "python",
                "sandbox": "docker",
                "reviewed_executable": executable_binding_payload,
            })
        db.add(Skill(
            id=skill_id,
            tenant_id=tenant_id,
            author_tenant_id=tenant_id,
            name=safe_name,
            description=str(current.skill_description or "")[:2000],
            long_description=markdown,
            version="1.0.0",
            type="script" if executable else "prompt",
            input_schema={},
            output_schema=None,
            config=skill_config,
            code=executable_code if executable else None,
            is_public=False,
            is_approved=True,
            is_featured=False,
            category="auto_dev",
            tags=(["memento", "reviewed", "executable"]
                  if executable else ["memento", "reviewed"]),
        ))
        db.execute(workspace_skills.insert().values(
            workspace_id=workspace_id, skill_id=skill_id))
        if predecessor_state is not None:
            if skill_id == predecessor_state["skill_id"]:
                raise ValueError(
                    "replacement_package_conflict: successor artifact identity "
                    "must differ from the predecessor")
            # Fence the predecessor's exact promoted/applied state, then remove
            # only its workspace association. A competing successor (or an
            # already-withdrawn predecessor) loses this conditional rowcount
            # and rolls back the whole publication.
            _claim_replacement_predecessor(
                db, predecessor_state, tenant_id=tenant_id)
            revoked = db.execute(
                workspace_skills.delete().where(
                    workspace_skills.c.workspace_id == str(workspace_id),
                    workspace_skills.c.skill_id == predecessor_state["skill_id"],
                )
            )
            if revoked.rowcount != 1:
                raise ValueError(
                    "replacement_predecessor_withdrawn: predecessor workspace "
                    "association changed before revoke")
        execution = (
            db.query(SkillExecution)
            .filter(SkillExecution.id == registry_id)
            .first()
        )
        if execution is None:
            raise ValueError("skill_registry_row_missing")
        if executable and executable_binding_payload is not None:
            execution.input_params = {
                **(execution.input_params or {}),
                "reviewed_executable": executable_binding_payload,
            }
            execution.sandbox_enabled = True
        execution.skill_id = skill_id
        if current.agent_id:
            execution.agent_id = str(current.agent_id)
        execution.tenant_id = tenant_id
        execution.workspace_id = workspace_id

        applied = {
            "schema": SKILL_APPLY_SCHEMA,
            "candidate_id": candidate_id,
            "skill_id": skill_id,
            "registry_execution_id": registry_id,
            "package_path": str(package_path),
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "generated_code_applied": bool(executable),
            "execution_kind": (
                "reviewed_executable" if executable else "prompt"),
            "review_revision": claimed_revision,
            "review_digest": review.get("digest"),
        }
        if predecessor_state is not None:
            # ``replaces`` mirrors the reviewed linkage exactly; the other
            # fields additionally retain the predecessor artifact identities.
            replaces = {
                "candidate_id": predecessor_state["candidate_id"],
                "review_revision": predecessor_state["review_revision"],
                "review_digest": predecessor_state["review_digest"],
            }
            predecessor = {
                **replaces,
                "skill_id": predecessor_state["skill_id"],
                "registry_execution_id":
                    predecessor_state["registry_execution_id"],
                "package_path": predecessor_state["package_path"],
            }
            applied.update({
                "replaces": replaces,
                "replacement": dict(replaces),
                "predecessor": predecessor,
                "predecessor_candidate_id": predecessor["candidate_id"],
                "predecessor_skill_id": predecessor["skill_id"],
                "predecessor_registry_execution_id":
                    predecessor["registry_execution_id"],
                "predecessor_package_path": predecessor["package_path"],
                "predecessor_review_revision": predecessor["review_revision"],
                "predecessor_review_digest": predecessor["review_digest"],
                "replaced_candidate_id": predecessor["candidate_id"],
                "replaced_skill_id": predecessor["skill_id"],
                "replaced_registry_execution_id":
                    predecessor["registry_execution_id"],
                "replaced_package_path": predecessor["package_path"],
                "replaced_review_revision": predecessor["review_revision"],
                "replaced_review_digest": predecessor["review_digest"],
            })
        if executable and executable_binding_payload is not None:
            applied.update({
                "candidate_code_sha256":
                    executable_binding_payload["candidate_code_sha256"],
                "executable_code_sha256":
                    executable_binding_payload["executable_code_sha256"],
                "executable_binding": executable_binding_payload,
                "sandbox_backend": "docker",
            })
        authoritative = (
            db.query(type(candidate))
            .filter(type(candidate).id == candidate_id)
            .populate_existing()
            .one()
        )
        merged = {
            **(authoritative.validation_result or {}),
            "applied": applied,
        }
        promoted = (
            db.query(type(candidate))
            .filter(
                type(candidate).id == candidate_id,
                type(candidate).tenant_id == tenant_id,
                type(candidate).validation_status == "applying",
                review_revision_predicate(db, reviewed_revision),
            )
            .update(
                {
                    "validation_status": "promoted",
                    "promoted_at": datetime.now(timezone.utc),
                    "validation_result": merged,
                },
                synchronize_session=False,
            )
        )
        if promoted != 1:
            raise ValueError(
                "candidate_state_conflict: the claimed review revision "
                "changed before promotion")
        commit_started = True
        db.commit()
        return {
            **applied,
            "status": "promoted",
            "already_applied": False,
            "candidate_id": candidate_id,
        }
    except Exception:
        # The connection may have committed before its confirmation failed.
        # Preserve the deterministic original package for reconciliation; a
        # rollback call after that point cannot prove the commit was absent.
        try:
            db.rollback()
        except Exception:
            if commit_started:
                raise ReviewedSkillCommitUnknown(
                    candidate_id, claimed_revision) from None
            raise
        if commit_started:
            raise ReviewedSkillCommitUnknown(
                candidate_id, claimed_revision) from None
        if created:
            shutil.rmtree(final_dir, ignore_errors=True)
        raise


class ReviewedSkillDecisionError(ValueError):
    """Safe typed refusal/uncertainty for the existing decision surface."""

    def __init__(self, http_status, code, *, effect="none", operation_id=None,
                 candidate_id=None):
        super().__init__(code)
        self.http_status = http_status
        self.detail = {
            "error": {"code": code, "message": "Refresh and reconcile the original reviewed-skill decision."},
            "operation_id": operation_id, "candidate_id": candidate_id,
            "verification": {
                "effect": effect,
                "status": ("refused" if effect == "none" else
                           "effect_unknown" if effect == "unknown" else "committed_unverified"),
                "do_not_repeat": effect != "none",
            },
        }


def _skill_review_fingerprint(*parts):
    # Reuse the established keyed review receipt primitive, not a new key/store.
    from core.evolution_review_write_service import _fingerprint
    return _fingerprint("reviewed-skill-decision", *parts)


def skill_review_view_version(candidate, *, tenant_id, workspace_id):
    """Opaque version of the complete scoped proposal read by a reviewer."""
    return _skill_review_fingerprint("review-view", str(tenant_id),
        str(workspace_id or ""), str(candidate.id), _skill_review_state_digest(candidate))


def _skill_review_state_digest(candidate):
    def stamp(value):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return _skill_review_fingerprint(json.dumps({
        "material": candidate_material(candidate),
        "tenant_id": candidate.tenant_id,
        "status": candidate.validation_status,
        "validation_result": candidate.validation_result,
        "validated_at": stamp(candidate.validated_at),
        "promoted_at": stamp(candidate.promoted_at),
    }, sort_keys=True, separators=(",", ":")))


def _skill_review_receipt_seal(metadata):
    return _skill_review_fingerprint(json.dumps(
        {k: v for k, v in metadata.items() if k != "seal"},
        sort_keys=True, separators=(",", ":")))


def _skill_review_audit_metadata(audit, operation_id, intent=None):
    """One strict verifier shared by decision readback and apply witnesses."""
    import hmac
    if audit is None:
        return "unavailable", None
    try:
        metadata = json.loads(audit.metadata_json or "null")
        if not isinstance(metadata, dict):
            return "refuted", None
        strings = ("schema", "operation_id", "decision", "actor_id", "actor_role",
                   "tenant_id", "workspace_id", "agent_id", "candidate_id",
                   "request_digest", "material_digest", "result_digest", "result_status", "review_digest", "seal")
        if any(type(metadata.get(k)) is not str for k in strings):
            return "refuted", None
        if type(metadata.get("review_revision")) is not int:
            return "refuted", None
        if metadata["schema"] != "atom-reviewed-skill-decision-1":
            return "refuted", None
        if "request_version" in metadata and type(metadata["request_version"]) is not str:
            return "refuted", None
        if not hmac.compare_digest(metadata["seal"], _skill_review_receipt_seal(metadata)):
            return "refuted", None
        # Older sealed receipts attest the legacy current-snapshot request.
        # Normalize only AFTER checking their original, unmodified signature.
        metadata = {**metadata, "request_version": metadata.get("request_version", "")}
        if any(metadata.get(k) != v for k, v in (intent or {}).items()):
            return "conflict", None
        if (metadata["operation_id"] != operation_id or audit.id != operation_id or audit.user_id != metadata["actor_id"]
                or audit.tenant_id != metadata["tenant_id"]
                or audit.workspace_id != metadata["workspace_id"]
                or audit.resource != "skill_candidate:" + metadata["candidate_id"]
                or audit.action != "skill_candidate_" + metadata["decision"]
                or audit.event_type != "update" or audit.security_level != "high"
                or audit.success is not True or audit.threat_level != "none"
                or audit.error_message is not None):
            return "refuted", None
        return "verified", metadata
    except Exception:
        return "unavailable", None


def _inspect_skill_review_receipt(db, operation_id, intent):
    """Independently read the exact audit and target; no repair on failure."""
    import hmac
    from sqlalchemy.orm import sessionmaker
    from core.models import AuditLog, AgentRegistry
    try:
        with sessionmaker(bind=db.get_bind(), expire_on_commit=False)() as fresh:
            audit = fresh.get(AuditLog, operation_id)
            if audit is None:
                return "unavailable", None
            audit_state, metadata = _skill_review_audit_metadata(audit, operation_id, intent)
            if audit_state != "verified":
                return audit_state, None
            candidate = fresh.get(SkillCandidate, metadata["candidate_id"])
            agent = fresh.get(AgentRegistry, metadata["agent_id"])
            if (candidate is None or agent is None
                    or candidate.tenant_id != metadata["tenant_id"]
                    or candidate.agent_id != metadata["agent_id"]
                    or agent.tenant_id != metadata["tenant_id"]
                    or agent.workspace_id != metadata["workspace_id"]
                    or _skill_review_state_digest(candidate) != metadata["result_digest"]):
                return "refuted", None
            return "verified", {
                "id": metadata["candidate_id"], "status": metadata["result_status"],
                "review_revision": metadata["review_revision"],
                "review_digest": metadata["review_digest"],
                "reviewed_version": metadata["request_version"],
                "operation_id": operation_id, "audit_id": audit.id,
                "verification": {"effect": "committed", "status": "verified"},
            }
    except Exception:
        return "unavailable", None


def _skill_review_rollback_confirmed(db, operation_id, before):
    """Confirmed rollback needs absent receipt AND unchanged durable target."""
    from sqlalchemy.orm import sessionmaker
    from core.models import AuditLog
    try:
        with sessionmaker(bind=db.get_bind(), expire_on_commit=False)() as fresh:
            if fresh.get(AuditLog, operation_id) is not None:
                return False
            row = fresh.get(SkillCandidate, before.id)
            return (row is not None
                    and _skill_review_state_digest(row) == _skill_review_state_digest(before))
    except Exception:
        return False


def _review_skill_candidate_decision(db, candidate, *, actor_id, tenant_id,
                                   workspace_id, observed_material, decision,
                                   operation_id=None, expected_review_version=None,
                                   applicability=None):
    """Existing skill review, with one atomic AuditLog receipt and exact replay."""
    from types import SimpleNamespace
    from sqlalchemy.exc import IntegrityError
    from core.models import AuditLog, User

    if decision not in ("approve", "reject", "revise_applicability"):
        raise ValueError("candidate_state_conflict: unsupported review decision")
    candidate_id = observed_material["id"]
    if decision == "revise_applicability" and operation_id is None:
        raise ReviewedSkillDecisionError(422, "INVALID_REVIEW_OPERATION",
            candidate_id=candidate_id)
    if decision == "revise_applicability" and expected_review_version is None:
        raise ReviewedSkillDecisionError(422, "INVALID_REVIEW_VERSION",
            candidate_id=candidate_id)
    canonical_applicability = None
    applicability_digest = None
    if decision == "revise_applicability":
        canonical_applicability = canonical_reviewed_applicability(applicability)
        if canonical_applicability is None:
            raise ReviewedSkillDecisionError(422, "INVALID_APPLICABILITY",
                candidate_id=candidate_id)
        applicability_digest = _skill_review_fingerprint(
            "applicability", json.dumps(
                canonical_applicability, sort_keys=True, separators=(",", ":"),
                ensure_ascii=True))
    prefix = "reviewed-skill-decision:"
    operation = str(operation_id) if operation_id is not None else uuid.uuid4().hex
    if not operation.startswith(prefix):
        operation = prefix + operation
    if not re.fullmatch(r"[A-Za-z0-9:_-]{1,180}", operation):
        raise ReviewedSkillDecisionError(422, "INVALID_REVIEW_OPERATION")
    observed = SimpleNamespace(**observed_material)
    version = expected_review_version if expected_review_version is not None else ""
    if expected_review_version is not None and (
            type(version) is not str or not re.fullmatch(r"[a-f0-9]{64}", version)):
        raise ReviewedSkillDecisionError(422, "INVALID_REVIEW_VERSION",
            operation_id=operation, candidate_id=candidate_id)
    request_digest = _skill_review_fingerprint(decision, actor_id, tenant_id, candidate_id)
    if applicability_digest is not None:
        request_digest = _skill_review_fingerprint(
            request_digest, applicability_digest)
    if version:
        request_digest = _skill_review_fingerprint(request_digest, version)
    intent = {
        "operation_id": operation, "decision": decision, "actor_id": str(actor_id),
        "tenant_id": str(tenant_id), "candidate_id": str(candidate_id),
        "request_digest": request_digest, "request_version": version,
    }
    if applicability_digest is not None:
        intent["applicability_digest"] = applicability_digest
    def failure(status, code, effect="none"):
        return ReviewedSkillDecisionError(status, code, effect=effect,
                                           operation_id=operation, candidate_id=candidate_id)
    _claim_applying_user(db, str(actor_id), tenant_id=tenant_id, workspace_id=workspace_id)
    existing = db.get(AuditLog, operation)
    if existing is not None:
        state, data = _inspect_skill_review_receipt(db, operation, intent)
        if state == "conflict":
            raise failure(409, "REVIEW_OPERATION_CONFLICT")
        if state != "verified":
            raise failure(503, "REVIEW_COMMITTED_UNVERIFIED", "committed")
        return {**data, "already_applied": True}
    if (observed.validation_result or {}).get("review_decision_operation") == operation:
        raise failure(503, "REVIEW_COMMITTED_UNVERIFIED", "committed")
    if observed.validation_status not in ("pending", "validated"):
        raise failure(409, "REVIEW_STATE_CONFLICT")
    if version and version != skill_review_view_version(
            observed, tenant_id=tenant_id, workspace_id=workspace_id):
        raise failure(409, "STALE_REVIEW_VIEW")
    if decision == "revise_applicability":
        # This route is a dimensions-only editor until an authoritative record
        # selector exists. Reject a new subject assertion rather than accepting
        # one this endpoint cannot keep bound. Do it after exact receipt replay
        # and the version check so those existing outcomes keep precedence.
        if "subject" in canonical_applicability:
            raise failure(422, "INVALID_APPLICABILITY")
        recorded_scope = candidate_reviewed_applicability(observed)
        if recorded_scope is not _APPLICABILITY_ABSENT:
            # A present but malformed scope must not be silently replaced, and
            # a subject-bound record must not lose its opaque restriction.
            # Legacy absence remains editable.
            canonical_recorded = canonical_reviewed_applicability(recorded_scope)
            if (canonical_recorded is None
                    or "subject" in canonical_recorded):
                raise failure(409, "APPLICABILITY_SCOPE_NOT_EDITABLE")
    commit_started = False
    try:
        predicates = claim_skill_review_snapshot(
            db, candidate, actor_id=actor_id, tenant_id=tenant_id,
            workspace_id=workspace_id, expected_material=observed_material)
        revision = review_revision(observed)
        values = {"validation_status": "rejected",
                  "validation_result": {**(observed.validation_result or {}),
                                        "review_decision_operation": operation}}
        if decision == "approve":
            review = review_binding(observed, tenant_id=tenant_id,
                workspace_id=workspace_id, agent_id=observed.agent_id,
                reviewer_id=actor_id, review_revision=revision + 1)
            review["decision_operation_id"] = operation
            values = {"validation_status": "validated",
                      "validated_at": datetime.now(timezone.utc),
                      "validation_result": {**(observed.validation_result or {}),
                                            "review": review,
                                            "review_decision_operation": operation}}
        elif decision == "revise_applicability":
            failure_pattern = observed.failure_pattern
            if isinstance(failure_pattern, str):
                failure_pattern = {"failure_summary": failure_pattern}
            elif not isinstance(failure_pattern, dict):
                failure_pattern = {}
            # Keep the existing review revision/digest as the counter. The
            # pending status revokes apply eligibility until a fresh approval
            # binds the corrected material as the next revision.
            values = {
                "validation_status": "pending",
                "validated_at": None,
                "failure_pattern": {
                    **failure_pattern, "applicability": canonical_applicability},
                "validation_result": {
                    **(observed.validation_result or {}),
                    "review_decision_operation": operation},
            }
        changed = db.query(SkillCandidate).filter(*predicates,
            SkillCandidate.validation_status.in_(("pending", "validated")),
            review_revision_predicate(db, revision)).update(values, synchronize_session=False)
        if changed != 1:
            db.rollback()
            raise failure(409, "STALE_REVIEW_MATERIAL")
        db.flush()
        saved = db.query(SkillCandidate).filter(SkillCandidate.id == candidate_id).populate_existing().one()
        actor = db.get(User, actor_id)
        metadata = {
            **intent, "schema": "atom-reviewed-skill-decision-1",
            "workspace_id": str(workspace_id), "agent_id": str(observed.agent_id),
            "actor_role": str(actor.role), "result_status": saved.validation_status,
            "material_digest": _binding_digest(
                saved if decision == "revise_applicability" else observed,
                tenant_id=tenant_id, workspace_id=workspace_id,
                agent_id=observed.agent_id),
            "review_revision": review_revision(saved),
            "review_digest": str(_review_snapshot(saved).get("digest") or ""),
            "result_digest": _skill_review_state_digest(saved),
        }
        metadata["seal"] = _skill_review_receipt_seal(metadata)
        db.add(AuditLog(id=operation, event_type="update", security_level="high",
            threat_level="none", user_id=str(actor_id), tenant_id=str(tenant_id),
            workspace_id=str(workspace_id), resource="skill_candidate:" + candidate_id,
            action="skill_candidate_" + decision, description="Reviewed skill candidate decision",
            metadata_json=json.dumps(metadata, sort_keys=True), success=True))
        db.flush()
        commit_started = True
        db.commit()
    except ReviewedSkillDecisionError:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        if commit_started:
            raise failure(503, "REVIEW_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
        if str(exc).startswith(("applying_authority_changed", "workspace_mismatch", "stale_review")):
            raise
        raise failure(503, "REVIEW_TRANSACTION_UNAVAILABLE") from None
    except IntegrityError:
        db.rollback()
        state, data = _inspect_skill_review_receipt(db, operation, intent)
        if state == "verified":
            return {**data, "already_applied": True}
        if _skill_review_rollback_confirmed(db, operation, observed):
            raise failure(409, "REVIEW_TRANSACTION_ROLLED_BACK") from None
        raise failure(503, "REVIEW_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
    except Exception:
        try:
            db.rollback()
        except Exception:
            raise failure(503, "REVIEW_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
        if commit_started:
            raise failure(503, "REVIEW_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
        raise failure(503, "REVIEW_TRANSACTION_UNAVAILABLE") from None
    state, data = _inspect_skill_review_receipt(db, operation, intent)
    if state != "verified":
        raise failure(503, "REVIEW_COMMITTED_UNVERIFIED", "committed")
    return {**data, "already_applied": False}


def review_skill_candidate_decision(db, candidate, **kwargs):
    """Keep preliminary DB failures class-only, before the mutation begins."""
    prefix = "reviewed-skill-decision:"
    operation = str(kwargs.get("operation_id") or uuid.uuid4().hex)
    if not operation.startswith(prefix):
        operation = prefix + operation
    kwargs["operation_id"] = operation
    candidate_id = (kwargs.get("observed_material") or {}).get("id")
    try:
        return _review_skill_candidate_decision(db, candidate, **kwargs)
    except ReviewedSkillDecisionError:
        raise
    except ValueError as exc:
        if str(exc).startswith(("applying_authority_changed", "workspace_mismatch", "stale_review")):
            raise
        try:
            db.rollback()
        except Exception:
            raise ReviewedSkillDecisionError(503, "REVIEW_COMMIT_OUTCOME_UNKNOWN",
                effect="unknown", operation_id=operation, candidate_id=candidate_id) from None
        raise ReviewedSkillDecisionError(503, "REVIEW_TRANSACTION_UNAVAILABLE",
            operation_id=operation, candidate_id=candidate_id) from None
    except Exception:
        try:
            db.rollback()
        except Exception:
            raise ReviewedSkillDecisionError(503, "REVIEW_COMMIT_OUTCOME_UNKNOWN",
                effect="unknown", operation_id=operation, candidate_id=candidate_id) from None
        raise ReviewedSkillDecisionError(503, "REVIEW_TRANSACTION_UNAVAILABLE",
            operation_id=operation, candidate_id=candidate_id) from None


# ---------------------------------------------------------------------------
# Reviewer replacement drafts

def replacement_link(candidate: Any) -> Optional[Dict[str, Any]]:
    """Return the replacement binding recorded on a successor candidate."""
    failure = candidate.failure_pattern if isinstance(
        candidate.failure_pattern, dict) else {}
    link = failure.get("replacement")
    return link if isinstance(link, dict) else None


def reviewed_instructions(candidate: Any) -> str:
    """The exact prompt text a reviewer saw, without executable material."""
    failure = candidate.failure_pattern if isinstance(
        candidate.failure_pattern, dict) else {}
    return str(
        failure.get("failure_summary") or candidate.skill_description or "")[:2000]


def replacement_activation_context(db: Session, candidates: Any, *, tenant_id: str
                                   ) -> Dict[str, Any]:
    """Batch the installed-prompt checks used by the bounded candidate list.

    One query for the referenced skill rows and one for their workspace
    assignments, regardless of how many candidates are on the page.
    """
    from core.models import Skill, workspace_skills

    skill_ids = set()
    for candidate in candidates:
        if str(getattr(candidate, "validation_status", "") or "") != "promoted":
            continue
        document = candidate.validation_result if isinstance(
            candidate.validation_result, dict) else {}
        applied = document.get("applied") if isinstance(
            document.get("applied"), dict) else {}
        skill_id = str(applied.get("skill_id") or "")
        if skill_id:
            skill_ids.add(skill_id)

    active_prompt: Dict[str, bool] = {}
    assigned: Dict[str, set] = {}
    if skill_ids:
        rows = db.query(Skill.id, Skill.type, Skill.is_approved).filter(
            Skill.id.in_(skill_ids),
            Skill.tenant_id == str(tenant_id),
        ).all()
        for row in rows:
            active_prompt[str(row.id)] = (
                str(row.type or "") == "prompt" and row.is_approved is True)
        for row in db.query(
            workspace_skills.c.workspace_id, workspace_skills.c.skill_id,
        ).filter(workspace_skills.c.skill_id.in_(skill_ids)).all():
            assigned.setdefault(str(row.skill_id), set()).add(
                str(row.workspace_id))
    return {"active_prompt": active_prompt, "assigned": assigned}


def replacement_eligibility(
    candidate: Any,
    *,
    tenant_id: str,
    workspace_id: str,
    activation: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Read-only eligibility mirror for the replacement draft route.

    Only an applied prompt whose review binding still matches the current
    scope/material and whose installed package is still active in the target
    workspace is eligible. Executable candidates never qualify.
    """
    result: Dict[str, Any] = {"replacement_eligible": False}
    if str(getattr(candidate, "validation_status", "") or "") != "promoted":
        return result
    review = _review_snapshot(candidate)
    if not review:
        return result
    agent_id = str(getattr(candidate, "agent_id", "") or "")
    if (str(review.get("tenant_id") or "") != str(tenant_id or "")
            or str(review.get("workspace_id") or "") != str(workspace_id or "")
            or str(review.get("agent_id") or "") != agent_id):
        return result
    if str(review.get("digest") or "") != _binding_digest(
            candidate, tenant_id=str(tenant_id or ""),
            workspace_id=str(workspace_id or ""), agent_id=agent_id):
        return result
    document = candidate.validation_result if isinstance(
        candidate.validation_result, dict) else {}
    applied = document.get("applied") if isinstance(
        document.get("applied"), dict) else {}
    if not applied or applied.get("generated_code_applied") is True:
        return result
    execution_kind = applied.get("execution_kind")
    if execution_kind is not None and execution_kind != "prompt":
        return result
    skill_id = str(applied.get("skill_id") or "")
    if not skill_id:
        return result
    if activation is not None:
        if not activation.get("active_prompt", {}).get(skill_id):
            return result
        if str(workspace_id or "") not in activation.get(
                "assigned", {}).get(skill_id, set()):
            return result
    result["replacement_eligible"] = True
    return result


def _replacement_skill_name(candidate: Any, operation: str) -> str:
    """Deterministic, safe, and distinct from the predecessor package name.

    Keep the distinguishing suffix inside the same 80-character safe-name
    budget the apply path uses, so truncation there cannot collapse the
    successor back onto the predecessor package name.
    """
    base = _safe_name(getattr(candidate, "skill_name", ""))
    token = hashlib.sha256(
        ("replacement-name|" + str(candidate.id) + "|" + str(operation)
         ).encode("utf-8")).hexdigest()[:8]
    suffix = f"_replacement_{token}"
    return (base[:max(1, 80 - len(suffix))] + suffix)[:255]


def _replacement_identity(
    *, tenant_id: str, predecessor_id: str, operation: str,
) -> Any:
    """Deterministic candidate + audit identity derived from the operation."""
    operation_digest = hashlib.sha256(
        ("reviewed-skill-replacement|" + str(tenant_id) + "|" + str(operation)
         ).encode("utf-8")).hexdigest()
    audit_id = "reviewed-skill-replacement:" + operation_digest
    candidate_id = str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        "atom-reviewed-skill-replacement|" + str(tenant_id) + "|"
        + str(predecessor_id) + "|" + str(operation)))
    return candidate_id, audit_id, operation_digest


def _build_replacement_draft(
    candidate: Any,
    *,
    candidate_id: str,
    instructions: str,
    operation: str,
    tenant_id: str,
) -> Any:
    """A pending, prompt-only successor with an exact predecessor binding."""
    review = _review_snapshot(candidate)
    link = {
        "schema": REPLACEMENT_SCHEMA,
        "candidate_id": str(candidate.id),
        "review_revision": review_revision(candidate),
        "review_digest": str(review.get("digest") or ""),
    }
    failure_pattern: Dict[str, Any] = {
        "failure_summary": instructions,
        "replacement": link,
    }
    applicability = candidate_reviewed_applicability(candidate)
    if applicability is not _APPLICABILITY_ABSENT:
        # Preserve the approved applicability byte-for-byte for the successor.
        failure_pattern["applicability"] = copy.deepcopy(applicability)
    return SkillCandidate(
        id=candidate_id,
        tenant_id=str(tenant_id),
        agent_id=str(candidate.agent_id) if candidate.agent_id else None,
        source_episode_id=(
            str(candidate.source_episode_id)
            if candidate.source_episode_id else None),
        skill_name=_replacement_skill_name(candidate, operation),
        skill_description=instructions,
        generated_code="",
        failure_pattern=failure_pattern,
        validation_status="pending",
        validation_result=None,
    )


def _replacement_audit_metadata(audit, operation_id, intent=None):
    """Strict verifier for the independent replacement audit receipt."""
    import hmac

    if audit is None:
        return "unavailable", None
    try:
        metadata = json.loads(audit.metadata_json or "null")
        if not isinstance(metadata, dict):
            return "refuted", None
        strings = (
            "schema", "operation_id", "decision", "actor_id", "actor_role",
            "tenant_id", "workspace_id", "agent_id", "candidate_id",
            "predecessor_candidate_id", "request_digest", "request_version",
            "instructions_digest", "review_digest", "material_digest",
            "result_digest", "result_status", "link_digest", "seal",
        )
        if any(type(metadata.get(key)) is not str for key in strings):
            return "refuted", None
        if type(metadata.get("review_revision")) is not int:
            return "refuted", None
        if metadata["schema"] != REPLACEMENT_AUDIT_SCHEMA:
            return "refuted", None
        if not hmac.compare_digest(
                metadata["seal"], _skill_review_receipt_seal(metadata)):
            return "refuted", None
        if any(metadata.get(key) != value for key, value in (intent or {}).items()):
            return "conflict", None
        if (metadata["operation_id"] != operation_id
                or audit.id != operation_id
                or audit.user_id != metadata["actor_id"]
                or audit.tenant_id != metadata["tenant_id"]
                or audit.workspace_id != metadata["workspace_id"]
                or audit.resource != "skill_candidate:" + metadata["candidate_id"]
                or audit.action != "skill_candidate_replacement"
                or audit.event_type != "update"
                or audit.security_level != "high"
                or audit.success is not True
                or audit.threat_level != "none"
                or audit.error_message is not None):
            return "refuted", None
        return "verified", metadata
    except Exception:
        return "unavailable", None


def _inspect_replacement_receipt(db, operation_id, intent):
    """Independent readback of the committed audit and successor row."""
    from sqlalchemy.orm import sessionmaker
    from core.models import AuditLog

    try:
        with sessionmaker(
                bind=db.get_bind(), expire_on_commit=False)() as fresh:
            audit = fresh.get(AuditLog, operation_id)
            if audit is None:
                return "unavailable", None
            state, metadata = _replacement_audit_metadata(
                audit, operation_id, intent)
            if state != "verified":
                return state, None
            candidate = fresh.get(SkillCandidate, metadata["candidate_id"])
            if (candidate is None
                    or str(candidate.tenant_id) != metadata["tenant_id"]
                    or str(candidate.agent_id or "") != metadata["agent_id"]
                    or _skill_review_state_digest(candidate)
                    != metadata["result_digest"]):
                return "refuted", None
            link = replacement_link(candidate)
            if (link is None
                    or str(link.get("schema") or "") != REPLACEMENT_SCHEMA
                    or str(link.get("candidate_id") or "")
                    != metadata["predecessor_candidate_id"]
                    or int(link.get("review_revision") or 0)
                    != metadata["review_revision"]
                    or str(link.get("review_digest") or "")
                    != metadata["review_digest"]):
                return "refuted", None
            return "verified", {
                "candidate_id": metadata["candidate_id"],
                "status": metadata["result_status"],
                "operation_id": operation_id,
                "audit_id": audit.id,
                "verification": "verified",
                "review_version": skill_review_view_version(
                    candidate, tenant_id=metadata["tenant_id"],
                    workspace_id=metadata["workspace_id"]),
            }
    except Exception:
        return "unavailable", None


def create_reviewed_skill_replacement(
    db: Session,
    candidate: Any,
    *,
    actor_id: str,
    tenant_id: str,
    workspace_id: str,
    observed_material: Dict[str, Any],
    instructions: str,
    expected_review_version: str,
    operation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create one pending replacement draft from an applied prompt skill.

    The predecessor is never modified. Its exact review revision/digest is
    copied into ``failure_pattern.replacement``; the successor is prompt-only
    (empty generated code), pending, and must still go through the ordinary
    approve/apply routes. The only durable receipt is a separate append-only
    audit row containing identities and digests.
    """
    from types import SimpleNamespace
    from sqlalchemy.exc import IntegrityError
    from core.models import AuditLog, User

    predecessor_id = (observed_material or {}).get("id")
    if not isinstance(instructions, str) or not instructions.strip():
        raise ReviewedSkillDecisionError(
            422, "INVALID_REPLACEMENT_INSTRUCTIONS",
            candidate_id=predecessor_id)
    if (not isinstance(expected_review_version, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected_review_version)):
        raise ReviewedSkillDecisionError(
            422, "INVALID_REVIEW_VERSION", candidate_id=predecessor_id)

    prefix = "reviewed-skill-replacement:"
    operation = (str(operation_id) if operation_id is not None
                 else uuid.uuid4().hex)
    if not operation.startswith(prefix):
        operation = prefix + operation
    if not re.fullmatch(r"[A-Za-z0-9:_-]{1,180}", operation):
        raise ReviewedSkillDecisionError(422, "INVALID_REPLACEMENT_OPERATION")

    observed = SimpleNamespace(**observed_material)
    replacement_id, audit_id, _ = _replacement_identity(
        tenant_id=str(tenant_id), predecessor_id=str(observed.id),
        operation=operation)
    instructions_digest = hashlib.sha256(
        instructions.encode("utf-8")).hexdigest()
    request_digest = _skill_review_fingerprint(
        "replacement", str(actor_id), str(tenant_id), str(observed.id),
        instructions_digest, expected_review_version)
    intent = {
        "operation_id": audit_id,
        "decision": "replacement",
        "actor_id": str(actor_id),
        "tenant_id": str(tenant_id),
        "candidate_id": replacement_id,
        "predecessor_candidate_id": str(observed.id),
        "request_digest": request_digest,
        "request_version": expected_review_version,
    }

    def failure(status, code, effect="none"):
        return ReviewedSkillDecisionError(
            status, code, effect=effect, operation_id=audit_id,
            candidate_id=replacement_id)

    _claim_applying_user(
        db, str(actor_id), tenant_id=tenant_id, workspace_id=workspace_id)
    existing = db.get(AuditLog, audit_id)
    if existing is not None:
        state, data = _inspect_replacement_receipt(db, audit_id, intent)
        if state == "conflict":
            raise failure(409, "REPLACEMENT_OPERATION_CONFLICT")
        if state != "verified":
            raise failure(
                503, "REPLACEMENT_COMMITTED_UNVERIFIED", "committed")
        return {**data, "already_applied": True}
    prior = db.query(SkillCandidate).filter(
        SkillCandidate.id == replacement_id,
        SkillCandidate.tenant_id == str(tenant_id),
    ).first()
    if prior is not None:
        raise failure(503, "REPLACEMENT_COMMITTED_UNVERIFIED", "committed")

    if str(observed.validation_status or "") != "promoted":
        raise failure(409, "REPLACEMENT_PREDECESSOR_NOT_PROMOTED")
    review = _review_snapshot(observed)
    if not review:
        raise failure(409, "REPLACEMENT_PREDECESSOR_NOT_REVIEWED")
    if expected_review_version != skill_review_view_version(
            observed, tenant_id=str(tenant_id),
            workspace_id=str(workspace_id)):
        raise failure(409, "STALE_REVIEW_VIEW")

    draft = _build_replacement_draft(
        observed, candidate_id=replacement_id, instructions=instructions,
        operation=operation, tenant_id=str(tenant_id))
    link = draft.failure_pattern["replacement"]

    # The paired apply branch owns this validator; call it with the prospective
    # successor so the predecessor's promoted receipt and installed assignment
    # are proven before the draft is written.
    validator = globals().get("_validate_replacement_predecessor")
    if not callable(validator):
        raise failure(503, "REPLACEMENT_PREDECESSOR_VALIDATOR_UNAVAILABLE")
    try:
        validator(
            db, draft, link, tenant_id=str(tenant_id),
            workspace_id=str(workspace_id))
    except ValueError:
        db.rollback()
        raise failure(409, "REPLACEMENT_PREDECESSOR_INVALID") from None

    link_digest = _skill_review_fingerprint(
        "replacement-link",
        json.dumps(link, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=True, default=str))
    commit_started = False
    try:
        predicates = claim_skill_review_snapshot(
            db, candidate, actor_id=str(actor_id), tenant_id=str(tenant_id),
            workspace_id=str(workspace_id),
            expected_material=observed_material)
        still_current = db.query(SkillCandidate).filter(
            *predicates,
            SkillCandidate.validation_status == "promoted",
        ).update({"id": str(observed.id)}, synchronize_session=False)
        if still_current != 1:
            db.rollback()
            raise failure(409, "STALE_REVIEW_MATERIAL")

        db.add(draft)
        db.flush()
        saved = db.query(SkillCandidate).filter(
            SkillCandidate.id == replacement_id,
        ).populate_existing().one()
        actor = db.get(User, str(actor_id))
        metadata = {
            **intent,
            "schema": REPLACEMENT_AUDIT_SCHEMA,
            "workspace_id": str(workspace_id),
            "agent_id": str(saved.agent_id or ""),
            "actor_role": str(actor.role),
            "instructions_digest": instructions_digest,
            "review_revision": review_revision(observed),
            "review_digest": str(review.get("digest") or ""),
            "material_digest": _binding_digest(
                saved, tenant_id=str(tenant_id),
                workspace_id=str(workspace_id),
                agent_id=str(saved.agent_id or "")),
            "result_status": saved.validation_status,
            "result_digest": _skill_review_state_digest(saved),
            "link_digest": link_digest,
        }
        metadata["seal"] = _skill_review_receipt_seal(metadata)
        db.add(AuditLog(
            id=audit_id, event_type="update", security_level="high",
            threat_level="none", user_id=str(actor_id),
            tenant_id=str(tenant_id), workspace_id=str(workspace_id),
            resource="skill_candidate:" + replacement_id,
            action="skill_candidate_replacement",
            description="Reviewed skill replacement draft created",
            metadata_json=json.dumps(metadata, sort_keys=True), success=True))
        db.flush()
        commit_started = True
        db.commit()
    except ReviewedSkillDecisionError:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        if commit_started:
            raise failure(
                503, "REPLACEMENT_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
        if str(exc).startswith(
                ("applying_authority_changed", "workspace_mismatch",
                 "stale_review")):
            raise
        raise failure(
            409, "REPLACEMENT_PREDECESSOR_INVALID") from None
    except IntegrityError:
        db.rollback()
        state, data = _inspect_replacement_receipt(db, audit_id, intent)
        if state == "verified":
            return {**data, "already_applied": True}
        raise failure(
            503, "REPLACEMENT_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
    except Exception:
        try:
            db.rollback()
        except Exception:
            raise failure(
                503, "REPLACEMENT_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
        if commit_started:
            raise failure(
                503, "REPLACEMENT_COMMIT_OUTCOME_UNKNOWN", "unknown") from None
        raise failure(
            503, "REPLACEMENT_TRANSACTION_UNAVAILABLE") from None

    state, data = _inspect_replacement_receipt(db, audit_id, intent)
    if state != "verified":
        raise failure(503, "REPLACEMENT_COMMITTED_UNVERIFIED", "committed")
    return {**data, "already_applied": False}
