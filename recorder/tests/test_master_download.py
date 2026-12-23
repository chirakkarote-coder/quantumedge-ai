"""14 Dec 2026: a half-downloaded instrument master stopped the recorder all day. These guard the fix."""

from pathlib import Path

import pytest

from qe_recorder.instruments import MasterError, load_master, master_problem

GOOD = """EXCH_ID,SEGMENT,SECURITY_ID,INSTRUMENT,UNDERLYING_SYMBOL,SYMBOL_NAME,SM_EXPIRY_DATE,STRIKE_PRICE,OPTION_TYPE,LOT_SIZE,TICK_SIZE
NSE,D,35002,OPTIDX,NIFTY,NIFTY-Dec2026-24500-CE,2026-12-15,24500.00000,CE,75.0,5.0000
NSE,D,35004,OPTIDX,BANKNIFTY,BANKNIFTY-Dec2026-52500-PE,2026-12-29,52500.00000,PE,35.0,5.0000
"""
# Like 14 Dec: only stock options made it, and the last line is cut off.
CUT = """EXCH_ID,SEGMENT,SECURITY_ID,INSTRUMENT,UNDERLYING_SYMBOL,SYMBOL_NAME,SM_EXPIRY_DATE,STRIKE_PRICE,OPTION_TYPE,LOT_SIZE,TICK_SIZE
NSE,D,114511,OPTSTK,INDIANB,INDIANB-Jan2027-870-PE,2027-01-25,870.00000,PE,1000.0,5.0000
NSE,D,114512,OPTSTK,IND"""


def test_master_problem():
    assert master_problem(GOOD) is None
    assert "middle of a line" in master_problem(CUT)
    assert "no BANKNIFTY" in master_problem(GOOD.splitlines(True)[0] + GOOD.splitlines(True)[1])
    assert master_problem("") == "the file is empty"
    # 23 Dec 2026: a cut that happens to end on a full line is caught by the size check
    assert "only 3 lines" in master_problem(GOOD, min_lines=100_000)


def test_existing_short_file_is_replaced(tmp_path):
    dest = tmp_path / "m.csv"
    dest.write_text(GOOD)                      # complete-looking, but far too short
    with pytest.raises(MasterError):            # every fresh copy is short too, so it gives up
        load_master(dest, download=lambda d: (_ for _ in ()).throw(MasterError("short")),
                    sleep=lambda s: None, log=lambda m: None, min_lines=10)
    assert (tmp_path / "m.csv.bad").exists()


def _writer(texts):
    calls = []

    def dl(dest: Path) -> Path:
        calls.append(dest)
        t = texts[min(len(calls) - 1, len(texts) - 1)]
        if t is None:
            raise MasterError("download failed: ConnectError")
        dest.write_text(t)
        return dest

    return dl, calls


def test_broken_file_is_set_aside_and_downloaded_again(tmp_path):
    dest = tmp_path / "instruments_2026-12-14.csv"
    dest.write_text(CUT)
    dl, calls = _writer([GOOD])
    insts = load_master(dest, download=dl, sleep=lambda s: None, log=lambda m: None, min_lines=0)
    assert {i.underlying for i in insts} == {"NIFTY", "BANKNIFTY"}
    assert len(calls) == 1
    assert (tmp_path / "instruments_2026-12-14.csv.bad").read_text() == CUT


def test_good_file_is_reused_without_download(tmp_path):
    dest = tmp_path / "m.csv"
    dest.write_text(GOOD)
    dl, calls = _writer([GOOD])
    assert len(load_master(dest, download=dl, log=lambda m: None, min_lines=0)) == 2
    assert calls == []


def test_retries_then_succeeds(tmp_path):
    dest = tmp_path / "m.csv"
    waits = []
    dl, calls = _writer([None, None, GOOD])
    assert len(load_master(dest, download=dl, sleep=waits.append, log=lambda m: None, min_lines=0)) == 2
    assert len(calls) == 3 and waits == [5, 20]


def test_gives_up_with_plain_message(tmp_path):
    dl, calls = _writer([None])
    with pytest.raises(MasterError, match="no live data"):
        load_master(tmp_path / "m.csv", download=dl, sleep=lambda s: None, log=lambda m: None)
    assert len(calls) == 3


def _serve(monkeypatch, body: str):
    import httpx

    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body.encode())))
    monkeypatch.setattr(httpx, "stream", lambda method, url, **kw: client.stream(method, url))


def test_download_master_keeps_no_partial_file(tmp_path, monkeypatch):
    from qe_recorder import instruments

    dest = tmp_path / "m.csv"
    _serve(monkeypatch, CUT)
    with pytest.raises(MasterError, match="not usable"):
        instruments.download_master(dest)
    assert not dest.exists() and not (tmp_path / "m.csv.part").exists()

    _serve(monkeypatch, GOOD)
    with pytest.raises(MasterError, match="only 3 lines"):
        instruments.download_master(dest)          # complete but far shorter than the real list
    instruments.download_master(dest, min_lines=0)
    assert dest.read_text() == GOOD
