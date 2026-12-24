# AsciiDoc Conditional Preprocessor

A Python preprocessor that transforms AsciiDoc conditional directives (`ifdef`/`ifndef`) into DITA-compatible role markers for single-source, multi-variant documentation.

An additional script to find files with conditionals in a tree is provided.

## Overview

This preprocessor enables you to maintain a single AsciiDoc source file that contains platform-specific or product-specific content, and transform the conditional blocks into role attributes that can be filtered in DITA processing. Instead of generating multiple output files, you get one document where variant-specific content is marked with role markers such as `.otherprops:value` or `.product:value`.

The `--lint` option lets you check which conditionals in the source are unsupported or discouraged.

An API is available for linting:

```python
from preprocess_conditionals import lint_file
linting_result = lint_file("filename.adoc")
```

The returned value is a list of dicts, each dict contains the following keys:

* `"severity"`: `"UNSUPPORTED"`, `"DISCOURAGED"`, `"FORMAT"`, `"FATAL"`, or `"BUG"`. FATAL is used in lint mode for expressions that mix attributes from several properties (in processing mode those abort the run instead); like the unknown-value UNSUPPORTED entries, it only appears when a configuration is available - structural linting works without one. BUG means an internal processing error; FORMAT means an Asciidoc error (or something the preprocessor perceives as an Asciidoc error); UNSUPPORTED and DISCOURAGED relate to conditionals.

* `"start_line"`: number of the start line of the conditional (the first line is number 1) or the input line where a format/bug issue has happened

* `"end_line"`: number of the end line of the conditional, **not always present**

* `"message"`: the error/warning message


### What It Does

**Before preprocessing:**
```asciidoc
ifdef::azure[]
This paragraph is Azure-specific.
endif::[]
```

**After preprocessing:**
```asciidoc
[role="otherprops:azure"]
This paragraph is Azure-specific.
```

The `ifdef` conditional directives are removed and the content is tagged with role attributes using the DITA `otherprops` attribute format.


**Before preprocessing:**
```asciidoc
ifndef::azure[]
This paragraph is specific to platforms other than Azure.
endif::[]
```

**After preprocessing:**
```asciidoc
[role="otherprops:aws otherprops:baremetal"]
This paragraph is specific to platforms other than Azure.
```

The `ifndef` conditional directives are removed and the content is tagged with role attributes using the DITA `otherprops` attribute format, enabling all the listed attributes except the one(s) ifdef'ed.




**Important:** This version works with a "single switch knob" set of conditions **per DITA property**, where it is presumed that there is a fixed list of conditions and exactly one is enabled for any one build within each property. Two configuration formats are supported:

- a **legacy list file** (default: `conditionals.lst`) — one value per line, all mapped to a single DITA property (`otherprops` by default, or whichever is passed via `--attribute`), with the value identical to the `ifdef` attribute name;
- a **JSON configuration** (default: `conditionals.json`) — several DITA properties (`otherprops`, `product`, `audience`, `platform`, ...) with an optional per-attribute value translation. See [JSON configuration format](#json-configuration-format) below.

The full semantics of both formats are specified in `conditionals-config.md`. With the `--lint` option, the configuration is optional: it is used when available (so unknown values and mixed-property expressions are reported), but linting also works without one, checking what text you can and cannot condition.


## Features

- **Block Mode**: Automatically adds `[role="otherprops:value"]` before paragraphs, entire lists, sections, and delimited blocks
- **Inline Mode**: Wraps inline text spans with `[.otherprops:value]#text#` for partial-paragraph conditionals (the `ifdef`/`endif` directives must be on their own lines, between the lines of the paragraph)
- **List Items**: Individual list items get inline markers like `* [.otherprops:value]#{empty}# Item text`
- **Joint List Item Groups**: Handles the pattern where multiple conditional list items share a common continuation marker (`+`)
- **Nested Conditionals** (restricted): An inner conditional inside a block-shaped outer (BLOCKS — including one covering several whole list items) is supported when the inner uses a **different property**: the inner's role is composed with the outer's (`role="product:a otherprops:b"` — several properties are AND in DITA filtering), and the outer does not mark the inner's region. The full mechanics are documented in `CODE-NESTED.md`
- **Tables**: Allows conditionalizing entire rows in PSV tables
- **Sections**: Supports conditionalizing complete sections (but not module title or partial sections)
- **Single-Line Conditionals**: `ifdef::attr[content]` (content inside the brackets, no `endif`) is rewritten to `[.otherprops:value]#content#`; warned as discouraged. Only *inline* content works: block-level content in the brackets (a list item, section header, delimiter, table, and so on) is unsupported and left unchanged.
- **Smart Detection**: Automatically determines whether to use block or inline mode based on parsing context
- **Configurable Values**: Reads the conditional attributes from a legacy list file or a JSON configuration (default filename search: `conditionals.json` first, then `conditionals.lst`)
- **Multiple DITA Properties**: With a JSON configuration, different attributes can target different properties (`otherprops`, `product`, `audience`, `platform`, ...) with per-attribute value translation
- **Safety Checks**: Warns about unsupported patterns and leaves them unchanged. Also warns about patterns that are supported but discouraged.

## Usage

### Basic Command

```bash
./preprocess_conditionals.py input.adoc output.adoc
```

### Command-Line Options

```
./preprocess_conditionals.py input.adoc output.adoc [OPTIONS]

Arguments:
  input_file              Input AsciiDoc file to preprocess
  output_file             Output file path. Do not supply this option in lint mode.

Options:
  --list FILE            Legacy list file with conditional values, one per line
  --config FILE          JSON configuration file (see below)
  --debug-output FILE    Write debug information to FILE (includes parse tree and conditional map)
  --log-level LEVEL      Set logging level: DEBUG, INFO, WARNING, ERROR, CRITICAL (default: INFO)
  --attribute ATTRIBUTE  DITA property for the legacy list format only (default: otherprops)
  --lint, -l             Check for unsupported or discouraged conditionals but do not create an output file
```

If neither `--list` nor `--config` is given, the tool searches for `conditionals.json` first and `conditionals.lst` second, and errors out if neither exists. Specifying both `--list` and `--config` is an error.

**IMPORTANT:** `--attribute` applies to the legacy list format only — using it together with a JSON configuration (whether via `--config` or a found `conditionals.json`) is an error. The code does **not** check the validity of the attribute name. Make sure you pass a valid DITA attribute name such as product or platform if you use `--attribute`.

### List File Format

The list file (`conditionals.lst` by default) contains one attribute value per line:

```
azure
aws
onprem
```

Only conditionals using these values will be processed. For example, `ifdef::azure[]` will be processed but `ifdef::context[]` will not (unless "context" is in the list).

### JSON Configuration Format

The JSON configuration maps `ifdef`/`ifndef` attributes to DITA properties, with an optional value translation:

```json
{
  "properties": {
    "otherprops": {
      "rhel": null,
      "beta-feature": { "value": "beta" }
    },
    "product": [
      "openshift",
      "kubernetes"
    ],
    "audience": {
      "admin": null,
      "beginner": { "value": "novice" }
    }
  }
}
```

- Each key under `properties` is a DITA property name; each inner key is the exact string used in `ifdef::...[]`.
- `null` (or an object without `"value"`) means identity: the emitted value equals the attribute name.
- `{ "value": "..." }` translates: `ifdef::k8s[]` emits `product:kubernetes`.
- An array (`"product": [...]`) is shorthand for all-identity mappings.

Semantics:

- `ifdef::a[]` where `a` belongs to `product` emits `product:<translated-a>` roles.
- `ifndef::a[]` emits all **other values of the same property** — the complement never crosses properties.
- An expression mixing attributes from different properties (e.g. `ifdef::a,d[]` with `a` in `otherprops` and `d` in `platform`) is a **fatal error**.
- Roles in the output follow the configuration file order (deterministic).

Configuration-time diagnostics: an attribute defined under two properties is an error; two attributes aliasing to the same value within a property is a warning; a property with only one value is a warning (its `ifndef` complement is empty — such content is left unconditioned with markers removed).

### Examples

**Block-level conditional:**
```asciidoc
# Before
ifdef::azure[]
This is an Azure-specific paragraph.
endif::[]

# After
[role="otherprops:azure"]
This is an Azure-specific paragraph.
```

**Partial paragraph (inline mode) — the directives must be on their own lines:**
```asciidoc
# Before
This paragraph starts here
ifdef::aws[]
and has this AWS-specific part
endif::[]
and continues after the conditional.

# After
This paragraph starts here
[.otherprops:aws]#and has this AWS-specific part#
and continues after the conditional.
```

Placing the directives on the same line as the text (for example
`This paragraph has ifdef::aws[](AWS-specific content) endif::[] in the middle.`)
is **not supported**: such directives are not recognized, a warning is issued,
and the line is left unchanged.

**Single-line conditional (content in brackets, no `endif`):**
```asciidoc
# Before
ifdef::azure[This text is included only on Azure.]

# After
[.otherprops:azure]#This text is included only on Azure.#
```

`ifndef::attr[content]` works the same way, with the per-property complement as the role. Note that the directive must be alone on its line — asciidoctor does not recognize it mid-line, and this tool warns about mid-line directives.

**List item:**
```asciidoc
# Before
ifdef::onprem[]
* On-premises installation step
endif::[]

# After
* [.otherprops:onprem]#{empty}# On-premises installation step
```

**Joint list item group:**
```asciidoc
# Before
ifdef::azure[]
* Azure step
endif::[]
ifdef::aws[]
* AWS step
endif::[]
+
Common continuation for both

# After
* [.otherprops:azure]#Azure step# [.otherprops:aws]#AWS step#
+
Common continuation for both
```

**Single-line conditional:**
```asciidoc
# Before
ifdef::azure[This entire line is Azure-specific content]

# After
[.otherprops:azure]#This entire line is Azure-specific content#
```

Note: Single-line conditionals must be on their own line - the `ifdef` must be at the start of the line.

**Table rows (PSV only):**
```asciidoc
# Before
|===
|Column 1 |Column 2
ifdef::azure[]
|Azure data |Azure value
endif::[]
|Common data |Common value
|===

# After
|===
|Column 1 |Column 2
|[.otherprops:azure]#{empty}# Azure data |Azure value
|Common data |Common value
|===
```

**Complete section:**
```asciidoc
# Before
ifdef::onprem[]
== On-premises configuration
Instructions for on-premises deployments.
endif::[]

# After
[role="otherprops:onprem"]
== On-premises configuration
Instructions for on-premises deployments.
```

## How It Works

The preprocessor uses a three-phase approach:

1. **Parsing Phase** (`lineparser.py`): Reads the AsciiDoc file and builds a state stack for each line, tracking context like paragraphs, list items, delimited blocks, etc.

2. **Classification Phase** (`condmap.py`): Analyzes conditionals and classifies them into types:
   - `SINGLE_LINE`: `ifdef::attr[content]` — content inside the brackets, no `endif`
   - `PARTIAL`: Mid-content conditional (inline mode)
   - `PART_START_LIST_ITEM`: Conditional starting at list item marker (partial item)
   - `SINGLE_LIST_ITEM`: One complete list item
   - `GROUP_START_LIST_ITEM`: Multiple list items sharing continuation
   - `TABLE_ROWS`: One or more complete table rows in PSV tables
   - `BLOCKS`: Complete blocks (paragraphs, lists, delimited blocks, sections)

3. **Processing Phase** (`preprocess_conditionals.py`): Applies role markers based on classification and removes conditional directives.

Debug output (via `--debug-output`) shows the parse tree and conditional classification, which is helpful for understanding how the tool interprets your document structure.

## Limitations and Unsupported Patterns

This is a work in progress. Some use cases that could in principle be supported are not currently implemented.

### Completely Unsupported

The following patterns will generate errors and be left unchanged in the output:

- **Nested conditionals, rejected cases**: Nesting is rejected, with the inner conditional left unchanged, when the outer is not block-shaped, or when both conditionals use the same property — a role with two values of one property is OR in DITA filtering, but nested ifdef means AND, so it is inexpressible. (The supported cases are listed under Features; see `CODE-NESTED.md` for the full mechanics.)
- **Conditionals in verbatim blocks**: Any conditionals inside listing blocks, literal blocks, or other verbatim content
- **Conditionals crossing block boundaries**: Conditionals that start inside one delimited block and end in another
- **Conditionals in tables**: 
  - Only conditionals of one or more whole rows in PSV tables are supported
  - You cannot conditionalize cells or anything within a cell
  - No conditionals are supported in CSV/TSV/DSV tables
- **Block prefixes before conditionals**: `[attributes]` or `.BlockTitle` immediately before an `ifdef` line
- **Empty conditionals**: Conditionals with no content between `ifdef` and `endif`
- **Multiple values with + operator**: Expressions like `ifdef::platform1+platform2[]` are not supported (use comma instead: `ifdef::platform1,platform2[]`)
- **Undefined values**: Conditional attributes not defined in the configuration (unless using `--lint` mode)
- **Inline (same-line) conditionals**: Directives placed on the same line as text, such as `text ifdef::attr[]more text endif::[]` — these are detected and warned about (`inline conditional directive (not at line start)`), but not processed. Put the directives on their own lines instead. (Asciidoctor does not process these either.)
- **Directives asciidoctor does not recognize**: A line that starts with a directive but does not end with its closing bracket, such as `ifdef::attr[] some text` (trailing content) or `ifdef::attr[text` (no closing bracket) — warned about (FORMAT) and left unchanged as text, together with any `endif` that it would have paired with. (Asciidoctor shows such a line as plain text.)
- **Complex partial spans**: Conditionals that span multiple paragraphs but start or end in the middle of a paragraph (unlikely to be added due to edge cases)
- **ifeval**: The `ifeval` directive is not supported

### Restrictions for Procedure Modules

For files with `:_mod-docs-content-type: PROCEDURE`, conditionals **cannot contain**:

- **Fixed procedure block titles**: `.Prerequisites`, `.Procedure`, `.Verification`, `.Results`, `.Troubleshooting`, `.Next steps`, `.Additional resources`

These titles define the procedure structure, so they may only be conditioned as **entire sections**: a conditional that starts at a fixed title and whose next content line after the `endif` is another fixed title (or the end of the file) is accepted and processed silently. Anything that cuts a fixed section, or covers a fixed title only partially, is rejected and left unchanged.

**Note:** conditioning an entire fixed section is a per-build all-or-nothing choice. If a module contains *two* alternatives for the same fixed section (for example, `.Prerequisites` for variant A and `.Prerequisites` for variant B in two separate conditionals), the script will not catch it — each wrap looks complete on its own — but the duplicated fixed sections can break conversion. Check for this pattern manually.

### Restrictions for All Modules

Conditionals **cannot contain**:

- **Module title** (level 1 heading): The main `= Title` must remain outside conditionals
- **Short description**: Paragraphs with `[role="_abstract"]` cannot be conditionalized
- **Partial sections**: If a conditional contains a section header, the entire section must be inside the conditional (section end must come before `endif`)
- **Mixed section levels**: If a conditional starts with a section header, all other section headers inside must be at the same level or deeper

### Discouraged but Supported Patterns

These patterns work but generate warnings because they may indicate authoring issues:

- **Single-line conditionals**: `ifdef::attr[content]` as a complete line (no endif needed) - works but consider using block style with `ifdef`/`endif` for clarity
- **Partial paragraphs/list items**: Conditionals that cover part of a paragraph or list item (the `ifdef` and `endif` are on separate lines, but the paragraph/list item continues before or after) - works but may be hard to maintain
- **Sections inside delimited blocks**: Supported but section counting may be inaccurate

**Unsupported conditionals are left unchanged** in the output file, so you can identify and handle them manually or with other tools.

## Requirements

- Python 3.9 or later
- No external dependencies (uses only the Python standard library)

## Tests

A fixture-based test suite lives in the `tests/` directory (standard library `unittest`):

```bash
python3 -m unittest discover -s tests
```

It covers both configuration formats end-to-end, including a golden-output check that the legacy list format produces byte-identical output to the previous release.

## Conditional search script

```
./find-and-copy-conditionals.sh tree-dir out-dir
```

Finds every file in the tree under `tree-dir` that has any `ifdef::` or `ifndef::` line, except those referring to `context` or `parent`, sod copies all such files into out-dir without replicating the directory structure. Displays a warning if a filename is duplicated. 

## License

MIT License

## Author

Misha Ramendik (mramendi@redhat.com)
