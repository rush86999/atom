from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TESTING", "1")

from openpyxl import Workbook

from core.workbook_read_artifact import (
    _disambiguation_criteria,
    extract_field_requests,
    extract_targets,
    inspect_workbook_bytes,
    render_workbook_artifact,
)


def _workbook_bytes() -> bytes:
    workbook = Workbook()
    first = workbook.active
    first.title = "Machine A"
    first.append(["Model", "Factory Price", "Dealer Price"])
    first.append(["U-22", 100, 125])
    first.append(["GSL48-16", "=B2*1.1", "=C2*1.1"])
    second = workbook.create_sheet("Machine B")
    second.append(["Model", "List Price"])
    second.append(["SLE24-16", 200])
    third = workbook.create_sheet("Notes")
    third.append(["This sheet has no requested model"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_extract_targets_keeps_model_codes_whole():
    values = extract_targets(
        "find prices for U-22, GSL48-16, SLE24-16, 381 and 622 in 2019"
    )
    assert values == ["U-22", "GSL48-16", "SLE24-16", "381", "622"]


def test_extract_targets_keeps_comma_grouped_number_whole():
    """A thousands-grouped part number is one target, with its comma
    marker intact — never the '56'/'100' subgroups."""
    assert extract_targets("Part 56,100") == ["56,100"]


def test_extract_targets_grouped_scan_skips_prices_and_durations():
    """The shared value-position guard applies to the grouped alternative
    too: a comma-grouped price and a delivery window are values, not
    identities, while the real codes survive in input order."""
    text = "No. 381 $2,902.00 10–11 weeks; U-22 $1,777.00 609"
    assert extract_targets(text) == ["381", "U-22"]
    # The cents tail guard also rejects a grouped price with no symbol.
    assert extract_targets("list price 2,902.00") == []
    assert extract_targets("list price $2,902") == []


def test_extract_targets_grouped_scan_preserves_order_and_enumeration():
    """The single left-to-right scan keeps grouped tokens in place and
    leaves space-separated enumeration untouched."""
    assert extract_targets(
        "Part 56,100 then 381, U-22 and 622"
    ) == ["56,100", "381", "U-22", "622"]


def test_extract_targets_explicit_grouped_targets_stay_literal():
    assert extract_targets(
        "find the price", explicit=["U-22", "56,100"]
    ) == ["U-22", "56,100"]


def test_extract_targets_grouped_scan_keeps_grounded_names():
    """The grouped numeric alternative must not suppress the name lane."""
    assert extract_targets(
        "price for Manual Flanger and Part 56,100"
    ) == ["56,100", "Manual Flanger"]


def test_extract_targets_two_thousand_grouped_codes_are_one_token_each():
    """Scaling guard: 2,000 grouped codes are scanned linearly as whole
    tokens. The extractor's bounded 64-target return keeps the leading
    codes in order, with no subgroup ('100'/'000') leakage."""
    codes = [
        f"{100 + index // 1000},{index % 1000:03d}"
        for index in range(2000)
    ]
    assert extract_targets(" ".join(codes)) == codes[:64]


def test_extract_targets_drops_prose_adjectives_from_source_statements():
    """Live 2026-10-01 (replay-retry2-20260923): 'Consolidated Price List
    2019 excel file is the official price list updated by the team…' has
    no numeric targets, so the name lane's conditional identity filter
    let the adjective 'official' ride as the ONLY item — the workbook
    read then answered 'official — no match in this copy' and lost the
    conversation's whole machinery list. Name-lane output must be
    identity-shaped unconditionally: a digit, a hyphen, or a capitalized
    word. Lowercase prose is never an identifier."""
    msg = (
        "Consolidated Price List 2019 excel file is the official price "
        "list updated by the team. Other one likely has manual "
        "calculations so price can be verified. exchange rate changes "
        "every month with a 3 cent buffer for USD to CAD from factory "
        "pricing"
    )
    assert extract_targets(msg, [msg]) == []


def test_extract_targets_keeps_name_only_entities_without_numbers():
    """The unconditional identity rule must not over-drop: 'Manual
    Flanger' (capitalized) and 'PEXTO' (brand word) still ride when no
    numeric code exists in the ask."""
    assert extract_targets(
        "what is the price for the Manual Flanger"
    ) == ["Manual Flanger"]
    assert extract_targets(
        "find the price for the PEXTO shearmaker"
    ) == ["PEXTO"]


def test_filename_colon_does_not_become_an_attribute_constraint():
    criteria = _disambiguation_criteria(
        "find values in catalog.xlsx: A-1, B-2",
        [],
        None,
    )
    assert criteria == {}


def test_artifact_has_one_outcome_per_target_and_cell_provenance():
    artifact = inspect_workbook_bytes(
        _workbook_bytes(),
        "Consolidated Price List 2019.xlsx",
        query="prices for U-22, GSL48-16, SLE24-16, 381 and 622",
        provider="zoho_workdrive",
        resource_id="file-1",
        source_metadata={"team_id": "team-1", "modified_at": "2026-01-01"},
    )
    assert artifact["resource_id"] == "file-1"
    assert artifact["all_sheets_searched"] is True
    assert artifact["sheet_count"] == 3
    outcomes = artifact["coverage"]["outcomes"]
    assert [item["target"] for item in outcomes] == [
        "U-22", "GSL48-16", "SLE24-16", "381", "622"
    ]
    assert [item["status"] for item in outcomes] == [
        "found", "found", "found", "absent", "absent"
    ]
    first = outcomes[0]["evidence"][0]
    assert first["sheet"] == "Machine A"
    assert first["cell"] == "A2"
    assert first["prices"][0]["cell"] == "B2"
    assert first["prices"][0]["price_basis"] == "Factory Price"
    assert artifact["coverage"]["complete"] is True
    assert artifact["sha256"]
    rendered = render_workbook_artifact(artifact)
    assert "Machine A!A2" in rendered
    assert "TARGET 381: ABSENT" in rendered


def test_attribute_constraints_disambiguate_numeric_candidates():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "RoperWhitney"
    sheet.append(["MODEL NO.", "DESCRIPTION", "U.S. LIST", "CANADIAN COST"])
    sheet.append(["381", "Roll bending machine", 245, 260])
    other = workbook.create_sheet("BurrKing")
    other.append(["MODEL NO.", "DESCRIPTION", "FACTORY"])
    other.append(["381", "Other machine", 999])
    buffer = io.BytesIO()
    workbook.save(buffer)

    artifact = inspect_workbook_bytes(
        buffer.getvalue(),
        "prices.xlsx",
        query="No. 381",
        disambiguation={
            "attributes": {
                "manufacturer": "RoperWhitney",
                "category": "roll bending",
            },
        },
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["sheet"] == "RoperWhitney"
    assert outcome["evidence"][0]["prices"][0]["price_basis"] == "U.S. LIST"
    assert outcome["evidence"][0]["prices"][0]["currency"] == "unspecified"


def test_generic_attribute_constraints_are_schema_neutral():
    workbook = Workbook()
    first = workbook.active
    first.title = "North"
    first.append(["Code", "Category", "Description", "Amount"])
    first.append(["X-1", "alpha", "north", 10])
    second = workbook.create_sheet("South")
    second.append(["Code", "Category", "Description", "Amount"])
    second.append(["X-1", "beta", "alpha", 20])
    buffer = io.BytesIO()
    workbook.save(buffer)

    artifact = inspect_workbook_bytes(
        buffer.getvalue(),
        "catalog.xlsx",
        query="find X-1; category: alpha",
        disambiguation={"attributes": {"region": "north"}},
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["sheet"] == "North"


def test_numeric_price_collision_is_not_a_product_candidate():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Prices"
    sheet.append(["MODEL", "PRICE"])
    sheet.append(["OTHER", 381])
    buffer = io.BytesIO()
    workbook.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "prices.xlsx", query="price for 381"
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "absent"
    assert "numeric coincidence" in outcome["note"]


    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Model", "Price"])
    sheet.append(["U-22", 1])
    second = workbook.create_sheet("Other")
    second.append(["Model", "Price"])
    second.append(["U-22", 2])
    buffer = io.BytesIO()
    workbook.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "prices.xlsx", query="price for U-22"
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous"
    assert len(outcome["evidence"]) == 2


def _bytes_for_sheet(headers, rows, sheet_name="Data"):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_requested_fields_keep_multiple_fields_and_units():
    artifact = inspect_workbook_bytes(
        _bytes_for_sheet(
            ["SKU", "Weight kg", "Weight lb", "Lead Time days"],
            [["A-1", 12, 26.5, 8]],
        ),
        "specs.xlsx",
        query="weight and lead time for A-1",
        requested_fields=extract_field_requests(["weight and lead time"]),
    )
    evidence = artifact["coverage"]["outcomes"][0]["evidence"][0]
    assert evidence["field_selection"]["selected_columns"] == [
        "Weight kg", "Weight lb", "Lead Time days"
    ]
    assert evidence["field_selection"]["ambiguous"] is False
    assert [item["unit"] for item in evidence["values"]] == ["kg", "lb", "days"]


def test_field_requests_accept_plain_plurals():
    """Quote asks say "prices", "costs", "dates" — the singular-only
    rule left those contracts empty (live A-series: requested_fields
    [] and row reads that bound nothing)."""
    assert extract_field_requests(
        ["What are the approved prices for rows 1 through 5?"]) == ["price"]
    assert extract_field_requests(
        ["Compare vendor costs against the draft"]) == ["price"]
    assert extract_field_requests(
        ["Confirm the delivery dates"]) == ["date", "lead_time"]
    assert extract_field_requests(
        ["What are the approved prices and delivery times?"]) == [
            "price", "lead_time"]


def test_field_requests_plural_verbs_do_not_fabricate_price():
    """"lists the rows" / "amounts to" are listing verbs, not price
    asks — plural matching stays off for verb-prone aliases."""
    assert extract_field_requests(["List the rows of the quote draft"]) \
        == ["price"]  # singular 'list' alias: pre-existing, unchanged
    assert extract_field_requests(
        ["Show me the lists"]) == []
    assert extract_field_requests(
        ["What amounts to the total on this order?"]) == []


def test_duplicate_value_labels_are_reported_as_ambiguous():
    artifact = inspect_workbook_bytes(
        _bytes_for_sheet(["SKU", "Price", "Price"], [["A-1", 10, 12]]),
        "prices.xlsx",
        query="price for A-1",
        requested_fields=extract_field_requests(["price"]),
    )
    evidence = artifact["coverage"]["outcomes"][0]["evidence"][0]
    assert evidence["field_selection"]["ambiguous"] is True
    assert evidence["field_selection"]["duplicate_labels"] == ["price"]
    assert [item["value"] for item in evidence["values"]] == ["10", "12"]


def test_multi_row_headers_are_combined_for_field_selection():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Inventory", "Commercial", None])
    sheet.append(["Item", "Quantity", "Weight kg"])
    sheet.append(["A-1", 12, 4.5])
    buffer = io.BytesIO()
    workbook.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(),
        "inventory.xlsx",
        query="quantity and weight for A-1",
        requested_fields=extract_field_requests(["quantity and weight"]),
    )
    evidence = artifact["coverage"]["outcomes"][0]["evidence"][0]
    assert artifact["sheets"][0]["header_rows"] == [1, 2]
    assert evidence["field_selection"]["selected_columns"] == [
        "Commercial Quantity", "Weight kg"
    ]


def test_natural_language_organization_disambiguates_same_model():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Model", "Organization", "Description"])
    sheet.append(["381", "Acme", "first"])
    sheet.append(["381", "Other", "second"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(),
        "catalog.xlsx",
        query="Find Acme's model 381",
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["disambiguation"]["organization"] == ["Acme"]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["row_context"][1]["value"] == "Acme"


def test_sheet_name_does_not_override_conflicting_row_attribute():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Acme"
    sheet.append(["Model", "Organization"])
    sheet.append(["381", "Zeta"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(),
        "catalog.xlsx",
        query="find model 381 in Acme.xlsx",
        targets=["381"],
        attributes=["acme"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "absent"
    assert outcome["evidence"] == []


def test_dataset_sheet_name_does_not_override_conflicting_row_attribute(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "parts.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Model": ["381"],
        "Organization": ["Zeta"],
    }).to_parquet(path)
    entry = {
        "entity_name": "Acme",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "catalog.xlsx",
        query="find model 381 in Acme.xlsx",
        targets=["381"],
        attributes=["acme"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "absent"
    assert outcome["evidence"] == []


def test_headerless_sheet_code_match_is_a_designation(tmp_path):
    """A letter-bearing code in a headerless sheet (positional c1..cn
    parquet columns) is a designation candidate: the entity must not come
    back 'absent' merely because the sheet carries no headers. A code with
    letters is an identifier wherever it appears — the same invariant the
    named-header path already enforces."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "headerless.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "c1": ["U-22"],
        "c2": [1777.0],
    }).to_parquet(path)
    entry = {
        "entity_name": "NoHeaders",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "catalog.xlsx",
        query="price for U-22",
        targets=["U-22"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["value"] == "U-22"


def test_headerless_sheet_bare_number_stays_coincidence(tmp_path):
    """A PURE-numeric match in a positional column is still not a
    designation: without a header, a bare number cannot be told apart
    from a value cell (the coincidence guard is unchanged)."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "headerless_numeric.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "c1": [381],
        "c2": [10.5],
    }).to_parquet(path)
    entry = {
        "entity_name": "NoHeaders",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "catalog.xlsx",
        query="price for 381",
        targets=["381"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "absent"
    assert "numeric coincidence" in outcome["note"]


def test_left_drop_alias_resolves_catalog_noun_phrase(tmp_path):
    """2026-09-25 review: the ask's 'TK Multi Wheel Gang Slitter' vs the
    catalog's 'TK Gang Slitter' — same machine, no shared substring. A
    multi-word target with ZERO exact hits retries contiguous right-tail
    aliases; the outcome records which alias matched."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "slitters.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Model": ["TK Gang Slitter"],
        "Price": [12838.0],
    }).to_parquet(path)
    entry = {
        "entity_name": "TinKnocker",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "catalog.xlsx",
        query="price for TK Multi Wheel Gang Slitter",
        targets=["TK Multi Wheel Gang Slitter"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["value"] == "TK Gang Slitter"
    assert outcome["matched_alias"] == "Gang Slitter"
    assert "matched via alias" in outcome["note"]


def test_direct_hit_never_uses_alias_lane(tmp_path):
    """When the exact target matches, alias hits must not widen the
    outcome (direct evidence outranks and suppresses the alias lane)."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "direct.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3],
        "Model": ["Multi Wheel Gang Slitter", "TK Gang Slitter"],
        "Price": [1.0, 2.0],
    }).to_parquet(path)
    entry = {
        "entity_name": "S",
        "parquet_path": str(path),
        "row_count": 2,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "catalog.xlsx",
        query="price for Multi Wheel Gang Slitter",
        targets=["Multi Wheel Gang Slitter"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["value"] == "Multi Wheel Gang Slitter"
    assert not outcome.get("matched_alias")


def test_numeric_target_gets_no_aliases(tmp_path):
    """A bare numeric identifier must stay exact-match only — '381' can
    never alias to a longer noun phrase."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "numeric.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Model": ["381 Tail Assembly"],
        "Price": [5.0],
    }).to_parquet(path)
    entry = {
        "entity_name": "S",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "catalog.xlsx",
        query="price for 381",
        targets=["381"],
    )
    # '381' IS a substring of '381 Tail Assembly' — exact lane matches it;
    # the assertion is that no ALIAS lane exists for the numeric target.
    outcome = artifact["coverage"]["outcomes"][0]
    assert not outcome.get("matched_alias")


def test_brand_constraint_from_objective_resolves_ambiguity(tmp_path):
    """2026-09-25 review round 4: the objective already names each item's
    manufacturer — apply that identity BEFORE reporting ambiguity (live:
    'No. 381' resolved to RoperWhitney!A88 once 'Roper Whitney' was
    applied). Uninformative constraints keep all candidates."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    rw = tmp_path / "roperwhitney.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3],
        "Model": ["381", "381"],
        "Price": [10.0, 11.0],
    }).to_parquet(rw)
    other = tmp_path / "otherco.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Model": ["381"],
        "Price": [99.0],
    }).to_parquet(other)
    entries = [
        {"entity_name": "RoperWhitney", "parquet_path": str(rw),
         "row_count": 2, "coverage": {"known": True, "truncated": False}},
        {"entity_name": "OtherCo", "parquet_path": str(other),
         "row_count": 1, "coverage": {"known": True, "truncated": False}},
    ]
    artifact = inspect_dataset_entries(
        entries,
        "catalog.xlsx",
        query="price for No. 381",
        context_texts=["Roper Whitney 36\" Manual Roll Bender, No. 381"],
        targets=["381"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    # The brand constraint removes OtherCo; the two RoperWhitney rows
    # remain (intra-brand multiplicity is honest ambiguity) — but the
    # surviving evidence is brand-constrained and the note says so.
    assert all(
        e.get("sheet") == "RoperWhitney"
        for e in outcome.get("evidence") or []
    )
    assert "identity constrained by 'Roper Whitney'" in (
        outcome.get("note") or "")


def test_row_identity_outranks_sheet_name(tmp_path):
    """2026-09-25 review round 5: an EXPLICIT conflicting row attribute
    must outrank the sheet name — the contract closed 2026-09-24 and
    reintroduced by sheet-first corroboration. A row in the
    'RoperWhitney'-named sheet whose Brand column says 'Other Co' is NOT
    corroborated by the 'Roper Whitney' constraint."""
    import pandas as pd

    from core.workbook_read_artifact import (
        _corroborates_brand, inspect_dataset_entries,
    )

    evidence_conflict = {
        "sheet": "RoperWhitney",
        "row_context": [
            {"field": "Brand", "value": "Other Co"},
            {"field": "Model", "value": "381"},
        ],
    }
    evidence_match = {
        "sheet": "RoperWhitney",
        "row_context": [
            {"field": "Brand", "value": "Roper Whitney"},
            {"field": "Model", "value": "381"},
        ],
    }
    phrases = ["Roper Whitney"]
    assert _corroborates_brand(evidence_conflict, phrases) is False
    assert _corroborates_brand(evidence_match, phrases) is True

    # End-to-end: the conflicting row drops out, the matching row wins.
    rw = tmp_path / "roperwhitney.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3],
        "Brand": ["Other Co", "Roper Whitney"],
        "Model": ["381", "381"],
        "Price": [10.0, 2421.0],
    }).to_parquet(rw)
    artifact = inspect_dataset_entries(
        [{"entity_name": "RoperWhitney", "parquet_path": str(rw),
          "row_count": 2, "coverage": {"known": True, "truncated": False}}],
        "catalog.xlsx",
        query="price for Roper Whitney No. 381",
        targets=["381"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["row"] == 3  # the Brand-matching row


def test_attribute_constraints_are_domain_independent(tmp_path):
    """2026-09-25 review round 5: NO machinery vocabulary may decide —
    a vendor-payments example (Acme Corp supplier code V-101) resolves
    through the same schema-driven mechanism."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    acme = tmp_path / "acmecorp.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Supplier Code": ["V-101"],
        "Payment Terms": ["Net 30"],
    }).to_parquet(acme)
    beta = tmp_path / "betallc.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Supplier Code": ["V-101"],
        "Payment Terms": ["Net 60"],
    }).to_parquet(beta)
    artifact = inspect_dataset_entries(
        [
            {"entity_name": "AcmeCorp", "parquet_path": str(acme),
             "row_count": 1, "coverage": {"known": True, "truncated": False}},
            {"entity_name": "BetaLLC", "parquet_path": str(beta),
             "row_count": 1, "coverage": {"known": True, "truncated": False}},
        ],
        "vendor master.xlsx",
        query="payment terms for Acme Corp supplier V-101",
        targets=["V-101"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert outcome["evidence"][0]["sheet"] == "AcmeCorp"
    assert "identity constrained by 'Acme Corp'" in (
        outcome.get("note") or "")


def test_inferred_attribute_corroborates_via_schema_not_assertion(tmp_path):
    """Provenance contract (2026-09-25 review round 5): an inferred
    (assistant/canvas) phrase corroborates through the workbook's OWN
    schema — the sheet name is data, not the assertion — but a
    CONFLICTING explicit row attribute always outranks it. An inferred
    phrase with neither schema agreement nor row identity stays an
    unused candidate."""
    from core.workbook_read_artifact import _corroborates_brand

    # Row carries no identity column: sheet-schema agreement corroborates
    evidence = {
        "sheet": "TinKnocker",
        "row_context": [{"field": "Model", "value": "TK Gang Slitter"}],
    }
    assert _corroborates_brand(
        evidence, ["Tin Knocker"]) is True
    # A CONFLICTING row attribute outranks the sheet name:
    conflicting = {
        "sheet": "TinKnocker",
        "row_context": [
            {"field": "Brand", "value": "Tennsmith"},
            {"field": "Model", "value": "TK Gang Slitter"},
        ],
    }
    assert _corroborates_brand(
        conflicting, ["Tin Knocker"]) is False
    # No schema agreement and no row identity: the strict flag keeps an
    # unvalidated inferred phrase from ever corroborating.
    assert _corroborates_brand(
        evidence, ["Tin Knocker"], require_row_identity=True) is False


def test_inferred_hint_ranks_but_never_resolves(tmp_path):
    """2026-09-25 review round 6: an INFERRED (assistant/canvas) brand
    that matches a sheet name proves the workbook contains the brand —
    not that the user intended it. It may RANK candidates but must not
    eliminate the other supplier; a USER-supplied phrase resolves."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    acme = tmp_path / "acmecorp.parquet"
    pd.DataFrame({
        "__sheet_row": [2], "Supplier Code": ["V-101"],
        "Payment Terms": ["Net 30"],
    }).to_parquet(acme)
    beta = tmp_path / "betallc.parquet"
    pd.DataFrame({
        "__sheet_row": [2], "Supplier Code": ["V-101"],
        "Payment Terms": ["Net 60"],
    }).to_parquet(beta)
    entries = [
        {"entity_name": "AcmeCorp", "parquet_path": str(acme),
         "row_count": 1, "coverage": {"known": True, "truncated": False}},
        {"entity_name": "BetaLLC", "parquet_path": str(beta),
         "row_count": 1, "coverage": {"known": True, "truncated": False}},
    ]
    # INFERRED provenance (an assistant answer or canvas body):
    artifact = inspect_dataset_entries(
        entries, "vendor master.xlsx",
        query="payment terms for V-101",
        attribute_texts=[("Acme Corp supplier V-101", "inferred")],
        targets=["V-101"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", (
        "an inferred hint must not silently resolve ambiguity")
    assert outcome["evidence"][0]["sheet"] == "AcmeCorp", (
        "the hinted candidate is ranked first")
    assert "ambiguity kept" in (outcome.get("note") or "")

    # USER provenance resolves:
    artifact_user = inspect_dataset_entries(
        entries, "vendor master.xlsx",
        query="payment terms for V-101",
        attribute_texts=[("Acme Corp supplier V-101", "user")],
        targets=["V-101"],
    )
    assert artifact_user["coverage"]["outcomes"][0]["status"] == "found"
    assert artifact_user["coverage"]["outcomes"][0]["evidence"][0][
        "sheet"] == "AcmeCorp"


def test_inventory_quantity_fixture_selects_stock_field():
    artifact = inspect_workbook_bytes(
        _bytes_for_sheet(
            ["SKU", "On Hand", "Reserved", "Reorder Point"],
            [["A-1", 12, 3, 8]],
        ),
        "inventory.xlsx",
        query="inventory quantity for A-1",
        requested_fields=extract_field_requests(["inventory quantity"]),
    )
    evidence = artifact["coverage"]["outcomes"][0]["evidence"][0]
    assert [item["column"] for item in evidence["values"]] == ["On Hand"]


def test_employee_certification_date_and_version_fields_are_schema_driven():
    artifact = inspect_workbook_bytes(
        _bytes_for_sheet(
            ["Employee", "Certification Expiration", "Certification Status"],
            [["E-1", "2027-04-30", "active"]],
            sheet_name="Employees",
        ),
        "employees.xlsx",
        query="certification date for E-1",
        requested_fields=extract_field_requests(["employee certification date"]),
    )
    employee = artifact["coverage"]["outcomes"][0]["evidence"][0]
    assert [item["column"] for item in employee["values"]] == [
        "Certification Expiration"
    ]
    artifact = inspect_workbook_bytes(
        _bytes_for_sheet(
            ["Application", "Minimum Version", "Current Version"],
            [["Tool A", "3.2", "3.8"]],
            sheet_name="Software",
        ),
        "software.xlsx",
        query="software version requirement for Tool A",
        requested_fields=extract_field_requests(["software version requirement"]),
    )
    software = artifact["coverage"]["outcomes"][0]["evidence"][0]
    assert [item["column"] for item in software["values"]] == ["Minimum Version"]


def test_pasted_data_row_is_not_an_attribute_constraint(tmp_path):
    """Row-338 incident (2026-09-29): the user pasted the row itself —
    "here's the data: 381\\t167072381\\tRoll Bending Machine,\\t$3,254.00" —
    and the colon miner read it as the constraint
    ``s_the_data = "381 167072381 Roll Bending Machine"``. A constraint no
    cell can satisfy, it filtered out EVERY row and the target that exists
    in the materialized copy came back "absent". A pasted data payload
    (tabs, or two or more standalone numbers) is the THING BEING LOOKED
    UP, never an attribute constraint."""
    import pandas as pd

    from core.workbook_read_artifact import (
        _disambiguation_criteria,
        inspect_dataset_entries,
    )

    message = (
        "roper whitney and tennsmith are 2 brands under 1 ownership. "
        "no. 381 is on the Tennsmith sheet under row 338. here's the "
        "data: 381\t167072381\t\tRoll Bending Machine,\t $3,254.00 . "
        "find this in the workbook")

    criteria = _disambiguation_criteria(message, [message], None)
    for attribute, values in criteria.items():
        for value in values:
            assert not ("\t" in value), (attribute, value)
            assert len(re.findall(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?", value)) \
                < 2, (attribute, value)

    path = tmp_path / "tennsmith.parquet"
    pd.DataFrame({
        "__sheet_row": [338],
        "MODEL NO.": ["381"],
        "CAT. NO.": ["167072381"],
        "DESCRIPTION": ["Roll Bending Machine,"],
        "PRICE": ["3254"],
    }).to_parquet(path)
    entry = {
        "entity_name": "Tennsmith",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry], "Consolidated Price List 2019.xlsx",
        query=message, context_texts=[message], targets=["381"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] in ("found", "ambiguous"), (
        "the row the user pasted must be found, not filtered to absence")
    assert outcome["evidence"], outcome


def test_single_number_constraint_still_applies(tmp_path):
    """Positive control: a genuine single-value constraint ("capacity is
    22 tons") keeps filtering — the guard only rejects pasted-data
    shapes, never ordinary attribute constraints."""
    import pandas as pd

    from core.workbook_read_artifact import _disambiguation_criteria

    message = "capacity is 22 tons in the workbook"
    criteria = _disambiguation_criteria(message, [message], None)
    assert any(
        "22" in str(value)
        for values in criteria.values()
        for value in values
    ), criteria


def test_possessive_source_reference_is_not_an_organization_constraint():
    """Row-338 incident, seam four: the conversation's earlier turn "check
    Priya's text message and or description in workbook…" mined
    organization="Priya" from the possessive — a SOURCE reference (whose
    messages to check), which then filtered every workbook row to absence
    on the NEXT turn's read. "<name>'s <communication-source noun>" names
    where to look, never an attribute the rows carry. Organization
    possessives over document/company nouns are untouched."""
    from core.workbook_read_artifact import _disambiguation_criteria

    for message in (
        "check Priya's text message and or description in workbook to "
        "find correct sheet",
        "check Chandrakant's email and or description in workbook",
        "search Dana's slack thread for the churn numbers",
    ):
        criteria = _disambiguation_criteria(message, [message], None)
        for attribute, values in criteria.items():
            assert "priya" not in [v.lower() for v in values], (message, criteria)
            assert "chandrakant" not in [v.lower() for v in values], (message, criteria)
            assert "dana" not in [v.lower() for v in values], (message, criteria)

    # Positive control: an organization possessive over a document/company
    # noun still constrains.
    criteria = _disambiguation_criteria(
        "check Brennan Machinery's quote totals in the workbook",
        ["check Brennan Machinery's quote totals in the workbook"], None)
    assert any(
        "brennan" in str(v).lower()
        for values in criteria.values()
        for v in values
    ), criteria


# ---------------------------------------------------------------------------
# RESOLVED-ROW BINDINGS (2026-09-29 completion pass): the user supplied the
# row ("no. 381 is on Tennsmith sheet under row 338 … $3,254.00"), the read
# verified it — that binding must persist on the task's disambiguation and
# drive every later read of the same item at the same workbook revision,
# instead of re-surfacing ten ambiguous candidates.
# ---------------------------------------------------------------------------

ASSERTION = ("roper whitney and tennsmith mix the names. no. 381 is on "
             "Tennsmith sheet of the workbook under row 338. here's the "
             "data: 381 167072381 Roll Bending Machine, $3,254.00 . find "
             "this in the workbook")

ARTIFACT_381 = {
    "source_identity": {"content_hash": "ff2597d26fc6"},
    "targets": [{
        "item": "No. 381",
        "identity": {"status": "multiple", "candidates": [
            {"ref": "Tennsmith!R338",
             "identity": {"status": "bound", "references": [
                 {"sheet": "Tennsmith", "cell": "A338", "row": 338,
                  "value": "381", "role": "matched_target"}]},
             "values": [{"col": "E338", "basis": "PRICE", "kind": "number",
                         "display": "3,254"},
                        {"col": "M338", "basis": "U.S. LIST",
                         "kind": "number", "display": "1,845"}]},
            {"ref": "RoperWhitney!R88",
             "identity": {"status": "bound", "references": [
                 {"sheet": "RoperWhitney", "cell": "A88", "row": 88,
                  "value": "381", "role": "matched_target"}]},
             "values": [{"col": "E88", "basis": "PRICE", "kind": "blank",
                         "display": "blank"}]},
        ]},
    }],
}


def test_capture_resolved_binding_from_assertion_plus_verified_read():
    from core.workbook_read_artifact import capture_resolved_bindings

    bindings = capture_resolved_bindings([ASSERTION], ARTIFACT_381)
    assert len(bindings) == 1
    b = bindings[0]
    assert b["item"] == "No. 381"
    assert b["sheet"] == "Tennsmith" and b["row"] == 338
    assert b["identity_cells"] == ["A338"]
    assert "E338" in b["value_basis"] and "PRICE" in b["value_basis"]
    assert b["value"] == "3,254"
    assert b["content_hash"] == "ff2597d26fc6"
    assert b["confirmation"] == "user_supplied+verified_read"


def test_capture_requires_both_assertion_and_verified_candidate():
    from core.workbook_read_artifact import capture_resolved_bindings

    # no user assertion -> nothing
    assert capture_resolved_bindings(["find prices"], ARTIFACT_381) == []
    # assertion names a row the read did NOT verify at that sheet/row
    other = ("no. 381 is on Missing sheet under row 999, find it")
    assert capture_resolved_bindings([other], ARTIFACT_381) == []


def test_binding_pins_the_read_at_matching_revision(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "wb.parquet"
    pd.DataFrame({
        "__sheet_row": [88, 338],
        "MODEL": ["381", "381"],
        "PRICE": ["", "3254"],
    }).to_parquet(path)
    entry = {"entity_name": "RoperWhitney", "parquet_path": str(path),
             "row_count": 1, "coverage": {"known": True, "truncated": False}}
    entry2 = {"entity_name": "Tennsmith", "parquet_path": str(path),
              "row_count": 1, "coverage": {"known": True, "truncated": False}}
    binding = {"item": "381", "sheet": "Tennsmith", "row": 338,
               "identity_cells": ["A338"], "value_basis": "E338 'PRICE'",
               "content_hash": "rev1", "confirmation": "user_supplied"}
    dis = {"resolved_bindings": [binding]}
    ask = "find the price for 381 in the workbook"
    art = inspect_dataset_entries(
        [entry, entry2], "wb.xlsx", query=ask, context_texts=[ask],
        targets=["381"], disambiguation=dis,
        content_hash="rev1")
    outcome = art["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert outcome["evidence"][0]["sheet"] == "Tennsmith"
    assert outcome["evidence"][0]["row"] == 338

    # revision changed -> binding expired, normal ambiguity returns
    art2 = inspect_dataset_entries(
        [entry, entry2], "wb.xlsx", query=ask, context_texts=[ask],
        targets=["381"], disambiguation=dis,
        content_hash="rev2")
    assert art2["coverage"]["outcomes"][0]["status"] in (
        "ambiguous", "found"), art2["coverage"]["outcomes"][0]
    assert art2["coverage"]["outcomes"][0]["status"] == "ambiguous"


# ---------------------------------------------------------------------------
# BINDING DOMAIN INDEPENDENCE (2026-09-30 owner audit): the capture regex
# and pin path must work wherever a user asserts a row of a sheet —
# cooking, training, lab work — not just the incident's machinery domain.
# ---------------------------------------------------------------------------

def _artifact(item, ref, refs, values):
    return {
        "source_identity": {"content_hash": "rev-x"},
        "targets": [{
            "item": item,
            "identity": {"status": "multiple", "candidates": [
                {"ref": ref,
                 "identity": {"status": "bound",
                              "references": refs},
                 "values": values},
            ]},
        }],
    }


def test_binding_capture_across_non_business_domains():
    from core.workbook_read_artifact import capture_resolved_bindings

    cases = [
        ("the sourdough hydration is on Breads sheet under row 14. "
         "here's the data: sourdough 450g", "Sourdough loaf", "Breads!R14",
         [{"sheet": "Breads", "cell": "A14", "row": 14,
           "value": "sourdough", "role": "matched_target"}],
         [{"col": "E14", "basis": "HYDRATION", "display": "78%"}]),
        # item named with different word order (token overlap path)
        ("the 5k tempo pace is on Intervals sheet row 7, check it",
         "5k tempo", "Intervals!R7",
         [{"sheet": "Intervals", "cell": "A7", "row": 7,
           "value": "5k tempo", "role": "matched_target"}],
         [{"col": "D7", "basis": "TARGET PACE", "display": "4:05"}]),
        # item named only via the row's identity-cell value (value path)
        ("Sample A-3 is on Results sheet under row 22", "Sample A-3",
         "Results!R22",
         [{"sheet": "Results", "cell": "B22", "row": 22,
           "value": "Sample A-3", "role": "matched_target"}],
         [{"col": "F22", "basis": "CONC", "display": "12.4"}]),
    ]
    for assertion, item, ref, refs, values in cases:
        art = _artifact(item, ref, refs, values)
        bindings = capture_resolved_bindings([assertion], art)
        assert len(bindings) == 1, (item, bindings)
        b = bindings[0]
        assert b["sheet"] == ref.split("!")[0] and b["row"] == int(
            ref.split("!R")[1])
        assert b["identity_cells"] == [refs[0]["cell"]]
        assert b["content_hash"] == "rev-x"
        assert b["value_basis"].startswith(values[0]["col"])


def test_binding_capture_negative_shapes():
    from core.workbook_read_artifact import capture_resolved_bindings

    art = _artifact("Sourdough loaf", "Breads!R14",
                    [{"sheet": "Breads", "cell": "A14", "row": 14,
                      "value": "sourdough", "role": "matched_target"}],
                    [{"col": "E14", "basis": "HYDRATION", "display": "78%"}])
    # assertion names a different sheet -> no binding
    assert capture_resolved_bindings(
        ["the loaf is on Bagels sheet under row 14"], art) == []
    # assertion names a different row -> no binding
    assert capture_resolved_bindings(
        ["the loaf is on Breads sheet under row 99"], art) == []
    # assertion does not name the item (neither its tokens nor the
    # row's identity value) -> no binding — the conservative direction.
    assert capture_resolved_bindings(
        ["it is on Breads sheet under row 14"], art) == []
    assert capture_resolved_bindings(
        ["the hydration is on Breads sheet under row 14"], art) == []


def test_binding_pins_read_in_non_business_domain(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "recipes.parquet"
    pd.DataFrame({
        "__sheet_row": [3, 14, 40],
        "ITEM": ["rye", "sourdough", "focaccia"],
        "HYDRATION": ["70%", "78%", "65%"],
    }).to_parquet(path)
    entry = {"entity_name": "Breads", "parquet_path": str(path),
             "row_count": 3, "coverage": {"known": True, "truncated": False}}
    binding = {"item": "sourdough", "sheet": "Breads", "row": 14,
               "identity_cells": ["A14"], "value_basis": "E14 'HYDRATION'",
               "content_hash": "rev-r", "confirmation": "user_supplied"}
    ask = "find the hydration for the sourdough loaf in the workbook"
    art = inspect_dataset_entries(
        [entry], "recipe log.xlsx", query=ask, context_texts=[ask],
        targets=["sourdough"],
        disambiguation={"resolved_bindings": [binding]},
        content_hash="rev-r")
    outcome = art["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert outcome["evidence"][0]["row"] == 14
    assert outcome["evidence"][0]["sheet"] == "Breads"


def test_sheet_name_mention_scopes_the_read(tmp_path):
    """Root cause of the 2026-09-30 'show me the tennsmith sheet'
    defect: '381' matches rows on BOTH sheets; the user NAMED the sheet
    ('tennsmith sheet') but the read had no sheet-scope constraint, so
    RoperWhitney rows filled the candidate cap and the row the user
    asked for stayed buried. An explicit '<name> sheet' mention must
    scope the read to matching sheets — generically (any sheet name,
    any domain)."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "wb.parquet"
    pd.DataFrame({
        "__sheet_row": [338, 340],
        "MODEL NO.": ["381", "No. 381 Heavy Duty"],
        "PRICE": ["3254", ""],
    }).to_parquet(path)
    entry_a = {"entity_name": "RoperWhitney ", "parquet_path": str(path),
               "row_count": 2, "coverage": {"known": True,
                                            "truncated": False}}
    entry_b = {"entity_name": "Tennsmith", "parquet_path": str(path),
               "row_count": 2, "coverage": {"known": True,
                                            "truncated": False}}
    msg = "show me the tennsmith sheet searches for 381"
    artifact = inspect_dataset_entries(
        [entry_a, entry_b], "Consolidated Price List 2019.xlsx",
        query=msg, context_texts=[msg], targets=["381"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    sheets = {e.get("sheet") for e in outcome.get("evidence") or []}
    assert outcome["status"] == "found", outcome
    assert sheets == {"Tennsmith"}, sheets

    # without the mention, both sheets compete (ambiguous) — the scope
    # comes from the message, not from anywhere else.
    artifact2 = inspect_dataset_entries(
        [entry_a, entry_b], "Consolidated Price List 2019.xlsx",
        query="381", context_texts=[], targets=["381"],
    )
    o2 = artifact2["coverage"]["outcomes"][0]
    assert o2["status"] == "ambiguous", (
        "sanity: without the sheet mention both sheets compete")


def test_sheet_scope_applies_with_empty_entries_gracefully():
    """No entries + a sheet mention: the read reports the honest
    unavailable outcome (no rows to scope), never a crash and never a
    fabricated absence."""
    from core.workbook_read_artifact import inspect_dataset_entries

    art = inspect_dataset_entries(
        [], "wb.xlsx", query="show me the tennsmith sheet results for 381",
        context_texts=[], targets=["381"],
    )
    o = art["coverage"]["outcomes"][0]
    assert o["status"] in ("unavailable", "incomplete"), o
    assert o.get("absence_claimable") is not True, (
        "an empty source set must never claim absence")

def test_unknown_sheet_mention_is_ignored_not_filtering_everything():
    """A mention of a sheet that does not exist is IGNORED (never a
    fabricated filter): the outcome keeps the normal status and no
    evidence, with no note claiming a constraint matched."""
    from core.workbook_read_artifact import inspect_dataset_entries

    art = inspect_dataset_entries(
        [], "wb.xlsx", query="show me the nosuchsheet results for 381",
        context_texts=[], targets=["381"],
    )
    o = art["coverage"]["outcomes"][0]
    assert o["status"] in ("unavailable", "incomplete"), o
    assert not o.get("evidence"), o


def test_history_noise_never_eliminates_candidates(tmp_path):
    """2026-10-01 live-e2e finding on real data: criteria MINED from
    history text ("note 3: filler turn for window testing" → a bogus
    'note' criterion) once wiped every designation — an item that
    matched 10 rows rendered 'no match in this copy' after a few
    off-topic turns. History-mined criteria may rank; only the current
    ask's own criteria (or explicit disambiguation) may eliminate."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "wb.parquet"
    pd.DataFrame({
        "__sheet_row": [338, 340],
        "MODEL": ["381", "381X"],
        "PRICE": ["3254", "906"],
    }).to_parquet(path)
    entry = {"entity_name": "Tennsmith", "parquet_path": str(path),
             "row_count": 2, "coverage": {"known": True,
                                          "truncated": False}}
    noisy_history = [f"note {i}: filler turn for window testing"
                     for i in range(1, 7)]
    art = inspect_dataset_entries(
        [entry], "w.xlsx", query="find the price for No. 381",
        context_texts=noisy_history, targets=["381"])
    outcome = art["coverage"]["outcomes"][0]
    assert outcome["status"] in ("found", "ambiguous"), outcome
    assert (outcome.get("evidence") or []), (
        "history-mined criteria must not eliminate the matched rows")


def test_resolved_bindings_container_is_never_mined_as_criteria(tmp_path):
    """2026-10-01 ROOT CAUSE (live-only U-22 false-miss): the bindings
    container crossed turns inside `disambiguation`, and the criteria
    miner treated `resolved_bindings = [{item: 381, sheet: ...}]` as a
    criterion — which nothing matches — so the elimination branch
    emptied EVERY designation on any bound turn. Bindings are durable
    state (they pin reads); they are never ask constraints."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "wb.parquet"
    pd.DataFrame({
        "__sheet_row": [26, 30],
        "MODEL": ["U-22", "WG-36"],
        "PRICE": ["1777", "899"],
    }).to_parquet(path)
    u22 = {"entity_name": "LINMAC", "parquet_path": str(path),
           "row_count": 2, "coverage": {"known": True, "truncated": False}}
    # a binding for ANOTHER item (381) is present — durable state
    disambiguation = {"resolved_bindings": [{
        "item": "381", "sheet": "LINMAC", "row": 26,
        "content_hash": "rev-1", "confirmation": "user_supplied"}]}
    art = inspect_dataset_entries(
        [u22], "w.xlsx",
        query="find the price for U-22 in the workbook",
        context_texts=[], targets=["U-22"],
        disambiguation=disambiguation, content_hash="rev-1")
    outcome = art["coverage"]["outcomes"][0]
    assert outcome["status"] in ("found", "ambiguous"), outcome
    assert (outcome.get("evidence") or []), (
        "the bindings container must never eliminate a matched row")


def test_identity_shaped_item_drops_short_bare_numerics_and_prose():
    """Live 2026-10-01 ('36'): the numeric lane still emits short bare
    numerics — '36' from a 36" spec, '10'/'11' from '(10–11 wks)' — and
    the orchestrator's requested-targets mining trusts its output, so a
    '36' rode the trusted lane and matched every sheet containing 36
    anywhere. The shared keep-rule drops them; real codes and names
    survive."""
    from core.workbook_read_artifact import identity_shaped_item

    junk = ["36", "10", "11", "12", "official", "wks", ""]
    keep = ["381", "622", "1624", "U-22", "SLE24-16", "GSL48-16",
            "PEXTO", "Manual Flanger", "No. 381"]
    for t in junk:
        assert not identity_shaped_item(t), t
    for t in keep:
        assert identity_shaped_item(t), t


def test_orchestrator_target_mining_post_filter_drops_spec_numerics():
    """The orchestrator's _requested_targets mining (a trusted lane)
    post-filters with the shared predicate — the canvas-title spec '36'
    and delivery-window '10'/'11' die, the model codes ride."""
    from core.workbook_read_artifact import extract_targets, identity_shaped_item

    title = 'Roper Whitney 36" No. 381 Roll Bender — $2,902.00 (10–11 wks)'
    mined = extract_targets(title, [title])
    filtered = [t for t in mined if identity_shaped_item(t)]
    assert "36" not in filtered
    assert "10" not in filtered and "11" not in filtered
    assert "381" in filtered


def test_source_statement_does_not_become_a_row_constraint():
    """Live 2026-10-01 (e2e turn 4): '…excel file is the official price
    list updated by the team…' — the is-lane mined the whole remainder
    as a criterion on the FILE-NAME field; no row carries that prose, so
    the elimination branch emptied EVERY designation and a read that had
    answered U-22/SLE24-16/GSL48-16 correctly one turn earlier returned
    all-absent on the identical item set. A field naming the SOURCE
    (file/workbook/price list/sheet…) asserts WHERE to look, never a row
    attribute; and a value never spans sentences."""
    criteria = _disambiguation_criteria(
        "Consolidated Price List 2019 excel file is the official price "
        "list updated by the team. Other one likely has manual "
        "calculations so price can be verified. exchange rate changes "
        "every month with a 3 cent buffer for USD to CAD from factory "
        "pricing",
        [], None,
    )
    assert criteria == {}

    # source statements in other shapes, same rule
    assert _disambiguation_criteria(
        "the workbook is the official one", [], None) == {}
    assert _disambiguation_criteria(
        "that price list is outdated", [], None) == {}
    # real row attributes still mine
    assert _disambiguation_criteria(
        "the vendor is Roper Whitney", [], None) == {
            "vendor": ["Roper Whitney"]}
    assert _disambiguation_criteria(
        "capacity: 22 tons", [], None) == {"capacity": ["22 tons"]}


def test_exact_code_matches_outrank_digit_fragments():
    """Live 2026-10-01 (the flagged 381/622 ambiguity): '381' matched 10
    rows — two rows whose MODEL cell IS '381' (the real machines) and
    eight where the digits sit inside longer codes ('381 700 092') or
    numeric noise. Uniqueness could not resolve, and the presenter
    showed fragment rows FIRST. Exact-code matches must rank first;
    ambiguity is kept honestly."""
    from openpyxl import Workbook as _WB

    wb = _WB()
    rw = wb.active
    rw.title = "RoperWhitney"
    rw.append(["MODEL NO.", "CAT. NO.", "PRICE"])
    rw.append(["381", "167 072 381", 100])          # exact code
    rw.append(["0381", "167 074 0381", 90])
    rw.append(["381 700 092", "381 700 092", 117])  # fragment
    rw.append(["381 700 085", "381 700 085", 95])   # fragment
    ts = wb.create_sheet("Tennsmith")
    ts.append(["MODEL NO.", "CAT. NO.", "PRICE"])
    ts.append(["381", "167072381", 3254])           # exact code
    ts.append(["SLE24-16", "83815", 8984])
    buf = io.BytesIO()
    wb.save(buf)

    artifact = inspect_workbook_bytes(
        buf.getvalue(), "Consolidated Price List 2019.xlsx",
        query="find the price for 381",
        provider="zoho_workdrive", resource_id="f1",
    )
    outcome = next(o for o in artifact["coverage"]["outcomes"]
                   if o["target"] == "381")
    assert outcome["status"] in ("ambiguous", "found")
    values = [e.get("value") for e in outcome["evidence"]]
    # the two exact MODEL cells lead the candidate list
    assert values.count("381") >= 2
    assert values[:2] == ["381", "381"]


# ---------------------------------------------------------------------------
# ELIMINATION READS THE ASK, NOT THE ENVELOPE (2026-10-02, the quote-canvas
# false miss). The live incident: an HTML email canvas is handed to the
# reader as a context text, so every CSS declaration in its `style="…"`
# attributes is mined as a `field = value` row criterion. `margin` anchors
# on the workbook's own `DEALER MARGIN` / `BRENNAN MARGIN` columns, which
# narrows those rows' haystack to numbers, matches no token, and DELETES the
# candidate — so three priced rows of a live quote rendered "no readable
# value" while holding their prices in the artifact. Schema anchoring cannot
# catch it: the field was real, only the value was markup. The invariant
# (context-mined criteria may rank, never eliminate) is asserted below on the
# exact shapes, not on the vocabulary that triggered them.
# ---------------------------------------------------------------------------

def _canvas_markup_workbook_bytes() -> bytes:
    workbook = Workbook()
    priced = workbook.active
    priced.title = "Slitters"
    priced.append(["Model", "Description", "Price", "Factory Price",
                   "Dealer Margin", "Brennan Margin"])
    priced.append(["TK 1624", "TK 1624 Slitter", 8143, 5450, 8040.5, 7000.25])
    priced.append(["TK Gang", "TK Gang Slitter", 12979, 5450, 12978.37, 9000.5])
    plain = workbook.create_sheet("Roll Benders")
    plain.append(["Model", "Description", "Price"])
    plain.append(["381", "ROLL BENDING MACH", 236.66])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# The canvas body verbatim in shape: a serialized HTML email whose inline
# styles contain `margin: 0px 8px 0px 4px` and friends. `margin` is a real
# column on the priced sheet; `8px 0` is not anything a row can hold.
_CANVAS_EMAIL_CONTEXT = (
    '<table style="border-collapse: collapse; margin: 0px 8px 0px 4px; '
    'padding: 0px; width: 100%;"><tr><td>TK 1624 Slitter</td>'
    '<td>$8,040.00</td></tr><tr><td>Tin Knocker TK Multi Wheel Gang Slitter'
    '</td><td>$12,838.00</td></tr></table>'
)


def test_canvas_markup_cannot_eliminate_a_priced_row():
    """The live false miss: presence of a canvas must not delete a match."""
    artifact = inspect_workbook_bytes(
        _canvas_markup_workbook_bytes(),
        "Consolidated Price List 2019.xlsx",
        query="cross check what's already confirmed",
        context_texts=[_CANVAS_EMAIL_CONTEXT],
        targets=["TK 1624 Slitter", "Tin Knocker TK Multi Wheel Gang Slitter"],
        requested_fields=["price"],
    )
    outcomes = {
        outcome["target"]: outcome
        for outcome in artifact["coverage"]["outcomes"]
    }
    for target in ("TK 1624 Slitter", "Tin Knocker TK Multi Wheel Gang Slitter"):
        assert outcomes[target]["evidence"], (
            f"{target}: canvas markup eliminated a row that exists and is "
            f"priced — criteria={_disambiguation_criteria('cross check', [_CANVAS_EMAIL_CONTEXT], None)}"
        )


def test_ask_criteria_still_eliminate():
    """The fix is provenance, not a blanket refusal to eliminate.

    A constraint in THIS ask's own words, naming a column the workbook
    really has, still discriminates between candidate rows — that is the
    whole point of feeding elimination the ask rather than the envelope,
    and it must keep working.
    """
    artifact = inspect_workbook_bytes(
        _canvas_markup_workbook_bytes(),
        "Consolidated Price List 2019.xlsx",
        query="TK slitter where Dealer Margin is 12978.37",
        context_texts=[_CANVAS_EMAIL_CONTEXT],
        targets=["TK 1624 Slitter", "Tin Knocker TK Multi Wheel Gang Slitter"],
        requested_fields=["price"],
    )
    outcomes = {
        outcome["target"]: outcome
        for outcome in artifact["coverage"]["outcomes"]
    }
    # The ask's own criterion keeps the gang slitter (12978.37) and drops
    # the 1624 row (8040.5) — elimination ran, from the ask.
    kept = outcomes["Tin Knocker TK Multi Wheel Gang Slitter"]["evidence"]
    dropped = outcomes["TK 1624 Slitter"]["evidence"]
    assert kept, "the ask's own criterion must still select its row"
    assert not dropped, (
        "a criterion from the ask's own words still eliminates non-matching "
        "rows — the barrier is on PROVENANCE, not on eliminating"
    )


def test_markup_mined_criteria_are_reported_not_applied():
    """Context criteria still RANK and still ride the payload — they are
    only barred from deleting a row."""
    artifact = inspect_workbook_bytes(
        _canvas_markup_workbook_bytes(),
        "Consolidated Price List 2019.xlsx",
        query="cross check what's already confirmed",
        context_texts=[_CANVAS_EMAIL_CONTEXT],
        targets=["TK 1624 Slitter"],
        requested_fields=["price"],
    )
    mined = _disambiguation_criteria(
        "cross check what's already confirmed", [_CANVAS_EMAIL_CONTEXT], None)
    assert any("margin" in str(key).lower() for key in mined), (
        "precondition: the markup must still mine, so the test proves the "
        "barrier rather than a miner that stopped producing noise"
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["disambiguation"], "mined criteria stay in the payload"


def test_formula_travels_from_sidecar_to_candidate_value(tmp_path):
    """The every-row formula availability contract (2026-10-03): a
    workbook cell's sidecar formula rides the evidence into the final
    candidate value, so EVERY downstream decision context — editor data
    section, chain evidence, guards — sees the workbook's own
    derivation without a derivation-shaped ask."""
    import json
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries
    from core.answer_presentation import build_targets_from_scan

    path = tmp_path / "acme.parquet"
    pd.DataFrame({
        "__sheet_row": [12],
        "Model": ["381"],
        "List": [1845],
    }).to_parquet(path)
    # Sidecar (the writer's real shape): cell B12 (the List column) is
    # computed in the original workbook.
    from core.sheet_dataset_service import _write_formula_sidecar

    _write_formula_sidecar(path, "Acme", {
        "B12": "=ROUNDUP(A12*1.15,0)",
        # A computed column the request never selected: proves the
        # row_formulas map covers unselected columns.
        "D12": "=B12*0.82",
    })
    entry = {
        "entity_name": "Acme",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry], "acme.xlsx", query="find 381", targets=["381"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] in ("found", "ambiguous")
    ev_values = (outcome["evidence"][0].get("values")
                 or outcome["evidence"][0].get("prices") or [])
    formula_cells = [v for v in ev_values if v.get("formula")]
    assert any("ROUNDUP" in str(v["formula"]) for v in formula_cells), \
        "sidecar formula must ride the value"

    targets = build_targets_from_scan(
        ["381"], {o["target"]: o for o in artifact["coverage"]["outcomes"]})
    t = targets[0]
    cand = (t["identity"]["candidates"] or [{}])[0]
    assert any("ROUNDUP" in str(v.get("formula") or "")
               for v in cand["values"]), \
        "candidate values in the structured target carry the formula"
    # THE ROW'S WHOLE FORMULA MAP: cells the request never selected
    # (the value column here is List=B12 only; add another computed
    # cell to prove the map covers unselected columns).
    ev_item = outcome["evidence"][0]
    assert ev_item.get("row_formulas"), \
        "evidence carries the matched row's whole formula map"
    assert cand.get("row_formulas") == ev_item["row_formulas"], \
        "candidate carries the row's formula map into the target"


def test_review_field_requests_include_record_decision_fields():
    fields = set(extract_field_requests([
        "Review order O-1010 against the order processing policy. Cite Order ID, "
        "Status, Qty, Unit Price, Currency, Approval 1, Approval 2, Manager "
        "Exception, and Notes. State process or escalate."
    ]))
    assert {
        "order_id", "status", "quantity", "price", "currency",
        "approval_1", "approval_2", "manager_exception", "notes",
    } <= fields


def test_include_all_selects_the_whole_row_and_keeps_unmatched_contract():
    from core.workbook_read_artifact import (
        _column_descriptors,
        _select_value_columns,
    )

    headers = [
        "Order ID", "Status", "Qty", "Unit Price", "Currency",
        "Approval 1", "Approval 2", "Manager Exception", "Notes",
    ]
    selection = _select_value_columns(
        _column_descriptors(headers),
        requested_fields=["currency", "approval_1", "approval_2"],
        include_all=True,
    )
    assert [item["label"] for item in selection["selected"]] == headers
    assert selection["unmatched_fields"] == []

    missing = _select_value_columns(
        _column_descriptors(["Order ID", "Status"]),
        requested_fields=["currency"],
        include_all=True,
    )
    assert [item["label"] for item in missing["selected"]] == [
        "Order ID", "Status"]
    assert missing["unmatched_fields"] == ["currency"]


def test_dataset_review_returns_full_row_and_exposes_missing_field_gap(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import (
        inspect_dataset_entries,
        render_workbook_artifact,
    )

    headers = [
        "Order ID", "Status", "Qty", "Unit Price", "Currency",
        "Approval 1", "Approval 2", "Manager Exception", "Notes",
    ]
    row = [
        "O-1010", "Approved", 7, 11, "CAD", "Approved", "Approved",
        "", "Routine CAD reorder.",
    ]
    path = tmp_path / "orders.parquet"
    pd.DataFrame([row], columns=headers).to_parquet(path, index=False)
    entries = [{
        "parquet_path": str(path),
        "entity_name": "Orders",
        "row_count": 1,
        "coverage": {"known": True},
    }]
    query = (
        "Review order O-1010 against the order processing policy. Cite Order "
        "ID, Status, Qty, Unit Price, Currency, Approval 1, Approval 2, "
        "Manager Exception, and Notes."
    )
    fields = [
        "order_id", "status", "quantity", "price", "currency",
        "approval_1", "approval_2", "manager_exception", "notes",
    ]

    artifact = inspect_dataset_entries(
        entries, "orders.xlsx", query=query, context_texts=[query],
        targets=["O-1010"], requested_fields=fields,
        include_all_fields=True, require_requested_fields=True)
    assert artifact["coverage"]["complete"] is True
    assert artifact["coverage"]["field_gaps"] == []
    values = artifact["coverage"]["outcomes"][0]["evidence"][0]["values"]
    by_field = {item["field"]: item["value"] for item in values}
    assert by_field["Currency"] == "CAD"
    assert by_field["Approval 1"] == "Approved"
    assert by_field["Approval 2"] == "Approved"
    assert by_field["Qty"] == "7"

    missing_path = tmp_path / "orders_missing.parquet"
    pd.DataFrame(
        [["O-1010", "Approved"]], columns=["Order ID", "Status"]
    ).to_parquet(missing_path, index=False)
    missing_entries = [{
        "parquet_path": str(missing_path),
        "entity_name": "Orders",
        "row_count": 1,
        "coverage": {"known": True},
    }]
    missing = inspect_dataset_entries(
        missing_entries, "orders.xlsx", query=query, context_texts=[query],
        targets=["O-1010"], requested_fields=fields,
        include_all_fields=True, require_requested_fields=True)
    assert missing["coverage"]["complete"] is False
    assert "currency" in missing["coverage"]["field_gaps"]
    rendered = render_workbook_artifact(missing)
    assert "WORKBOOK FIELD GAPS" in rendered
    assert "currency" in rendered


def test_record_review_detection_is_general():
    from core.chat_tool_planner import _assessment_request

    assert _assessment_request(
        "Review order O-1010 against the order processing policy. State "
        "process or escalate and cite the row values.")
    assert _assessment_request(
        "Assess the vendor record against the approval policy.")
    assert not _assessment_request(
        "Find the unit price for GSL48-16 in the price list.")


def test_explicit_single_letter_identifier_is_preserved_with_z999():
    from core.workbook_read_artifact import extract_targets

    assert extract_targets(explicit=["A", "Z999"]) == ["A", "Z999"]


def test_inferred_single_letter_identifier_is_not_preserved():
    from core.workbook_read_artifact import extract_targets

    assert extract_targets(query="A") == []


def test_explicit_short_numeric_ids_remain_dropped():
    from core.workbook_read_artifact import extract_targets

    assert extract_targets(explicit=["7", "12", "A", "Z999"]) == ["A", "Z999"]


def test_explicit_longer_targets_are_preserved():
    from core.workbook_read_artifact import extract_targets

    assert extract_targets(explicit=["AB", "Model A", "Z999"]) == [
        "AB",
        "Model A",
        "Z999",
    ]


def test_single_letter_target_matches_only_entire_stripped_cell_case_insensitively():
    from core.workbook_read_artifact import _matches_target

    assert _matches_target("A", "A")
    assert _matches_target("A", " a ")
    assert not _matches_target("A", "Model A")
    assert not _matches_target("A", "A1")
    assert not _matches_target("A", "AB")


def test_longer_targets_keep_normal_boundary_matching():
    from core.workbook_read_artifact import _matches_target

    assert _matches_target("Z999", "z999")
    assert _matches_target("Model A", "Model A")
    assert not _matches_target("Model A", "Model AB")


def test_repeated_identifier_on_one_row_is_one_workbook_candidate():
    """The same SKU repeated in three identity cells is ONE physical row.

    The separate-row workbook below is the negative control: two real rows
    carrying that SKU must stay ambiguous.
    """
    headers = ["Model", "Alternate SKU", "Legacy SKU", "List Price"]

    one_row = Workbook()
    sheet = one_row.active
    sheet.title = "Catalog"
    sheet.append(headers)
    sheet.append(["Q-7", "Q-7", "Q-7", 321])
    buffer = io.BytesIO()
    one_row.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "fictional-catalog.xlsx",
        query="price for Q-7", requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert len(outcome["evidence"]) == 1
    assert outcome["evidence"][0]["cell"] == "A2"
    assert [item["value"] for item in outcome["evidence"][0]["values"]] == [
        "321"
    ]

    two_rows = Workbook()
    sheet = two_rows.active
    sheet.title = "Catalog"
    sheet.append(headers)
    sheet.append(["Q-7", "Q-7", "Q-7", 321])
    sheet.append(["Q-7", "Q-7", "Q-7", 654])
    buffer = io.BytesIO()
    two_rows.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "fictional-catalog.xlsx",
        query="price for Q-7", requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", outcome
    assert len(outcome["evidence"]) == 2
    assert [item["row"] for item in outcome["evidence"]] == [2, 3]
    assert [
        evidence["values"][0]["value"]
        for evidence in outcome["evidence"]
    ] == ["321", "654"]


def test_repeated_identifier_on_one_row_is_one_dataset_candidate(tmp_path):
    """Dataset path: repeated SKU cells on one physical row collapse once."""
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "catalog.parquet"
    pd.DataFrame({
        "__sheet_row": [2],
        "Model": ["Q-7"],
        "Alternate SKU": ["Q-7"],
        "Legacy SKU": ["Q-7"],
        "List Price": [321],
    }).to_parquet(path)
    entry = {
        "entity_name": "Catalog",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry],
        "fictional-catalog.xlsx",
        query="price for Q-7",
        requested_fields=["price"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert len(outcome["evidence"]) == 1
    assert outcome["evidence"][0]["cell"] == "A2"
    assert outcome["evidence"][0]["values"][0]["value"] == "321"

    # A durable binding keeps its own anchor cell as the representative.
    binding = {
        "item": "Q-7", "sheet": "Catalog", "row": 2,
        "identity_cells": ["B2"], "content_hash": "rev1",
    }
    bound = inspect_dataset_entries(
        [entry],
        "fictional-catalog.xlsx",
        query="price for Q-7",
        requested_fields=["price"],
        disambiguation={"resolved_bindings": [binding]},
        content_hash="rev1",
    )
    bound_outcome = bound["coverage"]["outcomes"][0]
    assert bound_outcome["status"] == "found", bound_outcome
    assert bound_outcome["evidence"][0]["cell"] == "B2"

    # Negative control: the repeated SKU on two separate rows stays ambiguous.
    two_rows = tmp_path / "catalog_two_rows.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3],
        "Model": ["Q-7", "Q-7"],
        "Alternate SKU": ["Q-7", "Q-7"],
        "Legacy SKU": ["Q-7", "Q-7"],
        "List Price": [321, 654],
    }).to_parquet(two_rows)
    artifact = inspect_dataset_entries(
        [{
            "entity_name": "Catalog",
            "parquet_path": str(two_rows),
            "row_count": 2,
            "coverage": {"known": True, "truncated": False},
        }],
        "fictional-catalog.xlsx",
        query="price for Q-7",
        requested_fields=["price"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", outcome
    assert len(outcome["evidence"]) == 2
    assert [item["row"] for item in outcome["evidence"]] == [2, 3]


def test_row_dedup_preserves_field_ambiguity_contradictions_and_missing_rows(
    tmp_path,
):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    # A genuine requested-field ambiguity still rides the single row.
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Catalog"
    sheet.append(["Model", "Alternate SKU", "Price", "Price"])
    sheet.append(["Q-7", "Q-7", 10, 12])
    buffer = io.BytesIO()
    workbook.save(buffer)
    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "fictional-catalog.xlsx",
        query="price for Q-7", requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found"
    assert len(outcome["evidence"]) == 1
    evidence = outcome["evidence"][0]
    assert evidence["field_selection"]["ambiguous"] is True
    assert [item["value"] for item in evidence["values"]] == ["10", "12"]

    def _entry(path, rows):
        return {
            "entity_name": "Catalog",
            "parquet_path": str(path),
            "row_count": rows,
            "coverage": {"known": True, "truncated": False},
        }

    # Contradictory requested values on the same sheet/row labels are not
    # equivalent evidence: both source entries must survive.
    first = tmp_path / "first.parquet"
    second = tmp_path / "second.parquet"
    pd.DataFrame({
        "__sheet_row": [2], "Model": ["Q-7"], "Price": [10],
    }).to_parquet(first)
    pd.DataFrame({
        "__sheet_row": [2], "Model": ["Q-7"], "Price": [12],
    }).to_parquet(second)
    artifact = inspect_dataset_entries(
        [_entry(first, 1), _entry(second, 1)],
        "fictional-catalog.xlsx",
        query="price for Q-7",
        requested_fields=["price"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", outcome
    assert {
        evidence["values"][0]["value"] for evidence in outcome["evidence"]
    } == {"10", "12"}

    # No physical row identity (missing __sheet_row values) means no row
    # deduplication: two identical-looking rows remain ambiguous.
    missing = tmp_path / "missing_rows.parquet"
    pd.DataFrame({
        "__sheet_row": [None, None],
        "Model": ["Q-7", "Q-7"],
        "Price": [10, 10],
    }).to_parquet(missing)
    artifact = inspect_dataset_entries(
        [_entry(missing, 2)],
        "fictional-catalog.xlsx",
        query="price for Q-7",
        requested_fields=["price"],
    )
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", outcome
    assert len(outcome["evidence"]) == 2


def test_workbook_repeated_exact_identifier_on_one_row_outranks_fragment():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Catalog"
    sheet.append(["Model", "Alternate SKU", "Price"])
    sheet.append(["Q-7", "Q-7", 10])
    sheet.append(["Q-7 EXT", "Q-7 EXT", 20])
    buffer = io.BytesIO()
    workbook.save(buffer)

    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "fictional-catalog.xlsx",
        query="price for Q-7", requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert len(outcome["evidence"]) == 1
    assert outcome["evidence"][0]["row"] == 2
    assert outcome["evidence"][0]["cell"] == "A2"


def test_workbook_distinct_exact_rows_preserve_ambiguity():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Catalog"
    sheet.append(["Model", "Alternate SKU", "Price"])
    sheet.append(["Q-7", "Q-7", 10])
    sheet.append(["Q-7", "Q-7", 20])
    sheet.append(["Q-7 EXT", "Q-7 EXT", 30])
    buffer = io.BytesIO()
    workbook.save(buffer)

    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "fictional-catalog.xlsx",
        query="price for Q-7", requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", outcome
    assert [item["row"] for item in outcome["evidence"]] == [2, 3, 4]


def test_dataset_repeated_exact_identifier_on_one_row_outranks_fragment(
    tmp_path,
):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "catalog.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3],
        "Model": ["Q-7", "Q-7 EXT"],
        "Alternate SKU": ["Q-7", "Q-7 EXT"],
        "Price": [10, 20],
    }).to_parquet(path)
    entry = {
        "entity_name": "Catalog",
        "parquet_path": str(path),
        "row_count": 2,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry], "fictional-catalog.xlsx",
        query="price for Q-7", targets=["Q-7"],
        requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert len(outcome["evidence"]) == 1
    assert outcome["evidence"][0]["row"] == 2
    assert outcome["evidence"][0]["cell"] == "A2"


def test_dataset_distinct_exact_rows_preserve_ambiguity(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "catalog_distinct.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3, 4],
        "Model": ["Q-7", "Q-7", "Q-7 EXT"],
        "Alternate SKU": ["Q-7", "Q-7", "Q-7 EXT"],
        "Price": [10, 20, 30],
    }).to_parquet(path)
    entry = {
        "entity_name": "Catalog",
        "parquet_path": str(path),
        "row_count": 3,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry], "fictional-catalog.xlsx",
        query="price for Q-7", targets=["Q-7"],
        requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "ambiguous", outcome
    assert [item["row"] for item in outcome["evidence"]] == [2, 3, 4]


def test_workbook_capped_evidence_is_not_found_after_row_dedup(monkeypatch):
    import core.workbook_read_artifact as artifact_module

    monkeypatch.setattr(artifact_module, "_TARGET_EVIDENCE_CAP", 2)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Catalog"
    sheet.append(["Model", "Alternate SKU", "Legacy SKU", "Price"])
    sheet.append(["Q-7", "Q-7", "Q-7", 10])
    sheet.append(["Q-7", "", "", 20])
    sheet.append(["Z-9", "", "", 30])
    buffer = io.BytesIO()
    workbook.save(buffer)

    artifact = inspect_workbook_bytes(
        buffer.getvalue(), "fictional-catalog.xlsx",
        query="price for Q-7 and Z-9", targets=["Q-7", "Z-9"],
        requested_fields=["price"])
    outcomes = {
        item["target"]: item
        for item in artifact["coverage"]["outcomes"]
    }
    capped = outcomes["Q-7"]
    assert capped["status"] == "incomplete", capped
    assert "scan cap" in (capped.get("note") or ""), capped
    assert outcomes["Z-9"]["status"] == "found", outcomes["Z-9"]
    assert artifact["coverage"]["complete"] is False


def test_dataset_capped_evidence_is_not_found_after_row_dedup(
    tmp_path, monkeypatch,
):
    import pandas as pd

    import core.workbook_read_artifact as artifact_module
    from core.workbook_read_artifact import inspect_dataset_entries

    monkeypatch.setattr(artifact_module, "_TARGET_EVIDENCE_CAP", 2)
    path = tmp_path / "catalog_capped.parquet"
    pd.DataFrame({
        "__sheet_row": [2, 3, 4],
        "Model": ["Q-7", "Q-7", "Z-9"],
        "Alternate SKU": ["Q-7", "", ""],
        "Legacy SKU": ["Q-7", "", ""],
        "Price": [10, 20, 30],
    }).to_parquet(path)
    entry = {
        "entity_name": "Catalog",
        "parquet_path": str(path),
        "row_count": 3,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry], "fictional-catalog.xlsx",
        query="price for Q-7 and Z-9", targets=["Q-7", "Z-9"],
        requested_fields=["price"])
    outcomes = {
        item["target"]: item
        for item in artifact["coverage"]["outcomes"]
    }
    capped = outcomes["Q-7"]
    assert capped["status"] == "incomplete", capped
    assert "scan cap" in (capped.get("note") or ""), capped
    assert outcomes["Z-9"]["status"] == "found", outcomes["Z-9"]
    assert artifact["coverage"]["complete"] is False
    assert artifact["coverage_limits"]["target_evidence_capped"] is True


def test_dataset_normalizes_pandas_float_integral_row_markers(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import inspect_dataset_entries

    path = tmp_path / "catalog_float_rows.parquet"
    pd.DataFrame({
        "__sheet_row": [2.0],
        "Model": ["Q-7"],
        "Alternate SKU": ["Q-7"],
        "Price": [10],
    }).to_parquet(path)
    entry = {
        "entity_name": "Catalog",
        "parquet_path": str(path),
        "row_count": 1,
        "coverage": {"known": True, "truncated": False},
    }
    artifact = inspect_dataset_entries(
        [entry], "fictional-catalog.xlsx",
        query="price for Q-7", targets=["Q-7"],
        requested_fields=["price"])
    outcome = artifact["coverage"]["outcomes"][0]
    assert outcome["status"] == "found", outcome
    assert len(outcome["evidence"]) == 1
    assert outcome["evidence"][0]["row"] == 2
    assert outcome["evidence"][0]["cell"] == "A2"


def test_invalid_row_markers_are_not_guessed(tmp_path):
    import pandas as pd

    from core.workbook_read_artifact import (
        _deduplicate_row_designations,
        _normalize_row_marker,
        inspect_dataset_entries,
    )

    def _item(cell, row):
        return {
            "sheet": "Catalog", "row": row, "cell": cell,
            "value": "Q-7", "designation": True,
            "values": [], "row_context": [],
        }

    collapsed = _deduplicate_row_designations([
        _item("A2", 2), _item("B2", 2.0),
    ])
    assert [item["cell"] for item in collapsed] == ["A2"]
    for invalid in (2.5, float("nan"), float("inf"), 0, -2, None, True):
        kept = _deduplicate_row_designations([
            _item("A2", invalid), _item("B2", invalid),
        ])
        assert [item["cell"] for item in kept] == ["A2", "B2"], invalid
        assert _normalize_row_marker(invalid) is None

    for marker in (2.5, float("nan"), 0, -2):
        path = tmp_path / f"invalid_{marker}.parquet"
        pd.DataFrame({
            "__sheet_row": [marker, marker],
            "Model": ["Q-7", "Q-7"],
            "Price": [10, 10],
        }).to_parquet(path)
        entry = {
            "entity_name": "Catalog",
            "parquet_path": str(path),
            "row_count": 2,
            "coverage": {"known": True, "truncated": False},
        }
        artifact = inspect_dataset_entries(
            [entry], "fictional-catalog.xlsx",
            query="price for Q-7", targets=["Q-7"],
            requested_fields=["price"])
        outcome = artifact["coverage"]["outcomes"][0]
        assert outcome["status"] == "ambiguous", (marker, outcome)
        assert len(outcome["evidence"]) == 2, (marker, outcome)
