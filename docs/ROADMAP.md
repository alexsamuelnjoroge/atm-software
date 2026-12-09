# Roadmap

Each phase ends with something we can demo to a prospective customer.

## Phase 1 — Fleet & Cash backend *(in progress)*
- [x] Platform API: ATM registry, device API keys, event ingestion
- [x] Cash demand forecasting and cash-out prediction
- [x] Alert engine: offline, device fault, low cash, cash-out risk
- [x] Fleet simulator with backfill and live streaming
- [x] Kenya defaults: KES, Africa/Nairobi time, Kenyan note mix and sites in the simulator
- [ ] Record failed and unmet withdrawals as a distinct event
- [x] Kenyan public holidays and month-end salary days as forecast features
- [x] Measure forecast accuracy (daily backtest, shown on each ATM's page)
- [x] Leave out-of-cash periods out of forecast training (rebuilt from refills and withdrawals)
- [ ] Learn holiday effects from a longer history (store daily totals, not just 8 weeks of withdrawals)
- [ ] Leave offline and dispenser-fault periods out of training too (needs a device-state history)
- [ ] Backtest on real bank data before quoting accuracy to customers

**Demo:** "Here are your 12 ATMs. These 2 will run out of cash before Friday's
cash-in-transit run, and this one has had a card reader fault for 3 hours."

## Phase 1b — Ops dashboard *(first version done)*
- [x] React + TypeScript dashboard: fleet map, ATM list, ATM detail with forecast chart, alerts
- [x] Cash plan: which ATMs to refill, and how much to load in each, with CSV export
- [x] Operator accounts and roles (viewer, operator, admin), sessions, lockout, audit log
- [ ] Single sign-on with the bank's identity provider (OIDC, e.g. Microsoft Entra ID)
- [ ] Two-factor sign-in for admins
- [ ] Route planning for cash-in-transit crews (group refills by area)
- [ ] SMS/email notifications for critical alerts (e.g. through Africa's Talking)

## Phase 2 — Terminal app + accessibility
- [ ] Kiosk UI: balance, withdrawal, deposit, PIN change
- [ ] Hardware abstraction layer (XFS4IoT-shaped) with a simulated device set
- [ ] Transaction host: authorization against test accounts; ISO 8583 adapter
- [ ] Accessibility: audio guidance, high contrast, large text, multiple languages, simplified mode
- [ ] Terminal sends phase 1 telemetry natively

## Phase 3 — Cardless withdrawal
- [ ] Customer app (PWA first): stage a withdrawal, scan the ATM's QR code, confirm with biometrics
- [ ] Token service: single-use codes that expire quickly and are bound to one ATM, with rate limits
- [ ] Fraud controls: velocity limits, device binding, anomaly alerts

## Phase 4 — Offline resilience
- [ ] Offline authorization policy: signed risk limits pushed to the terminals
- [ ] Tamper-evident local transaction queue with store-and-forward
- [ ] Reconciliation and dispute handling when the link returns

## Before a real pilot (not optional)
- Production database (PostgreSQL), backups and monitoring
- Mutual TLS for ATMs, SSO for operators, audit log
- Security review and penetration test; PCI scoping
- Data processing agreement with the pilot customer; data residency
- For phases 2–4: certification with ATM vendors and the acquiring bank
