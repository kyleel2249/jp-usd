import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jpstorage.array import ArrayError, RedundantArray

REPO = Path(__file__).resolve().parents[1]


class ArrayCommandLineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, *args):
        done = subprocess.run([sys.executable, "-m", "jpstorage.array_cli", "--root",
                               str(self.root / "meta"), *args],
                              cwd=REPO, capture_output=True, text=True, timeout=120)
        return done.returncode, json.loads(done.stdout or done.stderr)

    def test_data_survives_losing_and_rebuilding_a_disk(self):
        members = [str(self.root / f"m{i}") for i in range(3)]
        code, body = self.run_cli("create", "raid5", *members, "--image-bytes", str(4 << 20))
        self.assertEqual((code, body["health"]), (0, "healthy"))
        self.assertEqual(self.run_cli("disk", "create", "data", str(2 << 20))[0], 0)
        self.run_cli("disk", "attach", "data")
        source = self.root / "source"
        source.write_bytes(os.urandom(1_500_001))
        self.assertEqual(self.run_cli("disk", "import", "data", str(source))[0], 0)

        os.remove(members[1])
        code, body = self.run_cli("status")
        self.assertEqual((code, body["health"]), (2, "degraded"))
        copy = self.root / "copy"
        self.run_cli("disk", "export", "data", str(copy), "--bytes", str(source.stat().st_size))
        self.assertEqual(copy.read_bytes(), source.read_bytes())

        spare = self.root / "spare"
        with spare.open("wb") as stream:
            stream.truncate(4 << 20)
        self.assertEqual(self.run_cli("replace", "1", str(spare))[0], 2)  # degraded until rebuilt
        self.assertTrue(self.run_cli("rebuild", "1")[1]["complete"])
        self.assertTrue(self.run_cli("scrub")[1]["clean"])
        self.assertEqual(self.run_cli("status")[0], 0)
        self.assertEqual(self.run_cli("disk", "export", "data", str(copy))[0], 1)  # no overwrite

    def test_two_links_to_one_file_are_not_two_members(self):
        first = self.root / "a"
        with first.open("wb") as stream:
            stream.truncate(1 << 20)
        os.link(first, self.root / "b")
        with self.assertRaises((ArrayError, ValueError)):
            RedundantArray.create(self.root / "meta", "mirror", [first, self.root / "b"])
        self.assertEqual(first.read_bytes(), bytes(1 << 20))


if __name__ == "__main__":
    unittest.main()
