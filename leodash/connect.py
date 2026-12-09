"""Client-side launcher: run this on YOUR PC (Linux, macOS or Windows).

Opens an SSH session to Leonardo, starts LeoSlurmDash on the login node it
lands on, forwards its port over the same connection and opens the dashboard
in your local browser. Ctrl+C stops both the tunnel and the remote app.

Requires only the OpenSSH client and working Leonardo credentials
(e.g. the smallstep certificate loaded in your ssh-agent).
"""

import argparse
import random
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

DEFAULT_REPO = "git+https://github.com/pasqualedem/LeoSlurmDash"
EXIT_PORT_BUSY = 3  # keep in sync with leodash.launch
MAX_ATTEMPTS = 5


def find_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_and_open(url: str, stop: threading.Event, timeout: float, open_browser: bool) -> None:
    """Poll Streamlit's health endpoint through the tunnel, then open the browser."""
    deadline = time.monotonic() + timeout
    while not stop.is_set() and time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    print(f"\n>>> LeoSlurmDash is ready: {url}\n", flush=True)
                    if open_browser:
                        webbrowser.open(url)
                    return
        except Exception:
            pass
        stop.wait(1.0)
    if not stop.is_set():
        print(f"\n>>> Dashboard not reachable after {timeout:.0f}s; try {url} manually.\n", flush=True)


def build_remote_cmd(args: argparse.Namespace, remote_port: int) -> str:
    if args.remote_cmd:
        inner = args.remote_cmd.format(port=remote_port)
    else:
        inner = (f"uvx --from {shlex.quote(args.repo)} leoslurmdash "
                 f"--port {remote_port} --no-hint")
    # Login shell so that ~/.local/bin (where uv/uvx live) is on PATH.
    return f"bash -lc {shlex.quote(inner)}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="leodash-connect", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("destination",
                        help="SSH destination, e.g. user@login.leonardo.cineca.it or a ~/.ssh/config alias.")
    parser.add_argument("--local-port", type=int, default=0,
                        help="Port on your PC (default: pick a free one).")
    parser.add_argument("--repo", default=DEFAULT_REPO,
                        help="uvx --from source used on the cluster (append @branch to test a branch).")
    parser.add_argument("--remote-cmd", default=None,
                        help="Custom remote command; '{port}' is replaced with the remote port. "
                             "E.g. 'cd ~/LeoSlurmDash && uv run main.py --port {port} --no-hint'.")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically.")
    parser.add_argument("--timeout", type=float, default=300,
                        help="Seconds to wait for the app to come up (first uvx run installs deps).")
    parser.add_argument("--ssh-option", "-o", action="append", default=[],
                        help="Extra ssh -o option (repeatable).")
    args = parser.parse_args(argv)

    local_port = args.local_port or find_free_local_port()
    url = f"http://localhost:{local_port}"

    for attempt in range(1, MAX_ATTEMPTS + 1):
        remote_port = random.randint(20000, 40000)
        cmd = ["ssh", "-t",
               "-o", "ExitOnForwardFailure=yes",
               "-o", "ServerAliveInterval=30",
               "-L", f"{local_port}:127.0.0.1:{remote_port}"]
        for opt in args.ssh_option:
            cmd += ["-o", opt]
        cmd += [args.destination, build_remote_cmd(args, remote_port)]

        print(f"[leodash-connect] {args.destination}: remote port {remote_port} -> {url}", flush=True)
        stop = threading.Event()
        watcher = threading.Thread(target=wait_and_open,
                                   args=(url, stop, args.timeout, not args.no_browser),
                                   daemon=True)
        watcher.start()
        try:
            rc = subprocess.run(cmd).returncode
        except KeyboardInterrupt:
            rc = 0
        except FileNotFoundError:
            sys.exit("ssh client not found: install OpenSSH and make sure 'ssh' is on PATH.")
        finally:
            stop.set()

        if rc == EXIT_PORT_BUSY and attempt < MAX_ATTEMPTS:
            print("[leodash-connect] remote port busy, retrying with another one...", flush=True)
            continue
        sys.exit(rc)


if __name__ == "__main__":
    main()
