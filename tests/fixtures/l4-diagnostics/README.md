# L4 diagnostics fixtures

Recorded diagnostics from **`gsim-core`'s own contract**, copied here byte for byte.

| | |
|---|---|
| Source | `GLODI-Engineering/gsim-core`, `docs/contract/fixtures/` and `docs/contract/codes.json` |
| Contract | `docs/contract/l4-diagnostics.md` (gsim-core#155) |
| Commit | `34fdaf34bb51322a059911226f563ecc9d39838f` |
| `schema_version` | 1 (`codes.json`) |

## Why they are copied and not fetched

The contract says it plainly: *"Both producers and both consumers test against **the same bytes**.
A contract whose examples are prose is a contract two readers implement two ways — which is how
this project got here."* `gsim-core` is a separate repository and is not checked out in this
repository's CI, so the bytes are committed here. They are **data, never edited**: a fixture that
disagrees with the producer is worse than no fixture, so a change upstream is re-copied rather
than patched, and the commit above is what says which upstream state these are.

The same bytes are copied into the editor's `tests/fixtures/l4-diagnostics/`, for the same
reason and by the same rule. The two copies are expected to be identical; when they are not, the
older one is the one to re-copy.

## What each one pins

- `build-port-kind-mismatch.json` — rule 2's document half, `where.blocks` + `where.port`.
- `compile-retired-param.json` — a refusal with structured `fields` and a `hint`.
- `compile-underivable-define.json` — the refusal with `fields` and `where.blocks`, mapped here to
  no typed exception class, so it is also the ordinary "a code this package does not special-case"
  path.
- `compile-unknown-bus-member.json` — `fields` holding a list (`declared`), which a renderer must
  not assume is a scalar.
- `parse-minimal.json` — rule 3: a record with `where.netlist_line` and nothing else. No `fields`,
  no `when`, no `hint`.
- `solve-lcp-ray-termination.json` — rule 3 at its starkest: `code`, `severity`, `fields.reason`
  and `message`, with **no `where` and no `when`**, because `LcpError` is a fieldless enum. The
  record this package's own former `_DEBUG_VARIANT_RE` existed to fake. It grows a `when` and a
  `where` under general-simulator#187, and the same reader reads it then.
- `solve-wave-capture-too-short.json` — the engine's half of rule 2 (`where.element`) with
  `fields` the consumer does not have to understand.
- `unknown-code-from-a-newer-producer.json` — **rule 4**: a code no consumer has heard of, with
  nested `fields`, must render rather than crash or be dropped.

`codes.json` is the contract's gated code vocabulary. It is **not** read at run time — see
`gsim_tools/diagnostics.py` on why this package carries no copy of the vocabulary — and exists
here only for `tests/test_schematic.py`'s gate over the typed-exception table: a code `gsim-core`
raises that this package neither maps to a class nor lists as deliberately generic fails that
test, which is the one durable half of the closed #17.

## One known disagreement with the producer, upstream's to close

`compile-underivable-define.json` records `where.blocks: ["buck1", "L_F"]`, but `gsim-core`'s
`diagnostic.rs` maps `CompileError::UnderivableDefine` to no `where` at all — it carries `fields`
and nothing else. The fixture is the contract's illustration of the shape; the producer is what a
run actually emits. gsim-core#161 is the issue for filling it in, and nothing here waits on it: a
record that gains a `where` later is read by the same code, which is the whole point of reading
the record. No test in this repository asserts that this fixture's `where` is what a live
`gsim_py` produces for that refusal.
