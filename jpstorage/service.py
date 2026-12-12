from __future__ import annotations
import argparse
import csv
import hmac
import json
import secrets
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .engine import StorageEngine

MAX_BODY_BYTES = 64 * 1024
ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def secure_token_file(path: Path) -> None:
    import os
    if os.name == "nt":
        system32 = Path(os.environ.get("SystemRoot", r"C:\\Windows")) / "System32"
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
    with path.open("x", encoding="utf-8") as handle:
        handle.write(token + "\n")
        handle.flush()
    try:
        secure_token_file(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    print(f"Created local API control token at: {path}")
    print("Protect this token file; the desktop console reads it for the signed-in user.")
    return token


def make_handler(engine: StorageEngine, control_token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "JPUSD-Control/0.3"

        def _origin(self):
            origin = self.headers.get("Origin", "")
            parsed = urlparse(origin)
            if parsed.scheme == "http" and parsed.hostname in ALLOWED_LOOPBACK_HOSTS and not parsed.username:
                return origin
            return None

        def send_json(self, code, data):
            raw = json.dumps(data, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            origin = self._origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self):
            scheme, _, supplied = self.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not supplied:
                self.send_json(401, {"error": "Bearer token required."})
                return False
            if not hmac.compare_digest(supplied.encode("utf-8"), control_token.encode("utf-8")):
                self.send_json(403, {"error": "Invalid control token."})
                return False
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
                ui_file = next((item for item in candidates if item.is_file()), None)
                if ui_file is None:
                    return self.send_json(404, {"error": "console UI is not packaged"})
                content = ui_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(content)
                return
            if not self.authorized():
                return
            try:
                if route == "/api/status":
                    return self.send_json(200, engine.status())
                if route == "/api/members":
                    return self.send_json(200, {"members": engine.members()})
                if route == "/api/objects":
                    return self.send_json(200, {"objects": engine.list_objects()})
                if route == "/api/audit":
                    return self.send_json(200, engine.audit_status())
                if route.startswith("/api/verify/"):
                    return self.send_json(200, engine.verify(route.rsplit("/", 1)[-1]))
                return self.send_json(404, {"error": "not found"})
            except KeyError:
                return self.send_json(404, {"error": "object not found"})
            except Exception as exc:
                return self.send_json(500, {"error": str(exc)})

        def do_POST(self):
            if not self.authorized():
                return
            route = urlparse(self.path).path
            try:
                body = self.read_body()
                if route == "/api/members":
                    member_id = engine.add_member(body["path"], body.get("id"))
                    return self.send_json(201, {"id": member_id})
                if route == "/api/objects":
                    result = engine.put(body["name"], body["source"], int(body.get("replicas", 1)))
                    return self.send_json(201, result)
                if route == "/api/recover":
                    return self.send_json(200, engine.recover())
                return self.send_json(404, {"error": "not found"})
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
    args = parser.parse_args()
    if args.host not in ("127.0.0.1", "::1", "localhost"):
        parser.error("API must bind to a loopback address.")
    root = Path(args.root).expanduser().resolve()
    token_path = Path(args.token_file).expanduser() if args.token_file else root / "control.token"
    token = load_or_create_token(token_path)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(StorageEngine(root), token))
    server.daemon_threads = True
    print(f"JP-USD authenticated service listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
