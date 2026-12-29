#!/usr/bin/env python3
"""Write the workflows Customize and Refresh in the user's builder fork.

Usage:
  form.py --find-target                             read the Setup form, give repo and branch
  form.py <catalog.json> <LoopWorkspace checkout>   write the workflows if they differ
  ... --after-run                                   the same, with problems as warnings

The two workflow files exist only in the fork, so a sync with upstream never
touches them. Needs gh with GH_TOKEN, and GITHUB_REPOSITORY.
"""

import base64
import json
import os
import re
import subprocess
import sys

import make_workflow
import selection

BRANCH = "main"


def api(*args):
    return subprocess.run(["gh", "api", *args], capture_output=True, text=True)


def read(repo, path):
    """Return (text, sha) of a file in the fork, or ("", None)."""
    res = api(f"repos/{repo}/contents/{path}?ref={BRANCH}")
    if res.returncode:
        if "HTTP 404" in res.stderr:
            return "", None
        raise RuntimeError(res.stderr.strip())
    data = json.loads(res.stdout)
    return base64.b64decode(data["content"]).decode("utf-8"), data["sha"]


def boxes(text):
    return set(re.findall(r"^      (\w+):\n        type: boolean$", text, re.M))


def write(repo, path, text):
    """Write a file in the fork if it differs. Returns the text it had."""
    old, sha = read(repo, path)
    if text != old:
        args = ["-f", f"message=Update {os.path.basename(path)}", "-f", f"branch={BRANCH}",
                "-f", "content=" + base64.b64encode(text.encode("utf-8")).decode("ascii")]
        if sha:
            args += ["-f", f"sha={sha}"]
        res = api("--method", "PUT", f"repos/{repo}/contents/{path}", *args)
        if res.returncode:
            raise RuntimeError(res.stderr.strip())
    print(f"{os.path.basename(path)}: {'written' if text != old else 'up to date'}")
    return old


def find_target():
    name = os.environ.get("TARGET_REPO_INPUT") or f"{os.environ['OWNER']}/LoopWorkspace"
    res = api(f"repos/{name}", "--jq", ".default_branch")
    if res.returncode:
        raise selection.Stop(f"{name} could not be read. Check that GH_PAT is set in this fork and still valid. If your "
                             "LoopWorkspace fork has another name or owner, fill in target_repo.")
    branch = os.environ.get("TARGET_BRANCH_INPUT") or res.stdout.strip()
    with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as fh:
        fh.write(f"TARGET_REPO={name}\nTARGET_BRANCH={branch}\n")
    print(f"Using {branch} in {name}")


def update(repo, catalog, target):
    where = os.environ["TARGET_REPO"], os.environ["TARGET_BRANCH"]
    names, state = selection.current(catalog, target, *where)
    write(repo, make_workflow.REFRESH, make_workflow.render_refresh(*where))
    old = write(repo, make_workflow.FORM, make_workflow.render_form(catalog, names, state, *where))
    link = f"https://github.com/{repo}/actions/workflows/{os.path.basename(make_workflow.FORM)}"
    new = [e["title"] for e in catalog["customizations"] if old and e["name"] not in boxes(old)]
    lines = ["### Next", "", f"Open [Customize]({link}) and choose Run workflow. It is for `{where[1]}` in {where[0]}. "
             f"What you have now is already ticked: {', '.join(names) or 'nothing'}."]
    lines += [f"- New in the list: {title}" for title in new]
    selection.report("\n".join(lines))


def main(argv):
    repo = os.environ["GITHUB_REPOSITORY"]
    after_run = "--after-run" in argv
    try:
        if argv == ["--find-target"]:
            find_target()
        else:
            with open(argv[0], encoding="utf-8") as fh:
                update(repo, json.load(fh), argv[1])
    except (selection.Stop, RuntimeError, ValueError) as exc:
        text = "Customize was not updated."
        print(f"::{'warning' if after_run else 'error'}::{text} " + str(exc).replace("%", "%25").replace("\n", "%0A"))
        selection.report(f"> {text}" if after_run else f"## {text}\n\n{exc}")
        return 0 if after_run else 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
