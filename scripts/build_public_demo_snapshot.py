"""Export a privacy-safe, reproducible snapshot for the public interactive demo.

Run locally after training. Never upload the source CSV, model bundle, or .env to
Streamlit Community Cloud; the hosted app needs only the generated JSON.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from apps.dashboard.simulation import simulate_threshold
from lossguard.costs import action_for_probability
from lossguard.explanations import safe_risk_drivers, template_explanation
from lossguard.features import MODEL_FEATURES
from lossguard.model_artifact import sha256_file, validate_bundle, verify_checksum
from ml.data import load_training_data
from ml.train import policy_metrics

ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = [round(step / 100, 2) for step in range(5, 96)]
PAYMENT_CATEGORIES = {
    "entertainment": "Entertainment",
    "food_dining": "Food and dining",
    "gas_transport": "Fuel and transport",
    "grocery_net": "Online groceries",
    "grocery_pos": "In-store groceries",
    "misc_net": "Other online purchases",
    "misc_pos": "Other in-store purchases",
    "shopping_net": "Online shopping",
    "shopping_pos": "In-store shopping",
}


def check_close(actual: float, expected: float, label: str, *, tolerance: float) -> None:
    if not np.isclose(actual, expected, rtol=0, atol=tolerance):
        raise ValueError(
            f"{label} differs from tracked model metadata "
            f"(computed {actual:.8f}, tracked {expected:.8f}); rebuild the model first"
        )


def sanitized_example(frame, probabilities, bundle) -> dict:
    # Select a genuine held-out fraud event, but publish no IDs, location, or event time.
    candidates = np.flatnonzero(
        (frame["is_fraud"].to_numpy() == 1)
        & (probabilities >= 0.2)
        & (probabilities <= 0.9)
    )
    if len(candidates) == 0:
        raise ValueError("No suitable held-out example for the public demo")
    import shap

    explainer = shap.TreeExplainer(bundle["model"])
    ranked_candidates = candidates[np.argsort(np.abs(probabilities[candidates] - 0.55))]
    selected = None
    for candidate in ranked_candidates[:40]:
        index = int(candidate)
        row = frame.iloc[index]
        snapshot = {feature: row[feature] for feature in MODEL_FEATURES}
        transformed = bundle["preprocessor"].transform(frame.iloc[[index]][MODEL_FEATURES])
        values = explainer.shap_values(transformed)
        if isinstance(values, list):
            values = values[-1]
        values = np.asarray(values)[0]
        strongest = np.argsort(np.abs(values))[-10:][::-1]
        contributions = [
            {
                "feature": bundle["feature_names"][int(position)],
                "contribution": float(values[position]),
            }
            for position in strongest
        ]
        drivers = []
        seen_labels = set()
        for driver in safe_risk_drivers(contributions, snapshot, limit=10):
            if driver["label"] not in seen_labels:
                drivers.append(driver)
                seen_labels.add(driver["label"])
            if len(drivers) == 3:
                break
        if selected is None or len(drivers) > len(selected[1]):
            selected = (index, drivers)
        if len(drivers) >= 2:
            break
    assert selected is not None
    index, drivers = selected
    row = frame.iloc[index]
    thresholds = bundle["category_thresholds"].get(
        row["merchant_category"], bundle["global_thresholds"]
    )
    decision = action_for_probability(
        float(probabilities[index]), float(thresholds["verify"]), float(thresholds["decline"])
    )
    return {
        "amount_usd": round(float(row["amount"]), 2),
        "merchant_category": {
            "shopping_net": "online shopping",
            "shopping_pos": "in-store shopping",
        }.get(str(row["merchant_category"]), str(row["merchant_category"]).replace("_", " ")),
        "risk_probability": round(float(probabilities[index]), 6),
        "decision": decision,
        "explanation": template_explanation(decision, drivers),
        "drivers": [
            {"label": driver["label"], "effect": driver["effect"]} for driver in drivers
        ],
        "note": "A synthetic held-out transaction; identifiers and location are omitted.",
    }


def sample_payments(frame, probabilities, bundle) -> list[dict]:
    """Choose four examples of each action and export them in historical order."""
    thresholds = bundle["category_thresholds"]
    defaults = bundle["global_thresholds"]
    selected = []
    counts = dict.fromkeys(("approve", "verify", "decline"), 0)
    for row, risk in zip(frame.itertuples(index=False), probabilities, strict=True):
        category = row.merchant_category
        policy = thresholds.get(category, defaults)
        decision = action_for_probability(float(risk), policy["verify"], policy["decline"])
        if counts[decision] == 4:
            continue
        counts[decision] += 1
        selected.append({
            "amount_usd": round(float(row.amount), 2),
            "merchant_category": PAYMENT_CATEGORIES.get(
                category, category.replace("_", " ").capitalize()
            ),
            "risk_probability": float(risk),
            "verify_threshold": float(policy["verify"]),
            "decline_threshold": float(policy["decline"]),
            "decision": decision,
        })
        if len(selected) == 12:
            break
    if any(count == 0 for count in counts.values()):
        raise ValueError("The sample needs a payment for each of the three decisions")
    return selected


def build_snapshot(root: Path) -> dict:
    from lossguard.config import get_settings

    metadata = json.loads((root / "models/model_metadata.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "config/dataset_manifest.json").read_text(encoding="utf-8"))
    dataset_path = root / "dataset/fraudTest.csv"
    bundle_path = root / "models/fraud_model.joblib"
    if sha256_file(dataset_path) != manifest["fraudTest.csv"]["sha256"]:
        raise ValueError("Test dataset checksum does not match the committed manifest")
    if verify_checksum(bundle_path) != metadata["artifact"]["sha256"]:
        raise ValueError("Model bundle checksum does not match the committed metadata")
    # joblib is a pickle format. Load only this checksum-verified, trusted local artifact.
    bundle = validate_bundle(joblib.load(bundle_path))
    if bundle["model_version"] != metadata["model_version"]:
        raise ValueError("Model version does not match committed metadata")

    frame = load_training_data(str(dataset_path), max_rows=None, salt=get_settings().pii_hash_salt)
    expected_window = metadata["windows"]["final_test"]
    if (
        len(frame) != expected_window["rows"]
        or int(frame["is_fraud"].sum()) != expected_window["fraud_rows"]
    ):
        raise ValueError("Final-test row or label count does not match metadata")
    matrix = bundle["preprocessor"].transform(frame[MODEL_FEATURES])
    probabilities = bundle["calibrator"].predict(bundle["model"].predict_proba(matrix)[:, 1])
    reported = metadata["final_test"]
    check_close(
        roc_auc_score(frame["is_fraud"], probabilities),
        reported["roc_auc"],
        "ROC AUC",
        tolerance=1e-6,
    )
    check_close(
        average_precision_score(frame["is_fraud"], probabilities),
        reported["average_precision"], "average precision", tolerance=1e-6,
    )
    measured = policy_metrics(
        frame, probabilities, bundle["global_thresholds"], bundle["category_thresholds"]
    )
    check_close(measured["policy_cost"], reported["policy_cost"], "policy cost", tolerance=0.01)
    check_close(
        measured["approve_all_baseline_cost"], reported["approve_all_baseline_cost"],
        "approve-all baseline", tolerance=0.01,
    )

    scenario_frame = frame[["amount", "order_margin_pct", "customer_ltv_band"]].copy()
    scenario_frame["fraud_probability"] = probabilities
    scenario_frame["fraud_label"] = frame["is_fraud"].astype(bool)
    scenarios = []
    for threshold in THRESHOLDS:
        result = simulate_threshold(scenario_frame, threshold)
        scenarios.append({"decline_threshold": threshold, **result})
    return {
        "schema_version": 1,
        "source": {
            "model_version": metadata["model_version"],
            "model_sha256": metadata["artifact"]["sha256"],
            "dataset_sha256": manifest["fraudTest.csv"]["sha256"],
            "dataset_name": "Synthetic Sparkov fraudTest.csv",
            "event_time_start": expected_window["event_time_start"],
            "event_time_end": expected_window["event_time_end"],
            "rows": expected_window["rows"],
            "fraud_rows": expected_window["fraud_rows"],
        },
        "headline": {
            "roc_auc": reported["roc_auc"],
            "average_precision": reported["average_precision"],
            "policy_cost": measured["policy_cost"],
            "approve_all_baseline_cost": measured["approve_all_baseline_cost"],
            "estimated_savings": measured["estimated_savings_vs_approve_all"],
            "fraud_intervention_rate": measured["fraud_intervention_rate"],
            "false_intervention_rate": measured["false_intervention_rate"],
        },
        "scenario_note": (
            "Illustrative single-threshold policy on the full held-out set. The verify threshold "
            "is 55% of the decline threshold; this is not the category-specific headline policy."
        ),
        "scenarios": scenarios,
        "example": sanitized_example(frame, probabilities, bundle),
        "payments": sample_payments(frame, probabilities, bundle),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=ROOT / "demo/data/snapshot.json"
    )
    args = parser.parse_args()
    snapshot = build_snapshot(ROOT)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Verified {snapshot['source']['rows']:,} test rows; wrote {args.output}")


if __name__ == "__main__":
    main()
