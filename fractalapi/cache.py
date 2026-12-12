"""LRU cache for fractal representations, keyed by (path, depth, budget, version)."""
from __future__ import annotations

import copy
from collections import OrderedDict


class FractalCache:
    """Least-recently-used cache of serialised representations.

    The key is ``(path, depth, node_budget, version)`` where ``version`` is the
    addressed node's version. A mutation bumps the mutated node and every
    ancestor, so any cached representation whose subtree changed becomes
    unreachable under its old key rather than being served stale.

    Representations are deep-copied on both ``put`` and ``get`` so callers
    can never poison (or be poisoned by) a cached entry.
    """

    def __init__(self, capacity: int = 128) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise ValueError("capacity must be a positive int")
        self.capacity = capacity
        self._store: "OrderedDict[tuple, dict]" = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._hits_by_depth: dict[int, int] = {}

    @staticmethod
    def _key(path, depth, node_budget, version) -> tuple:
        return (path, depth, node_budget, version)

    def get(self, path, depth, node_budget, version):
        key = self._key(path, depth, node_budget, version)
        try:
            representation = self._store[key]
        except KeyError:
            self._misses += 1
            return None
        self._store.move_to_end(key)
        self._hits += 1
        self._hits_by_depth[depth] = self._hits_by_depth.get(depth, 0) + 1
        return copy.deepcopy(representation)

    def put(self, path, depth, node_budget, version, representation) -> None:
        key = self._key(path, depth, node_budget, version)
        self._store[key] = copy.deepcopy(representation)
        self._store.move_to_end(key)
        while len(self._store) > self.capacity:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()

    def stats(self) -> dict:
        total = self._hits + self._misses
        return {
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": (self._hits / total) if total else 0.0,
            "size": len(self._store),
            "capacity": self.capacity,
            "hits_by_depth": dict(self._hits_by_depth),
        }
