import email
import imaplib
import re
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from html import unescape

CODE_LINE = re.compile(r"^\s*([A-Za-z0-9]{6,10})\s*$", re.M)
CODE_NEAR = re.compile(r"code[^A-Za-z0-9]{1,60}([A-Za-z0-9]{6,10})\b", re.I)
HINT = re.compile(r"greenhouse|security code|verification code|confirm your (application|email)", re.I)


def _text(msg) -> str:
    parts = []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True) or b""
        t = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if ctype == "text/html":
            t = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
            t = re.sub(r"<br\s*/?>|</(p|div|tr|td|h\d)>", "\n", t, flags=re.I)
            t = unescape(re.sub(r"<[^>]+>", " ", t))
        parts.append(t)
    return "\n".join(parts)


def extract_code(subject: str, body: str) -> str | None:
    for rx in (CODE_LINE, CODE_NEAR):
        for m in rx.finditer(body):
            c = m.group(1)
            if re.search(r"\d", c) or c.isupper():
                return c
    m = CODE_NEAR.search(subject)
    return m.group(1) if m else None


def fetch_code(address: str, password: str, since: datetime, timeout: float = 150, company: str | None = None,
               used: set | None = None) -> str | None:
    word = re.sub(r"\(.*?\)", "", company or "").strip().split()[0].lower() if company and company.strip() else None
    deadline = time.time() + timeout
    while time.time() < deadline:
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        try:
            imap.login(address, password)
            imap.select('"[Gmail]/All Mail"', readonly=True)
            day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
            _, data = imap.search(None, f'(SINCE "{day}")')
            for num in reversed(data[0].split()[-40:]):
                _, raw = imap.fetch(num, "(RFC822)")
                msg = email.message_from_bytes(raw[0][1])
                try:
                    when = _date(msg)
                except Exception:
                    continue
                if when < since - timedelta(seconds=10):
                    continue
                subject = str(make_header(decode_header(msg.get("Subject") or "")))
                sender = str(make_header(decode_header(msg.get("From") or "")))
                body = _text(msg)
                if not HINT.search(f"{sender}\n{subject}\n{body[:3000]}"):
                    continue
                m = re.search(r"application (?:to|for|with) (.+)$", subject, re.I)
                comp = re.sub(r"[^a-z0-9]", "", m.group(1).lower()) if m else ""
                if word and word not in re.sub(r"[^a-z0-9]", "", f"{subject}\n{body[:3000]}".lower()) and not (len(comp) >= 3 and comp in word):
                    continue
                code = extract_code(subject, body)
                if code and code not in (used or set()):
                    if used is not None:
                        used.add(code)
                    return code
        finally:
            try:
                imap.logout()
            except Exception:
                pass
        time.sleep(8)
    return None


def _date(msg) -> datetime:
    d = parsedate_to_datetime(msg["Date"])
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def now() -> datetime:
    return datetime.now(timezone.utc)


LINK_RE = re.compile(r'https://[^\s"\'<>]+', re.I)


def fetch_link(address: str, password: str, since: datetime, must_contain: str, timeout: float = 180) -> str | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        try:
            imap.login(address, password)
            imap.select('"[Gmail]/All Mail"', readonly=True)
            day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
            _, data = imap.search(None, f'(SINCE "{day}")')
            for num in reversed(data[0].split()[-40:]):
                _, raw = imap.fetch(num, "(RFC822)")
                msg = email.message_from_bytes(raw[0][1])
                try:
                    when = _date(msg)
                except Exception:
                    continue
                if when < since - timedelta(seconds=10):
                    continue
                html = []
                for part in msg.walk():
                    if part.get_content_type() in ("text/html", "text/plain"):
                        html.append((part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", errors="replace"))
                links = [unescape(l).rstrip(".,)") for l in LINK_RE.findall("\n".join(html))]
                for l in links:
                    low = l.lower()
                    if must_contain.lower() in low and re.search(r"verif|activat|confirm|token|passwordreset|reset", low):
                        return l
        finally:
            try:
                imap.logout()
            except Exception:
                pass
        time.sleep(8)
    return None


THANKS_RE = re.compile(r"thank(s| you) for (applying|your (application|interest))|application (has been |was )?received|we('|’)ve got it|your application (to|for)", re.I)


def find_confirmation(address: str, password: str, since: datetime, company: str, timeout: float = 90) -> bool:
    word = re.sub(r"\(.*?\)", "", company or "").strip().split()[0].lower() if (company or "").strip() else ""
    deadline = time.time() + timeout
    while time.time() < deadline:
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        try:
            imap.login(address, password)
            imap.select('"[Gmail]/All Mail"', readonly=True)
            day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
            _, data = imap.search(None, f'(SINCE "{day}")')
            for num in reversed(data[0].split()[-30:]):
                _, raw = imap.fetch(num, "(BODY.PEEK[HEADER])")
                msg = email.message_from_bytes(raw[0][1])
                try:
                    if _date(msg) < since - timedelta(seconds=10):
                        continue
                except Exception:
                    continue
                subject = str(make_header(decode_header(msg.get("Subject") or "")))
                sender = str(make_header(decode_header(msg.get("From") or "")))
                if THANKS_RE.search(subject) and (not word or word in f"{subject} {sender}".lower()):
                    return True
        finally:
            try:
                imap.logout()
            except Exception:
                pass
        time.sleep(10)
    return False
