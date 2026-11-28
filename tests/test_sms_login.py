from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from Common.errors import UserError
from tests.test_chat import settings
from tests.test_users import PASSWORD, bearer, client, register
from Users.sms import SmsChallenges

BIND = "/api/v1/users/me/login-phone"
SEND = "/api/v1/auth/sms/send"
LOGIN = "/api/v1/auth/sms/login"
PHONE = "13900000001"
OTHER = "13900000002"


class TestGateway:
    """Replace only the network call. Exercise the real SDK request objects and result checks."""
    __test__ = False

    def __init__(self):
        self.sent = {}
        self.checks = []

    def send_sms_verify_code(self, request):
        assert request.country_code == "86" and request.valid_time == 300 and request.interval == 60
        assert request.return_verify_code is False and request.code_length == 6
        assert "##code##" in request.template_param and request.duplicate_policy == 1
        self.sent[request.out_id] = request.phone_number
        return SimpleNamespace(body=SimpleNamespace(code="OK", success=True, model=SimpleNamespace()))

    def check_sms_verify_code(self, request):
        self.checks.append(request.out_id)
        passed = self.sent[request.out_id] == request.phone_number and request.verify_code == "032891"
        model = SimpleNamespace(out_id=request.out_id, verify_result="PASS" if passed else "UNKNOWN")
        return SimpleNamespace(body=SimpleNamespace(code="OK", success=True, model=model))


@pytest.fixture
def gateway(client):
    gateway = TestGateway()
    client.app.state.sms.provider.client = gateway
    return gateway


def issue(client, phone=PHONE, headers=None):
    path = BIND + "/send" if headers else SEND
    reply = client.post(path, json={"phone": phone}, headers=headers or {})
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store", reply.text
    assert set(reply.json()) == {"challenge_id", "resend_after", "expires_in"}
    return {"challenge_id": reply.json()["challenge_id"], "code": "032891"}


def after_cooldown(client):
    with client.app.state.sms.transaction() as db:
        db.execute("UPDATE sms_challenges SET created=created-61")


def test_bind_and_login_existing_admin_then_change_phone(client, gateway):
    account = register(client, "gardener").json()
    client.app.state.users.bootstrap_admin("gardener")
    headers = bearer(account)
    client.patch("/api/v1/users/me", headers=headers, json={"phone": OTHER})
    assert client.get(BIND, headers=headers).json() == {"masked_phone": ""}
    code = issue(client, headers=headers)
    result = client.put(BIND, headers=headers, json=dict(code, password=PASSWORD))
    assert result.status_code == 200 and result.json() == {"masked_phone": "139****0001"}
    assert client.get(BIND, headers=headers).json() == result.json()
    after_cooldown(client)
    login = issue(client)
    logged = client.post(LOGIN, json=login)
    assert logged.status_code == 200
    assert logged.json()["user"]["id"] == account["user"]["id"] and logged.json()["user"]["role"] == "admin"
    assert logged.json()["user"]["phone"] == OTHER
    assert client.get("/api/v1/admin/users", headers=bearer(logged.json())).status_code == 200
    assert client.post(LOGIN, json=login).status_code == 400
    after_cooldown(client)
    old_login = issue(client)
    new_bind = issue(client, OTHER, headers=headers)
    assert client.put(BIND, headers=headers, json=dict(new_bind, password=PASSWORD)).status_code == 200
    assert client.post(LOGIN, json=old_login).json()["error"]["code"] == "phone_not_bound"


def test_unverified_contact_never_grants_access_and_only_owner_can_bind(client, gateway):
    headers = bearer(register(client).json())
    other = bearer(register(client, "another").json())
    client.patch("/api/v1/users/me", headers=headers, json={"phone": PHONE})
    public = issue(client)
    assert client.put(BIND, headers=headers, json=dict(public, password=PASSWORD)).status_code == 400
    assert client.post(LOGIN, json=public).json()["error"]["code"] == "phone_not_bound"
    after_cooldown(client)
    binding = issue(client, headers=headers)
    assert client.post(LOGIN, json=binding).status_code == 400
    assert client.put(BIND, headers=other, json=dict(binding, password=PASSWORD)).status_code == 400
    assert client.put(BIND, headers=headers, json=dict(binding, password="wrong-password")).status_code == 400
    assert client.get(BIND, headers=headers).json()["masked_phone"] == ""
    after_cooldown(client)
    binding = issue(client, headers=headers)
    assert client.put(BIND, headers=headers, json=dict(binding, password=PASSWORD)).status_code == 200
    after_cooldown(client)
    conflict = issue(client, headers=other)
    assert client.put(BIND, headers=other, json=dict(conflict, password=PASSWORD)).status_code == 409


def test_expiry_resend_limits_and_incorrect_attempts(client, gateway):
    code = issue(client)
    assert client.post(SEND, json={"phone": PHONE}).status_code == 429
    after_cooldown(client)
    fresh = issue(client)
    assert client.post(LOGIN, json=code).status_code == 400
    for _ in range(5):
        assert client.post(LOGIN, json=dict(fresh, code="000000")).status_code == 400
    assert client.post(LOGIN, json=fresh).status_code == 400 and len(gateway.checks) == 5
    after_cooldown(client)
    expired = issue(client)
    with client.app.state.sms.transaction() as db:
        db.execute("UPDATE sms_challenges SET created=created-301")
    assert client.post(LOGIN, json=expired).status_code == 400 and len(gateway.checks) == 5


def test_only_one_concurrent_grant_and_shared_rate_limits(client, gateway):
    account = register(client).json()
    client.app.state.users.bind_phone(account["user"]["id"], PHONE, PASSWORD)
    code = issue(client)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post(LOGIN, json=code).status_code, range(2)))
    assert sorted(results) == [200, 400]
    store = client.app.state.sms
    restarted = SmsChallenges(store.path, store.provider)
    restarted.initialize()
    with pytest.raises(UserError) as failure:
        restarted.send(PHONE, "login", "", "another-ip")
    assert failure.value.status_code == 429
    for i in range(29):
        issue(client, f"138{i:08d}")
    assert client.post(SEND, json={"phone": OTHER}).status_code == 429


def test_sms_provider_fails_closed_and_session_is_required(client):
    assert client.post(SEND, json={"phone": PHONE}).json()["error"]["code"] == "sms_not_configured"
    assert client.post(SEND, json={"phone": "123"}).status_code == 422
    assert client.post(BIND + "/send", json={"phone": PHONE}).status_code == 401
    assert client.get(BIND).status_code == 401
    class FailingGateway(TestGateway):
        def send_sms_verify_code(self, request):
            raise RuntimeError("sensitive upstream error")
    client.app.state.sms.provider.client = FailingGateway()
    failure = client.post(SEND, json={"phone": PHONE})
    assert failure.status_code == 503 and "sensitive" not in failure.text
    assert register(client).status_code == 201
