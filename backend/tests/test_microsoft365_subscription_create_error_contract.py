"""All subscription mutation entrypoints keep exception material private."""
import asyncio,logging
from unittest.mock import AsyncMock
from integrations.microsoft365_service import Microsoft365Service

def test_create_subscription_does_not_log_private_exception_material(caplog):
    service=Microsoft365Service(config={});private='synthetic-private-create-detail'
    service._make_graph_request=AsyncMock(side_effect=RuntimeError(private))
    with caplog.at_level(logging.ERROR,logger='integrations.microsoft365_service'):
        result=asyncio.run(service.create_subscription('synthetic','/me/messages','created',
            'https://example.invalid/callback','2030-01-01T00:00:00Z'))
    assert result=={'status':'error','message':'Create subscription failed'}
    assert private not in caplog.text and 'RuntimeError' in caplog.text
