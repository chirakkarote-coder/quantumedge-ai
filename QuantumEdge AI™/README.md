# QuantumEdge AI™ (v1 skeleton, paper trading only)

An intraday NIFTY / BANK NIFTY options decision platform built from
*QuantumEdge AI™ — Complete Technical Specification v1.0* (03‑12‑2026), the
Appendix E data plan and the Score Data Dictionary.

> **Live execution is locked.** No code path can send an order to a broker.
> The live-lock check (P00) runs before every start and halts the platform if
> `QE_OPERATING_MODE` is anything but `PAPER` or if order-routing code appears
> in the package. All fills are simulated and labelled `PAPER_FILL`.

## Run it on Windows

1. Put this folder at
   `C:\MU\OT\Option Trading\Doc for Consolidation\QuantumEdge AI™\QuantumEdge AI™`
   (the outer folder holds the spec documents; this inner folder is the app).
   Any other folder works too: `run.bat` only uses paths relative to itself.
2. Python: nothing to install and nothing to download. The release zip ships
   the official Python 3.12 (python.org's NuGet build) in `runtime\python` and
   every dependency as a Windows wheel in `wheels`, at the exact versions the
   tests ran on (`backend/requirements.txt` pins them). `run.bat` uses
   `runtime\python` unless `.env` sets `QE_PYTHON=C:\path\to\python.exe`; a
   checkout without `runtime` falls back to an installed Python 3.12/3.11 or a
   portable one downloaded from python.org. No installer or admin rights.
3. Double-click **`run.bat`**. On the first run it builds a private `.venv`
   inside this folder and installs the bundled wheels (under a minute, offline). It then
   runs the live-lock check, starts the server and opens
   <http://127.0.0.1:8000> in the browser. Close the window to stop.
   If an older install misbehaves, delete the `.venv` and `.python` folders and run it again.
4. Optional: copy `.env.example` to `.env` to point at recorded sessions
   (`QE_DATA_DIR`) or at Redis / PostgreSQL. `.env` is git-ignored. DhanHQ
   credentials are only needed for real-time data (next section).

`run.bat` is the only launcher. It shows a menu (it picks for you after 15 seconds):

| Option | What it does | Shortcut |
|---|---|---|
| 1 | Start the app (simulated day; replay recorded sessions from it) | `run.bat app` |
| 2 | Start the app with LIVE DhanHQ data: opens the recorder in a second window and the app follows it automatically | `run.bat live` |
| 3 | Recorder only | `run.bat record` |
| 4 | Run the tests | `run.bat test` |
| 5 | Test the DhanHQ connection (downloads the instrument master) | `run.bat record fetch-master` |

On a weekday between 08:30 and 15:30 with a DhanHQ token in `.env`, the default is option 2;
otherwise option 1. The old `record.bat` and `run-tests.bat` are gone; delete them if they are still
in your folder.

Node.js is not needed: the dashboard is shipped pre-built in `frontend/dist`.

## Real-time DhanHQ data (paper trading only)

1. Subscribe to the DhanHQ Data API on web.dhan.co (Profile > DhanHQ Trading APIs).
2. Generate an access token there. It is valid for 24 hours, so renew it each trading day.
3. Enter your client ID and access token in the app: **Administration > DhanHQ Administration
   > DhanHQ credentials**, then press **Test connection** (one NIFTY 50 price request, market
   data only). This saves them to `.env`, which stays on this PC and is never committed. The
   token is shown masked and is never sent back to the browser or written to logs. You can
   also edit `DHAN_CLIENT_ID` and `DHAN_ACCESS_TOKEN` in `.env` by hand.
4. Each trading day before 09:15 IST, start `run.bat` and choose option 2 (the default in market
   hours). The recorder window records NIFTY and BANK NIFTY (feed, 20-level depth and option chains)
   plus the extra indices into `data\sessions\` and never places orders; keep it open until 15:35.
   Option 5 tests the connection.
5. The app follows the recording as soon as it starts writing, about 2 seconds behind the market.
   It never falls back to simulated data in this mode. After the close, the same session can be
   replayed from **Session…**.

## Context data (display only)

These panels never feed the regime, strategy, risk or supervisor services:

- **Other Indian indices** (INDIA VIX, FINNIFTY, MIDCPNIFTY, SENSEX, sectors): recorded from DhanHQ by
  the recorder (`run.bat` option 2) alongside NIFTY and BANK NIFTY. Security IDs are looked up by name in the instrument master.
- **Global markets, FX, commodities** (Yahoo Finance, delayed, personal use only, unofficial endpoint).
- **US 2- and 10-year yields** (FRED). Needs a free key: Administration > **Context Data Sources**.
- **Headlines** (Google News and publisher RSS): headline and link only, no scoring.
- **Economic calendar**: official schedules in `backend/config/economic_calendar.yaml`, each with its source
  and the date it was checked. No consensus values (no free permitted source).

Administration > Context Data Sources shows each source's last success and error. Set `QE_CONTEXT_FEEDS=0`
to switch the internet sources off.

## What you see

The workstation follows QEA-UI-001 (dark-first, light theme toggle): a global
header with the NIFTY / BANK NIFTY ticker and status chips, a permanent
**PAPER TRADING ONLY | LIVE EXECUTION LOCKED** banner, a left sidebar with 15
sections and 96 views, and a collapsible QuantumEdge AI™ panel (formerly "AI Copilot") that shows the six-step
permission ladder (recommendation, selection, entry, risk, supervisor, paper
execution). Sections: 01 Dashboard, 02 Market Intelligence, 03 AI Analysis,
04 Options Analytics, 05 Strategy Center, 06 Trading, 07 Portfolio & Risk,
08 Signals & Indicators, 09 Advanced Charts, 10 Event Intelligence, 11 Alerts &
Automation, 12 AI Learning, 13 Research Lab, 14 Administration, 15 System
Health & Governance. Views that need a data source or model the platform does
not have yet (global markets, news, events, other indices, ensemble ML,
backtesting, other brokers) show an **UNAVAILABLE** panel naming what is
missing; they never show placeholder numbers. Click NIFTY or BANKNIFTY in the
header ticker to change the focus index. The header picks the source: a **simulated day** (clearly
labelled SYNTHETIC) or a **recorded session** from the DhanHQ recorder.

## Process map (spec P00–P11)

| Process | Code |
| --- | --- |
| P00 live lock, operating states | `backend/qe/p00_platform/` |
| P01/P02 acquisition | `backend/qe/p01_acquisition/` (replays recorder sessions; live feed stays in `recorder/`) |
| P03 CVMD, DQ-01…DQ-12 profiles | `backend/qe/p03_cvmd/` |
| P04 candles, indicators, structure, AIET/AUIDS evidence | `backend/qe/p04_features/` |
| P05 20-regime classifier, C = A×K×Q, hysteresis | `backend/qe/p05_regime/` |
| P06 ORACLE baseline (UNCALIBRATED) | `backend/qe/p06_oracle/` |
| P07 engines, catalogue S00–S13, gates G04–G09, contract choice, economics | `backend/qe/p07_strategy/` |
| P08 entry validation, risk sizing, supervisor | `backend/qe/p08_authorisation/` |
| P09 paper fill model, exit manager, ratchet R0–R7 | `backend/qe/p09_execution/` |
| P10 reconciliation and analytics | `backend/qe/p10_reconciliation/` |
| P11 journal, learning eligibility | `backend/qe/p11_learning/` |
| Event bus (Redis Streams or in-memory), event store | `backend/qe/store/` |
| Orchestration | `backend/qe/pipeline.py` |
| API + dashboard | `backend/qe/api/`, `frontend/` |

All starting values (risk limits, gates, ratchet, costs, DQ profiles) live in
`backend/config/qe_config.yaml`. Every decision records the config hash.

## Decisions and defaults applied

- Dhan Data API plan is active; recorded data comes from the recorder (`recorder/`, package `qe_recorder`), which this app reads directly.
- NIFTY trades the nearest two weekly expiries; **BANKNIFTY v1 uses only the current monthly expiry**.
- 12-month validation will run on modelled spreads.
- Score Data Dictionary defaults, until Manoj answers its open questions: G04 confidence gate 0.65; volatility weight 0 in D; D renormalised over the families present; optional families (global, institutional) excluded from coverage when absent; c_min 0.60; delta target 0.50 (band 0.40–0.60); agreement neutral when |F| ≤ 2.
- Simulated or recorder-simulated data is labelled `SYNTHETIC` and is never eligible for verified learning.
- Transaction cost rates are **PLACEHOLDERS** pending the real Dhan/exchange schedule.

## Stubs (clearly marked in code)

- Live DhanHQ feed inside the app (`p01_acquisition/live_source.py`): the recorder owns the live connection.
- ORACLE champion model (quantile GBM) and calibration: only the random-walk baseline runs, marked UNCALIBRATED.
- Model promotion pipeline (`p11_learning/journal.py`): records requests, promotes nothing.
- PostgreSQL read path and typed entity tables: v1 writes the `event_log` hypertable only.

## Developer use

```bash
cd backend
python -m venv .venv && . .venv/bin/activate      # Python 3.11 or 3.12
pip install -r requirements.txt -r requirements-dev.txt
pip install -e ../../recorder                       # optional: reuse qe_recorder's reader
python -m pytest -q                                 # tests
python -m qe.cli lock                               # live-lock check
python -m qe.cli simulate --script staircase        # one simulated day, prints the summary
python -m qe.cli replay ../data/sessions/<name>     # replay a recorder session
uvicorn qe.api.main:app --reload                    # API on :8000
cd ../frontend && npm ci && npm run dev             # dashboard dev server on :5173
```

After changing the dashboard, run `npm run build` and commit `frontend/dist`.

### Optional full stack (Docker)

`docker compose up --build` starts TimescaleDB (schema in `db/schema.sql`),
Redis and the API on <http://127.0.0.1:8000>. Put recorded sessions in
`./data/sessions/`. The database password in the compose file is a
local-only placeholder; the ports bind to 127.0.0.1 only.

## Safety rules

- Paper trading only; there is no setting that enables live orders.
- Never commit credentials. `.env` is git-ignored. DhanHQ credentials are used for market data only; there is no order route.
- Learning uses only reconciled, REAL-data, eligible trades.
