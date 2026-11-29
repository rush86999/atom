"""Strict consent and server-owned cutoff for explicit legacy upgrades."""
import pytest
from pydantic import ValidationError
from core.workflow_event_source_routes import ContractUpgradeRequest


def material():
    return dict(registration_id='opaque-original-registration', expected_contract_version=0,
                acknowledge_history_gap=True, history_mode='from_now')


def test_explicit_consent_preserves_identity():
    assert ContractUpgradeRequest.model_validate(material()).model_dump() == material()


@pytest.mark.parametrize('field,value', [
    ('expected_contract_version', False), ('expected_contract_version', True),
    ('expected_contract_version', '0'), ('expected_contract_version', 0.0),
    ('expected_contract_version', 1), ('expected_contract_version', -1),
    ('acknowledge_history_gap', False), ('acknowledge_history_gap', 1),
    ('acknowledge_history_gap', 'true'), ('history_mode', 'replay_history'),
    ('history_mode', None), ('registration_id', ''), ('registration_id', '  '),
    ('registration_id', 'id\n'), ('registration_id', 123)])
def test_invalid_consent(field, value):
    body = material(); body[field] = value
    with pytest.raises(ValidationError): ContractUpgradeRequest.model_validate(body)


@pytest.mark.parametrize('field', ['cutoff', 'activated_at', 'tenant_id', 'workspace_id',
                                  'user_id', 'provider_subscription_id', 'callback_url'])
def test_server_owned_material(field):
    body = material(); body[field] = 'caller-selected'
    with pytest.raises(ValidationError): ContractUpgradeRequest.model_validate(body)


@pytest.mark.parametrize('field', list(material()))
def test_required_consent(field):
    body = material(); del body[field]
    with pytest.raises(ValidationError): ContractUpgradeRequest.model_validate(body)
