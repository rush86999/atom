"""Regression coverage for the Accountant Portal persistent-ledger exports.

The portal must export the posted rows in the SQL accounting ledger for the
signed-in account's resolved workspace, not the legacy in-memory category
engine. These tests use a synthetic, read-only ledger session so the real
``AccountExporter`` formatting and both HTTP route shapes are exercised.
"""

import csv
import io
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from accounting.models import Account, EntryType, JournalEntry  # noqa: E402
from api import ai_accounting_routes  # noqa: E402
from core.auth import get_current_user  # noqa: E402
from core.database import get_db  # noqa: E402


def _criterion_parts(criterion):
    left = getattr(criterion, "left", None)
    right = getattr(criterion, "right", None)
    key = getattr(left, "key", None) or getattr(left, "name", None)
    if key is None:
        key = getattr(getattr(left, "element", None), "key", None)
    return key, getattr(right, "value", None)


class _SyntheticQuery:
    def __init__(self, session, target):
        self._session = session
        self._target = target
        self._filters = {}

    def join(self, *args, **kwargs):
        return self

    def filter(self, *criteria, **kwargs):
        for criterion in criteria:
            key, value = _criterion_parts(criterion)
            if key is not None:
                self._filters[key] = value
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        if self._target is Account:
            workspace_id = self._filters.get("workspace_id")
            accounts = list(self._session.accounts)
            if workspace_id is not None:
                accounts = [a for a in accounts if a.workspace_id == workspace_id]
            return accounts
        if self._target is JournalEntry:
            workspace_id = self._filters.get("workspace_id")
            entries = list(self._session.journal_entries)
            if workspace_id is not None:
                entries = [e for e in entries if e.account.workspace_id == workspace_id]
            return sorted(entries, key=lambda e: e.transaction.transaction_date)
        return []

    def scalar(self):
        account_id = self._filters.get("account_id")
        entry_type = self._filters.get("type")
        total = 0
        for entry in self._session.journal_entries:
            if account_id is not None and entry.account_id != account_id:
                continue
            if entry_type is not None and entry.type != entry_type:
                continue
            total += entry.amount
        return total


class _SyntheticLedgerSession:
    def __init__(self, accounts, journal_entries):
        self.accounts = accounts
        self.journal_entries = journal_entries

    def query(self, *entities):
        return _SyntheticQuery(self, entities[0])


def _account(account_id, workspace_id, code, name, account_type, gaap, ifrs):
    return SimpleNamespace(
        id=account_id,
        workspace_id=workspace_id,
        code=code,
        name=name,
        type=SimpleNamespace(value=account_type),
        standards_mapping={"gaap": gaap, "ifrs": ifrs},
    )


def _synthetic_posted_cad_125_ledger():
    cash = _account(
        "acct-cash",
        "ws-cad-125",
        "1010",
        "Cash",
        "ASSET",
        "Cash and Cash Equivalents",
        "Cash and Cash Equivalents",
    )
    equity = _account(
        "acct-equity",
        "ws-cad-125",
        "3010",
        "Owner's Equity",
        "EQUITY",
        "Stockholders' Equity",
        "Equity",
    )
    other_workspace_account = _account(
        "acct-other",
        "ws-other",
        "9999",
        "Other Workspace Account",
        "ASSET",
        "Other",
        "Other",
    )

    posted_tx = SimpleNamespace(
        id="tx-cad-125",
        transaction_date=datetime(2026, 1, 15, 10, 30),
        description="Owner contribution CAD 125",
    )
    other_tx = SimpleNamespace(
        id="tx-other",
        transaction_date=datetime(2026, 1, 16, 9, 0),
        description="Other workspace journal",
    )

    entries = [
        SimpleNamespace(
            id="je-cad-125-debit",
            account_id=cash.id,
            account=cash,
            transaction=posted_tx,
            amount=Decimal("125.00"),
            type=EntryType.DEBIT,
            description="Owner contribution received",
            currency="CAD",
        ),
        SimpleNamespace(
            id="je-cad-125-credit",
            account_id=equity.id,
            account=equity,
            transaction=posted_tx,
            amount=Decimal("125.00"),
            type=EntryType.CREDIT,
            description="Owner equity contribution",
            currency="CAD",
        ),
        SimpleNamespace(
            id="je-other-debit",
            account_id=other_workspace_account.id,
            account=other_workspace_account,
            transaction=other_tx,
            amount=Decimal("50.00"),
            type=EntryType.DEBIT,
            description="Must not leak across workspaces",
            currency="CAD",
        ),
    ]
    session = _SyntheticLedgerSession(
        accounts=[cash, equity, other_workspace_account],
        journal_entries=entries,
    )
    return session


def _build_client(session, user):
    app = FastAPI()
    app.include_router(ai_accounting_routes.router, prefix="/api/ai-accounting")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: session
    return TestClient(app)


def _bound_user():
    return SimpleNamespace(
        id="accountant-user",
        email="accountant@example.com",
        workspace_id="ws-cad-125",
        tenant_id="tenant-cad-125",
        workspaces=[],
    )


def test_ledger_general_ledger_csv_exports_both_posted_journal_rows():
    client = _build_client(_synthetic_posted_cad_125_ledger(), _bound_user())

    response = client.get("/api/ai-accounting/export/ledger/gl")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert "general_ledger.csv" in response.headers["content-disposition"]

    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 2
    assert {row["Account Code"] for row in rows} == {"1010", "3010"}

    by_code = {row["Account Code"]: row for row in rows}
    cash_row = by_code["1010"]
    equity_row = by_code["3010"]

    for row in rows:
        assert row["Date"] == "2026-01-15"
        assert row["Transaction ID"] == "tx-cad-125"
        assert row["Currency"] == "CAD"

    assert cash_row["Account Name"] == "Cash"
    assert cash_row["GAAP Map"] == "Cash and Cash Equivalents"
    assert cash_row["IFRS Map"] == "Cash and Cash Equivalents"
    assert Decimal(cash_row["Debit"]) == Decimal("125.00")
    assert Decimal(cash_row["Credit"]) == Decimal("0")
    assert cash_row["Description"] == "Owner contribution received"

    assert equity_row["Account Name"] == "Owner's Equity"
    assert equity_row["GAAP Map"] == "Stockholders' Equity"
    assert equity_row["IFRS Map"] == "Equity"
    assert Decimal(equity_row["Debit"]) == Decimal("0")
    assert Decimal(equity_row["Credit"]) == Decimal("125.00")
    assert equity_row["Description"] == "Owner equity contribution"


def test_ledger_trial_balance_json_exports_both_accounts():
    client = _build_client(_synthetic_posted_cad_125_ledger(), _bound_user())

    response = client.get("/api/ai-accounting/export/ledger/trial-balance")

    assert response.status_code == 200
    body = response.json()
    assert "data" in body
    assert "message" in body
    report = body["data"]
    assert report["workspace_id"] == "ws-cad-125"
    assert report["standard"] == "Multi-Standard (GAAP/IFRS Ready)"

    accounts = {account["code"]: account for account in report["accounts"]}
    assert set(accounts) == {"1010", "3010"}

    cash = accounts["1010"]
    assert cash["name"] == "Cash"
    assert cash["type"] == "ASSET"
    assert Decimal(str(cash["debits"])) == Decimal("125")
    assert Decimal(str(cash["credits"])) == Decimal("0")
    assert Decimal(str(cash["net_balance"])) == Decimal("125")
    assert cash["mapping"] == {
        "gaap": "Cash and Cash Equivalents",
        "ifrs": "Cash and Cash Equivalents",
    }

    equity = accounts["3010"]
    assert equity["name"] == "Owner's Equity"
    assert equity["type"] == "EQUITY"
    assert Decimal(str(equity["debits"])) == Decimal("0")
    assert Decimal(str(equity["credits"])) == Decimal("125")
    assert Decimal(str(equity["net_balance"])) == Decimal("-125")
    assert equity["mapping"] == {
        "gaap": "Stockholders' Equity",
        "ifrs": "Equity",
    }


def test_ledger_exports_fail_closed_for_unbound_non_bootstrap_account():
    user = SimpleNamespace(
        id="unbound-user",
        email="unbound@example.com",
        workspace_id=None,
        tenant_id=None,
        workspaces=[],
    )
    client = _build_client(_synthetic_posted_cad_125_ledger(), user)

    for path in (
        "/api/ai-accounting/export/ledger/gl",
        "/api/ai-accounting/export/ledger/trial-balance",
    ):
        response = client.get(path)
        assert response.status_code == 403
        assert response.json()["detail"] == "No workspace is bound to this account"


def test_accounting_export_proxy_uses_ledger_routes_without_workspace_query():
    proxy_source = (
        REPO_ROOT / "frontend-nextjs" / "pages" / "api" / "accounting" / "export.ts"
    ).read_text(encoding="utf-8")

    assert "/api/ai-accounting/export/ledger/gl" in proxy_source
    assert "/api/ai-accounting/export/ledger/trial-balance" in proxy_source
    assert "'/api/ai-accounting/export/gl'" not in proxy_source
    assert "'/api/ai-accounting/export/trial-balance'" not in proxy_source
    assert "workspace_id=" not in proxy_source
    assert "workspaceId" not in proxy_source
    assert "req.method !== 'GET'" in proxy_source
    assert "type !== 'gl' && type !== 'tb'" in proxy_source
    assert "Content-Disposition" in proxy_source


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
