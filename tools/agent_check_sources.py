"""Read-only verification of the deployed Agent data adapters."""
import asyncio
import json
from types import SimpleNamespace

from Agent.service import AgentService
from Common.config import Settings
from Common.database import Database
from Knowledge.mysql_store import MySQLKnowledgeStore
from Knowledge.store import KnowledgeStore
from Market.service import MarketPriceService
from Shop.catalog import ProductCatalog
from Shop.mysql_catalog import MySQLProductCatalog


async def main():
    settings = Settings.from_env()
    database = Database(settings) if settings.database_backend == 'mysql' else None
    catalog = MySQLProductCatalog(database, settings.product_data_dir) if database else ProductCatalog(settings.product_data_dir)
    knowledge = MySQLKnowledgeStore(database) if database else KnowledgeStore(settings.knowledge_db_path)
    market = MarketPriceService()
    service = AgentService(settings, SimpleNamespace(knowledge=SimpleNamespace(store=knowledge)), market, catalog)
    try:
        for name, query in [('seedlings', '番茄'), ('farm_supplies', '肥'), ('plant_knowledge', '黄瓜')]:
            result = await service.run_tool(name, json.dumps({'query': query}, ensure_ascii=False))
            if 'error' in result:
                raise RuntimeError(name + ': ' + result['error'])
            print(name, 'OK; items:', len(result.get('items', [])))
    finally:
        await market.close()
        if database:
            database.close()


asyncio.run(main())
