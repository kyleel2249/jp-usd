import argparse,json
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from .engine import StorageEngine

def make_handler(engine):
 class H(BaseHTTPRequestHandler):
  def send_json(self,code,data):
   raw=json.dumps(data,default=str).encode(); self.send_response(code); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(raw))); self.send_header("Access-Control-Allow-Origin","http://127.0.0.1"); self.end_headers(); self.wfile.write(raw)
  def do_GET(self):
   route=urlparse(self.path).path
   if route=="/api/status": return self.send_json(200,engine.status())
   if route=="/api/members": return self.send_json(200,engine.members())
   if route=="/api/objects": return self.send_json(200,engine.list_objects())
   if route=="/api/recover": return self.send_json(200,engine.recover())
   self.send_json(404,{"error":"not found"})
  def do_POST(self):
   if urlparse(self.path).path!="/api/members": return self.send_json(404,{"error":"not found"})
   try:
    body=json.loads(self.rfile.read(int(self.headers.get("Content-Length","0")))); mid=engine.add_member(body["path"],body.get("id")); self.send_json(201,{"id":mid})
   except Exception as e: self.send_json(400,{"error":str(e)})
  def log_message(self,*args): pass
 return H

def main():
 p=argparse.ArgumentParser(); p.add_argument("--root",default=str(Path.home()/".jp-usd")); p.add_argument("--host",default="127.0.0.1"); p.add_argument("--port",type=int,default=8765); a=p.parse_args()
 if a.host not in ("127.0.0.1","::1","localhost"): p.error("API is loopback-only.")
 server=ThreadingHTTPServer((a.host,a.port),make_handler(StorageEngine(a.root)))
 print(f"JP-USD service listening on http://{a.host}:{a.port}"); server.serve_forever()
if __name__=="__main__": main()
