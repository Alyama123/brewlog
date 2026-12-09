"""Testserver ohne Abhängigkeiten.

Spricht dasselbe /api/sync wie der FastAPI-Server und nutzt dieselbe
Zusammenführung aus brewlog/sync.py. Gedacht zum Prüfen des App-Clients, wenn
weder Docker noch FastAPI zur Verfügung stehen.

    BREWLOG_API_KEY=test BREWLOG_DB=/tmp/t.db python3 tests/devserver.py 8000

Für den Produktivbetrieb ist der FastAPI-Server im Docker gedacht - dieser hier
kann kein HTTPS, keine Web-UI und verträgt keine parallelen Zugriffe.
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brewlog import db  # noqa: E402
from brewlog.sync import apply_all, collect_changes  # noqa: E402

API_KEY = os.environ.get("BREWLOG_API_KEY", "test")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/sync":
            return self._send(404, {"detail": "unbekannter Pfad"})
        if self.headers.get("X-API-Key") != API_KEY:
            return self._send(401, {"detail": "Ungültiger API-Key"})

        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        since = int(payload.get("since") or 0)

        conn = db.get_connection()
        conn.execute("BEGIN")
        try:
            outgoing = collect_changes(conn, since)
            applied = apply_all(conn, payload.get("changes") or {})
            conn.execute("COMMIT")
        except Exception as exc:  # pragma: no cover
            conn.execute("ROLLBACK")
            return self._send(500, {"detail": str(exc)})

        self._send(200, {
            "serverTime": db.now_millis(),
            "applied": applied,
            "changes": outgoing,
        })

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("  [server] " + fmt % args + "\n")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    db.init_db()
    print(f"Testserver auf 0.0.0.0:{port}, Datenbank {db.DB_PATH}")
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()
