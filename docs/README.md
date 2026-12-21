# ⚛️ Atom Documentation Hub

## Start with a working employee

[Correct a lesson and review its history](guides/TEACHING_HISTORY.md)

[Install and run the sample](getting_started/quick-start.md) →
[teach, correct and resume work](demo/VERIFIED_WORKFLOWS.md) →
[check tested scope](acceptance/VERIFIER_ACCEPTANCE_2026-11-01.md).

For an assignment waiting on an external answer, see how to
[configure and recover an Outlook reply wait](guides/ASSIGNMENT_MAILBOX_REPLIES.md).
The guide records controlled verification and the remaining live-delivery checks.

For the current setup entry point, start with the [main README](../README.md).
The historical first-use snapshot is `successor-first-use-2026-11-01`.
For current readiness evidence, use the
[2026-11-17 current goal map](engineering/CURRENT_GOAL_MAP_2026_11_17.md) and the
[2026-11-14 detailed readiness evidence index](engineering/CURRENT_READINESS_EVIDENCE_INDEX_2026_11_14.md).
The map is the current release/navigation overlay and names the cut it was written at;
the index remains the detailed historical ledger. Together they cover all 18
canonical goals and all 143 original claims, preserve the historical 111/123
result and list the remaining user-boundary gates; neither is a claim that the
app is complete.
The accepted milestone covers **111/123 frozen functional claims** in documented
local/controlled configurations. Historical evidence and later correctness fixes
remain separately identified in the [successor notes](acceptance/SUCCESSOR_RELEASE_2026-11-01.md).
At that recorded milestone, first use was about **5 min 15 s with warm package caches**; 15 minutes
is a cold-install target. The sample needs no cloud key or connected account.

Atom is a self-hosted AI agent platform for business tasks and AI governance.
The guides cover implementation, planned designs and historical experiments;
a navigation link is not a claim that every feature or environment is qualified.
Check the documented evidence and release profile before relying on a capability.

The [documentation and diagram completion gate](engineering/AGENT_GOAL_COMPLETION_DIRECTIVE_2026_11_06.md#documentation-and-diagram-completion-gate--docs-ref-01)
tracks reference accuracy as part of app completion. The initial
[reference/diagram inventory](engineering/reference_inventory_ac2b73778_20261108.json)
is a source-bound triage map, not a completed accuracy audit.

> [!NOTE]
> Are you setting up Atom for the first time? See the [🚀 Quick Start Guide](getting_started/quick-start.md) or follow the [📖 User Guide Index](USER_GUIDE_INDEX.md).

---

## 🗺️ Navigation Index

To keep configuration and reference material easily discoverable, the documentation is organized into six core pillars:

### 1. 🚀 Getting Started & Operations
Setup and operating procedures, with deployment prerequisites and qualification limits.
- [Quick Start Guide](getting_started/quick-start.md) — install and run the local sample
- [Installation Guide](getting_started/INSTALLATION.md) — setup options and their environment prerequisites
- [Production Readiness](operations/production-readiness.md) — Pre-flight checklist for staging and production
- [Monitoring & Health](operations/monitoring.md) — Prometheus integration, health checks, and alerts

### 2. 🛡️ AI Governance, Sandbox & Security
Permissions, human review, execution boundaries and security design; host-specific isolation still needs its recorded qualification.
- [Execution Sandbox Layer](architecture/SANDBOX_LAYER.md) — filesystem/egress controls, AST checks and host-dependent isolation design
- [Execution Sandbox Concept Guide](guides/EXECUTION_SANDBOX.md) — **NEW** Deep dive: phases, config, tripwires, audit
- [Sandbox Policy Design](architecture/GOVERNANCE_STANDARDIZATION.md) — Detailed governance standards and enforcement rules
- [Package Security](security/packages.md) — Vulnerability scanning and package isolation systems (PyPI, npm)
- [Data Protection](security/DATA_PROTECTION.md) — Fernet encryption, secrets management, migration

### 3. 🧠 Memory & Routing Intelligence
Episodic memory systems, GraphRAG community expansion, hybrid search, and cognitive tiering.
- [Context Memory Design](architecture/CONTEXT_MEMORY.md) — Durable-fact extraction, token compression, and graduation memory consolidation
- [Learning-Based LLM Router](architecture/LEARNING_LLM_ROUTER.md) — Outcome predictors, re-ranking, and EMA protocol routing
- [Episodic Memory](intelligence/episodic-memory.md) — How agents build, retrieve, and refine personal experiences
- [GraphRAG](intelligence/graphrag.md) — Leiden community summaries and hybrid graph-episodic search routing
- [Agent Hybrid Search](architecture/AGENT_HYBRID_SEARCH.md) — **NEW** BM25 + vector RRF fusion for `documents.search` (semantic + precise, citable)
- [Knowledge VFS](architecture/KNOWLEDGE_VFS.md) — **NEW** Agent-native document tree — `ls`/`cat`/`grep` with line-numbered citations
- [Oracle Verification](architecture/ORACLE_VERIFICATION.md) — **NEW** Postcondition oracle re-derives success against the system of record
- [Arbor Hypothesis Tree](architecture/ARBOR_FRAMEWORK.md) — MCTS search and cumulative tree memory persistence
- [Self-Evolving Harness](architecture/HARNESS_EVOLUTION.md) — Offline trace analysis, weakness mining, and auto-mutation patches
- [Memory Systems Concept Guide](guides/MEMORY_SYSTEMS.md) — **NEW** Three-tier recall, episodic memory, self-evolution

### 4. 👥 Multi-Agent Orchestration
Workflows, event buses, and multi-agent roles (Queen, Fleet Admiral, lateral radio).
- [Meta-Agent System](agents/meta-agent.md) — Conductor parallel consensus, fleet recruitment, and cognitive routing
- [Queen Agent User Guide](guides/QUEEN_AGENT_USER_GUIDE.md) — Step-by-step workflow builder guidelines
- [Fleet Admiral](agents/fleet-admiral.md) — Orchestrating fleets for unstructured task resolution
- [Fleet Orchestration](architecture/FLEET_ORCHESTRATION.md) — **NEW** CSO→Division→Specialist wiring, ranked specialist matching, depth-enforced delegation
- [Agent Radio](architecture/AGENT_RADIO.md) — **NEW** Lateral peer-to-peer messaging (mention-first, budget-governed)
- [Agent Environment](architecture/AGENT_ENVIRONMENT.md) — **NEW** Goal-driven ReAct loop, `definition_of_done` termination, stuck-detection
- [Reviewer Loop](architecture/REVIEWER_LOOP.md) — **NEW** Re-delegation on review rejection + diversity-aware MoA
- [Agent Maturity & Governance](guides/AGENT_MATURITY_GOVERNANCE.md) — **NEW** Tier system, governance flow, graduation

### 5. 🔌 Integrations & Canvas Automation
Third-party APIs, real-time collaboration canvas, and headless Office co-editing.
- [Integrations Overview](integrations/OVERVIEW.md) — API integrations, resilience layers, and circuit breakers
- [Third-Party App Integrations](integrations/THIRD_PARTY_INTEGRATIONS.md) — connector adapters, OAuth, governance and webhooks; qualification varies
- [LLM Providers Guide](guides/LLM_PROVIDERS.md) — configured providers, setup, cost considerations and routing
- [OpenCode Go Provider](guides/OPENCODE_GO_PROVIDER.md) — subscription gateway setup; model availability and plan limits vary
- [Office Automation Guide](guides/ATOM_OFFICE_AUTOMATION_GUIDE.md) — Word, Excel (with formulas), PowerPoint co-editing, and transactional canvas snapshots/rollbacks
- [Mini-Apps Architecture](architecture/MINI_APPS.md) — canvas-app design and supported runtime boundaries; microVM host qualification is separate
- [Mini-Apps User Guide](guides/MINI_APPS_GUIDE.md) — Create, run, and collaborate on mini-apps
- [Firecracker Host Setup](deployment/FIRECRACKER_HOST_SETUP.md) — Provision the microVM runtime for mini-apps
- [Browser Automation](integrations/browser-automation.md) — Sandboxed browser scraping and element interaction

### 6. 🛠️ Development & Testing
Contribution standards, debugging procedures, and testing frameworks.
- [Development Setup](development/setup.md) — Venv configuration, local DB seeding, and code style
- [Testing Index](testing/index.md) — Testing patterns (E2E journey tests, property-based tests, stress tests)
- [Bugs Found and Fixed](architecture/BUGS_FOUND_AND_FIXED.md) — Defect analysis log from E2E integration test runs

---

## 📑 Document Index
Browse the **[Atom Alphabetical Index](INDEX.md)** for additional references.
Its coverage and the status of linked material are part of the reference audit above.

## Connected business-workflow implementation

Use the [supplier bill review guide](guides/BOOKKEEPING_REVIEW.md) to compare an invoice with a purchase order and receiving record, then prepare questions for an accountant.

[Two-agent Brennan work orders](engineering/brennan/README.md) cover WorkDrive/OneDrive
knowledge, Zoho/Microsoft integration, quote preparation, bookkeeping and complex
durable work. They are implementation requirements, not additional acceptance claims.

The [domain-independent product contract](engineering/DOMAIN_INDEPENDENCE.md)
keeps company policies in teaching/configuration and provider behavior in adapters;
Brennan is a reference deployment, not a hardcoded product boundary.

The [explicit collaboration authority record](engineering/EXPLICIT_COLLABORATION_AUTHORITY_2026_11_17.md)
documents the semantic specialist-request requirement, the early pre-reply
route with unchanged operator pilot/shadow gates, and durable pending/CAS
authority — bounded offline evidence, not model-quality or app-wide acceptance.
