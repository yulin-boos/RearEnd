from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, StrictBool

from API.dependencies import administrator, get_product_catalog
from Seedlings.catalog import read_catalog
from Users.schemas import UserProfile

router = APIRouter(prefix='/api/v1/admin', tags=['管理员'], dependencies=[Depends(administrator)])
Section = Literal['products', 'seedlings', 'market', 'agent']
RecordId = Annotated[str, Path(pattern=r'^[0-9a-f]{32}$')]
MARKETS = {
    'national': ('全国批发均价', '农业农村部 · 日报与历史走势'),
    'beijing': ('北京新发地', '新发地批发市场 · 分品种报价与历史走势'),
}
AGENT_TOOLS = {
    'planting_briefing': ('农事提醒', '查询种植地区天气、农事建议和资讯'),
    'market_prices': ('行情查询', '查询全国和北京批发参考价格'),
    'seedlings': ('种苗查询', '按品种、苗场和地区查找供应'),
    'farm_supplies': ('农资选购', '浏览、筛选和推荐商店商品'),
    'plant_knowledge': ('植物知识', '检索植物健康和病虫害知识'),
}


class PublicationUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: StrictBool


class AdminItem(BaseModel):
    id: str
    title: str
    detail: str
    enabled: bool


class AdminPage(BaseModel):
    items: list[AdminItem]
    total: int


def catalog_entries(request: Request, section: Section):
    if section == 'products':
        for item in get_product_catalog(request).source_products():
            yield item.id, item.name, f'{item.seller} · ¥{item.price:g}/{item.unit} · {item.spec}'
    elif section == 'seedlings':
        for offer in read_catalog().offers:
            yield offer.id, offer.title, f'{offer.shopName} · {offer.place} · ¥{offer.price}/{offer.unit}'
    else:
        entries = MARKETS if section == 'market' else AGENT_TOOLS
        for identifier, (title, detail) in entries.items():
            yield identifier, title, detail


@router.get('/catalog/{section}', response_model=AdminPage, summary='查看上架与已停用的条目')
def admin_catalog(request: Request, section: Section, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                  offset: Annotated[int, Query(ge=0)] = 0, q: Annotated[str, Query(max_length=80)] = ''):
    disabled = request.app.state.publication.disabled(section)
    query = q.strip().casefold()
    matches = [(identifier, title, detail) for identifier, title, detail in catalog_entries(request, section)
               if query in f'{identifier} {title} {detail}'.casefold()]
    return AdminPage(total=len(matches), items=[
        AdminItem(id=identifier, title=title, detail=detail, enabled=identifier not in disabled)
        for identifier, title, detail in matches[offset:offset + limit]])


@router.put('/catalog/{section}/{identifier}', status_code=204, summary='设置上架或启用状态')
def update_publication(request: Request, section: Section, identifier: Annotated[str, Path(max_length=80)],
                       body: PublicationUpdate):
    if not any(item[0] == identifier for item in catalog_entries(request, section)):
        raise HTTPException(404, '管理条目不存在')
    request.app.state.publication.set_enabled(section, identifier, body.enabled)
    return Response(status_code=204)


@router.get('/community/posts', summary='查看待管理的农友圈动态')
def community_feed(request: Request, admin: Annotated[UserProfile, Depends(administrator)],
                   before: Annotated[int | None, Query(ge=1, le=9223372036854775807)] = None,
                   limit: Annotated[int, Query(ge=1, le=30)] = 20):
    return request.app.state.community.feed(before, limit, admin.id)


@router.delete('/community/posts/{post_id}', status_code=204, summary='移除农友圈动态及其评论')
def remove_post(request: Request, post_id: RecordId, admin: Annotated[UserProfile, Depends(administrator)]):
    request.app.state.community.delete(post_id, admin.id, moderate=True)
    return Response(status_code=204)


@router.delete('/community/posts/{post_id}/comments/{comment_id}', status_code=204, summary='移除指定评论')
def remove_comment(request: Request, post_id: RecordId, comment_id: RecordId):
    request.app.state.community.delete_comment(post_id, comment_id)
    return Response(status_code=204)
