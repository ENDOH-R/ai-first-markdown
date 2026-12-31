import json
import os
import subprocess
import threading
import time

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


class CDPError(RuntimeError):
    pass


class Browser:
    def __init__(self, user_data_dir, extra_args=()):
        self.parent_r = None
        self.pipe_out = None  # parent -> child (fd 3)
        self.pipe_in = None   # child -> parent (fd 4)
        import fcntl

        child_read, parent_write = os.pipe()
        parent_read, child_write = os.pipe()
        # Move everything above fd 4, then expose exactly fd 3 (child -> parent
        # direction is reversed: Chrome reads fd 3 and writes fd 4) so that
        # --remote-debugging-pipe finds the descriptors it expects.
        child_read = fcntl.fcntl(child_read, fcntl.F_DUPFD, 20)
        parent_write = fcntl.fcntl(parent_write, fcntl.F_DUPFD, 20)
        parent_read = fcntl.fcntl(parent_read, fcntl.F_DUPFD, 20)
        child_write = fcntl.fcntl(child_write, fcntl.F_DUPFD, 20)
        os.dup2(child_read, 3)
        os.dup2(child_write, 4)
        os.close(child_read)
        os.close(child_write)
        os.set_inheritable(3, True)
        os.set_inheritable(4, True)
        self.parent_write = parent_write
        self.parent_read = parent_read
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

        self.proc = subprocess.Popen(
            args,
            pass_fds=(3, 4),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(3)
        os.close(4)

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
