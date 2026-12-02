"""The map-matching service Dawarich talks to.

Speaks the same three endpoints as Atlas, so `MapMatching::Atlas::Client` in the
Dawarich fork can point `ATLAS_URL` at this and work unchanged:

    POST /api/v1/map-match
    GET  /api/v1/health
    GET  /api/v1/version

Standard library only. Run with `python -m mapmatch.service.app`.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from mapmatch.engine.api import ENGINE_VERSION

from . import adapter, contract, health

LOG = logging.getLogger("mapmatch.service")

DEFAULT_PORT = 8480
DEFAULT_HOST = "0.0.0.0"
DEFAULT_MAX_POINTS = 10_000
DEFAULT_CONCURRENCY = 4
RETRY_AFTER_S = 1


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        LOG.warning("%s=%r is not a number, using %d", name, raw, default)
        return default
    return value if value > 0 else default


class ServiceHandler(BaseHTTPRequestHandler):
    """One request in, one JSON envelope out."""

    server_version = f"mapmatch/{ENGINE_VERSION}"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    semaphore: threading.BoundedSemaphore = threading.BoundedSemaphore(DEFAULT_CONCURRENCY)
    max_points: int = DEFAULT_MAX_POINTS

    # ------------------------------------------------------------------ verbs

    def do_GET(self) -> None:  # noqa: N802 - the name is the HTTP verb
        path = self._path()
        started = time.monotonic()
        try:
            if path == "/api/v1/health":
                self._json(200, contract.envelope(health.health(), self._stamp()))
            elif path == "/api/v1/version":
                self._json(200, contract.envelope(health.version(), self._stamp()))
            elif path in ("/", "/healthz"):
                # A bare ping for container checks that do not know the API.
                self._json(200, contract.envelope({"status": "ok"}, self._stamp()))
            else:
                self._json(404, contract.error_body("not_found", "no such endpoint"))
        finally:
            self._access("GET", path, started)

    def do_POST(self) -> None:  # noqa: N802 - the name is the HTTP verb
        path = self._path()
        started = time.monotonic()
        points = 0
        mode = ""
        code = ""
        try:
            if path not in ("/api/v1/map-match", "/api/v1/detect-modes"):
                self._json(404, contract.error_body("not_found", "no such endpoint"))
                return

            body = self._body()
            if not self.semaphore.acquire(blocking=False):
                raise contract.Busy("every map-matching worker is busy")

            try:
                request = contract.parse_match_request(body, self.max_points)
                points = len(request.points)
                mode = request.mode
                if path == "/api/v1/detect-modes":
                    detected = adapter.detect_modes(request)
                    self._json(200, contract.envelope(detected, self._stamp()))
                    return

                outcome = adapter.match(request)
            finally:
                self.semaphore.release()

            if request.format == "polyline6":
                data: dict[str, Any] = {
                    "summary": outcome.summary,
                    "stats": outcome.stats,
                    "segments": [
                        {"summary": part["summary"],
                         "shape": contract.encode_polyline6(
                             [[lat, lon] for lon, lat in part["geometry"]["coordinates"]])}
                        for part in outcome.segments
                    ],
                    "shape_format": "valhalla_encoded_polyline6",
                    "engine": outcome.diagnostics,
                }
            else:
                data = {
                    "geometry": outcome.geometry,
                    "summary": outcome.summary,
                    "segments": outcome.segments,
                    "stats": outcome.stats,
                    "engine": outcome.diagnostics,
                }

            self._json(200, contract.envelope(data, adapter.meta(request, self.max_points)))
        except contract.ServiceError as exc:
            code = exc.code
            self._json(exc.status, exc.body(), retry_after=RETRY_AFTER_S if isinstance(exc, contract.Busy) else None)
        except Exception as exc:  # noqa: BLE001 - never let one request kill the server
            # The class name only: a message from deep in the engine or the map
            # server can carry coordinates or a trace.
            code = "internal_error"
            LOG.error("unhandled %s", type(exc).__name__)
            self._json(500, contract.error_body(code, "the map matching service failed"))
        finally:
            self._access("POST", path, started, points=points, mode=mode, code=code)

    # --------------------------------------------------------------- plumbing

    def _path(self) -> str:
        path = urlsplit(self.path).path
        return path.rstrip("/") or "/"

    def _body(self) -> Any:
        length = self.headers.get("Content-Length")
        if length is None:
            raise contract.InvalidRequest("the request needs a Content-Length")
        try:
            size = int(length)
        except ValueError:
            raise contract.InvalidRequest("Content-Length is not a number") from None
        if size < 0:
            raise contract.InvalidRequest("Content-Length is negative")
        if size > contract.MAX_BODY_BYTES:
            self.close_connection = True
            raise contract.PayloadTooLarge(
                f"the request body is larger than {contract.MAX_BODY_BYTES} bytes")
        raw = self.rfile.read(size) if size else b""
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise contract.InvalidRequest("the request body is not valid JSON") from None

    def _json(self, status: int, payload: dict[str, Any], retry_after: int | None = None) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if retry_after is not None:
            self.send_header("Retry-After", str(retry_after))
        self.end_headers()
        self.wfile.write(body)

    def _stamp(self) -> dict[str, Any]:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return {"timestamp": now, "engine": ENGINE_VERSION}

    def _access(self, method: str, path: str, started: float, **extra: Any) -> None:
        fields = " ".join(f"{key}={value}" for key, value in extra.items() if value)
        took = (time.monotonic() - started) * 1000.0
        LOG.info("%s %s %s %.0fms%s", method, path, self._status, took, f" {fields}" if fields else "")

    # BaseHTTPRequestHandler logs the path and status itself; ours carries the
    # numbers that matter for matching, and nothing that could hold a trace.
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        self._status = code

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002 - the base name
        LOG.warning("http error %s", format % args)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base name
        return

    _status: int | str = "-"


def build_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 max_points: int = DEFAULT_MAX_POINTS,
                 concurrency: int = DEFAULT_CONCURRENCY,
                 configure_engine: bool = True) -> ThreadingHTTPServer:
    """Build the server without starting it. `port=0` picks a free one."""
    if configure_engine:
        adapter.configure(
            valhalla_url=os.environ.get("VALHALLA_URL"),
            ground_pmtiles=os.environ.get("MAPMATCH_GROUND_PMTILES") or None,
        )

    handler = type("BoundServiceHandler", (ServiceHandler,), {
        "semaphore": threading.BoundedSemaphore(max(1, concurrency)),
        "max_points": max(1, max_points),
    })

    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def _rail_dirs() -> list[str]:
    """Extra directories to read railway networks from (comma separated)."""
    raw = os.environ.get("MAPMATCH_RAIL_DIRS", "")
    return [part.strip() for part in raw.split(",") if part.strip()]


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("MAPMATCH_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    host = os.environ.get("MAPMATCH_HOST", DEFAULT_HOST)
    port = _env_int("MAPMATCH_PORT", DEFAULT_PORT)
    max_points = _env_int("MAP_MATCH_MAX_POINTS", DEFAULT_MAX_POINTS)
    concurrency = _env_int("MAP_MATCH_CONCURRENCY", DEFAULT_CONCURRENCY)

    adapter.configure(
        valhalla_url=os.environ.get("VALHALLA_URL"),
        ground_pmtiles=os.environ.get("MAPMATCH_GROUND_PMTILES") or None,
    )
    adapter.configure_rail(*_rail_dirs())

    server = build_server(host, port, max_points, concurrency, configure_engine=False)
    LOG.info("mapmatch %s listening on %s:%d (max_points=%d, concurrency=%d, valhalla=%s)",
             ENGINE_VERSION, host, port, max_points, concurrency,
             adapter.valhalla.base_url())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
