# Diagram cookbook

Vetted Mermaid patterns for repository guides, plus the two rules that decide
*whether* a diagram gets drawn at all (the budget and the type-unlock rules) and
the one rule that decides whether it survives the oracle (label discipline).

Diagrams are the highest-leverage and highest-risk part of a guide. A correct
diagram compresses an hour of reading into ten seconds. A fabricated one plants
a wrong mental model that outlives the guide. Everything here exists to keep the
first outcome and eliminate the second.

Mermaid is vendored and version-pinned (11.16.0) into the rendered HTML, so
diagrams render offline, in CI, and on an airgapped machine. Only syntax valid
in that version is safe.

**Every path and symbol in the snippets below is a placeholder.** Substitute real
entries from `repo-map.json`. Copying a snippet verbatim will hard-fail the
oracle, which is the intended behavior.

---

## Budget: how many diagrams

| Archetype / size | Count | Types (unlock from evidence) |
|---|---|---|
| library, under 2k LOC | 2-4 | flowchart (public API surface); ER/class only if it has a data model |
| cli, under 3k LOC | 3-5 | command flowchart + one representative-command sequence; state only if modes exist |
| web-api, 3k-15k LOC | 6-10 | request-lifecycle sequence, ER (schema), component flowchart, per-resource state, +1 auth sequence |
| pipeline (flagship) | 8-16+ | overview flowchart + one sequence per stage + ER + job/execution stateDiagram + domain mindmap |
| monorepo | up to ~12 | `block-beta` package map + one drill-down per significant package |

Rules that override the table:

- **Floor 2.** Below two diagrams, a guide is a wall of prose.
- **Soft cap `6 + 2 x (pipeline stages)`.** A gold-standard doc-rich large
  pipeline reached ~26; that is a ceiling reached by a repository with a
  fourteen-document `docs/` tree, not a target to pad toward.
- **Each diagram must earn its place with a one-line "what this reveals."**
  Write that line directly under the diagram. If you cannot write it without
  restating the diagram, the diagram is decoration - cut it.
- **Every diagram carries a `<!-- src: ... -->` citation** naming the files its
  structure was read from.

---

## The ~25-node cap

**Hard per-diagram cap: about 25 nodes.** Past that, a Mermaid graph is both a
comprehension failure and a render risk (large graphs can fail to lay out at
all).

When a diagram wants more than ~25 nodes, do one of these - never just ship it:

1. **Collapse to module level.** Replace fifteen file nodes with three package
   nodes, and add a drill-down diagram for the one package that matters.
2. **Split by concern.** One diagram per stage, per resource, or per lifecycle
   phase, each under the cap.
3. **Cut the periphery.** Nodes that appear once, at the edge, with no branching,
   belong in prose.

Count nodes, not lines. A `subgraph` wrapper is not a node; the boxes inside it
are.

---

## Type-unlock rules

A diagram type is **unlocked by evidence**, not chosen for variety. Drawing a
type without its evidence is fabrication in picture form.

| Type | Unlocks only when | Evidence to look for in `repo-map.json` |
|---|---|---|
| `flowchart` | Always available - the floor type. | `files`, `modules`, `import_edges`, `packages` |
| `sequenceDiagram` | A call chain of **2 or more hops** actually exists. | chained `import_edges` with `resolution: resolved` (not in a pruned map: confirm each hop in the source files); entrypoint to handler to service |
| `erDiagram` | Real data models or migrations exist. | ORM model files, `migrations/` directory, schema DDL |
| `stateDiagram-v2` | A real state field or enum exists. | a status/state column, an enum class, a set of literal state strings |
| `mindmap` | A domain evidence ledger exists. | `README`, `docs/**`, ADRs - the `why:` corpus |
| `block-beta` | Multiple deployable/publishable units exist. | multiple `manifests[]` entries in distinct directories |

If the evidence is absent, the diagram does not get drawn. An inferred state
machine is a guess rendered as a specification, and readers do not treat pictures
as guesses.

---

## Label discipline (read before drawing anything)

**The oracle treats an entire bracketed or quoted node label as ONE claim.** It
does not sub-extract a path embedded inside prose. This single fact determines
how every label must be written.

**1. A label that IS a claim must be a bare path or a bare dotted symbol.**

```mermaid
flowchart TD
  A[pkg/module.py] --> B[pkg.other_module]
```

These are validated as **hard claims**. Unresolved means a build-breaking
failure. That is the point: diagram edges are exactly the "claims about
dependency structure" this tool exists to guard.

A flowchart node with no label displays its id, so a slashed or dotted id is the
same claim without the brackets: `pkg/module.py --> pkg.other_module` is checked
exactly like the snippet above. So is a one-token `|edge label|` and an
unbracketed `subgraph` title. An id that carries a label anywhere in the diagram
displays the label, and only the label is checked.

**2. A prose label mixing text with a path never resolves, and hard-fails.**

```mermaid
flowchart TD
  A["Loads pkg/module.py at startup"]
```

The extracted token is the whole string `Loads pkg/module.py at startup`, which
is not a file and not a symbol, so it fails. Keep explanatory text in the
surrounding Markdown, not in node labels.

A slash or a dot is what makes a label a claim, wherever it comes from. `CI/CD`,
`I/O`, `read/write layer` and `Node.js` are slashed or dotted labels and fail
unless they name something scanned: write `CI and CD`, `IO`, `read and write
layer`, `Node`. A line-break tag is the exception - `<br/>` inside a label is
read as a space - and so are the outer slashes of the `[/text/]` and `[\text\]`
shapes, which draw the shape and are not part of the text.

**3. A bare SINGLE WORD label is checked, but is only ever ADVISORY when
unresolved.**

```mermaid
flowchart TD
  R[Repository] --> S[Scanner]
```

A bare word is ambiguous between a concept label written for a human and a claim
that a module by that name exists, so an unresolved one draws a soft flag rather
than failing. Conceptual one-word labels are therefore safe. **Multi-word
conceptual labels are cleaner still**, because the extracted token is not
symbol-shaped at all and never enters the checked set:

```mermaid
flowchart TD
  R["Repository under scan"] --> S["Deterministic scanner"]
```

**4. Sequence-diagram message text in `(...)` and `[...]` is also scanned.**
Anything bracketed or quoted anywhere in the fence body is inspected - including
`subgraph` titles and `%%` comments. Keep tokens inside those either real or
plainly non-symbol-shaped.

**5. Two soft-allowlisted families are always safe to name.**

- `(external)` and its bare form `external` - the truncated-map edge sentinel.
- This tool's own artifact names: `repo-map.json`, `guide.md`, `guide.html`,
  `coverage-oracle.json`, `coverage-summary.json`.

They can never be in a scanned file set, so naming them draws at most an
advisory.

**6. Paths under a scanner-ignored directory** (`vendor`, `node_modules`,
`dist`, ...) draw an advisory rather than a failure - the scanner deliberately
never walked there.

**7. A slashed label naming a real directory passes** (`A[packages/db]`) when a
scanned file sits under it, so a monorepo can draw one node per package. A
directory never satisfies a citation, and a dependency name (`@acme/core`) is
not a directory: draw the package's directory instead.

**Summary of what breaks a build:** an unresolved citation (any shape), or an
unresolved **dotted or slashed** diagram label. Everything else in the diagram
channel is advisory.

---

## Pattern: flowchart

**When to use.** Structure and data flow: system overview, module dependency
graph, request path, decision logic. The default type, and the only one available
with nothing but a file tree.

**Minimal correct snippet.**

```mermaid
flowchart LR
  subgraph ingest["Input"]
    IN["Source document"]
  end
  E[pkg/entry.py] --> S[pkg/service.py]
  S --> R[pkg/repository.py]
  S -.-> X["External API (unresolved)"]
  IN --> E
```

**What to encode.** Solid arrows (`-->`) for **resolved, high-confidence** edges
only. Dashed arrows (`-.->`) for low-confidence ones. An edge you cannot trace in
`import_edges[]` is not drawn at all - it goes into the Known limitations
footnote.

A Go edge leads to a package directory, not a file, so draw it between package
directories: from the directory of `from_path` to `to_path`, each node labeled
with the directory path, and a package at the scan root labeled `.`. A directory label is
accepted for a diagram node (rule 7 above), never for a citation.

In a pruned map (`truncation_applied: true`) the edges are module pairs with no
confidence. Draw those pairs dashed, leave out `(external)` and pairs whose two
modules are the same, and say that confidence is not available. See
"`truncation_applied` and the conditional shapes" in
`core/reference/repo-map-schema.md`.

A package diagram is another source of arrows: `packages[].depends_on` is
parsed evidence, so its edges are solid. Label nodes with the manifest path, title
the diagram as declared dependencies, and never mix them with import edges in one
diagram - they answer different questions.

**Runtime flow.** Events, HTTP calls, queue messages and database writes are not
in `import_edges[]`. Draw them only in a diagram of their own, titled as runtime
flow, with thick labelled arrows:

```mermaid
flowchart LR
  A[pkg/client.py] ==>|HTTP POST /jobs| B[pkg/api.py]
  B ==>|writes jobs| T[("jobs table")]
```

- Draw an arrow only if you read both ends and they share a name: the route, the
  event, the queue or the table. Cite both files.
- For an outside system or a table, read the code at the repository's end and
  give the other end a multi-word label.
- If you found only one end, describe it in prose and tag it `[inferred]`.
- Never use a dashed arrow here: dashed means a low-confidence import.

A `sequenceDiagram` needs no special arrow, but the same rule about both ends
applies.

**Direction.** `LR` for pipelines and request paths; `TD` for hierarchies and
decision trees.

---

## Pattern: sequenceDiagram

**When to use.** A call chain of two or more hops over time: a request
lifecycle, one pipeline stage's interaction with its collaborators, an auth
handshake, a retry loop.

**Minimal correct snippet.**

```mermaid
sequenceDiagram
  participant C as Client
  participant A as pkg/api.py
  participant W as pkg/worker.py
  C->>A: submit job
  A->>W: enqueue
  W-->>A: status update
  A-->>C: job id
```

**What to encode.** Participants are the hard claims; use bare paths or dotted
symbols for the ones that are real modules, and a descriptive alias (`as Client`)
for actors outside the repository. The oracle checks what a reader sees: the alias
text of `participant A as pkg/api.py`, the name of a bare `participant pkg/api.py`,
and any undeclared name a message uses (Mermaid creates that participant on first
use). A path or dotted alias that does not resolve fails the build; a one-word
alias such as `Client` draws an advisory, and a multi-word alias such as
`HTTP client` is never checked. Message text is scanned - `submit job` is
multi-word prose and never enters the checked set, whereas `enqueue(payload)`
would contribute the bare word `payload` as an advisory-only token.

**Use `-->>` for returns** and `->>` for calls, so a reader can see the shape of
the round trip.

---

## Pattern: erDiagram

**When to use.** Only when real models or migrations exist. The data model is
often the fastest route into an unfamiliar domain, so when it is available it is
worth spending a diagram on.

**Minimal correct snippet.**

```mermaid
erDiagram
  JOB ||--o{ RESULT : produces
  JOB {
    string id
    string status
  }
  RESULT {
    string job_id
    string payload
  }
```

**What to encode.** Entity names in an `erDiagram` are Mermaid identifiers, not
bracketed labels, so they are not extracted as claims - but that is not a licence
to invent them. Every entity and field must be read from a model file or a
migration, and the diagram must be cited to it. Cardinality (`||--o{`) must come
from a declared relationship, not from a guess about the domain.

---

## Pattern: stateDiagram-v2

**When to use.** Only when a real state field or enum exists: a job status
column, a connection lifecycle, a mode enum. Use `stateDiagram-v2`, not the
legacy `stateDiagram`.

**Minimal correct snippet.**

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running
  running --> completed
  running --> failed
  failed --> queued : retry
  completed --> [*]
```

**What to encode.** States come from the enum or the literal set found in code.
Transitions come from code that actually performs them. A transition you cannot
find a writer for does not go in the diagram - it goes in prose, tagged
`[inferred]`. If the code allows a transition the domain forbids, say so; that
gap is one of the most useful things a guide can surface.

---

## Pattern: mindmap

**When to use.** Domain concept maps, and only when an evidence ledger backs
them. A mindmap is the one diagram type that is explicitly *interpretation*, so
it belongs next to the domain "why" callouts and must be cited with `why:`
entries, not `src:`.

**Minimal correct snippet.**

```mermaid
mindmap
  root((Domain))
    Ingestion
      Validation
      Persistence
    Enrichment
      External lookup
      Fallback data
    Delivery
      Report assembly
```

**What to encode.** Concepts, not files. Keep every node multi-word or plainly
conceptual so nothing in it reads as a structural claim. If the evidence ledger
is `NONE`, do not draw a mindmap - draw nothing and say the guide is
technical-only.

---

## Pattern: block-beta

**When to use.** Monorepo package maps and deployment topologies - the "what are
the pieces and how are they grouped" view, where a flowchart's arrows would
imply call relationships that were never verified.

**Minimal correct snippet.**

```mermaid
block-beta
  columns 3
  api["api service"] worker["worker service"] web["web client"]
  space:3
  shared["shared library"]:3
```

**What to encode.** One block per unit that has its own manifest. Grouping only -
`block-beta` deliberately draws no arrows, which makes it the honest choice when
inter-package edges are unknown. They are known for Python, from resolved
imports; for Cargo, from `packages[]`; and for TypeScript and JavaScript when `tool_versions`
has `tree_sitter`, from relative imports, package names and `tsconfig` path aliases
that the map shows as `resolved`, dashed when their confidence is `low`. Add a
drill-down flowchart for each significant package rather than trying to express
depth here.

---

## Checklist before shipping a diagram

1. Does it earn its place, in one line, without restating itself?
2. Is its type unlocked by real evidence?
3. Is it under ~25 nodes?
4. Is every claim-bearing label a bare path or bare dotted symbol from
   `repo-map.json`?
5. Is every conceptual label multi-word, or at least a bare single word?
6. Are low-confidence edges dashed, runtime arrows thick and in their own diagram,
   and untraceable ones absent entirely?
7. Does it carry a `<!-- src: ... -->` citation on its own line?
