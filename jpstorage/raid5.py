"""File-backed RAID-5 reference engine.

This is a userspace test backend over regular files, NOT a raw-device driver.
It provides rotating parity, stripe write-ahead journaling and single-member
reconstruction for deterministic testing before a kernel implementation.
"""
from __future__ import annotations
import json, os, tempfile, threading
from pathlib import Path

class RaidError(RuntimeError): pass
class Raid5Array:
    def __init__(self, members, block_size=4096, journal=None):
        if len(members) < 3: raise ValueError("RAID-5 requires at least three members")
        if block_size < 512 or block_size & (block_size-1): raise ValueError("block_size must be a power of two >= 512")
        self.members=[Path(p).resolve() for p in members]
        if len(set(self.members)) != len(self.members): raise ValueError("member paths must be unique")
        self.block_size=block_size; self.journal=Path(journal or (str(self.members[0])+".raid5-journal")).resolve()
        self.lock=threading.RLock()
        for p in self.members:
            p.parent.mkdir(parents=True,exist_ok=True)
            p.touch(exist_ok=True)
            if p.stat().st_size % block_size: raise RaidError(f"member {p} is not block aligned")
        self.recover()
    @property
    def data_members(self): return len(self.members)-1
    @property
    def stripe_data_bytes(self): return self.data_members*self.block_size
    def _read(self, member, offset):
        with self.members[member].open("rb") as f:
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
        out=bytearray(len(blocks[0]))
        for b in blocks:
            for i,v in enumerate(b): out[i]^=v
        return bytes(out)
    def _journal_write(self, record):
        self.journal.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=".raid5-wal-",dir=self.journal.parent)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                json.dump(record,f,sort_keys=True); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,self.journal)
            if os.name != "nt":
                d=os.open(self.journal.parent,os.O_RDONLY)
                try: os.fsync(d)
                finally: os.close(d)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    def _apply_record(self, rec):
        off=rec["stripe"]*self.block_size
        for item in rec["writes"]: self._write(item["member"],off,bytes.fromhex(item["data"]))
    def recover(self):
        with self.lock:
            if not self.journal.exists(): return {"replayed":False}
            rec=json.loads(self.journal.read_text(encoding="utf-8"))
            if rec.get("version")!=1 or len(rec.get("writes",[]))!=len(self.members): raise RaidError("invalid or incomplete RAID journal")
            self._apply_record(rec); self.journal.unlink(missing_ok=True)
            return {"replayed":True,"stripe":rec["stripe"]}
    def write_block(self, logical_block, data):
        if logical_block<0 or len(data)>self.block_size: raise ValueError("invalid logical block or payload")
        payload=data.ljust(self.block_size,b"\0"); stripe,slot=divmod(logical_block,self.data_members)
        with self.lock:
            self.recover()
            ids=self._data_indices(stripe); off=stripe*self.block_size
            blocks=[self._read(i,off) for i in ids]; blocks[slot]=payload
            parity=self._xor(blocks); writes=[{"member":m,"data":b.hex()} for m,b in zip(ids,blocks)]
            writes.append({"member":self._parity_index(stripe),"data":parity.hex()})
            rec={"version":1,"stripe":stripe,"writes":writes}
            self._journal_write(rec); self._apply_record(rec); self.journal.unlink(missing_ok=True)
    def read_block(self, logical_block):
        if logical_block<0: raise ValueError("logical_block must be non-negative")
        stripe,slot=divmod(logical_block,self.data_members)
        with self.lock:
            self.recover(); member=self._data_indices(stripe)[slot]; off=stripe*self.block_size
            try: return self._read(member,off)
            except OSError: return self._reconstruct(stripe,member,off)
    def _reconstruct(self,stripe,missing,off):
        try:
            blocks=[self._read(i,off) for i in range(len(self.members)) if i!=missing]
        except OSError as e: raise RaidError("RAID-5 cannot recover more than one unavailable member") from e
        return self._xor(blocks)
    def rebuild_member(self, missing_index, destination):
        if not 0<=missing_index<len(self.members): raise ValueError("invalid member index")
        dest=Path(destination).resolve()
        if dest in self.members: raise ValueError("replacement must be a new path")
        sizes=[p.stat().st_size for i,p in enumerate(self.members) if i!=missing_index]
        length=min(sizes) if sizes else 0
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open("wb") as out:
            for off in range(0,length,self.block_size):
                stripe=off//self.block_size
                if missing_index==self._parity_index(stripe):
                    data=[self._read(i,off) for i in self._data_indices(stripe)]
                    block=self._xor(data)
                else:
                    block=self._reconstruct(stripe,missing_index,off)
                out.write(block)
            out.flush(); os.fsync(out.fileno())
        return {"rebuilt":str(dest),"bytes":length}
