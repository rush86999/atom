from sqlalchemy.dialects import postgresql

from core.canvas_capability_service import (
    _assessment_cas_predicates,
    _canvas_cas_predicates,
)


def test_postgresql_cas_predicates_compile_with_json_fields():
    dialect = postgresql.dialect()
    compile_kwargs = {"literal_binds": True}
    canvas = [
        str(pred.compile(dialect=dialect, compile_kwargs=compile_kwargs))
        for pred in _canvas_cas_predicates(
            "postgresql", 7, "source-v1", "manifest-v1", "clarification-1"
        )
    ]
    assessment = [
        str(pred.compile(dialect=dialect, compile_kwargs=compile_kwargs))
        for pred in _assessment_cas_predicates(
            "postgresql", 7, "execution-1", 3
        )
    ]

    assert len(canvas) == 4 and len(assessment) == 3
    assert "capability_revision" in canvas[0]
    assert "dataset" in canvas[1] and "source" in canvas[1]
    assert "source_version" in canvas[1]
    assert "capability_manifest" in canvas[2]
    assert "manifest_revision" in canvas[2]
    assert "capability_derive_clarification" in canvas[3]
    assert "id" in canvas[3]
    assert "capability_revision" in assessment[0]
    assert "assessment_review" in assessment[1]
    assert "execution_id" in assessment[1]
    assert "assessment_review" in assessment[2]
    assert "assessment_revision" in assessment[2]
