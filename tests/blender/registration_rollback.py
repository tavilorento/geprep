# Blender test: transactional register() rollback and clean re-enable.
import importlib
import os
import sys

import addon_utils
import bpy

module_name = os.environ.get("ADDON_MODULE", "geprep")
pkg = importlib.import_module(module_name)


def fail(error):
    raise error


def check(condition, message):
    assert condition, message
    print(f"PASS: {message}")


def module_sub(name):
    return sys.modules[f"{pkg.__name__}.{name}"]


def refresh_pkg():
    global pkg
    pkg = importlib.import_module(module_name)


def props_present():
    return (
        hasattr(bpy.types.Scene, "geprep")
        and hasattr(bpy.types.Object, "geprep_checker")
        and hasattr(bpy.types.WindowManager, "geprep_ui")
    )


def no_classes_left():
    auto_load = module_sub("auto_load")
    updater_ops = module_sub("addon_updater_ops")
    classes = list(auto_load.ordered_classes) + list(updater_ops.classes)
    return all(not getattr(cls, "is_registered", False) for cls in classes)


check(props_present(), "Add-on starts enabled with properties attached")
addon_utils.disable(module_name, default_set=False, handle_error=fail)
check(not props_present() and no_classes_left(), "Clean disable removes properties and classes")

# 1. previews.register() runs, then raises: direct register() rolls back; direct register/unregister pairs.
previews_mod = module_sub("previews")
original_previews_register = previews_mod.register


def failing_previews_register():
    original_previews_register()
    raise RuntimeError("simulated previews.register failure after loading")


previews_mod.register = failing_previews_register
raised = False
try:
    pkg.register()
except RuntimeError as error:
    raised = "simulated previews.register failure" in str(error)
finally:
    previews_mod.register = original_previews_register

check(raised, "Failing previews.register() propagates its error")
check(
    not props_present()
    and no_classes_left()
    and previews_mod.preview_collections == {},
    "Transactional rollback removes properties, classes and preview collections",
)

pkg.register()
check(
    props_present()
    and not no_classes_left()
    and bool(previews_mod.preview_collections),
    "Direct geprep.register() succeeds cleanly after transient failure",
)
pkg.unregister()
check(
    not props_present() and no_classes_left(),
    "Direct geprep.unregister() cleanly removes direct registration",
)

# 2. addon_updater_ops.register() fails after registering classes -> addon_utils.enable can re-enable.
updater_ops = module_sub("addon_updater_ops")
original_updater_register = updater_ops.register


def failing_updater_register(info):
    original_updater_register(info)
    raise RuntimeError("simulated updater.register failure after classes")


updater_ops.register = failing_updater_register
try:
    failed_enable = addon_utils.enable(module_name, default_set=False, persistent=False)
finally:
    updater_ops.register = original_updater_register

check(failed_enable is None, "Injected updater registration failure makes enable fail once")
check(
    not props_present() and no_classes_left(),
    "Failed addon_utils.enable left no leaked updater or add-on classes",
)

reloaded = addon_utils.enable(module_name, default_set=False, persistent=False, handle_error=fail)
check(
    reloaded is not None and props_present(),
    "addon_utils.enable re-enables the add-on cleanly after rollback",
)
refresh_pkg()

# 3. A failure inside auto_load.register() itself rolls back cleanly (direct pair).
addon_utils.disable(module_name, default_set=False, handle_error=fail)
auto_load = module_sub("auto_load")
original_auto_register = auto_load.register


def failing_auto_register():
    original_auto_register()
    raise RuntimeError("simulated auto_load.register failure at end")


auto_load.register = failing_auto_register
auto_raised = False
try:
    pkg.register()
except RuntimeError:
    auto_raised = True
finally:
    auto_load.register = original_auto_register

check(
    auto_raised and not props_present() and no_classes_left(),
    "auto_load.register() failure unwinds all registered classes and properties",
)
pkg.register()
check(props_present() and not no_classes_left(), "Re-register after auto_load failure succeeds")
pkg.unregister()
check(not props_present() and no_classes_left(), "Cleanup after auto_load failure test leaves clean state")

# Enable through addon_utils again for timer/settings checks and final lifecycle cycles.
addon_utils.enable(module_name, default_set=False, persistent=False, handle_error=fail)
refresh_pkg()
check(props_present(), "Add-on enabled through addon_utils before timer and final checks")

# 4. run_when_ready timers are tracked and cancelled by editors.unregister().
editors_mod = module_sub("helpers.editors")
window = bpy.context.window
area = next(iter(window.screen.areas)) if window and window.screen.areas else None

if area is not None:
    before_timers = set(editors_mod._ACTIVE_TIMERS)
    editors_mod.run_when_ready(window, area, lambda: None, tries=40, interval=30.0)
    new_timers = set(editors_mod._ACTIVE_TIMERS) - before_timers
    check(
        len(new_timers) == 1
        and all(bpy.app.timers.is_registered(fn) for fn in new_timers),
        "run_when_ready registers and tracks its timer",
    )
    editors_mod.unregister()
    check(
        not (set(editors_mod._ACTIVE_TIMERS) - before_timers)
        and all(not bpy.app.timers.is_registered(fn) for fn in new_timers),
        "editors.unregister() cancels pending timers cleanly",
    )
else:
    check(True, "No window area in this context; timer handle check skipped")

# 5. settings.unregister() is idempotent; full disable/enable cycles stay clean.
settings_mod = module_sub("settings")
settings_mod.unregister()
settings_mod.unregister()
check(
    not props_present(),
    "settings.unregister() is idempotent when properties are already removed",
)
settings_mod.register()
check(props_present(), "settings.register() restores properties after idempotent unregister")

for round_number in range(2):
    addon_utils.disable(module_name, default_set=False, handle_error=fail)
    check(not props_present() and no_classes_left(), f"Final cycle {round_number + 1}: clean disable")
    addon_utils.enable(module_name, default_set=False, persistent=False, handle_error=fail)
    check(props_present(), f"Final cycle {round_number + 1}: clean re-enable")

print("ALL REGISTRATION ROLLBACK TESTS PASSED")
