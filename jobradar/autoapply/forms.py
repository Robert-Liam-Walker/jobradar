import re
import time
from urllib.parse import parse_qs, urlparse

from ..sources import get_json

EXTRACT_JS = r"""
(platform) => {
  const txt = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const sels = {
    greenhouse: ['.field-wrapper', '.eeoc__question', 'fieldset'],
    lever: ['li.application-question', 'div.application-question'],
    ashby: ['[class*="_fieldEntry"]', 'fieldset'],
  }[platform] || ['fieldset'];
  const contOf = e => { for (const s of sels) { const c = e.closest(s); if (c) return c; } return e.parentElement; };
  const visible = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const ownLabel = e => {
    if (e.labels && e.labels.length) return txt(e.labels[0]);
    const al = e.getAttribute('aria-label'); if (al) return al.trim();
    const lb = e.getAttribute('aria-labelledby');
    if (lb) return lb.split(/\s+/).map(i => document.getElementById(i)).filter(Boolean).map(txt).join(' ').trim();
    return '';
  };
  const qLabel = c => {
    for (const s of ['.application-label', 'legend', '[class*="question-title"]', 'label']) {
      const l = c.querySelector(s); if (l && txt(l)) return txt(l);
    }
    return txt(c).slice(0, 200);
  };
  const optLabel = e => {
    if (e.labels && e.labels.length && txt(e.labels[0])) return txt(e.labels[0]);
    const l = e.closest('label'); if (l && txt(l)) return txt(l);
    const o = e.closest('[class*="_option"], li'); if (o && txt(o)) return txt(o);
    return e.value || '';
  };
  const reqMark = s => /[*✱]/.test(s || '');
  const out = []; const groups = new Map(); let n = 0;
  for (const e of document.querySelectorAll('input, textarea, select')) {
    const t = (e.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'search', 'image', 'reset'].includes(t) || e.disabled) continue;
    if (e.name === 'g-recaptcha-response' || e.name === 'h-captcha-response') continue;
    if (e.closest('.grecaptcha-badge, [class*="autofill"], .iti__dropdown-content, .cc-window')) continue;
    const c = contOf(e);
    if (t === 'radio' || t === 'checkbox') {
      const yes = c.querySelector('[class*="_yesno"]');
      let g = groups.get(c);
      if (!g) {
        g = {id: 'q' + (n++), kind: yes ? 'yesno' : t, label: qLabel(c), required: false, options: []};
        c.setAttribute('data-jr', g.id); groups.set(c, g); out.push(g);
        if (yes) g.options = [...yes.querySelectorAll('button')].map(txt).filter(Boolean);
      }
      if (!yes) { e.setAttribute('data-jr-opt', g.id + ':' + g.options.length); g.options.push(optLabel(e)); }
      g.required = g.required || e.required || e.getAttribute('aria-required') === 'true' || reqMark(g.label) || !!c.querySelector('[class*="_required"]');
      continue;
    }
    const role = e.getAttribute('role');
    const kind = e.tagName === 'SELECT' ? 'select' : e.tagName === 'TEXTAREA' ? 'textarea'
      : role === 'combobox' ? 'combobox' : t === 'file' ? 'file' : 'text';
    if (kind === 'text' && !e.name && !e.id) continue;
    if (kind !== 'file' && !visible(e)) continue;
    let label = kind === 'select' ? qLabel(c) : ownLabel(e);
    if (!label || label.length > 250 || /^attach$/i.test(label)) label = qLabel(c);
    const q = {id: 'q' + (n++), kind, label, name: e.name || e.id || '', itype: t,
      required: e.required || e.getAttribute('aria-required') === 'true' || reqMark(label) || !!c.querySelector('[class*="_required"]'),
      options: kind === 'select' ? [...e.options].map(o => txt(o)).filter(o => o && !/^select\b/i.test(o)) : []};
    e.setAttribute('data-jr', q.id);
    out.push(q);
  }
  return out;
}
"""

VERIFY_RE = re.compile(r"verification code (was|has been) sent|enter the \d+-character code|confirm you('|’)re a human", re.I)
OPTION_SEL = '[role="option"], .select__option'
CONFIRM_RE = re.compile(
    r"thank you for (applying|your (application|interest))|thanks for applying|application (has been |was )?"
    r"(successfully )?(submitted|received)|we('|’)ve received your application|successfully submitted", re.I)


def platform_of(url: str, source: str | None = None) -> str | None:
    if source in ("greenhouse", "lever", "ashby", "workday"):
        return source
    host = urlparse(url).netloc
    if "greenhouse.io" in host or "gh_jid=" in url:
        return "greenhouse"
    if "lever.co" in host:
        return "lever"
    if "ashbyhq.com" in host:
        return "ashby"
    if "myworkdayjobs.com" in host:
        return "workday"
    return None


def _greenhouse_slug(url: str, company: str | None, companies: dict) -> str | None:
    u = urlparse(url)
    if "greenhouse.io" in u.netloc:
        qs = parse_qs(u.query)
        if qs.get("for"):
            return qs["for"][0]
        parts = [p for p in u.path.split("/") if p]
        if parts and parts[0] != "embed":
            return parts[0]
    for slug, entry in (companies.get("greenhouse") or {}).items():
        if company and (entry or {}).get("name", slug).lower() == company.lower():
            return slug
    jid = (parse_qs(u.query).get("gh_jid") or [None])[0]
    if not jid:
        return None
    cands = []
    try:
        import requests
        html = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"}).text.replace("\\/", "/")
        cands += re.findall(r"greenhouse\.io/(?:embed/job_board(?:/js)?\?for=|embed/job_app\?for=|v1/boards/)?([a-z0-9_-]+)", html)
        cands += re.findall(r"[?&]for=([a-z0-9_-]+)", html)
    except Exception:
        pass
    host = u.netloc.split(":")[0].split(".")
    cands.append(host[-2] if len(host) >= 2 else host[0])
    seen = set()
    for c in cands:
        if c in seen or c in ("embed", "v1", "boards", "job_board", "job_app", "jobs", "www"):
            continue
        seen.add(c)
        if get_json(f"https://boards-api.greenhouse.io/v1/boards/{c}/jobs/{jid}"):
            return c
    return None


def _greenhouse_id(url: str, slug: str) -> str | None:
    u = urlparse(url)
    qs = parse_qs(u.query)
    for k in ("gh_jid", "token"):
        if qs.get(k):
            return qs[k][0]
    m = re.search(r"/jobs/(\d+)", u.path)
    if m:
        return m.group(1)
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs") or {}
    for j in data.get("jobs", []):
        if j.get("absolute_url") == url:
            return str(j["id"])
    return None


def application_url(url: str, platform: str, company: str | None, companies: dict) -> str | None:
    if platform == "greenhouse":
        slug = _greenhouse_slug(url, company, companies)
        jid = slug and _greenhouse_id(url, slug)
        host = "job-boards.eu.greenhouse.io" if ".eu.greenhouse.io" in urlparse(url).netloc else "job-boards.greenhouse.io"
        return f"https://{host}/embed/job_app?for={slug}&token={jid}" if jid else None
    base = url.split("?")[0].rstrip("/")
    if platform == "workday":
        return url
    if platform == "lever":
        return base if base.endswith("/apply") else base + "/apply"
    if platform == "ashby":
        return base if base.endswith("/application") else base + "/application"
    return None


OPTIONS_JS = r"""
(qid) => {
  const sel = '[role="option"], .select__option';
  document.querySelectorAll('[data-jr-o]').forEach(e => e.removeAttribute('data-jr-o'));
  let root = document;
  const c = qid && document.querySelector(`[data-jr="${qid}"]`);
  const lb = c && (c.getAttribute('aria-controls') || c.getAttribute('aria-owns'));
  if (lb && document.getElementById(lb)) root = document.getElementById(lb);
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const opts = [...root.querySelectorAll(sel)].filter(e => vis(e) && !e.closest('.iti'));
  return opts.map((e, i) => { e.setAttribute('data-jr-o', String(i)); return (e.innerText || '').replace(/\s+/g, ' ').trim(); });
}
"""


def _visible_options(page, qid: str | None = None) -> list[str]:
    return page.evaluate(OPTIONS_JS, qid)


def extract(page, platform: str) -> list[dict]:
    qs = page.evaluate(EXTRACT_JS, platform)
    for q in qs:
        if q["kind"] != "combobox":
            continue
        loc = page.locator(f'[data-jr="{q["id"]}"]')
        try:
            loc.click(timeout=3000)
            time.sleep(0.6)
            opts = _visible_options(page, q["id"])
            loc.press("Escape")
        except Exception:
            opts = []
        if not opts:
            # Slow or covered dropdown: scroll to it and click through any overlay.
            try:
                loc.scroll_into_view_if_needed(timeout=3000)
                loc.click(timeout=5000, force=True)
                time.sleep(1.5)
                opts = _visible_options(page, q["id"])
                loc.press("Escape")
            except Exception:
                opts = []
        if not opts or (len(opts) == 1 and re.search(r"no options|type to search|start typing", opts[0], re.I)):
            q["kind"] = "typeahead"
            q["options"] = []
        else:
            q["options"] = opts[:300]
    return qs


def _norm(s: str) -> str:
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    s = re.sub(r"\s*(,|\bor\b|/)\s*(an?\s+)?(\S+\s+)?equivalent\b.*$", "", s, flags=re.I)
    return " ".join(re.sub(r"[.'’]", "", s).casefold().split())


def degree_fallback(opts: list[str], value: str) -> str | None:
    lvl = "master" if re.search(r"master|graduate", value, re.I) else "bachelor" if re.search(r"bachelor", value, re.I) else None
    if not lvl:
        return None
    bad = r"\barts?\b|\bba\b|\bma\b|business|mba|fine|education|law|divinity|music|social"
    cands = [o for o in opts if re.search(lvl, o, re.I) and not (re.search(bad, re.sub(r"\([^)]*\)", "", o), re.I) and not re.search(r"science|engineering", o, re.I))]
    cands.sort(key=lambda o: (not re.search(r"science|engineering|computer", o, re.I), len(o)))
    return cands[0] if cands else None


def _pick(options: list[str], want: str, strict: bool = False) -> int | None:
    if strict:
        w = _norm(want)
        return next((i for i, o in enumerate(options) if _norm(o) == w), None)
    w = want.strip().casefold()
    low = [o.strip().casefold() for o in options]
    if w in low:
        return low.index(w)
    hits = [i for i, o in enumerate(low) if o.startswith(w) or w in o]
    return min(hits, key=lambda i: len(low[i])) if hits else None


def _choose_combobox(page, qid: str, value: str, typeahead: bool, prefer: str | None = None, strict: bool = False) -> None:
    loc = page.locator(f'[data-jr="{qid}"]')
    loc.click(timeout=5000)
    loc.fill("")
    loc.press_sequentially(value if typeahead else value[:40], delay=25)
    deadline = time.time() + 8
    opts = []
    while time.time() < deadline:
        opts = _visible_options(page, qid)
        if opts and not re.search(r"loading|searching", opts[0], re.I):
            break
        time.sleep(0.4)
    i = None
    if prefer and not strict:
        both = [k for k, o in enumerate(opts) if value.casefold() in o.casefold() and prefer.casefold() in o.casefold()]
        i = both[0] if both else None
    if i is None:
        i = _pick(opts, value, strict)
    if i is None:
        loc.press("Escape")
        raise RuntimeError(f"no option matching {value!r} (saw {opts[:5]})")
    page.locator(f'[data-jr-o="{i}"]').click(timeout=5000)


def fill(page, q: dict, value, resume_path: str | None = None) -> None:
    kind = q["kind"]
    if kind == "file":
        page.locator(f'[data-jr="{q["id"]}"]').set_input_files(resume_path)
        time.sleep(1.5)
        return
    if kind in ("text", "textarea"):
        page.locator(f'[data-jr="{q["id"]}"]').fill(str(value), timeout=5000)
        return
    if kind == "select":
        page.locator(f'[data-jr="{q["id"]}"]').select_option(label=value, timeout=5000)
        return
    if kind in ("combobox", "typeahead"):
        tries = [str(value)]
        if "," in str(value):
            tries.append(str(value).split(",")[0].strip())
        tries += [a for a in q.get("alts") or [] if a not in tries]
        err = None
        for t in tries:
            try:
                _choose_combobox(page, q["id"], t, kind == "typeahead", q.get("prefer"), bool(q.get("strict")))
                return
            except Exception as e:
                err = e
        if q.get("strict"):
            kw = "Master" if re.search(r"master|graduate", str(value), re.I) else "Bachelor" if re.search(r"bachelor", str(value), re.I) else None
            if kw:
                loc = page.locator(f'[data-jr="{q["id"]}"]')
                seen = []
                for typed in (kw, ""):
                    loc.click(timeout=5000)
                    loc.fill("")
                    if typed:
                        loc.press_sequentially(typed, delay=25)
                    time.sleep(1.5)
                    opts = _visible_options(page, q["id"])
                    seen = seen or opts
                    fb = degree_fallback(opts, str(value))
                    if fb is not None:
                        page.locator(f'[data-jr-o="{opts.index(fb)}"]').click(timeout=5000)
                        return
                    loc.press("Escape")
                raise RuntimeError(f"{err} | {kw} options: {seen[:40]}")
            raise err
        words = re.findall(r"\w+", str(value).casefold())
        if len(words) > 1:
            loc = page.locator(f'[data-jr="{q["id"]}"]')
            loc.click(timeout=5000)
            loc.fill("")
            loc.press_sequentially(words[0], delay=25)
            time.sleep(1.5)
            opts = _visible_options(page, q["id"])
            hits = [i for i, o in enumerate(opts) if set(words) <= set(re.findall(r"\w+", o.casefold()))]
            if hits:
                page.locator(f'[data-jr-o="{min(hits, key=lambda i: len(opts[i]))}"]').click(timeout=5000)
                return
            loc.press("Escape")
        raise err
    if kind == "yesno":
        page.locator(f'[data-jr="{q["id"]}"]').get_by_role("button", name=str(value), exact=True).click(timeout=5000)
        return
    if kind in ("radio", "checkbox"):
        for v in (value if isinstance(value, list) else [value]):
            i = q["options"].index(v)
            opt = page.locator(f'[data-jr-opt="{q["id"]}:{i}"]')
            try:
                opt.check(force=True, timeout=5000)
            except Exception:
                pass
            if not opt.is_checked():
                opt.evaluate("e => (e.labels && e.labels[0] ? e.labels[0] : e).click()")
            if not opt.is_checked():
                raise RuntimeError(f"could not select {v!r}")
        return
    raise RuntimeError(f"unsupported field kind {kind}")


CONSENT_JS = """() => {
  const re = /(accept|agree|consent).{0,200}(demographic|self.?identif|voluntary|data|privacy)|(demographic|self.?identif|voluntary).{0,120}(accept|agree|consent)/i;
  let n = 0;
  for (const cb of document.querySelectorAll('input[type=checkbox]')) {
    if (cb.checked) continue;
    const lab = (cb.labels && cb.labels[0] ? cb.labels[0].innerText : '') || (cb.closest('label, fieldset, div') || {}).innerText || '';
    if (re.test(lab) && lab.length < 1500) { cb.click(); n++; }
  }
  return n;
}"""


def accept_demographic_consent(page) -> int:
    try:
        return page.evaluate(CONSENT_JS)
    except Exception:
        return 0


def submit(page) -> None:
    btn = page.get_by_role("button", name=re.compile(r"submit", re.I))
    n = btn.count()
    for i in range(n - 1, -1, -1):
        b = btn.nth(i)
        if b.is_visible():
            b.click(timeout=10000)
            return
    raise RuntimeError("no visible submit button")


def captcha_challenge(page) -> bool:
    for f in page.locator('iframe[src*="hcaptcha"], iframe[src*="recaptcha/api2/bframe"], iframe[src*="recaptcha/enterprise/bframe"]').all():
        try:
            box = f.bounding_box()
        except Exception:
            box = None
        if not (box and box["width"] > 100 and box["height"] > 100):
            continue
        vp = page.viewport_size or {"width": 1e9, "height": 1e9}
        onscreen = box["x"] + box["width"] > 0 and box["y"] + box["height"] > 0 and box["x"] < vp["width"] and box["y"] < vp["height"] + 2000
        shown = f.evaluate("e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const c = getComputedStyle(n); if (c.visibility === 'hidden' || c.display === 'none' || c.opacity === '0') return false; } return true; }")
        if onscreen and shown:
            return True
    return False


def wait_for_result(page, timeout: float = 30, ignore_verification: bool = False) -> str:
    deadline = time.time() + timeout
    saw_captcha = False
    while time.time() < deadline:
        try:
            body = page.inner_text("body", timeout=3000)
        except Exception:
            body = ""
        if CONFIRM_RE.search(body) or re.search(r"/thanks|confirmation", page.url):
            return "confirmed"
        if not ignore_verification and VERIFY_RE.search(body):
            return "verification"
        saw_captcha = saw_captcha or captcha_challenge(page)
        time.sleep(1)
    return "captcha" if saw_captcha and captcha_challenge(page) else "unknown"


def field_errors(page) -> list[str]:
    errs = page.locator('[aria-invalid="true"], .error, .helper-text--error, [class*="_error"], .application-error').all_inner_texts()
    return [e.strip()[:160] for e in errs if e.strip()][:10]


EXPAND_JS = r"""
(rx) => {
  const ADD_RE = /^\+?\s*add\s*(another|more|(an?\s+)?(new\s+)?(education|school|degree|experience|work experience|employment|employer|job|position|role))?\s*\+?$/i;
  const re = new RegExp(rx);
  const els = [...document.querySelectorAll('input, select, textarea')].filter(e => re.test(e.name || e.id || ''));
  const idx = new Set(els.map(e => (e.name || e.id).match(/(\d+)$/)[1]));
  document.querySelectorAll('[data-jr-add]').forEach(e => e.removeAttribute('data-jr-add'));
  if (!els.length) return 0;
  let n = els[els.length - 1];
  for (let p = n.parentElement; p; p = p.parentElement) {
    const b = [...p.querySelectorAll('button, a, [role=button]')].find(x => ADD_RE.test((x.innerText || x.getAttribute('aria-label') || '').trim()));
    if (b) { b.setAttribute('data-jr-add', '1'); break; }
  }
  return idx.size;
}
"""


def expand_history(page, employment: int, education: int) -> None:
    for field_re, want in ((r"^(company-name|title)-\d+$", employment), (r"^(school|degree|discipline)--\d+$", education)):
        for _ in range(10):
            have = page.evaluate(EXPAND_JS, field_re)
            if have == 0 or have >= want:
                break
            btn = page.locator('[data-jr-add="1"]')
            if not btn.count():
                break
            btn.first.click(timeout=5000)
            time.sleep(0.6)


CODE_BOXES_JS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const marks = [...document.querySelectorAll('input')].filter(e => vis(e) && !e.value &&
    (e.maxLength === 1 || /security|verification|code/i.test((e.id || '') + (e.name || '') + (e.getAttribute('aria-label') || ''))));
  document.querySelectorAll('[data-jr-code]').forEach(e => e.removeAttribute('data-jr-code'));
  marks.forEach((e, i) => e.setAttribute('data-jr-code', String(i)));
  return marks.map(e => e.maxLength);
}
"""


def enter_code(page, code: str) -> None:
    boxes = page.evaluate(CODE_BOXES_JS)
    if not boxes:
        raise RuntimeError("no verification code input found")
    if len(boxes) >= len(code) and all(m == 1 for m in boxes[:len(code)]):
        for i, ch in enumerate(code):
            page.locator(f'[data-jr-code="{i}"]').fill(ch, timeout=5000)
    else:
        page.locator('[data-jr-code="0"]').click(timeout=5000)
        page.keyboard.type(code, delay=60)
    time.sleep(0.8)


HISTORY_JS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const vals = [];
  document.querySelectorAll('input:not([type=hidden]):not([type=file]):not([type=checkbox]):not([type=radio]), textarea').forEach(e => { if (e.value) vals.push(e.value); });
  document.querySelectorAll('select').forEach(e => { const o = e.selectedOptions && e.selectedOptions[0]; if (o && o.value) vals.push(o.text); });
  document.querySelectorAll('[class*="single-value"], [class*="singleValue"], [class*="multi-value__label"], [class*="multiValue"] div').forEach(e => { if (vis(e) && e.innerText.trim()) vals.push(e.innerText.trim()); });
  const ids = [...document.querySelectorAll('input, select, textarea')].map(e => e.name || e.id || '');
  const labels = [...document.querySelectorAll('label')].filter(l => { const c = l.control; return vis(l) && (!c || !/^(checkbox|radio|hidden|file)$/.test(c.type || '')) && !l.querySelector('input[type=checkbox], input[type=radio]'); }).map(l => l.innerText.trim());
  return {
    values: vals,
    employment: ids.some(i => /^(company-name|title)-\d+$/.test(i)) || labels.some(l => /^(company name|employer)\b/i.test(l)),
    education: ids.some(i => /^(school|degree|discipline)--\d+$/.test(i)) || labels.some(l => /^(school|university)\b/i.test(l)),
    discipline: ids.some(i => /^discipline--\d+$/.test(i)) || labels.some(l => /^(discipline|major|field of study)\b/i.test(l)),
  };
}
"""


def _variants(name: str) -> list[str]:
    name = (name or "").strip()
    out = [name] + [p.strip() for p in re.split(r"[()]", name) if p.strip()]
    return [v.casefold() for v in out if v]


def missing_history(text: str, applicant: dict, employment: bool, education: bool, discipline: bool = False) -> list[str]:
    hay = re.sub(r"\s+", " ", text).casefold()
    hist = applicant.get("history") or {}
    has = lambda *names: any(v in hay for n in names for v in _variants(n))
    missing = []
    if employment:
        for e in hist.get("employment") or []:
            if not has(e.get("company")):
                missing.append(f"employer {e.get('company')}")
            elif e.get("title") and not has(e.get("title")):
                missing.append(f"title {e.get('title')} ({e.get('company')})")
    if education:
        for e in hist.get("education") or []:
            if not has(e.get("school"), e.get("school_name"), e.get("school_prefer")):
                missing.append(f"school {e.get('school_name') or e.get('school')}")
            elif discipline and e.get("discipline") and not has(e["discipline"], *(e.get("discipline_alts") or [])):
                missing.append(f"discipline {e['discipline']} ({e.get('school_name') or e.get('school')})")
    return missing


def check_history(page, applicant: dict) -> dict:
    r = page.evaluate(HISTORY_JS)
    return {"employment_section": r["employment"], "education_section": r["education"],
            "missing": missing_history("\n".join(r["values"]), applicant, r["employment"], r["education"], r["discipline"])}
