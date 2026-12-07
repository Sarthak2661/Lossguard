from __future__ import annotations

from datetime import timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from apps.dashboard.data import (
    available_window,
    create_db_engine,
    get_or_create_plain_explanation,
    load_daily_kpis,
    load_latest_model_health,
    load_payment_explorer,
    load_recent_transactions,
    load_simulation_rows,
)
from apps.dashboard.payment_explorer import render_payment_explorer
from apps.dashboard.simulation import simulate_threshold
from lossguard.config import get_settings
from lossguard.explanations import resolve_llm_provider

DETAIL_OUTCOMES = {
    "approve": ("Approved", "Why was this payment approved?"),
    "verify": ("Needs review", "Why was this payment sent for review?"),
    "decline": ("Blocked", "Why was this payment blocked?"),
}

st.set_page_config(page_title="LossGuard", page_icon="🛡️", layout="wide")
st.title("LossGuard — Fraud vs. Friction")
st.write(
    "LossGuard replays historical synthetic card payments from the Sparkov dataset. A calibrated "
    "XGBoost model estimates fraud risk and recommends approving, reviewing, or blocking a payment."
)
st.caption("Dollar figures are estimates from the simulation.")
st.info(
    "**Try it:** In Payment explorer, choose **Block** and select a row to see why. "
    "Then move the decline threshold slider to see how the estimated costs change.",
    icon=":material/explore:",
)


@st.cache_resource
def database_engine(database_url: str):
    return create_db_engine(database_url)


settings = get_settings()
llm_provider = resolve_llm_provider(
    provider=settings.llm_provider,
    anthropic_api_key=settings.anthropic_api_key,
    anthropic_model=settings.anthropic_model,
    openai_api_key=settings.openai_api_key,
    openai_model=settings.openai_model,
    gemini_api_key=settings.gemini_api_key,
    gemini_model=settings.gemini_model,
    openai_compatible_base_url=settings.openai_compatible_base_url,
    openai_compatible_api_key=settings.openai_compatible_api_key,
    openai_compatible_model=settings.openai_compatible_model,
    timeout_seconds=settings.llm_explanation_timeout_seconds,
)


@st.cache_data(ttl=30, max_entries=16)
def cached_window():
    return available_window(database_engine(settings.database_url))


@st.cache_data(ttl=30, max_entries=64)
def cached_kpis(start_date, end_date):
    return load_daily_kpis(database_engine(settings.database_url), start_date, end_date)


@st.cache_data(ttl=30, max_entries=128)
def cached_simulation(start_date, end_date, category):
    return load_simulation_rows(
        database_engine(settings.database_url), start_date, end_date, category
    )


@st.cache_data(ttl=30, max_entries=64)
def cached_transactions(category, decision):
    return load_recent_transactions(
        database_engine(settings.database_url), category, decision=decision
    )


@st.cache_data(ttl=30, max_entries=32)
def cached_payment_explorer(start_date, end_date, categories):
    return load_payment_explorer(
        database_engine(settings.database_url), start_date, end_date, categories
    )


@st.cache_data(ttl=30, max_entries=8)
def cached_model_health():
    return load_latest_model_health(
        database_engine(settings.database_url), settings.drift_health_max_age_seconds
    )


def metric_row(metrics):
    with st.container(horizontal=True, gap="medium"):
        for label, value, help_text in metrics:
            st.metric(label, value, help=help_text, border=True, width=190)


@st.fragment
def render_threshold_simulator(start_date, end_date, categories):
    st.subheader("What if we move the decline threshold?")
    category = st.selectbox("Segment", categories, key="simulation_category")
    rows = cached_simulation(start_date, end_date, category)
    if rows.empty:
        st.info("No labelled transactions are available for this segment and date window.")
        return
    threshold = st.slider(
        "Decline threshold", min_value=0.05, max_value=0.95, value=0.50, step=0.01
    )
    result = simulate_threshold(rows, threshold)
    metric_row([
        ("Simulated total cost", f"${result['total_cost']:,.0f}", None),
        ("Verify threshold", f"{result['verify_threshold']:.2f}", None),
        ("Approved", f"{result['approve_count']:,}", None),
        ("Sent for review", f"{result['verify_count']:,}", None),
        ("Blocked", f"{result['decline_count']:,}", None),
    ])
    cost_outcomes = pd.DataFrame(
        {
            "Outcome": ["Fraud caught", "Friction cost", "Fraud missed"],
            "Dollars": [
                result["fraud_caught_value"],
                result["friction_cost"],
                result["fraud_missed_cost"],
            ],
        }
    )
    impact_chart, approved_volume = st.columns([3, 1])
    with impact_chart:
        st.caption("Risk and friction outcomes")
        st.plotly_chart(
            px.bar(
                cost_outcomes,
                x="Outcome",
                y="Dollars",
                color="Outcome",
                text_auto="$.2s",
            ),
            width="stretch",
        )
    with approved_volume:
        with st.container(border=True):
            st.metric(
                "Normal approved volume",
                f"${result['normal_approval_value']:,.0f}",
            )
            st.caption(
                "Legitimate approved transaction value. This is business volume, not a cost "
                "or modeled saving."
            )
    grid = pd.DataFrame(
        [
            {"decline_threshold": value, **simulate_threshold(rows, float(value))}
            for value in [round(x / 100, 2) for x in range(5, 96, 5)]
        ]
    )
    chart = px.line(grid, x="decline_threshold", y="total_cost", markers=True)
    chart.add_vline(x=threshold, line_dash="dash")
    st.plotly_chart(chart, width="stretch")


@st.fragment
def render_transaction_explanation(categories):
    st.subheader("Transaction explanations")
    decision = st.segmented_control(
        "Recommendation",
        options=list(DETAIL_OUTCOMES),
        format_func=lambda option: DETAIL_OUTCOMES[option][0],
        default="approve",
        key="detail_decision",
        required=True,
    )
    category = st.selectbox("Transaction category", categories, key="detail_category")
    recent = cached_transactions(category, decision)
    if recent.empty:
        st.info("No saved payments match this recommendation and merchant category.")
        return
    transaction_id = st.selectbox(
        "Transaction", recent["transaction_id"].tolist(), key=f"detail_{decision}_{category}"
    )
    selected = recent.loc[recent["transaction_id"] == transaction_id].iloc[0]
    st.markdown(f"#### {DETAIL_OUTCOMES[selected['decision']][1]}")
    with st.container(border=True):
        st.markdown("**Recommendation**")
        st.text(DETAIL_OUTCOMES[selected["decision"]][0])
        risk, amount = st.columns(2)
        risk.metric("Estimated fraud risk", f"{float(selected['fraud_probability']):.2%}")
        amount.metric("Payment amount", f"${float(selected['amount']):,.2f}")
        store, model = st.columns(2)
        with store:
            st.markdown("**Store name**")
            st.text(str(selected["merchant"]))
        with model:
            st.markdown("**Scoring model**")
            st.text(str(selected["model_version"]))
    try:
        plain = get_or_create_plain_explanation(
            database_engine(settings.database_url),
            selected.to_dict(),
            provider_config=llm_provider,
        )
        with st.container(border=True):
            st.markdown(f"**{plain['explanation_text']}**")
            source = plain["explanation_source"]
            explanation_model = plain["explanation_model"]
            if source == "template":
                source = "built-in template"
            elif explanation_model:
                source = f"{source} ({explanation_model})"
            st.caption(f"Explanation source: {source} · cached in PostgreSQL.")
    except Exception as exc:
        st.warning(f"The plain-English explanation cache is unavailable: {exc}")
    explanation = pd.DataFrame(selected["explanation"] or [])
    if explanation.empty:
        st.info("No feature explanation was recorded for this transaction.")
        return
    st.caption("Technical detail: raw SHAP feature contributions")
    st.plotly_chart(
        px.bar(
            explanation.sort_values("contribution"),
            x="contribution",
            y="feature",
            orientation="h",
            color="contribution",
            color_continuous_scale="RdBu_r",
            color_continuous_midpoint=0,
        ),
        width="stretch",
    )


try:
    min_date, max_date, freshness = cached_window()
except Exception as exc:
    st.error(
        "LossGuard could not read the analytics database. For a local dashboard, start PostgreSQL "
        "with `docker compose up -d postgres`, then run the dbt models if needed. Expected host "
        "connection: `localhost:55432`. Database detail: " + str(exc)
    )
    st.stop()

default_start = max(min_date, max_date - timedelta(days=29))
with st.sidebar:
    st.header("Analysis window")
    chosen_dates = st.date_input(
        "Transaction dates", value=(default_start, max_date), min_value=min_date, max_value=max_date
    )
    if not isinstance(chosen_dates, tuple) or len(chosen_dates) != 2:
        st.info("Choose a start and end date.")
        st.stop()
    start_date, end_date = chosen_dates

daily = cached_kpis(start_date, end_date)
all_categories = sorted(daily["merchant_category"].unique().tolist())
with st.sidebar:
    categories = st.multiselect("Merchant categories", all_categories, default=all_categories)
    st.caption(f"Source refreshed: {freshness}")
if not categories:
    st.warning("Select at least one merchant category.")
    st.stop()
daily = daily[daily["merchant_category"].isin(categories)].copy()

totals = daily.select_dtypes("number").sum()
fraud_rate = totals["fraud_transaction_count"] / max(totals["transaction_count"], 1)
intervention_rate = totals["fraud_intervened_count"] / max(totals["fraud_transaction_count"], 1)
false_decline_rate = totals["false_decline_count"] / max(
    totals["transaction_count"] - totals["fraud_transaction_count"], 1
)

with st.container(border=True):
    st.subheader("Results for the selected payments")
    savings = totals["estimated_savings"]
    cost_comparison = (
        "Same cost" if round(savings) == 0 else f"${abs(savings):,.0f}"
    )
    cost_label = "Cost vs. shared policy"
    if round(savings):
        cost_label = f"Cost {'lower' if savings > 0 else 'higher'} vs. shared policy"
    metric_row([
        ("Transactions", f"{totals['transaction_count']:,.0f}", None),
        (cost_label, cost_comparison, "Compares category rules with shared rules."),
        ("Fraud rate", f"{fraud_rate:.2%}", None),
        ("Fraud addressed", f"{intervention_rate:.1%}", "Known fraud sent for review or blocked."),
        ("Good payments blocked", f"{false_decline_rate:.2%}", None),
    ])

with st.container(border=True, key="payment-explorer"):
    scope = (start_date, end_date, tuple(sorted(categories)))
    try:
        explorer_payments = cached_payment_explorer(*scope)
    except Exception:
        st.warning("Could not load scored payments for the explorer. Try refreshing the dashboard.")
    else:
        render_payment_explorer(explorer_payments, scope)

with st.container(border=True, key="decision-outcomes"):
    st.subheader("Decision outcomes in dollars")
    metric_row([
        ("Fraud caught", f"${totals['fraud_caught_value']:,.0f}", None),
        ("Friction cost", f"${totals['friction_cost']:,.0f}", None),
        ("Fraud missed", f"${totals['fraud_missed_cost']:,.0f}", None),
        ("Normal approvals", f"${totals['normal_approval_value']:,.0f}", None),
    ])
    st.caption(
        "Fraud caught estimates how much fraud was prevented. Friction includes verification "
        "and the cost of interrupting good payments. Normal approvals show legitimate volume."
    )

with st.container(border=True, key="daily-trends"):
    st.subheader("Cost and decision movement")
    daily_total = (
        daily.groupby("metric_date", as_index=False)[
            ["policy_cost", "baseline_cost", "approved_count", "verified_count", "declined_count"]
        ]
        .sum()
        .sort_values("metric_date")
    )
    cost_long = daily_total.melt(
        id_vars="metric_date",
        value_vars=["policy_cost", "baseline_cost"],
        var_name="cost_type",
        value_name="cost",
    )
    left, right = st.columns(2)
    with left:
        st.markdown("**Estimated cost by day**")
        st.plotly_chart(
            px.line(
                cost_long.replace(
                    {"cost_type": {
                        "policy_cost": "Category rules", "baseline_cost": "Shared rules",
                    }}
                ),
                x="metric_date", y="cost", color="cost_type", markers=True,
                labels={"metric_date": "Date", "cost": "Modeled cost ($)", "cost_type": "Policy"},
            ),
            width="stretch",
        )
    with right:
        st.markdown("**Payment decisions by day**")
        decision_long = daily_total.melt(
            id_vars="metric_date",
            value_vars=["approved_count", "verified_count", "declined_count"],
            var_name="decision",
            value_name="transactions",
        )
        st.plotly_chart(
            px.area(
                decision_long.replace({"decision": {
                    "approved_count": "Approved", "verified_count": "Needs review",
                    "declined_count": "Blocked",
                }}),
                x="metric_date", y="transactions", color="decision",
                labels={"metric_date": "Date", "transactions": "Payments", "decision": "Outcome"},
            ),
            width="stretch",
        )

with st.container(border=True, key="segment-performance"):
    st.subheader("Segment performance")
    segment = daily.groupby("merchant_category", as_index=False)[
        [
            "transaction_count",
            "fraud_transaction_count",
            "fraud_intervened_count",
            "false_decline_count",
            "policy_cost",
            "baseline_cost",
            "estimated_savings",
        ]
    ].sum()
    segment["fraud_intervention_rate"] = segment["fraud_intervened_count"] / segment[
        "fraud_transaction_count"
    ].clip(lower=1)
    segment["false_decline_rate"] = segment["false_decline_count"] / (
        segment["transaction_count"] - segment["fraud_transaction_count"]
    ).clip(lower=1)
    st.plotly_chart(
        px.bar(
            segment.sort_values("estimated_savings"),
            x="estimated_savings",
            y="merchant_category",
            orientation="h",
            color="false_decline_rate",
            labels={"estimated_savings": "Estimated savings ($)"},
        ),
        width="stretch",
    )
    st.dataframe(
        segment.sort_values("estimated_savings", ascending=False),
        width="stretch",
        hide_index=True,
        column_config={
            "fraud_intervention_rate": st.column_config.NumberColumn(format="%.1%%"),
            "false_decline_rate": st.column_config.NumberColumn(format="%.2%%"),
            "policy_cost": st.column_config.NumberColumn(format="$%.2f"),
            "baseline_cost": st.column_config.NumberColumn(format="$%.2f"),
            "estimated_savings": st.column_config.NumberColumn(format="$%.2f"),
        },
    )

with st.container(border=True, key="threshold-simulator"):
    render_threshold_simulator(start_date, end_date, categories)
with st.container(border=True, key="transaction-explanations"):
    render_transaction_explanation(categories)

with st.expander("Metric definitions and caveats"):
    st.markdown(
        """
        - **Cost vs. shared policy:** compares the modeled cost of category-specific rules with
          one set of rules for all categories.
        - **Fraud caught:** fraud amount declined plus 85% of fraud sent to verification.
        - **Friction cost:** verification operating cost plus modeled legitimate-customer
          abandonment or false-decline loss.
        - **Fraud missed:** fraud loss remaining after approvals and verification.
        - **Normal approvals:** legitimate approved transaction volume, not profit or savings.
        - **Fraud intervened:** labelled fraud receiving verify or decline; verification
          effectiveness is assumed.
        - **False decline:** labelled legitimate transaction receiving decline.
        - The source is a public synthetic fraud dataset. Cost parameters and LTV bands are
          documented assumptions.
        - The selected date is source event time; freshness is the latest pipeline processing
          timestamp.
        - **Data drift check:** Evidently compares recently processed feature snapshots with a
          deterministic sample of the model-training data; `DRIFTING` means the configured share
          of features crossed their statistical drift tests, not that fraud accuracy has failed.
        - **Plain-English explanation:** generated lazily from allowlisted transaction fields and
          top SHAP drivers, then cached. It summarizes model evidence and is not proof of fraud.
        """
    )

try:
    model_health = cached_model_health()
except Exception:
    model_health = None

drift_status = model_health["effective_health_status"] if model_health else "unavailable"
drift_label = {
    "ok": "Within limit",
    "drifting": "Above limit",
    "stale": "Report out of date",
    "error": "Check failed",
    "unavailable": "Report unavailable",
}.get(drift_status, drift_status.replace("_", " ").capitalize())
with st.expander(f"Data drift check · {drift_label}"):
    st.write(
        "This check compares recent payment inputs with the training data. "
        "Prediction accuracy needs a separate check using known fraud outcomes."
    )
    if model_health:
        checked = model_health["generated_at"].strftime("%d %b %Y, %H:%M UTC")
        st.caption(f"Last checked {checked}")
    if drift_status in ("ok", "drifting"):
        st.write(
            f"{model_health['drifted_features']} of {model_health['total_features']} inputs "
            f"shifted ({float(model_health['drift_share']):.0%}). "
            f"The configured limit is {float(model_health['drift_threshold']):.0%}."
        )
    elif drift_status == "stale":
        st.caption("The report is older than the configured freshness limit.")
    elif drift_status == "error":
        st.caption("The latest scheduled check failed. See the drift monitor logs for details.")
    elif drift_status == "unavailable":
        st.caption("A data drift report is not currently available.")
