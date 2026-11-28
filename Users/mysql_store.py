import secrets
import time
from uuid import uuid4

import pymysql

from Common.database import timestamp, utc_datetime
from Common.errors import UserError
from Users.schemas import LoginResponse, RoleUpdate, UserListResponse, UserProfile
from Users.security import DUMMY_PASSWORD_HASH, hash_password, token_hash, verify_password


class MySQLUserStore:
    def __init__(self, database, session_ttl_seconds):
        self.database = database
        self.session_ttl_seconds = session_ttl_seconds

    def initialize(self):
        with self.database.cursor() as cursor:
            cursor.execute("DELETE FROM auth_sessions WHERE expires_at <= %s", (utc_datetime(time.time()),))

    @staticmethod
    def profile(row):
        fields = {field: row[field] for field in UserProfile.model_fields}
        for field in ("created_at", "updated_at"):
            fields[field] = timestamp(fields[field])
        return UserProfile(**fields)

    def _session(self, cursor, user):
        now = time.time()
        expires_at = now + self.session_ttl_seconds
        token = secrets.token_urlsafe(32)
        cursor.execute("INSERT INTO auth_sessions (token_hash,user_id,created_at,expires_at) VALUES (%s,%s,%s,%s)",
                       (token_hash(token), user.id, utc_datetime(now), utc_datetime(expires_at)))
        return LoginResponse(access_token=token, expires_at=expires_at, user=user)

    def register(self, body):
        self.initialize()
        encoded = hash_password(body.password)
        now = utc_datetime(time.time())
        identifier = uuid4().hex
        try:
            with self.database.cursor() as cursor:
                cursor.execute("""INSERT INTO users
                    (id,username,password_hash,nickname,role,created_at,updated_at) VALUES (%s,%s,%s,%s,'user',%s,%s)""",
                    (identifier, body.username, encoded, body.nickname or body.username[:20], now, now))
                cursor.execute("SELECT * FROM users WHERE id=%s", (identifier,))
                return self._session(cursor, self.profile(cursor.fetchone()))
        except pymysql.IntegrityError as error:
            if error.args[0] != 1062 or "uq_users_username" not in str(error):
                raise
            raise UserError(409, "username_taken", "这个账号已被注册，请更换账号。") from None

    def login(self, body):
        with self.database.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE username=%s", (body.username,))
            row = cursor.fetchone()
        valid = verify_password(body.password, row["password_hash"] if row else DUMMY_PASSWORD_HASH)
        if row is None or not valid:
            raise UserError(401, "invalid_credentials", "账号或密码不正确。")
        self.initialize()
        with self.database.cursor() as cursor:
            return self._session(cursor, self.profile(row))

    def authenticate(self, token):
        if not 32 <= len(token) <= 128:
            raise UserError(401, "invalid_session", "登录已失效，请重新登录。")
        with self.database.cursor() as cursor:
            cursor.execute("""SELECT users.* FROM auth_sessions JOIN users ON users.id=auth_sessions.user_id
                WHERE token_hash=%s AND expires_at>%s""", (token_hash(token), utc_datetime(time.time())))
            row = cursor.fetchone()
        if row is None:
            raise UserError(401, "invalid_session", "登录已失效，请重新登录。")
        return self.profile(row)

    def logout(self, token):
        with self.database.cursor() as cursor:
            cursor.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (token_hash(token),))

    def phone_owner(self, phone):
        with self.database.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE login_phone=%s", (phone,))
            row = cursor.fetchone()
            return row["id"] if row else ""

    def login_phone(self, user_id):
        with self.database.cursor() as cursor:
            cursor.execute("SELECT login_phone FROM users WHERE id=%s", (user_id,))
            return cursor.fetchone()["login_phone"]

    def bind_phone(self, user_id, phone, password):
        try:
            with self.database.cursor() as cursor:
                cursor.execute("SELECT password_hash FROM users WHERE id=%s FOR UPDATE", (user_id,))
                row = cursor.fetchone()
                if not row or not verify_password(password, row["password_hash"]):
                    raise UserError(400, "binding_password_invalid", "当前账号密码不正确，请重新获取验证码后绑定。")
                cursor.execute("UPDATE users SET login_phone=%s,updated_at=%s WHERE id=%s",
                               (phone, utc_datetime(time.time()), user_id))
        except pymysql.IntegrityError as error:
            if error.args[0] != 1062:
                raise
            raise UserError(409, "phone_in_use", "该手机号已绑定其他账号。") from None

    def login_by_phone(self, user_id, phone):
        with self.database.cursor() as cursor:
            cursor.execute("SELECT * FROM users WHERE id=%s AND login_phone=%s FOR UPDATE", (user_id, phone))
            row = cursor.fetchone()
            if not row:
                raise UserError(409, "phone_not_bound", "请先用账号密码登录，在「我的」里绑定登录手机号。")
            return self._session(cursor, self.profile(row))

    def update_profile(self, identifier, body):
        changes = body.model_dump(exclude_unset=True)
        assignments = ",".join(field + "=%s" for field in changes)
        with self.database.cursor() as cursor:
            cursor.execute(f"UPDATE users SET {assignments},updated_at=%s WHERE id=%s",
                           (*changes.values(), utc_datetime(time.time()), identifier))
            cursor.execute("SELECT * FROM users WHERE id=%s", (identifier,))
            row = cursor.fetchone()
        if row is None:
            raise UserError(401, "invalid_session", "登录已失效，请重新登录。")
        return self.profile(row)

    def list_users(self, limit=20, offset=0, role=None):
        clause = " WHERE role=%s" if role is not None else ""
        parameters = (role,) if role is not None else ()
        with self.database.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS total FROM users" + clause, parameters)
            total = cursor.fetchone()["total"]
            cursor.execute("SELECT * FROM users" + clause + " ORDER BY created_at,id LIMIT %s OFFSET %s",
                           (*parameters, limit, offset))
            rows = cursor.fetchall()
        return UserListResponse(users=[self.profile(row) for row in rows], total=total, limit=limit, offset=offset)

    def set_role(self, identifier, role, actor_id):
        role = RoleUpdate(role=role).role
        with self.database.cursor() as cursor:
            # Lock the shared administrator set before the target to serialize promotions and demotions.
            cursor.execute("SELECT id FROM users WHERE role='admin' ORDER BY id FOR UPDATE")
            admins = {row["id"] for row in cursor.fetchall()}
            if actor_id not in admins:
                raise UserError(403, "admin_required", "此操作需要管理员权限。")
            cursor.execute("SELECT * FROM users WHERE id=%s FOR UPDATE", (identifier,))
            row = cursor.fetchone()
            if row is None:
                raise UserError(404, "user_not_found", "用户不存在。")
            if row["role"] == "admin" and role == "user" and len(admins) == 1:
                raise UserError(409, "last_admin", "至少需要保留一个管理员。")
            if row["role"] != role:
                cursor.execute("UPDATE users SET role=%s,updated_at=%s WHERE id=%s",
                               (role, utc_datetime(time.time()), identifier))
                cursor.execute("SELECT * FROM users WHERE id=%s", (identifier,))
                row = cursor.fetchone()
            return self.profile(row)

    def bootstrap_admin(self, username):
        """Trusted local operator only; the shared locking protocol also serializes bootstrap."""
        with self.database.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE role='admin' ORDER BY id FOR UPDATE")
            admins = cursor.fetchall()
            cursor.execute("SELECT * FROM users WHERE username=%s FOR UPDATE", (username.strip().lower(),))
            row = cursor.fetchone()
            if row is None:
                raise UserError(404, "user_not_found", "请先注册这个账号，再设置管理员。")
            if row["role"] == "admin":
                return self.profile(row)
            if admins:
                raise UserError(409, "admin_already_initialized", "已有管理员，请通过管理员接口修改角色。")
            cursor.execute("UPDATE users SET role='admin',updated_at=%s WHERE id=%s", (utc_datetime(time.time()), row["id"]))
            cursor.execute("SELECT * FROM users WHERE id=%s", (row["id"],))
            return self.profile(cursor.fetchone())
