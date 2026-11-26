"""Run a real-provider Agent smoke test with a temporary, isolated session store."""
import asyncio
import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

stage = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(stage))
sys.path.insert(1, str(Path.cwd()))

from Agent.service import AgentService
from Common.config import Settings
from Jev.guard import JevGuard
from Market.service import MarketPriceService

spec = importlib.util.spec_from_file_location('agent_deepseek_preflight', stage / 'deepseek_patched.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


async def main():
    with tempfile.TemporaryDirectory(prefix='agent-preflight-', dir=stage) as directory:
        settings = Settings.from_env().model_copy(update={'chat_db_path': Path(directory) / 'chat.sqlite3'})
        client = module.DeepSeekClient(settings)
        guard = JevGuard(settings)
        market = MarketPriceService()
        chat = SimpleNamespace(client=client, guard=guard, slots=asyncio.Semaphore(2),
                               knowledge=SimpleNamespace(store=SimpleNamespace(search=lambda *_: [])))
        service = AgentService(settings, chat, market, None)
        try:
            await service.initialize()
            identifier = (await service.create('preflight-user'))['session_id']
            result = await service.reply(identifier, '请查询北京新发地最新黄瓜价格，注明数据来源、报价日期和单位。', 'preflight-user')
            assert 'market_prices' in result['tools_used'] and result['reply'].strip()
            print('PASS real provider, guard and market tool; reply characters:', len(result['reply']))
        finally:
            await client.close()
            await guard.close()
            await market.close()


asyncio.run(main())
