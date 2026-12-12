import json
import threading
import unittest
import urllib.error
import urllib.request

from fractalapi import FractalAPI, FractalCache, Node, build_universe, normalise_path
from fractalapi.server import make_server


def node(id_, children=None, value=1.0):
    kids = {c.id: c for c in (children or [])}
    return Node(id=id_, name=id_.title(), kind="thing", value=value,
                attrs={"tag": id_}, children=kids)


def sample_tree():
    # root -> a, b ; a -> a1, a2 ; b -> b1, b2 ; a1 -> a1x
    a1 = node("a1", [node("a1x")])
    a = node("a", [a1, node("a2")])
    b = node("b", [node("b1"), node("b2")])
    return node("root", [a, b])


def walk(rep):
    yield rep
    for child in rep["children"]:
        yield from walk(child)


class PathTests(unittest.TestCase):
    def test_normalise_root_and_slashes(self):
        self.assertEqual(normalise_path(""), "")
        self.assertEqual(normalise_path("/"), "")
        self.assertEqual(normalise_path("/a/b/"), "a/b")
        self.assertEqual(normalise_path("a/b"), "a/b")

    def test_traversal_rejected(self):
        for bad in ["..", "../a", "a/../b", "a//b", "a\\b", ".", "a/./b", 42, None]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                normalise_path(bad)

    def test_resolve_and_missing_segment(self):
        api = FractalAPI(sample_tree())
        self.assertEqual(api.resolve("a/a1/a1x").id, "a1x")
        self.assertEqual(api.resolve("/").id, "root")
        with self.assertRaises(KeyError) as ctx:
            api.resolve("a/nope/deeper")
        self.assertEqual(ctx.exception.args[0], "nope")

    def test_parent_path(self):
        api = FractalAPI(sample_tree())
        self.assertIsNone(api.parent_path(""))
        self.assertEqual(api.parent_path("a"), "")
        self.assertEqual(api.parent_path("a/a1"), "a")


class RepresentTests(unittest.TestCase):
    def setUp(self):
        self.api = FractalAPI(sample_tree(), use_cache=False)

    def test_shape_identical_at_every_depth(self):
        rep = self.api.represent("", depth=10)
        shapes = {frozenset(r.keys()) - {"budget"} for r in walk(rep)}
        self.assertEqual(len(shapes), 1)
        expected = {"id", "name", "kind", "path", "depth", "value", "attrs",
                    "child_count", "children", "truncated", "links"}
        self.assertEqual(shapes.pop(), frozenset(expected))
        # budget only at top level
        self.assertIn("budget", rep)
        for child in walk(rep):
            if child is not rep:
                self.assertNotIn("budget", child)
        json.dumps(rep)  # serialisable

    def test_depth_zero_truncates(self):
        rep = self.api.represent("a", depth=0)
        self.assertEqual(rep["children"], [])
        self.assertTrue(rep["truncated"])
        self.assertEqual(rep["child_count"], 2)
        self.assertEqual(rep["budget"],
                         {"depth_remaining": 0, "nodes_used": 1, "node_budget": None})
        leaf = self.api.represent("a/a1/a1x", depth=0)
        self.assertFalse(leaf["truncated"])

    def test_depth_budget_and_absolute_depth(self):
        rep = self.api.represent("a", depth=1)
        self.assertEqual(rep["depth"], 1)
        self.assertEqual([c["id"] for c in rep["children"]], ["a1", "a2"])
        a1 = rep["children"][0]
        self.assertEqual(a1["path"], "a/a1")
        self.assertEqual(a1["depth"], 2)
        self.assertEqual(a1["children"], [])
        self.assertTrue(a1["truncated"])       # a1x cut by depth budget
        self.assertFalse(rep["truncated"])      # a's own children all shown
        self.assertEqual(rep["budget"]["nodes_used"], 3)

    def test_depth_beyond_height_expands_everything(self):
        rep = self.api.represent("", depth=99)
        self.assertEqual(rep["budget"]["nodes_used"], 8)
        self.assertFalse(any(r["truncated"] for r in walk(rep)))

    def test_node_budget_breadth_first(self):
        # BFS order: root, a, b, a1, a2, b1, b2, a1x.
        # Budget 4 must give root,a,b,a1 -- not a depth-first root,a,a1,a1x.
        rep = self.api.represent("", depth=10, node_budget=4)
        self.assertEqual(rep["budget"]["nodes_used"], 4)
        self.assertEqual([c["id"] for c in rep["children"]], ["a", "b"])
        a, b = rep["children"]
        self.assertEqual([c["id"] for c in a["children"]], ["a1"])
        self.assertTrue(a["truncated"])         # a2 cut by node budget
        self.assertEqual(a["child_count"], 2)   # true count still reported
        self.assertEqual(b["children"], [])
        self.assertTrue(b["truncated"])
        self.assertFalse(rep["truncated"])

    def test_node_budget_one(self):
        rep = self.api.represent("", depth=5, node_budget=1)
        self.assertEqual(rep["children"], [])
        self.assertTrue(rep["truncated"])
        self.assertEqual(rep["budget"]["nodes_used"], 1)

    def test_invalid_budgets(self):
        for kwargs in [{"depth": -1}, {"depth": 1.5}, {"depth": "1"},
                       {"depth": True}, {"node_budget": 0},
                       {"node_budget": -3}, {"node_budget": 2.0}]:
            with self.assertRaises(ValueError, msg=str(kwargs)):
                self.api.represent("", **kwargs)

    def test_links(self):
        rep = self.api.represent("", depth=2)
        self.assertEqual(rep["links"]["self"], "/api?depth=2")
        self.assertIsNone(rep["links"]["zoom_out"])
        self.assertEqual(rep["links"]["children"]["a"], "/api/a?depth=2")
        a = rep["children"][0]
        self.assertEqual(a["links"]["self"], "/api/a?depth=2")
        self.assertEqual(a["links"]["zoom_out"], "/api?depth=2")
        self.assertEqual(a["links"]["children"]["a1"], "/api/a/a1?depth=2")

    def test_children_insertion_order_deterministic(self):
        rep1 = self.api.represent("", depth=3)
        rep2 = self.api.represent("", depth=3)
        self.assertEqual(json.dumps(rep1), json.dumps(rep2))


class ZoomFlatMutateTests(unittest.TestCase):
    def setUp(self):
        self.api = FractalAPI(sample_tree(), use_cache=False)

    def test_zoom_in_out(self):
        rep = self.api.zoom_in("a", "a1", depth=1)
        self.assertEqual(rep["id"], "a1")
        self.assertEqual([c["id"] for c in rep["children"]], ["a1x"])
        rep = self.api.zoom_out("a/a1", depth=0)
        self.assertEqual(rep["id"], "a")
        rep = self.api.zoom_out("a", depth=0)
        self.assertEqual(rep["id"], "root")

    def test_zoom_errors(self):
        with self.assertRaises(ValueError):
            self.api.zoom_out("")
        with self.assertRaises(ValueError):
            self.api.zoom_out("/")
        with self.assertRaises(KeyError):
            self.api.zoom_in("a", "nope")
        for bad in ["", "a/b", "..", "a\\b"]:
            with self.assertRaises(ValueError, msg=bad):
                self.api.zoom_in("a", bad)

    def test_flat_no_grandchildren(self):
        rep = self.api.flat("a")
        self.assertEqual([c["id"] for c in rep["children"]], ["a1", "a2"])
        for child in rep["children"]:
            self.assertNotIn("children", child)
        self.assertEqual(rep["children"][0]["child_count"], 1)
        self.assertEqual(rep["links"]["children"]["a1"], "/flat/a/a1")
        with self.assertRaises(KeyError):
            self.api.flat("nope")

    def test_mutate_bumps_ancestors_only(self):
        api = FractalAPI(sample_tree(), use_cache=False)
        before = {p: api.resolve(p).version
                  for p in ["", "a", "a/a1", "a/a2", "b"]}
        updated = api.mutate("a/a1", value=9.5, attrs={"extra": True})
        self.assertEqual(updated.value, 9.5)
        self.assertEqual(updated.attrs["extra"], True)
        self.assertEqual(updated.attrs["tag"], "a1")  # merged, not replaced
        for path in ["", "a", "a/a1"]:
            self.assertEqual(api.resolve(path).version, before[path] + 1)
        for path in ["a/a2", "b"]:
            self.assertEqual(api.resolve(path).version, before[path])
        with self.assertRaises(ValueError):
            api.mutate("a", value="lots")
        with self.assertRaises(KeyError):
            api.mutate("nope", value=1)

    def test_stats(self):
        stats = self.api.stats()
        self.assertEqual(stats["node_count"], 8)
        self.assertEqual(stats["max_depth"], 3)
        self.assertIn("cache", stats)


class CacheTests(unittest.TestCase):
    def test_hit_and_stats_by_depth(self):
        cache = FractalCache(capacity=8)
        api = FractalAPI(sample_tree(), cache=cache)
        api.represent("", depth=2)
        api.represent("", depth=2)
        api.represent("a", depth=1)
        api.represent("a", depth=1)
        stats = cache.stats()
        self.assertEqual(stats["hits"], 2)
        self.assertEqual(stats["misses"], 2)
        self.assertEqual(stats["hit_rate"], 0.5)
        self.assertEqual(stats["hits_by_depth"], {2: 1, 1: 1})
        self.assertEqual(api.stats()["cache"]["hits"], 2)

    def test_default_cache_enabled_and_bypass(self):
        api = FractalAPI(sample_tree())
        api.represent("", depth=1)
        api.represent("", depth=1, use_cache=False)
        self.assertEqual(api.stats()["cache"]["hits"], 0)
        self.assertEqual(api.stats()["cache"]["misses"], 1)

    def test_invalidation_after_mutate(self):
        api = FractalAPI(sample_tree())
        first = api.represent("", depth=3)
        api.represent("", depth=3)  # warm hit
        self.assertEqual(api.stats()["cache"]["hits"], 1)
        api.mutate("a/a1/a1x", value=123.0)
        refreshed = api.represent("", depth=3)
        # Ancestor version bumped -> old key unreachable -> a miss, new value.
        self.assertEqual(api.stats()["cache"]["misses"], 2)
        a1x = refreshed["children"][0]["children"][0]["children"][0]
        self.assertEqual(a1x["value"], 123.0)
        self.assertNotEqual(json.dumps(first), json.dumps(refreshed))

    def test_deep_copy_poisoning(self):
        api = FractalAPI(sample_tree())
        rep = api.represent("", depth=2)
        rep["children"][0]["name"] = "POISONED"
        rep["attrs"]["tag"] = "POISONED"
        again = api.represent("", depth=2)  # served from cache
        self.assertEqual(again["children"][0]["name"], "A")
        self.assertEqual(again["attrs"]["tag"], "root")
        # Mutating a cache-hit copy must not poison either.
        again["children"][0]["name"] = "POISONED"
        self.assertEqual(api.represent("", depth=2)["children"][0]["name"], "A")

    def test_cache_put_deep_copy_and_lru(self):
        cache = FractalCache(capacity=2)
        payload = {"id": "x", "children": [{"id": "y"}]}
        cache.put("x", 1, None, 1, payload)
        payload["children"][0]["id"] = "POISONED"
        self.assertEqual(cache.get("x", 1, None, 1)["children"][0]["id"], "y")
        cache.put("a", 1, None, 1, {"id": "a"})
        cache.put("b", 1, None, 1, {"id": "b"})  # evicts LRU ("x" was touched, then a)
        self.assertEqual(cache.stats()["size"], 2)
        self.assertIsNone(cache.get("x", 1, None, 1))
        with self.assertRaises(ValueError):
            FractalCache(capacity=0)


class DataTests(unittest.TestCase):
    def fingerprint(self, root):
        rows = []

        def visit(n, path):
            rows.append((path, n.id, n.name, n.kind, n.value,
                         json.dumps(n.attrs, sort_keys=True)))
            for child_id, child in n.children.items():
                visit(child, f"{path}/{child_id}" if path else child_id)

        visit(root, "")
        return rows

    def test_determinism_and_scale(self):
        one = self.fingerprint(build_universe(seed=42))
        two = self.fingerprint(build_universe(seed=42))
        self.assertEqual(one, two)
        self.assertNotEqual(one, self.fingerprint(build_universe(seed=7)))
        self.assertTrue(100 <= len(one) < 2000, len(one))  # hundreds, toy scale

    def test_levels_and_sibling_uniqueness(self):
        api = FractalAPI(build_universe())
        stats = api.stats()
        self.assertEqual(stats["max_depth"], 6)
        kinds = []

        def visit(n):
            kinds.append(n.kind)
            self.assertEqual(len(n.children), len(set(n.children)))
            for child in n.children.values():
                visit(child)

        visit(api.root)
        for kind in ["galaxy", "system", "planet", "continent", "country", "city"]:
            self.assertIn(kind, kinds)
        rep = api.represent("", depth=6)
        self.assertEqual(rep["budget"]["nodes_used"], stats["node_count"])


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = FractalAPI(build_universe(seed=42))
        cls.server = make_server(cls.api, "127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        # A real child path for nested requests.
        cls.galaxy_id = next(iter(cls.api.root.children))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, route):
        url = f"http://127.0.0.1:{self.port}{route}"
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_api_root_and_nested(self):
        status, body = self.get("/api?depth=1")
        self.assertEqual(status, 200)
        self.assertEqual(body["kind"], "universe")
        self.assertEqual(body["budget"]["depth_remaining"], 1)
        status, body = self.get(f"/api/{self.galaxy_id}?depth=0&node_budget=5")
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], self.galaxy_id)
        self.assertTrue(body["truncated"])

    def test_flat_and_stats(self):
        status, body = self.get("/flat")
        self.assertEqual(status, 200)
        self.assertTrue(body["children"])
        self.assertNotIn("children", body["children"][0])
        status, body = self.get("/stats")
        self.assertEqual(status, 200)
        self.assertGreater(body["node_count"], 100)
        self.assertIn("cache", body)

    def test_error_codes(self):
        self.assertEqual(self.get("/api/nope")[0], 404)
        self.assertEqual(self.get("/nope")[0], 404)
        self.assertEqual(self.get("/api?depth=-1")[0], 400)
        self.assertEqual(self.get("/api?depth=abc")[0], 400)
        self.assertEqual(self.get("/api?node_budget=0")[0], 400)
        self.assertEqual(self.get("/api/%2e%2e/secret")[0], 400)
        status, body = self.get("/api/nope")
        self.assertIn("error", body)


if __name__ == "__main__":
    unittest.main()
