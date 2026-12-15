"""Plain-Python tests for the Unreal manifest bridge (no Unreal needed)."""

import contextlib
import importlib.util
import io
import json
import tempfile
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

print("ALL UNREAL BRIDGE TESTS PASSED")
