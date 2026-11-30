"""Versioned ordinary review binds the viewed state and original retry."""
import pytest
from core.auto_dev.models import SkillCandidate
from core.models import AuditLog
from tests.test_reviewed_skill_apply_authority import memory_env, _reviewed_env
from tests.test_reviewed_executable_skill import review_env, _autodev_client, _pending_candidate


def view(client, status='pending'):
    response = client.get('/api/autodev/candidates', params={'status': status})
    assert response.status_code == 200, response.text
    return response.json()['data']['candidates'][0]['review_version']


@pytest.mark.parametrize('decision', ['approve', 'reject'])
def test_versioned_decision_reconciles_original_view_not_current_view(review_env, decision):
    env = review_env
    row = _pending_candidate(env, name='version_retry')
    client = _autodev_client(env, user=env['user'])
    original_view = view(client)
    url = f'/api/autodev/skills/{row.id}/{decision}'
    params = {'operation_id': 'version-retry', 'expected_review_version': original_view}
    first = client.post(url, params=params)
    assert first.status_code == 200, first.text
    receipt = first.json()['data']
    assert receipt['reviewed_version'] == original_view
    current_view = view(client, 'validated' if decision == 'approve' else 'rejected')
    assert current_view != original_view
    replay = client.post(url, params=params)
    assert replay.status_code == 200, replay.text
    assert replay.json()['data']['already_applied'] is True
    assert replay.json()['data']['reviewed_version'] == original_view
    assert replay.json()['data']['audit_id'] == receipt['audit_id']
    changed = client.post(url, params={**params, 'expected_review_version': current_view})
    assert changed.status_code == 409, changed.text
    with env['factory']() as fresh: assert fresh.query(AuditLog).count() == 1


@pytest.mark.parametrize('decision', ['approve', 'reject'])
def test_peer_edit_after_view_is_refused_without_receipt(review_env, decision):
    env = review_env
    row = _pending_candidate(env, name='version_peer')
    client = _autodev_client(env, user=env['user'])
    version = view(client)
    with env['factory']() as peer:
        peer.get(SkillCandidate, row.id).generated_code += '\n# peer material edit'
        peer.commit()
    response = client.post(f'/api/autodev/skills/{row.id}/{decision}', params={
        'operation_id': 'version-peer', 'expected_review_version': version})
    assert response.status_code == 409, response.text
    with env['factory']() as fresh:
        saved = fresh.get(SkillCandidate, row.id)
        assert saved.validation_status == 'pending'
        assert saved.generated_code.endswith('# peer material edit')
        assert fresh.query(AuditLog).count() == 0
