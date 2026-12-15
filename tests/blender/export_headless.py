# GEPrep specific: export_glb_job must not need a window or a viewport.
exec("""
import json
import os
import struct
import tempfile
import uuid

import bpy
from geprep.operations import export as ex


class HeadlessContext:
    window = None

    def __getattr__(self, name):
        return getattr(bpy.context, name)

    def temp_override(self, **kwargs):
        return bpy.context.temp_override(**kwargs)


prefix = f"GEPrepHeadless_{uuid.uuid4().hex[:6]}"
made_objects = []
made_meshes = []
made_materials = []


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def read_glb(path):
    data = open(path, "rb").read()
    magic, version, total = struct.unpack("<4sII", data[:12])
    length, kind = struct.unpack("<II", data[12:20])
    assert magic == b"glTF" and version == 2 and total == len(data)
    return json.loads(data[20:20 + length])


def make_cube(name, location=(0, 0, 0), size=1.0):
    half = size / 2
    vertices = [(-half, -half, -half), (half, -half, -half),
                (half, half, -half), (-half, half, -half),
                (-half, -half, half), (half, -half, half),
                (half, half, half), (-half, half, half)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(f"{prefix}_{name}_mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    mesh.uv_layers.new(name="UVMap")
    material = bpy.data.materials.new(f"{prefix}_{name}_mat")
    material.use_nodes = True
    mesh.materials.append(material)
    obj = bpy.data.objects.new(f"{prefix}_{name}", mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    made_objects.append(obj)
    made_meshes.append(mesh)
    made_materials.append(material)
    return obj


try:
    a = make_cube("A", location=(5, 0, 0))
    b = make_cube("B", location=(0, 3, 0))
    base_scenes = len(bpy.data.scenes)
    base_objects = len(bpy.data.objects)
    original_scene = bpy.context.scene

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "A.glb")
        size = ex.export_glb_job(
            HeadlessContext(),
            [a],
            path,
            "SEPARATE",
            1.0,
            materials=True,
            tangents=False,
            overwrite=True,
        )
        check(size == os.path.getsize(path) and size > 0,
              "A windowless context exports a GLB")
        document = read_glb(path)
        check([node["name"] for node in document["nodes"]] == [a.name],
              "The windowless export keeps the original object name")
        check(document["meshes"][0]["name"] == a.name,
              "The windowless export keeps the original mesh name")
        check(len(bpy.data.scenes) == base_scenes
              and len(bpy.data.objects) == base_objects,
              "No temporary scene or object is left behind")
        check(bpy.context.scene == original_scene,
              "The original scene is still active")
        check(not [name for name in os.listdir(folder)
                   if name.startswith(".geprep-")],
              "No temporary export file is left in the folder")

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "Props.glb")
        ex.export_glb_job(
            bpy.context,
            [a, b],
            path,
            "ASSET_PACK",
            1.0,
            materials=True,
            tangents=False,
            overwrite=True,
        )
        document = read_glb(path)
        check(sorted(node["name"] for node in document["nodes"])
              == sorted([a.name, b.name]),
              "The windowed path still writes every object in a pack")
        check(len(bpy.data.scenes) == base_scenes
              and len(bpy.data.objects) == base_objects,
              "A windowed export also leaves no temporary data")

    print("ALL HEADLESS EXPORT TESTS PASSED")

finally:
    for item in made_objects:
        bpy.data.objects.remove(item, do_unlink=True)
    for mesh in made_meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for material in made_materials:
        bpy.data.materials.remove(material)
    print("Temporary test data removed")
""")
