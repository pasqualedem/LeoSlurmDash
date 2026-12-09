import getpass
import pandas as pd
import streamlit as st
from leodash.slurm_utils import squeue_df, sinfo_df
from streamlit_autorefresh import st_autorefresh

st.set_page_config(page_title="Cluster Dashboard", layout="wide")
st.title("Cluster Dashboard")

# squeue/sinfo hit the SLURM controller: cache briefly so auto-refresh and
# widget interactions don't hammer it from the login node.
@st.cache_data(ttl=15, show_spinner=False)
def cached_squeue() -> pd.DataFrame:
    return squeue_df()

@st.cache_data(ttl=60, show_spinner=False)
def cached_sinfo() -> pd.DataFrame:
    return sinfo_df()

# Try to determine sensible defaults: current system user and (if available) their first account from squeue
default_user = getpass.getuser()
default_account = ""
try:
    _sq_tmp = cached_squeue()
    if "User" in _sq_tmp.columns and "Account" in _sq_tmp.columns:
        accts = _sq_tmp[_sq_tmp["User"] == default_user]["Account"].dropna().unique()
        if len(accts) > 0:
            default_account = accts[0]
except Exception:
    # If squeue can't be queried at startup, fall back to empty default_account
    default_account = ""

with st.sidebar:
    st.header("Filters & Refresh")
    current_user = st.text_input("Only my jobs (User)", value=default_user)
    account = st.text_input("Filter by Account", value=default_account)
    partition = st.text_input("Filter by Partition", value="")
    autorefresh_sec = st.slider("Auto-refresh (seconds)", 0, 120, 20, help="0 disables auto-refresh")
    if st.button("Refresh now", type="primary"):
        cached_squeue.clear()
        cached_sinfo.clear()

if autorefresh_sec > 0:
    st_autorefresh(interval=autorefresh_sec * 1000, key="cluster_dashboard_autorefresh")

def filter_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if current_user.strip():
        out = out[out["User"] == current_user.strip()]
    if account.strip():
        out = out[out["Account"] == account.strip()]
    if partition.strip():
        out = out[out["Partition"] == partition.strip()]
    return out

# Prefetch squeue and sinfo once so tabs reuse them (wrapped in try/except)
squeue_err = None
sinfo_err = None
sq_all = None
si_all = None
try:
    sq_all = cached_squeue()
except Exception as e:
    squeue_err = e

try:
    si_all = cached_sinfo()
except Exception as e:
    sinfo_err = e

# Tabs
tab_dashboard, tab_partitions = st.tabs(["Dashboard", "Partitions (sinfo)"])

# ----- DASHBOARD TAB -----
with tab_dashboard:
    st.header("Cluster Dashboard (aggregates)")
    # Show errors if we couldn't fetch data
    if squeue_err:
        st.error(f"squeue failed: {squeue_err}")
    if sinfo_err:
        st.error(f"sinfo failed: {sinfo_err}")

    if sq_all is not None and not sq_all.empty:
        sq = filter_df(sq_all)
        # quick computed fields
        state_counts = sq.groupby("State").size().sort_values(ascending=False)
        c1, c2, c3 = st.columns(3)
        c1.metric("Jobs total", f"{len(sq):,}")
        c2.metric("RUNNING", f"{int(state_counts.get('R',0) + state_counts.get('RUNNING',0)):,}")
        c3.metric("PENDING", f"{int(state_counts.get('PD',0) + state_counts.get('PENDING',0)):,}")

        # Pending by reason
        pending = sq[sq["State"].str.contains("PD|PENDING", na=False)]
        if not pending.empty:
            reason_counts = pending["Reason"].value_counts()
            st.write("**Pending by reason**")
            st.bar_chart(pd.DataFrame({"Jobs": reason_counts}).rename_axis("Reason"))

        # Running vs Pending by partition
        if not sq.empty:
            by_part_state = sq.groupby(["Partition", "State"]).size().unstack(fill_value=0)
            st.write("**Jobs by partition and state**")
            st.dataframe(by_part_state)
            totals = by_part_state.sum(axis=1)
            st.write("**Jobs per partition (total)**")
            st.bar_chart(pd.DataFrame({"Jobs": totals}).rename_axis("Partition"))
    else:
        st.info("No squeue data available for dashboard.")

    st.subheader("Queue (squeue)")
    try:
        if squeue_err:
            raise squeue_err
        if sq_all is None:
            st.info("No squeue data available.")
        else:
            sq = filter_df(sq_all)
            st.write("**Your filtered squeue**")
            st.dataframe(sq, hide_index=True)
    except Exception as e:
        st.error(f"squeue failed: {e}")

# ----- PARTITIONS TAB -----
with tab_partitions:
    st.subheader("Partitions (sinfo)")
    try:
        if sinfo_err:
            raise sinfo_err
        if si_all is None:
            st.info("No sinfo data available.")
        else:
            si = si_all.copy()
            if partition.strip():
                si = si[si["Partition"] == partition.strip()]
            st.dataframe(si, hide_index=True)

            if not si.empty:
                nodes_per_part = si.groupby("Partition")["Nodes"].apply(
                    lambda s: pd.to_numeric(s, errors="coerce").fillna(0).sum()
                )
                st.write("**Nodes per partition**")
                st.bar_chart(pd.DataFrame({"Nodes": nodes_per_part}).rename_axis("Partition"))
    except Exception as e:
        st.error(f"sinfo failed: {e}")
