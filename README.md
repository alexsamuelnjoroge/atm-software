# ATM Platform

Software that tackles four problems ATM operators face today:

1. **Fleet & Cash.** Predicts when each ATM will run out of cash, plans
   refills, and flags faulty or offline machines before customers notice.
   *(Phase 1: backend and dashboard working)*
2. **Accessible terminal.** An ATM interface built for blind, elderly and
   low-literacy users. *(Phase 2)*
3. **Cardless withdrawal.** Withdraw with a phone and a one-time code, so
   there is no card to skim. *(Phase 3)*
4. **Offline resilience.** Keep serving customers safely when the link to the
   bank drops. *(Phase 4)*

Launch market: **Kenya** (KES, East Africa Time). See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and
[docs/ROADMAP.md](docs/ROADMAP.md) for what's done and what's next.

## Repository layout

| Path | What it is |
|---|---|
| `backend/` | Platform API (Python, FastAPI): telemetry, forecasting, alerts, fleet simulator |
| `dashboard/` | Operations dashboard (React, TypeScript, Vite) |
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

# Create the first admin (prompts for a password of 12+ characters)
atm-manage create-user --email you@example.com --name "Your Name" --role admin

# Start the API (docs at http://127.0.0.1:8000/docs)
uvicorn atm_platform.main:create_app --factory --reload
```

In a second terminal, simulate a network of 12 ATMs. This backfills 4 weeks
of history and then streams live telemetry. It signs in as your admin user,
because registering ATMs needs the admin role; it prompts for the password,
or reads it from `ATM_SIM_PASSWORD`:

```sh
cd backend
.venv/Scripts/activate
python -m atm_platform.simulator --email you@example.com --backfill-days 28 --live
```

## Quick start (dashboard)

Requires Node.js 18+. With the backend running:

```sh
cd dashboard
npm install
npm run dev
```

Open http://localhost:5173 and sign in with your email and password. Admins
can add other users under **Users**. If the backend isn't on port 8000, set
`API_TARGET`, e.g. `API_TARGET=http://127.0.0.1:8765 npm run dev`.

The session is kept in an HttpOnly cookie, so in production the dashboard and
the API must be served from the same site (for example, a reverse proxy that
sends `/api` to the backend and everything else to the built `dashboard/dist`).

## Using the API directly

Sign in to get a session token, then send it as a bearer token. Sessions end
after 60 minutes idle or 12 hours.

```sh
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login   -H "Content-Type: application/json"   -d '{"email": "you@example.com", "password": "your password"}'
# {"token": "ses_...", ...}
TOKEN=ses_...   # paste the token from the response

curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/fleet/summary
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/alerts
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/atms/ATM-0002/forecast
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/api/v1/fleet/replenishment-plan?within_hours=48"
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/api/v1/atms/ATM-0002/forecast/backtest?days=28"
```

### Roles

| Role | Can |
|---|---|
| Viewer | See the fleet, forecasts, alerts and the cash plan |
| Operator | Everything a viewer can, plus run alert checks |
| Admin | Everything, plus register ATMs, manage users and read the audit log |

`atm-manage` also has `reset-password` (which also unlocks and re-enables the
account, for an admin who is locked out) and `list-users`.

The backtest needs history from before the window it scores, so for
meaningful numbers backfill more than the default 28 days, e.g.
`--backfill-days 84`.

To start over, stop the server and delete `backend/atm_platform.db` and
`backend/.simulator_keys.json`.

## Configuration

Settings are read from `ATM_*` environment variables or a `.env` file in
`backend/`. See [backend/atm_platform/config.py](backend/atm_platform/config.py).
The most important ones:

| Variable | Default | Notes |
|---|---|---|
| `ATM_CURRENCY` | `KES` | Currency of all amounts |
| `ATM_TIMEZONE` | `Africa/Nairobi` | Used for display and alert messages |
| `ATM_DATABASE_URL` | `sqlite:///./atm_platform.db` | Use PostgreSQL in production |
| `ATM_OFFLINE_AFTER_SECONDS` | `300` | No contact for this long marks an ATM offline |
| `ATM_CASHOUT_WARNING_HOURS` | `24` | How early to warn about a predicted cash-out |
| `ATM_SESSION_IDLE_MINUTES` / `ATM_SESSION_MAX_HOURS` | `60` / `12` | When operator sessions end |
| `ATM_COOKIE_SECURE` | `true` | Send the session cookie over HTTPS only (`localhost` counts as secure) |
| `ATM_LOGIN_MAX_FAILURES` / `ATM_LOGIN_LOCKOUT_MINUTES` | `5` / `15` | Lock an account after repeated failed sign-ins |
| `ATM_HOLIDAY_COUNTRY` | `KE` | Statutory holiday rules for forecasting; empty for none |
| `ATM_EXTRA_HOLIDAYS` | `[]` | Gazetted extra holidays, e.g. `'["2026-03-20"]'` for Idd-ul-Fitr |
| `ATM_PAYDAY_START_DAY` / `ATM_PAYDAY_END_DAY` | `25` / `2` | Month-end salary window, wrapping into the next month |
| `ATM_OUT_OF_CASH_BELOW_CENTS` | `500000` | Below KES 5,000 an ATM counts as out of cash for forecasting |
