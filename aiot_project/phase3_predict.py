"""
Phase 3 - Lecture ThingSpeak -> prédiction IA -> écriture du résultat.

Usage :
    python phase3_predict.py --demo            # test hors-ligne (sans ThingSpeak)
    python phase3_predict.py                   # boucle réelle
    python phase3_predict.py --once            # une seule lecture réelle

Variables d'environnement (jamais de clés dans le code) :
    TS_CHANNEL_ID      ID du canal des capteurs (Asthma_Env_Monitor)
    TS_READ_KEY        Read API Key de ce canal (laisser vide si canal public)
    TS_AI_WRITE_KEY    Write API Key du 2e canal (Asthma_AI_Results)

Les paramètres EmailJS (EMAILJS_* et ALERT_EMAIL) sont lus depuis keys.txt.
"""
import argparse
import os
import time
import joblib
import pandas as pd
import requests

from testEmail import (
    EmailJSAlertError,
    load_keys as load_email_keys,
    send_email_alert,
)

MODEL_PATH = "models/risk_model.joblib"
POLL_SECONDS = 20          # ThingSpeak gratuit : 15 s minimum
TIMEOUT = 10
BASE = "https://api.thingspeak.com"

# Bornes physiques : au-delà, la mesure est considérée comme aberrante
VALID_RANGE = {
    "temperature": (-10, 50),
    "humidity": (0, 100),
    "co2": (300, 5000),
    "air_quality": (0, 500),
}


# ---------- 1. Modèle ----------
def load_model():
    bundle = joblib.load(MODEL_PATH)
    return (bundle["model"], bundle["features"], bundle["labels"],
            bundle.get("high_threshold"))


# ---------- 2. Lecture ThingSpeak ----------
def read_last_entry(channel_id, read_key):
    """Retourne (entry_id, mesures:dict) ou None si indisponible."""
    url = f"{BASE}/channels/{channel_id}/feeds/last.json"
    params = {"api_key": read_key} if read_key else {}
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT)
        r.raise_for_status()
        d = r.json()
        values = {
            "temperature": float(d["field1"]),
            "humidity": float(d["field2"]),
            "co2": float(d["field3"]),
            "air_quality": float(d["field4"]),
        }
        return int(d["entry_id"]), values
    except (requests.RequestException, KeyError, TypeError, ValueError) as e:
        print(f"[WARN] Lecture impossible : {e}")
        return None


def is_valid(values):
    return all(lo <= values[k] <= hi for k, (lo, hi) in VALID_RANGE.items())


# ---------- 3. Prédiction ----------
def predict(model, features, values, high_threshold=None):
    X = pd.DataFrame([[values[f] for f in features]], columns=features)
    proba = model.predict_proba(X)[0]
    classes = list(model.classes_)
    level = int(model.predict(X)[0])
    p_high = float(proba[classes.index(2)]) if 2 in classes else 0.0
    if high_threshold is not None and p_high >= high_threshold:
        level = 2
    return level, p_high


# ---------- 4. Écriture du résultat (2e canal) ----------
def write_result(write_key, level, p_high, source_entry):
    try:
        r = requests.post(
            f"{BASE}/update",
            data={"api_key": write_key, "field1": level,
                  "field2": round(p_high, 3), "field3": source_entry},
            timeout=TIMEOUT,
        )
        ok = r.status_code == 200 and r.text.strip() != "0"
        if not ok:
            print(f"[WARN] Ecriture refusée (HTTP {r.status_code}, rép={r.text.strip()})")
        return ok
    except requests.RequestException as e:
        print(f"[WARN] Ecriture impossible : {e}")
        return False


# ---------- 5. Mode démo hors-ligne ----------
DEMO_SCENARIOS = [
    ("Normal",           {"temperature": 22, "humidity": 45, "co2": 500,  "air_quality": 30}),
    ("Pièce confinée",   {"temperature": 24, "humidity": 55, "co2": 1300, "air_quality": 100}),
    ("Humidité élevée",  {"temperature": 23, "humidity": 78, "co2": 700,  "air_quality": 70}),
    ("Pic de pollution", {"temperature": 22, "humidity": 45, "co2": 800,  "air_quality": 220}),
    ("Cumul de risques", {"temperature": 31, "humidity": 75, "co2": 1700, "air_quality": 190}),
    ("Capteur en panne", {"temperature": 22, "humidity": 450, "co2": 500, "air_quality": 30}),
]


def run_demo(model, features, labels, high_threshold):
    print("=== MODE DEMO (aucune connexion) ===")
    for i, (name, v) in enumerate(DEMO_SCENARIOS, 1):
        print(f"\n[{i}] {name} : {v}")
        if not is_valid(v):
            print("    -> mesure aberrante, ignorée")
            continue
        level, p_high = predict(model, features, v, high_threshold)
        print(f"    -> risque = {labels[level].upper()}  (P(Élevé) = {p_high:.2f})")
        if level == 2:
            print("    !!! ALERTE : risque respiratoire élevé !!!")


# ---------- 6. Boucle principale ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="test hors-ligne")
    ap.add_argument("--once", action="store_true", help="une seule lecture")
    args = ap.parse_args()

    model, features, labels, high_threshold = load_model()
    if args.demo:
        return run_demo(model, features, labels, high_threshold)

    channel = os.getenv("TS_CHANNEL_ID")
    read_key = os.getenv("TS_READ_KEY", "")
    write_key = os.getenv("TS_AI_WRITE_KEY")
    if not channel or not write_key:
        raise SystemExit("Définissez TS_CHANNEL_ID et TS_AI_WRITE_KEY "
                         "(voir l'en-tête du fichier).")
    try:
        email_keys = load_email_keys()
    except EmailJSAlertError as exc:
        raise SystemExit(str(exc)) from exc

    last_seen = None
    last_alerted_entry = None
    print("Surveillance en cours... (Ctrl+C pour arrêter)")
    while True:
        res = read_last_entry(channel, read_key)
        if res:
            entry_id, values = res
            if entry_id == last_seen:
                print(f"Pas de nouvelle mesure (entry {entry_id})")
            elif not is_valid(values):
                print(f"[WARN] Mesure aberrante ignorée : {values}")
                last_seen = entry_id
            else:
                level, p_high = predict(model, features, values, high_threshold)
                stamp = time.strftime("%H:%M:%S")
                print(f"[{stamp}] entry {entry_id} {values} -> "
                      f"{labels[level].upper()} (P_élevé={p_high:.2f})")
                if level == 2:
                    print("    !!! ALERTE : risque respiratoire élevé !!!")
                    if entry_id != last_alerted_entry:
                        try:
                            send_email_alert(
                                email_keys, values, p_high, stamp
                            )
                        except EmailJSAlertError as exc:
                            print(f"[ERROR] Envoi de l'alerte email impossible : {exc}")
                        else:
                            last_alerted_entry = entry_id
                            print("    Alerte email envoyée.")
                if write_result(write_key, level, p_high, entry_id):
                    last_seen = entry_id
        if args.once:
            break
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()