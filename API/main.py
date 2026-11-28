from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from API.errors import register_error_handlers
from API.middleware import PrivateResponseMiddleware, UploadLimitMiddleware
from API.routes import agent, briefing, chat, community, guidance, health, knowledge, market, products, recognition, seedlings, users
from API.routes import admin, orders, sms
from Agent.advisories import PlantingBriefingService
from Agent.service import AgentService
from Chat.deepseek import DeepSeekClient
from Chat.service import ChatService
from Common.config import Settings
from Common.publication import PublicationStore
from Community.store import CommunityStore
from Common.database import Database
from Jev.guard import JevGuard
from Market.service import MarketPriceService
from Shop.catalog import ProductCatalog
from Shop.mysql_catalog import MySQLProductCatalog
from Shop.orders import OrderStore
from Users.store import UserStore
from Users.sms import AliyunSms, SmsChallenges
from Users.mysql_store import MySQLUserStore
from Visual.recognition.images import cleanup_results
from Visual.recognition.recognizer import YoloRecognizer


def create_app(settings: Settings | None = None, service_factory: Callable = YoloRecognizer,
               deepseek_factory: Callable = DeepSeekClient, jev_factory: Callable = JevGuard) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        database = Database(settings) if settings.database_backend == "mysql" else None
        publication = PublicationStore(settings.chat_db_path.parent / 'publication.sqlite3')
        await run_in_threadpool(publication.initialize)
        application.state.publication = publication
        application.state.sms = SmsChallenges(settings.chat_db_path.parent / "sms.sqlite3", AliyunSms(settings))
        await run_in_threadpool(application.state.sms.initialize)
        market_service = MarketPriceService(publication=publication)
        application.state.market_prices = market_service
        community = CommunityStore(settings.chat_db_path.parent / 'community')
        await run_in_threadpool(community.initialize)
        application.state.community = community
        order_store = OrderStore(settings.chat_db_path.parent / "orders.sqlite3")
        await run_in_threadpool(order_store.initialize)
        application.state.orders = order_store
        chat_service = ChatService(settings, deepseek_factory(settings), jev_factory(settings), database)
        user_store = MySQLUserStore(database, settings.auth_session_ttl_seconds) if database else UserStore(settings.chat_db_path, settings.auth_session_ttl_seconds)
        try:
            if database:
                await run_in_threadpool(database.verify_schema)
                application.state.product_catalog = MySQLProductCatalog(database, settings.product_data_dir)
                await run_in_threadpool(application.state.product_catalog.ensure_loaded)
            application.state.product_catalog.publication = publication
            application.state.database = database
            await run_in_threadpool(user_store.initialize)
            await chat_service.initialize()
            application.state.planting_briefing = PlantingBriefingService(market_service.client, application.state.product_catalog)
            agent_service = AgentService(settings, chat_service, market_service, application.state.product_catalog,
                                         application.state.planting_briefing, publication)
            await agent_service.initialize()
            application.state.agent = agent_service
            settings.result_dir.mkdir(parents=True, exist_ok=True)
            await run_in_threadpool(cleanup_results, settings.result_dir, settings.result_ttl_seconds)
            service = service_factory(settings)
            await run_in_threadpool(service.load)
            application.state.recognizer = service
            application.state.chat = chat_service
            application.state.users = user_store
            yield
        finally:
            application.state.agent = None
            application.state.recognizer = None
            application.state.chat = None
            application.state.users = None
            try:
                await chat_service.close()
            finally:
                try:
                    await market_service.close()
                finally:
                    if database:
                        database.close()
                    application.state.database = None

    application = FastAPI(
        title="植物病虫害与农资商店 API", version="0.10.0",
        description="先检查叶片并识别病害；Jev 检查话题和已有知识适用性，优先复用匹配问答，否则由 DeepSeek 回复，支持携带识别上下文的多轮对话。",
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.state.product_catalog = ProductCatalog(settings.product_data_dir) if settings.database_backend == "sqlite" else None
    application.add_middleware(UploadLimitMiddleware, max_body_bytes=settings.max_upload_bytes + 64 * 1024)
    application.add_middleware(PrivateResponseMiddleware)
    if settings.cors_origins:
        application.add_middleware(
            CORSMiddleware, allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"], allow_headers=["*"],
        )
    register_error_handlers(application)
    application.include_router(health.router)
    application.include_router(recognition.router)
    application.include_router(chat.router)
    application.include_router(guidance.router)
    application.include_router(knowledge.router)
    application.include_router(market.router)
    application.include_router(seedlings.router)
    application.include_router(community.router)
    application.include_router(agent.router)
    application.include_router(briefing.router)
    application.include_router(products.router)
    application.include_router(orders.router)
    application.include_router(users.router)
    application.include_router(sms.router)
    application.include_router(admin.router)
    return application


app = create_app()
