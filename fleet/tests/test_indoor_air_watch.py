"""indoor_air_watch.py: made-up readings, and a replay of the house's real ones. No network, no Discord."""
import importlib.util
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

HERE = Path(os.path.abspath(__file__)).parent
SPEC = importlib.util.spec_from_file_location("iaw", HERE.parent / "services" / "indoor-air-watch" / "indoor_air_watch.py")
iaw = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(iaw)

CFG = {"entity": "sensor.a", "room": "bedroom", "high": 100, "high_minutes": 5, "clear": 35, "clear_minutes": 15,
       "channel": "home", "mention": ["one", "two"]}


def play(rows, state=None, step=50):
    """Feed (minute, value) rows, with a keepalive tick every `step` seconds between them."""
    det, out = iaw.Detector(CFG, state), []
    rows = [(m * 60, v) for m, v in rows]
    for i, (t, v) in enumerate(rows):
        hit = det.set(v, t)
        out += [(hit, t)] if hit else []
        end = rows[i + 1][0] if i + 1 < len(rows) else t
        for now in range(int(t) + step, int(end), step):
            hit = det.tick(now)
            out += [(hit, now)] if hit else []
    return [k for k, _ in out], det


def test_a_steady_high_reading_alerts_once_without_a_new_reading():
    assert play([(0, 150), (60, 150)])[0] == ["alert"]


def test_short_spikes_and_the_limit_itself_do_not_alert():
    assert play([(0, 700), (4, 90), (5, 700), (9, 50), (60, 50)])[0] == []
    assert play([(0, 100), (60, 100)])[0] == []


def test_one_alert_then_one_all_clear_with_no_repeats_between():
    kinds, det = play([(0, 300), (10, 40), (20, 300), (40, 34), (50, 60), (55, 20), (90, 20)])
    assert kinds == ["alert", "clear"] and det.peak == 300


def test_it_is_ready_again_after_the_all_clear():
    assert play([(0, 300), (10, 5), (40, 300), (50, 5), (80, 5)])[0] == ["alert", "clear", "alert", "clear"]


def test_an_offline_sensor_neither_alerts_nor_clears():
    assert play([(0, 150), (3, None), (30, 150), (33, 20), (60, 20)])[0] == []
    assert play([(0, 150), (10, 20), (15, None), (60, 20), (70, 60), (90, 60)])[0] == ["alert"]


@pytest.mark.parametrize("bad", ["unavailable", "unknown", None, "nan", "inf", "-1", ""])
def test_nonsense_is_not_a_reading(bad):
    assert iaw.reading(bad) is None


def test_the_real_days():
    """December 17 to 27, 2026: smoke on the evening of the 24th and on the afternoon of the 27th, nothing else."""
    rows = json.loads((HERE / "fixtures" / "indoor-air-pm25-2026-12.json").read_text())
    start = rows[0][0]
    det, out = iaw.Detector(CFG), []
    for i, (t, s) in enumerate(rows):
        hit = det.set(iaw.reading(s), t)
        out += [(hit, t)] if hit else []
        for now in range(t + 50, rows[i + 1][0] if i + 1 < len(rows) else t, 50):
            hit = det.tick(now)
            out += [(hit, now)] if hit else []
    local = [(k, datetime.fromtimestamp(t, ZoneInfo("America/Los_Angeles"))) for k, t in out]
    print([(k, f"{t:%m-%d %H:%M}") for k, t in local])
    assert [(k, t.day) for k, t in local] == [("alert", 24), ("clear", 24), ("alert", 27), ("clear", 27)]
    assert local[0][1].strftime("%H:%M") == "18:08" and rows[-1][0] - start > 10 * 86400


# --- the service around it ---

@pytest.fixture
def house(monkeypatch, tmp_path):
    h = {"now": 1000.0, "sent": [], "up": True}
    monkeypatch.setattr(iaw.household, "mention", lambda a: f"<{a}>")

    def sender(text, cfg):
        if h["up"]:
            h["sent"].append(text)
        return h["up"]
    h["new"] = lambda: iaw.Watch(CFG, tmp_path / "s.json", sender, lambda: h["now"], tmp_path / "hb")
    h["hb"] = tmp_path / "hb"
    return h


def event(value, entity="sensor.a"):
    return ("data: " + json.dumps({"event_type": "state_changed",
                                   "data": {"entity_id": entity, "new_state": {"state": value}}}) + "\n").encode()


def ping(house, watch, minutes):
    for _ in range(minutes):
        house["now"] += 60
        watch.on_line(b"data: ping\n")


def test_messages_name_both_people_and_give_the_numbers(house):
    w = house["new"]()
    w.on_line(event("168"))
    ping(house, w, 6)
    w.on_line(event("12"))
    ping(house, w, 16)
    assert len(house["sent"]) == 2
    assert house["sent"][0].startswith("<one> <two> Smoke") and "168" in house["sent"][0] and "not a smoke alarm" in house["sent"][0]
    assert "back to normal: 12 now, after a high of 168" in house["sent"][1]
    assert house["hb"].exists()


def test_other_sensors_and_broken_lines_are_ignored(house):
    w = house["new"]()
    for line in (event("900", "sensor.b"), b"data: {broken\n", b"data: {}\n", b"\n", b": x\n",
                 b'data: {"data": {"entity_id": "sensor.a", "new_state": null}}\n'):
        w.on_line(line)
    ping(house, w, 10)
    assert house["sent"] == []


def test_a_restart_does_not_repeat_the_alert_and_keeps_the_all_clear(house):
    w = house["new"]()
    w.on_line(event("200"))
    ping(house, w, 6)
    w = house["new"]()
    w.on_line(event("200"))
    ping(house, w, 10)
    assert len(house["sent"]) == 1
    w.on_line(event("10"))
    ping(house, w, 16)
    assert len(house["sent"]) == 2


def test_a_message_discord_refuses_is_sent_later_even_after_a_restart(house):
    w = house["new"]()
    house["up"] = False
    w.on_line(event("200"))
    ping(house, w, 6)
    assert house["sent"] == []
    w = house["new"]()
    house["up"] = True
    w.on_line(b"data: ping\n")
    assert len(house["sent"]) == 1
