import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import capture
import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("CAPTURE_REAL_BROWSER") != "1",
    reason="set CAPTURE_REAL_BROWSER=1 to exercise real Playwright/Chromium",
)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b'<html><body><h1 id="ready">Capture works</h1></body></html>')


def test_real_capture():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        url = capture.validate_url(f"http://127.0.0.1:{server.server_port}/")
        png = capture.capture_png(url)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(png) > 500
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
