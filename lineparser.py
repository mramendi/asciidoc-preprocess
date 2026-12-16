from line_types import Line, State, StateType, StateSubtype, StateStack
from typing import Optional, List, Dict, Any
import logging
import re
import regexes
from regexes import DelimiterType, DelimiterInfo
from condlogger import CondLogger,Severity


logger = logging.getLogger(__name__)


class DocumentTooLargeError(Exception):
    """Raised when a document exceeds the line count the script is designed
       for (Parsed.ADDED_LINE_START) - see the check in Parsed.__init__."""


class Parsed:
    """The full parsed text of an Asciidoc module"""

    # Generation of unique IDs for lines. When processing original text, the line id should
    # be the line number. Then there is a large base for ids of additional lines.
    # IMPORTANT: there is NO guarantee of continuous or sequential line IDs in total
    # however the original lines can be acesed by original IDs - but handle skips gracefully (intercept KeyError)
    # The base is 500000: documents of that many lines or more are rejected up front
    # (DocumentTooLargeError), so for every accepted document the id jump below is
    # possible and the "did not jump" BUG entry is unreachable (a true invariant check)
    _next_line_id = 1 # for reference - this is also repeated in __init__
    ADDED_LINE_START = 500000
    last_original_id = -1
    _updating_last_original_id = True

    def _new_line_id(self) -> int:
        """Get next line ID and increment counter"""
        line_id = self._next_line_id
        self._next_line_id += 1
        return line_id

    def _original_text_processed(self):
        self._updating_last_original_id = False
        # NOTE: with the up-front document size check in __init__, this branch
        # is unreachable for accepted documents - a genuine internal invariant
        # (it used to fire as a spurious BUG entry for any document with
        # 10000+ lines, before the base was raised and the check added)
        if self._next_line_id > self.ADDED_LINE_START:
            self.cond_logger.log(Severity.BUG,self._next_line_id-1,None,"Maximum line ID too big, did not jump")
        else:
            self._next_line_id = self.ADDED_LINE_START

    # direct list-like access to lines

    def __getitem__(self, index):
          """Allow parsed[1] to access parsed.lines[1]"""
          return self.lines[index]

    def __len__(self):
          """Allow len(parsed) to work"""
          return len(self.lines)
    
    def __setitem__(self, index, value):
        """Allow parsed[5] = new_line"""
        self.lines[index] = value

    def __delitem__(self, index):
        """Allow del parsed[5]"""
        del self.lines[index]

    def __iter__(self):
        """Make iteration explicit"""
        return iter(self.lines)
    
    # work with lines in the list

    def create_line(self, content: str) -> Line:
        return Line(id=self._new_line_id(), content=content)
 

    def index(self, line: Line) -> int:
        """Find the index of a Line object. Raises ValueError if not found."""
        return self.lines.index(line)

    def insert_before(self, target_line: Line, new_line: Line):
        """Insert a new line before the target line"""
        index = self.lines.index(target_line)
        self.lines.insert(index, new_line)

    def insert_after(self, target_line: Line, new_line: Line):
        """Insert a new line after the target line"""
        index = self.lines.index(target_line)
        self.lines.insert(index + 1, new_line)

    def create_line_before(self, target_line: Line, content: str) -> Line:
        """Create a new line and insert it before the target line. Returns the created line."""
        new_line = self.create_line(content)
        self.insert_before(target_line, new_line)
        return new_line

    def create_line_after(self, target_line: Line, content: str) -> Line:
        """Create a new line and insert it after the target line. Returns the created line."""
        new_line = self.create_line(content)
        self.insert_after(target_line, new_line)
        return new_line

    def remove(self, line: Line):
        """Remove a line from the document"""
        self.lines.remove(line)


    def line_by_id(self, line_id: int) -> Line:
        """Find a Line object by its id. Raises KeyError if not found."""
        for line in self.lines:
            if line.id == line_id:
                return line
        raise KeyError(f"No line with id {line_id} found in document")

    def remove_by_id(self, line_id: int):
        """Remove a line from the document by line ID"""
        self.lines.remove(self.line_by_id(line_id))

    def compare_positions(self, line1: int | Line, line2: int | Line) -> int:
        """Compare the positions of two lines.

        Args:
            line1: Either a line ID (int) or a Line instance
            line2: Either a line ID (int) or a Line instance

        Returns:
            -1 if line1 comes before line2
             0 if they are the same line
             1 if line1 comes after line2

        Raises:
            KeyError: if either line ID does not exist in the document
        """
        # Convert IDs to Line instances if needed
        # line_by_id() will raise KeyError if an ID doesn't exist
        if isinstance(line1, int):
            line1 = self.line_by_id(line1)
        if isinstance(line2, int):
            line2 = self.line_by_id(line2)

        # Get their indices in the list
        index1 = self.lines.index(line1)
        index2 = self.lines.index(line2)

        # Compare positions
        if index1 < index2:
            return -1
        elif index1 > index2:
            return 1
        else:
            return 0


    def previous_line(self, line: Line) -> Optional[Line]:
        """Get the previous line in the document. Returns None if this is the first line.
           Raises KeyError if the line is not in the document."""
        try:
            index = self.lines.index(line)
        except ValueError:
            raise KeyError(f"Line {line.id} not found in document")

        if index == 0:
            return None
        return self.lines[index - 1]

    def next_line(self, line: Line) -> Optional[Line]:
        """Get the next line in the document. Returns None if this is the last line.
           Raises KeyError if the line is not in the document."""
        try:
            index = self.lines.index(line)
        except ValueError:
            raise KeyError(f"Line {line.id} not found in document")

        if index == len(self.lines) - 1:
            return None
        return self.lines[index + 1]

    def next_content_line(self, line: Optional[Line], skip_blank: bool = True) -> Optional[Line]:
        """Walk forward from the given line to the next CONTENT line: one that
           is not a conditional marker, line comment, or attribute definition,
           and (unless skip_blank is False) not blank. Returns None at the end
           of the document, or None if the given line itself is None.
           NOTE: if the given line is already content, it is returned as-is.
           Single shared implementation for all 'skip non-text lines' walks -
           these were previously duplicated in condmap and processing, and the
           copies had drifted apart (see the content-line resolution fixes)."""
        current = line
        while current and (
                (skip_blank and current.content.strip() == "") or
                current.state_stack.top().type in [StateType.CONDITIONAL,
                                                   StateType.LINE_COMMENT,
                                                   StateType.ATTRIBUTE_DEFINITION]):
            current = self.next_line(current)
        return current

    def previous_content_line(self, line: Optional[Line], skip_blank: bool = True,
                              skip_comment_blocks: bool = True) -> Optional[Line]:
        """Walk backward from the given line to the previous CONTENT line: one
           that is not a conditional marker, line comment, attribute definition
           or (unless skip_comment_blocks is False) comment block line, and
           (unless skip_blank is False) not blank. Returns None at the start of
           the document, or None if the given line itself is None.
           NOTE: if the given line is already content, it is returned as-is.
           Comment block lines are recognized by their state: every line of a
           //// block (opener, contents including blanks, closer) carries
           DELIMITED_BLOCK on top of its state stack with a /-prefixed
           delimiter - verified both in code and empirically. With skip_blank
           and skip_comment_blocks both False, blank lines and comment blocks
           STOP the walk instead of being skipped, and are returned as-is:
           unlike line comments and attribute entries, which a paragraph
           merges across (asciidoctor-verified), a blank line or a comment
           block genuinely ends a paragraph, so such a line marks a clean
           block boundary."""
        current = line
        while current and (
                (skip_blank and current.content.strip() == "") or
                current.state_stack.top().type in [StateType.CONDITIONAL,
                                                   StateType.LINE_COMMENT,
                                                   StateType.ATTRIBUTE_DEFINITION] or
                (skip_comment_blocks and
                 current.state_stack.top().type == StateType.DELIMITED_BLOCK and
                 current.state_stack.top().get("delimiter", "")[:1] == "/")):
            current = self.previous_line(current)
        return current

    def pretty(self) -> str:
        """Return a readable representation of the parsed document for debugging"""
        result = []
        result.append("=" * 80)
        result.append("PARSED DOCUMENT")
        result.append("=" * 80)
        for line in self.lines:
            result.append(line.pretty())
        result.append("=" * 80)
        return "\n".join(result)


    # PARSING - the core logic

    def _parse_line(self, content: str, starting_state_stack: StateStack) -> StateStack:
        """parse a single line, creating the state stack for it.
           Uses the state stack created by parsing the previous line
           At the first line of the Asciidoc text, the state starts with a blank stack
           NOTE: conditional lines are mostly-ignored at this stage"""
        # Check for mistaken passing of states that are not intended to be passed to the next line
        if (top_starting_state := starting_state_stack.top()):
            if (top_starting_state.type in [StateType.CONDITIONAL, StateType.BLOCK_PREFIX, 
                                           StateType.SECTION_HEADER, StateType.IN_TABLE] or
               top_starting_state.subtype == StateSubtype.JOINER):
                 raise ValueError(f"Invalid top state passed to parse_line: {top_starting_state}")
        # create the Line object and add it to the lines list
        # NOTE: clean_text is BOTH the parse input for all checks below AND
        # the line content that reaches the output - the rstrip therefore
        # strips trailing whitespace from the whole processed document
        # (including verbatim block content; asciidoctor preserves it there).
        # In exchange, every "forgot trailing whitespace" parsing issue is
        # fixed at once: whitespace-only lines are blank, '+  ' is a joiner,
        # '[.attr]  ' is a block attributes line, etc.
        clean_text = content.replace("\n","").rstrip()
        line = self.create_line(clean_text)
        self.lines.append(line)
        if self._updating_last_original_id:
            self.last_original_id = line.id
        logger.debug(f"Parsing line {line.id}")

        # first check if this is a conditional
        # (parsed on clean_text, the rstripped line: asciidoctor tolerates
        # trailing whitespace after the closing bracket, and the content
        # runs to a ']' that ends the line - see regexes.parse_conditional)
        conditional_parts = regexes.parse_conditional(clean_text)

        # a line that STARTS with a directive name and '::' but is not a
        # directive for asciidoctor - trailing content after the closing
        # bracket, or no closing bracket at all - is NOT processed, matching
        # asciidoctor (verified by rendering: the line is shown as plain
        # text, and its endif is reported as unmatched). Warn, then parse it
        # as an ordinary text line below. (The earlier design processed a
        # directive with trailing content anyway, removing the trailing text
        # with the directive line.)
        if regexes.INLINE_CONDITIONAL.match(clean_text) and (
                conditional_parts is None or conditional_parts[3].strip()):
            self.cond_logger.log(Severity.FORMAT, line.id, None,
                                  "line starts with a conditional directive that asciidoctor does "
                                  "not recognize (trailing content or no closing bracket) - "
                                  "left unchanged as text")
            logger.warning(f"line {line.id} starts with a conditional directive that asciidoctor "
                           f"does not recognize (trailing content or no closing bracket) - "
                           f"left unchanged as text")
            conditional_parts = None

        if conditional_parts:
            # operator: ifdef, ifndef, endif, ifeval
            # expression_before: before []; expression_inside: inside [];
            # trailing: after ] - always empty here (see the check above)
            operator, expression_before, expression_inside, trailing = conditional_parts

            # Determine subtype and params
            params = {}
            if operator == "endif":
                subtype = StateSubtype.END
                # Walk backwards to find matching START
                logger.debug("Walking back...")
                for i in range(len(self.lines) - 2, -1, -1):
                    prev_line = self.lines[i]
                    logger.debug(f"Checking line: {prev_line.content}")
                    if (prev_line.state_stack.top().type == StateType.CONDITIONAL and
                        prev_line.state_stack.top().subtype == StateSubtype.START and
                        prev_line.state_stack.top().get("end_line") == -1):
                        # Found the matching start
                        prev_line.state_stack.top()["end_line"] = line.id
                        # "start_line" is the conditional identity parameter:
                        # the id of the line where this particular conditional
                        # (ifdef/ifndef/ifeval) starts. It lives ONLY on the endif
                        # line's own CONDITIONAL/END state - it is a backlink, not
                        # the identity of a content structure. Not currently read
                        # by condmap or processing, but required for a complete
                        # line state map (every conditional identifiable from its
                        # end line). NOTE: do not confuse with "first_line"
                        # (paragraph identity) or the "*_start_line" parameters
                        # of other state types - see the paragraph creation below.
                        params["start_line"] = prev_line.id
                        break
                else:
                    # No matching start found
                    self.cond_logger.log(Severity.FORMAT, line.id, None, "endif without matching ifdef/ifndef/ifeval")
            elif operator in ["ifdef", "ifndef"] and expression_before.strip() and expression_inside.strip():
                # Single-line conditional: content both before and inside []
                # e.g. ifdef::ABC[This text is included only if ABC is defined]
                subtype = StateSubtype.SINGLE_LINE
                params = {
                    "operator": operator,
                    "expression": expression_before,
                    "content": expression_inside
                }
            else:
                # START
                subtype = StateSubtype.START
                # Extract the meaningful expression
                if operator in ["ifdef", "ifndef"]:
                    expression = expression_before
                else:  # ifeval
                    expression = expression_inside
                params = {
                    "expression": expression,
                    "operator": operator,
                    "end_line": -1
                }

            line.state_stack.copy(starting_state_stack)
            line.state_stack.push(State(StateType.CONDITIONAL, subtype, params))
            return starting_state_stack


        # check for closing of the top delimited block (including tables), if available
        if (delimiter := starting_state_stack.top_delimiter()):
            # NOTE: the stored delimiter is rstripped by get_delimiter_info,
            # and asciidoctor tolerates trailing whitespace on a closing
            # delimiter just like on an opening one - so compare rstripped
            # (previously an exact comparison made a closer like '----  '
            # never close the block, leaving the endif inside a verbatim
            # context and the conditional unsupported)
            if clean_text.rstrip() == delimiter:
                # The state of the line is the end delimiter in that delimited block
                line.state_stack.copy(starting_state_stack)
                line.state_stack.pop_until_delimited_block(inclusive = False)
                delim_state = line.state_stack.pop()
                # set the block_end_line parameter on the start line state
                block_start_line = self.line_by_id(delim_state.get("block_start_line"))
                block_start_line.state_stack.top().parameters["block_end_line"] = line.id

                result_state_stack = line.state_stack.duplicate()
                delim_state.subtype = StateSubtype.END
                line.state_stack.push(delim_state)
                return result_state_stack


        # If we were verbatim or in an unsupported table: 
        # as we already checked for a closing delimiter, we continue the state and return
        if starting_state_stack.top().subtype in [StateSubtype.VERBATIM, StateSubtype.TABLE_UNSUPPORTED]:
            line.state_stack.copy(starting_state_stack)
            return starting_state_stack
        
        # process a line comment
        # a line comment is // followed by a NON-SLASH character or end of line
        # (verified against asciidoctor 2.0.26: //x is a comment, but /// and
        #  ///y are paragraph text, and //// alone is a comment block delimiter
        #  handled by the delimiter check below - the old len<=4 clause used
        #  to misclassify exactly //// as a line comment, so directives inside
        #  //// comment blocks were processed)
        if clean_text.startswith("//") and (len(clean_text)==2 or
                                            clean_text[2]!="/"):
            line.state_stack.copy(starting_state_stack)
            line.state_stack.push(State(StateType.LINE_COMMENT, StateSubtype.NORMAL))
            return starting_state_stack

        # check for inline (mid-line) conditional directives
        # these do not start the line, so they are NOT processed as
        # conditionals by this tool - warn so the user knows they are
        # silently left unchanged (important for lint-style runs)
        # note: verbatim blocks and line comments return above, so code
        # examples and comments mentioning directives do not trigger this
        # (the search starts at position 1: a directive AT line start that
        # is not a valid conditional got its own FORMAT warning above)
        if regexes.INLINE_CONDITIONAL.search(clean_text, 1):
            self.cond_logger.log(Severity.UNSUPPORTED, line.id, None,
                                  "inline conditional directive (not at line start) - left unchanged")
            logger.warning(f"inline conditional directive (not at line start) on line {line.id} - unsupported, left unchanged")

        # process an attribute definition
        if (attribute_match := regexes.ATTRIBUTE_DEFINITION.match(clean_text)):
            # check if this might define the type as procedure
            attr_name = attribute_match.group(2).strip()
            attr_value = attribute_match.group(3).strip()

            if (attr_name.endswith("content-type")) and (attr_value.lower() == "procedure"):
                self.is_procedure = True
                logger.debug("PROCEDURE content type detected")

            # save the attribute definition state
            line.state_stack.copy(starting_state_stack)
            line.state_stack.push(State(StateType.ATTRIBUTE_DEFINITION, StateSubtype.NORMAL))
            return starting_state_stack

        # ==========================================
        # Table content parsing - PSV tables only
        if (starting_state_stack.top().type == StateType.DELIMITED_BLOCK and
            starting_state_stack.top().subtype == StateSubtype.TABLE_SUPPORTED):

            table_state = starting_state_stack.top()
            separator = table_state.get("separator", "|")
            column_count = table_state.get("column_count", -1)
            current_column = table_state.get("current_column", 0)
            rowspans = table_state.get("rowspans", {})

            # Find all cell boundaries, that is, unescaped indices of the separator
            # NOTE: a double backslash does NOT escape the escaper! The code is correct in not testing for it
            cell_boundaries = [ i for i, char in enumerate(clean_text) if 
                                char == separator and not (i>0 and clean_text[i-1]=="\\") ]
            
            # On the very first line only, if there is no cell boundary at the start, it is added anyway
            # (a BLANK line does not count as the first line: asciidoctor ignores leading blank
            #  lines in a table - verified - so the flag stays set for the next line; the blank
            #  line itself falls through to the no-boundaries path below)
            if table_state.get("is_first_line") and clean_text != "":
                if not cell_boundaries:
                    cell_boundaries = [0]
                elif cell_boundaries[0] != 0:
                    # check if the part before the first separator is just the spec
                    pre_separator = clean_text[:cell_boundaries[0]]
                    if not regexes.CELL_SPEC_START_RX.match(pre_separator):
                        # there is actual content before the first separator, so assume cell start before that
                        cell_boundaries.insert(0,0)
                # Unset the first line flag for the state of the next line
                table_state["is_first_line"] = False
            else:
                # If this is NOT the first line, we want to check if we were counting columns
                # And then if the line actually starts with a separator, we are done counting
                # In this case we start the new row with current_column at 0 as the first
                # boundary will get it to 1 when processed 
                if (column_count == -1) and cell_boundaries:
                    if cell_boundaries[0] == 0:
                        column_count = current_column
                        current_column = 0
                    else:
                        pre_separator = clean_text[:cell_boundaries[0]]
                        if regexes.CELL_SPEC_START_RX.match(pre_separator):
                            # the only text before the separator is a spec
                            column_count = current_column
                            current_column = 0

            # If no cell boundaries were found, the line is fully inside a cell
            if not cell_boundaries:
                line.state_stack.copy(starting_state_stack)
                line.state_stack.push(State(StateType.IN_TABLE, StateSubtype.IN_CELL, {}))
                result_state_stack=starting_state_stack.duplicate()
                result_state_stack.pop()
                result_state_stack.push(table_state) 
                return result_state_stack
            
            logger.debug(f"line {line.id} cell boundaries: {str(cell_boundaries)}")
            
            row_boundaries = [] # indices of row boundaries *within the cell_boundaries list*

            # Count columns added by this line (including colspan)
            # If column_count is positive. also track ALL row boundaries (could be multiple per line)
            for idx in range(len(cell_boundaries)):
                cell_boundary_idx = cell_boundaries[idx]

                # parse spec, if any
                # NOTE: the END regexes use re.search, not re.match - the spec sits
                # at the END of the preceding cell's content region, which may also
                # contain content ('| a 1.2+| b'). Ruby's String#match (used by
                # asciidoctor with CellSpecEndRx) is unanchored like re.search;
                # the original re.match port never matched specs after content
                spec_match = None
                if cell_boundary_idx > 0:
                    if idx == 0:
                        pre_separator = clean_text[:cell_boundary_idx]
                        if not (spec_match := regexes.CELL_SPEC_START_RX.match(pre_separator)):
                            spec_match = regexes.CELL_SPEC_END_RX.search(pre_separator)
                    else:
                        inter_separator = clean_text[cell_boundaries[idx-1]+1:cell_boundary_idx]
                        spec_match = regexes.CELL_SPEC_END_RX.search(inter_separator)

                colspan = 1
                rowspan = 1

                # we retrieve the numbers for colspan/rowspan. If the sign is * instead of +, this is
                #  repeat instead of span, but these are the same for our purposes here

                if spec_match and (spans := spec_match.group(1)):
                    spans = spec_match.group(1).split(".")
                    if spans[0] and spans[0].isdigit():
                        colspan = int(spans[0])
                    if len(spans)>1 and spans[1] and spans[1].isdigit():
                        rowspan = int(spans[1])

                # process all cell bounds affected
                # take row spans into account, record new row spans
                # detect row borders if applicable
                for i in range(colspan):

                    # increase current_column SKIPPING any numbers "rowspanned"
                    # column numbers are 1-based
                    # current_column==0 only at the start of the table pre first boundary
                    #  ...and at start of second row after counting out the first - in both cases it's a row boundary
                    if current_column == 0:
                        row_boundaries.append(idx)

                    while True:
                        current_column += 1

                        # if we reached a row boundary, record it and flip current_column to 1
                        # NOTE: the >= 1 guard excludes only the UNKNOWN count (-1, tables
                        # without a cols attribute before inference fires) - with the count
                        # unknown, every increment would exceed it and every cell boundary
                        # would be recorded as a row boundary. It must NOT exclude 1:
                        # in a single-column table this wrap check is the ONLY detector of
                        # row starts from the third row on (current_column==0 covers only
                        # the table start and the post-inference line). An earlier version
                        # had "> 1" here, which silently disabled row detection for
                        # single-column tables.
                        if (column_count >= 1) and (current_column > column_count):
                            row_boundaries.append(idx)
                            current_column = 1

                        # if there is a rowspan affecting this boundary, count it (then loop on), otherwise break

                        if current_column in rowspans:
                            rowspans[current_column] -= 1
                            if rowspans[current_column] <= 0:
                                del rowspans[current_column]
                        else:
                            break

                    
                    # record the rowspan for the new column (don't forget to substract 1 as the first row is now)
                    if rowspan > 1:
                        rowspans[current_column] = rowspan -1

            logger.debug(f"line {line.id} row boundaries: {str(row_boundaries)}")


            # now determine the subtype and the data for row boundaries
            subtype = StateSubtype.CELL_BOUNDARY
            line_params = {}
            if row_boundaries:
                subtype = StateSubtype.ROW_BOUNDARY
                # character positions of the separators that START a row (there can be
                # several per line, and a row can start mid-line) - used by processing to
                # place one slug per row. -1 for the implicit first cell on the first line
                # (boundary inserted at 0 with no separator there), so that "insert after
                # the position" works the same in every case. (set: the colspan loop
                # can record the same boundary twice)
                line_params["row_start_positions"] = sorted(set(
                    -1 if (cell_boundaries[i] == 0 and not clean_text.startswith(separator))
                    else cell_boundaries[i]
                    for i in row_boundaries))
                line_params["has_content_before"] = True
                if row_boundaries[0] == 0: 
                    # if the first row boundary is the FIRST cell boundary, maybe no content before?
                    if cell_boundaries[0] == 0:
                        line_params["has_content_before"] = False # separator at very start of line
                    else:
                        pre_separator = clean_text[:cell_boundaries[0]]
                        if regexes.CELL_SPEC_START_RX.match(pre_separator):
                            line_params["has_content_before"] = False # only a spec present before separator

            # set the state of this line
            line.state_stack.copy(starting_state_stack)
            line.state_stack.push(State(StateType.IN_TABLE, subtype, line_params))

            # Save the table parameters into the returned stack, which is the starting stack for the next line            
            table_state["column_count"] = column_count
            table_state["current_column"] = current_column
            table_state["rowspans"] = rowspans
            result_state_stack=starting_state_stack.duplicate()
            result_state_stack.pop()
            result_state_stack.push(table_state) 
            return result_state_stack
            
        # =============================================



        # Process a delimiter starting a new block
        if (delimiter_info := regexes.get_delimiter_info(clean_text)): # note this includes a table delimiter

            delimiter = delimiter_info.delimiter

            # determine the first line of the new block - this line or pull in any immediately preceding block prefixes
            first_line = line.id

            # NOT SURE if I need to include block prefixes in first_line calculation - for now, commented out
#            potential_prefix_line = self.previous_line(line)
#            while potential_prefix_line and potential_prefix_line.state_stack.top().type == StateType.BLOCK_PREFIX:
#                first_line = potential_prefix_line.id
#                potential_prefix_line = self.previous_line(potential_prefix_line)

            block_param = {"delimiter": delimiter, "block_start_line": first_line}

            result_state_stack = starting_state_stack.duplicate()
            # if we are in a paragraph, terminate the paragraph, reverting to the state under it
            if result_state_stack.top().type == StateType.PARAGRAPH:
                result_state_stack.pop()
            # if we are in a list item right after a joiner, this is a joined block
            # in a list in any other place: terminate the list item and any list items under it
            if result_state_stack.top().type == StateType.LIST_ITEM:
                if result_state_stack.top().subtype == StateSubtype.JOINED_FIRST_LINE:
                    list_state = result_state_stack.pop()
                    list_state.subtype = StateSubtype.JOINED_DELIMITED_BLOCK
                    result_state_stack.push(list_state)
                else:
                    while result_state_stack.top().type == StateType.LIST_ITEM:
                        result_state_stack.pop()
                        # Note - this is expected to reach a root or delimited block
                        # if this reaches an empty state it is an error and the exceptiom is correct

            line.state_stack.copy(result_state_stack)
            line.state_stack.push(State(StateType.DELIMITED_BLOCK, StateSubtype.START, block_param))

            if delimiter_info.type in [DelimiterType.VERBATIM, DelimiterType.NORMAL]:
                # Non-table delimiter - use existing logic
                subtype = StateSubtype.VERBATIM if delimiter_info.type==DelimiterType.VERBATIM else StateSubtype.NORMAL
                result_state_stack.push(State(StateType.DELIMITED_BLOCK, subtype, block_param))
                return result_state_stack
            elif delimiter_info.type == DelimiterType.TABLE:
                # this delimiter is the start of a table

                # determine expected table format by delimiter first character
                TABLE_DELIMITER_DICT = {
                    "|": "psv",
                    ",": "csv",
                    ":": "dsv",
                    "!": "nested"
                }
                expected_table_format = TABLE_DELIMITER_DICT.get(delimiter[0],"unsupported")

                # Now we need to find the block attributes line if one (or more) is present
                # Walk backwards through blank lines, comments, conditionals, block prefixes
                table_attribs = {} # we will save table attributes in a dict 
                walk_line = self.previous_line(line)
                while walk_line:
                    top_state = walk_line.state_stack.top()
                    # Skip blank lines and special lines
                    if (walk_line.content.strip() == "" or
                        top_state.type == StateType.CONDITIONAL or
                        top_state.type == StateType.LINE_COMMENT or
                        top_state.type == StateType.ATTRIBUTE_DEFINITION):
                        walk_line = self.previous_line(walk_line)
                        continue

                    # Check for block title - can be between attributes and delimiter
                    if (top_state.type == StateType.BLOCK_PREFIX and
                        top_state.subtype == StateSubtype.BLOCK_TITLE):
                        walk_line = self.previous_line(walk_line)
                        continue

                    # Check for block attributes
                    if (top_state.type == StateType.BLOCK_PREFIX and
                        top_state.subtype == StateSubtype.BLOCK_ATTRIBUTES):
                        # Extract cols attribute from block attributes line
                        # Format: [cols="...",other="..."]
                        new_attribs = regexes.parse_block_attributes(walk_line.content.strip())
                        for attrib in new_attribs:
                            if attrib in table_attribs:
                                self.cond_logger.log(Severity.FORMAT, line.id, None, f"Attribute {attrib} defined twice for table - parsing might be unreliable")
                            else:
                                table_attribs[attrib] = new_attribs[attrib]
                        # continue walking as there might be more than one block attributes line
                        walk_line = self.previous_line(walk_line)
                        continue

                    # if we reached here, we reached a content line, stop walking
                    break




                # the attributes, if any, were found at this point

                # work out actual table format
                table_format = table_attribs.get("format",expected_table_format).lower()

                # if the format is not PSV, this is an unsupported table, to be treated similar to
                # a verbatim block
                if table_format != "psv":
                    result_state_stack.push(State(StateType.DELIMITED_BLOCK, StateSubtype.TABLE_UNSUPPORTED, block_param))
                    return result_state_stack
                
                # work out the column count - or set to -1 if not specified
                column_count = -1
                if (cols := table_attribs.get("cols")):
                    column_count = regexes.parse_table_cols_count(cols)


                # Create table-specific block parameters
                block_param["format"] = table_format
                block_param["column_count"] = column_count
                block_param["current_column"] = 0 # for use in counting columns in row
                block_param["is_first_line"] = True # only for the very first line in the table, for adding missing first 
                block_param["separator"] = table_attribs.get("separator","|")
                block_param["rowspans"] = {} # Track active rowspans {col_idx: remaining_rows}

                # Push DELIMITED_BLOCK/TABLE_SUPPORTED state
                result_state_stack.push(State(StateType.DELIMITED_BLOCK, StateSubtype.TABLE_SUPPORTED, block_param))
                return result_state_stack
            else:
                self.cond_logger.log(Severity.BUG, line.id, None, "Unknown delimiter type - not processed properly")
                return starting_state_stack






        # Process a blank line
        if clean_text == "":
            if starting_state_stack.top().type == StateType.PARAGRAPH:
                # a blank line terminates a paragraph, reinstating the state immediately underlying it
                result_state_stack=starting_state_stack.duplicate()
                result_state_stack.pop()
                line.state_stack.copy(result_state_stack)
                return result_state_stack
            if starting_state_stack.top().type == StateType.LIST_ITEM:
                # blank line terminates a list item, but, in itself, not yet the list
                # except if the current state is "right after a joiner" it can be ancestor list continuation
                new_state_stack = starting_state_stack.duplicate()
                list_state = new_state_stack.pop()
                if list_state.subtype == StateSubtype.JOINED_FIRST_LINE:
                    if new_state_stack.top() and new_state_stack.top().type == StateType.LIST_ITEM:
                        # ancestor list continuation, see documentation:
                        # https://docs.asciidoctor.org/asciidoc/latest/lists/continuation/#ancestor-list-continuation
                        ancestor_list_state = new_state_stack.pop()
                        current_line_list_state = ancestor_list_state.duplicate()
                        current_line_list_state.subtype = StateSubtype.JOINER
                        line.state_stack.copy(new_state_stack)
                        line.state_stack.push(current_line_list_state)
                        ancestor_list_state.subtype = StateSubtype.JOINED_FIRST_LINE
                        new_state_stack.push(ancestor_list_state)
                        return new_state_stack
                        
                list_state.subtype = StateSubtype.TERMINATED
                new_state_stack.push(list_state)
                line.state_stack.copy(new_state_stack)
                return new_state_stack
            # At this point, we are processing a blank line and the state type is ROOT or DELIMITED_BLOCK
            # In this case the state does not change
            line.state_stack.copy(starting_state_stack)
            return starting_state_stack

        # Continuation marker (+) - only valid in list item context.
        # A blank line before the + is fine and changes nothing (verified
        # against asciidoctor 2.0.26: renders with zero, one or two blanks
        # before the + are byte-identical): the blank only flips the item's
        # subtype to TERMINATED - a PENDING termination, consumed only by a
        # real content line (the terminate-all-lists path below). The state
        # is still the same list item with its identity params intact, so a
        # + simply cancels the pending termination and continues the item.
        # The JOINED_DELIMITED_BLOCK subtype needs no special case anymore:
        # every list-item substate is joinable except when the + itself is
        # not in list item context at all.
        if clean_text == "+":
            if starting_state_stack.top().type == StateType.LIST_ITEM:
                # Warn if we're already in a joined state
                if starting_state_stack.top().subtype == StateSubtype.JOINED_FIRST_LINE:
                    self.cond_logger.log(Severity.FORMAT, line.id, None, "+ continuation marker immediately after another +")

                # The + line gets marked with JOINER subtype
                result_state_stack = starting_state_stack.duplicate()
                list_item_state = result_state_stack.pop()

                # Mark this line as JOINER
                line_list_item_state = list_item_state.duplicate()
                line_list_item_state.subtype = StateSubtype.JOINER
                line.state_stack.copy(result_state_stack)
                line.state_stack.push(line_list_item_state)

                # For the next line, transition to JOINED_FIRST_LINE
                list_item_state.subtype = StateSubtype.JOINED_FIRST_LINE
                result_state_stack.push(list_item_state)
                return result_state_stack
            # If not in list item context, fall through to treat as regular content
            else:
                self.cond_logger.log(Severity.FORMAT, line.id, None, "single + is not a valid joiner")

        # Block attribute line
        if clean_text.startswith("[") and clean_text.endswith("]"):
            new_state_stack = starting_state_stack.duplicate()

            if new_state_stack.top().type == StateType.PARAGRAPH:
                # A paragraph is ended, reinstating the state immediately underlying it
                new_state_stack.pop()
            elif new_state_stack.top().type == StateType.LIST_ITEM:
                # A list item is continued, but if inside a joined paragraph, a new joined paragraph begins
                # note that an existing JOINED_FIRST_LINE state is continued - handled by the default case below
                # TODO: investigate what happens right after a joined delim block
                if new_state_stack.top().subtype == StateSubtype.JOINED_NORMAL:
                    list_item_state = new_state_stack.pop()
                    list_item_state.subtype = StateSubtype.JOINED_FIRST_LINE
                    new_state_stack.push(list_item_state) 
                    # this does mean both the block prefix line and the line after it get JOINED_FIRST_LINE
                    # at this moment I see no cleaner way to handle this 
                    # note the top state for the block prefix is BLOCK_PREFIX
            line.state_stack.copy(new_state_stack)
            line.state_stack.push(State(StateType.BLOCK_PREFIX,StateSubtype.BLOCK_ATTRIBUTES))
            return new_state_stack
        

        # List item start - note these do NOT work in-paragraph
        if ((list_match := regexes.LIST_ITEM.match(clean_text)) and 
            starting_state_stack.top().type != StateType.PARAGRAPH):
            list_marker = list_match.group(1)  # Extract the actual marker string ("*", "**", ".", etc.)
            existing_list_state_stack_base = None
            existing_list_state = None
            if starting_state_stack.top().type == StateType.LIST_ITEM:
                # check if we might already be inside this type of list
                # Importantly not just this one list but any encompassing lists - up to either root or delimiter block

                analysis_state_stack = starting_state_stack.duplicate()
                analysis_state = analysis_state_stack.pop()
                while not (analysis_state.type in [StateType.ROOT, StateType.DELIMITED_BLOCK]):
                    if analysis_state.type == StateType.LIST_ITEM and analysis_state.get("marker") == list_marker:
                        existing_list_state_stack_base = analysis_state_stack
                        existing_list_state = analysis_state
                        break
                    analysis_state = analysis_state_stack.pop()
            # at this point if an existing list is applicable the correct state for it is in
            # existing_list_state and the lower levels for it in existing_list_state_stack_base
            if existing_list_state_stack_base and existing_list_state:
                existing_list_state.subtype = StateSubtype.FIRST_LINE
                existing_list_state.parameters["item_start_line"] = line.id
                next_line_list_state = existing_list_state.duplicate()
                next_line_list_state.subtype = StateSubtype.NORMAL
                line.state_stack.copy(existing_list_state_stack_base)
                line.state_stack.push(existing_list_state)
                result_state_stack = existing_list_state_stack_base # just for clarity - still same object
                result_state_stack.push(next_line_list_state)
                return result_state_stack
            # if we reached this point, we are starting a new list on top of existing state stack
            # Note: if the existing state is a list item, its subtype is not checked
            # This doesn't really matter as the list items are ended together
            # ...except for ancestor list continuation where the subtype is reset anyway 
            new_list_state = State(StateType.LIST_ITEM, StateSubtype.FIRST_LINE,
                                   {"list_start_line": line.id, "item_start_line": line.id, "marker": list_marker})
            next_line_list_state = new_list_state.duplicate()
            next_line_list_state.subtype = StateSubtype.NORMAL
            result_state_stack = starting_state_stack.duplicate()
            line.state_stack.copy(result_state_stack)
            line.state_stack.push(new_list_state)
            result_state_stack.push(next_line_list_state)
            return result_state_stack

        # Block title line
        if len(clean_text)>1 and clean_text.startswith(".") and not clean_text[1].isspace() and clean_text[1]!=".":
            if starting_state_stack.top().type in [StateType.ROOT, StateType.DELIMITED_BLOCK]:
                # A block title is always a block title in root or in base delimiter block
                line.state_stack.copy(starting_state_stack)
                line.state_stack.push(State(StateType.BLOCK_PREFIX,StateSubtype.BLOCK_TITLE))
                return starting_state_stack
            # In a paragraph a like that looks like a block title line is NOT a block title, so no need to process here
            # Inside a list item it works the same way, BUT in a joint list paragraph it marks a new joint paragraph
            # (if subtype is JOINED_FIRST_LINE it can also be the block title for a delimited block,
            #   which is processed by keeping JOINED_FIRST_LINE for both this and next line)
            # ...and if the list item is terminated, a block title terminates the list!
            # TODO: investigate what happens right after a joined delim block
            if starting_state_stack.top().type == StateType.LIST_ITEM:
                if starting_state_stack.top().subtype in [StateSubtype.JOINED_FIRST_LINE, StateSubtype.JOINED_NORMAL]:
                    new_state_stack = starting_state_stack.duplicate()
                    line_item_state = new_state_stack.pop()
                    line_item_state.subtype = StateSubtype.JOINED_FIRST_LINE
                    new_state_stack.push(line_item_state)
                    # this does mean both the block prefix line and the line after it get JOINED_FIRST_LINE
                    # at this moment I see no cleaner way to handle this 
                    # note the top state for the block prefix is BLOCK_PREFIX
                    line.state_stack.copy(new_state_stack)
                    line.state_stack.push(State(StateType.BLOCK_PREFIX,StateSubtype.BLOCK_TITLE))
                    return new_state_stack
                if starting_state_stack.top().subtype == StateSubtype.TERMINATED:
                    # Terminate the list and all list under it
                    result_state_stack = starting_state_stack.duplicate()
                    while result_state_stack.top().type == StateType.LIST_ITEM:
                        result_state_stack.pop()
                    line.state_stack.copy(result_state_stack)
                    line.state_stack.push(State(StateType.BLOCK_PREFIX,StateSubtype.BLOCK_TITLE))
                    return result_state_stack

        # Section header line - warn if not in root; mark line, pass thru state
        # Is only processed in root, delimited block, and after a terminated list item/after delim block (terminates list)
        # We use new_state_stack as the flag - if it's assigned the header line is actually a header line
        if (header_match := regexes.SECTION_HEADER.match(clean_text)):
            level = len(header_match.group(1))  # Count the = signs to get level

            new_state_stack = None
            if (starting_state_stack.top().type == StateType.LIST_ITEM and
                starting_state_stack.top().subtype in [StateSubtype.TERMINATED, StateSubtype.JOINED_DELIMITED_BLOCK] ):
                new_state_stack = starting_state_stack.duplicate()
                # Terminate the list and all list under it
                while new_state_stack.top().type == StateType.LIST_ITEM:
                    new_state_stack.pop()
            elif starting_state_stack.top().type in [StateType.ROOT, StateType.DELIMITED_BLOCK]:
                new_state_stack = starting_state_stack.duplicate()
            if new_state_stack:
                if new_state_stack.top().type == StateType.DELIMITED_BLOCK:
                    self.cond_logger.log(Severity.DISCOURAGED, line.id, None, "Section title inside delimited block - sections can be counted inaccurately")

                # Walk backwards to find section end boundary and close previous sections
                # First, find the first non-blank, non-comment, non-attribute-block, non-conditional line
                # If such a line is not found until we hit the start of the file, there are no sections to close
                section_end_line_id = None
                walk_line = self.previous_line(line)
                while walk_line:
                    top_state = walk_line.state_stack.top()
                    if not (walk_line.content.strip() == "" or
                            top_state.type == StateType.CONDITIONAL or
                            top_state.type == StateType.LINE_COMMENT or
                            top_state.type == StateType.ATTRIBUTE_DEFINITION or
                            (top_state.type == StateType.BLOCK_PREFIX and
                             top_state.subtype == StateSubtype.BLOCK_ATTRIBUTES)):
                        # This is the first content line before the section
                        section_end_line_id = walk_line.id
                        break
                    walk_line = self.previous_line(walk_line)

                # Now continue walking back to find previous section headers to close
                while walk_line:
                    top_state = walk_line.state_stack.top()
                    if top_state.type == StateType.SECTION_HEADER:
                        if top_state.get("end_line") == -1:
                            # This section is still open
                            walk_level = top_state.get("level")
                            if walk_level is not None and walk_level >= level:
                                # Same or lower level (numerically same or higher) - close it
                                top_state.parameters["end_line"] = section_end_line_id
                    walk_line = self.previous_line(walk_line)

                line.state_stack.copy(new_state_stack)
                line.state_stack.push(State(StateType.SECTION_HEADER, StateSubtype.NORMAL,
                                           {"level": level, "end_line": -1}))
                return new_state_stack

        # if we are here, this is just a normal line, not a list item start, not an empty line, etc
        # If we are in a paragraph the line continues the state
        if starting_state_stack.top().type == StateType.PARAGRAPH:
            line.state_stack.copy(starting_state_stack)
            return starting_state_stack

        # If in a list item:
        #    - in most subtypes continue the same state
        #    - if JOINED_FIRST_LINE was the starting state, use it, mark first line id, continue with JOINED_NORMAL
        #    - if terminated or after a joined delimited block, terminate all lists then new paragraph
        result_state_stack = starting_state_stack.duplicate()
        if starting_state_stack.top().type == StateType.LIST_ITEM:
            if starting_state_stack.top().subtype in [StateSubtype.JOINED_DELIMITED_BLOCK,
                                                      StateSubtype.TERMINATED]:
                # Pop all lists from new_state_stack
                while result_state_stack.top().type == StateType.LIST_ITEM:
                    result_state_stack.pop()
                # note we do NOT return so the process continues to creating a new paragraph
            elif (starting_state_stack.top().type == StateType.LIST_ITEM and
                    starting_state_stack.top().subtype == StateSubtype.JOINED_FIRST_LINE):
                    list_item_state = result_state_stack.pop()
                    list_item_state.parameters["joined_start_line"] = line.id
                    next_line_list_item_state = list_item_state.duplicate()
                    next_line_list_item_state.subtype = StateSubtype.JOINED_NORMAL
                    line.state_stack.copy(result_state_stack)
                    line.state_stack.push(list_item_state)
                    result_state_stack.push(next_line_list_item_state)
                    return result_state_stack
            
            else: 
                line.state_stack.copy(starting_state_stack)
                return starting_state_stack

        # at this point we are in root or a delimited block, or we have just terminated a list
        #  so this line starts a paragraph
        # "first_line" is the paragraph identity parameter: the id of the first
        # line of the current paragraph. It is assigned here - the ONLY place a
        # PARAGRAPH state is created - and propagates to every continuation
        # line of the paragraph: the NORMAL state pushed for the next line is
        # a duplicate carrying a copy of these parameters, so every line of
        # the paragraph reports the same first_line id. Read by condmap to
        # check that a conditional starts and ends in the same paragraph.
        # Each state type has its own identity parameter: LIST_ITEM carries
        # "list_start_line" (whole list) and "item_start_line" (current item),
        # DELIMITED_BLOCK carries "block_start_line"/"block_end_line", and the
        # CONDITIONAL/END state carries "start_line" (backlink to the ifdef).
        paragraph_state = State(StateType.PARAGRAPH, StateSubtype.FIRST_LINE, {"first_line": line.id})
        next_line_paragraph_state = paragraph_state.duplicate()
        next_line_paragraph_state.subtype = StateSubtype.NORMAL
        line.state_stack.copy(result_state_stack)
        line.state_stack.push(paragraph_state)
        result_state_stack.push(next_line_paragraph_state)
        return result_state_stack

    def __init__(self, lines: List[str], cond_logger:CondLogger):
        # fail fast on documents beyond the designed size, before any parsing:
        # the line-id scheme gives original lines ids 1..N and jumps to a large
        # base (ADDED_LINE_START) for lines added during processing - a document
        # at or beyond that base could not take the jump
        if len(lines) >= self.ADDED_LINE_START:
            raise DocumentTooLargeError(
                f"Document has {len(lines)} lines - this script is not designed "
                f"for documents of {self.ADDED_LINE_START} lines or more")

        self.last_original_id = -1
        self._updating_last_original_id = True
        self.is_procedure = False
        self.cond_logger = cond_logger

        self._next_line_id = 1
        self.lines = []
        running_state_stack = StateStack()
        running_state_stack.push(State(StateType.ROOT, StateSubtype.NORMAL))
        for line in lines:
            logger.debug(f"Starting state stack: {running_state_stack.pretty()}")
            logger.debug(f"Line: {line.rstrip()}")
            running_state_stack = self._parse_line(line, running_state_stack)
            logger.debug(f"Last line state stack: {self.lines[-1].state_stack.pretty()}")

        # Close any remaining open sections by walking backwards from EOF
        # Find the last non-blank, non-comment, non-attribute-block, non-conditional line
        last_content_line_id = None
        for walk_line in reversed(self.lines):
            top_state = walk_line.state_stack.top()
            if not (walk_line.content.strip() == "" or
                    top_state.type == StateType.CONDITIONAL or
                    top_state.type == StateType.LINE_COMMENT or
                    top_state.type == StateType.ATTRIBUTE_DEFINITION or
                    (top_state.type == StateType.BLOCK_PREFIX and
                     top_state.subtype == StateSubtype.BLOCK_ATTRIBUTES)):
                last_content_line_id = walk_line.id
                break

        # Now close all open sections
        if last_content_line_id is not None:
            for walk_line in self.lines:
                top_state = walk_line.state_stack.top()
                if (top_state.type == StateType.SECTION_HEADER and
                    top_state.get("end_line") == -1):
                    top_state.parameters["end_line"] = last_content_line_id

        self._original_text_processed()

        # Validation: ensure no line has an empty state stack (logic error if so)
        for line in self.lines:
            if len(line.state_stack) == 0:
                raise RuntimeError(
                    f"Logic error: Line {line.id} has empty state stack. "
                    f"Content: '{line.content}'"
                )








                
                




        







