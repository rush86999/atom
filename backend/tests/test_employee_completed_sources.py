import copy

from core.employee_proposal import completed_operations


def _binding(name, version, **overrides):
    binding = {
        "original_file_name": name,
        "source_version": version,
    }
    binding.update(overrides)
    return binding


def _parquet_binding(name, version, external_id="external-1", **overrides):
    binding = _binding(name, version)
    binding.update({
        "resource_id": "resource-1",
        "representation": "parquet_frame",
        "source": "google_drive",
        "sheet": "Sheet1",
        "external_id": external_id,
    })
    binding.update(overrides)
    return binding


def _read(step_id, binding):
    return {
        "step_id": step_id,
        "adapter": "dataset.read",
        "status": "applied",
        "inputs": {"resource_binding": copy.deepcopy(binding)},
    }


def _quote_chain(source_id):
    return [
        {
            "step_id": "parent",
            "adapter": "dataset.select",
            "status": "applied",
            "depends_on": [source_id],
        },
        {
            "step_id": "quote",
            "adapter": "quote.calculate",
            "status": "applied",
            "depends_on": ["parent"],
        },
    ]


def test_later_sibling_with_new_version_reopens_quote():
    source = _parquet_binding("quotes.csv", "v1")
    steps = [
        _read("source", source),
        _read("later_sibling", _parquet_binding("quotes.csv", "v2")),
        *_quote_chain("source"),
    ]

    assert completed_operations({"steps": steps}) == []


def test_changed_opaque_version_with_stable_identity_rename_reopens_quote():
    source = _parquet_binding(
        "old_name.csv", "fff", external_id="external-1")
    renamed = _parquet_binding(
        "new_name.csv", "aaa", external_id="external-1")
    steps = [
        _read("source", source),
        _read("renamed_sibling", renamed),
        *_quote_chain("source"),
    ]

    assert completed_operations({"steps": steps}) == []


def test_changed_sha1_hash_with_same_business_name_reopens_quote():
    source = _parquet_binding(
        "quotes.csv", "v1", external_id="sha1:fff")
    revised = _parquet_binding(
        "quotes.csv", "v2", external_id="sha1:aaa")
    steps = [
        _read("source", source),
        _read("revised_sibling", revised),
        *_quote_chain("source"),
    ]

    assert completed_operations({"steps": steps}) == []


def test_earlier_read_does_not_reopen_newer_quote():
    earlier = _parquet_binding("quotes.csv", "fff")
    source = _parquet_binding("quotes.csv", "aaa")
    steps = [
        _read("earlier_read", earlier),
        _read("source", source),
        *_quote_chain("source"),
    ]

    completed = completed_operations({"steps": steps})

    assert [item["step_id"] for item in completed] == ["quote"]


def test_nonparquet_source_keeps_legacy_name_matching():
    source = _binding("quotes.csv", "v1")
    later = _binding("quotes.csv", "v2")
    steps = [
        _read("source", source),
        _read("later_sibling", later),
        *_quote_chain("source"),
    ]

    assert completed_operations({"steps": steps}) == []
