"""One name per Bermuda device, however its distance sensors are named (issue #66).

BPS knows a tracked device by the prefix of Bermuda's distance sensors:
``sensor.<prefix>_distance_to_<receiver>``. Entity ids are frozen when an
entity is created, though, so after a device rename the sensors for a *new*
receiver get a different prefix than the old ones (e.g. ``thomas_telefon_ble``
for the old receivers, ``thomas_thomas_telefon_ble`` for the new one). Read
as text, that is two devices, each heard by only some of the receivers.

The entity registry knows better: every distance sensor belongs to one
Bermuda device. Here all of a device's sensors are grouped and the device gets
one canonical prefix: that of its oldest sensor (registry order), so the name
BPS already uses stays put when a receiver is added. Every other prefix of
that device becomes an alias.

``split`` and ``entity_for`` are what the rest of BPS uses instead of cutting
entity ids at ``_distance_to_`` or gluing them together.
"""
from __future__ import annotations

import re
import time

DISTANCE_TO = "_distance_to_"
# Bermuda's per-receiver distance sensor: <device uid>_<receiver MAC>_range
# (the unfiltered twin ends in _range_raw and is left out).
PER_RECEIVER = re.compile(r"_([0-9a-f]{2}:){5}[0-9a-f]{2}_range$", re.IGNORECASE)
TTL_S = 30.0
_CACHE = "bps_bermuda_names"


def _cut(entity_id):
    """('prefix', 'slug') of a distance sensor id, or None."""
    object_id = str(entity_id or "").split(".", 1)[-1]
    if DISTANCE_TO not in object_id:
        return None
    prefix, slug = object_id.split(DISTANCE_TO, 1)
    return (prefix, slug) if prefix and slug else None


def build(entries):
    """Aliases from registry entries.

    ``entries`` are (entity_id, unique_id, device_id) of the bermuda
    platform, in registry order. Returns ({prefix: canonical prefix} for
    every prefix that is an alias, {(canonical prefix, slug): entity_id}
    for every sensor whose own id does not spell that pair).
    """
    canonical_of_device, alias, entity_for = {}, {}, {}
    rows = []
    for entity_id, unique_id, device_id in entries:
        cut = _cut(entity_id)
        if cut is None or not device_id or not PER_RECEIVER.search(str(unique_id or "")):
            continue
        prefix, slug = cut
        canonical = canonical_of_device.setdefault(device_id, prefix)
        rows.append((entity_id, prefix, slug, canonical))
    for entity_id, prefix, slug, canonical in rows:
        if prefix != canonical:
            alias[prefix] = canonical
            entity_for.setdefault((canonical, slug), entity_id)
    return alias, entity_for


def _maps(hass):
    data = getattr(hass, "data", None)
    cache = data.setdefault(_CACHE, {"at": None, "maps": ({}, {})}) if isinstance(data, dict) else {"at": None}
    now = time.monotonic()
    if cache["at"] is not None and now - cache["at"] <= TTL_S:
        return cache["maps"]
    try:
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415
        reg = er.async_get(hass)
        entries = [(e.entity_id, e.unique_id, e.device_id) for e in reg.entities.values()
                   if e.platform == "bermuda" and DISTANCE_TO in e.entity_id]
        maps = build(entries)
    except Exception:   # registry not ready: names as written, like before
        maps = ({}, {})
    cache["at"], cache["maps"] = now, maps
    return maps


def canonical(hass, prefix):
    """The name BPS uses for the device whose sensors carry ``prefix``."""
    return _maps(hass)[0].get(prefix, prefix)


def split(hass, entity_id):
    """(canonical device prefix, receiver slug) of a distance sensor, or (None, None)."""
    cut = _cut(entity_id)
    if cut is None:
        return None, None
    return canonical(hass, cut[0]), cut[1]


def entity_for(hass, device, slug):
    """The distance sensor for this device and receiver, whatever its id says."""
    return _maps(hass)[1].get((device, slug)) or f"sensor.{device}{DISTANCE_TO}{slug}"


def receiver_macs(hass):
    """{receiver slug: {scanner MAC, ...}} read from the distance sensors'
    unique ids (``<device>_<scanner MAC>_range``).

    The receiver slug in a sensor id is frozen when Bermuda creates it, while
    the scanner's name follows renames; the MAC in the unique id is the one
    stable link between a placed receiver and the scanner in dump_devices.
    """
    out = {}
    try:
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415
        entries = list(er.async_get(hass).entities.values())
    except Exception:
        return out
    for e in entries:
        if e.platform != "bermuda":
            continue
        cut = _cut(e.entity_id)
        m = PER_RECEIVER.search(str(e.unique_id or ""))
        if cut is None or m is None:
            continue
        mac = m.group(0)[1:-len("_range")].lower()
        out.setdefault(cut[1], set()).add(mac)
    return out


def forget(hass):
    """Drop the cache (tests, or right after the registry changed)."""
    data = getattr(hass, "data", None)
    if isinstance(data, dict):
        data.pop(_CACHE, None)
