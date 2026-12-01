"""Read-only return-category observer; no authority or data substitutions."""
import functools
import json
import pytest

@pytest.fixture(autouse=True)
def observe_scope_return_categories(monkeypatch):
    from api import agent_routes
    from core import canvas_coordination_execution, canvas_run_resource, information_wait
    targets=[(agent_routes,'_admission_receipt_metadata'),
             (agent_routes,'_admitted_execution_scope'),
             (agent_routes,'_trusted_execution_context'),
             (canvas_coordination_execution,'coordination_binding_matches'),
             (canvas_run_resource,'admitted_canvas_matches'),
             (information_wait,'actor_authority_reason')]
    for module,name in targets:
        original=getattr(module,name)
        def wrap(original=original,name=name):
            @functools.wraps(original)
            def traced(*args,**kwargs):
                value=original(*args,**kwargs)
                print('SCOPE_RETURN '+json.dumps({'function':name,'kind':type(value).__name__,
                    'none':value is None,'false':value is False,'reason':value if name=='actor_authority_reason' else None}))
                return value
            return traced
        monkeypatch.setattr(module,name,wrap())
