"""bin/weekly-usage-pct.py fetch_usage: one retry on a flow stall."""
import importlib.util
import io
import json
import os
import urllib.error
from pathlib import Path

import pytest

REPO = Path(os.path.abspath(__file__)).parent.parent
_spec = importlib.util.spec_from_file_location("weekly_usage_pct", REPO / "bin" / "weekly-usage-pct.py")
wup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wup)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _urlopen(seq, calls):
    def u(req, timeout=None):
        calls.append(timeout)
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return _Resp(json.dumps(r).encode())
    return u


@pytest.mark.parametrize("first", [
    urllib.error.URLError("_ssl.c:984: The handshake operation timed out"),
    TimeoutError("The read operation timed out"),
])
def test_one_stall_is_retried(monkeypatch, first):
    calls, sleeps = [], []
    monkeypatch.setattr(wup.urllib.request, "urlopen", _urlopen([first, {"seven_day": {"utilization": 4.0}}], calls))
    monkeypatch.setattr(wup.time, "sleep", sleeps.append)
    assert wup.fetch_usage(object()) == {"seven_day": {"utilization": 4.0}}
    assert calls == [wup.ATTEMPT_TIMEOUT_S] * 2 and sleeps == [wup.RETRY_SLEEP_S]


def test_two_stalls_raise(monkeypatch):
    calls = []
    monkeypatch.setattr(wup.urllib.request, "urlopen", _urlopen([TimeoutError("a"), TimeoutError("b")], calls))
    monkeypatch.setattr(wup.time, "sleep", lambda s: None)
    with pytest.raises(TimeoutError):
        wup.fetch_usage(object())
    assert len(calls) == 2


def test_http_error_is_not_retried(monkeypatch):
    calls = []
    err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
    monkeypatch.setattr(wup.urllib.request, "urlopen", _urlopen([err], calls))
    with pytest.raises(urllib.error.HTTPError):
        wup.fetch_usage(object())
    assert len(calls) == 1


def test_both_attempts_fit_the_20s_callers():
    assert 2 * wup.ATTEMPT_TIMEOUT_S + wup.RETRY_SLEEP_S < 20
