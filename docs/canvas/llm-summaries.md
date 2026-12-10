# Canvas presentation summaries

Canvas summaries add context to episode recall. The Canvas audit record is
the reference for what was presented and what action was recorded. Summary
quality depends on the source data and the configured model.

## Chat episode behavior

[Episode segmentation](../../backend/core/episode_segmentation_service.py)
can pass an audit's Canvas type, saved presentation data, task, and interaction
to the [summary service](../../backend/core/llm/canvas_summary_service.py).
The caller uses a two-second timeout. If generation fails, the caller retains
metadata and marks the summary unverified.

Check these fields in the episode's Canvas context:

| Field | Meaning |
| --- | --- |
| `summary_source` | `llm` for generated text or `metadata` for the fallback |
| `summary_verification` | `verified`, `flagged`, `low_quality`, or `unverified` |
| `summary_richness` | Heuristic score for generated text |
| `critical_data_points` | Selected fields copied from the Canvas state |
| `outcome` | Episode outcome when the caller provides one |

The `verified` label means the summary passed the local heuristics. Inspect
the presentation record and its action receipt when the exact facts matter.
See the [current goal map](../engineering/CURRENT_GOAL_MAP_2026_11_17.md)
for release evidence and open verification work.

## Summary service

Pass the application's scoped LLM service to `CanvasSummaryService`. The
dependency must provide an asynchronous `generate` method.

```python
from core.llm.canvas_summary_service import CanvasSummaryService

async def summarize_example(llm_service):
    service = CanvasSummaryService(llm_service=llm_service)
    return await service.generate_summary(
        canvas_type="sheets",
        canvas_state={"revenue": 1200000, "growth_percent": 15},
        agent_task="Review quarterly revenue",
        timeout_seconds=2,
    )
```

The supported types are `generic`, `orchestration`, `sheets`, `terminal`,
`docs`, `email`, and `coding`. Generation requests 50–100 words and caches
successful results on the service instance by type, state, task, and
interaction. Unsupported types raise `ValueError`. Generation errors and
timeouts reach the caller, which decides how to fall back.

The [historical Phase 21 reference](https://github.com/rush86999/atom/blob/73a488c16afb30a7380c4df9ee986b85860aecd3/docs/canvas/llm-summaries.md)
preserves the earlier examples, estimates, and quality targets.
