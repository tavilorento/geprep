#!/usr/bin/env python3
"""Run GEPrep checks and clean GLB exports without the Blender UI.

    blender -b --python geprep_batch.py -- --input <dir> --out <dir> [options]

Options:
    --fix-safe               remove loose geometry and recalculate normals
    --manifest               write geprep.manifest.json for every input
    --allow-open-boundaries  do not report open boundary edges as findings
    --fail-on-inspect        return a nonzero exit code for INSPECT results

The script lives outside the add-on package, so it is never included in the
release zip. It uses the GEPrep package next to it unless the add-on is
already registered in the running Blender session.
"""

import argparse
import json
import sys
import tempfile
import traceback
from pathlib import Path

try:
    import bpy
except ImportError:
    raise SystemExit(
        "Run this script with Blender:\n"
        "  blender -b --python geprep_batch.py -- --input DIR --out DIR"
    )


REPO_ROOT = Path(__file__).resolve().parent

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    import geprep
    from geprep.operations.export import (
        ExportBlockedError,
        export_glb_job,
        export_unit_scale,
        plan_batch_folders,
        plan_glb_files,
    )
    from geprep.operations.manifest import (
        build_manifest,
        write_json,
        write_manifest,
    )
    from geprep.operations.materials import (
        remove_empty_material_slots,
        worst_status,
    )
    from geprep.operations.mesh import (
        apply_mesh_fix,
        build_recalculate_normals_mesh,
        build_remove_loose_mesh,
    )
    from geprep.operations.qc import collect_qc
except Exception as error:
    raise SystemExit(f"Cannot import GEPrep from {REPO_ROOT}: {error}")


SUPPORTED_SUFFIXES = {".glb", ".gltf", ".fbx", ".blend"}
REPORT_FILENAME = "qc_report.json"
SCHEMA_VERSION = 1
MESH_FIXES = (
    ("remove_loose", build_remove_loose_mesh),
    ("recalculate_normals", build_recalculate_normals_mesh),
)

_updater_temp = None
_registered_by_batch = False


class BatchError(RuntimeError):
    """The batch run cannot continue."""


def parse_arguments():
    arguments = sys.argv

    if "--" in arguments:
        arguments = arguments[arguments.index("--") + 1:]
    else:
        arguments = []

    parser = argparse.ArgumentParser(
        description="Check and export assets with GEPrep without the UI.",
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="folder to scan for .glb, .gltf, .fbx and .blend files",
    )
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="folder for the clean GLBs and qc_report.json",
    )
    parser.add_argument(
        "--fix-safe",
        action="store_true",
        help="apply safe deterministic mesh and material fixes",
    )
    parser.add_argument(
        "--manifest",
        action="store_true",
        help="write geprep.manifest.json for every input",
    )
    parser.add_argument(
        "--allow-open-boundaries",
        action="store_true",
        help="do not report open boundary edges as findings",
    )
    parser.add_argument(
        "--fail-on-inspect",
        action="store_true",
        help="return a nonzero exit code for INSPECT results",
    )

    if not arguments:
        parser.error(
            "pass batch arguments after --, for example: "
            "--input DIR --out DIR"
        )

    return parser.parse_args(arguments)


def ensure_addon():
    """Register GEPrep if the current Blender session has not done so."""
    global _updater_temp, _registered_by_batch

    if hasattr(bpy.types.Scene, "geprep"):
        return

    updater = getattr(
        getattr(geprep, "addon_updater_ops", None),
        "updater",
        None,
    )

    if updater is not None and hasattr(updater, "stage_path"):
        if _updater_temp is None:
            _updater_temp = tempfile.TemporaryDirectory(
                prefix="geprep-batch-updater-",
            )

        # Keep updater state files out of the source tree.
        updater.stage_path = _updater_temp.name

    try:
        geprep.register()
    except Exception as error:
        raise BatchError(f"Cannot register GEPrep: {error}") from error

    _registered_by_batch = True


def reset_scene():
    """Load a clean, empty factory scene."""
    result = bpy.ops.wm.read_factory_settings(use_empty=True)

    if "FINISHED" not in result:
        raise BatchError("Blender could not reset to an empty scene")

    ensure_addon()


def import_file(path):
    """Open or import one supported asset file."""
    suffix = path.suffix.casefold()

    if suffix == ".blend":
        if not hasattr(bpy.ops.wm, "open_mainfile"):
            raise BatchError("This Blender build cannot open .blend files")

        result = bpy.ops.wm.open_mainfile(
            filepath=str(path),
            load_ui=False,
            use_scripts=False,
        )

    elif suffix in {".glb", ".gltf"}:
        if not hasattr(bpy.ops.import_scene, "gltf"):
            raise BatchError(
                "Enable Blender's glTF importer before using .glb or .gltf"
            )

        result = bpy.ops.import_scene.gltf(filepath=str(path))

    elif suffix == ".fbx":
        if not hasattr(bpy.ops.import_scene, "fbx"):
            raise BatchError("Enable Blender's FBX importer before using .fbx")

        result = bpy.ops.import_scene.fbx(filepath=str(path))

    else:
        raise BatchError(f"Unsupported file type: {path.suffix}")

    if "FINISHED" not in result:
        raise BatchError(f"Blender did not finish importing {path.name}")

    ensure_addon()


def ensure_object_mode():
    """Return to Object Mode when an opened file saved another mode."""
    if bpy.context.mode == "OBJECT":
        return

    active = bpy.context.view_layer.objects.active

    if active is None:
        raise BatchError(
            "The file is not in Object Mode and has no active object"
        )

    with bpy.context.temp_override(
        object=active,
        active_object=active,
        selected_objects=[active],
        selected_editable_objects=[active],
    ):
        result = bpy.ops.object.mode_set(mode="OBJECT")

    if "FINISHED" not in result:
        raise BatchError("Blender could not return to Object Mode")


def mesh_targets(scene):
    """Return the mesh objects in the active view layer, sorted by name."""
    return sorted(
        (
            obj
            for obj in bpy.context.view_layer.objects
            if obj.type == "MESH"
        ),
        key=lambda obj: (obj.name.casefold(), obj.name),
    )


def scan_inputs(input_root, out_root):
    """List supported files below input_root, skipping the output folder."""
    out_inside = out_root == input_root or input_root in out_root.parents
    paths = []

    for path in input_root.rglob("*"):
        if not path.is_file():
            continue

        if path.suffix.casefold() not in SUPPORTED_SUFFIXES:
            continue

        if out_inside and out_root in path.resolve().parents:
            continue

        paths.append(path)

    paths.sort(
        key=lambda path: path.relative_to(input_root).as_posix().casefold()
    )

    return paths


def safe_log_text(value):
    """Escape newlines and other line separators in human-logged text."""
    return str(value).translate(_LOG_LINE_BREAKS)


_LOG_LINE_BREAKS = str.maketrans({
    "\n": "\\n",
    "\r": "\\r",
    "\v": "\\v",
    "\f": "\\f",
    "\x1c": "\\x1c",
    "\x1d": "\\x1d",
    "\x1e": "\\x1e",
    "\x85": "\\x85",
    "\u2028": "\\u2028",
    "\u2029": "\\u2029",
})


def plan_output_folders(paths, input_root, out_root):
    """Pre-compute every input's output folder deterministically, without I/O."""
    relative_map = plan_batch_folders(
        path.relative_to(input_root) for path in paths
    )
    folders = {
        path: out_root / relative_map[path.relative_to(input_root)]
        for path in paths
    }
    resolved_keys = [folder.resolve().as_posix().casefold() for folder in folders.values()]

    if len(set(resolved_keys)) != len(folders):
        raise BatchError("Batch output folders are not unique")

    return folders


def output_folder_for(path, input_root, out_root):
    """Create one standalone output folder (batch runs pre-compute all of them)."""
    relative = path.relative_to(input_root)
    folder = out_root / plan_batch_folders([relative])[relative]
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def apply_safe_fixes(obj):
    """Apply the safe fixes and return (records, export_allowed)."""
    records = []

    for name, build_fix in MESH_FIXES:
        try:
            changed, message = apply_mesh_fix(bpy.context, obj, build_fix)
        except ValueError as error:
            records.append({
                "fix": name,
                "status": "SKIPPED",
                "message": str(error),
            })
        except Exception as error:
            records.append({
                "fix": name,
                "status": "FAILED",
                "message": str(error),
            })
            return records, False
        else:
            records.append({
                "fix": name,
                "status": "CHANGED" if changed else "UNCHANGED",
                "message": message,
            })

    try:
        count, message = remove_empty_material_slots(obj)
    except Exception as error:
        records.append({
            "fix": "remove_empty_material_slots",
            "status": "FAILED",
            "message": str(error),
        })
        return records, False

    if count:
        status = "CHANGED"
    elif message == "No empty material slots":
        status = "UNCHANGED"
    else:
        status = "SKIPPED"

    records.append({
        "fix": "remove_empty_material_slots",
        "status": status,
        "message": message,
    })

    return records, True


def fixes_need_inspect(fix_records):
    """Whether a requested safe fix was refused as not applicable."""
    return any(
        fix["status"] == "SKIPPED"
        for fixes in fix_records.values()
        for fix in fixes
    )


def export_object(obj, destination, unit_scale):
    """Export one object to its pre-planned destination and return its record."""
    record = {
        "path": destination,
        "objects": [obj.name],
        "status": "FAILED",
        "message": "",
        "size": None,
    }

    try:
        size = export_glb_job(
            bpy.context,
            [obj],
            destination,
            "SEPARATE",
            unit_scale,
            materials=True,
            tangents=False,
            overwrite=True,
        )
    except ExportBlockedError as error:
        record["message"] = str(error)
    except Exception as error:
        traceback.print_exc()
        record["message"] = str(error)
    else:
        record["status"] = "EXPORTED"
        record["size"] = size

    return record


def process_file(path, input_root, out_root, options, folder=None):
    """Process one asset and return its entry for qc_report.json."""
    entry = {
        "source": path.resolve().as_posix(),
        "source_rel": path.relative_to(input_root).as_posix(),
        "kind": path.suffix.casefold().lstrip("."),
        "status": "FAILED",
        "message": "",
        "unit_scale": None,
        "output_folder": None,
        "files": [],
        "fixes": {},
        "qc": {},
        "manifest": None,
    }

    try:
        reset_scene()
        import_file(path)
        ensure_object_mode()

        scene = bpy.context.scene
        unit_scale = export_unit_scale(scene)
        entry["unit_scale"] = unit_scale

        targets = mesh_targets(scene)

        if not targets:
            entry["message"] = "No mesh objects found in the active view layer"
            return entry

        if folder is None:
            folder = output_folder_for(path, input_root, out_root)
        else:
            folder = Path(folder)
            folder.mkdir(parents=True, exist_ok=True)

        entry["output_folder"] = folder.resolve().as_posix()
        settings = scene.geprep
        failed_objects = set()

        if options.fix_safe:
            for obj in targets:
                fixes, export_allowed = apply_safe_fixes(obj)
                entry["fixes"][obj.name] = fixes

                if not export_allowed:
                    failed_objects.add(obj.name)

        qc = collect_qc(
            targets,
            unit_scale=unit_scale,
            mesh_distance=settings.mesh_distance,
            uv_name=settings.uv_map_name,
            uv_width=settings.uv_texture_width,
            uv_height=settings.uv_texture_height,
            uv_target=settings.uv_target_density,
            uv_tolerance=settings.uv_tolerance,
            material_max_size=settings.material_max_texture_size,
            allow_open_boundaries=options.allow_open_boundaries,
        )
        entry["qc"] = qc["objects"]
        records = []
        jobs = plan_glb_files(targets, str(folder), "SEPARATE", "")
        destinations = {
            members[0].name: destination
            for destination, members in jobs
        }

        for obj in targets:
            destination = destinations[obj.name]

            if obj.name in failed_objects:
                records.append({
                    "path": destination,
                    "objects": [obj.name],
                    "status": "FAILED",
                    "message": "A safe fix failed, so the object was not exported",
                    "size": None,
                })
            else:
                records.append(export_object(obj, destination, unit_scale))

        entry["files"] = records
        statuses = [qc["status"]]

        if failed_objects:
            statuses.append("FAILED")

        if fixes_need_inspect(entry["fixes"]):
            statuses.append("INSPECT")

        if any(record["status"] == "FAILED" for record in records):
            statuses.append("FAILED")

        entry["status"] = worst_status(statuses)

        if entry["status"] == "FAILED":
            entry["message"] = "One or more objects could not be processed"
        elif entry["status"] == "INSPECT":
            entry["message"] = "Checks or safe fixes need inspection"

        if options.manifest:
            try:
                document = build_manifest(
                    blend_file=bpy.data.filepath,
                    export_folder=folder,
                    export_mode="SEPARATE",
                    unit_scale=unit_scale,
                    objects=[obj.name for obj in targets],
                    files=records,
                    qc=qc["objects"],
                    status=entry["status"],
                )
                manifest_path = write_manifest(folder, document)
            except Exception as error:
                traceback.print_exc()
                entry["status"] = "FAILED"
                entry["message"] = f"The manifest was not written: {error}"
            else:
                entry["manifest"] = manifest_path.resolve().as_posix()

        return entry

    except (BatchError, ValueError, OSError) as error:
        entry["status"] = "FAILED"
        entry["message"] = str(error)
        return entry
    except Exception as error:
        traceback.print_exc()
        entry["status"] = "FAILED"
        entry["message"] = str(error)
        return entry


def main():
    options = parse_arguments()
    input_root = options.input.expanduser().resolve()
    out_root = options.out.expanduser().resolve()

    if not input_root.is_dir():
        raise BatchError(f"Input folder not found: {input_root}")

    if input_root == out_root:
        raise BatchError("The input and output folders must be different")

    out_root.mkdir(parents=True, exist_ok=True)
    ensure_addon()
    module = sys.modules.get("geprep")
    print(f"GEPrep: {safe_log_text(getattr(module, '__file__', 'unknown'))}")

    inputs = scan_inputs(input_root, out_root)

    if not inputs:
        raise BatchError(
            f"No .glb, .gltf, .fbx or .blend files found in {safe_log_text(input_root)}"
        )

    output_folders = plan_output_folders(inputs, input_root, out_root)

    print(f"GEPrep batch: {len(inputs)} file(s)")
    entries = []

    for path in inputs:
        print(f"\n=== {safe_log_text(path.relative_to(input_root).as_posix())} ===")
        entry = process_file(
            path,
            input_root,
            out_root,
            options,
            folder=output_folders[path],
        )
        entries.append(entry)
        detail = f" - {safe_log_text(entry['message'])}" if entry["message"] else ""
        print(
            f"{entry['status']}: "
            f"{safe_log_text(entry['source_rel'])}{detail}"
        )

    summary = {
        status: sum(entry["status"] == status for entry in entries)
        for status in ("PASSED", "INSPECT", "FAILED")
    }
    report = {
        "schema_version": SCHEMA_VERSION,
        "input_folder": input_root.as_posix(),
        "out_folder": out_root.as_posix(),
        "options": {
            "fix_safe": options.fix_safe,
            "manifest": options.manifest,
            "allow_open_boundaries": options.allow_open_boundaries,
            "fail_on_inspect": options.fail_on_inspect,
        },
        "summary": summary,
        "inputs": entries,
    }
    report_path = write_json(out_root / REPORT_FILENAME, report)

    print(
        f"\n{summary['PASSED']} passed, {summary['INSPECT']} to inspect, "
        f"{summary['FAILED']} failed"
    )
    print(f"Wrote {safe_log_text(report_path.resolve().as_posix())}")
    result = {
        "passed": summary["PASSED"],
        "inspect": summary["INSPECT"],
        "failed": summary["FAILED"],
        "report": report_path.resolve().as_posix(),
    }
    print(
        "GEPREP_RESULT "
        + json.dumps(result, separators=(",", ":"))
    )

    if summary["FAILED"] or (
        options.fail_on_inspect and summary["INSPECT"]
    ):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except BatchError as error:
        print(f"\nBATCH STOPPED: {safe_log_text(error)}")
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    finally:
        if _registered_by_batch:
            try:
                geprep.unregister()
            except Exception as error:
                print(f"GEPrep could not unregister: {error}")

        if _updater_temp is not None:
            _updater_temp.cleanup()
