import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from time import monotonic

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from Agent.advisories import (PlantingBriefingService, PlantingLocation, BriefingSourceError,
    NewsLinks, parse_forecast, parse_backup_forecast, build_advisories, match_products, today)
from API.routes.briefing import router
from Shop.catalog import ProductCatalog
from Common.config import Settings


def forecast(high=30, low=12, rain=0):
    return {'daily_units': {'temperature_2m_max': '°C', 'temperature_2m_min': '°C', 'precipitation_sum': 'mm'},
            'daily': {'time': [(today() + timedelta(days=i)).isoformat() for i in range(3)],
                      'temperature_2m_max': [high] * 3, 'temperature_2m_min': [low] * 3, 'precipitation_sum': [rain] * 3}}


NEWS = '<a href="./202610/t20261008_6488374.htm" title="旱作玉米实现高产突破"><span>旱作玉米实现高产突破</span></a>'
PLACE = PlantingLocation(name='北京市 · 北京', latitude=39.9075, longitude=116.39723)


def service(handler, catalog=None):
    return PlantingBriefingService(httpx.AsyncClient(transport=httpx.MockTransport(handler)), catalog or SimpleNamespace(snapshot=lambda: []))


@pytest.mark.parametrize('high,low,rain,ids', [(34.9,5.1,24.9,[]), (35,10,0,['heat']),
    (25,5,0,['cold']), (30,12,25,['rain']), (38,4,40,['heat','cold','rain'])])
def test_forecast_thresholds(high, low, rain, ids):
    cards = build_advisories(parse_forecast(forecast(high, low, rain)))
    assert [card['id'] for card in cards] == ids
    assert all(len(card['advice']) == 3 and card['reference']['url'].startswith('https://') for card in cards)


@pytest.mark.parametrize('change', ['past', 'null', 'infinite', 'units', 'order', 'negative_rain'])
def test_reject_bad_forecast(change):
    data = forecast()
    if change == 'past': data['daily']['time'][0] = (today() - timedelta(days=1)).isoformat()
    if change == 'null': data['daily']['temperature_2m_max'][0] = None
    if change == 'infinite': data['daily']['temperature_2m_min'][0] = float('inf')
    if change == 'units': data['daily_units']['temperature_2m_max'] = '°F'
    if change == 'order': data['daily']['temperature_2m_min'][0] = 50
    if change == 'negative_rain': data['daily']['precipitation_sum'][0] = -1
    with pytest.raises(BriefingSourceError): parse_forecast(data)


def test_news_only_official_planting_links():
    parser = NewsLinks()
    parser.feed(NEWS + '<a href="https://evil.example/gzdt/202610/t20261008_6488374.htm" title="玉米生产">假新闻</a>' +
                '<a href="./202610/t20261008_6488375.htm" title="农药登记试验单位信息变更">行政公告</a>')
    assert len(parser.items) == 1 and parser.items[0]['published_at'] == '2026-10-08'
    assert parser.items[0]['url'].startswith('https://zzys.moa.gov.cn/')


def test_briefing_cache_stale_expiry_and_failure():
    async def scenario():
        requests = []; fail = False
        def handler(request):
            requests.append(request)
            if 'moa.gov.cn' in str(request.url): return httpx.Response(200, text=NEWS)
            if fail: raise httpx.ConnectError('offline')
            return httpx.Response(200, json=forecast(36))
        s = service(handler)
        try:
            initial = await s.get(PLACE)
            assert initial['advisories'][0]['id'] == 'heat' and initial['news']['items']
            await s.get(PLACE)
            assert len(requests) == 2
            key = (round(PLACE.latitude,4), round(PLACE.longitude,4))
            s.weather_cache[key] = (monotonic()-1900, initial['weather']); fail = True
            stale = await s.get(PLACE)
            assert stale['weather']['stale'] and stale['advisories']
            s.weather_cache[key] = (monotonic()-22000, initial['weather'])
            expired = await s.get(PLACE)
            assert expired['weather'] is None and expired['weather_error'] and expired['advisories'] == []
            s.weather_cache[key] = (monotonic()-1900, dict(initial['weather'], days=[
                dict(day, date=(today()-timedelta(days=1)).isoformat()) for day in initial['weather']['days']]))
            assert (await s.get(PLACE))['advisories'] == []
        finally: await s.client.aclose()
    asyncio.run(scenario())


def test_no_location_fetches_only_news_and_no_products():
    async def scenario():
        def handler(request):
            assert request.url.host == 'zzys.moa.gov.cn'
            return httpx.Response(200, text=NEWS)
        s = service(handler)
        try:
            data = await s.get()
            assert data['weather'] is None and data['location'] is None and data['advisories'] == []
            assert data['news']['items']
        finally: await s.client.aclose()
    asyncio.run(scenario())


def test_upstream_failure_does_not_invent_news_or_weather():
    async def scenario():
        s = service(lambda request: httpx.Response(502))
        try:
            data = await s.get(PLACE)
            assert data['weather'] is None and data['advisories'] == []
            assert data['news']['items'] == [] and data['news']['error']
        finally: await s.client.aclose()
    asyncio.run(scenario())


def test_locations_disambiguated_cached_and_city_suffix_fallback():
    async def scenario():
        calls=[]
        def handler(request):
            calls.append(request)
            if request.url.params['name'] == '北京市': return httpx.Response(200, json={})
            return httpx.Response(200, json={'results':[
                {'name':'北京','admin1':'北京市','country_code':'CN','latitude':39.9,'longitude':116.4},
                {'name':'北京','admin1':'重庆市','country_code':'CN','latitude':30.7,'longitude':108.6},
                {'name':'elsewhere','country_code':'US'}]})
        s=service(handler)
        try:
            data=await s.locations('北京市')
            assert len(data)==2 and data[0]['name']=='北京市 · 北京' and data[1]['name'].startswith('重庆市')
            assert await s.locations('北京市') == data and len(calls)==2
            assert all(r.url.params['countryCode']=='CN' for r in calls)
        finally: await s.client.aclose()
    asyncio.run(scenario())


def test_recommend_only_matching_real_products():
    catalog = ProductCatalog(Settings.from_env().product_data_dir)
    cards = build_advisories(parse_forecast(forecast(38,3,50)))
    match_products(catalog, cards)
    found = [p for card in cards for p in card['products']]
    assert found and len(found) <= 6 and len({p['id'] for p in found}) == len(found)
    cold = next(card for card in cards if card['id']=='cold')['products']
    assert cold and all('套袋' not in p['name'] and '美植袋' not in p['name'] for p in cold)
    assert any('棚膜' in p['name'] for p in cold)
    for p in found:
        actual=catalog.get(p['id'])
        assert p['price'] == actual.price and p['image'] == actual.image and p['captured_at'] == actual.fetched_at
    empty = build_advisories(parse_forecast(forecast(38)))
    match_products(SimpleNamespace(snapshot=lambda: []), empty)
    assert empty[0]['products'] == []


def test_api_coordinates_and_no_store():
    s=service(lambda r: httpx.Response(200,text=NEWS))
    app=FastAPI(); app.state.planting_briefing=s; app.include_router(router)
    with TestClient(app) as c:
        for query in ['?latitude=39','?latitude=91&longitude=116&name=北京','?latitude=nan&longitude=116&name=北京',
                      '?latitude=39&longitude=116','?longitude=116']:
            assert c.get('/api/v1/agent/briefing'+query).status_code == 422
        response=c.get('/api/v1/agent/briefing')
        assert response.status_code==200 and response.headers['cache-control']=='no-store'
        assert c.get('/api/v1/agent/locations?query=%20%20').status_code==422
    asyncio.run(s.client.aclose())


def test_location_rejects_nonfinite():
    with pytest.raises(ValidationError): PlantingLocation(name='北京',latitude=float('nan'),longitude=116)


def backup_data():
    return {'nearest_area': [{'latitude': '39.92', 'longitude': '116.38'}],
            'weather': [{'date': (today()+timedelta(days=i)).isoformat(), 'maxtempC': '12', 'mintempC': '2'} for i in range(3)]}


def test_backup_uses_temperature_without_invented_rain():
    result=parse_backup_forecast(backup_data(), PLACE)
    assert result['source']=='wttr.in' and all(day['rain'] is None for day in result['days'])
    assert [card['id'] for card in build_advisories(result)]==['cold']
    data=backup_data(); data['nearest_area'][0]['latitude']='22'
    with pytest.raises(BriefingSourceError): parse_backup_forecast(data, PLACE)


def test_weather_falls_back_and_circuit_does_not_extend():
    async def scenario():
        calls=[]
        def handler(request):
            calls.append(request.url.host)
            if request.url.host=='api.open-meteo.com': raise httpx.ConnectTimeout('offline')
            return httpx.Response(200,json=backup_data())
        s=service(handler)
        try:
            data=await s.forecast(PLACE)
            retry_at=s.primary_retry_at
            assert data['source']=='wttr.in'
            s.weather_cache.clear()
            assert (await s.forecast(PLACE))['source']=='wttr.in'
            assert s.primary_retry_at==retry_at and calls.count('api.open-meteo.com')==1
        finally: await s.client.aclose()
    asyncio.run(scenario())


def test_empty_backup_rejected_without_500():
    async def scenario():
        s=service(lambda r:httpx.Response(200,json={'nearest_area': [], 'weather':[{}, {}, {}]}))
        try:
            data=await s.get(PLACE)
            assert data['weather'] is None and data['advisories']==[] and data['weather_error']
        finally: await s.client.aclose()
    asyncio.run(scenario())
