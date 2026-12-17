# Archetype: web-api

The reference outline for a repository whose center of gravity is a
**request/response service**: HTTP or RPC endpoints, a routing layer, handlers,
a persistence layer, and usually an authentication story.

Lighter than `core/reference/archetype-pipeline.md`, which remains the reference
for the structural rules, the significance-table discipline, and the worked
example. Read that file first; this one only states what differs.

---

## When this archetype applies

- An entrypoint of kind `server` in `repo-map.json`.
- A web framework in `manifests[].declared_dependencies` (FastAPI, Flask,
  Django, Express, Rails, Spring, Gin, Axum, ...). A pruned map drops that field:
  read the files at `manifests[].path` instead. See "`truncation_applied` and the
  conditional shapes" in `core/reference/repo-map-schema.md`.
- A `routes/`, `handlers/`, `controllers/`, `endpoints/`, or `api/` directory.
- Middleware, request/response schema, or serializer modules.

If the service also runs staged batch work behind a queue, cover the endpoints
here and the batch side with the pipeline archetype.

---

## Structural rules

Identical to the pipeline archetype, and non-negotiable:

1. Start at `##`; never write a `# ` heading (the H1 comes from `--title`).
2. Only `##` and `###` reach the sticky nav; never hang a navigable section off
   `####`.
3. Section titles must be unique document-wide. A web-api guide repeats
   sub-headings per resource, so qualify every one: `### Orders resource schema`,
   not a second bare `### Schema`.
4. Confidence tags on every structural claim; citations on their own line.

---

## The outline

```markdown
## Overview                              (ANCHOR)
## Request lifecycle                     (MIDDLE)
## Endpoint map                          (MIDDLE)
## Authentication and authorization      (MIDDLE)
## Data model                            (MIDDLE)
## <Resource> resource                   (MIDDLE - one per significant resource)
## Error handling and status codes       (MIDDLE)
## Architecture                          (ANCHOR)
## Module graph                          (ANCHOR)
## Configuration                         (MIDDLE)
## Stubs, fallbacks, and experimental code (ANCHOR)
## Run locally                           (ANCHOR)
## Known limitations                     (ANCHOR)
## Trust contract                        (ANCHOR)
## Understanding checklist               (ANCHOR)
```

**Overview (ANCHOR).** What the service is for, who calls it, what it owns.
State the Gate B evidence signal and the scan coverage. One component
`flowchart`.

**Request lifecycle (MIDDLE).** The single most valuable section: one request
from the wire to the response, through every middleware, guard, handler,
service, and repository hop. A `sequenceDiagram` earns its place here more than
anywhere else in the guide.

**Endpoint map (MIDDLE).** A table, not prose: method / path / handler / auth
required / what it does. Read from the router registration, cited to it. This
table is the web-api equivalent of the pipeline's significance table - it is the
structure a reader actually comes for.

| Column | Rule |
|---|---|
| Method + path | Exactly as registered in code. |
| Handler | A real file or dotted module; it resolves or it does not ship. |
| Auth | The guard/decorator actually applied, not the one the README implies. |
| What it does | One mechanical sentence. |

**Authentication and authorization (MIDDLE).** Only when a real auth path
exists. Separate the two: who you are versus what you may do. A `sequenceDiagram`
of the token/session flow. Never assert a security property - describe the
mechanism and tag anything unverified `[inferred]` or `[unverifiable]`.

**Data model (MIDDLE).** An `erDiagram`, unlocked only by real models or
migrations. Include the migration story if one exists.

**Per-resource sections (MIDDLE).** One `##` per significant resource, with
`### <Resource> schema`, `### <Resource> state`, and `### <Resource> endpoints`
sub-sections as the evidence supports. A per-resource `stateDiagram-v2` only when
that resource has a real status field.

**Error handling and status codes (MIDDLE).** How failures become responses, and
which ones are handled versus which propagate. Readers integrating against the
service need this and rarely find it.

**Run locally (ANCHOR).** Clone to a served request: install, migrate, seed, run,
and one working example call. Cited to manifests, scripts, and compose/CI files.

The remaining anchors behave exactly as in the pipeline archetype.

---

## Worked example

Still required, adapted: **one concrete request traced end to end** - a real
path with a real payload shape, through middleware, handler, persistence, and
back out as a response body. Name the branches not taken (the auth failure, the
validation rejection). Cite every hop.

---

## Diagram budget for this archetype

**6-10 diagrams** for a 3k-15k LOC service.

| Section | Type | Count |
|---|---|---|
| Overview / Architecture | `flowchart` | 1-2 (component map, deployment) |
| Request lifecycle | `sequenceDiagram` | 1 |
| Authentication | `sequenceDiagram` | 1, if auth exists |
| Data model | `erDiagram` | 1, if models or migrations exist |
| Per-resource state | `stateDiagram-v2` | 1 per resource with a real status field |
| Module graph | `flowchart` | 1 |
| Error handling | `flowchart` | 1, optional |

Types unlock from evidence only. The ~25-node cap applies to each; an endpoint
map with forty routes belongs in the table, not in a diagram. See
`core/reference/diagram-cookbook.md`.
