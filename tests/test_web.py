"""Slice C tests: web demo files, self-containment, key ids, honest label."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


class TestWebDemo(unittest.TestCase):
    def test_files_exist(self):
        for rel in ("index.html", "web/index.html", "web/style.css", "web/fractal.js"):
            self.assertTrue((ROOT / rel).is_file(), f"missing {rel}")

    def test_root_redirects_to_web(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("web/", html)
        self.assertIn("refresh", html)

    def test_no_external_urls_in_web_files(self):
        for path in sorted(WEB.iterdir()):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            for needle in ("http://", "https://", "//cdn"):
                self.assertNotIn(needle, text, f"{needle} found in {path.name}")
            # No external src/href (protocol-relative or absolute web URLs).
            for attr in re.findall(r'(?:src|href)\s*=\s*"([^"]+)"', text):
                self.assertFalse(attr.startswith("//"), f"external {attr} in {path.name}")

    def test_simulation_label_present(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn("in-browser simulation mirroring the Python rules", html)
        self.assertIn("embedded toy data", html)

    def test_key_element_ids_present(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for element_id in (
            "loading", "app", "zoom-out", "breadcrumb", "depth-budget",
            "depth-value", "node-budget", "clear-cache", "status", "tree",
            "fractal-requests", "fractal-bytes", "flat-requests", "flat-bytes",
            "cache-status", "cache-hits", "cache-misses", "cache-size",
            "simulation-label",
        ):
            self.assertIn(f'id="{element_id}"', html, f"missing id {element_id}")

    def test_favicon_and_reduced_motion_and_loading(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "style.css").read_text(encoding="utf-8")
        self.assertIn('rel="icon"', html)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn('id="loading"', html)
        self.assertIn("Loading", html)

    def test_js_has_zoom_budgets_truncation_and_cache(self):
        js = (WEB / "fractal.js").read_text(encoding="utf-8")
        for marker in ("Zoom in to", "Truncated:", "cache hit", "cache miss",
                       "depthBudget", "nodeBudget", "parentPath", "breadcrumb"):
            self.assertIn(marker, js, f"missing marker {marker!r} in fractal.js")

    def test_local_assets_referenced(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="style.css"', html)
        self.assertIn('src="fractal.js"', html)


if __name__ == "__main__":
    unittest.main()
