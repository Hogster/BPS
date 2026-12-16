"""The situation snapshot stored with zone and action records (learning routines)."""
import time
import types

from bps import situation
from bps.eventlog import ActivityLogger
from bps.rooms import Home
from test_engine import _Log, make_hass, put


def _ctx_hass():
    hass = make_hass()
    s = hass.states
    s.async_set("sun.sun", "below_horizon", {"elevation": -12.4})
    s.async_set("weather.b_second", "sunny", {"temperature": 20})
    s.async_set("weather.a_home", "rainy", {"temperature": 3.46})
    s.async_set("person.guest", "not_home")
    s.async_set("sensor.kitchen_lux", "42.7", {"device_class": "illuminance"})
    s.async_set("sensor.hall_lux", "900", {"device_class": "illuminance"})
    return hass


def _areas(monkeypatch, mapping):
    monkeypatch.setattr("bps.rooms.area_of", lambda h, e: mapping.get(e))
    situation._lux_map.update(at=0.0, hass=None, map={})


def test_snapshot_reads_sun_weather_light_and_who_is_home(monkeypatch):
    hass = _ctx_hass()
    _areas(monkeypatch, {"sensor.kitchen_lux": "kok", "sensor.hall_lux": "hall"})
    ctx = situation.snapshot(hass, Home(hass), "Kitchen")
    assert ctx == {"sun": -12, "dark": True, "wx": "rainy", "out": 3.5, "lux": 43,
                   "home": ["anna", "bo"], "n": 2}


def test_snapshot_leaves_out_what_it_does_not_know(monkeypatch):
    hass = make_hass()
    hass.states.async_set("weather.x", "unavailable", {"temperature": 5})
    _areas(monkeypatch, {})
    ctx = situation.snapshot(hass, Home(hass), "Office")   # Office has no HA area
    assert ctx == {"home": ["anna", "bo"], "n": 2}


def test_records_carry_the_situation(monkeypatch):
    hass = _ctx_hass()
    _areas(monkeypatch, {"sensor.kitchen_lux": "kok"})
    log = _Log()
    act = ActivityLogger(hass, Home(hass), log)
    act.started = time.time() - 3600
    put(hass, "anna", "Kitchen")
    act._zone_changed(types.SimpleNamespace(data={"person": "person.anna", "from": "Office", "to": "Kitchen"}))
    old = types.SimpleNamespace(state="off", attributes={})
    new = types.SimpleNamespace(state="on", attributes={"brightness": 150},
                                context=types.SimpleNamespace(parent_id=None, user_id=None))
    act._state_changed(types.SimpleNamespace(data={"entity_id": "light.k", "old_state": old, "new_state": new}))
    (t1, zone), (t2, action) = log.recs
    assert t1 == "zone" and zone["ctx"]["dark"] is True and zone["ctx"]["lux"] == 43
    assert t2 == "action" and action["by"] == "anna" and action["ctx"]["wx"] == "rainy"


def test_a_broken_snapshot_never_loses_the_record(monkeypatch):
    hass = make_hass()
    log = _Log()
    act = ActivityLogger(hass, Home(hass), log)

    def boom(*a, **k):
        raise RuntimeError("registry not ready")
    monkeypatch.setattr("bps.eventlog.snapshot", boom)
    act._zone_changed(types.SimpleNamespace(data={"person": "person.anna", "from": None, "to": "Kitchen"}))
    assert log.recs[0][0] == "zone" and log.recs[0][1].get("ctx") is None
