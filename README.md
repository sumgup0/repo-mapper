# repo-mapper

repo-mapper is a Claude Code plugin that writes an architecture guide for a code
repository: one HTML file that explains what the system does, how its parts fit
together, and why it is built that way.

It is for anyone who has to understand a codebase they did not write: a new team
member, a reviewer, or someone deciding whether to depend on it.

## Why not just ask Claude to explain the repo?

You can, but you cannot easily tell which parts of the answer are true.
repo-mapper adds checks around the writing:

- **A scan comes first.** A Python program lists the files, dependencies, entry
  points and imports. It gives the same answer for the same files, and Claude
  writes from it.
- **Citations are checked.** The guide cites the files behind its claims. A second
  program refuses to pass a guide that cites a file, or draws one in a diagram,
  that the scan did not find.
- **Uncertainty is shown.** Claims are tagged `[verified]`, `[inferred]` or
  `[unverifiable]`, and the guide ends with a list of what was not verified.

The checker proves that a cited file exists, not that the sentence about it is
right. Treat a guide as a well-sourced draft, not as proof.

## What you get

A single `guide.html` of about 4 MB that works offline, with a navigation sidebar
and Mermaid diagrams. The sections depend on the kind of repository (pipeline, web
API, library, command-line tool or monorepo) and usually include:

- an overview, and why the system exists when the repository's own documents say so
- the architecture and the module graph
- one worked example, followed from input to output
- unfinished code, fallbacks and known limitations
- how to run it locally
- a trust section: how much was read, what was left out, what is unverified

![The first page of a guide, with a sidebar of sections and a diagram of how repo-mapper works](docs/images/sample-guide.png)

This is repo-mapper's guide to its own code. To see all of it,
[download the sample guide](https://github.com/sumgup0/repo-mapper/releases/download/v1.1.0/sample-guide.html)
and open it in a browser. Its worked example shows three numbers from the scan
that mislead when taken at face value, and how the guide deals with them.

## Requirements

- [Claude Code](https://claude.com/claude-code). It is the only supported runtime;
  [Codex](#codex-untested) may work but is untested.
- Python 3.12 or later. The plugin installs no Python packages.
- git, unless you scan a plain directory.

It is tested on Linux and Windows. macOS is not tested.

## Install

In Claude Code:

```text
/plugin marketplace add sumgup0/repo-mapper
/plugin install repo-mapper@repo-mapper
```

To update later, run these in a terminal and restart Claude Code:

```text
claude plugin marketplace update repo-mapper
claude plugin update repo-mapper@repo-mapper
```

### Codex (untested)

Codex can read Claude Code plugins, and the skill is written to work there, but
nobody has done a full run yet. To try it, in a terminal:

```text
codex plugin marketplace add sumgup0/repo-mapper
codex plugin add repo-mapper@repo-mapper
```

By default Codex blocks network access for commands, so mapping a repository from
a URL needs your approval. [The roadmap](core/playbook/roadmap.md#codex-adapter)
lists what still has to be checked.

## Use

Open Claude Code in the repository and ask, for example:

- "Write an architecture guide for this repo."
- "Map the codebase in ../payments."
- "I am new here. Make me an onboarding doc for this repository."

You can also give the URL of a repository. Claude asks before it clones anything.

It stops twice and waits for you:

1. **After the scan**, it shows what it found and asks what the system is for. You
   can skip this.
2. **Before writing**, it shows the planned outline. Confirm it, comment on it or
   send it in another direction.

The guide is written to `artifacts/repo-guide/<repo>-<ref>/guide.html` in the
directory you are working in.

**It describes the files on disk.** To map a tag or another branch, check it out
first. Uncommitted changes to tracked files are included.

## Languages

Claude can read and describe code in any language. What differs is how much the
scan can establish by itself, and so how much of the guide it can back up.

| Language | Import graph | Dependencies read from | Entry points found |
|---|---|---|---|
| Python | Yes | `pyproject.toml`, `requirements*.txt` | `__main__` guards, common file names |
| TypeScript (`.ts`, `.tsx`) | With an [optional parser](#optional-typescript-and-javascript-imports); not on macOS | `package.json` | `package.json` `bin` and `start` |
| JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`) | With the same optional parser; not on macOS | `package.json` | `package.json` `bin` and `start`, `index.js` |
| Rust | Between Cargo packages, not between files | `Cargo.toml` | Cargo binaries |
| Go | Yes, from each file to the package directory it imports, within one module | `go.mod` | No |
| Java | No | `pom.xml`, not Gradle | No |
| C, C++, C#, Kotlin, PHP, Ruby, Shell, Swift | No | No | No |

A `Dockerfile` with `CMD` or `ENTRYPOINT` is found as an entry point whatever the
language. Other file types, including `.vue`, `.svelte`, HTML, CSS and SQL, are listed and counted as "other".

When the scan cannot establish something, the guide says so instead of guessing.

## Limits

- Directories named `node_modules`, `vendor`, `third_party`, `dist`, `build`,
  `target`, `venv` and `.venv` are skipped, even when they are committed.
- Test files are recognized by name for Python, Go, JavaScript and TypeScript. In
  other languages, only by a directory such as `tests/`.
- A large repository is scanned in full, but the scan result is shortened to fit a
  size limit (`--max-tokens`), and says what was dropped.
- Imports built at run time and wiring done by a framework are not traced.
- Imports between two Go modules of one repository are counted, not followed.

## Privacy and secrets

- The scan runs on your computer and sends nothing anywhere. Writing the guide
  does not: the model reads the source files, so their contents go to your model
  provider, as in any Claude Code or Codex session.
- The scanner runs nothing from the repository, and Claude is told not to either.
- Credentials the scan recognizes are left out of `repo-map.json`, and files such
  as `.env` contribute key names only. It cannot recognize every kind of secret.
- Claude is told never to put a secret in a guide, and a guide containing a
  credential in one of those known formats is refused. Other kinds of secret can
  still get through. **Read a guide before you share it.**
- `repo-map.json` holds the full path of the scanned folder, which can include
  your user name.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Optional: TypeScript and JavaScript imports

To add TypeScript and JavaScript to the import graph, install a parser into the Python that runs
the scan:

```text
python -P -m pip install "tree-sitter>=0.26,<0.28" "tree-sitter-typescript>=0.23,<0.24"
```

Run it from a folder outside the repository you are mapping. Without `-P`,
`python -m` looks for `pip` in the current folder first, and that folder would be
a repository you do not trust.

It works on Linux and Windows. It runs in a separate process with memory and time
limits, which macOS cannot enforce, so it is not used there. Other versions are
ignored, with a warning. `--no-accelerators` turns it off for one scan.

It follows relative imports, `#name` imports, imports of the repository's own
workspace packages, and path aliases in `tsconfig.json`. In JavaScript it reads `import` and `require`,
and looks files up in the order Node does. It does not read imports
inside `.svelte`, `.vue` and `.astro` files, or aliases set only in
`jsconfig.json` or a bundler's config. The [schema guide](core/reference/repo-map-schema.md) has the details.

## Using the scanner alone

The scanner runs without Claude and writes JSON:

```text
python core/scripts/build_repo_map.py <repo> --out repo-map.json
```

Add `--plain-dir` for a directory that is not a git repository. The
[schema guide](core/reference/repo-map-schema.md) explains every field.

## Development

```text
python -m pip install -r requirements-dev.txt ruff==0.16.3 mypy==1.15.0
python -m pytest -q
ruff check . && ruff format --check .
mypy core/repomapper core/scripts --python-version 3.12
```

ruff and mypy are pinned to the versions CI uses, because ruff's formatting
changes between minor releases. CI runs the tests on Linux with Python 3.12 and
3.14 and on Windows with 3.12, and on Linux again with the TypeScript parser.

For a release, raise `version` in `.claude-plugin/plugin.json` and tag the
commit `v<version>`. Installed copies do not update until that version changes.

More to read:

- [`core/playbook/phases.md`](core/playbook/phases.md): the steps Claude follows.
- [`core/reference/honesty-rules.md`](core/reference/honesty-rules.md): the rules a
  guide must obey.
- [`core/playbook/roadmap.md`](core/playbook/roadmap.md): what is deferred, and why.
- [`docs/`](docs/): dated design notes. They record why things were decided and are
  not kept up to date; where they disagree with `core/`, `core/` is right.

## License

Copyright (C) 2026 sumgup0

repo-mapper is free software: you can redistribute it and/or modify it under the
terms of the GNU Affero General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full text.

In short: you may use, change and share repo-mapper, and if you pass on a changed
version, or let others use one over a network, you must make its source available
under the same license.

**The guides you generate are not covered by it.** The page every guide is built
from, [`core/assets/shell.html`](core/assets/shell.html), is under the MIT
License, so a guide holds no code under the AGPL. Guides also embed Mermaid and
the libraries bundled with it. The template's notice and theirs are in
[`core/assets/THIRD_PARTY_NOTICES.txt`](core/assets/THIRD_PARTY_NOTICES.txt) and
in the source of every guide.

Version 1.2.0 is the first under this license. Version 1.1.0 and earlier, and the
commits published between 1.1.0 and the change of license, were released under
the MIT License and stay available under it.

## Acknowledgments

Built with [Claude Code](https://claude.com/claude-code) (Anthropic). Design,
implementation, and review were orchestrated through Claude models; all
decisions and published content are the author's own.
