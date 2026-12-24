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

    def test_single_value_property_ifndef_unsupported(self):
        # ifndef on the only value of a property cannot be represented as
        # roles (DITA filtering includes by default and needs a value to
        # exclude): UNSUPPORTED and left unchanged - NOT silently dropped,
        # because the author expects the ifndef to work. The fix is in the
        # configuration: give the property another value.
        rc, out, err = run_preprocess(
            input_text="ifndef::edge[]\nStays unconditional.\nendif::[]\n",
            config_json='{"properties": {"otherprops": ["azure", "aws"], '
                        '"platform": ["edge"]}}')
        self.assertEqual(rc, 0, err)
        # load-time warning about the single-value property
        self.assertIn("only one value", err)
        self.assertIn("UNSUPPORTED:1:ifndef expression edge excludes every value "
                      "of property 'platform'", err)
        # entirely unchanged, markers included
        self.assertEqual(out, "ifndef::edge[]\nStays unconditional.\nendif::[]\n")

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


class TestSingleLineConditionals(unittest.TestCase):
    CONFIG = ('{"properties": {'
              '"otherprops": ["azure", "aws"], '
              '"product": {"k8s": {"value": "openshift"}, "openshift": null}, '
              '"audience": ["admin", "developer"], '
              '"platform": ["edge"]}}')

    def test_ifdef(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[Only on Azure.]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.otherprops:azure]#Only on Azure.#\n")

    # a space just inside either '#' of a constrained span makes
    # asciidoctor render the whole markup literally (verified), so the
    # edge spaces of bracket content are stripped before wrapping.
    # All-space content never reaches this branch (it is classified as
    # an endif-less block conditional with a FORMAT warning), so the
    # strip cannot empty the content.

    def test_trailing_space_in_bracket_content(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[Some text ]\nnext line\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.otherprops:azure]#Some text#\nnext line\n")

    def test_leading_space_in_bracket_content(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[ Some text]\nnext line\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.otherprops:azure]#Some text#\nnext line\n")

    def test_ifdef_with_translation(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::k8s[Only with Kubernetes.]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.product:openshift]#Only with Kubernetes.#\n")

    def test_ifndef_complement(self):
        rc, out, err = run_preprocess(
            input_text="ifndef::admin[Not for admins.]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.audience:developer]#Not for admins.#\n")

    def test_ifndef_empty_complement_left_unchanged(self):
        # single-value property: the ifndef cannot be represented as roles,
        # so the directive is UNSUPPORTED and left entirely unchanged
        # (it used to be silently rewritten to bare content)
        rc, out, err = run_preprocess(
            input_text="ifndef::edge[Not edge-specific.]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:1:ifndef expression edge excludes every value "
                      "of property 'platform'", err)
        self.assertEqual(out, "ifndef::edge[Not edge-specific.]\n")

    def test_unknown_attribute_left_unchanged(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::ghost[Unknown attr.]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("undefined value 'ghost'", err)
        self.assertEqual(out, "ifdef::ghost[Unknown attr.]\n")

    def test_mid_line_single_line_warned_not_processed(self):
        # asciidoctor also does not process this form - matches its behavior
        rc, out, err = run_preprocess(
            input_text="Text ifdef::azure[inline content] more text.\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("inline conditional directive", err)
        self.assertEqual(out, "Text ifdef::azure[inline content] more text.\n")

    def assert_left_unchanged(self, text, reason):
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, text)
        self.assertIn("UNSUPPORTED", err)
        self.assertIn("Single-line conditional "+reason+" - left unchanged", err)

    # block-level content: the inline span would destroy the syntax
    # (verified against asciidoctor: each wrapped form renders as literal
    # text or merges into the surrounding paragraph/list item), so the
    # conditional is unsupported and left unchanged

    def test_attribute_entry_left_unchanged(self):
        self.assert_left_unchanged("ifdef::azure[:product-title: Azure]\n",
                                   "contains an attribute entry")

    def test_list_item_left_unchanged(self):
        self.assert_left_unchanged("* one\nifdef::azure[* two]\n",
                                   "contains a list item")

    def test_section_header_left_unchanged(self):
        self.assert_left_unchanged("ifdef::azure[== Section]\n",
                                   "contains a section header")

    def test_delimiter_left_unchanged(self):
        self.assert_left_unchanged("ifdef::azure[----]\n",
                                   "contains a block delimiter")

    def test_line_comment_left_unchanged(self):
        self.assert_left_unchanged("ifdef::azure[// comment]\n",
                                   "contains a line comment")

    def test_three_slash_content_not_a_comment(self):
        # '///y' is paragraph text, not a line comment: the parser's own
        # rule is '//' followed by a NON-SLASH character (pinned at line
        # level by test_three_slash_line_is_content), and asciidoctor
        # renders ifdef::a[///y] as the text '///y' (verified). The check
        # here used bare startswith('//') and falsely rejected it
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[///y]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.otherprops:azure]#///y#\nafter\n")

    def test_list_continuation_left_unchanged(self):
        self.assert_left_unchanged("* item\nifdef::azure[+]\npara\n",
                                   "contains a list continuation")

    def test_block_title_left_unchanged(self):
        self.assert_left_unchanged("ifdef::azure[.Title]\n",
                                   "contains a block title")

    def test_block_macro_left_unchanged(self):
        self.assert_left_unchanged("ifdef::azure[image::a.png[]]\n",
                                   "contains a block macro or directive")

    def test_in_supported_table_left_unchanged(self):
        # any table, supported or not (unsupported tables are rejected
        # earlier, with the verbatim blocks)
        self.assert_left_unchanged('[cols="2"]\n|===\n|a\nifdef::azure[more text]\n|===\n',
                                   "inside a table")

    def test_leading_dots_text_still_wrapped(self):
        # '...' is not a block title: plain text is still wrapped
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[...and so on]\n", config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.otherprops:azure]#...and so on#\n")
        self.assertNotIn("UNSUPPORTED", err)

    def test_brackets_inside_content_kept(self):
        # asciidoctor: the content runs to the LAST ']' (the line ends with
        # it); this used to be truncated at the first ']' with a false
        # "trailing content" FORMAT warning
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[See link:https://example.com[the docs].]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "[.otherprops:azure]#See link:https://example.com[the docs].#\n")
        self.assertNotIn("FORMAT", err)

    def test_block_attributes_left_unchanged(self):
        # needs the full bracket content: '[source,bash]' used to arrive
        # as '[source,bash' and was wrapped into broken markup
        self.assert_left_unchanged("ifdef::azure[[source,bash]]\n----\ncode\n----\n",
                                   "contains block attributes")

    def test_include_left_unchanged_no_format_warning(self):
        text = "ifdef::azure[include::other.adoc[]]\n"
        self.assert_left_unchanged(text, "contains a block macro or directive")
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertNotIn("FORMAT", err)

    def test_block_syntax_reported_in_lint(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[:product-title: Azure]\n",
            config_json=self.CONFIG, extra_args=["--lint"])
        self.assertIn("UNSUPPORTED:1:Single-line conditional contains an attribute entry", out)
        self.assertNotIn("DISCOURAGED", out)


class TestTrailingContentWarning(unittest.TestCase):
    CONFIG = '{"properties": {"otherprops": ["azure"]}}'

    BROKEN = ("FORMAT:1:line starts with a conditional directive that asciidoctor "
              "does not recognize (trailing content or no closing bracket) - "
              "left unchanged as text")

    def test_trailing_content_warns_not_processed(self):
        # PINNED DESIGN DECISION, do not fix: matches asciidoctor, for which
        # a directive line not ending with ']' is not a directive at all
        # (verified: shown as plain text, its endif reported as unmatched).
        # Warn and leave everything unchanged. (Replaces the earlier
        # decision to warn and process it as a conditional anyway.)
        text = "ifdef::azure[] some trailing junk\nPara.\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(out, text)
        self.assertIn(self.BROKEN, err)
        self.assertIn("UNSUPPORTED:3:endif encountered with no pair", err)
        self.assertNotIn("inline conditional directive", err)

    def test_no_closing_bracket_warns_not_processed(self):
        # same rule; this used to get only the misleading "inline
        # conditional directive (not at line start)" warning
        text = "ifdef::azure[no closing bracket\nPara.\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(out, text)
        self.assertIn(self.BROKEN, err)
        self.assertNotIn("inline conditional directive", err)

    def test_trailing_content_on_endif(self):
        # the endif is not a directive either, so the ifdef has no endif
        text = "ifdef::azure[]\nPara.\nendif::[] junk\n"
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(out, text)
        self.assertIn("FORMAT:3:line starts with a conditional directive", err)

    def test_trailing_whitespace_is_not_trailing_content(self):
        # asciidoctor tolerates trailing whitespace after the bracket
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]   \nPara.\nendif::[]\n", config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '[role="otherprops:azure"]\nPara.\n')
        self.assertNotIn("FORMAT", err)

    def test_clean_directive_no_warning(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\nPara.\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("trailing content", err)


class TestLintMode(unittest.TestCase):
    CONFIG = ('{"properties": {'
              '"otherprops": ["azure", "aws"], '
              '"product": {"k8s": {"value": "openshift"}, "openshift": null}, '
              '"audience": ["admin", "developer"]}}')

    def test_lint_with_config_reports_value_issues(self):
        rc, out, err = run_preprocess(
            input_text=("ifdef::k8s,admin[]\nMixed.\nendif::[]\n\n"
                        "ifdef::ghost[]\nUnknown.\nendif::[]\n"),
            config_json=self.CONFIG,
            extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("FATAL:1:ifdef/ifndef expression k8s,admin mixes attributes", out)
        self.assertIn("audience, product", out)
        self.assertIn("UNSUPPORTED:5:ifdef/ifndef expression ghost uses undefined value 'ghost'", out)

    def test_lint_without_config_is_structural_only(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::ghost[]\nUnknown.\nendif::[]\n",
            extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Lint mode", out)
        self.assertNotIn("undefined value", out)

    def test_lint_reports_discouraged_single_line(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[Single line.]\n",
            config_json=self.CONFIG,
            extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("DISCOURAGED:1:Single-line conditional", out)

    def test_lint_reports_inline_and_trailing(self):
        rc, out, err = run_preprocess(
            input_text=("Text ifdef::azure[inline] more.\n\n"
                        "ifdef::azure[] trailing\nPara.\nendif::[]\n"),
            config_json=self.CONFIG,
            extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:1:inline conditional directive (not at line start)", out)
        self.assertIn("FORMAT:3:line starts with a conditional directive that asciidoctor "
                      "does not recognize", out)
        # the directive at line start must not ALSO be reported as inline
        self.assertNotIn("UNSUPPORTED:3:inline conditional directive", out)


class TestPartialClassification(unittest.TestCase):
    """Regression tests for the paragraph-start PARTIAL check
       (start_line vs first_line parameter confusion)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_multi_paragraph_span_not_partial(self):
        # a conditional spanning two paragraphs must NOT be classified
        # PARTIAL: an inline role cannot cross a paragraph boundary
        input_text = ("ifdef::azure[]\npara one\n\n"
                      "para two is longer\nendif::[]\nthan it looks\n")
        rc, out, err = run_preprocess(
            input_text=input_text,
            config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        # left unchanged
        self.assertIn("ifdef::azure[]", out)
        self.assertNotIn("]#", out)
        # the diagnostic is reported on stderr in processing mode
        self.assertIn("ends mid-paragraph", err)
        # and in the lint channel
        rc, out, err = run_preprocess(
            input_text=input_text,
            config_json=self.CONFIG,
            extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("ends mid-paragraph", out)

    def test_same_paragraph_start_partial(self):
        # conditional starting at paragraph start, ending mid-paragraph:
        # a genuine PARTIAL - must keep working after the fix
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\npart of para\nendif::[]\n"
                        "continuation of same para\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[.otherprops:azure]#part of para#\n"
                         "continuation of same para\n")

    def test_mid_paragraph_partial_unchanged(self):
        # conditional starting mid-paragraph (PARAGRAPH/NORMAL on both
        # sides) was never affected by the bug - must stay PARTIAL
        rc, out, err = run_preprocess(
            input_text=("text before\nifdef::azure[]\nmid text\nendif::[]\n"
                        "text after\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "text before\n[.otherprops:azure]#mid text#\ntext after\n")

    # the boundary checks read the state of the last CONTENT line, seeing
    # through trailing line comments and attribute entries (asciidoctor
    # treats them as transparent: a paragraph merges across them, verified
    # by rendering). Reading the raw last line classified these as BLOCKS,
    # and the whole-paragraph role then covered unconditional lines after
    # the endif.

    # a conditional wrapping only a + joiner used to classify as PARTIAL,
    # wrapping the joiner in a span - but a span-wrapped + is no longer a
    # joiner, so the continuation broke in every build and a literal '+'
    # showed up in the text (verified by rendering). It is now UNSUPPORTED
    # and left unchanged: the joiner is plumbing, so it can only be
    # conditioned together with the content it attaches.

    def test_conditional_wrapping_only_joiner(self):
        rc, out, err = run_preprocess(
            input_text="* item\nifdef::azure[]\n+\nendif::[]\nJoined para\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:2-4:Conditional wraps a list continuation joiner (+)", err)
        self.assertEqual(out,
                         "* item\nifdef::azure[]\n+\nendif::[]\nJoined para\n")

    def test_conditional_wrapping_only_joiner_before_block(self):
        # same rejection when the joiner attaches a delimited block
        rc, out, err = run_preprocess(
            input_text="* item\nifdef::azure[]\n+\nendif::[]\n----\ncode\n----\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:2-4:Conditional wraps a list continuation joiner (+)", err)
        self.assertEqual(out,
                         "* item\nifdef::azure[]\n+\nendif::[]\n----\ncode\n----\n")

    def test_trailing_comment_before_endif_partial(self):
        # same expectation as the no-comment case: a span on the
        # conditional's text only
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\nPara line 1\n// note\nendif::[]\n"
                        "para line 2 unconditional\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[.otherprops:azure]#Para line 1#\n"
                         "// note\n"
                         "para line 2 unconditional\n")

    def test_trailing_attribute_entry_before_endif_partial(self):
        # an attribute entry is transparent to paragraphs just like a line
        # comment (asciidoctor-verified)
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\nPara line 1\n:attr: val\nendif::[]\n"
                        "para line 2 unconditional\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[.otherprops:azure]#Para line 1#\n"
                         ":attr: val\n"
                         "para line 2 unconditional\n")

    def test_trailing_comment_list_item_partial(self):
        # list-item flavor: with the comment seen through, this classifies
        # as PART_START_LIST_ITEM (same as the no-comment case) and the
        # closing '#' lands on the content line, not on the comment
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\n. Do A\n// note\nendif::[]\n"
                        "Continued text of the step\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:azure]#Do A#\n"
                         "// note\n"
                         "Continued text of the step\n")

    # a blank line or a comment BLOCK stops the boundary walk (both
    # genuinely end a paragraph, asciidoctor-verified), so these stay
    # clean BLOCKS boundaries with the role line above the block:

    def test_trailing_comment_then_blank_stays_blocks(self):
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\nPara line 1\n// note\n\nendif::[]\n"
                        "\nPara 2 separate\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n'
                         "Para line 1\n"
                         "// note\n"
                         "\n"
                         "\n"
                         "Para 2 separate\n")

    def test_trailing_comment_block_stays_blocks(self):
        # a //// comment block breaks the paragraph (verified: two <p> in
        # asciidoctor output), so the boundary is clean
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\nPara line 1\n////\nhidden\n////\n"
                        "endif::[]\nPara 2 separate\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n'
                         "Para line 1\n"
                         "////\n"
                         "hidden\n"
                         "////\n"
                         "Para 2 separate\n")

    def test_blank_before_endif_stays_blocks(self):
        # pins that the boundary walk does NOT skip blank lines: a blank
        # before the endif ends the item's text, so this is a clean BLOCKS
        # boundary, not a SINGLE_LIST_ITEM/PART_START
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\n. Do A\n\nendif::[]\n"
                        "Continued text of the step\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n'
                         ". Do A\n"
                         "\n"
                         "Continued text of the step\n")


class TestFirstLineConditional(unittest.TestCase):
    """Regression test: conditional on the very first line of a document
       used to crash the group detection (None previous_line deref)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_conditional_on_first_line_no_crash(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n* item one\nendif::[]\ncontinuation\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # partial start of list item, no group possible before it
        self.assertEqual(out,
                         "* [.otherprops:azure]#item one#\ncontinuation\n")

    def test_group_detection_still_works_after_first_line(self):
        # sanity: adjacent conditionals over list items with a shared
        # continuation still form a group when not on the first line
        rc, out, err = run_preprocess(
            input_text=("Intro paragraph.\n\n"
                        "ifdef::azure[]\n* azure step\nendif::[]\n"
                        "ifdef::aws[]\n* aws step\nendif::[]\n"
                        "+\ncommon continuation\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "Intro paragraph.\n\n"
                         "* [.otherprops:azure]#azure step#\n"
                         "[.otherprops:aws]#aws step#\n"
                         "+\ncommon continuation\n")


class TestBlockWalkEOF(unittest.TestCase):
    """Regression test: the BLOCKS-walk EOF error path referenced
       cond.id (nonexistent attribute), raising AttributeError and
       masking the real diagnostic. Reached by crafting a conditional
       whose delimited-block jump skips past its own endif line."""

    def test_eof_error_message_uses_start_id(self):
        from lineparser import Parsed
        from condlogger import CondLogger
        from condmap import ConditionalsMap, Conditional, ConditionalType
        import preprocess_conditionals as pc

        cond_logger = CondLogger("test", False)
        lines = ["ifdef::azure[]", "====", "content",
                 "endif::[]", "====", "trailing"]
        parsed = Parsed(lines, cond_logger)
        cond_map = ConditionalsMap(parsed, None, cond_logger)
        # bypass classification: a BLOCKS conditional whose end (the
        # endif at id 4) sits inside a block the walk jumps over (2-5)
        cond_map.conditionals = [Conditional(
            type=ConditionalType.BLOCKS,
            start_id=1, end_id=4,
            values=[("otherprops", "azure")],
            first_content_id=2, last_content_id=3)]
        with self.assertRaises(RuntimeError) as cm:
            pc.process_conditionals(parsed, cond_map)
        # the message must name the start line - previously this raised
        # AttributeError: 'Conditional' object has no attribute 'id'
        self.assertIn("from line 1", str(cm.exception))


class TestContentLineResolution(unittest.TestCase):
    """Regression tests for classification/processing line disagreement:
       role markup must land on the content lines resolved during
       classification, and leading block prefixes route to the BLOCKS walk
       (or stay unsupported), not to the direct-manipulation branches"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_leading_block_prefix_left_unsupported(self):
        # '[.bt]' inside the conditional, conditional ending mid-paragraph:
        # was misclassified PARTIAL and the prefix line was corrupted
        # ('[.otherprops:azure]#[.bt]'); now conservatively unsupported
        input_text = "text\nifdef::azure[]\n[.bt]\nmore text\nendif::[]\neven more\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(out, input_text) # left unchanged

    def test_leading_comment_roles_on_content(self):
        # comments are transparent: roles go on the content line, not the
        # comment line (previously the roles landed on the comment)
        rc, out, err = run_preprocess(
            input_text="text\nifdef::azure[]\n// note\nmore text\nendif::[]\neven more\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "text\n// note\n[.otherprops:azure]#more text#\neven more\n")

    def test_prefix_before_complete_list_role_merged(self):
        # block attributes inside the conditional, whole list conditioned:
        # the BLOCKS walk merges the role into the attributes line
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n[.prefix]\n* item text\nendif::[]\n\nafter para\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[.prefix,role="otherprops:azure"]\n* item text\n\nafter para\n')

    def test_prefix_before_partial_list_item_no_crash(self):
        # list item continues past the endif: previously a RuntimeError
        # (no marker on the prefix line); now the walk merges the role into
        # the prefix line and slugs the item. NOTE: the merged block role
        # also covers the item continuation outside the conditional -
        # a known imperfection to revisit, pinned here as current behavior
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\n[.prefix]\n* item text\nmore of item\n"
                        "endif::[]\nafter\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn('[.prefix,role="otherprops:azure"]', out)
        self.assertIn("* [.otherprops:azure]#{empty}# item text", out)

    def test_trailing_blank_no_stray_hash(self):
        # a blank line before endif must not receive the closing '#'
        rc, out, err = run_preprocess(
            input_text="text before\nifdef::azure[]\nmore text\n\nendif::[]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "text before\n[.otherprops:azure]#more text#\n\nafter\n")

    def test_title_inside_block_conditional(self):
        # pins BLOCKS-walk behavior: the role line goes above the title
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n.Some title\n----\ncontent\n----\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n.Some title\n----\ncontent\n----\n')


class TestProcessingModeDiagnostics(unittest.TestCase):
    """Processing mode must not silently discard lint entries: they are
       flushed to stderr (without DISCOURAGED, which is lint-only)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_unsupported_reported_on_stderr(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\npara one\n\npara two\nendif::[]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("UNSUPPORTED", err)
        self.assertIn("ends mid-paragraph", err)

    def test_discouraged_not_on_stderr_in_processing_mode(self):
        # a genuine PARTIAL is DISCOURAGED - supported, so processing mode
        # stays quiet about it; lint mode reports it
        input_text = "text\nifdef::azure[]\nmid text\nendif::[]\nafter\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("DISCOURAGED", err)
        self.assertNotIn("part of a paragraph", err)
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG,
                                      extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("DISCOURAGED", out)

    def test_stdout_clean_of_diagnostics_in_processing_mode(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\npara one\n\npara two\nendif::[]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        # the document (left unchanged here) is the only stdout content
        self.assertNotIn("UNSUPPORTED", out)
        self.assertNotIn("WARNING", out)


class TestEmptyExpression(unittest.TestCase):
    """Regression test: an expression with no attribute names (ifdef::, [])
       used to raise ConfigError and abort the entire run; it must be
       reported and skipped per-conditional, in both modes"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_processing_mode_skips_and_continues(self):
        rc, out, err = run_preprocess(
            input_text=("ifdef::, []\nbad conditional\nendif::[]\n\n"
                        "ifdef::azure[]\ngood conditional\nendif::[]\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # the bad conditional is left unchanged and reported
        self.assertIn("ifdef::, []", out)
        self.assertIn("no attribute names", err)
        self.assertIn("UNSUPPORTED", err)
        # the rest of the file is still processed
        self.assertIn('[role="otherprops:azure"]', out)

    def test_lint_mode_reports_and_continues(self):
        rc, out, err = run_preprocess(
            input_text=("ifdef::, []\nbad conditional\nendif::[]\n\n"
                        "ifdef::azure[]\ngood conditional\nendif::[]\n"),
            config_json=self.CONFIG,
            extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:1:ifdef/ifndef expression ', ' contains no attribute names", out)


class TestTableConditioning(unittest.TestCase):
    """Regression tests for conditional handling inside PSV tables"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_blank_line_before_first_row(self):
        # a blank line between the ifdef and the first conditioned row is
        # legal table content; has_content_before must be read from the
        # first NON-BLANK line's state, not the (blank) first line's
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\n| a | b |\n| c | d |\n\n"
                        "ifdef::azure[]\n\n| e | f |\n| g | h |\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # one slug per ROW START (verified against asciidoctor): the
        # trailing '|' of '| e | f |' starts row (,g), and 'h' starts the
        # next row. (This expectation used to put one slug at the first
        # separator of each line - 'g', a second cell - pinning the bug.)
        self.assertEqual(out,
                         "[cols=2]\n|===\n| a | b |\n| c | d |\n\n\n"
                         "|[.otherprops:azure]#{empty}#  e | f |[.otherprops:azure]#{empty}#\n"
                         "| g |[.otherprops:azure]#{empty}#  h |\n|===\n")

    def test_cols_multiplier_whole_row(self):
        # cols="2*a" is 2 columns (asciidoctor ColumnSpecRx: repeat 2 with a
        # style letter; verified by rendering). It used to count 1, making
        # every cell its own row, so the conditional got one slug per line
        # instead of one at the row start.
        rc, out, err = run_preprocess(
            input_text=('[cols="2*a"]\n|===\n|a\n|b\nifdef::azure[]\n|c\n|d\n'
                        'endif::[]\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="2*a"]\n|===\n|a\n|b\n'
                         '|[.otherprops:azure]#{empty}# c\n|d\n|===\n')

    def test_cols_all_invalid_infers_from_first_row(self):
        # cols="?" has no valid record, so asciidoctor infers the count from
        # the first row (verified by rendering: 2 columns). It used to count
        # 1, which would cut the conditional mid-row and reject it.
        rc, out, err = run_preprocess(
            input_text=('[cols="?"]\n|===\n|x |y\nifdef::azure[]\n|a |b\n'
                        'endif::[]\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="?"]\n|===\n|x |y\n'
                         '|[.otherprops:azure]#{empty}# a |b\n|===\n')

    # blank lines right after the opening |=== : asciidoctor ignores them
    # (verified: rows are (a,b),(c,d) with or without them, also when the
    # first real line is an implicit cell with no leading separator). They
    # used to get a phantom cell boundary from the first-line rule,
    # shifting every row boundary after them by one cell.

    def test_leading_blank_line_half_rows_rejected(self):
        text = ('[cols="2"]\n|===\n\n|a\nifdef::azure[]\n|b\n|c\nendif::[]\n'
                '|d\n|===\n')
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, text)
        self.assertIn("UNSUPPORTED:5:Conditional in a table that does not contain only whole rows", err)

    def test_leading_blank_line_whole_row_accepted(self):
        rc, out, err = run_preprocess(
            input_text=('[cols="2"]\n|===\n\n|a\n|b\nifdef::azure[]\n|c\n|d\n'
                        'endif::[]\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="2"]\n|===\n\n|a\n|b\n'
                         '|[.otherprops:azure]#{empty}# c\n|d\n|===\n')

    def test_leading_blank_lines_then_implicit_first_cell(self):
        # the first-line rule (implicit cell at index 0) must apply to the
        # first NON-blank line
        rc, out, err = run_preprocess(
            input_text=('[cols="2"]\n|===\n\n\na\n|b\nifdef::azure[]\n|c\n|d\n'
                        'endif::[]\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="2"]\n|===\n\n\na\n|b\n'
                         '|[.otherprops:azure]#{empty}# c\n|d\n|===\n')

    def test_escaped_separator_in_row(self):
        # a row starting with content that contains an escaped separator:
        # the slug must go after the first UNESCAPED separator, not after
        # the \| inside cell content (previously plain str.find was used)
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\nifdef::azure[]\n| h | i |\n"
                        "j \\| k | a | b\n| c | d |\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # rows (verified against asciidoctor): (h,i), (j \| k, a), (b,c),
        # (d,...) - the trailing '|' of the first line starts the second
        # row. (This expectation used to put the slugs at 'a' and 'c',
        # second cells, pinning the one-slug-per-line bug.)
        self.assertEqual(out,
                         "[cols=2]\n|===\n"
                         "|[.otherprops:azure]#{empty}#  h | i |[.otherprops:azure]#{empty}#\n"
                         "j \\| k | a |[.otherprops:azure]#{empty}#  b\n"
                         "| c |[.otherprops:azure]#{empty}#  d |\n|===\n")

    def test_escaped_separator_with_leading_separator(self):
        # rows with a leading unescaped separator are unaffected
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\nifdef::azure[]\n| h | i |\n"
                        "| x \\| y | j |\n| k | l |\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # rows (verified against asciidoctor): (h,i), (,x \| y), (j,),
        # (k,l), and a partial row opened by the last trailing '|' - each
        # row start gets exactly one slug. (This expectation used to put
        # one slug per line, at 'x \| y', a second cell, and none at 'j'.)
        self.assertEqual(out,
                         "[cols=2]\n|===\n"
                         "|[.otherprops:azure]#{empty}#  h | i |[.otherprops:azure]#{empty}#\n"
                         "| x \\| y |[.otherprops:azure]#{empty}#  j |\n"
                         "|[.otherprops:azure]#{empty}#  k | l |[.otherprops:azure]#{empty}#\n|===\n")

    # several rows conditioned together: in the rows after the first one, a
    # row can share a line with another row or start mid-line. The slug
    # used to go after the first separator of each row-boundary line only.

    def test_two_rows_on_one_line(self):
        rc, out, err = run_preprocess(
            input_text=('[cols="2"]\n|===\n|x |y\nifdef::azure[]\n|a |b |c |d\n'
                        'endif::[]\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="2"]\n|===\n|x |y\n'
                         '|[.otherprops:azure]#{empty}# a |b |[.otherprops:azure]#{empty}# c |d\n'
                         '|===\n')

    def test_row_starting_mid_line(self):
        # rows (a,b), (c,d): the slug for (c,d) goes at 'c', and 'b' (the
        # first separator of its line) gets none
        rc, out, err = run_preprocess(
            input_text=('[cols="2"]\n|===\n|x |y\nifdef::azure[]\n|a\n|b |c |d\n'
                        'endif::[]\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="2"]\n|===\n|x |y\n'
                         '|[.otherprops:azure]#{empty}# a\n'
                         '|b |[.otherprops:azure]#{empty}# c |d\n|===\n')

    def test_implicit_first_cell_slug_at_line_start(self):
        # row start position -1: no separator before the first cell
        rc, out, err = run_preprocess(
            input_text=('[cols="2"]\n|===\nifdef::azure[]\na |b\nendif::[]\n'
                        '|c |d\n|===\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[cols="2"]\n|===\n[.otherprops:azure]#{empty}# a |b\n'
                         '|c |d\n|===\n')

    def test_single_column_table_explicit_cols(self):
        # the row-wrap guard used to read "column_count > 1", which disabled
        # row detection for single-column tables entirely
        rc, out, err = run_preprocess(
            input_text=("[cols=1]\n|===\n| a\nifdef::azure[]\n| b\n| c\n"
                        "endif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=1]\n|===\n| a\n"
                         "|[.otherprops:azure]#{empty}#  b\n"
                         "|[.otherprops:azure]#{empty}#  c\n|===\n")

    def test_single_column_table_inferred_cols(self):
        # same for a cols-less single-column table, where the count is
        # inferred at the second row
        rc, out, err = run_preprocess(
            input_text="|===\n| a\nifdef::azure[]\n| b\n| c\nendif::[]\n|===\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "|===\n| a\n"
                         "|[.otherprops:azure]#{empty}#  b\n"
                         "|[.otherprops:azure]#{empty}#  c\n|===\n")

    def test_colsless_multicolumn_inference_intact(self):
        # the >= 1 guard must still exclude the unknown count (-1): the
        # first lines of a cols-less table must not become all-row-boundaries
        rc, out, err = run_preprocess(
            input_text="|===\nifdef::azure[]\n| a | b |\n| c | d |\nendif::[]\n|===\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "|===\n"
                         "|[.otherprops:azure]#{empty}#  a | b |\n"
                         "|[.otherprops:azure]#{empty}#  c | d |\n|===\n")


class TestCommentBlocks(unittest.TestCase):
    """Regression tests for the line-comment / comment-block delimiter
       confusion (//// was classified as a line comment, so commented-out
       conditionals inside //// blocks were processed)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_four_slash_comment_block_untouched(self):
        # exactly //// is the comment-block delimiter (asciidoctor drops
        # the whole block); content inside must never be processed
        input_text = "////\nifdef::azure[]\nold content\nendif::[]\n////\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, input_text) # left completely unchanged

    def test_five_slash_comment_block_untouched(self):
        input_text = "/////\nifdef::azure[]\nold content\nendif::[]\n/////\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, input_text)

    def test_line_comments_still_comments(self):
        # // and //text are line comments - skipped during classification
        rc, out, err = run_preprocess(
            input_text="text\nifdef::azure[]\n// note\nmore text\nendif::[]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "text\n// note\n[.otherprops:azure]#more text#\nafter\n")

    def test_three_slash_line_is_content(self):
        # asciidoctor renders ///y as paragraph text, not a comment -
        # the line must be conditionalizable like any paragraph
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n///y\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '[role="otherprops:azure"]\n///y\n')


class TestDelimiterTrailingWhitespace(unittest.TestCase):
    """Regression tests: closing delimiters with trailing whitespace were
       not recognized (exact comparison), so the block never closed.
       NOTE: since the global trailing-whitespace normalization in the
       parser (clean_text rstrip), the spaces are also stripped from the
       OUTPUT - closers are normalized, not preserved"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_example_block_closer_with_spaces(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n----\nstuff\n----  \nendif::[]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n----\nstuff\n----\nafter\n')

    def test_open_block_closer_with_spaces(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n--\nopen block content\n--  \nendif::[]\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n--\nopen block content\n--\nafter\n')

    def test_table_closer_with_spaces(self):
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\nifdef::azure[]\n| a | b\n| c | d\n"
                        "endif::[]\n|===  \n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=2]\n|===\n"
                         "|[.otherprops:azure]#{empty}#  a | b\n"
                         "|[.otherprops:azure]#{empty}#  c | d\n|===\n")

    def test_mid_row_cut_after_trailing_separator_unsupported_by_design(self):
        # PINNED DESIGN DECISION, do not "fix": in asciidoctor every
        # separator starts a cell, so in a trailing-separator table
        # ('| a | b |' style) the NEXT row already begins at the trailing
        # separator - a conditional starting at that row cuts in mid-row
        # and is deliberately rejected (both ends must be before the
        # row-start separator). asciidoctor renders such a table with an
        # extra partial row, confirming the mid-row cut.
        input_text = "[cols=2]\n|===\n| a | b |\nifdef::azure[]\n| c | d |\nendif::[]\n|===\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(out, input_text) # left unchanged


class TestPrefixBeforeConditional(unittest.TestCase):
    """Regression tests: the blank-skip loop before the block-prefix check
       compared a bound method (missing parentheses) so it never ran, and
       its body re-queried the same line - fixing one without the other
       would have hung"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_block_attributes_separated_by_blank(self):
        # [.attr] / blank / ifdef: the attrs still precede conditioned
        # content, so the 'immediately before conditional' guard must fire
        # across the blank line (previously it never did)
        input_text = "[.attr]\n\nifdef::azure[]\npara\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("Block attributes", err)
        self.assertEqual(out, input_text) # left unchanged

    def test_block_title_separated_by_blank_before_block(self):
        input_text = ".Some title\n\nifdef::azure[]\n----\nx\n----\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("cuts .BlockTitle off delimited block", err)
        self.assertEqual(out, input_text)

    # the forward half of the same guard read only the RAW line after the
    # ifdef; a blank (or comment) between the ifdef and the block bypassed
    # it. Both are transparent to the title's binding - a block title
    # persists over blank lines and comments (verified against
    # asciidoctor 2.0.26) - so the guard must see the block through them

    def test_blank_between_ifdef_and_block_cuts_title(self):
        input_text = ".Some title\nifdef::azure[]\n\n----\nx\n----\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("cuts .BlockTitle off delimited block", err)
        self.assertEqual(out, input_text)

    def test_comment_between_ifdef_and_block_cuts_title(self):
        input_text = ".Some title\nifdef::azure[]\n// note\n----\nx\n----\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("cuts .BlockTitle off delimited block", err)
        self.assertEqual(out, input_text)

    # a title before a conditional with NO content line after the ifdef
    # (body empty, blanks-only, or attributes-only, nothing after the
    # endif) used to crash the run: next_content_line walked past the
    # endif and returned None at document end, and the guard dereferenced
    # it. The guard now stays silent and the body is rejected by the
    # empty-conditional and content walks instead.

    def test_title_before_empty_conditional_no_crash(self):
        input_text = ".Some title\nifdef::azure[]\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("Empty conditional", err)
        self.assertEqual(out, input_text)

    def test_title_before_attrs_only_conditional_no_crash(self):
        input_text = ".Some title\nifdef::azure[]\n:attr: v\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("no content except blank lines, comments and attribute entries", err)
        self.assertEqual(out, input_text)

    def test_adjacent_prefix_still_detected(self):
        input_text = "[.attr]\nifdef::azure[]\npara\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("Block attributes", err)
        self.assertEqual(out, input_text)

    def test_blanks_only_conditional_no_hang(self):
        # pins termination of the last-non-blank walk (the latent infinite
        # loop); the earlier failout reports it
        rc, out, err = run_preprocess(
            input_text="para\n\nifdef::azure[]\n\n\nendif::[]\n\nafter\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("no content except blank lines", err)


class TestModuleRestrictions(unittest.TestCase):
    """Module structure restrictions (Red Hat modular docs): conditionals
       must not cut module titles, short descriptions, fixed procedure
       headers, or partial/misplaced sections. All behaviors were verified
       live before pinning; rejected conditionals are left fully unchanged."""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_module_title_rejected(self):
        input_text = "ifdef::azure[]\n= Module title\n\nContent.\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("conditional includes the module title", err)
        self.assertEqual(out, input_text)

    def test_short_description_rejected(self):
        input_text = ("= Title\n\nifdef::azure[]\n[role=\"_abstract\"]\n"
                      "Short description.\nendif::[]\n\nBody.\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("conditional includes a short description", err)
        self.assertEqual(out, input_text)

    # fixed procedure block titles: a conditional MAY contain them when it
    # wraps ENTIRE fixed sections. Sufficient check (fixed titles delimit
    # the fixed sections): the conditional's first content line is a fixed
    # title, and the next content line after the endif is EOF or another
    # fixed title - any cut can only manifest as non-title content after
    # the endif. Accepted wraps are processed silently.

    def test_fixed_procedure_header_whole_section_accepted(self):
        # .Prerequisites with its full list, .Procedure following: the
        # entire fixed section is conditioned (found on a real module)
        input_text = (":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                      "Intro.\n\nifdef::azure[]\n.Prerequisites\n* item one\n"
                      "* item two\nendif::[]\n\n.Procedure\n. Step\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                         "Intro.\n\n[role=\"otherprops:azure\"]\n.Prerequisites\n* item one\n"
                         "* item two\n\n.Procedure\n. Step\n")

    def test_fixed_procedure_header_to_eof_accepted(self):
        # the section runs to the end of the file: also a complete wrap
        input_text = (":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                      "Intro.\n\nifdef::azure[]\n.Prerequisites\n* item one\nendif::[]\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                         "Intro.\n\n[role=\"otherprops:azure\"]\n.Prerequisites\n* item one\n")

    def test_whole_multiple_fixed_sections_accepted(self):
        # two complete fixed sections in one conditional: each gets its
        # role line (titles delimit them, both are fully inside)
        input_text = (":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                      "ifdef::azure[]\n.Prerequisites\n* item\n\n.Procedure\n"
                      ". Step one\n. Step two\nendif::[]\n\n.Verification\nv\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                         "[role=\"otherprops:azure\"]\n.Prerequisites\n* item\n\n"
                         "[role=\"otherprops:azure\"]\n.Procedure\n"
                         ". Step one\n. Step two\n\n.Verification\nv\n")

    def test_fixed_procedure_header_cut_rejected(self):
        # the list continues after the endif: the section is cut
        input_text = (":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                      "Intro.\n\nifdef::azure[]\n.Prerequisites\n* item one\n"
                      "endif::[]\n* item two\n\n.Procedure\n. Step\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("fixed procedure header (.Prerequisites) but does not wrap "
                      "entire fixed sections", err)
        self.assertEqual(out, input_text)

    def test_fixed_procedure_header_mid_conditional_rejected(self):
        # the conditional starts inside section content and only later
        # covers .Procedure: the fixed header is not at the wrap start
        input_text = (":_mod-docs-content-type: PROCEDURE\n\n= Proc module\n\n"
                      "Intro.\n\nifdef::azure[]\nSome text\n\n.Procedure\n"
                      ". Step\nendif::[]\n\n.Verification\nv\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("fixed procedure header (.Procedure) but does not wrap "
                      "entire fixed sections", err)
        self.assertEqual(out, input_text)

    def test_procedure_header_restriction_is_module_specific(self):
        # outside a PROCEDURE module, conditioning a block titled
        # .Prerequisites is perfectly fine
        rc, out, err = run_preprocess(
            input_text="Intro.\n\nifdef::azure[]\n.Prerequisites\n* item one\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "Intro.\n\n[role=\"otherprops:azure\"]\n"
                         ".Prerequisites\n* item one\n")

    def test_partial_section_rejected(self):
        # endif in the middle of a section: the section continues past it
        input_text = ("Intro.\n\nifdef::azure[]\n== Section\n\nContent.\nendif::[]\n\n"
                      "More.\n\nOutro.\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("section is not fully inside the conditional", err)
        self.assertEqual(out, input_text)

    def test_paragraph_after_endif_still_inside_section(self):
        # PINNED SEMANTICS: a section ends only at the next section header
        # or at the last content line of the document - a paragraph after
        # the endif does NOT close the section, so this conditional is
        # invalid even though it looks like it ends on a paragraph boundary
        input_text = ("Intro.\n\nifdef::azure[]\n== Section\n\nContent.\n\nMore.\n"
                      "endif::[]\n\nOutro.\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("section is not fully inside the conditional", err)
        self.assertEqual(out, input_text)

    def test_nonleading_section_header_rejected(self):
        # a conditional that starts mid-section and later includes a
        # section header is not a valid section boundary
        input_text = ("== Section\n\nBefore.\n\nifdef::azure[]\nMiddle.\n\n"
                      "== Sub section\n\nAfter.\nendif::[]\n\nTail.\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("does not start with a section header", err)
        self.assertEqual(out, input_text)

    def test_higher_level_header_rejected(self):
        # a conditional starting at == may not contain a = (higher level)
        input_text = ("Intro.\n\nifdef::azure[]\n== Section\n\nContent.\n\n"
                      "= Higher chapter\n\nMore.\nendif::[]\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("section header of a higher level", err)
        self.assertEqual(out, input_text)

    def test_whole_sections_ending_at_following_header(self):
        # two complete sections inside one conditional: each gets its own
        # role line (the BLOCKS walk jumps over each section)
        rc, out, err = run_preprocess(
            input_text=("Intro.\n\nifdef::azure[]\n== Section A\n\nContent.\n\n"
                        "== Section B\n\nMore.\nendif::[]\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "Intro.\n\n"
                         "[role=\"otherprops:azure\"]\n== Section A\n\nContent.\n\n"
                         "[role=\"otherprops:azure\"]\n== Section B\n\nMore.\n")

    def test_whole_section_to_document_end(self):
        # the document's last section, closed by the parser's post-pass at
        # the last content line, is fully conditionable
        rc, out, err = run_preprocess(
            input_text="Intro.\n\nifdef::azure[]\n== Section\n\nContent.\n\nMore.\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "Intro.\n\n[role=\"otherprops:azure\"]\n"
                         "== Section\n\nContent.\n\nMore.\n")


def run_preprocess_inplace(input_text, config_json=None, extra_args=None):
    """Run the preprocessor with -i on a temp file and return the file
    content afterwards (for testing in-place mode)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.adoc"
        path.write_text(input_text, encoding="utf-8")
        if config_json is not None:
            (Path(tmp) / "conditionals.json").write_text(config_json, encoding="utf-8")
        cmd = [sys.executable, str(SCRIPT), str(path), "-i"] + (extra_args or [])
        result = subprocess.run(cmd, capture_output=True, text=True,
                                cwd=tmp, timeout=30)
        return result.returncode, path.read_text(encoding="utf-8"), result.stderr


class TestRejectionPaths(unittest.TestCase):
    """The 'leave unchanged' contract: unsupported conditionals must be
       reported and left fully unchanged (markers included)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_ifeval_left_unchanged(self):
        input_text = 'ifeval::["{backend}" == "html5"]\nContent.\nendif::[]\n'
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("ifeval condition", err)
        self.assertEqual(out, input_text)

    def test_plus_operator_left_unchanged(self):
        input_text = "ifdef::azure+aws[]\nPara.\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("expression using + unsupported", err)
        self.assertEqual(out, input_text)

    def test_empty_conditional_left_unchanged(self):
        input_text = "Para.\n\nifdef::azure[]\nendif::[]\n\nAfter.\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("Empty conditional", err)
        self.assertEqual(out, input_text)

    def test_comment_only_conditional_left_unchanged(self):
        input_text = "Para.\n\nifdef::azure[]\n// just a note\nendif::[]\n\nAfter.\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("Conditional with no content", err)
        self.assertEqual(out, input_text)

    def test_unterminated_ifdef_left_unchanged(self):
        input_text = "Para.\n\nifdef::azure[]\nContent.\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("no endif line found", err)
        self.assertEqual(out, input_text)

    def test_unmatched_endif_reported(self):
        input_text = "Para.\nendif::[]\nAfter.\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("endif without matching ifdef", err)
        self.assertIn("endif encountered with no pair", err)
        self.assertEqual(out, input_text)

    def test_conditional_inside_verbatim_block_left_unchanged(self):
        input_text = "----\nifdef::azure[]\ncontent\n----\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("inside a verbatim block", err)
        self.assertEqual(out, input_text)

    # nested conditionals with the SAME property: the inner is rejected
    # (roles would compose into OR where nesting means AND) and left
    # unchanged; the outer still processes. The old blanket rejection
    # ("outer conditional left unchanged") is gone.

    def test_nested_same_property_inner_rejected(self):
        input_text = "Para.\n\nifdef::azure[]\nifdef::aws[]\nNested.\nendif::[]\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:4-6:Conditional is nested inside a conditional using "
                      "the same property (otherprops)", err)
        # the outer (BLOCKS) processes; the raw inner stays inside it
        self.assertEqual(out,
                         "Para.\n\nifdef::aws[]\n[role=\"otherprops:azure\"]\n"
                         "Nested.\nendif::[]\n")

    def test_nested_same_property_mid_body(self):
        input_text = "ifdef::azure[]\nContent.\nifdef::aws[]\nMore.\nendif::[]\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("Conditional is nested inside a conditional using "
                      "the same property (otherprops)", err)
        self.assertEqual(out,
                         "[role=\"otherprops:azure\"]\nContent.\n"
                         "ifdef::aws[]\nMore.\nendif::[]\n")

    def test_nested_same_property_single_line_inner(self):
        input_text = "Para.\n\nifdef::azure[]\nContent.\nifdef::aws[inline]\nMore.\nendif::[]\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:5:Conditional is nested inside a conditional using "
                      "the same property (otherprops)", err)
        self.assertEqual(out,
                         "Para.\n\n[role=\"otherprops:azure\"]\nContent.\n"
                         "ifdef::aws[inline]\nMore.\n")

    def test_conditional_inside_csv_table_left_unchanged(self):
        # the verbatim/unsupported-table rejection must cover TABLE_UNSUPPORTED
        # as well as VERBATIM (the parser treats both as opaque) - previously
        # only VERBATIM was checked and the markers were silently stripped
        input_text = ",===\na,b\nifdef::azure[]\nc,d\nendif::[]\n,===\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("verbatim block or an unsupported table", err)
        self.assertEqual(out, input_text)

    def test_conditional_inside_tsv_table_left_unchanged(self):
        input_text = ":===\na\tb\nifdef::azure[]\nc\td\nendif::[]\n:===\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("verbatim block or an unsupported table", err)
        self.assertEqual(out, input_text)


class TestNestedConditionals(unittest.TestCase):
    """Nested conditionals with DISJOINT properties are supported when the
       outer is BLOCKS (block-shaped - including several whole list items).
       The inner's values are composed with the enclosing ones at
       classification time - several properties are AND in a role, so the
       composed role expresses the nesting. The outer's processing walk
       skips the inner's region (it places its own composed marks), so no
       merging is ever needed. Same-property nesting and nesting inside a
       non-block outer are rejected at the inner (see TestRejectionPaths)."""
    CONFIG = ('{"properties": {"product": ["satellite"], '
              '"otherprops": ["disconnected", "azure", "aws"], '
              '"audience": ["admin"]}}')

    def test_block_outer_with_inner_item_composed(self):
        # the real-file shape: a BLOCKS outer covering several whole list
        # items of a longer list, with an inner conditioning one of them
        rc, out, err = run_preprocess(
            input_text=("* Previous item\n"
                        "ifdef::satellite[]\n"
                        "* Ensure you have a connected server.\n"
                        "You can configure ISS.\n"
                        "ifdef::disconnected[]\n"
                        "* Air-gapped only item.\n"
                        "endif::[]\n"
                        "* If you are installing.\n"
                        "ISS text.\n"
                        "endif::[]\n"
                        "* Next item\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        # the inner's item carries BOTH properties (enclosing pairs first);
        # the outer slugs only its own items - the inner's region is skipped
        self.assertEqual(out,
                         "* Previous item\n"
                         "* [.product:satellite]#{empty}# Ensure you have a connected server.\n"
                         "You can configure ISS.\n"
                         "* [.product:satellite .otherprops:disconnected]#{empty}# Air-gapped only item.\n"
                         "* [.product:satellite]#{empty}# If you are installing.\n"
                         "ISS text.\n"
                         "* Next item\n")

    def test_block_outer_fully_covered_by_inner(self):
        # the outer's body is ENTIRELY the inner's region (note the blank
        # after the outer's endif - without it the outer would classify
        # PARTIAL and the inner would be rejected as nested inside a
        # non-block conditional): the outer places no mark of its own
        # (legitimately - the inner's composed values carry its property)
        # and must not raise the role-placed BUG
        rc, out, err = run_preprocess(
            input_text=("Para.\n\n"
                        "ifdef::satellite[]\n"
                        "ifdef::disconnected[]\n"
                        "Nested body.\n"
                        "endif::[]\n"
                        "endif::[]\n"
                        "\nAfter.\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("BUG", err)
        self.assertEqual(out,
                         "Para.\n\n"
                         "[role=\"product:satellite otherprops:disconnected\"]\n"
                         "Nested body.\n"
                         "\nAfter.\n")

    def test_three_level_nesting_composes(self):
        # depth 3: each level composes with everything enclosing it
        # (enclosing pairs first), and the three walked-into endifs are
        # all pre-registered - no spurious "endif encountered with no
        # pair" (the scan walks into outer, middle and inner bodies)
        rc, out, err = run_preprocess(
            input_text=("Prev para\n\n"
                        "ifdef::satellite[]\n"
                        "outer para\n\n"
                        "ifdef::disconnected[]\n"
                        "middle para\n\n"
                        "ifdef::admin[]\n"
                        "inner para\n"
                        "endif::[]\n\n"
                        "middle tail\n"
                        "endif::[]\n\n"
                        "outer tail\n"
                        "endif::[]\n\n"
                        "after\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("no pair", err)
        self.assertNotIn("BUG", err)
        self.assertEqual(out,
                         "Prev para\n\n"
                         "[role=\"product:satellite\"]\n"
                         "outer para\n\n"
                         "[role=\"product:satellite otherprops:disconnected\"]\n"
                         "middle para\n\n"
                         "[role=\"product:satellite otherprops:disconnected audience:admin\"]\n"
                         "inner para\n\n"
                         "[role=\"product:satellite otherprops:disconnected\"]\n"
                         "middle tail\n\n"
                         "[role=\"product:satellite\"]\n"
                         "outer tail\n\n"
                         "after\n")

    def test_non_block_outer_inner_rejected(self):
        # a PARTIAL outer cannot compose with inner marks: the inner is
        # rejected and left unchanged; the outer still processes (the
        # bounded-design verdict - the raw inner stays as a live directive
        # inside the span, gating at the asciidoctor level)
        rc, out, err = run_preprocess(
            input_text=("text before\n"
                        "ifdef::azure[]\n"
                        "mid text\n"
                        "ifdef::aws[]\n"
                        "more\n"
                        "endif::[]\n"
                        "tail\n"
                        "endif::[]\n"
                        "after\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:4-6:Conditional is nested inside a non-block "
                      "conditional - left unchanged", err)
        self.assertEqual(out,
                         "text before\n"
                         "[.otherprops:azure]#mid text\n"
                         "ifdef::aws[]\n"
                         "more\n"
                         "endif::[]\n"
                         "tail#\n"
                         "after\n")


class TestCliOptions(unittest.TestCase):
    """-i/--in-place, --debug-output, and the lint_file() API"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_in_place(self):
        rc, content, err = run_preprocess_inplace(
            "ifdef::azure[]\nPara.\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(content, '[role="otherprops:azure"]\nPara.\n')

    def test_in_place_no_stdout_document(self):
        # the document must go to the file, not to stdout
        rc, content, err = run_preprocess_inplace(
            "ifdef::azure[]\nPara.\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("[role=", err)

    def test_debug_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "input.adoc"
            input_path.write_text("ifdef::azure[]\nPara.\nendif::[]\n", encoding="utf-8")
            (Path(tmp) / "conditionals.json").write_text(self.CONFIG, encoding="utf-8")
            debug_path = Path(tmp) / "debug.txt"
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(input_path),
                 "--debug-output", str(debug_path)],
                capture_output=True, text=True, cwd=tmp, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            content = debug_path.read_text(encoding="utf-8")
            self.assertIn("PARSED DOCUMENT", content)
            self.assertIn("CONDITIONALS MAP", content)
            self.assertIn("BLOCKS", content)
            self.assertIn("otherprops:azure", content)

    def test_lint_file_api(self):
        import preprocess_conditionals as pc
        from condconfig import load_json
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "doc.adoc"
            doc.write_text("ifdef::a,d[]\nMixed.\nendif::[]\n", encoding="utf-8")
            cfg = Path(tmp) / "cfg.json"
            cfg.write_text('{"properties": {"otherprops": ["a"], "platform": ["d"]}}',
                           encoding="utf-8")
            # with a configuration: mixed properties are reported
            entries = pc.lint_file(str(doc), load_json(str(cfg)))
            self.assertTrue(any(e["severity"] == "FATAL"
                                and "several properties" in e["message"]
                                for e in entries))
            # without a configuration: structural linting only
            entries = pc.lint_file(str(doc))
            self.assertFalse(any(e["severity"] == "FATAL" for e in entries))


class TestParserEdgeWarnings(unittest.TestCase):
    """Parser-level FORMAT/DISCOURAGED diagnostics: reported, document
       unchanged (diagnostics only, no transformation)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_single_plus_not_a_joiner(self):
        input_text = "Para.\n+\nAfter.\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("single + is not a valid joiner", err)
        self.assertEqual(out, input_text)

    # a + after a blank line is a VALID joiner: asciidoctor renders zero,
    # one or two blanks before the + byte-identically (verified), because
    # the blank only flips the item to TERMINATED - a pending termination
    # consumed by a content line, never by a +. The parser used to reject
    # it ("single + is not a valid joiner"), and the runaway paragraph
    # then swallowed every following step - found on a real production
    # module where six FORMAT entries and all subsequent steps mis-parsed.

    def test_joiner_after_blank_after_block(self):
        # the real-file shape: blank between the block close and the +
        input_text = (". Step one\n"
                      "+\n"
                      "----\nblock\n----\n"
                      "\n"
                      "+\n"
                      "Joined para\n"
                      "ifdef::azure[]\n"
                      ". Optional: conditioned step\n"
                      "endif::[]\n"
                      ". Last step\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("not a valid joiner", err)
        # the step after the blank-joiner region classifies as a list item
        # (before the fix it was swallowed into the runaway paragraph)
        self.assertEqual(out,
                         ". Step one\n"
                         "+\n"
                         "----\nblock\n----\n"
                         "\n"
                         "+\n"
                         "Joined para\n"
                         ". [.otherprops:azure]#{empty}# Optional: conditioned step\n"
                         ". Last step\n")

    def test_joiner_after_blank_after_plain_text(self):
        # same rule with no block involved, and a step conditional after
        input_text = (". Step one\n"
                      "step text\n"
                      "\n"
                      "+\n"
                      "Joined para\n"
                      "\n"
                      "ifdef::azure[]\n"
                      ". Next conditioned step\n"
                      "endif::[]\n")
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("not a valid joiner", err)
        self.assertEqual(out,
                         ". Step one\n"
                         "step text\n"
                         "\n"
                         "+\n"
                         "Joined para\n"
                         "\n"
                         ". [.otherprops:azure]#{empty}# Next conditioned step\n")

    def test_plus_immediately_after_plus(self):
        input_text = "* item\n+\n+\njoined\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("+ continuation marker immediately after another +", err)
        self.assertEqual(out, input_text)

    def test_table_attribute_defined_twice(self):
        # the duplicate check walks back over MULTIPLE block attribute
        # lines before a table; a duplicate key within ONE line (e.g.
        # [cols=2,cols=3]) is silently absorbed by the attribute parse
        input_text = "[cols=2]\n[cols=3]\n|===\n| a | b\n|===\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("Attribute cols defined twice for table", err)
        self.assertEqual(out, input_text)

    def test_section_title_inside_delimited_block(self):
        # DISCOURAGED (lint-mode only); fires in NON-verbatim blocks -
        # verbatim block content never reaches the section-header check
        input_text = "====\n== Not a section\ncontent\n====\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, input_text) # unchanged, no stderr noise
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG,
                                      extra_args=["--lint"])
        self.assertEqual(rc, 0, err)
        self.assertIn("DISCOURAGED:2:Section title inside delimited block", out)


class TestDocumentSizeLimit(unittest.TestCase):
    """Documents at or beyond Parsed.ADDED_LINE_START (500000 lines) are
       rejected up front; below it, the line-id jump makes the "did not
       jump" BUG entry unreachable"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_too_large_document_rejected(self):
        # fails BEFORE parsing (fast even at this size)
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "big.adoc"
            input_path.write_text("filler\n" * 500001, encoding="utf-8")
            (Path(tmp) / "conditionals.json").write_text(self.CONFIG, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(input_path)],
                capture_output=True, text=True, cwd=tmp, timeout=60)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not designed for documents of 500000 lines or more",
                          result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_boundary_with_small_threshold(self):
        # exercise the boundary logic without a 500k-line fixture:
        # with the base patched to 50, 50 lines must be rejected and
        # 49 accepted with no BUG entry (the jump is a no-op there)
        from lineparser import Parsed, DocumentTooLargeError
        from condlogger import CondLogger
        original = Parsed.ADDED_LINE_START
        Parsed.ADDED_LINE_START = 50
        try:
            with self.assertRaises(DocumentTooLargeError):
                Parsed(["filler\n"] * 50, CondLogger("t", False))
            cond_logger = CondLogger("t", False)
            parsed = Parsed(["filler\n"] * 49, cond_logger)
            self.assertEqual(len(parsed.lines), 49)
            self.assertEqual(parsed.last_original_id, 49)
            self.assertEqual(parsed._next_line_id, 50) # jumped to the base
            self.assertEqual(cond_logger.entries, []) # no BUG entry
        finally:
            Parsed.ADDED_LINE_START = original


class TestCommentBeforeEndifInListItem(unittest.TestCase):
    """Regression tests: a comment or attribute definition immediately
       before the endif inside a list item used to crash the whole-list
       walk (the shared next_content_line helper hopped over the endif in
       one step; the walk then ran to EOF). The walk now steps one line at
       a time because it terminates on OBSERVING the endif."""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_comment_before_endif_list_ends_inside(self):
        rc, out, err = run_preprocess(
            input_text=("para before\n\nifdef::azure[]\n* item one\n"
                        "text in item\n// comment\nendif::[]\n\npara after\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "para before\n\n"
                         '[role="otherprops:azure"]\n* item one\n'
                         "text in item\n// comment\n\npara after\n")

    def test_comment_before_endif_list_continues(self):
        # list continues past the endif: the item is partially conditioned
        rc, out, err = run_preprocess(
            input_text=("para before\n\nifdef::azure[]\n* item one\n"
                        "text in item\n// comment\nendif::[]\n* item two\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "para before\n\n"
                         "* [.otherprops:azure]#{empty}# item one\n"
                         "text in item\n// comment\n* item two\n")

    def test_attribute_definition_before_endif(self):
        rc, out, err = run_preprocess(
            input_text=("para before\n\nifdef::azure[]\n* item one\n"
                        ":x: y\nendif::[]\n\npara after\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "para before\n\n"
                         '[role="otherprops:azure"]\n* item one\n'
                         ":x: y\n\npara after\n")

    def test_attribute_entries_only_left_unchanged(self):
        # a body of nothing but attribute entries (plus blanks/comments) is
        # unsupported and left unchanged; it used to be classified as BLOCKS
        # and silently stripped of its markers, making the attributes
        # unconditional
        text = ("ifdef::azure[]\n:product: Azure\nendif::[]\n"
                "ifdef::aws[]\n:product: AWS\n\n// c\n:other: x\nendif::[]\n"
                "\nWelcome to {product}.\n")
        rc, out, err = run_preprocess(input_text=text, config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, text)
        msg = "Conditional with no content except blank lines, comments and attribute entries"
        self.assertIn("UNSUPPORTED:1:"+msg, err)
        self.assertIn("UNSUPPORTED:4:"+msg, err)

    def test_attribute_entries_only_reported_in_lint(self):
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n:product: Azure\nendif::[]\n",
            config_json=self.CONFIG, extra_args=["--lint"])
        self.assertIn("UNSUPPORTED:1:Conditional with no content except blank lines, "
                      "comments and attribute entries", out)

    def test_attribute_entry_with_content_still_processed(self):
        # only attribute-ONLY bodies are rejected: with real content the
        # content gets the role (the attribute entry stays unconditional)
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n:product: Azure\n\nSome para.\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ':product: Azure\n\n[role="otherprops:azure"]\nSome para.\n')
        self.assertNotIn("UNSUPPORTED", err)


class TestTrailingWhitespaceNormalization(unittest.TestCase):
    """The parser rstrips every line (clean_text), fixing the whole class
       of 'forgot trailing whitespace' parsing bugs at once. Verified
       against asciidoctor: whitespace-only lines are blank, '+  ' is a
       valid joiner, '[.attr]  ' is a block attributes line."""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_whitespace_only_line_is_blank(self):
        # F1 regression: a spaces-only line did not terminate the
        # paragraph, so the conditional wrapped '* item' as inline text
        rc, out, err = run_preprocess(
            input_text="para\n   \nifdef::azure[]\n* item\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "para\n\n[role=\"otherprops:azure\"]\n* item\n")

    def test_whitespace_only_line_ends_paragraph_in_partial(self):
        # the reviewer's F1 repro A: a span must not cross what asciidoctor
        # renders as two paragraphs
        rc, out, err = run_preprocess(
            input_text=("para text\nifdef::azure[]\nconditioned\n   \n"
                        "also conditioned\nendif::[]\nmore\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        # spans a paragraph boundary -> unsupported, left unchanged
        self.assertIn("starts mid-paragraph/list item and includes several items", err)

    def test_joiner_with_trailing_spaces_recognized(self):
        # '+  ' is a valid joiner in asciidoctor (verified: same <li>
        # structure as '+'); a conditional ENDING on it is therefore a
        # conditional ending on a joiner - unsupported, left unchanged
        # (previously the joiner was destroyed and a stray '#' appeared).
        # The joiner line itself is normalized to '+' in the output.
        rc, out, err = run_preprocess(
            input_text="* item\nifdef::azure[]\ntext\n+   \nendif::[]\njoined para\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertEqual(out,
                         "* item\nifdef::azure[]\ntext\n+\nendif::[]\njoined para\n")

    def test_block_attributes_with_trailing_spaces(self):
        # '[.attr]  ' is a block attributes line; the role merges into it
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n[.attr]  \npara\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[.attr,role="otherprops:azure"]\npara\n')

    def test_verbatim_trailing_whitespace_stripped(self):
        # PINNED CAVEAT of the global normalization: trailing whitespace is
        # stripped from ALL output lines, including verbatim block content,
        # where asciidoctor preserves it. Internal whitespace is kept.
        rc, out, err = run_preprocess(
            input_text="----\ncode with trailing:   \nx   y\n----\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "----\ncode with trailing:\nx   y\n----\n")


class TestGroupMarkerMismatch(unittest.TestCase):
    """Regression test: the group backward pass checked adjacency and type
       but not the list marker, so adjacent conditioned items with different
       markers formed a group - and group processing raised RuntimeError on
       the marker mismatch"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_different_markers_not_grouped(self):
        # '* item one' then '** nested item': independent items, no crash
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\n* item one\nendif::[]\n"
                        "ifdef::aws[]\n** nested item\nendif::[]\nmore text\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "* [.otherprops:azure]#{empty}# item one\n"
                         "** [.otherprops:aws]#nested item#\nmore text\n")

    def test_same_marker_group_still_forms(self):
        # control: adjacent same-marker items with shared continuation
        # still form a group (marker in the first line, shared '+')
        rc, out, err = run_preprocess(
            input_text=("ifdef::azure[]\n* item one\nendif::[]\n"
                        "ifdef::aws[]\n* item two\nendif::[]\n"
                        "+\ncommon continuation\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "* [.otherprops:azure]#item one#\n"
                         "[.otherprops:aws]#item two#\n"
                         "+\ncommon continuation\n")


class TestGroupMemberEmptyRoleSet(unittest.TestCase):
    """An ifndef that excludes every value of its property (single-value
       property) cannot be represented as roles: DITA filtering includes
       by default and needs at least one value to exclude. It is
       UNSUPPORTED and left unchanged, like an unknown attribute - not
       silently dropped. Inside a group this leaves the group in a
       not-great state (the member keeps its markers and the group
       splits), which is accepted: the fix belongs in the configuration.
       (The old behavior - silently removing the markers and leaving the
       content unconditioned - was removed with the empty-role-set paths.)"""
    CONFIG = '{"properties": {"otherprops": ["only"]}}'

    def test_empty_role_set_member_left_unchanged(self):
        rc, out, err = run_preprocess(
            input_text=("ifdef::only[]\n* item one\nendif::[]\n"
                        "ifndef::only[]\n* item two\nendif::[]\n"
                        "+\njoined\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertIn("UNSUPPORTED:4:ifndef expression only excludes every value "
                      "of property 'otherprops'", err)
        # the ifdef member still processes (as a standalone slug); the
        # ifndef member keeps its markers and the group splits
        self.assertEqual(out,
                         "* [.otherprops:only]#{empty}# item one\n"
                         "ifndef::only[]\n* item two\nendif::[]\n"
                         "+\njoined\n")


class TestJointListGroupShapes(unittest.TestCase):
    """The joint list item group: when it forms, and when it must not.

    A group forms ONLY for this shape: several fully conditionalized steps
    (single-item conditionals, no joiners inside them), with a + joiner
    IMMEDIATELY after the last one. All the conditional starts then join
    into ONE step whose start carries a span per variant, sharing the
    continuation. The spans are safe here because the step always keeps
    content: the surviving variant text, or the common continuation.

    In every other shape the conditional steps stay separate steps, each
    keeping its own marker and getting the list-item slug (marker, span
    around {empty}, then the text) - the same form used for table rows.
    A span around the whole item text would leave an EMPTY list item when
    the condition is false; the slug marks the whole item for filtering.
    The one exception: a PARTIALLY conditionalized step (unconditional
    text continues the item after the endif) gets the span form, because
    the item keeps its unconditional content either way.
    """

    CONFIG = '{"properties": {"otherprops": ["a", "b", "c", "d"]}}'

    # --- the group shape: + joiner immediately after the conditional starts ---

    def test_two_conditional_starts_join(self):
        # the base shape: two variant starts of one step, one continuation
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n. Start one\nendif::[]\n"
                        "ifdef::b[]\n. Start two\nendif::[]\n"
                        "+\nCommon continuation\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:a]#Start one#\n"
                         "[.otherprops:b]#Start two#\n"
                         "+\n"
                         "Common continuation\n")

    def test_three_conditional_starts_join(self):
        # three possible starts of one step: ALL of them join the group
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n. Start one\nendif::[]\n"
                        "ifdef::b[]\n. Start two\nendif::[]\n"
                        "ifdef::c[]\n. Start three\nendif::[]\n"
                        "+\nCommon continuation\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:a]#Start one#\n"
                         "[.otherprops:b]#Start two#\n"
                         "[.otherprops:c]#Start three#\n"
                         "+\n"
                         "Common continuation\n")

    def test_four_conditional_starts_join(self):
        # four possible starts: same rule, the chain does not stop at two
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n. Start one\nendif::[]\n"
                        "ifdef::b[]\n. Start two\nendif::[]\n"
                        "ifdef::c[]\n. Start three\nendif::[]\n"
                        "ifdef::d[]\n. Start four\nendif::[]\n"
                        "+\nCommon continuation\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:a]#Start one#\n"
                         "[.otherprops:b]#Start two#\n"
                         "[.otherprops:c]#Start three#\n"
                         "[.otherprops:d]#Start four#\n"
                         "+\n"
                         "Common continuation\n")

    # --- no joiner: separate steps, each with the list-item slug ---

    def test_next_step_after_conditional_steps(self):
        # an unconditional step follows: no joiner, so no group - each
        # conditional step stays its own step with the item-level slug
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n. Do A\nendif::[]\n"
                        "ifdef::b[]\n. Do B\nendif::[]\n"
                        "ifdef::c[]\n. Do C\nendif::[]\n"
                        ". Unconditional step\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:a]#{empty}# Do A\n"
                         ". [.otherprops:b]#{empty}# Do B\n"
                         ". [.otherprops:c]#{empty}# Do C\n"
                         ". Unconditional step\n")

    def test_paragraph_after_conditional_steps(self):
        # a blank line and then a normal paragraph ends the list (verified:
        # asciidoctor renders the paragraph outside the list) - still no
        # joiner, still three separate slugged steps
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n. Do A\nendif::[]\n"
                        "ifdef::b[]\n. Do B\nendif::[]\n"
                        "ifdef::c[]\n. Do C\nendif::[]\n"
                        "\nNormal paragraph\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:a]#{empty}# Do A\n"
                         ". [.otherprops:b]#{empty}# Do B\n"
                         ". [.otherprops:c]#{empty}# Do C\n"
                         "\nNormal paragraph\n")

    def test_unconditional_text_continuing_last_step(self):
        # a normal line right after the last endif (no blank) continues
        # that step's text (verified: asciidoctor renders it inside the
        # same <li>). The last step is therefore only PARTIALLY
        # conditionalized: two slugs for the complete steps, and a span
        # with the marker kept for the partial one
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n. Do A\nendif::[]\n"
                        "ifdef::b[]\n. Do B\nendif::[]\n"
                        "ifdef::c[]\n. Do C\nendif::[]\n"
                        "More of step C\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ". [.otherprops:a]#{empty}# Do A\n"
                         ". [.otherprops:b]#{empty}# Do B\n"
                         ". [.otherprops:c]#Do C#\n"
                         "More of step C\n")


class TestMultiSpaceAfterListMarker(unittest.TestCase):
    """Regression tests: the list item branches recovered the text after the
       marker with len(marker)+1, assuming exactly one separator space. The
       LIST_ITEM rule allows [ \t]+ after the marker, so with two spaces the
       leftover space landed just inside the opening '#' of the span - and
       a space at a span edge makes asciidoctor render the whole markup
       literally (verified by rendering). The text is now recovered with
       lstrip after the marker, in all four branches."""
    CONFIG = '{"properties": {"otherprops": ["a", "b"]}}'

    def test_partial_item_double_space(self):
        # PART_START span form: the span content must start at the text
        rc, out, err = run_preprocess(
            input_text="ifdef::a[]\n*  Do A\nendif::[]\ncontinued text\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "* [.otherprops:a]#Do A#\ncontinued text\n")

    def test_group_double_space(self):
        # group head and member spans (both rewrite the member text)
        rc, out, err = run_preprocess(
            input_text=("ifdef::a[]\n*  Start one\nendif::[]\n"
                        "ifdef::b[]\n*  Start two\nendif::[]\n"
                        "+\nCommon continuation\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "* [.otherprops:a]#Start one#\n"
                         "[.otherprops:b]#Start two#\n"
                         "+\nCommon continuation\n")

    def test_slug_double_space(self):
        # the BLOCKS slug form was only cosmetically wrong (double space
        # after the slug, still rendered) - now a single space
        rc, out, err = run_preprocess(
            input_text="ifdef::a[]\n*  Do A\nendif::[]\n* plain step\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "* [.otherprops:a]#{empty}# Do A\n* plain step\n")


class TestRoleLineListSeparation(unittest.TestCase):
    """A role line placed directly after list-item content (no blank line)
       is swallowed as a continuation of the item - the whole marked block
       nests INSIDE the step, and DITAVAL parent-exclusion then drops it
       together with its parent (found in a live conversion: two adjacent
       sibling conditionals, one wrapping a bullet with continuation lines,
       the next wrapping a whole enumerated list - the branch lost its own
       instructions). The role line is now separated from preceding
       list-item content by a blank line (verified against asciidoctor: the
       role-marked list renders as a sibling top-level block)."""
    CONFIG = '{"properties": {"otherprops": ["connected", "disconnected"]}}'

    def test_role_line_after_item_content_gets_blank(self):
        # the live-conversion shape: adjacent conditionals, no blank between
        rc, out, err = run_preprocess(
            input_text=(".Procedure\n"
                        "ifdef::connected[]\n"
                        "* Export your manifest from the Cloud.\n"
                        "For more information, see the docs.\n"
                        "endif::[]\n"
                        "ifdef::disconnected[]\n"
                        ". Export your manifest from the Portal.\n"
                        "You will use the same manifest.\n"
                        "endif::[]\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ".Procedure\n"
                         "* [.otherprops:connected]#{empty}# Export your manifest from the Cloud.\n"
                         "For more information, see the docs.\n"
                         "\n"
                         "[role=\"otherprops:disconnected\"]\n"
                         ". Export your manifest from the Portal.\n"
                         "You will use the same manifest.\n")

    def test_role_line_after_surviving_blank_unchanged(self):
        # when the source already separates, no extra blank is inserted
        rc, out, err = run_preprocess(
            input_text=(".Procedure\n"
                        "ifdef::connected[]\n"
                        "* Export your manifest from the Cloud.\n"
                        "For more information, see the docs.\n"
                        "endif::[]\n"
                        "\n"
                        "ifdef::disconnected[]\n"
                        ". Export your manifest from the Portal.\n"
                        "endif::[]\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ".Procedure\n"
                         "* [.otherprops:connected]#{empty}# Export your manifest from the Cloud.\n"
                         "For more information, see the docs.\n"
                         "\n"
                         "[role=\"otherprops:disconnected\"]\n"
                         ". Export your manifest from the Portal.\n")

    def test_comment_between_does_not_break_the_check(self):
        # comments are transparent to the continuation, so the blank is
        # inserted after them, right before the role line
        rc, out, err = run_preprocess(
            input_text=(".Procedure\n"
                        "ifdef::connected[]\n"
                        "* Export your manifest from the Cloud.\n"
                        "For more information, see the docs.\n"
                        "endif::[]\n"
                        "// note\n"
                        "ifdef::disconnected[]\n"
                        ". Export your manifest from the Portal.\n"
                        "endif::[]\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         ".Procedure\n"
                         "* [.otherprops:connected]#{empty}# Export your manifest from the Cloud.\n"
                         "For more information, see the docs.\n"
                         "// note\n"
                         "\n"
                         "[role=\"otherprops:disconnected\"]\n"
                         ". Export your manifest from the Portal.\n")


class TestRoleMergeIntoAttributes(unittest.TestCase):
    """Regression tests: merging the role into an existing block attributes
       line blindly appended ',role="..."]', which destroyed anchors
       ('[[id]]' form) and dropped pre-existing long-form roles (duplicate
       role= key - asciidoctor keeps only the last)"""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_double_bracket_anchor_preserved(self):
        # '[[anchor-1]]' must be rewritten to '[#anchor-1,role=...]' -
        # the blind append destroyed BOTH the id and the role (verified:
        # asciidoctor renders id="anchor-1" and the role for this form)
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n[[anchor-1]]\npara\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '[#anchor-1,role="otherprops:azure"]\npara\n')

    def test_existing_role_merged_not_dropped(self):
        # '[role=foo]' must become '[role="foo otherprops:azure"]' - the
        # blind append created a duplicate role= key and dropped foo
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n[role=foo]\npara\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '[role="foo otherprops:azure"]\npara\n')

    # the SECTION_HEADER branch of the block walk always inserted its own
    # role line, ignoring the merge done for an existing attributes line
    # above the section; the second line's duplicate role= key made
    # asciidoctor drop the merged roles (verified: section rendered
    # 'sect1 otherprops:azure' instead of 'sect1 foo otherprops:azure')

    def test_existing_role_above_section_not_duplicated(self):
        # the merged line alone must apply to the section
        rc, out, err = run_preprocess(
            input_text='ifdef::azure[]\n[role="foo"]\n== Section\ntext\nendif::[]\n',
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="foo otherprops:azure"]\n== Section\ntext\n')

    def test_title_above_section_single_role_line(self):
        # a block title above the section carries the created role line
        # down to the section (verified: section renders 'sect1 r1' for
        # '[role=r1] + .Title + == S'), so the section branch must not
        # add a second one
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n.Title\n== Section\ntext\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="otherprops:azure"]\n.Title\n== Section\ntext\n')

    def test_second_section_gets_its_own_role_line(self):
        # the attributes are consumed by the section they sit above: with
        # an existing role line above Section A, only the merge applies to
        # A, and Section B needs a fresh role line of its own
        rc, out, err = run_preprocess(
            input_text=('ifdef::azure[]\n[role="foo"]\n== Section A\n\nContent.\n\n'
                        '== Section B\n\nMore.\nendif::[]\n'),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         '[role="foo otherprops:azure"]\n== Section A\n\nContent.\n\n'
                         '[role="otherprops:azure"]\n== Section B\n\nMore.\n')

    def test_quoted_role_among_other_attrs_merged(self):
        rc, out, err = run_preprocess(
            input_text='ifdef::azure[]\n[cols=2,role="bar"]\npara\nendif::[]\n',
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '[cols=2,role="bar otherprops:azure"]\npara\n')

    def test_shorthand_role_still_appends(self):
        # control: '[.foo]' takes the plain append, which is correct
        rc, out, err = run_preprocess(
            input_text="ifdef::azure[]\n[.foo]\npara\nendif::[]\n",
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, '[.foo,role="otherprops:azure"]\npara\n')


class TestTreeScript(unittest.TestCase):
    """preprocess-tree.sh: the summary counters used to increment inside a
       pipeline subshell, always reporting '0 files processed successfully'"""

    def test_counters_report_real_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            indir = Path(tmp) / "in"
            outdir = Path(tmp) / "out"
            indir.mkdir()
            (indir / "one.adoc").write_text("ifdef::azure[]\nx\nendif::[]\n")
            (indir / "two.adoc").write_text("plain\n")
            (Path(tmp) / "conditionals.json").write_text(
                '{"properties": {"otherprops": ["azure"]}}')
            result = subprocess.run(
                ["bash", str(REPO / "preprocess-tree.sh"), str(indir), str(outdir)],
                capture_output=True, text=True, cwd=tmp, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Processing complete: 2 files processed successfully, 0 errors",
                          result.stdout)
            self.assertTrue((outdir / "one.adoc").exists())
            self.assertIn('[role="otherprops:azure"]',
                          (outdir / "one.adoc").read_text())


class TestTableSpansAndSpecs(unittest.TestCase):
    """Table deep features: rowspan/colspan specs, spec-at-end-of-cell-content
       (the re.search fix - Ruby's String#match is unanchored), spec-lookalike
       content (bug-compatible with asciidoctor), and multi-line cells.
       All grids verified against asciidoctor 2.0.26 rendering first."""
    CONFIG = '{"properties": {"otherprops": ["azure", "aws"]}}'

    def test_rowspan_spec_after_content_conditional_on_following_rows(self):
        # '| a 1.2+| b': the spec sits at the END of cell a's content region -
        # the canonical rowspan idiom. b spans rows 1-2, so row 2 is just 'c'
        # and row 3 is 'd | e'; the conditional covers exactly rows 2-3
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\n| a 1.2+| b\nifdef::azure[]\n"
                        "| c\n| d | e\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=2]\n|===\n| a 1.2+| b\n"
                         "|[.otherprops:azure]#{empty}#  c\n"
                         "|[.otherprops:azure]#{empty}#  d | e\n|===\n")

    def test_rowspan_conditional_on_span_start_row(self):
        # conditional covering the rowspan start row and the spanned row
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\nifdef::azure[]\n| a 1.2+| b\n"
                        "| c\nendif::[]\n| d | e\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=2]\n|===\n"
                         "|[.otherprops:azure]#{empty}#  a 1.2+| b\n"
                         "|[.otherprops:azure]#{empty}#  c\n"
                         "| d | e\n|===\n")

    def test_colspan_spec_at_line_start(self):
        # '2+| wide': colspan spec before the first delimiter of a line.
        # The slug goes after the first SEPARATOR - which on this line sits
        # after the spec, keeping the spec attached to its delimiter
        rc, out, err = run_preprocess(
            input_text=("[cols=3]\n|===\nifdef::azure[]\n| a | b | c\n"
                        "2+| wide | tail\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=3]\n|===\n"
                         "|[.otherprops:azure]#{empty}#  a | b | c\n"
                         "2+|[.otherprops:azure]#{empty}#  wide | tail\n|===\n")

    def test_spec_lookalike_content_is_spec_bug_compatible(self):
        # PINNED BUG-COMPATIBILITY (asciidoctor-verified): a cell whose
        # content ends in whitespace + '2+' IS a colspan spec in asciidoctor
        # (the format is genuinely ambiguous) - 'total 2+' spans the row, so
        # 'a' on the next line is MID-ROW and this conditional is correctly
        # rejected as not containing whole rows
        input_text = "[cols=2]\n|===\n| total 2+| x\nifdef::azure[]\n| a | b\nendif::[]\n|===\n"
        rc, out, err = run_preprocess(input_text=input_text, config_json=self.CONFIG)
        self.assertEqual(rc, 0)
        self.assertIn("does not contain only whole rows", err)
        self.assertEqual(out, input_text) # left unchanged

    def test_nonspec_numeric_content_stays_content(self):
        # 'v1.2+' has no whitespace before the digits, so it is NOT a spec
        # (asciidoctor-verified: renders as literal content) - the following
        # rows are clean row starts and the conditional processes
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\n| version v1.2+| z\nifdef::azure[]\n"
                        "| a | b\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=2]\n|===\n| version v1.2+| z\n"
                         "|[.otherprops:azure]#{empty}#  a | b\n|===\n")

    def test_multiline_cell_then_conditional_rows(self):
        # a line without separators continues the cell (IN_CELL); the next
        # separator line is a clean row start
        rc, out, err = run_preprocess(
            input_text=("[cols=2]\n|===\n| a | b\ncontinued cell content\n"
                        "ifdef::azure[]\n| c | d\n| e | f\nendif::[]\n|===\n"),
            config_json=self.CONFIG)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out,
                         "[cols=2]\n|===\n| a | b\ncontinued cell content\n"
                         "|[.otherprops:azure]#{empty}#  c | d\n"
                         "|[.otherprops:azure]#{empty}#  e | f\n|===\n")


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
