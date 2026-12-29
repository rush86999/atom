"""
Integration tests for concurrent budget checks with a real database.

The previous version of this suite called `approve_spend_locked` on
`Project`/`BudgetStatus` models — an API that never existed in this
codebase (the service is tenant/agent/action based and async). Rewritten
(R72 bug-hunt wave) against the real contract: concurrent
`BudgetEnforcementService.check_budget_before_action` calls against a
shared file-backed SQLite database, verifying consistent results under
thread concurrency, plus the fleet aggregate cap (chain_id) path. Each
worker thread gets its own Session and BudgetEnforcementService because
SQLAlchemy Sessions are not thread-safe.

Deterministic spend state is injected via `update_tenant_spend` (the same
pattern the unit suite uses); enforcement mode is exercised against the
real `TenantSetting['billing']` persistence path.
"""

import pytest
import time
import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from core.budget_enforcement_service import (
    BudgetEnforcementService,
    BudgetEnforcementMode,
)
from core.models import Tenant, TenantSetting, TokenUsage, AgentRegistry, DelegationChain


def _engine_bound_to(db_session: Session) -> Engine:
    """Return the Engine behind `db_session`, unwrapping a Connection bind."""
    bind = db_session.get_bind()
    return bind if isinstance(bind, Engine) else bind.engine


def _assert_no_concealed_error(result: dict) -> None:
    """Reject results produced by the service's exception fallback paths."""
    assert "status_code" not in result, (
        f"Budget service returned an error result: {result}"
    )
    assert result.get("reason") != "Unable to verify spend", (
        f"Budget service concealed an error: {result}"
    )
    assert result.get("enforcement_mode") != "unknown", (
        f"Budget service concealed an error: {result}"
    )


def _run_concurrently(
    coro_factory,
    *,
    db_session: Session,
    spend_result: dict,
    workers: int = 10,
):
    """Run `workers` coroutines in parallel threads, returning all results.

    Each worker creates its own Session and BudgetEnforcementService from the
    same file-backed engine bound to `db_session`, installs the deterministic
    spend mock on that worker's service, and closes both before exiting.
    Worker exceptions are collected and re-raised in the caller thread so no
    failure is concealed by other results.
    """
    engine = _engine_bound_to(db_session)
    results = []
    failures = []

    def worker(i):
        session = Session(bind=engine)
        try:
            service = BudgetEnforcementService(session)
            service.spend_service.update_tenant_spend = (
                lambda tid, **kwargs: dict(spend_result)
            )
            try:
                return asyncio.run(coro_factory(i, service))
            finally:
                service.close()
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(worker, i): i for i in range(workers)
        }
        for future in as_completed(futures):
            index = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                failures.append((index, exc))

    if failures:
        details = "; ".join(
            f"worker {index}: {exc!r}" for index, exc in failures
        )
        raise AssertionError(
            f"Concurrent budget worker(s) failed: {details}"
        ) from failures[0][1]
    return results


# ============================================================================
# Test Fixtures
# ============================================================================

@pytest.fixture
def tenant_factory(db_session):
    """Create test tenants with an optional enforcement mode."""
    def _create(mode: str = None) -> Tenant:
        suffix = time.time_ns()
        tenant = Tenant(
            id=f"tenant_intg_{suffix}",
            name=f"Concurrent Test {suffix}",
            subdomain=f"concurrent-{suffix}",
            plan_type="pro",
            edition="personal",
            created_at=datetime.now(timezone.utc),
        )
        db_session.add(tenant)
        if mode:
            db_session.add(TenantSetting(
                tenant_id=tenant.id,
                setting_key="billing",
                setting_value=json.dumps({"enforcement": {"mode": mode}}),
            ))
        db_session.commit()
        return tenant

    return _create


# ============================================================================
# Test Concurrent Budget Checks
# ============================================================================

class TestConcurrentBudgetChecks:
    """Concurrent check_budget_before_action calls, one session per worker."""

    def test_concurrent_checks_allowed_under_budget(
        self, tenant_factory, db_session: Session
    ):
        """Under budget, all 10 concurrent checks are allowed."""
        tenant = tenant_factory()
        tenant_id = tenant.id  # capture in caller thread after commit

        results = _run_concurrently(
            lambda i, service: service.check_budget_before_action(
                tenant_id=tenant_id,
                agent_id=f"agent-{i}",
                action="run_episode",
            ),
            db_session=db_session,
            spend_result={
                "current_spend_usd": 50.0,
                "budget_limit_usd": 100.0,
                "utilization_percent": 50.0,
            },
        )

        assert len(results) == 10
        for result in results:
            _assert_no_concealed_error(result)
        assert all(r["allowed"] is True for r in results)
        assert all(r["utilization_percent"] == 50.0 for r in results)
        assert all(r["reason"] is None for r in results)

    def test_concurrent_checks_hard_stop_blocks_all(
        self, tenant_factory, db_session: Session
    ):
        """At/over budget in hard_stop mode, all 10 concurrent checks block."""
        tenant = tenant_factory(mode=BudgetEnforcementMode.HARD_STOP)
        tenant_id = tenant.id  # capture in caller thread after commit

        results = _run_concurrently(
            lambda i, service: service.check_budget_before_action(
                tenant_id=tenant_id,
                agent_id=f"agent-{i}",
                action="run_episode",
            ),
            db_session=db_session,
            spend_result={
                "current_spend_usd": 100.0,
                "budget_limit_usd": 100.0,
                "utilization_percent": 100.0,
            },
        )

        assert len(results) == 10
        for result in results:
            _assert_no_concealed_error(result)
        assert all(r["allowed"] is False for r in results)
        assert all(r["enforcement_mode"] == BudgetEnforcementMode.HARD_STOP for r in results)
        assert all(
            r["reason"] == "Budget exceeded. All operations halted immediately."
            for r in results
        )

    def test_concurrent_checks_alert_only_allows_over_budget(
        self, tenant_factory, db_session: Session
    ):
        """Over budget in alert_only mode, all 10 concurrent checks allow."""
        tenant = tenant_factory(mode=BudgetEnforcementMode.ALERT_ONLY)
        tenant_id = tenant.id  # capture in caller thread after commit

        results = _run_concurrently(
            lambda i, service: service.check_budget_before_action(
                tenant_id=tenant_id,
                agent_id=f"agent-{i}",
                action="run_episode",
            ),
            db_session=db_session,
            spend_result={
                "current_spend_usd": 150.0,
                "budget_limit_usd": 100.0,
                "utilization_percent": 150.0,
            },
        )

        assert len(results) == 10
        for result in results:
            _assert_no_concealed_error(result)
        assert all(r["allowed"] is True for r in results)
        assert all(r["enforcement_mode"] == BudgetEnforcementMode.ALERT_ONLY for r in results)
        assert all(r["reason"] is None for r in results)
        assert all(r["utilization_percent"] == 150.0 for r in results)


class TestConcurrentFleetAggregate:
    """Concurrent checks against a delegation chain aggregate cap."""

    def test_fleet_aggregate_cap_blocks_concurrent_checks(
        self, tenant_factory, db_session: Session
    ):
        """Fleet cap reached → every concurrent check with chain_id blocks."""
        tenant = tenant_factory()
        tenant_id = tenant.id  # capture in caller thread after commit

        agent_id = f"agent_root_{time.time_ns()}"
        agent = AgentRegistry(
            id=agent_id,
            name="Root Agent",
            category="Operations",
            module_path="operations.automations.inventory",
            class_name="InventoryAgent",
            tenant_id=tenant_id,
            status="autonomous",
        )
        db_session.add(agent)
        db_session.flush()

        chain_id = f"chain_intg_{time.time_ns()}"
        chain = DelegationChain(
            id=chain_id,
            tenant_id=tenant_id,
            root_agent_id=agent_id,
            root_task="test",
            total_spend_usd=100.0,
        )
        db_session.add(chain)
        db_session.flush()

        for i in range(5):
            db_session.add(TokenUsage(
                id=f"tu_intg_{time.time_ns()}_{i}",
                agent_id=agent_id,
                tenant_id=tenant_id,
                chain_id=chain_id,
                cost_usd=20.0,
                total_tokens=100,
                model_name="test-model",
                billed=True,
            ))
        db_session.commit()

        results = _run_concurrently(
            lambda i, service: service.check_budget_before_action(
                tenant_id=tenant_id,
                agent_id=agent_id,
                action="run_episode",
                chain_id=chain_id,
            ),
            db_session=db_session,
            spend_result={
                "current_spend_usd": 10.0,
                "budget_limit_usd": 100.0,
                "utilization_percent": 10.0,
            },
        )

        assert len(results) == 10
        for result in results:
            _assert_no_concealed_error(result)
        assert all(r["allowed"] is False for r in results)
        assert all("Fleet aggregate budget limit" in r["reason"] for r in results)
        assert all(
            r["reason"] == "Fleet aggregate budget limit ($100.00) reached."
            for r in results
        )

    def test_fleet_aggregate_under_cap_allows(
        self, tenant_factory, db_session: Session
    ):
        """Fleet cap not reached → concurrent checks with chain_id allow."""
        tenant = tenant_factory()
        tenant_id = tenant.id  # capture in caller thread after commit

        agent_id = f"agent_root_{time.time_ns()}"
        agent = AgentRegistry(
            id=agent_id,
            name="Root Agent",
            category="Operations",
            module_path="operations.automations.inventory",
            class_name="InventoryAgent",
            tenant_id=tenant_id,
            status="autonomous",
        )
        db_session.add(agent)
        db_session.flush()

        chain_id = f"chain_intg_{time.time_ns()}"
        chain = DelegationChain(
            id=chain_id,
            tenant_id=tenant_id,
            root_agent_id=agent_id,
            root_task="test",
            total_spend_usd=1000.0,
        )
        db_session.add(chain)
        db_session.commit()

        results = _run_concurrently(
            lambda i, service: service.check_budget_before_action(
                tenant_id=tenant_id,
                agent_id=agent_id,
                action="run_episode",
                chain_id=chain_id,
            ),
            db_session=db_session,
            spend_result={
                "current_spend_usd": 10.0,
                "budget_limit_usd": 100.0,
                "utilization_percent": 10.0,
            },
        )

        assert len(results) == 10
        for result in results:
            _assert_no_concealed_error(result)
        assert all(r["allowed"] is True for r in results)
        assert all(r["reason"] is None for r in results)
        assert all(r["utilization_percent"] == 10.0 for r in results)
