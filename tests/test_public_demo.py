from __future__ import annotations

import json
from pathlib import Path

import pytest

SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "demo/data/snapshot.json"
APP_PATH = SNAPSHOT_PATH.parents[1] / "streamlit_app.py"


def test_public_snapshot_is_complete_and_costs_reconcile():
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert data["source"]["rows"] == 555_719
    assert data["source"]["fraud_rows"] == 2_145
    assert len(data["scenarios"]) == 91
    assert [point["decline_threshold"] for point in data["scenarios"]] == [
        round(step / 100, 2) for step in range(5, 96)
    ]
    assert data["headline"]["estimated_savings"] == pytest.approx(
        data["headline"]["approve_all_baseline_cost"] - data["headline"]["policy_cost"]
    )
    for scenario in data["scenarios"]:
        assert sum(
            scenario[key] for key in ("approve_count", "verify_count", "decline_count")
        ) == data["source"]["rows"]
        assert scenario["total_cost"] == pytest.approx(
            scenario["fraud_missed_cost"] + scenario["friction_cost"]
        )


def test_public_snapshot_has_no_identifiers_or_credentials():
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    example = data["example"]
    assert set(example) == {
        "amount_usd", "merchant_category", "risk_probability", "decision",
        "explanation", "drivers", "note",
    }
    text = SNAPSHOT_PATH.read_text(encoding="utf-8").lower()
    for forbidden in (
        "cc_num", "card_number", "first_name", "last_name", "street", "transaction_id",
        "api_key", "password", "webhook_url", "pii_hash_salt",
    ):
        assert forbidden not in text


def test_slider_updates_cost_without_external_services():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    assert not at.exception
    assert at.subheader[0].value == "Sample payments"
    assert at.slider[0].label == "When should we block a payment?"
    assert [metric.value for metric in at.metric] == ["$136,490", "$106,504", "$242,994"]
    at.slider[0].set_value(80).run()
    assert not at.exception
    assert [metric.value for metric in at.metric] == ["$169,483", "$54,229", "$223,712"]
    assert "fraud losses rose by" in at.info[-1].value
    assert r"total estimated cost fell by \$19,282" in at.info[-1].value
    at.slider[0].set_value(45).run()
    assert not at.exception
    assert "compare costs with this starting setting" in at.info[-1].value


def test_sample_payments_match_policy_and_replay_controls():
    from streamlit.testing.v1 import AppTest

    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))["payments"]
    assert len(data) == 12
    for payment in data:
        assert set(payment) == {
            "amount_usd", "merchant_category", "risk_probability",
            "verify_threshold", "decline_threshold", "decision",
        }
        risk = payment["risk_probability"]
        if risk >= payment["decline_threshold"]:
            assert payment["decision"] == "decline"
        elif risk >= payment["verify_threshold"]:
            assert payment["decision"] == "verify"
        else:
            assert payment["decision"] == "approve"

    at = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    assert not at.exception
    assert len(at.dataframe[0].value) == 12
    at.session_state["payment_filter"] = "Block"
    at.run()
    assert set(at.dataframe[0].value["Recommendation"]) == {"Block"}
    at.button[0].click().run()
    assert not at.exception
    assert len(at.dataframe[0].value) == 1
    at.session_state["replay_next"] = 0.0
    at.run()
    assert len(at.dataframe[0].value) == 2
    at.button[0].click().run()
    assert at.button[0].label == "Resume"
    assert len(at.dataframe[0].value) == 2
    at.button[1].click().run()
    assert not at.exception
    assert len(at.dataframe[0].value) == 12
