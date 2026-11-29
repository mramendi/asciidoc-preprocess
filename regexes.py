import re
from dataclasses import dataclass
from enum import Enum, auto
from typing import Optional


class DelimiterType(Enum):
    """Types of delimiters."""
    # the split is made by is_delimiter_verbatim below: only the first
    # character matters (- + / . are verbatim), NOT the block's meaning in
    # asciidoctor - e.g. an example block (====) is NORMAL here because its
    # content is parsed, while a passthrough (++++) is VERBATIM
    NORMAL = auto()      # Content parsed: ====, ****, ____ and the -- open block
    VERBATIM = auto()    # Content not parsed: ----, ++++, ////, ....
    TABLE = auto()       # Table blocks (e.g., |===, ,===, !===, :===)


@dataclass
class DelimiterInfo:
    """Information about a detected delimiter."""
    delimiter: str
    type: DelimiterType


#  The start of a conditional directive line, up to and including the
#  opening bracket. The bracket content is split off by parse_conditional
#  in plain Python (not in the regex), see there.
CONDITIONAL_PREFIX = re.compile(r'''
      ^                           # start of line
      (ifdef|ifndef|endif|ifeval) # group 1: directive type
      ::                          # literal double colon
      ([^\[\]]*)                  # group 2: expression before brackets (possibly empty)
      \[                          # opening bracket
  ''', re.VERBOSE)

def parse_conditional(text: str) -> Optional[tuple[str, str, str, str]]:
    """Parse a conditional directive line (pass the rstripped line).
    Returns (directive, expression before brackets, content inside
    brackets, trailing content after the closing bracket), or None if the
    line is not a conditional directive.

    The bracket content follows asciidoctor (ConditionalDirectiveRx in
    rx.rb: '\\[(.+)?\\]$'): if the line ends with ']', the content runs to
    that LAST ']' - so brackets inside the content are kept, e.g.
    'ifdef::x[See link:u[docs].]' has the content 'See link:u[docs].'
    and no trailing content. A line that does not end with ']' is not a
    directive for asciidoctor at all; for it the content runs to the
    FIRST ']' and the rest is returned as trailing content, so the
    caller can report it."""
    m = CONDITIONAL_PREFIX.match(text)
    if not m:
        return None
    rest = text[m.end():]  # everything after the opening bracket
    if rest.endswith("]"):
        return m.group(1), m.group(2), rest[:-1], ""
    first = rest.find("]")
    if first == -1:
        # no closing bracket at all: not a conditional directive
        return None
    return m.group(1), m.group(2), rest[:first], rest[first+1:]

#  Inline (mid-line) conditional directive: a directive that does NOT start
#  the line. Real AsciiDoc processes these, but this preprocessor only
#  recognizes directives at line start - so we search for these to warn.
INLINE_CONDITIONAL = re.compile(r'(?:ifdef|ifndef|endif|ifeval)::')

#  Usage:

#   parsed = parse_conditional(clean_text)  # the rstripped line
#   if parsed:
#       directive, expr_before, expr_inside, trailing = parsed
#       # directive:   'ifdef', 'ifndef', 'endif', 'ifeval'
#       # expr_before: expression before brackets
#       # expr_inside: content inside brackets
#       # trailing:    any trailing content after the closing bracket
#       #              (non-empty only if the line does not end with ']')

#       # Determine the actual expression based on directive type
#       if directive == 'ifeval':
#           expression = expr_inside  # ifeval uses inside brackets
#       else:
#           # ifdef/ifndef/endif typically use before brackets
#           # but endif can use either
#           expression = expr_before if expr_before else expr_inside


# Typical block delimiter: four-or-more *identical* supported chars:  = * _ - . / +
#    Line must contain ONLY that delimiter + optional trailing spaces.
FOUR_MORE_DELIM = re.compile(r'''
    ^                    # start of line
    (                    # group 1: the delimiter character
        [=*_\-\./+]         #   exactly one of the supported chars
    )
    \1{3,}               # that same char at least three more times → 4+
    [ \t]*               # optional trailing whitespace
    $                    # nothing else
''', re.VERBOSE)

# Table delimiter pattern - matches all table formats
# PSV (|), CSV (,), DSV (!), TSV (:)
TABLE_DELIM = re.compile(r'''
    ^              # start of line
    ([|,!:])       # group 1: table delimiter character
    ={3,}          # followed by at least three equals signs
    [ \t]*         # optional trailing whitespace
    $              # nothing else allowed
''', re.VERBOSE)

# IMPORTANT: the open block delimiter `--` also exists, to be detected by trivial comparison

# NOTE: the older is_delimiter()/is_table_delimiter() helpers were removed
# here - they had no callers left, superseded by get_delimiter_info below

def get_delimiter_info(content: str) -> Optional[DelimiterInfo]:
    """
    Check if content is a delimiter and determine its type.
    Returns DelimiterInfo with delimiter string and type, or None.

    Delimiter types:
    - NORMAL: content parsed (====, ****, ____, and the -- open block)
    - VERBATIM: content not parsed (----, ++++, ////, ....)
    - TABLE: Table blocks (|===, ,===, !===, :===)
    """
    stripped = content.rstrip()

    # Check for open block delimiter (exactly "--")
    if stripped == "--":
        return DelimiterInfo(stripped, DelimiterType.NORMAL)

    # Check for table delimiter
    if TABLE_DELIM.match(stripped):
        return DelimiterInfo(stripped, DelimiterType.TABLE)

    # Check for four-or-more delimiter
    if FOUR_MORE_DELIM.match(stripped):
        # Determine if verbatim
        if is_delimiter_verbatim(stripped):
            return DelimiterInfo(stripped, DelimiterType.VERBATIM)
        else:
            return DelimiterInfo(stripped, DelimiterType.NORMAL)

    return None

def is_delimiter_verbatim(delimiter: str) -> bool:
    """Checks if a delimiter denotes a verbatim block.
    IMPORTANT: Does NOT check what is passed is actually a valid delimiter.
    Only ever called on FOUR_MORE_DELIM matches and the -- open block (see
    get_delimiter_info): table delimiters return there before this is
    reached, so a table first character cannot occur here - the former
    table branch was unreachable and is gone."""
    if delimiter == "--":
        return False
    if delimiter[0] in ["-", "+", "/", "."]:
        return True
    return False

SECTION_HEADER = re.compile(r'''                                                                                                                                                                                                                                                       
      ^                # start of line                                                                                                                                                                                                                                                   
      (={1,6})         # group 1: section level (1-6 equals signs)                                                                                                                                                                                                                       
      [ \t]+           # required whitespace after level marker                                                                                                                                                                                                                          
      (.+?)            # group 2: section title text (non-greedy)                                                                                                                                                                                                                        
      (?:              # optional non-capturing group for trailing equals                                                                                                                                                                                                                
        [ \t]+         #   whitespace before trailing marker                                                                                                                                                                                                                             
        =+             #   one or more trailing equals signs                                                                                                                                                                                                                             
      )?               # end optional group                                                                                                                                                                                                                                              
      [ \t]*           # optional trailing whitespace                                                                                                                                                                                                                                    
      $                # end of line                                                                                                                                                                                                                                                     
  ''', re.VERBOSE)                                                                                                                                                                                                                                                                       
                                                                                                                                                                                                                                                                                         
"""   Usage:                                                                                                                                                                                                                                                                                 
  m = SECTION_HEADER.match(line)                                                                                                                                                                                                                                                         
  if m:                                                                                                                                                                                                                                                                                  
      level_marker = m.group(1)  # '=', '==', '===', etc.                                                                                                                                                                                                                                
      level = len(level_marker)   # 1-6                                                                                                                                                                                                                                                  
      title = m.group(2)          # 'Section Title'                                                                                                                                                                                                                                      
                                                                                                                                                                                                                                                                                         
  Examples that match:                                                                                                                                                                                                                                                                   
  - = Document Title → level 1 (document title)                                                                                                                                                                                                                                          
  - == Section → level 2                                                                                                                                                                                                                                                                 
  - === Subsection === → level 3 (with trailing equals)                                                                                                                                                                                                                                  
  - ==== Chapter     → level 4 (with trailing whitespace)                                                                                                                                                                                                                                
                                                                                                                                                                                                                                                                                         
  Does NOT match:                                                                                                                                                                                                                                                                        
  - ======= (7 equals - too many)                                                                                                                                                                                                                                                        
  - =NoSpace (missing required space after =)                                                                                                                                                                                                                                            
  - Lines without equals at the start   """

LIST_ITEM = re.compile(r'''                                                                                                                                                                                                                                                            
      ^                # start of line                                                                                                                                                                                                                                                   
      (                # group 1: list marker                                                                                                                                                                                                                                            
        \*+            #   one or more asterisks (unordered)                                                                                                                                                                                                                             
        |              #   OR                                                                                                                                                                                                                                                            
        \.+            #   one or more dots (ordered)                                                                                                                                                                                                                                    
      )                                                                                                                                                                                                                                                                                  
      [ \t]+           # required whitespace after marker                                                                                                                                                                                                                                
      (.*)             # group 2: list item content (can be empty)                                                                                                                                                                                                                       
      $                # end of line                                                                                                                                                                                                                                                     
  ''', re.VERBOSE)                                                                                                                                                                                                                                                                       
                                                                                                                                                                                                                                                                                         
"""   Usage:                                                                                                                                                                                                                                                                                 
  m = LIST_ITEM.match(line)                                                                                                                                                                                                                                                              
  if m:                                                                                                                                                                                                                                                                                  
      marker = m.group(1)        # '*', '**', '.', '..', etc.                                                                                                                                                                                                                            
      content = m.group(2)       # 'Item text'                                                                                                                                                                                                                                           
                                                                                                                                                                                                                                                                                         
      # Determine type and level                                                                                                                                                                                                                                                         
      if marker[0] == '*':                                                                                                                                                                                                                                                               
          list_type = 'unordered'                                                                                                                                                                                                                                                        
          level = len(marker)    # *, **, *** = levels 1, 2, 3                                                                                                                                                                                                                           
      else:  # marker[0] == '.'                                                                                                                                                                                                                                                          
          list_type = 'ordered'                                                                                                                                                                                                                                                          
          level = len(marker)    # ., .., ... = levels 1, 2, 3                                                                                                                                                                                                                           
                                                                                                                                                                                                                                                                                         
  Examples that match:                                                                                                                                                                                                                                                                   
  - * Item → unordered level 1                                                                                                                                                                                                                                                           
  - ** Nested → unordered level 2                                                                                                                                                                                                                                                        
  - *** Deep → unordered level 3                                                                                                                                                                                                                                                         
  - . First → ordered level 1                                                                                                                                                                                                                                                            
  - .. Nested → ordered level 2                                                                                                                                                                                                                                                          
  - *  → unordered with empty content                                                                                                                                                                                                                                                    
                                                                                                                                                                                                                                                                                         
  Does NOT match:
  - *NoSpace (missing required space)
  -  * Item (leading whitespace - not plain)
  - - Item (dash marker - not supported)     """

ATTRIBUTE_DEFINITION = re.compile(r'''
    ^                # start of line
    :                # opening colon
    (!)?             # group 1: optional ! for unsetting
    ([a-zA-Z0-9_-]+) # group 2: attribute name (alphanumeric, hyphens, underscores)
    :                # closing colon
    (.*)             # group 3: attribute value (possibly empty)
    $                # end of line
''', re.VERBOSE)

"""   Usage:
  m = ATTRIBUTE_DEFINITION.match(line)
  if m:
      unset_flag = m.group(1)    # '!' or None
      attr_name = m.group(2)     # 'attr-name'
      attr_value = m.group(3)    # ' value' or ''

      # Strip leading whitespace from value
      value = attr_value.lstrip() if attr_value else ''

  Examples that match:
  - :attr-name: → unset/empty attribute
  - :attr-name: value → set attribute with value
  - :!attr-name: → unset attribute (alternative syntax)
  - :version: 1.0 → attribute 'version' = '1.0'
  - :toc: left → attribute 'toc' = 'left'

  Does NOT match:
  - attr-name: value (missing leading colon)
  - :attr name: value (space in attribute name)
  - Lines that don't start with :     """

ROLE_ABSTRACT = re.compile(r'''
    (?:                     # Match either:
        \._?abstract        #   .abstract or ._abstract notation
        |                   #   OR
        role                #   role attribute
        [ \t]*              #   optional whitespace before =
        =                   #   equals sign
        [ \t]*              #   optional whitespace after =
        (['"]?)             #   group 1: optional quote (single or double)
        _?abstract          #   "abstract" or "_abstract"
        \1                  #   matching closing quote (if group 1 matched)
    )
''', re.VERBOSE | re.IGNORECASE)

"""   Usage:
  m = ROLE_ABSTRACT.search(line)
  if m:
      # Line contains either .abstract, ._abstract, role=abstract, or role="_abstract"

  Examples that match:
  - [.abstract] → .abstract notation
  - [._abstract] → ._abstract notation (with underscore)
  - [.Abstract] → case-insensitive .abstract
  - [role=abstract] → role attribute without quotes
  - [role="_abstract"] → role attribute with underscore
  - [role="abstract"] → role attribute with double quotes
  - [role='abstract'] → role attribute with single quotes
  - [role = "abstract"] → with whitespace around =
  - [role=ABSTRACT] → case-insensitive role value
  - [role="Abstract"] → case-insensitive with quotes
  - [.abstract, id="intro"] → .abstract in multi-attribute block

  Does NOT match:
  - [role="abstract] → mismatched quotes
  - [role='abstract"] → mismatched quote types
  - abstract → missing . or role= prefix
  - [role=summary] → different role value     """

def parse_block_attributes(line: str) -> dict[str, str]:
    """
    Parse AsciiDoc block attributes from a line like [attr1="value1", attr2=value2].

    Returns a dictionary of attribute names to values.
    Ignores non-attribute items like .role, [[id]], etc.
    Handles commas inside quoted values correctly.

    Examples:
        parse_block_attributes('[format="csv", options="header"]')
        → {'format': 'csv', 'options': 'header'}

        parse_block_attributes('[.role,cols="2,1"]')
        → {'cols': '2,1'}

        parse_block_attributes('[cols="1,1,2"]')
        → {'cols': '1,1,2'}
    """
    # Strip whitespace and outer brackets
    line = line.strip()
    if line.startswith('[') and line.endswith(']'):
        line = line[1:-1]

    result = {}

    # Split on commas, but not commas inside quotes
    # Parse character by character to handle quoted values
    parts = []
    current_part = []
    in_quotes = False
    quote_char = None

    for char in line:
        if char in ('"', "'") and not in_quotes:
            in_quotes = True
            quote_char = char
            current_part.append(char)
        elif char == quote_char and in_quotes:
            in_quotes = False
            quote_char = None
            current_part.append(char)
        elif char == ',' and not in_quotes:
            parts.append(''.join(current_part))
            current_part = []
        else:
            current_part.append(char)

    # Don't forget the last part
    if current_part:
        parts.append(''.join(current_part))

    # Now parse each part for key=value
    for part in parts:
        part = part.strip()
        if not part:
            continue

        # Check if it's a key=value pair
        if '=' in part:
            key, _, value = part.partition('=')
            key = key.strip()
            value = value.strip()

            # Remove quotes from value if present
            if value and value[0] in ('"', "'") and value[-1] == value[0]:
                value = value[1:-1]

            result[key] = value

    return result

# One record of a cols attribute value, ported verbatim from asciidoctor's
# ColumnSpecRx (rx.rb). In order, every part optional: a repeat count
# (digits then *), a horizontal alignment (< ^ >, optionally with a . and a
# vertical one), a width (digits, digits% or ~), and one lowercase style
# letter. Nothing else is allowed anywhere in the record.
ColumnSpecRx = re.compile(r'^(?:(\d+)\*)?([<^>](?:\.[<^>]?)?|(?:[<^>]?\.)?[<^>])?(\d+%?|~)?([a-z])?$')


def count_colspec_record(record: str) -> int:
    """Count the columns contributed by one record of a cols attribute value.

    Ported from asciidoctor's parse_colspecs (parser.rb): an empty record is
    one column, a record matching ColumnSpecRx counts its repeat number (1 if
    it has none, 0 if the repeat number itself is 0), and any other record
    counts 0.
    """
    if record == "":
        return 1
    # the regex is anchored with ^...$, so match() is a full match here;
    # this mirrors Ruby's ColumnSpecRx.match(record)
    m = ColumnSpecRx.match(record)
    if m is None:
        return 0
    return int(m.group(1)) if m.group(1) else 1


def parse_table_cols_count(cols_attr: str) -> int:
    """Extract column count from the value of a cols attribute for an Asciidoc table.

    Ported from asciidoctor's parse_colspecs (parser.rb). Spaces are deleted
    from the value first (only there; cell specs in the table body are
    unaffected). A bare integer gives that many equally wide columns - but
    only without leading zeros, because asciidoctor's deprecated-syntax
    check is value == str(int(value)), so "007" is a width of 7, one column.
    Otherwise the value is split on commas if it contains one, else on
    semicolons, and each record is counted by count_colspec_record. A total
    of 0 means no valid column spec; it is returned as -1 so the caller
    infers the count from the first row, as asciidoctor does.

    IMPORTANT: assumes the value is not blank, as a blank value is ignored by Asciidoctor
    """

    cols_attr = cols_attr.replace(" ", "")

    # deprecated syntax: a single number means that many equally wide columns
    if cols_attr.isdigit() and cols_attr == str(int(cols_attr)):
        count = int(cols_attr)
        return count if count > 0 else -1

    # asciidoctor splits on commas if the value contains one, otherwise on
    # semicolons; empty records are kept and count as one column each
    records = cols_attr.split(",") if "," in cols_attr else cols_attr.split(";")

    count = sum(count_colspec_record(record) for record in records)
    # a total of 0 means no valid column spec - the count is inferred from
    # the first row, the same as with no cols attribute at all
    return count if count > 0 else -1

# Regular expressions for parsing table specs
# Extracted from Asciidoctor using Claude Code
r"""
  Capture Groups (same for both START and END)

  Group 1: Number (optional)
  - Pattern: (\d+(?:\.\d*)?|(?:\d*\.)?\d+)
  - Examples: 2, 3.2, .5, 2.                                                                                                                                                                                                                                 
  - Used for: colspan/rowspan (when with +) or repeat count (when with *)
  - Can contain a dot for separate col/row values: 2.3 means col=2, row=3                                                                                                                                                                                    
                                                                                                                                                                                                                                                             
  Group 2: Operator (optional)                                                                                                                                                                                                                               
  - Pattern: ([*+])                                                                                                                                                                                                                                          
  - Values: * or +                                                                                                                                                                                                                                           
  - Meaning:                                                                                                                                                                                                                                                 
    - + = span operator (colspan/rowspan)
    - * = repeat operator (repeat this cell N times)
                                                                                                                                                                                                                                                             
  Group 3: Alignment (optional)
  - Pattern: ([<^>](?:\.[<^>]?)?|(?:[<^>]?\.)?[<^>])?                                                                                                                                                                                                        
  - Values: <, ^, > (optionally with dot notation like <.^ or .>)                                                                                                                                                                                            
  - Used for: horizontal/vertical alignment                                                                                                                                                                                                                  
  - Can be split on . for horizontal.vertical: <.^ means halign=left, valign=middle                                                                                                                                                                          
                                                                                                                                                                                                                                                             
  Group 4: Style letter (optional)                                                                                                                                                                                                                           
  - Pattern: ([a-z])?                                                                                                                                                                                                                                        
  - Valid values: a, d, s, e, m, h, l (single letter only)                                                                                                                                                                                                   
  - Maps to cell styles (asciidoc, none, strong, emphasis, monospaced, header, literal)
                                                                                                                                                                                                                                                             
  Example Parsing                                                                                                                                                                                                                                            
                                                                                                                                                                                                                                                             
  # "2.3+<.^a" (colspan=2, rowspan=3, halign=left, valign=middle, style=asciidoc)                                                                                                                                                                            
  m = CELL_SPEC_END_RX.match(" 2.3+<.^a")                                                                                                                                                                                                                    
  # m.group(1) = "2.3"                                                                                                                                                                                                                                       
  # m.group(2) = "+"                                                                                                                                                                                                                                         
  # m.group(3) = "<.^"                                                                                                                                                                                                                                       
  # m.group(4) = "a"                                                                                                                                                                                                                                         
                                                                                                                                                                                                                                                             
  All four groups are optional, so " a" would give you groups: None, None, None, "a".  

"""

# For cellspecs at the END of cell content (so not the first delimiter on a line)                                                                                                                                                                                                      
CELL_SPEC_END_RX = re.compile(
    r'[ \t]+(?:(\d+(?:\.\d*)?|(?:\d*\.)?\d+)([*+]))?'
    r'([<^>](?:\.[<^>]?)?|(?:[<^>]?\.)?[<^>])?([a-z])?$'
)

# For cellspecs at the START of line (first delimiter on a line)
CELL_SPEC_START_RX = re.compile(
    r'^[ \t]*(?:(\d+(?:\.\d*)?|(?:\d*\.)?\d+)([*+]))?'
    r'([<^>](?:\.[<^>]?)?|(?:[<^>]?\.)?[<^>])?([a-z])?$'
)

# NOTE: find_unescaped (first unescaped occurrence of a char) was removed
# here as dead code - it had no callers left since the row-start positions
# were recorded by the parser directly (f06c158). The escape semantics it
# documented live on in the cell_boundaries computation in lineparser.