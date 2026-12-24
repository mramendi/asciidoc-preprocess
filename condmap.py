from lineparser import Parsed
from line_types import Line, State, StateType, StateSubtype, StateStack
from condconfig import (ConditionalsConfig, ConfigError, UnknownAttributeError,
                        MixedPropertiesError, EmptyComplementError, RolePair)
from typing import List, Optional, Set
from enum import Enum, auto
from dataclasses import dataclass
import logging
import re
import regexes
from condlogger import CondLogger, Severity

logger = logging.getLogger(__name__)

# Fixed procedure block titles (Red Hat modular-docs conventions). These
# define the structure of a PROCEDURE module, so a conditional may contain
# them ONLY when it wraps entire fixed sections - see the check in the
# BLOCKS classification walk. Stored normalized (stripped, dot-stripped,
# lowercased); NOT enforced outside PROCEDURE modules.
PROCEDURE_FIXED_TITLES = frozenset([
    "prerequisites", "prerequisite", "procedure", "verification",
    "results", "result", "troubleshooting", "troubleshooting steps",
    "troubleshooting step", "next steps", "next step", "additional resources",
])


def _is_fixed_procedure_title(text: str) -> bool:
    """Whether a block title line's text is one of the fixed procedure
       titles (compared normalized)."""
    return text.strip().strip(".").lower() in PROCEDURE_FIXED_TITLES

class ConditionalType(Enum):
    """ types of conditionals
        note absence of INVALID - invalid conditionals are just not processed"""
    SINGLE_LINE = auto() # ifdef::attr[content] - content inside the brackets, no endif
    PARTIAL = auto() # any part of one paragraph or part of a list item that does NOT start with a first line
    PART_START_LIST_ITEM = auto() # a part of a list item that starts with a first line
    SINGLE_LIST_ITEM = auto() # exactly one list item, nothing joined
    GROUP_START_LIST_ITEM = auto() # one of several list item starts with common continuation
    BLOCKS = auto() # any number ; note whole sections, but not parts of sections, can be included
    TABLE_ROWS = auto() # any number of ENTIRE rows within a PSV table

@dataclass
class Conditional:
    type: ConditionalType
    start_id: int
    end_id: int
    values: List[RolePair] # ordered (property, value) pairs; empty = no roles
    # the first/last CONTENT lines as resolved during classification
    # (skipping conditional markers and comments, but NOT block prefixes -
    # see the skip loops in _make_map). Used by the processing branches that
    # manipulate lines directly (PARTIAL, list item types); the BLOCKS walk
    # instead starts at the raw line after start_id because it handles
    # block prefixes itself.
    first_content_id: int
    last_content_id: int


class ConditionalsMap:
    conditionals: List[Conditional] = [] # type hint for IDE
    def __init__(self, parsed: Parsed, config: Optional[ConditionalsConfig],
                 cond_logger: CondLogger, lint: bool = False):
        self.parsed = parsed
        self.conditionals = []
        self.config = config # IMPORTANT: if config is None, we are linting without a configuration
        self.lint = lint
        self.cond_logger = cond_logger
        self._make_map()

    def pretty(self) -> str:
        """Return a pretty-printed representation of the conditionals map"""
        if not self.conditionals:
            return "No conditionals found"

        result = []
        result.append("=" * 80)
        result.append("CONDITIONALS MAP")
        result.append("=" * 80)
        for cond in self.conditionals:
            values_str = ", ".join(f"{prop}:{value}" for prop, value in cond.values)
            result.append(f"{cond.type.name}: lines {cond.start_id}-{cond.end_id}, values: {values_str}")
        result.append("=" * 80)
        return "\n".join(result)

    def _resolve_values(self, operator: Optional[str], expression: Optional[str],
                        start_line: Line) -> Optional[List[RolePair]]:
        """Resolve an ifdef/ifndef expression to role pairs, shared by
           single-line and block conditionals.
           Returns None if the conditional must be skipped (issues logged).
           Raises ConfigError on mixed properties (fatal) in processing mode.
           In lint mode, or when there is no configuration, issues are logged
           but the conditional is still classified, with display-only values
           (empty property string)."""
        if not expression:
            logger.debug(f"  Skipping (no expression)")
            logger.warning(f"could not get the expression for ifdef/endif, line {start_line.id}")
            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                 "could not get the expression for ifdef/endif")
            return None
        # if a + is used: we don't support this logic currently
        if "+" in expression:
            logger.warning(f"ifdef/ifndef expression using + unsupported, line {start_line.id}")
            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                 "ifdef/ifndef expression using +")
            return None
        # now the expression should be just one attribute or a few split by ","
        condition_attributes = [attr.strip() for attr in expression.split(",") if attr.strip()]
        if not condition_attributes:
            # e.g. ifdef::, [] - an expression with no attribute names at all;
            # skip THIS conditional (like other bad expressions) rather than
            # aborting the whole run; the cond_logger entry makes it visible
            # in lint mode (stdout) and, via the flush, on stderr when processing
            logger.warning(f"ifdef/ifndef expression '{expression}' contains no attribute names, line {start_line.id}")
            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                 f"ifdef/ifndef expression '{expression}' contains no attribute names")
            return None
        if self.config is None:
            # linting without a configuration: no value checks,
            # raw attributes as display-only values
            return [("", attr) for attr in condition_attributes]
        try:
            # resolves to ordered (property, value) pairs;
            # ifndef gets the per-property complement
            return self.config.resolve_expression(operator, condition_attributes)
        except EmptyComplementError as e:
            # an ifndef excluding every value of its property cannot be
            # represented as roles: DITA filtering includes by default and
            # needs at least one value to exclude. Treated like an unknown
            # attribute: left unchanged with an UNSUPPORTED entry, NOT
            # silently dropped - the author expects the ifndef to work.
            # The fix is in the configuration: give the property at least
            # one more value (it may be one never used in builds).
            message = (f"ifndef expression {expression} excludes every value of "
                       f"property '{e.property}' - DITA filtering includes by default "
                       f"and needs at least one value to exclude; define another value "
                       f"for the property. Left unchanged")
            logger.warning(f"ifndef expression {expression} at line {start_line.id} "
                           f"excludes every value of property '{e.property}' - unsupported, left unchanged")
            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, message)
            if self.lint:
                # linting with a configuration: report but still classify
                return [("", attr) for attr in condition_attributes]
            return None
        except UnknownAttributeError as e:
            logger.warning(f"ifdef/ifndef expression {expression} uses undefined value '{e.attribute}' - unsupported, line {start_line.id}")
            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                 f"ifdef/ifndef expression {expression} uses undefined value '{e.attribute}'")
            if self.lint:
                # linting with a configuration: report but still classify
                return [("", attr) for attr in condition_attributes]
            return None
        except MixedPropertiesError as e:
            # mixing properties in one expression has no clean rendering
            if self.lint:
                # in lint mode this is reported but not fatal
                logger.warning(f"ifdef/ifndef expression {expression} at line {start_line.id} "
                               f"mixes attributes from several properties")
                self.cond_logger.log(Severity.FATAL, start_line.id, None,
                                     f"ifdef/ifndef expression {expression} mixes attributes "
                                     f"from several properties ({', '.join(e.properties)})")
                return [("", attr) for attr in condition_attributes]
            raise ConfigError(
                f"ifdef/ifndef expression {expression} at line {start_line.id} "
                f"mixes attributes from several properties ({', '.join(e.properties)}) "
                f"- this cannot be represented as roles")

    def _detect_nested(self, start_line: Line, end_line: Line) -> Optional[Set[int]]:
        """Check the body of the conditional (from the RAW line after its
           start marker to the line before its end marker) for conditionals
           nested inside it. Returns None if nothing is nested, otherwise
           the set of the nested conditionals' endif ids (nested single-line
           conditionals have no endif to collect; the set may be empty).
           Purely a detector - it does not log and does not judge: the
           nested conditionals themselves are scanned and judged (or
           rejected) in their own iterations, and the cascade pass at the
           end of _make_map handles anything left raw.
           NOTE: the walk deliberately starts at the raw line after the ifdef,
           NOT at the classification first content line - the skip loops have
           already advanced that past nested markers at the start of the
           body, which is exactly where nesting is most likely."""
        result = set()
        found = False
        start_idx = self.parsed.index(self.parsed.next_line(start_line))
        end_idx = self.parsed.index(self.parsed.previous_line(end_line))
        if end_idx < start_idx:
            raise RuntimeError(f"_detect_nested called with start_idx {start_idx} > end_idx {end_idx}")
        idx = start_idx
        while idx <= end_idx:
            line = self.parsed.lines[idx]
            if (line.state_stack.top().type == StateType.CONDITIONAL and
                line.state_stack.top().subtype != StateSubtype.END):
                found = True
                if line.state_stack.top().subtype != StateSubtype.SINGLE_LINE:
                    result.add(line.state_stack.top().get("end_line"))
            idx += 1
        return result if found else None


    def _single_line_unsupported_reason(self, content: str, line: Line) -> Optional[str]:
        """Return why a single-line conditional cannot be wrapped in an
           inline span (for the log message), or None if it can.
           NOTE: content is the bracket content as captured by
           parse_conditional - on a line ending with ']' it runs to the
           LAST ']' (asciidoctor's rule, since 39aa808), so bracketed
           constructs arrive complete: '[source,bash]',
           'include::file.adoc[]' and so on."""
        # any table, supported or not (unsupported tables are already
        # rejected earlier with the verbatim blocks, but check both anyway)
        if (line.state_stack.top_by_type_and_subtype(StateType.DELIMITED_BLOCK,
                                                     StateSubtype.TABLE_SUPPORTED) or
            line.state_stack.top_by_type_and_subtype(StateType.DELIMITED_BLOCK,
                                                     StateSubtype.TABLE_UNSUPPORTED)):
            return "inside a table"
        if regexes.ATTRIBUTE_DEFINITION.match(content):
            return "contains an attribute entry"
        if regexes.LIST_ITEM.match(content):
            return "contains a list item"
        if regexes.SECTION_HEADER.match(content):
            return "contains a section header"
        if regexes.get_delimiter_info(content):
            return "contains a block delimiter"
        # the parser's own line-comment rule (see the line comment check
        # in lineparser): '//' followed by a NON-SLASH character or end of
        # content. '///y' is paragraph text, not a comment - asciidoctor
        # renders ifdef::a[///y] as the text '///y' (verified), and the
        # parser's test_three_slash_line_is_content pins the line rule
        if content.startswith("//") and (len(content) == 2 or content[2] != "/"):
            return "contains a line comment"
        if content.strip() == "+":
            return "contains a list continuation"
        if re.match(r"\[.*\]\s*$", content):
            return "contains block attributes"
        if re.match(r"\.[^\s.]", content):
            return "contains a block title"
        # block macros and directives (include::, image:: ...); the closing
        # bracket may or may not be part of the captured content
        if re.match(r"[A-Za-z0-9_-]+::\S*\[", content):
            return "contains a block macro or directive"
        return None

    def _make_map(self):
        idx = 0
        end_ids_unsupported = set()
        # endifs of SUPPORTED conditionals whose bodies the scan walked
        # into. NOTE: despite the name, the entries are the ENCLOSING
        # (outer) conditionals' endifs, not the nested inners' - every
        # walk-in path registers its own endif here in the same breath as
        # the walk-in decision (inners are either jumped past, or walked
        # into and registered, by their own iterations). The name refers
        # to the FEATURE that creates the entries, not to whose endifs
        # they are. Each registered endif is re-encountered later in the
        # same walk and must be skipped silently. Kept separate from
        # end_ids_unsupported, which serves its original purpose only -
        # silencing endifs whose ifdef was judged unsupported.
        end_ids_nested = set()
        while idx < len(self.parsed.lines):
            start_line: Line = self.parsed.lines[idx]

            logger.debug(f"Processing line index {idx}, id {start_line.id}")

            top_state = start_line.state_stack.top()
            if top_state.type != StateType.CONDITIONAL:
                # not a conditional marker line: step past it one line at a
                # time. The scan may be INSIDE a conditional's body here -
                # walking through bodies (not jumping) is what lets nested
                # conditionals get their own classification iterations.
                idx+=1
                continue

            logger.debug(f"  Found conditional at line {start_line.id}")

            # at this point the line at idx is a conditional

            # if the conditional is inside a verbatim delimited block or an
            # unsupported (non-PSV) table, it is unsupported
            # NOTE: both subtypes must be checked - the parser treats them as
            # one opaque category (see the verbatim-continuation check in
            # lineparser), but this check originally tested VERBATIM only,
            # so conditionals inside CSV/TSV tables were not rejected here
            # and their markers were silently stripped downstream
            delim_state = start_line.state_stack.top_by_type(StateType.DELIMITED_BLOCK)
            if delim_state:
                if delim_state.subtype in [StateSubtype.VERBATIM,
                                           StateSubtype.TABLE_UNSUPPORTED]:
                    # an endif whose matching start was already rejected above is
                    # not a new finding - skip it silently instead of logging the
                    # same rejection twice (the END handling further below would
                    # do this dedup, but this check runs first)
                    if (top_state.subtype == StateSubtype.END and
                            start_line.id in end_ids_unsupported):
                        idx+=1
                        continue
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "conditional inside a verbatim block or an unsupported table")
                    if ( end_id := top_state.get("end_line") ):
                        end_ids_unsupported.add(end_id)
                    idx+=1
                    continue

            # a single-line conditional (ifdef::attr[content]) is its own thing:
            # no endif is involved, so process it before any endif-related logic
            if top_state.subtype == StateSubtype.SINGLE_LINE:
                logger.debug(f"  Found single-line conditional at line {start_line.id}")
                # processing wraps the content in an inline span, which
                # destroys block-level syntax (verified against asciidoctor:
                # every case below renders as literal text or merges into the
                # surrounding paragraph/list item); such a conditional is
                # unsupported and left unchanged
                if (reason := self._single_line_unsupported_reason(top_state.get("content"),
                                                                   start_line)):
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                         f"Single-line conditional {reason} - left unchanged")
                    idx+=1
                    continue
                self.cond_logger.log(Severity.DISCOURAGED, start_line.id, None, "Single-line conditional")
                condition_values = self._resolve_values(top_state.get("operator"),
                                                        top_state.get("expression"),
                                                        start_line)
                if condition_values is None:
                    idx+=1
                    continue
                # nested-support: a single-line conditional inside another
                # one - same bounded rules as block conditionals (enclosing
                # must be BLOCKS, properties disjoint), same composition
                if self.conditionals:
                    enclosing = [c for c in self.conditionals
                                 if c.start_id < start_line.id and c.end_id > start_line.id]
                    if enclosing:
                        if any(c.type != ConditionalType.BLOCKS for c in enclosing):
                            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                                 "Conditional is nested inside a non-block "
                                                 "conditional - left unchanged")
                            idx+=1
                            continue
                        my_properties = {prop for prop, _ in condition_values}
                        enclosing_properties = {prop for c in enclosing for prop, _ in c.values}
                        if my_properties & enclosing_properties:
                            shared = ", ".join(sorted(my_properties & enclosing_properties))
                            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                                 f"Conditional is nested inside a conditional using "
                                                 f"the same property ({shared}) - roles would compose "
                                                 f"into OR where nesting means AND - left unchanged")
                            idx+=1
                            continue
                        for c in enclosing:
                            condition_values = (c.values +
                                                [p for p in condition_values
                                                 if p not in c.values])
                cond = Conditional(type = ConditionalType.SINGLE_LINE,
                                   start_id = start_line.id,
                                   end_id = start_line.id,
                                   values = condition_values,
                                   first_content_id = start_line.id,
                                   last_content_id = start_line.id)
                self.conditionals.append(cond)
                idx+=1
                continue

            # if it is an end, we somehow did not see the start, output a warning
            # ...except if this is the end of an unsupported conditional, or of a
            # supported conditional whose body was walked into (nested case),
            # just skip it silently
            if top_state.subtype == StateSubtype.END:
                if not start_line.id in end_ids_unsupported and not start_line.id in end_ids_nested:
                    logger.debug(f"  Unmatched END conditional")
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "endif encountered with no pair")
                else:
                    logger.debug(f"  Skipping END of unsupported or nested-outer conditional")
                idx+=1
                continue

            # if it is an ifeval, it is not supported
            operator = top_state.get("operator")
            if operator == "ifeval":
                logger.debug(f"  Skipping ifeval (unsupported)")
                self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "ifeval condition")
                if (end_line_id := top_state.get("end_line")):
                    end_ids_unsupported.add(end_line_id)
                idx+=1
                continue

            # parse the expression and resolve the values now
            expression = top_state.get("expression")
            logger.debug(f"  Processing {operator}::{expression}[], line {start_line.id}")
            condition_values = self._resolve_values(operator, expression, start_line)
            if condition_values is None:
                if (end_line_id := top_state.get("end_line")):
                    end_ids_unsupported.add(end_line_id)
                idx+=1
                continue

            # nested-support: this conditional may be INSIDE another one.
            # The enclosing conditionals were classified earlier in the
            # scan (it met them first and did not jump over their bodies),
            # so they are in self.conditionals. Bounded rules:
            # - every enclosing conditional must be BLOCKS - only a
            #   block-shaped outer composes safely with inner marks;
            # - the properties along the nesting chain must be disjoint:
            #   several properties are AND in a role, several values of
            #   one property are OR, so same-property nesting would
            #   compose into OR where AND is meant;
            # - otherwise the values are COMPOSED with the enclosing
            #   ones (enclosing first), expressing the AND of the
            #   conditions. Depth 3+ composes naturally: each enclosing
            #   conditional was itself composed when classified.
            my_end_id = top_state.get("end_line")
            # a None/-1 end (unmatched ifdef) is rejected just below as
            # FORMAT "no endif"; this guard only keeps the containment
            # lookup from running first - with -1 it would match every
            # earlier conditional as enclosing and log bogus nested
            # entries ahead of the real rejection
            if my_end_id is not None and my_end_id != -1:
                enclosing = [c for c in self.conditionals
                             if c.start_id < start_line.id and c.end_id > my_end_id]
                if enclosing:
                    if any(c.type != ConditionalType.BLOCKS for c in enclosing):
                        self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, my_end_id,
                                             "Conditional is nested inside a non-block "
                                             "conditional - left unchanged")
                        end_ids_unsupported.add(my_end_id)
                        idx = self.parsed.index(self.parsed.line_by_id(my_end_id)) + 1
                        continue
                    my_properties = {prop for prop, _ in condition_values}
                    enclosing_properties = {prop for c in enclosing for prop, _ in c.values}
                    if my_properties & enclosing_properties:
                        shared = ", ".join(sorted(my_properties & enclosing_properties))
                        self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, my_end_id,
                                             f"Conditional is nested inside a conditional using "
                                             f"the same property ({shared}) - roles would compose "
                                             f"into OR where nesting means AND - left unchanged")
                        end_ids_unsupported.add(my_end_id)
                        idx = self.parsed.index(self.parsed.line_by_id(my_end_id)) + 1
                        continue
                    for c in enclosing:
                        condition_values = (c.values +
                                            [p for p in condition_values
                                             if p not in c.values])



            # subtype is START at this point, so an end line should be present
            end_line_id = top_state.get("end_line")
            if (end_line_id is None) or (end_line_id == -1):
                self.cond_logger.log(Severity.FORMAT, start_line.id, None, "conditional with no endif line found - skipped")
                idx += 1
                continue
            end_line = self.parsed.line_by_id(end_line_id)



            # if the delimited block stack situation is different, unsupported
            # Compare only stable attributes (delimiter, block_start_line) not mutable ones (column_count, etc)
            start_delim = start_line.state_stack.until_delim_or_root().top()
            end_delim = end_line.state_stack.until_delim_or_root().top()

            # Check if they're in the same delimited block context
            blocks_differ = False
            if start_delim.type == StateType.ROOT and end_delim.type == StateType.ROOT:
                blocks_differ = False  # both at root, same context
            elif start_delim.type == StateType.ROOT or end_delim.type == StateType.ROOT:
                blocks_differ = True  # one at root, one in block - different contexts
            else:
                # Both are delimited blocks - compare delimiter and block_start_line
                if (start_delim.get("delimiter") != end_delim.get("delimiter") or
                    start_delim.get("block_start_line") != end_delim.get("block_start_line")):
                    blocks_differ = True

            if blocks_differ:
                logger.debug(f"  Skipping (crosses delimited block boundary)")
                self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id, "lines are in different delimited block positions")
                end_ids_unsupported.add(end_line_id)
                idx+=1
                continue

            # check what is in the PREVIOUS non-blank line
            # (note the two bugs this fixes: the condition compared the bound
            #  method object (missing parentheses), so the loop never ran and
            #  blank lines were not skipped; and the body re-queried
            #  previous_line(start_line) - the SAME line - so fixing the
            #  condition alone would have hung; it must walk back from
            #  prev_line itself)
            prev_line = self.parsed.previous_line(start_line)
            while prev_line and prev_line.content.strip()=="":
                prev_line = self.parsed.previous_line(prev_line)
            if prev_line: # note it might be None in case the conditional starts on line 1
                prev_line_top_state = prev_line.state_stack.top()
                # if it is a block attribute line - no support; 
                #  for a block title line it is only "no support" if the first line starts a block
                if prev_line_top_state.type == StateType.BLOCK_PREFIX:
                    if prev_line_top_state.subtype == StateSubtype.BLOCK_ATTRIBUTES:
                        self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "[Block attributes] immediately before conditional")
                        end_ids_unsupported.add(end_line_id)
                        idx+=1
                        continue
                    if prev_line_top_state.subtype == StateSubtype.BLOCK_TITLE:
                        # the first CONTENT line, not the raw next line: a
                        # blank (or comment/attribute entry) between the
                        # ifdef and the block does not break the title's
                        # binding (verified against asciidoctor 2.0.26 -
                        # a block title persists over blank lines), so the
                        # guard must see the block through such lines
                        next_line = self.parsed.next_content_line(start_line)
                        # next_content_line returns None when there is no
                        # content line from the ifdef to the end of the
                        # document (empty/blanks-only/comments-only/
                        # attributes-only body): then there is no block to
                        # cut the title from, and the body is rejected by
                        # the empty-conditional and content walks below
                        if (next_line is not None and
                                next_line.state_stack.top().type == StateType.DELIMITED_BLOCK):
                            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Conditional cuts .BlockTitle off delimited block")
                            end_ids_unsupported.add(end_line_id)
                            idx+=1
                            continue
        
            # get the first and last lines within the conditioned block, first check for empty
            first_line = self.parsed.next_line(start_line)
            if first_line == end_line:
                self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Empty conditional")
                # just skip past the end
                idx = self.parsed.index(end_line)+1
                continue

            # skip what is not content at all (blank lines ARE content)
            # NOTE: BLOCK_PREFIX (block attributes / block title lines) was
            # deliberately REMOVED from this skip list: a prefix is not
            # transparent - it binds to the block that follows it, so a
            # conditional body starting with a prefix must be handled by the
            # BLOCKS walk (which merges the role into the prefix line) or
            # left unsupported, not treated as if the prefix were not there.
            # If a real-life document surfaces that needs prefix skipping
            # here, revisit this decision.
            failout = False
            while True:
                if (not first_line) or (first_line.id == end_line.id):
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Conditional with no content")
                    failout = True
                    break
                if not first_line.state_stack.top().type in [StateType.CONDITIONAL,
                                                                   StateType.LINE_COMMENT]:
                    # also check for block comment
                    if not ((first_line.state_stack.top().type == StateType.DELIMITED_BLOCK) and
                            (first_line.state_stack.top().get("delimiter")[0] == "/")):
                            break
                first_line = self.parsed.next_line(first_line)
            if failout:
                # just skip past the end
                idx = self.parsed.index(end_line)+1
                continue

            # find first NON BLANK line (which is also content)
            # (BLOCK_PREFIX removed from the skip list here too - see the
            #  note at the first skip loop above)
            first_non_blank_line = first_line
            failout = False
            while True:
                if (not first_non_blank_line) or (first_non_blank_line.id == end_line.id):
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Conditional with no content except blank lines")
                    failout = True
                    break
                if first_non_blank_line.content.strip() != "":
                    if not first_non_blank_line.state_stack.top().type in [StateType.CONDITIONAL,
                                                                    StateType.LINE_COMMENT]:
                        # also check for block comment
                        if not ((first_non_blank_line.state_stack.top().type == StateType.DELIMITED_BLOCK) and 
                                (first_non_blank_line.state_stack.top().get("delimiter")[0] == "/")):
                                break
                first_non_blank_line = self.parsed.next_line(first_non_blank_line)
            if failout:
                # just skip past the end
                idx = self.parsed.index(end_line)+1
                continue

            # attribute entries are non-content too: a body of nothing but
            # attribute entries (plus blanks/comments) is unsupported and left
            # unchanged. Previously it was classified as BLOCKS, processing
            # placed no role, and the markers were silently removed, making
            # the attributes unconditional. This is a separate walk (not an
            # extra type in the loop above) because first_non_blank_line is
            # reused by the table-row classification below.
            # (None guards as in the loops above, in case end_line is never met)
            content_line = first_non_blank_line
            while content_line and (content_line.id != end_line.id):
                content_line_top_state = content_line.state_stack.top()
                if (content_line.content.strip() != "" and
                    content_line_top_state.type not in [StateType.CONDITIONAL,
                                                        StateType.LINE_COMMENT,
                                                        StateType.ATTRIBUTE_DEFINITION] and
                    not ((content_line_top_state.type == StateType.DELIMITED_BLOCK) and
                         (content_line_top_state.get("delimiter")[0] == "/"))):
                    break
                content_line = self.parsed.next_line(content_line)
            if (not content_line) or (content_line.id == end_line.id):
                self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None,
                                     "Conditional with no content except blank lines, comments and attribute entries")
                # just skip past the end
                idx = self.parsed.index(end_line)+1
                continue



            last_line = self.parsed.previous_line(end_line)
            # note that first_line and last_line CAN be the same, the subsequent logic should be robust to this
            first_line_top_state = first_line.state_stack.top()
            # the boundary checks below (single list item, breaking boundary)
            # must see through trailing line comments and attribute entries:
            # asciidoctor treats them as transparent, so a paragraph or list
            # item merges across them (verified against asciidoctor 2.0.26).
            # Blank lines and comment BLOCKS stop the walk - both genuinely
            # end a paragraph (also verified) - and their own state is used,
            # giving a clean boundary. Reading the raw last line instead made
            # a conditional ending mid-paragraph behind a comment look like a
            # clean block boundary, and the whole-paragraph role then covered
            # unconditional lines after the endif.
            # The walk cannot run off the start: a content line inside the
            # body (found above) is never transparent and bounds it.
            last_line_top_state = self.parsed.previous_content_line(
                last_line, skip_blank=False, skip_comment_blocks=False).state_stack.top()

            # nested conditionals: nesting is ALLOWED. The scan does not
            # reject the outer, and every classification branch walks into
            # the body when nesting is present (BLOCKS unconditionally), so
            # inner conditionals get their own classification iterations in
            # the same forward walk. The scan loop carries no outer-state
            # across iterations: each conditional's classification reads
            # only its own region's line states, which the parser fixed
            # before this scan ran. Re-encountered endifs are silenced via
            # end_ids_nested (supported outers whose bodies were walked
            # into) or end_ids_unsupported (rejected conditionals) - each
            # set keeps its own purpose.
            # The bounded rules are enforced at the INNER's classification
            # (see the composition block after _resolve_values): every
            # enclosing conditional must be BLOCKS, and the properties
            # along the chain must be disjoint. A rejected inner is left
            # unchanged while its outer still processes - a deliberate
            # verdict (the raw inner stays as a live directive inside the
            # outer's marks; both gates apply; the author is warned by the
            # inner's UNSUPPORTED entry) - see CODE-NESTED.md, accepted
            # states. _detect_nested itself only decides whether to walk
            # into the body; it neither logs nor judges.
            nested_end_ids = self._detect_nested(start_line, end_line)

            # find the last non-blank CONTENT line, skipping blank lines, line
            # comments, attribute entries and comment blocks - important for
            # evaluating partials, and for placing the closing markup (the
            # closing '#' of an inline span is appended to this line, so a
            # trailing comment or attribute entry must not be it).
            # This used to be a local blanks-only walk (with a "Conditional of
            # blanks" failout that was already unreachable - a body with no
            # non-blank line is rejected above), which could land on a trailing
            # comment or attribute entry; that was the old TODO here.
            last_non_blank_line = self.parsed.previous_content_line(last_line)
            if (last_non_blank_line is None or
                    self.parsed.compare_positions(last_non_blank_line, first_line) < 0 or
                    self.parsed.compare_positions(last_non_blank_line, end_line) >= 0):
                # cannot happen: the content line found above is inside the
                # body and bounds the walk - but a last content line outside
                # the region would doom the loops below (markup placed on
                # lines foreign to this conditional), so fail loudly instead
                self.cond_logger.log(Severity.BUG, start_line.id, None,
                                     "last content line is not inside the conditional")
                idx = self.parsed.index(end_line)+1
                continue

            # for several cases we want to know the next line after the conditional ends
            # (that is not a conditional or attribute line or comment or blank)
            # note the line might not even exist (end of file)
            # NOTE the double call: next_content_line returns the given line
            # as-is if it is already content, so the next_line hop is what
            # establishes "strictly after the endif" - see the fuller comment
            # in process_conditionals
            next_line = self.parsed.next_content_line(self.parsed.next_line(end_line))
            if next_line:
                next_line_state_stack = next_line.state_stack.duplicate()
            else:
                next_line_state_stack = None # Fail loudly if we didn't check next_line exists

            
            # process a conditional inside a (supported) table
            if first_non_blank_line.state_stack.top().type == StateType.IN_TABLE:
                logger.debug(f"line {start_line.id}: IN_TABLE")

                is_supported = False
                # check if the first non-blank line is a row boundary with nothing before it

                if ((first_non_blank_line.state_stack.top().subtype == StateSubtype.ROW_BOUNDARY) and
                    (first_non_blank_line.state_stack.top().get("has_content_before") == False)):

                    logger.debug(f"line {start_line.id}: starts at correct row boundary")


                    # check if the next line after the conditional is either a row boundary with nothing before it,
                    # or else ends the table
                    if next_line_state_stack:

                        # assume we are inside the same table because that was already checked for 
                        if (((next_line_state_stack.top().type,next_line_state_stack.top().subtype) ==
                            (StateType.IN_TABLE,StateSubtype.ROW_BOUNDARY)) and 
                            next_line_state_stack.top().get("has_content_before") == False):
                                is_supported = True
                                logger.debug(f"line {start_line.id}: ends at correct row boundary")


                        if ((next_line_state_stack.top().type,next_line_state_stack.top().subtype) ==
                                (StateType.DELIMITED_BLOCK,StateSubtype.END)):
                            is_supported = True
                            logger.debug(f"line {start_line.id}: ends at table end")


                if is_supported:
                    logger.debug(f"  Classified as TABLE_ROWS: lines {start_line.id}-{end_line_id}")
                    cond = Conditional(type = ConditionalType.TABLE_ROWS,
                                        start_id = start_line.id,
                                        end_id = end_line_id,
                                        values = condition_values,
                                        first_content_id = first_line.id,
                                        last_content_id = last_non_blank_line.id)
                    self.conditionals.append(cond)
                    if nested_end_ids is not None:
                        # nested-support: walk into the body so the inner
                        # conditionals are reached and rejected there (the
                        # enclosing-type check in their own iterations);
                        # this conditional itself still processes
                        end_ids_nested.add(end_line_id)
                        idx += 1
                    else:
                        idx = self.parsed.index(end_line)+1
                    continue
                else:
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Conditional in a table that does not contain only whole rows")
                    end_ids_unsupported.add(end_line_id)
                    idx+=1
                    continue 

            # a conditional starting on a + joiner cannot be rendered: a
            # span-wrapped + is no longer a joiner, so the continuation
            # breaks in every build and a literal '+' shows up in the text
            # (verified by rendering). The joiner is plumbing: the content
            # it attaches is what decides whether it can be conditioned,
            # so the author must condition them together - or not at all.
            # (This is the case the TODO at the partial gate below used
            # to anticipate.)
            if (first_line_top_state.type == StateType.LIST_ITEM and
                    first_line_top_state.subtype == StateSubtype.JOINER):
                self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id,
                                     "Conditional wraps a list continuation joiner (+) - "
                                     "condition the joiner together with the content it attaches")
                end_ids_unsupported.add(end_line_id)
                idx += 1
                continue

            # Process a partial that is clearly a partial from the start side
            # So mid-paragraph or mid-list-item
            if (((first_line_top_state.type,first_line_top_state.subtype) ==
                 (StateType.PARAGRAPH, StateSubtype.NORMAL)) or (
                     first_line_top_state.type == StateType.LIST_ITEM and
                     not first_line_top_state.subtype in [StateSubtype.FIRST_LINE,
                                                          StateSubtype.TERMINATED,
                                                           StateSubtype.JOINED_DELIMITED_BLOCK ])):
                 # TODO ending on a joiner (text, then +) is unsupported here via the
                 # state comparison below; starting on a joiner is rejected above with
                 # a specific message. Maybe add some way to condition joiners someday.

                 # this works as a partial if the last non-blank line has the exact same state
                 if first_line.state_stack == last_non_blank_line.state_stack :
                    logger.debug(f"  Classified as PARTIAL: lines {start_line.id}-{end_line_id}")
                    self.cond_logger.log(Severity.DISCOURAGED, start_line.id, end_line_id, "conditionalized lines are a part of a paragraph/block")
                    cond = Conditional(type = ConditionalType.PARTIAL,
                                        start_id = start_line.id,
                                        end_id = end_line_id,
                                        values = condition_values,
                                        first_content_id = first_line.id,
                                        last_content_id = last_non_blank_line.id)
                    self.conditionals.append(cond)
                    if nested_end_ids is not None:
                        # nested-support: walk into the body so the inner
                        # conditionals are reached and rejected there; this
                        # conditional itself still processes
                        end_ids_nested.add(end_line_id)
                        idx += 1
                    else:
                        idx = self.parsed.index(end_line)+1
                    continue
                 else:
                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Conditional starts mid-paragraph/list item and includes several items")
                    end_ids_unsupported.add(end_line_id)
                    idx+=1
                    continue 

            # now the special versions that start exactly on a list item start
            # and the last line is still in the same item and is not blank
            # they are special because they can lead into the grouped special case
            # we also detect the group special case here
            if (((first_line_top_state.type,first_line_top_state.subtype) == 
                (StateType.LIST_ITEM, StateSubtype.FIRST_LINE)) and 
                (last_line_top_state == first_line_top_state)): 

                # we already know the last conditioned line is in this same list item
                # now we want to know if the next line
                # (that is not a conditional or attribute line or comment or blank)
                # is parsed as a part of this same list item
                # note the line might not even exist (end of file) in which cases this is
                # a complete list item
                # REMOVED AS A DUPLICATE: this recomputed next_line with the
                # exact expression already used above (before the classification
                # branches); nothing between there and here mutates the document,
                # so the value is identical. next_line_state_stack was already
                # being reused here. Commented out rather than deleted for an
                # easy step-back if this ever turns out to matter.
                #next_line = self.parsed.next_content_line(self.parsed.next_line(end_line))

                part_start_list_item = False

                if next_line:
                    next_line_state_stack_copy = next_line_state_stack.duplicate()
                    test_state = next_line_state_stack_copy.pop()
                    if test_state.type == StateType.DELIMITED_BLOCK: # this one might be on top of the list item
                        test_state = next_line_state_stack_copy.pop()
                    if test_state.type == StateType.LIST_ITEM:
                        if test_state.get("item_start_line") == first_line_top_state.get("item_start_line"):
                            part_start_list_item = True

                if not part_start_list_item:
                    logger.debug(f"  Classified as SINGLE_LIST_ITEM: lines {start_line.id}-{end_line_id}")
                    cond = Conditional(type = ConditionalType.SINGLE_LIST_ITEM,
                                        start_id = start_line.id,
                                        end_id = end_line_id,
                                        values = condition_values,
                                        first_content_id = first_line.id,
                                        last_content_id = last_non_blank_line.id)
                    self.conditionals.append(cond)
                    if nested_end_ids is not None:
                        # nested-support: walk into the body so the inner
                        # conditionals are reached and rejected there; this
                        # conditional itself still processes
                        end_ids_nested.add(end_line_id)
                        idx += 1
                    else:
                        idx = self.parsed.index(end_line)+1
                    continue
                # we do have a partial start of list item - work out if there are grouped versions
                # a group must have strictly no lines in between conditionals
                # this allows us a backward pass on self.conditionals with strict criteria
                # A group forms ONLY when a + joiner immediately follows the last
                # conditional: the shared continuation is what makes the members
                # one step with variant starts. Plain unconditional text
                # continuing the item (same item, no joiner) means a partially
                # conditionalized step: that is a PART_START, and the earlier
                # conditional steps stay separate steps of their own.
                group = False
                if (next_line.state_stack.top().type == StateType.LIST_ITEM and
                        next_line.state_stack.top().subtype == StateSubtype.JOINER):
                    # if the conditional is the first line of the document there is
                    # no previous line - and no possible group before it either,
                    # so use a sentinel no conditional end_id can match
                    prev_cond_line = self.parsed.previous_line(start_line)
                    potential_last_line_id = prev_cond_line.id if prev_cond_line else None
                    for cond_idx in range(len(self.conditionals)-1,-1,-1):
                        if self.conditionals[cond_idx].end_id != potential_last_line_id:
                            break
                        if self.conditionals[cond_idx].type != ConditionalType.SINGLE_LIST_ITEM:
                            break
                        # group members must share the same list marker: group
                        # processing rewrites member lines assuming one marker
                        # (it raises on mismatch), so adjacent differently-marked
                        # items must not be grouped - they process independently
                        candidate_marker = self.parsed.line_by_id(
                            self.conditionals[cond_idx].first_content_id).state_stack.top().get("marker")
                        if candidate_marker != first_line_top_state.get("marker"):
                            break
                        group = True
                        self.conditionals[cond_idx].type = ConditionalType.GROUP_START_LIST_ITEM
                        # the next earlier member must end just before THIS member
                        # starts, so move the expected end to the line before the
                        # promoted member's start. Without this move, every
                        # candidate was compared against the line before the
                        # CURRENT conditional's start, so only the immediately
                        # previous member could ever match - groups stopped at
                        # two members no matter how many were adjacent.
                        member_start_line = self.parsed.line_by_id(
                            self.conditionals[cond_idx].start_id)
                        prev_member_line = self.parsed.previous_line(member_start_line)
                        potential_last_line_id = prev_member_line.id if prev_member_line else None
                if group:
                    type = ConditionalType.GROUP_START_LIST_ITEM
                else:
                    type = ConditionalType.PART_START_LIST_ITEM

                logger.debug(f"  Classified as {type.name}: lines {start_line.id}-{end_line_id}")
                self.cond_logger.log(Severity.DISCOURAGED, start_line.id, end_line_id, "conditionalized lines are a part of a list item")
                cond = Conditional(type = type,
                    start_id = start_line.id,
                    end_id = end_line_id,
                    values = condition_values,
                    first_content_id = first_line.id,
                    last_content_id = last_non_blank_line.id)
                self.conditionals.append(cond)
                if nested_end_ids is not None:
                    # nested-support: walk into the body so the inner
                    # conditionals are reached and rejected there; this
                    # conditional itself still processes
                    end_ids_nested.add(end_line_id)
                    idx += 1
                else:
                    idx = self.parsed.index(end_line)+1
                continue

            # At this point we should be at the start of a block/paragraph/list item
            # we need to work out if the end is a clean division (or EOF)
            # if it is we have a standard blockwise conditional 
            # (unless sections throw a wrench in the machinery of course)
            breaking_boundary = False
            if last_line_top_state.type == StateType.PARAGRAPH and next_line:
                if (next_line_state_stack.top().type == StateType.PARAGRAPH and
                    next_line_state_stack.top().subtype != StateSubtype.FIRST_LINE):
                    breaking_boundary = True
            elif last_line_top_state.type == StateType.LIST_ITEM and next_line:
                # work out if the next line is in the same list item
                # note that the next line might start a delimited block inside this list item
                next_line_state_stack_copy = next_line_state_stack.duplicate()
                test_state = next_line_state_stack_copy.pop()
                if test_state.type == StateType.DELIMITED_BLOCK: # this one might be on top of the list item
                    test_state = next_line_state_stack_copy.pop()
                if test_state.type == StateType.LIST_ITEM:
                    if test_state.get("item_start_line") == first_line_top_state.get("item_start_line"):
                        breaking_boundary = True

            if not breaking_boundary:
                # normal block style conditional
                logger.debug(f"  Classified as BLOCKS: lines {start_line.id}-{end_line_id}")
                # walk to detect:
                # - incomplete sections
                # - module title
                # abstract role
                # if procedure, predefined block titles
                start_idx = self.parsed.index(start_line)
                end_idx = self.parsed.index(end_line)
                check_idx = start_idx
                failout = False
                fixed_header_found = False
                fixed_header_text = None
                section_level = -2 # -2 not yet detected, -1 not a section, otherwise level
                while check_idx <= end_idx:
                    line = self.parsed.lines[check_idx]
                    if section_level == -2:
                        if line.content.strip() != "":
                            if not line.state_stack.top().type in [StateType.CONDITIONAL, 
                                                                   StateType.BLOCK_PREFIX,
                                                                   StateType.LINE_COMMENT]:
                                # also check for block comment
                                if not ((line.state_stack.top().type == StateType.DELIMITED_BLOCK) and 
                                        (line.state_stack.top().get("delimiter")[0] == "/")):
                                    # this is the first encountered line that matters
                                    # if it is a section header, this sets the minimum header level supported
                                    # if it is not a section header, no sections are supported
                                    if line.state_stack.top().type == StateType.SECTION_HEADER:
                                        section_level = line.state_stack.top().get("level")
                                    else:
                                        section_level = -1
                                    # we continue processing this line normally, but we check if the main title is caught
                                    if section_level == 1:
                                        failout = True
                                        self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id, "conditional includes the module title")

                    if line.state_stack.top().type == StateType.SECTION_HEADER:
                        if section_level == -1:
                            failout = True
                            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id, f"includes a section header at line {line.id} but does not start with a section header")
                        elif line.state_stack.top().get("level") < section_level:
                            failout = True
                            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id, f"includes a section header at line {line.id} but start with a section header of a higher level")
                        else:
                            # this is a valid conditioned section IF it fits inside the conditionalized part entirely
                            cond_end_line_id = line.state_stack.top().get("end_line")
                            try:
                                comparison = self.parsed.compare_positions(cond_end_line_id,end_line)
                                if comparison > 0:
                                    failout = True
                                    self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id, f"includes a section header at line {line.id} and the section is not fully inside the conditional")
                            except Exception as e:
                                      failout = True
                                      self.cond_logger.log(Severity.BUG, line.id, None, "error processing section header")

                    if line.state_stack.top().type == StateType.BLOCK_PREFIX:
                        if line.state_stack.top().subtype == StateSubtype.BLOCK_ATTRIBUTES:
                            # check for abstract
                            if regexes.ROLE_ABSTRACT.search(line.content):
                                failout = True
                                self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id, "conditional includes a short description")
                        if line.state_stack.top().subtype == StateSubtype.BLOCK_TITLE and self.parsed.is_procedure:
                            # fixed block titles in a procedure: record for the
                            # entire-section check below the walk (a conditional
                            # MAY contain them when it wraps entire fixed
                            # sections)
                            if _is_fixed_procedure_title(line.content):
                                fixed_header_found = True
                                if fixed_header_text is None:
                                    fixed_header_text = line.content.strip()

                    check_idx += 1

                # a fixed procedure header is inside the conditional: only
                # entire fixed sections may be conditioned. Sufficient check
                # (fixed titles delimit the fixed sections): the conditional's
                # FIRST content line is a fixed title (nothing of that section
                # is left before the wrap), and the next content line after
                # the endif is EOF or another fixed title (nothing of the last
                # section inside dangles past the endif). Any cut can only
                # manifest as non-title content after the endif. Accepted
                # wraps are processed silently - the shape is fully supported.
                if fixed_header_found:
                    first_content = self.parsed.next_content_line(start_line)
                    first_is_fixed_title = (first_content is not None and
                                            first_content.state_stack.top().type == StateType.BLOCK_PREFIX and
                                            first_content.state_stack.top().subtype == StateSubtype.BLOCK_TITLE and
                                            _is_fixed_procedure_title(first_content.content))
                    # next_line is the next content line strictly after the
                    # endif, already computed for the boundary checks above
                    next_is_fixed_title_or_eof = (next_line is None or (
                            next_line.state_stack.top().type == StateType.BLOCK_PREFIX and
                            next_line.state_stack.top().subtype == StateSubtype.BLOCK_TITLE and
                            _is_fixed_procedure_title(next_line.content)))
                    if not (first_is_fixed_title and next_is_fixed_title_or_eof):
                        failout = True
                        self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, end_line_id,
                                             f"conditional includes a fixed procedure header "
                                             f"({fixed_header_text}) but does not wrap entire fixed sections")


                if failout:
                    # mark as unsupported but continue processing to handle nested conditionals
                    end_ids_unsupported.add(end_line_id)
                    idx += 1
                    continue

                else:
                    cond = Conditional(type = ConditionalType.BLOCKS,
                                        start_id = start_line.id,
                                        end_id = end_line_id,
                                        values = condition_values,
                                        first_content_id = first_line.id,
                                        last_content_id = last_non_blank_line.id)
                    self.conditionals.append(cond)
                    # nested-support: a BLOCKS outer does not jump past its
                    # body - the scan walks into it, so any inner
                    # conditionals get their own classification iterations
                    # (processed normally, with composed values). The
                    # outer's own endif is re-encountered later in the walk
                    # and silenced via end_ids_nested (NOT
                    # end_ids_unsupported, which keeps its original meaning).
                    # Walking the body line by line is behaviorally identical
                    # to jumping when there is no nesting - non-conditional
                    # lines are skipped by the cheap top-state check.
                    end_ids_nested.add(end_line_id)
                    idx += 1
                    continue

            # the boundary is broken at the end, while we have a clean start at the start
            # this can still be a partial at the start of a paragraph
            # (valid partials at the start of a list item were handled above)
            if first_line_top_state.type == StateType.PARAGRAPH:
                if last_line_top_state.type == StateType.PARAGRAPH:
                    if last_line_top_state.get("first_line") == first_line_top_state.get("first_line"):
                        logger.debug(f"  Classified as PARTIAL (paragraph start): lines {start_line.id}-{end_line_id}")
                        self.cond_logger.log(Severity.DISCOURAGED, start_line.id, end_line_id, "conditionalized lines are a part of a paragraph/block")

                        cond = Conditional(type = ConditionalType.PARTIAL,
                            start_id = start_line.id,
                            end_id = end_line_id,
                            values = condition_values,
                            first_content_id = first_line.id,
                            last_content_id = last_non_blank_line.id)
                        self.conditionals.append(cond)
                        if nested_end_ids is not None:
                            # nested-support: walk into the body so the inner
                            # conditionals are reached and rejected there;
                            # this conditional itself still processes
                            end_ids_nested.add(end_line_id)
                            idx += 1
                        else:
                            idx = self.parsed.index(end_line)+1
                        continue       

            # if we reach this place, the conditional is not supported
            logger.debug(f"  Skipping (breaks boundary, includes multiple items)")
            self.cond_logger.log(Severity.UNSUPPORTED, start_line.id, None, "Conditional ends mid-paragraph/list item and includes several items")
            end_ids_unsupported.add(end_line_id)
            idx+=1
            continue 




                
                

                
  
        



