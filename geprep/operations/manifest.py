"""Build and write the cross-platform GEPrep manifest.

The manifest records where an export came from and what the checks found.
Paths are written as POSIX text so the same file can be read on Windows,
macOS, and Linux. Blender ``//`` paths are expanded before any path
comparison, because ``Path.resolve()`` and ``os.path.relpath()`` would
otherwise treat the prefix as an ordinary folder name.
"""

import contextlib
import json
import math
import os
import stat
import tempfile
from pathlib import Path

import bpy

MANIFEST_FILENAME = "geprep.manifest.json"
SCHEMA_VERSION = 1
RAW_ID_KEYS = frozenset({"material", "image"})
REPORT_STATUSES = ("PASSED", "INSPECT", "FAILED")
EXPORT_STATUSES = ("EXPORTED", "SKIPPED", "FAILED")


def resolve_blender_path(path):
    """Return an absolute path, expanding Blender's ``//`` prefix first.

    An empty path means the current project has not been saved, so there
    is nothing to resolve.
    """
    if not path:
        return None

    return Path(bpy.path.abspath(os.fspath(path))).resolve()


def relative_posix(target, folder):
    """Return target relative to folder as POSIX text, or None.

    Windows raises ValueError when the two paths are on different drives.
    The manifest keeps the absolute path in that case.
    """
    try:
        relative = os.path.relpath(os.fspath(target), os.fspath(folder))
    except ValueError:
        return None

    return Path(relative).as_posix()


def posix_text(path):
    """Return a path string with forward slashes, or the value unchanged.

    Path.as_posix() leaves backslashes alone on Linux and macOS, so a
    Windows texture path read there would stay in Windows form. Empty and
    non-string values are returned as they are.
    """
    if not isinstance(path, str) or not path:
        return path

    return path.replace("\\", "/")


def json_safe(value):
    """Return value as plain JSON data.

    Blender material and image objects are references, not report data, so
    their keys are removed. Unknown objects raise a clear error instead of
    leaking a bpy type into the manifest.
    """
    if isinstance(value, dict):
        return {
            str(key): json_safe(item)
            for key, item in value.items()
            if key not in RAW_ID_KEYS
        }

    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]

    if isinstance(value, (set, frozenset)):
        return [json_safe(item) for item in value]

    if isinstance(value, float):
        # NaN and infinity are not valid JSON, so they become null.
        return value if math.isfinite(value) else None

    if value is None or isinstance(value, (str, bool, int)):
        return value

    item = getattr(value, "item", None)

    if callable(item):
        converted = item()

        if converted is not value:
            return json_safe(converted)

    raise TypeError(
        f"Cannot write {type(value).__name__} into the GEPrep manifest"
    )


def normalize_file(entry, folder):
    """Return one exported-file record with normalized paths."""
    path = resolve_blender_path(entry.get("path"))

    if path is None:
        raise ValueError("Every manifest file needs a path")

    status = entry.get("status", "EXPORTED")

    if status not in EXPORT_STATUSES:
        raise ValueError(f"Unknown manifest file status: {status}")

    return {
        "path": path.as_posix(),
        "rel": relative_posix(path, folder),
        "objects": [str(name) for name in entry.get("objects", ())],
        "status": status,
        "message": str(entry.get("message") or ""),
        "size": entry.get("size"),
    }


def build_manifest(
    *,
    blend_file,
    export_folder,
    export_mode,
    unit_scale,
    objects,
    files,
    qc,
    status,
):
    """Assemble the manifest document without touching the file system."""
    if status not in REPORT_STATUSES:
        raise ValueError(f"Unknown manifest status: {status}")

    folder = resolve_blender_path(export_folder)

    if folder is None:
        raise ValueError("An export folder is needed for the manifest")

    blend = resolve_blender_path(blend_file)

    return {
        "schema_version": SCHEMA_VERSION,
        "blend_file": blend.as_posix() if blend is not None else None,
        "blend_file_rel": (
            relative_posix(blend, folder) if blend is not None else None
        ),
        "export_folder": folder.as_posix(),
        "export_mode": str(export_mode),
        "unit_scale": float(unit_scale),
        "objects": [str(name) for name in objects],
        "files": [normalize_file(entry, folder) for entry in files],
        "qc": json_safe(qc or {}),
        "status": status,
    }


def _umask_default_mode():
    current_umask = os.umask(0)
    os.umask(current_umask)
    return 0o666 & ~current_umask


def _write_mode(path):
    try:
        info = os.lstat(path)
    except OSError:
        return _umask_default_mode()

    if stat.S_ISREG(info.st_mode):
        return stat.S_IMODE(info.st_mode)

    return _umask_default_mode()


def write_json(path, document):
    """Write JSON through a temporary file, then replace the target atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        document,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"
    temporary = None

    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}-",
            suffix=".tmp",
            mode="w",
            encoding="utf-8",
            newline="\n",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)

        os.chmod(temporary, _write_mode(path))
        os.replace(temporary, path)
        temporary = None
        return path

    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)


def exported_object_names(records):
    """Sorted unique object names from file records with status EXPORTED."""
    names = {
        str(name)
        for record in records
        if record.get("status") == "EXPORTED"
        for name in record.get("objects", ())
    }
    return sorted(names, key=lambda name: (name.casefold(), name))


def write_manifest(folder, document):
    """Write ``geprep.manifest.json`` into an export folder."""
    return write_json(Path(folder) / MANIFEST_FILENAME, document)
