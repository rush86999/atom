import pytest
from core.assignment_executor import _contributing_document_lines

HEX40 = "0123456789abcdef0123456789abcdef01234567"
HEX64 = "ABCDEF0123456789" * 4


def _step(
    step_id,
    adapter="document.read",
    depends_on=(),
    *,
    status="applied",
    name="receipt.json",
    version=HEX40,
):
    return {
        "step_id": step_id,
        "status": status,
        "adapter": adapter,
        "depends_on": list(depends_on),
        "inputs": {
            "resource_binding": {
                "original_file_name": name,
                "source_version": version,
            }
        },
    }


def _line(step_id="doc", name="receipt.json", version=HEX40):
    return f"- Document {step_id}: {name} (revision {version})"


def test_direct_document_dependency():
    steps = [
        _step("calc", "invoice.reconcile", ["doc"]),
        _step("doc", name="/var/lib/receipt.json"),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == [_line()]


def test_transitive_document_dependency():
    steps = [
        _step("calc", "invoice.reconcile", ["join"]),
        _step("join", "other", ["doc"]),
        _step("doc", name="C:\\input\\receipt.json", version=HEX64),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == [_line(version=HEX64)]


@pytest.mark.parametrize("stale_adapter", ["document.read", "invoice.reconcile"])
def test_stale_step_blocks_path(stale_adapter):
    steps = [
        _step("calc", "invoice.reconcile", ["mid"]),
        _step("mid", stale_adapter, ["doc"], status="stale"),
        _step("doc"),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == []


def test_stale_document_is_not_emitted():
    steps = [
        _step("calc", "invoice.reconcile", ["doc"]),
        _step("doc", status="stale"),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == []


def test_cycle_is_safe_and_counted_once():
    steps = [
        _step("calc", "invoice.reconcile", ["a"]),
        _step("a", "invoice.reconcile", ["b"]),
        _step("b", "invoice.reconcile", ["a", "doc"]),
        _step("doc"),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == [_line()]


def test_unrelated_paths_are_excluded():
    steps = [
        _step("calc", "invoice.reconcile", ["doc"]),
        _step("doc"),
        _step("other-calc", "invoice.reconcile", ["other-doc"]),
        _step("other-doc", name="secret.json"),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == [_line()]


def test_deterministic_order_and_revision_filtering():
    steps = [
        _step("calc", "invoice.reconcile", ["doc-b", "doc-a"]),
        _step("doc-a", name="/tmp/a.json", version="abc"),
        _step("doc-b", name="b.json", version=HEX64),
    ]
    expected = sorted(["- Document doc-a: a.json", _line("doc-b", "b.json", HEX64)])
    assert _contributing_document_lines(steps, {"calc"}) == expected
    assert _contributing_document_lines(list(reversed(steps)), {"calc"}) == expected


@pytest.mark.parametrize(
    "doc_id,name",
    [
        ("../doc", "receipt.json"),
        ("https://example.test/doc", "receipt.json"),
        ("doc?download=1", "receipt.json"),
        ("doc", "https://example.test/receipt.json"),
        ("doc", "receipt.json?download=1"),
        ("doc", "receipt\x00.json"),
    ],
)
def test_unsafe_identifiers_and_names_are_skipped(doc_id, name):
    steps = [
        _step("calc", "invoice.reconcile", [doc_id]),
        _step(doc_id, name=name),
    ]
    assert _contributing_document_lines(steps, {"calc"}) == []
