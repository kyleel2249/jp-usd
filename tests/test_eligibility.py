import unittest

from jpstorage import eligibility as e

GIB = 1 << 30


def disk(number, **extra):
    base = {"number": number, "uniqueId": f"id-{number}", "serialNumber": f"s{number}",
            "busType": "NVMe", "partitionStyle": "GPT", "sizeBytes": 100 * GIB,
            "logicalSectorSize": 512, "isBoot": False, "isSystem": False,
            "operationalStatus": ["Online"]}
    base.update(extra)
    return base


class EligibilityTests(unittest.TestCase):
    def test_states(self):
        inventory = {"disks": [disk(0, isBoot=True), disk(1), disk(2, busType="iSCSI"),
                               disk(3, isOffline=True), disk(4, partitionStyle="RAW"),
                               disk(5, uniqueId=""), disk(6), disk(7)],
                     "partitions": [{"diskNumber": 7, "offsetBytes": 1 << 20,
                                     "sizeBytes": 100 * GIB - (2 << 20)}]}
        states = [r["state"] for r in e.assess(inventory, allocated_ids=["id-6"])]
        self.assertEqual(states, [e.INELIGIBLE, e.ELIGIBLE, e.UNSUPPORTED, e.OFFLINE,
                                  e.MAINTENANCE, e.UNKNOWN, e.ALLOCATED, e.IN_USE])

    def test_free_regions_skip_partitions_and_align(self):
        parts = [{"diskNumber": 1, "offsetBytes": 10 * GIB + 5, "sizeBytes": 20 * GIB}]
        regions = e.free_regions(disk(1), parts)
        self.assertEqual(len(regions), 2)
        for region in regions:
            self.assertEqual(region["offsetBytes"] % (1 << 20), 0)
            end = region["offsetBytes"] + region["lengthBytes"]
            self.assertTrue(end <= 10 * GIB + 5 or region["offsetBytes"] >= 30 * GIB + 5)
            self.assertLessEqual(end, 100 * GIB - (1 << 20))

    def test_plan_requires_confirmation_and_eligibility(self):
        inventory = {"disks": [disk(0, isSystem=True), disk(1)], "partitions": []}
        with self.assertRaises(ValueError):
            e.plan_reservation(inventory, "id-1", GIB, confirmation="id-0")
        with self.assertRaises(ValueError):
            e.plan_reservation(inventory, "id-0", GIB, confirmation="id-0")
        plan = e.plan_reservation(inventory, "id-1", GIB, confirmation="id-1")
        self.assertEqual((plan["mode"], plan["offsetBytes"]), ("PLAN_ONLY", 1 << 20))


if __name__ == "__main__":
    unittest.main()
