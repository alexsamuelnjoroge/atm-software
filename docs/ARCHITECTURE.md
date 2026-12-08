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
- **Forecasting.** Builds an hour-of-week demand profile from up to 8 weeks of
  history. Hours with few samples are blended towards the average for that
  hour of the day. It projects the hour each ATM will run out of cash and
  recommends how much to load for the next replenishment cycle.
- **Alert engine.** Runs on a timer and raises or resolves four kinds of
  alert: `offline`, `device_fault`, `low_cash` and `cashout_risk`.
- **Storage.** SQLite in development; PostgreSQL in production (same code,
  set through `ATM_DATABASE_URL`).

### Simulator (`backend/atm_platform/simulator.py`) — *built in phase 1*
Simulates a network of ATMs at different kinds of site (airport, mall,
transit, office, rural). Each has realistic daily and weekly demand, payday
spikes, scheduled cash replenishment, device faults and network outages. It
can backfill weeks of history and then stream live. This lets us demo and test
without bank data, and later replay real customer data through the same API.

### Ops dashboard (`dashboard/`, React + TypeScript) — *phase 1b*
A map and list of the fleet, cash levels and predicted cash-out times,
open alerts, and replenishment planning.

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
- Operators authenticate with a bearer token. This will be replaced with
  OIDC/SSO and role-based access before any pilot.
- Event timestamps are validated, and events from the future are rejected.
- No card data or PINs are stored in the fleet platform.

## Known simplifications (phase 1)
- Demand is modelled in UTC hours; per-site time zones and holiday calendars
  are on the roadmap.
- Cash on hand comes from the latest heartbeat, so it can lag by one
  heartbeat interval.
- Withdrawals that fail because the ATM is out of cash or broken are not yet
  reported. That unmet demand would make forecasts more accurate.
