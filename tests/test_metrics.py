import unittest
from jpstorage.metrics import render_metrics


class MetricsTests(unittest.TestCase):
    def test_renders_core_series_and_escapes_labels(self):
        status = {
            "members": [{"id": 'm"1', "online": True, "free_bytes": 5}, {"id": "m2", "online": False, "free_bytes": 0}],
            "objects": [{"state": "COMMITTED"}, {"state": "COMMITTED"}, {"state": "DEGRADED"}],
            "committed_bytes": 42, "audit": {"valid": True, "entries": 7},
        }
        text = render_metrics(status, {"running": False, "last_result": {"unhealthy": 2}, "last_finished": 12.5})
        self.assertIn("jpusd_members 2", text)
        self.assertIn("jpusd_members_online 1", text)
        self.assertIn('jpusd_member_free_bytes{member="m\\"1"} 5', text)
        self.assertIn('jpusd_objects{state="COMMITTED"} 2', text)
        self.assertIn('jpusd_objects{state="DEGRADED"} 1', text)
        self.assertIn("jpusd_audit_valid 1", text)
        self.assertIn("jpusd_scrub_last_unhealthy_objects 2", text)
        self.assertTrue(text.endswith("\n"))

    def test_empty_status(self):
        text = render_metrics({})
        self.assertIn("jpusd_members 0", text)
        self.assertIn("jpusd_audit_valid 0", text)


if __name__ == "__main__":
    unittest.main()
