"""Minimal HTTP service for fault-injection experiments."""
import os
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
            return
        pod  = os.getenv("POD_NAME",  "unknown")
        node = os.getenv("NODE_NAME", "unknown")
        body = f'{{"pod":"{pod}","node":"{node}"}}\n'.encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # silence access log


if __name__ == "__main__":
    HTTPServer(("", int(os.getenv("PORT", 8000))), Handler).serve_forever()
