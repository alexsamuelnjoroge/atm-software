from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from atm_platform import auth
from atm_platform.auth import create_user, hash_token
from atm_platform.config import Settings
from atm_platform.db import utcnow
from atm_platform.main import create_app
from atm_platform.models import UserSession

ADMIN_TOKEN = "ses_test-admin"
ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
ADMIN_EMAIL = "admin@test.example"
PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    # Production cost is deliberately slow; the stored hash records its own
    # parameters, so verification still exercises the real code path.
    monkeypatch.setattr(auth, "_SCRYPT_N", 2**10)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="sqlite://",
        alert_check_interval_seconds=0,
        cookie_secure=False,  # the test client talks plain HTTP
    )


@pytest.fixture
def client(settings: Settings):
    app = create_app(settings)
    with app.state.sessionmaker() as s:
        admin = create_user(s, email=ADMIN_EMAIL, name="Test Admin", role="admin", password=PASSWORD)
        s.add(UserSession(token_hash=hash_token(ADMIN_TOKEN), user_id=admin.id, expires_at=utcnow() + timedelta(hours=1)))
        s.commit()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def make_user(client):
    """Creates a user through the API and signs them in; returns their auth headers."""

    def _make(role: str, email: str | None = None, password: str = PASSWORD) -> dict[str, str]:
        email = email or f"{role}@test.example"
        r = client.post(
            "/api/v1/users", json={"email": email, "name": role.title(), "role": role, "password": password}, headers=ADMIN
        )
        assert r.status_code == 201, r.text
        r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        client.cookies.clear()  # tests choose bearer or cookie explicitly
        return {"Authorization": f"Bearer {r.json()['token']}"}

    return _make


@pytest.fixture
def register(client):
    def _register(atm_id: str = "ATM-1", **extra) -> str:
        body = {"id": atm_id, "name": f"Test {atm_id}", "site_type": "mall", **extra}
        r = client.post("/api/v1/atms", json=body, headers=ADMIN)
        assert r.status_code == 201, r.text
        return r.json()["api_key"]

    return _register
