"""Renaming a floor (issue #63): every place the name is a key moves together."""
import asyncio
import types
from pathlib import Path

import bps
import bps.storage as st
from bps import floor_rename as fr
from conftest import make_hass


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _layout():
    return {"floor": [
        {"name": "downstairs-01-light", "scale": 80.0, "receivers": [{"entity_id": "rx1"}],
         "zones": [{"entity_id": "Kitchen"}], "calibration": {"auto": True}},
        {"name": "Upstairs", "scale": 70.0, "receivers": [], "zones": []},
    ]}


# --- pure helpers -------------------------------------------------------------
def test_validate_accepts_a_new_name():
    assert fr.validate(_layout(), "downstairs-01-light", "  Downstairs ") == ("Downstairs", None)


def test_validate_matches_old_name_case_insensitively():
    assert fr.validate(_layout(), "DOWNSTAIRS-01-light", "Downstairs")[1] is None


def test_validate_allows_a_case_only_change():
    assert fr.validate(_layout(), "Upstairs", "upstairs") == ("upstairs", None)


def test_validate_rejects_bad_names():
    for bad in ("", "   ", "a/b", "a\\b", ".hidden", 'x"y', "x" * 61, "a:b"):
        assert fr.validate(_layout(), "Upstairs", bad)[0] is None, bad


def test_validate_rejects_clash_and_unknown_and_unchanged():
    assert "already a floor" in fr.validate(_layout(), "Upstairs", "DOWNSTAIRS-01-LIGHT")[1]
    assert "no floor" in fr.validate(_layout(), "Attic", "Loft")[1]
    assert "already the floor's name" in fr.validate(_layout(), "Upstairs", "Upstairs")[1]


def test_find_map_file():
    files = ["Upstairs.png", "downstairs-01-light.JPG", "other.webp"]
    assert fr.find_map_file(files, "Downstairs-01-Light") == "downstairs-01-light.JPG"
    assert fr.find_map_file(files, "Attic") is None


def test_rename_calibration_moves_every_key():
    cal = {
        "floor": "downstairs-01-light",
        "results": {"downstairs-01-light": {"floor": "downstairs-01-light", "pairs_used": 9},
                    "Upstairs": {"floor": "Upstairs"}},
        "applied": {"downstairs-01-light": {"rx1": 1.1}},
        "receivers": {"rx1": {"floor": "downstairs-01-light"}, "rx2": {"floor": "Upstairs"}},
    }
    assert fr.rename_calibration(cal, "downstairs-01-light", "Downstairs")
    assert cal["floor"] == "Downstairs"
    assert cal["results"]["Downstairs"] == {"floor": "Downstairs", "pairs_used": 9}
    assert "downstairs-01-light" not in cal["results"]
    assert cal["applied"] == {"Downstairs": {"rx1": 1.1}}
    assert cal["receivers"]["rx1"]["floor"] == "Downstairs"
    assert cal["receivers"]["rx2"]["floor"] == "Upstairs"


def test_rename_marks_including_cycles():
    marks = [{"floor": "downstairs-01-light", "cycles": [{"floor": "downstairs-01-light"}, {"floor": "Upstairs"}]},
             {"floor": "Upstairs", "cycles": []}]
    assert fr.rename_marks(marks, "downstairs-01-light", "Downstairs") == 1
    assert marks[0]["floor"] == "Downstairs"
    assert [c["floor"] for c in marks[0]["cycles"]] == ["Downstairs", "Upstairs"]
    assert marks[1]["floor"] == "Upstairs"


# --- the endpoint ---------------------------------------------------------------
class _Req:
    def __init__(self, hass, body):
        self.app = {"hass": hass}
        self._body = body

    async def json(self):
        return self._body


def _setup(tmp_path, monkeypatch):
    hass = make_hass(tmp_path)
    monkeypatch.setattr(bps, "can_configure", lambda *a, **k: True)
    maps = Path(hass.config.path("bps_maps"))
    maps.mkdir()
    (maps / "downstairs-01-light.png").write_bytes(b"img1")
    (maps / "Upstairs.png").write_bytes(b"img2")
    run(st.save_bps_data(hass, _layout()))
    cal = bps.get_calibration_state(hass)
    cal["results"] = {"downstairs-01-light": {"floor": "downstairs-01-light"}}
    cal["applied"] = {"downstairs-01-light": {"rx1": 1.2}}
    hass.data["bps"]["truth_marks"] = [{"floor": "downstairs-01-light", "cycles": []}]
    hass.data["bps"]["fp_refs"] = {"at": 0, "refs": {}}
    return hass, maps


def _post(hass, body):
    return run(bps.BPSRenameFloorAPI().post(_Req(hass, body)))


def test_endpoint_renames_everything(tmp_path, monkeypatch):
    hass, maps = _setup(tmp_path, monkeypatch)
    res = _post(hass, {"old": "downstairs-01-light", "new": "Downstairs"})
    assert res.status == 200, res.body_text
    assert res.json_body == {"name": "Downstairs", "file": "Downstairs.png"}
    assert sorted(p.name for p in maps.iterdir()) == ["Downstairs.png", "Upstairs.png"]
    assert (maps / "Downstairs.png").read_bytes() == b"img1"
    layout = st.get_bps_data(hass)
    assert [f["name"] for f in layout["floor"]] == ["Downstairs", "Upstairs"]
    assert layout["floor"][0]["zones"] == [{"entity_id": "Kitchen"}]   # content kept
    assert hass._store_backing["bps"]["floor"][0]["name"] == "Downstairs"  # persisted
    cal = bps.get_calibration_state(hass)
    assert list(cal["results"]) == ["Downstairs"] and list(cal["applied"]) == ["Downstairs"]
    assert hass._store_backing["bps_calibration_state"]["applied"] == {"Downstairs": {"rx1": 1.2}}
    assert hass.data["bps"]["truth_marks"][0]["floor"] == "Downstairs"
    assert "fp_refs" not in hass.data["bps"]


def test_endpoint_refuses_a_clash_and_changes_nothing(tmp_path, monkeypatch):
    hass, maps = _setup(tmp_path, monkeypatch)
    res = _post(hass, {"old": "downstairs-01-light", "new": "upstairs"})
    assert res.status == 400
    assert sorted(p.name for p in maps.iterdir()) == ["Upstairs.png", "downstairs-01-light.png"]
    assert st.get_bps_data(hass)["floor"][0]["name"] == "downstairs-01-light"


def test_endpoint_refuses_a_stray_image_with_the_new_name(tmp_path, monkeypatch):
    hass, maps = _setup(tmp_path, monkeypatch)
    (maps / "Downstairs.jpg").write_bytes(b"stray")
    res = _post(hass, {"old": "downstairs-01-light", "new": "Downstairs"})
    assert res.status == 409
    assert (maps / "downstairs-01-light.png").exists()
    assert st.get_bps_data(hass)["floor"][0]["name"] == "downstairs-01-light"


def test_endpoint_refuses_during_a_manual_calibration(tmp_path, monkeypatch):
    hass, _ = _setup(tmp_path, monkeypatch)
    cal = bps.get_calibration_state(hass)
    cal["state"], cal["mode"] = "sampling", "manual"
    assert _post(hass, {"old": "downstairs-01-light", "new": "Downstairs"}).status == 409


def test_endpoint_puts_the_image_back_if_the_layout_save_fails(tmp_path, monkeypatch):
    hass, maps = _setup(tmp_path, monkeypatch)

    async def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(bps, "save_bps_data", boom)
    res = _post(hass, {"old": "downstairs-01-light", "new": "Downstairs"})
    assert res.status == 500
    assert sorted(p.name for p in maps.iterdir()) == ["Upstairs.png", "downstairs-01-light.png"]


def test_endpoint_requires_admin(tmp_path, monkeypatch):
    hass, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(bps, "can_configure", lambda *a, **k: False)
    monkeypatch.setattr(bps, "denied", lambda: types.SimpleNamespace(status=403))
    assert _post(hass, {"old": "downstairs-01-light", "new": "Downstairs"}).status == 403
