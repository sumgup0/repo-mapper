# Roadmap - deferred, out of v1 scope

Everything on this page is **explicitly not part of v1**. It lives here rather
than in the phase playbook so that a run never trips over a capability the tool
does not have.

Two rules about this file:

- **Nothing here is available.** If a request needs one of these, say plainly
  that it is out of scope for v1 and offer what v1 does support.
- **Nothing here is a defect.** Each item was considered and deferred on
  purpose, with a reason recorded below.

---

## Deferred capabilities

### PR-level mode

Guide a **pull request** instead of a whole repository: Phase 0 gains a
`--pr <n>` path that diffs the PR, and Phase 3 scopes deep dives to the changed
subsystems plus an impact/risk read.

Reuses the scanner and the renderer unchanged. Most likely lands as a sibling
skill sharing the same `core/`, not as a flag on this one - the gate UX and the
output shape are different enough that folding both into one entry point would
make the common case worse.

**Deferred because:** v1's acceptance signal is a whole-repository guide measured
against a gold standard. PR mode is a different product with the same engine, and
shipping it alongside v1 would split the validation effort.

### Deep mode

Phase 3's per-section deep dives swap from inline generation to **parallel
subagents**, one per section, behind the same interface. Gates and rendering are
unchanged; only the execution strategy differs.

**Deferred because:** the interface seam is designed in (Phase 3 sections are
already independent and each persists its own artifact), so this can be added
later without reworking anything. Building it in v1 would add an orchestration
layer before there is evidence that inline generation is the bottleneck.

### Codex adapter

`adapters/codex/AGENTS.md` drives the same runtime-agnostic `core/` scripts, with
stdin-based gates in place of a conversational gate and a `--continue` affordance
over the on-disk phase artifacts.

The resumability design exists precisely so this adapter is a thin driver rather
than a rewrite: every phase already persists its artifact, so `--continue` is a
matter of reading the run directory and resuming at the first missing artifact.

**Deferred because:** v1 ships one adapter and validates the core against it. The
scaffold is a stub, marked not wired.

### Depth pass over ops and test infrastructure

A second reading pass targeted at what the first one consistently skims: CI
workflows, Dockerfiles and compose files, deploy scripts, and the test tree.
These are read for inventory (they appear in `files[]`, and their absence from
the guide is disclosed in "NOT verified") but rarely cited, so the guide
describes the application well and its operational shape thinly.

Measured on the reference run: 59 of 142 files cited, with the whole `tests/`
tree beyond four fixture files, both Dockerfiles, `.github/workflows/ci.yml`
and every `deploy/` script uncited.

**Deferred because:** this is a product decision about how much a guide should
cost, not a defect. The current behavior is honest - the trust contract states
the coverage and the NOT-verified list names the gaps - and raising coverage
means either a longer run or a narrower guide. Related: **a domain-expert
Gate C**, where a human with subject knowledge reviews claims a static scan
cannot reach (in the reference run, whether its curated domain data is correct). v1 states such limits rather than resolving them.

---

## Watch items

Known, real, non-blocking. None of these change behavior a user sees; each is
recorded so it is not rediscovered as a surprise.

### `validate.py` duplication

`_validate_files` / `_validate_entrypoints` / `_validate_stubs` /
`_validate_config_files` each hand-roll the same "for each item, check the
required keys are present" loop, unlike `import_edges[]` / `manifests[]` which
correctly share `_validate_truncation_conditional_array`. Extracting one shared
`_validate_required_fields_array` helper would cut roughly 50 duplicated lines to
one helper plus four one-line callers, behavior-preserving by construction.

**Status:** low priority. Do it opportunistically if `validate.py` is touched
again; not worth its own pass.

### Duplicate heading slug disambiguation

Two `##`/`###` headings with identical text produce colliding `id` and
`href="#..."` slugs: invalid HTML, and the second instance is unreachable by its
own nav anchor.

Confirmed real, and **not** a cheap fix. The renderer's heading-id assignment and
its nav builder are two independent traversals of the same document, recognizing
different heading levels by different mechanisms. A naive per-module "count how
many times I have seen this slug" counter would compute *different* disambiguated
slugs in each traversal, silently reintroducing the same nav/id mismatch in a
subtler form that looks fixed but is not. A correct fix needs either a shared
document-scoped slug registry threaded through both call sites, or one unified
heading traversal both consume.

**Status:** deliberately addressed at the authoring level in v1 instead. Every
archetype requires section titles to be unique document-wide, and qualifies the
repeat cases by name ("Payment Gateway Overview", not a second bare "Overview").
That is also the better outcome for a human reader, independent of the anchor
bug. The mechanical fix stays on the list for the case where authored content
alone proves insufficient.

### Renderer duplication

The block renderer's fence, HTML-comment, and table block types each hand-roll
their own "collect lines until a terminator or EOF" lookahead loop; the render
CLI's three sequential file reads each hand-roll an identical
read-catch-report shape differing only in the path and label in the message.

**Status:** same low-priority bucket as `validate.py`. Cheap and
behavior-preserving; do it opportunistically if those files are touched again.

### Oracle resolution-set caching

`check()` rebuilds its three valid-reference sets (file paths, the reconstructed
dotted-module map, coarse module names) from scratch on every call - O(files)
work per call. Fine for one guide per scan, which is the only pattern v1 has.

**Status:** if a real workload ends up calling `check()` repeatedly against the
same map (several guide variants, or a per-section loop), hoist the set building
into a small object built once and passed in. Profile first; do not do it
speculatively.

---

## Closed, recorded here so it is not reopened

- **Dotted-symbol naming for src-layout repositories.** Was worse than cosmetic:
  the scanner could not resolve its own repository's imports and the oracle
  hard-failed real importable names. **Resolved** by the additive dual-key module
  map - every full-path key is kept and importable-name keys are registered
  alongside, collision-safe and namespace-package-guarded. Both forms now
  resolve.
- **The plugin-root referencing mechanism.** Confirmed against official
  documentation; the top-level `core/` layout stays as designed.
- **The Mermaid version.** Pinned and vendored at 11.16.0.

---

## Not on this roadmap at all

Declined during design review, recorded so they are not re-proposed as
oversights:

- **tree-sitter as a hard dependency.** Compiled per-platform bindings undercut
  the zero-install floor and cross-runtime portability. It is an
  optional, runtime-detected accelerator for TypeScript and JavaScript instead; without it the scan
  still runs.
- **Regex-based multi-language import resolution.** Python edges come from `ast`,
  TypeScript and JavaScript edges from an optional real parser. Every other language's source
  files are never processed for edges at all - they produce no `import_edges[]`
  entries, not `unresolved` ones - and a single run-level warning records the
  omission. Guessing edges with regex would trade the under-draw guarantee - the
  guarantee the whole anti-hallucination stack rests on - for arrows nobody can
  trust. Multi-language resolution arrives
  through the optional-accelerator seam or not at all. JavaScript uses it with
  Node's file order. TypeScript uses it for
  relative and `#name` imports, for `tsconfig` path aliases (R15), and for the
  names of workspace packages and the files below them, traced from build output
  to source where the config says how (R14, R21, R22, 2026-12-21). `exports`
  entries with a `*` and project `references` are not followed; see the
  [requirements document](https://github.com/sumgup0/repo-mapper/blob/v1.0.3/docs/brainstorms/2026-08-18-ts-import-accelerator-requirements.md).
