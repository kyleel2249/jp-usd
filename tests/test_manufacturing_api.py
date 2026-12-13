import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from jpstorage.engine import StorageEngine
from jpstorage.service import make_handler

TOKEN = "manufacturing-api-test-token-with-more-than-forty-characters"
INVENTORY = {"disks":[{"number":1,"uniqueId":"manufacturing-uid","serialNumber":"manufacturing-serial",
    "friendlyName":"Example SSD","busType":"NVMe","sizeBytes":1024**3,
    "logicalSectorSize":512,"physicalSectorSize":4096,"controller_model":"Phison PS5018-E18"}],
    "physicalDisks":[{"serialNumber":"manufacturing-serial","manufacturer":"Example","model":"Example SSD",
    "firmwareVersion":"1.0","healthStatus":"Healthy"}]}

class ManufacturingApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        engine=StorageEngine(self.temp.name)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(engine,TOKEN))
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.base=f"http://127.0.0.1:{self.server.server_address[1]}"
        self.call("/api/topology/inventory","POST",{"inventory":INVENTORY})
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=2); self.temp.cleanup()
    def call(self,path,method="GET",body=None):
        data=json.dumps(body).encode() if body is not None else None
        headers={"Authorization":"Bearer "+TOKEN}
        if data is not None: headers["Content-Type"]="application/json"
        with urlopen(Request(self.base+path,data=data,headers=headers,method=method),timeout=5) as r:
            return r.status,json.loads(r.read())
    def test_inventory_auto_registers_manufacturing_record(self):
        _,d=self.call("/api/manufacturing/devices/manufacturing-uid")
        self.assertEqual(d["controller"]["controller"],"Phison PS5018-E18")
        self.assertEqual(d["firmware_profile"]["flash_enabled"],False)
        self.assertEqual(d["provisioning_profile"]["mode"],"DRY_RUN")
    def test_catalog_and_revisioned_profiles(self):
        _,catalog=self.call("/api/manufacturing/controllers")
        self.assertGreaterEqual(catalog["count"],200)
        _,d=self.call("/api/manufacturing/devices/manufacturing-uid")
        _,updated=self.call("/api/manufacturing/devices/manufacturing-uid/profiles/firmware","PUT",
            {"profile":{"controller":"Phison PS5018-E18","flash_enabled":False},"expected_revision":d["firmware_profile"]["revision"]})
        self.assertEqual(updated["revision"],2)
    def test_history_and_manufacturing_tests_are_persisted(self):
        self.call("/api/manufacturing/devices/manufacturing-uid/firmware-history","POST",
            {"version":"2.0","status":"BUILT","source":"ci"})
        self.call("/api/manufacturing/devices/manufacturing-uid/tests","POST",
            {"test_name":"capacity","status":"PASS","results":{"bytes":1024}})
        _,d=self.call("/api/manufacturing/devices/manufacturing-uid")
        self.assertEqual(len(d["firmware_history"]),2)
        self.assertEqual(d["manufacturing_tests"][0]["status"],"PASS")

if __name__=="__main__": unittest.main()
