# GEPrep tests

## Plain tests (`plain/`)

Pure-Python tests with small stand-ins for `bpy` and `mathutils`. `numpy` is
required; nothing starts Blender.

    PYTHONDONTWRITEBYTECODE=1 python tests/plain/_run_all.py

`_run_all.py` runs every non-underscore `tests/plain/*.py` in its own Python
subprocess and exits `1` if any script fails. Individual scripts can also be run
directly, e.g. `python tests/plain/manifest_logic.py`.

| Plain script | What it covers |
| --- | --- |
| `direction_checker_pixels.py` | Direction checker pixel layout and colors |
| `export_logic.py` | GLB stem sanitization, planning, GLB name rewrite, publish/cleanup and permissions, blockers |
| `manifest_logic.py` | Manifest path normalization, JSON safety, atomic `write_json` and file modes |
| `materials_logic.py` | Material slot removal/rollback, texture color space and group tracing |
| `node_chain.py` | Node-chain JSON encoding and group path resolution |
| `origin_logic.py` | Origin bounds/targets, NaN rejection, rollback and multi-step recovery errors |
| `prepare_naming_logic.py` | UTF-8 255-byte name budgeting, `reserve_name`, `plan_renames`, `plan_prepare_names`, hierarchy collection |
| `progress_logic.py` | Progress indicator lifecycle (`progress_begin`/`update`/`end`) |
| `unreal_bridge.py` | Unreal manifest schema/path hardening and `replace_existing=False` defaults |
| `uv_orientation_math.py` | UV orientation math, flatness tolerances, mirroring |
| `uv_overlap.py` | Bounded chunk rasterizer vs brute force, coverage/overlap, stacked-quad memory bound |

## Blender tests (`blender/`)

Each file in `blender/` (except `_run_in_blender.py`) is a Blender test script.
Some scripts are wrapped in `exec("""...""")` and others run as plain Python;
several need environment variables or `sys.argv` arguments, so **run them through
`_run_in_blender.py`**, not by pasting them into a GUI Python console.

### Full suite via build.py (recommended)

    python build.py --tests-only              # windowed tests too (opens Blender)
    python build.py --headless --tests-only   # headless only; skips # needs-window

`build.py` runs all plain tests first, builds a temporary legacy zip, unpacks it
into a temporary `BLENDER_USER_*` profile (never your real `~/.config/blender/`
settings), and runs each Blender test in its own Blender process through
`_run_in_blender.py`.

### Running a single test safely from the command line

`_run_in_blender.py` requires these environment variables:
- `ADDON_MODULE`: module name to enable with `addon_utils.enable` (e.g. `geprep`).
- `ADDON_ROOT`: absolute path to the installed add-on package folder under test
  (the folder containing that package's `__init__.py`). The runner fails if the
  enabled module's `__file__` is not inside `ADDON_ROOT`.
- `ADDON_RESULT`: absolute path where the runner writes the JSON result.
- `GEPREP_REPO`: checkout root used by batch tests to find `geprep_batch.py`.
  When unset, `batch_cli.py`, `batch_hardening.py`, `batch_safety.py`, and
  `batch_modes.py` derive it from the test file path after `--` (`tests/blender`
  is two levels below the checkout root).

Also point all four `BLENDER_USER_*` variables at **existing** temporary folders
before launching, and always pass `--background --factory-startup`:

    work=$(mktemp -d)
    mkdir -p "$work/scripts/addons" "$work/config" "$work/datafiles" "$work/extensions"
    cp -r geprep "$work/scripts/addons/geprep"
    BLENDER_USER_SCRIPTS="$work/scripts" \
    BLENDER_USER_CONFIG="$work/config" \
    BLENDER_USER_DATAFILES="$work/datafiles" \
    BLENDER_USER_EXTENSIONS="$work/extensions" \
    ADDON_MODULE=geprep \
    ADDON_ROOT="$work/scripts/addons/geprep" \
    ADDON_RESULT="$work/result.json" \
    GEPREP_REPO="$PWD" \
    blender --background --factory-startup \
      --python "$PWD/tests/blender/_run_in_blender.py" -- \
      "$PWD/tests/blender/lifecycle_properties.py"

The runner enables the add-on itself (via `addon_utils.enable`, so it does not
rely on pre-enabled preferences), skips scripts marked `# needs-window` in their
first 15 lines when `bpy.app.background` is true, and passes only when the script
prints at least one `PASS:` line and an `ALL ... PASSED` line and Blender exits
normally. Read `$work/result.json` for `status`, `passes`, and `error`.

### Blender test scripts

| Script | Window needed? | What it covers |
| --- | --- | --- |
| `lifecycle.py` | No | Generic 3-round enable/disable RNA property snapshot (`ADDON_MODULE` required) |
| `lifecycle_properties.py` | No | `Scene.geprep`, `Object.geprep_checker`, `WindowManager.geprep_ui` removal/restoration (`ADDON_MODULE` required) |
| `registration_rollback.py` | No | Transactional `register()` rollback on updater/`settings`/`auto_load` failures, timer cancellation, re-enable cycles |
| `checker.py` | No | Checker material/slot restoration, duplicates, direction checker cleanup, UV density |
| `materials.py` | No | Material slots, node groups/Mix/Separate Color tracing, check/remove slot operators |
| `uv_findings.py` | No | UV overlap, coverage, concave tessellation, density/mirroring and invalid parameters |
| `export_headless.py` | No | `export_glb_job` without a window context and normal context cleanup |
| `export.py` | **Yes** (`# needs-window`) | Operator GLB export modes, names, scale, overwrite, tangents, checker/modifier blockers |
| `origin.py` | **Yes** (`# needs-window`) | Origin positions/depths, hierarchy, cursor, shape keys, refusals |
| `manifest.py` | No | Manifest fields/paths/QC stripping, exact `PASSED` status, all-skipped `INSPECT` and partial `objects` |
| `batch_cli.py` | No | `geprep_batch.py` subprocess checks, safe fixes, manifests, exit codes and `GEPREP_RESULT` |
| `batch_hardening.py` | No | Batch `CON`/`_CON` and `asset.glb`/`asset.GLB` collisions, newline filename spoof guard, exit code 2 |
| `batch_safety.py` | No | Recovery error abort, off-view-layer meshes, symlink and host-path safety, batch QC defaults |
| `batch_modes.py` | No | True `FAILED` exit 1 without `--fail-on-inspect`, `BatchError` exits, `.fbx` input and nested paths |
| `medium_operations.py` | No | UV editor mode selection, origin recovery operator return, material copy isolation, preference fallback, QC parity |
| `operations_coverage.py` | No | Prepare/remove operators, modifiers, naming, mesh fix builders, `orient_uvs`, finding selection, `inspect_node`, checker mesh cleanup |

Run windowed tests with `python build.py --tests-only` (without `--headless`).

Manual checks still not automated: Ctrl+Z after Remove Empty Slots and after Set
Origin, arrow glyph rendering in the Origin panel, and viewport redraw behavior
of opened UV/Shader editor windows.
