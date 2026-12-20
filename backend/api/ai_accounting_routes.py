"""
AI Accounting API Routes - Phase 39
"""

from datetime import datetime
import logging
from typing import Any, Dict, List, Optional
from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.base_routes import BaseAPIRouter
from core.auth import get_current_user, User
from core.database import get_db
from core.decimal_utils import to_decimal

logger = logging.getLogger(__name__)

router = BaseAPIRouter(prefix="", tags=["AI Accounting"])

# ==================== REQUEST MODELS ====================

class TransactionRequest(BaseModel):
    id: str
    date: str  # ISO format
    amount: float = Field(..., gt=0, description="Transaction amount — must be positive")
    description: str
    merchant: Optional[str] = None
    source: str = "bank"

class BankFeedRequest(BaseModel):
    transactions: List[TransactionRequest]

class CategorizeRequest(BaseModel):
    transaction_id: str
    category_id: str

# ==================== TRANSACTION INGESTION ====================

@router.post("/transactions")
async def ingest_transaction(request: TransactionRequest, current_user: User = Depends(get_current_user)):
    """Ingest a single transaction"""
    from core.ai_accounting_engine import Transaction, TransactionSource, ai_accounting

    tx = Transaction(
        id=request.id,
        date=datetime.fromisoformat(request.date),
        amount=to_decimal(request.amount),
        description=request.description,
        merchant=request.merchant,
        source=TransactionSource(request.source)
    )

    result = ai_accounting.ingest_transaction(tx)

    return router.success_response(
        data={
            "id": result.id,
            "status": result.status.value,
            "category": result.category_name,
            "confidence": round(result.confidence * 100, 1),
            "reasoning": result.reasoning,
            "requires_review": result.status.value == "review_required"
        },
        message="Transaction ingested successfully"
    )

@router.post("/bank-feed")
async def ingest_bank_feed(request: BankFeedRequest, current_user: User = Depends(get_current_user)):
    """Bulk ingest from bank feed"""
    from core.ai_accounting_engine import ai_accounting

    tx_data = [
        {
            "id": tx.id,
            "date": tx.date,
            "amount": tx.amount,
            "description": tx.description,
            "merchant": tx.merchant,
            "source": tx.source
        }
        for tx in request.transactions
    ]

    results = ai_accounting.ingest_bank_feed(tx_data)

    auto_posted = sum(1 for r in results if r.confidence >= 0.85)
    review_required = sum(1 for r in results if r.status.value == "review_required")

    return router.success_response(
        data={
            "ingested": len(results),
            "auto_categorized": auto_posted,
            "review_required": review_required
        },
        message=f"Ingested {len(results)} transactions"
    )

# ==================== CATEGORIZATION ====================

@router.post("/categorize")
async def categorize_transaction(request: CategorizeRequest, current_user: User = Depends(get_current_user)):
    """Manually categorize a transaction (teaches the system)"""
    from core.ai_accounting_engine import ai_accounting

    ai_accounting.learn_categorization(request.transaction_id, request.category_id, current_user.id)

    return router.success_response(
        data={"transaction_id": request.transaction_id},
        message="Transaction categorized successfully"
    )

@router.get("/review-queue")
async def get_review_queue(current_user: User = Depends(get_current_user)):
    """Get transactions pending review"""
    from core.ai_accounting_engine import ai_accounting

    pending = ai_accounting.get_pending_review()

    return router.success_response(
        data={
            "count": len(pending),
            "transactions": [
                {
                    "id": tx.id,
                    "date": tx.date.isoformat(),
                    "amount": tx.amount,
                    "description": tx.description,
                    "merchant": tx.merchant,
                    "suggested_category": tx.category_name,
                    "confidence": round(tx.confidence * 100, 1),
                    "reasoning": tx.reasoning
                }
                for tx in pending
            ]
        },
        message=f"Found {len(pending)} transactions pending review"
    )

@router.get("/all-transactions")
async def get_all_transactions(current_user: User = Depends(get_current_user)):
    """Get all categorized and pending transactions"""
    from core.ai_accounting_engine import ai_accounting

    all_txs = ai_accounting.get_all_transactions()

    return router.success_response(
        data={
            "count": len(all_txs),
            "transactions": [
                {
                    "id": tx.id,
                    "date": tx.date.isoformat(),
                    "amount": tx.amount,
                    "description": tx.description,
                    "merchant": tx.merchant,
                    "suggested_category": tx.category_name,
                    "confidence": round(tx.confidence * 100, 1),
                    "reasoning": tx.reasoning,
                    "status": tx.status.value
                }
                for tx in all_txs
            ]
        },
        message=f"Found {len(all_txs)} transactions"
    )

@router.put("/transactions/{transaction_id}")
async def update_transaction(
    transaction_id: str,
    request: Dict[str, Any],
    current_user: User = Depends(get_current_user),
):
    """Update a transaction"""
    from core.ai_accounting_engine import ai_accounting

    success = ai_accounting.update_transaction(transaction_id, request, current_user.id)
    if not success:
        raise router.not_found_error(f"Transaction {transaction_id} not found")

    return router.success_response(
        data={"transaction_id": transaction_id},
        message="Transaction updated successfully"
    )

@router.delete("/transactions/{transaction_id}")
async def delete_transaction(transaction_id: str, current_user: User = Depends(get_current_user)):
    """Delete a transaction"""
    from core.ai_accounting_engine import ai_accounting

    success = ai_accounting.delete_transaction(transaction_id, current_user.id)
    if not success:
        raise router.not_found_error(f"Transaction {transaction_id} not found")

    return router.success_response(
        data={"transaction_id": transaction_id},
        message="Transaction deleted successfully"
    )

# ==================== POSTING ====================

@router.post("/post/{transaction_id}")
async def post_transaction(transaction_id: str, current_user: User = Depends(get_current_user)):
    """Post a transaction to the ledger"""
    from core.ai_accounting_engine import ai_accounting

    success = ai_accounting.post_transaction(transaction_id, current_user.id)

    if not success:
        raise router.validation_error("transaction", "Cannot post: transaction requires review")

    return router.success_response(
        data={"transaction_id": transaction_id},
        message="Transaction posted successfully"
    )

@router.post("/auto-post")
async def auto_post_high_confidence(current_user: User = Depends(get_current_user)):
    """Auto-post all high confidence transactions"""
    from core.ai_accounting_engine import ai_accounting

    posted = ai_accounting.auto_post_high_confidence()

    return router.success_response(
        data={"posted_count": posted},
        message=f"Auto-posted {posted} transactions"
    )

# ==================== CHART OF ACCOUNTS ====================

@router.get("/chart-of-accounts")
async def get_chart_of_accounts(current_user: User = Depends(get_current_user)):
    """Get the Chart of Accounts"""
    from core.ai_accounting_engine import ai_accounting

    coa = ai_accounting._chart_of_accounts

    return router.success_response(
        data={
            "accounts": [
                {
                    "id": a.account_id,
                    "name": a.name,
                    "type": a.type,
                    "keywords": a.keywords
                }
                for a in coa.values()
            ]
        },
        message=f"Retrieved {len(coa)} accounts"
    )

# ==================== AUDIT TRAIL ====================

@router.get("/audit-log")
async def get_audit_log(transaction_id: Optional[str] = None, current_user: User = Depends(get_current_user)):
    """Get immutable audit log"""
    from core.ai_accounting_engine import ai_accounting

    return router.success_response(
        data=ai_accounting.get_audit_log(transaction_id),
        message="Audit log retrieved successfully"
    )


# ==================== EXPORTS ====================

@router.get("/export/gl")
async def export_gl(current_user: User = Depends(get_current_user)):
    """Export General Ledger as CSV"""
    from core.ai_accounting_engine import ai_accounting
    from fastapi import Response
    
    csv_content = ai_accounting.export_general_ledger_csv()
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=general_ledger.csv"}
    )

@router.get("/export/trial-balance")
async def export_trial_balance(current_user: User = Depends(get_current_user)):
    """Export Trial Balance as JSON"""
    from core.ai_accounting_engine import ai_accounting
    
    data = ai_accounting.export_trial_balance_json()
    return router.success_response(
        data=data,
        message="Trial balance exported successfully"
    )


def _resolve_ledger_export_workspace(current_user: User) -> str:
    """Resolve the signed-in account's ledger workspace, failing closed."""
    from fastapi import HTTPException, status
    from core.personal_scope import (
        DocumentScopeResolutionError,
        DocumentScopeUnavailable,
        resolve_document_workspace_id,
    )

    try:
        return resolve_document_workspace_id(current_user)
    except DocumentScopeUnavailable as exc:
        logger.warning("Accounting ledger export denied: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No workspace is bound to this account",
        ) from exc
    except DocumentScopeResolutionError as exc:
        logger.error("Accounting ledger export workspace lookup failed: %s", exc)
        raise router.internal_error("Internal error") from exc


@router.get("/export/ledger/gl")
async def export_ledger_gl(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export the signed-in account's persistent ledger as General Ledger CSV."""
    from fastapi import Response
    from accounting.export_service import AccountExporter

    workspace_id = _resolve_ledger_export_workspace(current_user)
    csv_content = AccountExporter(db).export_general_ledger_csv(workspace_id)
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=general_ledger.csv"},
    )


@router.get("/export/ledger/trial-balance")
async def export_ledger_trial_balance(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export the signed-in account's persistent ledger as Trial Balance JSON."""
    from accounting.export_service import AccountExporter

    workspace_id = _resolve_ledger_export_workspace(current_user)
    data = AccountExporter(db).export_trial_balance_json(workspace_id)
    return router.success_response(
        data=data,
        message="Trial balance exported successfully",
    )

# ==================== FORECASTING & SCENARIO ====================

@router.get("/forecast")
async def get_forecast(workspace_id: str = "default", current_user: User = Depends(get_current_user)):
    """Get 13-week cash flow forecast"""
    from core.ai_accounting_engine import ai_accounting
    
    data = ai_accounting.get_13_week_forecast()
    return router.success_response(
        data=data,
        message="Forecast generated successfully"
    )

@router.post("/scenario")
async def run_scenario(
    workspace_id: str = "default",
    scenario_description: str = "",
    current_user: User = Depends(get_current_user),
):
    """Analyze a what-if scenario"""
    from core.ai_accounting_engine import ai_accounting
    
    base_forecast = ai_accounting.get_13_week_forecast().get("projection", [])
    data = ai_accounting.run_scenario(scenario_description, base_forecast)
    return router.success_response(
        data=data,
        message="Scenario analyzed successfully"
    )

# ==================== DASHBOARD SYNC ====================

@router.get("/dashboard/summary")
async def get_accounting_dashboard_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Fetch aggregated finance stats from Postgres Cache (Sync Strategy).
    Aggregates data from Stripe, Xero, etc.

    Scope comes from the authenticated principal's persisted workspace binding,
    never from request input. Only the server-owned bootstrap identity — which
    bootstrap intentionally creates with NULL scope — falls back to the
    Personal workspace; every other unbound account fails closed before the
    query runs.

    ``metric_availability`` reports, per metric, whether at least one synced
    row carried a usable finite number. That lets the UI tell a genuine synced
    zero apart from a metric with no usable synced value.
    """
    from fastapi import HTTPException, status
    from core.personal_scope import (
        DocumentScopeResolutionError,
        DocumentScopeUnavailable,
        resolve_document_workspace_id,
    )

    try:
        workspace_id = resolve_document_workspace_id(current_user)
    except DocumentScopeUnavailable as exc:
        logger.warning("Accounting summary denied: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No workspace is bound to this account",
        ) from exc
    except DocumentScopeResolutionError as exc:
        logger.error("Accounting summary workspace lookup failed: %s", exc)
        raise router.internal_error("Internal error") from exc

    try:
        import math
        from core.models import IntegrationMetric

        # Query cached metrics for the caller's bound workspace only.
        metrics = db.query(IntegrationMetric).filter(
            IntegrationMetric.workspace_id == workspace_id,
            IntegrationMetric.metric_key.in_(["total_revenue", "pending_revenue"])
        ).all()

        def _usable_amount(value: Any) -> Optional[float]:
            """Finite float for a synced metric value, else None (missing).

            ``None`` is missing data, not zero. Numeric strings such as
            ``"0"`` are usable zeros; booleans, values that overflow ``float``
            and NaN/inf are not usable values.
            """
            if value is None or isinstance(value, bool):
                return None
            try:
                amount = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return amount if math.isfinite(amount) else None

        totals = {"total_revenue": 0.0, "pending_revenue": 0.0}
        availability = {"total_revenue": False, "pending_revenue": False}
        unusable = set()

        for m in metrics:
            metric_key = getattr(m, "metric_key", None)
            if metric_key not in totals or metric_key in unusable:
                continue
            amount = _usable_amount(getattr(m, "value", None))
            if amount is None:
                continue
            aggregate = totals[metric_key] + amount
            if not math.isfinite(aggregate):
                # The true sum is not representable; never emit NaN/Infinity.
                totals[metric_key] = 0.0
                availability[metric_key] = False
                unusable.add(metric_key)
                continue
            totals[metric_key] = aggregate
            availability[metric_key] = True

        return router.success_response(
            data={
                "total_revenue": totals["total_revenue"],
                "pending_revenue": totals["pending_revenue"],
                "metric_availability": availability,
                "runway_months": 12, # Placeholder or calc
                "currency": "USD",
                "source": "synced_database"
            },
            message="Accounting summary retrieved successfully"
        )

    except Exception as e:
        logger.error(f"Error fetching accounting summary: {e}")
        raise router.internal_error("Internal error")
