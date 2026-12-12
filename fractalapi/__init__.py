"""Fractal API: self-similar recursive APIs with zoom and budgets."""
from .cache import FractalCache
from .core import FractalAPI, Node, normalise_path
from .data import build_universe

__all__ = ["Node", "FractalAPI", "FractalCache", "build_universe", "normalise_path"]
