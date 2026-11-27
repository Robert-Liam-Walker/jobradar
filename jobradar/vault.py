import json
import os
from pathlib import Path

from .config import ROOT

KEY_FILE = ROOT / ".vault.key"
VAULT_DIR = ROOT / "vault"
FILES = {
    "applicant.yaml": ROOT / "applicant.yaml",
    "env": ROOT / ".env",
    "workday_accounts.json": ROOT / "data" / "apply" / "workday_accounts.json",
}


def _fernet(create: bool = False):
    from cryptography.fernet import Fernet
    key = os.environ.get("JOBRADAR_VAULT_KEY") or (KEY_FILE.read_text().strip() if KEY_FILE.exists() else "")
    if not key:
        if not create:
            raise SystemExit(f"no vault key: put it in {KEY_FILE} or JOBRADAR_VAULT_KEY")
        key = Fernet.generate_key().decode()
        KEY_FILE.write_text(key + "\n")
        try:
            KEY_FILE.chmod(0o600)
        except OSError:
            pass
    return Fernet(key.encode())


def lock() -> list[str]:
    f = _fernet(create=True)
    VAULT_DIR.mkdir(exist_ok=True)
    done = []
    for name, src in FILES.items():
        if src.exists():
            (VAULT_DIR / f"{name}.enc").write_bytes(f.encrypt(src.read_bytes()))
            done.append(name)
    return done


def _merge_env(old: str, new: str) -> str:
    keys = {l.split("=", 1)[0].strip() for l in old.splitlines() if "=" in l and not l.strip().startswith("#")}
    extra = [l for l in new.splitlines() if "=" in l and l.split("=", 1)[0].strip() not in keys]
    return old.rstrip("\n") + ("\n" if old.strip() else "") + "\n".join(extra) + ("\n" if extra else "")


def unlock() -> list[str]:
    f = _fernet()
    done = []
    for name, dst in FILES.items():
        enc = VAULT_DIR / f"{name}.enc"
        if not enc.exists():
            continue
        data = f.decrypt(enc.read_bytes()).decode("utf-8")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if name == "env" and dst.exists():
            data = _merge_env(dst.read_text(encoding="utf-8"), data)
        elif name.endswith(".json") and dst.exists():
            cur = json.loads(dst.read_text(encoding="utf-8") or "{}")
            data = json.dumps({**json.loads(data), **cur}, indent=1)
        dst.write_text(data, encoding="utf-8")
        done.append(name)
    return done
