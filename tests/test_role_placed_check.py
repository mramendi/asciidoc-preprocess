"""In-process tests for the "no role placed" safety net in
process_conditionals (the _role_placed flag raised by dotroles/plainroles).

With correct classification this check should never fire, so the failing
case cannot be reached end-to-end: it is forced by injecting a
conditional into the map that classification would have rejected."""

import unittest

from condlogger import CondLogger
from condmap import ConditionalsMap, Conditional, ConditionalType
from lineparser import Parsed
from preprocess_conditionals import process_conditionals


def build(text):
    cond_logger = CondLogger("test.adoc", False)
    parsed = Parsed(text.splitlines(keepends=True), cond_logger)
    cond_map = ConditionalsMap(parsed, None, cond_logger, lint=True)
    return parsed, cond_map, cond_logger


def bug_entries(cond_logger):
    return [e for e in cond_logger.get_entries() if e["severity"] == "BUG"]


class TestRolePlacedCheck(unittest.TestCase):

    def test_no_role_placed_logs_bug(self):
        # an attribute-only body is rejected by classification (no
        # conditional in the map); inject it as BLOCKS, which processing
        # handles without placing any role
        parsed, cond_map, cond_logger = build("ifdef::a[]\n:x: y\nendif::[]\n")
        self.assertEqual(cond_map.conditionals, [])
        cond_map.conditionals.append(Conditional(
            type=ConditionalType.BLOCKS, start_id=1, end_id=3,
            values=[("otherprops", "a")],
            first_content_id=2, last_content_id=2))
        process_conditionals(parsed, cond_map)
        bugs = bug_entries(cond_logger)
        self.assertEqual(len(bugs), 1)
        self.assertEqual((bugs[0]["start_line"], bugs[0]["end_line"]), (1, 3))
        self.assertIn("no role was placed", bugs[0]["message"])

    def test_role_placed_no_bug(self):
        # the same injection over a real paragraph places a role: no BUG
        parsed, cond_map, cond_logger = build("ifdef::a[]\nSome para.\nendif::[]\n")
        cond_map.conditionals[:] = [Conditional(
            type=ConditionalType.BLOCKS, start_id=1, end_id=3,
            values=[("otherprops", "a")],
            first_content_id=2, last_content_id=2)]
        process_conditionals(parsed, cond_map)
        self.assertEqual(bug_entries(cond_logger), [])

    def test_flag_lowered_per_conditional(self):
        # a role placed for an earlier conditional must not mask a later
        # conditional that placed none
        parsed, cond_map, cond_logger = build(
            "ifdef::a[]\nSome para.\nendif::[]\n\nifdef::a[]\n:x: y\nendif::[]\n")
        values = [("otherprops", "a")]
        cond_map.conditionals[:] = [
            Conditional(type=ConditionalType.BLOCKS, start_id=1, end_id=3,
                        values=values, first_content_id=2, last_content_id=2),
            Conditional(type=ConditionalType.BLOCKS, start_id=5, end_id=7,
                        values=values, first_content_id=6, last_content_id=6)]
        process_conditionals(parsed, cond_map)
        bugs = bug_entries(cond_logger)
        self.assertEqual(len(bugs), 1)
        self.assertEqual(bugs[0]["start_line"], 5)

    def test_empty_role_set_rejected(self):
        # an empty role set can no longer occur: an ifndef excluding every
        # value of its property is rejected as UNSUPPORTED at
        # classification. If one ever reaches processing anyway, fail
        # loudly instead of emitting '[]#' junk or dropping the markers
        parsed, cond_map, cond_logger = build("ifdef::a[]\nSome para.\nendif::[]\n")
        cond_map.conditionals[:] = [Conditional(
            type=ConditionalType.BLOCKS, start_id=1, end_id=3, values=[],
            first_content_id=2, last_content_id=2)]
        with self.assertRaises(RuntimeError):
            process_conditionals(parsed, cond_map)


if __name__ == "__main__":
    unittest.main()
