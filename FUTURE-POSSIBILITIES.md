# Future possibilities

Deferred and suggested items from the 2026-11 review rounds. Everything
else those reviews found was fixed or deliberately closed; this file
records what was intentionally left for later, so it is not lost and is
not rediscovered from scratch. Do not pick these up as standalone
changes without re-reading the constraints noted under each item.

## Performance: section header parsing is O(headers × n²) — deferred

Each section header closes previously open sections by walking back
toward the file start through `previous_line()`, which locates each
line with a linear `self.lines.index()` — and the walk has no early
exit (`lineparser.py`, the section-header branch). Measured 2026-11-29:

- 8,800 lines / 200 sections → 9.6 s
- same size / 20 sections → 1.07 s
- profile: 90% of total runtime in `list.index` (875,800 calls, all
  from `previous_line`); the rest of the pipeline is ~0.3 s

Verdict: not worth it at typical module scale (milliseconds), and even
at massive scale the cost is seconds, not minutes. Fix shapes for a
refactor:

- O(1) line-position lookup (an id→index map) — note that
  `create_line_before` inserts lines during processing, so the map
  needs maintenance there;
- or a stack of open sections, closing on each new header, which
  removes the backward walk entirely.

## Walk consolidation — deferred to the refactor

- The comment-block skip is repeated three times in `condmap.py`'s
  forward content walks, which deliberately differ: the first walk
  keeps blank lines and attribute entries, the second keeps attribute
  entries, the third skips everything. Consolidating them means
  parameterizing those differences — structure change, not a fix.
- `lineparser.py` has hand-rolled backward walks (the block-prefix
  walk-back and the section-end walk-back) that partially mirror
  `previous_content_line` / `next_content_line`.

## Revisit-on-complaint items — deliberate status quo

- The inline-directive warning (UNSUPPORTED for a directive not at line
  start) also fires on text that merely *mentions* directive syntax:
  backtick-quoted prose, escaped `\ifdef::x[]`, attribute values
  (`:description: use ifdef::x[] to ...`), block attribute lines
  (`[caption="ifdef::x[]"]`) and block titles. All of those are inert
  in asciidoctor, but the check stays deliberately overly vigilant: it
  exists to catch the genuine mid-line directive, which asciidoctor
  silently ignores (verified by rendering), making the author's intent
  fail quietly. Revisit only if a user reports the false positive.
- The nested-conditional rejection also fires when an outer conditional
  wraps a verbatim block containing directive lines. That is correct:
  asciidoctor processes directives inside verbatim blocks as REAL
  conditionals (verified — `ifdef::ghost[]` content inside a `----`
  block is dropped when ghost is undefined), so the nesting is real.
  Authors who want to *show* directive syntax inside a listing must
  escape it (`\ifdef::x[]`), which does not trigger the rejection.
  Revisit only if a user complains.
- An ifndef whose complement is empty (the attribute covers every value
  of its property — e.g. a single-value property) is rejected as
  UNSUPPORTED rather than made configurable: DITA filtering includes by
  default and needs at least one value to exclude, so the fix belongs
  in the configuration (give the property another value, even one never
  used in builds). If a genuine use case for a "conditional no-op"
  appears, revisit.

## Suggested, low priority

- Cell spec `N.M*` (a repeat count with a dot): the parser takes `M` as
  a rowspan; asciidoctor ignores it (`parser.rb:2526`, where only
  `colspec` is used for `*`). Two probes showed no wrong output and the
  syntax is odd — leave the hand-coded cell-spec logic alone unless a
  real failing case appears.
- TODO at `condmap.py`'s partial gate: ending a conditional on a joiner
  (text, then `+`) is rejected by the first/last state comparison;
  maybe add some way to condition joiners someday.
- The duplicate `next_line` recompute in the SINGLE_LIST_ITEM branch
  (`condmap.py`) is commented out rather than deleted, for an easy
  step-back; delete it for good once confidence settles.
