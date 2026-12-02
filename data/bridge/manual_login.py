#!/usr/bin/env python3
"""Open the bridge browser under noVNC and wait for a manual Epic login."""
from contextlib import ExitStack
import errno
from http.client import HTTPConnection, HTTPException
import os
from pathlib import Path
import secrets
import signal
import socket
import string
import subprocess
import sys
import tempfile
import time

import br

NOVNC_HOST = "127.0.0.1"
DEFAULT_NOVNC_PORT = 16084
STARTUP_SECONDS = 10
WAIT_SECONDS = 60 * 60
NAV = "const n=document.querySelector('egs-navigation'); return n && n.getAttribute('isloggedin')"


def logged_in():
    try:
        return br.eval_js(NAV, timeout=10) == "true"
    except RuntimeError:
        return False  # mid-navigation or on a www.epicgames.com login page


def novnc_port():
    try:
        port = int(os.environ.get("EPIC_NOVNC_PORT", DEFAULT_NOVNC_PORT))
        if 1 <= port <= 65535:
            return port
    except ValueError:
        pass
    raise ValueError("EPIC_NOVNC_PORT must be an integer in 1..65535")


def check_port(port):
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((NOVNC_HOST, port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise RuntimeError(f"noVNC port {NOVNC_HOST}:{port} is already in use") from exc
            raise


def rfb_ready(path):
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.25)
            client.connect(str(path))
            with client.makefile("rb") as stream:
                return stream.read(4) == b"RFB "
    except OSError:
        return False


def web_ready(proxy, port):
    # A different service could win the bind race after check_port(). Confirm
    # the listening socket belongs to this websockify process before probing it.
    ipv4 = int.from_bytes(socket.inet_aton(NOVNC_HOST), sys.byteorder)
    address = f"{ipv4:08X}:{port:04X}"
    with open("/proc/net/tcp") as sockets:
        next(sockets)
        listeners = {
            f"socket:[{fields[9]}]"
            for fields in map(str.split, sockets)
            if fields[1] == address and fields[3] == "0A"
        }
    if not listeners:
        return False
    try:
        fds = list(Path(f"/proc/{proxy.pid}/fd").iterdir())
    except FileNotFoundError:
        return False
    for fd in fds:
        try:
            if os.readlink(fd) in listeners:
                break
        except FileNotFoundError:
            continue
    else:
        return False

    connection = HTTPConnection(NOVNC_HOST, port, timeout=0.25)
    try:
        connection.request("HEAD", "/vnc.html")
        return connection.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def check_children(processes):
    for name, proc in processes:
        status = proc.poll()
        if status is not None:
            raise RuntimeError(f"{name} exited (status {status})")


def wait_ready(label, probe, deadline, processes, check_cancelled):
    while time.monotonic() < deadline:
        check_cancelled()
        check_children(processes)
        if probe() and time.monotonic() < deadline:
            check_cancelled()
            check_children(processes)
            return
        time.sleep(max(0, min(0.1, deadline - time.monotonic())))
    check_cancelled()
    check_children(processes)
    raise RuntimeError(f"timed out waiting for {label}")


def signal_group(proc, signum):
    try:
        os.killpg(proc.pid, signum)
        return True
    except ProcessLookupError:
        return False


def stop_child(proc):
    # websockify can fork workers that survive its main process.
    signal_group(proc, signal.SIGTERM)
    deadline = time.monotonic() + 2
    while True:
        proc.poll()
        if not signal_group(proc, 0):
            return
        if time.monotonic() >= deadline:
            signal_group(proc, signal.SIGKILL)
            proc.wait(timeout=2)
            return
        time.sleep(0.05)


def start_child(stack, processes, command, env):
    name = command[0]
    try:
        proc = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                stdout=2, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        raise RuntimeError(f"could not start {name}: {exc}") from exc
    stack.callback(stop_child, proc)
    processes.append((name, proc))
    return proc


def remove_password_link(link, password):
    if link.is_symlink() and link.readlink() == password:
        link.unlink(missing_ok=True)


def stop_new_display(pidfile, previous_pid):
    if pidfile.exists() and pidfile.read_bytes() != previous_pid:
        br.stop_display()


def run_login(check_cancelled):
    check_cancelled()
    port = novnc_port()
    check_port(port)
    novnc = Path(br.LINUX, "usr/share/novnc")
    if not novnc.is_dir():
        novnc = Path("/usr/share/novnc")
    if not (novnc / "vnc.html").is_file():
        raise RuntimeError(f"noVNC assets missing: {novnc / 'vnc.html'}")

    processes = []
    link = Path(br.REPO, "data", "epic-vnc-bridge-password")
    if link.is_symlink() and not link.exists():
        link.unlink()
    if os.path.lexists(link):
        raise RuntimeError(f"password link path already exists: {link}")

    with ExitStack() as stack:
        if br.firefox_pid() is None:
            pidfile = Path(br.XVFB_PIDFILE)
            previous_pid = pidfile.read_bytes() if pidfile.exists() else None
            stack.callback(stop_new_display, pidfile, previous_pid)
            stack.callback(br.quit_browser)
            print("starting browser", flush=True)
            br.launch(br.STORE + "/en-US/free-games")
        else:
            print("reusing the running bridge browser", flush=True)
            br.nav(br.STORE + "/en-US/free-games")
        check_cancelled()

        # tempfile creates a 0700 directory. Keep the Unix socket path short
        # and create the password at its final permissions before writing.
        login_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="epic-login-")))
        password = login_dir / "password"
        # Classic VNC authentication uses at most eight password characters.
        secret = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8))
        fd = os.open(password, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(secret + "\n")
        sock = login_dir / "vnc.sock"
        env = br.firefox_env()
        deadline = time.monotonic() + STARTUP_SECONDS
        start_child(stack, processes, ["x11vnc", "-norc", "-display", br.DISPLAY, "-auth", br.XAUTHORITY,
                                       "-rfbport", "0", "-rfbportv6", "0", "-no6", "-noipv6",
                                       "-unixsock", str(sock), "-passwdfile", str(password), "-forever"], env)
        wait_ready("x11vnc Unix socket", lambda: rfb_ready(sock), deadline, processes, check_cancelled)

        packages = Path(br.LINUX, "usr/lib/python3/dist-packages")
        if packages.is_dir():
            paths = [str(packages), env.get("PYTHONPATH", "")]
            env["PYTHONPATH"] = os.pathsep.join(filter(None, paths))
        proxy = start_child(stack, processes, ["websockify", "--web", str(novnc),
                                              "--unix-target", str(sock), f"{NOVNC_HOST}:{port}"], env)
        wait_ready("websockify serving /vnc.html", lambda: web_ready(proxy, port),
                   deadline, processes, check_cancelled)
        link.symlink_to(password)
        stack.callback(remove_password_link, link, password)
        check_cancelled()
        check_children(processes)
        print(f"noVNC ready: ssh -o ExitOnForwardFailure=yes "
              f"-L 127.0.0.1:{port}:{NOVNC_HOST}:{port} <this-vps>"
              f"  ->  http://127.0.0.1:{port}/vnc.html", flush=True)
        print(f"login password file: {password}", flush=True)

        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            check_cancelled()
            check_children(processes)
            if not br.firefox_pids():
                raise RuntimeError("the browser exited before the login completed")
            if logged_in():
                check_cancelled()
                check_children(processes)
                print("store reports logged-in; closing this session and claiming", flush=True)
                return 0
            for _ in range(10):
                check_cancelled()
                check_children(processes)
                time.sleep(0.5)
        raise RuntimeError(f"no logged-in session within {WAIT_SECONDS // 60} minutes")


def main():
    received_signal = None

    def request_stop(signum, _frame):
        nonlocal received_signal
        if received_signal is None:
            received_signal = signum

    def check_cancelled():
        if received_signal is not None:
            raise InterruptedError("manual login interrupted")

    # Defer raising until a checkpoint so a child is always registered for
    # cleanup before interruption and repeated signals cannot interrupt cleanup.
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, request_stop)

    try:
        status = run_login(check_cancelled)
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        if received_signal is None or not isinstance(exc, InterruptedError):
            print(f"error: {exc}", file=sys.stderr, flush=True)
        status = 1
    if received_signal is not None:
        print(f"manual login stopped by {signal.Signals(received_signal).name}", file=sys.stderr, flush=True)
        return 128 + received_signal
    return status


if __name__ == "__main__":
    sys.exit(main())
