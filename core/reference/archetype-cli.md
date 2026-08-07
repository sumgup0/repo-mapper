# Archetype: cli

The reference outline for a repository whose product is a **command-line tool**:
one or more commands, argument parsing, a set of operations, and output written
to files or a terminal.

Lighter than `core/reference/archetype-pipeline.md`, which remains the reference
for the structural rules, the significance-table discipline, and the worked
example. Read that file first; this one states only what differs.

---

## When this archetype applies

- One or more entrypoints of kind `cli` in `repo-map.json`.
- An argument parser in use: `argparse`, `click`, `typer`, `commander`, `clap`,
  `cobra`.
- A `console_scripts` / `bin` / `[[bin]]` declaration in a manifest.
- A `commands/` or `cmd/` directory with one module per command.

If the tool's real work is a staged transformation and the CLI is just its front
door, use the pipeline archetype and cover the CLI as its entrypoint.

---

## Structural rules

Identical to the pipeline archetype:

1. Start at `##`; never write a `# ` heading.
2. Only `##` and `###` reach the sticky nav.
3. Section titles unique document-wide. A CLI guide repeats sub-headings per
   command, so qualify every one: `### build command flags`, not a second bare
   `### Flags`.
4. Confidence tags on every structural claim; citations on their own line.

---

## The outline

```markdown
## Overview                              (ANCHOR)
## Command map                           (MIDDLE)
## <command> command                     (MIDDLE - one per significant command)
## Input and output contract             (MIDDLE)
## Exit codes and error reporting        (MIDDLE)
## Execution modes and flags             (MIDDLE - only if modes exist)
## Architecture                          (ANCHOR)
## Module graph                          (ANCHOR)
## Configuration                         (MIDDLE)
## Stubs, fallbacks, and experimental code (ANCHOR)
## Run locally                           (ANCHOR)
## Known limitations                     (ANCHOR)
## Trust contract                        (ANCHOR)
## Understanding checklist               (ANCHOR)
```

**Overview (ANCHOR).** What the tool does, who runs it, and when. State the
Gate B evidence signal and the scan coverage. One `flowchart` of invocation to
output.

**Command map (MIDDLE).** A table read from the parser registration: command /
what it does / key arguments / entrypoint file. This is the CLI equivalent of the
pipeline's significance table.

| Column | Rule |
|---|---|
| Command | Exactly as registered, including subcommand path. |
| What it does | One mechanical sentence. |
| Key arguments | Only the ones that change behavior, not every flag. |
| Entrypoint | A real file or dotted module; it resolves or it does not ship. |

Do not transcribe `--help`. A reader can run `--help`; what they cannot get from
it is which flags interact, which are load-bearing, and which are vestigial.

**Per-command sections (MIDDLE).** One `##` per significant command, with
`### <command> flags`, `### <command> flow`, and `### <command> output`
sub-sections as the evidence supports.

**Input and output contract (MIDDLE).** What the tool reads (stdin, paths, globs,
config discovery) and what it writes (stdout, files, exit status). Where output
lands by default, and whether it overwrites.

**Exit codes and error reporting (MIDDLE).** A table of exit codes and their
meanings, read from the code. Distinguish expected user errors (concise stderr
message, non-zero exit) from unexpected internal failures. This is a short
section that saves every scripting consumer of the tool an afternoon.

**Execution modes and flags (MIDDLE).** Only when real modes exist - a
`--dry-run`, a `--plain-dir`, a verbosity ladder, a fallback path. A
`stateDiagram-v2` is unlocked only by a real mode enum or state field, never by
a flag list alone.

**Run locally (ANCHOR).** Install and one real invocation that produces real
output, cited to the manifest and scripts.

The remaining anchors behave exactly as in the pipeline archetype.

---

## Worked example

Still required, adapted: **one full invocation traced end to end** - the exact
command line, what it reads, what each internal step does with it, what it
writes, and the exit code. Use a real fixture or sample from the repository and
cite it. Name the branches not taken: the flag that would have changed the path,
the error case that did not fire.

---

## Diagram budget for this archetype

**3-5 diagrams** for a sub-3k LOC tool.

| Section | Type | Count |
|---|---|---|
| Overview / Command map | `flowchart` | 1 (command dispatch) |
| Representative command | `sequenceDiagram` | 1 (the most important command, end to end) |
| Input/output contract | `flowchart` | 1, optional |
| Execution modes | `stateDiagram-v2` | 1, only if a real mode enum exists |
| Module graph | `flowchart` | 1 |

One representative-command sequence beats five near-identical ones: draw the
command that exercises the most of the system, and describe the rest in prose.
The ~25-node cap applies. See `core/reference/diagram-cookbook.md`.
