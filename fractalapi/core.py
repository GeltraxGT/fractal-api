"""Core fractal model: self-similar nodes, zooming, and budgeted expansion.

Every node serialises to exactly the same shape at every depth. A request
spends a *depth budget* (how many levels below the addressed node to expand)
and optionally a *node budget* (a cap on total nodes in the response).
Expansion under a node budget is breadth-first, so the cap truncates the
deepest frontier first. Truncation is never silent: any node whose children
were cut by either budget carries ``truncated: true`` while ``child_count``
still reports the true count.
"""
from __future__ import annotations

import copy
from collections import deque
from dataclasses import dataclass, field

from .cache import FractalCache


@dataclass
class Node:
    id: str                 # slug segment, unique among siblings
    name: str
    kind: str               # e.g. "galaxy" | "system" | "planet" | ...
    value: float            # a scalar payload (population, mass, ...)
    attrs: dict = field(default_factory=dict)      # small JSON-able attributes
    children: dict = field(default_factory=dict)   # ordered by insertion
    version: int = 1        # bumped on mutation, for cache invalidation

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ValueError("value must be a number")
        self.value = float(self.value)
        # Copy so later mutation of the caller's dicts cannot alias into us.
        self.attrs = dict(self.attrs) if self.attrs else {}
        self.children = dict(self.children) if self.children else {}


def normalise_path(path) -> str:
    """Normalise a slash-joined id path.

    ``""`` and ``"/"`` are the root. Leading/trailing slashes are stripped.
    ``..`` / ``.`` segments, empty interior segments, and backslashes are
    rejected with ``ValueError`` (path-traversal defence).
    """
    if not isinstance(path, str):
        raise ValueError("path must be a string")
    if "\\" in path:
        raise ValueError("backslashes are not allowed in paths")
    stripped = path.strip("/")
    if stripped == "":
        return ""
    segments = stripped.split("/")
    for segment in segments:
        if segment == "":
            raise ValueError("empty path segment")
        if segment in (".", ".."):
            raise ValueError("path traversal segments are not allowed")
    return "/".join(segments)


def _validate_budgets(depth, node_budget) -> None:
    if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
        raise ValueError("depth must be a non-negative int")
    if node_budget is not None and (
        isinstance(node_budget, bool)
        or not isinstance(node_budget, int)
        or node_budget <= 0
    ):
        raise ValueError("node_budget must be a positive int or None")


def _join(path: str, child_id: str) -> str:
    return f"{path}/{child_id}" if path else child_id


def _api_link(path: str, depth: int) -> str:
    return f"/api/{path}?depth={depth}" if path else f"/api?depth={depth}"


class FractalAPI:
    """Wraps a root :class:`Node` and serves fractal representations of it."""

    def __init__(self, root: Node, cache=None, use_cache: bool = True) -> None:
        self.root = root
        if cache is not None:
            self.cache = cache
        elif use_cache:
            self.cache = FractalCache()
        else:
            self.cache = None
        self._use_cache = use_cache

    # -- addressing -----------------------------------------------------

    def resolve(self, path="") -> Node:
        """Return the node at ``path``; ``KeyError`` names the missing segment."""
        normalised = normalise_path(path)
        node = self.root
        if normalised == "":
            return node
        for segment in normalised.split("/"):
            try:
                node = node.children[segment]
            except KeyError:
                raise KeyError(segment) from None
        return node

    def parent_path(self, path):
        """Path of the parent, or ``None`` for the root."""
        normalised = normalise_path(path)
        if normalised == "":
            return None
        head, sep, _ = normalised.rpartition("/")
        return head if sep else ""

    def _chain(self, normalised: str) -> list:
        """Nodes from root to the addressed node, inclusive."""
        chain = [self.root]
        node = self.root
        if normalised:
            for segment in normalised.split("/"):
                try:
                    node = node.children[segment]
                except KeyError:
                    raise KeyError(segment) from None
                chain.append(node)
        return chain

    # -- representation -------------------------------------------------

    def represent(self, path="", depth=1, node_budget=None, use_cache=True) -> dict:
        """The fractal representation of the node at ``path``.

        ``depth`` is the depth budget (levels below the addressed node to
        expand); ``node_budget`` optionally caps total serialised nodes,
        truncating breadth-first. The ``budget`` block appears only on the
        top-level representation.
        """
        _validate_budgets(depth, node_budget)
        normalised = normalise_path(path)
        node = self.resolve(normalised)

        caching = use_cache and self._use_cache and self.cache is not None
        if caching:
            cached = self.cache.get(normalised, depth, node_budget, node.version)
            if cached is not None:
                return cached

        absolute_depth = 0 if normalised == "" else normalised.count("/") + 1
        representation, nodes_used = self._expand(
            node, normalised, absolute_depth, depth, node_budget
        )
        representation["budget"] = {
            "depth_remaining": depth,
            "nodes_used": nodes_used,
            "node_budget": node_budget,
        }

        if caching:
            self.cache.put(normalised, depth, node_budget, node.version, representation)
            # Hand back a copy so the caller cannot mutate what we cached
            # through this reference either (put already deep-copied, but
            # keep the guarantee obvious and total).
            return copy.deepcopy(representation)
        return representation

    def _expand(self, root_node, root_path, root_depth, depth, node_budget):
        """Breadth-first selection of included nodes, then shape building.

        Returns ``(representation, nodes_used)``. Selecting breadth-first
        first is what makes a node budget truncate the deepest frontier
        rather than starving later siblings at shallow levels.
        """
        # (node, path, absolute_depth, relative_depth, parent_entry)
        # Each entry is a mutable record we later fold into the shape.
        root_entry = {
            "node": root_node, "path": root_path, "depth": root_depth,
            "rel": 0, "included_children": [],
        }
        included = [root_entry]
        queue = deque([root_entry])
        while queue:
            entry = queue.popleft()
            if entry["rel"] >= depth:
                continue
            for child_id, child in entry["node"].children.items():
                if node_budget is not None and len(included) >= node_budget:
                    break
                child_entry = {
                    "node": child,
                    "path": _join(entry["path"], child_id),
                    "depth": entry["depth"] + 1,
                    "rel": entry["rel"] + 1,
                    "included_children": [],
                }
                entry["included_children"].append(child_entry)
                included.append(child_entry)
                queue.append(child_entry)
            if node_budget is not None and len(included) >= node_budget:
                # Budget spent; nothing further can be included. Remaining
                # queued entries simply keep no included children, which the
                # shape builder reports as truncation.
                break

        def build(entry):
            node = entry["node"]
            child_count = len(node.children)
            included_children = entry["included_children"]
            parent = self.parent_path(entry["path"])
            return {
                "id": node.id,
                "name": node.name,
                "kind": node.kind,
                "path": entry["path"],
                "depth": entry["depth"],
                "value": node.value,
                "attrs": copy.deepcopy(node.attrs),
                "child_count": child_count,
                "children": [build(child) for child in included_children],
                "truncated": len(included_children) < child_count,
                "links": {
                    "self": _api_link(entry["path"], depth),
                    "zoom_out": None if parent is None else _api_link(parent, depth),
                    "children": {
                        child_id: _api_link(_join(entry["path"], child_id), depth)
                        for child_id in node.children
                    },
                },
            }

        return build(root_entry), len(included)

    def zoom_in(self, path, child_id, depth=1, node_budget=None) -> dict:
        """Representation of ``child_id`` under ``path``."""
        if not isinstance(child_id, str) or not child_id:
            raise ValueError("child_id must be a non-empty string")
        # A child id is exactly one segment; reuse path validation on it.
        if normalise_path(child_id) != child_id or "/" in child_id:
            raise ValueError("child_id must be a single path segment")
        return self.represent(_join(normalise_path(path), child_id), depth, node_budget)

    def zoom_out(self, path, depth=1, node_budget=None) -> dict:
        """Representation of the parent of ``path``; root raises ``ValueError``."""
        parent = self.parent_path(path)
        if parent is None:
            raise ValueError("cannot zoom out from the root")
        return self.represent(parent, depth, node_budget)

    def flat(self, path="") -> dict:
        """Flat-API baseline: node summary plus child summaries only.

        Same summary fields as the fractal shape, no grandchildren, no
        recursion — exploring a subtree this way costs one request per node.
        """
        normalised = normalise_path(path)
        node = self.resolve(normalised)
        absolute_depth = 0 if normalised == "" else normalised.count("/") + 1

        def summary(child, child_path, child_depth):
            return {
                "id": child.id,
                "name": child.name,
                "kind": child.kind,
                "path": child_path,
                "depth": child_depth,
                "value": child.value,
                "attrs": copy.deepcopy(child.attrs),
                "child_count": len(child.children),
            }

        result = summary(node, normalised, absolute_depth)
        result["children"] = [
            summary(child, _join(normalised, child_id), absolute_depth + 1)
            for child_id, child in node.children.items()
        ]
        result["truncated"] = False
        parent = self.parent_path(normalised)
        result["links"] = {
            "self": f"/flat/{normalised}" if normalised else "/flat",
            "zoom_out": None
            if parent is None
            else (f"/flat/{parent}" if parent else "/flat"),
            "children": {
                child_id: f"/flat/{_join(normalised, child_id)}"
                for child_id in node.children
            },
        }
        return result

    # -- mutation & stats -----------------------------------------------

    def mutate(self, path, value=None, attrs=None) -> Node:
        """Update a node and bump ``version`` on it and every ancestor.

        Bumping ancestors is the cache-invalidation path: any cached
        representation rooted at an ancestor (whose subtree contains the
        change) becomes unreachable under its old version key. ``attrs``,
        when given, is merged into the node's existing attributes.
        """
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float))
        ):
            raise ValueError("value must be a number")
        if attrs is not None and not isinstance(attrs, dict):
            raise ValueError("attrs must be a dict")
        normalised = normalise_path(path)
        chain = self._chain(normalised)
        node = chain[-1]
        if value is not None:
            node.value = float(value)
        if attrs is not None:
            node.attrs.update(copy.deepcopy(attrs))
        for ancestor in chain:
            ancestor.version += 1
        return node

    def stats(self) -> dict:
        node_count = 0
        max_depth = 0
        stack = [(self.root, 0)]
        while stack:
            node, depth = stack.pop()
            node_count += 1
            max_depth = max(max_depth, depth)
            stack.extend((child, depth + 1) for child in node.children.values())
        if self.cache is not None:
            cache_stats = self.cache.stats()
            cache_stats["enabled"] = self._use_cache
        else:
            cache_stats = {
                "hits": 0, "misses": 0, "hit_rate": 0.0,
                "size": 0, "capacity": 0, "hits_by_depth": {},
                "enabled": False,
            }
        return {
            "node_count": node_count,
            "max_depth": max_depth,
            "cache": cache_stats,
        }
