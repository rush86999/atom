from core.employee_adaptation import _wait_choice_missing


def row(operation, status, roles):
    [row] = _wait_choice_missing(
        {
            "missing_prerequisites": [
                {
                    "operation": operation,
                    "status": status,
                    "missing": roles,
                }
            ]
        }
    )
    return row


def test_receiving_binds_quantity():
    contract = row("invoice_reconciliation", "missing", ["receiving"])["wait_contract"]
    assert contract == {"fact": "receiving", "expected_answer_type": "quantity"}


def test_not_bound():
    cases = [
        ("quote_calculation", "missing", ["receiving"]),
        ("invoice_reconciliation", "missing", ["invoice"]),
        ("invoice_reconciliation", "ambiguous", ["receiving"]),
        ("invoice_reconciliation", "missing", ["receiving", "invoice"]),
    ]
    assert all("wait_contract" not in row(*c) for c in cases)
