import asyncio
import httpx
from Market.trends import MarketTrendService
from tests.test_market import INDEX, REPORT, market_row


def test_national_trend_uses_only_official_reports_and_actual_observations():
    index = INDEX + '<a href="./202611/t20261109_122.htm">农产品批发价格200指数</a>'
    def handler(request):
        if request.url.path.endswith('index.htm'):
            return httpx.Response(200, text=index)
        return httpx.Response(200, text=REPORT.replace('14.81', '14.50' if '20261109' in request.url.path else '14.81'))
    async def scenario():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler)); service = MarketTrendService(client)
        result = await service.get('national', '猪肉', '元/公斤', '', '')
        assert result['points'] == [{'date': '2026-11-09', 'price': 14.5}, {'date': '2026-11-10', 'price': 14.81}]
        await client.aclose()
    asyncio.run(scenario())


def test_beijing_trend_never_merges_different_origin_spec_or_units():
    rows = [market_row(), market_row(pubDate='2026-11-09 00:00:00', avgPrice='2.2'),
            market_row(pubDate='2026-11-08 00:00:00', place='山东'),
            market_row(pubDate='2026-11-07 00:00:00', specInfo='精品')]
    def handler(request):
        return httpx.Response(200, json={'list': rows if request.url.params['current'] == '1' else []})
    async def scenario():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler)); service = MarketTrendService(client)
        result = await service.get('beijing', '番茄', '元/斤', '河北', '普通')
        assert [point['date'] for point in result['points']] == ['2026-11-09', '2026-11-10']
        await client.aclose()
    asyncio.run(scenario())
