"""Nightly run via Windows Task Scheduler (schtasks). One task per search."""
import subprocess
import sys

from . import config
from .config import ROOT


def _run(args):
    r = subprocess.run(args, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def task_name() -> str:
    s = config.search()
    return "JobRadarNightly" if s == config.DEFAULT_SEARCH else f"JobRadarNightly-{s}"


def install(time_hhmm: str = "02:00") -> str:
    log = config.data_dir() / "nightly.log"
    flag = "" if config.search() == config.DEFAULT_SEARCH else f" --search {config.search()}"
    cmd = f'cmd /c cd /d "{ROOT}" && "{sys.executable}" -m jobradar{flag} run >> "{log}" 2>&1'
    code, out = _run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", time_hhmm, "/TN", task_name(), "/TR", cmd])
    return out if code == 0 else f"schtasks failed ({code}): {out}"


def remove() -> str:
    return _run(["schtasks", "/Delete", "/F", "/TN", task_name()])[1]


def status() -> str:
    code, out = _run(["schtasks", "/Query", "/TN", task_name(), "/FO", "LIST", "/V"])
    return out if code == 0 else "not installed"
