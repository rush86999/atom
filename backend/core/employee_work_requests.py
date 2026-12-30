"""Strict typed business-work requests for the employee reasoning layer.

The model chooses a supported business operation, evidence step references,
semantic field mappings and taught/authorized monetary terms. Execution
mechanics (step ids, adapters, references, dependencies, effect classes) are
compiled deterministically by ``employee_work_compiler``.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Dict, List, Literal, Mapping, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

WORK_REQUEST_OPERATIONS = (
    "quote_calculation", "invoice_reconciliation",
    "reviewed_quantity_calculation", "await_evidence",
    "text_document", "grounded_text_document")
QUOTE_COLUMN_FIELDS = (
    "item_id", "quantity", "unit_price", "currency", "description", "unit",
    "pack_size", "price_basis", "category", "discount",
)


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1, max_length=80)
    role: str = Field(default="evidence", max_length=80)


class MoneyTerm(BaseModel):
    """A taught/authorized monetary term bound to its authority."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=80)
    authority_ref: str = Field(min_length=1, max_length=300)
    currency: Optional[str] = Field(default=None, max_length=20)


class TaxTerm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    basis: Literal["none", "rate", "amount"]
    value: str = Field(default="", max_length=80)
    authority_ref: str = Field(min_length=1, max_length=300)


class GrossMarginTerm(BaseModel):
    """An accepted gross-margin fraction over landed cost."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=80)
    authority_ref: str = Field(min_length=1, max_length=300)


class QuoteLine(BaseModel):
    """One immutable requester-supplied quote demand line.

    This is the manual ``price_lookup`` line contract: it carries demand
    (item, quantity, unit, basis, pack size, currency) and never price
    evidence. Prices and source references are attached only from the
    verified price read by the existing quote calculator.
    """

    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(min_length=1, max_length=200)
    quantity: Decimal
    unit: str = Field(min_length=1, max_length=120)
    price_basis: str = Field(min_length=1, max_length=120)
    pack_size: int
    currency: str = Field(min_length=1, max_length=20)

    @field_validator("item_id", mode="before")
    @classmethod
    def _exact_item_id(cls, value: Any) -> str:
        if (not isinstance(value, str) or not value
                or value != value.strip()):
            raise ValueError("item_id must be an exact non-empty string")
        return value

    @field_validator("quantity", mode="before")
    @classmethod
    def _positive_finite_decimal(cls, value: Any) -> Decimal:
        if isinstance(value, bool) or value is None:
            raise ValueError("quantity must be a positive finite decimal")
        if isinstance(value, (dict, list, tuple, set)):
            raise ValueError("quantity must be a positive finite decimal")
        if isinstance(value, str):
            text = value.strip()
            if not text:
                raise ValueError("quantity must be a positive finite decimal")
        else:
            text = str(value)
        try:
            number = Decimal(text)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(
                "quantity must be a positive finite decimal") from exc
        if not number.is_finite() or number <= 0:
            raise ValueError("quantity must be a positive finite decimal")
        return number

    @field_serializer("quantity")
    def _serialize_quantity(self, value: Decimal) -> str:
        return str(value)

    @field_validator("unit", "price_basis", mode="before")
    @classmethod
    def _required_text(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be an explicit non-empty string")
        return value.strip()

    @field_validator("currency", mode="before")
    @classmethod
    def _explicit_currency(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("currency must be an explicit currency code")
        code = value.strip().upper()
        if (len(code) != 3
                or any(not ("A" <= character <= "Z") for character in code)):
            raise ValueError("currency must be three ASCII letters")
        return code

    @field_validator("pack_size", mode="before")
    @classmethod
    def _unit_pack_size(cls, value: Any) -> int:
        if isinstance(value, bool):
            raise ValueError("pack_size must be 1")
        if value in (1, "1"):
            return 1
        raise ValueError("pack_size must be 1")

    def manual_line(self) -> Dict[str, Any]:
        """Return only the accepted manual price-lookup line fields."""
        return {
            "item_id": self.item_id,
            "quantity": str(self.quantity),
            "unit": self.unit,
            "price_basis": self.price_basis,
            "pack_size": self.pack_size,
            "currency": self.currency,
        }


class QuoteColumns(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(min_length=1, max_length=120)
    quantity: Optional[str] = Field(default=None, max_length=120)
    unit_price: str = Field(min_length=1, max_length=120)
    currency: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=120)
    unit: Optional[str] = Field(default=None, max_length=120)
    pack_size: Optional[str] = Field(default=None, max_length=120)
    price_basis: Optional[str] = Field(default=None, max_length=120)
    category: Optional[str] = Field(default=None, max_length=120)
    discount: Optional[str] = Field(default=None, max_length=120)


class QuotePriceLookup(BaseModel):
    """Explicit item/price/optional-currency column mapping for a verified read."""

    model_config = ConfigDict(extra="forbid")

    item_column: str = Field(min_length=1, max_length=120)
    price_column: str = Field(min_length=1, max_length=120)
    currency_column: Optional[str] = Field(
        default=None, min_length=1, max_length=120)


class QuoteCalculationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["quote_calculation"]
    #: ``workbook`` keeps the existing quantity-mapped row workflow.
    #: ``catalog`` prices the authenticated requester's immutable quote_lines
    #: against one named verified read and never accepts a model quantity.
    mode: Literal["workbook", "catalog"] = "workbook"
    source_step_id: str = Field(min_length=1, max_length=80)
    columns: Optional[QuoteColumns] = None
    price_lookup: Optional[QuotePriceLookup] = None
    # The compiler always resolves authorized currency. An explicit model
    # value is only a consistency assertion against that authority.
    currency: Optional[str] = Field(default=None, min_length=1, max_length=20)
    freight: MoneyTerm
    tax: TaxTerm = Field(
        description=(
            "Tax treatment for the quote. Always cite the accepted tax "
            "authority in authority_ref, even when basis is 'none'. "
            "If the tax treatment or authority is unknown, ask the "
            "requester. Never invent an authority_ref."
        )
    )
    gross_margin: Optional[GrossMarginTerm] = None
    #: Already-applied document reads whose discount terms govern this quote.
    #: Omit to let the compiler consider every accepted document read. The
    #: compiler extracts the rate/scope from the document text; the model never
    #: supplies a discount value.
    discount_evidence_steps: List[str] = Field(default_factory=list)
    evidence: List[EvidenceRef] = Field(default_factory=list)
    reason: str = Field(default="", max_length=800)

    @model_validator(mode="after")
    def _validate_mode_contract(self) -> "QuoteCalculationRequest":
        if self.mode == "workbook":
            if self.price_lookup is not None:
                raise ValueError(
                    "price_lookup is only available in catalog mode")
            if self.columns is None:
                raise ValueError("workbook quote requires columns")
            values = self.columns.model_dump(exclude_none=True)
            missing = [
                field for field in ("item_id", "quantity", "unit_price")
                if not str(values.get(field) or "").strip()
            ]
            if missing:
                raise ValueError(
                    f"workbook quote mapping is missing {missing}")
            return self
        if self.columns is not None:
            raise ValueError(
                "catalog mode uses price_lookup, not columns")
        if self.price_lookup is None:
            raise ValueError(
                "catalog quote requires price_lookup with item and price "
                "columns")
        values = self.price_lookup.model_dump(exclude_none=True)
        mapping = {
            "item_id": values.get("item_column"),
            "unit_price": values.get("price_column"),
        }
        if values.get("currency_column") is not None:
            mapping["currency"] = values.get("currency_column")
        missing = [
            role for role, column in mapping.items()
            if not isinstance(column, str) or not column.strip()
        ]
        if missing:
            raise ValueError(
                "catalog quote mapping is missing required fields "
                f"{missing}")
        columns = [column.strip() for column in mapping.values()]
        if len(set(columns)) != len(columns):
            if "currency" in mapping:
                raise ValueError(
                    "catalog item, price and currency columns must be "
                    "distinct")
            raise ValueError(
                "catalog item and price columns must be distinct")
        return self


class ReviewedQuantityCalculationRequest(BaseModel):
    """Apply one current reviewed replenishment quantity to an applied source."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["reviewed_quantity_calculation"]
    source_step_id: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="", max_length=800)

    @field_validator("source_step_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class AwaitEvidenceRequest(BaseModel):
    """A material external fact the employee must wait for.

    The model names the business fact, its subject and the authorized source/
    channel expected to answer it. It never supplies operation ids, step ids,
    correlation ids, callbacks, paths or executable mechanics; the compiler
    derives and binds those to the durable run.
    """

    model_config = ConfigDict(extra="forbid")

    operation: Literal["await_evidence"]
    fact: str = Field(min_length=1, max_length=120)
    subject: str = Field(min_length=1, max_length=200)
    expected_from: str = Field(min_length=1, max_length=200)
    expected_answer_type: Literal[
        "quantity", "amount", "price", "lead_time", "date", "text", "confirmation",
        "eligibility",
    ]
    blocks: str = Field(min_length=1, max_length=500)
    # The supported business result whose receipt depends on this fact. The
    # compiler binds the durable requirement; plain-language ``blocks`` is
    # explanatory only.
    blocks_operation: Optional[Literal[
        "quote_calculation", "invoice_reconciliation",
    ]] = None
    deadline: Optional[str] = Field(default=None, max_length=40)
    validity: Optional[str] = Field(default=None, max_length=40)
    reason: str = Field(default="", max_length=800)


class GroundedTextDocumentRequest(BaseModel):
    """Render one requested local document from accepted textual evidence.

    The model may choose one verified text-bearing evidence step and quote an
    exact passage from its accepted result. It never supplies a source path,
    citation, recipient or outbound authority: the compiler reads the stored
    citation and source identity from the durable evidence result itself.
    """

    model_config = ConfigDict(extra="forbid")

    operation: Literal["text_document", "grounded_text_document"]
    source_step_id: Optional[str] = Field(default=None, max_length=80)
    passage: Optional[str] = Field(default=None, max_length=50000)
    reason: str = Field(default="", max_length=800)

    @model_validator(mode="before")
    @classmethod
    def _accept_exact_field_aliases(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        data = dict(value)
        if data.get("source_step_id") in (None, ""):
            for alias in ("evidence_step_id", "step_id"):
                if data.get(alias) not in (None, ""):
                    data["source_step_id"] = data.pop(alias)
                    break
        if data.get("passage") in (None, ""):
            for alias in ("exact_passage", "excerpt", "quote"):
                if data.get(alias) not in (None, ""):
                    data["passage"] = data.pop(alias)
                    break
        return data

    @field_validator("source_step_id", "passage")
    @classmethod
    def _non_blank_when_present(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class InvoiceReconciliationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["invoice_reconciliation"]
    # Role references are optional when the accepted evidence has exactly one
    # candidate for the role; the compiler infers it and still validates the
    # mapped fields and proof. Name a step only to disambiguate.
    invoice_step_id: Optional[str] = Field(default=None, max_length=80)
    purchase_order_step_id: Optional[str] = Field(default=None, max_length=80)
    receiving_step_id: Optional[str] = Field(default=None, max_length=80)
    additional_receipt_steps: List[str] = Field(
        default_factory=list, max_length=32)
    vendor_step_id: Optional[str] = Field(default=None, max_length=80)
    coa_step_id: Optional[str] = Field(default=None, max_length=80)
    period_step_id: Optional[str] = Field(default=None, max_length=80)
    invoice_fields: Dict[str, str] = Field(default_factory=dict)
    purchase_order_fields: Dict[str, str] = Field(default_factory=dict)
    receiving_fields: Dict[str, str] = Field(default_factory=dict)
    currency: Optional[str] = Field(default=None, max_length=20)
    bill_action: Optional[str] = Field(default=None, max_length=200)
    evidence: List[EvidenceRef] = Field(default_factory=list)
    reason: str = Field(default="", max_length=800)


WorkRequest = Annotated[
    Union[
        QuoteCalculationRequest, InvoiceReconciliationRequest,
        ReviewedQuantityCalculationRequest, AwaitEvidenceRequest,
        GroundedTextDocumentRequest,
    ],
    Field(discriminator="operation"),
]


def work_request_schemas() -> List[Dict[str, Any]]:
    return [
        {
            "operation": "quote_calculation",
            "description": (
                "Compute exact quote lines and total from one accepted source "
                "read plus taught/authorized currency, freight and tax terms. "
                "Explicit discount terms stated by accepted document evidence "
                "are extracted by the compiler; never supply a discount rate. "
                "Optionally name the accepted document step ids that govern "
                "the discount. Workbook mode maps item, quantity and price "
                "columns. Catalog mode maps price_lookup with item_column, "
                "price_column and optional currency_column against a named "
                "verified read and uses the authenticated requester's "
                "immutable quote_lines. When no currency column exists the "
                "compiler applies the requester's confirmed price currency; "
                "never supply or alter a confirmation. Never supply quantity "
                "or numeric guesses in catalog mode."),
            "schema": QuoteCalculationRequest.model_json_schema(),
        },
        {
            "operation": "invoice_reconciliation",
            "description": (
                "Reconcile invoice quantity and amount against accepted "
                "purchase-order and receiving evidence."),
            "schema": InvoiceReconciliationRequest.model_json_schema(),
        },
        {
            "operation": "reviewed_quantity_calculation",
            "description": (
                "Apply the current supervisor-reviewed replenishment quantity "
                "for one applied formula-proof source step. The compiler "
                "resolves the unique current approved lesson and derives its "
                "output role and unit from that authority; never supply the "
                "quantity value, output role, output unit, lesson or proof."),
            "schema": ReviewedQuantityCalculationRequest.model_json_schema(),
        },
        {
            "operation": "await_evidence",
            "description": (
                "Wait for one material external fact that authorized evidence "
                "cannot supply yet. Name the supported operation whose "
                "verified result depends on it; the compiler binds that "
                "durable result requirement plus the wait, correlation and "
                "response requirement."),
            "schema": AwaitEvidenceRequest.model_json_schema(),
        },
        {
            "operation": "text_document",
            "description": (
                "Render the already requested local document from one verified "
                "accepted textual evidence result. Name the exact evidence "
                "step and quote the exact passage from its accepted text; "
                "never supply a citation, source path, recipient or outbound "
                "action. The compiler binds the passage to the stored citation "
                "and source identity. Omit source_step_id only when exactly one "
                "verified text result exists. Omit passage only to render that "
                "result's complete accepted text."),
            "schema": GroundedTextDocumentRequest.model_json_schema(),
        },
    ]


def request_digest(request: Any) -> str:
    payload = (
        request.model_dump() if isinstance(request, BaseModel)
        else dict(request or {}))
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"),
                   default=str).encode("utf-8")).hexdigest()[:16]
