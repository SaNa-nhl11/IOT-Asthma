import hmac
import os
import re
import threading
from pathlib import Path

import joblib
import pandas as pd
import requests
import streamlit as st
from dashboard_auth import PasswordHashError, verify_password
from phase3_predict import is_valid, predict
from sensor_freshness import (
    SENSOR_STALE_AFTER_SECONDS,
    is_sensor_stale,
    sensor_age_seconds,
)
from testEmail import EmailJSAlertError, send_email_alert

BASE_URL = "https://api.thingspeak.com"
KEYS_FILE = Path(__file__).with_name("keys.txt")
MODEL_PATH = Path(__file__).with_name("models") / "risk_model.joblib"
REQUIRED_KEYS = ("TS_CHANNEL_ID", "TS_AI_CHANNEL_ID", "TS_AI_READ_KEY")
WRITE_KEY = "TS_AI_WRITE_KEY"
SENSOR_FIELDS = {
    "temperature": "field1",
    "humidity": "field2",
    "co2": "field3",
    "air_quality": "field4",
}
SENSOR_LABELS = {
    "temperature": ("Température", "°C"),
    "humidity": ("Humidité", "%"),
    "co2": ("CO₂", "ppm"),
    "air_quality": ("Qualité de l'air", ""),
}
RISK_LABELS = {0: "Faible", 1: "Modéré", 2: "Élevé"}


class ThingSpeakError(Exception):
    pass


def load_keys(path):
    keys = {}
    if path.exists():
        for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("$env:"):
                line = line[5:]
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*(.*?)\s*;?$", line)
            if not match:
                continue
            name, value = match.groups()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            keys[name] = value

    for name in set(REQUIRED_KEYS) | {"TS_READ_KEY", WRITE_KEY}:
        if os.environ.get(name):
            keys[name] = os.environ[name]
    return keys


def require_dashboard_login(keys):
    username = keys.get("DASHBOARD_USERNAME", "")
    password_hash = keys.get("DASHBOARD_PASSWORD_HASH", "")
    missing = [
        name for name, value in (
            ("DASHBOARD_USERNAME", username),
            ("DASHBOARD_PASSWORD_HASH", password_hash),
        ) if not value
    ]
    if missing:
        st.error(
            "Accès bloqué : configuration d'identification manquante dans keys.txt "
            + ", ".join(missing)
        )
        st.info("Génère les identifiants avec `python setup_dashboard_auth.py`.")
        return False

    if st.session_state.get("dashboard_authenticated"):
        if st.sidebar.button("Déconnexion"):
            st.session_state.pop("dashboard_authenticated", None)
            st.rerun()
        return True

    st.title("Connexion au tableau de bord")
    with st.form("dashboard_login"):
        submitted_username = st.text_input("Identifiant")
        submitted_password = st.text_input("Mot de passe", type="password")
        submitted = st.form_submit_button("Se connecter")

    if not submitted:
        return False

    try:
        password_matches = verify_password(submitted_password, password_hash)
    except PasswordHashError:
        st.error("Le hash du mot de passe dans keys.txt est invalide.")
        return False

    username_matches = hmac.compare_digest(
        submitted_username.encode("utf-8"),
        username.encode("utf-8"),
    )
    if username_matches and password_matches:
        st.session_state["dashboard_authenticated"] = True
        st.rerun()

    st.error("Identifiant ou mot de passe incorrect.")
    return False


def fetch_feeds(channel_id, read_key, limit, channel_name):
    params = {"results": limit}
    if read_key:
        params["api_key"] = read_key
    try:
        response = requests.get(
            f"{BASE_URL}/channels/{channel_id}/feeds.json",
            params=params,
            timeout=10,
        )
    except requests.RequestException as exc:
        raise ThingSpeakError(f"Connexion au canal {channel_name} impossible.") from exc

    if not response.ok:
        raise ThingSpeakError(
            f"ThingSpeak a refusé la lecture du canal {channel_name} "
            f"(HTTP {response.status_code})."
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise ThingSpeakError(
            f"Réponse invalide du canal {channel_name}."
        ) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("feeds"), list):
        raise ThingSpeakError(f"Format de données invalide pour le canal {channel_name}.")
    return payload["feeds"]


def publish_result(write_key, level, high_probability, source_entry):
    try:
        response = requests.post(
            f"{BASE_URL}/update",
            data={
                "api_key": write_key,
                "field1": level,
                "field2": round(high_probability, 3),
                "field3": source_entry,
            },
            timeout=10,
        )
    except requests.RequestException as exc:
        raise ThingSpeakError("Impossible de publier le résultat IA sur ThingSpeak.") from exc

    if not response.ok:
        raise ThingSpeakError(
            f"ThingSpeak a refusé la publication du résultat IA "
            f"(HTTP {response.status_code})."
        )
    entry_id = pd.to_numeric(response.text.strip(), errors="coerce")
    if pd.isna(entry_id) or int(entry_id) == 0:
        raise ThingSpeakError("ThingSpeak n'a pas confirmé la publication du résultat IA.")
    return int(entry_id)


def sensor_history(feeds):
    rows = []
    for feed in feeds:
        if not isinstance(feed, dict):
            continue
        values = {
            name: pd.to_numeric(feed.get(field), errors="coerce")
            for name, field in SENSOR_FIELDS.items()
        }
        timestamp = pd.to_datetime(feed.get("created_at"), utc=True, errors="coerce")
        entry_id = pd.to_numeric(feed.get("entry_id"), errors="coerce")
        if pd.isna(timestamp) or pd.isna(entry_id) or any(pd.isna(v) for v in values.values()):
            continue
        rows.append({
            "created_at": timestamp,
            "entry_id": str(int(entry_id)),
            **values,
        })
    if not rows:
        raise ThingSpeakError("Le canal capteur ne contient aucune mesure complète exploitable.")
    return pd.DataFrame(rows).sort_values("created_at").reset_index(drop=True)


def risk_history(feeds):
    rows = []
    for feed in feeds:
        if not isinstance(feed, dict):
            continue
        level = pd.to_numeric(feed.get("field1"), errors="coerce")
        probability = pd.to_numeric(feed.get("field2"), errors="coerce")
        timestamp = pd.to_datetime(feed.get("created_at"), utc=True, errors="coerce")
        entry_id = pd.to_numeric(feed.get("entry_id"), errors="coerce")
        if (pd.isna(level) or int(level) not in RISK_LABELS
                or pd.isna(timestamp) or pd.isna(entry_id)):
            continue
        source_entry = feed.get("field3")
        if source_entry is None or pd.isna(source_entry):
            source_entry = ""
        rows.append({
            "created_at": timestamp,
            "entry_id": int(entry_id),
            "risk_level": int(level),
            "risk_label": RISK_LABELS[int(level)],
            "high_probability": probability,
            "source_entry": str(source_entry).strip(),
        })
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values("entry_id").reset_index(drop=True)


def entry_key(value):
    number = pd.to_numeric(value, errors="coerce")
    return str(int(number)) if not pd.isna(number) else str(value).strip()


@st.cache_resource
def processing_state():
    return {
        "lock": threading.Lock(),
        "last_processed_entry": None,
        "last_result": None,
    }


def process_latest_sensor(sensor, risks, keys, model_bundle, state):
    source_entry = sensor["entry_id"]
    latest_ai_source = risks.iloc[-1]["source_entry"] if not risks.empty else ""
    source_key = entry_key(source_entry)

    with state["lock"]:
        if latest_ai_source and entry_key(latest_ai_source) == source_key:
            state["last_processed_entry"] = source_key
            state["last_result"] = None
            return None, "already-published"
        if state["last_processed_entry"] == source_key:
            status = (
                "already-processed"
                if state["last_result"] is not None
                else "invalid"
            )
            return state["last_result"], status

        values = {name: float(sensor[name]) for name in SENSOR_FIELDS}
        if not is_valid(values):
            state["last_processed_entry"] = source_key
            state["last_result"] = None
            return None, "invalid"

        level, high_probability = predict(
            model_bundle["model"],
            model_bundle["features"],
            values,
            model_bundle.get("high_threshold"),
        )
        result_entry = publish_result(
            keys[WRITE_KEY], level, high_probability, source_entry
        )
        result = {
            "created_at": pd.Timestamp.now(tz="UTC"),
            "entry_id": result_entry,
            "risk_level": level,
            "risk_label": model_bundle["labels"][level],
            "high_probability": high_probability,
            "source_entry": source_key,
        }
        state["last_processed_entry"] = source_key
        state["last_result"] = result
        return result, "published"


def build_history_table(sensors, risks):
    sensor_table = sensors.rename(columns={
        "created_at": "date_mesure",
        "entry_id": "id_mesure",
        "temperature": "temperature",
        "humidity": "humidite",
        "co2": "co2",
        "air_quality": "qualite_air",
    }).copy()
    sensor_table["source_key"] = sensor_table["id_mesure"].map(entry_key)

    if risks.empty:
        sensor_table["risk_label"] = None
        sensor_table["high_probability"] = None
        sensor_table["ai_created_at"] = None
        sensor_table["ai_entry_id"] = None
        history = sensor_table
    else:
        ai_table = risks.copy()
        ai_table["source_key"] = ai_table["source_entry"].map(
            lambda value: entry_key(value) if value else ""
        )
        ai_table = ai_table[ai_table["source_key"] != ""]
        ai_table = ai_table.sort_values("entry_id").drop_duplicates(
            "source_key", keep="last"
        )
        ai_table = ai_table.rename(columns={
            "created_at": "ai_created_at",
            "entry_id": "ai_entry_id",
        })
        history = sensor_table.merge(
            ai_table[[
                "source_key", "risk_label", "high_probability",
                "ai_created_at", "ai_entry_id",
            ]],
            on="source_key",
            how="left",
        )

    history = history.sort_values(
        "date_mesure", ascending=False
    ).reset_index(drop=True)
    history["date_mesure"] = history["date_mesure"].dt.strftime(
        "%d/%m/%Y %H:%M:%S"
    )
    history["ai_created_at"] = pd.to_datetime(
        history["ai_created_at"], utc=True, errors="coerce"
    ).dt.strftime("%d/%m/%Y %H:%M:%S")
    history["high_probability"] = history["high_probability"].map(
        lambda value: f"{value:.0%}" if pd.notna(value) else "—"
    )
    history = history.rename(columns={
        "date_mesure": "Date mesure (UTC)",
        "id_mesure": "ID mesure",
        "temperature": "Température (°C)",
        "humidite": "Humidité (%)",
        "co2": "CO₂ (ppm)",
        "qualite_air": "Qualité de l'air",
        "risk_label": "Risque IA",
        "high_probability": "P(Élevé)",
        "ai_created_at": "Date résultat IA (UTC)",
        "ai_entry_id": "ID résultat IA",
    })
    return history[[
        "Date mesure (UTC)", "ID mesure", "Température (°C)", "Humidité (%)",
        "CO₂ (ppm)", "Qualité de l'air", "Risque IA", "P(Élevé)",
        "Date résultat IA (UTC)", "ID résultat IA",
    ]]


def render_dashboard(keys, history_limit, model_bundle, state, page):
    try:
        sensor_feeds = fetch_feeds(
            keys["TS_CHANNEL_ID"], keys.get("TS_READ_KEY", ""),
            history_limit, "capteurs",
        )
        sensors = sensor_history(sensor_feeds)
    except ThingSpeakError as exc:
        st.error(str(exc))
        return

    latest_sensor = sensors.iloc[-1]
    now = pd.Timestamp.now(tz="UTC")
    sensor_age = sensor_age_seconds(latest_sensor["created_at"], now)
    sensor_is_stale = is_sensor_stale(latest_sensor["created_at"], now)

    st.subheader(
        "Dernière mesure reçue"
        if sensor_is_stale
        else "Dernières valeurs des capteurs"
    )
    if sensor_is_stale:
        age_minutes, age_seconds = divmod(int(sensor_age), 60)
        st.error(
            "ESP32 hors ligne : aucune nouvelle mesure depuis "
            f"{age_minutes} min {age_seconds} s. "
            f"Seuil de détection : {SENSOR_STALE_AFTER_SECONDS} s. "
            "Les données affichées sont anciennes; aucune nouvelle prédiction "
            "ni alerte de risque ne sera générée."
        )

    sensor_columns = st.columns(4)
    for column, sensor in zip(sensor_columns, SENSOR_FIELDS):
        label, unit = SENSOR_LABELS[sensor]
        value = f"{latest_sensor[sensor]:.1f} {unit}".strip()
        column.metric(label, value)
    st.caption(
        f"Mesure #{latest_sensor['entry_id']} · "
        f"{latest_sensor['created_at'].strftime('%d/%m/%Y %H:%M:%S UTC')}"
    )

    st.subheader("Historique des capteurs")
    chart_columns = st.columns(2)
    sensor_names = list(SENSOR_FIELDS)
    for column, name in zip(chart_columns * 2, sensor_names):
        with column:
            st.caption(SENSOR_LABELS[name][0])
            chart_data = sensors.set_index("created_at")[[name]]
            st.line_chart(chart_data, height=220)

    try:
        ai_feeds = fetch_feeds(
            keys["TS_AI_CHANNEL_ID"], keys["TS_AI_READ_KEY"],
            history_limit, "résultats IA",
        )
        risks = risk_history(ai_feeds)
    except ThingSpeakError as exc:
        st.error(str(exc))
        return

    if sensor_is_stale:
        new_result = None
        processing_status = "stale"
    else:
        try:
            new_result, processing_status = process_latest_sensor(
                latest_sensor, risks, keys, model_bundle, state
            )
        except ThingSpeakError as exc:
            st.error(str(exc))
            new_result = None
            processing_status = "publish-failed"

    if new_result is not None:
        already_present = (
            not risks.empty
            and risks["source_entry"].map(entry_key).eq(
                entry_key(new_result["source_entry"])
            ).any()
        )
        if not already_present:
            risks = pd.concat([risks, pd.DataFrame([new_result])], ignore_index=True)
            risks = risks.sort_values("entry_id").reset_index(drop=True)

    if (
        processing_status == "published"
        and new_result is not None
        and new_result["risk_level"] == 2
    ):
        try:
            send_email_alert(
                keys,
                {name: float(latest_sensor[name]) for name in SENSOR_FIELDS},
                new_result["high_probability"],
                new_result["created_at"].strftime("%d/%m/%Y %H:%M:%S UTC"),
            )
        except EmailJSAlertError as exc:
            st.error(f"Risque élevé détecté, mais l'alerte email a échoué : {exc}")
        else:
            st.success("Alerte de risque élevé envoyée par email.")

    if processing_status == "invalid":
        st.warning(
            "La dernière mesure est hors limites; elle n'a pas été analysée "
            "et aucune prédiction n'a été publiée."
        )

    if page == "Historique":
        st.subheader("Historique des mesures et résultats IA")
        history = build_history_table(sensors, risks)
        st.dataframe(history, width="stretch", hide_index=True)
        st.caption(
            f"{len(history)} mesures affichées · "
            "Les résultats IA sont associés à leur identifiant source."
        )
        if risks.empty:
            st.info("Aucune prédiction n'a encore été publiée sur le canal 2.")
        return

    if risks.empty:
        st.warning("Aucun résultat IA n'est encore disponible.")
        return

    latest_risk = new_result if new_result is not None else risks.iloc[-1]
    level = int(latest_risk["risk_level"])
    label = latest_risk["risk_label"]
    probability = latest_risk["high_probability"]
    probability_text = (
        f"{probability:.0%}" if not pd.isna(probability) else "indisponible"
    )
    color_class = ("low", "moderate", "high")[level]
    st.subheader(
        "Dernier niveau de risque enregistré (mesure périmée)"
        if sensor_is_stale
        else "Niveau de risque IA"
    )
    st.markdown(
        f"<div class='risk-card {color_class}'>"
        f"<span>RISQUE RESPIRATOIRE</span><strong>{label}</strong>"
        f"<span>Probabilité « Élevé » : {probability_text}</span></div>",
        unsafe_allow_html=True,
    )

    if sensor_is_stale:
        st.warning(
            "Ce niveau est basé sur la dernière analyse enregistrée; "
            "il ne décrit pas l'état actuel des capteurs."
        )
    elif level == 2:
        st.error("🚨 ALERTE : le modèle IA signale un risque élevé.")
    elif level == 1:
        st.warning("Risque modéré : surveillez l’évolution des mesures.")
    else:
        st.success("Aucun risque élevé détecté par le modèle IA.")

    if processing_status == "published":
        st.caption("Nouvelle mesure analysée et résultat publié dans le canal IA.")

    source_entry = latest_risk["source_entry"]
    if source_entry and entry_key(source_entry) == entry_key(latest_sensor["entry_id"]):
        st.caption("Le résultat IA correspond à la dernière mesure capteur.")
    elif source_entry:
        st.warning(
            f"Le dernier résultat IA concerne la mesure #{source_entry}; "
            f"la mesure capteur la plus récente est #{latest_sensor['entry_id']}."
        )
    else:
        st.caption(
            f"Dernière analyse IA : "
            f"{latest_risk['created_at'].strftime('%d/%m/%Y %H:%M:%S UTC')}"
        )

    st.subheader("Historique du risque IA")
    st.caption("Niveau : 0 = Faible, 1 = Modéré, 2 = Élevé.")
    risk_chart = risks.set_index("created_at")[["risk_level", "high_probability"]]
    st.line_chart(risk_chart, height=260)


st.set_page_config(page_title="Air & Risque IA", page_icon="🌿", layout="wide")
st.markdown(
    """
    <style>
    .risk-card {
        border-radius: 12px;
        padding: 18px 22px;
        margin: 4px 0 14px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        color: #111827;
    }
    .risk-card strong { font-size: 1.8rem; }
    .risk-card.low { background: #dcfce7; border: 1px solid #22c55e; }
    .risk-card.moderate { background: #fef3c7; border: 1px solid #f59e0b; }
    .risk-card.high { background: #fee2e2; border: 1px solid #ef4444; }
    </style>
    """,
    unsafe_allow_html=True,
)

keys = load_keys(KEYS_FILE)
if not require_dashboard_login(keys):
    st.stop()

st.title("🌿 Surveillance de la qualité de l'air")
st.caption("Lecture des capteurs · Prédiction IA · Publication du résultat")
page = st.sidebar.radio("Navigation", ["Vue en direct", "Historique"])

missing_keys = [
    name for name in REQUIRED_KEYS + (WRITE_KEY,) if not keys.get(name)
]
if missing_keys:
    st.error(
        "Configuration manquante dans keys.txt ou les variables d'environnement : "
        + ", ".join(missing_keys)
    )
    st.stop()
if not MODEL_PATH.is_file():
    st.error(f"Modèle IA introuvable : {MODEL_PATH}")
    st.stop()
model_bundle = joblib.load(MODEL_PATH)
state = processing_state()

controls = st.columns(2)
refresh_seconds = controls[0].selectbox(
    "Rafraîchissement automatique",
    options=[15, 30, 60, 120],
    index=1,
    format_func=lambda seconds: f"Toutes les {seconds} secondes",
)
history_limit = controls[1].selectbox(
    "Points d'historique",
    options=[30, 60, 100],
    index=2,
)


@st.fragment(run_every=refresh_seconds)
def live_dashboard():
    render_dashboard(keys, history_limit, model_bundle, state, page)


live_dashboard()
