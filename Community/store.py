from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import sqlite3
import time
import uuid

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError
# Keep Pillow's decoder before the recognition model adds its optional HEIF fallback.
from PIL.Image import open as open_pillow_image

MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_PIXELS = 20_000_000


def prepare_image(data: bytes) -> bytes:
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(422, '每张图片须小于 3 MB')
    try:
        with open_pillow_image(BytesIO(data)) as source:
            if source.format not in {'JPEG', 'PNG', 'WEBP'} or source.width * source.height > MAX_PIXELS:
                raise ValueError('unsupported image')
            source.load()
            photo = ImageOps.exif_transpose(source).convert('RGB')
            photo.thumbnail((1600, 1600))
            buffer = BytesIO()
            photo.save(buffer, format='JPEG', quality=84, optimize=True)
            return buffer.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise HTTPException(422, '图片格式无效或尺寸过大') from error


class CommunityStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.photos = self.root / 'photos'
        self.database = self.root / 'community.sqlite3'

    def initialize(self):
        self.photos.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS posts (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL, nickname TEXT NOT NULL, content TEXT NOT NULL,
                created_at REAL NOT NULL
              );
              CREATE TABLE IF NOT EXISTS photos (
                id TEXT PRIMARY KEY, post_id TEXT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
                position INTEGER NOT NULL
              );
              CREATE TABLE IF NOT EXISTS likes (
                post_id TEXT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL, PRIMARY KEY(post_id, user_id)
              );
              CREATE TABLE IF NOT EXISTS comments (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                post_id TEXT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL, nickname TEXT NOT NULL, content TEXT NOT NULL,
                created_at REAL NOT NULL
              );
              CREATE INDEX IF NOT EXISTS comments_post_seq ON comments(post_id, seq);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def create(self, user, content: str, images: list[bytes]):
        identifier = uuid.uuid4().hex
        photo_ids = [uuid.uuid4().hex for _ in images]
        written = []
        try:
            for image_id, data in zip(photo_ids, images):
                path = self.photos / f'{image_id}.jpg'
                with path.open('xb') as out:
                    written.append(path)
                    out.write(data)
            with self.connect() as db:
                db.execute('INSERT INTO posts(id,user_id,nickname,content,created_at) VALUES(?,?,?,?,?)',
                           (identifier, user.id, user.nickname, content, time.time()))
                db.executemany('INSERT INTO photos(id,post_id,position) VALUES(?,?,?)',
                               [(photo_id, identifier, index) for index, photo_id in enumerate(photo_ids)])
        except Exception:
            for path in written:
                path.unlink(missing_ok=True)
            raise
        return self.get_post(identifier, user.id)

    @staticmethod
    def _format(db, row, viewer):
        post_id = row['id']
        photos = db.execute('SELECT id FROM photos WHERE post_id=? ORDER BY position', (post_id,)).fetchall()
        counts = db.execute('SELECT COUNT(*) AS total, COALESCE(MAX(user_id=?),0) AS liked FROM likes WHERE post_id=?',
                            (viewer or '', post_id)).fetchone()
        comments = db.execute('SELECT COUNT(*) FROM comments WHERE post_id=?', (post_id,)).fetchone()[0]
        return {'id': post_id, 'author': row['nickname'], 'content': row['content'],
                'created_at': row['created_at'], 'images': [f"/api/v1/community/images/{p['id']}.jpg" for p in photos],
                'likes': counts['total'], 'liked': bool(counts['liked']), 'comments': comments,
                'is_mine': bool(viewer and viewer == row['user_id'])}

    def get_post(self, post_id, viewer=None):
        with self.connect() as db:
            row = db.execute('SELECT * FROM posts WHERE id=?', (post_id,)).fetchone()
            if row is None:
                raise HTTPException(404, '动态不存在')
            return self._format(db, row, viewer)

    def feed(self, before, limit, viewer=None):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM posts WHERE seq < ? ORDER BY seq DESC LIMIT ?',
                              (before or 9223372036854775807, limit + 1)).fetchall()
            visible = rows[:limit]
            return {'posts': [self._format(db, row, viewer) for row in visible],
                    'next_cursor': visible[-1]['seq'] if len(rows) > limit else None}

    def delete(self, post_id, user_id, *, moderate=False):
        with self.connect() as db:
            row = db.execute('SELECT user_id FROM posts WHERE id=?', (post_id,)).fetchone()
            if row is None: raise HTTPException(404, '动态不存在')
            if not moderate and row['user_id'] != user_id: raise HTTPException(403, '只能删除自己的动态')
            names = [r['id'] for r in db.execute('SELECT id FROM photos WHERE post_id=?', (post_id,))]
            db.execute('DELETE FROM posts WHERE id=?', (post_id,))
        for name in names:
            try: (self.photos / f'{name}.jpg').unlink(missing_ok=True)
            except OSError: pass

    def delete_comment(self, post_id, comment_id):
        with self.connect() as db:
            deleted = db.execute('DELETE FROM comments WHERE post_id=? AND id=?', (post_id, comment_id))
            if deleted.rowcount == 0:
                raise HTTPException(404, '评论不存在')

    def set_like(self, post_id, user_id, liked):
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM posts WHERE id=?', (post_id,)).fetchone():
                raise HTTPException(404, '动态不存在')
            if liked: db.execute('INSERT OR IGNORE INTO likes(post_id,user_id) VALUES(?,?)', (post_id,user_id))
            else: db.execute('DELETE FROM likes WHERE post_id=? AND user_id=?', (post_id,user_id))
        return self.get_post(post_id, user_id)

    def comments_for(self, post_id):
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM posts WHERE id=?', (post_id,)).fetchone():
                raise HTTPException(404, '动态不存在')
            rows = db.execute('SELECT id,nickname,content,created_at FROM comments WHERE post_id=? ORDER BY seq DESC LIMIT 100', (post_id,)).fetchall()
            return [dict(id=r['id'], author=r['nickname'], content=r['content'], created_at=r['created_at']) for r in reversed(rows)]

    def comment(self, post_id, user, content):
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM posts WHERE id=?', (post_id,)).fetchone():
                raise HTTPException(404, '动态不存在')
            db.execute('INSERT INTO comments(id,post_id,user_id,nickname,content,created_at) VALUES(?,?,?,?,?,?)',
                       (uuid.uuid4().hex, post_id, user.id, user.nickname, content, time.time()))
        return self.comments_for(post_id)

    def photo(self, photo_id):
        with self.connect() as db:
            exists = db.execute('SELECT 1 FROM photos WHERE id=?', (photo_id,)).fetchone()
        path = self.photos / f'{photo_id}.jpg'
        if not exists or not path.is_file(): raise HTTPException(404, '图片不存在')
        return path
