"""Unattended loop: fetch + prefilter + judge, then apply, then sleep, forever.

Plain Python. Each step is a separate `python -m jobradar ...` process, so a
crash, a timeout or a form that needs a human never stops the loop: the step
is logged and the next one runs. Anything that needs you (captcha, essay
question, login) is recorded as held in data/apply/held.md and skipped.

    python autopilot.py                     # loop forever, defaults below
    python autopilot.py --once              # one cycle, then exit
    python autopilot.py --apply 15 --judge 150 --sleep 3600

Stop it by creating data/autopilot.stop (checked between steps) or by closing
the window. Log: data/autopilot.log.
"""
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LOG = DATA / "autopilot.log"
STOP = DATA / "autopilot.stop"
LOCK = DATA / "autopilot.lock"


def log(msg: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def step(name: str, args: list[str], timeout: int) -> None:
    """Run one jobradar command. Never raises: a failure is logged and the loop goes on."""
    log(f"START {name}: jobradar {' '.join(args)}")
    t0 = time.time()
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            r = subprocess.run([sys.executable, "-m", "jobradar", *args], cwd=ROOT, stdout=f,
                               stderr=subprocess.STDOUT, timeout=timeout,
                               env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
        log(f"END   {name}: exit {r.returncode} after {time.time() - t0:.0f}s")
    except subprocess.TimeoutExpired:
        log(f"END   {name}: killed after {timeout}s timeout")
    except Exception as e:  # noqa: BLE001 - the loop must survive anything
        log(f"END   {name}: error {e!r}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", type=int, default=15, help="applications per cycle")
    ap.add_argument("--judge", type=int, default=150, help="postings judged per cycle")
    ap.add_argument("--sleep", type=int, default=3600, help="seconds between cycles")
    ap.add_argument("--once", action="store_true", help="run one cycle and exit")
    ap.add_argument("--no-fetch", action="store_true", help="skip fetch/judge, only apply")
    a = ap.parse_args()

    DATA.mkdir(exist_ok=True)
    STOP.unlink(missing_ok=True)
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 6 * 3600:
        sys.exit(f"another autopilot looks active ({LOCK}); delete the file if it is not")
    try:
        n = 0
        while not STOP.exists():
            n += 1
            LOCK.write_text(str(datetime.now()), encoding="utf-8")
            log(f"=== cycle {n} ===")
            if not a.no_fetch:
                step("run", ["run", "--limit", str(a.judge)], timeout=4 * 3600)
            if STOP.exists():
                break
            LOCK.write_text(str(datetime.now()), encoding="utf-8")
            step("apply", ["apply", "--limit", str(a.apply)], timeout=3 * 3600)
            if a.once:
                break
            log(f"sleeping {a.sleep}s")
            for _ in range(a.sleep // 10):
                if STOP.exists():
                    break
                time.sleep(10)
        log("stopped")
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
