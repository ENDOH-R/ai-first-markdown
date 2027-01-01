import contextlib
import fcntl
import json
import os
import subprocess
import threading
import time

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# `--remote-debugging-pipe` gives Chrome exactly fd 3 (reads) and fd 4 (writes).
DEBUGGING_FDS = (3, 4)
# Platform descriptors are parked above this number so a new pipe can never
# collide with the debugging fds.
PARKED_FD = 20


def high_pipe():
    """A pipe whose ends are parked above fd 4, with the low fds released."""
    low_read, low_write = os.pipe()
    read_fd = fcntl.fcntl(low_read, fcntl.F_DUPFD, PARKED_FD)
    write_fd = fcntl.fcntl(low_write, fcntl.F_DUPFD, PARKED_FD)
    os.close(low_read)
    os.close(low_write)
    # F_DUPFD clears close-on-exec; keep the parked ends out of other children.
    os.set_inheritable(read_fd, False)
    os.set_inheritable(write_fd, False)
    return read_fd, write_fd


@contextlib.contextmanager
def debugging_fds(read_fd, write_fd):
    """Expose Chrome's pipe on fd 3 and 4 without destroying the caller's fds.

    Any descriptor the parent already held on those numbers is moved aside and
    restored afterwards. Previously they were overwritten and then closed, so an
    unrelated pipe (for example a server's stderr) failed later with EBADF.

    The inheritable flag is part of that state: `os.dup2` defaults to an
    inheritable target, so a descriptor the caller had marked close-on-exec came
    back inheritable. Both the descriptor and its original flag are recorded and
    restored, on the normal and the exceptional exit path, while fd 3 and 4 stay
    inheritable for the `Popen` that hands them to Chrome.
    """
    parked = {}
    inheritability = {}
    for target in DEBUGGING_FDS:
        try:
            fcntl.fcntl(target, fcntl.F_GETFD)
        except OSError:
            continue
        inheritability[target] = os.get_inheritable(target)
        spare = fcntl.fcntl(target, fcntl.F_DUPFD, PARKED_FD)
        os.set_inheritable(spare, inheritability[target])
        parked[target] = spare
    try:
        os.dup2(read_fd, DEBUGGING_FDS[0])
        os.dup2(write_fd, DEBUGGING_FDS[1])
        os.set_inheritable(DEBUGGING_FDS[0], True)
        os.set_inheritable(DEBUGGING_FDS[1], True)
        yield
    finally:
        for target in DEBUGGING_FDS:
            try:
                os.close(target)
            except OSError:
                pass
        for target, spare in parked.items():
            os.dup2(spare, target, inheritable=inheritability[target])
            os.close(spare)


class CDPError(RuntimeError):
    pass


class Browser:
    def __init__(self, user_data_dir, extra_args=()):
        self.parent_r = None
        self.pipe_out = None  # parent -> child (fd 3)
        self.pipe_in = None   # child -> parent (fd 4)

        child_read, self.parent_write = high_pipe()
        self.parent_read, child_write = high_pipe()
        args = [
            CHROME,
            "--headless=new",
            "--remote-debugging-pipe",
            "--user-data-dir=" + user_data_dir,
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-sync",
            "--disable-features=Translate,MediaRouter,OptimizationHints",
            "--metrics-recording-only",
            "--window-size=1280,900",
            "about:blank",
        ] + list(extra_args)

        # Chrome must inherit the pipe as fd 3/4. The swap lasts only for the
        # spawn, so descriptors owned by this process survive unchanged.
        try:
            with debugging_fds(child_read, child_write):
                self.proc = subprocess.Popen(
                    args,
                    pass_fds=DEBUGGING_FDS,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        finally:
            os.close(child_read)
            os.close(child_write)

        self.buffer = b""
        self.next_id = 0
        self.responses = {}
        self.events = []
        self.cond = threading.Condition()
        self.closed = False
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.reader.start()

    def _read_loop(self):
        while True:
            try:
                chunk = os.read(self.parent_read, 65536)
            except OSError:
                chunk = b""
            if not chunk:
                with self.cond:
                    self.closed = True
                    self.cond.notify_all()
                return
            self.buffer += chunk
            while b"\0" in self.buffer:
                raw, self.buffer = self.buffer.split(b"\0", 1)
                if not raw.strip():
                    continue
                message = json.loads(raw.decode("utf-8", "replace"))
                with self.cond:
                    if "id" in message:
                        self.responses[message["id"]] = message
                    else:
                        self.events.append(message)
                    self.cond.notify_all()

    def send(self, method, params=None, session_id=None):
        with self.cond:
            self.next_id += 1
            ident = self.next_id
        message = {"id": ident, "method": method, "params": params or {}}
        if session_id:
            message["sessionId"] = session_id
        os.write(self.parent_write, json.dumps(message).encode() + b"\0")
        return ident

    def call(self, method, params=None, session_id=None, timeout=30.0):
        ident = self.send(method, params, session_id)
        deadline = time.time() + timeout
        with self.cond:
            while ident not in self.responses:
                if self.closed:
                    raise CDPError("browser pipe closed during " + method)
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise CDPError("timeout waiting for " + method)
                self.cond.wait(remaining)
            message = self.responses.pop(ident)
        if "error" in message:
            raise CDPError(method + ": " + json.dumps(message["error"]))
        return message.get("result", {})

    def wait_event(self, method, timeout=30.0, predicate=None, session_id=None):
        deadline = time.time() + timeout
        with self.cond:
            while True:
                for index, event in enumerate(self.events):
                    if event.get("method") != method:
                        continue
                    if session_id and event.get("sessionId") != session_id:
                        continue
                    if predicate and not predicate(event.get("params", {})):
                        continue
                    return self.events.pop(index).get("params", {})
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise CDPError("timeout waiting for event " + method)
                self.cond.wait(min(remaining, 0.25))

    def take_events(self, method):
        with self.cond:
            taken = [e for e in self.events if e.get("method") == method]
            self.events = [e for e in self.events if e.get("method") != method]
        return taken

    def open_page(self):
        target = self.call("Target.createTarget", {"url": "about:blank"})
        attached = self.call(
            "Target.attachToTarget",
            {"targetId": target["targetId"], "flatten": True},
        )
        session = attached["sessionId"]
        self.call("Page.enable", {}, session)
        self.call("Runtime.enable", {}, session)
        self.call("Network.enable", {}, session)
        return session

    def navigate(self, session, url, timeout=40.0):
        result = self.call("Page.navigate", {"url": url}, session)
        if result.get("errorText"):
            raise CDPError("navigate: " + result["errorText"])
        self.wait_event("Page.loadEventFired", timeout, session_id=session)

    def evaluate(self, session, expression, timeout=40.0):
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": True,
                "returnByValue": True,
                "userGesture": True,
            },
            session,
            timeout=timeout,
        )
        if result.get("exceptionDetails"):
            raise CDPError("evaluate: " + json.dumps(result["exceptionDetails"])[:800])
        return result.get("result", {}).get("value")

    def close(self):
        try:
            self.call("Browser.close", {}, timeout=5)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
        try:
            os.close(self.parent_write)
        except OSError:
            pass
        try:
            os.close(self.parent_read)
        except OSError:
            pass
