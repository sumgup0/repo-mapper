# Archetype: library

The reference outline for a repository whose product is an **importable API**
consumed by other code: a package, an SDK, a plugin, a set of reusable
components. There is no long-running process and no single control flow - the
caller supplies that.

The lightest of the five archetypes. `core/reference/archetype-pipeline.md`
remains the reference for the structural rules and citation discipline; this
file states only what differs.

---

## When this archetype applies

- A publishable manifest (`pyproject.toml` with a build backend, `package.json`
  with an `exports`/`main` field, `Cargo.toml` with a `[lib]` target, a `.gemspec`).
- No entrypoint of kind `server`, and any `cli` entrypoint is a thin convenience
  wrapper rather than the product.
- A public surface expressed deliberately: `__init__.py` re-exports, an
  `index.ts` barrel, an `__all__`, a `pub use` block.
- Tests that read as usage examples rather than as service integration tests.

---

## Structural rules

Identical to the pipeline archetype:

1. Start at `##`; never write a `# ` heading.
2. Only `##` and `###` reach the sticky nav.
3. Section titles unique document-wide. A library guide repeats sub-headings per
   module, so qualify: `### Client module surface`, not a second bare
   `### Surface`.
4. Confidence tags on every structural claim; citations on their own line.

---

## The outline

```markdown
## Overview                              (ANCHOR)
## Public API surface                    (MIDDLE)
## Core concepts                         (MIDDLE)
## <Module> module                       (MIDDLE - one per significant module)
## Extension points                      (MIDDLE)
## Data model                            (MIDDLE - only if it has one)
## Architecture                          (ANCHOR)
## Module graph                          (ANCHOR)
## Stubs, fallbacks, and experimental code (ANCHOR)
## Run locally                           (ANCHOR)
## Known limitations                     (ANCHOR)
## Trust contract                        (ANCHOR)
## Understanding checklist               (ANCHOR)
```

**Overview (ANCHOR).** What problem the library solves, who imports it, and the
one-sentence shape of its API. State the Gate B evidence signal and the scan
coverage.

**Public API surface (MIDDLE).** The section a library guide exists for. A table
of the exported names: name / kind / what it is for / evidence. Read from the
actual export mechanism - the `__all__`, the barrel file, the manifest's
`exports` map - not from whatever happens to be defined at module top level.

The distinction between **public** and **internal** is the single most useful
thing this guide can establish, and static reading can usually settle it: an
underscore prefix, an `internal/` or `_private/` directory, absence from the
export list. Where it cannot be settled, say so rather than guessing - a reader
who treats an internal helper as public writes code that breaks on a patch
release.

**Core concepts (MIDDLE).** The three-to-six nouns a caller must understand
before the API makes sense. Domain callouts with `why:` citations; omitted
entirely when the evidence ledger is `NONE`.

**Per-module sections (MIDDLE).** One `##` per module that is part of the public
surface. Skip internal modules unless they are load-bearing for understanding.

**Extension points (MIDDLE).** Protocols, abstract base classes, hooks,
registries, plugin discovery. Only when they exist - an invented extension point
is worse than none.

**Run locally (ANCHOR).** For a library this is install, import, and one
minimal working call, plus how to run the test suite. Cited to the manifest and
test config.

The remaining anchors behave exactly as in the pipeline archetype.

---

## Worked example

Still required, adapted: **one realistic usage snippet** - install, import,
construct, call, and the shape of what comes back. Taken from the repository's
own tests, README examples, or docstrings, and cited to them; never invented. If
the repository has no example anywhere, say so, and build the smallest snippet
the tests justify.

---

## What a library guide should not do

- **Do not transcribe the API reference.** Generated signature listings are what
  the docs tooling is for. This guide explains the shape and the intent; it names
  the surface and links the reader to the files.
- **Do not invent a control flow.** A library has no single execution path. A
  flowchart of "how the library runs" is fiction; a flowchart of *how the pieces
  relate* is not.

---

## Diagram budget for this archetype

**2-4 diagrams** for a sub-2k LOC library. This is a floor-adjacent budget: two
is a complete, honest library guide.

| Section | Type | Count |
|---|---|---|
| Public API surface | `flowchart` | 1 (surface and the pieces behind it) |
| Module graph | `flowchart` | 1 |
| Data model | `erDiagram` | 1, only if it has a real data model |
| Extension points | `flowchart` | 1, only if they exist |

No `sequenceDiagram` unless a genuine 2-hop internal call chain exists, and no
`stateDiagram-v2` unless a real state field does. The ~25-node cap applies. See
`core/reference/diagram-cookbook.md`.
