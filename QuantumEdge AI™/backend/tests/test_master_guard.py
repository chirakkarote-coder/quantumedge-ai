"""14 Dec 2026: the board must never keep a cut-off instrument list under the day's name."""

import httpx
import pytest

from qe.board import rest_board


def _serve(monkeypatch, body: bytes):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)))
    monkeypatch.setattr(httpx, "stream", lambda method, url, **kw: client.stream(method, url))


def test_cut_off_master_is_rejected(tmp_path, monkeypatch):
    dest = tmp_path / "master" / "instruments_2026-12-14.csv"
    _serve(monkeypatch, b"EXCH_ID,SEGMENT,INSTRUMENT\nNSE,D,OPTSTK,IND")
    with pytest.raises(ValueError, match="incomplete"):
        rest_board._download_master(dest)
    assert not dest.exists() and not dest.with_suffix(".part").exists()


def test_short_master_is_rejected(tmp_path, monkeypatch):
    dest = tmp_path / "m.csv"
    _serve(monkeypatch, b"EXCH_ID,SEGMENT,INSTRUMENT\nNSE,D,OPTIDX,x\n")
    with pytest.raises(ValueError, match="incomplete"):
        rest_board._download_master(dest)


def test_complete_master_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(rest_board, "MIN_MASTER_LINES", 2)
    dest = tmp_path / "master" / "instruments_2026-12-14.csv"
    _serve(monkeypatch, b"EXCH_ID,SEGMENT,INSTRUMENT\nNSE,D,OPTIDX,x\n")
    rest_board._download_master(dest)
    assert dest.exists()
