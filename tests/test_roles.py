from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time

import pytest

from Common.errors import UserError
from Users.security import hash_password, token_hash
from Users.store import UserStore
from tests.test_chat import settings
from tests.test_users import PASSWORD, bearer, client, register


def first_admin(client):
    auth = register(client, "administrator").json()
    client.app.state.users.bootstrap_admin("administrator")
    return auth


def test_roles_are_returned_and_registration_defaults_to_user(client):
    auth = register(client).json()
    assert auth["user"]["role"] == "user"
    assert client.get("/api/v1/users/me", headers=bearer(auth)).json()["role"] == "user"
    client.app.state.users.bootstrap_admin("gardener")
    assert client.get("/api/v1/users/me", headers=bearer(auth)).json()["role"] == "admin"
    login = client.post("/api/v1/auth/login", json={"username": "gardener", "password": PASSWORD})
    assert login.json()["user"]["role"] == "admin"


@pytest.mark.parametrize("header,expected", [(None, 401), ("Basic invalid", 401), ("Bearer invalid", 401), ("regular", 403)])
def test_admin_routes_reject_anonymous_invalid_and_ordinary_users(client, header, expected):
    auth = register(client).json()
    headers = bearer(auth) if header == "regular" else ({"Authorization": header} if header else {})
    for response in [client.get("/api/v1/admin/users", headers=headers),
                     client.patch("/api/v1/admin/users/" + auth["user"]["id"] + "/role", headers=headers, json={"role": "admin"})]:
        assert response.status_code == expected
        assert response.headers["cache-control"] == "no-store"
    assert client.get("/api/v1/users/me", headers=bearer(auth)).json()["role"] == "user"


def test_registration_and_profile_cannot_set_roles(client):
    assert register(client, role="admin").status_code == 422
    auth = register(client).json()
    assert client.patch("/api/v1/users/me", headers=bearer(auth), json={"role": "admin"}).status_code == 422
    assert client.get("/api/v1/users/me", headers=bearer(auth)).json()["role"] == "user"


def test_admin_list_is_paginated_filtered_and_omits_credentials(client):
    admin = first_admin(client)
    other = register(client, "second_user").json()
    register(client, "third_user")
    headers = bearer(admin)
    response = client.get("/api/v1/admin/users", headers=headers, params={"limit": 1, "offset": 1})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    page = response.json()
    assert (page["total"], page["limit"], page["offset"]) == (3, 1, 1)
    assert page["users"][0]["id"] == other["user"]["id"]
    for role, total in [("admin", 1), ("user", 2)]:
        page = client.get("/api/v1/admin/users", headers=headers, params={"role": role}).json()
        assert page["total"] == total and all(user["role"] == role for user in page["users"])
    assert client.get("/api/v1/admin/users", headers=headers, params={"offset": 99}).json()["users"] == []
    text = response.text
    assert not any(field in text for field in ("password", "token", "access_token"))
    for params in [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"role": "owner"}]:
        assert client.get("/api/v1/admin/users", headers=headers, params=params).status_code == 422


@pytest.mark.parametrize("body", [{"role": "owner"}, {"role": "ADMIN"}, {"role": None}, {}, {"role": "admin", "username": "new"}])
def test_role_updates_reject_unknown_roles_and_extra_fields(client, body):
    admin = first_admin(client)
    user = register(client).json()
    response = client.patch("/api/v1/admin/users/" + user["user"]["id"] + "/role", headers=bearer(admin), json=body)
    assert response.status_code == 422
    assert client.get("/api/v1/users/me", headers=bearer(user)).json()["role"] == "user"


def test_promotions_and_demotions_apply_to_existing_sessions_immediately(client):
    admin = first_admin(client)
    user = register(client).json()
    path = "/api/v1/admin/users/" + user["user"]["id"] + "/role"
    promoted = client.patch(path, headers=bearer(admin), json={"role": "admin"})
    assert promoted.status_code == 200 and promoted.json()["role"] == "admin"
    assert client.get("/api/v1/admin/users", headers=bearer(user)).status_code == 200
    # The user's original token stays valid but loses admin access after demotion.
    assert client.patch(path, headers=bearer(admin), json={"role": "user"}).status_code == 200
    assert client.get("/api/v1/users/me", headers=bearer(user)).json()["role"] == "user"
    assert client.get("/api/v1/admin/users", headers=bearer(user)).status_code == 403
    assert client.patch(path, headers=bearer(user), json={"role": "admin"}).status_code == 403


def test_last_admin_is_retained_missing_users_return_404_and_noop_is_stable(client):
    admin = first_admin(client)
    path = "/api/v1/admin/users/" + admin["user"]["id"] + "/role"
    before = client.get("/api/v1/users/me", headers=bearer(admin)).json()
    assert client.patch(path, headers=bearer(admin), json={"role": "admin"}).json() == before
    blocked = client.patch(path, headers=bearer(admin), json={"role": "user"})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "last_admin"
    assert client.get("/api/v1/users/me", headers=bearer(admin)).json() == before
    missing = client.patch("/api/v1/admin/users/" + "0" * 32 + "/role", headers=bearer(admin), json={"role": "admin"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "user_not_found"


def test_store_rechecks_a_demoted_actor_and_serializes_last_admin_updates(client):
    first = first_admin(client)
    second = register(client).json()
    store = client.app.state.users
    first_id, second_id = first["user"]["id"], second["user"]["id"]
    store.set_role(second_id, "admin", first_id)

    def demote(identifier):
        try:
            return store.set_role(identifier, "user", identifier).role
        except UserError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(demote, [first_id, second_id]))
    assert results.count("user") == 1 and "last_admin" in results
    assert store.list_users(role="admin").total == 1
    demoted_id = first_id if results[0] == "user" else second_id
    with pytest.raises(UserError) as error:
        store.set_role(demoted_id, "admin", demoted_id)
    assert error.value.code == "admin_required"


def test_bootstrap_is_idempotent_and_cannot_add_another_admin(client):
    auth = register(client).json()
    other = register(client, "other_user").json()
    store = client.app.state.users
    profile = store.bootstrap_admin(" GARDENER ")
    assert profile.role == "admin" and profile.id == auth["user"]["id"]
    assert store.bootstrap_admin("gardener") == profile
    with pytest.raises(UserError) as error:
        store.bootstrap_admin("other_user")
    assert error.value.code == "admin_already_initialized"
    assert client.get("/api/v1/users/me", headers=bearer(other)).json()["role"] == "user"
    with pytest.raises(UserError) as error:
        store.bootstrap_admin("missing_user")
    assert error.value.code == "user_not_found"


def test_legacy_sqlite_migration_preserves_passwords_and_existing_tokens(settings):
    now = time.time()
    encoded = hash_password(PASSWORD)
    token = "old-session-token-" + "x" * 32
    with sqlite3.connect(settings.chat_db_path) as connection:
        connection.execute("""CREATE TABLE users (
            id TEXT PRIMARY KEY,username TEXT NOT NULL UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,
            nickname TEXT NOT NULL,phone TEXT NOT NULL DEFAULT '',bio TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,updated_at REAL NOT NULL)""")
        connection.execute("""CREATE TABLE auth_sessions (
            token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),created_at REAL NOT NULL,expires_at REAL NOT NULL)""")
        connection.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?)", ("a" * 32, "legacy_user", encoded, "旧用户", "", "", now, now))
        connection.execute("INSERT INTO auth_sessions VALUES (?,?,?,?)", (token_hash(token), "a" * 32, now, now + 3600))
    store = UserStore(settings.chat_db_path, 3600)
    store.initialize()
    store.initialize()
    assert store.authenticate(token).role == "user"
    store.bootstrap_admin("legacy_user")
    assert store.authenticate(token).role == "admin"
    with sqlite3.connect(settings.chat_db_path) as connection:
        assert connection.execute("SELECT password_hash FROM users").fetchone()[0] == encoded
        assert connection.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE users SET role='owner'")
    restarted = UserStore(settings.chat_db_path, 3600)
    restarted.initialize()
    assert restarted.authenticate(token).role == "admin"
