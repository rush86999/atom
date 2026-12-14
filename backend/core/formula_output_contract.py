"""Typed output boundary for reviewed mentor workbook guidance.

Quantity output units come from explicit provenance ``output_unit``, not the
workbook measurement unit (for example, kg input with an "each" output).
Legacy freight keeps its stored role and currency journal fields exactly.
Semantic value rules stay at the real adapter via validate_role_value.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
import re
from typing import Any


REVIEWED_FORMULA = "reviewed_workbook_formula_v1"

ROLE_FREIGHT_AMOUNT = "freight_amount"
ROLE_REPLENISHMENT_QUANTITY = "replenishment_quantity"

# Roles are registered with their output kind.  A stored approval can therefore
# never be consumed as the wrong kind simply because both kinds have values.
_ROLE_KINDS = {
    ROLE_FREIGHT_AMOUNT: "currency",
    ROLE_REPLENISHMENT_QUANTITY: "quantity",
}

_ROLE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")
_DECIMAL_PATTERN = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_MAX_DECIMAL_LENGTH = 80


class OutputKind(str, Enum):
    """The only two output shapes a reviewed formula may produce."""

    CURRENCY = "currency"
    QUANTITY = "quantity"


class OutputContractError(ValueError):
    """The stored approval cannot satisfy the requested output contract."""


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise OutputContractError(f"{label} must be a mapping.")
    return value


def _decimal_string(value: Any) -> str:
    """Return a canonical decimal string from strict, finite ASCII input."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_DECIMAL_LENGTH
        or not _DECIMAL_PATTERN.fullmatch(value)
    ):
        raise OutputContractError(
            "Computed amounts must be exact ASCII decimal strings."
        )
    amount = Decimal(value)
    if not amount.is_finite():
        raise OutputContractError("Computed amounts must be finite decimal strings.")
    return str(amount)


@dataclass(frozen=True)
class FormulaOutputContract:
    """Explicit role, kind and measure for one reviewed workbook output."""

    kind: OutputKind
    role: str
    currency: str | None = None
    unit: str | None = None

    def __post_init__(self) -> None:
        try:
            kind = OutputKind(self.kind)
        except (TypeError, ValueError):
            raise OutputContractError(
                "Output kind must be currency or quantity."
            ) from None
        object.__setattr__(self, "kind", kind)

        if not isinstance(self.role, str) or not _ROLE_PATTERN.fullmatch(self.role):
            raise OutputContractError("Output role is not valid.")
        expected_kind = _ROLE_KINDS.get(self.role)
        if expected_kind is None:
            raise OutputContractError("Output role is not registered.")
        if expected_kind != kind.value:
            raise OutputContractError("Output role does not match the output kind.")

        if kind is OutputKind.CURRENCY:
            if self.unit is not None:
                raise OutputContractError("Currency outputs cannot carry a unit.")
            if (
                not isinstance(self.currency, str)
                or not _CURRENCY_PATTERN.fullmatch(self.currency)
            ):
                raise OutputContractError(
                    "Currency outputs require a three-letter currency code."
                )
        else:
            if self.currency is not None:
                raise OutputContractError("Quantity outputs cannot carry a currency.")
            if (
                not isinstance(self.unit, str)
                or not self.unit.strip()
                or len(self.unit) > 64
            ):
                raise OutputContractError("Quantity outputs require a unit.")

    @classmethod
    def legacy_freight(cls, provenance: Mapping[str, Any]) -> "FormulaOutputContract":
        """Read the legacy freight role and currency from journal provenance."""
        provenance = _mapping(provenance, "approval provenance")
        if provenance.get("kind") != REVIEWED_FORMULA:
            raise OutputContractError(
                "Freight outputs require reviewed workbook provenance."
            )
        if provenance.get("output_unit") not in (None, ""):
            raise OutputContractError("Currency outputs cannot carry a unit.")
        return cls(
            kind=OutputKind.CURRENCY,
            role=provenance.get("output_role"),
            currency=provenance.get("output_currency"),
        )

    @classmethod
    def replenishment_quantity(
        cls, provenance: Mapping[str, Any], guidance: Mapping[str, Any] | None = None
    ) -> "FormulaOutputContract":
        """Read a quantity role and its explicit output unit from provenance.

        ``guidance`` is accepted for caller compatibility, but its ``unit`` is
        the measurement unit used by the workbook, not the output unit.
        """
        provenance = _mapping(provenance, "approval provenance")
        if guidance is not None:
            _mapping(guidance, "reviewed guidance")
        if provenance.get("kind") != REVIEWED_FORMULA:
            raise OutputContractError(
                "Quantity outputs require reviewed workbook provenance."
            )
        if provenance.get("output_currency") not in (None, ""):
            raise OutputContractError("Quantity outputs cannot carry a currency.")
        return cls(
            kind=OutputKind.QUANTITY,
            role=provenance.get("output_role"),
            unit=provenance.get("output_unit"),
        )

    def read(
        self, provenance: Mapping[str, Any], guidance: Mapping[str, Any], computation: Any
    ) -> "FormulaOutput":
        """Validate a stored approval against this contract and emit its value."""
        provenance = _mapping(provenance, "approval provenance")
        _mapping(guidance, "reviewed guidance")

        if provenance.get("kind") != REVIEWED_FORMULA:
            raise OutputContractError(
                "Output requires reviewed workbook provenance."
            )
        if provenance.get("output_role") != self.role:
            raise OutputContractError(
                "Reviewed output role does not match the contract."
            )

        if self.kind is OutputKind.CURRENCY:
            if provenance.get("output_unit") not in (None, ""):
                raise OutputContractError("Currency outputs cannot carry a unit.")
            if provenance.get("output_currency") != self.currency:
                raise OutputContractError(
                    "Reviewed output currency does not match the contract."
                )
        else:
            if provenance.get("output_currency") not in (None, ""):
                raise OutputContractError("Quantity outputs cannot carry a currency.")
            if provenance.get("output_unit") != self.unit:
                raise OutputContractError(
                    "Reviewed output unit does not match the contract."
                )

        return FormulaOutput(contract=self, amount=_decimal_string(computation))


@dataclass(frozen=True)
class FormulaOutput:
    """A computed amount bound to its typed output contract."""

    contract: FormulaOutputContract
    amount: str

    def __post_init__(self) -> None:
        if not isinstance(self.contract, FormulaOutputContract):
            raise OutputContractError("A formula output requires a typed contract.")
        if not isinstance(self.amount, str):
            raise OutputContractError("Computed amounts must be decimal strings.")
        object.__setattr__(self, "amount", _decimal_string(self.amount))

    @property
    def kind(self) -> OutputKind:
        return self.contract.kind

    @property
    def role(self) -> str:
        return self.contract.role

    @property
    def currency(self) -> str | None:
        return self.contract.currency

    @property
    def unit(self) -> str | None:
        return self.contract.unit


__all__ = [
    "FormulaOutput",
    "FormulaOutputContract",
    "OutputContractError",
    "OutputKind",
    "REVIEWED_FORMULA",
    "ROLE_FREIGHT_AMOUNT",
    "ROLE_REPLENISHMENT_QUANTITY",
]
