from typing import Annotated
from fastapi import APIRouter, HTTPException, Query, Request, Response
from Agent.advisories import BriefingSourceError, PlantingLocation

router = APIRouter(prefix='/api/v1/agent', tags=['农事主动提醒'])


@router.get('/locations')
async def locations(request: Request, response: Response, query: Annotated[str, Query(min_length=2, max_length=40)]):
    response.headers['Cache-Control'] = 'no-store'
    if not query.strip() or len(query.strip()) < 2:
        raise HTTPException(422, '请输入至少两个字的地区名称')
    try:
        return {'locations': await request.app.state.planting_briefing.locations(query)}
    except BriefingSourceError as error:
        raise HTTPException(503, str(error)) from error


@router.get('/briefing')
async def briefing(request: Request, response: Response,
                   latitude: Annotated[float | None, Query(ge=-90, le=90, allow_inf_nan=False)] = None,
                   longitude: Annotated[float | None, Query(ge=-180, le=180, allow_inf_nan=False)] = None,
                   name: Annotated[str, Query(max_length=80)] = ''):
    response.headers['Cache-Control'] = 'no-store'
    if (latitude is None) != (longitude is None) or (latitude is not None and not name.strip()):
        raise HTTPException(422, '请选择完整的种植地区')
    location = PlantingLocation(name=name, latitude=latitude, longitude=longitude) if latitude is not None else None
    return await request.app.state.planting_briefing.get(location)
