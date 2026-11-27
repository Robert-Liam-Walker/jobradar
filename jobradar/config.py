import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = ROOT / "data"
DEFAULT_SEARCH = "default"

# A "search" is one profile + prefilter + company list + database. The default
# search is config.yaml / companies.yaml / data/. Any other search NAME reads
# config.NAME.yaml, companies.NAME.yaml (falling back to companies.yaml) and
# keeps its rows in data/NAME/, so two searches never see each other's verdicts.
_active = {"search": os.environ.get("JOBRADAR_SEARCH") or DEFAULT_SEARCH}

DEFAULTS = {
    "inherit": False,           # non-default search: start from config.yaml instead of these defaults
    "profile": {"resume_pdf": "", "about": "", "preferences": ""},
    "prefilter": {
        "title_include": [],
        "title_exclude": [],
        "min_years_reject": 8,
        "locations_ok": ["remote", "united states", "usa", "us"],
        "locations_reject": [],
        "locations_only": False,      # true: a posting must match locations_ok (or locations_desc_ok in the text) or it is dropped
        "locations_desc_ok": [],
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
        "location_policy": "",       # replaces the location paragraph of the judge's system prompt
    },
    "sources": {
        "workday_queries": ["software engineer"], "workday_max_pages": 3,
        "workday_queries_light": ["engineer", "analyst", "support", "sales engineer", "graduate", "administrator"],
        "hn": True, "remotive": True, "remoteok": True,
        "usajobs": True,
        "usajobs_series": ["2210", "0854", "1550"],
        "usajobs_locations": [],
        "usajobs_max_pages": 5,
        "newgrad": True,
        "newgrad_feeds": ["newgrad", "intern2027", "intern2027b"],
        "neogov_max_pages": 60,
        "neogov_max_details": 120,
        "successfactors_max_pages": 20,
        "successfactors_max_details": 150,
    },
    "web": {"port": 8765},
}


def set_search(name: str | None) -> None:
    _active["search"] = name or DEFAULT_SEARCH


def search() -> str:
    return _active["search"]


def list_searches() -> list[str]:
    names = sorted(p.name[len("config."):-len(".yaml")] for p in ROOT.glob("config.*.yaml"))
    return [DEFAULT_SEARCH] + [n for n in names if n and n != DEFAULT_SEARCH]


def config_path(name: str | None = None) -> Path:
    name = name or search()
    if name == DEFAULT_SEARCH:
        return Path(os.environ.get("JOBRADAR_CONFIG", ROOT / "config.yaml"))
    return ROOT / f"config.{name}.yaml"


def data_dir(name: str | None = None) -> Path:
    name = name or search()
    return DATA_ROOT if name == DEFAULT_SEARCH else DATA_ROOT / name


def companies_path(name: str | None = None) -> Path:
    name = name or search()
    if name != DEFAULT_SEARCH:
        own = ROOT / f"companies.{name}.yaml"
        if own.exists():
            return own
    return ROOT / "companies.yaml"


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


def _read_yaml(p: Path) -> dict:
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def load_config(name: str | None = None) -> dict:
    load_dotenv()
    name = name or search()
    path = config_path(name)
    if name != DEFAULT_SEARCH and not path.exists():
        raise FileNotFoundError(f"no such search '{name}': expected {path}")
    cfg = _read_yaml(path)
    base = DEFAULTS
    if name != DEFAULT_SEARCH and cfg.get("inherit"):
        base = _merge(DEFAULTS, _read_yaml(config_path(DEFAULT_SEARCH)))
    out = _merge(base, cfg)
    out["search"] = name
    return out


def load_companies(name: str | None = None) -> dict:
    return _read_yaml(companies_path(name))


def save_companies(d: dict, name: str | None = None) -> None:
    name = name or search()
    p = ROOT / "companies.yaml" if name == DEFAULT_SEARCH else ROOT / f"companies.{name}.yaml"
    p.write_text(yaml.safe_dump(d, sort_keys=True, allow_unicode=True), encoding="utf-8")
