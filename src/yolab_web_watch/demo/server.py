"""A tiny static server for the offline demo and the test-suite.

It serves one "stage" directory at a time (``v1``, ``v2``…), sends a
content-hash ETag and answers ``If-None-Match`` with 304, so conditional
requests can be shown end to end without touching the internet. Only files that
exist in the stage directory are served (no path traversal).
"""

from __future__ import annotations

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        """Silence the default stderr access log."""

    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, DemoServer)  # noqa: S101 - narrowing for the type checker
        server.requests.append(f"GET {self.path}")
        name = urlsplit(self.path).path.lstrip("/") or "index.html"
        files = {p.name: p for p in server.stage_dir.iterdir() if p.is_file()}
        path = files.get(name)
        if path is None:
            self.send_error(404)
            return
        body = path.read_bytes()
        etag = '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        self.send_response(200)
        if path.name.endswith(".big5.html"):
            # No charset header: the page's <meta charset> has to be used.
            content_type = "text/html"
        else:
            content_type = _TYPES.get(path.suffix, "application/octet-stream")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(body)


class DemoServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, stage_dir: Path) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.stage_dir = stage_dir
        self.requests: list[str] = []
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def start(self) -> DemoServer:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()

    def __enter__(self) -> DemoServer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
