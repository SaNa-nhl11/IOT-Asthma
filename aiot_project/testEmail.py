import re
from pathlib import Path

import requests

KEYS_FILE = Path(__file__).with_name("keys.txt")
EMAILJS_URL = "https://api.emailjs.com/api/v1.0/email/send"
REQUIRED_KEYS = (
    "EMAILJS_SERVICE_ID",
    "EMAILJS_TEMPLATE_ID",
    "EMAILJS_PUBLIC_KEY",
    "EMAILJS_PRIVATE_KEY",
    "ALERT_EMAIL",
)


class EmailJSAlertError(Exception):
    pass


def load_keys(path=KEYS_FILE):
    keys = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("$env:"):
            line = line[5:]
        match = re.match(
            r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*(.*?)\s*;?$", line
        )
        if not match:
            continue
        name, value = match.groups()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        keys[name] = value

    missing = [name for name in REQUIRED_KEYS if not keys.get(name)]
    if missing:
        raise EmailJSAlertError(
            f"Configuration EmailJS manquante dans {path}: "
            + ", ".join(missing)
        )
    return keys


def send_email_alert(keys, values, high_probability, time_text):
    missing = [name for name in REQUIRED_KEYS if not keys.get(name)]
    if missing:
        raise EmailJSAlertError(
            "Configuration EmailJS manquante : " + ", ".join(missing)
        )

    payload = {
        "service_id": keys["EMAILJS_SERVICE_ID"],
        "template_id": keys["EMAILJS_TEMPLATE_ID"],
        "user_id": keys["EMAILJS_PUBLIC_KEY"],
        "accessToken": keys["EMAILJS_PRIVATE_KEY"],
        "template_params": {
            "to_email": keys["ALERT_EMAIL"],
            "risk_level": "ÉLEVÉ",
            "proba_high": f"{high_probability:.2f}",
            "time": time_text,
            "temperature": f"{values['temperature']:g}",
            "humidity": f"{values['humidity']:g}",
            "co2": f"{values['co2']:g}",
            "air_quality": f"{values['air_quality']:g}",
        },
    }

    try:
        response = requests.post(EMAILJS_URL, json=payload, timeout=10)
    except requests.RequestException as exc:
        raise EmailJSAlertError("Connexion au service EmailJS impossible.") from exc

    if not response.ok:
        raise EmailJSAlertError(
            f"EmailJS a refusé l'envoi (HTTP {response.status_code}) : "
            f"{response.text}"
        )


def main():
    keys = load_keys()
    test_values = {
        "temperature": 31,
        "humidity": 75,
        "co2": 1700,
        "air_quality": 190,
    }
    try:
        send_email_alert(keys, test_values, 0.99, "test")
    except EmailJSAlertError as exc:
        raise SystemExit(str(exc)) from exc
    print("Courriel de test envoyé avec succès.")


if __name__ == "__main__":
    main()
