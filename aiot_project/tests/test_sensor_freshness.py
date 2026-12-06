import unittest
from datetime import datetime, timedelta, timezone

from sensor_freshness import is_sensor_stale, sensor_age_seconds


class SensorFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)

    def test_is_fresh_before_two_sensor_intervals(self):
        timestamp = self.now - timedelta(seconds=119)

        self.assertFalse(is_sensor_stale(timestamp, self.now))

    def test_is_stale_at_two_sensor_intervals(self):
        timestamp = self.now - timedelta(seconds=120)

        self.assertTrue(is_sensor_stale(timestamp, self.now))

    def test_future_timestamp_has_zero_age(self):
        timestamp = self.now + timedelta(seconds=30)

        self.assertEqual(sensor_age_seconds(timestamp, self.now), 0)
        self.assertFalse(is_sensor_stale(timestamp, self.now))


if __name__ == "__main__":
    unittest.main()
