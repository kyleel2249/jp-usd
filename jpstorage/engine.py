from __future__ import annotations
import hashlib, json, os, shutil, sqlite3, tempfile, time, uuid
from contextlib import contextmanager
from pathlib import Path
from .device_safety import AuditChain
from .filelock import ProcessLock
from . import __version__

class StorageError(RuntimeError): pass
class InsufficientCapacity(StorageError): pass
class IntegrityError(StorageError): pass

class StorageEngine:
    """Transactional file-level pool with synchronous whole-file replicas.

    This is a userspace file-pool backend, not a kernel block device or RAID driver.
    """
    def __init__(self, root):
        self.root=Path(root).resolve(); self.root.mkdir(parents=True,exist_ok=True)
        self.db_path=self.root/"metadata.sqlite3"; self.lock=ProcessLock(self.root/"engine.lock")
        self.audit=AuditChain(self.root/"audit.jsonl")
        self._init_db()
    @contextmanager
    def _db(self):
        db=sqlite3.connect(self.db_path,timeout=30,isolation_level=None); db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL"); db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA foreign_keys=ON")
            yield db
        finally:
            db.close()
    def _init_db(self):
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS members(id TEXT PRIMARY KEY,path TEXT NOT NULL UNIQUE,enabled INTEGER NOT NULL DEFAULT 1,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS objects(id TEXT PRIMARY KEY,name TEXT NOT NULL UNIQUE,size INTEGER NOT NULL,sha256 TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL,expected_replicas INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS replicas(object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,member_id TEXT NOT NULL REFERENCES members(id),relpath TEXT NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(object_id,member_id));
            CREATE TABLE IF NOT EXISTS journal(seq INTEGER PRIMARY KEY AUTOINCREMENT,txid TEXT NOT NULL,phase TEXT NOT NULL,detail TEXT NOT NULL,created REAL NOT NULL);
            """)
            columns={row["name"] for row in db.execute("PRAGMA table_info(objects)")}
            if "expected_replicas" not in columns:
                db.execute("ALTER TABLE objects ADD COLUMN expected_replicas INTEGER NOT NULL DEFAULT 1")
    def add_member(self,path,member_id=None):
        if not str(path).strip(): raise ValueError("Member path is required.")
        p=Path(path).resolve(); p.mkdir(parents=True,exist_ok=True)
        if p==self.root or self.root in p.parents: raise StorageError("Member cannot be inside metadata root.")
        mid=member_id or str(uuid.uuid4())
        with self.lock:
            self.audit.append({"action":"member_add_requested","member_id":mid,"path":str(p)})
            with self._db() as db: db.execute("INSERT INTO members VALUES(?,?,1,?)",(mid,str(p),time.time()))
            self.audit.append({"action":"member_added","member_id":mid,"path":str(p)})
        return mid
    def members(self):
        with self._db() as db: rows=db.execute("SELECT * FROM members ORDER BY created").fetchall()
        out=[]
        for r in rows:
            try: u=shutil.disk_usage(r["path"]); free,total,online=u.free,u.total,True
            except OSError: free,total,online=0,0,False
            try: volume=os.stat(r["path"]).st_dev
            except OSError: volume=None
            out.append({"id":r["id"],"path":r["path"],"enabled":bool(r["enabled"]),"online":online,"free_bytes":free,"total_bytes":total,"volume_id":volume})
        return out
    def _journal(self,db,tx,phase,detail):
        db.execute("INSERT INTO journal(txid,phase,detail,created) VALUES(?,?,?,?)",(tx,phase,json.dumps(detail,sort_keys=True),time.time()))
    @staticmethod
    def _hash_file(path):
        digest=hashlib.sha256()
        with Path(path).open("rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b""):
                digest.update(chunk)
        return digest.hexdigest()
    @staticmethod
    def _sync_directory(path):
        if os.name=="nt": return
        fd=os.open(path,os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    def put(self,name,source,replicas=1):
        if not name or name in {".",".."} or "/" in name or "\\" in name: raise StorageError("Object name must be a simple filename.")
        if replicas<1: raise ValueError("replicas must be >= 1")
        src=Path(source)
        if not src.is_file(): raise FileNotFoundError(src)
        size=src.stat().st_size; digest=self._hash_file(src)
        tx,oid=str(uuid.uuid4()),str(uuid.uuid4())
        with self.lock:
            candidates=[m for m in self.members() if m["enabled"] and m["online"] and m["free_bytes"]>=size]
            candidates.sort(key=lambda x:x["free_bytes"],reverse=True)
            if len(candidates)<replicas: raise InsufficientCapacity(f"Need {replicas} members with {size} bytes free.")
            # Spread copies over different volumes before doubling up on one.
            seen,first,rest=set(),[],[]
            for m in candidates:
                (rest if m["volume_id"] in seen else first).append(m); seen.add(m["volume_id"])
            chosen=(first+rest)[:replicas]; staged=[]
            volumes=len({m["volume_id"] for m in chosen})
            self.audit.append({"action":"object_put_requested","object_id":oid,"name":name,"replicas":replicas,"sha256":digest})
            try:
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM objects WHERE name=?",(name,)).fetchone(): raise StorageError("Object name already exists.")
                    self._journal(db,tx,"PREPARED",{"object_id":oid,"name":name,"members":[m["id"] for m in chosen],"expected_replicas":replicas})
                    db.execute("INSERT INTO objects(id,name,size,sha256,state,created,expected_replicas) VALUES(?,?,?,?,?,?,?)",
                               (oid,name,size,digest,"PREPARING",time.time(),replicas))
                    db.commit()
                for member in chosen:
                    directory=Path(member["path"])/".jp-usd"/"objects"; directory.mkdir(parents=True,exist_ok=True)
                    fd,tmp=tempfile.mkstemp(prefix=f".txn-{oid}-",dir=directory); os.close(fd)
                    temporary=Path(tmp); final=directory/oid
                    staged.append((member,temporary,final))
                    shutil.copyfile(src,temporary)
                    with temporary.open("r+b") as stream: stream.flush(); os.fsync(stream.fileno())
                    if self._hash_file(temporary)!=digest: raise IntegrityError("Staged checksum mismatch; source may have changed.")
                for member,temporary,final in staged:
                    os.replace(temporary,final)
                    self._sync_directory(final.parent)
                    with self._db() as db:
                        db.execute("INSERT INTO replicas VALUES(?,?,?,?)",
                                   (oid,member["id"],str(final.relative_to(member["path"])),digest))
                self.audit.append({"action":"object_commit_intent","object_id":oid,"replicas":len(staged)})
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("UPDATE objects SET state='COMMITTED' WHERE id=?",(oid,))
                    self._journal(db,tx,"COMMITTED",{"object_id":oid,"replicas":len(staged)})
                    db.commit()
                self.audit.append({"action":"object_committed","object_id":oid,"replicas":len(staged)})
                return {"id":oid,"name":name,"size":size,"sha256":digest,"state":"COMMITTED","replicas":len(staged),"distinct_volumes":volumes}
            except Exception as exc:
                for _,temporary,final in staged:
                    for candidate in (temporary,final):
                        try: candidate.unlink(missing_ok=True)
                        except OSError: pass
                with self._db() as db:
                    # Remove the aborted row so the name can be used again; the journal keeps the history.
                    db.execute("DELETE FROM objects WHERE id=?",(oid,))
                    self._journal(db,tx,"ABORTED",{"object_id":oid,"error":str(exc)})
                self.audit.append({"action":"object_put_aborted","object_id":oid,"reason":str(exc)})
                raise
    def list_objects(self):
        with self._db() as db: rows=db.execute("SELECT * FROM objects ORDER BY created DESC").fetchall()
        return [dict(row) for row in rows]
    def verify(self,oid):
        with self._db() as db:
            obj=db.execute("SELECT * FROM objects WHERE id=?",(oid,)).fetchone()
            reps=db.execute("SELECT r.*,m.path FROM replicas r JOIN members m ON m.id=r.member_id WHERE r.object_id=?",(oid,)).fetchall()
        if not obj: raise KeyError(oid)
        checks=[]
        for replica in reps:
            path=Path(replica["path"])/replica["relpath"]
            try: actual=self._hash_file(path)
            except OSError: actual=None
            checks.append({"member_id":replica["member_id"],"ok":actual==obj["sha256"],"sha256":actual})
        healthy=len(checks)==obj["expected_replicas"] and all(c["ok"] for c in checks)
        self.audit.append({"action":"object_verified","object_id":oid,"healthy":healthy,"replicas_checked":len(checks)})
        return {"object_id":oid,"expected_sha256":obj["sha256"],"replicas":checks,"healthy":healthy}
    def recover(self):
        # Locked so recovery never reconciles a put that is still in progress.
        with self.lock:
            return self._recover()
    def _recover(self):
        self.audit.append({"action":"recovery_started"})
        reconciled=0; orphans=0
        with self._db() as db:
            rows=db.execute("SELECT id,sha256,expected_replicas FROM objects WHERE state='PREPARING'").fetchall()
            prepared=db.execute("SELECT detail FROM journal WHERE phase='PREPARED' ORDER BY seq").fetchall()
            plans={}
            for entry in prepared:
                try:
                    detail=json.loads(entry["detail"])
                    if detail.get("object_id"): plans[detail["object_id"]]=detail
                except (TypeError,json.JSONDecodeError): continue
            for row in rows:
                oid=row["id"]; plan=plans.get(oid,{})
                good=0
                for member_id in plan.get("members",[]):
                    member=db.execute("SELECT path FROM members WHERE id=?",(member_id,)).fetchone()
                    if not member: continue
                    final=Path(member["path"])/".jp-usd"/"objects"/oid
                    # Staging copies this object left behind; the lock means no put is running.
                    for leftover in final.parent.glob(f".txn-{oid}-*"):
                        try: leftover.unlink(); orphans+=1
                        except OSError: pass
                    if self._matches(final,row["sha256"]):
                        relative=str(final.relative_to(member["path"]))
                        db.execute("INSERT OR IGNORE INTO replicas VALUES(?,?,?,?)",(oid,member_id,relative,row["sha256"]))
                        good+=1
                state="COMMITTED" if good>=row["expected_replicas"] else "DEGRADED"
                db.execute("UPDATE objects SET state=? WHERE id=?",(state,oid))
                self._journal(db,"recovery-"+oid,state,{"valid_replicas":good,"expected_replicas":row["expected_replicas"]})
                reconciled+=1
        self.audit.append({"action":"recovery_completed","objects_reconciled":reconciled,"staging_files_removed":orphans})
        return {"reconciled":reconciled,"staging_files_removed":orphans}
    @classmethod
    def _matches(cls,path,digest):
        try: return cls._hash_file(path)==digest
        except OSError: return False
    def audit_status(self):
        return self.audit.verify()
    def status(self):
        members=self.members(); objects=self.list_objects()
        return {"service":"JP-USD Storage Engine","version":__version__,"member_count":len(members),
                "object_count":len(objects),"committed_bytes":sum(o["size"] for o in objects if o["state"]=="COMMITTED"),
                "members":members,"objects":objects,"audit":self.audit_status()}
