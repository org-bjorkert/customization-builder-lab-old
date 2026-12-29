#!/usr/bin/env python3
"""Resolve a customization selection against a LoopWorkspace checkout.

The selected patches are trial-applied in catalog order on the real source tree,
so every later patch is checked against the code produced by the earlier ones.
The chosen patches are copied into the checkout's patches/ folder under
lnl-NN-<name>.patch names. A build then applies them with
`git apply --allow-empty ./patches/*`, which uses the same order.
"""

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys

OWNED_PREFIX = "lnl-"
STATE_FILE = "lnl-customizations.json"


def git(ws, *args):
    return subprocess.run(["git", "-C", ws, *args], capture_output=True, text=True)


def reset_tree(ws):
    """Return source files (not patches/ or state) to the committed state."""
    git(ws, "submodule", "foreach", "--recursive", "git reset --hard -q && git clean -fdq")
    git(ws, "reset", "--hard", "-q")
    git(ws, "clean", "-fdq", "-e", "patches", "-e", STATE_FILE)


def patch_files(ws):
    """Files in patches/ in the order a build applies them (sorted by name)."""
    pdir = os.path.join(ws, "patches")
    if not os.path.isdir(pdir):
        return []
    return [os.path.join(pdir, n) for n in sorted(os.listdir(pdir))
            if os.path.isfile(os.path.join(pdir, n))]


def own_patch_files(ws):
    """Patches the builder's own earlier run wrote; the trial starts without them."""
    return [p for p in patch_files(ws) if not os.path.basename(p).startswith(OWNED_PREFIX)]


def apply_patch(ws, patch, check_only=False):
    args = ["apply", "--whitespace=nowarn", "--allow-empty"]
    if check_only:
        args.append("--check")
    args.append(os.path.abspath(patch))
    return git(ws, *args).returncode == 0


def variant_provides(entry, variant):
    return set(variant.get("provides", [entry["name"]]))


def variant_allowed(variant, branch):
    return not variant.get("branches") or branch in variant["branches"]


def candidates(entry, selection, branch):
    return [
        v for v in entry["variants"]
        if variant_allowed(v, branch) and variant_provides(entry, v) <= selection
    ]


def replay(ws, base, chosen):
    reset_tree(ws)
    for path in base:
        if not apply_patch(ws, path):
            raise RuntimeError(f"your own patch {os.path.basename(path)} does not apply")
    for _, _, path in chosen:
        if not apply_patch(ws, path):
            raise RuntimeError(f"replay failed for {path}")


def resolve(catalog, selection, branch, ws, patch_src, base):
    """Return (chosen, failed). chosen is a list of (entry_name, variant, path)."""
    chosen, failed = [], []
    covered = set()
    for entry in catalog["customizations"]:
        name = entry["name"]
        if name not in selection or name in covered:
            continue
        cands = candidates(entry, selection, branch)
        if not cands:
            failed.append({"name": name, "reason": f"no variant for branch {branch}"})
            continue
        tried = []
        done = False
        for variant in cands:
            path = os.path.join(patch_src, variant["file"])
            if not os.path.isfile(path):
                tried.append(f"{variant['file']} (missing in patch source)")
                continue
            replay(ws, base, chosen)
            if apply_patch(ws, path):
                chosen.append((name, variant, path))
                covered |= variant_provides(entry, variant)
                done = True
                break
            tried.append(variant["file"])
        if not done:
            after = [c[0] for c in chosen]
            context = f" after {', '.join(after)}" if after else ""
            failed.append({"name": name, "reason": "does not apply to this code" + context + ": " + ", ".join(tried)})
    reset_tree(ws)
    return chosen, failed


def verify_consumer(ws):
    """Apply every file in patches/ the way a build does, on a clean tree.

    The list is taken before the reset, since a reset restores the lnl-* files
    the branch tracks and those must not take part in the check.
    """
    files = patch_files(ws)
    reset_tree(ws)
    for path in files:
        if not apply_patch(ws, path):
            reset_tree(ws)
            return False, os.path.relpath(path, ws)
    reset_tree(ws)
    return True, None


def status(catalog, branch, ws, patch_src, installed, base):
    lines = []
    reset_tree(ws)
    for path in base:
        apply_patch(ws, path)
    for entry in catalog["customizations"]:
        cands = [v for v in entry["variants"] if variant_allowed(v, branch)]
        ok = None
        for v in cands:
            path = os.path.join(patch_src, v["file"])
            if os.path.isfile(path) and apply_patch(ws, path, check_only=True):
                ok = v["file"]
                break
        lines.append({"name": entry["name"], "title": entry["title"], "available": ok,
                      "installed": entry["name"] in installed})
    return lines


def write_summary(path, catalog, branch, lines_or_none, installed_names, failed, mode, note):
    out = []
    out.append(f"## Customizations for `{branch}`")
    out.append("")
    out.append(note)
    out.append("")
    if mode == "status":
        out.append("| Customization | Available | Installed |")
        out.append("|---|---|---|")
        for item in lines_or_none:
            avail = "yes" if item["available"] else "no"
            out.append(f"| {item['title']} (`{item['name']}`) | {avail} | {'yes' if item['installed'] else ''} |")
        out.append("")
    if failed:
        out.append("### Not applied")
        for f in failed:
            out.append(f"- `{f['name']}`: {f['reason']}")
        out.append("")
    descriptions = {e["name"]: e for e in catalog["customizations"]}
    selected = [n for n in installed_names if n in descriptions]
    if selected:
        out.append("### Notes for the selected customizations")
        for name in selected:
            entry = descriptions[name]
            out.append(f"**{entry['title']}**")
            for line in entry.get("notes", []):
                out.append(f"  {line}")
            out.append("")
    out.append("### Warning")
    out.append("")
    out.append("\n".join(catalog["warning"]))
    out.append("")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def write_owned(ws, chosen):
    """Replace the builder's files in the checkout with the chosen patches. Returns their paths."""
    pdir = os.path.join(ws, "patches")
    os.makedirs(pdir, exist_ok=True)
    for path in glob.glob(os.path.join(pdir, OWNED_PREFIX + "*")):
        os.remove(path)
    owned = []
    for index, (name, _, src) in enumerate(chosen, start=1):
        rel = f"patches/{OWNED_PREFIX}{index:02d}-{name}.patch"
        shutil.copyfile(src, os.path.join(ws, rel))
        owned.append(rel)
    return owned


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--patch-source", required=True, help="checkout of the patch repository")
    ap.add_argument("--workspace", required=True, help="checkout of the LoopWorkspace fork, submodules included")
    ap.add_argument("--branch", required=True, help="branch of the fork being customized: main, dev or next-dev")
    ap.add_argument("--mode", choices=("status", "set"), help="default: set if --select has names, else status")
    ap.add_argument("--select", default="", help="comma-separated names; empty with --mode set removes all")
    ap.add_argument("--state", help="lnl-customizations.json from the branch, if present")
    ap.add_argument("--summary", help="file to append the markdown summary to")
    ap.add_argument("--builder-commit", default="")
    ap.add_argument("--patch-commit", default="")
    args = ap.parse_args(argv)

    with open(args.catalog, encoding="utf-8") as fh:
        catalog = json.load(fh)
    known = [e["name"] for e in catalog["customizations"]]

    state = {}
    if args.state and os.path.isfile(args.state):
        with open(args.state, encoding="utf-8") as fh:
            state = json.load(fh)
    installed_names = state.get("selection", [])

    ws = os.path.abspath(args.workspace)
    summary = args.summary

    if (args.mode or ("set" if args.select.strip() else "status")) == "status":
        base = own_patch_files(ws)
        lines = status(catalog, args.branch, ws, args.patch_source, installed_names, base)
        if summary:
            write_summary(summary, catalog, args.branch, lines, installed_names, [], "status",
                          "Status only. Nothing was changed.")
        for item in lines:
            print(f"{item['name']}: available={item['available']} installed={item['installed']}")
        return 0

    requested = [s.strip() for s in args.select.split(",") if s.strip()]
    unknown = [n for n in requested if n not in known]
    if unknown:
        print(f"::error::Unknown customization: {', '.join(unknown)}")
        return 2
    requested = [n for n in known if n in set(requested)]
    selection = set(requested)

    base = own_patch_files(ws)
    chosen, failed = resolve(catalog, selection, args.branch, ws, args.patch_source, base)
    covered_names = set()
    for entry_name, variant, _ in chosen:
        covered_names |= variant_provides({"name": entry_name}, variant)
    for name in requested:
        if name not in covered_names and name not in [f["name"] for f in failed]:
            failed.append({"name": name, "reason": "no variant covers it"})

    note = ("Selection applied" if requested else "All customizations removed") if not failed else "Selection NOT applied. Fix the items below and run again."
    if failed:
        for f in failed:
            print(f"::error::{f['name']}: {f['reason']}")
        if summary:
            write_summary(summary, catalog, args.branch, None, requested, failed, "set", note)
        return 1

    installed = [{"name": name, "file": variant["file"], "provides": sorted(variant_provides(
        next(e for e in catalog["customizations"] if e["name"] == name), variant))}
        for name, variant, _ in chosen]
    write_owned(ws, chosen)

    ok, bad = verify_consumer(ws)
    if not ok:
        write_owned(ws, [])
        print(f"::error::Build check failed at {bad}")
        return 1

    # The check resets the tree, which restores tracked lnl-* files; write them again.
    owned = write_owned(ws, chosen)

    new_state = {
        "branch": args.branch,
        "selection": requested,
        "installed": installed,
        "files": owned,
        "builder_commit": args.builder_commit,
        "patch_commit": args.patch_commit,
    }
    state_path = os.path.join(ws, STATE_FILE)
    if requested:
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(new_state, fh, indent=2)
            fh.write("\n")
    elif os.path.exists(state_path):
        os.remove(state_path)

    if summary:
        write_summary(summary, catalog, args.branch, None, requested, [], "set", note)
    for rel in owned:
        print(f"wrote {rel}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except RuntimeError as exc:
        print(f"::error::{exc}")
        sys.exit(1)
