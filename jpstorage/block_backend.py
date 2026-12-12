"""Durable file-backed logical block device and WAL test oracle (not raw disk I/O)."""
from __future__ import annotations
import base64, hashlib, hmac, json, os, threading, uuid
from pathlib import Path

class BlockDeviceError(RuntimeError): pass
class BlockBoundsError(BlockDeviceError): pass
class BlockIntegrityError(BlockDeviceError): pass

class DurableFileBlockDevice:
    WAL_VERSION = 1
    def __init__(self, path, capacity_bytes, sector_size=512):
        if isinstance(capacity_bytes, bool) or capacity_bytes <= 0: raise ValueError("capacity_bytes must be positive")
        if isinstance(sector_size, bool) or sector_size < 512 or sector_size & (sector_size-1): raise ValueError("invalid sector_size")
        if capacity_bytes % sector_size: raise ValueError("capacity must be sector aligned")
        self.path=Path(path).resolve(); self.path.parent.mkdir(parents=True,exist_ok=True)
        self.wal_path=self.path.with_name(self.path.name+".wal")
        self.capacity_bytes=capacity_bytes; self.sector_size=sector_size; self._lock=threading.RLock()
        if not self.path.exists():
            fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
            try: os.ftruncate(fd,capacity_bytes); os.fsync(fd)
            finally: os.close(fd)
            self._sync_directory(self.path.parent)
        elif not self.path.is_file() or self.path.stat().st_size != capacity_bytes:
            raise BlockDeviceError("existing backing file has unexpected type or capacity")
        self.recover()
    @staticmethod
    def _sync_directory(directory):
        if os.name != "nt":
            fd=os.open(directory,os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
    def _check_range(self, offset, length):
        if isinstance(offset,bool) or isinstance(length,bool) or not isinstance(offset,int) or not isinstance(length,int) or offset<0 or length<=0:
            raise BlockBoundsError("invalid offset or length")
        if offset%self.sector_size or length%self.sector_size: raise BlockBoundsError("I/O must be sector aligned")
        if offset+length>self.capacity_bytes: raise BlockBoundsError("I/O exceeds device capacity")
    @staticmethod
    def _canonical(record): return json.dumps(record,sort_keys=True,separators=(",",":")).encode("ascii")
    def _write_wal(self, offset, payload):
        record={"version":self.WAL_VERSION,"transaction_id":str(uuid.uuid4()),"offset":offset,"length":len(payload),
                "sha256":hashlib.sha256(payload).hexdigest(),"data":base64.b64encode(payload).decode("ascii")}
        record["checksum"]=hashlib.sha256(self._canonical(record)).hexdigest()
        temp=self.wal_path.with_name(self.wal_path.name+"."+uuid.uuid4().hex+".tmp")
        try:
            with temp.open("xb") as stream: stream.write(self._canonical(record)); stream.flush(); os.fsync(stream.fileno())
            os.replace(temp,self.wal_path); self._sync_directory(self.wal_path.parent)
        finally: temp.unlink(missing_ok=True)
    def _load_wal(self):
        if not self.wal_path.exists(): return None
        try:
            record=json.loads(self.wal_path.read_text(encoding="ascii"))
            if not isinstance(record,dict) or record.get("version")!=self.WAL_VERSION: raise BlockIntegrityError("unsupported block WAL")
            checksum=record.pop("checksum",None); expected=hashlib.sha256(self._canonical(record)).hexdigest()
            if not isinstance(checksum,str) or not hmac.compare_digest(checksum,expected): raise BlockIntegrityError("block WAL checksum mismatch")
            payload=base64.b64decode(record["data"],validate=True); offset=record["offset"]; length=record["length"]
            self._check_range(offset,length)
            if len(payload)!=length or hashlib.sha256(payload).hexdigest()!=record.get("sha256"): raise BlockIntegrityError("WAL payload integrity failure")
            return offset,payload
        except BlockIntegrityError: raise
        except (OSError,ValueError,KeyError,TypeError) as exc: raise BlockIntegrityError("block WAL unreadable or malformed") from exc
    def _apply(self,offset,payload):
        with self.path.open("r+b",buffering=0) as stream:
            stream.seek(offset)
            if stream.write(payload)!=len(payload): raise OSError("short block write")
            os.fsync(stream.fileno())
    def recover(self):
        with self._lock:
            record=self._load_wal()
            if record is None: return {"replayed":False}
            self._apply(*record); self.wal_path.unlink(); self._sync_directory(self.wal_path.parent)
            return {"replayed":True,"bytes":len(record[1])}
    def read(self,offset,length):
        self._check_range(offset,length)
        with self._lock:
            self.recover()
            with self.path.open("rb",buffering=0) as stream:
                stream.seek(offset); payload=stream.read(length)
            if len(payload)!=length: raise OSError("short block read")
            return payload
    def write(self,offset,payload):
        if not isinstance(payload,(bytes,bytearray,memoryview)): raise TypeError("payload must be bytes-like")
        data=bytes(payload); self._check_range(offset,len(data))
        with self._lock:
            self._write_wal(offset,data); self._apply(offset,data); self.wal_path.unlink(); self._sync_directory(self.wal_path.parent)
            return {"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}
    def flush(self):
        with self._lock:
            self.recover(); fd=os.open(self.path,os.O_RDWR)
            try: os.fsync(fd)
            finally: os.close(fd)
    def read_blocks(self,lba,block_count):
        if isinstance(lba,bool) or isinstance(block_count,bool) or not isinstance(lba,int) or not isinstance(block_count,int) or lba<0 or block_count<=0:
            raise BlockBoundsError("invalid LBA or block count")
        return self.read(lba*self.sector_size,block_count*self.sector_size)
    def write_blocks(self,lba,payload):
        if isinstance(lba,bool) or not isinstance(lba,int) or lba<0: raise BlockBoundsError("invalid LBA")
        return self.write(lba*self.sector_size,payload)
