"""Local server for the demo page that never caches, so you always see the latest page and data.

    python site/serve.py            # then open the address it prints (it also opens your browser)
    python site/serve.py 8800       # different port
    python site/serve.py --no-open  # do not open a browser tab
"""
from __future__ import annotations

import http.server
import socketserver
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARGS = [a for a in sys.argv[1:] if not a.startswith('--')]
OPEN_BROWSER = '--no-open' not in sys.argv[1:]
PORT = int(ARGS[0]) if ARGS else 8765


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT), **k)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    def do_GET(self):
        if self.path.startswith("/favicon.ico"):     # no icon file; answer quietly instead of logging a 404
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()

    def log_message(self, fmt, *args):               # keep the terminal quiet; errors still show
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


if __name__ == "__main__":
    try:
        srv = Server(("", PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is already in use. Close the old server, or run: python site/serve.py {PORT + 1}")
    url = f"http://localhost:{PORT}/site/index.html"
    print(f"Serving the demo (no cache): {url}\nPress Ctrl+C to stop.")
    if OPEN_BROWSER:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
