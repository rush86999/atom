import json

import docx

from core.assignment_plan import assignment_projection
from api.agent_maturity_routes import router as edit
from api.agent_onboarding_routes import router as teach
from tests.test_assignment_routes import _teaching_agent, route_env


def _read_docx(path):
    document = docx.Document(str(path))
    chunks = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                chunks.append(cell.text)
    return "\n".join(chunks)


def _quote_result(*, receipt_extra=None, result_extra=None, **overrides):
    receipt = {
        "currency": "CAD",
        "scale": 2,
        "subtotal": "475.00",
        "freight": "25.00",
        "tax": {"basis": "rate", "rate": "0.13", "amount": "65.00"},
        "total": "565.00",
    }
    result = {
        "measure": "quote_total",
        "operation": "line_items",
        "currency": "CAD",
        "unit": "CAD",
        "value": "565.00",
        "values": [{"currency": "CAD", "value": "565.00"}],
        "evidence": [{
            "kind": "calculation_receipt",
            "currency": "CAD",
            "total": "565.00",
        }],
        "calculation_receipt": receipt,
    }
    receipt.update(receipt_extra or {})
    result.update(result_extra or {})
    result.update(overrides)
    return result


def _step(step_id="calculate", *, result=None, status="applied",
          adapter="quote.calculate", **extra):
    return {
        "step_id": step_id,
        "title": "Calculate quote",
        "operation_type": "calculate",
        "adapter": adapter,
        "status": status,
        "required": True,
        "effect": "local",
        "depends_on": [],
        "result": result,
        **extra,
    }


def _steps(*steps):
    return assignment_projection({
        "assignment_id": "asg-test",
        "objective": "Prepare a quote",
        "status": "completed",
        "steps": list(steps),
    })["steps"]


def test_route_projects_quote_review_lines(route_env, tmp_path):
    e = route_env
    c = e["client"]
    c.app.include_router(teach)
    c.app.include_router(edit)
    agent = _teaching_agent(e, "Synthetic", "Arial", "pricing")
    policy = dict(
        id="qa", revision=1, method="credit_card", currency="CAD",
        allowed_categories=["parts"], fee_from="1000", max_total="3000",
        fee_rate="0.024")
    spec = {"payment_policies": {"credit_card": policy}}
    r = c.post(
        "/api/agents/" + agent + "/teach",
        json=dict(
            lesson="Offer card payment on eligible parts",
            applies_to=["document"], format_spec=spec,
            context={"audience": "pricing"}))
    assert r.status_code == 200, r.text[:600]
    src = tmp_path / "parts.docx"
    d = docx.Document()
    d.add_paragraph(
        "Synthetic CAD 120/hour for 2.5 hours plus CAD 175 for item S and "
        "freight 25. Tax all at 13%.")
    d.save(src)

    e["db"].expire_all()
    resp = c.post(
        "/api/assignments",
        json=dict(
            agent_id=agent,
            objective="Prepare a repair quote",
            sources=[dict(kind="document", path=str(src))],
            deliverables=[dict(kind="document", description="Quote")],
            task_context=dict(audience="pricing"),
            calculation=dict(
                line_items=[
                    dict(
                        item_id="S", category="parts", unit="each",
                        pack_size="1", unit_price="175", quantity="1",
                        price_basis="list", currency="CAD"),
                    dict(
                        item_id="LAB", category="service", unit="hour",
                        pack_size="1", unit_price="120", quantity="2.5",
                        price_basis="rate", currency="CAD"),
                ],
                currency="CAD",
                tax=dict(basis="rate", rate="0.13", freight_taxable=True),
                freight="25")))
    assert resp.status_code == 200, resp.text[:550]
    payload = resp.json()
    run_id = payload["run_id"]
    assert payload["assignment"]["assignment"]["status"] == "completed"

    e["db"].expire_all()
    got = c.get("/api/assignments/" + run_id)
    assert got.status_code == 200, got.text[:600]
    body = got.json()
    view = body.get("assignment", body) if isinstance(body, dict) else body
    if isinstance(view, dict) and "steps" not in view:
        if isinstance(view.get("assignment"), dict):
            view = view["assignment"]
    assert isinstance(view, dict) and isinstance(view.get("steps"), list)
    calculate = next(
        step for step in view["steps"] if step["step_id"] == "calculate")
    lines = calculate.get("quote_review_lines")
    assert isinstance(lines, list) and lines
    assert all(isinstance(line, str) and line.strip() for line in lines)
    text = "\n".join(lines)
    assert "565.00" in text
    assert "3.25 CAD tax on 25.00 CAD freight" in text
    assert "Optional payment method Credit card: unavailable, use another method." in lines
    assert "Freight excluded" not in text

    stored = e["lifecycle"].get_assignment(run_id)
    path = next(
        item["artifact_path"] for item in stored["deliverables"]
        if item["kind"] == "document")
    word = _read_docx(path)
    assert "565.00" in word
    assert "3.25 CAD tax on 25.00 CAD freight" in word


def test_quote_review_lines_only_for_current_verified_quote_total():
    result = _quote_result()
    current = _steps(_step(result=result))[0]
    assert isinstance(current.get("quote_review_lines"), list)
    assert current["quote_review_lines"]

    excluded = [
        _step(result=result, status="failed"),
        _step(result=result, status="running"),
        _step(result=result, adapter="dataset.read"),
        _step(result=result, operation_type="read"),
        _step(result=_quote_result(measure="subtotal")),
        _step(result=_quote_result(measure=None)),
        _step(result=_quote_result(operation="summary")),
        _step(result=_quote_result(operation=None)),
        _step(result=_quote_result(result_extra={"value": ""})),
        _step(result=_quote_result(result_extra={"value": None})),
        _step(result=_quote_result(result_extra={"value": "1.00"})),
        _step(result=_quote_result(result_extra={"currency": "USD"})),
        _step(result=_quote_result(result_extra={"unit": "USD"})),
        _step(result=_quote_result(result_extra={"unit": ""})),
        _step(result=_quote_result(receipt_extra={"subtotal": "474.00"})),
        _step(result=_quote_result(receipt_extra={"currency": "USD"})),
        _step(result=_quote_result(receipt_extra={"gross_margin": None})),
        _step(result=_quote_result(receipt_extra={"selling_subtotal": None})),
        _step(result=_quote_result(receipt_extra={"landed_cost": None})),
        _step(result=None),
        _step(result="not-a-dict"),
        _step(result={"measure": "quote_total", "calculation_receipt": "bad"}),
    ]
    for step in excluded:
        assert "quote_review_lines" not in _steps(step)[0]

    old = {
        "step_id": "old",
        "status": "superseded",
        "required": False,
        "historical_source_replaced_by": "new",
        "depends_on": [],
    }
    historical = _steps(
        old, _step(result=_quote_result(), depends_on=["old"]))[1]
    assert historical.get("historical_result") is True
    assert "quote_review_lines" not in historical


def test_quote_review_lines_accept_stored_result_without_currency():
    result = _quote_result()
    result.pop("currency")
    assert result["unit"] == result["calculation_receipt"]["currency"]
    view = _steps(_step(result=result))[0]
    assert view.get("quote_review_lines")
    assert any("565.00" in line for line in view["quote_review_lines"])


def test_quote_review_lines_omit_secrets_and_malformed_helpers(monkeypatch):
    sentinel = "SECRET-SENTINEL-DO-NOT-LEAK"
    result = _quote_result(
        result_extra={"internal_note": sentinel},
        receipt_extra={"internal_note": sentinel})
    view = _steps(_step(result=result))[0]
    assert view.get("quote_review_lines")
    assert sentinel not in json.dumps(view)

    import core.assignment_executor as executor

    def boom(inputs, context):
        raise RuntimeError("bad receipt")

    monkeypatch.setattr(
        executor, "_document_quote_receipt_summaries", boom)
    view = _steps(_step(result=_quote_result()))[0]
    assert view["step_id"] == "calculate"
    assert "quote_review_lines" not in view

    for summaries in ([], [[], []], ["not-a-summary"], [["", "   "]]):
        monkeypatch.setattr(
            executor, "_document_quote_receipt_summaries",
            lambda inputs, context, value=summaries: value)
        view = _steps(_step(result=_quote_result()))[0]
        assert "quote_review_lines" not in view


def test_quote_review_lines_filter_blanks_and_bound_lines(monkeypatch):
    import core.assignment_executor as executor

    summary = [
        "", "Subtotal: 475.00 CAD", "   ", "Total: 565.00 CAD", "",
    ]
    summary.extend(f"Line {index}" for index in range(38))
    seen = {}

    def fake(inputs, context):
        seen["inputs"] = inputs
        seen["context"] = context
        return [summary]

    monkeypatch.setattr(
        executor, "_document_quote_receipt_summaries", fake)
    view = _steps(_step("calc-1", result=_quote_result()))[0]
    lines = view["quote_review_lines"]
    assert lines[:2] == ["Subtotal: 475.00 CAD", "Total: 565.00 CAD"]
    assert all(isinstance(line, str) and line.strip() for line in lines)
    assert len(lines) == 40
    assert seen["inputs"]["result_step_ids"] == ["calc-1"]
    assert list(seen["context"]["previous_results"]) == ["calc-1"]

    boundary = ["x" * 500]
    monkeypatch.setattr(
        executor, "_document_quote_receipt_summaries",
        lambda inputs, context: [boundary])
    assert _steps(_step(result=_quote_result()))[0][
        "quote_review_lines"] == boundary

    for bad in (
        ["ok", None],
        ["ok", 42],
        ["ok", "x" * 501],
        [f"Line {index}" for index in range(41)],
    ):
        monkeypatch.setattr(
            executor, "_document_quote_receipt_summaries",
            lambda inputs, context, value=[bad]: value)
        view = _steps(_step(result=_quote_result()))[0]
        assert "quote_review_lines" not in view
