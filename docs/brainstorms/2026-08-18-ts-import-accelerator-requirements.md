---
date: 2026-08-18
topic: ts-import-accelerator
status: decided 2026-08-19 - phase A approved for planning; phase B deferred; amended 2026-12-17; R14 approved 2026-12-18
---

# TypeScript import edges via an optional tree-sitter accelerator

## Summary

Add an optional, runtime-detected accelerator that lets the scanner extract and
resolve TypeScript/TSX import edges with the same under-draw guarantee the
Python `ast` path has today. The stdlib-only floor stays exactly as it is: when
the accelerator is absent, TypeScript files are still never processed for edges
and the map says so. Extraction (needs tree-sitter) is deliberately separated
from resolution (pure stdlib, against the scanned file list), so the resolver is
the reusable seam and tree-sitter is only the specifier source.

---

## Third amendment, 2026-12-21

**R14 follows TypeScript's order.** A comparison of random packages with TypeScript
6.0.3 found edges for a package's plain name that TypeScript does not draw. R14 is
updated in place with these rulings, which replace parts of the 2026-12-18 ones:

- **Conditions are tried in the order the package writes them**, not in the fixed
  order `types`, `import`, `default`. When `node` or a versioned `types@...` comes
  first, nothing is drawn: whether it applies depends on settings.
- **A target of `exports` is taken as written.** It must start with `./`, and no
  extension or `index` is added, as R22 already had it.
- **Without `exports` the order is `typings`, `types`, `main`, `module`.** It was
  `types`, `module`, `main`. TypeScript never reads `module`, but bundlers do, so
  a package that has only that field keeps an edge, at `low`, unless its directory
  has an index file that TypeScript would take instead. A package with
  `typesVersions` and no `exports` is not followed.
- **TypeScript looks for a TypeScript file everywhere before it takes any other.**
  An entry that leads to a JavaScript file is therefore not followed when a later
  condition leads to a TypeScript file, when the package directory has a TypeScript
  index file (without `exports`), or when `typings` or `types` names it.
- **An alias to a package's directory does not read its `exports`** (R15), because
  TypeScript does not. The edge is drawn when the other fields, or the index file,
  lead to the same file, and when the directory has neither.
- **R11's mapping covers every file TypeScript tries:** `.jsx` also as `.ts` and
  `.d.ts`, `.mjs` as `.d.mts`, `.cjs` as `.d.cts`.
- **One deliberate difference stays:** an entry that names a stylesheet or another
  file that is not a script is still drawn, as it is for a relative import.

Measured on 120,000 generated imports, about 67,000 of them of a plain name without
an alias. The generator makes unusual packages on purpose, so the rates say nothing
about real ones. Edges that TypeScript does not draw, plain names with and without
an alias: none are left except for `module` alone and for stylesheets.

Not covered: `require` for an import from a CommonJS file, and the entry
`index.ts` of a package whose fields name nothing.

Approaches considered: dropping `module` altogether (stricter, but bundlers do read
it and nothing in the package contradicts it), and drawing nothing whenever
`module` and `main` differ (loses the edge TypeScript is sure of).

## Second amendment, 2026-12-21

**R21 and R22 approved.** After R15 the acceptance workspace has 180 unresolved
TypeScript imports, all naming its own packages. 163 lead to one package whose
entries are build output that git ignores (`./dist/index.js`), and 17 name a file
inside a package that has no `exports`. The two rules cover all 180, so resolved
edges should go from 1,765 to 1,945.

- **The 2026-12-18 ruling that build output is not traced to its source is
  reopened.** Its reason was that nothing says which source a file was built
  from. The package's own `tsconfig.json` says it when it sets both the output
  directory and `rootDir`, and TypeScript maps one to the other the same way for a
  package that imports itself. Without both settings the ruling stands, and
  `dist` is never taken to mean `src`.
- **R21 edges are always `low`.** The package may be built by another tool than
  the one its `tsconfig.json` configures.
- **R22 replaces the end of R14**, which left every subpath unresolved.

Not covered, and listed as limits in the docs: `exports` entries with a `*`;
directories set only in a build tool's own config or in another file, such as
`tsconfig.build.json`; a package without `rootDir`; a package with
`typesVersions` and no `exports`, for subpaths; JavaScript sources.

Approaches considered: reading the build command (free text of one tool) and
scanning the output directory (ignored by git, often absent, and not what a reader
wants to see). The config is parsed evidence that is already read for R15.

## Amendment, 2026-12-21

**R15 approved.** On the acceptance workspace 897 imports use an alias, all of
them matched by one rule (`"@/*": ["./src/*"]`), and applying that rule by hand
finds a scanned file for all 897. That map would go from 868 resolved TypeScript
edges to 1,765. R15 is updated in place with these rulings:

- **Confidence stays `low`** (the 2026-08-19 ruling). One workspace with one
  rule is not enough evidence. The results are compared with a separately
  installed copy of TypeScript, so that promotion to `high` can be decided later.
- **An unscanned `extends` no longer disables aliases that can be read.** Many
  projects extend a config from an npm package (`@tsconfig/node20`), which is
  never scanned, and would have lost the aliases they define themselves. Aliases
  are off only when no readable config in the chain has `paths` or `baseUrl`.
- **Matching follows TypeScript 6.0.3**, read from its source: aliases before
  package names, an exact name first, then the longest text before the `*`, the
  first declared on a tie. A config's own `paths`, even an empty one, replaces
  the inherited one. `baseUrl` is relative to the config that declares it, and
  `paths` targets to `baseUrl`, or else to the config that declares `paths`.
- **Corrected while implementing:** `baseUrl` is tried only when no rule matches,
  not when a matching rule finds no file. TypeScript stops at the rule, so the
  first wording would have drawn false edges. A comparison of random projects
  with TypeScript 6.0.3 showed it.
- **Added after review:** an import that R14 already resolves keeps that result
  when the alias leads to the same file, since `package.json` proves the edge by
  itself. A `baseUrl` or target that is declared but cannot be followed
  (`${configDir}`, absolute, too long) is not treated as missing: the config, or
  the rule, then gives no edges. A JavaScript file that TypeScript would take
  first hides what comes after it.
- A target that names a missing `x.ts` beside an `x.js` or `x.tsx` hides what comes
  after it too, as TypeScript takes that file. (First accepted as a limit, closed
  with the second amendment.)
- **Two deliberate differences from TypeScript.** Node built-ins and names with a
  scheme (`node:fs`) are never aliases, because the runtime ignores the config.
  When the targets of one rule lead to more than one scanned file nothing is
  drawn, where TypeScript takes the first: an earlier target may be generated
  code that was not scanned.

Not covered, and listed as limits in the docs: aliases defined only in a bundler
config, which is code and not data; `paths` reached only through project
`references`; `${configDir}` in targets or `baseUrl`; `rootDirs`; JavaScript
files.

Approaches considered: assuming that `@/` means `src/` (a guess, against the
under-draw rule) and running TypeScript as the resolver (already rejected under
Key Decisions). Reading the config is the only one backed by parsed evidence.

## Amendment, 2026-12-18

- **R14 approved on its own.** An end-to-end trial on the acceptance workspace
  left 307 imports of its own packages unresolved, so the guide had almost no
  cross-package graph. R14 is implemented; R15 stayed deferred then. Rulings made while
  implementing it: `exports` present without a `"."` key leads nowhere (Node
  refuses the bare name, so `main` is not used as a fallback); the order inside a
  `"."` conditions object is `types`, `import`, `default`; a `main` written
  without `./` is relative to the package; an entry found only by adding an
  extension or `index` is `resolved`/`low`, as in R18; a name two scanned
  packages share is not resolved; an entry naming unscanned build output is not
  traced to its source. (The order of conditions, and adding an extension to a
  target of `exports`, were changed by the third amendment of 2026-12-21.)

## Amendments, 2026-12-17

Owner rulings made before planning phase A. Where they differ from the text
below, the affected requirement has been updated in place.

- **Package `imports` field: in scope.** Specifiers starting with `#` are
  resolved through the nearest `package.json` (new R18).
- **tree-sitter range: `>=0.26,<0.28`.** 0.27.0 is now what a plain install
  gets. It needs Python 3.11; 0.26 still covers 3.10. Both were tried on Python
  3.12 and 3.14 and extracted the same specifiers (updates R2 and the Q3
  ruling).
- **Single-file components stay out** (`.svelte`, `.vue`, `.astro`), with a
  warning when a repository has them (updates R3).
- **Truncation stays as it is.** A pruned map collapses TypeScript edges to
  counts between top-level directories. The docs must say that a large
  repository needs a higher `--max-tokens` to keep them (updates R16).
- **Acceptance repository: a TypeScript workspace monorepo**, as the success
  criteria already say. An application whose imports sit mostly in single-file
  components does not exercise phase A.

Found while planning:

- **Extraction walks the syntax tree instead of running a tree-sitter query.**
  Query time grows with the square of the file size on malformed input: a 200 KB
  file of open brackets took 31 seconds. Parsing and walking a 2 MB one takes
  under two. On a workspace of 619 TypeScript files both found the same 3051
  specifiers, with tree-sitter 0.26.0 and 0.27.0.
- **New rule R19, approved.** In that workspace 902 specifiers use a
  build-tool alias such as `@/lib/x` and 307 name one of the workspace's own
  packages. R12 as decided would report the first as unexplained and the second
  as third-party code. R19 keeps both apart until phase B resolves them.
- **Parser in a limited worker process (approved 2026-12-17).** A review found
  that a few hundred KB of hostile TypeScript overflows tree-sitter's stack or
  makes it need memory growing with the square of the file size, 2 GB at 40 KB.
  Neither can be caught inside the process, so R1's "never fails a run" could not
  hold. The parser runs in a worker under a 1 GiB memory limit and 10 seconds per
  file; a failed file gets a warning, and after three failures the rest is
  skipped. macOS cannot enforce the limit, so the parser is not used there.
- **Python floor raised to 3.12 (design D8 amended).** The accelerator's own
  Python requirement (3.10, or 3.11 for tree-sitter 0.27) is now always met, so
  the notes below about a 3.9 floor are history.
- **New rule R20, approved.** A TypeScript specifier is a string, so
  unlike a Python module name it can hold any text, including a URL with
  credentials. R20 keeps such strings out of the map.

---

## Problem Frame

The scanner resolves import edges for Python only. Every non-Python source file
is skipped for edge extraction entirely - not "reported as `unresolved`", as
several reference docs claimed until today, but simply absent from
`import_edges[]`, with one run-level warning. For a TypeScript repository the
guide therefore has a file tree, parsed `package.json` manifests, entrypoints,
and no cross-file structure at all - and the monorepo archetype names
inter-package edges as "the thing a reader most wants".

TypeScript is a common target.
The design ruled out regex-guessed edges to protect the under-draw
guarantee (`core/playbook/roadmap.md`, "Not on this roadmap at all"), and left
exactly one door open: an optional, runtime-detected accelerator with the
`ast`/regex path as the floor (design D8). This document is the scoping of that
door - what it takes, what it costs, where it plugs in - not a reversal of the
ruling.

Verified in this scan (2026-08-18):

- `extract_edges()` in `core/repomapper/scan/imports_py.py` skips every file
  whose `detect_language()` is not `"python"`; the only TS-related output is the
  single `_CROSS_LANGUAGE_SCOPE_WARNING`.
- The schema and the stdlib validator accept any string for `lang`; the
  `resolution` enum (`resolved`/`unresolved`/`external`/`third_party`) and
  `confidence` enum (`high`/`low`) need no change for TS edges.
- The oracle validates references by file path and by the Python dotted-module
  map; it does not read `import_edges[]`, so TS edges do not affect it.
- `tool_versions` is documented as "what the OUTPUT actually depended on"
  (`core/scripts/build_repo_map.py`), which is the correct hook for recording
  accelerator provenance.
- `_parse_package_json` collects `dependencies` + `devDependencies` names only
  (no `name`, `main`, `exports`, `peerDependencies`), and `_third_party_names`
  filters to `pypi`/`pip` ecosystems.
- No tsconfig handling exists anywhere in `core/repomapper`.

Spike (throwaway, scratchpad, Python 3.12, `tree-sitter` 0.26.0 +
`tree-sitter-typescript` 0.23.2, grammar ABI 14): a ~25-line tree-sitter query
extracts every specifier form - static `import`, `export ... from`,
`export * from`, `require("x")`, dynamic `import("x")`, `import type`,
`node:fs` - and correctly ignores an import inside a comment and one inside a
string literal. That is precisely the false-positive class that got regex
declined, and a real parser removes it.

---

## Actors

- A1. Guide author (LLM run driving the phases): consumes `import_edges[]`,
  `warnings[]`, `tool_versions` to draw arrows and write Known limitations.
- A2. Repository owner running the plugin: decides whether to install the
  optional packages into the interpreter the plugin invokes as `python`.
- A3. Scanner (`build_repo_map.py`): detects the accelerator, extracts,
  resolves, records provenance; never fails a run because the accelerator is
  missing, mismatched, or broken.

---

## Requirements

**Floor and detection**

- R1. tree-sitter stays optional. Runtime code imports it only inside a guarded
  detection step; a missing or unimportable package yields "accelerator
  unavailable" plus a reason, never an exception. `core/repomapper` remains
  importable and every existing test passes on an interpreter with no
  tree-sitter installed.
- R2. Detection is version-gated, not merely presence-gated: the accelerator is
  used only when the installed `tree-sitter` and `tree-sitter-typescript`
  versions fall inside a tested range recorded in code. Outside that range (or on
  a grammar/core ABI load failure) the accelerator is reported unavailable with
  the version and reason in `warnings[]`. Rationale: py-tree-sitter has shipped
  breaking API changes in 0.25 (query API rewritten) and 0.26 (methods removed);
  a presence check alone would crash the run on the next major. The tested range
  is `tree-sitter >=0.26,<0.28` with `tree-sitter-typescript >=0.23,<0.24`.
- R3. When TS/TSX files are in the scanned set and the accelerator is
  unavailable, `warnings[]` carries one run-level entry naming the missing
  accelerator and stating that TypeScript edges were not extracted (replacing
  the current generic cross-language warning for that language). Other
  non-Python languages keep the generic warning. When the scanned set has
  `.svelte`, `.vue` or `.astro` files, one run-level entry states that imports
  inside single-file components were not extracted, with or without the
  accelerator.
- R4. A `--no-accelerators` flag on `build_repo_map.py` forces the floor path,
  so a floor-only map is reproducible on a machine that has the packages (tests,
  gold-standard comparisons, bisecting a difference).

**Provenance and determinism**

- R5. When the accelerator ran, `tool_versions` records the versions of both
  packages (e.g. `tree_sitter`, `tree_sitter_typescript`); when it did not, the
  keys are absent. Two maps of the same ref that differ only by accelerator
  presence must be distinguishable from their envelope alone.
- R6. Output is deterministic for a fixed input and fixed accelerator versions:
  edges sorted by `(from_path, raw_specifier)` exactly as Python edges are, and
  the resolver never consults the filesystem beyond the scanned file list.

**Extraction (accelerator side)**

- R7. Files whose `detect_language()` is `"typescript"` (`.ts`, `.tsx`; `.d.ts`
  included since it is a `.ts` file) are parsed with the TypeScript grammar for
  `.ts` and the TSX grammar for `.tsx`. Specifiers are taken only from real
  syntax nodes: static `import ... from "s"`, side-effect `import "s"`,
  `export ... from "s"`, `export * from "s"`, `require("s")` with a single
  string-literal argument, and dynamic `import("s")` with a string literal.
  Non-literal specifiers (template literals, variables) produce no edge.
- R8. `raw_specifier` is the string exactly as written (`"./lib/b.js"`,
  `"@scope/pkg/sub"`), `lang` is `"typescript"`, one edge per statement (not
  per imported name - TS has no `from x import a, b` submodule ambiguity to
  encode; a per-name split would invent granularity the Python side has for a
  Python-specific reason).
- R9. A file whose tree contains parse errors still contributes the specifiers
  found in well-formed import nodes, and gets a per-file warning ("parse errors,
  imports may be incomplete") - the same shape as the Python `SyntaxError`
  warning, but not a full skip, because tree-sitter's error recovery keeps
  intact import statements intact.
- R10. Type-only imports (`import type`, `export type ... from`) are edges like
  any other. They are erased at runtime, but the guide describes architecture,
  and a type dependency is a dependency. No new schema field in this phase.

**Resolution (stdlib side) - phase A**

- R11. Relative specifiers (`./`, `../`) resolve against the importing file's
  directory using TypeScript's documented probe order, restricted to the scanned
  file list: the exact path when it names a scanned file; then `<spec>.ts`,
  `.tsx`, `.d.ts`; then `<spec>/index.ts`, `index.tsx`, `index.d.ts`. A written
  `.js`/`.jsx`/`.mjs`/`.cjs` extension is also tried as its `.ts`/`.tsx`/`.mts`/
  `.cts` sibling (TS ESM convention), or its declaration file, before the literal
  `.js` file. First hit
  in that order is `resolved`/`high`. No hit is `unresolved`/`high` - a relative
  path that names nothing in the repo is a genuine finding, never `external`.
  A scanned `<spec>.js` or `<spec>.jsx` ends the search before the index files,
  also as `unresolved`/`high` (owner, 2026-12-21): TypeScript 6.0.3 takes that
  script with `bundler`, `node16` and `nodenext`, and the index with `node10`. A
  specifier that ends in a slash or a dot segment names only the directory, so
  the script does not count there.
- R12. Bare specifiers are classified, never resolved to a file, in phase A:
  `node:*` or a top-level name in a hand-maintained Node builtin set is
  `external`/`high`; a top-level package name (with `@scope/name` kept intact
  and any subpath stripped) that appears in the `declared_dependencies` of any
  scanned npm manifest is `third_party`/`high`; anything else is
  `unresolved`/`high`. This is the existing one-directional manifest-evidence
  rule with the ecosystem filter widened to `npm` for TS edges (npm names match
  import names exactly, so it is stronger evidence than the PyPI case).
- R18. A specifier starting with `#` is resolved through the `imports` field of
  the nearest `package.json` above the importing file, as Node defines it. The
  search stops at that file even if it has no `imports`. An exact key wins;
  otherwise the pattern key with the longest text before its single `*` does,
  and the matched text replaces every `*` in the target. A target starting with
  `./` is relative to that `package.json` and must stay inside its directory. It
  is `resolved`/`high` when it names a scanned file exactly or through R11's
  `.js`-to-`.ts` mapping, and `resolved`/`low` when only R11's extension or index
  search finds it, because Node itself does not search. As in R11, a scanned
  `.js` or `.jsx` file of that name ends the search before the index files, and the
  import is `unresolved`/`high` (owner, 2026-12-21): the bundlers that search take
  that script, and TypeScript 6.0.3 finds nothing. A target without `./` is
  an external package and is classified by R12. A conditions object is resolved
  only when every branch leads to the same file. Anything else, including a
  `null` target, is `unresolved`/`high`.
- R19. Two kinds of bare specifier are recognized before R12's
  dependency check and reported as `unresolved`/`low`: one whose package name is
  the `name` of a scanned `package.json`, and one that cannot be a package name
  at all (`@/lib/x`, `~/x`, `$app/x`, `virtual:x`), which can only be a
  build-tool alias. One run-level warning gives the count of each and says that
  this version does not resolve them. They must not be reported as `third_party`
  code or as unexplained imports.
- R20. A specifier produces no edge when it is longer than 200 characters, has a
  space, a backslash or any character that is not printable, contains `//`, or
  has a colon anywhere but after a known module prefix such as `node:` or
  `virtual:`, contains anything the secret scanner recognizes, or uses quotes,
  angle brackets or characters outside ASCII other than letters and digits.
  Accepted limit (owner, 2026-12-17): text without spaces, look-alike letters and
  secrets in formats the scanner does not know still pass, as they can in file
  paths. The file gets one warning with the number left out, and the warning does
  not quote them. This limits R8's "exactly as written".
- R13. Case matters: the file list is exact-case and a specifier that differs
  only in case is `unresolved` (it would fail on a case-sensitive host anyway).

**Resolution - phase B (monorepo payoff; separately approvable)**

- R14. Workspace package resolution: a bare specifier equal to the `name` of a
  scanned `package.json` resolves to that package's entry file when the entry
  names a scanned file, applying R11's extension mapping: `resolved`/`high`. The
  entry is `exports["."]`, a string or the first of its `types`, `import` and
  `default` conditions as written; without `exports`, the first of `typings`,
  `types`, `main` and `module` that names something. Found only by adding an
  extension or `index`, which a target of `exports` never gets, or through `module`,
  it is `low`. Nothing is drawn when TypeScript would take another file (third
  amendment of 2026-12-21). An entry that names no scanned file goes on to R21, and
  a subpath to R22.
- R15. `tsconfig.json` `paths`/`baseUrl` resolution: for each importing file the
  nearest ancestor `tsconfig.json` supplies alias rules, following `extends` (a
  string or a list) through scanned files. Comments and trailing commas are
  accepted. A bare specifier is matched as TypeScript does (amendment of
  2026-12-21) and, if no rule matches, looked up under `baseUrl`. When it
  leads to exactly one scanned file, via R11's probe order, the edge is
  `resolved` at `low` confidence (dashed), unless R14 or R22 gives the first file
  the rule leads to, whose confidence then stands; promotion to `high` requires measured
  evidence on real repos. More than one file, or a rule that leads to none, is
  `unresolved`/`low` and counted by R19's warning. A `#name` import tries R18
  first. A config that cannot be read, exceeds the limits, or extends itself
  gives a warning and no aliases. An `extends` target that was not scanned gives
  a warning only when an alias under that config stayed unresolved.

- R21. Build output to source: when a file a workspace package names (its entry, or
  a subpath under R22) was not scanned, and lies under the `outDir` or
  `declarationDir` of the `tsconfig.json` in that package's own directory, the
  same path under that config's `rootDir` is looked up with TypeScript's source
  extension: `.js` and `.d.ts` come from `.ts` or `.tsx`, `.mjs` and `.d.mts` from
  `.mts`, `.cjs` and `.d.cts` from `.cts`. A declaration is looked up from the
  innermost of the output directories that hold it, since `declarationDir` is often
  inside `outDir`. The three options are inherited through
  `extends`, each relative to the config that declares it, and one that is
  absolute, too long or uses `${configDir}` counts as not set. Exactly one scanned
  source is `resolved`/`low`; none or two stays `unresolved`/`low`, counted by
  R19's warning.
- R22. Workspace subpaths: `<package name>/<path>` of a package only one scanned
  `package.json` names. With an `exports` field only a key equal to `./<path>`
  counts, and its target is read as R14 reads `"."`. Without one, `<path>` is a
  file of the package. The file is `resolved`/`high` when it is named exactly or
  through R11's `.js`-to-`.ts` mapping. Without `exports` it is `low` when an
  extension or `index` had to be added, and nothing is drawn when a JavaScript file
  of that name is there too, which Node loads and TypeScript passes over; a target
  of `exports` is taken as written, as both do. Otherwise R21 applies. A path with an empty, `.`, `..` or
  `node_modules` segment is not followed.

**Docs and contract**

- R16. `core/reference/repo-map-schema.md`, `core/reference/honesty-rules.md`,
  `core/reference/archetype-monorepo.md`, `core/playbook/roadmap.md` and the
  guide-facing Known-limitations guidance describe the two-tier reality: Python
  always; TypeScript only when the map's `tool_versions` shows the accelerator;
  everything else not extracted. They also say that a pruned map keeps only
  directory-level counts, so a large TypeScript repository needs a higher
  `--max-tokens`. (The wrong "reported as unresolved/external"
  wording was corrected on 2026-08-18 independent of this feature.)
- R17. `skills/repo-mapper/SKILL.md` and README tell A2 how to enable it: install
  the two packages into the interpreter that runs `python` for the plugin, and
  how to tell from a map whether it was active. When a scan of a repo containing
  TS/TSX files ran without the accelerator, the guide author (A1) surfaces the
  install option to the user, stating the caveats honestly: requires Python
  >=3.10 on that interpreter, only the pinned tested versions activate (anything
  newer degrades to the floor with a warning), and edges cover TypeScript only
  (decided 2026-08-19, was Q4). The plugin never runs the install itself: no new
  pre-approved permission and no `uv run --with` path in the plugin flow (the
  permission comment in SKILL.md explains why interpreter-level allowlists are
  avoided).

---

## Acceptance Examples

- AE1. **Covers R1, R3.** Given a repo with `src/a.ts` importing `./b` and no
  tree-sitter installed, when the scan runs, `import_edges[]` contains no
  typescript edges, `warnings[]` contains the accelerator-missing entry, and
  `tool_versions` has no tree-sitter keys.
- AE2. **Covers R2.** Given tree-sitter installed at a version outside the tested
  range, when the scan runs, the result is identical to AE1 except the warning
  names the installed version and the range.
- AE3. **Covers R7, R11.** Given `src/a.ts` with `import { x } from "./lib/b.js"`
  and scanned files `src/lib/b.ts`, when the accelerator runs, one edge
  `{from_path: "src/a.ts", to_path: "src/lib/b.ts", raw_specifier: "./lib/b.js",
  lang: "typescript", resolution: "resolved", confidence: "high"}` is emitted.
- AE4. **Covers R7.** Given a file containing `// import x from "./ghost"` and
  `const s = 'import y from "./ghost2"'`, no edge references `./ghost` or
  `./ghost2`.
- AE5. **Covers R11.** Given `import "./missing"` and no matching scanned file,
  the edge is `unresolved`/`high` with `to_path: null`.
- AE6. **Covers R12.** Given `import fs from "node:fs"`, `import z from "zod"`
  with `zod` in a scanned `package.json`'s dependencies, and `import q from
  "left-pad"` declared nowhere: edges are `external`, `third_party`,
  `unresolved` respectively, all `to_path: null`.
- AE7. **Covers R4, R5, R6.** Given the packages installed, running with and
  without `--no-accelerators` yields two maps whose only differences are the
  typescript edges, the TS-related warning, and the `tool_versions` keys.
- AE8. **Covers R9.** Given a `.ts` file with a syntax error after three valid
  imports, the three edges are emitted and a per-file warning is recorded.
- AE9. **Covers R14.** (Phase B) Given `packages/core/package.json` with
  `name: "@acme/core"`, `main: "src/index.ts"`, and `packages/api/src/x.ts`
  importing `"@acme/core"`, the edge resolves to `packages/core/src/index.ts`.
- AE10. **Covers R18.** Given `ui/package.json` with
  `"imports": {"#lib/*": "./src/lib/*"}`, `ui/src/a.ts` importing
  `"#lib/b.js"` and `"#lib/c"`, and scanned `ui/src/lib/b.ts` and
  `ui/src/lib/c.ts`: the first edge is `resolved`/`high`, the second
  `resolved`/`low`.
- AE11. **Covers R19.** Given `packages/core/package.json` named `@acme/core` and
  declared as a dependency of `packages/api`, an import of `"@acme/core"` and one
  of `"@/lib/x"` are both `unresolved`/`low`, and `warnings[]` counts one of each.
- AE12. **Covers R20.** Given `import "https://user:secret@example.com/x.js"`, no
  edge is emitted, the file has a warning counting one import left out, and
  `secret` appears nowhere in the map.

---

## Success Criteria

- On the owner's TS monorepo, a scan with the accelerator produces resolved
  intra-package edges for every relative import (phase A) and inter-package
  edges for workspace imports (phase B), with zero edges pointing at a file the
  import could not actually reach - checked by hand on a sample, the same way
  the Python side was accepted.
- A scan without the accelerator is unchanged from today except for the more
  specific warning text; the full existing test suite passes on a bare
  interpreter.
- A guide author reading only the map can state, in Known limitations, exactly
  which languages' edges are present and why.
- Planning does not need to invent: the plug point, the resolution order, the
  classification rules, the provenance fields, and the phase split are all
  decided here.

---

## Scope Boundaries

- JavaScript/JSX edges: not in this scope. The same resolver would serve, but it
  needs a third package (`tree-sitter-javascript`, also >=3.10), and JS
  resolution semantics without a tsconfig are looser. Revisit after phase A
  lands and is measured. **Superseded 2026-12-21:** JavaScript is in scope, and
  no third package is needed. The TSX grammar read 1,124 of the 1,126 JavaScript
  files in an npm install without an error. Resolution follows Node; see
  `core/reference/repo-map-schema.md`.
- No `.vue`/`.svelte`/`.astro` single-file components, no `import.meta.glob`,
  no bundler-specific aliases outside tsconfig, no `paths` wildcards mapping to
  multiple candidate directories beyond first-unique-hit.
- No execution of anything from the scanned repository (no `node`, not the
  repo's own `typescript` package). See Key Decisions.
- No new schema field for import kind (type-only, dynamic, require). If a guide
  needs it, that is a schema change to propose separately.
- No hand-written TS lexer as a stdlib fallback. Same risk class as the declined
  regex path; the floor for TS stays "not extracted".
- No change to Python edge behavior, the oracle, the renderer, or truncation.
- `peerDependencies`/`optionalDependencies` in `package.json` are not read today
  and are not added by this scope; if wanted it is a one-line manifest change
  to propose on its own.

---

## Key Decisions

- Tree-sitter, not a Node/TypeScript-compiler resolver: `ts.resolveModuleName`
  would be the only fully faithful resolver (exports maps, project references),
  but it means running the scanned repository's `node_modules` code, needs
  `node`, varies by TS version, and contradicts "not a language server" and
  honesty rule 1. Rejected; recorded so it is not re-proposed.
- Extraction and resolution are separate modules with a plain data seam
  ("list of (from_path, raw_specifier)" in, edges out). The resolver is
  stdlib and unit-tested on every interpreter; only extraction depends on
  tree-sitter and its tests skip when it is absent. This also means any future
  specifier source (a JS grammar, or compiler output) reuses the resolver.
- The plug point is `core/repomapper/scan/assemble.py` next to the existing
  `build_module_map` + `extract_edges` calls: a detection step, an
  `extract_ts_edges(root, files, manifests) -> (edges, warnings)` sibling to
  `extract_edges`, edges concatenated and sorted together. `imports_py.py`
  itself is touched only to narrow its scope warning; its Python logic is not
  reused for TS (different resolution model), so it stays as it is.
- Phase split A/B: A is unconditionally safe (relative paths against the file
  list, plus classification); B introduces the two evidence-based bare-specifier
  resolutions the monorepo case needs, each backed by a parsed repo file, and is
  approved separately because it touches how much the scanner reads and how
  aliases render (honesty-rules currently says aliases "do not become arrows").
- Version-gated detection over presence detection: see R2.
- Owner rulings, 2026-08-19 (were Q1-Q4 under Outstanding Questions):
  - Q1: phase A approved for planning now; phase B is its own follow-up plan,
    proposed after A has produced a map of the TS monorepo and shown what
    remains unresolved.
  - Q2: tsconfig-alias-resolved edges are `low` confidence (dashed) in the first
    phase B release; promote to `high` only with measured evidence (see R15).
  - Q3: detection pins the exact tested minors (`>=0.26,<0.28` for
    `tree-sitter` since 2026-12-17, originally `<0.27`); an untested newer release degrades to the floor with a
    warning. Widen only after additional versions are exercised in the suite.
  - Q4: the guide author flags the install option to the user when a TS repo
    was scanned without the accelerator, with the caveats stated honestly (see
    R17); the plugin never performs the install.
  - The accelerator's `requires_python >=3.10` is accepted: on a 3.9
    interpreter it is simply never available. The tool's own runtime floor
    stays Python >=3.9 (design D8) - this ruling does NOT raise it.

---

## Dependencies / Assumptions

- Optional packages (verified on PyPI 2026-08-18): `tree-sitter` 0.26.0,
  `requires_python >=3.10`, MIT, compiled wheels for win/mac/linux on x86_64 and
  arm64 (cp310-cp314); `tree-sitter-typescript` 0.23.2, `>=3.9`, MIT, abi3
  wheels for the same platforms; grammar ABI 14 loads under core 0.26. Neither
  is added to `requirements-dev.txt` as required; adding them as an *extra* dev
  install so the extraction tests actually run locally is a planning decision.
- Consequence of `>=3.10`: on the Python 3.9 floor the accelerator is simply
  never available. Acceptable for an optional path; must be stated in the docs.
- mypy at `--python-version 3.9` will not resolve `tree_sitter*` imports; a
  `[[tool.mypy.overrides]]` `ignore_missing_imports` for those modules, mirroring
  the existing `tomllib` override, is expected.
- Windows: loading a compiled `.pyd` inside the interpreter is not the "spawn a
  fresh .exe" pattern Defender blocks; the spike ran clean.
- Effort estimate (for cost, not commitment): phase A roughly 500-700 lines of
  runtime code across a detection module, an extraction module, and a resolver,
  plus 400-600 lines of tests and edits to five docs; phase B adds roughly
  250-400 runtime lines (JSONC tsconfig loader with `extends`, workspace entry
  resolution) and their tests. CI exists since 2026-08-19 and runs without the
  packages; phase A adds legs that install them.
- Runtime cost is negligible (tree-sitter parses in milliseconds per file); the
  real cost is carrying a version-gated optional dependency and its docs.

---

## Outstanding Questions

### Resolve Before Planning

None. Q1-Q4 were resolved by owner ruling on 2026-08-19; see Key Decisions.

### Deferred to Planning

- [Affects R7] Resolved 2026-12-17: no query; one tree walk serves both grammars.
- [Affects R11] Resolved 2026-12-17: `.mts`/`.cts` are not added in phase A.
  Neither repository examined has any.
- [Affects R12][Needs research] Source and maintenance story for the Node
  builtin module set (there is no `sys.stdlib_module_names` equivalent; a
  hand-maintained frozenset with a dated comment, like `_STDLIB_FALLBACK`).
- [Affects R3][Technical] Whether the run-level warning lives in `assemble.py`
  or stays in `imports_py.py` once its language set is narrowed.
- [Affects R5][Technical] Version strings via `importlib.metadata.version`
  (stdlib, and works for both packages) rather than `tree_sitter.__version__`
  (only exists from 0.26).
