"""Deterministic toy dataset: galaxy > system > planet > continent > country > city.

Toy data, stated as such: a few hundred nodes derived entirely from the
seed. Same seed -> identical tree (ids, names, values, attrs).
"""
from __future__ import annotations

import random
import re

from .core import Node

# (kind, children per node, value scale, attr name)
_LEVELS = [
    ("galaxy", 2, 1_000_000.0, "stars_millions"),
    ("system", 3, 100_000.0, "orbital_period_days"),
    ("planet", 3, 10_000.0, "radius_km"),
    ("continent", 2, 1_000.0, "area_million_km2"),
    ("country", 3, 100.0, "population_millions"),
    ("city", 3, 10.0, "population_millions"),
]

_SYLLABLES = [
    "ara", "bel", "cor", "dra", "eli", "fen", "gal", "hel", "ira", "jor",
    "kel", "lum", "mir", "nor", "ora", "pel", "quil", "ren", "sol", "tar",
    "uma", "vel", "wen", "xan", "yor", "zel", "ash", "bir", "cas", "dor",
    "esh", "fal", "gar", "hol", "ilm", "jas", "kor", "lan", "mor", "nal",
]

_SUFFIXES = {
    "galaxy": ["Galaxy", "Spiral", "Nebula Reach"],
    "system": ["System", "Cluster", "Reach"],
    "planet": ["", "Prime", "Minor"],
    "continent": ["", "Lands", "Shore"],
    "country": ["", "Republic", "Kingdom", "Union"],
    "city": ["", "City", "Port", "Town"],
}


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "node"


def build_universe(seed: int = 42) -> Node:
    """Build the seeded toy universe (root kind ``universe``, 6 levels below)."""
    rng = random.Random(seed)
    counter = [0]

    def make_name(kind: str) -> str:
        parts = [rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 3))]
        base = "".join(parts).capitalize()
        suffix = rng.choice(_SUFFIXES[kind])
        return f"{base} {suffix}".strip()

    def build(level: int) -> Node:
        kind, branching, scale, attr_name = _LEVELS[level]
        name = make_name(kind)
        counter[0] += 1
        index = counter[0]
        node = Node(
            id=_slug(name),  # de-duplicated among siblings by the parent
            name=name,
            kind=kind,
            value=round(rng.uniform(0.1, 1.0) * scale, 3),
            attrs={attr_name: round(rng.uniform(0.1, 1.0) * scale, 3),
                   "seed_index": index},
        )
        if level + 1 < len(_LEVELS):
            for _ in range(branching):
                child = build(level + 1)
                child_id = child.id
                suffix = 2
                while child_id in node.children:
                    child_id = f"{child.id}-{suffix}"
                    suffix += 1
                child.id = child_id
                node.children[child_id] = child
        return node

    root = Node(
        id="universe",
        name="Universe",
        kind="universe",
        value=round(rng.uniform(0.1, 1.0) * 10_000_000.0, 3),
        attrs={"seed": seed, "toy_data": True},
    )
    # Galaxies are built through the same level machinery; root is level -1.
    for _ in range(_LEVELS[0][1]):
        galaxy = build(0)
        galaxy_id = galaxy.id
        suffix = 2
        while galaxy_id in root.children:
            galaxy_id = f"{galaxy.id}-{suffix}"
            suffix += 1
        galaxy.id = galaxy_id
        root.children[galaxy_id] = galaxy
    return root
