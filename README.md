# repo-mapper

A runtime-agnostic tool — delivered first as a Claude Code plugin — that turns any local repository at a given git ref into a self-contained, navigable HTML architecture guide. It blends *what the code does* with *why it matters*, grounded in a deterministic, stdlib-only Python scanner, and stays explicitly honest about what is verified versus inferred.

Status: v1. The scanner (`repo-map.json`), the guide renderer (`guide.html`), the
oracle that checks every cited path and diagram label against the scan, and the
Claude Code skill are built and tested, and a full run against a real
application repository passed acceptance. Claude Code is the only supported
runtime today; a Codex adapter is sketched but not wired. Deferred capabilities
and known limits are in [the roadmap](core/playbook/roadmap.md).

## Requirements

- Python 3.12 or later on the `python` the plugin runs. Nothing else is installed:
  the scanner uses the standard library only.
- git, for scanning a repository at a ref. A plain directory works with
  `--plain-dir`.
- [Claude Code](https://claude.com/claude-code), to generate the guide itself.
  The scanner also runs on its own.

## Install

In Claude Code, add this repository as a plugin marketplace and install the
plugin from it:

```text
/plugin marketplace add sumgup0/repo-mapper
/plugin install repo-mapper@repo-mapper
```

Then ask Claude for an architecture guide of a repository.

To update later, run these in a terminal and restart Claude Code:

```text
claude plugin marketplace update repo-mapper
claude plugin update repo-mapper@repo-mapper
```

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
and hostile manifests or source files cannot stop a scan.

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

To also extract imports from `.ts` and `.tsx` files, install a parser into the Python that runs the scan:

```text
python -m pip install "tree-sitter>=0.26,<0.28" "tree-sitter-typescript>=0.23,<0.24"
```

This works on Windows or Linux. The parser runs in a
separate process with memory and time limits, which macOS cannot enforce, so it
is not used there. Other versions are ignored, and the map's `warnings` say so.
When the parser was used, `tool_versions` in the map lists `tree_sitter`.
`--no-accelerators` turns it off for one scan.

Imports inside `.svelte`, `.vue` and `.astro` files are not read. An import of
one of the repository's own workspace packages, or of a file inside it, resolves
when it leads to a scanned file. Build output that git ignores is traced to its
source when the package's `tsconfig.json` sets both directories, with low
confidence. Path aliases are read from `tsconfig.json`, not from a
bundler's config, and the edges they give have low confidence.

## Development

```text
python -m pip install -r requirements-dev.txt ruff==0.16.3 mypy==1.15.0
python -m pytest -q
ruff check . && ruff format --check .
mypy core/repomapper core/scripts --python-version 3.12
```

ruff and mypy are pinned to the versions CI uses, because ruff's formatting
changes between minor releases.

CI runs these on Python 3.12 and 3.14, on Linux and Windows, with and without
the optional parser.

For a release, raise `version` in `.claude-plugin/plugin.json` and tag the
commit `v<version>`. Installed copies do not update until that version changes.

## Documentation

- [`core/reference/repo-map-schema.md`](core/reference/repo-map-schema.md): every
  field of `repo-map.json`, including what pruning removes.
- [`core/reference/honesty-rules.md`](core/reference/honesty-rules.md): the rules
  a guide must follow, from redaction to the under-draw rule.
- [`core/playbook/phases.md`](core/playbook/phases.md): the guide-writing
  workflow the skill follows.
- [`docs/`](docs/): dated design plans, requirements and reviews. They record
  why things were decided and are not kept up to date; where they disagree with
  `core/`, `core/` is right.

## Security

Scanned repositories are treated as hostile. To report a way one can break that,
see [SECURITY.md](SECURITY.md).

## License

MIT; see [LICENSE](LICENSE). Guides embed Mermaid and the libraries bundled with
it, whose licenses are in
[`core/assets/THIRD_PARTY_NOTICES.txt`](core/assets/THIRD_PARTY_NOTICES.txt) and
in the source of every guide.

## Acknowledgments

Built with [Claude Code](https://claude.com/claude-code) (Anthropic). Design,
implementation, and review were orchestrated through Claude models; all
decisions and published content are the author's own.
