# repo-mapper v1 - Gap analysis vs the gold standard (Task 44)

**Date:** 2026-08-07
**Generated artifact:** `artifacts/repo-guide/reference-app-<ref>/guide.html` (local, gitignored)
**Gold standard:** `reference-guide.html` (user-provided, generated 2026-06-28 at the same ref)
**Target:** `reference-app`, pinned at the exact commit the gold
standard's footer records, so nothing below conflates generation quality with repo drift.

## Method

The guide was produced by the shipped pipeline exactly as `SKILL.md` drives it: scan ->
evidence ledger -> recorded gates -> outline per `archetype-pipeline.md` -> authored
sections under `honesty-rules.md` -> oracle loop -> render -> trust contract. The
authoring worker was firewalled from the gold standard (never read it), so this measures
generation from repo evidence, not imitation. The comparison below is the orchestrator's
own read of both documents side by side, plus independent spot-checks of the generated
guide's claims against the reference app's source.

## Scan verification (Task 42)

| Check | Result |
|---|---|
| Files / truncation | 142 files, `truncation_applied` false |
| Src-layout resolution (dual-key map) | **236/236 internal `app.*` specifiers resolved (100%)** - the audit fix's first real-world test, passed outright |
| Unresolved edges | 161, all third-party (`sqlalchemy`, `fastapi`, `pytest`, ...) - correct v1 under-draw |
| Secrets | 12 redacted, all hand-checked keys-only; zero real secrets present, zero missed, one harmless length-branch false positive |
| Design 12.3 (entropy threshold) | **CLOSED: threshold acceptable, no tuning.** One naming issue found: `by_type` labels whole-value `.env*` discards as `"entropy"` when only 1 of 12 actually passed the entropy heuristic - a code-level bucket-name fix, tracked below |
| Stubs / warnings | 0 stubs; one expected cross-language scope warning |

## Structural coverage vs the gold standard

Scored under the T44 note: the gold standard's h2+h4 spine maps to our h2+h3 nav by
design, and structural coverage counts as parity.

Every major section of the gold standard has a counterpart: why-it-exists framing,
input data (with the two-path comparison table), matching logic, per-stage
significance, the worked example end-to-end, architecture/system context,
process split, orchestration with the transaction boundary, job lifecycle, both
enrichment stages with per-field reader guidance, report output and section map,
persisted data model (erDiagram), execution modes and fallbacks, module graph,
configuration, run locally, and the understanding checklist (mindmap). 41 sections,
zero duplicate titles, no stray H1, ASCII throughout.

The generated guide adds four sections the gold standard does not have: Stubs/
fallbacks/experimental (as a destination, not scattered caveats), Known limitations,
Trust contract, and What is NOT verified. These are the design's additions, working
as intended.

**Verdict: structural parity reached, plus the honesty extensions.**

## Diagram economy

15 diagrams (9 flowchart, 3 sequence, 1 stateDiagram-v2, 1 erDiagram, 1 mindmap)
against the archetype budget of 8-16 and the soft cap of 16 for a 5-stage pipeline.
Types unlocked from evidence (a real status enum unlocked the state diagram;
models unlocked the ER). Every diagram carries its one-line "what this reveals".
The gold standard's 26 was the ceiling for a doc-rich pipeline, not the target;
scoring per the budget heuristics, 15 is on-spec. The dashed-arrow convention is a
deliberate improvement: all 84 internal src/ edges carry `confidence: low` (the
`from X import symbol` pattern cannot be statically confirmed without executing
`__init__.py`), and the guide draws them dashed and says why - the gold standard
drew equivalent arrows solid with no confidence disclosure.

## Domain depth

Evidence signal STRONG (15 domain docs, 5-file plans tree, design-rationale
docstrings), and the guide uses it: 13 `why:` citations grounding domain callouts,
plus the earned fifth significance-table column.

**Correction (2026-08-07, post-acceptance user review).** The first accepted
version of this analysis attributed the guide's narrative conservatism entirely
to "the design working as intended". User review disproved half of that: the
guide contained NO product-level narrative at all (the domain's own key terms appeared zero times in prose) even though the ledger
carried it verbatim - its requirements document states the product's mission directly. Root cause was an
archetype gap, not an honesty ceiling: `archetype-pipeline.md` had no
"Why <system> exists" section and its Overview rule let one clause satisfy
"what the system is for", while the anti-laundering rules pushed the authoring
model toward safely-citable mechanism prose. Fixed the same day: the archetype
now requires a plain-language product-narrative first paragraph in the Overview
plus an evidence-gated "Why <system> exists" section, honesty-rules.md states
explicitly that cited product narrative is not laundering, and the reference guide's
opening was regenerated under the amended rules (oracle re-passed, 0 hard
failures).

A second prose pass the same day closed five further register gaps vs the gold
standard, each encoded as an archetype rule so future guides inherit them:
stage-why callouts lead with real-world stakes before trust machinery; worked
examples must show the success-mode output as a code reading when the traced
environment degrades, land the derivation punchline, and end on the human
audience; the Overview opens with a bolded End-goal sentence; the Why section
closes with a "What <system> is not" negative-space callout; and named input
fields get a per-field why-it-matters table. One boundary deliberately NOT
crossed: the gold standard freely asserts domain expertise its repo never states - our guides carry only the domain vocabulary the evidence itself names, which is the honesty design holding, not
a gap to close.

What remains true, and stands as the tool's ceiling: the guide defers domain judgment entirely (the first question a domain expert would ask goes unasked), and it states in the Overview that no domain claim was evaluated for
correctness. That part is the design working as intended: evidence-grounded
narration, not expertise.

## The honesty layer (where the generated guide exceeds the gold standard)

The gold standard contains zero citations, zero confidence tags, no trust contract,
and no NOT-verified list. The generated guide carries 106 citation blocks (93 src,
13 why), 112 verified / 3 inferred / 0 unverifiable tags, a field-by-field
deterministic trust contract (27.5% files-read stated plainly; 103 never-cited files
listed; the repo's claims about itself explicitly neither confirmed
nor refuted), and a first-iteration oracle pass (0 hard failures, verified
non-vacuous by a deliberate fabrication probe that correctly failed). 429 soft flags,
all inspected, all legitimate soft-channel content - none chased to zero.

## Accuracy spot-checks (orchestrator, independent)

The guide's three substantive findings about the reference app were verified line-by-line against
source, and all three were real: a failure that was logged but not reported in the run's
result, documentation of modules that do not exist, and a demo fixture that had drifted from
the code. Details are left out because the reference app is private.

These findings are the strongest evidence for the tool's value proposition: a guide
that *discovers things about the repo its own documentation gets wrong*, with every
claim surviving independent verification. The gold standard contains nothing
comparable.

## Gaps and follow-ups (none block v1 acceptance)

1. **Renderer polish (cosmetic, seen in visual review):** multi-line blockquote
   callouts render as separated stanzas rather than one flowing block, and a literal
   `---` horizontal rule is not in the M7 dialect (renders as text). Both are small
   `blocks.py` additions; the archetype can meanwhile avoid `---` separators.
2. **`secrets_redacted.by_type` naming:** whole-value sensitive-file discards are
   bucketed as `"entropy"`; they should carry their own bucket (e.g.
   `"sensitive_file"`) so the entropy count means what it says.
3. **`unresolved` conflates third-party with unknown:** declared dependencies
   present in `pyproject.toml` could be classified distinctly (e.g. `third_party`)
   so `unresolved` keeps its alarm value. Design look, not a defect.
4. **Expert-depth ceiling:** ops/test-infrastructure coverage is thin (27.5%
   files-read, honest but modest; CI, Dockerfiles, and the 61-file test tree are
   largely uncited) and domain judgment is absent by design. A future depth pass
   or a domain-expert Gate C would be product work, not a v1 gap.
5. **Trust-contract spec nuance:** instruction-shaped-but-benign files (AGENTS.md,
   CLAUDE.md in the target) have no place in the strict injection-count field; the
   run recorded them separately. Worth one line in phases.md eventually.

## Verdict

**v1 is accepted.** The pipeline produced, in 16 minutes against a real src-layout
domain-heavy repository, a guide with structural parity to a hand-crafted gold
standard, on-budget diagram economy, evidence-grounded domain narration, a
first-iteration oracle pass, a complete deterministic trust contract - and three
independently verified discoveries about the target repo that its own documentation
contradicts. The remaining gaps are polish items and disclosed ceilings, tracked
above and in the design roadmap. The project's premise - that an honest,
evidence-bound guide beats a fluent one - held all the way to the end.
