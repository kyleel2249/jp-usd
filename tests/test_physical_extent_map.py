import tempfile
import unittest
import uuid
from pathlib import Path

from jpstorage.extent_allocator import TransactionalExtentAllocator
from jpstorage.physical_extent_map import (
    GPT_PARTITION_TYPE, PhysicalExtentError, PhysicalExtentMap,
    PhysicalIdentityChanged, VerifiedPartition, VerifiedPartitionBlockDevice,
)


def provider_result(**overrides):
    value = {
        "State": "VERIFIED_GPT_RESERVATION",
        "Mode": "READ_ONLY_VERIFICATION",
        "DiskUniqueId": "SCSI\\\\DISK&VEN_TEST&PROD_UNIT\\\\SERIAL-01",
        "DiskNumber": 2,
        "DiskSizeBytes": 512 * 1024 * 1024,
        "LogicalSectorSize": 4096,
        "PhysicalSectorSize": 4096,
        "PartitionGuid": "b5a7d8f1-9e43-4f3a-9a11-4d5055534402",
        "PartitionNumber": 4,
        "OffsetBytes": 64 * 1024 * 1024,
        "LengthBytes": 128 * 1024 * 1024,
        "GPTPartitionType": GPT_PARTITION_TYPE,
        "LayoutSha256": "a" * 64,
        "AccessPaths": [],
    }
    value.update(overrides)
    return value


class FakeTransport:
    def __init__(self):
        self.data = {}
        self.closed = False
        self.flushes = 0

    def read_at(self, offset, length):
        return self.data.get(offset, bytes(length))

    def write_at(self, offset, data):
        self.data[offset] = bytes(data)

    def flush(self):
        self.flushes += 1

    def close(self):
        self.closed = True


class PhysicalExtentMapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.roots = (root / "meta-a", root / "meta-b")
        self.allocator = TransactionalExtentAllocator(self.roots)
        self.mapper = PhysicalExtentMap(self.allocator)

    def tearDown(self):
        self.temp.cleanup()

    def test_verified_reservation_is_bound_to_persistent_member_and_extent(self):
        result = self.mapper.register_verified_reservation(provider_result())
        self.assertEqual(result["state"], "MAPPED_NOT_IO_READY")
        self.assertFalse(result["io_enabled"])
        reopened = TransactionalExtentAllocator(self.roots)
        member = reopened.status()["members"][result["member_id"]]
        self.assertEqual(member["identity"]["disk_unique_id"], provider_result()["DiskUniqueId"])
        self.assertEqual(member["identity"]["partition_offset_bytes"], 64 * 1024 * 1024)
        extent = reopened.status()["extents"][0]
        self.assertEqual(extent["offset"], 0)
        self.assertEqual(extent["length"], 128 * 1024 * 1024)

    def test_registration_is_idempotent_after_restart(self):
        first = self.mapper.register_verified_reservation(provider_result())
        second = PhysicalExtentMap(TransactionalExtentAllocator(self.roots)).register_verified_reservation(provider_result())
        self.assertEqual(first["member_id"], second["member_id"])
        self.assertEqual(first["reservation_id"], second["reservation_id"])
        self.assertEqual(len(TransactionalExtentAllocator(self.roots).status()["extents"]), 1)

    def test_rejects_wrong_type_mounted_or_invalid_layout(self):
        for override in (
            {"GPTPartitionType": "00000000-0000-0000-0000-000000000000"},
            {"AccessPaths": ["\\\\?\\Volume{abc}\\"]},
            {"LayoutSha256": "not-a-digest"},
            {"OffsetBytes": 1},
            {"LengthBytes": 0},
        ):
            with self.subTest(override=override):
                with self.assertRaises(PhysicalExtentError):
                    VerifiedPartition.from_provider(provider_result(**override))

    def test_rejects_conflicting_identity_for_existing_member(self):
        self.mapper.register_verified_reservation(provider_result())
        with self.assertRaises(PhysicalExtentError):
            self.mapper.register_verified_reservation(provider_result(DiskUniqueId="different-disk"))

    def test_backend_open_requires_committed_map_and_is_fenced_after_release(self):
        result = provider_result()
        mapped = self.mapper.register_verified_reservation(result)
        part = VerifiedPartition.from_provider(result)
        transport = FakeTransport()
        live = {
            "disk_unique_id": part.disk_unique_id,
            "partition_guid": part.partition_guid,
            "partition_offset_bytes": part.offset_bytes,
            "partition_length_bytes": part.length_bytes,
            "logical_sector_size": part.logical_sector_size,
            "layout_sha256": part.layout_sha256,
        }
        device = self.mapper.open_verified_member(
            result, lambda _: transport, lambda _: dict(live), allow_writes=True,
        )
        self.assertEqual(device.read(0, 4096), bytes(4096))
        self.allocator.release(mapped["reservation_id"])
        with self.assertRaises(PhysicalIdentityChanged):
            device.read(0, 4096)
        self.assertTrue(transport.closed)

    def test_backend_cannot_open_unregistered_member(self):
        part = VerifiedPartition.from_provider(provider_result())
        with self.assertRaises(PhysicalExtentError):
            self.mapper.open_verified_member(
                provider_result(), lambda _: FakeTransport(), lambda _: {
                    "disk_unique_id": part.disk_unique_id,
                    "partition_guid": part.partition_guid,
                    "partition_offset_bytes": part.offset_bytes,
                    "partition_length_bytes": part.length_bytes,
                    "logical_sector_size": part.logical_sector_size,
                    "layout_sha256": part.layout_sha256,
                },
            )


class VerifiedPartitionBlockDeviceTests(unittest.TestCase):
    def setUp(self):
        self.partition = VerifiedPartition.from_provider(provider_result())
        self.transport = FakeTransport()
        self.live = {
            "disk_unique_id": self.partition.disk_unique_id,
            "partition_guid": self.partition.partition_guid,
            "partition_offset_bytes": self.partition.offset_bytes,
            "partition_length_bytes": self.partition.length_bytes,
            "logical_sector_size": self.partition.logical_sector_size,
            "layout_sha256": self.partition.layout_sha256,
        }
        self.device = VerifiedPartitionBlockDevice(
            self.partition, lambda _: self.transport, lambda _: dict(self.live),
            allow_writes=True,
        )

    def test_bounded_aligned_read_write_flush(self):
        payload = b"X" * 4096
        self.device.write(4096, payload)
        self.assertEqual(self.device.read(4096, 4096), payload)
        self.device.flush()
        self.assertEqual(self.transport.flushes, 1)

    def test_rejects_out_of_bounds_unaligned_and_oversized_io(self):
        with self.assertRaises(PhysicalExtentError):
            self.device.read(1, 4096)
        with self.assertRaises(PhysicalExtentError):
            self.device.read(self.partition.length_bytes - 4096, 8192)
        with self.assertRaises(PhysicalExtentError):
            self.device.read(0, 65536 + 4096)

    def test_revalidates_identity_before_each_operation_and_closes_on_change(self):
        self.device.open()
        self.live["partition_guid"] = str(uuid.uuid4())
        with self.assertRaises(PhysicalIdentityChanged):
            self.device.read(0, 4096)
        self.assertTrue(self.transport.closed)

    def test_writes_disabled_by_default(self):
        device = VerifiedPartitionBlockDevice(
            self.partition, lambda _: self.transport, lambda _: dict(self.live)
        )
        with self.assertRaises(PhysicalExtentError):
            device.write(0, b"Z" * 4096)

    def test_identity_probe_error_closes_transport_and_fails_closed(self):
        should_fail = False
        def probe(_):
            if should_fail:
                raise OSError("device query failed")
            return dict(self.live)
        device = VerifiedPartitionBlockDevice(
            self.partition, lambda _: self.transport, probe,
        )
        device.open()
        should_fail = True
        with self.assertRaises(PhysicalIdentityChanged):
            device.read(0, 4096)
        self.assertTrue(self.transport.closed)

    def test_native_transport_short_read_fails_closed(self):
        class ShortRead(FakeTransport):
            def read_at(self, offset, length):
                return b"short"
        device = VerifiedPartitionBlockDevice(
            self.partition, lambda _: ShortRead(), lambda _: dict(self.live)
        )
        with self.assertRaises(PhysicalExtentError):
            device.read(0, 4096)


if __name__ == "__main__":
    unittest.main()
