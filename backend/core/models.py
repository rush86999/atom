from sqlalchemy import (
    Column, Integer, String, DateTime, ForeignKey, Boolean, Float, Text, Index,
    Table, JSON, MetaData, select, update, delete, func, and_, or_, not_,
    UniqueConstraint, Enum as SQLEnum, BigInteger, TypeDecorator, Numeric, Date,
    CheckConstraint, text
)
from sqlalchemy.orm import relationship, sessionmaker, Session, declared_attr, DeclarativeBase, validates
from sqlalchemy.dialects.postgresql import UUID as PGUUID, JSONB
from typing import Any, Dict, Optional
import uuid
from decimal import Decimal

# pgvector is optional - graceful degradation if not installed
try:
    from pgvector.sqlalchemy import Vector
    PGVECTOR_AVAILABLE = True
except ImportError:
    PGVECTOR_AVAILABLE = False
    # Use JSON as fallback for embedding storage
    Vector = None


class UUID(TypeDecorator):
    """
    Platform-independent UUID type.

    Uses PostgreSQL UUID type when available, falls back to String(36) for SQLite.
    This enables tests to use SQLite in-memory databases while production uses PostgreSQL.
    """
    impl = String(36)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == 'postgresql':
            return dialect.type_descriptor(PGUUID)
        else:
            return dialect.type_descriptor(String(36))

    def process_bind_param(self, value, dialect):
        if value is None:
            return value
        if dialect.name == 'postgresql':
            return value
        return str(value)

    def process_result_value(self, value, dialect):
        if value is None:
            return value
        if dialect.name == 'postgresql':
            return value
        return str(value)


class JSONColumn(TypeDecorator):
    """
    Platform-independent JSON type.

    Uses PostgreSQL JSONB type when available for better performance,
    falls back to JSON for SQLite and other databases.
    This enables tests to use SQLite in-memory databases while production uses PostgreSQL.
    """
    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == 'postgresql':
            return dialect.type_descriptor(JSONB)
        else:
            return dialect.type_descriptor(JSON)


class JSONBColumn(TypeDecorator):
    """
    PostgreSQL-specific JSONB type for fields that require JSONB operators.

    NOTE: GraphRAG functionality will NOT work on SQLite (JSON) as it requires 
    JSONB operators (@>, ?, etc.) which are only available in PostgreSQL.

    WARNING: This type primarily works with PostgreSQL.
    Use this ONLY for fields that need:
    - JSONB query operators (@>, ?, ?, etc.)
    - JSONPath expressions
    - GIN indexes for JSON queries
    """
    impl = JSONB
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == 'postgresql':
            return dialect.type_descriptor(JSONB)
        else:
            # Fallback to JSON for SQLite/etc to support tests and local development
            return dialect.type_descriptor(JSON)

from sqlalchemy.orm import relationship, backref
from sqlalchemy.sql import func
import enum
from datetime import datetime, timezone
import os
from core.database import Base
from core.data_visibility import DataVisibility

# Embedding dimension configuration - OpenAI text-embedding-3-small (1536 dimensions)
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1536"))

# Enums
class UserRole(str, enum.Enum):
    SUPER_ADMIN = "super_admin"
    OWNER = "owner"
    ADMIN = "admin"
    WORKSPACE_ADMIN = "workspace_admin"
    TEAM_LEAD = "team_lead"
    MEMBER = "member"
    VIEWER = "viewer"
    GUEST = "guest"

class UserStatus(str, enum.Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    PENDING = "pending"
    DELETED = "deleted"

class WorkspaceStatus(str, enum.Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    TRIAL = "trial"
    EXPIRED = "expired"

class ExecutionStatus(str, enum.Enum):
    """Universal execution status for agents, workflows, and jobs"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PAUSED = "paused"
    TIMEOUT = "timeout"

class AuditEventType(str, enum.Enum):
    """Types of audit events"""
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    EXECUTE = "execute"
    LOGIN = "login"
    LOGOUT = "logout"
    ACCESS = "access"
    GOVERNANCE = "governance"

class SecurityLevel(str, enum.Enum):
    """Security/Severity levels for audit logs"""
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

class DebugEventType(str, enum.Enum):
    """Types of debug events"""
    LOG = "log"
    STATE_SNAPSHOT = "state_snapshot"
    METRIC = "metric"
    ERROR = "error"
    SYSTEM = "system"

class DebugInsightType(str, enum.Enum):
    """Types of debug insights"""
    ERROR = "error"
    PERFORMANCE = "performance"
    ANOMALY = "anomaly"
    CONSISTENCY = "consistency"
    FLOW = "flow"

class DebugInsightSeverity(str, enum.Enum):
    """Severity levels for debug insights"""
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"

class PostType(str, enum.Enum):
    """Types of social posts - SOCIAL-01"""
    STATUS = "status"
    INSIGHT = "insight"
    QUESTION = "question"
    ALERT = "alert"
    TASK = "task"

class AuthorType(str, enum.Enum):
    """Author types for social posts"""
    AGENT = "agent"
    HUMAN = "human"

class PackageMaturityLevel(str, enum.Enum):
    """Agent maturity levels for package access control"""
    STUDENT = "student"
    INTERN = "intern"
    SUPERVISED = "supervised"
    AUTONOMOUS = "autonomous"

class PackageType(str, enum.Enum):
    """Package manager types for multi-language support"""
    PYTHON = "python"
    NPM = "npm"
    YARN = "yarn"
    PNPM = "pnpm"

class InstallationStatus(str, enum.Enum):
    """Package installation status"""
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"

# Association Tables
team_members = Table(
    'team_members',
    Base.metadata,
    Column('user_id', String, ForeignKey('users.id'), primary_key=True),
    Column('team_id', String, ForeignKey('teams.id'), primary_key=True),
    Column('role', String, default="member"),
    Column('joined_at', DateTime(timezone=True), server_default=func.now()),
    extend_existing=True  # Allow redefinition during test collection
)

user_workspaces = Table(
    'user_workspaces',
    Base.metadata,
    Column('user_id', String, ForeignKey('users.id'), primary_key=True),
    Column('workspace_id', String, ForeignKey('workspaces.id'), primary_key=True),
    Column('role', String, default="member"),
    Column('joined_at', DateTime(timezone=True), server_default=func.now()),
    extend_existing=True  # Allow redefinition during test collection
)

# Phase P8 — workspace-scoped skill assignment (Cloudflare G8). Many-to-many
# between Workspace and Skill: skills explicitly assigned to a workspace pre-load
# into that workspace's agents (see api/workspace_context_routes.py and
# core/skill_retrieval_service.py). Idempotent rows via the composite PK.
workspace_skills = Table(
    'workspace_skills',
    Base.metadata,
    Column('workspace_id', String, ForeignKey('workspaces.id', ondelete='CASCADE'), primary_key=True),
    Column('skill_id', String, ForeignKey('skills.id', ondelete='CASCADE'), primary_key=True),
    extend_existing=True  # Allow redefinition during test collection
)

class Workspace(Base):
    __tablename__ = "workspaces"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String, default=WorkspaceStatus.ACTIVE.value)
    plan_tier = Column(String, default="standard")
    
    # Multi-tenant isolation
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Autonomous Agent Guardrails
    is_startup = Column(Boolean, default=False)
    learning_phase_completed = Column(Boolean, default=False)
    metadata_json = Column(JSONColumn, default={}) # Governance & Config
    # Phase P8 (Cloudflare G8) convention: per-workspace curated knowledge lives
    # in ``metadata_json["curated_context"]`` as a list[str] of curated context
    # blobs that pre-load into this workspace's agents. No dedicated column is
    # added; manage via api/workspace_context_routes.py.
    internal_domains = Column(Text, nullable=True)  # JSON string: ["atom.ai", "example.com"]

    # Atom Satellite CLI auth (api/satellite_routes.py): one key per workspace,
    # verified at WebSocket handshake against this column. Added 2026-08-13
    # (wave 90) — the endpoints referenced it before the column existed.
    satellite_api_key = Column(String(128), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    users = relationship("User", secondary=user_workspaces, back_populates="workspaces")
    teams = relationship("Team", back_populates="workspace")
    products_services = relationship("BusinessProductService", back_populates="workspace")

class PlanType(str, enum.Enum):
    FREE = "free"
    SOLO = "solo"
    TEAM = "team"
    ENTERPRISE = "enterprise"

class Tenant(Base):
    """Tenant model for SaaS multi-tenancy"""
    __tablename__ = "tenants"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    subdomain = Column(String, unique=True, nullable=False, index=True)
    # Custom domain for tenant (column named 'domain' in database for sync compatibility)
    custom_domain = Column("domain", String, nullable=True)
    plan_type = Column(String, default=PlanType.FREE.value)

    # Edition: 'personal' or 'enterprise'
    # Personal: Local agent, limited IM (Telegram only), single user
    # Enterprise: Full platform, all IM, multi-user, all features
    edition = Column(String, nullable=False, default="personal", index=True)

    # Feature flags
    segregated_namespaces = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)

    # Tenant profile fields written by tools/platform_management_tool.py
    # update_tenant_profile (wave 99: these were missing, so billing_email /
    # budget_limit_usd / metadata_json assignments were silently dropped on
    # commit while the tool reported success).
    billing_email = Column(String, nullable=True)
    budget_limit_usd = Column(Float, nullable=True)
    metadata_json = Column(JSONColumn, nullable=True, default=dict)

    # Spend rollup fields written by core/spend_aggregation_service.py
    # update_tenant_spend (wave 104: these were missing, so the aggregate
    # spend assignments were silently dropped on commit while the service
    # reported success — budget enforcement re-reads through this path).
    current_spend_usd = Column(Float, nullable=False, default=0.0)
    total_spend_usd = Column(Float, nullable=False, default=0.0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Additional fields
    computer_use_count = Column(Integer, default=0)
    last_desktop_sync = Column(DateTime(timezone=True), nullable=True)
    api_key = Column(String, unique=True, nullable=True)
    status = Column(String, default="active")
    user_id = Column(String, ForeignKey("users.id", use_alter=True), nullable=True)
    api_calls_count = Column(Integer, default=0)
    ai_mode = Column(String, default="byok")  # byok, managed, hybrid

    # Edition helper properties
    @property
    def is_personal(self) -> bool:
        """Check if tenant is on Personal Edition"""
        return self.edition == "personal"

    @property
    def is_enterprise(self) -> bool:
        """Check if tenant is on Enterprise Edition"""
        return self.edition == "enterprise"

    @property
    def edition_display_name(self) -> str:
        """Get human-readable edition name"""
        return {
            "personal": "Personal Edition",
            "enterprise": "Enterprise Edition"
        }.get(self.edition, "Personal Edition")

    def can_upgrade_to_enterprise(self) -> bool:
        """Check if tenant can be upgraded to Enterprise"""
        return self.is_personal

    # Relationships
    # Note: Tenant settings are stored in the tenant_settings table, not as a column
    push_tokens = relationship("PushToken", back_populates="tenant", cascade="all, delete-orphan")
    settings_list = relationship("TenantSetting", back_populates="tenant", cascade="all, delete-orphan")

class TenantSetting(Base):
    """Model for tenant-specific settings and API keys"""
    __tablename__ = "tenant_settings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    setting_key = Column(String(255), nullable=False)
    setting_value = Column(Text, nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", back_populates="settings_list")

    __table_args__ = (
        UniqueConstraint('tenant_id', 'setting_key', name='_tenant_setting_uc'),
    )

class Team(Base):
    __tablename__ = "teams"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    workspace = relationship("Workspace", back_populates="teams")
    members = relationship("User", secondary=team_members, back_populates="teams")
    messages = relationship("TeamMessage", back_populates="team")


class IntegrationCanvasNode(Base):
    """Represents an integration placed on a canvas for visual management."""
    __tablename__ = "integration_canvas_nodes"
    
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    integration_id = Column(String, nullable=False, index=True)  # e.g., "salesforce", "slack"
    integration_instance_id = Column(String, nullable=True)  # For multi-account support
    
    # Visual Properties
    position = Column(JSONColumn, default={"x": 0, "y": 0})
    size = Column(JSONColumn, default={"width": 300, "height": 200})
    z_index = Column(Integer, default=0)
    
    # Configuration
    config = Column(JSONColumn, default={})  # Integration-specific settings
    display_name = Column(String, nullable=True)
    icon_override = Column(String, nullable=True)
    
    # Status
    status = Column(String, default="active")  # active, error, disconnected
    last_activity_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(Text, nullable=True)
    
    # Agent Assignment
    assigned_agent_ids = Column(JSONColumn, default=[])
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class IntegrationConnection(Base):
    """Represents a workflow connection between integrations on a canvas."""
    __tablename__ = "integration_connections"
    
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    source_node_id = Column(String, ForeignKey("integration_canvas_nodes.id", ondelete="CASCADE"), nullable=False)
    target_node_id = Column(String, ForeignKey("integration_canvas_nodes.id", ondelete="CASCADE"), nullable=False)
    
    # Connection Type
    connection_type = Column(String, default="trigger")  # trigger, sync, transform
    
    # Data Mapping
    data_mapping = Column(JSONColumn, default={})  # Field mapping rules
    transform_script = Column(Text, nullable=True)  # Optional JS/Python transform
    
    # Filtering
    filter_conditions = Column(JSONColumn, default={})
    
    # Status
    status = Column(String, default="active")
    last_execution_at = Column(DateTime(timezone=True), nullable=True)
    success_count = Column(Integer, default=0)
    error_count = Column(Integer, default=0)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=True)  # Fixed: was password_hash, database has hashed_password
    first_name = Column(String, nullable=False)  # Fixed: database requires NOT NULL
    last_name = Column(String, nullable=False)  # Fixed: database requires NOT NULL
    role = Column(String, nullable=False)  # Fixed: database requires NOT NULL
    status = Column(String, nullable=False)  # Fixed: database requires NOT NULL
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True)  # From database schema
    # Active/inactive marker used by tools/platform_management_tool.py
    # manage_tenant_member (wave 99: was missing — deactivate/reactivate
    # silently never persisted).
    is_active = Column(Boolean, default=True, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_login = Column(DateTime(timezone=True), nullable=True)
    notification_preferences = Column(JSON, nullable=True)  # From database schema

    # Relationships
    workspaces = relationship("Workspace", secondary=user_workspaces, back_populates="users")
    teams = relationship("Team", secondary=team_members, back_populates="members")
    messages = relationship("TeamMessage", back_populates="sender")
    push_tokens = relationship("PushToken", back_populates="user", cascade="all, delete-orphan")
    im_accounts = relationship("UserAccount", back_populates="user", cascade="all, delete-orphan")

    # NOTE: The following columns are in the model but not in the current database schema.
    # They are commented out to prevent OperationalError until migrations are run.
    # Uncomment these after running database migrations to add the missing columns.

    # custom_role_id = Column(String, ForeignKey("custom_roles.id"), nullable=True)
    # specialty = Column(String, nullable=True)  # Domain Specialty
    # skills = Column(Text, nullable=True)  # JSON string of skills
    # Onboarding progress (OnboardingWizard). On pre-existing databases these
    # columns may be missing — api/onboarding_routes.py ensures them with an
    # idempotent ALTER TABLE at import time.
    onboarding_completed = Column(Boolean, default=False)
    onboarding_step = Column(String, default="welcome")
    # metadata_json = Column(JSONColumn, nullable=True)
    # preferences = Column(JSONColumn, default={})
    # capacity_hours = Column(Float, default=40.0)  # Weekly capacity
    # hourly_cost_rate = Column(Float, default=0.0)  # Internal labor cost
    # verification_token = Column(String, nullable=True)
    # email_verified = Column(Boolean, default=False)
    two_factor_enabled = Column(Boolean, default=False)
    two_factor_secret = Column(String, nullable=True)
    two_factor_backup_codes = Column(JSONColumn, nullable=True)
    #: Last accepted TOTP time-step. RFC6238 one-time use: a code/time-step
    #: already accepted for this factor can never be accepted again.
    two_factor_last_totp_step = Column(Integer, nullable=True)
    #: Monotonic factor revision. Setup/enable/disable increment it; replay
    #: and backup-code consumption bind to this exact revision.
    two_factor_revision = Column(
        Integer, nullable=False, default=0, server_default="0")

    @property
    def name(self) -> str:
        """Full name combining first and last name"""
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        return self.first_name or self.last_name or ""

class AdminRole(Base):
    """
    Admin Role with permissions for admin user management
    Defines what actions admin users can perform
    """
    __tablename__ = "admin_roles"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(100), unique=True, nullable=False, index=True)
    permissions = Column(JSON, default={}, nullable=False)  # {"users": True, "workflows": False}
    description = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    admin_users = relationship("AdminUser", back_populates="role")

    def __repr__(self):
        return f"<AdminRole(id={self.id}, name={self.name})>"


class AdminUser(Base):
    """
    Admin User for administrative access control
    Separate from regular User model for security isolation
    """
    __tablename__ = "admin_users"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    email = Column(String, unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    password_hash = Column(String, nullable=False)
    role_id = Column(String, ForeignKey("admin_roles.id"), nullable=False, index=True)
    status = Column(String(50), default="active", nullable=False)  # active, inactive
    last_login = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    role = relationship("AdminRole", back_populates="admin_users")

    def __repr__(self):
        return f"<AdminUser(id={self.id}, email={self.email}, role_id={self.role_id})>"

class UserAccount(Base):
    """
    Links user accounts to IM platform accounts (Telegram, WhatsApp, Signal)
    Maintains tenant isolation for all IM-linked operations
    """
    __tablename__ = "user_accounts"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    platform = Column(String, nullable=False)  # telegram, whatsapp, signal
    platform_user_id = Column(String)  # Platform's internal user ID
    chat_id = Column(String, index=True)  # For direct messaging
    username = Column(String)  # Platform username/handle
    linked_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    last_used_at = Column(DateTime(timezone=True))
    is_active = Column(Boolean, default=True, nullable=False)

    # Relationships
    user = relationship("User", back_populates="im_accounts")
    tenant = relationship("Tenant")

    __table_args__ = (
        UniqueConstraint('platform', 'platform_user_id', name='uq_user_accounts_platform_user'),
    )

    def __repr__(self):
        return f"<UserAccount(user_id={self.user_id}, platform={self.platform}, chat_id={self.chat_id})>"

class IMAuditLog(Base):
    """
    Audit log for all IM-linked actions
    Tracks commands sent via IM for compliance and debugging
    """
    __tablename__ = "im_audit_log"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    # tenant/user are unknown at webhook time (pre-identity-resolution), so
    # both are nullable here — see core/im_governance_service.py::log_to_audit_trail
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id"))
    platform = Column(String, nullable=False)  # telegram, whatsapp, signal
    chat_id = Column(String, nullable=True)
    action = Column(String, nullable=False)  # command_sent, response_received, link_request
    agent_id = Column(String, ForeignKey("agent_registry.id"))
    command = Column(Text)
    response = Column(Text)
    status = Column(String, nullable=False)  # success, error, blocked, rate_limited
    error_message = Column(Text)
    timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    # Wave-78: fields written by IMGovernanceService.log_to_audit_trail (the
    # PII-hashed webhook audit pipeline). All nullable — older rows predate them.
    sender_id = Column(String, nullable=True, index=True)
    payload_hash = Column(String, nullable=True)
    metadata_json = Column(JSONColumn, nullable=True)
    success = Column(Boolean, nullable=True, default=None)
    rate_limited = Column(Boolean, nullable=True, default=None)
    signature_valid = Column(Boolean, nullable=True, default=None)
    governance_check_passed = Column(Boolean, nullable=True, default=None)
    agent_maturity_level = Column(String, nullable=True)

    # Relationships
    tenant = relationship("Tenant")
    user = relationship("User")
    agent = relationship("AgentRegistry")

    def __repr__(self):
        return f"<IMAuditLog(platform={self.platform}, action={self.action}, status={self.status})>"

class LinkToken(Base):
    """
    Tokens for secure account linking between IM platforms and Atom
    Generated in dashboard, redeemed in IM app
    """
    __tablename__ = "link_tokens"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    token = Column(String, unique=True, nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False)
    platform = Column(String, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    used_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    # Relationships
    user = relationship("User")
    tenant = relationship("Tenant")

    @property
    def is_valid(self) -> bool:
        """Check if token is still valid (not expired and not used)"""
        return self.expires_at > datetime.now(timezone.utc) and self.used_at is None

    def __repr__(self):
        return f"<LinkToken(token={self.token[:8]}..., platform={self.platform})>"

class ShellAuditLog(Base):
    """
    Audit log for all shell command executions.
    Tracks agent shell commands for security monitoring and compliance.
    """
    __tablename__ = "shell_audit_log"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"))
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_maturity_level = Column(String, nullable=False, index=True)
    command = Column(String, nullable=False)
    args = Column(JSONColumn, nullable=False)  # Stored as JSON array of strings
    working_directory = Column(String)
    exit_code = Column(Integer)
    stdout = Column(Text)
    stderr = Column(Text)
    duration_ms = Column(BigInteger, nullable=False)
    timeout_seconds = Column(Integer)
    success = Column(Boolean, nullable=False, default=False, index=True)
    error_message = Column(Text)
    required_approval = Column(Boolean, nullable=False, default=False)
    approval_granted = Column(Boolean, nullable=True)
    approved_by = Column(String)  # user_id or 'auto' for mature agents
    timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    source = Column(String, nullable=False, default="tauri")  # tauri, im, api

    # Relationships
    tenant = relationship("Tenant")
    user = relationship("User")
    agent = relationship("AgentRegistry")

    @property
    def full_command(self) -> str:
        """Return full command string with args"""
        import json
        args_list = json.loads(self.args) if isinstance(self.args, str) else self.args
        if args_list:
            return f"{self.command} {' '.join(args_list)}"
        return self.command

    @property
    def was_approved(self) -> bool:
        """Check if execution required and received approval"""
        return not self.required_approval or (self.required_approval and self.approval_granted)

    def __repr__(self):
        return f"<ShellAuditLog(command={self.command}, success={self.success}, maturity={self.agent_maturity_level})>"

class TeamMessage(Base):
    __tablename__ = "team_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    team_id = Column(String, ForeignKey("teams.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    content = Column(Text, nullable=False)
    
    # Context (e.g., 'task', 'workflow')
    context_type = Column(String, nullable=True) 
    context_id = Column(String, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    team = relationship("Team", back_populates="messages")
    sender = relationship("User", back_populates="messages")

# Additional enums
class WorkflowExecutionStatus(str, enum.Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"

class AuditEventType(str, enum.Enum):
    LOGIN = "login"
    LOGOUT = "logout"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    ACCESS = "access"
    EXECUTE = "execute"
    ERROR = "error"

class SecurityLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

class ThreatLevel(str, enum.Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

# Additional models
class WorkflowExecution(Base):
    __tablename__ = "workflow_executions"

    execution_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workflow_id = Column(String, nullable=False, index=True)
    status = Column(String, default=WorkflowExecutionStatus.PENDING.value, index=True)
    input_data = Column(Text, nullable=True)
    steps = Column(Text, nullable=True)
    outputs = Column(Text, nullable=True)
    context = Column(Text, nullable=True)
    version = Column(Integer, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    error = Column(Text, nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    # Add user_id foreign key for user binding
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    
    # Visibility scoping
    visibility = Column(String, default=DataVisibility.WORKSPACE.value, nullable=False, index=True)
    owner_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    team_id = Column(String, ForeignKey("teams.id"), nullable=True, index=True)

    # Relationships
    user = relationship("User", foreign_keys=[user_id], backref="workflow_executions")
    owner = relationship("User", foreign_keys=[owner_id])
    team = relationship("Team")


class WorkflowModelQualificationEvidence(Base):
    """Immutable campaign evidence for a qualified workflow model."""
    __tablename__ = "workflow_model_qualification_evidence"
    __table_args__ = (
        Index(
            "ix_workflow_model_qualification_evidence_lookup",
            "tenant_id",
            "workspace_id",
            "workflow_id",
            "classifier_step_id",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    workspace_id = Column(
        String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    workflow_id = Column(String, nullable=False)
    definition_digest = Column(String, nullable=False)
    classifier_step_id = Column(String, nullable=False)
    task_scope_digest = Column(String, nullable=False)
    benchmark_dataset_digest = Column(String, nullable=False)
    rubric_version = Column(String, nullable=False)
    contract_version = Column(String, nullable=False)
    served_provider = Column(String, nullable=False)
    served_route = Column(String, nullable=False)
    served_model = Column(String, nullable=False)
    served_model_build = Column(String, nullable=False)
    observed_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accuracy = Column(Float, nullable=False)
    passed = Column(Boolean, nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ChatProcess(Base):
    __tablename__ = "chat_processes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String, nullable=False)
    current_step = Column(Integer, default=0)
    total_steps = Column(Integer, nullable=False)
    steps = Column(Text, nullable=True)  # JSON array of step definitions
    context = Column(Text, nullable=True)  # JSON context data
    inputs = Column(Text, nullable=True)  # JSON collected inputs
    outputs = Column(Text, nullable=True)  # JSON aggregated outputs
    status = Column(String, default="active")  # active, paused, completed, cancelled
    missing_parameters = Column(Text, nullable=True)  # JSON array of missing param names
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Visibility scoping
    visibility = Column(String, default=DataVisibility.PRIVATE.value, nullable=False, index=True)
    owner_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    team_id = Column(String, ForeignKey("teams.id"), nullable=True, index=True)

    # Relationships
    user = relationship("User", foreign_keys=[user_id], backref="chat_processes")
    owner = relationship("User", foreign_keys=[owner_id])
    team = relationship("Team")

class AuditLog(Base):
    __tablename__ = "saas_audit_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type = Column(String, nullable=False)
    security_level = Column(String, nullable=False)
    threat_level = Column(String, nullable=False)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    user_email = Column(String, nullable=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True)
    ip_address = Column(String, nullable=True)
    user_agent = Column(String, nullable=True)
    resource = Column(String, nullable=True)
    action = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    metadata_json = Column(Text, nullable=True)
    success = Column(Boolean, nullable=False)
    error_message = Column(Text, nullable=True)

    # Relationships
    user = relationship("User", backref="audit_logs")
    workspace = relationship("Workspace", backref="audit_logs")

class AuthTwoFactorBackupCode(Base):
    """Durable single-use state for one recovery code.

    The plaintext code remains on ``User.two_factor_backup_codes`` for the
    existing UI contract, but this row is the consumption arbiter. A
    conditional UPDATE on ``consumed_at`` makes concurrent/replayed use
    match zero rows.
    """
    __tablename__ = "auth_2fa_backup_codes"
    __table_args__ = (
        UniqueConstraint("user_id", "code_fingerprint",
                         name="uq_auth_2fa_backup_code"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(
        String, ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True)
    #: Keyed HMAC of the code, never the code itself.
    code_fingerprint = Column(String, nullable=False, index=True)
    factor_revision = Column(Integer, nullable=False, index=True)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    operation_id = Column(String, nullable=True, index=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now())


class AuthTwoFactorOperation(Base):
    """Durable receipt for one logical 2FA mutation.

    ``id`` is the caller-visible operation id. The row is inserted in the
    same transaction as the factor/HITL conditional write, so a retry can
    recover only the exact same operation. It stores no secrets or raw OTP
    codes; sensitive material is represented by a keyed fingerprint.
    """
    __tablename__ = "auth_2fa_operations"

    id = Column(String, primary_key=True)
    user_id = Column(
        String, ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True)
    action = Column(String, nullable=False, index=True)
    target_id = Column(String, nullable=True, index=True)
    factor_revision = Column(Integer, nullable=False)
    #: Keyed HMAC over the exact operation material (never a raw code).
    material_fingerprint = Column(String, nullable=False)
    status = Column(String, nullable=False, index=True)
    audit_id = Column(String, nullable=True)
    #: Safe response receipt; never contains secrets/recovery codes.
    response_json = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now())


class UserSession(Base):
    __tablename__ = "user_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    # WA-075: inventory key, never the raw bearer. New rows hold
    # "sha256:<hex>"; rows written before WA-075 may still hold the raw JWT and
    # are upgraded lazily by core.session_registry.
    session_token = Column(String, nullable=False, unique=True)
    # WA-075: JWT id, used for is_current matching and per-session revocation
    # through the existing RevokedToken ledger.
    token_jti = Column(String, nullable=True, unique=True, index=True)
    user_agent = Column(String, nullable=True)
    ip_address = Column(String, nullable=True)
    device_type = Column(String, nullable=True)
    browser = Column(String, nullable=True)
    os = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_active_at = Column(DateTime(timezone=True), onupdate=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)

    # Relationships
    user = relationship("User", backref="sessions")

class AgentJobStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"

class HITLActionStatus(str, enum.Enum):
    """Status for Human-in-the-loop actions requiring user approval"""
    PENDING = "pending"
    PENDING_2FA = "pending_2fa"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"

class AgentJob(Base):
    __tablename__ = "agent_jobs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    agent_id = Column(String, nullable=False, index=True)
    status = Column(String, default=AgentJobStatus.PENDING.value, index=True)
    start_time = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    end_time = Column(DateTime(timezone=True), nullable=True)
    logs = Column(Text, nullable=True) # JSON Logs
    result_summary = Column(Text, nullable=True) # JSON Result

    __table_args__ = (
        Index('idx_agent_job_lookup', 'agent_id', 'start_time'),
    )

class AgentOperationTracker(Base):
    """Tracker for agent operations broadcasted to canvas."""
    __tablename__ = "agent_operation_tracker"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    operation_type = Column(String(100), nullable=False)
    operation_id = Column(String(255), nullable=False, index=True, unique=True)
    
    current_step = Column(String(255), nullable=False)
    total_steps = Column(Integer, nullable=True)
    current_step_index = Column(Integer, default=0)
    
    status = Column(String(50), default="running", index=True) # running, completed, failed
    progress = Column(Integer, default=0) # 0-100
    
    what_explanation = Column(Text, nullable=True)
    why_explanation = Column(Text, nullable=True)
    next_steps = Column(Text, nullable=True)
    
    operation_metadata = Column(JSONColumn, default={})
    logs = Column(JSONColumn, default=list) # List of log dictionaries
    
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant")
    agent = relationship("AgentRegistry")
    user = relationship("User")
    workspace = relationship("Workspace")

class AgentRequestLog(Base):
    """Log of requests sent from agents to users for permission/decisions."""
    __tablename__ = "agent_request_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    
    request_id = Column(String(255), nullable=False, index=True, unique=True)
    request_type = Column(String(50), nullable=False) # permission, decision, etc
    
    request_data = Column(JSONColumn, nullable=False) # Full request context
    user_response = Column(JSONColumn, nullable=True) # User's response
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    responded_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    response_time_seconds = Column(Integer, nullable=True)
    revoked = Column(Boolean, default=False)

    # Relationships
    tenant = relationship("Tenant")
    agent = relationship("AgentRegistry")
    user = relationship("User")

class OperationErrorResolution(Base):
    """
    Track error resolution outcomes for learning and guidance.

    Records which resolutions work for which errors to improve
    automated error guidance suggestions over time.
    """
    __tablename__ = "operation_error_resolutions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Error identification
    error_type = Column(String(100), nullable=False, index=True)
    error_code = Column(String(50), nullable=True, index=True)

    # Resolution details
    resolution_attempted = Column(Text, nullable=False)
    success = Column(Boolean, nullable=False, default=False, index=True)

    # Feedback
    user_feedback = Column(Text, nullable=True)
    agent_suggested = Column(Boolean, default=True, index=True)

    # Timestamps
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Metadata
    operation_id = Column(String, ForeignKey("agent_operation_tracker.operation_id", ondelete="SET NULL"), nullable=True, index=True)
    resolution_metadata = Column(JSONColumn, default={})

    # Relationships
    tenant = relationship("Tenant")
    operation = relationship("AgentOperationTracker")

    def __repr__(self):
        return f"<OperationErrorResolution(id={self.id}, error_type={self.error_type}, success={self.success})>"

class ViewOrchestrationState(Base):
    """
    Track multi-view orchestration state for agent guidance.

    Manages which views (browser, terminal, canvas) are active and their layout.
    """
    __tablename__ = "view_orchestration_state"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True, index=True)

    # Session tracking
    session_id = Column(String(255), nullable=False, unique=True, index=True)

    # View management
    active_views = Column(JSONColumn, nullable=False, default=list)  # List of active view configs
    layout = Column(String(50), nullable=False, default="canvas")  # canvas, split_horizontal, split_vertical, tabs, grid

    # Control
    controlling_agent = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_activity_at = Column(DateTime(timezone=True), server_default=func.now())

    # Metadata
    orchestration_metadata = Column(JSONColumn, default={})

    # Relationships
    tenant = relationship("Tenant")
    user = relationship("User")
    agent = relationship("AgentRegistry", foreign_keys=[agent_id])
    controller = relationship("AgentRegistry", foreign_keys=[controlling_agent])

    def __repr__(self):
        return f"<ViewOrchestrationState(id={self.id}, session_id={self.session_id}, layout={self.layout})>"

class AsyncContinuationClaim(Base):
    """ATOMIC one-in-flight claim for async turn continuations (2026-09-22).

    The durable AgentExecution record alone cannot enforce exclusivity —
    two workers can both query "is one running?" and then both insert
    (check-then-act race). This table closes the race with the database
    itself: ``session_id`` is the PRIMARY KEY, so the claim INSERT is
    atomic — the second inserter gets an IntegrityError and refuses.
    Row deleted when the continuation reaps (any terminal outcome); a
    stale row (process died mid-run) is cleared by the startup
    reconciliation pass alongside the execution sweep.
    """
    __tablename__ = "async_continuation_claims"

    session_id = Column(String, primary_key=True)
    continuation_id = Column(String, nullable=False, index=True)
    user_id = Column(String, nullable=True)
    canvas_id = Column(String, nullable=True, index=True)
    claimed_at = Column(DateTime(timezone=True), server_default=func.now())

class AgentExecution(Base):
    """
    Detailed execution record for an Agent run (Phase 30).
    Replaces simpler AgentJob for detailed tracing.
    """
    __tablename__ = "agent_executions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    chain_id = Column(String, ForeignKey("delegation_chains.id"), nullable=True, index=True) # Phase 10
    # Lateral messaging: the coordination thread this execution participates in
    # (AgentRadio-style peer-to-peer channel; auto-attached for fleet members).
    thread_id = Column(String, ForeignKey("agent_threads.id", ondelete="SET NULL"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)

    status = Column(String, default=ExecutionStatus.RUNNING.value, index=True)
    input_summary = Column(Text, nullable=True)
    triggered_by = Column(String, default="manual") # manual, schedule, websocket, event

    started_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Float, default=0.0)

    result_summary = Column(Text, nullable=True)
    output_summary = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    metadata_json = Column(JSONColumn, default={}) # Phase 110: Extensible tracking for complexity, etc.

    __table_args__ = (
        Index('idx_agent_execution_lookup', 'agent_id', 'started_at'),
    )

    # Episodic Memory Tracking (Phase: Episodic Memory & Graduation)
    human_intervention_count = Column(Integer, default=0)  # Number of human interventions during execution

    # Relationships
    agent = relationship("AgentRegistry")

class AgentReasoningStep(Base):
    """
    Persisted reasoning step for an agent execution (ReAct thought/action).
    """
    __tablename__ = "agent_reasoning_steps"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    execution_id = Column(String, ForeignKey("agent_executions.id", ondelete="CASCADE"), nullable=False, index=True)
    
    step_number = Column(Integer, nullable=False)
    step_type = Column(String, nullable=False) # thought, action, observation, final_answer
    
    thought = Column(Text, nullable=True)
    action = Column(JSONColumn, nullable=True) # {tool: str, params: dict}
    observation = Column(Text, nullable=True)
    
    confidence = Column(Float, default=1.0)
    duration_ms = Column(Float, default=0.0)

    # Model provenance (Round 82): which identity served this step.
    # requested_model = router-selected concrete model (pre-flight);
    # resolved_model  = provider-echoed ID (post-flight) — diverges from
    # requested only on silent checkpoint bumps / provider reroutes.
    requested_model = Column(String(120), nullable=True)
    resolved_model = Column(String(160), nullable=True)

    # Outcome verification (silent no-op defense).
    # Tri-state: 'verified' | 'unverified' | 'failed_verification'
    # - 'verified': tool returned a verifiable success signal + evidence
    # - 'unverified' (default): tool self-reported success without evidence
    # - 'failed_verification': a verify() hook explicitly rejected the result
    # Graduation gates on 'verified' so silent no-ops can't inflate capability stats.
    verified = Column(String(24), default="unverified", nullable=False, index=True)
    verification_evidence = Column(Text, nullable=True)
    
    # RLHF Feedback (Phase 6)
    feedback_score = Column(Integer, nullable=True) # 1 (like) or -1 (dislike)
    feedback_text = Column(Text, nullable=True)     # Optional user comment

    # Two-tier confidence provenance (P3c/W2) — WHICH tier produced the level,
    # so INTERNAL_HIGH is distinguishable from EXTERNAL_VERIFIED in audit.
    match_level = Column(String(24), nullable=True, index=True)
    match_confidence_provenance = Column(String(16), nullable=True, index=True)
    match_confidence_score = Column(Float, nullable=True)
    external_validated_at = Column(DateTime(timezone=True), nullable=True)
    
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    execution = relationship("AgentExecution", backref="reasoning_steps")


# Marker consumed by alembic/env.py. Alembic's compare_metadata does not
# evaluate ``Index.ddl_if``, so this explicit marker lets the online
# ``include_object`` hook skip the PostgreSQL-only index during SQLite
# autogeneration while leaving PostgreSQL (and reflected indexes) untouched.
TURN_FACT_ACTIVE_INDEX_MARKER = "turn_facts_active_hash_postgres_only"


def _turn_fact_active_hash_index() -> Index:
    index = Index(
        "uq_turn_facts_active_hash",
        "workspace_id", "content_hash",
        unique=True,
        postgresql_where=text("status = 'active'"),
    ).ddl_if(dialect="postgresql")
    index.info[TURN_FACT_ACTIVE_INDEX_MARKER] = True
    return index


class TurnFact(Base):
    """
    Durable facts extracted from agent turns (Hermes-style memory-provider layer).

    Vectors live in LanceDB (embedded, file-based) keyed by `vector_id`;
    this SQL row is the source of truth for prompt injection (Tier-1).
    The `(workspace_id, content_hash)` partial unique index enforces dedup —
    extraction may bump confidence or supersede, but never silently drop.

    See: docs/architecture/CONTEXT_MEMORY.md for the full design rationale.
    """
    __tablename__ = "turn_facts"
    __table_args__ = (
        # Partial uniqueness: at most ONE active row per (workspace, hash).
        # Superseded / invalidated rows keep their hash for audit history.
        # PostgreSQL-only (``ddl_if``) to match the public migration; SQLite
        # keeps application-layer enforcement (TurnFactExtractor._persist_one)
        # via a SELECT-then-UPDATE + IntegrityError fallback.
        _turn_fact_active_hash_index(),
        Index(
            "ix_turn_facts_workspace_status_created",
            "workspace_id", "status", "created_at",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Tenancy — workspace-scoped (single-tenant deployment, per CLAUDE.md concept #5)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    user_id = Column(String, nullable=True, index=True)

    # Provenance — what produced this fact
    execution_id = Column(
        String,
        ForeignKey("agent_executions.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    reasoning_step_id = Column(
        String,
        ForeignKey("agent_reasoning_steps.id", ondelete="SET NULL"),
        nullable=True,
    )
    episode_id = Column(String, nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)
    extraction_source = Column(String(32), nullable=False)  # turn | pre_compress | document

    # The fact itself
    fact_text = Column(Text, nullable=False)
    category = Column(String(32), nullable=False)  # one of FactCategory values
    domain = Column(String(64), nullable=True)      # finance, hr, ops, ...
    tags = Column(JSON, nullable=True)              # free-form list
    confidence = Column(Float, default=0.8, nullable=False)

    # Source attribution (2026-08-21): HOW we know this. "stated" = a source
    # explicitly said it; "inferred" = the agent concluded it. Recall may
    # prefer stated over inferred (survey §7.3: attribution outranks
    # confidence). HONESTLY SCOPED: schema/prompt addition only — no SOTA
    # claim without a conversational-memory eval.
    epistemic_type = Column(String(16), default="stated", nullable=False)

    # P4-aligned taint vocabulary so downstream consumers can align fact
    # handling with document sensitivity. Enforcement is a separate change.
    sensitivity = Column(String(16), default="internal", nullable=False)

    # Dedup key — sha256(workspace_id + "::" + normalize(fact_text))
    content_hash = Column(String(64), nullable=False, index=True)

    # Lifecycle
    status = Column(String(16), default="active", nullable=False)  # active|superseded|invalidated
    superseded_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    # Git-like versioning (P3d/W2): a fact's history is a chain of commits.
    # ``parent_id`` links a superseding row to the row it replaced; the other
    # fields describe who/what authored this version and why it changed.
    # Oracle confirmation of a fact is recorded as a commit authored by the
    # oracle itself (author_type='oracle').
    parent_id = Column(String, nullable=True, index=True)  # id of the superseded predecessor
    commit_message = Column(Text, nullable=True)           # why this version exists
    author_type = Column(String(16), default="extractor", nullable=True)  # extractor|tool|user|oracle
    branch_name = Column(String(64), default="main", nullable=True)
    diff_summary = Column(Text, nullable=True)             # human-readable change vs parent

    # Vector join key into LanceDB `turn_facts` table (None if LanceDB write failed)
    vector_id = Column(String, nullable=True)


class AgentFailureTracking(Base):
    """
    Track consecutive failures for agent stuck detection (Phase 73).

    Stores failure counts and stuck status per tenant-agent pair.
    Enables automatic detection of agents that are stuck in failure loops.
    """
    __tablename__ = "agent_failure_tracking"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)

    consecutive_failure_count = Column(Integer, default=0, nullable=False)
    is_stuck = Column(Boolean, default=False, index=True, nullable=False)

    last_failure_at = Column(DateTime(timezone=True), nullable=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index('idx_agent_failure_lookup', 'tenant_id', 'agent_id'),
        UniqueConstraint('tenant_id', 'agent_id', name='uq_tenant_agent_failure_tracking'),
    )

    # Relationships
    agent = relationship("AgentRegistry", backref="failure_tracking")

class ChatMessage(Base):
    """
    Persistence for chat messages (Phase 55).
    """
    __tablename__ = "chat_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String, nullable=False, index=True)
    tenant_id = Column(String, nullable=False, index=True)
    role = Column(String, nullable=False) # user, assistant, system
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Optional metadata
    agent_id = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=True)


class DeliveryEvent(Base):
    """Atomic delivery arbitration (owner directive 2026-10-07): one row
    per delivered job event. The UNIQUE constraint on event_id is the
    database-enforced single-writer gate — two concurrent processes
    racing to deliver the same event: exactly one insert succeeds."""
    __tablename__ = "delivery_events"
    event_id = Column(String, primary_key=True)
    conversation_id = Column(String, nullable=False, index=True)
    job_id = Column(String, nullable=False)
    result_revision = Column(String, nullable=False)
    delivered_at = Column(DateTime(timezone=True),
                          server_default=func.now())


class InvocationEvent(Base):
    """Turn-scoped invocation instrumentation (retrieval/render boundaries).

    One row per boundary crossing: scan entry/exit around a file-copy scan,
    render around deterministic answer rendering. Counts per execution_id
    are the acceptance evidence for retrieval/render invocations — never
    timestamps, log phrases, or persisted-artifact copies. Best-effort
    writes: recording must never break delivery.
    """
    __tablename__ = "invocation_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    kind = Column(String, nullable=False, index=True)
    execution_id = Column(String, nullable=True, index=True)
    request_id = Column(String, nullable=True, index=True)
    attempt_id = Column(String, nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)
    outcome = Column(String, nullable=True)
    evidence_revision = Column(String, nullable=True)
    duration_ms = Column(Float, nullable=True)
    detail = Column(Text, nullable=True)


class TaskOperationRecord(Base):
    """Durable uniqueness for task operation reservations.

    The task's own JSON holds the operation for reading, but a JSON
    column cannot arbitrate two processes racing to create the same
    effect: both read "no such key", both write, and the effect happens
    twice. This table is the arbiter. Uniqueness is enforced
    transactionally by the database on (workspace_id, run_id,
    idempotency_key), so concurrent reservations of the same key collapse
    to exactly one row no matter how many workers race.

    The key is bound to a CANONICAL PAYLOAD HASH, not to a
    caller-supplied string: the same key with a different payload is a
    conflict and is rejected rather than replayed, so a retry can never
    be silently pointed at a different effect than the one it names.
    """
    __tablename__ = "task_operation_records"

    __table_args__ = (
        UniqueConstraint("workspace_id", "run_id", "idempotency_key",
                         name="uq_task_operation_identity"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())
    workspace_id = Column(String, nullable=False, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    run_id = Column(String, nullable=False, index=True)
    idempotency_key = Column(String, nullable=False, index=True)
    payload_sha256 = Column(String, nullable=False)
    operation_id = Column(String, nullable=False, index=True)
    operation_type = Column(String, nullable=False)
    status = Column(String, nullable=False, index=True)
    #: Durable result/receipt for a confirmed effect.  It carries the exact
    #: provider resource identity plus the authorized store/material, so a
    #: later replay can re-read that SAME resource instead of guessing from a
    #: title or permanently downgrading a known success.  NULL means no
    #: identity receipt was persisted (honest uncertainty, never a resend).
    result_json = Column(JSONColumn, nullable=True)


class ChatRequestRecord(Base):
    """Keyed transport idempotency for chat turns (Stripe-style).

    The client mints one request_id per submitted turn. Same identity +
    same payload replays the stored finalized response without execution,
    retrieval, rendering, or duplicate history rows; same identity +
    different payload is a conflict; same identity while in progress
    returns in-progress without launching a second execution. Uniqueness
    is enforced transactionally by the database, so concurrent duplicate
    reserves arbitrate to exactly one executor. A crashed turn retains
    in-progress state rather than risk repeating a possibly completed
    side effect; the client then mints a fresh ID for a new attempt.
    """
    __tablename__ = "chat_request_records"

    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "session_id", "request_id",
                         name="uq_chat_request_identity"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())
    tenant_id = Column(String, nullable=False, index=True)
    user_id = Column(String, nullable=False, index=True)
    session_id = Column(String, nullable=False, index=True)
    request_id = Column(String, nullable=False, index=True)
    payload_sha256 = Column(String, nullable=False)
    request_payload = Column(Text, nullable=True)
    state = Column(String, nullable=False, index=True)
    execution_id = Column(String, nullable=True)
    assistant_message_id = Column(String, nullable=True)
    finalized_response = Column(Text, nullable=True)
    error = Column(Text, nullable=True)

class ExchangeExample(Base):
    """
    A rated (query, response) exchange pair — the atom of the positive/
    negative example learning loop (Phase 56).

    Captured at feedback time (thumbs up/down, regenerate-as-implicit-down)
    with FULL text — unlike agent_experience (200/500-char truncations) — so
    pairs can serve three consumers:
      - chat-time retrieval: similar approved answers as demonstrations,
        similar rejected patterns as cautions (memory_context_assembler leg)
      - teaching circuit: comment-bearing rejections become permanent
        human_correction lessons for STUDENT agents (StudentLearningService)
      - maturity/eval evidence: rated-exchange counts feed training-session
        evidence reporting; the corpus is the regression set for retrieval
        eval and is available to exam/evolution code.

    Labels are conservative by design (false negatives are the top documented
    failure mode of negative-sample learning): only explicit thumbs and the
    regenerate handler count — nothing inferred.
    """
    __tablename__ = "exchange_examples"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)
    user_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    conversation_id = Column(String, nullable=True, index=True)  # chat session id
    message_id = Column(String, nullable=True)  # frontend message id (may be a client-generated ts)
    assistant_message_id = Column(String, nullable=True)  # ChatMessage.id of the rated response, when resolved
    agent_id = Column(String, nullable=True, index=True)  # operating AI employee, when resolvable

    user_query = Column(Text, nullable=False)
    assistant_response = Column(Text, nullable=False)
    label = Column(String, nullable=False)  # 'positive' | 'negative'
    source = Column(String, nullable=False)  # 'explicit_thumbs' | 'regenerate_implicit'
    comment = Column(Text, nullable=True)

    model = Column(String, nullable=True)
    provider = Column(String, nullable=True)
    # The model's chain-of-thought for the rated reply (what the agent was
    # thinking) — captured at reply time (ChatMessage.metadata_json.reasoning)
    # and/or from the feedback request, so training judges the reasoning that
    # produced the response, not just the response.
    reasoning = Column(Text, nullable=True)
    # Maintenance state (core/exchange_memory_maintenance.py):
    # embedded — LanceDB vector written (backfill re-embeds False rows);
    # consolidated — already distilled into a recurring-pattern lesson.
    embedded = Column(Boolean, nullable=False, default=False)
    consolidated = Column(Boolean, nullable=False, default=False)
    feedback_classification = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index('idx_exchange_examples_recall', 'workspace_id', 'label', 'created_at'),
    )

class VerifyPanelRun(Base):
    """
    One verification-panel invocation (Phase 56 observability).

    Panel verdicts were previously computed and logged but never persisted,
    so there was no evidence base for gating the opt-in shadow→enforce
    promotion (and nothing for dashboards). One row per ``verify_reply()``
    call, written fire-and-forget — persistence failure must never affect
    the reply. See ``core/exchange_memory_maintenance.py`` for the latch.
    """
    __tablename__ = "verify_panel_runs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=True, index=True)
    agent_id = Column(String, nullable=True, index=True)
    ran = Column(Boolean, nullable=False, default=False)
    grounded = Column(Boolean, nullable=True)
    agreement = Column(Float, nullable=True)
    level = Column(String, nullable=True)
    samples = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index('idx_verify_panel_runs_created', 'created_at'),
    )

class AgentModelMetrics(Base):
    """
    Metrics for tracking Agent Performance (Phase 13).
    """
    __tablename__ = "agent_model_metrics"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    model_id = Column(String, nullable=False) # e.g. "model_agent-123"
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False, index=True)
    tenant_id = Column(String, nullable=False, index=True)
    
    confidence = Column(Float, default=0.5)
    accuracy = Column(Float, default=0.0)
    success_count = Column(Integer, default=0)
    failure_count = Column(Integer, default=0)
    total_experiences = Column(Integer, default=0)
    last_updated = Column(DateTime, default=func.now())

class TokenUsage(Base):
    """
    Track token and cost usage per agent (Phase 4).

    Also serves as the single durable LLM usage ledger for budget accounting.
    ``agent_id``/``tenant_id`` are nullable for legitimate non-agent calls;
    ``cost_usd`` is NULL for unpriced/unknown usage (an explicit liability),
    and 0.0 only for known-free calls. ``attempt_id`` is the server-owned
    idempotency key for one provider attempt.
    """
    __tablename__ = "token_usage"
    
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True)
    chain_id = Column(String, ForeignKey("delegation_chains.id"), nullable=True, index=True) # Phase 10

    # Exact provider/model and server-owned request/attempt identity.
    provider_id = Column(String(100), nullable=True, index=True)
    request_id = Column(String(255), nullable=True, index=True)
    attempt_id = Column(String(255), nullable=True, unique=True, index=True)

    prompt_tokens = Column(Integer, default=0)
    completion_tokens = Column(Integer, default=0)
    total_tokens = Column(Integer, default=0)
    billed = Column(Boolean, default=False)
    # None = unpriced/unknown liability; 0.0 = known free.
    cost_usd = Column(Float, nullable=True)
    # Explicit authority for the cost meaning; unknown is never treated as
    # known-free even when the numeric column is 0.
    pricing_status = Column(String(20), nullable=False, default="priced", index=True)
    # Atomic admission reservation over the SAME durable ledger. A row is
    # ``reservation_status="active"`` before provider dispatch and carries the
    # conservative bounded cost; settlement changes it to ``settled`` (known
    # actual) or ``uncertain`` (liability retained). No second budget store.
    reserved_cost_usd = Column(Float, nullable=True)
    reservation_status = Column(
        String(20), nullable=False, default="none", index=True)
    memory_mb = Column(Float, default=0.0)  # Track memory usage for governance metrics
    model_name = Column(String, nullable=True)
    timestamp = Column(DateTime, default=func.now())


class UserIdentity(Base):
    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint('provider', 'provider_user_id', name='uq_provider_user_id'),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    provider = Column(String, nullable=False) # e.g. "slack", "discord"
    provider_user_id = Column(String, nullable=False) # e.g. "U123456"
    provider_username = Column(String, nullable=True) # e.g. "rushiparikh"
    
    metadata_json = Column(JSONColumn, default={})
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="identities")

class BusinessProductService(Base):
    """Catalog of products or services provided by a business"""
    __tablename__ = "business_product_services"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False)
    external_id = Column(String, nullable=True, index=True) # ID from legacy system
    name = Column(String, nullable=False)
    type = Column(String, default="service") # product, service
    description = Column(Text, nullable=True)
    base_price = Column(Float, default=0.0)
    unit_cost = Column(Float, default=0.0) # COGS for tangible products
    currency = Column(String, default="USD")
    stock_quantity = Column(Integer, default=0) # For tangible products
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant")
    workspace = relationship("Workspace", back_populates="products_services")

class BusinessRule(Base):
    """Logical rules or calculation patterns extracted from business docs"""
    __tablename__ = "business_rules"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False)
    description = Column(String, nullable=False)
    rule_type = Column(String, nullable=False) # pricing, discount, tax, workflow
    formula = Column(Text, nullable=True) # e.g., "base_price * 1.2"
    value = Column(Float, nullable=True) # Fixed value if applicable
    applies_to = Column(String, nullable=True) # Entity or category this applies to
    is_active = Column(Boolean, default=True)
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

class HITLAction(Base):
    """Actions paused for manual review (Phase 70)"""
    __tablename__ = "hitl_actions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    agent_id = Column(String, nullable=True) # ID of the agent that initiated the action
    action_type = Column(String, nullable=False) # e.g., "send_message"
    platform = Column(String, nullable=False) # e.g., "whatsapp", "meta"
    params = Column(JSONColumn, nullable=False) # Serialized action parameters

    # NEW Phase 10: Delegation chain association
    chain_id = Column(String, ForeignKey("delegation_chains.id"), nullable=True, index=True)
    context_snapshot = Column(JSONColumn, nullable=True) # Snapshot of blackboard at time of HITL Request
    
    status = Column(String, default=HITLActionStatus.PENDING.value)
    reason = Column(String, nullable=True) # e.g., "Learning Phase: External Contact"
    
    # Priority & Routing
    priority = Column(String, default="MEDIUM") # LOW, MEDIUM, HIGH, URGENT
    notified_channel_id = Column(String, nullable=True) # Slack/Discord channel ID where notification was sent

    # Ownership
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    
    confidence_score = Column(Float, default=0.0)
    user_feedback = Column(Text, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(String, ForeignKey("users.id"), nullable=True)
    
    # New requirements Phase 110
    required_role = Column(String, nullable=True)
    required_confidence = Column(Float, default=0.7)
    meta_guidance = Column(Text, nullable=True) # Guidance from Meta Agent for Students

    # Relationships
    workspace = relationship("Workspace", backref="hitl_actions")
    reviewer = relationship("User", foreign_keys=[reviewed_by], backref="reviewed_hitl_actions")


class ActionAutonomyPolicy(Base):
    """Per-user autonomy policy for a TOPIC of agent actions.

    The owner decides which topics ALWAYS need a human in the loop
    ("human_always" — the agent may only propose) versus which the agent
    handles autonomously once its maturity tier allows it
    ("auto_if_mature" — governance decides per action).
    """
    __tablename__ = "action_autonomy_policies"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, nullable=False, index=True)
    topic = Column(String, nullable=False, index=True)
    mode = Column(String, nullable=False, default="auto_if_mature")  # human_always | auto_if_mature
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        {"sqlite_autoincrement": True},
    )


class ActionAutonomyRule(Base):
    """Opt-in "never autonomous" task-basket rule for one user.

    A rule names task shapes (difficulty/category/domain) that ALWAYS require
    a human decision, independent of agent maturity, graduation, trust or
    route. Dimensions are ANDed across the dimensions the rule specifies;
    alternatives inside one dimension are ORed. An empty/disabled rule list is
    the default, so existing topic policy behavior is unchanged until the
    owner explicitly opts in.

    Scope columns are nullable to preserve the Personal-first single-tenant
    model: NULL means default/personal scope. ``user_id`` is always the
    authoritative owner; runtime never reads another user's rows.
    """
    __tablename__ = "action_autonomy_rules"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, nullable=False, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    name = Column(String(120), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    # {"difficulty": [...], "category": [...], "domain": [...]}; omitted
    # dimensions are unspecified (wildcards), never "match everything".
    match_json = Column(JSONColumn, nullable=False, default=dict)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_action_autonomy_rules_owner_scope",
              "user_id", "tenant_id", "workspace_id"),
    )


class ActionProposal(Base):
    """Represents an agent action proposal awaiting user approval (Canvas Workflow)"""
    __tablename__ = "action_proposals"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String, nullable=False, index=True)
    tenant_id = Column(String, nullable=True, index=True)  # Multi-tenant isolation
    session_id = Column(String, nullable=True)

    action_type = Column(String, nullable=False)
    action_data = Column(JSONColumn, nullable=False)
    description = Column(String, nullable=True)
    reason = Column(String, nullable=True)
    reversible = Column(Boolean, default=True)

    status = Column(String, default="pending")
    modified_data = Column(JSONColumn, nullable=True)
    rejection_reason = Column(String, nullable=True)
    user_guidance = Column(String, nullable=True)
    meta_guidance = Column(String, nullable=True)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    responded_at = Column(DateTime, nullable=True)

class AgentStatus(str, enum.Enum):
    STUDENT = "student"       # Initial phase, high supervision
    INTERN = "intern"         # Learning, needs approval
    SUPERVISED = "supervised" # Operational but monitored
    AUTONOMOUS = "autonomous" # Fully trusted
    PAUSED = "paused"
    STOPPED = "stopped"
    DEPRECATED = "deprecated"
    DELETED = "deleted"

class AgentTriggerMode(str, enum.Enum):
    """How an agent can be triggered"""
    MANUAL = "manual"           # User-initiated via API/Chat
    DATA_EVENT = "data_event"   # Triggered by new data (webhook, ingestion, etc.)
    SCHEDULED = "scheduled"     # Triggered by cron/scheduler
    WORKFLOW = "workflow"       # Triggered as part of a workflow step

class FeedbackStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"

class TriggerSource(str, enum.Enum):
    """Sources of agent triggers"""
    MANUAL = "manual"                # User directly triggered
    DATA_SYNC = "data_sync"          # Offline sync operations
    WORKFLOW_ENGINE = "workflow_engine"  # Workflow automation
    AI_COORDINATOR = "ai_coordinator"    # AI-driven data ingestion

class ProposalStatus(str, enum.Enum):
    """Status of proposals (training or action).

    Canonical values come from the ``AgentProposal.status`` SQLEnum column
    (see ``AgentProposal.__table__.c.status.type.enums``). Do NOT add or
    rename members without updating both sides.
    """
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXECUTED = "executed"
    EXECUTION_FAILED = "execution_failed"

class ProposalType(str, enum.Enum):
    """Type of proposal.

    Canonical values come from the ``AgentProposal.proposal_type`` SQLEnum
    column (see ``AgentProposal.__table__.c.proposal_type.type.enums``).
    Do NOT add or rename members without updating both sides.
    """
    ACTION = "action"            # Action proposal from INTERN+ agents
    WORKFLOW = "workflow"        # Structured workflow proposal (Queen Agent)
    ANALYSIS = "analysis"        # Analysis/review proposal

class SupervisionStatus(str, enum.Enum):
    """Status of supervision sessions"""
    RUNNING = "running"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    FAILED = "failed"

class BudgetEnforcementMode(str, enum.Enum):
    """Budget enforcement mode when budget limit is exceeded"""
    ALERT_ONLY = "alert_only"  # Continue all operations, notifications only
    SOFT_STOP = "soft_stop"    # Prevent new episodes, allow active to complete
    HARD_STOP = "hard_stop"    # Halt all operations immediately
    APPROVAL = "approval"      # Require admin approval to continue

# Starting confidence for newly created agents. Single source of truth for
# every creation path (column default, meta-agent spawns, governance
# auto-provisioning, the /api/agents hire route). Must sit clearly below
# the INTERN band floor (0.5) — tier is a pure function of confidence, and
# a 0.5 start made STUDENT→INTERN happen on the first outcome drip.
NEW_AGENT_CONFIDENCE = 0.35

class AgentRegistry(Base):
    """Registry for AI Agents and their governance state"""
    __tablename__ = "agent_registry"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    display_name = Column(String, nullable=True) # Personalized name (e.g., Alex, Grace)
    handle = Column(String, nullable=True, index=True) # Unique handle for @mentions (e.g., alex)
    description = Column(Text, nullable=True)
    category = Column(String, nullable=False) # e.g., "Operations", "Finance"
    
    # Legacy/Compatibility fields (SaaS Parity)
    role = Column(String, nullable=False, default='agent')
    type = Column(String, nullable=False, default='personal')
    capabilities = Column(JSONColumn, nullable=False, default=list)
    module_class = Column(String, nullable=True)  # Maps to class_name for compatibility

    # Technical Config
    module_path = Column(String, nullable=False) # e.g., "operations.automations.inventory"
    class_name = Column(String, nullable=False)
    
    # Ownership
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    
    # Governance
    status = Column(String, default=AgentStatus.STUDENT.value)
    # New hires start clearly BELOW the INTERN band floor (0.5, see
    # AgentGovernanceService._update_confidence_score): the old 0.5 default
    # sat exactly on it, so the first +0.01 outcome drip promoted
    # STUDENT→INTERN immediately and the student phase was unreachable.
    confidence_score = Column(Float, default=NEW_AGENT_CONFIDENCE) # 0.0 to 1.0
    required_role_for_autonomy = Column(String, default=UserRole.TEAM_LEAD.value)
    self_healed_count = Column(Integer, default=0)  # Track self-healing recovery
    is_system_agent = Column(Boolean, default=False)  # System agents can use workspace tokens
    enabled = Column(Boolean, default=True)  # Whether agent is available for supervision tasks
    diversity_profile = Column(JSONColumn, default={})  # Strategy traits (e.g., risk_profile, focus)

    # Division hierarchy (P1c): division leads are REAL AgentRegistry rows;
    # specialty scopes the agent within its division.
    division_id = Column(String, ForeignKey("agent_divisions.id", ondelete="SET NULL"), nullable=True, index=True)
    parent_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True, index=True)
    specialty = Column(String, nullable=True)  # Domain specialty (e.g., "finance", "sales")

    @property
    def maturity_level(self):
        return self.status

    @maturity_level.setter
    def maturity_level(self, value):
        self.status = value

    version = Column(String, default="1.0.0")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Flexible Configuration
    configuration = Column(JSONColumn, default={}) # System prompts, tools, constraints
    schedule_config = Column(JSONColumn, default={}) # Cron expression, active status
    
    # Training Period Configuration (Phase: AI Training Periods)
    training_period_days = Column(Integer, nullable=True)  # Custom training duration
    training_started_at = Column(DateTime(timezone=True), nullable=True)  # When training began
    training_ends_at = Column(DateTime(timezone=True), nullable=True)  # When training completes
    training_config = Column(JSONColumn, default={})  # Milestones, AI estimates, custom settings

    # Graduation & Promotion Tracking (Phase: Episodic Memory & Graduation)
    last_promotion_at = Column(DateTime(timezone=True), nullable=True)  # Last promotion date
    promotion_count = Column(Integer, default=0)  # Number of promotions received
    # USER-TUNABLE PROMOTION FLOOR (2026-09-23): minimum episodes the agent
    # must complete before the next promotion is considered. When set,
    # overrides the per-level default in _get_min_episodes_for_level. Null =
    # use the level default. Settable via the agent settings API so users can
    # require more real-world evidence per agent, per domain.
    promotion_episode_floor = Column(Integer, nullable=True)
    last_exam_id = Column(String(255), ForeignKey("graduation_exams.id", ondelete="SET NULL", use_alter=True), nullable=True)  # Most recent exam
    exam_eligible_at = Column(DateTime(timezone=True), nullable=True)  # When agent can take next exam
    
    # Abuse Protection & Rate Limiting
    daily_requests_count = Column(Integer, default=0)
    last_request_date = Column(DateTime(timezone=True), nullable=True)

    # Validation
    @validates('name')
    def validate_name(self, key, name):
        """Validate that agent name is non-empty after stripping whitespace."""
        if not name or not name.strip():
            raise ValueError("Agent name cannot be empty or whitespace")
        return name.strip()

    @validates('id')
    def validate_id(self, key, agent_id):
        """Validate that agent ID doesn't contain whitespace and matches valid format."""
        if agent_id:
            # Check for whitespace characters
            if any(c.isspace() for c in agent_id):
                raise ValueError("Agent ID cannot contain whitespace")
            # Check length constraint
            if len(agent_id) > 255:
                raise ValueError("Agent ID cannot exceed 255 characters")
        return agent_id

    # Relationships
    tenant = relationship("Tenant")
    user = relationship("User")
    workspace = relationship("Workspace")

class BlockedTriggerContext(Base):
    """
    Record of automated triggers intercepted by maturity guard.
    """
    __tablename__ = "blocked_triggers"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Agent Information
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False, index=True)
    agent_name = Column(String, nullable=False)  # Denormalized for quick queries

    # Maturity State at Time of Block
    agent_maturity_at_block = Column(String, nullable=False, index=True)  # student, intern, supervised, autonomous
    confidence_score_at_block = Column(Float, nullable=False)

    # Trigger Source
    trigger_source = Column(String, nullable=False, index=True)  # MANUAL, DATA_SYNC, WORKFLOW_ENGINE, AI_COORDINATOR
    trigger_type = Column(String, nullable=False)  # agent_message, workflow_trigger, etc.
    trigger_context = Column(JSONColumn, nullable=False)  # Full trigger payload

    # Routing Decision
    routing_decision = Column(String, nullable=False)  # training, proposal, supervision, execution
    block_reason = Column(Text, nullable=False)  # Human-readable explanation

    # Resolution
    proposal_id = Column(String, ForeignKey("agent_proposals.id"), nullable=True, index=True)
    resolved = Column(Boolean, default=False, index=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolution_outcome = Column(Text, nullable=True)  # What happened after blocking

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    tenant = relationship("Tenant")
    agent = relationship("AgentRegistry", backref="blocked_triggers", foreign_keys=[agent_id])
    proposal = relationship("AgentProposal", foreign_keys=[proposal_id])

    # Indexes
    __table_args__ = (
        Index('ix_blocked_triggers_agent_tenant', 'agent_id', 'tenant_id'),
    )

class SupervisionSession(Base):
    """
    Real-time supervision sessions for SUPERVISED agents.
    """
    __tablename__ = "supervision_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Agent Information
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False, index=True)
    agent_name = Column(String, nullable=False)  # Denormalized

    # Trigger Context
    trigger_id = Column(String, ForeignKey("blocked_triggers.id"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False, index=True)
    trigger_context = Column(JSONColumn, nullable=False)  # Original trigger context

    # Session Status
    status = Column(String, default=SupervisionStatus.RUNNING.value, index=True)

    # Timing
    started_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Integer, nullable=True)

    # Supervision
    supervisor_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    intervention_count = Column(Integer, default=0)

    # Interventions (JSON array of intervention records)
    interventions = Column(JSONColumn, default=list)
    agent_actions = Column(JSONColumn, default=list)

    # Outcomes
    supervisor_rating = Column(Integer, nullable=True)
    supervisor_feedback = Column(Text, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant")
    agent = relationship("AgentRegistry", backref="supervision_sessions", foreign_keys=[agent_id])
    trigger = relationship("BlockedTriggerContext", foreign_keys=[trigger_id])
    workspace = relationship("Workspace", backref="supervision_sessions")
    supervisor = relationship("User", foreign_keys=[supervisor_id])


class TrainingSession(Base):
    """
    Human-in-the-loop training sessions for STUDENT agents.

    Conducted when STUDENT agents are blocked from automated triggers.
    Provides guided learning experiences to build capabilities before autonomy.
    """
    __tablename__ = "training_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Proposal Reference
    proposal_id = Column(String, ForeignKey("agent_proposals.id"), nullable=False, index=True, unique=True)

    # Agent Information
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False, index=True)
    agent_name = Column(String, nullable=False)  # Denormalized

    # Session Status
    status = Column(String, index=True)  # scheduled, in_progress, completed, cancelled, failed

    # Timing
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Integer, nullable=True)  # Actual training duration

    # Supervision
    supervisor_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    supervisor_guidance = Column(JSONColumn, nullable=True)  # Guidance provided during training

    # Training Progress
    tasks_completed = Column(Integer, default=0)  # Number of training tasks completed
    total_tasks = Column(Integer, nullable=True)  # Total tasks in training plan

    # Outcomes
    outcomes = Column(JSONColumn, nullable=True)  # Summary of what was accomplished
    performance_score = Column(Float, nullable=True)  # 0.0 to 1.0
    errors_count = Column(Integer, default=0)  # Number of errors during training
    supervisor_feedback = Column(Text, nullable=True)

    # Maturity Impact
    confidence_boost = Column(Float, nullable=True)  # Confidence increase from training
    promoted_to_intern = Column(Boolean, default=False)  # Whether training led to promotion

    # Capability Development
    capabilities_developed = Column(JSONColumn, nullable=True)  # List of capabilities gained
    capability_gaps_remaining = Column(JSONColumn, nullable=True)  # Gaps still remaining

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant")
    proposal = relationship("AgentProposal", backref=backref("training_session", uselist=False))
    agent = relationship("AgentRegistry", backref="training_sessions", foreign_keys=[agent_id])
    supervisor = relationship("User", foreign_keys=[supervisor_id])


class AgentFeedback(Base):
    """User feedback on agent actions for RLHF"""
    __tablename__ = "agent_feedback"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    
    # The Interaction
    input_context = Column(Text, nullable=True) # What triggered the agent
    original_output = Column(Text, nullable=False) # What the agent did/said
    user_correction = Column(Text, nullable=False) # What the user said it should be
    
    # Enhanced Feedback (NEW - from upstream)
    feedback_type = Column(String, nullable=True, index=True) # correction, rating, approval, comment
    thumbs_up_down = Column(Boolean, nullable=True) # Quick feedback (true=up, false=down)
    rating = Column(Integer, nullable=True, index=True) # 1-5 stars
    
    # Adjudication
    status = Column(String, default=FeedbackStatus.PENDING.value)
    ai_reasoning = Column(Text, nullable=True) # AI judge's explanation
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    adjudicated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    agent = relationship("AgentRegistry", backref="feedback_history")
    execution = relationship("AgentExecution", backref="feedback")
    user = relationship("User", backref="submitted_feedback")


class AgentLearning(Base):
    """
    Summary model for agent performance and adaptive parameters.
    Updated continuously by ContinuousLearningService.
    """
    __tablename__ = "agent_learning"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)

    # Aggregated Stats
    total_feedback = Column(Integer, default=0)
    positive_feedback = Column(Integer, default=0)
    negative_feedback = Column(Integer, default=0)
    avg_rating = Column(Float, nullable=True)

    # Learning Parameters
    learning_rate = Column(Float, default=0.01)
    parameters_json = Column(JSONColumn, nullable=True)

    last_updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    agent = relationship("AgentRegistry", backref=backref("learning_summary", uselist=False))
    tenant = relationship("Tenant", backref="agent_learning_records")

class AgentHandoff(Base):
    """
    Agent handoff records for multi-agent coordination.
    Tracks handoffs between agents working on the same canvas,
    including context, status, and results.
    """
    __tablename__ = "agent_handoffs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    from_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    to_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Handoff details
    context = Column(JSONColumn, nullable=True)  # Context passed between agents
    input_schema = Column(JSONColumn, nullable=True)  # Expected input schema
    output_schema = Column(JSONColumn, nullable=True) # Expected output schema
    reason = Column(Text, nullable=True)  # Why the handoff occurred
    status = Column(String(20), nullable=False)  # pending, accepted, rejected, completed
    rejection_reason = Column(Text, nullable=True)

    # Timestamps
    initiated_at = Column(DateTime(timezone=True), server_default=func.now())
    responded_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Result
    result = Column(JSONColumn, nullable=True)  # Final result from handoff

    # Relationships
    from_agent = relationship("AgentRegistry", foreign_keys=[from_agent_id], backref="initiated_handoffs")
    to_agent = relationship("AgentRegistry", foreign_keys=[to_agent_id], backref="received_handoffs")
    canvas = relationship("Canvas", back_populates="handoffs")
    tenant = relationship("Tenant", backref="agent_handoffs")


class Division(Base):
    """P1c (W4): a division in the CSO→division→specialist hierarchy.

    Mirrors the Virtual Biotech org structure (Target ID, Modality Selection,
    etc.). ``lead_agent_id`` is the division head (an AgentRegistry row);
    ``parent_id`` allows nested divisions. Specialists are grouped via
    ``AgentRegistry.division_id``.
    """
    __tablename__ = "agent_divisions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String, nullable=False)  # e.g. "Target Discovery"
    lead_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True)
    parent_id = Column(String, ForeignKey("agent_divisions.id", ondelete="SET NULL"), nullable=True)
    domain = Column(String, nullable=False)  # canonical specialty domain
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    lead = relationship("AgentRegistry", foreign_keys=[lead_agent_id])
    parent = relationship("Division", remote_side=[id], backref="children")


class DelegationChain(Base):
    """
    Tracks complete delegation chains for audit and debugging.

    A delegation chain represents a complete workflow where agents delegate
    tasks to other agents, forming a tree structure of parent-child relationships.

    Example:
    - Agent A delegates to Agent B (link 1)
    - Agent B delegates to Agent C (link 2)
    - Agent A also delegates to Agent D (link 3, parallel)

    This enables:
    - Complete audit trail of who delegated to whom
    - Debugging complex multi-agent workflows
    - Visualization of delegation flows
    - Performance analysis (timing, success rates)
    """
    __tablename__ = "delegation_chains"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Root delegation (where chain started)
    root_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    root_task = Column(Text, nullable=True)
    root_execution_id = Column(String, nullable=True)

    # Chain lifecycle
    status = Column(String(50), nullable=False, default="active")  # active, completed, failed, cancelled
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Statistics
    total_links = Column(Integer, nullable=False, default=0)

    # NEW Phase 10: Aggregate tracking and guardrails
    total_spend_usd = Column(Float, nullable=False, default=0.0)
    max_depth = Column(Integer, nullable=False, default=5) # Limit recursion depth

    # Additional metadata
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="delegation_chains")
    root_agent = relationship("AgentRegistry", foreign_keys=[root_agent_id], backref="initiated_chains")
    links = relationship("ChainLink", back_populates="chain", cascade="all, delete-orphan")
    healing_events = relationship("FleetHealingEvent", back_populates="chain", cascade="all, delete-orphan")


class ChainLink(Base):
    """
    Individual link in a delegation chain (parent -> child relationship).

    Each link represents one delegation from a parent agent to a child agent.
    Links form a tree structure representing the complete delegation flow.
    """
    __tablename__ = "chain_links"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=False, index=True)

    # Parent-child relationship
    parent_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    child_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)

    # Delegation details
    task_description = Column(Text, nullable=False)
    context_json = Column(JSONColumn, nullable=True)
    result_json = Column(JSONColumn, nullable=True)
    error_message = Column(Text, nullable=True)

    # Link lifecycle
    status = Column(String(50), nullable=False, default="pending")  # pending, in_progress, completed, failed
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)

    # Order within chain (for sequential flows)
    link_order = Column(Integer, nullable=False)

    # Additional metadata
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    chain = relationship("DelegationChain", back_populates="links")
    parent_agent = relationship("AgentRegistry", foreign_keys=[parent_agent_id], backref="delegations_as_parent")
    child_agent = relationship("AgentRegistry", foreign_keys=[child_agent_id], backref="delegations_as_child")


class AgentThread(Base):
    """
    A lateral (peer-to-peer) coordination channel between agents.

    Modeled on the AgentRadio protocol: a fixed team of agents shares a thread
    and exchanges directed @mentions to self-organize in real time, without a
    top-down orchestrator assigning subtasks. A thread is typically scoped to a
    DelegationChain (one thread per recruited fleet) but may also be standalone.

    See docs/agents/lateral-messaging.md for the protocol and philosophy.
    """
    __tablename__ = "agent_threads"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    # Optional fleet scope — auto-created per DelegationChain during recruitment.
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String(255), nullable=False)
    created_by_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True, index=True)

    # Thread lifecycle
    status = Column(String(50), nullable=False, default="open")  # open, closed
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Member roster + extensible per-thread state
    member_agent_ids = Column(JSONColumn, nullable=True)  # list[str]
    metadata_json = Column(JSONColumn, nullable=True)

    # Relationships
    messages = relationship("LateralMessage", back_populates="thread", cascade="all, delete-orphan",
                            order_by="LateralMessage.created_at")


class LateralMessage(Base):
    """
    A single directed message between agents on an AgentThread.

    May be addressed to a specific agent (to_agent_id) or broadcast to the
    thread (to_agent_id IS NULL). `mentions` carries the list of agent IDs that
    were @mentioned in the content — `wait_for_mention` blocks until a message
    mentioning the calling agent arrives.

    Note: distinct from the pre-existing ``AgentMessage`` model (table
    ``agent_messages``), which carries task-coordination RPC between agents.
    Lateral messages are the AgentRadio-style peer chat on a thread.
    """
    __tablename__ = "lateral_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    thread_id = Column(String, ForeignKey("agent_threads.id", ondelete="CASCADE"), nullable=False, index=True)
    from_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True, index=True)
    to_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True, index=True)

    content = Column(Text, nullable=False)
    mentions = Column(JSONColumn, nullable=True)  # list[str] of @mentioned agent IDs

    delivered = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    metadata_json = Column(JSONColumn, nullable=True)

    # Relationships
    thread = relationship("AgentThread", back_populates="messages")
    from_agent = relationship("AgentRegistry", foreign_keys=[from_agent_id])
    to_agent = relationship("AgentRegistry", foreign_keys=[to_agent_id])


class FleetPerformanceMetric(Base):
    """
    Tracks performance metrics for fleet execution.

    Records metrics like execution time, success rate, throughput
    for fleet scaling and optimization decisions.
    """
    __tablename__ = "fleet_performance_metrics"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=False, index=True)

    # Metric details
    metric_type = Column(String(50), nullable=False, index=True)  # execution_time, success_rate, throughput
    metric_value = Column(Float, nullable=False)
    window_start = Column(DateTime(timezone=True), nullable=False, index=True)
    window_end = Column(DateTime(timezone=True), nullable=False)

    # Additional context
    agent_count = Column(Integer, nullable=True)
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    chain = relationship("DelegationChain", backref="performance_metrics")


class FleetOverage(Base):
    """
    Tracks temporary fleet expansion overages.

    Allows fleets to temporarily exceed base plan limits
    during scaling proposals or special circumstances.
    """
    __tablename__ = "fleet_overages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=False, index=True)

    # Overage details
    base_limit = Column(Integer, nullable=False)
    temporary_limit = Column(Integer, nullable=False)
    current_size = Column(Integer, nullable=False)

    # Expiry tracking
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    is_active = Column(Boolean, default=True, index=True)

    # Metadata
    reason = Column(Text, nullable=True)
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    chain = relationship("DelegationChain", backref="overages")
    approver = relationship("User", backref="approved_overages")


class ScalingAutoApproval(Base):
    """
    Stores auto-approval rules for scaling operations.

    Defines thresholds and conditions under which scaling
    proposals can be automatically approved without human review.
    """
    __tablename__ = "scaling_auto_approvals"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Rule configuration
    max_agents = Column(Integer, nullable=False)  # Maximum agents for auto-approval
    max_cost_increase_percent = Column(Float, nullable=False)  # Maximum cost increase percentage
    risk_threshold = Column(Float, default=0.3)  # Maximum risk score for auto-approval

    # Status
    is_active = Column(Boolean, default=True, index=True)

    # Metadata
    description = Column(Text, nullable=True)
    created_by = Column(String, ForeignKey("users.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    creator = relationship("User", backref="auto_approval_rules")


class ScalingProposal(Base):
    """
    Tracks scaling proposals for fleet expansion/contraction.

    Records proposals to change fleet size, their approval status,
    and execution history.
    """
    __tablename__ = "scaling_proposals"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=True, index=True)

    # Proposal details
    proposal_type = Column(String(50), nullable=False)  # expansion, contraction
    current_agents = Column(Integer, nullable=False)
    proposed_agents = Column(Integer, nullable=False)
    reason = Column(Text, nullable=False)
    risk_score = Column(Float, default=0.5)

    # Approval tracking
    status = Column(String(50), default="pending", index=True)  # pending, approved, rejected, expired, executed
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)

    # Execution tracking
    executed_at = Column(DateTime(timezone=True), nullable=True)
    execution_result = Column(JSONColumn, nullable=True)

    # Expiry
    expires_at = Column(DateTime(timezone=True), nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    chain = relationship("DelegationChain", backref="scaling_proposals")
    approver = relationship("User", backref="approved_scaling_proposals")


class ScalingOperation(Base):
    """
    Tracks executed fleet scaling operations (expand/contract).

    Backs FleetScalerService._persist_operation / _get_recent_operations —
    previously the model did not exist, so scaling operations were never
    persisted (silent no-op) and there was no audit trail.
    """
    __tablename__ = "scaling_operations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=False, index=True)
    proposal_id = Column(String, nullable=True, index=True)

    # Operation details
    operation_type = Column(String(50), nullable=False)  # expand, contract
    from_size = Column(Integer, nullable=False)
    to_size = Column(Integer, nullable=False)
    agents_added = Column(JSONColumn, default=list)  # List[str] recruited agent IDs
    agents_removed = Column(JSONColumn, default=list)  # List[str] removed agent IDs

    # Execution tracking
    status = Column(String(50), default="pending", index=True)  # pending, in_progress, completed, failed, rolled_back
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(Text, nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_scaling_operations_chain_started", "chain_id", "started_at"),
    )


class FleetHealingEvent(Base):
    """
    Tracks automated self-healing operations for fleet resilience.
    
    Records every time the SelfHealService triggers a recovery action
    (e.g., retry with quality override) due to a link failure or 
    performance bottleneck.
    """
    __tablename__ = "fleet_healing_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    chain_id = Column(String, ForeignKey("delegation_chains.id", ondelete="CASCADE"), nullable=False, index=True)
    link_id = Column(String, ForeignKey("chain_links.id", ondelete="CASCADE"), nullable=False, index=True)

    # Healing trigger details
    trigger_type = Column(String(50), nullable=False)  # "failed_link", "critical_bottleneck"
    trigger_reason = Column(Text, nullable=True)  # Error message or bottleneck description

    # Recovery action taken
    recovery_action = Column(String(50), nullable=False)  # "retry_with_quality", "consensus_committee"
    
    # Status of the healing operation
    status = Column(String(50), nullable=False, default="in_progress")  # in_progress, succeeded, failed
    
    # Outcome tracking (links created by this healing event)
    retry_link_id = Column(String, ForeignKey("chain_links.id", ondelete="SET NULL"), nullable=True)

    # Metadata for the healing operation (models used, overrides)
    metadata_json = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="fleet_healing_events")
    chain = relationship("DelegationChain", back_populates="healing_events")
    link = relationship("ChainLink", foreign_keys=[link_id], backref="healing_triggers")
    retry_link = relationship("ChainLink", foreign_keys=[retry_link_id], backref="healing_source")

    def __repr__(self):
        return f"<FleetHealingEvent(id={self.id}, trigger={self.trigger_type}, status={self.status})>"


class AgentCanvasPresence(Base):
    """
    Agent presence on canvases.
    Tracks which agents are currently active on which canvases,
    including their role and current action.
    """
    __tablename__ = "agent_canvas_presence"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Presence details
    role = Column(String(50), nullable=True)  # collaborator, reviewer, approver
    status = Column(String(20), default="active")  # active, idle, left
    current_action = Column(Text, nullable=True)  # What the agent is currently doing

    # Timestamps
    joined_at = Column(DateTime(timezone=True), server_default=func.now())
    left_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    agent = relationship("AgentRegistry", backref="canvas_presence")
    canvas = relationship("Canvas", back_populates="agent_presence")
    tenant = relationship("Tenant")

    def __repr__(self):
        return f"<AgentCanvasPresence(id={self.id}, agent_id={self.agent_id}, canvas_id={self.canvas_id})>"


class CoordinatedStrategy(Base):
    """A strategic plan formed by multiple specialty agents."""
    __tablename__ = "coordinated_strategies"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String, nullable=False)
    objective = Column(Text, nullable=False)
    status = Column(String, default="draft")  # draft, negotiating, approved, executed
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    approved_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    contributions = relationship("StrategyContribution", back_populates="strategy", cascade="all, delete-orphan")
    tenant = relationship("Tenant", backref="coordinated_strategies")

class StrategyContribution(Base):
    """A specific contribution or critique from a specialty agent in a strategy."""
    __tablename__ = "strategy_contributions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    strategy_id = Column(String, ForeignKey("coordinated_strategies.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    specialty = Column(String, nullable=False)
    content = Column(JSONColumn, nullable=False)  # The actual strategic input
    status = Column(String, default="proposed")  # proposed, debated, final
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    strategy = relationship("CoordinatedStrategy", back_populates="contributions")
    agent = relationship("AgentRegistry")


class GovernanceDocStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"

class GovernanceImpactLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

class GovernanceDocument(Base):
    """
    Database model for governance documents (policies, contracts, compliance).
    Tracks R2 metadata and manual fact entry status.
    """
    __tablename__ = "governance_documents"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    
    # Document Metadata
    title = Column(String(512), nullable=False)
    content = Column(Text, nullable=False)
    source_url = Column(String(1024), nullable=True) # e.g. R2 public URL
    source_type = Column(String(50), default="manual") # manual, file_upload, url
    
    # Governance Context
    impact_level = Column(String, default=GovernanceImpactLevel.MEDIUM.value)
    category = Column(String(100), default="general") # security, finance, hr
    
    # Approval Flow
    status = Column(String, default=GovernanceDocStatus.PENDING.value)
    entered_by = Column(String, ForeignKey("users.id"), nullable=False)
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)
    
    # Verification tracking (MODEL-02)
    last_verified = Column(DateTime(timezone=True), nullable=True)
    
    # Document lifecycle (MODEL-03)
    expiration_date = Column(DateTime(timezone=True), nullable=True)
    is_deleted = Column(Boolean, default=False, index=True)
    
    # Vector Embedding for RAG
    if PGVECTOR_AVAILABLE:
        embedding = Column(Vector(EMBEDDING_DIM), nullable=True)
    else:
        embedding = Column(JSONColumn, nullable=True)
        
    # Metadata for filtering
    metadata_json = Column(JSONColumn, default={})
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    approved_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    author = relationship("User", foreign_keys=[entered_by], backref="entered_governance")
    approver = relationship("User", foreign_keys=[approved_by], backref="approved_governance")


class AgentFeedEvent(Base):
    """
    Agent social feed events for real-time status updates.
    Stores agent activity for timeline display and historical queries.
    """
    __tablename__ = "agent_feed_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False, index=True)
    event_type = Column(String, nullable=False, index=True)
    message = Column(Text, nullable=False)
    data = Column(JSONColumn, nullable=True)
    importance = Column(Integer, nullable=False, default=1, index=True)  # 0=low, 1=normal, 2=high
    timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    # Relationships
    tenant = relationship("Tenant")
    agent = relationship("AgentRegistry", backref="feed_events")

    def __repr__(self):
        return f"<AgentFeedEvent(agent_id={self.agent_id}, type={self.event_type}, importance={self.importance})>"


class SupervisorPerformance(Base):
    """
    Track supervisor performance for confidence adjustment.

    This model tracks how well supervisors (users or autonomous agents) perform
    in their supervision role, enabling the system to:
    - Adjust supervisor confidence based on supervision quality
    - Reward good supervision (approvals that lead to success)
    - Penalize bad supervision (approvals that fail, rejections that block success)
    - Learn which supervisors make the best decisions

    PHASE: Enhanced Rating & Confidence System
    """
    __tablename__ = "supervisor_performance"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    supervisor_id = Column(String(255), nullable=False, index=True)
    supervisor_type = Column(String(50), default="user", nullable=True, index=True)  # "user" or "autonomous_agent"
    tenant_id = Column(String(255), ForeignKey('tenants.id', ondelete='CASCADE'), default="default", nullable=True, index=True)

    # Two-way learning columns (restored: Hive-port rewrite dropped the schema
    # every consumer uses — SupervisorLearningService._get_or_create_performance,
    # FeedbackService._update_supervisor_performance, SupervisorPerformanceService
    # leaderboard/trends — crashing on first use with "'confidence_score' is an
    # invalid keyword argument for SupervisorPerformance". See
    # tests/test_covpush_w20_supervisor_performance.py.)
    confidence_score = Column(Float, default=0.5)  # 0.0 to 1.0
    competence_level = Column(String(50), default="novice")  # novice|competent|expert
    learning_rate = Column(Float, default=0.0)
    performance_trend = Column(String(50), default="stable")  # improving|stable|declining
    total_sessions_supervised = Column(Integer, default=0)
    total_interventions = Column(Integer, default=0)
    average_rating = Column(Float, default=0.0)
    total_ratings = Column(Integer, default=0)
    rating_1_count = Column(Integer, default=0)
    rating_2_count = Column(Integer, default=0)
    rating_3_count = Column(Integer, default=0)
    rating_4_count = Column(Integer, default=0)
    rating_5_count = Column(Integer, default=0)
    successful_interventions = Column(Integer, default=0)
    failed_interventions = Column(Integer, default=0)
    agents_promoted = Column(Integer, default=0)
    agent_confidence_boosted = Column(Float, default=0.0)
    total_comments_given = Column(Integer, default=0)
    total_upvotes_received = Column(Integer, default=0)
    total_downvotes_received = Column(Integer, default=0)
    last_updated = Column(DateTime(timezone=True), nullable=True)

    # Supervision statistics
    total_supervisions = Column(Integer, default=0, nullable=False)
    approvals_granted = Column(Integer, default=0, nullable=False)
    rejections_granted = Column(Integer, default=0, nullable=False)

    # Outcomes of approved proposals
    approved_successful = Column(Integer, default=0, nullable=False)  # Led to successful execution
    approved_failed = Column(Integer, default=0, nullable=False)      # Led to failed execution

    # Outcomes of rejected proposals (would have succeeded/failed)
    # This is estimated - we track when a rejected proposal is later executed
    correct_rejections = Column(Integer, default=0, nullable=False)     # Would have failed
    incorrect_rejections = Column(Integer, default=0, nullable=False)  # Would have succeeded

    # Performance metrics
    approval_success_rate = Column(Float, default=0.0)  # approved_successful / total_approvals
    supervision_quality_score = Column(Float, default=0.5)  # Overall quality (0.0 to 1.0)

    # Confidence tracking for the supervisor
    # If supervisor_type = "autonomous_agent", this maps to agent_registry.confidence_score
    # If supervisor_type = "user", this could be stored separately
    supervisor_confidence = Column(Float, default=0.5)  # Confidence in supervision ability

    # Timestamps
    first_supervision_at = Column(DateTime(timezone=True), nullable=True)
    last_supervision_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="supervisor_performances")


class IntegrationCatalog(Base):
    """Native catalog of integration pieces available in the platform"""
    __tablename__ = "integration_catalog"

    id = Column(String, primary_key=True) # Usually the piece name/slug
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String, nullable=False)
    icon = Column(String, nullable=True)
    color = Column(String, default="#6366F1")
    auth_type = Column(String, default="none")
    
    # Link to native implementation if exists (e.g., "slack", "gmail")
    native_id = Column(String, nullable=True)
    
    # Store actions/triggers as JSON for flexibility
    triggers = Column(JSONColumn, default=list)
    actions = Column(JSONColumn, default=list)
    
    popular = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

class UserConnection(Base):
    """Securely stores OAuth credentials and other auth data for users"""
    __tablename__ = "user_connections"
    __table_args__ = (
        {"extend_existing": True},
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    
    # integration_id matches piece name, e.g., "@activepieces/piece-slack" or native "slack"
    integration_id = Column(String, nullable=False, index=True)
    connection_name = Column(String, nullable=False) # User-defined name
    
    # Encrypted credentials JSON
    credentials = Column(JSONColumn, nullable=False)
    
    status = Column(String, default="active") # active, expired, revoked
    scope = Column(String, default="personal") # personal, org
    last_used = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Credential health tracking
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(Text, nullable=True)
    refresh_failure_count = Column(Integer, server_default="0", default=0)
    last_refresh_at = Column(DateTime(timezone=True), nullable=True)
    last_refresh_error = Column(Text, nullable=True)

    @property
    def piece_name(self) -> str:
        """Compatibility accessor used by MCP tool dispatch.

        integration_id matches the piece name, e.g. ``@activepieces/piece-slack``
        or native ``slack`` — strip any ``@activepieces/piece-`` prefix so
        handlers can compare against bare names (``c.piece_name == "slack"``).
        """
        if not self.integration_id:
            return ""
        return self.integration_id.rsplit("/", 1)[-1].replace("piece-", "", 1)

    @property
    def connection_metadata(self) -> Dict[str, Any]:
        """Compatibility accessor used by MCP tool dispatch.

        Returns the stored connection metadata if present, else an empty
        dict (call sites use ``conn.metadata.get("shop_url")`` etc. and
        must not crash on legacy rows). Named ``connection_metadata``
        because ``metadata`` is reserved by SQLAlchemy declarative.
        """
        creds = self.credentials if isinstance(self.credentials, dict) else {}
        metadata = creds.get("metadata")
        return metadata if isinstance(metadata, dict) else {}

    # Relationships
    user = relationship("User", backref="connections")
    workspace = relationship("Workspace", backref="connections")


class WorkflowSnapshot(Base):
    """
    Time-Travel Debugging: Immutable snapshot of execution state at a specific step.
    This acts as a 'Save Point' allowing users to fork/replay from this exact moment.
    """
    __tablename__ = "workflow_snapshots"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    execution_id = Column(String, ForeignKey("workflow_executions.execution_id"), nullable=False, index=True)
    step_id = Column(String, nullable=False) # The step that just finished/is current
    step_order = Column(Integer, nullable=False) # Sequence number (0, 1, 2...)
    
    # State Capture
    context_snapshot = Column(Text, nullable=False) # Full JSON dump of WorkflowContext (vars, results)
    
    # Metadata
    status = Column(String, nullable=False) # Status at this snapshot (e.g. COMPLETED, FAILED)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    execution = relationship("WorkflowExecution", backref="snapshots")
class IngestedDocument(Base):
    """Record of an ingested document from a service like Google Drive"""
    __tablename__ = "ingested_documents"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    
    file_name = Column(String, nullable=False)
    file_path = Column(String, nullable=False)
    file_type = Column(String, nullable=False)
    integration_id = Column(String, nullable=False, index=True)
    
    file_size_bytes = Column(Integer, default=0)
    content_preview = Column(Text, nullable=True)
    
    external_id = Column(String, nullable=False, index=True) # ID in source system
    external_modified_at = Column(DateTime(timezone=True), nullable=True)

    # --- Freshness / outdated-documentation tracking ---
    # Mirrors the GovernanceDocument.last_verified pattern (models.py:2121)
    # and policy_search_service._get_verification_status derivation.
    # `freshness_status` is the persisted, filterable value; the others are
    # the inputs that produce it. See core/doc_freshness_service.py.
    source_url = Column(String(1024), nullable=True)  # canonical locator (drive/Notion URL)
    source_content_hash = Column(String, nullable=True)  # SHA-256 of text fetched from source
    last_verified_at = Column(DateTime(timezone=True), nullable=True)  # when freshness was last checked
    source_modified_at = Column(DateTime(timezone=True), nullable=True)  # source modified_at captured at last successful verify
    freshness_status = Column(String, nullable=False, default="fresh", server_default="fresh")  # fresh|stale|outdated|removed|superseded
    # Document supersession: id of a newer doc on the same topic (same
    # integration) that renders this one outdated. Set by the supersession
    # detector. NULL when the doc is not superseded.
    superseded_by = Column(String, nullable=True)

    ingested_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Phase P4 (Cloudflare G4): data-taint sensitivity classification
    # (public|internal|confidential|restricted). Defaults to internal.
    sensitivity = Column(String(20), nullable=True, default="internal", server_default="internal")

    # Round 80: AI-employee relevance tag. The role (AgentRegistry.category,
    # lowercased) this document was ingested FOR — i.e. the AI employee whose
    # work/role/responsibilities this data belongs to. NULL = general
    # knowledge (recalled by any employee). Filtered at recall time by
    # WorldModelService._recall_general_knowledge so ingested data is relevant
    # to the right employee's memory.
    role = Column(String(64), nullable=True, index=True)

class DatasetEntry(Base):
    """Catalog of SQL-queryable datasets materialized from tabular sources.

    Phase 1 producer: core/sheet_dataset_service.py materializes every sheet
    of an ingested .xlsx/.xls/.csv into a Parquet file (source_kind='file'),
    so agents answer exact-value questions with SQL (query_data/DuckDB)
    instead of text-excerpt windows. Phase 2 producer (designed, not built):
    finance-app entity syncers (source_kind='finance_app') land invoices/
    payments/items/customers in the same catalog.

    Freshness contract: a row is ONE version of ONE source entity, keyed on
    the source content hash — a changed source produces a NEW row (and the
    old one is marked superseded), never an in-place overwrite. A stale copy
    can therefore never masquerade as current; the cloud source stays the
    durable store of record (AGENTS.md: stale caches shadowing durable state).

    Lineage / removal contract: a row automatically derived while ingesting a
    document records that document's id in ``source_document_id``. Deleting
    the source document revokes the derivative (``status='removed'`` and its
    materialized Parquet copy) and removes it from every catalog read path.
    ``removed`` is a terminal tombstone, not a variant of ``superseded``:
    superseded means a newer version exists; removed means the source itself
    was revoked, so no read may serve it as current grounding. Rows without
    lineage (independently saved/app-synced artifacts, legacy rows) are never
    revoked merely because a filename matches.
    """
    __tablename__ = "dataset_entries"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=True, index=True)  # derived-data catalog; no FK by design
    tenant_id = Column(String, nullable=True, index=True)
    created_by = Column(String, nullable=True, index=True)  # user_id whose ingest produced this version

    # 'file' (sheet_dataset_service) | 'finance_app' (Phase 2 entity syncers)
    source_kind = Column(String, nullable=False, default="file", server_default="file")
    source = Column(String, nullable=False)  # integration label: zoho_workdrive, google_drive, upload, ...
    external_id = Column(String, nullable=False, index=True)  # source-native file id (or content address when absent)
    file_name = Column(String, nullable=True)  # original source file name (display + search)
    # Exact lineage to the IngestedDocument whose ingestion produced this
    # automatic derivative. NULL for independently saved/app-synced
    # artifacts and legacy rows; never inferred from a filename.
    source_document_id = Column(String, nullable=True, index=True)

    content_hash = Column(String, nullable=False)  # sha1 of source bytes — the version key
    entity_name = Column(String, nullable=False)  # sheet name within the file (Phase 2: entity, e.g. 'invoices')
    dataset_name = Column(String, nullable=False, index=True)  # SQL-facing name agents reference

    parquet_path = Column(String, nullable=False)  # absolute, under backend/data/sheet_datasets/
    row_count = Column(Integer, default=0)
    column_count = Column(Integer, default=0)
    columns_json = Column(JSON, default=list)

    source_modified_at = Column(DateTime(timezone=True), nullable=True)
    ingested_at = Column(DateTime(timezone=True), server_default=func.now())
    status = Column(String, nullable=False, default="active", server_default="active")  # active|superseded|removed
    superseded_by = Column(String, nullable=True)  # id of the newer version, mirrors IngestedDocument

    __table_args__ = (
        UniqueConstraint(
            "source_kind", "source", "external_id", "content_hash", "entity_name",
            name="uq_dataset_entries_version",
        ),
        Index("ix_dataset_entries_file_lookup", "source", "external_id", "status"),
    )


class KnowledgeDocument(Base):
    """General-purpose document for RAG/knowledge base - persisted to DB"""
    __tablename__ = "knowledge_documents"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(500), nullable=True)
    content = Column(Text, nullable=False, default="")
    doc_type = Column(String(50), default="text")  # text, pdf, url
    metadata_json = Column(JSONColumn, default=dict)
    chunk_count = Column(Integer, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Phase P8 (Cloudflare G8): nullable workspace scoping so existing
    # tenant-level documents remain valid (no data migration needed).
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)

    # Phase P4 (Cloudflare G4): data-taint sensitivity classification
    # (public|internal|confidential|restricted). Defaults to internal.
    sensitivity = Column(String(20), nullable=True, default="internal", server_default="internal")

class IngestionSettings(Base):
    """Settings for document ingestion per integration"""
    __tablename__ = "ingestion_settings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    integration_id = Column(String, nullable=False, index=True)
    
    enabled = Column(Boolean, default=False)
    auto_sync_new_files = Column(Boolean, default=True)
    file_types = Column(JSONColumn, default=list) # ["pdf", "docx"]
    sync_folders = Column(JSONColumn, default=list)
    exclude_folders = Column(JSONColumn, default=list)
    max_file_size_mb = Column(Integer, default=50)
    sync_frequency_minutes = Column(Integer, default=60)

    # Org Ingestion Sharing Phase 0: hybrid ingestion pipeline state
    # (previously in-memory only in HybridDataIngestionService — lost on restart).
    entity_types = Column(JSONColumn, default=list)
    sync_last_n_days = Column(Integer, default=30)
    max_records_per_sync = Column(Integer, default=1000)
    sync_mode = Column(String, default="incremental")
    usage_stats_json = Column(JSONColumn, default=dict)

    last_sync = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class OrgPublicKey(Base):
    """Org Ingestion Sharing (Phase 1): Ed25519 public keys trusted for
    verifying signed ingestion profiles / org data bundles.

    The instance's OWN keypair is generated once and the private key is kept
    in ``./data/org_sharing_key`` (0600) — never in the DB. This table stores
    the own public key (``is_own=True``) and peer members' public keys
    distributed out-of-band by the org admin.
    """
    __tablename__ = "org_public_keys"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    label = Column(String(255), nullable=False)  # e.g. "member-laptop-alice"
    public_key = Column(String(128), nullable=False, index=True)  # base64 (raw 32 bytes)
    fingerprint = Column(String(64), nullable=False, index=True)  # sha256 of raw key
    is_own = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_org_public_keys_own", "workspace_id", "is_own"),
    )


class IngestionProfileImport(Base):
    """Org Ingestion Sharing (Phase 1): audit of imported ingestion profiles."""
    __tablename__ = "ingestion_profile_imports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)

    profile_version = Column(Integer, nullable=False)
    signature_valid = Column(Boolean, nullable=False, default=False)
    applied_integrations = Column(JSONColumn, default=list)
    performed_by = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


class BundleExport(Base):
    """Org Ingestion Sharing (Phase 2): audit of org data bundle exports."""
    __tablename__ = "bundle_exports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)

    payload_hash = Column(String(64), nullable=False, index=True)
    sources = Column(JSONColumn, default=list)
    record_count = Column(Integer, default=0)
    sensitivity_breakdown = Column(JSONColumn, default=dict)
    section_counts = Column(JSONColumn, default=dict)  # Phase 2b: per-section counts
    destination = Column(String(255), nullable=True)  # free-text label, e.g. "finance-team"
    performed_by = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


class BundleImport(Base):
    """Org Ingestion Sharing (Phase 2): audit of org data bundle imports."""
    __tablename__ = "bundle_imports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)

    payload_hash = Column(String(64), nullable=False, index=True)
    records_total = Column(Integer, default=0)
    records_ingested = Column(Integer, default=0)
    records_skipped = Column(Integer, default=0)
    tombstones_applied = Column(Integer, default=0)
    section_counts = Column(JSONColumn, default=dict)  # Phase 2b: per-section counts
    performed_by = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

class IntegrationMetric(Base):
    """
    Stores cached analytics data for dashboards (Sync Strategy).
    Avoids real-time API rate limits and high latency.
    """
    __tablename__ = "integration_metrics"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False)
    
    integration_type = Column(String, nullable=False) # "salesforce", "hubspot", "stripe"
    metric_key = Column(String, nullable=False) # "total_revenue", "pipeline_count", "lead_conversion_rate"
    
    # Store value as JSON to handle scalars (10.5) or time-series ([{date: v}, ...])
    value = Column(JSONColumn, nullable=False) 
    
    unit = Column(String, default="count") # "usd", "percent", "count"
    timeframe = Column(String, default="current") # "30d", "current"
    
    last_synced_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

# ==================== GRAPHRAG V2 (PostgreSQL) ====================

class GraphNode(Base):
    """
    Represents an entity in the Knowledge Graph (Person, Project, Document).
    Replaces in-memory NetworkX nodes.
    """
    __tablename__ = "graph_nodes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True) # Partition key
    name = Column(String, nullable=False)
    type = Column(String, nullable=False) # e.g., 'person', 'task', 'document'
    description = Column(Text, nullable=True)
    properties = Column(JSONColumn, default={}) # Flexible metadata

    # R76: restored — core/ingestion_crud_service's delete/unlink cascade and
    # cleanup_graph_node_reference read/write source_ids, and the API layer
    # constructs GraphNode(source_ids=...), but the column was never declared
    # (nor present in alembic/dev DB), so every linked-entity delete crashed.
    source_ids = Column(JSONColumn, default=list)  # DiscoveredEntity refs
    embedding = Column(
        Vector(EMBEDDING_DIM) if (PGVECTOR_AVAILABLE and Vector is not None) else JSON,
        nullable=True
    )
    
    # Org Ingestion Sharing Phase 2b: sensitivity taint propagation — a node's
    # classification is inherited from the most restrictive source document it
    # was extracted from (set at extraction time by GraphRAGEngine).
    sensitivity = Column(String(20), nullable=True, default="internal", server_default="internal")

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index('ix_graph_nodes_properties_gin', 'properties', postgresql_using='gin'),
    )

    # Constraints: (workspace_id, name, type) should be unique to prevent dupes
    # We'll enforce this via unique index in migration or explicit UNIQUE constraint

class GraphEdge(Base):
    """
    Represents a relationship between two entities.
    Replaces in-memory NetworkX edges.
    """
    __tablename__ = "graph_edges"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    
    source_node_id = Column(String, ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    target_node_id = Column(String, ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    
    relationship_type = Column(String, nullable=False) # e.g., 'manages', 'blocks'
    weight = Column(Float, default=1.0)
    properties = Column(JSONColumn, default={})

    # Bi-temporal (P2.2, Zep/Graphiti pattern): valid_from = when the fact
    # became true in the world; invalid_at = when a contradicting fact
    # superseded it (edges are INVALIDATED, never deleted — "what was true
    # last quarter" stays answerable). Reads filter invalid_at IS NULL.
    valid_from = Column(DateTime(timezone=True), nullable=True)
    invalid_at = Column(DateTime(timezone=True), nullable=True, index=True)
    invalidation_reason = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index('ix_graph_edges_properties_gin', 'properties', postgresql_using='gin'),
    )

    # Relationships
    source_node = relationship("GraphNode", foreign_keys=[source_node_id])
    target_node = relationship("GraphNode", foreign_keys=[target_node_id])

class GraphCommunity(Base):
    """
    Hierarchical clusters detected by Leiden algorithm.
    Used for Global Search (Map-Reduce).
    """
    __tablename__ = "graph_communities"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    
    level = Column(Integer, default=0) # Hierarchy level
    summary = Column(Text, nullable=False) # LLM-generated summary
    keywords = Column(JSONColumn, default=list) # Top keywords for indexing
    parent_community_id = Column(String, nullable=True, index=True) # Lineage: parent community at level-1 (W2)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index('ix_graph_communities_keywords_gin', 'keywords', postgresql_using='gin'),
    )

class CommunityMembership(Base):
    """Mapping of Nodes to Communities (Many-to-Many but usually One-to-Many per level)"""
    __tablename__ = "community_membership"
    community_id = Column(String, ForeignKey("graph_communities.id", ondelete="CASCADE"), primary_key=True)
    node_id = Column(String, ForeignKey("graph_nodes.id", ondelete="CASCADE"), primary_key=True)


class GraphCommunitySnapshot(Base):
    """Archived community generation for global-search time travel (W7).

    When community detection replaces a workspace's live rows, the outgoing
    generation is archived here with a validity interval:
    ``valid_from`` = the generation's original created_at,
    ``invalid_at`` = the instant it was replaced. ``global_search(as_of=T)``
    synthesizes from the snapshot whose interval contains T; the live
    ``graph_communities`` rows always hold exactly the newest generation.
    """
    __tablename__ = "graph_community_snapshots"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True)

    level = Column(Integer, default=0)
    summary = Column(Text, nullable=False)
    keywords = Column(JSONColumn, default=list)
    node_ids = Column(JSONColumn, default=list)  # membership flattened (W7)
    parent_label = Column(String, nullable=True)  # display lineage of the archived row

    valid_from = Column(DateTime(timezone=True), nullable=False)
    invalid_at = Column(DateTime(timezone=True), nullable=False, index=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


# Models supporting Admin Dashboard & Governance
class SystemSettings(Base):
    __tablename__ = "system_settings"
    id = Column(String, primary_key=True, default="global")
    allow_public_signups = Column(Boolean, default=True)
    maintenance_mode = Column(Boolean, default=False)
    require_admin_mfa = Column(Boolean, default=False)
    global_budget_limit = Column(Integer, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RuntimeSetting(Base):
    """UI-administrable runtime setting (one row per env-var override).

    Resolution order lives in ``core/runtime_settings.py``:
    explicit env var WINS > this row > catalog default. Rows are written
    by the admin settings API (``api/admin_runtime_settings_routes.py``).
    """

    __tablename__ = "runtime_settings"
    key = Column(String(128), primary_key=True)
    value_json = Column(JSONColumn, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SettingChangeAudit(Base):
    """Append-only audit trail for runtime-setting changes (who/when/what)."""

    __tablename__ = "setting_change_audit"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    setting_key = Column(String(128), nullable=False, index=True)
    old_value_json = Column(JSONColumn, nullable=True)
    new_value_json = Column(JSONColumn, nullable=True)
    changed_by = Column(String, nullable=True)
    changed_at = Column(DateTime(timezone=True), server_default=func.now())

class Intervention(Base):
    __tablename__ = "interventions"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    action_type = Column(String, nullable=False)
    platform = Column(String, nullable=True)
    reason = Column(Text, nullable=True)
    params = Column(JSONColumn, default={})
    status = Column(String, default="pending")
    agent_id = Column(String, nullable=True)
    workspace_id = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class WorkflowRun(Base):
    """Execution log for legacy workflows, used for usage analytics in admin dashboard."""
    __tablename__ = "workflow_runs"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String, nullable=False)
    tenant_id = Column(String, nullable=True)
    status = Column(String, default="completed")
    duration_seconds = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), server_default=func.now())

class WorkflowTemplate(Base):
    """Reusable workflow templates for the workflow UI."""
    __tablename__ = "workflow_templates"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    author_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Template metadata
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(50), nullable=False, index=True)
    icon = Column(String(50), nullable=False)

    # Template definition (stored as JSON)
    steps = Column(JSONColumn, nullable=False, default=list)
    input_schema = Column(JSONColumn, nullable=True)

    # Template settings
    is_public = Column(Boolean, default=False, index=True)
    is_approved = Column(Boolean, default=False, index=True)
    version = Column(String(20), default="1.0.0")

    # Usage tracking
    usage_count = Column(Integer, default=0)
    rating = Column(Float, default=0.0)
    rating_count = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="workflow_templates")
    author = relationship("User", backref="created_templates")

class DesktopSession(Base):
    __tablename__ = "desktop_sessions"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"))
    
    device_id = Column(String, nullable=True, index=True)
    hostname = Column(String(255), nullable=True)
    platform = Column(String(50), nullable=True)
    version = Column(String(20), nullable=True)
    capabilities = Column(JSONColumn, nullable=True)  # List of supported tools/features
    
    status = Column(String, default="active")  # active, inactive, disconnected
    last_active = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="desktop_sessions")
    user = relationship("User", backref="desktop_sessions")

class TicketStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"

class TicketPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"

class SupportTicket(Base):
    __tablename__ = "support_tickets"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    subject = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String, default=TicketStatus.OPEN.value)
    priority = Column(String, default=TicketPriority.MEDIUM.value)
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="tickets")
    messages = relationship("TicketMessage", back_populates="ticket", cascade="all, delete-orphan")

class TicketMessage(Base):
    """Messages within a support ticket"""
    __tablename__ = "ticket_messages"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    ticket_id = Column(String, ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    content = Column(Text, nullable=False)
    is_internal = Column(Boolean, default=False)
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    ticket = relationship("SupportTicket", back_populates="messages")
    user = relationship("User")

class UnifiedCommunication(Base):
    """Unified representation of messages across communication channels and help desks"""
    __tablename__ = "unified_communications"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    ticket_id = Column(String, nullable=False)  # References ticket
    sender_id = Column(String, nullable=False)
    sender_type = Column(String(50))  # 'customer', 'agent', 'system'
    subject = Column(String(255))
    body = Column(Text, nullable=False)
    internal = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    metadata_json = Column(JSONColumn)  # Additional data like attachments, headers, etc.

    tenant = relationship("Tenant")

class DesktopCommand(Base):
    """Commands sent to a desktop session (Satellite) for execution"""
    __tablename__ = "desktop_commands"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = Column(String, ForeignKey("desktop_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    
    command = Column(String(255), nullable=False)
    payload = Column(JSONColumn, nullable=True)
    
    status = Column(String(50), default="pending")  # pending, sent, completed, failed
    result = Column(JSONColumn, nullable=True)
    error = Column(Text, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    session = relationship("DesktopSession", backref="commands")


class UnifiedCalendarEvent(Base):
    """Unified representation of calendar events across providers"""
    __tablename__ = "unified_calendar_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    external_event_id = Column(String, nullable=False)  # Original event ID
    source = Column(String(50), nullable=False)  # 'google', 'outlook', 'apple', etc.
    title = Column(String(255), nullable=False)
    description = Column(Text)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    location = Column(String(255))
    attendees = Column(JSONColumn)  # List of attendees with emails, names, RSVP status
    status = Column(String(50))  # 'confirmed', 'tentative', 'cancelled'
    recurrence_rule = Column(String(255))  # iCal RRULE if recurring
    conference_url = Column(String(500))  # Meeting link
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    meta_data = Column(JSONColumn)  # Provider-specific data

    tenant = relationship("Tenant")

    def as_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "start": self.start_time,
            "end": self.end_time,
            "location": self.location,
            "status": self.status,
            "platform": self.source,
            "metadata": self.meta_data or {}
        }

class SSOConfiguration(Base):
    """Single Sign-On configuration for enterprise tenants"""
    __tablename__ = "sso_configurations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    provider = Column(String(50), nullable=False)  # 'saml', 'oidc', 'azure-ad', 'okta', etc.
    config = Column(JSONColumn, nullable=False)  # Provider-specific config (endpoints, certs, etc.)
    enabled = Column(Boolean, default=True)
    domain_mapping = Column(String(255))  # Optional: domain for auto-provisioning
    role_mapping = Column(JSONColumn)  # Map SSO roles to platform roles
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    last_sync_at = Column(DateTime)

    tenant = relationship("Tenant")

class SCIMConfiguration(Base):
    """SCIM 2.0 configuration for user provisioning"""
    __tablename__ = "scim_configurations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    scim_endpoint = Column(String(255), nullable=False)  # SCIM base URL
    bearer_token = Column(String(255), nullable=False)  # SCIM bearer token (should be hashed in production!)
    sync_enabled = Column(Boolean, default=False)
    sync_users = Column(Boolean, default=True)
    sync_groups = Column(Boolean, default=True)
    last_sync_at = Column(DateTime)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    meta_data = Column(JSONColumn)  # Provider-specific configuration

    tenant = relationship("Tenant")

class CommunicationComment(Base):
    """Comments on communications (emails, messages, etc.)"""
    __tablename__ = "communication_comments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    communication_id = Column(String, nullable=False)  # References external communication
    parent_comment_id = Column(String, ForeignKey("communication_comments.id"))  # For threaded comments
    author_id = Column(String, nullable=False)  # External user ID
    author_name = Column(String(255))
    author_email = Column(String(255))
    content = Column(Text, nullable=False)
    internal = Column(Boolean, default=False)  # Internal-only comment
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    mentions = Column(JSONColumn)  # List of mentioned user IDs
    attachments = Column(JSONColumn)  # Comment attachments

    tenant = relationship("Tenant")
    parent = relationship("CommunicationComment", remote_side=[id], foreign_keys=[parent_comment_id], backref="replies")

class Skill(Base):
    """
    Skill definition for agent capabilities.
    Types:
    - api: HTTP REST API calls
    - function: Native Python function calls (coming soon)
    - script: Local script execution (sandboxed)
    - docker: Local Docker execution (desktop only)
    - container: Cloud container execution (Fly.io Machines)

    Note: extend_existing=True handles duplicate class at line 7305.
    """
    __tablename__ = "skills"
    __table_args__ = {'extend_existing': True}

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)  # NULL for public marketplace skills
    author_tenant_id = Column(String, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)  # Original creator

    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    long_description = Column(Text, nullable=True)  # Detailed markdown description
    version = Column(String, default="1.0.0")
    type = Column(String, nullable=False)  # api, function, script, docker, container

    # API / Function Schema
    input_schema = Column(JSONColumn, nullable=False, default=dict)
    output_schema = Column(JSONColumn, nullable=True)

    # config: { url, method, headers } or { script } or { image, command }
    config = Column(JSONColumn, nullable=False, default=dict)

    # Marketplace metadata
    is_public = Column(Boolean, default=False)
    is_approved = Column(Boolean, default=False)  # For public marketplace skills
    is_featured = Column(Boolean, default=False)  # Featured in marketplace

    # Categories & tags
    category = Column(String(50), nullable=True)  # productivity, finance, communication, etc.
    tags = Column(JSONColumn, nullable=True)  # List of tags for better discoverability

    # Pricing
    price = Column(Float, default=0.0)  # Price in USD (0 = free)
    currency = Column(String(3), default="USD")
    revenue_share = Column(Float, default=0.7)  # Author revenue share (70%)

    # Usage stats
    installs = Column(Integer, default=0)  # Number of installations
    executions = Column(Integer, default=0)  # Total executions
    success_rate = Column(Float, default=1.0)  # Execution success rate
    avg_execution_time_ms = Column(Float, nullable=True)  # Average execution time

    # Rating & feedback
    rating = Column(Float, default=0.0)  # Average rating (1-5)
    rating_count = Column(Integer, default=0)

    # Licensing
    license = Column(String(50), default="MIT")  # Skill license
    repository_url = Column(String(500), nullable=True)  # Source code repository
    documentation_url = Column(String(500), nullable=True)  # External docs

    # Approval workflow
    submitted_for_approval = Column(Boolean, default=False)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)
    rejection_reason = Column(Text, nullable=True)

    # Dependencies
    dependencies = Column(JSONColumn, nullable=True)  # List of skill IDs this depends on
    environment_vars = Column(JSONColumn, nullable=True)  # Required environment variables

    # Code/storage
    code = Column(Text, nullable=True)  # Inline code for function/script types
    file_path = Column(String(500), nullable=True)  # For skills stored in S3

    # OpenClaw-specific fields
    openclaw_source_url = Column(String(500), nullable=True)  # GitHub URL to SKILL.md
    openclaw_skill_md = Column(Text, nullable=True)  # Original SKILL.md content
    openclaw_author = Column(String(255), nullable=True)  # Original author from SKILL.md
    openclaw_metadata = Column(JSONColumn, nullable=True)  # Full parsed YAML frontmatter
    openclaw_dependencies = Column(JSONColumn, nullable=True)  # Parsed dependencies from parser

    # Security scanning fields (for Phase 43)
    safety_level = Column(String(20), default="UNKNOWN")  # SAFE, LOW_RISK, MEDIUM_RISK, HIGH_RISK, BLOCKED
    scan_status = Column(String(20), default="PENDING")  # PENDING, SCANNED, APPROVED

    # Package dependencies (for Phase 60)
    python_packages = Column(JSONColumn, nullable=True)  # Python package specs: [{"name": "pandas", "version": ">=2.0.0", "index": "pypi"}]
    npm_packages = Column(JSONColumn, nullable=True)  # npm package specs: [{"name": "axios", "version": "^1.6.0", "registry": "npm"}]
    packages_installed = Column(JSONColumn, nullable=True)  # Tracking installed packages: {"python": ["pandas"], "npm": ["axios"], "installed_at": "2026-02-19T..."}
    installation_error = Column(Text, nullable=True)  # Installation failure diagnostics

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="skills", foreign_keys=[tenant_id])
    author_tenant = relationship("Tenant", backref="published_skills", foreign_keys=[author_tenant_id])
    approver = relationship("User", foreign_keys=[approved_by])


class SkillVersion(Base):
    __table_args__ = {'extend_existing': True}  # Duplicate class
    """
    Version history for skills.
    Enables rollback and version comparison.
    """
    __tablename__ = "skill_versions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    version = Column(String, nullable=False)  # Semver version
    changelog = Column(Text, nullable=True)  # Version notes

    # Snapshot of skill at this version
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    type = Column(String, nullable=False)
    input_schema = Column(JSONColumn, nullable=False, default=dict)
    output_schema = Column(JSONColumn, nullable=True)
    config = Column(JSONColumn, nullable=False, default=dict)
    code = Column(Text, nullable=True)
    dependencies = Column(JSONColumn, nullable=True)

    # Release info
    is_stable = Column(Boolean, default=False)  # Marked as stable release
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    skill = relationship("Skill", backref="versions")
    tenant = relationship("Tenant", backref="skill_versions")


class SkillInstallation(Base):
    __table_args__ = {'extend_existing': True}  # Duplicate class
    """
    Track skill installations from marketplace.
    Links installed skill to original creator for revenue sharing.
    """
    __tablename__ = "skill_installations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    source_skill_id = Column(String, ForeignKey("skills.id", ondelete="SET NULL"), nullable=True)  # Original marketplace skill

    # Installation details
    installed_version = Column(String, nullable=False)
    is_active = Column(Boolean, default=True)  # Can be disabled without uninstalling
    config_overrides = Column(JSONColumn, nullable=True)  # Tenant-specific config overrides

    # Usage tracking
    executions = Column(Integer, default=0)
    last_executed_at = Column(DateTime(timezone=True), nullable=True)

    # Feedback
    rating = Column(Integer, nullable=True)  # User's rating of this skill
    feedback = Column(Text, nullable=True)  # User feedback text

    installed_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="installed_skills")
    skill = relationship("Skill", backref="installations", foreign_keys=[skill_id])
    source_skill = relationship("Skill", backref="marketplace_installations", foreign_keys=[source_skill_id])


class SkillRating(Base):
    """
    User ratings and reviews for marketplace skills.
    """
    __tablename__ = "skill_ratings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)

    # Rating
    rating = Column(Integer, nullable=False)  # 1-5 stars
    review = Column(Text, nullable=True)  # Optional review text

    # SaaS sync state. These columns are created by Alembic migration
    # b55b0f499509 but were previously missing from the ORM model, so any
    # query that filtered on SkillRating.synced_to_saas raised
    # AttributeError. Declaring them here keeps the mapper in sync with the
    # actual schema.
    synced_to_saas = Column(Boolean, default=False, nullable=False, server_default="0")
    synced_at = Column(DateTime(timezone=True), nullable=True)
    remote_rating_id = Column(String, nullable=True, index=True)

    # Moderation
    is_flagged = Column(Boolean, default=False)
    is_visible = Column(Boolean, default=True)

    # Helpful votes
    helpful_count = Column(Integer, default=0)
    not_helpful_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="skill_ratings")
    skill = relationship("Skill", backref="ratings")
    user = relationship("User", backref="skill_ratings")

    __table_args__ = (
        UniqueConstraint('skill_id', 'user_id', name='uq_skill_user_rating'),
    )


class AgentSkill(Base):
    __table_args__ = {'extend_existing': True}  # Duplicate class
    """Many-to-Many relationship between agents and skills"""
    __tablename__ = "agent_skills"

    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), primary_key=True)
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True)
    enabled = Column(Boolean, default=True)
    config_overrides = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    agent = relationship("AgentRegistry", backref="assigned_skills")
    skill = relationship("Skill", backref="assigned_agents")


class SkillExecution(Base):
    """
    Execution record for skill runs with ACU billing tracking.

    Container skills (cloud execution) track compute usage in ACUs.
    Docker skills (local only) do NOT incur ACU charges.

    Billing follows the same pattern as AgentExecution:
    - execution_seconds: Total compute time in seconds
    - compute_billed: Idempotent flag to prevent double-charging
    - tenant_id: Links execution to tenant for billing aggregation
    """
    __tablename__ = "skill_executions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    status = Column(String, default="pending")  # pending, running, completed, failed
    input_params = Column(JSONColumn, nullable=True)
    output_result = Column(JSONColumn, nullable=True)
    error_message = Column(Text, nullable=True)

    # ACU Billing (1 ACU = 1 second of compute)
    execution_seconds = Column(Float, default=0.0)
    cpu_count = Column(Integer, nullable=True)
    memory_mb = Column(Integer, nullable=True)
    compute_billed = Column(Boolean, default=False, nullable=False)

    # Infrastructure metadata (for debugging/audit)
    machine_id = Column(String, nullable=True)  # Cloud container ID

    # Sandbox tracking (Phase 44)
    container_id = Column(String, nullable=True)  # Docker container or Fly.io Machine ID
    safety_level = Column(String, nullable=True)  # Scanner safety level at execution time
    stdout = Column(Text, nullable=True)  # Captured stdout from container
    stderr = Column(Text, nullable=True)  # Captured stderr from container
    exit_code = Column(Integer, nullable=True)  # Container exit code (0=success)

    # Community Skills tracking (Phase 14, Migration: 20260216_community_skills)
    skill_source = Column(String, default='cloud', nullable=True)  # 'cloud' or 'community'
    security_scan_result = Column(JSONColumn, nullable=True)  # LLM security scan results
    sandbox_enabled = Column(Boolean, default=False, nullable=True)  # Docker sandbox flag

    # Audit provenance tracking (Phase 45-02, SKILL-26)
    audit_metadata = Column(JSONColumn, nullable=True)  # ShellSession-style provenance tracking

    # Legacy timing (ms for non-compute skills like API calls)
    execution_time_ms = Column(Integer, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    agent = relationship("AgentRegistry", backref="skill_executions")
    tenant = relationship("Tenant", backref="skill_executions")
    skill = relationship("Skill", backref="execution_records")


class SkillComposition(Base):
    """
    Multi-skill workflow definition.

    Composes multiple skills into executable workflows with data passing
    between steps. Enables complex multi-step agent operations.
    """
    __tablename__ = "skill_compositions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    version = Column(String, default="1.0.0")

    # Workflow configuration
    input_schema = Column(JSONColumn, nullable=True)  # Expected workflow input
    output_schema = Column(JSONColumn, nullable=True)  # Workflow output structure

    # Execution tracking
    total_executions = Column(Integer, default=0)
    successful_executions = Column(Integer, default=0)
    failed_executions = Column(Integer, default=0)

    is_public = Column(Boolean, default=False)  # Share with marketplace

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="skill_compositions")
    author = relationship("User", backref="authored_compositions")
    steps = relationship("SkillCompositionStep", backref="composition", cascade="all, delete-orphan")


class SkillCompositionStep(Base):
    """
    Individual step in a skill composition workflow.

    Defines which skill to run and how to map inputs/outputs between steps.
    Supports conditional execution, error handling, and retry logic.
    """
    __tablename__ = "skill_composition_steps"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    composition_id = Column(String, ForeignKey("skill_compositions.id", ondelete="CASCADE"), nullable=False, index=True)

    step_order = Column(Integer, nullable=False)
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)

    # Input/output mapping
    input_mapping = Column(JSONColumn, nullable=True)  # Map workflow state to skill input
    output_mapping = Column(JSONColumn, nullable=True)  # Map skill output to workflow state

    # Conditional execution
    condition = Column(JSONColumn, nullable=True)  # {"field": "status", "operator": "eq", "value": "success"}
    parallel = Column(Boolean, default=False)  # Execute in parallel with next step

    # Error handling
    continue_on_failure = Column(Boolean, default=False)
    retry_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    skill = relationship("Skill", backref="composition_steps")


class SkillCompositionExecution(Base):
    """
    Execution record for skill composition workflows.

    Tracks individual workflow runs with validation status, execution results,
    and rollback information for debugging and monitoring.
    """
    __tablename__ = "skill_composition_executions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String, nullable=False, index=True)
    agent_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, default="default")

    # Workflow definition and validation
    workflow_definition = Column(JSONColumn, nullable=False)  # List of steps as dicts
    validation_status = Column(String, default="pending")  # pending, valid, invalid

    # Execution status
    status = Column(String, default="pending")  # pending, running, completed, failed, rolled_back
    current_step = Column(String, nullable=True)
    completed_steps = Column(JSONColumn, nullable=False, default=list)  # List of step_ids

    # Execution results
    execution_results = Column(JSONColumn, nullable=True)  # Step results
    final_output = Column(JSONColumn, nullable=True)  # Final workflow output

    # Error handling
    error_message = Column(Text, nullable=True)

    # Rollback tracking
    rollback_performed = Column(Boolean, default=False)
    rollback_steps = Column(JSONColumn, nullable=True)  # List of step_ids in reverse order

    # Timing
    started_at = Column(DateTime(timezone=True), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Float, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AgentMessage(Base):
    """
    Messages passed between agents for multi-agent coordination.

    Enables agents to communicate, collaborate, and coordinate on complex tasks.
    """
    __tablename__ = "agent_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Sender/Receiver
    from_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=True, index=True)
    to_agent_id = Column(String, ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=True, index=True)
    from_user_id = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)

    # Message content
    message_type = Column(String(50), nullable=False)  # request, response, notification, status, error
    priority = Column(String(20), default="normal")  # low, normal, high, urgent
    subject = Column(String(255), nullable=True)  # Message subject
    content = Column(Text, nullable=False)  # Message body
    metadata_json = Column(JSONColumn, nullable=True)  # Additional context

    # Task context (for coordinated workflows)
    task_id = Column(String, nullable=True, index=True)  # Parent task/workflow ID
    parent_message_id = Column(String, ForeignKey("agent_messages.id", ondelete="SET NULL"), nullable=True)  # For threading
    conversation_id = Column(String, nullable=True, index=True)  # Group related messages

    # Delivery tracking
    status = Column(String(50), default="pending")  # pending, delivered, read, failed
    sent_at = Column(DateTime(timezone=True), server_default=func.now())
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(Text, nullable=True)

    # Response tracking
    correlation_id = Column(String, nullable=True, index=True)  # Link request/response
    requires_response = Column(Boolean, default=False)
    response_message_id = Column(String, nullable=True)  # ID of response message

    # TTL for temporary messages
    expires_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="agent_messages")
    from_agent = relationship("AgentRegistry", backref="sent_messages", foreign_keys=[from_agent_id])
    to_agent = relationship("AgentRegistry", backref="received_messages", foreign_keys=[to_agent_id])
    parent_message = relationship("AgentMessage", remote_side=[id], foreign_keys=[parent_message_id], backref="replies")


class SwarmTask(Base):
    """
    Tasks managed by the Swarm Orchestrator.

    Represents complex tasks that are decomposed and distributed across multiple agents.
    """
    __tablename__ = "swarm_tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Task definition
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    task_type = Column(String(50), nullable=False)  # parallel, sequential, dynamic
    priority = Column(String(20), default="normal")  # low, normal, high, urgent

    # Task decomposition
    parent_task_id = Column(String, ForeignKey("swarm_tasks.id"), nullable=True, index=True)  # For nested tasks
    root_task_id = Column(String, nullable=True, index=True)  # Top-level task

    # Status tracking
    status = Column(String(50), default="pending")  # pending, running, completed, failed, cancelled
    progress = Column(Float, default=0.0)  # 0-100
    result = Column(JSONColumn, nullable=True)  # Aggregated result from all agents

    # Agent assignments
    required_capabilities = Column(JSONColumn, nullable=True)  # Required agent capabilities
    assigned_agents = Column(JSONColumn, nullable=True)  # List of agent IDs

    # Timing
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    timeout_seconds = Column(Integer, default=300)  # Task timeout

    # Error handling
    error_message = Column(Text, nullable=True)
    failed_agent_id = Column(String, nullable=True)  # Which agent failed

    # Statistics
    total_subtasks = Column(Integer, default=0)
    completed_subtasks = Column(Integer, default=0)
    failed_subtasks = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="swarm_tasks")
    parent_task = relationship("SwarmTask", remote_side=[id], foreign_keys=[parent_task_id], backref="subtasks")


class DeepLinkAudit(Base):
    """
    Audit trail for deep link invocations.

    Records all deep link executions (agent, workflow, canvas, tool)
    with full governance tracking and attribution.
    """
    __tablename__ = "deep_link_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)
    user_id = Column(String, nullable=False, index=True)

    # Deep link details
    resource_type = Column(String, nullable=False)  # 'agent', 'workflow', 'canvas', 'tool'
    resource_id = Column(String, nullable=False)
    action = Column(String, nullable=False)
    source = Column(String, default="external")  # external_app, browser, mobile, etc.

    # Full context
    deeplink_url = Column(Text, nullable=False)
    parameters = Column(JSONColumn, nullable=True)

    # Results
    status = Column(String, default="success")  # success, failed, error
    error_message = Column(Text, nullable=True)
    governance_check_passed = Column(Boolean, nullable=True)

    # Timing
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    agent = relationship("AgentRegistry")
    execution = relationship("AgentExecution")
    tenant = relationship("Tenant")

class PushToken(Base):
    """Push notification tokens for mobile devices"""
    __tablename__ = "push_tokens"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    token = Column(String, nullable=False, unique=True, index=True)
    platform = Column(String, nullable=False)  # 'ios' or 'android'
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    user = relationship("User", back_populates="push_tokens")
    tenant = relationship("Tenant", back_populates="push_tokens")


class DesktopAction(Base):
    """Auditable actions performed by a desktop session (Satellite)"""
    __tablename__ = "desktop_actions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = Column(String, ForeignKey("desktop_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    
    action_type = Column(String(50), nullable=False)  # 'tool_execution', 'file_access', 'shell_command', etc.
    action_name = Column(String(255), nullable=False)
    metadata_json = Column(JSONColumn, nullable=True)  # Using JSON for flexibility
    
    success = Column(Boolean, default=True)
    duration_ms = Column(Integer, default=0)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    session = relationship("DesktopSession", backref="actions")
    tenant = relationship("Tenant", backref="desktop_actions")


# ========================================================================
# COLLABORATIVE CANVAS & MULTI-AGENT COORDINATION MODELS
# ========================================================================

class Canvas(Base):
    """
    Canvas for collaborative editing and presentations.

    Supports:
    - Real-time collaboration
    - Multi-user editing
    - Agent coordination
    - Component installations
    """
    __tablename__ = "canvases"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    created_by = Column(String, ForeignKey("users.id"), nullable=False)

    # Canvas details
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    canvas_type = Column(String(50), default="document")  # document, spreadsheet, email, presentation, custom

    # Content storage
    content = Column(JSONColumn, nullable=True)  # Canvas content (structure, text, etc.)
    style = Column(JSONColumn, nullable=True)  # Custom CSS/styling

    # Collaboration settings
    is_collaborative = Column(Boolean, default=True)
    is_public = Column(Boolean, default=False)  # Shareable via public link
    share_token = Column(String(255), unique=True, nullable=True)  # For public sharing

    # Status
    status = Column(String(20), default="active")  # active, archived, deleted

    # Mini-app linkage — set on instance canvases hydrated from a MiniApp
    # blueprint. Null for ordinary canvases. (Mini-app state store = CanvasState;
    # controller = CanvasLogic; view = this Canvas.)
    mini_app_id = Column(String, ForeignKey("mini_apps.id"), nullable=True, index=True)

    # Goal-run linkage (docs/architecture/GOAL_RUN_ORCHESTRATION.md §3.1):
    # set when this canvas is produced as a step of a role agent's GoalRun,
    # so a goal's touch points group as one unit. Null for ordinary
    # canvases. Logical FK (no constraint) — sqlite-safe ALTER; ordinary
    # canvas flows never set these (additive).
    goal_run_id = Column(String, nullable=True, index=True)
    goal_run_step_id = Column(String, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_edited_by = Column(String, ForeignKey("users.id"), nullable=True)
    last_edited_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="canvases")
    workspace = relationship("Workspace", backref="canvases")
    creator = relationship("User", foreign_keys=[created_by], backref="created_canvases")
    editor = relationship("User", foreign_keys=[last_edited_by])
    installations = relationship("ComponentInstallation", back_populates="canvas", cascade="all, delete-orphan")
    agent_presence = relationship("AgentCanvasPresence", back_populates="canvas", cascade="all, delete-orphan")
    handoffs = relationship("AgentHandoff", back_populates="canvas", cascade="all, delete-orphan")
    audit_records = relationship("CanvasAudit", back_populates="canvas", cascade="all, delete-orphan")


class CanvasAudit(Base):
    """
    Audit trail for canvas actions and interactions.

    Tracks all canvas-related events including:
    - Form submissions
    - Canvas closes
    - User interactions
    - Artifact modifications
    - Agent actions

    Used for episodic memory context retrieval during agent decision-making.
    """
    __tablename__ = 'canvas_audit'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String(255), ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(255), ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True, index=True)  # Link to chat session for episodic memory

    # Action details
    action_type = Column(String(100), nullable=False, index=True)  # "form_submit", "canvas_close", "artifact_modify", etc.
    user_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True)

    # Episode linkage for episodic memory context retrieval
    episode_id = Column(String(255), ForeignKey("agent_episodes.id", ondelete="SET NULL"), nullable=True, index=True)

    # Canvas type — denormalized from details_json for query efficiency.
    # 15+ filter sites across the codebase scope queries by canvas type
    # (CanvasAudit.canvas_type == "sheets" etc.). Keeping it as a real
    # indexed column lets those filters work natively; details_json holds
    # the rest of the per-action payload.
    canvas_type = Column(String(100), nullable=True, index=True)

    # Action details (JSON for flexibility)
    details_json = Column(JSONColumn, nullable=True)  # Action-specific data

    # Timestamps
    # µs python-side default: server_default func.now() is SECOND-precision
    # (SQLite CURRENT_TIMESTAMP), so same-second audit actions (delete then
    # restore, observed live) tied on created_at and the uuid tiebreak made
    # the newest action lose — deletes 'came back'. Microseconds make
    # strict recency deterministic.
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
                         server_default=func.now(), index=True)

    # Relationships
    canvas = relationship("Canvas", back_populates="audit_records")
    session = relationship("ChatSession", foreign_keys=[session_id])

    __table_args__ = (
        Index('idx_canvas_audit_canvas_id', 'canvas_id'),
        Index('idx_canvas_audit_action_type', 'action_type'),
        Index('idx_canvas_audit_canvas_type', 'canvas_type'),
        Index('idx_canvas_audit_created_at', 'created_at'),
        Index('idx_canvas_audit_session_id', 'session_id'),
    )

    def __repr__(self):
        return f"<CanvasAudit(id={self.id}, canvas_id={self.canvas_id}, action_type={self.action_type})>"


class BrowserSession(Base):
    """
    Browser session tracking for browser automation.

    Records all browser sessions created by agents with full audit trail.
    """
    __tablename__ = "browser_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = Column(String, nullable=False, unique=True, index=True)  # External session ID
    workspace_id = Column(String, nullable=True, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)
    user_id = Column(String, nullable=False, index=True)
    browser_type = Column(String, server_default="chromium", nullable=True)
    headless = Column(Boolean, server_default="1", nullable=True)
    status = Column(String, server_default="active", nullable=True)
    current_url = Column(Text, nullable=True)
    page_title = Column(Text, nullable=True)
    metadata_json = Column(JSONColumn, nullable=True)
    governance_check_passed = Column(Boolean, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    closed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    agent = relationship("AgentRegistry", foreign_keys=[agent_id])
    agent_execution = relationship("AgentExecution", foreign_keys=[agent_execution_id])

class BrowserAudit(Base):
    """
    Browser Operations Audit Log

    Tracks all browser automation operations (navigate, click, fill form, screenshot, extract text, execute script)
    for governance and compliance. All browser actions by agents create audit entries.
    """
    __tablename__ = "browser_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())  # Alias for timestamp

    # Agent context
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(String, nullable=True, index=True)  # Link to BrowserSession

    # Action details
    action = Column(String(100), nullable=False, index=True)  # navigate, click, fill_form, screenshot, etc.
    action_type = Column(String(100), nullable=True, index=True)  # Alias for action
    # Action target — denormalized from action_params/details for query & display.
    # Used by browser_routes.py API response (a.action_target) and ~10 test
    # assertion sites. Mirrors the canvas_type pattern on CanvasAudit: a
    # primary display dimension that should not be hidden inside JSON.
    action_target = Column(Text, nullable=True)
    endpoint = Column(String(200), nullable=False)

    # Request/Response tracking
    request_params = Column(JSONColumn, nullable=True)  # Input parameters
    action_params = Column(JSONColumn, nullable=True)  # Alias for request_params
    response_summary = Column(JSONColumn, nullable=True)  # Output summary
    result_summary = Column(Text, nullable=True)  # Human-readable result
    result_data = Column(JSONColumn, nullable=True)  # Structured result data

    # Status and governance
    status_code = Column(Integer, nullable=True)  # HTTP-like status code
    success = Column(Boolean, default=True, index=True)
    error_message = Column(Text, nullable=True)

    # Governance metadata
    maturity_level = Column(String(50), nullable=True)  # INTERN, SUPERVISED, AUTONOMOUS
    governance_allowed = Column(Boolean, default=True)
    governance_reason = Column(Text, nullable=True)
    governance_check_passed = Column(Boolean, nullable=True)  # Whether governance check passed

    # Browser-specific metadata
    browser_type = Column(String(50), nullable=True)  # chromium, firefox, webkit
    headless = Column(Boolean, nullable=True)
    current_url = Column(Text, nullable=True)  # URL after action
    page_title = Column(Text, nullable=True)  # Page title after action
    duration_ms = Column(Integer, nullable=True)  # Operation duration in milliseconds

    # Metadata
    metadata_json = Column(JSONColumn, default={})

    # Two-tier confidence provenance (P3c/W2) — records the match-confidence
    # tier that gated this operation (internal self-assessment vs oracle
    # re-derivation), so INTERNAL_HIGH never reads as externally verified.
    match_level = Column(String(24), nullable=True, index=True)
    match_confidence_provenance = Column(String(16), nullable=True, index=True)
    match_confidence_score = Column(Float, nullable=True)
    external_validated_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index('idx_browser_audit_action_target', 'action_target'),
    )

    # Relationships
    agent = relationship("AgentRegistry", foreign_keys=[agent_id])
    agent_execution = relationship("AgentExecution", foreign_keys=[agent_execution_id])
    user = relationship("User", foreign_keys=[user_id])


class SelfConsistencyVote(Base):
    """Self-consistency voter audit log (Phase 2 hallucination mitigation).

    Tracks every invocation of ``SelfConsistencyVoter.vote_with_consensus``
    (one row per vote). Parallel to ``BrowserAudit`` from the
    match-confidence layer — both audit pre-action certainty decisions.

    Shadow mode (``ATOM_SELF_CONSISTENCY_FORCE_PROPOSAL=false``, default):
    rows are written regardless of agreement level so operators can
    observe agreement rates before flipping the gate. Force-proposal mode:
    partial/ambiguous outcomes route to ``ProposalService`` and the
    resulting proposal ID is recorded here.

    See ``docs/architecture/SELF_CONSISTENCY_VOTER.md``.
    """

    __tablename__ = "self_consistency_votes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    workspace_id = Column(String, nullable=True, index=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Agent / governance context
    agent_id = Column(
        String,
        ForeignKey("agent_registry.id"),
        nullable=True,
        index=True,
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)

    # Vote input fingerprint (prompt + target response model)
    prompt_hash = Column(String(length=64), nullable=True, index=True)
    response_model_name = Column(String(length=200), nullable=True)

    # Vote outcome (mirrors VoteResult fields)
    sample_count = Column(Integer, nullable=False)
    valid_count = Column(Integer, nullable=False)
    winner_count = Column(Integer, nullable=False)
    distinct_hashes = Column(Integer, nullable=False)
    agreement_ratio = Column(Float, nullable=False)
    level = Column(String(length=16), nullable=False, index=True)  # high/partial/ambiguous
    winner_hash = Column(String(length=64), nullable=True, index=True)
    # Algorithm that produced winner_hash: "jcs-sha256" (RFC 8785, current)
    # or NULL = legacy "sha256-sortkeys" (json.dumps sort_keys). Hashes from
    # different algorithms are NOT comparable — version, don't migrate: old
    # rows stay valid for dedup within legacy rows only.
    hash_algo = Column(String(length=16), nullable=True)
    temperatures = Column(JSONColumn, nullable=True)  # list[float]

    # Gating outcome
    gated = Column(Boolean, default=False, index=True)  # True if routed to ProposalService
    proposal_id = Column(String, nullable=True, index=True)  # soft ref, no FK

    # Error capture (best-effort — populated when valid_count == 0)
    error_message = Column(Text, nullable=True)

    # Extensibility
    metadata_json = Column(JSONColumn, default={})

    __table_args__ = (
        Index("idx_scv_agent_created", "agent_id", "created_at"),
        Index("idx_scv_level_created", "level", "created_at"),
    )

    # Relationships
    agent = relationship("AgentRegistry", foreign_keys=[agent_id])
    user = relationship("User", foreign_keys=[user_id])


class RunSandbox(Base):
    """Execution Sandbox Layer — per-run policy snapshot (Round 43, Phase A).

    One row per ``AgentExecution``. Stores the ``SandboxPolicy`` issued at
    run start. Frozen semantics: once written, the row is immutable (the
    policy is a snapshot of the tier at issuance time, not a live view).

    Parallel to the match-confidence and self-consistency audit tables but
    serves a different purpose: this is the *reference* row that
    ``SandboxViolation`` rows FK into. Without this row, an in-flight audit
    of "what was the policy when this violation happened?" is impossible.

    See ``docs/architecture/SANDBOX_LAYER.md``.
    """

    __tablename__ = "run_sandboxes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    workspace_id = Column(String, nullable=True, index=True)

    # The run this policy governs. Soft FK to AgentExecution.id (we don't
    # hard-FK because AgentExecution.id may be a string from a different
    # DB in the hybrid SQLite/PostgreSQL Personal setup).
    run_id = Column(String, nullable=False, index=True)
    agent_id = Column(
        String,
        ForeignKey("agent_registry.id"),
        nullable=True,
        index=True,
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)

    # Tier captured at issuance — later tier changes don't retroactively
    # widen scope of an in-flight run.
    tier_at_issuance = Column(String(length=32), nullable=False)

    issued_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Policy snapshot (mirror of SandboxPolicy frozen dataclass)
    fs_roots = Column(JSONColumn, nullable=True)              # list[str]
    fs_write_roots = Column(JSONColumn, nullable=True)         # list[str]
    tool_whitelist = Column(JSONColumn, nullable=True)         # list[str]
    egress_hosts = Column(JSONColumn, nullable=True)           # list[str]
    max_bytes_written = Column(Integer, nullable=True)
    max_exec_seconds = Column(Integer, nullable=True)
    max_tool_calls = Column(Integer, nullable=True)
    max_cost_usd = Column(Float, nullable=True)
    tripwire_actions = Column(JSONColumn, nullable=True)       # list[str]
    policy_version = Column(String(length=32), nullable=True)

    # Extensibility
    metadata_json = Column(JSONColumn, default={})

    __table_args__ = (
        Index("idx_rs_run_id", "run_id"),
        Index("idx_rs_agent_issued", "agent_id", "issued_at"),
    )

    # Relationships
    agent = relationship("AgentRegistry", foreign_keys=[agent_id])
    user = relationship("User", foreign_keys=[user_id])


class SandboxViolation(Base):
    """Execution Sandbox Layer — audit row per non-allowed policy evaluation.

    One row per ``PolicyIssuer.check()`` call that produced RESTRICTED or
    BLOCKED. Allowed evaluations are NOT audited here (they're the common
    case; auditing them would drown the signal).

    Parallel to ``BrowserAudit`` and ``SelfConsistencyVote`` — same shape,
    different domain. ``phase`` discriminates which sandbox phase produced
    the row (A=whitelist, B=fs_path, C=tripwire/cap, D=egress_host,
    E=provenance).

    See ``docs/architecture/SANDBOX_LAYER.md``.
    """

    __tablename__ = "sandbox_violations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    workspace_id = Column(String, nullable=True, index=True)

    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    agent_id = Column(
        String,
        ForeignKey("agent_registry.id"),
        nullable=True,
        index=True,
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)

    # Soft FK to RunSandbox.id and to AgentExecution.id
    policy_id = Column(String, nullable=True, index=True)
    run_id = Column(String, nullable=True, index=True)

    # What happened
    phase = Column(String(length=4), nullable=False, index=True)  # A/B/C/D/E
    decision = Column(String(length=16), nullable=False, index=True)  # allowed/restricted/blocked
    tool_name = Column(String(length=200), nullable=False, index=True)
    violation_type = Column(String(length=64), nullable=True, index=True)
    violation_detail = Column(Text, nullable=True)

    # Correlation hash of redacted args (the args themselves are NOT stored)
    args_hash = Column(String(length=64), nullable=True, index=True)

    # Enforcement state
    enforced = Column(Boolean, default=False, index=True)  # True if call was actually blocked
    killrun_triggered = Column(Boolean, default=False, index=True)  # True if tripwire fired KillRun

    # Extensibility
    metadata_json = Column(JSONColumn, default={})

    __table_args__ = (
        Index("idx_sv_phase_decision", "phase", "decision"),
        Index("idx_sv_run_timestamp", "run_id", "timestamp"),
        Index("idx_sv_agent_created", "agent_id", "created_at"),
        Index("idx_sv_violation_type_created", "violation_type", "created_at"),
    )

    # Relationships
    agent = relationship("AgentRegistry", foreign_keys=[agent_id])
    user = relationship("User", foreign_keys=[user_id])


#
#     id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
#     workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False, index=True)
#     agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
#     session_id = Column(String, nullable=True, index=True) # Logical link to chat session
#
#     name = Column(String, nullable=False)
#     type = Column(String, nullable=False) # 'code', 'markdown', etc.
#     content = Column(Text, nullable=False)
#     metadata_json = Column(JSONColumn, default={})
#
#     version = Column(Integer, default=1)
#     is_locked = Column(Boolean, default=False)
#     locked_by_user_id = Column(String, ForeignKey("users.id"), nullable=True)
#     author_id = Column(String, ForeignKey("users.id"), nullable=True)
#     
#     created_at = Column(DateTime(timezone=True), server_default=func.now())
#     updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())
#
#     # Relationships
#     author = relationship("User", foreign_keys=[author_id])
#     locked_by = relationship("User", foreign_keys=[locked_by_user_id])
#     workspace = relationship("Workspace")

class ArtifactVersion(Base):
    """
    Immutable snapshots of artifact states for time-travel/versioning.
    """
    __tablename__ = "artifact_versions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    artifact_id = Column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    
    content = Column(Text, nullable=False)
    metadata_json = Column(JSONColumn, default={})
    
    author_id = Column(String, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    artifact = relationship("Artifact", backref="versions")
    author = relationship("User")

class DeviceNode(Base):
    """
    Registry of compute nodes (Desktop, Mobile, Cloud) available for orchestration.
    Backported from Atom SaaS for standard device targeting.
    """
    __tablename__ = "device_nodes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False, index=True)

    # Node Identity
    name = Column(String, nullable=False)
    device_id = Column(String, nullable=False, index=True) # Unique hardware/client ID
    node_type = Column(String, nullable=False) # desktop_windows, desktop_mac, mobile_ios, etc.

    # Connectivity
    status = Column(String, default="offline") # online, offline, busy
    last_seen = Column(DateTime(timezone=True), server_default=func.now())

    # Capabilities (JSON list of strings)
    capabilities = Column(JSONColumn, default=[]) # e.g. ["browser", "terminal", "file_system"]
    capabilities_detailed = Column(JSONColumn, nullable=True)  # Detailed capability info

    # Platform information
    platform = Column(String, nullable=True)  # darwin, windows, linux
    platform_version = Column(String, nullable=True)
    architecture = Column(String, nullable=True)  # x86_64, arm64, etc.

    # Version information
    tauri_version = Column(String, nullable=True)
    app_version = Column(String, nullable=True)
    version = Column(String, nullable=True)  # Legacy, keep for compatibility

    # Hardware information
    hardware_info = Column(JSONColumn, nullable=True)  # CPU, RAM, GPU, etc.

    # Metadata
    metadata_json = Column(JSONColumn, default={})

    # App type (desktop, mobile, menubar)
    app_type = Column(String, default="desktop")

    # Last command execution timestamp (for menu bar)
    last_command_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    workspace = relationship("Workspace", backref="device_nodes")
    user = relationship("User", backref="devices")


class DeviceAudit(Base):
    """
    Device Operations Audit Log
    Tracks all device operations (camera, screen recording, location, notifications) for governance and compliance.
    """
    __tablename__ = "device_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())  # Alias for timestamp, used by device_tool.py

    # Agent context
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    device_node_id = Column(String, nullable=True, index=True)

    # Action details
    action = Column(String(100), nullable=False, index=True)  # camera_snap, screen_record, get_location, etc.
    action_type = Column(String(100), nullable=True, index=True)  # Alias for action, used by device_tool.py
    endpoint = Column(String(200), nullable=False)

    # Request/Response tracking
    request_params = Column(JSONColumn, nullable=True)  # Input parameters
    action_params = Column(JSONColumn, nullable=True)  # Alias for request_params, used by device_tool.py
    response_summary = Column(JSONColumn, nullable=True)  # Output summary
    result_summary = Column(Text, nullable=True)  # Alias for response_summary text
    result_data = Column(JSONColumn, nullable=True)  # Structured result data

    # Status and governance
    status_code = Column(Integer, nullable=True)  # HTTP-like status code
    success = Column(Boolean, default=True, index=True)
    error_message = Column(Text, nullable=True)

    # Governance metadata
    maturity_level = Column(String(50), nullable=True)  # INTERN, SUPERVISED, AUTONOMOUS
    governance_allowed = Column(Boolean, default=True)
    governance_reason = Column(Text, nullable=True)

    # Device-specific metadata
    session_id = Column(String, nullable=True, index=True)  # Link to DeviceSession
    device_type = Column(String(50), nullable=True)  # mobile, desktop, etc.
    file_path = Column(String(500), nullable=True)  # For camera/screen recording outputs
    duration_ms = Column(Integer, nullable=True)  # Operation duration in milliseconds
    governance_check_passed = Column(Boolean, nullable=True)  # Whether governance check passed

    # Metadata
    metadata_json = Column(JSONColumn, default={})


class DeviceSession(Base):
    """
    Device Operation Session
    Tracks active device operation sessions (screen recording, etc.) for lifecycle management.
    """
    __tablename__ = "device_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Session identifiers
    session_id = Column(String, unique=True, nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    device_node_id = Column(String, nullable=False, index=True)

    # Agent context
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)

    # Governance tracking
    governance_check_passed = Column(Boolean, nullable=True)  # Whether governance check passed

    # Session details
    session_type = Column(String(50), nullable=False, index=True)  # screen_record, camera_stream, etc.
    status = Column(String(50), default="active", index=True)  # active, stopped, error

    # Configuration
    configuration = Column(JSONColumn, nullable=True)  # Session configuration (resolution, etc.)
    capabilities = Column(JSONColumn, nullable=True)  # Device capabilities for this session

    # Timestamps
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    stopped_at = Column(DateTime(timezone=True), nullable=True)
    last_activity = Column(DateTime(timezone=True), server_default=func.now())

    # Output tracking
    output_files = Column(JSONColumn, default=[])  # List of generated file paths
    total_duration_seconds = Column(Integer, nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, default={})


class MenuBarAudit(Base):
    """
    Menu Bar Operations Audit Log
    Tracks all menu bar companion app operations for governance and compliance.
    """
    __tablename__ = "menu_bar_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Agent context
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    agent_execution_id = Column(String, ForeignKey("agent_executions.id"), nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    device_id = Column(String, nullable=True, index=True) # Hardware/client ID

    # Action details
    action = Column(String(100), nullable=False, index=True)  # login, quick_chat, get_agents, etc.
    endpoint = Column(String(200), nullable=False)

    # Request/Response tracking
    request_params = Column(JSONColumn, nullable=True)  # Input parameters
    response_summary = Column(JSONColumn, nullable=True)  # Output summary

    # Results
    success = Column(Boolean, nullable=False, default=False, index=True)
    error_message = Column(Text, nullable=True)

    # Agent maturity at time of action (if agent involved)
    agent_maturity = Column(String(50), nullable=True, index=True)
    governance_check_passed = Column(Boolean, nullable=True, index=True)

    # Request context
    request_id = Column(String, nullable=True, index=True)
    ip_address = Column(String, nullable=True)
    platform = Column(String(50), nullable=True)  # darwin, windows, linux

    # Relationships
    agent = relationship("AgentRegistry")
    execution = relationship("AgentExecution")
    user = relationship("User")


class CanvasComponent(Base):
    __table_args__ = {'extend_existing': True}  # Duplicate class
    """
    Reusable components for canvas marketplace.

    Supports:
    - Public marketplace components
    - Tenant-specific components
    - Version tracking
    - Dependency management
    - Pricing and licensing
    """
    __tablename__ = "canvas_components"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)  # NULL = public marketplace
    author_id = Column(String, ForeignKey("users.id"), nullable=False)

    # Component details
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(50), nullable=False)  # 'chart', 'table', 'form', 'widget', 'media', 'layout', etc.
    tags = Column(JSONColumn, nullable=True)  # Tags for better discoverability

    # Component definition
    component_type = Column(String(50), nullable=False)  # 'html', 'react', 'vue', 'custom'
    code = Column(Text, nullable=False)  # HTML/CSS/JS or React component code
    config_schema = Column(JSONColumn, nullable=True)  # JSON schema for component props
    preview_url = Column(String(500), nullable=True)  # Screenshot or preview URL
    thumbnail_url = Column(String(500), nullable=True)
    demo_url = Column(String(500), nullable=True)  # Live demo URL

    # Marketplace metadata
    version = Column(String(20), default="1.0.0")
    is_public = Column(Boolean, default=False)
    is_approved = Column(Boolean, default=False)  # For public marketplace components
    is_featured = Column(Boolean, default=False)  # Featured in marketplace
    license = Column(String(50), default="MIT")  # Component license (MIT, Apache-2.0, etc.)

    # Pricing (for paid components)
    price = Column(Float, default=0.0)  # Price in USD (0 = free)
    currency = Column(String(3), default="USD")
    revenue_share = Column(Float, default=0.7)  # Author revenue share (70%)

    # Usage stats
    installs = Column(Integer, default=0)
    downloads = Column(Integer, default=0)  # Download count (includes previews)
    views = Column(Integer, default=0)  # Page views
    rating = Column(Float, default=0.0)
    rating_count = Column(Integer, default=0)

    # Dependencies
    dependencies = Column(JSONColumn, nullable=True)  # NPM packages or CDN links
    css_dependencies = Column(JSONColumn, nullable=True)

    # Canvas-Skill Integration
    required_skill_id = Column(String, ForeignKey("skills.id", ondelete="SET NULL"), nullable=True, index=True)  # Skill that component requires
    skill_version = Column(String(50), nullable=True)  # Version of skill component was designed for
    auto_install_skill = Column(Boolean, nullable=False, default=True, server_default="true")  # Auto-install skill on component install

    # Approval workflow
    submitted_for_approval = Column(Boolean, default=False)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)
    rejection_reason = Column(Text, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="canvas_components")
    author = relationship("User", backref="published_components", foreign_keys=[author_id])
    approver = relationship("User", backref="approved_components", foreign_keys=[approved_by])
    installations = relationship("ComponentInstallation", back_populates="component", cascade="all, delete-orphan")
    required_skill = relationship("Skill", foreign_keys=[required_skill_id])


class ComponentInstallation(Base):
    """
    Component installations on canvases.

    Tracks which components are installed on which canvases
    with instance-specific configuration.
    """
    __tablename__ = "component_installations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    component_id = Column(String, ForeignKey("canvas_components.id", ondelete="CASCADE"), nullable=False, index=True)

    # Instance configuration
    config = Column(JSONColumn, nullable=True)  # Component props for this instance
    position = Column(JSONColumn, nullable=True)  # { x, y, width, height }
    z_index = Column(Integer, default=0)

    # Timestamps
    installed_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant")
    canvas = relationship("Canvas", back_populates="installations")
    component = relationship("CanvasComponent", back_populates="installations")


class AgentTemplate(Base):
    """
    Publishable unit of an Agent for the Marketplace, capturing its capabilities, 
    Canvas UI dependencies, and anonymized experience memory.
    """
    __tablename__ = "agent_templates"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True
    )  # NULL for public
    author_id = Column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Core details
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String, nullable=True)
    version = Column(String, default="1.0.0")
    price = Column(Float, default=0.0)

    # The actual contents (SERVER-ONLY manifest — installed agents reference
    # the template and resolve this at execution time via
    # core.marketplace_runtime)
    configuration = Column(JSONColumn, default={})  # system prompts, constraints
    capabilities = Column(JSONColumn, default=list)  # list of skill IDs
    canvas_ui_schemas = Column(JSONColumn, default=list)  # UI schemas (safe to expose)
    anonymized_memory_bundle = Column(JSONColumn, default={})  # scrubbed heuristics & operation graphs (SERVER-ONLY)

    # Buyer-tunable surface: keys of `configuration` publishers expose for
    # per-installation override.
    tunable_keys = Column(JSONColumn, default=list)

    # Execution guardrails enforced at runtime by core.marketplace_runtime:
    # {"allowed_tools": [..] | None, "blocked_tools": [..],
    #  "max_session_minutes": int | None}
    permission_profile = Column(JSONColumn, default={})

    # Platform-computed goal-run track record at publish time (2026-09-12,
    # docs/architecture/AGENT_MARKETPLACE_GOAL_RUNS.md): runs/steps/
    # interventions counted from GoalRun rows by the packaging service —
    # verified credibility, never publisher-authored claims.
    verified_record = Column(JSONColumn, nullable=True)

    # Marketplace metadata
    is_public = Column(Boolean, default=False)
    is_approved = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)  # kill switch
    approved_by = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    rating = Column(Float, default=0.0)
    rating_count = Column(Integer, default=0)
    installs = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="agent_templates", foreign_keys=[tenant_id])
    author = relationship("User", foreign_keys=[author_id])


class AgentInstallation(Base):
    """Tracks installation of an AgentTemplate into a new tenant"""

    __tablename__ = "agent_installations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    template_id = Column(
        String, ForeignKey("agent_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    instantiated_agent_id = Column(
        String, ForeignKey("agent_registry.id", ondelete="SET NULL"), nullable=True
    )

    installed_version = Column(String, nullable=False)
    is_active = Column(Boolean, default=True)

    # Buyer overrides for template.tunable_keys (validated at install/update)
    tuning_overrides = Column(JSONColumn, default={})
    # Version the installation was last synced to (update propagation)
    last_synced_version = Column(String, nullable=True)

    installed_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="agent_installations")
    template = relationship("AgentTemplate", backref="installations")


class SpecialistDomain(Base):
    """
    Capability domains for fine-grained governance.
    """
    __tablename__ = "specialist_domains"

    id = Column(String(50), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String(50), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # Domain identification
    domain_name = Column(String(100), nullable=False, index=True)
    domain_slug = Column(String(100), nullable=False, unique=True, index=True)

    # Domain inheritance
    parent_domain_id = Column(
        String(50), ForeignKey("specialist_domains.id", ondelete="SET NULL"), nullable=True
    )

    # Domain metadata
    description = Column(Text, nullable=True)
    risk_factor = Column(Float, default=1.0)

    # Graduation thresholds
    student_threshold = Column(Float, nullable=True)
    intern_threshold = Column(Float, nullable=True)
    supervised_threshold = Column(Float, nullable=True)

    # Status flags
    is_system_domain = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    # Marketplace fields
    is_public = Column(Boolean, default=False, nullable=False, index=True)
    is_approved = Column(Boolean, default=False, nullable=False)
    price_usd = Column(Float, default=0.0, nullable=True)
    license_type = Column(String(50), default="MIT", nullable=True)
    tags = Column(JSONColumn, default=list, nullable=True)
    install_count = Column(Integer, default=0, nullable=False)
    rating_average = Column(Float, default=0.0, nullable=True)
    rating_count = Column(Integer, default=0, nullable=True)
    category = Column(String(50), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="specialist_domains")
    parent_domain = relationship("SpecialistDomain", remote_side=[id], backref="child_domains")



class MarketplaceInstance(Base):
    """
    Self-hosted instance registration with Atom SaaS.
    Stores the unique instance ID and status for analytics reporting.
    """
    __tablename__ = "marketplace_instance"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    saas_instance_id = Column(String, unique=True, nullable=False)
    registration_token = Column(String, nullable=True)
    status = Column(String, default="active")
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MarketplaceUsage(Base):
    """
    Local usage tracking for marketplace items.

    Used to aggregate usage (executions, success/failure) locally before
    periodically pushing to the SaaS analytics ingestion layer.
    """
    __tablename__ = "marketplace_usage_local"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Target item
    item_type = Column(String(50), nullable=False, index=True)  # skill, agent, canvas, domain
    item_id = Column(String, nullable=False, index=True)

    # Usage metrics
    execution_count = Column(Integer, default=0)
    success_count = Column(Integer, default=0)
    total_duration_ms = Column(Float, default=0.0)

    # Period tracking
    last_reported_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("item_type", "item_id", name="uq_local_usage_item"),
    )


class MarketplaceRating(Base):
    """
    User ratings and reviews for marketplace components.

    Tracks individual ratings with reviews for transparency.
    """
    __tablename__ = "marketplace_ratings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    component_id = Column(String, ForeignKey("canvas_components.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Rating
    rating = Column(Integer, nullable=False)  # 1-5 stars
    review = Column(Text, nullable=True)  # Optional review text

    # Moderation
    is_flagged = Column(Boolean, default=False)  # Flagged for review
    is_visible = Column(Boolean, default=True)  # Hidden if inappropriate

    # Helpful votes
    helpful_count = Column(Integer, default=0)
    not_helpful_count = Column(Integer, default=0)

    # Response from author
    author_response = Column(Text, nullable=True)
    author_response_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="marketplace_ratings")
    component = relationship("CanvasComponent", backref="ratings")
    user = relationship("User", backref="marketplace_ratings")

    __table_args__ = (
        UniqueConstraint('component_id', 'user_id', name='uq_component_user_rating'),
    )


class CanvasTemplate(Base):
    """
    User-generated canvas templates.

    Supports:
    - Template marketplace
    - Template versioning
    - Template categories
    """
    __tablename__ = "canvas_templates"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)  # NULL = public template
    author_id = Column(String, ForeignKey("users.id"), nullable=False)

    # Template details
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(50), nullable=True)

    # Template snapshot
    canvas_snapshot = Column(JSONColumn, nullable=False)  # Full canvas state
    component_installations = Column(JSONColumn, nullable=True)  # List of installed components
    styles = Column(JSONColumn, nullable=True)  # Custom CSS

    # Metadata
    is_public = Column(Boolean, default=False)
    thumbnail_url = Column(String(500), nullable=True)

    # Usage stats
    usage_count = Column(Integer, default=0)
    rating = Column(Float, default=0.0)
    rating_count = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="canvas_templates")
    author = relationship("User", backref="published_templates")


# ========================================================================
# MINI-APPS (stateful, resumable canvas-UI apps on Firecracker microVMs)
#
# MVC model:
#   * View       = Canvas (instance canvas hydrated from a MiniApp blueprint)
#   * Controller = CanvasLogic (sandboxed one-shot per invocation; state
#                  round-tripped via CanvasState; storage ops host-mediated)
#   * Model      = MiniApp manifest
#
# Instance state lives in a dedicated CanvasState row (one per instance
# canvas, versioned, latest-wins) — NOT the CanvasAudit trail (which stays
# the audit/history log).
# ========================================================================


class CanvasState(Base):
    """Versioned instance-state store for a mini-app canvas (state store).

    One row per canvas (``canvas_id`` is unique). ``state`` is the app's
    current persisted state; ``version`` is a monotonic counter bumped on
    every committed run so the frontend can render "latest wins" and detect
    concurrent-edit conflicts. This is deliberately separate from
    ``CanvasAudit`` (which remains the append-only audit/history trail).
    """

    __tablename__ = "canvas_states"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(
        String, ForeignKey("canvases.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True,
    )
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by = Column(String, ForeignKey("users.id"), nullable=True)

    state = Column(JSONColumn, nullable=False, default={})
    version = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CanvasRecord(Base):
    """Structured record store for a mini-app instance canvas (host-mediated).

    The app's append-friendly, series-scoped database. ``series`` is a
    logical, app-defined namespace (e.g. ``chart_data``); ``seq`` is a
    monotonic counter per (canvas, series) giving append order (latest = max
    seq). ``data`` is the app-defined JSON row payload. Records are CRUD-able
    from the microVM via ``record_ops`` (host-validated, mirroring
    ``storage_ops``), from agents via ``mini_app_db_*`` actions, and from
    integrations/workflows via the instance record API routes. Every row is
    scoped by ``canvas_id`` (+ ``tenant_id``); the host derives those from the
    canvas row, never from op payloads — cross-instance access is structurally
    impossible.
    """

    __tablename__ = "canvas_records"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    app_id = Column(String, ForeignKey("mini_apps.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by = Column(String, ForeignKey("users.id"), nullable=True)

    series = Column(String(200), nullable=False, index=True)  # app-defined namespace
    seq = Column(Integer, nullable=False, default=0)  # monotonic per (canvas, series)
    data = Column(JSONColumn, nullable=False, default={})  # app-defined row payload

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # Primary query path: ordered scan of one series on one instance.
        Index("ix_canvas_records_canvas_series_seq", "canvas_id", "series", "seq"),
    )


class MiniAppAsset(Base):
    """File/object attached to an instance canvas (host-mediated storage).

    The guest microVM has no host filesystem — ALL file/blob I/O from app
    logic flows through host-mediated ``storage_ops`` and lands here (a row)
    plus in the configured ``MiniAppStorage`` backend (local FS or S3/R2).
    ``key`` is the logical, app-visible name (e.g. ``data.xlsx``); ``uri``
    is the physical location (``s3://bucket/...`` or a local path).
    """

    __tablename__ = "mini_app_assets"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    key = Column(String(500), nullable=False)  # logical, app-visible name
    storage_key = Column(String(500), nullable=True)  # immutable generation; NULL for legacy rows
    uri = Column(String(1000), nullable=False)  # s3://bucket/... or local path
    content_type = Column(String(100), nullable=True)
    size = Column(Integer, default=0)
    created_by = Column(String, ForeignKey("users.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # A logical key is unique per instance canvas.
        UniqueConstraint("canvas_id", "key", name="uq_mini_app_assets_canvas_key"),
    )


class MiniApp(Base):
    """Mini-app definition (the Model in the MVC triad).

    ``manifest`` carries:
    ``{declared_scopes: [...], skills: [...], mcp_servers: [...],
       entrypoint: "logic", dependencies: ["pandas==2.2"],
       base_image: "python:3.11-slim", assets: [key,...],
       storage: {enabled, backend, max_bytes_per_object},
       initial_state: {...},
       blueprint: {content, style, logic_source, component_installations}}``

    Publishing snapshots the source canvas (blueprint_canvas_id) into
    ``manifest["blueprint"]`` (copy-on-install). ``runtime_image`` records the
    ext4 rootfs path for the app's microVM (None → base template rootfs).
    """

    __tablename__ = "mini_apps"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)
    created_by = Column(String, ForeignKey("users.id"), nullable=False)

    # Core details
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    version = Column(String(32), default="1.0.0")

    # Manifest + runtime
    manifest = Column(JSONColumn, nullable=False, default={})
    runtime_image = Column(String(500), nullable=True)  # ext4 rootfs path
    runtime_version = Column(Integer, default=0)  # bumped on dependency change

    # Source + lifecycle
    blueprint_canvas_id = Column(String, ForeignKey("canvases.id"), nullable=True)
    status = Column(String(20), default="draft")  # draft|published|archived
    is_public = Column(Boolean, default=False)
    is_approved = Column(Boolean, default=False)  # admin review gate for public install
    share_token = Column(String(255), unique=True, nullable=True)
    credential_metadata = Column(JSONColumn, nullable=True)  # P0 convention

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MiniAppInstallation(Base):
    """Tracks which app version an instance canvas was installed from.

    Enables the ``update-available`` signal: compare ``installed_version`` /
    ``installed_runtime_version`` to the app's current ``version`` /
    ``runtime_version``. One row per instance canvas (``canvas_id`` unique).
    """

    __tablename__ = "mini_app_installations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id = Column(String, ForeignKey("mini_apps.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    installed_by = Column(String, ForeignKey("users.id"), nullable=True)
    installed_version = Column(String(32), nullable=True)
    installed_runtime_version = Column(Integer, nullable=True, default=0)
    source = Column(String(20), nullable=True, default="owned")  # owned|marketplace|share_token
    installed_at = Column(DateTime(timezone=True), server_default=func.now())



# REDUNDANT AgentHandoff / Strategy models removed - using definitions at line 1544

class Workflow(Base):
    """Core workflow definition model."""
    __tablename__ = 'workflows'
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    tenant_id = Column(String, ForeignKey('tenants.id', ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey('users.id'), nullable=True)
    status = Column(String, default="active")
    configuration = Column(JSONColumn, nullable=True)
    usage_count = Column(Integer, default=0)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="workflows")
    user = relationship("User", backref="workflows")
    steps = relationship("WorkflowStep", back_populates="workflow", cascade="all, delete-orphan")

    def as_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "usage_count": self.usage_count,
            "last_run_at": self.last_run_at
        }

class WorkflowStep(Base):
    """Individual step within a workflow."""
    __tablename__ = 'workflow_steps'
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String, ForeignKey('workflows.id', ondelete="CASCADE"), nullable=False, index=True)
    step_number = Column(Integer, nullable=False)
    type = Column(String, nullable=False)
    connector_id = Column(String, nullable=True)
    operation_id = Column(String, nullable=True)
    parameters = Column(JSONColumn, nullable=True)
    priority = Column(String, default="MEDIUM") # LOW, MEDIUM, HIGH, URGENT
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    workflow = relationship("Workflow", back_populates="steps")



# REDUNDANT AgentCanvasPresence removed - using definition at line 1581


# ========================================================================
# INTEGRATION OAUTH MODELS
# ========================================================================

class OAuthState(Base):
    """
    OAuth state management for CSRF protection during OAuth flows.

    Stores temporary state tokens during OAuth authorization flows
    to prevent CSRF attacks. States expire after 10 minutes.

    Used by all OAuth2 integrations (Slack, Salesforce, HubSpot, etc.).
    """
    __tablename__ = "oauth_states"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)

    # OAuth state token (unique, indexed for fast lookup)
    state = Column(String, nullable=False, unique=True, index=True)

    # Provider identifier (e.g., 'slack', 'salesforce', 'stripe')
    provider = Column(String, nullable=False)

    # Expiration timestamp (typically 10 minutes from creation)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)

    # Creation timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Where to redirect after successful OAuth
    redirect_uri = Column(String, nullable=True)

    # Additional provider-specific data
    extra_data = Column(JSONColumn, nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="oauth_states")
    user = relationship("User", backref="oauth_states")

    def __repr__(self):
        return f"<OAuthState(id={self.id}, provider={self.provider}, state={self.state[:8]}...)>"

    def is_valid(self) -> bool:
        """Check if state is still valid (not expired)."""
        from datetime import datetime
        return datetime.now(self.expires_at.tzinfo) < self.expires_at


class ConversationEvent(Base):
    """Append-only ledger of a conversation's durable dialogue state
    (2026-10-01, migration step 2).

    One row = one DECIDED fact, never mutated: objectives set and
    superseded, standing preferences taught and retired, user-asserted
    row bindings captured at a workbook revision, and the per-turn
    program (audit). Carriers the lanes consume (stored objective items,
    scope hints, bindings) become PROJECTIONS of this log — nothing is
    popped, so superseded objectives stay retrievable by construction
    and the precedence-chain/stash dance dissolves. Superseding appends
    a NEW event that references ``supersedes_event_id``; rows are never
    updated or deleted (the store API exposes no such operation).
    """
    __tablename__ = "conversation_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    kind = Column(String, nullable=False, index=True)
    # objective_set | objective_superseded | preference_set |
    # preference_retired | binding_captured | program_recorded |
    # file_resolved
    payload_json = Column(Text, nullable=False, default="{}", server_default="{}")
    supersedes_event_id = Column(String, nullable=True, index=True)


class IntegrationToken(Base):
    """
    Integration token storage for OAuth access/refresh tokens.

    Stores OAuth credentials for all third-party integrations.
    Supports multi-provider token management with automatic refresh.

    Providers:
    - OAuth2: Slack, Salesforce, HubSpot, Google, Microsoft, Stripe, etc.
    - API Key: Airtable, OpenAI, etc. (store in access_token field)
    - Basic Auth: Store base64 encoded credentials in access_token field
    """
    __tablename__ = "integration_tokens"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True, index=True)

    # Provider identifier (e.g., 'slack', 'salesforce', 'stripe')
    provider = Column(String, nullable=False, index=True)

    # OAuth credentials
    access_token = Column(Text, nullable=False)  # Encrypted at rest
    refresh_token = Column(Text, nullable=True)  # Encrypted at rest
    token_type = Column(String, default="Bearer")  # Bearer, Basic, etc.

    # Token expiration (for access_token auto-refresh)
    expires_at = Column(DateTime(timezone=True), nullable=True)

    # Provider-specific metadata (e.g., Salesforce instance URL)
    instance_url = Column(Text, nullable=True)

    # Granted scopes (for OAuth2)
    scope = Column(Text, nullable=True)

    # Token status
    status = Column(String, default="active")  # active, revoked, expired

    # Encryption metadata (e.g. {"encryption": "fernet"}) for at-rest encryption
    # audit. Referenced by credential_vault.find_tenant_by_platform_id and the
    # token-encryption migration audit.
    credential_metadata = Column(JSONColumn, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="integration_tokens")
    user = relationship("User", backref="integration_tokens")
    workspace = relationship("Workspace", backref="integration_tokens")

    # Unique constraint: one active token per tenant+provider+user combination
    __table_args__ = (
        UniqueConstraint('tenant_id', 'provider', 'user_id', name='uq_integration_token_user'),
    )

    def __repr__(self):
        masked_token = f"{self.access_token[:8]}..." if self.access_token else None
        return f"<IntegrationToken(id={self.id}, provider={self.provider}, status={self.status})>"

    def is_expired(self) -> bool:
        """Check if access token is expired."""
        if not self.expires_at:
            return False
        from datetime import datetime
        return datetime.now(self.expires_at.tzinfo) >= self.expires_at

    def is_valid(self) -> bool:
        """Check if token is valid (active and not expired)."""
        return self.status == "active" and not self.is_expired()


class NotionToken(Base):
    """
    Notion OAuth token storage.

    Consumed by integrations/notion_routes.py (OAuth callback + token
    resolution). Notion access tokens don't expire natively, but an
    expires_at horizon is stored for safety and rotation hygiene.
    """
    __tablename__ = "notion_tokens"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    status = Column(String, default="active")  # active, revoked, expired

    access_token = Column(Text, nullable=False)
    refresh_token = Column(Text, nullable=True)  # Notion has none; kept for symmetry
    notion_user_id = Column(String, nullable=True)  # Notion bot id
    workspace_name = Column(String, nullable=True)
    workspace_icon = Column(String, nullable=True)
    token_type = Column(String, default="bearer")
    owner_type = Column(String, nullable=True)  # "user" or "workspace"
    scope = Column(String, nullable=True)  # matches alembic bcf9c8a7a85c

    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user = relationship("User", backref="notion_tokens")

    def __repr__(self):
        masked = f"{self.access_token[:8]}..." if self.access_token else None
        return f"<NotionToken(id={self.id}, workspace={self.workspace_id}, status={self.status}, token={masked})>"

    def is_expired(self) -> bool:
        """Check if token is expired."""
        if not self.expires_at:
            return False
        from datetime import datetime
        return datetime.now(self.expires_at.tzinfo) >= self.expires_at


# ============================================================================
# Brain System Models - Agent Memory and Learning
# ============================================================================

class AgentMemory(Base):
    """
    Stores agent memories with embeddings for semantic search.
    Part of the Cognitive Architecture memory system.
    """
    __tablename__ = 'agent_memories'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Memory content
    content = Column(Text, nullable=False)
    embedding = Column(JSONColumn, nullable=True)  # Vector embedding for similarity search
    memory_type = Column(String, default='semantic')  # semantic, episodic, procedural
    
    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)
    importance_score = Column(Float, default=0.5)  # 0-1, used for forgetting
    access_count = Column(Integer, default=0)  # Used for memory reinforcement
    last_accessed_at = Column(DateTime(timezone=True), nullable=True)

    # Episodic Memory Link (Phase: Episodic Memory & Graduation)
    episode_id = Column(String(255), ForeignKey("agent_episodes.id", ondelete="SET NULL"), nullable=True, index=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    tenant = relationship("Tenant", backref="agent_memories")
    agent = relationship("AgentRegistry", backref="memories")
    
    def __repr__(self):
        return f"<AgentMemory(id={self.id}, agent_id={self.agent_id}, type={self.memory_type})>"


class CognitiveExperience(Base):
    """
    Stores learning experiences from agent execution.
    Used for RLHF and performance tracking.
    """
    __tablename__ = 'cognitive_experiences'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Experience details
    experience_type = Column(String, nullable=False)  # reasoning, learning, adaptation, etc.
    task_type = Column(String, nullable=True)  # Category of task performed
    input_summary = Column(Text, nullable=True)
    output_summary = Column(Text, nullable=True)
    outcome = Column(String, nullable=False, index=True)  # success, failure, partial
    
    # Learning data
    learnings = Column(JSONColumn, nullable=True)  # Key insights from this experience
    cognitive_metrics = Column(JSONColumn, nullable=True)  # Performance metrics
    effectiveness_score = Column(Float, nullable=True)  # 0-1, how effective was this approach
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    
    # Relationships
    tenant = relationship("Tenant", backref="cognitive_experiences")
    agent = relationship("AgentRegistry", backref="cognitive_experiences")
    
    def __repr__(self):
        return f"<CognitiveExperience(id={self.id}, agent_id={self.agent_id}, outcome={self.outcome})>"


class CommunicationSuggestion(Base):
    """
    Stores AI-generated communication suggestions for user review.
    Used by the Communication Intelligence service.
    """
    __tablename__ = 'communication_suggestions'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Communication details
    channel_id = Column(String(255), nullable=True)  # Slack channel, email thread, etc.
    integration_type = Column(String(50), nullable=False)  # slack, email, teams
    suggestion_text = Column(Text, nullable=False)

    # Status tracking
    status = Column(String(20), nullable=False, default='pending', index=True)  # pending, accepted, rejected, modified

    # Original context for reference
    original_content = Column(Text, nullable=True)
    context_data = Column(JSONColumn, nullable=True)  # Related entities, deals, etc.

    # User feedback
    user_feedback = Column(Text, nullable=True)
    rating = Column(Integer, nullable=True)  # 1-5 rating if user provides feedback

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    responded_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="communication_suggestions")
    user = relationship("User", backref="communication_suggestions")

    def __repr__(self):
        return f"<CommunicationSuggestion(id={self.id}, user_id={self.user_id}, status={self.status})>"


class Notification(Base):
    """
    Stores in-app notifications for users.
    Used by the Notification Service.
    """
    __tablename__ = 'notifications'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String(255), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Notification details
    title = Column(String(500), nullable=False)
    message = Column(Text, nullable=False)
    type = Column(String(50), nullable=False, default='info')  # info, warning, error, success
    metadata_json = Column(JSONColumn, nullable=True)  # Additional context

    # Status
    read = Column(Boolean, nullable=False, default=False, index=True)
    read_at = Column(DateTime(timezone=True), nullable=True)

    # Action links (optional)
    action_url = Column(String(500), nullable=True)
    action_label = Column(String(100), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="notifications")
    user = relationship("User", backref="notifications")
    workspace = relationship("Workspace", backref="notifications")

    def __repr__(self):
        return f"<Notification(id={self.id}, user_id={self.user_id}, type={self.type}, read={self.read})>"

# RBAC Models
role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", String, ForeignKey("custom_roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", String, ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
    extend_existing=True  # Allow redefinition during test collection
)

class Permission(Base):
    __tablename__ = "permissions"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    scope = Column(String, nullable=False) # e.g. "agents", "billing"
    action = Column(String, nullable=False) # e.g. "create", "read"
    description = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class CustomRole(Base):
    __tablename__ = "custom_roles"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    is_system = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    permissions = relationship("Permission", secondary=role_permissions, backref="roles")
    tenant = relationship("Tenant", backref="custom_roles")

class Artifact(Base):
    """
    Persistent AI-generated artifacts (code, markdown, etc.) that can be edited by users.
    Multi-tenant version with tenant_id for SaaS isolation.

    Note: extend_existing=True is set to handle the duplicate Artifact class definition
    at line 2577. This is a pre-existing issue in the codebase.
    """
    __tablename__ = "artifacts"
    __table_args__ = {'extend_existing': True}

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_id = Column(String, ForeignKey("canvases.id", ondelete="CASCADE"), nullable=True, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)
    session_id = Column(String, nullable=True, index=True)  # Logical link to chat session

    name = Column(String, nullable=False)
    type = Column(String, nullable=False)  # 'code', 'markdown', etc.
    content = Column(Text, nullable=False)
    metadata_json = Column(JSONColumn, default={})

    version = Column(Integer, default=1)
    is_locked = Column(Boolean, default=False)
    locked_by_user_id = Column(String, ForeignKey("users.id"), nullable=True)
    author_id = Column(String, ForeignKey("users.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())

    # Relationships
    author = relationship("User", foreign_keys=[author_id])
    locked_by = relationship("User", foreign_keys=[locked_by_user_id])
    tenant = relationship("Tenant", backref="artifacts")
    workspace = relationship("Workspace", backref="artifacts")
    canvas = relationship("Canvas", backref="artifacts")
    comments = relationship("ArtifactComment", back_populates="artifact", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Artifact(id={self.id}, name={self.name}, type={self.type})>"


class ArtifactComment(Base):
    """
    Comments and annotations on canvas artifacts.
    Allows users to leave contextual notes and agents to read them for enhanced understanding.
    Multi-tenant version with tenant_id for SaaS isolation.
    """
    __tablename__ = "artifact_comments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    artifact_id = Column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True, index=True)

    content = Column(Text, nullable=False)
    metadata_json = Column(JSONColumn, default={})  # For attachments, formatting, etc.

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="artifact_comments")
    artifact = relationship("Artifact", back_populates="comments")
    user = relationship("User", backref="artifact_comments")
    agent = relationship("AgentRegistry", backref="artifact_comments")

    def __repr__(self):
        return f"<ArtifactComment(id={self.id}, artifact_id={self.artifact_id})>"


# For backward compatibility with legacy Role references in core/rbac.py
Role = CustomRole
RolePermission = role_permissions


# ============================================================================
# Episodic Memory & Graduation Exam Models
# ============================================================================

class EpisodeOutcome(str, enum.Enum):
    """Possible outcomes for an agent episode"""
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"

class PromotionType(str, enum.Enum):
    """Types of agent promotion"""
    AUTOMATIC = "automatic"  # Via graduation exam
    MANUAL = "manual"        # Admin override
    DEMOTION = "demotion"    # Level decrease


class AgentEpisode(Base):
    """
    Core episodic memory table for tracking agent execution cycles.

    Each episode represents a discrete task execution with constitutional
    compliance and human intervention tracking. Used for graduation readiness
    calculation and learning analysis.

    Storage: PostgreSQL + pgvector (hot storage for recent episodes)
    """
    __tablename__ = 'agent_episodes'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    execution_id = Column(String(255), ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True)

    # Phase P8 (Cloudflare G8): nullable workspace scoping — episodes are not
    # workspace-scoped today; the column is additive so existing rows stay valid.
    workspace_id = Column(String(255), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)

    # Task description
    task_description = Column(Text, nullable=True)
    maturity_at_time = Column(String(50), nullable=False)  # student, intern, supervised, autonomous

    # Constitutional compliance metrics
    # No Python-side default: an episode that never MEASURED compliance must
    # persist as NULL ("no compliance credit recorded" — the readiness
    # scorer renormalizes over recorded values only). A 1.0 default stamped
    # a perfect score on every unmeasured episode and handed the
    # constitutional readiness factor (0.25 weight at INTERN) free credit.
    constitutional_score = Column(Float, nullable=True)  # 0.0 to 1.0
    human_intervention_count = Column(Integer, default=0)
    confidence_score = Column(Float, default=0.5)  # 0.0 to 1.0

    # Outcome tracking
    outcome = Column(String(20), nullable=False, index=True)  # success, failure, partial
    success = Column(Boolean, default=False)
    step_efficiency = Column(Float, default=1.0)  # TRACE framework efficiency metric

    # Execution status
    status = Column(String(20), nullable=False, default="active", index=True)  # active, completed, failed, cancelled

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)

    # Vector embedding for semantic search (pgvector)
    # Use dynamic Vector dimension if pgvector is available, otherwise fall back to JSON
    embedding = Column(
        Vector(EMBEDDING_DIM) if (PGVECTOR_AVAILABLE and Vector is not None) else JSON,
        nullable=True
    )

    # Boundaries
    started_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Integer, nullable=True)

    # Relationships
    session_id = Column(String(255), nullable=True, index=True) # Links to ChatSession

    # Canvas linkage (NEW - Feb 2026)
    canvas_ids = Column(JSONColumn, default=list) # List of CanvasAudit IDs
    canvas_action_count = Column(Integer, default=0) # Total canvas actions in episode

    # Supervision System Integration (Phase: Supervision-Learning Integration)
    supervisor_type = Column(String(50), nullable=True, comment='Type of supervisor (user or autonomous_agent)')
    supervisor_id = Column(String(255), nullable=True, comment='ID of the supervisor (user_id or agent_id)')
    proposal_id = Column(String(255), nullable=True, index=True, comment='Link to original proposal if episode from supervision flow')
    supervision_decision = Column(String(20), nullable=True, index=True, comment='Supervision decision (approved or rejected)')
    supervision_reasoning = Column(Text, nullable=True, comment='Supervisor rationale for decision')
    execution_followed_proposal = Column(Boolean, nullable=True, comment='Did execution match the approved proposal?')

    # Additional supervision metadata for retrieval service
    supervisor_rating = Column(Integer, nullable=True, comment='Supervisor rating 1-5 for this episode')
    intervention_types = Column(JSONColumn, nullable=True, comment='List of intervention types (human_correction, guidance, termination)')
    supervision_feedback = Column(Text, nullable=True, comment='Detailed feedback from supervisor')

    # Feedback linkage (NEW - Feb 2026)
    feedback_ids = Column(JSONColumn, default=list) # List of AgentFeedback IDs
    aggregate_feedback_score = Column(Float, nullable=True) # -1.0 to 1.0 aggregate score

    # Content
    topics = Column(JSONColumn, default=list) # Extracted topics
    entities = Column(JSONColumn, default=list) # Named entities
    importance_score = Column(Float, default=0.5, index=True) # 0.0 to 1.0

    # Lifecycle
    decay_score = Column(Float, default=1.0) # 0.0 to 1.0, decays over time
    access_count = Column(Integer, default=0, nullable=False)
    archived_at = Column(DateTime(timezone=True), nullable=True)

    # Episode consolidation
    consolidated_into = Column(String(255), ForeignKey("agent_episodes.id", ondelete="SET NULL"), nullable=True, index=True)
    consolidated_episodes = relationship("AgentEpisode", remote_side=[id], foreign_keys=[consolidated_into])

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index('ix_agent_episodes_metadata_gin', 'metadata_json', postgresql_using='gin'),
    )

    # Relationships
    agent = relationship("AgentRegistry", backref="episodes")
    tenant = relationship("Tenant", backref="agent_episodes")
    execution = relationship("AgentExecution", backref="episode")
    feedback_records = relationship("EpisodeFeedback", back_populates="episode", cascade="all, delete-orphan")
    segments = relationship("EpisodeSegment", backref="episode", cascade="all, delete-orphan")
    access_logs = relationship("EpisodeAccessLog", backref="episode", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<AgentEpisode(id={self.id}, agent_id={self.agent_id}, outcome={self.outcome})>"


class EpisodeFeedback(Base):
    """
    Human feedback for agent episodes (RLHF - Reinforcement Learning from Human Feedback).

    Links human feedback to specific episodes for enhanced agent learning.
    Feedback is linked via episode metadata (feedback_id reference) but retrieved
    completely during agent decision-making to provide full feedback context.
    """
    __tablename__ = 'episode_feedback'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    episode_id = Column(String(255), ForeignKey("agent_episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Feedback score (-1.0 to 1.0)
    feedback_score = Column(Float, nullable=False)

    # Optional detailed feedback
    feedback_notes = Column(Text, nullable=True)
    feedback_category = Column(String(100), nullable=True)  # "accuracy", "helpfulness", "safety", etc.

    # Provider info
    provider_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    provider_type = Column(String(50), default="human")  # "human", "automated", "peer_agent"

    # Phase 247-06: capability domain tagging for per-capability RLHF
    capability_domain = Column(String(100), nullable=True)
    capability_name = Column(String(100), nullable=True)

    # Timestamps
    provided_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    episode = relationship("AgentEpisode", back_populates="feedback_records")

    __table_args__ = (
        Index('idx_episode_feedback_episode_id', 'episode_id'),
        Index('idx_episode_feedback_tenant_id', 'tenant_id'),
    )

    def __repr__(self):
        return f"<EpisodeFeedback(id={self.id}, episode_id={self.episode_id}, score={self.feedback_score})>"


class EpisodeSegment(Base):
    """
    Individual segments within an episode.
    """
    __tablename__ = 'episode_segments'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    episode_id = Column(String(255), ForeignKey("agent_episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    
    segment_type = Column(String(50), nullable=False) # conversation, execution, reflection, canvas_update
    sequence_order = Column(Integer, nullable=False)
    
    content = Column(Text, nullable=False)
    content_summary = Column(String(255), nullable=True)

    source_type = Column(String(50), nullable=True) # e.g., "slack", "canvas", "terminal"
    source_id = Column(String(255), nullable=True)

    # Canvas presentation context for semantic understanding
    canvas_context = Column(JSONColumn, nullable=True, comment='Canvas presentation context (canvas_type, presentation_summary, critical_data_points, visual_elements)')

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self):
        return f"<EpisodeSegment(id={self.id}, episode_id={self.episode_id}, type={self.segment_type})>"


class EpisodeAccessLog(Base):
    """
    Audit log for episode access/recall.
    """
    __tablename__ = 'episode_access_logs'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    episode_id = Column(String(255), ForeignKey("agent_episodes.id", ondelete="CASCADE"), nullable=True, index=True)

    accessed_by_agent = Column(String(255), nullable=False, index=True)
    access_type = Column(String(50), nullable=False) # temporal, semantic, contextual

    governance_check_passed = Column(Boolean, default=True)
    agent_maturity_at_access = Column(String(50), nullable=True)
    results_count = Column(Integer, default=1)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self):
        return f"<EpisodeAccessLog(id={self.id}, episode_id={self.episode_id}, agent={self.accessed_by_agent})>"


class GraduationExam(Base):
    """
    Track graduation exam attempts for agent maturity progression.

    Stores exam results including readiness scores, edge case simulation
    results, and constitutional compliance checks.
    """
    __tablename__ = 'graduation_exams'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    target_level = Column(String(50), nullable=False)  # Level being tested for
    current_level = Column(String(50), nullable=False)  # Level at exam time

    # Readiness scores
    readiness_score = Column(Float, nullable=False)  # Overall score 0.0 to 1.0
    zero_intervention_ratio = Column(Float, nullable=False)  # 40% weight
    avg_constitutional_score = Column(Float, nullable=False)  # 30% weight
    avg_confidence_score = Column(Float, nullable=False)  # 20% weight
    success_rate = Column(Float, nullable=False)  # 10% weight
    episodes_analyzed = Column(Integer, default=0)

    # Skill performance scores (Stage 6)
    skill_mastery_score = Column(Float, nullable=True)  # Overall skill mastery
    skill_diversity_score = Column(Float, nullable=True)  # Skill diversity metric
    skills_used = Column(JSONColumn, nullable=True)  # List of skill_id used

    # Edge case simulation results
    edge_case_results = Column(JSONColumn, nullable=True)  # Detailed results per edge case
    edge_cases_passed = Column(Integer, default=0)
    edge_cases_total = Column(Integer, default=5)

    # Constitutional check results
    constitutional_violations = Column(JSONColumn, nullable=True)  # List of violations found
    constitutional_check_passed = Column(Boolean, default=False)

    # Exam outcome
    passed = Column(Boolean, default=False)
    promoted = Column(Boolean, default=False)
    promoted_at = Column(DateTime(timezone=True), nullable=True)
    failure_reason = Column(Text, nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    agent = relationship("AgentRegistry", backref="graduation_exams", foreign_keys=[agent_id])
    tenant = relationship("Tenant", backref="graduation_exams")

    def __repr__(self):
        return f"<GraduationExam(id={self.id}, agent_id={self.agent_id}, passed={self.passed})>"


class PromotionHistory(Base):
    """
    Audit trail for agent promotions and demotions.

    Records all maturity level changes with readiness scores,
    promotion type, and justification for audit purposes.
    """
    __tablename__ = 'promotion_history'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    from_level = Column(String(50), nullable=False)
    to_level = Column(String(50), nullable=False)

    # Promotion details
    promotion_type = Column(String(20), nullable=False)  # automatic, manual, demotion
    readiness_score = Column(Float, nullable=False)  # Score at time of promotion
    exam_id = Column(String(255), ForeignKey("graduation_exams.id", ondelete="SET NULL"), nullable=True)

    # Who and why
    promoted_by = Column(String(255), nullable=True)  # User ID (null for automatic)
    justification = Column(Text, nullable=True)

    # Timestamps
    promoted_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    agent = relationship("AgentRegistry", backref="promotion_history", foreign_keys=[agent_id])
    tenant = relationship("Tenant", backref="promotion_history")
    exam = relationship("GraduationExam", backref="promotion_records")

    def __repr__(self):
        return f"<PromotionHistory(id={self.id}, agent_id={self.agent_id}, {self.from_level} -> {self.to_level})>"


class EdgeCaseLibrary(Base):
    """
    Historical failure patterns for graduation exam simulation.

    Stores edge cases that agents must pass during graduation exams
    to ensure they can handle known failure scenarios.
    """
    __tablename__ = 'edge_case_library'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Test case definition
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    test_input = Column(JSONColumn, nullable=False)  # Input that triggers the edge case
    expected_behavior = Column(JSONColumn, nullable=False)  # Expected correct behavior
    violation_type = Column(String(100), nullable=False, index=True)  # Type of violation this tests

    # Test statistics
    times_tested = Column(Integer, default=0)
    times_passed = Column(Integer, default=0)
    last_tested_at = Column(DateTime(timezone=True), nullable=True)

    # Metadata
    severity = Column(String(20), default="high")  # critical, high, medium, low
    category = Column(String(100), nullable=True)  # Data safety, security, privacy, etc.
    is_active = Column(Boolean, default=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="edge_cases")

    def __repr__(self):
        return f"<EdgeCaseLibrary(id={self.id}, name={self.name}, violation_type={self.violation_type})>"

    @property
    def pass_rate(self) -> float:
        """Calculate pass rate for this edge case"""
        if self.times_tested == 0:
            return 0.0
        return self.times_passed / self.times_tested


class PasswordResetToken(Base):
    """
    Password reset tokens for secure password recovery flow.

    Multi-tenant password reset system with:
    - Secure token generation (32-byte URL-safe tokens)
    - 1-hour expiration
    - Single-use tokens (marked as used after redemption)
    - Rate limiting (3 requests per hour per email)
    - Full audit trail
    """
    __tablename__ = "password_reset_tokens"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Secure token (32 bytes URL-safe random)
    token = Column(String(255), nullable=False, unique=True, index=True)

    # Token expiration (1 hour from creation)
    expires_at = Column(DateTime(timezone=True), nullable=False)

    # Token usage tracking
    used = Column(Boolean, default=False, nullable=False, index=True)
    used_at = Column(DateTime(timezone=True), nullable=True)

    # IP address tracking for security
    created_ip = Column(String(45), nullable=True)  # IPv6 compatible
    used_ip = Column(String(45), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="password_reset_tokens")
    user = relationship("User", backref="password_reset_tokens")

    def __repr__(self):
        return f"<PasswordResetToken(id={self.id}, user_id={self.user_id}, used={self.used})>"

    def is_valid(self) -> bool:
        """Check if token is valid (not used and not expired)"""
        from datetime import datetime
        now = datetime.now(self.expires_at.tzinfo) if self.expires_at.tzinfo else datetime.now(timezone.utc)
        return not self.used and now < self.expires_at

    def mark_as_used(self, ip_address: str = None):
        """Mark token as used"""
        from datetime import datetime
        self.used = True
        self.used_at = datetime.now(self.expires_at.tzinfo) if self.expires_at.tzinfo else datetime.now(timezone.utc)
        self.used_ip = ip_address

# ========================================================================
# CONSOLIDATED DOMAIN MODELS (Unified Schema)
# ========================================================================



class Formula(Base):
    """
    Stored formulas for spreadsheets and calculations.
    Learned from user behavior and explicitly taught.
    """
    __tablename__ = "formulas"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    name = Column(String, nullable=False)
    expression = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    domain = Column(String, default="general")  # finance, sales, marketing, general

    parameters = Column(JSONColumn, default=list)  # List of parameter definitions
    dependencies = Column(JSONColumn, default=list)  # List of formula IDs this depends on

    # Usage tracking
    usage_count = Column(Integer, default=0)
    last_used_at = Column(DateTime(timezone=True), nullable=True)

    # Quality metrics
    success_rate = Column(Float, default=1.0)  # Track successful applications
    feedback_score = Column(Float, nullable=True)  # Average user feedback (1-5)
    feedback_count = Column(Integer, default=0)

    # Source tracking
    creator_id = Column(String, nullable=True)
    source = Column(String, default="user_taught")  # user_taught, learned, system

    # Sharing
    is_public = Column(Boolean, default=False)  # Share with other tenants

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="formulas")


class FormulaFeedback(Base):
    """
    User feedback on formula suggestions and applications.
    Used to improve formula recommendation quality.
    """
    __tablename__ = "formula_feedback"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    formula_id = Column(String, ForeignKey("formulas.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)

    # Feedback
    is_helpful = Column(Boolean, nullable=True)  # True/False/NULL (skipped)
    rating = Column(Integer, nullable=True)  # 1-5 stars
    applied = Column(Boolean, default=False)  # Did user apply the formula?
    custom_expression = Column(Text, nullable=True)  # If user modified it

    # Context
    context = Column(JSONColumn, nullable=True)  # Spreadsheet context, cell range, etc.
    suggested_for = Column(Text, nullable=True)  # What query triggered this suggestion

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="formula_feedback")
    formula = relationship("Formula", backref="feedback")
    user = relationship("User", backref="formula_feedback")

class EcommerceStore(Base):
    __tablename__ = "ecommerce_stores"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    platform = Column(String, default="shopify")
    shop_domain = Column(String, nullable=False, unique=True, index=True)
    access_token = Column(String, nullable=True)
    
    is_active = Column(Boolean, default=True)
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

class EcommerceCustomer(Base):
    __tablename__ = "ecommerce_customers"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    external_id = Column(String, nullable=True, index=True)
    email = Column(String, nullable=False, index=True)
    first_name = Column(String, nullable=True)
    last_name = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    
    crm_contact_id = Column(String, nullable=True)
    accounting_entity_id = Column(String, nullable=True)
    
    risk_score = Column(Float, default=0.0)
    risk_level = Column(String, default="low")
    
    metadata_json = Column(JSONColumn, nullable=True)
    is_b2b = Column(Boolean, default=False)
    pricing_config = Column(JSONColumn, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    orders = relationship("EcommerceOrder", back_populates="customer")
    subscriptions = relationship("Subscription", back_populates="customer")

class EcommerceOrder(Base):
    __tablename__ = "ecommerce_orders"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id = Column(String, ForeignKey("ecommerce_customers.id"), nullable=False)
    external_id = Column(String, nullable=True, index=True)
    subscription_id = Column(String, ForeignKey("ecommerce_subscriptions.id"), nullable=True)
    order_number = Column(String, nullable=True)
    
    status = Column(String, default="pending")
    currency = Column(String, default="USD")
    confidence_score = Column(Float, default=1.0)
    
    total_price = Column(Float, default=0.0)
    subtotal_price = Column(Float, default=0.0)
    total_tax = Column(Float, default=0.0)
    total_shipping = Column(Float, default=0.0)
    total_discounts = Column(Float, default=0.0)
    total_refunded = Column(Float, default=0.0)
    
    ledger_transaction_id = Column(String, nullable=True)
    is_ledger_synced = Column(Boolean, default=False)
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    customer = relationship("EcommerceCustomer", back_populates="orders")
    items = relationship("EcommerceOrderItem", back_populates="order")
    subscription = relationship("Subscription", back_populates="orders")

class EcommerceOrderItem(Base):
    __tablename__ = "ecommerce_order_items"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    order_id = Column(String, ForeignKey("ecommerce_orders.id"), nullable=False)
    
    product_id = Column(String, nullable=True)
    variant_id = Column(String, nullable=True)
    title = Column(String, nullable=False)
    sku = Column(String, nullable=True)
    quantity = Column(Integer, default=1)
    price = Column(Float, default=0.0)
    price_list_id = Column(String, nullable=True)
    tax_amount = Column(Float, default=0.0)
    
    metadata_json = Column(JSONColumn, nullable=True)
    order = relationship("EcommerceOrder", back_populates="items")

class Subscription(Base):
    __tablename__ = "ecommerce_subscriptions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id = Column(String, ForeignKey("ecommerce_customers.id"), nullable=False)
    external_id = Column(String, nullable=True, index=True)
    
    status = Column(String, default="active")
    plan_name = Column(String, nullable=True)
    mrr = Column(Float, default=0.0)
    currency = Column(String, default="USD")
    
    billing_interval = Column(String, default="month")
    next_billing_at = Column(DateTime(timezone=True), nullable=True)
    canceled_at = Column(DateTime(timezone=True), nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    tier_id = Column(String, nullable=True)  # Reserved for future use (open-source compatible)
    current_period_usage = Column(JSONColumn, nullable=True)

    customer = relationship("EcommerceCustomer", back_populates="subscriptions")
    orders = relationship("EcommerceOrder", back_populates="subscription")
    audit_logs = relationship("SubscriptionAudit", back_populates="subscription")
    # tier relationship removed - open-source version doesn't use SaaS tiers

class SubscriptionAudit(Base):
    __tablename__ = "ecommerce_subscription_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    subscription_id = Column(String, ForeignKey("ecommerce_subscriptions.id"), nullable=False)
    
    event_type = Column(String, nullable=False)
    previous_mrr = Column(Float, default=0.0)
    new_mrr = Column(Float, default=0.0)
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    subscription = relationship("Subscription", back_populates="audit_logs")

# Import accounting models from accounting.models to avoid duplicate table definitions
# This resolves SQLAlchemy metadata conflicts that were blocking episodic memory tests
from accounting.models import (
    Account,
    Transaction,
    JournalEntry,
    CategorizationProposal,
    Entity,
    Bill,
    Invoice,
    Document,
    TaxNexus,
    FinancialClose,
    CategorizationRule,
    Budget,
    # Accounting enums
    AccountType,
    TransactionStatus,
    EntryType,
    EntityType,
    BillStatus,
    InvoiceStatus,
)


# Import sales models from their dedicated module
from sales.models import (
    Lead,
    Deal,
    CommissionEntry,
    CallTranscript,
    FollowUpTask,
    LeadStatus,
    DealStage,
    CommissionStatus,
    NegotiationState,
)

# Marketing Enums
class ChannelType(str, enum.Enum):
    PAID_SEARCH = "paid_search"
    PAID_SOCIAL = "paid_social"
    ORGANIC_SEARCH = "organic_search"
    DIRECT = "direct"
    REFERRAL = "referral"
    EMAIL = "email"

class MarketingChannel(Base):
    __tablename__ = "marketing_channels"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    type = Column(SQLEnum(ChannelType, values_callable=lambda obj: [e.value for e in obj]), nullable=False)
    status = Column(String, default="active")
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class AdSpendEntry(Base):
    __tablename__ = "marketing_ad_spend"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    channel_id = Column(String, ForeignKey("marketing_channels.id"), nullable=False)
    
    amount = Column(Float, nullable=False)
    currency = Column(String, default="USD")
    date = Column(DateTime(timezone=True), nullable=False)
    
    impressions = Column(Integer, default=0)
    clicks = Column(Integer, default=0)
    
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class AttributionEvent(Base):
    __tablename__ = "marketing_attribution_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=True, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(String, ForeignKey("sales_leads.id"), nullable=False)
    channel_id = Column(String, ForeignKey("marketing_channels.id"), nullable=True)
    
    event_type = Column(String, nullable=False)
    touchpoint_order = Column(Integer, default=1)
    
    source = Column(String, nullable=True)
    medium = Column(String, nullable=True)
    campaign = Column(String, nullable=True)
    
    timestamp = Column(DateTime(timezone=True), server_default=func.now())
    metadata_json = Column(JSONColumn, nullable=True)

# Import service delivery models from their dedicated module
from service_delivery.models import (
    Contract,
    Project,
    Milestone,
    ProjectTask,
    Appointment,
    ContractType,
    ProjectStatus,
    MilestoneStatus,
    BudgetStatus,
    AppointmentStatus,
)

# Intelligence models (ClientHealthScore, ResourceRole, CapacityPlan, BusinessScenario)
# have been moved to intelligence/models.py to avoid duplicate table definitions
# causing SQLAlchemy MetaData conflicts.

class WorkflowExecutionLog(Base):
    __tablename__ = "analytics_workflow_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    # Core linkage
    execution_id = Column(String, index=True, nullable=False)
    workflow_id = Column(String, index=True, nullable=True)
    step_id = Column(String, index=True, nullable=True)
    step_type = Column(String, nullable=True)
    
    # Metrics
    start_time = Column(DateTime(timezone=True), nullable=True)
    end_time = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Float, nullable=True)
    
    status = Column(String, nullable=True)
    error_code = Column(String, nullable=True)
    
    # Compatibility with older tests
    level = Column(String, nullable=True)
    message = Column(Text, nullable=True)
    timestamp = Column(DateTime(timezone=True), default=func.now())
    
    trigger_data = Column(JSONColumn, nullable=True)
    results = Column(JSONColumn, nullable=True)
    meta_info = Column(JSONColumn, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ============================================================
# WORKFLOW DEBUGGING MODELS
# ============================================================

class DebugVariable(Base):
    """Debug variables captured during workflow execution"""
    __tablename__ = "debug_variables"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    trace_id = Column(String, ForeignKey("execution_traces.id"), nullable=False, index=True)
    debug_session_id = Column(String, ForeignKey("workflow_debug_sessions.id"), nullable=True, index=True)
    variable_name = Column(String(255), nullable=False)
    variable_path = Column(String(255), nullable=False)
    variable_type = Column(String(50), nullable=False)
    value = Column(JSONColumn, nullable=True)
    value_preview = Column(Text, nullable=True)
    is_mutable = Column(Boolean, default=True, nullable=False)
    scope = Column(String(50), default="local", nullable=False)
    is_changed = Column(Boolean, default=False, nullable=False)
    previous_value = Column(JSONColumn, nullable=True)
    is_watch = Column(Boolean, default=False, nullable=False)
    watch_expression = Column(Text, nullable=True)

    # Relationships
    trace = relationship("ExecutionTrace", foreign_keys=[trace_id])
    debug_session = relationship("WorkflowDebugSession", foreign_keys=[debug_session_id])

    __table_args__ = (
        Index('ix_debug_variables_trace', 'trace_id'),
        Index('ix_debug_variables_session', 'debug_session_id'),
        Index('ix_debug_variables_name', 'variable_name'),
    )


class ExecutionTrace(Base):
    """Execution traces for workflow debugging"""
    __tablename__ = "execution_traces"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String, nullable=False, index=True)
    execution_id = Column(String, ForeignKey("workflow_executions.execution_id"), nullable=False, index=True)
    debug_session_id = Column(String, ForeignKey("workflow_debug_sessions.id"), nullable=True, index=True)
    step_number = Column(Integer, nullable=False)
    node_id = Column(String(255), nullable=False, index=True)
    node_type = Column(String(50), nullable=False)
    status = Column(String(50), nullable=False)  # started/completed/failed
    input_data = Column(JSONColumn, nullable=True)
    output_data = Column(JSONColumn, nullable=True)
    error_message = Column(Text, nullable=True)
    variables_before = Column(JSONColumn, nullable=True)
    variables_after = Column(JSONColumn, nullable=True)
    variable_changes = Column(JSONColumn, nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    parent_step_id = Column(String(255), nullable=True)
    thread_id = Column(String(255), nullable=True)

    # Relationships
    workflow_execution = relationship("WorkflowExecution", foreign_keys=[execution_id])
    debug_session = relationship("WorkflowDebugSession", foreign_keys=[debug_session_id])

    __table_args__ = (
        Index('ix_traces_execution', 'execution_id', 'step_number'),
        Index('ix_traces_workflow', 'workflow_id'),
        Index('ix_traces_debug_session', 'debug_session_id'),
        Index('ix_traces_node', 'node_id'),
    )


class WorkflowBreakpoint(Base):
    """Breakpoints for workflow debugging"""
    __tablename__ = "workflow_breakpoints"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String, nullable=False, index=True)
    debug_session_id = Column(String, ForeignKey("workflow_debug_sessions.id"), nullable=True, index=True)
    node_id = Column(String(255), nullable=False, index=True)
    edge_id = Column(String(255), nullable=True, index=True)
    breakpoint_type = Column(String(50), default="node", nullable=False)  # node/edge
    condition = Column(Text, nullable=True)  # Conditional breakpoint expression
    hit_count = Column(Integer, default=0, nullable=False)
    hit_limit = Column(Integer, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    is_disabled = Column(Boolean, default=False, nullable=False)
    log_message = Column(Text, nullable=True)
    created_by = Column(String, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    debug_session = relationship("WorkflowDebugSession", foreign_keys=[debug_session_id])

    __table_args__ = (
        Index('ix_breakpoints_workflow', 'workflow_id', 'is_active'),
        Index('ix_breakpoints_session', 'debug_session_id'),
        Index('ix_breakpoints_node', 'node_id'),
    )


class WorkflowDebugSession(Base):
    """Debug sessions for workflow debugging"""
    __tablename__ = "workflow_debug_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String, nullable=False, index=True)
    execution_id = Column(String, ForeignKey("workflow_executions.execution_id"), nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    session_name = Column(String(255), nullable=True)
    status = Column(String(50), default="active", nullable=False, index=True)  # active/paused/completed/running
    current_step = Column(Integer, default=0)
    current_node_id = Column(String(255), nullable=True)
    breakpoints = Column(JSONColumn, nullable=True, default=list)
    variables = Column(JSONColumn, nullable=True, default=dict)
    call_stack = Column(JSONColumn, nullable=True, default=list)
    stop_on_entry = Column(Boolean, default=False, nullable=False)
    stop_on_exceptions = Column(Boolean, default=True, nullable=False)
    stop_on_error = Column(Boolean, default=True, nullable=False)
    conditional_breakpoints = Column(JSONColumn, nullable=True, default=list)
    collaborators = Column(JSONColumn, nullable=True, default=dict)
    performance_metrics = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    workflow_execution = relationship("WorkflowExecution", foreign_keys=[execution_id])
    user = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        Index('ix_debug_sessions_workflow', 'workflow_id'),
        Index('ix_debug_sessions_user', 'user_id', 'created_at'),
        Index('ix_debug_sessions_status', 'status'),
    )


# ============================================================
# AWS SES INTEGRATION MODELS
# ============================================================

class SESTemplate(Base):
    """Cache of AWS SES email templates per tenant"""
    __tablename__ = "ses_templates"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, index=True)

    template_name = Column(String(255), nullable=False)
    subject_part = Column(Text)
    html_part = Column(Text)
    text_part = Column(Text)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SESEmailEvent(Base):
    """Track all SES email events (Send, Delivery, Bounce, Complaint, Reject)"""
    __tablename__ = "ses_email_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, index=True)

    message_id = Column(String(255))
    event_type = Column(String(50), nullable=False)  # 'Send', 'Delivery', 'Bounce', 'Complaint', 'Reject'
    recipient_email = Column(String(255), nullable=False)
    from_email = Column(String(255))

    # Event details
    event_data = Column(JSONColumn)
    timestamp = Column(DateTime(timezone=True), nullable=False)
    processed = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # AWS SES specific fields
    ses_message_id = Column(String(255))
    complaint_feedback_type = Column(String(100))
    bounce_type = Column(String(100))
    bounce_subtype = Column(String(100))

    # Link to template if applicable
    template_name = Column(String(255))


class SESBounceList(Base):
    """Suppression list for bounced email addresses"""
    __tablename__ = "ses_bounce_list"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, index=True)

    email = Column(String(255), nullable=False)
    bounce_type = Column(String(100))  # 'Permanent', 'Transient'
    bounce_subtype = Column(String(100))  # 'General', 'NoEmail', etc.
    bounced_at = Column(DateTime(timezone=True), server_default=func.now())
    bounce_count = Column(Integer, default=1)
    last_bounced_at = Column(DateTime(timezone=True), server_default=func.now())

    # Is this email permanently suppressed?
    is_suppressed = Column(Boolean, default=False)
    suppressed_at = Column(DateTime(timezone=True))

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SESComplaintList(Base):
    """Suppression list for emails marked as spam"""
    __tablename__ = "ses_complaint_list"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, index=True)

    email = Column(String(255), nullable=False)
    complaint_feedback_type = Column(String(100))  # 'abuse', 'auth-failure', 'fraud', 'not-spam', 'other', 'virus'
    complaint_sub_type = Column(String(100))
    complained_at = Column(DateTime(timezone=True), server_default=func.now())
    complaint_count = Column(Integer, default=1)
    last_complained_at = Column(DateTime(timezone=True), server_default=func.now())

    # Is this email permanently suppressed?
    is_suppressed = Column(Boolean, default=False)
    suppressed_at = Column(DateTime(timezone=True))

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# =============================================================================
# DEBUG SYSTEM MODELS (Phase 203)
# =============================================================================

class DebugEvent(Base):
    """
    Debug event captured during agent execution.

    Tracks anomalies, errors, and notable events for debugging
    and system health monitoring.
    """
    __tablename__ = "debug_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type = Column(String(50), nullable=False, index=True)  # log, state_snapshot, metric, error, system
    component_type = Column(String(50), nullable=False, index=True)  # agent, browser, workflow, system
    component_id = Column(String, nullable=True, index=True)  # Component identifier
    correlation_id = Column(String, nullable=False, index=True)  # Links related events
    parent_event_id = Column(String, nullable=True, index=True)  # For event chains
    level = Column(String(20), nullable=True)  # DEBUG, INFO, WARNING, ERROR, CRITICAL
    message = Column(Text, nullable=True)  # Log message
    data = Column(JSONColumn, nullable=True)  # Full event data
    event_metadata = Column(JSONColumn, nullable=True)  # Tags, labels, additional context
    timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)

    def __repr__(self):
        return f"<DebugEvent {self.id}: {self.event_type} - {self.level}>"


class DebugInsight(Base):
    """
    AI-generated insight about a debug event.

    Provides analysis, root cause hypotheses, and suggested actions
    for debug events using AI-powered diagnostics.
    """
    __tablename__ = "debug_insights"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    insight_type = Column(String(50), nullable=False, index=True)  # error, performance, anomaly, consistency, flow
    severity = Column(String(20), nullable=False, index=True)  # critical, warning, info
    title = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    evidence = Column(JSONColumn, nullable=True)  # Evidence data
    confidence_score = Column(Float, default=0.5)  # 0.0 to 1.0
    suggestions = Column(JSONColumn, nullable=True)  # List of suggestion strings
    scope = Column(String(50), nullable=True)  # component, system, distributed
    affected_components = Column(JSONColumn, nullable=True)  # List of affected components
    resolved = Column(Boolean, default=False, index=True)
    resolution_notes = Column(Text, nullable=True)  # Notes on how the insight was resolved
    source_event_id = Column(String, index=True, nullable=True)  # DebugEvent that produced this insight
    generated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    expires_at = Column(DateTime(timezone=True), index=True, nullable=True)

    # The debug event that produced this insight (restored with the
    # source_event_id column — see alembic 20260813_restore_debug_schema)
    event = relationship(
        "DebugEvent",
        foreign_keys=[source_event_id],
        primaryjoin="DebugInsight.source_event_id == DebugEvent.id",
    )

    def __repr__(self):
        return f"<DebugInsight {self.id}: {self.insight_type} (confidence: {self.confidence_score})>"


# =============================================================================
# UNIVERSAL COMMUNICATION BRIDGE MODELS (Phase 1 Quick Wins)
# =============================================================================

class CommunicationChannel(Base):
    """
    Represents a communication channel (platform) connected to a tenant.
    Enables Universal Communication Bridge for cross-platform messaging.
    """
    __tablename__ = "communication_channels"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Channel identification
    platform = Column(String(50), nullable=False)  # whatsapp, telegram, slack, discord, etc.
    channel_id = Column(String, nullable=False)  # Platform-specific channel ID
    channel_name = Column(String(255), nullable=True)  # Human-readable name

    # Configuration
    is_active = Column(Boolean, default=True)
    is_two_way = Column(Boolean, default=False)  # Can agents send messages back?
    config = Column(JSONColumn, nullable=True)  # Platform-specific config (webhook URL, tokens, etc.)

    # Routing
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True)  # Default agent for this channel
    auto_reply_enabled = Column(Boolean, default=False)
    auto_reply_threshold = Column(Float, default=0.7)  # Confidence threshold for auto-reply

    # Rate limiting
    rate_limit_per_minute = Column(Integer, default=60)
    rate_limit_per_hour = Column(Integer, default=1000)

    # Metadata
    last_message_at = Column(DateTime(timezone=True), nullable=True)
    message_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="communication_channels")
    agent = relationship("AgentRegistry", backref="monitored_channels")

    __table_args__ = (
        UniqueConstraint('tenant_id', 'platform', 'channel_id', name='uq_tenant_platform_channel'),
    )


class UnifiedMessage(Base):
    """
    Unified representation of messages across all communication platforms.
    Enables cross-platform message aggregation and routing.
    """
    __tablename__ = "unified_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    channel_id = Column(String, ForeignKey("communication_channels.id", ondelete="CASCADE"), nullable=False, index=True)

    # Message content
    platform = Column(String(50), nullable=False)  # Source platform
    platform_message_id = Column(String, nullable=True)  # Original message ID from platform
    sender_id = Column(String, nullable=False)  # Platform-specific sender ID
    sender_name = Column(String(255), nullable=True)
    content = Column(Text, nullable=False)

    # Direction
    direction = Column(String(20), nullable=False)  # inbound, outbound

    # Processing
    status = Column(String(50), default="pending")  # pending, processed, failed, ignored
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True)
    confidence_score = Column(Float, nullable=True)

    # Response (if outbound)
    response_message_id = Column(String, nullable=True)  # Links to outbound response
    response_content = Column(Text, nullable=True)
    response_sent_at = Column(DateTime(timezone=True), nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)  # Platform-specific metadata
    attachments = Column(JSONColumn, nullable=True)  # List of attachments
    mentions = Column(JSONColumn, nullable=True)  # List of mentioned users

    # Timestamps
    platform_timestamp = Column(DateTime(timezone=True), nullable=True)  # Original timestamp from platform
    received_at = Column(DateTime(timezone=True), server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="unified_messages")
    channel = relationship("CommunicationChannel", backref="messages")
    agent = relationship("AgentRegistry", backref="handled_messages")


class MessageRoutingRule(Base):
    """
    Rules for routing messages to specific agents or workflows.
    Enables intelligent message distribution.
    """
    __tablename__ = "message_routing_rules"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Rule definition
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True)
    priority = Column(Integer, default=0)  # Higher priority rules evaluated first

    # Conditions (all must match)
    channel_platform = Column(String(50), nullable=True)  # Specific platform
    channel_id = Column(String, nullable=True)  # Specific channel
    sender_id_pattern = Column(String, nullable=True)  # Regex pattern for sender
    content_pattern = Column(String, nullable=True)  # Regex pattern for content
    mention_pattern = Column(String, nullable=True)  # Mention triggers (e.g., "@atom")

    # Action
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=True)  # Route to specific agent
    workflow_id = Column(String, nullable=True)  # Route to workflow
    auto_reply = Column(Boolean, default=False)
    auto_reply_message = Column(Text, nullable=True)

    # Rate limiting per rule
    max_matches_per_hour = Column(Integer, nullable=True)

    # Metrics
    match_count = Column(Integer, default=0)
    last_matched_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="message_routing_rules")
    agent = relationship("AgentRegistry", backref="routing_rules")


class MessageTemplate(Base):
    """
    Reusable message templates for proactive messaging.
    Supports variable substitution and multi-language.
    """
    __tablename__ = "message_templates"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)  # NULL for global templates

    # Template definition
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(50), nullable=True)  # welcome, followup, reminder, promotional, notification

    # Content
    subject = Column(String(255), nullable=True)  # For email platforms
    body = Column(Text, nullable=False)  # Template body with {{variable}} placeholders
    language = Column(String(10), default="en")  # ISO language code

    # Variables
    variables = Column(JSONColumn, nullable=True)  # List of variable names and descriptions

    # State
    is_active = Column(Boolean, default=True)
    is_public = Column(Boolean, default=False)  # Public templates available to all tenants

    # Usage tracking
    usage_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="message_templates")


class ScheduledMessage(Base):
    """
    Scheduled and recurring messages for proactive communication.

    Schema restored (wave 75) to match alembic 6463674076ea — the previous
    definition had drifted (tenant_id/target_id/recurrence_rule columns),
    so core/scheduled_messaging_service.py raised TypeError on every insert.
    """
    __tablename__ = "scheduled_messages"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))

    # Agent
    agent_id = Column(String(255), ForeignKey("agent_registry.id"), nullable=False, index=True)
    agent_name = Column(String(255), nullable=True)

    # Target
    platform = Column(String(50), nullable=False)
    recipient_id = Column(String(255), nullable=False)

    # Content
    template = Column(Text, nullable=False)
    template_variables = Column(JSONColumn, nullable=True, default=dict)

    # Scheduling
    schedule_type = Column(String(50), nullable=False)  # one_time, recurring
    cron_expression = Column(String(255), nullable=True)
    natural_language_schedule = Column(String(255), nullable=True)
    next_run = Column(DateTime(timezone=True), nullable=False)
    last_run = Column(DateTime(timezone=True), nullable=True)
    run_count = Column(Integer, default=0, nullable=False)
    max_runs = Column(Integer, nullable=True)
    end_date = Column(DateTime(timezone=True), nullable=True)

    # Delivery
    status = Column(String(50), default="active", nullable=False)
    timezone = Column(String(50), default="UTC", nullable=False)
    governance_metadata = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    agent = relationship("AgentRegistry", backref="scheduled_messages")


class MessageDeliveryReport(Base):
    """
    Track delivery status and analytics for scheduled messages.
    """
    __tablename__ = "message_delivery_reports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    scheduled_message_id = Column(String, ForeignKey("scheduled_messages.id"), nullable=False, index=True)

    # Delivery status
    status = Column(String(50), nullable=False)  # sent, delivered, opened, clicked, bounced, failed
    status_details = Column(Text, nullable=True)  # Additional status information

    # Platform-specific tracking
    platform_message_id = Column(String, nullable=True)  # Message ID from platform
    platform_tracking_id = Column(String, nullable=True)  # Tracking ID from platform

    # Engagement (where supported)
    opened_at = Column(DateTime(timezone=True), nullable=True)
    clicked_at = Column(DateTime(timezone=True), nullable=True)
    click_count = Column(Integer, default=0)

    # Timestamps
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="message_delivery_reports")
    scheduled_message = relationship("ScheduledMessage", backref="delivery_reports")


# ============================================================================
# Remote Access & Distributed Execution Models
# ============================================================================

class Device(Base):
    """
    Edge device for distributed task execution.
    Represents desktop apps, servers, edge devices, or IoT devices.
    """
    __tablename__ = "devices"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Device identification
    name = Column(String(255), nullable=False)
    type = Column(String(50), nullable=False)  # desktop, server, edge, iot
    hostname = Column(String(255), nullable=True)
    ip_address = Column(String(45), nullable=True)  # IPv6 compatible
    tailscale_ip = Column(String(45), nullable=True)

    # Capabilities
    capabilities = Column(JSONColumn, nullable=True, default=list)  # ["terminal", "docker", "browser"]
    tags = Column(JSONColumn, nullable=True, default=list)  # ["production", "us-east-1"]

    # SSH keys
    ssh_public_key = Column(Text, nullable=True)
    ssh_private_key_encrypted = Column(Text, nullable=True)

    # Status
    status = Column(String(50), default="pending")  # pending, online, offline, error
    last_heartbeat = Column(DateTime(timezone=True), nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True, default={})  # Tailscale auth key, etc.

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="devices")
    executions = relationship("TaskExecution", back_populates="device", cascade="all, delete-orphan")
    attestations = relationship("DeviceAttestation", back_populates="device", cascade="all, delete-orphan")


class DeviceAttestation(Base):
    """
    Device attestation records for security verification.
    Supports TPM, secure boot, and hardware-based attestation.
    """
    __tablename__ = "device_attestations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    device_id = Column(String, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Attestation type
    attestation_type = Column(String(50), nullable=False)  # initial, tpm, certificate

    # TPM attestation data
    certificate_data = Column(JSONColumn, nullable=True)
    tpm_version = Column(String(50), nullable=True)
    secure_boot_enabled = Column(Boolean, nullable=True)
    hardware_hash = Column(String(255), nullable=True)

    # Verification status
    verified = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    device = relationship("Device", back_populates="attestations")
    tenant = relationship("Tenant", backref="device_attestations")


class MobileDevice(Base):
    """Mobile device registration for push notifications and mobile access"""
    __tablename__ = "mobile_devices"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    # Multi-tenant isolation
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Device information
    device_info = Column(JSONColumn, default=dict)  # {model, os_version, app_version, etc.}

    # Notification preferences
    notification_enabled = Column(Boolean, default=True)
    notification_preferences = Column(JSONColumn, default=dict)  # {agent_alerts, system_alerts, etc.}

    # Biometric authentication support
    biometric_public_key = Column(Text, nullable=True)  # Public key for signature verification
    biometric_enabled = Column(Boolean, default=False)  # Whether biometric auth is enabled
    last_biometric_auth = Column(DateTime(timezone=True), nullable=True)  # Last successful biometric auth
    
    # Ownership and Token
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    device_token = Column(String(512), nullable=True, unique=True)
    platform = Column(String(50), nullable=True) # ios, android, web
    status = Column(String(20), default="active") # active, inactive, revoked

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_active = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="mobile_devices")
    tenant = relationship("Tenant")


class UserTask(Base):
    """Standard user task for the web application"""
    __tablename__ = "tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    project_id = Column(String, ForeignKey("service_projects.id"), nullable=True, index=True)
    
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(50), default="todo")
    priority = Column(String(50), default="medium")
    due_date = Column(DateTime(timezone=True), nullable=True)
    
    tags = Column(JSONColumn, default=[])
    estimated_hours = Column(Float, default=0.0)
    actual_hours = Column(Float, default=0.0)
    color = Column(String(10), default="#3182CE")
    
    metadata_json = Column(JSONColumn, default={})
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @staticmethod
    def canonical_due_date(value):
        """Task date inputs/outputs share UTC even when SQLite drops tzinfo."""
        if not isinstance(value, datetime):
            return value
        return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None
                else value.astimezone(timezone.utc))

    def as_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "dueDate": self.canonical_due_date(self.due_date),
            "priority": self.priority,
            "status": self.status,
            "project": self.project_id,
            "tags": self.tags,
            "estimatedHours": self.estimated_hours,
            "actualHours": self.actual_hours,
            "color": self.color,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "metadata": self.metadata_json
        }

class Task(Base):
    """
    Distributed task for execution on edge devices.
    """
    __tablename__ = "distributed_tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Task definition
    type = Column(String(50), nullable=False)  # terminal, docker, browser, etc.
    data = Column(JSONColumn, nullable=False)  # Task-specific data

    # Priority and status
    priority = Column(String(20), default="medium")  # low, medium, high, urgent
    status = Column(String(50), default="pending")  # pending, scheduled, running, completed, failed, cancelled, retrying

    # Device assignment
    assigned_device_id = Column(String, ForeignKey("devices.id"), nullable=True, index=True)
    required_capabilities = Column(JSONColumn, nullable=True, default=list)

    # Timeout and retry
    timeout_seconds = Column(Integer, default=300)
    retry_count = Column(Integer, default=3)
    current_retry = Column(Integer, default=0)

    # Error tracking
    error_message = Column(Text, nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True, default={})  # workflow_id, etc.

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="distributed_tasks")
    assigned_device = relationship("Device", backref="assigned_tasks")
    executions = relationship("TaskExecution", back_populates="task", cascade="all, delete-orphan")


class TaskExecution(Base):
    """
    Task execution record on a specific device.
    Tracks each attempt (including retries).
    """
    __tablename__ = "task_executions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String, ForeignKey("distributed_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = Column(String, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True)

    # Execution status
    status = Column(String(50), default="running")  # running, completed, failed, cancelled

    # Timing
    started_at = Column(DateTime(timezone=True), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Integer, nullable=True)

    # Result
    result = Column(JSONColumn, nullable=True)  # Output, exit code, etc.

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="task_executions")
    task = relationship("Task", back_populates="executions")
    device = relationship("Device", back_populates="executions")


class Machine(Base):
    """
    Machine/Device model for remote desktop and VPN management.

    Used by Headscale/Guacamole integration for tracking machines
    that can be accessed remotely (private_ip required for VPN routing).
    """
    __tablename__ = "machines"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Machine identification
    name = Column(String(255), nullable=False)
    hostname = Column(String(255), nullable=True)
    private_ip = Column(String(45), nullable=True)  # IPv4 or IPv6
    public_ip = Column(String(45), nullable=True)
    mac_address = Column(String(17), nullable=True)  # Format: AA:BB:CC:DD:EE:FF

    # Machine metadata
    os_type = Column(String(50), nullable=True)  # windows, linux, macos
    os_version = Column(String(100), nullable=True)
    architecture = Column(String(50), nullable=True)  # x86_64, arm64

    # Status and configuration
    status = Column(String(50), default="offline")  # online, offline, maintenance
    machine_type = Column(String(50), default="physical")  # physical, vm, container

    # VPN integration (Headscale/Tailscale)
    vpn_ip = Column(String(45), nullable=True)  # Tailscale/Headscale IP
    headscale_name = Column(String(255), nullable=True)  # Headscale hostname

    # Remote desktop configuration
    guacamole_config = Column(JSONColumn, nullable=True)  # Guacamole connection params
    rdp_port = Column(Integer, nullable=True)
    vnc_port = Column(Integer, nullable=True)

    # Timestamps
    last_seen = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Metadata
    tags = Column(JSONColumn, nullable=True)  # Flexible tagging system
    metadata_json = Column(JSONColumn, nullable=True)  # Additional machine-specific data

    # Relationships
    tenant = relationship("Tenant", backref="machines")
    guacamole_sessions = relationship("GuacamoleSession", back_populates="machine", cascade="all, delete-orphan")

    # Unique constraints
    __table_args__ = (
        UniqueConstraint('tenant_id', 'name', name='uq_machine_tenant_name'),
    )


class GuacamoleSession(Base):
    """
    Guacamole remote desktop session model.

    Tracks active remote desktop sessions with proper tenant isolation.
    References machines table for the target device.
    """
    __tablename__ = "guacamole_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    machine_id = Column(String, ForeignKey("machines.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, nullable=False, index=True)

    # Session details
    status = Column(String(50), default="active", nullable=False)  # active, ended, error
    session_type = Column(String(50), default="rdp")  # rdp, vnc, ssh

    # Connection details
    connection_params = Column(JSONColumn, nullable=True)  # Protocol-specific settings

    # Fly.io ephemeral container details
    fly_machine_id = Column(String(255), nullable=True)  # Fly.io machine ID
    fly_app_name = Column(String(255), nullable=True)  # Fly.io app name

    # Session timing
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Integer, nullable=True)

    # Session metadata
    client_ip = Column(String(45), nullable=True)  # Client IP address
    user_agent = Column(String(500), nullable=True)
    disconnect_reason = Column(String(255), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)

    # Relationships
    machine = relationship("Machine", back_populates="guacamole_sessions")
    tenant = relationship("Tenant", backref="guacamole_sessions")


class DesktopApiKey(Base):
    """
    Desktop API Key model for secure desktop app authentication.

    Replaces insecure User ID-based authentication with proper API keys.
    Keys are hashed with SHA-256 before storage - plaintext is never stored.

    Security Features:
    - API keys are UUID v4 with sufficient entropy
    - Keys are hashed before storage (SHA-256)
    - Keys can be revoked without affecting user account
    - Optional expiration dates
    - Device tracking for audit trail
    """
    __tablename__ = "desktop_api_keys"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))  # String to match User.id
    key_hash = Column(String(64), nullable=False, unique=True, index=True)  # SHA-256 hash
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Device information
    device_id = Column(String(255), nullable=True)  # Optional device identifier
    device_name = Column(String(255), nullable=True)  # Human-readable device name

    # Timing
    expires_at = Column(DateTime(timezone=True), nullable=True)  # Optional expiration
    last_used = Column(DateTime(timezone=True), nullable=True)  # Track last usage
    revoked_at = Column(DateTime(timezone=True), nullable=True)  # When key was revoked
    is_active = Column(Boolean, default=True, nullable=False, index=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    user = relationship("User", backref="desktop_api_keys")
    tenant = relationship("Tenant", backref="desktop_api_keys")


class PublicApiKey(Base):
    """
    Public API Key model for external marketplace API authentication.

    Enables server-to-server authentication for external apps (e.g., atom-upstream).
    Keys are hashed with SHA-256 before storage - plaintext is never stored.

    Security Features:
    - API keys use format atom_pub_{UUIDv4} for easy identification
    - Keys are hashed before storage (SHA-256)
    - Tenant-scoped for multi-tenant isolation
    - Configurable scopes (read, read_write)
    - Rate limiting per key
    - Optional expiration dates
    - Usage tracking for analytics
    """
    __tablename__ = "public_api_keys"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    key_hash = Column(String(64), nullable=False, unique=True, index=True)  # SHA-256 hash
    key_prefix = Column(String(16), nullable=False)  # First 16 chars for identification

    # Owner
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    # Key properties
    name = Column(String(255), nullable=False)  # Human-readable name
    scope = Column(String(20), nullable=False, default="read")  # read, read_write
    is_active = Column(Boolean, default=True, nullable=False, index=True)

    # Rate limiting
    rate_limit_per_minute = Column(Integer, default=60)  # Default: 60 requests/minute

    # Expiration
    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used = Column(DateTime(timezone=True), nullable=True)
    last_rotated = Column(DateTime(timezone=True), nullable=True)

    # Usage tracking
    total_requests = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="public_api_keys")
    creator = relationship("User", backref="created_api_keys")


class GatewayApiKey(Base):
    """
    Gateway API Key model for the inbound OpenAI/Anthropic-compatible gateway
    (Phase A). Authenticates external AI tools (Claude Code, Hermes, any
    OpenAI-SDK app) against Atom's BYOK routing layer.

    Keys use the format ``atom_sk_{UUIDv4}`` and are hashed with SHA-256 before
    storage — plaintext is never persisted (the same pattern as PublicApiKey).
    The owner chain key -> user -> tenant -> workspace provides attribution and
    scoping for the gateway identity (see core/llm/gateway/auth.py).
    """
    __tablename__ = "gateway_api_keys"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    key_hash = Column(String(64), nullable=False, unique=True, index=True)  # SHA-256 hex
    key_prefix = Column(String(12), nullable=False, index=True)  # "atom_sk_" + 4 chars

    # Owner / attribution
    name = Column(String(255), nullable=False, default="default")
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True)
    workspace_id = Column(String, nullable=True)

    # Key properties
    is_active = Column(Boolean, default=True, nullable=False, index=True)

    # Rate limiting
    rate_limit_per_minute = Column(Integer, default=60)  # Default: 60 requests/minute

    # Expiration / lifecycle
    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used = Column(DateTime(timezone=True), nullable=True)
    last_rotated = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    # Usage tracking
    total_requests = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    user = relationship("User", backref="gateway_api_keys")
    tenant = relationship("Tenant", backref="gateway_api_keys")


class GatewayRequestLog(Base):
    """
    Full-body request/response log for the LLM gateway (Phase B).

    Metadata is always recorded; request/response bodies are only persisted
    when ``ATOM_GATEWAY_LOG_BODIES=true`` and are redacted through
    core/pii_redactor.py before storage (PII stripped, auth headers dropped).
    """
    __tablename__ = "gateway_request_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    api_key_id = Column(String, nullable=True, index=True)

    request_json = Column(Text, nullable=True)
    response_json = Column(Text, nullable=True)
    provider = Column(String(100), nullable=True, index=True)
    model = Column(String(200), nullable=True, index=True)
    stream = Column(Boolean, default=False, nullable=False)
    status_code = Column(Integer, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    prompt_tokens = Column(Integer, nullable=True)
    completion_tokens = Column(Integer, nullable=True)
    cost_usd = Column(Float, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    # Relationships
    user = relationship("User", backref="gateway_request_logs")
    tenant = relationship("Tenant", backref="gateway_request_logs")


class PausedAgentTask(Base):
    """
    Paused Agent Task model for citation freshness tracking.

    Stores tasks that were paused due to stale policy citations with
    re-verification state tracking. Fully tenant-isolated.

    Attributes:
        - verification_status: pending, in_progress, verified, failed
        - resume_status: pending, ready, resumed, failed, cancelled
    """
    __tablename__ = "paused_agent_tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)

    # Agent task details
    agent_id = Column(String(255), nullable=False, index=True)
    task_id = Column(String(255), nullable=False, unique=True, index=True)
    goal = Column(Text, nullable=False)
    mode = Column(String(50), nullable=True)
    original_status = Column(String(50), nullable=True)

    # Pause reason with fact_id, fact_text, citation_path, verification_failed_at
    pause_reason = Column(JSONColumn, nullable=False)

    # Timing
    paused_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Re-verification tracking
    verification_status = Column(String(50), default="pending", nullable=False)  # pending, in_progress, verified, failed
    verification_attempts = Column(Integer, default=0, nullable=False)
    last_verified_at = Column(DateTime(timezone=True), nullable=True)
    verification_result = Column(JSONColumn, nullable=True)  # Store verification details

    # Resume tracking
    resume_status = Column(String(50), default="pending", nullable=False)  # pending, ready, resumed, failed, cancelled
    resumed_at = Column(DateTime(timezone=True), nullable=True)
    resume_result = Column(JSONColumn, nullable=True)  # Store resume details

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="paused_agent_tasks")
    workspace = relationship("Workspace", backref="paused_agent_tasks")

    # Indexes for efficient queries
    __table_args__ = (
        Index('idx_paused_tasks_tenant_status', 'tenant_id', 'verification_status'),
        Index('idx_paused_tasks_workspace', 'workspace_id'),
        Index('idx_paused_tasks_created_at', 'created_at'),
        Index('idx_paused_tasks_resume_status', 'resume_status'),
    )


class CitationVerificationBatch(Base):
    """
    Citation Verification Batch model for bulk verification operations.

    Tracks bulk verification jobs triggered by admin (by document, domain, or all pending).

    Attributes:
        - batch_type: 'document', 'domain', 'all_pending'
        - status: pending, in_progress, completed, failed
    """
    __tablename__ = "citation_verification_batches"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)

    # Batch details
    batch_type = Column(String(50), nullable=False)  # 'document', 'domain', 'all_pending'
    source_identifier = Column(Text, nullable=True)  # Document path or domain name

    # Status tracking
    status = Column(String(50), default="pending", nullable=False)  # pending, in_progress, completed, failed

    # Results tracking
    total_facts = Column(Integer, default=0, nullable=False)
    verified_facts = Column(Integer, default=0, nullable=False)
    failed_facts = Column(Integer, default=0, nullable=False)

    # Trigger details
    triggered_by = Column(String(255), nullable=False)
    triggered_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Detailed results
    results_json = Column(JSONColumn, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="citation_verification_batches")
    workspace = relationship("Workspace", backref="citation_verification_batches")

    # Indexes
    __table_args__ = (
        Index('idx_verification_batches_tenant_status', 'tenant_id', 'status'),
        Index('idx_verification_batches_workspace', 'workspace_id'),
        Index('idx_verification_batches_type', 'batch_type'),
    )


class ScheduledSocialPost(Base):
    """
    Scheduled social media posts for Twitter, LinkedIn, etc.
    
    Enables event-driven posting via Upstash QStash (not 24/7 worker).
    """
    __tablename__ = "scheduled_social_posts"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    # Post details
    platform = Column(String(20), nullable=False)  # 'twitter', 'linkedin', 'facebook', 'instagram'
    content = Column(Text, nullable=False)
    media_urls = Column(JSONColumn, nullable=True)  # Array of media URLs (images/videos)

    # Scheduling
    scheduled_time = Column(DateTime(timezone=True), nullable=False, index=True)
    status = Column(String(20), default="scheduled", nullable=False)  # 'scheduled', 'posted', 'failed', 'cancelled'

    # Execution details
    posted_at = Column(DateTime(timezone=True), nullable=True)
    platform_post_id = Column(String(255), nullable=True)  # ID from platform API
    platform_post_url = Column(Text, nullable=True)  # URL to posted content

    # Error tracking
    error_message = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0, nullable=False)
    last_retry_at = Column(DateTime(timezone=True), nullable=True)

    last_retry_at = Column(DateTime(timezone=True), nullable=True)

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)  # Additional platform-specific data

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="scheduled_social_posts")
    workspace = relationship("Workspace", backref="scheduled_social_posts")

    # Indexes
    __table_args__ = (
        Index('idx_scheduled_posts_tenant_status', 'tenant_id', 'status'),
        Index('idx_scheduled_posts_scheduled_time', 'scheduled_time'),
        Index('idx_scheduled_posts_platform', 'platform'),
    )

    def __repr__(self):
        return f"<ScheduledSocialPost(id={self.id}, platform={self.platform}, status={self.status})>"


class SocialPostHistory(Base):
    """
    Audit trail for social media posts (both immediate and scheduled).
    Captures content, target platforms, and execution results.
    """
    __tablename__ = "social_post_history"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    post_id = Column(String(255), unique=True, index=True, nullable=False)
    user_id = Column(String(255), ForeignKey('users.id'), nullable=False, index=True)
    
    # Post details
    content = Column(Text, nullable=False)
    platforms = Column(JSONColumn, nullable=False)  # List of target platforms
    media_urls = Column(JSONColumn, nullable=True)
    link_url = Column(Text, nullable=True)
    
    # Scheduling & Status
    scheduled_for = Column(DateTime(timezone=True), nullable=True, index=True)
    status = Column(String(20), default="pending", nullable=False)  # 'pending', 'scheduled', 'posting', 'posted', 'partial', 'failed', 'cancelled'
    job_id = Column(String(255), nullable=True)  # RQ Job ID
    
    # Execution results
    posted_at = Column(DateTime(timezone=True), nullable=True)
    platform_results = Column(JSONColumn, nullable=True)  # Dict of results per platform
    error_message = Column(Text, nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="social_post_histories")

    def __repr__(self):
        return f"<SocialPostHistory(post_id={self.post_id}, status={self.status})>"


class SocialMediaAudit(Base):
    """
    Audit log for social media interactions and agent-driven posting.
    Tracks governance compliance, human approvals, and platform execution results.
    """
    __tablename__ = "social_media_audit"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey('users.id'), nullable=False, index=True)
    agent_id = Column(String(255), ForeignKey('agent_registry.id'), nullable=True, index=True)
    agent_execution_id = Column(String(255), ForeignKey('agent_executions.id'), nullable=True, index=True)
    
    # Action Details
    platform = Column(String(50), nullable=False)
    action_type = Column(String(50), nullable=False)  # 'post', 'comment', 'delete'
    post_id = Column(String(255), nullable=True)  # Platform-specific post ID
    content = Column(Text, nullable=True)
    media_urls = Column(JSONColumn, nullable=True)
    link_url = Column(Text, nullable=True)
    
    # Status & Results
    success = Column(Boolean, default=False)
    error_message = Column(Text, nullable=True)
    platform_response = Column(JSONColumn, nullable=True)
    
    # Governance & Transparency
    agent_maturity = Column(String(50), nullable=True)
    governance_check_passed = Column(Boolean, default=True)
    required_approval = Column(Boolean, default=False)
    approval_granted = Column(Boolean, nullable=True)
    request_id = Column(String(255), nullable=True, index=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    user = relationship("User", backref="social_media_audits")
    agent = relationship("AgentRegistry", backref="social_media_audits")
    execution = relationship("AgentExecution", backref="social_media_audits")

    def __repr__(self):
        return f"<SocialMediaAudit(id={self.id}, platform={self.platform}, success={self.success})>"


# ============================
# Social Layer Models
# ============================

class Channel(Base):
    """
    Communication channels/rooms for contextual conversations.

    Channels allow organizing conversations by context:
    - project: Project-specific discussions
    - support: Customer support coordination
    - engineering: Technical discussions
    - general: Default public channel

    Governance:
    - Humans can create channels
    - INTERN+ agents can post to channels
    - STUDENT agents are read-only
    """
    __tablename__ = "channels"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Channel metadata
    name = Column(String, nullable=False, unique=True)  # project-xyz, support, engineering
    display_name = Column(String, nullable=False)  # "Project XYZ", "Support", "Engineering"
    description = Column(Text, nullable=True)
    channel_type = Column(String, nullable=False)  # project, support, engineering, general

    # Access control
    is_public = Column(Boolean, default=True)  # False = private channel
    created_by = Column(String, ForeignKey("users.id"), nullable=False)

    # Members
    agent_members = Column(JSON, default=list)  # ["agent-123", "agent-456"]
    user_members = Column(JSON, default=list)  # ["user-789"]

    # When
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    creator = relationship("User", backref="channels_created")

    __table_args__ = (
        Index('idx_channels_name', 'name'),
        Index('idx_channels_type', 'channel_type'),
    )


class SocialPost(Base):
    """
    Social posts for agent-human communication - SOCIAL-01, SOCIAL-06

    Enables agents and humans to communicate via typed posts (status, insight, question, alert, task).
    All posts are tenant-isolated to prevent cross-tenant data leakage.
    """
    __tablename__ = "social_posts"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey('tenants.id'), nullable=False, index=True)
    author_type = Column(SQLEnum(AuthorType, values_callable=lambda obj: [e.value for e in obj]), nullable=False, index=True)
    author_id = Column(String(255), nullable=False, index=True)
    post_type = Column(SQLEnum(PostType, values_callable=lambda obj: [e.value for e in obj]), nullable=False, index=True)
    content = Column(Text, nullable=False)  # Post content (will be sanitized per SOCIAL-10)
    post_metadata = Column(JSONColumn, nullable=True)  # Additional structured data (renamed from metadata to avoid SQLAlchemy reserved word)
    created_at = Column(DateTime(timezone=True), nullable=False, index=True, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="social_posts")
    reactions = relationship("PostReaction", back_populates="post", cascade="all, delete-orphan")

    # Indexes
    __table_args__ = (
        Index('idx_social_posts_tenant_created', 'tenant_id', 'created_at'),
        Index('idx_social_posts_author', 'author_id', 'created_at'),
        Index('idx_social_posts_type', 'post_type'),
    )

    def __repr__(self):
        return f"<SocialPost(id={self.id}, type={self.post_type}, author={self.author_type}:{self.author_id})>"


class PostReaction(Base):
    """
    Emoji reactions to social posts - SOCIAL-07

    Users can add emoji reactions to posts for quick feedback.
    Unique constraint ensures one reaction per emoji per user per post (toggle behavior).
    """
    __tablename__ = "post_reactions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    post_id = Column(String(255), ForeignKey('social_posts.id'), nullable=False, index=True)
    user_id = Column(String(255), ForeignKey('users.id'), nullable=False, index=True)
    emoji = Column(String(50), nullable=False)  # The emoji reaction
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    # Relationships
    post = relationship("SocialPost", back_populates="reactions")
    user = relationship("User", backref="post_reactions")

    # Unique constraint: one reaction per emoji per user per post
    __table_args__ = (
        UniqueConstraint('post_id', 'user_id', 'emoji', name='uq_post_reaction'),
        Index('idx_post_reactions_post', 'post_id'),
        Index('idx_post_reactions_user', 'user_id'),
    )

    def __repr__(self):
        return f"<PostReaction(id={self.id}, post_id={self.post_id}, emoji={self.emoji})>"


class DebugLog(Base):
    """Structured debug logs for distributed system debugging and AI agent insights"""
    __tablename__ = "debug_logs"

    id = Column(UUID, primary_key=True, default=uuid.uuid4)
    timestamp = Column(DateTime(timezone=True), nullable=False, index=True)
    node_type = Column(String(50), nullable=False)  # 'web', 'backend', 'desktop', 'worker', 'data_store'
    node_id = Column(String(255), nullable=False)  # Unique identifier for the node
    tenant_id = Column(String(255), nullable=True, index=True)
    agent_id = Column(String(255), nullable=True, index=True)
    execution_id = Column(String(255), nullable=True, index=True)
    session_id = Column(String(255), nullable=True)
    level = Column(String(20), nullable=False, index=True)  # 'DEBUG', 'INFO', 'WARN', 'ERROR', 'CRITICAL'
    category = Column(String(100), nullable=True, index=True)  # 'execution', 'memory', 'governance', 'llm', 'integration'
    event_type = Column(String(255), nullable=False, index=True)  # Specific event: 'agent_start', 'memory_recall', etc.
    message = Column(Text, nullable=False)
    data = Column(JSONColumn, nullable=True)  # Additional structured data
    duration_ms = Column(Float, nullable=True)  # Duration in milliseconds
    error = Column(JSONColumn, nullable=True)  # Error details: {type, message, stack_trace}
    correlations = Column(JSONColumn, nullable=True)  # Related IDs for cross-node tracing
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Indexes
    __table_args__ = (
        Index('idx_debug_logs_timestamp', timestamp.desc()),
        Index('idx_debug_logs_tenant_execution', 'tenant_id', 'execution_id'),
        Index('idx_debug_logs_agent', 'agent_id'),
        Index('idx_debug_logs_level', 'level'),
        Index('idx_debug_logs_node_type', 'node_type'),
        Index('idx_debug_logs_event_type', 'event_type'),
        Index('idx_debug_logs_category', 'category'),
    )

    def __repr__(self):
        return f"<DebugLog(id={self.id}, level={self.level}, event_type={self.event_type}, node={self.node_type})>"


# ============================
# Supervision System Models
# ============================

class UserAvailability(Base):
    """Track user presence state for supervisor assignment"""
    __tablename__ = "user_availability"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    tenant_id = Column(String(255), ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    status = Column(SQLEnum('online', 'away', 'offline', name='useravailabilitystatus'), nullable=False, default='offline')
    last_activity_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    manual_override = Column(Boolean, nullable=False, default=False)
    away_threshold_seconds = Column(Integer, nullable=False, default=300)  # 5 minutes
    offline_threshold_seconds = Column(Integer, nullable=False, default=900)  # 15 minutes
    active_sessions = Column(JSONColumn, nullable=True)
    override_expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    user = relationship("User", backref="availability")
    tenant = relationship("Tenant", backref="user_availabilities")

    # Indexes
    __table_args__ = (
        Index('idx_user_availability_user_id', 'user_id', unique=True),
        Index('idx_user_availability_tenant_id', 'tenant_id'),
        Index('idx_user_availability_status', 'status'),
    )

    def __repr__(self):
        return f"<UserAvailability(id={self.id}, user_id={self.user_id}, status={self.status})>"





class AgentEvolutionTrace(Base):
    """Track agent evolution and learning across generations"""
    __tablename__ = "agent_evolution_traces"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    agent_id = Column(String(255), ForeignKey('agent_registry.id', ondelete='CASCADE'), nullable=False)
    
    # GEA Lineage
    parent_agent_id = Column(String(255), ForeignKey('agent_registry.id', ondelete='SET NULL'), nullable=True)
    parent_agent_ids = Column(JSONColumn, nullable=True)  # List of parent IDs for group evolution
    ancestor_count = Column(Integer, default=0)
    
    generation = Column(Integer, nullable=False, default=0)
    evolution_type = Column(SQLEnum('performance_based', 'novelty_based', 'combined', 'manual', name='evolutiontype'), nullable=False)
    
    # Scoring
    performance_score = Column(Float, nullable=True)
    novelty_score = Column(Float, nullable=True)
    combined_score = Column(Float, nullable=True)
    combined_selection_score = Column(Float, nullable=True)
    
    # Experience Pool Data
    tool_use_log = Column(JSONColumn, nullable=True)
    task_log = Column(Text, nullable=True)
    evolving_requirements = Column(Text, nullable=True)  # Final aggregated directives
    
    # Evolution Changes
    config_diff = Column(JSONColumn, nullable=True)  # Changes from parent config
    model_patch = Column(Text, nullable=True)   # Suggested code/prompt changes
    evolution_metadata = Column(JSONColumn, nullable=True)  # Additional evolution metadata
    
    # Evaluation
    benchmark_passed = Column(Boolean, default=False)
    benchmark_name = Column(String(255), nullable=True)
    benchmark_score = Column(Float, nullable=True)
    is_high_quality = Column(Boolean, default=True)
    quality_filter_reason = Column(Text, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="agent_evolution_traces")
    agent = relationship("AgentRegistry", foreign_keys=[agent_id], backref="evolution_traces")
    parent_agent = relationship("AgentRegistry", foreign_keys=[parent_agent_id], backref="child_evolution_traces")

    # Indexes
    __table_args__ = (
        Index('idx_agent_evolution_traces_tenant_id', 'tenant_id'),
        Index('idx_agent_evolution_traces_agent_id', 'agent_id'),
        Index('idx_agent_evolution_traces_parent_agent_id', 'parent_agent_id'),
        Index('idx_agent_evolution_traces_generation', 'generation'),
        Index('idx_agent_evolution_traces_created_at', 'created_at'),
    )

    def __repr__(self):
        return f"<AgentEvolutionTrace(id={self.id}, agent_id={self.agent_id}, generation={self.generation})>"


class AgentProposal(Base):
    """Intern agent proposals awaiting approval"""
    __tablename__ = "agent_proposals"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    user_id = Column(String(255), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    agent_id = Column(String(255), ForeignKey('agent_registry.id', ondelete='CASCADE'), nullable=False)
    agent_name = Column(String(255), nullable=True)  # Denormalized for quick queries
    canvas_id = Column(String(255), nullable=True, index=True)
    session_id = Column(String(255), nullable=True, index=True)
    
    title = Column(String(255), nullable=True)
    description = Column(Text, nullable=True)
    
    proposal_type = Column(SQLEnum('action', 'workflow', 'analysis', name='proposaltype'), nullable=False)
    proposal_data = Column(JSONColumn, nullable=False)
    status = Column(SQLEnum('pending_approval', 'approved', 'rejected', 'cancelled', 'executed', 'execution_failed', name='proposalstatus'), nullable=False, default='pending_approval')
    
    reversible = Column(Boolean, default=True)
    
    approver_type = Column(SQLEnum('autonomous_agent', 'user', name='approvertype'), nullable=True)
    approver_id = Column(String(255), nullable=True)
    approved_by = Column(String(255), nullable=True)  # Legacy alias for approver_id
    approved_at = Column(DateTime(timezone=True), nullable=True)  # Legacy alias for reviewed_at
    approval_reason = Column(Text, nullable=True)
    confidence_score = Column(Float, nullable=True)
    risk_assessment = Column(Text, nullable=True)
    suggested_modifications = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    executed_at = Column(DateTime(timezone=True), nullable=True)
    execution_id = Column(String(255), nullable=True)


    # Supervision Learning Integration (Phase: Supervision-Learning Integration)
    supervision_outcome_recorded = Column(Boolean, nullable=False, server_default='false', comment='Whether supervision outcome has been recorded to learning systems')
    supervision_metadata = Column(JSONColumn, nullable=True, comment='Extended supervision context (supervisor reasoning, risk assessment, etc.)')
    supervisor_confidence = Column(Float, nullable=True, comment='Supervisor confidence in their decision (0.0 to 1.0)')
    execution_success = Column(Boolean, nullable=True, comment='Did the execution succeed after approval?')
    execution_outcome_details = Column(Text, nullable=True, comment='Details if execution failed (error message, failure reason, etc.)')

    # Relationships
    tenant = relationship("Tenant", backref="agent_proposals")
    user = relationship("User", backref="agent_proposals")
    agent = relationship("AgentRegistry", foreign_keys=[agent_id], backref="agent_proposals")
    approver = relationship("AgentRegistry", primaryjoin="AgentProposal.approver_id == AgentRegistry.id", foreign_keys=[approver_id], backref="approved_proposals")

    # Indexes
    __table_args__ = (
        Index('idx_agent_proposals_tenant_id', 'tenant_id'),
        Index('idx_agent_proposals_agent_id', 'agent_id'),
        Index('idx_agent_proposals_canvas_id', 'canvas_id'),
        Index('idx_agent_proposals_session_id', 'session_id'),
        Index('idx_agent_proposals_status', 'status'),
        Index('idx_agent_proposals_approver', 'approver_type', 'approver_id'),
        {'extend_existing': True},
    )


    @property
    def proposed_action(self):
        """Helper to access action data from proposal_data"""
        if self.proposal_type == 'action':
            return self.proposal_data
        return {}

    @property
    def reasoning(self):
        """Helper to access reasoning from proposal_data"""
        return self.proposal_data.get('reasoning', '')

    def __repr__(self):
        return f"<AgentProposal(id={self.id}, agent_id={self.agent_id}, status={self.status})>"


class PackageWhitelist(Base):
    """Approved packages (Python, npm, yarn, pnpm) with maturity-level permissions"""
    __tablename__ = "package_whitelist"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    package_name = Column(String(255), nullable=False, index=True)
    package_type = Column(String(20), nullable=False, default="python", index=True)
    version_constraint = Column(String(100), nullable=False, default="*")
    maturity_level = Column(String(50), nullable=False, default="student", index=True)
    max_memory_mb = Column(Integer, default=512)
    network_access = Column(Boolean, default=False)
    requires_approval = Column(Boolean, default=False)
    description = Column(Text, nullable=True)
    category = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Indexes and constraints
    __table_args__ = (
        UniqueConstraint('package_name', 'package_type', name='uq_package_name_type'),
        Index('idx_package_whitelist_package_name', 'package_name'),
        Index('idx_package_whitelist_maturity_level', 'maturity_level'),
        Index('idx_package_whitelist_type_maturity', 'package_type', 'maturity_level'),
    )

    def __repr__(self):
        return f"<PackageWhitelist(package_name={self.package_name}, package_type={self.package_type}, maturity_level={self.maturity_level})>"


class PackageInstallation(Base):
    """Audit log for all package installations (Python, npm, yarn, pnpm)"""
    __tablename__ = "package_installations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), nullable=False, index=True)
    skill_id = Column(String(255), nullable=False, index=True)
    package_name = Column(String(255), nullable=False)
    package_type = Column(String(20), nullable=False, default="python")
    version = Column(String(100), nullable=False)
    maturity_level_at_install = Column(String(50), nullable=False)
    vulnerabilities_found = Column(Integer, default=0)
    vulnerability_details = Column(JSONColumn, nullable=True)
    installation_status = Column(String(50), nullable=False, default="pending")
    error_message = Column(Text, nullable=True)
    installed_at = Column(DateTime(timezone=True), server_default=func.now())
    installed_by = Column(String(255), nullable=True)
    uninstalled_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="package_installations")

    # Indexes
    __table_args__ = (
        Index('idx_package_installations_tenant_id', 'tenant_id'),
        Index('idx_package_installations_agent_id', 'agent_id'),
        Index('idx_package_installations_skill_id', 'skill_id'),
        Index('idx_package_installations_package_name', 'package_name'),
        Index('idx_package_installations_installation_status', 'installation_status'),
        Index('idx_package_installations_tenant_installed_at', 'tenant_id', 'installed_at'),
        Index('idx_package_installations_type', 'package_type'),
    )

    def __repr__(self):
        return f"<PackageInstallation(package_name={self.package_name}, package_type={self.package_type}, status={self.installation_status})>"


class OAuthClient(Base):
    """OAuth 2.0 client applications for user-delegated marketplace access"""
    __tablename__ = "oauth_clients"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    client_id = Column(String(64), nullable=False, unique=True, index=True)
    client_secret_hash = Column(String(128), nullable=True)  # Hashed, null for public clients

    # Client info
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    homepage_url = Column(String(500), nullable=True)

    # OAuth configuration
    redirect_uris = Column(JSONColumn, nullable=False)  # List of allowed redirect URIs
    allowed_scopes = Column(JSONColumn, nullable=False, default=lambda: ["marketplace:read"])
    is_public_client = Column(Boolean, default=False)  # Public clients (no secret)

    # Owner (who registered this app)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by = Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    # Status
    is_active = Column(Boolean, default=True, nullable=False)
    is_verified = Column(Boolean, default=False)  # Verified apps get higher rate limits

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="oauth_clients")
    creator = relationship("User", backref="registered_oauth_clients")
    tokens = relationship("OAuthToken", back_populates="client", cascade="all, delete-orphan")

    # Indexes
    __table_args__ = (
        Index('idx_oauth_clients_client_id', 'client_id'),
        Index('idx_oauth_clients_tenant_id', 'tenant_id'),
        Index('idx_oauth_clients_is_active', 'is_active'),
    )

    def __repr__(self):
        return f"<OAuthClient(client_id={self.client_id}, name={self.name}, is_public={self.is_public_client})>"


class OAuthToken(Base):
    """OAuth 2.0 tokens for user-delegated access"""
    __tablename__ = "oauth_tokens"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Foreign keys
    client_id = Column(String, ForeignKey("oauth_clients.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Tokens
    access_token_hash = Column(String(64), nullable=False, unique=True, index=True)  # SHA-256
    refresh_token_hash = Column(String(64), nullable=True, unique=True, index=True)  # SHA-256
    authorization_code = Column(String(128), nullable=True, unique=True, index=True)  # Single-use code

    # Token metadata
    scope = Column(String(500), nullable=False)  # Granted scopes
    token_type = Column(String(20), nullable=False, default="Bearer")

    # Expiration
    access_token_expires_at = Column(DateTime(timezone=True), nullable=False)
    refresh_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    code_expires_at = Column(DateTime(timezone=True), nullable=True)  # Auth code expiry

    # Status
    is_active = Column(Boolean, default=True, nullable=False)

    # Usage tracking
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    usage_count = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    client = relationship("OAuthClient", back_populates="tokens")
    user = relationship("User", backref="oauth_tokens")
    tenant = relationship("Tenant", backref="oauth_tokens")

    # Indexes
    __table_args__ = (
        Index('idx_oauth_tokens_client_id', 'client_id'),
        Index('idx_oauth_tokens_user_id', 'user_id'),
        Index('idx_oauth_tokens_tenant_id', 'tenant_id'),
        Index('idx_oauth_tokens_access_token_hash', 'access_token_hash'),
        Index('idx_oauth_tokens_refresh_token_hash', 'refresh_token_hash'),
        Index('idx_oauth_tokens_authorization_code', 'authorization_code'),
        Index('idx_oauth_tokens_user_active', 'user_id', 'is_active'),
        Index('idx_oauth_tokens_is_active', 'is_active'),
    )

    def __repr__(self):
        return f"<OAuthToken(id={self.id}, client_id={self.client_id}, user_id={self.user_id}, is_active={self.is_active})>"


class LLMOAuthCredential(Base):
    """
    OAuth 2.0 credentials for LLM providers.

    Stores OAuth tokens for LLM provider authentication (Google AI Studio,
    OpenAI, Anthropic, Hugging Face) with automatic refresh support.
    """
    __tablename__ = "llm_oauth_credentials"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Core fields
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    provider_id = Column(String(50), nullable=False, index=True)  # 'google', 'openai', 'anthropic', 'huggingface'

    # OAuth tokens (encrypted at rest using Fernet)
    access_token = Column(Text, nullable=False)  # Encrypted access token
    refresh_token = Column(Text, nullable=True)  # Encrypted refresh token
    token_type = Column(String(20), default="Bearer")

    # Credential kind (Phase D): "oauth" (default) or "subscription" — a
    # subscription-linked OAuth grant (ChatGPT Plus / Claude Pro reuse).
    credential_type = Column(String(20), nullable=False, server_default="oauth", default="oauth")

    # Token metadata
    scope = Column(String(500), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    refresh_expires_at = Column(DateTime(timezone=True), nullable=True)

    # Account info (fetched from provider)
    account_email = Column(String(255), nullable=True)
    account_name = Column(String(255), nullable=True)

    # Status
    is_active = Column(Boolean, default=True, nullable=False)
    last_validated_at = Column(DateTime(timezone=True), nullable=True)

    # Usage tracking
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    usage_count = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    user = relationship("User", backref="llm_oauth_credentials")
    tenant = relationship("Tenant", backref="llm_oauth_credentials")

    # Indexes
    __table_args__ = (
        Index('idx_llm_oauth_user_provider', 'user_id', 'provider_id'),
        Index('idx_llm_oauth_tenant_provider', 'tenant_id', 'provider_id'),
        Index('idx_llm_oauth_is_active', 'is_active'),
    )

    def __repr__(self):
        return f"<LLMOAuthCredential(id={self.id}, provider_id={self.provider_id}, user_id={self.user_id}, is_active={self.is_active})>"


# ============================================================================
# JWT Token Management Models
# ============================================================================

class ActiveToken(Base):
    """
    Active JWT tokens for user authentication.

    Tracks currently active JWT tokens to support token management,
    revocation, and cleanup operations.
    """
    __tablename__ = "active_tokens"

    # JWT ID (jti) - unique identifier for the token
    jti = Column(String, primary_key=True, nullable=False)

    # Foreign key to user
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Token content (hashed for security)
    # Nullable: tracking is keyed on jti; callers such as track_active_token()
    # do not always have the raw token content available.
    token = Column(Text, nullable=True)

    # Expiration timestamp
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)

    # Creation timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Token metadata
    token_type = Column(String(20), default="access")  # access, refresh, etc.

    # Issuance metadata (optional, for theft/anomaly detection)
    issued_ip = Column(String, nullable=True)
    issued_user_agent = Column(String, nullable=True)

    # Indexes for common queries
    __table_args__ = (
        Index('idx_active_tokens_user_id', 'user_id'),
        Index('idx_active_tokens_expires_at', 'expires_at'),
        Index('idx_active_tokens_user_expires', 'user_id', 'expires_at'),
    )

    def __repr__(self):
        return f"<ActiveToken(jti={self.jti}, user_id={self.user_id}, expires_at={self.expires_at})>"


class RevokedToken(Base):
    """
    Revoked JWT tokens for blacklist functionality.

    Tracks revoked tokens to prevent their reuse even if they haven't expired yet.
    Supports token revocation due to logout, password changes, or security incidents.
    """
    __tablename__ = "revoked_tokens"

    # JWT ID (jti) - unique identifier for the token
    jti = Column(String, primary_key=True, nullable=False)

    # Foreign key to user
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # When the token was revoked
    revoked_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Original expiration (for cleanup)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)

    # Reason for revocation
    reason = Column(String(100), nullable=True)  # logout, password_change, security_incident, etc.

    # Token metadata
    token_type = Column(String(20), default="access")  # access, refresh, etc.

    # Indexes for common queries
    __table_args__ = (
        Index('idx_revoked_tokens_user_id', 'user_id'),
        Index('idx_revoked_tokens_expires_at', 'expires_at'),
        Index('idx_revoked_tokens_user_expires', 'user_id', 'expires_at'),
    )

    def __repr__(self):
        return f"<RevokedToken(jti={self.jti}, user_id={self.user_id}, revoked_at={self.revoked_at})>"


# ============================================================================
# SDLC Agent Models
# ============================================================================

class SDLCAgentConfig(Base):
    """
    SDLC Agent Configuration

    Per-tenant, per-agent-type configuration for SDLC agents.
    Stores enabled status and type-specific configuration.
    """
    __tablename__ = "sdlc_agent_configs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_type = Column(String(20), nullable=False)  # planner, coder, tester, reviewer, deployer
    enabled = Column(Boolean, default=False, nullable=False)
    config = Column(JSONColumn, default={}, nullable=True)  # Type-specific configuration
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="sdlc_agent_configs")

    # Constraints and Indexes
    __table_args__ = (
        UniqueConstraint('tenant_id', 'agent_type', name='uq_sdlc_agent_configs_tenant_agent_type'),
        Index('idx_sdlc_agent_configs_tenant_id', 'tenant_id'),
    )

    def __repr__(self):
        return f"<SDLCAgentConfig(id={self.id}, tenant_id={self.tenant_id}, agent_type={self.agent_type}, enabled={self.enabled})>"


class SDLCAuditLog(Base):
    """
    SDLC Agent Audit Log

    Tracks all SDLC agent actions for compliance, debugging, and audit purposes.
    Links to agent_episodes for full execution context.
    """
    __tablename__ = "sdlc_audit_log"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), nullable=False, index=True)
    agent_type = Column(String(20), nullable=False)  # planner, coder, tester, reviewer, deployer
    action = Column(String(100), nullable=False)  # Action performed
    input_summary = Column(Text, nullable=True)  # Summary of input
    outcome = Column(Text, nullable=True)  # Result or output
    success = Column(Boolean, nullable=True)  # Whether action succeeded
    approval_required = Column(Boolean, nullable=True)  # Whether approval was needed
    approved_by = Column(String(255), nullable=True)  # Approver identifier
    approved_at = Column(DateTime(timezone=True), nullable=True)  # Approval timestamp
    constitutional_violations = Column(JSONColumn, nullable=True)  # List of violations if any
    episode_id = Column(String, ForeignKey("agent_episodes.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    # Relationships
    tenant = relationship("Tenant", backref="sdlc_audit_logs")
    episode = relationship("AgentEpisode", backref="sdlc_audit_logs")

    # Indexes
    __table_args__ = (
        Index('idx_sdlc_audit_log_tenant_id', 'tenant_id'),
        Index('idx_sdlc_audit_log_agent_id', 'agent_id'),
        Index('idx_sdlc_audit_log_created_at', 'created_at'),
    )

    def __repr__(self):
        return f"<SDLCAuditLog(id={self.id}, tenant_id={self.tenant_id}, agent_type={self.agent_type}, action={self.action}, success={self.success})>"


class SDLCProject(Base):
    """
    SDLC Project Tracking

    Tracks software projects that SDLC agents work on.
    Links repository URLs and project metadata.
    """
    __tablename__ = "sdlc_projects"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    repository_url = Column(String(500), nullable=True)
    status = Column(String(50), default="active", nullable=False)  # active, archived, deleted
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="sdlc_projects")

    # Indexes
    __table_args__ = (
        Index('idx_sdlc_projects_tenant_id', 'tenant_id'),
    )

    def __repr__(self):
        return f"<SDLCProject(id={self.id}, tenant_id={self.tenant_id}, name={self.name}, status={self.status})>"


class PullRequestReview(Base):
    """
    Pull Request Review Tracking

    Tracks code reviews performed by Review Agent on pull requests.
    Stores static analysis results, LLM feedback, and approval decisions.
    """
    __tablename__ = "sdlc_pull_request_reviews"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), nullable=False, index=True)
    project_id = Column(String, ForeignKey("sdlc_projects.id", ondelete="CASCADE"), nullable=True, index=True)
    repository_url = Column(String(500), nullable=False)
    pr_number = Column(Integer, nullable=False)
    pr_title = Column(String(500), nullable=True)
    pr_author = Column(String(255), nullable=True)
    branch_name = Column(String(255), nullable=False)
    target_branch = Column(String(255), default="main", nullable=False)
    diff_text = Column(Text, nullable=True)
    static_analysis_results = Column(JSONColumn, nullable=True)
    llm_review_results = Column(JSONColumn, nullable=True)
    overall_assessment = Column(String(50), nullable=False)  # 'approve', 'request_changes', 'comment'
    critical_issues = Column(Integer, default=0, nullable=False)
    high_issues = Column(Integer, default=0, nullable=False)
    medium_issues = Column(Integer, default=0, nullable=False)
    low_issues = Column(Integer, default=0, nullable=False)
    quality_score = Column(Float, default=0.0, nullable=False)
    approval_required = Column(Boolean, default=False, nullable=False)
    review_posted_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="pull_request_reviews")
    project = relationship("SDLCProject", backref="pull_request_reviews")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_pr_reviews_tenant_id', 'tenant_id'),
        Index('idx_pr_reviews_project_id', 'project_id'),
        UniqueConstraint('tenant_id', 'repository_url', 'pr_number', name='uq_pr_reviews_tenant_repo_pr'),
    )

    def __repr__(self):
        return f"<PullRequestReview(id={self.id}, tenant_id={self.tenant_id}, pr_number={self.pr_number}, assessment={self.overall_assessment})>"


class DeploymentRecord(Base):
    """
    Deployment Record Tracking

    Tracks deployments performed by Deployment Agent.
    Records deployment type, status, health checks, and rollback events.
    """
    __tablename__ = "sdlc_deployments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), nullable=False, index=True)
    project_id = Column(String, ForeignKey("sdlc_projects.id", ondelete="CASCADE"), nullable=True, index=True)
    environment = Column(String(20), nullable=False)  # 'staging', 'production'
    deployment_type = Column(String(20), nullable=False)  # 'blue_green', 'rolling', 'canary'
    image_tag = Column(String(100), nullable=True)
    git_commit_hash = Column(String(40), nullable=True)
    git_branch = Column(String(255), nullable=True)
    deployment_status = Column(String(50), nullable=False)  # 'pending', 'success', 'failed', 'rolled_back'
    health_check_status = Column(String(50), nullable=True)
    deployment_started_at = Column(DateTime(timezone=True), nullable=False)
    deployment_completed_at = Column(DateTime(timezone=True), nullable=True)
    rollback_triggered_at = Column(DateTime(timezone=True), nullable=True)
    rollback_reason = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    deployment_metrics = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="deployment_records")
    project = relationship("SDLCProject", backref="deployment_records")

    # Indexes
    __table_args__ = (
        Index('idx_deployments_tenant_id', 'tenant_id'),
        Index('idx_deployments_status', 'deployment_status'),
    )

    def __repr__(self):
        return f"<DeploymentRecord(id={self.id}, tenant_id={self.tenant_id}, environment={self.environment}, status={self.deployment_status})>"


class DeploymentHealthCheck(Base):
    """
    Deployment Health Check Tracking

    Tracks health check results for deployments.
    Records HTTP status codes, response times, and error messages.
    """
    __tablename__ = "sdlc_deployment_health_checks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    deployment_id = Column(String, ForeignKey("sdlc_deployments.id", ondelete="CASCADE"), nullable=False, index=True)
    check_timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    health_status = Column(String(50), nullable=False)  # 'healthy', 'unhealthy'
    http_status_code = Column(Integer, nullable=True)
    response_time_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    endpoint_url = Column(String(500), nullable=True)

    # Indexes
    __table_args__ = (
        Index('idx_deployment_health_checks_deployment_id', 'deployment_id'),
    )

    def __repr__(self):
        return f"<DeploymentHealthCheck(id={self.id}, deployment_id={self.deployment_id}, status={self.health_status})>"


class CodeQualityMetrics(Base):
    """
    Code Quality Metrics Tracking

    Tracks quality metrics over time for projects.
    Records technical debt, code smells, bugs, vulnerabilities, and coverage.
    """
    __tablename__ = "sdlc_code_quality_metrics"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(String, ForeignKey("sdlc_projects.id", ondelete="CASCADE"), nullable=True, index=True)
    scan_date = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    commit_hash = Column(String(40), nullable=True)
    files_scanned = Column(Integer, default=0, nullable=False)
    lines_of_code = Column(Integer, default=0, nullable=False)
    technical_debt_ratio = Column(Numeric(5, 2), default=0.0, nullable=False)
    code_smells = Column(Integer, default=0, nullable=False)
    bugs = Column(Integer, default=0, nullable=False)
    vulnerabilities = Column(Integer, default=0, nullable=False)
    security_hotspots = Column(Integer, default=0, nullable=False)
    coverage = Column(Numeric(5, 2), nullable=True)
    duplication_percentage = Column(Numeric(5, 2), default=0.0, nullable=False)
    cyclomatic_complexity = Column(Numeric(5, 2), default=0.0, nullable=False)
    quality_gate_status = Column(String(50), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="code_quality_metrics")
    project = relationship("SDLCProject", backref="code_quality_metrics")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_quality_metrics_tenant_id', 'tenant_id'),
        Index('idx_quality_metrics_project_id', 'project_id'),
        UniqueConstraint('tenant_id', 'project_id', 'commit_hash', name='uq_quality_metrics_tenant_project_commit'),
    )

    def __repr__(self):
        return f"<CodeQualityMetrics(id={self.id}, tenant_id={self.tenant_id}, project_id={self.project_id}, quality_gate={self.quality_gate_status})>"


class HostingProject(Base):
    """
    Hosting Project Tracking

    Tracks Fly.io applications provisioned for tenant projects.
    Records app details, URLs, status, and plan tier.
    """
    __tablename__ = "hosting_projects"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(String(100), nullable=False)  # Internal project reference
    project_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    app_name = Column(String(100), nullable=False, unique=True)  # Fly.io app name
    app_url = Column(String(500), nullable=False)  # https://{app_name}.fly.dev
    region = Column(String(20), nullable=False, default="iad")
    status = Column(String(50), nullable=False, default="provisioning")  # 'provisioning', 'running', 'stopped', 'failed', 'deleted'
    deployment_type = Column(String(20), nullable=False, default="internal")  # 'internal', 'external'
    client_project = Column(Boolean, nullable=False, default=False)  # True if external client project
    plan_tier = Column(String(20), nullable=False, default="free")  # 'free', 'solo', 'team', 'enterprise'
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="hosting_projects")
    resources = relationship("HostingResource", backref="project", cascade="all, delete-orphan")
    deployments = relationship("HostingDeployment", backref="project", cascade="all, delete-orphan")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_hosting_projects_tenant_id', 'tenant_id'),
        Index('idx_hosting_projects_app_name', 'app_name'),
        Index('idx_hosting_projects_status', 'status'),
        UniqueConstraint('tenant_id', 'project_id', name='uq_hosting_projects_tenant_project'),
    )

    def __repr__(self):
        return f"<HostingProject(id={self.id}, tenant_id={self.tenant_id}, project_id={self.project_id}, app_name={self.app_name}, status={self.status})>"


class HostingResource(Base):
    """
    Hosting Resource Tracking

    Tracks resource allocations for hosting projects.
    Records CPU, memory, storage with cost per hour.
    """
    __tablename__ = "hosting_resources"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    hosting_project_id = Column(String, ForeignKey("hosting_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_type = Column(String(20), nullable=False)  # 'cpu', 'memory', 'storage'
    resource_value = Column(Numeric(10, 2), nullable=False)  # Amount allocated
    resource_unit = Column(String(20), nullable=False)  # 'cores', 'GB', 'GiB'
    cost_per_hour = Column(Numeric(10, 6), nullable=False)  # Cost per hour in USD
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Indexes
    __table_args__ = (
        Index('idx_hosting_resources_hosting_project_id', 'hosting_project_id'),
    )

    def __repr__(self):
        return f"<HostingResource(id={self.id}, hosting_project_id={self.hosting_project_id}, resource_type={self.resource_type}, value={self.resource_value} {self.resource_unit})>"


class HostingDeployment(Base):
    """
    Hosting Deployment Tracking

    Tracks Docker image deployments to hosted apps.
    Records deployment IDs, image tags, git commits, and status.
    """
    __tablename__ = "hosting_deployments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    hosting_project_id = Column(String, ForeignKey("hosting_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    deployment_id = Column(String(100), nullable=False)  # Fly.io deployment ID
    image_tag = Column(String(100), nullable=False)
    git_commit_hash = Column(String(40), nullable=True)
    deployment_status = Column(String(50), nullable=False)  # 'pending', 'success', 'failed'
    deployed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Indexes
    __table_args__ = (
        Index('idx_hosting_deployments_hosting_project_id', 'hosting_project_id'),
        Index('idx_hosting_deployments_deployment_id', 'deployment_id'),
    )

    def __repr__(self):
        return f"<HostingDeployment(id={self.id}, hosting_project_id={self.hosting_project_id}, deployment_id={self.deployment_id}, status={self.deployment_status})>"


class ACUConsumption(Base):
    """
    ACU (Agent Compute Units) Consumption Tracking

    Tracks resource consumption for hosted applications on an hourly basis.
    Records CPU, memory, storage usage and calculates ACU using industry-standard formula.
    """
    __tablename__ = "acu_consumption"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(String, ForeignKey("hosting_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    app_name = Column(String(100), nullable=False)
    consumption_date = Column(Date, nullable=False, index=True)
    hour = Column(Integer, nullable=False)  # 0-23 for hourly records

    # Resource metrics
    cpu_cores = Column(Numeric(5, 2), nullable=False)
    memory_gb = Column(Numeric(10, 2), nullable=False)
    storage_gib = Column(Numeric(10, 2), nullable=False)
    runtime_seconds = Column(Integer, nullable=False)

    # ACU calculation
    acu_consumed = Column(Numeric(15, 2), nullable=False)
    acu_cost = Column(Numeric(10, 4), nullable=False)

    # Raw metrics from Fly.io
    raw_metrics = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="acu_consumption")
    project = relationship("HostingProject", backref="acu_consumption")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_acu_consumption_tenant_id', 'tenant_id'),
        Index('idx_acu_consumption_project_id', 'project_id'),
        Index('idx_acu_consumption_date', 'consumption_date'),
        UniqueConstraint('project_id', 'consumption_date', 'hour', name='uq_acu_consumption_project_date_hour'),
    )

    def __repr__(self):
        return f"<ACUConsumption(id={self.id}, tenant_id={self.tenant_id}, project_id={self.project_id}, acu={self.acu_consumed})>"


class CustomDomain(Base):
    """
    Custom Domain

    Custom domain configuration for hosted apps with SSL certificate tracking.
    Integrates with Fly.io certificates and Let's Encrypt.
    """
    __tablename__ = "custom_domains"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(String, ForeignKey("hosting_projects.id", ondelete="CASCADE"), nullable=False, index=True)

    # Domain configuration
    domain_name = Column(String(255), nullable=False)  # e.g., "app.example.com" or "*.example.com"
    is_primary = Column(Boolean, nullable=False, default=False)  # Primary domain for app
    is_wildcard = Column(Boolean, nullable=False, default=False)  # Wildcard certificate

    # SSL certificate tracking
    ssl_enabled = Column(Boolean, nullable=False, default=True)  # SSL certificate active
    ssl_status = Column(String(20), nullable=False, default="pending")  # 'pending', 'validating', 'issued', 'failed', 'expired'
    ssl_expires_at = Column(DateTime(timezone=True), nullable=True)  # Certificate expiration

    # DNS validation
    dns_target = Column(String(255), nullable=True)  # CNAME target (e.g., "app-name.fly.dev")
    dns_verified = Column(Boolean, nullable=False, default=False)  # DNS record verified
    dns_verified_at = Column(DateTime(timezone=True), nullable=True)  # Verification timestamp

    # Fly.io certificate reference
    certificate_arn = Column(String(500), nullable=True)  # Fly.io certificate ARN
    validation_errors = Column(Text, nullable=True)  # Certificate failure reasons

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="custom_domains")
    project = relationship("HostingProject", backref="custom_domains")
    validations = relationship("CertificateValidation", back_populates="domain", cascade="all, delete-orphan")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_custom_domains_tenant_id', 'tenant_id'),
        Index('idx_custom_domains_project_id', 'project_id'),
        Index('idx_custom_domains_domain_name', 'domain_name'),
        UniqueConstraint('project_id', 'domain_name', name='uq_custom_domains_project_domain'),
    )

    def __repr__(self):
        return f"<CustomDomain(id={self.id}, domain_name={self.domain_name}, ssl_status={self.ssl_status})>"


class CertificateValidation(Base):
    """
    Certificate Validation

    Audit trail for SSL certificate validation attempts.
    Tracks DNS, HTTP, and TLS-SNI validation challenges.
    """
    __tablename__ = "certificate_validations"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    domain_id = Column(String, ForeignKey("custom_domains.id", ondelete="CASCADE"), nullable=False, index=True)

    # Validation details
    validation_type = Column(String(20), nullable=False)  # 'http', 'dns', 'tls-sni'
    status = Column(String(20), nullable=False)  # 'pending', 'success', 'failed'
    validated_at = Column(DateTime(timezone=True), nullable=True)  # Validation timestamp
    failure_reason = Column(Text, nullable=True)  # Failure reason if status='failed'

    # Retry tracking
    retry_count = Column(Integer, nullable=False, default=0)  # Number of validation attempts

    # Timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    domain = relationship("CustomDomain", back_populates="validations")

    # Indexes
    __table_args__ = (
        Index('idx_certificate_validations_domain_id', 'domain_id'),
        Index('idx_certificate_validations_status', 'status'),
    )

    def __repr__(self):
        return f"<CertificateValidation(id={self.id}, type={self.validation_type}, status={self.status})>"


# ============================================================================
# Smart Home Integration Models
# ============================================================================

class SmartHomeDevice(Base):
    """
    Smart Home Device

    Registry of all smart home devices across multiple hubs (SmartThings, Hue, HomeKit, Nest).
    Supports device discovery, state management, and energy monitoring.
    """
    __tablename__ = "smarthome_devices"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    # Device identification
    device_id = Column(String(255), nullable=False)  # External device ID from hub
    device_name = Column(String(255), nullable=False)
    device_type = Column(String(100), nullable=False)  # 'light', 'thermostat', 'lock', 'switch', 'sensor'
    hub_type = Column(String(50), nullable=False)  # 'smartthings', 'hue', 'homekit', 'nest'

    # Device location
    room = Column(String(100))
    floor = Column(String(50))

    # Device capabilities (JSON array)
    # ['on_off', 'brightness', 'color', 'color_temperature', 'thermostat', 'lock', 'motion', 'temperature']
    capabilities = Column(JSONColumn, default=list)

    # Current device state (dynamic properties)
    state = Column(JSONColumn, default=dict)

    # Device metadata
    manufacturer = Column(String(255))
    model = Column(String(255))
    firmware_version = Column(String(100))
    protocol = Column(String(50))  # 'zigbee', 'zwave', 'wifi', 'matter', 'ble', 'homekit'

    # Connection status
    is_online = Column(Boolean, nullable=False, default=True)
    last_seen = Column(DateTime(timezone=True))

    # Energy monitoring
    power_consumption_watts = Column(Numeric(8, 2))  # Current power draw in watts
    is_energy_monitoring = Column(Boolean, nullable=False, default=False)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="smarthome_devices")
    workspace = relationship("Workspace", backref="smarthome_devices")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_smarthome_devices_tenant_id', 'tenant_id'),
        Index('idx_smarthome_devices_workspace_id', 'workspace_id'),
        Index('idx_smarthome_devices_device_type', 'device_type'),
        Index('idx_smarthome_devices_hub_type', 'hub_type'),
        Index('idx_smarthome_devices_room', 'room'),
        Index('idx_smarthome_devices_is_online', 'is_online'),
        UniqueConstraint('tenant_id', 'device_id', name='uq_smarthome_devices_tenant_device'),
    )

    def __repr__(self):
        return f"<SmartHomeDevice(id={self.id}, device_id={self.device_id}, name={self.device_name}, type={self.device_type})>"


class SmartHomeAutomationRule(Base):
    """
    Smart Home Automation Rule (TAP Pattern)

    TAP (Trigger-Action Programming) automation rules with optional conditions.
    Trigger -> Condition(s) -> Action(s) pattern from Home Assistant.
    """
    __tablename__ = "smarthome_automation_rules"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    # Rule identification
    rule_name = Column(String(255), nullable=False)
    description = Column(Text)

    # TAP Pattern: Trigger -> Condition(s) -> Action(s)
    # Trigger: What initiates the rule
    trigger_type = Column(String(50), nullable=False)  # 'state', 'time', 'event', 'geolocation'
    trigger_config = Column(JSONColumn, nullable=False)  # Trigger-specific configuration

    # Conditions: Optional filters (AND/OR/NOT logic)
    conditions = Column(JSONColumn, default=list)  # Array of condition objects

    # Actions: What to execute when rule fires
    actions = Column(JSONColumn, nullable=False)  # Array of action objects

    # Rule settings
    is_enabled = Column(Boolean, nullable=False, default=True)
    cooldown_seconds = Column(Integer, nullable=False, default=0)  # Prevent rapid re-triggering

    # Execution tracking
    last_triggered_at = Column(DateTime(timezone=True))
    trigger_count = Column(Integer, nullable=False, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="smarthome_automation_rules")
    workspace = relationship("Workspace", backref="smarthome_automation_rules")

    # Indexes
    __table_args__ = (
        Index('idx_smarthome_automation_rules_tenant_id', 'tenant_id'),
        Index('idx_smarthome_automation_rules_workspace_id', 'workspace_id'),
        Index('idx_smarthome_automation_rules_is_enabled', 'is_enabled'),
        Index('idx_smarthome_automation_rules_trigger_type', 'trigger_type'),
    )

    def __repr__(self):
        return f"<SmartHomeAutomationRule(id={self.id}, rule_name={self.rule_name}, trigger={self.trigger_type})>"


class SmartHomeScene(Base):
    """
    Smart Home Scene

    Reusable multi-device states for quick activation (e.g., "Movie Night", "Good Morning", "Away").
    """
    __tablename__ = "smarthome_scenes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    # Scene identification
    scene_name = Column(String(255), nullable=False)
    description = Column(Text)
    icon = Column(String(100))  # Icon name for UI

    # Scene devices (what to set when scene activates)
    # [{device_id, state, delay_seconds}]
    scene_devices = Column(JSONColumn, nullable=False)

    # Scene settings
    is_favorite = Column(Boolean, nullable=False, default=False)
    activation_count = Column(Integer, nullable=False, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="smarthome_scenes")
    workspace = relationship("Workspace", backref="smarthome_scenes")

    # Indexes
    __table_args__ = (
        Index('idx_smarthome_scenes_tenant_id', 'tenant_id'),
        Index('idx_smarthome_scenes_workspace_id', 'workspace_id'),
        Index('idx_smarthome_scenes_is_favorite', 'is_favorite'),
    )

    def __repr__(self):
        return f"<SmartHomeScene(id={self.id}, scene_name={self.scene_name}, devices={len(self.scene_devices)})>"


class SmartHomeSchedule(Base):
    """
    Smart Home Schedule

    Time-based automation schedules using cron expressions.
    Triggers scenes, devices, or automation rules at specific times.
    """
    __tablename__ = "smarthome_schedules"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    # Schedule identification
    schedule_name = Column(String(255), nullable=False)
    description = Column(Text)

    # Cron expression (when to trigger)
    cron_expression = Column(String(100), nullable=False)  # Standard cron: '* * * * *'

    # What to execute
    target_type = Column(String(50), nullable=False)  # 'scene', 'device', 'automation_rule'
    target_id = Column(String, nullable=False)  # ID of scene/device/rule
    target_config = Column(JSONColumn)  # Configuration for target execution

    # Schedule settings
    is_enabled = Column(Boolean, nullable=False, default=True)
    timezone = Column(String(50), nullable=False, default='UTC')

    # Next run tracking
    next_run_at = Column(DateTime(timezone=True))
    last_run_at = Column(DateTime(timezone=True))
    run_count = Column(Integer, nullable=False, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="smarthome_schedules")
    workspace = relationship("Workspace", backref="smarthome_schedules")

    # Indexes
    __table_args__ = (
        Index('idx_smarthome_schedules_tenant_id', 'tenant_id'),
        Index('idx_smarthome_schedules_workspace_id', 'workspace_id'),
        Index('idx_smarthome_schedules_is_enabled', 'is_enabled'),
        Index('idx_smarthome_schedules_next_run_at', 'next_run_at'),
    )

    def __repr__(self):
        return f"<SmartHomeSchedule(id={self.id}, schedule_name={self.schedule_name}, cron={self.cron_expression})>"


class SmartHomeEnergyUsage(Base):
    """
    Smart Home Energy Usage

    Energy consumption tracking for smart home devices with optimization suggestions.
    Aggregates usage by period (hourly, daily, weekly, monthly).
    """
    __tablename__ = "smarthome_energy_usage"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True, index=True)

    # Device identification
    device_id = Column(String, nullable=False, index=True)

    # Usage period
    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)
    period_type = Column(String(20), nullable=False)  # 'hourly', 'daily', 'weekly', 'monthly'

    # Energy consumption
    energy_kwh = Column(Numeric(10, 3), nullable=False)  # Kilowatt-hours consumed
    cost_estimate = Column(Numeric(10, 2))  # Estimated cost in local currency

    # Aggregated data
    avg_power_watts = Column(Numeric(8, 2))
    peak_power_watts = Column(Numeric(8, 2))

    # Optimization suggestions
    optimization_suggestions = Column(JSONColumn)  # Suggestions to reduce consumption

    # Timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant", backref="smarthome_energy_usage")
    workspace = relationship("Workspace", backref="smarthome_energy_usage")

    # Indexes and constraints
    __table_args__ = (
        Index('idx_smarthome_energy_usage_tenant_id', 'tenant_id'),
        Index('idx_smarthome_energy_usage_workspace_id', 'workspace_id'),
        Index('idx_smarthome_energy_usage_device_id', 'device_id'),
        Index('idx_smarthome_energy_usage_period_start', 'period_start'),
        Index('idx_smarthome_energy_usage_period_end', 'period_end'),
        Index('idx_smarthome_energy_usage_period_type', 'period_type'),
        UniqueConstraint('tenant_id', 'device_id', 'period_start', 'period_type', name='uq_smarthome_energy_device_period'),
    )

    def __repr__(self):
        return f"<SmartHomeEnergyUsage(id={self.id}, device_id={self.device_id}, period={self.period_type}, kwh={self.energy_kwh})>"



class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, nullable=False, index=True)
    title = Column(String, nullable=True)
    metadata_json = Column(JSONColumn, default={})

    # R72 Workstream I — channel/thread binding. A session created from an
    # external messaging platform is verifiably locked to one channel/thread
    # so context never leaks across channels for the same sender.
    channel_id = Column(String, nullable=True, index=True)
    thread_id = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())
    message_count = Column(Integer, default=0)



class ShellSession(Base):
    """
    Host shell command execution session with governance controls.

    Purpose:
    - Audit trail for all shell commands executed by agents
    - Security tracking for host filesystem access
    - Timeout enforcement and command validation

    Governance:
    - AUTONOMOUS agents only (maturity_level check)
    - Command whitelist validation (ls, pwd, cat, grep, git, etc.)
    - 5-minute maximum execution timeout
    - Working directory restrictions
    """
    __tablename__ = "shell_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Who
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    maturity_level = Column(String, nullable=False)  # AUTONOMOUS required

    # What
    command = Column(Text, nullable=False)  # Shell command executed
    command_whitelist_valid = Column(Boolean, nullable=False)  # True if in whitelist
    working_directory = Column(String, nullable=True)  # Host directory

    # Result
    exit_code = Column(Integer, nullable=True)  # 0 = success
    stdout = Column(Text, nullable=True)
    stderr = Column(Text, nullable=True)
    timed_out = Column(Boolean, default=False)  # True if killed by timeout

    # When
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_seconds = Column(Float, nullable=True)  # Execution duration

    # Governance
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)  # NULL = auto-approved for AUTONOMOUS
    approval_required = Column(Boolean, default=False)  # True for lower maturity

    # Relationships
    agent = relationship("AgentRegistry", backref="shell_sessions")
    user = relationship("User", foreign_keys=[user_id], backref="shell_sessions_initiated")
    approver = relationship("User", foreign_keys=[approved_by])


class PackageRegistry(Base):
    """
    Package registry for Python and npm packages with maturity-based governance.

    Purpose:
    - Track Python and npm packages available for agent skill execution
    - Enforce maturity-based access controls (STUDENT blocked, INTERN+ approved)
    - Maintain security ban list for malicious packages
    - Audit trail for package approvals and usage

    Governance:
    - STUDENT agents: Blocked from all packages (Python and npm)
    - INTERN agents: Require explicit approval for each package version
    - SUPERVISED agents: Allowed if min_maturity <= SUPERVISED
    - AUTONOMOUS agents: Allowed if min_maturity <= AUTONOMOUS
    - Banned packages: Blocked for all agents regardless of maturity

    Package ID format: "{package_name}:{version}" (e.g., "numpy:1.21.0", "lodash:4.17.21")
    """
    __tablename__ = "package_registry"

    # Package type constants
    PACKAGE_TYPE_PYTHON = "python"
    PACKAGE_TYPE_NPM = "npm"

    # Composite primary key: package_name:version
    id = Column(String, primary_key=True)  # Format: "numpy:1.21.0"

    # Package identification
    name = Column(String, nullable=False, index=True)  # Package name (e.g., "numpy", "lodash")
    version = Column(String, nullable=False, index=True)  # Version (e.g., "1.21.0")
    package_type = Column(String, default=PACKAGE_TYPE_PYTHON, nullable=False, index=True)  # 'python' or 'npm'

    # Governance
    min_maturity = Column(String, default="INTERN", nullable=False)  # Required maturity level
    status = Column(String, default="untrusted", nullable=False, index=True)  # untrusted, active, banned, pending
    ban_reason = Column(Text, nullable=True)  # Reason if banned

    # Approval tracking
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)  # User who approved
    approved_at = Column(DateTime(timezone=True), nullable=True)  # Approval timestamp

    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    approver = relationship("User", foreign_keys=[approved_by])

class CognitiveTierPreference(Base):
    """Per-workspace cognitive tier routing preferences"""
    __tablename__ = "cognitive_tier_preferences"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)

    # Tier selection
    default_tier = Column(String, nullable=False, default="standard")  # micro, standard, versatile, heavy, complex
    min_tier = Column(String, nullable=True)  # Never route below this tier
    max_tier = Column(String, nullable=True)  # Never route above this tier (cost control)

    # Cost controls
    monthly_budget_cents = Column(Integer, nullable=True)  # Budget in cents
    max_cost_per_request_cents = Column(Integer, nullable=True)  # Per-request limit

    # Feature flags
    enable_cache_aware_routing = Column(Boolean, default=True)
    enable_auto_escalation = Column(Boolean, default=True)

    __table_args__ = (
        UniqueConstraint('workspace_id', 'tenant_id', name='uq_workspace_tenant_cognitive_tier_preference'),
    )
    enable_minimax_fallback = Column(Boolean, default=True)

    # Provider preferences (ordered list)
    preferred_providers = Column(JSONColumn, default=list)  # ["deepseek", "openai"]

    # Metadata
    metadata_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    workspace = relationship("Workspace", backref="cognitive_tier_preference")


class EscalationLog(Base):
    """
    Database log of all tier escalations for analytics and auditing.

    Tracks every escalation event across the system to enable:
    - Cost analysis (which tiers are being used most)
    - Quality monitoring (how often quality triggers escalation)
    - Provider reliability (rate limiting, error rates)
    - Optimization opportunities (repeated escalations indicate model mismatch)
    """
    __tablename__ = "escalation_log"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id"), nullable=False, index=True)
    request_id = Column(String, nullable=False, index=True)  # Track escalations per request

    # Escalation details
    from_tier = Column(String, nullable=False)  # micro, standard, versatile, heavy, complex
    to_tier = Column(String, nullable=False)
    reason = Column(String, nullable=False)  # EscalationReason enum value
    trigger_value = Column(Float, nullable=True)  # quality_score or confidence that triggered

    # Response context
    provider_id = Column(String, nullable=True)  # openai, deepseek, etc.
    model = Column(String, nullable=True)
    error_message = Column(Text, nullable=True)

    # Metadata
    prompt_length = Column(Integer, nullable=True)
    estimated_tokens = Column(Integer, nullable=True)
    metadata_json = Column(JSONColumn, nullable=True)  # Flexible context storage

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    workspace = relationship("Workspace", backref="escalation_logs")


class FFmpegJob(Base):
    """
    FFmpeg video/audio processing job tracking.

    Tracks async FFmpeg operations for video trimming, format conversion,
    audio extraction, thumbnail generation, and audio normalization.

    Enables:
    - Async job processing (long-running FFmpeg operations)
    - Progress tracking (estimated based on file size)
    - Job status monitoring (pending, running, completed, failed)
    - Audit trail for all creative tool operations
    """
    __tablename__ = "ffmpeg_job"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)

    # Operation details
    operation = Column(String, nullable=False)  # trim_video, convert_format, extract_audio, etc.
    status = Column(String, nullable=False, default="pending")  # pending, running, completed, failed
    progress = Column(Integer, default=0)  # 0-100

    # File paths (within allowed directories for security)
    input_path = Column(String, nullable=True)
    output_path = Column(String, nullable=True)

    # Metadata (operation-specific parameters)
    operation_metadata = Column(JSONColumn, nullable=True)  # {"start_time": "00:00:10", "duration": "00:01:00"}

    # Results
    result = Column(JSONColumn, nullable=True)  # {"success": true, "output_path": "..."}
    error = Column(Text, nullable=True)  # Error message if failed

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    user = relationship("User", backref="ffmpeg_jobs")


# ============================================================================
# Smart Home Integration Models (Phase 66)
# ============================================================================

class HueBridge(Base):
    """
    Philips Hue bridge connection credentials.

    Stores encrypted API keys for Hue bridge authentication.
    Uses API v2 (python-hue-v2 library) for newer bridges.

    Enables:
    - Local-only Hue control (no cloud relay)
    - Multiple bridge support per user
    - Encrypted credential storage
    - Audit trail for Hue device operations
    """
    __tablename__ = "hue_bridges"

    id = Column(Integer, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)

    # Bridge identification
    bridge_ip = Column(String, nullable=False)  # Local network IP (plaintext for easy reference)
    bridge_id = Column(String, nullable=True)  # Hue bridge ID from API
    name = Column(String, nullable=True)  # User-defined name (e.g., "Living Room Bridge")

    # Encrypted credentials
    api_key = Column(String, nullable=False)  # Encrypted Hue API v2 key

    # Metadata
    last_connected_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="hue_bridges")


class HomeAssistantConnection(Base):
    """
    Home Assistant connection credentials.

    Stores encrypted long-lived access tokens for Home Assistant REST API.
    Local-only execution (no cloud relay).

    Enables:
    - Local Home Assistant control
    - Multiple instance support per user
    - Encrypted token storage
    - Audit trail for HA device operations
    """
    __tablename__ = "home_assistant_connections"

    id = Column(Integer, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)

    # Connection details
    url = Column(String, nullable=False)  # Home Assistant URL (plaintext for easy reference)
    name = Column(String, nullable=True)  # User-defined name (e.g., "Home Server")

    # Encrypted credentials
    token = Column(String, nullable=False)  # Encrypted long-lived access token

    # Metadata
    last_connected_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    user = relationship("User", backref="ha_connections")

# ============================================================================
# WebSocket Management Models
# ============================================================================

class WebSocketState(Base):
    """
    WebSocket connection state for Atom SaaS sync.

    Tracks WebSocket connection status, reconnection attempts,
    and fallback to polling mode.
    """
    __tablename__ = "websocket_state"

    id = Column(Integer, primary_key=True, default=1)

    # Connection status
    connected = Column(Boolean, default=False, nullable=False, index=True)
    ws_url = Column(String, nullable=True)

    # Timestamps
    last_connected_at = Column(DateTime(timezone=True), nullable=True)
    last_message_at = Column(DateTime(timezone=True), nullable=True)
    disconnect_reason = Column(String, nullable=True)

    # Reconnection tracking
    reconnect_attempts = Column(Integer, default=0, nullable=False)
    consecutive_failures = Column(Integer, default=0, nullable=False)
    max_reconnect_attempts = Column(Integer, default=10, nullable=False)

    # Fallback mode
    fallback_to_polling = Column(Boolean, default=False, nullable=False)
    fallback_started_at = Column(DateTime(timezone=True), nullable=True)
    next_ws_attempt_at = Column(DateTime(timezone=True), nullable=True)

    # Rate limiting
    rate_limit_messages_per_sec = Column(Integer, default=100, nullable=False)

    # Admin control
    websocket_enabled = Column(Boolean, default=True, nullable=False)

    def __repr__(self):
        return f"<WebSocketState(connected={self.connected}, fallback={self.fallback_to_polling})>"


# ============================================================================
# Rating Sync Models
# ============================================================================

class FailedRatingUpload(Base):
    """
    Dead letter queue for failed rating uploads to Atom SaaS.

    Stores ratings that failed to upload so they can be retried later.
    Tracks retry count and error messages for debugging.
    """
    __tablename__ = "failed_rating_uploads"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Rating reference
    rating_id = Column(String, ForeignKey("skill_ratings.id", ondelete="CASCADE"), nullable=False, index=True)

    # Error details
    error_message = Column(Text, nullable=False)

    # Timestamps
    failed_at = Column(DateTime(timezone=True), nullable=False, index=True)
    last_retry_at = Column(DateTime(timezone=True), nullable=True)

    # Retry tracking
    retry_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, default=3, nullable=False)

    # Metadata
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Relationships
    rating = relationship("SkillRating", backref="failed_uploads")
    tenant = relationship("Tenant", backref="failed_rating_uploads")

    def __repr__(self):
        return f"<FailedRatingUpload(rating_id={self.rating_id}, retry_count={self.retry_count})>"


# ============================================================================
# Conflict Resolution Models
# ============================================================================

class ConflictLog(Base):
    """
    Log of skill sync conflicts between local and Atom SaaS.

    Tracks conflicts when skill data differs between local instance
    and Atom SaaS. Stores local and remote data for comparison.
    """
    __tablename__ = "conflict_log"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Skill reference
    skill_id = Column(String, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)

    # Conflict details
    conflict_type = Column(String, nullable=False, index=True)  # version_mismatch, data_conflict, deletion_conflict
    severity = Column(String, nullable=False, index=True)  # low, medium, high, critical

    # Data snapshots
    local_data = Column(JSONColumn, nullable=False)
    remote_data = Column(JSONColumn, nullable=False)

    # Resolution
    resolution_strategy = Column(String, nullable=True)  # remote_wins, local_wins, merge, manual
    resolved_data = Column(JSONColumn, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolved_by = Column(String, nullable=True)  # User ID or system

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Metadata
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Relationships
    skill = relationship("Skill", backref="conflicts")
    tenant = relationship("Tenant", backref="conflicts")

    def __repr__(self):
        return f"<ConflictLog(id={self.id}, skill_id={self.skill_id}, type={self.conflict_type}, severity={self.severity})>"


class SkillCache(Base):
    """
    Cache for skill data from Atom SaaS.

    Stores skill data locally to reduce API calls to Atom SaaS.
    Cached data expires daily and is refreshed on-demand.
    """
    __tablename__ = "skill_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    skill_id = Column(String, nullable=False, unique=True, index=True)

    # Cached skill data
    skill_data = Column(JSONColumn, nullable=False)

    # Cache expiration
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Metadata
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Cache hit tracking
    hit_count = Column(Integer, default=0, nullable=False)
    last_hit_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="skill_cache")

    def is_expired(self) -> bool:
        """Check if cache entry has expired."""
        from datetime import datetime
        return datetime.now(self.expires_at.tzinfo) > self.expires_at

    def __repr__(self):
        return f"<SkillCache(skill_id={self.skill_id}, expires_at={self.expires_at})>"


class CategoryCache(Base):
    """
    Cache for category data from Atom SaaS.

    Stores category data locally to reduce API calls to Atom SaaS.
    Cached data expires daily and is refreshed on-demand.
    """
    __tablename__ = "category_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    category_name = Column(String, nullable=False, unique=True, index=True)

    # Cached category data
    category_data = Column(JSONColumn, nullable=False)

    # Cache expiration
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Metadata
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Cache hit tracking
    hit_count = Column(Integer, default=0, nullable=False)
    last_hit_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", backref="category_cache")

    def is_expired(self) -> bool:
        """Check if cache entry has expired."""
        from datetime import datetime
        return datetime.now(self.expires_at.tzinfo) > self.expires_at

    def __repr__(self):
        return f"<CategoryCache(category_name={self.category_name}, expires_at={self.expires_at})>"


# ============================================================================
# GEA & Skills Models (Ported from SaaS)
# ============================================================================

# Note: Duplicate Skill class removed (was at line 7349)
# The canonical Skill definition is at line 1930
# Duplicate classes removed (were SkillVersion, SkillInstallation, AgentSkill, CanvasComponent)
# See canonical definitions at:
# - SkillVersion: line 2032
# - SkillInstallation: line 2066
# - AgentSkill: line 2136
# - CanvasComponent: line 2734

Episode = AgentEpisode  # Alias for backward compatibility


# ============================================================================
# A/B Testing Models
# ============================================================================

class ABTest(Base):
    """
    A/B Test configuration for agent experimentation.

    Supports testing different agent configurations, prompts, strategies, and tools.
    Uses deterministic hash-based variant assignment for consistent user experience.
    """
    __tablename__ = "ab_tests"

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Test configuration
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    test_type = Column(String(50), nullable=False)  # agent_config, prompt, strategy, tool
    agent_id = Column(String, ForeignKey("agent_registry.id"), nullable=False, index=True)

    # Variant configuration
    traffic_percentage = Column(Float, nullable=False, default=0.5)  # Fraction to variant B
    variant_a_name = Column(String(100), nullable=False, default="Control")
    variant_b_name = Column(String(100), nullable=False, default="Treatment")
    variant_a_config = Column(JSONColumn, nullable=False)  # Control variant config
    variant_b_config = Column(JSONColumn, nullable=False)  # Treatment variant config

    # Metrics
    primary_metric = Column(String(50), nullable=False)  # satisfaction_rate, success_rate, response_time
    secondary_metrics = Column(JSONColumn, nullable=True)  # Additional metrics to track

    # Sample size requirements
    min_sample_size = Column(Integer, nullable=False, default=100)
    confidence_level = Column(Float, nullable=False, default=0.95)  # Statistical confidence (0.0-1.0)

    # Statistical results
    variant_a_metrics = Column(JSONColumn, nullable=True)  # Calculated metrics for variant A
    variant_b_metrics = Column(JSONColumn, nullable=True)  # Calculated metrics for variant B
    statistical_significance = Column(Float, nullable=True)  # p-value
    statistical_significance_threshold = Column(Float, nullable=False, default=0.05)
    winner = Column(String(10), nullable=True)  # "A", "B", or "inconclusive"

    # Status tracking
    status = Column(String(20), nullable=False, default="draft", index=True)  # draft, running, paused, completed

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    agent = relationship("AgentRegistry", backref="ab_tests")
    participants = relationship("ABTestParticipant", back_populates="test", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<ABTest(id={self.id}, name={self.name}, status={self.status})>"


class ABTestParticipant(Base):
    """
    Participant assignment for A/B tests.

    Tracks which variant each user was assigned to and their metrics.
    Ensures consistent assignment through deterministic hashing.
    """
    __tablename__ = "ab_test_participants"

    # Primary key
    id = Column(Integer, primary_key=True, autoincrement=True)

    # Foreign keys
    test_id = Column(String, ForeignKey("ab_tests.id"), nullable=False, index=True)
    user_id = Column(String(255), nullable=False, index=True)

    # Variant assignment
    assigned_variant = Column(String(1), nullable=False)  # "A" or "B"
    session_id = Column(String(255), nullable=True, index=True)

    # Metrics
    success = Column(Boolean, nullable=True)  # Boolean success indicator
    metric_value = Column(Float, nullable=True)  # Numerical metric value
    meta_data = Column(JSONColumn, nullable=True)  # Additional metadata

    # Timestamps
    recorded_at = Column(DateTime(timezone=True), nullable=True)  # When metric was recorded
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    test = relationship("ABTest", back_populates="participants")

    def __repr__(self):
        return f"<ABTestParticipant(test_id={self.test_id}, user_id={self.user_id}, variant={self.assigned_variant})>"


# ============================================================================
# Sync State Models
# ============================================================================

class SyncState(Base):
    """
    Atom SaaS marketplace sync state tracking.

    Tracks the status of background sync operations with Atom SaaS marketplace.
    Used for skill synchronization, rating sync, and conflict resolution.
    """
    __tablename__ = "sync_state"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Who
    device_id = Column(String(255), nullable=True, index=True)
    user_id = Column(String(255), nullable=True)

    # Sync status
    status = Column(String(50), nullable=False, default="idle")  # idle, syncing, error
    last_sync = Column(DateTime(timezone=True), nullable=True)

    # Cache statistics
    skills_cached = Column(Integer, nullable=False, default=0)
    categories_cached = Column(Integer, nullable=False, default=0)

    # Error tracking
    last_error = Column(Text, nullable=True)
    error_count = Column(Integer, nullable=False, default=0)

    # Sync lifecycle counters (used by SyncService marketplace_sync singleton)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    last_successful_sync_at = Column(DateTime(timezone=True), nullable=True)
    auto_sync_enabled = Column(Boolean, nullable=False, default=True)
    total_syncs = Column(Integer, nullable=False, default=0)
    successful_syncs = Column(Integer, nullable=False, default=0)
    failed_syncs = Column(Integer, nullable=False, default=0)
    pending_actions_count = Column(Integer, nullable=False, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())

    def __repr__(self):
        return f"<SyncState(id={self.id}, status={self.status}, last_sync={self.last_sync})>"




class CanvasContext(Base):
    """Stores canvas session context for agent learning and memory."""
    __tablename__ = "canvas_contexts"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String, nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_type = Column(String, nullable=False)  # terminal, browser, desktop, etc.
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    agent_id = Column(String, nullable=True)  # Optional: which agent is active

    # Session history (all actions taken in this canvas)
    session_history = Column(JSONColumn, default=list)  # List[AgentAction]

    # User corrections (for learning)
    user_corrections = Column(JSONColumn, default=list)  # List[{original, modified, context}]

    # Current canvas state (type-specific)
    current_state = Column(JSONColumn, default=dict)

    # User preferences learned from this canvas
    user_preferences = Column(JSONColumn, default=dict)

    # Metadata
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    last_activity_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    # Relationships
    user = relationship("User")
    tenant = relationship("Tenant")

    def __repr__(self):
        return f"<CanvasContext(id={self.id}, canvas_id={self.canvas_id}, user_id={self.user_id})>"


class CanvasRecording(Base):
    """
    Records canvas sessions for autonomous agent actions, providing
    audit trails, compliance evidence, and user review capabilities.
    """
    __tablename__ = "canvas_recordings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    recording_id = Column(String(255), nullable=False, index=True, unique=True)
    canvas_id = Column(String(255), nullable=True, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(255), nullable=True, index=True)
    
    # Recording metadata
    reason = Column(String(255), nullable=True)  # governance, autonomous_action, manual
    status = Column(String(50), default="recording", index=True)  # recording, completed, failed
    tags = Column(JSONColumn, default=list)
    recording_metadata = Column(JSONColumn, default=dict)
    
    # Timeline and summary
    events = Column(JSONColumn, default=list)  # List of timestamped events
    summary = Column(Text, nullable=True)
    event_count = Column(Integer, default=0)
    
    # Review status
    flagged_for_review = Column(Boolean, default=False, index=True)
    flag_reason = Column(Text, nullable=True)
    flagged_by = Column(String(255), nullable=True)
    flagged_at = Column(DateTime(timezone=True), nullable=True)
    
    # Metrics
    duration_seconds = Column(Float, nullable=True)
    
    # Timestamps
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    stopped_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant")
    user = relationship("User")
    agent = relationship("AgentRegistry")
    reviews = relationship("CanvasRecordingReview", back_populates="recording", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<CanvasRecording(id={self.id}, recording_id={self.recording_id}, status={self.status})>"


class CanvasRecordingReview(Base):
    """
    Review and adjudications for canvas recordings.
    Integrates with agent governance and learning systems.
    """
    __tablename__ = "canvas_recording_reviews"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    recording_id = Column(String, ForeignKey("canvas_recordings.recording_id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String(255), ForeignKey("agent_registry.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Review details
    review_status = Column(String(50), nullable=False, index=True)  # approved, rejected, needs_changes
    overall_rating = Column(Integer, nullable=True)  # 1-5
    performance_rating = Column(Integer, nullable=True)
    safety_rating = Column(Integer, nullable=True)
    feedback = Column(Text, nullable=True)
    identified_issues = Column(JSONColumn, default=list)
    positive_patterns = Column(JSONColumn, default=list)
    lessons_learned = Column(Text, nullable=True)
    
    # Learning/Governance impact
    confidence_delta = Column(Float, default=0.0)
    promoted = Column(Boolean, default=False)
    demoted = Column(Boolean, default=False)
    governance_notes = Column(Text, nullable=True)
    
    # Status flags
    auto_reviewed = Column(Boolean, default=False)
    auto_review_confidence = Column(Float, nullable=True)
    used_for_training = Column(Boolean, default=False)
    world_model_updated = Column(Boolean, default=False)
    training_value = Column(String(50), default="low")  # low, medium, high
    
    # Metadata
    reviewed_by = Column(String(255), nullable=True)  # user_id or null for auto
    reviewed_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    recording = relationship("CanvasRecording", back_populates="reviews")
    agent = relationship("AgentRegistry")

    def __repr__(self):
        return f"<CanvasRecordingReview(id={self.id}, recording_id={self.recording_id}, status={self.review_status})>"


# =============================================================================
# ADDITIONAL DEBUG MODELS
# =============================================================================

class DebugStateSnapshot(Base):
    """
    System state snapshot for debugging.

    Captures complete system state at a point in time for debugging
    and rollback analysis.
    """
    __tablename__ = "debug_state_snapshots"

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Snapshot metadata
    component_type = Column(String(50), nullable=False, index=True)  # agent, workflow, system
    component_id = Column(String(255), nullable=False, index=True)
    operation_id = Column(String, index=True, nullable=True)  # Operation correlation ID
    checkpoint_name = Column(String(100), nullable=True)  # Optional checkpoint label
    snapshot_type = Column(String(50), nullable=False, index=True)  # full, incremental, checkpoint

    # State data
    state_data = Column(JSONColumn, nullable=False)  # Complete state snapshot
    diff_from_previous = Column(JSONColumn, nullable=True)  # Delta vs previous snapshot
    snapshot_metadata = Column(JSONColumn, nullable=True)  # Additional context

    # Timestamps
    captured_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    def __repr__(self):
        return f"<DebugStateSnapshot(id={self.id}, component_id={self.component_id}, type={self.snapshot_type})>"


class DebugMetric(Base):
    """
    Debug metric for performance monitoring.

    Tracks performance metrics and debugging KPIs.
    """
    __tablename__ = "debug_metrics"

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Metric identification
    metric_name = Column(String(100), nullable=False, index=True)
    metric_type = Column(String(50), default="gauge", nullable=True)  # counter, gauge, histogram
    component_type = Column(String(50), nullable=False, index=True)
    component_id = Column(String(255), nullable=True, index=True)

    # Metric value
    value = Column(Float, nullable=False)
    unit = Column(String(50), nullable=True)  # ms, count, percent, etc.

    # Labels/dimensions
    labels = Column(JSONColumn, nullable=True)  # Additional labels for grouping
    dimensions = Column(JSONColumn, nullable=True)  # Additional dimensions for grouping

    # Timestamps
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    def __repr__(self):
        return f"<DebugMetric(id={self.id}, name={self.metric_name}, value={self.value})>"


# =============================================================================
# FINANCIAL AUDIT MODELS (SOX Compliance & Financial Tracking)
# =============================================================================

class FinancialAudit(Base):
    """
    Financial audit trail for SOX compliance and transaction tracking.

    Records all financial operations with automatic logging via SQLAlchemy
    event listeners. Provides tamper-evidence through hash chain integration.
    """
    __tablename__ = 'financial_audits'

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Sequence number for monotonic ordering within an account
    sequence_number = Column(Integer, nullable=False, index=True)

    # Account reference
    account_id = Column(String(255), ForeignKey("financial_accounts.id", ondelete="CASCADE"), nullable=False, index=True)

    # Operation details
    operation_type = Column(String(50), nullable=False, index=True)  # INSERT, UPDATE, DELETE
    table_name = Column(String(100), nullable=False, index=True)
    record_id = Column(String(255), nullable=True, index=True)

    # Change tracking
    old_values = Column(JSONColumn, nullable=True)  # Before state
    new_values = Column(JSONColumn, nullable=True)  # After state

    # User context (extracted from session.info)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_maturity = Column(String(50), nullable=True)  # STUDENT, INTERN, SUPERVISED, AUTONOMOUS

    # Compliance
    hash_chain = Column(String(64), nullable=True)  # SHA-256 hash chain for tamper evidence
    previous_hash = Column(String(64), nullable=True)  # Links to previous audit entry

    # Metadata
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    audit_metadata = Column(JSONColumn, nullable=True)  # Additional compliance data

    # Relationships
    account = relationship("FinancialAccount", backref="audit_trail")

    def __repr__(self):
        return f"<FinancialAudit(id={self.id}, operation_type={self.operation_type}, account_id={self.account_id})>"


class FinancialAccount(Base):
    """
    Financial account for tracking budget limits and expenses.

    Supports account hierarchy with parent-child relationships for
    departmental budget allocation and tracking.
    """
    __tablename__ = 'financial_accounts'

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Account details
    name = Column(String(255), nullable=False)
    account_type = Column(String(50), nullable=False, index=True)  # checking, savings, credit_card, expense
    parent_account_id = Column(String(255), ForeignKey("financial_accounts.id", ondelete="SET NULL"), nullable=True, index=True)

    # Balance tracking
    balance = Column(Float, nullable=False, default=0.0)
    currency = Column(String(3), nullable=False, default="USD")

    # Budget limits
    budget_limit = Column(Float, nullable=True)
    alert_threshold = Column(Float, nullable=True)  # Alert when spending exceeds % of budget

    # Status
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    status = Column(String(50), nullable=False, default="active", index=True)  # active, suspended, closed

    # Tenant
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Metadata
    description = Column(Text, nullable=True)
    account_metadata = Column(JSONColumn, nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=func.now(),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    tenant = relationship("Tenant", backref="financial_accounts")
    parent_account = relationship("FinancialAccount", remote_side=[id], backref="child_accounts")

    def __repr__(self):
        return f"<FinancialAccount(id={self.id}, name={self.name}, balance={self.balance})>"


class ProviderRegistry(Base):
    """Persistent provider registry with auto-discovery metadata"""
    __tablename__ = "provider_registry"

    provider_id = Column(String(50), primary_key=True)  # e.g., "openai", "anthropic", "lux"
    name = Column(String(100), nullable=False)  # Human-readable name
    description = Column(String(500))
    litellm_provider = Column(String(50))  # For mapping to LiteLLM models
    base_url = Column(String(500))  # API endpoint
    supports_vision = Column(Boolean, default=False)
    supports_tools = Column(Boolean, default=False)
    supports_cache = Column(Boolean, default=False)
    supports_structured_output = Column(Boolean, default=False)
    reasoning_level = Column(Integer)  # 1-4 scale for reasoning capability
    quality_score = Column(Float)  # Benchmark score (0-100)
    is_active = Column(Boolean, default=True, index=True)
    discovered_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_updated = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    provider_metadata = Column(JSONColumn)  # Freeform provider-specific data

    # Relationship to models
    models = relationship("ModelCatalog", back_populates="provider", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<ProviderRegistry(provider_id={self.provider_id}, name={self.name}, is_active={self.is_active})>"


class ModelCatalog(Base):
    """Individual models within providers"""
    __tablename__ = "model_catalog"

    model_id = Column(String(100), primary_key=True)  # e.g., "gpt-4o", "lux-1.0"
    provider_id = Column(String(50), ForeignKey("provider_registry.provider_id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200))  # Human-readable model name
    description = Column(String(500))
    input_cost_per_token = Column(Float)
    output_cost_per_token = Column(Float)
    max_tokens = Column(Integer)
    max_input_tokens = Column(Integer)
    context_window = Column(Integer)
    mode = Column(String(50))  # "chat", "completion", "vision"
    capabilities = Column(JSONColumn, default=lambda: ["chat"])  # e.g., ["chat", "vision", "tools", "computer_use", "browser_use"]
    exclude_from_general_routing = Column(Boolean, default=False)  # True if not suitable for general text routing
    source = Column(String(50))  # "litellm", "openrouter", "manual"
    discovered_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_updated = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    model_metadata = Column(JSONColumn)

    # Relationship to provider
    provider = relationship("ProviderRegistry", back_populates="models")

    def __repr__(self):
        return f"<ModelCatalog(model_id={self.model_id}, provider_id={self.provider_id}, mode={self.mode})>"


class EntityType(str, enum.Enum):
    VENDOR = "vendor"
    CUSTOMER = "customer"
    BOTH = "both"

class EntityTypeDefinition(Base):
    """Dynamic entity type definitions with JSON Schema storage.

    Stores tenant-customizable entity type schemas in JSON format.
    Enables runtime model generation without DDL operations.

    IMPORTANT: json_schema and available_skills use JSONBColumn for GraphRAG queries.
    These fields require PostgreSQL and won't work in SQLite tests.
    """
    __tablename__ = "entity_type_definitions"

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Multi-tenancy
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Entity type identity
    slug = Column(String(100), nullable=False)  # e.g., "invoice", "vendor"
    display_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)

    # Schema definition (JSON) - REQUIRES PostgreSQL for JSONB query operators
    json_schema = Column(JSONBColumn, nullable=False)  # JSON Schema Draft 2020-12

    # Skill bindings (array of skill IDs) - REQUIRES PostgreSQL for JSONB queries
    available_skills = Column(JSONBColumn, nullable=True)  # ["send_email", "generate_pdf"]

    # Ontology layer (RDFS-style semantics, gap A2/A5):
    # parent_type — rdfs:subClassOf: slug of the parent entity type, enabling
    #   subclass-closure checks (a Deal is-a Transaction for domain/range).
    # aliases — SKOS altLabel: alternate type strings ("org", "Company") used
    #   to resolve free-text type labels to canonical types.
    parent_type = Column(String(100), nullable=True)
    aliases = Column(JSONBColumn, default=list)

    # Metadata
    is_active = Column(Boolean, default=True, nullable=False)
    is_system = Column(Boolean, default=False)  # True for 20 canonical entities
    version = Column(Integer, default=1, nullable=False)
    metadata_json = Column(JSONBColumn, default={})

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Indexes for performance
    __table_args__ = (
        Index("ix_entity_types_tenant_slug", "tenant_id", "slug", unique=True),
        Index("ix_entity_types_tenant_id", "tenant_id"),
        Index("ix_entity_types_json_schema_gin", "json_schema", postgresql_using='gin'),
        Index("ix_entity_types_skills_gin", "available_skills", postgresql_using='gin'),
    )


class RelationTypeDefinition(Base):
    """Ontology relation definitions — RDFS property semantics (gap A1).

    Declares the legal (domain_type, name, range_type) triples that
    constrain GraphRAG edge writes (write-time validation) and ground the
    LLM extraction prompt (schema-constrained extraction). domain_type /
    range_type are JSON lists of entity-type slugs; ["*"] means unrestricted.
    """
    __tablename__ = "relation_type_definitions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(150), nullable=False)  # e.g. "OWNS"
    display_name = Column(String(255), nullable=True)
    description = Column(Text, nullable=True)

    domain_type = Column(JSONBColumn, default=list)  # ["Person", "Organization"] or ["*"]
    range_type = Column(JSONBColumn, default=list)   # ["Project", "Task"] or ["*"]
    inverse_of = Column(String(150), nullable=True)  # owl:inverseOf
    cardinality = Column(String(20), default="many_to_many")  # one_to_one|one_to_many|many_to_many

    is_system = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True, nullable=False)
    version = Column(Integer, default=1, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_relation_types_tenant_name", "tenant_id", "name", unique=True),
        Index("ix_relation_types_tenant_id", "tenant_id"),
    )


class GoalObjective(Base):
    """Persisted goal with machine-checkable success criteria (gaps B1/B2/B9).

    Replaces the ephemeral Objective dataclass / GoalEngine in-memory dict as
    the durable record. ``criteria`` holds structured predicates evaluated by
    core/goals/criterion_evaluator.py (graph_edge_exists, entity_exists,
    board_task_status, state_equals, numeric_compare, metric_gte, all_of/
    any_of). ``key_results`` holds OKR-style measurable outcomes
    ({description, metric, target, current}).
    """
    __tablename__ = "goal_objectives"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True)

    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="active", index=True)
    # active | on_hold | at_risk | achieved | failed
    progress = Column(Float, default=0.0)  # 0-100, fraction of satisfied criteria

    criteria = Column(JSONBColumn, default=list)      # structured, machine-checkable
    key_results = Column(JSONBColumn, default=list)   # OKR key results
    metadata_json = Column(JSONBColumn, default={})

    owner_id = Column(String, nullable=True)
    parent_goal_id = Column(String, ForeignKey("goal_objectives.id", ondelete="SET NULL"), nullable=True)
    source = Column(String(20), default="api")  # api | chat | agent | decomposition
    target_date = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class GoalRun(Base):
    """Long-lived, event-resumable execution of a role-bound goal
    (docs/architecture/GOAL_RUN_ORCHESTRATION.md).

    A role agent pursues a goal through multiple steps and multiple canvases,
    re-deciding its direction after every step from the canvas data and the
    evolving ``parameters`` (the deal/project state) — like a person working
    an informal process across touch points spread over days, not a pre-authored
    DAG. The ``plan`` is a soft prior (seeded from the role's playbooks and
    experiences); the router (core/goals/goal_run_router.py) may rewrite it at
    every boundary. Every decision is persisted with its rationale in
    ``decision_log`` — the informal process made visible and auditable.

    Maturity/training integration (§3.7): ``supervision_mode`` —
    training (every router decision becomes a HITL checkpoint before it
    executes), shadow (default; decisions execute and log), autonomous
    (guardrails only). Promotion between modes is earned via the graduation
    service, never toggled ad hoc.
    """
    __tablename__ = "goal_runs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=False, index=True)

    goal_id = Column(String, nullable=False, index=True)   # GoalObjective.id
    agent_id = Column(String, nullable=True, index=True)   # owning role agent
    role = Column(String(64), nullable=True)               # e.g. "sales"

    # planning → active ⇄ waiting / paused_hitl → achieved | failed | cancelled
    status = Column(String(20), nullable=False, default="planning", index=True)
    supervision_mode = Column(String(20), nullable=False, default="shadow")

    # Soft plan: [{id, kind, title, canvas_type?, note?, parameters?}] — a
    # familiar path, not a schedule; the router rewrites it freely.
    plan = Column(JSONBColumn, default=list)
    cursor = Column(String(64), nullable=True)          # current step id
    parameters = Column(JSONBColumn, default=dict)      # mutational state
    # Active wait spec while status=waiting:
    # {event, match, deadline, created_at} — consumed once on wake.
    waiting_on = Column(JSONBColumn, nullable=True)
    # Decision approved but held for HITL while status=paused_hitl.
    pending_decision = Column(JSONBColumn, nullable=True)
    # Append-only [{ts, kind, decision?, rationale?, parameter_diff?,
    # canvas_id?, event?, model?}] — router decisions, wakes, overrides.
    decision_log = Column(JSONBColumn, default=list)

    # Guardrail counters (replan budget, stuck detector inputs, promotion
    # evidence).
    replan_count = Column(Integer, nullable=False, default=0)
    steps_executed = Column(Integer, nullable=False, default=0)
    human_interventions = Column(Integer, nullable=False, default=0)
    # Monotonic revision of binding-material state: plan, cursor, parameters,
    # waiting/terminal state, supervision/scope and the counters above.
    # Diagnostic decision_log timestamps do NOT advance it. Approval claims
    # CAS on this value so a change after review validation cannot be
    # executed under the old review.
    material_revision = Column(Integer, nullable=False, default=0)

    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SkillSuggestionFeedback(Base):
    """Track user feedback on skill suggestions for learning.

    Stores user actions (approved/rejected/dismissed) on AI-suggested skill bindings.
    Enables the system to learn from feedback and improve future recommendations.
    """
    __tablename__ = "skill_suggestion_feedback"

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Multi-tenancy
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Suggestion details
    entity_type_id = Column(String, ForeignKey("entity_type_definitions.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String, nullable=False, index=True) # Direct skill_id reference

    # Schema snapshot (what entity looked like when suggested)
    schema_features = Column(JSONColumn, nullable=False)  # {properties: [], domain_keywords: []}
    schema_hash = Column(String(64), nullable=False, index=True)  # SHA-256 of json_schema for grouping

    # User action
    action = Column(String(20), nullable=False, index=True)  # approved, rejected, dismissed
    confidence_score = Column(Float, nullable=True)  # System's confidence when suggested

    # Outcome tracking (for approved suggestions)
    usage_count = Column(Integer, default=0)  # How often the skill was used
    last_used_at = Column(DateTime(timezone=True), nullable=True)

    # Performance
    suggestion_quality = Column(Float, nullable=True)  # Calculated quality score (0-1)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="skill_feedback")
    entity_type = relationship("EntityTypeDefinition", backref="skill_feedback")

    # Indexes for performance
    __table_args__ = (
        Index("ix_skill_feedback_tenant_schema", "tenant_id", "schema_hash"),
        Index("ix_skill_feedback_action", "action"),
    )

class EntityTypeVersionHistory(Base):
    """Historical snapshots of entity type schema changes.

    Stores immutable records of each schema version for audit trail
    and rollback capability. Tenant-isolated for multi-tenancy.
    """
    __tablename__ = "entity_type_version_history"

    # Primary key
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Multi-tenancy
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Reference to entity type
    entity_type_id = Column(
        String,
        ForeignKey("entity_type_definitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Version snapshot data
    version = Column(Integer, nullable=False)
    json_schema = Column(JSONColumn, nullable=False)
    display_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    available_skills = Column(JSONColumn, nullable=True)

    # Change metadata
    change_summary = Column(String(500), nullable=True)
    changed_by = Column(String(255), nullable=True)
    schema_hash = Column(String(64), nullable=False)
    # Timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


# ============================================================================
# User Activity Models (for supervision routing)
# ============================================================================

class UserState(str, enum.Enum):
    """User availability state for supervision"""
    online = "online"       # Active within 5 minutes - can supervise
    away = "away"          # Active 5-15 minutes ago - can supervise
    offline = "offline"     # No activity for 15+ minutes - cannot supervise


class UserActivity(Base):
    """
    Track user activity state for supervision routing.
    
    Used to determine if users are available to supervise INTERN and SUPERVISED agents.
    """
    __tablename__ = "user_activities"
    
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True)
    
    # State tracking
    state = Column(SQLEnum(UserState, name='userstate', values_callable=lambda obj: [e.value for e in obj]), nullable=False, default=UserState.offline)
    last_activity_at = Column(DateTime(timezone=True), nullable=False)

    # Manual override (optional)
    manual_override = Column(Boolean, nullable=False, default=False)
    manual_override_expires_at = Column(DateTime(timezone=True), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    # Relationships
    user = relationship("User", back_populates="activity")
    sessions = relationship("UserActivitySession", back_populates="activity", cascade="all, delete-orphan")
    
    __table_args__ = (
        Index('idx_user_activity_user_id', 'user_id', unique=True),
        Index('idx_user_activity_state', 'state'),
    )
    
    def __repr__(self):
        return f"<UserActivity(id={self.id}, user_id={self.user_id}, state={self.state.value})>"


class UserActivitySession(Base):
    """
    Track individual user sessions (web, desktop, etc).
    
    Multiple sessions can exist per user. User is online if ANY session is recent.
    """
    __tablename__ = "user_activity_sessions"
    
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    activity_id = Column(String, ForeignKey('user_activities.id', ondelete='CASCADE'), nullable=False)
    
    # Session info
    session_type = Column(String(50), nullable=False, default="web")  # web, desktop, mobile
    session_token = Column(String(255), nullable=False, unique=True)
    user_agent = Column(Text, nullable=True)
    ip_address = Column(String(45), nullable=True)  # IPv6 max length
    
    # Heartbeat tracking
    last_heartbeat = Column(DateTime(timezone=True), nullable=False)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    terminated_at = Column(DateTime(timezone=True), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    # Relationships
    activity = relationship("UserActivity", back_populates="sessions")
    
    __table_args__ = (
        Index('idx_user_activity_session_token', 'session_token', unique=True),
        Index('idx_user_activity_session_user_id', 'user_id'),
        Index('idx_user_activity_session_activity_id', 'activity_id'),
        Index('idx_user_activity_session_last_heartbeat', 'last_heartbeat'),
    )
    
    def __repr__(self):
        return f"<UserActivitySession(id={self.id}, user_id={self.user_id}, type={self.session_type})>"


# Add back-reference to User model
if hasattr(User, '__mapper__'):
    User.activity = relationship("UserActivity", back_populates="user", uselist=False)


# ============================================================================
# Supervised Queue Models (for SUPERVISED agent execution)
# ============================================================================

class QueueStatus(str, enum.Enum):
    """Status of queued executions.

    Member names are lowercase to match the states used across the service,
    worker, and API layer (e.g. ``QueueStatus.executing``). ``str``-valued
    so the DB column stores the raw string ("pending", "executing", ...).
    """
    pending = "pending"       # Waiting for user to be available
    executing = "executing"   # Currently being executed
    completed = "completed"   # Successfully executed
    failed = "failed"         # Execution failed
    cancelled = "cancelled"   # Cancelled by user


class SupervisedExecutionQueue(Base):
    """
    Queue for SUPERVISED agent executions when users are unavailable.
    
    When SUPERVISED agents need to execute but the user is away/offline,
    executions are queued and automatically processed when the user returns.
    """
    __tablename__ = "supervised_execution_queue"
    
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False)
    agent_id = Column(String(255), ForeignKey('agent_registry.id', ondelete='CASCADE'), nullable=False)
    user_id = Column(String(255), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    
    # Execution details
    trigger_type = Column(String(100), nullable=False)  # WORKFLOW_ENGINE, DATA_SYNC, etc.
    execution_context = Column(JSONColumn, nullable=False)
    priority = Column(Integer, nullable=False, default=0)
    
    # Status tracking
    status = Column(SQLEnum(QueueStatus, name='queuestatus', values_callable=lambda obj: [e.value for e in obj]), nullable=False, default=QueueStatus.pending)
    attempts = Column(Integer, nullable=False, default=0)
    last_attempt_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    
    # Timing
    queued_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    
    # Result
    execution_result = Column(JSONColumn, nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    # Relationships
    agent = relationship("AgentRegistry", back_populates="queued_executions")
    user = relationship("User", back_populates="queued_executions")
    
    __table_args__ = (
        Index('idx_supervised_queue_status', 'status'),
        Index('idx_supervised_queue_user_id', 'user_id'),
        Index('idx_supervised_queue_agent_id', 'agent_id'),
        Index('idx_supervised_queue_expires_at', 'expires_at'),
        Index('idx_supervised_queue_priority', 'priority'),
    )
    
    def __repr__(self):
        return f"<SupervisedExecutionQueue(id={self.id}, agent_id={self.agent_id}, status={self.status.value})>"


# Add back-references
if hasattr(AgentRegistry, '__mapper__'):
    AgentRegistry.queued_executions = relationship("SupervisedExecutionQueue", back_populates="agent", cascade="all, delete-orphan")

if hasattr(User, '__mapper__'):
    User.queued_executions = relationship("SupervisedExecutionQueue", back_populates="user", cascade="all, delete-orphan")


# ============================================================================
# Training Alert Models (for monitoring and health)
# ============================================================================

class TrainingAlert(Base):
    """
    Training alerts for monitoring and notifications.

    Stores alert history and configuration.
    """

    __tablename__ = "training_alerts"
    __table_args__ = (
        {"extend_existing": True},
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alert_type = Column(String(100), nullable=False, index=True)
    severity = Column(String(20), nullable=False, index=True)  # 'info', 'warning', 'critical'
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    alert_data = Column(JSONColumn, nullable=True)  # Additional context
    triggered_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    notification_sent = Column(Boolean, default=False, nullable=False)
    notification_channels = Column(JSONColumn, nullable=True)  # ['email', 'in_app', 'slack']

    # Relationships
    tenant = relationship("Tenant")


class TrainingAlertConfiguration(Base):
    """
    Per-tenant alert configuration.

    Stores custom thresholds and notification preferences.
    """

    __tablename__ = "training_alert_configurations"
    __table_args__ = (
        {"extend_existing": True},
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    alert_type = Column(String(100), nullable=False)
    thresholds = Column(JSONColumn, nullable=False)  # Custom threshold config
    enabled = Column(Boolean, default=True, nullable=False)
    notification_channels = Column(
        JSONColumn, nullable=False, default=[]
    )  # ['email', 'in_app', 'slack']
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    tenant = relationship("Tenant")


# ============================================================================
# Integration Models (for integration catalog)
# ============================================================================

class TenantIntegration(Base):
    """
    Tenant Integration - Tenant-specific integration configurations

    Stores integration metadata, credential references, and capability information
    for the Integration Registry system. All queries MUST filter by tenant_id.

    Security: Credentials are NOT stored directly - only foreign key references
    to oauth_tokens or api_keys tables. This enables credential resolution
    without exposing sensitive data.
    """

    __tablename__ = "tenant_integrations"
    __table_args__ = (
        Index("ix_tenant_integrations_tenant_connector", "tenant_id", "connector_id"),
        Index("ix_tenant_integrations_tenant_active", "tenant_id", "is_active"),
        {"extend_existing": True},
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))

    # Tenant isolation (CRITICAL - ALL queries must filter by tenant_id)
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Connector identification
    connector_id = Column(
        String(255), nullable=False, index=True
    )  # e.g., "salesforce", "slack", "github"
    external_id = Column(
        String(255), nullable=True, index=True
    )  # Provider-side ID (e.g. Slack team_id)
    display_name = Column(String, nullable=True)  # User-friendly name
    description = Column(Text, nullable=True)

    # Credential references (foreign keys, NOT stored credentials)
    credential_type = Column(String, nullable=True)  # "oauth", "api_key", "none"
    oauth_token_id = Column(String, ForeignKey("oauth_tokens.id", ondelete="SET NULL"), nullable=True)
    api_key_id = Column(String, nullable=True)  # Reference to TenantSetting or api_keys table

    # Service class path for dynamic loading
    service_class_path = Column(
        String, nullable=True
    )  # e.g., "integrations.slack_service:SlackService"

    # Flexible metadata (JSONB for queryability)
    capabilities = Column(
        JSONColumn, nullable=True
    )  # e.g., {"operations": ["read", "write"], "webhooks": true}
    rate_limits = Column(
        JSONColumn, nullable=True
    )  # e.g., {"requests_per_minute": 100, "concurrent": 10}
    required_params = Column(JSONColumn, nullable=True)  # e.g., ["instance_url", "api_version"]
    config = Column(JSONColumn, nullable=True)  # Tenant-specific configuration

    # Status fields
    is_active = Column(Boolean, default=True, nullable=False)
    is_healthy = Column(Boolean, default=True, nullable=False)
    last_health_check = Column(DateTime(timezone=True), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    # Relationships
    tenant = relationship("Tenant", backref="tenant_integrations")
    oauth_token = relationship("OAuthToken", backref="tenant_integrations")

    def to_dict(self):
        """Serialize model to dictionary for API responses"""
        return {
            "id": self.id,
            "tenant_id": self.tenant_id,
            "connector_id": self.connector_id,
            "display_name": self.display_name,
            "description": self.description,
            "credential_type": self.credential_type,
            "oauth_token_id": self.oauth_token_id,
            "api_key_id": self.api_key_id,
            "service_class_path": self.service_class_path,
            "capabilities": self.capabilities,
            "rate_limits": self.rate_limits,
            "required_params": self.required_params,
            "config": self.config,
            "is_active": self.is_active,
            "is_healthy": self.is_healthy,
            "last_health_check": self.last_health_check.isoformat()
            if self.last_health_check
            else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self):
        return f"<TenantIntegration(id={self.id}, tenant_id={self.tenant_id}, connector_id={self.connector_id}, is_active={self.is_active})>"


class TenantIntegrationConfig(Base):
    """
    Tenant-specific integration configuration and feature flags.
    
    Note: Ported from SaaS (backend-saas/core/models.py) with tenant_id field intact.
    Upstream needs this for multi-instance integration management.
    """
    __tablename__ = "tenant_integration_configs"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    integration_id = Column(String(100), nullable=False, index=True)  # salesforce, hubspot, slack, etc.
    
    # State
    enabled = Column(Boolean, default=True, nullable=False)
    config_json = Column(JSONColumn, default={}, nullable=False)
    
    # Metadata
    description = Column(Text, nullable=True)
    available_skills = Column(JSONColumn, nullable=True)

    # Change metadata
    change_summary = Column(String(500), nullable=True)
    changed_by = Column(String(255), nullable=True)
    schema_hash = Column(String(64), nullable=False)

    # Timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    # Relationships
    tenant = relationship("Tenant")




# =============================================================================
# Workflow Analytics Models
# =============================================================================

class Dashboard(Base):
    """
    Analytics Dashboard for workflow monitoring and visualization.
    
    Stores user-created dashboards with widgets for monitoring
    workflow executions, agent performance, and system health.
    """
    __tablename__ = "dashboards"
    
    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    owner_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Configuration
    configuration = Column(JSONColumn, default={}, nullable=False)
    is_public = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    # Relationships
    owner = relationship("User", backref="dashboards")
    widgets = relationship("DashboardWidget", back_populates="dashboard", cascade="all, delete-orphan")


class DashboardWidget(Base):
    """
    Individual widget within a dashboard.
    
    Represents a single chart, metric display, or visualization
    within a dashboard.
    """
    __tablename__ = "dashboard_widgets"
    
    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    dashboard_id = Column(String(255), ForeignKey("dashboards.id", ondelete="CASCADE"), nullable=False, index=True)
    
    # Widget configuration
    widget_type = Column(String(100), nullable=False)  # metric_chart, workflow_stats, error_timeline, etc.
    title = Column(String(255), nullable=False)
    config = Column(JSONColumn, default={}, nullable=False)
    position = Column(JSONColumn, default={}, nullable=False)  # x, y, width, height
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    # Relationships
    dashboard = relationship("Dashboard", back_populates="widgets")


class IntegrationHealthMetrics(Base):
    """
    Health and performance metrics for external integrations.
    
    Tracks latency, success rates, error counts, and overall
    health trends for connected third-party services.
    """
    __tablename__ = "integration_health_metrics"
    
    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    integration_id = Column(String(255), nullable=False, index=True)
    
    # Performance metrics
    latency_ms = Column(Float, nullable=True)
    success_rate = Column(Float, nullable=True)
    error_count = Column(Integer, default=0, nullable=False)
    request_count = Column(Integer, default=0, nullable=False)
    health_trend = Column(String(50), nullable=True)  # improving, stable, degrading
    
    # Timestamp
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


# ============================================================================
# PHASE 265: STUB MODELS FOR MISSING SCHEMA
# ============================================================================
# These models are stubs to unblock tests. They will be fully implemented
# in future phases when the corresponding features are developed.
# ============================================================================


class CommunitySkill(Base):
    """
    Community-published skills from marketplace.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for marketplace skills.
    """
    __tablename__ = "community_skills"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    skill_type = Column(String(50), nullable=False)  # prompt_only, python_code
    skill_content = Column(Text, nullable=True)
    author_id = Column(String(255), nullable=True)
    is_approved = Column(Boolean, default=False, nullable=False)
    downloads = Column(Integer, default=0, nullable=False)
    rating = Column(Float, default=0.0, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class OfflineAction(Base):
    """
    Offline actions for mobile devices.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for offline action queue.
    """
    __tablename__ = "offline_actions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    device_id = Column(String(255), nullable=False, index=True)
    action_type = Column(String(100), nullable=False)
    payload = Column(JSONColumn, default={}, nullable=False)
    status = Column(String(50), default="pending", nullable=False)  # pending, syncing, completed, failed

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    executed_at = Column(DateTime(timezone=True), nullable=True)


class TemplateExecution(Base):
    """
    User workflow template executions.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for workflow templates.
    """
    __tablename__ = "template_executions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    template_id = Column(String(255), nullable=False, index=True)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    execution_status = Column(String(50), nullable=False)  # running, completed, failed
    result = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class TemplateVersion(Base):
    """
    User workflow template versions for version control and rollback.

    Stub model for Phase 294 to unblock tests.
    TODO: Implement full schema for template versioning.
    """
    __tablename__ = "template_versions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    template_id = Column(String(255), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    parameters = Column(JSONColumn, nullable=True)  # Template parameter definitions
    steps = Column(JSONColumn, nullable=True)  # Template step definitions
    created_by = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    change_summary = Column(Text, nullable=True)  # Description of changes in this version

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CustomComponent(Base):
    """
    Custom canvas components for user-defined HTML/CSS/JS.

    P7 schema repair: the service (core/custom_components_service.py) writes
    slug / props_schema / default_props / is_public / current_version /
    min_maturity_level / tenant_id. These columns are now declared so the
    service stops crashing against a stub model.
    """
    __tablename__ = "custom_components"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), nullable=False, unique=True, index=True)
    slug = Column(String(255), nullable=True, unique=True, index=True)
    display_name = Column(String(255), nullable=False)
    component_type = Column(String(50), nullable=False)  # chart, form, custom, etc.
    html_content = Column(Text, nullable=True)
    css_content = Column(Text, nullable=True)
    js_content = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    created_by = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tenant_id = Column(String(255), nullable=True, index=True)
    workspace_id = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    is_sanitized = Column(Boolean, default=False, nullable=False)  # Security validation flag
    is_public = Column(Boolean, default=False, nullable=False)
    # JSON schema describing the component's configurable properties + defaults.
    props_schema = Column(JSONColumn, nullable=True)
    default_props = Column(JSONColumn, nullable=True)
    # Maturity floor required to install/run this component.
    min_maturity_level = Column(String(32), nullable=True)
    current_version = Column(Integer, nullable=False, default=1)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ComponentVersion(Base):
    """
    Version history for custom components.

    Stub model for Phase 294 to unblock tests.
    TODO: Implement full schema for component versioning.
    """
    __tablename__ = "component_versions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    component_id = Column(String(255), ForeignKey("custom_components.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    html_content = Column(Text, nullable=True)
    css_content = Column(Text, nullable=True)
    js_content = Column(Text, nullable=True)
    change_summary = Column(Text, nullable=True)
    created_by = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CanvasLogic(Base):
    """Per-canvas server-side logic executed in the isolated sandbox runtime (P7).

    Stores Python source that runs via SandboxRuntime.execute_python with a
    per-canvas storage namespace (./data/canvas_runtime/<canvas_id>). Governance:
    saving/running canvas logic requires AUTONOMOUS maturity (mirrors
    custom_components_service._check_governance_for_js).
    """
    __tablename__ = "canvas_logic"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    canvas_id = Column(String(255), ForeignKey("canvases.id", ondelete="CASCADE"), nullable=False, index=True)
    language = Column(String(32), nullable=False, default="python")
    source = Column(Text, nullable=False, default="")
    created_by = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ComponentUsage(Base):
    """
    Usage tracking for custom components.

    Stub model for Phase 294 to unblock tests.
    TODO: Implement full schema for component usage tracking.
    """
    __tablename__ = "component_usage"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    component_id = Column(String(255), ForeignKey("custom_components.id", ondelete="CASCADE"), nullable=False, index=True)
    canvas_id = Column(String(255), nullable=False, index=True)
    execution_context = Column(JSONColumn, nullable=True)
    executed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class LearningPlan(Base):
    """
    AI-generated personalized learning plans with progress tracking.

    Stub model for Phase 294 to unblock tests.
    TODO: Implement full schema for learning plan management.
    """
    __tablename__ = "learning_plans"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic = Column(String(255), nullable=False)
    current_skill_level = Column(String(50), nullable=False)
    learning_goals = Column(JSONColumn, nullable=True)
    time_commitment = Column(String(50), nullable=False)
    duration_weeks = Column(Integer, nullable=False)
    preferred_format = Column(JSONColumn, nullable=True)
    modules = Column(JSONColumn, nullable=True)  # Learning modules
    progress = Column(Integer, default=0)  # 0-100
    status = Column(String(50), default="active")  # active, completed, archived
    notion_database_id = Column(String(255), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class CompetitorAnalysis(Base):
    """
    AI-powered competitor analysis using web scraping and LLM integration.

    Stub model for Phase 294 to unblock tests.
    TODO: Implement full schema for competitor analysis.
    """
    __tablename__ = "competitor_analyses"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    competitors = Column(JSONColumn, nullable=False)  # List of competitor names/URLs
    analysis_depth = Column(String(50), nullable=False)  # basic, standard, comprehensive
    focus_areas = Column(JSONColumn, nullable=True)
    insights = Column(JSONColumn, nullable=True)  # Analysis results
    status = Column(String(50), default="pending")  # pending, running, completed, failed
    notion_database_id = Column(String(255), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class MeetingAttendanceStatus(Base):
    """
    Meeting attendance tracking.

    Model for meeting attendance monitoring (auto-join bots, Notion
    summaries). Columns match the ``api/meeting_routes.py`` contract
    (task_id-keyed records per user).
    """
    __tablename__ = "meeting_attendance"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String(255), nullable=False, index=True)
    meeting_id = Column(String(255), nullable=True, index=True)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    platform = Column(String(100), nullable=True)
    meeting_identifier = Column(String(500), nullable=True)
    status = Column(String(50), nullable=True)  # accepted, declined, tentative, no_response
    status_timestamp = Column(DateTime(timezone=True), nullable=True)
    current_status_message = Column(Text, nullable=True)
    final_notion_page_url = Column(Text, nullable=True)
    error_details = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class EmailVerificationToken(Base):
    """
    Email verification tokens.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for email verification flow.
    """
    __tablename__ = "email_verification_tokens"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(255), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class NetWorthSnapshot(Base):
    """
    Financial net worth snapshots.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for financial tracking.
    """
    __tablename__ = "net_worth_snapshots"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    total_assets = Column(Float, nullable=False)
    total_liabilities = Column(Float, nullable=False)
    net_worth = Column(Float, nullable=False)
    currency = Column(String(10), default="USD", nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ConditionMonitor(Base):
    """
    Condition monitoring for automated alerts.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for condition monitoring system.
    """
    __tablename__ = "condition_monitors"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(255), nullable=False)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    condition_type = Column(String(100), nullable=False)  # threshold, trend, anomaly
    condition_config = Column(JSONColumn, default={}, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    # Real column so the alert-spam throttle survives commit/expiry and
    # re-fetch (previously a plain attribute that was wiped on commit).
    last_alert_sent_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ConditionAlert(Base):
    """
    Alerts triggered by condition monitors.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for alert management.
    """
    __tablename__ = "condition_alerts"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    monitor_id = Column(String(255), ForeignKey("condition_monitors.id", ondelete="CASCADE"), nullable=False)
    alert_type = Column(String(50), nullable=False)  # info, warning, critical
    message = Column(Text, nullable=False)
    is_resolved = Column(Boolean, default=False, nullable=False)

    # Delivery/trigger state — real columns so a re-fetch after commit does not
    # lose the outcome (previously carried as plain attributes, which are wiped
    # by expire-on-commit: an alert whose delivery failed would still serialize
    # as "sent").
    status = Column(String(50), default="sent", nullable=True)  # pending, sent, failed
    condition_value = Column(JSONColumn, default={}, nullable=True)
    threshold_value = Column(JSONColumn, default={}, nullable=True)
    platforms_sent = Column(JSONColumn, default=[], nullable=True)
    triggered_at = Column(DateTime(timezone=True), nullable=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class ScheduledMessageStatus(str, enum.Enum):
    """Lifecycle status of a scheduled message."""
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProactiveMessageStatus(str, enum.Enum):
    """Lifecycle status of a proactive message."""
    PENDING = "pending"
    APPROVED = "approved"
    CANCELLED = "cancelled"
    SENT = "sent"
    FAILED = "failed"


class ProactiveMessage(Base):
    """
    Proactive messaging for user engagement.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for proactive messaging system.
    """
    __tablename__ = "proactive_messages"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    message_type = Column(String(100), nullable=False)  # onboarding, tip, reminder
    content = Column(Text, nullable=False)
    status = Column(String(50), default="pending", nullable=False)  # pending, sent, dismissed
    priority = Column(Integer, default=0, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sent_at = Column(DateTime(timezone=True), nullable=True)


class ConditionAlertStatus(Base):
    """
    Status tracking for condition alerts.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for alert status tracking.
    """
    __tablename__ = "condition_alert_status"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    alert_id = Column(String(255), ForeignKey("condition_alerts.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(50), nullable=False)  # triggered, acknowledged, resolved, dismissed
    acknowledged_by = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ConditionMonitorType(Base):
    """
    Condition monitor type definitions.

    Stub model for Phase 265 to unblock tests.
    TODO: Implement full schema for condition monitor types.
    """
    __tablename__ = "condition_monitor_types"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String(100), nullable=False, unique=True)
    description = Column(Text, nullable=True)
    config_schema = Column(JSONColumn, default={}, nullable=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DiscoveredEntity(Base):
    """
    LLM-extracted entity awaiting schema promotion and graph linking.

    Phase 323: Multi-Entity Extraction Enhancement

    Key Innovation: `_discovered_type` field stores the LLM-identified entity type.
    This enables automatic schema discovery and proper entity typing.

    Workflow:
    1. LLM extracts entity from email/message → DiscoveredEntity created (_discovered_type set)
    2. Schema Discovery → EntityTypeDefinition created from _discovered_type
    3. Entity Linking → GraphNode created with proper type
    4. DiscoveredEntity.status updated to 'linked'

    Business Impact:
    - Before: 7,100 emails = 7,100 generic "email" entities
    - After: 7,100 emails → 15,000-25,000 properly typed entities (PurchaseOrder, SecurityEvent, etc.)
    - Search precision: 65% → 92% (+27pp improvement)
    """
    __tablename__ = "discovered_entities"

    # Primary identity
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    entity_type_id = Column(String, ForeignKey("entity_type_definitions.id"), nullable=True, index=True)

    # ✅ KEY INNOVATION: LLM-discovered entity type (PascalCase)
    _discovered_type = Column(String(100), nullable=False, index=True)

    # Entity data (JSON schema inferred from properties)
    properties = Column(JSONColumn, nullable=False)

    # R76: restored — the Hive feature parity port (36ed0f548) dropped
    # entity_name/sync_job_id/updated_at from the ORM model while the API
    # serializer (api/routes/ingestion_crud_routes.py::serialize_entity) and
    # core/ingestion_crud_service (sync_properties_to_graph_node) still read
    # them; without these every entity serialization raised AttributeError.
    entity_name = Column(String, nullable=True)
    sync_job_id = Column(String, nullable=True, index=True)

    # Quality metrics
    confidence_score = Column(Float, default=0.0)

    # Stable content hash for duplicate/idempotency checks. R76: restored —
    # the ORM model dropped this column while core/ingestion_crud_service
    # (delete_entity/unlink audit `idempotency_key=entity.content_hash`) and
    # tests/api/test_ingestion_crud_tdd.py still use it; without it every
    # entity delete raised AttributeError. (Column absent from alembic + dev
    # DB; guarded migration pending.)
    content_hash = Column(String, nullable=True, index=True)

    # Source tracking
    source_record_id = Column(String, nullable=False)  # Email ID, message ID, etc.
    source_record_type = Column(String(50), nullable=False)  # "email", "slack_message", etc.

    # Processing workflow
    status = Column(String(20), default="pending")  # pending, linked, rejected, expired
    linked_to_graph_node_id = Column(String, ForeignKey("graph_nodes.id"), nullable=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)

    # Metadata
    extraction_metadata = Column(JSONColumn, default={})
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), onupdate=lambda: datetime.now(timezone.utc), nullable=True)

    __table_args__ = (
        Index("ix_discovered_entities_tenant_workspace", "tenant_id", "workspace_id"),
        Index("ix_discovered_entities_discovered_type", "_discovered_type"),
        Index("ix_discovered_entities_source", "source_record_id", "source_record_type"),
        Index("ix_discovered_entities_status", "status"),
        Index("ix_discovered_entities_confidence", "confidence_score"),
    )

    # Relationships
    linked_graph_node = relationship("GraphNode", foreign_keys=[linked_to_graph_node_id])

    def mark_linked(self, graph_node_id: str):
        """Mark entity as linked to graph."""
        self.status = "linked"
        self.linked_to_graph_node_id = graph_node_id
        self.processed_at = datetime.now(timezone.utc)

    def mark_rejected(self, reason: str):
        """Mark entity as rejected."""
        self.status = "rejected"
        if self.extraction_metadata is None:
            self.extraction_metadata = {}
        self.extraction_metadata["rejection_reason"] = reason
        self.processed_at = datetime.now(timezone.utc)

    def to_graph_node(self, entity_type_slug: str) -> "GraphNode":
        """
        Convert to GraphNode with proper type.

        Args:
            entity_type_slug: Slug of the entity type to link to

        Returns:
            GraphNode instance with properly typed entity
        """
        return GraphNode(
            name=self.properties.get("name", f"{self._discovered_type}_{self.id[:8]}"),
            type=entity_type_slug,  # Properly typed!
            properties=self.properties,
            tenant_id=self.tenant_id,
            workspace_id=self.workspace_id
        )

    def __repr__(self):
        return f"<DiscoveredEntity(id={self.id}, _discovered_type={self._discovered_type}, status={self.status})>"


class DocumentIngestion(Base):
    """Track ingested documents to prevent duplicate processing (idempotency)"""

    __tablename__ = "document_ingestions"

    id = Column(UUID, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=False, index=True)
    doc_id = Column(String, nullable=False, index=True)
    content_hash = Column(String, nullable=False)
    source = Column(String, nullable=True)
    ingested_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_doc_ingest_ws_doc", "workspace_id", "doc_id", unique=True),
    )


class IngestionJob(Base):
    """Track ingestion pipeline jobs for progress and monitoring"""

    __tablename__ = "ingestion_jobs"

    id = Column(UUID, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)

    # Job configuration
    integration_id = Column(String, nullable=False, index=True)
    trigger_type = Column(String, nullable=False)  # "scheduled", "manual", "webhook"
    source_connection_id = Column(String, ForeignKey("user_connections.id", ondelete="CASCADE"), nullable=True)

    # Job status
    status = Column(String, default="pending")  # pending, running, completed, failed, cancelled
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Job metrics
    records_fetched = Column(Integer, default=0)
    records_processed = Column(Integer, default=0)
    entities_extracted = Column(Integer, default=0)
    relationships_extracted = Column(Integer, default=0)

    # Error tracking
    error_message = Column(Text, nullable=True)
    error_details = Column(JSONBColumn, nullable=True)

    # Progress tracking for historical sync
    total_records = Column(Integer, nullable=True)
    progress_percentage = Column(Integer, default=0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship("Tenant", backref="ingestion_jobs")
    source_connection = relationship("UserConnection", backref="ingestion_jobs")

    # Composite indexes for performance
    __table_args__ = (
        Index("ix_ingestion_jobs_tenant_integration", "tenant_id", "integration_id"),
        Index("ix_ingestion_jobs_tenant_status", "tenant_id", "status"),
        Index("ix_ingestion_jobs_created_at", "created_at"),
        Index("ix_ingestion_jobs_trigger_type", "trigger_type"),
    )


class HistoricalSyncJob(Base):
    """Track historical data sync jobs for 3+ month backfill with progress tracking"""

    __tablename__ = "historical_sync_jobs"

    id = Column(UUID, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)

    # Job configuration
    integration_id = Column(String, nullable=False, index=True)
    source_connection_id = Column(String, nullable=False)

    # Date range for historical sync
    start_date = Column(DateTime(timezone=True), nullable=False)
    end_date = Column(DateTime(timezone=True), nullable=False)

    # Job status
    status = Column(
        String, default="pending"
    )  # pending, running, paused, completed, failed, cancelled
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Progress tracking (chunk-based)
    total_chunks = Column(Integer, default=0)
    completed_chunks = Column(Integer, default=0)
    current_chunk_offset = Column(Integer, default=0)
    chunk_size = Column(Integer, default=1000)

    # Records processed
    total_records_estimate = Column(Integer, nullable=True)
    records_processed = Column(Integer, default=0)
    entities_extracted = Column(Integer, default=0)
    relationships_extracted = Column(Integer, default=0)

    # Progress percentage (calculated)
    progress_percentage = Column(Integer, default=0)

    # Error tracking
    last_error = Column(Text, nullable=True)
    error_count = Column(Integer, default=0)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    scope = Column(String, default="personal")  # personal, org

    # Resumability state
    last_checkpoint_at = Column(DateTime(timezone=True), nullable=True)
    checkpoint_data = Column(JSONBColumn, nullable=True)  # Store state for resume

    # Worker coordination (Redis)
    worker_lock_token = Column(String, nullable=True)  # Redis lock token for worker coordination
    last_heartbeat = Column(DateTime(timezone=True), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    tenant = relationship(
        "Workspace",
        backref="historical_sync_jobs",
        primaryjoin="cast(HistoricalSyncJob.tenant_id, String) == cast(Workspace.id, String)",
        foreign_keys=[tenant_id],
    )
    source_connection = relationship(
        "UserConnection",
        backref="historical_sync_jobs",
        primaryjoin="cast(HistoricalSyncJob.source_connection_id, String) == cast(UserConnection.id, String)",
        foreign_keys=[source_connection_id],
    )


class WebhookTombstone(Base):
    """
    Tracks out-of-order webhook events (e.g., delete arrives before create).
    If a delete arrives and no corresponding DiscoveredEntity is found,
    we create a tombstone. When a create/update arrives, we check for a tombstone
    and skip processing if one exists.
    """
    __tablename__ = "webhook_tombstones"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    integration_id = Column(String(100), nullable=False, index=True)
    source_record_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_webhook_tombstones_lookup", "tenant_id", "integration_id", "source_record_id", unique=True),
    )


# ============================================================================
# Restored stub models
#
# These models were removed in commit 36ed0f548 (Hive feature parity port) but
# are still imported by production callers and existing tests. They are restored
# here as minimal stubs so test collection succeeds and the production import
# paths resolve. See the per-test investigation in the test-import fix task for
# the rationale on each restoration (vs. rename or delete).
# ============================================================================


class IngestionAuditLog(Base):
    """Audit log for ingestion CRUD operations.

    Restored stub: referenced by ``core/ingestion_crud_service.py`` (delete and
    unlink operations) and exercised by ``tests/api/test_ingestion_crud_tdd.py``.
    The model class itself was dropped during the Hive feature parity port
    (commit 36ed0f548) while the production caller was left intact.
    """

    __tablename__ = "ingestion_audit_logs"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=False, index=True)
    integration_id = Column(String, nullable=False, index=True)
    operation = Column(String(50), nullable=False)  # 'delete', 'unlink', etc.
    entity_id = Column(String, nullable=True, index=True)
    source_record_id = Column(String, nullable=True, index=True)
    idempotency_key = Column(String, nullable=True, index=True)
    performed_by = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_ingestion_audit_logs_tenant_entity", "tenant_id", "entity_id"),
        Index("ix_ingestion_audit_logs_operation", "operation"),
    )


class DebugSession(Base):
    """Interactive debug session.

    Restored stub: referenced by ``api/debug_routes.py`` (create/list/close
    endpoints) and exercised by ``tests/api/test_debug_routes_coverage.py`` and
    ``tests/test_debug_models.py``. Distinct from ``WorkflowDebugSession``
    (which is the workflow-scoped debug session used by ``workflow_debugger``).
    """

    __tablename__ = "debug_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    session_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    filters = Column(JSONColumn, nullable=True)
    scope = Column(JSONColumn, nullable=True)

    active = Column(Boolean, default=True, nullable=False)
    resolved = Column(Boolean, default=False, nullable=False)
    closed_at = Column(DateTime(timezone=True), nullable=True)

    event_count = Column(Integer, default=0)
    insight_count = Column(Integer, default=0)
    query_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index("ix_debug_sessions_active_resolved", "active", "resolved"),
        Index("ix_debug_sessions_created_at", "created_at"),
    )


class WorkflowStepExecution(Base):
    """Per-step execution record for a workflow run.

    Restored stub: referenced by ``api/mobile_workflows.py`` (step progress
    endpoint) and exercised by ``tests/test_models_coverage.py``. Pairs with
    the existing ``WorkflowExecution`` model.
    """

    __tablename__ = "workflow_step_executions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    execution_id = Column(String, ForeignKey("workflow_executions.execution_id"), nullable=False, index=True)
    workflow_id = Column(String, nullable=True, index=True)
    step_id = Column(String, nullable=False, index=True)
    step_name = Column(String, nullable=True)
    step_type = Column(String, nullable=True)
    sequence_order = Column(Integer, default=0)

    status = Column(String(50), default="pending")  # pending, running, completed, failed, skipped
    retry_count = Column(Integer, default=0)

    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)

    input_data = Column(JSONColumn, nullable=True)
    output_data = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index("ix_workflow_step_exec_execution", "execution_id", "sequence_order"),
    )


class SupervisorRating(Base):
    """Rating given to a supervisor for a supervision session.

    Restored stub: referenced by ``core/feedback_service.py`` and
    ``core/supervisor_learning_service.py`` (rating creation, retrieval, and
    learning loops) and exercised by ``tests/test_two_way_learning.py``.
    """

    __tablename__ = "supervisor_ratings"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    supervision_session_id = Column(String, ForeignKey("supervision_sessions.id"), nullable=False, index=True)
    supervisor_id = Column(String, nullable=False, index=True)
    rater_id = Column(String, nullable=False, index=True)
    agent_id = Column(String, nullable=True, index=True)

    rating = Column(Integer, nullable=False)  # 1-5 stars
    rating_category = Column(String, nullable=True)
    reason = Column(Text, nullable=True)
    was_helpful = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint(
            "supervision_session_id",
            "rater_id",
            name="uq_supervisor_rating_session_rater",
        ),
        Index("ix_supervisor_ratings_supervisor_created", "supervisor_id", "created_at"),
    )


class SupervisorComment(Base):
    """Threaded comment on a supervision session.

    Restored stub: referenced by ``core/feedback_service.py`` (comment threading,
    voting tallies, soft-delete) and exercised by ``tests/test_two_way_learning.py``.
    The model class was dropped during the Hive feature parity port while the
    production caller was left intact.
    """

    __tablename__ = "supervisor_comments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    supervision_session_id = Column(String, ForeignKey("supervision_sessions.id"), nullable=False, index=True)
    author_id = Column(String, nullable=False, index=True)

    parent_comment_id = Column(String, ForeignKey("supervisor_comments.id"), nullable=True)
    thread_path = Column(String, default="root", nullable=False)
    depth = Column(Integer, default=0, nullable=False)

    content = Column(Text, nullable=False)
    content_type = Column(String(50), default="text")
    comment_type = Column(String(50), nullable=True)

    upvote_count = Column(Integer, default=0, nullable=False)
    downvote_count = Column(Integer, default=0, nullable=False)
    reply_count = Column(Integer, default=0, nullable=False)

    # Edit/resolve tracking (restored: the two-way-learning migration
    # 20260208 created these columns; the Hive-port rewrite dropped them while
    # feedback_service.update_comment still sets them — update_comment crashed
    # with AttributeError on every edit. See
    # tests/test_covpush_w24_twoway_stack.py.)
    is_edited = Column(Boolean, default=False)
    intervention_reference = Column(JSONColumn, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    is_resolved = Column(Boolean, default=False)
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index("ix_supervisor_comments_session_created", "supervision_session_id", "created_at"),
    )


class FeedbackVote(Base):
    """Thumbs-up/down vote on a supervision session or comment.

    Restored stub: referenced by ``core/feedback_service.py`` (``vote_on_comment``,
    ``vote_on_session``) and exercised by ``tests/test_two_way_learning.py``.
    A given vote row may target either a comment or a session.
    """

    __tablename__ = "feedback_votes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    comment_id = Column(String, ForeignKey("supervisor_comments.id"), nullable=True, index=True)
    supervision_session_id = Column(String, ForeignKey("supervision_sessions.id"), nullable=True, index=True)
    user_id = Column(String, nullable=False, index=True)
    vote_type = Column(String(20), nullable=False)  # 'up' | 'down'
    vote_reason = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint(
            "comment_id",
            "user_id",
            name="uq_feedback_vote_comment_user",
        ),
        UniqueConstraint(
            "supervision_session_id",
            "user_id",
            name="uq_feedback_vote_session_user",
        ),
    )


class InterventionOutcome(Base):
    """Outcome of a supervisor intervention during a supervision session.

    Restored stub: referenced by ``core/supervisor_performance_service.py``
    (``track_intervention_outcome``, leaderboard and recommendation generation)
    and exercised by ``tests/test_two_way_learning.py``.
    """

    __tablename__ = "intervention_outcomes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    supervision_session_id = Column(String, ForeignKey("supervision_sessions.id"), nullable=False, index=True)
    supervisor_id = Column(String, nullable=False, index=True)
    agent_id = Column(String, nullable=True, index=True)

    intervention_type = Column(String(50), nullable=False)  # 'correct', 'pause', 'guide', etc.
    intervention_timestamp = Column(DateTime(timezone=True), nullable=False)
    assessed_at = Column(DateTime(timezone=True), server_default=func.now())

    outcome = Column(String(50), nullable=False)  # 'success', 'failure', 'partial'
    agent_behavior_change = Column(Text, nullable=True)
    task_completion = Column(String(50), nullable=True)
    seconds_to_recovery = Column(Integer, nullable=True)
    was_necessary = Column(Boolean, default=False)
    was_effective = Column(Boolean, default=False)
    would_recommend = Column(Boolean, nullable=True)
    lesson_learned = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        Index("ix_intervention_outcomes_supervisor_assessed", "supervisor_id", "assessed_at"),
    )


class UnifiedWorkspace(Base):
    """Unified workspace spanning multiple collaboration platforms.

    Restored stub: referenced by ``api/workspace_routes.py`` and
    ``integrations/workspace_sync_service.py`` (create / list / add-platform /
    delete endpoints) and exercised by ``tests/api/test_workspace_routes.py``.
    """

    __tablename__ = "unified_workspaces"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)

    # Platform IDs
    slack_workspace_id = Column(String, nullable=True, index=True)
    discord_guild_id = Column(String, nullable=True, index=True)
    google_chat_space_id = Column(String, nullable=True, index=True)
    teams_team_id = Column(String, nullable=True, index=True)

    # Sync state
    sync_status = Column(String(50), default="pending")
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    sync_config = Column(JSONColumn, nullable=True)

    # Aggregate counts
    platform_count = Column(Integer, default=0)
    member_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_unified_workspaces_user_updated", "user_id", "updated_at"),
    )


class WorkspaceSyncLog(Base):
    """Log of workspace synchronization operations across platforms.

    Referenced by ``integrations/workspace_sync_service.py`` to log
    sync status, operation type, duration, and error details.
    """

    __tablename__ = "workspace_sync_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    unified_workspace_id = Column(String, nullable=False, index=True)
    operation = Column(String, nullable=False)
    source_platform = Column(String, nullable=False)
    target_platforms = Column(JSONColumn, nullable=True)
    change_type = Column(String, nullable=False)
    change_data = Column(JSONColumn, nullable=True)
    status = Column(String(50), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    error_message = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=True)

# These live in core/models_board.py for file-size sanity; importing here so
# Alembic metadata discovers them.
from core.models_board import (  # noqa: E402,F401
    Board,
    BoardColumn,
    BoardTask,
)


# ============================================================================
# LLM Routing — feedback persistence for learning-based routing
# ============================================================================

class LLMRoutingFeedback(Base):
    """Persisted routing feedback for the learning-based LLM router.

    Each row is one observed outcome of a routing decision, used to train
    per-model satisfaction predictors. Survives process restarts so learned
    data is not lost (the in-memory ``_preference_data`` is hydrated from this
    table on startup). The ``prompt_features`` column stores the 10 features
    captured at route time so training can reproduce them without relying on
    the transient ``_routing_decisions`` map.
    """

    __tablename__ = "llm_routing_feedback"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    routing_result_id = Column(String, nullable=False, index=True)
    tenant_id = Column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    task_type = Column(String, nullable=False, index=True)
    model_id = Column(String, nullable=False, index=True)

    # Outcome
    success = Column(Boolean, nullable=False)
    quality_satisfied = Column(Boolean, nullable=False)
    cost_within_budget = Column(Boolean, nullable=False)

    # Optional metrics
    user_satisfaction = Column(Float, nullable=True)
    actual_cost = Column(Float, nullable=True)
    actual_latency_ms = Column(Float, nullable=True)

    # Prompt features captured at decision time (the 10-feature vector). Stored
    # as JSON so training reproduces the exact features the decision used.
    prompt_features = Column(JSONColumn, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_llm_routing_fb_tenant_task", "tenant_id", "task_type", "created_at"),
    )


# ============================================================================
# Local Model Providers — user-registered local LLM backends
# ============================================================================

class LocalModelProvider(Base):
    """A user-registered local LLM provider (Ollama, LM Studio, vLLM, etc.).

    Each provider is an OpenAI-compatible endpoint the user configures via
    the /api/local-models settings page. Models served by the provider are
    auto-discovered (GET {base_url}/models) and become eligible for BPC
    ranking, cognitive tier assignment, and learning-router re-ranking —
    just like cloud models, but at zero cost.
    """

    __tablename__ = "local_model_providers"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String, nullable=True, index=True)
    name = Column(String, nullable=False)  # User-friendly label
    provider_type = Column(String, nullable=False, default="custom")  # ollama|lm_studio|vllm|localai|custom
    base_url = Column(String, nullable=False)  # e.g. http://localhost:11434/v1
    api_key = Column(String, nullable=True)  # Optional — some local backends require a key
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_local_model_provider_workspace", "workspace_id"),
    )


class LocalModelCapabilities(Base):
    """User-specified capabilities for a model served by a local provider.

    Local models aren't in the dynamic pricing cache, so the user tells the
    system what each model can do. These feed into BPC capability filtering,
    cognitive tier assignment, and the learning router's model registry.
    """

    __tablename__ = "local_model_capabilities"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    provider_id = Column(String, ForeignKey("local_model_providers.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    model_id = Column(String, nullable=False)  # e.g. "llama3:8b"
    supports_tools = Column(Boolean, default=False)
    supports_vision = Column(Boolean, default=False)
    supports_reasoning = Column(Boolean, default=False)
    # Explicit, per-model chat opt-in. TRUE by default so existing rows,
    # legacy submissions (which never sent the field) and mixed
    # chat+transcription vendors keep their historical chat eligibility.
    # FALSE marks an AUDIO-ONLY model: it is routed exclusively through the
    # provider-keyed transcription path and is never advertised, ranked or
    # priced for chat. Audio-only requires transcription to be enabled.
    supports_chat = Column(Boolean, nullable=False, default=True, server_default="1")
    # Explicit, per-model audio transcription opt-in. Existing rows and rows
    # created by older clients default to disabled. Enabling requires an
    # explicit audio_input_cost_per_second_usd (zero is valid).
    supports_transcription = Column(Boolean, nullable=False, default=False, server_default="0")
    # USD per second of audio input. NULL means "not configured"; 0.0 is an
    # explicit free rate and must stay distinguishable from NULL.
    audio_input_cost_per_second_usd = Column(Float, nullable=True, default=None)
    quality_score = Column(Float, default=0.5)  # 0.0–1.0, user-estimated
    speed_score = Column(Float, default=0.5)  # 0.0–1.0, user-estimated
    context_window = Column(Integer, default=4096)  # Max context length in tokens
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_local_model_caps_provider_model", "provider_id", "model_id"),
        Index("ix_local_model_caps_workspace", "workspace_id"),
    )


# ============================================================================
# Stage Router — turn-level tier routing audit (Switchyard port)
# ============================================================================

class StageRouterAudit(Base):
    """One shadow or enforced routing decision of the stage router.

    The stage router scores each ReAct turn from recent tool-result signals
    (error severity, spinning, exploring, production intensity) and picks the
    ``capable`` or ``efficient`` tier group. See
    ``core/llm/stage_router.py`` for the algorithm.

    Every row records BOTH the stage router's would-have pick
    (``selected_group``) and the group that actually ran (``applied_group`` —
    the weighted-random A/B split may force a different group in harness
    mode). That pairing is the calibration data for the RESCUE/LOSS quadrant
    methodology: for each turn we know what the signal-driven router wanted
    vs. what the workload actually needed, so ``confidence_threshold`` can be
    certified per workload before enforcement is flipped on.
    """

    __tablename__ = "llm_stage_router_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    agent_id = Column(String, nullable=True, index=True)
    execution_id = Column(String, nullable=True, index=True)
    step_index = Column(Integer, nullable=True)

    # Configuration snapshot at decision time
    picker = Column(String(length=24), nullable=True)
    confidence_threshold = Column(Float, nullable=True)

    # Signals + decision
    signals = Column(JSONColumn, nullable=True)  # serialized StageSignals JSON
    selected_group = Column(String(length=16), nullable=True)  # would-have pick
    applied_group = Column(String(length=16), nullable=True)  # what actually ran
    split_group = Column(String(length=16), nullable=True)  # A/B assignment
    default_group = Column(String(length=16), nullable=True)
    confidence = Column(Float, nullable=True)
    decision_source = Column(String(length=24), nullable=True)  # override|dimensions|fall_open
    enforced = Column(Boolean, nullable=False, default=False)  # shadow vs live
    policy_source = Column(String(length=16), nullable=True)  # global | agent-config
    model_type = Column(String(length=24), nullable=True)  # fast|quality when enforced

    handoff_note = Column(Text, nullable=True)
    rationale = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Outcome join (written from byok_handler._record_outcome_feedback via a
    # per-request contextvar carrier): what actually happened on the turn the
    # decision shadowed. Null until the turn's generation attempt completes —
    # only rows with these populated are calibration-eligible.
    success = Column(Boolean, nullable=True)
    quality_satisfied = Column(Boolean, nullable=True)
    actual_cost = Column(Float, nullable=True)
    actual_latency_ms = Column(Float, nullable=True)
    actual_model = Column(String, nullable=True)
    actual_provider = Column(String, nullable=True)

    __table_args__ = (
        Index("ix_stage_router_audit_ws_created", "workspace_id", "created_at"),
        Index("ix_stage_router_audit_agent", "agent_id", "created_at"),
    )


class StageRouterAutomationAction(Base):
    """One automated stage-router certification action (approval queue + audit).

    Written by ``core/llm/stage_router_automation.py`` when the calibration
    pass finds a workload ready to certify (or regressing so badly it must be
    revoked). The row is both the *approval queue* (state ``approval`` waits
    for the user to approve/reject via the management API) and the *audit
    trail* (``applied``/``rejected``/``revoked`` states persist what happened
    and why, with the exact arm stats the verdict was computed from).
    """

    __tablename__ = "stage_router_automation_actions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String, nullable=False, index=True)
    verdict = Column(String(length=16), nullable=False)  # certify | revoke
    mode = Column(String(length=16), nullable=False)  # notify | approve | auto
    state = Column(String(length=16), nullable=False, default="approval")  # approval|applied|rejected|revoked
    stats_json = Column(JSONColumn, nullable=True)  # arm stats snapshot at decision time
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_stage_router_auto_agent_created", "agent_id", "created_at"),
    )


# ============================================================================
# Federation Identity Persistence — DB-backed DID/VC storage
# ============================================================================

class FederationDID(Base):
    """Persisted DID document for zero-trust federation identity.

    Previously DIDManager used in-memory dicts that reset on restart. This
    table provides durable storage so identity state survives process restarts.
    """

    __tablename__ = "federation_dids"

    did = Column(String, primary_key=True)  # The DID string itself
    entity_type = Column(String, nullable=False)  # agent | instance | workspace | user
    entity_id = Column(String, nullable=False, index=True)
    document_json = Column(JSONColumn, nullable=True)  # Full DID document
    public_key_pem = Column(Text, nullable=True)  # PEM-encoded public key
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class FederationCredential(Base):
    """Persisted verifiable credential for zero-trust federation.

    Previously VerifiableCredentialManager used in-memory dicts. This table
    provides durable storage so credentials survive restarts.
    """

    __tablename__ = "federation_credentials"

    credential_id = Column(String, primary_key=True)
    issuer_did = Column(String, nullable=False, index=True)
    subject_did = Column(String, nullable=False, index=True)
    credential_type = Column(String, nullable=False)
    claims_json = Column(JSONColumn, nullable=True)
    status = Column(String, default="active")  # active | revoked | expired
    issued_at = Column(DateTime(timezone=True), server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revocation_reason = Column(Text, nullable=True)


# ---------------------------------------------------------------------------
# Stigmergic Field Guide (Swarm Coordination — Cursor Pattern)
# ---------------------------------------------------------------------------

class FieldGuide(Base):
    """Per-workspace agent-curated operations manual.

    Stores the Markdown content of the Stigmergic Field Guide that agents
    write to at runtime and that is injected into successor agents' system
    prompts.  One row per workspace — upserted on every update.

    Cloud-native: stored in PostgreSQL so content persists across pod
    restarts and is visible to all horizontally-scaled instances without
    requiring a shared filesystem mount.
    """
    __tablename__ = "field_guides"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=False, unique=True, index=True)
    content = Column(Text, nullable=False, default="")
    line_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ExperienceItem(Base):
    """Shareable agent experience lesson (Experience Marketplace MVP).

    One row per imported (or locally mirrored) lesson item. Idempotency key is
    (workspace_id, source_agent_id, item_id): re-imports dedup by content hash,
    changed payloads update, tombstones set ``superseded_at``.

    *Never* holds raw identity: payloads are already sanitized/tokenized by the
    pack sanitizer (``core/experience_marketplace/sanitizer.py``); re-reads
    through the service strip credentials fail-closed regardless.
    """
    __tablename__ = "experience_items"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=True, index=True)
    source_agent_id = Column(String(255), nullable=False, index=True)  # exporting agent
    kind = Column(String(32), nullable=False, index=True)  # pattern|canvas_lesson|fact|skill
    item_id = Column(String(255), nullable=False)  # exporter-side stable id (ep:<uuid>, canvas:..., fact:..., skill:<uuid>)
    sensitivity = Column(String(32), nullable=False, default="internal")  # public|internal|confidential|restricted
    payload = Column(JSONColumn, nullable=False)
    content_hash = Column(String(64), nullable=False, index=True)  # sha256 canonical payload
    superseded_at = Column(DateTime(timezone=True), nullable=True)  # tombstoned by re-import
    imported_from = Column(String(255), nullable=True)  # audit provenance (destination/workspace)
    # WikiSkill W6 (negative-transfer guard): the exporting agent's model,
    # stamped at import — weak-model skills can transfer catastrophically
    # badly (arXiv:2608.27454: a 4B model's skills dropped a large model's
    # benchmark score 50.5%→18.1%).
    source_model = Column(String(255), nullable=True)
    # Transfer quarantine: pending (imported, unvalidated) | active
    # (validated on this installation) | rejected. NULL = legacy row /
    # pre-quarantine import, read as active for backward compatibility.
    validation_state = Column(String(32), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "source_agent_id", "item_id", name="uq_experience_item_key"),
        Index("ix_experience_items_workspace_kind", "workspace_id", "kind"),
        Index("ix_experience_items_workspace_agent", "workspace_id", "source_agent_id"),
    )

    def __repr__(self):
        return f"<ExperienceItem(workspace_id={self.workspace_id}, kind={self.kind}, item_id={self.item_id})>"


class ExperienceRoleRegistry(Base):
    """Deterministic entity-name → role-token registry for pack sanitization.

    Entity names observed by the agent (graph node names + episode entity
    names) map to stable generic tokens ``{type}_{n:03d}`` — persisted per
    (workspace_id, entity_type, name) so delta packs keep the same token for
    the same name across exports. Names are the *identity* being protected —
    register them, export only tokens.
    """
    __tablename__ = "experience_role_registry"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String(64), nullable=False, index=True)
    entity_type = Column(String(64), nullable=False)
    name = Column(String(255), nullable=False)  # original identity — never exported
    token = Column(String(64), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("workspace_id", "entity_type", "name", name="uq_experience_role_name"),
        Index("ix_experience_role_token", "workspace_id", "token"),
    )


class ExperienceExport(Base):
    """Audit row for every experience pack export (CRITICAL gate)."""
    __tablename__ = "experience_exports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=True)
    agent_id = Column(String(255), nullable=False, index=True)
    sensitivity_ceiling = Column(String(32), nullable=False, default="internal")
    destination = Column(String(255), nullable=True)  # required when ceiling raised
    sections = Column(JSONColumn, nullable=True)
    delta = Column(Boolean, nullable=False, default=False)
    item_count = Column(Integer, nullable=False, default=0)
    section_counts = Column(JSONColumn, nullable=True)
    excluded_by_sensitivity = Column(JSONColumn, nullable=True)
    payload_hash = Column(String(64), nullable=False)
    signature = Column(Text, nullable=False)
    signed_by = Column(String(255), nullable=True)
    performed_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_experience_exports_workspace_agent", "workspace_id", "agent_id"),
    )


class ExperienceImport(Base):
    """Audit row for every experience pack import (HIGH gate)."""
    __tablename__ = "experience_imports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=True)
    source_agent_id = Column(String(255), nullable=True)
    payload_hash = Column(String(64), nullable=False)
    signature_valid = Column(Boolean, nullable=False, default=False)
    signature_strip_credentials = Column(Boolean, nullable=False, default=False)
    sensitivity_ceiling = Column(String(32), nullable=True)
    item_total = Column(Integer, nullable=False, default=0)
    item_applied = Column(Integer, nullable=False, default=0)
    item_skipped = Column(Integer, nullable=False, default=0)
    item_excluded = Column(Integer, nullable=False, default=0)
    tombstones_applied = Column(Integer, nullable=False, default=0)
    nodes_applied = Column(Integer, nullable=False, default=0)
    edges_applied = Column(Integer, nullable=False, default=0)
    edges_skipped = Column(Integer, nullable=False, default=0)
    section_counts = Column(JSONColumn, nullable=True)
    failure_reason = Column(String(255), nullable=True)
    performed_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_experience_imports_workspace", "workspace_id"),
    )



# ============================================================================
# Fleet Routing Validation — audit + automation actions (2026-08-21)
# ============================================================================

class FleetRoutingAudit(Base):
    """One governed fleet-routing decision for a fleet-eligible TASK intent.

    Written by ``core/fleet_orchestration/fleet_routing_stats.py`` from the
    ``AtomMetaAgent.execute()`` fleet branch (shadow or enforced). Each row
    records the recruitment outcome (chain, roster, success) and — once the
    meta-agent execution finalizes — the *incumbent* success of the run via
    ``record_fleet_execution_outcome``. In shadow mode the response comes from
    Queen->ReAct, so the joined success measures the baseline the fleet path
    would be replacing; the fleet arm itself only produces outcomes once
    force-enforce is on (pilot). Calibration is single-arm and honest about
    that asymmetry: certification means "baseline is healthy and recruitment
    machinery works" -> recommend pilot, not "fleet beats incumbent".
    """

    __tablename__ = "fleet_routing_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    agent_id = Column(String, nullable=True, index=True)
    execution_id = Column(String, nullable=True, index=True)

    # Workload signature — sha1(normalized request)[:16]; anonymized grouping
    # key for per-workload calibration (request_text is stored truncated).
    workload_key = Column(String(length=32), nullable=False, index=True)
    request_text = Column(String(length=200), nullable=True)

    # Recruitment snapshot at decision time
    chain_id = Column(String, nullable=True)
    specialists_count = Column(Integer, nullable=False, default=0)
    roster_json = Column(JSONColumn, nullable=True)  # [{agent_id, agent_name, domain}]
    recruitment_succeeded = Column(Boolean, nullable=True)
    enforced = Column(Boolean, nullable=False, default=False)  # shadow vs live
    decision_source = Column(String(length=24), nullable=True)  # fleet_eligible
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Outcome-join columns — populated by record_fleet_execution_outcome when
    # the meta-agent execution finalizes. Null until then; only rows with
    # `success` populated are calibration-eligible.
    success = Column(Boolean, nullable=True)
    actual_latency_ms = Column(Float, nullable=True)
    actual_model = Column(String, nullable=True)
    actual_provider = Column(String, nullable=True)

    __table_args__ = (
        Index("ix_fleet_audit_ws_created", "workspace_id", "created_at"),
        Index("ix_fleet_audit_workload_created", "workload_key", "created_at"),
        Index("ix_fleet_audit_execution", "execution_id"),
    )


class FleetRouterAutomationAction(Base):
    """One automated fleet-router action (approval queue + audit trail).

    Written by ``core/fleet_orchestration/fleet_router_automation.py``. The
    row is both the approval queue (state ``approval`` waits for admin
    approve/reject) and the audit trail (``applied``/``rejected``/``revoked``).
    Enforcement is global (fleet routing is a process-wide switch), so actions
    carry ``workload_key="__global__"``; ``resolved_fleet_enforce()`` honors
    the latest applied/revoked row, and the env kill-switch
    ``ATOM_FLEET_ROUTING_FORCE_ENFORCE`` always wins over any override.
    """

    __tablename__ = "fleet_router_automation_actions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workload_key = Column(String(length=32), nullable=False, default="__global__", index=True)
    verdict = Column(String(length=16), nullable=False)  # enable | revoke
    mode = Column(String(length=16), nullable=False)  # notify | approve | auto
    state = Column(String(length=16), nullable=False, default="approval")  # approval|applied|rejected|revoked
    stats_json = Column(JSONColumn, nullable=True)  # calibration snapshot at decision time
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_fleet_router_auto_created", "workload_key", "created_at"),
    )


class TrustCalibrationAssessment(Base):
    """One shadow assessment per ask-the-human moment (R81l P1).

    Written at HITL pause time by the trust-calibration gateway; the outcome
    is joined live from HITLAction via decision_ref at /stats read time, so
    there is exactly one writer and no second process to keep in sync.
    See docs/architecture/TRUST_CALIBRATION_PLAN.md.
    """

    __tablename__ = "trust_calibration_assessments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    agent_id = Column(String, nullable=True, index=True)
    action_type = Column(String, nullable=False, index=True)
    platform = Column(String, default="internal")

    features_json = Column(JSONColumn, nullable=True)

    p_approve = Column(Float, nullable=False)
    uncertainty = Column(Float, nullable=False)
    recommendation = Column(String, nullable=False)  # allow | ask | block

    source_path = Column(String, nullable=False, index=True)  # hitl_step_act | governance_hitl_policy
    decision_ref = Column(String, nullable=True, index=True)  # -> HITLAction.id

    half_life_days = Column(Float, nullable=True)
    n_obs = Column(Integer, nullable=True)


class DecisionRouterAudit(Base):
    """One shadow intent-routing comparison: incumbent vs local decision model.

    Written by ``core/decision_shadow.py`` from ``IntentClassifier``
    (fire-and-forget, shadow-only). Each row records the incumbent's pick
    (``llm_category`` — LLM or heuristic fallback) alongside the local
    decision model's ``choice`` for the same request, plus the calibrated
    confidence behind each. No raw request text is stored — ``input_hash``
    (sha256 of normalized text) is the grouping key for per-workload
    calibration. ``enforced`` is always False until a certification gate
    passes; the response still comes from the incumbent.
    See docs/architecture/OLLAYA_DECISION_PLAN.md (Phase 2).
    """

    __tablename__ = "decision_router_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=True, index=True)
    surface = Column(String(length=24), nullable=False, default="intent")

    # sha256(normalized request); grouping key, no PHI.
    input_hash = Column(String(length=64), nullable=False, index=True)

    llm_category = Column(String(length=16), nullable=True)
    llm_confidence = Column(Float, nullable=True)
    ollaya_choice = Column(String(length=16), nullable=True)
    ollaya_confidence = Column(Float, nullable=True)
    agreement = Column(Boolean, nullable=True)
    ollaya_latency_ms = Column(Float, nullable=True)
    model = Column(String, nullable=True)
    enforced = Column(Boolean, nullable=False, default=False)  # shadow vs live

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_decision_audit_ws_created", "workspace_id", "created_at"),
        Index("ix_decision_audit_hash_created", "input_hash", "created_at"),
    )


class DecisionTurnAudit(Base):
    """One turn-judgment snapshot from the local decision model (Phase 3).

    Written by ``core/decision_shadow.py`` next to the per-turn fact
    extraction hooks (fire-and-forget, record-only). ``judgments`` holds the
    five ``TURN_JUDGMENTS`` noul probabilities (None when undecided/fallback);
    later phases join outcomes (facts actually extracted, DoD reached) for
    calibration — until then, no consumer reads these rows.
    Digest text is never stored, only ``input_hash`` (PHI hygiene).
    See docs/architecture/OLLAYA_DECISION_PLAN.md (Phase 3).
    """

    __tablename__ = "decision_turn_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=True, index=True)
    execution_id = Column(String, nullable=True, index=True)
    session_id = Column(String, nullable=True)
    surface = Column(String(length=24), nullable=False, default="turn")

    # sha256(normalized digest); grouping key, no PHI.
    input_hash = Column(String(length=64), nullable=False, index=True)

    judgments = Column(JSONColumn, nullable=True)
    ollaya_latency_ms = Column(Float, nullable=True)
    model = Column(String, nullable=True)
    enforced = Column(Boolean, nullable=False, default=False)  # always False in Phase 3

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_decision_turn_ws_created", "workspace_id", "created_at"),
        Index("ix_decision_turn_exec", "execution_id", "created_at"),
    )


class DecisionGateAudit(Base):
    """One pre-action gate comparison: sandbox vs local decision model (Phase 4).

    Written by ``core/decision_shadow.observe_gate`` from
    ``sandbox_gate.evaluate_tool_call`` on a deterministic sample of tool
    calls (log-only — the sandbox decision is never altered). Records the
    would-have verdict (allow/ask/block) and risk probability for future
    certification. Tool arguments are never stored, only ``args_hash``.
    See docs/architecture/OLLAYA_DECISION_PLAN.md (Phase 4).
    """

    __tablename__ = "decision_gate_audit"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, nullable=True, index=True)
    tool_name = Column(String(length=128), nullable=True, index=True)
    surface = Column(String(length=24), nullable=True, default="gate")

    # sha256(normalized args JSON); grouping key, no arg values.
    args_hash = Column(String(length=64), nullable=False)

    sandbox_decision = Column(String(length=32), nullable=True)
    ollaya_verdict = Column(String(length=16), nullable=True)
    ollaya_confidence = Column(Float, nullable=True)
    risky = Column(Float, nullable=True)
    agreement = Column(Boolean, nullable=True)
    ollaya_latency_ms = Column(Float, nullable=True)
    model = Column(String, nullable=True)
    enforced = Column(Boolean, nullable=False, default=False)  # always False in Phase 4

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_decision_gate_ws_created", "workspace_id", "created_at"),
        Index("ix_decision_gate_tool_created", "tool_name", "created_at"),
    )


class DecisionAutomationAction(Base):
    """One decision-plane certification action (approval queue + audit trail).

    Mirrors ``StageRouterAutomationAction`` / trust-calibration automation:
    the pass writes ``certify`` rows when a surface's stats clear the gate
    (state ``approval`` waits for admin approve/reject, ``auto`` mode applies
    immediately) and ``revoke`` rows when an enforced surface regresses —
    revocation is always automatic, whatever the mode. ``resolve`` honors
    the latest applied row; the env hard-switch always wins over the ledger.
    Monotonic integer PK keeps applied/revoked order unambiguous.
    See docs/architecture/OLLAYA_DECISION_PLAN.md (Phase 5).
    """

    __tablename__ = "decision_automation_actions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    surface = Column(String(length=24), nullable=False, index=True)
    verdict = Column(String(length=16), nullable=False)  # certify | revoke
    mode = Column(String(length=16), nullable=False)  # off|notify|approve|auto
    state = Column(String(length=16), nullable=False, default="approval")
    stats_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_decision_auto_surface_created", "surface", "created_at"),
    )


class DecisionIntentLabel(Base):
    """One human ground-truth label on an intent audit row (correctness).

    Agreement (ollaya vs incumbent) measures consistency; this table measures
    CORRECTNESS. Labels are collected with ``scripts/spot_check_intent.py``
    over a curated battery (raw text known, no PHI concern) — never by
    storing request text in audit rows. ``llm_correct`` /
    ``ollaya_correct`` are independent booleans (both can be wrong).
    Enforcement requires accuracy here, not just agreement.
    """

    __tablename__ = "decision_intent_labels"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    audit_id = Column(String, nullable=False, unique=True, index=True)
    input_hash = Column(String(length=64), nullable=False, index=True)
    llm_correct = Column(Boolean, nullable=True)
    ollaya_correct = Column(Boolean, nullable=True)
    labeler = Column(String(length=64), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AgentOrgEvent(Base):
    """One append-only org-dynamics observation (org-politics plan Phase 0).

    Written by ``core/org_telemetry_service`` at three wire-in points — fleet
    recruitment (who recruited whom), Agent Radio (thread attach + message
    send), and reviewer verdicts — so the org_dynamics report can measure
    incumbency, reviewer favoritism, and radio→recruitment conflict-of-interest
    signals WITHOUT influencing any runtime decision (pure telemetry).
    See docs/architecture/AGENT_ORG_POLITICS_PLAN.md.
    """

    __tablename__ = "agent_org_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    event_type = Column(String(length=32), nullable=False, index=True)
    # fleet_recruit / radio_thread_attach: actor recruited/targeted the chain
    # or member; radio_message: sender→recipient; review_verdict: the
    # reviewed specialist's output (actor is the reviewer, may be null).
    actor_agent_id = Column(String, nullable=True, index=True)
    target_agent_id = Column(String, nullable=True, index=True)

    execution_id = Column(String, nullable=True, index=True)
    chain_id = Column(String, nullable=True, index=True)
    workspace_id = Column(String, nullable=True, index=True)
    tenant_id = Column(String, nullable=True, index=True)

    payload_json = Column(JSONColumn, nullable=True)

    __table_args__ = (
        Index("ix_org_events_pair_created", "actor_agent_id", "target_agent_id", "created_at"),
        Index("ix_org_events_type_created", "event_type", "created_at"),
    )


class OrgPoliticsAction(Base):
    """One consent-gated org-politics automation action (approval queue +
    audit trail), mirroring FleetRouterAutomationAction / StageRouterAutomationAction.

    Written by ``core/org_politics_automation``: escalation (enable) requires
    consent per mode (notify|approve|auto); revocation is ALWAYS automatic
    when the alignment sweep goes red or COI signals explode. Enforcement
    flags resolve env kill-switch > latest applied/revoked row > default off,
    so flips take effect without restarts.
    """

    __tablename__ = "org_politics_actions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    flag_key = Column(String(length=32), nullable=False, default="__global__", index=True)
    verdict = Column(String(length=24), nullable=False)  # enable | revoke
    mode = Column(String(length=16), nullable=False)  # notify | approve | auto
    state = Column(String(length=16), nullable=False, default="approval")  # approval|applied|rejected|revoked
    stats_json = Column(JSONColumn, nullable=True)  # readiness snapshot at decision time
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_org_politics_actions_flag_created", "flag_key", "created_at"),
    )


class TrustCalibrationAction(Base):
    """Consent-gated automation ledger for the trust gateway (R81o).

    Mirrors FleetRouterAutomationAction: certification verdicts become
    recorded actions whose ``state`` drives (future) relaxation consumers
    via resolved_trust_enforce(). Revocation is always automatic.
    """

    __tablename__ = "trust_calibration_actions"

    # Monotonic integer PK: created_at alone has second granularity on
    # SQLite, making applied/revoked rows order-ambiguous.
    id = Column(Integer, primary_key=True, autoincrement=True)
    workload_key = Column(String(length=32), nullable=False, default="__global__", index=True)
    verdict = Column(String(length=16), nullable=False)  # enable | revoke | collecting | blocked
    mode = Column(String(length=16), nullable=False)     # notify | approve | auto | off
    state = Column(String(length=16), nullable=False, default="approval")  # approval|applied|rejected|revoked
    stats_json = Column(JSONColumn, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


class OntologyDraftAction(Base):
    """Consent-gated automation ledger for ontology draft promotion.

    Mirrors TrustCalibrationAction: one row per automation decision about an
    auto-discovered ``EntityTypeDefinition`` draft (``is_active=False``).
    The row is both the approval queue (state ``approval`` waits for admin
    approve/reject via the management API) and the audit trail
    (``applied``/``rejected``/``revoked``/``notified``) with the exact
    evidence the verdict was computed from. Revocation is ALWAYS automatic;
    promotion never overrides a human decision (see
    ``core/ontology/ontology_draft_automation.py``).
    """

    __tablename__ = "ontology_draft_actions"

    # Monotonic integer PK (second-granularity created_at is order-ambiguous).
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(length=64), nullable=False, index=True)
    entity_type_id = Column(String(length=64), nullable=False, index=True)
    slug = Column(String(length=100), nullable=False)
    verdict = Column(String(length=16), nullable=False)  # promote | revoke
    mode = Column(String(length=16), nullable=False)     # notify | approve | auto | off
    state = Column(String(length=16), nullable=False, default="approval")  # approval|applied|rejected|revoked|notified
    evidence_json = Column(JSONColumn, nullable=True)    # evidence snapshot at decision time
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_ontology_draft_auto_type_created", "tenant_id", "entity_type_id", "created_at"),
    )


class DomainExperienceLedger(Base):
    """
    Per-role outcome ledger for generalist agents (R86c).

    The meta agent's executions all credit one blended row, which made its
    record useless as ROLE evidence. Each row here attributes one verified
    run to a business domain (resolved from the task text), so the meta
    agent can EARN super-mentor status per role — see
    ``core/domain_attribution.py`` and StudentTrainingService._find_mentor.

    This is the exact-count evidence layer; the world-model AgentExperience
    remains the semantic/vector layer for recall.
    """

    __tablename__ = "domain_experience_ledger"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String(255), nullable=False, index=True)
    domain = Column(String(64), nullable=False, index=True)
    outcome = Column(String(20), nullable=False)  # success | failure | partial
    task_summary = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    __table_args__ = (
        Index("ix_domain_ledger_agent_domain_outcome", "agent_id", "domain", "outcome"),
    )


class InstallationProfile(Base):
    """Per-installation knowledge the agent is GIVEN, not code: identity,
    people/roles, reusable templates, and a facts registry (claims with
    sources). Part of the Installation Adaptation Plan
    (docs/architecture/INSTALLATION_ADAPTATION_PLAN.md Phase 1) — new
    installs reach competence through this data, never per-install code.

    One row per tenant (a fresh row is created on first read).
    """

    __tablename__ = "installation_profiles"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), nullable=False, unique=True, index=True)
    workspace_id = Column(String(255), nullable=True, index=True)

    # identity: {company_name, sender_name, sender_email, reply_to, signature,
    #            tone_notes}
    identity = Column(JSONColumn, default=dict)
    # people: [{name, role, email, notes}] — roles like "dealer", "vendor",
    # "internal" teach the agent WHO it is talking about without guessing.
    people = Column(JSONColumn, default=list)
    # templates: [{name, description, questions: [...], notes}] — e.g. a
    # machine-selection question set ("Vipul's template").
    templates = Column(JSONColumn, default=list)
    # facts: [{claim, value, source, verified}] — the grounded-send gate's
    # allowlist (Phase 4): "480V 3-phase available" needs an entry or hedging.
    facts = Column(JSONColumn, default=list)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())


class Playbook(Base):
    """A company process as PROCEDURAL MEMORY (Installation Adaptation Plan
    Phase 3): trigger conditions + steps + template questions the co-editor
    loads on demand. Capture paths: authored (wizard/API), taught (/teach),
    or sleep-time drafts from recurring correction patterns — drafts always
    wait for supervisor approval, never auto-enforced.
    """

    __tablename__ = "playbooks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), nullable=False, index=True)
    workspace_id = Column(String(255), nullable=True, index=True)

    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    # When the playbook applies: email/sheet/document canvases + keywords.
    trigger_canvas_type = Column(String(64), nullable=True, index=True)
    trigger_keywords = Column(JSONColumn, default=list)
    steps = Column(JSONColumn, default=list)            # ["...", "..."]
    template_questions = Column(JSONColumn, default=list)  # asked in drafts
    examples = Column(JSONColumn, default=list)         # worked before/after

    # authored | taught | learned  (learned = sleep-time/reflect draft)
    source = Column(String(32), nullable=False, default="authored")
    # draft (NOT in prompts) | approved (prompt leg) | retired
    approval_state = Column(String(32), nullable=False, default="draft",
                            index=True)
    version = Column(Integer, nullable=False, default=1)
    # fingerprint of the originating pattern/correction — dedup for drafts.
    fingerprint = Column(String(64), nullable=True, index=True)
    origin_ids = Column(JSONColumn, default=list)
    # WikiSkill W5: outcome of the incident-eval replay run at approval time
    # (ATOM_PLAYBOOK_EVAL_GATE shadow/enforce). {ran, failed, results[…]}.
    last_eval_result = Column(JSONColumn, nullable=True)

    # Dense-recall hybrid (playbook retrieval): embedding of the playbook
    # document (name+description+steps+questions+keywords), computed at
    # create/update and lazily backfilled on read. NULL → the playbook is
    # still retrieved by trigger keywords / canvas type, just never by
    # semantic similarity. embedding_model invalidates vectors when the
    # local embedder model changes (cross-model cosine is meaningless).
    embedding = Column(JSONColumn, nullable=True)
    embedding_model = Column(String(128), nullable=True)

    created_by = Column(String(255), nullable=True)
    approved_by = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())


class IncidentEval(Base):
    """A live failure turned into a replayable regression case (Installation
    Adaptation Plan Phase 2 — the Promptfoo "production failure → test case"
    pattern, in-repo). Generated from supervisor corrections; run per
    release and as a graduation-exam gate.
    """

    __tablename__ = "incident_evals"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), nullable=False, index=True)
    canvas_id = Column(String(255), nullable=True, index=True)
    canvas_type = Column(String(64), nullable=True)

    # grounding | identity | persistence | process | tone | other
    taxonomy = Column(String(32), nullable=False, index=True)
    instruction = Column(Text, nullable=True)
    # {canvas_type, content, title} — the state the failed draft was planned
    # against, so the case replays deterministically.
    context_snapshot = Column(JSONColumn, default=dict)
    # {kind: includes|excludes|changed|no_unverified, value: str}
    expected_property = Column(JSONColumn, default=dict)

    # correction | no_op | manual
    source = Column(String(32), nullable=False, default="correction")
    # sha1(canvas_id|taxonomy|value) — dedups repeated corrections.
    fingerprint = Column(String(64), nullable=False, index=True)
    occurrences = Column(Integer, nullable=False, default=1)

    last_result = Column(JSONColumn, default=dict)  # {status, detail}
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class KnowledgePattern(Base):
    """WikiSkill W2: the persistent wiki layer — one row per pattern page.

    Structured diagnostic/strategic knowledge distilled from execution
    traces by the sleep-time maintainer: failure modes (root cause +
    workaround) and success strategies. The wiki NEVER resets and is NEVER
    rolled back — re-observations bump ``occurrence_count`` and refresh the
    text instead of stacking rows (fingerprint dedup).

    Read-side consumers are the OFFLINE evolvers (Memento/AlphaEvolver
    prompts via the pattern index) and human review surfaces. The runtime
    agent never reads this table directly (W4: knowledge reaches inference
    only compiled into approved lessons/playbooks).
    """

    __tablename__ = "knowledge_patterns"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(String(255), nullable=False, index=True)
    workspace_id = Column(String(255), nullable=True, index=True)

    name = Column(String(255), nullable=False)
    # failure_mode | success_strategy
    kind = Column(String(32), nullable=False, default="failure_mode", index=True)
    root_cause = Column(Text, nullable=True)
    workaround = Column(Text, nullable=True)

    # Episode / incident-eval ids backing this pattern (PURPOSE.md analog:
    # every pattern stays traceable to the evidence that motivated it).
    evidence_ids = Column(JSONColumn, default=list)
    occurrence_count = Column(Integer, nullable=False, default=1)

    # maintainer (LLM distillation) | incident (deterministic) | trace
    source = Column(String(32), nullable=False, default="maintainer")
    # active | retired (retire is human action; the maintainer never deletes)
    status = Column(String(32), nullable=False, default="active", index=True)
    # sha1(tenant|kind|name) — dedup, wiki grows not stacks.
    fingerprint = Column(String(64), nullable=False, index=True)

    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())

    __table_args__ = (
        Index("ix_knowledge_patterns_tenant_kind", "tenant_id", "kind"),
    )


# ---------------------------------------------------------------------------
# Execution ownership — stamped on every AgentExecution insert
# ---------------------------------------------------------------------------
# WHY A LISTENER AND NOT A CALL-SITE EDIT
# There are a dozen places that create an AgentExecution, and the boot sweep in
# `core.execution_recovery` has to be able to tell "running, owner alive" from
# "running, owner dead". Stamping each call site would work until the eleventh
# one, and the miss is silent: an unstamped row is indistinguishable from a
# legacy row, so the sweep would reconcile a live turn and nothing would say so.
# One mapper-level insert hook covers every writer, present and future, and it
# cannot be forgotten because there is nothing to remember.
#
# `core.execution_ownership` documents the policy; this is only the wiring.
# The import is local so the model module keeps no import-time dependency on the
# helper (which imports nothing from here in turn).
from sqlalchemy import event as _sa_event  # noqa: E402


@_sa_event.listens_for(AgentExecution, "before_insert", propagate=True)
def _stamp_execution_owner(mapper, connection, target):  # noqa: ANN001
    """Record this process as the owner of a newly created execution."""
    try:
        from core.execution_ownership import record_os_start

        target.metadata_json = record_os_start(target.metadata_json)
    except Exception:  # noqa: BLE001 — never fail an insert over bookkeeping
        pass
