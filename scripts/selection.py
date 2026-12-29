#!/usr/bin/env python3
"""Turn the Run workflow form inputs into the SELECTION value.

Usage: selection.py <catalog.json> [<LoopWorkspace checkout>]

Reads the inputs as JSON from INPUTS_JSON and writes SELECTION (comma-separated
names in catalog order, empty = status only) to GITHUB_ENV.

- Ticked boxes: exactly those customizations.
- keep: what the builder installed on the branch, plus the customizations in the
  LnL commands of the build workflows. Those commands are removed on publish.

A customization is never left out quietly: anything that cannot be carried over
stops the run before the branch is changed.
"""

import glob
import json
import os
import sys

import strip_lnl

FORM_FIELDS = {"target_repo", "target_branch", "keep"}


class Stop(Exception):
    pass


def old_commands(target, catalog):
    """Return {workflow file: names} for the build workflows that have LnL commands."""
    found, problems = {}, []
    for rel in strip_lnl.BUILD_FILES:
        path = os.path.join(target, rel)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", newline="") as fh:
            names, bad, _ = strip_lnl.parse(fh.read(), catalog)
        problems += [f"{os.path.basename(rel)}, {p}" for p in bad]
        if names:
            found[os.path.basename(rel)] = names
    return found, problems


def installed(target):
    path = os.path.join(target, "lnl-customizations.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)["selection"]
    if glob.glob(os.path.join(target, "patches", "lnl-*")):
        raise Stop("patches/ has lnl-* files but lnl-customizations.json is missing, so what is installed "
                   "is unknown. Tick the customizations you want instead of keep.")
    return []


def compose(inputs, catalog, target):
    """Return (names, messages for the summary)."""
    known = [e["name"] for e in catalog["customizations"]]
    on = {k for k, v in inputs.items() if k not in FORM_FIELDS and str(v).lower() not in ("", "false", "none")}
    keep = str(inputs.get("keep")).lower() == "true"
    if on - set(known):
        raise Stop(f"Not available in this builder: {', '.join(sorted(on - set(known)))}. "
                   "Reload the Actions page to get the current form and run again.")
    found, problems = old_commands(target, catalog)

    if not keep and not on:
        messages = [f"{f} has old customization commands for: {', '.join(n)}. Run with only keep ticked to move them here."
                    for f, n in found.items()]
        return [], messages + problems

    if problems:
        raise Stop("Your build workflow has customizations that cannot be moved to this builder:\n"
                   + "\n".join(f"- {p}" for p in problems)
                   + "\n\nTo stay with them, keep building as before and do not use this builder. "
                     "To go on without them, delete them from the workflow file and run again.")
    if not keep:
        if found:
            raise Stop("Your build workflow still has old customization commands. Run once with only keep "
                       "ticked to move them here, then change the selection.")
        return [n for n in known if n in on], []

    if len({frozenset(n) for n in found.values()}) > 1:
        raise Stop("The build workflows have different customizations. Make them the same and run again:\n"
                   + "\n".join(f"- {f}: {', '.join(n)}" for f, n in found.items()))
    before = installed(target)
    gone = [n for n in before if n not in known]
    if gone:
        raise Stop(f"Installed but no longer available: {', '.join(gone)}. "
                   "Tick the customizations you want instead of keep.")
    wanted = set(before).union(*found.values())
    messages = [f"Moved from {f}: {', '.join(n)}" for f, n in found.items()]
    if on:
        messages.append(f"keep is ticked, so these boxes were ignored: {', '.join(n for n in known if n in on)}")
    if not wanted:
        messages.append("Nothing is installed on the branch, so there is nothing to keep.")
    return [n for n in known if n in wanted], messages


def report(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path and text:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n\n")


def main(argv):
    with open(argv[0], encoding="utf-8") as fh:
        catalog = json.load(fh)
    inputs = json.loads(os.environ.get("INPUTS_JSON") or "{}")
    try:
        names, messages = compose(inputs, catalog, argv[1] if len(argv) > 1 else "target")
    except Stop as exc:
        report(f"## Nothing was changed\n\n{exc}")
        print("::error::" + str(exc).replace("%", "%25").replace("\n", "%0A"))
        return 2
    report("\n".join(f"- {m}" for m in messages))
    for message in messages:
        print(message)
    selection = ",".join(names)
    print(f"selection: {selection or '(status only)'}")
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as fh:
            fh.write(f"SELECTION={selection}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
