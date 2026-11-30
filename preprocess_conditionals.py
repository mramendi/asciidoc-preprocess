#!/usr/bin/env python3
"""
Preprocess AsciiDoc files to handle conditional directives.
"""

import sys
import logging
import argparse
import re
from lineparser import Parsed, DocumentTooLargeError
from line_types import Line, State, StateType, StateSubtype, StateStack
from condmap import ConditionalsMap, ConditionalType, Conditional
from typing import List, Dict, Optional
from condlogger import CondLogger, Severity
from condconfig import ConfigError, load_from_args, RolePair, ConditionalsConfig
import regexes

logger = logging.getLogger(__name__)

DEFAULT_ATTRIBUTE = "otherprops"

# Raised whenever role markup is generated. Every role placement in
# process_conditionals goes through dotroles() or plainroles() (attroles()
# calls plainroles()), so the processing loop lowers this flag before each
# conditional and checks it afterwards: a processed conditional that placed
# no role would silently become unconditional once its markers are removed.
_role_placed = False

def dotroles(pairs: List[RolePair]) -> str:
    global _role_placed
    _role_placed = True
    return ' '.join(["."+prop+":"+value for prop, value in pairs])

def plainroles(pairs: List[RolePair]) -> str:
    global _role_placed
    _role_placed = True
    return ' '.join([prop+":"+value for prop, value in pairs])

def attroles(pairs: List[RolePair]) -> str:
    return 'role="'+plainroles(pairs)+'"'



def process_conditionals(parsed: Parsed, cond_map: ConditionalsMap):

    def is_in_list(state_stack: StateStack, list_start_line: int, except_first_line: bool = False):
        """Determine if a state stack includes the list with the given start line ID at any level.
           With except_first_line, if it does but the subtype is FIRST_LINE, refurn False 
        """
        processing_state_stack = state_stack.duplicate() # do not change the original stack
        while len(processing_state_stack) > 0:
            processing_state = processing_state_stack.pop()
            if ((processing_state.type == StateType.LIST_ITEM) and
                (processing_state.get("list_start_line") == list_start_line)):
                if except_first_line and (processing_state.subtype == StateSubtype.FIRST_LINE):
                    return False 
                else:
                    return True
        return False

    def place_role_line(current_line: Line, role_text: str):
        """Insert a role line above current_line, separated from preceding
           list-item content by a blank line when needed. A block attributes
           line placed directly after list-item content (no blank) is
           swallowed as a continuation of the item - the whole marked block
           then nests INSIDE the step, and DITAVAL parent-exclusion drops it
           together with its parent (found in a live conversion: a branch
           lost its own instructions). Transparent lines between the item
           text and here (conditional markers, removed later; comments;
           attribute entries) do not break the continuation, so the walk
           skips them; a blank line, a + joiner (which continues the item
           deliberately), or any non-list content already separates, and
           nothing is inserted."""
        prev = parsed.previous_line(current_line)
        while prev and prev.state_stack.top().type in [StateType.CONDITIONAL,
                                                       StateType.LINE_COMMENT,
                                                       StateType.ATTRIBUTE_DEFINITION]:
            prev = parsed.previous_line(prev)
        if (prev and prev.content.strip() != "" and
                prev.state_stack.top_by_type(StateType.LIST_ITEM) is not None and
                not (prev.state_stack.top().type == StateType.LIST_ITEM and
                     prev.state_stack.top().subtype == StateSubtype.JOINER)):
            parsed.create_line_before(current_line, "")
        parsed.create_line_before(current_line, role_text)

    def check_role_placed(cond: Conditional):
        """Log a BUG if no role was placed for this (non-empty role set)
           conditional since the flag was last lowered (see _role_placed).
           Nested exemption: an outer conditional whose ENTIRE body is
           covered by inner conditionals places no mark of its own
           legitimately - every classified inner inside a processed outer
           carries the outer's pairs in its composed values, so the content
           is conditioned either way."""
        if not _role_placed:
            inner_ranges = [(c.start_id, c.end_id) for c in cond_map.conditionals
                            if c is not cond and cond.start_id < c.start_id and c.end_id < cond.end_id]
            if inner_ranges:
                line = parsed.next_line(parsed.line_by_id(cond.start_id))
                all_covered = True
                while line and line.id != cond.end_id:
                    top = line.state_stack.top()
                    if (line.content.strip() != "" and
                            top.type not in [StateType.CONDITIONAL,
                                             StateType.LINE_COMMENT,
                                             StateType.ATTRIBUTE_DEFINITION] and
                            not any(s <= line.id <= e for s, e in inner_ranges)):
                        all_covered = False
                        break
                    line = parsed.next_line(line)
                if all_covered:
                    return
            cond_map.cond_logger.log(Severity.BUG, cond.start_id, cond.end_id,
                                     "conditional removed but no role was placed - content became unconditional")


    global _role_placed
    idx = 0
    while idx < len(cond_map.conditionals):
        cond = cond_map.conditionals[idx]
        _role_placed = False
        logger.debug(f"Processing conditional {idx}: {cond.type.name}, lines {cond.start_id}-{cond.end_id}, values: {', '.join(prop+':'+value for prop, value in cond.values)}")

        # an empty role set cannot occur: an ifndef excluding every value of
        # its property is rejected as UNSUPPORTED at classification (it
        # cannot be represented as roles - DITA filtering includes by
        # default and needs a value to exclude), and every other resolution
        # yields at least one pair. The empty-role-set paths that used to
        # silently drop the markers here are gone; fail loudly instead of
        # emitting '[]#' junk if this invariant is ever broken.
        if not cond.values:
            raise RuntimeError(f"Conditional at line {cond.start_id} has an empty role set - "
                               f"this should have been rejected at classification")

        # single-line conditional is its own thing - the line IS the conditional,
        # so it is rewritten in place and the subsequent logic does not apply
        if cond.type == ConditionalType.SINGLE_LINE:
            if cond.start_id != cond.end_id:
                raise RuntimeError(f"SINGLE_LINE conditional but start/end not equal, line {cond.start_id}")
            cond_line = parsed.line_by_id(cond.start_id)
            conditioned_content = cond_line.state_stack.top().get("content")
            if not conditioned_content:
                raise RuntimeError(f"SINGLE_LINE conditional but no parsed content, line {cond.start_id}")
            # strip the edge spaces of the content: a space just inside
            # either '#' of a constrained span makes asciidoctor render
            # the whole markup literally. All-space content never reaches
            # this branch (classified as an endif-less block conditional
            # with a FORMAT warning), so the strip cannot empty it.
            cond_line.content = "["+dotroles(cond.values)+"]#"+conditioned_content.strip()+"#"
            idx += 1
            continue

        first_line = parsed.next_line(parsed.line_by_id(cond.start_id))
        last_line = parsed.previous_line(parsed.line_by_id(cond.end_id))

        if cond.type == ConditionalType.PARTIAL:
            logger.debug(f"  Branch: PARTIAL - adding inline roles")
            # use the content lines resolved during classification:
            # conditional markers and comments before the content, and
            # blank lines before the endif, must not receive the markup
            first_line = parsed.line_by_id(cond.first_content_id)
            last_line = parsed.line_by_id(cond.last_content_id)
            first_line.prepend("["+dotroles(cond.values)+"]#")
            last_line.append("#")
        elif cond.type == ConditionalType.TABLE_ROWS:
            logger.debug(f"  Branch: TABLE_ROWS - adding stubs to each row start")

            # get the separator
            delim_state = first_line.state_stack.top_by_type(StateType.DELIMITED_BLOCK)
            separator = delim_state.get("separator")
            if not separator:
                raise RuntimeError(f"TABLE_ROWS conditional fails to find separator, line {cond.start_id}")

            logger.debug(f"    Separator: '{separator}'")

            # find the row starts and add one slug after EACH row-start separator
            # (several rows can be conditioned together, and in the rows after
            # the first one a row can start mid-line or share a line with
            # another row - so "after the first separator of the line" is
            # wrong). The positions were recorded by the parser on this same,
            # still unmodified, line text; -1 marks an implicit first cell
            # (slug at the line start). The slugs are inserted right to left
            # so that the earlier positions stay valid.
            current_line = first_line
            while parsed.compare_positions(current_line, last_line) <= 0:
                logger.debug(f"    Processing line {current_line.id}: {current_line.state_stack.top().type}/{current_line.state_stack.top().subtype}")
                if ((current_line.state_stack.top().type,current_line.state_stack.top().subtype) ==
                             (StateType.IN_TABLE,StateSubtype.ROW_BOUNDARY)):
                    row_start_positions = current_line.state_stack.top().get("row_start_positions")
                    if not row_start_positions:
                        raise RuntimeError(f"ROW_BOUNDARY line without row start positions, line {current_line.id}")
                    logger.debug(f"      Found ROW_BOUNDARY at line {current_line.id}, row start positions: {row_start_positions}")
                    for pos_separator in reversed(row_start_positions):
                        content_upto_separator = current_line.content[:pos_separator+1]
                        content_after_separator = current_line.content[pos_separator+1:]
                        current_line.content = content_upto_separator+"["+dotroles(cond.values)+"]#{empty}# "+content_after_separator
                    # a row started by a trailing separator gets its slug at the
                    # end of the line - drop the slug's trailing space there
                    # (output carries no trailing whitespace)
                    current_line.content = current_line.content.rstrip()
                    logger.debug(f"      Modified to: {current_line.content}")
                current_line=parsed.next_line(current_line)

        elif cond.type == ConditionalType.PART_START_LIST_ITEM:
            logger.debug(f"  Branch: PART_START_LIST_ITEM - adding inline roles to partial list item")
            # the content lines from classification (markers/comments before
            # the list item must not be mistaken for the item's first line)
            first_line = parsed.line_by_id(cond.first_content_id)
            last_line = parsed.line_by_id(cond.last_content_id)
            marker = first_line.state_stack.top().get("marker")
            if not marker:
                raise RuntimeError(f"Classified as PART_START_LIST_ITEM but no marker found in state, line {first_line.id}")
            content_after_marker = first_line.content[len(marker):].lstrip() # remove marker and ALL separator whitespace (LIST_ITEM allows [ \t]+; +1 left extra spaces inside the span, which asciidoctor then renders literally)
            first_line.content = marker+" ["+dotroles(cond.values)+"]#"+content_after_marker
            last_line.append("#")
        elif cond.type == ConditionalType.GROUP_START_LIST_ITEM:
            logger.debug(f"  Branch: GROUP_START_LIST_ITEM - processing joint list item group")
            try:
                # the content lines from classification, as above
                first_line = parsed.line_by_id(cond.first_content_id)
                last_line = parsed.line_by_id(cond.last_content_id)
                marker = first_line.state_stack.top().get("marker")
                if not marker:
                    raise RuntimeError(f"Classified as GROUP_START_LIST_ITEM but no marker found in state, line {first_line.id}")
                # this is the first one in the group so it does get the marker
                content_after_marker = first_line.content[len(marker):].lstrip() # remove marker and ALL separator whitespace (LIST_ITEM allows [ \t]+; +1 left extra spaces inside the span, which asciidoctor then renders literally)
                first_line.content = marker+" ["+dotroles(cond.values)+"]#"+content_after_marker
                last_line.append("#")
                check_role_placed(cond)

                # find the next id after the end line
                next_line = parsed.next_line(parsed.line_by_id(cond.end_id))
                next_line_id = next_line.id

                # walk on to find the rest of the group
                idx += 1
                while (idx < len(cond_map.conditionals) and
                       cond_map.conditionals[idx].type == ConditionalType.GROUP_START_LIST_ITEM and
                       cond_map.conditionals[idx].start_id == next_line_id):

                    cond = cond_map.conditionals[idx]
                    _role_placed = False # each group member is its own conditional
                    first_line = parsed.line_by_id(cond.first_content_id)
                    last_line = parsed.line_by_id(cond.last_content_id)

                    # error out if this does not have the same marker
                    if first_line.state_stack.top().get("marker") != marker:
                        raise RuntimeError(f"Classified as GROUP_START_LIST_ITEM but marker in state not the same as previous group member, line {first_line.id}")

                    # this is a subsequent group member so it gets its marker removed
                    # (an empty role set cannot occur here - see the invariant
                    # check at the top of the loop)
                    content_after_marker = first_line.content[len(marker):].lstrip() # remove marker and ALL separator whitespace (LIST_ITEM allows [ \t]+; +1 left extra spaces inside the span, which asciidoctor then renders literally)
                    first_line.content = "["+dotroles(cond.values)+"]#"+content_after_marker
                    last_line.append("#")
                    check_role_placed(cond)

                    # Update next_line_id for next iteration
                    next_line = parsed.next_line(parsed.line_by_id(cond.end_id))
                    next_line_id = next_line.id
                    idx += 1

            except AttributeError as e:
                logger.error(f"GROUP_START_LIST_ITEM processing failed at line {cond.start_id}: likely hit EOF unexpectedly")
                logger.error(f"This suggests a logic error in conditional classification")
                raise

            continue # continue the loop immediately to avoid incrementing idx again
        else:
            # at this time the type is BLOCKS or SINGLE_LIST_ITEM and the processing is block-based
            # the meaning of SINGLE_LIST_ITEM as a separate category is all about
            # detecting groups, which is already done by now
            logger.debug(f"  Branch: {cond.type.name} - block-based processing")
            current_line = first_line
            block_attributes_set = False # flag that we used an existing block attributes line
            while current_line and (current_line.id != cond.end_id): # we process until we hit the endif
                # nested-support (branch PoC): skip the regions of nested
                # inner conditionals. They place their own marks, with values
                # composed from this conditional's (see the composition in
                # classification), so this walk must not touch them - that is
                # the whole trick: no merging, just not walking there.
                inner_cond = None
                for cand in cond_map.conditionals:
                    if (cand is not cond and
                            cond.start_id < cand.start_id and cand.end_id < cond.end_id and
                            cand.start_id <= current_line.id <= cand.end_id):
                        inner_cond = cand
                        break
                if inner_cond is not None:
                    # jump to the line after the inner's endif; it cannot
                    # overshoot this conditional's endif (the inner is
                    # strictly inside) and cannot be None (at least this
                    # conditional's own endif follows)
                    current_line = parsed.next_line(parsed.line_by_id(inner_cond.end_id))
                    continue
                current_line_top_state = current_line.state_stack.top()
                if ((current_line_top_state.type, current_line_top_state.subtype) ==
                    (StateType.BLOCK_PREFIX, StateSubtype.BLOCK_ATTRIBUTES)):
                    logger.debug(f"    Line {current_line.id}: Adding role to existing BLOCK_ATTRIBUTES")
                    # merge the role into an existing block attributes line.
                    # Two shapes need special handling (verified against asciidoctor);
                    # the plain append is correct for everything else
                    # ('[.foo]', '[#id]', '[quote, author]' ...)
                    clean_text = current_line.content.rstrip()
                    if not clean_text.endswith("]"):
                        raise RuntimeError(f"Line marked BLOCK_ATTRIBUTES but not ending with ], line {current_line.id}")
                    new_roles = plainroles(cond.values)
                    # fullmatch on the whole line: the pure double-bracket block-id
                    # shorthand, i.e. a line that is EXACTLY '[[anchor-name]]'.
                    # Group 1 catches the id. Must be rewritten to '[#id,role=...]'
                    # because the plain append ('[[id],role=...]') destroys BOTH
                    # the id and the role in asciidoctor. Combined forms like
                    # '[[id],.foo]' do not match and fall through to the append
                    # below (rare, and left unsupported rather than risked).
                    if (id_match := re.fullmatch(r"\[\[([^\]]+)\]\]", clean_text)):
                        current_line.content = "[#"+id_match.group(1)+","+attroles(cond.values)+"]"
                    # search anywhere in the line: an existing long-form role
                    # attribute, with the value either double-quoted (group 1:
                    # 'role="foo bar"' - anything but quotes inside) or bare
                    # (group 2: 'role=foo' - anything up to the next comma or
                    # closing bracket). The new value must be merged INTO the
                    # existing one, because a duplicate role= key makes
                    # asciidoctor keep only the last, dropping the old roles.
                    elif (role_match := re.search(r"role\s*=\s*(?:\"([^\"]*)\"|([^\],]+))", clean_text)):
                        existing = role_match.group(1) if role_match.group(1) is not None else role_match.group(2)
                        current_line.content = (clean_text[:role_match.start()] +
                                                'role="'+existing+" "+new_roles+'"' +
                                                clean_text[role_match.end():])
                    else:
                        current_line.content = clean_text[:-1]+","+attroles(cond.values)+"]"
                    block_attributes_set = True
                elif ((current_line_top_state.type, current_line_top_state.subtype) ==
                    (StateType.BLOCK_PREFIX, StateSubtype.BLOCK_TITLE)):
                    logger.debug(f"    Line {current_line.id}: BLOCK_TITLE - creating attributes if needed")
                    # for a block title: set block attributes if not present,
                    # also assume attributes carry over to block below
                    if not block_attributes_set:
                        place_role_line(current_line, "["+attroles(cond.values)+"]")
                    block_attributes_set = True
                elif ((current_line_top_state.type, current_line_top_state.subtype) ==
                    (StateType.PARAGRAPH, StateSubtype.FIRST_LINE)):
                    logger.debug(f"    Line {current_line.id}: PARAGRAPH start - creating attributes if needed")
                    # start of paragraph - set block attributes if not present, consume block attributes
                    if not block_attributes_set:
                        place_role_line(current_line, "["+attroles(cond.values)+"]")
                    block_attributes_set = False
                elif ((current_line_top_state.type, current_line_top_state.subtype) ==
                    (StateType.DELIMITED_BLOCK, StateSubtype.START)):
                    logger.debug(f"    Line {current_line.id}: DELIMITED_BLOCK start - setting attributes if not comment, then jumping over block")
                    # start of delimited block - if not a comment, set block attributes if not present,
                    # consume block attributes,
                    # then (in all cases) jump after the end of the block
                    if current_line_top_state.get("delimiter")[0] != "/":
                        if not block_attributes_set:
                            place_role_line(current_line, "["+attroles(cond.values)+"]")
                        block_attributes_set = False
                    block_end_line_id = current_line_top_state.get("block_end_line")
                    if not block_end_line_id:
                        logger.warning(f"Block end not found from line {current_line.id}, results can be unpredictable")
                    else:
                        block_end_line = parsed.line_by_id(block_end_line_id)
                        current_line = parsed.next_line(block_end_line)
                        continue # immediately continue the loop as we jumped over the block
                elif ((current_line_top_state.type, current_line_top_state.subtype) ==
                    (StateType.LIST_ITEM, StateSubtype.FIRST_LINE)):
                    logger.debug(f"    Line {current_line.id}: LIST_ITEM start - checking if whole list or just item")
                    # start of list item
                    # here, we must check if the whole list is actually in the conditional
                    #  - but only if this is also the list start line
                    # In this case we jump over the list. So if we reach a list item where this is not the
                    #  list start line, we just conditionalize the item
                    # The logic is we check for whole-list first, and if we conditionalize it we jump over it and continue
                    # If we don't continue the loop we fall through to conditonalizing the item
                    if current_line_top_state.get("list_start_line") == current_line.id:
                        logger.debug(f"      This is the list start line - checking if entire list is conditioned")
                        # walk the lines of the list until they are either no longer in the list or we hit the endif
                        # to see if the line is "in the list" we just need to see if LIST_ITEM with this same start line is 
                        # somewhere in its stack
                        # we also need to ignore lines that are non-consequential (conditionals, attribute definitions, comments) 

                        complete_list = False
                        line_after_list = None

                        walking_line = parsed.next_line(current_line)
                        if not walking_line:
                            raise RuntimeError(f"While processing conditional from line {cond.start_id} we hit EOF - this should not happen")
                        # NOTE: the None check must be part of the loop condition -
                        # it used to sit INSIDE the loop body after walking_line.id
                        # had already been dereferenced, so it never fired
                        #
                        # HOW THIS LOOP TERMINATES: the exit test (walking_line.id
                        # != cond.end_id) runs at the TOP of every iteration, on the
                        # CURRENT line, BEFORE the skip list below is consulted.
                        # Because every advance below is exactly ONE line, each body
                        # line - including the endif - becomes walking_line at some
                        # iteration, so the exit test always gets to observe the
                        # endif and stop there. The skip list therefore never sees
                        # the endif (CONDITIONAL being in it is harmless dead weight:
                        # conditional starts cannot appear in a body that reached
                        # processing, since nesting is rejected during classification).
                        #
                        # This is why the shared next_content_line helper must NOT be
                        # used here: it hops over ALL consecutive non-text lines in
                        # one step, so the endif goes from "not yet current" to
                        # "already passed" without ever being current at an exit
                        # test - the walk then continued past the endif, and the
                        # outer walk ran to EOF and crashed.
                        while walking_line and (walking_line.id != cond.end_id):
                            logger.debug(f"Walking line {walking_line.id}")
                            if walking_line.state_stack.top().type in [StateType.CONDITIONAL,
                                                                       StateType.ATTRIBUTE_DEFINITION,
                                                                       StateType.LINE_COMMENT]:
                                # skip nontext lines (but NOT blank lines - they
                                # matter for list termination) - ONE LINE AT A TIME
                                walking_line = parsed.next_line(walking_line)
                                continue

                            if is_in_list(walking_line.state_stack, current_line.id, False):
                                walking_line = parsed.next_line(walking_line)
                                continue

                            # if we fall through here, we reached a line not in the list before reaching endif
                            complete_list = True
                            line_after_list = walking_line
                            break

                        # If we exited by hitting endif, check what comes after to determine completeness
                        if not complete_list:
                            logger.debug(f"      Reached endif without finding post-list content - checking after endif")
                            # the first content line STRICTLY AFTER the endif.
                            # NOTE the double call: next_content_line returns the
                            # given line as-is if it is already content, so the
                            # next_line hop is what establishes "strictly after"
                            # (it happens to be redundant here because the endif
                            # is itself a CONDITIONAL-type line that gets skipped,
                            # but we do not rely on that). None at end of document.
                            check_line = parsed.next_content_line(
                                parsed.next_line(parsed.line_by_id(cond.end_id)))

                            if check_line:
                                # Found first content line after endif
                                if is_in_list(check_line.state_stack, current_line.id, False):
                                    logger.debug(f"        List continues at line {check_line.id} - not complete")
                                    complete_list = False
                                else:
                                    # Different content - complete list
                                    logger.debug(f"        Line {check_line.id} not part of list - complete")
                                    complete_list = True
                                    # Set the line_after_list to the endif line
                                    line_after_list = parsed.line_by_id(cond.end_id)
                            else:
                                logger.debug(f"        EOF after endif - complete list")
                                complete_list = True
                                # Set the line_after_list to the endif line
                                line_after_list = parsed.line_by_id(cond.end_id)

                        if complete_list:
                            logger.debug(f"      Entire list is conditioned - creating block attributes and jumping over list")
                            # set block attributes if not present, consume block attributes
                            if not block_attributes_set:
                                place_role_line(current_line, "["+attroles(cond.values)+"]")
                            block_attributes_set = False
                            current_line = line_after_list
                            continue
                        else:
                            logger.debug(f"      List extends beyond conditional - will conditionalize just this item")
                    # if we reached this point we need to add the slug to conditionalize the list item -
                    #  and then skip everything inside this list item to reach the next list item or something else (or endif)
                    logger.debug(f"      Adding inline role to individual list item")
                    marker = current_line.state_stack.top().get("marker")
                    if not marker:
                        raise RuntimeError(f"Line classified as LIST_ITEM but no marker found in state, line {current_line.id}")
                    content_after_marker = current_line.content[len(marker):].lstrip() # remove marker and ALL separator whitespace (LIST_ITEM allows [ \t]+; +1 left extra spaces inside the span, which asciidoctor then renders literally)
                    current_line.content = marker+" ["+dotroles(cond.values)+"]#{empty}# "+content_after_marker
                    logger.debug(f"      Walking the contents of the list item")
                    list_start_line = current_line.state_stack.top().get("list_start_line")
                    line_after_list_item = parsed.next_line(current_line)
                    while (line_after_list_item and (line_after_list_item.id != cond.end_id) and 
                           is_in_list(line_after_list_item.state_stack,list_start_line,True)):  
                            # this call will return False if the line is not in list or is the start of a new item
                        logger.debug(f"        Walked like {line_after_list_item.id}")
                        line_after_list_item = parsed.next_line(line_after_list_item)
                    
                    if not line_after_list_item:
                        raise RuntimeError(f"While processing conditional from line {cond.start_id} we hit EOF - this should not happen")
                    current_line = line_after_list_item
                    continue

                    
                    


                elif current_line_top_state.type == StateType.SECTION_HEADER:
                    logger.debug(f"    Line {current_line.id}: SECTION_HEADER - creating block attributes, skipping section")
                    # an existing block attributes line above the section was
                    # already merged into (block_attributes_set), or a block
                    # title above it carries the created line down to the
                    # section (both asciidoctor-verified): do not add a second
                    # role line on top - a duplicate role= key makes
                    # asciidoctor keep only the last one, dropping the merged
                    # roles ('foo' lost with two lines, verified)
                    if not block_attributes_set:
                        place_role_line(current_line, "["+attroles(cond.values)+"]")
                    # the attributes were consumed by the section - reset for
                    # the content after the section jump, so that a second
                    # section later in the same conditional gets its own role
                    # line (same as the paragraph and delimited block branches;
                    # only BLOCK_TITLE deliberately keeps the flag, because a
                    # title carries its attributes down to the block below)
                    block_attributes_set = False
                    section_end_line_id = current_line_top_state.get("end_line")
                    if not section_end_line_id:
                        logger.warning(f"Section end not found from line {current_line.id}, results can be unpredictable")
                    else:
                        section_end_line = parsed.line_by_id(section_end_line_id)
                        current_line = parsed.next_line(section_end_line)
                        continue # immediately continue the loop as we jumped over the section

                else:
                    logger.debug(f"    Line {current_line.id}: Other type ({current_line_top_state.type.name}) - consuming block attributes if content line")
                    # consume block attributes unless the line is blank or non-text
                    if not ( current_line.content.strip()== "" or
                            current_line_top_state.type in [StateType.CONDITIONAL,
                                                            StateType.LINE_COMMENT,
                                                            StateType.ATTRIBUTE_DEFINITION]):
                        block_attributes_set = False
                
                # end of the loop - move current_line to the next line
                # if we needed to jump we already continued
                current_line = parsed.next_line(current_line)
            if not current_line:
                raise RuntimeError(f"While processing block conditional from line {cond.start_id} hit EOF instead of endif")
        # reached by PARTIAL, TABLE_ROWS, PART_START_LIST_ITEM, BLOCKS and
        # SINGLE_LIST_ITEM; SINGLE_LINE and groups exit above (empty role
        # sets are rejected at classification and never reach this loop)
        check_role_placed(cond)
        idx += 1

def remove_conditionals(parsed: Parsed, cond_map: ConditionalsMap):
    for cond in cond_map.conditionals:
        if cond.type == ConditionalType.SINGLE_LINE:
            # the line was rewritten in place, not left as a marker - keep it
            continue
        for id in [cond.start_id, cond.end_id]:
            parsed.remove_by_id(id)


def lint_file(input_file: str, config: Optional[ConditionalsConfig] = None) -> List[Dict]:
    """
    Lint a file and return the messages as a list of dicts.
    The configuration is optional: with it, values are resolved (unknown
    values and mixed properties get entries); without it, linting is
    structural only.
    """
    cond_logger = CondLogger(input_file, False)

    # Read input file - no exception handling - a not found exception gets propagated to caller
    with open(input_file, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    # Parse the document
    parsed = Parsed(lines,cond_logger)

    # Create conditionals map
    cond_map = ConditionalsMap(parsed, config, cond_logger, lint=True)

    return cond_logger.entries


def main():
    parser = argparse.ArgumentParser(description="Preprocess AsciiDoc files to handle conditional directives")
    parser.add_argument("input_file", help="Input AsciiDoc file")
    parser.add_argument("output_file",
                       default=sys.stdout,
                       nargs='?',
                       help="Output file (defaults to stdout; not used in lint mode)")
    parser.add_argument("--list",
                       default=None,
                       help="Legacy list file with conditional values, one per line "
                            "(cannot be combined with --config)")
    parser.add_argument("--config",
                       default=None,
                       help="JSON configuration file with properties and value "
                            "translations (cannot be combined with --list)")
    parser.add_argument('-i', '--in-place',
                       default=False,
                       action='store_true',
                       help="Overwrite the original file instead of writing to a new one or to stdout")
    parser.add_argument("--debug-output",
                       help="Debug output file for pretty-printed parse and conditional info")
    parser.add_argument("--log-level",
                       choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
                       default='INFO',
                       help="Set the logging level (default: INFO)")
    parser.add_argument("--attribute",
                       default=None,
                       help=f"DITA property name for the legacy list format only "
                            f"(default: {DEFAULT_ATTRIBUTE}); an error with a JSON "
                            f"configuration")
    parser.add_argument("-l", "--lint",
                       action="store_true",
                       help="Lint mode: check conditionals without processing (no output file needed)")

    args = parser.parse_args()

    # Validate arguments
    if args.lint and args.output_file is not sys.stdout:
        parser.error("output_file should not be specified in --lint mode")

    # Configure logging
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format='%(levelname)s: %(message)s'
    )

    input_file = args.input_file
    output_file = args.output_file if not args.in_place else args.input_file

    # structured lint entries print to stdout in lint mode only:
    # in processing mode stdout can carry the processed document
    cond_logger = CondLogger(input_file, args.lint)

    # Load the configuration (legacy list or JSON, explicit or by default filename)
    try:
        if args.lint:
            # in lint mode the configuration is optional: use it when given
            # or found by the default filename search (to lint smarter),
            # but lint without one rather than failing
            config = load_from_args(args.list, args.config, args.attribute, allow_missing=True)
        else:
            config = load_from_args(args.list, args.config, args.attribute)
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if args.lint:
        print(f"Lint mode: processing {input_file}")
    else:
        print(f"Processing {input_file} -> {'STDOUT' if output_file is sys.stdout else output_file}", file=sys.stderr)


    # Read input file
    try:
        with open(input_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except FileNotFoundError:
        print(f"Error: Input file '{input_file}' not found", file=sys.stderr)
        sys.exit(1)
    except IOError as e:
        print(f"Error reading input file: {e}", file=sys.stderr)
        sys.exit(1)

    # Parse the document
    try:
        parsed = Parsed(lines,cond_logger)
    except DocumentTooLargeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    # Create conditionals map
    try:
        cond_map = ConditionalsMap(parsed, config, cond_logger, lint=args.lint)
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    # Write debug output if requested
    if args.debug_output:
        try:
            with open(args.debug_output, 'w', encoding='utf-8') as f:
                f.write(parsed.pretty())
                f.write("\n\n")
                f.write(cond_map.pretty())
                f.write("\n")
        except IOError as e:
            print(f"Error writing debug output file: {e}", file=sys.stderr)
            sys.exit(1)

    # Skip processing in lint mode
    if args.lint:
        return

    # Process conditionals
    # In processing mode the collected log entries would otherwise be
    # silently discarded - flush them to stderr (without DISCOURAGED,
    # which describes supported constructs and is lint-mode information).
    # The flush runs AFTER processing, so that entries logged during
    # processing are included, and in a finally, so that the entries
    # collected so far are still shown if processing raises.
    try:
        process_conditionals(parsed, cond_map)
    finally:
        cond_logger.flush(sys.stderr, include_discouraged=False)

    # Remove the conditional lines themselves
    remove_conditionals(parsed, cond_map)

    # Write the processed output file (just line contents)
    try:
        if output_file == sys.stdout:
            for line in parsed.lines:
                output_file.write(line.content)
                output_file.write("\n")
        else:
            with open(output_file, 'w', encoding='utf-8') as f:
                for line in parsed.lines:
                    f.write(line.content)
                    f.write("\n")
    except IOError as e:
        print(f"Error writing output file: {e}", file=sys.stderr)
        sys.exit(1)


    # Format the message and report the result:
    print(f"Successfully processed {input_file} -> {'STDOUT' if output_file == sys.stdout else output_file}", file=sys.stderr)


if __name__ == "__main__":
    main()
