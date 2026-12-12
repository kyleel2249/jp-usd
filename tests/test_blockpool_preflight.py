import tempfile
import unittest
from pathlib import Path

from jpstorage.blockpool import ExtentBlockPool, MemberOffline


class BlockPoolPreflightTests(unittest.TestCase):
    def test_offline_later_member_leaves_earlier_member_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pool = ExtentBlockPool(root / "meta", extent_bytes=4096)
            for name in ("a", "b"):
                pool.add_member(name, ExtentBlockPool.create_member_image(root / name, 4096))
            allocation = pool.allocate()
            self.assertEqual([e["member_offset"] for e in allocation["extents"]], [0, 0])
            pool.set_member_online("b", False)
            with self.assertRaises(MemberOffline):
                pool.write(0, b"x" * 8192)
            self.assertEqual(pool.read(0, 4096), bytes(4096))


if __name__ == "__main__":
    unittest.main()
