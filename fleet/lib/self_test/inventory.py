"""Inventory loading, selectors and the UNMAPPED cross-checks (the "anything missing" half)."""
import glob
import importlib.util
import json
import os
import re

DEFAULT_INVENTORY = "docs/sirannon/inventory.yaml"
ANDURIL_FILES = ("inventory-runtime.md", "inventory-services.md", "inventory-tools.md",
                 "inventory-bin.md", "inventory-memory-lib.md")   # inventory-package.md is another repo
PSEUDO = ("mcp-server:", "cron:", "ext:")


def load_script(root, rel, name):
    """Import a hyphenated bin/ script as a module (bin/sirannon-inventory-check.py etc.)."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(root, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_inventory(root, path=None):
    chk = load_script(root, "bin/sirannon-inventory-check.py", "sirannon_inventory_check")
    inv = chk.load_inventory(path or os.path.join(root, DEFAULT_INVENTORY)) or {}
    return inv, chk


def entry_paths(e):
    return [str(p) for p in (e.get("paths") or [])]


def deliberately_off(e):
    """{path-without-anchor: reason} from an entry's optional `deliberately_off` mapping."""
    m = e.get("deliberately_off")
    if not isinstance(m, dict):
        return {}
    return {str(k).split("#", 1)[0]: str(v) for k, v in m.items()}


def real_paths(e):
    """Paths that name files (no pseudo scheme), anchors stripped."""
    out = []
    for p in entry_paths(e):
        if p.startswith(PSEUDO):
            continue
        out.append(p.split("#", 1)[0])
    return out


def _split(values):
    out = []
    for v in values or []:
        out.extend(x.strip() for x in str(v).split(",") if x.strip())
    return out


def home_matches(home, want):
    home = str(home or "")
    return home == want or home.split(":", 1)[0] == want or (want.endswith(":") and home.startswith(want))


def select(entries, ids=None, areas=None, homes=None, grep=None, failed_ids=None):
    """Apply the a-la-carte selectors (AND across selectors, OR within one). Without --id,
    `delete` entries are not tested."""
    ids, areas, homes = _split(ids), _split(areas), _split(homes)
    out = []
    for e in entries:
        eid = str(e.get("id"))
        if ids and eid not in ids:
            continue
        if not ids and str(e.get("sirannon_home")) == "delete":
            continue
        if areas and str(e.get("area")) not in areas:
            continue
        if homes and not any(home_matches(e.get("sirannon_home"), h) for h in homes):
            continue
        if grep and grep.lower() not in ("%s %s" % (eid, e.get("feature", ""))).lower():
            continue
        if failed_ids is not None and eid not in failed_ids:
            continue
        out.append(e)
    return out


# --------------------------------------------------------------------------
# UNMAPPED
# --------------------------------------------------------------------------

SRC_REF = re.compile(r"(inventory-[a-z-]+\.md):(\d+)")


def anduril_rows(root):
    """[(file, line, feature)] for every table row of the five phase-1 ANDURIL files."""
    rows = []
    for fn in ANDURIL_FILES:
        p = os.path.join(root, "docs", "anduril", fn)
        if not os.path.exists(p):
            continue
        in_feature_table = False
        with open(p, errors="replace") as fh:
            for n, line in enumerate(fh, 1):
                if not line.startswith("|"):
                    in_feature_table = False
                    continue
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if cells and cells[0].lower() == "feature":
                    in_feature_table = True          # only tables headed "Feature" carry features
                    continue
                if not in_feature_table or re.fullmatch(r"[-: ]*", cells[0] or "-") or len(cells) < 3:
                    continue
                rows.append((fn, n, cells[0]))
    return rows


def anduril_unmapped(root, inv):
    refs, texts = set(), {}
    sources = [str(e.get("source") or "") for e in inv.get("entries") or []]
    sources += [str(x.get("source") or "") for x in inv.get("excluded") or []]
    for s in sources:
        for f, n in SRC_REF.findall(s):
            refs.add((f, int(n)))
            texts.setdefault(f, []).append(s)
    out = []
    for fn, n, feature in anduril_rows(root):
        if (fn, n) in refs:
            continue
        # line numbers drift when a table is edited; fall back to the feature name under the same file
        if any(("(%s)" % feature) in s or feature in s for s in texts.get(fn, [])):
            continue
        out.append({"source": "docs/anduril/%s:%d" % (fn, n), "feature": feature,
                    "area": "anduril-" + fn[len("inventory-"):-3]})
    return out


def tree_unmapped(root, chk, entries, user_settings=None):
    """Items in the live tree (hooks, skills, commands, MCP, cron, supervisor) with no entry."""
    sources = chk.collect_sources(root, user_settings)
    return [{"source": key, "feature": "(%s in the live tree)" % kind, "area": "tree-" + kind.split("+")[0]}
            for kind, key in chk.uncovered_sources(sources, entries)]


def all_unmapped(root, inv, chk, user_settings=None):
    return anduril_unmapped(root, inv) + tree_unmapped(root, chk, inv.get("entries") or [], user_settings)


def load_failed_ids(report_path):
    try:
        with open(report_path) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return set()
    return {r["id"] for r in data.get("results", []) if r.get("status") == "FAIL"}
