import pytest

from tests.test_assignment_routes import (
    _scotch_catalog,
    _teaching_agent,
    route_env,
)


_SOURCE = {
    "kind": "workbook",
    "dataset_name": "scotch_parts_price_list",
    "sheet": "US$ SCOTCH PARTS",
}

def _prepare_assignment(route_env, tmp_path, monkeypatch):
    _scotch_catalog(route_env, tmp_path, monkeypatch)
    return _teaching_agent(route_env, "Totals", "Arial", "totals")


def _post_assignment(
        route_env, agent_id, index, idempotency_key):
    body = {
        "objective": "Report the order total",
        "agent_id": agent_id,
        "calculation": {
            "aggregate": {"operation": "sum", "value_column": "Total"},
            "source_index": index,
        },
        "deliverables": [{"kind": "document", "description": "Order total"}],
    }
    return route_env["client"].post(
        "/api/assignments",
        json=dict(
            body,
            sources=[_SOURCE],
            idempotency_key=idempotency_key,
        ),
    )


@pytest.mark.parametrize(
    "index",
    [
        pytest.param(0, id="int-zero"),
        pytest.param("0", id="string-zero"),
    ],
)
def test_accepts_source_index(
        route_env, tmp_path, monkeypatch, request, index):
    agent_id = _prepare_assignment(route_env, tmp_path, monkeypatch)
    response = _post_assignment(
        route_env, agent_id, index, request.node.name)
    assert 200 <= response.status_code < 300, (
        request.node.name, response.status_code, response.text[:160])


@pytest.mark.parametrize(
    "index",
    [
        pytest.param(-1, id="negative-int"),
        pytest.param(False, id="false"),
        pytest.param(True, id="true"),
        pytest.param(0.0, id="float-zero"),
        pytest.param(0.8, id="float-fraction"),
        pytest.param([], id="empty-list"),
        pytest.param({}, id="empty-dict"),
        pytest.param("", id="empty-string"),
        pytest.param("bogus", id="non-numeric-string"),
        pytest.param("0.0", id="decimal-string"),
        pytest.param("-1", id="negative-string"),
        pytest.param("+0", id="plus-sign-string"),
        pytest.param(" 0", id="leading-space-string"),
        pytest.param("0 ", id="trailing-space-string"),
        pytest.param("9" * 5000, id="overlong-digit-string"),
    ],
)
def test_rejects_malformed_source_index(
        route_env, tmp_path, monkeypatch, request, index):
    agent_id = _prepare_assignment(route_env, tmp_path, monkeypatch)
    response = _post_assignment(
        route_env, agent_id, index, request.node.name)
    assert response.status_code == 422, (
        request.node.name, response.status_code, response.text[:160])
    assert "source_index" in response.text, response.text[:160]


@pytest.mark.parametrize(
    "index",
    [
        pytest.param(1, id="int-one"),
        pytest.param("1", id="string-one"),
        pytest.param(99, id="int-ninety-nine"),
        pytest.param("99", id="string-ninety-nine"),
    ],
)
def test_rejects_out_of_range_source_index(
        route_env, tmp_path, monkeypatch, request, index):
    agent_id = _prepare_assignment(route_env, tmp_path, monkeypatch)
    response = _post_assignment(
        route_env, agent_id, index, request.node.name)
    assert response.status_code == 422, (
        request.node.name, response.status_code, response.text[:160])
    assert "not in the accepted source scope" in response.text, (
        response.text[:160])
