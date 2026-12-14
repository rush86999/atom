"""Eligibility for employee reads shared by the catalog and the plan validator."""
from typing import Any, Dict, Optional


def connected_read_view(action: Any) -> Optional[Dict[str, Any]]:
    if isinstance(action, dict):
        name = action.get("name")
        effects = action.get("effects")
        preconditions = action.get("preconditions")
        schema = action.get("parameters_schema")
        description = action.get("description")
    else:
        name = getattr(action, "name", None)
        effects = getattr(action, "effects", None)
        preconditions = getattr(action, "preconditions", None)
        schema = getattr(action, "parameters_schema", None)
        description = getattr(action, "description", None)

    if not isinstance(name, str) or not name.startswith("connected."):
        return None
    if effects != [{"effect": "read"}]:
        return None
    if preconditions:
        return None
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return None

    properties = schema.get("properties")
    required = schema.get("required")
    if (not isinstance(properties, dict)
            or not isinstance(required, list)
            or not required
            or set(properties) != set(required)):
        return None

    for property_name in required:
        if not isinstance(property_name, str):
            return None
        property_schema = properties.get(property_name)
        if not isinstance(property_schema, dict):
            return None
        property_type = property_schema.get("type")
        if property_type == "string":
            continue
        if property_type == "array":
            items = property_schema.get("items")
            if isinstance(items, dict) and items.get("type") == "string":
                continue
        return None

    return {
        "action": name,
        "description": description or "",
        "parameters_schema": schema,
    }
