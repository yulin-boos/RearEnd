import asyncio
from time import monotonic

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from API.errors import register_error_handlers
from API.routes.market import router
from Market.service import MarketPriceService, MarketSourceError, parse_beijing, parse_national, parse_report_links


INDEX = '''<a href="https://evil.example/202611/t20261111_1.htm">农产品批发价格200指数</a>
<a href="./202611/t20261110_123.htm">11月10日：“农产品批发价格200指数”</a>'''
REPORT = '''<div>全国农产品批发市场猪肉平均价格为14.81元/公斤，比昨天上升0.8%；
牛肉73.74元/公斤，比昨天上升0.1%；羊肉67.73元/公斤，与昨天持平；
鸡蛋9.53元/公斤，比昨天下降0.8%；白条鸡17.03元/公斤。
重点监测的28种蔬菜平均价格为4.06元/公斤，6种水果平均价格为6.70元/公斤。
鲫鱼19.05元/公斤，鲤鱼13.93元/公斤，白鲢鱼10.29元/公斤，大带鱼42.12元/公斤。
今日，国内价格涨跌排名黄瓜4.5%。</div>'''


def market_row(**updates):
    row = {"prodName": "番茄", "unitInfo": "斤", "pubDate": "2026-11-10 00:00:00",
           "lowPrice": "2.0", "avgPrice": "2.5", "highPrice": "3.0", "place": "河北", "specInfo": "普通"}
    row.update(updates)
    return row


def test_national_official_report_and_host_allowlist():
    day, url = parse_report_links(INDEX)
    assert day == "2026-11-10" and url == "https://scs.moa.gov.cn/jcyj/202611/t20261110_123.htm"
    quotes = parse_national(REPORT, day)
    assert len(quotes) == 11
    assert (quotes[0].name, quotes[0].price, quotes[0].unit, quotes[0].change) == ("猪肉", 14.81, "元/公斤", "比昨天上升0.8%")
    assert next(q for q in quotes if q.name == "28种蔬菜").price == 4.06
    assert all(q.name != "黄瓜" for q in quotes)
    with pytest.raises(MarketSourceError):
        parse_report_links('<a href="https://evil.example/jcyj/202611/t20261110_123.htm">农产品批发价格200指数</a>')
    with pytest.raises(MarketSourceError):
        parse_national("<p>数据已变</p>", day)


def test_beijing_units_dates_and_invalid_prices():
    rows = [market_row(), market_row(prodName="异常", lowPrice="9"), market_row(prodName="无日期", pubDate="2026-99-99")]
    quotes = parse_beijing({"list": rows})
    assert len(quotes) == 1
    assert (quotes[0].name, quotes[0].price, quotes[0].unit, quotes[0].quoted_at) == ("番茄", 2.5, "元/斤", "2026-11-10")
    assert parse_beijing({"list": []}) == []
    with pytest.raises(MarketSourceError):
        parse_beijing({"list": [market_row(avgPrice="not-a-number")]})


def test_cache_and_explicit_stale_fallback():
    async def scenario():
        broken = False
        calls = []

        def handler(request):
            calls.append(str(request.url))
            if broken:
                return httpx.Response(503)
            if request.url.path.endswith("index.htm"):
                return httpx.Response(200, text=INDEX)
            return httpx.Response(200, text=REPORT)

        service = MarketPriceService(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        try:
            first = await service.get("national")
            assert not first.stale and first.as_of == "2026-11-10" and len(calls) == 2
            assert (await service.get("national")) == first and len(calls) == 2
            service.cache[("national", "", 1)] = (monotonic() - 601, first)
            broken = True
            fallback = await service.get("national")
            assert fallback.stale and fallback.fetched_at == first.fetched_at and fallback.as_of == first.as_of
            with pytest.raises(MarketSourceError):
                await service.get("national", "unseen")
        finally:
            await service.close()

    asyncio.run(scenario())


def test_api_search_pagination_and_unavailable_response():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("getPriceData.html"):
            return httpx.Response(200, json={"list": [market_row()]})
        return httpx.Response(503)

    service = MarketPriceService(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app = FastAPI()
    app.state.market_prices = service
    register_error_handlers(app)
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get('/api/v1/market-prices', params={"scope": "beijing", "query": "番茄", "page": 2})
        assert response.status_code == 200
        assert response.json()["quotes"][0]["unit"] == "元/斤"
        assert seen[-1].url.params["prodName"] == "番茄" and seen[-1].url.params["current"] == "2"
        assert client.get('/api/v1/market-prices', params={"scope": "unknown"}).status_code == 422
        unavailable = client.get('/api/v1/market-prices', params={"scope": "national"})
        assert unavailable.status_code == 503 and unavailable.json()["error"]["code"] == "market_source_unavailable"
    asyncio.run(service.close())
