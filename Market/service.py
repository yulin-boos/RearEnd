import asyncio
from datetime import datetime, timezone
from html.parser import HTMLParser
import math
import re
from time import monotonic
from urllib.parse import urljoin, urlparse

import httpx

from Market.schemas import MarketPrices, MarketQuote

REPORTS_URL = "https://scs.moa.gov.cn/jcyj/index.htm"
BEIJING_URL = "http://www.xinfadi.com.cn/getPriceData.html"
BEIJING_SOURCE = "http://www.xinfadi.com.cn/priceDetail.html"
REPORT_PATH = re.compile(r"^/jcyj/\d{6}/t(\d{8})_\d+\.htm$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
NATIONAL_ITEMS = ("猪肉", "牛肉", "羊肉", "鸡蛋", "白条鸡", "28种蔬菜", "6种水果", "鲫鱼", "鲤鱼", "白鲢鱼", "大带鱼")


class MarketSourceError(Exception):
    pass


async def check_market_source(publication, scope):
    if publication and scope in await asyncio.to_thread(publication.disabled, 'market'):
        raise MarketSourceError('管理员已暂停此行情来源')


class ReportLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.current = {"href": dict(attrs).get("href", ""), "text": ""}

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            if "农产品批发价格200指数" in self.current["text"]:
                url = urljoin(REPORTS_URL, self.current["href"])
                parsed = urlparse(url)
                match = REPORT_PATH.fullmatch(parsed.path)
                if parsed.scheme == "https" and parsed.netloc == "scs.moa.gov.cn" and match and not parsed.query:
                    self.links.append((match.group(1), url))
            self.current = None


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.ignored += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.ignored:
            self.ignored -= 1

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def parse_report_links(html: str) -> tuple[str, str]:
    parser = ReportLinks()
    parser.feed(html)
    if not parser.links:
        raise MarketSourceError("未找到官方价格日报")
    day, url = max(parser.links)
    return datetime.strptime(day, "%Y%m%d").strftime("%Y-%m-%d"), url


def parse_national(html: str, day: str) -> list[MarketQuote]:
    parser = TextParser()
    parser.feed(html)
    text = re.sub(r"\s+", "", "".join(parser.parts))
    start = text.find("全国农产品批发市场")
    end = text.find("今日，国内", start)
    if start < 0:
        raise MarketSourceError("官方日报格式发生变化")
    section = text[start:end if end > start else start + 4000]
    quotes = []
    for name in NATIONAL_ITEMS:
        pattern = re.escape(name) + r"(?:平均价格为)?(\d+(?:\.\d+)?)元/公斤(?:，([^；。]+))?"
        match = re.search(pattern, section)
        if match:
            quotes.append(MarketQuote(name=name, price=float(match.group(1)), unit="元/公斤", quoted_at=day,
                                      market="全国批发市场平均", change=(match.group(2) or "")[:80]))
    if len(quotes) < 5:
        raise MarketSourceError("官方日报中未找到足够的价格数据")
    return quotes


def parse_beijing(data: dict) -> list[MarketQuote]:
    if not isinstance(data, dict) or not isinstance(data.get("list"), list) or len(data["list"]) > 50:
        raise MarketSourceError("地方行情数据格式无效")
    quotes = []
    for row in data["list"]:
        try:
            if not isinstance(row, dict):
                continue
            name, unit, day = (str(row.get(key) or "").strip() for key in ("prodName", "unitInfo", "pubDate"))
            if not name or len(name) > 100 or not unit or len(unit) > 20 or not DATE.match(day):
                continue
            day = datetime.strptime(day[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
            low, price, high = (float(row[key]) for key in ("lowPrice", "avgPrice", "highPrice"))
            if not all(math.isfinite(value) and 0 <= value <= 1_000_000 for value in (low, price, high)) or not low <= price <= high:
                continue
            quotes.append(MarketQuote(name=name, price=price, low=low, high=high, unit="元/" + unit,
                                      quoted_at=day, market="北京新发地", origin=str(row.get("place") or "")[:100],
                                      specification=str(row.get("specInfo") or "")[:100]))
        except (ValueError, TypeError, KeyError):
            continue
    if data["list"] and not quotes:
        raise MarketSourceError("地方行情报价无法解析")
    return quotes


class MarketPriceService:
    def __init__(self, client: httpx.AsyncClient | None = None, publication=None):
        self.publication = publication
        self.client = client or httpx.AsyncClient(timeout=15, follow_redirects=False)
        self.cache: dict[tuple, tuple[float, MarketPrices]] = {}
        self.lock = asyncio.Lock()

    async def close(self):
        await self.client.aclose()

    async def get(self, scope: str, query: str = "", page: int = 1) -> MarketPrices:
        key = (scope, query.strip(), page)
        async with self.lock:
            await check_market_source(self.publication, scope)
            cached = self.cache.get(key)
            if cached and monotonic() - cached[0] < 600:
                return cached[1]
            try:
                result = await (self.national(query, page) if scope == "national" else self.beijing(query, page))
            except (httpx.HTTPError, ValueError, TypeError, MarketSourceError) as error:
                if cached:
                    return cached[1].model_copy(update={"stale": True})
                raise MarketSourceError("行情来源暂时不可用，请稍后重试") from error
            if len(self.cache) >= 64:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (monotonic(), result)
            return result

    async def national(self, query: str, page: int) -> MarketPrices:
        response = await self.client.get(REPORTS_URL)
        response.raise_for_status()
        day, url = parse_report_links(response.text)
        report = await self.client.get(url)
        report.raise_for_status()
        quotes = parse_national(report.text, day)
        if query.strip():
            quotes = [quote for quote in quotes if query.strip().casefold() in quote.name.casefold()]
        if page > 1:
            quotes = []
        return MarketPrices(scope="national", source="农业农村部市场与信息化司", source_url=url, as_of=day,
                            fetched_at=datetime.now(timezone.utc).isoformat(), page=page, quotes=quotes,
                            note="全国批发市场监测均价；蔬菜、水果为监测品种的整体均价。")

    async def beijing(self, query: str, page: int) -> MarketPrices:
        response = await self.client.get(BEIJING_URL, params={"limit": 20, "current": page, "prodName": query.strip()})
        response.raise_for_status()
        data = response.json()
        quotes = parse_beijing(data)
        return MarketPrices(scope="beijing", source="北京新发地农产品批发市场", source_url=BEIJING_SOURCE,
                            as_of=max((quote.quoted_at for quote in quotes), default=""),
                            fetched_at=datetime.now(timezone.utc).isoformat(), page=page, quotes=quotes,
                            has_more=len(data["list"]) == 20,
                            note="北京新发地批发参考报价；单位与产地以市场发布为准，历史报价请看日期。")
