import random
from datetime import datetime, timedelta, timezone

from atm_platform.schemas import EventBatch
from atm_platform.simulator import SimAtm, make_change


def cassettes(*specs):
    return [{"position": i + 1, "denomination_cents": d, "count": n, "capacity": 1000} for i, (d, n) in enumerate(specs)]


def test_make_change_backtracks():
    # $60 from 50s and 20s: greedy (one 50) fails, three 20s works.
    assert make_change(6000, cassettes((5000, 10), (2000, 10))) == {2: 3}


def test_make_change_respects_note_counts():
    assert make_change(10000, cassettes((5000, 1), (2000, 2))) is None
    assert make_change(9000, cassettes((5000, 1), (2000, 2))) == {1: 1, 2: 2}


def test_simulated_events_are_valid_and_cash_never_negative():
    start = datetime(2026, 11, 2, tzinfo=timezone.utc)
    sim = SimAtm.create(1, start, random.Random(7), center=(0.0, 0.0))

    events = []
    t = start
    for _ in range(3 * 24 * 60):  # three days
        events.extend(sim.step(t, heartbeat_every_minutes=15))
        assert all(c["count"] >= 0 for c in sim.cassettes)
        t += timedelta(minutes=1)

    kinds = {e["type"] for e in events}
    assert {"dispense", "heartbeat"} <= kinds
    for i in range(0, len(events), 5000):
        EventBatch.model_validate({"events": events[i : i + 5000]})
