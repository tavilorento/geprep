import os
import traceback

import bpy

from ..helpers.objects import has_selected_mesh, selected_meshes
from ..helpers.progress import with_progress
from ..operations.export import (
    ExportBlockedError,
    default_glb_name,
    export_glb_job,
    export_unit_scale,
    exporter_problem,
    format_size,
    gltf_export_arguments,
    material_failure_notes,
    plan_glb_files,
    summarize_notes,
)
from ..operations.manifest import (
    build_manifest,
    exported_object_names,
    write_manifest,
)
from ..operations.materials import inspect_object_materials
from ..operations.qc import collect_qc
from ..preferences import preferred_export_folder


def export_folder(settings, context=None):
    """Return the absolute export folder, creating it if needed.

    Falls back to the preference Default Export Folder when the scene's
    folder is empty. Raises ValueError when neither can be used.
    """
    raw = settings.export_folder.strip() or preferred_export_folder(context)

    if not raw:
        raise ValueError("Choose an export folder")

    if raw.startswith("//") and not bpy.data.filepath:
        raise ValueError(
            "This folder path needs a saved project. "
            "Save the project or choose a full folder path"
        )

    try:
        folder = os.path.abspath(bpy.path.abspath(raw))
        os.makedirs(folder, exist_ok=True)
    except OSError as error:
        raise ValueError(f"Couldn't open export folder: {error}") from error

    return folder


def material_notes(settings, members):
    """Describe failed materials on the objects of one file."""
    image_cache = {}
    image_names = frozenset(image.name for image in bpy.data.images)
    notes = []

    for obj in members:
        inspection = inspect_object_materials(
            obj,
            image_cache=image_cache,
            max_size=settings.material_max_texture_size,
            image_names=image_names,
        )
        notes.extend(material_failure_notes(obj.name, inspection))

    return notes


def write_export_manifest(settings, objects, records, folder, unit_scale):
    """Write geprep.manifest.json after the export finishes."""
    objects = sorted(
        objects,
        key=lambda obj: (obj.name.casefold(), obj.name),
    )
    qc = collect_qc(
        objects,
        unit_scale=unit_scale,
        mesh_distance=settings.mesh_distance,
        uv_name=settings.uv_map_name,
        uv_width=settings.uv_texture_width,
        uv_height=settings.uv_texture_height,
        uv_target=settings.uv_target_density,
        uv_tolerance=settings.uv_tolerance,
        material_max_size=settings.material_max_texture_size,
    )
    has_exported = any(
        record["status"] == "EXPORTED" for record in records
    )
    if any(record["status"] == "FAILED" for record in records):
        status = "FAILED"
    elif not has_exported:
        status = "INSPECT"
    else:
        status = qc["status"]

    document = build_manifest(
        blend_file=bpy.data.filepath,
        export_folder=folder,
        export_mode=settings.export_mode,
        unit_scale=unit_scale,
        objects=exported_object_names(records),
        files=records,
        qc=qc["objects"],
        status=status,
    )

    return write_manifest(folder, document)


def run_glb_export(context, objects, folder, unit_scale):
    """Export `objects` and store the results.

    Returns (exported, skipped, failed) counts.
    """
    settings = context.scene.geprep
    jobs = plan_glb_files(
        objects,
        folder,
        settings.export_mode,
        settings.export_name.strip() or default_glb_name(),
    )
    results = settings.export_results
    results.clear()
    context.window_manager.geprep_ui.export_results_expanded = True
    counts = {"EXPORTED": 0, "SKIPPED": 0, "FAILED": 0}
    records = []

    for destination, members in with_progress(context, jobs, minimum=1):
        entry = results.add()
        entry.filename = os.path.basename(destination)
        entry.filepath = destination
        size = None

        try:
            if (
                os.path.lexists(destination)
                and not settings.export_overwrite
            ):
                raise FileExistsError(
                    "File already exists. "
                    "Enable Overwrite Existing Files to replace it"
                )

            size = export_glb_job(
                context,
                members,
                destination,
                settings.export_mode,
                unit_scale,
                materials=settings.export_materials,
                tangents=settings.export_tangents,
                overwrite=settings.export_overwrite,
            )
            entry.status = "EXPORTED"
            message = (
                f"{len(members)} mesh(es), {format_size(size)}"
            )

            if settings.export_materials:
                try:
                    notes = material_notes(settings, members)
                except Exception:
                    # The file is already written; the notes are a bonus.
                    traceback.print_exc()
                    notes = []

                if notes:
                    message += (
                        "\nMaterial problems the file may not show:\n"
                        + summarize_notes(notes)
                    )

            entry.message = message

        except FileExistsError as error:
            entry.status = "SKIPPED"
            entry.message = str(error)

        except ExportBlockedError as error:
            # Expected and fixable: the message says what to do.
            entry.status = "FAILED"
            entry.message = str(error)

        except Exception as error:
            traceback.print_exc()
            entry.status = "FAILED"
            entry.message = str(error)

        counts[entry.status] += 1
        records.append({
            "path": destination,
            "objects": [obj.name for obj in members],
            "status": entry.status,
            "message": entry.message,
            "size": size if entry.status == "EXPORTED" else None,
        })

    return (
        counts["EXPORTED"],
        counts["SKIPPED"],
        counts["FAILED"],
        records,
    )


class GEPREP_OT_export_glb(bpy.types.Operator):
    """Export the selected meshes as GLB files. Scene unit scale is applied, Y is up."""

    bl_idname = "geprep.export_glb"
    bl_label = "Export GLB"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and has_selected_mesh(context)

    def execute(self, context):
        settings = context.scene.geprep
        objects = selected_meshes(context)

        with_checker = [
            obj.name for obj in objects if obj.geprep_checker.active
        ]

        if with_checker:
            self.report(
                {"WARNING"},
                "Remove the checker before exporting: "
                + ", ".join(with_checker),
            )
            return {"CANCELLED"}

        problem = exporter_problem(
            gltf_export_arguments(
                "",
                materials=settings.export_materials,
                tangents=settings.export_tangents,
            )
        )

        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}

        try:
            unit_scale = export_unit_scale(context.scene)
            folder = export_folder(settings, context=context)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        context.view_layer.update()
        exported, skipped, failed, records = run_glb_export(
            context,
            objects,
            folder,
            unit_scale,
        )
        message = (
            f"GLB export: {exported} exported, {skipped} skipped, "
            f"{failed} failed"
        )
        level = {"WARNING"} if failed else {"INFO"}

        if settings.export_write_manifest:
            try:
                write_export_manifest(
                    settings,
                    objects,
                    records,
                    folder,
                    unit_scale,
                )
            except Exception as error:
                # The GLB files are already written; report the manifest.
                traceback.print_exc()
                message += f". The manifest was not written: {error}"
                level = {"WARNING"}

        self.report(level, message)

        return {"FINISHED"}
