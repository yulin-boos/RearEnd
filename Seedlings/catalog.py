from pathlib import Path
import json

from pydantic import BaseModel, Field

DATA_DIR = Path(__file__).resolve().parent / 'data'


class SeedlingOffer(BaseModel):
    id: str = Field(pattern=r'^\d{1,15}$')
    title: str = Field(min_length=1)
    category: str = Field(min_length=1)
    price: str = Field(pattern=r'^\d+(\.\d+)?$')
    unit: str = Field(min_length=1)
    minimum: str = Field(pattern=r'^\d+$')
    spec: str = ''
    place: str = Field(min_length=1)
    shopName: str = Field(min_length=1)
    sourceUrl: str = Field(pattern=r'^https://www\.cnhnb\.com/gongying/\d+/$')
    image: str = Field(pattern=r'^/api/v1/seedlings/images/\d{1,15}\.jpg$')


class SeedlingNursery(BaseModel):
    id: str = Field(pattern=r'^\d{1,15}$')
    name: str = Field(min_length=1)
    place: str = Field(min_length=1)
    description: str = Field(min_length=1)
    sourceUrl: str = Field(pattern=r'^https://www\.cnhnb\.com/homepage/\d+/$')
    images: list[str] = Field(min_length=1)
    varieties: list[str] = Field(min_length=1)


class SeedlingCatalog(BaseModel):
    capturedAt: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    source: str = Field(min_length=1)
    categories: list[str]
    offers: list[SeedlingOffer]
    nurseries: list[SeedlingNursery]


def read_catalog() -> SeedlingCatalog:
    with (DATA_DIR / 'catalog.json').open(encoding='utf-8') as source:
        catalog = SeedlingCatalog.model_validate(json.load(source))
    image_paths = {item.image for item in catalog.offers}
    if (len({item.id for item in catalog.offers}) != len(catalog.offers)
            or len({item.id for item in catalog.nurseries}) != len(catalog.nurseries)
            or any(item.image != f'/api/v1/seedlings/images/{item.id}.jpg' for item in catalog.offers)
            or any(image not in image_paths for nursery in catalog.nurseries for image in nursery.images)
            or any(item.category not in catalog.categories for item in catalog.offers)):
        raise ValueError('invalid seedling catalog references')
    return catalog
