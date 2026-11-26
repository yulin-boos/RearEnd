from typing import Literal
from pydantic import BaseModel, Field


class MarketQuote(BaseModel):
    name: str
    price: float = Field(ge=0, allow_inf_nan=False)
    unit: str
    quoted_at: str
    market: str
    low: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    high: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    change: str = ""
    origin: str = ""
    specification: str = ""


class MarketPrices(BaseModel):
    scope: Literal["national", "beijing"]
    source: str
    source_url: str
    as_of: str
    fetched_at: str
    stale: bool = False
    page: int = Field(ge=1)
    has_more: bool = False
    note: str
    quotes: list[MarketQuote]
