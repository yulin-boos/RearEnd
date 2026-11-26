from typing import Literal

from pydantic import BaseModel, Field

from Shop.schemas import AgriProduct


class RecommendationCause(BaseModel):
    name: str
    source: Literal["analysis", "recognition"]
    confidence: float | None = Field(default=None, ge=0, le=1)


class RecommendedProduct(BaseModel):
    product: AgriProduct
    reason: str
    matched_causes: list[str] = Field(default_factory=list)
    matched_terms: list[str] = Field(default_factory=list)
    match_type: Literal["cause", "care"]


class ProductRecommendations(BaseModel):
    recognition_id: str
    revision: int
    status: Literal["ready", "needs_information", "no_matches", "not_required", "stale", "unavailable"]
    crop: str | None = None
    crop_source: Literal["user_report", "recognition"] | None = None
    causes: list[RecommendationCause] = Field(default_factory=list)
    products: list[RecommendedProduct] = Field(default_factory=list)
    message: str
    notice: str = "推荐依据当前可能病因及商品资料；用药前请核对产品登记标签中的适用作物和防治对象。"
    error_code: str | None = None
