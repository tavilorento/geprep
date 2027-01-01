# Blender test: targeted operator and operation coverage for Batch 3.
import json

import bmesh
import bpy
from mathutils import Matrix

from geprep.helpers import editors as editors_mod
from geprep.helpers.node_chain import encode_chain
from geprep.operations import naming as naming_ops
from geprep.operations.checker import apply_checker_preview, restore_checker_previews
from geprep.operations.mesh import (
    build_dissolve_degenerate_mesh,
    build_merge_by_distance_mesh,
    build_triangulate_mesh,
)
from geprep.operations.origin import local_bounds_point
from geprep.operations.uv import apply_uv_density, measure_uv_density

def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


made_objects, made_meshes, made_materials, made_groups = [], [], [], []


def make_mesh(name, verts=None, faces=None, uvs=None):
    mesh = bpy.data.meshes.new(name + "_mesh")
    mesh.from_pydata(
        verts or [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)],
        [],
        faces or [(0, 1, 2, 3)],
    )
    mesh.update()
    layer = mesh.uv_layers.new(name="UVMap")
    coords = uvs or [(0, 0), (1, 0), (1, 1), (0, 1)] * len(mesh.polygons)
    for loop, co in zip(layer.data, coords):
        loop.uv = co
    made_meshes.append(mesh)
    return mesh


def make_obj(name, verts=None, faces=None, uvs=None):
    mesh = make_mesh(name, verts=verts, faces=faces, uvs=uvs)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    made_objects.append(obj)
    return obj


def select_only(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()


CUBE_VERTS = [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]
CUBE_FACES = [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]

scene = bpy.context.scene
settings = scene.geprep
ui_state = bpy.context.window_manager.geprep_ui

saved_settings = {
    key: getattr(settings, key)
    for key in (
        "prepare_include_children",
        "prepare_use_sm_prefix",
        "prepare_number_variants",
        "prepare_duplicate_materials",
        "uv_open_editor",
        "name_new",
        "name_find",
        "name_replace",
    )
}
saved_zoom = ui_state.mesh_zoom_selection
saved_xray = ui_state.mesh_xray_selection

try:
    # 1. prepare_copy and remove_prepared_copies operators + slim batch records.
    settings.prepare_include_children = True
    settings.prepare_use_sm_prefix = True
    settings.prepare_duplicate_materials = False
    parent_obj = make_obj("PrepParent")
    child_obj = make_obj("PrepChild")
    child_obj.parent = parent_obj
    parent_obj.hide_render = True
    select_only(parent_obj)

    check(bpy.ops.geprep.prepare_copy() == {"FINISHED"}, "Prepare Copy operator finishes")
    batches = settings.prepare_batches
    check(len(batches) == 1, "Prepare Copy records one batch")
    batch = batches[0]
    check(
        not hasattr(batch, "selection") and not hasattr(batch, "original_active"),
        "Prepared batch records omit unused selection/original_active fields",
    )
    by_source = {e.source: e for e in batch.entries}
    dup_parent = by_source[parent_obj].duplicate
    dup_child = by_source[child_obj].duplicate
    dup_child_name = dup_child.name
    check(
        parent_obj.hide_viewport and parent_obj.hide_render and dup_parent and dup_child,
        "Originals hidden and copies created",
    )

    select_only(dup_child)
    check(bpy.ops.geprep.remove_prepared_copies() == {"FINISHED"}, "Remove one selected prepared copy finishes")
    check(
        bpy.data.objects.get(dup_child_name) is None
        and not child_obj.hide_viewport
        and not child_obj.hide_render
        and parent_obj.hide_viewport
        and parent_obj.hide_render
        and len(batch.entries) == 1,
        "Partial removal removes only child copy, restores its visibility, and keeps parent copy",
    )

    select_only(dup_parent)
    check(bpy.ops.geprep.remove_prepared_copies() == {"FINISHED"}, "Remove remaining prepared copy finishes")
    check(
        len(settings.prepare_batches) == 0
        and not parent_obj.hide_viewport
        and parent_obj.hide_render
        and not child_obj.hide_viewport,
        "Final removal restores parent visibility and removes the empty batch",
    )

    # 2. Modifiers apply: enabled applied, disabled kept, shape keys skipped.
    mod_obj = make_obj("ModBevelObj", verts=CUBE_VERTS, faces=CUBE_FACES)
    bevel = mod_obj.modifiers.new("BevelOn", "BEVEL")
    bevel.width = 0.05
    mirror = mod_obj.modifiers.new("MirrorOff", "MIRROR")
    mirror.show_viewport = False
    select_only(mod_obj)
    before_polys = len(mod_obj.data.polygons)
    check(bpy.ops.geprep.apply_modifiers() == {"FINISHED"}, "Apply Modifiers operator finishes")
    mres = settings.modifier_results[0]
    check(
        mres.status == "APPLIED" and mres.applied == 1 and mres.disabled == 1
        and "BevelOn" not in [m.name for m in mod_obj.modifiers]
        and "MirrorOff" in [m.name for m in mod_obj.modifiers]
        and len(mod_obj.data.polygons) > before_polys,
        "Enabled bevel applied and disabled mirror kept with correct report counts",
    )

    shape_obj = make_obj("ModShapeObj", verts=CUBE_VERTS, faces=CUBE_FACES)
    shape_obj.shape_key_add(name="Basis")
    shape_obj.modifiers.new("BevelShape", "BEVEL")
    select_only(shape_obj)
    check(bpy.ops.geprep.apply_modifiers() == {"FINISHED"}, "Apply Modifiers with shape keys finishes with per-item result")
    check(
        settings.modifier_results[0].status == "SKIPPED"
        and "shape keys" in settings.modifier_results[0].message.lower()
        and "BevelShape" in [m.name for m in shape_obj.modifiers],
        "Shape-keyed object modifier apply is SKIPPED and leaves modifier intact",
    )

    # 3. Naming operator actions and 255-byte assignment on a real Object.
    n1 = make_obj("NameSourceA")
    n2 = make_obj("NameSourceB")
    bpy.ops.object.select_all(action="DESELECT")
    n1.select_set(True)
    n2.select_set(True)
    bpy.context.view_layer.objects.active = n1
    settings.name_new = "GroupName"
    check(bpy.ops.geprep.rename_objects(action="NEW") == {"FINISHED"}, "Rename NEW operator runs")
    check(sorted([n1.name, n2.name]) == ["GroupName", "GroupName.001"], "Rename NEW assigns exact numbered names")
    settings.name_find = "Group"
    settings.name_replace = "Crate"
    check(bpy.ops.geprep.rename_objects(action="REPLACE") == {"FINISHED"}, "Rename REPLACE operator runs")
    check(sorted([n1.name, n2.name]) == ["CrateName", "CrateName.001"], "Rename REPLACE produces exact names")

    expected_name = naming_ops.truncate_name_bytes("é" * 200, 251) + ".001"
    naming_ops.assign_object_name(n2, expected_name)
    check(n2.name == expected_name and len(n2.name.encode("utf-8")) <= 255, "assign_object_name assigns exact <=255-byte UTF-8 name")

    # 4. Mesh fix builders and TRIANGULATE operator.
    tri_src = make_obj("TriSource")
    t_work, _ = build_triangulate_mesh(tri_src.data)
    check(t_work is not None and len(t_work.polygons) == 2 and len(tri_src.data.polygons) == 1, "build_triangulate_mesh triangulates a copy and leaves source unchanged")
    bpy.data.meshes.remove(t_work)

    merge_verts = [(0,0,0),(2,0,0),(2,2,0),(0,2,0),(0,0,2),(2,0,2),(2,2,2),(0,2,2), (0.00005, 0, 0)]
    merge_mesh = make_mesh("MergeTest", verts=merge_verts, faces=CUBE_FACES)
    m_work, _ = build_merge_by_distance_mesh(
        merge_mesh, matrix_world=Matrix.Identity(4), unit_scale=1.0, distance=0.001
    )
    check(m_work is not None and len(m_work.vertices) == 8, "build_merge_by_distance_mesh merges a nearby vertex")
    bpy.data.meshes.remove(m_work)

    d_mesh = make_mesh("DissolveTest", verts=[(0,0,0),(1,0,0),(1,0.00002,0),(0,1,0)], faces=[(0,1,2,3)])
    d_work, _ = build_dissolve_degenerate_mesh(
        d_mesh, matrix_world=Matrix.Identity(4), unit_scale=1.0, distance=0.001
    )
    check(d_work is not None and len(d_work.vertices) < 4, "build_dissolve_degenerate_mesh collapses tiny edge in copy")
    bpy.data.meshes.remove(d_work)

    select_only(tri_src)
    check(bpy.ops.geprep.mesh_fix(action="TRIANGULATE") == {"FINISHED"}, "mesh_fix TRIANGULATE operator finishes")
    check(len(tri_src.data.polygons) == 2 and settings.mesh_fix_results[0].status == "CHANGED", "Operator triangulates quad and records CHANGED")

    # 5. orient_uvs in Edit Mode (compare UVs after leaving Edit Mode).
    o_uv = make_obj("OrientOpQuad", uvs=[(0.5, 0.75), (0.25, 0.5), (0.5, 0.25), (0.75, 0.5)])
    select_only(o_uv)
    win = bpy.context.window
    vl_area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    vl_reg = next(r for r in vl_area.regions if r.type == "WINDOW")

    with bpy.context.temp_override(window=win, area=vl_area, region=vl_reg, screen=win.screen):
        bpy.ops.object.mode_set(mode="EDIT")
        bm = bmesh.from_edit_mesh(o_uv.data)
        for face in bm.faces:
            face.select = True
        bmesh.update_edit_mesh(o_uv.data)
        res_orient = bpy.ops.geprep.orient_uvs(action="RIGHT")
        bpy.ops.object.mode_set(mode="OBJECT")

    uv_after = [tuple(l.uv) for l in o_uv.data.uv_layers.active.data]
    check(res_orient == {"FINISHED"} and len(uv_after) == 4 and uv_after != [(0.5, 0.75), (0.25, 0.5), (0.5, 0.25), (0.75, 0.5)], "orient_uvs RIGHT rotates a rotated island in Edit Mode and writes UVs")

    for loop in o_uv.data.uv_layers.active.data:
        loop.pin_uv = True
    with bpy.context.temp_override(window=win, area=vl_area, region=vl_reg, screen=win.screen):
        bpy.ops.object.mode_set(mode="EDIT")
        bm = bmesh.from_edit_mesh(o_uv.data)
        for face in bm.faces:
            face.select = True
        bmesh.update_edit_mesh(o_uv.data)
        res_pin = bpy.ops.geprep.orient_uvs(action="RIGHT")
        bpy.ops.object.mode_set(mode="OBJECT")
    for loop in o_uv.data.uv_layers.active.data:
        loop.pin_uv = False
    check(res_pin == {"CANCELLED"}, "orient_uvs refuses pinned islands with CANCELLED and no change")

    # 6. select_mesh_finding and select_uv_finding enter Edit Mode cleanly.
    f_obj = make_obj("FindingObj")
    bm = bmesh.new()
    bm.from_mesh(f_obj.data)
    bm.verts.new((5.0, 5.0, 5.0))
    bm.to_mesh(f_obj.data)
    bm.free()
    f_obj.data.update()
    for loop in f_obj.data.uv_layers.active.data:
        loop.uv = (4.0, 4.0)
    ui_state.mesh_zoom_selection = False
    ui_state.mesh_xray_selection = False
    settings.uv_open_editor = False
    select_only(f_obj)

    with bpy.context.temp_override(window=win, area=vl_area, region=vl_reg, screen=win.screen):
        check(bpy.ops.geprep.check_mesh() == {"FINISHED"}, "check_mesh finishes in VIEW_3D override")
        r_m = bpy.ops.geprep.select_mesh_finding(object_key=str(f_obj.as_pointer()), finding="loose_vertices")
        m_mode = bpy.context.mode
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        check(bpy.ops.geprep.check_uvs() == {"FINISHED"}, "check_uvs finishes in VIEW_3D override")
        r_u = bpy.ops.geprep.select_uv_finding(object_key=str(f_obj.as_pointer()), finding="outside_tile")
        u_mode = bpy.context.mode
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

    check(r_m == {"FINISHED"} and m_mode == "EDIT_MESH", "select_mesh_finding enters Edit Mode in VIEW_3D context")
    check(r_u == {"FINISHED"} and u_mode == "EDIT_MESH", "select_uv_finding enters Edit Mode and restores mode cleanly")

    # 7. inspect_node / show_shader_node through a group node.
    node_obj = make_obj("NodeObj")
    mat = bpy.data.materials.new("NodeMat")
    made_materials.append(mat)
    group_tree = bpy.data.node_groups.new("InnerGroup", "ShaderNodeTree")
    made_groups.append(group_tree)
    inner_tex = group_tree.nodes.new("ShaderNodeTexImage")
    group_node = mat.node_tree.nodes.new("ShaderNodeGroup")
    group_node.node_tree = group_tree
    node_obj.data.materials.append(mat)
    select_only(node_obj)

    nd_area = next(a for a in win.screen.areas if a.type == "DOPESHEET_EDITOR")
    orig_area_type = nd_area.type
    nd_area.type = "NODE_EDITOR"
    try:
        sp = nd_area.spaces.active
        sp.tree_type = "ShaderNodeTree"
        sp.pin = False
        nd_reg = next(r for r in nd_area.regions if r.type == "WINDOW")
        good_chain = encode_chain([group_node], inner_tex)
        with bpy.context.temp_override(window=win, area=nd_area, region=nd_reg, screen=win.screen):
            r_node = bpy.ops.geprep.inspect_node(
                object_key=str(node_obj.as_pointer()), slot=1,
                material=mat.name, node_chain=good_chain,
            )
            editors_mod.unregister()
            r_stale = bpy.ops.geprep.inspect_node(
                object_key=str(node_obj.as_pointer()), slot=1,
                material=mat.name, node_chain=json.dumps(["MissingGroup", "MissingNode"]),
            )
            editors_mod.unregister()
        check(r_node == {"FINISHED"} and inner_tex.select, "inspect_node enters group chain and selects inner node")
        check(r_stale == {"CANCELLED"}, "inspect_node refuses stale node chains with CANCELLED")
    finally:
        editors_mod.unregister()
        nd_area.type = orig_area_type

    # 8. Checker preview mesh cleanup across UV-density swap, restore, and deletion.
    c_obj = make_obj("CheckerNoSlots")
    select_only(c_obj)
    apply_checker_preview(bpy.context, c_obj, style="DIRECTION", width=256, height=256)
    first_mesh = c_obj.data
    first_name = first_mesh.name
    check(first_mesh.get("geprep_preview_mesh") is True and c_obj.geprep_checker.active, "Checker preview mesh is tagged")

    current_density = measure_uv_density(c_obj.data, c_obj.matrix_world, 1.0)["density"] or 1024.0
    bpy.context.view_layer.update()
    changed_uv, _ = apply_uv_density(bpy.context, c_obj, target=current_density * 2.0)
    check(
        changed_uv
        and c_obj.data.name != first_name
        and bpy.data.meshes.get(first_name) is None
        and c_obj.geprep_checker.active,
        "UV density swap during checker removes detached old preview mesh and keeps preview active",
    )

    detached_name = c_obj.data.name
    replacement_mesh = c_obj.data.copy()
    c_obj.data = replacement_mesh
    made_meshes.append(replacement_mesh)
    restored, errors = restore_checker_previews(bpy.context, objects=[c_obj])
    check(
        restored == 1 and not errors and not c_obj.geprep_checker.active
        and bpy.data.meshes.get(detached_name) is None,
        "Checker restore removes detached tagged preview meshes and restores state",
    )

    c_del = make_obj("CheckerDeleteMe")
    apply_checker_preview(bpy.context, c_del, style="PLAIN", width=256, height=256)
    del_mesh_name = c_del.data.name
    bpy.data.objects.remove(c_del, do_unlink=True)
    restore_checker_previews(bpy.context)
    check(bpy.data.meshes.get(del_mesh_name) is None, "Deleting a checked object cleans its detached preview mesh on restore cleanup")

    # 9. local_bounds_point NaN check on a real mesh.
    nan_obj = make_obj("NaNMesh")
    nan_mesh = nan_obj.data
    try:
        nan_mesh.vertices[0].co.x = float("nan")
    except (ValueError, TypeError):
        check(True, "Blender RNA refuses NaN coordinate assignment directly")
    else:
        try:
            local_bounds_point(nan_mesh, "C", "CENTER")
        except ValueError:
            check(True, "local_bounds_point raises ValueError on NaN mesh coordinates")
        else:
            raise AssertionError("local_bounds_point accepted NaN coordinates")

    print("ALL OPERATIONS COVERAGE TESTS PASSED")

finally:
    editors_mod.unregister()
    for key, value in saved_settings.items():
        setattr(settings, key, value)
    ui_state.mesh_zoom_selection = saved_zoom
    ui_state.mesh_xray_selection = saved_xray
    settings.prepare_batches.clear()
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
    for mat in made_materials:
        try:
            if mat.users == 0:
                bpy.data.materials.remove(mat)
        except (ReferenceError, RuntimeError):
            pass
    for group in made_groups:
        try:
            if group.users == 0:
                bpy.data.node_groups.remove(group)
        except (ReferenceError, RuntimeError):
            pass
