"""
Capacity experiment service.

Simulates a request with a fixed processing time. Each request sleeps for
WORK_MS milliseconds — sleep releases Python's GIL so all WORKERS slots run
truly in parallel (unlike a CPU burn loop).

A semaphore limits concurrent workers to WORKERS slots. Requests that cannot
acquire a slot within the SLA timeout (4× service time) return 503, so failures
only appear when the queue backs up under genuine overload.

Environment variables:
  WORK_MS   Processing time per request in milliseconds (default 100)
  WORKERS   Max concurrent requests (default 4)
  PORT      Listening port (default 8000)
"""
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORK_MS  = float(os.getenv("WORK_MS", "100"))
WORKERS  = int(os.getenv("WORKERS", "4"))
_sem     = threading.Semaphore(WORKERS)
_timeout = WORK_MS / 1000.0 * 4.0  # SLA: wait up to 4× service time before 503


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self._send(200, b"ok")
            return

        acquired = _sem.acquire(blocking=True, timeout=_timeout)
        if not acquired:
            self._send(503, b"overloaded")
            return
        try:
            time.sleep(WORK_MS / 1000.0)
            pod  = os.getenv("POD_NAME",  "unknown")
            node = os.getenv("NODE_NAME", "unknown")
            body = (
                f'{{"pod":"{pod}","node":"{node}",'
                f'"work_ms":{WORK_MS},"workers":{WORKERS}}}\n'
            ).encode()
            self._send(200, body, "application/json")
        finally:
            _sem.release()

    def _send(self, code: int, body: bytes, ctype: str = "text/plain") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # silence access log


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    print(f"capacity-service  WORK_MS={WORK_MS}  WORKERS={WORKERS}  "
          f"PORT={port}  SLA_timeout={_timeout:.3f}s")
    ThreadingHTTPServer(("", port), Handler).serve_forever()
