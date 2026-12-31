# Blender test: Batch 2 non-batch medium fixes and parity checks.
import os
import stat
import tempfile

import bpy
from mathutils import Matrix

from geprep.helpers import editors as editors_mod
from geprep.operations import export as export_mod
from geprep.operations import manifest as manifest_mod
from geprep.operations import prepare as prepare_mod
from geprep.operations import origin as origin_ops
from geprep.operations.uv import apply_uv_density
from geprep.operations import uv as uv_ops
from geprep.operations.mesh import MESH_FINDINGS, inspect_base_mesh
from geprep.operators import export as op_export
from geprep.operators import origin as op_origin


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


def make_mesh_object(name, verts=None, faces=None, uvs=None, collection=None):
    mesh = bpy.data.meshes.new(name + "_mesh")
    verts = verts or [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    faces = faces or [(0, 1, 2, 3)]
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    layer = mesh.uv_layers.new(name="UVMap")
    if uvs is None:
        uvs = [(0, 0), (1, 0), (1, 1), (0, 1)] * len(faces)
    for loop, uv in zip(layer.data, uvs):
        loop.uv = uv
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


made_objects, made_meshes, made_materials = [], [], []
old_umask = os.umask(0o022)
try:
    # 1. show_uv_editor reuses an existing UV editor over Paint/View Image Editors.
    win = bpy.context.window
    areas = win.screen.areas if win and win.screen.areas else []
    if len(areas) >= 2:
        area_a, area_b = areas[0], areas[1]
        orig_types = (area_a.type, area_b.type)
        try:
            area_a.type = "IMAGE_EDITOR"
            area_b.type = "IMAGE_EDITOR"
            space_a = area_a.spaces.active
            space_b = area_b.spaces.active
            space_a.mode = "PAINT"
            space_b.mode = "UV"

            captured = []
            orig_run_when_ready = editors_mod.run_when_ready
            orig_open_window = editors_mod.open_new_window

            def fake_ready(window, area, callback, **kwargs):
                captured.append((window, area, callback))

            def refuse_new_window(context):
                raise AssertionError("open_new_window should not be called when a UV editor exists")

            editors_mod.run_when_ready = fake_ready
            editors_mod.open_new_window = refuse_new_window
            try:
                editors_mod.show_uv_editor(bpy.context, frame_selected=False)
            finally:
                editors_mod.run_when_ready = orig_run_when_ready
                editors_mod.open_new_window = orig_open_window

            check(
                len(captured) == 1 and captured[0][1].as_pointer() == area_b.as_pointer(),
                "show_uv_editor picks the existing UV editor rather than a Paint editor",
            )
            check(
                space_a.mode == "PAINT" and space_b.mode == "UV",
                "show_uv_editor leaves other Paint/View Image Editors untouched",
            )

            # Without an existing UV editor, the fallback Image Editor is set to UV.
            space_b.mode = "VIEW"
            editors_mod.run_when_ready = fake_ready
            try:
                editors_mod.show_uv_editor(bpy.context, frame_selected=False)
            finally:
                editors_mod.run_when_ready = orig_run_when_ready
            check(
                captured[-1][1] in {area_a, area_b}
                and (area_a.spaces.active.mode == "UV" or area_b.spaces.active.mode == "UV"),
                "show_uv_editor sets space.mode='UV' on the fallback Image Editor",
            )
        finally:
            area_a.type, area_b.type = orig_types
    else:
        check(False, "Expected at least two areas in background window for UV editor test")

    # 2. OriginRecoveryError returns FINISHED (commits undo) rather than CANCELLED.
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        obj.select_set(False)
    origin_obj = make_mesh_object("OriginOpMesh")
    made_objects.append(origin_obj)
    made_meshes.append(origin_obj.data)
    origin_obj.select_set(True)
    bpy.context.view_layer.objects.active = origin_obj

    orig_move = op_origin.move_mesh_origins

    def raise_recovery(context, targets):
        raise origin_ops.OriginRecoveryError("simulated partial rollback. Use Undo")

    from types import SimpleNamespace

    reports = []
    fake_self = SimpleNamespace(
        position="C",
        depth="CENTER",
        report=lambda level, text: reports.append((set(level), text)),
    )
    op_origin.move_mesh_origins = raise_recovery
    try:
        op_result = op_origin.GEPREP_OT_set_origin.execute(fake_self, bpy.context)
    finally:
        op_origin.move_mesh_origins = orig_move

    check(
        op_result == {"FINISHED"}
        and len(reports) == 1
        and reports[0][0] == {"ERROR"}
        and "INCOMPLETE" in reports[0][1],
        "GEPREP_OT_set_origin reports INCOMPLETE and returns FINISHED on OriginRecoveryError",
    )

    # 3. Duplicate Materials isolates copies per (source, material).
    shared_mat = bpy.data.materials.new("Batch2_SharedMat")
    made_materials.append(shared_mat)
    shared_mat.use_nodes = True

    src_a = make_mesh_object("SrcA")
    src_b = make_mesh_object("SrcB")
    made_objects.extend([src_a, src_b])
    made_meshes.extend([src_a.data, src_b.data])
    src_a.data.materials.append(shared_mat)
    src_a.data.materials.append(shared_mat)
    src_b.data.materials.append(shared_mat)

    planned = {src_a: "PrepA", src_b: "PrepB"}
    copies = prepare_mod.create_prepare_copies(
        [src_a, src_b], planned, duplicate_materials=True
    )
    try:
        mat_a0 = copies[src_a].material_slots[0].material
        mat_a1 = copies[src_a].material_slots[1].material
        mat_b0 = copies[src_b].material_slots[0].material
        check(
            mat_a0 is mat_a1 and mat_a0 is not mat_b0 and mat_a0 is not shared_mat,
            "Duplicate Materials shares copies within one object but isolates across objects",
        )
        mat_a0.diffuse_color = (1.0, 0.0, 0.0, 1.0)
        check(mat_b0.diffuse_color != (1.0, 0.0, 0.0, 1.0), "Editing one copy's material does not affect another copy")
    finally:
        prepare_mod.remove_prepare_copies(copies)

    # 4. export_directory preference fallback when scene export_folder is empty.
    # Enable through Preferences so Blender creates preferences.addons['geprep'].
    bpy.ops.preferences.addon_disable(module="geprep")
    bpy.ops.preferences.addon_enable(module="geprep")
    prefs_entry = bpy.context.preferences.addons.get("geprep")
    check(prefs_entry is not None, "GEPrep addon preferences entry is available")

    with tempfile.TemporaryDirectory() as folder:
        pref_dir = os.path.join(folder, "pref_exports")
        prefs = prefs_entry.preferences
        old_pref_dir = prefs.export_directory
        old_scene_folder = scene.geprep.export_folder
        prefs.export_directory = pref_dir
        scene.geprep.export_folder = ""

        try:
            for obj in list(bpy.context.selected_objects):
                obj.select_set(False)
            export_obj = make_mesh_object("PrefExportCube")
            made_objects.append(export_obj)
            made_meshes.append(export_obj.data)
            export_obj.select_set(True)
            bpy.context.view_layer.objects.active = export_obj

            result = bpy.ops.geprep.export_glb()
            glbs = [
                name for name in os.listdir(pref_dir)
                if name.endswith(".glb")
            ] if os.path.isdir(pref_dir) else []
            check(
                set(result) == {"FINISHED"} and len(glbs) == 1,
                "Export uses preferences.export_directory when scene export_folder is empty",
            )

            prefs.export_directory = ""
            try:
                op_export.export_folder(scene.geprep, context=bpy.context)
                raised = False
            except ValueError:
                raised = True
            check(raised, "Empty scene and preference export folders still raise ValueError")
        finally:
            prefs.export_directory = old_pref_dir
            scene.geprep.export_folder = old_scene_folder

    # 5. Real GLB export + cleanup suppression + JSON permissions.
    with tempfile.TemporaryDirectory() as folder:
        dest = os.path.join(folder, "real_export.glb")
        unit_scale = 1.0
        os.umask(0o022)
        size = export_mod.export_glb_job(
            bpy.context, [export_obj], dest, "SEPARATE", unit_scale,
            materials=False, tangents=False, overwrite=True,
        )
        check(
            size > 0 and stat.S_IMODE(os.stat(dest).st_mode) == 0o644,
            "Real export_glb_job produces a 0644 GLB under umask 022",
        )

        os.chmod(dest, 0o640)
        export_mod.export_glb_job(
            bpy.context, [export_obj], dest, "SEPARATE", unit_scale,
            materials=False, tangents=False, overwrite=True,
        )
        check(stat.S_IMODE(os.stat(dest).st_mode) == 0o640, "Overwrite export preserves existing target mode")

        # Force temp unlink to fail during cleanup after hard-link publish.
        real_unlink = export_mod.os.unlink
        dest2 = os.path.join(folder, "nolinkclean.glb")

        def locked_temp_unlink(path):
            if os.path.basename(str(path)).startswith(".geprep-") and str(path).endswith(".glb"):
                raise PermissionError("simulated temp file lock")
            return real_unlink(path)

        export_mod.os.unlink = locked_temp_unlink
        try:
            size2 = export_mod.export_glb_job(
                bpy.context, [export_obj], dest2, "SEPARATE", unit_scale,
                materials=False, tangents=False, overwrite=False,
            )
        finally:
            export_mod.os.unlink = real_unlink

        check(
            size2 > 0 and os.path.isfile(dest2) and stat.S_IMODE(os.stat(dest2).st_mode) == 0o644,
            "A PermissionError unlinking temp in finally does not fail a published GLB",
        )
        check(stat.S_IMODE(os.stat(os.path.join(folder, "real_export.glb")).st_mode) == 0o640, "Target mode unchanged")

        report_path = os.path.join(folder, "qc_report.json")
        manifest_mod.write_json(report_path, {"ok": True})
        check(
            stat.S_IMODE(os.stat(report_path).st_mode) == 0o644,
            "Batch-style JSON write produces 0644 permissions",
        )

    # 6. Vectorized UV / counts-only mesh QC parity and pin/density foreach behavior.
    def brute_islands(mesh, coords, epsilon=0.000001):
        parents = list(range(len(mesh.polygons)))

        def root(i):
            while parents[i] != i:
                parents[i] = parents[parents[i]]
                i = parents[i]
            return i

        def join(a, b):
            a, b = root(a), root(b)
            if a != b:
                parents[b] = a

        def match(x, y):
            return abs(x[0] - y[0]) <= epsilon and abs(x[1] - y[1]) <= epsilon

        sides = [[] for _ in mesh.edges]
        for poly in mesh.polygons:
            loops = list(poly.loop_indices)
            for cur, nxt in zip(loops, loops[1:] + loops[:1]):
                loop = mesh.loops[cur]
                a, b = coords[cur], coords[nxt]
                if loop.vertex_index > mesh.loops[nxt].vertex_index:
                    a, b = b, a
                sides[loop.edge_index].append((poly.index, a, b))

        for adj in sides:
            for i, (fa, sa, ea) in enumerate(adj):
                for fb, sb, eb in adj[i + 1:]:
                    if match(sa, sb) and match(ea, eb):
                        join(fa, fb)

        groups = {}
        for poly in mesh.polygons:
            groups.setdefault(root(poly.index), []).append(poly.index)
        return sorted(sorted(g) for g in groups.values())

    def sorted_islands(islands):
        return sorted(sorted(g) for g in islands)

    uv_obj = make_mesh_object("UVParityMesh")
    made_objects.append(uv_obj)
    made_meshes.append(uv_obj.data)
    uv_layer = uv_obj.data.uv_layers.active
    for idx, loop in enumerate(uv_layer.data):
        loop.uv = ((idx % 4) * 0.13, (idx % 3) * 0.21)

    name, coords = uv_ops.read_uv_map(uv_obj.data)
    expected_coords = [[float(l.uv[0]), float(l.uv[1])] for l in uv_layer.data]
    flat_new = [float(value) for row in coords for value in row]
    flat_expected = [value for row in expected_coords for value in row]
    check(
        name == "UVMap" and flat_new == flat_expected,
        "read_uv_map foreach_get returns exact per-loop UV coordinates",
    )

    islands_new = uv_ops.find_uv_islands(uv_obj.data, coords)
    check(
        sorted_islands(islands_new) == brute_islands(uv_obj.data, expected_coords),
        "Quantized UV island dict matches brute-force island grouping",
    )

    # Non-manifold edge with many stacked coincident quads (repeated mesh edges via bmesh-like build).
    nfaces = 40
    nm_verts = [(0, 0, 0), (1, 0, 0)] + [(i * 0.1, 1, 0) for i in range(nfaces * 2)]
    nm_faces = [(0, 1, 2 + 2 * i, 2 + 2 * i + 1) for i in range(nfaces)]
    nm_obj = make_mesh_object("NonManifoldUV", verts=nm_verts, faces=nm_faces)
    made_objects.append(nm_obj)
    made_meshes.append(nm_obj.data)
    nm_coords_arr = nm_obj.data.uv_layers.active.data
    for loop in nm_coords_arr:
        loop.uv = (0.25, 0.25)
    _, nm_coords = uv_ops.read_uv_map(nm_obj.data)
    check(
        sorted_islands(uv_ops.find_uv_islands(nm_obj.data, nm_coords))
        == brute_islands(nm_obj.data, [[float(l.uv[0]), float(l.uv[1])] for l in nm_coords_arr]),
        f"Quantized UV islands match brute force on a {nfaces}-face non-manifold edge",
    )

    for label, mesh_obj in [("UVParityMesh", uv_obj), ("NonManifoldUV", nm_obj), ("OriginOpMesh", origin_obj)]:
        mesh = mesh_obj.data
        found_lists, totals_a = inspect_base_mesh(mesh, mesh_obj.matrix_world, 1.0, 0.0001)
        counts, totals_b = inspect_base_mesh(mesh, mesh_obj.matrix_world, 1.0, 0.0001, counts_only=True)
        expected = {key: len(found_lists[key]) for key, _label, _mode in MESH_FINDINGS}
        check(
            counts == expected and totals_a == totals_b,
            f"counts_only mesh inspection matches list counts on {label}",
        )

    # Pinned UV detection via foreach_get and foreach_set UV writes.
    pin_uv_obj = make_mesh_object("PinDensityMesh", verts=[(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)])
    made_objects.append(pin_uv_obj)
    made_meshes.append(pin_uv_obj.data)
    layer = pin_uv_obj.data.uv_layers.active
    for loop in layer.data:
        loop.uv = tuple(loop.uv)
    layer.data[0].pin_uv = True

    try:
        uv_ops.plan_uv_density(pin_uv_obj.data, Matrix.Identity(4), 1.0, width=1024, height=1024, target=1024.0)
        pin_rejected = False
    except ValueError as error:
        pin_rejected = "pinned" in str(error).lower()

    check(pin_rejected, "plan_uv_density rejects pinned UVs read via foreach_get")
    layer.data[0].pin_uv = False

    bpy.context.view_layer.update()
    changed, message = apply_uv_density(bpy.context, pin_uv_obj, width=1024, height=1024, target=1024.0)
    check(changed, f"apply_uv_density with foreach_set changes UVs ({message})")
    result_uv = uv_ops.inspect_uv_mesh(pin_uv_obj.data, pin_uv_obj.matrix_world, 1.0, width=1024, height=1024, target=1024.0, tolerance=10.0)
    check(abs(result_uv["density"] - 1024.0) < 2.0, "Density after foreach_set UV writes matches target 1024 px/m")

    print("ALL MEDIUM OPERATIONS TESTS PASSED")

finally:
    os.umask(old_umask)
    for obj in list(made_objects):
        try:
            bpy.data.objects.remove(obj, do_unlink=True)
        except (ReferenceError, RuntimeError):
            pass
    for mesh in list(made_meshes):
        try:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except (ReferenceError, RuntimeError):
            pass
    for mat in list(made_materials):
        try:
            if mat.users == 0:
                bpy.data.materials.remove(mat)
        except (ReferenceError, RuntimeError):
            pass
