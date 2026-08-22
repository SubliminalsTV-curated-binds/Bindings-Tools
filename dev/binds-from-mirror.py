#!/usr/bin/env python3
"""
binds-from-mirror.py — get SC keybind data for any patch WITHOUT a new extraction.

WHY THIS EXISTS
---------------
Keybinds come from Data/Libs/Config/defaultProfile.xml inside Data.p4k. That is an
*.xml, and the sc-data-mirror export already pulls *.xml (and *.ini) out of the p4k
and unforges the whole raw tree. So every version the mirror has ever exported is
ALSO a complete keybind source, sitting on disk:

    <mirror>/versions/<code>/_work/raw/Data/Libs/Config/defaultProfile.xml
    <mirror>/versions/<code>/_work/raw/Data/Localization/english/global.ini

Binds therefore never need their own extraction run, and never need the matching
patch to be installed. This was found on 2026-08-22 while a 4.10 bind update looked
like it was blocked on a 160 GB re-download; the data was already local.

USAGE
-----
    python dev/binds-from-mirror.py list
    python dev/binds-from-mirror.py extract <version> [--out DIR]
    python dev/binds-from-mirror.py diff <old-version> <new-version>

`diff` is the patch-day command: it parses both builds with parse_binds_v2.py and
reports per-action changes (added / removed / changed), which is what decides
whether any stick profile, layout XML or chart actually needs an edit.
"""

import argparse
import csv
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_MIRROR = Path(r"C:\Users\subli\SC-Data-Mirror\versions")
PARSER = Path(__file__).with_name("parse_binds_v2.py")

REL_PROFILE = Path("_work/raw/Data/Libs/Config/defaultProfile.xml")
REL_GLOBAL = Path("_work/raw/Data/Localization/english/global.ini")

# Key identifying one bindable action. Action names repeat across actionmaps,
# so the actionmap has to be part of the key.
KEY = ("ActionMap", "XMLActionName")


def sources(mirror: Path, version: str):
    """Return (profile, global_ini) for a version, or raise with a clear message."""
    base = mirror / version
    if not base.is_dir():
        raise SystemExit(f"no such version dir: {base}")
    profile, global_ini = base / REL_PROFILE, base / REL_GLOBAL
    if not profile.is_file():
        raise SystemExit(
            f"{version}: no defaultProfile.xml in the raw tree.\n"
            f"  expected: {profile}\n"
            f"  The raw tree may have been cleaned up, or the export predates *.xml capture."
        )
    if not global_ini.is_file():
        raise SystemExit(f"{version}: found the profile but no global.ini at {global_ini}")
    return profile, global_ini


def cmd_list(args):
    mirror = Path(args.mirror)
    if not mirror.is_dir():
        raise SystemExit(f"mirror root not found: {mirror}")
    rows = []
    for d in sorted(p for p in mirror.iterdir() if p.is_dir()):
        prof = d / REL_PROFILE
        gi = d / REL_GLOBAL
        rows.append((d.name, prof.stat().st_size if prof.is_file() else None,
                     gi.stat().st_size if gi.is_file() else None))
    width = max((len(r[0]) for r in rows), default=10)
    print(f"{'VERSION'.ljust(width)}  {'PROFILE':>10}  {'GLOBAL.INI':>12}")
    for name, p, g in rows:
        print(f"{name.ljust(width)}  {(str(p) if p else '-- none --'):>10}  "
              f"{(str(g) if g else '-- none --'):>12}")
    usable = sum(1 for _, p, g in rows if p and g)
    print(f"\n{usable} of {len(rows)} version(s) carry usable keybind sources.")


def parse(mirror: Path, version: str, out_csv: Path) -> Path:
    """Run parse_binds_v2.py for one version; return the CSV path."""
    profile, global_ini = sources(mirror, version)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, str(PARSER), str(profile), str(global_ini), str(out_csv)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"parse_binds_v2.py failed for {version} (exit {proc.returncode})")
    return out_csv


def load(path: Path) -> dict:
    # utf-8-sig: parse_binds_v2.py writes a BOM.
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return {tuple(r[k] for k in KEY): r for r in csv.DictReader(f)}


def cmd_extract(args):
    out_dir = Path(args.out) if args.out else Path.cwd()
    dest = parse(Path(args.mirror), args.version, out_dir / f"sc_keybinds_{args.version}.csv")
    print(f"wrote {dest}")


def cmd_diff(args):
    mirror = Path(args.mirror)
    with tempfile.TemporaryDirectory() as td:
        old = load(parse(mirror, args.old, Path(td) / "old.csv"))
        new = load(parse(mirror, args.new, Path(td) / "new.csv"))

    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = []
    for k in sorted(set(old) & set(new)):
        deltas = {c: (old[k][c], new[k][c]) for c in new[k]
                  if old[k].get(c, "") != new[k].get(c, "")}
        if deltas:
            changed.append((k, deltas))

    print(f"{args.old}  ->  {args.new}")
    print(f"  actions: {len(old)} -> {len(new)}")
    print(f"  added {len(added)} / removed {len(removed)} / changed {len(changed)}\n")

    for label, keys in (("ADDED", added), ("REMOVED", removed)):
        for am, an in keys:
            print(f"  [{label}] {am} :: {an}")
    for (am, an), deltas in changed:
        print(f"  [CHANGED] {am} :: {an}")
        for col, (o, n) in deltas.items():
            print(f"      {col}: {o!r} -> {n!r}")

    if not (added or removed or changed):
        print("  No keybind changes. Nothing to do in the stick repos.")
    return 1 if (added or removed or changed) else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mirror", default=str(DEFAULT_MIRROR),
                    help=f"mirror versions root (default: {DEFAULT_MIRROR})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="show which mirrored versions carry keybind sources"
                   ).set_defaults(func=cmd_list)

    p_ex = sub.add_parser("extract", help="parse one version to a CSV")
    p_ex.add_argument("version")
    p_ex.add_argument("--out", help="output directory (default: cwd)")
    p_ex.set_defaults(func=cmd_extract)

    p_df = sub.add_parser("diff", help="diff two versions' binds (exit 1 if anything changed)")
    p_df.add_argument("old")
    p_df.add_argument("new")
    p_df.set_defaults(func=cmd_diff)

    args = ap.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
