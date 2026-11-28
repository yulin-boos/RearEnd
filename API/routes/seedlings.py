from typing import Annotated
from fastapi import APIRouter, HTTPException, Path, Request
from fastapi.responses import FileResponse

from Seedlings.catalog import DATA_DIR, SeedlingCatalog, published_catalog

router = APIRouter(prefix='/api/v1/seedlings', tags=['种苗信息'])


@router.get('/catalog', response_model=SeedlingCatalog, summary='种苗供应、品种和苗场资料')
def seedling_catalog(request: Request):
    return published_catalog(getattr(request.app.state, 'publication', None))


@router.get('/images/{filename}', response_class=FileResponse, summary='种苗商品图片')
def seedling_image(request: Request, filename: Annotated[str, Path(pattern=r'^\d{1,15}\.jpg$')]):
    catalog = seedling_catalog(request)
    if not any(item.image == f'/api/v1/seedlings/images/{filename}' for item in catalog.offers):
        raise HTTPException(status_code=404, detail='种苗图片不存在')
    path = DATA_DIR / 'images' / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail='种苗图片不存在')
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'public, max-age=86400'})
