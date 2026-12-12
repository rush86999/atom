from core.dataset_aggregation import aggregate_selected_rows


def test_malformed_comma_grouping_is_a_named_gap():
    records = [
        {"__sheet_row": 2, "id": "A", "quantity": "1,2,3",
         "price": "10", "currency": "USD"},
        {"__sheet_row": 3, "id": "B", "quantity": "12,50",
         "price": "10", "currency": "USD"},
    ]
    result = aggregate_selected_rows(
        records,
        ["__sheet_row", "id", "quantity", "price", "currency"],
        {
            "identity_column": "id",
            "quantity_column": "quantity",
            "price_column": "price",
            "currency_column": "currency",
        },
        sheet="Sheet1",
        file_name="book.xlsx",
        version="v1",
    )

    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["known_count"] == 0
    assert result["rows"] == []
    assert result["subtotals"] == {}
    assert {(gap["row"], gap["missing"]) for gap in result["gaps"]} == {
        (2, "quantity"),
        (3, "quantity"),
    }
    for gap in result["gaps"]:
        assert gap["cell"]
        assert gap["cell"].endswith(str(gap["row"]))


def test_bad_price_and_quantity_are_named_gaps():
    records = [
        {"__sheet_row": 2, "id": "A", "quantity": "not-a-number",
         "price": "10", "currency": "USD"},
        {"__sheet_row": 3, "id": "B", "quantity": "2",
         "price": "bad-price", "currency": "USD"},
    ]
    result = aggregate_selected_rows(
        records,
        ["__sheet_row", "id", "quantity", "price", "currency"],
        {
            "identity_column": "id",
            "quantity_column": "quantity",
            "price_column": "price",
            "currency_column": "currency",
        },
        sheet="Sheet1",
        file_name="book.xlsx",
        version="v1",
    )

    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["known_count"] == 0
    assert result["subtotals"] == {}
    assert {(gap["row"], gap["missing"]) for gap in result["gaps"]} == {
        (2, "quantity"),
        (3, "price"),
    }
    for gap in result["gaps"]:
        assert gap["cell"]
        assert gap["cell"].endswith(str(gap["row"]))


def test_valid_grouped_negative_decimal_with_row_cell_evidence():
    records = [
        {"__sheet_row": 2, "id": "A", "quantity": "-1,234.50",
         "price": "2", "currency": "usd"},
    ]
    result = aggregate_selected_rows(
        records,
        ["__sheet_row", "id", "quantity", "price", "currency"],
        {
            "identity_column": "id",
            "quantity_column": "quantity",
            "price_column": "price",
            "currency_column": "currency",
        },
        sheet="Sheet1",
        file_name="book.xlsx",
        version="v1",
    )

    assert result["status"] == "complete"
    assert result["complete"] is True
    assert result["gaps"] == []
    assert result["known_count"] == 1
    assert result["subtotals"]["USD"] == {
        "rows": 1,
        "quantity": "-1234.50",
        "value": "-2469.00",
    }
    row = result["rows"][0]
    assert row["quantity"] == "-1234.50"
    assert row["value"] == "-2469.00"
    assert row["quantity_cell"].endswith("2")
    assert row["price_cell"].endswith("2")
    assert row["quantity_cell"] != row["price_cell"]


def test_zero_is_a_valid_amount_not_a_gap():
    records = [
        {"__sheet_row": 2, "id": "A", "quantity": "0",
         "price": "10.00", "currency": "USD"},
    ]
    result = aggregate_selected_rows(
        records,
        ["__sheet_row", "id", "quantity", "price", "currency"],
        {
            "identity_column": "id",
            "quantity_column": "quantity",
            "price_column": "price",
            "currency_column": "currency",
        },
        sheet="Sheet1",
        file_name="book.xlsx",
        version="v1",
    )

    assert result["status"] == "complete"
    assert result["gaps"] == []
    assert result["known_count"] == 1
    assert result["rows"][0]["value"] == "0.00"
    assert result["subtotals"]["USD"] == {
        "rows": 1,
        "quantity": "0",
        "value": "0.00",
    }


def test_count_is_unaffected_by_malformed_numeric_cells():
    records = [
        {"__sheet_row": 2, "id": "A", "quantity": "1,2,3",
         "price": "bad-price", "currency": "USD"},
        {"__sheet_row": 3, "id": "B", "quantity": "12,50",
         "price": "bad-price", "currency": "USD"},
    ]
    result = aggregate_selected_rows(
        records,
        ["__sheet_row", "id", "quantity", "price", "currency"],
        {
            "identity_column": "id",
            "quantity_column": "quantity",
            "price_column": "price",
            "currency_column": "currency",
        },
        sheet="Sheet1",
        file_name="book.xlsx",
        version="v1",
        operation="count",
    )

    assert result["status"] == "complete"
    assert result["complete"] is True
    assert result["selected_count"] == 2
    assert result["known_count"] == 2
    assert result["gaps"] == []
    assert result["subtotals"]["USD"] == {"rows": 2, "value": "2.00"}
    assert [row["value"] for row in result["rows"]] == ["1", "1"]


def test_malformed_measure_is_not_summed():
    from core.dataset_aggregation import aggregate_selected_rows

    result = aggregate_selected_rows(
        [
            {"__sheet_row": 2, "Ref": "A", "Reading": "1,2,3"},
            {"__sheet_row": 3, "Ref": "B", "Reading": "4"},
        ],
        ["Ref", "Reading"],
        {"identity_column": "Ref"},
        sheet="Data",
        file_name="data.csv",
        version="v1",
        operation="sum",
        value_column="Reading",
    )

    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["known_count"] == 1
    assert result["gaps"][0]["cell"] == "B2"
    assert result["subtotals"]["(unstated)"]["value"] == "4.00"


def test_reading_without_currency_keeps_gap_and_neutral_subtotal():
    from core.dataset_aggregation import aggregate_selected_rows

    result = aggregate_selected_rows(
        [
            {"__sheet_row": 2, "Ref": "A", "Reading": "1,2,3"},
            {"__sheet_row": 3, "Ref": "B", "Reading": "4"},
        ],
        ["Ref", "Reading"],
        {"identity_column": "Ref"},
        sheet="Data",
        file_name="data.csv",
        version="v1",
        operation="sum",
        value_column="Reading",
    )

    assert result["status"] == "partial"
    assert result["gaps"][0]["cell"] == "B2"
    assert "| Currency |" not in result["block"]
    assert "| Rows | Value |" in result["block"]
    assert "Known subtotal (complete rows only): 4.00" in result["block"]
    assert "(unstated)" not in result["block"]


def test_explicit_currency_column_keeps_currency_table_for_usd_and_blank():
    from core.dataset_aggregation import aggregate_selected_rows

    for currency, label in (("USD", "USD"), ("", "(unstated)")):
        result = aggregate_selected_rows(
            [
                {"__sheet_row": 2, "Ref": "A", "Reading": "4",
                 "Currency": currency},
            ],
            ["Ref", "Reading", "Currency"],
            {"identity_column": "Ref", "currency_column": "Currency"},
            sheet="Data",
            file_name="data.csv",
            version="v1",
            operation="sum",
            value_column="Reading",
        )

        assert "| Currency | Rows | Value |" in result["block"]
        assert f"| {label} | 1 | 4.00 |" in result["block"]
