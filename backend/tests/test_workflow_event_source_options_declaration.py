"""Generic source eligibility follows the adapter's selected declaration.

The persisted mail digest is untouched; only eligibility is projected from the
same ``registration_options`` value that enrollment already selected.
"""
import pytest
from core import workflow_event_source_registration as registry
from tests.test_workflow_event_source_catchup import catchup_world, document
from tests.test_workflow_event_source_http import http_world
from tests.test_workflow_event_source_enrollment import enrollment_world
from tests.test_workflow_event_source_registration import source_world
from tests.test_workflow_event_reservation import event_db


class _Declared:
    def __init__(self, options):
        self.registration_options = options


@pytest.mark.parametrize('declared,stored,expected', [
    ({'message_id_type': 'immutable'}, {'message_id_type': 'immutable'}, True),
    ({'message_id_type': 'future-mode'}, {'message_id_type': 'future-mode'}, True),
    ({'message_id_type': 'immutable'}, {'message_id_type': 'mutable'}, False),
    ({'message_id_type': 'immutable'}, {'message_id_type': 'immutable', 'extra': 1}, False),
    ({'message_id_type': 'immutable'}, {}, False),
    ({'message_id_type': 'immutable'}, None, False),
    ({'message_id_type': 'immutable'}, 'immutable', False),
    ({'message_id_type': 1}, {'message_id_type': True}, False),
    ({}, {'message_id_type': 'immutable'}, False),
    (None, {'message_id_type': 'immutable'}, False),
])
def test_persisted_options_must_exactly_match_selected_declaration(declared, stored, expected):
    current = {'source_options': stored} if stored is not None else {}
    before = dict(current)
    assert registry.source_options_match(current, _Declared(declared)) is expected
    assert current == before


def test_adapter_without_a_declaration_is_refused():
    assert registry.source_options_match(
        {'source_options': {'message_id_type': 'immutable'}}, object()) is False


def test_catchup_refuses_changed_declaration_without_touching_stored_digest(catchup_world, monkeypatch):
    _, factory, provider, adapter, _, _, run = catchup_world
    current = document(factory)
    monkeypatch.setattr(adapter, 'registration_options', {'message_id_type': 'future-mode'})
    calls = list(provider['calls'])
    assert run() == {'status': 'unsupported'}
    assert document(factory) == current and provider['calls'] == calls


def test_status_replacement_flag_requires_the_selected_declaration(catchup_world, monkeypatch):
    from tests.test_workflow_event_source_replacement import removed
    from tests.test_workflow_event_source_status import public
    client, _, provider, adapter, _, _, _ = catchup_world
    removed(catchup_world)
    monkeypatch.setattr(adapter, 'registration_options', {'message_id_type': 'future-mode'})
    calls = list(provider['calls'])
    view = public(client)
    assert view['delivery_status'] == 'recovery_required'
    assert view.get('replacement_allowed') is not True
    assert provider['calls'] == calls


def test_status_recovery_restart_flag_requires_the_selected_declaration(catchup_world, monkeypatch):
    from tests.test_workflow_event_source_recovery import ready
    from tests.test_workflow_event_source_status import public
    client, _, provider, adapter, _, _, _ = catchup_world
    ready(catchup_world)
    monkeypatch.setattr(adapter, 'registration_options', {'message_id_type': 'future-mode'})
    calls = list(provider['calls'])
    view = public(client)
    assert view.get('recovery_restart_allowed') is not True
    assert provider['calls'] == calls


def test_recovery_refuses_changed_declaration(catchup_world, monkeypatch):
    from tests.test_workflow_event_source_recovery import ready, recover
    from tests.test_workflow_event_source_status import fingerprint
    body = ready(catchup_world)
    _, factory, provider, adapter, _, _, _ = catchup_world
    monkeypatch.setattr(adapter, 'registration_options', {'message_id_type': 'future-mode'})
    before = fingerprint(factory)
    calls = list(provider['calls'])
    response = recover(catchup_world, body)
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'SOURCE_RECOVERY_NOT_AVAILABLE'
    assert fingerprint(factory) == before and provider['calls'] == calls


def test_transport_refuses_changed_declaration(catchup_world, monkeypatch):
    from tests.test_workflow_event_source_replacement import removed, replace
    from tests.test_workflow_event_source_status import fingerprint
    body = removed(catchup_world)
    _, factory, provider, adapter, _, _, _ = catchup_world
    monkeypatch.setattr(adapter, 'registration_options', {'message_id_type': 'future-mode'})
    before = fingerprint(factory)
    posts = sum(call[0] == 'POST' for call in provider['calls'])
    response = replace(catchup_world, body)
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'SOURCE_TRANSPORT_NOT_AVAILABLE'
    assert fingerprint(factory) == before
    assert sum(call[0] == 'POST' for call in provider['calls']) == posts
