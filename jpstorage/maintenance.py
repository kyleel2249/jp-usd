"""Restore, repair and delete stored objects. Stop the service before using the CLI."""
from __future__ import annotations
import argparse, json, os, shutil
from pathlib import Path
from .engine import StorageEngine, StorageError, IntegrityError

def _load(engine, oid):
    with engine._db() as db:
        obj=db.execute("SELECT * FROM objects WHERE id=?",(oid,)).fetchone()
        reps=db.execute("SELECT r.*,m.path FROM replicas r JOIN members m ON m.id=r.member_id WHERE r.object_id=?",(oid,)).fetchall()
    if not obj: raise KeyError(oid)
    if obj["state"]=="PREPARING": raise StorageError("Run recovery before maintaining this object.")
    return obj,reps

def _copy(source,target,digest):
    """Copy to a new file, sync it and check its hash; remove it on failure."""
    with Path(source).open("rb") as src, Path(target).open("xb") as out:
        try:
            shutil.copyfileobj(src,out); out.flush(); os.fsync(out.fileno())
            if StorageEngine._hash_file(target)!=digest: raise IntegrityError("Copy checksum mismatch.")
        except Exception:
            out.close(); Path(target).unlink(missing_ok=True); raise

def _replace(source,target,digest):
    target.parent.mkdir(parents=True,exist_ok=True)
    temporary=target.with_name(".repair-"+target.name)
    temporary.unlink(missing_ok=True)
    _copy(source,temporary,digest)
    os.replace(temporary,target); StorageEngine._sync_directory(target.parent)

def _healthy(obj,reps):
    return [r for r in reps if StorageEngine._matches(Path(r["path"])/r["relpath"],obj["sha256"])]

def restore(engine,oid,destination):
    with engine.lock:
        obj,reps=_load(engine,oid); good=_healthy(obj,reps)
        if not good: raise IntegrityError("No healthy replica is available.")
        engine.audit.append({"action":"object_restore","object_id":oid,"destination":str(destination)})
        _copy(Path(good[0]["path"])/good[0]["relpath"],destination,obj["sha256"])
    return {"restored":str(destination),"bytes":obj["size"]}

def repair(engine,oid):
    with engine.lock:
        obj,reps=_load(engine,oid); good=_healthy(obj,reps)
        if not good: raise IntegrityError("No healthy replica is available.")
        source=Path(good[0]["path"])/good[0]["relpath"]; digest=obj["sha256"]
        engine.audit.append({"action":"object_repair","object_id":oid})
        count=len(good); broken=[]; good_ids={r["member_id"] for r in good}
        for r in reps:
            if r["member_id"] in good_ids: continue
            try:
                # Never recreate a missing member root (for example an unmounted drive).
                if not Path(r["path"]).is_dir(): raise OSError("member offline")
                _replace(source,Path(r["path"])/r["relpath"],digest); count+=1
            except OSError: broken.append(r["member_id"])
        used={r["member_id"] for r in reps}
        for m in engine.members():
            if count>=obj["expected_replicas"]: break
            if m["id"] in used or not (m["enabled"] and m["online"]) or m["free_bytes"]<obj["size"]: continue
            relative=Path(".jp-usd")/"objects"/oid
            _replace(source,Path(m["path"])/relative,digest)
            with engine._db() as db: db.execute("INSERT INTO replicas VALUES(?,?,?,?)",(oid,m["id"],str(relative),digest))
            count+=1
        state="COMMITTED" if count>=obj["expected_replicas"] else "DEGRADED"
        with engine._db() as db:
            if state=="COMMITTED":
                for member_id in broken: db.execute("DELETE FROM replicas WHERE object_id=? AND member_id=?",(oid,member_id))
            db.execute("UPDATE objects SET state=? WHERE id=?",(state,oid))
    return {"object_id":oid,"state":state,"healthy_replicas":count}

def delete(engine,oid):
    with engine.lock:
        _,reps=_load(engine,oid)
        engine.audit.append({"action":"object_delete","object_id":oid})
        leftovers=[]
        for r in reps:
            path=Path(r["path"])/r["relpath"]
            try:
                if not Path(r["path"]).is_dir(): raise OSError("member offline")
                path.unlink(missing_ok=True)
            except OSError: leftovers.append(str(path))
        with engine._db() as db:
            db.execute("DELETE FROM objects WHERE id=?",(oid,))
            engine._journal(db,"delete-"+oid,"DELETED",{"object_id":oid,"leftovers":leftovers})
    return {"deleted":oid,"leftover_files":leftovers}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",default=str(Path.home()/".jp-usd"))
    parser.add_argument("command",choices=["restore","repair","delete"])
    parser.add_argument("object_id")
    parser.add_argument("destination",nargs="?")
    args=parser.parse_args(argv)
    if args.command=="restore" and not args.destination: parser.error("restore needs a destination")
    engine=StorageEngine(args.root)
    if args.command=="restore": result=restore(engine,args.object_id,args.destination)
    else: result={"repair":repair,"delete":delete}[args.command](engine,args.object_id)
    print(json.dumps(result))

if __name__=="__main__": main()
