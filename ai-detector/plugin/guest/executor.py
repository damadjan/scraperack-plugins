#!/usr/bin/python3
"""ai-detector executor, started by the guest agent in the plugin's pool.

The pool's preload ("models") loads the image's models and runs one check, so the snapshot
holds them ready in memory. A restored VM still faults its memory in page by page on first
use (about 100 s for the 1.7 GB of weights under nested virtualization), so the preload
that follows every restore starts the same check in the background and answers at once:
an idle warm VM has touched its weights before a real check arrives, and a check that comes
during the warm-up waits for it. Payloads: {"encoding": "ai-detector-check", "text": "..."}.
Values come back as {"encoding": "json", "data": ...}.
"""
import json
import socket
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import detector  # noqa: E402

SOCKET = Path("/tmp/scraperack-executor.sock")
WARM_UP = ("This sentence only warms the models up before the snapshot is taken. " * 12).strip()
loaded = None
busy = threading.Lock()  # one check at a time: a check uses every vCPU


def models():
    global loaded
    with busy:
        if loaded is None:
            loaded = detector.Detector()
            loaded.check(WARM_UP)
    return loaded


def warm_up():
    """After a restore: touch the weights again while the VM is idle."""
    if busy.acquire(blocking=False):
        def run():
            try:
                loaded.check(WARM_UP)
            except Exception:
                pass
            finally:
                busy.release()
        threading.Thread(target=run, daemon=True).start()


def check(text):
    instance = models()
    with busy:
        return instance.check(text)


def execute(payload):
    if payload.get("encoding") == "scraperack-invocation":
        payload = payload["payload"]
    encoding = payload.get("encoding")
    if encoding == "scraperack-preload":
        if loaded is None:
            models()  # before the snapshot
        else:
            warm_up()  # after a restore
        return payload["preload"]
    if encoding == "scraperack-describe":
        return models().describe()
    if encoding == "ai-detector-check":
        return check(payload.get("text"))
    raise ValueError(f"unknown payload encoding: {encoding}")


def handle(payload):
    try:
        value = {"encoding": "json", "data": execute(payload)}
        return {"result": {"value": value, "stdout": "", "stderr": ""}, "error": None, "timed_out": False}
    except BaseException:
        return {"result": {"value": None, "stdout": "", "stderr": ""},
                "error": traceback.format_exc(), "timed_out": False}


def receive(connection, size):
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            return None
        data += chunk
    return data


def main():
    SOCKET.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(SOCKET))
    server.listen(1)
    while True:
        connection, _ = server.accept()
        with connection:
            while header := receive(connection, 4):
                body = receive(connection, int.from_bytes(header, "big"))
                if body is None:
                    break
                try:
                    reply = handle(json.loads(body))
                except BaseException:
                    reply = {"result": {"value": None, "stdout": "", "stderr": ""},
                             "error": traceback.format_exc(), "timed_out": False}
                data = json.dumps(reply).encode()
                connection.sendall(len(data).to_bytes(4, "big") + data)


if __name__ == "__main__":
    main()
