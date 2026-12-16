import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugin"


class FakeCore:
    """In-memory stand-in for the controller's plugin API."""

    def __init__(self):
        self.pools, self.tasks, self.calls = {}, {}, []
        self.images = [{"id": "img-1", "name": "ai-detector-0.1.0", "compatible": True}]
        self.vms = []
        self.reply = {"status": "succeeded",
                      "value": {"encoding": "json", "data": {"verdict": "ai", "score": 91}},
                      "error": None}

    def __call__(self, method, path, body=None, timeout=60):
        service = sys.modules["service"]
        self.calls.append((method, path, body))
        parts = path.strip("/").split("/")[1:]
        if parts[0] == "images":
            return self.images
        if parts[0] == "vms":
            return self.vms
        if parts[0] == "pools":
            if method == "GET":
                return [{**pool, "ready": True} for pool in self.pools.values()]
            if method == "PUT" and parts[1] not in self.pools:
                raise service.ApiError(404, "pool not found")
            self.pools[body["name"]] = body
            return body
        if parts[0] == "tasks":
            if method == "POST":
                task = {"id": f"task-{len(self.tasks) + 1}", "status": "queued", "request": body}
                self.tasks[task["id"]] = task
                return task
            task = self.tasks[parts[1]]
            if parts[2] == "wait":
                task["status"] = self.reply["status"]
                return task
            if parts[2] == "result":
                return self.reply
        raise AssertionError(f"unexpected core call {method} {path}")


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        os.environ["SCRAPERACK_PLUGIN_DATA"] = self.data.name
        os.environ["SCRAPERACK_PLUGIN_GUEST_DISK"] = "guest-disk"
        sys.path.insert(0, str(PLUGIN))
        sys.modules.pop("service", None)
        self.service = importlib.import_module("service")
        self.core = FakeCore()
        self.service.core = self.core

    def tearDown(self):
        sys.path.remove(str(PLUGIN))
        self.data.cleanup()

    def route(self, method, path, body=None):
        return self.service.route(method, path, body or {})

    def test_settings_need_an_image_and_create_the_pool(self):
        with self.assertRaises(self.service.ApiError):
            self.route("PUT", "/api/settings", {"cpus": 2})
        self.assertEqual(self.core.pools, {})
        _, cfg = self.route("PUT", "/api/settings", {"image": "ai-detector-0.1.0", "cpus": 4})
        self.assertEqual(cfg["image"], "img-1")
        pool = self.core.pools["ai-detector"]
        self.assertEqual(pool["cpu_millis"], 4000)
        self.assertEqual(pool["preload"], ["models"])
        self.assertEqual(pool["disks"], [{"key": "guest-disk", "mount": "/tmp/scraperack/ai-detector"}])
        self.assertFalse(pool["network"])
        self.assertTrue(pool["huge_pages"])

    def test_settings_validate_limits(self):
        for body in ({"image": "img-1", "cpus": 0}, {"image": "img-1", "warm_instances": 9, "max_instances": 2},
                     {"image": "missing"}):
            with self.assertRaises(self.service.ApiError):
                self.route("PUT", "/api/settings", body)

    def test_check_runs_one_task(self):
        self.route("PUT", "/api/settings", {"image": "img-1"})
        status, result = self.route("POST", "/api/check", {"text": "some text " * 50})
        self.assertEqual(status, 200)
        self.assertEqual(result["verdict"], "ai")
        self.assertIn("total_ms", result)
        task = self.core.tasks["task-1"]["request"]
        self.assertEqual(task["pool"], "ai-detector")
        self.assertEqual(task["payload"]["encoding"], "ai-detector-check")

    def test_check_needs_text_and_an_image(self):
        with self.assertRaises(self.service.ApiError) as raised:
            self.route("POST", "/api/check", {"text": "hello"})
        self.assertEqual(raised.exception.status, 409)
        self.route("PUT", "/api/settings", {"image": "img-1"})
        for body in ({}, {"text": ""}, {"text": 5}, {"text": "a" * 100_001}):
            with self.assertRaises(self.service.ApiError):
                self.route("POST", "/api/check", body)

    def test_executor_value_errors_are_client_errors(self):
        self.route("PUT", "/api/settings", {"image": "img-1"})
        self.core.reply = {"status": "failed", "value": None,
                           "error": "Traceback ...\nValueError: text must be a non-empty string"}
        with self.assertRaises(self.service.ApiError) as raised:
            self.route("POST", "/api/check", {"text": "x " * 100})
        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(str(raised.exception), "text must be a non-empty string")

    def test_status_counts_pool_vms(self):
        self.route("PUT", "/api/settings", {"image": "img-1"})
        self.core.vms = [{"pool": "ai-detector", "task": "t"}, {"pool": "ai-detector", "task": None},
                         {"pool": "other", "task": None}]
        _, status = self.route("GET", "/api/status")
        self.assertTrue(status["ready"])
        self.assertEqual(status["vms"], {"busy": 1, "idle": 1})
        self.assertEqual(status["image"]["name"], "ai-detector-0.1.0")


if __name__ == "__main__":
    unittest.main()
