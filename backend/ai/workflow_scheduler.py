from datetime import datetime, timezone
import hashlib
import importlib
import inspect
import json
import logging
import os
from typing import Any, Dict, List, Optional
from apscheduler.jobstores.base import ConflictingIdError, JobLookupError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from core.scheduler_store import (
    require_scheduler_store_ready,
    resolve_scheduler_job_store_url,
)

logger = logging.getLogger(__name__)


class ScheduleControlError(Exception):
    """A persisted schedule control request cannot be truthfully fulfilled."""

    def __init__(self, code: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


_SCHEDULE_SCOPE_KEYS = ("tenant_id", "workspace_id", "user_id")

_WEEKLY_TRIGGER_FIELDS = ("day_of_week", "hour", "minute", "timezone")
_WEEKLY_INT_BOUNDS = {
    "day_of_week": (0, 6),
    "hour": (0, 23),
    "minute": (0, 59),
}
_WEEKLY_LIST_LIMIT = 20
_WEEKLY_WEEKDAY_NAMES = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}


def normalize_weekly_trigger_config(trigger_config: Any) -> Dict[str, Any]:
    """Validate the opt-in weekly contract and return its canonical fields."""
    if not isinstance(trigger_config, dict):
        raise ValueError("weekly trigger_config must be an object")
    if set(trigger_config.keys()) != set(_WEEKLY_TRIGGER_FIELDS):
        raise ValueError(
            "weekly cron requires exactly day_of_week, hour, minute and "
            "timezone"
        )
    normalized: Dict[str, Any] = {}
    for field in ("day_of_week", "hour", "minute"):
        value = trigger_config.get(field)
        lower, upper = _WEEKLY_INT_BOUNDS[field]
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError(
                f"weekly {field} must be an integer from {lower} to {upper}"
            )
        normalized[field] = value
    tz = trigger_config.get("timezone")
    if not isinstance(tz, str) or not tz or tz != tz.strip():
        raise ValueError("weekly timezone must be an IANA timezone name")
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(tz)
    except Exception:
        try:
            from apscheduler.util import astimezone

            astimezone(tz)
        except Exception as exc:
            raise ValueError(
                "weekly timezone must be an IANA timezone name") from exc
    normalized["timezone"] = tz
    return normalized


def _normalize_weekly_scope(scope: Any) -> Dict[str, str]:
    if (not isinstance(scope, dict)
            or set(scope.keys()) != set(_SCHEDULE_SCOPE_KEYS)):
        raise ValueError("weekly schedule requires a complete frozen scope")
    normalized: Dict[str, str] = {}
    for key in _SCHEDULE_SCOPE_KEYS:
        value = scope.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("weekly schedule requires a complete frozen scope")
        normalized[key] = value
    return normalized


def weekly_schedule_job_id(
    frozen_scope: Dict[str, str],
    workflow_id: str,
    trigger_config: Dict[str, Any],
) -> str:
    """Deterministic ID: frozen scope + workflow_id + canonical trigger only."""
    scope = _normalize_weekly_scope(frozen_scope)
    trigger = normalize_weekly_trigger_config(trigger_config)
    if not isinstance(workflow_id, str) or not workflow_id:
        raise ValueError("weekly schedule requires a workflow_id")
    material = json.dumps(
        {
            "scope": scope,
            "workflow_id": workflow_id,
            "trigger": trigger,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "weekly_" + hashlib.sha256(material.encode("utf-8")).hexdigest()


def _freeze_weekly_input(scope: Dict[str, str]) -> Dict[str, Any]:
    from core.workflow_engine import freeze_execution_scope

    return freeze_execution_scope(
        {},
        workspace_id=scope["workspace_id"],
        tenant_id=scope["tenant_id"],
        user_id=scope["user_id"],
    )


def _weekly_cron_trigger(trigger_config: Dict[str, Any]) -> CronTrigger:
    return CronTrigger(
        day_of_week=trigger_config["day_of_week"],
        hour=trigger_config["hour"],
        minute=trigger_config["minute"],
        timezone=trigger_config["timezone"],
    )


def _cron_field_map(trigger: Any) -> Optional[Dict[str, Any]]:
    fields = getattr(trigger, "fields", None)
    if not isinstance(fields, (list, tuple)):
        return None
    names = getattr(trigger, "FIELD_NAMES", None)
    result: Dict[str, Any] = {}
    for index, field in enumerate(fields):
        name = getattr(field, "name", None)
        if not isinstance(name, str):
            if not isinstance(names, (list, tuple)) or index >= len(names):
                return None
            name = names[index]
        expressions = getattr(field, "expressions", None)
        if isinstance(expressions, (list, tuple)):
            value: Any = tuple(str(item) for item in expressions)
        else:
            value = str(field)
        result[name] = value
    return result


def _cron_trigger_matches_weekly(
    trigger: Any, trigger_config: Dict[str, Any],
) -> bool:
    if not isinstance(trigger, CronTrigger):
        return False
    expected = _weekly_cron_trigger(trigger_config)
    try:
        if (getattr(trigger, "start_date", None) is not None
                or getattr(trigger, "end_date", None) is not None
                or getattr(trigger, "jitter", None)
                != getattr(expected, "jitter", None)):
            return False
        if (str(getattr(trigger, "timezone", None))
                != str(getattr(expected, "timezone", None))):
            return False
        existing_fields = _cron_field_map(trigger)
        expected_fields = _cron_field_map(expected)
        if existing_fields is not None and expected_fields is not None:
            return existing_fields == expected_fields
        return str(trigger) == str(expected)
    except Exception:
        return False


def _single_cron_int(value: Any) -> Optional[int]:
    if not isinstance(value, tuple) or len(value) != 1:
        return None
    raw = value[0]
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        return None
    try:
        number = int(raw)
    except ValueError:
        return None
    if raw != str(number):
        return None
    return number


def _weekly_trigger_config_from_trigger(trigger: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(trigger, CronTrigger):
        return None
    fields = _cron_field_map(trigger)
    if not isinstance(fields, dict):
        return None
    hour = _single_cron_int(fields.get("hour"))
    minute = _single_cron_int(fields.get("minute"))
    day_of_week = _single_cron_int(fields.get("day_of_week"))
    if day_of_week is None:
        raw_day = fields.get("day_of_week")
        if isinstance(raw_day, tuple) and len(raw_day) == 1:
            raw_value = raw_day[0]
            if isinstance(raw_value, str):
                day_of_week = _WEEKLY_WEEKDAY_NAMES.get(raw_value.strip().lower())
    if hour is None or minute is None or day_of_week is None:
        return None
    try:
        config = normalize_weekly_trigger_config({
            "day_of_week": day_of_week,
            "hour": hour,
            "minute": minute,
            "timezone": str(getattr(trigger, "timezone", None) or ""),
        })
    except Exception:
        return None
    if not _cron_trigger_matches_weekly(trigger, config):
        return None
    return config


class WorkflowScheduler:
    """
    Manages scheduled workflow executions using APScheduler.
    Persists jobs to a SQLite database.
    """
    
    def __init__(self, db_url: Optional[str] = None):
        from core.config import get_config
        self.config = get_config()

        # The default config value is a relative SQLite URL. Anchor it to the
        # documented backend launch root so a repo-root launch and a backend/
        # launch share ONE job store (core.scheduler_store).
        self.requested_job_store_url = db_url or self.config.scheduler.job_store_url
        self.job_store_url = resolve_scheduler_job_store_url(
            self.requested_job_store_url)

        jobstores = {}
        self.using_redis_jobstore = False
        
        # Use configured job store
        if self.config.scheduler.job_store_type == 'redis' and self.config.redis.enabled:
            try:
                from apscheduler.jobstores.redis import RedisJobStore
                jobstores['default'] = RedisJobStore(
                    host=self.config.redis.host,
                    port=self.config.redis.port,
                    db=self.config.redis.db,
                    password=self.config.redis.password
                )
                self.using_redis_jobstore = True
                logger.info("WorkflowScheduler using RedisJobStore")
            except Exception as e:
                logger.warning(f"Failed to initialize RedisJobStore: {e}. Falling back to SQLAlchemy.")
                jobstores['default'] = SQLAlchemyJobStore(url=self.job_store_url)
        else:
            jobstores['default'] = SQLAlchemyJobStore(url=self.job_store_url)
            logger.info(f"WorkflowScheduler using SQLAlchemyJobStore")

        self.scheduler = AsyncIOScheduler(
            jobstores=jobstores,
            job_defaults={
                'misfire_grace_time': self.config.scheduler.misfire_grace_time,
                'coalesce': self.config.scheduler.coalesce,
                'max_instances': self.config.scheduler.max_instances
            }
        )
        self.engine = None # Will be set later to avoid circular imports
        
    def start(self):
        """Start the scheduler"""
        require_scheduler_store_ready()
        if not self.scheduler.running:
            # Start BEFORE registering System Pipelines. Registration used to
            # run first, so jobs waited in APScheduler's pending list and were
            # serialized inside start(); a job the jobstore cannot pickle then
            # escaped this method and left the whole WorkflowScheduler down
            # (2026-11-12 mounted-path blocker). With the scheduler running,
            # reschedule_system_pipelines() persists each job immediately and
            # its own exception handler keeps a bad pipeline from taking the
            # scheduler (and every workflow schedule) down with it.
            self.scheduler.start()
            self.reschedule_system_pipelines()
            logger.info("WorkflowScheduler started")

    def reschedule_system_pipelines(self):
        """Register or refresh System Pipelines (Memory Ingestion) based on settings"""
        require_scheduler_store_ready()
        try:
            from core.automation_settings import get_automation_settings
            settings = get_automation_settings().get_settings()
            pipeline_config = settings.get("pipelines", {})

            # NOTE: integrations/atom_finance_memory_pipeline was removed
            # (commit 6561cf5b8 — broken syntax + missing stripe_service dep,
            # never worked). Its dangling import here silently killed
            # rescheduling of the sales/projects pipelines too, because the
            # ImportError aborted this whole method. Re-add only if the
            # module is ever revived with working deps.
            from integrations.atom_projects_memory_pipeline import projects_pipeline
            from integrations.atom_sales_memory_pipeline import sales_pipeline

            # Presence check only. The jobs themselves must NOT reference the
            # instances: SQLAlchemyJobStore pickles bound-method `self`, and
            # each pipeline owns a LanceDBMemoryManager holding a
            # `threading.Lock`, so `pipeline.run_pipeline` raised
            # "cannot pickle '_thread.lock' object" on every start. Register
            # the module-level dispatcher with the pipeline NAME instead; the
            # singleton is resolved at fire time (see _run_system_pipeline).
            pipelines = {
                'sales': sales_pipeline,
                'projects': projects_pipeline,
            }

            for name in pipelines:
                config = pipeline_config.get(name, {})
                mode = config.get("mode", "scheduled")
                job_id = f"system_{name}_ingestion"

                if mode == "real_time":
                    # For real-time, we use a high-frequency interval (e.g., 1 minute)
                    trigger = IntervalTrigger(minutes=1)
                    logger.info(f"Setting {name} pipeline to REAL-TIME (1m interval)")
                else:
                    # Scheduled mode uses cron
                    cron_expr = config.get("cron", "*/30 * * * *")
                    trigger = CronTrigger.from_crontab(cron_expr)
                    logger.info(f"Setting {name} pipeline to SCHEDULED ({cron_expr})")

                self.scheduler.add_job(
                    _run_system_pipeline,
                    trigger,
                    id=job_id,
                    replace_existing=True,
                    args=[name],
                )

            logger.info("✓ System Memory Pipelines (Re)Scheduled")
        except Exception as e:
            logger.error(f"Error rescheduling system pipelines: {e}")
            
    def shutdown(self):
        """Shutdown the scheduler"""
        if self.scheduler.running:
            self.scheduler.shutdown()
            logger.info("WorkflowScheduler shutdown")
            
    def set_engine(self, engine):
        """Set the AutomationEngine instance"""
        self.engine = engine

    @staticmethod
    async def _execute_generated_job(
        workflow_def: Dict[str, Any], input_data: Dict[str, Any],
        authorized: bool,
        actor_user_id: Optional[str] = None,
    ) -> None:
        """Run a generated entry through its canonical SQL blueprint.

        The catalog row is only a reference. The scoped blueprint is reloaded,
        its compiler digest is recomputed, the definition is re-registered via
        the existing consumer, and the real orchestrator dispatches supported
        handlers. Mandatory HITL checkpoints inside the definition stay in the
        execution path.

        ``actor_user_id`` is the scheduling actor frozen into the persisted
        job args at schedule time; the deployment's ``owner_user_id`` is only
        a legacy fallback for jobs scheduled before that scope was captured.
        """
        from core.database import get_db_session
        from core.workflow_blueprint_service import (
            load_blueprint, project_qualified_classifier_graph, register_compiled_workflow,
        )
        from core.workflow_endpoints import (
            _compiled_from_view, _recompute_definition_digest,
        )
        from core.workflow_security import has_critical_step

        deployment = workflow_def.get("deployment") or {}
        workflow_id = str(
            deployment.get("canonical_workflow_id")
            or workflow_def.get("id") or "")
        tenant_id = str(deployment.get("tenant_id") or "default")
        workspace_id = str(deployment.get("workspace_id") or "default")
        with get_db_session() as db:
            view = load_blueprint(
                db, workflow_id=workflow_id, tenant_id=tenant_id,
                workspace_id=workspace_id)
        if view is None:
            logger.warning(
                "Scheduled generated workflow %s has no scoped blueprint; "
                "nothing was run", workflow_id)
            return
        stored_digest = str(view.get("definition_digest") or "")
        if (not stored_digest
                or _recompute_definition_digest(view) != stored_digest
                or str(deployment.get("definition_digest")) != stored_digest):
            logger.warning(
                "Scheduled generated workflow %s changed since deployment; "
                "nothing was run", workflow_id)
            return
        if not view.get("execution_ready", True):
            logger.warning(
                "Scheduled generated workflow %s is not executable; nothing "
                "was run", workflow_id)
            return
        if has_critical_step(view.get("steps") or []) and not authorized:
            logger.warning(
                "Skipping scheduled critical generated workflow %s "
                "(schedule not authorized for WORKFLOW_MANAGE)", workflow_id)
            return
        try:
            graph = project_qualified_classifier_graph(view)
        except ValueError:
            logger.warning("Scheduled classifier %s has a malformed definition", workflow_id)
            return
        if graph is not None:
            message = (input_data or {}).get("message")
            if not isinstance(message, str) or not message.strip():
                logger.warning("Scheduled classifier %s needs a text message", workflow_id)
                return
            from core.rbac_service import Permission, RBACService
            from core.workflow_endpoints import _current_read_actor
            from core.workflow_engine import get_workflow_engine

            scope = {
                "tenant_id": tenant_id, "workspace_id": workspace_id,
                "user_id": str(actor_user_id or ""),
            }
            with get_db_session() as db:
                actor = _current_read_actor(db, scope) if actor_user_id else None
                if actor is None or not RBACService.check_permission(actor, Permission.WORKFLOW_RUN):
                    logger.warning("Scheduled classifier %s has no current run authority", workflow_id)
                    return
            await get_workflow_engine().start_workflow(graph, input_data, scope=scope)
            return
        if not register_compiled_workflow(_compiled_from_view(view)):
            logger.warning(
                "Scheduled generated workflow %s could not be registered; "
                "nothing was run", workflow_id)
            return
        from advanced_workflow_orchestrator import get_orchestrator
        await get_orchestrator().execute_workflow(
            workflow_id,
            input_data or {},
            execution_context={
                "tenant_id": tenant_id,
                "workspace_id": workspace_id,
                "user_id": (
                    actor_user_id
                    or str(deployment.get("owner_user_id") or "") or None),
            },
        )

    @staticmethod
    async def _execute_job(
        workflow_id: str,
        input_data: Dict[str, Any] = None,
        authorized: bool = False,
        *,
        _history_incomplete: bool = False,
    ):
        """Internal job function to execute a workflow.

        R69: the schedule caller decides whether the scheduler may run critical
        definitions (steps or AutomationEngine nodes). Critical executions only
        fire when the scheduling user held WORKFLOW_MANAGE at schedule time —
        otherwise the fire is a no-op.

        ``_history_incomplete`` is a persisted private warning marker for a
        failed schedule-history write; it is accepted and ignored here and is
        never forwarded to the workflow.
        """
        logger.info(f"Executing scheduled workflow: {workflow_id}")

        try:
            # Load workflows
            from core.workflow_endpoints import load_workflows
            from core.workflow_security import (
                has_critical_automation_nodes,
                has_critical_definition,
            )
            from core.workflow_engine import frozen_execution_scope

            # The deferred fire has no request principal. The only trusted
            # actor is the scope frozen into the persisted job args by the
            # authenticated schedule route; plain job input keys are never
            # identity.
            frozen_scope = frozen_execution_scope(input_data)

            workflows = load_workflows()
            workflow_def = next((w for w in workflows if w.get('id') == workflow_id or w.get('workflow_id') == workflow_id), None)
            template_confirmed_absent = False
            if workflow_def is None:
                # DB templates (WorkflowTemplate) live outside workflows.json but
                # are schedulable — resolve them so the scheduled job actually
                # fires. A complete frozen scope is revalidated against the
                # current user (active state, exact tenant/workspace and view
                # permission) through the shared read-actor check. Incomplete
                # legacy identity stays anonymous, so only public/catalog
                # definitions remain resolvable with actor=None.
                from core.database import get_db_session
                from core.workflow_endpoints import (
                    _current_read_actor, _load_template_definition,
                )

                with get_db_session() as db:
                    actor = None
                    if all(
                            str(frozen_scope.get(key) or "").strip()
                            for key in ("tenant_id", "workspace_id",
                                        "user_id")):
                        actor = _current_read_actor(db, frozen_scope)
                    workflow_def = _load_template_definition(
                        workflow_id, user=actor, db=db)
                    if workflow_def is None:
                        # A resolver miss does not prove the definition is gone:
                        # it also covers a private template the frozen actor may
                        # not read. Only a successful DB check that positively
                        # finds no WorkflowTemplate row permits cleanup below.
                        try:
                            from core.models import WorkflowTemplate

                            template_confirmed_absent = (
                                db.query(WorkflowTemplate)
                                .filter(
                                    WorkflowTemplate.id == workflow_id)
                                .first() is None)
                        except Exception as existence_err:
                            logger.warning(
                                "Could not verify whether template %s still "
                                "exists; leaving existing schedules intact: %s",
                                workflow_id, existence_err,
                            )
                            template_confirmed_absent = False

            if workflow_def:
                deployment = workflow_def.get("deployment")
                if (isinstance(deployment, dict)
                        and deployment.get("canonical_workflow_id")):
                    await WorkflowScheduler._execute_generated_job(
                        workflow_def, input_data or {}, authorized,
                        actor_user_id=frozen_scope.get("user_id"))
                    return
                # R69: skip critical definitions (orchestrator steps OR
                # AutomationEngine nodes) unless the scheduler was authorized.
                if (has_critical_definition(workflow_def) or has_critical_automation_nodes(workflow_def)) and not authorized:
                    logger.warning(
                        "Skipping scheduled critical workflow %s (schedule not authorized for WORKFLOW_MANAGE)",
                        workflow_id,
                    )
                    return
                # Catalog templates are admitted through the same canonical
                # preflight as the schedule/execute routes. Recheck at fire
                # time because engine/catalog availability may have changed
                # since the job was installed. Unsupported input is skipped
                # with a warning; existing schedules are left intact.
                if workflow_def.get("_template_catalog"):
                    from core.workflow_endpoints import _resolve_workflow_steps
                    from core.workflow_template_preflight import (
                        preflight_template_steps,
                    )

                    blockers = preflight_template_steps(
                        _resolve_workflow_steps(workflow_def),
                        target="workflow_engine",
                    )
                    if blockers:
                        logger.warning(
                            "Skipping scheduled catalog template %s: "
                            "unsupported steps %s; nothing was run",
                            workflow_id,
                            [blocker.as_dict() for blocker in blockers],
                        )
                        return
                # Route through the durable WorkflowEngine so scheduled
                # executions persist to the DB WorkflowExecution table and
                # appear in the Executions tab — the legacy AutomationEngine
                # only wrote executions.json.
                from core.workflow_engine import get_workflow_engine
                engine = get_workflow_engine()
                execution_id = await engine.start_workflow(
                    workflow_def, input_data or {},
                    scope=frozen_scope or None)
                logger.info(f"Scheduled execution {execution_id} started")
            else:
                # A resolver miss is not proof that the template is gone: it
                # also covers a private template the frozen actor may not read,
                # and a DB failure has the same shape. Deleting jobs in those
                # cases would remove other owners' schedules (or every schedule
                # during an outage), so only a confirmed-absent definition is
                # eligible for the original dead-schedule cleanup.
                if not template_confirmed_absent:
                    logger.warning(
                        "Scheduled workflow %s was not found or is not "
                        "authorized for its frozen actor; leaving existing "
                        "schedules intact",
                        workflow_id,
                    )
                    return
                # Self-heal (2026-09-05): the definition is gone (deleted
                # workflow/template) — remove every scheduled job still
                # pointing at it. Without this, a dead ID kept erroring on
                # every fire forever (8 such IDs in the live jobstore).
                try:
                    dead = [
                        job.id
                        for job in workflow_scheduler.scheduler.get_jobs()
                        if getattr(job, "args", None) and job.args[0] == workflow_id
                    ]
                    for dead_id in dead:
                        workflow_scheduler.scheduler.remove_job(dead_id)
                    logger.warning(
                        "Scheduled workflow %s not found — removed %d dead schedule(s): %s",
                        workflow_id, len(dead), dead,
                    )
                except Exception as cleanup_err:
                    logger.error(
                        "Scheduled workflow %s not found (dead-schedule cleanup failed: %s)",
                        workflow_id, cleanup_err,
                    )

        except Exception as e:
            logger.error(f"Error executing scheduled workflow {workflow_id}: {e}")

    def schedule_workflow(self, workflow_id: str, trigger_type: str, trigger_config: Dict[str, Any], input_data: Dict[str, Any] = None, authorized: bool = False) -> str:
        """
        Schedule a workflow execution.

        Args:
            workflow_id: ID of the workflow to schedule
            trigger_type: 'cron', 'interval', or 'date'
            trigger_config: Configuration for the trigger (e.g. cron expression)
            input_data: Optional input data for the workflow
            authorized: R69 — True only when the scheduling user held
                WORKFLOW_MANAGE, allowing critical definitions to fire.

        Returns:
            job_id: The ID of the scheduled job
        """
        require_scheduler_store_ready()
        job_id = f"job_{workflow_id}_{datetime.now().timestamp()}"

        trigger = None
        if trigger_type == 'cron':
            # The schedule page submits the conventional single cron string as
            # {"cron_expr": "..."}; feed that through from_crontab() instead of
            # passing it to CronTrigger(**...) (which has no cron_expr keyword).
            # Keep the APScheduler field-based form working, but never merge the
            # two shapes: a mixed config is ambiguous and used to raise a bare
            # TypeError from CronTrigger(**trigger_config).
            if (isinstance(trigger_config, dict)
                    and 'cron_expr' in trigger_config):
                cron_expr = trigger_config['cron_expr']
                if len(trigger_config) != 1:
                    raise ValueError(
                        "cron_expr cannot be combined with other trigger "
                        "fields; provide either cron_expr alone or "
                        "APScheduler cron fields")
                if not isinstance(cron_expr, str) or not cron_expr.strip():
                    raise ValueError("cron_expr must be a non-empty string")
                trigger = CronTrigger.from_crontab(cron_expr.strip())
            else:
                trigger = CronTrigger(**trigger_config)
        elif trigger_type == 'interval':
            trigger = IntervalTrigger(**trigger_config)
        elif trigger_type == 'date':
            trigger = DateTrigger(**trigger_config)
        else:
            raise ValueError(f"Unsupported trigger type: {trigger_type}")

        self.scheduler.add_job(
            self._execute_job,
            trigger=trigger,
            args=[workflow_id, input_data, authorized],
            id=job_id,
            replace_existing=True
        )
        return job_id

    def _is_verified_weekly_job(
        self,
        job: Any,
        *,
        job_id: str,
        workflow_id: str,
        trigger_config: Dict[str, Any],
        expected_scope: Dict[str, str],
    ) -> bool:
        if job is None or str(getattr(job, "id", "")) != job_id:
            return False
        try:
            callback = job.func
        except Exception:
            return False
        if not self._is_workflow_callback(callback):
            return False
        trigger = getattr(job, "trigger", None)
        if not _cron_trigger_matches_weekly(trigger, trigger_config):
            return False
        args = getattr(job, "args", None)
        if not isinstance(args, (list, tuple)) or len(args) != 3:
            return False
        job_workflow_id, input_data, authorized = args
        if (not isinstance(job_workflow_id, str)
                or job_workflow_id != workflow_id):
            return False
        if type(authorized) is not bool or not isinstance(input_data, dict):
            return False
        from core.workflow_engine import frozen_execution_scope

        try:
            scope = frozen_execution_scope(input_data)
            if _normalize_weekly_scope(scope) != expected_scope:
                return False
            if input_data != _freeze_weekly_input(expected_scope):
                return False
        except Exception:
            return False
        return True

    def _verified_weekly_job_id(
        self,
        workflow_id: str,
        trigger_config: Dict[str, Any],
        expected_scope: Dict[str, str],
    ) -> Optional[str]:
        self._require_started_scheduler()
        scope = _normalize_weekly_scope(expected_scope)
        normalized_trigger = normalize_weekly_trigger_config(trigger_config)
        job_id = weekly_schedule_job_id(scope, workflow_id, normalized_trigger)
        try:
            job = self.scheduler.get_job(job_id)
        except JobLookupError:
            job = None
        if not self._is_verified_weekly_job(
            job,
            job_id=job_id,
            workflow_id=workflow_id,
            trigger_config=normalized_trigger,
            expected_scope=scope,
        ):
            return None
        return job_id

    def schedule_weekly_workflow(
        self,
        workflow_id: str,
        trigger_config: Dict[str, Any],
        frozen_scope: Dict[str, str],
        authorized: bool = False,
        critical: bool = False,
        *,
        return_created: bool = False,
    ):
        """Create the deterministic weekly job once, or verify/reuse it."""
        require_scheduler_store_ready()
        scope = _normalize_weekly_scope(frozen_scope)
        normalized_trigger = normalize_weekly_trigger_config(trigger_config)
        self._require_started_scheduler()
        job_id = weekly_schedule_job_id(scope, workflow_id, normalized_trigger)
        input_data = _freeze_weekly_input(scope)
        trigger = _weekly_cron_trigger(normalized_trigger)
        try:
            self.scheduler.add_job(
                self._execute_job,
                trigger=trigger,
                args=[workflow_id, input_data, bool(authorized)],
                id=job_id,
                replace_existing=False,
            )
        except ConflictingIdError:
            existing_id = self._verified_weekly_job_id(
                workflow_id, normalized_trigger, scope)
            if existing_id is None:
                raise ScheduleControlError(
                    "schedule_conflict",
                    "A different schedule already uses this weekly job ID",
                    409,
                )
            if critical:
                try:
                    existing_job = self.scheduler.get_job(existing_id)
                except JobLookupError:
                    existing_job = None
                existing_args = getattr(existing_job, "args", None)
                existing_authorized = False
                if (isinstance(existing_args, (list, tuple))
                        and len(existing_args) == 3
                        and type(existing_args[2]) is bool):
                    existing_authorized = existing_args[2]
                if not existing_authorized:
                    # Reusing this job would leave a critical workflow
                    # permanently unauthorized even though the caller now
                    # holds WORKFLOW_MANAGE. Refuse without mutating the
                    # existing job (including its paused state or authority).
                    raise ScheduleControlError(
                        "schedule_conflict",
                        "This critical weekly workflow is already scheduled "
                        "without WORKFLOW_MANAGE authorization and that job "
                        "cannot be reused; remove the existing schedule and "
                        "reschedule it to authorize future runs.",
                        409,
                    )
            return (existing_id, False) if return_created else existing_id
        return (job_id, True) if return_created else job_id

    def find_weekly_workflow_schedule(
        self,
        workflow_id: str,
        trigger_config: Dict[str, Any],
        frozen_scope: Dict[str, str],
    ) -> Optional[str]:
        """Return the exact current scoped weekly job ID, if it exists."""
        require_scheduler_store_ready()
        return self._verified_weekly_job_id(
            workflow_id, trigger_config, _normalize_weekly_scope(frozen_scope))

    def list_weekly_workflow_schedules(
        self,
        workflow_id: str,
        frozen_scope: Dict[str, str],
    ) -> Dict[str, Any]:
        """List current verified scoped weekly schedules for one workflow."""
        require_scheduler_store_ready()
        self._require_started_scheduler()
        scope = _normalize_weekly_scope(frozen_scope)
        if not isinstance(workflow_id, str) or not workflow_id:
            raise ValueError("weekly schedule requires a workflow_id")
        schedules = []
        for job in self.scheduler.get_jobs():
            job_id = getattr(job, "id", None)
            if not isinstance(job_id, str) or not job_id.startswith("weekly_"):
                continue
            trigger_config = _weekly_trigger_config_from_trigger(
                getattr(job, "trigger", None))
            if trigger_config is None:
                continue
            try:
                expected_job_id = weekly_schedule_job_id(
                    scope, workflow_id, trigger_config)
            except Exception:
                continue
            if job_id != expected_job_id:
                continue
            if not self._is_verified_weekly_job(
                job,
                job_id=expected_job_id,
                workflow_id=workflow_id,
                trigger_config=trigger_config,
                expected_scope=scope,
            ):
                continue
            schedules.append({
                "job_id": expected_job_id,
                "day_of_week": trigger_config["day_of_week"],
                "hour": trigger_config["hour"],
                "minute": trigger_config["minute"],
                "timezone": trigger_config["timezone"],
            })
        schedules.sort(key=lambda item: (
            item["day_of_week"], item["hour"], item["minute"],
            item["timezone"], item["job_id"]))
        truncated = len(schedules) > _WEEKLY_LIST_LIMIT
        return {
            "schedules": schedules[:_WEEKLY_LIST_LIMIT],
            "truncated": truncated,
        }

    def schedule_workflow_cron(self, job_id: str, workflow_id: str, cron_expression: str, authorized: bool = False):
        """Schedule a workflow using cron expression"""
        require_scheduler_store_ready()
        self.scheduler.add_job(
            self._execute_job,
            CronTrigger.from_crontab(cron_expression),
            args=[workflow_id, None, authorized],
            id=job_id,
            replace_existing=True
        )
        logger.info(f"Scheduled cron job {job_id} for workflow {workflow_id}: {cron_expression}")
        return job_id

    def schedule_workflow_interval(self, job_id: str, workflow_id: str, interval_minutes: int, authorized: bool = False):
        """Schedule a workflow using interval"""
        require_scheduler_store_ready()
        self.scheduler.add_job(
            self._execute_job,
            IntervalTrigger(minutes=interval_minutes),
            args=[workflow_id, None, authorized],
            id=job_id,
            replace_existing=True
        )
        logger.info(f"Scheduled interval job {job_id} for workflow {workflow_id}: {interval_minutes}m")
        return job_id

    def schedule_workflow_once(self, job_id: str, workflow_id: str, run_date: str, authorized: bool = False):
        """Schedule a workflow once at a specific date"""
        require_scheduler_store_ready()
        self.scheduler.add_job(
            self._execute_job,
            DateTrigger(run_date=run_date),
            args=[workflow_id, None, authorized],
            id=job_id,
            replace_existing=True
        )
        logger.info(f"Scheduled one-time job {job_id} for workflow {workflow_id} at {run_date}")
        return job_id

    def remove_job(self, job_id: str) -> bool:
        """Remove a scheduled job"""
        require_scheduler_store_ready()
        try:
            self.scheduler.remove_job(job_id)
            logger.info(f"Removed job {job_id}")
            return True
        except Exception:
            return False
        
        logger.info(f"Scheduled workflow {workflow_id} with {trigger_type} trigger (Job ID: {job_id})")
        return job_id

    def remove_schedule(self, job_id: str):
        """Remove a scheduled job"""
        require_scheduler_store_ready()
        try:
            self.scheduler.remove_job(job_id)
            logger.info(f"Removed job {job_id}")
        except Exception as e:
            logger.error(f"Error removing job {job_id}: {e}")

    def _require_started_scheduler(self) -> None:
        require_scheduler_store_ready()
        if not getattr(self.scheduler, "running", False):
            raise ScheduleControlError(
                "scheduler_not_running",
                "The scheduler must be started before schedule state can be "
                "read or changed.",
                503,
            )

    @staticmethod
    def _plain_callback(value: Any) -> Any:
        if isinstance(value, staticmethod):
            value = value.__func__
        return getattr(value, "__func__", value)

    def _is_workflow_callback(self, callback: Any) -> bool:
        actual = self._plain_callback(callback)
        if actual is None:
            return False
        candidates = []
        raw_class_callback = inspect.getattr_static(
            type(self), "_execute_job", None)
        if raw_class_callback is not None:
            candidates.append(self._plain_callback(raw_class_callback))
        if _DEFAULT_WORKFLOW_JOB_CALLBACK is not None:
            candidates.append(_DEFAULT_WORKFLOW_JOB_CALLBACK)
        instance_callback = getattr(self, "__dict__", {}).get("_execute_job")
        if instance_callback is not None:
            candidates.append(self._plain_callback(instance_callback))
        return any(
            candidate is actual for candidate in candidates
            if candidate is not None)

    def _load_controlled_job(
        self,
        job_id: str,
        workflow_id: str,
        expected_scope: Optional[Dict[str, str]] = None,
    ):
        """Load and validate one existing recurring, scoped workflow job."""
        self._require_started_scheduler()
        if not isinstance(job_id, str) or not job_id.strip():
            raise ScheduleControlError(
                "schedule_not_found", "Schedule not found", 404)
        try:
            job = self.scheduler.get_job(job_id)
        except JobLookupError:
            job = None
        if job is None or str(job.id).startswith("system_"):
            raise ScheduleControlError(
                "schedule_not_found", "Schedule not found", 404)

        try:
            callback = job.func
        except Exception:
            callback = None
        if not self._is_workflow_callback(callback):
            raise ScheduleControlError(
                "schedule_not_eligible",
                "Schedule is not a workflow schedule", 404)

        trigger = getattr(job, "trigger", None)
        if trigger is None or isinstance(trigger, DateTrigger):
            raise ScheduleControlError(
                "schedule_not_recurring",
                "Schedule is not a recurring workflow schedule", 404)

        args = getattr(job, "args", None)
        if not isinstance(args, (list, tuple)) or len(args) not in (2, 3):
            raise ScheduleControlError(
                "schedule_not_eligible",
                "Schedule is not a scoped workflow schedule", 404)
        job_workflow_id, input_data = args[0], args[1]
        authorized = args[2] if len(args) == 3 else False
        if (not isinstance(job_workflow_id, str)
                or job_workflow_id != workflow_id):
            raise ScheduleControlError(
                "schedule_not_found", "Schedule not found", 404)
        if type(authorized) is not bool or not isinstance(input_data, dict):
            raise ScheduleControlError(
                "schedule_not_eligible",
                "Schedule is not a scoped workflow schedule", 404)

        from core.workflow_engine import frozen_execution_scope

        scope = frozen_execution_scope(input_data)
        if (not isinstance(scope, dict)
                or set(scope.keys()) != set(_SCHEDULE_SCOPE_KEYS)
                or any(
                    not isinstance(scope.get(key), str)
                    or not scope.get(key, "").strip()
                    for key in _SCHEDULE_SCOPE_KEYS)):
            raise ScheduleControlError(
                "schedule_unscoped",
                "Schedule has no complete frozen caller scope", 404)
        if expected_scope is not None and scope != expected_scope:
            raise ScheduleControlError(
                "schedule_scope_mismatch", "Schedule not found", 404)
        return job, dict(scope), input_data, authorized

    @staticmethod
    def _schedule_readback(job) -> Dict[str, Any]:
        next_run = getattr(job, "next_run_time", None)
        args = getattr(job, "args", None)
        workflow_id = None
        if (isinstance(args, (list, tuple)) and args
                and isinstance(args[0], str)):
            workflow_id = args[0]
        return {
            "job_id": job.id,
            "workflow_id": workflow_id,
            "state": "paused" if next_run is None else "active",
            "next_run_time": (
                next_run.isoformat() if next_run is not None else None),
        }

    @staticmethod
    def _history_incomplete(job: Any) -> bool:
        kwargs = getattr(job, "kwargs", None)
        return (
            isinstance(kwargs, dict)
            and kwargs.get("_history_incomplete") is True
        )

    def mark_workflow_schedule_history_incomplete(
        self,
        job_id: str,
        workflow_id: str,
        expected_scope: Optional[Dict[str, str]] = None,
    ) -> None:
        """Persist an audit-gap warning in private job kwargs only.

        The job must pass the same frozen-scope workflow checks as the other
        schedule controls. Only ``kwargs`` is changed, so args, input,
        trigger, authority, paused state and next run stay untouched.
        """
        job, _, _, _ = self._load_controlled_job(
            job_id, workflow_id, expected_scope)
        if self._history_incomplete(job):
            return
        kwargs = getattr(job, "kwargs", None)
        updated_kwargs = dict(kwargs) if isinstance(kwargs, dict) else {}
        updated_kwargs["_history_incomplete"] = True
        self.scheduler.modify_job(job_id, kwargs=updated_kwargs)

    def inspect_workflow_schedule_control(
        self, job_id: str, workflow_id: str,
    ) -> Dict[str, Any]:
        """Read back an eligible job plus internal admission metadata."""
        job, scope, input_data, authorized = self._load_controlled_job(
            job_id, workflow_id)
        readback = self._schedule_readback(job)
        readback.update(
            scope=scope, input_data=input_data, authorized=authorized,
            history_incomplete=self._history_incomplete(job))
        return readback

    def get_workflow_schedule(
        self, job_id: str, workflow_id: str,
    ) -> Dict[str, Any]:
        """Read back the persisted state of one eligible workflow schedule."""
        job, _, _, _ = self._load_controlled_job(job_id, workflow_id)
        return self._schedule_readback(job)

    def pause_workflow_schedule(
        self,
        job_id: str,
        workflow_id: str,
        expected_scope: Optional[Dict[str, str]] = None,
        *,
        return_changed: bool = False,
    ):
        """Pause an eligible workflow job in place and confirm persisted state."""
        job, _, _, _ = self._load_controlled_job(
            job_id, workflow_id, expected_scope)
        changed = getattr(job, "next_run_time", None) is not None
        if changed:
            try:
                self.scheduler.pause_job(job_id)
            except JobLookupError as exc:
                raise ScheduleControlError(
                    "schedule_not_found", "Schedule not found", 404) from exc
        confirmed, _, _, _ = self._load_controlled_job(
            job_id, workflow_id, expected_scope)
        if getattr(confirmed, "next_run_time", None) is not None:
            raise ScheduleControlError(
                "schedule_state_unconfirmed",
                "Pause was not persisted; schedule state was not reported.",
                409,
            )
        result = self._schedule_readback(confirmed)
        return (result, changed) if return_changed else result

    def resume_workflow_schedule(
        self,
        job_id: str,
        workflow_id: str,
        expected_scope: Optional[Dict[str, str]] = None,
        *,
        return_changed: bool = False,
    ):
        """Resume an eligible paused job at its next future run, in place."""
        job, _, _, _ = self._load_controlled_job(
            job_id, workflow_id, expected_scope)
        if getattr(job, "next_run_time", None) is not None:
            result = self._schedule_readback(job)
            return (result, False) if return_changed else result

        now = datetime.now(
            getattr(self.scheduler, "timezone", None) or timezone.utc)
        try:
            future = job.trigger.get_next_fire_time(None, now)
        except Exception as exc:
            raise ScheduleControlError(
                "schedule_no_future_run",
                "Schedule has no future run time; it remains paused.",
                409,
            ) from exc
        try:
            no_future = future is None or future < now
        except TypeError:
            no_future = future is None
        if no_future:
            raise ScheduleControlError(
                "schedule_no_future_run",
                "Schedule has no future run time; it remains paused.",
                409,
            )
        try:
            self.scheduler.resume_job(job_id)
        except JobLookupError as exc:
            raise ScheduleControlError(
                "schedule_not_found", "Schedule not found", 404) from exc

        confirmed, _, _, _ = self._load_controlled_job(
            job_id, workflow_id, expected_scope)
        next_run = getattr(confirmed, "next_run_time", None)
        if next_run is None:
            raise ScheduleControlError(
                "schedule_state_unconfirmed",
                "Resume was not persisted; schedule remains paused.",
                409,
            )
        result = self._schedule_readback(confirmed)
        return (result, True) if return_changed else result

    def list_jobs(self) -> List[Dict[str, Any]]:
        """List all scheduled jobs.

        ``next_run_time`` exists on an APScheduler Job only after the
        scheduler has started; a job added while the scheduler is stopped
        (ENABLE_SCHEDULER=false, or during startup) has no such attribute.
        The old direct access raised AttributeError and turned the whole
        "My scheduled workflows" panel into a 500.
        """
        require_scheduler_store_ready()
        jobs = []
        for job in self.scheduler.get_jobs():
            next_run = getattr(job, "next_run_time", None)
            workflow_id = None
            args = list(getattr(job, "args", None) or [])
            if args and isinstance(args[0], str):
                workflow_id = args[0]
            jobs.append({
                "id": job.id,
                "workflow_id": workflow_id,
                "next_run_time": next_run.isoformat() if next_run else None,
                "trigger": str(job.trigger)
            })
        return jobs


_DEFAULT_WORKFLOW_JOB_CALLBACK = WorkflowScheduler._plain_callback(
    WorkflowScheduler.__dict__.get("_execute_job"))


# ========================================================================
# System Pipeline job dispatch
#
# SQLAlchemyJobStore pickles job args, and the pipeline instances own a
# LanceDBMemoryManager with a `threading.Lock` — unpicklable by design. Jobs
# therefore persist this module-level callable plus the pipeline *name* only,
# and resolve the live singleton when the job fires (the instance is a
# process-wide singleton anyway, so a persisted copy would be stale even if
# it could be serialized).
# ========================================================================

_SYSTEM_PIPELINE_TARGETS = {
    'sales': ('integrations.atom_sales_memory_pipeline', 'sales_pipeline'),
    'projects': ('integrations.atom_projects_memory_pipeline', 'projects_pipeline'),
}


async def _run_system_pipeline(name: str) -> None:
    """Run one System Memory Pipeline by name (picklable job target)."""
    module_name, attribute = _SYSTEM_PIPELINE_TARGETS[name]
    pipeline = getattr(importlib.import_module(module_name), attribute)
    await pipeline.run_pipeline()


# Global instance
workflow_scheduler = WorkflowScheduler()
