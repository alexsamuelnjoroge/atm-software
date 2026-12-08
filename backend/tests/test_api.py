from datetime import datetime, timedelta, timezone

from conftest import ADMIN

CASSETTES = [
    {"position": 1, "denomination_cents": 2000, "count": 1000, "capacity": 2000},
    {"position": 2, "denomination_cents": 5000, "count": 200, "capacity": 1000},
]  # $30,000 of $90,000 capacity


def now() -> datetime:
    return datetime.now(timezone.utc)


def heartbeat(at: datetime, cassettes=CASSETTES, devices=None) -> dict:
    return {
        "type": "heartbeat",
        "occurred_at": at.isoformat(),
        "devices": devices or {"dispenser": "ok", "card_reader": "ok"},
        "cassettes": cassettes,
    }


def post_events(client, atm_id, key, events):
    return client.post(f"/api/v1/atms/{atm_id}/events", json={"events": events}, headers={"X-ATM-Key": key})


def open_alerts(client, atm_id):
    r = client.get("/api/v1/alerts", params={"atm_id": atm_id}, headers=ADMIN)
    assert r.status_code == 200
    return {a["kind"]: a for a in r.json()}


# ---------- Auth ----------

def test_operator_endpoints_require_admin_token(client):
    assert client.get("/api/v1/atms").status_code == 401
    assert client.get("/api/v1/atms", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/atms", headers=ADMIN).status_code == 200


def test_events_require_the_atms_own_key(client, register):
    key1 = register("ATM-1")
    register("ATM-2")
    event = [heartbeat(now())]

    assert post_events(client, "ATM-1", "wrong-key", event).status_code == 401
    assert post_events(client, "ATM-2", key1, event).status_code == 401      # another ATM's key
    assert post_events(client, "ATM-404", key1, event).status_code == 401    # unknown ATM: same answer
    assert post_events(client, "ATM-1", key1, event).status_code == 200


# ---------- Registry ----------

def test_register_returns_key_once_and_rejects_duplicates(client, register):
    register("ATM-1")
    r = client.post("/api/v1/atms", json={"id": "ATM-1", "name": "Dup"}, headers=ADMIN)
    assert r.status_code == 409

    listed = client.get("/api/v1/atms", headers=ADMIN).json()
    assert [a["id"] for a in listed] == ["ATM-1"]
    assert "api_key" not in listed[0]


def test_invalid_atm_id_rejected(client):
    r = client.post("/api/v1/atms", json={"id": "bad id!", "name": "x"}, headers=ADMIN)
    assert r.status_code == 422


# ---------- Telemetry ----------

def test_heartbeat_updates_state(client, register):
    key = register()
    assert post_events(client, "ATM-1", key, [heartbeat(now())]).json() == {"accepted": 1}

    atm = client.get("/api/v1/atms/ATM-1", headers=ADMIN).json()
    assert atm["online"] is True
    assert atm["cash_cents"] == 3_000_000
    assert atm["capacity_cents"] == 9_000_000
    assert atm["devices"] == {"dispenser": "ok", "card_reader": "ok"}


def test_late_heartbeat_does_not_overwrite_newer_state(client, register):
    key = register()
    t = now()
    newer = [{**CASSETTES[0], "count": 10}, CASSETTES[1]]
    post_events(client, "ATM-1", key, [heartbeat(t, cassettes=newer)])
    # An older heartbeat delivered late, e.g. after a network outage.
    post_events(client, "ATM-1", key, [heartbeat(t - timedelta(minutes=10))])

    atm = client.get("/api/v1/atms/ATM-1", headers=ADMIN).json()
    assert atm["cassettes"][0]["count"] == 10


def test_future_events_are_rejected(client, register):
    key = register()
    r = post_events(client, "ATM-1", key, [heartbeat(now() + timedelta(hours=1))])
    assert r.status_code == 422
    assert "future" in r.text


def test_invalid_events_are_rejected(client, register):
    key = register()
    bad_events = [
        {"type": "dispense", "occurred_at": now().isoformat(), "amount_cents": -100},
        {"type": "dispense", "occurred_at": "2026-01-01T00:00:00", "amount_cents": 100},  # no time zone
        heartbeat(now(), cassettes=[{**CASSETTES[0], "count": 5000}]),                  # count > capacity
        {"type": "teleport", "occurred_at": now().isoformat()},
    ]
    for event in bad_events:
        assert post_events(client, "ATM-1", key, [event]).status_code == 422, event


# ---------- Forecast and alerts ----------

def test_forecast_from_reported_withdrawals(client, register):
    key = register()
    t = now().replace(minute=0, second=0, microsecond=0)
    events = [
        {"type": "dispense", "occurred_at": (t - timedelta(hours=h) + timedelta(minutes=30)).isoformat(), "amount_cents": 100_000}
        for h in range(1, 7 * 24 + 1)
    ]  # $1,000 every hour for a week
    events.append(heartbeat(now()))  # $30,000 on hand
    assert post_events(client, "ATM-1", key, events).status_code == 200

    fc = client.get("/api/v1/atms/ATM-1/forecast", headers=ADMIN).json()
    assert 29 < fc["hours_until_cashout"] < 31
    assert fc["expected_demand_24h_cents"] == 2_400_000
    assert fc["recommended_load_cents"] == 9_000_000  # 7 days of demand exceeds capacity, so capped


def test_alerts_open_and_resolve(client, register):
    key = register("ATM-1")
    register("ATM-2")  # never reports in

    low_cash = [{**CASSETTES[0], "count": 100}, {**CASSETTES[1], "count": 0}]  # 2% of capacity
    post_events(client, "ATM-1", key, [heartbeat(now(), cassettes=low_cash, devices={"dispenser": "fault"})])

    result = client.post("/api/v1/alerts/evaluate", headers=ADMIN).json()
    assert result["opened"] == 3  # ATM-1: fault + low cash; ATM-2: offline

    alerts = open_alerts(client, "ATM-1")
    assert set(alerts) == {"device_fault", "low_cash"}
    assert alerts["device_fault"]["severity"] == "critical"
    assert set(open_alerts(client, "ATM-2")) == {"offline"}

    summary = client.get("/api/v1/fleet/summary", headers=ADMIN).json()
    assert summary["online"] == 1 and summary["offline"] == 1
    assert summary["with_device_faults"] == 1

    # Fault repaired and cash replenished: both alerts resolve.
    post_events(client, "ATM-1", key, [
        {"type": "replenish", "occurred_at": now().isoformat(), "cassettes": CASSETTES},
        heartbeat(now() + timedelta(seconds=1)),
    ])
    result = client.post("/api/v1/alerts/evaluate", headers=ADMIN).json()
    assert result["resolved"] == 2
    assert open_alerts(client, "ATM-1") == {}

    # Evaluating again changes nothing.
    assert client.post("/api/v1/alerts/evaluate", headers=ADMIN).json() == {"opened": 0, "updated": 0, "resolved": 0}


def test_empty_atm_raises_critical_cashout_alert(client, register):
    key = register()
    empty = [{**c, "count": 0} for c in CASSETTES]
    post_events(client, "ATM-1", key, [heartbeat(now(), cassettes=empty)])
    client.post("/api/v1/alerts/evaluate", headers=ADMIN)

    alert = open_alerts(client, "ATM-1")["cashout_risk"]
    assert alert["severity"] == "critical"
    assert alert["message"] == "ATM is out of cash."


def test_replenishment_plan_lists_urgent_atms_first(client, register):
    t = now().replace(minute=0, second=0, microsecond=0)
    demand = [
        {"type": "dispense", "occurred_at": (t - timedelta(hours=h) + timedelta(minutes=30)).isoformat(),
         "amount_cents": 100_000}
        for h in range(1, 7 * 24 + 1)
    ]  # 1,000.00 every hour for a week

    # ATM-1: 30,000.00 left, about 30 h. ATM-2: 10,000.00 left, about 10 h. ATM-3: no demand.
    for atm_id, cash_count in [("ATM-1", 1000), ("ATM-2", 0), ("ATM-3", 1000)]:
        key = register(atm_id)
        cassettes = [{**CASSETTES[0], "count": cash_count}, {**CASSETTES[1], "count": 200}]
        events = ([] if atm_id == "ATM-3" else demand) + [heartbeat(now(), cassettes=cassettes)]
        assert post_events(client, atm_id, key, events).status_code == 200

    plan = client.get("/api/v1/fleet/replenishment-plan", params={"within_hours": 48}, headers=ADMIN).json()
    assert plan["currency"] == "KES"
    assert [i["atm_id"] for i in plan["items"]] == ["ATM-2", "ATM-1"]
    first = plan["items"][0]
    assert first["reason"] == "cashout_risk"
    assert first["amount_to_add_cents"] == first["recommended_load_cents"] - first["cash_cents"]
    assert plan["total_to_add_cents"] == sum(i["amount_to_add_cents"] for i in plan["items"])

    narrow = client.get("/api/v1/fleet/replenishment-plan", params={"within_hours": 12}, headers=ADMIN).json()
    assert [i["atm_id"] for i in narrow["items"]] == ["ATM-2"]


def test_forecast_includes_projection(client, register):
    key = register()
    post_events(client, "ATM-1", key, [heartbeat(now())])
    fc = client.get("/api/v1/atms/ATM-1/forecast", headers=ADMIN).json()
    assert fc["projection"][0]["cash_cents"] == 3_000_000
    assert len(fc["projection"]) > 1


def test_backtest_endpoint(client, register):
    key = register()
    t = now().replace(minute=0, second=0, microsecond=0)
    events = [
        {"type": "dispense", "occurred_at": (t - timedelta(hours=h) + timedelta(minutes=30)).isoformat(), "amount_cents": 100_000}
        for h in range(1, 30 * 24 + 1)
    ]
    for i in range(0, len(events), 5000):
        assert post_events(client, "ATM-1", key, events[i : i + 5000]).status_code == 200

    r = client.get("/api/v1/atms/ATM-1/forecast/backtest", params={"days": 14}, headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert [h["horizon_hours"] for h in body["horizons"]] == [24, 168]
    day = body["horizons"][0]
    assert day["origins"] >= 13
    assert day["wape"] is not None and day["wape"] < 0.1
    assert client.get("/api/v1/atms/ATM-1/forecast/backtest", params={"days": 1}, headers=ADMIN).status_code == 422


def test_out_of_cash_periods_are_rebuilt_from_refills_and_withdrawals(client, register):
    from atm_platform.services import cash_history

    key = register()
    t0 = now().replace(minute=0, second=0, microsecond=0) - timedelta(days=2)
    small = [{"position": 1, "denomination_cents": 100_000, "count": 20, "capacity": 2000}]  # KES 20,000
    events = [
        {"type": "replenish", "occurred_at": t0.isoformat(), "cassettes": small},
        {"type": "dispense", "occurred_at": (t0 + timedelta(hours=1)).isoformat(), "amount_cents": 1_000_000},
        {"type": "dispense", "occurred_at": (t0 + timedelta(hours=2)).isoformat(), "amount_cents": 600_000},  # KES 4,000 left
        {"type": "replenish", "occurred_at": (t0 + timedelta(hours=10)).isoformat(), "cassettes": CASSETTES},
        {"type": "dispense", "occurred_at": (t0 + timedelta(hours=11)).isoformat(), "amount_cents": 100_000},
    ]
    assert post_events(client, "ATM-1", key, events).status_code == 200

    # The window starts after the first refill, so it is found by looking back.
    with client.app.state.sessionmaker() as session:
        withdrawals, empty = cash_history(session, "ATM-1", t0 + timedelta(minutes=30), now(), 500_000)
    assert len(withdrawals) == 3
    assert [(a - t0, b - t0) for a, b in empty] == [(timedelta(hours=2), timedelta(hours=10))]


def test_fitted_model_is_reused_until_refit_interval(client, register):
    key = register()
    t = now().replace(minute=0, second=0, microsecond=0)
    events = [
        {"type": "dispense", "occurred_at": (t - timedelta(hours=h) + timedelta(minutes=30)).isoformat(), "amount_cents": 100_000}
        for h in range(2, 7 * 24 + 1)
    ]
    events.append(heartbeat(now()))
    post_events(client, "ATM-1", key, events)
    first = client.get("/api/v1/atms/ATM-1/forecast", headers=ADMIN).json()

    # A burst of withdrawals changes the demand pattern...
    burst = [{"type": "dispense", "occurred_at": (t - timedelta(minutes=30)).isoformat(), "amount_cents": 5_000_000}]
    post_events(client, "ATM-1", key, burst + [heartbeat(now())])
    cached = client.get("/api/v1/atms/ATM-1/forecast", headers=ADMIN).json()
    assert cached["expected_demand_cycle_cents"] == first["expected_demand_cycle_cents"]

    # ...which shows up once the model is refitted.
    client.app.state.settings.forecast_refit_minutes = 0
    refitted = client.get("/api/v1/atms/ATM-1/forecast", headers=ADMIN).json()
    assert refitted["expected_demand_cycle_cents"] > first["expected_demand_cycle_cents"]
