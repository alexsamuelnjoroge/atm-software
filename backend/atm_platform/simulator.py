"""Simulates a fleet of ATMs and streams their telemetry to the platform API.

Each simulated ATM has a site type with its own daily and weekly demand
pattern, month-end salary spikes, Kenyan public holidays, scheduled cash replenishment (sometimes underloaded,
like real cash-in-transit runs), random device faults and network outages.
During an outage it can't authorize withdrawals, and it queues replenishment
events and sends them when the link returns, the way a real ATM would.

Usage:
    python -m atm_platform.simulator --email you@example.com --backfill-days 28 --live

It signs in as an admin user (needed to register ATMs). The password is read
from ATM_SIM_PASSWORD or prompted for.
"""

from __future__ import annotations

import argparse
import getpass
import json
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .calendars import HOLIDAY, HOLIDAY_EVE, PAYDAY, DemandCalendar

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
    # Demand on a public holiday relative to the same weekday.
    holiday_factor: float


SITES = {
    "airport": SiteProfile(180, "airport", 1.15, 3, 1.25),
    "mall": SiteProfile(130, "daytime", 1.5, 4, 1.35),
    "transit": SiteProfile(120, "daytime", 0.7, 3, 0.8),
    "office": SiteProfile(100, "office", 0.25, 5, 0.2),
    "rural": SiteProfile(35, "daytime", 0.9, 7, 1.3),  # people travel home upcountry
}

# Simulated Kenyan sites: (name, site type, latitude, longitude). Locations are
# approximate and the ATMs are fictional; no real bank or operator is implied.
NAMED_SITES = [
    ("Nairobi CBD, Kenyatta Ave", "transit", -1.2864, 36.8172),
    ("JKIA Terminal 1A", "airport", -1.3192, 36.9278),
    ("Westlands Shopping Centre", "mall", -1.2648, 36.8040),
    ("Upper Hill Offices", "office", -1.2995, 36.8150),
    ("Kajiado Town", "rural", -1.8524, 36.7768),
    ("Mombasa, Moi Ave", "transit", -4.0620, 39.6720),
    ("Moi Intl Airport, Mombasa", "airport", -4.0348, 39.5942),
    ("Kisumu Town Centre", "transit", -0.1022, 34.7617),
    ("Nakuru Shopping Centre", "mall", -0.2833, 36.0667),
    ("Thika Road, Roysambu", "mall", -1.2190, 36.8880),
    ("Gigiri Office Park", "office", -1.2340, 36.8030),
    ("Naivasha Town", "rural", -0.7167, 36.4333),
]

# (amount in cents, relative frequency). KES 500 to KES 40,000.
WITHDRAWAL_AMOUNTS = [
    (50_000, 8), (100_000, 15), (200_000, 15), (300_000, 10),
    (500_000, 20), (1_000_000, 18), (2_000_000, 10), (4_000_000, 4),
]
# (position, denomination in cents, capacity in notes): KES 1,000 / 500 / 200
# notes, KES 3.8M total capacity.
CASSETTE_LAYOUT = [(1, 100_000, 2500), (2, 50_000, 2000), (3, 20_000, 1500)]
LOCAL_TZ = ZoneInfo("Africa/Nairobi")
DEVICES = ("dispenser", "card_reader", "pin_pad", "receipt_printer")

FAULT_PROBABILITY_PER_MINUTE = 0.004 / 60   # about one fault per ATM every 10 days
OUTAGE_PROBABILITY_PER_MINUTE = 0.0001      # about one network outage per ATM per week
PAYDAY_FACTOR = 1.4
HOLIDAY_EVE_FACTOR = 1.25  # people stock up on cash before a holiday
CALENDAR = DemandCalendar(country="KE")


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
            name, site_type, lat, lon = NAMED_SITES[index]
            spread = 0.005
        else:
            site_type = rng.choice(list(SITES))
            name = f"{site_type.title()} Site {index + 1}"
            lat, lon = center
            spread = 0.1
        cassettes = [
            {"position": p, "denomination_cents": d, "capacity": cap, "count": int(cap * rng.uniform(0.5, 1.0))}
            for p, d, cap in CASSETTE_LAYOUT
        ]
        every = SITES[site_type].replenish_every_days
        return cls(
            atm_id=f"ATM-{index + 1:04d}",
            name=name,
            site_type=site_type,
            latitude=round(lat + rng.uniform(-spread, spread), 6),
            longitude=round(lon + rng.uniform(-spread, spread), 6),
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
        local = t.astimezone(LOCAL_TZ)  # people withdraw on local time
        daily = p.daily_withdrawals
        if local.weekday() >= 5:
            daily *= p.weekend_factor
        kind = CALENDAR.day_kind(local.date())
        if kind == HOLIDAY:
            daily *= p.holiday_factor
        elif kind == HOLIDAY_EVE:
            daily *= HOLIDAY_EVE_FACTOR
        elif kind == PAYDAY:  # month-end salaries
            daily *= PAYDAY_FACTOR
        return daily * HOURLY_CURVES[p.curve][local.hour] / 24 / 60

    def _schedule_next_replenish(self, t: datetime) -> datetime:
        """Next cash-in-transit visit: 9:00-12:00 local time, N days from now."""
        local = (t + timedelta(days=self.profile.replenish_every_days)).astimezone(LOCAL_TZ)
        visit = local.replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(minutes=self.rng.randint(0, 180))
        return visit.astimezone(timezone.utc)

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
    """Signs in as an admin user (needed to register ATMs) and signs in again
    if the session expires during a long live run."""

    def __init__(self, base_url: str, email: str, password: str):
        self.http = httpx.Client(base_url=base_url, timeout=60)
        self._credentials = {"email": email, "password": password}
        self._token: str | None = None

    def _login(self) -> None:
        r = self.http.post("/api/v1/auth/login", json=self._credentials)
        if r.status_code == 401:
            raise SystemExit(f"Sign-in failed for {self._credentials['email']}: {r.json().get('detail')}")
        _raise_for_status(r)
        self._token = r.json()["token"]
        self.http.cookies.clear()  # use the bearer token only

    def _operator_request(self, method: str, path: str, **kwargs) -> httpx.Response:
        for attempt in range(2):
            if self._token is None:
                self._login()
            r = self.http.request(method, path, headers={"Authorization": f"Bearer {self._token}"}, **kwargs)
            if r.status_code != 401 or attempt:
                return r
            self._token = None
        return r

    def register(self, sim: SimAtm) -> str | None:
        """Returns the new API key, or None if the ATM already exists."""
        r = self._operator_request("POST", "/api/v1/atms", json=sim.registration())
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
        r = self._operator_request("POST", "/api/v1/alerts/evaluate")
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
    parser.add_argument("--email", default=os.environ.get("ATM_SIM_EMAIL"),
                        help="admin user to register ATMs as (or set ATM_SIM_EMAIL)")
    parser.add_argument("--atms", type=int, default=12, help="number of ATMs (default 12)")
    parser.add_argument("--backfill-days", type=int, default=28, help="days of history for new ATMs (default 28)")
    parser.add_argument("--live", action="store_true", help="keep streaming in real time after the backfill")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--center", type=_parse_center, default=(-1.2921, 36.8219),
                        help="center for ATMs beyond the 12 named sites, as LAT,LON (default Nairobi)")
    parser.add_argument("--keys-file", type=Path, default=Path(".simulator_keys.json"))
    args = parser.parse_args(argv)
    if not args.email:
        parser.error("--email is required (an admin user; create one with atm-manage create-user)")
    # The password comes from the environment or a prompt, never the command line.
    password = os.environ.get("ATM_SIM_PASSWORD") or getpass.getpass(f"Password for {args.email}: ")

    client = PlatformClient(args.base_url, args.email, password)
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
            print(f"{sim.atm_id} {sim.name:<26} backfilled {len(events):>6} events, "
                  f"dispensed KES {sim.dispensed_cents / 100:>12,.0f}, {sim.failed_withdrawals} failed withdrawals")
        else:
            print(f"{sim.atm_id} {sim.name:<26} {'registered' if is_new else 'reconnected'}")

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
