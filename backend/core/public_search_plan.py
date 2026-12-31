import core.assignment_plan
import core.public_research


def build_public_search_step(step_id, arguments, *, authorized_actions):
    if authorized_actions is None or "retrieve" not in authorized_actions:
        raise PermissionError("public search requires retrieve authorization")
    validated = core.public_research.validate_literal_public_search_arguments(arguments)
    if isinstance(validated, (tuple, list)):
        normalized_query, domain = validated
    elif isinstance(validated, dict):
        normalized_query = validated.get("query", validated.get("normalized_query"))
        domain = validated.get("publisher_domain", validated.get("domain"))
    else:
        normalized_query = getattr(validated, "query", getattr(validated, "normalized_query", None))
        domain = getattr(validated, "publisher_domain", getattr(validated, "domain", None))
    return core.assignment_plan.new_step(
        step_id=step_id,
        title="Public search for citations",
        operation_type="retrieve",
        adapter="external.research",
        inputs={
            "mode": "public_citations",
            "arguments": {
                "query": normalized_query,
                "publisher_domain": domain,
            },
        },
        effect="read_only",
        approval_required=True,
        approval_purpose="Run a public search for public citation candidates.",
        max_attempts=1,
    )
