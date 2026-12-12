"""Verified GPT reservation binding and bounded partition-I/O contract.

The map layer consumes the read-only VERIFY result from PhysicalExtentProvider.ps1
and binds it to the mirrored transactional allocator. The I/O wrapper deliberately
requires an injected native transport and fresh identity probe; this module does
not guess a Windows device path or open PhysicalDrive itself.
"""
from __future__ import annotations

import hashlib
import re
import threading
import uuid
from dataclasses import dataclass
from typing import Callable, Protocol

from .extent_allocator import ExtentAllocatorError, TransactionalExtentAllocator


GPT_PARTITION_TYPE = "B5A7D8F1-9E43-4F3A-9A11-4D5055534401"
PROVIDER_ALIGNMENT = 1024 * 1024
MAX_TRANSFER_BYTES = 64 * 1024


class PhysicalExtentError(RuntimeError):
    """A reservation or physical-device identity failed validation."""


class PhysicalIdentityChanged(PhysicalExtentError):
    """The live device no longer matches the committed extent identity."""


@dataclass(frozen=True)
class VerifiedPartition:
    disk_unique_id: str
    partition_guid: str
    disk_number: int
    partition_number: int
    disk_size_bytes: int
    offset_bytes: int
    length_bytes: int
    logical_sector_size: int
    physical_sector_size: int
    layout_sha256: str

    @classmethod
    def from_provider(cls, value: dict) -> "VerifiedPartition":
        if not isinstance(value, dict) or value.get("State") != "VERIFIED_GPT_RESERVATION":
            raise PhysicalExtentError("Only a successful read-only GPT VERIFY result can be registered.")
        partition_type = value.get("GPTPartitionType")
        if not isinstance(partition_type, str) or partition_type.upper() != GPT_PARTITION_TYPE:
            raise PhysicalExtentError("Partition type is not the JP-USD reservation type.")
        if value.get("Mode") != "READ_ONLY_VERIFICATION":
            raise PhysicalExtentError("Provider result is not marked read-only verification.")
        paths = value.get("AccessPaths", [])
        if not isinstance(paths, list) or paths:
            raise PhysicalExtentError("Mounted or path-exposed reservations cannot be registered.")
        try:
            disk_id = value["DiskUniqueId"]
            guid = str(uuid.UUID(value["PartitionGuid"]))
            disk_number = value["DiskNumber"]
            part_number = value["PartitionNumber"]
            disk_size = value["DiskSizeBytes"]
            offset = value["OffsetBytes"]
            length = value["LengthBytes"]
            logical = value["LogicalSectorSize"]
            physical = value["PhysicalSectorSize"]
            fingerprint = value["LayoutSha256"]
        except (KeyError, TypeError, ValueError) as exc:
            raise PhysicalExtentError("Provider verification result is incomplete or malformed.") from exc
        if not isinstance(disk_id, str) or not disk_id.strip():
            raise PhysicalExtentError("Stable disk UniqueId is mandatory.")
        ints = (disk_number, part_number, disk_size, offset, length, logical, physical)
        if any(isinstance(x, bool) or not isinstance(x, int) for x in ints):
            raise PhysicalExtentError("Device geometry fields must be integers.")
        if disk_number < 0 or part_number < 1 or disk_size <= 0 or offset < 0 or length <= 0:
            raise PhysicalExtentError("Device geometry is outside valid bounds.")
        if logical not in (512, 4096) or physical not in (512, 4096) or physical < logical:
            raise PhysicalExtentError("Unsupported logical/physical sector geometry.")
        if offset % PROVIDER_ALIGNMENT or length % PROVIDER_ALIGNMENT:
            raise PhysicalExtentError("Reservation must be 1 MiB aligned.")
        if offset + length > disk_size or length % logical:
            raise PhysicalExtentError("Reservation exceeds disk bounds or sector alignment.")
        if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", fingerprint):
            raise PhysicalExtentError("A current SHA-256 layout fingerprint is mandatory.")
        return cls(
            disk_unique_id=disk_id, partition_guid=guid, disk_number=disk_number,
            partition_number=part_number, disk_size_bytes=disk_size,
            offset_bytes=offset, length_bytes=length, logical_sector_size=logical,
            physical_sector_size=physical, layout_sha256=fingerprint.lower(),
        )

    @property
    def member_id(self) -> str:
        digest = hashlib.sha256(
            (self.disk_unique_id + "\0" + self.partition_guid).encode("utf-8")
        ).hexdigest()
        return "gpt-" + digest[:48]

    def identity_record(self) -> dict:
        return {
            "provider": "windows-gpt",
            "disk_unique_id": self.disk_unique_id,
            "partition_guid": self.partition_guid,
            "disk_number_at_verification": self.disk_number,
            "partition_number_at_verification": self.partition_number,
            "disk_size_bytes_at_verification": self.disk_size_bytes,
            "partition_offset_bytes": self.offset_bytes,
            "partition_length_bytes": self.length_bytes,
            "logical_sector_size": self.logical_sector_size,
            "physical_sector_size": self.physical_sector_size,
            "layout_sha256_at_verification": self.layout_sha256,
            "partition_type": GPT_PARTITION_TYPE,
        }


class PhysicalExtentMap:
    """Bind verified GPT reservations to the crash-consistent mirrored map.

    Registration is idempotent across a process crash between member creation
    and extent reservation. A repeated import must match the full identity.
    """

    def __init__(self, allocator: TransactionalExtentAllocator):
        self.allocator = allocator

    def register_verified_reservation(self, provider_result: dict) -> dict:
        part = VerifiedPartition.from_provider(provider_result)
        identity = part.identity_record()
        state = self.allocator.status()
        existing = state["members"].get(part.member_id)
        if existing is None:
            self.allocator.add_member(
                part.member_id, part.length_bytes, part.logical_sector_size,
                identity=identity,
            )
        elif (existing.get("identity") != identity
              or existing.get("capacity_bytes") != part.length_bytes
              or existing.get("sector_size") != part.logical_sector_size):
            raise PhysicalExtentError("Existing member ID is bound to a different physical identity.")
        reservation_key = part.member_id + ":" + part.partition_guid
        state = self.allocator.status()
        prior = next(
            (e for e in state["extents"] if e["reservation_id"] == reservation_key),
            None,
        )
        if prior is None:
            extent = self.allocator.reserve(
                part.member_id, 0, part.length_bytes,
                reservation_id=reservation_key,
            )
        else:
            if (prior["member_id"] != part.member_id or prior["offset"] != 0
                    or prior["length"] != part.length_bytes or prior["state"] != "RESERVED"):
                raise PhysicalExtentError("Existing reservation GUID maps to conflicting extents.")
            extent = dict(prior, generation=state["generation"])
        return {
            "state": "MAPPED_NOT_IO_READY",
            "member_id": part.member_id,
            "reservation_id": reservation_key,
            "partition_guid": part.partition_guid,
            "physical_offset_bytes": part.offset_bytes,
            "length_bytes": part.length_bytes,
            "logical_sector_size": part.logical_sector_size,
            "layout_sha256": part.layout_sha256,
            "allocator_generation": extent["generation"],
            "io_enabled": False,
            "reason": "No native Windows partition transport is registered; Storport exposure remains disabled.",
        }

    def open_verified_member(
        self,
        provider_result: dict,
        transport_factory: Callable[["VerifiedPartition"], "PartitionTransport"],
        identity_probe: Callable[["VerifiedPartition"], dict],
        *,
        allow_writes: bool = False,
    ) -> "VerifiedPartitionBlockDevice":
        part = VerifiedPartition.from_provider(provider_result)
        state = self.allocator.status()
        member = state["members"].get(part.member_id)
        if member is None or member.get("identity") != part.identity_record():
            raise PhysicalExtentError("Physical member is not committed in the persistent extent map.")
        reservation_key = part.member_id + ":" + part.partition_guid
        extent = next(
            (e for e in state["extents"] if e["reservation_id"] == reservation_key),
            None,
        )
        if (extent is None or extent["member_id"] != part.member_id
                or extent["offset"] != 0 or extent["length"] != part.length_bytes
                or extent["state"] != "RESERVED"):
            raise PhysicalExtentError("Exact GPT reservation is not present in the committed extent map.")

        def mapping_guard() -> bool:
            current = self.allocator.status()
            current_member = current["members"].get(part.member_id)
            current_extent = next(
                (e for e in current["extents"] if e["reservation_id"] == reservation_key),
                None,
            )
            return (
                current_member is not None
                and current_member.get("identity") == part.identity_record()
                and current_extent is not None
                and current_extent["member_id"] == part.member_id
                and current_extent["offset"] == 0
                and current_extent["length"] == part.length_bytes
                and current_extent["state"] == "RESERVED"
            )

        return VerifiedPartitionBlockDevice(
            part, transport_factory, identity_probe,
            allow_writes=allow_writes, mapping_guard=mapping_guard,
        )


class PartitionTransport(Protocol):
    def read_at(self, offset: int, length: int) -> bytes: ...
    def write_at(self, offset: int, data: bytes) -> None: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...


class VerifiedPartitionBlockDevice:
    """Bounded I/O gate around a platform transport with identity revalidation.

    A native Windows implementation must provide a transport that opens only the
    exact partition represented by the verified descriptor, obtains the required
    device/partition locks, and implements durable flush semantics. The wrapper
    rejects stale identity before each operation and bounds every transfer.
    """

    def __init__(
        self,
        partition: VerifiedPartition,
        transport_factory: Callable[[VerifiedPartition], PartitionTransport],
        identity_probe: Callable[[VerifiedPartition], dict],
        *,
        allow_writes: bool = False,
        max_transfer_bytes: int = MAX_TRANSFER_BYTES,
        mapping_guard: Callable[[], bool] | None = None,
    ):
        if max_transfer_bytes <= 0 or max_transfer_bytes > MAX_TRANSFER_BYTES:
            raise ValueError("max_transfer_bytes must be between 1 and 65536")
        if max_transfer_bytes % partition.logical_sector_size:
            raise ValueError("max_transfer_bytes must be sector aligned")
        self.partition = partition
        self._factory = transport_factory
        self._probe = identity_probe
        self.allow_writes = allow_writes
        self.max_transfer_bytes = max_transfer_bytes
        self._mapping_guard = mapping_guard or (lambda: True)
        self._lock = threading.RLock()
        self._transport: PartitionTransport | None = None

    def _assert_identity(self) -> None:
        try:
            live = self._probe(self.partition)
        except Exception as exc:
            self.close()
            raise PhysicalIdentityChanged("Live identity probe failed; physical I/O is fenced.") from exc
        try:
            mapped = self._mapping_guard()
        except Exception as exc:
            self.close()
            raise PhysicalIdentityChanged("Committed extent-map validation failed; physical I/O is fenced.") from exc
        if not mapped:
            self.close()
            raise PhysicalIdentityChanged("Committed extent-map membership changed; physical I/O is fenced.")
        expected = self.partition.identity_record()
        if not isinstance(live, dict):
            self.close()
            raise PhysicalIdentityChanged("Live identity probe returned no identity.")
        required = {
            "disk_unique_id": expected["disk_unique_id"],
            "partition_guid": expected["partition_guid"],
            "partition_offset_bytes": expected["partition_offset_bytes"],
            "partition_length_bytes": expected["partition_length_bytes"],
            "logical_sector_size": expected["logical_sector_size"],
            "layout_sha256": self.partition.layout_sha256,
        }
        if any(live.get(key) != value for key, value in required.items()):
            self.close()
            raise PhysicalIdentityChanged("Physical disk identity or partition layout changed.")

    def open(self) -> None:
        with self._lock:
            if self._transport is not None:
                return
            self._assert_identity()
            candidate = self._factory(self.partition)
            try:
                self._assert_identity()
            except Exception:
                candidate.close()
                raise
            self._transport = candidate

    def _check_range(self, offset: int, length: int) -> None:
        if any(isinstance(x, bool) or not isinstance(x, int) for x in (offset, length)):
            raise ValueError("offset and length must be integers")
        if offset < 0 or length <= 0 or length > self.max_transfer_bytes:
            raise PhysicalExtentError("I/O length is empty, negative, or exceeds the transfer cap.")
        if offset % self.partition.logical_sector_size or length % self.partition.logical_sector_size:
            raise PhysicalExtentError("I/O is not aligned to the partition logical sector size.")
        if offset + length > self.partition.length_bytes:
            raise PhysicalExtentError("I/O exceeds the verified partition bounds.")

    def read(self, offset: int, length: int) -> bytes:
        self._check_range(offset, length)
        with self._lock:
            self.open()
            self._assert_identity()
            assert self._transport is not None
            try:
                data = self._transport.read_at(offset, length)
            except Exception:
                self.close()
                raise
            if not isinstance(data, bytes) or len(data) != length:
                self.close()
                raise PhysicalExtentError("Native transport returned a short or invalid read.")
            return data

    def write(self, offset: int, data: bytes) -> None:
        if not self.allow_writes:
            raise PhysicalExtentError("Physical writes are disabled until the native transport passes its release gates.")
        if not isinstance(data, bytes):
            raise TypeError("write data must be bytes")
        self._check_range(offset, len(data))
        with self._lock:
            self.open()
            self._assert_identity()
            assert self._transport is not None
            try:
                self._transport.write_at(offset, data)
            except Exception:
                self.close()
                raise

    def flush(self) -> None:
        with self._lock:
            self.open()
            self._assert_identity()
            assert self._transport is not None
            try:
                self._transport.flush()
            except Exception:
                self.close()
                raise

    def close(self) -> None:
        with self._lock:
            transport, self._transport = self._transport, None
            if transport is not None:
                transport.close()
