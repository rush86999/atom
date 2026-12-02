# Self-Evolving Harness & Weakness Mining

This document details the architecture of Atom's Self-Evolving Agent Harness framework.

---

## Why This Exists

### ❌ The Problem
Modern agentic engineering suffers from diminishing returns when relying on manual prompt tweaking ("vibes-based prompt engineering") and raw model scaling. Additionally, different foundation models have different "blind spots" (e.g. repeating failed shell commands, format dropouts), and fine-tuning weights to address these edge cases is slow, expensive, and risks catastrophic forgetting.

### 🎯 The Impact
Live user sessions suffer from **"loopmaxxing"**—forcing an agent to re-try failed actions endlessly during an active session, which inflates token consumption and latency.

### 🛡️ Our Solution
`HarnessEvolutionService` supports mining execution traces and preparing targeted harness changes outside the active user session. The Chat API exposes tenant-scoped weakness mining. The diagram shows the service methods available to a caller that explicitly validates and deploys a patch. It is a call sequence, not an automatic improvement loop or evidence that a patch improves task performance.

---

## Technical Specifications

```mermaid
flowchart TD
    A[(agent_reasoning_steps)] --> B[mine_weaknesses]
    B --> C[Failure Pattern Clusters]
    C --> D[propose_mutation]
    D --> E[HarnessMutationPatch]
    E --> F[Sandbox validation: structural checks or caller test]
    F -->|Pass and caller requests deploy| G[deploy_harness_patch]
    F -->|Failed| H[Discard & Log]
```

### 1. Weakness Mining
The service queries `agent_reasoning_steps` for executions with negative feedback (`feedback_score < 0`) or failed verifications (`verified == 'failed_verification'`). These failures are clustered by step type and action tool to isolate repeating model blindspots.

### 2. Harness Mutation
Rather than global prompt changes, the engine proposes micro-patches targeted at specific failure categories:
- **AST Tripwire Rules**: Injecting blocked patterns (e.g., recursive deletes) into the sandbox pre-execution AST validator.
- **System Prompt Rules**: Injecting instructional boundaries dynamically.
- **Context Compaction Boundaries**: Tuning token bounds or compaction algorithms.

### 3. Sandbox Validation Gate
Validation runs inside a `SandboxTransaction`. By default it checks patch structure and scope. A caller can supply a behavioral test. A failed check rejects the patch and rolls back sandbox changes.

### 4. Configuration Deployment
When a caller invokes deployment, `deploy_harness_patch` attempts a rollback snapshot and saves the patch in `AgentRegistry.configuration["harness_patches"]`. Snapshot failure is caught and does not block the SQL commit, so a successful return is not proof that rollback material exists. The method does not call `validate_mutation_in_sandbox` itself: its caller must complete the separate validation gate shown above. Neither storing a patch nor passing a structural check proves a learned capability, behavioral improvement or graduation.

Implementation: [harness service](../../backend/core/harness_evolution_service.py). The current Chat integration exposes weakness mining; a source review found no production call site for `deploy_harness_patch`. That is a repository call-site observation, not permission to invoke it or a qualified live deployment path.

---

## The Four Evolution Mechanisms

Atom has four parallel self-evolution mechanisms. The `HarnessEvolutionService` above is one of them.

| Mechanism | What evolves | Mutation method |
|-----------|-------------|----------------|
| **Memento** (`auto_dev/memento_engine.py`) | Creates NEW skills from failure traces | LLM generates a new function from the failure observation |
| **AlphaEvolver** (`auto_dev/alpha_evolver_engine.py`) | Optimizes EXISTING skills | LLM rewrites the function; optionally wrapped in a HypothesisTree (Arbor HTR) |
| **HarnessEvolution** (above) | Patches agent config (tripwire, prompt, compaction) | Rule-based micro-patches |
| **GEA Loop** (`agent_evolution_loop.py`) | Population-based agent evolution | LLM generates directives; performance-novelty selection |

---

## Model Provenance & Scoped Patches (Round 82)

The problem statement above notes that *different foundation models have different blind spots*. Rounds up to R81 did not act on that: `mine_weaknesses` clustered failures by `(step_type, tool)` only (`AgentReasoningStep` had no model column), and every proposed patch shipped `"model_scope": "all"`. A prompt rule tuned on one checkpoint served every model routed to the agent.

### Two identities per LLM call

| Identity | When known | Source | Used for |
|---|---|---|---|
| **requested** | pre-flight | router-selected concrete model (BPC/tier/stage resolution; never a caller alias like `"auto"`) | patch applicability filtering at dispatch |
| **resolved** | post-flight | provider-echoed `model` field on the response body (`byok_handler._capture_echoed_model`, same `_raw_response` pattern as logprobs/usage) | drift detection, reasoning-step provenance, next mining cycle |

**Files**: `core/llm/model_provenance.py` (contextvar carrier + `ModelDriftDetector`), `core/llm/byok_handler.py` (`_capture_echoed_model` at all non-streaming create sites; `_record_outcome_feedback(resolved_model=...)` feeds the detector independently of `ATOM_LEARNING_ROUTER`).

### Silent-bump drift detection

CAIN-style vendor drift changes the resolved ID while the requested alias stays stable — invisible to requested-keyed consumers. `ModelDriftDetector` keeps a persisted baseline map `(provider_id, requested_model) → resolved` (`./data/model_resolution_state.json`) and fires a `DriftEvent` on divergence. Missing echoes are *unknown*, never *unchanged*. Healing is **debounced**: a drifted key stays drifted until the echo has matched the new baseline `ATOM_DRIFT_STABLE_ECHOES` consecutive times (default 3) or `mark_revalidated()` is called after explicit patch re-validation — a silent bump IS a steady state, so a single repeat echo proves consistency, not that the old scoped patches are still good. Flag: `ATOM_MODEL_DRIFT_DETECTION_ENABLED` (default ON, detection-only, never raises).

### Patch scoping policy

`propose_mutation` now tags by component class:

- `ast_tripwire`, `context_compaction` → `"model_scope": "all"` (deterministic blast-radius controls are portable). Compaction is secretly model-sensitive via context windows — schema permits scoping later.
- `system_prompt` → `"model_scope": "model_family"`. Mining clusters failures on `(model_family, step_type, tool)` via `AgentReasoningStep.requested_model` (echo `resolved_model` as fallback), so prompt patches are born with a concrete family — never `None`, never universal. Evidence basis is precautionary, not demonstrated: AHE's −2.3pp system-prompt result is a same-model ablation (its cross-model runs transfer the full harness), but prompt-level artifacts also fail across task surfaces (ACE playbook regressing below seed on SWE-bench) and across models (PromptBridge model-drifting measurements).

**Composite patch identity**: family-scoped `patch_id`s embed the family (`patch_thought_shell_gpt-5.4`), and `deploy_harness_patch` upserts on `(patch_id, model_family)` — two family variants of the same logical patch coexist instead of overwriting each other. The structural validator additionally REJECTS any `system_prompt` patch whose scope isn't `model_family` (gate-enforced policy, not proposer convention).

**Family granularity is policy**: `normalize_model_family()` collapses dates/snapshots (`gpt-5.4-2026-03` → `gpt-5.4`) and `free`/`preview` tags, but PRESERVES variant tiers (`deepseek-v4-flash` ≠ `-pro`). Drift detection stays keyed on the concrete ID for maximum sensitivity; families govern only patch breadth.

### Application-time constraint

The tag alone is inert. `core/harness_evolution_service.py::applicable_patches(patches, current_model_id, provider_id=None, drift_detector=None)` is the read-time filter the first runtime consumer of `harness_patches` must call inside its step loop (per-LLM-call — tier routing means one run spans several models):

1. scope match — `all` always; family-scoped only on normalized family equality;
2. fail-safe — unknown origin family ⇒ excluded, never silently universalized;
3. **drift expiry** — active drift on `(provider_id, current_model_id)` suppresses matching family-scoped patches IMMEDIATELY (serve-path action, not next-cycle correction). Restoration requires `ATOM_DRIFT_STABLE_ECHOES` consecutive stable echoes (debounced — one repeat echo does not restore) or explicit `mark_revalidated()` after re-validating the patches against the new checkpoint.

**Known gaps**: streaming create sites uninstrumented; `requested_model` not yet populated at the meta-agent persistence seam; no runtime consumer exists yet — the filter ships first so the invariant is inherited, not retrofitted.

---

## Safety Architecture (Phase 1-2 Gap Closure)

The SOTA gap analysis (2026) identified critical safety gaps in the evolution system. These were closed in two phases.

Evidence: [Survey of Self-Evolving Agents (arXiv 2507.21046)](https://arxiv.org/html/2507.21046v4), [Misevolution (ICLR 2026)](https://openreview.net/forum?id=Fd1jgQQW28), [Darwin Gödel Machine (Sakana)](https://sakana.ai/dgm/), [RepoFixer (arXiv 2411.10213)](https://arxiv.org/html/2411.10213v2).

### Governance Gate (the misevolution defense)
**File: `agent_governance_service.py → validate_evolution_directive`**

Every evolution directive passes through this gate. Checks:
1. **30+ danger patterns** (safety bypass, privilege escalation, self-referential mutation)
2. **Protected config keys** — blocks mutations targeting `ast_tripwire`, `sandbox_config`, `governance_config`, `guardrails`
3. **Privilege escalation** — `elevated_privileges=True` rejected (must go through maturity graduation)
4. **Directive injection** — danger patterns in `evolution_directives`

### Behavioral Regression Validator
**File: `auto_dev/regression_validator.py`**

Runs BOTH parent and child code on the same test inputs and compares outputs. Distinguishes regression (behavior worsened) from improvement (parent crashed, child succeeds).

### Mutation Rollback Registry
**File: `auto_dev/mutation_rollback.py`**

Snapshots config before each deployment. Reverts individual mutations or all unverified mutations for an agent. LRU-bounded (max 1000).

### Daily Limit (fail-closed)
**File: `auto_dev/capability_gate.py`**

10 mutations/day default. **Fails closed** on error (previously failed open, disabling the limit during outages).

### Maturity-Gated Capability Access
Tier ladder: Memento→INTERN, AlphaEvolver→SUPERVISED, background→AUTONOMOUS.

### Unified Evolution Pipeline
**File: `auto_dev/evolution_pipeline.py`**

Single entry point enforcing all safety gates: governance → daily limit → rollback snapshot → deploy. Existing engines work standalone (backward compat).

---

## SOTA Comparison

| Capability | Atom | Darwin Gödel Machine | AlphaEvolve |
|-----------|------|---------------------|-------------|
| Mutation method | LLM-driven | LLM-driven (self-referential) | LLM-driven (ensemble) |
| Regression validation | ✅ Parent vs. child | ✅ SWE-bench tests | ✅ Evaluation function |
| Rollback | ✅ Mutation rollback registry | ✅ Version archives | ❌ |
| Governance gate | ✅ 30+ patterns + protected keys | ❌ | ❌ |
| Maturity tiers | ✅ 4-tier (Student→Autonomous) | ❌ | ❌ |
| Sandbox isolation | ✅ Docker + AST tripwires | ✅ | ✅ |

Atom prioritizes **safety** (governance, rollback, maturity tiers) over raw optimization power. SOTA systems achieve higher benchmark scores but lack the safety infrastructure needed for production business automation.

---

## What was NOT done (evidence-based)

- **AST-level mutation operators** — dropped. [Wang et al. 2025](https://arxiv.org/html/2406.09843v5): LLM mutation outperforms AST operators (77.4% vs 41.6%). AlphaEvolve uses LLM-driven mutation, not AST operators.
- **Crossover operator** — deferred. Requires population genetics infrastructure.
- **Model-layer evolution** (fine-tuning) — out of scope for the harness layer.


### Durable completion-limit evidence (2026-11-15)

The canonical model-provenance recorder now retains positive integer
`requested_max_tokens` and `effective_max_tokens` when an accepted runtime
result actually reports them. The existing execution, episode and qualification
bundle paths preserve these optional fields. Missing values remain unknown;
requests, handler defaults and route attribution do not supply them. A partial
current result cannot inherit a stale nested limit or complete its serving
identity from another response. Nested-only canonical captures round-trip; a
wrapper may fill a missing limit only with a matching explicit generation ID
and complete serving identity. Failed results do not acquire accepted limits.

Root reproduced stale limits from both a different model and an older response
on the same model, preserved the negative evidence, and reran those exact cases
against source `33ad3702c`. Both pass. Independent related tests: **232 passed
in 96.34 seconds**, using an isolated scratch database with no live provider
requests. The initial root run failed because its scratch parent directory was
missing; that setup failure is retained separately.

This is a branch implementation pending merge. Recording these fields does
not make them part of the benchmark comparison or signed qualification
identity. It does not establish a minimum output allowance, prove capability
on unfamiliar tasks, or expose limits on structured paths that do not report
them. Existing provider/model, dataset, rubric and workload checks remain in
force. Broader capability comparison and structured-path telemetry remain
open. Evidence: `/private/tmp/atom-root-model-runtime-stale-nested-negative.json`,
`/private/tmp/atom-root-model-runtime-stale-nested-fixed.json` and
`/private/tmp/atom-root-runtime-qualification-tests-retry.log`.
