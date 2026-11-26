"""Curated public references, kept separate from farmer-authored posts."""
import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / 'data'


@lru_cache(maxsize=1)
def featured_items():
    items = json.loads((DATA_DIR / 'featured.json').read_text(encoding='utf-8'))
    return [dict(item, image='/api/v1/community/featured/images/' + item['id'] + '.jpg') for item in items]


def featured_image(image_id: str):
    if not any(item['id'] == image_id for item in featured_items()):
        return None
    path = DATA_DIR / 'featured' / (image_id + '.jpg')
    return path if path.is_file() else None
