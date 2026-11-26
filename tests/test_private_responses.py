"""Private responses must not be retained by browsers or shared HTTP caches."""
import httpx
from fastapi.testclient import TestClient

from tests.test_chat import make_app, recognize, settings
from tests.test_guidance import guided_completion


def test_unexpected_private_errors_are_generic_and_not_cached():
    from fastapi import FastAPI
    from API.errors import register_error_handlers
    from API.middleware import PrivateResponseMiddleware
    app=FastAPI();app.add_middleware(PrivateResponseMiddleware);register_error_handlers(app)
    @app.get('/api/v1/agent/failing-test-only')
    def fail(): raise RuntimeError('private internal detail')
    with TestClient(app, raise_server_exceptions=False) as client:
        response=client.get('/api/v1/agent/failing-test-only')
        assert response.status_code==500
        assert response.headers.get('cache-control')=='no-store'
        assert response.json()['error']['message']=='服务暂时异常，请稍后重试'
        assert 'private internal detail' not in response.text


def test_guidance_and_private_errors_disable_caching(settings):
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=guided_completion()))) as client:
        identifier = recognize(client, auto_analyze="false").json()["request_id"]
        generated = client.post("/api/v1/chat/guidance", json={"recognition_id": identifier})
        saved = client.get("/api/v1/chat/guidance/" + identifier)
        missing = client.get("/api/v1/chat/guidance/" + "f" * 32)
        invalid = client.post("/api/v1/chat", json={"message": "missing identifier"})
        assert [response.status_code for response in [generated, saved, missing, invalid]] == [200, 200, 404, 422]
        for response in [generated, saved, missing, invalid]:
            assert response.headers.get("cache-control") == "no-store"
