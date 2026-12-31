"""Plain-Python tests for operations/manifest.py (no Blender needed)."""

import importlib.util
import json
import os
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2] / "geprep"

# ---------------------------------------------------------------- fakes
fake_bpy = types.ModuleType("bpy")
fake_bpy.data = SimpleNamespace(filepath="")


def fake_abspath(path):
    text = os.fspath(path)

    if text.startswith("//"):
        base = os.path.dirname(fake_bpy.data.filepath)
        return os.path.join(base, text[2:])

    return os.path.abspath(text)


fake_bpy.path = SimpleNamespace(abspath=fake_abspath)
sys.modules["bpy"] = fake_bpy

spec = importlib.util.spec_from_file_location(
    "manifest_ops",
    ROOT / "operations" / "manifest.py",
)
manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manifest)


def check(condition, message):
    if not condition:
        raise AssertionError(message)

    print(f"PASS: {message}")


def key_names(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from key_names(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from key_names(item)


# ------------------------------------------------------------ path rules
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    blend = root / "project.blend"
    blend.write_text("", encoding="utf-8")
    exports = root / "exports"
    exports.mkdir()
    fake_bpy.data.filepath = str(blend)

    check(
        manifest.resolve_blender_path("//textures/../out.glb")
        == (root / "out.glb").resolve(),
        "A // path is expanded before Path.resolve normalizes it",
    )
    check(
        manifest.resolve_blender_path("") is None,
        "An unsaved project has no blend path",
    )
    check(
        manifest.relative_posix(exports / "Cube.glb", exports) == "Cube.glb",
        "A file in the export folder is relative by name",
    )
    check(
        manifest.relative_posix(blend, exports) == "../project.blend",
        "A blend file above the export folder keeps its parent steps",
    )

    original_relpath = manifest.os.path.relpath

    def cross_drive(*args, **kwargs):
        raise ValueError("path is on mount D:, start on mount C:")

    manifest.os.path.relpath = cross_drive

    try:
        check(
            manifest.relative_posix("D:/assets/model.blend", "C:/exports")
            is None,
            "A cross-drive relative path falls back to None",
        )
    finally:
        manifest.os.path.relpath = original_relpath

    # -------------------------------------------------------- manifest
    qc = {
        "Cube": {
            "status": "PASSED",
            "materials": {
                "status": "PASSED",
                "materials": [
                    {
                        "material": object(),
                        "name": "CubeMat",
                        "status": "PASSED",
                        "textures": [
                            {
                                "image": object(),
                                "name": "CubeTex",
                                "status": "PASSED",
                            }
                        ],
                    }
                ],
            },
        }
    }
    document = manifest.build_manifest(
        blend_file=str(blend),
        export_folder=str(exports),
        export_mode="SEPARATE",
        unit_scale=1.0,
        objects=["Cube"],
        files=[
            {
                "path": str(exports / "Cube.glb"),
                "objects": ["Cube"],
                "status": "EXPORTED",
                "message": "1 mesh",
                "size": 1234,
            }
        ],
        qc=qc,
        status="PASSED",
    )

    check(
        document["blend_file"] == blend.as_posix(),
        "The manifest holds the absolute blend path as POSIX text",
    )
    check(
        document["blend_file_rel"] == "../project.blend",
        "The manifest holds the blend path relative to the export folder",
    )
    check(
        document["files"][0]["rel"] == "Cube.glb"
        and document["files"][0]["size"] == 1234,
        "Exported files keep their relative path and size",
    )
    check(
        "material" not in set(key_names(document["qc"]))
        and "image" not in set(key_names(document["qc"])),
        "Raw material and image objects are stripped from QC data",
    )
    encoded = json.dumps(document, allow_nan=False)
    check(
        json.loads(encoded) == document,
        "The manifest is cleanly json.dumps-serializable",
    )

    path = manifest.write_manifest(exports, document)
    check(
        path == exports / manifest.MANIFEST_FILENAME
        and json.loads(path.read_text(encoding="utf-8")) == document,
        "The manifest is written as geprep.manifest.json",
    )
    check(
        not [item for item in exports.iterdir() if item.suffix == ".tmp"],
        "No temporary manifest file is left behind",
    )

    unsaved = manifest.build_manifest(
        blend_file="",
        export_folder=str(exports),
        export_mode="SCENE",
        unit_scale=1.0,
        objects=["Cube"],
        files=[],
        qc={},
        status="PASSED",
    )
    check(
        unsaved["blend_file"] is None and unsaved["blend_file_rel"] is None,
        "An unsaved project writes null blend paths",
    )

    try:
        manifest.build_manifest(
            blend_file="",
            export_folder=str(exports),
            export_mode="SEPARATE",
            unit_scale=1.0,
            objects=[],
            files=[],
            qc={},
            status="UNKNOWN",
        )
        raise AssertionError("no error")
    except ValueError as error:
        check("Unknown manifest status" in str(error),
              "An unknown manifest status is refused")

    cleaned = manifest.json_safe(
        {"a": float("nan"), "b": float("inf"), "c": -float("inf"), "d": 1.5}
    )
    check(
        cleaned == {"a": None, "b": None, "c": None, "d": 1.5},
        "NaN and infinity become null instead of breaking the JSON",
    )
    check(
        json.loads(json.dumps(cleaned, allow_nan=False)) == cleaned,
        "Cleaned non-finite floats serialize with allow_nan=False",
    )
    check(
        manifest.posix_text("C:\\tex\\wood.png") == "C:/tex/wood.png"
        and manifest.posix_text("//tex\\wood.png") == "//tex/wood.png"
        and manifest.posix_text("") == ""
        and manifest.posix_text(None) is None,
        "Texture paths are written with forward slashes",
    )

    try:
        manifest.json_safe(object())
        raise AssertionError("no error")
    except TypeError as error:
        check("Cannot write" in str(error),
              "An unexpected Blender object is refused instead of serialized")

# ---------------------------------------------------- write_json permissions
import stat as _stat

with tempfile.TemporaryDirectory() as folder:
    target = Path(folder) / "report.json"
    old_umask = os.umask(0o022)
    try:
        manifest.write_json(target, {"version": 1})
        new_mode = _stat.S_IMODE(os.stat(target).st_mode)
    finally:
        os.umask(old_umask)

    check(
        new_mode == 0o644,
        f"write_json creates new JSON with umask 0644 instead of 0600 ({oct(new_mode)})",
    )

    os.chmod(target, 0o640)
    manifest.write_json(target, {"version": 2})
    check(
        _stat.S_IMODE(os.stat(target).st_mode) == 0o640
        and json.loads(target.read_text(encoding="utf-8")) == {"version": 2},
        "write_json preserves an existing file's permissions on replace",
    )

print("ALL MANIFEST LOGIC TESTS PASSED")
