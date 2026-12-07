from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from lossguard.explanations import safe_risk_drivers, template_explanation

LABELS = {"approve": "Approve", "verify": "Ask for a check", "decline": "Block"}
COLORS = {"approve": "green", "verify": "orange", "decline": "red"}
INTERVAL = 1.0


def explain_payment(payment: pd.Series) -> str:
    action = payment["decision"]
    cutoff = float(payment["decline_threshold" if action == "decline" else "verify_threshold"])
    if action == "approve":
        return f"Estimated risk was below the {cutoff:.1%} cutoff for an extra check."
    if action == "verify":
        return f"Estimated risk reached the {cutoff:.1%} cutoff for an extra check."
    return f"Estimated risk reached the {cutoff:.1%} cutoff for blocking."


def render_payment_explorer(payments: pd.DataFrame, scope: tuple) -> None:
    st.subheader("Payment explorer")
    st.caption(
        "Up to six scored payments per recommendation, drawn from your selected dates and "
        "merchant categories. This sample shows decisions in source-time order."
    )
    if st.session_state.get("pipeline_explorer_scope") != scope:
        st.session_state.pipeline_explorer_scope = scope
        st.session_state.pipeline_replay = {"status": "browse", "round": 0}
        st.session_state.pop("pipeline_payment_filter", None)
    replay = st.session_state.pipeline_replay
    if payments.empty and replay["status"] == "browse":
        st.info("No scored payments match these filters.")
        return

    @st.fragment(run_every=INTERVAL if replay["status"] == "playing" else None)
    def render() -> None:
        status = replay["status"]
        if status == "playing" and time.monotonic() >= replay["next"]:
            replay["count"] += 1
            replay["next"] = time.monotonic() + INTERVAL
            if replay["count"] == len(replay["payments"]):
                replay["status"] = "finished"
                st.rerun()
        with st.container(horizontal=True):
            if status == "playing":
                if st.button("Pause", type="primary", icon=":material/pause:"):
                    replay["status"] = "paused"
                    st.rerun()
            elif st.button(
                {"browse": "Watch replay", "paused": "Resume", "finished": "Play again"}[status],
                type="primary",
                icon=":material/play_arrow:",
            ):
                if status != "paused":
                    replay.update(payments=payments.copy(), count=1, round=replay["round"] + 1)
                    st.session_state.pipeline_payment_filter = "All"
                replay.update(status="playing", next=time.monotonic() + INTERVAL)
                if replay["count"] == len(replay["payments"]):
                    replay["status"] = "finished"
                st.rerun()
            if status != "browse" and st.button("Show all samples"):
                replay["status"] = "browse"
                replay["round"] += 1
                replay.pop("payments")
                st.rerun()

        visible = payments
        if status != "browse":
            batch = replay["payments"]
            visible = batch.iloc[:replay["count"]]
            progress = {"playing": "Playing", "paused": "Paused", "finished": "Complete"}
            st.progress(
                len(visible) / len(batch),
                text=f"{progress[status]} · {len(visible)} of {len(batch)} saved decisions",
            )
        choice = st.pills(
            "Filter by recommendation",
            ["All", *LABELS.values()],
            default="All" if "pipeline_payment_filter" not in st.session_state else None,
            key="pipeline_payment_filter",
        )
        if choice not in (None, "All"):
            visible = visible[visible["decision"].map(LABELS) == choice]
        if visible.empty:
            st.caption("No matching payments in this view. Try All to see every available payment.")
            return

        with st.container():
            st.caption("Select a row to see why it received that recommendation.")
            display = visible[["event_time", "merchant_category", "amount"]].copy()
            display.columns = ["Source time", "Purchase category", "Amount"]
            display["Purchase category"] = display["Purchase category"].str.replace("_", " ")
            display["Recommendation"] = visible["decision"].map(LABELS)
            row_selection = st.dataframe(
                display.reset_index(drop=True),
                column_config={"Amount": st.column_config.NumberColumn(format="$%.2f")},
                height=280,
                hide_index=True,
                key=f"pipeline_payments_{scope}_{replay['round']}_{choice}",
                on_select="rerun",
                selection_mode="single-row",
            ).selection.rows
        index = row_selection[0] if row_selection and row_selection[0] < len(visible) else -1
        payment = visible.iloc[index]
        decision = payment["decision"]
        with st.container(border=True):
            st.badge(LABELS[decision], color=COLORS[decision])
            st.subheader(rf"\${payment['amount']:,.2f}", anchor=False)
            st.caption(f"Estimated fraud risk {payment['fraud_probability']:.1%}")
            st.write(explain_payment(payment))
            drivers = safe_risk_drivers(payment["explanation"], payment["feature_snapshot"])
            if drivers:
                st.write(template_explanation(decision, drivers).replace("$", r"\$"))
            st.caption(f"Saved recommendation · {payment['model_version']}")

    render()
