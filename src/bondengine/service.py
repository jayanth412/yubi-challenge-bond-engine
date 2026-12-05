"""Batch (process pool) and HTTP front ends over the pure pricing function."""

from __future__ import annotations

import json
import multiprocessing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .api import price_request
from .errors import PricingError

MAX_BODY = 1 << 20


def _reject_constant(name: str):
    raise PricingError(f"non-finite number {name} is not allowed")


def handle_json(text: str) -> tuple[int, str]:
    """Never raises: every failure becomes a structured error."""
    try:
        request = json.loads(text, parse_constant=_reject_constant)
        return 200, json.dumps(price_request(request), sort_keys=True, allow_nan=False)
    except (PricingError, json.JSONDecodeError, RecursionError) as exc:
        return 400, json.dumps({"error": str(exc)})
    except (ArithmeticError, TypeError, ValueError, KeyError) as exc:
        return 422, json.dumps({"error": f"cannot price request: {type(exc).__name__}"})


def _line(text: str) -> str:
    return handle_json(text)[1]


def price_lines(lines: list[str], workers: int = 1) -> list[str]:
    """Price JSON lines. Output order and bytes do not depend on `workers`."""
    if workers <= 1:
        return [_line(x) for x in lines]
    with multiprocessing.Pool(workers) as pool:
        return pool.map(_line, lines, chunksize=max(len(lines) // (workers * 8), 1))


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # drop clients that stall mid-request

    def _send(self, status: int, body: str) -> None:
        payload = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, '{"status": "ok"}')
        else:
            self._send(404, '{"error": "not found"}')

    def do_POST(self) -> None:
        if self.path != "/price":
            return self._send(404, '{"error": "not found"}')
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._send(411, '{"error": "Content-Length required"}')
        if not 0 < length <= MAX_BODY:
            return self._send(413, '{"error": "body size out of range"}')
        try:
            text = self.rfile.read(length).decode("utf-8")
        except UnicodeDecodeError:
            return self._send(400, '{"error": "body must be UTF-8"}')
        self._send(*handle_json(text))

    def log_message(self, *args) -> None:
        pass


def serve(host: str, port: int) -> None:
    with ThreadingHTTPServer((host, port), Handler) as server:
        print(f"listening on http://{host}:{server.server_address[1]}", flush=True)
        server.serve_forever()
