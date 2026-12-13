from __future__ import annotations
import argparse
import csv
import hmac
import json
import os
import secrets
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import __version__, maintenance
from .auth_guard import AuthThrottle
from .engine import StorageEngine
from .firmware import FirmwareCatalog, FirmwareError, FirmwareManager
from .metrics import render_metrics
from .scrub import Scrubber
from .topology import StorageTopologyCatalog
from .manufacturing import ManufacturingRegistry, controller_catalog

MAX_BODY_BYTES = 2 * 1024 * 1024
ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
UI_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


class ThreadingHTTPServerV6(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def secure_token_file(path: Path) -> None:
    if os.name == "nt":
        system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        whoami = system32 / "whoami.exe"
        icacls = system32 / "icacls.exe"
        result = subprocess.run([str(whoami), "/user", "/fo", "csv", "/nh"],
                                capture_output=True, text=True, check=True)
        rows = list(csv.reader(line for line in result.stdout.splitlines() if line.strip()))
        sid = next((value.strip() for row in rows for value in row if value.strip().startswith("S-1-")), None)
        if not sid:
            raise RuntimeError("Could not resolve the signed-in Windows user's SID for token ACL.")
        subprocess.run([str(icacls), str(path), "/inheritance:r", "/grant:r",
                        f"*{sid}:(F)", "SYSTEM:(F)"],
                       capture_output=True, text=True, check=True)
    else:
        os.chmod(path.parent, 0o700)
        os.chmod(path, 0o600)


def load_or_create_token(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Control token path must be a regular, non-symlink file.")
        secure_token_file(path)
        token = path.read_text(encoding="utf-8").strip()
        if len(token) < 40:
            raise RuntimeError("Existing control token is invalid; rotate it securely.")
        return token
    token = secrets.token_urlsafe(48)
    # Owner-only from the moment of creation.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    try:
        secure_token_file(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print(f"Created local API control token at: {path}")
    print("Protect this token file; the desktop console reads it for the signed-in user.")
    return token


def absolute_path(value) -> str:
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("A full (absolute) path is required.")
    return value


def make_handler(engine: StorageEngine, control_token: str, throttle: AuthThrottle | None = None,
                 scrubber: Scrubber | None = None, firmware: FirmwareManager | None = None,
                 firmware_enabled: bool = False):
    topology = StorageTopologyCatalog(engine.root / "topology")
    manufacturing = ManufacturingRegistry(engine.root / "manufacturing", topology, engine.audit)
    throttle = throttle or AuthThrottle()
    scrubber = scrubber or Scrubber(engine)
    firmware = firmware or FirmwareManager(topology, FirmwareCatalog(engine.root / "firmware-catalog.json"),
                                           engine.audit, enabled=firmware_enabled)

    class Handler(BaseHTTPRequestHandler):
        server_version = "JPUSD-Control/0.4"

        def _origin(self):
            origin = self.headers.get("Origin", "")
            parsed = urlparse(origin)
            if parsed.scheme == "http" and parsed.hostname in ALLOWED_LOOPBACK_HOSTS and not parsed.username:
                return origin
            return None

        def _common_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            origin = self._origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")

        def send_json(self, code, data, headers=None):
            raw = json.dumps(data, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._common_headers()
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        def send_text(self, code, text, content_type="text/plain; version=0.0.4; charset=utf-8"):
            raw = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self._common_headers()
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self):
            client = self.client_address[0]
            wait = throttle.blocked_for(client)
            if wait > 0:
                retry = str(int(wait) + 1)
                self.send_json(429, {"error": "Too many failed authentication attempts.",
                                     "retry_after_seconds": int(retry)}, {"Retry-After": retry})
                return False
            scheme, _, supplied = self.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not supplied:
                self.send_json(401, {"error": "Bearer token required."})
                return False
            if not hmac.compare_digest(supplied.encode("utf-8"), control_token.encode("utf-8")):
                throttle.record_failure(client)
                self.send_json(403, {"error": "Invalid control token."})
                return False
            throttle.record_success(client)
            return True

        def read_body(self):
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                raise ValueError("Content-Length is required.")
            length = int(raw_length)
            if length < 1 or length > MAX_BODY_BYTES:
                raise ValueError("Request body size is outside the allowed limit.")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete request body.")
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("JSON request body must be an object.")
            return body

        def read_optional_body(self):
            if int(self.headers.get("Content-Length") or 0) < 1:
                return {}
            return self.read_body()

        def do_OPTIONS(self):
            origin = self._origin()
            if not origin:
                return self.send_json(403, {"error": "Origin is not allowed."})
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Max-Age", "300")
            self.send_header("Vary", "Origin")
            self.end_headers()

        def do_GET(self):
            route = urlparse(self.path).path
            if route in ("/", "/index.html"):
                candidates = []
                bundle_root = getattr(sys, "_MEIPASS", None)
                if bundle_root:
                    candidates.append(Path(bundle_root) / "ui" / "index.html")
                candidates.append(Path(__file__).resolve().parents[1] / "ui" / "index.html")
                candidates.append(Path(sys.prefix) / "share" / "jp-usd" / "ui" / "index.html")
                ui_file = next((item for item in candidates if item.is_file()), None)
                if ui_file is None:
                    return self.send_json(404, {"error": "console UI is not packaged"})
                content = ui_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", UI_CONTENT_SECURITY_POLICY)
                self.end_headers()
                self.wfile.write(content)
                return
            if route == "/api/health":
                # Liveness probe: deliberately exposes nothing beyond "the service is up".
                return self.send_json(200, {"status": "ok", "version": __version__})
            if not self.authorized():
                return
            try:
                if route == "/api/status":
                    return self.send_json(200, engine.status())
                if route == "/api/metrics":
                    return self.send_text(200, render_metrics(engine.status(), scrubber.status()))
                if route == "/api/scrub":
                    return self.send_json(200, scrubber.status())
                if route == "/api/topology":
                    return self.send_json(200, topology.topology())
                if route == "/api/manufacturing/controllers":
                    return self.send_json(200, {"count": len(controller_catalog()), "controllers": controller_catalog()})
                if route == "/api/manufacturing/devices":
                    return self.send_json(200, {"devices": manufacturing.devices()})
                if route.startswith("/api/manufacturing/devices/"):
                    uid = unquote(route[len("/api/manufacturing/devices/"):])
                    return self.send_json(200, manufacturing.device(uid))
                if route == "/api/firmware/advisories":
                    return self.send_json(200, firmware.advisories())
                if route.startswith("/api/firmware/advisory/"):
                    return self.send_json(200, firmware.advisory(unquote(route[len("/api/firmware/advisory/"):])))
                if route == "/api/members":
                    return self.send_json(200, {"members": engine.members()})
                if route == "/api/objects":
                    return self.send_json(200, {"objects": engine.list_objects()})
                if route == "/api/audit":
                    return self.send_json(200, engine.audit_status())
                if route.startswith("/api/verify/"):
                    return self.send_json(200, engine.verify(route.rsplit("/", 1)[-1]))
                return self.send_json(404, {"error": "not found"})
            except FirmwareError as exc:
                return self.send_json(exc.status, {"error": str(exc)})
            except KeyError:
                return self.send_json(404, {"error": "object not found"})
            except Exception as exc:
                return self.send_json(500, {"error": str(exc)})

        def object_action(self, oid, action, body):
            try:
                if action == "restore":
                    result = maintenance.restore(engine, oid, absolute_path(body.get("destination")))
                elif action == "repair":
                    result = maintenance.repair(engine, oid)
                elif action == "delete":
                    result = maintenance.delete(engine, oid)
                else:
                    return self.send_json(404, {"error": "not found"})
            except KeyError:
                return self.send_json(404, {"error": "object not found"})
            return self.send_json(200, result)

        def do_PUT(self):
            if not self.authorized():
                return
            route = urlparse(self.path).path
            try:
                body = self.read_body()
                parts = route.strip("/").split("/")
                if len(parts) == 6 and parts[:3] == ["api", "manufacturing", "devices"] and parts[4] == "profiles" and parts[5] in {"firmware", "provisioning"}:
                    return self.send_json(200, manufacturing.update_profile(
                        unquote(parts[3]), parts[5], body["profile"], body.get("expected_revision")))
                return self.send_json(404, {"error": "not found"})
            except KeyError as exc:
                return self.send_json(404, {"error": str(exc)})
            except (TypeError, ValueError, OSError) as exc:
                return self.send_json(400, {"error": str(exc)})
            except Exception as exc:
                return self.send_json(409, {"error": str(exc)})

        def do_POST(self):
            if not self.authorized():
                return
            route = urlparse(self.path).path
            try:
                body = self.read_optional_body() if route == "/api/scrub" else self.read_body()
                parts = route.strip("/").split("/")
                if route == "/api/scrub":
                    repair = body.get("auto_repair")
                    if repair is not None and not isinstance(repair, bool):
                        raise ValueError("auto_repair must be true or false.")
                    if scrubber.trigger(auto_repair=repair):
                        return self.send_json(202, {"started": True})
                    return self.send_json(409, {"started": False, "error": "A scrub is already running."})
                if len(parts) == 4 and parts[:2] == ["api", "objects"]:
                    return self.object_action(parts[2], parts[3], body)
                if route == "/api/topology/inventory":
                    imported = topology.import_inventory(body["inventory"])
                    imported["manufacturing"] = manufacturing.sync_inventory(body["inventory"])
                    return self.send_json(200, imported)
                if route == "/api/topology/pools":
                    return self.send_json(201, topology.create_pool(body["name"],
                                                                     layout=body.get("layout", "span")))
                if len(parts) == 5 and parts[:3] == ["api", "topology", "pools"] and parts[4] == "members":
                    result = topology.assign_to_pool(unquote(body["unique_id"]), unquote(parts[3]),
                                                      confirmation=body.get("confirmation"))
                    try:  # advisory only; never blocks the assignment
                        result["firmware_advisory"] = firmware.catalog.advisory(
                            firmware._record(result["unique_id"]))
                    except Exception:
                        pass
                    return self.send_json(202, result)
                if len(parts) == 5 and parts[:3] == ["api", "topology", "drives"] and parts[4] == "independent":
                    result = topology.keep_independent(unquote(parts[3]),
                                                       confirmation=body.get("confirmation"),
                                                       fixed=bool(body.get("fixed", False)))
                    return self.send_json(200, result)
                if route == "/api/firmware/inspect":
                    return self.send_json(200, firmware.inspect(str(body["unique_id"])))
                if len(parts) == 6 and parts[:3] == ["api", "manufacturing", "devices"] and parts[4] == "profiles" and parts[5] in {"firmware", "provisioning"}:
                    return self.send_json(200, manufacturing.update_profile(unquote(parts[3]), parts[5], body["profile"], body.get("expected_revision")))
                if len(parts) == 5 and parts[:3] == ["api", "manufacturing", "devices"] and parts[4] == "firmware-history":
                    return self.send_json(201, manufacturing.add_firmware_version(unquote(parts[3]), body.get("version"), image_sha256=body.get("image_sha256"), source=body.get("source", "operator"), status=body.get("status", "RECORDED"), notes=body.get("notes", "")))
                if len(parts) == 5 and parts[:3] == ["api", "manufacturing", "devices"] and parts[4] == "tests":
                    return self.send_json(201, manufacturing.add_test(unquote(parts[3]), body.get("test_name"), body.get("status"), body.get("results"), body.get("operator", "")))
                if route == "/api/firmware/apply":
                    execute = body.get("execute", False)
                    if not isinstance(execute, bool):
                        raise ValueError("execute must be true or false.")
                    return self.send_json(200, firmware.apply(
                        str(body["unique_id"]), body.get("image_path"), body.get("expected_sha256"),
                        confirmation=body.get("confirmation"), slot=body.get("slot"), execute=execute))
                if route == "/api/members":
                    member_id = engine.add_member(absolute_path(body["path"]), body.get("id"))
                    return self.send_json(201, {"id": member_id})
                if route == "/api/objects":
                    result = engine.put(body["name"], absolute_path(body["source"]),
                                        int(body.get("replicas", 1)))
                    return self.send_json(201, result)
                if route == "/api/recover":
                    return self.send_json(200, engine.recover())
                return self.send_json(404, {"error": "not found"})
            except FirmwareError as exc:
                return self.send_json(exc.status, {"error": str(exc)})
            except (KeyError, TypeError, ValueError, OSError) as exc:
                return self.send_json(400, {"error": str(exc)})
            except Exception as exc:
                return self.send_json(409, {"error": str(exc)})

        def log_message(self, fmt, *args):
            print("JPUSD API:", fmt % args)

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(Path.home() / ".jp-usd"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token-file", default=None)
    parser.add_argument("--enable-firmware-updates", action="store_true",
                        help="Allow vendor firmware images to be flashed (Windows only). Off by default; "
                             "advisories and dry runs always work.")
    parser.add_argument("--scrub-interval", type=float, default=0.0,
                        help="Seconds between automatic integrity scrubs (0 disables; default 0).")
    parser.add_argument("--scrub-auto-repair", action="store_true",
                        help="Let scheduled scrubs repair damaged replicas from healthy copies.")
    args = parser.parse_args()
    if args.host not in ALLOWED_LOOPBACK_HOSTS:
        parser.error("API must bind to a loopback address.")
    if args.scrub_interval < 0:
        parser.error("--scrub-interval cannot be negative.")
    root = Path(args.root).expanduser().resolve()
    token_path = Path(args.token_file).expanduser() if args.token_file else root / "control.token"
    token = load_or_create_token(token_path)
    ipv6 = ":" in args.host
    server_class = ThreadingHTTPServerV6 if ipv6 else ThreadingHTTPServer
    engine = StorageEngine(root)
    scrubber = Scrubber(engine, interval_seconds=args.scrub_interval, auto_repair=args.scrub_auto_repair)
    server = server_class((args.host, args.port), make_handler(engine, token, scrubber=scrubber,
                                                         firmware_enabled=args.enable_firmware_updates))
    server.daemon_threads = True
    shown = f"[{args.host}]" if ipv6 else args.host
    print(f"JP-USD authenticated service listening on http://{shown}:{args.port}")
    if args.enable_firmware_updates:
        print("WARNING: firmware updates are ENABLED. Only vendor images, with typed confirmation, are accepted.")
    if scrubber.start():
        print(f"Scheduled integrity scrub every {args.scrub_interval:g}s"
              f"{' with auto-repair' if args.scrub_auto_repair else ''}.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        scrubber.stop()
        server.server_close()


if __name__ == "__main__":
    main()
