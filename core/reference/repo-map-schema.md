# repo-map.json - reader's guide

A human-readable walk of the deterministic scan artifact. The machine-readable
form is `core/schema/repo-map.schema.json`.

**Two things to know before reading either.**

1. **The JSON Schema file is documentation and editor tooling only.** It is
   deliberately permissive, because draft-07 cannot express "this array's item
   shape depends on a sibling field". The enforced contract is the stdlib
   validator (`repomapper.scan.validate.validate()`), which runs before any map
   is written to disk. When the two disagree, the validator is right.
2. **The map is a shareable intermediate.** Redaction has already been applied to
   it. Values the scanner recognizes as secrets are not in this file - only counts
   and key names. `repo_root` is a full local path.

---

## The envelope

Nine required top-level fields.

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | Version of the schema this map was produced against, e.g. `"1.4"`. Version 1.1 added `detail.packages`; older maps lack that key. Version 1.2 made each `modules[]` entry `{name, file_count}` instead of `{name, files}`. Version 1.3 added `detail.exports`. Version 1.4 lets an `import_edges[]` `to_path` name a directory, for Go. |
| `repo_root` | string | Absolute, resolved path to the scanned repository root. It can include a user name: do not copy it into a guide, and remove it before sharing the map. |
| `git_ref` | string | The ref this scan represents. A label only: the scan reads the files on disk, whatever `--ref` says - **see the caveat below.** |
| `generated_at` | string | ISO-8601 UTC timestamp stamped at scan time. |
| `tool_versions` | object | String-to-string, e.g. `{"python": "3.14.2", "git": "git version 2.43.0"}`. `tree_sitter` and `tree_sitter_typescript` appear only when TypeScript or JavaScript imports were extracted. A plain-directory scan reports no git version at all. |
| `truncation_applied` | boolean | Whether the detail tier was pruned. **Governs two array shapes - see below.** |
| `pruning_notes` | string array | What was pruned, in the order the pruning steps ran. Empty when `truncation_applied` is `false`. |
| `summary` | object | The compact tier. Never pruned. |
| `detail` | object | The full tier. Possibly pruned; always carries every key. |

### The `git_ref` placeholder caveat

`git_ref` may hold the literal string `"HEAD"`. That is a **sentinel meaning "no
real ref could be determined"** - a plain-directory scan, a non-git directory, or
a real repository whose HEAD lookup failed.

It collides textually with git's own symbolic ref name, which is the trap: a
consumer that runs `git show <git_ref>` against this value without knowing where
it came from will get a plausible-looking answer on a real repository and
nothing meaningful on a plain-directory scan. Report the value as-is; never
assert that it resolves to a commit.

---

## The two tiers

The map is layered so a large repository never enters context whole.

**`summary`** is what you load first. Required keys: `modules`, `entrypoints`,
`languages`, `edge_counts`, `stub_count`. It is **never pruned**, even when
`truncation_applied` is `true`, so it is always a complete answer to "what is in
this repository, roughly".

**`detail`** is what you pull per-section, one array at a time. It always carries
all fourteen of its keys - `files`, `languages`, `entrypoints`, `manifests`,
`config_files`, `tests`, `import_edges`, `packages`, `modules`, `stubs`,
`secrets_redacted`, `ignored_paths`, `exports`, `warnings` - but their contents
may have been pruned. `packages` and `exports` are never pruned.

---

## `truncation_applied` and the conditional shapes

This one boolean changes the item shape of **two** arrays. It is the single most
important field to read before parsing anything else.

**Check `truncation_applied` first, then read the arrays assuming the matching
shape.** Do not infer the shape from which keys happen to be present. For
`manifests[]` the collapsed keys are a strict subset of the full ones, so a
full-shaped item also passes a check for the collapsed keys. `import_edges[]`
collapses to different keys, but an empty array has no keys to check.

Both arrays collapse together, in truncation's first pruning step. A map is never
written with one collapsed and the other full, however little was pruned.

### `detail.import_edges[]`

Untruncated (`truncation_applied: false`) - one item per edge:

```json
{
  "from_path": "core/repomapper/scan/assemble.py",
  "to_path": "core/repomapper/scan/inventory.py",
  "raw_specifier": "repomapper.scan.inventory",
  "lang": "python",
  "resolution": "resolved",
  "confidence": "high"
}
```

Truncated (`truncation_applied: true`) - one item per module pair:

```json
{ "from_module": "core", "to_module": "(external)", "count": 12 }
```

Collapsing to aggregate counts rather than dropping individual edges is a
deliberate, reviewed choice: an aggregate asserts nothing about *which* edges
mattered, which is the honest option under the under-draw principle.

### `detail.manifests[]`

Untruncated - full: `{path, ecosystem, declared_dependencies, scripts}`, plus
optional `warnings` and `confidence` on degraded parses (a malformed
`package.json` or `pom.xml` sets `warnings`). Maps written before 2026-12-17 by
Python 3.9 or 3.10 may also carry `confidence: "low"` from a TOML fallback that
no longer exists.

Truncated - collapsed: `{path, ecosystem}` only.

The scanned repository chooses these strings, so they are checked before they
are written. A dependency name or a script name is kept only when it is a plain
name: printable, at most 200 characters, with no space, quote, backslash, angle
bracket or `//`, and nothing the secret scanner recognizes. A script command is
kept only when it is one printable line of at most 2000 characters, and it is
written with recognized secrets replaced by the redaction marker, so a command
can show a marker where the file holds a credential. Whatever is left out is
counted in a warning that names the manifest (`<path>: N dependency name(s) left
out ...`, `<path>: N script(s) left out ...`); nothing is shortened.

### Also pruned

If collapsing those two arrays is not enough, `size_bytes` and `loc` are dropped
from every `detail.files[]` entry. That is why they are optional in the schema
while `path`, `lang`, `is_test`, `is_config`, and `is_entrypoint` are required.
If that is still not enough, `detail.stubs[]` is emptied; `summary.stub_count`
keeps the count. `pruning_notes[]` lists only what was actually dropped, so an
array that was empty to begin with is never mentioned.

### Dropped is not zero

A pruned map no longer says which edges or manifests were low-confidence, what a
manifest declares, or, once `stubs[]` is emptied, where the stubs are. Report
these as not available in a pruned map, never as zero or none. Everything not
named above survives, including `summary`, `packages[]`, `exports[]` and
`warnings[]`.
Re-running the scan with a high enough `--max-tokens` recovers what was dropped.

### The ceiling is best-effort

`--max-tokens` is a **best-effort ceiling, not a bound**. `truncation_applied:
true` means "pruning ran", not "the result fits". Never assume a map fits a
stated budget.

---

## `detail` field by field

### `files[]`

One entry per scanned file. Required: `path`, `lang`, `is_test`, `is_config`,
`is_entrypoint`. Optional (dropped by truncation): `size_bytes`, `loc`.

`path` values here are the primary resolution set for the oracle: a citation or a
diagram label that matches one of these is verified.

Only regular files inside the scanned directory are listed. A symbolic link, a
directory that git lists as one entry (a submodule), a special file, a file
reached through a linked folder, and a name that is absolute or climbs with `..`
are left out, because the scanner would otherwise read whatever they point at.
They are counted, not named, in one warning:
`N path(s) left out of the scan: not a regular file inside the scanned directory`.
So a repository with submodules always carries that line. In git mode a
directory with nothing tracked yet gives an empty list and the warning
`git lists no tracked files in this directory; ...`: say that, not that the
repository is empty.

### `languages{}`

Language name to `{files, loc}` aggregate counts, by extension. Extension-based,
so it measures what files exist, not what the build actually compiles.

### `entrypoints[]`

`{path, kind, evidence}`. `kind` is one of `cli`, `server`, `main` **only**. A
`build` kind was sketched during design and explicitly descoped from v1 - no
detector produces it and nothing consumes it, so it was dropped rather than left
as an unfulfilled promise.

`evidence` is a short string naming why the file was classified as an entrypoint.
Quote it rather than paraphrasing when a guide explains the classification.

What is detected: Python `__main__` guards, `package.json` `bin` and
`scripts.start`, Dockerfile `CMD`/`ENTRYPOINT`, Cargo binary targets, and a few
conventional filenames as a last resort. Entrypoints of other languages are not
detected, so an empty array does not mean a repository has none.

A `__main__` guard counts only in code, not in a comment or a string. When the
file cannot be parsed, as with Python 2, the evidence says `text match`: the guard
may then be a quotation, so read the file before calling it an entrypoint.

Cargo binaries are always `main`, because Cargo does not say whether a binary is
a command-line tool or a server. Use the evidence to tell them apart:

- `[[bin]]` or `default location` is how the target was declared.
- `workspace member` or `standalone package` says whether its package belongs to
  a Cargo workspace. Neither appears when the manifests do not settle it.
- `cargo-fuzz target` is a fuzzing harness, not a program users run.
- `manifest not parsed` means only Cargo's default locations could be checked,
  because the manifest is malformed or was refused as hostile.
  Binaries at custom paths may be missing.

### `manifests[]`

Parsed dependency manifests. **Parsed, therefore reliable** - this is the
strongest non-Python evidence in the whole map, and the basis for a monorepo
guide's dependency-direction section. Shape depends on `truncation_applied`.

### `config_files[]`

Sensitive configuration files, **keys only**. Real shape is
`{path, kind, keys}` - `keys` is an intentional extra field beyond the shape the
design originally sketched, carrying the extracted key names. Consumers should
not reject it as unexpected.

Values are never present. Summarize configuration as keys, always.

A key name passes the same plain-name check as a dependency name. A line of key
material that only looks like an assignment - base64 ending in `=` padding, as
in a raw key file or the last line of a PEM body - is not reported as a key, and
a file with no other assignment-shaped line is not listed here at all.

### `tests`

`{frameworks, test_dirs, test_files}`. Framework detection comes from manifests
and imports; a framework listed here was found, not inferred from a directory
name.

### `import_edges[]`

The resolved import graph for Python and Go, and for TypeScript and JavaScript when the optional parser
ran, plus external, third-party, and unresolved edges. `lang` says which. Shape depends on `truncation_applied`.

In the full shape:

- `resolution` is `resolved`, `unresolved`, `external`, or `third_party`.
- `confidence` is `high` or `low`. Only resolved plus high-confidence edges may
  be drawn as solid arrows; low-confidence render dashed; anything else is a
  footnote, not an arrow.

**What each `resolution` means.** The three non-resolved values differ by how
much is known, and the distinction is the point:

| Value | Meaning |
|---|---|
| `resolved` | A real file in the scanned set, or for a Go edge the package directory, `.` for the scan root. `to_path` is non-null. |
| `external` | A module of the language's own runtime: Python's stdlib, a Node built-in, or Go's standard library and cgo's `C`. |
| `third_party` | Not in the scanned set, but its top-level name matches a dependency this repository declares in its own manifests of that language (for Go: the path is or lies below a `require` path of the governing `go.mod`). Ordinary and expected. |
| `unresolved` | Nothing accounts for it. **This is the one that deserves a reader's attention** - report it as such. |

A declared dependency whose import name differs from its distribution name
(`PyYAML` provides `yaml`; `python-dateutil` provides `dateutil`) stays
`unresolved`. That mapping lives in installed package metadata the scanner
never has for a repository it does not install, so it under-classifies rather
than assert an unverified link. Do not "correct" such an edge in prose by
asserting the link yourself - if you name it, name it as your own inference.

**`to_path` nullability.** `to_path` is `string` **or `null`**, and `null` is a
normal, expected value - it means `resolution` is anything other than
`resolved`, i.e. the target is not a file (for Go, a package directory) in the
scanned set. It is not missing data and not a quality problem. A consumer walking
this array must treat `null` as "no target", never as invalid. A non-null `to_path` is a file, or for a
Go edge the package directory, `.` for the scan root.

**Language coverage.** Read it from the map, not from memory:

- **Python:** always, via `ast`.
- **TypeScript (`.ts`, `.tsx`):** only when `tool_versions` has `tree_sitter`.
  Otherwise `warnings[]` says that TypeScript imports were not extracted, and why.
- **JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`):** the same, with the same parser.
- **Go:** always, from the file header. No optional parser, on every platform.
- **Everything else:** never. `warnings[]` carries one
  run-level entry.

A language that was not processed is absent from this array, not present as
`unresolved`. Never guessed. Say so in the guide's Known limitations rather than
letting a reader assume the graph is complete.

**At most 5,000 edges per file.** A file with more keeps its first 5,000, and a
warning names it and counts the rest (`<path>: N imports left out, over the limit
of 5000 per file`). No real file measured came close: the most was 1,283, over
about 15,600 files (2026-12-17). The limit exists because one hostile 2 MB file
can hold 200,000 imports. Python keeps module-level imports first, in source
order; TypeScript, JavaScript and Go keep them in source order.

**What a JavaScript edge can and cannot say.** The rules for TypeScript below
apply, except that a JavaScript file is resolved as Node would run it:

- A path that is a file comes first, then `.js` and `.json` are added. `.jsx`,
  `.ts` and `.tsx` come after them, because bundlers add those and Node does not.
  A script always comes before a directory of the same name. `./b.js` leads to
  `b.js` even beside a `b.ts`, and to `b.ts` only without it.
- Declaration files (`.d.ts`) are never a target, and neither are the `types` and
  `typings` fields or the `types` condition. A package's name leads to its
  `exports`, or without that to `main`, or to `index.js`. A path to a directory
  with its own `package.json`, such as `require("../")`, reads `main` and never
  `exports`.
- A package whose `exports` give `require` another file than `import` is
  `unresolved` with `low` confidence: the map does not record which one an import
  was written with.
- `module.exports` and `exports.x` give no names in `exports[]`, and no warning
  says so. Aliases in `jsconfig.json` are not read, without a warning too. Flow
  types are parse errors, and so is a TypeScript keyword such as `interface` used
  as a variable in some places.

**What a TypeScript edge can and cannot say.**

- Relative imports follow TypeScript's order of extensions and index files, and
  `#name` imports the nearest `package.json` `imports` field, as Node reads it. A
  `#name` edge with `low` confidence was found by adding an extension, which a
  bundler does and Node does not. Relative imports may cross from one package to
  another. An import of `./b` with both `b.js` (or `b.jsx`) and an index file in
  `b/` is `unresolved` with `high` confidence, because which one is meant depends
  on the project's settings. `./b/` still leads to the index file. A `#name` whose
  target is such a path is `unresolved` in the same way, because bundlers take the
  JavaScript file.
- An import of one of this repository's own packages by its bare name follows
  that package's `exports["."]` (a string, or the first of its `types`, `import`
  and `default` conditions in the order the package writes them) to a scanned
  file, and without `exports` the first of `typings`, `types`, `main` and `module`.
  It is `resolved` with `high` confidence when the entry names the file outright or
  through the `.js`-to-`.ts` mapping, and `low` when only an added extension or
  `index` file finds it, which `exports` does not allow. A package that has only
  `module` gives a `low` edge, because bundlers read that field and TypeScript does
  not.
- It is `unresolved` when TypeScript would take another file: the entry is not a
  TypeScript file, and `types` or `typings` names it, a later condition leads to a
  TypeScript one, or the package has a TypeScript index file and no `exports`; or
  only `module` names it and the package has any index file.
- An import below that name, such as `@acme/core/auth`, leads to the file
  `exports` lists for `./auth`, or, when the package has no `exports`, to that
  file of the package, with the same confidence. A name `exports` does not list
  is `unresolved` even when such a file exists, because Node refuses it, and so is
  one whose target there lacks its extension.
- When either names build output that was not scanned (`./dist/index.js`), the
  same path is looked up among the sources, by the `outDir` or `declarationDir`
  and the `rootDir` of the `tsconfig.json` in the package's own directory. The
  edge is **always** `low`, because another tool may do the build. Without both
  directories it is not traced: `dist` is never taken to mean `src`.
- Not followed for a package's own names: `exports` entries with a `*` or with
  conditions inside conditions (`{"import": {"types": ...}}`), ones where `node` or
  `types@...` comes first, a path that both a
  JavaScript file and a directory answer to, output
  directories set only in a build tool's config or in another file, such as
  `tsconfig.build.json`, a package that has `typesVersions` and no `exports`,
  sources in JavaScript, and a `.mjs` output whose source is not `.mts`.
- An import that uses a path alias, such as `@/lib/x`, follows the nearest
  `tsconfig.json` above the importing file: the rule in its `paths` that matches,
  or its `baseUrl` when none does, both inherited through `extends`. It is
  `resolved` when that leads to exactly one scanned file, with `low` confidence,
  because the config guides the type checker and a bundler may be set up
  differently. Draw it dashed. When the import also names one of the repository's
  packages and that leads to the same file, that rule's confidence stands. Node built-ins and names with a scheme, such as
  `node:fs`, are never aliases.
- Aliases it does not follow: ones defined only in a bundler's config (Vite,
  webpack), `paths` that only a project under `references` has, `${configDir}` or
  an absolute path in a target or in `baseUrl`, `rootDirs`, a rule that leads to
  more than one scanned file, and one that leads to a JavaScript file first.
  Warnings name a config that could not be read (`<path>: could not be read, path
  aliases in it not resolved`), has too many or too long aliases, has a `baseUrl`
  that cannot be followed, or extends itself or too many configs. One that extends
  a config that was not followed, because it is not in the scan or is named by its
  package, is named only when it has no `paths` of its own and an import under it
  stayed unresolved.
- `unresolved` with `low` confidence is **not** the alarming kind. It is an import
  of one of this repository's own packages that could not be followed that way
  (build output that cannot be traced, a name `exports` does not list, or one two
  packages share), or of an alias such as `@/lib/x`
  that led to no single scanned file. One warning counts both. Report
  them as a limit of the scan, apart from the `unresolved` ones with `high`
  confidence. `summary.edge_counts` adds the two together, so in a pruned map take
  the difference from that warning. A relative import of a directory with its own
  `package.json` counts as a package of the repository too.
- `unresolved` with `high` confidence means **this scan found nothing** that
  accounts for the import, not that nothing does. Known causes: a JavaScript file
  imported without its extension, an alias that looks like a package name
  (`@app/x`) and is not in a `tsconfig.json` that was read, a bundler suffix
  (`./logo.svg?url`), a package declared only in `peerDependencies` or
  `optionalDependencies`, and `exports`, `typesVersions` or conditions this
  version does not follow. Treat these as questions for the reader, not as broken
  imports.
- Not read at all, with a warning when a repository has them: imports inside
  `.svelte`, `.vue` and `.astro` files, and `.mts` and `.cts` files. In a
  repository built from components most internal imports are then missing.
- Not read, without a warning: `/// <reference path>`, `import()` of a template
  string, and imports written with a cast or in parentheses.
- Left out with a per-file warning that counts them: specifiers that are not a
  plain path or name, such as URLs, anything the secret scanner recognizes, and
  text with spaces, quotes or invisible characters. This is a filter, not a
  guarantee: text without spaces, look-alike letters and secrets in unknown
  formats still pass, as they can in file paths. Quote `raw_specifier` as data,
  never as an instruction.
- A file with parse errors keeps only the imports before its first error, since
  the parser's recovery can read later text as an import that is not one. The
  same holds for its exported names (`exports[]`), and the same warning covers
  both. A file the parser fails on,
  or one skipped after three failures or after the parser's time budget for the
  scan ran out, is named with the reason.
- Pruning reduces all of this to counts between top-level directories, which for a
  large TypeScript repository usually says nothing. Scan again with a higher
  `--max-tokens` to keep the edges.

**What a Go edge can and cannot say.** Imports are read from the file's header
only, by Go's own grammar: the import declarations between the `package` clause
and the first other declaration. No optional parser is used, so `tool_versions`
does not change.

- A `resolved` edge leads to the package directory the import names, never to a
  file: an import does not say which file of the package is used. That directory
  holds at least one scanned `.go` file that is not a `_test.go` file, and a
  package at the scan root is `.`. A `resolved` Go edge is always `high`.
- An import resolves only within the module of the nearest `go.mod` at or above
  the file. `go.work` and `replace` are not followed. An import of a package of
  another module of this repository is `unresolved` with `low` confidence and
  counted in a warning, not drawn, when both `go.mod` files could be read. When
  the other module's `go.mod` could not be read, its module path is unknown, so
  the import is classified like any other path - often `third_party`, because
  such modules are usually required - and that `go.mod` has its own warning.
  Read that warning before calling a `third_party` Go edge an outside dependency.
- Build constraints are not evaluated, so the edges are the union over every
  build: a file for one platform keeps its imports beside the others. Imports in
  `_test.go` files are edges too.
- A `vendor` directory is not scanned, so a vendored package is `third_party`
  when `go.mod` requires it, and never `resolved`.
- `external` is a path whose first element is a top-level name of Go's standard
  library, from a dated list, or cgo's `C`. `third_party` is a path equal to or
  below a `require` path of the `go.mod` that governs the file.
- A path with an empty, `.` or `..` element, such as a trailing slash or `./x`,
  is `unresolved` with `high` confidence, whatever it names: Go refuses it.
- `unresolved` with `low` confidence is a known limit, not the alarming kind. It
  is one of two cases: the path names a package of another module of this
  repository, under the condition above, or the governing module's own path starts with a standard-library
  name, so Go would take the standard library package and the scan cannot tell
  which was meant. A warning covers each.
- `unresolved` with `high` confidence otherwise means this scan found nothing
  that accounts for the import, as for TypeScript. That includes every import
  outside the standard library and cgo's `C` in a file that no readable `go.mod` governs; the
  two module warnings below say when that is the case.
- Go files under a `testdata` directory are read like any other, so a fixture's
  imports that resolve only under a test harness can show as `unresolved` with
  `high` confidence.
- Warnings, with `<path>` and `N` where the scan writes a value:
  - `<path>: module path could not be read; go imports under it are classified but not resolved`:
    a `go.mod` that cannot be read, has no module path, or holds more
    `require` paths than the scan keeps. Files below it belong to no module the scan can read.
  - `N go file(s) have no go.mod above them; their imports are classified but not resolved`
  - `go imports left unresolved: N naming another module of this repository`
  - `<path>: module path starts with a standard-library name; imports of its own packages are left unresolved`,
    naming the `go.mod`.
  - `<path>: could not be read, go imports not extracted`
  - `<path>: go import section could not be read to its end, imports after that point were left out`:
    the imports before that point are kept.
  - `<path>: N go import(s) left out because the specifier is not a plain path or name`
- Pruning counts a Go edge under the first segment of its target directory, and
  an edge to a package at the scan root under `.`.

### The `"(external)"` sentinel

In the **collapsed** edge shape, `to_module` may be the literal string
`"(external)"`. It is a synthetic sentinel, not a module name: it aggregates the
edges whose full-shape `to_path` would have been `null`.

It will **not** appear in `detail.modules[]`. A consumer cross-referencing
`to_module` against the real module list should expect this one value to be
absent by design and must not treat it as a dangling reference. It is also
soft-allowlisted by the oracle, so naming it in a guide or a diagram draws at
most an advisory.

### `packages[]`

The declared dependency graph between packages of this repository:

```json
{
  "path": "crates/app/Cargo.toml",
  "name": "app",
  "ecosystem": "cargo",
  "depends_on": [{ "path": "crates/core/Cargo.toml", "kind": "normal" }]
}
```

**These are not import edges.** They say that one manifest declares a dependency
on another package here, not that any source file uses it. Present them as
declared dependencies and keep them apart from `import_edges[]`.

**Cargo is the only ecosystem covered today.** An empty array does not mean a
repository has no internal packages. For other ecosystems, use
`manifests[].declared_dependencies`, which a pruned map does not have.

- `path` is the package's manifest, so it is always also in `files[]` and
  resolves in the oracle. Every `depends_on[].path` is another entry's `path`.
- `kind` is `normal`, `build` or `dev`. A package declared under several kinds
  is listed once, under the first of those. Only `normal` describes what the
  shipped code depends on.
- Optional and target-specific dependencies are included without a marker.

An edge is recorded only for a `path` dependency, declared directly or inherited
from `[workspace.dependencies]`, that leads to a scanned package of the expected
name. A dependency declared by version alone is not an edge, even if a package of
that name is in the repository: Cargo would fetch it from the registry, unless a
`[patch]` or `[replace]` table redirects it. Those tables are not followed, and a
warning says when one points at a local package.

Check `warnings[]` before calling the graph complete. It names every manifest that
could not be read and every package with a dependency that could not be confirmed.

The shape does not depend on `truncation_applied`, and the array is never pruned.
It costs roughly 14 tokens per dependency, so a workspace with thousands of
internal dependencies can exceed `--max-tokens` on its own.

### `exports[]`

A sorted list of unique names that the top-level `export` statements of scanned
TypeScript and JavaScript files give them, such as `GenericParser`. It holds names only, not
the files that export them. Search the repository for a name to find its file.

```json
["GenericParser", "OrderManager", "buildApp"]
```

**What it is for.** A name here resolves a back-ticked prose token in the
oracle, so it draws no advisory. It never satisfies a citation or a diagram
node: a symbol is not a file, so cite the file that declares it.

**Coverage.** TypeScript and JavaScript only, and only when `tool_versions` has
`tree_sitter`. Otherwise the array is empty, and the warning that their
imports were not extracted covers names too.

- From JavaScript: ES module exports only, never `module.exports`.
- Recorded: `export function`, `class`, `abstract class`, `interface`, `type`,
  `enum` and `namespace`; `export const`, `let` and `var` with a plain name;
  `export declare ...`; `export { a, b as c }` within the file (records `a` and
  `c`); and `export default` of a named function, class or interface, or of a
  bare name. `export { a as default }` records `a`.
- Left out, with a per-file warning that counts them
  (`<path>: N typescript export(s) without a recorded name ...`): destructuring
  (`export const { a } = x`), `export =`, `export import A = ...`, and names that
  are not plain identifiers, such as a dotted `namespace A.B`, ones written with
  an escape, or anything the secret scanner recognizes.
- Left out without a warning, because nothing at the top level is lost or there
  is no name: `export ... from` and `export *` (a name this repository declares
  is recorded from its declaration), anonymous default exports, names
  inside `declare module "x"` or `declare global`, and members of classes,
  interfaces, enums and namespaces. A method such as `handleAlert` is a member,
  so it is not here.
- Names after a file's first parse error are left out (see above).

**Limits.** At most 1,000 unique names from one file, 5,000 in all, and 100,000
characters in all, counted as the map writes them: a letter outside ASCII is
written as an escape of 6 or 12 characters. Past a per-scan limit the names are
cut alphabetically, so which ones stay does not depend on file order. Each limit
adds a warning that counts what it left out.
The largest workspace measured, with 619 TypeScript files, exported 1,432 unique
names in about 7k tokens, 5 per name (2026-12-18), so 5,000 names of that kind
cost about 25k. Never pruned. The character limit bounds the array at about 30k
tokens whatever the repository holds, since a name may be up to 200 characters.

Maps older than schema 1.3 have no `exports` key. Read its absence as "not
recorded", never as "nothing is exported".

### `modules[]`

`{name, file_count}` - top-level module/package groupings of `files[]`. These
are coarse first-path-segment buckets (`core`, `docs`, `.` for the root), **not**
Python dotted module names. To list a module's files, filter `files[]` by first
path segment; maps older than schema 1.2 carried `{name, files}` instead, which
repeated every path in both tiers. They resolve as oracle references but say very
little; use them for grouping labels, not for claims.

Note the correlation: `modules[]` and `import_edges[]` shapes are linked through
`truncation_applied`, and that flag is the only way to know - neither array is
self-describing.

### `stubs[]`

`{path, line, marker}` for every detected stub or unfinished-code marker.
`summary.stub_count` is the same population, counted. Pruning may empty this
array, so check that count before reporting none. The markers:

- `TODO` and `FIXME`, in any case, as the first word of a comment. `//` and
  `/* */` comments are read in JavaScript, TypeScript, Go, Rust, Java, C#,
  Kotlin, Swift, C, C++, PHP, CSS and single-file components; `#` comments in
  PHP and in every other file.
- `NotImplementedError`: a `raise NotImplementedError`, which is Python.
- `pass-stub`: a `pass` on the line after a `def` or `class`, also Python.
- `mock-or-fake-in-non-test-path`: `mock` or `fake` in the file name of a file
  that is not a test.

This is a search for those markers, not proof that code is finished. Other forms
of unfinished code are not detected and raise no warning: `todo!()` in Rust,
`throw new Error("not implemented")`, a hardcoded return value, a marker in an
HTML comment. So report "no markers found", never "nothing is unfinished". When
files have a type the scan does not recognize, such as `.sql`, a warning names
the types and counts the files:
`TODO and FIXME looked for only after # in N file(s) of unrecognized types: ...`.
Files without an extension, such as `Jenkinsfile`, are not in that count.

At most 5000 markers are kept for one file, the first by line. The rest are
counted in `<path>: N stub marker(s) left out (more than 5000 in one file)`, and
`summary.stub_count` counts only the ones kept.

This array feeds the guide's Stubs, fallbacks, and experimental code section -
the section a reader deciding whether to depend on the system needs most.

### `secrets_redacted`

`{count, by_type}` - **counts only, never values**. The values do not exist
anywhere in this file to leak.

A `count` of `0` means the two-tier detector found nothing, not that the
repository has no secrets. State the disclosed scope boundary (in
`core/reference/honesty-rules.md`) rather than implying full coverage.

### `ignored_paths[]`

Bare **directory names** skipped beyond `.gitignore` (`vendor`, `node_modules`,
`dist`, `build`, `.venv`, `target`, ...) - not path prefixes. A reference whose
directory segments match one of these draws an oracle advisory rather than a
hard failure, since the scanner deliberately never walked there.

### `warnings[]`

Free-text degradation notes, folded from every scanner module's own warnings
channel into one flat, sorted, deduplicated list. Every entry must surface in the
guide's Known limitations and trust contract - this array is the scanner telling
you exactly where it under-delivered.

Most entries name one file: `<path>: <message>`. When more than 20 files share a
message, only the first 3 by path keep their own line, and one more line counts
the rest:

```
23 more files: syntax error, imports not extracted
broken00.py: syntax error, imports not extracted
broken01.py: syntax error, imports not extracted
broken02.py: syntax error, imports not extracted
```

A message that starts with a count, such as `2 typescript import(s) left out
...`, is grouped whatever the count, and the line for the rest gives their total.
The other paths are not listed anywhere in the map. The count line sorts with the
rest, so it need not sit next to its examples.

Warnings that mean a file was not read, or was read only in part, so what the map
says about it is incomplete:

- `<path>: larger than the read limit, not read` and
  `<path>: not a text file, not read`: a manifest whose dependencies are not in
  the map.
- `<path>: N python import(s) left out because the specifier is not a plain path
  or name`: imports with no edge, like the TypeScript line above.
- `<path>: more than N dependency names, not used to resolve imports`, and
  `N package.json file(s) not used to resolve imports, ...`: imports that manifest
  would have marked `third_party` are `unresolved` instead.
- `<path>: N stub marker(s) left out ...`, `<path>: N dependency name(s) left out
  ...`, `<path>: N script(s) left out ...` and `N path(s) left out of the scan
  ...`: described under `stubs[]`, `detail.manifests[]` and `files[]`.
