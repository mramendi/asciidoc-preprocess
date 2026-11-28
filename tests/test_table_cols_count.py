"""Direct tests for regexes.parse_table_cols_count - the column count from
the value of a table cols attribute. Ground truth: asciidoctor's
parse_colspecs (parser.rb) with ColumnSpecRx (rx.rb), verified by rendering
tables and counting the <col> elements."""

import unittest

from regexes import parse_table_cols_count


class TestParseTableColsCount(unittest.TestCase):

    def test_bare_integer(self):
        # deprecated syntax: a single number means that many columns
        self.assertEqual(parse_table_cols_count("3"), 3)

    def test_bare_integer_leading_zeros_is_a_width(self):
        # "007" fails asciidoctor's deprecated-syntax check
        # (value == str(int(value))), then matches ColumnSpecRx as a width
        # of 7 - one column (verified by rendering: 1 col, 7 rows)
        self.assertEqual(parse_table_cols_count("007"), 1)

    def test_bare_zero_means_infer(self):
        # asciidoctor: Array.new(0) is empty, so the count is inferred
        # from the first row (verified by rendering: 1 col, 3 rows)
        self.assertEqual(parse_table_cols_count("0"), -1)

    def test_multiplier_forms(self):
        # a repeat count combines with an alignment, width or style letter
        self.assertEqual(parse_table_cols_count("2*a"), 2)
        self.assertEqual(parse_table_cols_count("3*^"), 3)
        self.assertEqual(parse_table_cols_count("2*1"), 2)
        self.assertEqual(parse_table_cols_count("2*20%"), 2)

    def test_bare_multiplier(self):
        self.assertEqual(parse_table_cols_count("2*"), 2)

    def test_spaces_deleted(self):
        # asciidoctor deletes all spaces from the cols value before parsing
        self.assertEqual(parse_table_cols_count("2 * a"), 2)

    def test_empty_record_is_one_column(self):
        # splitting keeps empty records, each counting one column
        self.assertEqual(parse_table_cols_count("1,,1"), 3)

    def test_style_letter_record(self):
        # a lone lowercase letter is a valid style record, counting 1
        self.assertEqual(parse_table_cols_count("1,x,1"), 3)

    def test_zero_repeat_adds_nothing(self):
        # a repeat of 0 contributes no columns, so only "2" counts
        self.assertEqual(parse_table_cols_count("0*,2"), 1)

    def test_invalid_record_counts_zero(self):
        # "?" matches no part of ColumnSpecRx, so it counts 0
        self.assertEqual(parse_table_cols_count("1,?,1"), 2)

    def test_semicolon_split_when_no_comma(self):
        self.assertEqual(parse_table_cols_count("1;2"), 2)

    def test_comma_wins_over_semicolon(self):
        # the value contains a comma, so it is split on commas only and
        # "1;2" is one invalid record counting 0
        self.assertEqual(parse_table_cols_count("1;2,3"), 1)

    def test_all_invalid_means_infer(self):
        # a total of 0 means no valid column spec: the count is inferred
        # from the first row, returned as -1 like a missing cols attribute
        self.assertEqual(parse_table_cols_count("?"), -1)


if __name__ == "__main__":
    unittest.main()
