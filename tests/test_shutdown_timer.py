import datetime as dt
import unittest

from core.shutdown_timer import ShutdownTimers, format_remaining, parse_when


class TestShutdownTimer(unittest.TestCase):
    def test_parse_when_durations_and_clock(self):
        base = dt.datetime(2026, 12, 7, 20, 0, 0).timestamp()
        self.assertEqual(parse_when("90p", now=base), base + 90 * 60)
        self.assertEqual(parse_when("1h30", now=base), base + 90 * 60)
        self.assertEqual(parse_when("2h", now=base), base + 120 * 60)
        self.assertEqual(
            parse_when("22:30", now=base),
            dt.datetime(2026, 12, 7, 22, 30, 0).timestamp(),
        )
        # Earlier clock rolls to tomorrow
        self.assertEqual(
            parse_when("07:05", now=base),
            dt.datetime(2026, 12, 8, 7, 5, 0).timestamp(),
        )
        self.assertIsNone(parse_when("abc", now=base))

    def test_format_remaining_and_pop_due_warn(self):
        self.assertEqual(format_remaining(3665), "1h01p")
        self.assertEqual(format_remaining(125), "2p05s")
        timers = ShutdownTimers()
        timers.set(1, 1000.0)
        self.assertEqual(timers.pop_warn(now=900.0), [])
        self.assertEqual(timers.pop_warn(now=950.0), [1])
        self.assertEqual(timers.pop_warn(now=960.0), [])
        self.assertEqual(timers.pop_due(now=999.0), [])
        self.assertEqual(timers.pop_due(now=1000.0), [1])
        self.assertIsNone(timers.get(1))


if __name__ == "__main__":
    unittest.main()
