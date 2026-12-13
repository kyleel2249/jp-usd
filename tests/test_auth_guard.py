import unittest
from jpstorage.auth_guard import AuthThrottle


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class AuthThrottleTests(unittest.TestCase):
    def test_locks_after_repeated_failures_then_expires(self):
        clock = Clock()
        t = AuthThrottle(max_failures=3, window_seconds=60, lockout_seconds=30, clock=clock)
        for _ in range(2):
            t.record_failure("a")
        self.assertEqual(t.blocked_for("a"), 0.0)
        t.record_failure("a")
        self.assertGreater(t.blocked_for("a"), 0.0)
        self.assertEqual(t.blocked_for("b"), 0.0)
        clock.now += 31
        self.assertEqual(t.blocked_for("a"), 0.0)

    def test_old_failures_age_out_and_success_resets(self):
        clock = Clock()
        t = AuthThrottle(max_failures=2, window_seconds=10, lockout_seconds=30, clock=clock)
        t.record_failure("a")
        clock.now += 11
        t.record_failure("a")
        self.assertEqual(t.blocked_for("a"), 0.0)
        t.record_success("a")
        t.record_failure("a")
        self.assertEqual(t.blocked_for("a"), 0.0)

    def test_rejects_invalid_limit(self):
        with self.assertRaises(ValueError):
            AuthThrottle(max_failures=0)


if __name__ == "__main__":
    unittest.main()
