from __future__ import annotations
import hashlib, json, os, shutil, sqlite3, tempfile, threading, time, uuid
from contextlib import contextmanager
from pathlib import Path

class StorageError(RuntimeError): pass
class InsufficientCapacity(StorageError): pass
class IntegrityError(StorageError): pass

class StorageEngine:
    """Transactional file-level pool with synchronous whole-file replicas."""
    def __init__(self, root):
        self.root=Path(root).resolve(); self.root.mkdir(parents=True,exist_ok=True)
        self.db_path=self.root/"metadata.sqlite3"; self.lock=threading.RLock(); self._init_db()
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
            CREATE TABLE IF NOT EXISTS objects(id TEXT PRIMARY KEY,name TEXT NOT NULL UNIQUE,size INTEGER NOT NULL,sha256 TEXT NOT NULL,state TEXT NOT NULL,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS replicas(object_id TEXT NOT NULL REFERENCES objects(id) ON DELETE CASCADE,member_id TEXT NOT NULL REFERENCES members(id),relpath TEXT NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(object_id,member_id));
            CREATE TABLE IF NOT EXISTS journal(seq INTEGER PRIMARY KEY AUTOINCREMENT,txid TEXT NOT NULL,phase TEXT NOT NULL,detail TEXT NOT NULL,created REAL NOT NULL);
            """)
    def add_member(self,path,member_id=None):
        p=Path(path).resolve(); p.mkdir(parents=True,exist_ok=True)
        if p==self.root or self.root in p.parents: raise StorageError("Member cannot be inside metadata root.")
        mid=member_id or str(uuid.uuid4())
        with self._db() as db: db.execute("INSERT INTO members VALUES(?,?,1,?)",(mid,str(p),time.time()))
        return mid
    def members(self):
        with self._db() as db: rows=db.execute("SELECT * FROM members ORDER BY created").fetchall()
        out=[]
        for r in rows:
            try: u=shutil.disk_usage(r["path"]); free,total,online=u.free,u.total,True
            except OSError: free,total,online=0,0,False
            out.append({"id":r["id"],"path":r["path"],"enabled":bool(r["enabled"]),"online":online,"free_bytes":free,"total_bytes":total})
        return out
    def _journal(self,db,tx,phase,detail):
        db.execute("INSERT INTO journal(txid,phase,detail,created) VALUES(?,?,?,?)",(tx,phase,json.dumps(detail,sort_keys=True),time.time()))
    def put(self,name,source,replicas=1):
        if not name or name in {".",".."} or "/" in name or "\\" in name: raise StorageError("Object name must be a simple filename.")
        if replicas<1: raise ValueError("replicas must be >= 1")
        src=Path(source)
        if not src.is_file(): raise FileNotFoundError(src)
        digest=hashlib.sha256(src.read_bytes()).hexdigest(); size=src.stat().st_size
        tx,oid=str(uuid.uuid4()),str(uuid.uuid4())
        with self.lock:
            candidates=[m for m in self.members() if m["enabled"] and m["online"] and m["free_bytes"]>=size]
            candidates.sort(key=lambda x:x["free_bytes"],reverse=True)
            if len(candidates)<replicas: raise InsufficientCapacity(f"Need {replicas} members with {size} bytes free.")
            chosen=candidates[:replicas]; staged=[]
            try:
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM objects WHERE name=?",(name,)).fetchone(): raise StorageError("Object name already exists.")
                    self._journal(db,tx,"PREPARED",{"name":name,"members":[m["id"] for m in chosen]})
                    db.execute("INSERT INTO objects VALUES(?,?,?,?,?,?)",(oid,name,size,digest,"PREPARING",time.time())); db.commit()
                for m in chosen:
                    d=Path(m["path"])/".jp-usd"/"objects"; d.mkdir(parents=True,exist_ok=True)
                    fd,tmp=tempfile.mkstemp(prefix=".txn-",dir=d); os.close(fd); temp=Path(tmp)
                    shutil.copyfile(src,temp)
                    with temp.open("r+b") as f: f.flush(); os.fsync(f.fileno())
                    if hashlib.sha256(temp.read_bytes()).hexdigest()!=digest: raise IntegrityError("Staged checksum mismatch.")
                    staged.append((m,temp,d/oid))
                for m,temp,final in staged:
                    os.replace(temp,final)
                    with self._db() as db: db.execute("INSERT INTO replicas VALUES(?,?,?,?)",(oid,m["id"],str(final.relative_to(m["path"])),digest))
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE"); db.execute("UPDATE objects SET state='COMMITTED' WHERE id=?",(oid,))
                    self._journal(db,tx,"COMMITTED",{"object_id":oid,"replicas":len(staged)}); db.commit()
                return {"id":oid,"name":name,"size":size,"sha256":digest,"state":"COMMITTED","replicas":len(staged)}
            except Exception as e:
                for _,temp,_ in staged:
                    try: temp.unlink(missing_ok=True)
                    except OSError: pass
                with self._db() as db:
                    db.execute("UPDATE objects SET state='DEGRADED' WHERE id=?",(oid,)); self._journal(db,tx,"ABORTED",{"error":str(e)})
                raise
    def list_objects(self):
        with self._db() as db: rows=db.execute("SELECT * FROM objects ORDER BY created DESC").fetchall()
        return [dict(r) for r in rows]
    def verify(self,oid):
        with self._db() as db:
            obj=db.execute("SELECT * FROM objects WHERE id=?",(oid,)).fetchone()
            reps=db.execute("SELECT r.*,m.path FROM replicas r JOIN members m ON m.id=r.member_id WHERE r.object_id=?",(oid,)).fetchall()
        if not obj: raise KeyError(oid)
        checks=[]
        for r in reps:
            p=Path(r["path"])/r["relpath"]
            try: actual=hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError: actual=None
            checks.append({"member_id":r["member_id"],"ok":actual==obj["sha256"],"sha256":actual})
        return {"object_id":oid,"expected_sha256":obj["sha256"],"replicas":checks,"healthy":bool(checks) and all(c["ok"] for c in checks)}
    def recover(self):
        with self._db() as db:
            rows=db.execute("SELECT id FROM objects WHERE state='PREPARING'").fetchall()
            for row in rows:
                oid=row["id"]; obj=db.execute("SELECT sha256 FROM objects WHERE id=?",(oid,)).fetchone()
                reps=db.execute("SELECT r.*,m.path FROM replicas r JOIN members m ON m.id=r.member_id WHERE r.object_id=?",(oid,)).fetchall()
                good=sum(1 for r in reps if self._matches(Path(r["path"])/r["relpath"],obj["sha256"]))
                state="COMMITTED" if good else "DEGRADED"
                db.execute("UPDATE objects SET state=? WHERE id=?",(state,oid)); self._journal(db,"recovery-"+oid,state,{"valid_replicas":good})
        return {"reconciled":len(rows)}
    @staticmethod
    def _matches(path,digest):
        try: return hashlib.sha256(path.read_bytes()).hexdigest()==digest
        except OSError: return False
    def status(self):
        members=self.members(); objects=self.list_objects()
        return {"service":"JP-USD Storage Engine","version":"0.2.0","member_count":len(members),"object_count":len(objects),"committed_bytes":sum(o["size"] for o in objects if o["state"]=="COMMITTED"),"members":members,"objects":objects}
