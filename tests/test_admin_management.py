import json

import httpx
from fastapi.testclient import TestClient

from Agent.service import TOOLS
from tests.test_agent import FakeGuard
from tests.test_chat import completion, make_app, settings
from tests.test_market import INDEX, REPORT
from tests.test_roles import first_admin
from tests.test_users import bearer, client, register


def test_management_routes_require_current_admin_role(client):
    admin = bearer(first_admin(client))
    account = register(client).json()
    ordinary = bearer(account)
    role_path = '/api/v1/admin/users/' + account['user']['id'] + '/role'
    assert client.patch(role_path, headers=admin, json={'role': 'admin'}).status_code == 200
    assert client.get('/api/v1/admin/catalog/agent', headers=ordinary).status_code == 200
    assert client.patch(role_path, headers=admin, json={'role': 'user'}).status_code == 200
    for headers, status in [({}, 401), (ordinary, 403)]:
        for section in ('products', 'seedlings', 'market', 'agent'):
            path = '/api/v1/admin/catalog/' + section
            assert client.get(path, headers=headers).status_code == status
            response = client.put(path + '/unknown', headers=headers, json={'enabled': False})
            assert response.status_code == status
            assert response.headers['cache-control'] == 'no-store'
        posts = '/api/v1/admin/community/posts'
        missing = '0' * 32
        assert client.get(posts, headers=headers).status_code == status
        assert client.delete(f'{posts}/{missing}', headers=headers).status_code == status
        assert client.delete(f'{posts}/{missing}/comments/{missing}', headers=headers).status_code == status


def test_product_publication_persists_and_controls_checkout_and_recommendations(client, settings):
    headers = bearer(first_admin(client))
    path = '/api/v1/admin/catalog/products'
    first = client.get(path, headers=headers, params={'limit': 1}).json()
    item = first['items'][0]
    identifier = item['id']
    assert first['total'] > 1 and item['enabled']
    assert client.get(path, headers=headers, params={'offset': 1, 'limit': 1}).json()['items'][0] != item
    assert client.put(path + '/unknown', headers=headers, json={'enabled': False}).status_code == 404
    assert client.put(path + '/' + identifier, headers=headers, json={'enabled': 'false'}).status_code == 422
    assert client.put(path + '/' + identifier, headers=headers, json={'enabled': False}).status_code == 204
    with TestClient(make_app(settings, lambda request: httpx.Response(200, json=completion()))) as restarted:
        result = restarted.get(path, headers=headers, params={'q': identifier}).json()
        assert result['items'] == [dict(item, enabled=False)]
        assert restarted.get('/api/v1/products/' + identifier).status_code == 404
        assert restarted.get('/api/v1/products').json()['total'] == first['total'] - 1
        assert sum(c['count'] for c in restarted.get('/api/v1/products/categories').json()) == first['total'] - 1
        assert identifier not in {p.id for p in restarted.app.state.product_catalog.snapshot()}
        checkout = {'requestId': 'admin-test', 'items': [{'productId': identifier, 'quantity': 1}], 'expectedTotalCents': 0}
        order = restarted.post('/api/v1/orders', headers=headers, json=checkout)
        assert order.status_code == 409 and '下架' in order.text
    assert client.put(path + '/' + identifier, headers=headers, json={'enabled': True}).status_code == 204
    assert client.get('/api/v1/products/' + identifier).status_code == 200


def test_seedlings_publication_updates_suppliers_images_and_agent(client):
    headers = bearer(first_admin(client))
    public = '/api/v1/seedlings/catalog'
    catalog = client.get(public).json()
    offer = catalog['offers'][0]
    path = '/api/v1/admin/catalog/seedlings/' + offer['id']
    assert client.put(path, headers=headers, json={'enabled': False}).status_code == 204
    visible = client.get(public).json()
    assert offer['id'] not in {item['id'] for item in visible['offers']}
    assert client.get(offer['image']).status_code == 404
    for nursery in visible['nurseries']:
        assert offer['image'] not in nursery['images']
        if nursery['name'] == offer['shopName']:
            assert offer['title'] not in nursery['varieties']
    result = client.portal.call(client.app.state.agent.run_tool, 'seedlings', json.dumps({'query': offer['title'][:35]}))
    assert offer['id'] not in {item['id'] for item in result['items']}
    assert client.put(path, headers=headers, json={'enabled': True}).status_code == 204
    assert client.get(public).json() == catalog


def test_market_pauses_cached_quotes_and_trends_and_can_resume(client, monkeypatch):
    async def get(url):
        return httpx.Response(200, request=httpx.Request('GET', url), text=INDEX if url.endswith('index.htm') else REPORT)

    monkeypatch.setattr(client.app.state.market_prices.client, 'get', get)
    headers = bearer(first_admin(client))
    prices = '/api/v1/market-prices'
    trends = '/api/v1/market-trends'
    params = {'scope': 'national', 'name': '猪肉', 'unit': '元/公斤'}
    path = '/api/v1/admin/catalog/market/national'
    assert client.get(prices).status_code == client.get(trends, params=params).status_code == 200
    assert client.put(path, headers=headers, json={'enabled': False}).status_code == 204
    assert client.get(prices).status_code == client.get(trends, params=params).status_code == 503
    result = client.portal.call(client.app.state.agent.run_tool, 'market_prices', '{"scope":"national","query":""}')
    assert '暂停' in result['error']
    assert client.put(path, headers=headers, json={'enabled': True}).status_code == 204
    assert client.get(prices).status_code == client.get(trends, params=params).status_code == 200


def test_agent_tool_controls_affect_offered_and_executed_tools(client, monkeypatch):
    headers = bearer(first_admin(client))
    path = '/api/v1/admin/catalog/agent'
    tools = client.get(path, headers=headers).json()['items']
    assert {item['id'] for item in tools} == {tool['function']['name'] for tool in TOOLS}
    for item in tools:
        assert client.put(path + '/' + item['id'], headers=headers, json={'enabled': False}).status_code == 204
    agent = client.app.state.agent
    assert '停用' in client.portal.call(agent.run_tool, 'farm_supplies', '{}')['error']

    async def unexpected_tool_completion(messages, tools):
        raise AssertionError('No tools should be offered while all tools are disabled')

    monkeypatch.setattr(agent.chat.client, 'complete_tools', unexpected_tool_completion)
    monkeypatch.setattr(agent.chat, 'guard', FakeGuard())
    session = client.post('/api/v1/agent/sessions', headers=headers).json()['session_id']
    response = client.post(f'/api/v1/agent/sessions/{session}/messages', headers=headers, json={'message': '你好'})
    assert response.status_code == 200 and response.json()['tools_used'] == []
    assert client.put(path + '/farm_supplies', headers=headers, json={'enabled': True}).status_code == 204
    assert client.portal.call(agent.run_tool, 'farm_supplies', '{}')['items']


def test_moderator_can_remove_a_comment_or_another_users_post(client):
    admin = bearer(first_admin(client))
    author = bearer(register(client).json())
    posts = '/api/v1/community/posts'
    post = client.post(posts, headers=author, data={'content': '农事分享'}).json()
    path = posts + '/' + post['id']
    admin_path = path.replace('/community/', '/admin/community/')
    comment = client.post(path + '/comments', headers=author, json={'content': '一条评论'}).json()['comments'][0]
    assert client.get('/api/v1/admin/community/posts', headers=admin).json()['posts'][0]['id'] == post['id']
    assert client.delete(admin_path + '/comments/' + comment['id'], headers=admin).status_code == 204
    assert client.get(path + '/comments').json()['comments'] == []
    assert client.get(posts).json()['posts'][0]['comments'] == 0
    assert client.delete(admin_path, headers=admin).status_code == 204
    assert client.get(posts).json()['posts'] == []
