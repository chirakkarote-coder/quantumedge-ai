# QuantumEdge AI M1: DhanHQ session recorder

Milestone M1 prototype from the Technical Specification v1.0 (processes P01, P02, P03).
It records live NIFTY and BANKNIFTY sessions from DhanHQ v2 and runs a data-quality suite
on each recorded session. It never places orders.

## What it records

| Stream | Source | Instruments |
| --- | --- | --- |
| Market feed (Quote for indices, Full with 5-level bid/ask for F&O) | WebSocket `api-feed.dhan.co` | NIFTY and BANKNIFTY spot, current and next futures, options ATM ±15 strikes: NIFTY nearest two (weekly) expiries, BANKNIFTY current monthly |
| 20-level depth | WebSocket `depth-api-feed.dhan.co/twentydepth` | Near future plus ATM ±2 strikes of the nearest expiry, per underlying |
| Option chain (OI, IV, Greeks, top bid/ask) | REST `/v2/optionchain`, one call per 3 s, round-robin | Same expiries as above |

Strikes re-centre automatically when spot moves more than two strikes. Connections send a heartbeat every
5 s and reconnect with back-off capped at 30 s, then resubscribe. Rate-limit hits back off with jitter.
Credential problems (expired token, no data plan) stop the run with a clear reason.

Each session goes into `data/sessions/<date>_<time>/`:

| File | Contents |
| --- | --- |
| `raw_frames.bin`, `raw_depth.bin` | Every WebSocket frame unchanged, with receive time (the immutable evidence copy) |
| `observations.jsonl.gz` | One normalised record per packet: `instrument_id`, `exchange_ms`, `receive_ms`, `process_ms`, `ltp`, `bid`, `ask`, `bid_qty`, `ask_qty`, `volume`, `oi`, OHLC, `provenance` |
| `depth20.jsonl.gz` | Bid and ask ladders, 20 levels each |
| `chain_snapshots.jsonl.gz` | Option chain responses unchanged, with request and capture time |
| `events.jsonl.gz` | Connects, disconnects, subscriptions, re-centring, rate limits, token expiry warnings |
| `universe.json`, `manifest.json` | Instruments subscribed, counts, settings (no secrets) |
| `dq_report.md`, `dq_report.json` | Data-quality result |

## Data-quality suite

`qe-recorder dq` applies the spec section 3.2 rules to a recorded session: completeness, freshness and clock
offset, accuracy (price > 0, tick grid), crossed quotes, consistency (futures basis, option intrinsic value),
continuity (feed gaps), duplicates, instrument validity, session phase, outliers (8 sigma, quarantined unless
confirmed), source reliability, option chain cadence (15 s target) and depth ladder sanity. Thresholds live in
`config/dq_rules.toml` with a `rule_version` that every report records.

A session counts toward the M1 exit gate ("5 recorded sessions") when its verdict is not FAIL and the feed
covered at least 95% of 09:15 to 15:30 IST.

## Setup (once)

Needs Python 3.11 or newer.

```
git clone https://github.com/chirakkarote-coder/quantumedge-ai
cd quantumedge-ai/recorder
python -m venv .venv
.venv\Scripts\activate          (Windows)   or   source .venv/bin/activate   (macOS/Linux)
pip install -e .
copy .env.example .env          (Windows)   or   cp .env.example .env
```

Open `.env` and fill in `DHAN_CLIENT_ID` and `DHAN_ACCESS_TOKEN` (generate the token on web.dhan.co under
DhanHQ Trading APIs; it lasts about 24 hours, so refresh it each trading day). The Data API plan must be active.

## Each trading day

Start before 09:15 IST from the `recorder` folder:

```
qe-recorder record              # runs until 15:35 IST, Ctrl+C stops early and still saves
```

It downloads the day's instrument master, records, then writes the DQ report. Later:

```
qe-recorder dq                  # re-check every session and count sessions toward the M1 gate
```

The computer must stay awake for the whole session. On Windows, Task Scheduler can start
`qe-recorder record` at 09:00 on weekdays.

## Without a live connection

```
qe-recorder simulate --step 10                       # synthetic full session, should PASS
qe-recorder simulate --faults crossed_quote,feed_gap # injected faults, should FAIL
pip install -e ".[dev]" && pytest                    # 19 tests, including an end-to-end run against fake DhanHQ servers
```

## To verify against the live API (Appendix E)

Written from the official `dhanhq` SDK v2.3.0 and DhanHQ docs, without network access to DhanHQ. Check on the
first live run:

1. Instrument master columns. `qe-recorder fetch-master` should list NIFTY and BANKNIFTY futures and option
   expiries. If it finds none, the CSV column names differ from `instruments.py`.
2. Tick size units in the master (paise or rupees). An unexpected DQ-ACC "off_tick_grid" failure points here.
3. Last-trade-time zone. If DQ-CLK fails with a median near 5h30m, set `QE_LTT_IST_WALLCLOCK=false`.
4. 20-level depth instrument limit per connection and its packet layout.
5. Option chain rate limit (one call per 3 s assumed).

## Not built yet

- REST backfill of a missed window after a reconnect: the gap is detected and logged as `backfill_requested`.
- TimescaleDB, Redis Streams and object-store Parquet (spec 2.3). Sessions are files for now; loaders come in M1 follow-up.
- Exchange holiday calendar for session validity.
