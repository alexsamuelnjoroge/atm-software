import pytest
from fastapi.testclient import TestClient

from atm_platform.config import Settings
from atm_platform.main import create_app

ADMIN = {"Authorization": "Bearer test-admin"}


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="sqlite://",
        admin_token="test-admin",
        alert_check_interval_seconds=0,
    )


@pytest.fixture
def client(settings: Settings):
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def register(client):
    def _register(atm_id: str = "ATM-1", **extra) -> str:
        body = {"id": atm_id, "name": f"Test {atm_id}", "site_type": "mall", **extra}
        r = client.post("/api/v1/atms", json=body, headers=ADMIN)
        assert r.status_code == 201, r.text
        return r.json()["api_key"]

    return _register
