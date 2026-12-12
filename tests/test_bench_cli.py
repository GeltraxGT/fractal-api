"""Slice B tests: SPEC markers, CLI exit codes/output, benchmark structure.

Core-dependent tests skip cleanly when the Slice A ``fractalapi`` core is
not importable; in that case the CLI/benchmark must exit 2 with a clear
message instead, which is tested explicitly.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "bin" / "fractal"
BENCH = REPO_ROOT / "bench" / "benchmark.py"
SPEC = REPO_ROOT / "SPEC.md"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    import fractalapi  # noqa: F401
    CORE_PRESENT = True
except Exception:
    CORE_PRESENT = False


def run_cli(*args, timeout=60):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True, text=True, timeout=timeout, cwd=REPO_ROOT)


def load_benchmark_module():
    spec = importlib.util.spec_from_file_location("fractal_benchmark", BENCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SpecTests(unittest.TestCase):
    def test_spec_exists_and_covers_contract_topics(self):
        self.assertTrue(SPEC.is_file(), "SPEC.md missing")
        text = SPEC.read_text(encoding="utf-8")
        lowered = text.lower()
        for marker in ("not an ietf", "zoom in", "zoom out", "link relation",
                       "depth budget", "node budget", "truncat",
                       "cache", "invalidation", "flat", "expansion bomb",
                       "path traversal", "honest limits"):
            self.assertIn(marker, lowered, f"SPEC.md missing topic: {marker}")


class CliWithoutCoreAssumptionsTests(unittest.TestCase):
    """Behaviour that must hold whether or not the core has landed."""

    def test_help_exit_0_lists_commands(self):
        result = run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in ("demo", "bench", "serve", "zoom"):
            self.assertIn(command, result.stdout)

    def test_no_args_exit_2(self):
        self.assertEqual(run_cli().returncode, 2)

    def test_unknown_command_exit_2(self):
        self.assertEqual(run_cli("bogus").returncode, 2)

    def test_cli_is_executable(self):
        self.assertTrue(os.access(CLI, os.X_OK),
                        "bin/fractal must carry the executable bit")

    def test_benchmark_script_help_exit_0(self):
        result = subprocess.run(
            [sys.executable, str(BENCH), "--help"],
            capture_output=True, text=True, timeout=60, cwd=REPO_ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--seed", result.stdout)


@unittest.skipIf(CORE_PRESENT, "core present; missing-core path not taken")
class MissingCoreTests(unittest.TestCase):
    def test_demo_zoom_serve_exit_2_with_clear_message(self):
        for args in (("demo",), ("zoom", "/"), ("serve", "--port", "0")):
            result = run_cli(*args)
            self.assertEqual(result.returncode, 2, (args, result.stdout,
                                                   result.stderr))
            self.assertIn("not importable", result.stderr)

    def test_bench_exit_2_and_writes_no_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results.json"
            result = run_cli("bench", "--output", str(output))
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("not importable", result.stderr)
            self.assertFalse(output.exists(),
                             "benchmark must never fabricate results")


@unittest.skipUnless(CORE_PRESENT, "fractalapi core not importable yet")
class CliWithCoreTests(unittest.TestCase):
    def test_demo_exit_0_with_tour_markers(self):
        result = run_cli("demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout.lower()
        for marker in ("fractal api demo", "zoom in", "zoom out",
                       "depth budget", "node budget", "truncated",
                       "nodes_used"):
            self.assertIn(marker, out)

    def test_zoom_root_depth_0_json(self):
        result = run_cli("zoom", "/", "--depth", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        rep = json.loads(result.stdout)
        self.assertEqual(rep["children"], [])
        self.assertIn("child_count", rep)
        self.assertIn("truncated", rep)
        self.assertIn("budget", rep)

    def test_zoom_unknown_path_exit_1(self):
        result = run_cli("zoom", "no-such-node-xyz", "--depth", "1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("unknown path", result.stderr)

    def test_zoom_negative_depth_exit_2(self):
        result = run_cli("zoom", "/", "--depth", "-1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_serve_bad_port_exit_2(self):
        result = run_cli("serve", "--port", "99999")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


@unittest.skipUnless(CORE_PRESENT, "fractalapi core not importable yet")
class BenchmarkStructureTests(unittest.TestCase):
    """Benchmark structure on a tiny injected tree — not full numbers."""

    def tiny_tree(self):
        node = fractalapi.Node
        leaf = lambda i: node(id=i, name=i.title(), kind="city", value=1.0,
                              attrs={}, children={})
        country = node(id="france", name="France", kind="country", value=2.0,
                       attrs={}, children={"paris": leaf("paris"),
                                           "lyon": leaf("lyon")})
        planet = node(id="earth", name="Earth", kind="planet", value=3.0,
                      attrs={}, children={"france": country})
        return node(id="root", name="Root", kind="galaxy", value=4.0,
                    attrs={}, children={"earth": planet})

    def test_run_benchmark_structure_on_tiny_tree(self):
        bench = load_benchmark_module()
        results = bench.run_benchmark(seed=7, root=self.tiny_tree(),
                                      latency_repeats=3, sample_size=4,
                                      subtree_depth=2)
        self.assertEqual(results["seed"], 7)
        self.assertIn("methodology", results)
        self.assertIn("flat_exploration", results["methodology"])
        # root > earth > france > {paris, lyon}: 5 nodes, height 3.
        self.assertEqual(results["tree"]["node_count"], 5)
        self.assertEqual(results["tree"]["max_depth"], 3)

        whole = results["explore_whole_tree"]
        self.assertEqual(whole["fractal"]["requests"], 1)
        self.assertEqual(whole["flat"]["requests"], 5)
        self.assertGreater(whole["fractal"]["bytes"], 0)
        self.assertGreater(whole["flat"]["bytes"], 0)

        subtree = results["explore_subtree"]
        self.assertEqual(subtree["fractal"]["requests"], 1)
        self.assertGreaterEqual(subtree["flat"]["requests"], 1)

        self.assertEqual([row["depth"] for row in results["bytes_by_depth"]],
                         [0, 1, 2, 3])
        for row in results["bytes_by_depth"]:
            self.assertGreater(row["bytes"], 0)
            self.assertGreaterEqual(row["nodes_used"], 1)

        cache = results["cache"]
        self.assertEqual([row["depth"] for row in cache["by_depth"]],
                         [0, 1, 2, 3])
        for row in cache["by_depth"]:
            for phase in ("cold", "warm"):
                self.assertIn("hit_rate", row[phase])
                self.assertGreater(row[phase]["requests"], 0)
        # Warm pass repeats the cold tour verbatim on the same cache, so
        # it must hit at least as often as the cold pass.
        cold = cache["overall"]["cold"]["hit_rate"]
        warm = cache["overall"]["warm"]["hit_rate"]
        if cold is not None and warm is not None:
            self.assertGreaterEqual(warm, cold)

        self.assertEqual(
            [row["depth"] for row in results["latency_by_depth"]],
            [0, 1, 2, 3])
        for row in results["latency_by_depth"]:
            self.assertEqual(row["repeats"], 3)
            self.assertGreaterEqual(row["median_ms"], 0)

    def test_bench_cli_writes_results_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results.json"
            result = run_cli("bench", "--output", str(output),
                             "--latency-repeats", "3", "--sample-size", "4")
            self.assertEqual(result.returncode, 0, result.stderr)
            results = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(results["seed"], 42)
            self.assertIn("methodology", results)
            self.assertIn("explore_whole_tree", results)


if __name__ == "__main__":
    unittest.main()
