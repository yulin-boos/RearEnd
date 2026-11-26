from fastapi import FastAPI
from fastapi.testclient import TestClient
from datetime import date
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image

from API.routes.seedlings import router
from Seedlings.catalog import DATA_DIR, read_catalog


def test_catalog_references_and_real_images():
    catalog = read_catalog()
    assert len(catalog.offers) >= 40
    assert len(catalog.nurseries) >= 10
    date.fromisoformat(catalog.capturedAt)
    assert {'黄瓜', '番茄', '辣椒', '茄子', '苦瓜', '草莓', '西兰花', '生菜'}.issubset(catalog.categories)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get('/api/v1/seedlings/catalog')
        assert response.status_code == 200
        data = response.json()
        assert data['offers'][0]['sourceUrl'].startswith('https://www.cnhnb.com/gongying/')
        assert data['nurseries'][0]['images'][0] == data['offers'][0]['image']
        for offer in data['offers']:
            image = client.get(offer['image'])
            assert image.status_code == 200
            assert image.headers['content-type'] == 'image/jpeg'
            assert image.content[:2] == b'\xff\xd8'
            with Image.open(BytesIO(image.content)) as photo:
                photo.load()
                assert min(photo.size) >= 120
        assert client.get('/api/v1/seedlings/images/999999.jpg').status_code == 404
        assert client.get('/api/v1/seedlings/images/catalog.json').status_code == 422


def test_expanded_catalog_has_attributed_images_and_accessible_supplier_groups():
    catalog = read_catalog()
    sources = json.loads((DATA_DIR / 'sources.json').read_text(encoding='utf-8'))
    assert sources['capturedAt'] == catalog.capturedAt
    records = {item['id']: item for item in sources['items']}
    assert set(records) == {offer.id for offer in catalog.offers}
    for offer in catalog.offers:
        source = records[offer.id]
        assert source['sourceUrl'] == offer.sourceUrl
        assert source['imageSourceUrl'].startswith('https://image.cnhnb.com/')
        assert source['imageSha256'] == sha256((DATA_DIR / 'images' / f'{offer.id}.jpg').read_bytes()).hexdigest()
        assert float(offer.price) > 0 and int(offer.minimum) > 0
    for nursery in catalog.nurseries:
        supplied = [offer for offer in catalog.offers if offer.shopName == nursery.name]
        assert len(supplied) >= 2
        assert all(records[offer.id]['shopSourceUrl'] == nursery.sourceUrl for offer in supplied)
        assert set(nursery.images).issubset({offer.image for offer in supplied})
