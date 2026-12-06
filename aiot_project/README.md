# AIOT asthma risk predictor

## Dashboard login

1. Run `python setup_dashboard_auth.py` and enter a username and a password of
   at least 12 characters. The password is entered without being echoed.
2. Add the two generated `DASHBOARD_*` lines to `keys.txt`, alongside the
   ThingSpeak and EmailJS settings. Keep `keys.txt` private; it is ignored by
   Git.
3. Start the dashboard with `streamlit run dashboard.py`.

The password is stored as a salted PBKDF2-HMAC-SHA256 hash. The dashboard
fails closed if the login settings are missing. Use HTTPS when exposing it
outside a trusted local network.

## Sensor freshness

The ESP32 is expected to publish a measurement every 60 seconds. The
dashboard marks its data as stale after 120 seconds without a new measurement
and does not run a new prediction or risk email alert from stale data.

## Model test

Run `python phase3_predict.py --demo` for an offline model check.
