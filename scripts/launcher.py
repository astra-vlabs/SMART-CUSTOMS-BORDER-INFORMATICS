"""Launcher behind start.bat: one-time setup, then start the Customs Command Dashboard.

start.bat finds (or installs) Python and creates .venv, then runs this file with the
venv's Python. Only the standard library is used until the dependencies are confirmed.

Steps, each of which re-checks its own outcome so a failed first run resumes rather
than being mistaken for a finished one:
  1. environment  - Python version, running inside .venv
  2. packages     - pip install -r requirements.txt when the venv is new, the file changed,
                    or a package is missing; then an import smoke test
  3. data         - build artifacts/snapshot.json when missing, unreadable, or older than
                    the model code (the project has no database; this file is its store)
  4. server       - pick a free port, start uvicorn, wait until healthy, open the browser

Setup state lives in .venv/customs-setup.json; start.bat --reset starts over.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
STAMP = VENV / "customs-setup.json"
REQUIREMENTS = ROOT / "requirements.txt"
SNAPSHOT = ROOT / "artifacts" / "snapshot.json"
LOG_DIR = ROOT / "logs"
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_SEARCH = 20
MIN_PYTHON = (3, 10)
NEWEST_TESTED_PYTHON = (3, 13)
STARTUP_TIMEOUT_S = 120
# Import names (not distribution names) the system needs at runtime.
REQUIRED_MODULES = [
    "numpy", "pandas", "sklearn", "lightgbm", "shap", "lifelines", "statsmodels", "networkx", "fastapi", "uvicorn",
]
SNAPSHOT_KEYS = {"meta", "summary", "queue", "details", "traffic", "models", "quality", "drift"}
# Windows exit codes that just mean "stopped with Ctrl+C".
CTRL_C_EXIT_CODES = {0, 1, 3221225786, -1073741510}


class LaunchError(Exception):
    def __init__(self, title: str, fix: list[str] | None = None, detail: list[str] | None = None, log: str | None = None):
        super().__init__(title)
        self.title, self.fix, self.detail, self.log = title, fix or [], detail or [], log


# ---------------------------------------------------------------------------- output
class Console:
    def __init__(self) -> None:
        LOG_DIR.mkdir(exist_ok=True)
        path = LOG_DIR / "launcher.log"
        if path.exists() and path.stat().st_size > 2_000_000:
            path.replace(path.with_suffix(".log.1"))
        self._log = open(path, "a", encoding="utf-8")
        self._log.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S}  {' '.join(sys.argv)}\n")
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(errors="replace")
            except (AttributeError, ValueError):
                pass

    def say(self, msg: str = "") -> None:
        print(msg, flush=True)
        self._log.write(msg + "\n")
        self._log.flush()

    def step(self, n: int, total: int, text: str) -> None:
        self.say(f"\n[{n}/{total}] {text}")

    def ok(self, text: str) -> None:
        self.say(f"      OK  {text}")

    def info(self, text: str) -> None:
        self.say(f"      ..  {text}")

    def warn(self, text: str) -> None:
        self.say(f"      !!  {text}")

    def error(self, err: LaunchError) -> None:
        bar = "=" * 72
        self.say(f"\n{bar}\n ERROR: {err.title}\n{bar}")
        if err.detail:
            self.say(" Last output:")
            for line in err.detail:
                self.say(f"   | {line}")
        if err.fix:
            self.say("\n How to fix:")
            for i, line in enumerate(err.fix, 1):
                self.say(f"   {i}. {line}")
        self.say(f"\n Full details: {err.log or LOG_DIR / 'launcher.log'}\n{bar}")


con: Console


def child_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env


def run_logged(cmd: list, log_name: str, show=lambda line: True) -> tuple[int, list[str]]:
    """Run ``cmd`` from the project root, teeing selected lines to the console and all to logs/<log_name>."""
    tail: deque[str] = deque(maxlen=40)
    with open(LOG_DIR / log_name, "a", encoding="utf-8") as log:
        log.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S}  {' '.join(map(str, cmd))}\n")
        try:
            proc = subprocess.Popen(
                [str(c) for c in cmd], cwd=ROOT, env=child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
        except OSError as exc:
            return 1, [f"Could not start {cmd[0]}: {exc}"]
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            log.write(line + "\n")
            tail.append(line)
            if line.strip() and show(line):
                con.say(f"          {line}")
        return proc.wait(), list(tail)


# ---------------------------------------------------------------------------- state
def load_stamp() -> dict:
    try:
        return json.loads(STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_stamp(stamp: dict) -> None:
    tmp = STAMP.with_suffix(".tmp")
    tmp.write_text(json.dumps(stamp, indent=2), encoding="utf-8")
    os.replace(tmp, STAMP)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def python_id() -> str:
    return f"{sys.version.split()[0]} {sys.executable}"


# ---------------------------------------------------------------------------- step 1
def check_environment() -> None:
    v = sys.version_info[:2]
    if v < MIN_PYTHON:
        raise LaunchError(
            f"Python {v[0]}.{v[1]} is too old (3.10 or newer is required)",
            fix=["Install Python 3.13 from https://www.python.org/downloads/", "Run start.bat --reset"],
        )
    if sys.prefix == sys.base_prefix:
        raise LaunchError(
            "The launcher must run inside the project's virtual environment",
            fix=["Start the system by double-clicking start.bat instead of running launcher.py directly"],
        )
    for needed in (REQUIREMENTS, ROOT / "customs" / "api.py", ROOT / "web" / "index.html"):
        if not needed.exists():
            raise LaunchError(
                f"Project file missing: {needed.relative_to(ROOT)}",
                fix=["Make sure start.bat sits in the project folder next to customs\\, web\\ and requirements.txt"],
            )
    con.ok(f"Python {sys.version.split()[0]} in {VENV.name}")
    if v > NEWEST_TESTED_PYTHON:
        con.warn(f"Python {v[0]}.{v[1]} is newer than the tested 3.13; if package install fails, install 3.13 and run start.bat --reset")


# ---------------------------------------------------------------------------- step 2
def ensure_packages(stamp: dict, reinstall: bool) -> bool:
    """Install requirements when needed. Returns True if anything was (re)installed."""
    req_hash = file_sha256(REQUIREMENTS)
    missing = [m for m in REQUIRED_MODULES if importlib.util.find_spec(m) is None]
    reasons = []
    if reinstall:
        reasons.append("--reinstall requested")
    elif not stamp.get("requirements_sha256"):
        reasons.append("first run")
    elif stamp["requirements_sha256"] != req_hash:
        reasons.append("requirements.txt changed")
    if stamp.get("python") and stamp["python"] != python_id():
        reasons.append("Python was upgraded or moved")
    if missing:
        reasons.append("missing: " + ", ".join(missing))
    if not reasons and not stamp.get("packages_verified"):
        reasons.append("the previous setup did not finish")

    if not reasons:
        con.ok(f"all {len(REQUIRED_MODULES)} required packages present (last installed {stamp.get('packages_installed_at', '?')})")
        return False

    con.info(f"installing packages ({'; '.join(reasons)}).")
    if missing or reinstall:
        con.info("This downloads ~400 MB and can take several minutes.")
    cmd = [sys.executable, "-m", "pip", "install", "-r", REQUIREMENTS, "--retries", "10", "--timeout", "60",
           "--progress-bar", "off"]
    if reinstall:
        cmd.append("--force-reinstall")
    interesting = re.compile(r"^(Collecting|Downloading|Installing collected|Successfully|ERROR|error:|WARNING: Retrying)")
    installed: list[str] = []

    def show(line: str) -> bool:
        if line.startswith("Successfully installed"):
            installed.append(line)
        return bool(interesting.match(line.strip()))

    rc, tail = run_logged(cmd, "setup.log", show=show)
    if rc != 0:
        raise LaunchError("Installing the Python packages failed", fix=pip_fixes(tail), detail=tail[-12:],
                          log=str(LOG_DIR / "setup.log"))

    # Import smoke test in a fresh interpreter: catches broken wheels and missing native DLLs.
    con.info("verifying the installed packages import cleanly...")
    rc, tail = run_logged([sys.executable, "-c", "import " + ", ".join(REQUIRED_MODULES)], "setup.log")
    if rc != 0:
        raise LaunchError("The packages installed but failed to import", fix=import_fixes(tail), detail=tail[-12:],
                          log=str(LOG_DIR / "setup.log"))

    stamp.update(requirements_sha256=req_hash, python=python_id(), packages_verified=True)
    if installed or "packages_installed_at" not in stamp:
        stamp["packages_installed_at"] = f"{datetime.now():%Y-%m-%d %H:%M}"
    save_stamp(stamp)  # saved now so a later failure does not repeat the download
    if installed:
        con.ok("packages installed and verified")
        return True
    con.ok("packages were already installed - verified")
    return False


def pip_fixes(tail: list[str]) -> list[str]:
    text = "\n".join(tail)
    if re.search(r"ReadTimeout|ConnectTimeout|ConnectionError|NewConnectionError|getaddrinfo|Could not fetch URL|ProxyError",
                 text):
        return ["Check your internet connection (packages are downloaded from pypi.org)",
                "Behind a proxy? Set it first, e.g.  set HTTPS_PROXY=http://proxy:port  then run start.bat again",
                "Run start.bat again - finished downloads are cached, so it resumes"]
    if re.search(r"No matching distribution|Could not find a version", text):
        return [f"A package has no build for Python {sys.version.split()[0]} - install Python 3.13",
                "Then run start.bat --reset"]
    if re.search(r"Access is denied|PermissionError|WinError 5|WinError 32", text):
        return ["A file in .venv is locked - close any other Customs Command window or Python process",
                "Then run start.bat again (or start.bat --reset if it keeps failing)"]
    if re.search(r"No space left|WinError 112", text):
        return ["Free up disk space (about 1.5 GB is needed), then run start.bat again"]
    return ["Run start.bat again (temporary download errors usually clear on retry)",
            "If it keeps failing, run start.bat --reset to rebuild the environment from scratch"]


def import_fixes(tail: list[str]) -> list[str]:
    text = "\n".join(tail)
    if re.search(r"DLL load failed|WinError 126|lib_lightgbm|vcomp140|MSVCP140", text):
        return ["Install the Microsoft Visual C++ Redistributable (x64):",
                "   winget install Microsoft.VCRedist.2015+.x64   or   https://aka.ms/vs/17/release/vc_redist.x64.exe",
                "Then run start.bat again"]
    return ["Run start.bat --reinstall to reinstall the packages",
            "If that fails, run start.bat --reset to rebuild the environment from scratch"]


# ---------------------------------------------------------------------------- step 3
def snapshot_problem() -> str | None:
    try:
        data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except OSError as exc:
        return f"cannot be read ({exc.strerror or exc})"
    except ValueError:
        return "is not valid JSON"
    if not isinstance(data, dict) or not SNAPSHOT_KEYS <= data.keys():
        return "is missing sections (built by an older version)"
    if not isinstance(data.get("queue"), list):
        return "has no declaration queue"
    return None


def newest_model_source() -> Path:
    # api.py only serves the snapshot, so editing it never makes the data stale.
    sources = [p for p in (ROOT / "customs").rglob("*.py") if p.name != "api.py"]
    return max(sources, key=lambda p: p.stat().st_mtime)


def ensure_data(rebuild: bool, packages_changed: bool) -> bool:
    """Make sure a usable snapshot exists. Returns True if it was rebuilt this run."""
    usable = SNAPSHOT.exists() and snapshot_problem() is None
    if rebuild:
        reason = "--rebuild-data requested"
    elif not SNAPSHOT.exists():
        reason = "no data snapshot yet"
    elif not usable:
        reason = f"existing snapshot {snapshot_problem()}"
    elif packages_changed:
        reason = "packages changed"
    else:
        newest = newest_model_source()
        stale = newest.stat().st_mtime > SNAPSHOT.stat().st_mtime
        reason = f"model code changed ({newest.relative_to(ROOT)})" if stale else None

    if reason is None:
        built = datetime.fromtimestamp(SNAPSHOT.stat().st_mtime)
        con.ok(f"data snapshot up to date (built {built:%Y-%m-%d %H:%M})")
        return False

    con.info(f"building the data snapshot: {reason}. This trains all three models (~30 s).")
    started = time.monotonic()
    rc, tail = run_logged([sys.executable, "-m", "customs.pipeline"], "pipeline.log",
                          show=lambda line: bool(re.match(r"^\d/\d ", line)))
    problem = snapshot_problem() if SNAPSHOT.exists() else "was not created"
    if rc == 0 and problem is None:
        con.ok(f"data snapshot built in {time.monotonic() - started:.0f} s")
        return True

    detail = tail[-12:] if rc != 0 else [f"artifacts/snapshot.json {problem}"]
    if usable and not rebuild:
        # Keep the system usable: serve the previous good snapshot and retry the build next launch.
        con.warn("rebuilding the data snapshot failed - continuing with the previous snapshot")
        for line in detail[-5:]:
            con.warn(f"   {line}")
        con.warn(f"see {LOG_DIR / 'pipeline.log'}; the build will be retried on the next start")
        return False
    raise LaunchError(
        "Building the data snapshot failed",
        fix=["Read the error above - if you changed code in customs\\, that change is the likely cause",
             "Run the tests to locate it:  .venv\\Scripts\\python -m pytest -q",
             "Low on memory? Close other programs and run start.bat again"],
        detail=detail, log=str(LOG_DIR / "pipeline.log"),
    )


# ---------------------------------------------------------------------------- step 4
_no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send localhost via a proxy


def is_our_server(port: int) -> bool:
    try:
        with _no_proxy.open(f"http://{HOST}:{port}/api/overview", timeout=2) as resp:
            return resp.status == 200 and "post" in json.loads(resp.read()).get("meta", {})
    except Exception:
        return False


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        if s.connect_ex((HOST, port)) == 0:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
        except OSError:
            return True
    return False


def choose_port(requested: int, explicit: bool) -> tuple[int, bool]:
    """Return (port, already_running)."""
    if not port_in_use(requested):
        return requested, False
    if is_our_server(requested):
        return requested, True
    if explicit:
        raise LaunchError(f"Port {requested} is already used by another program",
                          fix=[f"Close the program using port {requested}, or pick another port: start.bat --port {requested + 1}"])
    for port in range(requested + 1, requested + PORT_SEARCH):
        if not port_in_use(port):
            con.warn(f"port {requested} is used by another program - using {port} instead")
            return port, False
    raise LaunchError(f"No free port between {requested} and {requested + PORT_SEARCH - 1}",
                      fix=["Close some programs, or choose a port explicitly: start.bat --port 9000"])


def serve(port: int, open_browser: bool) -> int:
    url = f"http://{HOST}:{port}/"
    cmd = [sys.executable, "-m", "uvicorn", "customs.api:app", "--host", HOST, "--port", str(port), "--no-access-log"]
    log = open(LOG_DIR / "server.log", "a", encoding="utf-8")
    log.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S}  port {port}\n")
    try:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
    except OSError as exc:
        raise LaunchError(f"Could not start the web server: {exc}", fix=["Run start.bat --reinstall"])
    tail: deque[str] = deque(maxlen=40)

    def pump() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            log.write(line + "\n")
            log.flush()
            tail.append(line)
            print(f"   server | {line}", flush=True)

    threading.Thread(target=pump, daemon=True).start()

    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while not is_our_server(port):
            if proc.poll() is not None:
                time.sleep(0.3)  # let the pump thread drain the last lines
                raise LaunchError("The web server stopped while starting", detail=list(tail)[-12:],
                                  fix=["Read the server output above",
                                       "If the data looks corrupt, run start.bat --rebuild-data",
                                       "If a package is broken, run start.bat --reinstall"],
                                  log=str(LOG_DIR / "server.log"))
            if time.monotonic() > deadline:
                stop(proc)
                raise LaunchError(f"The web server did not respond within {STARTUP_TIMEOUT_S} s",
                                  detail=list(tail)[-12:], fix=["Close other programs to free memory, then try again"],
                                  log=str(LOG_DIR / "server.log"))
            time.sleep(0.5)

        bar = "-" * 72
        con.say(f"\n{bar}\n  Customs Command is running\n\n"
                f"  Dashboard : {url}\n  API docs  : {url}docs\n  Logs      : {LOG_DIR}\n\n"
                f"  Keep this window open while you use the dashboard.\n  Press Ctrl+C to stop.\n{bar}\n")
        if open_browser:
            try:
                webbrowser.open(url)
            except Exception:
                con.warn(f"could not open a browser automatically - open {url} yourself")

        while True:
            try:
                rc = proc.wait(timeout=0.5)  # short waits keep Ctrl+C responsive on Windows
                break
            except subprocess.TimeoutExpired:
                continue
        if rc not in CTRL_C_EXIT_CODES:
            raise LaunchError(f"The web server exited unexpectedly (code {rc})", detail=list(tail)[-12:],
                              fix=["Run start.bat again"], log=str(LOG_DIR / "server.log"))
        con.say("Server stopped.")
        return 0
    except KeyboardInterrupt:
        con.say("\nStopping the server...")
        stop(proc)
        con.say("Server stopped.")
        return 0
    finally:
        if proc.poll() is None:
            stop(proc)
        log.close()


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


# ---------------------------------------------------------------------------- main
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="start.bat", description="Set up (first run) and launch Customs Command.")
    env_port = os.environ.get("CUSTOMS_PORT")
    p.add_argument("--port", type=int, default=None, help=f"port to serve on (default {DEFAULT_PORT}, or CUSTOMS_PORT)")
    p.add_argument("--no-browser", action="store_true", help="do not open the dashboard in a browser")
    p.add_argument("--rebuild-data", action="store_true", help="retrain the models and rebuild the data snapshot")
    p.add_argument("--reinstall", action="store_true", help="force-reinstall all Python packages")
    p.add_argument("--setup-only", action="store_true", help="run setup checks, then exit without starting the server")
    p.add_argument("--reset", action="store_true", help="(handled by start.bat) delete .venv and data, set up again")
    args = p.parse_args(argv)
    args.explicit_port = args.port is not None or bool(env_port)
    if args.port is None:
        try:
            args.port = int(env_port) if env_port else DEFAULT_PORT
        except ValueError:
            p.error(f"CUSTOMS_PORT must be a number, got {env_port!r}")
    if not 1 <= args.port <= 65535:
        p.error(f"--port must be between 1 and 65535, got {args.port}")
    return args


def main(argv: list[str] | None = None) -> int:
    global con
    args = parse_args(argv)
    con = Console()
    con.say("Customs Command - Beitbridge   (setup + launch)")
    stamp = load_stamp()
    first_run = not stamp.get("setup_completed_at")
    try:
        con.step(1, 4, "Checking the environment")
        check_environment()

        con.step(2, 4, "Checking Python packages")
        changed = ensure_packages(stamp, args.reinstall)

        con.step(3, 4, "Checking the data snapshot")
        rebuilt = ensure_data(args.rebuild_data, changed)

        if first_run:
            stamp["setup_completed_at"] = f"{datetime.now():%Y-%m-%d %H:%M}"
            save_stamp(stamp)
            con.say("\nFirst-time setup complete. Later starts skip straight to launching.")

        if args.setup_only:
            con.say("\nSetup is complete (--setup-only: not starting the server).")
            return 0

        con.step(4, 4, "Starting the dashboard")
        port, running = choose_port(args.port, args.explicit_port)
        if running:
            url = f"http://{HOST}:{port}/"
            con.ok(f"Customs Command is already running at {url}")
            if rebuilt:
                con.warn("that server still shows the previous data - stop it with Ctrl+C in its window,")
                con.warn("then run start.bat again to load the new snapshot")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        return serve(port, not args.no_browser)
    except LaunchError as err:
        con.error(err)
        return 1
    except KeyboardInterrupt:
        con.say("\nCancelled. Run start.bat again to continue setup where it stopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
