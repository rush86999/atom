"""Subscription targets and error diagnostics at a real loopback HTTP boundary."""
import asyncio,logging
from urllib.parse import unquote
import pytest
from aiohttp import web
from integrations.microsoft365_service import Microsoft365Service


async def request(action,*,status=204,body=None):
    seen=[]
    async def serve(inbound):
        seen.append({'raw_path':inbound.raw_path,'query':inbound.query_string})
        return web.Response(status=status,text=body)
    app=web.Application();app.router.add_route('*','/{tail:.*}',serve)
    runner=web.AppRunner(app,access_log=None);await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
    try:
        service=Microsoft365Service(config={})
        port=site._server.sockets[0].getsockname()[1]
        service.base_url=f'http://127.0.0.1:{port}/v1.0'
        target='sub/part?x=y#fragment'
        args=('synthetic',target,'2030-01-01T00:00:00Z') if action=='renew_subscription' else ('synthetic',target)
        result=await getattr(service,action)(*args)
        return result,seen,target
    finally:await runner.cleanup()


@pytest.mark.parametrize('action',['renew_subscription','delete_subscription'])
def test_opaque_subscription_target_survives_actual_http_transport(action):
    result,seen,target=asyncio.run(request(action))
    assert result=={'status':'success','data':None} and len(seen)==1
    assert seen[0]['query']==''
    raw=seen[0]['raw_path'].removeprefix('/v1.0/subscriptions/')
    assert '/' not in raw and unquote(raw)==target


def test_http_error_body_is_not_copied_into_logs(caplog):
    private='synthetic-private-provider-detail'
    with caplog.at_level(logging.ERROR,logger='integrations.microsoft365_service'):
        result,seen,_=asyncio.run(request('delete_subscription',status=403,body=private))
    assert result['status']=='error' and result['code']==403 and len(seen)==1
    assert private not in caplog.text and '403' in caplog.text


def test_development_bypass_logs_method_and_path_without_query_material(monkeypatch,caplog):
    monkeypatch.setenv('ATOM_ENV','development');service=Microsoft365Service(config={})
    private='synthetic-private-mock-detail'
    with caplog.at_level(logging.INFO,logger='integrations.microsoft365_service'):
        result=asyncio.run(service._make_graph_request('GET',
            'https://example.invalid/native?note='+private+'#fragment','fake_token'))
    assert result['status']=='success'
    assert private not in caplog.text and 'GET' in caplog.text and '/native' in caplog.text
