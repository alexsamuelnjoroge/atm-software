"""Simulates a fleet of ATMs and streams their telemetry to the platform API.

Each simulated ATM has a site type with its own daily and weekly demand
pattern, payday spikes, scheduled cash replenishment (sometimes underloaded,
like real cash-in-transit runs), random device faults and network outages.
During an outage it can't authorize withdrawals, and it queues replenishment
events and sends them when the link returns, the way a real ATM would.

Usage:
    python -m atm_platform.simulator --atms 12 --backfill-days 28 --live
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

ONE_MINUTE = timedelta(minutes=1)


def _normalize(weights: list[float]) -> list[float]:
    """Scales 24 hourly weights so they average 1.0."""
    total = sum(weights)
    return [w * 24 / total for w in weights]


# Relative withdrawal volume for each hour of the day.
HOURLY_CURVES = {
    "daytime": _normalize([1, .5, .3, .3, .4, .8, 2, 3.5, 4.5, 5, 5.5, 6.5, 7.5, 7, 6, 6, 6.5, 7.5, 7, 6, 5, 4, 3, 2]),
    "office": _normalize([.3, .2, .1, .1, .2, .5, 2, 6, 8, 6, 5, 7, 10, 9, 5, 4, 5, 8, 6, 3, 1.5, 1, .6, .4]),
    "airport": _normalize([2, 1.5, 1.2, 1.5, 3, 5, 7, 7.5, 7, 6.5, 6, 6, 6, 6, 6, 6.5, 7, 7, 6.5, 6, 5, 4, 3, 2.5]),
}


@dataclass(frozen=True)
class SiteProfile:
    daily_withdrawals: float
    curve: str
    weekend_factor: float
    replenish_every_days: int


SITES = {
    "airport": SiteProfile(240, "airport", 1.15, 3),
    "mall": SiteProfile(170, "daytime", 1.5, 4),
    "transit": SiteProfile(190, "daytime", 0.7, 4),
    "office": SiteProfile(130, "office", 0.25, 5),
    "rural": SiteProfile(40, "daytime", 0.9, 7),
}

NAMED_SITES = [
    ("Central Station", "transit"),
    ("Airport Terminal 1", "airport"),
    ("Riverside Mall", "mall"),
    ("Harbour Office Park", "office"),
    ("Hillview Village", "rural"),
    ("Airport Terminal 2", "airport"),
    ("Market Square Mall", "mall"),
    ("North Bus Terminal", "transit"),
    ("Tech Park Tower", "office"),
    ("Lakeside Village", "rural"),
    ("Westgate Mall", "mall"),
    ("University Campus", "transit"),
]

# (amount in cents, relative frequency)
WITHDRAWAL_AMOUNTS = [(2000, 12), (4000, 15), (6000, 13), (10000, 25), (20000, 20), (30000, 8), (50000, 7)]
# (position, denomination in cents, capacity in notes) -> $150,000 total capacity
CASSETTE_LAYOUT = [(1, 2000, 2500), (2, 5000, 1000), (3, 10000, 500)]
DEVICES = ("dispenser", "card_reader", "pin_pad", "receipt_printer")

FAULT_PROBABILITY_PER_MINUTE = 0.004 / 60   # about one fault per ATM every 10 days
OUTAGE_PROBABILITY_PER_MINUTE = 0.0001      # about one network outage per ATM per week
PAYDAY_FACTOR = 1.4


def _iso(t: datetime) -> str:
    return t.isoformat()


def _floor_minute(t: datetime) -> datetime:
    return t.replace(second=0, microsecond=0)


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth's algorithm; fine for the small rates used here."""
    if lam <= 0:
        return 0
    limit = math.exp(-lam)
    k, p = 0, rng.random()
    while p > limit:
        k += 1
        p *= rng.random()
    return k


def make_change(amount_cents: int, cassettes: list[dict]) -> dict[int, int] | None:
    """Finds notes to dispense: {cassette position: note count}, or None if the
    amount can't be made from what is loaded. Tries larger notes first, but
    backtracks (e.g. $60 from 50s and 20s needs 3 x 20, not 1 x 50)."""
    usable = sorted((c for c in cassettes if c["count"] > 0), key=lambda c: -c["denomination_cents"])

    def solve(i: int, remaining: int) -> dict[int, int] | None:
        if remaining == 0:
            return {}
        if i == len(usable):
            return None
        c = usable[i]
        denomination = c["denomination_cents"]
        for n in range(min(remaining // denomination, c["count"]), -1, -1):
            rest = solve(i + 1, remaining - n * denomination)
            if rest is not None:
                if n:
                    rest[c["position"]] = n
                return rest
        return None

    return solve(0, amount_cents)


@dataclass
class SimAtm:
    atm_id: str
    name: str
    site_type: str
    latitude: float
    longitude: float
    rng: random.Random
    cassettes: list[dict]
    next_replenish: datetime
    devices: dict[str, str] = field(default_factory=lambda: {d: "ok" for d in DEVICES})
    fault_until: dict[str, datetime] = field(default_factory=dict)
    outage_until: datetime | None = None
    outbox: list[dict] = field(default_factory=list)
    dispensed_cents: int = 0
    failed_withdrawals: int = 0

    @classmethod
    def create(cls, index: int, start: datetime, rng: random.Random, center: tuple[float, float]) -> SimAtm:
        if index < len(NAMED_SITES):
            name, site_type = NAMED_SITES[index]
        else:
            site_type = rng.choice(list(SITES))
            name = f"{site_type.title()} Site {index + 1}"
        cassettes = [
            {"position": p, "denomination_cents": d, "capacity": cap, "count": int(cap * rng.uniform(0.5, 1.0))}
            for p, d, cap in CASSETTE_LAYOUT
        ]
        every = SITES[site_type].replenish_every_days
        return cls(
            atm_id=f"ATM-{index + 1:04d}",
            name=name,
            site_type=site_type,
            latitude=round(center[0] + rng.uniform(-0.15, 0.15), 6),
            longitude=round(center[1] + rng.uniform(-0.15, 0.15), 6),
            rng=rng,
            cassettes=cassettes,
            next_replenish=start + timedelta(hours=rng.uniform(0, every * 24)),
        )

    @property
    def profile(self) -> SiteProfile:
        return SITES[self.site_type]

    @property
    def cash_cents(self) -> int:
        return sum(c["denomination_cents"] * c["count"] for c in self.cassettes)

    def registration(self) -> dict:
        return {
            "id": self.atm_id,
            "name": self.name,
            "site_type": self.site_type,
            "address": f"{self.name} (simulated)",
            "latitude": self.latitude,
            "longitude": self.longitude,
        }

    def _cassette_state(self) -> list[dict]:
        return [dict(c) for c in self.cassettes]

    def _withdrawals_per_minute(self, t: datetime) -> float:
        p = self.profile
        daily = p.daily_withdrawals
        if t.weekday() >= 5:
            daily *= p.weekend_factor
        if t.day >= 25 or t.day <= 2:
            daily *= PAYDAY_FACTOR
        return daily * HOURLY_CURVES[p.curve][t.hour] / 24 / 60

    def _schedule_next_replenish(self, t: datetime) -> datetime:
        day = (t + timedelta(days=self.profile.replenish_every_days)).replace(hour=9, minute=0, second=0, microsecond=0)
        return day + timedelta(minutes=self.rng.randint(0, 180))

    def _dispense(self, amount: int) -> bool:
        plan = make_change(amount, self.cassettes)
        if plan is None:
            return False
        for c in self.cassettes:
            c["count"] -= plan.get(c["position"], 0)
        self.dispensed_cents += amount
        return True

    def step(self, t: datetime, heartbeat_every_minutes: int) -> list[dict]:
        """Simulates the minute starting at t; returns the events to send."""
        events: list[dict] = []

        # Device faults start and clear.
        for device, until in list(self.fault_until.items()):
            if t >= until:
                self.devices[device] = "ok"
                del self.fault_until[device]
        if self.rng.random() < FAULT_PROBABILITY_PER_MINUTE:
            device = self.rng.choice(DEVICES)
            self.devices[device] = "fault"
            self.fault_until[device] = t + timedelta(minutes=self.rng.randint(60, 480))

        # Network outages start and end. Queued events go out on reconnect.
        if self.outage_until is not None and t >= self.outage_until:
            self.outage_until = None
            events.extend(self.outbox)
            self.outbox.clear()
        if self.outage_until is None and self.rng.random() < OUTAGE_PROBABILITY_PER_MINUTE:
            self.outage_until = t + timedelta(minutes=self.rng.randint(10, 90))
        offline = self.outage_until is not None

        # Scheduled cash replenishment; the crew doesn't always fill to capacity.
        if t >= self.next_replenish:
            for c in self.cassettes:
                c["count"] = int(c["capacity"] * self.rng.uniform(0.6, 1.0))
            self.next_replenish = self._schedule_next_replenish(t)
            event = {"type": "replenish", "occurred_at": _iso(t), "cassettes": self._cassette_state()}
            (self.outbox if offline else events).append(event)

        # Customer withdrawals. Without the host link or a working dispenser
        # and card reader, demand is lost (the problems phases 3-4 address).
        can_dispense = not offline and self.devices["dispenser"] == "ok" and self.devices["card_reader"] == "ok"
        withdrawals = []
        for _ in range(_poisson(self.rng, self._withdrawals_per_minute(t))):
            amount = self.rng.choices(
                [a for a, _ in WITHDRAWAL_AMOUNTS], weights=[w for _, w in WITHDRAWAL_AMOUNTS]
            )[0]
            if can_dispense and self._dispense(amount):
                withdrawals.append((t + timedelta(seconds=self.rng.uniform(0, 58)), amount))
            else:
                self.failed_withdrawals += 1
        for ts, amount in sorted(withdrawals):
            events.append({"type": "dispense", "occurred_at": _iso(ts), "amount_cents": amount})

        # Heartbeat at the end of the minute, carrying post-dispense counts.
        minute_index = int(t.timestamp() // 60)
        if not offline and minute_index % heartbeat_every_minutes == 0:
            events.append(self.heartbeat(t + timedelta(seconds=59)))
        return events

    def heartbeat(self, t: datetime) -> dict:
        return {
            "type": "heartbeat",
            "occurred_at": _iso(t),
            "devices": dict(self.devices),
            "cassettes": self._cassette_state(),
        }


# ---------- Talking to the platform ----------

class PlatformClient:
    def __init__(self, base_url: str, admin_token: str):
        self.http = httpx.Client(base_url=base_url, timeout=60)
        self.admin_headers = {"Authorization": f"Bearer {admin_token}"}

    def register(self, sim: SimAtm) -> str | None:
        """Returns the new API key, or None if the ATM already exists."""
        r = self.http.post("/api/v1/atms", json=sim.registration(), headers=self.admin_headers)
        if r.status_code == 409:
            return None
        _raise_for_status(r)
        return r.json()["api_key"]

    def send(self, atm_id: str, api_key: str, events: list[dict]) -> None:
        for i in range(0, len(events), 2000):
            r = self.http.post(
                f"/api/v1/atms/{atm_id}/events",
                json={"events": events[i : i + 2000]},
                headers={"X-ATM-Key": api_key},
            )
            _raise_for_status(r)

    def evaluate_alerts(self) -> dict:
        r = self.http.post("/api/v1/alerts/evaluate", headers=self.admin_headers)
        _raise_for_status(r)
        return r.json()


def _raise_for_status(r: httpx.Response) -> None:
    if r.is_error:
        raise SystemExit(f"Platform returned {r.status_code} for {r.request.method} {r.request.url}: {r.text}")


def _load_keys(path: Path) -> dict[str, str]:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def _save_keys(path: Path, keys: dict[str, str]) -> None:
    path.write_text(json.dumps(keys, indent=2))


def _parse_center(value: str) -> tuple[float, float]:
    try:
        lat, lon = (float(x) for x in value.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("expected LAT,LON, e.g. 40.71,-74.00") from None
    return lat, lon


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulate a fleet of ATMs against the platform API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--admin-token", default=os.environ.get("ATM_ADMIN_TOKEN", "dev-admin-token"))
    parser.add_argument("--atms", type=int, default=12, help="number of ATMs (default 12)")
    parser.add_argument("--backfill-days", type=int, default=28, help="days of history for new ATMs (default 28)")
    parser.add_argument("--live", action="store_true", help="keep streaming in real time after the backfill")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--center", type=_parse_center, default=(40.7128, -74.0060), help="map center as LAT,LON")
    parser.add_argument("--keys-file", type=Path, default=Path(".simulator_keys.json"))
    args = parser.parse_args(argv)

    client = PlatformClient(args.base_url, args.admin_token)
    keys = _load_keys(args.keys_file)
    now = _floor_minute(datetime.now(timezone.utc))
    start = now - timedelta(days=args.backfill_days)

    fleet: list[SimAtm] = []
    for i in range(args.atms):
        sim = SimAtm.create(i, start, random.Random(args.seed * 1000 + i), args.center)
        api_key = client.register(sim)
        is_new = api_key is not None
        if is_new:
            keys[sim.atm_id] = api_key
            _save_keys(args.keys_file, keys)
        elif sim.atm_id not in keys:
            print(f"{sim.atm_id} already exists but its key is not in {args.keys_file}. "
                  "Delete the database to start over.", file=sys.stderr)
            return 1
        fleet.append(sim)

        if is_new and args.backfill_days > 0:
            events: list[dict] = []
            t = start
            while t < now:
                events.extend(sim.step(t, heartbeat_every_minutes=15))
                t += ONE_MINUTE
            if sim.outage_until is None:  # report in now, unless mid-outage
                events.append(sim.heartbeat(datetime.now(timezone.utc)))
            client.send(sim.atm_id, keys[sim.atm_id], events)
            print(f"{sim.atm_id} {sim.name:<22} backfilled {len(events):>6} events, "
                  f"dispensed ${sim.dispensed_cents / 100:>10,.0f}, {sim.failed_withdrawals} failed withdrawals")
        else:
            print(f"{sim.atm_id} {sim.name:<22} {'registered' if is_new else 'reconnected'}")

    print("Alert evaluation:", client.evaluate_alerts())

    if not args.live:
        return 0

    print("Streaming live telemetry. Press Ctrl+C to stop.")
    t = now
    try:
        while True:
            current = _floor_minute(datetime.now(timezone.utc))
            while t < current:  # only simulate minutes that have fully passed
                for sim in fleet:
                    events = sim.step(t, heartbeat_every_minutes=1)
                    if events:
                        client.send(sim.atm_id, keys[sim.atm_id], events)
                t += ONE_MINUTE
            time.sleep(5)
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
