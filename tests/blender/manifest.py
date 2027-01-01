# GEPrep specific: the export writes a compact JSON manifest on request.
exec("""
import json
import os
import tempfile
import uuid
from pathlib import Path

import bpy


context = bpy.context
scene = context.scene
settings = scene.geprep
prefix = f"GEPrepManifest_{uuid.uuid4().hex[:6]}"
made_objects = []
made_meshes = []
made_materials = []
saved = {
    key: getattr(settings, key)
    for key in (
        "export_folder",
        "export_mode",
        "export_name",
        "export_materials",
        "export_tangents",
        "export_overwrite",
        "export_write_manifest",
    )
}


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


def make_cube(name):
    half = 0.5
    vertices = [(-half, -half, -half), (half, -half, -half),
                (half, half, -half), (-half, half, -half),
                (-half, -half, half), (half, -half, half),
                (half, half, half), (-half, half, half)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(f"{prefix}_{name}_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    cell = 0.25
    margin = 0.005
    side = cell - 2 * margin
    corners = [(0, 0), (1, 0), (1, 1), (0, 1)]

    for face_index, polygon in enumerate(mesh.polygons):
        column = face_index % 3
        row = face_index // 3

        for corner, loop_index in zip(corners, polygon.loop_indices):
            uv.data[loop_index].uv = (
                column * cell + margin + corner[0] * side,
                row * cell + margin + corner[1] * side,
            )

    material = bpy.data.materials.new(f"{prefix}_{name}_mat")
    material.use_nodes = True
    mesh.materials.append(material)
    obj = bpy.data.objects.new(f"{prefix}_{name}", mesh)
    scene.collection.objects.link(obj)
    made_objects.append(obj)
    made_meshes.append(mesh)
    made_materials.append(material)
    return obj


def select(*objects):
    for item in list(context.selected_objects):
        item.select_set(False)

    for item in objects:
        item.select_set(True)

    context.view_layer.objects.active = objects[0]


try:
    cube = make_cube("Cube")

    with tempfile.TemporaryDirectory() as folder:
        settings.export_folder = folder
        settings.export_mode = "SEPARATE"
        settings.export_name = ""
        settings.export_materials = True
        settings.export_tangents = False
        settings.export_overwrite = True
        settings.export_write_manifest = True
        select(cube)

        check(bpy.ops.geprep.export_glb() == {"FINISHED"},
              "Export with Write Manifest runs")
        path = os.path.join(folder, "geprep.manifest.json")
        check(os.path.isfile(path), "geprep.manifest.json is written")

        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)

        check(document["schema_version"] == 1,
              "The manifest has a schema version")
        check(document["blend_file"] is None
              and document["blend_file_rel"] is None,
              "An unsaved project writes null blend paths")
        check(document["export_folder"] == Path(folder).resolve().as_posix(),
              "The export folder is normalized to POSIX text")
        check(document["export_mode"] == "SEPARATE"
              and document["unit_scale"] == 1.0,
              "The manifest records the export mode and unit scale")
        check(document["objects"] == [cube.name],
              "The manifest records the exported object")
        check(len(document["files"]) == 1
              and document["files"][0]["status"] == "EXPORTED"
              and os.path.isfile(document["files"][0]["path"]),
              "The manifest records the written GLB")
        check(document["files"][0]["rel"] == os.path.basename(
              document["files"][0]["path"]),
              "The written GLB also has a relative path")

        qc = document["qc"][cube.name]
        check(set(qc) == {"status", "mesh", "uv", "materials"},
              "Every object has mesh, UV, and material QC")
        check(isinstance(qc["mesh"]["findings"], dict)
              and isinstance(qc["uv"]["findings"], dict),
              "Mesh and UV findings are summary counts")
        check("material" not in set(key_names(qc))
              and "image" not in set(key_names(qc)),
              "Raw material and image objects are stripped")
        json.dumps(document, allow_nan=False)
        check(True, "The manifest is cleanly JSON-serializable")

        check(document["status"] == "PASSED",
              "The manifest status is exactly PASSED for clean exported QC")

        # All-skipped re-export must not report PASSED or claim objects exported.
        settings.export_overwrite = False
        select(cube)
        check(bpy.ops.geprep.export_glb() == {"FINISHED"},
              "All-skipped export still returns FINISHED")
        with open(path, encoding="utf-8") as handle:
            skipped_doc = json.load(handle)
        check(skipped_doc["status"] == "INSPECT"
              and skipped_doc["objects"] == []
              and len(skipped_doc["files"]) == 1
              and skipped_doc["files"][0]["status"] == "SKIPPED",
              "All-skipped manifest has status INSPECT and empty objects list")

        # Partial export: only EXPORTED objects appear in manifest objects.
        cube2 = make_cube("Cube2")
        select(cube, cube2)
        check(bpy.ops.geprep.export_glb() == {"FINISHED"},
              "Partial export with one skipped and one new file runs")
        with open(path, encoding="utf-8") as handle:
            partial_doc = json.load(handle)
        partial_statuses = [item["status"] for item in partial_doc["files"]]
        check(partial_doc["objects"] == [cube2.name]
              and sorted(partial_statuses) == ["EXPORTED", "SKIPPED"]
              and partial_doc["status"] == "PASSED",
              "Partial manifest objects lists only EXPORTED objects")

    print("ALL MANIFEST EXPORT TESTS PASSED")

finally:
    for key, value in saved.items():
        setattr(settings, key, value)

    settings.export_results.clear()

    for item in made_objects:
        bpy.data.objects.remove(item, do_unlink=True)

    for mesh in made_meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)

    for material in made_materials:
        bpy.data.materials.remove(material)

    print("Temporary test data removed")
""")
