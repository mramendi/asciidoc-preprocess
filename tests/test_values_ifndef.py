"""Tests for values-ifndef.py, run via subprocess."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "values-ifndef.py"


def run_values_ifndef(values, config_json=None, legacy_list=None, extra_args=None):
    with tempfile.TemporaryDirectory() as tmp:
        if config_json is not None:
            (Path(tmp) / "conditionals.json").write_text(config_json, encoding="utf-8")
        if legacy_list is not None:
            (Path(tmp) / "conditionals.lst").write_text(legacy_list, encoding="utf-8")
        cmd = [sys.executable, str(SCRIPT)] + (extra_args or []) + list(values)
        result = subprocess.run(cmd, capture_output=True, text=True,
                                cwd=tmp, timeout=30)
        return result.returncode, result.stdout, result.stderr


class TestLegacyPath(unittest.TestCase):
    def test_inversion(self):
        rc, out, err = run_values_ifndef(["azure"], legacy_list="azure\naws\nonprem\n")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, 'role="otherprops:aws otherprops:onprem"\n')

    def test_ifdef_exact(self):
        rc, out, err = run_values_ifndef(["azure"], legacy_list="azure\naws\n",
                                         extra_args=["--ifdef"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, 'role="otherprops:azure"\n')

    def test_dot_format(self):
        rc, out, err = run_values_ifndef(["azure"], legacy_list="azure\naws\n",
                                         extra_args=["--dot"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '.otherprops:aws\n')

    def test_explicit_list_flag(self):
        rc, out, err = run_values_ifndef(
            ["azure"], extra_args=["--list", str(REPO / "tests" / "fixtures" /
                                                 "legacy" / "conditionals.lst")])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, 'role="otherprops:aws otherprops:onprem"\n')


class TestJsonPath(unittest.TestCase):
    CONFIG = ('{"properties": {'
              '"product": {"openshift": null, "ocp": null, '
              '"k8s": {"value": "openshift"}}, '
              '"audience": ["admin", "developer"]}}')

    def test_property_shown_and_complement_per_property(self):
        rc, out, err = run_values_ifndef(["ocp"], config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # complement of ocp within product; k8s aliases to openshift -> dedupe
        self.assertEqual(out, 'role="product:openshift"\n')

    def test_ifdef_translation(self):
        rc, out, err = run_values_ifndef(["k8s"], config_json=self.CONFIG,
                                         extra_args=["--ifdef"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, 'role="product:openshift"\n')

    def test_audience(self):
        rc, out, err = run_values_ifndef(["admin"], config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, 'role="audience:developer"\n')

    def test_dot_format(self):
        rc, out, err = run_values_ifndef(["k8s"], config_json=self.CONFIG,
                                         extra_args=["--ifdef", "--dot"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '.product:openshift\n')

    def test_unknown_value_fatal(self):
        rc, out, err = run_values_ifndef(["ghost"], config_json=self.CONFIG)
        self.assertNotEqual(rc, 0)
        self.assertIn("'ghost'", err)

    def test_mixed_properties_fatal(self):
        rc, out, err = run_values_ifndef(["ocp", "admin"], config_json=self.CONFIG)
        self.assertNotEqual(rc, 0)
        self.assertIn("several properties", err)

    def test_single_value_empty_complement_fatal(self):
        # ifndef on the only value of a property cannot work (DITA
        # filtering includes by default and needs a value to exclude):
        # clean error, not a silently empty output
        config = '{"properties": {"platform": ["edge"], "otherprops": ["a"]}}'
        rc, out, err = run_values_ifndef(["edge"], config_json=config)
        self.assertNotEqual(rc, 0)
        self.assertIn("complement is empty", err)


class TestSelection(unittest.TestCase):
    def test_both_flags_fatal(self):
        rc, out, err = run_values_ifndef(
            ["a"], extra_args=["--list", "my.lst", "--config", "my.json"],
            config_json=None, legacy_list=None)
        # note: flags point at files that need not even exist - the
        # mutual-exclusion check fires before any file is opened
        self.assertNotEqual(rc, 0)
        self.assertIn("both --list and --config", err)

    def test_no_config_fatal(self):
        rc, out, err = run_values_ifndef(["a"])
        self.assertNotEqual(rc, 0)
        self.assertIn("no configuration found", err)


if __name__ == "__main__":
    unittest.main()
