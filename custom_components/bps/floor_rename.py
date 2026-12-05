"""Rename a floor everywhere its name is used as a key (issue #63).

A floor's name is its identity: the floor-plan image is stored as
``<name>.<ext>`` in config/bps_maps, the layout keys the floor by ``name``,
the calibration state keys its solves and applied corrections by it, and
truth marks record which floor they were made on. Renaming means moving all
of those together. Pure functions here; the HTTP view in ``__init__`` does
the I/O under the layout lock.

Names compare case- and whitespace-insensitively, like everywhere else in
BPS (panel, card, calibration).
"""
import re
from pathlib import Path

NAME_MAX = 60
# The name becomes a file name: no path separators, no characters Windows or
# a Samba share would choke on, no control characters, no leading dot.
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


def norm(value) -> str:
    return str(value or "").strip().lower()


def same(a, b) -> bool:
    return norm(a) == norm(b)


def find_floor(layout, name):
    for floor in (layout or {}).get("floor") or []:
        if isinstance(floor, dict) and same(floor.get("name"), name):
            return floor
    return None


def validate(layout, old, new):
    """Return (clean new name, None) or (None, error message for the user)."""
    new = str(new or "").strip()
    if not new:
        return None, "Enter a name for the floor."
    if len(new) > NAME_MAX:
        return None, f"Keep the name under {NAME_MAX} characters."
    if new.startswith(".") or _BAD_CHARS.search(new):
        return None, 'The name can\'t contain / \\ : * ? " < > | or start with a dot.'
    if find_floor(layout, old) is None:
        return None, f'There is no floor named "{old}".'
    if new == str(old).strip():
        return None, "That is already the floor's name."
    clash = find_floor(layout, new)
    if clash is not None and not same(clash.get("name"), old):
        return None, f'There is already a floor named "{clash.get("name")}".'
    return new, None


def find_map_file(file_names, name):
    """The image file in bps_maps that belongs to floor `name`, or None."""
    for file_name in sorted(file_names or []):
        if same(Path(file_name).stem, name):
            return file_name
    return None


def rename_layout(layout, old, new) -> bool:
    floor = find_floor(layout, old)
    if floor is None:
        return False
    floor["name"] = new
    return True


def _rekey(mapping, old, new):
    """Move mapping[old] (matched normalized) to mapping[new]; True if moved."""
    if not isinstance(mapping, dict):
        return False
    moved = False
    for key in [k for k in mapping if same(k, old)]:
        value = mapping.pop(key)
        if isinstance(value, dict) and "floor" in value:
            value["floor"] = new
        mapping[new] = value
        moved = True
    return moved


def rename_calibration(cal, old, new) -> bool:
    """Rename the floor in the live calibration state (results, applied
    corrections, the receiver map and a manual run's floor)."""
    if not isinstance(cal, dict):
        return False
    changed = _rekey(cal.get("results"), old, new)
    changed = _rekey(cal.get("applied"), old, new) or changed
    if cal.get("floor") is not None and same(cal.get("floor"), old):
        cal["floor"] = new
        changed = True
    for info in (cal.get("receivers") or {}).values():
        if isinstance(info, dict) and same(info.get("floor"), old):
            info["floor"] = new
            changed = True
    return changed


def rename_marks(marks, old, new) -> int:
    """Rename the floor on truth marks (and their per-cycle rows)."""
    count = 0
    for mark in marks or []:
        if not isinstance(mark, dict):
            continue
        if same(mark.get("floor"), old):
            mark["floor"] = new
            count += 1
        for row in mark.get("cycles") or []:
            if isinstance(row, dict) and same(row.get("floor"), old):
                row["floor"] = new
    return count
