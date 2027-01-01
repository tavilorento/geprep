"""Read GEPrep manifests in Unreal Editor and import the clean GLBs.

This helper is intentionally outside the GEPrep add-on package. It uses only
the Python standard library until Unreal is needed, so it can also be run as
a normal script to inspect a manifest.

Inside Unreal Editor's Python console:

    import sys
    sys.path.append(r"<repo>/bridges/unreal")
    import geprep_bridge
    geprep_bridge.import_manifest(r"<export>/geprep.manifest.json",
                                  "/Game/GEPrep")
"""

import argparse
import json
import ntpath
import os
import re
import shutil
import sys
from pathlib import Path

MANIFEST_FILENAME = "geprep.manifest.json"
SCHEMA_VERSION = 1


def _reject_json_constant(value):
    raise ValueError(f"Non-finite JSON value is not allowed: {value}")


def _validate_optional_path_text(value, label):
    if value is None:
        return

    if not isinstance(value, str):
        raise TypeError(f"Manifest field {label!r} must be a string or null")

    if "\x00" in value:
        raise ValueError(f"Manifest field {label!r} contains an embedded NUL byte")


def load_manifest(path):
    """Read and validate a geprep.manifest.json file."""
    path = Path(path)

    with path.open(encoding="utf-8") as handle:
        document = json.load(handle, parse_constant=_reject_json_constant)

    if not isinstance(document, dict):
        raise TypeError(f"Not a GEPrep manifest: {path}")

    version = document.get("schema_version")

    if type(version) is not int or version < 1:
        raise ValueError(f"Invalid manifest schema version: {version!r}")

    if version > SCHEMA_VERSION:
        raise ValueError(
            f"Manifest schema {version!r} is newer than this helper supports"
        )

    files = document.get("files")

    if not isinstance(files, list) or any(
        not isinstance(entry, dict) for entry in files
    ):
        raise TypeError("Manifest 'files' must be a list of objects")

    for key in ("blend_file", "blend_file_rel", "export_folder"):
        _validate_optional_path_text(document.get(key), key)

    for entry in files:
        for key in ("path", "rel"):
            if key in entry:
                _validate_optional_path_text(entry[key], key)

        if "status" in entry and not isinstance(entry["status"], str):
            raise TypeError("Manifest file 'status' must be a string")

    return document


def fallback_bases(manifest, manifest_dir):
    """Return local folders used to resolve manifest paths.

    The manifest's own folder comes first, then a valid existing export_folder.
    """
    bases = []

    if manifest_dir is not None:
        bases.append(Path(manifest_dir))

    folder_text = manifest.get("export_folder")

    if isinstance(folder_text, str) and folder_text and "\x00" not in folder_text:
        folder = Path(folder_text)

        try:
            is_dir = folder.is_dir()
            resolved = folder.resolve() if is_dir else None
        except OSError:
            is_dir = False
            resolved = None

        if is_dir and all(
            existing.resolve() != resolved for existing in bases
        ):
            bases.append(folder)

    return bases


def clean_relative(relative):
    """Return a relative Path, or None for unsafe/non-relative input.

    Backslashes count as separators, so a manifest written on Windows reads
    the same everywhere. Windows drive prefixes are refused on every OS.
    """
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        return None

    normalized = relative.replace("\\", "/")

    if ntpath.splitdrive(normalized)[0]:
        return None

    path = Path(normalized)

    if path.is_absolute() or path.anchor:
        return None

    return path


def resolve_inside(base, relative):
    """Join relative onto base, or return None when it leaves base.

    Used for exported files, which always live inside the export folder.
    A manifest with ``..`` in a file path cannot reach other folders.
    """
    clean = clean_relative(relative)

    if clean is None:
        return None

    try:
        root = Path(base).resolve()
        candidate = (root / clean).resolve()
    except (OSError, RuntimeError, ValueError, TypeError):
        return None

    if candidate != root and root not in candidate.parents:
        return None

    return candidate


def resolve_blend_file(manifest, manifest_dir=None):
    """Find the blend file, falling back to relative paths on local folders."""
    blend = manifest.get("blend_file")

    if isinstance(blend, str) and blend and "\x00" not in blend:
        try:
            path = Path(blend)

            if path.is_file():
                return path.resolve()
        except (OSError, ValueError):
            pass

    # The blend file usually sits above the export folder, so this path
    # may hold ``..`` on purpose. It is only reported, never imported.
    relative = clean_relative(manifest.get("blend_file_rel"))

    if relative is not None:
        for base in fallback_bases(manifest, manifest_dir):
            try:
                path = base / relative

                if path.is_file():
                    return path.resolve()
            except (OSError, ValueError):
                continue

    return None


def _is_glb_file(path):
    try:
        return path.suffix.lower() == ".glb" and path.is_file()
    except OSError:
        return False


def _confined_path_candidates(bases, path_text):
    """Return existing-or-not candidates for `path` only within known bases."""
    if (
        not isinstance(path_text, str)
        or not path_text
        or "\x00" in path_text
    ):
        return []

    candidates = []
    native = Path(path_text)

    try:
        is_absolute = native.is_absolute()
    except (OSError, ValueError):
        return []

    if is_absolute:
        try:
            candidate = native.resolve()
            roots = [base.resolve() for base in bases]
        except (OSError, RuntimeError, ValueError):
            return []

        for root in roots:
            if candidate == root or root in candidate.parents:
                candidates.append(candidate)
    else:
        for base in bases:
            inside = resolve_inside(base, path_text)

            if inside is not None:
                candidates.append(inside)

    return candidates


def resolve_glb_files(manifest, manifest_dir=None):
    """Return exported .glb files confined to manifest/export bases, sorted."""
    bases = fallback_bases(manifest, manifest_dir)
    entries = manifest.get("files")

    if not isinstance(entries, list):
        return []

    found = []
    seen = set()

    for entry in entries:
        if not isinstance(entry, dict) or entry.get("status") != "EXPORTED":
            continue

        candidates = []

        for base in bases:
            inside = resolve_inside(base, entry.get("rel"))

            if inside is not None:
                candidates.append(inside)

        candidates.extend(
            _confined_path_candidates(bases, entry.get("path"))
        )

        for candidate in candidates:
            if not _is_glb_file(candidate):
                continue

            try:
                resolved = candidate.resolve()
            except (OSError, RuntimeError):
                continue

            if resolved not in seen:
                seen.add(resolved)
                found.append(resolved)

            break

    return sorted(found, key=lambda path: path.as_posix().casefold())


def version_tuple(path):
    """Return the Blender version near the executable as a numeric tuple."""
    parts = [part for part in re.split(r"[\\/]+", str(path)) if part]

    for part in reversed(parts):
        match = re.search(r"blender\D*(\d+(?:\.\d+)*)", part, re.IGNORECASE)

        if match:
            return tuple(int(number) for number in match.group(1).split("."))

    numbers = re.findall(r"\d+", " ".join(parts[-2:]))
    return tuple(int(number) for number in numbers)


def default_roots(platform):
    """Return the usual install roots for this platform."""
    if platform.startswith("win"):
        names = (
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("LOCALAPPDATA"),
        )
        return [Path(name) for name in names if name]

    if platform == "darwin":
        return [
            Path("/Applications"),
            Path.home() / "Applications",
        ]

    return [
        Path("/usr/bin"),
        Path("/usr/local/bin"),
        Path("/opt"),
        Path("/snap/bin"),
    ]


def blender_patterns(platform):
    """Return glob patterns for Blender executables on this platform."""
    if platform.startswith("win"):
        return (
            "Blender */blender.exe",
            "Blender Foundation/Blender */blender.exe",
            "Programs/Blender Foundation/Blender */blender.exe",
        )

    if platform == "darwin":
        return (
            "Blender.app/Contents/MacOS/Blender",
            "Blender *.app/Contents/MacOS/Blender",
            "Blender*/Blender.app/Contents/MacOS/Blender",
            "Blender */Blender.app/Contents/MacOS/Blender",
        )

    return (
        "blender",
        "blender*/blender",
        "blender-*/blender",
    )


def get_default_blender_exe(platform=None, roots=None, which=None):
    """Find Blender, preferring PATH and then the newest installed version."""
    platform = platform or sys.platform
    which = which or shutil.which

    for name in ("blender", "blender.exe"):
        found = which(name)

        if found:
            return str(Path(found))

    if roots is None:
        roots = default_roots(platform)

    candidates = []
    patterns = blender_patterns(platform)

    for root in roots:
        root = Path(root)

        if not root.is_dir():
            continue

        for pattern in patterns:
            for path in root.glob(pattern):
                if path.is_file():
                    candidates.append(path)

    if not candidates:
        return None

    # Numeric tuples make 5.10 newer than 5.3, unlike text sorting.
    best = max(candidates, key=version_tuple)
    return str(best)


def import_glb_files(
    glb_paths,
    destination_path="/Game/GEPrep",
    replace_existing=False,
):
    """Import GLB files into Unreal. Must run inside Unreal Editor."""
    try:
        import unreal
    except ImportError as error:
        raise RuntimeError(
            "Run this inside Unreal Editor's Python environment"
        ) from error

    tasks = []

    for path in glb_paths:
        task = unreal.AssetImportTask()
        task.filename = str(path)
        task.destination_path = destination_path
        task.automated = True
        task.replace_existing = replace_existing
        task.save = True
        tasks.append(task)

    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)

    return [
        str(item)
        for task in tasks
        for item in task.imported_object_paths
    ]


def import_manifest(
    manifest_path,
    destination_path="/Game/GEPrep",
    replace_existing=False,
):
    """Read a manifest and import every exported GLB into Unreal."""
    manifest = load_manifest(manifest_path)
    manifest_dir = Path(manifest_path).resolve().parent
    glb_paths = resolve_glb_files(manifest, manifest_dir=manifest_dir)

    if not glb_paths:
        raise RuntimeError("The manifest has no exported GLB files")

    return import_glb_files(
        glb_paths,
        destination_path=destination_path,
        replace_existing=replace_existing,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read a GEPrep manifest and optionally import its GLBs.",
    )
    parser.add_argument(
        "manifest",
        nargs="?",
        default=MANIFEST_FILENAME,
        help="path to geprep.manifest.json",
    )
    parser.add_argument(
        "--destination",
        default="/Game/GEPrep",
        help="Unreal content folder for imported assets",
    )
    parser.add_argument(
        "--import",
        dest="do_import",
        action="store_true",
        help="import the GLBs into the running Unreal Editor",
    )
    parser.add_argument(
        "--replace-existing",
        action="store_true",
        help="allow Unreal imports to overwrite and save existing assets",
    )
    args = parser.parse_args(argv)

    manifest_path = Path(args.manifest)
    manifest = load_manifest(manifest_path)
    manifest_dir = manifest_path.resolve().parent
    blend = resolve_blend_file(manifest, manifest_dir=manifest_dir)
    glbs = resolve_glb_files(manifest, manifest_dir=manifest_dir)
    blender = get_default_blender_exe()

    print(f"Blend file: {blend or 'not found'}")
    print(f"GLB files: {len(glbs)}")

    for path in glbs:
        print(f"  {path}")

    print(f"Blender: {blender or 'not found'}")

    if not args.do_import:
        return 0

    try:
        imported = import_manifest(
            args.manifest,
            destination_path=args.destination,
            replace_existing=args.replace_existing,
        )
    except RuntimeError as error:
        print(error)
        return 1

    print(f"Imported {len(imported)} asset(s) into {args.destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
