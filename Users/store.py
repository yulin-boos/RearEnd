from contextlib import closing, contextmanager
from pathlib import Path
import secrets
import sqlite3
import time
from uuid import uuid4

from Common.errors import UserError
from Users.schemas import LoginRequest, LoginResponse, ProfileUpdate, RegisterRequest, RoleUpdate, UserListResponse, UserProfile
from Users.security import DUMMY_PASSWORD_HASH, hash_password, token_hash, verify_password


class UserStore:
    """Share CHAT_DB_PATH with conversations; store only password and token hashes."""

    def __init__(self, path: Path, session_ttl_seconds: int):
        self.path = path
        self.session_ttl_seconds = session_ttl_seconds

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                nickname TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                bio TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )""")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)")}
            if "role" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin'))")
            if "login_phone" not in columns:
                connection.execute("ALTER TABLE users ADD COLUMN login_phone TEXT")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_login_phone ON users(login_phone)")
            connection.execute("CREATE INDEX IF NOT EXISTS users_role_id ON users(role, id)")
            connection.execute("""CREATE TABLE IF NOT EXISTS auth_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS auth_sessions_expiry ON auth_sessions(expires_at)")
            connection.execute("CREATE INDEX IF NOT EXISTS auth_sessions_user ON auth_sessions(user_id)")
            connection.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (time.time(),))

    @staticmethod
    def profile(row) -> UserProfile:
        return UserProfile(**{field: row[field] for field in UserProfile.model_fields})

    def _session(self, connection, user: UserProfile) -> LoginResponse:
        now = time.time()
        expires_at = now + self.session_ttl_seconds
        token = secrets.token_urlsafe(32)
        connection.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))
        connection.execute("INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                           (token_hash(token), user.id, now, expires_at))
        return LoginResponse(access_token=token, expires_at=expires_at, user=user)

    def register(self, body: RegisterRequest) -> LoginResponse:
        encoded = hash_password(body.password)
        now = time.time()
        identifier = uuid4().hex
        try:
            with self.connection() as connection:
                connection.execute("""INSERT INTO users
                    (id, username, password_hash, nickname, role, created_at, updated_at) VALUES (?, ?, ?, ?, 'user', ?, ?)""",
                    (identifier, body.username, encoded, body.nickname or body.username[:20], now, now))
                row = connection.execute("SELECT * FROM users WHERE id = ?", (identifier,)).fetchone()
                return self._session(connection, self.profile(row))
        except sqlite3.IntegrityError as error:
            if "users.username" not in str(error):
                raise
            raise UserError(409, "username_taken", "这个账号已被注册，请更换账号。") from None

    def login(self, body: LoginRequest) -> LoginResponse:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM users WHERE username = ?", (body.username,)).fetchone()
        valid = verify_password(body.password, row["password_hash"] if row else DUMMY_PASSWORD_HASH)
        if row is None or not valid:
            raise UserError(401, "invalid_credentials", "账号或密码不正确。")
        with self.connection() as connection:
            return self._session(connection, self.profile(row))

    def authenticate(self, token: str) -> UserProfile:
        if not 32 <= len(token) <= 128:
            raise UserError(401, "invalid_session", "登录已失效，请重新登录。")
        with self.connection() as connection:
            row = connection.execute("""SELECT users.* FROM auth_sessions
                JOIN users ON users.id = auth_sessions.user_id
                WHERE auth_sessions.token_hash = ? AND auth_sessions.expires_at > ?""",
                (token_hash(token), time.time())).fetchone()
        if row is None:
            raise UserError(401, "invalid_session", "登录已失效，请重新登录。")
        return self.profile(row)

    def phone_owner(self, phone):
        with self.connection() as db:
            row = db.execute("SELECT id FROM users WHERE login_phone=?", (phone,)).fetchone()
            return row["id"] if row else ""

    def login_phone(self, user_id):
        with self.connection() as db:
            return db.execute("SELECT login_phone FROM users WHERE id=?", (user_id,)).fetchone()[0]

    def bind_phone(self, user_id, phone, password):
        try:
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                user = db.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()
                if not user or not verify_password(password, user["password_hash"]):
                    raise UserError(400, "binding_password_invalid", "当前账号密码不正确，请重新获取验证码后绑定。")
                db.execute("UPDATE users SET login_phone=?,updated_at=? WHERE id=?", (phone, time.time(), user_id))
        except sqlite3.IntegrityError:
            raise UserError(409, "phone_in_use", "该手机号已绑定其他账号。") from None

    def login_by_phone(self, user_id, phone):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM users WHERE id=? AND login_phone=?", (user_id, phone)).fetchone()
            if not row:
                raise UserError(409, "phone_not_bound", "请先用账号密码登录，在「我的」里绑定登录手机号。")
            return self._session(db, self.profile(row))

    def logout(self, token: str):
        with self.connection() as connection:
            connection.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash(token),))

    def update_profile(self, identifier: str, body: ProfileUpdate) -> UserProfile:
        changes = body.model_dump(exclude_unset=True)
        # The schema permits only these profile fields, never an account ID or role.
        assignments = ", ".join(field + " = ?" for field in changes)
        with self.connection() as connection:
            connection.execute(f"UPDATE users SET {assignments}, updated_at = ? WHERE id = ?",
                               (*changes.values(), time.time(), identifier))
            row = connection.execute("SELECT * FROM users WHERE id = ?", (identifier,)).fetchone()
        if row is None:
            raise UserError(401, "invalid_session", "登录已失效，请重新登录。")
        return self.profile(row)

    def list_users(self, limit=20, offset=0, role=None) -> UserListResponse:
        clause = " WHERE role = ?" if role is not None else ""
        parameters = (role,) if role is not None else ()
        with self.connection() as connection:
            total = connection.execute("SELECT COUNT(*) FROM users" + clause, parameters).fetchone()[0]
            rows = connection.execute("SELECT * FROM users" + clause + " ORDER BY created_at, id LIMIT ? OFFSET ?",
                                      (*parameters, limit, offset)).fetchall()
        return UserListResponse(users=[self.profile(row) for row in rows], total=total, limit=limit, offset=offset)

    def set_role(self, identifier, role, actor_id) -> UserProfile:
        role = RoleUpdate(role=role).role
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            admins = {row["id"] for row in connection.execute("SELECT id FROM users WHERE role = 'admin'")}
            # Recheck inside the write transaction: a previously authorized actor can be demoted while waiting.
            if actor_id not in admins:
                raise UserError(403, "admin_required", "此操作需要管理员权限。")
            row = connection.execute("SELECT * FROM users WHERE id = ?", (identifier,)).fetchone()
            if row is None:
                raise UserError(404, "user_not_found", "用户不存在。")
            if row["role"] == "admin" and role == "user" and len(admins) == 1:
                raise UserError(409, "last_admin", "至少需要保留一个管理员。")
            if row["role"] != role:
                connection.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (role, time.time(), identifier))
                row = connection.execute("SELECT * FROM users WHERE id = ?", (identifier,)).fetchone()
            return self.profile(row)

    def bootstrap_admin(self, username) -> UserProfile:
        """Trusted local operator only; never called by a public registration endpoint."""
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
            if row is None:
                raise UserError(404, "user_not_found", "请先注册这个账号，再设置管理员。")
            if row["role"] == "admin":
                return self.profile(row)
            if connection.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]:
                raise UserError(409, "admin_already_initialized", "已有管理员，请通过管理员接口修改角色。")
            connection.execute("UPDATE users SET role = 'admin', updated_at = ? WHERE id = ?", (time.time(), row["id"]))
            return self.profile(connection.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone())
