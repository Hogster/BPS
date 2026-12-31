"""Path-safety of the (unauthenticated) save_text file handling — audit #2.

_safe_maps_child is the single choke point that keeps client-supplied
filenames from escaping config/bps_maps; these lock its behaviour down, plus the
_write_save write-after-validate ordering.
"""
import asyncio
import io

import bps
from conftest import make_hass


MAPS = "/config/bps_maps"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _Dict(dict):
    """Stand-in for aiohttp's multidict form data (only .get is used)."""


class _Upload:
    def __init__(self, filename, data=b"img"):
        self.filename = filename
        self.file = io.BytesIO(data)


def child(name, exts=bps._ALLOWED_MAP_EXTS):
    return bps._safe_maps_child(MAPS, name, exts)


def test_plain_filename_is_contained():
    got = child("first_floor.png")
    assert got is not None
    assert got.name == "first_floor.png"
    assert str(got).replace("\\", "/").endswith("/config/bps_maps/first_floor.png")


def test_parent_traversal_is_stripped_to_basename():
    # '../' components are removed by Path(...).name, never escaping the dir.
    got = child("../../secret.png")
    assert got is not None and got.name == "secret.png"
    base = bps.Path(MAPS).resolve()
    assert got.parent == base


def test_absolute_path_is_neutralised():
    got = child("/etc/passwd.png")
    assert got is not None and got.name == "passwd.png"
    assert got.parent == bps.Path(MAPS).resolve()


def test_windows_absolute_path_is_neutralised():
    # Backslash form must not survive as a directory component either.
    got = child(r"C:\windows\system32\evil.png")
    assert got is None or got.parent == bps.Path(MAPS).resolve()


def test_disallowed_extension_rejected():
    assert child("payload.exe") is None
    assert child("script.html") is None
    assert child("bpsdata.txt") is None  # can't target the layout file


def test_allowed_image_extensions_accepted():
    for name in ("a.png", "b.jpg", "c.jpeg", "d.gif", "e.webp", "f.bmp", "g.svg"):
        assert child(name) is not None, name


def test_extension_check_is_case_insensitive():
    assert child("FLOOR.PNG") is not None


def test_empty_and_dot_names_rejected():
    assert child("") is None
    assert child(".") is None
    assert child("..") is None
    assert child(None) is None


def test_no_extension_filter_still_contains():
    # Without an extension allowlist the containment guarantee must still hold.
    got = bps._safe_maps_child(MAPS, "../../../x", None)
    assert got is not None and got.parent == bps.Path(MAPS).resolve()


# --- _write_save: map-image handling + layout goes to the store, not a file --- #
def _write(hass, maps, data, coords):
    return bps.BPSSaveAPIText()._write_save(hass, str(maps), data, coords)


def _layout(hass):
    return hass._store_backing.get("bps")


def test_bad_upload_leaves_layout_untouched(tmp_path):
    hass = make_hass(tmp_path)
    run(bps.save_bps_data(hass, {"floor": [{"name": "F"}]}))  # existing saved layout
    data = _Dict(new_floor="true", file=_Upload("evil.exe"))
    err = run(_write(hass, tmp_path, data, {"floor": []}))
    assert err is not None and err.status == 400
    # A rejected upload must not have replaced the stored layout.
    assert _layout(hass) == {"floor": [{"name": "F"}]}


def test_valid_new_floor_writes_map_and_stores_layout(tmp_path):
    hass = make_hass(tmp_path)
    data = _Dict(new_floor="true", file=_Upload("ground.png", b"PNGDATA"))
    err = run(_write(hass, tmp_path, data, {"floor": [1]}))
    assert err is None
    assert _layout(hass) == {"floor": [1]}                    # layout -> store
    assert (tmp_path / "ground.png").read_bytes() == b"PNGDATA"  # image -> www/


def test_protected_files_not_deletable(tmp_path):
    hass = make_hass(tmp_path)
    (tmp_path / "bps_calibration_state.json").write_text("{}")
    for name in ("bpsdata.txt", "../../bpsdata.txt", "bps_calibration_state.json"):
        err = run(_write(hass, tmp_path, _Dict(remove=name), {}))
        assert err is not None and err.status == 400, name
    assert (tmp_path / "bps_calibration_state.json").exists()


def test_existing_map_deletable_regardless_of_extension(tmp_path):
    # A map stored under any earlier-accepted extension must stay deletable —
    # the upload allowlist must not strand an existing floor (regression guard).
    hass = make_hass(tmp_path)
    for ext in (".jfif", ".tiff", ".png"):
        target = tmp_path / f"ground{ext}"
        target.write_bytes(b"img")
        err = run(_write(hass, tmp_path, _Dict(remove=f"ground{ext}"), {}))
        assert err is None, ext
        assert not target.exists(), ext


def test_jfif_upload_accepted(tmp_path):
    hass = make_hass(tmp_path)
    data = _Dict(new_floor="true", file=_Upload("attic.jfif", b"JPEG"))
    err = run(_write(hass, tmp_path, data, {"floor": [1]}))
    assert err is None
    assert (tmp_path / "attic.jfif").read_bytes() == b"JPEG"


def _all_views():
    """(class, url, requires_auth) for every HTTP view in every module.

    Read from the source rather than imported, so a module the test stubs
    can't load (config_flow) is still checked.
    """
    import ast
    views = []
    for path in sorted(bps.Path(bps.__file__).parent.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ClassDef):
                continue
            attrs = {
                t.id: st.value.value
                for st in node.body if isinstance(st, ast.Assign) and isinstance(st.value, ast.Constant)
                for t in st.targets if isinstance(t, ast.Name)
            }
            if isinstance(attrs.get("url"), str):
                views.append((f"{path.stem}.{node.name}", attrs["url"], attrs.get("requires_auth")))
    return views


def test_all_api_views_require_auth_static_stays_public():
    # Every view in every module must require auth, except the one static
    # /bps/{file} view the custom panel loads before it has a token (audit #1).
    # A new public route must be added here on purpose, never by accident.
    views = _all_views()
    assert len(views) >= 20, views
    assert any(name == "calibration.BPSCalibrationAPI" for name, _, _ in views)
    public = sorted(name for name, _, auth in views if auth is not True)
    assert public == ["__init__.BPSFrontendView"], public
    for name, url, _ in views:
        if name != "__init__.BPSFrontendView":
            assert url.startswith("/api/bps/"), f"{name} ({url})"


def test_delete_traversal_still_blocked(tmp_path):
    # Containment must still reject an attempt to escape the maps dir.
    hass = make_hass(tmp_path)
    maps = tmp_path / "bps_maps"
    maps.mkdir()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"x")
    run(_write(hass, maps, _Dict(remove="../secret.png"), {}))
    assert outside.exists()  # '../' collapsed to basename; the real file survives


# --- Map images are served only behind auth (no longer public via /local/) ---
class _Req:
    def __init__(self, hass):
        self.app = {"hass": hass}


def test_map_image_view_requires_auth():
    assert bps.BPSMapImageAPI.requires_auth is True
    assert bps.BPSMapImageAPI.url == "/api/bps/map/{filename}"


def test_map_image_view_serves_file_from_private_dir(tmp_path):
    hass = make_hass(tmp_path)
    maps = tmp_path / "bps_maps"
    maps.mkdir()
    (maps / "first floor.png").write_bytes(b"png")
    res = run(bps.BPSMapImageAPI().get(_Req(hass), "first floor.png"))
    assert res.status == 200
    assert bps.Path(res.path) == (maps / "first floor.png").resolve()
    assert res.headers["Cache-Control"].startswith("private")
    assert "sandbox" in res.headers["Content-Security-Policy"]


def test_map_image_view_never_reads_outside_maps_dir(tmp_path):
    hass = make_hass(tmp_path)
    (tmp_path / "bps_maps").mkdir()
    (tmp_path / "secret.png").write_bytes(b"x")
    res = run(bps.BPSMapImageAPI().get(_Req(hass), "../secret.png"))
    assert res.status == 404          # collapsed to bps_maps/secret.png, which isn't there
    res = run(bps.BPSMapImageAPI().get(_Req(hass), "notes.txt"))
    assert res.status == 400          # not an image extension


def test_map_image_view_ignores_old_public_folder(tmp_path):
    hass = make_hass(tmp_path)
    (tmp_path / "bps_maps").mkdir()
    old = tmp_path / "www" / "bps_maps"
    old.mkdir(parents=True)
    (old / "home.png").write_bytes(b"x")
    res = run(bps.BPSMapImageAPI().get(_Req(hass), "home.png"))
    assert res.status == 404


def test_map_urls_point_at_authenticated_view(tmp_path):
    hass = make_hass(tmp_path)
    maps = tmp_path / "bps_maps"
    maps.mkdir()
    (maps / "Main floor.png").write_bytes(b"x")
    assert bps._map_urls(hass) == {"Main floor": "/api/bps/map/Main%20floor.png"}


def test_frontend_view_serves_only_bundled_files(tmp_path):
    """The route has no login, and aiohttp decodes %2F inside {file_name}."""
    secret = tmp_path / "secrets.yaml"
    secret.write_text("x: 1", encoding="utf-8")
    view = bps.BPSFrontendView()
    for name in (str(secret), "/etc/passwd", "../manifest.json", "..", ".", "",
                 "./script.js", "sub/../script.js", r"..\manifest.json",
                 str(bps.FRONTEND_PATH / "script.js"), "missing.js"):
        assert run(view.get(None, name)).status == 404, name


def test_frontend_view_serves_every_bundled_file():
    view = bps.BPSFrontendView()
    for name in ("bps-panel.js", "bps-map-card.js", "script.js", "i18n.js", "index.html",
                 "style.css", "bpsstyle.css", "person.svg", "beacon.svg"):
        got = run(view.get(None, name))
        assert got.status == 200 and bps.Path(got.path) == bps.FRONTEND_PATH / name
        assert got.headers["Cache-Control"] == "no-cache"


def test_icon_upload_refuses_non_images(tmp_path, monkeypatch):
    monkeypatch.setattr(bps, "can_configure", lambda hass, request: True)
    hass = make_hass(tmp_path)
    (tmp_path / "www" / "bps_icons").mkdir(parents=True)

    class Req:
        app = {"hass": hass}

        def __init__(self, name):
            self.name = name

        async def post(self):
            return {"icon": _Upload(self.name)}

    view = bps.BPSUploadTrackerIconAPI()
    assert run(view.post(Req("page.html"))).status == 400
    assert run(view.post(Req("noext"))).status == 400
    assert run(view.post(Req("me.PNG"))).status == 200
