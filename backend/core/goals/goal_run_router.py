"""GoalRunRouter — the "person changing direction" decision point
(docs/architecture/GOAL_RUN_ORCHESTRATION.md §3.2).

One structured LLM call at every step boundary / event wake. Input is the
run's full situation (goal + criteria state, mutational parameters, the
finished step's digest, remaining plan, recent decisions, role lessons and
advisory playbook steps, maturity tier); output is ONE decision from the
fixed vocabulary, always with a rationale, plus optional parameter updates.

Contract honored here (AGENTS.md §2 — evidence over plausibility): the full
request prompt and raw model output are logged on every call. Failure mode
is NEVER a crash: invalid JSON, unknown decision types, missing required
payloads (WAIT without a spec), or an unavailable LLM all degrade to
ASK_HUMAN — the run pauses for a human instead of guessing.

The router NEVER executes anything; it only proposes. GoalRunService owns
guardrails, persistence, and execution.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from core.goals.goal_plan_validation import (
    confidence_is_valid,
    normalize_wait_spec,
    strip_model_wait_scheduling,
    validate_goal_plan,
    validate_replan_decision,
)

from core.goals.goal_run_service import DECISION_TYPES

logger = logging.getLogger(__name__)

# Below this confidence (when the model reports one) a non-trivial decision
# degrades to ASK_HUMAN (§3.2 fallback).
MIN_CONFIDENCE = 0.2
DECISIONS_REQUIRING_HUMAN_WHEN_UNCERTAIN = ("REPLAN", "DONE", "BRANCH_NEW_CANVAS")

_DECISIONS_REQUIRING_SPEC = {"WAIT": "wait_spec", "REPLAN": "new_plan"}


class RouterDecisionModel(BaseModel):
    """Structured output contract for the router LLM call."""
    decision: str = Field(description="One of: " + ", ".join(DECISION_TYPES))
    rationale: str = Field(
        description="Why this direction, given the canvas data and goal — "
                    "shown to the supervisor")
    parameter_updates: Dict[str, Any] = Field(default_factory=dict)
    target_step: Optional[str] = None
    new_plan: Optional[List[Dict[str, Any]]] = None
    wait_spec: Optional[Dict[str, Any]] = None
    confidence: float = 0.5


class GoalRunRouter:
    def __init__(self, tenant_id: str = "default", workspace_id: str = "default",
                 llm_service: Any = None):
        self.tenant_id = tenant_id or "default"
        self.workspace_id = workspace_id or "default"
        self._llm_service = llm_service

    # ------------------------------------------------------------------ api

    async def decide(
        self, context: Dict[str, Any], *,
        deadline_seconds: float = 180.0,
    ) -> Dict[str, Any]:
        import time as _time

        deadline = _time.monotonic() + max(0.0, float(deadline_seconds))
        prompt = self._build_prompt(context)
        raw, error = await self._structured(prompt, deadline)
        trace = {
            "deadline_seconds": float(deadline_seconds),
            "attempts": 1,
            "output_mode": "default",
            "errors": [str(error)] if error else [],
        }
        if error:
            logger.warning(f"goal run router unavailable: {error}")
            fallback = self._fallback(f"router unavailable: {error}")
            fallback["trace"] = trace
            return fallback
        logger.info("goal_run_router request:\n%s", prompt[-2000:])
        logger.info("goal_run_router raw output:\n%s", str(raw)[:2000])

        decision = self._coerce(raw)
        if decision is not None:
            decision["trace"] = trace
            return decision

        defect = self._replan_defect(raw)
        if not defect:
            fallback = self._fallback(
                f"router returned an unusable decision: {str(raw)[:300]}")
            fallback["trace"] = trace
            return fallback
        # One explicit corrective pass, same schema and consumer prompt. The
        # invalid output is preserved in the returned decision metadata; no
        # plan is fabricated and no execution follows an unrepaired REPLAN.
        repair_prompt = (
            prompt
            + "\n\nREPAIR REQUIRED: the previous decision was rejected: "
            + defect
            + "\nReturn a corrected object. If no concrete plan can be "
              "produced, choose ASK_HUMAN instead of REPLAN.\n\nPrevious "
              "invalid output:\n"
            + str(raw)[:2000]
        )
        repaired_raw, repair_error = await self._structured(
            repair_prompt, deadline)
        repaired = self._coerce(repaired_raw)
        trace["attempts"] = 2
        if repair_error:
            trace["errors"].append(str(repair_error))
        repair_meta = {
            "attempted": True,
            "recovered": repaired is not None,
            "defect": defect,
            "invalid_output": str(raw)[:800],
            "repair_error": repair_error,
        }
        if repaired is not None:
            repaired["repair"] = repair_meta
            repaired["trace"] = trace
            return repaired
        fallback = self._fallback(
            f"router returned an unusable decision after one repair: "
            f"{str(raw)[:300]}")
        fallback["repair"] = repair_meta
        fallback["trace"] = trace
        return fallback

    async def _structured(self, prompt: str, deadline: Optional[float] = None):
        """One structured router call inside the shared decision deadline."""
        import asyncio
        import time as _time

        if deadline is not None:
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                return None, "deadline_exhausted: no time for model generation"
        else:
            remaining = None
        try:
            llm = self._get_llm()
            kwargs: Dict[str, Any] = {}
            pin = os.environ.get(
                "ATOM_GOAL_RUN_ROUTER_PROVIDER_MODEL", "").strip()
            if pin and ":" in pin:
                provider, model = pin.split(":", 1)
                kwargs["provider_model"] = (provider, model)
            call = llm.generate_structured_response(
                disable_reasoning=True,
                prompt=prompt,
                response_model=RouterDecisionModel,
                system_instruction="You return only the requested JSON object.",
                temperature=0.0,
                output_mode="json",
                cascade=False,
                allow_moa=False,
                max_tokens=1200,
                **kwargs,
            )
            if remaining is None:
                raw = await call
            else:
                raw = await asyncio.wait_for(call, timeout=remaining)
            return raw, None
        except asyncio.TimeoutError:
            return None, "deadline_exhausted"
        except Exception as exc:  # noqa: BLE001 - unavailable is reported
            return None, exc

    @staticmethod
    def _replan_defect(raw: Any) -> Optional[str]:
        """The exact invalid-REPLAN defect, or None for other outputs."""
        if isinstance(raw, RouterDecisionModel):
            data = raw.model_dump()
        elif isinstance(raw, dict):
            data = raw
        else:
            return None
        if str(data.get("decision") or "").strip().upper() != "REPLAN":
            return None
        errors = validate_replan_decision(data)
        return "; ".join(errors) if errors else None

    # ------------------------------------------------------------- prompt

    def _build_prompt(self, context: Dict[str, Any]) -> str:
        run = context.get("run") or {}
        goal = context.get("goal") or {}
        digest = context.get("step_digest") or {}
        event = context.get("event") or {}
        plan: List[Dict[str, Any]] = run.get("plan") or []
        cursor = run.get("cursor")
        # Same semantics as the production ADVANCE slice: only the steps
        # strictly after the matched cursor remain. An absent or stale cursor
        # has no completed prefix we can trust, so keep the full plan rather
        # than silently dropping steps or inventing progress.
        cursor_index = next(
            (i for i, s in enumerate(plan)
             if cursor is not None and s.get("id") == cursor), None)
        if cursor_index is None:
            current = None
            remaining = list(plan)
        else:
            current = plan[cursor_index]
            remaining = plan[cursor_index + 1:]
        recent = [d for d in run.get("decision_log") or []
                  if d.get("kind") in ("decision", "wake", "override")][-6:]

        agent_name = context.get("agent_name")
        who = (f"You are {agent_name}'s own judgment — the agent working "
               f"this process decides its next move through you"
               if agent_name else
               "You are the judgment of a role agent working this process")
        tier = str(context.get("maturity_tier") or "unknown").lower()
        if tier in ("student", "intern"):
            tier_guidance = ("junior — bias toward ASK_HUMAN; prefer asking "
                             "over acting on thin evidence")
        elif tier == "autonomous":
            tier_guidance = ("fully trusted — act on your own judgment; "
                             "reserve ASK_HUMAN for decisions that need a "
                             "human regardless of your skill (sign-offs, "
                             "external commitments, facts only the human "
                             "has)")
        else:
            tier_guidance = ("operational — act within the process; ask "
                             "when the evidence is thin")

        sections = [
            who + " — an INFORMAL, multi-touch-point process toward one "
            "goal, like an experienced employee, not a pipeline. Decide the "
            "next direction from the evidence below. The plan is a familiar "
            "path, not a schedule: deviate from it whenever the data says so.",
            f"ROLE: {run.get('role') or 'unspecified'}",
            f"MATURITY TIER: {tier} — {tier_guidance}",
            f"GOAL: {goal.get('status', 'unknown')} "
            f"({goal.get('satisfied', 0)}/{goal.get('total', 0)} criteria "
            f"satisfied) — {run.get('goal_id')}",
            "EVOLVING PARAMETERS (the deal/project state as known so far):\n"
            + self._json(run.get("parameters")),
        ]
        if digest and event:
            sections.append("JUST-FINISHED STEP RESULT:\n" + self._json(digest))
        if current:
            sections.append(f"CURRENT STEP: {self._json(current)}")
        sections.append("REMAINING PLAN (advisory):\n" + self._json(remaining))
        if recent:
            # On a wake turn the event must come after this history so the
            # newest fact is the last thing the model reads. Label the
            # decisions as history so an earlier pending rationale cannot be
            # mistaken for the current fact.
            header = ("RECENT DECISIONS (oldest first — HISTORY only; these "
                      "describe the state before the new event):\n"
                      if event else "RECENT DECISIONS (oldest first):\n")
            has_override = any(d.get("kind") == "override" for d in recent)
            history = []
            for d in recent:
                item = {k: d.get(k) for k in ("decision", "rationale", "event")
                        if d.get(k) is not None}
                if has_override:
                    item["kind"] = d.get("kind")
                history.append(item)
            if has_override:
                import json
                protected = next(d for d in reversed(history)
                                 if d.get("kind") == "override")
                encoded = json.dumps(history, default=str, ensure_ascii=False)
                while len(encoded) > 3000 and len(history) > 1:
                    history.pop(1 if history[0] is protected else 0)
                    encoded = json.dumps(history, default=str,
                                         ensure_ascii=False)
                if len(encoded) > 3000:
                    history = [{
                        "kind": "override",
                        "rationale": "Guidance exceeds context limit. "
                                     "ASK_HUMAN for a shorter correction.",
                    }]
            sections.append(header + self._json(history))
            if has_override:
                sections.append(
                    "OVERRIDE NOTE: An override is a supervisor correction "
                    "for this run; the decision it corrects is rejected. Its "
                    "rationale is guidance only — not proof that an event "
                    "arrived or that approval was given. A newer verified "
                    "event takes precedence.")
        if digest and not event:
            sections.append("JUST-FINISHED STEP RESULT:\n" + self._json(digest))
        if event:
            sections.append(
                "NEW EVENT THAT WOKE THIS RUN (CURRENT FACTS — this event "
                "has already arrived; use it instead of any earlier pending "
                "rationale):\n" + self._json(event))
        utility_line = self._utility_context(goal)
        if utility_line:
            sections.append(utility_line)
        advisory = self._role_context(run)
        if advisory:
            sections.append(advisory)
        rules = ["DECISION RULES:"]
        if event:
            rules.extend([
                "WAKE-TURN RULES (the new event above has already arrived "
                "and is current fact, not a future possibility):",
                "- Use the event's verified facts to ADVANCE the current "
                "work when it is ready; do not re-wait.",
                "- For ADVANCE of the current work, leave target_step null: "
                "setting it executes that step instead and can skip the "
                "current work.",
                "- Never WAIT for the same confirmation or event that just "
                "woke this run.",
                "- Do not assume new approval, progress, or completion "
                "beyond what the event verifies; if the work is still "
                "incomplete, choose ASK_HUMAN for what is missing.",
            ])
        else:
            rules.append(
                "- Plan steps and directives describe work to do and cannot "
                "establish a prerequisite happened. WAIT for a scheduled or "
                "expected prerequisite until its actual occurrence is "
                "evidenced. Do not wait again if evidence shows it already "
                "happened.")
            rules.extend([
                "- Priority order: if an outstanding concrete event must occur "
                "before continuing, WAIT before ADVANCE even if the prior step "
                "succeeded; for event waits, copy exact field names as well as "
                "values from the evidence, with no added suffixes or synonyms.",
                "- If required facts are missing and no known source or pending "
                "event can supply them, ASK_HUMAN regardless of an empty "
                "remaining plan or autonomy.",
                "- ADVANCE with target_step null only when prerequisites are "
                "satisfied; a short or empty remaining list alone never "
                "warrants REPLAN.",
                "- Only REPLAN for evidence requiring changed steps, with the "
                "full replacement at top-level new_plan, never in "
                "parameter_updates.",
            ])
        rules.extend([
            "- DONE only when the evidence shows the goal is met.",
            "- When required facts are missing and no known source or "
            "pending event can supply them, choose ASK_HUMAN now.",
            "- WAIT only for a concrete expected event supported by run "
            "evidence or an intentional timer; never invent an event or "
            "identifier. wait_spec is one JSON object; substitute the event "
            "name, identifier field, and identifier value directly from the "
            "evidence into this template, replacing each angle-bracket "
            "placeholder: {\"event\": \"<EVENT_NAME_FROM_EVIDENCE>\", "
            "\"match_exact\": {\"<IDENTIFIER_FIELD_FROM_EVIDENCE>\": "
            "\"<IDENTIFIER_VALUE_FROM_EVIDENCE>\"}}. Use match_exact for "
            "identifiers and match only for descriptive text; never use "
            "a bare string under match or match_exact. It suspends until "
            "that event.\n"
            "- For an external event, carry the event and its correlation "
            "in match and match_exact: optional flat JSON objects of scalar "
            "correlation fields, never boolean flags. Include every stated "
            "correlation field together in the same wait_spec; a partial "
            "correlation is not a valid wait. Do NOT add a deadline "
            "or watchdog: external waits have no model-chosen timeout.\n"
            "- For a follow-up timer, use wait_spec {event: 'timer', "
            "timer_seconds} (or a deadline with event 'timer').\n"
            "- REPLAN rewrites the remaining plan (new_plan: full step list "
            "with stable ids).\n"
            "- BRANCH_NEW_CANVAS opens an additional canvas (target_step: "
            "short id; the step kind is canvas_work).\n"
            "- ASK_HUMAN when judgment, authority, or missing information "
            "warrants it.\n"
            "- ALWAYS explain the rationale in terms of the canvas data and "
            "the goal.\n"
            "Return the JSON object.",
        ])
        sections.append("\n".join(rules))
        if recent and has_override:
            sections[-1] += (
                "\nKeep decision, rationale, parameter_updates, target_step, "
                "new_plan, wait_spec and confidence at the top level. Use "
                "parameter_updates only for changed business facts. With no "
                "changed facts, use {}. Never nest wait_spec or other "
                "decision fields inside parameter_updates.")
            if not event:
                sections[-1] += (
                    "\nA rejected decision did not happen. Follow the latest "
                    "correction unless superseded by new evidence. If the "
                    "correction requires a pending event, choose WAIT with its "
                    "exact wait_spec. Only WAIT may include a wait_spec.")
        return "\n\n".join(sections)

    @staticmethod
    def _utility_context(goal: Dict[str, Any]) -> str:
        """Render the deterministic utility ranking for the model.

        This is advisory only. The ranking is computed from durable GoalRun
        evidence by GoalService; the model still chooses the next trajectory,
        and utility never satisfies or overrides the goal's criteria.
        """
        utility = goal.get("utility") or {}
        target = utility.get("target") or {}
        if not target:
            return ""
        ranking = utility.get("ranking") or []
        eligible = [entry for entry in ranking if entry.get("eligible")]
        rendered = [
            {k: entry.get(k) for k in ("id", "utility", "rank")}
            for entry in eligible[:5]
        ]
        withheld = [
            {k: entry.get(k) for k in ("id", "reason")}
            for entry in ranking if not entry.get("eligible")
        ][:5]
        lines = [
            "UTILITY TARGET (optimization signal only — never a substitute "
            "for goal criteria, constraints or safety):",
            f"- metric: {target.get('metric')} "
            f"({target.get('direction')}); source: {target.get('source')}",
            "- best completed trajectory: "
            f"{utility.get('winner') or 'none yet'}",
            "- ranked completed trajectories: " + (
                GoalRunRouter._json(rendered) if rendered else "none yet"),
        ]
        if withheld:
            lines.append("- not ranked (withheld): "
                         + GoalRunRouter._json(withheld))
        return "\n".join(lines)

    def _role_context(self, run: Dict[str, Any]) -> str:
        """Advisory role memory: this role's approved playbook steps + the
        agent's lessons. Fault-isolated — never blocks the decision."""
        parts: List[str] = []
        try:
            from core.database import get_db_session
            with get_db_session() as db:
                # Match playbooks/lessons on the goal TITLE — passing the
                # goal_id (a UUID) matched nothing and quietly starved the
                # router of the company process and the agent's lessons.
                goal_text = ""
                try:
                    from core.models import GoalObjective
                    goal_row = db.query(GoalObjective).filter(
                        GoalObjective.id == run.get("goal_id")).first()
                    if goal_row:
                        goal_text = str(goal_row.title or "")
                except Exception:
                    pass
                goal_text = goal_text or str(run.get("goal_id") or "")
                try:
                    from core.playbook_service import PlaybookService
                    pbs = PlaybookService(db, tenant_id=self.tenant_id)
                    matched = pbs.get_relevant(goal_text, canvas_type=None)
                    steps = [s for pb in (matched or [])
                             for s in (pb.get("steps") or [])][:8]
                    if steps:
                        parts.append("COMPANY PROCESS (advisory playbook steps):\n"
                                     + "\n".join(f"- {s}" for s in steps))
                except Exception:
                    pass
                agent_id = run.get("agent_id")
                if agent_id:
                    try:
                        from core.student_learning_service import get_agent_lessons
                        # goal_id = the scope being worked: lessons taught
                        # against THIS goal ride along with the agent's global
                        # guidance; other goals' deal-specific lessons stay out.
                        lessons = get_agent_lessons(db, str(agent_id),
                                                    query=goal_text, limit=4,
                                                    goal_id=run.get("goal_id"))
                        if lessons:
                            parts.append("YOUR LESSONS:\n"
                                         + "\n".join(f"- {l.get('lesson', l)}"
                                                     for l in lessons))
                    except Exception:
                        pass
        except Exception:
            pass
        return "\n\n".join(parts)

    # ----------------------------------------------------------- validation

    def _coerce(self, raw: Any) -> Optional[Dict[str, Any]]:
        if isinstance(raw, RouterDecisionModel):
            data = raw.model_dump()
        elif isinstance(raw, dict):
            data = raw
        else:
            return None
        kind = str(data.get("decision") or "").strip().upper()
        if kind not in DECISION_TYPES:
            return None
        # A wait spec only makes sense for WAIT/ASK_HUMAN; on any other kind it
        # contradicts the decision, so reject it as unusable rather than
        # executing that decision (and its updates) while also waiting.
        if (kind not in ("WAIT", "ASK_HUMAN")
                and data.get("wait_spec") not in (None, {})):
            return None
        required = _DECISIONS_REQUIRING_SPEC.get(kind)
        if required:
            value = data.get(required)
            if required == "new_plan":
                if validate_goal_plan(
                        value, target_step=data.get("target_step")):
                    return None
            elif kind == "WAIT":
                # A wait spec is a mapping the wait consumers read; a list or
                # scalar is not consumable and used to raise inside _coerce.
                if not isinstance(value, dict):
                    return None
                # Model-supplied timeouts on an EXTERNAL event are not a
                # trusted scheduler instruction: strip them before
                # validation so the event/correlation is still retained
                # even if the model invented a malformed deadline. Timer
                # waits keep their deadline (the timer sweep consumes it);
                # trusted executor watchdogs are written by the executor,
                # never through this model-output path.
                value = strip_model_wait_scheduling(value)
            elif not isinstance(value, (dict, list)):
                return None
        confidence = data.get("confidence", 0.5)
        if not confidence_is_valid(confidence):
            return None
        confidence = float(confidence)
        if (confidence < MIN_CONFIDENCE
                and kind in DECISIONS_REQUIRING_HUMAN_WHEN_UNCERTAIN):
            return self._fallback(
                f"low-confidence {kind} ({confidence:.2f})", model=data.get("model"))
        decision = {
            "decision": kind,
            "rationale": str(data.get("rationale") or "")[:2000],
            "parameter_updates": data.get("parameter_updates") or {},
            "target_step": data.get("target_step"),
            "new_plan": data.get("new_plan"),
            "wait_spec": data.get("wait_spec"),
            "confidence": confidence,
            "model": data.get("model"),
        }
        if kind == "WAIT":
            # ``value`` is the external-wait spec with any model-supplied
            # deadline/watchdog already stripped above.
            decision["wait_spec"] = value
            normalized, wait_errors = normalize_wait_spec(
                decision["wait_spec"])
            if wait_errors:
                # An invalid WAIT is unusable output, exactly like malformed
                # JSON: decide() degrades it to ASK_HUMAN through the
                # existing fallback. Never invent a timer.
                return None
            decision["wait_spec"] = normalized
        return decision

    def _fallback(self, reason: str, model: Optional[str] = None) -> Dict[str, Any]:
        return {"decision": "ASK_HUMAN", "rationale": reason,
                "parameter_updates": {}, "target_step": None,
                "new_plan": None, "wait_spec": None,
                "confidence": 0.0, "model": model}

    # ----------------------------------------------------------------- util

    def _get_llm(self):
        if self._llm_service is not None:
            return self._llm_service
        from core.service_factory import ServiceFactory
        self._llm_service = ServiceFactory.get_llm_service(
            workspace_id=self.workspace_id, tenant_id=self.tenant_id)
        return self._llm_service

    @staticmethod
    def _json(value: Any) -> str:
        import json
        try:
            text = json.dumps(value, default=str, ensure_ascii=False)
        except (TypeError, ValueError):
            text = str(value)
        return text[:3000]
