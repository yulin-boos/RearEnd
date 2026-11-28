"""Recent observed prices; never interpolate or combine unlike Beijing quotations."""
import asyncio
from datetime import datetime, timezone
from time import monotonic

import httpx

from Market.service import BEIJING_SOURCE, BEIJING_URL, REPORTS_URL, MarketSourceError, ReportLinks, check_market_source, parse_beijing, parse_national


class MarketTrendService:
    def __init__(self, client, publication=None):
        self.publication = publication
        self.client = client
        self.cache = {}
        self.lock = asyncio.Lock()

    async def get(self, scope, name, unit, origin, specification):
        key = (scope, name, unit, origin, specification)
        async with self.lock:
            await check_market_source(self.publication, scope)
            cached = self.cache.get(key)
            if cached and monotonic() - cached[0] < 600:
                return cached[1]
            try:
                points, source, source_url, note = await (self.national(name, unit) if scope == 'national'
                    else self.beijing(name, unit, origin, specification))
            except (httpx.HTTPError, ValueError, TypeError, MarketSourceError) as error:
                if cached:
                    return {**cached[1], 'stale': True}
                raise MarketSourceError('走势数据暂时不可用，请稍后重试') from error
            result = {'scope': scope, 'name': name, 'unit': unit, 'origin': origin,
                      'specification': specification, 'source': source, 'source_url': source_url,
                      'fetched_at': datetime.now(timezone.utc).isoformat(), 'stale': False,
                      'note': note, 'points': points}
            if len(self.cache) >= 64:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (monotonic(), result)
            return result

    async def national(self, name, unit):
        index = await self.client.get(REPORTS_URL)
        index.raise_for_status()
        parser = ReportLinks(); parser.feed(index.text)
        links = {}
        for day, url in sorted(parser.links, reverse=True):
            links.setdefault(day, url)
        if not links:
            raise MarketSourceError('未找到官方价格日报')

        async def read(day, url):
            try:
                date = datetime.strptime(day, '%Y%m%d').strftime('%Y-%m-%d')
                response = await self.client.get(url); response.raise_for_status()
                quote = next((q for q in parse_national(response.text, date) if q.name == name and q.unit == unit), None)
                return {'date': date, 'price': quote.price} if quote else None
            except (httpx.HTTPError, ValueError, TypeError, MarketSourceError):
                return None

        points = await asyncio.gather(*(read(day, url) for day, url in list(links.items())[:7]))
        return sorted((p for p in points if p), key=lambda p: p['date']), '农业农村部市场与信息化司', REPORTS_URL, '最近7期公开日报；缺失日期不补点。'

    async def beijing(self, name, unit, origin, specification):
        async def read(page):
            response = await self.client.get(BEIJING_URL, params={'limit': 20, 'current': page, 'prodName': name})
            response.raise_for_status()
            return parse_beijing(response.json())
        pages = await asyncio.gather(*(read(page) for page in range(1, 5)))
        by_day = {}
        for quote in (quote for page in pages for quote in page):
            if (quote.name, quote.unit, quote.origin, quote.specification) == (name, unit, origin, specification):
                by_day.setdefault(quote.quoted_at, quote.price)
        days = sorted(by_day)[-7:]
        return [{'date': day, 'price': by_day[day]} for day in days], '北京新发地农产品批发市场', BEIJING_SOURCE, '仅匹配相同品名、单位、产地和规格的近期报价；缺失日期不补点。'
