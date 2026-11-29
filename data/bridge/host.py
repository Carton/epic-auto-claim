#!/usr/bin/env python3
"""Native messaging host for the Epic Bridge extension.

Firefox starts this process when the extension connects. It exposes the extension on a
Unix socket so local scripts can drive the browser without any WebDriver or remote agent:
a client connects, writes one JSON object per line, and reads one JSON object back.
"""
import json
import os
import socket
import struct
import sys
import threading
import time

RUN_DIR = os.environ.get("EPIC_BRIDGE_RUN") or os.path.join(os.path.dirname(os.path.realpath(__file__)), "run")
SOCK = os.path.join(RUN_DIR, "bridge.sock")
LOG = os.path.join(RUN_DIR, "bridge.log")
REQUEST_TIMEOUT = 180


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def read_native():
    header = sys.stdin.buffer.read(4)
    if len(header) < 4:
        return None
    (size,) = struct.unpack("<I", header)
    return json.loads(sys.stdin.buffer.read(size))


def write_native(obj):
    data = json.dumps(obj).encode()
    with sys.stdout.lock:
        sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
        sys.stdout.buffer.flush()


pending = {}  # request id -> threading.Event; the answer is stored in replies
replies = {}
counter = [0]
lock = threading.Lock()
sys.stdout.lock = threading.Lock()


def native_reader():
    while True:
        try:
            msg = read_native()
        except (ValueError, struct.error) as e:
            log("native protocol error: %s" % e)
            msg = None
        if msg is None:
            log("extension disconnected; exiting")
            fail_all("extension disconnected")
            os._exit(0)
        rid = msg.get("id")
        with lock:
            if rid in pending:
                replies[rid] = msg
                pending.pop(rid).set()


def fail_all(reason):
    with lock:
        events = list(pending.items())
        pending.clear()
    for rid, ev in events:
        replies[rid] = {"id": rid, "error": reason}
        ev.set()


def call(cmd, timeout=REQUEST_TIMEOUT, **kw):
    """Send a command to the extension and wait for its reply."""
    with lock:
        counter[0] += 1
        rid = counter[0]
        ev = threading.Event()
        pending[rid] = ev
    msg = dict(kw, id=rid, cmd=cmd)
    try:
        write_native(msg)
    except (BrokenPipeError, ValueError, OSError) as e:
        with lock:
            pending.pop(rid, None)
        raise RuntimeError("extension is not connected: %s" % e)
    if not ev.wait(timeout):
        with lock:
            pending.pop(rid, None)
        raise RuntimeError("bridge request timed out after %ss: %s" % (timeout, cmd))
    return replies.pop(rid)


def keepalive():
    # Messages on the port count as activity for the extension's event page, which would
    # otherwise be suspended while idle and drop the connection.
    while True:
        time.sleep(10)
        try:
            write_native({"cmd": "keepalive"})
        except (BrokenPipeError, ValueError, OSError):
            return


def serve(conn):
    with conn:
        conn.settimeout(30)
        buf = b""
        try:
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
            req = json.loads(buf)
            if not isinstance(req, dict):
                raise ValueError("request must be a JSON object")
            timeout = min(float(req.pop("timeout", REQUEST_TIMEOUT)), 900)
            reply = call(req.pop("cmd"), timeout, **req)
        except Exception as e:  # report every failure to the client, never kill the host
            reply = {"id": 0, "error": "%s: %s" % (type(e).__name__, e)}
        conn.sendall(json.dumps(reply).encode() + b"\n")


def main():
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCK)
    os.chmod(SOCK, 0o600)
    server.listen(8)
    log("host started; listening on %s" % SOCK)
    threading.Thread(target=native_reader, daemon=True).start()
    threading.Thread(target=keepalive, daemon=True).start()
    while True:
        conn, _ = server.accept()
        threading.Thread(target=serve, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
