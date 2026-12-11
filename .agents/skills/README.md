# Skills

A skill is a step-by-step procedure written so that **any** model follows it the same way. The
rules in [`../../AGENTS.md`](../../AGENTS.md) say *what* must hold; a skill says *how* a particular
job is done.

Before starting a task, look for its skill here and follow it.

| Skill | Use it when |
|---|---|
| [`write-documentation`](write-documentation/SKILL.md) | Writing or changing any prose that claims something about this code - a module header, a README, a docstring - and **whenever code is deleted or renamed**. |
| [`write-a-gate`](write-a-gate/SKILL.md) | Adding, changing or relying on a gate - a test, a CI job, a check script - writing a list by hand, or copying a file in from another repository. |

Skills are model-neutral by rule: no skill names a particular assistant, and none depends on a
feature only one of them has.

## Copied from gsim-core

Both skills above, and the scripts that hold them (`scripts/check-anchored-statements.sh`,
`scripts/check-advertised-gates-tracked.sh`, `scripts/check-skill-copies.sh`), are written in
`gsim-core` and copied here byte for byte (owner's decision on gsim-core#158 and #170).
[`COPIED_FROM_GSIM_CORE`](COPIED_FROM_GSIM_CORE) lists them, and CI's
`shared-files-match-gsim-core` job runs `check-skill-copies.sh`, which fails when a copy differs
from `gsim-core`'s default branch. So a change to any of them is made in `gsim-core` first and
copied here after. This file is this repository's own and is not copied.
