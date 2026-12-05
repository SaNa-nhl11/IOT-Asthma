"""
Phase 2 - Dataset synthétique + entraînement du modèle de risque d'asthme.
Sorties : data/dataset.csv, models/risk_model.joblib, figures/*.png
"""
import os
import numpy as np
import pandas as pd
import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sklearn.model_selection import train_test_split, cross_val_score
from sklearn.ensemble import RandomForestClassifier
from sklearn.tree import DecisionTreeClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (classification_report, confusion_matrix,
                             ConfusionMatrixDisplay, f1_score, recall_score)

SEED = 42
rng = np.random.default_rng(SEED)
FEATURES = ["temperature", "humidity", "co2", "air_quality"]
LABELS = ["Faible", "Modéré", "Élevé"]
HIGH_THRESHOLD = 0.3
for d in ("data", "models", "figures"):
    os.makedirs(d, exist_ok=True)

# ---------------------------------------------------------------
# 1. GÉNÉRATION DU DATASET (scénarios réalistes)
# ---------------------------------------------------------------
def gen(n, t, h, c, a):
    """t, h, c, a = (moyenne, écart-type) de chaque variable."""
    return pd.DataFrame({
        "temperature": rng.normal(*t, n),
        "humidity":    rng.normal(*h, n),
        "co2":         rng.normal(*c, n),
        "air_quality": rng.normal(*a, n),
    })

parts = [
    gen(1500, (22, 2),  (45, 7),  (550, 120),  (40, 20)),    # normal
    gen(800,  (24, 2),  (50, 8),  (1300, 300), (90, 35)),    # pièce confinée
    gen(700,  (23, 2),  (72, 6),  (700, 200),  (70, 30)),    # humidité élevée
    gen(700,  (22, 3),  (45, 10), (800, 250),  (190, 50)),   # pic de pollution
    gen(500,  (12, 4),  (25, 6),  (500, 150),  (50, 25)),    # froid et sec
    gen(500,  (32, 3),  (55, 10), (900, 250),  (110, 40)),   # chaleur
    gen(800,  (22, 6),  (50, 18), (1000, 500), (110, 70)),   # mixte / aléatoire
]
df = pd.concat(parts, ignore_index=True)

# bornes physiques des capteurs (identiques au code ESP32)
df["temperature"] = df["temperature"].clip(-10, 50)
df["humidity"]    = df["humidity"].clip(5, 100)
df["co2"]         = df["co2"].clip(400, 2000)
df["air_quality"] = df["air_quality"].clip(0, 300)

# ---------------------------------------------------------------
# 2. ÉTIQUETAGE : score de risque inspiré des seuils cliniques
# ---------------------------------------------------------------
def risk_score(r):
    s = 0
    s += 1 if r.co2 > 1000 else 0
    s += 1 if r.co2 > 1500 else 0
    s += 1 if r.humidity > 60 else 0
    s += 1 if r.humidity > 70 else 0
    s += 1 if r.humidity < 30 else 0
    s += 1 if r.humidity < 20 else 0
    s += 1 if r.air_quality > 100 else 0
    s += 1 if r.air_quality > 150 else 0
    s += 1 if (r.temperature < 15 or r.temperature > 30) else 0
    s += 1 if (r.temperature < 10 or r.temperature > 35) else 0
    return s

score = df.apply(risk_score, axis=1)
df["risk"] = np.select([score <= 1, score <= 3], [0, 1], default=2)

# Bruit de mesure : le modèle voit des capteurs imparfaits,
# alors que l'étiquette est calculée sur les valeurs "vraies".
df["temperature"] += rng.normal(0, 0.5, len(df))
df["humidity"]    += rng.normal(0, 2.0, len(df))
df["co2"]         += rng.normal(0, 40,  len(df))
df["air_quality"] += rng.normal(0, 8,   len(df))
# Bruit d'étiquette : 3 % d'avis "experts" divergents
flip = rng.random(len(df)) < 0.03
df.loc[flip, "risk"] = np.clip(df.loc[flip, "risk"] + rng.choice([-1, 1], flip.sum()), 0, 2)
df = df.sample(frac=1, random_state=SEED).reset_index(drop=True)
df.round(1).to_csv("data/dataset.csv", index=False)

print("=== Dataset ===")
print(f"{len(df)} lignes")
print(df["risk"].map(dict(enumerate(LABELS))).value_counts(), "\n")

# ---------------------------------------------------------------
# 3. ENTRAÎNEMENT ET COMPARAISON DE MODÈLES
# ---------------------------------------------------------------
X, y = df[FEATURES], df["risk"]
X_tr, X_te, y_tr, y_te = train_test_split(
    X, y, test_size=0.2, stratify=y, random_state=SEED)

models = {
    "Random Forest": RandomForestClassifier(
        n_estimators=200, max_depth=12, class_weight="balanced",
        random_state=SEED),
    "Decision Tree": DecisionTreeClassifier(
        max_depth=8, class_weight="balanced", random_state=SEED),
    "Logistic Regression": make_pipeline(
        StandardScaler(), LogisticRegression(max_iter=1000, class_weight="balanced")),
    "KNN": make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=7)),
}

def predict_with_high_threshold(model, features):
    probabilities = model.predict_proba(features)
    predictions = model.predict(features)
    high_class_index = list(model.classes_).index(2)
    predictions[probabilities[:, high_class_index] >= HIGH_THRESHOLD] = 2
    return predictions

rows = []
for name, m in models.items():
    cv = cross_val_score(m, X_tr, y_tr, cv=5, scoring="f1_macro").mean()
    m.fit(X_tr, y_tr)
    p = m.predict(X_te)
    rows.append({
        "Modèle": name,
        "Accuracy": (p == y_te).mean(),
        "F1 macro": f1_score(y_te, p, average="macro"),
        "Rappel 'Élevé'": recall_score(y_te, p, labels=[2], average=None)[0],
        "F1 CV (5 plis)": cv,
    })
res = pd.DataFrame(rows).set_index("Modèle").round(3)
print("=== Comparaison des modèles ===")
print(res, "\n")
res.to_csv("data/model_comparison.csv")

# ---------------------------------------------------------------
# 4. ÉVALUATION DÉTAILLÉE DU MODÈLE RETENU (Random Forest)
# ---------------------------------------------------------------
best = models["Random Forest"]
pred = predict_with_high_threshold(best, X_te)
print("=== Rapport de classification (Random Forest) ===")
print(f"Seuil de probabilité pour « Élevé » : {HIGH_THRESHOLD}")
print(classification_report(y_te, pred, target_names=LABELS, digits=3))

cm = confusion_matrix(y_te, pred)
ConfusionMatrixDisplay(cm, display_labels=LABELS).plot(cmap="Blues")
plt.title("Matrice de confusion - Random Forest")
plt.tight_layout(); plt.savefig("figures/confusion_matrix.png", dpi=150); plt.close()

imp = pd.Series(best.feature_importances_, index=FEATURES).sort_values()
imp.plot(kind="barh", color="teal")
plt.title("Importance des variables"); plt.tight_layout()
plt.savefig("figures/feature_importance.png", dpi=150); plt.close()
print("Importance des variables:\n", imp.sort_values(ascending=False).round(3), "\n")

# ---------------------------------------------------------------
# 5. EXPORT
# ---------------------------------------------------------------
joblib.dump({"model": best, "features": FEATURES, "labels": LABELS,
             "high_threshold": HIGH_THRESHOLD},
            "models/risk_model.joblib")
print("Modèle sauvegardé : models/risk_model.joblib")

# Test rapide sur 3 scénarios
tests = pd.DataFrame([
    [22, 45, 500, 30],     # normal
    [24, 55, 1200, 120],   # confiné
    [23, 78, 1600, 180],   # très risqué
], columns=FEATURES)
for row, p in zip(tests.values, predict_with_high_threshold(best, tests)):
    print(f"  {row} -> {LABELS[p]}")