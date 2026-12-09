import streamlit as st
import pandas as pd
from leodash.slurm_utils import sacct_df, compute_per_job, build_timeseries, CUR_PROJ

st.set_page_config(page_title="Billing & Usage Explorer", layout="wide")
st.title("Billing & Usage Explorer")

@st.cache_data(ttl=600, show_spinner=False)
def cached_sacct(accounts: tuple[str, ...], start: str, end: str) -> pd.DataFrame:
    return sacct_df(list(accounts), start, end, allusers=True)

with st.sidebar:
    st.header("Query")
    accounts = st.text_input("Accounts (comma-separated)", value=CUR_PROJ)
    start = st.text_input("Start", value=f"{pd.Timestamp.now().year}-01-01")
    end = st.text_input("End", value=f"{pd.Timestamp.now().date()}T23:59:59")
    period = st.selectbox("Aggregation period", ["weekly","daily"], index=0)
    exclude_parts = st.text_input("Exclude partitions (comma-separated)", value="lrd_all_serial")

    st.header("Node / Slot model")
    cpus_per_node = st.number_input("CPUs per node", min_value=1, value=32)
    mem_gb_per_node = st.number_input("Mem per node (GB)", min_value=1, value=512)
    gpus_per_node = st.number_input("GPUs per node", min_value=0, value=4)
    slots_per_node = st.number_input("Slots per node", min_value=1, value=4)
    slot_unit = st.number_input("Units per slot (core-eq)", min_value=1, value=8)

    run_btn = st.button("Run", type="primary")

# st.button is True only in the rerun right after the click: remember the query
# so that interacting with widgets in the tabs below doesn't wipe the results.
if run_btn:
    st.session_state["billing_query"] = dict(
        accounts=tuple(a.strip() for a in accounts.split(",") if a.strip()),
        start=start, end=end, period=period,
        excl=frozenset(p.strip() for p in exclude_parts.split(",") if p.strip()),
        cpu_slot=max(1, cpus_per_node // slots_per_node),
        mem_slot=max(1, mem_gb_per_node // slots_per_node),
        gpu_slot=max(1, gpus_per_node // slots_per_node),
        slot_unit=slot_unit,
    )

q = st.session_state.get("billing_query")
if q is None:
    st.info("Set parameters in the sidebar and click **Run**.")
    st.stop()
if not q["accounts"]:
    st.error("Enter at least one account.")
    st.stop()
period = q["period"]

try:
    with st.spinner("Fetching from sacct..."):
        raw = cached_sacct(q["accounts"], q["start"], q["end"])
except Exception as e:
    st.error(f"sacct failed: {e}")
    st.stop()

if raw.empty:
    st.warning("No sacct rows returned.")
    st.stop()

with st.spinner("Computing usage..."):
    per_job = compute_per_job(raw, q["cpu_slot"], q["mem_slot"], q["gpu_slot"], q["slot_unit"], set(q["excl"]))
    if per_job.empty:
        st.warning("No billable jobs in the selected range (after partition exclusions).")
        st.stop()
    ts = build_timeseries(per_job, period)

# KPIs
total_billed_h = per_job["billed_hours"].sum()
total_cpu_h = per_job["cpu_only_hours"].sum()
c1,c2,c3 = st.columns(3)
c1.metric("Jobs", f"{len(per_job):,}")
c2.metric("Billed hours", f"{total_billed_h:,.2f}")
c3.metric("CPU-only hours", f"{total_cpu_h:,.2f}")

tab_over, tab_ts, tab_peruser, tab_jobs, tab_raw = st.tabs(
    ["Overview","Time series","Per-User","Per-job","Raw sacct"]
)

with tab_over:
    # per-user summary
    per_user = per_job.groupby("user", as_index=False).agg(
        jobs=("billed_hours","size"),
        billed_hours=("billed_hours","sum"),
        cpu_only_hours=("cpu_only_hours","sum"),
        avg_duration_h=("duration_hours","mean"),
        median_duration_h=("duration_hours","median"),
        p95_duration_h=("duration_hours", lambda s: s.quantile(0.95) if len(s)>0 else 0.0),
    )
    per_user["efficiency"] = per_user.apply(
        lambda r: (r["cpu_only_hours"]/r["billed_hours"]) if r["billed_hours"]>0 else 0.0, axis=1
    )
    st.dataframe(
        per_user.assign(
            billed_hours=lambda d: d["billed_hours"].round(2),
            cpu_only_hours=lambda d: d["cpu_only_hours"].round(2),
            avg_duration_h=lambda d: d["avg_duration_h"].round(2),
            median_duration_h=lambda d: d["median_duration_h"].round(2),
            p95_duration_h=lambda d: d["p95_duration_h"].round(2),
            efficiency=lambda d: (d["efficiency"]*100).round(2)
        ).rename(columns={"efficiency":"efficiency_%"}), hide_index=True
    )
    st.download_button("Download per-user CSV",
        per_user.to_csv(index=False).encode(), "per_user_summary.csv", "text/csv")

with tab_ts:
    st.subheader(f"{period.capitalize()} billed hours per user")
    if ts.empty:
        st.info("No time-series data to plot.")
    else:
        totals = ts.groupby("user")["billed_hours"].sum().sort_values(ascending=False)
        keep = st.multiselect("Users", list(totals.index), default=list(totals.head(12).index))
        tplot = ts[ts["user"].isin(keep)].copy()
        if not tplot.empty:
            pivot = tplot.pivot(index="period", columns="user", values="billed_hours").fillna(0.0).sort_index()
            st.line_chart(pivot)
            st.dataframe(tplot.sort_values(["period","user"]), hide_index=True)
            st.download_button("Download time-series CSV",
                tplot.to_csv(index=False).encode(), f"{period}_billed_hours_per_user.csv", "text/csv")

with tab_peruser:
    st.subheader("Per-user KPIs & distributions")
    users_all = sorted(per_job["user"].unique())
    selected = st.multiselect("Select users", users_all, default=users_all[:6])
    bins_d = st.slider("Bins (duration)", 10, 200, 60, 5)
    bins_m = st.slider("Bins (memory)",   10, 200, 60, 10)
    bins_c = st.slider("Bins (CPUs)",     10, 200, 40, 10)
    for u in selected:
        udf = per_job[per_job["user"]==u].copy()
        with st.expander(f"User: {u}", expanded=False):
            c1,c2,c3,c4 = st.columns(4)
            c1.metric("Jobs", f"{len(udf):,}")
            c2.metric("Billed h", f"{udf['billed_hours'].sum():,.2f}")
            c3.metric("CPU-only h", f"{udf['cpu_only_hours'].sum():,.2f}")
            eff = (udf["cpu_only_hours"].sum()/udf["billed_hours"].sum()) if udf["billed_hours"].sum()>0 else 0.0
            c4.metric("Efficiency", f"{eff*100:.2f}%")

            # GPU counts (jobs)
            st.markdown("**GPU count distribution (jobs)**")
            g = udf["gpus"].round().astype(int).value_counts().sort_index()
            if not g.empty: st.bar_chart(pd.DataFrame({"Jobs": g}).rename_axis("GPUs"))
            else: st.info("No jobs.")

            # Duration histogram
            d = udf["duration_hours"].dropna()
            if len(d)>0:
                hist, edges = pd.cut(d, bins=bins_d, retbins=True, include_lowest=True)
                counts = hist.value_counts().sort_index()
                mid = 0.5*(edges[:-1]+edges[1:])
                st.area_chart(pd.DataFrame({"Jobs": counts.values}, index=mid).rename_axis("Duration_h"))
            else:
                st.info("No durations.")

            # Memory histogram
            m = udf["mem_gb"].dropna()
            if len(m)>0:
                hist, edges = pd.cut(m, bins=bins_m, retbins=True, include_lowest=True)
                counts = hist.value_counts().sort_index()
                mid = 0.5*(edges[:-1]+edges[1:])
                st.area_chart(pd.DataFrame({"Jobs": counts.values}, index=mid).rename_axis("Mem_GB"))
            else:
                st.info("No memory requests.")

            # CPU histogram
            c = udf["cpus"].dropna()
            if len(c)>0:
                hist, edges = pd.cut(c, bins=bins_c, retbins=True, include_lowest=True)
                counts = hist.value_counts().sort_index()
                mid = 0.5*(edges[:-1]+edges[1:])
                st.area_chart(pd.DataFrame({"Jobs": counts.values}, index=mid).rename_axis("CPUs"))
            else:
                st.info("No CPU requests.")

with tab_jobs:
    view_cols = ["base_id","user","account","partition","start_dt","end_dt",
                 "cpus","mem_gb","gpus","slots","billed_units",
                 "elapsed_raw_batch","billed_hours","cpu_only_hours","efficiency","duration_hours"]
    pj = per_job.copy()
    pj["efficiency"] = (pj["efficiency"]*100).round(2)
    st.dataframe(pj[view_cols].rename(columns={"efficiency":"efficiency_%"}), hide_index=True)
    st.download_button("Download per-job CSV",
        pj[view_cols].to_csv(index=False).encode(), "per_job.csv", "text/csv")

with tab_raw:
    st.dataframe(raw, hide_index=True)
    st.download_button("Download raw sacct CSV",
        raw.to_csv(index=False).encode(), "sacct_raw.csv", "text/csv")
