import pytest

from api.assignment_routes import _same_business_source


def _catalog(**overrides):
    binding = {
        "representation": "parquet_frame",
        "source": "catalog",
        "sheet": "US$ SCOTCH PARTS",
        "external_id": "sha1:" + "a" * 40,
        "resource_id": "",
        "original_file_name": "scotch-parts.xlsx",
    }
    binding.update(overrides)
    return binding


def _non_catalog(**overrides):
    binding = _catalog(representation="workbook", source="upload")
    binding.update(overrides)
    return binding


@pytest.mark.parametrize(
    "previous,current,expected",
    [
        # non-catalog: nonempty resource id or normalized filename
        (_non_catalog(resource_id="r1", original_file_name="a.xlsx"),
         _non_catalog(resource_id="r1", original_file_name="b.xlsx"), True),
        (_non_catalog(resource_id="r1", original_file_name="same.xlsx"),
         _non_catalog(resource_id="r2", original_file_name=" SAME.XLSX "), True),
        (_non_catalog(resource_id="r1", original_file_name="a.xlsx"),
         _non_catalog(resource_id="r2", original_file_name="b.xlsx"), False),
        (_non_catalog(original_file_name=""),
         _non_catalog(original_file_name=""), False),
        # mixed catalog / non-catalog is never the same source
        (_catalog(), _non_catalog(), False),
        (_non_catalog(), _catalog(), False),
        # catalog: provider and sheet must both match
        (_catalog(source="upload"), _catalog(), False),
        (_catalog(sheet="EURO"), _catalog(), False),
        # catalog: stable external id matches regardless of rename
        (_catalog(external_id="c" * 40),
         _catalog(external_id="c" * 40,
                  original_file_name="renamed.xlsx"), True),
        # same-length raw hex ids stay distinct; filename is not identity
        (_catalog(external_id="c" * 40),
         _catalog(external_id="d" * 40), False),
        # catalog: sha1 ids compare nonempty filename (upload convention)
        (_catalog(external_id="sha1:" + "a" * 40),
         _catalog(external_id="sha1:" + "b" * 40), True),
        (_catalog(external_id="sha1:" + "a" * 40),
         _catalog(external_id="sha1:" + "b" * 40,
                  original_file_name="other.xlsx"), False),
        # missing external ids only match the same nonblank resource id
        (_catalog(external_id="", resource_id="r1"),
         _catalog(external_id="", resource_id="r1"), True),
        (_catalog(external_id="", resource_id="r1"),
         _catalog(external_id="sha1:" + "b" * 40, resource_id="r1"), True),
        (_catalog(external_id="", resource_id="r1"),
         _catalog(external_id="", resource_id="r2"), False),
        (_catalog(external_id="", resource_id=""),
         _catalog(external_id="", resource_id=""), False),
        (_catalog(external_id="", resource_id=""),
         _catalog(external_id="sha1:" + "a" * 40, resource_id=""), False),
    ],
)
def test_same_business_source(previous, current, expected):
    assert _same_business_source(previous, current) == expected
