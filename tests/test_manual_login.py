#!/usr/bin/env python3
"""Offline Linux tests: python3 tests/test_manual_login.py [repo-root]."""
from contextlib import contextmanager
import errno
from pathlib import Path
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

REPO = Path(sys.argv.pop(1)).resolve() if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else (
    Path(__file__).resolve().parents[1]
)

BOOTSTRAP = """
from io import BytesIO
from pathlib import Path
import os
import socket
import sys
from unittest.mock import patch
import manual_login_impl as login

login.STARTUP_SECONDS = float(os.environ.get("FAKE_STARTUP_SECONDS", "1.5"))
if os.environ["FAKE_UNIX_SOCKET"] == "0":
    sys.exit(login.main())

# Some sandboxes deny AF_UNIX. Simulate just that transport while running
# the production readiness code and all TCP/process checks unchanged.
class UnixClient:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def settimeout(self, _seconds):
        pass

    def connect(self, path):
        self.banner = Path(path).read_bytes()
        if not self.banner:
            raise ConnectionRefusedError
        if self.banner == b"no banner":
            raise TimeoutError

    def makefile(self, mode):
        return BytesIO(self.banner)

def make_socket(family=socket.AF_INET, *args, **kwargs):
    if family == socket.AF_UNIX:
        return UnixClient()
    return real_socket(family, *args, **kwargs)

real_socket = socket.socket
with patch.object(login.socket, "socket", make_socket):
    sys.exit(login.main())
"""

BRIDGE = """
from pathlib import Path
import os

REPO = Path(__file__).resolve().parents[2]
LINUX = REPO / "fake-linux"
DISPLAY = ":84"
XAUTHORITY = str(REPO / "fake-Xauthority")
XVFB_PIDFILE = REPO / "fake-xvfb.pid"
STORE = "mock://store"
mode = os.environ["FAKE_BROWSER"]

def mark(name):
    (REPO / name).touch()

def firefox_pid():
    return 1 if mode == "reuse" else None

def firefox_pids():
    return [1]

def launch(url):
    mark("browser.launched")
    if mode != "existing-display":
        XVFB_PIDFILE.write_text("12345")
    if mode == "launch-error":
        raise RuntimeError("fake browser startup failed")

def nav(url):
    mark("browser.navigated")

def firefox_env():
    return dict(os.environ)

def eval_js(*args, **kwargs):
    return "true" if (REPO / "login.complete").exists() else "false"

def quit_browser():
    mark("browser.cleaned")

def stop_display():
    XVFB_PIDFILE.unlink()
    mark("display.cleaned")
"""

X11VNC = """
from pathlib import Path
import os
import signal
import socket
import stat
import string
import sys
import time

args = sys.argv
password = Path(args[args.index("-passwdfile") + 1])
token = password.read_text().strip()
assert len(token) == 8 and set(token) <= set(string.ascii_letters + string.digits)
assert token not in args and token not in os.environ.values()
assert stat.S_IMODE(password.stat().st_mode) == 0o600
assert stat.S_IMODE(password.parent.stat().st_mode) == 0o700
assert "-norc" in args and args[args.index("-rfbport") + 1] == "0"
assert args[args.index("-rfbportv6") + 1] == "0"
assert "-no6" in args and "-noipv6" in args
root = Path(os.environ["FAKE_ROOT"])
(root / "x11vnc.pid").write_text(str(os.getpid()))
print("fake x11vnc stdout", flush=True)
mode = os.environ["FAKE_X11VNC"]
if mode == "exit":
    sys.exit("fake x11vnc stderr")
path = args[args.index("-unixsock") + 1]
if mode == "no-socket":
    Path(path).touch()
    signal.pause()
if os.environ["FAKE_UNIX_SOCKET"] == "1":
    Path(path).write_bytes(b"no banner" if mode == "no-banner" else b"RFB 003.008\\n")
    signal.pause()
with socket.socket(socket.AF_UNIX) as server:
    server.bind(path)
    server.listen()
    if mode == "no-banner":
        signal.pause()
    while True:
        client, _ = server.accept()
        with client:
            client.sendall(b"RFB 003.008\\n")
"""

WEBSOCKIFY = """
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import os
import signal
import sys
import time

root = Path(os.environ["FAKE_ROOT"])
(root / "websockify.pid").write_text(str(os.getpid()))
print("fake websockify stdout", flush=True)
mode = os.environ["FAKE_WEBSOCKIFY"]
if mode == "exit":
    sys.exit("fake websockify stderr")
target = Path(sys.argv[sys.argv.index("--unix-target") + 1])
if os.environ["FAKE_UNIX_SOCKET"] == "0":
    assert target.is_socket()
else:
    assert target.read_bytes().startswith(b"RFB ")
host, port = sys.argv[-1].split(":")
assert host == "127.0.0.1"
if mode == "late-bind":
    while not (root / "allow.bind").exists():
        time.sleep(0.02)

class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200 if self.path == "/vnc.html" and mode != "bad-http" else 404)
        self.end_headers()

with HTTPServer((host, int(port)), Handler) as server:
    if mode == "fork":
        ready_read, ready_write = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(ready_read)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            os.write(ready_write, b"x")
            os.close(ready_write)
            signal.pause()
            sys.exit(0)
        os.close(ready_write)
        os.read(ready_read, 1)
        os.close(ready_read)
        (root / "worker.pid").write_text(str(pid))
    server.serve_forever()
"""


def wait_for(probe, message, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if probe():
            return
        time.sleep(0.025)
    raise AssertionError(message)


def pid_running(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()[0]
        return state != "Z"
    except FileNotFoundError:
        return False


@contextmanager
def listener(port=0):
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", port))
        server.listen()
        yield server


class ManualLoginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake_unix = False
        with tempfile.TemporaryDirectory(prefix="epic-unix-test-", dir="/tmp") as directory:
            try:
                with socket.socket(socket.AF_UNIX) as server:
                    server.bind(os.path.join(directory, "probe.sock"))
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT):
                    raise
                cls.fake_unix = True
                print("AF_UNIX unavailable; simulating the Unix transport.", file=sys.stderr)

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="epic-test-", dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bridge = self.root / "data/bridge"
        self.bridge.mkdir(parents=True)
        self.link = self.root / "data/epic-vnc-bridge-password"
        self.run = self.root / "data/run-epic"
        shutil.copy2(REPO / "data/run-epic", self.run)
        shutil.copy2(REPO / "data/bridge/manual_login.py", self.bridge / "manual_login_impl.py")
        (self.bridge / "manual_login.py").write_text(BOOTSTRAP)
        (self.bridge / "br.py").write_text(BRIDGE)
        (self.bridge / "claim.py").write_text(
            "from pathlib import Path\nimport os\n"
            "Path(os.environ['FAKE_ROOT'], 'claim.stub-called').touch()\n"
        )
        assets = self.root / "fake-linux/usr/share/novnc"
        assets.mkdir(parents=True)
        (assets / "vnc.html").touch()
        binaries = self.root / "bin"
        binaries.mkdir()
        for name, source in (("x11vnc", X11VNC), ("websockify", WEBSOCKIFY)):
            path = binaries / name
            path.write_text(f"#!{sys.executable}\n" + source)
            path.chmod(0o700)

        with listener() as server:
            self.port = server.getsockname()[1]
        self.env = dict(os.environ, PATH=str(binaries) + os.pathsep + os.environ["PATH"],
                        TMPDIR=directory.name, FAKE_ROOT=directory.name, EPIC_NOVNC_PORT=str(self.port),
                        FAKE_BROWSER="launch", FAKE_X11VNC="ready", FAKE_WEBSOCKIFY="ready",
                        FAKE_UNIX_SOCKET=str(int(self.fake_unix)))
        self.log = self.root / "output.log"
        self.proc = None
        self.addCleanup(self.kill_helpers)

    def kill_helpers(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        for name in ("x11vnc", "websockify", "worker"):
            pidfile = self.root / f"{name}.pid"
            if pidfile.exists():
                try:
                    pid = int(pidfile.read_text())
                    if pid_running(pid):
                        os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, ValueError):
                    pass

    def start(self, via_wrapper=False, **settings):
        env = dict(self.env, **settings)
        command = ([str(self.run), "manual-bridge-login"] if via_wrapper else
                   [sys.executable, str(self.bridge / "manual_login.py")])
        with self.log.open("wb") as log:
            self.proc = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT)
        return self.proc

    def ready(self):
        def probe():
            out = self.log.read_text()
            if self.proc.poll() is not None:
                self.fail(out)
            return "noVNC ready" in out
        wait_for(probe, "noVNC did not become ready")

    def finish(self, code):
        status = self.proc.wait(timeout=8)
        output = self.log.read_text()
        self.assertEqual(status, code, output)
        return output

    def assert_clean(self, browser_started=True, display_started=True):
        self.assertFalse(os.path.lexists(self.link))
        self.assertEqual(list(self.root.glob("epic-login-*")), [])
        self.assertEqual((self.root / "browser.cleaned").exists(), browser_started)
        self.assertEqual((self.root / "display.cleaned").exists(), display_started)
        for name in ("x11vnc", "websockify", "worker"):
            pidfile = self.root / f"{name}.pid"
            if pidfile.exists():
                pid = int(pidfile.read_text())
                wait_for(lambda: not pid_running(pid), f"{name} {pid} still running")

    def assert_failed_start(self, expected):
        out = self.finish(1)
        self.assertIn(expected, out)
        self.assertNotIn("noVNC ready", out)
        self.assertFalse((self.root / "claim.stub-called").exists())
        return out

    def test_ready_permissions_lock_and_successful_handoff(self):
        self.start(via_wrapper=True)
        self.ready()
        password = self.link.resolve(strict=True)
        token = password.read_text().strip()
        self.assertRegex(token, r"^[A-Za-z0-9]{8}$")
        self.assertEqual(stat.S_IMODE(password.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(password.parent.stat().st_mode), 0o700)
        other = subprocess.run([self.run, "bridge"], env=self.env, capture_output=True, timeout=2)
        self.assertEqual(other.returncode, 75, other.stderr)
        (self.root / "login.complete").touch()
        out = self.finish(0)
        self.assertNotIn(token, out)
        self.assertTrue((self.root / "claim.stub-called").exists())
        self.assert_clean()

    def test_socket_path_exists_but_is_not_listening(self):
        self.start(via_wrapper=True, FAKE_X11VNC="no-socket")
        self.assert_failed_start("timed out waiting for x11vnc Unix socket")
        self.assertFalse((self.root / "websockify.pid").exists())
        self.assert_clean()

    def test_unix_listener_without_rfb_banner(self):
        self.start(FAKE_X11VNC="no-banner")
        self.assert_failed_start("timed out waiting for x11vnc Unix socket")
        self.assert_clean()

    def test_x11vnc_early_exit_diagnostics(self):
        self.start(FAKE_X11VNC="exit")
        out = self.assert_failed_start("x11vnc exited (status 1)")
        self.assertIn("fake x11vnc stdout", out)
        self.assertIn("fake x11vnc stderr", out)
        self.assert_clean()

    def test_missing_websockify_executable_is_reported(self):
        (self.root / "bin/websockify").unlink()
        self.start(PATH=str(self.root / "bin"))
        self.assert_failed_start("could not start websockify")
        self.assert_clean()

    def test_websockify_early_exit_diagnostics(self):
        self.start(FAKE_WEBSOCKIFY="exit")
        out = self.assert_failed_start("websockify exited (status 1)")
        self.assertIn("fake websockify stdout", out)
        self.assertIn("fake websockify stderr", out)
        self.assert_clean()

    def test_missing_web_page(self):
        self.start(FAKE_WEBSOCKIFY="bad-http")
        self.assert_failed_start("timed out waiting for websockify serving /vnc.html")
        self.assert_clean()

    def test_invalid_port_fails_before_starting_browser(self):
        for value in ("", "not-a-port", "0", "65536"):
            with self.subTest(value=value):
                self.start(EPIC_NOVNC_PORT=value)
                self.assert_failed_start("EPIC_NOVNC_PORT must be an integer in 1..65535")
                self.assertFalse((self.root / "browser.launched").exists())
                self.assert_clean(browser_started=False, display_started=False)

    def test_port_already_occupied(self):
        with listener() as server:
            self.start(EPIC_NOVNC_PORT=str(server.getsockname()[1]))
            self.assert_failed_start("already in use")
        self.assertFalse((self.root / "browser.launched").exists())
        self.assert_clean(browser_started=False, display_started=False)

    def test_competing_http_service_after_preflight(self):
        self.start(FAKE_WEBSOCKIFY="late-bind", FAKE_STARTUP_SECONDS="3")
        wait_for(lambda: (self.root / "websockify.pid").exists(), "websockify was not started")
        with listener(self.port) as server:
            server.settimeout(0.35)
            with self.assertRaises(TimeoutError):
                server.accept()
            self.assertNotIn("noVNC ready", self.log.read_text())
            (self.root / "allow.bind").touch()
            out = self.assert_failed_start("websockify exited (status 1)")
            self.assertIn("Address already in use", out)
        self.assert_clean()

    def test_post_ready_proxy_exit_cleans_up_worker(self):
        self.start(via_wrapper=True, FAKE_WEBSOCKIFY="fork")
        self.ready()
        proxy = int((self.root / "websockify.pid").read_text())
        worker = int((self.root / "worker.pid").read_text())
        self.assertTrue(pid_running(worker))
        # The worker holds the listener open and ignores SIGTERM.
        os.kill(proxy, signal.SIGKILL)
        self.assertIn("websockify exited (status -9)", self.finish(1))
        self.assertFalse((self.root / "claim.stub-called").exists())
        self.assert_clean()

    def test_wrapper_sigterm_reaches_login_and_releases_lock(self):
        self.start(via_wrapper=True, FAKE_WEBSOCKIFY="fork")
        self.ready()
        self.proc.send_signal(signal.SIGTERM)
        wait_for(lambda: not self.link.exists(), "password link was not cleared")
        other = subprocess.run([self.run, "bridge"], env=self.env, capture_output=True, timeout=2)
        self.assertEqual(other.returncode, 75, other.stderr)
        self.assertIn("stopped by SIGTERM", self.finish(143))
        self.assertFalse((self.root / "claim.stub-called").exists())
        self.assert_clean()
        other = subprocess.run([self.run, "bridge"], env=self.env, capture_output=True, timeout=2)
        self.assertEqual(other.returncode, 0, other.stderr)

    def test_sigint_during_startup_preserves_reused_browser(self):
        self.start(FAKE_X11VNC="no-socket", FAKE_BROWSER="reuse", FAKE_STARTUP_SECONDS="3")
        wait_for(lambda: (self.root / "x11vnc.pid").exists(), "x11vnc was not started")
        self.proc.send_signal(signal.SIGINT)
        self.assertNotIn("noVNC ready", self.finish(130))
        self.assertTrue((self.root / "browser.navigated").exists())
        self.assert_clean(browser_started=False, display_started=False)

    def test_wrapper_sigint_cleans_up(self):
        self.start(via_wrapper=True)
        self.ready()
        self.proc.send_signal(signal.SIGINT)
        self.assertIn("stopped by SIGINT", self.finish(130))
        self.assert_clean()

    def test_wrapper_sighup_cleans_up(self):
        self.start(via_wrapper=True)
        self.ready()
        self.proc.send_signal(signal.SIGHUP)
        self.assertIn("stopped by SIGHUP", self.finish(129))
        self.assert_clean()

    def test_browser_launch_failure_cleans_up_partial_start(self):
        self.start(FAKE_BROWSER="launch-error")
        self.assert_failed_start("fake browser startup failed")
        self.assert_clean()

    def test_preexisting_display_is_preserved(self):
        (self.root / "fake-xvfb.pid").write_text("12344")
        self.start(FAKE_BROWSER="existing-display", FAKE_X11VNC="exit")
        self.assert_failed_start("x11vnc exited")
        self.assertEqual((self.root / "fake-xvfb.pid").read_text(), "12344")
        self.assert_clean(display_started=False)

    def test_password_link_collision_does_not_overwrite_file(self):
        self.link.write_text("keep")
        self.start()
        self.assert_failed_start("password link path already exists")
        self.assertEqual(self.link.read_text(), "keep")
        self.assertFalse((self.root / "browser.launched").exists())

    def test_dangling_password_link_can_be_replaced(self):
        self.link.symlink_to(self.root / "old-password")
        self.start()
        self.ready()
        self.proc.send_signal(signal.SIGTERM)
        self.finish(143)
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
