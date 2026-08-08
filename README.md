# repo-mapper

A runtime-agnostic tool — delivered first as a Claude Code plugin — that turns any local repository at a given git ref into a self-contained, navigable HTML architecture guide. It blends *what the code does* with *why it matters*, grounded in a deterministic, stdlib-only Python scanner, and stays explicitly honest about what is verified versus inferred.

Status: pre-alpha. The scanner (repo-map.json), renderer (guide.html), and
anti-hallucination oracle are built and tested; the reference content, the
Claude Code skill adapter, and the real-world validation run are still in
progress.

See the [design document](docs/plans/2026-06-27-repo-mapper-design.md) for details.

## Acknowledgments

Built with [Claude Code](https://claude.com/claude-code) (Anthropic). Design,
implementation, and review were orchestrated through Claude models; all
decisions and published content are the author's own.
