"""Plain-Python tests for the Unreal manifest bridge (no Unreal needed)."""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "geprep_bridge",
    ROOT / "bridges" / "unreal" / "geprep_bridge.py",
)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


def check(condition, message):
    if not condition:
        raise AssertionError(message)

    print(f"PASS: {message}")


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    exports = root / "exports"
    exports.mkdir()
    blend = root / "project.blend"
    blend.write_text("", encoding="utf-8")
    glb = exports / "Cube.glb"
    glb.write_text("", encoding="utf-8")
    fallback = exports / "Fallback.glb"
    fallback.write_text("", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "blend_file": str(root / "missing.blend"),
        "blend_file_rel": "../project.blend",
        "export_folder": str(exports),
        "files": [
            {
                "path": str(glb),
                "rel": "Cube.glb",
                "status": "EXPORTED",
            },
            {
                "path": str(exports / "missing.glb"),
                "rel": "Fallback.glb",
                "status": "EXPORTED",
            },
            {
                "path": str(glb),
                "rel": "Cube.glb",
                "status": "EXPORTED",
            },
            {
                "path": str(exports / "Failed.glb"),
                "rel": "Failed.glb",
                "status": "FAILED",
            },
        ],
    }

    check(
        bridge.resolve_blend_file(manifest) == blend,
        "A missing blend_file falls back to export_folder / blend_file_rel",
    )
    check(
        bridge.resolve_glb_files(manifest) == [glb.resolve(), fallback.resolve()],
        "Exported files are resolved, deduplicated, and failed files are skipped",
    )

    manifest_path = root / "geprep.manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    check(
        bridge.load_manifest(manifest_path)["blend_file_rel"]
        == "../project.blend",
        "A manifest can be loaded from disk",
    )

    newer_manifest = root / "newer.json"
    newer_manifest.write_text(
        json.dumps({"schema_version": 99}),
        encoding="utf-8",
    )

    try:
        bridge.load_manifest(newer_manifest)
        raise AssertionError("no error")
    except ValueError as error:
        check(
            "newer" in str(error),
            "A manifest with a newer schema version is refused",
        )

    # ---------------------------------------------------- cross-OS sync
    foreign_root = root / "foreign-machine-not-synced"
    synced = root / "synced-bundle"
    synced_exports = synced / "exports"
    synced_exports.mkdir(parents=True)
    synced_blend = synced / "project.blend"
    synced_blend.write_text("", encoding="utf-8")
    synced_glb = synced_exports / "Cube.glb"
    synced_glb.write_text("", encoding="utf-8")
    synced_manifest = {
        "schema_version": 1,
        "blend_file": str(foreign_root / "project.blend"),
        "blend_file_rel": "../project.blend",
        "export_folder": str(foreign_root / "exports"),
        "files": [
            {
                "path": str(foreign_root / "exports" / "Cube.glb"),
                "rel": "Cube.glb",
                "status": "EXPORTED",
            },
        ],
    }
    synced_manifest_path = synced_exports / "geprep.manifest.json"
    synced_manifest_path.write_text(
        json.dumps(synced_manifest),
        encoding="utf-8",
    )

    check(
        bridge.resolve_blend_file(synced_manifest) is None
        and bridge.resolve_glb_files(synced_manifest) == [],
        "Foreign absolute paths do not resolve without a manifest folder",
    )
    check(
        bridge.resolve_blend_file(
            synced_manifest,
            manifest_dir=synced_exports,
        )
        == synced_blend.resolve(),
        "A synced manifest resolves its blend file from the manifest folder",
    )
    check(
        bridge.resolve_glb_files(
            synced_manifest,
            manifest_dir=synced_exports,
        )
        == [synced_glb.resolve()],
        "A synced manifest resolves its GLBs from the manifest folder",
    )
    output = io.StringIO()

    with contextlib.redirect_stdout(output):
        exit_code = bridge.main([str(synced_manifest_path)])

    printed = output.getvalue()
    check(
        exit_code == 0
        and str(synced_blend.resolve()) in printed
        and str(synced_glb.resolve()) in printed,
        "The command line resolves local files from the manifest folder",
    )

    # ------------------------------------------------- path traversal
    outside = root / "outside.glb"
    outside.write_text("", encoding="utf-8")
    hostile = {
        "schema_version": 1,
        "export_folder": str(exports),
        "files": [
            {"rel": "../outside.glb", "status": "EXPORTED"},
            {"rel": "sub/../../outside.glb", "status": "EXPORTED"},
            {"rel": "..\\outside.glb", "status": "EXPORTED"},
            {"rel": str(outside), "status": "EXPORTED"},
        ],
    }
    check(
        bridge.resolve_glb_files(hostile, manifest_dir=exports) == [],
        "Relative GLB paths that leave the export folder are ignored",
    )
    check(
        bridge.resolve_inside(exports, "Cube.glb") == glb.resolve()
        and bridge.resolve_inside(exports, "") is None
        and bridge.resolve_inside(exports, None) is None,
        "Plain relative GLB paths still resolve inside the folder",
    )
    check(
        bridge.resolve_blend_file(
            {"blend_file_rel": str(blend)},
            manifest_dir=exports,
        )
        is None,
        "An absolute blend_file_rel is refused",
    )

    # ---------------------------------------------------------- Blender
    calls = []

    def fake_which(name):
        calls.append(name)
        return "/fake/blender" if name == "blender" else None

    found = bridge.get_default_blender_exe(
        platform="win32",
        roots=[],
        which=fake_which,
    )
    check(
        found == "/fake/blender" and calls and calls[0] == "blender",
        "shutil.which('blender') is checked before scanning install folders",
    )

    win = root / "win"
    older = win / "Blender 5.3" / "blender.exe"
    newer = win / "Blender 5.10" / "blender.exe"
    nested = win / "Blender Foundation" / "Blender 5.4" / "blender.exe"

    for path in (older, newer, nested):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    check(
        bridge.get_default_blender_exe(
            platform="win32",
            roots=[win],
            which=lambda name: None,
        )
        == str(newer),
        "Numeric versions compare correctly, so Blender 5.10 beats 5.3",
    )
    check(
        bridge.version_tuple(newer) == (5, 10),
        "A Windows version tuple ignores unrelated parent numbers",
    )

    mac = root / "user2" / "Applications"
    mac_old = mac / "Blender 5.3.app" / "Contents" / "MacOS" / "Blender"
    mac_new = mac / "Blender 5.10.app" / "Contents" / "MacOS" / "Blender"
    mac_nested = mac / "Blender 5.9" / "Blender.app" / "Contents" / "MacOS" / "Blender"

    for path in (mac_old, mac_new, mac_nested):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    check(
        bridge.version_tuple(mac_new) == (5, 10)
        and bridge.version_tuple(mac_nested) == (5, 9),
        "macOS .app layouts read the Blender version, not the user2 parent",
    )
    check(
        bridge.version_tuple(
            "/home/user2/Applications/Blender.app/Contents/MacOS/Blender",
        )
        == (),
        "An unversioned macOS app bundle does not read numbers from its parents",
    )
    check(
        bridge.get_default_blender_exe(
            platform="darwin",
            roots=[mac],
            which=lambda name: None,
        )
        == str(mac_new),
        "macOS .app versions sort numerically, so 5.10 beats 5.9 and 5.3",
    )

# ------------------------------------------------- hostile manifest hardening
with tempfile.TemporaryDirectory() as folder:
    hroot = Path(folder).resolve()
    hexports = hroot / "exports"
    hexports.mkdir()
    hmanifest_dir = hroot / "manifests"
    hmanifest_dir.mkdir()

    good_local = hmanifest_dir / "Local.glb"
    good_local.write_bytes(b"local")
    other_in_base = hexports / "Other.glb"
    other_in_base.write_bytes(b"other")

    outside_dir = hroot / "outside"
    outside_dir.mkdir()
    outside_glb = outside_dir / "Outside.glb"
    outside_glb.write_bytes(b"outside")

    inside_txt = hexports / "notes.txt"
    inside_txt.write_text("not a glb", encoding="utf-8")

    outside_link = hmanifest_dir / "Linked.glb"
    try:
        outside_link.symlink_to(outside_glb)
    except OSError:
        outside_link = None

    def rejects_load(label, raw_text):
        p = hroot / f"hostile_{abs(hash(label))}.json"
        p.write_text(raw_text, encoding="utf-8")
        try:
            bridge.load_manifest(p)
        except (TypeError, ValueError):
            check(True, label)
        else:
            raise AssertionError(f"load_manifest accepted {label}")

    base_json = {"schema_version": 1, "files": []}
    for bad_version in (True, False, 0, -1, None, "1"):
        doc = dict(base_json, schema_version=bad_version)
        rejects_load(
            f"load_manifest rejects schema_version {bad_version!r}",
            json.dumps(doc),
        )

    for bad_files in (None, {}, "x", [1], [None]):
        doc = {"schema_version": 1, "files": bad_files}
        rejects_load(
            f"load_manifest rejects files={bad_files!r}",
            json.dumps(doc),
        )

    rejects_load(
        "load_manifest rejects missing schema_version",
        json.dumps({"files": []}),
    )
    rejects_load(
        "load_manifest rejects missing files",
        json.dumps({"schema_version": 1}),
    )

    for constant in ("NaN", "Infinity", "-Infinity"):
        rejects_load(
            f"load_manifest rejects {constant} token",
            '{"schema_version": 1, "unit_scale": ' + constant + ', "files": []}',
        )

    for bad_entry in (
        {"path": 123, "status": "EXPORTED"},
        {"path": True, "status": "EXPORTED"},
        {"path": "bad\x00name.glb", "status": "EXPORTED"},
        {"rel": "bad\x00name.glb", "status": "EXPORTED"},
        {"rel": 42, "status": "EXPORTED"},
        {"path": "/tmp/x.glb", "status": 7},
    ):
        rejects_load(
            f"load_manifest rejects bad entry {bad_entry!r}",
            json.dumps({"schema_version": 1, "files": [bad_entry]}),
        )

    for bad_rel in (
        "\x00bad.glb",
        "bad\x00.glb",
        "C:/evil.glb",
        "C:evil.glb",
        "D:\\evil.glb",
        "\\\\server\\share\\x.glb",
        123,
        True,
    ):
        check(
            bridge.clean_relative(bad_rel) is None
            and bridge.resolve_inside(hexports, bad_rel) is None,
            f"clean_relative/resolve_inside refuse {bad_rel!r}",
        )

    hostile_resolve = {
        "schema_version": 1,
        "export_folder": str(hexports),
        "files": [
            {"path": str(outside_glb), "status": "EXPORTED"},
            {"path": "/etc/hostname", "status": "EXPORTED"},
            {"path": 123, "status": "EXPORTED"},
            {"path": "bad\x00.glb", "status": "EXPORTED"},
            {"rel": "bad\x00.glb", "status": "EXPORTED"},
            {"rel": str(other_in_base), "status": "EXPORTED"},
            {"rel": "notes.txt", "status": "EXPORTED"},
            {"path": str(other_in_base), "status": "SKIPPED"},
            {"path": str(other_in_base)},
            {"rel": "C:/evil.glb", "status": "EXPORTED"},
            {"rel": "../outside/Outside.glb", "status": "EXPORTED"},
        ] + (
            [{"rel": "Linked.glb", "status": "EXPORTED"}]
            if outside_link is not None
            else []
        ),
    }
    check(
        bridge.resolve_glb_files(hostile_resolve, manifest_dir=hmanifest_dir) == [],
        "resolve_glb_files refuses foreign paths, non-GLB, NUL, non-EXPORTED, bad status and symlink escapes",
    )

    preferred = {
        "schema_version": 1,
        "export_folder": str(hexports),
        "files": [
            {
                "path": str(other_in_base),
                "rel": "Local.glb",
                "status": "EXPORTED",
            }
        ],
    }
    check(
        bridge.resolve_glb_files(preferred, manifest_dir=hmanifest_dir)
        == [good_local.resolve()],
        "manifest_dir + rel is preferred over a different absolute path inside another base",
    )

    # Fake Unreal import API to verify replace_existing defaults and flags.
    created_tasks = []

    class FakeTask:
        def __init__(self):
            self.imported_object_paths = []
            created_tasks.append(self)

    fake_unreal = types.ModuleType("unreal")
    fake_unreal.AssetImportTask = FakeTask

    class FakeTools:
        def import_asset_tasks(self, tasks):
            for task in tasks:
                task.imported_object_paths.append(
                    "/Game/GEPrep/" + Path(task.filename).stem
                )

    fake_unreal.AssetToolsHelpers = types.SimpleNamespace(
        get_asset_tools=lambda: FakeTools()
    )
    previous_unreal = sys.modules.get("unreal")
    sys.modules["unreal"] = fake_unreal

    try:
        bridge.import_glb_files([str(good_local)])
        check(
            created_tasks[-1].replace_existing is False
            and created_tasks[-1].save is True,
            "import_glb_files defaults replace_existing to False",
        )

        bridge.import_glb_files([str(good_local)], replace_existing=True)
        check(
            created_tasks[-1].replace_existing is True,
            "import_glb_files honors explicit replace_existing=True",
        )

        manifest_doc = {
            "schema_version": 1,
            "files": [
                {"rel": "Local.glb", "status": "EXPORTED"},
                {"path": str(outside_glb), "status": "EXPORTED"},
            ],
        }
        mp = hmanifest_dir / "geprep.manifest.json"
        mp.write_text(json.dumps(manifest_doc), encoding="utf-8")

        before = len(created_tasks)
        bridge.import_manifest(mp)
        new_tasks = created_tasks[before:]
        check(
            len(new_tasks) == 1
            and new_tasks[0].filename == str(good_local.resolve())
            and new_tasks[0].replace_existing is False,
            "import_manifest defaults replace_existing to False and imports only safe GLBs",
        )
    finally:
        if previous_unreal is None:
            sys.modules.pop("unreal", None)
        else:
            sys.modules["unreal"] = previous_unreal

print("ALL UNREAL BRIDGE TESTS PASSED")
