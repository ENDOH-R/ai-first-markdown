"""The browser harness must not destroy descriptors that belong to its caller.

A server started with `stderr=subprocess.PIPE` used to sit on fd 3/4. Chrome's
DevTools pipe is given those same numbers, so the server handle was overwritten
and closed, and Python reported `OSError: [Errno 9] Bad file descriptor` while
finalizing it. Exit status still looked successful, so CI never noticed.
"""
import contextlib
import http.client
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import textwrap
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BROWSER = ROOT / "tests" / "browser"

FD_SCRIPT = """
import os
import select
import subprocess
import sys

sys.path.insert(0, {browser!r})
import cdp

# The condition that used to break: the parent keeps handles on fd 3 and 4 when
# the browser takes those numbers for DevTools.
child = subprocess.Popen(
    ["/bin/sh", "-c", "echo out; echo err >&2; sleep 30"],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
# Place the caller's handles on exactly fd 3 and 4, close-on-exec, which is what
# a server started with stdout=PIPE/stderr=PIPE looks like in this process.
for target, handle in ((3, child.stdout), (4, child.stderr)):
    if handle.fileno() != target:              # dup2(x, x) is EINVAL on macOS
        os.dup2(handle.fileno(), target)
    os.set_inheritable(target, False)


def flags():
    return {{fd: os.get_inheritable(fd) for fd in cdp.DEBUGGING_FDS}}


def inodes():
    return {{fd: os.fstat(fd).st_ino for fd in cdp.DEBUGGING_FDS}}


before, identity = flags(), inodes()
assert before == {{3: False, 4: False}}, before

read_fd, write_fd = cdp.high_pipe()          # stand-ins for Chrome's two ends
os.write(write_fd, b"R")

with cdp.debugging_fds(read_fd, write_fd):
    assert os.read(3, 1) == b"R", "fd 3 is not the browser pipe"
    os.write(4, b"W")                         # fails if fd 4 stayed read-only
    assert flags() == {{3: True, 4: True}}, "Chrome needs inheritable fds"
assert os.read(read_fd, 1) == b"W", "fd 4 is not the browser pipe"
assert flags() == before, ("normal exit changed inheritability", flags(), before)
assert inodes() == identity, "normal exit replaced the caller's descriptors"

try:
    with cdp.debugging_fds(read_fd, write_fd):
        assert flags() == {{3: True, 4: True}}, "Chrome needs inheritable fds"
        raise RuntimeError("boom")
except RuntimeError:
    pass
assert flags() == before, ("exception exit changed inheritability", flags(), before)
assert inodes() == identity, "exception exit replaced the caller's descriptors"

# A caller that already marked them inheritable must keep that setting too.
os.set_inheritable(3, True)
os.set_inheritable(4, True)
inheritable = flags()
with cdp.debugging_fds(read_fd, write_fd):
    pass
assert flags() == inheritable == {{3: True, 4: True}}, flags()
os.set_inheritable(3, False)
os.set_inheritable(4, False)

os.close(read_fd)
os.close(write_fd)

ready, _, _ = select.select([3, 4], [], [], 5)
assert ready, "the caller's descriptors were not restored"
assert os.read(3, 5) == b"out\\n", "fd 3 lost the caller's pipe"
assert os.read(4, 5) == b"err\\n", "fd 4 lost the caller's pipe"
os.close(3)
os.close(4)
for handle in (child.stdout, child.stderr):
    try:
        handle.close()
    except OSError:
        pass
child.kill()
child.wait()
print("OK")
"""


def browser_module(name):
    """Import a helper from tests/browser without leaving it on sys.path."""
    sys.path.insert(0, str(BROWSER))
    try:
        return __import__(name)
    except ImportError as error:  # pragma: no cover - environment guard
        raise unittest.SkipTest(f"cannot import {name}: {error}") from error
    finally:
        sys.path.remove(str(BROWSER))


class DescriptorHygieneTests(unittest.TestCase):
    def test_caller_fds_on_three_and_four_survive_the_spawn_window(self):
        script = FD_SCRIPT.format(browser=str(BROWSER))
        result = subprocess.run(
            [sys.executable, "-B", "-c", script], capture_output=True, text=True, timeout=180
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")
        self.assertEqual(result.stderr, "", "noise left on stderr")

    def test_server_log_is_a_child_only_file(self):
        checker = browser_module("check_language")
        with tempfile.TemporaryDirectory() as workspace:
            base = Path(workspace)
            root = base / "root"
            root.mkdir()
            (root / "index.md").write_text("# x", encoding="utf-8")
            server = checker.start_server(root, base / "requests.log", base / "server.log")
            try:
                self.assertIsNone(server.stdout, "server stdout must not be piped")
                self.assertIsNone(server.stderr, "server stderr must not be piped")
                self.assertTrue((base / "requests.log").exists())
                self.assertTrue((base / "server.log").exists())
            finally:
                server.terminate()
                server.wait(timeout=5)

    def test_both_deployment_bases_are_prepared_and_addressed(self):
        checker = browser_module("check_language")
        self.assertEqual(checker.BASES, ("/", "/project/"))
        self.assertEqual(checker.page_url("/", "docs/guide.md"),
                         checker.ORIGIN + "/?page=docs/guide.md")
        self.assertEqual(checker.page_url("/project/", "docs/guide.md"),
                         checker.ORIGIN + "/project/?page=docs/guide.md")
        with tempfile.TemporaryDirectory() as workspace:
            base = Path(workspace)
            site = base / "site"
            (site / "viewer").mkdir(parents=True)
            (site / "index.html").write_text("<html lang=\"en\"></html>", encoding="utf-8")
            (site / "viewer" / "ai1stmd_bg.wasm").write_bytes(b"\0asm\1\0\0\0")
            root = checker.prepare(base / "work", site)
            for prefix in (root, root / "project"):
                self.assertTrue((prefix / "index.html").is_file(), prefix)
                self.assertTrue((prefix / "viewer/ai1stmd_bg.wasm").is_file(), prefix)
                broken = prefix / "missing-wasm"
                self.assertTrue((broken / "index.html").is_file(), broken)
                self.assertFalse((broken / "viewer/ai1stmd_bg.wasm").exists(), broken)

    def test_startup_failure_explains_itself(self):
        checker = browser_module("check_language")
        with tempfile.TemporaryDirectory() as workspace:
            base = Path(workspace)
            log = base / "server.log"
            log.write_bytes(b"")
            with open(log, "wb") as handle:
                server = subprocess.Popen(
                    [sys.executable, "-c",
                     "import sys; sys.stderr.write('cannot bind 127.0.0.1\\n'); sys.exit(2)"],
                    stdout=subprocess.DEVNULL,
                    stderr=handle,
                )
            with self.assertRaises(RuntimeError) as caught:
                checker.wait_ready(server, log, timeout=5.0)
            self.assertIn("cannot bind 127.0.0.1", str(caught.exception))
            server.wait(timeout=5)


class NavigationTriggerTests(unittest.TestCase):
    """Back and reload must not run inside `Runtime.evaluate`.

    The browser harness awaits every promise, so `history.back()` and
    `location.reload()` tore down the JS context that the awaited reply still
    needed; macOS Chrome answered `-32000 Inspected target navigated or
    closed`. These tests pin the CDP calls that replace them, and the narrow
    retry `visit` makes when a navigation races its read-only wait.
    """

    def setUp(self):
        self.checker = browser_module("check_language")
        self.session = "session-1"
        self.url = "http://127.0.0.1:43210/project/?page=docs/使い方.md"
        self.encoded = (
            "http://127.0.0.1:43210/project/?page=docs/%E4%BD%BF%E3%81%84%E6%96%B9.md"
        )

    def browser(self, history=None):
        """A Browser double that records each CDP call in order."""
        browser = mock.Mock()
        answers = {"Page.getNavigationHistory": history}

        def call(method, params=None, session_id=None, **_kwargs):
            return answers.get(method, {})

        browser.call.side_effect = call
        return browser

    def history(self, index, *urls):
        entries = [{"id": 10 + number, "url": url} for number, url in enumerate(urls)]
        return {"currentIndex": index, "entries": entries}

    def test_back_uses_the_previous_entry_id_once(self):
        browser = self.browser(self.history(1, "about:blank", "http://127.0.0.1:43210/"))
        self.checker.go_back(browser, self.session)
        self.assertEqual(browser.call.call_args_list, [
            mock.call("Page.getNavigationHistory", {}, self.session),
            mock.call("Page.navigateToHistoryEntry", {"entryId": 10}, self.session),
        ])
        browser.evaluate.assert_not_called()
        browser.navigate.assert_not_called()

    def test_back_without_a_previous_entry_navigates_nothing(self):
        browser = self.browser(self.history(0, "http://127.0.0.1:43210/"))
        with self.assertRaises(self.checker.CDPError) as caught:
            self.checker.go_back(browser, self.session)
        self.assertIn("no previous entry", str(caught.exception))
        self.assertEqual(browser.call.call_args_list, [
            mock.call("Page.getNavigationHistory", {}, self.session),
        ])
        browser.evaluate.assert_not_called()

    def test_reload_clears_the_stale_load_before_waiting_for_its_own(self):
        browser = self.browser()
        self.checker.reload_page(browser, self.session)
        self.assertEqual(browser.call.call_args_list, [
            mock.call("Page.reload", {}, self.session),
        ])
        self.assertEqual([name for name, *_ in browser.mock_calls],
                         ["take_events", "call", "wait_event"])
        browser.take_events.assert_called_once_with("Page.loadEventFired")
        browser.wait_event.assert_called_once_with(
            "Page.loadEventFired", mock.ANY, session_id=self.session)
        browser.evaluate.assert_not_called()
        browser.navigate.assert_not_called()

    def test_visit_retries_only_the_read_only_wait_after_context_loss(self):
        browser = self.browser(self.history(0, self.encoded))
        lost = self.checker.CDPError(
            'Runtime.evaluate: {"code": -32000, '
            '"message": "Inspected target navigated or closed"}')
        browser.evaluate.side_effect = [lost, "ready"]
        self.assertEqual(self.checker.visit(browser, self.session, self.url), "ready")
        self.assertEqual(browser.evaluate.call_count, 2)
        browser.navigate.assert_called_once_with(self.session, self.url)
        browser.call.assert_called_with("Page.getNavigationHistory", {}, self.session)

    def test_visit_keeps_an_unexpected_cdp_error(self):
        browser = self.browser(self.history(0, self.encoded))
        browser.evaluate.side_effect = self.checker.CDPError("Runtime.evaluate: boom")
        with self.assertRaises(self.checker.CDPError) as caught:
            self.checker.visit(browser, self.session, self.url)
        self.assertIn("boom", str(caught.exception))
        self.assertEqual(browser.evaluate.call_count, 1)
        browser.navigate.assert_called_once_with(self.session, self.url)

    def test_visit_does_not_accept_another_document(self):
        browser = self.browser(self.history(0, "http://127.0.0.1:43210/project/"))
        browser.evaluate.return_value = "ready"
        with self.assertRaises(self.checker.CDPError) as caught:
            self.checker.visit(browser, self.session, self.url, timeout=0.1)
        self.assertIn("expected " + self.url, str(caught.exception))
        browser.navigate.assert_called_once_with(self.session, self.url)


FAKE_CHILD = r"""
import json
import os
import sys
import time

root, requests, port, state, token = sys.argv[1:6]
stage = os.environ.get("FAKE_STAGE", "listening")
reported = int(os.environ.get("FAKE_PORT", port))
if stage != "silent":
    payload = {"pid": os.getpid(), "stage": stage, "port": reported, "elapsed": 0.01}
    if stage.endswith("-failed"):
        payload["error"] = os.environ.get("FAKE_ERROR",
                                          "OSError: [Errno 48] Address already in use")
    with open(state + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    os.replace(state + ".tmp", state)
if os.environ.get("FAKE_EXIT") is not None:
    sys.stderr.write(os.environ.get("FAKE_STDERR", "fake child stopped\n"))
    sys.stderr.flush()
    # A real child records its failure before it finishes exiting, so the
    # parent can read `-failed` while this process is still alive.
    time.sleep(float(os.environ.get("FAKE_EXIT_DELAY", "0")))
    sys.exit(int(os.environ["FAKE_EXIT"]))
time.sleep(30)
"""

class GarbledPeer:
    """A socket stand-in whose peer answers with a line that is not HTTP."""

    def makefile(self, mode):
        return io.BytesIO(b"garbled status line\r\n\r\n")


class GarbledConnection:
    """A connection stand-in, so `probe_http` parses a real bad status line."""

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.requested = None
        self.closed = False

    def request(self, method, path):
        self.requested = method + " " + path

    def getresponse(self):
        response = http.client.HTTPResponse(GarbledPeer())
        response.begin()                # a real connection parses the line here
        return response

    def close(self):
        self.closed = True


READY_PROBE = lambda port, token: (True, "ai1stmd-probe " + token)


class StartupProtocolTests(unittest.TestCase):
    """P1: the port comes from the OS and the listener must prove who it is.

    A fixed port reused by consecutive runs, plus "a TCP accept means ready",
    turned the English run's real failure into `no diagnostic output`. These
    tests drive the readiness protocol with a fake child, so they need no
    socket: the stages, the exit code, the probe identity and the report are
    what regress here.
    """

    def setUp(self):
        self.control = browser_module("server_control")
        self.workspace = tempfile.TemporaryDirectory()
        self.base = Path(self.workspace.name)
        self.child_script = self.base / "fake_child.py"
        self.child_script.write_text(FAKE_CHILD, encoding="utf-8")
        self.root = self.base / "root"
        self.root.mkdir()
        (self.root / "index.md").write_text("# x", encoding="utf-8")
        self.children = []

    def tearDown(self):
        for child in self.children:
            try:
                self.control.stop(child)
            except Exception:                      # pragma: no cover - cleanup only
                pass
        self.workspace.cleanup()

    def spawn(self, **environment):
        env = dict(os.environ)
        env.update(environment)
        child = self.control.start(
            self.root,
            self.base / "requests.log",
            self.base / "server.log",
            script=self.child_script,
            probe="fixed-token",
            env=env,
        )
        self.children.append(child)
        return child

    def test_the_port_is_the_one_the_child_reported(self):
        child = self.spawn(FAKE_PORT="49876")
        self.control.wait_ready(child, timeout=10, probe=READY_PROBE)
        self.assertEqual(child.port, 49876)
        self.assertEqual(child.origin, "http://127.0.0.1:49876")
        self.assertEqual(child.url("/project/"), "http://127.0.0.1:49876/project/")
        state = self.control.read_state(child.state_path)
        self.assertEqual(state["stage"], "listening")
        self.assertEqual(state["port"], 49876)

    def test_the_port_is_unknown_until_the_probe_succeeds(self):
        child = self.spawn(FAKE_STAGE="silent")
        with self.assertRaises(self.control.StartupError):
            child.origin                                    # before wait_ready
        self.assertIsNone(child.port)

    def test_a_child_that_stops_mid_startup_is_reported_with_its_stage(self):
        child = self.spawn(FAKE_STAGE="bind-failed", FAKE_EXIT="1",
                           FAKE_STDERR="bind failed on 127.0.0.1:0\n")
        with self.assertRaises(self.control.StartupError) as caught:
            self.control.wait_ready(child, timeout=10, probe=READY_PROBE)
        message = str(caught.exception)
        self.assertIn("stage=bind-failed", message)
        self.assertIn("child exited with code 1", message)
        self.assertIn("Address already in use", message)
        self.assertIn("bind failed on 127.0.0.1:0", message)
        self.assertIn("last connection error: none", message)
        self.assertIn("of 10.00s", message)
        self.assertIsNone(child.port)

    def test_a_failure_stage_waits_for_the_child_to_exit(self):
        """The stage is written before `sys.exit`, so the exit code is late.

        The regression this fixes is a race, not a behaviour: reading
        `bind-failed` while the child is still tearing down reported "child
        still running" and dropped the exit code. The delay makes the ordering
        deterministic instead of hope-dependent.
        """
        child = self.spawn(FAKE_STAGE="bind-failed", FAKE_EXIT="1",
                           FAKE_EXIT_DELAY="0.3",
                           FAKE_STDERR="bind failed on 127.0.0.1:0\n")
        with self.assertRaises(self.control.StartupError) as caught:
            self.control.wait_ready(child, timeout=10, probe=READY_PROBE)
        message = str(caught.exception)
        self.assertIn("stage=bind-failed", message)
        self.assertIn("child exited with code 1", message)
        self.assertNotIn("child still running", message)
        self.assertIn("bind failed on 127.0.0.1:0", message)
        self.assertIsNone(child.port)

    def test_a_failure_stage_that_never_exits_keeps_its_evidence(self):
        """A hung child must not stretch startup detection past its deadline.

        The wait for the exit code is capped, so a child that recorded a
        failure and then hung is reported promptly with the stage, the error
        and its own liveness, instead of blocking for the full timeout.
        """
        child = self.spawn(FAKE_STAGE="bind-failed")
        started = time.monotonic()
        with self.assertRaises(self.control.StartupError) as caught:
            self.control.wait_ready(child, timeout=10, probe=READY_PROBE)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0, f"waited {elapsed:.2f}s for a hung child")
        message = str(caught.exception)
        self.assertIn("stage=bind-failed", message)
        self.assertIn("child still running", message)
        self.assertIn("Address already in use", message)
        self.assertIn("of 10.00s", message)
        self.assertIsNone(child.port)

    def test_a_child_that_never_reports_is_not_ready(self):
        child = self.spawn(FAKE_STAGE="silent")
        started = time.monotonic()
        with self.assertRaises(self.control.StartupError) as caught:
            self.control.wait_ready(child, timeout=0.4, probe=READY_PROBE)
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        message = str(caught.exception)
        self.assertIn("child still running", message)
        self.assertIn("no state file written", message)
        self.assertIn("last connection error: none", message)
        self.assertIn("of 0.40s", message)

    def test_a_listener_that_cannot_answer_the_probe_is_another_process(self):
        child = self.spawn(FAKE_PORT="49877")
        with self.assertRaises(self.control.StartupError) as caught:
            self.control.wait_ready(
                child, timeout=10,
                probe=lambda port, token: (False, "unexpected probe body: other service"))
        message = str(caught.exception)
        self.assertIn("another process answers on 127.0.0.1:49877", message)
        self.assertIn("other service", message)
        self.assertIsNone(child.port, "Chrome must not be pointed at that port")

    def test_an_answer_that_is_not_http_is_reported_with_its_evidence(self):
        """P2: `BadStatusLine` is an `HTTPException`, not an `OSError`.

        A listener that accepts the connection and then writes something that
        is not HTTP escaped `probe_http` entirely, so `wait_ready` raised a bare
        traceback instead of the stage, exit code and last error it promises.
        """
        child = self.spawn(FAKE_PORT="49878")
        with mock.patch.object(self.control.http.client, "HTTPConnection",
                               GarbledConnection):
            ok, detail = self.control.probe_http(49878, "fixed-token")
            self.assertFalse(ok, "a garbled answer is not this run's child")
            self.assertIn("BadStatusLine", detail)
            with self.assertRaises(self.control.StartupError) as caught:
                self.control.wait_ready(child, timeout=0.4)
        message = str(caught.exception)
        self.assertIn("stage=listening", message)
        self.assertIn("child still running", message)
        self.assertIn("last connection error: BadStatusLine", message)
        self.assertIn("of 0.40s", message)
        self.assertIsNone(child.port, "Chrome must not be pointed at that port")

    def test_the_probe_must_carry_this_runs_token(self):
        self.assertTrue(self.control.check_probe(b"ai1stmd-probe abc123", "abc123")[0])
        for body in (b"ai1stmd-probe abc124", b"ok", b""):
            self.assertFalse(self.control.check_probe(body, "abc123")[0], body)
        self.assertFalse(self.control.check_probe(None, "abc123")[0])

    def test_a_partial_or_broken_state_file_is_not_trusted(self):
        path = self.base / "broken.state"
        self.assertIsNone(self.control.read_state(path))
        path.write_text('{"stage": "list', encoding="utf-8")
        self.assertIsNone(self.control.read_state(path))
        path.write_text('["listening"]', encoding="utf-8")
        self.assertIsNone(self.control.read_state(path))

    def test_the_child_records_each_stage_with_pid_and_elapsed(self):
        server = browser_module("server")
        path = self.base / "stage.state"
        server.write_state(str(path), "listening", port=43210)
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "listening")
        self.assertEqual(state["port"], 43210)
        self.assertEqual(state["pid"], os.getpid())
        self.assertGreaterEqual(state["elapsed"], 0.0)
        self.assertFalse((self.base / "stage.state.tmp").exists())
        server.write_state("", "listening")             # nothing to record, no raise

    def test_a_recorded_bind_failure_is_not_overwritten(self):
        server = browser_module("server")
        path = self.base / "stage.state"
        server.write_state(str(path), "bind-failed", error="PermissionError: [Errno 1]")
        self.assertEqual(server.failure_record(str(path), "cannot serve"), "bind-failed")
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "bind-failed")
        self.assertEqual(state["error"], "PermissionError: [Errno 1]")
        # A startup that cannot say where it stopped still leaves a record.
        self.assertEqual(server.failure_record("", "cannot serve"), "failed")
        fresh = self.base / "fresh.state"
        self.assertEqual(server.failure_record(str(fresh), "cannot serve"), "failed")
        self.assertEqual(json.loads(fresh.read_text(encoding="utf-8"))["error"], "cannot serve")

    def test_the_bind_stage_is_recorded_before_serving_starts(self):
        server = browser_module("server")
        source = (BROWSER / "server.py").read_text(encoding="utf-8")
        for stage in ('"bind"', '"bound"', '"listening"', '"bind-failed"', '"listen-failed"'):
            self.assertIn(stage, source)
        # Port 0 comes from the harness; the child reports what it got.
        self.assertIn('Server(("127.0.0.1", port)', source)
        self.assertIn("self.server_address[1]", source)
        self.assertTrue(callable(server.main))

    def test_bind_keeps_the_numeric_address_without_a_dns_lookup(self):
        """macOS can stall `socket.getfqdn` after the TCP bind has succeeded."""
        server = browser_module("server")
        path = self.base / "bind.state"

        def fake_bind(instance):
            # Port 0 means the OS chooses the port during the real bind.
            instance.server_address = (instance.server_address[0], 54321)

        subject = server.Server.__new__(server.Server)
        subject.state_path = str(path)
        subject.server_address = ("127.0.0.1", 0)
        with mock.patch.object(server.socketserver.TCPServer, "server_bind",
                               autospec=True, side_effect=fake_bind) as bind:
            with mock.patch("socket.getfqdn",
                            side_effect=AssertionError("bind must not resolve DNS")):
                subject.server_bind()
        bind.assert_called_once_with(subject)
        self.assertEqual(subject.server_name, "127.0.0.1")
        self.assertEqual(subject.server_port, 54321)
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "bound")
        self.assertEqual(state["port"], 54321)

    def test_both_harnesses_take_the_port_from_the_server(self):
        checker = (BROWSER / "check_language.py").read_text(encoding="utf-8")
        runner = (BROWSER / "run_tests.py").read_text(encoding="utf-8")
        server = (BROWSER / "server.py").read_text(encoding="utf-8")
        for name, source in (("check_language.py", checker), ("run_tests.py", runner)):
            self.assertNotIn("18742", source, name)
            self.assertNotIn("18741", source, name)
            self.assertIn("PORT = server.port", source, name)
            self.assertIn("ORIGIN = server.origin", source, name)
            self.assertIn("wait_ready(server", source, name)
        # The old readiness test threw its evidence away; it must stay gone.
        self.assertNotIn("socket.create_connection", checker)
        self.assertNotIn("no diagnostic output", checker)
        # A startup failure must read as a report, not as a traceback.
        self.assertIn("server_control.StartupError", runner)
        self.assertIn("error: comprehensive check failed", runner)
        # argv: root log port state-file probe-token
        self.assertIn('Server(("127.0.0.1", port)', server)
        self.assertIn('"/__probe__/"', server)
        self.assertIn('write_state(self.state_path, "listening"', server)


class ServerShutdownTests(unittest.TestCase):
    """P2: each harness stops the server exactly once.

    `server_control.stop` used to be called only beside `browser.close()` and
    only after a startup that raised `StartupError`, so an unexpected
    `wait_ready` error, a `Browser` constructor that raised, or a `close` that
    raised all left the listener running after the harness had gone. These
    tests drive the real `main()` of both harnesses with the server and Chrome
    mocked, so the shutdown path is what regresses here.
    """

    def setUp(self):
        self.control = browser_module("server_control")
        self.runner = browser_module("run_tests")
        self.checker = browser_module("check_language")
        self.workspace = tempfile.TemporaryDirectory()
        self.base = Path(self.workspace.name)
        # Only the shape of an extracted site matters: Chrome and the server
        # are replaced, so nothing outside this directory is touched.
        self.site = self.base / "site"
        (self.site / "viewer").mkdir(parents=True)
        (self.site / "docs").mkdir()
        (self.site / "index.html").write_text('<html lang="ja"></html>', encoding="utf-8")
        (self.site / "viewer" / "ai1stmd_bg.wasm").write_bytes(b"\0asm\1\0\0\0")
        self.server = types.SimpleNamespace(
            port=43210,
            origin="http://127.0.0.1:43210",
            pid=4242,
            log_path=self.base / "server.log",
        )
        self.output = io.StringIO()

    def tearDown(self):
        self.workspace.cleanup()

    @contextlib.contextmanager
    def harness(self, module, browser):
        """Run one harness with its server and Chrome mocked; yield its stop."""
        if module is self.runner:
            argv = ["run_tests.py", "--site", str(self.site)]
        else:
            argv = ["check_language.py", "--site", str(self.site), "--lang", "ja"]
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(self.output))
            stack.enter_context(
                mock.patch.object(self.control, "start", return_value=self.server))
            stack.enter_context(
                mock.patch.object(self.control, "wait_ready", return_value=self.server))
            stack.enter_context(mock.patch.object(module, "Browser", browser))
            stack.enter_context(mock.patch.object(self.runner, "ROOT",
                                                  str(self.base / "root")))
            stack.enter_context(mock.patch.object(sys, "argv", argv))
            yield stack.enter_context(
                mock.patch.object(self.control, "stop", return_value=0))

    def test_run_tests_stops_the_server_when_wait_ready_raises_unexpectedly(self):
        chrome = mock.Mock()
        with self.harness(self.runner, chrome) as stop:
            with mock.patch.object(self.control, "wait_ready",
                                   side_effect=ValueError("unexpected wait")):
                with self.assertRaises(ValueError) as caught:
                    self.runner.main()
        self.assertEqual(str(caught.exception), "unexpected wait")
        chrome.assert_not_called()
        stop.assert_called_once_with(self.server)

    def test_run_tests_stops_the_server_when_chrome_cannot_start(self):
        chrome = mock.Mock(side_effect=RuntimeError("chrome is missing"))
        with self.harness(self.runner, chrome) as stop:
            with self.assertRaises(RuntimeError) as caught:
                self.runner.main()
        self.assertEqual(str(caught.exception), "chrome is missing")
        stop.assert_called_once_with(self.server)

    def test_run_tests_stops_the_server_when_chrome_cannot_close(self):
        chrome = mock.Mock()
        chrome.close.side_effect = OSError("close failed")
        with self.harness(self.runner, mock.Mock(return_value=chrome)) as stop:
            with mock.patch.object(self.runner, "check_direct_fetches",
                                   side_effect=RuntimeError("page check failed")):
                with self.assertRaises(OSError) as caught:
                    self.runner.main()
        self.assertEqual(str(caught.exception), "close failed")
        chrome.close.assert_called_once_with()
        stop.assert_called_once_with(self.server)

    def test_check_language_stops_the_server_when_wait_ready_raises_unexpectedly(self):
        chrome = mock.Mock()
        with self.harness(self.checker, chrome) as stop:
            with mock.patch.object(self.control, "wait_ready",
                                   side_effect=ValueError("unexpected wait")):
                with self.assertRaises(ValueError) as caught:
                    self.checker.main()
        self.assertEqual(str(caught.exception), "unexpected wait")
        chrome.assert_not_called()
        stop.assert_called_once_with(self.server)

    def test_check_language_stops_the_server_when_chrome_cannot_start(self):
        chrome = mock.Mock(side_effect=RuntimeError("chrome is missing"))
        with self.harness(self.checker, chrome) as stop:
            with self.assertRaises(RuntimeError) as caught:
                self.checker.main()
        self.assertEqual(str(caught.exception), "chrome is missing")
        stop.assert_called_once_with(self.server)

    def test_check_language_stops_the_server_when_chrome_cannot_close(self):
        chrome = mock.Mock()
        chrome.open_page.side_effect = RuntimeError("no page")
        chrome.close.side_effect = OSError("close failed")
        with self.harness(self.checker, mock.Mock(return_value=chrome)) as stop:
            with self.assertRaises(OSError) as caught:
                self.checker.main()
        self.assertEqual(str(caught.exception), "close failed")
        chrome.close.assert_called_once_with()
        stop.assert_called_once_with(self.server)


if __name__ == "__main__":
    unittest.main()
