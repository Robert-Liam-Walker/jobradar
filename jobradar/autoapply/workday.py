import json
import re
import secrets
import string
import time
from urllib.parse import urlparse

from .. import config
from . import forms

AID = lambda a: f'[data-automation-id="{a}"]'

VISIBLE_JS = "e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }"


def tenant_of(url: str) -> str:
    return urlparse(url).netloc.split(".")[0].lower()


def accounts_path():
    p = config.data_dir() / "apply" / "workday_accounts.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def load_accounts() -> dict:
    p = accounts_path()
    return json.loads(p.read_text()) if p.exists() else {}


def save_account(tenant: str, email: str, password: str, status: str) -> None:
    acc = load_accounts()
    acc[tenant] = {"email": email, "password": password, "status": status, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    p = accounts_path()
    p.write_text(json.dumps(acc, indent=1))
    p.chmod(0o600)


def new_password() -> str:
    body = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(14))
    return secrets.choice(string.ascii_uppercase) + secrets.choice(string.ascii_lowercase) + body + secrets.choice("!#$%&*?@") + secrets.choice(string.digits)


def _center(el) -> None:
    el.evaluate("e => e.scrollIntoView({block: 'center', inline: 'center'})")
    time.sleep(0.25)


def visible(page, sel: str):
    loc = page.locator(sel)
    for i in range(loc.count()):
        if loc.nth(i).is_visible():
            return loc.nth(i)
    return None


def wait_visible(page, sels, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for s in sels:
            el = visible(page, s)
            if el:
                return s, el
        time.sleep(0.5)
    return None, None


def click(page, aid: str, timeout=15) -> bool:
    _, el = wait_visible(page, [AID(aid)], timeout)
    if not el:
        return False
    el.click()
    return True


def start_application(page, url: str) -> str:
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    s, _ = wait_visible(page, [AID("adventureButton"), AID("applyManually"), AID("email"), AID("signInSubmitButton")], 30)
    if s == AID("adventureButton"):
        click(page, "adventureButton")
        s, _ = wait_visible(page, [AID("applyManually"), AID("email"), AID("signInSubmitButton"), AID("progressBar")], 20)
    if s == AID("applyManually"):
        click(page, "applyManually")
        s, _ = wait_visible(page, [AID("email"), AID("progressBar")], 20)
    if not s:
        body = page.inner_text("body")
        if re.search(r"no longer (accepting|available)|job (posting )?(is )?(not found|closed)|page you are looking for", body, re.I):
            return "closed"
        return "unknown"
    return "ok"


def _type(el, value: str) -> None:
    el.click()
    el.press("ControlOrMeta+a")
    el.press("Backspace")
    el.press_sequentially(value, delay=15)


def _email_button(page) -> None:
    b = visible(page, AID("SignInWithEmailButton"))
    if b:
        b.click()
        wait_visible(page, [AID("email")], 10)


def _fill_creds(page, email: str, password: str, verify: bool) -> None:
    _email_button(page)
    _, el = wait_visible(page, [AID("email")], 20)
    if not el:
        shot = ""
        try:
            from .runner import out_dir
            shot = str(out_dir() / "shots" / f"signin-{int(time.time())}.png")
            page.screenshot(path=shot, full_page=True)
        except Exception:
            pass
        try:
            body = " ".join(page.inner_text("body", timeout=3000).split())[:200]
        except Exception:
            body = ""
        raise RuntimeError(f"email field never appeared at {page.url} ({body}) {shot}")
    _type(el, email)
    _type(visible(page, AID("password")), password)
    if verify:
        v = visible(page, AID("verifyPassword"))
        if v:
            _type(v, password)


def _error_text(page) -> str:
    return page.evaluate("""() => [...document.querySelectorAll('[aria-invalid="true"]')].map(e => {
        const ids = (e.getAttribute('aria-describedby') || '').split(/\\s+/).filter(Boolean);
        const msg = ids.map(i => document.getElementById(i)).filter(Boolean).map(x => x.innerText.trim()).join(' ');
        return (e.getAttribute('data-automation-id') || e.id) + ': ' + (msg || 'invalid');
      }).concat([...document.querySelectorAll('[data-automation-id="errorBanner"], [data-automation-id="errorMessage"]')]
        .map(e => e.innerText.trim()).filter(Boolean)).join(' | ').slice(0, 300)""")


def _on_step(page) -> bool:
    el = visible(page, AID("progressBarActiveStep"))
    if not el or visible(page, AID("email")):
        return False
    return not re.search(r"sign in|create account", el.inner_text(), re.I)


def sign_in(page, email: str, password: str) -> str:
    wait_visible(page, [AID("createAccountSubmitButton"), AID("signInSubmitButton"), AID("SignInWithEmailButton")], 20)
    _email_button(page)
    if visible(page, AID("createAccountSubmitButton")) and not visible(page, AID("signInSubmitButton")):
        click(page, "signInLink", 5)
        wait_visible(page, [AID("signInSubmitButton")], 10)
    _fill_creds(page, email, password, verify=False)
    btn = visible(page, AID("signInSubmitButton"))
    if not btn:
        return "no sign-in button"
    (visible(page, AID("click_filter")) or btn).click()
    deadline = time.time() + 25
    while time.time() < deadline:
        if _on_step(page):
            return "ok"
        err = _error_text(page)
        if err:
            return err
        time.sleep(0.7)
    return "sign-in timed out"


def create_account(page, email: str, password: str) -> str:
    wait_visible(page, [AID("createAccountSubmitButton"), AID("signInSubmitButton"), AID("SignInWithEmailButton")], 20)
    _email_button(page)
    if not visible(page, AID("createAccountSubmitButton")):
        link = visible(page, AID("createAccountLink"))
        if link:
            link.click()
            wait_visible(page, [AID("createAccountSubmitButton")], 10)
    _fill_creds(page, email, password, verify=True)
    cb = visible(page, AID("createAccountCheckbox"))
    if cb and not cb.is_checked():
        cb.click()
    if cb and not cb.is_checked():
        cb.check(force=True)
    btn = visible(page, AID("click_filter")) or visible(page, AID("createAccountSubmitButton"))
    btn.click()
    deadline = time.time() + 25
    while time.time() < deadline:
        if _on_step(page):
            return "ok"
        body = page.inner_text("body")
        if re.search(r"verify your (email|account)|verification email|check your email", body, re.I):
            return "verify"
        err = _error_text(page)
        if err:
            return err
        time.sleep(0.7)
    return "create timed out"


def reset_password(page, url: str, tenant: str, email: str, mail_creds: tuple) -> str:
    from . import mailcode
    if start_application(page, url) != "ok":
        return "could not reopen the application"
    if not _on_step(page) and not visible(page, AID("forgotPasswordLink")):
        wait_visible(page, [AID("forgotPasswordLink"), AID("SignInWithEmailButton")], 15)
    _email_button(page)
    if not visible(page, AID("forgotPasswordLink")) and visible(page, AID("signInLink")):
        click(page, "signInLink", 5)
        wait_visible(page, [AID("forgotPasswordLink")], 10)
    if visible(page, AID("createAccountSubmitButton")) and visible(page, AID("signInLink")):
        click(page, "signInLink", 5)
    if not click(page, "forgotPasswordLink", 10):
        return "no forgot-password link"
    _, el = wait_visible(page, [AID("email")], 10)
    since = mailcode.now()
    _type(el, email)
    (visible(page, AID("click_filter")) or visible(page, AID("resetPasswordButton"))).click()
    link = mailcode.fetch_link(*mail_creds, since=since, must_contain=tenant)
    if not link:
        return "password reset email not found"
    page.goto(link, wait_until="domcontentloaded", timeout=60000)
    _, el = wait_visible(page, [AID("password")], 20)
    if not el:
        return "reset page did not load"
    password = new_password()
    _type(el, password)
    _type(visible(page, AID("verifyPassword")), password)
    save_account(tenant, email, password, "resetting")
    (visible(page, AID("click_filter")) or visible(page, AID("resetPasswordButton"))).click()
    time.sleep(5)
    err = _error_text(page)
    if err:
        return f"reset rejected: {err}"
    save_account(tenant, email, password, "active")
    if start_application(page, url) != "ok":
        return "could not reopen the application after reset"
    if _on_step(page):
        return "ok"
    r = sign_in(page, email, password)
    return "ok" if r == "ok" else f"sign-in after reset failed: {r}"


def authenticate(page, url: str, email: str, mail_creds: tuple | None) -> tuple[str, str]:
    from . import mailcode
    tenant = tenant_of(url)
    if _on_step(page):
        return "ok", "already signed in"
    acc = load_accounts().get(tenant)
    if acc and acc.get("password") and acc.get("status") in ("active", "unverified", "resetting"):
        r = sign_in(page, acc["email"], acc["password"])
        if r == "ok":
            return "ok", "signed in"
        if not mail_creds:
            return "failed", f"sign-in failed: {r}"
        r = reset_password(page, url, tenant, email, mail_creds)
        return ("ok", "password reset and signed in") if r == "ok" else ("failed", r)
    password = new_password()
    since = mailcode.now()
    save_account(tenant, email, password, "creating")
    r = create_account(page, email, password)
    if r == "ok":
        save_account(tenant, email, password, "active")
        return "ok", "account created"
    if r == "verify":
        save_account(tenant, email, password, "unverified")
        if not mail_creds:
            return "held", "account needs email verification and no Gmail credentials are set"
        link = mailcode.fetch_link(*mail_creds, since=since, must_contain=tenant)
        if not link:
            return "held", "account verification email not found"
        page.goto(link, wait_until="domcontentloaded", timeout=60000)
        time.sleep(4)
        save_account(tenant, email, password, "active")
        if start_application(page, url) == "ok" and (_on_step(page) or sign_in(page, email, password) == "ok"):
            return "ok", "account verified and signed in"
        return "failed", "signed in failed after verification"
    if visible(page, AID("signInSubmitButton")) and sign_in(page, email, password) == "ok":
        save_account(tenant, email, password, "active")
        return "ok", "account created and signed in"
    if not mail_creds:
        return "held", f"could not create or sign in to the Workday account ({r}) and no Gmail credentials to reset it"
    r2 = reset_password(page, url, tenant, email, mail_creds)
    return ("ok", "existing account: password reset and signed in") if r2 == "ok" else ("failed", f"account setup failed: {r}; reset: {r2}")


EXTRACT_JS = r"""
() => {
  const txt = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const out = [];
  let n = 0;
  const conts = [...document.querySelectorAll('[data-automation-id^="formField-"]')].filter(vis)
    .filter(c => !c.parentElement.closest('[data-automation-id^="formField-"]') || c.querySelector('input, textarea, button[aria-haspopup]'));
  const seen = new Set();
  for (const c of conts) {
    if (seen.has(c)) continue;
    const inner = [...c.querySelectorAll('[data-automation-id^="formField-"]')];
    if (inner.length && !c.querySelector(':scope > div input, :scope > div textarea')) {}
    const key = c.getAttribute('data-automation-id').replace(/^formField-/, '');
    const lab = c.querySelector('label, legend');
    let label = txt(lab) || key;
    const required = /\*/.test(label) || !!c.querySelector('[aria-required="true"], [required]');
    label = label.replace(/\*/g, '').trim();
    const section = (() => { const g = c.closest('[role="group"][aria-labelledby], fieldset, section'); if (!g) return ''; const id = g.getAttribute('aria-labelledby'); const h = id && document.getElementById(id); return txt(h) || ''; })();
    const q = {id: 'w' + (n++), key, label, required, section, options: [], kind: 'text', value: ''};
    c.setAttribute('data-jr', q.id);
    if (c.querySelector('[data-automation-id="multiSelectContainer"]')) {
      q.kind = 'prompt';
      q.value = [...c.querySelectorAll('[data-automation-id="selectedItem"]')].map(txt).join('; ');
    } else if (c.querySelector('button[aria-haspopup="listbox"]')) {
      q.kind = 'dropdown';
      q.value = txt(c.querySelector('button[aria-haspopup="listbox"]'));
      if (/^select one$/i.test(q.value)) q.value = '';
    } else if (c.querySelector('[data-automation-id^="dateSection"]')) {
      q.kind = 'date';
      q.parts = [...c.querySelectorAll('input[data-automation-id^="dateSection"]')].map(i => i.getAttribute('data-automation-id').replace('dateSection', '').replace('-input', ''));
    } else if (c.querySelectorAll('input[type="radio"]').length) {
      q.kind = 'radio';
      q.options = [...c.querySelectorAll('input[type="radio"]')].map(i => { const l = i.labels && i.labels[0]; return txt(l) || i.value; });
      [...c.querySelectorAll('input[type="radio"]')].forEach((i, k) => i.setAttribute('data-jr-opt', q.id + ':' + k));
      const chk = [...c.querySelectorAll('input[type="radio"]')].find(i => i.checked); q.value = chk ? txt(chk.labels && chk.labels[0]) : '';
    } else if (c.querySelectorAll('input[type="checkbox"]').length > 1) {
      q.kind = 'checkbox';
      q.options = [...c.querySelectorAll('input[type="checkbox"]')].map(i => { const l = i.labels && i.labels[0]; return txt(l) || i.value; });
      [...c.querySelectorAll('input[type="checkbox"]')].forEach((i, k) => i.setAttribute('data-jr-opt', q.id + ':' + k));
    } else if (c.querySelector('input[type="checkbox"]')) {
      q.kind = 'check';
      const cb = c.querySelector('input[type="checkbox"]');
      q.options = ['checked', 'unchecked'];
      q.value = cb.checked ? 'checked' : 'unchecked';
      const l = cb.labels && cb.labels[0]; if (l && txt(l)) q.label = txt(l).replace(/\*/g, '').trim();
    } else if (c.querySelector('textarea')) {
      q.kind = 'textarea'; q.value = c.querySelector('textarea').value;
    } else if (c.querySelector('input[type="file"]')) {
      q.kind = 'file';
    } else if (c.querySelector('input')) {
      const i = c.querySelector('input'); q.kind = 'text'; q.value = i.value; q.itype = (i.type === 'number' || i.inputMode === 'numeric' || i.inputMode === 'decimal' || /numeric|number/i.test(i.getAttribute('data-automation-id') || '') || /numeric|number/i.test(c.getAttribute('data-automation-id') || '')) ? 'number' : i.type;
    } else continue;
    out.push(q);
  }
  return out;
}
"""


def extract(page) -> list[dict]:
    return page.evaluate(EXTRACT_JS)


def _cont(page, q):
    return page.locator(f'[data-jr="{q["id"]}"]')


def _options(page) -> list:
    return page.evaluate("""() => {
        const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
        document.querySelectorAll('[data-jr-o]').forEach(e => e.removeAttribute('data-jr-o'));
        const pops = [...document.querySelectorAll('[data-popper-placement], [role="listbox"]')].filter(vis);
        const root = pops.length ? pops[pops.length - 1] : null;
        if (!root) return [];
        const els = [...root.querySelectorAll('[role="option"], [data-automation-id="promptOption"]')].filter(vis);
        const seen = new Set(); const out = [];
        for (const e of els) {
          const t = (e.innerText || '').replace(/\\s+/g, ' ').trim();
          if (!t || seen.has(t)) continue;
          seen.add(t); e.setAttribute('data-jr-o', String(out.length)); out.push(t);
        }
        return out;
    }""")


def add_skills(page, q: dict, skills: list) -> list:
    c = _cont(page, q)
    added = []
    for sk in skills[:10]:
        inp = c.locator("input").first
        _center(inp)
        inp.click(force=True)
        inp.fill("")
        inp.press_sequentially(sk, delay=30)
        inp.press("Enter")
        time.sleep(2)
        opts = _options(page)
        i = next((n for n, o in enumerate(opts) if o.casefold() == sk.casefold()), None)
        if i is None:
            i = next((n for n, o in enumerate(opts) if re.fullmatch(re.escape(sk) + r"\s*(\(?(programming )?(language|software|platform|database|operating system)\)?|programming language)", o, re.I)), None)
        if i is not None:
            page.locator(f'[data-jr-o="{i}"]').click()
            time.sleep(1)
            added.append(opts[i])
        close_popup(page)
    if not added:
        raise RuntimeError("no skills matched")
    return added


def close_popup(page) -> None:
    page.keyboard.press("Escape")
    h = visible(page, AID("jobTitleHeading"))
    if h:
        h.click()
    time.sleep(0.4)


def dropdown_options(page, q) -> list[str]:
    btn = _cont(page, q).locator('button[aria-haspopup="listbox"]').first
    _center(btn)
    btn.click(force=True)
    time.sleep(0.8)
    opts = [o for o in _options(page) if o]
    close_popup(page)
    return opts


def prompt_options(page, q) -> list[str]:
    inp = _cont(page, q).locator("input").first
    _center(inp)
    inp.click(force=True)
    time.sleep(1.2)
    opts = [o for o in _options(page) if o]
    close_popup(page)
    return opts


def _match(opts: list[str], want: str, strict: bool = False):
    from .forms import _pick
    return _pick(opts, want, strict)


def fill(page, q: dict, value) -> None:
    try:
        return _fill1(page, q, value)
    except RuntimeError as e:
        if q["kind"] not in ("dropdown", "prompt") or isinstance(value, (list, tuple)):
            raise
        err = e
        for alt in q.get("alts") or []:
            try:
                close_popup(page)
                return _fill1(page, q, alt)
            except RuntimeError as e2:
                err = e2
        if q.get("strict") and q["kind"] == "dropdown":
            try:
                close_popup(page)
                return _fill1(page, {**q, "degree_fb": str(value)}, "\u0000")
            except RuntimeError as e3:
                err = e3
        fb = _degree_fallback(q, value) if q.get("strict") and q["kind"] == "dropdown" else None
        if fb:
            close_popup(page)
            return _fill1(page, q, fb)
        raise err


HEARD_PREFS = [r"company (web ?site|career)|career (site|page|web)|corporate (web ?site|career)", r"^web ?site$|company web|internet|online",
                r"handshake", r"linkedin", r"job (board|posting|site|search)", r"university|college|campus", r"^other$|other"]


def _heard_choice(opts: list[str]) -> str | None:
    for pat in HEARD_PREFS:
        hit = next((o for o in opts if re.search(pat, o, re.I) and not re.search(r"referr|employee|recruiter|agency", o, re.I)), None)
        if hit:
            return hit
    return None


def _degree_fallback(q: dict, value) -> str | None:
    from .forms import degree_fallback
    return degree_fallback(q.get("options") or [], str(value))


DEGREE_ALTS = {
    "master": ["Masters", "Master's", "Master's Degree", "Master of Science", "MS", "M.S.", "Master of Computer Science", "MCS", "Graduate Degree"],
    "bachelor": ["Bachelors", "Bachelor's", "Bachelor's Degree", "Bachelor of Science", "BS", "B.S.", "Undergraduate Degree"],
}


def _degree_alts(q: dict, e: dict) -> None:
    if e.get("degree_alts"):
        q["alts"], q["strict"] = list(e["degree_alts"]), True
    else:
        q["alts"] = DEGREE_ALTS.get(str(e.get("degree") or "").lower(), [])


def _fill1(page, q: dict, value) -> None:
    c = _cont(page, q)
    k = q["kind"]
    if k in ("text", "textarea"):
        el = c.locator("textarea" if k == "textarea" else "input").first
        _center(el)
        _type(el, str(value))
        el.press("Tab")
        if k == "text" and el.input_value().strip() != str(value).strip():
            _center(el)
            el.fill(str(value))
            el.press("Tab")
        return
    if k == "dropdown":
        b = c.locator('button[aria-haspopup="listbox"]').first
        _center(b)
        b.click(force=True)
        time.sleep(0.8)
        opts = _options(page)
        if not opts:
            close_popup(page)
            b.click(force=True)
            time.sleep(1.5)
            opts = _options(page)
        i = _match(opts, str(value), bool(q.get("strict")))
        if i is None and q.get("strict") and q.get("degree_fb"):
            from .forms import degree_fallback
            fb = degree_fallback(opts, q["degree_fb"])
            i = opts.index(fb) if fb else None
        if i is None:
            close_popup(page)
            raise RuntimeError(f"no dropdown option {value!r} in {opts[:60]}")
        page.locator(f'[data-jr-o="{i}"]').click()
        time.sleep(0.5)
        return
    if k == "prompt":
        path = value if isinstance(value, list) else [value]
        inp = c.locator("input").first
        _center(inp)
        inp.click(force=True)
        time.sleep(1)
        for depth in range(4):
            want = str(path[min(depth, len(path) - 1)])
            opts = _options(page)
            i = _match(opts, want, bool(q.get("strict")) and depth == 0)
            if q.get("prefer") and opts:
                both = [n for n, o in enumerate(opts) if want.lower() in o.lower() and q["prefer"].lower() in o.lower()]
                i = both[0] if both else i
            if (i is None or q.get("prefer")) and depth == 0:
                _type(inp, want)
                inp.press("Enter")
                time.sleep(2)
                opts = _options(page)
                i = _match(opts, want, bool(q.get("strict")))
                if q.get("prefer"):
                    both = [n for n, o in enumerate(opts) if q["prefer"].lower() in o.lower()]
                    i = both[0] if both else i
            if i is None and depth > 0 and opts:
                i = 0
            if i is None:
                close_popup(page)
                raise RuntimeError(f"no prompt option {want!r} in {opts[:60]}")
            page.locator(f'[data-jr-o="{i}"]').click()
            time.sleep(1.2)
            if c.locator('[data-automation-id="selectedItem"]').count():
                break
        close_popup(page)
        if not c.locator('[data-automation-id="selectedItem"]').count():
            raise RuntimeError(f"prompt {value!r} did not stick")
        return
    if k == "check":
        cb = c.locator('input[type="checkbox"]').first
        want = value in (True, "checked", "Yes", "yes")
        if cb.is_checked() != want:
            cb.click()
        return
    if k in ("radio", "checkbox"):
        for v in (value if isinstance(value, list) else [value]):
            i = q["options"].index(v)
            opt = page.locator(f'[data-jr-opt="{q["id"]}:{i}"]')
            oid = opt.get_attribute("id")
            lab = page.locator(f'label[for="{oid}"]') if oid else None
            if k == "checkbox" and lab is not None and lab.count() and lab.first.is_visible():
                _center(lab.first)
                lab.first.click()
                time.sleep(0.4)
            if not opt.is_checked():
                opt.click(force=True)
            if not opt.is_checked():
                opt.evaluate("e => (e.labels && e.labels[0] ? e.labels[0] : e).click()")
        return
    if k == "date":
        parts = (("Month", value[0]), ("Day", value[1]), ("Year", value[2])) if len(value) == 3 else (("Month", value[0]), ("Year", value[1]))
        for part, v in parts:
            if not v:
                continue
            disp = c.locator(f'[data-automation-id="dateSection{part}-display"]')
            inp = c.locator(f'input[data-automation-id="dateSection{part}-input"]')
            if not inp.count():
                continue
            target = disp.first if disp.count() and disp.first.is_visible() else inp.first
            _center(target)
            target.click(force=True)
            time.sleep(0.2)
            page.keyboard.type(str(v), delay=60)
            time.sleep(0.2)
        page.keyboard.press("Tab")
        return
    if k == "file":
        c.locator('input[type="file"]').first.set_input_files(value)
        time.sleep(3)
        return
    raise RuntimeError(f"unsupported Workday field kind {k}")


def step_name(page) -> str:
    el = visible(page, AID("progressBarActiveStep"))
    return re.sub(r"current step \d+ of \d+\s*", "", el.inner_text()).strip() if el else ""


def next_page(page) -> str:
    before = step_name(page)
    btn = visible(page, AID("pageFooterNextButton")) or visible(page, AID("bottom-navigation-next-button"))
    if not btn:
        return "no next button"
    btn.click()
    deadline = time.time() + 20
    while time.time() < deadline:
        time.sleep(1)
        if step_name(page) != before:
            return "ok"
        err = _error_text(page)
        if err:
            return err
    return "page did not advance"


PHONE_TYPES = ["Mobile", "Cell", "Pers Mobile", "Personal Mobile", "Mobile Phone", "Home"]


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


def direct_value(q: dict, facts: dict):
    key = q["key"]
    table = {
        "legalName--firstName": facts.get("legal_first_name"),
        "legalName--lastName": facts.get("legal_last_name"),
        "legalName--middleName": None,
        "preferredName--firstName": facts.get("preferred_name"),
        "preferredName--lastName": facts.get("last_name"),
        "addressLine1": facts.get("address_line1"),
        "city": facts.get("city"),
        "postalCode": facts.get("postal_code"),
        "phoneNumber": _digits(facts.get("phone")),
        "email": facts.get("email"),
    }
    if key in table:
        return table[key] or None
    if key == "preferredCheck":
        return "checked" if facts.get("preferred_name") and facts.get("preferred_name") != facts.get("legal_first_name") else None
    if key == "countryRegion":
        return facts.get("state")
    if key == "phoneType":
        for want in PHONE_TYPES:
            if _match(q["options"], want) is not None:
                return q["options"][_match(q["options"], want)]
    if key in ("extension", "phoneExtension"):
        return ""
    return None


def page_questions(page) -> list[dict]:
    qs = extract(page)
    for q in qs:
        try:
            if q["kind"] == "dropdown" and not q["value"]:
                q["options"] = [o for o in dropdown_options(page, q) if not re.match(r"^select one$", o, re.I)]
            elif q["kind"] == "prompt" and not q["value"]:
                q["options"] = prompt_options(page, q)
        except Exception:
            close_popup(page)
    return qs


KIND_MAP = {"text": "text", "textarea": "textarea", "dropdown": "select", "prompt": "combobox",
            "radio": "radio", "checkbox": "checkbox", "check": "checkbox"}


def _needs(q: dict) -> bool:
    if q["kind"] in ("text", "textarea", "dropdown", "prompt", "radio"):
        return not q["value"]
    if q["kind"] == "check":
        return q["value"] != "checked"
    return q["kind"] in ("checkbox", "file", "date")


def _norm(v) -> str:
    v = str(v or "")
    d = re.sub(r"\D", "", v)
    return d[-10:] if len(d) >= 7 and len(d) >= len(re.sub(r"\W", "", v)) - 2 else re.sub(r"\W", "", v).lower()


def _sig(q: dict) -> str:
    return f"{q['section']}|{q['key']}|{q['label']}"


def fill_page(page, applicant: dict, job: dict, model: str, resume: str, extra=None) -> dict:
    from . import answer
    facts = answer.job_facts(applicant, job, [])
    res = {"answered": [], "holds": [], "errors": [], "short_answers": []}
    done = set()
    for _ in range(4):
        qs = []
        for q in page_questions(page):
            if _sig(q) in done:
                continue
            dv = (extra(q) if extra else None) or direct_value(q, facts)
            if _needs(q) or (dv and q["kind"] in ("text", "dropdown") and _norm(dv) != _norm(q["value"])):
                qs.append(q)
        if not qs:
            break
        llm = []
        for q in qs:
            done.add(_sig(q))
            v = extra(q) if extra else None
            if v is None:
                v = direct_value(q, facts)
            if v is None and q["kind"] in ("dropdown", "prompt") and re.search(r"how did you (hear|find|learn)|where did you (hear|find)|referral source|source of (application|referral)", q["label"], re.I):
                v = _heard_choice(q.get("options") or [])
            if v is None and q["kind"] == "prompt" and re.search(r"skill", q["label"] + " " + q["key"], re.I) and applicant.get("skills"):
                try:
                    res["answered"].append({"label": q["label"], "value": add_skills(page, q, applicant["skills"])})
                except Exception as e:
                    res["errors"].append(f"{q['label']}: {str(e).splitlines()[0][:300]}")
                continue
            if v is None and q["kind"] == "file":
                v = resume if re.search(r"resume|cv|upload", q["label"] + q["key"], re.I) else None
                if v is None:
                    continue
            if v is None and q["kind"] == "date" and re.search(r"^\s*(today'?s )?date\s*\*?$|today'?s date|current date|signature date|date signed|^\s*i (understand|certify|acknowledge|attest|agree)|by (signing|entering)", q["label"], re.I):
                v = (time.strftime("%m"), time.strftime("%d"), time.strftime("%Y"))
            if v is None and q["kind"] == "date" and facts.get("start_date_iso") and re.search(r"start(ing)? date|available to (start|begin)|earliest .*(start|begin)|when (can|could|would) you (start|begin)|(when|date) .*able to (start|begin|join)|availab", q["label"], re.I):
                y, m, d = facts["start_date_iso"].split("-")
                v = (m, d, y)
            if v is None and q["kind"] == "date" and re.search(r"graduat|complet(ed|ion) (of )?(your )?(studies|degree)", q["label"], re.I):
                ed = ((applicant.get("history") or {}).get("education") or [{}])[0]
                if ed.get("end_year"):
                    v = (_month(ed.get("end_month")), "15", ed["end_year"])
            if v is None and q["kind"] == "date":
                if q["required"]:
                    res["holds"].append(f"date field with no rule: {q['label']}")
                continue
            if v == "":
                continue
            if v is not None:
                try:
                    fill(page, q, v)
                    res["answered"].append({"label": q["label"], "value": "(resume file)" if q["kind"] == "file" else v})
                except Exception as e:
                    res["errors"].append(f"{q['label']}: {str(e).splitlines()[0][:700]}")
                continue
            llm.append(q)
        if not llm:
            continue
        conv = []
        for q in llm:
            label = f"{q['section']}: {q['label']}" if q["section"] and q["section"].lower() not in q["label"].lower() else q["label"]
            opts = [q["label"]] if q["kind"] == "check" else q["options"]
            conv.append({"id": q["id"], "kind": KIND_MAP[q["kind"]], "label": label, "required": q["required"],
                         "options": opts, "name": q["key"], "itype": "number" if q["kind"] == "text" and re.search(r"salary|compensation|pay expectation|desired (base|pay)", q["label"], re.I) else q.get("itype", "text")})
        p = answer.plan(conv, applicant, job, model)
        res["holds"] += p["holds"]
        res["short_answers"] += p["short_answers"]
        by = {q["id"]: q for q in llm}
        for qid, v in p["fills"].items():
            q = by[qid]
            if q["kind"] == "check":
                v = "checked"
            try:
                fill(page, q, v)
                res["answered"].append({"label": q["label"], "value": v})
            except Exception as e:
                res["errors"].append(f"{q['label']}: {str(e).splitlines()[0][:700]}")
    time.sleep(1)
    for q in page_questions(page):
        if q["kind"] != "text" or q["value"].strip():
            continue
        hit = next((a for a in res["answered"] if a["label"] == q["label"] and isinstance(a["value"], str) and a["value"]), None)
        if hit:
            try:
                el = _cont(page, q).locator("input").first
                _center(el)
                el.click()
                el.fill("")
                el.press_sequentially(hit["value"], delay=40)
                el.press("Tab")
                time.sleep(0.5)
            except Exception as e:
                res["errors"].append(f"{q['label']}: refill failed: {str(e).splitlines()[0][:200]}")
    return res


MONTHS = {m: f"{i:02d}" for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                               "september", "october", "november", "december"], 1)}


def _month(name) -> str:
    return MONTHS.get(str(name or "").strip().lower(), "")


def _count_blocks(page, prefix: str) -> int:
    return page.evaluate("(p) => [...document.querySelectorAll('[role=group][aria-labelledby]')].filter(g => g.offsetParent && new RegExp('^' + p + '-\\\\d+-panel$').test(g.getAttribute('aria-labelledby'))).length", prefix)


def ensure_blocks(page, section_id: str, want: int) -> None:
    for _ in range(want + 2):
        if _count_blocks(page, section_id) >= want:
            return
        btn = page.locator(f'[role="group"][aria-labelledby="{section_id}-section"] [data-automation-id="add-button"]')
        if not btn.count():
            return
        btn.last.scroll_into_view_if_needed()
        btn.last.click()
        time.sleep(1.5)


def experience_extra(applicant: dict):
    hist = applicant.get("history") or {}
    jobs = hist.get("employment") or []
    schools = hist.get("education") or []
    facts = applicant.get("facts") or {}

    def extra(q):
        m = re.match(r"^(Work Experience|Work or Other Experience|Work History|Professional Experience|Education|Websites) (\d+)$", q["section"])
        if q["key"] == "linkedInAccount":
            return facts.get("linkedin") or ""
        if not m:
            return None
        sec, i = m.group(1), int(m.group(2)) - 1
        if sec not in ("Education", "Websites"):
            sec = "Work Experience"
        if sec == "Websites":
            return facts.get("github") or facts.get("website") or None
        if sec == "Work Experience":
            e = jobs[i] if i < len(jobs) else {}
            return {
                "jobTitle": e.get("title"), "companyName": e.get("company"), "location": e.get("location") or "",
                "currentlyWorkHere": "", "roleDescription": e.get("description") or "",
                "startDate": (_month(e.get("start_month")), e.get("start_year")),
                "endDate": (_month(e.get("end_month")), e.get("end_year")),
            }.get(q["key"])
        e = schools[i] if i < len(schools) else {}
        k = q["key"].lower()
        if "school" in k or "university" in k or "institution" in k:
            if q["kind"] == "prompt":
                q["prefer"] = e.get("school_prefer")
                return e.get("school") or e.get("school_name")
            return e.get("school_name") or e.get("school")
        if "degree" in k:
            _degree_alts(q, e)
            return e.get("degree")
        if "field" in k or "study" in k or "major" in k:
            q["alts"] = list(e.get("discipline_alts") or [])
            return e.get("discipline")
        if q["key"] in ("degree", "fieldOfStudy"):
            if q["key"] == "degree":
                _degree_alts(q, e)
            else:
                q["alts"] = list(e.get("discipline_alts") or [])
        return {
            "schoolName": e.get("school_name") or e.get("school"), "degree": e.get("degree"),
            "fieldOfStudy": e.get("discipline"), "gradeAverage": e.get("gpa") or "",
            "firstYearAttended": ("", e.get("start_year")), "lastYearAttended": ("", e.get("end_year")),
        }.get(q["key"])

    return extra


DONE_RE = re.compile(r"application (has been |was )?(successfully )?submitted|thank you for (applying|your application)|congratulations|you('|’)ve applied|successfully applied", re.I)


def in_candidate_home(page, url: str, title: str) -> bool:
    u = urlparse(url)
    parts = [p for p in u.path.split("/") if p]
    site = parts[1] if parts and re.match(r"^[a-z]{2}-[A-Z]{2}$", parts[0]) and len(parts) > 1 else (parts[0] if parts else "")
    page.goto(f"{u.scheme}://{u.netloc}/{parts[0] + '/' if site != parts[0] else ''}{site}/userHome", wait_until="domcontentloaded")
    deadline = time.time() + 20
    today = time.strftime("%B %-d, %Y")
    while time.time() < deadline:
        time.sleep(1.5)
        body = page.inner_text("body")
        if "My Applications" in body:
            i = body.find(title[:40]) if title else -1
            return i >= 0 and today in body[i:i + 300]
    return False


def apply(page, job: dict, applicant: dict, opts: dict, mail_creds: tuple | None, shot: str) -> tuple[str, str, dict]:
    url = job["url"]
    detail = {"platform": "workday", "form_url": url, "screenshot": shot, "answered": [], "holds": [], "short_answers": []}
    s = start_application(page, url)
    if s == "closed":
        return "closed", "posting no longer open", detail
    if s != "ok":
        page.screenshot(path=shot, full_page=True)
        return "failed", "could not open the Workday application", detail
    email = (applicant.get("facts") or {}).get("email")
    status, why = authenticate(page, url, email, mail_creds)
    detail["account"] = why
    if status != "ok":
        page.screenshot(path=shot, full_page=True)
        return status, why, detail
    time.sleep(3)
    seen = []
    for _ in range(10):
        name = step_name(page)
        seen.append(name)
        if name == "Review":
            detail["review"] = page.inner_text("body")[:20000]
            page.screenshot(path=shot, full_page=True)
            detail["history_check"] = missing = forms.missing_history(detail["review"], applicant, bool(re.search(r"\n(Work Experience|Work or Other Experience|Professional Experience|Work History|Employment History)\b", detail["review"])), bool(re.search(r"\nEducation\b", detail["review"])), bool(re.search(r"field of study|discipline|major", detail["review"], re.I)))
            print(f"history check (Workday review): missing={missing or 'none'}", flush=True)
            if missing and not opts["dry_run"]:
                return "held", f"history check failed, missing {', '.join(missing)}", detail
            if opts["dry_run"]:
                return "dry_run", "reached Review, not submitted", detail
            btn = visible(page, AID("pageFooterNextButton")) or visible(page, AID("bottom-navigation-next-button"))
            if not btn:
                return "failed", "no Submit button on Review", detail
            btn.click()
            deadline = time.time() + 40
            while time.time() < deadline:
                time.sleep(1.5)
                body = page.inner_text("body")
                if DONE_RE.search(body):
                    page.screenshot(path=shot.replace(".png", "-after.png"), full_page=True)
                    return "submitted", "Workday confirmation shown", detail
                if step_name(page) != "Review" and not visible(page, AID("progressBar")):
                    time.sleep(4)
                    if DONE_RE.search(page.inner_text("body")) or in_candidate_home(page, url, job.get("title") or ""):
                        page.screenshot(path=shot.replace(".png", "-after.png"), full_page=True)
                        return "submitted", "listed in Workday candidate home", detail
                err = _error_text(page)
                if err:
                    return "failed", f"submit rejected: {err}", detail
            page.screenshot(path=shot.replace(".png", "-after.png"), full_page=True)
            return "failed", "no confirmation after Submit", detail
        extra = None
        if name == "My Experience":
            hist = applicant.get("history") or {}
            wid = page.evaluate("() => { const g = [...document.querySelectorAll('[role=group][aria-labelledby$=\"-section\"]')].map(g => g.getAttribute('aria-labelledby').replace(/-section$/, '')).find(i => /experience|work/i.test(i) && !/education/i.test(i)); return g || 'Work-Experience'; }")
            ensure_blocks(page, wid, len(hist.get("employment") or []))
            ensure_blocks(page, "Education", len(hist.get("education") or []))
            ensure_blocks(page, "Websites", 1)
            extra = experience_extra(applicant)
        r = fill_page(page, applicant, job, opts["model"], opts["resume"], extra=extra)
        detail["answered"] += [{"label": f"[{name}] {a['label']}", "value": a["value"]} for a in r["answered"]]
        detail["short_answers"] += r["short_answers"]
        if r["holds"] or r["errors"]:
            detail["holds"] += r["holds"]
            detail["fill_errors"] = r["errors"]
            page.screenshot(path=shot, full_page=True)
            why = (r["holds"] or [f"could not fill: {r['errors'][0]}"])[0]
            return "held", f"[{name}] {why}", detail
        nx = next_page(page)
        if nx != "ok" and re.search(r"required and must have a value", nx):
            time.sleep(2)
            r2 = fill_page(page, applicant, job, opts["model"], opts["resume"], extra=extra)
            detail["answered"] += [{"label": f"[{name}] (refill) {a['label']}", "value": a["value"]} for a in r2["answered"]]
            nx = next_page(page)
        if nx != "ok":
            page.screenshot(path=shot, full_page=True)
            return "held", f"[{name}] could not continue: {nx}", detail
        time.sleep(2)
    return "failed", f"too many steps: {seen}", detail
