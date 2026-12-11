# L4 diagnostics fixtures

Recorded diagnostics from **`gsim-core`'s own contract**, copied here byte for byte.

| | |
|---|---|
| Source | `GLODI-Engineering/gsim-core`, `docs/contract/fixtures/` and `docs/contract/codes.json` |
| Contract | `docs/contract/l4-diagnostics.md` (gsim-core#155) |
| Commit | `9865cf19f81029c3b65393a7f02207c9dc063884` (the `v0.19.0` release) |
| `schema_version` | 2 (`codes.json`) |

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
- `compile-pid-integral-time-zero.json` — an ideal-form PID with $T_i = 0$, which would be an
  infinite integral gain $K_i = K_p / T_i$: `where.blocks` and `fields.param`, mapped here to no
  typed exception class.
- `compile-retired-param.json` — a refusal with structured `fields` and a `hint`. No longer
  producible upstream (a PID asking for the ideal form now compiles); `gsim-core` keeps it
  deliberately as the shape of a refusal with a `hint` (gsim-core#185).
- `compile-underivable-define.json` — the refusal with `fields` and `where.blocks` (the block
  whose define failed, since gsim-core#218), mapped here to no typed exception class, so it is also
  the ordinary "a code this package does not special-case" path.
- `compile-unknown-bus-member.json` — `fields` holding a list (`declared`), which a renderer must
  not assume is a scalar.
- `parse-minimal.json` — rule 3: a record with `where.netlist_line` and nothing else. No `fields`,
  no `when`, no `hint`.
- `solve-duty-out-of-range.json` — a `warning` on a run that exits `0`, reported once per block:
  `where.element`, `when`, and `fields.bound` as the end of $[0, 1]$ the duty went past.
- `solve-lcp-ray-termination.json` — rule 3 at its starkest: `code`, `severity`, `fields.reason`
  and `message`, with **no `where` and no `when`**, because `LcpError` is a fieldless enum. The
  record this package's own former `_DEBUG_VARIANT_RE` existed to fake. It grows a `when` and a
  `where` under general-simulator#187, and the same reader reads it then.
- `solve-non-finite-block-output.json` — a located solve `error` that is not a `DaeError`: the
  engine abandons the run when a block output stops being a finite number, `where.element` naming
  the block and `fields.output` the column.
- `solve-sample-period-below-step.json` — the first solve record from a run that **completed**:
  a `warning` written beside exit code `0`, with `fields.dt` and `fields.ts`.
- `solve-table-input-out-of-range.json` — a `warning` like the duty one, `fields.bound` being the
  table's last `x` the input was read past.
- `solve-wave-capture-too-short.json` — the engine's half of rule 2 (`where.element`) with
  `fields` the consumer does not have to understand.
- `unknown-code-from-a-newer-producer.json` — **rule 4**: a code no consumer has heard of, with
  nested `fields`, must render rather than crash or be dropped.

`codes.json` is `gsim-core`'s own gated code list: the `build` and `compile` codes it raises,
generated from its code. Since gsim-core#207 (`schema_version` 2) it is not the whole vocabulary;
the engine's `solve`, `parse` and `io` codes are declared in general-simulator's
`docs/contract/solve-codes.json`, which nothing here needs or copies. It is **not** read at run
time — see `gsim_tools/diagnostics.py` on why this package carries no copy of the vocabulary — and
exists here only for `tests/test_schematic.py`'s gate over the typed-exception table: a code
`gsim-core` raises that this package neither maps to a class nor lists as deliberately generic
fails that test, which is the one durable half of the closed #17.

## Generated, not hand-written

Since gsim-core#219 the five `build-` and `compile-` records are generated from `gsim-core`'s own
output and compared whole by its tests, and each `message` says only what happened: the advice is
in `hint`. The earlier disagreement — `compile-underivable-define.json` naming two blocks the
producer never emitted (gsim-core#161) — closed with gsim-core#218, and the regenerated record is
what a run produces.

These bytes can be newer than `BINDING_COMMIT` in `tests/conftest.py`, which pins a gsim-core
release: the contract follows gsim-core master, the binding follows releases.
