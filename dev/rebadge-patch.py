"""
Rebadge one stick repo from an old SC patch / JG release to a new one.

Renames the patch-versioned files and fixes the few places the version is
also written *inside* a file. Deliberately narrow: it never does a blanket
find/replace of the bare patch code, because that code ("481") also occurs
inside UUIDs and numeric values in the JG profiles.

What it touches
  - Joystick Gremlin Profile [...][<ver>][LIVE][<jg>].xml   -> renamed
  - layout_ENH_<stick>_<code>_LIVE_exported.xml             -> renamed
  - layout_SUB_Clear_Bindings_<code>_exported.xml           -> renamed
  - Tools/Bindings Toolkit [...][<ver>][LIVE].{bat,ps1}     -> renamed
  - Binding Charts/*[<ver>]*.{af,svg}                       -> renamed
  - inside both layouts: profileName="..." + <CustomisationUIHeader label="...">
  - inside Tools/*.{bat,ps1}: literal references to the renamed filenames

What it does NOT touch
  - the JG profile's XML body (it carries no version string at all)
  - .Assets/ (the distribution zip + dev fixtures are release-time artifacts)
  - the JG-version *detection* logic in the toolkit, which is a separate
    concern from the badge -- see --jg-gate in fix-jg-version-gate.py

Renames go through `git mv` so per-file history survives.

Usage:
  python rebadge-patch.py <stick-dir> --from-code 481 --to-code 410 \
      --from-ver 4.8.1 --to-ver 4.10.0 --from-jg R14 --to-jg R15 [--apply]
"""
import argparse
import glob
import os
import re
import subprocess
import sys


def read(path):
    raw = open(path, "rb").read()
    return raw.decode("utf-8-sig"), raw.startswith(b"\xef\xbb\xbf")


def write(path, text, bom):
    data = text.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    open(path, "wb").write(data)


def git_mv(repo, src, dst, apply_):
    rel_s = os.path.relpath(src, repo)
    rel_d = os.path.relpath(dst, repo)
    if not apply_:
        return "would rename: %s -> %s" % (rel_s, rel_d)
    r = subprocess.run(["git", "mv", rel_s, rel_d], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return "FAILED %s -> %s: %s" % (rel_s, rel_d, r.stderr.strip())
    return "renamed: %s -> %s" % (rel_s, rel_d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stick")
    ap.add_argument("--from-code", required=True)
    ap.add_argument("--to-code", required=True)
    ap.add_argument("--from-ver", required=True)
    ap.add_argument("--to-ver", required=True)
    ap.add_argument("--from-jg", default=None)
    ap.add_argument("--to-jg", default=None)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    repo = os.path.abspath(a.stick)
    if not os.path.isdir(os.path.join(repo, ".git")):
        sys.exit("%s is not a git repo" % repo)

    print("### %s%s" % (a.stick, "" if a.apply else "   [DRY RUN]"))

    def newname(name):
        n = name.replace("[%s]" % a.from_ver, "[%s]" % a.to_ver)
        n = n.replace("_%s_" % a.from_code, "_%s_" % a.to_code)
        n = re.sub(r"_%s(?=\.)" % re.escape(a.from_code), "_%s" % a.to_code, n)
        if a.from_jg and a.to_jg:
            n = n.replace("[%s]" % a.from_jg, "[%s]" % a.to_jg)
        return n

    # ---- renames (skip .Assets and .git) -----------------------------
    candidates = []
    for sub in ("", "Tools", "Binding Charts"):
        for f in sorted(glob.glob(os.path.join(repo, sub, "*"))):
            if not os.path.isfile(f):
                continue
            base = os.path.basename(f)
            if newname(base) != base:
                candidates.append(f)
    for f in candidates:
        d = os.path.join(os.path.dirname(f), newname(os.path.basename(f)))
        print("  " + git_mv(repo, f, d, a.apply))

    # ---- layout internals --------------------------------------------
    for f in sorted(glob.glob(os.path.join(repo, "layout_*.xml"))):
        # after --apply the file is already at its new name
        text, bom = read(f)
        new = text
        for attr in ("profileName", "label"):
            new = re.sub(
                r'(%s=")([^"]*?)%s([^"]*")' % (attr, re.escape(a.from_code)),
                lambda m: m.group(1) + m.group(2) + a.to_code + m.group(3),
                new, count=1)
        if new != text:
            if a.apply:
                write(f, new, bom)
            names = re.findall(r'(?:profileName|label)="([^"]*)"', new)[:2]
            print("  %s internals -> %s" % (os.path.basename(f), names))

    # ---- toolkit self-references --------------------------------------
    for f in sorted(glob.glob(os.path.join(repo, "Tools", "*"))):
        if not f.lower().endswith((".ps1", ".bat")):
            continue
        text, bom = read(f)
        new = text.replace("[%s]" % a.from_ver, "[%s]" % a.to_ver)
        if a.from_jg and a.to_jg:
            # only where it names OUR profile file, not prose about JG itself
            new = new.replace("[%s].xml" % a.from_jg, "[%s].xml" % a.to_jg)
        if new != text:
            if a.apply:
                write(f, new, bom)
            print("  %s: %d self-reference(s) updated"
                  % (os.path.basename(f), len(text.split("[%s]" % a.from_ver)) - 1))


if __name__ == "__main__":
    main()
