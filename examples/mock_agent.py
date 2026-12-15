"""Minimal policy for integration tests. It always declares completion."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json


class Handler(BaseHTTPRequestHandler):
    def send(self, result, status=200):
        body = json.dumps(result).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.send({"ok": True})
        else:
            self.send_error(404)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path not in ("/reset", "/act", "/close"):
            return self.send_error(404)
        try:
            self.send(self.server.policy(self.path, req))
        except Exception as exc:
            self.log_error("%s", type(exc).__name__)
            self.send({"error": "policy failed"}, 500)


def serve(policy):
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    with ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler) as server:
        server.policy = policy
        server.serve_forever()


if __name__ == "__main__":
    serve(lambda path, req: {"action": "COMPLETE"} if path == "/act" else {"ok": True})
