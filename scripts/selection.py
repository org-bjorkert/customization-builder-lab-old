#!/usr/bin/env python3
"""Turn the form Customize into the SELECTION value.

Usage: selection.py <catalog.json> <LoopWorkspace checkout>

Reads the inputs as JSON from INPUTS_JSON and writes MODE (status or set) and
SELECTION (comma-separated names in catalog order) to GITHUB_ENV.

The branch is made to match the boxes, so unticked means removed. form_state says
what was installed when the form was written, and the run stops if the branch has
changed since. Customizations in the LnL commands of the build workflows count as
installed; the commands are removed on publish.

A customization is never left out quietly: anything that cannot be carried over
stops the run before the branch is changed.
"""

import glob
import hashlib
import json
import os
import re
import sys

import strip_lnl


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
                   "is unknown. Delete the lnl-* files in patches/ and run again.")
    return []


def check_commands(found, problems):
    """Stop if the old commands cannot be moved as they are."""
    if problems:
        raise Stop("Your build workflow has customizations that cannot be moved to this builder:\n"
                   + "\n".join(f"- {p}" for p in problems)
                   + "\n\nTo stay with them, keep building as before and do not use this builder. "
                     "To go on without them, delete them from the workflow file and run again.")
    if len({frozenset(n) for n in found.values()}) > 1:
        raise Stop("The build workflows have different customizations. Make them the same and run again:\n"
                   + "\n".join(f"- {f}: {', '.join(n)}" for f, n in found.items()))


def current(catalog, target, repo, branch):
    """Return (names in use on the branch, form_state value). Old commands count as in use."""
    found, problems = old_commands(target, catalog)
    check_commands(found, problems)
    names = set(installed(target)).union(*found.values())
    odd = [n for n in names if not re.fullmatch(r"[A-Za-z0-9_]+", str(n))]
    if odd:
        raise Stop("lnl-customizations.json has names that are not customizations. Restore the file and run again.")
    known = [e["name"] for e in catalog["customizations"]]
    names = [n for n in known if n in names] + sorted(names - set(known))
    files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(target, "patches", "lnl-*")))
    digest = hashlib.sha256(json.dumps([repo, branch, names, files, found], sort_keys=True).encode()).hexdigest()
    return names, f"{len(names)} on {branch} in {repo} ({digest[:8]})"


def compose(inputs, catalog, target, repo, branch):
    """Return (mode, names, messages for the summary)."""
    if "form_state" not in inputs:
        raise Stop("This form has been replaced. Reload the Actions page and run Setup, then Customize.")
    names, state = current(catalog, target, repo, branch)
    if inputs["form_state"] != state:
        raise Stop("The branch has changed since the form was written. Reload the Customize page, "
                   "check the boxes and run again.")
    known = [e["name"] for e in catalog["customizations"]]
    on = {k for k, v in inputs.items() if k != "form_state" and str(v).lower() == "true"}
    if on - set(known):
        raise Stop(f"No longer available: {', '.join(sorted(on - set(known)))}. Untick to go on without.")
    wanted = [n for n in known if n in on]
    if not wanted and not names:
        return "status", [], ["Nothing is installed and no box is ticked."]
    messages = [f"{label}: {', '.join(n)}" for label, n in (
        ("To add", [n for n in wanted if n not in names]),
        ("To remove", [n for n in names if n not in wanted]),
        ("To keep, with the latest patches", [n for n in wanted if n in names])) if n]
    messages += [f"Commands to remove from {f}: {', '.join(n)}" for f, n in old_commands(target, catalog)[0].items()]
    return "set", wanted, messages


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
        mode, names, messages = compose(inputs, catalog, argv[1], os.environ.get("TARGET_REPO", ""),
                                        os.environ.get("TARGET_BRANCH", ""))
    except Stop as exc:
        report(f"## Nothing was changed\n\n{exc}")
        print("::error::" + str(exc).replace("%", "%25").replace("\n", "%0A"))
        return 2
    report("\n".join(f"- {m}" for m in messages))
    for message in messages:
        print(message)
    selection = ",".join(names)
    print(f"{mode}: {selection or '(none)'}")
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as fh:
            fh.write(f"MODE={mode}\nSELECTION={selection}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
