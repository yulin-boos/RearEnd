"""Single-use login challenges. Only the SMS provider receives verification codes."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from alibabacloud_dypnsapi20170525.client import Client
from alibabacloud_dypnsapi20170525.models import CheckSmsVerifyCodeRequest, SendSmsVerifyCodeRequest
from alibabacloud_tea_openapi.models import Config

from Common.errors import UserError

VALID_SECONDS = 300
RESEND_SECONDS = 60
MAX_ATTEMPTS = 5


def invalid_code():
    return UserError(400, "sms_code_invalid", "验证码无效或已过期，请检查或重新获取。")


class AliyunSms:
    def __init__(self, settings):
        self.sign = settings.sms_sign_name.strip()
        self.template = settings.sms_template_code.strip()
        self.client = None
        if self.sign and self.template and settings.sms_access_key_id and settings.sms_access_key_secret:
            self.client = Client(Config(access_key_id=settings.sms_access_key_id.get_secret_value(),
                access_key_secret=settings.sms_access_key_secret.get_secret_value(), region_id="cn-hangzhou",
                endpoint="dypnsapi.aliyuncs.com", connect_timeout=5000, read_timeout=10000))

    def require_ready(self):
        if self.client is None:
            raise UserError(503, "sms_not_configured", "短信服务尚未配置，请使用账号密码登录。")

    def _call(self, method, request):
        # Upstream exceptions may contain the signed request or the code. Never forward or log them.
        try:
            body = method(request).body
            code = body.code
            if body.success is True and code == "OK" and body.model is not None:
                return body.model
        except Exception as error:
            code = getattr(error, "code", "")
        if code in ("BUSINESS_LIMIT_CONTROL", "FREQUENCY_FAIL"):
            raise UserError(429, "sms_rate_limit", "验证码请求过于频繁，请稍后再试。")
        raise UserError(503, "sms_provider_unavailable", "短信认证服务暂不可用，请稍后重试。")

    def send(self, phone, identifier):
        self._call(self.client.send_sms_verify_code, SendSmsVerifyCodeRequest(
            country_code="86", phone_number=phone, out_id=identifier, sign_name=self.sign,
            template_code=self.template, template_param='{"code":"##code##","min":"5"}',
            code_length=6, code_type=1, valid_time=VALID_SECONDS, interval=RESEND_SECONDS,
            duplicate_policy=1, return_verify_code=False))

    def check(self, phone, identifier, code):
        model = self._call(self.client.check_sms_verify_code, CheckSmsVerifyCodeRequest(
            country_code="86", phone_number=phone, out_id=identifier, verify_code=code))
        return model.verify_result == "PASS" and model.out_id == identifier


class SmsChallenges:
    def __init__(self, path: Path, provider):
        self.path = path
        self.provider = provider

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sms_challenges (
                id TEXT PRIMARY KEY, phone TEXT NOT NULL, ip TEXT NOT NULL, purpose TEXT NOT NULL,
                user_id TEXT NOT NULL, created REAL NOT NULL, active INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0)""")
            db.execute("CREATE INDEX IF NOT EXISTS sms_phone_time ON sms_challenges(phone,created)")
            db.execute("CREATE INDEX IF NOT EXISTS sms_ip_time ON sms_challenges(ip,created)")

    def send(self, phone, purpose, user_id, ip):
        self.provider.require_ready()
        identifier = uuid4().hex
        now = time.time()
        with self.transaction() as db:
            db.execute("DELETE FROM sms_challenges WHERE created <= ?", (now - 86400,))
            latest, count = db.execute("SELECT MAX(created),COUNT(*) FROM sms_challenges WHERE phone=?", (phone,)).fetchone()
            ip_count = db.execute("SELECT COUNT(*) FROM sms_challenges WHERE ip=? AND created>?", (ip, now-3600)).fetchone()[0]
            if latest is not None and now-latest < RESEND_SECONDS:
                raise UserError(429, "sms_rate_limit", "同一手机号每 60 秒可获取一次验证码，请稍后再试。")
            if count >= 10 or ip_count >= 30:
                raise UserError(429, "sms_rate_limit", "验证码请求过于频繁，请稍后再试。")
            db.execute("UPDATE sms_challenges SET active=-1 WHERE phone=? AND active>=0", (phone,))
            db.execute("INSERT INTO sms_challenges(id,phone,purpose,user_id,ip,created) VALUES(?,?,?,?,?,?)",
                       (identifier, phone, purpose, user_id, ip, now))
        self.provider.send(phone, identifier)
        with self.transaction() as db:
            if not db.execute("UPDATE sms_challenges SET active=1 WHERE id=? AND active=0", (identifier,)).rowcount:
                raise invalid_code()
        return {"challenge_id": identifier, "resend_after": RESEND_SECONDS, "expires_in": VALID_SECONDS}

    def verify(self, identifier, code, purpose, actor=None):
        self.provider.require_ready()
        with self.transaction() as db:
            row = db.execute("""SELECT * FROM sms_challenges WHERE id=? AND purpose=? AND active=1
                AND created>? AND attempts<?""", (identifier, purpose, time.time()-VALID_SECONDS, MAX_ATTEMPTS)).fetchone()
            if not row or (actor is not None and row["user_id"] != actor):
                raise invalid_code()
            db.execute("UPDATE sms_challenges SET attempts=attempts+1 WHERE id=?", (identifier,))
        if not self.provider.check(row["phone"], identifier, code):
            raise invalid_code()
        # Recheck after network I/O. Concurrent verifications can issue only one grant.
        with self.transaction() as db:
            if not db.execute("UPDATE sms_challenges SET active=-1 WHERE id=? AND active=1 AND created>?",
                              (identifier, time.time()-VALID_SECONDS)).rowcount:
                raise invalid_code()
        return row["user_id"], row["phone"]
