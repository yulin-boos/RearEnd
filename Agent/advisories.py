"""Read-only, source-backed planting reminders. No background notification claims."""
import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
import math
import re
from time import monotonic
from urllib.parse import urljoin, urlparse

from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
import httpx

FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
GEOCODING_URL = 'https://geocoding-api.open-meteo.com/v1/search'
NEWS_URL = 'https://zzys.moa.gov.cn/gzdt/'
CHINA_TIME = timezone(timedelta(hours=8))
GUIDES = {
    'heat': ('果菜茶应对高温干旱生产技术指导意见', '2023-08-29', 'https://jgs.moa.gov.cn/fxpg/202308/t20230829_6435334.htm'),
    'cold': ('冬季蔬菜防灾减灾技术指导意见', '2025-01-08', 'https://nyncw.sh.gov.cn/ncpaqnybz/20250206/b50803391de94a1281a28aedf5437b22.html'),
    'rain': ('蔬菜防范大风降温和强降雨技术指导意见', '2023-04-22', 'https://zzys.moa.gov.cn/gzdt/202304/t20230422_6426042.htm'),
}


class PlantingLocation(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class BriefingSourceError(Exception):
    pass


def today():
    return datetime.now(CHINA_TIME).date()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class NewsLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current = None
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            attrs = dict(attrs)
            self.current = {'href': attrs.get('href', ''), 'title': attrs.get('title', ''), 'text': ''}

    def handle_data(self, data):
        if self.current is not None:
            self.current['text'] += data

    def handle_endtag(self, tag):
        if tag != 'a' or self.current is None:
            return
        item, self.current = self.current, None
        url = urljoin(NEWS_URL, item['href'])
        parsed = urlparse(url)
        match = re.fullmatch(r'/gzdt/\d{6}/t(\d{8})_\d+\.htm', parsed.path)
        title = re.sub(r'\s+', ' ', unescape(item['title'] or item['text'])).strip()
        if parsed.scheme != 'https' or parsed.netloc != 'zzys.moa.gov.cn' or parsed.query or not match:
            return
        day = datetime.strptime(match[1], '%Y%m%d').date()
        if day > today() or not 4 <= len(title) <= 200:
            return
        # Show planting-related reports rather than pesticide registry/administrative notices.
        if not any(word in title for word in ('生产', '蔬菜', '玉米', '小麦', '水稻', '防灾', '丰收', '病虫', '夏粮', '秋粮')):
            return
        if any(word in title for word in ('征求', '登记', '会议', '调研', '党组', '名录')):
            return
        self.items.append({'title': title, 'published_at': day.isoformat(), 'source': '农业农村部种植业管理司', 'url': url})


def parse_forecast(data):
    daily = data.get('daily', {})
    keys = ('time', 'temperature_2m_max', 'temperature_2m_min', 'precipitation_sum')
    arrays = [daily.get(key) for key in keys]
    if not all(isinstance(values, list) and len(values) == 3 for values in arrays):
        raise BriefingSourceError('天气来源格式发生变化')
    units = data.get('daily_units', {})
    if units.get('temperature_2m_max') != '°C' or units.get('temperature_2m_min') != '°C' or units.get('precipitation_sum') != 'mm':
        raise BriefingSourceError('天气单位不符合预期')
    days = []
    for index, (day, high, low, rain) in enumerate(zip(*arrays)):
        if day != (today() + timedelta(days=index)).isoformat():
            raise BriefingSourceError('天气日期已过期')
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (high, low, rain)):
            raise BriefingSourceError('天气数值缺失')
        if not -90 <= low <= high <= 65 or not 0 <= rain <= 3000:
            raise BriefingSourceError('天气数值无效')
        days.append({'date': day, 'high': high, 'low': low, 'rain': rain})
    return {'days': days, 'fetched_at': timestamp(), 'stale': False,
            'source': 'Open-Meteo', 'source_url': 'https://open-meteo.com/',
            'note': '露地网格天气预报，不能替代棚内实测。'}


def build_advisories(weather):
    if not weather:
        return []
    days = weather['days']
    high = max(days, key=lambda d: d['high'])
    low = min(days, key=lambda d: d['low'])
    rainy_days = [day for day in days if day['rain'] is not None]
    wet = max(rainy_days, key=lambda d: d['rain']) if rainy_days else None
    cards = []
    if high['high'] >= 35:
        cards.append({'id': 'heat', 'title': '高温种植提醒', 'level': 'attention',
                      'summary': f"{high['date']} 最高气温预计 {high['high']:g}℃，留意作物热害和田间作业时段。",
                      'rule': '未来3天任一天最高气温 ≥35℃',
                      'advice': ['蔬菜设施加强通风，按作物和光照情况合理遮阴，并观察棚内温度。',
                                 '先检查墒情和灌溉设备，在较凉时段按需补水，避免盲目大水漫灌。',
                                 '避开高温时段开展重体力农事；发现萎蔫先区分缺水、热害和根部问题。']})
    if low['low'] <= 5:
        cards.append({'id': 'cold', 'title': '低温种植提醒', 'level': 'attention',
                      'summary': f"{low['date']} 最低气温预计 {low['low']:g}℃，喜温蔬菜和幼苗需关注防寒。",
                      'rule': '未来3天任一天最低气温 ≤5℃（喜温蔬菜关注线）',
                      'advice': ['检查棚膜、覆盖材料和设施密封，按蔬菜耐寒性做好保温。',
                                 '结合棚内温湿度适时通风，避免长期高湿；浇水安排在合适的晴天时段。',
                                 '关注后续预报和棚内实测，幼苗管理根据品种、生育期调整。']})
    if wet and wet['rain'] >= 25:
        cards.append({'id': 'rain', 'title': '降水种植提醒', 'level': 'attention',
                      'summary': f"{wet['date']} 日累计降水预计 {wet['rain']:g}毫米，提前查看田间排水。",
                      'rule': '未来3天任一天累计降水 ≥25毫米',
                      'advice': ['提前清理沟渠和排水口，检查低洼地段，做好积水应对。',
                                 '检查棚架和棚膜，雨后及时排水并巡查植株及根系。',
                                 '根据土壤含水量调整灌溉，避开降雨时段安排施肥或喷药。']})
    for card in cards:
        title, published_at, url = GUIDES[card['id']]
        card['reference'] = {'title': title, 'published_at': published_at, 'url': url}
        card['products'] = []
    return cards


def parse_backup_forecast(data, location):
    """Only use documented daily temperatures; do not invent daily precipitation totals."""
    rows = data.get('weather', [])
    if not isinstance(rows, list) or len(rows) != 3:
        raise BriefingSourceError('备用天气缺少三日预报')
    area = data['nearest_area'][0]
    lat, lon = float(area['latitude']), float(area['longitude'])
    if not all(math.isfinite(v) for v in (lat, lon)) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise BriefingSourceError('备用天气地区无效')
    # Refuse silently substituted/distant locations (100 km upper bound).
    a, b = math.radians(location.latitude), math.radians(lat)
    delta = math.radians(lon - location.longitude)
    distance = 6371 * 2 * math.asin(min(1, math.sqrt(math.sin((b-a)/2)**2 + math.cos(a)*math.cos(b)*math.sin(delta/2)**2)))
    if distance > 100:
        raise BriefingSourceError('备用天气站点距种植地过远')
    result = parse_forecast({'daily_units': {'temperature_2m_max': '°C', 'temperature_2m_min': '°C', 'precipitation_sum': 'mm'},
        'daily': {'time': [row['date'] for row in rows], 'temperature_2m_max': [float(row['maxtempC']) for row in rows],
                  'temperature_2m_min': [float(row['mintempC']) for row in rows], 'precipitation_sum': [0, 0, 0]}})
    for day in result['days']:
        day['rain'] = None
    result.update(source='wttr.in', source_url='https://wttr.in/',
                  note='备用来源 wttr.in 的邻近地区温度预报；降水量缺失，未检查降水关注线。露地预报不能替代棚内实测。')
    return result


def match_products(catalog, cards):
    rules = {'heat': (('遮阳', '遮阴', '滴灌', '微喷'), '用于按需遮阴或灌溉'),
             'cold': (('棚膜', '农膜', '保温'), '用于设施覆盖或保温，需核对厚度与保温需求'),
             'rain': (('排水', '抽水', '潜水泵'), '按排水需求核对扬程、流量及供电条件')}
    products = catalog.snapshot()
    used = set()
    for card in cards:
        words, reason = rules[card['id']]
        for p in products:
            if card['id'] == 'cold' and any(word in p.name + p.spec for word in ('套袋', '美植袋', '育苗袋', '包装')):
                continue
            if p.id in used or not any(word in p.name + p.spec for word in words):
                continue
            if p.category not in ('irrigation', 'supplies', 'tools'):
                continue
            card['products'].append({'id': p.id, 'name': p.name, 'spec': p.spec, 'price': p.price,
                'price_max': p.price_max, 'unit': p.unit, 'min_order_text': p.min_order_text, 'image': p.image,
                'reason': reason, 'captured_at': p.fetched_at})
            used.add(p.id)
            if len(card['products']) >= 2:
                break


class PlantingBriefingService:
    def __init__(self, client, catalog):
        self.client, self.catalog = client, catalog
        self.weather_cache, self.location_cache = OrderedDict(), OrderedDict()
        self.news_cache = None
        self.primary_retry_at = 0
        self.weather_lock, self.news_lock, self.location_lock = asyncio.Lock(), asyncio.Lock(), asyncio.Lock()

    async def locations(self, query):
        query = query.strip()
        async with self.location_lock:
            cached = self.location_cache.get(query)
            if cached and monotonic() - cached[0] < 86400:
                return cached[1]
            try:
                response = await self.client.get(GEOCODING_URL, params={'name': query, 'count': 8,
                    'language': 'zh', 'countryCode': 'CN'}, timeout=12)
                response.raise_for_status()
                data = response.json()
                rows = data.get('results', [])
                if not rows and len(query) > 2 and query.endswith(('市', '县', '区')):
                    response = await self.client.get(GEOCODING_URL, params={'name': query[:-1], 'count': 8,
                        'language': 'zh', 'countryCode': 'CN'}, timeout=12)
                    response.raise_for_status()
                    rows = response.json().get('results', [])
                if not isinstance(rows, list) or len(rows) > 8:
                    raise ValueError('Invalid location response')
                results, ids = [], set()
                for row in rows:
                    if row.get('country_code') != 'CN':
                        continue
                    label = ' · '.join(dict.fromkeys(str(row.get(key) or '').strip() for key in ('admin1', 'admin2', 'name') if row.get(key)))
                    place = PlantingLocation(name=label, latitude=row['latitude'], longitude=row['longitude'])
                    key = (place.latitude, place.longitude)
                    if key not in ids:
                        ids.add(key); results.append(place.model_dump())
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as error:
                raise BriefingSourceError('地区查询暂不可用，请稍后重试') from error
            if len(self.location_cache) >= 64:
                self.location_cache.popitem(last=False)
            self.location_cache[query] = (monotonic(), results)
            return results

    async def forecast(self, location):
        key = (round(location.latitude, 4), round(location.longitude, 4))
        async with self.weather_lock:
            cached = self.weather_cache.get(key)
            current = cached and cached[1]['days'][0]['date'] == today().isoformat()
            if current and monotonic() - cached[0] < 1800:
                return cached[1]
            try:
                try:
                    if monotonic() < self.primary_retry_at:
                        raise BriefingSourceError('首选天气源稍后重试')
                    response = await self.client.get(FORECAST_URL, params={'latitude': key[0], 'longitude': key[1],
                        'daily': 'temperature_2m_max,temperature_2m_min,precipitation_sum',
                        'timezone': 'Asia/Shanghai', 'forecast_days': 3}, timeout=6)
                    response.raise_for_status()
                    weather = parse_forecast(response.json())
                except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, BriefingSourceError):
                    if monotonic() >= self.primary_retry_at:
                        self.primary_retry_at = monotonic() + 1800
                    response = await self.client.get(f'https://wttr.in/{key[0]},{key[1]}', params={'format': 'j2'}, timeout=12)
                    response.raise_for_status()
                    weather = parse_backup_forecast(response.json(), location)
            except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError, BriefingSourceError) as error:
                if current and monotonic() - cached[0] < 21600:
                    return dict(cached[1], stale=True)
                raise BriefingSourceError('天气暂不可用，未生成天气风险提醒') from error
            if len(self.weather_cache) >= 128:
                self.weather_cache.popitem(last=False)
            self.weather_cache[key] = (monotonic(), weather)
            return weather

    async def news(self):
        async with self.news_lock:
            cached = self.news_cache
            if cached and monotonic() - cached[0] < 21600:
                return cached[1]
            try:
                response = await self.client.get(NEWS_URL, timeout=10)
                response.raise_for_status()
                if len(response.content) > 2_000_000:
                    raise ValueError('News response too large')
                parser = NewsLinks(); parser.feed(response.content.decode('utf-8'))
                rows = {row['url']: row for row in parser.items}
                if not rows:
                    raise ValueError('No planting articles')
                result = {'items': sorted(rows.values(), key=lambda row: row['published_at'], reverse=True)[:4],
                          'fetched_at': timestamp(), 'stale': False, 'error': ''}
            except (httpx.HTTPError, ValueError, TypeError) as error:
                if cached and monotonic() - cached[0] < 172800:
                    return dict(cached[1], stale=True, error='资讯更新失败，显示上次获取内容')
                return {'items': [], 'fetched_at': '', 'stale': False, 'error': '种植资讯暂不可用，可稍后刷新'}
            self.news_cache = (monotonic(), result)
            return result

    async def get(self, location=None):
        async def weather_result():
            if location is None:
                return None, ''
            try:
                return await self.forecast(location), ''
            except BriefingSourceError as error:
                return None, str(error)
        (weather, weather_error), news = await asyncio.gather(weather_result(), self.news())
        cards = build_advisories(weather)
        product_error = ''
        if cards:
            try:
                await run_in_threadpool(match_products, self.catalog, cards)
            except Exception:
                product_error = '相关用品暂不可用'
        return {'location': location.model_dump() if location else None, 'weather': weather,
                'weather_error': weather_error, 'advisories': cards, 'news': news, 'product_error': product_error,
                'note': '平台依据预报阈值生成的种植关注提示，非官方气象预警。建议主要适用于蔬菜，需结合品种、生育期与田间实测；用品按用途匹配，为历史报价。'}
