# slurm_utils.py
import io, re, subprocess
from datetime import datetime, timedelta
from typing import Optional, Tuple, List
import pandas as pd
import os

ALLOC_RE = re.compile(r'(?:^|,)(?P<k>[^=,]+)=(?P<v>[^,]+)')
GPU_KEY_RE = re.compile(r'^gres\/gpu(?::[^=]+)?$')
BATCH_SUFFIX_RE = re.compile(r'\.ba(?:tch)?$')

CUR_PROJ = os.environ.get("WORK", "/<Insert project name here>").split("/")[-1]

def run_cmd(cmd: list[str]) -> str:
    res = subprocess.run(cmd, text=True, capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(f"{cmd[0]} exited with {res.returncode}: {res.stderr.strip()}")
    return res.stdout

def mem_to_gb(s: str) -> float:
    """Convert a SLURM memory string to GB. A bare number is MB (SLURM's default unit)."""
    if not s: return 0.0
    m = re.match(r'^\s*([0-9.]+)\s*([A-Za-z]*)\s*$', s)
    if not m:
        try: return float(s)/1024.0
        except: return 0.0
    val = float(m.group(1)); unit = (m.group(2) or "").upper()
    if unit in ("","M","MB"): return val/1024.0
    if unit in ("G","GB"): return val
    if unit in ("T","TB"): return val*1024.0
    if unit.startswith("M"): return val/1024.0
    if unit.startswith("G"): return val
    if unit.startswith("T"): return val*1024.0
    return val/1024.0

def ceil_div(x: float, slot: int) -> int:
    if x <= 0 or slot <= 0: return 0
    return int((x + slot - 1) // slot)

def base_jobid(jobid: str) -> str:
    return jobid.split('.', 1)[0]

def parse_tres(alloctres: str) -> Tuple[float, float, float]:
    cpu = mem_gb = gpu = 0.0
    for m in ALLOC_RE.finditer(alloctres or ""):
        k, v = m.group("k").strip(), m.group("v").strip()
        if k == "cpu":
            try: cpu = max(cpu, float(v))
            except: pass
        elif k == "mem":
            mem_gb = max(mem_gb, mem_to_gb(v))
        elif GPU_KEY_RE.match(k):
            try: gpu = max(gpu, float(v))
            except: pass
    return cpu, mem_gb, gpu

def parse_dt(s: str) -> Optional[datetime]:
    # sacct prints cluster-local wall-clock time without offset: keep it naive so
    # that day boundaries in split_job_into_days are local midnights.
    if not s: return None
    try: return datetime.fromisoformat(s)
    except ValueError: return None

# ---------- sacct ----------
def sacct_df(accounts: list[str], start: str, end: str, allusers: bool=True) -> pd.DataFrame:
    account_arg = ",".join(accounts)
    fields = "User,Account,JobID,Start,End,ElapsedRaw,AllocTRES%200,Partition"
    cmd = [
        "sacct", f"--account={account_arg}", "--state=CD,F,NF,TO,CA",
        f"--starttime={start}", f"--endtime={end}",
        f"--format={fields}", "--parsable2",
    ]
    if allusers:
        cmd.insert(1, "--allusers")
    out = run_cmd(cmd)
    df = pd.read_csv(io.StringIO(out), sep="|", dtype=str).fillna("")
    df.rename(columns={
        "User":"user","Account":"account","JobID":"jobid",
        "Start":"start","End":"end","ElapsedRaw":"elapsed_raw",
        "AllocTRES":"alloctres","Partition":"partition"
    }, inplace=True)
    return df

def compute_per_job(df: pd.DataFrame,
                    cpu_per_slot:int, mem_gb_per_slot:int, gpu_per_slot:int,
                    slot_unit:int, exclude_partitions:set) -> pd.DataFrame:
    if df.empty: return pd.DataFrame()
    df = df.copy()
    df["base_id"] = df["jobid"].apply(base_jobid)
    df["is_batch"] = df["jobid"].str.contains(BATCH_SUFFIX_RE)

    tres = df["alloctres"].apply(parse_tres)
    df["row_cpu"] = tres.apply(lambda t:t[0])
    df["row_mem_gb"] = tres.apply(lambda t:t[1])
    df["row_gpu"] = tres.apply(lambda t:t[2])
    df["start_dt"] = df["start"].apply(parse_dt)
    df["end_dt"]   = df["end"].apply(parse_dt)

    top = df[(~df["jobid"].str.contains(r'\.')) & (df["user"]!="")]
    job_user = df[df["user"]!=""].groupby("base_id")["user"].first().combine_first(
        top.groupby("base_id")["user"].first()
    )
    job_acc = df[df["account"]!=""].groupby("base_id")["account"].first().combine_first(
        df[(~df["jobid"].str.contains(r'\.')) & (df["account"]!="")].groupby("base_id")["account"].first()
    )
    job_part = df[~df["jobid"].str.contains(r'\.')].groupby("base_id")["partition"].first() \
        .combine_first(df.groupby("base_id")["partition"].first()).fillna("")

    # Elapsed/start/end come from the .batch step; jobs without one (salloc,
    # direct srun) fall back to the top-level allocation row.
    batch = df[df["is_batch"]]
    alloc = df[~df["jobid"].str.contains(r'\.')]
    def _elapsed(rows: pd.DataFrame) -> pd.Series:
        return rows.groupby("base_id")["elapsed_raw"].apply(
            lambda s: pd.to_numeric(s, errors="coerce").fillna(0).max()
        )
    batch_elapsed = _elapsed(batch).combine_first(_elapsed(alloc))
    batch_start = batch.groupby("base_id")["start_dt"].first() \
        .combine_first(alloc.groupby("base_id")["start_dt"].first())
    batch_end   = batch.groupby("base_id")["end_dt"].first() \
        .combine_first(alloc.groupby("base_id")["end_dt"].first())

    agg = df.groupby("base_id").agg(cpu=("row_cpu","max"),
                                    mem_gb=("row_mem_gb","max"),
                                    gpu=("row_gpu","max"))
    per_job = (agg.join(batch_elapsed.rename("elapsed_raw_batch"), how="inner")
                  .join(batch_start.rename("start_dt"))
                  .join(batch_end.rename("end_dt"))
                  .join(job_user.rename("user"))
                  .join(job_acc.rename("account"))
                  .join(job_part.rename("partition"))
                  .reset_index())

    if exclude_partitions:
        per_job = per_job[~per_job["partition"].isin(exclude_partitions)]

    def slots(row):
        s = max(ceil_div(row["cpu"], cpu_per_slot),
                ceil_div(row["mem_gb"], mem_gb_per_slot),
                ceil_div(row["gpu"], gpu_per_slot))
        if s < 1 and (row["cpu"]>0 or row["mem_gb"]>0 or row["gpu"]>0): s = 1
        return s

    per_job["elapsed_raw_batch"] = pd.to_numeric(per_job["elapsed_raw_batch"], errors="coerce").fillna(0.0)
    # Jobs cancelled before starting have no runtime: nothing to bill.
    per_job = per_job[per_job["elapsed_raw_batch"] > 0].copy()
    if per_job.empty: return pd.DataFrame()
    per_job["slots"] = per_job.apply(slots, axis=1)
    per_job["billed_units"] = per_job["slots"] * float(slot_unit)
    per_job["billed_core_seconds"]   = per_job["elapsed_raw_batch"] * per_job["billed_units"]
    per_job["cpu_only_core_seconds"] = per_job["elapsed_raw_batch"] * per_job["cpu"]
    per_job["billed_hours"]          = per_job["billed_core_seconds"] / 3600.0
    per_job["cpu_only_hours"]        = per_job["cpu_only_core_seconds"] / 3600.0
    per_job["efficiency"]            = per_job.apply(
        lambda r: (r["cpu_only_hours"]/r["billed_hours"]) if r["billed_hours"]>0 else 0.0, axis=1
    )
    per_job["duration_hours"]        = per_job["elapsed_raw_batch"] / 3600.0
    per_job["user"] = per_job["user"].fillna("(unknown)").replace("", "(unknown)")
    per_job["cpus"]   = per_job["cpu"].fillna(0.0)
    per_job["mem_gb"] = per_job["mem_gb"].fillna(0.0)
    per_job["gpus"]   = per_job["gpu"].fillna(0.0)
    return per_job

def split_job_into_days(start_dt: Optional[datetime], end_dt: Optional[datetime]):
    if not start_dt or not end_dt or end_dt <= start_dt: return []
    out = []; cur = start_dt
    while cur < end_dt:
        nxt = datetime(cur.year, cur.month, cur.day) + timedelta(days=1)
        seg_end = min(end_dt, nxt)
        out.append((pd.Timestamp(cur.date()), (seg_end - cur).total_seconds()))
        cur = seg_end
    return out

def build_timeseries(per_job: pd.DataFrame, period: str) -> pd.DataFrame:
    rows = []
    for _, r in per_job.iterrows():
        s, e = r.get("start_dt"), r.get("end_dt")
        if pd.isna(s) or pd.isna(e):
            continue
        for d, sec in split_job_into_days(s, e):
            rows.append((d, r["user"], (sec * r["billed_units"]) / 3600.0))
    if not rows: return pd.DataFrame(columns=["period","user","billed_hours"])
    daily = pd.DataFrame(rows, columns=["date","user","billed_hours"])
    if period == "weekly":
        week_start = daily["date"].apply(lambda d: d - timedelta(days=d.weekday()))
        daily = daily.assign(period=week_start)
    else:
        daily = daily.rename(columns={"date":"period"})
    ts = daily.groupby(["period","user"], as_index=False)["billed_hours"].sum()
    ts.sort_values(["period","user"], inplace=True)
    return ts

# ---------- squeue / sinfo ----------
def squeue_df(fields: list[str] = None) -> pd.DataFrame:
    # default format
    if fields is None:
        # JobID|User|Account|Partition|State|Time|TimeLimit|NNodes|NCPUS|GRES|Reason|Name
        fields = ["%i","%u","%a","%P","%T","%M","%l","%D","%C","%b","%r","%j"]
    fmt = "|".join(fields)
    out = run_cmd(["squeue","-a","-o",fmt,"--noheader"])
    cols = ["JobID","User","Account","Partition","State","Time","TimeLimit","NNodes","NCPUS","GRES","Reason","Name"]
    df = pd.read_csv(io.StringIO(out), sep="|", header=None, names=cols, dtype=str)
    return df.fillna("")

def sinfo_df() -> pd.DataFrame:
    # Partition|AVAIL|TIMELIMIT|NODES|STATE|CPUs|GRES
    fmt = "%P|%a|%l|%D|%t|%c|%G"
    out = run_cmd(["sinfo","-a","-o",fmt,"--noheader"])
    cols = ["Partition","Avail","TimeLimit","Nodes","State","CPUs","GRES"]
    df = pd.read_csv(io.StringIO(out), sep="|", header=None, names=cols, dtype=str)
    return df.fillna("")
