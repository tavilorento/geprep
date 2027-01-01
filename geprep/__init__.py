# Register, unregister, and reload modules.

bl_info = {
    "name": "GEPrep",
    "author": "tavilorento",
    "version": (1, 2, 0),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar > GEPrep",
    "description": "Prepare game environment assets",
    "category": "Object",
}


import bpy

from . import auto_load
from . import addon_updater_ops

auto_load.init()


def _unregister_module_hooks():
    for module in reversed(getattr(auto_load, "modules", None) or ()):
        if module.__name__ == __name__:
            continue

        hook = getattr(module, "unregister", None)
        if not callable(hook):
            continue

        try:
            hook()
        except Exception as error:
            print(f"GEPrep: cleanup hook {module.__name__} failed: {error}")


def _unregister_registered_classes(classes):
    for cls in reversed(list(classes or ())):
        if not getattr(cls, "is_registered", False):
            continue

        try:
            bpy.utils.unregister_class(cls)
        except Exception as error:
            print(f"GEPrep: could not unregister {cls.__name__}: {error}")


def _teardown_registration():
    """Idempotent reverse teardown, safe after a partial register()."""
    _unregister_module_hooks()
    _unregister_registered_classes(getattr(auto_load, "ordered_classes", None))
    _unregister_registered_classes(addon_updater_ops.classes)

    try:
        addon_updater_ops.updater.clear_state()
    except Exception:
        pass

    for name in (
        "ran_auto_check_install_popup",
        "ran_update_success_popup",
        "ran_background_check",
    ):
        if hasattr(addon_updater_ops, name):
            setattr(addon_updater_ops, name, False)


def register():
    try:
        addon_updater_ops.register(bl_info)
        auto_load.register()
    except Exception:
        try:
            _teardown_registration()
        except Exception as cleanup_error:
            print(f"GEPrep: rollback cleanup reported: {cleanup_error}")

        raise


def unregister():
    _teardown_registration()

