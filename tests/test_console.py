import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from jpstorage import console
from jpstorage.engine import StorageEngine


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name).resolve()
        self.engine = StorageEngine(self.dir / "meta")
        handler = console.make_handler(self.engine, "t" * 48)
        handler.log_message = lambda *a: None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None, headers=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}{path}",
            None if body is None else json.dumps(body).encode(),
            {"Authorization": "Bearer " + "t" * 48, **(headers or {})})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read(), error.headers

    def test_console_has_panel_and_csp(self):
        status, body, headers = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Health and maintenance", body)
        self.assertEqual(headers["Content-Security-Policy"].count("sha256-"), 2)

    def test_foreign_host_rejected(self):
        self.assertEqual(self.call("/api/status", headers={"Host": "evil.example"})[0], 421)

    def test_member_scrub_and_health(self):
        member = {"path": str(self.dir / "m1")}
        status, body, _ = self.call("/api/members", member)
        self.assertEqual(status, 201)
        self.assertEqual(self.call("/api/members", member)[0], 409)
        source = self.dir / "a.txt"
        source.write_text("data")
        self.engine.put("a.txt", source)
        next((self.dir / "m1" / ".jp-usd" / "objects").iterdir()).write_text("bad")
        report = json.loads(self.call("/api/scrub", {"repair": False})[1])
        self.assertEqual(report["failed"], ["a.txt"])
        mid = json.loads(body)["id"]
        self.assertEqual(self.call(f"/api/members/{mid}/state", {"enabled": False})[0], 200)
        self.assertEqual(self.call("/api/health")[0], 200)
        self.assertTrue(self.engine.audit.verify()["valid"])

    def test_rejected_member_creates_no_directory(self):
        inside = self.dir / "meta" / "x"
        self.assertEqual(self.call("/api/members", {"path": str(inside)})[0], 409)
        self.assertFalse(inside.exists())

    def test_cached_audit_detects_tampering(self):
        self.engine.audit.append({"n": 1})
        path = self.engine.audit.path
        path.write_text(path.read_text().replace('"n": 1', '"n": 2'))
        with self.assertRaises(Exception):
            self.engine.audit.append({"n": 3})


if __name__ == "__main__":
    unittest.main()
