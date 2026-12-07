"""Read-only, self-contained LossGuard walkthrough for non-technical visitors."""

from __future__ import annotations

import json
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

SNAPSHOT_PATH = Path(__file__).resolve().parent / "data/snapshot.json"
REPO_URL = "https://github.com/Sarthak2661/Lossguard"
MODEL_CARD_URL = f"{REPO_URL}/blob/main/docs/model-card.md"
ASSUMPTIONS_URL = f"{REPO_URL}/blob/main/docs/business-assumptions.md"
START_THRESHOLD = 45
MIN_THRESHOLD = 5
REPLAY_INTERVAL = 1.0
DECISIONS = {"approve": "Approve", "verify": "Ask for a check", "decline": "Block"}
DECISION_COLORS = {"approve": "green", "verify": "orange", "decline": "red"}

st.set_page_config(
    page_title="LossGuard | Payment explorer",
    page_icon=":material/shield:",
    layout="wide",
)


@st.cache_data(show_spinner=False, max_entries=2)
def load_snapshot(modified_at_ns: int) -> dict:
    # The timestamp is a cache key so a locally regenerated snapshot is picked up.
    del modified_at_ns
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or len(data.get("scenarios", [])) != 91:
        raise ValueError("The demo snapshot is missing or incompatible")
    return data


def money(value: float) -> str:
    return f"${value:,.0f}"


def markdown_money(value: float) -> str:
    # Streamlit treats unescaped dollar signs in Markdown as math delimiters.
    return rf"\${value:,.0f}"


def describe_change(current: float, starting: float) -> str:
    difference = round(current - starting)
    if difference == 0:
        return "stayed about the same"
    direction = "rose" if difference > 0 else "fell"
    return f"{direction} by {markdown_money(abs(difference))}"


def show_payment(payment: dict) -> None:
    decision = payment["decision"]
    risk = payment["risk_probability"]
    verify = payment["verify_threshold"]
    decline = payment["decline_threshold"]
    reason = {
        "approve": f"The estimated risk was below the {verify:.1%} cutoff for an extra check.",
        "verify": f"The estimated risk reached the {verify:.1%} cutoff for an extra check.",
        "decline": f"The estimated risk reached the {decline:.1%} cutoff for blocking.",
    }[decision]
    with st.container(border=True):
        st.badge(DECISIONS[decision], color=DECISION_COLORS[decision])
        st.subheader(rf"\${payment['amount_usd']:,.2f}", anchor=False)
        st.caption(f"{payment['merchant_category']} · Estimated fraud risk {risk:.1%}")
        st.write(reason)
        st.caption("Model recommendation for a synthetic sample payment.")


def payment_explorer(payments: list[dict]) -> None:
    state = st.session_state
    state.setdefault("replay_status", "browse")
    state.setdefault("replay_count", 0)
    state.setdefault("replay_next", 0.0)
    state.setdefault("replay_round", 0)

    @st.fragment(run_every=REPLAY_INTERVAL if state.replay_status == "playing" else None)
    def render() -> None:
        if state.replay_status == "playing" and time.monotonic() >= state.replay_next:
            state.replay_count = min(state.replay_count + 1, len(payments))
            state.replay_next = time.monotonic() + REPLAY_INTERVAL
            if state.replay_count == len(payments):
                state.replay_status = "finished"
                st.rerun()

        st.subheader("Sample payments")
        with st.container(horizontal=True):
            if state.replay_status == "playing":
                if st.button("Pause", icon=":material/pause:", type="primary"):
                    state.replay_status = "paused"
                    st.rerun()
            else:
                label = {
                    "browse": "Watch replay", "paused": "Resume", "finished": "Play again"
                }[state.replay_status]
                if st.button(label, icon=":material/play_arrow:", type="primary"):
                    if state.replay_status != "paused":
                        state.replay_count = 1
                        state.replay_round += 1
                        state.payment_filter = "All"
                    state.replay_status = "playing"
                    state.replay_next = time.monotonic() + REPLAY_INTERVAL
                    st.rerun()
            if state.replay_status != "browse" and st.button(
                "Show all samples", icon=":material/list:"
            ):
                state.replay_status = "browse"
                st.rerun()

        visible_count = len(payments) if state.replay_status == "browse" else state.replay_count
        if state.replay_status != "browse":
            status = {"playing": "Playing", "paused": "Paused", "finished": "Complete"}
            st.progress(
                visible_count / len(payments),
                text=f"{status[state.replay_status]} · {visible_count} of {len(payments)} payments",
            )

        choice = st.pills(
            "Filter by recommendation",
            ["All", *DECISIONS.values()],
            default="All" if "payment_filter" not in state else None,
            key="payment_filter",
        )
        shown = [
            (number, payment)
            for number, payment in enumerate(payments[:visible_count], start=1)
            if choice in (None, "All", DECISIONS[payment["decision"]])
        ]
        if not shown:
            st.caption("No matching payments yet. Choose All or show all samples.")
            return

        table, details = st.columns([2, 1])
        with table:
            st.caption("Select a row to see why it received that recommendation.")
            rows = pd.DataFrame([
                {
                    "Sample": f"{number:02d}",
                    "Purchase": payment["merchant_category"],
                    "Amount": payment["amount_usd"],
                    "Recommendation": DECISIONS[payment["decision"]],
                }
                for number, payment in shown
            ])
            event = st.dataframe(
                rows,
                column_config={"Amount": st.column_config.NumberColumn(format="dollar")},
                height=300,
                hide_index=True,
                key=f"payment_table_{state.replay_round}_{choice}",
                on_select="rerun",
                selection_mode="single-row",
            )
        selection = event.selection.rows
        index = selection[0] if selection and selection[0] < len(shown) else len(shown) - 1
        with details:
            st.caption(f"Sample {shown[index][0]:02d}")
            show_payment(shown[index][1])

    render()


@st.fragment
def threshold_playground(data: dict) -> None:
    st.subheader("What happens when you block more payments?")
    st.write(
        "Move left to **block sooner** or right to **block only at higher risk**. "
        f"The slider applies one rule to all {data['source']['rows']:,} simulated payments."
    )
    threshold = st.slider(
        "When should we block a payment?",
        min_value=MIN_THRESHOLD,
        max_value=95,
        value=START_THRESHOLD,
        step=1,
        format="%d%%",
        key="demo_decline_threshold",
    )
    scenario = data["scenarios"][threshold - MIN_THRESHOLD]
    starting = data["scenarios"][START_THRESHOLD - MIN_THRESHOLD]
    fraud, checks, total = st.columns(3)
    fraud.metric("Fraud losses", money(scenario["fraud_missed_cost"]), border=True)
    checks.metric(
        "Cost of extra checks and wrongly blocked payments",
        money(scenario["friction_cost"]),
        border=True,
    )
    total.metric("Total estimated cost", money(scenario["total_cost"]), border=True)
    if threshold == START_THRESHOLD:
        st.info("Move the slider to compare costs with this starting setting.")
    else:
        fraud_change = describe_change(scenario["fraud_missed_cost"], starting["fraud_missed_cost"])
        checks_change = describe_change(scenario["friction_cost"], starting["friction_cost"])
        total_change = describe_change(scenario["total_cost"], starting["total_cost"])
        st.info(
            f"Compared with the {START_THRESHOLD}% starting setting, fraud losses {fraud_change}, "
            f"the cost of extra checks and blocked good payments {checks_change}, "
            f"and total estimated cost {total_change}."
        )

    with st.expander("See the cost chart and payment counts"):
        show_cost_chart(data, scenario, threshold)


def show_cost_chart(data: dict, scenario: dict, threshold: int) -> None:
    st.caption(
        f"Payments are checked from {scenario['verify_threshold']:.1%} estimated risk "
        f"up to the {threshold}% cutoff. At or above the cutoff, payments are blocked."
    )
    st.caption(
        f"Across {data['source']['rows']:,} historical transactions: "
        f"{scenario['approve_count']:,} approved · {scenario['verify_count']:,} verified · "
        f"{scenario['decline_count']:,} declined · "
        f"{scenario['false_declines']:,} legitimate payments falsely declined."
    )

    curve = pd.DataFrame(data["scenarios"])
    curve["decline_threshold_percent"] = curve["decline_threshold"] * 100
    chart = (
        alt.Chart(curve)
        .mark_line(color="#42a5f5", strokeWidth=3)
        .encode(
            x=alt.X(
                "decline_threshold_percent:Q",
                title="Decline threshold (%)",
                scale=alt.Scale(domain=[5, 95]),
            ),
            y=alt.Y("total_cost:Q", title="Modeled total cost ($)", scale=alt.Scale(zero=False)),
            tooltip=[
                alt.Tooltip("decline_threshold_percent:Q", title="Threshold", format=".0f"),
                alt.Tooltip("total_cost:Q", title="Total cost", format="$,.0f"),
            ],
        )
    )
    selected = pd.DataFrame(
        [{"decline_threshold_percent": threshold, "total_cost": scenario["total_cost"]}]
    )
    marker = alt.Chart(selected).mark_point(size=180, color="#ff914d", filled=True).encode(
        x="decline_threshold_percent:Q", y="total_cost:Q"
    )
    st.altair_chart(chart + marker)
    st.caption(
        "Each point is precomputed from the same held-out test set. The chart changes in place; "
        "it does not call a live model or payment system. " + data["scenario_note"]
    )


try:
    snapshot = load_snapshot(SNAPSHOT_PATH.stat().st_mtime_ns)
except (OSError, ValueError, json.JSONDecodeError):
    st.error(
        "The verified demo snapshot is unavailable. Please rebuild it locally before deployment."
    )
    st.stop()

source = snapshot["source"]
headline = snapshot["headline"]
savings_percent = 100 * headline["estimated_savings"] / headline["approve_all_baseline_cost"]

st.title("LossGuard")
st.markdown("Explore which payments LossGuard would let through, double-check, or block.")
st.caption(
    "Historical simulation · Synthetic card payments from 2020 · "
    "Replay reveals saved model decisions one at a time."
)
example = snapshot["example"]
if snapshot.get("payments"):
    st.info(
        "**Try it:** Choose **Block** and select a sample to see why. Then move the slider "
        "below to see how estimated costs change across the test payments.",
        icon=":material/explore:",
    )
    payment_explorer(snapshot["payments"])
else:
    st.info("Rebuild the demo snapshot to enable sample payments and replay.")

threshold_playground(snapshot)

with st.expander("How it works"):
    st.markdown("**Results on the held-out test set**")
    st.write(
        f"The trained policy uses separate rules for different purchase categories. Across "
        f"{source['rows']:,} synthetic payments, its modeled cost was "
        f"{markdown_money(headline['policy_cost'])} versus "
        f"{markdown_money(headline['approve_all_baseline_cost'])} for approving every payment "
        f"({savings_percent:.1f}% lower). The slider uses a single rule for all categories."
    )
    st.caption(
        f"ROC AUC {headline['roc_auc']:.4f} · "
        f"Average precision {headline['average_precision']:.4f} · "
        f"Test window {source['event_time_start'][:10]} to {source['event_time_end'][:10]}"
    )
    st.markdown("**Why the model made this recommendation**")
    st.write(f"Estimated fraud risk for the example payment: {example['risk_probability']:.1%}.")
    st.write(example["explanation"].replace("$", r"\$"))
    if example["drivers"]:
        reasons = ", ".join(driver["label"] for driver in example["drivers"])
        st.caption(
            f"Most influential risk-raising signals: {reasons}. "
            "These are model signals, not proof of fraud."
        )
        if any(driver["label"] == "customer age profile" for driver in example["drivers"]):
            st.caption(
                "Age-based signals would require a fairness review before any real-world use."
            )
    st.caption(example["note"])
    st.markdown("**From payment to dashboard**")
    st.write(
        "The full project replays historical payments one at a time. It checks each record, "
        "scores valid payments, and saves the recommendation for review."
    )
    st.caption(
        "Historical CSV → Redpanda → validation consumer → FastAPI/XGBoost → PostgreSQL → "
        "dbt/Streamlit. Grafana monitors the pipeline."
    )

st.markdown(
    f"[Explore the code]({REPO_URL}) · [Read the model card]({MODEL_CARD_URL}) · "
    f"[Review the cost assumptions]({ASSUMPTIONS_URL})"
)
st.caption(
    f"Snapshot provenance: model {source['model_version']}; synthetic Sparkov test set, "
    f"{source['rows']:,} rows. No personal identifiers, dataset CSV, model binary, or secrets "
    "are served by this app."
)
