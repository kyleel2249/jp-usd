import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jpstorage.auth_guard import AuthThrottle
from jpstorage.engine import StorageEngine
from jpstorage.service import make_handler

TOKEN = "test-token-with-more-than-forty-characters-0123456789"


class AdvancedApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.engine = StorageEngine(self.root / "meta")
        self.throttle = AuthThrottle(max_failures=3, window_seconds=60, lockout_seconds=60)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0),
                                          make_handler(self.engine, TOKEN, throttle=self.throttle))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def call(self, path, method="GET", body=None, token=TOKEN, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(self.base + path, data=data, headers=headers, method=method)
        with urlopen(req, timeout=5) as response:
            payload = response.read()
            return response.status, (payload.decode() if raw else json.loads(payload)), response.headers

    def test_health_is_public_and_minimal(self):
        status, body, _ = self.call("/api/health", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(set(body), {"status", "version"})

    def test_metrics_requires_token_and_reports_series(self):
        with self.assertRaises(HTTPError) as caught:
            self.call("/api/metrics", token=None)
        self.assertEqual(caught.exception.code, 401)
        status, text, headers = self.call("/api/metrics", raw=True)
        self.assertEqual(status, 200)
        self.assertIn("jpusd_members", text)
        self.assertIn("text/plain", headers["Content-Type"])

    def test_console_has_security_headers(self):
        _, _, headers = self.call("/", token=None, raw=True)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_scrub_endpoint_runs_in_background(self):
        status, body, _ = self.call("/api/scrub", "POST")
        self.assertEqual(status, 202)
        self.assertTrue(body["started"])
        deadline = time.time() + 10
        while time.time() < deadline:
            _, state, _ = self.call("/api/scrub")
            if not state["running"] and state["last_result"]:
                break
            time.sleep(0.05)
        self.assertFalse(state["running"])
        self.assertEqual(state["last_result"]["objects_checked"], 0)

    def test_scrub_rejects_non_boolean_auto_repair(self):
        with self.assertRaises(HTTPError) as caught:
            self.call("/api/scrub", "POST", {"auto_repair": "yes"})
        self.assertEqual(caught.exception.code, 400)

    def test_repeated_bad_tokens_trigger_lockout(self):
        for _ in range(3):
            with self.assertRaises(HTTPError) as caught:
                self.call("/api/status", token="wrong-token")
            self.assertEqual(caught.exception.code, 403)
        with self.assertRaises(HTTPError) as caught:
            self.call("/api/status", token=TOKEN)
        self.assertEqual(caught.exception.code, 429)
        self.assertIn("Retry-After", caught.exception.headers)


if __name__ == "__main__":
    unittest.main()
