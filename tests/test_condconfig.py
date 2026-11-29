"""Unit tests for condconfig: loading, validation, and expression resolution."""

import logging
import os
import tempfile
import unittest
from pathlib import Path

from condconfig import (ConditionalsConfig, ConfigError, UnknownAttributeError,
                        MixedPropertiesError, EmptyComplementError, load_legacy,
                        load_json, load_from_args,
                        DEFAULT_JSON_CONFIG, DEFAULT_LEGACY_LIST)

import condconfig


# temp files created by write_temp, deleted once after all tests
# (mkstemp files are never cleaned up by themselves)
_temp_files: list = []


def write_temp(content: str, suffix: str = "") -> str:
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(content)
    _temp_files.append(path)
    return path


def tearDownModule():
    for path in _temp_files:
        try:
            os.unlink(path)
        except OSError:
            pass


class TestLegacyLoad(unittest.TestCase):
    def test_identity(self):
        path = write_temp("azure\naws\n\n onprem \n")
        config = load_legacy(path)
        self.assertTrue(config.is_legacy)
        self.assertEqual(config.properties,
                         {"otherprops": {"azure": "azure", "aws": "aws", "onprem": "onprem"}})

    def test_attribute_override(self):
        path = write_temp("a\nb\n")
        config = load_legacy(path, "platform")
        self.assertEqual(list(config.properties), ["platform"])

    def test_json_content_hint(self):
        path = write_temp('{"properties": {}}')
        with self.assertRaises(ConfigError) as cm:
            load_legacy(path)
        self.assertIn("--config", str(cm.exception))

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            load_legacy("/nonexistent/file.lst")


class TestJsonLoad(unittest.TestCase):
    def test_object_and_array_shorthand(self):
        path = write_temp('''{
            "properties": {
                "otherprops": {"rhel": null, "beta": {"value": "beta-feature"}},
                "product": ["openshift", "kubernetes"]
            }
        }''')
        config = load_json(path)
        self.assertFalse(config.is_legacy)
        self.assertEqual(config.properties["otherprops"],
                         {"rhel": "rhel", "beta": "beta-feature"})
        self.assertEqual(config.properties["product"],
                         {"openshift": "openshift", "kubernetes": "kubernetes"})

    def test_empty_value_object_is_identity(self):
        path = write_temp('{"properties": {"otherprops": {"a": {}}}}')
        config = load_json(path)
        self.assertEqual(config.properties["otherprops"], {"a": "a"})

    def test_missing_properties_key(self):
        path = write_temp('{"default_property": "otherprops"}')
        with self.assertRaises(ConfigError):
            load_json(path)

    def test_invalid_json(self):
        path = write_temp('{not json')
        with self.assertRaises(ConfigError):
            load_json(path)

    def test_bad_attribute_mapping(self):
        path = write_temp('{"properties": {"otherprops": {"a": "b"}}}')
        with self.assertRaises(ConfigError):
            load_json(path)

    def test_bad_property_spec(self):
        path = write_temp('{"properties": {"otherprops": 42}}')
        with self.assertRaises(ConfigError):
            load_json(path)

    def test_default_property_not_configured_warns(self):
        path = write_temp('{"default_property": "ghost", "properties": {"otherprops": ["a"]}}')
        with self.assertLogs("condconfig", level="WARNING") as logs:
            load_json(path)
        self.assertTrue(any("ghost" in msg for msg in logs.output))


class TestValidation(unittest.TestCase):
    def test_attribute_in_two_properties_is_error(self):
        with self.assertRaises(ConfigError) as cm:
            ConditionalsConfig({"otherprops": {"a": "a"},
                                "product": {"a": "a"}}, "json")
        self.assertIn("'a'", str(cm.exception))

    def test_alias_within_property_warns(self):
        with self.assertLogs("condconfig", level="WARNING") as logs:
            config = ConditionalsConfig(
                {"product": {"k8s": "openshift", "openshift": "openshift"}}, "json")
        self.assertTrue(any("map to value 'openshift'" in msg for msg in logs.output))
        # still usable
        self.assertEqual(config.resolve_expression("ifdef", ["k8s"]), [("product", "openshift")])

    def test_single_value_property_warns(self):
        with self.assertLogs("condconfig", level="WARNING") as logs:
            ConditionalsConfig({"platform": {"edge": "edge"}}, "json")
        self.assertTrue(any("only one value" in msg for msg in logs.output))


class TestResolution(unittest.TestCase):
    def setUp(self):
        # config order matters for output order
        self.config = ConditionalsConfig(
            {"otherprops": {"azure": "azure", "aws": "aws", "onprem": "onprem"},
             "platform": {"d": "d", "e": "e", "f": "f"}}, "json")

    def test_ifdef_identity_order(self):
        # output follows config order, not expression order
        self.assertEqual(self.config.resolve_expression("ifdef", ["onprem", "azure"]),
                         [("otherprops", "azure"), ("otherprops", "onprem")])

    def test_ifdef_translation(self):
        config = ConditionalsConfig(
            {"product": {"k8s": "kubernetes", "ocp": "ocp"}}, "json")
        self.assertEqual(config.resolve_expression("ifdef", ["k8s"]),
                         [("product", "kubernetes")])

    def test_ifndef_per_property(self):
        # complement stays within the property of the named attribute
        self.assertEqual(self.config.resolve_expression("ifndef", ["d"]),
                         [("platform", "e"), ("platform", "f")])
        self.assertEqual(self.config.resolve_expression("ifndef", ["azure"]),
                         [("otherprops", "aws"), ("otherprops", "onprem")])

    def test_ifndef_multiple_named(self):
        self.assertEqual(self.config.resolve_expression("ifndef", ["d", "e"]),
                         [("platform", "f")])

    def test_ifndef_single_value_empty(self):
        # an ifndef excluding every value of its property cannot be
        # represented as roles (DITA filtering includes by default and
        # needs a value to exclude) - rejected here, handled as
        # UNSUPPORTED by the callers
        config = ConditionalsConfig({"platform": {"edge": "edge"}}, "json")
        with self.assertRaises(EmptyComplementError):
            config.resolve_expression("ifndef", ["edge"])

    def test_unknown_attribute(self):
        with self.assertRaises(UnknownAttributeError):
            self.config.resolve_expression("ifdef", ["nope"])

    def test_mixed_properties(self):
        with self.assertRaises(MixedPropertiesError) as cm:
            self.config.resolve_expression("ifdef", ["azure", "d"])
        self.assertEqual(cm.exception.properties, ["otherprops", "platform"])

    def test_alias_dedupe(self):
        config = ConditionalsConfig(
            {"product": {"k8s": "openshift", "openshift": "openshift", "ocp": "ocp"}}, "json")
        self.assertEqual(config.resolve_expression("ifdef", ["openshift", "k8s"]),
                         [("product", "openshift")])
        # complement dedupes as well
        self.assertEqual(config.resolve_expression("ifndef", ["ocp"]),
                         [("product", "openshift")])


class TestLoadFromArgs(unittest.TestCase):
    def test_both_flags_fatal(self):
        with self.assertRaises(ConfigError) as cm:
            load_from_args("a.lst", "b.json", None)
        self.assertIn("both", str(cm.exception))

    def test_attribute_with_config_fatal(self):
        path = write_temp('{"properties": {"otherprops": ["a"]}}')
        with self.assertRaises(ConfigError) as cm:
            load_from_args(None, path, "product")
        self.assertIn("--attribute", str(cm.exception))

    def test_default_search_json_wins(self):
        json_path = write_temp('{"properties": {"otherprops": ["a"]}}')
        lst_path = write_temp("x\ny\n")
        with tempfile.TemporaryDirectory() as tmp:
            old_json, old_lst = DEFAULT_JSON_CONFIG, DEFAULT_LEGACY_LIST
            os.symlink(json_path, os.path.join(tmp, DEFAULT_JSON_CONFIG))
            os.symlink(lst_path, os.path.join(tmp, DEFAULT_LEGACY_LIST))
            old_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                # --attribute with default-found JSON is also fatal
                with self.assertRaises(ConfigError):
                    load_from_args(None, None, "product")
                config = load_from_args(None, None, None)
                self.assertEqual(config.source_format, "json")
            finally:
                os.chdir(old_cwd)

    def test_default_search_lst_fallback(self):
        lst_path = write_temp("x\ny\n")
        with tempfile.TemporaryDirectory() as tmp:
            os.symlink(lst_path, os.path.join(tmp, DEFAULT_LEGACY_LIST))
            old_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                config = load_from_args(None, None, "platform")
                self.assertEqual(config.source_format, "legacy")
                self.assertEqual(list(config.properties), ["platform"])
            finally:
                os.chdir(old_cwd)

    def test_no_config_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                with self.assertRaises(ConfigError) as cm:
                    load_from_args(None, None, None)
                self.assertIn(DEFAULT_JSON_CONFIG, str(cm.exception))
                self.assertIn(DEFAULT_LEGACY_LIST, str(cm.exception))
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
