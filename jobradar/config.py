import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("JOBRADAR_CONFIG", ROOT / "config.yaml"))
COMPANIES_PATH = ROOT / "companies.yaml"
DATA_DIR = ROOT / "data"

DEFAULTS = {
    "profile": {"resume_pdf": "", "about": "", "preferences": ""},
    "prefilter": {
        "title_include": [],
        "title_exclude": [],
        "min_years_reject": 8,
        "locations_ok": ["remote", "united states", "usa", "us"],
        "locations_reject": [],
        "require_location_match": True,
        "reject_non_us": True,
        "keywords_bonus": [],
        "min_score": 40,
        "max_age_days": 45,
    },
    "judge": {
        "backend": "claude-cli",     # claude-cli | anthropic-api
        "cli_model": "opus",
        "cli_effort": "low",
        "api_model": "claude-opus-5",
        "batch_size": 6,
        "parallel": 2,
        "max_per_run": 120,
        "max_description_chars": 7000,
    },
    "sources": {
        "workday_queries": ["software engineer"], "workday_max_pages": 3,
        "hn": True, "remotive": True, "remoteok": True,
        "usajobs": True,
        "usajobs_series": ["2210", "0854", "1550"],
        "usajobs_locations": [],
        "usajobs_max_pages": 5,
        "newgrad": True,
        "newgrad_feeds": ["newgrad", "intern2027", "intern2027b"],
    },
    "web": {"port": 8765},
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load_dotenv() -> None:
    """Read ROOT/.env into os.environ (API keys live there; it is git-ignored).
    Real environment variables always win."""
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_config() -> dict:
    load_dotenv()
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
    return _merge(DEFAULTS, cfg)


def load_companies() -> dict:
    if not COMPANIES_PATH.exists():
        return {}
    return yaml.safe_load(COMPANIES_PATH.read_text(encoding="utf-8")) or {}


def save_companies(d: dict) -> None:
    COMPANIES_PATH.write_text(yaml.safe_dump(d, sort_keys=True, allow_unicode=True), encoding="utf-8")
