#!/usr/bin/env python3
"""Checks for the form, selection and migration logic. Needs no checkout."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import form  # noqa: E402
import make_workflow  # noqa: E402
import selection  # noqa: E402
import strip_lnl  # noqa: E402

with open(os.path.join(ROOT, "catalog.json"), encoding="utf-8") as fh:
    CATALOG = json.load(fh)

SCRIPT = "https://raw.githubusercontent.com/loopandlearn/lnl-scripts/main/CustomizationSelect.sh"
CALL = f'  /bin/bash -c "$(curl -fsSL \\\n  {SCRIPT})" \\\n'
RAW = "https://raw.githubusercontent.com/loopandlearn/customization/"


def curl(path):
    return f"  curl -L {path} | git apply -v --whitespace=fix\n"


class Parse(unittest.TestCase):
    def ok(self, text, names, left=""):
        self.assertEqual(strip_lnl.parse(text, CATALOG), (names, [], left))

    def bad(self, text):
        self.assertTrue(strip_lnl.parse(text, CATALOG)[1], text)

    def test_calls(self):
        self.ok(CALL + "  basal_lock \\\n  2002\n", ["basal_lock", "profiles"])
        self.ok(f'  bash -c "$(curl -fsSL {SCRIPT})" basal_lock now_line\n', ["basal_lock", "now_line"])
        self.ok(CALL.replace("\n", "\r\n") + "  basal_lock\r\n", ["basal_lock"])

    def test_comments_are_not_installed(self):
        self.ok(CALL + "  basal_lock \\\n  #lnl_icon\n", ["basal_lock"])
        self.ok(CALL + "  basal_lock # not no_auth\n", ["basal_lock"])
        text = "  #" + curl(RAW + "main/no_auth/no_auth.patch")
        self.ok(text, [], text)

    def test_patch_urls(self):
        for url in (RAW + "main/", RAW + "refs/heads/main/", "https://github.com/loopandlearn/customization/raw/main/"):
            self.ok(curl(url + "no_auth/no_auth.patch"), ["no_auth"])
        self.ok(curl(RAW + "main/basal_lock/main3149_basal_lock_profiles.patch"), ["profiles", "basal_lock"])

    def test_other_lines_stay(self):
        rest = "  git apply ./patches/* --allow-empty\n  curl https://example.com/a.patch | git apply\n"
        self.ok(CALL + "  basal_lock\n" + rest, ["basal_lock"], rest)

    def test_anything_uncertain_is_a_problem(self):
        self.bad(CALL + "  basal_lock \\\n  xdrip_cgm\n")
        self.bad(CALL + "  basal_lock \\\n  git apply ./patches/* --allow-empty\n")
        self.bad("  PATCH_BRANCH=dev " + CALL.strip(" ") + "  basal_lock\n")
        self.bad(curl(RAW + "dev/no_auth/no_auth.patch"))
        self.bad(curl(RAW + "main/archive/foo.patch"))
        self.bad(f"  curl -L {RAW}main/no_auth/no_auth.patch -o p.patch\n  git apply p.patch\n")
        self.bad(f"  curl -L {RAW}main/no_auth/no_auth.patch | git apply --directory=Loop\n")


class Compose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, ".github/workflows"))
        os.makedirs(os.path.join(self.tmp.name, "patches"))

    def write(self, rel, text):
        with open(os.path.join(self.tmp.name, rel), "w", encoding="utf-8") as out:
            out.write(text)

    def install(self, *names):
        self.write("lnl-customizations.json", json.dumps({"selection": list(names)}))

    def form(self, repo="me/LoopWorkspace", branch="main"):
        """Return (inputs as GitHub sends them for the untouched form, form text)."""
        names, state = selection.current(CATALOG, self.tmp.name, repo, branch)
        text = make_workflow.render_form(CATALOG, names, state, repo, branch)
        return {"form_state": state, **{n: n in names for n in form.boxes(text)}}, text

    def submit(self, inputs, repo="me/LoopWorkspace", branch="main"):
        return selection.compose(inputs, CATALOG, self.tmp.name, repo, branch)[:2]

    def form_stops(self, text, *args, **kwargs):
        with self.assertRaises(selection.Stop) as ctx:
            self.submit(*args, **kwargs)
        self.assertIn(text, str(ctx.exception))

    def test_form_follows_the_boxes(self):
        self.assertEqual(self.submit(self.form()[0]), ("status", []))
        self.install("no_auth", "profiles")
        inputs, text = self.form()
        self.assertEqual(text.count("default: true"), 2)
        self.assertIn('TARGET_REPO: "me/LoopWorkspace"\n      TARGET_BRANCH: "main"\n', text)
        self.assertEqual(self.submit(inputs), ("set", ["no_auth", "profiles"]))
        self.assertEqual(self.submit({**inputs, "now_line": True, "no_auth": False}), ("set", ["now_line", "profiles"]))
        self.assertEqual(self.submit({**inputs, "profiles": False, "no_auth": False}), ("set", []))

    def test_no_placeholder_is_left(self):
        for text in (self.form()[1], make_workflow.render_refresh("me/LoopWorkspace", "main")):
            self.assertNotIn("@@", text)

    def test_old_form_stops(self):
        self.install("no_auth")
        inputs, _ = self.form()
        self.form_stops("Reload", inputs, branch="dev")
        self.form_stops("Reload", inputs, repo="you/LoopWorkspace")
        self.write("patches/lnl-01-no_auth.patch", "")
        self.form_stops("Reload", inputs)
        inputs, _ = self.form()
        self.install("no_auth", "profiles")
        self.form_stops("Reload", inputs)

    def test_form_moves_old_commands(self):
        self.write(strip_lnl.BUILD_FILES[0], CALL + "  now_line\n")
        self.install("no_auth")
        self.assertEqual(self.submit(self.form()[0]), ("set", ["no_auth", "now_line"]))
        self.write(strip_lnl.BUILD_FILES[0], CALL + "  xdrip_cgm\n")
        self.form_stops("xdrip_cgm", {"form_state": "any"})

    def test_names_from_the_branch_are_checked(self):
        for name in ("x:\n        default: true", "a b", ""):
            self.install(name)
            with self.assertRaises(selection.Stop):
                self.form()
        with self.assertRaises(ValueError):
            make_workflow.render_form(CATALOG, [], "0", "me/LoopWorkspace", "${{ secrets.X }}")

    def test_removed_from_catalog(self):
        self.install("gone", "no_auth")
        inputs, text = self.form()
        self.assertIn("gone (no longer available", text)
        self.form_stops("gone", inputs)
        self.assertEqual(self.submit({**inputs, "gone": False}), ("set", ["no_auth"]))

    def test_different_workflows_stop(self):
        self.write(strip_lnl.BUILD_FILES[0], CALL + "  now_line\n")
        self.write(strip_lnl.BUILD_FILES[1], CALL + "  no_auth\n")
        self.form_stops("different customizations", {"form_state": "any"})

    def test_unclear_state_stops(self):
        self.write("patches/lnl-01-no_auth.patch", "")
        self.form_stops("missing", {"form_state": "any"})

    def test_a_form_without_state_stops(self):
        self.form_stops("replaced", {"keep": True, "no_auth": True})


if __name__ == "__main__":
    unittest.main()
