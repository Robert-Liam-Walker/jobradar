import os
import random
import time

SIGNIN = "https://accounts.google.com/ServiceLogin?continue=https://www.google.com/about/careers/applications/"


def _human_type(page, text: str) -> None:
    for ch in text:
        page.keyboard.type(ch)
        time.sleep(random.uniform(0.06, 0.18))


def _click_next(page) -> None:
    btn = page.get_by_role("button", name="Next")
    if btn.count():
        box = btn.first.bounding_box()
        if box:
            page.mouse.move(box["x"] + box["width"] / 2 + random.uniform(-8, 8), box["y"] + box["height"] / 2 + random.uniform(-4, 4), steps=12)
            time.sleep(random.uniform(0.2, 0.5))
            page.mouse.down()
            time.sleep(random.uniform(0.05, 0.12))
            page.mouse.up()
            return
    page.keyboard.press("Enter")


def signed_in(page) -> bool:
    page.goto("https://myaccount.google.com/", wait_until="domcontentloaded")
    time.sleep(3)
    return page.url.startswith("https://myaccount.google.com")


def login(page, email: str, password: str, wait_2fa: int = 120) -> str:
    if signed_in(page):
        return "already signed in"
    page.goto(SIGNIN, wait_until="domcontentloaded")
    time.sleep(random.uniform(1.5, 2.5))
    box = page.locator('#identifierId, input[type="email"]').first
    box.wait_for(timeout=45000)
    box.click()
    time.sleep(random.uniform(0.3, 0.7))
    _human_type(page, email)
    time.sleep(random.uniform(0.4, 0.9))
    _click_next(page)
    deadline = time.time() + 25
    while time.time() < deadline:
        time.sleep(1)
        body = page.inner_text("body")
        if "may not be secure" in body or "Couldn’t sign you in" in body or "Couldn't sign you in" in body:
            return "blocked: Google says this browser may not be secure"
        if page.locator('input[type="password"]').count() and page.locator('input[type="password"]').first.is_visible():
            break
        if "/challenge/pk" in page.url or "passkey" in body.lower():
            other = page.get_by_role("button", name="Try another way")
            if other.count():
                time.sleep(random.uniform(0.8, 1.5))
                other.first.click()
                time.sleep(2.5)
                opt = page.get_by_text("Enter your password", exact=False)
                if opt.count():
                    opt.first.click()
                    time.sleep(2.5)
    else:
        return f"password page never appeared ({page.url[:80]})"
    pw = page.locator('input[type="password"]').first
    pw.click()
    time.sleep(random.uniform(0.3, 0.7))
    _human_type(page, password)
    time.sleep(random.uniform(0.4, 0.9))
    if pw.input_value() != password:
        return f"typed password did not match ({len(pw.input_value())} of {len(password)} chars); not submitted"
    _click_next(page)
    deadline = time.time() + wait_2fa
    tapped = False
    while time.time() < deadline:
        time.sleep(2)
        url = page.url
        if "/challenge/selection" in url and not tapped:
            opt = page.get_by_text("Tap Yes on your phone", exact=False)
            if opt.count():
                opt.first.click()
                tapped = True
                continue
        if "myaccount.google.com" in url or "/about/careers" in url:
            return "signed in"
        body = page.inner_text("body")
        if "Wrong password" in body:
            return "wrong password"
        if "may not be secure" in body:
            return "blocked: Google says this browser may not be secure"
    return f"timed out waiting for 2-step verification ({page.url[:80]})"
