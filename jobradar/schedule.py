"""Nightly run via Windows Task Scheduler (schtasks)."""
import subprocess
import sys

from .config import ROOT

TASK = "JobRadarNightly"


def _run(args):
    r = subprocess.run(args, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def install(time_hhmm: str = "02:00") -> str:
    log = ROOT / "data" / "nightly.log"
    cmd = f'cmd /c cd /d "{ROOT}" && "{sys.executable}" -m jobradar run >> "{log}" 2>&1'
    code, out = _run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", time_hhmm, "/TN", TASK, "/TR", cmd])
    return out if code == 0 else f"schtasks failed ({code}): {out}"


def remove() -> str:
    return _run(["schtasks", "/Delete", "/F", "/TN", TASK])[1]


def status() -> str:
    code, out = _run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST", "/V"])
    return out if code == 0 else "not installed"
