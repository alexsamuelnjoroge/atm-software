# ATM Platform

Software that tackles four problems ATM operators face today:

1. **Fleet & Cash.** Predicts when each ATM will run out of cash and flags
   faulty or offline machines before customers notice. *(Phase 1: backend working)*
2. **Accessible terminal.** An ATM interface built for blind, elderly and
   low-literacy users. *(Phase 2)*
3. **Cardless withdrawal.** Withdraw with a phone and a one-time code, so
   there is no card to skim. *(Phase 3)*
4. **Offline resilience.** Keep serving customers safely when the link to the
   bank drops. *(Phase 4)*

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and
[docs/ROADMAP.md](docs/ROADMAP.md) for what's done and what's next.

## Repository layout

| Path | What it is |
|---|---|
| `backend/` | Platform API (Python, FastAPI): telemetry, forecasting, alerts, fleet simulator |
| `docs/` | Architecture and roadmap |
| `legacy/atm.c` | The original console ATM program in C, kept for reference |

## Quick start (backend)

Requires Python 3.11+.

```sh
cd backend
python -m venv .venv
.venv/Scripts/activate        # Windows; on macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

# Run the tests
pytest

# Start the API (docs at http://127.0.0.1:8000/docs)
uvicorn atm_platform.main:create_app --factory --reload
```

In a second terminal, simulate a network of 12 ATMs. This backfills 4 weeks
of history and then streams live telemetry:

```sh
cd backend
.venv/Scripts/activate
python -m atm_platform.simulator --atms 12 --backfill-days 28 --live
```

Then look at the fleet (the default dev admin token is `dev-admin-token`):

```sh
curl -H "Authorization: Bearer dev-admin-token" http://127.0.0.1:8000/api/v1/fleet/summary
curl -H "Authorization: Bearer dev-admin-token" http://127.0.0.1:8000/api/v1/alerts
curl -H "Authorization: Bearer dev-admin-token" http://127.0.0.1:8000/api/v1/atms/ATM-0002/forecast
```

To start over, stop the server and delete `backend/atm_platform.db` and
`backend/.simulator_keys.json`.

## Configuration

Settings are read from `ATM_*` environment variables or a `.env` file in
`backend/`. See [backend/atm_platform/config.py](backend/atm_platform/config.py).
The most important ones:

| Variable | Default | Notes |
|---|---|---|
| `ATM_ADMIN_TOKEN` | `dev-admin-token` | **Change this** anywhere other than your own machine |
| `ATM_DATABASE_URL` | `sqlite:///./atm_platform.db` | Use PostgreSQL in production |
| `ATM_OFFLINE_AFTER_SECONDS` | `300` | No contact for this long marks an ATM offline |
| `ATM_CASHOUT_WARNING_HOURS` | `24` | How early to warn about a predicted cash-out |
