"""End-to-end tests for preprocess_conditionals.py, run via subprocess."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "preprocess_conditionals.py"
FIXTURES = REPO / "tests" / "fixtures" / "legacy"


def run_preprocess(input_text=None, config_json=None, legacy_list=None,
                   input_path=None, extra_args=None, chdir_files=None):
    """Run the preprocessor in a temp directory.

    Exactly one of input_text/input_path must be given (input_path for a
    fixture file, input_text for inline content written to input.adoc).
    config_json / legacy_list / chdir_files are written into the temp dir
    as conditionals.json / conditionals.lst / arbitrary filenames.
    """
    with tempfile.TemporaryDirectory() as tmp:
        if input_text is not None:
            (Path(tmp) / "input.adoc").write_text(input_text, encoding="utf-8")
            input_name = "input.adoc"
        else:
            input_name = str(input_path)
        if config_json is not None:
            (Path(tmp) / "conditionals.json").write_text(config_json, encoding="utf-8")
        if legacy_list is not None:
            (Path(tmp) / "conditionals.lst").write_text(legacy_list, encoding="utf-8")
        for name, content in (chdir_files or {}).items():
            (Path(tmp) / name).write_text(content, encoding="utf-8")

        cmd = [sys.executable, str(SCRIPT), input_name] + (extra_args or [])
        result = subprocess.run(cmd, capture_output=True, text=True,
                                cwd=tmp, timeout=30)
        return result.returncode, result.stdout, result.stderr


class TestLegacyCompatibility(unittest.TestCase):
    def test_golden_output(self):
        with open(FIXTURES / "expected_output.adoc", encoding="utf-8") as f:
            expected = f.read()
        rc, out, err = run_preprocess(
            input_path=FIXTURES / "input.adoc",
            legacy_list=(FIXTURES / "conditionals.lst").read_text())
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, expected)

    def test_json_equivalent_to_legacy(self):
        """A JSON config with the same values must produce the same output."""
        with open(FIXTURES / "expected_output.adoc", encoding="utf-8") as f:
            expected = f.read()
        rc, out, err = run_preprocess(
            input_path=FIXTURES / "input.adoc",
            config_json='{"properties": {"otherprops": ["azure", "aws", "onprem"]}}')
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, expected)

    def test_attribute_legacy_override(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\nPara.\nendif::[]\n",
            legacy_list="azure\n",
            extra_args=["--attribute", "platform"])
        self.assertEqual(rc, 0, err)
        self.assertIn('[role="platform:azure"]', out)


class TestJsonSemantics(unittest.TestCase):
    def test_translation(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::aws[]\nPara.\nendif::[]\n",
            config_json='{"properties": {"otherprops": '
                        '{"azure": null, "aws": {"value": "amazon-web-services"}}}}')
        self.assertEqual(rc, 0, err)
        self.assertIn('[role="otherprops:amazon-web-services"]', out)

    def test_multiple_properties(self):
        rc, out, err = run_preprocess(
            input_text=("ifdef::ocp[]\nProduct para.\nendif::[]\n\n"
                        "ifdef::admin[]\nAudience para.\nendif::[]\n"),
            config_json='{"properties": {"product": ["ocp"], '
                        '"audience": ["admin", "developer"]}}')
        self.assertEqual(rc, 0, err)
        self.assertIn('[role="product:ocp"]', out)
        self.assertIn('[role="audience:admin"]', out)

    def test_ifndef_per_property(self):
        rc, out, err = run_preprocess(
            input_text="ifndef::d[]\nPara.\nendif::[]\n",
            config_json='{"properties": {"otherprops": ["a", "b", "c"], '
                        '"platform": ["d", "e", "f"]}}')
        self.assertEqual(rc, 0, err)
        # only the platform property is complemented
        self.assertIn('[role="platform:e platform:f"]', out)

    def test_mixed_properties_fatal(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::a,d[]\nPara.\nendif::[]\n",
            config_json='{"properties": {"otherprops": ["a"], "platform": ["d"]}}')
        self.assertNotEqual(rc, 0)
        self.assertIn("several properties", err)

    def test_alias_dedupe_and_warning(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::k8s,openshift[]\nPara.\nendif::[]\n",
            config_json='{"properties": {"product": '
                        '{"k8s": {"value": "openshift"}, "openshift": null}}}')
        self.assertEqual(rc, 0, err)
        self.assertIn('[role="product:openshift"]', out)
        self.assertNotIn("product:openshift product:openshift", out)
        self.assertIn("map to value 'openshift'", err)

    def test_single_value_property_noop(self):
        rc, out, err = run_preprocess(
            input_text="ifndef::edge[]\nStays unconditional.\nendif::[]\n",
            config_json='{"properties": {"otherprops": ["azure", "aws"], '
                        '"platform": ["edge"]}}')
        self.assertEqual(rc, 0, err)
        # load-time warning about the single-value property
        self.assertIn("only one value", err)
        # markers removed, content untouched, no roles
        self.assertEqual(out, "Stays unconditional.\n")

    def test_unknown_value_left_unchanged(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::ghost[]\nPara.\nendif::[]\n",
            config_json='{"properties": {"otherprops": ["azure"]}}')
        self.assertEqual(rc, 0)
        self.assertIn("undefined value 'ghost'", err)
        self.assertIn("ifdef::ghost[]", out)


class TestInlineDirectiveWarning(unittest.TestCase):
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_inline_directive_warns_and_is_left_unchanged(self):
        rc, out, err = run_preprocess(
            input_text="This paragraph has ifdef::aws[](AWS content) and endif::[] mid-line.\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("inline conditional directive", err)
        # content is untouched (the directive is simply not recognized)
        self.assertIn("ifdef::aws[]", out)

    def test_directive_in_verbatim_block_no_warning(self):
        rc, out, err = run_preprocess(
            input_text=("----\n"
                        "Use ifdef::aws[] in your source.\n"
                        "----\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("inline conditional directive", err)

    def test_directive_in_line_comment_no_warning(self):
        rc, out, err = run_preprocess(
            input_text="// see the ifdef::aws[] usage above\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("inline conditional directive", err)

    def test_block_conditional_no_inline_warning(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::aws[]\nPara.\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("inline conditional directive", err)


class TestCliSelection(unittest.TestCase):
    INPUT = "ifdef::azure[]\nPara.\nendif::[]\n"

    def test_default_search_json_wins(self):
        rc, out, err = run_preprocess(
            input_text=self.INPUT,
            chdir_files={"conditionals.json":
                         '{"properties": {"otherprops": ["azure"]}}',
                         "conditionals.lst": "somethingelse\n"})
        self.assertEqual(rc, 0, err)
        self.assertIn('[role="otherprops:azure"]', out)

    def test_default_search_lst_fallback(self):
        rc, out, err = run_preprocess(
            input_text=self.INPUT,
            chdir_files={"conditionals.lst": "azure\n"})
        self.assertEqual(rc, 0, err)
        self.assertIn('[role="otherprops:azure"]', out)

    def test_no_config_fatal(self):
        rc, out, err = run_preprocess(input_text=self.INPUT)
        self.assertNotEqual(rc, 0)
        self.assertIn("no configuration found", err)

    def test_both_flags_fatal(self):
        rc, out, err = run_preprocess(
            input_text=self.INPUT,
            chdir_files={"my.json": '{"properties": {"otherprops": ["azure"]}}',
                         "my.lst": "azure\n"},
            extra_args=["--list", "my.lst", "--config", "my.json"])
        self.assertNotEqual(rc, 0)
        self.assertIn("both --list and --config", err)

    def test_list_pointing_at_json_fatal(self):
        rc, out, err = run_preprocess(
            input_text=self.INPUT,
            chdir_files={"oops.json": '{"properties": {"otherprops": ["azure"]}}'},
            extra_args=["--list", "oops.json"])
        self.assertNotEqual(rc, 0)
        self.assertIn("--config", err)

    def test_attribute_with_explicit_json_fatal(self):
        rc, out, err = run_preprocess(
            input_text=self.INPUT,
            config_json='{"properties": {"otherprops": ["azure"]}}',
            extra_args=["--attribute", "product"])
        self.assertNotEqual(rc, 0)
        self.assertIn("--attribute", err)

    def test_attribute_with_default_json_fatal(self):
        rc, out, err = run_preprocess(
            input_text=self.INPUT,
            chdir_files={"conditionals.json":
                         '{"properties": {"otherprops": ["azure"]}}'},
            extra_args=["--attribute", "product"])
        self.assertNotEqual(rc, 0)
        self.assertIn("--attribute", err)


if __name__ == "__main__":
    unittest.main()
