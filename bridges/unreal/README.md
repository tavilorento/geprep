# Unreal bridge

`geprep_bridge.py` reads `geprep.manifest.json` and imports the exported GLBs into Unreal Editor. It is not part of the Blender add-on zip.

## Inside Unreal Editor

```python
import sys
sys.path.append(r"<repo>/bridges/unreal")
import geprep_bridge

geprep_bridge.import_manifest(
    r"<export folder>/geprep.manifest.json",
    destination_path="/Game/GEPrep",
)
```

## Requirements

Unreal Engine's built-in glTF or Interchange import plugin must be enabled under Edit, Plugins, and the editor restarted, or the GLB import will fail.

Imports default to `replace_existing=False` so existing Unreal assets are not overwritten. Pass `replace_existing=True` to `import_manifest` / `import_glb_files` (or `--replace-existing` on the command line) to opt in to replacing them. Only `EXPORTED` `.glb` files inside the manifest or existing export-folder bases are resolved.

## From a normal Python session

The helper can inspect a manifest without Unreal.

```bash
python geprep_bridge.py path/to/geprep.manifest.json
```

It prints the resolved blend file, the exported GLBs, and the newest Blender executable it can find. `get_default_blender_exe()` checks `PATH` first and then scans the usual install folders. Versions are compared as numeric tuples, so `5.10` is newer than `5.3`.

Relative GLB paths are tried from the folder holding `geprep.manifest.json` first, then from a valid export folder. Absolute `path` entries are only used when they resolve inside one of those same bases and end in `.glb`; foreign paths outside them and relative paths that leave a base are ignored.
