# Architecture Diagrams - Citation & JIT Fact Provision Systems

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

**Version**: 1.0
**Last Updated**: February 6, 2026
**Status**: Historical design/reference; capabilities qualified separately

---

## Overview

This document provides visual architecture diagrams for Atom's **Citation System** and **Just-In-Time (JIT) Fact Provision System**, illustrating data flows, component interactions, storage architecture, and retrieval patterns.

## Unified Platform Mapping

This diagram provides the top-level architectural context for the entire ATOM Agent OS, grouping interface, intelligence and persistence components. The arrows are a historical design map, not proof of current end-to-end wiring.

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
            Conductor["Conductor Agent<br/>(5 Strategies + State Machine + EventBus)"]
            BackgroundRunner["Background Agent Runner<br/>(Autonomous Scheduled Jobs)"]
            BatchSync["Automated Data Sync<br/>(Deterministic Workers)"]
        end
    end

    subgraph LLM ["🧠 LLM & Intelligence Tier"]
        LLMService["LLMService<br/>(Cognitive Entry Point)"]
        BYOK["BYOKHandler<br/>(Scoped provider credentials)"]
        Tiering["Cognitive Tiering<br/>(5-Tier Logic)"]
        LearnRouter["Learning Router<br/>(Re-ranks BPC, flag-gated)"]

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

---

## Citation System Architecture

### Component Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          CITATION SYSTEM                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                        API Layer                                     │   │
│  │  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐  │   │
│  │  │ REST API         │  │  MCP Tools       │  │  Admin UI        │  │   │
│  │  │ /facts/*         │  │  save_fact       │  │  /admin/facts    │  │   │
│  │  │ /upload          │  │  verify_citation │  │                  │  │   │
│  │  └──────────────────┘  └──────────────────┘  └──────────────────┘  │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                     WorldModelService                                │   │
│  │  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐  │   │
│  │  │  Fact Recording  │  │  Fact Retrieval  │  │  Verification    │  │   │
│  │  │  record_fact()   │  │  get_facts()     │  │  verify_citation()│  │   │
│  │  └──────────────────┘  └──────────────────┘  └──────────────────┘  │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│        ┌───────────────────────────┼───────────────────────────┐          │
│        ▼                           ▼                           ▼          │
│  ┌──────────────┐          ┌──────────────┐          ┌──────────────┐    │
│  │  LanceDB     │          │  Docling     │          │   R2/S3      │    │
│  │  Vector      │          │  Processor   │          │   Storage    │    │
│  │  Store       │          │              │          │              │    │
│  │              │          │              │          │              │    │
│  │ • Facts      │          │ • PDF/DOCX   │          │ • Documents  │    │
│  │ • Embeddings │          │ • OCR        │          │ • Archives   │    │
│  │ • Metadata   │          │ • Tables     │          │ • Citations  │    │
│  └──────────────┘          └──────────────┘          └──────────────┘    │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Data Flow: Fact Upload & Extraction

```
┌─────────────┐
│   User      │
│  Uploads    │
│  Document   │
└──────┬──────┘
       │
       ▼
┌─────────────────────────────────────────────────────────────┐
│  POST /api/admin/governance/facts/upload                    │
│  Parameters: file, domain                                   │
└──────┬──────────────────────────────────────────────────────┘
       │
       ├──────────────────────────────────────────────────────┐
       │                                                      │
       ▼                                                      ▼
┌──────────────────┐                              ┌──────────────────┐
│  Storage Service │                              │  Temp File       │
│  Upload to R2/S3 │                              │  Save locally    │
└────────┬─────────┘                              └────────┬─────────┘
         │                                                 │
         │ s3://bucket/key                                 │
         │                                                 │
         └──────────────────────┬─────────────────────────┘
                                ▼
                 ┌──────────────────────────┐
                 │  DoclingDocumentProcessor │
                 │  process_document()       │
                 └────────┬───────────────────┘
                          │
                          ▼
                 ┌──────────────────────────┐
                 │  KnowledgeExtractor       │
                 │  extract_knowledge()     │
                 │  (LLM-based)             │
                 └────────┬───────────────────┘
                          │
                          │ entities + relationships
                          │
                          ▼
                 ┌──────────────────────────┐
                 │  BusinessFact Creation   │
                 │  • fact                  │
                 │  • citations (s3://...)  │
                 │  • reason                │
                 │  • metadata              │
                 └────────┬───────────────────┘
                          │
                          ▼
                 ┌──────────────────────────┐
                 │  WorldModelService       │
                 │  record_business_fact()  │
                 └────────┬───────────────────┘
                          │
                          ▼
                 ┌──────────────────────────┐
                 │  LanceDB                 │
                 │  business_facts table    │
                 │  • Vector index          │
                 │  • Metadata storage      │
                 └────────┬───────────────────┘
                          │
                          ▼
                 ┌──────────────────────────┐
                 │  Response                │
                 │  {                       │
                 │    success: true,        │
                 │    facts_extracted: N,   │
                 │    facts: [...]          │
                 │  }                       │
                 └──────────────────────────┘
```

### Citation Verification Flow

```
┌─────────────┐
│   Admin     │
│  Requests   │
│ Verification│
└──────┬──────┘
       │
       ▼
┌─────────────────────────────────────────────────────────────┐
│  POST /api/admin/governance/facts/{fact_id}/verify-citation│
└──────┬──────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────┐
│  WorldModelService       │
│  get_fact_by_id()        │
└────────┬─────────────────┘
         │
         ▼
┌──────────────────────────┐
│  Parse Citations         │
│  fact.citations = [      │
│    "s3://bucket/key",    │
│    "local/file.pdf"      │
│  ]                       │
└────────┬─────────────────┘
         │
         ├─────────────────┐
         │                 │
         ▼                 ▼
┌──────────────┐   ┌──────────────┐
│  S3/R2 Check │   │ Local Check  │
│              │   │              │
│ storage.     │   │ os.path.     │
│ check_exists()│  │ exists()     │
└──────┬───────┘   └──────┬───────┘
       │                   │
       │ exists?           │ exists?
       ├─────┬─────┐       ├─────┬─────┐
       │     │     │       │     │     │
       ▼     ▼     ▼       ▼     ▼     ▼
      True  False ...     True  False ...

       │                   │
       └─────────┬─────────┘
                 │
                 ▼
    ┌────────────────────────┐
    │  Aggregate Results     │
    │  [                    │
    │    {citation, exists}, │
    │    {citation, exists}, │
    │    ...                 │
    │  ]                    │
    └────────┬───────────────┘
             │
             ▼
    ┌────────────────────────┐
    │  Determine Status      │
    │  all_valid → verified  │
    │  any_missing → outdated│
    └────────┬───────────────┘
             │
             ▼
    ┌────────────────────────┐
    │  Update Fact           │
    │  update_fact_          │
    │  verification()        │
    └────────┬───────────────┘
             │
             ▼
    ┌────────────────────────┐
    │  Response              │
    │  {                     │
    │    fact_id,            │
    │    new_status,         │
    │    citations           │
    │  }                     │
    └────────────────────────┘
```

---

## JIT Fact Provision Architecture

### Component Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           JIT FACT PROVISION SYSTEM                          │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                      Agent Request Layer                             │   │
│  │  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐  │   │
│  │  │  Agent Task      │  │  Query Input     │  │  Decision Point  │  │   │
│  │  │  Description     │  │  Natural Lang    │  │  Context Need    │  │   │
│  │  └──────────────────┘  └──────────────────┘  └──────────────────┘  │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                     WorldModelService                                │   │
│  │  ┌──────────────────────────────────────────────────────────────┐  │   │
│  │  │           recall_experiences(agent, query, limit)            │  │   │
│  │  └──────────────────────────────────────────────────────────────┘  │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│        ┌───────────────────────────┼───────────────────────────┐          │
│        │                           │                           │          │
│        ▼                           ▼                           ▼          │
│  ┌──────────────┐          ┌──────────────┐          ┌──────────────┐    │
│  │  Business    │          │  Knowledge   │          │  Experience  │    │
│  │  Facts       │          │  Graph       │          │  Memory      │    │
│  │              │          │              │          │              │    │
│  │ LanceDB      │          │ GraphRAG     │          │ LanceDB      │    │
│  │ Vector Search│          │ Communities  │          │ Semantic     │    │
│  └──────────────┘          └──────────────┘          └──────────────┘    │
│        │                           │                           │          │
│        ▼                           ▼                           ▼          │
│  ┌──────────────┐          ┌──────────────┐          ┌──────────────┐    │
│  │  Formulas    │          │  Episodes    │          │ Conversations│    │
│  │              │          │              │          │              │    │
│  │ Formula      │          │ PostgreSQL   │          │ PostgreSQL   │    │
│  │ Memory       │          │ Segmented    │          │ Recent       │    │
│  └──────────────┘          └──────────────┘          └──────────────┘    │
│                                                                              │
│                                    │                                        │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    Context Aggregation                               │   │
│  │  {                                                                   │   │
│  │    business_facts: [...],                                           │   │
│  │    knowledge_graph: "...",                                          │   │
│  │    experiences: [...],                                              │   │
│  │    formulas: [...],                                                 │   │
│  │    episodes: [...],                                                 │   │
│  │    conversations: [...]                                             │   │
│  │  }                                                                   │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    LLM Synthesis                                     │   │
│  │  KnowledgeQueryManager.answer_query()                               │   │
│  │  • Synthesize answer from context                                   │   │
│  │  • Include citations                                                 │   │
│  │  • Rank by relevance                                                 │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    Agent Decision                                    │   │
│  │  • Apply business rules                                             │   │
│  │  • Use verified facts                                               │   │
│  │  • Execute action                                                   │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### JIT Retrieval Sequence Diagram

```
┌─────────┐     ┌──────────────┐     ┌─────────────────┐     ┌──────────────┐
│  Agent  │────▶│  WorldModel  │────▶│  LanceDB        │────▶│  Business    │
│         │     │   Service    │     │                 │     │  Facts       │
└─────────┘     └──────┬───────┘     └─────────────────┘     └──────────────┘
                      │
                      │ 1. get_relevant_business_facts()
                      │
                      ▼
             ┌─────────────────┐
             │  Vector Search  │
             │  Query Embedding│
             └────────┬────────┘
                      │
                      ├──────────────────────────────────────────┐
                      │                                          │
                      ▼                                          ▼
             ┌──────────────┐                          ┌──────────────┐
             │  Ranked      │                          │  Business    │
             │  Results     │                          │  Facts       │
             │  by Score    │                          │  w/Citations │
             └──────┬───────┘                          └──────┬───────┘
                    │                                        │
                    │ 2. recall_experiences()                 │
                    │                                        │
                    ▼                                        │
             ┌─────────────────┐                             │
             │  Parallel Query │                             │
             │  ┌───────────┐  │                             │
             │  │Experience │  │                             │
             │  │Knowledge  │  │                             │
             │  │Graph      │  │                             │
             │  │Formulas   │  │                             │
             │  │Episodes   │  │                             │
             │  │Convos     │  │                             │
             │  └───────────┘  │                             │
             └────────┬────────┘                             │
                      │                                       │
                      ├─────────────────────────────────────────┤
                      │                                         │
                      ▼                                         ▼
             ┌─────────────────┐                    ┌──────────────┐
             │  Context        │                    │  Aggregated  │
             │  Aggregation    │────────────────────▶│  Context     │
             │                 │                    │  Dictionary  │
             └─────────────────┘                    └──────┬───────┘
                                                          │
                                                          │ 3. Synthesis
                                                          │
                                                          ▼
                                                 ┌─────────────────┐
                                                 │  LLM            │
                                                 │  Answer Gen     │
                                                 └────────┬────────┘
                                                          │
                                                          ▼
                                                 ┌─────────────────┐
                                                 │  Agent Response │
                                                 │  with Citations │
                                                 └─────────────────┘
```

---

## Storage Architecture

### Hybrid Storage Model

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          STORAGE ARCHITECTURE                                │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                         HOT STORE (PostgreSQL)                        │   │
│  │  • Active agent executions                                           │   │
│  │  • Recent chat messages                                              │   │
│  │  • User sessions                                                      │   │
│  │  • Sub-ms lookup performance                                         │   │
│  │  • High write throughput                                              │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    │ Age-out policy                         │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                       WARM STORE (LanceDB)                            │   │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐              │   │
│  │  │ business_    │  │ agent_       │  │ knowledge_   │              │   │
│  │  │ facts        │  │ experience   │  │ graph        │              │   │
│  │  │              │  │              │  │              │              │   │
│  │  │ • Vector idx │  │ • Vector idx │  │ • Vector idx │              │   │
│  │  │ • Citations  │  │ • Learnings  │  │ • Entities    │              │   │
│  │  │ • Metadata   │  │ • Feedback   │  │ • Relations   │              │   │
│  │  │ • 100K facts │  │ • Episodes   │  │ • GraphRAG   │              │   │
│  │  └──────────────┘  └──────────────┘  └──────────────┘              │   │
│  │                                                                      │   │
│  │  • Semantic search (~50ms)                                          │   │
│  │  • S3-backed persistence                                             │   │
│  │  • Workspace isolation                                               │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                    │                                        │
│                                    │ Citation links                         │
│                                    ▼                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                       COLD STORE (R2/S3)                             │   │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐              │   │
│  │  │ Documents    │  │ Archives     │  │ Backups      │              │   │
│  │  │              │  │              │  │              │              │   │
│  │  │ • PDFs       │  │ • Old        │  │ • Snapshots  │              │   │
│  │  │ • DOCX       │  │   episodes   │  │ • Version    │              │   │
│  │  │ • Images     │  │ • Historic   │  │   history    │              │   │
│  │  │ • OCR        │  │   data       │  │              │              │   │
│  │  └──────────────┘  └──────────────┘  └──────────────┘              │   │
│  │                                                                      │   │
│  │  • Persistent storage                                                │   │
│  │  • CDN-eligible                                                      │   │
│  │  • Global distribution                                               │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Data Flow: Document to Storage

```
┌─────────────┐
│  Document   │
│  Upload     │
└──────┬──────┘
       │
       ├──────────────────────────────────────┐
       │                                      │
       ▼                                      ▼
┌──────────────────┐              ┌──────────────────┐
│  Docling Parse   │              │  R2/S3 Upload    │
│  Text Extraction │              │  Original File   │
└────────┬─────────┘              └────────┬─────────┘
         │                                 │ s3://bucket/key
         │ text                            │ citation
         ▼                                 │
┌──────────────────┐                        │
│  Secrets         │                        │
│  Redaction       │                        │
└────────┬─────────┘                        │
         │ safe_text                       │
         ▼                                 │
┌──────────────────┐                        │
│  Knowledge       │                        │
│  Extraction      │                        │
│  (LLM)           │                        │
└────────┬─────────┘                        │
         │                                 │
         │ entities + relationships        │
         ├─────────────────────────────────┤
         │                                 │
         ▼                                 ▼
┌──────────────────┐              ┌──────────────────┐
│  BusinessFact    │              │  Citation        │
│  Creation        │              │  Verification   │
│  • fact          │              │                  │
│  • citations     │──────────────▶│  Check S3 exists │
│  • metadata      │              └──────────────────┘
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│  Embedding       │
│  Generation      │
│  (FastEmbed)     │
└────────┬─────────┘
         │ vector
         ▼
┌──────────────────┐
│  LanceDB         │
│  Storage         │
│  • Vector index  │
│  • Metadata      │
└──────────────────┘
```

---

## Integration Patterns

### Agent Decision-Making Flow

```
┌─────────────┐
│   Agent     │
│  Receives   │
│    Task     │
└──────┬──────┘
       │
       │ "Process invoice $750 from Acme Corp"
       │
       ▼
┌─────────────────────────────────────────────────────────────────┐
│                    JIT Context Retrieval                        │
│  ┌───────────────────────────────────────────────────────────┐ │
│  │  recall_experiences(agent, task_description, limit=5)     │ │
│  └───────────────────────────────────────────────────────────┘ │
└────────┬──────────────────────────────────────────────────────┘
         │
         ├────────────────────────────────────────────────┐
         │                                                │
         ▼                                                ▼
┌─────────────────┐                            ┌─────────────────┐
│  Business Facts │                            │  Experiences    │
│  • Rules        │                            │  • Past         │
│  • Policies     │                            │    executions   │
│  • Citations    │                            │  • Outcomes     │
└────────┬────────┘                            └────────┬────────┘
         │                                                │
         │ "Invoices > $500 need VP approval"             │
         │                                                │
         └──────────────────────┬─────────────────────────┘
                                ▼
                 ┌───────────────────────────┐
                 │  Context Aggregation       │
                 │  {                         │
                 │    business_facts: [...],  │
                 │    experiences: [...],     │
                 │    rules: [...]            │
                 │  }                         │
                 └────────┬──────────────────┘
                          │
                          ▼
                 ┌───────────────────────────┐
                 │  Decision Engine          │
                 │  if invoice.amount > 500: │
                 │    action = "approve_vp"  │
                 │  else:                    │
                 │    action = "auto_approve" │
                 └────────┬──────────────────┘
                          │
                          ▼
                 ┌───────────────────────────┐
                 │  Action Execution         │
                 │  • Apply rule             │
                 │  • Cite source            │
                 │  • Log decision           │
                 └────────┬──────────────────┘
                          │
                          ▼
                 ┌───────────────────────────┐
                 │  Response                 │
                 │  {                        │
                 │    action: "approve_vp",  │
                 │    reason: "Invoice $750  │
                 │      exceeds $500 limit", │
                 │    citation: "s3://..."   │
                 │  }                        │
                 └───────────────────────────┘
```

### Knowledge Graph Query Flow

```
┌─────────────┐
│   Query     │
│  "What      │
│  projects   │
│  is John    │
│  working    │
│  on?"       │
└──────┬──────┘
       │
       ▼
┌─────────────────────────────────────────────────────────────────┐
│                    GraphRAG Query                               │
│  query_graphrag(user_id, query, mode="global")                 │
└────────┬──────────────────────────────────────────────────────┘
         │
         ├──────────────────────────────────────┐
         │                                      │
         ▼                                      ▼
┌─────────────────┐                    ┌─────────────────┐
│  Local Search   │                    │  Global Search  │
│  • Entity-level │                    │  • Community    │
│  • Direct       │                    │    detection    │
│    connections  │                    │  • Hierarchical │
└────────┬────────┘                    │    summaries    │
         │                              └────────┬────────┘
         │                                      │
         │ entities + local_context             │ communities + summaries
         │                                      │
         └──────────────────┬───────────────────┘
                            ▼
                 ┌───────────────────────────┐
                 │  Result Synthesis         │
                 │  • Local entities         │
                 │  • Community context      │
                 │  • Relationship paths     │
                 └────────┬──────────────────┘
                          │
                          ▼
                 ┌───────────────────────────┐
                 │  Hierarchical Answer      │
                 │  "John is working on:     │
                 │   • Website Redesign      │
                 │     (lead developer)      │
                 │   • Mobile App            │
                 │     (project stakeholder) │
                 │   Both in Q4 roadmap"     │
                 └───────────────────────────┘
```

---

### Stock Invoice Follow-up

The workflow editor reserves one execution per original request key. The
assignment is attached only after task review allows it. It keeps the exact
ledger invoice, the reviewed draft, the provider message, and the verified
reply bound to the original run.

```mermaid
flowchart TD
    A["Reserve original invoice request"] --> B{"Task review permits attachment?"}
    B -- "Review needed" --> C["Wait for authorized task review"]
    C -- "Approved" --> D["Attach assignment and retain admission receipt"]
    B -- "Yes" --> D
    D --> E["Read exact invoice and save reminder draft"]
    E --> F["Wait for approval of this draft"]
    F -- "Approved, material unchanged" --> G{"Delivery verified?"}
    G -- "Acceptance only" --> H["Hold for delivery readback"]
    G -- "Yes" --> I["Wait for exact reply"]
    I -- "Verified reply" --> J["Wait for commitment review"]
    I -- "Reply expired" --> K["Notify scoped owner in app"]
    J -- "Review expired" --> K
    J -. "Notify if no commitment" .-> K
    J -- "Review recorded" --> L{"Original invoice recorded paid?"}
    L -- "Open" --> M["Wait for accounting recheck"]
    M --> L
    L -- "Paid" --> N["Complete with ledger evidence"]
```

Retrying an unconfirmed launch retains the original execution and assignment.
A provider acceptance alone leaves delivery unresolved. Owner notifications are
in-app and deduplicated per assignment. A reviewed commitment records what the
customer promised. Completion records what accounting shows for the original
invoice. The settlement step reads the ledger without initiating a payment.

The admission path has served Chrome evidence and separate-process recovery
tests. The downstream path has controlled tests against a real local ledger
with simulated mailbox results and clock advances. Live delivery, payment
processor settlement, and elapsed-day timing for this invoice workflow remain
unverified.

## Self-hosted Single-Tenant Deployment

The [personal Compose profile](../../docker-compose-personal.yml) starts the
web frontend and one backend service. The frontend waits for backend health
before startup. Its browser API URL points to the backend's published port.

```mermaid
flowchart LR
    Browser["Browser"]
    Frontend["Web frontend, host 3001 to container 3000"]
    Backend["Backend API, host 8001 to container 8000"]
    AppData[("atom-personal-data: SQLite and LanceDB")]
    ScheduleData[("scheduler_data: scheduler SQLite job store")]
    Browser --> Frontend
    Browser --> Backend
    Frontend -->|API proxy, waits for backend health| Backend
    Backend --> AppData
    Backend --> ScheduleData
```

The [standard Compose configuration](../../docker-compose.yml) also declares
the piece engine and browser service. Their published interfaces appear in
the diagram. Configured services and open ports alone do not establish
permission or successful integration use.

```mermaid
flowchart LR
    Browser["Browser"]
    Frontend["Web frontend, host 3000 to container 3000"]
    Backend["Backend API, host 8001 to container 8000"]
    Postgres["PostgreSQL, internal port 5432"]
    PostgresData[("postgres_data: application SQL state")]
    AppData[("app_data: local files and retrieval data")]
    ScheduleData[("scheduler_data: scheduler SQLite job store")]
    Pieces["Piece engine, host 3003 to container 3003"]
    BrowserNode["Browser service, host 3001 to container 3000"]
    Browser --> Frontend
    Browser --> Backend
    Frontend -->|API proxy, waits for backend health| Backend
    Backend -->|SQL, waits for health| Postgres
    Postgres --> PostgresData
    Backend --> AppData
    Backend --> ScheduleData
```

Both profiles use the Compose service address `http://atom-backend:8000`
for server-side sign-in validation. The frontend calls `/api/auth/me` with
the bearer token. The backend recognizes the configured
`ATOM_INTERNAL_BACKEND_AUTHORITY=atom-backend:8000` as its internal address,
so it can route the request without a custom-domain lookup. Trusted-host
and bearer-token validation still apply. Both hosted profiles signed back
into the same account after container recreation and retained application
data. [Compose browser persistence verification](https://github.com/rush86999/atom/pull/1230).

Both stacks default to the scheduler volume when
`SCHEDULER_JOB_STORE_URL` is unset. Back up the scheduler store, the application database,
and the local application data. Personal keeps SQLite and local application
data in one volume. Standard uses separate PostgreSQL and application-data
volumes. See the
[deployment guide](../deployment/DOCKER_DEPLOYMENT.md) and
[Personal Edition operator guide](../operations/personal-edition.md).

## Database Recovery Evidence

The controlled PostgreSQL restore exercises use separate restored databases
and ordinary authenticated API readback.

```mermaid
flowchart TD
    Source["Original PostgreSQL database"]
    Source --> Logical["Logical archive"]
    Logical --> Restored["Separate restored database"]
    Restored --> Compare["Compare schema, rows, sequences and migration heads"]
    Compare --> API["Fresh API processes verify login and scoped reads"]
    Source --> WAL["Base backup and WAL"]
    WAL --> Named["Separate database restored to the named point"]
    Named --> Boundary["Fresh API verifies records before and after the boundary"]
```

The [logical restore](../engineering/POSTGRES_CURRENT_SCHEMA_RESTORE_2026_12_02.md)
and [named-point restore](../acceptance/evidence/postgres_named_point_restore_df762f125/README.md)
cover the measured database boundaries. The
[vector restore](../acceptance/evidence/postgres_vector_restore_db3d73f81/README.md)
has its own controlled evidence. Production persistent-volume restart,
multi-worker failover and soak testing remain open.

## Performance & Scalability

### Query Latency Breakdown

```
┌─────────────────────────────────────────────────────────────────┐
│                    JIT Query Latency                            │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Total: ~650ms (P50)                                            │
│                                                                 │
│  ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌──────────┐ │
│  │  Vector    │  │ Knowledge  │  │ GraphRAG   │  │  LLM     │ │
│  │  Search    │  │  Graph     │  │  Query     │  │  Synth   │ │
│  │            │  │            │  │            │  │          │ │
│  │  ~50ms     │  │ ~110ms     │  │ ~180ms     │  │ ~310ms   │ │
│  │  (8%)      │  │ (17%)      │  │ (28%)      │  │ (47%)    │ │
│  └────────────┘  └────────────┘  └────────────┘  └──────────┘ │
│       │                │                │             │         │
│       ▼                ▼                ▼             ▼         │
│  ┌────────┐      ┌────────┐      ┌────────┐    ┌────────┐    │
│  │LanceDB │      │LanceDB │      │GraphRAG│    │OpenAI  │    │
│  │ANN    │      │Traverse│      │Hierarchy│   │GPT-4   │    │
│  └────────┘      └────────┘      └────────┘    └────────┘    │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### Storage Capacity Planning

```
┌─────────────────────────────────────────────────────────────────┐
│               Storage Capacity per Workspace                    │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  LanceDB (Warm Store)                                          │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Business Facts:     100,000 facts × 1KB   = 100 MB     │   │
│  │  Experiences:        50,000 episodes × 2KB = 100 MB     │   │
│  │  Knowledge Graph:    200,000 edges × 500B  = 100 MB     │   │
│  │  Vectors:            350,000 × 384 × 4B    = 538 MB     │   │
│  │  ─────────────────────────────────────────            │   │
│  │  Subtotal: ~838 MB                                        │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  PostgreSQL (Hot Store)                                        │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Chat Messages:      1M × 1KB           = 1 GB          │   │
│  │  Agent Executions:   100K × 5KB         = 500 MB        │   │
│  │  Episodes:           50K × 10KB         = 500 MB        │   │
│  │  ─────────────────────────────────────────            │   │
│  │  Subtotal: ~2 GB                                          │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  R2/S3 (Cold Store)                                            │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Documents:          10K files × 5MB    = 50 GB         │   │
│  │  Archives:           5TB old data                        │   │
│  │  ─────────────────────────────────────────            │   │
│  │  Subtotal: ~5.05 TB                                       │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  Total per Workspace: ~5 TB (99% cold storage)                  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## Security Architecture

### Secrets Redaction Flow

```
┌─────────────┐
│  Document   │
│  Text       │
│  with       │
│  Secrets    │
└──────┬──────┘
       │
       │ "API key: sk-1234567890abcdef"
       │ "Email: user@example.com"
       │
       ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Secrets Redactor                             │
│  ┌───────────────────────────────────────────────────────────┐ │
│  │  redact(text)                                              │ │
│  │  • Detect API keys, passwords, emails, PII                 │ │
│  │  • Replace with placeholders                               │ │
│  │  • Track redaction metadata                                │ │
│  └───────────────────────────────────────────────────────────┘ │
└────────┬──────────────────────────────────────────────────────┘
         │
         │ "API key: [REDACTED_API_KEY]"
         │ "Email: [REDACTED_EMAIL]"
         │ metadata: {
         │   "_redacted_types": ["api_key", "email"],
         │   "_redaction_count": 2
         │ }
         │
         ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Safe for LLM Processing                     │
│  ┌───────────────────────────────────────────────────────────┐ │
│  │  KnowledgeExtractor.extract_knowledge(safe_text)          │ │
│  │  • No secrets leaked to external AI services              │ │
│  │  • Audit trail preserved in metadata                      │ │
│  └───────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
```

### Access Control Layers

```
┌─────────────────────────────────────────────────────────────────┐
│                    RBAC Enforcement                             │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  API Layer                                               │   │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  │   │
│  │  │ ADMIN        │  │ USER         │  │ AGENT        │  │   │
│  │  │ Full CRUD    │  │ Read Only    │  │ Read Only    │  │   │
│  │  │ Verify       │  │ Query        │  │ JIT Retrieve │  │   │
│  │  │ Upload       │  │              │  │              │  │   │
│  │  └──────────────┘  └──────────────┘  └──────────────┘  │   │
│  └─────────────────────────────────────────────────────────┘   │
│                          │                                       │
│                          ▼                                       │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Service Layer                                           │   │
│  │  require_role(UserRole.ADMIN)                           │   │
│  │  • Block unauthorized requests                           │   │
│  │  • Enforce workspace isolation                           │   │
│  └─────────────────────────────────────────────────────────┘   │
│                          │                                       │
│                          ▼                                       │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Data Layer                                              │   │
│  │  • Workspace isolation (physical separation)             │   │
│  │  • User-scoped queries                                   │   │
│  │  • Secrets redaction (before storage)                    │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## Related Documentation

- [Citation System Guide](../intelligence/jit-facts.md) - Business fact management
- [JIT Fact Provision System](../intelligence/jit-facts.md) - Real-time retrieval
- [Agent World Model](../../backend/core/agent_world_model.py) - Core implementation
- [LanceDB Handler](../../backend/core/lancedb_handler.py) - Vector database
- [Docling Processor](../../backend/core/docling_processor.py) - Document parsing

---

## Diagram Legend

| Symbol | Meaning |
|--------|---------|
| `────▶` | Data flow / call |
| `┌─────┐` | Component / system |
| `│` | Internal process |
| `┼` | Parallel execution |
| `┌─────────┐` | Database / storage |
| `┌─────────┐` | External service |

---

## Changelog

### February 2026
- Initial architecture diagrams
- System context and component overviews
- Data flow and sequence diagrams
- Storage architecture documentation
- Security and access control patterns

### Future Updates
- [ ] Performance monitoring dashboards
- [ ] Production failover and disaster recovery flows
- [ ] Multi-region replication patterns
