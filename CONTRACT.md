# Fractal API — CONTRACT (binding for all slices)

Self-similar recursive APIs: every resource contains sub-APIs with the same
shape. Zoom in to go deeper, zoom out to go shallower, spend a depth budget
to control how much of the fractal one response expands, and cache by
(path, depth) so repeated zooms are cheap. Python stdlib only. No imports
from sibling repos. Toy deterministic data; honest limits everywhere.

## Core model (`fractalapi/core.py`, Slice A)

```python
@dataclass
class Node:
    id: str                 # slug segment, unique among siblings
    name: str
    kind: str               # e.g. "galaxy" | "system" | "planet" | ...
    value: float            # a scalar payload (population, mass, ...)
    attrs: dict             # small JSON-able attributes
    children: dict[str, "Node"]   # ordered by insertion
    version: int = 1        # bumped on mutation, for cache invalidation
```

- Paths are slash-joined ids: `""` or `"/"` is root, `"sol/earth"` etc.
  `normalise_path(path) -> str` strips leading/trailing slashes, rejects
  `..`, empty segments and backslashes with `ValueError`.
- `class FractalAPI:` wraps a root `Node`.
  - `resolve(path) -> Node` — raises `KeyError` with the missing segment.
  - `parent_path(path) -> str | None`
  - `represent(path="", depth=1, node_budget=None) -> dict` — the fractal
    representation (below).
  - `zoom_in(path, child_id, depth=1, node_budget=None) -> dict`
  - `zoom_out(path, depth=1, node_budget=None) -> dict` — parent
    representation; zooming out from root raises `ValueError`.
  - `flat(path="") -> dict` — flat-API baseline: node summary plus child
    summaries only (no grandchildren), same summary fields, no recursion.
  - `mutate(path, value=None, attrs=None) -> Node` — updates a node and
    bumps `version` on it and every ancestor (cache invalidation path).
  - `stats() -> dict` — node count, max depth, cache stats.

## Fractal representation (the self-similar shape)

Every node, at every depth, serialises to exactly this shape:

```json
{
  "id": "earth", "name": "Earth", "kind": "planet",
  "path": "sol/earth", "depth": 2, "value": 8.1,
  "attrs": {"...": "..."},
  "child_count": 3,
  "children": [ { "...same shape..." } ],
  "truncated": false,
  "links": {"self": "/api/sol/earth?depth=1",
            "zoom_out": "/api/sol?depth=1",
            "children": { "europe": "/api/sol/earth/europe?depth=1" }},
  "budget": {"depth_remaining": 0, "nodes_used": 7, "node_budget": null}
}
```

Rules:
- `depth` in the request is the **depth budget**: how many levels below the
  addressed node to expand. `depth=0` returns the node with
  `children: []` and `truncated: true` iff it has children.
- `node_budget` (optional, positive int) caps total nodes in the response;
  expansion is breadth-first so the cap truncates the deepest frontier
  first. Any node whose children were cut by either budget has
  `truncated: true` and `child_count` still reports the true count.
  Truncation is never silent.
- `budget` appears only on the top-level representation;
  `depth_remaining` is the requested depth, `nodes_used` counts every node
  serialised including the root of the response.
- Invalid budgets (negative depth, non-positive node_budget, non-int)
  raise `ValueError`. Depth above the tree height is allowed and simply
  expands everything.
- `links.zoom_out` is `null` at root. Child links preserve the requested
  depth so a client can keep zooming with the same budget.
- Representations must be JSON-serialisable and deterministic (children in
  insertion order).

## Fractal cache (`fractalapi/cache.py`, Slice A)

```python
class FractalCache:
    def __init__(self, capacity=128): ...
    def get(self, path, depth, node_budget, version) -> dict | None
    def put(self, path, depth, node_budget, version, representation) -> None
    def stats(self) -> dict   # hits, misses, hit_rate, size, capacity,
                              # hits_by_depth: {depth: hits}
```

- Key is `(path, depth, node_budget, version)` where version is the
  addressed node's version — a mutation anywhere in the subtree bumps
  ancestors, so stale entries become unreachable rather than wrong.
- LRU eviction at capacity. Returned representations are deep copies
  (callers cannot poison the cache).
- `FractalAPI.represent` uses the cache when constructed with
  `cache=FractalCache()` (default: cache enabled); `use_cache=False`
  bypasses. Cache stats surface in `FractalAPI.stats()`.

## Toy dataset (`fractalapi/data.py`, Slice A)

`build_universe(seed=42) -> Node`: deterministic nested world,
galaxy > system > planet > continent > country > city (6 levels below
root or similar), branching 2–4, values/attrs derived from the seed.
Same seed → identical tree (ids, values). Total nodes in the hundreds,
not millions — toy data, stated as such.

## HTTP server (`fractalapi/server.py`, Slice A)

Stdlib `http.server`-based, `make_server(api, host, port)` +
`serve(api, host, port)`:
- `GET /api/<path>?depth=N&node_budget=M` → fractal representation JSON
- `GET /flat/<path>` → flat representation JSON
- `GET /stats` → `api.stats()`
- Unknown path → 404 JSON `{"error": ...}`; bad budget → 400 JSON.
- No auth, localhost research example — stated in README/SPEC.

`fractalapi/__init__.py` re-exports `Node, FractalAPI, FractalCache,
build_universe, normalise_path`.

## Slice B — SPEC, benchmark, CLI

- `SPEC.md`: RFC-style (explicitly not an IETF document): fractal resource
  model, zoom protocol (in/out, link relations), depth + node budgets,
  truncation semantics, fractal caching + invalidation, flat-API
  comparison, security (budget exhaustion / expansion bombs, path
  traversal), honest limits.
- `bench/benchmark.py`: real benchmark against Slice A core. If the core
  is not importable, exit 2 with a clear message — **never fabricate
  results**. Measures, on the seeded universe:
  - requests + bytes to explore the whole tree / a subtree to depth D:
    fractal (one zoomed request) vs flat (one request per node);
  - bytes by depth budget 0..max;
  - cache hit rate by depth on a repeated-zoom workload (cold vs warm);
  - represent latency by depth (median of repeats).
  Writes `bench/results.json` with methodology + seed. Reproducible.
- `bin/fractal` CLI (executable, exit 0/2/1): `demo`, `bench`, `serve
  [--port N]`, `zoom <path> [--depth N]`. Demo prints a zoom in/out tour
  with budgets and truncation visible.
- Tests in `tests/test_bench_cli.py`: CLI demo/zoom exit codes and output
  markers, benchmark structure on a tiny tree (not full numbers).

## Slice C — web demo

- `index.html` at root redirects to `web/` (Pages entry).
- `web/index.html`, `web/style.css`, `web/fractal.js`: self-contained,
  zero external resources. Zooming fractal API demo: nested boxes/cards
  mirroring the representation shape, click a child to zoom in, zoom-out
  button/breadcrumb, depth-budget slider, node-budget control, truncated
  nodes visibly marked in words, request/byte counters comparing fractal
  vs flat exploration, cache hit/miss readout. Honest label: in-browser
  simulation mirroring the Python rules on embedded toy data.
- Loading state first; status in words not colour alone; keyboard support;
  `prefers-reduced-motion` respected; favicon (inline SVG data URI or
  `web/favicon.svg`) so no 404 console error.
- Tests in `tests/test_web.py`: files exist, no external URLs
  (http://, https://, //cdn), simulation label present, key element ids
  present.

## Shared rules

- Python 3.10 + 3.12, stdlib only, `python -m unittest discover -s tests`.
- Each slice touches only its files; tests in its own test file
  (A: `tests/test_core.py`, B: `tests/test_bench_cli.py`,
  C: `tests/test_web.py`).
- Real PRs/issues only; no backdating; never read/print/commit credentials.
- README + screenshots/GIF + real `bench/results.json` land at integration.
