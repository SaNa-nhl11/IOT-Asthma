# AIOT asthma risk predictor

This folder contains the sensor-risk model, the Streamlit dashboard, and the
EmailJS alert integration.

## Local setup

1. Copy `keys.example.txt` to `keys.txt` and fill in the ThingSpeak and EmailJS
   values. Never commit `keys.txt`.
2. Install the dependencies with `python -m pip install -r requirements.txt`.
3. Run the dashboard with `streamlit run dashboard.py`.
4. Run `python phase3_predict.py --demo` for an offline model check.

The standalone ThingSpeak monitor also requires `TS_CHANNEL_ID`,
`TS_READ_KEY` (optional for a public sensor channel), and `TS_AI_WRITE_KEY` in
the process environment.
