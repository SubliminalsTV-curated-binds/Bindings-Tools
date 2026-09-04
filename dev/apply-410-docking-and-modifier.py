"""
Apply the SC 4.10 bind changes to a stick's layout XML + JG profile.

SC 4.10 reworked docking:
    v_invoke_docking       -> deleted
    v_toggle_docking_mode  -> deleted
    v_toggle_docking_request -> new, replaces both (keyboard default ralt+n)

Because the docking toggle was previously unbindable, every stick worked around
it with a tempo: tap = the vjoy slot, hold = a synthetic Right Alt+N macro.
4.10 makes it a real bind, so the workaround is retired.

This script does, per stick:

  LAYOUT XML
    - replace the two dead <action> blocks in <actionmap name="spaceship_docking">
      with a single v_toggle_docking_request on the same slot.
      (Alphabetical order is preserved: v_dock_toggle_view < v_toggle_docking_request.)
      Other actions sharing that slot -- landing gear, autoland, jump request,
      lights-on-double-tap -- are left untouched.

  JG PROFILE (only sticks that carried the macro)
    - repoint the docking root from the tempo to the tempo's own map-to-vjoy,
      collapsing tap/hold into a plain press
    - strip the now-meaningless ".tap" suffix from that emit's moniker
    - refresh the root label + description prose
    (The orphaned tempo + macro are removed afterwards by remove-orphan-actions.py.)

  JG PROFILE (--modifier, sticks whose Modifier release still uses "Previous")
    - change-type Previous -> Temporary with an explicit <target-mode>.
      JG R15 no longer pops the mode stack correctly via "Previous"; an explicit
      temporary push to the home mode is the working equivalent.

Discovery-based: nothing is keyed to a hard-coded action id, so this survives
profile edits and can be re-pointed at a future patch.

Usage:
  python apply-410-docking-and-modifier.py <stick-dir> [--modifier SCM Mode] [--apply]
Defaults to a dry run.
"""
import argparse
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

DEAD = ("v_invoke_docking", "v_toggle_docking_mode")
NEW_ACTION = "v_toggle_docking_request"


def read(path):
    """Read preserving BOM presence and line endings; return (text, had_bom)."""
    raw = open(path, "rb").read()
    bom = raw.startswith(b"\xef\xbb\xbf")
    return raw.decode("utf-8-sig"), bom


def write(path, text, bom):
    data = text.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    open(path, "wb").write(data)


def props(el):
    out = {}
    for p in el.findall("property"):
        n, v = p.find("name"), p.find("value")
        if n is not None and v is not None:
            out[n.text] = v.text or ""
    return out


# ---------------------------------------------------------------- layout


def fix_layout(path, apply_):
    text, bom = read(path)
    m = re.search(r'([ \t]*)<actionmap name="spaceship_docking">(.*?)</actionmap>',
                  text, re.S)
    if not m:
        return "no spaceship_docking actionmap"
    block = m.group(2)

    slots = set()
    for name in DEAD:
        for a in re.finditer(
                r'<action name="%s">\s*<rebind input="([^"]+)"[^/>]*/>\s*</action>\s*'
                % re.escape(name), block):
            slots.add(a.group(1))
    if not slots:
        if NEW_ACTION in block:
            return "already on %s" % NEW_ACTION
        return "no dead docking binds found"
    if len(slots) > 1:
        return "ABORT: dead docking binds span multiple slots %s" % sorted(slots)
    slot = slots.pop()

    # Drop both dead blocks, then insert the replacement where the first one sat.
    new_block = block
    first_at = None
    for name in DEAD:
        # Consume exactly the action's own lines -- never the following line's
        # indent, or the closing </actionmap> loses its leading whitespace.
        pat = re.compile(
            r'([ \t]*)<action name="%s">[ \t]*\r?\n'
            r'[ \t]*<rebind input="[^"]+"[^/>]*/>[ \t]*\r?\n'
            r'[ \t]*</action>[ \t]*\r?\n'
            % re.escape(name))
        mm = pat.search(new_block)
        if not mm:
            continue
        if first_at is None:
            first_at = (mm.start(), mm.group(1))
        new_block = new_block[:mm.start()] + new_block[mm.end():]

    indent = first_at[1]
    nl = "\r\n" if "\r\n" in text else "\n"
    repl = ('%s<action name="%s">%s%s <rebind input="%s"/>%s%s</action>%s'
            % (indent, NEW_ACTION, nl, indent, slot, nl, indent, nl))
    new_block = new_block[:first_at[0]] + repl + new_block[first_at[0]:]

    new_text = text[:m.start(2)] + new_block + text[m.end(2):]
    if apply_:
        write(path, new_text, bom)
    return "%s -> %s on %s" % (" + ".join(DEAD), NEW_ACTION, slot)


# ---------------------------------------------------------------- profile


def find_docking(root):
    """Return (root_id, tempo_id, vjoy_id, macro_id, desc_id) for the docking tempo."""
    lib = {a.get("id"): a for a in root.find("library").findall("action")}
    for aid, a in lib.items():
        if a.get("type") != "tempo":
            continue
        macro = None
        for tag in ("long-actions",):
            cont = a.find(tag)
            if cont is None:
                continue
            for x in cont.findall("action-id"):
                c = lib.get(x.text)
                if c is not None and c.get("type") == "macro" \
                        and "ock" in props(c).get("action-label", ""):
                    macro = x.text
        if macro is None:
            continue
        short = a.find("short-actions")
        vjoy = None
        if short is not None:
            for x in short.findall("action-id"):
                c = lib.get(x.text)
                if c is not None and c.get("type") == "map-to-vjoy":
                    vjoy = x.text
        if vjoy is None:
            continue
        for bid, b in lib.items():
            if b.get("type") != "root":
                continue
            acts = b.find("actions")
            if acts is None or not any(x.text == aid for x in acts.findall("action-id")):
                continue
            desc = None
            for x in acts.findall("action-id"):
                c = lib.get(x.text)
                if c is not None and c.get("type") == "description":
                    desc = x.text
            return bid, aid, vjoy, macro, desc, lib
    return (None,) * 5 + (lib,)


def set_prop(text, action_id, prop_name, new_value):
    """Replace a <property> value inside one <action id=...> block."""
    start = text.find('<action id="%s"' % action_id)
    if start < 0:
        return text, False
    end = start
    depth_probe = re.compile(r"</action>(?!-id)")
    mm = depth_probe.search(text, start)
    end = mm.end() if mm else len(text)
    seg = text[start:end]
    pat = re.compile(r"(<name>%s</name>\s*\r?\n?\s*<value>)(.*?)(</value>)"
                     % re.escape(prop_name), re.S)
    new_seg, n = pat.subn(lambda m: m.group(1) + new_value + m.group(3), seg, count=1)
    if not n:
        return text, False
    return text[:start] + new_seg + text[end:], True


def fix_profile_docking(path, apply_, new_desc, new_root_label):
    text, bom = read(path)
    root = ET.fromstring(text)
    root_id, tempo_id, vjoy_id, macro_id, desc_id, lib = find_docking(root)
    if root_id is None:
        return "no docking tempo (nothing to collapse)"

    notes = []
    # 1. repoint the root: tempo -> the tempo's own vjoy emit
    start = text.find('<action id="%s"' % root_id)
    mm = re.compile(r"</action>(?!-id)").search(text, start)
    seg = text[start:mm.end()]
    new_seg = seg.replace("<action-id>%s</action-id>" % tempo_id,
                          "<action-id>%s</action-id>" % vjoy_id)
    if new_seg == seg:
        return "ABORT: could not repoint root %s" % root_id
    text = text[:start] + new_seg + text[mm.end():]
    notes.append("root -> plain press (tempo dropped)")

    # 2. strip the ".tap" leaf suffix from the emit's moniker
    lbl = props(lib[vjoy_id]).get("action-label", "")
    if lbl.endswith(".tap"):
        text, ok = set_prop(text, vjoy_id, "action-label", lbl[:-4])
        if ok:
            notes.append("moniker %s -> %s" % (lbl, lbl[:-4]))

    # 3. refresh root label + description prose
    if new_root_label:
        text, ok = set_prop(text, root_id, "action-label", new_root_label)
        if ok:
            notes.append("root label -> %r" % new_root_label)
    if desc_id and new_desc:
        text, ok = set_prop(text, desc_id, "description", new_desc)
        if ok:
            notes.append("description refreshed")

    if apply_:
        write(path, text, bom)
    return "; ".join(notes)


def fix_profile_modifier(path, apply_, home_mode):
    text, bom = read(path)
    root = ET.fromstring(text)
    lib = {a.get("id"): a for a in root.find("library").findall("action")}
    targets = [aid for aid, a in lib.items()
               if a.get("type") == "change-mode"
               and props(a).get("change-type") == "Previous"]
    if not targets:
        return "no 'Previous' change-mode (already R15-style or a different pattern)"
    notes = []
    for aid in targets:
        old_label = props(lib[aid]).get("action-label", "")
        text, ok = set_prop(text, aid, "change-type", "Temporary")
        if not ok:
            continue
        # insert <target-mode> right after the change-type property block
        start = text.find('<action id="%s"' % aid)
        mm = re.compile(r"</action>(?!-id)").search(text, start)
        seg = text[start:mm.end()]
        # Stop exactly at the newline -- consuming the following line's indent
        # would push <target-mode> in and strip the next property's indent.
        ct = re.search(
            r"[ \t]*<property type=\"string\">[ \t]*\r?\n"
            r"[ \t]*<name>change-type</name>.*?</property>[ \t]*\r?\n",
            seg, re.S)
        nl = "\r\n" if "\r\n" in text else "\n"
        block = (f'            <target-mode>{nl}'
                 f'                <property type="string">{nl}'
                 f'                    <name>name</name>{nl}'
                 f'                    <value>{home_mode}</value>{nl}'
                 f'                </property>{nl}'
                 f'            </target-mode>{nl}')
        seg = seg[:ct.end()] + block + seg[ct.end():]
        text = text[:start] + seg + text[mm.end():]
        # relabel: keep the leading moniker + quoted friendly label, replace the prose
        m = re.match(r'^(\S+\s+"[^"]*"\s*)', old_label)
        prefix = m.group(1) if m else ""
        new_label = f"{prefix}Release Modifier -- return to {home_mode} (JG R15)."
        text, _ = set_prop(text, aid, "action-label", new_label)
        notes.append("Previous -> Temporary/%s" % home_mode)
    if apply_:
        write(path, text, bom)
    return "; ".join(notes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stick")
    ap.add_argument("--modifier", metavar="HOME_MODE",
                    help="also convert a 'Previous' Modifier release to Temporary->HOME_MODE")
    ap.add_argument("--desc", default=None, help="new description prose for the docking root")
    ap.add_argument("--root-label", default=None, help="new action-label for the docking root")
    ap.add_argument("--layout-only", action="store_true",
                    help="skip the profile entirely (use when JG has it open)")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    layouts = [f for f in glob.glob(os.path.join(args.stick, "layout_*.xml"))
               if "Clear_Bindings" not in f]
    profs = glob.glob(os.path.join(args.stick, "Joystick Gremlin Profile*.xml"))
    if not layouts or not profs:
        sys.exit("could not find layout + profile in %s" % args.stick)

    print("### %s%s" % (args.stick, "" if args.apply else "   [DRY RUN]"))
    for lay in layouts:
        print("  layout  :", fix_layout(lay, args.apply))
    if args.layout_only:
        print("  profile : skipped (--layout-only)")
        return
    print("  profile :", fix_profile_docking(profs[0], args.apply, args.desc, args.root_label))
    if args.modifier:
        print("  modifier:", fix_profile_modifier(profs[0], args.apply, args.modifier))


if __name__ == "__main__":
    main()
