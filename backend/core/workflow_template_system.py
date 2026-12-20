"""
Workflow Template System
Advanced template management for reusable workflow components and patterns
"""

from datetime import datetime
from enum import Enum
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
import uuid
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.workflow_catalog_path import workflow_template_storage_dir
from core.workflow_template_storage import (
    _atomic_replace,
    _read_payload,
    _safe_template_id,
    _template_bytes,
    _template_lock,
    _template_path,
)

logger = logging.getLogger(__name__)

class TemplateCategory(str, Enum):
    AUTOMATION = "automation"
    DATA_PROCESSING = "data_processing"
    AI_ML = "ai_ml"
    BUSINESS = "business"
    INTEGRATION = "integration"
    MONITORING = "monitoring"
    REPORTING = "reporting"
    SECURITY = "security"
    GENERAL = "general"

class TemplateComplexity(str, Enum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"

class TemplateParameter(BaseModel):
    """Template parameter definition"""
    name: str
    label: Optional[str] = None
    description: Optional[str] = None
    type: str = "string"
    required: bool = True
    default_value: Any = None
    options: List[str] = []
    validation_rules: Dict[str, Any] = {}
    help_text: Optional[str] = None
    example_value: Optional[Any] = None

    @field_validator('label', 'description', mode='before')
    @classmethod
    def set_defaults(cls, v):
        return v or 'Parameter'

class TemplateStep(BaseModel):
    """Template step definition"""
    step_id: str = Field(..., alias="id")
    name: str
    description: str = "Workflow step"
    step_type: str = "action"
    service: Optional[str] = None
    action: Optional[str] = None
    parameters: Union[List[TemplateParameter], Dict[str, Any]] = []
    condition: Optional[str] = None
    depends_on: List[str] = []
    estimated_duration: int = 60  # seconds
    is_optional: bool = False
    retry_config: Dict[str, Any] = {}

    model_config = ConfigDict(populate_by_name=True)

    @field_validator('depends_on')
    @classmethod
    def validate_dependencies(cls, v):
        """Ensure dependency chains don't create cycles"""
        # Basic validation - more complex cycle detection would be done at template level
        return v

class WorkflowTemplate(BaseModel):
    """Comprehensive workflow template definition"""
    template_id: str = Field(default_factory=lambda: f"template_{uuid.uuid4().hex[:12]}")
    name: str
    description: str
    category: TemplateCategory
    complexity: TemplateComplexity
    tags: List[str] = []

    # Template configuration
    version: str = "1.0.0"
    author: str = "System"
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    # Template content
    inputs: List[TemplateParameter] = []
    steps: List[TemplateStep] = []
    output_schema: Dict[str, Any] = {}

    # Usage tracking
    usage_count: int = 0
    rating: float = 0.0
    review_count: int = 0

    # Metadata
    estimated_total_duration: int = 0  # seconds
    prerequisites: List[str] = []
    dependencies: List[str] = []  # External services/APIs required
    permissions: List[str] = []  # Required permissions

    # Template customization
    is_public: bool = False
    is_featured: bool = False
    license: str = "MIT"

    @field_validator('steps')
    @classmethod
    def validate_step_connections(cls, v):
        """Validate that step dependencies are valid"""
        step_ids = {step.step_id for step in v}

        for step in v:
            for dependency in step.depends_on:
                if dependency not in step_ids:
                    raise ValueError(f"Step {step.step_id} depends on non-existent step {dependency}")

        return v

    def calculate_estimated_duration(self):
        """Calculate total estimated duration"""
        self.estimated_total_duration = sum(
            step.estimated_duration if hasattr(step, 'estimated_duration') 
            else step.get('estimated_duration', 60) 
            for step in self.steps
        )
        return self.estimated_total_duration

    def add_usage(self):
        """Increment usage count"""
        self.usage_count += 1
        self.updated_at = datetime.now()

    def update_rating(self, new_rating: float):
        """Update template rating"""
        if self.review_count == 0:
            self.rating = new_rating
        else:
            self.rating = ((self.rating * self.review_count) + new_rating) / (self.review_count + 1)
        self.review_count += 1
        self.updated_at = datetime.now()

class TemplateMarketplace(BaseModel):
    """Template marketplace for sharing and discovering templates"""
    templates: Dict[str, WorkflowTemplate] = {}
    categories: Dict[str, List[str]] = {cat.value: [] for cat in TemplateCategory}
    tags_index: Dict[str, List[str]] = {}
    search_index: Dict[str, List[str]] = {}

    model_config = ConfigDict(arbitrary_types_allowed=True)

def normalize_template_execution_definition(template: Any) -> Dict[str, Any]:
    """Normalize a file-backed template record into an executable definition.

    Both the Workflows-list executor (``_load_template_definition``) and the
    editor's canonical dispatch path must hand the engine the same step
    contract: ``id``/``service``/``action``/``type``/``parameters``. Keep the
    normalization in one place so those two execution surfaces cannot drift.

    Declared (list-shaped) parameters bind to execution inputs through the
    engine's ``${input.<name>}`` convention, preferring the declared default
    when one exists. Dict-shaped parameters are already executable and pass
    through unchanged. Plain dict steps are accepted as well as the pydantic
    ``TemplateStep`` rows the manager normally stores.
    """

    if isinstance(template, dict):
        template_id = template.get("template_id") or template.get("id")
        template_name = template.get("name") or ""
        description = template.get("description") or ""
        raw_steps = template.get("steps") or []
    else:
        template_id = getattr(template, "template_id", None)
        template_name = getattr(template, "name", None) or ""
        description = getattr(template, "description", None) or ""
        raw_steps = getattr(template, "steps", None) or []

    steps = []
    for step in raw_steps:
        if isinstance(step, dict):
            step_id = step.get("step_id") or step.get("id")
            step_name = step.get("name") or step_id
            step_type = step.get("step_type") or step.get("type") or "action"
            service = step.get("service")
            action = step.get("action")
            params = step.get("parameters")
            depends_on = step.get("depends_on") or []
            condition = step.get("condition")
        else:
            step_id = getattr(step, "step_id", None)
            step_name = getattr(step, "name", None) or step_id
            step_type = getattr(step, "step_type", None) or "action"
            service = getattr(step, "service", None)
            action = getattr(step, "action", None)
            params = getattr(step, "parameters", None)
            depends_on = getattr(step, "depends_on", None) or []
            condition = getattr(step, "condition", None)

        if isinstance(params, list):
            bound: Dict[str, Any] = {}
            for parameter in params:
                if isinstance(parameter, dict):
                    param_name = parameter.get("name")
                    param_default = parameter.get("default_value")
                else:
                    param_name = getattr(parameter, "name", None)
                    param_default = getattr(parameter, "default_value", None)
                if not param_name:
                    continue
                bound[str(param_name)] = (
                    param_default
                    if param_default is not None
                    else f"${{input.{param_name}}}"
                )
            params = bound
        elif not isinstance(params, dict):
            params = {}

        steps.append({
            "id": step_id,
            "name": step_name,
            "service": service or "default",
            "action": action or "default",
            "type": step_type or "action",
            "parameters": params or {},
            "depends_on": depends_on,
            "condition": condition,
        })

    return {
        "id": template_id,
        "name": template_name,
        "description": description,
        "steps": steps,
        # Internal provenance marker: execution admission applies to catalog
        # templates, not to ordinary stored workflows.
        "_template_catalog": True,
    }


_DEFAULT_TEMPLATE_DIR = object()


class WorkflowTemplateManager:
    """Manages workflow templates, marketplace, and template operations"""

    def __init__(self, template_dir: Any = _DEFAULT_TEMPLATE_DIR):
        configured_default = False
        if template_dir is _DEFAULT_TEMPLATE_DIR:
            configured_dir = workflow_template_storage_dir()
            if configured_dir is None:
                template_dir = "workflow_templates"
            else:
                template_dir = configured_dir
                configured_default = True

        self._configured_storage = configured_default
        self.template_dir = Path(template_dir)
        self.template_dir.mkdir(parents=True, exist_ok=True)

        self.templates: Dict[str, WorkflowTemplate] = {}
        self.marketplace = TemplateMarketplace()
        self.template_files: Dict[str, Path] = {}
        self._configured_conflicts: Dict[str, List[Path]] = {}

        if self._configured_storage:
            self._seed_bundled_templates()

        # Load existing templates
        self.load_templates()
        self.load_built_in_templates()

        logger.info(f"Template manager initialized with {len(self.templates)} templates")

    def _bundled_template_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "workflow_templates"

    def _configured_marker_path(self, template_id: str) -> Optional[Path]:
        safe_id = _safe_template_id(template_id)
        if safe_id is None:
            return None
        return self.template_dir / f".{safe_id}.initialized"

    def _configured_template_claims(self, template_id: str) -> List[tuple]:
        """Inspect configured destination read-only for files claiming an ID."""
        if not self.template_dir.exists():
            return []
        claims: List[tuple] = []
        for path in sorted(self.template_dir.glob("*.json")):
            payload = _read_payload(path)
            claimed_id = (
                payload.get("template_id") if isinstance(payload, dict) else None
            )
            if path.stem == template_id or claimed_id == template_id:
                canonical = (
                    path.stem == template_id
                    and isinstance(claimed_id, str)
                    and claimed_id == template_id
                    and _safe_template_id(claimed_id) == template_id
                )
                claims.append((path, payload, canonical))
        return claims

    def _configured_claim_conflict(
        self, template_id: str, claims: List[tuple]
    ) -> List[Path]:
        if not claims:
            return []
        if len(claims) != 1:
            return [entry[0] for entry in claims]
        path, payload, canonical = claims[0]
        if not canonical or not isinstance(payload, dict):
            return [path]
        try:
            WorkflowTemplate(**payload)
        except Exception:  # noqa: BLE001 — invalid canonical is not loadable
            return [path]
        return []

    def _configured_conflict_paths(self, template_id: str) -> List[Path]:
        return self._configured_claim_conflict(
            template_id, self._configured_template_claims(template_id))

    def _report_configured_conflict(
        self, template_id: str, paths: List[Path], reason: str,
    ) -> None:
        expected = _template_path(self.template_dir, template_id)
        expected_name = (
            expected.name if expected is not None else f"{template_id}.json")
        locations = ", ".join(str(path) for path in paths) or "<unknown>"
        logger.error(
            "Configured workflow template storage conflict: template_id=%s "
            "has ambiguous or noncanonical file(s) at %s (%s). The input "
            "files were preserved byte-for-byte and this record is withheld "
            "from execution and readback. Operator: preserve the exact "
            "audited copy, normalize it to the canonical filename %s before "
            "replacing anything, then restart.",
            template_id, locations, reason, expected_name,
        )

    def _seed_bundled_templates(self) -> None:
        source_dir = self._bundled_template_dir()
        if not source_dir.is_dir():
            return
        candidates: Dict[str, List[tuple]] = {}
        for source in sorted(source_dir.glob("*.json")):
            payload = _read_payload(source)
            if not isinstance(payload, dict):
                logger.error(
                    "Bundled workflow template fixture is unreadable and was "
                    "skipped: %s", source)
                continue
            raw_id = payload.get("template_id")
            template_id = (
                _safe_template_id(raw_id) if isinstance(raw_id, str) else None
            )
            if template_id is None or template_id != raw_id:
                logger.error(
                    "Bundled workflow template fixture has an invalid "
                    "template_id and was skipped: %s", source)
                continue
            try:
                WorkflowTemplate(**payload)
            except Exception as exc:  # noqa: BLE001 — invalid fixture not seeded
                logger.error(
                    "Bundled workflow template fixture failed validation and "
                    "was skipped: %s (%s)", source, type(exc).__name__)
                continue
            candidates.setdefault(template_id, []).append((source, payload))

        for template_id in sorted(candidates):
            entries = candidates[template_id]
            if len(entries) != 1:
                logger.error(
                    "Bundled workflow template fixtures contain conflicting "
                    "records for template_id=%s at %s; preserved and skipped "
                    "seeding", template_id,
                    ", ".join(str(entry[0]) for entry in entries))
                continue
            self._seed_bundled_template(template_id, entries[0][0])

    def _seed_bundled_template(self, template_id: str, source: Path) -> None:
        target = _template_path(self.template_dir, template_id)
        marker = self._configured_marker_path(template_id)
        if target is None or marker is None:
            return
        try:
            with _template_lock(self.template_dir, template_id):
                claims = self._configured_template_claims(template_id)
                conflicts = self._configured_claim_conflict(
                    template_id, claims)
                if conflicts:
                    self._report_configured_conflict(
                        template_id, conflicts,
                        "target or migrated alias conflicts with bundled fixture")
                    return
                if marker.exists():
                    return
                if target.exists():
                    payload = _read_payload(target)
                    if (not isinstance(payload, dict)
                            or str(payload.get("template_id") or "")
                            != template_id):
                        self._report_configured_conflict(
                            template_id, [target],
                            "existing target is not a readable canonical record")
                        return
                    # Existing edits win: only mark the ID as initialized.
                else:
                    _atomic_replace(target, source.read_bytes())
                    written = _read_payload(target)
                    if (not isinstance(written, dict)
                            or str(written.get("template_id") or "")
                            != template_id):
                        logger.error(
                            "Bundled workflow template seed could not be "
                            "confirmed for template_id=%s at %s; marker not "
                            "written", template_id, target)
                        return
                _atomic_replace(
                    marker,
                    _template_bytes({
                        "template_id": template_id,
                        "initialized": True,
                    }),
                )
        except Exception as exc:  # noqa: BLE001 — seeding must not corrupt
            logger.error(
                "Failed to seed bundled workflow template template_id=%s "
                "from %s error_class=%s", template_id, source,
                type(exc).__name__)

    def _configured_load_templates(self) -> None:
        groups: Dict[str, List[tuple]] = {}
        conflicts: Dict[str, List[Path]] = {}
        if not self.template_dir.exists():
            self._configured_conflicts = conflicts
            return
        for path in sorted(self.template_dir.glob("*.json")):
            payload = _read_payload(path)
            if not isinstance(payload, dict):
                logger.error(
                    "Configured workflow template file is unreadable or "
                    "noncanonical and was preserved byte-for-byte (withheld): "
                    "%s. Operator: preserve the exact audited copy and "
                    "normalize it to its canonical template_id filename "
                    "before replacement.", path)
                continue
            raw_id = payload.get("template_id")
            template_id = (
                _safe_template_id(raw_id) if isinstance(raw_id, str) else None
            )
            if template_id is None or template_id != raw_id:
                logger.error(
                    "Configured workflow template file has an invalid "
                    "template_id and was preserved byte-for-byte (withheld): "
                    "%s. Operator: preserve the exact audited copy and "
                    "normalize it before replacement.", path)
                continue
            groups.setdefault(template_id, []).append(
                (path, payload, path.stem == template_id))

        for template_id in sorted(groups):
            entries = groups[template_id]
            conflict_paths = self._configured_claim_conflict(
                template_id, entries)
            if conflict_paths:
                conflicts[template_id] = conflict_paths
                reason = (
                    "multiple canonical/alias files claim the same "
                    "template_id" if len(entries) > 1
                    else "noncanonical imported filename"
                )
                self._report_configured_conflict(
                    template_id, conflict_paths, reason)
                continue
            path, payload, _ = entries[0]
            try:
                template = WorkflowTemplate(**payload)
            except Exception as exc:  # noqa: BLE001 — invalid record not loaded
                logger.error(
                    "Failed to load configured workflow template %s from %s; "
                    "file preserved byte-for-byte: %s",
                    template_id, path, type(exc).__name__)
                continue
            self.templates[template.template_id] = template
            self.marketplace.templates[template.template_id] = template
            self.template_files[template.template_id] = path
            self._update_indexes(template)
        self._configured_conflicts = conflicts

    def create_template(self, template_data: Dict[str, Any]) -> WorkflowTemplate:
        """Create a new workflow template"""
        try:
            # Validate template data
            template = WorkflowTemplate(**template_data)

            # Calculate estimated duration
            template.calculate_estimated_duration()

            if self._configured_storage:
                template_id = str(template.template_id)
                conflicts = self._configured_conflict_paths(template_id)
                if conflicts:
                    self._report_configured_conflict(
                        template_id, conflicts,
                        "configured create refused a conflicting record")
                    raise ValueError(
                        "Configured workflow template storage conflict for "
                        f"{template_id}")
                # Persist before publishing anything to memory or indexes.
                self._save_template(template)
                self.templates[template_id] = template
                self.marketplace.templates[template_id] = template
                self._update_indexes(template)
            else:
                # Store template
                self.templates[template.template_id] = template
                self.marketplace.templates[template.template_id] = template

                # Update category and tag indexes
                self._update_indexes(template)

                # Save to file
                self._save_template(template)

            logger.info(f"Created template: {template.name} ({template.template_id})")
            return template

        except Exception as e:
            logger.error(f"Failed to create template: {e}")
            raise

    def get_template(self, template_id: str) -> Optional[WorkflowTemplate]:
        """Get template by ID"""
        return self.templates.get(template_id)

    @staticmethod
    def _assign_template_updates(template: WorkflowTemplate, updates: Dict[str, Any]):
        for field, value in updates.items():
            if hasattr(template, field) and value is not None and field not in ['template_id', 'created_at']:
                if field == "steps":
                    # Ensure we convert dicts to TemplateStep objects
                    new_steps = []
                    for s in value:
                        if isinstance(s, dict):
                            # Ensure keys match alias (step_id vs id)
                            if "step_id" not in s and "id" in s:
                                s["step_id"] = s["id"]
                            new_steps.append(TemplateStep(**s))
                        else:
                            new_steps.append(s)
                    template.steps = new_steps
                else:
                    setattr(template, field, value)

    @staticmethod
    def _replace_template_contents(target: WorkflowTemplate, source: WorkflowTemplate):
        for field_name in type(target).model_fields:
            setattr(target, field_name, getattr(source, field_name))

    def update_template(self, template_id: str, updates: Dict[str, Any]) -> WorkflowTemplate:
        """Update an existing workflow template.

        Steps given as plain dicts are converted to ``TemplateStep`` objects
        (accepting the ``id`` alias for ``step_id``) so downstream consumers
        (``create_workflow_from_template``, duration calc) never see raw
        dicts. Tag/category indexes are refreshed and stale entries removed.
        """
        if template_id not in self.templates:
            raise ValueError(f"Template {template_id} not found")

        template = self.templates[template_id]

        if not self._configured_storage:
            # Update fields
            self._assign_template_updates(template, updates)

            # Recalculate dependencies
            template.calculate_estimated_duration()
            template.updated_at = datetime.now()

            # Re-index (removes stale category/tag entries, adds new ones)
            self._update_indexes(template, remove=True)
            self._update_indexes(template)

            # Save updates
            self.templates[template_id] = template
            self.marketplace.templates[template_id] = template
            self._save_template(template)

            logger.info(f"Updated template: {template.name}")
            return template

        conflicts = self._configured_conflict_paths(template_id)
        if conflicts:
            self._report_configured_conflict(
                template_id, conflicts,
                "configured update refused a conflicting record")
            raise ValueError(
                "Configured workflow template storage conflict for "
                f"{template_id}")

        candidate = template.model_copy(deep=True)
        try:
            self._assign_template_updates(candidate, updates)
            candidate.calculate_estimated_duration()
            candidate.updated_at = datetime.now()
            # Persist before publishing memory or index changes.
            self._save_template(candidate)
        except Exception as e:
            logger.error(f"Failed to update template {template_id}: {e}")
            raise

        self._update_indexes(template, remove=True)
        self._replace_template_contents(template, candidate)
        self._update_indexes(template)
        self.templates[template_id] = template
        self.marketplace.templates[template_id] = template

        logger.info(f"Updated template: {template.name}")
        return template

    def list_templates(self,
                      category: Optional[TemplateCategory] = None,
                      complexity: Optional[TemplateComplexity] = None,
                      tags: Optional[List[str]] = None,
                      author: Optional[str] = None,
                      is_public: Optional[bool] = None,
                      limit: int = 50) -> List[WorkflowTemplate]:
        """List templates with filtering options"""
        templates = list(self.templates.values())

        # Apply filters
        if category:
            templates = [t for t in templates if t.category == category]

        if complexity:
            templates = [t for t in templates if t.complexity == complexity]

        if tags:
            templates = [t for t in templates if any(tag in t.tags for tag in tags)]

        if author:
            templates = [t for t in templates if t.author == author]

        if is_public is not None:
            templates = [t for t in templates if t.is_public == is_public]

        # Sort by usage count and rating
        templates.sort(key=lambda t: (t.usage_count, t.rating), reverse=True)

        return templates[:limit]

    def search_templates(self, query: str, limit: int = 20) -> List[WorkflowTemplate]:
        """Search templates by text query"""
        query = query.lower()
        matches = []

        for template in self.templates.values():
            # Search in name, description, tags
            searchable_text = f"{template.name} {template.description} {' '.join(template.tags)}"
            if query in searchable_text.lower():
                matches.append(template)

        # Sort by relevance (exact matches first, then by usage)
        exact_matches = [t for t in matches if query in t.name.lower() or query in t.description.lower()]
        partial_matches = [t for t in matches if t not in exact_matches]

        return (exact_matches + partial_matches)[:limit]

    def create_workflow_from_template(self,
                                    template_id: str,
                                    workflow_name: str,
                                    template_parameters: Dict[str, Any],
                                    customizations: Optional[Dict[str, Any]] = None,
                                    require_all_inputs: bool = True,
                                    *,
                                    selected_template: Optional[WorkflowTemplate] = None,
                                    record_usage: bool = True) -> Dict[str, Any]:
        """Create a new workflow from a template with parameters.

        ``require_all_inputs=False`` is for draft/import paths: supplied values
        are still validated, but required inputs without a supplied value or
        default are left unresolved so an editable copy can be persisted
        before the editor collects run values. Runtime instantiation keeps the
        default strict behaviour.

        Use a selected snapshot and disable usage recording when preparing a
        definition for admission checks. Record usage after accepted dispatch.
        """
        template = (
            selected_template if selected_template is not None
            else self.get_template(template_id)
        )
        if template is None or template.template_id != template_id:
            raise ValueError(f"Template {template_id} not found")

        try:
            # Validate template parameters
            validated_params = self._validate_template_parameters(
                template,
                template_parameters,
                require_all=require_all_inputs,
            )

            # Generate workflow definition (one stable id for the instance
            # and its registered definition).
            workflow_id = f"workflow_{uuid.uuid4().hex[:12]}"
            workflow_def = self._generate_workflow_definition(
                template, workflow_name, validated_params, customizations or {},
                workflow_id=workflow_id,
            )

            if record_usage:
                self.record_template_usage(template)

            logger.info(f"Created workflow from template: {workflow_name} from {template.name}")

            return {
                "workflow_id": workflow_id,
                "workflow_definition": workflow_def,
                "template_used": template.template_id,
                "template_name": template.name,
                "parameters_applied": validated_params
            }

        except Exception as e:
            logger.error(f"Failed to create workflow from template {template_id}: {e}")
            raise

    def record_template_usage(self, template: WorkflowTemplate) -> None:
        """Record usage against the current stored template under the lock.

        The caller's object may predate a peer edit. Merge only the counter and
        update timestamp onto the exact material currently on disk so a stale
        write cannot restore old fields or recreate a deleted template.
        """
        if self.templates.get(template.template_id) is not template:
            return

        template_id = template.template_id
        directory = Path(self.template_dir)
        path = _template_path(directory, template_id)
        if path is None:
            return

        if self._configured_storage:
            conflicts = self._configured_conflict_paths(template_id)
            if conflicts:
                self._report_configured_conflict(
                    template_id, conflicts,
                    "configured usage write refused a conflicting record")
                return

        original_usage_count = template.usage_count
        original_updated_at = template.updated_at

        try:
            directory.mkdir(parents=True, exist_ok=True)
            with _template_lock(directory, template_id):
                if self._configured_storage:
                    conflicts = self._configured_conflict_paths(template_id)
                    if conflicts:
                        self._report_configured_conflict(
                            template_id, conflicts,
                            "configured usage write refused a conflicting record")
                        return
                if not path.exists() and template_id in self.template_files:
                    # Bundled templates can use a filename different from their ID.
                    path = self.template_files[template_id]
                    if not path.exists():
                        # Leave a previously persisted template deleted.
                        return

                if path.exists():
                    payload = _read_payload(path)
                    if payload is None:
                        return
                else:
                    # Built-in templates live only in memory until first use.
                    payload = template.model_dump(mode="json")

                try:
                    usage_count = int(payload.get("usage_count") or 0)
                except (TypeError, ValueError):
                    usage_count = 0
                usage_count += 1

                template.add_usage()
                updated_at = template.updated_at
                payload["usage_count"] = usage_count
                payload["updated_at"] = updated_at

                _atomic_replace(path, _template_bytes(payload))
        except Exception as exc:  # noqa: BLE001 — usage must not corrupt data
            template.usage_count = original_usage_count
            template.updated_at = original_updated_at
            logger.error(
                "Failed to record usage for template %s: %s", template_id, exc)
            return

        template.usage_count = usage_count
        template.updated_at = updated_at
        self.template_files[template_id] = path

    def delete_template(self, template_id: str) -> bool:
        """Delete a template"""
        if template_id not in self.templates:
            return False

        template = self.templates[template_id]

        if self._configured_storage:
            conflicts = self._configured_conflict_paths(template_id)
            if conflicts:
                self._report_configured_conflict(
                    template_id, conflicts,
                    "configured delete refused a conflicting record")
                return False
            template_file = self.template_files.get(template_id)
            try:
                with _template_lock(Path(self.template_dir), template_id):
                    conflicts = self._configured_conflict_paths(template_id)
                    if conflicts:
                        self._report_configured_conflict(
                            template_id, conflicts,
                            "configured delete refused a conflicting record")
                        return False
                    if template_file and template_file.exists():
                        template_file.unlink()
            except Exception as e:
                logger.error(f"Failed to delete template {template_id}: {e}")
                raise
            # Remove from memory and indexes only after file removal succeeds.
            del self.templates[template_id]
            if template_id in self.marketplace.templates:
                del self.marketplace.templates[template_id]
            self._update_indexes(template, remove=True)
            self.template_files.pop(template_id, None)
            logger.info(f"Deleted template: {template.name}")
            return True

        # Remove from memory
        del self.templates[template_id]
        if template_id in self.marketplace.templates:
            del self.marketplace.templates[template_id]

        # Remove from indexes
        self._update_indexes(template, remove=True)

        # Delete file under the same per-template lock as usage recording so a
        # concurrent counter merge cannot recreate it after deletion.
        template_file = self.template_files.get(template_id)
        if template_file:
            with _template_lock(Path(self.template_dir), template_id):
                if template_file.exists():
                    template_file.unlink()
            self.template_files.pop(template_id, None)

        logger.info(f"Deleted template: {template.name}")
        return True

    def rate_template(self, template_id: str, rating: float) -> bool:
        """Rate a template"""
        if template_id not in self.templates:
            return False

        if not (1.0 <= rating <= 5.0):
            raise ValueError("Rating must be between 1.0 and 5.0")

        template = self.templates[template_id]
        if self._configured_storage:
            conflicts = self._configured_conflict_paths(template_id)
            if conflicts:
                self._report_configured_conflict(
                    template_id, conflicts,
                    "configured rating write refused a conflicting record")
                raise ValueError(
                    "Configured workflow template storage conflict for "
                    f"{template_id}")
            candidate = template.model_copy(deep=True)
            try:
                candidate.update_rating(rating)
                # Persist before publishing the metadata change in memory.
                self._save_template(candidate)
            except Exception as e:
                logger.error(f"Failed to rate template {template_id}: {e}")
                raise
            self._replace_template_contents(template, candidate)
            self.templates[template_id] = template
            self.marketplace.templates[template_id] = template
            logger.info(f"Rated template {template.name}: {rating}")
            return True

        template.update_rating(rating)
        self._save_template(template)

        logger.info(f"Rated template {template.name}: {rating}")
        return True

    def export_template(self, template_id: str) -> Dict[str, Any]:
        """Export template as shareable JSON.

        P5 Blueprint Security: sharing never leaks credentials. The exported
        payload is run through ``strip_credentials`` so any nested secret keys
        (api_key / access_token / refresh_token / secret / password) are
        removed before the template is shared.
        """
        template = self.get_template(template_id)
        if not template:
            raise ValueError(f"Template {template_id} not found")

        from core.blueprint_sanitizer import strip_credentials
        return strip_credentials(template.dict())

    def import_template(self, template_data: Dict[str, Any], overwrite: bool = False) -> WorkflowTemplate:
        """Import template from JSON"""
        template_id = template_data.get('template_id')

        if template_id in self.templates and not overwrite:
            raise ValueError(f"Template {template_id} already exists. Use overwrite=True to replace.")

        # Create new template ID if overwriting or conflicting
        if template_id in self.templates and overwrite:
            template_data = template_data.copy()
            template_data['template_id'] = f"template_{uuid.uuid4().hex[:12]}"

        return self.create_template(template_data)

    def get_template_statistics(self) -> Dict[str, Any]:
        """Get template usage statistics"""
        total_templates = len(self.templates)
        total_usage = sum(t.usage_count for t in self.templates.values())
        avg_rating = sum(t.rating * t.review_count for t in self.templates.values()) / max(sum(t.review_count for t in self.templates.values()), 1)

        category_stats = {}
        for category in TemplateCategory:
            category_templates = [t for t in self.templates.values() if t.category == category]
            category_stats[category.value] = {
                "count": len(category_templates),
                "usage": sum(t.usage_count for t in category_templates),
                "avg_rating": sum(t.rating * t.review_count for t in category_templates) / max(sum(t.review_count for t in category_templates), 1)
            }

        return {
            "total_templates": total_templates,
            "total_usage": total_usage,
            "average_rating": round(avg_rating, 2),
            "category_breakdown": category_stats,
            "most_used_templates": sorted(self.templates.values(), key=lambda t: t.usage_count, reverse=True)[:5],
            "highest_rated_templates": sorted([t for t in self.templates.values() if t.review_count > 0], key=lambda t: t.rating, reverse=True)[:5]
        }

    def _validate_template_parameters(self,
                                      template: WorkflowTemplate,
                                      parameters: Dict[str, Any],
                                      require_all: bool = True) -> Dict[str, Any]:
        """Validate parameters against template requirements.

        With ``require_all=False`` (draft import), a required parameter without
        a supplied value or default is left as ``None`` instead of raising;
        supplied values still go through type validation.
        """
        validated = {}

        for param in template.inputs:
            param_name = param.name
            param_value = parameters.get(param_name)

            # Check required parameters
            if param.required and param_value is None:
                if param.default_value is not None:
                    param_value = param.default_value
                elif require_all:
                    raise ValueError(f"Required parameter '{param_name}' is missing")

            # Use default value if not provided
            if param_value is None and param.default_value is not None:
                param_value = param.default_value

            # Type validation and transformation
            if param_value is not None:
                try:
                    if param.type == "number":
                        param_value = float(param_value)
                    elif param.type == "boolean":
                        if isinstance(param_value, str):
                            param_value = param_value.lower() in ["true", "1", "yes", "on"]
                        else:
                            param_value = bool(param_value)
                    elif param.type == "array":
                        if isinstance(param_value, str):
                            param_value = json.loads(param_value)
                    elif param.type == "object":
                        if isinstance(param_value, str):
                            param_value = json.loads(param_value)
                except (ValueError, TypeError, json.JSONDecodeError) as e:
                    raise ValueError(f"Invalid value for parameter '{param_name}': {e}")

            validated[param_name] = param_value

        return validated

    def _generate_workflow_definition(self,
                                    template: WorkflowTemplate,
                                    workflow_name: str,
                                    parameters: Dict[str, Any],
                                    customizations: Dict[str, Any],
                                    workflow_id: Optional[str] = None) -> Dict[str, Any]:
        """Generate workflow definition from template"""
        workflow_def = {
            "workflow_id": workflow_id or f"workflow_{uuid.uuid4().hex[:12]}",
            "name": workflow_name,
            "description": f"Created from template: {template.name}",
            "category": template.category.value,
            "tags": template.tags.copy(),
            "version": "1.0",
            "created_from_template": template.template_id,

            # Convert template inputs to workflow inputs
            "input_schema": [
                {
                    "name": param.name,
                    "type": param.type,
                    "label": param.label,
                    "description": param.description,
                    "required": param.required,
                    "default_value": param.default_value,
                    "options": param.options,
                    "validation_rules": param.validation_rules
                }
                for param in template.inputs
            ],

            # Convert template steps to workflow steps
            "steps": [
                {
                    "step_id": step.step_id,
                    "name": step.name,
                    "description": step.description,
                    "step_type": step.step_type,
                    # Preserve the template's declared execution binding. The
                    # editor route used to lose service/action here, then the
                    # orchestrator could only report an unknown/call API
                    # simulation for a step that had a real declaration.
                    "service": step.service,
                    "action": step.action,
                    # Parameters come in two shapes: declared TemplateParameter
                    # lists, or plain dicts (visual-editor exports / shipped
                    # starter content). Handle both — dict iteration used to
                    # explode here ('str' has no attribute 'name').
                    "input_parameters": [
                        {
                            "name": param.name,
                            "type": param.type,
                            "label": param.label,
                            "description": param.description,
                            "required": param.required,
                            "default_value": param.default_value,
                            "options": param.options,
                            "validation_rules": param.validation_rules
                        }
                        for param in step.parameters
                    ] if isinstance(step.parameters, list) else [
                        {
                            "name": str(key),
                            "type": type(value).__name__,
                            "default_value": value,
                        }
                        for key, value in (step.parameters or {}).items()
                    ],
                    "depends_on": step.depends_on,
                    "condition": step.condition,
                    "retry_config": step.retry_config,
                    "timeout_seconds": step.estimated_duration,
                    "can_pause": True,
                    "is_parallel": False
                }
                for step in template.steps
            ],

            "output_config": template.output_schema,
            "user_inputs": parameters,
            "customizations": customizations
        }

        return workflow_def

    def _update_indexes(self, template: WorkflowTemplate, remove: bool = False):
        """Update category and tag indexes"""
        if remove:
            # Remove from indexes
            if template.template_id in self.marketplace.categories[template.category.value]:
                self.marketplace.categories[template.category.value].remove(template.template_id)

            for tag in template.tags:
                if tag in self.marketplace.tags_index:
                    if template.template_id in self.marketplace.tags_index[tag]:
                        self.marketplace.tags_index[tag].remove(template.template_id)
        else:
            # Add to indexes
            self.marketplace.categories[template.category.value].append(template.template_id)

            for tag in template.tags:
                if tag not in self.marketplace.tags_index:
                    self.marketplace.tags_index[tag] = []
                self.marketplace.tags_index[tag].append(template.template_id)

    def _save_template(self, template: WorkflowTemplate):
        """Save template to file"""
        if not self._configured_storage:
            filename = self.template_dir / f"{template.template_id}.json"

            with open(filename, 'w') as f:
                json.dump(template.dict(), f, indent=2, default=str)

            self.template_files[template.template_id] = filename
            return

        template_id = str(template.template_id)
        safe_id = _safe_template_id(template_id)
        path = _template_path(self.template_dir, safe_id) if safe_id else None
        if safe_id is None or safe_id != template_id or path is None:
            raise ValueError(f"Invalid workflow template id: {template_id!r}")
        self.template_dir.mkdir(parents=True, exist_ok=True)
        with _template_lock(self.template_dir, template_id):
            conflicts = self._configured_conflict_paths(template_id)
            if conflicts:
                self._report_configured_conflict(
                    template_id, conflicts,
                    "configured save refused to overwrite a conflicting record")
                raise ValueError(
                    "Configured workflow template storage conflict for "
                    f"{template_id}")
            _atomic_replace(path, _template_bytes(template.dict()))
        self.template_files[template_id] = path

    def load_templates(self):
        """Load templates from files"""
        if self._configured_storage:
            self._configured_load_templates()
            return
        if not self.template_dir.exists():
            return

        for template_file in self.template_dir.glob("*.json"):
            try:
                with open(template_file, 'r') as f:
                    template_data = json.load(f)

                template = WorkflowTemplate(**template_data)
                self.templates[template.template_id] = template
                self.marketplace.templates[template.template_id] = template
                self.template_files[template.template_id] = template_file
                self._update_indexes(template)

            except Exception as e:
                logger.error(f"Failed to load template {template_file}: {e}")

    def load_built_in_templates(self):
        """Load built-in templates"""
        # This would be expanded with comprehensive built-in templates
        creators = [
            self._create_data_processing_template,
            self._create_automation_template,
            self._create_monitoring_template,
            self._create_integration_template,
            self._create_content_management_template,
            self._create_burnout_protection_template,
            self._create_deadline_mitigation_template,
            self._create_email_followup_template,
            self._create_goal_driven_automation_template,
            self._create_agent_pipeline_template,  # Phase 28
            # Phase 38: Financial Ops & Background Agent Templates
            self._create_cost_optimization_template,
            self._create_budget_approval_template,
            self._create_invoice_reconciliation_template,
            self._create_periodic_portal_check_template
        ]

        for creator in creators:
            try:
                template_data = creator()
                template = WorkflowTemplate(**template_data)
                if template.template_id not in self.templates:
                    self.templates[template.template_id] = template
                    self.marketplace.templates[template.template_id] = template
                    self._update_indexes(template)
            except Exception as e:
                logger.error(f"Failed to load built-in template: {e}")

    def _create_data_processing_template(self) -> Dict[str, Any]:
        """Create built-in data processing template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "data_processing_etl")),
            "name": "ETL Data Processing Pipeline",
            "description": "Extract, Transform, Load pipeline for processing large datasets",
            "category": "data_processing",
            "complexity": "intermediate",
            "tags": ["etl", "data", "processing", "pipeline"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "data_source",
                    "label": "Data Source",
                    "description": "Source of data to process",
                    "type": "select",
                    "required": True,
                    "default_value": "file",
                    "options": ["database", "file", "api", "stream"],
                    "help_text": "Select where your input data comes from"
                },
                {
                    "name": "connection_string",
                    "label": "Connection String",
                    "description": "Database connection or file path",
                    "type": "string",
                    "required": False,
                    "default_value": "demo_data.csv",
                    "show_when": {"data_source": ["database", "api"]},
                    "example_value": "postgresql://user:pass@localhost/db"
                },
                {
                    "name": "transformation_rules",
                    "label": "Transformation Rules",
                    "description": "JSON configuration for data transformations",
                    "type": "object",
                    "required": False,
                    "default_value": {"operations": []}
                },
                {
                    "name": "output_format",
                    "label": "Output Format",
                    "description": "Format for processed data",
                    "type": "select",
                    "required": True,
                    "default_value": "json",
                    "options": ["json", "csv", "parquet", "database"]
                }
            ],
            "steps": [
                {
                    "step_id": "extract_data",
                    "name": "Extract Data",
                    "description": "Extract data from source",
                    "step_type": "data_extraction",
                    "estimated_duration": 120,
                    "parameters": []
                },
                {
                    "step_id": "transform_data",
                    "name": "Transform Data",
                    "description": "Apply transformation rules",
                    "step_type": "data_transformation",
                    "estimated_duration": 300,
                    "depends_on": ["extract_data"]
                },
                {
                    "step_id": "load_data",
                    "name": "Load Data",
                    "description": "Load processed data to destination",
                    "step_type": "data_loading",
                    "estimated_duration": 180,
                    "depends_on": ["transform_data"]
                }
            ],
            "dependencies": ["database_driver", "pandas"],
            "estimated_total_duration": 600,
            "is_public": True,
            "is_featured": True
        }

    def _create_automation_template(self) -> Dict[str, Any]:
        """Create built-in automation template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "workflow_automation")),
            "name": "Automated Workflow Executor",
            "description": "Execute automated workflows with conditional logic",
            "category": "automation",
            "complexity": "advanced",
            "tags": ["automation", "workflow", "conditional", "triggers"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "trigger_type",
                    "label": "Trigger Type",
                    "description": "What triggers the workflow",
                    "type": "select",
                    "required": True,
                    "options": ["schedule", "webhook", "event", "manual"]
                },
                {
                    "name": "schedule",
                    "label": "Schedule",
                    "description": "Cron expression for scheduled execution",
                    "type": "string",
                    "required": True,
                    "show_when": {"trigger_type": "schedule"},
                    "example_value": "0 9 * * 1-5"
                },
                {
                    "name": "actions",
                    "label": "Actions",
                    "description": "List of actions to execute",
                    "type": "array",
                    "required": True
                }
            ],
            "steps": [
                {
                    "step_id": "validate_trigger",
                    "name": "Validate Trigger",
                    "description": "Check if trigger conditions are met",
                    "step_type": "validation",
                    "estimated_duration": 10
                },
                {
                    "step_id": "execute_actions",
                    "name": "Execute Actions",
                    "description": "Execute the configured actions",
                    "step_type": "automation_execution",
                    "estimated_duration": 300,
                    "depends_on": ["validate_trigger"]
                }
            ],
            "estimated_total_duration": 310,
            "is_public": True
        }

    def _create_monitoring_template(self) -> Dict[str, Any]:
        """Create built-in monitoring template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "system_monitoring")),
            "name": "System Health Monitoring",
            "description": "Monitor system health and send alerts",
            "category": "monitoring",
            "complexity": "beginner",
            "tags": ["monitoring", "health", "alerts", "metrics"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "target_systems",
                    "label": "Target Systems",
                    "description": "Systems to monitor",
                    "type": "array",
                    "required": True
                },
                {
                    "name": "check_interval",
                    "label": "Check Interval",
                    "description": "How often to check system health (seconds)",
                    "type": "number",
                    "required": True,
                    "default_value": 60,
                    "validation_rules": {"min_value": 10, "max_value": 3600}
                },
                {
                    "name": "alert_threshold",
                    "label": "Alert Threshold",
                    "description": "Failure count before alerting",
                    "type": "number",
                    "required": True,
                    "default_value": 3
                }
            ],
            "steps": [
                {
                    "step_id": "collect_metrics",
                    "name": "Collect Metrics",
                    "description": "Gather system metrics",
                    "step_type": "metrics_collection",
                    "estimated_duration": 30
                },
                {
                    "step_id": "analyze_health",
                    "name": "Analyze Health",
                    "description": "Analyze system health status",
                    "step_type": "health_analysis",
                    "estimated_duration": 15,
                    "depends_on": ["collect_metrics"]
                },
                {
                    "step_id": "send_alerts",
                    "name": "Send Alerts",
                    "description": "Send alerts if needed",
                    "step_type": "alert_notification",
                    "estimated_duration": 10,
                    "depends_on": ["analyze_health"]
                }
            ],
            "estimated_total_duration": 55,
            "is_public": True
        }

    def _create_integration_template(self) -> Dict[str, Any]:
        """Create built-in integration template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "api_integration")),
            "name": "API Integration Workflow",
            "description": "Integrate with external APIs and process responses",
            "category": "integration",
            "complexity": "intermediate",
            "tags": ["api", "integration", "webhook", "rest"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "api_endpoint",
                    "label": "API Endpoint",
                    "description": "Target API endpoint URL",
                    "type": "string",
                    "required": True,
                    "validation_rules": {"type": "url"}
                },
                {
                    "name": "auth_method",
                    "label": "Authentication Method",
                    "description": "How to authenticate with the API",
                    "type": "select",
                    "required": True,
                    "options": ["none", "bearer_token", "api_key", "oauth2"]
                },
                {
                    "name": "api_key",
                    "label": "API Key",
                    "description": "API key or token for authentication",
                    "type": "string",
                    "required": True,
                    "show_when": {"auth_method": ["bearer_token", "api_key"]}
                }
            ],
            "steps": [
                {
                    "step_id": "authenticate",
                    "name": "Authenticate",
                    "description": "Authenticate with the API",
                    "step_type": "api_auth",
                    "estimated_duration": 5
                },
                {
                    "step_id": "make_request",
                    "name": "Make API Request",
                    "description": "Send request to API endpoint",
                    "step_type": "api_request",
                    "estimated_duration": 30,
                    "depends_on": ["authenticate"]
                },
                {
                    "step_id": "process_response",
                    "name": "Process Response",
                    "description": "Process and transform API response",
                    "step_type": "response_processing",
                    "estimated_duration": 15,
                    "depends_on": ["make_request"]
                }
            ],
            "dependencies": ["requests"],
            "estimated_total_duration": 50,
            "is_public": True
        }

    def _create_content_management_template(self) -> Dict[str, Any]:
        """Create built-in content and file management template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "content_file_management")),
            "name": "Auto-Archive & Task Linker",
            "description": "Automatically archive, tag, and link new files from cloud storage (Drive/Dropbox) to related tasks",
            "category": "data_processing",
            "complexity": "intermediate",
            "tags": ["cloud_storage", "files", "archiving", "task_management"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "source_platform",
                    "label": "Source Platform",
                    "description": "Platform to monitor for new files",
                    "type": "select",
                    "required": True,
                    "options": ["google_drive", "dropbox", "box"]
                },
                {
                    "name": "target_task_platform",
                    "label": "Target Task Platform",
                    "description": "Platform to link files to",
                    "type": "select",
                    "required": True,
                    "options": ["asana", "trello", "jira", "github"]
                },
                {
                    "name": "archive_root",
                    "label": "Archive Root Folder",
                    "description": "Root folder for archiving files",
                    "type": "string",
                    "required": True,
                    "default_value": "/Archive"
                },
                {
                    "name": "slack_channel",
                    "label": "Slack Channel",
                    "description": "Channel for notifications",
                    "type": "string",
                    "required": False
                }
            ],
            "steps": [
                {
                    "step_id": "monitor_files",
                    "name": "Monitor New Files",
                    "description": "Detect new file uploads in source platform",
                    "step_type": "event_monitor",
                    "estimated_duration": 10
                },
                {
                    "step_id": "analyze_context",
                    "name": "Analyze Context",
                    "description": "Extract project and task context from file",
                    "step_type": "ai_analysis",
                    "estimated_duration": 45,
                    "depends_on": ["monitor_files"]
                },
                {
                    "step_id": "link_to_task",
                    "name": "Link to Task",
                    "description": "Create link between file and related task",
                    "step_type": "integration_link",
                    "estimated_duration": 20,
                    "depends_on": ["analyze_context"]
                },
                {
                    "step_id": "archive_file",
                    "name": "Archive & Organize",
                    "description": "Move and tag file in cloud storage",
                    "step_type": "storage_operation",
                    "estimated_duration": 15,
                    "depends_on": ["link_to_task"]
                },
                {
                    "step_id": "notify_team",
                    "name": "Notify Team",
                    "description": "Send notification to Slack",
                    "step_type": "notification",
                    "estimated_duration": 5,
                    "depends_on": ["archive_file"],
                    "is_optional": True
                }
            ],
            "estimated_total_duration": 95,
            "is_public": True,
            "is_featured": True
        }

    def _create_burnout_protection_template(self) -> Dict[str, Any]:
        """Create built-in burnout protection template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "burnout_protection")),
            "name": "Burnout & Overload Protection",
            "description": "Proactively monitor workload and suggest focus blocks, meeting rescheduling, and delegation.",
            "category": "monitoring",
            "complexity": "intermediate",
            "tags": ["wellness", "productivity", "burnout"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "risk_score",
                    "label": "Risk Score",
                    "description": "Detected burnout risk score",
                    "type": "number",
                    "required": True
                }
            ],
            "steps": [
                {
                    "step_id": "notify_user",
                    "name": "Send Wellness Alert",
                    "description": "Notify user about high burnout risk",
                    "step_type": "action",
                    "parameters": [
                        {
                            "name": "service",
                            "label": "Service",
                            "description": "Service to use",
                            "type": "string",
                            "default_value": "slack"
                        },
                        {
                            "name": "message",
                            "label": "Message",
                            "description": "Message to send",
                            "type": "string",
                            "default_value": "⚠️ High burnout risk detected. Time to consider some focus blocks!"
                        }
                    ]
                }
            ]
        }

    def _create_deadline_mitigation_template(self) -> Dict[str, Any]:
        """Create built-in deadline mitigation template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "deadline_mitigation")),
            "name": "Deadline Risk Mitigation",
            "description": "Automatically handle tasks at risk of missing deadlines",
            "category": "automation",
            "complexity": "beginner",
            "tags": ["productivity", "deadlines", "tasks"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "at_risk_count",
                    "label": "At-Risk Count",
                    "description": "Number of tasks at risk",
                    "type": "number",
                    "required": True
                }
            ],
            "steps": [
                {
                    "step_id": "escalate",
                    "name": "Escalate Priority",
                    "description": "Notify collaborators about at-risk deadlines",
                    "step_type": "action",
                    "parameters": [
                        {
                            "name": "service",
                            "label": "Service",
                            "description": "Service to use",
                            "type": "string",
                            "default_value": "slack"
                        }
                    ]
                }
            ]
        }

    def _create_email_followup_template(self) -> Dict[str, Any]:
        """Create built-in email follow-up automation template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "email_followup")),
            "name": "AI Email Follow-up Automation",
            "description": "Automatically detect sent emails with no replies and draft polite follow-up nudges.",
            "category": "automation",
            "complexity": "intermediate",
            "tags": ["email", "productivity", "follow-up"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "days_threshold",
                    "label": "Wait Threshold (Days)",
                    "description": "Number of days to wait before suggesting a follow-up",
                    "type": "number",
                    "default_value": 3
                }
            ],
            "steps": [
                {
                    "step_id": "detect_candidates",
                    "name": "Detect Cold Threads",
                    "description": "Identify sent emails needing follow-up",
                    "step_type": "action",
                    "parameters": [
                        {"name": "service", "label": "Service", "description": "Service to use", "type": "string", "default_value": "email_automation"},
                        {"name": "action", "label": "Action", "description": "Action to perform", "type": "string", "default_value": "detect_followups"},
                        {"name": "days_threshold", "label": "Threshold", "description": "Days to wait", "type": "number", "default_value": 3}
                    ]
                },
                {
                    "step_id": "draft_followups",
                    "name": "Draft Follow-ups",
                    "description": "Use AI to draft polite follow-up messages",
                    "step_type": "action",
                    "parameters": [
                        {"name": "service", "label": "Service", "description": "Service to use", "type": "string", "default_value": "email_automation"},
                        {"name": "action", "label": "Action", "description": "Action to perform", "type": "string", "default_value": "draft_nudge"}
                    ],
                    "depends_on": ["detect_candidates"]
                }
            ]
        }

    def _create_goal_driven_automation_template(self) -> Dict[str, Any]:
        """Create built-in goal-driven automation template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "goal_driven_automation")),
            "name": "Goal-Driven Automation",
            "description": "High-level goal decomposition with an in-app summary of the generated subtask plan",
            "category": "business",
            "complexity": "advanced",
            "tags": ["goal", "planning", "automation", "tracking"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "goal_text",
                    "label": "Goal Description",
                    "description": "The high-level goal you want to achieve",
                    "type": "string",
                    "required": True,
                    "example_value": "Close the Q4 sales deal with Acme Corp"
                },
                {
                    "name": "target_date",
                    "label": "Target Date",
                    "description": "Deadline for achieving this goal",
                    "type": "string",
                    "required": True,
                    "example_value": "2023-12-31T23:59:59Z"
                }
            ],
            "output_schema": {
                "goal_id": {
                    "label": "Goal ID",
                    "description": "Identifier for the newly created goal",
                    "type": "string"
                },
                "sub_tasks": {
                    "label": "Generated Subtask Plan",
                    "description": "Generated subtask plan for the goal; no subtasks are executed by this template",
                    "type": "array"
                }
            },
            "steps": [
                {
                    "step_id": "init_goal",
                    "name": "Initialize Goal and Generate Subtask Plan",
                    "description": "Create the goal and generate its subtask plan for review; this step does not execute the subtasks",
                    "step_type": "goal_initialization",
                    "service": "goal_management",
                    "action": "create_goal",
                    "parameters": [
                        {"name": "title", "default_value": "${input.goal_text}"},
                        {"name": "target_date", "default_value": "${input.target_date}"}
                    ]
                },
                {
                    "step_id": "notify_user",
                    "name": "Notify Caller (In-App)",
                    "description": "Send an in-app notification to the authenticated caller",
                    "step_type": "notification",
                    "service": "workflow_notification",
                    "action": "notify_caller",
                    "parameters": [
                        {"name": "title", "default_value": "Goal initialized"},
                        {"name": "message", "default_value": "Goal '${input.goal_text}' was initialized. A subtask plan was generated for review; no subtasks have been executed."}
                    ],
                    "depends_on": ["init_goal"]
                }
            ],
            "is_public": True,
            "cost_estimate": 0.05
        }

    def _create_agent_pipeline_template(self) -> Dict[str, Any]:
        """Create built-in agent pipeline template (Phase 28)"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "agent_pipeline_sales")),
            "name": "Sales Prospecting Pipeline",
            "description": "Multi-step agent workflow: Research prospects, update CRM, and check for pricing discrepancies.",
            "category": "automation",
            "complexity": "advanced",
            "tags": ["agents", "sales", "crm", "computer-use", "pipeline"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {
                    "name": "target_company",
                    "label": "Target Company",
                    "description": "Company name to research",
                    "type": "string",
                    "required": True,
                    "example_value": "Acme Corp"
                },
                {
                    "name": "competitor_url",
                    "label": "Competitor URL",
                    "description": "URL of competitor pricing page",
                    "type": "string",
                    "required": False,
                    "example_value": "https://competitor.com/pricing"
                }
            ],
            "steps": [
                {
                    "step_id": "research_prospect",
                    "name": "Research Prospect",
                    "description": "Use Prospect Researcher agent to find decision makers",
                    "step_type": "agent_execution",
                    "estimated_duration": 60,
                    "parameters": [
                        {"name": "agent_id", "type": "string", "default_value": "prospect_researcher", "required": True},
                        {"name": "agent_params", "type": "object", "default_value": {"company_name": "{{target_company}}"}}
                    ]
                },
                {
                    "step_id": "update_crm",
                    "name": "Update CRM",
                    "description": "Use CRM Wolf agent to update Salesforce with findings",
                    "step_type": "agent_execution",
                    "estimated_duration": 45,
                    "depends_on": ["research_prospect"],
                    "parameters": [
                        {"name": "agent_id", "type": "string", "default_value": "crm_wolf", "required": True}
                    ]
                },
                {
                    "step_id": "check_competitor_pricing",
                    "name": "Check Competitor Pricing",
                    "description": "Use Competitive Intel agent to monitor pricing changes",
                    "step_type": "agent_execution",
                    "estimated_duration": 30,
                    "depends_on": ["research_prospect"],
                    "is_optional": True,
                    "condition": "{{competitor_url}}",
                    "parameters": [
                        {"name": "agent_id", "type": "string", "default_value": "competitive_intel", "required": True},
                        {"name": "agent_params", "type": "object", "default_value": {"target_url": "{{competitor_url}}"}}
                    ]
                }
            ],
            "dependencies": ["browser_engine", "lancedb"],
            "estimated_total_duration": 135,
            "is_public": True,
            "is_featured": True
        }

    # ==================== PHASE 38: FINANCIAL OPS TEMPLATES ====================
    
    def _create_cost_optimization_template(self) -> Dict[str, Any]:
        """Create cost optimization workflow template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "cost_optimization_workflow")),
            "name": "Cost Optimization Workflow",
            "description": "Detect unused SaaS subscriptions, redundant tools, and generate savings report",
            "category": "business",
            "complexity": "intermediate",
            "tags": ["cost", "optimization", "saas", "savings"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {"name": "threshold_days", "label": "Unused Threshold (Days)", "description": "Number of days of inactivity to flag as unused", "type": "number", "required": False, "default_value": 30}
            ],
            "steps": [
                {"step_id": "detect_leaks", "name": "Detect Cost Leaks", "description": "Scan for unused subscriptions and redundant tools", "step_type": "cost_leak_detection", "estimated_duration": 10},
                {"step_id": "notify_finance", "name": "Notify Finance Team", "description": "Send cost report to finance Slack channel", "step_type": "slack_notification", "depends_on": ["detect_leaks"],
                 "parameters": [{"name": "channel", "label": "Slack Channel", "description": "Channel to send report to", "default_value": "#finance"}, {"name": "message", "label": "Message", "description": "Notification content", "default_value": "Cost Report: {{cost_report}}"}]}
            ],
            "is_public": True
        }

    def _create_budget_approval_template(self) -> Dict[str, Any]:
        """Create budget check and approval workflow template"""
        return {
            "template_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, "budget_approval_workflow")),
            "name": "Budget Check & Approval",
            "description": "Check spending against budget limits tied to deal stages and milestones",
            "category": "business",
            "complexity": "beginner",
            "tags": ["budget", "approval", "spending", "guardrails"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {"name": "category", "label": "Budget Category", "description": "Category to check budget against", "type": "string", "required": True},
                {"name": "amount", "label": "Spend Amount", "description": "Amount to be spent", "type": "number", "required": True},
                {"name": "deal_stage", "label": "Deal Stage", "description": "Current deal stage for context", "type": "string", "required": False}
            ],
            "steps": [
                {"step_id": "check_budget", "name": "Check Budget", "description": "Validate spend against budget limits", "step_type": "budget_check", "estimated_duration": 5,
                 "parameters": [{"name": "category", "label": "Category", "description": "Budget category", "default_value": "{{category}}"}, {"name": "amount", "label": "Amount", "description": "Spend amount", "default_value": "{{amount}}"}]},
                {"step_id": "conditional_approval", "name": "Route Based on Result", "description": "Route to appropriate notification based on approval status", "step_type": "conditional_logic", "depends_on": ["check_budget"],
                 "parameters": [{"name": "conditions", "label": "Routing Conditions", "description": "Conditional routing rules", "default_value": [{"if": "budget_check_result.status == 'approved'", "then": ["notify_approved"]}, {"if": "budget_check_result.status == 'paused'", "then": ["notify_paused"]}]}]},
                {"step_id": "notify_approved", "name": "Notify Approved", "description": "Send approval notification", "step_type": "slack_notification", "is_optional": True},
                {"step_id": "notify_paused", "name": "Notify Paused", "description": "Send pause notification for review", "step_type": "slack_notification", "is_optional": True}
            ],
            "is_public": True
        }


    def _create_invoice_reconciliation_template(self) -> Dict[str, Any]:
        """Create invoice reconciliation pipeline template"""
        return {
            "template_id": "invoice_reconciliation_pipeline",
            "name": "Invoice Reconciliation Pipeline",
            "description": "Match invoices to contracts, flag discrepancies, and alert on mismatches",
            "category": "business",
            "complexity": "intermediate",
            "tags": ["invoice", "reconciliation", "contracts", "discrepancies"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [],
            "steps": [
                {"step_id": "reconcile", "name": "Reconcile Invoices", "description": "Match invoices against contracts and identify discrepancies", "step_type": "invoice_reconciliation", "estimated_duration": 15},
                {"step_id": "check_discrepancies", "name": "Check for Discrepancies", "description": "Evaluate reconciliation results for any discrepancies", "step_type": "conditional_logic", "depends_on": ["reconcile"],
                 "parameters": [{"name": "conditions", "label": "Conditions", "description": "Conditional logic rules", "default_value": [{"if": "reconciliation_result.summary.discrepancy_count > 0", "then": ["alert_discrepancies"]}]}]},
                {"step_id": "alert_discrepancies", "name": "Alert on Discrepancies", "description": "Send Slack notification when discrepancies are found", "step_type": "slack_notification", "is_optional": True,
                 "parameters": [{"name": "channel", "label": "Slack Channel", "description": "Channel to send alerts to", "default_value": "#finance-alerts"}, {"name": "message", "label": "Alert Message", "description": "Message content", "default_value": "Invoice discrepancies detected: {{reconciliation_result.summary.discrepancy_count}}"}]}
            ],
            "is_public": True
        }


    def _create_periodic_portal_check_template(self) -> Dict[str, Any]:
        """Create periodic portal check background agent template"""
        return {
            "template_id": "periodic_portal_check",
            "name": "Periodic Portal Check",
            "description": "Start a background agent for periodic portal monitoring with status updates",
            "category": "automation",
            "complexity": "beginner",
            "tags": ["background", "periodic", "monitoring", "agent"],
            "author": "System",
            "version": "1.0.0",
            "inputs": [
                {"name": "agent_id", "label": "Agent ID", "description": "ID of the agent to start", "type": "string", "required": True},
                {"name": "interval_seconds", "label": "Check Interval (seconds)", "description": "How often the agent should run", "type": "number", "required": False, "default_value": 3600}
            ],
            "steps": [
                {"step_id": "start_agent", "name": "Start Background Agent", "description": "Initialize and start the background monitoring agent", "step_type": "background_agent_start", "estimated_duration": 5,
                 "parameters": [{"name": "agent_id", "label": "Agent ID", "description": "Agent identifier", "default_value": "{{agent_id}}"}, {"name": "interval_seconds", "label": "Interval", "description": "Check interval in seconds", "default_value": "{{interval_seconds}}"}]},
                {"step_id": "confirm_started", "name": "Confirm Started", "description": "Send notification confirming agent started", "step_type": "slack_notification",
                 "parameters": [{"name": "message", "label": "Message", "description": "Confirmation message", "default_value": "Background agent {{agent_id}} started with {{interval_seconds}}s interval"}]}
            ],
            "is_public": True
        }

