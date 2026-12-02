# ATOM Architecture Documentation

> **Reference scope (2026-12-02):** This page retains a historical component/design
> map. It is not a verified request trace, a promise that every integration is
> enabled, or production qualification. Atom's current app is single-tenant;
> workspace/user scope and compatibility tenant fields still matter. Dependency
> versions come from [package.json](../../frontend-nextjs/package.json), not a
> fixed version label in this drawing. Local state uses SQLite by default and
> embedded file-backed stores; configured PostgreSQL and optional WebSocket
> pub-sub have separate operational requirements.
>
> Use the [current API reference](../architecture/API_REFERENCE.md),
> [graduation reference](../agents/graduation.md),
> [verified workflows](../demo/VERIFIED_WORKFLOWS.md), and
> [goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md) for current boundaries.
> Registration of a service or retrieval of a lesson does not prove successful
> live operation, learning transfer or unrestricted autonomy. Promotion follows
> the current qualification/policy path, including explicit owner exceptions.

## Overview

ATOM is a comprehensive AI-powered task orchestration and management platform with web and desktop applications. This document describes the current architecture focusing on the unified authentication system and integration framework.

## Architecture Overview

ATOM is a unified platform designed for both human-in-the-loop and fully autonomous agent operations. The following diagram illustrates the interaction between the interface, orchestration, intelligence, and persistence layers.

```mermaid
graph TB
    subgraph UI ["🎨 Frontend Layer (Next.js web)"]
        Canvas["Interactive Canvas UI<br/>(Real-time State)"]
        Dashboard["Admin Dashboard<br/>(BYOK/Analytics)"]
        Chat["Agent Chat Interface"]
    end

    subgraph API ["⚡ API & Orchestration (FastAPI)"]
        Router["Enhanced AI Workflow Router"]
        WS["WebSocket Server<br/>(Real-time Collaboration)"]
        
        subgraph Coordination ["🎛️ Coordination & Automation Tier"]
            Orchestrator["Advanced Workflow Orchestrator<br/>(System Spinal Cord)"]
            BackgroundRunner["Background Agent Runner<br/>(Autonomous Scheduled Jobs)"]
            BatchSync["Automated Data Sync<br/>(Deterministic Workers)"]
        end
    end

    subgraph LLM ["🧠 LLM & Intelligence Tier"]
        LLMService["LLMService<br/>(Cognitive Entry Point)"]
        BYOK["BYOKHandler<br/>(Scoped provider credentials)"]
        Tiering["Cognitive Tiering<br/>(5-Tier Logic)"]
        
        subgraph Evolution ["🧬 Self-Evolution & Learning Loop"]
            Reflection["ReflectionPool<br/>(Mistake Storage / Critique)"]
            Graduation["Governed graduation review<br/>(Readiness and authorized promotion)"]
        end
    end

    subgraph MCP_Layer ["🔌 Tool Protocol (MCP)"]
        MCP["MCP Service<br/>(Tool Projection)"]
        ToolSearch["MCP Tool Search<br/>(Semantic Discovery)"]
    end

    subgraph Core_Integrations ["📡 Core Integration Services"]
        CRM["CRM Services<br/>(Salesforce / HubSpot)"]
        Finance["Finance Services<br/>(Stripe / QuickBooks)"]
        Comm["Comm Services<br/>(Slack / Teams / WhatsApp)"]
        Storage["Storage Services<br/>(Drive / Dropbox / S3)"]
    end

    subgraph Persistence ["💾 Persistence Layer"]
        Postgres["SQLAlchemy state<br/>(SQLite default / configured PostgreSQL)"]
        LanceDB["LanceDB<br/>(Mistake Memory / RAG)"]
        Redis["Optional Redis / Valkey<br/>(WebSocket pub-sub)"]
    end

    %% Wiring
    UI --> Router
    UI --> WS
    
    %% THREE INDEPENDENT PATHS TO INTELLIGENCE
    Router -- "Direct Chat / Agent Ops" --> LLMService
    Router -- "Multi-Step Workflow Trigger" --> Orchestrator
    BackgroundRunner -- "Scheduled Autonomous Task" --> LLMService
    
    %% THE GRADUATION TRIGGERS (DUAL-PATH)
    LLMService -. "Recorded work evidence" .-> Graduation
    BackgroundRunner -. "Proposed periodic review" .-> Graduation
    
    %% REVIEWED LEARNING CONCEPTS
    LLMService -- "1. Record Mistake / Critique" --> Reflection
    Reflection -- "2. Persist to Mistake Memory" --> LanceDB
    LLMService -- "3. Candidate guidance retrieval" --> LanceDB
    
    %% THE GRADUATION LOGIC
    Graduation -- "1. Read scoped episode evidence" --> Postgres
    Graduation -- "2. Authorized maturity change" --> Postgres
    
    %% Standard Connections
    Orchestrator --> LLMService
    Orchestrator --> Core_Integrations
    Router --> Core_Integrations
    BackgroundRunner --> Core_Integrations
    BatchSync --> Core_Integrations
    LLMService --> MCP
    MCP --> Core_Integrations
    MCP --> ToolSearch
    
    %% Data Wiring
    Router --> Postgres
    LLMService --> BYOK
    WS -. optional pub-sub .-> Redis
    Core_Integrations --> Postgres
```

### Execution, learning and graduation boundaries

The drawing groups chat, scheduled work and workflow components; their actual
entry points and owners differ. It does not certify that every depicted edge is
an enabled connection in the core release. Current API routes, source-backed
qualification and the goal map take precedence over historical component names.

Recorded lessons and failure evidence can provide candidate context. Saving or
retrieving that context is not a measured guarantee that a model applies it on
new work. There is no universal model choice implied by this map.

Graduation assesses scoped episode evidence and the current qualification/policy
path. A task success or a proposed periodic review is not automatic promotion,
skill installation or authorization for an external effect. Use the linked
comprehensive graduation reference for maturity, exceptions and autonomy goals.

---

*This document is maintained by the ATOM development team. Last updated: March 2026*
## Frontend to Backend Migration (February 2026)

### Migration Overview

**Date Completed**: February 2, 2026

In Phase 1.5, the platform migrated from direct database access in the Next.js frontend to a centralized backend API architecture. This migration improves security, maintainability, and auditability.

### Architecture Changes

#### Before Migration

```
Frontend (Next.js) ──┐
                       │
                       ├───> PostgreSQL (via pg library)
                       │
                       └──> Direct SQL queries (lib/db.ts)
```

**Issues**:
- Tight coupling between frontend and database
- Business logic scattered across frontend
- SQL queries in frontend code
- Difficult to audit and govern
- Security risks (SQL injection)

#### After Migration (Current)

```
Frontend (Next.js) ──┐
                       │
                       └──> HTTP Requests
                              │
                              ▼
                    Backend API (FastAPI)
                              │
                    ┌─────────────────────────┐
                    │  Authentication (JWT)      │
                    │  - User Context           │
                    │  - Role-Based Access      │
                    │  └─────────────────────────┘
                              │
                              ▼
                    SQLAlchemy ORM
                              │
                              ▼
                        PostgreSQL Database
```

**Benefits**:
- ✅ Centralized business logic in backend
- ✅ Consistent authentication across all clients
- ✅ Automatic audit logging
- ✅ SQL injection protection via ORM
- ✅ Type-safe API with Pydantic validation
- ✅ Instant rollback via feature flag

### Migration Components

#### 1. Backend API Routes

**Location**: `backend/api/`

Six new route groups created:
- `user_management_routes.py` - User profile and sessions
- `email_verification_routes.py` - Email verification
- `tenant_routes.py` - Multi-tenancy support
- `admin_routes.py` - Admin user management
- `meeting_routes.py` - Meeting attendance tracking
- `financial_routes.py` - Financial accounts and net worth

**Total Endpoints**: 12 new API endpoints

#### 2. Database Models

**Location**: `backend/core/models.py`

Seven new models added:
- `EmailVerificationToken` - Email verification codes
- `Tenant` - Multi-tenancy support
- `AdminRole` - Admin role definitions
- `AdminUser` - Administrative users
- `MeetingAttendanceStatus` - Meeting tracking
- `FinancialAccount` - Financial accounts
- `NetWorthSnapshot` - Net worth history

User model updated with:
- `email_verified` - Email verification status
- `tenant_id` - Tenant association

#### 3. Frontend API Client

**Location**: `frontend-nextjs/lib/api.ts`

Enhanced with six API modules:
- `userManagementAPI` - User operations
- `emailVerificationAPI` - Email verification
- `tenantAPI` - Tenant operations
- `adminAPI` - Admin management
- `meetingAPI` - Meeting attendance
- `financialAPI` - Financial data

#### 4. Feature Flag

**Environment Variables**:
```bash
# Enable backend API (new behavior)
NEXT_PUBLIC_USE_BACKEND_API=true

# Use direct DB (original behavior)
NEXT_PUBLIC_USE_BACKEND_API=false
```

**Purpose**: Allows instant rollback by toggling one flag

#### 5. Frontend Updates

**Files Modified**: 8 frontend API files

Each file updated with conditional logic:
```typescript
if (USE_BACKEND_API) {
  // Call backend API
  const result = await apiClient.someMethod();
} else {
  // Fall back to direct DB query
  const result = await query('SQL...');
}
```

**Modified Files**:
- `lib/auth.ts` - Authentication integration
- `pages/api/auth/verify-email.ts`
- `pages/api/auth/register.ts`
- `pages/api/auth/forgot-password.ts`
- `pages/api/auth/reset-password.ts`
- `pages/api/auth/sessions.ts`
- `pages/api/auth/send-verification-email.ts`
- `pages/api/meeting_attendance_status/[taskId].ts`

### API Documentation

See `docs/FRONTEND_TO_BACKEND_API.md` for complete API documentation including:
- Endpoint specifications
- Request/response formats
- Authentication requirements
- Error responses
- Rate limiting

### Performance Impact

**Cached governance**: <1ms (unchanged)
**Agent resolution**: <50ms (unchanged)
**API response time**: Target p95 <500ms

### Feature Flag Usage

#### Enable Backend API (Production Mode)
```bash
# frontend-nextjs/.env.local
NEXT_PUBLIC_USE_BACKEND_API=true
NEXT_PUBLIC_API_URL=http://localhost:8001
```

#### Disable (Rollback to Direct DB)
```bash
# frontend-nextjs/.env.local
NEXT_PUBLIC_USE_BACKEND_API=false
NEXT_PUBLIC_API_URL=http://localhost:8001
```

### Migration Statistics

| Metric | Value |
|--------|-------|
| Backend Files Created | 6 route files |
| Database Models Added | 7 models |
| Frontend Files Modified | 8 files |
| API Endpoints Created | 12 endpoints |
| Lines of Code Added | ~2,500 |
| Test Cases Created | 40+ |

### Rollback Procedure

If issues occur:

1. **Instant Rollback** (0 minutes):
   ```bash
   cd frontend-nextjs
   echo "NEXT_PUBLIC_USE_BACKEND_API=false" >> .env.local
   npm run dev
   ```

2. **Investigate Backend** (parallel):
   - Check backend logs: `backend/`
   - Test endpoint: `curl http://localhost:8001/api/users/me`
   - Review errors

3. **Fix and Re-enable**:
   - Fix backend issue
   - Set `NEXT_PUBLIC_USE_BACKEND_API=true`
   - Restart frontend

### Monitoring

**Key Metrics to Track**:
- API response time (p50, p95, p99)
- Error rate by endpoint
- Database connection pool usage
- Cache hit rate
- Frontend error rate (Sentry)

**Log Locations**:
- Backend: Server console + `logs/atom.log`
- Frontend: Browser console + Next.js logs

---
