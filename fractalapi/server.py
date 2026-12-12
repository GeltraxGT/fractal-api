"""Stdlib HTTP server for the fractal API.

No auth, localhost research example — do not expose this as-is.

Routes:
- ``GET /api/<path>?depth=N&node_budget=M`` -> fractal representation JSON
- ``GET /flat/<path>`` -> flat representation JSON
- ``GET /stats`` -> ``api.stats()``

Unknown path -> 404 JSON ``{"error": ...}``; bad budget / bad path -> 400 JSON.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .core import normalise_path


def _parse_int_param(query: dict, name: str, default):
    values = query.get(name)
    if not values:
        return default
    raw = values[0]
    try:
        # Reject floats/exponents that int() would also reject, and keep
        # things like "1.0" a clean 400 rather than a silent truncation.
        return int(raw, 10)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer") from None


def make_server(api, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """Create (but do not start) an HTTP server serving ``api``.

    ``port=0`` binds an ephemeral port; read it back from
    ``server.server_address[1]``.
    """

    class Handler(BaseHTTPRequestHandler):
        server_version = "FractalAPI/0.1"

        def log_message(self, format, *args):  # keep test/CLI output clean
            pass

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = unquote(parsed.path)
            query = parse_qs(parsed.query)
            try:
                if route == "/stats":
                    self._send_json(200, api.stats())
                elif route == "/" or route == "":
                    self._send_json(200, {
                        "service": "fractal-api",
                        "links": {"api": "/api?depth=1", "flat": "/flat",
                                  "stats": "/stats"},
                    })
                elif route == "/api" or route.startswith("/api/"):
                    path = normalise_path(route[len("/api"):])
                    depth = _parse_int_param(query, "depth", 1)
                    node_budget = _parse_int_param(query, "node_budget", None)
                    self._send_json(
                        200, api.represent(path, depth=depth, node_budget=node_budget)
                    )
                elif route == "/flat" or route.startswith("/flat/"):
                    path = normalise_path(route[len("/flat"):])
                    self._send_json(200, api.flat(path))
                else:
                    self._send_json(404, {"error": f"unknown route: {route}"})
            except KeyError as exc:
                self._send_json(404, {"error": f"unknown path segment: {exc.args[0]}"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})

        def _method_not_allowed(self) -> None:
            self._send_json(405, {"error": "method not allowed"})

        do_POST = _method_not_allowed
        do_PUT = _method_not_allowed
        do_PATCH = _method_not_allowed
        do_DELETE = _method_not_allowed

    return ThreadingHTTPServer((host, port), Handler)


def serve(api, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve ``api`` forever (until interrupted)."""
    server = make_server(api, host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
