# Archetype: pipeline (flagship)

The reference outline for a repository whose center of gravity is a **staged
transformation**: something enters, passes through named stages that each add or
refine information, and something leaves. Data pipelines, ETL, media processing,
report generators, ingest-enrich-emit services, batch job runners.

This is the flagship archetype. It is modelled on the gold-standard guide the
project is validated against, and it is the most demanding of the five: a good
pipeline guide answers not just "what runs in what order" but "what does each
stage *mean*, and what breaks if it degrades."

Every other archetype is a lighter relative of this one. Read this file even when
writing a different archetype - the structural rules, the significance table, and
the worked example apply everywhere.

---

## When this archetype applies

Selection signals, in rough order of strength:

- A module or directory whose names read as stages (`ingest`, `parse`,
  `enrich`, `transform`, `report`, `emit`).
- A worker, task queue, or job runner: Celery, RQ, Airflow, a `worker.py`, a
  `tasks/` package, a scheduler entrypoint.
- A persisted **job** or **run** record with a status field.
- An orchestration function that calls several single-purpose functions in a
  fixed order and threads one accumulating object through them.
- Entrypoints of kind `cli` or `main` that take an input artifact and write an
  output artifact.

If the repository is a request/response service with no staged batch work, use
`archetype-web-api.md`. If it is several deployable units, use
`archetype-monorepo.md` for the top level and this file for whichever unit is a
pipeline.

---

## Structural rules of the outline

These are rules of the document itself, not suggestions. They exist because the
renderer derives the page title, the sticky nav, and every anchor link from the
heading structure.

**1. The guide starts at `##`. It never contains a `# ` heading.**
The document's single H1 comes from the renderer's `--title` argument. A `# `
heading written into `guide.md` renders a **second** H1 on the page.

**2. Only `##` and `###` appear in the sticky nav.**
`####` renders as a heading but is unreachable from the nav. Never hang a section
a reader is expected to navigate to off a `####`. Use `##` for the major sections
below and `###` for their sub-sections. Reserve `####` for genuinely incidental
sub-points inside a `###`.

**3. Section titles must be unique across the whole document.**
Duplicate `##`/`###` text produces colliding anchor slugs: invalid HTML, and the
second instance is unreachable by its own nav link. Qualify every repeat.
Write `### Enrichment stage overview` and `### Report stage overview`, never two
bare `### Overview` headings. This matters most in a pipeline guide, where a
per-stage structure naturally wants to repeat the same sub-heading under each
stage - so qualify by stage name every time.

**4. Every structural claim carries a confidence tag and, where verified, a
citation on its own line.** See `core/reference/honesty-rules.md`.

**5. Callout paragraphs and list items are each ONE source line - never
wrap them.** The renderer has no continuation-line support: a wrapped list
item terminates its list (numbering restarts, the continuation orphans into
a bare paragraph), and each wrapped callout line becomes its own blockquote
fragment. Ordinary paragraphs reflow fine and may wrap freely; `> ` callout
lines and `- `/`1. ` items must run long instead. (Observed on the first
validation guide: 31 fragmented list items and 11 fragmented callouts from
source wrapping alone.)

---

## The outline

Anchor sections are fixed; the adaptive middle is chosen at Gate B from the
evidence. Sections marked ANCHOR appear in every pipeline guide. Sections marked
MIDDLE appear when the repository has the evidence for them, in this order.

### Section order

```markdown
## Overview                              (ANCHOR)
## Why <system> exists                   (MIDDLE - first when evidence permits)
## What the input data is                (MIDDLE)
## How processing and matching works     (MIDDLE)
## Significance of each pipeline stage   (MIDDLE - the significance table)
## Worked example: <concrete input> end-to-end   (MIDDLE - required)
## Architecture                          (ANCHOR)
## Orchestration                         (MIDDLE)
## Job lifecycle                         (MIDDLE)
## <Name> enrichment stage               (MIDDLE - one per enrichment stage)
## Output and deliverable                (MIDDLE)
## Execution modes and fallbacks         (MIDDLE)
## Module graph                          (ANCHOR)
## Configuration                         (MIDDLE)
## Stubs, fallbacks, and experimental code (ANCHOR)
## Run locally                           (ANCHOR)
## Known limitations                     (ANCHOR)
## Trust contract                        (ANCHOR)
## Understanding checklist                (ANCHOR)
```

### Overview (ANCHOR)

Three to six paragraphs. **The first paragraph is plain-language product
narrative, not architecture:** what problem this system solves, for whom, and
what happens without it - written so a reader who knows nothing about software
or the domain still understands why the repository exists. When the evidence
ledger supports it (a requirements doc, a README mission statement, domain
docs), cite it with a `why:` citation; mechanism prose ("what enters, what
leaves, the shape of the middle") starts at the second paragraph, never the
first. A guide that opens with transport protocols and worker queues has
buried its own lede.

When the ledger supports it, open the very first paragraph with a bolded
at-a-glance sentence - `**End goal:** <one sentence a reader can absorb in
ten seconds>` - before any other prose. This is the dialect-compatible
version of a summary banner: one scannable sentence, cited, that tells a
reader whether this guide is about the thing they think it is about.

Then state, explicitly:

- The domain-evidence signal from Gate B (`STRONG` / `WEAK` / `NONE`). If it is
  `NONE`, say plainly that this guide is technical-only and contains no domain
  interpretation.
- What the scan covered and what it did not.

One overview `flowchart LR` with the whole pipeline in under ~15 nodes. This is
the diagram most readers will look at and nothing else, so spend the effort here.

### Why <system> exists (MIDDLE - first among the middle sections when evidence permits)

The product story, told from the repository's own evidence. Present when the
evidence signal is STRONG or WEAK; absent when it is NONE (a technical-only
guide says so in the Overview instead of faking a mission statement).

Two to four short paragraphs answering, in order: what real-world problem
exists, what this system does about it, and what the stakes of getting it
wrong are. Every sentence rests on a `why:` citation into the ledger (a
requirements document, README mission text, domain docs) or a `src:` citation
where the code itself names the stakes (curated data, allow-lists, domain
constants). This is the section a non-technical reader - a stakeholder, a new
hire, a buyer - reads first and possibly alone, so it contains no
architecture vocabulary at all: no transport, no queues, no file paths in
prose (citations carry the paths).

This section is narrative, not laundering: quoting and citing the repo's own
stated purpose is exactly what the `why:` channel is for. See the
verdict-laundering rule in `core/reference/honesty-rules.md` for the
boundary - state the mission as the repo's stated mission, never as the
guide's own certification that the mission is achieved.

Close the section with a negative-space callout - **What <system> is not** -
enumerating the things a hopeful reader might assume that the evidence
actually rules out: scope the repo's own docs disclaim, inputs it does not
accept, decisions it does not make, roles it does not replace. Each item
cited (a scope statement, a disclaimer string in a template, a schema that
lacks the field). Negative space is some of the highest-value prose in a
guide, because wrong assumptions about what a system does are more expensive
than ignorance of how it works.

### What the input data is (MIDDLE)

The shape of the input, where it comes from, and every distinct ingest path. If
there is more than one ingest path, add a `### Path comparison` sub-section with
a table (path / trigger / what it produces / when it is used) - a reader
choosing between two entry points needs the comparison more than either
description.

When the input has named fields, present them as a table with a per-field
stakes column - field / required / meaning / why it matters - rather than
flowing prose. "Why it matters" is the column that earns the table: what
breaks, degrades, or silently changes when the field is absent or wrong,
strictly as far as the evidence shows (a validator that rejects, a matcher
that declines, a report column that renders a dash). Prose can carry the
same facts; the table is what a reader consults twice.

### How processing and matching works (MIDDLE)

The core logic that makes the pipeline non-trivial: the matching key, the
join, the routing decision, the algorithm. This is where a pipeline guide earns
its keep, because this logic is the part a reader cannot infer from directory
names.

If a choice was made here (why *this* key, why *this* ordering), write it as a
`###` sub-section in a domain callout with a `why:` citation. If no ledger entry
supports it, leave it out.

### Significance of each pipeline stage (MIDDLE)

The depth-carrier. See the next section for the exact table.

### Worked example (MIDDLE - required)

Required. See below.

### Architecture (ANCHOR)

The static picture: processes, deployable units, responsibilities. Sub-sections
worth having when the evidence supports them:

- `### System context` - the system and everything outside it it talks to.
- `### Process split` - which processes exist and why the work is divided that
  way.
- `### <Unit> responsibilities` - one per process/service. Qualify by unit name.

### Orchestration (MIDDLE)

The function or class that runs the stages: its order, its error handling, its
transaction boundary, its retry policy. A `sequenceDiagram` belongs here. If
there is a transaction boundary or an atomicity guarantee, give it its own `###`
- it is usually the single most load-bearing design decision in a pipeline and
the one most often misunderstood.

### Job lifecycle (MIDDLE)

Unlocked when a real status field or enum exists. A `stateDiagram-v2` of the job
states, plus prose on who writes each transition and what a stuck job looks like.
Include queue-versus-inline fallback behavior if both exist.

### Enrichment stages (MIDDLE - one `##` per stage)

One `##` section per significant stage. Within each, this repeating skeleton
(qualified by stage name, per structural rule 3):

```markdown
## <Stage> enrichment
### Why the <stage> stage matters
### <Stage> decision logic
### <Stage> sequence
### What a <stage> output field means to a reader
```

`### Why the <stage> stage matters` is the section that separates a real guide
from a generated table of contents. It is a domain callout, it needs a `why:`
citation, and if it has none it is omitted entirely - not softened.

**Lead with the real-world stakes, not the trust machinery.** The callout's
first sentence names what this stage means for the system's actual subject -
the patient, the transaction, the dataset, whatever the domain evidence names
- using the domain vocabulary the ledger and the code themselves carry
(curated lists, domain constants, requirements language). Governance prose
(which flags fire, what stays visible) is the second beat, never the first:
a reader who wants to know why a stage matters is asking about consequences
in the world, and "the flag machinery records degradation" is how the system
manages those consequences, not what they are. Both beats stay within the
evidence - if the ledger names no real-world stakes, that is what the
evidence-gating above is for.

### Output and deliverable (MIDDLE)

What the pipeline actually produces, in the reader's terms: the file, the
report, the row, the message. Include a section map of the output if it is a
structured document.

### Execution modes and fallbacks (MIDDLE)

Modes (supported / fallback / experimental), how a mode is resolved at runtime,
where the flags come from, and how mode metadata propagates to the output. A
pipeline that can silently degrade must say so loudly here: the reader's question
is "how do I know this run was a real one?"

### Module graph (ANCHOR)

The dependency picture, drawn only from `import_edges[]`. Resolved
high-confidence edges solid, low-confidence dashed, everything else absent and
footnoted. State the counts inline, by resolution, so the reader knows how
complete the picture is - `resolved`, `external`, `third_party` and
`unresolved` are four different statements, and only the last one means "this
repository imports something nobody can account for". For a pruned map, take the
counts from `summary.edge_counts` and draw as the flowchart pattern in
`core/reference/diagram-cookbook.md` says.

### Configuration (MIDDLE)

Keys, layering order, and precedence. **Keys only - never values.**

### Stubs, fallbacks, and experimental code (ANCHOR)

Everything from `stubs[]`, plus unfinished code you met while reading that the
scan does not look for, such as a bare `raise` or a hardcoded return. What the
scan does look for is listed under `stubs[]` in
`core/reference/repo-map-schema.md`. A reader deciding whether to depend on this
system needs this section more than any other, and it is the section a generated
guide is most tempted to omit. A pruned map may have emptied `stubs[]`: check
`summary.stub_count` before writing that there are none.

### Run locally (ANCHOR)

The shortest real path from clone to one successful run, read from manifests,
scripts, and compose/CI files. Every command cited. If no runnable path can be
established from the scan, say that instead of inventing one.

### Known limitations (ANCHOR)

Unresolved edges, dynamic imports, DI wiring, barrel re-exports, path aliases left
`unresolved`, languages whose imports were never extracted (see `warnings[]`), and anything the scanner
skipped.

### Trust contract (ANCHOR)

The deterministic coverage/honesty summary. Fields and their provenance are in
`core/playbook/phases.md`, Phase 7.

### Understanding checklist (ANCHOR)

Eight to fifteen questions a reader should be able to answer after reading. Not a
summary - a self-test. Each question should map to a section, and each should be
answerable from the guide alone.

---

## The per-stage significance table

The single highest-value structure in this archetype. It carries the
"mechanical plus why" blend in a verifiable, non-padded form: four short columns
force one specific sentence per stage instead of a paragraph of filler.

Columns, exactly:

| Column | Contains | Rule |
|---|---|---|
| Stage | The stage name as it appears in code. | Must resolve: a real function, module, or file. |
| What it does | One sentence, mechanical. | Present tense, no adjectives. |
| Evidence | The file(s) the row was read from. | Every row cited; a row with no evidence does not ship. |
| Mode | `supported` / `fallback` / `experimental`. | Read from the code path, not from a README claim. |

Rendered form:

```markdown
| Stage | What it does | Evidence | Mode |
|---|---|---|---|
| `ingest` | Persists the submitted payload and creates the job record. | `pkg/ingest.py` | supported |
| `enrich` | Looks up each item against the external catalog. | `pkg/enrich.py` | fallback |
| `emit` | Assembles the output document and writes it. | `pkg/emit.py` | supported |
<!-- src: pkg/ingest.py, pkg/enrich.py, pkg/emit.py -->
```

Rules:

- **One row per stage, every stage, no gaps.** A missing row reads as "this
  stage does not exist."
- **The Mode column is a factual reading**, not a rating. `fallback` means the
  code has a fallback path it can take; `experimental` means the code says so
  (a flag, a guard, a marker). If none of the three applies cleanly, the honest
  value is `supported` with a footnote, not a fourth invented value.
- If the repository has domain evidence, add a fifth column for domain
  significance and cite it with `why:`. If it does not, four columns is the
  complete, honest table - do not pad it.

---

## The worked end-to-end example (required)

**Every pipeline guide must contain exactly one worked example.** It is the
highest-trust artifact in the document because it is the only one a reader can
check by running it.

Requirements:

1. **A concrete, named input** that exists in the repository - a fixture, a
   sample file, a demo payload. Cite it. If no such input exists, use the
   smallest real input the tests construct, and say where it came from.
2. **Trace it through every stage in order**, naming what it looks like after
   each one. The reader should be able to point at the significance table and see
   the same stage names.
3. **Show the actual output**, or a faithful excerpt of it. **And when the
   traced environment takes a degraded fork (no credentials, no network),
   ALSO describe the success-mode output as a code reading** - what the
   artifact carries when the pipeline works, verified from the renderer or
   template, clearly marked as a reading rather than an observed run. A
   worked example whose only payoff is a degraded run teaches a reader what
   the product looks like when it fails, never when it works.
4. **Name the branch points it did not take** - the fallback that did not fire,
   the retry that was not needed. A worked example that only shows the happy path
   teaches a reader that the happy path is the only path.
5. **Cite every step.** The worked example is where an ungrounded guide's
   fabrication becomes most obvious, which is exactly why it is required.
6. **Land the derivation punchline and the human closure when the evidence
   carries them.** If the pipeline's defining property is visible in the
   trace (an output value that exists only because a stage derived it, never
   because anyone supplied it), say so in one pointed sentence - that is the
   sentence a reader quotes later. And end with who receives the artifact
   and what they do with it, per the ledger's own account of the audience -
   the trace should finish on a person, not a file write.

Give it its own `##` section, titled with the concrete input:
`## Worked example: demo_payload.json end-to-end`.

---

## Diagram budget for this archetype

**8-16+ diagrams**, the widest budget of any archetype - a pipeline has the most
distinct things worth drawing. The gold-standard reference reached ~26 for a
large, doc-rich pipeline; that is the ceiling, not the target.

Suggested allocation:

| Section | Type | Count |
|---|---|---|
| Overview | `flowchart LR` | 1 (whole pipeline) |
| What the input data is | `flowchart` | 1 per ingest path |
| Significance of each stage | `flowchart` | 1 (value accumulation) |
| Architecture | `flowchart` | 1-2 (context, process split) |
| Orchestration | `sequenceDiagram` | 1-2 (main run, retry loop) |
| Job lifecycle | `stateDiagram-v2` | 1 |
| Each enrichment stage | `sequenceDiagram` + `flowchart` | 1-2 per stage |
| Data model | `erDiagram` | 1, if models or migrations exist |
| Output | `flowchart` | 1 (assembly) |
| Execution modes | `flowchart` | 1 (mode resolution) |
| Domain concepts | `mindmap` | 1, only if the evidence ledger is `STRONG` |

**The ~25-node cap applies to every one of them.** A pipeline overview is the
diagram most likely to breach it - collapse to stage level and let the per-stage
diagrams carry the detail.

Types unlock from evidence, never from this table: no `stateDiagram-v2` without a
real state field, no `erDiagram` without models or migrations, no
`sequenceDiagram` without a genuine 2-hop chain, no `mindmap` without a ledger.
See `core/reference/diagram-cookbook.md` for the patterns and the label
discipline that keeps every node label oracle-clean.

---

## What makes this archetype fail

Observed failure modes, in order of how often they show up:

1. **Stage list without significance.** A guide that names six stages and says
   what each function calls has restated the code. The significance table and the
   `### Why the <stage> stage matters` sections are what make it a guide.
2. **No worked example.** The section a reader would have trusted most is the one
   most often skipped because it is the most work.
3. **Repeated bare sub-headings.** Five `### Overview` sections, five colliding
   anchors, four dead nav links.
4. **Prose in diagram labels.** Hard-fails the oracle, every time.
5. **Silent omission of the degradation story.** Execution modes, fallbacks, and
   stubs are the sections that decide whether a reader can trust a run. Omitting
   them makes the guide read cleaner and be worth less.
