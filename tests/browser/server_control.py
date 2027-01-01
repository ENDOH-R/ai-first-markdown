"""Start the loopback static server and prove it is the process we started.

The Japanese and English checks ran back to back on one fixed port and treated
any TCP accept as "ready": `socket.create_connection` discarded its `OSError`
and the child's exit code was never read. When the English run failed about 15
seconds after the Japanese one, the only evidence was
`static server unavailable on 127.0.0.1:18742: no diagnostic output`.

The contract is now explicit.

* The child binds `127.0.0.1` port 0, so the OS picks a free port.
* The child records every startup stage (`bind`, `bound`, `listening`, failure)
  with its own pid and elapsed time in a small JSON state file.
* The parent passes a per-run probe token, waits for `listening`, and only then
  starts Chrome after the listener answers `GET /__probe__/<token>` with
  `ai1stmd-probe <token>`. A leftover process on that port cannot answer it, so
  a stale listener is reported instead of silently being used.
* A failure names the stage, the child's exit code, the last connection error,
  the elapsed time and the tail of the child's stderr.

The parent keeps no pipe or duplicate handle open: `cdp.Browser` needs fd 3 and
4 for the DevTools pipe, and a piped server handle used to be closed there.
"""
import http.client
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE / "server.py"
PROBE_PATH = "/__probe__/"
PROBE_BODY = "ai1stmd-probe {token}"
TAIL_LINES = 6
# How long a child that reported a terminal failure may take to actually
# exit before the readiness report stops waiting for its exit code.
EXIT_GRACE = 1.0


class StartupError(RuntimeError):
    """The server did not become ready; the message carries the evidence."""


class Child:
    """A Popen handle plus the port the OS chose and the stage state file."""

    def __init__(self, process, state_path, log_path, probe):
        self.process = process
        self.state_path = Path(state_path)
        self.log_path = Path(log_path)
        self.probe = probe
        self.port = None
        self.started = time.monotonic()

    # The Popen surface the harnesses already use.
    @property
    def stdout(self):
        return self.process.stdout

    @property
    def stderr(self):
        return self.process.stderr

    @property
    def pid(self):
        return self.process.pid

    @property
    def returncode(self):
        return self.process.returncode

    def poll(self):
        return self.process.poll()

    def terminate(self):
        self.process.terminate()

    def kill(self):
        self.process.kill()

    def wait(self, timeout=None):
        return self.process.wait(timeout=timeout)

    @property
    def origin(self):
        if self.port is None:
            raise StartupError("static server port is unknown before wait_ready")
        return f"http://127.0.0.1:{self.port}"

    def url(self, path=""):
        return self.origin + path


def start(root, requests, diagnostics, *, port=0, probe=None, script=None, env=None):
    """Launch the static server for one extracted site and return its handle.

    `port=0` lets the OS choose; `script` exists so a regression test can drive
    the readiness protocol with a fake child instead of a real listener.
    """
    requests = Path(requests)
    diagnostics = Path(diagnostics)
    requests.write_bytes(b"")
    diagnostics.write_bytes(b"")
    state = diagnostics.with_name(diagnostics.stem + ".state")
    token = probe if probe is not None else secrets.token_hex(8)
    # The log lives in the child only; see the descriptor note in the module
    # docstring and tests/test_browser_fds.py.
    with open(diagnostics, "wb") as log:
        process = subprocess.Popen(
            [sys.executable, str(script or SERVER), str(root), str(requests),
             str(port), str(state), token],
            stdout=subprocess.DEVNULL,
            stderr=log,
            env=env,
        )
    return Child(process, state, diagnostics, token)


def read_state(path):
    """The last stage the child recorded, or None if it has not written one."""
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def check_probe(body, token):
    """Whether a probe response came from this run's child."""
    if body is None:
        return False, "no probe body"
    text = body.decode("utf-8", "replace").strip()
    expected = PROBE_BODY.format(token=token)
    if text != expected:
        return False, "unexpected probe body: " + text[:80]
    return True, text


def probe_http(port, token, timeout=1.0):
    """Ask the listener on `port` for this run's token. Returns (ok, detail).

    An address with nothing behind it fails with `OSError`; a peer that answers
    with something that is not HTTP fails with `BadStatusLine`, which is an
    `http.client.HTTPException` and not an `OSError`. Both are connection
    failures, so both become detail for the caller's report instead of an
    exception that would escape the readiness loop without diagnostics.
    """
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", PROBE_PATH + token)
        response = connection.getresponse()
        status = response.status
        body = response.read(200)
    except (OSError, http.client.HTTPException) as error:
        return False, f"{type(error).__name__}: {error}"
    finally:
        connection.close()
    if status != 200:
        return False, f"probe status {status}: {body[:80]!r}"
    return check_probe(body, token)


def read_tail(path, lines=TAIL_LINES):
    """The last lines of the child's stderr, on one line for the report."""
    if not path:
        return ""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    kept = [line for line in text.splitlines() if line.strip()][-lines:]
    return " / ".join(kept)


def describe(child, timeout, last_error, state, tail=""):
    """The failure text: stage, exit code, last connection error, elapsed."""
    elapsed = time.monotonic() - getattr(child, "started", time.monotonic())
    exited = child.poll()
    parts = [f"static server not ready after {elapsed:.2f}s of {timeout:.2f}s"]
    parts.append("child still running" if exited is None
                 else f"child exited with code {exited}")
    if state:
        detail = f"stage={state.get('stage', '?')}"
        if state.get("port") is not None:
            detail += f" port={state['port']}"
        if state.get("error"):
            detail += f" error={state['error']}"
        parts.append("state: " + detail)
    else:
        parts.append("state: no state file written")
    parts.append("last connection error: " + (last_error or "none"))
    if tail:
        parts.append("child stderr: " + tail)
    return "; ".join(parts)


def await_exit(child, deadline, grace=EXIT_GRACE):
    """Give a child that reported a terminal failure time to actually exit.

    The child writes `-failed` just before it calls `sys.exit`, so the parent
    can read that stage while the child is still tearing down. Without this
    wait the report raced the OS and sometimes said "child still running"
    instead of naming the exit code. The wait is capped and bounded by the
    caller's remaining deadline, so a hung child cannot stretch startup
    detection; `timeout` in `Popen.wait` raises `TimeoutExpired` rather than
    exiting the child, and the caller keeps the evidence it already has.
    """
    remaining = min(grace, deadline - time.monotonic())
    if remaining > 0 and child.poll() is None:
        try:
            return child.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            pass
    return child.poll()


def wait_ready(child, timeout=15.0, probe=None, interval=0.05, diagnostics=None):
    """Wait for the stage file and for this child's own probe answer."""
    probe = probe or probe_http
    tail_path = diagnostics or getattr(child, "log_path", None)
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        state = read_state(child.state_path) if getattr(child, "state_path", None) else None
        if child.poll() is not None:
            raise StartupError(describe(child, timeout, last_error, state,
                                        read_tail(tail_path)))
        if state:
            stage = str(state.get("stage", ""))
            if stage.endswith("-failed"):
                # The stage is terminal for the child, not yet for the report:
                # let the exit land so `describe` can name its code.
                await_exit(child, deadline)
                raise StartupError(describe(child, timeout, last_error, state,
                                            read_tail(tail_path)))
            if stage == "listening" and state.get("port"):
                port = int(state["port"])
                ok, detail = probe(port, getattr(child, "probe", ""))
                if ok:
                    child.port = port
                    return child
                # Our child is listening and refused, or something else answered
                # on its port. Only a wrong body is proof of another process.
                if detail.startswith(("unexpected probe body", "probe status")):
                    raise StartupError(
                        f"another process answers on 127.0.0.1:{port}: {detail}; "
                        + describe(child, timeout, last_error or detail, state,
                                   read_tail(tail_path)))
                last_error = detail
        time.sleep(interval)
    raise StartupError(describe(child, timeout, last_error,
                                read_state(child.state_path)
                                if getattr(child, "state_path", None) else None,
                                read_tail(tail_path)))


def stop(child, timeout=5.0):
    """Terminate the child, escalating to a kill so no listener is left."""
    if child.poll() is None:
        child.terminate()
        try:
            return child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            return child.wait(timeout=timeout)
    return child.returncode
