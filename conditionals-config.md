# Conditional configuration: multi-property spec

This document specifies the enhanced configuration format for
`preprocess_conditionals.py`, enabling conditioning on multiple DITA
properties (`otherprops`, `product`, `audience`, `platform`) with optional
per-attribute value translation. The old flat list file remains supported
unchanged.

Status: **implemented**. Enforced by the test suite in `tests/`.

## Motivation

The current implementation has two limitations:

1. Only one role — which becomes a single DITA property — is supported
   (`otherprops`, or whatever is passed via `--attribute`).
2. The value emitted as the property value is always the exact same string
   as the `ifdef` attribute name; no translation is possible.

The new configuration removes both limitations while keeping the old
flat-list workflow byte-for-byte compatible.

## Configuration formats

### Legacy: flat list file (unchanged)

One attribute value per line:

```
azure
aws
onprem
```

Behavior is exactly as before: every listed value maps to a single property
(selected by `--attribute`, default `otherprops`) with identity translation.
Internally, a legacy file is converted into the new configuration structure
(see below) so that both formats share one code path.

### New: JSON configuration

```json
{
  "default_property": "otherprops",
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
    },
    "platform": {
      "aws": null
    }
  }
}
```

Structure:

- `properties` (required): map of DITA property name → attribute
  definitions. The property name is what appears in the generated role
  (`product:openshift` inline, `role="product:openshift"` in blocks).
- Each key under a property is the exact string used in
  `ifdef::...[]` / `ifndef::...[]`:
  - `null`, or an object without `"value"` — identity translation: the
    emitted value equals the ifdef attribute string (legacy behavior).
  - `{ "value": "..." }` — translation: `ifdef::k8s[]` emits
    `product:kubernetes` rather than `product:k8s`.
- Array shorthand: `"product": ["openshift", "kubernetes"]` is equivalent
  to all-identity mappings under that property.
- `default_property` (optional, default `"otherprops"`): informational
  default; reserved for future use (e.g. a possible mixed-properties
  fallback). It does not change any behavior in this version.

Property names are not validated against a fixed list; any syntactically
valid DITA property name is accepted (`otherprops`, `product`, `audience`,
`platform`, and others).

### Format selection

The format is determined by the command-line flag, not by sniffing file
contents:

- `--list FILE` — legacy flat list. If the file's first non-whitespace
  character is `{`, this is an error with a hint to use `--config`
  (catches pointing `--list` at a JSON file by mistake).
- `--config FILE` — JSON configuration.

With **neither** flag given, the tool searches for a default configuration
in this order:

1. `conditionals.json` (new format) — used if it exists;
2. `conditionals.lst` (legacy format) — used if it exists;
3. if neither exists, fatal error naming both searched locations.

Specifying **both** `--list` and `--config` is a **fatal error**.

## Semantics

For every `ifdef::`/`ifndef::` expression, the attributes (comma-separated
in the expression) are resolved against the configuration:

### ifdef

- Every attribute in the expression must be defined in the configuration
  (under some property). If any attribute is unknown, the conditional is
  skipped with a warning and left unchanged — same as the current
  behavior for values not in the list file.
- If the attributes in a single expression resolve to **more than one
  property** (e.g. `ifdef::a,d[]` where `a` is `otherprops` and `d` is
  `platform`), this is a **fatal error** at classification time. The error
  message names the source line and the properties involved. There is no
  clean way to render one role string spanning properties.
- Each attribute contributes one `(property, translated-value)` pair to
  the conditional.

### ifndef

- The complement is computed **per property**: `ifndef::a[]` where `a` is
  an `otherprops` attribute emits roles for **all other `otherprops`
  attributes** (with their configured translations), ignoring attributes
  in other properties.
  - Example: with `otherprops` = {a, b, c} and `platform` = {d, e, f},
    `ifndef::a[]` produces roles for `b` and `c` only.
- Mixed-property expressions error out the same as for ifdef.
- If the complement is **empty** (the named attributes cover every value
  configured for the property — e.g. `ifndef` on the only value of a
  single-value property), the conditional is **UNSUPPORTED** and left
  entirely unchanged, with an `UNSUPPORTED` log entry per occurrence.
  DITA filtering includes by default and needs at least one value to
  exclude, so an empty complement cannot be represented as roles; the
  author expects the `ifndef` to work, so it must not be silently
  dropped. The fix belongs in the configuration: give the property at
  least one more value (it may be one that is never used in builds).

### Value payload

The result of resolving a conditional is an ordered, deduplicated list of
`(property, value)` pairs:

- **Ordered** by first appearance in the configuration file (not set
  iteration order). This also fixes the current nondeterministic ordering
  of roles in output.
- **Deduplicated**: if two attributes in one expression alias to the same
  `(property, value)` pair (see alias warning below), the pair appears
  once. The same applies to ifndef complements.

## Configuration validation (at load time, before any document parsing)

1. **Attribute defined under two different properties** → **error**
   (fatal). The same ifdef string cannot map to two properties.
2. **Two attributes mapping to the same value within one property** →
   **warning** (not an error). This can be legitimate — aliasing an old
   attribute name to a canonical value — especially when the property has
   other values as well. Example: under `product`, both
   `"k8s": {"value": "openshift"}` and `"openshift": null` produce
   `product:openshift`.
3. **Property with exactly one configured value** → **warning**: an
   `ifndef` on that value will not work (it is rejected as UNSUPPORTED
   at use time — see the ifndef section). The warning fires
   unconditionally at load time, even if the value is only ever used with
   `ifdef` in the documents.

Not checked (deliberately):

- Values configured but never used in a document. The configuration is
  expected to be a superset of what any single document uses; if two
  values are configured and only one appears in the file, that is normal
  and produces no diagnostic.

## Command-line interaction

- `--list FILE`: legacy flat-list configuration only.
- `--config FILE`: JSON configuration only.
- Both `--list` and `--config` given: **fatal error**.
- Neither given: default search — `conditionals.json` first, then
  `conditionals.lst`; fatal error if neither exists (except in lint mode,
  see below).
- `--attribute`: applies to the **legacy format only** (selects the single
  property). Passing `--attribute` together with a JSON configuration is
  an **error**: the JSON file is the source of truth. This includes the
  case where the JSON configuration was found via the default search
  (`conditionals.json`) rather than via an explicit `--config` — the
  filename-based configuration is a first-class citizen, and `--attribute`
  is only meaningful when the effective configuration is a legacy list.

## Lint mode (`--lint`)

In lint mode the document is checked but not processed, and no output
file is written; issues are printed to stdout as
`file:SEVERITY:line:message` entries (severities: `DISCOURAGED`,
`UNSUPPORTED`, `FORMAT`, `FATAL`, `BUG`).

The configuration is **optional** in lint mode:

- If a configuration is available (explicit `--list`/`--config`, or the
  default filename search), it is used and linting is smarter: unknown
  attributes produce `UNSUPPORTED` entries, and mixed-property
  expressions produce `FATAL` entries — reported, but not fatal to the
  lint run itself.
- If no configuration exists, linting is structural only: conditionals
  are classified and structural issues reported, without value checks.

Single-line conditionals (`ifdef::attr[content]`) are fully supported
but logged as `DISCOURAGED` in lint output. The programmatic
`lint_file(input_file, config=None)` API mirrors this: pass a
configuration to lint with value resolution, or none for structural
linting.

## `values-ifndef.py` companion utility

The utility gains the same configuration support as the main script:

- `--list FILE` (legacy), `--config FILE` (JSON), both given → fatal
  error; neither given → default search `conditionals.json` then
  `conditionals.lst`, fatal error if neither exists.
- **JSON path:** the user-provided values are resolved through the
  configuration, so the output displays the property as well as the value
  (e.g. `product:openshift`, `role="audience:developer"`). This is what
  the updated `dotroles`/`attroles` naturally produce.
- **JSON path, mixed properties:** if the user-provided values resolve to
  more than one property → **fatal error** (the same rule as mixed
  expressions in the main script).
- **JSON path, unknown value:** a value not present in the configuration
  is a **fatal error** — unlike the main script's document scanning, this
  is an explicit interactive request, so it fails fast.
- **JSON path, inversion** (default, no `--ifdef`): per-property
  complement, identical to the main script's `ifndef` semantics. With
  `--ifdef`: the exact provided values, translated.
- **Legacy path:** behavior unchanged (whole-list inversion, identity
  values, no property shown beyond what `--attribute`-equivalent
  defaults give — it keeps using the `otherprops` default).

## Testing

A fixture-based test suite accompanies the implementation. Real documents
are too messy to isolate behavior; fixtures cover one concern each:

- legacy flat list end-to-end (byte-compatibility with current output);
- JSON config, multiple properties;
- per-attribute value translation;
- `ifndef` per-property complement;
- mixed-property expression → fatal error;
- aliasing within a property → warning + role deduplication;
- single-value property → load-time warning + empty-complement no-op;
- default filename search order (`conditionals.json` before
  `conditionals.lst`) and `--list`/`--config` mutual exclusion;
- `values-ifndef.py` in both paths.

## Backward compatibility

A legacy flat list file behaves exactly as the current release:

- one property (`--attribute`, default `otherprops`);
- identity translation for every value;
- `ifndef` complement over the whole list;
- unknown values skipped with a warning.

## Examples

```json
{
  "properties": {
    "otherprops": {
      "operator-mesh": null,
      "container-install": null,
      "aap-install": { "value": "install-aap" }
    },
    "audience": [
      "admin",
      "developer"
    ]
  }
}
```

| Source | Result |
|---|---|
| `ifdef::operator-mesh[]` … `endif::[]` around a paragraph | `[role="otherprops:operator-mesh"]` before the paragraph |
| `ifndef::admin[]` … `endif::[]` around a paragraph | `[role="audience:developer"]` before the paragraph |
| `ifdef::aap-install[]` … `endif::[]` mid-paragraph | `[.otherprops:install-aap]#…#` inline |
| `ifdef::operator-mesh,admin[]` … | **fatal error**: attributes span `otherprops` and `audience` |
| `ifndef::aap-install[]` … (single-value property) | markers removed, content unconditioned, informational log |
