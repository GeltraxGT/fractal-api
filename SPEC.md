# Fractal API Specification

```
Research example                                          Fractal API
Category: Informational (project-local)                   December 2026
```

## Status of this document

This is an RFC-style specification written for the Fractal API research
example in this repository. **It is explicitly not an IETF document.** It has
no RFC number, has not been reviewed by the IETF, and makes no claim to be an
Internet standard. The RFC-like layout (abstract, numbered sections,
requirement keywords) is borrowed purely because it is a clear way to write
down a protocol-shaped idea.

The key words **MUST**, **MUST NOT**, **SHOULD**, and **MAY** in this document
describe what this project's implementation does or what a compatible
implementation of *this* design would need to do. They carry no standards
authority.

This is a toy, deterministic, in-memory example with a few hundred nodes.
Section 11 lists the honest limits; read it before believing anything else.

## Abstract

A fractal API is a self-similar recursive API: every resource contains
sub-resources with exactly the same shape as itself. A client addresses a node
by path, *zooms in* to a child or *zooms out* to the parent, and spends a
**depth budget** (how many levels below the addressed node one response
expands) and optionally a **node budget** (the maximum number of nodes one
response contains). Truncation caused by either budget is always marked,
never silent. Representations are cached by `(path, depth, node_budget,
version)`, so repeated zooms are cheap, and a mutation anywhere in a subtree
invalidates cached ancestors by bumping their versions.

## 1. Introduction

Conventional ("flat") APIs return one resource plus summaries of its immediate
children. Exploring a tree of depth *D* then costs one request per node, and
the client must stitch the tree back together itself.

A fractal API instead lets the client ask for a whole subtree in one response,
with the same representation shape at every level, and to control the size of
that response with explicit budgets. The trade is equally explicit: one
response can be large, a client can over-fetch levels it does not need, and
the server needs hard budget caps or a single request becomes an expansion
bomb (Section 10.1).

This specification defines:

- the fractal resource model (Section 2) and representation (Section 3);
- the zoom protocol and its link relations (Section 4);
- depth and node budgets (Section 5) and truncation semantics (Section 6);
- fractal caching and version invalidation (Section 7);
- a comparison with the flat baseline (Section 8);
- the HTTP binding used by the example server (Section 9);
- security considerations (Section 10) and honest limits (Section 11).

## 2. Fractal resource model

### 2.1 Nodes

The data is a single rooted tree of **nodes**. Each node has:

| Field      | Meaning                                                        |
|------------|----------------------------------------------------------------|
| `id`       | Slug segment, unique among its siblings.                       |
| `name`     | Human-readable display name.                                   |
| `kind`     | Node type, e.g. `galaxy`, `system`, `planet`, `city`.         |
| `value`    | A scalar payload (population, mass, …).                        |
| `attrs`    | A small dictionary of JSON-serialisable attributes.            |
| `children` | Ordered child nodes, keyed by `id`, in insertion order.        |
| `version`  | Integer, starting at 1, bumped on mutation (Section 7.2).      |

The shape is self-similar: a child node has the same fields as its parent,
including its own `children`. There is no special "leaf type" and no special
"collection type"; a leaf is simply a node whose `children` is empty.

### 2.2 Paths

A node is addressed by its **path**: the slash-joined `id`s from the root,
for example `sol/earth/europe`. The empty path `""` (also written `/`)
addresses the root.

Path normalisation strips leading and trailing slashes and MUST reject, with
an error rather than a guess:

- `..` segments (path traversal, Section 10.2);
- empty segments (for example `sol//earth`);
- backslashes.

Resolving a path whose segment does not exist is an error that names the
missing segment. It MUST NOT silently resolve to the nearest existing
ancestor: a client that asked for `sol/mars2` needs to know it got nothing,
not a plausible-looking substitute.

### 2.3 The toy dataset

The example dataset is a deterministic seeded universe
(galaxy > system > planet > continent > country > city, branching factor
2–4, hundreds of nodes in total). The same seed produces the identical tree.
It is toy data for exercising the protocol, not a model of anything real, and
its size is chosen so benchmarks run instantly — which also means benchmark
numbers say nothing about behaviour at production scale (Section 11).

## 3. Representation

Every node, at every depth, serialises to exactly this shape:

```json
{
  "id": "earth",
  "name": "Earth",
  "kind": "planet",
  "path": "sol/earth",
  "depth": 2,
  "value": 8.1,
  "attrs": {"...": "..."},
  "child_count": 3,
  "children": [ {"...": "same shape, recursively"} ],
  "truncated": false,
  "links": {
    "self": "/api/sol/earth?depth=1",
    "zoom_out": "/api/sol?depth=1",
    "children": {"europe": "/api/sol/earth/europe?depth=1"}
  },
  "budget": {"depth_remaining": 0, "nodes_used": 7, "node_budget": null}
}
```

Field rules:

- `path` is the node's full path from the root, not relative to the addressed
  node, so any node in a response can be addressed directly in a follow-up
  request.
- `depth` is the node's absolute depth in the tree (root is 0), **not** the
  remaining budget. The requested budget is reported separately (below).
- `child_count` is always the true number of children, even when `children`
  was truncated by a budget. This is what makes truncation recoverable: the
  client can see how much it did not get.
- `children` contains child representations in insertion order, expanded as
  far as the budgets allow (Sections 5–6). It is `[]` for a leaf, and also
  for a non-leaf whose expansion was cut — the two cases are distinguished by
  `truncated` and `child_count`, never by guessing.
- `truncated` is `true` if and only if this node has children that were not
  included because of a budget. Truncation is never silent (Section 6).
- `links` carries the zoom relations of Section 4.2.
- `budget` appears **only** on the top-level representation of a response,
  never on nested children. `depth_remaining` echoes the requested depth
  budget, `nodes_used` counts every node serialised in the response including
  the addressed node, and `node_budget` echoes the requested node cap or
  `null` if none was given.

Representations MUST be JSON-serialisable and deterministic: the same request
against the same tree version produces the same document, byte for byte after
canonical JSON encoding.

## 4. Zoom protocol

### 4.1 Operations

Three operations move around the fractal:

- **Represent** `represent(path, depth, node_budget)`: the representation of
  the node at `path`, expanded to the given budgets. This is the primitive
  the other two are defined in terms of.
- **Zoom in** `zoom_in(path, child_id, depth, node_budget)`: represent the
  child `child_id` of the node at `path`. Zooming in to a child that does
  not exist is an error naming the missing segment, exactly like resolving a
  bad path.
- **Zoom out** `zoom_out(path, depth, node_budget)`: represent the parent of
  the node at `path`. Zooming out from the root is an error — there is
  nowhere to zoom out to, and returning the root again would hide a client
  bug.

Zooming does not change the shape of the response, only which node is at the
top. That is the whole point of the design: client rendering code written for
one level works at every level.

### 4.2 Link relations

Each representation carries three link relations under `links`:

| Relation   | Target                                                                 |
|------------|------------------------------------------------------------------------|
| `self`     | The addressed node, with the requested depth budget preserved.         |
| `zoom_out` | The parent node, depth budget preserved; `null` at the root.           |
| `children` | A map from child `id` to that child's link, depth budget preserved.    |

Notes:

- These are project-local relation names. `self` coincides with a registered
  IANA link relation; `zoom_out` and the `children` map do not, and no
  registration is claimed or requested (Section 12).
- Child links preserve the requested depth budget so a client can keep
  zooming with the same budget without re-deciding it at every level. A
  client MAY of course request a different budget on the next zoom.
- `children` links are present for all true children, including children
  whose representations were truncated out of `children` by a budget — the
  link is the recovery path for truncation (Section 6).
- Links are paths in the HTTP binding (Section 9). In-process, the same
  operations are plain method calls; the links still describe where a client
  *would* go.

## 5. Budgets

Two independent budgets bound every response. Both are spent by the client
asking, and enforced by the server answering.

### 5.1 Depth budget

The `depth` parameter is a **depth budget**: how many levels *below* the
addressed node the response expands.

- `depth=0` returns the addressed node alone: `children: []`, and
  `truncated: true` if and only if it has children.
- `depth=1` additionally expands its children (each with `children: []` and
  their own `truncated` flags), and so on.
- A depth above the remaining tree height is allowed and simply expands
  everything below the addressed node. It is not an error — but see
  Section 10.1: a production server SHOULD cap it anyway.
- A negative or non-integer depth is an error. Budgets are never silently
  clamped to a different value than the client asked for; if a server imposes
  its own cap, it MUST say so in an error or in the response, not quietly
  return less.

### 5.2 Node budget

The optional `node_budget` is a positive integer capping the **total** number
of nodes in the response, including the addressed node. It bounds response
size directly, where the depth budget only bounds it indirectly (a wide tree
at depth 3 can be far larger than a narrow tree at depth 6).

- Expansion under a node budget is **breadth-first**: shallower nodes are
  included before deeper ones, so the cap truncates the deepest frontier
  first and the response is always a connected, top-down prefix of the
  subtree rather than an arbitrary slice.
- `budget.nodes_used` in the response reports how many nodes were actually
  serialised, so the client can see what it spent.
- A non-positive or non-integer node budget is an error, for the same reason
  as in Section 5.1: no silent clamping.

### 5.3 How the budgets interact

Both budgets apply at once; whichever runs out first stops expansion at that
frontier. A node cut by *either* budget has `truncated: true` and a true
`child_count`. The depth budget is the client's statement of interest ("I care
about three levels down"); the node budget is its statement of capacity ("I
can handle at most 200 nodes"). A well-behaved client sends both.

## 6. Truncation semantics

Truncation is a normal, expected outcome of budgeting — not an error — and it
follows three rules:

1. **Never silent.** Any node whose children were cut by either budget has
   `truncated: true`. A node with `truncated: false` and `children: []` is a
   genuine leaf; a node with `truncated: true` is a frontier the client chose
   not to cross yet.
2. **Always quantified.** `child_count` reports the true number of children
   regardless of truncation, so the client knows the size of what it skipped
   and can decide whether zooming in is worth it.
3. **Always recoverable.** The `links.children` map includes links for
   truncated-away children. Zooming in to a truncated node (or directly to
   one of its children) with a fresh budget returns the missing levels; no
   information is destroyed by truncating, only deferred.

A client MUST NOT treat a truncated node as a leaf, and MUST NOT present
`children` as complete when `truncated` is `true`. User interfaces built on
this protocol should mark truncated nodes in words (for example
"3 children not shown — zoom in"), not by colour alone.

## 7. Fractal caching and invalidation

### 7.1 Cache key

Representations are cached in-process, keyed by the full identity of the
request:

```
(path, depth, node_budget, version)
```

where `version` is the addressed node's current version. The same path at a
different depth budget is a different representation and a different cache
entry; likewise for node budget. This is the "fractal" part of the cache:
every zoom level of every node is independently cacheable, and a repeated
zoom — the common case in an exploratory UI that zooms in, out, and back in —
is served without re-walking the subtree.

The cache is capacity-bounded with least-recently-used eviction. Returned
representations are deep copies: a caller mutating a representation it
received MUST NOT poison the cached entry for the next caller.

Cache statistics (hits, misses, hit rate, size, capacity, and hits broken
down by depth budget) are exposed so the benefit is measurable rather than
asserted; the benchmark in `bench/` reports hit rate by depth on a defined
repeated-zoom workload.

### 7.2 Version invalidation

Mutating a node (changing its `value` or `attrs`) bumps the `version` of that
node **and of every ancestor up to the root**. Because the cache key includes
the addressed node's version, a mutation anywhere in a subtree makes every
cached representation that contains the mutated node unreachable: the next
request computes a fresh representation under the new version key, and the
stale entry is left to age out through LRU eviction rather than being
explicitly deleted.

This trades a small amount of cache space (dead entries until eviction) for a
simple correctness argument: a cached representation is served only if no node
in its subtree has mutated since it was computed. There is no TTL and no
stale-read window in this design.

### 7.3 Scope of the cache

This cache is in-process and per-API-instance. It is not an HTTP cache: the
example server sets no `ETag`, `Cache-Control`, or other HTTP caching headers,
and shared/proxy caching is out of scope. A production design would need to
decide how version keys map to HTTP validators; this example deliberately does
not pretend to have solved that.

## 8. Comparison with a flat API

The flat baseline returns, for one node, that node's summary plus summaries of
its immediate children — no grandchildren, no recursion, same summary fields.

| Aspect              | Fractal (this spec)                     | Flat baseline                          |
|---------------------|-----------------------------------------|----------------------------------------|
| Requests to explore a subtree to depth *D* | 1 (one zoomed request) | One per node explored |
| Bytes for full exploration | One document; no repeated summaries | Each node serialised once as a child summary and again as the addressed node, plus per-request overhead |
| Response size control | Depth + node budgets, truncation marked | Fixed: one level, however wide |
| Client stitching    | None; tree arrives nested               | Client reassembles the tree by path    |
| Over-fetch risk     | Real: a large depth budget pulls levels the client may never look at | Minimal: only what was asked for, one level at a time |
| Server cost per request | One subtree walk (cacheable by zoom level) | One node lookup |
| Failure granularity | One big response succeeds or fails      | Per-node; partial exploration is natural |
| Pagination / filtering | Not defined here                     | Natural fit per level                  |

Neither is universally better. Fractal wins when the client genuinely wants a
subtree — exploratory UIs, tree visualisations, "show me everything under
here" — and when round trips are expensive relative to bytes. Flat wins when
the client wants one level, when branching is huge and only a few children
matter, or when per-level pagination, filtering, and authorisation are the
real requirements. The benchmark in `bench/benchmark.py` measures requests
and bytes for both strategies on the seeded toy tree; its methodology
(including exactly what counts as a flat request) is recorded in
`bench/results.json` alongside the numbers, and the numbers are only as
meaningful as that methodology.

## 9. HTTP binding

The example server is a stdlib `http.server` program, bound for localhost
research use:

| Request                                   | Response                                   |
|-------------------------------------------|--------------------------------------------|
| `GET /api/<path>?depth=N&node_budget=M`   | Fractal representation JSON (Section 3)    |
| `GET /flat/<path>`                        | Flat representation JSON (Section 8)       |
| `GET /stats`                              | Node count, max depth, cache statistics    |
| Unknown path                              | `404` with JSON body `{"error": ...}`      |
| Invalid budget                            | `400` with JSON body `{"error": ...}`      |

There is no authentication, no TLS, and no mutation endpoint over HTTP. It is
a localhost research example and MUST NOT be exposed to a network as-is
(Section 10.3).

## 10. Security considerations

### 10.1 Budget exhaustion and expansion bombs

The defining risk of a fractal API is that one small request expands into an
enormous response: a depth budget of 100 over a wide tree, or a node budget
of 10⁹, is a request for the server to serialise its entire dataset — an
**expansion bomb**. Repeated deep zooms at many paths also churn the cache,
evicting useful entries (a cache-thrashing denial of service against other
clients' hit rates).

Mitigations a real deployment MUST apply, and which this toy example
deliberately does **not** (its tree has hundreds of nodes, so the bomb is a
firecracker):

- server-side caps on depth budget, node budget, and serialised response
  bytes, enforced regardless of what the client asks for, with the cap
  reported rather than silently applied (Section 5.1);
- rate limiting and concurrency limits per client, since even capped
  responses are more expensive than flat ones;
- authentication and per-node authorisation *before* expansion, so a budget
  cannot be spent exploring subtrees the client may not see — note that
  `child_count` and child links themselves leak structure, and a deployment
  with hidden nodes must decide what truncated/hidden nodes reveal;
- cache capacity and admission policy sized so one client's zoom pattern
  cannot evict everyone else's working set.

### 10.2 Path traversal

Paths are client-supplied and name nodes in a tree; the traversal risk is a
path escaping the addressed subtree or the tree entirely. Normalisation
(Section 2.2) rejects `..` segments, empty segments, and backslashes before
resolution, and resolution only ever walks child maps by exact `id` — a path
can name a node or fail, it cannot name anything outside the tree. An HTTP
layer in front of this MUST additionally be careful with percent-decoding
order (decode once, then normalise; never normalise then decode, which would
let `%2e%2e%2f` slip past the `..` check) and with duplicate slashes
introduced by proxies.

### 10.3 Other considerations

- **No auth in the example.** The HTTP server has no authentication or TLS
  and binds for localhost research use. Exposing it beyond localhost without
  adding both would publish the whole tree to anyone who can reach the port.
- **Cache poisoning.** Cached representations are deep-copied on the way out
  (Section 7.1), so a caller mutating a returned document cannot corrupt what
  the next caller receives. In a multi-tenant deployment, cache keys would
  additionally need a tenant/authorisation component; this single-tenant
  example's key does not have one.
- **Mutation surface.** Mutation exists only as an in-process API call; there
  is no HTTP mutation endpoint, so the network surface is read-only. Adding
  one would require authentication, authorisation, and the version-bump
  discipline of Section 7.2 on every write path, without exception — a write
  that forgets to bump ancestors serves stale cache entries indefinitely.
- **Information disclosure via statistics.** `/stats` reveals tree size and
  cache behaviour. Harmless for toy data; a real deployment should treat it
  as an operational endpoint, not a public one.

## 11. Honest limits

- **Toy data, toy scale.** Hundreds of deterministic seeded nodes, branching
  2–4, six-ish levels. Nothing here has been measured at production scale,
  with real branching distributions, or under concurrent load.
- **In-memory, single process.** No persistence, no replication, no
  cross-process cache coherence. Version invalidation (Section 7.2) is exact
  only because there is one process and one tree.
- **No pagination, filtering, field selection, or sorting.** A node with
  10,000 children returns all of them or truncates by budget; there is no
  cursor. For wide nodes a flat API with pagination is simply better
  (Section 8).
- **No server-side budget caps in the example.** Depth above the tree height
  expands everything, by design, for a toy tree. Section 10.1 lists what a
  real deployment must add; until it does, this is a localhost research
  example, not a service.
- **No HTTP caching semantics.** No validators, no conditional requests
  (Section 7.3).
- **Benchmarks are synthetic.** Requests/bytes comparisons depend on the
  stated flat-exploration definition; latency is local, single-machine, and
  dominated by toy-tree size. The methodology travels with the numbers in
  `bench/results.json`; quote them together or not at all.
- **The web demo is a simulation.** The browser demo mirrors these rules on
  embedded toy data in JavaScript; it is labelled as such and is not evidence
  about the Python implementation's behaviour.

## 12. IANA / standards considerations

None. This document requests no IANA action, registers no link relations, no
media types, and no URI schemes, and — as stated in the status section — is
not an IETF document and has no standing in any standards process. The
`zoom_out` relation name is local to this project; if a real fractal API were
ever standardised, that work would start from requirements and interoperable
implementations, not from this file.
