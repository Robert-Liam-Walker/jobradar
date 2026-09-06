"""Candidate profile: resume text (extracted from the PDF and cached) plus the
free-text about/preferences from config.yaml."""
import hashlib
from pathlib import Path

from .config import DATA_DIR


def resume_text(pdf_path: str) -> str:
    p = Path(pdf_path)
    if not p.exists():
        raise FileNotFoundError(f"resume not found: {p}")
    cache = DATA_DIR / f"resume.{hashlib.sha1(p.read_bytes()).hexdigest()[:10]}.txt"
    if cache.exists():
        return cache.read_text(encoding="utf-8")
    import fitz  # pymupdf
    doc = fitz.open(p)
    text = "\n".join(page.get_text() for page in doc)
    # pymupdf renders some bullet/dash glyphs as U+FFFD; normalise them
    text = text.replace("�", "-")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(text, encoding="utf-8")
    return text


def build_profile(cfg: dict) -> dict:
    prof = cfg["profile"]
    return {
        "resume": resume_text(prof["resume_pdf"]),
        "about": (prof.get("about") or "").strip(),
        "preferences": (prof.get("preferences") or "").strip(),
    }
