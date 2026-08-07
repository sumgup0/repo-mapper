# Codex adapter - SCAFFOLD, NOT WIRED IN v1

**This file is a pointer, not a driver.** Nothing here is implemented or
exercised by the test suite. v1 ships one adapter (the Claude skill at
`skills/repo-mapper/SKILL.md`) and validates `core/` against it. This document
records what a Codex driver would have to supply so that building it later is a
thin adapter rather than a rewrite. The deferral rationale lives in
`core/playbook/roadmap.md` ("Codex adapter").

## What the adapter owns, and what it must not touch

`core/` is runtime-agnostic and stays that way - scripts, schema, assets,
reference files, and the phase playbook are shared verbatim. An adapter carries
only discovery/entry, gate UX bindings (conversational for Claude, stdin for
Codex), and run-directory bookkeeping for `--continue`. No adapter may add a
phase, relax a gate, or fork the playbook.

## Root resolution and placeholder substitution

`core/playbook/phases.md` writes skill-facing paths as
`${CLAUDE_PLUGIN_ROOT}/core/...` - a deliberate, documented exception to the
no-runtime-names rule (design section 4, reconciliation note 2026-08-05),
because the playbook is authored against the adapter that ships in v1.

The Codex driver resolves its own installation root (the directory containing
`core/`) and substitutes it for `${CLAUDE_PLUGIN_ROOT}` wherever the playbook
uses it, before handing playbook text to the model or running a command from it.
It must not rewrite `core/` to suit itself. The same ephemerality rule applies:
**never write run state under the installation root** - outputs go under the
working directory, in `artifacts/repo-guide/<repo>-<ref>/`.

## The same three CLIs, the same exit contract

Subprocess calls, stdlib-only Python, no new dependencies:

- `core/scripts/build_repo_map.py <repo> --out <run-dir>/repo-map.json`
  (`--plain-dir` for a non-git target; `--max-tokens` is a best-effort ceiling,
  not a bound).
- `core/scripts/check_identifiers.py <run-dir>/guide.md <run-dir>/repo-map.json
  --report <run-dir>/coverage-oracle.json`.
- `core/scripts/render_html.py <run-dir>/guide.md --out <run-dir>/guide.html
  --title "<Repo> - Architecture Guide"`.

The oracle's exit contract belongs to the shared core, not to adapter policy -
the driver branches on the exit code AND the report file's existence: `0` = no
hard failures, report written, proceed to render; `1` = hard failures, report
written, do not render; `2` = tooling or usage error, no report written, fix the
invocation. Treating "non-zero" as one case conflates a fabricated citation with
a mistyped path. Soft flags stay advisory: a non-zero count is normal and the
driver must not gate on it.

## Gates over stdin

Gate A and Gate B are real stops in every adapter. Where the Claude skill asks
conversationally, the Codex driver writes the gate payload to stdout and blocks
on a line from stdin:

- **Gate A** emits the scan's headline facts and reads an optional domain brief.
  An explicit skip is a valid answer; EOF or an empty stream is not an answer
  and must not be read as a skip.
- **Gate B** emits the direction summary, evidence signal, archetype, proposed
  outline, and what was deprioritized, then reads exactly one of
  `confirm` / `comment` / `redirect`. On confirm it writes `outline.md` before
  Phase 3 begins. Anything else re-emits.

A non-interactive run therefore stops at Gate A rather than proceeding
unattended. That is the intended v1 behavior. If an unattended batch mode is
ever wanted, it needs an explicit opt-in flag and its own design pass (Gate B
is the design's core hallucination guard, so auto-accepting it is a real
tradeoff, not a wiring detail) - never a workaround that treats EOF as consent.

## `--continue` over the on-disk artifacts

Resumability needs no new state: every phase already persists its artifact under
the run directory, so `--continue` reads that directory and resumes at the first
missing artifact, per the resumability table in `core/playbook/phases.md`.

| Present in the run dir | Means |
|---|---|
| `repo-map.json` | Phase 1 done. Re-scan only for a new ref. |
| `evidence-ledger.json` | Phase 2 done; the evidence signal is known. |
| `outline.md` | Gate B was confirmed. **Absent means it was not** - never infer a confirm from a partially written `guide.md`. |
| `guide.md` | Resume at the first outline section with no matching heading. |
| `coverage-oracle.json` | Phase 6 ran; its presence plus the last exit code identifies which of the three exit paths was taken. |
| `coverage-summary.json` | Terminal artifact. |

A resumed run re-reads these files rather than trusting a recollection of an
earlier run, and a gate confirmation does not survive a re-scan: if
`repo-map.json` is rebuilt at a new ref, Gate B is asked again.
