from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse

from API.dependencies import get_product_catalog as get_catalog, optional_user
from API.product_recommendations import query_recommendations
from Shop.catalog import ProductCatalog
from Shop.recommendation_schemas import ProductRecommendations
from Shop.schemas import AgriProduct, CategoryCount, ProductCategory, ProductPage, ProductSort
from Users.schemas import UserProfile

router = APIRouter(prefix="/api/v1/products", tags=["农业商品"])


@router.get("/recommendations", response_model=ProductRecommendations, summary="根据会话当前病因分析推荐农业商品")
def product_recommendations(request: Request, response: Response,
                            recognition_id: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")],
                            user: Annotated[UserProfile | None, Depends(optional_user)],
                            limit: Annotated[int, Query(ge=1, le=10)] = 3,
                            revision: Annotated[int | None, Query(ge=0)] = None):
    response.headers["Cache-Control"] = "no-store"
    return query_recommendations(request, recognition_id, user.id if user else None, limit, revision)


@router.get("", response_model=ProductPage, summary="农业商品列表、搜索和分页")
def product_list(catalog: Annotated[ProductCatalog, Depends(get_catalog)],
                 limit: Annotated[int, Query(ge=1, le=200)] = 24,
                 offset: Annotated[int, Query(ge=0)] = 0,
                 q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
                 category: ProductCategory | None = None,
                 sort: ProductSort = "default"):
    return catalog.list(limit=limit, offset=offset, q=q, category=category, sort=sort)


@router.get("/categories", response_model=list[CategoryCount], summary="农业商品分类与数量")
def product_categories(catalog: Annotated[ProductCatalog, Depends(get_catalog)]):
    return catalog.categories()


@router.get("/images/{filename}", summary="商品页对应的本地图片", response_class=FileResponse)
def product_image(filename: str, catalog: Annotated[ProductCatalog, Depends(get_catalog)]):
    path = catalog.get_image(filename)
    if path is None:
        raise HTTPException(404, "商品图片不存在")
    media_type = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                  ".webp": "image/webp", ".gif": "image/gif"}[path.suffix.lower()]
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/{product_id}", response_model=AgriProduct, summary="农业商品详情与报价来源")
def product_detail(product_id: Annotated[str, Path(pattern=r"^hn-[0-9]+$")],
                   catalog: Annotated[ProductCatalog, Depends(get_catalog)]):
    product = catalog.get(product_id)
    if product is None:
        raise HTTPException(404, "农业商品不存在")
    return product
