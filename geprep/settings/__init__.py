"""Settings registration hooks and the property groups attached to Blender types."""

import bpy

from .checker import GEPREP_PG_checker_record
from .scene import GEPREP_PG_settings
from .ui_state import GEPREP_PG_ui

__all__ = [
    "GEPREP_PG_checker_record",
    "GEPREP_PG_settings",
    "GEPREP_PG_ui",
]


def register():
    bpy.types.Scene.geprep = bpy.props.PointerProperty(
        type=GEPREP_PG_settings,
    )
    bpy.types.Object.geprep_checker = bpy.props.PointerProperty(
        type=GEPREP_PG_checker_record,
    )
    bpy.types.WindowManager.geprep_ui = bpy.props.PointerProperty(
        type=GEPREP_PG_ui,
        options={"SKIP_SAVE"},
    )


def unregister():
    for owner, name in (
        (bpy.types.WindowManager, "geprep_ui"),
        (bpy.types.Object, "geprep_checker"),
        (bpy.types.Scene, "geprep"),
    ):
        if hasattr(owner, name):
            try:
                delattr(owner, name)
            except (AttributeError, TypeError):
                pass
