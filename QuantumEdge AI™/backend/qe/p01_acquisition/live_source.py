"""P01 — live acquisition.

STUB. In v1 the live connection is owned by the DhanHQ data recorder
(`recorder/`, package `qe_recorder`): it connects, rate-governs and writes each
session to disk. The platform consumes live data by tailing the session the
recorder is writing (same reader as replay, recorder_source.iter_session).

Not built yet:
  * tailing an in-progress session folder (follow mode)
  * REST quote fallback when the feed is down (spec 6.5 data-outage policy)
  * a second WebSocket connection dedicated to the exit manager (spec 9.4)

Credentials are read by the recorder from a local .env (DHAN_CLIENT_ID,
DHAN_ACCESS_TOKEN). They are never passed through this package.
"""


def follow_session(*_args, **_kwargs):  # pragma: no cover - stub
    raise NotImplementedError(
        "Live follow mode is not built yet. Run the recorder, then replay its "
        "session folder with `python -m qe.cli replay <session_dir>`.")
