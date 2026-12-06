from datetime import datetime, timezone

EXPECTED_SENSOR_INTERVAL_SECONDS = 60
SENSOR_STALE_AFTER_SECONDS = EXPECTED_SENSOR_INTERVAL_SECONDS * 2


def sensor_age_seconds(timestamp, now=None):
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - timestamp).total_seconds())


def is_sensor_stale(timestamp, now=None):
    return sensor_age_seconds(timestamp, now) >= SENSOR_STALE_AFTER_SECONDS
