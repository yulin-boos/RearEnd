from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from API.dependencies import get_chat_service, get_product_catalog
from Common.errors import ChatError, DatabaseError
from Shop.recommendations import recommend_products
from Shop.recommendation_schemas import ProductRecommendations


def query_recommendations(request, identifier, user_id=None, limit=3, revision=None):
    # Authorize the conversation before catalog access; client-supplied causes are never used.
    session = get_chat_service(request).store.get(identifier, user_id)
    if revision is not None and revision != session["revision"]:
        raise ChatError(409, "conversation_changed", "会话已更新，请获取最新分析后刷新商品推荐。")
    return recommend_products(identifier, session, get_product_catalog(request), limit)


async def attach_recommendations(request, response, user_id=None):
    identifier, revision = response.recognition_id, response.revision
    if getattr(response, "stale", False):
        response.recommendations = ProductRecommendations(recognition_id=identifier, revision=revision,
            status="stale", message="引导分析已过期，请刷新引导问题后获取对应的商品推荐。")
        return response
    try:
        response.recommendations = await run_in_threadpool(query_recommendations, request, identifier, user_id, 3, revision)
    except (DatabaseError, ChatError, HTTPException) as error:
        if isinstance(error, DatabaseError):
            code = "database_unavailable"
        elif isinstance(error, ChatError):
            code = error.code
        else:
            code = error.detail.get("code", "product_catalog_unavailable") if isinstance(error.detail, dict) else "product_catalog_unavailable"
        response.recommendations = ProductRecommendations(recognition_id=identifier, revision=revision,
            status="stale" if code == "conversation_changed" else "unavailable", error_code=code,
            message="会话已更新，请刷新商品推荐。" if code == "conversation_changed" else "商品推荐暂不可用，可稍后单独查询。")
    return response
