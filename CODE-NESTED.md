# nested-support branch: what changed from main

This document describes the changes on this branch for careful review.
It is a review aid, not permanent documentation — remove it before
merging (the README entry it adds is the permanent documentation).

Two commits on top of `main`:

- `23387ee` — proof of concept (superseded by the second commit in
  behavior; kept for the history of the mechanism)
- `b0a18e6` — the bounded implementation described here

Motivation: a real module (`testing/ref-system-requirements.adoc`,
REFERENCE type, production config) legitimately nests
`ifdef::satellite-server[]` around `ifdef::disconnected[]`. On main,
nesting is blanket-unsupported. The conversion system supports roles
with several properties (`role="product:a otherprops:b"`), so nesting
with disjoint properties is expressible.

## The design rules

1. **Only a BLOCKS outer may contain a nested conditional.** BLOCKS
   means block-shaped: a whole block, a whole list, or two or more
   whole list items of a longer list. SINGLE_LIST_ITEM (exactly one
   item), PARTIAL, PART_START/GROUP (mid-item) and TABLE_ROWS outers
   cannot compose with inner marks.
2. **Properties along the nesting chain must be disjoint.** Several
   properties are AND in DITA filtering; several values of one
   property are OR. Same-property nesting means AND but would compose
   into OR — inexpressible, so it is rejected.
3. **Values are composed at classification time.** An inner
   conditional's values become `enclosing pairs + its own pairs`
   (enclosing first). The composed role expresses the AND of the
   conditions. Depth 3+ composes naturally — each enclosing
   conditional was itself composed when it was classified.
4. **The outer's processing walk skips the inner's region.** The inner
   places its own marks with composed values, so nothing is ever
   merged — the outer simply does not walk there.

Both restrictions are enforced **at the inner's classification**, not
by rejecting the outer: an inner inside a non-block outer is rejected
and left unchanged (the outer still processes); an inner sharing a
property with an enclosing conditional is rejected likewise.

## Why the scan needed no stack

`_make_map` is a forward walk whose only movement decision is how far
to skip after classifying a conditional. On this branch, every
classification branch walks into the body when nesting is present
(`idx += 1` instead of jumping past the endif), so inner conditionals
get their own classification iterations in the same walk. The outer's
classification is finished and appended before the scan enters the
body; the inner's iteration is self-contained (each conditional's
classification reads only its own region's line states, which the
parser froze before the scan ran). The one cross-iteration state the
inner uses is the appended enclosing conditional — a lookup by
containment, not walk state.

## Changes by file

### condmap.py

- `_detect_nested` is now a **silent detector**: it still walks the
  raw body looking for CONDITIONAL-topped lines and returns their
  endif ids, but no longer logs or judges. Its result is used only to
  decide whether a classification branch should walk into the body.
- **Inner-side checks**, right after `_resolve_values` in the block
  path (and a parallel block in the single-line path): find enclosing
  conditionals in `self.conditionals` by containment; if any is not
  BLOCKS → reject the inner ("Conditional is nested inside a non-block
  conditional - left unchanged"); if properties intersect → reject the
  inner ("...same property... OR where nesting means AND..."); else
  compose values. Rejections add the inner's endif to
  `end_ids_unsupported` and jump past the inner's own endif.
- **Two endif sets** in `_make_map`: `end_ids_unsupported` keeps its
  original purpose only (silencing endifs whose ifdef was judged
  unsupported); the new `end_ids_walked_into` silences the re-encountered
  endifs of SUPPORTED conditionals whose bodies were walked into. The
  END branch checks both.
- **Every classification branch** (BLOCKS, TABLE_ROWS, PARTIAL ×2,
  SINGLE_LIST_ITEM, PART_START/GROUP_START) walks into the body when
  nesting is present (`end_ids_walked_into.add(end_line_id); idx += 1`);
  BLOCKS does so unconditionally (it does not consult the detector at
  all). Without nesting, all branches jump past the endif exactly as
  on main. Rejection paths (empty body, no content, BUG guards) are
  unchanged — they still jump.

### preprocess_conditionals.py

- The block-based walk (BLOCKS / SINGLE_LIST_ITEM processing) **skips
  nested inner regions**: at the top of the walk loop, if the current
  line falls inside a conditional that is strictly inside this one,
  jump to the line after that conditional's endif. The inner placed
  its own composed marks; the outer must not touch them.
- `check_role_placed` gains the **nested exemption**: an outer whose
  entire body is covered by inner conditionals places no mark of its
  own legitimately (every classified inner carries the outer's pairs
  in its composed values), and must not raise the role-placed BUG.
  The exemption walks the body once and checks that every content
  line falls inside some inner's range — it only runs when no role
  was placed, so the cost is negligible.

### tests/test_preprocess.py

- The three tests that pinned the blanket rejection
  (`TestRejectionPaths`) now pin the bounded behavior: same-property
  inner rejected with the new message, outer processed, raw inner
  left inside.
- New `TestNestedConditionals` class: the supported composition (the
  list-item shape from the real module — composed slug
  `[.product:satellite .otherprops:disconnected]#{empty}#` on the
  inner's item, plain outer slugs on the rest), the fully-covered
  outer (no mark, no BUG), and the non-block-outer rejection (PARTIAL
  outer processes, inner raw).

### README.md

- The "Nested conditionals" restriction entry now states the bounded
  rule instead of blanket rejection.

## Accepted states (deliberate verdicts, know them when reviewing)

1. **A rejected inner stays as a live directive inside the processed
   outer's marks.** Example output (PARTIAL outer, same-property
   inner): `[.otherprops:azure]#mid text / ifdef::aws[] / more /
   endif::[] / tail#`. Both gates still apply — the role at DITA
   level, the live directive at asciidoctor level — and the author is
   warned by the inner's UNSUPPORTED entry. Not great, accepted.
2. **An inner inside an UNCLASSIFIED outer** (e.g. the outer's
   attribute is unknown, so the outer was rejected before the
   inner-side checks could see it) processes and gets marked while
   the outer stays raw. This is pre-existing behavior on main
   (probed: identical output), unchanged by this branch and out of
   the instructed scope.
3. **The R6-2 shape changed outcome**: an outer wrapping a verbatim
   block that contains directive lines. On main the outer is rejected
   whole (blanket nesting rejection); on this branch the outer
   processes (BLOCKS) while the directive lines inside the verbatim
   block are individually rejected as "conditional inside a verbatim
   block" and stay live. The verbatim block itself is jumped over by
   the outer's walk, so the outer marks around it.

## Verification

- The real module (`testing/ref-system-requirements.adoc` with the
  production config): processes with zero UNSUPPORTED/BUG entries;
  the nested item carries
  `[.product:satellite-server .otherprops:disconnected]#{empty}#`,
  the outer-only item `[.product:satellite-server]#{empty}#`.
- Full suite: 249 tests passing (246 on main + 3 new − 3 rewritten),
  zero `:BUG:` hits in the end-to-end BUG-flag check.
- Probed individually: same-property nesting (both block and
  single-line inners), non-block outer, fully-covered outer, the
  supported composition, and the real file.

## Where to look hardest when reviewing

- The inner-side checks' placement (after `_resolve_values`, before
  the classification gates): they use `top_state.get("end_line")`
  rather than the later-fetched `end_line`, and run for every
  conditional — a top-level conditional finds no enclosing and pays
  only a list scan.
- The five `idx` walk-in sites in the classification branches: the
  pattern is identical at each; a missed site would mean an inner
  silently skipped (no warning, stays raw inside a processed outer).
- The walk skip in `process_conditionals`: containment is strict
  (`cond.start_id < cand.start_id and cand.end_id < cond.end_id`),
  and the jump target (`next_line` of the inner's endif) cannot
  overshoot the outer's own endif.
- `check_role_placed`'s exemption walk mirrors the content-line
  definition used elsewhere (non-blank, not CONDITIONAL /
  LINE_COMMENT / ATTRIBUTE_DEFINITION); comment blocks are not
  excluded there — a fully-covered outer whose body contains a
  comment block outside inner ranges would still be flagged, which
  is the conservative direction.
