"""A tiny stand-in Studio app for testing the gateway: it answers every request under
/echo/ with the X-Studio-* headers it received, as JSON. Standard library only.

    python tools/echo_app.py --port 9009
    studiohub register-app --manifest tools/echo.manifest.json --upstream http://127.0.0.1:9009 --all
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


MANIFEST = json.loads((Path(__file__).parent / "echo.manifest.json").read_text())
VERSION = MANIFEST["version"]
BROKEN = False


class Echo(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: object) -> None:
        data = json.dumps(payload, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _answer(self) -> None:
        if self.path == "/_studio/health":
            return self._json(500 if BROKEN else 200, {"status": "broken" if BROKEN else "ok", "version": VERSION})
        if self.path == "/_studio/manifest":
            return self._json(200, {**MANIFEST, "version": VERSION})
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode(errors="replace") if length else ""
        payload = {
            "version": VERSION,
            "method": self.command,
            "path": self.path,
            "studio": {k: v for k, v in self.headers.items() if k.lower().startswith("x-studio-")},
            "body": body,
        }
        self._json(200, payload)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

    def log_message(self, format: str, *args: object) -> None:  # quiet
        pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9009)
    parser.add_argument("--version", help="Pretend to be this version (for runner tests)")
    parser.add_argument("--broken", action="store_true", help="Fail health checks (for rollback tests)")
    args = parser.parse_args()
    global VERSION, BROKEN
    VERSION = args.version or VERSION
    BROKEN = args.broken
    ThreadingHTTPServer((args.host, args.port), Echo).serve_forever()


if __name__ == "__main__":
    main()
