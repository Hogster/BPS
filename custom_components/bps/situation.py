"""The situation around an event: what the house looked like when it happened.

Learning routines needs more than "who was where": the same person turns the
kitchen light on at 06:40 in December (dark) but not in June (light), puts on
music when alone but not when the kids are asleep. Each zone and action record
in the event log therefore carries a small ``ctx`` snapshot:

* ``sun``   sun elevation in degrees (sun.sun), rounded
* ``dark``  the sun is below the horizon
* ``wx``    weather condition (sunny, rainy, ...) and ``out`` the outdoor
            temperature, from the first weather entity that reports one
* ``lux``   light level in the zone, from an illuminance sensor in its HA area
* ``home``  persons at home (BPS persons and other HA persons), ``n`` how many

Time of day and weekday are not stored: they are in the record's timestamp.
Everything is read from states HA already has; nothing is fetched, and the
area -> light sensor map is cached, so it is cheap enough for every event.
"""
from __future__ import annotations

import time

LUX_MAP_S = 600            # rebuild the area -> illuminance sensor map this often
_lux_map = {"at": 0.0, "hass": None, "map": {}}
AWAY = (None, "", "unknown", "unavailable", "not_home", "away")
BAD = ("unknown", "unavailable", "")


def _num(value, digits=0):
    try:
        out = round(float(value), digits)
    except (TypeError, ValueError):
        return None
    return int(out) if digits == 0 else out


def weather(hass):
    """(condition, outdoor temperature) from the first usable weather entity."""
    for st in sorted(hass.states.async_all("weather"), key=lambda s: s.entity_id):
        if st.state in BAD:
            continue
        return st.state, _num(st.attributes.get("temperature"), 1)
    return None, None


def people_home(hass):
    """Object ids of persons that are home, sorted."""
    out = []
    for st in hass.states.async_all("person"):
        if st.state == "home":
            out.append(st.entity_id.split(".", 1)[1])
    return sorted(out)


def zone_lux(hass, home, zone):
    """Illuminance in the zone: a sensor in the zone's HA area (lowest id wins)."""
    if not zone:
        return None
    area = (home.zone(zone) or {}).get("area_id")
    if not area:
        return None
    for eid in _lux_sensors(hass).get(area, ()):
        st = hass.states.get(eid)
        if st is not None and st.state not in BAD:
            return _num(st.state)
    return None


def _lux_sensors(hass):
    """area_id -> illuminance sensor ids, cached (the registry lookups add up)."""
    now = time.monotonic()
    if _lux_map["hass"] is hass and now - _lux_map["at"] < LUX_MAP_S:
        return _lux_map["map"]
    from .rooms import area_of
    out = {}
    for st in sorted(hass.states.async_all("sensor"), key=lambda s: s.entity_id):
        if st.attributes.get("device_class") == "illuminance":
            area = area_of(hass, st.entity_id)
            if area:
                out.setdefault(area, []).append(st.entity_id)
    _lux_map.update(at=now, hass=hass, map=out)
    return out


def snapshot(hass, home=None, zone=None):
    """The ``ctx`` dict for an event record (keys left out when unknown)."""
    ctx = {}
    sun = hass.states.get("sun.sun")
    if sun is not None and sun.state not in BAD:
        elev = _num(sun.attributes.get("elevation"))
        if elev is not None:
            ctx["sun"] = elev
        ctx["dark"] = sun.state == "below_horizon"
    cond, temp = weather(hass)
    if cond:
        ctx["wx"] = cond
    if temp is not None:
        ctx["out"] = temp
    if home is not None and zone:
        try:
            lux = zone_lux(hass, home, zone)
        except Exception:   # registry not ready: the rest is still useful
            lux = None
        if lux is not None:
            ctx["lux"] = lux
    at_home = people_home(hass)
    ctx["home"] = at_home
    ctx["n"] = len(at_home)
    return ctx
