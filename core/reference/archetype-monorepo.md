# Archetype: monorepo

The reference outline for a repository containing **several independently
buildable or deployable units** in one tree: multiple services, multiple
packages, or a mix of both, usually with shared internal libraries and a
workspace tool holding them together.

Lighter than `core/reference/archetype-pipeline.md`, which remains the reference
for the structural rules and citation discipline. Read that file first; this one
states only what differs.

The defining constraint of this archetype: **inter-package edges are the thing a
reader most wants and the thing v1 can least verify.** Only Python imports
resolve across packages by name. TypeScript imports, when extracted at all, resolve
by relative path, by a package's name or a path below it when that leads to a
scanned file, and, with `low` confidence, by a `tsconfig` path alias or from build
output back to its source. JavaScript imports resolve in the same ways, with the files
Node would load. What leads to no single scanned file is recorded as
`unresolved` with `low` confidence. Go imports resolve to package directories,
and in a multi-module Go repository they stop at module boundaries: imports of
another module are `unresolved` with `low` confidence, and `warnings[]` counts
them, when both `go.mod` files could be read (otherwise often `third_party`; see
`core/reference/repo-map-schema.md`). Every other language's specifiers are not
extracted (absent from `import_edges[]`, with a run-level warning). Cargo workspaces are the
exception at package level: `packages[]` holds their declared dependency graph.
Everything below is shaped by that fact.

---

## When this archetype applies

- Several `manifests[]` entries in distinct directories.
- A workspace declaration: `pnpm-workspace.yaml`, npm/yarn `workspaces`, a Cargo
  `[workspace]`, a Go multi-module layout, Nx/Turborepo/Lerna/Bazel config.
- A `packages/`, `apps/`, `services/`, or `libs/` directory with one manifest per
  child.
- More than one entrypoint of kind `server` or `cli` in unrelated directories.

Use this archetype for the **top level**. For any single unit worth its own
depth, apply the matching archetype (pipeline, web-api, library, cli) inside that
unit's `##` section.

---

## Structural rules

Identical to the pipeline archetype, and load-bearing here more than anywhere:

1. Start at `##`; never write a `# ` heading.
2. Only `##` and `###` reach the sticky nav.
3. **Section titles unique document-wide.** A monorepo guide is the worst
   offender for anchor collisions, because every package wants the same
   sub-headings. Qualify every one by package name: `### api-service overview`,
   `### web-client overview` - never two bare `### Overview` headings.
4. Confidence tags on every structural claim; citations on their own line.

---

## The outline

```markdown
## Overview                              (ANCHOR)
## Package map                           (MIDDLE)
## Shared libraries                      (MIDDLE)
## Dependency direction and layering     (MIDDLE)
## <package> package                     (MIDDLE - one per significant package)
## Build and release topology            (MIDDLE)
## Architecture                          (ANCHOR)
## Module graph                          (ANCHOR)
## Configuration                         (MIDDLE)
## Stubs, fallbacks, and experimental code (ANCHOR)
## Run locally                           (ANCHOR)
## Known limitations                     (ANCHOR)
## Trust contract                        (ANCHOR)
## Understanding checklist               (ANCHOR)
```

**Overview (ANCHOR).** What the repository as a whole produces, how many units
it holds, and which one a newcomer should read first. State the Gate B evidence
signal and the scan coverage.

**Package map (MIDDLE).** The section this archetype exists for. A table read
from `manifests[]`: package / path / ecosystem / kind (service, library, app,
tool) / what it produces. Plus one `block-beta` diagram grouping the packages.
`block-beta` is chosen deliberately because it draws **no arrows** - which is the
honest rendering when most inter-package edges are unresolved.

**Shared libraries (MIDDLE).** Which internal packages are depended on by
others, and what each one owns. Read from declared dependencies in the child
manifests - that is parsed evidence and reliable, unlike import resolution.

**Dependency direction and layering (MIDDLE).** Which packages may depend on
which. Declared dependencies give a real, citable edge set even where import
edges do not resolve, so this section is buildable without them. For Cargo, draw
it from `packages[].depends_on`, which is already resolved to manifests and
survives truncation; show `dev` and `build` edges apart from `normal` ones or
leave them out, and say which. For other ecosystems, use
`manifests[].declared_dependencies`, which is gone when `truncation_applied` is
`true`. State explicitly which edges came from manifests versus from resolved imports -
they are different strengths of evidence and a reader should be able to tell.

**Per-package sections (MIDDLE).** One `##` per significant package. Inside it,
borrow the matching archetype's shape at `###` depth, qualified by package name.
Do not give every package equal weight; two or three carry the system.

**Build and release topology (MIDDLE).** How the workspace tool orders builds,
what is published versus deployed, and what CI actually runs. Cited to workspace
config and CI files.

**Known limitations (ANCHOR).** For a monorepo this section is unusually
important and must name, explicitly:

- Which languages had no import resolution at all (everything except Python and
  Go, and TypeScript and JavaScript when `tool_versions` has `tree_sitter`).
- In a multi-module Go repository, the imports between modules, which no edge
  follows. `warnings[]` counts them when both `go.mod` files could be read; see
  `core/reference/repo-map-schema.md` for the other case.
- Path aliases and workspace imports that stayed `unresolved`, and barrel
  re-exports that were never resolved.
- Any package whose internal structure was not read.

The remaining anchors behave exactly as in the pipeline archetype.

---

## Worked example

Still required, adapted: **one cross-package flow traced end to end** - a change
or a request that starts in one package and lands in another, naming each hop and
each package boundary it crosses. This is the artifact that proves the map is
real rather than a directory listing. Cite every hop; where a hop rests on a
declared dependency rather than a resolved import, tag it `[inferred]` and say
so.

---

## Diagram budget for this archetype

**Up to about 12 diagrams.** Breadth over depth: one solid package map plus one
drill-down per significant package beats a dense graph of everything.

| Section | Type | Count |
|---|---|---|
| Package map | `block-beta` | 1 |
| Dependency direction | `flowchart` | 1 (manifest-declared edges only) |
| Per significant package | `flowchart` | 1 each (drill-down) |
| Cross-package flow | `sequenceDiagram` | 1, for the worked example |
| Build/release topology | `flowchart` | 1, optional |

**The ~25-node cap bites hardest here.** A monorepo with thirty packages cannot
be drawn in one diagram: group by layer or by domain into a `block-beta` of under
25 blocks, and push the rest into per-package drill-downs. Do not draw an arrow
for an inter-package edge that only exists as an unresolved specifier - it goes
in Known limitations. See `core/reference/diagram-cookbook.md`.
