# Blender test: batch true FAILED exit 1, BatchError exits, .fbx and nested paths.
import json
import os
import subprocess
import sys
from pathlib import Path

import bpy


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def repo_root():
    value = os.environ.get("GEPREP_REPO")
    if value:
        return Path(value).resolve()
    if "--" in sys.argv:
        idx = sys.argv.index("--")
        if idx + 1 < len(sys.argv):
            return Path(sys.argv[idx + 1]).resolve().parents[2]
    raise RuntimeError("Set GEPREP_REPO or pass test path after --")


def run_raw_batch(repo, args):
    cmd = [
        bpy.app.binary_path,
        "--background",
        "--factory-startup",
        "--python",
        str(repo / "geprep_batch.py"),
        "--",
        *args,
    ]
    env = os.environ.copy()
    env.pop("ADDON_RESULT", None)
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)


def result_lines(stdout):
    return [line for line in stdout.splitlines() if line.startswith("GEPREP_RESULT ")]


repo = repo_root()
import tempfile

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    for existing in list(bpy.data.objects):
        bpy.data.objects.remove(existing, do_unlink=True)

    # 1. True FAILED input without --fail-on-inspect: enabled modifier blocks export.
    in_failed = root / "in_failed"
    in_failed.mkdir()
    mesh = bpy.data.meshes.new("FailCubeMesh")
    mesh.from_pydata(
        [(-0.5,-0.5,-0.5),(0.5,-0.5,-0.5),(0.5,0.5,-0.5),(-0.5,0.5,-0.5),
         (-0.5,-0.5,0.5),(0.5,-0.5,0.5),(0.5,0.5,0.5),(-0.5,0.5,0.5)],
        [],
        [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)],
    )
    mesh.update()
    mesh.uv_layers.new(name="UVMap")
    obj = bpy.data.objects.new("FailCube", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mod = obj.modifiers.new("SubsurfBlocker", "SUBSURF")
    mod.levels = 1
    mod.render_levels = 1
    bpy.ops.wm.save_as_mainfile(filepath=str(in_failed / "blocked.blend"), copy=True)

    out_failed = root / "out_failed"
    result = run_raw_batch(repo, ["--input", str(in_failed), "--out", str(out_failed), "--manifest"])
    report = json.loads((out_failed / "qc_report.json").read_text(encoding="utf-8"))
    entry = report["inputs"][0]
    payload = json.loads(result_lines(result.stdout)[0].split(" ", 1)[1]) if result_lines(result.stdout) else {}
    check(
        result.returncode == 1
        and report["summary"] == {"PASSED": 0, "INSPECT": 0, "FAILED": 1}
        and entry["status"] == "FAILED"
        and all(f["status"] == "FAILED" for f in entry["files"])
        and payload["failed"] == 1 and payload["passed"] == 0,
        "Modifier-blocked GLB export is true FAILED with exit code 1 without --fail-on-inspect",
    )

    # 2. BatchError exits: missing input, same input/output, empty input folder.
    out_missing = root / "out_missing"
    r_missing = run_raw_batch(repo, ["--input", str(root / "does_not_exist"), "--out", str(out_missing)])
    check(
        r_missing.returncode == 1
        and "BATCH STOPPED" in r_missing.stdout
        and not result_lines(r_missing.stdout)
        and not (out_missing / "qc_report.json").exists(),
        "Missing input folder raises BatchError with exit 1 and no GEPREP_RESULT",
    )

    r_same = run_raw_batch(repo, ["--input", str(in_failed), "--out", str(in_failed)])
    check(
        r_same.returncode == 1 and "BATCH STOPPED" in r_same.stdout and not result_lines(r_same.stdout),
        "Identical --input and --out raises BatchError with exit 1",
    )

    empty_in = root / "empty_in"
    empty_in.mkdir()
    out_empty = root / "out_empty"
    r_empty = run_raw_batch(repo, ["--input", str(empty_in), "--out", str(out_empty)])
    check(
        r_empty.returncode == 1 and "BATCH STOPPED" in r_empty.stdout and not result_lines(r_empty.stdout),
        "Input folder with no supported files raises BatchError with exit 1",
    )

    # 3. .fbx input and nested directory paths in one batch run.
    clear_mesh = obj
    for item in list(bpy.data.objects):
        item.select_set(False)
    fbx_obj_mesh = bpy.data.meshes.new("FbxMesh")
    fbx_obj_mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)], [], [(0,1,2)])
    fbx_obj_mesh.update()
    fbx_uv = fbx_obj_mesh.uv_layers.new(name="UVMap")
    for loop, co in zip(fbx_uv.data, [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]):
        loop.uv = co
    fbx_obj = bpy.data.objects.new("FbxAsset", fbx_obj_mesh)
    bpy.context.scene.collection.objects.link(fbx_obj)
    for item in list(bpy.data.objects):
        item.select_set(False)
    fbx_obj.select_set(True)
    bpy.context.view_layer.objects.active = fbx_obj

    in_mixed = root / "in_mixed"
    in_mixed.mkdir()
    fbx_path = in_mixed / "asset_fbx.fbx"
    fbx_res = bpy.ops.export_scene.fbx(filepath=str(fbx_path), use_selection=True)
    check("FINISHED" in fbx_res and fbx_path.is_file(), "Test .fbx input is exported")

    nested_dir = in_mixed / "sub" / "dir"
    nested_dir.mkdir(parents=True)
    for item in list(bpy.data.objects):
        item.select_set(False)
    fbx_obj.select_set(True)
    nested_glb = nested_dir / "nested.glb"
    bpy.ops.export_scene.gltf(filepath=str(nested_glb), export_format="GLB", use_selection=True)
    check(nested_glb.is_file(), "Nested test .glb input is exported")

    out_mixed = root / "out_mixed"
    result = run_raw_batch(repo, ["--input", str(in_mixed), "--out", str(out_mixed), "--manifest", "--allow-open-boundaries"])
    report = json.loads((out_mixed / "qc_report.json").read_text(encoding="utf-8"))
    by_kind = {e["kind"]: e for e in report["inputs"]}
    fbx_entry = by_kind.get("fbx")
    glb_entry = by_kind.get("glb")
    check(
        result.returncode == 0
        and report["summary"]["FAILED"] == 0
        and len(report["inputs"]) == 2
        and fbx_entry is not None and fbx_entry["source_rel"] == "asset_fbx.fbx"
        and fbx_entry["status"] != "FAILED"
        and all(f["status"] == "EXPORTED" and Path(f["path"]).is_file() for f in fbx_entry["files"]),
        f"Batch imports and exports a real .fbx input (status={fbx_entry['status'] if fbx_entry else None})",
    )
    expected_out_folder = (out_mixed / "sub" / "dir" / "nested_glb").resolve()
    check(
        glb_entry is not None
        and glb_entry["source_rel"] == "sub/dir/nested.glb"
        and Path(glb_entry["output_folder"]) == expected_out_folder
        and Path(glb_entry["manifest"]).is_file()
        and all(Path(f["path"]).is_file() for f in glb_entry["files"]),
        "Nested input paths preserve relative directories under --out",
    )

    bpy.data.objects.remove(fbx_obj, do_unlink=True)
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)
    bpy.data.meshes.remove(fbx_obj_mesh)

print("ALL BATCH MODES TESTS PASSED")
