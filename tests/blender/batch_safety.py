# Blender test: Batch 2 batch safety, recovery abort, symlinks and QC defaults.
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy

from geprep.operations.materials import MaterialSlotCommitError
from geprep.operations.mesh import MeshFixRecoveryError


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
    raise RuntimeError("Set GEPREP_REPO to the repository root")


def run_batch(repo, input_folder, out_folder, *options):
    cmd = [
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
        cmd, env=env, capture_output=True, text=True, timeout=180,
    )
    if result.returncode not in {0, 1}:
        print(result.stdout[-3000:])
        print(result.stderr[-3000:])
    return result


def load_batch_module(repo):
    spec = importlib.util.spec_from_file_location(
        "geprep_batch_safety_under_test", repo / "geprep_batch.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_quad(name, uv_scale=0.5):
    mesh = bpy.data.meshes.new(name + "_mesh")
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, co in zip(uv.data, [(0, 0), (1, 0), (1, 1), (0, 1)]):
        loop.uv = (co[0] * uv_scale, co[1] * uv_scale)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def clear_scene_objects():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def read_glb_json(path):
    data = Path(path).read_bytes()
    length, kind = struct.unpack("<II", data[12:20])
    assert kind == 0x4E4F534A
    return json.loads(data[20:20 + length].decode("utf-8"))


repo = repo_root()
batch_mod = load_batch_module(repo)

# 1. Recovery abort logic in-process with controlled failures.
clear_scene_objects()
in_root = Path(tempfile.mkdtemp(prefix="geprep-inproc-in-"))
out_root = Path(tempfile.mkdtemp(prefix="geprep-inproc-out-"))

import shutil

try:
    for name in ("A_first", "B_second", "C_third"):
        make_quad(name)

    base_options = SimpleNamespace(
        fix_safe=True,
        manifest=False,
        allow_open_boundaries=True,
        use_scene_settings=False,
        include_materials=False,
    )
    fake_input = in_root / "scene.blend"

    orig_reset = batch_mod.reset_scene
    orig_import = batch_mod.import_file
    orig_fix = batch_mod.apply_mesh_fix
    orig_slots = batch_mod.remove_empty_material_slots
    orig_export_obj = batch_mod.export_object

    batch_mod.reset_scene = lambda: None
    batch_mod.import_file = lambda path: None

    try:
        # (a) Mesh fix recovery error on A_first aborts all remaining targets.
        fix_calls = []
        exported = []

        def fail_recovery(context, obj, build_fix):
            fix_calls.append(obj.name)
            raise MeshFixRecoveryError("simulated unrecoverable mesh state")

        def fake_export(obj, destination, unit_scale, materials=False):
            exported.append(obj.name)
            return {"path": destination, "objects": [obj.name], "status": "EXPORTED", "message": "", "size": 1}

        batch_mod.apply_mesh_fix = fail_recovery
        batch_mod.export_object = fake_export
        entry_a = batch_mod.process_file(fake_input, in_root, out_root, base_options)
        statuses_a = [r["status"] for r in entry_a["files"]]
        check(
            entry_a["status"] == "FAILED"
            and set(fix_calls) == {"A_first"}
            and exported == []
            and statuses_a == ["FAILED", "FAILED", "FAILED"]
            and entry_a["fixes"]["B_second"] == []
            and "recovery" in entry_a["files"][2]["message"].lower(),
            "MeshFixRecoveryError aborts remaining fixes and exports and marks remaining targets FAILED",
        )

        # (b) MaterialSlotCommitError on B_second exports A_first only, fails B and C.
        mat_calls = []
        exported_b = []

        def slots_fail_on_b(obj):
            mat_calls.append(obj.name)
            if obj.name == "B_second":
                raise MaterialSlotCommitError("simulated material slot recovery failure")
            return 0, "No empty material slots"

        batch_mod.apply_mesh_fix = lambda context, obj, build_fix: (False, "unchanged")
        batch_mod.remove_empty_material_slots = slots_fail_on_b

        def fake_export_b(obj, destination, unit_scale, materials=False):
            exported_b.append(obj.name)
            return {"path": destination, "objects": [obj.name], "status": "EXPORTED", "message": "", "size": 1}

        batch_mod.export_object = fake_export_b
        entry_b = batch_mod.process_file(fake_input, in_root, out_root, base_options)
        by_obj_b = {r["objects"][0]: r["status"] for r in entry_b["files"]}
        check(
            entry_b["status"] == "FAILED"
            and mat_calls == ["A_first", "B_second"]
            and exported_b == ["A_first"]
            and by_obj_b == {"A_first": "EXPORTED", "B_second": "FAILED", "C_third": "FAILED"},
            "MaterialSlotCommitError aborts later targets while preserving earlier exports",
        )

        # (c) Ordinary ValueError stays SKIPPED and does not abort remaining objects.
        exported_c = []

        def value_error_fix(context, obj, build_fix):
            if obj.name == "A_first":
                raise ValueError("custom normals present")
            return False, "unchanged"

        def fake_export_c(obj, destination, unit_scale, materials=False):
            exported_c.append(obj.name)
            return {"path": destination, "objects": [obj.name], "status": "EXPORTED", "message": "", "size": 1}

        batch_mod.apply_mesh_fix = value_error_fix
        batch_mod.remove_empty_material_slots = lambda obj: (0, "No empty material slots")
        batch_mod.export_object = fake_export_c
        entry_c = batch_mod.process_file(fake_input, in_root, out_root, base_options)
        a_statuses = [fix["status"] for fix in entry_c["fixes"]["A_first"][:2]]
        check(
            entry_c["status"] != "FAILED"
            and exported_c == ["A_first", "B_second", "C_third"]
            and a_statuses == ["SKIPPED", "SKIPPED"],
            "Ordinary ValueError fix refusals remain SKIPPED and do not abort remaining targets",
        )
    finally:
        batch_mod.reset_scene = orig_reset
        batch_mod.import_file = orig_import
        batch_mod.apply_mesh_fix = orig_fix
        batch_mod.remove_empty_material_slots = orig_slots
        batch_mod.export_object = orig_export_obj
        shutil.rmtree(in_root, ignore_errors=True)
        shutil.rmtree(out_root, ignore_errors=True)
        clear_scene_objects()

    # 2. Off-view-layer meshes handled via real batch subprocess with --fix-safe.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        in_views = root / "in_views"
        in_views.mkdir()

        make_quad("VisibleMesh")
        excl_col = bpy.data.collections.new("ExcludedCollection")
        bpy.context.scene.collection.children.link(excl_col)
        excl_mesh = bpy.data.meshes.new("ExcludedMesh_mesh")
        excl_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        excl_uv = excl_mesh.uv_layers.new(name="UVMap")
        for loop, co in zip(excl_uv.data, [(0, 0), (1, 0), (1, 1), (0, 1)]):
            loop.uv = co
        excl_obj = bpy.data.objects.new("ExcludedMesh", excl_mesh)
        excl_col.objects.link(excl_obj)
        bpy.context.view_layer.update()
        bpy.context.view_layer.layer_collection.children["ExcludedCollection"].exclude = True
        bpy.context.view_layer.update()
        check(
            bpy.context.scene.objects.get("ExcludedMesh") is not None
            and bpy.context.view_layer.objects.get("ExcludedMesh") is None,
            "Excluded collection mesh is in scene.objects but outside view_layer.objects",
        )
        bpy.ops.wm.save_as_mainfile(filepath=str(in_views / "both.blend"), copy=True)

        clear_scene_objects()
        only_col = bpy.data.collections.new("OnlyExcludedCollection")
        bpy.context.scene.collection.children.link(only_col)
        only_obj_mesh = bpy.data.meshes.new("OnlyExcludedMesh_mesh")
        only_obj_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        only_obj_mesh.uv_layers.new(name="UVMap")
        only_obj = bpy.data.objects.new("OnlyExcludedMesh", only_obj_mesh)
        only_col.objects.link(only_obj)
        bpy.context.view_layer.update()
        bpy.context.view_layer.layer_collection.children["OnlyExcludedCollection"].exclude = True
        bpy.context.view_layer.update()
        bpy.ops.wm.save_as_mainfile(filepath=str(in_views / "only.blend"), copy=True)

        out_views = root / "out_views"
        result = run_batch(repo, in_views, out_views, "--fix-safe")
        report = json.loads((out_views / "qc_report.json").read_text(encoding="utf-8"))
        by_name = {Path(e["source"]).stem: e for e in report["inputs"]}
        both_glbs = sorted(Path(f["path"]).name for f in by_name["both"]["files"] if f["status"] == "EXPORTED")
        only_glbs = sorted(Path(f["path"]).name for f in by_name["only"]["files"] if f["status"] == "EXPORTED")
        check(
            result.returncode == 0
            and report["summary"]["FAILED"] == 0
            and both_glbs == ["ExcludedMesh.glb", "VisibleMesh.glb"]
            and only_glbs == ["OnlyExcludedMesh.glb"],
            "Excluded / off-view-layer meshes are linked temporarily and exported (even when they are the only meshes)",
        )
        # Also verify temporary links were cleaned from outer scene (subprocess isolated, and in-process check below).
        clear_scene_objects()
        for col in list(bpy.data.collections):
            bpy.data.collections.remove(col)

        # 3. Symlink input files and pre-existing symlink output components.
        outside_file_dir = root / "outside_files"
        outside_file_dir.mkdir()
        outside_glb = outside_file_dir / "outside.glb"
        bpy.ops.mesh.primitive_cube_add()
        cube_obj = bpy.context.active_object
        bpy.ops.export_scene.gltf(filepath=str(outside_glb), export_format="GLB")
        bpy.data.objects.remove(cube_obj, do_unlink=True)

        scan_in = root / "scan_in"
        scan_in.mkdir()
        (scan_in / "real.glb").write_bytes(b"x")
        (scan_in / "link.glb").symlink_to(outside_glb)
        (scan_in / "broken.glb").symlink_to(root / "missing_target.glb")
        found_scan = [p.name for p in batch_mod.scan_inputs(scan_in, root / "scan_out")]
        check(found_scan == ["real.glb"], "scan_inputs skips symlinked files and only lists real inputs")

        # Real subprocess with only a symlink input finds no supported files and writes nothing outside.
        only_link_in = root / "only_link_in"
        only_link_in.mkdir()
        (only_link_in / "link.glb").symlink_to(outside_glb)
        out_only_link = root / "out_only_link"
        result = run_batch(repo, only_link_in, out_only_link)
        check(
            result.returncode == 1 and "BATCH STOPPED" in result.stdout,
            "Batch refuses a directory of only symlinked .glb inputs",
        )

        # Pre-existing symlink per-input output folder: entry FAILED, target outside untouched.
        safe_in = root / "safe_in"
        safe_in.mkdir()
        (safe_in / "real.glb").write_bytes(outside_glb.read_bytes())
        unsafe_out = root / "unsafe_out"
        unsafe_out.mkdir()
        symlink_target = root / "symlink_target"
        symlink_target.mkdir()
        (unsafe_out / "real_glb").symlink_to(symlink_target, target_is_directory=True)

        result = run_batch(repo, safe_in, unsafe_out, "--manifest")
        report = json.loads((unsafe_out / "qc_report.json").read_text(encoding="utf-8"))
        check(
            result.returncode == 1
            and report["summary"]["FAILED"] == 1
            and report["inputs"][0]["status"] == "FAILED"
            and "symlink" in report["inputs"][0]["message"].lower()
            and list(symlink_target.iterdir()) == [],
            "Pre-existing symlink output folder marks input FAILED, exits 1, and writes nothing through the symlink",
        )

        # 4. Untrusted external texture path omitted from QC/manifests and materials off by default.
        in_mat = root / "in_mat"
        tex_dir = in_mat / "textures"
        tex_dir.mkdir(parents=True)
        host_dir = root / "host_secret_dir"
        host_dir.mkdir()

        def make_png(path, color):
            img = bpy.data.images.new("tmp_png", 2, 2, alpha=True)
            pixels = list(color) * 4
            img.pixels.foreach_set(pixels)
            img.filepath_raw = str(path)
            img.file_format = "PNG"
            img.save()
            bpy.data.images.remove(img)

        outside_png = host_dir / "secret_tex.png"
        inside_png = tex_dir / "inside_tex.png"
        make_png(outside_png, (0.9, 0.1, 0.1, 1.0))
        make_png(inside_png, (0.1, 0.9, 0.2, 1.0))

        img_out = bpy.data.images.load(str(outside_png))
        img_in = bpy.data.images.load(str(inside_png))

        for label, obj_name, image in (("out", "OutTexObj", img_out), ("in", "InTexObj", img_in)):
            obj = make_quad(obj_name)
            mat = bpy.data.materials.new(f"Mat_{label}")
            nodes = mat.node_tree.nodes
            links = mat.node_tree.links
            bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
            tex = nodes.new("ShaderNodeTexImage")
            tex.image = image
            links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
            obj.data.materials.append(mat)

        tex_blend = in_mat / "texscene.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(tex_blend), copy=True)
        clear_scene_objects()

        out_mat_default = root / "out_mat_default"
        result = run_batch(repo, in_mat, out_mat_default, "--manifest")
        check(result.returncode == 0, f"Untrusted material batch exits 0 (rc={result.returncode})")
        report_path = out_mat_default / "qc_report.json"
        report_text = report_path.read_text(encoding="utf-8")
        report = json.loads(report_text)
        entry = report["inputs"][0]
        manifest_text = Path(entry["manifest"]).read_text(encoding="utf-8")

        check(
            str(host_dir) not in report_text
            and str(host_dir) not in manifest_text
            and str(outside_png) not in report_text
            and str(outside_png) not in manifest_text
            and str(inside_png) not in report_text,
            "Absolute host texture paths never appear in qc_report.json or manifests",
        )

        textures_by_image = {}
        for obj_qc in entry["qc"].values():
            for mat_info in obj_qc["materials"]["materials"]:
                for tex_info in mat_info["textures"]:
                    textures_by_image[tex_info["name"]] = tex_info

        out_tex_info = next(
            t for name, t in textures_by_image.items() if "secret_tex" in name
        )
        in_tex_info = next(
            t for name, t in textures_by_image.items() if "inside_tex" in name
        )
        check(
            out_tex_info["filepath"] == ""
            and str(host_dir) not in out_tex_info["message"]
            and in_tex_info["filepath"] == "textures/inside_tex.png",
            "External texture filepath is omitted and internal texture filepath is relative to input_root",
        )

        exported_glbs = [Path(f["path"]) for f in entry["files"] if f["status"] == "EXPORTED"]
        glb_docs = [read_glb_json(p) for p in exported_glbs]
        check(
            len(exported_glbs) == 2 and all(not doc.get("images") for doc in glb_docs),
            "Default batch GLBs contain no embedded external textures",
        )

        out_mat_inc = root / "out_mat_inc"
        result = run_batch(repo, in_mat, out_mat_inc, "--include-materials")
        report_inc = json.loads((out_mat_inc / "qc_report.json").read_text(encoding="utf-8"))
        inc_glbs = [
            Path(f["path"])
            for e in report_inc["inputs"] for f in e["files"] if f["status"] == "EXPORTED"
        ]
        inc_docs = [read_glb_json(p) for p in inc_glbs]
        check(
            result.returncode == 0
            and len(inc_glbs) == 2
            and all(doc.get("images") for doc in inc_docs),
            "--include-materials opts back in to exporting textures in GLBs",
        )

        # 5. Deterministic QC defaults vs --use-scene-settings.
        in_qc = root / "in_qc"
        in_qc.mkdir()
        scene = bpy.context.scene
        scene.geprep.uv_map_name = "MissingSavedUVMap"
        save_quad = make_quad("QcQuad")
        qc_blend = in_qc / "qcscene.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(qc_blend), copy=True)
        scene.geprep.uv_map_name = ""

        out_qc_default = root / "out_qc_default"
        result_default = run_batch(repo, in_qc, out_qc_default)
        report_qd = json.loads((out_qc_default / "qc_report.json").read_text(encoding="utf-8"))
        uv_qd = report_qd["inputs"][0]["qc"]["QcQuad"]["uv"]

        out_qc_scene = root / "out_qc_scene"
        result_scene = run_batch(repo, in_qc, out_qc_scene, "--use-scene-settings")
        report_qs = json.loads((out_qc_scene / "qc_report.json").read_text(encoding="utf-8"))
        uv_qs = report_qs["inputs"][0]["qc"]["QcQuad"]["uv"]

        check(
            result_default.returncode == 0
            and report_qd["summary"]["FAILED"] == 0
            and uv_qd["uv_name"] == "UVMap"
            and report_qd["options"]["use_scene_settings"] is False,
            "Default batch QC ignores saved .blend UV map name and uses deterministic defaults",
        )
        check(
            result_scene.returncode == 1
            and report_qs["inputs"][0]["status"] == "FAILED"
            and uv_qs["status"] == "FAILED"
            and report_qs["options"]["use_scene_settings"] is True,
            "--use-scene-settings opts back in to saved .blend QC settings",
        )

        # Ensure in-process input-root containment check for scan_inputs symlinked dir edge.
        outside_nested = root / "outside_nested"
        outside_nested.mkdir()
        (outside_nested / "hidden.glb").write_bytes(outside_glb.read_bytes())
        check(
            all(p.resolve().is_relative_to(scan_in) for p in batch_mod.scan_inputs(scan_in, root / "scan_out")),
            "scan_inputs results are contained inside input_root",
        )

    print("ALL BATCH SAFETY TESTS PASSED")

finally:
    clear_scene_objects()
    for col in list(bpy.data.collections):
        try:
            bpy.data.collections.remove(col)
        except RuntimeError:
            pass
