"""battery-storm.py against made-up forecasts. Nothing here reaches a network, a battery or Discord."""
import importlib.util
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(os.path.abspath(__file__)).parents[1]
spec = importlib.util.spec_from_file_location("battery_storm", ROOT / "bin" / "battery-storm.py")
bs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bs)

CFG = {"alert_events": ["High Wind Watch", "High Wind Warning", "Wind Advisory"], "gust_mph": 45, "calm_mph": 35,
       "lead_hours": 36, "dark_lead_hours": 60, "dark_sky_percent": 75, "full_reserve": 100, "full_enough_percent": 90,
       "reserve_entity": "number.r", "charge_entity": "sensor.c", "channel": "x", "ask_for": "someone", "ask_by_id": "7", "until": "2027-04-30"}
NOW = datetime(2027, 1, 11, 7, 5).astimezone()
H = lambda n: NOW + timedelta(hours=n)  # noqa: E731


def layer(*parts, base):
    """(from hour, to hour, value) over a flat base for five days."""
    return [(H(h), H(h + 1), next((v for a, b, v in parts if a <= h < b), base)) for h in range(-2, 120)]


def gusts(*parts):
    return [(a, b, v / bs.KMH) for a, b, v in layer(*parts, base=10)]


SUN, CLOUD = layer(base=10), layer(base=95)


def alert(event, start, end, **kw):
    return {"properties": {"event": event, "onset": H(start).isoformat(), "ends": H(end).isoformat(), **kw}}


def run(g=None, sky=SUN, alerts=(), reserve=10, charge=50, state=None, now=NOW, answer=None):
    return bs.decide(now, g or gusts(), sky, list(alerts), reserve, charge, state or {}, CFG, answer)


def test_calm_week_does_nothing():
    assert run() == ("none", None, {})


@pytest.mark.parametrize("event", CFG["alert_events"])
def test_wind_alert_inside_the_window_asks_and_only_a_yes_raises(event):
    action, storm, state = run(alerts=[alert(event, 30, 50)], reserve=15)
    assert (action, storm["why"], state) == ("ask", event, {})
    action, _, state = run(alerts=[alert(event, 30, 50)], reserve=15, state={"ask": "ask-1"}, answer="yes")
    assert (action, state) == ("raise", {"saved": 15})


def test_coastal_flood_alerts_are_ignored():
    for e in ("Coastal Flood Warning", "Coastal Flood Watch", "Flood Watch", "Beach Hazards Statement"):
        assert run(alerts=[alert(e, 2, 50)])[0] == "none"


@pytest.mark.parametrize("mph,action", [(44, "none"), (45, "ask")])
def test_gust_limit(mph, action):
    assert run(gusts((30, 34, mph)))[0] == action


def test_a_storm_two_days_off_waits_when_sunny_and_fills_early_when_dark():
    far = [alert("Wind Advisory", 50, 60)]
    assert run(alerts=far)[0] == "none"
    assert run(alerts=far, sky=CLOUD)[0] == "ask"
    assert run(alerts=[alert("Wind Advisory", 70, 80)], sky=CLOUD)[0] == "none"


def test_cancelled_and_ended_alerts_do_not_count():
    assert run(alerts=[alert("Wind Advisory", 5, 9, messageType="Cancel")])[0] == "none"
    assert run(alerts=[alert("Wind Advisory", -9, -1)])[0] == "none"


def test_a_battery_somebody_else_holds_full_is_not_ours():
    assert run(alerts=[alert("Wind Advisory", 5, 9)], reserve=100) [0::2] == ("none", {})
    assert run(reserve=100)[0::2] == ("none", {})  # the storm passes: still not ours to lower


def test_holds_during_the_storm_and_restores_after():
    held = {"saved": 10}
    assert run(alerts=[alert("Wind Advisory", -3, 4)], reserve=100, charge=99, state=held)[0::2] == ("none", held)
    assert run(gusts((0, 3, 38)), reserve=100, state=held)[0::2] == ("none", held)  # alert over, still blowing
    assert run(reserve=100, state=held) == ("restore", None, {})


def test_lets_go_when_somebody_changes_it_and_does_not_raise_again_in_that_storm():
    storm = [alert("Wind Advisory", 5, 9)]
    action, _, state = run(alerts=storm, reserve=20, state={"saved": 10})
    assert (action, state) == ("let_go", {"hands_off": True})
    assert run(alerts=storm, reserve=20, state=state)[0::2] == ("none", state)
    assert run(reserve=20, state=state)[0::2] == ("none", {})


def test_says_once_that_it_is_not_full():
    storm = [alert("Wind Advisory", 8, 20)]
    action, _, state = run(alerts=storm, reserve=100, charge=60, state={"saved": 10})
    assert action == "not_full" and state["saved"] == 10
    assert run(alerts=storm, reserve=100, charge=60, state=state)[0] == "none"
    assert run(alerts=storm, reserve=100, charge=95, state={"saved": 10})[0] == "none"


def test_after_the_last_day_it_never_raises_but_still_puts_the_reserve_back():
    may = datetime(2027, 5, 2, 7, 5).astimezone()
    s = [{"properties": {"event": "Wind Advisory", "onset": may.isoformat(), "ends": (may + timedelta(hours=9)).isoformat()}}]
    calm = [(may, may + timedelta(days=5), 5.0)]
    assert bs.decide(may, calm, calm, s, 10, 50, {}, CFG)[0] == "none"
    assert bs.decide(may, calm, calm, s, 100, 50, {"saved": 10}, CFG)[0] == "restore"


def test_series_reads_spans_and_refuses_an_empty_layer():
    (a, b, v), = bs.series({"values": [{"validTime": "2027-01-11T07:00:00+00:00/P1DT6H", "value": 72.4}]})
    assert (b - a, v) == (timedelta(hours=30), 72.4)
    with pytest.raises(RuntimeError):
        bs.series({"values": []})


# --- main(), with the battery, the forecast and Discord faked ---

@pytest.fixture
def house(monkeypatch, tmp_path):
    h = {"reserve": 10.0, "charge": 55.0, "takes": True, "notes": [], "alerts": [], "asks": [], "answers": {}, "closed": []}
    now = datetime.now(timezone.utc)
    span = lambda v: {"values": [{"validTime": f"{(now - timedelta(hours=1)).isoformat()}/P5D", "value": v}]}  # noqa: E731
    (tmp_path / "c.json").write_text(bs.json.dumps({**CFG, "until": "2999-01-01", "grid_url": "grid", "alerts_url": "alerts"}))
    monkeypatch.setattr(bs, "CONFIG", tmp_path / "c.json")
    monkeypatch.setattr(bs, "STATE", tmp_path / "s.json")
    monkeypatch.setattr(bs, "fetch", lambda u: {"properties": {"windGust": span(10), "skyCover": span(10)}}
                        if u == "grid" else {"features": h["alerts"]})

    def ha(*a):
        if a[0] == "call":
            if h["takes"]:
                h["reserve"] = float(bs.json.loads(a[3])["value"])
            return ""
        return bs.json.dumps({"state": h["reserve"] if a[1] == "number.r" else h["charge"]})
    monkeypatch.setattr(bs, "ha", ha)
    monkeypatch.setattr(bs.time, "sleep", lambda s: None)
    monkeypatch.setattr(bs.set_reserve, "__defaults__", (lambda s: None,))
    monkeypatch.setattr(bs, "tell", lambda text, cfg: h["notes"].append(text))
    monkeypatch.setattr(bs.sys, "argv", ["battery-storm.py"])

    def ask_principal(storm, reserve, charge, cfg):
        h["asks"].append(storm["why"])
        name = f"ask-{len(h['asks'])}"
        h["answers"][name] = {"status": "pending"}
        return name
    monkeypatch.setattr(bs, "ask_principal", ask_principal)
    monkeypatch.setattr(bs, "close_ask", h["closed"].append)
    real = bs.read_answer

    def read_answer(ask_id, cfg):
        folder = tmp_path / "state" / "asks"
        folder.mkdir(parents=True, exist_ok=True)
        if ask_id in h["answers"]:
            (folder / f"{ask_id}.json").write_text(bs.json.dumps(h["answers"][ask_id]))
        else:
            (folder / f"{ask_id}.json").unlink(missing_ok=True)
        with monkeypatch.context() as m:
            m.setattr(bs, "WS", tmp_path)
            return real(ask_id, cfg)
    monkeypatch.setattr(bs, "read_answer", read_answer)
    h["storm"] = [{"properties": {"event": "Wind Advisory", "onset": (now + timedelta(hours=5)).isoformat(),
                                  "ends": (now + timedelta(hours=9)).isoformat()}}]
    h["state"] = lambda: bs.json.loads(bs.STATE.read_text())
    return h


def press(h, index, by="7"):
    h["answers"][h["state"]()["ask"]] = {"status": "answered", "answer": {"index": index, "by_id": by}}


def test_no_answer_and_a_no_change_nothing_and_nobody_is_asked_twice():
    storm, asked = [alert("Wind Advisory", 5, 9)], {"ask": "ask-1"}
    assert run(alerts=storm, state=asked, answer="pending")[0::2] == ("none", asked)
    assert run(alerts=storm, state=asked, answer="no")[0::2] == ("none", {"hands_off": True})
    assert run(state=asked, answer="pending") == ("expire", None, {})
    assert run(state=asked, answer="yes") == ("none", None, {})  # a late yes after the wind


def test_full_cycle(house):
    house["alerts"] = house["storm"]
    assert bs.main() == 0 and bs.main() == 0
    assert house["reserve"] == 10 and len(house["asks"]) == 1 and not house["notes"]
    press(house, 0)
    assert bs.main() == 0 and house["reserve"] == 100 and house["state"]() == {"saved": 10.0}
    house["alerts"] = []
    assert bs.main() == 0 and house["reserve"] == 10 and house["state"]() == {}
    assert len(house["notes"]) == 2 and "filling" in house["notes"][0] and "back to normal" in house["notes"][1]
    house["alerts"] = house["storm"]  # the next storm: the old yes does not carry over
    assert bs.main() == 0 and house["reserve"] == 10 and len(house["asks"]) == 2


@pytest.mark.parametrize("index,by", [(1, "7"), (None, "7"), (0, "8"), (0, None)])
def test_only_the_named_principal_pressing_yes_counts(house, index, by):
    house["alerts"] = house["storm"]
    bs.main()
    press(house, index, by)
    assert bs.main() == 0 and house["reserve"] == 10 and house["state"]() == {"hands_off": True}


def test_an_unanswered_question_closes_after_the_wind(house):
    house["alerts"] = house["storm"]
    bs.main()
    house["alerts"] = []
    assert bs.main() == 0 and house["closed"] == ["ask-1"] and house["reserve"] == 10 and not house["notes"]


def test_an_unreadable_question_changes_nothing(house):
    house["alerts"] = house["storm"]
    bs.main()
    house["answers"].clear()
    with pytest.raises(FileNotFoundError):
        bs.main()
    assert house["reserve"] == 10


def test_the_question_fits_ask_py(monkeypatch):
    got = {}

    def fake(argv, **kw):
        got.update(bs.json.loads(Path(argv[-1]).read_text()))
        return bs.subprocess.CompletedProcess(argv, 0, "url: x\nask-0a1b2c\n", "")
    monkeypatch.setattr(bs.subprocess, "run", fake)
    storm = {"start": H(30), "end": H(40), "why": "High Wind Watch"}
    assert bs.ask_principal(storm, 10, 55, CFG) == "ask-0a1b2c"
    assert [o["label"] for o in got["options"]] == ["Fill it", "Leave it alone"]
    allowed = bs.json.loads((Path(bs.paths.home()) / "config" / "asks.json").read_text())["allowed_commands"]
    assert all(o["action"]["argv"][0] in allowed for o in got["options"])


def test_a_write_that_does_not_take_is_reported_and_retried_next_time(house):
    house["alerts"] = house["storm"]
    bs.main()
    press(house, 0)
    house["takes"] = False
    assert bs.main() == 1 and "couldn't" in house["notes"][0] and house["state"]() == {"ask": "ask-1"}
    house["takes"] = True
    assert bs.main() == 0 and house["reserve"] == 100


def test_dry_run_changes_nothing(house, monkeypatch):
    house["alerts"] = house["storm"]
    monkeypatch.setattr(bs.sys, "argv", ["battery-storm.py", "--dry-run"])
    assert bs.main() == 0
    assert house["reserve"] == 10 and not house["notes"] and not house["asks"] and not bs.STATE.exists()
