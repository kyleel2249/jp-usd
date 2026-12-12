"""Fail-closed disk operation planning. No destructive executor is provided."""
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
import hashlib, json, os, uuid

class GuardError(ValueError): pass
class DiskOperation(str, Enum):
    ERASE="erase"; REPARTITION="repartition"; FORMAT="format"; CAPACITY_TEST="capacity_test"

@dataclass(frozen=True)
class DiskSnapshot:
    unique_id:str; serial:str; model:str; manufacturer:str; size_bytes:int
    is_boot:bool; is_system:bool; volume_ids:tuple[str,...]=(); bus_type:str="unknown"

@dataclass(frozen=True)
class BackupAttestation:
    target_unique_id:str; backup_uri:str; backup_sha256:str
    verified:bool; verified_at:str; restore_tested:bool=False

@dataclass(frozen=True)
class OperationPlan:
    plan_id:str; operation:str; target_unique_id:str; target_serial:str
    target_model:str; target_size_bytes:int; volume_ids:tuple[str,...]
    backup_sha256:str; backup_uri:str; challenge:str; created_at:str
    status:str="PLAN_ONLY_NOT_EXECUTABLE"

class AuditChain:
    """Append-only hash-chained JSONL log. Protect with restrictive OS ACLs."""
    def __init__(self,path):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
    def append(self,event):
        previous="0"*64
        if self.path.exists():
            lines=self.path.read_text(encoding="utf-8").splitlines()
            if lines: previous=json.loads(lines[-1])["entry_hash"]
        body={"previous_hash":previous,"event":event,"timestamp":datetime.now(timezone.utc).isoformat()}
        digest=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        fd=os.open(self.path,os.O_CREAT|os.O_APPEND|os.O_WRONLY,0o600)
        try: os.write(fd,(json.dumps({**body,"entry_hash":digest},sort_keys=True)+"\n").encode()); os.fsync(fd)
        finally: os.close(fd)
        return digest

def plan_disk_operation(*,target,current_inventory,operation,backup,protected_volume_ids=None):
    protected_volume_ids=protected_volume_ids or set()
    if not target.unique_id or not target.serial: raise GuardError("Stable UniqueId and serial are mandatory.")
    matches=[d for d in current_inventory if d.unique_id==target.unique_id and d.serial==target.serial]
    if len(matches)!=1 or matches[0]!=target: raise GuardError("Fresh inventory does not uniquely match selected device.")
    if target.is_boot or target.is_system: raise GuardError("Boot/system disks are excluded.")
    if set(target.volume_ids)&protected_volume_ids: raise GuardError("Target contains a protected volume.")
    if target.size_bytes<=0: raise GuardError("Invalid device capacity.")
    if backup.target_unique_id!=target.unique_id: raise GuardError("Backup belongs to another device.")
    if not backup.verified or not backup.restore_tested: raise GuardError("Backup must be verified and restore-tested.")
    if len(backup.backup_sha256)!=64 or any(c not in "0123456789abcdefABCDEF" for c in backup.backup_sha256):
        raise GuardError("Backup SHA-256 is invalid.")
    if not backup.backup_uri.strip() or not backup.verified_at.strip(): raise GuardError("Backup evidence is incomplete.")
    challenge=f"{operation.value.upper()} {target.unique_id} {target.serial}"
    return OperationPlan(str(uuid.uuid4()),operation.value,target.unique_id,target.serial,target.model,
        target.size_bytes,target.volume_ids,backup.backup_sha256,backup.backup_uri,challenge,
        datetime.now(timezone.utc).isoformat())

def verify_firmware_manifest(*,manufacturer,model,hardware_revision,current_firmware,manifest,package_path,signature_validator):
    required={"manufacturer","model","hardware_revision","current_firmware","target_firmware","package_sha256","vendor_signature"}
    if not required.issubset(manifest): raise GuardError("Firmware manifest is incomplete.")
    if (manifest["manufacturer"],manifest["model"],manifest["hardware_revision"],manifest["current_firmware"]) != (manufacturer,model,hardware_revision,current_firmware):
        raise GuardError("Firmware package does not exactly match device identity and current firmware.")
    path=Path(package_path)
    if not path.is_file(): raise GuardError("Firmware package is missing.")
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    if digest.lower()!=str(manifest["package_sha256"]).lower(): raise GuardError("Firmware SHA-256 mismatch.")
    if not manifest["vendor_signature"] or not signature_validator(path,manifest): raise GuardError("Vendor signature validation failed.")
    return {"validated":True,"manufacturer":manufacturer,"model":model,"hardware_revision":hardware_revision,
        "from":current_firmware,"to":manifest["target_firmware"],"sha256":digest,"status":"VALIDATED_ONLY_NOT_FLASHED"}
