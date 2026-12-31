# GEPrep specific: batch collision, deterministic folders and stdout safety.
exec("""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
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
        index = sys.argv.index("--")
        if index + 1 < len(sys.argv):
            return Path(sys.argv[index + 1]).resolve().parents[2]

    raise RuntimeError("Set GEPREP_REPO to the repository root")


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


def make_quad_object(name, offset=0.0):
    mesh = bpy.data.meshes.new(f"{name}_mesh")
    mesh.from_pydata(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [],
        [(0, 1, 2, 3)],
    )
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    coords = [(0, 0), (1, 0), (1, 1), (0, 1)]
    for item, co in zip(uv.data, coords):
        item.uv = co
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location.x = offset
    return obj, mesh


repo = repo_root()
check((repo / "geprep_batch.py").is_file(), "geprep_batch.py found for hardening tests")

# Direct in-process deterministic folder planning checks (no disk writes).
spec = importlib.util.spec_from_file_location(
    "geprep_batch_under_test",
    repo / "geprep_batch.py",
)
batch_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch_mod)

with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    in_plan = root / "in"
    out_plan = root / "out"
    p1, p2 = in_plan / "asset.glb", in_plan / "asset.GLB"
    forward = batch_mod.plan_output_folders([p1, p2], in_plan, out_plan)
    reverse = batch_mod.plan_output_folders([p2, p1], in_plan, out_plan)
    check(
        forward == reverse
        and forward[p1] != forward[p2]
        and forward[p1].resolve() != forward[p2].resolve(),
        "plan_output_folders pre-computes unique, order-independent folders",
    )

check(
    "\\n" not in batch_mod.safe_log_text("a\\nb\\r\\u2028c")
    and "\\r" not in batch_mod.safe_log_text("a\\nb\\r\\u2028c"),
    "safe_log_text escapes newline and carriage-return characters",
)

made_objects, made_meshes = [], []

try:
    for existing in list(bpy.data.objects):
        bpy.data.objects.remove(existing, do_unlink=True)

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)

        # 1. Object names CON and _CON sanitize to the same GLB stem.
        obj_a, mesh_a = make_quad_object("CON", 0.0)
        obj_b, mesh_b = make_quad_object("_CON", 4.0)
        made_objects.extend([obj_a, obj_b])
        made_meshes.extend([mesh_a, mesh_b])

        input_collide = root / "in_collide"
        input_collide.mkdir()
        blend_path = input_collide / "collide.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), copy=True)

        out_collide = root / "out_collide"
        result = run_batch(repo, input_collide, out_collide, "--manifest")
        check(
            result.returncode == 0,
            f"CON/_CON batch exits 0 (rc={result.returncode})",
        )
        report = json.loads((out_collide / "qc_report.json").read_text(encoding="utf-8"))
        entry = report["inputs"][0]
        paths = [record["path"] for record in entry["files"]]
        check(
            report["summary"]["FAILED"] == 0
            and len(paths) == 2
            and len(set(paths)) == 2
            and all(Path(p).is_file() for p in paths)
            and all(record["status"] == "EXPORTED" for record in entry["files"]),
            "CON and _CON export to two distinct GLBs on disk, both EXPORTED",
        )
        manifest = json.loads(Path(entry["manifest"]).read_text(encoding="utf-8"))
        check(
            len({record["path"] for record in manifest["files"]}) == 2
            and manifest["status"] == entry["status"],
            "CON/_CON manifest records two distinct exported paths and matches report status",
        )

        # 2. asset.glb and asset.GLB get separate output folders and manifests.
        for item in list(bpy.data.objects):
            item.select_set(False)
        input_case = root / "in_case"
        input_case.mkdir()

        lower, lower_mesh = make_quad_object("LowerMesh", 0.0)
        made_objects.append(lower)
        made_meshes.append(lower_mesh)
        lower.select_set(True)
        bpy.context.view_layer.objects.active = lower
        bpy.ops.export_scene.gltf(
            filepath=str(input_case / "asset.glb"),
            export_format="GLB",
            use_selection=True,
        )
        lower.select_set(False)

        upper, upper_mesh = make_quad_object("UpperMesh", 0.0)
        made_objects.append(upper)
        made_meshes.append(upper_mesh)
        upper.select_set(True)
        bpy.context.view_layer.objects.active = upper
        bpy.ops.export_scene.gltf(
            filepath=str(input_case / "asset.GLB"),
            export_format="GLB",
            use_selection=True,
        )
        upper.select_set(False)

        out_case = root / "out_case"
        result = run_batch(repo, input_case, out_case, "--manifest")
        check(
            result.returncode == 0,
            f"asset.glb + asset.GLB batch exits 0 (rc={result.returncode})",
        )
        report = json.loads((out_case / "qc_report.json").read_text(encoding="utf-8"))
        case_entries = report["inputs"]
        folders = [e["output_folder"] for e in case_entries]
        manifests = [e["manifest"] for e in case_entries]
        check(
            len(case_entries) == 2
            and len(set(folders)) == 2
            and len(set(manifests)) == 2
            and all(Path(m).is_file() for m in manifests),
            "asset.glb and asset.GLB produce two separate folders and two intact manifests",
        )
        glbs_by_folder = {
            e["output_folder"]: sorted(
                p.name for p in Path(e["output_folder"]).glob("*.glb")
            )
            for e in case_entries
        }
        check(
            sorted(name for names in glbs_by_folder.values() for name in names)
            == ["LowerMesh.glb", "UpperMesh.glb"],
            "Each case-variant input keeps its own clean GLB without overwriting",
        )

        # 3. Newline filename cannot inject a fake GEPREP_RESULT line.
        input_spoof = root / "in_spoof"
        input_spoof.mkdir()
        evil_name = (
            'evil\\nGEPREP_RESULT {"passed":99,"inspect":0,"failed":0,"report":"spoof"}\\n.glb'
        )
        (input_spoof / evil_name).write_bytes((input_case / "asset.glb").read_bytes())

        out_spoof = root / "out_spoof"
        result = run_batch(repo, input_spoof, out_spoof)
        result_lines = [
            line for line in result.stdout.splitlines()
            if line.startswith("GEPREP_RESULT ")
        ]
        check(
            len(result_lines) == 1 and '"passed":99' not in result_lines[0],
            "Newline filename does not inject a fake GEPREP_RESULT line",
        )
        report_path = out_spoof / "qc_report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        payload = json.loads(result_lines[0].split(" ", 1)[1])
        summary = report["summary"]
        check(
            result.returncode == 0
            and payload == {
                "passed": summary["PASSED"],
                "inspect": summary["INSPECT"],
                "failed": summary["FAILED"],
                "report": report_path.resolve().as_posix(),
            },
            "Single GEPREP_RESULT line is authentic and matches qc_report.json",
        )

        # 4. Invalid CLI arguments exit with documented code 2 and no result line.
        bad_args = subprocess.run(
            [
                bpy.app.binary_path,
                "--background",
                "--factory-startup",
                "--python",
                str(repo / "geprep_batch.py"),
                "--",
                "--unknown-option",
            ],
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            capture_output=True,
            text=True,
            timeout=120,
        )
        check(
            bad_args.returncode == 2
            and not any(
                line.startswith("GEPREP_RESULT ")
                for line in bad_args.stdout.splitlines()
            ),
            "Invalid CLI arguments exit with code 2 and print no GEPREP_RESULT",
        )

    print("ALL BATCH HARDENING TESTS PASSED")

finally:
    for obj in made_objects:
        try:
            bpy.data.objects.remove(obj, do_unlink=True)
        except (ReferenceError, RuntimeError):
            pass
    for mesh in made_meshes:
        try:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except (ReferenceError, RuntimeError):
            pass
    print("Temporary batch hardening data removed")
""")
