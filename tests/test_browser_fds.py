"""The browser harness must not destroy descriptors that belong to its caller.

A server started with `stderr=subprocess.PIPE` used to sit on fd 3/4. Chrome's
DevTools pipe is given those same numbers, so the server handle was overwritten
and closed, and Python reported `OSError: [Errno 9] Bad file descriptor` while
finalizing it. Exit status still looked successful, so CI never noticed.
"""
import subprocess
import sys
from pathlib import Path
import tempfile
import textwrap
import unittest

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


if __name__ == "__main__":
    unittest.main()
