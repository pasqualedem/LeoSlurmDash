# 🚀 LeoSlurmDash

A vibe-coded web app to monitor SLURM experiments and track account usage/billing for the Leonardo CINECA HPC cluster. Built with Python and the uv runtime — designed to be easy to launch via uv tools ✨

## 🔑 Key features
- 🔍 Live dashboard for SLURM job status and queue metrics  
- 💳 Per-account usage and billing reports  
- 📈 Historical charts and CSV export  
- ⚡ Lightweight, extendable — implemented in Python

## 🧾 Requirements
- 🐍 [Astral UV](https://docs.astral.sh/uv/) 
- 🔒 Access to Leonardo CINECA SLURM (credentials / read access as required)  

## ▶️ Running

The dashboard runs on a Leonardo **login node** and is viewed in the browser of
**your PC** through an SSH tunnel. It only listens on `127.0.0.1` of the login node.

### Option A: one command from your PC (recommended)
Requires [uv](https://docs.astral.sh/uv/) and an OpenSSH client on your PC, and
`uv` installed on Leonardo. Run **on your PC**:
```
uvx --from git+https://github.com/pasqualedem/LeoSlurmDash leodash-connect <user>@login.leonardo.cineca.it
```
It connects to Leonardo, starts the dashboard on the login node it lands on,
forwards the port and opens your browser. `Ctrl+C` stops everything.

Useful flags: `--local-port 8501` (fixed local port), `--no-browser`,
`--repo git+https://github.com/<fork>/LeoSlurmDash@<branch>`,
`--remote-cmd 'cd ~/LeoSlurmDash && uv run main.py --port {port} --no-hint'` (use a local clone).

### Option B: start it on the login node
```
uvx --from git+https://github.com/pasqualedem/LeoSlurmDash leoslurmdash
```
or from a clone:
```
git clone https://github.com/pasqualedem/LeoSlurmDash.git
cd LeoSlurmDash
uv run main.py
```
It picks a free port and prints the exact command to run **on your PC**, e.g.
```
ssh -N -L 37013:localhost:37013 -J <user>@login.leonardo.cineca.it <user>@login01.leonardo.local
```
then open `http://localhost:37013`. With VS Code Remote-SSH the port is forwarded automatically.
Options: `--port N`, `--no-hint`. (`app` still works as a deprecated alias of `leoslurmdash`.)

> ⚠️ Streamlit has no authentication: other users on the same login node could reach
> `127.0.0.1:<port>` while it runs (including the Billing page of your accounts).
> Stop it when you are done.

## 🛠 Development
- ✨ Contributions: fork, branch, PR.  
- 🔧 Open to issues, feature requests, and extensions.

## 📬 Contact
For issues or feature requests, open an issue on the repository: https://github.com/pasqualedem/LeoSlurmDash
