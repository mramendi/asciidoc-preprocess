"""Direct tests for regexes.parse_conditional - the bracket split of a
conditional directive line. Ground truth: asciidoctor's
ConditionalDirectiveRx ('\\[(.+)?\\]$'), verified by rendering."""

import unittest

from regexes import parse_conditional


class TestParseConditional(unittest.TestCase):

    def test_block_start(self):
        self.assertEqual(parse_conditional("ifdef::a[]"), ("ifdef", "a", "", ""))

    def test_endif(self):
        self.assertEqual(parse_conditional("endif::[]"), ("endif", "", "", ""))

    def test_ifeval(self):
        self.assertEqual(parse_conditional('ifeval::["{x}" == "y"]'),
                         ("ifeval", "", '"{x}" == "y"', ""))

    def test_single_line(self):
        self.assertEqual(parse_conditional("ifdef::a[Some text.]"),
                         ("ifdef", "a", "Some text.", ""))

    def test_content_runs_to_last_bracket(self):
        self.assertEqual(parse_conditional("ifdef::a[See link:u[docs].]"),
                         ("ifdef", "a", "See link:u[docs].", ""))

    def test_bracket_mid_line_when_line_ends_with_bracket(self):
        # verified: asciidoctor treats this as a single-line conditional
        # with the content 'something] tail ' (and hides the whole line
        # when the attribute is unset)
        self.assertEqual(parse_conditional("ifdef::a[something] tail ]"),
                         ("ifdef", "a", "something] tail ", ""))

    def test_trailing_content_split_at_first_bracket(self):
        # the line does not end with ']': not a directive for asciidoctor;
        # content to the first ']', the rest is trailing content
        self.assertEqual(parse_conditional("ifdef::a[] junk"),
                         ("ifdef", "a", "", " junk"))
        self.assertEqual(parse_conditional("ifdef::a[] junk [x] more"),
                         ("ifdef", "a", "", " junk [x] more"))

    def test_not_a_conditional(self):
        self.assertIsNone(parse_conditional("ifdef::a"))
        self.assertIsNone(parse_conditional("ifdef::a[no closing bracket"))
        self.assertIsNone(parse_conditional("Text ifdef::a[] more"))
        self.assertIsNone(parse_conditional("include::a.adoc[]"))


if __name__ == "__main__":
    unittest.main()
