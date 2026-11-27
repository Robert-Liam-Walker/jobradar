"""Candidate profile: resume text (extracted from the PDF and cached) plus the
free-text about/preferences from config.yaml."""
import hashlib
from pathlib import Path

from . import config


def _resolve(pdf_path) -> Path:
    """resume_pdf may be one path or a list of candidates (one per machine);
    the first that exists wins."""
    cands = pdf_path if isinstance(pdf_path, list) else [pdf_path]
    cands = [Path(str(c)).expanduser() for c in cands if c]
    for p in cands:
        if p.exists():
            return p
    raise FileNotFoundError("resume not found: " + ", ".join(str(p) for p in cands))


def resume_text(pdf_path) -> str:
    p = _resolve(pdf_path)
    data_dir = config.data_dir()
    cache = data_dir / f"resume.{hashlib.sha1(p.read_bytes()).hexdigest()[:10]}.txt"
    if cache.exists():
        return cache.read_text(encoding="utf-8")
    import fitz  # pymupdf
    doc = fitz.open(p)
    text = "\n".join(page.get_text() for page in doc)
    # pymupdf renders some bullet/dash glyphs as U+FFFD; normalise them
    text = text.replace("�", "-")
    data_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(text, encoding="utf-8")
    return text


def build_profile(cfg: dict) -> dict:
    prof = cfg["profile"]
    return {
        "resume": resume_text(prof["resume_pdf"]),
        "about": (prof.get("about") or "").strip(),
        "preferences": (prof.get("preferences") or "").strip(),
    }
