"""Scraperack ai-detector plugin: scores whether text was written by AI, on CPU in microVMs.

One pool runs an ai-detector image (an ONNX text classifier, its tokenizer and thresholds).
Its snapshot holds the model loaded, so a check lands in a ready VM. Each check is one core
task; parallel checks spread over the pool's VMs up to its limit, extra ones queue.

Standard library only: the plugin installs without downloading anything.
"""
import http.client
import json
import os
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingUnixStreamServer
from urllib.parse import unquote, urlsplit

PLUGIN = os.environ.get("SCRAPERACK_PLUGIN_NAME", "ai-detector")
PLUGIN_SOCKET = os.environ.get("SCRAPERACK_PLUGIN_SOCKET", "/tmp/scraperack-ai-detector.sock")
CORE_SOCKET = os.environ.get("SCRAPERACK_CORE_SOCKET", "/tmp/scraperack-core.sock")
DATA = Path(os.environ.get("SCRAPERACK_PLUGIN_DATA", "data"))
GUEST_DISK = os.environ.get("SCRAPERACK_PLUGIN_GUEST_DISK") or None
HERE = Path(__file__).resolve().parent

POOL = "ai-detector"
GUEST_MOUNT = "/tmp/scraperack/ai-detector"
SETTINGS = DATA / "settings.json"
FINISHED = {"succeeded", "failed", "timed_out"}
MAX_CHARS = 100_000
DEFAULTS = {"image": None, "cpus": 4, "memory_mib": 2560, "warm_instances": 1, "max_instances": 4}
LIMITS = {"cpus": (1, 32), "memory_mib": (1024, 65536), "warm_instances": (0, 64),
          "max_instances": (1, 256)}
lock = threading.Lock()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# --- Core API over the plugin's private Unix socket ---------------------------------------

class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=None):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


def core(method, path, body=None, timeout=60):
    connection = UnixConnection(CORE_SOCKET, timeout=timeout)
    try:
        headers, payload = {}, None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        data = response.read()
    finally:
        connection.close()
    if response.status >= 400:
        try:
            message = json.loads(data)["error"]
        except Exception:
            message = data.decode(errors="replace") or response.reason
        raise ApiError(response.status, message)
    return json.loads(data) if data else None


# --- Settings and the pool ----------------------------------------------------------------

def settings():
    try:
        saved = json.loads(SETTINGS.read_text())
    except (FileNotFoundError, ValueError):
        saved = {}
    return {**DEFAULTS, **{key: saved[key] for key in DEFAULTS if key in saved}}


def find_image(wanted):
    for image in core("GET", "/v1/images"):
        if wanted in (image["id"], image["name"]):
            return image
    raise ApiError(400, f"Scraperack image not found: {wanted}")


def pool_spec(cfg):
    if not GUEST_DISK:
        raise ApiError(500, "the plugin's guest disk is missing; reinstall the plugin")
    return {
        "name": POOL, "aliases": [POOL], "display_name": "AI detector",
        "image": cfg["image"],
        "cpu_millis": cfg["cpus"] * 1000, "memory_mib": cfg["memory_mib"], "disk_mib": 512,
        "warm_instances": cfg["warm_instances"], "max_instances": cfg["max_instances"],
        "timeout_secs": 300, "idle_timeout_secs": 300, "reuse": True,
        "huge_pages": True,  # a restored VM faults its weights in 2 MiB pages, not 4 KiB
        "network": False, "ports": [],
        "preload": ["models"],  # the executor loads the model before the snapshot
        "disks": [{"key": GUEST_DISK, "mount": GUEST_MOUNT}],
        "executor": ["/usr/bin/python3", f"{GUEST_MOUNT}/executor.py"],
    }


def apply_pool(cfg):
    spec = pool_spec(cfg)
    try:
        return core("PUT", f"/v1/pools/{POOL}", spec)
    except ApiError as error:
        if error.status != 404:
            raise
    return core("POST", "/v1/pools", spec)


def save_settings(request):
    with lock:
        cfg = settings()
        for key in DEFAULTS:
            if key not in request:
                continue
            if key == "image":
                cfg["image"] = find_image(str(request["image"]))["id"]
                continue
            value = int(request[key])
            low, high = LIMITS[key]
            if not low <= value <= high:
                raise ApiError(400, f"{key} must be {low}-{high}")
            cfg[key] = value
        if cfg["warm_instances"] > cfg["max_instances"]:
            raise ApiError(400, "warm_instances can't be more than max_instances")
        if not cfg["image"]:
            raise ApiError(400, "image is required: the Scraperack image built from "
                                "ai-detector/images/ai-detector")
        apply_pool(cfg)
        DATA.mkdir(parents=True, exist_ok=True)
        temporary = SETTINGS.with_suffix(".tmp")
        temporary.write_text(json.dumps(cfg, indent=2))
        temporary.replace(SETTINGS)
    return cfg


def status():
    cfg = settings()
    pool = next((p for p in core("GET", "/v1/pools") if p["name"] == POOL), None)
    vms = [vm for vm in core("GET", "/v1/vms") if vm.get("pool") == POOL]
    image = None
    if cfg["image"]:
        image = next(({"id": i["id"], "name": i["name"], "ready": i.get("ready")}
                      for i in core("GET", "/v1/images") if i["id"] == cfg["image"]), None)
    return {"settings": cfg, "image": image, "ready": bool(pool and pool.get("ready")),
            "vms": {"busy": sum(1 for vm in vms if vm.get("task")),
                    "idle": sum(1 for vm in vms if not vm.get("task"))}}


# --- Checks --------------------------------------------------------------------------------

def run_task(payload):
    task = core("POST", "/v1/tasks", {"pool": POOL, "payload": payload, "queue": True})
    while task["status"] not in FINISHED:
        task = core("GET", f"/v1/tasks/{task['id']}/wait", timeout=90)
    outcome = core("GET", f"/v1/tasks/{task['id']}/result")
    if outcome["status"] != "succeeded":
        error = (outcome.get("error") or f"check {outcome['status']}").strip().splitlines()[-1]
        status_code = 400 if error.startswith("ValueError:") else 502
        raise ApiError(status_code, error.removeprefix("ValueError: ")[:500])
    value = outcome["value"]
    if not isinstance(value, dict) or value.get("encoding") != "json":
        raise ApiError(502, "the executor returned something other than JSON")
    return value["data"]


def check(body):
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ApiError(400, "text must be a non-empty string")
    if len(text) > MAX_CHARS:
        raise ApiError(413, f"text is longer than {MAX_CHARS} characters")
    if not settings()["image"]:
        raise ApiError(409, "pick the ai-detector image in the plugin's Settings first")
    started = time.monotonic()
    result = run_task({"encoding": "ai-detector-check", "text": text})
    result["total_ms"] = round((time.monotonic() - started) * 1000)
    return result


# --- Background ------------------------------------------------------------------------------

def reconcile():
    """Make the core's pool match the settings after a (re)start."""
    while True:
        try:
            core("GET", "/v1/pools")
            break
        except Exception:
            time.sleep(1)
    cfg = settings()
    if cfg["image"]:
        try:
            apply_pool(cfg)
        except Exception:
            traceback.print_exc()


# --- HTTP ----------------------------------------------------------------------------------------

def route(method, path, body):
    parts = [unquote(part) for part in path.strip("/").split("/") if part]
    if parts == ["health"]:
        return 200, {"ok": True}
    if parts[:1] != ["api"]:
        raise ApiError(404, "not found")
    parts = parts[1:]
    if parts == ["check"] and method == "POST":
        return 200, check(body)
    if parts == ["status"] and method == "GET":
        return 200, status()
    if parts == ["settings"]:
        if method == "GET":
            return 200, settings()
        if method == "PUT":
            return 200, save_settings(body)
    if parts == ["images"] and method == "GET":
        return 200, [{"id": i["id"], "name": i["name"], "ready": i.get("ready")}
                     for i in core("GET", "/v1/images")]
    raise ApiError(404, "not found")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def address_string(self):
        return "core"

    def log_message(self, format, *args):
        pass

    def send(self, status_code, payload, content_type="application/json"):
        data = payload if isinstance(payload, bytes) else (
            b"" if payload is None else json.dumps(payload).encode())
        self.send_response(status_code)
        if status_code != 204:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if status_code != 204:
            self.wfile.write(data)

    def page(self, name):
        return self.send(200, (HERE / "gui" / name).read_bytes(), "text/html; charset=utf-8")

    def handle_method(self):
        path = urlsplit(self.path).path
        try:
            if self.command == "GET" and path.rstrip("/") in ("/gui", "/gui/index.html"):
                return self.page("index.html")
            if self.command == "GET" and path in ("/gui/app", "/gui/app/"):
                if path == "/gui/app":  # relative links need the trailing slash
                    self.send_response(301)
                    self.send_header("Location", "app/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self.page("app.html")
            if path.startswith("/gui/app/api/"):
                path = path[len("/gui/app"):]
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
            if not isinstance(body, dict):
                raise ApiError(400, "the request body must be a JSON object")
            self.send(*route(self.command, path, body))
        except ApiError as error:
            self.send(error.status, {"error": str(error)})
        except (ValueError, TypeError) as error:
            self.send(400, {"error": str(error)})
        except Exception as error:
            traceback.print_exc()
            self.send(500, {"error": str(error)})

    do_GET = do_POST = do_PUT = handle_method


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    Path(PLUGIN_SOCKET).unlink(missing_ok=True)
    server = ThreadingUnixStreamServer(PLUGIN_SOCKET, Handler)
    server.daemon_threads = True
    threading.Thread(target=reconcile, daemon=True).start()
    print(f"{PLUGIN} plugin listening on {PLUGIN_SOCKET}", file=sys.stderr, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
