"""Subscription failure results retain HTTP identity without private provider text."""
import asyncio
from unittest.mock import AsyncMock
import pytest
from integrations.microsoft365_service import Microsoft365Service
from tests.test_microsoft365_subscription_wire_contract import request


@pytest.mark.parametrize('action,message',[
    ('create_subscription','Create subscription failed'),
    ('renew_subscription','Renew subscription failed'),
    ('delete_subscription','Delete subscription failed')])
def test_subscription_failure_result_retains_code_not_provider_material(action,message):
    service=Microsoft365Service(config={});private='synthetic-private-result-detail'
    service._make_graph_request=AsyncMock(return_value={'status':'error','code':403,
        'message':private,'debug':{'nested':private}})
    if action=='create_subscription':args=('synthetic','/me/messages','created','https://example.invalid/callback','2030-01-01T00:00:00Z')
    elif action=='renew_subscription':args=('synthetic','subscription-one','2030-01-01T00:00:00Z')
    else:args=('synthetic','subscription-one')
    result=asyncio.run(getattr(service,action)(*args))
    assert result=={'status':'error','code':403,'message':message}
    assert private not in str(result)


def test_real_http_failure_result_does_not_return_private_provider_body():
    private='synthetic-private-wire-result'
    result,seen,_=asyncio.run(request('delete_subscription',status=403,body=private))
    assert len(seen)==1 and result=={'status':'error','code':403,'message':'Delete subscription failed'}
    assert private not in str(result)
