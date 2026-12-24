"""The status page: a localhost HTTP server over the same snapshot `factory status` prints.

GET  /            the page (ui.html)
GET  /api/state   the snapshot as JSON
POST /api/answer  {"id": ..., "option": ..., "answer": ...} (an option, words, or both) -> writes the answer to disk
                  for control's inbox, as given on the status page

It holds no state of its own; every request reads the files again (the plans too: `Config.fresh`).
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, questions, state

PAGE = Path(__file__).with_name("ui.html")


def make_handler(cfg: config.Config):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data) -> None:
            self._send(code, json.dumps(data, default=str).encode(), "application/json")

        def do_GET(self):
            from .cli import snapshot

            if self.path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path.startswith("/api/state"):
                self._json(200, snapshot(cfg.fresh(), all_sessions="all=1" in self.path))
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/api/answer":
                return self._send(404, b"not found", "text/plain")
            # Only this page may post: a browser sends Origin on cross-site requests.
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            if origin and origin.split("//", 1)[-1] != host:
                return self._json(403, {"error": "cross-origin post refused"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                ask_id, words, option = str(body["id"]), str(body.get("answer") or ""), body.get("option")
            except (ValueError, KeyError, AttributeError, TypeError):
                return self._json(400, {"error": "need id, and an option or an answer"})
            if not words.strip() and option is None:
                return self._json(400, {"error": "empty answer"})
            view = cfg.fresh()
            try:
                rec = state.answer_ask(view, state.sessions(view, screens=False), ask_id, words=words,
                                       option=None if option is None else str(option), source=questions.STATUS_PAGE)
            except state.AskError as exc:
                return self._json(409 if exc.state else 404, {"error": str(exc), "state": exc.state})
            self._json(200, rec)

    return Handler


def serve(cfg: config.Config, host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(cfg))
    print(f"factory {cfg.name}: http://{host}:{port}/  (Ctrl-C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
