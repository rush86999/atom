# Routing Header Overrides

Atom supports **per-request routing overrides** via advisory HTTP headers. These let
callers request a specific cognitive tier, model, or intent for a single request without
changing environment flags or configuration.

This is inspired by [Manifest](https://github.com/mnfst/manifest)'s `x-manifest-*`
headers, which give callers fine programmatic control over routing.

## Headers

All three headers are **advisory**: invalid values are logged-and-ignored at parsing
(never cause a 400 error). Invalid tier/intent values being ignored at parsing does not
guarantee successful downstream execution or a particular HTTP status for an invalid
model. Budget enforcement, routing prerequisites, and capability filters still apply
downstream.

| Header | Values | Effect |
|--------|--------|--------|
| `x-atom-tier` | `micro` \| `standard` \| `versatile` \| `heavy` \| `complex` | Requests a cognitive tier (see the route-specific behavior below) |
| `x-atom-model` | `configured-model-id` | Requests a specific configured model id, subject to routing prerequisites and provider resolution |
| `x-atom-intent` | `coding` \| `data_analysis` \| `web_browsing` \| `creative_writing` \| `reasoning` \| `conversation` | Requests an intent label, skipping intent detection |

The allowed tier and intent values above are the sets enumerated in
`backend/core/llm/routing_overrides.py`.

Headers are case-insensitive (standard HTTP). Tier and intent values are trimmed and
lowercased; model ids are trimmed but preserve their case. `configured-model-id` is a
placeholder for a model id recognized by your deployment's model registry/provider
configuration. It is not a literal value or a fixed list of supported models.

## Usage

```bash
curl -X POST https://your-atom/api/chat/message \
  -H "Authorization: Bearer $TOKEN" \
  -H "x-atom-tier: heavy" \
  -H "x-atom-intent: reasoning" \
  -H "Content-Type: application/json" \
  -d '{"message": "Prove this theorem step by step"}'
```

Request a specific configured model:

```bash
curl -X POST https://your-atom/api/chat/message \
  -H "Authorization: Bearer $TOKEN" \
  -H "x-atom-model: configured-model-id" \
  -H "Content-Type: application/json" \
  -d '{"message": "Hello"}'
```

Combine all three (requests the configured model with tier and intent preferences):

```bash
curl -X POST https://your-atom/api/chat/message \
  -H "Authorization: Bearer $TOKEN" \
  -H "x-atom-model: configured-model-id" \
  -H "x-atom-tier: complex" \
  -H "x-atom-intent: coding" \
  -H "Content-Type: application/json" \
  -d '{"message": "Refactor this function"}'
```

## Threading path

```
POST /api/chat/message (chat_routes.py)
  └─ parse_routing_overrides(http_request.headers)  →  {tier?, model?, intent?}
  └─ ChatOrchestrator.process_chat_message(routing_overrides=...)
      └─ _get_qwen_response(routing_overrides=...)
          └─ LLMService.generate_completion(model=forced_model, **tier/intent kwargs)
              └─ BYOKHandler.generate_response(cognitive_tier=..., intent_override=...)
```

- **`x-atom-model`**: overrides the `"auto"` default with the configured model id; budget
  enforcement and routing prerequisites still apply.
- **`x-atom-tier`**: forwarded as `cognitive_tier` → on native Chat, skips
  `analyze_query_complexity` and drives `MIN_QUALITY_BY_TIER` selection directly.
- **`x-atom-intent`**: forwarded as `intent_override` → skips intent detection, feeds
  the learning-router predictor cache key.

## OpenAI-compatible route (`/v1/chat/completions`)

The OpenAI-compatible `POST /v1/chat/completions` route has a distinct resolution path:

- `x-atom-model` takes precedence over the request body's `model` field.
- `GatewayService` still computes query complexity and builds ranked provider candidates
  before provider resolution; a forced model does not skip these routing prerequisites.
- `x-atom-tier` feeds provider candidate ranking. `x-atom-intent` can re-rank the
  available options through the learning-router re-rank path.
- Budget enforcement, capability checks, and normal provider resolution still apply; no
  header bypasses them.

## Security

- The route is already authenticated (`get_current_user` dependency). No additional role
  check — any authenticated user can use these headers.
- Overrides are **advisory**: budget enforcement (`llm_usage_tracker.is_budget_exceeded`)
  still blocks overrides that exceed budget. Capability filters and routing
  prerequisites still apply.

## Validation behavior

| Input | Result |
|-------|--------|
| `x-atom-tier: heavy` | ✓ accepted |
| `x-atom-tier: bogus` | ✗ dropped (logged at debug), routing unchanged |
| `x-atom-intent: coding` | ✓ accepted |
| `x-atom-intent: bogus` | ✗ dropped |
| `x-atom-model: configured-model-id` | ✓ accepted when recognized by configured model validation; routing prerequisites still apply |
| `x-atom-model: <arbitrary value>` | ⚠ acceptance depends on model validation; may be dropped (logged at debug) or may pass through when validation fails open — do not rely on a specific error outcome |
| `x-atom-model: "  "` | ✗ dropped (empty after trim) |

Existing native Chat tests cover header parsing/validation and forwarding from the chat
route through the orchestrator into the LLM service; they do not execute live provider
requests or verify provider-side results.

## Related

- [Cognitive Tier System](../architecture/COGNITIVE_TIER_SYSTEM.md) — the tier classification being overridden
- [Learning LLM Router](../architecture/LEARNING_LLM_ROUTER.md) — the default ranking that tier and intent preferences can inform
- [Intent Detector](../architecture/COGNITIVE_TIER_SYSTEM.md#intent-detection-domain-classifier) — the intent detection being overridden
