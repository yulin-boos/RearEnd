from typing import Annotated
import logging

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from Common.errors import DatabaseError, UserError
from Shop.catalog import CatalogUnavailable, ProductCatalog
from Users.schemas import UserProfile

login_credentials = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)


def get_product_catalog(request: Request) -> ProductCatalog:
    catalog = getattr(request.app.state, "product_catalog", None)
    if catalog is None:
        if request.app.state.settings.database_backend == "mysql":
            raise DatabaseError()
        catalog = ProductCatalog(request.app.state.settings.product_data_dir)
        request.app.state.product_catalog = catalog
    try:
        catalog.ensure_loaded()
    except CatalogUnavailable as error:
        logger.error("Agricultural product catalog is unavailable", exc_info=error)
        raise HTTPException(503, {"code": "product_catalog_unavailable",
                                  "message": "农业商品数据暂不可用，请检查后端商品素材配置"}) from error
    return catalog


def get_service(request: Request):
    service = getattr(request.app.state, "recognizer", None)
    if service is None:
        raise HTTPException(503, "模型未就绪")
    return service


def get_chat_service(request: Request):
    service = getattr(request.app.state, "chat", None)
    if service is None:
        raise HTTPException(503, "对话服务未就绪")
    return service


def get_user_store(request: Request):
    store = getattr(request.app.state, "users", None)
    if store is None:
        raise HTTPException(503, "用户服务未就绪")
    return store


def optional_user(request: Request,
                  credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(login_credentials)]) -> UserProfile | None:
    if credentials is None:
        if "authorization" in request.headers:
            raise UserError(401, "invalid_session", "登录凭证格式不正确，请重新登录。")
        return None
    return get_user_store(request).authenticate(credentials.credentials)


def authenticated_user(user: Annotated[UserProfile | None, Depends(optional_user)]) -> UserProfile:
    if user is None:
        raise UserError(401, "auth_required", "请先登录。")
    return user


def administrator(user: Annotated[UserProfile, Depends(authenticated_user)]) -> UserProfile:
    if user.role != "admin":
        raise UserError(403, "admin_required", "此操作需要管理员权限。")
    return user
