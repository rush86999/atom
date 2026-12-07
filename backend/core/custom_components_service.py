"""
Custom Canvas Components Service

Manages custom HTML/CSS/JS components for canvas presentations with:
- Component CRUD operations
- Version control and rollback
- Security sanitization (HTML, CSS, JS)
- Governance integration
- Usage tracking
"""

from datetime import datetime
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import uuid
from sqlalchemy import and_, desc, func, or_
from sqlalchemy.orm import Session

from core.models import (
    AgentExecution,
    AgentRegistry,
    AgentStatus,
    CanvasAudit,
    ComponentUsage,
    ComponentVersion,
    CustomComponent,
    User,
)

logger = logging.getLogger(__name__)


class ComponentSecurityError(Exception):
    """Raised when component content fails security validation."""

    def __init__(self, message: str, component_name: str = "", validation_reason: str = ""):
        super().__init__(message)
        self.component_name = component_name
        self.validation_reason = validation_reason

    def __str__(self):
        msg = super().__str__()
        if self.component_name:
            msg += f" (Component: {self.component_name})"
        if self.validation_reason:
            msg += f" (Reason: {self.validation_reason})"
        return msg


class ComponentVersionConflictError(ValueError):
    """Raised when a concurrent writer advanced a component revision first."""


class CustomComponentsService:
    """
    Service for managing custom canvas components.

    Provides secure CRUD operations for custom components with
    governance integration and audit logging.
    """

    # Number of times a compare-and-swap revision write is retried before the
    # caller is told the component changed concurrently.
    MAX_VERSION_RETRIES = 5

    # Allowed HTML tags (sanitization)
    ALLOWED_HTML_TAGS = {
        'div', 'span', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
        'ul', 'ol', 'li', 'a', 'img', 'button', 'input', 'label',
        'select', 'option', 'textarea', 'form', 'table', 'tr', 'td', 'th',
        'thead', 'tbody', 'strong', 'em', 'code', 'pre', 'blockquote',
        'hr', 'br', 'svg', 'path', 'circle', 'rect', 'line', 'text',
        'canvas', 'video', 'audio', 'source', 'track'
    }

    # Dangerous JavaScript patterns to block
    BLOCKED_JS_PATTERNS = [
        # Dynamic code execution
        r'\beval\b',
        r'Function\s*\(',
        r'window\.Function',
        r'globalThis\.Function',
        r'Function\s*\[',
        r'Function\.constructor',
        r'new\s+Function',
        r'\.constructor\s*\(',
        r'\brequire\s*\(',
        r'\bimport\s*\(',
        r'\bprocess\b',
        # DOM injection / XSS sinks
        r'document\.write\s*\(',
        r'document\.writeln\s*\(',
        r'insertAdjacentHTML\s*\(',
        r'\.innerHTML\s*=',
        r'outerHTML\s*=',
        r'document\s*\.\s*createElement\s*\(\s*["\']script',
        r'<script',
        # Data exfiltration / storage access
        r'\bfetch\s*\(',
        r'\bXMLHttpRequest\b',
        r'\bsendBeacon\b',
        r'document\s*\.\s*cookie',
        r'document\s*\[\s*["\']cookie["\']\s*\]',
        r'\blocalStorage\b',
        r'\bsessionStorage\b',
        r'\bpostMessage\b',
        # Navigation / redirect
        r'window\.location',
        r'\.src\s*=\s*["\']javascript:',
        r'setTimeout\s*\(\s*["\']',
        r'setInterval\s*\(\s*["\']',
        # Prototype pollution
        r'__proto__',
        r'constructor\s*\[',
    ]

    # Allowed external dependencies (whitelist)
    ALLOWED_DEPENDENCIES = [
        'https://cdn.jsdelivr.net/npm/*',
        'https://cdnjs.cloudflare.com/ajax/libs/*',
        'https://unpkg.com/*',
    ]

    def __init__(
        self, db: Session, *, caller_scope: Optional[tuple[Optional[str], Optional[str]]] = None,
    ):
        self.db = db
        self.caller_scope = caller_scope

    def _component_query(self, user_id: Optional[str]):
        query = self.db.query(CustomComponent)
        if self.caller_scope is None:
            return query

        workspace_id, tenant_id = self.caller_scope
        workspace = CustomComponent.workspace_id
        tenant = CustomComponent.tenant_id
        owner_legacy = and_(
            CustomComponent.created_by == user_id,
            or_(workspace.is_(None), tenant.is_(None)),
            or_(workspace.is_(None), workspace == workspace_id),
            or_(tenant.is_(None), tenant == tenant_id),
        )
        if workspace_id and tenant_id:
            return query.filter(or_(
                and_(workspace == workspace_id, tenant == tenant_id), owner_legacy,
            ))
        return query.filter(owner_legacy)

    # ========================================================================
    # Component CRUD Operations
    # ========================================================================

    def create_component(
        self,
        user_id: str,
        name: str,
        html_content: str,
        css_content: Optional[str] = None,
        js_content: Optional[str] = None,
        description: Optional[str] = None,
        category: str = "custom",
        props_schema: Optional[Dict[str, Any]] = None,
        default_props: Optional[Dict[str, Any]] = None,
        dependencies: Optional[List[str]] = None,
        is_public: bool = False,
        agent_id: Optional[str] = None,
        agent_execution_id: Optional[str] = None,
        *,
        workspace_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create a new custom component.

        Args:
            user_id: Owner user ID
            name: Component name
            html_content: HTML template
            css_content: Optional CSS styles
            js_content: Optional JavaScript behavior (AUTONOMOUS only)
            description: Component description
            category: Component category
            props_schema: JSON schema for component properties
            default_props: Default property values
            dependencies: External library dependencies
            is_public: Share with other users
            agent_id: Agent creating component (for governance)
            agent_execution_id: Execution record ID

        Returns:
            Created component data

        Raises:
            ComponentSecurityError: If content fails security validation
        """
        # Security checks
        if js_content:
            self._check_governance_for_js(agent_id)

        # Reject duplicate names (CustomComponent.name is unique)
        existing = self.db.query(CustomComponent).filter(
            CustomComponent.name == name
        ).first()
        if existing:
            raise ValueError(f"Component '{name}' already exists")

        # Generate unique slug
        base_slug = self._slugify(name)
        slug = self._generate_unique_slug(base_slug)

        # Validate and sanitize content
        html_sanitized = self._sanitize_html(html_content)
        css_sanitized = self._sanitize_css(css_content) if css_content else None
        js_sanitized = self._validate_js(js_content) if js_content else None

        # Validate dependencies
        if dependencies:
            self._validate_dependencies(dependencies)

        # Create component
        component = CustomComponent(
            id=str(uuid.uuid4()),
            created_by=user_id,
            workspace_id=workspace_id,
            tenant_id=tenant_id,
            name=name,
            display_name=name,
            slug=slug,
            component_type=category,
            description=description,
            html_content=html_sanitized,
            css_content=css_sanitized,
            js_content=js_sanitized,
            props_schema=props_schema,
            default_props=default_props or {},
            is_public=is_public,
            min_maturity_level="AUTONOMOUS" if js_content else "SUPERVISED",
            current_version=1,
            is_active=True
        )

        # Persist the component and its initial history entry in a single
        # transaction. Committing the parent first previously allowed a
        # history-write failure to leave a revision with no version row.
        try:
            self.db.add(component)
            version = ComponentVersion(
                id=str(uuid.uuid4()),
                component_id=component.id,
                version_number=1,
                html_content=html_sanitized,
                css_content=css_sanitized,
                js_content=js_sanitized,
                change_summary=f"Initial version created by {user_id}",
                created_by=user_id
            )
            self.db.add(version)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        self.db.refresh(component)

        logger.info(
            f"Created custom component '{name}' (ID: {component.id}, slug: {slug}) "
            f"with JS={'yes' if js_content else 'no'}"
        )

        return {
            "component_id": component.id,
            "name": component.name,
            "slug": component.slug,
            "description": component.description,
            "category": component.component_type,
            "html_content": component.html_content,
            "css_content": component.css_content,
            "has_js": bool(component.js_content),
            "is_public": component.is_public,
            "version": component.current_version,
            "created_at": component.created_at.isoformat()
        }

    def get_component(
        self,
        component_id: Optional[str] = None,
        slug: Optional[str] = None,
        user_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get a component by ID or slug.

        Args:
            component_id: Component ID
            slug: Component slug (alternative lookup)
            user_id: User ID (for permission check)

        Returns:
            Component data
        """
        if not component_id and not slug:
            return {"error": "Either component_id or slug required"}

        # Build query
        query = self._component_query(user_id).filter(
            CustomComponent.is_active == True
        )

        if component_id:
            query = query.filter(CustomComponent.id == component_id)
        else:
            query = query.filter(CustomComponent.slug == slug)

        component = query.first()

        if not component:
            return {"error": "Component not found"}

        # Check access permission
        if component.created_by != user_id and not component.is_public:
            return {"error": "Access denied: Component is private"}

        return {
            "component_id": component.id,
            "name": component.name,
            "slug": component.slug,
            "description": component.description,
            "category": component.component_type,
            "html_content": component.html_content,
            "css_content": component.css_content,
            "js_content": component.js_content if component.created_by == user_id else None,  # JS only for owner
            "props_schema": component.props_schema,
            "default_props": component.default_props,
            "has_js": bool(component.js_content),
            "is_public": component.is_public,
            "version": component.current_version,
            "created_at": component.created_at.isoformat(),
            "updated_at": component.updated_at.isoformat() if component.updated_at else None
        }

    def list_components(
        self,
        user_id: Optional[str] = None,
        category: Optional[str] = None,
        is_public: Optional[bool] = None,
        limit: int = 50
    ) -> Dict[str, Any]:
        """
        List components with optional filtering.

        Args:
            user_id: User ID (to include private components)
            category: Filter by category
            is_public: Filter by public/private
            limit: Max results

        Returns:
            List of components
        """
        query = self._component_query(user_id).filter(
            CustomComponent.is_active == True
        )

        # Filter by access: user's own components OR public components
        if user_id:
            query = query.filter(
                or_(
                    CustomComponent.created_by == user_id,
                    CustomComponent.is_public == True
                )
            )
        else:
            query = query.filter(CustomComponent.is_public == True)

        if category:
            query = query.filter(CustomComponent.component_type == category)

        if is_public is not None:
            query = query.filter(CustomComponent.is_public == is_public)

        components = query.order_by(
            desc(CustomComponent.created_at)
        ).limit(limit).all()

        return {
            "total": len(components),
            "components": [
                {
                    "component_id": c.id,
                    "name": c.name,
                    "slug": c.slug,
                    "description": c.description,
                    "category": c.component_type,
                    "has_js": bool(c.js_content),
                    "is_public": c.is_public,
                    "is_owner": c.created_by == user_id if user_id else False,
                    "version": c.current_version,
                    "created_at": c.created_at.isoformat()
                }
                for c in components
            ]
        }

    def update_component(
        self,
        component_id: str,
        user_id: str,
        name: Optional[str] = None,
        html_content: Optional[str] = None,
        css_content: Optional[str] = None,
        js_content: Optional[str] = None,
        description: Optional[str] = None,
        props_schema: Optional[Dict[str, Any]] = None,
        default_props: Optional[Dict[str, Any]] = None,
        dependencies: Optional[List[str]] = None,
        is_public: Optional[bool] = None,
        change_description: Optional[str] = None,
        agent_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update an existing component (creates new version).

        Args:
            component_id: Component to update
            user_id: User making the update
            ... (other fields same as create_component)
            change_description: Description of changes made

        Returns:
            Updated component data
        """
        # Optimistic compare-and-swap on current_version. A conditional UPDATE
        # works on both PostgreSQL and SQLite (no SELECT ... FOR UPDATE needed),
        # so two concurrent writers cannot both claim the same next revision.
        for _ in range(self.MAX_VERSION_RETRIES):
            component = self._component_query(user_id).filter(
                CustomComponent.id == component_id
            ).first()

            if not component:
                return {"error": "Component not found"}

            # Check ownership
            if component.created_by != user_id:
                return {"error": "Access denied: Not component owner"}

            # Reject rename to an existing name (CustomComponent.name is unique).
            # Mirrors the duplicate check in create_component; without it a rename
            # collision would leak a raw IntegrityError (HTTP 500).
            if name and name != component.name:
                existing = self.db.query(CustomComponent).filter(
                    CustomComponent.name == name
                ).first()
                if existing:
                    raise ValueError(f"Component '{name}' already exists")

            # Security checks for JS
            if js_content is not None and js_content != component.js_content:
                self._check_governance_for_js(agent_id)

            # Validate and sanitize every proposed change before touching the
            # row, so a validation failure cannot leave a half-applied revision.
            changes: Dict[str, Any] = {}
            if name:
                changes["name"] = name
            if html_content is not None:
                changes["html_content"] = self._sanitize_html(html_content)
            if css_content is not None:
                changes["css_content"] = self._sanitize_css(css_content)
            if js_content is not None:
                changes["js_content"] = self._validate_js(js_content)
            if description is not None:
                changes["description"] = description
            if props_schema is not None:
                changes["props_schema"] = props_schema
            if default_props is not None:
                changes["default_props"] = default_props
            if dependencies is not None:
                self._validate_dependencies(dependencies)
            if is_public is not None:
                changes["is_public"] = is_public
            if is_public is True and self.caller_scope and all(self.caller_scope):
                if not component.workspace_id or not component.tenant_id:
                    changes["workspace_id"], changes["tenant_id"] = self.caller_scope

            expected_version = component.current_version
            new_version = expected_version + 1

            update_values = dict(changes)
            update_values["current_version"] = new_version
            update_values["updated_at"] = datetime.now()

            updated_rows = self._component_query(user_id).filter(
                CustomComponent.id == component_id,
                CustomComponent.current_version == expected_version
            ).update(update_values, synchronize_session=False)

            if not updated_rows:
                # Another writer won the race; retry from fresh state.
                self.db.rollback()
                continue

            # Keep the instance in sync with the values written by the bulk
            # UPDATE (bulk updates bypass the identity map).
            for field, value in update_values.items():
                setattr(component, field, value)

            # Create the history row in the SAME transaction as the parent
            # update: one commit covers both, or neither is persisted.
            try:
                version = ComponentVersion(
                    id=str(uuid.uuid4()),
                    component_id=component.id,
                    version_number=new_version,
                    html_content=component.html_content,
                    css_content=component.css_content,
                    js_content=component.js_content,
                    change_summary=change_description or f"Updated to version {new_version}",
                    created_by=user_id
                )
                self.db.add(version)
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

            self.db.refresh(component)

            logger.info(
                f"Updated component '{component.name}' to version {new_version} "
                f"(ID: {component.id})"
            )

            return {
                "component_id": component.id,
                "name": component.name,
                "slug": component.slug,
                "version": new_version,
                "updated_at": component.updated_at.isoformat()
            }

        raise ComponentVersionConflictError(
            f"Component '{component_id}' was modified concurrently; please retry"
        )

    def delete_component(
        self,
        component_id: str,
        user_id: str
    ) -> Dict[str, Any]:
        """
        Soft delete a component (sets is_active=False).

        Args:
            component_id: Component to delete
            user_id: User requesting deletion

        Returns:
            Deletion result
        """
        component = self._component_query(user_id).filter(
            CustomComponent.id == component_id
        ).first()

        if not component:
            return {"error": "Component not found"}

        if component.created_by != user_id:
            return {"error": "Access denied: Not component owner"}

        component.is_active = False
        component.updated_at = datetime.now()
        self.db.commit()

        logger.info(f"Deleted component '{component.name}' (ID: {component_id})")

        return {
            "component_id": component_id,
            "status": "deleted"
        }

    # ========================================================================
    # Version Control
    # ========================================================================

    def get_component_versions(
        self,
        component_id: str,
        user_id: str
    ) -> Dict[str, Any]:
        """
        Get version history for a component.

        Args:
            component_id: Component ID
            user_id: User requesting (must be owner)

        Returns:
            List of versions
        """
        component = self._component_query(user_id).filter(
            CustomComponent.id == component_id
        ).first()

        if not component:
            return {"error": "Component not found"}

        if component.created_by != user_id:
            return {"error": "Access denied: Not component owner"}

        versions = self.db.query(ComponentVersion).filter(
            ComponentVersion.component_id == component_id
        ).order_by(ComponentVersion.version_number.desc()).all()

        return {
            "component_id": component_id,
            "current_version": component.current_version,
            "total_versions": len(versions),
            "versions": [
                {
                    "version_number": v.version_number,
                    "change_summary": getattr(v, "change_summary", None),
                    "created_at": v.created_at.isoformat()
                }
                for v in versions
            ]
        }

    def rollback_component(
        self,
        component_id: str,
        target_version: int,
        user_id: str
    ) -> Dict[str, Any]:
        """
        Rollback component to a previous version.

        Args:
            component_id: Component to rollback
            target_version: Version number to restore
            user_id: User requesting rollback

        Returns:
            Rollback result
        """
        # Use the same compare-and-swap as update_component so concurrent
        # rollbacks cannot claim the same revision, and write the parent state
        # plus its history row in a single commit.
        for _ in range(self.MAX_VERSION_RETRIES):
            component = self._component_query(user_id).filter(
                CustomComponent.id == component_id
            ).first()

            if not component:
                return {"error": "Component not found"}

            if component.created_by != user_id:
                return {"error": "Access denied: Not component owner"}

            # Get target version
            target = self.db.query(ComponentVersion).filter(
                and_(
                    ComponentVersion.component_id == component_id,
                    ComponentVersion.version_number == target_version
                )
            ).first()

            if not target:
                return {"error": "Target version not found"}

            expected_version = component.current_version
            new_version = expected_version + 1

            update_values = {
                "html_content": target.html_content,
                "css_content": target.css_content,
                "js_content": target.js_content,
                "current_version": new_version,
                "updated_at": datetime.now(),
            }

            updated_rows = self._component_query(user_id).filter(
                CustomComponent.id == component_id,
                CustomComponent.current_version == expected_version
            ).update(update_values, synchronize_session=False)

            if not updated_rows:
                # Another writer won the race; retry from fresh state.
                self.db.rollback()
                continue

            for field, value in update_values.items():
                setattr(component, field, value)

            # Create rollback version record in the same transaction.
            try:
                rollback_version = ComponentVersion(
                    id=str(uuid.uuid4()),
                    component_id=component_id,
                    version_number=new_version,
                    html_content=target.html_content,
                    css_content=target.css_content,
                    js_content=target.js_content,
                    change_summary=f"Rollback to version {target_version}",
                    created_by=user_id
                )
                self.db.add(rollback_version)
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

            logger.info(
                f"Rolled back component '{component.name}' from version {target_version} "
                f"to new version {new_version}"
            )

            return {
                "component_id": component_id,
                "previous_version": target_version,
                "new_version": new_version,
                "status": "rolled_back"
            }

        raise ComponentVersionConflictError(
            f"Component '{component_id}' was modified concurrently; please retry"
        )

    # ========================================================================
    # Component Usage
    # ========================================================================

    def record_component_usage(
        self,
        component_id: str,
        canvas_id: str,
        user_id: str,
        session_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        props_passed: Optional[Dict[str, Any]] = None,
        rendering_time_ms: Optional[int] = None,
        error_message: Optional[str] = None,
        governance_check_passed: Optional[bool] = None,
        agent_maturity_level: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Record component usage on a canvas.

        Args:
            component_id: Component used
            canvas_id: Canvas where component was used
            user_id: User who rendered component
            session_id: Optional canvas session
            agent_id: Optional agent that rendered component
            props_passed: Properties passed to component
            rendering_time_ms: Rendering performance
            error_message: Any errors during rendering
            governance_check_passed: Governance check result
            agent_maturity_level: Agent maturity at time of usage

        Returns:
            Usage record
        """
        # Create usage record
        usage = ComponentUsage(
            id=str(uuid.uuid4()),
            component_id=component_id,
            canvas_id=canvas_id,
            execution_context={
                "user_id": user_id,
                "session_id": session_id,
                "agent_id": agent_id,
                "props_passed": props_passed,
                "rendering_time_ms": rendering_time_ms,
                "error_message": error_message,
                "governance_check_passed": governance_check_passed,
                "agent_maturity_level": agent_maturity_level,
            }
        )

        self.db.add(usage)
        self.db.commit()

        return {
            "usage_id": usage.id,
            "component_id": component_id,
            "status": "recorded"
        }

    def get_component_usage_stats(
        self,
        component_id: str,
        user_id: str
    ) -> Dict[str, Any]:
        """
        Get usage statistics for a component.

        Args:
            component_id: Component ID
            user_id: User requesting stats (must be owner)

        Returns:
            Usage statistics
        """
        component = self._component_query(user_id).filter(
            CustomComponent.id == component_id
        ).first()

        if not component:
            return {"error": "Component not found"}

        if component.created_by != user_id:
            return {"error": "Access denied: Not component owner"}

        # Get usage records
        usage_records = self.db.query(ComponentUsage).filter(
            ComponentUsage.component_id == component_id
        ).all()

        # Calculate stats
        total_renders = len(usage_records)
        successful_renders = sum(1 for u in usage_records if not (u.execution_context or {}).get("error_message"))
        # Average rendering time is over the records that actually carry a
        # timing value — a failed render can still have a measured time, and
        # a successful render may omit it. Previously this divided the (mixed)
        # sum by successful_renders, miscomputing the average whenever the two
        # populations differed and silently discarding timing data when no
        # render succeeded.
        timed = [
            (u.execution_context or {}).get("rendering_time_ms")
            for u in usage_records
            if (u.execution_context or {}).get("rendering_time_ms") is not None
        ]
        avg_rendering_time = sum(timed) / len(timed) if timed else 0

        # Top canvases
        canvas_usage = {}
        for u in usage_records:
            canvas_usage[u.canvas_id] = canvas_usage.get(u.canvas_id, 0) + 1

        top_canvases = sorted(canvas_usage.items(), key=lambda x: x[1], reverse=True)[:5]

        return {
            "component_id": component_id,
            "component_name": component.name,
            "total_renders": total_renders,
            "successful_renders": successful_renders,
            "failed_renders": total_renders - successful_renders,
            "success_rate": successful_renders / total_renders if total_renders > 0 else 0,
            "avg_rendering_time_ms": round(avg_rendering_time, 2),
            "top_canvases": [
                {"canvas_id": canvas_id, "render_count": count}
                for canvas_id, count in top_canvases
            ]
        }

    # ========================================================================
    # Security & Governance
    # ========================================================================

    def _check_governance_for_js(self, agent_id: Optional[str] = None):
        """
        Check if agent is allowed to create components with JavaScript.

        Only AUTONOMOUS agents can create components with JavaScript.

        Args:
            agent_id: Agent attempting to create JS component

        Raises:
            ComponentSecurityError: If agent is not AUTONOMOUS
        """
        if not agent_id:
            raise ComponentSecurityError(
                "JavaScript components require AUTONOMOUS agent. "
                "No agent provided."
            )

        agent = self.db.query(AgentRegistry).filter(
            AgentRegistry.id == agent_id
        ).first()

        if not agent:
            raise ComponentSecurityError(f"Agent '{agent_id}' not found")

        if agent.status != AgentStatus.AUTONOMOUS.value:
            raise ComponentSecurityError(
                f"JavaScript components require AUTONOMOUS maturity level. "
                f"Agent '{agent.name}' is at {agent.status} level."
            )

    def _sanitize_html(self, html: str) -> str:
        """
        Sanitize HTML content to remove dangerous tags and attributes.

        Args:
            html: Raw HTML

        Returns:
            Sanitized HTML

        Raises:
            ComponentSecurityError: If HTML contains dangerous content
        """
        # Check for dangerous patterns
        dangerous_patterns = ['<script', 'javascript:', 'onerror=', 'onload=', 'onclick=']

        for pattern in dangerous_patterns:
            if pattern.lower() in html.lower():
                raise ComponentSecurityError(
                    f"HTML contains dangerous pattern: {pattern}"
                )

        # Basic sanitization (in production, use bleach or nh3)
        # For now, just validate structure
        return html

    def _sanitize_css(self, css: str) -> str:
        """
        Sanitize CSS content to remove dangerous rules.

        Args:
            css: Raw CSS

        Returns:
            Sanitized CSS

        Raises:
            ComponentSecurityError: If CSS contains dangerous content
        """
        if not css:
            return css

        # Check for dangerous CSS patterns
        dangerous_patterns = [
            'expression(',
            'javascript:',
            'behavior:url(',
            '-ms-binding',
        ]

        for pattern in dangerous_patterns:
            if pattern.lower() in css.lower():
                raise ComponentSecurityError(
                    f"CSS contains dangerous pattern: {pattern}"
                )

        return css

    def _validate_js(self, js: str) -> str:
        """
        Validate JavaScript content for security.

        Args:
            js: Raw JavaScript

        Returns:
            Validated JavaScript

        Raises:
            ComponentSecurityError: If JS contains dangerous patterns
        """
        if not js:
            return js

        # Check for blocked patterns
        for pattern in self.BLOCKED_JS_PATTERNS:
            if re.search(pattern, js, re.IGNORECASE):
                raise ComponentSecurityError(
                    f"JavaScript contains blocked pattern: {pattern}"
                )

        return js

    def _validate_dependencies(self, dependencies: List[str]):
        """
        Validate external dependencies against whitelist.

        Args:
            dependencies: List of dependency URLs

        Raises:
            ComponentSecurityError: If dependency not in whitelist
        """
        for dep in dependencies:
            # Check against whitelist patterns
            allowed = False
            for allowed_pattern in self.ALLOWED_DEPENDENCIES:
                # Convert glob pattern to regex
                pattern = allowed_pattern.replace('*', '.*')
                if re.match(pattern, dep):
                    allowed = True
                    break

            if not allowed:
                raise ComponentSecurityError(
                    f"Dependency '{dep}' not in allowed list. "
                    f"Allowed patterns: {self.ALLOWED_DEPENDENCIES}"
                )

    # ========================================================================
    # Helper Methods
    # ========================================================================

    def _slugify(self, text: str) -> str:
        """Convert text to URL-friendly slug."""
        # Convert to lowercase and replace spaces with hyphens
        slug = text.lower().strip()
        slug = re.sub(r'[^\w\s-]', '', slug)
        slug = re.sub(r'[-\s]+', '-', slug)
        return slug

    def _generate_unique_slug(self, base_slug: str) -> str:
        """Generate a unique slug by adding suffix if needed."""
        slug = base_slug
        counter = 1

        while self.db.query(CustomComponent).filter(
            CustomComponent.slug == slug
        ).first():
            slug = f"{base_slug}-{counter}"
            counter += 1

        return slug
