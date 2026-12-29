#!/usr/bin/env python3
"""Checks for scripts/selection.py and scripts/strip_lnl.py. Needs no checkout."""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import selection  # noqa: E402
import strip_lnl  # noqa: E402

with open(os.path.join(ROOT, "catalog.json"), encoding="utf-8") as fh:
    CATALOG = json.load(fh)

SCRIPT = "https://raw.githubusercontent.com/loopandlearn/lnl-scripts/main/CustomizationSelect.sh"
CALL = f'  /bin/bash -c "$(curl -fsSL \\\n  {SCRIPT})" \\\n'
RAW = "https://raw.githubusercontent.com/loopandlearn/customization/"
KEEP = {"keep": True}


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

    def names(self, inputs):
        return selection.compose(inputs, CATALOG, self.tmp.name)[0]

    def stops(self, inputs, text):
        with self.assertRaises(selection.Stop) as ctx:
            self.names(inputs)
        self.assertIn(text, str(ctx.exception))

    def test_boxes(self):
        self.assertEqual(self.names({"profiles": True, "no_auth": True, "now_line": False}), ["no_auth", "profiles"])
        self.assertEqual(self.names({"target_repo": "", "target_branch": "main", "keep": False}), [])
        self.stops({"no_auth": True, "xdrip_cgm": True}, "xdrip_cgm")

    def test_keep_joins_installed_and_old_commands(self):
        self.write("lnl-customizations.json", json.dumps({"selection": ["basal_lock"], "installed": []}))
        self.assertEqual(self.names(KEEP), ["basal_lock"])
        self.write(strip_lnl.BUILD_FILES[0], CALL + "  now_line\n")
        self.assertEqual(self.names(KEEP), ["now_line", "basal_lock"])
        self.assertEqual(self.names({**KEEP, "no_auth": True}), ["now_line", "basal_lock"])

    def test_old_commands_block_a_new_selection(self):
        self.write(strip_lnl.BUILD_FILES[0], CALL + "  now_line\n")
        self.stops({"no_auth": True}, "only keep")
        self.assertEqual(self.names({}), [])

    def test_unsupported_name_stops(self):
        self.write(strip_lnl.BUILD_FILES[1], CALL + "  xdrip_cgm\n")
        self.stops(KEEP, "xdrip_cgm")
        self.stops({"no_auth": True}, "xdrip_cgm")

    def test_different_workflows_stop(self):
        self.write(strip_lnl.BUILD_FILES[0], CALL + "  now_line\n")
        self.write(strip_lnl.BUILD_FILES[1], CALL + "  no_auth\n")
        self.stops(KEEP, "different customizations")

    def test_keep_stops_when_installed_set_is_unclear(self):
        self.assertEqual(self.names(KEEP), [])
        self.write("patches/lnl-01-no_auth.patch", "")
        self.stops(KEEP, "missing")
        self.write("lnl-customizations.json", json.dumps({"selection": ["gone"]}))
        self.stops(KEEP, "gone")


if __name__ == "__main__":
    unittest.main()
