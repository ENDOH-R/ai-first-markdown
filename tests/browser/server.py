"""Serve one extracted distribution to the browser harnesses.

The harness passes port 0, so the OS picks a free port and no run can collide
with a leftover listener from the previous one. Before each stage can fail the
child records it — requested port, bound port, listening, or the exception — in
a JSON state file, together with its pid and elapsed time. The parent reads that
file and only starts Chrome after the listener answers the per-run probe path,
so an unrelated process that happens to hold the port is reported instead of
being mistaken for this server.
"""
import gzip
import http.server
import json
import os
import socketserver
import sys
import threading
import time
import traceback
import urllib.parse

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

ROOT = ""
LOG = ""
STATE = ""
PROBE = ""
STARTED = time.monotonic()


def log(line):
    if not LOG:
        return
    with _lock:
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def read_stage(path):
    """The stage already recorded, so a later report cannot hide the first one."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return ""
    return str(value.get("stage", "")) if isinstance(value, dict) else ""


def write_state(path, stage, **extra):
    """Record a startup stage for the parent, atomically and without raising.

    A missing or broken state file is itself a reportable fact, so this helper
    never masks the failure that is being recorded.
    """
    if not path:
        return
    payload = {"pid": os.getpid(), "stage": stage,
               "elapsed": round(time.monotonic() - STARTED, 4)}
    payload.update({key: value for key, value in extra.items() if value is not None})
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
        os.replace(temporary, path)
    except OSError:
        pass


def failure_record(state_path, message):
    """Record a startup failure without hiding the stage that explains it."""
    recorded = read_stage(state_path)
    if recorded.endswith("-failed"):
        return recorded
    write_state(state_path, "failed", error=message)
    return "failed"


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
        if PROBE and raw_path == "/__probe__/" + PROBE:
            # Only this child knows the token, so its answer identifies the run.
            body = ("ai1stmd-probe " + PROBE).encode()
            self.send_simple(200, body, "text/plain; charset=utf-8", head_only)
            return
        path = urllib.parse.unquote(raw_path)
        log("GET " + path)

        if path == "/project/offline.md":
            self.close_connection = True
            return

        if path.startswith("/slowdocs/") and path.endswith(".md"):
            # Phase 5A: a document that is still on its way when the reader
            # clears the search, so a cancellation has something to abort.
            time.sleep(2.5)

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

    def __init__(self, address, handler, state=""):
        self.state_path = state
        super().__init__(address, handler)

    def server_bind(self):
        write_state(self.state_path, "bind", port=self.server_address[1])
        try:
            # HTTPServer.server_bind asks the resolver for the bound address's
            # FQDN once the TCP bind has already succeeded. On macOS that lookup
            # can stall for the resolver timeout, so bind directly and keep the
            # numeric loopback address this harness actually needs.
            socketserver.TCPServer.server_bind(self)
        except OSError as error:
            write_state(self.state_path, "bind-failed",
                        error=f"{type(error).__name__}: {error}")
            raise
        self.server_name, self.server_port = self.server_address[:2]
        write_state(self.state_path, "bound", port=self.server_port)

    def server_activate(self):
        try:
            super().server_activate()
        except OSError as error:
            write_state(self.state_path, "listen-failed",
                        error=f"{type(error).__name__}: {error}")
            raise
        write_state(self.state_path, "listening", port=self.server_address[1])


def main(argv):
    """Serve `argv[0]` and report the startup stages on `argv[3]`.

    argv: root log [port] [state-file] [probe-token]
    """
    global ROOT, LOG, STATE, PROBE
    if len(argv) < 2:
        print("usage: server.py <root> <log> [port] [state] [probe]", file=sys.stderr)
        return 2
    ROOT = os.path.abspath(argv[0])
    LOG = os.path.abspath(argv[1])
    port = int(argv[2]) if len(argv) > 2 and argv[2] else 0
    STATE = os.path.abspath(argv[3]) if len(argv) > 3 and argv[3] else ""
    PROBE = argv[4] if len(argv) > 4 else ""
    try:
        server = Server(("127.0.0.1", port), Handler, STATE)
    except OSError as error:
        message = (f"cannot serve {ROOT} on 127.0.0.1:{port}: "
                   f"{type(error).__name__}: {error}")
        print(message, file=sys.stderr)
        # Keep a stage-specific record (bind-failed, listen-failed) when there is
        # one: it names where the startup stopped.
        failure_record(STATE, message)
        return 1
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.exit(1)
