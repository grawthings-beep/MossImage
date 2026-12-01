"""Prepare JupyterLab independently of the Pod's GPU workloads."""
from contextlib import closing
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit


LAB_PACKAGE = "jupyterlab==4.6.6"


def lab_ready(host, port, require_login=False):
    # A listening socket alone may be a different service or a notebook without Lab.
    try:
        with closing(http.client.HTTPConnection(host, port, timeout=2)) as conn:
            conn.request("GET", "/api")
            response = conn.getresponse()
            if response.status != 200 or not json.loads(response.read(8192)).get("version"):
                return False
        with closing(http.client.HTTPConnection(host, port, timeout=2)) as conn:
            conn.request("GET", "/lab")
            response = conn.getresponse()
            if response.status in (302, 303, 307, 308):
                return urlsplit(response.getheader("Location", "")).path == "/login"
            return (not require_login and response.status == 200
                    and b"jupyter-config-data" in response.read(65536))
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False


def listening(host, port):
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def start_lab(command, workspace, bind, host, port, env, log):
    args = [*command, f"--ip={bind}", f"--port={port}", "--ServerApp.port_retries=0",
            "--ServerApp.allow_remote_access=True", "--ServerApp.base_url=/",
            "--ServerApp.default_url=/lab", f"--ServerApp.root_dir={workspace}",
            "--no-browser", "--allow-root"]
    pod_id = env.get("RUNPOD_POD_ID", "")
    if re.fullmatch(r"[a-z0-9]+", pod_id):
        # RunPod forwards an internal Host while the browser sends the public origin.
        args.extend([f"--ServerApp.allow_origin=https://{pod_id}-{port}.proxy.runpod.net",
                     "--IdentityProvider.cookie_name=moss-jupyter-login"])
    if env.get("MOSS_PASSWORD") or os.environ.get("JUPYTER_TOKEN"):
        # Jupyter otherwise writes the login token in its startup URLs.
        args.append("--ServerApp.log_level=WARN")
    proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 90
    while proc.poll() is None and time.monotonic() < deadline:
        if lab_ready(host, port, require_login=True):
            return proc
        time.sleep(0.5)
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    return None


def prepare(workspace, env_dir, host, port=8888):
    log_path = workspace / "jupyter-lab.log"
    if listening(host, port):
        for _ in range(10):
            if lab_ready(host, port):
                print(f"JupyterLab ready (existing) on HTTP {port} /lab", flush=True)
                return
            time.sleep(0.5)
        raise RuntimeError(f"Port {port} is occupied and /lab did not respond as JupyterLab")

    # A loopback-only service cannot be reached by the RunPod HTTP proxy.
    bind = host if host != "127.0.0.1" and listening("127.0.0.1", port) else "0.0.0.0"
    env = os.environ.copy()
    env["JUPYTER_TOKEN"] = env.get("MOSS_PASSWORD") or env.get("JUPYTER_TOKEN") or secrets.token_urlsafe(24)
    with log_path.open("a", encoding="utf-8") as log:
        print(f"Starting JupyterLab on HTTP {port}. Details: {log_path}", flush=True)
        print("\n--- JupyterLab startup ---", file=log, flush=True)
        system_lab = shutil.which("jupyter-lab")
        proc = None
        if system_lab or importlib.util.find_spec("jupyterlab"):
            command = [system_lab] if system_lab else [sys.executable, "-m", "jupyterlab"]
            try:
                proc = start_lab(command, workspace, bind, host, port, env, log)
            except OSError as error:
                print(error, file=log, flush=True)

        if proc is None:
            print("Preparing an isolated JupyterLab installation for this Pod.", flush=True)
            python = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if not python.is_file():
                subprocess.run([sys.executable, "-m", "venv", str(env_dir)], check=True,
                               stdout=log, stderr=subprocess.STDOUT)
            subprocess.run([str(python), "-m", "pip", "--disable-pip-version-check", "install", LAB_PACKAGE],
                           check=True, stdout=log, stderr=subprocess.STDOUT)
            proc = start_lab([str(python), "-m", "jupyterlab"], workspace, bind, host, port, env, log)
        if proc is None:
            raise RuntimeError("JupyterLab failed its startup check")
        print(f"JupyterLab ready on HTTP {port} /lab", flush=True)
        code = proc.wait()
        print(f"JupyterLab on HTTP {port} exited ({code}). See {log_path}", flush=True)


if __name__ == "__main__":
    workspace = Path("/workspace")
    try:
        try:
            host = socket.gethostbyname(socket.gethostname())
        except OSError:
            host = "127.0.0.1"
        prepare(workspace, Path.home() / ".local/share/moss-jupyter" / f"py{sys.version_info.major}.{sys.version_info.minor}", host)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"JupyterLab 8888 startup failed: {error}. See {workspace / 'jupyter-lab.log'}", file=sys.stderr)
        sys.exit(1)
