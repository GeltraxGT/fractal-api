# Fractal API

Self-similar recursive APIs: every resource contains sub-APIs with the same
shape. Zoom in to go deeper, zoom out to go shallower, spend a **depth
budget** to control how much of the fractal one response expands, cap it
further with a **node budget**, and cache by `(path, depth, node_budget,
version)` so repeated zooms are cheap.

Crazy slate 4 · research example · Python stdlib only · MIT

**Live demo:** https://geltraxgt.github.io/fractal-api/ — zooming demo
(honestly labelled in-browser simulation on embedded toy data).
**Spec:** [SPEC.md](SPEC.md) (RFC-style, explicitly not an IETF document).

![Demo](docs/screenshots/demo.png)
![Zooming in and out](docs/screenshots/zoom.gif)

## The idea

A flat API makes you walk: one request per node, child summaries only.
A fractal API returns the same shape at every level — a node, its children,
their children — as deep as your budget allows:

```json
{
  "id": "earth", "name": "Earth", "kind": "planet",
  "path": "sol/earth", "depth": 2, "value": 8.1,
  "attrs": {}, "child_count": 3,
  "children": [ { "...exactly the same shape..." } ],
  "truncated": false,
  "links": {"self": "/api/sol/earth?depth=1",
            "zoom_out": "/api/sol?depth=1",
            "children": {"europe": "/api/sol/earth/europe?depth=1"}},
  "budget": {"depth_remaining": 1, "nodes_used": 7, "node_budget": null}
}
```

Rules that keep it honest:

- **Truncation is never silent.** Any node whose children were cut by the
  depth or node budget carries `truncated: true`, and `child_count` always
  reports the true count.
- **Node budget truncates breadth-first** — the deepest frontier is cut
  first, so a capped response is still a coherent shallow view.
- **Cache invalidation by version.** Mutating a node bumps its version and
  every ancestor's, so cached representations rooted above the change
  become unreachable rather than wrong. Cached copies are deep copies;
  callers cannot poison the cache.

## Quickstart

```bash
git clone https://github.com/GeltraxGT/fractal-api.git
cd fractal-api
./bin/fractal demo          # zoom in/out tour with budgets + truncation
./bin/fractal bench         # fractal vs flat benchmark -> bench/results.json
./bin/fractal zoom renpel-galaxy --depth 1
./bin/fractal serve --port 8765   # GET /api/<path>?depth=N, /flat/<path>, /stats
python3 -m unittest discover -s tests -v
```

```python
from fractalapi import FractalAPI, build_universe

api = FractalAPI(build_universe(seed=42))   # deterministic toy universe
rep = api.represent("", depth=2)            # root, expanded 2 levels
print(rep["name"], rep["budget"])           # Universe {... 'nodes_used': 7}
child = api.zoom_in("", rep["children"][0]["id"], depth=1)
print(child["path"], child["links"]["zoom_out"])
print(api.flat("")["child_count"], api.stats())
```

## Benchmark (real run, `bench/results.json`, seed 42)

Seeded toy universe: 343 nodes, max depth 6, branching 2–4. Bytes are
compact-JSON lengths; both strategies measured the same way. Reproduce:
`./bin/fractal bench`.

| exploration | fractal | flat (1 req/node) |
|---|---|---|
| whole tree | **1 request, 197,488 B** | 343 requests, 270,689 B |
| subtree `renpel-galaxy` to depth 3 | **1 request, 16,706 B** | 27 requests, 30,066 B |

Bytes by depth budget from root: depth 0 = 392 B (1 node), 1 = 1,233 B
(3), 2 = 3,480 B (7), 3 = 11,006 B (19), 4 = 33,351 B (55),
5 = 90,547 B (127), 6 = 197,488 B (343, nothing truncated). The budget
is the point: you pay for exactly the zoom level you asked for.

Cache, repeated-zoom tour (24 sampled paths, there and back, per depth):
cold pass 50% hits (the return leg already hits), warm pass **100% hits at
every depth 0–6**. Represent+JSON latency median: 0.04 ms at depth 0 to
5.3 ms at depth 6 (local, machine-dependent).

Honest reading: the request-count win is definitional against a
one-request-per-node baseline — a client content with child summaries
would make fewer flat requests. The byte win (1.37× whole tree, 1.80×
subtree) is real but modest, because every fractal node still carries its
full shape and links; what the fractal buys is *one coherent, budgeted
view* instead of 343 round trips to assemble one. Warm-cache perfection is
a synthetic tour, not real traffic.

## Honest limits

- Toy seeded tree (hundreds of nodes); no production scale, concurrency or
  network measurement. Latency numbers are local and indicative.
- The HTTP server is a localhost research example: no auth, no TLS.
  Depth/node budgets are the expansion-bomb defence; a deployment still
  needs rate limiting and budget ceilings (see SPEC security section).
- One tree, one process, in-memory. No persistence, no multi-writer
  versioning beyond ancestor version bumps.
- The web demo is a labelled in-browser simulation mirroring the Python
  rules on embedded toy data; no server is contacted.

## Layout

- `fractalapi/` — core model, fractal cache, seeded dataset, HTTP server
- `SPEC.md` — fractal resource model, zoom protocol, budgets, caching
- `bench/benchmark.py` — fractal vs flat, bytes/cache/latency by depth
- `bin/fractal` — `demo|bench|serve|zoom` CLI (exit 0/2/1)
- `web/` — zooming demo (zero external resources)
- `tests/` — 51 tests (2 missing-core-path skips, moot with core present)

## Future work

Cursor-based frontier continuation for truncated nodes, per-kind
representation variants, ETag/conditional zoom, streaming expansion,
second implementation against SPEC.md.
