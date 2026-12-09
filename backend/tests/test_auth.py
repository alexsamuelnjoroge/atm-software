import io
from datetime import timedelta

import pytest
from conftest import ADMIN, ADMIN_EMAIL, PASSWORD
from sqlalchemy import update

from atm_platform.auth import hash_password, verify_password
from atm_platform.db import utcnow
from atm_platform.models import UserSession

LOGIN = "/api/v1/auth/login"


def login(client, email=ADMIN_EMAIL, password=PASSWORD):
    return client.post(LOGIN, json={"email": email, "password": password})


def audit_actions(client) -> list[str]:
    return [e["action"] for e in client.get("/api/v1/audit", headers=ADMIN).json()]


# ---------- Passwords ----------

def test_password_hashes_are_salted_and_verify():
    a, b = hash_password("a long passphrase"), hash_password("a long passphrase")
    assert a != b and a.startswith("scrypt$")
    assert verify_password("a long passphrase", a)
    assert not verify_password("a long passphrasE", a)
    assert not verify_password("anything", "not-a-hash")


# ---------- Sign-in ----------

def test_login_returns_token_and_secure_cookie(client):
    r = login(client, email="  ADMIN@Test.Example ")  # emails are case-insensitive
    assert r.status_code == 200
    body = r.json()
    assert body["token"].startswith("ses_")
    assert body["user"]["role"] == "admin"
    assert "password_hash" not in body["user"]

    cookie = r.headers["set-cookie"].lower()
    assert "atm_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie and "path=/api" in cookie

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.json()["email"] == ADMIN_EMAIL


def test_wrong_password_and_unknown_email_look_the_same(client):
    wrong = login(client, password="not the password")
    unknown = login(client, email="nobody@test.example", password="not the password")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert audit_actions(client)[:2] == ["auth.login_failed", "auth.login_failed"]


def test_account_locks_after_repeated_failures_until_unlocked(client, make_user):
    make_user("viewer")
    for _ in range(5):
        assert login(client, "viewer@test.example", "wrong password!").status_code == 401
    locked = login(client, "viewer@test.example")  # even the right password is refused
    assert locked.status_code == 401 and "Too many" in locked.json()["detail"]

    user_id = next(u["id"] for u in client.get("/api/v1/users", headers=ADMIN).json() if u["role"] == "viewer")
    assert client.patch(f"/api/v1/users/{user_id}", json={"unlock": True}, headers=ADMIN).status_code == 200
    assert login(client, "viewer@test.example").status_code == 200


# ---------- Roles ----------

def test_roles_limit_what_users_can_do(client, make_user):
    viewer, operator = make_user("viewer"), make_user("operator")
    atm = {"id": "ATM-9", "name": "Nine"}

    for headers in (viewer, operator, ADMIN):
        assert client.get("/api/v1/atms", headers=headers).status_code == 200
        assert client.get("/api/v1/fleet/replenishment-plan", headers=headers).status_code == 200

    assert client.post("/api/v1/alerts/evaluate", headers=viewer).status_code == 403
    assert client.post("/api/v1/alerts/evaluate", headers=operator).status_code == 200

    assert client.post("/api/v1/atms", json=atm, headers=operator).status_code == 403
    assert client.get("/api/v1/users", headers=operator).status_code == 403
    assert client.get("/api/v1/audit", headers=operator).status_code == 403
    assert client.post("/api/v1/atms", json=atm, headers=ADMIN).status_code == 201
    assert "atm.registered" in audit_actions(client)


# ---------- Sessions ----------

def test_cookie_sessions_need_csrf_header_for_writes(client):
    assert login(client).status_code == 200  # the test client keeps the cookie
    assert client.get("/api/v1/atms").status_code == 200
    assert client.post("/api/v1/alerts/evaluate").status_code == 403
    assert client.post("/api/v1/alerts/evaluate", headers={"X-Requested-With": "fetch"}).status_code == 200


def test_logout_ends_the_session(client):
    token = login(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_idle_and_expired_sessions_are_rejected(client):
    token = login(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    with client.app.state.sessionmaker() as s:
        s.execute(update(UserSession).values(last_used_at=utcnow() - timedelta(minutes=61)))
        s.commit()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


# ---------- Managing users ----------

def test_disabling_a_user_signs_them_out_and_blocks_sign_in(client, make_user):
    viewer = make_user("viewer")
    user_id = client.get("/api/v1/auth/me", headers=viewer).json()["id"]

    r = client.patch(f"/api/v1/users/{user_id}", json={"disabled": True}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["disabled"] is True
    assert client.get("/api/v1/atms", headers=viewer).status_code == 401
    assert login(client, "viewer@test.example").status_code == 401


def test_last_admin_cannot_be_removed(client, make_user):
    admin_id = client.get("/api/v1/auth/me", headers=ADMIN).json()["id"]
    assert client.patch(f"/api/v1/users/{admin_id}", json={"role": "viewer"}, headers=ADMIN).status_code == 409
    assert client.patch(f"/api/v1/users/{admin_id}", json={"disabled": True}, headers=ADMIN).status_code == 409

    make_user("admin", email="second@test.example")
    assert client.patch(f"/api/v1/users/{admin_id}", json={"role": "operator"}, headers=ADMIN).status_code == 200


def test_user_validation(client):
    def create(**overrides):
        body = {"email": "new@test.example", "name": "New", "role": "viewer", "password": PASSWORD, **overrides}
        return client.post("/api/v1/users", json=body, headers=ADMIN)

    assert create(password="short").status_code == 422
    assert create(role="superuser").status_code == 422
    assert create(phone="0712345678").status_code == 422  # must be +254...
    assert create(phone="+254712345678").status_code == 201
    assert create(email="NEW@test.example").status_code == 409


def test_changing_password_keeps_this_session_and_ends_others(client):
    first = {"Authorization": f"Bearer {login(client).json()['token']}"}
    second = {"Authorization": f"Bearer {login(client).json()['token']}"}

    def change(current, new):
        body = {"current_password": current, "new_password": new}
        return client.post("/api/v1/auth/password", json=body, headers=first)

    assert change("wrong", "a brand new passphrase").status_code == 400
    assert change(PASSWORD, "short").status_code == 422
    assert change(PASSWORD, "a brand new passphrase").status_code == 204
    assert client.get("/api/v1/auth/me", headers=first).status_code == 200
    assert client.get("/api/v1/auth/me", headers=second).status_code == 401
    assert login(client, password="a brand new passphrase").status_code == 200


def test_audit_log_records_who_did_what(client, make_user):
    make_user("operator")
    events = client.get("/api/v1/audit", params={"action": "user."}, headers=ADMIN).json()
    assert events[0]["action"] == "user.created"
    assert events[0]["actor_email"] == ADMIN_EMAIL
    assert events[0]["target"] == "operator@test.example"
    assert events[0]["detail"] == {"role": "operator"}


# ---------- Command line ----------

def test_manage_creates_first_admin(tmp_path, monkeypatch, capsys):
    from atm_platform import manage

    monkeypatch.setenv("ATM_DATABASE_URL", f"sqlite:///{tmp_path / 'cli.db'}")
    monkeypatch.setattr("sys.stdin", io.StringIO("a long enough password\n"))
    args = ["create-user", "--email", "Boss@Bank.example", "--name", "Boss", "--role", "admin", "--password-stdin"]
    assert manage.main(args) == 0
    assert "Created admin boss@bank.example" in capsys.readouterr().out

    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit):
        manage.main(["reset-password", "--email", "boss@bank.example", "--password-stdin"])
