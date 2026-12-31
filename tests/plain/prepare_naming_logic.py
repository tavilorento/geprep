"""Plain-Python tests for naming.py and pure parts of prepare.py."""

import importlib
import sys
import types
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
PKG_DIR = ROOT / "geprep"


def make_pkg(name, path):
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    module.__package__ = name
    sys.modules[name] = module


if "bpy" not in sys.modules:
    sys.modules["bpy"] = types.ModuleType("bpy")

make_pkg("geprep", PKG_DIR)
make_pkg("geprep.operations", PKG_DIR / "operations")
make_pkg("geprep.helpers", PKG_DIR / "helpers")

naming = importlib.import_module("geprep.operations.naming")
prepare = importlib.import_module("geprep.operations.prepare")


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


# UTF-8 boundary-safe truncation.
cut = naming.truncate_name_bytes("é" * 200, 255)
check(
    len(cut.encode("utf-8")) <= 255 and cut == "é" * 127,
    f"Multibyte names truncate on a codepoint boundary ({len(cut)} chars, {len(cut.encode('utf-8'))} bytes)",
)
check(naming.truncate_name_bytes("abc", 2) == "ab" and naming.truncate_name_bytes("abc", 0) == "",
      "ASCII truncation respects byte budgets including zero")

# reserve_name limits initial names and numbered collisions to 255 UTF-8 bytes.
reserved = set()
long_name = "x" * 300
first = naming.reserve_name(long_name, reserved)
second = naming.reserve_name(long_name, reserved)
third = naming.reserve_name(long_name, reserved)
check(
    len(first.encode("utf-8")) == 255
    and len(second.encode("utf-8")) <= 255
    and second.endswith(".001")
    and third.endswith(".002")
    and len({first, second, third}) == 3,
    "reserve_name truncates long requested names and appends non-overflowing suffixes",
)
check(naming.reserve_name(first, {first}, add_suffix=False) is None,
      "reserve_name add_suffix=False returns None on collision")

# plan_prepare_names for MESH (SM_ prefix / .001) and EMPTY (_Prepared).
long_ascii = "a" * 300
long_multi = "é" * 200
class Source:
    def __init__(self, type_name, name, children=()):
        self.type = type_name
        self.name = name
        self.children = list(children)


sources = [
    Source("MESH", long_ascii),
    Source("MESH", long_ascii[:-5] + "abcde"),  # shares truncated stem prefix
    Source("EMPTY", long_multi),
]
for use_sm, variants in ((True, False), (True, True), (False, True)):
    planned = prepare.plan_prepare_names(
        sources, [], use_sm_prefix=use_sm, number_variants=variants
    )
    values = list(planned.values())
    check(
        len(set(values)) == len(sources)
        and all(len(v.encode("utf-8")) <= 255 for v in values)
        and all("�" not in v for v in values),
        f"plan_prepare_names stays within 255 UTF-8 bytes and unique (sm={use_sm}, num={variants})",
    )
    if use_sm:
        check(all(v.startswith("SM_") for v in values[:2]), "SM_ prefix preserved after stem budgeting")

empty_planned = prepare.plan_prepare_names(
    [Source("EMPTY", long_multi)], [], use_sm_prefix=True
)
check(list(empty_planned.values())[0].endswith("_Prepared"), "Empty suffix _Prepared fits within budget")

# Pure plan_renames actions and conflicts.
rename_plans = naming.plan_renames(
    ["Wall.001", "Door"], ["Wall", "Wall.001", "Door", "Wall.002"], "NEW", new_name="Wall"
)
by_old = {p["old"]: p for p in rename_plans}
check(
    by_old["Door"]["status"] == "CHANGED"
    and by_old["Door"]["new"] == "Wall.003"
    and by_old["Wall.001"]["status"] == "SKIPPED",
    "plan_renames NEW numbers a free name to .003 and skips an already-numbered match",
)

suffix_plans = naming.plan_renames(
    ["Thing.001", "Thing.002"], ["Thing", "Thing.001", "Thing.002"], "SUFFIX"
)
check(
    all(p["status"] == "SKIPPED" for p in suffix_plans),
    "SUFFIX action skips names whose stripped target is already in use",
)

replace_plans = naming.plan_renames(["Crate_A", "Crate_B"], ["Crate_A", "Crate_B"], "REPLACE", find="Crate", replacement="Box")
check(
    [p["new"] for p in replace_plans] == ["Box_A", "Box_B"]
    and all(p["status"] == "CHANGED" for p in replace_plans),
    "REPLACE action plans exact replacements",
)

try:
    naming.plan_renames(["A"], ["A"], "BAD_ACTION")
except ValueError:
    check(True, "plan_renames refuses unknown action")
else:
    raise AssertionError("Unknown rename action accepted")

# Pure hierarchy source collection in prepare.py.
mesh_a = Source("MESH", "MeshA")
mesh_b = Source("MESH", "MeshB")
empty_root = Source("EMPTY", "Root", [mesh_a, mesh_b])
check(
    [o.name for o in prepare.collect_prepare_sources([empty_root], True)] == ["MeshA", "MeshB", "Root"],
    "collect_prepare_sources gathers the Empty root and its descendant meshes once",
)
check(prepare.collect_prepare_sources([empty_root], False) == [],
      "collect_prepare_sources excludes children when include_children=False")

bad_child = Source("LIGHT", "Light")
empty_bad = Source("EMPTY", "Root2", [bad_child])
try:
    prepare.collect_prepare_sources([empty_bad], True)
except ValueError as error:
    check("unsupported object type" in str(error), "Unsupported child type raises clear ValueError")
else:
    raise AssertionError("Unsupported child type accepted")

print("ALL PREPARE NAMING LOGIC TESTS PASSED")
