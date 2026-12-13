"""Typed planner input for the reviewed-quantity calculation path."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.formula_output_contract import ROLE_REPLENISHMENT_QUANTITY

REQUEST_KEY = "reviewed_quantity"
_MAX_SOURCE_STEP_ID = 255
_MAX_OUTPUT_UNIT = 64


class ReviewedQuantityRequestError(ValueError):
    """The planner supplied an invalid reviewed-quantity request."""


@dataclass(frozen=True)
class ReviewedQuantityRequest:
    source_step_id: str
    output_role: str
    output_unit: str

    @classmethod
    def from_calculation(
        cls, calculation: Any,
    ) -> "ReviewedQuantityRequest | None":
        if not isinstance(calculation, Mapping) or REQUEST_KEY not in calculation:
            return None
        if calculation.get("expression"):
            raise ReviewedQuantityRequestError(
                "reviewed quantity cannot be combined with a raw expression")
        raw = calculation.get(REQUEST_KEY)
        if not isinstance(raw, Mapping):
            raise ReviewedQuantityRequestError(
                "reviewed_quantity must be a mapping")
        if set(raw) - {"source_step_id", "output_role", "output_unit"}:
            raise ReviewedQuantityRequestError(
                "reviewed_quantity has unknown fields")
        source_step_id = raw.get("source_step_id")
        output_role = raw.get("output_role")
        output_unit = raw.get("output_unit")
        if (not isinstance(source_step_id, str) or not source_step_id
                or len(source_step_id) > _MAX_SOURCE_STEP_ID):
            raise ReviewedQuantityRequestError(
                "reviewed_quantity requires a source step id")
        if output_role != ROLE_REPLENISHMENT_QUANTITY:
            raise ReviewedQuantityRequestError(
                "reviewed_quantity only accepts replenishment_quantity")
        if (not isinstance(output_unit, str) or not output_unit.strip()
                or len(output_unit) > _MAX_OUTPUT_UNIT):
            raise ReviewedQuantityRequestError(
                "reviewed_quantity requires an exact output unit")
        return cls(source_step_id, output_role, output_unit)

    def as_inputs(self) -> dict[str, dict[str, str]]:
        return {REQUEST_KEY: {
            "source_step_id": self.source_step_id,
            "output_role": self.output_role,
            "output_unit": self.output_unit,
        }}
