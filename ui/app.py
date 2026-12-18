import os

import altair as alt
import pandas as pd
import requests
import streamlit as st

API_URL = os.environ.get("API_URL", "http://localhost:8000")
# name in the API: label, color; Model and Actual stand out, baselines muted
LINES = {
    "model": ("Model", "#2563eb"),
    "har_rv": ("HAR-RV", "#d4b483"),
    "rv_20d": ("20-day vol", "#b8a9d9"),
    "vix_scaled": ("VIX scaled", "#e0a3a3"),
    "actual": ("Realised", "#10b981"),
}
ERROR_LINES = ["model", "har_rv"]
RUN_LABELS = {
    "run": "Run",
    "snapshot": "Snapshot",
    "trees": "Trees",
    "model": "Model",
    "har_rv": "HAR-RV",
    "rv_20d": "20-day vol",
    "vix_scaled": "VIX scaled",
    "champion": "Champion",
    "version": "Version",
}
# in trading days
PRESETS = {"3 months": 63, "1 year": 252, "All": None}


# the data changes once a day, 10 minutes keeps BigQuery queries few
@st.cache_data(ttl=600)
def get(path: str) -> dict | list:
    # long timeout, the API may need a cold start
    response = requests.get(f"{API_URL}{path}", timeout=60)
    response.raise_for_status()
    return response.json()


st.set_page_config(page_title="S&P 500 Volatility Forecast", layout="wide")
st.title("S&P 500 volatility forecast")
st.write(
    "Volatility of SPY over the next 5 trading days, in percent per year. "
    "Updated after each US trading day. Not a trading signal."
)

with st.spinner("Loading. The service may need a few seconds to start."):
    model = get("/model")
    rows = pd.DataFrame(
        get("/predictions"),
        columns=[
            "date",
            "model",
            "har_rv",
            "rv_20d",
            "vix_scaled",
            "vix",
            "actual",
            "model_version",
            "predicted_at",
        ],
    )
    error = pd.DataFrame(
        get("/live-error"), columns=["date", "model_version", "new_version", *ERROR_LINES]
    )
    runs = pd.DataFrame(get("/runs"), columns=list(RUN_LABELS))
    forecast = rows.iloc[-1]


def label(name: str) -> str:
    return LINES[name][0]


def make_live_error_chart(error: pd.DataFrame) -> alt.LayerChart:
    curves = error.melt(id_vars="date", value_vars=ERROR_LINES, var_name="line", value_name="mae")
    curves["line"] = curves["line"].map(label)
    labels = []
    colors = []
    for name in ERROR_LINES:
        labels.append(label(name))
        colors.append(LINES[name][1])
    scale = alt.Scale(domain=labels, range=colors)
    x = alt.X("date:T", title=None)
    y = alt.Y("mae:Q", title="MAE (pp)")
    color = alt.Color("line:N", scale=scale, title=None)
    mae_lines = alt.Chart(curves).mark_line()
    mae_lines = mae_lines.encode(x=x, y=y, color=color)

    changes = error[error["new_version"]].copy()
    changes["text"] = "v" + changes["model_version"]
    rules = alt.Chart(changes).mark_rule(strokeDash=[4, 4], color="gray")
    rules = rules.encode(x="date:T")
    versions = alt.Chart(changes).mark_text(align="left", dx=4, dy=8, color="gray")
    versions = versions.encode(x="date:T", y=alt.value(0), text="text:N")
    return mae_lines + rules + versions


if model["stale"]:
    st.warning("The data is older than expected. The feature pipeline may have failed.")

forecast_column, vix_column, version_column, date_column = st.columns(4)
forecast_column.metric("Forecast", f"{forecast['model']:.1f} %")
vix_column.metric("VIX", f"{forecast['vix']:.1f}")
version_column.metric("Model version", model["model_version"])
date_column.metric("Data from", forecast["date"])
# 2026-11-14T15:01:30Z -> 2026-11-14 15:01
predicted_at = forecast["predicted_at"][:16].replace("T", " ")
drifted = ", ".join(model["drifted"]) or "none"
st.caption(
    f"Forecast made {predicted_at} UTC. Model trained until {model['train_end']}. Drift: {drifted}."
)

st.subheader("History")
chart = rows.set_index(pd.to_datetime(rows["date"]))
preset = st.segmented_control("Range", list(PRESETS), default="3 months")
if days := PRESETS.get(preset):
    chart = chart.tail(days)
lines = st.pills(
    "Lines", list(LINES), selection_mode="multi", default=["model", "actual"], format_func=label
)
if chart.empty:
    st.info("No forecasts yet. The first one comes with the next feature run.")
elif lines:
    st.line_chart(
        chart[lines].rename(columns=label),
        y_label="Volatility (%)",
        color=[LINES[line][1] for line in lines],
    )
else:
    st.info("Select at least one line.")
history_text = "The realised volatility is known 5 trading days after the forecast."
if model["live_since"] is not None:
    history_text += f" Before {model['live_since']}: test period, forecast later."
st.caption(history_text)

st.subheader("Live error")
st.caption(
    "Mean absolute error of all live forecasts so far, once the realised volatility is known. "
    "The dashed line marks a new model version."
)
if error.empty:
    st.info("The curve starts when the realised volatility of the first live forecast is known.")
else:
    live_error_chart = make_live_error_chart(error)
    st.altair_chart(live_error_chart, width="stretch")

st.subheader("Model and baselines")
st.caption("Mean absolute error in percentage points. Lower is better.")
mae = pd.DataFrame(
    [model["test_mae"], model["live_mae"]],
    index=[
        "Test, last 12 months",
        f"Live, {model['live_days']} of {model['live_forecasts']} forecasts known",
    ],
)
forecasts = [name for name in LINES if name != "actual"]
st.table(mae[forecasts].rename(columns=label).style.format("{:.2f}", na_rep="–"))

st.subheader("Training runs")
st.caption(
    "Test error of each run. Champion: the champion at that time, on the same days. "
    "A run gets a version only if it passed the gate."
)
run_table = runs.rename(columns=RUN_LABELS).style.format(precision=2, na_rep="–")
st.dataframe(run_table, hide_index=True)
