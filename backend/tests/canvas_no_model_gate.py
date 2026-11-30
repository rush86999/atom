"""Opt-in gate safety: actual correction provider calls stay disabled.

Loaded explicitly with -p tests.canvas_no_model_gate. Individual controlled
model tests may override this leaf; authority/SQL/oracle behavior stays real.
"""
import pytest

@pytest.fixture(autouse=True)
def canvas_correction_no_provider(monkeypatch):
    import core.student_learning_service as lessons
    monkeypatch.setattr(lessons,'_correction_llm',lambda *args,**kwargs:None)
