"""0.4.5: zone slugs (#71), zone count entities (#68), receiver matching by
MAC and the auto-calibration guard (#71), no per-second template (#72)."""
import types
from pathlib import Path

import pytest

import bps
from bps import bermuda_names, calibration, rooms
from bps import sensor as bps_sensor
from bps.rooms import Home, ZoneCounts, slug
from test_engine import make_hass


# --- #71: zone slugs -----------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("Hallway floor 1", "hallwayfloor1"),
    ("Küche", "kuche"),
    ("Kök", "kok"),
    ("Hall övervåning", "hallovervaning"),
    ("Straße", "strasse"),
    ("Bad/WC", "badwc"),
])
def test_zone_slug_is_ascii(name, expected):
    assert slug(name) == expected


def test_zone_slug_other_scripts_never_invalid():
    got = slug("Кухня")   # HA's slugify transliterates; the test stub doesn't
    assert got and got.isascii() and got.isalnum()


# --- #68: zone counts as entities ---------------------------------------------

class _Publisher:
    def __init__(self, fail=None):
        self.published, self.retired, self.fail = {}, None, fail

    def publish(self, key, value, name, unit, attrs):
        if key == self.fail:
            raise ValueError("boom")
        self.published[key] = (value, name, unit, attrs)

    def retire(self, keep):
        self.retired = list(keep)


def _home_with(zones, publisher):
    hass = make_hass()
    hass.data["bps"]["layout"] = {"floor": [{"name": "F", "zones": [{"entity_id": z} for z in zones]}]}
    hass.data["bps_zone_count_sensors"] = publisher
    return hass


def test_zone_counts_publish_entities_with_ascii_ids():
    pub = _Publisher()
    hass = _home_with(["Küche", "Office"], pub)
    hass.states.async_set("sensor.bps_person_anna_zone", "Küche")
    ZoneCounts(Home(hass)).tick()
    assert set(pub.published) == {"kuche", "office"}
    value, name, unit, attrs = pub.published["kuche"]
    assert value == 1 and attrs["zone"] == "Küche" and attrs["known"] == ["anna"]
    assert name == "BPS people Küche" and unit == "people"
    assert pub.retired == ["kuche", "office"]
    # No plain states next to the entities.
    assert not [e for e in hass.states.d if e.startswith("sensor.bps_zone_")]


def test_one_bad_zone_does_not_stop_the_others():
    pub = _Publisher(fail="kuche")
    hass = _home_with(["Küche", "Office"], pub)
    ZoneCounts(Home(hass)).tick()
    assert "office" in pub.published


def test_blank_layout_never_retires_everything():
    pub = _Publisher()
    hass = _home_with([], pub)
    ZoneCounts(Home(hass)).tick()
    assert pub.retired is None


def test_without_the_platform_plain_states_still_work():
    hass = _home_with(["Küche"], None)
    hass.data.pop("bps_zone_count_sensors")
    ZoneCounts(Home(hass)).tick()
    assert hass.states.get("sensor.bps_zone_kuche").state == "0"


class _Entry:
    def __init__(self, entity_id, unique_id, platform="bps"):
        self.entity_id, self.unique_id, self.platform = entity_id, unique_id, platform
        self.device_id = None


class _Registry:
    def __init__(self, entries):
        self.entities = {e.entity_id: e for e in entries}

    def async_remove(self, entity_id):
        self.entities.pop(entity_id, None)

    def async_get(self, entity_id):
        return self.entities.get(entity_id)


def test_zone_count_sensor_has_unique_id_and_device():
    s = bps_sensor.ZoneCountSensor("kuche")
    assert s.unique_id == "zone_count_kuche" if hasattr(s, "unique_id") else s._attr_unique_id == "zone_count_kuche"
    assert s.entity_id == "sensor.bps_zone_kuche"
    assert s._attr_device_info["identifiers"] == {("bps", "global")}
    s.set(1, "BPS people Küche", "people", {})
    assert s._attr_has_entity_name and s._attr_name == "people Küche"   # HA adds "BPS"


def test_zone_count_sensors_add_once_update_and_retire(monkeypatch):
    reg = _Registry([
        _Entry("sensor.bps_zone_kuche", "zone_count_kuche"),
        _Entry("sensor.bps_zone_gone", "zone_count_gone"),
        _Entry("sensor.anna_bps_zone", "bps_zone_anna"),           # a tracker's sensor
        _Entry("sensor.x_distance_to_y", "zone_count_y", "bermuda"),
    ])
    monkeypatch.setattr(bps_sensor.er, "async_get", lambda hass: reg, raising=False)
    added = []
    mgr = bps_sensor.ZoneCountSensors(types.SimpleNamespace(), added.extend)
    mgr.publish("kuche", 1, "BPS people Küche", "people", {"zone": "Küche"})
    mgr.publish("kuche", 2, "BPS people Küche", "people", {"zone": "Küche"})
    assert len(added) == 1 and added[0]._attr_native_value == 2
    mgr.retire(["kuche"])
    assert set(reg.entities) == {"sensor.bps_zone_kuche", "sensor.anna_bps_zone", "sensor.x_distance_to_y"}


def test_tracker_cleanup_keeps_zone_count_entries():
    src = Path(bps_sensor.__file__).read_text(encoding="utf-8")
    assert "and not str(entry.unique_id or \"\").startswith(ZONE_COUNT_UID)" in src


# --- #71: receivers matched by MAC --------------------------------------------

def _cal(*slugs):
    return {"receivers": {s: {"floor": "F"} for s in slugs}, "all_placed_slugs": set(slugs)}


def _scanner(address, name, unique_id=None):
    return {"_is_scanner": True, "address": address, "name": name,
            "unique_id": unique_id or address, "address_wifi_mac": unique_id, "address_ble_mac": address}


def test_renamed_scanner_without_hardware_suffix_matches_by_mac():
    # Placed as "shelly_kitchen"; the Shelly is now called "Plug 3", no MAC tail.
    cal = _cal("shelly_kitchen", "nsp_hall")
    devices = {
        "aa": _scanner("aa:bb:cc:00:00:12", "plug3", "aa:bb:cc:00:00:10"),
        "bb": _scanner("11:22:33:44:55:66", "nsp_hall"),
    }
    macs = {"shelly_kitchen": {"aa:bb:cc:00:00:10"}}
    got = calibration._match_scanners(cal, devices, macs)
    assert got == {"aa:bb:cc:00:00:12": "shelly_kitchen", "11:22:33:44:55:66": "nsp_hall"}
    assert calibration._match_scanners(_cal("shelly_kitchen", "nsp_hall"), devices) == {"11:22:33:44:55:66": "nsp_hall"}


def test_mac_match_wins_over_a_name_that_moved():
    # The name "office" now belongs to another scanner than the one placed there.
    cal = _cal("office")
    devices = {
        "a": _scanner("aa:aa:aa:aa:aa:01", "office"),
        "b": _scanner("bb:bb:bb:bb:bb:01", "spare"),
    }
    got = calibration._match_scanners(cal, devices, {"office": {"bb:bb:bb:bb:bb:01"}})
    assert got == {"bb:bb:bb:bb:bb:01": "office"}


def test_receiver_macs_from_registry(monkeypatch):
    reg = _Registry([
        _Entry("sensor.watch_distance_to_shelly_kitchen", "abc_AA:BB:CC:00:00:10_range", "bermuda"),
        _Entry("sensor.phone_distance_to_shelly_kitchen", "def_aa:bb:cc:00:00:10_range", "bermuda"),
        _Entry("sensor.watch_distance_to_x", "abc_aa:bb:cc:00:00:20_range_raw", "bermuda"),
        _Entry("sensor.watch_distance_to_y", "abc_aa:bb:cc:00:00:30_range", "other"),
    ])
    import homeassistant.helpers.entity_registry as er
    monkeypatch.setattr(er, "async_get", lambda hass: reg, raising=False)
    assert bermuda_names.receiver_macs(object()) == {"shelly_kitchen": {"aa:bb:cc:00:00:10"}}


# --- #71: auto-calibration applies only confident results ---------------------

def _result(receivers, low=(), before=1.4):
    return {"receivers": receivers, "low_confidence": list(low), "error_factor_before": before}


def test_auto_apply_skips_garbage_samples():
    usable, why = calibration.auto_apply_plan(_result({"a": 1.1, "b": 0.9, "c": 1.0}, before=49.0), {})
    assert usable == {} and why


def test_auto_apply_skips_when_most_receivers_are_unsure():
    res = _result({"a": 0.2, "b": 3.3, "c": 1.0, "d": 1.1}, low=["a", "b", "c"])
    usable, why = calibration.auto_apply_plan(res, {})
    assert usable == {} and why


def test_auto_apply_keeps_unsure_receivers_previous_value():
    res = _result({"a": 1.2, "b": 0.8, "c": 1.0, "d": 3.0}, low=["d"])
    usable, why = calibration.auto_apply_plan(res, {"d": 1.05})
    assert why is None and usable == {"a": 1.2, "b": 0.8, "c": 1.0}


def test_auto_apply_nothing_moved():
    res = _result({"a": 1.2, "b": 0.8, "c": 1.0})
    assert calibration.auto_apply_plan(res, {"a": 1.2, "b": 0.8, "c": 1.0}) == ({}, None)


# --- #72: no Jinja template every second --------------------------------------

def test_tracking_loop_reads_sensors_without_a_template():
    src = Path(bps.__file__).read_text(encoding="utf-8")
    loop = src[src.index("async def update_tracked_entities"):src.index("def _bermuda_distance_sensor_ids")]
    assert "Template(" not in src and "async_render" not in loop
    assert "_bermuda_distance_sensor_ids(hass)" in loop
