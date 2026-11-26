from typing import Annotated
from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from API.dependencies import authenticated_user, optional_user
from Community.featured import featured_image, featured_items
from Community.store import MAX_IMAGE_BYTES, prepare_image
from Users.schemas import UserProfile

router = APIRouter(prefix='/api/v1/community', tags=['农友圈'])
PostId = Annotated[str, Path(pattern=r'^[0-9a-f]{32}$')]


class CommentInput(BaseModel):
    content: str = Field(min_length=1, max_length=300)

    @field_validator('content')
    @classmethod
    def not_blank(cls, value):
        value = value.strip()
        if not value: raise ValueError('评论不能为空')
        return value


def store(request: Request):
    return request.app.state.community


@router.get('/posts', summary='查看农友圈动态')
def feed(request: Request, response: Response, user: Annotated[UserProfile | None, Depends(optional_user)],
         before: Annotated[int | None, Query(ge=1, le=9223372036854775807)] = None,
         limit: Annotated[int, Query(ge=1, le=30)] = 20):
    response.headers['Cache-Control'] = 'no-store'
    return store(request).feed(before, limit, user.id if user else None)


@router.post('/posts', status_code=201, summary='发布农友圈动态')
async def create(request: Request, user: Annotated[UserProfile, Depends(authenticated_user)],
                 content: Annotated[str, Form(max_length=1000)] = '',
                 images: Annotated[list[UploadFile], File()] = []):
    content = content.strip()
    if len(images) > 3: raise HTTPException(422, '最多选择 3 张图片')
    if not content and not images: raise HTTPException(422, '请输入内容或选择图片')
    prepared = []
    for upload in images:
        prepared.append(await run_in_threadpool(prepare_image, await upload.read(MAX_IMAGE_BYTES + 1)))
    return await run_in_threadpool(store(request).create, user, content, prepared)


@router.delete('/posts/{post_id}', status_code=204, summary='删除本人动态')
def delete(request: Request, post_id: PostId, user: Annotated[UserProfile, Depends(authenticated_user)]):
    store(request).delete(post_id, user.id)
    return Response(status_code=204)


@router.put('/posts/{post_id}/like', summary='点赞动态')
def like(request: Request, post_id: PostId, user: Annotated[UserProfile, Depends(authenticated_user)]):
    return store(request).set_like(post_id, user.id, True)


@router.delete('/posts/{post_id}/like', summary='取消点赞')
def unlike(request: Request, post_id: PostId, user: Annotated[UserProfile, Depends(authenticated_user)]):
    return store(request).set_like(post_id, user.id, False)


@router.get('/posts/{post_id}/comments', summary='查看评论')
def comments(request: Request, post_id: PostId):
    return {'comments': store(request).comments_for(post_id)}


@router.post('/posts/{post_id}/comments', status_code=201, summary='评论动态')
def comment(request: Request, post_id: PostId, body: CommentInput, user: Annotated[UserProfile, Depends(authenticated_user)]):
    return {'comments': store(request).comment(post_id, user, body.content)}


@router.get('/images/{image_id}.jpg', response_class=FileResponse, summary='查看农友圈图片')
def photo(request: Request, image_id: Annotated[str, Path(pattern=r'^[0-9a-f]{32}$')]):
    return FileResponse(store(request).photo(image_id), media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@router.get('/featured', summary='查看农事精选')
def featured():
    return {'items': featured_items()}


@router.get('/featured/images/{image_id}.jpg', response_class=FileResponse, summary='查看农事精选配图')
def featured_photo(image_id: Annotated[str, Path(pattern=r'^[a-z0-9-]{1,40}$')]):
    image = featured_image(image_id)
    if image is None:
        raise HTTPException(404, '图片不存在')
    return FileResponse(image, media_type='image/jpeg', headers={'Cache-Control': 'public, max-age=86400'})
