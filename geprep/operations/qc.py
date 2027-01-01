"""Collect compact QC results for manifests and batch reports.

The result holds counts and summary values, never vertex or face index
lists, so a dense 100k-polygon mesh cannot make the report unreadable.
Material and texture details keep their full messages and findings.
"""

import bpy

from .manifest import json_safe, posix_text
from .materials import inspect_object_materials, worst_status
from .mesh import MESH_FINDINGS, inspect_base_mesh
from .uv import UV_FINDINGS, inspect_uv_mesh

DEFAULT_MESH_DISTANCE = 0.0001
DEFAULT_UV_WIDTH = 2048
DEFAULT_UV_HEIGHT = 2048
DEFAULT_UV_TARGET = 512.0
DEFAULT_UV_TOLERANCE = 10.0
DEFAULT_MATERIAL_MAX_SIZE = 4096

CHECKER_ACTIVE_MESSAGE = (
    "A checker preview is active, so the real materials are hidden. "
    "Remove the checker and check again"
)


def finding_message(finding_labels, counts):
    """Describe nonzero findings without listing their elements."""
    parts = [
        f"{finding_labels[key]} ({count})"
        for key, count in counts.items()
        if count
    ]

    return "Findings: " + ", ".join(parts) if parts else ""


def inspect_mesh_qc(
    obj,
    *,
    unit_scale,
    distance,
    allow_open_boundaries=False,
):
    """Return compact mesh findings for one object."""
    parameters = {
        "distance": distance,
        "unit_scale": unit_scale,
        "allow_open_boundaries": bool(allow_open_boundaries),
    }

    try:
        counts, totals = inspect_base_mesh(
            obj.data,
            obj.matrix_world,
            unit_scale,
            distance,
            counts_only=True,
        )
    except Exception as error:
        return {
            "status": "FAILED",
            "message": str(error),
            "totals": {},
            "findings": {},
            "parameters": parameters,
        }

    labels = {key: label for key, label, _ in MESH_FINDINGS}
    ignored = {"boundaries"} if allow_open_boundaries else set()
    significant = [
        key
        for key, count in counts.items()
        if count and key not in ignored
    ]

    if not totals[0]:
        status = "INSPECT"
        message = "Mesh is empty"
    elif significant:
        status = "INSPECT"
        message = finding_message(
            labels,
            {k: v for k, v in counts.items() if k not in ignored},
        )
    else:
        status = "PASSED"
        message = ""

    return {
        "status": status,
        "message": message,
        "totals": {
            "vertices": totals[0],
            "edges": totals[1],
            "faces": totals[2],
            "triangles": totals[3],
        },
        "findings": counts,
        "parameters": parameters,
    }


def inspect_uv_qc(
    obj,
    *,
    unit_scale,
    uv_name,
    width,
    height,
    target,
    tolerance,
):
    """Return compact UV findings for one object."""
    parameters = {
        "uv_name": uv_name,
        "width": width,
        "height": height,
        "target": target,
        "tolerance": tolerance,
        "unit_scale": unit_scale,
    }

    try:
        result = inspect_uv_mesh(
            obj.data,
            obj.matrix_world,
            unit_scale,
            uv_name=uv_name,
            width=width,
            height=height,
            target=target,
            tolerance=tolerance,
        )
    except Exception as error:
        return {
            "status": "FAILED",
            "message": str(error),
            "findings": {},
            "parameters": parameters,
        }

    labels = dict(UV_FINDINGS)
    counts = {
        key: len(result["findings"].get(key, ()))
        for key, _ in UV_FINDINGS
    }
    status = "INSPECT" if any(counts.values()) else "PASSED"

    return {
        "status": status,
        "message": finding_message(labels, counts),
        "uv_name": result["uv_name"],
        "density": result["density"],
        "minimum_density": result["minimum_density"],
        "maximum_density": result["maximum_density"],
        "coverage": result["coverage"],
        "island_count": len(result["islands"]),
        "mismatched_islands": len(result["mismatched_islands"]),
        "unmeasurable_islands": len(result["unmeasurable_islands"]),
        "findings": counts,
        "parameters": parameters,
    }


def posix_texture_paths(report):
    """Return the material report with forward-slash texture file paths.

    Copies the dictionaries it changes, so the shared image cache and the
    report the UI reads stay untouched.
    """
    materials = []

    for material in report.get("materials", ()):
        if "textures" not in material:
            materials.append(material)
            continue

        textures = [
            {**texture, "filepath": posix_text(texture.get("filepath"))}
            for texture in material["textures"]
        ]
        materials.append({**material, "textures": textures})

    return {**report, "materials": materials}


def inspect_materials_qc(
    obj,
    *,
    max_size,
    image_cache,
    image_names,
    input_root=None,
):
    """Return the material report for one object."""
    checker = getattr(obj, "geprep_checker", None)

    if checker is not None and getattr(checker, "active", False):
        return {
            "status": "INSPECT",
            "message": CHECKER_ACTIVE_MESSAGE,
            "material_count": 0,
            "image_count": 0,
            "empty_slots": 0,
            "materials": [],
        }

    try:
        report = inspect_object_materials(
            obj,
            image_cache=image_cache,
            max_size=max_size,
            image_names=image_names,
            path_root=input_root,
        )
        return posix_texture_paths(report)
    except Exception as error:
        return {
            "status": "FAILED",
            "message": str(error),
            "material_count": 0,
            "image_count": 0,
            "empty_slots": 0,
            "materials": [],
        }


def inspect_object_qc(
    obj,
    *,
    unit_scale,
    mesh_distance,
    uv_name,
    uv_width,
    uv_height,
    uv_target,
    uv_tolerance,
    material_max_size,
    image_cache,
    image_names,
    allow_open_boundaries=False,
    input_root=None,
):
    """Return mesh, UV, and material results for one object."""
    mesh = inspect_mesh_qc(
        obj,
        unit_scale=unit_scale,
        distance=mesh_distance,
        allow_open_boundaries=allow_open_boundaries,
    )
    uv = inspect_uv_qc(
        obj,
        unit_scale=unit_scale,
        uv_name=uv_name,
        width=uv_width,
        height=uv_height,
        target=uv_target,
        tolerance=uv_tolerance,
    )
    materials = inspect_materials_qc(
        obj,
        max_size=material_max_size,
        image_cache=image_cache,
        image_names=image_names,
        input_root=input_root,
    )

    return {
        "status": worst_status(
            (mesh["status"], uv["status"], materials["status"])
        ),
        "mesh": mesh,
        "uv": uv,
        "materials": materials,
    }


def collect_qc(
    objects,
    *,
    unit_scale,
    mesh_distance=DEFAULT_MESH_DISTANCE,
    uv_name="",
    uv_width=DEFAULT_UV_WIDTH,
    uv_height=DEFAULT_UV_HEIGHT,
    uv_target=DEFAULT_UV_TARGET,
    uv_tolerance=DEFAULT_UV_TOLERANCE,
    material_max_size=DEFAULT_MATERIAL_MAX_SIZE,
    allow_open_boundaries=False,
    input_root=None,
):
    """Collect QC for objects, sorted by name, as JSON-ready data."""
    objects = sorted(objects, key=lambda obj: (obj.name.casefold(), obj.name))
    image_cache = {}
    image_names = frozenset(image.name for image in bpy.data.images)
    records = {}

    for obj in objects:
        records[obj.name] = inspect_object_qc(
            obj,
            unit_scale=unit_scale,
            mesh_distance=mesh_distance,
            uv_name=uv_name,
            uv_width=uv_width,
            uv_height=uv_height,
            uv_target=uv_target,
            uv_tolerance=uv_tolerance,
            material_max_size=material_max_size,
            image_cache=image_cache,
            image_names=image_names,
            allow_open_boundaries=allow_open_boundaries,
            input_root=input_root,
        )

    return {
        "status": worst_status(
            record["status"] for record in records.values()
        ),
        "objects": json_safe(records),
    }
