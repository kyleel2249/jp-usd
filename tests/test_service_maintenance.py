import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jpstorage.engine import StorageEngine
from jpstorage.service import make_handler

TOKEN = "test-token-with-more-than-forty-characters-0123456789"


class MaintenanceApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        engine = StorageEngine(self.root / "meta")
        engine.add_member(self.root / "member")
        source = self.root / "in.bin"
        source.write_bytes(b"payload")
        self.oid = engine.put("in.bin", source)["id"]
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine, TOKEN))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def post(self, action, body):
        url = f"http://127.0.0.1:{self.server.server_address[1]}/api/objects/{self.oid}/{action}"
        headers = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
        with urlopen(Request(url, json.dumps(body).encode(), headers), timeout=5) as response:
            return json.loads(response.read())

    def test_restore_repair_delete(self):
        out = self.root / "out.bin"
        self.post("restore", {"destination": str(out)})
        self.assertEqual(out.read_bytes(), b"payload")
        self.assertEqual(self.post("repair", {})["state"], "COMMITTED")
        self.assertEqual(self.post("delete", {})["leftover_files"], [])
        with self.assertRaises(HTTPError) as caught:
            self.post("repair", {})
        self.assertEqual(caught.exception.code, 404)

    def test_relative_restore_path_is_rejected(self):
        with self.assertRaises(HTTPError) as caught:
            self.post("restore", {"destination": "relative.bin"})
        self.assertEqual(caught.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
