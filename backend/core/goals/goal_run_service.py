"""GoalRunService — the durable, self-steering goal run
(docs/architecture/GOAL_RUN_ORCHESTRATION.md §3.1-§3.5, §3.7).

A GoalRun is a long-lived, event-resumable execution of a role-bound goal.
After every step boundary (canvas done-signal, action result, event wake)
the service asks the router (goal_run_router.py) for one structured
decision — ADVANCE / REVISE_CURRENT / BRANCH_NEW_CANVAS / SKIP / REPLAN /
WAIT / ASK_HUMAN / DONE — persists it with its rationale in the
append-only decision log, mutates the run parameters, and executes the
choice through the executor registry (goal_run_executors.py).

Design constraints honored here:
- Durable state, not in-memory graphs: every decision and parameter
  mutation is a persisted row column; the run survives restarts.
- The router NEVER executes anything itself; the loop does, behind the
  same governance/HITL gates the rest of the repo uses.
- Guardrails (§3.5): replan budget, replan-magnitude HITL gate, stuck
  detector, DONE verification against goal criteria (never trusted).
- Training mode (§3.7B): EVERY router decision becomes an automatic HITL
  checkpoint before it executes; overrides flow to the correction
  machinery via goal_run_learning (fault-isolated).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.goals.goal_plan_validation import (
    normalize_step_kind,
    normalize_wait_spec,
    strip_model_wait_scheduling,
    validate_assignment_projection,
    validate_goal_plan,
    validate_replan_decision,
)

logger = logging.getLogger(__name__)

GOAL_RUN_STATUSES = (
    "planning", "active", "waiting", "paused_hitl",
    "achieved", "failed", "cancelled",
)

# Guarded transition table (mirrors GOAL_TRANSITIONS in goal_service.py).
GOAL_RUN_TRANSITIONS: Dict[str, set] = {
    "planning":   {"active", "cancelled"},
    "active":     {"waiting", "paused_hitl", "achieved", "failed", "cancelled"},
    "waiting":    {"active", "paused_hitl", "failed", "cancelled"},
    "paused_hitl": {"active", "waiting", "failed", "cancelled"},
    "achieved":   set(),   # terminal
    "failed":     set(),   # terminal
    "cancelled":  set(),   # terminal
}

SUPERVISION_MODES = ("training", "shadow", "autonomous")

# Tier WAIT ceilings (§8.6 resolution): how far into the future a router
# WAIT deadline may reach before it needs human approval. Supervisors can
# override per run via parameters["wait_ceiling_days"]. Deliberately in the
# gate table, NOT the BPE genome — self-evolving wait limits would be
# unsupervised drift.
DEFAULT_WAIT_CEILING_DAYS = {"training": 3, "shadow": 14, "autonomous": 30}

DECISION_TYPES = (
    "ADVANCE", "REVISE_CURRENT", "BRANCH_NEW_CANVAS", "SKIP",
    "REPLAN", "WAIT", "ASK_HUMAN", "DONE",
)

# Guardrail defaults (§3.5) — overridable per run via parameters.
DEFAULT_REPLAN_BUDGET = 5
STUCK_DECISION_WINDOW = 3
REPLAN_MAGNITUDE_THRESHOLD = 0.5  # dropping more than half the remaining plan


class GoalRunTransitionError(ValueError):
    """Raised on an illegal goal-run status transition."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso() -> str:
    return _utcnow().isoformat()


class GoalRunService:
    """Lifecycle, wait bookkeeping, and the router-driven decision loop."""

    def __init__(self, workspace_id: str = "default", tenant_id: str = "default",
                 session_factory=None):
        self.workspace_id = workspace_id or "default"
        self.tenant_id = tenant_id or "default"
        self._session_factory = session_factory

    def _sessions(self):
        if self._session_factory is not None:
            return self._session_factory
        from core.database import get_db_session
        return get_db_session

    # ------------------------------------------------------------------ CRUD

    def scoped_assignment_agent(self, session, agent_id: Optional[str]) -> Optional[str]:
        if agent_id is None:
            return None
        from core.models import AgentRegistry

        bound_id = session.query(AgentRegistry.id).filter_by(
            id=agent_id, tenant_id=self.tenant_id, workspace_id=self.workspace_id,
        ).scalar()
        if bound_id is None:
            raise ValueError("Assignment agent is no longer in scope")
        return bound_id

    def create_run(
        self,
        goal_id: str,
        agent_id: Optional[str] = None,
        role: Optional[str] = None,
        supervision_mode: str = "shadow",
        plan: Optional[List[Dict[str, Any]]] = None,
        parameters: Optional[Dict[str, Any]] = None,
        created_by: Optional[str] = None,
        *,
        assignment_agent_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from core.models import GoalObjective, GoalRun
        if supervision_mode not in SUPERVISION_MODES:
            raise ValueError(
                f"supervision_mode must be one of {SUPERVISION_MODES}")
        if plan:
            # A caller-supplied task_lifecycle marker is not ownership. At
            # create time an operation-only list is accepted as an inert
            # projection (native execution refuses it); a mixed list is an
            # ordinary goal plan and cannot smuggle projection steps in.
            projection_plan = all(
                normalize_step_kind(step) == "operation"
                for step in plan if isinstance(step, dict))
            if projection_plan:
                errors = validate_assignment_projection(plan)
            else:
                errors = validate_goal_plan(
                    plan, require_non_empty=True)
            if errors:
                raise ValueError(
                    "invalid goal plan: " + "; ".join(errors))
        with self._sessions()() as session:
            goal = session.query(GoalObjective).filter(
                GoalObjective.id == goal_id).first()
            if not goal:
                raise ValueError(f"goal {goal_id} not found")
            run = GoalRun(
                tenant_id=self.tenant_id,
                workspace_id=self.workspace_id,
                goal_id=goal_id,
                agent_id=(self.scoped_assignment_agent(session, assignment_agent_id)
                          if assignment_agent_id is not None else agent_id),
                role=role,
                status="planning",
                supervision_mode=supervision_mode,
                plan=list(plan or []),
                parameters=dict(parameters or {}),
                decision_log=[],
                created_by=created_by,
            )
            if run.plan:
                run.cursor = run.plan[0].get("id")
            session.add(run)
            session.commit()
            session.refresh(run)
            return self._to_dict(run)

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Read one run — SCOPED to the service's workspace (same filter as
        list_runs). The service is constructed workspace-bound by every
        surface (routes bind it to the requester's workspace, events to the
        event's workspace); a run id from another workspace reads as absent,
        so a cross-workspace id is not a read oracle for decision logs and
        parameters (IDOR fix 2026-09-13)."""
        from core.models import GoalRun
        with self._sessions()() as session:
            run = session.query(GoalRun).filter(
                GoalRun.id == run_id,
                GoalRun.workspace_id == self.workspace_id).first()
            return self._to_dict(run) if run else None

    def list_runs(self, goal_id: Optional[str] = None,
                  agent_id: Optional[str] = None,
                  role: Optional[str] = None,
                  status: Optional[str] = None,
                  include_terminal: bool = True,
                  limit: int = 200) -> List[Dict[str, Any]]:
        from core.models import GoalRun
        with self._sessions()() as session:
            q = session.query(GoalRun).filter(
                GoalRun.workspace_id == self.workspace_id)
            if goal_id:
                q = q.filter(GoalRun.goal_id == goal_id)
            if agent_id:
                q = q.filter(GoalRun.agent_id == agent_id)
            if role:
                q = q.filter(GoalRun.role == role)
            if status:
                q = q.filter(GoalRun.status == status)
            elif not include_terminal:
                q = q.filter(GoalRun.status.notin_(
                    ("achieved", "failed", "cancelled")))
            rows = q.order_by(GoalRun.created_at.desc()).limit(limit).all()
            return [self._to_dict(r) for r in rows]

    def _load(self, session, run_id: str):
        """Load a run row for mutation — workspace-scoped like get_run, so
        every write path (transition/set_wait/patch/…) through a
        workspace-bound service can only touch this workspace's runs."""
        from core.models import GoalRun
        return session.query(GoalRun).filter(
            GoalRun.id == run_id,
            GoalRun.workspace_id == self.workspace_id).first()

    @staticmethod
    def _bump_material(run) -> None:
        """Advance the monotonic revision after any binding-material write."""
        run.material_revision = int(run.material_revision or 0) + 1

    # ------------------------------------------------------------ surfaces

    def set_supervision_mode(self, run_id: str, mode: str) -> Dict[str, Any]:
        """Explicit supervisor act (§3.7B — promotion is earned and applied
        per run, never an automatic toggle)."""
        from core.models import GoalRun
        if mode not in SUPERVISION_MODES:
            raise ValueError(f"supervision_mode must be one of {SUPERVISION_MODES}")
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run:
                raise ValueError(f"goal run {run_id} not found")
            run.supervision_mode = mode
            self._bump_material(run)
            session.commit()
            session.refresh(run)
            return self._to_dict(run)

    def interrupt_stalled(self, run_id: str, reason: str) -> Optional[Dict[str, Any]]:
        """Maintenance-sweep act (2026-09-13): a run stuck ACTIVE with no
        row progress is interrupted — ``paused_hitl`` + an honest pending
        ASK_HUMAN decision the supervisor resolves through the normal
        resume flow (approve → active again, reject → guidance becomes the
        correction). Never cancels: the state is surfaced, the human
        decides. No-op unless the run is currently active."""
        from core.goals.goal_run_binding import install_pending_decision
        from core.models import GoalRun
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run or run.status != "active":
                return None
            run.status = "paused_hitl"
            self._bump_material(run)
            pending = install_pending_decision(run, {
                "decision": "ASK_HUMAN",
                "rationale": (reason or "run stalled")[:2000],
            })
            run.pending_decision = pending
            # install_pending_decision computes and returns the exact next
            # generation; persist the same value so the review binding and
            # the resume CAS agree on it.
            run.human_interventions = pending["decision_generation"]
            log = list(run.decision_log or [])
            log.append({"ts": _iso(), "kind": "stalled_interrupted",
                        "rationale": (reason or "run stalled")[:2000]})
            run.decision_log = log
            session.commit()
            session.refresh(run)
            return self._to_dict(run)

    def list_canvases(self, run_id: str) -> List[Dict[str, Any]]:
        """The run's touch-point canvases (goal-grouped gallery, §5)."""
        from core.models import Canvas
        with self._sessions()() as session:
            rows = session.query(Canvas).filter(
                Canvas.goal_run_id == run_id).order_by(
                Canvas.created_at.asc()).all()
            return [{"id": c.id, "name": c.name, "canvas_type": c.canvas_type,
                     "step_id": c.goal_run_step_id,
                     "created_at": c.created_at.isoformat() if c.created_at else None}
                    for c in rows]

    def latest_canvas_for_step(self, run_id: str,
                               step_id: Optional[str]) -> Optional[str]:
        """The canvas a plan step already produced — REVISE_CURRENT reworks
        THIS canvas instead of opening a sibling (§3.2 semantics)."""
        if not step_id:
            return None
        from core.models import Canvas
        with self._sessions()() as session:
            row = session.query(Canvas).filter(
                Canvas.goal_run_id == run_id,
                Canvas.goal_run_step_id == step_id).order_by(
                Canvas.created_at.desc()).first()
            return row.id if row else None

    def rewind_to_work_before(self, run_id: str, step_id: Optional[str]) -> None:
        """Checkpoint REJECTED: point the cursor back at the nearest real
        work step before the checkpoint, so the router's next decision can
        target actual work (revise the quote) instead of re-requesting the
        same approval."""
        run = self.get_run(run_id)
        plan = run.get("plan") or []
        ids = [s.get("id") for s in plan]
        if step_id not in ids:
            return
        idx = ids.index(step_id)
        for j in range(idx - 1, -1, -1):
            step = plan[j]
            if step.get("kind") != "human_checkpoint" and not step.get("done"):
                self._set_cursor(run_id, step["id"])
                return

    # -------------------------------------------------------- state machine

    def transition(self, run_id: str, new_status: str) -> Dict[str, Any]:
        from core.models import GoalRun
        new_status = (new_status or "").strip().lower()
        if new_status not in GOAL_RUN_STATUSES:
            raise GoalRunTransitionError(f"unknown status '{new_status}'")
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run:
                raise GoalRunTransitionError(f"goal run {run_id} not found")
            allowed = GOAL_RUN_TRANSITIONS.get(run.status, set())
            if new_status not in allowed:
                raise GoalRunTransitionError(
                    f"illegal transition {run.status} -> {new_status} "
                    f"(allowed: {sorted(allowed) or 'none — terminal'})")
            run.status = new_status
            if new_status in ("achieved", "failed", "cancelled"):
                # A terminal run has no active obligation. Keep the historical
                # wait on the assignment/task record and decision log; only the
                # run's live waiting projection is cleared. Without this, a
                # cancelled run stays publicly "waiting for input" forever.
                run.waiting_on = None
            self._bump_material(run)
            session.commit()
            session.refresh(run)
            result = self._to_dict(run)
            if new_status in ("achieved", "failed", "cancelled"):
                self._on_terminal(result)
            return result

    def _on_terminal(self, run: Dict[str, Any]) -> None:
        """Nothing-silent (§6): terminal outcomes notify the run's creator
        and record the outcome into the learning loop (experience on
        achieve, critique on failure). Fire-and-forget, fault-isolated."""
        try:
            from core.goals.goal_run_notifications import (
                notify_run_event, schedule_notification)
            kind = "achieved" if run["status"] == "achieved" else "stopped"
            schedule_notification(notify_run_event(kind, run))
        except Exception as exc:
            logger.warning(f"goal run {run.get('id')}: terminal notification "
                           f"failed: {exc}")
        if run["status"] in ("achieved", "failed"):
            # Cancelled ≠ a judgment failure — no critique noise.
            try:
                from core.goals.goal_run_learning import record_run_outcome
                from core.goals.goal_run_notifications import schedule_notification
                schedule_notification(record_run_outcome(self, run, run["status"]))
            except Exception as exc:
                logger.warning(f"goal run {run.get('id')}: outcome recording "
                               f"failed: {exc}")
        # Marketplace feedback loop: a run worked by a MANAGED (installed)
        # agent is usage evidence for its listing — the seller's analytics
        # and the buyer's ratings ride on verified outcomes, not reviews
        # alone. Fault-isolated like every terminal hook.
        try:
            agent_id = run.get("agent_id")
            if agent_id:
                from core.models import AgentRegistry
                with self._sessions()() as session:
                    agent = session.query(AgentRegistry).filter(
                        AgentRegistry.id == agent_id).first()
                    cfg = (agent.configuration or {}) if agent else {}
                if cfg.get("marketplace_managed") and cfg.get("template_id"):
                    from core.marketplace_usage_tracker import (
                        MarketplaceUsageTracker,
                    )
                    MarketplaceUsageTracker.track_usage(
                        item_type="agent",
                        item_id=str(cfg["template_id"]),
                        success=run["status"] == "achieved",
                    )
        except Exception as exc:
            logger.warning(f"goal run {run.get('id')}: marketplace usage "
                           f"report failed: {exc}")

    def activate(self, run_id: str) -> Dict[str, Any]:
        run = self.transition(run_id, "active")
        if not run["cursor"] and run["plan"]:
            self._set_cursor(run_id, run["plan"][0].get("id"))
            run = self.get_run(run_id)
        return run

    def cancel(self, run_id: str, reason: str = "") -> Dict[str, Any]:
        run = self.transition(run_id, "cancelled")
        self.append_decision(run_id, {
            "kind": "cancelled", "rationale": reason or "cancelled by user",
        })
        return run

    def _set_cursor(self, run_id: str, step_id: Optional[str]) -> None:
        from core.models import GoalRun
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if run:
                run.cursor = step_id
                self._bump_material(run)
                session.commit()

    # ------------------------------------------------------------- plan

    def set_plan(self, run_id: str, plan: List[Dict[str, Any]]) -> Dict[str, Any]:
        from core.models import GoalRun
        # Cheap structural refusal before any DB session. A projection-shaped
        # list is validated as a read model; a goal plan is validated as
        # executable vocabulary. Ownership is established below from the
        # trusted server-side association, never from caller parameters.
        projection_plan = bool(plan) and all(
            normalize_step_kind(step) == "operation"
            for step in plan if isinstance(step, dict))
        if projection_plan:
            pre_errors = validate_assignment_projection(plan)
        else:
            pre_errors = validate_goal_plan(plan, require_non_empty=True)
        if pre_errors:
            raise ValueError(
                "invalid goal plan: " + "; ".join(pre_errors))
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run:
                raise ValueError(f"goal run {run_id} not found")
            # Assignment/task runs store an inspection projection whose steps
            # are operation records, not goal-executor steps. Only a run with
            # the trusted task_created/assignment_attached association may
            # write that projection; ordinary goal plans and REPLANs, and
            # forged task_lifecycle markers, still face the executable
            # vocabulary.
            from core.goals.goal_run_ownership import is_assignment_owned
            if projection_plan and not is_assignment_owned(run):
                raise ValueError(
                    "invalid goal plan: an operation projection requires "
                    "trusted assignment ownership")
            if projection_plan:
                errors = validate_assignment_projection(plan)
            else:
                errors = validate_goal_plan(plan, require_non_empty=True)
            if errors:
                raise ValueError(
                    "invalid goal plan: " + "; ".join(errors))
            run.plan = list(plan or [])
            if run.status == "planning" and run.plan:
                run.cursor = run.plan[0].get("id")
            self._bump_material(run)
            session.commit()
            session.refresh(run)
            return self._to_dict(run)

    # -------------------------------------------------- parameters / log

    @staticmethod
    def _merge_parameters(parameters: Optional[Dict[str, Any]],
                          updates: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Top-level merge with one nested level for dict values.

        Shared by the immediate automatic patch and the approved replay of a
        held decision's proposal, so both paths keep the same semantics.
        """
        merged = dict(parameters or {})
        for key, value in (updates or {}).items():
            if (isinstance(value, dict) and isinstance(merged.get(key), dict)):
                merged[key] = {**merged[key], **value}
            else:
                merged[key] = value
        return merged

    def patch_parameters(self, run_id: str,
                         updates: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Mutational state update (§3.1): top-level merge, one nested level
        for dicts. Held decisions keep their updates on the pending decision
        and land here only after approval."""
        from core.models import GoalRun
        if not updates:
            return self.get_run(run_id) or {}
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run:
                raise ValueError(f"goal run {run_id} not found")
            run.parameters = self._merge_parameters(run.parameters, updates)
            self._bump_material(run)
            session.commit()
            session.refresh(run)
            return self._to_dict(run)

    def _apply_decision_parameters(self, run_id: str,
                                   decision: Dict[str, Any]) -> None:
        """Apply an authorized automatic late proposal exactly once.

        WAIT/REPLAN/DONE proposals are not merged in advance() because a
        late guard may still hold them. This helper applies the merge only
        after execute_decision has authorized that path, and appends the
        applied diff so the log distinguishes it from the proposed diff
        recorded on the decision entry. An approved replay already applied
        its bound outer proposal in the resume CAS, so it is skipped here.
        """
        if decision.get("human_approved"):
            return
        updates = decision.get("parameter_updates")
        if not isinstance(updates, dict) or not updates:
            return
        self.patch_parameters(run_id, updates)
        self.append_decision(run_id, {
            "kind": "parameters_applied",
            "decision": decision.get("decision"),
            "parameter_diff": updates,
        })

    def append_decision(self, run_id: str, entry: Dict[str, Any]) -> None:
        """Append-only decision log (§3.1) — the informal process made
        visible and auditable. Never raises into the caller's flow."""
        from core.models import GoalRun
        try:
            with self._sessions()() as session:
                run = self._load(session, run_id)
                if not run:
                    return
                log = list(run.decision_log or [])
                record = {"ts": _iso(), **entry}
                log.append(record)
                run.decision_log = log
                session.commit()
        except Exception as exc:  # fault-isolated by design
            logger.warning(f"goal run {run_id}: decision log append failed: {exc}")

    def get_decisions(self, run_id: str) -> List[Dict[str, Any]]:
        run = self.get_run(run_id)
        return list(run["decision_log"]) if run else []

    def complete_checkpoint(self, run_id: str, step_id: Optional[str] = None) -> None:
        """A resolved checkpoint counts as an executed step; on approval the
        step is marked done in the persisted plan and the cursor moves past
        it, so the next advance() can't re-create the same checkpoint
        (rejections leave the cursor — the router sees the rejection event
        and re-decides the guarded work)."""
        from core.models import GoalRun
        self._count_step(run_id, "human_checkpoint")
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if run:
                # Rebuild the dicts — in-place mutation of JSON column
                # members is NOT detected by SQLAlchemy (same trap
                # journal_standing_lesson documents).
                plan = [dict(s) for s in (run.plan or [])]
                for step in plan:
                    if step.get("id") == (step_id or run.cursor):
                        step["done"] = True
                run.plan = plan
                self._bump_material(run)
                session.commit()
        self._advance_cursor(run_id, {})

    def _checkpoint_claim_snapshot(
        self, session, run_id: str, hitl_id: str,
    ):
        """Load the run/HITL pair used by the checkpoint claim.

        Kept as a named seam so race controls can interleave a peer action
        after the snapshot and prove the conditional claim refuses without
        effects. Production callers use it directly.
        """
        from core.models import HITLAction
        run = self._load(session, run_id)
        hitl = session.query(HITLAction).filter(
            HITLAction.id == str(hitl_id)).first()
        return run, hitl

    def claim_checkpoint_resolution(
        self, *, run_id: str, hitl_id: str, approved: bool,
        reviewer: Optional[str] = None, guidance: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Atomically claim one EXACT human checkpoint resolution.

        The checkpoint row, the run's current wait, and the cursor are one
        material contract. A stale/cancelled/wrong/replayed request must not
        mark the HITL row, clear a wait, move the plan/cursor, append a
        decision, or invoke the decision loop. The HITL claim and the run
        wake/plan update share one transaction and are defended by
        conditional updates on the loaded material revision/status, so a
        peer resolve or cancel either wins wholly or loses without effects.

        The caller owns workspace access checks for READ purposes and
        invokes ``advance`` only after a ``verified`` result. Reviewer
        authority is part of this claim, not a caller courtesy: the current
        active reviewer must be in the run's exact canonical scope and be
        the owner or a supervisor, and a peer deactivation/move between the
        authority read and the write makes the fresh-actor fence miss (409
        AUTHORITY_CHANGED). Every checkpoint surface (goal-run route,
        approvals aliases, HITL bridge and InterventionService/governance)
        therefore has the same gate.
        """
        from core.models import GoalRun, HITLAction, HITLActionStatus

        def refused(http_status: int, code: str, message: str) -> Dict[str, Any]:
            return {
                "status": "refused",
                "http_status": int(http_status),
                "error_code": code,
                "message": message,
                "resumed": False,
            }

        with self._sessions()() as session:
            run, hitl = self._checkpoint_claim_snapshot(
                session, run_id, hitl_id)
            if run is None:
                return refused(404, "NOT_FOUND", f"GoalRun not found: {run_id}")
            if hitl is None or str(hitl.action_type or "") != "goal_run_checkpoint":
                return refused(
                    404, "CHECKPOINT_NOT_FOUND",
                    "This checkpoint does not belong to the current run.")

            from core.goal_run_decision_service import (
                claim_fresh_reviewer,
                resolve_checkpoint_reviewer,
            )

            authority = resolve_checkpoint_reviewer(
                session, reviewer=reviewer, run=run, action=hitl)
            if not authority.get("ok"):
                return refused(
                    int(authority.get("http_status") or 403),
                    str(authority.get("error_code") or "AUTHORITY_REQUIRED"),
                    str(authority.get("message") or "Decision refused."),
                )

            params = dict(hitl.params or {})
            if str(params.get("run_id") or "") != str(run.id):
                return refused(
                    404, "CHECKPOINT_NOT_FOUND",
                    "This checkpoint does not belong to the current run.")
            if str(hitl.status or "") != HITLActionStatus.PENDING.value:
                return refused(
                    409, "CHECKPOINT_ALREADY_RESOLVED",
                    f"checkpoint already {hitl.status}")

            run_ws = str(run.workspace_id or "")
            hitl_ws = str(hitl.workspace_id or "")
            from core.goal_run_decision_service import canonical_scope_id

            if (
                canonical_scope_id(hitl_ws)
                != canonical_scope_id(run_ws)
            ):
                return refused(
                    409, "CHECKPOINT_STALE",
                    "This checkpoint is outside the run's scope; refresh the run.")
            hitl_tenant = str(hitl.tenant_id or "")
            run_tenant = str(run.tenant_id or "")
            if (
                canonical_scope_id(hitl_tenant)
                != canonical_scope_id(run_tenant)
            ):
                return refused(
                    409, "CHECKPOINT_STALE",
                    "This checkpoint is outside the run's tenant; refresh the run.")

            # The checkpoint is current only when the run is waiting on THIS
            # hitl_id and that HITL row names a live plan step. The persisted
            # wait match is authoritative; cursor equality is not required
            # because a REPLAN can leave the cursor on an older step while a
            # legitimate checkpoint step is created. The conditional GoalRun
            # update below also binds material_revision.
            step_id = str(params.get("step_id") or "")
            plan_steps = [
                s for s in (run.plan or [])
                if isinstance(s, dict) and str(s.get("id") or "") == step_id
            ]
            spec = run.waiting_on if isinstance(run.waiting_on, dict) else {}
            match = spec.get("match") if isinstance(spec.get("match"), dict) else {}
            if (
                str(run.status or "") != "waiting"
                or str(spec.get("event") or "") != "human_checkpoint"
                or str(match.get("hitl_id") or "") != str(hitl.id)
                or not step_id
                or not plan_steps
                or str(plan_steps[0].get("kind") or "").strip().lower()
                    != "human_checkpoint"
                or bool(plan_steps[0].get("done"))
            ):
                return refused(
                    409, "CHECKPOINT_STALE",
                    "This checkpoint is no longer the run's current wait. "
                    "Refresh the run before deciding.")

            prior_revision = int(run.material_revision or 0)
            plan = [dict(s) for s in (run.plan or [])]
            ids = [s.get("id") for s in plan]
            cursor = run.cursor
            steps_executed = int(run.steps_executed or 0)
            if approved:
                for step in plan:
                    if step.get("id") == step_id:
                        step["done"] = True
                steps_executed += 1
                # complete_checkpoint's cursor move, applied in this same
                # transaction instead of a second committed write.
                if cursor in ids:
                    idx = ids.index(cursor)
                    if idx + 1 < len(plan):
                        cursor = plan[idx + 1].get("id")
            else:
                # rewind_to_work_before, applied in this same transaction.
                if step_id in ids:
                    idx = ids.index(step_id)
                    for j in range(idx - 1, -1, -1):
                        candidate = plan[j]
                        if (candidate.get("kind") != "human_checkpoint"
                                and not candidate.get("done")):
                            cursor = candidate.get("id")
                            break

            log = list(run.decision_log or [])
            log.append({
                "ts": _iso(),
                "kind": "wake",
                "event_id": "",
                "event": {
                    "event": "human_checkpoint",
                    "approved": bool(approved),
                    "summary": guidance or (
                        "checkpoint approved" if approved
                        else "checkpoint rejected"),
                },
                "matched_by": "match:hitl_id",
            })
            result_revision = prior_revision + 1
            new_status = (HITLActionStatus.APPROVED.value if approved
                          else HITLActionStatus.REJECTED.value)

            # Fresh-actor fence in the SAME transaction as the effect: a peer
            # revoke/role/tenant/workspace move after the authority read makes
            # this conditional update miss, so no HITL/wake write happens.
            if not claim_fresh_reviewer(session, authority):
                session.rollback()
                return refused(
                    409, "AUTHORITY_CHANGED",
                    "The reviewer's authority changed; refresh and retry.")

            # One transaction: claim the pending HITL row first, then wake the
            # exact waiting run. A rowcount miss rolls both back, so a peer
            # cancel/resolve cannot leave an approved HITL with no resume.
            hitl_claimed = session.query(HITLAction).filter(
                HITLAction.id == str(hitl.id),
                HITLAction.action_type == "goal_run_checkpoint",
                HITLAction.status == HITLActionStatus.PENDING.value,
            ).update({
                HITLAction.status: new_status,
                HITLAction.reviewed_by: authority["id"],
                HITLAction.reviewed_at: datetime.now(timezone.utc),
                HITLAction.user_feedback: guidance,
            }, synchronize_session=False)
            if hitl_claimed != 1:
                session.rollback()
                return refused(
                    409, "CHECKPOINT_ALREADY_RESOLVED",
                    "This checkpoint was already decided. Refresh the run.")

            run_claimed = session.query(GoalRun).filter(
                GoalRun.id == str(run.id),
                GoalRun.workspace_id == str(run.workspace_id),
                GoalRun.status == "waiting",
                GoalRun.material_revision == prior_revision,
                GoalRun.waiting_on.isnot(None),
            ).update({
                GoalRun.status: "active",
                GoalRun.waiting_on: None,
                GoalRun.plan: plan,
                GoalRun.cursor: cursor,
                GoalRun.steps_executed: steps_executed,
                GoalRun.decision_log: log,
                GoalRun.material_revision: result_revision,
            }, synchronize_session=False)
            if run_claimed != 1:
                session.rollback()
                return refused(
                    409, "CHECKPOINT_STALE",
                    "This checkpoint is no longer the run's current wait. "
                    "Refresh the run before deciding.")

            session.commit()
            session.expire_all()
            fresh = session.query(GoalRun).filter(
                GoalRun.id == str(run.id),
                GoalRun.workspace_id == str(run.workspace_id),
            ).first()
            return {
                "status": "verified",
                "http_status": 200,
                "resumed": True,
                "run": self._to_dict(fresh) if fresh is not None else None,
                "checkpoint": {
                    "id": str(hitl.id),
                    "status": new_status,
                },
            }

    # ------------------------------------------------------------ waits

    @staticmethod
    def _planned_wait_index(run, planned_wait_id, spec):
        if not planned_wait_id:
            return None
        plan = run.plan or []
        index = next((i for i, s in enumerate(plan) if isinstance(s, dict)
                      and s.get("id") == planned_wait_id), None)
        if planned_wait_id != run.cursor or index is None:
            return None
        declared = plan[index].get("wait_spec")
        if not isinstance(declared, dict):
            return None
        event = str(declared.get("event") or "").strip().lower()
        required = declared.get("match_exact")
        if (str(plan[index].get("kind") or "").strip().lower() != "wait_for"
                or not event or event in ("timer", "any", "*", "human_checkpoint")
                or declared.get("watchdog") or declared.get("assignment_wait")
                or spec.get("watchdog") or spec.get("assignment_wait")
                or not isinstance(required, dict) or not required
                or str(spec.get("event") or "").strip().lower() != event):
            return None
        for name in ("match_exact", "match"):
            required, proposed = declared.get(name), spec.get(name)
            if not required:
                continue
            if not isinstance(required, dict) or not isinstance(proposed, dict):
                return None
            for key, value in required.items():
                if key not in proposed or str(proposed[key]) != str(value):
                    return None
        return index

    def set_wait(self, run_id: str, spec: Dict[str, Any], *,
                 planned_wait_id: Optional[str] = None) -> Dict[str, Any]:
        """Suspend the run until an event (§3.3): email reply, integration
        event, timer, or human input. The spec is consumed exactly once —
        by consume_wake()."""
        from core.models import GoalRun
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run:
                raise ValueError(f"goal run {run_id} not found")
            if run.status not in ("active", "waiting", "paused_hitl"):
                # waiting → waiting is legal: a wake arrives and the router
                # decides to wait again for something else (§3.3).
                raise GoalRunTransitionError(
                    f"cannot wait from status '{run.status}'")
            normalized, wait_errors = normalize_wait_spec(
                spec, require_consumable_deadline=False)
            if wait_errors:
                raise ValueError(
                    "invalid wait spec: " + "; ".join(wait_errors))
            spec = normalized
            spec.pop("_terminal_wait_id", None)

            plan = run.plan or []
            wait_index = self._planned_wait_index(
                run, planned_wait_id, spec)
            terminal_wait = (wait_index is not None
                             and wait_index == len(plan) - 1)
            if wait_index is not None and not terminal_wait:
                successor = plan[wait_index + 1]
                sid = successor.get("id") if isinstance(successor, dict) else None
                if sid not in (None, ""):
                    run.cursor = sid
            waiting_on = {**spec, "created_at": _iso()}
            if terminal_wait:
                waiting_on["_terminal_wait_id"] = planned_wait_id
            run.waiting_on = waiting_on
            run.status = "waiting"
            self._bump_material(run)
            session.commit()
            session.refresh(run)
            result = self._to_dict(run)
            # Nothing-silent (§6): the supervisor is told the run is asleep,
            # what it waits for, and that there is nothing to do — UNLESS
            # the wait is a human checkpoint (the checkpoint notification
            # covers it with action-needed guidance instead).
            if str(spec.get("event")) != "human_checkpoint":
                try:
                    from core.goals.goal_run_notifications import (
                        notify_run_event, schedule_notification)
                    schedule_notification(notify_run_event(
                        "waiting", result, deadline=spec.get("deadline"),
                        event_desc=spec.get("summary") or spec.get("event")))
                except Exception as exc:
                    logger.warning(f"goal run {run_id}: waiting notification "
                                   f"failed: {exc}")
            return result

    def consume_wake(self, run_id: str, event: Dict[str, Any]) -> Dict[str, Any]:
        """Try to wake a waiting run with an event. Consumed-once: the
        waiting_on spec is cleared on match; a non-matching event leaves
        the run asleep. Returns {consumed, matched_by, run}; a successfully
        consumed ordinary exact wait also returns the bounded ``wake_data``
        projection built from that exact consumed spec."""
        from core.models import GoalRun
        with self._sessions()() as session:
            run = self._load(session, run_id)
            if not run:
                return {"consumed": False, "reason": "run not found"}
            spec = run.waiting_on or {}
            if run.status != "waiting" or not spec:
                return {"consumed": False, "reason": f"run is {run.status}, not waiting"}
            matched_by = self._match_wait(spec, event or {})
            if not matched_by:
                return {"consumed": False, "reason": "event does not match wait spec"}
            plan = run.plan or []
            terminal_id = str(spec.get("_terminal_wait_id") or "") or None
            wait_index = self._planned_wait_index(run, terminal_id, spec)
            terminal_match = (terminal_id is not None
                              and wait_index is not None
                              and wait_index == len(plan) - 1)
            wake_entry = {
                "ts": _iso(), "kind": "wake",
                "event_id": str((event or {}).get("event_id") or ""),
                "event": {k: v for k, v in (event or {}).items()
                          if k in ("event", "from", "subject", "summary", "source",
                                   "correlation_id", "message_id", "thread_id")},
                "matched_by": matched_by}
            plan_update = None
            if terminal_match:
                wake_entry["step_id"] = terminal_id
                plan_update = [
                    dict(s) if isinstance(s, dict) else s for s in plan]
                plan_update[-1]["done"] = True
            log = list(run.decision_log or [])
            log.append(wake_entry)
            # Replacing a wait increments its material revision. Claim only
            # the revision matched above, including when both versions are
            # still waiting. A concurrent consumer or replacement wins.
            updates = {"waiting_on": None, "status": "active",
                       "decision_log": log,
                       "material_revision": GoalRun.material_revision + 1}
            if plan_update is not None:
                updates["plan"] = plan_update
            updated = session.query(GoalRun).filter(
                GoalRun.id == run_id,
                GoalRun.workspace_id == run.workspace_id,
                GoalRun.tenant_id == run.tenant_id,
                GoalRun.status == "waiting",
                GoalRun.material_revision == run.material_revision,
                GoalRun.waiting_on.isnot(None),
            ).update(
                updates,
                synchronize_session=False,
            )
            if updated != 1:
                session.rollback()
                return {"consumed": False, "reason": "wait changed or was already consumed"}
            session.commit()
            session.refresh(run)
            # Project from the EXACT spec that won the CAS, never from a
            # caller's possibly stale list_runs snapshot. Only ordinary exact
            # waits yield data; old callers (timer/watchdog/assignment) get
            # the same result shape as before.
            wake_data = None
            try:
                from core.goals.goal_run_events import _matched_wake_data
                wake_data = _matched_wake_data(spec, event or {})
            except Exception as exc:
                logger.warning(
                    f"goal run {run_id}: wake data projection failed: {exc}")
            result = {"consumed": True, "matched_by": matched_by,
                      "run": self._to_dict(run)}
            if wake_data is not None:
                result["wake_data"] = wake_data
            return result

    @staticmethod
    def _wait_field_text(value: Any) -> str:
        """Stringify an event field without discarding numeric zero.

        Missing, None, False, empty strings and empty containers stay
        non-values. Non-boolean numbers (including 0 and 0.0) keep the
        existing ``str()`` representation; every other value keeps the
        historical ``value or ""`` treatment.
        """
        if isinstance(value, bool):
            return str(value) if value else ""
        if isinstance(value, (int, float)):
            return str(value)
        return str(value or "")

    @staticmethod
    def _match_wait(spec: Dict[str, Any], event: Dict[str, Any]) -> Optional[str]:
        """Wait-spec matching (§3.4): event type must match; ``match`` fields
        (from/thread_id/keyword) are contained in the event payload.

        ``match_exact`` is the identity-safe form required for correlation
        ids, thread ids and message ids: the event value must equal the
        declared value exactly (case-sensitive) after both are stringified.
        Descriptive keywords may keep containment matching; identifiers may
        not, because "thread-1" must never wake "thread-10" or an unrelated
        message that merely quotes the id in its body.
        """
        want_event = str(spec.get("event") or "")
        got_event = str(event.get("event") or "")
        if want_event in ("any", "*") or got_event in ("any", "*"):
            base = True
        else:
            base = bool(want_event and got_event
                        and want_event.lower() == got_event.lower())
        if not base:
            return None
        constraints = spec.get("match") or {}
        for key, needle in constraints.items():
            hay = GoalRunService._wait_field_text(event.get(key))
            if not hay or str(needle).lower() not in hay.lower():
                return None
        exact = spec.get("match_exact") or {}
        for key, needle in exact.items():
            hay = GoalRunService._wait_field_text(event.get(key))
            if not hay or hay != str(needle):
                return None
        if not constraints and not exact:
            # Unconstrained waits match only a declared timer/event source.
            return got_event or "timer"
        keys = list(constraints.keys()) + list(exact.keys())
        return f"match:{','.join(keys)}"

    # ------------------------------------------------------- decision loop

    async def advance(self, run_id: str, step_digest: Optional[Dict[str, Any]] = None,
                      event: Optional[Dict[str, Any]] = None,
                      router=None, executors=None, *,
                      wake_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """One loop turn (§3.3): evaluate goal → guardrails → router →
        persist decision → (training/HITL: hold) → execute.

        ``wake_data`` is an ephemeral, already-bounded view of the event
        that consumed the wait. It is never persisted or put into a
        decision; it only rides this turn to the employee task.

        Fault-isolated at the boundaries the loop cannot control: goal
        evaluation and the router never crash the run; the executor result
        is the caller's contract.
        """
        run = self.get_run(run_id)
        if not run:
            return {"advanced": False, "reason": "run not found"}
        if run["status"] == "waiting" and not event:
            return {"advanced": False,
                    "reason": f"waiting on {run['waiting_on']}"}
        if run["status"] not in ("active", "waiting"):
            return {"advanced": False, "reason": f"run is {run['status']}"}
        if run.get("pending_decision"):
            # A wake flipped us active while a held decision still awaits
            # the supervisor — never execute around an unresolved hold.
            return {"advanced": False,
                    "reason": "held decision awaiting approval"}
        from core.goals.goal_run_ownership import is_assignment_owned
        if is_assignment_owned(run):
            # The assignment owns its plan and effects. Do not spend a router
            # call or execute any native decision against its projection.
            return {
                "advanced": False,
                "assignment_continuation_required": True,
                "reason": (
                    "assignment-owned run: continue through the assignment "
                    "executor, not the native goal loop"),
                "run": run,
            }

        # 1. Goal evaluation drives termination/escalation (§3.4).
        goal_state = self._evaluate_goal(run)
        if goal_state.get("status") == "achieved":
            self.append_decision(run_id, {
                "kind": "goal_achieved", "rationale": "criteria satisfied",
            })
            return {"advanced": True, "decision": "GOAL_ACHIEVED",
                    "run": self.transition(run_id, "achieved")}

        # 2. Router decision.
        router = router or self._default_router()
        context = self._router_context(run, goal_state, step_digest, event)
        decision = await router.decide(context)
        if decision.get("decision") == "WAIT":
            # The router is model output: an external-event wait keeps its
            # event/correlation but cannot carry a model-chosen deadline or
            # watchdog. Timer waits and executor-written watchdog waits are
            # untouched.
            decision = {
                **decision,
                "wait_spec": strip_model_wait_scheduling(
                    decision.get("wait_spec")),
            }
            decision = self._apply_wait_rearm_guard(decision, event)
        decision = self._apply_declared_wait_contract_guard(
            run, decision)

        # 3. Guardrails (§3.5) may override the decision BEFORE it lands.
        decision = self._apply_guardrails(run, decision)
        decision = self._apply_wait_ceiling(run, decision)
        if decision.get("held"):
            return {"advanced": True, "decision": decision["decision"],
                    "held": True, "reason": decision.get("hold_reason"),
                    "run": self.get_run(run_id)}

        # Never-autonomous review is decided from persisted goal/target-step
        # material. Model-supplied policy fields are discarded.
        policy_review = self._policy_review_for_decision(run_id, decision)
        decision = {k: v for k, v in decision.items()
                    if k != "policy_review"}
        if policy_review is not None:
            decision = {**decision, "policy_review": policy_review}
        policy_hold = (
            policy_review is not None
            and run["supervision_mode"] != "training"
            and decision.get("decision") != "ASK_HUMAN")

        # 4. Persist the decision + rationale. A decision that will be held
        # (every training-mode decision, and ASK_HUMAN) leaves run.parameters
        # untouched until the supervisor approves it: the proposal stays on
        # the bound pending decision and the log calls it a proposal, not an
        # applied diff. WAIT/REPLAN/DONE can still be held by a late guard
        # inside execute_decision (invalid proposal, major replan, failed
        # DONE verification), so their merge is deferred until execution is
        # actually authorized. The automatic non-late path keeps applying
        # the merge now, exactly as before.
        will_hold = (
            run["supervision_mode"] == "training"
            or decision.get("decision") == "ASK_HUMAN"
            or policy_hold)
        late_hold = decision.get("decision") in ("WAIT", "REPLAN", "DONE")
        parameter_updates = decision.get("parameter_updates") or {}
        self.append_decision(run_id, {
            "kind": "decision",
            "decision": decision.get("decision"),
            "rationale": decision.get("rationale"),
            ("proposed_parameter_diff" if will_hold or late_hold
             else "parameter_diff"): parameter_updates,
            "step_id": decision.get("target_step") or run["cursor"],
            "canvas_id": (step_digest or {}).get("canvas_id"),
            "event": (event or {}).get("event"),
            "model": decision.get("model"),
            "confidence": decision.get("confidence"),
            **({"policy_review": policy_review}
               if policy_review is not None else {}),
        })
        if parameter_updates and not will_hold and not late_hold:
            run = self.patch_parameters(run_id, parameter_updates)

        if policy_hold:
            return self._hold_for_approval(
                run_id, decision,
                reason=(policy_review.get("reason")
                        or "never-autonomous policy requires review"))

        # 5. Training mode: every decision is an automatic HITL checkpoint
        # before execution (§3.7B). ASK_HUMAN always checkpoints.
        if (run["supervision_mode"] == "training"
                and decision.get("decision") != "ASK_HUMAN"):
            return self._hold_for_approval(run_id, decision,
                                           reason="training mode checkpoint")
        if decision.get("decision") == "ASK_HUMAN":
            return self._hold_for_approval(
                run_id, decision,
                reason=decision.get("rationale") or "router requests human input")

        # 6. Execute. Keep unrelated call shapes unchanged; the ephemeral
        # wake kwarg rides along only when a consumed ordinary wait supplied it.
        if wake_data is None:
            return await self.execute_decision(
                run_id, decision, executors=executors)
        return await self.execute_decision(
            run_id, decision, executors=executors, wake_data=wake_data)

    @staticmethod
    def _invalid_decision_hold(decision: Dict[str, Any], rationale: str,
                               errors: List[str]) -> Dict[str, Any]:
        """Build the synthesized ASK_HUMAN hold for an unusable decision.

        The rejected proposal stays intact on ``invalid_decision`` for audit,
        but its updates/target are never actionable on the outer pending
        decision, and any supplied ``original_decision`` replay link is
        stripped so approval cannot run the rejected action.
        """
        invalid_hold = {
            key: value for key, value in decision.items()
            if key not in ("original_decision", "held",
                           "parameter_updates", "target_step")}
        invalid_hold.update({
            "decision": "ASK_HUMAN",
            "rationale": rationale,
            "invalid_decision": decision,
            "validation_errors": errors,
        })
        return invalid_hold

    def _apply_invalid_concrete_hold(
            self, decision: Dict[str, Any]) -> Dict[str, Any]:
        """Validate a concrete WAIT/REPLAN before an early HITL checkpoint.

        Training holds every concrete decision before execute_decision can
        validate it. Reusing the invalid-proposal shape here keeps rejected
        parameter updates on ``invalid_decision`` only, never on the
        actionable pending decision.
        """
        kind = decision.get("decision")
        if kind == "WAIT":
            _spec, wait_errors = normalize_wait_spec(
                decision.get("wait_spec"))
            if wait_errors:
                return self._invalid_decision_hold(
                    decision,
                    "invalid WAIT: " + "; ".join(wait_errors),
                    wait_errors)
        elif kind == "REPLAN":
            validation_errors = validate_replan_decision(decision)
            if validation_errors:
                return self._invalid_decision_hold(
                    decision,
                    "invalid REPLAN: " + "; ".join(validation_errors),
                    validation_errors)
        return decision

    def _sanitize_invalid_concrete_hold(
            self, decision: Dict[str, Any]) -> Dict[str, Any]:
        """Make an invalid WAIT/REPLAN proposal non-actionable before holding.

        This covers a training checkpoint (which is installed before
        execute_decision) and a guardrail hold that wrapped the proposal
        (replan budget, wait ceiling). The rejected updates stay on
        ``invalid_decision`` only, and no ``original_decision`` replay link
        survives, so approval can never apply or replay the invalid action.
        An already-synthesized invalid hold passes through unchanged.
        """
        decision = self._apply_invalid_concrete_hold(decision)
        if decision.get("decision") == "ASK_HUMAN":
            original = decision.get("original_decision")
            if isinstance(original, dict):
                replacement = self._apply_invalid_concrete_hold(original)
                if (replacement.get("decision") == "ASK_HUMAN"
                        and replacement.get("invalid_decision")):
                    return replacement
        return decision

    async def execute_decision(self, run_id: str, decision: Dict[str, Any],
                               executors=None, *,
                               wake_data: Optional[Dict[str, Any]] = None,
                               _cas_reviewed_policy: Optional[
                                   Dict[str, Any]] = None,
                               ) -> Dict[str, Any]:
        """Execute a persisted decision. Exposed separately so resume()
        (HITL approval) replays the exact held decision. ``wake_data`` is
        transient turn input and is never persisted. ``_cas_reviewed_policy``
        is internal: only resume passes the fresh review it validated before
        winning the pending-decision CAS; ``{}`` means validated no-match."""
        from core.goals.goal_run_executors import GoalRunExecutors
        executors = executors or GoalRunExecutors(self)
        run = self.get_run(run_id)
        if not run:
            return {"advanced": False, "reason": "run not found"}
        from core.goals.goal_run_ownership import is_assignment_owned
        if is_assignment_owned(run):
            # Includes held/approved native decisions: approval replay can
            # never turn an assignment projection into native work.
            return {
                "advanced": False,
                "assignment_continuation_required": True,
                "reason": (
                    "assignment-owned run: continue through the assignment "
                    "executor, not the native goal loop"),
                "result": {
                    "not_executed": True,
                    "assignment_continuation_required": True,
                },
                "run": run,
            }
        # Dispatch guard: re-evaluate before any executor. Neither
        # human_approved nor decision["policy_review"] is accepted as proof.
        if (decision.get("decision") in self._POLICY_REVIEW_ACTIONS):
            fresh_review = self._policy_review_for_decision(
                run_id, decision)
            if fresh_review is not None and not self._policy_review_matches(
                    _cas_reviewed_policy, fresh_review):
                held = {**decision, "policy_review": fresh_review}
                return self._hold_for_approval(
                    run_id, held,
                    reason=(fresh_review.get("reason")
                            or "never-autonomous policy requires review"))

        kind = decision.get("decision")
        if kind == "WAIT":
            # Same boundary for a replayed/held decision and for a router
            # supplied directly to execute_decision.
            decision = {
                **decision,
                "wait_spec": strip_model_wait_scheduling(
                    decision.get("wait_spec")),
            }
        decision = self._apply_declared_wait_contract_guard(
            run, decision)
        if kind != "ASK_HUMAN" and decision.get("decision") == "ASK_HUMAN":
            return self._hold_for_approval(
                run_id, decision,
                reason="declared wait contract violation")

        if kind == "ASK_HUMAN":
            original = decision.get("original_decision")
            if (isinstance(original, dict) and original.get("decision")
                    and original.get("decision") != "ASK_HUMAN"):
                # A guardrail forced this hold (replan budget, wait ceiling,
                # stuck detector) or a DONE claim failed criteria. Approving
                # the hold approves THAT decision — replay it with the
                # human-approval flag so the guardrail doesn't re-raise.
                replayed = {**original, "human_approved": True}
                if wake_data is None:
                    return await self.execute_decision(
                        run_id, replayed, executors=executors,
                        _cas_reviewed_policy=_cas_reviewed_policy)
                return await self.execute_decision(
                    run_id, replayed, executors=executors,
                    _cas_reviewed_policy=_cas_reviewed_policy,
                    wake_data=wake_data)
            # A genuine router ASK_HUMAN carries no concrete action to run.
            return {"advanced": True, "decision": "ASK_HUMAN",
                    "result": None, "run": self.get_run(run_id)}

        if kind == "WAIT":
            spec, wait_errors = normalize_wait_spec(
                decision.get("wait_spec"))
            if wait_errors:
                # Reuse the synthesized invalid hold: it keeps the rejected
                # updates only on ``invalid_decision`` and strips any replay
                # link, so approval can neither apply nor replay the invalid
                # WAIT.
                return self._hold_for_approval(
                    run_id,
                    self._invalid_decision_hold(
                        decision,
                        "invalid WAIT: " + "; ".join(wait_errors),
                        wait_errors),
                    reason="invalid wait spec")
            self._apply_decision_parameters(run_id, decision)
            updated = self.set_wait(
                run_id, spec, planned_wait_id=run.get("cursor"))
            return {"advanced": True, "decision": "WAIT", "run": updated}

        if kind == "REPLAN":
            new_plan = decision.get("new_plan")
            validation_errors = validate_replan_decision(decision)
            if validation_errors:
                # A REPLAN without a semantically consumable plan is not
                # executable. Hold it for human input; do not bump
                # replan_count or change the cursor/plan. Rejected updates
                # remain only on ``invalid_decision`` and no
                # ``original_decision`` is set, so approving this hold
                # cannot replay the invalid REPLAN.
                return self._hold_for_approval(
                    run_id,
                    self._invalid_decision_hold(
                        decision,
                        "invalid REPLAN: "
                        + "; ".join(validation_errors),
                        validation_errors),
                    reason="invalid replan")
            # Magnitude guardrail (§3.5): a replan that discards more
            # than half the remaining plan is a direction change big
            # enough to require a human before it takes effect. A
            # supervisor-approved replay skips the re-check.
            if (not decision.get("human_approved")
                    and self._replan_is_major(run, new_plan)):
                return self._hold_for_approval(
                    run_id,
                    {**decision, "decision": "ASK_HUMAN",
                     "original_decision": decision,
                     "rationale": f"major replan (drops most of the "
                                  f"remaining plan) — human approval "
                                  f"required: {decision.get('rationale')}"},
                    reason="major replan gate")
            self._apply_decision_parameters(run_id, decision)
            self.set_plan(run_id, new_plan)
            with self._sessions()() as session:
                db_run = self._load(session, run_id)
                if db_run:
                    db_run.replan_count = (db_run.replan_count or 0) + 1
                    if db_run.plan and not db_run.cursor:
                        db_run.cursor = db_run.plan[0].get("id")
                    self._bump_material(db_run)
                    session.commit()
            return {"advanced": True, "decision": "REPLAN",
                    "run": self.get_run(run_id)}

        if kind == "DONE":
            return self._finish_done(run_id, decision)

        if wake_data is None:
            result = await executors.execute(run, decision)
        else:
            result = await executors.execute(
                run, decision, wake_data=wake_data)
        if isinstance(result, dict) and result.get("not_executed"):
            # Refused before any canvas/effect/counter: a non-executable
            # assignment projection or unknown kind is not native work.
            return {"advanced": False, "decision": kind, "result": result,
                    "run": self.get_run(run_id)}
        # Non-terminal canvas work updates the counters; REVISE_CURRENT
        # stays on the step (that is what "revise" means) — only ADVANCE /
        # BRANCH / SKIP move the cursor.
        if kind in ("ADVANCE", "BRANCH_NEW_CANVAS", "SKIP"):
            self._count_step(run_id, kind)
            self._advance_cursor(run_id, decision)
        elif kind == "REVISE_CURRENT":
            self._count_step(run_id, kind)
        return {"advanced": True, "decision": kind, "result": result,
                "run": self.get_run(run_id)}

    _POLICY_REVIEW_ACTIONS = frozenset(
        {"ADVANCE", "REVISE_CURRENT", "BRANCH_NEW_CANVAS"})

    def _policy_review_for_decision(self, run_id, decision):
        from core.models import GoalObjective
        from core.goals.goal_run_ownership import is_assignment_owned
        from core.goals.goal_run_executors import GoalRunExecutors
        from core.task_classification import build_task_profile
        from core.autonomy_policy import NEVER_OUTCOME_REVIEW, evaluate_never_autonomous, task_admission_fingerprint
        def field(obj, key):
            return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
        def kind_of(value):
            if not isinstance(value, str):
                value = field(value, "decision") or field(value, "action") or field(value, "kind")
            return getattr(value, "value", value)
        target, kind, seen = decision, None, set()
        kind = kind_of(target)
        while kind == "ASK_HUMAN":
            if id(target) in seen:
                return None
            seen.add(id(target))
            target = field(target, "original_decision")
            if target is None:
                return None
            kind = kind_of(target)
        if kind not in ("ADVANCE", "REVISE_CURRENT", "BRANCH_NEW_CANVAS"):
            return None
        with self._sessions()() as session:
            row = self._load(session, run_id)
            if row is None:
                return None
            run = self._to_dict(row)
            if not run or is_assignment_owned(run):
                return None
            owner = run.get("created_by")
            goal_id, workspace_id, tenant_id = run.get("goal_id"), run.get("workspace_id"), run.get("tenant_id")
            if owner is None or None in (goal_id, workspace_id, tenant_id):
                return None
            goal = session.query(GoalObjective).filter(
                GoalObjective.id == goal_id,
                GoalObjective.workspace_id == workspace_id,
                GoalObjective.tenant_id == tenant_id,
            ).first()
            if goal is None:
                return None
            step = GoalRunExecutors._current_step(run, target)
            objective = "\n".join(p for p in (goal.title, goal.description) if p)
            profile = build_task_profile(objective, steps=[step] if step else [], user_id=owner)
            material = {"title": goal.title, "description": goal.description, "step": step}
            fingerprint = task_admission_fingerprint(material, profile)
            result = evaluate_never_autonomous(
                session, owner, profile, tenant_id=tenant_id,
                workspace_id=workspace_id, action_complexity=None,
            )
            if result is None:
                return None
            outcome = field(result, "outcome")
            outcome = getattr(outcome, "value", outcome)
            if outcome != NEVER_OUTCOME_REVIEW:
                return None
            matcher = field(result, "matcher") or result
            return {
                "rule_bindings": field(matcher, "rule_bindings"),
                "rule_names": field(matcher, "rule_names"),
                "reason": field(matcher, "reason"),
                "fingerprint": fingerprint,
                "outcome": NEVER_OUTCOME_REVIEW,
            }

    @staticmethod
    def _policy_review_matches(reviewed, current):
        if current is None:
            return reviewed is None
        if reviewed is None or reviewed.get("fingerprint") != current.get("fingerprint"):
            return False
        from core.autonomy_policy import decision_covers
        return decision_covers(reviewed, current)

    def _refresh_policy_review(self, run_id, pending, current_policy) -> Dict[str, Any]:
        from sqlalchemy import select, update
        from core.goals.goal_run_binding import install_pending_decision, validate_pending_decision
        from core.models import GoalRun, HITLAction, HITLActionStatus

        old_id, old_binding = pending["decision_id"], pending["decision_binding"]
        with self._sessions()() as session:
            row = self._load(session, run_id)
            run = self._to_dict(row) if row else {}
            current = run.get("pending_decision") or {}
            valid, _ = validate_pending_decision(
                run, current, expected_decision_id=old_id,
                expected_decision_binding=old_binding)
            if not valid:
                return {
                    "resumed": False, "stale_review": True,
                    "reason": "stale_decision_review",
                    "current_decision_id": current.get("decision_id"),
                }
            workspace_id, tenant_id, agent_id = row.workspace_id, row.tenant_id, row.agent_id
            previous_revision = int(run.get("material_revision") or 0)
            previous_generation = int(run.get("human_interventions") or 0)

            run["material_revision"] = previous_revision + 1
            decision = dict(pending)
            if current_policy is None:
                decision.pop("policy_review", None)
            else:
                decision["policy_review"] = current_policy
            decision = install_pending_decision(run, decision)
            new_id = decision["decision_id"]
            new_generation = decision["decision_generation"]

            conditions = (
                HITLAction.workspace_id == workspace_id, HITLAction.tenant_id == tenant_id,
                HITLAction.agent_id == agent_id, HITLAction.action_type == "goal_run_decision",
                HITLAction.platform == "in_app",
            )

            def actions(*extra):
                return session.scalars(select(HITLAction).where(*conditions, *extra)).all()

            def decision_for(action):
                params = action.params or {}
                return (params.get("decision") or {}) if params.get("run_id") == run_id else {}

            result = session.execute(update(GoalRun).where(
                GoalRun.id == run_id, GoalRun.workspace_id == workspace_id,
                GoalRun.tenant_id == tenant_id, GoalRun.status == "paused_hitl",
                GoalRun.human_interventions == previous_generation, GoalRun.material_revision == previous_revision,
            ).values(pending_decision=decision, human_interventions=new_generation,
                     material_revision=previous_revision + 1).execution_options(synchronize_session=False))
            if result.rowcount != 1:
                session.rollback()
                latest = self._load(session, run_id)
                current = (latest.pending_decision or {}) if latest else {}
                return {
                    "resumed": False, "stale_review": True,
                    "reason": "stale_decision_review",
                    "current_decision_id": current.get("decision_id"),
                }

            session.add(HITLAction(
                workspace_id=workspace_id, tenant_id=tenant_id, agent_id=agent_id,
                action_type="goal_run_decision", platform="in_app",
                params={"run_id": run_id, "decision": decision},
                status=HITLActionStatus.PENDING.value, reason="Policy review refreshed", context_snapshot={"goal_id": run.get("goal_id"), "cursor": run.get("cursor"),
                                  "decision_id": new_id, "decision_generation": new_generation},
            ))
            old_row = next(
                (action for action in actions(HITLAction.status == HITLActionStatus.PENDING.value)
                 if decision_for(action).get("decision_id") == old_id), None)
            if old_row is not None:
                session.execute(update(HITLAction).where(
                    HITLAction.id == old_row.id, *conditions,
                    HITLAction.status == HITLActionStatus.PENDING.value,
                ).values(
                    status=HITLActionStatus.EXPIRED.value,
                ).execution_options(synchronize_session=False))
            session.commit()
            return {"resumed": False, "stale_review": True,
                    "reason": "policy_review_changed", "current_decision_id": new_id}

    # ------------------------------------------------------------- HITL

    def _hold_for_approval(self, run_id: str, decision: Dict[str, Any],
                           reason: str) -> Dict[str, Any]:
        """Hold a decision for human approval (§3.7B training checkpoints and
        ASK_HUMAN): pending_decision + HITLAction row, status → paused_hitl."""
        from core.goals.goal_run_binding import install_pending_decision
        from core.models import HITLAction, HITLActionStatus
        run = self.get_run(run_id)
        decision = self._sanitize_invalid_concrete_hold(decision)
        pending = dict(decision)
        with self._sessions()() as session:
            db_run = self._load(session, run_id)
            if db_run:
                if db_run.status == "active":
                    db_run.status = "paused_hitl"
                self._bump_material(db_run)
                pending = install_pending_decision(db_run, decision)
                db_run.pending_decision = pending
                db_run.human_interventions = pending["decision_generation"]
                session.commit()
        hitl_id = None
        try:
            with self._sessions()() as session:
                hitl = HITLAction(
                    workspace_id=self.workspace_id,
                    tenant_id=self.tenant_id,
                    agent_id=run.get("agent_id"),
                    action_type="goal_run_decision",
                    platform="in_app",
                    params={"run_id": run_id, "decision": pending},
                    status=HITLActionStatus.PENDING.value,
                    reason=(reason or "")[:500],
                    context_snapshot={
                        "goal_id": run.get("goal_id"),
                        "cursor": run.get("cursor"),
                        "decision_id": pending.get("decision_id"),
                        "decision_generation": pending.get(
                            "decision_generation"),
                    },
                )
                session.add(hitl)
                session.commit()
                hitl_id = hitl.id
        except Exception as exc:
            logger.warning(f"goal run {run_id}: HITL row create failed: {exc}")
        self.append_decision(run_id, {
            "kind": "held_for_approval", "decision": pending.get("decision"),
            "rationale": reason, "hitl_id": hitl_id,
            "decision_id": pending.get("decision_id"),
            "decision_generation": pending.get("decision_generation"),
        })
        # Nothing-silent (§6): the supervisor learns NOW — with the decision,
        # its rationale, and what approve/override each mean.
        held_run = self.get_run(run_id) or run
        try:
            from core.goals.goal_run_notifications import (
                notify_run_event, schedule_notification)
            schedule_notification(notify_run_event(
                "decision_held", held_run, decision=pending))
        except Exception as exc:
            logger.warning(f"goal run {run_id}: held notification failed: {exc}")
        return {"advanced": True, "decision": pending.get("decision"),
                "held": True, "hitl_id": hitl_id, "reason": reason,
                "decision_id": pending.get("decision_id"),
                "decision_generation": pending.get("decision_generation"),
                "decision_binding": pending.get("decision_binding"),
                "run": held_run}

    async def resume(self, run_id: str, approved: bool,
                     reviewer: Optional[str] = None,
                     guidance: Optional[str] = None,
                     guidance_scope: Optional[str] = None,
                     expected_decision_id: Optional[str] = None,
                     expected_decision_binding: Optional[str] = None,
                     ) -> Dict[str, Any]:
        """Resolve the EXACT held decision a human reviewed.

        The caller must present the decision identity and canonical binding
        exposed on ``pending_decision``. Missing or stale bindings are refused
        before any run/HITL/learning/executor mutation; the service never
        approves "whatever is pending now" for an old client request.
        """
        if guidance_scope not in (None, "goal", "global"):
            # Do not let a typo silently fall through to the global lesson:
            # goal-only guidance must stay goal-only.
            raise ValueError("guidance_scope must be 'goal' or 'global'")
        run = self.get_run(run_id)
        if not run:
            return {"resumed": False, "reason": "run not found"}
        from core.goals.goal_run_ownership import is_assignment_owned
        if is_assignment_owned(run):
            # No HITL closure, learning, or executor work for a projection
            # owned by the assignment driver.
            return {
                "resumed": False,
                "assignment_continuation_required": True,
                "reason": (
                    "assignment-owned run: continue through the assignment "
                    "executor, not the native goal loop"),
                "run": run,
            }
        pending = run.get("pending_decision")
        if not pending:
            return {"resumed": False, "reason": "no pending decision"}

        from core.goals.goal_run_binding import validate_pending_decision
        valid, validation_reason = validate_pending_decision(
            run, pending,
            expected_decision_id=expected_decision_id,
            expected_decision_binding=expected_decision_binding)
        if not valid:
            return {
                "resumed": False,
                "stale_review": True,
                "reason": validation_reason,
                "current_decision_id": pending.get("decision_id"),
                "run": run,
            }

        policy_review = None
        if approved:
            policy_review = self._policy_review_for_decision(run_id, pending)
            if pending.get("policy_review") is not None or policy_review is not None:
                if not self._policy_review_matches(
                        pending.get("policy_review"), policy_review):
                    return self._refresh_policy_review(
                        run_id, pending, policy_review)

        # Claim the exact pending-decision generation with one conditional
        # UPDATE. Two supervisors (or a retried request) can both read the
        # same pending decision; only the first may clear it, record an
        # override, or execute it. human_interventions is the persisted
        # generation: every writer that installs a new pending decision
        # increments it (_hold_for_approval / interrupt_stalled). A resume
        # that loses the race returns before learning/execution, so a
        # duplicate approval can never run the loop turn twice. The expected
        # generation comes from the REVIEWED pending decision, not from a
        # fresh read of whatever is current.
        from core.models import GoalRun
        try:
            expected_generation = int(
                pending.get("decision_generation") or 0)
        except (TypeError, ValueError):
            return {
                "resumed": False,
                "stale_review": True,
                "reason": "stale_decision_review",
                "current_decision_id": pending.get("decision_id"),
                "run": run,
            }
        # Only an approval applies the held parameter proposal. It lands in
        # the same conditional UPDATE as the pending-decision/generation claim
        # so a stale or duplicate resume cannot partially apply it. Overrides
        # keep the reviewed parameters untouched.
        held_updates = pending.get("parameter_updates")
        approved_updates = (
            dict(held_updates)
            if approved and isinstance(held_updates, dict) else {})
        with self._sessions()() as session:
            db_run = self._load(session, run_id)
            if db_run is None or db_run.pending_decision is None:
                session.rollback()
                return {"resumed": False, "reason": "no pending decision"}
            current_decision = db_run.pending_decision or {}
            expected_material_revision = int(
                run.get("material_revision") or 0)
            values: Dict[str, Any] = {
                "pending_decision": None,
                "material_revision": GoalRun.material_revision + 1,
            }
            if approved_updates:
                values["parameters"] = self._merge_parameters(
                    db_run.parameters, approved_updates)
            if db_run.status == "paused_hitl":
                values["status"] = "waiting" if db_run.waiting_on else "active"
            updated = session.query(GoalRun).filter(
                GoalRun.id == run_id,
                GoalRun.workspace_id == self.workspace_id,
                GoalRun.pending_decision.isnot(None),
                GoalRun.human_interventions == expected_generation,
                GoalRun.material_revision == expected_material_revision,
                GoalRun.status == run.get("status"),
            ).update(values, synchronize_session=False)
            if updated != 1:
                session.rollback()
                return {
                    "resumed": False,
                    "stale_review": True,
                    "reason": "stale_decision_review",
                    "current_decision_id": current_decision.get(
                        "decision_id"),
                }
            session.commit()
            # expire_on_commit=False keeps the pre-CAS ORM row in the
            # identity map. Refresh the claimed row before the approval
            # replay so execute_decision sees the new status/parameters and
            # a true DONE can transition instead of failing paused_hitl ->
            # achieved from stale material.
            session.refresh(db_run)

        if not approved:
            # The override is a correction (§3.7C) — but a learning-pipeline
            # failure must never block the supervisor's resume. Recorded only
            # by the generation-claim winner.
            try:
                from core.goals.goal_run_learning import record_decision_override
                record_decision_override(self, run, pending,
                                         guidance=guidance, approved=False,
                                         scope=guidance_scope or "global")
            except Exception as exc:
                logger.warning(f"goal run {run_id}: override learning "
                               f"recording failed: {exc}")
        approved_log = {
            "kind": "override" if not approved else "approved",
            "decision": pending.get("decision"),
            "rationale": guidance or "",
            "reviewer": reviewer,
            **({"guidance_scope": guidance_scope or "global"}
               if not approved else {}),
        }
        if approved:
            approved_log["parameter_diff"] = approved_updates
        self.append_decision(run_id, approved_log)
        if not approved:
            return {"resumed": True, "approved": False,
                    "run": self.get_run(run_id)}
        # human_approved lets a guardrail-forced hold replay its original
        # decision without the guardrail re-raising (the human approved it).
        approval = {**pending, "human_approved": True}
        if policy_review is None:
            executed = await self.execute_decision(run_id, approval)
        else:
            executed = await self.execute_decision(
                run_id, approval, _cas_reviewed_policy=policy_review)
        return {"resumed": True, "approved": True, **executed}

    # -------------------------------------------------------- guardrails

    def _apply_guardrails(self, run: Dict[str, Any],
                          decision: Dict[str, Any]) -> Dict[str, Any]:
        """§3.5: replan budget, stuck detector. Violations force an
        ASK_HUMAN hold instead of silently proceeding (direction-changing is
        also drift risk)."""
        params = run.get("parameters") or {}
        budget = int(params.get("replan_budget", DEFAULT_REPLAN_BUDGET))
        if (decision.get("decision") == "REPLAN"
                and run.get("replan_count", 0) >= budget):
            return {**decision, "decision": "ASK_HUMAN",
                    "held": False,
                    # Keep the decision the supervisor is approving: resume()
                    # replays it instead of no-op'ing on "ASK_HUMAN".
                    "original_decision": decision,
                    "rationale": f"replan budget ({budget}) exhausted — "
                                 f"human checkpoint required"}
        window = STUCK_DECISION_WINDOW - 1
        recent = [d for d in run.get("decision_log") or []
                  if d.get("kind") == "decision"][-window:]
        incoming_step = decision.get("target_step") or run.get("cursor")
        if (len(recent) == window
                and len({(d.get("decision"), d.get("step_id"))
                         for d in recent}) == 1
                and all(d.get("decision") == decision.get("decision")
                        and d.get("step_id") == incoming_step
                        for d in recent)
                and decision.get("decision") in ("REVISE_CURRENT", "REPLAN")):
            return {**decision, "decision": "ASK_HUMAN", "held": False,
                    "original_decision": decision,
                    "rationale": f"stuck detector: {STUCK_DECISION_WINDOW} "
                                 f"identical decisions — human checkpoint"}
        return decision

    def _apply_wait_ceiling(self, run: Dict[str, Any],
                            decision: Dict[str, Any]) -> Dict[str, Any]:
        """§8.6 resolution: a WAIT whose deadline reaches further than the
        supervision tier's ceiling is a commitment a human signs off on."""
        if decision.get("decision") != "WAIT":
            return decision
        spec = decision.get("wait_spec")
        # Injected/scripted router output is not yet coerced here; a
        # non-mapping spec must not raise before execute_decision can hold it.
        deadline = spec.get("deadline") if isinstance(spec, dict) else None
        if not deadline:
            return decision
        parsed = None
        try:
            from core.goals.goal_run_events import _parse_deadline
            parsed = _parse_deadline(deadline)
        except Exception:
            parsed = None
        if parsed is None:
            return decision
        params = run.get("parameters") or {}
        ceiling_days = params.get(
            "wait_ceiling_days",
            DEFAULT_WAIT_CEILING_DAYS.get(run.get("supervision_mode") or "shadow", 14))
        try:
            from datetime import timedelta
            ceiling = _utcnow() + timedelta(days=float(ceiling_days))
        except (TypeError, ValueError):
            return decision
        if parsed > ceiling:
            return {**decision, "decision": "ASK_HUMAN", "held": False,
                    "original_decision": decision,
                    "rationale": f"wait deadline {deadline} exceeds the "
                                 f"{ceiling_days}-day ceiling for "
                                 f"'{run.get('supervision_mode')}' mode — "
                                 f"human sign-off required"}
        return decision

    def _apply_wait_rearm_guard(
        self, decision: Dict[str, Any], event: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Refuse a model WAIT that re-arms the exact external event that just
        woke the run.

        Without this, duplicate delivery of the same concrete event matches
        the freshly armed wait and spends another model call. Only waits with
        exact identification participate: the existing matcher decides
        whether the event is genuinely the same one, so changed
        correlation/event values do not match and broad/keyword waits remain
        allowed. Timer waits and timer wakes are untouched. The synthesized
        hold follows the invalid-WAIT convention (``invalid_decision``, never
        ``original_decision``) so approval cannot replay the refused wait.
        """
        if decision.get("decision") != "WAIT":
            return decision
        if not isinstance(event, dict) or not event:
            return decision
        spec = decision.get("wait_spec")
        if not isinstance(spec, dict):
            return decision
        # Only exact identification can tell a duplicate delivery apart from
        # a genuinely new occurrence; a broad/keyword wait stays allowed.
        exact = spec.get("match_exact")
        if not isinstance(exact, dict) or not exact:
            return decision
        # The matcher is normally only called on a normalized spec; this runs
        # before validation, so malformed constraint containers must fall
        # through to the existing invalid-WAIT hold instead of raising here.
        constraints = spec.get("match")
        if constraints is not None and not isinstance(constraints, dict):
            return decision
        event_name = str(spec.get("event") or "").strip().lower()
        delivered_name = str(event.get("event") or "").strip().lower()
        if (not event_name or event_name == "timer"
                or delivered_name == "timer"):
            return decision
        if not self._match_wait(spec, event):
            return decision
        wait_errors = [
            "wait would immediately re-match the event delivered on this "
            "wake"
        ]
        return self._invalid_decision_hold(
            decision,
            (
                f"The '{delivered_name}' event this wait targets was already "
                "received on this wake, so waiting for it again would stall "
                "the run. Review the received event and provide guidance on "
                "how to proceed."),
            wait_errors)

    def _apply_declared_wait_contract_guard(
        self, run: Dict[str, Any], decision: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Refuse a model decision that weakens or leaves the declared wait.

        An explicit plan step may declare a named external event together
        with ``match_exact`` correlation keys. That is a material contract,
        not a suggestion: a later model WAIT may repeat it, but must not
        substitute a different event or drop/change a required key. Also,
        an ADVANCE/REVISE_CURRENT with a nonempty ``target_step`` that
        differs from the persisted cursor, or a SKIP/BRANCH_NEW_CANVAS,
        would leave that declared wait before it is satisfied. Model
        identifiers are never inferred from text here — only the keys and
        values declared by the plan are compared.

        The guard is deliberately narrow: timer waits, wait_for steps
        without ``match_exact`` keys, ADVANCE without a redirect target,
        and every other decision kind keep their existing behavior. An
        ADVANCE that targets the persisted cursor is normalized to a
        no-target ADVANCE so it advances normally instead of resetting the
        cursor and re-arming the same wait. A REVISE_CURRENT cannot revise
        a required external event, so no-target and same-step revisions are
        held with guidance to use ADVANCE or WAIT instead. A violation is
        held through the existing ASK_HUMAN path
        with ``invalid_decision``/``validation_errors`` and no replayable
        ``original_decision``; parameter updates and ``target_step`` are
        removed from the synthesized hold so neither lands before the human
        reviews it. The contract step is selected by the persisted cursor
        only, so a model-supplied ``target_step`` cannot redirect or evade
        the comparison.
        """
        kind = decision.get("decision")
        if kind not in (
                "WAIT", "ADVANCE", "REVISE_CURRENT",
                "SKIP", "BRANCH_NEW_CANVAS"):
            return decision
        plan = run.get("plan") or []
        cursor = run.get("cursor")
        step = next(
            (s for s in plan
             if isinstance(s, dict) and s.get("id") == cursor), None)
        if (not step
                or str(step.get("kind") or "").strip().lower() != "wait_for"):
            return decision
        declared = step.get("wait_spec")
        if not isinstance(declared, dict):
            return decision
        declared_event = str(declared.get("event") or "").strip()
        required_exact = declared.get("match_exact")
        # Timer/wildcard waits and waits without declared exact identifiers
        # are not this guard's contract; they keep their existing paths.
        if (not declared_event
                or declared_event.lower() in ("timer", "any", "*")
                or not isinstance(required_exact, dict) or not required_exact):
            return decision

        final_step = plan[-1] if plan and isinstance(plan[-1], dict) else None
        if (kind in ("ADVANCE", "WAIT") and final_step is step
                and step.get("done") is True):
            return self._invalid_decision_hold(
                decision,
                "The event for the final exact wait_for step "
                "has already arrived. Verify the outcome before "
                "completing the goal; advancing or waiting would "
                "re-arm it.",
                ["final exact wait_for step is already marked done"])

        target_step = decision.get("target_step")
        target_is_set = bool(target_step)

        if kind == "WAIT":
            proposed = decision.get("wait_spec")
            if not isinstance(proposed, dict):
                # An explicit contract is still explicit when the model
                # supplied a non-mapping spec: fall through to the invalid
                # hold below so parameter updates/target_step cannot land
                # before review.
                proposed = {}
            proposed_event_value = proposed.get("event")
            if (isinstance(proposed_event_value, str)
                    and proposed_event_value.strip()):
                proposed_event = proposed_event_value.strip()
            elif proposed.get("timer_seconds") is not None:
                proposed_event = "timer"
            else:
                proposed_event = ""
            problems: List[str] = []
            if proposed_event.lower() != declared_event.lower():
                problems.append(
                    f"event {proposed_event or '<missing>'!r} does not match "
                    f"the declared event {declared_event!r}")
            for field_name in ("match_exact", "match"):
                required_fields = declared.get(field_name)
                if not isinstance(required_fields, dict) or not required_fields:
                    continue
                proposed_fields = proposed.get(field_name)
                if not isinstance(proposed_fields, dict):
                    proposed_fields = {}
                for key, value in required_fields.items():
                    if key not in proposed_fields:
                        problems.append(
                            f"missing required {field_name} field {key!r}")
                    elif str(proposed_fields[key]) != str(value):
                        problems.append(
                            f"{field_name} field {key!r} must remain "
                            f"{value!r}")
            if not problems:
                return decision
            rationale_prefix = (
                "The model WAIT would weaken the current wait_for step's "
                "declared event/correlation contract: ")
        else:
            if kind == "ADVANCE":
                if not target_is_set:
                    return decision
                if target_step == cursor:
                    # The target names the wait already at the cursor. This
                    # must behave like an ordinary no-target ADVANCE rather
                    # than re-entering and re-arming the same wait.
                    normalized = dict(decision)
                    normalized["target_step"] = None
                    return normalized
                problems = [
                    f"ADVANCE with target_step {target_step!r} would leave "
                    f"the persisted wait_for step {cursor!r} before its "
                    f"declared event {declared_event!r} is observed"]
            elif kind == "REVISE_CURRENT":
                if not target_is_set or target_step == cursor:
                    problems = [
                        f"REVISE_CURRENT cannot revise the persisted "
                        f"wait_for step {cursor!r} before its declared "
                        f"event {declared_event!r} is observed; use ADVANCE "
                        f"or WAIT instead"]
                else:
                    problems = [
                        f"REVISE_CURRENT with target_step {target_step!r} "
                        f"would leave the persisted wait_for step {cursor!r} "
                        f"before its declared event {declared_event!r} is "
                        f"observed"]
            else:
                problems = [
                    f"{kind} would leave the persisted wait_for step "
                    f"{cursor!r} before its declared event "
                    f"{declared_event!r} is observed"]
            rationale_prefix = (
                "The model decision would bypass the current wait_for "
                "step's declared event/correlation contract: ")

        invalid_hold = self._invalid_decision_hold(
            decision,
            rationale_prefix + "; ".join(problems)
            + ". Review the plan and provide guidance on how to proceed.",
            problems)
        return invalid_hold

    def _replan_is_major(self, run: Dict[str, Any],
                         new_plan: List[Dict[str, Any]]) -> bool:
        remaining = [s for s in (run.get("plan") or [])
                     if s.get("id") and s["id"] != run.get("cursor")]
        if not remaining or not isinstance(new_plan, list):
            return False
        kept = len([s for s in new_plan
                    if s.get("id") in {r.get("id") for r in remaining}])
        dropped = len(remaining) - kept
        return dropped / len(remaining) > REPLAN_MAGNITUDE_THRESHOLD

    # ------------------------------------------------------------ helpers

    def _default_router(self):
        from core.goals.goal_run_router import GoalRunRouter
        return GoalRunRouter(tenant_id=self.tenant_id,
                             workspace_id=self.workspace_id)

    def _evaluate_goal(self, run: Dict[str, Any]) -> Dict[str, Any]:
        try:
            from core.goals.goal_service import GoalService
            goal_svc = GoalService(workspace_id=self.workspace_id,
                                   tenant_id=self.tenant_id,
                                   session_factory=self._session_factory)
            return goal_svc.evaluate(run["goal_id"])
        except Exception as exc:
            logger.warning(f"goal run {run['id']}: goal evaluate failed: {exc}")
            return {"status": "unknown", "progress": 0}

    def _router_context(self, run: Dict[str, Any],
                        goal_state: Dict[str, Any],
                        step_digest: Optional[Dict[str, Any]],
                        event: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        # The judgment in the loop BELONGS to the run's agent: its identity
        # and its EARNED maturity tier ride along so ASK_HUMAN propensity
        # scales with trust (§3.7). Without this the router saw
        # maturity_tier "unknown" on every call and biased every run toward
        # ASK_HUMAN regardless of the agent's tier. Fault-isolated — an
        # agent-registry hiccup must never crash the loop turn.
        context: Dict[str, Any] = {
            "run": run,
            "goal": goal_state,
            "step_digest": step_digest or {},
            "event": event or {},
            "maturity_tier": "unknown",
            "agent_name": None,
        }
        agent_id = run.get("agent_id")
        if not agent_id:
            return context
        try:
            from core.models import AgentRegistry
            with self._sessions()() as session:
                agent = session.query(AgentRegistry).filter(
                    AgentRegistry.id == agent_id).first()
            if agent:
                context["maturity_tier"] = (getattr(agent, "status", None)
                                            or "unknown")
                context["agent_name"] = agent.name
        except Exception as exc:
            logger.warning(f"goal run {run.get('id')}: agent tier lookup "
                           f"failed: {exc}")
        return context

    def _count_step(self, run_id: str, kind: str) -> None:
        with self._sessions()() as session:
            db_run = self._load(session, run_id)
            if db_run:
                db_run.steps_executed = (db_run.steps_executed or 0) + 1
                self._bump_material(db_run)
                session.commit()

    def _advance_cursor(self, run_id: str, decision: Dict[str, Any]) -> None:
        target = decision.get("target_step")
        if target:
            self._set_cursor(run_id, target)
            return
        run = self.get_run(run_id)
        plan = run.get("plan") or []
        cursor = run.get("cursor")
        ids = [s.get("id") for s in plan]
        # An UNRESOLVED human_checkpoint owns the cursor through an ADVANCE:
        # the checkpoint step moves exactly once, when it is resolved
        # (complete_checkpoint), never when the checkpoint is merely created.
        # Advancing here as well made the approval a second advance and
        # silently skipped the first plan step after the checkpoint (live:
        # research → quote → approval → send → follow-up lost the send).
        # SKIP/BRANCH keep their normal (single) cursor advance.
        if decision.get("decision") == "ADVANCE" and cursor in ids:
            current = plan[ids.index(cursor)]
            if current.get("kind") == "human_checkpoint" and not current.get("done"):
                return
        if cursor in ids:
            idx = ids.index(cursor)
            if idx + 1 < len(plan):
                self._set_cursor(run_id, plan[idx + 1].get("id"))

    def _finish_done(self, run_id: str, decision: Dict[str, Any]) -> Dict[str, Any]:
        """DONE is claimed by the router but verified against criteria
        (§3.2) — an unsatisfied goal downgrades to a human checkpoint."""
        run = self.get_run(run_id)
        if decision.get("human_approved"):
            # The supervisor verified a DONE whose machine criteria did not
            # all pass — the human override IS the verification.
            self._apply_decision_parameters(run_id, decision)
            self.append_decision(run_id, {
                "kind": "run_done",
                "rationale": ("human-verified DONE: "
                              + str(decision.get("rationale") or "")).strip(),
            })
            return {"advanced": True, "decision": "DONE",
                    "run": self.transition(run_id, "achieved")}
        goal_state = self._evaluate_goal(run)
        fully_satisfied = (goal_state.get("total", 0) > 0
                           and goal_state.get("satisfied", 0)
                           == goal_state.get("total", 0))
        if goal_state.get("status") == "achieved" or fully_satisfied:
            self._apply_decision_parameters(run_id, decision)
            self.append_decision(run_id, {
                "kind": "run_done", "rationale": decision.get("rationale"),
            })
            return {"advanced": True, "decision": "DONE",
                    "run": self.transition(run_id, "achieved")}
        return self._hold_for_approval(
            run_id,
            {**decision, "decision": "ASK_HUMAN",
             "original_decision": decision,
             "rationale": "router claimed DONE but goal criteria are not "
                          f"all satisfied ({goal_state.get('satisfied', 0)}/"
                          f"{goal_state.get('total', 0)}) — human verification"},
            reason="DONE claim failed criteria verification")

    # ----------------------------------------------------------------- util

    @staticmethod
    def _to_dict(run) -> Dict[str, Any]:
        return {
            "id": run.id,
            "tenant_id": run.tenant_id,
            "workspace_id": run.workspace_id,
            "goal_id": run.goal_id,
            "agent_id": run.agent_id,
            "role": run.role,
            "status": run.status,
            "supervision_mode": run.supervision_mode,
            "plan": run.plan or [],
            "cursor": run.cursor,
            "parameters": run.parameters or {},
            "waiting_on": run.waiting_on,
            "pending_decision": run.pending_decision,
            "decision_log": run.decision_log or [],
            "replan_count": run.replan_count,
            "steps_executed": run.steps_executed,
            "human_interventions": run.human_interventions,
            "material_revision": run.material_revision,
            "created_by": run.created_by,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "updated_at": run.updated_at.isoformat() if run.updated_at else None,
        }
