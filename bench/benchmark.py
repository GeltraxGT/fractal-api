#!/usr/bin/env python3
"""Real benchmark for the Fractal API core (Slice A) — never fabricated.

Measures, on the seeded toy universe (or an injected tree, for tests):

* requests + bytes to explore the whole tree and a subtree to depth D:
  fractal (one zoomed ``represent`` request) vs flat (one ``flat`` request
  per explored node);
* response bytes by depth budget 0..max_depth;
* cache hit rate by depth budget on a repeated-zoom workload, cold vs warm;
* ``represent`` + JSON-encode latency by depth budget (median of repeats).

Writes ``bench/results.json`` with the methodology and seed alongside the
numbers. Bytes/requests are deterministic for a given seed; latency is
machine-dependent and labelled as such.

If the ``fractalapi`` core is not importable this exits 2 with a clear
message and writes nothing. It never invents results.

Usage:
    python3 bench/benchmark.py [--seed N] [--output PATH]
                               [--latency-repeats N] [--sample-size N]
                               [--subtree-depth N]

Exit codes: 0 success, 2 core not importable / bad arguments,
1 benchmark failure.
"""

from __future__ import annotations

import argparse
import inspect
import json
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_OUTPUT = Path(__file__).resolve().parent / "results.json"


class CoreMissingError(RuntimeError):
    """Raised when the Slice A ``fractalapi`` core cannot be imported."""


def import_core():
    """Import the Slice A core or raise CoreMissingError with the reason."""
    try:
        import fractalapi
    except Exception as exc:  # ImportError and anything the core raises
        raise CoreMissingError(
            "fractalapi core is not importable "
            f"({type(exc).__name__}: {exc}). The Slice A core "
            "(fractalapi/core.py) is required to run the benchmark; "
            "no results were generated."
        ) from exc
    missing = [name for name in ("FractalAPI", "build_universe")
               if not hasattr(fractalapi, name)]
    if missing:
        raise CoreMissingError(
            "fractalapi core is importable but missing required names: "
            + ", ".join(missing)
            + ". No results were generated."
        )
    return fractalapi


# --------------------------------------------------------------------------
# Defensive adapters over the contract API.
#
# CONTRACT.md fixes represent/flat/stats/build_universe, but leaves two
# spellings open: whether use_cache=False is a constructor or a represent()
# argument, and the exact key layout of stats(). These helpers accept either
# spelling instead of guessing one and breaking at integration.
# --------------------------------------------------------------------------

def _accepts(callable_obj, name):
    """True if callable_obj explicitly accepts keyword `name` (or **kwargs)."""
    try:
        params = inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD
               for p in params.values())


def make_api(core, root, *, cache_enabled=True):
    """Construct a FractalAPI, honouring cache_enabled if the core allows."""
    fractal_api = core.FractalAPI
    if cache_enabled:
        cache_cls = getattr(core, "FractalCache", None)
        if cache_cls is not None and _accepts(fractal_api, "cache"):
            return fractal_api(root, cache=cache_cls(capacity=128))
        return fractal_api(root)
    if _accepts(fractal_api, "use_cache"):
        return fractal_api(root, use_cache=False)
    if _accepts(fractal_api, "cache"):
        return fractal_api(root, cache=None)
    # No switch exposed: a fresh API has a fresh cache, and callers that
    # time represent() construct one per repeat.
    return fractal_api(root)


def represent_uncached(api, path, depth, node_budget=None):
    """represent() bypassing the cache if the core exposes a switch."""
    kwargs = {}
    if node_budget is not None:
        kwargs["node_budget"] = node_budget
    if _accepts(api.represent, "use_cache"):
        kwargs["use_cache"] = False
    return api.represent(path, depth=depth, **kwargs)


def cache_stats(api):
    """Extract {hits, misses, hit_rate, size, capacity, hits_by_depth}.

    Accepts stats() layouts with the cache dict nested under "cache" or
    flattened at the top level. Missing counters come back as None rather
    than invented zeroes.
    """
    try:
        stats = api.stats()
    except Exception:
        return {}
    if not isinstance(stats, dict):
        return {}
    nested = stats.get("cache")
    source = nested if isinstance(nested, dict) else stats
    out = {}
    for key in ("hits", "misses", "hit_rate", "size", "capacity",
                "hits_by_depth"):
        if key in source:
            out[key] = source[key]
    return out


def encode_bytes(obj) -> int:
    """Deterministic JSON byte size: compact separators, sorted keys."""
    return len(json.dumps(obj, separators=(",", ":"), sort_keys=True)
               .encode("utf-8"))


def count_nodes(rep) -> int:
    """Nodes in a nested representation (budget.nodes_used if present)."""
    budget = rep.get("budget") if isinstance(rep, dict) else None
    if isinstance(budget, dict) and isinstance(budget.get("nodes_used"), int):
        return budget["nodes_used"]
    total = 1
    for child in rep.get("children") or []:
        if isinstance(child, dict):
            total += count_nodes(child)
    return total


def tree_height(rep) -> int:
    """Levels below the top node present in a nested representation."""
    children = [c for c in (rep.get("children") or [])
                if isinstance(c, dict)]
    if not children:
        return 0
    return 1 + max(tree_height(child) for child in children)


def collect_paths(rep, prefix=None):
    """All node paths in a fully-expanded representation, preorder."""
    path = rep.get("path")
    if not isinstance(path, str):
        path = prefix or ""
    paths = [path]
    for child in rep.get("children") or []:
        if not isinstance(child, dict):
            continue
        child_path = child.get("path")
        if not isinstance(child_path, str):
            child_id = child.get("id", "")
            child_path = f"{path}/{child_id}" if path else str(child_id)
        paths.extend(collect_paths(child, prefix=child_path))
    return paths


def child_paths(rep, parent_path):
    """Child paths from a flat or fractal representation's children list."""
    paths = []
    for child in rep.get("children") or []:
        if not isinstance(child, dict):
            continue
        path = child.get("path")
        if not isinstance(path, str) or not path:
            child_id = child.get("id")
            if child_id is None:
                continue
            path = f"{parent_path}/{child_id}" if parent_path else str(child_id)
        paths.append(path)
    return paths


# --------------------------------------------------------------------------
# Workloads
# --------------------------------------------------------------------------

def explore_fractal(core, root, path, depth):
    """One zoomed request exploring `path` to depth budget `depth`."""
    api = make_api(core, root, cache_enabled=False)
    rep = represent_uncached(api, path, depth)
    return {"requests": 1, "bytes": encode_bytes(rep),
            "nodes": count_nodes(rep)}


def explore_flat(core, root, path, depth):
    """Flat exploration: one flat() request per explored node.

    A node is "explored" when the client fetches it individually; nodes at
    distance <= depth below `path` are explored. Child summaries inside a
    parent's flat response are how the client discovers the next level, but
    do not count as exploring that child (see methodology in results).
    """
    api = make_api(core, root, cache_enabled=False)
    requests = 0
    total_bytes = 0
    visited = set()
    frontier = [(path, 0)]
    while frontier:
        current, distance = frontier.pop(0)
        if current in visited or distance > depth:
            continue
        visited.add(current)
        rep = api.flat(current)
        requests += 1
        total_bytes += encode_bytes(rep)
        if distance < depth:
            for child in child_paths(rep, current):
                if child not in visited:
                    frontier.append((child, distance + 1))
    return {"requests": requests, "bytes": total_bytes,
            "nodes": len(visited)}


def ratios(fractal, flat):
    def ratio(key):
        if not fractal.get(key):
            return None
        return round(flat[key] / fractal[key], 4)
    return {"requests_flat_over_fractal": ratio("requests"),
            "bytes_flat_over_fractal": ratio("bytes")}


def bytes_by_depth(core, root, max_depth):
    rows = []
    for depth in range(max_depth + 1):
        api = make_api(core, root, cache_enabled=False)
        rep = represent_uncached(api, "", depth)
        truncated = 0
        stack = [rep]
        while stack:
            node = stack.pop()
            if node.get("truncated"):
                truncated += 1
            stack.extend(c for c in (node.get("children") or [])
                         if isinstance(c, dict))
        rows.append({"depth": depth, "bytes": encode_bytes(rep),
                     "nodes_used": count_nodes(rep),
                     "truncated_nodes": truncated})
    return rows


def sample_paths(all_paths, sample_size):
    """Deterministically spread sample, always including the root."""
    if len(all_paths) <= sample_size:
        return list(all_paths)
    if sample_size <= 1:
        return [all_paths[0]]
    indices = sorted({round(i * (len(all_paths) - 1) / (sample_size - 1))
                      for i in range(sample_size)})
    return [all_paths[i] for i in indices]


def _hit_rate(hits, misses):
    if hits is None or misses is None or (hits + misses) == 0:
        return None
    return round(hits / (hits + misses), 4)


def _delta(after, before, key):
    a, b = after.get(key), before.get(key)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a - b
    return None


def cache_workload(core, root, paths, max_depth):
    """Repeated-zoom workload per depth budget, cold vs warm.

    For each depth budget a fresh API/cache is created. The workload is a
    zoom tour: represent each sampled path in order, then zoom back through
    them in reverse (sequence = sample + reversed(sample)). "Cold" is the
    first pass over that sequence on the fresh cache; "warm" is an immediate
    identical second pass. Hits/misses are diffed from the core's own cache
    statistics, never assumed.
    """
    sequence = list(paths) + list(reversed(paths))
    rows = []
    capacity = None
    for depth in range(max_depth + 1):
        api = make_api(core, root, cache_enabled=True)
        before = cache_stats(api)
        for path in sequence:
            api.represent(path, depth=depth)
        after_cold = cache_stats(api)
        for path in sequence:
            api.represent(path, depth=depth)
        after_warm = cache_stats(api)
        if capacity is None:
            capacity = after_warm.get("capacity")
        cold_hits = _delta(after_cold, before, "hits")
        cold_misses = _delta(after_cold, before, "misses")
        warm_hits = _delta(after_warm, after_cold, "hits")
        warm_misses = _delta(after_warm, after_cold, "misses")
        rows.append({
            "depth": depth,
            "cold": {"requests": len(sequence), "hits": cold_hits,
                     "misses": cold_misses,
                     "hit_rate": _hit_rate(cold_hits, cold_misses)},
            "warm": {"requests": len(sequence), "hits": warm_hits,
                     "misses": warm_misses,
                     "hit_rate": _hit_rate(warm_hits, warm_misses)},
        })

    def overall(phase):
        hits = [r[phase]["hits"] for r in rows
                if isinstance(r[phase]["hits"], (int, float))]
        misses = [r[phase]["misses"] for r in rows
                  if isinstance(r[phase]["misses"], (int, float))]
        total_hits = sum(hits) if hits else None
        total_misses = sum(misses) if misses else None
        return {"requests": sum(r[phase]["requests"] for r in rows),
                "hits": total_hits, "misses": total_misses,
                "hit_rate": _hit_rate(total_hits, total_misses)}

    return {"sample_paths": list(paths), "sample_size": len(paths),
            "sequence_length": len(sequence), "capacity": capacity,
            "by_depth": rows,
            "overall": {"cold": overall("cold"), "warm": overall("warm")}}


def latency_by_depth(core, root, max_depth, repeats):
    """Median represent()+JSON-encode latency per depth budget.

    Cache is bypassed where the core exposes a switch; otherwise a fresh
    API (fresh cache) is used per repeat, so timings measure representation
    work rather than cache hits. Warmup calls are not timed.
    """
    rows = []
    for depth in range(max_depth + 1):
        warmup_api = make_api(core, root, cache_enabled=False)
        for _ in range(3):
            encode_bytes(represent_uncached(warmup_api, "", depth))
        samples_ms = []
        nodes_used = None
        size = None
        for _ in range(repeats):
            api = make_api(core, root, cache_enabled=False)
            start = time.perf_counter_ns()
            rep = represent_uncached(api, "", depth)
            size = encode_bytes(rep)
            samples_ms.append((time.perf_counter_ns() - start) / 1e6)
            nodes_used = count_nodes(rep)
        rows.append({"depth": depth, "repeats": repeats,
                     "median_ms": round(statistics.median(samples_ms), 4),
                     "min_ms": round(min(samples_ms), 4),
                     "nodes_used": nodes_used, "bytes": size})
    return rows


# --------------------------------------------------------------------------
# Top level
# --------------------------------------------------------------------------

def run_benchmark(seed=42, root=None, latency_repeats=25, sample_size=24,
                  subtree_depth=3):
    """Run the full benchmark and return the results dict.

    `root` may inject a tree (tests use a tiny one); otherwise the seeded
    universe is built. Raises CoreMissingError if the core is absent.
    """
    core = import_core()
    injected = root is not None
    if root is None:
        root = core.build_universe(seed=seed)

    probe = make_api(core, root, cache_enabled=False)
    full = represent_uncached(probe, "", 999)
    max_depth = tree_height(full)
    node_count = count_nodes(full)
    all_paths = collect_paths(full)

    # Subtree: first child of the root (insertion order), depth capped by
    # the subtree's actual height.
    root_children = child_paths(
        represent_uncached(probe, "", 1), "")
    if root_children:
        subtree_path = root_children[0]
        subtree_height = tree_height(
            represent_uncached(probe, subtree_path, 999))
    else:
        subtree_path, subtree_height = "", 0
    effective_subtree_depth = max(0, min(subtree_depth, subtree_height))

    whole_fractal = explore_fractal(core, root, "", max_depth)
    whole_flat = explore_flat(core, root, "", max_depth)
    sub_fractal = explore_fractal(core, root, subtree_path,
                                  effective_subtree_depth)
    sub_flat = explore_flat(core, root, subtree_path,
                            effective_subtree_depth)

    return {
        "schema_version": 1,
        "seed": seed,
        "methodology": {
            "dataset": (
                "Deterministic seeded toy universe from "
                "fractalapi.build_universe(seed); hundreds of nodes, "
                "branching 2-4. Toy data — not production scale."
                if not injected else
                "Injected tree (test workload)."),
            "bytes": (
                "UTF-8 length of compact JSON (separators=(',', ':'), "
                "sort_keys=True). HTTP headers/transport excluded; both "
                "strategies measured the same way."),
            "fractal_exploration": (
                "One represent(path, depth=D) request; D is the tree height "
                "for the whole tree, the capped subtree depth for the "
                "subtree."),
            "flat_exploration": (
                "One flat(path) request per explored node (every node at "
                "distance <= D from the start). Child summaries in a "
                "parent's flat response discover the next level but do not "
                "count as exploring that child, matching the contract's "
                "'one request per node' baseline."),
            "cache_workload": (
                "Per depth budget, a fresh cache; zoom tour = sampled "
                "paths in order then reversed (zoom across and back). "
                "Cold = first pass, warm = identical second pass. "
                "Hits/misses diffed from the core's own cache stats."),
            "latency": (
                "Median of repeats of represent('', depth) + compact JSON "
                "encode, cache bypassed/fresh per repeat, 3 warmups "
                "untimed. Machine-dependent; bytes/requests are the "
                "deterministic part."),
            "deterministic": (
                "Same seed -> same tree, same requests/bytes/cache "
                "counts. Latency varies by machine and load."),
        },
        "tree": {"node_count": node_count, "max_depth": max_depth,
                 "subtree_path": subtree_path,
                 "subtree_depth": effective_subtree_depth},
        "explore_whole_tree": {
            "path": "", "depth": max_depth,
            "fractal": whole_fractal, "flat": whole_flat,
            "ratios": ratios(whole_fractal, whole_flat)},
        "explore_subtree": {
            "path": subtree_path, "depth": effective_subtree_depth,
            "fractal": sub_fractal, "flat": sub_flat,
            "ratios": ratios(sub_fractal, sub_flat)},
        "bytes_by_depth": bytes_by_depth(core, root, max_depth),
        "cache": cache_workload(core, root,
                                sample_paths(all_paths, sample_size),
                                max_depth),
        "latency_by_depth": latency_by_depth(core, root, max_depth,
                                             latency_repeats),
        "honest_limits": [
            "Toy seeded tree (hundreds of nodes); no production-scale, "
            "concurrency, or network measurement.",
            "Flat baseline counts one request per explored node by "
            "definition; a client content with child summaries alone "
            "would make fewer flat requests.",
            "Cache workload is a defined synthetic zoom tour, not real "
            "user traffic; warm hit rate is bounded by cache capacity.",
            "Latency is local and machine-dependent; only requests/bytes "
            "are reproducible across machines.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="benchmark.py",
        description="Fractal API benchmark (real core required).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT),
                        help="where to write results JSON "
                             "(default: bench/results.json)")
    parser.add_argument("--latency-repeats", type=int, default=25)
    parser.add_argument("--sample-size", type=int, default=24)
    parser.add_argument("--subtree-depth", type=int, default=3)
    args = parser.parse_args(argv)
    if args.latency_repeats < 1 or args.sample_size < 1 \
            or args.subtree_depth < 0:
        parser.error("--latency-repeats/--sample-size must be >= 1 and "
                     "--subtree-depth >= 0")

    try:
        results = run_benchmark(seed=args.seed,
                                latency_repeats=args.latency_repeats,
                                sample_size=args.sample_size,
                                subtree_depth=args.subtree_depth)
    except CoreMissingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # benchmark failure against a present core
        print(f"error: benchmark failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 1

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n",
                      encoding="utf-8")
    whole = results["explore_whole_tree"]
    print(f"tree: {results['tree']['node_count']} nodes, "
          f"max_depth={results['tree']['max_depth']}, seed={args.seed}")
    print(f"whole tree: fractal {whole['fractal']['requests']} request(s), "
          f"{whole['fractal']['bytes']} bytes | flat "
          f"{whole['flat']['requests']} request(s), "
          f"{whole['flat']['bytes']} bytes")
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
