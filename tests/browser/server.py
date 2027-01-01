import gzip
import http.server
import os
import sys
import threading
import time
import urllib.parse

ROOT = os.path.abspath(sys.argv[1])
LOG = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3])


TYPES = {
    ".html": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".json": "application/json",
}

_lock = threading.Lock()


def log(line):
    with _lock:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_HEAD(self):
        self.handle_request(head_only=True)

    def do_GET(self):
        self.handle_request(head_only=False)

    def handle_request(self, head_only):
        raw_path = urllib.parse.urlsplit(self.path).path
        path = urllib.parse.unquote(raw_path)
        log("GET " + path)

        if path == "/project/offline.md":
            self.close_connection = True
            return

        if path == "/slownav/llms.txt":
            # Phase 4C: a slow index must arrive after the article, not hold it.
            time.sleep(6.0)
        elif path == "/slowimg/assets/flow.svg":
            # Phase 4D修正（R4）: an image above a heading that arrives late.
            time.sleep(1.5)
        elif path == "/slow/viewer/ai1stmd_bg.wasm":
            time.sleep(10.0)
        elif path == "/stalled/viewer/ai1stmd_bg.wasm":
            # Return a valid WASM response after the viewer's startup deadline.
            time.sleep(18.0)

        if path.endswith("/redirect.md"):
            body = b"redirecting"
            target = path[: -len("redirect.md")] + "docs/next.md"
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)
            return

        name = path.lstrip("/")
        if name == "" or name.endswith("/"):
            name += "index.html"
        target = os.path.abspath(os.path.join(ROOT, name))
        if not target.startswith(ROOT + os.sep) or not os.path.isfile(target):
            self.send_simple(404, b"not found", "text/plain; charset=utf-8", head_only)
            return
        with open(target, "rb") as handle:
            body = handle.read()
        ext = os.path.splitext(target)[1].lower()
        self.send_simple(200, body, TYPES.get(ext, "application/octet-stream"), head_only)

    def send_simple(self, status, body, content_type, head_only):
        self.send_response(status)
        if self.path.endswith("/gzip-ok.md") or self.path.endswith("/gzip-over.md"):
            level = 0 if self.path.endswith("/gzip-ok.md") else 6
            body = gzip.compress(body, compresslevel=level)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)
        log("DONE " + urllib.parse.urlsplit(self.path).path)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    Server(("127.0.0.1", PORT), Handler).serve_forever()
