# GEPrep specific: geprep_batch.py runs headless checks and clean exports.
exec("""
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import bpy


prefix = f"GEPrepBatch_{uuid.uuid4().hex[:6]}"
made_objects = []
made_meshes = []
made_materials = []


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def repo_root():
    value = os.environ.get("GEPREP_REPO")

    if value:
        return Path(value).resolve()

    if "--" in sys.argv:
        index = sys.argv.index("--")

        if index + 1 < len(sys.argv):
            return Path(sys.argv[index + 1]).resolve().parents[2]

    raise RuntimeError("Set GEPREP_REPO to the repository root")


def deselect_all():
    for item in list(bpy.context.selected_objects):
        item.select_set(False)


def set_uvs(mesh):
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


def make_object(name, vertices, faces, loose=()):
    mesh = bpy.data.meshes.new(f"{prefix}_{name}_mesh")
    mesh.from_pydata(list(vertices) + list(loose), [], list(faces))
    mesh.update()
    set_uvs(mesh)
    material = bpy.data.materials.new(f"{prefix}_{name}_mat")
    material.use_nodes = True
    mesh.materials.append(material)
    obj = bpy.data.objects.new(f"{prefix}_{name}", mesh)
    bpy.context.scene.collection.objects.link(obj)
    made_objects.append(obj)
    made_meshes.append(mesh)
    made_materials.append(material)
    return obj


def clear_scene():
    for item in list(bpy.data.objects):
        bpy.data.objects.remove(item, do_unlink=True)


def run_batch(repo, input_folder, out_folder, *options):
    command = [
        bpy.app.binary_path,
        "--background",
        "--factory-startup",
        "--python",
        str(repo / "geprep_batch.py"),
        "--",
        "--input",
        str(input_folder),
        "--out",
        str(out_folder),
        *options,
    ]
    env = os.environ.copy()
    env.pop("ADDON_RESULT", None)
    result = subprocess.run(
        command,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )

    if result.returncode not in {0, 1}:
        print(result.stdout[-3000:])
        print(result.stderr[-3000:])

    return result


def read_report(folder):
    path = Path(folder) / "qc_report.json"

    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def read_result_line(stdout):
    lines = [line for line in stdout.splitlines() if line.strip()]
    result_lines = [
        line for line in lines
        if line.startswith("GEPREP_RESULT ")
    ]
    check(len(result_lines) == 1,
          "The batch prints one GEPREP_RESULT line")
    wrote_index = next(
        (
            index for index, line in enumerate(lines)
            if line.startswith("Wrote ")
        ),
        None,
    )
    check(
        wrote_index is not None
        and wrote_index + 1 < len(lines)
        and lines[wrote_index + 1] == result_lines[0],
        "The GEPREP_RESULT line is printed after the human summary",
    )
    prefix, payload = result_lines[0].split(" ", 1)
    check(prefix == "GEPREP_RESULT",
          "The result line has the GEPREP_RESULT prefix")
    return json.loads(payload)


CUBE_VERTS = [
    (-0.5, -0.5, -0.5), (0.5, -0.5, -0.5),
    (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5),
    (-0.5, -0.5, 0.5), (0.5, -0.5, 0.5),
    (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5),
]
CUBE_FACES = [
    (0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
    (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
]
PLANE_VERTS = [
    (-0.5, -0.5, 0), (0.5, -0.5, 0),
    (0.5, 0.5, 0), (-0.5, 0.5, 0),
]
PLANE_FACES = [(0, 1, 2, 3)]


try:
    repo = repo_root()
    check((repo / "geprep_batch.py").is_file(),
          "The batch script is in the repository root")

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        input_glb = root / "input_glb"
        input_blend = root / "input_blend"
        input_glb.mkdir()
        input_blend.mkdir()

        clear_scene()
        cube = make_object("BatchCube", CUBE_VERTS, CUBE_FACES)
        deselect_all()
        cube.select_set(True)
        bpy.context.view_layer.objects.active = cube
        glb_path = input_glb / "cube.glb"
        result = bpy.ops.export_scene.gltf(
            filepath=str(glb_path),
            check_existing=False,
            export_format="GLB",
            use_selection=True,
            export_materials="EXPORT",
            export_yup=True,
            export_apply=False,
            export_animations=False,
        )
        check(result == {"FINISHED"} and glb_path.is_file(),
              "A test GLB input is written")

        clear_scene()
        lose = make_object(
            "BatchLooseCube",
            CUBE_VERTS,
            CUBE_FACES,
            loose=[(2.0, 2.0, 2.0)],
        )
        plane = make_object("BatchPlane", PLANE_VERTS, PLANE_FACES)
        blend_path = input_blend / "scene.blend"
        result = bpy.ops.wm.save_as_mainfile(
            filepath=str(blend_path),
            copy=True,
        )
        check(result == {"FINISHED"} and blend_path.is_file(),
              "A test blend input is written")

        out_glb = root / "out_glb"
        result = run_batch(repo, input_glb, out_glb, "--manifest")
        check(result.returncode == 0,
              "The batch run on a GLB finishes with exit code 0")
        report = read_report(out_glb)
        entry = report["inputs"][0]
        check(report["summary"] == {"PASSED": 0, "INSPECT": 1, "FAILED": 0},
              "A split-vertex imported GLB is reported as INSPECT")
        result_line = read_result_line(result.stdout)
        check(result_line == {
            "passed": 0,
            "inspect": 1,
            "failed": 0,
            "report": (out_glb / "qc_report.json").resolve().as_posix(),
        }, "The GEPREP_RESULT line parses and matches the report summary")
        check(entry["status"] == "INSPECT" and entry["files"],
              "The GLB entry is inspectable and has an exported file")
        check(entry["files"][0]["status"] == "EXPORTED"
              and Path(entry["files"][0]["path"]).is_file(),
              "The batch writes a clean GLB")
        manifest_path = Path(entry["manifest"])
        check(manifest_path.is_file(),
              "The batch writes a manifest for a GLB input")
        check(Path(entry["output_folder"]).name == "cube_glb",
              "The output folder is named after the file and its format")

        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)

        check(manifest["blend_file"] is None
              and manifest["blend_file_rel"] is None,
              "A GLB input has no blend file path")
        check(manifest["schema_version"] == 1
              and manifest["status"] == "INSPECT",
              "The manifest keeps the batch status")

        out_blend = root / "out_blend"
        result = run_batch(
            repo,
            input_blend,
            out_blend,
            "--fix-safe",
            "--manifest",
            "--allow-open-boundaries",
        )
        check(result.returncode == 0,
              "The batch run on a blend finishes with exit code 0")
        report = read_report(out_blend)
        entry = report["inputs"][0]
        check(entry["status"] == "PASSED",
              "Safe fixes and allowed boundaries pass")
        check(len(entry["files"]) == 2
              and all(item["status"] == "EXPORTED" for item in entry["files"]),
              "Both blend objects are exported")
        output_glbs = list((out_blend / "scene_blend").glob("*.glb"))
        check(len(output_glbs) == 2,
              "The blend output folder holds two GLBs")
        fixes = {
            item["fix"]: item
            for item in entry["fixes"].get(lose.name, [])
        }
        check(fixes.get("remove_loose", {}).get("status") == "CHANGED",
              "Remove Loose Geometry changes the loose cube")
        manifest_path = Path(entry["manifest"])
        check(manifest_path.is_file(),
              "The batch writes a manifest for a blend input")

        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)

        check(manifest["blend_file"] == blend_path.resolve().as_posix(),
              "The manifest records the opened blend file")
        check(manifest["blend_file_rel"] is not None,
              "The manifest has a relative blend path")
        check(manifest["status"] == entry["status"] == "PASSED",
              "The manifest status equals the batch report status PASSED")

        out_inspect = root / "out_inspect"
        result = run_batch(
            repo,
            input_blend,
            out_inspect,
            "--fail-on-inspect",
        )
        report = read_report(out_inspect)
        check(result.returncode == 1,
              "Fail on Inspect returns exit code 1 for open boundaries")
        check(report["summary"]["INSPECT"] == 1
              and report["inputs"][0]["status"] == "INSPECT",
              "The report keeps INSPECT separate from FAILED")
        result_line = read_result_line(result.stdout)
        check(result_line["inspect"] == 1 and result_line["failed"] == 0,
              "The GEPREP_RESULT line is printed before the inspect exit")

    print("ALL BATCH CLI TESTS PASSED")

finally:
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.materials):
        for item in list(collection):
            try:
                name = item.name
            except ReferenceError:
                continue

            if name.startswith(prefix):
                try:
                    collection.remove(item, do_unlink=True)
                except (ReferenceError, TypeError):
                    pass

    print("Temporary test data removed")
""")
