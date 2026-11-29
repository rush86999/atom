"""Native subscription mutations bind one opaque target and keep errors private."""
import asyncio
import logging
from unittest.mock import AsyncMock
import pytest
from integrations.microsoft365_service import Microsoft365Service


def invoke(service,action,target):
    args=('synthetic',target,'2030-01-01T00:00:00Z') if action=='renew_subscription' else ('synthetic',target)
    return asyncio.run(getattr(service,action)(*args))


@pytest.mark.parametrize('action',['renew_subscription','delete_subscription'])
def test_subscription_identifier_remains_one_url_segment(action):
    service=Microsoft365Service(config={})
    service._make_graph_request=AsyncMock(return_value={'status':'success','data':None})
    assert invoke(service,action,'sub/part?x=y#fragment')['status']=='success'
    url=service._make_graph_request.call_args.args[1]
    assert url=='https://graph.microsoft.com/v1.0/subscriptions/sub%2Fpart%3Fx%3Dy%23fragment'


@pytest.mark.parametrize('action',['renew_subscription','delete_subscription'])
def test_provider_exception_text_never_reaches_logs_or_response(action,caplog):
    service=Microsoft365Service(config={});private='synthetic-private-subscription-detail'
    service._make_graph_request=AsyncMock(side_effect=RuntimeError(private))
    with caplog.at_level(logging.ERROR,logger='integrations.microsoft365_service'):
        result=invoke(service,action,'subscription-one')
    assert result['status']=='error'
    assert private not in str(result) and private not in caplog.text
    assert 'RuntimeError' in caplog.text


@pytest.mark.parametrize('action',['renew_subscription','delete_subscription'])
@pytest.mark.parametrize('target',[None,True,'','..','.','bad\nidentifier'])
def test_invalid_subscription_target_refuses_before_native_call(action,target):
    service=Microsoft365Service(config={})
    service._make_graph_request=AsyncMock(return_value={'status':'success','data':None})
    assert invoke(service,action,target)['status']=='error'
    service._make_graph_request.assert_not_called()


@pytest.mark.parametrize('action',['renew_subscription','delete_subscription'])
def test_ordinary_subscription_target_and_204_shape_are_preserved(action):
    service=Microsoft365Service(config={});response={'status':'success','data':None}
    service._make_graph_request=AsyncMock(return_value=response)
    assert invoke(service,action,'subscription-one')==response
    assert service._make_graph_request.call_args.args[1].endswith('/subscriptions/subscription-one')
