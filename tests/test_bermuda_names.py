"""One name per Bermuda device, however its distance sensors are named (issue #66)."""
import sys
import types

import bps
from bps import bermuda_names as bn
from bps import sensor as bps_sensor

MAC = ["aa:bb:cc:dd:ee:0%d" % i for i in range(1, 6)]


def _e(entity_id, device_id, mac, raw=False, platform="bermuda"):
    uid = f"devuid_{mac}_range" + ("_raw" if raw else "")
    return types.SimpleNamespace(entity_id=entity_id, unique_id=uid, device_id=device_id, platform=platform)


# Thomas's install: the phone's sensor for the newest receiver got a doubled prefix.
ENTRIES = [
    _e("sensor.thomas_telefon_ble_distance_to_bluetooth_proxy_1", "dev_phone", MAC[0]),
    _e("sensor.thomas_telefon_ble_distance_to_bluetooth_proxy_2", "dev_phone", MAC[1]),
    _e("sensor.thomas_apple_watch_distance_to_bluetooth_proxy_1", "dev_watch", MAC[0]),
    _e("sensor.thomas_thomas_telefon_ble_distance_to_bt_proxy_4", "dev_phone", MAC[3]),
    _e("sensor.thomas_thomas_apple_watch_distance_to_bt_proxy_4", "dev_watch", MAC[3]),
    _e("sensor.thomas_telefon_ble_unfiltered_distance_to_bt_proxy_4", "dev_phone", MAC[3], raw=True),
    _e("sensor.radar_distance_to_detection_object", "dev_radar", MAC[4], platform="esphome"),
]


def _tuples(entries):
    return [(e.entity_id, e.unique_id, e.device_id) for e in entries if e.platform == "bermuda"]


def test_build_maps_a_renamed_devices_new_sensors_to_its_old_name():
    alias, entity_for = bn.build(_tuples(ENTRIES))
    assert alias == {"thomas_thomas_telefon_ble": "thomas_telefon_ble",
                     "thomas_thomas_apple_watch": "thomas_apple_watch"}
    assert entity_for[("thomas_telefon_ble", "bt_proxy_4")] == "sensor.thomas_thomas_telefon_ble_distance_to_bt_proxy_4"
    assert ("thomas_telefon_ble", "bluetooth_proxy_1") not in entity_for   # its own id already says so


def test_build_changes_nothing_for_consistent_names():
    alias, entity_for = bn.build(_tuples(ENTRIES[:3]))
    assert alias == {} and entity_for == {}


class _Reg:
    def __init__(self, entries):
        self.entities = {e.entity_id: e for e in entries}

    def async_get(self, entity_id):
        return self.entities.get(entity_id)


class _State:
    def __init__(self, entity_id, state, unit="m"):
        self.entity_id, self.state = entity_id, state
        self.attributes = {"unit_of_measurement": unit}


def _hass(monkeypatch, entries=ENTRIES, states=None):
    reg = _Reg(entries)
    monkeypatch.setattr(sys.modules["homeassistant.helpers.entity_registry"], "async_get",
                        lambda h: reg, raising=False)
    monkeypatch.setattr(bps.er, "async_get", lambda h: reg, raising=False)
    monkeypatch.setattr(bps_sensor.er, "async_get", lambda h: reg, raising=False)
    monkeypatch.setattr(bps.bermuda_source, "async_known", lambda h: None)
    monkeypatch.setattr(bps_sensor.bermuda_source, "async_tracked", lambda h: None)
    st = {s.entity_id: s for s in (states or [])}
    hass = types.SimpleNamespace(data={})
    hass.states = types.SimpleNamespace(
        get=st.get,
        async_all=lambda domain=None: [s for e, s in st.items() if domain is None or e.startswith(domain + ".")])
    return hass


def test_split_and_entity_for(monkeypatch):
    hass = _hass(monkeypatch)
    assert bn.split(hass, "sensor.thomas_thomas_telefon_ble_distance_to_bt_proxy_4") == ("thomas_telefon_ble", "bt_proxy_4")
    assert bn.split(hass, "sensor.kitchen_light") == (None, None)
    assert bn.entity_for(hass, "thomas_telefon_ble", "bt_proxy_4") == "sensor.thomas_thomas_telefon_ble_distance_to_bt_proxy_4"
    assert bn.entity_for(hass, "thomas_telefon_ble", "bluetooth_proxy_1") == "sensor.thomas_telefon_ble_distance_to_bluetooth_proxy_1"


def test_no_ghost_tracked_device(monkeypatch):
    states = [_State(e.entity_id, "2.5") for e in ENTRIES if "unfiltered" not in e.entity_id]
    hass = _hass(monkeypatch, states=states)
    found = sorted(bps_sensor.get_filtered_entities(hass))
    assert found == ["thomas_apple_watch", "thomas_telefon_ble"]   # the radar isn't Bermuda's


def test_receiver_radii_read_the_renamed_sensor(monkeypatch):
    states = [_State("sensor.thomas_thomas_telefon_ble_distance_to_bt_proxy_4", "3.0")]
    hass = _hass(monkeypatch, states=states)
    rx = {"entity_id": "bt_proxy_4", "cords": {"x": 0, "y": 0}}
    data = {"floor": [{"name": "Nere", "scale": 10.0, "receivers": [rx], "zones": []}]}
    monkeypatch.setattr(bps, "_direct_readings", lambda h: None)
    import asyncio
    asyncio.run(bps.update_receiver_radii(hass, {"entity": "thomas_telefon_ble", "data": data}))
    assert rx.get("distance") is not None and abs(float(rx["distance"]) - 3.0) < 0.5


def test_new_sensor_is_seen_at_once_not_after_the_cache_expires(monkeypatch):
    hass = _hass(monkeypatch, entries=ENTRIES[:3])
    assert bn.canonical(hass, "thomas_thomas_telefon_ble") == "thomas_thomas_telefon_ble"
    _hass(monkeypatch)   # the registry gains the new receiver's sensors
    assert bn.canonical(hass, "thomas_thomas_telefon_ble") == "thomas_thomas_telefon_ble"   # cached
    bn.forget(hass)      # what the new-sensor listener does
    assert bn.canonical(hass, "thomas_thomas_telefon_ble") == "thomas_telefon_ble"
