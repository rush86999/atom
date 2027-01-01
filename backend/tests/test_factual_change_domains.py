# -*- coding: utf-8 -*-
"""Cross-domain generality (verifier work order): the SAME validator and
accepted-assignment contract, varying ONLY test data — sales, HR,
operations, project work.

Each domain pairs:
  - a genuine supplied value (an accepted assignment; the op matches it)
    ................................................ GROUNDED user_supplied
  - an unresolved source reference ("the department in the personnel
    record"; "the exact number from our records") .. REFUSED unresolved
  - an unrelated value elsewhere ................... REFUSED
  - applicable evidence for the correct subject/field GROUNDED evidence
  - ordinary rewording ............................. no factual change
"""
import os
os.environ.setdefault("TESTING", "1")

from core.factual_change_validation import (
    Provenance,
    Refusal,
    validate_factual_changes,
)


class _Op:
    def __init__(self, find, replace, field=None, origin=None):
        self.find = find
        self.replace = replace
        self.field = field
        self.origin = origin


def _run(ops, current, message, accepted, contract=None):
    return validate_factual_changes(
        ops=ops,
        current_text=current,
        request_message=message,
        evidence_contract=contract,
        accepted_assignments=accepted,
    )


def _unsupported(r):
    return [x for x in r.get("refusals") or []
            if x.get("reason") == Refusal.UNSUPPORTED]


# ---------------------------------------------------------------- sales
SALES_CURRENT = ("# Quotation Q-114\n\n"
                 "Line item: CNC press brake\n"
                 "Unit price: 48,000.00 EUR\n"
                 "Line item: Bead roller\n"
                 "Unit price: 2,900.00 EUR\n")

SALES_ACCEPTED = {"assignments": [
    {"target": "cnc press brake unit price", "value": "45,000.00 EUR"},
]}


def test_sales_supplied_value_grounds():
    op = _Op("Unit price: 48,000.00 EUR", "Unit price: 45,000.00 EUR",
             origin="user_supplied")
    r = _run([op], SALES_CURRENT,
             "Set the CNC press brake unit price to 45,000.00 EUR.",
             SALES_ACCEPTED)
    assert r["grounded"] is True
    assert any(p.get("class") == Provenance.USER
               for p in r.get("provenance") or [])


def test_prohibited_only_request_has_no_actions_or_evidence():
    from core.turn_decision import extract_request_assignments, turn_evidence_required
    text = "Analyze these figures. Do not send anything or modify records."
    result = extract_request_assignments(text)
    assert result["additional_actions"] == []
    assert turn_evidence_required({"message": text}) is False


def test_prohibition_variants_are_ignored():
    from core.turn_decision import extract_request_assignments
    for text in (
        "Don't send anything.",
        "Don’t send anything.",
        "DO NOT send anything.",
        "Never send anything.",
        "You must not send anything.",
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"] == [], text


def test_affirmative_actions_survive_adjacent_prohibitions():
    from core.turn_decision import extract_request_assignments
    after = extract_request_assignments("Do not send anything. Please email it.")
    assert [a["text"] for a in after["additional_actions"]] == ["email it"]
    before = extract_request_assignments("Please email it. Do not send anything.")
    assert [a["text"] for a in before["additional_actions"]] == ["email it"]


def test_coordinated_prohibitions_keep_draft_without_prohibited_tasks():
    from core.turn_decision import extract_request_assignments
    text = (
        "Read this page and draft an update for review. "
        "Do not publish, submit a form, send, or change records.")
    result = extract_request_assignments(text)
    assert [a["text"] for a in result["additional_actions"]] == [
        "draft an update for review"]


def test_coordinated_explicit_prohibitions_are_not_actions():
    from core.turn_decision import extract_request_assignments
    for text in (
        "Do not publish, submit a form, send, or change records.",
        "Don't update the draft, submit a form, or send it.",
        "Never send it or submit the form.",
        "You must not submit a form or email the report.",
        "Neither publish nor submit a form.",
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"] == [], text


def test_repeated_nor_and_or_prohibitions_exclude_all_verbs():
    from core.turn_decision import extract_request_assignments
    for text in (
        "Neither send it nor submit the form nor email the report.",
        "Never send it or submit the form or email the report.",
        "Do not send it or submit the form or email the report.",
        "Neither send it, nor submit the form, nor email the report.",
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"] == [], text


def test_ever_modifier_excludes_cue_and_connector_prohibitions():
    from core.turn_decision import extract_request_assignments
    for text in (
        "Do not ever send it.",
        "Never submit a form or ever email the report.",
        "Do not publish, submit a form, or ever send it.",
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"] == [], text


def test_comma_then_email_with_alternative_tail_remains_obligation():
    from core.turn_decision import extract_request_assignments
    cases = (
        ("Do not send it, email the report to Alice or Bob.",
         "email the report to Alice or Bob"),
        ("Do not send it, email the report on Monday or Tuesday.",
         "email the report on Monday or Tuesday"),
        ("Do not send it, email the report or the summary.",
         "email the report or the summary"),
    )
    for text, expected in cases:
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == [
            expected], text


def test_trailing_comma_and_email_after_repeated_negatives_is_obligation():
    from core.turn_decision import extract_request_assignments
    for text in (
        "Do not send it or submit the form, and email the report.",
        "Neither send it nor submit the form, and email the report.",
    ):
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == [
            "email the report"], text


def test_affirmative_obligations_survive_a_prohibition_list():
    from core.turn_decision import extract_request_assignments
    cases = (
        ("Do not publish, submit a form, send, or change records. "
         "Email the report.", "Email the report"),
        ("Do not publish, submit a form, send, or change records; "
         "email the report.", "email the report"),
        ("Do not publish, submit a form, send, or change records, but "
         "email the report.", "email the report"),
        ("Do not publish, submit a form, send, or change records, please "
         "email the report.", "email the report"),
        ("Do not publish, submit a form, send, or change records, then "
         "email the report.", "email the report"),
    )
    for text, expected in cases:
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == [
            expected], text


def test_ambiguous_comma_imperative_after_prohibition_list_is_preserved():
    from core.turn_decision import extract_request_assignments
    for text in (
        "Do not send it, email the report.",
        "Do not send it, and email the report.",
        "Do not publish, submit a form, send, or change records, "
        "email the report.",
        "Do not publish, submit a form, send, or change records, "
        "and email the report.",
    ):
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == [
            "email the report"], text


def test_do_not_forget_to_send_is_still_counted():
    from core.turn_decision import extract_request_assignments
    result = extract_request_assignments("Do not forget to send it.")
    assert [a["text"] for a in result["additional_actions"]] == ["send it"]


def test_negated_non_action_does_not_hide_coordinated_obligations():
    from core.turn_decision import extract_request_assignments
    cases = (
        ("Do not wait and send it now.", ["send it now"]),
        ("Do not delay, email the report or send the invoice.",
         ["email the report or send the invoice", "send the invoice"]),
        ("Never hesitate and send the document.", ["send the document"]),
    )
    for text, expected in cases:
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == expected, (
            text)


def test_records_source_still_requires_evidence():
    from core.turn_decision import turn_evidence_required
    assert turn_evidence_required({"message": "Analyze these figures from our records."}) is True


def test_sales_unrelated_value_refused():
    # The bead roller's price assigned to the press brake: the accepted
    # assignment for the press brake carries 45,000.00 — the op's value
    # does not match it.
    op = _Op("Unit price: 48,000.00 EUR", "Unit price: 2,900.00 EUR",
             origin="user_supplied")
    r = _run([op], SALES_CURRENT, "Set the CNC press brake unit price.",
             SALES_ACCEPTED)
    assert r["grounded"] is False
    assert _unsupported(r), "the mismatched value must be refused"


# ------------------------------------------------------------------- hr
HR_CURRENT = "Employee: J. Okafor\nDepartment: Logistics\n"

HR_ACCEPTED = {"assignments": [
    {"target": "j. okafor department", "value": "Engineering"},
]}

HR_MSG_SUPPLIED = "Update J. Okafor's department to Engineering."
HR_MSG_REFERENCE = "Update the department in the personnel record."


def test_hr_supplied_value_grounds():
    op = _Op("Department: Logistics", "Department: Engineering",
             origin="user_supplied")
    r = _run([op], HR_CURRENT, HR_MSG_SUPPLIED, HR_ACCEPTED)
    assert r["grounded"] is True
    assert any(p.get("class") == Provenance.USER
               for p in r.get("provenance") or [])


def test_hr_source_reference_is_refused():
    # "the department in the personnel record" — a reference requiring
    # resolution, not a supplied value. The planner tagged it
    # user_supplied; the span check alone must not bless it: no accepted
    # assignment matches, and the value is not in the instruction.
    op = _Op("Department: Logistics", "Department: the department in the "
             "personnel record", origin="source_reference")
    r = _run([op], HR_CURRENT, HR_MSG_REFERENCE, HR_ACCEPTED)
    # The proposed "value" is a reference to where a value lives, and it
    # contradicts the accepted record's own assignment for the target —
    # refused, never certified.
    assert r["grounded"] is False
    assert any(x.get("reason") == Refusal.UNSUPPORTED
               for x in r.get("refusals") or []), (
        "the source reference must refuse as unsupported (grounded "
        f"nowhere); refusals={r.get('refusals')}")


HR_MSG_REFERENCE_VALUE = (
    "Set the department to the department from our records.")


def test_hr_reference_valued_assignment_never_enters_the_contract():
    """Owner reproduction (2026-10-15): the extractor recorded BOTH an
    assignment to the reference's own words AND a source reference — the
    contradiction certified the lookup phrase as user-supplied. The
    contract now carries the distinction; the change refuses, named."""
    from core.turn_decision import extract_request_assignments

    accepted = extract_request_assignments(HR_MSG_REFERENCE_VALUE)
    assert accepted["source_references"], (
        "the request names a source and the obligation must stand")
    assert not any(
        "department" in str(e.get("target") or "")
        for e in accepted["assignments"]), (
        "a reference-bearing value is never a supplied assignment; "
        f"got {accepted['assignments']!r}")
    assert any(
        "department" in str(e.get("target") or "")
        for e in accepted["unresolved_additions"]), (
        "the target stays named as an unresolved obligation; "
        f"got {accepted['unresolved_additions']!r}")

    op = _Op("Department: Logistics",
             "Department: the department from our records",
             origin="user_supplied")
    r = _run([op], HR_CURRENT, HR_MSG_REFERENCE_VALUE, accepted)
    assert r["grounded"] is False
    assert any(x.get("reason") == Refusal.UNRESOLVED
               for x in r.get("refusals") or []), (
        f"the lookup phrase must not certify; refusals={r.get('refusals')}")


def test_hr_reference_valued_contract_entry_never_certifies():
    """Defense through the contract: a hand-built accepted entry whose
    own value is a reference cannot certify the change either — no
    producer's table may bless the reference's words."""
    accepted = {"assignments": [
        {"target": "department",
         "value": "the department from our records"},
    ]}
    op = _Op("Department: Logistics",
             "Department: the department from our records",
             origin="user_supplied")
    r = _run([op], HR_CURRENT, HR_MSG_REFERENCE_VALUE, accepted)
    assert r["grounded"] is False


def test_hr_explicit_department_assignment_grounds_from_the_extractor():
    """The genuine explicit assignment, committed alongside the bypass:
    the real extractor's table grounds the change as user_supplied."""
    from core.turn_decision import extract_request_assignments

    msg = "Set the department to Operations."
    accepted = extract_request_assignments(msg)
    assert accepted["assignments"], "the explicit assignment must bind"
    op = _Op("Department: Logistics", "Department: Operations",
             origin="user_supplied")
    r = _run([op], HR_CURRENT, msg, accepted)
    assert r["grounded"] is True
    assert any(p.get("class") == Provenance.USER
               for p in r.get("provenance") or [])


# ------------------------------------------------------------ operations
OPS_CURRENT = "Asset: Forklift L-7\nInspection interval: 6 months\n"

OPS_ACCEPTED = {"assignments": [
    {"target": "forklift l-7 inspection interval", "value": "12 months"},
]}


def test_operations_supplied_interval_grounds():
    op = _Op("Inspection interval: 6 months",
             "Inspection interval: 12 months", origin="user_supplied")
    r = _run([op], OPS_CURRENT,
             "Change the Forklift L-7 inspection interval to 12 months.",
             OPS_ACCEPTED)
    assert r["grounded"] is True


def test_operations_fabricated_interval_refused():
    op = _Op("Inspection interval: 6 months",
             "Inspection interval: 18 months", origin="user_supplied")
    r = _run([op], OPS_CURRENT, "Change the inspection interval.",
             OPS_ACCEPTED)
    assert r["grounded"] is False
    assert _unsupported(r)


# ---------------------------------------------------------- project work
PROJ_CURRENT = "Milestone: Foundation pour\nOwner: unassigned\n"

PROJ_ACCEPTED = {"assignments": [
    {"target": "foundation pour owner", "value": "D. Whitfield"},
]}


def test_project_supplied_owner_grounds():
    op = _Op("Owner: unassigned", "Owner: D. Whitfield", origin="user_supplied")
    r = _run([op], PROJ_CURRENT, PROJ_MSG := (
        "Assign D. Whitfield as the owner of the foundation pour "
        "milestone."), PROJ_ACCEPTED)
    assert r["grounded"] is True
    assert any(p.get("class") == Provenance.USER
               for p in r.get("provenance") or [])


def test_project_evidence_backed_owner_grounds():
    contract = {"evidence": [{
        "field_selection": "Owner",
        "source": {"source_id": "project-plan", "content_hash": "h4"},
        "value": "D. Whitfield",
        "subject": "Foundation pour",
        "verification": "verified",
    }], "gaps": []}
    op = _Op("Owner: unassigned", "Owner: D. Whitfield", origin=None)
    # No accepted assignment; the CONTRACT binds the owner to the
    # milestone — the evidence grounds it.
    r = _run([op], PROJ_CURRENT, "Assign the owner from the project plan.",
             None, contract)
    assert r["grounded"] is True
    assert any(p.get("class") == Provenance.EVIDENCE
               for p in r.get("provenance") or [])


def test_project_unrelated_owner_refused():
    contract = {"evidence": [{
        "field_selection": "Owner",
        "source": {"source_id": "project-plan", "content_hash": "h4"},
        "value": "D. Whitfield",
        "subject": "Foundation pour",
        "verification": "verified",
    }], "gaps": []}
    op = _Op("Owner: unassigned", "Owner: Someone Else",
             origin="user_supplied")
    r = _run([op], PROJ_CURRENT, "Assign the owner from the project plan.",
             None, contract)
    assert r["grounded"] is False
    assert _unsupported(r)


# -------------- reference phrasings (reviews of 5abf89c0e / dfaf62c09)
# Independent review rounds 1+2 (2026-10-15) counterexamples: natural
# verb-headed, possessive, and pointer-verb source references were
# certified as supplied values. A reference must stay an UNRESOLVED
# obligation in BOTH detectors (extractor AND validator). Since the
# round-2 repair there is ONE shared detector
# (factual_change_validation.REFERENCE_PHRASE, imported by
# turn_decision._SOURCE_REF_PHRASE) — the phrasing families below are
# the contract it must honor: source-preposition+determiner,
# source-preposition+noun, pointer-verb+noun, bare attached/enclosed,
# possessive/attributive participial, relative-clause pointer.
# Unbounded paraphrase coverage is NOT claimed; refusing a source-citing
# phrase is always the safe direction.

REF_CURRENT = "Valid until: 2026-11-30\n"
REF_MSG = "Update the valid until date to {value}."
REFERENCE_PHRASINGS = [
    # round 1 (5abf89c0e reject)
    "see the attached schedule",
    "see attached schedule",
    "refer to the schedule",
    "the supplier's quoted date",
    "the value shown in the table",
    "the exact date from our records",
    # round 2 (dfaf62c09 reject) adversarial variants
    "use the attached schedule",
    "attached schedule",
    "consult the log",
    "check the dashboard",
    "the suppliers quoted date",
    "see the system",
    "see the personnel record",
    "the date on the portal",
    "per the attached spreadsheet",
    "the amount that you sent",
    "the materials provided",
]


def test_reference_detector_is_a_single_shared_constant():
    """Round-2 repair: the extractor and the validator must share ONE
    detector object — hand-mirrored phrase sets drifted and certified
    reference text as supplied."""
    from core import factual_change_validation as fcv
    from core import turn_decision as td

    assert getattr(td, "_SOURCE_REF_PHRASE", None) is fcv.REFERENCE_PHRASE, (
        "turn_decision._SOURCE_REF_PHRASE must BE "
        "factual_change_validation.REFERENCE_PHRASE (single source)")


def test_verb_headed_and_possessive_references_are_unresolved():
    from core.turn_decision import extract_request_assignments

    for phrasing in REFERENCE_PHRASINGS:
        msg = REF_MSG.format(value=phrasing)
        accepted = extract_request_assignments(msg)
        assert not any(
            str(a.get("value") or "") == phrasing
            for a in accepted["assignments"]), (
            f"reference {phrasing!r} must not become a supplied value; "
            f"assignments={accepted['assignments']!r}")
        assert any(
            "valid until" in str(u.get("target") or "")
            for u in accepted["unresolved_additions"]), (
            f"the target must stay an unresolved obligation for "
            f"{phrasing!r}; got {accepted['unresolved_additions']!r}")


def test_reference_phrasings_never_certify_a_matching_op():
    from core.turn_decision import extract_request_assignments

    for phrasing in REFERENCE_PHRASINGS:
        msg = REF_MSG.format(value=phrasing)
        accepted = extract_request_assignments(msg)
        op = _Op("Valid until: 2026-11-30",
                 f"Valid until: {phrasing}", origin="user_supplied")
        r = _run([op], REF_CURRENT, msg, accepted)
        assert r["grounded"] is False, (
            f"the reference's own words must not certify for {phrasing!r}")


def test_explicit_value_with_a_source_citation_is_an_obligation():
    """Policy pin (review of 5abf89c0e): "2026-12-31 per the quote"
    cites a source for the value — the obligation to resolve/verify
    stands and the literal is never blindly certified. The prior split
    (extractor accepted it, validator refused it) is closed in the safe
    direction: both detectors agree."""
    from core.turn_decision import extract_request_assignments

    msg = "Update the valid until date to 2026-12-31 per the quote."
    accepted = extract_request_assignments(msg)
    assert not any("2026-12-31" in str(a.get("value") or "")
                   for a in accepted["assignments"]), (
        f"citation-bearing values are obligations; got "
        f"{accepted['assignments']!r}")
    assert any("valid until" in str(u.get("target") or "")
               for u in accepted["unresolved_additions"])
    op = _Op("Valid until: 2026-11-30", "Valid until: 2026-12-31",
             origin="user_supplied")
    r = _run([op], REF_CURRENT, msg, accepted)
    assert r["grounded"] is False, "the cited literal must not certify"


# ------------- quoted exact-subject/title search literals are data
QUOTED_SEARCH_LITERAL = (
    'Search messages with exact subject '
    '"One authorized send 2026-10-01". List matches.'
)


def test_exact_subject_search_literal_is_data_not_an_action():
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    result = extract_request_assignments(QUOTED_SEARCH_LITERAL)
    assert result["additional_actions"] == []
    assert result["assignments"] == []
    assert result["unresolved_additions"] == []
    assert not _compound_action_present(QUOTED_SEARCH_LITERAL)


def test_quoted_exact_subject_or_title_literals_are_data_across_domains():
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    for text in (
        'Find documents with exact title “Send the report”.',
        'Find documents with exact title "Send the report".',
        'Search messages with exact subject line: "Please email the report".',
        'Search documents with exact subject = “Update the price to 99”.',
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"] == [], text
        assert result["assignments"] == [], text
        assert not _compound_action_present(text), text


def test_real_actions_before_and_after_quoted_search_literals_survive():
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    cases = (
        ('Send the report. ' + QUOTED_SEARCH_LITERAL,
         ["Send the report"]),
        (QUOTED_SEARCH_LITERAL + ' Email the report.',
         ["Email the report"]),
        ('Search messages with exact subject '
         '"One authorized send 2026-10-01" and email the report.',
         ["email the report"]),
    )
    for text, expected in cases:
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == expected, (
            text)
        assert _compound_action_present(text), text


def test_negation_cues_inside_search_literals_do_not_widen_scope():
    from core.turn_decision import extract_request_assignments

    cases = (
        ('Search messages with exact subject '
         '"Do not send the report" and email it.', ["email it"]),
        ('Search documents with exact title '
         '“Never submit the form” then update the draft.',
         ["update the draft"]),
        ('Do not send anything. Search messages with exact subject '
         '"Do not send the report".', []),
    )
    for text, expected in cases:
        result = extract_request_assignments(text)
        assert [a["text"] for a in result["additional_actions"]] == expected, (
            text)


def test_arbitrary_quoted_commands_are_not_masked():
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    for text in (
        '"Send the report."',
        'Please “Submit the form” now.',
        'Email the report "today".',
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"], text
        assert _compound_action_present(text), text


def test_bare_execute_exact_title_literal_is_not_masked():
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    for text in (
        'Execute exact title "send it".',
        'Execute the instruction with exact title "send it".',
    ):
        result = extract_request_assignments(text)
        assert result["additional_actions"], text
        assert _compound_action_present(text), text


def test_malformed_or_unquoted_exact_search_literals_are_not_masked():
    from core.turn_decision import (
        _compound_action_present,
        extract_request_assignments,
    )

    for text in (
        'Search messages with exact subject '
        '"One authorized send 2026-10-01. List matches.',
        'Search messages with exact subject '
        '“One authorized send 2026-10-01". List matches.',
        'Search messages with exact subject '
        '"One authorized send 2026-10-01”. List matches.',
        'Search messages with exact subject '
        'One authorized send 2026-10-01. List matches.',
    ):
        result = extract_request_assignments(text)
        actions = [a["text"] for a in result["additional_actions"]]
        assert actions, text
        assert any("send" in action for action in actions), text
        assert _compound_action_present(text), text


def test_quoted_search_literal_never_becomes_accepted_assignment():
    from core.turn_decision import extract_request_assignments

    text = 'Find documents with exact title “Update the price to 99”.'
    result = extract_request_assignments(text)
    assert result["assignments"] == []
    assert result["additional_actions"] == []


def test_quoted_search_literal_does_not_remove_evidence_requirement():
    from core.turn_decision import (
        extract_request_assignments,
        turn_evidence_required,
    )

    text = 'Search my documents with exact subject "Data from our records".'
    result = extract_request_assignments(text)
    assert result["source_references"], text
    assert turn_evidence_required({"message": text}) is True
