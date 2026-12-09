# Architecture

## What we are building

One platform that addresses four problems ATM operators face today:

| Module | Problem | Who pays |
|---|---|---|
| **Fleet & Cash** | ATMs run out of cash; faults are found late, from customer complaints | Banks, independent ATM deployers, cash-in-transit (CIT) companies |
| **Cardless** | Card skimming and card-trapping fraud | Banks (fraud losses), customers (convenience) |
| **Offline Resilience** | ATMs stop working completely when the link to the bank drops | Banks and deployers in areas with unreliable connectivity |
| **Accessible Terminal** | Blind, elderly and low-literacy users are poorly served | Banks (regulatory accessibility requirements) |

Fleet & Cash is software-only: it works with an operator's existing ATMs and
needs no certification of the code that dispenses cash. That makes it the
wedge into customers. The other modules run on the ATM itself or in the
transaction path, and need vendor and acquirer certification before going live.

## System overview

```
                 ┌────────────────────────────── Platform (cloud / bank DC) ──────────────────────────────┐
                 │                                                                                         │
 ┌──────────┐    │  ┌────────────────┐   ┌──────────────────┐   ┌──────────────────┐   ┌───────────────┐   │
 │ ATM      │────┼─▶│ Telemetry API  │──▶│ Fleet state +    │──▶│ Forecasting &    │──▶│ Ops dashboard │   │
 │ terminal │    │  │ (events)       │   │ cash history     │   │ alert engine     │   │ (web)         │   │
 │ app      │    │  └────────────────┘   └──────────────────┘   └──────────────────┘   └───────────────┘   │
 │          │    │  ┌────────────────┐   ┌──────────────────┐                                              │
 │          │────┼─▶│ Transaction    │──▶│ Cardless token   │◀──── Customer mobile app (QR / one-time code)│
 └──────────┘    │  │ host / switch  │   │ service          │                                              │
                 │  └───────┬────────┘   └──────────────────┘                                              │
                 └──────────┼──────────────────────────────────────────────────────────────────────────────┘
                            ▼
                 Bank core / card network (ISO 8583) — via adapter, not built by us
```

## Components

### Backend (`backend/`, Python + FastAPI) — *built in phase 1*
- **Telemetry API.** ATMs send batches of events: `heartbeat` (device status
  and cassette counts), `dispense`, and `replenish`. Each ATM has its own API
  key, and only a hash of the key is stored.
- **Fleet state.** Holds the latest device and cassette state for each ATM,
  and the full history of cash movements.
- **Forecasting.** Builds an hour-of-week demand profile in local time from
  up to 8 weeks of history on normal days. Hours with few samples are blended
  towards the average for that hour of the day. On top of that it learns a
  demand multiplier for salary days, public holidays and the day before a
  holiday, from each ATM's own history (shrunk towards 1.0 until several such
  days have been seen). Periods when the ATM was out of cash are rebuilt from
  refills and withdrawals and left out, so an empty ATM isn't mistaken for
  low demand. It projects the hour each ATM will run out of cash and
  recommends how much to load for the next replenishment cycle. Fitted models
  are cached for 15 minutes; projections always use the latest cash on hand.
- **Backtesting.** `GET /atms/{id}/forecast/backtest` replays a forecast at
  each past local midnight and reports the error over 24 hours and 7 days,
  next to the same model without calendar effects.
- **Alert engine.** Runs on a timer and raises or resolves four kinds of
  alert: `offline`, `device_fault`, `low_cash` and `cashout_risk`.
- **Storage.** SQLite in development; PostgreSQL in production (same code,
  set through `ATM_DATABASE_URL`).

### Simulator (`backend/atm_platform/simulator.py`) — *built in phase 1*
Simulates a network of ATMs at different kinds of site (airport, mall,
transit, office, rural). Each has realistic daily and weekly demand, payday
spikes, Kenyan public holidays (quieter offices, busier malls and towns), scheduled cash replenishment, device faults and network outages. It
can backfill weeks of history and then stream live. This lets us demo and test
without bank data, and later replay real customer data through the same API.

### Ops dashboard (`dashboard/`, React + TypeScript) — *phase 1b*
- **Overview:** headline numbers, a map with every ATM colored by status,
  open alerts, and every ATM sorted by urgency.
- **ATM detail:** a projected-cash chart showing when the ATM runs out,
  plus cassettes, devices and alert history.
- **Cash plan:** which ATMs to refill within a chosen window and how much to
  load in each, with CSV export for the cash-in-transit company.

It refreshes every 30 seconds. In development, Vite forwards `/api` to the
backend, so the browser sees one origin. Map tiles come from OpenStreetMap.
That suits a pilot; a commercial deployment should use a paid tile provider
or host its own tiles.

### Terminal app (`terminal/`, TypeScript kiosk UI) — *phase 2*
Modern ATMs run an HTML-based kiosk UI on top of a hardware layer. We will
build against **XFS4IoT**, the current CEN standard for ATM devices, through a
hardware abstraction layer. The layer has a simulated implementation for
development and real drivers for certified deployments. Accessibility is part
of the design from the start: audio guidance through the headphone jack,
high contrast, large text, local languages and simplified flows.

### Cardless service — *phase 3*
The customer stages a withdrawal in the mobile app. The ATM shows a QR code
(or the customer types a one-time code). The app scans it and confirms with
biometrics, and the host authorizes the withdrawal. Codes are single-use,
expire after a short time and are bound to one ATM.

### Offline resilience — *phase 4*
When the host can't be reached, the terminal can authorize a limited set of
low-risk transactions against signed, cached risk limits. Examples are a
per-card offline limit and EMV offline data authentication. It queues the
transactions in a tamper-evident store and forwards them when the link
returns. The telemetry pipeline already accepts late, out-of-order events,
so this works with phase 1 unchanged.

## Launch market: Kenya

The platform defaults to Kenyan settings: amounts in KES (stored in cents),
times in `Africa/Nairobi` (EAT, UTC+3, no daylight saving), and a simulator
using KES 1,000 / 500 / 200 notes at sites across Nairobi, Mombasa, Kisumu,
Nakuru and smaller towns. Other markets only need different settings.

Things the Kenyan context changes. **Verify these with local legal and
industry advisers before relying on them:**
- **Regulator.** The Central Bank of Kenya (CBK) oversees banks and payment
  systems, including under the National Payment System Act. Software in the
  transaction path (phases 2–4) will be reviewed through the partner bank.
- **Data protection.** The Data Protection Act, 2019 applies to any personal
  data we handle. We would likely need to register with the Office of the Data
  Protection Commissioner (ODPC), and banks may require data to stay in Kenya.
  Fleet & Cash holds no customer data, which keeps phase 1 simple.
- **Mobile money is the norm.** M-Pesa and bank apps already let customers
  withdraw cash at some ATMs without a card. Phase 3 should therefore *plug
  into* mobile money and bank apps (for example through Safaricom's Daraja API
  and bank APIs) rather than ask customers to install a new app.
- **Shared ATM networks.** Many Kenyan banks connect ATMs through shared
  switches. Fleet & Cash is sold per operator, and a shared network is a
  natural route to many operators at once.
- **Connectivity and power** are uneven outside the main cities, which makes
  offline resilience (phase 4) more valuable here than in many markets.
- **Demand patterns.** Month-end salary days and public holidays drive large
  changes in demand. The forecaster knows the statutory holidays (Public
  Holidays Act, with Sunday substitutes) and the salary window (25th to 2nd by
  default). Idd-ul-Fitr and one-off holidays are gazetted shortly beforehand,
  so they are added through `ATM_EXTRA_HOLIDAYS`. Check the list against the
  Kenya Gazette each year.

## Standards we will align with
- **ISO 8583** — transaction messages between the ATM host and banks/networks.
- **CEN XFS / XFS4IoT** — the device interface on the ATM.
- **EMV** — chip card and contactless processing.
- **PCI DSS, PCI PIN, PCI PTS** — security requirements for card data and PINs.
  PINs must only ever be handled by certified encrypting PIN pads and HSMs.
  Our software never sees a clear-text PIN in production.

## Security principles
- Every ATM authenticates with its own credential. Today that is an API key;
  in production it will be mutual TLS with device certificates.
- Operators sign in with their own account and one of three roles (viewer,
  operator, admin). Passwords are hashed with scrypt; accounts lock after
  repeated failures. Sessions are server-side, so signing out, disabling a
  user or resetting a password takes effect at once. The dashboard keeps the
  session in an HttpOnly, SameSite=Strict cookie, and cookie-authenticated
  writes must carry an `X-Requested-With` header (CSRF protection). API
  clients use the same session as a bearer token.
- Sign-ins (including failures), user changes and ATM registrations are
  recorded in an append-only audit log that admins can read.
- Single sign-on (OIDC) with the bank's identity provider, and two-factor
  sign-in for admins, are next. Most banks will require one of them.
- Event timestamps are validated, and events from the future are rejected.
- No card data or PINs are stored in the fleet platform.

## Known simplifications (phase 1)
- Sign-in throttling is per account: anyone who knows an operator's email
  can lock that account for 15 minutes. Per-IP rate limiting at the reverse
  proxy should be added in front of `/api/v1/auth/login`.
- Behind a reverse proxy, run uvicorn with `--proxy-headers` (and trusted
  `--forwarded-allow-ips`) so the audit log records real client addresses.
- Demand is modelled in the platform's time zone (`ATM_TIMEZONE`), not per
  site. Fine for one country; a multi-country fleet needs per-site zones and
  calendars.
- Holiday effects are learned from the same 8 weeks of history, so most
  holidays start at "no history yet" (factor 1.0). A longer daily history
  would fix this.
- Backtest accuracy on simulated data flatters the model: the simulator uses
  the same kind of calendar effects the model looks for. Real bank data is
  the real test.
- The recommended load assumes the refill happens now, not at the next
  scheduled visit.
- Cash on hand comes from the latest heartbeat, so it can lag by one
  heartbeat interval.
- Withdrawals that fail because the ATM is out of cash are handled by leaving
  those periods out. Periods when it was offline or the dispenser was broken
  are not yet left out, because device-state history isn't stored.
