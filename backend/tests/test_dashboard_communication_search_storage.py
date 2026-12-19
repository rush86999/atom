"""Synthetic LanceDB tests for bounded communications search storage."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import lancedb
import pyarrow as pa
import pytest

try:
    from backend.core import dashboard_communication_search as search_module
    from backend.core.dashboard_communication_search import (
        CommunicationSearchBudgetExhausted,
        build_search_predicate,
        search_dashboard_communications,
    )
except ModuleNotFoundError:  # Support running pytest from inside backend/.
    from core import dashboard_communication_search as search_module
    from core.dashboard_communication_search import (
        CommunicationSearchBudgetExhausted,
        build_search_predicate,
        search_dashboard_communications,
    )


_VECTOR_DIM = 4
_OWNER = "owner-ada@example.invalid"
_APP = "email"
_TAG = "project-zephyr"


def _schema() -> pa.Schema:
    return pa.schema(
        [
            pa.field("id", pa.string(), nullable=False),
            pa.field("content", pa.string(), nullable=False),
            pa.field("sender", pa.string(), nullable=False),
            pa.field("timestamp", pa.string(), nullable=False),
            pa.field("app_type", pa.string(), nullable=False),
            pa.field("subject", pa.string(), nullable=False),
            pa.field("tags", pa.list_(pa.string()), nullable=False),
            pa.field("metadata", pa.string(), nullable=False),
            pa.field(
                "vector",
                pa.list_(pa.float32(), _VECTOR_DIM),
                nullable=True,
            ),
        ]
    )


def _row(
    row_id: str,
    *,
    owner: str = _OWNER,
    content: str,
    app_type: str = _APP,
    tags: list[str] | None = None,
    metadata: str | None = None,
    subject: str = "Fictional project update",
    sender: str = "narrator@example.invalid",
    vector: list[float] | None = None,
) -> dict[str, Any]:
    if tags is None:
        tags = [_TAG]
    if metadata is None:
        metadata = json.dumps(
            {"user_id": owner, "source": "fictional-test-fixture"}
        )
    if vector is None:
        vector = [0.1, 0.2, 0.3, 0.4]
    return {
        "id": row_id,
        "content": content,
        "sender": sender,
        "timestamp": "2026-01-02T03:04:05Z",
        "app_type": app_type,
        "subject": subject,
        "tags": tags,
        "metadata": metadata,
        "vector": vector,
    }


def _create_table(
    tmp_path: Path, rows: list[dict[str, Any]], name: str = "communications"
):
    db = lancedb.connect(str(tmp_path / "lancedb"))
    arrow_table = pa.Table.from_pylist(rows, schema=_schema())
    table = db.create_table(name, data=arrow_table, mode="overwrite")
    table.create_fts_index("content", replace=True)
    return table


def test_owner_tag_and_app_prefilter_precedes_limit_with_many_foreign_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(search_module, "DEFAULT_WORK_BUDGET", 4)
    rows: list[dict[str, Any]] = [
        _row("valid-1", content="zephyr launch notes for the fictional team"),
        _row("valid-2", content="zephyr follow up for the fictional team"),
    ]

    # More than the entire work budget, with a higher term frequency so an
    # unfiltered top-k FTS query would strongly prefer these rows.
    for index in range(12):
        rows.append(
            _row(
                f"foreign-owner-{index}",
                owner=f"foreign-owner-{index}@example.invalid",
                content="zephyr zephyr zephyr zephyr",
                subject=f"Foreign {index}",
            )
        )
        rows.append(
            _row(
                f"wrong-tag-{index}",
                owner=_OWNER,
                content="zephyr zephyr zephyr zephyr",
                tags=["different-tag"],
                subject=f"Wrong tag {index}",
            )
        )
        rows.append(
            _row(
                f"wrong-app-{index}",
                owner=_OWNER,
                content="zephyr zephyr zephyr zephyr",
                app_type="chat",
                subject=f"Wrong app {index}",
            )
        )

    table = _create_table(tmp_path, rows)
    results = search_dashboard_communications(
        table,
        owner_user_id=_OWNER,
        query="zephyr",
        limit=2,
        app_type=_APP,
        tag=_TAG,
    )

    assert isinstance(results, list)
    assert {row["id"] for row in results} == {"valid-1", "valid-2"}

    for row in results:
        assert row["app_type"] == _APP
        assert _TAG in row["tags"]
        assert "zephyr" in row["content"]
        assert "vector" not in row
        assert "metadata" not in row


def test_unstamped_and_malformed_entries_are_never_returned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(search_module, "DEFAULT_WORK_BUDGET", 8)
    rows = [
        _row("valid-stamped", content="zephyr valid stamped row"),
        # Coarse regex finds the first user_id, but json.loads keeps the last.
        _row(
            "duplicate-key-owner",
            content="zephyr duplicate key row",
            metadata=(
                '{"user_id": "owner-ada@example.invalid", '
                '"user_id": "foreign-owner@example.invalid"}'
            ),
        ),
        _row(
            "invalid-json",
            content="zephyr invalid json row",
            metadata='{"user_id": "owner-ada@example.invalid", oops',
        ),
        _row(
            "unstamped",
            content="zephyr unstamped row",
            metadata='{"thread": "fictional-without-owner"}',
        ),
        _row(
            "numeric-owner",
            content="zephyr numeric owner row",
            metadata='{"user_id": 42}',
        ),
        _row("", content="zephyr missing id row"),
    ]

    table = _create_table(tmp_path, rows)
    results = search_dashboard_communications(
        table,
        owner_user_id=_OWNER,
        query="zephyr",
        limit=5,
        app_type=_APP,
        tag=_TAG,
    )

    assert [row["id"] for row in results] == ["valid-stamped"]
    returned_ids = {row["id"] for row in results}
    for bad_id in (
        "duplicate-key-owner",
        "invalid-json",
        "unstamped",
        "numeric-owner",
        "",
    ):
        assert bad_id not in returned_ids


def test_false_positive_candidates_exhausting_budget_return_typed_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    budget = 3
    monkeypatch.setattr(search_module, "DEFAULT_WORK_BUDGET", budget)
    rows = [
        _row(
            "only-valid",
            content="zephyr",
        )
    ]
    # Every row below matches the coarse owner regex and the app/tag filters but
    # fails the exact decoded owner check because JSON keeps the last key.
    for index in range(6):
        rows.append(
            _row(
                f"false-positive-{index}",
                content="zephyr zephyr zephyr zephyr",
                metadata=(
                    '{"user_id": "owner-ada@example.invalid", '
                    f'"user_id": "other-owner-{index}@example.invalid"}}'
                ),
            )
        )

    table = _create_table(tmp_path, rows)
    with pytest.raises(CommunicationSearchBudgetExhausted) as exc_info:
        search_dashboard_communications(
            table,
            owner_user_id=_OWNER,
            query="zephyr",
            limit=2,
            app_type=_APP,
            tag=_TAG,
        )

    error = exc_info.value
    assert isinstance(error, Exception)
    assert error.error == "work_budget_exhausted"
    assert error.budget == budget
    assert error.requested_limit == 2
    assert error.verified <= 1
    assert error.scanned <= budget


def test_predicate_and_query_values_are_validated_and_escaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(search_module, "DEFAULT_WORK_BUDGET", 4)
    owner = "owner.o'connor+one@example.invalid"
    app_type = "mail'client"
    tag = "team'alpha"
    predicate = build_search_predicate(owner, app_type=app_type, tag=tag)

    assert "regexp_like(metadata," in predicate
    assert "app_type = 'mail''client'" in predicate
    assert "array_has_any(tags, ['team''alpha'])" in predicate
    assert "''" in predicate
    assert "owner\\.o''connor\\+one@example\\.invalid" in predicate

    rows = [
        _row(
            "escaped-valid",
            owner=owner,
            content="zephyr escaped values",
            app_type=app_type,
            tags=[tag],
        ),
        _row(
            "escaped-foreign",
            owner="foreign.owner@example.invalid",
            content="zephyr zephyr zephyr",
            app_type=app_type,
            tags=[tag],
        ),
        _row(
            "escaped-wrong-tag",
            owner=owner,
            content="zephyr zephyr zephyr",
            app_type=app_type,
            tags=["teamXalpha"],
        ),
    ]

    table = _create_table(tmp_path, rows)
    results = search_dashboard_communications(
        table,
        owner_user_id=owner,
        query="zephyr",
        limit=1,
        app_type=app_type,
        tag=tag,
    )

    assert [row["id"] for row in results] == ["escaped-valid"]


def test_invalid_parameters_are_rejected() -> None:
    class _UnusedTable:
        def search(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("table must not be queried for invalid input")

    table = _UnusedTable()
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id="", query="zephyr", limit=1,
            app_type=None, tag=None,
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="   ", limit=1,
            app_type=None, tag=None,
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=0,
            app_type=None, tag=None,
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=101,
            app_type=None, tag=None,
        )
    with pytest.raises(TypeError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=True,
            app_type=None, tag=None,
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=1,
            app_type="", tag=None,
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=1,
            app_type=None, tag="",
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=1,
            app_type=None, tag=None, vector=[],
        )
    with pytest.raises(ValueError):
        search_dashboard_communications(
            table, owner_user_id=_OWNER, query="zephyr", limit=1,
            app_type=None, tag=None,
            vector=[1.0, float("nan")],
        )


def test_both_independent_legs_return_verified_row_with_result_cap_one(
    tmp_path: Path,
) -> None:
    rows = [
        _row(
            "owned-target",
            content="zephyr planning note",
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
        _row(
            "foreign-owner",
            owner="foreign-owner@example.invalid",
            content="zephyr zephyr zephyr",
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
        _row(
            "wrong-tag",
            content="zephyr zephyr zephyr",
            tags=["different-tag"],
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
        _row(
            "wrong-app",
            content="zephyr zephyr zephyr",
            app_type="chat",
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
    ]
    table = _create_table(tmp_path, rows)
    predicate = build_search_predicate(_OWNER, app_type=_APP, tag=_TAG)
    query_vector = [1.0, 0.0, 0.0, 0.0]

    fts_rows = (
        table.search("zephyr", query_type="fts")
        .where(predicate, prefilter=True)
        .limit(1)
        .to_list()
    )
    vector_rows = (
        table.search(query_vector, query_type="vector")
        .where(predicate, prefilter=True)
        .limit(1)
        .to_list()
    )
    assert [row["id"] for row in fts_rows] == ["owned-target"]
    assert [row["id"] for row in vector_rows] == ["owned-target"]

    results = search_dashboard_communications(
        table,
        owner_user_id=_OWNER,
        query="zephyr",
        limit=1,
        app_type=_APP,
        tag=_TAG,
        vector=query_vector,
    )

    assert [row["id"] for row in results] == ["owned-target"]
    assert "metadata" not in results[0]


def test_vector_only_relevant_record_can_appear_in_merged_results(
    tmp_path: Path,
) -> None:
    rows = [
        _row(
            "fts-only",
            content="zephyr launch memo",
            vector=[0.0, 0.0, 0.0, 1.0],
        ),
        _row(
            "vector-only",
            content="quarterly budget review",
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
    ]
    table = _create_table(tmp_path, rows)

    results = search_dashboard_communications(
        table,
        owner_user_id=_OWNER,
        query="zephyr",
        limit=2,
        app_type=_APP,
        tag=_TAG,
        vector=[1.0, 0.0, 0.0, 0.0],
    )

    assert [row["id"] for row in results] == ["fts-only", "vector-only"]
    assert all("metadata" not in row for row in results)
