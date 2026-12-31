"""Mini Apps — stateful, resumable canvas-UI apps on Firecracker microVMs.

Model (MVC): View = ``Canvas`` · Controller = ``CanvasLogic`` (sandboxed
one-shot per invocation in a Firecracker microVM; state round-tripped via
``CanvasState``; storage ops host-mediated) · Model = ``MiniApp`` manifest.

Locked decisions:
  * Firecracker microVM is the ONLY mini-app runtime — no Docker/E2B fallback.
    ``get_miniapp_runtime()`` fails closed.
  * Instance state lives in ``CanvasState`` (dedicated, versioned, latest-wins)
    — NOT the ``CanvasAudit`` trail.
  * Viewer-tier caps declared scopes (never widens).
  * Copy-on-install: publishing snapshots a blueprint; installing hydrates a
    fresh immutable instance; updates ship as new versions.
  * External deps are baked into a per-app ext4 rootfs by an OPERATOR script
    (``scripts/build_miniapp_rootfs.sh``); the API only scans fail-closed and
    verifies rootfs presence — it never auto-builds.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import textwrap
import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import Text, cast
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from core.mini_app_runtime import get_miniapp_runtime, get_miniapp_rootfs_dir, is_docker_dev_selected

logger = logging.getLogger(__name__)

# Raw tools a mini app may declare (mirror the STUDENT tier floor + canvas
# helpers). Dotted action-registry names are validated against the registry.
_RAW_TOOL_SCOPES = (
    "canvas_render",
    "canvas_get_state",
    "memory_search",
    "memory_recall",
    "search_reasoning_steps_lexical",
)

_MINIAPP_STATE_MARKER = "__MINIAPP_STATE__:"

# Controller failures that are typed, deterministic consequences of the
# authored code (not runtime/environment failures). Only these exact names may
# cross the runtime → dry-grading boundary, where the authoring consumer can
# use them as bounded repair feedback. Timeouts, stale/unavailable runtimes,
# and unknown/legacy errors stay opaque and are never auto-repaired.
CONTROLLER_ERROR_TYPES = frozenset({
    "UnboundLocalError",
    "NameError",
    "TypeError",
    "KeyError",
    "IndexError",
    "ValueError",
    "ZeroDivisionError",
})
_CONTROLLER_ERROR_TYPES = CONTROLLER_ERROR_TYPES

# Stable, non-human-readable marker for the sanitized fail-closed runtime
# refusal below. Consumers (dev-run, acceptance grading, chat authoring) branch
# on this typed reason instead of matching the human-facing error copy.
RUNTIME_UNAVAILABLE_REASON = "runtime_unavailable"


def valid_controller_error(value: Any) -> Optional[str]:
    """Return ``value`` only when it is an exact known controller error name."""
    return value if isinstance(value, str) and value in CONTROLLER_ERROR_TYPES else None


# Default max bytes per injected asset object (manifest storage config).
DEFAULT_ASSET_INJECTION_CAP = 5 * 1024 * 1024  # 5 MiB

# Valid storage backends for the manifest storage config.
_VALID_STORAGE_BACKENDS = {"local", "cloud", "auto"}

# Base canvas types a mini-app can build on (manifest["canvas_type"]).
# "mini_app" is the native default; ANY other app family is buildable — the
# type is a free slug ("crm", "accounting", "inventory", "sheets", …) that
# becomes the blueprint/instance Canvas.canvas_type, so the typed view
# applies. Unknown slugs self-register in canvas_type_registry with generic
# defaults (no hardcoded domain list).
NATIVE_BASE_CANVAS_TYPE = "mini_app"
_BASE_CANVAS_TYPE_RE = re.compile(r"[a-z][a-z0-9_-]{0,49}")


def logic_source_sha256(source: Any) -> str:
    """Canonical digest of the exact logic source written/read back.

    The producer stamps this in its receipt and the independent verifier
    recomputes it from both the durable ``CanvasLogic`` row and the checkpoint
    source, so a changed or stale code body cannot certify a new operation.
    """
    return hashlib.sha256(
        str(source if source is not None else "").encode("utf-8")
    ).hexdigest()


def _json_sha256(value: Any) -> str:
    """Canonical JSON digest (matches oracle ``_content_digest``)."""
    blob = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _validate_base_canvas_type(canvas_type: str) -> str:
    """Normalize + validate a base canvas type; register unknown kinds.

    Raises ``ValueError`` when the slug is malformed — the string is the
    contract, so any app kind is expressible without backend changes.
    """
    normalized = (canvas_type or "").strip().lower()
    if not _BASE_CANVAS_TYPE_RE.fullmatch(normalized):
        raise ValueError(
            "Base canvas type must be a slug matching [a-z][a-z0-9_-]{0,49} "
            f"(e.g. 'crm', 'accounting', 'inventory', 'sheets'); got {canvas_type!r}"
        )
    from core.canvas_type_registry import canvas_type_registry

    canvas_type_registry.register_type(normalized)
    return normalized

# Host pre-fetched data-source types (read bridge). Extensible: a new entry
# only needs an injector in _inject_data_sources + a validate_manifest entry.
_VALID_DATA_SOURCE_TYPES = {"documents.search"}


# ===========================================================================
# Manifest validation
# ===========================================================================
def _known_scope_names() -> Tuple[str, ...]:
    """Known mini-app scope names: action-registry actions ∪ raw tools."""
    try:
        from core.action_registry import action_registry
        actions = tuple(action_registry.list_actions())
    except Exception:  # noqa: BLE001
        actions = ()
    return actions + _RAW_TOOL_SCOPES


def _base_image_allowlist() -> Tuple[str, ...]:
    raw = os.getenv(
        "MINIAPP_BASE_IMAGE_ALLOWLIST",
        "python:3.11-slim",
    )
    return tuple(p.strip() for p in raw.split(",") if p.strip())


def validate_manifest(manifest: Any) -> None:
    """Validate a mini-app manifest; raise ``ValueError`` on any violation."""
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be an object")

    scopes = manifest.get("declared_scopes")
    if not isinstance(scopes, list) or not scopes:
        raise ValueError("manifest.declared_scopes must be a non-empty list")
    known = set(_known_scope_names())
    for s in scopes:
        if s == "*":
            continue
        if not isinstance(s, str) or s not in known:
            raise ValueError(
                f"unknown declared scope '{s}'. Allowed: '*' or one of {sorted(known)}"
            )

    deps = manifest.get("dependencies", [])
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise ValueError("manifest.dependencies must be a list of strings")

    if manifest.get("canvas_type") is not None:
        if not isinstance(manifest.get("canvas_type"), str):
            raise ValueError("manifest.canvas_type must be a string")
        _validate_base_canvas_type(manifest["canvas_type"])

    base_image = manifest.get("base_image", "python:3.11-slim")
    if base_image not in _base_image_allowlist():
        raise ValueError(
            f"base_image '{base_image}' is not in MINIAPP_BASE_IMAGE_ALLOWLIST"
        )

    storage = manifest.get("storage") or {}
    if not isinstance(storage, dict):
        raise ValueError("manifest.storage must be an object")
    if "enabled" in storage and not isinstance(storage.get("enabled"), bool):
        raise ValueError("manifest.storage.enabled must be a boolean")
    if storage.get("backend") is not None and storage.get("backend") not in _VALID_STORAGE_BACKENDS:
        raise ValueError(
            f"manifest.storage.backend must be one of {sorted(_VALID_STORAGE_BACKENDS)}"
        )
    if storage.get("max_bytes_per_object") is not None:
        if not isinstance(storage.get("max_bytes_per_object"), int) or storage.get("max_bytes_per_object") <= 0:
            raise ValueError("manifest.storage.max_bytes_per_object must be an int > 0")

    # Records store + read-bridge config (mini-app data layer).
    db_cfg = manifest.get("db") or {}
    if not isinstance(db_cfg, dict):
        raise ValueError("manifest.db must be an object")
    if "enabled" in db_cfg and not isinstance(db_cfg.get("enabled"), bool):
        raise ValueError("manifest.db.enabled must be a boolean")
    if db_cfg.get("max_records_per_series") is not None:
        if not isinstance(db_cfg.get("max_records_per_series"), int) or db_cfg.get("max_records_per_series") <= 0:
            raise ValueError("manifest.db.max_records_per_series must be an int > 0")
    if db_cfg.get("max_record_bytes") is not None:
        if not isinstance(db_cfg.get("max_record_bytes"), int) or db_cfg.get("max_record_bytes") <= 0:
            raise ValueError("manifest.db.max_record_bytes must be an int > 0")
    record_queries = db_cfg.get("record_queries") or []
    if not isinstance(record_queries, list) or not all(isinstance(s, str) and s for s in record_queries):
        raise ValueError("manifest.db.record_queries must be a list of non-empty strings")
    from core.mini_app_db_service import SERIES_RE
    for s in record_queries:
        if SERIES_RE.fullmatch(s) is None:
            raise ValueError(f"manifest.db.record_queries entry '{s}' must match {SERIES_RE.pattern}")

    # Read bridge — existing system data (host pre-fetch).
    data_sources = manifest.get("data_sources") or []
    if not isinstance(data_sources, list):
        raise ValueError("manifest.data_sources must be a list")
    for ds in data_sources:
        if not isinstance(ds, dict):
            raise ValueError("each manifest.data_sources entry must be an object")
        if not isinstance(ds.get("type"), str) or ds["type"] not in _VALID_DATA_SOURCE_TYPES:
            raise ValueError(
                f"manifest.data_sources type must be one of {sorted(_VALID_DATA_SOURCE_TYPES)}"
            )

    # integrations — host-side pre-fetch of 3rd-party integration data (NOT
    # MCP protocol despite the legacy name; routes through
    # ExternalIntegrationService / the Node bridge). ``mcp_servers`` is a
    # deprecated alias kept for backward compatibility.
    if "mcp_servers" in manifest and "integrations" not in manifest:
        logger.warning(
            "manifest.mcp_servers is deprecated; rename to 'integrations'. "
            "The field routes through ExternalIntegrationService, not MCP."
        )
    integrations = manifest.get("integrations")
    if integrations is None:
        integrations = manifest.get("mcp_servers") or []
    if not isinstance(integrations, list):
        raise ValueError("manifest.integrations must be a list")
    for ms in integrations:
        if not isinstance(ms, dict):
            raise ValueError("each manifest.integrations entry must be an object")
        if not isinstance(ms.get("service"), str) or not ms.get("service"):
            raise ValueError("manifest.integrations[].service must be a non-empty string")
        if not isinstance(ms.get("action"), str) or not ms.get("action"):
            raise ValueError("manifest.integrations[].action must be a non-empty string")
        if ms.get("params") is not None and not isinstance(ms.get("params"), dict):
            raise ValueError("manifest.integrations[].params must be an object")

    assets = manifest.get("assets", [])
    if not isinstance(assets, list) or not all(isinstance(a, str) for a in assets):
        raise ValueError("manifest.assets must be a list of strings")

    if "tests" in manifest:
        validate_tests(manifest["tests"])


def validate_tests(tests: Any) -> None:
    """Validate an acceptance-test list; raise ``ValueError`` on any violation.

    Each case is a dict: ``{name?, initial_state?, inputs?, expect_state?,
    expect_ops?}``. At least one of ``expect_state``/``expect_ops`` is required
    (an assertion-less case would always pass and teach the agent nothing).
    ``expect_state`` is a subset match (every key must be present with an equal
    value); ``expect_ops`` is a subset of ``{op, key}`` pairs the run must
    propose. See ``run_tests``.
    """
    if not isinstance(tests, list):
        raise ValueError("tests must be a list")
    for case in tests:
        if not isinstance(case, dict):
            raise ValueError("each test case must be an object")
        for field in ("initial_state", "inputs", "expect_state"):
            if field in case and not isinstance(case[field], dict):
                raise ValueError(f"test.{field} must be an object")
        if "expect_ops" in case and not isinstance(case["expect_ops"], list):
            raise ValueError("test.expect_ops must be a list")
        if "name" in case and not isinstance(case["name"], str):
            raise ValueError("test.name must be a string")
        if not case.get("expect_state") and not case.get("expect_ops"):
            raise ValueError(
                "each test case must declare expect_state and/or expect_ops"
            )


# ===========================================================================
# Runtime preparation — fail-closed dependency scan + rootfs verification
# ===========================================================================
def prepare_runtime(
    app: Any, db: Session, *, commit: bool = True,
) -> Optional[str]:
    """Resolve/verify the per-app rootfs for ``app``; return its path or None.

    * No dependencies → ``runtime_image=None`` (base template rootfs; guest
      agent pre-baked).
    * With dependencies → fail-closed pip-audit/Safety scan; if unsafe → raise.
      The operator-built rootfs ``MINIAPP_ROOTFS_DIR/miniapp-{app.id}.ext4``
      MUST exist (raise ``RuntimeError`` pointing at the build script — never
      auto-build). Persists ``runtime_image`` and bumps ``runtime_version``.
    * DEV exception (``ATOM_MINIAAP_RUNTIME=docker-dev``): the dev host has no
      ext4 toolchain (macOS can't mkfs.ext4) and the docker-dev runner builds
      a deps-tagged image on demand — so the rootfs-existence gate is skipped
      and ``runtime_image`` is left untouched. The dependency scan still gates
      (same fail-closed posture; vulnerabilities are a dev problem too).
    """
    from core.models import MiniApp
    from core.package_dependency_scanner import PackageDependencyScanner

    manifest = app.manifest or {}
    deps = manifest.get("dependencies") or []
    if not deps:
        if app.runtime_image is not None:
            app.runtime_image = None
            if commit:
                db.commit()
        return None

    scan = PackageDependencyScanner().scan_packages(list(deps))
    if not scan.get("safe"):
        vulns = scan.get("vulnerabilities") or []
        conflicts = scan.get("conflicts") or []
        raise ValueError(
            f"Dependency scan failed (fail-closed) for app '{app.name}': "
            f"{len(vulns)} vulnerability(s), {len(conflicts)} conflict(s). "
            "Fix dependencies and re-run."
        )

    if is_docker_dev_selected():
        # Dev-only docker runtime: image resolved from deps at execution time.
        return None

    rootfs_path = os.path.join(get_miniapp_rootfs_dir(), f"miniapp-{app.id}.ext4")
    if not os.path.isfile(rootfs_path):
        raise RuntimeError(
            f"Rootfs for app '{app.id}' not found at {rootfs_path}. Run "
            f"scripts/build_miniapp_rootfs.sh {app.id} to bake dependencies "
            "into the per-app ext4 rootfs (operator step)."
        )

    if app.runtime_image != rootfs_path:
        app.runtime_image = rootfs_path
        app.runtime_version = (app.runtime_version or 0) + 1
        if commit:
            db.commit()
    return rootfs_path


# ===========================================================================
# Effective scopes — viewer tier ∩ declared scopes (never widens)
# ===========================================================================
def resolve_effective_scopes(
    manifest: Dict[str, Any],
    viewer: Any = None,
    tier: Optional[str] = None,
) -> Tuple[str, ...]:
    """Intersect a mini app's declared scopes with the viewer's tier floor.

    **Never-widens guarantee (verified against ``capability_resolver``):**
      * Declared ``["*"]`` → ``capabilities=None`` → ``_normalize_capabilities``
        returns ``UNRESTRICTED``. For any non-AUTONOMOUS tier the resolver then
        returns the tier ``floor`` (the declared ``["*"]`` grants nothing beyond
        it); only AUTONOMOUS (whose floor IS ``("*",)``) yields ``("*",)``.
      * Declared specific scopes → intersected with the tier floor, so a viewer
        can never receive a scope their tier floor excludes.

    Viewer ``None`` → ``"student"`` (read-only floor). The result is therefore
    always ``⊆ tier floor`` — scopes never widen the viewer's tier.
    """
    from core.capability_resolver import resolve_allowed_tools

    declared = manifest.get("declared_scopes") or ["*"]
    if declared == ["*"]:
        proxy = SimpleNamespace(capabilities=None)
    else:
        proxy = SimpleNamespace(capabilities=[str(s) for s in declared])

    if tier is None:
        tier = getattr(viewer, "tier", None) or "student"
    return resolve_allowed_tools(proxy, tier=tier)


# ===========================================================================
# Syntax gate
# ===========================================================================
def syntax_check(source: str) -> None:
    """Parse ``source``; raise ``SyntaxError`` when invalid (harness lint gate)."""
    import ast

    if not source or not source.strip():
        raise SyntaxError("Empty logic source")
    ast.parse(source)


# ===========================================================================
# Scaffold — coding harness entry
# ===========================================================================
_STARTER_LOGIC = '''# Mini-app starter logic
# `state` (dict) and `assets` (dict of bytes/str) are injected as globals.
# To persist new state, assign `state = {...}`.
# To read/write an asset, use the `storage_ops` list, e.g.:
#   storage_ops.append({"op": "put", "key": "data.xlsx", "data": <bytes>, "content_type": "..."})
# To CRUD structured rows, use the `record_ops` list, e.g.:
#   record_ops.append({"op": "append", "series": "chart_data", "data": {"label": "Jan", "value": 12}})
# `records` (dict of pre-fetched own-history series) and `data_sources`
# (documents.search + integration results) are injected when the manifest
# declares record_queries / data_sources / integrations.
# To make a CONDITIONAL integration call mid-run (host-mediated, scope-gated),
# call fetch_integration(service, action, params) — it blocks until the host
# resolves the call and returns the result payload (raises RuntimeError on error):
#   pages = fetch_integration("notion", "search", {"query": state.get("topic", "")})
result = {}
if isinstance(state, dict):
    result = dict(state)
result["runs"] = result.get("runs", 0) + 1
state = result
'''


def _build_starter_manifest(
    name: str,
    declared_scopes: List[str],
    dependencies: List[str],
    base_image: str,
) -> Dict[str, Any]:
    return {
        "declared_scopes": declared_scopes or ["canvas_render", "canvas_get_state"],
        "skills": [],
        "integrations": [],
        "entrypoint": "logic",
        "dependencies": dependencies or [],
        "base_image": base_image or "python:3.11-slim",
        "assets": [],
        "storage": {
            "enabled": True,
            "backend": "local",
            "max_bytes_per_object": DEFAULT_ASSET_INJECTION_CAP,
        },
        "db": {
            "enabled": True,
            "max_records_per_series": 10000,
            "max_record_bytes": 100 * 1024,
            "record_queries": [],
        },
        "initial_state": {},
        "blueprint": {},
    }


def scaffold(
    spec: Dict[str, Any],
    name: str,
    declared_scopes: List[str],
    dependencies: List[str],
    viewer: Any,
    db: Session,
    *,
    operation_id: str = "",
    request_sha256: str = "",
    receipt_out: Optional[Dict[str, Any]] = None,
) -> Tuple[Any, str]:
    """Create a source canvas + starter logic + draft MiniApp. Returns (app, canvas_id).

    The ``mini_app_scaffold`` receipt is appended in the SAME transaction as the
    app/canvas/logic rows. It binds the executor-owned operation id and the
    frozen request digest, so an independently read app with the same name is
    never mistaken for this invocation.
    """
    from core.canvas_logic_service import CanvasLogicService
    from core.models import Canvas, CanvasAudit, CanvasLogic, MiniApp

    tenant_id = getattr(viewer, "tenant_id", None) or "default"
    workspace_id = getattr(viewer, "workspace_id", None)
    base_image = spec.get("base_image", "python:3.11-slim")
    description = spec.get("description")
    # The base canvas type is the View the app builds ON: the blueprint (and
    # every installed instance) renders with that type's view. Default keeps
    # the native mini_app type.
    canvas_type = _validate_base_canvas_type(str(spec.get("canvas_type") or NATIVE_BASE_CANVAS_TYPE))

    canvas_id = str(uuid.uuid4())
    app_id = str(uuid.uuid4())
    receipt_id = str(uuid.uuid4())
    source_canvas = Canvas(
        id=canvas_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        created_by=str(viewer.id),
        name=name,
        description=description,
        canvas_type=canvas_type,
        content={"blocks": []},
        style={},
        is_collaborative=True,
        share_token=None,
        status="active",
        # The source canvas is the app's own dev instance — run_stateful()
        # (used by the harness dev-run route) resolves the app via this.
        # Deferred: the FK target MiniApp is inserted after this flush (the
        # circular Canvas ↔ MiniApp reference requires the canvas first).
    )
    db.add(source_canvas)
    db.flush()

    # Starter logic passes ast.parse by construction.
    logic_source = _STARTER_LOGIC
    if os.getenv("ATOM_MINIAAP_LLM_SCAFFOLD", "false").strip().lower() in {"1", "true", "yes", "on"}:
        logic_source = _llm_scaffold(name, spec) or logic_source
    CanvasLogicService(db).save_logic(
        canvas_id=canvas_id,
        source=logic_source,
        language="python",
        created_by=str(viewer.id),
        commit=False,
    )

    manifest = _build_starter_manifest(name, declared_scopes, dependencies, base_image)
    manifest["canvas_type"] = canvas_type
    validate_manifest(manifest)

    # First audit row. read_canvas (GET /api/canvas/{id}, the canvas page's
    # load path) serves FROM the audit trail — without a row a freshly
    # scaffolded blueprint 404s on open ("Canvas not found"). The row also
    # stamps the base canvas type so the page renders the typed view, and
    # carries the operation/request binding for independent verification.
    db.add(CanvasAudit(
        id=receipt_id,
        canvas_id=canvas_id,
        tenant_id=tenant_id,
        action_type="mini_app_scaffold",
        user_id=str(viewer.id),
        canvas_type=canvas_type,
        details_json={
            "app_id": app_id,
            "title": name,
            "content": {"blocks": []},
            "name": name,
            "declared_scopes": list(manifest["declared_scopes"]),
            "dependencies": list(manifest["dependencies"]),
            "base_image": manifest["base_image"],
            "canvas_type": canvas_type,
            "operation_id": operation_id,
            "request_sha256": request_sha256,
            "tenant_id": tenant_id,
            "workspace_id": workspace_id,
            "actor_id": str(viewer.id),
            "logic_source_sha256": logic_source_sha256(logic_source),
        },
    ))
    db.flush()

    app = MiniApp(
        id=app_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        created_by=str(viewer.id),
        name=name,
        description=description,
        version=spec.get("version", "1.0.0"),
        manifest=manifest,
        blueprint_canvas_id=canvas_id,
        status="draft",
        is_public=False,
        share_token=None,
        runtime_image=None,
        runtime_version=0,
    )
    db.add(app)
    db.flush()
    # Complete the circular reference now that the MiniApp row exists; this
    # remains in the same transaction and is persisted by the commit below.
    source_canvas.mini_app_id = app_id
    db.commit()
    db.refresh(app)
    if receipt_out is not None:
        receipt_out.update({
            "audit_id": receipt_id,
            "canvas_id": canvas_id,
            "app_id": app_id,
            "request_sha256": request_sha256,
        })
    return app, canvas_id


def _run_async(coro: Any) -> Any:
    """Run a coroutine on a fresh event loop in a worker thread.

    ``scaffold`` stays sync but is invoked from async handlers (a running
    loop), where ``asyncio.run``/``run_until_complete`` would raise. A
    dedicated thread with its own loop works in both sync and async contexts.
    """
    import asyncio
    import threading

    box: Dict[str, Any] = {}

    def _worker() -> None:
        loop = asyncio.new_event_loop()
        try:
            box["result"] = loop.run_until_complete(coro)
        except BaseException as e:  # noqa: BLE001
            box["error"] = e
        finally:
            loop.close()

    thread = threading.Thread(target=_worker)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("result")


def _llm_scaffold(name: str, spec: Dict[str, Any]) -> Optional[str]:
    """Optional LLM-assisted starter body. Deterministic template is the default."""
    try:
        from core.llm_service import LLMService

        async def _generate() -> str:
            svc = LLMService()
            resp = await svc.generate_completion([
                {"role": "user", "content": (
                    "Write short Python for a canvas mini-app that reads a `state` dict "
                    f"(name '{name}') and returns an updated `state`. Only pure Python, "
                    "no imports beyond stdlib. Return only code."
                )},
            ])
            return (resp or {}).get("content") or ""

        code = _run_async(_generate()).strip()
        if code:
            syntax_check(code)
            return code
    except Exception as e:  # noqa: BLE001
        logger.warning("LLM scaffold failed, using template: %s", e)
    return None


# ===========================================================================
# Publish — snapshot the blueprint (copy-on-install)
# ===========================================================================
def _bump_patch_version(version: str) -> str:
    """Semver patch bump ("1.0.0" → "1.0.1"); unparsable strings get ".1"."""
    parts = str(version or "1.0.0").split(".")
    try:
        parts[-1] = str(int(parts[-1]) + 1)
        return ".".join(parts)
    except ValueError:
        return f"{version}.1"


def publish(
    app: Any,
    db: Session,
    public: bool = False,
    *,
    operation_id: str = "",
    request_sha256: str = "",
    actor_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Scan deps + verify rootfs, snapshot source canvas into the blueprint.

    Captures the latest ``CanvasState.state`` (or latest audit details_json) as
    ``initial_state`` and the canvas content/style/logic/component configs as
    ``blueprint``. Credentials are stripped from manifest + blueprint before
    the app is marked ``published``.

    **``initial_state`` is scrubbed too**: ``strip_credentials`` is applied to
    the entire manifest (including ``initial_state`` and ``blueprint.content`` /
    component configs). Any credential-shaped key is removed/zeroed; keys that
    survive are treated as intentional author-provided seed data — never as
    live credentials.
    """
    from core.blueprint_sanitizer import strip_credentials
    from core.canvas_logic_service import CanvasLogicService
    from core.models import (
        Canvas, CanvasAudit, CanvasLogic, CanvasState, ComponentInstallation,
    )
    from sqlalchemy import desc

    # Preparation is part of THIS publish transaction. A precondition failure
    # after preparation (e.g. missing blueprint canvas) must not have already
    # committed a runtime_image clear/change. The proxy keeps the caller's ORM
    # object clean until the guarded publish update succeeds.
    prior_runtime_image = app.runtime_image
    prior_runtime_version = app.runtime_version
    runtime_proxy = SimpleNamespace(
        id=app.id, name=app.name, manifest=app.manifest,
        runtime_image=app.runtime_image,
        runtime_version=app.runtime_version)
    prepare_runtime(
        runtime_proxy, db, commit=False)  # fail-closed: deps + rootfs gate
    new_runtime_image = runtime_proxy.runtime_image
    new_runtime_version = runtime_proxy.runtime_version

    source_canvas_id = app.blueprint_canvas_id
    canvas = db.query(Canvas).filter(Canvas.id == source_canvas_id).first()
    if canvas is None:
        raise ValueError(f"Blueprint canvas {source_canvas_id} not found")

    # initial_state: latest CanvasState, falling back to the latest audit row.
    state_row = (
        db.query(CanvasState)
        .filter(CanvasState.canvas_id == source_canvas_id)
        .order_by(desc(CanvasState.updated_at))
        .first()
    )
    if state_row is not None:
        initial_state = state_row.state
    else:
        from core.models import CanvasAudit

        latest_audit = (
            db.query(CanvasAudit)
            .filter(CanvasAudit.canvas_id == source_canvas_id)
            .order_by(desc(CanvasAudit.created_at))
            .first()
        )
        initial_state = (latest_audit.details_json or {}).get("content", {}) if latest_audit else {}

    logic = CanvasLogicService(db).load_logic(source_canvas_id) or {}
    component_installations = [
        {
            "component_id": inst.component_id,
            "config": inst.config,
            "position": inst.position,
            "z_index": inst.z_index,
        }
        for inst in db.query(ComponentInstallation)
        .filter(ComponentInstallation.canvas_id == source_canvas_id)
        .all()
    ]

    blueprint = {
        "content": canvas.content,
        "style": canvas.style,
        "logic_source": logic.get("source", ""),
        "logic_language": logic.get("language", "python"),
        "component_installations": component_installations,
    }

    manifest = dict(app.manifest or {})
    manifest["initial_state"] = initial_state
    manifest["blueprint"] = blueprint
    # ``strip_credentials`` recursively scrubs api_key/access_token/refresh_token/
    # secret/password keys from the ENTIRE manifest — including initial_state and
    # blueprint.content/component configs. This is load-bearing: a dev who ran
    # ``state["api_key"] = os.getenv(...)`` during authoring would otherwise ship
    # their key into every install. Survivors (keys not matching the credential
    # regex) are treated as intentional author-provided seed data.
    cleaned = strip_credentials(manifest)
    # Belt-and-suspenders: never let a known-credential key through initial_state.
    if isinstance(cleaned.get("initial_state"), dict):
        cleaned["initial_state"] = strip_credentials(cleaned["initial_state"])

    # Freeze the exact prior app material BEFORE the write. The guarded UPDATE
    # below is a true compare-and-swap on the whole app row's publish-relevant
    # state: a peer publish/logic change after this read makes the write
    # zero-effect instead of silently overwriting the peer's whole manifest.
    from sqlalchemy import JSON as SAJSON
    from sqlalchemy import select, update

    from core.models import MiniApp

    prior_tenant = app.tenant_id
    prior_workspace = app.workspace_id
    prior_owner = app.created_by
    prior_status = app.status
    prior_version = app.version
    prior_blueprint_id = app.blueprint_canvas_id
    prior_is_public = bool(app.is_public)
    prior_share_token = app.share_token
    prior_manifest = app.manifest
    prior_is_sql_null = bool(db.execute(
        select(MiniApp.manifest.is_(None)).where(MiniApp.id == app.id)
    ).scalar())
    if prior_is_sql_null:
        manifest_predicate = MiniApp.manifest.is_(None)
    elif prior_manifest is None:
        manifest_predicate = MiniApp.manifest == SAJSON.NULL
    else:
        manifest_predicate = MiniApp.manifest == prior_manifest

    # Updates ship as new versions: the FIRST publish keeps the scaffold
    # version (1.0.0); every re-publish bumps the patch so the
    # MiniAppInstallation.installed_version comparison can signal
    # update-available. Without the bump a re-published app is invisible to
    # every installed instance forever (installed_version never differs).
    new_version = (
        _bump_patch_version(prior_version)
        if prior_status == "published" else prior_version)
    new_status = "published"
    # Gap C: optionally activate public/share. Publishing publicly mints a
    # share_token for the by-token install path. is_approved stays False until
    # an admin approves (Gap D); public install requires both flags.
    new_is_public = prior_is_public
    new_share_token = prior_share_token
    if public:
        import secrets

        new_is_public = True
        if not new_share_token:
            new_share_token = secrets.token_urlsafe(32)

    conditions = [
        MiniApp.id == app.id,
        manifest_predicate,
        MiniApp.created_by == prior_owner,
        MiniApp.tenant_id == prior_tenant,
        MiniApp.status == prior_status,
        MiniApp.version == prior_version,
        MiniApp.is_public.is_(prior_is_public),
    ]
    conditions.append(
        MiniApp.workspace_id.is_(None)
        if prior_workspace is None
        else MiniApp.workspace_id == prior_workspace
    )
    conditions.append(
        MiniApp.blueprint_canvas_id.is_(None)
        if prior_blueprint_id is None
        else MiniApp.blueprint_canvas_id == prior_blueprint_id
    )
    conditions.append(
        MiniApp.runtime_image.is_(None)
        if prior_runtime_image is None
        else MiniApp.runtime_image == prior_runtime_image
    )
    conditions.append(
        MiniApp.runtime_version.is_(None)
        if prior_runtime_version is None
        else MiniApp.runtime_version == prior_runtime_version
    )
    updated = db.execute(
        update(MiniApp)
        .where(*conditions)
        .values(
            manifest=cleaned,
            status=new_status,
            version=new_version,
            is_public=new_is_public,
            share_token=new_share_token,
            runtime_image=new_runtime_image,
            runtime_version=new_runtime_version,
        )
        .execution_options(synchronize_session=False)
    )
    if int(updated.rowcount or 0) != 1:
        db.rollback()
        return {
            "success": False,
            "status": "error",
            "action_result": "proven_not_applied",
            "error": "mini_app_publish_conflict",
            "error_kind": "publish_conflict",
            "conflict": True,
            "retryable": False,
            "message": (
                "The mini-app changed after it was read; it was not "
                "published."),
        }

    receipt_id = str(uuid.uuid4())
    db.add(CanvasAudit(
        id=receipt_id,
        canvas_id=source_canvas_id,
        tenant_id=prior_tenant,
        action_type="mini_app_publish",
        user_id=actor_id or prior_owner,
        canvas_type=canvas.canvas_type,
        details_json={
            "app_id": app.id,
            "operation_id": operation_id,
            "request_sha256": request_sha256,
            "version": new_version,
            "status": new_status,
            "is_public": new_is_public,
            "manifest_sha256": _json_sha256(cleaned),
            "blueprint_sha256": _json_sha256(cleaned.get("blueprint")),
            "initial_state_sha256": _json_sha256(
                cleaned.get("initial_state")),
            "tenant_id": prior_tenant,
            "workspace_id": prior_workspace,
            "actor_id": actor_id or prior_owner,
        },
    ))
    db.commit()
    # The bulk UPDATE bypasses the identity map; keep the caller's object in
    # sync so a subsequent install in the same session sees the new blueprint.
    try:
        db.expire(app)
        db.refresh(app)
    except Exception:  # noqa: BLE001 - the durable row is authoritative
        pass

    return {
        "success": True,
        "app_id": app.id,
        "version": new_version,
        "is_public": bool(new_is_public),
        "share_token": new_share_token,
        "audit_id": receipt_id,
    }


# ===========================================================================
# Install — hydrate a fresh instance canvas (copy-on-install)
# ===========================================================================
def install(
    app: Any,
    viewer: Any,
    db: Session,
    *,
    operation_id: str = "",
    request_sha256: str = "",
    receipt_out: Optional[Dict[str, Any]] = None,
) -> str:
    """Hydrate a fresh instance Canvas from ``manifest["blueprint"]``.

    Returns the new ``canvas_id``. Identity/state fields are reset; component
    configs are credential-stripped; exactly one ``mini_app_install`` audit row
    is written. Assets are NOT copied (instance data — uploaded after install).

    The audit row is also the install receipt: it is committed in the same
    transaction as the instance/state/logic rows and binds the operation id,
    frozen request digest, app/installed version and blueprint digest.
    """
    from datetime import datetime, timezone

    from core.blueprint_sanitizer import strip_credentials
    from core.canvas_logic_service import CanvasLogicService
    from core.models import Canvas, CanvasAudit, CanvasState, ComponentInstallation

    if app.status != "published":
        raise ValueError(f"App '{app.id}' is not published")

    blueprint = (app.manifest or {}).get("blueprint") or {}
    initial_state = (app.manifest or {}).get("initial_state") or {}
    published_version = str(app.version or "")
    published_manifest = app.manifest if isinstance(app.manifest, dict) else {}
    receipt_id = str(uuid.uuid4())

    # Gap B fix: the instance lands in the INSTALLER's tenant/workspace, not the
    # author's. Previously this hardcoded app.tenant_id/app.workspace_id, which
    # meant a cross-tenant install created the instance (+ all its records/
    # assets/state) in the author's namespace — a data-ownership break.
    instance_tenant = getattr(viewer, "tenant_id", None) or app.tenant_id
    instance_workspace = getattr(viewer, "workspace_id", None)
    if instance_workspace is None:
        instance_workspace = app.workspace_id if str(viewer.id) == str(app.created_by) else None

    new_id = str(uuid.uuid4())
    # Instances render as the app's base canvas type (manifest["canvas_type"],
    # e.g. "sheets" for an inventory tracker); apps authored before typed
    # scaffolding have no manifest entry and keep the native "mini_app" type.
    instance_canvas_type = (app.manifest or {}).get("canvas_type") or NATIVE_BASE_CANVAS_TYPE
    canvas = Canvas(
        id=new_id,
        tenant_id=instance_tenant,
        workspace_id=instance_workspace,
        created_by=str(viewer.id),
        name=app.name,
        description=app.description,
        canvas_type=instance_canvas_type,
        content=blueprint.get("content"),
        style=blueprint.get("style"),
        is_collaborative=True,
        share_token=None,  # never inherit a share token
        status="active",
        mini_app_id=app.id,
        last_edited_by=str(viewer.id),
        last_edited_at=datetime.now(timezone.utc),
    )
    db.add(canvas)
    db.flush()

    # Controller: copy the source CanvasLogic.
    logic_source = blueprint.get("logic_source") or ""
    logic_language = blueprint.get("logic_language") or "python"
    if logic_source:
        CanvasLogicService(db).save_logic(
            canvas_id=new_id,
            source=logic_source,
            language=logic_language,
            created_by=str(viewer.id),
            commit=False,
        )

    # Re-create component installations with credentials stripped.
    for inst in blueprint.get("component_installations") or []:
        db.add(ComponentInstallation(
            tenant_id=instance_tenant,
            canvas_id=new_id,
            component_id=inst.get("component_id"),
            config=strip_credentials(inst.get("config")) if inst.get("config") else inst.get("config"),
            position=inst.get("position"),
            z_index=inst.get("z_index", 0),
        ))

    # State store: version 1.
    db.add(CanvasState(
        canvas_id=new_id,
        tenant_id=instance_tenant,
        created_by=str(viewer.id),
        state=initial_state,
        version=1,
    ))

    # Exactly one audit row. It is also this invocation's install receipt and
    # is committed with the instance rows below (single transaction).
    db.add(CanvasAudit(
        id=receipt_id,
        canvas_id=new_id,
        tenant_id=instance_tenant,
        action_type="mini_app_install",
        user_id=str(viewer.id),
        # The audit row IS what read_canvas serves to the canvas page — stamp
        # the instance's real type so a typed app (inventory, crm, …) renders
        # as that type on first open, not the native mini_app fallback.
        canvas_type=instance_canvas_type,
        details_json={
            "app_id": app.id,
            "instance_canvas_id": new_id,
            "installed_by": str(viewer.id),
            "installed_version": published_version,
            "installed_runtime_version": int(app.runtime_version or 0),
            "blueprint_sha256": _json_sha256(blueprint),
            "initial_state_sha256": _json_sha256(initial_state),
            "manifest_sha256": _json_sha256(published_manifest),
            "app_name": app.name,
            "canvas_type": instance_canvas_type,
            "operation_id": operation_id,
            "request_sha256": request_sha256,
            "tenant_id": instance_tenant,
            "workspace_id": instance_workspace,
            "actor_id": str(viewer.id),
            "source": (
                "owned" if str(viewer.id) == str(app.created_by)
                else "marketplace"),
        },
    ))

    # Gap F: record which version was installed so update-check can signal.
    try:
        from core.models import MiniAppInstallation

        db.add(MiniAppInstallation(
            app_id=app.id,
            canvas_id=new_id,
            tenant_id=instance_tenant,
            installed_by=str(viewer.id),
            installed_version=app.version,
            installed_runtime_version=app.runtime_version or 0,
            source="owned" if str(viewer.id) == str(app.created_by) else "marketplace",
        ))
    except Exception as e:  # noqa: BLE001
        logger.debug("MiniAppInstallation write skipped: %s", e)

    db.commit()
    if receipt_out is not None:
        receipt_out.update({
            "audit_id": receipt_id,
            "canvas_id": new_id,
            "app_id": app.id,
            "installed_version": published_version,
            "request_sha256": request_sha256,
        })
    return new_id


# ===========================================================================
# Stateful run — the controller execution loop
# ===========================================================================
def _read_state(db: Session, canvas_id: str) -> Tuple[Dict[str, Any], int]:
    from core.models import CanvasState

    row = db.query(CanvasState).filter(CanvasState.canvas_id == canvas_id).first()
    if row is None:
        return {}, 0
    return dict(row.state or {}), int(row.version or 0)


def _read_state_snapshot(db: Session, canvas_id: str):
    from core.models import CanvasState

    return db.query(
        CanvasState.id, CanvasState.tenant_id, CanvasState.state,
        CanvasState.version, cast(CanvasState.state, Text).label("state_text"),
    ).filter(CanvasState.canvas_id == canvas_id).one_or_none()


def _record_snapshot_digest(db: Session, canvas_id: str) -> Optional[str]:
    """Bounded exact material for a run that commits records with its state."""
    from core.models import CanvasRecord

    rows = (
        db.query(CanvasRecord).filter_by(canvas_id=canvas_id)
        .order_by(CanvasRecord.id).limit(_MAX_RECEIPT_ROWS + 1).all()
    )
    if len(rows) > _MAX_RECEIPT_ROWS:
        return None
    return _json_sha256([
        [row.id, row.tenant_id, row.app_id, row.series, row.seq, row.data, row.created_by]
        for row in rows
    ])


def _asset_receipt_matches(db: Session, tenant_id: str, canvas_id: str, effects: Any) -> bool:
    from core.mini_app_storage import LocalFileSystemBackend, get_mini_app_storage
    from core.models import MiniAppAsset

    if not isinstance(effects, dict) or not effects or len(effects) > _MAX_RECEIPT_ROWS:
        return False
    storage = get_mini_app_storage(tenant_id, canvas_id)
    if not isinstance(storage.backend, LocalFileSystemBackend):
        return False
    for key, effect in effects.items():
        asset = db.query(MiniAppAsset).filter_by(
            canvas_id=canvas_id, tenant_id=tenant_id, key=key,
        ).one_or_none()
        if (asset is None or not isinstance(effect, dict)
                or not asset.storage_key or asset.storage_key != effect.get("storage_key")
                or asset.content_type != effect.get("content_type")
                or asset.size != effect.get("size")):
            return False
        contents = storage.retrieve(asset.storage_key)
        if contents is None or hashlib.sha256(contents).hexdigest() != effect.get("sha256"):
            return False
    return True


def _expected_state_row(db: Session, canvas_id: str, snapshot):
    from core.models import CanvasState

    return db.query(CanvasState).filter(
        CanvasState.canvas_id == canvas_id,
        CanvasState.id == snapshot.id,
        CanvasState.tenant_id == snapshot.tenant_id,
        CanvasState.version == snapshot.version,
        cast(CanvasState.state, Text) == snapshot.state_text,
    )


def _wrap_source(source: str) -> str:
    """Wrap app source so it runs in a ``try:`` block.

    The wrapper indents the source into a ``try:`` (a column-0 body would be a
    SyntaxError). ``state`` and ``storage_ops`` are injected as exec globals
    via ``inputs``; the guest agent reads the (possibly updated) ``state``
    global after exec and returns it over the vsock reply channel as
    ``state_envelope`` — immune to the host's 64 KiB stdout cap.

    A fallback ``__MINIAPP_STATE__:`` stdout print is kept in ``finally`` so
    older guest agents (without the structured channel) still round-trip state.
    For truncation safety, the host treats a partial stdout marker as a hard
    failure (see ``run_stateful``) rather than silently dropping state.
    """
    header = "try:\n"
    body = textwrap.indent(source or "", "    ")
    epilogue = textwrap.indent(
        "import json\n"
        f'print("{_MINIAPP_STATE_MARKER}" + json.dumps({{"state": state, '
        '"storage_ops": globals().get("storage_ops", []), '
        '"record_ops": globals().get("record_ops", [])}))',
        "    ",
    )
    # ``finally:`` is load-bearing: without it the wrapper is a bare ``try:``
    # (SyntaxError on compile — every app silently no-oped since the original
    # mini-apps commit, masked by mocked VM execution in tests), and the
    # fallback marker print must run even when user code raised so the host
    # can distinguish a crash from a clean run via exit_code.
    return header + body + "\n" + "finally:\n" + epilogue + "\n"


def _parse_envelope(output: str) -> Optional[Dict[str, Any]]:
    """Extract the last ``__MINIAPP_STATE__:`` envelope from stdout/stderr."""
    if not output:
        return None
    idx = output.rfind(_MINIAPP_STATE_MARKER)
    if idx < 0:
        return None
    rest = output[idx + len(_MINIAPP_STATE_MARKER):].split("\n", 1)[0].strip()
    try:
        return json.loads(rest)
    except (json.JSONDecodeError, ValueError):
        return None


def _validate_storage_op(op: Any, max_bytes: int) -> Optional[Dict[str, Any]]:
    if not isinstance(op, dict):
        return None
    op_type = op.get("op")
    if op_type not in {"put", "get", "delete"}:
        return None
    key = op.get("key")
    if not isinstance(key, str) or not key:
        return None
    if len(key) > 500:
        return None
    from core.mini_app_storage import validate_asset_key

    try:
        validate_asset_key(key)
    except ValueError:
        return None
    if op_type == "put":
        data = op.get("data")
        if data is None:
            return None
        encoding = op.get("encoding")
        if encoding == "base64":
            # Binary-safe channel: the JSON envelope carries strings only, so
            # binary bytes arrive base64-encoded. Decode here so the stored
            # bytes match what the guest intended (symmetric with get, which
            # returns base64). Invalid base64 → reject the op.
            import base64

            if not isinstance(data, str):
                return None
            try:
                data = base64.b64decode(data, validate=True)
            except (ValueError, Exception):  # noqa: BLE001
                return None
        elif isinstance(data, str):
            data = data.encode("utf-8")
        elif not isinstance(data, (bytes, bytearray)):
            return None
        if len(data) > max_bytes:
            return None
        return {"op": "put", "key": key, "data": bytes(data), "content_type": op.get("content_type")}
    return {"op": op_type, "key": key}


def _inject_assets(
    manifest: Dict[str, Any],
    tenant_id: str,
    canvas_id: str,
    *,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """Retrieve manifest-declared assets into ``inputs["assets"]`` (size-capped)."""
    from core.mini_app_storage import asset_storage_key, get_mini_app_storage, validate_asset_key
    from core.models import MiniAppAsset

    storage_cfg = manifest.get("storage") or {}
    cap = storage_cfg.get("max_bytes_per_object", DEFAULT_ASSET_INJECTION_CAP)
    storage = get_mini_app_storage(tenant_id, canvas_id)
    out: Dict[str, Any] = {}
    for key in manifest.get("assets") or []:
        try:
            validate_asset_key(key)
            asset = None
            if db is not None:
                asset = db.query(MiniAppAsset).filter_by(
                    canvas_id=canvas_id, tenant_id=tenant_id, key=key,
                ).first()
                if asset is None:
                    continue
            data = storage.retrieve(asset_storage_key(key, asset))
            if data is None:
                continue
            if len(data) > cap:
                logger.warning("Asset %s exceeds injection cap %d — skipped", key, cap)
                continue
            out[key] = data.decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            logger.debug("Asset injection %s skipped: %s", key, e)
    return out


# ---------------------------------------------------------------------------
# Read bridge — own-history + documents + integration pre-fetch (host-side).
# The microVM has no network/DB; the host fetches declared sources and injects
# the results as run inputs BEFORE execute_python. Skip-on-failure + size caps
# guarantee a failed source never crashes the run.
# ---------------------------------------------------------------------------
_DEFAULT_DATA_SOURCE_CAP = 5 * 1024 * 1024  # 5 MiB serialized per source


def _inject_record_queries(
    manifest: Dict[str, Any],
    db: Session,
    canvas_id: str,
) -> Dict[str, Any]:
    """Pre-fetch own-history series into ``inputs["records"]`` (read bridge).

    For each series in ``manifest.db.record_queries``, inject the latest
    ``limit`` rows (default 100, desc) as ``{series: [rows]}`` so the app can
    compute over its own accumulated history without cramming it into state.
    """
    from core.mini_app_db_service import query_records

    db_cfg = manifest.get("db") or {}
    limit = db_cfg.get("record_query_limit", 100)
    out: Dict[str, Any] = {}
    for series in db_cfg.get("record_queries") or []:
        try:
            out[series] = query_records(db, canvas_id, series, limit=limit, order="desc")
        except Exception as e:  # noqa: BLE001
            logger.debug("record_queries pre-fetch '%s' skipped: %s", series, e)
    return out


async def _inject_data_sources(
    manifest: Dict[str, Any],
    tenant_id: str,
    workspace_id: Optional[str],
    agent_id: Optional[str],
    *,
    authority_check: Optional[Any] = None,
) -> Dict[str, Any]:
    """Pre-fetch existing-system data into ``inputs["data_sources"]``.

    Currently supports ``documents.search`` (over IngestedDocument /
    KnowledgeDocument). Unknown or failing sources are logged + skipped —
    never crash the run. Results are size-capped (5 MiB serialized).

    ``authority_check`` (optional callable) runs immediately before EVERY
    source dispatch; a refusal propagates and stops the remaining calls (the
    caller returns a typed denial instead of running the guest).
    """
    from core.canvas_authority import CanvasAuthorityError

    out: Dict[str, Any] = {}
    for ds in manifest.get("data_sources") or []:
        ds_type = ds.get("type")
        try:
            if ds_type == "documents.search":
                from core.action_registry import action_registry

                query = (ds.get("query") or "").strip()
                if not query:
                    continue
                # Per-dispatch authority boundary. Reraised below: the
                # skip-on-failure catch must not swallow a refusal (which also
                # stops every remaining source).
                if authority_check is not None:
                    authority_check()
                res = await _safe_action_call(
                    action_registry, "documents.search",
                    {"query": query, "limit": int(ds.get("limit", 10))},
                    {"user_id": agent_id, "workspace_id": workspace_id},
                )
                payload = res.get("data") if isinstance(res, dict) else None
                if isinstance(payload, dict) and _json_bytes(payload) <= _DEFAULT_DATA_SOURCE_CAP:
                    out.setdefault("documents", []).extend(payload.get("results") or [])
        except CanvasAuthorityError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.debug("data_source %s skipped: %s", ds_type, e)
    return out


def _integration_scope(service: str, backend: Optional[str], server_id: Optional[str]) -> str:
    if backend == "mcp" and server_id:
        return f"mcp.{server_id}"
    return f"integrations.{service}"


async def _inject_integration_sources(
    manifest: Dict[str, Any],
    tenant_id: str,
    workspace_id: Optional[str],
    agent_id: Optional[str],
    db: Optional[Session] = None,
    *,
    authority_check: Optional[Any] = None,
    scopes: Optional[Tuple[str, ...]] = None,
) -> Dict[str, Any]:
    """Pre-fetch integration data into ``inputs["data_sources"]``.

    ``manifest.integrations`` entries ``{service, action, params}`` are host
    pre-fetches (NOT live guest calls — the microVM has no network). Each
    resolves through the unified dispatcher: native (IntegrationRegistry) →
    Activepieces piece → MCP server. Credentials are resolved host-side
    (tokens never reach the guest). Failures/unknown services are logged +
    skipped; results are size-capped.

    ``mcp_servers`` is a deprecated alias read as a fallback.
    ``authority_check`` (optional callable) runs immediately before EVERY
    integration dispatch; a refusal propagates (not swallowed by the
    skip-on-failure catch) and stops the remaining sources.
    """
    from core.canvas_authority import CanvasAuthorityError
    from core.mini_app_integration_dispatch import dispatch, resolve_backend

    integrations = manifest.get("integrations")
    if integrations is None:
        integrations = manifest.get("mcp_servers") or []
    out: Dict[str, Any] = {}
    for ms in integrations:
        service = ms.get("service")
        action = ms.get("action")
        if not service or not action:
            continue
        try:
            # Per-dispatch authority boundary: each source may resolve
            # credentials and reach an external system.
            if authority_check is not None:
                authority_check()
            dispatch_options = {}
            if scopes is not None:
                resolved_backend = await resolve_backend(service, action)
                backend, server_id, _ = resolved_backend
                if "*" not in scopes and _integration_scope(service, backend, server_id) not in scopes:
                    continue
                if authority_check is not None:
                    authority_check()
                dispatch_options["resolved_backend"] = resolved_backend
            result = await dispatch(
                service, action, ms.get("params") or {},
                tenant_id=tenant_id, db=db, **dispatch_options,
            )
            if not result.get("ok"):
                continue
            payload = result.get("data")
            if isinstance(payload, (dict, list)) and _json_bytes(payload) <= _DEFAULT_DATA_SOURCE_CAP:
                out[service] = payload
        except CanvasAuthorityError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.debug("mcp source %s/%s skipped: %s", service, action, e)
    return out


def _json_bytes(value: Any) -> int:
    import json as _json

    try:
        return len(_json.dumps(value).encode("utf-8"))
    except (TypeError, ValueError):
        return _DEFAULT_DATA_SOURCE_CAP + 1


async def _safe_action_call(
    registry: Any,
    name: str,
    args: Dict[str, Any],
    context: Dict[str, Any],
) -> Dict[str, Any]:
    """Execute a registry action with a bounded timeout (read-bridge safety)."""
    import asyncio

    try:
        return await asyncio.wait_for(
            registry.execute_action(name, args, context), timeout=10
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("action %s call failed: %s", name, e)
        return {}


def _resolve_integration_credentials(
    tenant_id: str, service: str, db: Optional[Session]
) -> Dict[str, Any]:
    """Resolve credentials for an integration pre-fetch (host-side only).

    Looks up ``IntegrationToken`` by (tenant_id, provider=service); at-rest
    values are decrypted via the P0 token-encryption layer
    (``decrypt_token`` — transparent plaintext fallback for legacy rows).
    Returns ``{}`` when unconfigured (caller skips the source). The guest
    NEVER receives this dict — only the action result.
    """
    try:
        from core.models import IntegrationToken
        from core.privsec.token_encryption import decrypt_token

        def _lookup(sess: Session) -> Optional[Dict[str, Any]]:
            row = (
                sess.query(IntegrationToken)
                .filter(
                    IntegrationToken.tenant_id == tenant_id,
                    IntegrationToken.provider == service,
                )
                .order_by(IntegrationToken.updated_at.desc())
                .first()
            )
            if row is None:
                return None
            return {
                "access_token": decrypt_token(row.access_token or ""),
                "refresh_token": decrypt_token(row.refresh_token or "") if row.refresh_token else None,
                "token_type": row.token_type,
                "instance_url": row.instance_url,
            }

        if db is not None:
            return _lookup(db) or {}
        from core.database import get_db_session

        with get_db_session() as sess:
            return _lookup(sess) or {}
    except Exception as e:  # noqa: BLE001
        logger.debug("IntegrationToken resolution for %s skipped: %s", service, e)
    return {}


def _same_raw_scope_value(current: Any, expected: Any) -> bool:
    """Exact raw-value scope comparison (NULL distinct from '' and 'default')."""
    def _norm(value: Any) -> Optional[str]:
        return None if value is None else str(value)

    return _norm(current) == _norm(expected)


def _frozen_instance_scope(canvas: Any) -> Dict[str, Any]:
    """Freeze the target material used for host-side dispatch under a grant."""
    return {
        "tenant_id": getattr(canvas, "tenant_id", None),
        "workspace_id": getattr(canvas, "workspace_id", None),
        "mini_app_id": getattr(canvas, "mini_app_id", None),
    }


def _reauthorize_canvas_actor(
    canvas_id: str,
    actor_id: str,
    *,
    expected_scope: Optional[Dict[str, Any]] = None,
    expected_actor_scope: Optional[Dict[str, Any]] = None,
) -> None:
    """Re-apply the shared canvas gate for an IN-RUN external effect.

    The guest executes for seconds and integration callbacks dispatch while it
    runs. A grant captured before the guest must not authorize a dispatch
    after the actor was deactivated, the canvas was tombstoned, or the actor /
    canvas scope moved: this re-reads the authoritative ``User`` row, the
    canvas owner/co-editor + current-scope policy, and the active-canvas
    tombstone in a FRESH session (the run session's identity map / open read
    snapshot would otherwise answer with the pre-guest grant).

    ``expected_scope`` / ``expected_actor_scope`` are the exact material frozen
    under the pre-run grant (canvas tenant/workspace/instance id and the raw
    actor tenant/workspace). A peer that moves BOTH actor and canvas to a new
    scope still passes the policy check, but the frozen dispatch material
    (tenant/workspace used for credential and resource resolution) no longer
    matches, so the effect is refused instead of running against old-tenant
    resources. Raises ``CanvasAuthorityError`` (fail-closed); it performs no
    dispatch itself.
    """
    from core.canvas_authority import (
        CanvasAuthorityError,
        require_active_actor,
        require_canvas_active,
        require_canvas_read,
    )
    from core.database import get_db_session
    from core.models import Canvas

    with get_db_session() as check_db:
        actor = require_active_actor(check_db, str(actor_id))
        require_canvas_read(check_db, str(canvas_id), actor)
        require_canvas_active(check_db, str(canvas_id))
        if expected_scope is not None:
            fresh = check_db.query(Canvas).filter(
                Canvas.id == str(canvas_id)).first()
            if fresh is None:
                raise CanvasAuthorityError(
                    f"Canvas {canvas_id} not found",
                    status_code=404,
                    code="CANVAS_NOT_AUTHORIZED",
                )
            if not (
                _same_raw_scope_value(
                    getattr(fresh, "tenant_id", None),
                    expected_scope.get("tenant_id"))
                and _same_raw_scope_value(
                    getattr(fresh, "workspace_id", None),
                    expected_scope.get("workspace_id"))
                and _same_raw_scope_value(
                    getattr(fresh, "mini_app_id", None),
                    expected_scope.get("mini_app_id"))
            ):
                raise CanvasAuthorityError(
                    "Canvas authorization scope changed during the run",
                    status_code=409,
                    code="CANVAS_SCOPE_CHANGED",
                )
        if expected_actor_scope is not None and not (
            _same_raw_scope_value(
                actor.get("tenant_id"), expected_actor_scope.get("tenant_id"))
            and _same_raw_scope_value(
                actor.get("workspace_id"),
                expected_actor_scope.get("workspace_id"))
        ):
            raise CanvasAuthorityError(
                "Acting user authorization scope changed during the run",
                status_code=409,
                code="CANVAS_ACTOR_SCOPE_CHANGED",
            )


def _make_callback_handler(
    db: Any,
    tenant_id: str,
    scopes: Tuple[str, ...],
    workspace_id: Optional[str],
    agent_id: Optional[str],
    *,
    authority_check: Optional[Any] = None,
) -> Any:
    """Build the async callback handler passed to ``execute_python``.

    Services guest ``fetch_integration`` callbacks: authority-gated, scope-
    gated, credential-resolved host-side (tokens never reach the guest),
    size-capped, skip-on-failure. Only ``integrations.<service>`` (or ``*``)
    in the resolved scopes permits a call; otherwise the guest sees
    ``scope_denied`` so user code can react gracefully.

    ``authority_check`` (optional callable) re-validates CURRENT canvas
    authority immediately before each external dispatch. The run's pre-guest
    gate is not a license for the whole guest lifetime: a callback that fires
    after the actor was deactivated or the scope moved returns
    ``authority_denied`` and dispatches nothing (no credential resolution, no
    integration call).
    """

    def authority_holds(kind: Any) -> bool:
        if authority_check is None:
            return True
        from core.canvas_authority import CanvasAuthorityError

        try:
            authority_check()
        except CanvasAuthorityError as exc:
            logger.warning("callback %s denied by canvas authority: %s", kind, exc.code)
            return False
        except Exception as exc:  # noqa: BLE001 - unreadable is not a grant
            logger.warning("callback %s authority recheck failed: %s", kind, type(exc).__name__)
            return False
        return True

    async def handler(request: Dict[str, Any]) -> Dict[str, Any]:
        if not authority_holds(request.get("kind")):
            return {"ok": False, "error": "authority_denied"}
        kind = request.get("kind")
        if kind != "fetch_integration":
            return {"ok": False, "error": f"unknown callback kind: {kind}"}
        service = str(request.get("service") or "")
        action = str(request.get("action") or "")
        params = request.get("params") or {}
        # Resolve the backend FIRST (needed for the scope gate — MCP uses a
        # different scope namespace than native/piece).
        from core.mini_app_integration_dispatch import resolve_backend, dispatch

        resolved_backend = await resolve_backend(service, action)
        backend, server_id, _ = resolved_backend
        needed = _integration_scope(service, backend, server_id)
        if "*" not in scopes and needed not in scopes:
            logger.warning("callback %s denied by scope gate (need %s)", service, needed)
            return {"ok": False, "error": "scope_denied"}
        if not authority_holds(kind):
            return {"ok": False, "error": "authority_denied"}
        try:
            result = await dispatch(
                service, action, params, tenant_id=tenant_id, db=db,
                resolved_backend=resolved_backend,
            )
            if not result.get("ok"):
                return {"ok": False, "error": result.get("error") or "failed"}
            payload = result.get("data")
            if _json_bytes(payload) > _DEFAULT_DATA_SOURCE_CAP:
                return {"ok": False, "error": "result_too_large"}
            return {"ok": True, "data": payload, "backend": result.get("backend")}
        except Exception as e:  # noqa: BLE001
            logger.warning("callback fetch_integration %s.%s failed: %s", service, action, e)
            return {"ok": False, "error": "failed"}

    return handler


async def run_stateful(
    canvas_id: str,
    inputs: Optional[Dict[str, Any]] = None,
    agent_id: Optional[str] = None,
    user_id: Optional[str] = None,
    scopes: Optional[Tuple[str, ...]] = None,
    persist: bool = True,
    viewer: Any = None,
    viewer_tier: Optional[str] = None,
    initial_state: Optional[Dict[str, Any]] = None,
    expected_source_sha256: Optional[str] = None,
    operation_id: Optional[str] = None,
    request_sha256: str = "",
) -> Dict[str, Any]:
    """Run the mini-app logic once (stateful controller run).

    Reads state from ``CanvasState``, injects it (plus assets) into the
    microVM, parses the ``__MINIAPP_STATE__`` envelope, executes host-mediated
    ``storage_ops``, upserts ``CanvasState``, and broadcasts on
    ``user:{user_id}``. ``persist=False`` (harness dry-run) returns the parsed
    state + proposed ops WITHOUT committing or broadcasting.

    ``initial_state`` (optional) overrides the ``CanvasState`` read — used by
    the acceptance-test harness so each test case is self-contained
    (given-state → expected-state) instead of depending on run order. Only
    meaningful with ``persist=False``.

    **Authority** (the same gate every specialized canvas family uses): the
    acting user is resolved from the authoritative ``User`` row — never from
    caller-supplied tenant/workspace claims — and the canvas owner/co-editor +
    current-scope policy is applied BEFORE any state read, asset/integration
    injection, policy/FS allocation, runtime execution or callback. A dry-run
    needs read authority; a persisting run additionally claims and freezes the
    target (``require_canvas_write``) immediately before its first effect, so a
    peer move between the check and the write produces no partial effect.
    The pre-run grant is not reused for external dispatches: the actor, the
    active-canvas tombstone and the frozen actor/target scope+instance
    identity are re-checked immediately before EACH integration pre-fetch and
    before EVERY in-guest callback dispatch, so a deactivation, mid-guest
    delete or a peer actor+canvas scope move yields ``authority_denied`` (or a
    typed pre-guest refusal) with no credential resolution and no dispatch.
    The same active-canvas + frozen-identity check runs before local persist.
    """
    from core.canvas_authority import (
        CanvasAuthorityError,
        require_active_actor,
        require_canvas_active,
        require_canvas_read,
        require_canvas_write,
    )
    from core.canvas_logic_service import CanvasLogicService
    from core.mini_app_storage import get_max_object_bytes, get_mini_app_storage
    from core.models import (
        Canvas, CanvasAudit, CanvasState, MiniApp, MiniAppAsset,
    )
    from core.sandbox_policy import PolicyIssuer

    run_id: Optional[str] = None
    # Only a failure to OBTAIN the runtime (before any guest dispatch) is a
    # typed "runtime unavailable" refusal. RuntimeErrors raised after
    # ``execute_python`` starts are unrelated failures and must keep the
    # legacy sanitized response shape.
    runtime_unavailable = False

    try:
        from core.database import get_db_session
        with get_db_session() as db:
            canvas = db.query(Canvas).filter(Canvas.id == canvas_id).first()
            if canvas is None:
                return {"success": False, "error": f"Canvas {canvas_id} not found"}
            if not canvas.mini_app_id:
                return {"success": False, "error": f"Canvas {canvas_id} is not a mini-app instance"}

            app = db.query(MiniApp).filter(MiniApp.id == canvas.mini_app_id).first()
            if app is None:
                return {"success": False, "error": f"MiniApp {canvas.mini_app_id} not found"}

            # ---- Authority gate: before state / assets / policy / fs /
            # runtime / callbacks. Identity must be present and consistent;
            # the authoritative User row (not the caller's viewer/tenant
            # claims) decides. Missing/inactive/foreign → typed refusal with
            # no read, no runtime, no storage/record write, no broadcast.
            explicit_actor = str(user_id).strip() if user_id is not None else ""
            viewer_actor = str(getattr(viewer, "id", None) or "").strip()
            if explicit_actor and viewer_actor and explicit_actor != viewer_actor:
                raise CanvasAuthorityError(
                    "Acting user identity is inconsistent",
                    status_code=403,
                    code="CANVAS_ACTOR_MISMATCH",
                )
            actor = require_active_actor(db, explicit_actor or viewer_actor)
            require_canvas_read(db, canvas_id, actor)
            require_canvas_active(db, canvas_id)
            # Attribution (CanvasState.created_by, asset/record rows, audit
            # rows) follows the verified actor id.
            user_id = str(actor["id"])

            # Freeze the exact target/actor material this grant was issued for.
            # Host-side dispatch resolves resources with the frozen tenant/
            # workspace, so every in-run effect must re-prove that CURRENT
            # actor + target still equal it — a peer move (even a consistent
            # User+Canvas move) must not authorize old-scope resources.
            frozen_scope = _frozen_instance_scope(canvas)
            frozen_actor_scope = {
                "tenant_id": actor.get("tenant_id"),
                "workspace_id": actor.get("workspace_id"),
            }

            def _authority_check() -> None:
                _reauthorize_canvas_actor(
                    canvas_id,
                    actor["id"],
                    expected_scope=frozen_scope,
                    expected_actor_scope=frozen_actor_scope,
                )

            manifest = app.manifest or {}
            state_snapshot = _read_state_snapshot(db, canvas_id) if persist else None
            if persist:
                current_state, version = (
                    (dict(state_snapshot.state or {}), state_snapshot.version)
                    if state_snapshot is not None else ({}, 0)
                )
            elif initial_state is not None:
                current_state, version = dict(initial_state), 0
            else:
                current_state, version = _read_state(db, canvas_id)

            if scopes is None:
                scopes = resolve_effective_scopes(manifest, viewer=viewer, tier=viewer_tier)

            source = CanvasLogicService(db).load_logic(canvas_id)
            if source is None:
                return {"success": False, "error": f"No logic saved for canvas {canvas_id}"}
            logic_source = source.get("source", "")
            if (expected_source_sha256 is not None
                    and logic_source_sha256(logic_source) != expected_source_sha256):
                return {"success": False, "error": "mini_app_logic_changed"}

            claim_id = claim_hash = None
            if persist and operation_id:
                from core.models import TaskOperationRecord
                from core.outbound_operation_claim import CLAIMED, SUCCEEDED, allocate_generic_operation_record, strict_json_value

                workspace_id = frozen_scope.get("workspace_id")
                if not workspace_id or not frozen_scope.get("tenant_id") or not strict_json_value(inputs or {}):
                    return {
                        "success": False,
                        "error": "Mini-app operation scope or request could not be bound.",
                        "error_code": "MINI_APP_OPERATION_BINDING_REQUIRED",
                    }
                require_canvas_write(db, canvas_id, actor)
                claim_hash = _json_sha256({
                    "actor": user_id, "actor_scope": frozen_actor_scope,
                    "canvas": canvas_id, "instance": frozen_scope, "inputs": inputs or {},
                    "request_sha256": request_sha256,
                    "controller": logic_source_sha256(logic_source),
                    "scopes": list(scopes), "agent": agent_id, "manifest": manifest,
                })
                # The executor's original ID remains reserved if the
                # authorized actor and Canvas subsequently move workspaces.
                claim_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"atom:mini-app-run:{operation_id.strip()}"))
                allocate_generic_operation_record(
                    db, workspace_id=workspace_id, tenant_id=canvas.tenant_id,
                    operation_id=operation_id, action="mini_app_run", scope_id="mini-app-run",
                    operation_type="mini_app:run", payload_hash=claim_hash, record_id=claim_id,
                )
                reconciliation_required = {
                    "success": False, "action_result": "uncertain", "effect": "unknown",
                    "error": "Mini-app operation requires reconciliation.",
                    "error_code": "MINI_APP_OPERATION_RECONCILIATION_REQUIRED",
                }
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    require_canvas_write(db, canvas_id, actor)
                    _authority_check()
                    original = db.query(TaskOperationRecord).filter_by(
                        workspace_id=workspace_id, tenant_id=frozen_scope["tenant_id"],
                        run_id="mini-app-run", idempotency_key=operation_id.strip(),
                        operation_type="mini_app:run", payload_sha256=claim_hash,
                        status=SUCCEEDED,
                    ).one_or_none()
                    if original is not None:
                        receipt = original.result_json or {}
                        current = _read_state_snapshot(db, canvas_id)
                        records_digest = receipt.get("records_sha256")
                        records_match = records_digest is None or records_digest == _record_snapshot_digest(db, canvas_id)
                        asset_effects = receipt.get("asset_effects")
                        assets_match = asset_effects is None or _asset_receipt_matches(
                            db, frozen_scope["tenant_id"], canvas_id, asset_effects,
                        )
                        if (receipt.get("kind") in {"mini_app_state", "mini_app_state_records", "mini_app_state_assets"}
                                and records_match and assets_match
                                and current is not None
                                and current.tenant_id == frozen_scope["tenant_id"]
                                and current.id == receipt.get("state_id")
                                and current.version == receipt.get("version")
                                and _json_sha256(current.state) == receipt.get("state_sha256")):
                            return {
                                "success": True, "replayed": True, "version": current.version,
                                "state": current.state, "operation_id": operation_id,
                                **({"record_results": receipt["record_results"]}
                                   if records_digest is not None else {}),
                                **({"op_results": receipt["op_results"]} if asset_effects is not None else {}),
                            }
                    return reconciliation_required
                except Exception as exc:
                    # An interrupted commit gives no right to dispatch.
                    logger.warning("Mini-app operation claim did not complete: %s", type(exc).__name__)
                    return reconciliation_required
                _authority_check()

            asset_inputs = _inject_assets(manifest, canvas.tenant_id, canvas_id, db=db)
            record_inputs = _inject_record_queries(manifest, db, canvas_id)
            # The pre-fetch injectors dispatch external integrations with
            # host-held credentials; each internal dispatch re-validates
            # authority (a refusal stops the remaining sources).
            data_source_inputs = await _inject_data_sources(
                manifest, canvas.tenant_id, getattr(canvas, "workspace_id", None), agent_id,
                authority_check=_authority_check,
            )
            mcp_inputs = await _inject_integration_sources(
                manifest, canvas.tenant_id, getattr(canvas, "workspace_id", None), agent_id,
                db=db,
                authority_check=_authority_check,
                scopes=scopes,
            )
            data_source_inputs.update(mcp_inputs)

            run_inputs: Dict[str, Any] = dict(inputs or {})
            run_inputs["state"] = current_state
            run_inputs["assets"] = asset_inputs
            run_inputs["storage_ops"] = []
            run_inputs["record_ops"] = []
            run_inputs["records"] = record_inputs
            run_inputs["data_sources"] = data_source_inputs
            run_inputs["mini_app_id"] = app.id

            namespace = f"{app.id}-{canvas_id}"[:80]
            fs_root = os.path.join(get_miniapp_rootfs_dir(), "policy", namespace)
            os.makedirs(fs_root, exist_ok=True)
            # Per-run run_id (uuid): caps/KillRun counters keyed on run_id must
            # NOT persist across runs of the same instance — a long-lived
            # mini-app would otherwise permanently burn its budget. Per-canvas
            # identity lives in the run_id prefix and fs_root.
            run_id = f"miniapp-{namespace}-{uuid.uuid4().hex}"
            policy = PolicyIssuer().issue(
                run_id=run_id,
                agent_id=agent_id or "system",
                tier_at_issuance=(viewer_tier or "student").lower(),
                workspace_data_root=fs_root,
            )
            policy = replace(policy, tool_whitelist=tuple(scopes))

            wrapped = _wrap_source(logic_source)

            runtime_unavailable = False
            try:
                runtime = get_miniapp_runtime()  # raises RuntimeError when FC unavailable (or docker-dev refused/unreachable)
            except RuntimeError:
                # Mark this as a pre-dispatch runtime acquisition failure; the
                # outer handler only attaches the typed reason in this case.
                runtime_unavailable = True
                raise
            # Release the read snapshot before the guest: in-guest callback
            # rechecks must observe current authority, and the host must not
            # keep a read transaction open for the whole VM run.
            db.commit()
            callback_handler = _make_callback_handler(
                db, canvas.tenant_id, scopes, getattr(canvas, "workspace_id", None), agent_id,
                # Re-check CURRENT active canvas + frozen actor/target identity
                # before EVERY in-guest external dispatch — the guest outlives
                # the pre-run grant.
                authority_check=_authority_check,
            )
            callback_seen = False

            async def tracked_callback(request):
                nonlocal callback_seen
                callback_seen = True
                return await callback_handler(request)

            result = await runtime.execute_python(
                wrapped,
                policy=policy,
                inputs=run_inputs,
                image=app.runtime_image,  # None → base template rootfs
                callback_handler=tracked_callback,
                # Manifest deps drive the docker-dev runner's image resolution;
                # FirecrackerRuntime ignores them (its rootfs is operator-built).
                deps=list((app.manifest or {}).get("dependencies") or []),
            )

            stdout = getattr(result, "stdout", "") or ""
            stderr = getattr(result, "stderr", "") or ""
            exit_code = getattr(result, "exit_code", 0)

            # Prefer the structured state envelope returned over the vsock reply
            # channel (stored in result.metadata["state_envelope"] by the guest
            # agent). This is immune to the 64 KiB stdout cap that would
            # otherwise corrupt large state objects. Fall back to the legacy
            # __MINIAPP_STATE__: stdout marker only when the structured channel
            # is absent (older guest agent / non-FC runtime).
            meta = getattr(result, "metadata", {}) or {}
            if isinstance(meta, dict):
                raw_controller_error = meta.get("controller_error")
            else:
                raw_controller_error = getattr(meta, "controller_error", None)
            controller_error = valid_controller_error(raw_controller_error)
            envelope = meta.get("state_envelope") if isinstance(meta, dict) else None
            if not isinstance(envelope, dict):
                envelope = _parse_envelope(stdout) or _parse_envelope(stderr)

            # A crashed run must fail loudly, never surface as success with a
            # stale/partial state: the guest returns exit_code != 0 when user
            # code raised (its envelope, if any, reflects the crash point).
            # Before the _wrap_source finally-fix this path was unreachable in
            # production — every app compiled as a bare try: and silently
            # no-oped as "success" with unchanged state.
            if int(exit_code) != 0:
                failure = {
                    "success": False,
                    "error": (
                        "Mini-app run failed inside the sandbox "
                        f"(exit {exit_code}). See stderr for the traceback; "
                        "state unchanged."
                    ),
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": exit_code,
                }
                # Worker A emits this optional hint only for nonzero runs. Copy
                # exactly the validated enum value; never any other metadata.
                if controller_error is not None:
                    failure["controller_error"] = controller_error
                return failure

            # If stdout was truncated and no structured envelope was found, we
            # cannot trust a partial __MINIAPP_STATE__ line — fail loudly rather
            # than silently no-op (a stateful app would otherwise lose state).
            if (
                envelope is None
                and getattr(result, "truncated", False)
                and _MINIAPP_STATE_MARKER in stdout
            ):
                return {
                    "success": False,
                    "error": (
                        "Mini-app output was truncated before the state envelope "
                        "could be parsed; state unchanged. Reduce state size or "
                        "use the vsock state channel."
                    ),
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": exit_code,
                }

            def stale_state(storage_results=(), record_results=()):
                return {
                    "success": False,
                    "error": "Canvas state changed during the mini-app run.",
                    "error_code": "MINI_APP_STALE_STATE",
                    "http_status": 409,
                    "op_results": list(storage_results),
                    "record_results": list(record_results),
                    "callbacks": meta.get("callbacks", []),
                }

            new_state = current_state
            receipt_written = False
            op_results: List[Dict[str, Any]] = []
            record_results: List[Dict[str, Any]] = []

            def unknown_effect(kind: str):
                return {
                    "success": False,
                    "error": f"Mini-app {kind} outcome could not be verified.",
                    "error_code": f"MINI_APP_{kind.upper()}_EFFECT_UNKNOWN",
                    "effect": "unknown",
                    "op_results": op_results,
                    "record_results": record_results,
                    "callbacks": meta.get("callbacks", []),
                }

            def claim_state_snapshot():
                if state_snapshot is None:
                    return _read_state_snapshot(db, canvas_id) is None
                return _expected_state_row(db, canvas_id, state_snapshot).update(
                    {CanvasState.version: CanvasState.version}, synchronize_session=False,
                ) == 1

            def reclaim_local_write():
                # A preceding effect may have committed the transaction and
                # released its authority and state claims.
                if not op_results and not record_results:
                    return None
                try:
                    _authority_check()
                    require_canvas_write(db, canvas_id, actor)
                except CanvasAuthorityError as exc:
                    db.rollback()
                    return {
                        "success": False,
                        "error": str(exc),
                        "http_status": exc.status_code,
                        "error_code": exc.code,
                        "op_results": op_results,
                        "record_results": record_results,
                        "callbacks": meta.get("callbacks", []),
                    }
                if not claim_state_snapshot():
                    db.rollback()
                    return stale_state(op_results, record_results)
                return None

            if persist and envelope is not None:
                # A persisting run is a canvas WRITE. First re-prove the canvas
                # is still ACTIVE and that CURRENT actor + target still equal
                # the frozen grant material (catches a mid-guest delete or a
                # consistent actor+canvas scope move, which would otherwise
                # persist under stale tenant/workspace identity). Then apply
                # the shared owner/co-editor + scope policy and freeze the
                # exact target (actor claim + guarded no-op DML) in this
                # transaction before the first storage/record/state effect.
                _authority_check()
                require_canvas_write(db, canvas_id, actor)
                if not claim_state_snapshot():
                    db.rollback()
                    return stale_state()
            # Bug fix: storage_ops now respects the manifest storage.enabled
            # gate (parity with record_ops' db.enabled gate) AND uses the same
            # per-object cap as the REST upload path so an asset written via the
            # API isn't silently dropped when written back via storage_ops.
            local_only = (
                claim_id and envelope is not None and not callback_seen and not meta.get("callbacks")
                and not any(manifest.get(key) for key in ("data_sources", "integrations", "mcp_servers"))
            )
            requested_assets = (envelope or {}).get("storage_ops") or []
            requested_records = (envelope or {}).get("record_ops") or []
            record_ops_supported = all(
                isinstance(raw, dict) and raw.get("op") in {
                    "append", "update", "update_many", "delete", "delete_series", "clear",
                } for raw in requested_records
            )
            atomic_assets = atomic_records = False
            asset_effects = {}
            storage_cfg = manifest.get("storage") or {}
            storage_enabled = bool(storage_cfg.get("enabled", True))
            if envelope is not None:
                new_state = envelope.get("state") or {}
                # Per-object cap: manifest override → global upload cap (50 MiB).
                # Previously defaulted to DEFAULT_ASSET_INJECTION_CAP (5 MiB),
                # which silently dropped assets the REST path accepted.
                max_bytes = storage_cfg.get(
                    "max_bytes_per_object", get_max_object_bytes()
                )
                storage = get_mini_app_storage(canvas.tenant_id, canvas_id)
                from core.mini_app_storage import LocalFileSystemBackend

                atomic_assets = bool(local_only and storage_enabled and record_ops_supported and requested_assets
                    and isinstance(storage.backend, LocalFileSystemBackend)
                    and len(requested_assets) <= _MAX_RECEIPT_ROWS
                    and all(isinstance(raw, dict) and raw.get("op") == "put" for raw in requested_assets))
                atomic_records = bool(local_only and record_ops_supported and requested_records
                                      and (not requested_assets or atomic_assets))
                for raw_op in requested_assets:
                    if not storage_enabled:
                        op_results.append({
                            "op": raw_op.get("op") if isinstance(raw_op, dict) else "?",
                            "key": raw_op.get("key") if isinstance(raw_op, dict) else None,
                            "ok": False,
                            "error": "storage_disabled",
                        })
                        continue
                    valid = _validate_storage_op(raw_op, max_bytes)
                    if valid is None:
                        logger.warning("Invalid storage_op skipped: %s", raw_op)
                        if atomic_assets:
                            db.rollback()
                            return unknown_effect("storage")
                        continue
                    if persist:
                        refusal = reclaim_local_write()
                        if refusal is not None:
                            return refusal
                        outcome = _execute_storage_op(
                            valid, storage, db, canvas, app, created_by=user_id,
                            **({"defer_commit": True} if atomic_assets else {}),
                        )
                        if atomic_assets and outcome.get("ok"):
                            asset_effects[valid["key"]] = outcome.pop("asset_effect")
                        op_results.append(outcome)
                        if outcome.get("effect") == "unknown":
                            return unknown_effect("storage")
                    else:
                        # Harness dry-run: propose the op, never execute it (no
                        # backend store, no MiniAppAsset rows, no commit).
                        op_results.append({
                            "op": valid["op"],
                            "key": valid["key"],
                            "ok": True,
                            "proposed": True,
                        })

            # Host-mediated record store (mini-app data layer): the guest
            # proposes record_ops; the host validates and executes them against
            # CanvasRecord rows. Disabled store / disabled manifest → every op
            # rejected with db_disabled (fail-closed, never silently dropped).
            if envelope is not None:
                from core.mini_app_db_service import (
                    DEFAULT_MAX_RECORD_BYTES, DEFAULT_MAX_RECORDS_PER_SERIES,
                    db_store_enabled,
                )

                db_cfg = manifest.get("db") or {}
                store_ok = db_store_enabled() and bool(db_cfg.get("enabled", True))
                max_record_bytes = db_cfg.get("max_record_bytes", DEFAULT_MAX_RECORD_BYTES)
                max_records = db_cfg.get(
                    "max_records_per_series", DEFAULT_MAX_RECORDS_PER_SERIES
                )
                for raw_op in envelope.get("record_ops") or []:
                    if not store_ok:
                        if atomic_assets:
                            db.rollback()
                            return unknown_effect("record")
                        record_results.append({
                            "op": raw_op.get("op") if isinstance(raw_op, dict) else "?",
                            "ok": False,
                            "error": "db_disabled",
                        })
                        continue
                    valid = _validate_record_op(raw_op, max_record_bytes)
                    if valid is None:
                        logger.warning("Invalid record_op skipped: %s", raw_op)
                        if atomic_records:
                            db.rollback()
                            return unknown_effect("record")
                        continue
                    if persist:
                        refusal = reclaim_local_write()
                        if refusal is not None:
                            return refusal
                        outcome = _execute_record_op(
                            valid, db, canvas, app, created_by=user_id,
                            max_records=max_records,
                            max_record_bytes=max_record_bytes,
                            **({"defer_commit": True} if atomic_records else {}),
                        )
                        record_results.append(outcome)
                        if outcome.get("effect") == "unknown":
                            return unknown_effect("record")
                        if atomic_records and not outcome.get("ok"):
                            db.rollback()
                            return unknown_effect("record")
                    else:
                        record_results.append({
                            "op": valid["op"],
                            "series": valid.get("series"),
                            "ok": True,
                            "proposed": True,
                        })

            state_changed = new_state != current_state
            new_version = version

            if persist and (state_changed or envelope is not None):
                refusal = reclaim_local_write()
                if refusal is not None:
                    return refusal
                new_version = version + 1 if version > 0 else 1
                if state_snapshot is None:
                    try:
                        with db.begin_nested():
                            db.add(CanvasState(
                                canvas_id=canvas_id,
                                tenant_id=canvas.tenant_id,
                                created_by=user_id,
                                state=new_state,
                                version=new_version,
                            ))
                            db.flush()
                    except IntegrityError:
                        if _read_state_snapshot(db, canvas_id) is None:
                            raise
                        db.rollback()
                        return stale_state(op_results, record_results)
                elif _expected_state_row(db, canvas_id, state_snapshot).update(
                    {CanvasState.state: new_state, CanvasState.version: new_version},
                    synchronize_session=False,
                ) != 1:
                    db.rollback()
                    return stale_state(op_results, record_results)
                if (local_only and (not requested_assets or atomic_assets)
                        and (not requested_records or atomic_records)
                        and all(item.get("ok") for item in op_results + record_results)
                        and strict_json_value(new_state)):
                    saved = _read_state_snapshot(db, canvas_id)
                    records_digest = _record_snapshot_digest(db, canvas_id) if atomic_records else None
                    if saved is None or (atomic_records and records_digest is None):
                        db.rollback()
                        return unknown_effect("state")
                    updated = db.query(TaskOperationRecord).filter_by(
                        id=claim_id, status=CLAIMED, payload_sha256=claim_hash,
                    ).update({
                        TaskOperationRecord.status: SUCCEEDED,
                        TaskOperationRecord.result_json: {
                            "kind": ("mini_app_state_assets" if atomic_assets
                                     else "mini_app_state_records" if atomic_records else "mini_app_state"),
                            "state_id": saved.id,
                            **({"asset_effects": asset_effects, "op_results": op_results}
                               if atomic_assets else {}),
                            **({"records_sha256": records_digest, "record_results": record_results}
                               if atomic_records else {}),
                            "canvas_id": canvas_id, "app_id": frozen_scope["mini_app_id"],
                            "actor_id": user_id, "request_sha256": request_sha256,
                            "controller_sha256": logic_source_sha256(logic_source),
                            "version": new_version, "state_sha256": _json_sha256(new_state),
                        },
                    }, synchronize_session=False)
                    if updated != 1:
                        db.rollback()
                        return unknown_effect("state")
                    receipt_written = True
                # Metadata-only timeline event for the committed state advance.
                # CanvasState remains the authority; this row is appended in the
                # SAME transaction as the state CAS/insert so it exists iff the
                # advance commits. ``mini_app_run`` is event-only, so it never
                # replaces the visible canvas body or grants authorship.
                run_audit_details: Dict[str, Any] = {
                    "app_id": app.id,
                    "canvas_id": canvas_id,
                    "tenant_id": canvas.tenant_id,
                    "workspace_id": getattr(canvas, "workspace_id", None),
                    "actor_id": user_id,
                    "prior_version": version,
                    "new_version": new_version,
                    "controller_sha256": logic_source_sha256(logic_source),
                }
                if operation_id:
                    run_audit_details["operation_id"] = operation_id
                if request_sha256:
                    run_audit_details["request_sha256"] = request_sha256
                if claim_hash:
                    run_audit_details["operation_sha256"] = claim_hash
                db.add(CanvasAudit(
                    id=str(uuid.uuid4()),
                    canvas_id=canvas_id,
                    tenant_id=canvas.tenant_id,
                    action_type="mini_app_run",
                    user_id=user_id,
                    canvas_type=getattr(canvas, "canvas_type", None),
                    details_json=run_audit_details,
                ))
                try:
                    db.commit()
                except Exception as exc:  # the database may have committed
                    logger.warning("Mini-app state commit failed: %s", type(exc).__name__)
                    try:
                        db.rollback()
                    except SQLAlchemyError:
                        logger.warning("Could not roll back mini-app state")
                    return unknown_effect("state")

            if persist and user_id:
                await _broadcast_state(user_id, canvas_id, new_version, new_state)
                if record_results:
                    await _broadcast_db(user_id, canvas_id, record_results)

            return {
                **(reconciliation_required if claim_id and not receipt_written else {"success": True}),
                "stdout": stdout,
                "stderr": stderr,
                "exit_code": exit_code,
                "state_changed": state_changed,
                "version": new_version if persist else version,
                "state": new_state,
                "op_results": op_results,
                "proposed_ops": op_results if not persist else [],
                "record_results": record_results,
                "proposed_record_ops": record_results if not persist else [],
                "callbacks": meta.get("callbacks", []),
            }
    except CanvasAuthorityError as exc:
        # Typed, fail-closed refusal from the shared canvas gate. Returned
        # before any state read / runtime / storage / record / broadcast
        # effect; the message is the accepted canvas-authority wording
        # ("not found" for a non-owner, so it is not an existence oracle).
        logger.info(
            "MiniApp run refused for %s: %s (%s)", canvas_id, exc.code, exc)
        return {
            "success": False,
            "error": str(exc),
            "http_status": exc.status_code,
            "error_code": exc.code,
        }
    except RuntimeError as e:
        # Keep runtime failures generic in the response — the raised message
        # can carry env var names/values and FS paths (e.g. Firecracker
        # provisioning details) that must not reach the agent/API surface.
        logger.error("MiniApp run_stateful runtime error for %s: %s", canvas_id, e)
        # Setup guidance + the typed reason are ONLY for a failure to obtain
        # the runtime before any guest dispatch. A RuntimeError from
        # execute_python (or any later host work) means the run itself failed;
        # reporting host setup there would misdirect the operator and expose a
        # sanitized-but-wrong cause.
        if runtime_unavailable:
            return {
                "success": False,
                "error": (
                    "Mini-app runtime unavailable on this host. Probe "
                    "mini_app_status for the reason; host setup: "
                    "docs/deployment/FIRECRACKER_HOST_SETUP.md"
                ),
                "reason": RUNTIME_UNAVAILABLE_REASON,
            }
        return {"success": False, "error": "Mini-app run failed"}
    except Exception as e:  # noqa: BLE001
        logger.error("MiniApp run_stateful failed for %s: %s", canvas_id, e)
        return {"success": False, "error": "Mini-app run failed"}
    finally:
        # Per-run counter semantics: release this run's caps/KillRun counters
        # so the next run of the same instance starts fresh.
        try:
            if run_id:
                from core import sandbox_caps
                sandbox_caps.release_run(run_id)
        except Exception as rel_e:  # noqa: BLE001
            logger.debug("mini-app counter release failed: %s", rel_e)


def _execute_storage_op(
    valid_op: Dict[str, Any],
    storage: Any,
    db: Session,
    canvas: Any,
    app: Any,
    created_by: Optional[str] = None,
    *,
    defer_commit: bool = False,
) -> Dict[str, Any]:
    """Execute a validated storage op against the backend + rows.

    ``created_by`` is the acting user of the run (attribution parity with
    ``_execute_record_op``); falls back to the app author for legacy callers.
    """
    from core.mini_app_storage import asset_storage_key, new_asset_storage_key, validate_asset_key
    from core.models import MiniAppAsset

    op = valid_op["op"]
    key = valid_op["key"]
    try:
        validate_asset_key(key)
    except ValueError:
        return {"op": op, "key": key, "ok": False, "error": "invalid_key"}

    try:
        row = db.query(MiniAppAsset).filter_by(
            canvas_id=canvas.id, tenant_id=canvas.tenant_id, key=key,
        ).first() if op in {"put", "get", "delete"} else None
        if op == "put":
            generation = new_asset_storage_key()
            uri = storage.store(generation, valid_op["data"], content_type=valid_op.get("content_type"))
            if row is None:
                db.add(MiniAppAsset(
                    canvas_id=canvas.id,
                    tenant_id=canvas.tenant_id,
                    key=key,
                    storage_key=generation,
                    uri=uri,
                    content_type=valid_op.get("content_type"),
                    size=len(valid_op["data"]),
                    created_by=created_by or app.created_by,
                ))
            else:
                row.uri = uri
                row.storage_key = generation
                row.content_type = valid_op.get("content_type")
                row.size = len(valid_op["data"])
            outcome = {"op": "put", "key": key, "ok": True, "uri": uri}
            if defer_commit:
                outcome["asset_effect"] = {
                    "storage_key": generation, "sha256": hashlib.sha256(valid_op["data"]).hexdigest(),
                    "size": len(valid_op["data"]), "content_type": valid_op.get("content_type"),
                }
            else:
                db.commit()
            return outcome
        if row is None and op in {"get", "delete"}:
            return {"op": op, "key": key, "ok": False, "error": "not_found"}
        physical_key = asset_storage_key(key, row)
        if op == "get":
            data = storage.retrieve(physical_key)
            if data is None:
                return {"op": "get", "key": key, "ok": False, "error": "not_found"}
            # Base64 so binary assets (xlsx/images/pdf) round-trip losslessly
            # through the JSON envelope. The previous utf-8 decode corrupted
            # non-text assets via errors="replace".
            import base64

            return {
                "op": "get", "key": key, "ok": True,
                "data": base64.b64encode(data).decode("ascii"),
                "encoding": "base64",
                "size": len(data),
            }
        if op == "delete":
            # Unpublish in SQL. Physical bytes remain readable if the row survives.
            db.delete(row)
            db.commit()
            return {"op": "delete", "key": key, "ok": True}
    except Exception as e:  # noqa: BLE001
        logger.warning("storage_op %s %s failed: %s", op, key, e)
        outcome = {"op": op, "key": key, "ok": False, "error": "failed"}
        if op in {"put", "delete"}:
            # A storage mutation can take effect before either its response
            # or the metadata commit fails. Roll back pending metadata so a
            # later commit cannot turn that failure into an apparent success.
            try:
                db.rollback()
            except SQLAlchemyError:
                # Commit might already have completed before the error.
                logger.warning("Could not roll back mini-app storage metadata")
            outcome["effect"] = "unknown"
        return outcome
    return {"op": op, "key": key, "ok": False, "error": "unknown_op"}


def _validate_record_op(op: Any, max_record_bytes: int) -> Optional[Dict[str, Any]]:
    """Validate one ``record_ops`` envelope entry; return None when invalid.

    Mirrors ``_validate_storage_op``: unknown ops are skipped with a warning
    (never executed, never crash the run). Series names must match the
    ``^[a-z0-9_]{1,64}$`` allowlist; record payloads must be JSON-serializable
    dicts within ``max_record_bytes``; filters are equality dicts of scalars.
    """
    from core.mini_app_db_service import validate_filter, validate_record_data, validate_series

    if not isinstance(op, dict):
        return None
    op_type = op.get("op")
    if op_type not in {
        "append", "get", "query", "count", "update", "update_many",
        "delete", "delete_series", "clear", "list_series",
    }:
        return None

    if op_type not in {"clear", "list_series"}:
        series = validate_series(op.get("series"))
        if series is None:
            return None
    else:
        series = None

    valid: Dict[str, Any] = {"op": op_type, "series": series}

    if op_type in {"append", "update", "update_many"}:
        data = op.get("data")
        if not validate_record_data(data, max_record_bytes):
            return None
        valid["data"] = data
    if op_type == "append":
        rid = op.get("id")
        if rid is not None and (not isinstance(rid, str) or not rid):
            return None
        valid["id"] = rid
    if op_type in {"get", "update", "delete"}:
        rid = op.get("id")
        if not isinstance(rid, str) or not rid:
            return None
        valid["id"] = rid
    if op_type in {"query", "count"}:
        f = op.get("filter") or {}
        if not validate_filter(f):
            return None
        valid["filter"] = f
    if op_type == "query":
        limit = op.get("limit", 100)
        if not isinstance(limit, int) or not (1 <= limit <= 10000):
            return None
        order = op.get("order", "desc")
        if order not in {"asc", "desc"}:
            return None
        valid["limit"] = limit
        valid["order"] = order
    if op_type == "update_many":
        f = op.get("filter") or {}
        if not validate_filter(f):
            return None
        valid["filter"] = f
    return valid


_MAX_RECEIPT_ROWS = 1000


def _execute_record_op(
    valid_op: Dict[str, Any],
    db: Session,
    canvas: Any,
    app: Any,
    created_by: Optional[str],
    *,
    max_records: Optional[int] = None,
    max_record_bytes: Optional[int] = None,
    receipt: Optional[Dict[str, Any]] = None,
    defer_commit: bool = False,
) -> Dict[str, Any]:
    """Execute a validated record op against the mini-app DB store.

    ``max_records`` / ``max_record_bytes`` carry the manifest-declared caps so
    the store's limits (rows/series, per-record size after merge) hold on this
    path too.

    ``receipt`` is supplied only by the agent-facing ``mini_app_db_write``
    producer. When present, the exact affected record ids/sequences/material
    digests and the executor-owned operation identity are appended as a
    ``CanvasAudit`` row in the SAME transaction as the record mutation.
    """
    from core.mini_app_db_service import (
        DEFAULT_MAX_RECORD_BYTES, RecordConflict, append_record, clear_records,
        count_records, delete_record, delete_series, get_record, list_series,
        query_records, update_many_records, update_record,
    )

    op = valid_op["op"]
    series = valid_op.get("series")
    write_op = op in {
        "append", "update", "update_many", "delete", "delete_series", "clear"}
    write_receipt = bool(receipt is not None and write_op)
    commit = not (write_receipt or defer_commit)
    receipt_details: Dict[str, Any] = dict(receipt or {})
    base: Dict[str, Any] = {"op": op}
    if series is not None:
        base["series"] = series

    def _finalize(result: Dict[str, Any], effect: Dict[str, Any]) -> Dict[str, Any]:
        if not write_receipt or not result.get("ok"):
            return result
        from core.models import CanvasAudit

        details = {
            **receipt_details,
            "canvas_id": canvas.id,
            "app_id": app.id,
            "tenant_id": canvas.tenant_id,
            "actor_id": created_by,
            "op": op,
            "series": series,
            "effect": effect,
        }
        receipt_id = str(uuid.uuid4())
        db.add(CanvasAudit(
            id=receipt_id,
            canvas_id=canvas.id,
            tenant_id=canvas.tenant_id,
            action_type="mini_app_db_write",
            user_id=created_by,
            canvas_type=getattr(canvas, "canvas_type", None),
            details_json=details,
        ))
        db.commit()
        return {**result, "audit_id": receipt_id, "canvas_id": canvas.id}

    try:
        if op == "append":
            row = append_record(
                db, canvas.id, canvas.tenant_id, app.id,
                series, valid_op["data"], record_id=valid_op.get("id"),
                created_by=created_by,
                max_records=max_records,
                commit=commit,
            )
            return _finalize(
                {**base, "ok": True, "id": row["id"], "seq": row["seq"]},
                {
                    "record_id": row["id"],
                    "requested_id": valid_op.get("id"),
                    "seq": int(row["seq"] or 0),
                    "data": valid_op["data"],
                    "data_sha256": _json_sha256(valid_op["data"]),
                },
            )
        if op == "get":
            row = get_record(db, canvas.id, series, valid_op["id"])
            if row is None:
                return {**base, "ok": False, "error": "not_found"}
            return {**base, "ok": True, "record": row}
        if op == "query":
            rows = query_records(
                db, canvas.id, series,
                f=valid_op.get("filter"), limit=valid_op.get("limit", 100),
                order=valid_op.get("order", "desc"),
            )
            return {**base, "ok": True, "records": rows, "count": len(rows)}
        if op == "count":
            n = count_records(db, canvas.id, series=series, f=valid_op.get("filter"))
            return {**base, "ok": True, "count": n}
        if op == "update":
            prior = get_record(db, canvas.id, series, valid_op["id"])
            if prior is None:
                return {**base, "ok": False, "error": "not_found"}
            row = update_record(
                db, canvas.id, series, valid_op["id"], valid_op["data"],
                max_bytes=max_record_bytes or DEFAULT_MAX_RECORD_BYTES,
                commit=commit,
            )
            if row is None:
                return {**base, "ok": False, "error": "not_found"}
            return _finalize(
                {**base, "ok": True, "record": row},
                {
                    "record_id": row["id"],
                    "seq": int(row["seq"] or 0),
                    "data": row["data"],
                    "data_sha256": _json_sha256(row["data"]),
                    "prior_data": prior.get("data"),
                    "prior_seq": int(prior.get("seq") or 0),
                    "prior_sha256": _json_sha256(prior.get("data")),
                },
            )
        if op == "update_many":
            filt = valid_op.get("filter") or {}
            prior_rows = query_records(
                db, canvas.id, series, f=filt,
                limit=_MAX_RECEIPT_ROWS, order="asc",
            ) if write_receipt else []
            if write_receipt and len(prior_rows) >= _MAX_RECEIPT_ROWS:
                return {
                    **base, "ok": False, "error": "receipt_too_large",
                    "action_result": "uncertain",
                }
            candidate_ids = (
                [str(item["id"]) for item in prior_rows]
                if write_receipt else None)
            updated_ids: List[str] = []
            n = update_many_records(
                db, canvas.id, series, filt, valid_op["data"],
                max_bytes=max_record_bytes or DEFAULT_MAX_RECORD_BYTES,
                commit=commit,
                candidate_ids=candidate_ids,
                updated_ids_out=updated_ids,
            )
            if write_receipt:
                records = []
                for prior in prior_rows:
                    current = get_record(
                        db, canvas.id, series, str(prior["id"]))
                    if current is None:
                        return {
                            **base, "ok": False, "error": "conflict",
                            "action_result": "uncertain",
                        }
                    records.append({
                        "id": str(current["id"]),
                        "seq": int(current["seq"] or 0),
                        "prior_sha256": _json_sha256(prior.get("data")),
                        "data_sha256": _json_sha256(current.get("data")),
                    })
                return _finalize(
                    {**base, "ok": True, "updated": n},
                    {
                        "filter": filt,
                        "data": valid_op["data"],
                        "data_sha256": _json_sha256(valid_op["data"]),
                        "updated": n,
                        "records": records,
                    },
                )
            return {**base, "ok": True, "updated": n}
        if op == "delete":
            prior = get_record(db, canvas.id, series, valid_op["id"])
            if prior is None:
                return {**base, "ok": False, "error": "not_found"}
            ok = delete_record(
                db, canvas.id, series, valid_op["id"], commit=commit)
            if not ok:
                return {**base, "ok": False, "error": "not_found"}
            return _finalize(
                {**base, "ok": True, "id": valid_op["id"]},
                {
                    "record_id": valid_op["id"],
                    "seq": int(prior.get("seq") or 0),
                    "prior_data": prior.get("data"),
                    "prior_sha256": _json_sha256(prior.get("data")),
                },
            )
        if op == "delete_series":
            prior_rows = query_records(
                db, canvas.id, series, limit=_MAX_RECEIPT_ROWS,
                order="asc") if write_receipt else []
            if write_receipt and len(prior_rows) >= _MAX_RECEIPT_ROWS:
                return {
                    **base, "ok": False, "error": "receipt_too_large",
                    "action_result": "uncertain",
                }
            candidate_ids = (
                [str(item["id"]) for item in prior_rows]
                if write_receipt else None)
            n = delete_series(
                db, canvas.id, series, commit=commit,
                candidate_ids=candidate_ids)
            if n == 0:
                return {**base, "ok": True, "deleted": 0}
            if write_receipt:
                return _finalize(
                    {**base, "ok": True, "deleted": n},
                    {
                        "records": [
                            {
                                "id": str(item["id"]),
                                "seq": int(item.get("seq") or 0),
                                "data_sha256": _json_sha256(item.get("data")),
                            }
                            for item in prior_rows
                        ],
                    },
                )
            return {**base, "ok": True, "deleted": n}
        if op == "clear":
            prior_rows = []
            if write_receipt:
                from core.models import CanvasRecord

                rows = (
                    db.query(CanvasRecord)
                    .filter(CanvasRecord.canvas_id == canvas.id)
                    .order_by(CanvasRecord.seq.asc())
                    .limit(_MAX_RECEIPT_ROWS)
                    .all()
                )
                if len(rows) >= _MAX_RECEIPT_ROWS:
                    return {
                        **base, "ok": False, "error": "receipt_too_large",
                        "action_result": "uncertain",
                    }
                prior_rows = [
                    {
                        "id": str(row.id),
                        "seq": int(row.seq or 0),
                        "data": row.data,
                    }
                    for row in rows
                ]
            candidate_ids = (
                [str(item["id"]) for item in prior_rows]
                if write_receipt else None)
            n = clear_records(
                db, canvas.id, commit=commit, candidate_ids=candidate_ids)
            if n == 0:
                return {**base, "ok": True, "deleted": 0}
            if write_receipt:
                return _finalize(
                    {**base, "ok": True, "deleted": n},
                    {
                        "records": [
                            {
                                "id": str(item["id"]),
                                "seq": int(item.get("seq") or 0),
                                "data_sha256": _json_sha256(item.get("data")),
                            }
                            for item in prior_rows
                        ],
                    },
                )
            return {**base, "ok": True, "deleted": n}
        if op == "list_series":
            return {**base, "ok": True, "series": list_series(db, canvas.id)}
    except RecordConflict:
        db.rollback()
        return {
            **base, "ok": False, "error": "conflict",
            "action_result": "proven_not_applied",
        }
    except ValueError as e:
        # Store-cap enforcement (rows/series, post-merge size) — fail closed
        # with a structured error, never a generic 500.
        db.rollback()
        logger.warning("record_op %s cap hit for %s: %s", op, canvas.id, e)
        return {
            **base,
            "ok": False,
            "error": "series_cap" if op == "append" else "size_cap",
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("record_op %s failed: %s", op, type(e).__name__)
        try:
            db.rollback()
        except SQLAlchemyError:
            logger.warning("Could not roll back mini-app record mutation")
        result = {**base, "ok": False, "error": "failed"}
        if write_op:
            result["effect"] = "unknown"
        return result
    return {**base, "ok": False, "error": "unknown_op"}


async def _broadcast_db(user_id: str, canvas_id: str, results: List[Dict[str, Any]]) -> None:
    """Fire-and-forget WS broadcast of committed record mutations (live charts)."""
    try:
        from core.websockets import manager as ws_manager

        await ws_manager.broadcast(f"user:{user_id}", {
            "type": "canvas:update",
            "data": {
                "action": "mini_app_db",
                "canvas_id": canvas_id,
                "ops": results,
            },
        })
    except Exception as e:  # noqa: BLE001
        logger.debug("MiniApp db WS broadcast skipped: %s", e)


async def _broadcast_state(user_id: str, canvas_id: str, version: int, state: Any) -> None:
    try:
        from core.websockets import manager as ws_manager

        await ws_manager.broadcast(f"user:{user_id}", {
            "type": "canvas:update",
            "data": {
                "action": "mini_app_state",
                "canvas_id": canvas_id,
                "version": version,
                "data": state,
            },
        })
    except Exception as e:  # noqa: BLE001
        logger.debug("MiniApp state WS broadcast skipped: %s", e)


# ===========================================================================
# Agent harness — acceptance tests, logic checkpoints, constraint probe
# ---------------------------------------------------------------------------
# Research-backed additions to the coding harness (generator-evaluator loop,
# clean-state recovery, constraint observability):
#   * ``mini_app_set_tests`` / ``mini_app_run_tests`` — the agent declares
#     given-state→expected-state cases; the harness runs each in the microVM
#     and reports per-case pass/fail + diffs, so the agent self-corrects
#     without a human in the loop (the "feedback loop" / "lint as prompt").
#   * ``mini_app_logic_history`` / ``mini_app_revert_logic`` — every
#     write_logic is checkpointed to the audit trail; the agent can list
#     versions and revert to a known-good source ("leave the environment in a
#     clean state").
#   * ``mini_app_status`` — a constraint probe surfacing syntax validity,
#     effective scopes (viewer tier ∩ declared), dep-scan state, rootfs
#     presence, and Firecracker availability before the agent iterates.
# ===========================================================================


# ---------------------------------------------------------------------------
# Logic checkpoints (versioned snapshots in the audit trail)
# ---------------------------------------------------------------------------
def _logic_version_number(db: Session, canvas_id: str) -> int:
    """1-based next version for a canvas's ``mini_app_logic`` snapshots."""
    from sqlalchemy import func

    from core.models import CanvasAudit

    n = (
        db.query(func.count(CanvasAudit.id))
        .filter(
            CanvasAudit.canvas_id == canvas_id,
            CanvasAudit.action_type == "mini_app_logic",
        )
        .scalar()
    )
    return int(n or 0) + 1


def record_logic_snapshot(
    db: Session,
    canvas_id: str,
    tenant_id: str,
    app_id: str,
    source: str,
    actor_id: Optional[str] = None,
    *,
    operation_id: str = "",
    request_sha256: str = "",
    source_sha256: Optional[str] = None,
    reverted_to: Optional[int] = None,
    target_audit_id: str = "",
    commit: bool = True,
) -> Dict[str, Any]:
    """Append a versioned checkpoint of the app logic to the audit trail.

    The checkpoint row doubles as the write/revert receipt: it carries the
    executor-owned operation id, the frozen request digest and the exact source
    digest. ``commit=False`` keeps it in the caller's write transaction.
    """
    from core.models import Canvas, CanvasAudit

    # Stamp the canvas's real type — the audit trail is what read_canvas
    # serves, so a typed blueprint must not read back as native mini_app.
    with db.no_autoflush:
        canvas_row = db.query(Canvas).filter(Canvas.id == canvas_id).first()
        canvas_type = (
            canvas_row.canvas_type if canvas_row is not None
            else NATIVE_BASE_CANVAS_TYPE)
        version = _logic_version_number(db, canvas_id)
    receipt_id = str(uuid.uuid4())
    digest = source_sha256 or logic_source_sha256(source)
    details: Dict[str, Any] = {
        "app_id": app_id,
        "version": version,
        "source": source,
        "source_sha256": digest,
        "operation_id": operation_id,
        "request_sha256": request_sha256,
        "tenant_id": tenant_id,
        "actor_id": actor_id,
    }
    if reverted_to is not None:
        details["reverted_to"] = int(reverted_to)
        details["target_audit_id"] = target_audit_id
    db.add(CanvasAudit(
        id=receipt_id,
        canvas_id=canvas_id,
        tenant_id=tenant_id,
        action_type="mini_app_logic",
        user_id=actor_id,
        canvas_type=canvas_type,
        details_json=details,
    ))
    if commit:
        db.commit()
    return {"version": version, "audit_id": receipt_id}


def list_logic_history(app: Any, db: Session) -> List[Dict[str, Any]]:
    """Return the app's logic checkpoint versions, oldest → newest."""
    from core.models import CanvasAudit

    rows = (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_id == app.blueprint_canvas_id,
            CanvasAudit.action_type == "mini_app_logic",
        )
        .order_by(CanvasAudit.created_at.asc())
        .all()
    )
    out: List[Dict[str, Any]] = []
    for r in rows:
        details = r.details_json or {}
        source = details.get("source") or ""
        out.append({
            "version": details.get("version"),
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "created_by": r.user_id,
            "preview": source[:200],
        })
    return out


def revert_logic(
    app: Any,
    db: Session,
    version: int,
    actor_id: Optional[str] = None,
    *,
    operation_id: str = "",
    request_sha256: str = "",
    expected_source_sha256: Optional[str] = None,
    expected_source_present: Optional[bool] = None,
) -> Dict[str, Any]:
    """Restore a previously checkpointed logic version onto the blueprint canvas.

    Writes a fresh checkpoint for the reverted source so the revert itself is
    visible in history (never silently loses the reverted-from state). The
    logic write and the new checkpoint/receipt commit together, and the write
    is a compare-and-swap on the prior controller source.

    ``expected_source_sha256`` / ``expected_source_present`` are the reader's
    baseline (from GET /api/canvas/{id}/logic). Supplying them makes the CAS
    bind to the source the caller actually read, so a peer save between that
    read and this restore fails before any logic row or checkpoint changes.
    Omitting both preserves the legacy restore contract.
    """
    from core.canvas_logic_service import CanvasLogicService
    from core.models import CanvasAudit

    rows = (
        db.query(CanvasAudit)
        .filter(
            CanvasAudit.canvas_id == app.blueprint_canvas_id,
            CanvasAudit.action_type == "mini_app_logic",
        )
        .order_by(CanvasAudit.created_at.asc())
        .all()
    )
    target = None
    for r in rows:
        if (r.details_json or {}).get("version") == version:
            target = r
            break
    if target is None:
        raise ValueError(f"Logic version {version} not found for app '{app.id}'")

    source = (target.details_json or {}).get("source") or ""
    target_source_sha256 = logic_source_sha256(source)
    baseline_kwargs: Dict[str, Any] = {}
    if expected_source_present is not None:
        baseline_kwargs["expected_source_present"] = expected_source_present
        if expected_source_sha256 is not None:
            baseline_kwargs["expected_source_sha256"] = expected_source_sha256
    elif expected_source_sha256 is not None:
        # Legacy callers pass only the digest; that still means "a source row
        # existed and had this exact body".
        baseline_kwargs["expected_source_sha256"] = expected_source_sha256
    CanvasLogicService(db).save_logic(
        canvas_id=app.blueprint_canvas_id,
        source=source,
        created_by=actor_id,
        commit=False,
        require_cas=True,
        **baseline_kwargs,
    )
    snapshot = record_logic_snapshot(
        db,
        canvas_id=app.blueprint_canvas_id,
        tenant_id=app.tenant_id,
        app_id=app.id,
        source=source,
        actor_id=actor_id,
        operation_id=operation_id,
        request_sha256=request_sha256,
        source_sha256=target_source_sha256,
        reverted_to=version,
        target_audit_id=str(target.id or ""),
        commit=False,
    )
    db.commit()
    # ``version`` is the NEW checkpoint just written (the current head),
    # not the reverted-to target — otherwise callers report a stale version
    # after a revert (the newest checkpoint is what counts as "current").
    return {
        "success": True,
        "app_id": app.id,
        "version": snapshot["version"],
        "reverted_to": version,
        "source": source,
        "target_audit_id": str(target.id or ""),
        "source_sha256": target_source_sha256,
        "source_present": True,
        "audit_id": snapshot.get("audit_id"),
    }


# ---------------------------------------------------------------------------
# Acceptance tests — the generator-evaluator feedback loop
# ---------------------------------------------------------------------------
async def run_tests(
    app_id: str,
    blueprint_canvas_id: str,
    tests: List[Dict[str, Any]],
    viewer: Any = None,
    viewer_tier: Optional[str] = None,
    expected_source_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Run each acceptance case in the microVM (dry) and grade it.

    Each case runs ``run_stateful(..., persist=False, initial_state=case
    ["initial_state"])`` so it is self-contained. ``expect_state`` is a subset
    match; ``expect_ops`` is a subset of proposed ``{op, key}`` pairs. Every
    case is reported (never short-circuited) so the agent sees the full diff
    and can self-correct across all failures at once.
    """
    results: List[Dict[str, Any]] = []
    passed = 0
    for i, case in enumerate(tests):
        name = (case.get("name") if isinstance(case, dict) else None) or f"case-{i}"
        try:
            validate_tests([case])
        except ValueError as exc:
            results.append({"name": name, "passed": False, "error": str(exc)})
            continue

        try:
            res = await run_stateful(
                blueprint_canvas_id,
                inputs=case.get("inputs") or {},
                user_id=getattr(viewer, "id", None),
                persist=False,
                viewer=viewer,
                viewer_tier=viewer_tier,
                initial_state=case.get("initial_state"),
                **({"expected_source_sha256": expected_source_sha256}
                   if expected_source_sha256 is not None else {}),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Acceptance case %s raised: %s", name, e)
            results.append({"name": name, "passed": False, "error": "test run raised"})
            continue

        if not res.get("success"):
            if expected_source_sha256 is not None and res.get("error") == "mini_app_logic_changed":
                return {"interrupted": True, "error": "mini_app_logic_changed"}
            failed = {
                "name": name,
                "passed": False,
                "error": res.get("error", "run failed"),
            }
            # Preserve only the stable typed runtime-block reason; the human
            # error copy is never parsed. A blocked case did not execute.
            if res.get("reason") == RUNTIME_UNAVAILABLE_REASON:
                failed["reason"] = RUNTIME_UNAVAILABLE_REASON
            # Project only the validated typed field from the failed run; raw
            # runtime text/streams and unrelated result metadata stay out.
            controller_error = valid_controller_error(res.get("controller_error"))
            if controller_error is not None:
                failed["controller_error"] = controller_error
            results.append(failed)
            continue

        actual = res.get("state") or {}
        expect = case.get("expect_state") or {}
        diff = {
            k: (
                {"expected": v, "actual": actual[k]}
                if k in actual
                else {"expected": v, "actual": None, "missing": True}
            )
            for k, v in expect.items()
            if k not in actual or actual[k] != v
        }
        state_ok = not diff

        proposed = res.get("proposed_ops") or []
        exp_ops = case.get("expect_ops") or []
        ops_ok = all(
            any(
                (o.get("op") == eo.get("op") and o.get("key") == eo.get("key"))
                for o in proposed
            )
            for eo in exp_ops
        )

        ok = bool(res.get("success")) and state_ok and ops_ok
        if ok:
            passed += 1
        results.append({
            "name": name,
            "passed": ok,
            "state": actual,
            "diff": diff,
            "ops_ok": ops_ok,
            "stdout_tail": (res.get("stdout") or "")[-200:],
        })
    return {"passed": passed, "total": len(results), "results": results}


# ---------------------------------------------------------------------------
# Constraint probe — what the agent can rely on before iterating
# ---------------------------------------------------------------------------
def run_support_probe(app: Any, deps: Any) -> Dict[str, Any]:
    """Shared rootfs + runtime checks; never scans, saves, or executes."""
    import os

    from core.mini_app_runtime import get_miniapp_rootfs_dir, get_miniapp_runtime

    rootfs: Optional[Dict[str, Any]] = None
    if deps:
        path = os.path.join(get_miniapp_rootfs_dir(), f"miniapp-{app.id}.ext4")
        rootfs = {
            "path": path,
            "present": os.path.isfile(path),
            # docker-dev builds a Docker image from deps instead — no ext4
            # rootfs needed on a dev host.
            "required": not is_docker_dev_selected(),
        }

    runtime_available, runtime_reason = True, None
    try:
        get_miniapp_runtime()
    except RuntimeError as e:
        runtime_available, runtime_reason = False, str(e)
    except Exception as e:  # noqa: BLE001
        runtime_available, runtime_reason = False, "runtime init failed"

    return {
        "rootfs": rootfs,
        "runtime_available": runtime_available,
        "runtime_reason": runtime_reason,
    }


def status_probe(app: Any, db: Session, viewer: Any = None) -> Dict[str, Any]:
    """Return the app's authoring constraints: syntax, scopes, deps, rootfs, FC."""

    from core.canvas_logic_service import CanvasLogicService
    from core.mini_app_db_service import db_store_enabled
    from core.package_dependency_scanner import PackageDependencyScanner

    manifest = app.manifest or {}
    logic = CanvasLogicService(db).load_logic(app.blueprint_canvas_id) or {}
    source = logic.get("source", "")

    syntax_ok, syntax_error = True, None
    try:
        syntax_check(source)
    except SyntaxError as e:
        syntax_ok, syntax_error = False, str(e)

    deps = manifest.get("dependencies") or []
    scan: Optional[Dict[str, Any]] = None
    if deps:
        try:
            scan = PackageDependencyScanner().scan_packages(list(deps))
        except Exception as e:  # noqa: BLE001
            scan = {"safe": False, "error": "scan failed"}

    support = run_support_probe(app, deps)
    rootfs = support["rootfs"]
    runtime_available = support["runtime_available"]
    runtime_reason = support["runtime_reason"]

    return {
        "app_id": app.id,
        "name": app.name,
        "status": app.status,
        "version": app.version,
        "runtime_image": app.runtime_image,
        "logic": {
            "present": bool(source),
            "source_sha256": logic_source_sha256(source) if source else None,
            "syntax_ok": syntax_ok,
            "syntax_error": syntax_error,
        },
        "scopes": {
            "declared": manifest.get("declared_scopes") or ["*"],
            "effective": list(resolve_effective_scopes(manifest, viewer=viewer)),
        },
        "dependencies": {
            "count": len(deps),
            "scan_safe": bool((scan or {}).get("safe", True)),
            "scan": scan,
        },
        "rootfs": rootfs,
        "runtime": {
            "available": runtime_available,
            "reason": runtime_reason,
            # Which backend will execute: "firecracker" (microVM, prod path)
            # or "docker-dev" (DEV-ONLY local Docker container). Under
            # docker-dev the rootfs field is informational only — not
            # required to run.
            "mode": "docker-dev" if is_docker_dev_selected() else "firecracker",
        },
        "tests": {"count": len(manifest.get("tests") or [])},
        "db": {
            "enabled": db_store_enabled() and bool((manifest.get("db") or {}).get("enabled", True)),
            "config": manifest.get("db") or {},
            "record_queries": ((manifest.get("db") or {}).get("record_queries")) or [],
            "data_sources": manifest.get("data_sources") or [],
            "integrations": (manifest.get("integrations")
                              if manifest.get("integrations") is not None
                              else manifest.get("mcp_servers")) or [],
        },
    }
