"""Authenticated service with the extended operator routes and console panel."""
from __future__ import annotations

import base64
import hashlib
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import operations, service
from .capacity_jobs import CapacityJobs
from .drives import list_drives
from .engine import StorageError
from .topology import StorageTopologyCatalog, TopologyError

PANEL = """<script>
(()=>{const card=document.createElement('div');card.className='card';
card.innerHTML='<h2>Health and maintenance</h2><div class="formrow"><button id="health">Health check</button><button id="scrub">Scrub (verify all)</button><button id="scrubRepair">Scrub and repair</button></div><div class="formrow"><input id="memberId" placeholder="Member ID (first 8 characters)"><button id="disable">Disable member</button><button id="enable">Enable member</button></div><div class="formrow"><input id="detachId" placeholder="Drive unique ID"><button id="detach">Detach from pool</button><button id="deletePool">Delete selected pool</button></div><pre id="report" class="muted" style="white-space:pre-wrap"></pre>';
document.querySelector('.warning').before(card);
const show=t=>el('report').textContent=t;
bind('health',async()=>{const h=await request('/api/health');show(h.healthy?'No issues found.':h.issues.join('\\n'))});
const scrub=repair=>async()=>{const r=await post('/api/scrub',{repair});show('Checked '+r.checked+', healthy '+r.healthy+'\\nRepaired: '+(r.repaired.join(', ')||'none')+'\\nFailed: '+(r.failed.join(', ')||'none'));return 'Scrub finished'};
bind('scrub',scrub(false));bind('scrubRepair',scrub(true));
const state=enabled=>async()=>{const p=el('memberId').value.trim();const s=await request('/api/status');const m=s.members.filter(x=>p&&x.id.startsWith(p));if(m.length!==1)throw Error('Enter an ID that matches exactly one member.');await post('/api/members/'+encodeURIComponent(m[0].id)+'/state',{enabled});return 'Member '+(enabled?'enabled':'disabled')};
bind('enable',state(true));bind('disable',state(false));
bind('detach',async()=>{const id=el('detachId').value.trim();if(!id||!confirm('Detach '+id+' from its pool plan?'))return;await post('/api/topology/drives/'+encodeURIComponent(id)+'/detach',{confirmation:id});return 'Drive detached'});
bind('deletePool',async()=>{const p=el('poolTarget').value;if(!p)throw Error('Select a pool above first.');if(!confirm('Delete this pool plan?'))return;await post('/api/topology/pools/'+encodeURIComponent(p)+'/delete');return 'Pool deleted'});
const drives=document.createElement('div');drives.className='card';
drives.innerHTML='<h2>Drives and true capacity</h2><div class="muted">The test writes into free space only, then reads it back. Back up important data first: a counterfeit drive can corrupt itself when filled. For the strongest result, eject, reconnect and press Verify again.</div><div class="formrow"><button id="listDrives">List drives</button><input id="capPath" aria-label="Drive or folder to test" placeholder="Drive or folder, e.g. E:\\\\"><input id="capLimit" type="number" min="0.1" step="0.1" aria-label="Size limit in GB" placeholder="Limit GB (blank = all free)"></div><div class="formrow"><button id="capStart">Test capacity</button><button id="capVerify">Verify again</button><button id="capCancel">Cancel</button><button id="capClean">Delete test files</button></div><pre id="driveReport" class="muted" style="white-space:pre-wrap"></pre><pre id="capReport" role="status" style="white-space:pre-wrap"></pre>';
document.querySelector('.warning').before(drives);
let timer=null;
const size=n=>n==null?'unknown':fmt(n);
const describe=j=>{let t=j.path+' \\u2014 '+j.stage;if(j.stage==='writing'||j.stage==='verifying')t+=' '+size(j.done_bytes)+(j.target_bytes?' of '+size(j.target_bytes):'');if(j.error)t+='\\n'+j.error;const r=j.result;if(r)t+='\\n'+r.verdict+'\\nAdvertised '+size(r.advertised_bytes)+', proven '+size(r.proven_bytes)+'\\nGood '+size(r.good_bytes)+', bad '+size(r.bad_bytes)+', missing '+size(r.missing_bytes)+(r.cache_bypassed?'':'\\nCache not bypassed: eject, reconnect and verify again.');return t};
const poll=async()=>{clearTimeout(timer);try{const s=await request('/api/capacity');el('capReport').textContent=s.jobs.map(describe).join('\\n\\n');if(s.jobs.some(j=>j.stage==='writing'||j.stage==='verifying'))timer=setTimeout(poll,1000)}catch(e){el('capReport').textContent=e.message}};
const local=d=>d.type==='removable'&&/^[A-Za-z]:/.test(d.path)?'\\n    Show as local disk (elevated PowerShell): .\\\\LocalDrive.ps1 -Action MakeLocal -SourceLetter '+d.path[0]+' -Letter <free letter>':'';
bind('listDrives',async()=>{const r=await request('/api/drives');el('driveReport').textContent=r.drives.map(d=>d.path+'  '+d.type+'  '+d.filesystem+'  '+size(d.free_bytes)+' free of '+size(d.total_bytes)+local(d)).join('\\n');await poll()});
const cap=(route,extra)=>async()=>{const path=el('capPath').value.trim();if(!path)throw Error('Enter a drive or folder.');await post('/api/capacity/'+route,{path,...(extra?extra():{})});await poll()};
bind('capStart',cap('start',()=>({limitGb:el('capLimit').value})));bind('capVerify',cap('verify'));bind('capCancel',cap('cancel'));bind('capClean',cap('clean'));
})();
</script>"""


def render_console(html):
    """Add the panel and a CSP that only allows these exact inline scripts."""
    html = html.replace("</body>", PANEL + "</body>")
    hashes = " ".join(
        "'sha256-%s'" % base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
        for code in re.findall(r"<script>(.*?)</script>", html, re.S))
    csp = ("default-src 'none'; script-src %s; style-src 'unsafe-inline'; connect-src 'self'; "
           "base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % hashes)
    return html.encode("utf-8"), csp


def ui_path():
    roots = [Path(__file__).resolve().parents[1] / "ui", Path(sys.prefix) / "share" / "jp-usd" / "ui"]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS) / "ui")
    return next((r / "index.html" for r in roots if (r / "index.html").is_file()), None)


_base_make_handler = service.make_handler


def make_handler(engine, control_token):
    engine.audit = operations.CachedAuditChain(engine.audit.path)
    topology = StorageTopologyCatalog(engine.root / "topology")
    base = _base_make_handler(engine, control_token)
    capacity = CapacityJobs(engine.root)

    class Handler(base):
        def _host_ok(self):
            # Blocks DNS-rebinding pages from reaching the loopback service.
            host = urlparse("//" + self.headers.get("Host", "")).hostname
            if host in service.ALLOWED_LOOPBACK_HOSTS:
                return True
            self.send_json(421, {"error": "Host is not allowed."})
            return False

        def do_OPTIONS(self):
            if self._host_ok():
                super().do_OPTIONS()

        def do_GET(self):
            if not self._host_ok():
                return
            route = urlparse(self.path).path
            page = ui_path() if route in ("/", "/index.html") else None
            if page:
                content, csp = render_console(page.read_text(encoding="utf-8"))
                self.send_response(200)
                for name, value in (("Content-Type", "text/html; charset=utf-8"),
                                    ("Content-Length", str(len(content))),
                                    ("Cache-Control", "no-store"),
                                    ("X-Content-Type-Options", "nosniff"),
                                    ("X-Frame-Options", "DENY"),
                                    ("Referrer-Policy", "no-referrer"),
                                    ("Content-Security-Policy", csp)):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(content)
            elif route == "/api/health":
                if self.authorized():
                    self._run(lambda: operations.health(engine))
            elif route == "/api/drives":
                if self.authorized():
                    self._run(lambda: {"drives": list_drives()})
            elif route == "/api/capacity":
                if self.authorized():
                    self._run(capacity.status)
            else:
                super().do_GET()

        def _run(self, task, code=200):
            try:
                result = task()
            except KeyError as exc:
                return self.send_json(404, {"error": f"Not found or missing field: {exc.args[0]}"})
            except (ValueError, TypeError, OSError) as exc:
                return self.send_json(400, {"error": str(exc)})
            except sqlite3.IntegrityError:
                return self.send_json(409, {"error": "That name or ID already exists."})
            except (StorageError, TopologyError, RuntimeError) as exc:
                return self.send_json(409, {"error": str(exc)})
            return self.send_json(code, result)

        def do_POST(self):
            if not self._host_ok():
                return
            parts = urlparse(self.path).path.strip("/").split("/")[1:]
            code, task = 200, None
            match parts:
                case ["capacity", "start"]:
                    code = 202
                    task = lambda b: capacity.start(b.get("path"), b.get("limitGb"))
                case ["capacity", "verify"]:
                    code = 202
                    task = lambda b: capacity.verify(b.get("path"))
                case ["capacity", "cancel"]:
                    task = lambda b: capacity.cancel(b.get("path"))
                case ["capacity", "clean"]:
                    task = lambda b: capacity.clean(b.get("path"))
                case ["scrub"]:
                    task = lambda b: operations.scrub(engine, b.get("repair") is True)
                case ["members"]:
                    code = 201
                    task = lambda b: {"id": operations.register_member(
                        engine, service.absolute_path(b.get("path")), b.get("id"))}
                case ["members", mid, "state"]:
                    task = lambda b: operations.set_member_enabled(engine, unquote(mid), b.get("enabled"))
                case ["topology", "pools"]:
                    code = 201
                    task = lambda b: topology.create_pool(b["name"], layout=b.get("layout", "span"))
                case ["topology", "pools", pool, "members"]:
                    # JSON values are not URL-encoded, so the drive ID is used as sent.
                    code = 202
                    task = lambda b: topology.assign_to_pool(
                        b["unique_id"], unquote(pool), confirmation=b.get("confirmation"))
                case ["topology", "pools", pool, "delete"]:
                    task = lambda b: topology.remove_pool(unquote(pool)) or {"deleted": unquote(pool)}
                case ["topology", "drives", drive, "detach"]:
                    task = lambda b: operations.detach_drive(
                        topology, unquote(drive), confirmation=b.get("confirmation"))
            if task is None:
                return super().do_POST()
            if self.authorized():
                self._run(lambda: task(self.read_body()), code)

    return Handler


def main():
    service.make_handler = make_handler
    service.main()


if __name__ == "__main__":
    main()
