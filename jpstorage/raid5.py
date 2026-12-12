"""File-backed RAID-5 reference engine.

This is a userspace test backend over regular files, NOT a raw-device driver.
It provides rotating parity, stripe write-ahead journaling and single-member
reconstruction for deterministic testing before a kernel implementation.
"""
from __future__ import annotations
import hashlib, hmac, json, os, tempfile
from pathlib import Path
from .filelock import ProcessLock

class RaidError(RuntimeError): pass
class Raid5Array:
    def __init__(self, members, block_size=4096, journal=None):
        if len(members) < 3: raise ValueError("RAID-5 requires at least three members")
        if block_size < 512 or block_size & (block_size-1): raise ValueError("block_size must be a power of two >= 512")
        self.members=[Path(p).resolve() for p in members]
        if len(set(self.members)) != len(self.members): raise ValueError("member paths must be unique")
        self.block_size=block_size; self.journal=Path(journal or (str(self.members[0])+".raid5-journal")).resolve()
        # With no dedicated journal device, keep a copy beside every member so that
        # losing one disk after a torn write cannot take the only journal with it.
        others=[] if journal else [Path(str(p)+".raid5-journal") for p in self.members[1:]]
        self.journal_copies=[self.journal]+others
        self.lock=ProcessLock(str(self.journal)+".lock")
        # Only initialise a fresh array. Recreating a lost member as an empty file
        # would make it read back as zeros instead of being reconstructed.
        if self._length()==0:
            for p in self.members:
                p.parent.mkdir(parents=True,exist_ok=True)
                p.touch(exist_ok=True)
        self.recover()
        for p in self.members:
            if p.is_file() and p.stat().st_size % block_size: raise RaidError(f"member {p} is not block aligned")
    @property
    def data_members(self): return len(self.members)-1
    @property
    def stripe_data_bytes(self): return self.data_members*self.block_size
    def _length(self):
        return max((p.stat().st_size for p in self.members if p.is_file()),default=0)
    def failed_members(self):
        length=self._length()
        return [i for i,p in enumerate(self.members) if not p.is_file() or p.stat().st_size<length]
    def _read(self, member, offset):
        path=self.members[member]
        if path.stat().st_size < offset+self.block_size and offset < self._length():
            raise OSError(f"member {path} is truncated")
        with path.open("rb") as f:
            f.seek(offset); b=f.read(self.block_size)
        return b.ljust(self.block_size,b"\0")
    def _write(self, member, offset, block):
        with self.members[member].open("r+b") as f:
            f.seek(offset); f.write(block); f.flush(); os.fsync(f.fileno())
    def _parity_index(self, stripe): return len(self.members)-1-(stripe % len(self.members))
    def _data_indices(self, stripe):
        parity=self._parity_index(stripe)
        return [i for i in range(len(self.members)) if i!=parity]
    @staticmethod
    def _xor(blocks):
        value=0
        for b in blocks: value^=int.from_bytes(b,"little")
        return value.to_bytes(len(blocks[0]),"little")
    @staticmethod
    def _canonical_json(record):
        return json.dumps(record,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
    def _sync_directory(self, directory):
        # POSIX directory-entry durability is explicitly synchronized. Python
        # does not expose a portable Windows directory FlushFileBuffers API;
        # Windows deployments must treat this engine as a test backend until
        # the native block service supplies and validates that durability gate.
        if os.name != "nt":
            fd=os.open(directory,os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
    def _validate_record(self, rec):
        if not isinstance(rec,dict) or rec.get("version") not in (1,2):
            raise RaidError("unsupported RAID journal version")
        stripe=rec.get("stripe")
        writes=rec.get("writes")
        if isinstance(stripe,bool) or not isinstance(stripe,int) or stripe<0:
            raise RaidError("invalid RAID journal stripe")
        if not isinstance(writes,list) or len(writes)!=len(self.members):
            raise RaidError("invalid or incomplete RAID journal")
        seen=set()
        for item in writes:
            if not isinstance(item,dict):
                raise RaidError("invalid RAID journal write entry")
            member=item.get("member")
            encoded=item.get("data")
            if isinstance(member,bool) or not isinstance(member,int) or not 0<=member<len(self.members) or member in seen:
                raise RaidError("invalid or duplicate RAID journal member")
            if not isinstance(encoded,str):
                raise RaidError("invalid RAID journal block data")
            try: block=bytes.fromhex(encoded)
            except ValueError as exc: raise RaidError("invalid RAID journal block encoding") from exc
            if len(block)!=self.block_size:
                raise RaidError("RAID journal block has an invalid length")
            seen.add(member)
        if seen!=set(range(len(self.members))):
            raise RaidError("RAID journal does not cover every member")
    def _atomic_write(self, path, data):
        path.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=".raid5-wal-",dir=path.parent)
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,path)
            self._sync_directory(path.parent)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    def _journal_write(self, record):
        payload=dict(record)
        payload["version"]=2
        payload.pop("checksum",None)
        payload["checksum"]=hashlib.sha256(self._canonical_json(payload)).hexdigest()
        self._validate_record(payload)
        encoded=self._canonical_json(payload)
        # Every copy is durable before any member block is touched.
        for path in self.journal_copies: self._atomic_write(path,encoded)
    @staticmethod
    def _commit_path(journal): return Path(str(journal)+".commit")
    def _committed_sequence(self):
        newest=0
        for journal in self.journal_copies:
            path=self._commit_path(journal)
            if not path.exists(): continue
            try: newest=max(newest,int(path.read_text(encoding="ascii")))
            except (OSError,ValueError) as exc: raise RaidError("RAID commit marker is unreadable") from exc
        return newest
    def _commit(self, sequence):
        """Record the finished sequence, then drop the journal copies."""
        if sequence:
            for journal in self.journal_copies:
                if journal.parent.is_dir():
                    self._atomic_write(self._commit_path(journal),str(sequence).encode("ascii"))
        self._drop_journals()
    def _drop_journals(self):
        for journal in self.journal_copies:
            if journal.exists():
                journal.unlink(missing_ok=True)
                self._sync_directory(journal.parent)
    def _load_journal(self, path):
        try: rec=json.loads(path.read_text(encoding="utf-8"))
        except (OSError,ValueError) as exc: raise RaidError("RAID journal is unreadable") from exc
        self._validate_record(rec)
        if rec["version"]==2:
            checksum=rec.get("checksum")
            unsigned=dict(rec); unsigned.pop("checksum",None)
            expected=hashlib.sha256(self._canonical_json(unsigned)).hexdigest()
            if not isinstance(checksum,str) or not hmac.compare_digest(checksum,expected):
                raise RaidError("RAID journal checksum mismatch")
        sequence=rec.get("seq",0)
        if isinstance(sequence,bool) or not isinstance(sequence,int) or sequence<0:
            raise RaidError("invalid RAID journal sequence")
        return rec
    def _apply_record(self, rec):
        """Apply to usable members; return False if any member had to be skipped."""
        self._validate_record(rec)
        off=rec["stripe"]*self.block_size
        previous=rec.get("length",0)
        complete=True
        for item in rec["writes"]:
            path=self.members[item["member"]]
            if not path.is_file() or path.stat().st_size<previous:
                complete=False
                continue
            self._write(item["member"],off,bytes.fromhex(item["data"]))
        return complete
    def recover(self):
        with self.lock:
            records=[self._load_journal(p) for p in self.journal_copies if p.exists()]
            if not records: return {"replayed":False}
            committed=self._committed_sequence()
            # Unsequenced records come from older versions and are always pending.
            pending=[r for r in records if not r.get("seq") or r["seq"]>committed]
            if not pending:
                self._drop_journals()  # stale copies, e.g. from a disk that came back
                return {"replayed":False}
            rec=max(pending,key=lambda r:r.get("seq",0))
            if not self._apply_record(rec):
                # Keep the journal until a replacement member is in place.
                return {"replayed":False,"pending":True,"stripe":rec["stripe"]}
            self._commit(rec.get("seq",0))
            return {"replayed":True,"stripe":rec["stripe"]}
    def write_block(self, logical_block, data):
        if logical_block<0 or len(data)>self.block_size: raise ValueError("invalid logical block or payload")
        payload=data.ljust(self.block_size,b"\0"); stripe,slot=divmod(logical_block,self.data_members)
        with self.lock:
            self.recover()
            if self.failed_members(): raise RaidError("array is degraded; rebuild before writing")
            ids=self._data_indices(stripe); off=stripe*self.block_size
            blocks=[self._read(i,off) for i in ids]; blocks[slot]=payload
            parity=self._xor(blocks); writes=[{"member":m,"data":b.hex()} for m,b in zip(ids,blocks)]
            writes.append({"member":self._parity_index(stripe),"data":parity.hex()})
            sequence=self._committed_sequence()+1
            rec={"version":2,"seq":sequence,"stripe":stripe,"length":self._length(),"writes":writes}
            self._journal_write(rec)
            durable=json.loads(self.journal.read_text(encoding="utf-8"))
            if not self._apply_record(durable): raise RaidError("member lost during write; journal retained")
            self._commit(sequence)
    def read_block(self, logical_block):
        if logical_block<0: raise ValueError("logical_block must be non-negative")
        stripe,slot=divmod(logical_block,self.data_members)
        with self.lock:
            self.recover(); member=self._data_indices(stripe)[slot]; off=stripe*self.block_size
            try: return self._read(member,off)
            except OSError: return self._reconstruct(stripe,member,off)
    def verify_parity(self):
        """Read every stripe and verify its stored parity without modifying data.

        A degraded array is not scrubbed: every member must be present so the
        result cannot silently confuse missing data with valid zero-filled data.
        """
        with self.lock:
            self.recover()
            missing = self.failed_members()
            if missing:
                raise RaidError(f"cannot verify parity while members are missing: {missing}")
            length = self._length()
            stripes = (length + self.block_size - 1) // self.block_size
            mismatches = []
            for stripe in range(stripes):
                offset = stripe * self.block_size
                parity_member = self._parity_index(stripe)
                try:
                    data = [self._read(member, offset) for member in self._data_indices(stripe)]
                    stored_parity = self._read(parity_member, offset)
                except OSError as exc:
                    raise RaidError("member I/O failed during parity verification") from exc
                if self._xor(data) != stored_parity:
                    mismatches.append({"stripe": stripe, "parity_member": parity_member})
            return {
                "stripes_checked": stripes,
                "mismatches": mismatches,
                "consistent": not mismatches,
            }

    def _reconstruct(self,stripe,missing,off):
        try:
            blocks=[self._read(i,off) for i in range(len(self.members)) if i!=missing]
        except OSError as e: raise RaidError("RAID-5 cannot recover more than one unavailable member") from e
        return self._xor(blocks)
    def rebuild_member(self, missing_index, destination):
        if not 0<=missing_index<len(self.members): raise ValueError("invalid member index")
        dest=Path(destination).resolve()
        if dest in self.members: raise ValueError("replacement must be a new path")
        if dest.exists() and dest.stat().st_size: raise ValueError("refusing to overwrite a non-empty file")
        with self.lock:
            self.recover()
            length=self._length()
            dest.parent.mkdir(parents=True,exist_ok=True)
            # Build beside the destination so a failed rebuild can simply be retried.
            fd,tmp=tempfile.mkstemp(prefix=".raid5-rebuild-",dir=dest.parent)
            try:
                with os.fdopen(fd,"wb") as out:
                    for off in range(0,length,self.block_size):
                        out.write(self._reconstruct(off//self.block_size,missing_index,off))
                    out.flush(); os.fsync(out.fileno())
                os.replace(tmp,dest)
                self._sync_directory(dest.parent)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        return {"rebuilt":str(dest),"bytes":length}
