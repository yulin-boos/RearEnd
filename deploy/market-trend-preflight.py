import asyncio
import importlib.util
from pathlib import Path
import httpx

stage = Path('/home/ubuntu/RearEnd/.trend-stage-20261112')
spec = importlib.util.spec_from_file_location('market_trends_staged', stage / 'trends.py')
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)

async def main():
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        service = module.MarketTrendService(client)
        national = await service.get('national', '猪肉', '元/公斤', '', '')
        beijing = await service.get('beijing', '黄瓜', '元/斤', '辽冀鲁', '袋\\箱')
        assert len(national['points']) >= 2, 'National history unavailable'
        assert len(beijing['points']) >= 2, 'Beijing matching history unavailable'
        print('PASS real sources: national points', len(national['points']), 'Beijing points', len(beijing['points']))

asyncio.run(main())
