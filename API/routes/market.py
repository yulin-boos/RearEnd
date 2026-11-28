from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from Market.schemas import MarketPrices
from Market.service import MarketSourceError
from Market.trends import MarketTrendService

router = APIRouter(tags=["农产品行情"])


@router.get("/api/v1/market-prices", response_model=MarketPrices, summary="查询全国或北京批发参考行情")
async def market_prices(request: Request, scope: Literal["national", "beijing"] = "national",
                        query: Annotated[str, Query(max_length=50)] = "",
                        page: Annotated[int, Query(ge=1, le=100)] = 1):
    try:
        return await request.app.state.market_prices.get(scope, query, page)
    except MarketSourceError as error:
        raise HTTPException(503, {"code": "market_source_unavailable", "message": str(error)}) from error


@router.get('/api/v1/market-trends', summary='查询最近公开报价走势')
async def market_trends(request: Request, scope: Literal['national', 'beijing'],
                        name: Annotated[str, Query(min_length=1, max_length=100)],
                        unit: Annotated[str, Query(min_length=1, max_length=25)],
                        origin: Annotated[str, Query(max_length=100)] = '',
                        specification: Annotated[str, Query(max_length=100)] = ''):
    service = getattr(request.app.state, 'market_trends', None)
    if service is None:
        service = MarketTrendService(request.app.state.market_prices.client, getattr(request.app.state, 'publication', None))
        request.app.state.market_trends = service
    try:
        return await service.get(scope, name, unit, origin, specification)
    except MarketSourceError as error:
        raise HTTPException(503, {'code': 'market_source_unavailable', 'message': str(error)}) from error
