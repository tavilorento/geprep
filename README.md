# GEPrep

Prepare game environment assets in Blender: rename, copy, clean up, check, fix and export meshes as GLB without leaving the 3D Viewport sidebar.

> **Blender 5.2 or newer.** Adds a **GEPrep** tab to the sidebar of the 3D Viewport.

<p align="center">
  <br>
  <img src="docs/images/geprep_tab.webp" alt="GEPrep tab with all panels collapsed">
</p>

---

## Contents

- [What it does](#what-it-does)
- [Installation](#installation)
- [The panels](#the-panels)
  - [Naming](#1-naming)
  - [Prepare](#2-prepare)
  - [Modifiers](#3-modifiers)
  - [Mesh](#4-mesh)
  - [UV](#5-uv)
  - [Materials](#6-materials)
  - [Origin](#7-origin)
  - [Export](#8-export)
- [Preferences and updates](#preferences-and-updates)
- [Reading the results](#reading-the-results)
- [Scripts and agents](#scripts-and-agents)
- [Folder structure](#folder-structure)
- [Development](#development)
- [Third-party code](#third-party-code)

---

## What it does

GEPrep follows the order in which you usually get an asset ready for a game engine. The panels in the sidebar are numbered the same way:

| # | Panel | In one line |
|---|-------|-------------|
| 1 | **Naming** | Set, find and replace, or clean up object names |
| 2 | **Prepare** | Make export-ready copies and hide the originals |
| 3 | **Modifiers** | Apply the modifiers that are enabled in the viewport |
| 4 | **Mesh** | Check the geometry for problems and fix them |
| 5 | **UV** | Check and set texel density, orient UVs, preview with a checker |
| 6 | **Materials** | Check materials and textures, remove empty slots |
| 7 | **Origin** | Move the origin to a spot on the bounding box |
| 8 | **Export** | Write the selected meshes to GLB |

Some principles apply to every panel:

- **Checks never change your scene.** Only the buttons that say they change something do, and those support Undo.
- **Findings are not errors.** A check reports what it found. A finding may be intentional, so you decide.
- **Work on the selection.** Every action uses the objects you currently have selected.
- **Results stay visible.** Each action leaves a collapsible report in its panel, and the magnifier button on an entry selects and frames that object.

---

## Installation

1. Download the latest `geprep-x.y.z.zip` from the [Releases](../../releases) page.
2. In Blender open **Edit > Preferences > Add-ons**.
3. Open the drop-down in the top right and choose **Install from Disk…**, then pick the zip.
4. Enable **GEPrep**.

After that, GEPrep can update itself from GitHub, see [Preferences and updates](#preferences-and-updates).

---

## The panels

### 1. Naming

Rename the selected objects.

| Button | What it does |
|--------|--------------|
| **Set New Name** | Gives the selected objects the name you typed |
| **Find & Replace** | Replaces text in the names (case-sensitive). Leave *With* empty to remove the text |
| **Remove Numeric Suffix** | Removes a trailing Blender suffix such as `.001` |

Names that would collide are numbered so every object keeps a unique name, and a rename that would leave a name empty is refused.

![Renaming several selected objects with Set New Name and Find & Replace](docs/images/renaming_a_few_objects.gif)

### 2. Prepare

Creates **prepared copies** of your objects so the originals stay untouched.

| Option | Effect |
|--------|--------|
| **Include Children** | Also prepares everything parented under the selection |
| **Add SM_ Prefix** | Names the copies with the `SM_` static-mesh prefix |
| **Number Variants** | Names copies `.001`-style instead of reusing the plain name |
| **Duplicate Materials** | Gives each copy its own materials (texture images stay shared) |
| **Apply Rotation & Scale** | Applies rotation and scale on the copies. Check modifiers afterwards |

- **Prepare Copy** creates the copies and hides the originals.
- **Remove Prepared Copies** deletes the selected copies and brings the originals back, with their original visibility and selection.

The report under the buttons lists each object as *Prepared*, *Restored*, *Skipped* or *Failed*.

![Prepare Copy and Remove Prepared Copies](docs/images/prepare_copy.gif)

### 3. Modifiers

Shows a preview of every selected object's modifier stack, with a note for modifiers that are disabled in the viewport.

- **Apply Modifiers** applies the modifiers that are enabled in the viewport and keeps the disabled ones.

Objects that cannot be changed safely are skipped with a reason: library data or overrides, meshes with shape keys, animated objects and meshes, and node setups that use simulation zones.

![Modifier stack preview in the Modifiers panel](docs/images/modifier_preview.gif)

### 4. Mesh

**Geometry Check.** Inspects the base geometry (without modifiers) and counts:

- N-gons
- Loose vertices and loose edges
- Nearby vertices
- Near-zero-length edges
- Small-area faces
- Open boundary edges
- Edges shared by more than two faces
- Non-manifold vertices
- Winding conflicts

**Check Distance** sets how close counts as "nearby". Its square is the small-face area threshold. Click a finding to select the matching geometry in Edit Mode (hidden elements are revealed). **Zoom to selection** and **X-Ray** options help you see it.

**Mesh Fixes.** One button per fix, each working on the selected objects and supporting Undo:

| Fix | What it does |
|-----|--------------|
| **Remove Loose Geometry** | Removes isolated vertices and edges that have no faces |
| **Merge by Distance** | Merges nearby vertices (uses *Merge Distance*) |
| **Dissolve Degenerate Geometry** | Collapses short edges and dissolves degenerate faces (uses *Dissolve Distance*) |
| **Recalculate Normals Outside** | Reorients faces. Inspect open surfaces by hand |
| **Triangulate** | Splits quads and n-gons into triangles |

Merging and dissolving can change faces, UVs and seams, so check the result.

![Running Geometry Check and selecting a finding in Edit Mode](docs/images/mesh_check.gif)
![Applying mesh fixes to the selected objects](docs/images/mesh_cleanup.gif)


### 5. UV

**Texel Density**

Set the texture size (256 to 8192, or custom width and height), the target density in pixels per metre (128 to 4096, or custom) and a tolerance in percent. Choose a UV map, or leave it empty to use each object's active one.

**Check UVs** reports, per object and UV map:
- the measured density and how many islands are outside the target
- faces outside the 0–1 tile
- overlapping UV faces (estimated on a 512 × 512 grid)
- collapsed UV faces and degenerate mesh faces
- mirrored UV faces
- how much of the tile is covered

> Shader tiling is not measured. Click any reported finding to select the matching faces in Edit Mode. GEPrep will frame them in the UV Editor (toggle this behavior with **Show UV Editor**).

**Set Density** resizes the UV islands to the target density. This can create overlaps or push UVs outside the tile, so repack without rescaling if needed.

**Checker Preview**
- **Checker** shows a 64-pixel UV checker on the selected objects.
- **Direction Checker** adds a cyan +U arrow and an orange +V arrow in every square, which makes rotation and mirroring easy to see.
- **Remove Checker** restores the original materials, including their link type (data or object).

**UV Orientation** (Edit Mode)

Select faces and click an arrow to rotate the whole UV islands touched by the selection so that the cyan +U arrow of the direction checker points that way. *Up Axis* decides which direction counts as up (Auto uses world Z on walls and world Y on floors). *Flatness Tolerance* decides how much an island may bend and still be rotated by its average direction. **●** points +U right and +V up, and **Fix Mirroring** flips mirrored islands without rotating them.

![Checking UVs, applying the direction checker, and rotating islands with UV Orientation](docs/images/uv.gif)

### 6. Materials

**Check Materials** makes no changes. For every selected mesh it checks the material slots and every image texture, including those inside node groups:
- missing files or paths, unloaded or unsaved images
- texture size above *Max Texture Size*, and non-power-of-two sizes
- images that look like copies of another image
- colour space compared with how the colour is used
- UV maps used by textures and normal maps

**Show Node** (the node-tree button on each texture result) selects the object, makes the material slot active and shows the node in a Shader Editor, entering node groups when needed. If you renamed or deleted the node or material since the check, run **Check Materials** again.

**Remove Empty Slots** removes slots that have no material and no faces using them. Filled slots and slots used by faces are always kept.

![Material report listing texture findings, with Show Node jumping to a node](docs/images/materials.gif)

### 7. Origin

Move origins without moving the mesh.

- The 3 × 3 grid chooses a point on the bounding box: corners, edge centres or the centre.
- **Depth** (*Front*, *Center*, *Back*) chooses where along the Y axis. In the front view the front is the lowest Y.
- **Origin to 3D Cursor** moves the origin to the cursor.

![Setting the origin of several objects from the 3 × 3 bounding box grid](docs/images/set_origin.gif)

### 8. Export

Writes the selected meshes to GLB (Y up, scene unit scale applied).

| Option | Effect |
|--------|--------|
| **Folder** | Target folder. Start with `//` for a path relative to the saved project |
| **Mode** | *Separate Files*: one file per object, each placed at the origin. *Asset Pack*: all objects in one file, each placed at the origin. *Scene*: all objects in one file, keeping their positions |
| **File Name** | Name of the file for the single-file modes. Empty uses the project name |
| **Include Materials & Textures** | Writes materials and their images into the GLB |
| **Include Tangents** | Writes tangents. Most engines calculate their own, so it only makes files bigger |
| **Overwrite Existing Files** | Replaces files that already exist |
| **Write Manifest** | Writes `geprep.manifest.json` into the export folder with paths and QC findings |

File names are made safe for the file system. The report lists every written file with its path.

With **Write Manifest** enabled, GEPrep also writes `geprep.manifest.json`. It records the blend file, the exported files, and compact QC results. `blend_file` is an absolute POSIX path. `blend_file_rel` is relative to the export folder when both paths are on the same drive. The QC section holds counts and summary values, plus the full material and texture messages. It never stores vertex or face index lists.

An optional Unreal helper lives in `bridges/unreal/geprep_bridge.py`. It reads `geprep.manifest.json` and imports the exported GLBs into Unreal Editor.

### Batch processing (headless)

The repository includes `geprep_batch.py` for processing many files without the Blender UI. It stays outside the add-on package, so it is not included in the release zip.

```bash
blender -b --python geprep_batch.py -- --input <folder> --out <folder> [--fix-safe] [--manifest] [--allow-open-boundaries] [--fail-on-inspect] [--use-scene-settings] [--include-materials]
```

It reads `.glb`, `.gltf`, `.fbx`, and `.blend` files. It writes one clean GLB per mesh object in the scene (including meshes in excluded collections or other view layers, temporarily linked during processing) under the output folder and writes `qc_report.json` at the output root. Symlink input files and symlinked output folder components are refused. Each input gets its own output subfolder named after the input file and its format, with a deterministic short suffix when names collide (so `asset.glb` and `asset.GLB` never share a folder). `--fix-safe` removes loose geometry, recalculates normals, and removes empty material slots; if a fix fails to roll back cleanly, remaining targets for that file are not fixed or exported and are marked FAILED. `--allow-open-boundaries` keeps open edges from making an asset INSPECT. `--fail-on-inspect` returns exit code 1 for INSPECT results. By default batch QC uses fixed factory-style thresholds (pass `--use-scene-settings` to use saved `.blend` QC settings) and GLBs are exported without materials/textures (pass `--include-materials` to include them). See [Scripts and agents](#scripts-and-agents) for the report format, the result stdout line and exit codes.

![The Export panel with folder, mode and file options](docs/images/export_panel.webp)

---

## Preferences and updates

Open **Edit > Preferences > Add-ons > GEPrep**.

- **Default Export Folder:** folder used for exported assets.
- **Updater:** check for updates now, or automatically every set number of months, days, hours and minutes (default: weekly). When a newer release exists, GEPrep offers to install it.
- **GitHub Repository** button opens this page.

![GEPrep preferences](docs/images/preferences_panel.webp)

---

## Reading the results

Every report entry has a status:

| Status | Meaning |
|--------|---------|
| ✔ **No Findings** / **Changed** / **Prepared** / **Restored** / **Applied** / **Exported** | It worked, or the check found nothing |
| ℹ **Inspect** | The check found something worth a look. It may be intentional |
| ℹ **Skipped** | Nothing to do, or it was not safe to do |
| ⚠ **Failed** | It could not be done. The message says why |
| ⚠ **Recovery Failed** | A change was interrupted and could not be undone automatically. Use Blender's Undo |

Click the magnifier button on an entry to select that object and frame it in the viewport. Click the entry's name to open or close its details.

---

## Scripts and agents

GEPrep writes two JSON files for scripts, CI and AI agents. Both use `schema_version` `1` and UTF-8 JSON with sorted keys.

### Which file comes from where

| File | Written by | When |
|------|------------|------|
| `qc_report.json` | `geprep_batch.py` only | Always at the `--out` folder root after a batch run scans at least one input. The Blender add-on never writes this file |
| `geprep.manifest.json` | Export panel | When **Write Manifest** is ticked. Written into the export folder |
| `geprep.manifest.json` | `geprep_batch.py` | When `--manifest` is passed. Written into each input's output subfolder |

```bash
blender -b --python geprep_batch.py -- --input <folder> --out <folder> [--fix-safe] [--manifest] [--allow-open-boundaries] [--fail-on-inspect] [--use-scene-settings] [--include-materials]
```

| Flag | Effect |
|------|--------|
| `--input <folder>` | Required. Folder to scan for `.glb`, `.gltf`, `.fbx` and `.blend` files |
| `--out <folder>` | Required. Output root for the clean GLBs, per-input subfolders and `qc_report.json`. Must be different from `--input` |
| `--fix-safe` | Removes loose geometry, recalculates normals and removes empty material slots before QC and export. Adds the `fixes` records |
| `--manifest` | Writes `geprep.manifest.json` for every input |
| `--allow-open-boundaries` | Stops open boundary edges from counting as mesh findings |
| `--fail-on-inspect` | Returns exit code 1 when any input is `INSPECT` |
| `--use-scene-settings` | Uses QC thresholds and UV map name saved on each `.blend` scene instead of deterministic batch defaults |
| `--include-materials` | Exports materials and textures into GLBs (off by default so untrusted files do not embed external images) |

### Batch stdout

The existing human lines are printed for each input, then the summary and the report path. The script then prints one machine-readable line starting with `GEPREP_RESULT ` (match that prefix; Blender prints its own shutdown banner after the script finishes, and human log paths/messages have newlines escaped):

```text
GEPREP_RESULT {"passed":1,"inspect":0,"failed":0,"report":"/work/out/qc_report.json"}
```

The prefix is exactly `GEPREP_RESULT `, followed by `json.dumps` output with the keys `passed`, `inspect`, `failed` and `report`. The counts match `summary` in the report, and `report` is the absolute POSIX path of `qc_report.json`. It is printed after the report is written and before the exit code is decided. Exactly one line with this prefix is printed on a completed run, and none is printed when a `BatchError` or an earlier error stops the run.

### Batch exit codes

| Code | Meaning |
|------|---------|
| `0` | The run finished with no `FAILED` inputs. With `--fail-on-inspect`, there must also be no `INSPECT` inputs |
| `1` | At least one input is `FAILED`, or `--fail-on-inspect` is set and at least one input is `INSPECT`. Also used for a `BatchError` (such as a missing input folder, the same input and output folder, no supported files, or a registration failure) and for an unexpected exception |
| `2` | Missing or invalid command-line batch arguments (standard `argparse` usage error, with usage text on stderr and no `GEPREP_RESULT` line) |

A `BatchError` prints `BATCH STOPPED: <message>` then exits with code 1. Bad Blender arguments can make Blender return its own nonzero code before the script runs. Missing or invalid batch arguments exit with code 2 and a usage error.

### qc_report.json

The top-level fields are:

| Field | Holds |
|-------|-------|
| `schema_version` | `1` |
| `input_folder` | Absolute POSIX path of the resolved `--input` folder |
| `out_folder` | Absolute POSIX path of the resolved `--out` folder |
| `options` | Booleans `fix_safe`, `manifest`, `allow_open_boundaries`, `fail_on_inspect`, `use_scene_settings` and `include_materials` |
| `summary` | Counts of inputs with status `PASSED`, `INSPECT` and `FAILED` |
| `inputs` | One entry per supported input file, in sorted relative path order |

Each entry in `inputs` has these fields:

| Field | Holds |
|-------|-------|
| `source` | Absolute POSIX path of the input file |
| `source_rel` | Path relative to the input folder, with forward slashes |
| `kind` | Lowercase extension without the dot: `glb`, `gltf`, `fbx` or `blend` |
| `status` | `PASSED`, `INSPECT` or `FAILED` |
| `message` | Reason text, or `""` when the input passed |
| `unit_scale` | Scene unit scale, or `null` when the input failed before the scene was read |
| `output_folder` | Absolute POSIX path of the per-input output folder, or `null` |
| `manifest` | Absolute POSIX path of `geprep.manifest.json`, or `null` |
| `files` | File records with `path`, `objects`, `status`, `message` and `size` |
| `fixes` | Object name mapped to a list of fix records. `{}` when `--fix-safe` was not passed |
| `qc` | Object name mapped to the object QC result, with the same shape as in the manifest |

A fix record has `fix` (`remove_loose`, `recalculate_normals` or `remove_empty_material_slots`), `status` and `message`. A file record has `path` (absolute POSIX path), `objects` (object names), `status`, `message` and `size` (bytes, or `null` unless `EXPORTED`).

| Kind | Status | Meaning |
|------|--------|---------|
| Input | `PASSED` | Every object passed mesh, UV and material QC, every file was exported, and no safe fix was skipped |
| Input | `INSPECT` | QC found something or a safe fix was skipped. Nothing failed |
| Input | `FAILED` | The file could not be imported or processed, no mesh objects were found, a fix or export failed, or the manifest could not be written |
| File | `EXPORTED` | The GLB was written |
| File | `FAILED` | The export was blocked or raised an error, or a safe fix failed so the object was not exported |
| File | `SKIPPED` | The file already existed and Overwrite Existing Files was off. Only the add-on export writes this. The batch always overwrites and writes only `EXPORTED` or `FAILED` |
| Fix | `CHANGED` | The fix changed the mesh or material slots |
| Fix | `UNCHANGED` | The fix ran and found nothing to change |
| Fix | `SKIPPED` | The fix was not applicable or not safe to run. The message says why. This makes the input `INSPECT` |
| Fix | `FAILED` | The fix raised an error or failed recovery. The object is not exported and the input is `FAILED`. After a recovery failure, remaining targets for that input are also marked `FAILED` in `files` without being fixed or exported (`fixes[name]` is empty for targets not yet attempted) |

Example, trimmed to the important fields:

```json
{
  "schema_version": 1,
  "input_folder": "/work/in",
  "out_folder": "/work/out",
  "options": {
    "fix_safe": true,
    "manifest": true,
    "allow_open_boundaries": false,
    "fail_on_inspect": false
  },
  "summary": {"PASSED": 1, "INSPECT": 0, "FAILED": 0},
  "inputs": [
    {
      "source": "/work/in/crate.glb",
      "source_rel": "crate.glb",
      "kind": "glb",
      "status": "PASSED",
      "message": "",
      "unit_scale": 1.0,
      "output_folder": "/work/out/crate_glb",
      "manifest": "/work/out/crate_glb/geprep.manifest.json",
      "files": [
        {
          "path": "/work/out/crate_glb/crate.glb",
          "objects": ["crate"],
          "status": "EXPORTED",
          "message": "",
          "size": 3456
        }
      ],
      "fixes": {
        "crate": [
          {
            "fix": "remove_loose",
            "status": "UNCHANGED",
            "message": "No loose geometry"
          }
        ]
      },
      "qc": {
        "crate": {
          "status": "PASSED",
          "mesh": {"status": "PASSED", "message": "", "findings": {"ngons": 0}},
          "uv": {"status": "PASSED", "message": "", "findings": {"overlap": 0}},
          "materials": {"status": "PASSED", "message": "", "material_count": 1}
        }
      }
    }
  ]
}
```

### geprep.manifest.json

The top-level fields are:

| Field | Holds |
|-------|-------|
| `schema_version` | `1` |
| `blend_file` | Absolute POSIX path of the Blender file, or `null` for an unsaved project or an imported non-blend input |
| `blend_file_rel` | Path relative to `export_folder`, which may include `..`. `null` when there is no blend file or the paths are on different drives |
| `export_folder` | Absolute POSIX path of the export folder |
| `export_mode` | `SEPARATE`, `ASSET_PACK` or `SCENE`. The batch always writes `SEPARATE` |
| `unit_scale` | Scene unit scale used for the export |
| `objects` | Names of the exported objects |
| `files` | File records with `path`, `rel`, `objects`, `status`, `message` and `size` |
| `qc` | Object name mapped to the object QC result |
| `status` | `PASSED`, `INSPECT` or `FAILED` |

In `files`, `path` is absolute, `rel` is relative to `export_folder` or `null` when a relative path cannot be made, and `status` is `EXPORTED`, `SKIPPED` or `FAILED`. `size` is bytes, or `null` unless `EXPORTED`.

All path strings use forward slashes, including Windows paths and texture file paths. The manifest removes raw Blender `material` and `image` references. Any `NaN`, `infinity` or `-infinity` float is written as `null` so the file stays valid JSON.

`qc` maps each object name to a result with `status`, `mesh`, `uv` and `materials`. The object status is the worst of the three, in the order `FAILED`, `INSPECT`, `PASSED`. Each section has `status` and `message`.

- `mesh` has `totals` (`vertices`, `edges`, `faces`, `triangles`), `findings` counts and `parameters` (`distance`, `unit_scale`, `allow_open_boundaries`). The `findings` keys are `ngons`, `loose_vertices`, `loose_edges`, `nearby_vertices`, `short_edges`, `small_faces`, `boundaries`, `nonmanifold_edges`, `nonmanifold_vertices` and `winding`. It is `INSPECT` when any significant count is nonzero or the mesh is empty, `PASSED` when all counts are zero, and `FAILED` when the check raises.
- `uv` has `uv_name`, `density`, `minimum_density`, `maximum_density`, `coverage`, `island_count`, `mismatched_islands`, `unmeasurable_islands`, `findings` counts and `parameters` (`uv_name`, `width`, `height`, `target`, `tolerance`, `unit_scale`). The `findings` keys are `density`, `outside_tile`, `overlap`, `collapsed_uv`, `degenerate_mesh`, `mirrored` and `unmeasurable`. It is `INSPECT` when any count is nonzero, `PASSED` when all are zero, and `FAILED` when the check raises.
- `materials` has `material_count`, `image_count`, `empty_slots` and a `materials` list. Each material has `slot`, `link`, `name`, `status`, `message` and `textures`. Each texture has `name`, `status`, `message`, `node_path`, `node_chain`, `width`, `height`, `color_space`, `storage`, `filepath` and `failures` (a list of failed messages). In batch reports `filepath` is relative to the input folder for textures inside it and `""` for external host paths, which are omitted (along with their absolute paths in messages). Material status is the worst of its entries, plus notes for no slots, missing slots or enabled modifiers. A checker preview or a raised check returns `INSPECT` or `FAILED` with zero counts and an empty list.

The mesh and UV findings are counts, not element lists.

Example, trimmed to the important fields:

```json
{
  "schema_version": 1,
  "blend_file": "/work/out/scene.blend",
  "blend_file_rel": "../scene.blend",
  "export_folder": "/work/out/scene_blend",
  "export_mode": "SEPARATE",
  "unit_scale": 1.0,
  "objects": ["crate"],
  "files": [
    {
      "path": "/work/out/scene_blend/crate.glb",
      "rel": "crate.glb",
      "objects": ["crate"],
      "status": "EXPORTED",
      "message": "",
      "size": 3456
    }
  ],
  "qc": {
    "crate": {
      "status": "PASSED",
      "mesh": {
        "status": "PASSED",
        "message": "",
        "totals": {"vertices": 8, "edges": 12, "faces": 6, "triangles": 12},
        "findings": {"ngons": 0, "loose_vertices": 0},
        "parameters": {
          "distance": 0.0001,
          "unit_scale": 1.0,
          "allow_open_boundaries": false
        }
      },
      "uv": {
        "status": "PASSED",
        "message": "",
        "uv_name": "UVMap",
        "density": 512.0,
        "findings": {"density": 0, "overlap": 0}
      },
      "materials": {
        "status": "PASSED",
        "message": "",
        "material_count": 1,
        "image_count": 1,
        "empty_slots": 0,
        "materials": [
          {
            "slot": 1,
            "link": "DATA",
            "name": "CrateMat",
            "status": "PASSED",
            "message": "",
            "textures": [
              {
                "name": "crate.png",
                "status": "PASSED",
                "message": "",
                "filepath": "C:/assets/crate.png",
                "failures": []
              }
            ]
          }
        ]
      }
    }
  },
  "status": "PASSED"
}
```

---

## Folder structure

```text
geprep/                      the add-on (this is what ends up in the zip)
├── __init__.py              bl_info and register / unregister
├── auto_load.py             finds and registers every Blender class automatically
├── constants.py             add-on id and GitHub details used by the updater
├── preferences.py           the Preferences panel
├── previews.py              loads the icons in resources/
├── addon_updater.py         updater engine (vendored)
├── addon_updater_ops.py     updater operators and UI (vendored)
│
├── settings/                data stored in the .blend file (property groups)
│   ├── __init__.py          re-exports the property groups and registers them
│   ├── scene.py             the main `scene.geprep` settings and every option
│   ├── ui_state.py          expand / collapse state of the panels (not saved)
│   └── prepare.py, mesh.py, uv.py, materials.py, checker.py,
│       naming.py, modifiers.py, export.py   result records
│
├── operations/              the real work, as plain functions. No UI code
│   ├── naming.py, prepare.py, modifiers.py, mesh.py
│   ├── uv.py, uv_overlap.py, uv_orientation.py
│   ├── checker.py, direction_checker_pixels.py
│   ├── materials.py, origin.py, export.py
│   └── manifest.py, qc.py   export manifest and compact QC collection
│
├── operators/               Blender operators (buttons). Thin: read settings,
│                            call operations/, store the report
│   ├── naming.py, prepare.py, modifiers.py, mesh.py, uv.py
│   ├── materials.py, origin.py, export.py, checker.py
│   ├── uv_orientation.py    UV orientation actions
│   └── navigation.py, ui.py   editor jumps and result toggles
│
├── ui/                      sidebar panels and result drawing
│   ├── common.py            shared widgets (action buttons, collapsible boxes)
│   └── naming.py, prepare.py, modifiers.py, mesh.py, uv.py,
│       materials.py, origin.py, export.py
│
├── helpers/                 small shared utilities (object lookups, progress,
│                            finding or opening editors, finding nodes again)
│   ├── editors.py           finds or opens an editor and frames its view
│   ├── node_chain.py        encodes and resolves node paths for Show Node
│   ├── objects.py           selected object lookup and material link helpers
│   └── progress.py          progress feedback for long operator loops
├── resources/icons/         icons used by the add-on
└── vendor/humanize/         third-party library (see below)

geprep_batch.py              headless checks and clean GLB exports for many files
build.py                     tests, builds the zip, installs it into a temporary
                             Blender profile and runs the Blender tests
bridges/
└── unreal/
    ├── geprep_bridge.py     reads geprep.manifest.json and imports GLBs into Unreal
    └── README.md            Unreal bridge usage and requirements
tests/
├── README.md                how to run the plain and Blender tests
├── plain/                   tests that run without Blender
│   ├── _run_all.py          runs every plain-Python test
│   ├── direction_checker_pixels.py   direction checker pixel tests
│   ├── export_logic.py      export planning and naming tests
│   ├── manifest_logic.py    manifest paths and JSON safety tests
│   ├── materials_logic.py   material checks and slot removal tests
│   ├── node_chain.py        node lookup from saved names tests
│   ├── origin_logic.py      origin math and refusal tests
│   ├── progress_logic.py    progress reporting helper tests
│   ├── unreal_bridge.py     Unreal bridge path resolution tests
│   ├── uv_orientation_math.py   UV orientation math and island planning tests
│   └── uv_overlap.py        UV overlap and coverage tests
└── blender/                 tests that run inside Blender
    ├── _run_in_blender.py   runs one Blender test and records the result
    ├── batch_cli.py         batch checks, safe fixes, manifests and exit codes
    ├── checker.py           checker preview materials and UV density presets
    ├── export.py            real GLB export modes, names and options
    ├── export_headless.py   GLB export without a window context
    ├── lifecycle.py         disabling and re-enabling the add-on
    ├── lifecycle_properties.py   add-on properties are removed and restored
    ├── manifest.py          manifest fields, paths and QC data
    ├── materials.py         material checks, node groups and slot removal
    ├── origin.py            Set Origin positions, depths and refusals
    └── uv_findings.py       UV overlap, coverage and mirrored islands
docs/images/                 README screenshots and GIFs
```

How the layers fit together, using **Check Mesh** as an example:

1. `ui/mesh.py` draws the button and the report.
2. The button runs the operator in `operators/mesh.py`.
3. The operator calls the check in `operations/mesh.py`.
4. The findings are written to `settings/mesh.py`, and the panel redraws.

Keeping the operations free of UI code is what makes them easy to test.

---

## Development

The repository root also holds the build and test tooling taken from the shared [blender-addon-kit](https://github.com/tavilorento/blender-addon-kit):

```text
build.py        runs the tests, builds the zip, installs it into a temporary
                Blender profile and runs the Blender tests
tests/plain/    tests that run without Blender
tests/blender/  tests that run inside Blender
.kit.json       records which files come from the kit
```

```bash
uv run python build.py     # tests + build, result in dist/
```

---

## Third-party code

- **humanize**: MIT licence, in `geprep/vendor/humanize/`.
- **Blender Addon Updater** (GPL v2 or later) and **auto_load** (MIT, from [blender_vscode](https://github.com/JacquesLucke/blender_vscode) by Jacques Lucke) come from [blender-addon-kit](https://github.com/tavilorento/blender-addon-kit). Their notices are in the file headers.

---

## Licence

GPL v3, see the `LICENSE` file.
