"""Skill auto-injection at prompt time (Workstream C, R72).

Deterministic keyword scorer over the imported community-skill registry
(``SkillRegistryService.list_skills``). Returns a formatted instruction
block that agents splice into their ReAct system prompt as
``{skill_instructions}``.

Design constraints:
  * 0-token — no LLM involved. Pure string scoring over name + description
    + tags, gated by ``ATOM_SKILL_INJECTION_ENABLED`` (default ON).
  * No-op when no skills exist or the flag is off (empty string).
  * Singleton accessor mirrors ``get_field_guide_service``.
"""

import logging
from dataclasses import dataclass
from typing import Any, List, Mapping, Optional

from sqlalchemy.orm import Session

from core.hallucination_config import is_skill_injection_enabled

logger = logging.getLogger(__name__)

REVIEWED_APPLICABILITY_SCHEMA = "atom-reviewed-applicability-1"
REVIEWED_APPLICABILITY_DIMENSIONS = ("difficulty", "category", "domain")


def parse_reviewed_applicability(scope: Any):
    """Return ``(subject, dimensions)`` for the canonical payload.

    Unknown keys, a missing/wrong schema, empty or non-string values and a
    payload with no constraint are malformed. ``None`` means nonmatch.
    """
    if not isinstance(scope, Mapping):
        return None
    if (set(scope) - {"schema", "subject", "dimensions"}
            or scope.get("schema") != REVIEWED_APPLICABILITY_SCHEMA):
        return None

    subject = scope.get("subject")
    if "subject" in scope and (
            not isinstance(subject, str) or not subject.strip()):
        return None

    dimensions = scope.get("dimensions", {})
    if not isinstance(dimensions, Mapping):
        return None
    if set(dimensions) - set(REVIEWED_APPLICABILITY_DIMENSIONS):
        return None

    parsed = {}
    for dimension in REVIEWED_APPLICABILITY_DIMENSIONS:
        if dimension not in dimensions:
            continue
        values = dimensions[dimension]
        if (not isinstance(values, list) or not values
                or any(not isinstance(value, str) or not value.strip()
                       for value in values)):
            return None
        parsed[dimension] = {value.strip().lower() for value in values}

    if "subject" not in scope and not parsed:
        return None
    return subject, parsed


@dataclass(frozen=True)
class ReviewedApplicabilityContext:
    """Server-owned scope for reviewed applicability.

    ``subject`` is an exact opaque identity. ``task_profile`` must be the
    existing trusted :class:`core.task_classification.TaskProfile`.
    """

    subject: Optional[str] = None
    task_profile: Any = None

# Stopwords stripped before keyword scoring (low information content).
_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "with", "that", "this", "to",
    "of", "in", "on", "at", "by", "from", "is", "are", "it", "be", "use",
    "using", "how", "what", "when", "why", "your", "you", "i", "me",
}


class SkillRetrievalService:
    """Ranks cached skills by keyword match against the current request."""

    def retrieve_top_skills(
        self,
        db: Session,
        tenant_id: str | None,
        workspace_id: str | None,
        request: str,
        limit: int = 3,
        *,
        applicability_context: Optional[ReviewedApplicabilityContext] = None,
    ) -> str:
        """Return a formatted instruction block for the top ``limit`` skills.

        ``applicability_context`` is an explicit, typed server-owned scope.
        Scoped skills that do not match are dropped before scoring/rendering;
        malformed or missing scope input withholds them. Legacy skills without
        stored applicability are unaffected. If a scoped workspace lookup
        fails, applicability is unknown and this call returns no guidance.
        """
        if not is_skill_injection_enabled() or not request:
            return ""

        from core.skill_registry_service import SkillRegistryService

        try:
            registry = SkillRegistryService(db)
            skills = registry.list_skills(status="Active", limit=50)
        except Exception as e:  # never break the ReAct loop
            logger.debug("skill retrieval unavailable: %s", e)
            return ""

        # Phase P8 (Cloudflare G8) — workspace-scoped skill filtering. When a
        # workspace_id is supplied against a real DB session, restrict to skills
        # explicitly assigned to that workspace (via the workspace_skills
        # association table). ``None`` or a non-session db (e.g. unit-test
        # MagicMock) keeps the historical "all skills" behavior. A failed
        # scoped workspace lookup fails closed: applicability cannot be proven,
        # so this call returns no skill guidance instead of rendering
        # candidates as if they were unscoped.
        reviewed_prompt_descriptions: dict[str, str] = {}
        reviewed_applicability: dict[str, Any] = {}
        if workspace_id and skills and isinstance(db, Session):
            try:
                from core.models import Skill, SkillExecution, workspace_skills

                assigned_skill_ids = {
                    row[0]
                    for row in db.query(workspace_skills.c.skill_id)
                    .filter(workspace_skills.c.workspace_id == workspace_id)
                    .all()
                }
                if not assigned_skill_ids:
                    return ""
                # Map SkillExecution rows -> the Skill.id FK they reference so we
                # keep only executions whose underlying Skill is workspace-assigned.
                allowed_exec_ids = {
                    row[0]
                    for row in db.query(SkillExecution.id)
                    .filter(SkillExecution.skill_id.in_(assigned_skill_ids))
                    .all()
                }
                skills = [s for s in skills if s["skill_id"] in allowed_exec_ids]
                if tenant_id:
                    rows = (
                        db.query(
                            SkillExecution.id,
                            Skill.description,
                            Skill.tags,
                            Skill.config,
                        )
                        .join(Skill, Skill.id == SkillExecution.skill_id)
                        .filter(
                            SkillExecution.id.in_(allowed_exec_ids),
                            SkillExecution.tenant_id == tenant_id,
                            SkillExecution.workspace_id == workspace_id,
                            SkillExecution.status == "Active",
                            SkillExecution.skill_source == "community",
                            SkillExecution.sandbox_enabled.is_(False),
                            SkillExecution.input_params["skill_type"]
                            .as_string() == "prompt_only",
                            Skill.tenant_id == tenant_id,
                            Skill.type == "prompt",
                            Skill.category == "auto_dev",
                            Skill.is_approved.is_(True),
                            Skill.is_public.is_(False),
                            Skill.code.is_(None),
                        )
                        .all()
                    )
                    for exec_id, description, tags, config in rows:
                        if (
                            description
                            and isinstance(tags, list)
                            and "memento" in tags
                            and "reviewed" in tags
                        ):
                            reviewed_prompt_descriptions[exec_id] = (
                                description[:2000]
                            )
                            if (isinstance(config, Mapping)
                                    and "reviewed_applicability" in config):
                                reviewed_applicability[exec_id] = (
                                    config["reviewed_applicability"])
                if not skills:
                    return ""
            except Exception as e:
                logger.debug("workspace skill filtering unavailable: %s", e)
                return ""

        # Build (score, display) candidates from name + description + tags.
        query_terms = self._tokenize(request)
        if not query_terms:
            return ""

        scored: List[tuple] = []
        for skill in skills:
            detail = self._fetch_detail(registry, skill)
            exec_id = skill.get("skill_id")
            scope_present = exec_id in reviewed_applicability
            scope = reviewed_applicability.get(exec_id)
            # Filter before scoring/ranking. A present scope that cannot be
            # proven to match fails closed; no scope keeps legacy behavior.
            if scope_present and not self._applicability_matches(
                    scope, applicability_context):
                continue
            reviewed_description = reviewed_prompt_descriptions.get(exec_id)
            if reviewed_description:
                detail["description"] = reviewed_description
            text = " ".join(
                [
                    detail.get("skill_name") or "",
                    detail.get("description") or "",
                    " ".join(detail.get("tags") or []),
                ]
            )
            score = sum(1 for term in query_terms if term in text.lower())
            if score > 0:
                scored.append((score, detail))

        scored.sort(key=lambda x: (-x[0], x[1].get("skill_name", "")))
        top = scored[:limit]
        if not top:
            return ""

        lines = ["The following skills may be relevant to the current task:"]
        reviewed_guidance_present = False
        for _score, skill in top:
            name = skill.get("skill_name") or "unnamed"
            description = skill.get("description") or "No description"
            if skill.get("reviewed_executable"):
                # Approved executable artifact: advertise metadata only and
                # point at the authorized dispatch action. The registered
                # body contains generated code (plus the trusted harness);
                # it must never be spliced into the prompt.
                lines.append(
                    f"- `{name}` (approved executable skill, Docker sandbox): "
                    f"{description}"
                )
                lines.append(
                    "  Invoke it with the `skills.execute` tool: "
                    f'{{"skill": "{name}", "inputs": <object>}}.'
                )
                continue
            if skill.get("skill_id") in reviewed_prompt_descriptions:
                reviewed_guidance_present = True
                lines.append(
                    f"- `{name}` (reviewed prompt guidance — not a tool; "
                    "apply only when the current task matches its subject "
                    "and conditions):\n"
                    f"  {description}"
                )
                continue
            if str(skill.get("skill_type") or "") not in ("", "prompt_only"):
                # Same rule for any code-bearing community skill: the model
                # gets the name/description, never source bytes.
                lines.append(f"- `{name}`: {description}")
                continue
            usage = (skill.get("skill_body") or "")[:120].replace("\n", " ")
            lines.append(
                f"- `{name}`: {description or 'No description'}"
                + (f" ({usage}...)" if usage else "")
            )
        if reviewed_guidance_present:
            lines.append(
                "Reviewed guidance is never a reason to override the "
                "requested form of answer. If it does not apply, continue "
                "exactly as if it were absent: state missing facts in the "
                "requested answer, or use the caller's existing "
                "missing-information control when appropriate."
            )
        lines.append(
            "Only use a skill if it directly matches the task; otherwise "
            "ignore this block."
        )
        return "\n".join(lines)

    @staticmethod
    def parse_reviewed_applicability(scope: Any):
        """Public class access to the canonical reviewed-scope parser."""
        return parse_reviewed_applicability(scope)

    @classmethod
    def _applicability_matches(
        cls, scope: Any, context: Optional[ReviewedApplicabilityContext],
    ) -> bool:
        """Fail closed unless the canonical scope and typed context match."""
        parsed = parse_reviewed_applicability(scope)
        if (parsed is None
                or not isinstance(context, ReviewedApplicabilityContext)):
            return False
        if context.subject is not None and (
                not isinstance(context.subject, str)
                or not context.subject.strip()):
            return False
        try:
            from core.task_classification import is_trusted_task_profile
        except Exception:  # pragma: no cover - classification unavailable
            return False
        if (context.task_profile is not None
                and not is_trusted_task_profile(context.task_profile)):
            return False

        subject, dimensions = parsed
        if subject is not None and context.subject != subject:
            return False
        if dimensions and not is_trusted_task_profile(context.task_profile):
            return False
        for dimension, allowed in dimensions.items():
            value = getattr(context.task_profile, dimension, None)
            if (not isinstance(value, str)
                    or value.strip().lower() not in allowed):
                return False
        return True

    @staticmethod
    def _fetch_detail(registry: Any, skill: dict) -> dict:
        """Return skill detail, falling back to the list entry."""
        try:
            detail = registry.get_skill(skill.get("skill_id")) or {}
            detail.setdefault("skill_name", skill.get("skill_name", ""))
            detail.setdefault("description", "")
            detail.setdefault("tags", [])
            return detail
        except Exception:
            return {
                "skill_name": skill.get("skill_name", ""),
                "description": "",
                "tags": [],
                "skill_body": "",
            }

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        import re

        tokens = re.findall(r"[a-z0-9_]+", text.lower())
        return [t for t in tokens if len(t) > 2 and t not in _STOPWORDS]


# Singleton accessor mirroring get_field_guide_service.
_service: SkillRetrievalService | None = None


def get_skill_retrieval_service() -> SkillRetrievalService:
    global _service
    if _service is None:
        _service = SkillRetrievalService()
    return _service
