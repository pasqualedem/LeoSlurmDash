"""Server-side launcher: run this on a Leonardo login node.

Starts Streamlit bound to 127.0.0.1 on a free port and prints the exact SSH
command to run on your own PC to open the dashboard in your local browser.
"""

import argparse
import getpass
import socket
import subprocess
import sys
from pathlib import Path

DEFAULT_GATEWAY = "login.leonardo.cineca.it"
EXIT_PORT_BUSY = 3


def find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
        return True


def print_tunnel_hint(port: int, gateway: str) -> None:
    user = getpass.getuser()
    node = socket.gethostname()
    print(
        "\n"
        "============================================================\n"
        f" LeoSlurmDash running on {node}, port {port} (localhost only)\n"
        "\n"
        " On YOUR PC run:\n"
        f"   ssh -N -L {port}:localhost:{port} -J {user}@{gateway} {user}@{node}\n"
        f" then open http://localhost:{port}\n"
        "\n"
        " Or next time do everything from your PC in one command:\n"
        f"   uvx --from git+https://github.com/pasqualedem/LeoSlurmDash leodash-connect {user}@{gateway}\n"
        "============================================================\n",
        flush=True,
    )


def launch(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="leoslurmdash", description=__doc__)
    parser.add_argument("--port", type=int, default=0,
                        help="Port to listen on (default: pick a free one).")
    parser.add_argument("--address", default="127.0.0.1",
                        help="Bind address (default: 127.0.0.1, not reachable by other nodes).")
    parser.add_argument("--gateway", default=DEFAULT_GATEWAY,
                        help="SSH gateway shown in the tunnel hint.")
    parser.add_argument("--no-hint", action="store_true",
                        help="Do not print the SSH tunnel instructions.")
    args = parser.parse_args(argv)

    if args.port:
        if not port_is_free(args.port, args.address):
            print(f"Port {args.port} is already in use on {socket.gethostname()}.", file=sys.stderr)
            sys.exit(EXIT_PORT_BUSY)
        port = args.port
    else:
        port = find_free_port(args.address)

    if not args.no_hint:
        print_tunnel_hint(port, args.gateway)

    app_path = Path(__file__).parent / "app.py"
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(app_path),
        "--server.address", args.address,
        "--server.port", str(port),
        "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
    ]
    try:
        sys.exit(subprocess.run(cmd).returncode)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    launch()
