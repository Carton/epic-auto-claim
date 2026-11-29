#!/usr/bin/env python3
"""First-time (or expired) login for the Epic bridge.

Opens the claim browser (the real profile, bridge extension loaded) under noVNC and waits until
the store reports the session back; then everything is shut down and data/run-epic goes on to
run a claim immediately. ssh -L 16084:127.0.0.1:16084 <vps> and open
http://127.0.0.1:16084/vnc.html - log in in the browser window (password or the account
confirmation card); nothing else is needed.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import br

NOVNC_PORT = 16084
WAIT_SECONDS = 60 * 60
NAV = "const n=document.querySelector('egs-navigation'); return n && n.getAttribute('isloggedin')"


def log(msg):
    print(msg, flush=True)


def logged_in():
    try:
        return br.eval_js(NAV, timeout=10) == "true"
    except RuntimeError:
        return False  # mid-navigation or on a www.epicgames.com login page


def main():
    repo = br.REPO
    os.makedirs(os.path.join(repo, "data", "runtime"), exist_ok=True)
    login_dir = tempfile.mkdtemp(prefix="login.", dir=os.path.join(repo, "data", "runtime"))
    procs = []
    started_browser = br.firefox_pid() is None
    try:
        if started_browser:
            log("starting browser")
            br.launch(br.STORE + "/en-US/free-games")
        else:
            log("reusing the running bridge browser")
            br.nav(br.STORE + "/en-US/free-games")

        # noVNC: x11vnc on the bridge display, websockify with the bundled noVNC assets
        password = os.path.join(login_dir, "password")
        with open(password, "w") as f:
            f.write(subprocess.run(["openssl", "rand", "-hex", "4"], check=True, capture_output=True, text=True).stdout)
        os.chmod(password, 0o600)
        sock = os.path.join(login_dir, "vnc.sock")
        env = br.firefox_env()
        procs.append(subprocess.Popen(["x11vnc", "-display", br.DISPLAY, "-auth", br.XAUTHORITY,
                                       "-rfbport", "0", "-rfbportv6", "0", "-no6", "-noipv6",
                                       "-unixsock", sock, "-passwdfile", password, "-forever"],
                                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      start_new_session=True))
        novnc = os.path.join(br.LINUX, "usr/share/novnc")
        if not os.path.isdir(novnc):
            novnc = "/usr/share/novnc"  # a system install of the novnc package
        py = env.get("PYTHONPATH", "")
        if os.path.isdir(os.path.join(br.LINUX, "usr/lib/python3/dist-packages")):
            env["PYTHONPATH"] = os.path.join(br.LINUX, "usr/lib/python3/dist-packages") + (os.pathsep + py if py else "")
        procs.append(subprocess.Popen(["websockify", "--web", novnc,
                                       "--unix-target", sock, "127.0.0.1:%d" % NOVNC_PORT],
                                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      start_new_session=True))
        for _ in range(100):
            if os.path.exists(sock):
                break
            time.sleep(0.1)
        link = os.path.join(repo, "data", "epic-vnc-bridge-password")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(password, link)
        log("noVNC ready: ssh -L %d:127.0.0.1:%d <this-vps>  ->  http://127.0.0.1:%d/vnc.html" %
            (NOVNC_PORT, NOVNC_PORT, NOVNC_PORT))
        log("login password file: %s" % password)

        deadline = time.time() + WAIT_SECONDS
        while True:
            if not br.firefox_pids():
                log("the browser exited before the login completed")
                return 1
            if logged_in():
                log("store reports logged-in; closing this session and claiming")
                return 0
            if time.time() > deadline:
                log("no logged-in session within %d minutes" % (WAIT_SECONDS // 60))
                return 1
            time.sleep(5)
    finally:
        for p in procs:
            p.send_signal(signal.SIGTERM)
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        link = os.path.join(repo, "data", "epic-vnc-bridge-password")
        if os.path.lexists(link):
            os.remove(link)
        shutil.rmtree(login_dir, ignore_errors=True)
        if started_browser:
            br.quit_browser()
            br.stop_display()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError) as e:
        log("error: %s" % e)
        sys.exit(1)
