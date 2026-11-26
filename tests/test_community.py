from io import BytesIO
from types import SimpleNamespace
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from PIL import Image

from API.errors import register_error_handlers
from API.dependencies import optional_user
from API.routes.community import router
from Community.store import CommunityStore
import pytest


def test_featured_is_public_separate_and_images_are_allowlisted(tmp_path):
    store = CommunityStore(tmp_path / 'community'); store.initialize()
    app = FastAPI(); app.state.community = store; app.include_router(router)
    with TestClient(app) as client:
        response = client.get('/api/v1/community/featured')
        assert response.status_code == 200
        items = response.json()['items']
        assert len(items) >= 4
        for item in items:
            assert item['source_url'].startswith('https://')
            assert item['image_source_url'].startswith('https://commons.wikimedia.org/wiki/File:')
            photo = client.get(item['image'])
            assert photo.status_code == 200 and photo.headers['content-type'] == 'image/jpeg'
            Image.open(BytesIO(photo.content)).verify()
        assert client.get('/api/v1/community/featured/images/not-an-item.jpg').status_code == 404
        assert client.get('/api/v1/community/posts').json()['posts'] == []


def test_public_feed_publish_likes_comments_delete_and_image(tmp_path):
    store = CommunityStore(tmp_path / 'community')
    store.initialize()
    app = FastAPI()
    app.state.community = store
    app.include_router(router)
    register_error_handlers(app)
    async def user(request: Request):
        name = request.headers.get('x-test-user')
        return SimpleNamespace(id=name, nickname=name) if name else None
    app.dependency_overrides[optional_user] = user
    image = BytesIO()
    Image.new('RGB', (25, 20), 'green').save(image, 'PNG')
    with TestClient(app) as client:
        assert client.get('/api/v1/community/posts').json()['posts'] == []
        assert client.post('/api/v1/community/posts', data={'content': 'test'}).status_code == 401
        created = client.post('/api/v1/community/posts', headers={'x-test-user': 'alice'},
                              data={'content': '今天种了番茄'}, files=[('images', ('photo.png', image.getvalue(), 'image/png'))])
        assert created.status_code == 201, created.text
        post = created.json(); post_id = post['id']
        assert post['is_mine'] and post['author'] == 'alice' and len(post['images']) == 1
        photo = client.get(post['images'][0])
        assert photo.status_code == 200 and photo.headers['content-type'] == 'image/jpeg'
        assert client.get('/api/v1/community/posts').json()['posts'][0]['is_mine'] is False
        assert client.put(f'/api/v1/community/posts/{post_id}/like', headers={'x-test-user': 'bob'}).json()['likes'] == 1
        assert client.put(f'/api/v1/community/posts/{post_id}/like', headers={'x-test-user': 'bob'}).json()['likes'] == 1
        assert client.delete(f'/api/v1/community/posts/{post_id}/like', headers={'x-test-user': 'bob'}).json()['likes'] == 0
        comment = client.post(f'/api/v1/community/posts/{post_id}/comments', headers={'x-test-user': 'bob'}, json={'content':'长得真好'})
        assert comment.status_code == 201 and comment.json()['comments'][0]['author'] == 'bob'
        assert client.get('/api/v1/community/posts').json()['posts'][0]['comments'] == 1
        assert client.delete(f'/api/v1/community/posts/{post_id}', headers={'x-test-user': 'bob'}).status_code == 403
        assert CommunityStore(tmp_path / 'community').feed(None, 20)['posts'][0]['id'] == post_id
        assert client.delete(f'/api/v1/community/posts/{post_id}', headers={'x-test-user': 'alice'}).status_code == 204
        assert client.get(post['images'][0]).status_code == 404
        assert client.get(f'/api/v1/community/posts/{post_id}/comments').status_code == 404


def test_invalid_upload_and_cursor(tmp_path):
    store = CommunityStore(tmp_path / 'community'); store.initialize()
    app = FastAPI(); app.state.community = store; app.include_router(router)
    app.dependency_overrides[optional_user] = lambda: SimpleNamespace(id='alice',nickname='alice')
    with TestClient(app) as client:
        assert client.post('/api/v1/community/posts', data={'content': '   '}).status_code == 422
        assert client.post('/api/v1/community/posts', files=[('images', ('bad.jpg', b'not a photo','image/jpeg'))]).status_code == 422
        for i in range(3):
            assert client.post('/api/v1/community/posts', data={'content': f'post {i}'}).status_code == 201
        first = client.get('/api/v1/community/posts?limit=2').json()
        second = client.get('/api/v1/community/posts', params={'limit':2,'before':first['next_cursor']}).json()
        assert [x['content'] for x in first['posts']] == ['post 2','post 1']
        assert [x['content'] for x in second['posts']] == ['post 0'] and second['next_cursor'] is None


def test_image_decode_does_not_use_model_heif_fallback(monkeypatch):
    from fastapi import HTTPException
    from Community.store import prepare_image
    def model_patched_open(*args, **kwargs):
        raise ModuleNotFoundError('optional HEIF decoder is not installed')
    image = BytesIO(); Image.new('RGB', (20, 20), 'green').save(image, 'PNG')
    monkeypatch.setattr(Image, 'open', model_patched_open)
    assert prepare_image(image.getvalue()).startswith(b'\xff\xd8')
    with pytest.raises(HTTPException) as rejected: prepare_image(b'not a photograph')
    assert rejected.value.status_code == 422


def test_feed_rejects_cursor_outside_sqlite_integer_range(tmp_path):
    community = CommunityStore(tmp_path/'community'); community.initialize()
    app=FastAPI(); app.state.community=community; app.include_router(router)
    app.dependency_overrides[optional_user]=lambda:None
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get('/api/v1/community/posts?before=9223372036854775808').status_code == 422
        assert client.get('/api/v1/community/posts?before=9223372036854775807').status_code == 200


def test_personalized_community_responses_disable_caching(tmp_path):
    from API.middleware import PrivateResponseMiddleware
    community=CommunityStore(tmp_path/'community'); community.initialize()
    app=FastAPI(); app.state.community=community; app.include_router(router)
    app.add_middleware(PrivateResponseMiddleware); register_error_handlers(app)
    app.dependency_overrides[optional_user]=lambda: SimpleNamespace(id='alice', nickname='alice')
    with TestClient(app) as client:
        post=client.post('/api/v1/community/posts', data={'content':'今天检查了大棚'})
        assert post.status_code == 201
        identifier=post.json()['id']
        liked=client.put(f'/api/v1/community/posts/{identifier}/like')
        assert liked.json()['liked'] is True
        for response in [post, liked, client.get('/api/v1/community/posts?limit=0'),
                         client.get('/api/v1/community/posts/'+'0'*32+'/comments')]:
            assert response.headers.get('cache-control') == 'no-store'
        image=client.get('/api/v1/community/featured').json()['items'][0]['image']
        assert client.get(image).headers['cache-control'] == 'public, max-age=86400'


def test_real_accounts_cross_user_access(tmp_path):
    from API.routes.users import router as users_router
    from Users.store import UserStore
    users = UserStore(tmp_path / 'users.sqlite3', 3600); users.initialize()
    community = CommunityStore(tmp_path / 'community'); community.initialize()
    app = FastAPI(); app.state.users = users; app.state.community = community
    app.include_router(users_router); app.include_router(router); register_error_handlers(app)
    with TestClient(app) as client:
        a = client.post('/api/v1/auth/register', json={'username':'grower_a','password':'password123','nickname':'甲'}).json()
        b = client.post('/api/v1/auth/register', json={'username':'grower_b','password':'password123','nickname':'乙'}).json()
        ah = {'Authorization': 'Bearer ' + a['access_token']}
        bh = {'Authorization': 'Bearer ' + b['access_token']}
        created = client.post('/api/v1/community/posts', data={'content':'今天的农事'}, headers=ah)
        assert created.status_code == 201
        post_id = created.json()['id']
        public = client.get('/api/v1/community/posts')
        assert public.headers['cache-control'] == 'no-store'
        assert public.json()['posts'][0]['author'] == '甲'
        assert client.get('/api/v1/community/posts', headers=ah).json()['posts'][0]['is_mine'] is True
        assert client.get('/api/v1/community/posts', headers=bh).json()['posts'][0]['is_mine'] is False
        assert client.put(f'/api/v1/community/posts/{post_id}/like', headers=bh).json()['liked'] is True
        assert client.delete(f'/api/v1/community/posts/{post_id}', headers=bh).status_code == 403
        assert client.delete(f'/api/v1/community/posts/{post_id}', headers=ah).status_code == 204
