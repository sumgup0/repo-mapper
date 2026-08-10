# repo-mapper

A runtime-agnostic tool — delivered first as a Claude Code plugin — that turns any local repository at a given git ref into a self-contained, navigable HTML architecture guide. It blends *what the code does* with *why it matters*, grounded in a deterministic, stdlib-only Python scanner, and stays explicitly honest about what is verified versus inferred.

Status: v1 accepted. The scanner (repo-map.json), renderer (guide.html),
anti-hallucination oracle, reference content, and Claude Code skill adapter are
built and tested, and the real-world validation run passed acceptance (see the
[gap analysis](docs/plans/2026-06-27-repo-mapper-gap-analysis.md)). Deferred
capabilities and watch items are tracked in [the roadmap](core/playbook/roadmap.md).

See the [design document](docs/plans/2026-06-27-repo-mapper-design.md) for details.

## Acknowledgments

Built with [Claude Code](https://claude.com/claude-code) (Anthropic). Design,
implementation, and review were orchestrated through Claude models; all
decisions and published content are the author's own.
