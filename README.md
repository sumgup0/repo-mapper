# repo-mapper

A runtime-agnostic tool — delivered first as a Claude Code plugin — that turns any local repository at a given git ref into a self-contained, navigable HTML architecture guide. It blends *what the code does* with *why it matters*, grounded in a deterministic, stdlib-only Python scanner, and stays explicitly honest about what is verified versus inferred.

Status: v1 accepted. The scanner (repo-map.json), renderer (guide.html),
anti-hallucination oracle, reference content, and Claude Code skill adapter are
built and tested, and the real-world validation run passed acceptance (see the
[gap analysis](docs/plans/2026-06-27-repo-mapper-gap-analysis.md)). Deferred
capabilities and watch items are tracked in [the roadmap](core/playbook/roadmap.md).

## What the scan covers

| Evidence | Coverage |
|---|---|
| Files, languages, tests | Every scanned file. Secret values are redacted, never copied, and sensitive config files such as `.env` show key names only. |
| Manifests | `package.json`, `requirements*.txt`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `pom.xml` |
| Entrypoints | Python `__main__` guards, `package.json` `bin` and `start`, Cargo binary targets, Dockerfile `CMD`/`ENTRYPOINT` |
| Import edges | Python always. TypeScript (`.ts`, `.tsx`) with the optional parser below. Other languages are not extracted, and the map says so. |
| Package graph | Declared dependencies between Cargo packages, including workspace inheritance |

Anything the scan could not establish is left out of the map and named in its
`warnings`, rather than guessed. Large maps are pruned to a token ceiling
(`--max-tokens`); `pruning_notes` records what was dropped.

The scanned repository is treated as untrusted input: nothing in it is executed,
and hostile manifests or TypeScript files cannot stop a scan.

## Usage

As a Claude Code plugin, ask for an architecture guide of a repository. The
skill runs the scan, stops twice for your input, and writes
`artifacts/repo-guide/<repo>-<ref>/guide.html` under the working directory.

The scanner also runs on its own:

```text
python core/scripts/build_repo_map.py <repo> --out repo-map.json
```

Add `--plain-dir` for a directory that is not a git repository.

## Optional: TypeScript import edges

Scanning needs only Python 3.9 or later. To also extract imports from `.ts` and
`.tsx` files, install a parser into the Python that runs the scan:

```text
python -m pip install "tree-sitter>=0.26,<0.28" "tree-sitter-typescript>=0.23,<0.24"
```

This needs Python 3.10 or later, on Windows or Linux. The parser runs in a
separate process with memory and time limits, which macOS cannot enforce, so it
is not used there. Other versions are ignored, and the map's `warnings` say so.
When the parser was used, `tool_versions` in the map lists `tree_sitter`.
`--no-accelerators` turns it off for one scan.

Imports inside `.svelte`, `.vue` and `.astro` files are not read, and imports of
a repository's own workspace packages or `tsconfig` aliases are reported as not
resolved in this version.

## Development

```text
python -m pip install -r requirements-dev.txt ruff==0.16.3 mypy==1.15.0
python -m pytest -q
ruff check . && ruff format --check .
mypy core/repomapper core/scripts --python-version 3.9
```

ruff and mypy are pinned to the versions CI uses: ruff's formatting changes
between minor releases, and newer mypy can no longer check against Python 3.9.

CI runs these on Python 3.9 and 3.12, on Linux and Windows, with and without
the optional parser.

See the [design document](docs/plans/2026-06-27-repo-mapper-design.md) for details.

## Acknowledgments

Built with [Claude Code](https://claude.com/claude-code) (Anthropic). Design,
implementation, and review were orchestrated through Claude models; all
decisions and published content are the author's own.
