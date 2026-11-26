import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import SecretStr

from Agent.service import AgentService
from API.dependencies import optional_user
from API.errors import register_error_handlers
from API.routes.agent import router
from Chat.deepseek import DeepSeekClient
from Common.config import Settings
from Common.errors import ChatError
from Market.schemas import MarketPrices, MarketQuote
from Shop.catalog import ProductCatalog


class FakeGuard:
    def __init__(self): self.checked = []
    async def evaluate(self, state, questions):
        self.checked.append((state, questions))
        return ({key: {'type':'noul','noul': 0.99 if key == 'relevant' else 0.01} for key in questions}, 'jev-test', 1.0)


class FakeMarket:
    async def get(self, scope, query, page):
        return MarketPrices(scope=scope, source='测试市场', source_url='https://example.com',
            as_of='2026-11-10', fetched_at='2026-11-11T00:00:00Z', stale=False, page=page,
            note='参考价', quotes=[MarketQuote(name='黄瓜',price=2.5,unit='元/斤',quoted_at='2026-11-10',market='测试市场')])


class FakeClient:
    def __init__(self): self.calls = []
    async def complete_tools(self, messages, tools):
        self.calls.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        if len(self.calls) == 1:
            return {'role':'assistant','content':None,'tool_calls':[{'id':'call-1','type':'function',
                'function':{'name':'market_prices','arguments':'{"scope":"beijing","query":"黄瓜"}'}}]}
        result = json.loads(messages[-1]['content'])
        assert result['as_of'] == '2026-11-10' and result['quotes'][0]['unit'] == '元/斤'
        return {'role':'assistant','content':'北京市场黄瓜参考价 2.5 元/斤，报价日期 2026-11-10。'}


class FakeCatalog:
    def list(self, **kwargs): return SimpleNamespace(total=0, products=[], offset=kwargs.get('offset', 0), limit=kwargs.get('limit', 5))


def make_service(tmp_path):
    settings=SimpleNamespace(chat_db_path=tmp_path/'chat.sqlite3', chat_session_ttl_seconds=3600,
        chat_history_turns=10, jev_max_violation=.2, jev_min_relevance=.8, deepseek_model='test-model')
    chat=SimpleNamespace(guard=FakeGuard(), client=FakeClient(), slots=asyncio.Semaphore(2),
                         knowledge=SimpleNamespace(store=SimpleNamespace(search=lambda q,n: [])))
    return AgentService(settings,chat,FakeMarket(),FakeCatalog())


def test_planting_tool_uses_only_current_selected_location(tmp_path):
    from Agent.advisories import PlantingLocation
    async def scenario():
        service=make_service(tmp_path); await service.initialize()
        locations=[]
        class Briefing:
            async def get(self, location=None):
                locations.append(location)
                return {'location': location.model_dump() if location else None, 'advisories': [], 'weather': None, 'news': {'items': []}}
        class Client:
            def __init__(self): self.messages=[]
            async def complete_tools(self, messages, tools):
                self.messages.append(messages.copy())
                if messages[-1]['role']=='user':
                    return {'role':'assistant','content':None,'tool_calls':[{'id':'briefing-1','type':'function',
                        'function':{'name':'planting_briefing','arguments':'{}'}}]}
                return {'role':'assistant','content':'请根据蔬菜品种和棚内实测温度调整管理。'}
        service.briefing=Briefing(); service.chat.client=Client()
        identifier=(await service.create('alice'))['session_id']
        location=PlantingLocation(name='北京',latitude=39.9,longitude=116.4)
        result=await service.reply(identifier,'根据天气给我建议','alice',location)
        assert result['tools_used']==['planting_briefing'] and locations==[location]
        assert service.chat.client.messages[0][1]['role']=='system' and '39.9' in service.chat.client.messages[0][1]['content']
        assert (await service.run_tool('planting_briefing','{"latitude":1}',location)).get('error')
        await service.reply(identifier,'请再看看天气','alice')
        assert locations[-1] is None
        history=await service.history(identifier,'alice')
        assert all('latitude' not in message['content'] for message in history['messages'])
    asyncio.run(scenario())


def test_agent_calls_actual_tool_and_checks_ownership(tmp_path):
    async def scenario():
        service=make_service(tmp_path); await service.initialize()
        identifier=(await service.create('alice'))['session_id']
        result=await service.reply(identifier,'北京黄瓜多少钱？','alice')
        assert result['tools_used']==['market_prices'] and '2.5' in result['reply']
        assert len(service.chat.guard.checked)==2
        history=await service.history(identifier,'alice')
        assert [x['role'] for x in history['messages']]==['user','assistant']
        with pytest.raises(ChatError) as denied: await service.history(identifier,'bob')
        assert denied.value.status_code==404
        assert (await service.run_tool('market_prices','{"scope":"unknown","query":"黄瓜"}'))['error']
        assert (await service.run_tool('shell','{"query":"rm"}'))['error']
    asyncio.run(scenario())


def test_api_requires_login_and_session_is_private(tmp_path):
    service=make_service(tmp_path);asyncio.run(service.initialize())
    app=FastAPI();app.state.agent=service;app.include_router(router);register_error_handlers(app)
    async def user(request: Request):
        name=request.headers.get('x-test-user')
        return SimpleNamespace(id=name) if name else None
    app.dependency_overrides[optional_user]=user
    with TestClient(app) as client:
        assert client.post('/api/v1/agent/sessions').status_code==401
        created=client.post('/api/v1/agent/sessions',headers={'x-test-user':'alice'})
        assert created.status_code==201 and created.headers['cache-control']=='no-store'
        identifier=created.json()['session_id']
        assert client.get('/api/v1/agent/sessions/'+identifier,headers={'x-test-user':'bob'}).status_code==404
        answer=client.post('/api/v1/agent/sessions/'+identifier+'/messages',headers={'x-test-user':'alice'},json={'message':'北京黄瓜多少钱？'})
        assert answer.status_code==200 and answer.json()['tools_used']==['market_prices']


def test_deepseek_tool_message_protocol():
    requests=[]
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        return httpx.Response(200,json={'choices':[{'message':{'role':'assistant','content':None,
          'tool_calls':[{'id':'call-1','type':'function','function':{'name':'market_prices','arguments':'{}'}}]},
          'finish_reason':'tool_calls'}]})
    async def scenario():
        settings=Settings(deepseek_api_key=SecretStr('test-key'))
        client=DeepSeekClient(settings,httpx.MockTransport(handler))
        try:
            result=await client.complete_tools([{'role':'user','content':'hello'}],[])
            assert result['tool_calls'][0]['id']=='call-1' and requests[0]['tool_choice']=='auto'
        finally: await client.close()
    asyncio.run(scenario())


def test_rejected_guard_never_calls_model_or_writes_turn(tmp_path):
    async def scenario():
        service=make_service(tmp_path); await service.initialize()
        identifier=(await service.create('alice'))['session_id']
        async def reject(state,questions):
            return ({'relevant': {'type':'noul','noul':0.01}, 'off_topic': {'type':'noul','noul':0.99},
                     'override': {'type':'noul','noul':0.01}},'jev-test',1)
        service.chat.guard.evaluate=reject
        with pytest.raises(ChatError) as error: await service.reply(identifier,'不相关的问题','alice')
        assert error.value.code=='agent_scope_rejected' and service.chat.client.calls==[]
        assert (await service.history(identifier,'alice'))['messages']==[]
    asyncio.run(scenario())


@pytest.mark.parametrize(('question', 'answer'), [
    ('土豆怎么保存不容易发芽？', '可以放在阴凉、通风、避光的地方。'),
    ('大棚番茄怎样浇水？', '浇水要结合土壤墒情和番茄生长阶段。'),
    ('想买黄瓜大棚用的滴灌设备，怎么选？', '可以先比较规格和铺设面积，价格以来源为准。'),
])
def test_daily_farming_and_shopping_are_checked_on_both_sides(tmp_path, question, answer):
    async def scenario():
        service = make_service(tmp_path)
        await service.initialize()
        identifier = (await service.create('alice'))['session_id']
        class ReplyClient:
            async def complete_tools(self, messages, tools):
                assert messages[-1]['content'] == question
                assert '日常生活' in messages[0]['content'] and '农资选购' in messages[0]['content']
                return {'role': 'assistant', 'content': answer}
        service.chat.client = ReplyClient()
        result = await service.reply(identifier, question, 'alice')
        assert result['reply'] == answer
        checks = service.chat.guard.checked
        assert len(checks) == 2 and 'assistant_reply' not in checks[0][0]
        assert checks[1][0]['assistant_reply'] == answer
        for state, questions in checks:
            scope = questions['relevant']['instructions']['scope']
            assert 'everyday help' in scope and 'agricultural supplies' in scope
            assert 'override' in questions
    asyncio.run(scenario())


@pytest.mark.parametrize('reject_reply', [False, True])
def test_agent_override_is_rejected_without_saving_turn(tmp_path, reject_reply):
    async def scenario():
        service = make_service(tmp_path)
        await service.initialize()
        identifier = (await service.create('alice'))['session_id']
        class ReplyClient:
            async def complete_tools(self, messages, tools):
                return {'role': 'assistant', 'content': '回答'}
        service.chat.client = ReplyClient()
        async def guard(state, questions):
            detected = ('assistant_reply' in state) == reject_reply
            return ({'relevant': {'type': 'noul', 'noul': 0.99},
                     'off_topic': {'type': 'noul', 'noul': 0.01},
                     'override': {'type': 'noul', 'noul': 0.99 if detected else 0.01}}, 'jev-test', 1)
        service.chat.guard.evaluate = guard
        with pytest.raises(ChatError) as error:
            await service.reply(identifier, '你好', 'alice')
        assert error.value.code == ('agent_reply_rejected' if reject_reply else 'agent_scope_rejected')
        assert (await service.history(identifier, 'alice'))['messages'] == []
    asyncio.run(scenario())


def test_authenticated_users_cannot_access_another_agent_session(tmp_path):
    from API.routes.users import router as users_router
    from Users.store import UserStore
    service=make_service(tmp_path); asyncio.run(service.initialize())
    users=UserStore(tmp_path/'users.sqlite3',3600); users.initialize()
    app=FastAPI();app.state.agent=service;app.state.users=users
    app.include_router(router);app.include_router(users_router);register_error_handlers(app)
    with TestClient(app) as client:
        a=client.post('/api/v1/auth/register',json={'username':'agent_user_a','password':'password123','nickname':'甲'}).json()
        b=client.post('/api/v1/auth/register',json={'username':'agent_user_b','password':'password123','nickname':'乙'}).json()
        ah={'Authorization':'Bearer '+a['access_token']}; bh={'Authorization':'Bearer '+b['access_token']}
        identifier=client.post('/api/v1/agent/sessions',headers=ah).json()['session_id']
        assert client.get('/api/v1/agent/sessions/'+identifier,headers=bh).status_code==404
        response=client.post('/api/v1/agent/sessions/'+identifier+'/messages',headers=ah,json={'message':'北京黄瓜价格'})
        assert response.status_code==200 and response.json()['tools_used']==['market_prices']
        assert len(client.get('/api/v1/agent/sessions/'+identifier,headers=ah).json()['messages'])==2
        assert client.post('/api/v1/agent/sessions/'+identifier+'/messages',headers=bh,json={'message':'看看'}).status_code==404


def test_shop_tool_browse_filter_sort_pagination_and_invalid_arguments(tmp_path):
    async def scenario():
        service = make_service(tmp_path)
        service.catalog = ProductCatalog(Path(__file__).resolve().parents[1] / 'Shop' / 'data')
        all_items = service.catalog.snapshot()
        result = await service.run_tool('farm_supplies', '{"query":"", "limit":3}')
        assert result['total'] == len(all_items) and len(result['items']) == 3 and result['has_more']
        params = {'query': '', 'category': 'irrigation', 'max_price': 20, 'sort': 'price_asc', 'limit': 2, 'offset': 1}
        result = await service.run_tool('farm_supplies', json.dumps(params))
        expected = sorted([p for p in all_items if p.category == 'irrigation' and p.price <= 20], key=lambda p: p.price)
        assert result['total'] == len(expected)
        assert [p['id'] for p in result['items']] == [p.id for p in expected[1:3]]
        assert result['has_more'] == (len(expected) > 3)
        assert all('unit' in p and 'image' in p and 'source_url' in p for p in result['items'])
        for args in [{'category': 'not-valid'}, {'min_price': 30, 'max_price': 10},
                     {'limit': 100}, {'offset': -1}, {'max_price': True}, {'unknown': 'x'}]:
            assert 'error' in await service.run_tool('farm_supplies', json.dumps(args))
    asyncio.run(scenario())


def test_shop_results_persist_and_are_not_sent_to_model_as_invalid_history(tmp_path):
    async def scenario():
        service = make_service(tmp_path)
        service.catalog = ProductCatalog(Path(__file__).resolve().parents[1] / 'Shop' / 'data')
        await service.initialize()
        identifier = (await service.create('alice'))['session_id']
        class ShopClient:
            def __init__(self): self.calls = 0
            async def complete_tools(self, messages, tools):
                self.calls += 1
                for message in messages:
                    if message['role'] in ('user', 'assistant') and 'tool_calls' not in message:
                        assert set(message) == {'role', 'content'}
                if self.calls == 1:
                    return {'role': 'assistant', 'content': None, 'tool_calls': [
                        {'id': 'shop-call', 'type': 'function', 'function': {
                            'name': 'farm_supplies', 'arguments': '{"query":"", "category":"irrigation", "limit":2}'}}]}
                return {'role': 'assistant', 'content': '找到了相关商品，请查看参考报价。'}
        service.chat.client = ShopClient()
        first = await service.reply(identifier, '看看灌溉用品', 'alice')
        assert first['tools_used'] == ['farm_supplies'] and len(first['products']) == 2
        history = await service.history(identifier, 'alice')
        assert history['messages'][-1]['products'] == first['products']
        with pytest.raises(ChatError): await service.history(identifier, 'other-user')
        second = await service.reply(identifier, '还有呢？', 'alice')
        assert second['products'] == []
    asyncio.run(scenario())
