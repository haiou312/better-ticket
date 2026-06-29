#!/usr/bin/env python3
"""
Grab Better (GLL) badminton courts -- Playwright automation script.

Flow: open the by-time page -> (log in) -> grab loop: refresh the page, check the
target time slots by priority to see if they are bookable, and as soon as one is
bookable click Book -> Add to basket -> stop at the basket; you complete payment manually.

How we decide "is there a space" (verified in practice): a bookable slot's card contains an
    <a href=".../by-time/slot/<HH:MM-HH:MM>/<id>">Book</a>
A fully booked slot has no such <a>, only a <button>Book</button> with no href.

Usage examples:
    # Put your account/password in .env (see .env.example), or enter them interactively at runtime
    uv run python book.py \
        --venue finsbury-leisure-centre \
        --activity badminton-40min \
        --date 2026-06-03 \
        --times "17:20-18:00" "18:00-18:40"

    # Grab mode: start hammering refresh at exactly 09:00:00 (the moment slots are released)
    uv run python book.py --date 2026-06-10 --times "17:20-18:00" "18:00-18:40" \
        --start-at 09:00 --interval 0.4 --max-minutes 5

    # Just view what is currently bookable, without logging in or placing an order
    uv run python book.py --date 2026-06-03 --list

    # Dry run: log in and grab but do not actually add to basket (validate flow/selectors)
    uv run python book.py --date 2026-06-03 --times "17:20-18:00" --dry-run
"""
import argparse
import datetime as dt
import getpass
import os
import re
import sys
import time

from dotenv import load_dotenv
from playwright.sync_api import (
    Error as PWError,
    TimeoutError as PWTimeout,
    sync_playwright,
)

BYTIME_URL = "https://bookings.better.org.uk/location/{venue}/{activity}/{date}/by-time"
BASKET_URL = "https://bookings.better.org.uk/basket"
CHECKOUT_URL = "https://bookings.better.org.uk/basket/checkout"
BOOKINGS_URL = "https://myaccount.better.org.uk/bookings/upcoming"
USER_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".browser-profile")
SHOT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")


def log(msg: str) -> None:
    ts = dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    print(f"[{ts}] {msg}", flush=True)


def norm_frag(t: str) -> str:
    """'17:20 - 18:00' / '17:20-18:00' -> '17:20-18:00' (used to match the slot href)."""
    return t.replace(" ", "")


def pretty(t: str) -> str:
    """'17:20-18:00' -> '17:20 - 18:00' (used for display)."""
    frag = norm_frag(t)
    return frag.replace("-", " - ", 1) if frag.count("-") >= 1 else frag


def shot(page, name: str) -> None:
    os.makedirs(SHOT_DIR, exist_ok=True)
    path = os.path.join(SHOT_DIR, f"{name}.png")
    try:
        page.screenshot(path=path)
        log(f"  📸 screenshot: {path}")
    except PWError as e:
        log(f"  (screenshot failed: {e})")


# ---------------------------------------------------------------- cookies / login

def dismiss_cookies(page) -> None:
    """OneTrust cookie popup -- reject non-essential cookies (keep essential functional cookies).

    The .onetrust-pc-dark-filter overlay intercepts clicks and must be made to disappear;
    if it lingers, remove it with JS as a fallback.
    """
    try:
        btn = page.locator("#onetrust-reject-all-handler")
        try:
            btn.wait_for(state="visible", timeout=6000)
            btn.click(timeout=3000)
            log("Rejected non-essential cookies")
        except PWTimeout:
            pass  # there may be no banner (choice already remembered)
        # wait for the overlay/banner to disappear
        try:
            page.wait_for_selector(
                "#onetrust-banner-sdk, .onetrust-pc-dark-filter",
                state="hidden", timeout=4000,
            )
        except PWTimeout:
            pass
    except PWError:
        pass
    # fallback: remove the OneTrust overlay/container no matter what, to avoid blocking later clicks
    try:
        page.evaluate(
            "() => document.querySelectorAll("
            "'#onetrust-consent-sdk, .onetrust-pc-dark-filter, #onetrust-banner-sdk')"
            ".forEach(e => e.remove())"
        )
    except PWError:
        pass


def is_logged_in(page) -> bool:
    """After login the basket area no longer shows 'Log in to add items', and the nav has no 'Log in' button."""
    try:
        if page.get_by_text("Log in to add items", exact=False).count() > 0:
            return False
        # the nav Log in button has data-testid="login"; it disappears after login
        return page.locator('[data-testid="login"]').count() == 0
    except PWError:
        return False


def login(page, username: str, password: str) -> None:
    if is_logged_in(page):
        log("Already logged in (reused the browser session), skipping login")
        return
    log("Opening the login popup ...")
    dismiss_cookies(page)  # do this again as insurance, to prevent the overlay from blocking clicks
    login_btn = page.locator('[data-testid="login"]')
    if login_btn.count() == 0:
        login_btn = page.get_by_role("button", name=re.compile(r"^log\s*in$", re.I))
    login_btn.first.click()
    page.wait_for_selector("#username", state="visible", timeout=15000)
    page.fill("#username", username)
    page.fill("#password", password)
    log("Submitting login ...")
    # the submit button in the popup is type=submit
    page.locator('button[type="submit"]').filter(
        has_text=re.compile(r"log\s*in", re.I)
    ).first.click()
    # login succeeded -> #username disappears from the DOM
    try:
        page.wait_for_selector("#username", state="detached", timeout=20000)
    except PWTimeout:
        shot(page, "login-failed")
        raise SystemExit(
            "Login seems to have failed (the username/password fields are still present). "
            "Please check your account/password; see the screenshot at shots/login-failed.png"
        )
    page.wait_for_timeout(1000)
    if not is_logged_in(page):
        shot(page, "login-uncertain")
        log("⚠️ Login state is uncertain, please see shots/login-uncertain.png; continuing anyway.")
    else:
        log("✅ Login succeeded")


# ---------------------------------------------------------------- availability detection / ordering

# Read each card's time / number of free spaces / whether fully booked / Book anchor href in one pass.
# Key: the number of free spaces is in the <span spaces="N"> attribute. A "Multiple" multi-court
# card keeps its anchor even at 0 spaces, so deciding "there is a space" must check spaces>0,
# not just whether the anchor exists.
_READ_CARDS_JS = r"""
() => {
  const cards = document.querySelectorAll('[class*="ClassCardComponent__Wrap"]');
  const out = [];
  cards.forEach(card => {
    const timeEl = card.querySelector('[class*="ClassCardComponent__ClassTime"]');
    const time = timeEl ? timeEl.textContent.trim() : '';
    const spacesEl = card.querySelector('span[spaces]');
    const spaces = spacesEl ? parseInt(spacesEl.getAttribute('spaces'), 10) : 0;
    const fully = !!card.querySelector('[class*="FullyBooked__"]');
    const a = card.querySelector('a[href*="/slot/"]');
    out.push({ time, spaces: isNaN(spaces) ? 0 : spaces, fully, href: a ? a.getAttribute('href') : null });
  });
  return out;
}
"""


def read_cards(page) -> list:
    """Return [{time:'17:20-18:00', spaces:int, fully:bool, href:str|None}, ...]."""
    rows = page.evaluate(_READ_CARDS_JS)
    for r in rows:
        r["time"] = norm_frag(r.get("time", ""))
    return rows


def bookable_map(page) -> dict:
    """{slot frag: card info}, containing only slots with spaces>0 and an anchor (truly bookable)."""
    out = {}
    for r in read_cards(page):
        if r["time"] and not r["fully"] and r["spaces"] > 0 and r["href"]:
            out[r["time"]] = r
    return out


def slot_anchor(page, frag: str):
    """Return that slot's Book <a> (used to click into the detail view)."""
    return page.locator(f'a[href*="/slot/{frag}/"]')


def available_times(page, frags) -> list:
    book = bookable_map(page)
    return [f for f in frags if f in book]


def add_to_basket(page, frag: str, dry_run: bool) -> bool:
    """Click that slot's Book -> click Add to basket in the detail view. Return True on success."""
    disp = pretty(frag)
    anchor = slot_anchor(page, frag).first
    if anchor.count() == 0:
        return False
    log(f"🎯 {disp} is bookable! Clicking in ...")
    anchor.scroll_into_view_if_needed(timeout=3000)
    anchor.click()

    # find Add to basket in the detail page/popup (some 'Multiple' venues may require picking a specific court first)
    add_btn = page.get_by_role("button", name=re.compile(r"add to basket", re.I))
    try:
        add_btn.first.wait_for(state="visible", timeout=10000)
    except PWTimeout:
        # perhaps it's 'Multiple' and we must first click Book for a specific court before Add to basket appears
        log("  'Add to basket' did not appear directly, trying to select a specific court ...")
        shot(page, f"detail-{frag.replace(':','')}")
        court_book = page.get_by_role("button", name=re.compile(r"^book(\s*now)?$", re.I))
        if court_book.count():
            court_book.first.click()
            try:
                add_btn.first.wait_for(state="visible", timeout=8000)
            except PWTimeout:
                shot(page, f"no-add-btn-{frag.replace(':','')}")
                log("  ❌ Still could not find 'Add to basket', skipping (screenshot saved, you can adjust from it).")
                return False
        else:
            shot(page, f"no-add-btn-{frag.replace(':','')}")
            log("  ❌ The detail page has neither 'Add to basket' nor a court button, skipping.")
            return False

    if dry_run:
        log(f"  [dry-run] Detected that it can be added to basket, but --dry-run does not actually click. {disp}")
        shot(page, f"dryrun-{frag.replace(':','')}")
        return True

    # default court available -> it auto-enables shortly; default is full (FULL) -> pick a non-full court from the dropdown
    if not _wait_add_enabled(page, timeout=4000):
        _select_available_court(page)
        _wait_add_enabled(page, timeout=6000)

    add_btn.first.click()
    page.wait_for_timeout(1500)
    log(f"  🛒 Clicked Add to basket ({disp})")
    shot(page, f"added-{frag.replace(':','')}")
    return True


# ---- robust single-court add-to-basket (reused by weekly_grab to grab multiple courts) ----

def basket_count(page) -> int:
    """Read the number on the nav basket badge (0 when empty)."""
    try:
        return int(page.evaluate(r"""
        () => {
          const a = document.querySelector('a[href$="/basket"]');
          if (!a) return 0;
          const m = (a.innerText || '').match(/\d+/);
          return m ? parseInt(m[0], 10) : 0;
        }
        """))
    except (PWError, TypeError, ValueError):
        return 0


def _wait_add_enabled(page, timeout=10000) -> bool:
    """Wait for Add to basket in the 'Your selection' popup to become visible and enabled."""
    try:
        page.wait_for_function(
            "() => { const b=[...document.querySelectorAll('button')]"
            ".find(x=>/add to basket/i.test(x.innerText||'')); "
            "return b && !b.disabled && b.offsetParent !== null; }",
            timeout=timeout,
        )
        return True
    except PWTimeout:
        return False


def _wait_basket_increase(page, before: int, timeout=6000) -> bool:
    try:
        page.wait_for_function(
            "(before) => { const a=document.querySelector('a[href$=\"/basket\"]'); "
            "const m=a?(a.innerText||'').match(/\\d+/):null; "
            "const n=m?parseInt(m[0],10):0; return n>before; }",
            arg=before, timeout=timeout,
        )
        return True
    except PWTimeout:
        return False


def _dismiss_modal(page) -> None:
    """Close the 'Your selection' popup (press Esc / click the close X)."""
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
    except PWError:
        pass


def _select_available_court(page) -> bool:
    """In the popup, 'Select location' is a react-select dropdown that may default to a full court
    (FULL - Court X), which disables Add to basket. Open the dropdown and pick the first court
    that does not contain 'FULL'."""
    ctrl = page.locator('[class*="LocationSelectionComponent__LocationSelect"]').first
    if ctrl.count() == 0:
        return False
    try:
        ctrl.click(timeout=3000)
        page.wait_for_selector('[id*="-option-"]', timeout=3000)
    except PWError:
        return False
    opt_id = page.evaluate(
        "() => { const o=[...document.querySelectorAll('[id*=\"-option-\"]')]"
        ".find(e => !/full/i.test(e.innerText||'')); return o ? o.id : null; }"
    )
    if not opt_id:
        return False
    try:
        page.locator(f"#{opt_id}").click(timeout=3000)
        page.wait_for_timeout(400)
        return True
    except PWError:
        return False


def add_one_court(page, frag: str, attempts: int = 2) -> bool:
    """Grab one court for that slot: click Book -> wait for Add to basket to be enabled -> click -> confirm basket +1.

    Return True on success. Waits for the popup to be ready before clicking (to avoid clicking a
    disabled button); retries on failure. Suitable for calling repeatedly at the same time to grab
    multiple courts (the system auto-assigns the next free court each time).
    """
    disp = pretty(frag)
    for attempt in range(1, attempts + 1):
        anchor = slot_anchor(page, frag).first
        if anchor.count() == 0:
            return False  # this slot no longer has a bookable anchor (fully booked / grabbed by someone else)
        before = basket_count(page)
        try:
            anchor.scroll_into_view_if_needed(timeout=3000)
            anchor.click()
        except PWError:
            page.wait_for_timeout(400)
            continue
        # wait for the popup to appear (Add to basket button visible, possibly still disabled)
        try:
            page.locator('button:has-text("Add to basket")').first.wait_for(
                state="visible", timeout=8000)
        except PWTimeout:
            log(f"  ⚠️ {disp} popup did not appear (attempt {attempt}), retrying")
            _dismiss_modal(page)
            continue
        # default court available -> it auto-enables shortly; default is full (FULL) -> pick a non-full court from the dropdown
        if not _wait_add_enabled(page, timeout=4000):
            _select_available_court(page)
            if not _wait_add_enabled(page, timeout=6000):
                log(f"  ⚠️ {disp} Add to basket still not ready after selecting a court (attempt {attempt}), retrying")
                shot(page, f"notready-{frag.replace(':','')}")
                _dismiss_modal(page)
                continue
        try:
            page.locator('button:has-text("Add to basket")').first.click()
        except PWError:
            _dismiss_modal(page)
            continue
        if _wait_basket_increase(page, before, timeout=6000):
            log(f"  🛒 Added to basket: {disp} (basket {before}->{before + 1})")
            page.wait_for_timeout(600)
            return True
        log(f"  ⚠️ {disp} basket did not increase after adding (attempt {attempt})")
        _dismiss_modal(page)
    return False


def go_to_payment(page) -> None:
    """Go from the basket to the /basket/checkout payment page, then stop.

    Safety red line: never tick 'I agree to Terms and Conditions', never click 'Pay ... now'.
    Payment is decided and completed manually by you.
    """
    log("Entering the checkout/payment page ...")
    btn = page.get_by_role("link", name=re.compile(r"checkout now", re.I))
    if btn.count() == 0:
        btn = page.get_by_role("button", name=re.compile(r"checkout now", re.I))
    try:
        if btn.count() > 0:
            btn.first.click(timeout=8000)
        else:
            page.goto(CHECKOUT_URL, wait_until="domcontentloaded", timeout=30000)
    except PWError:
        page.goto(CHECKOUT_URL, wait_until="domcontentloaded", timeout=30000)

    # wait for the payment page to be ready (Terms / Pay button appears)
    try:
        page.wait_for_selector("text=Terms and Conditions", timeout=15000)
    except PWTimeout:
        page.wait_for_timeout(3000)
    shot(page, "payment-page")
    log("🧾 Reached the payment page (/basket/checkout).")
    log("⛔ The script stops here -- it will not tick the terms or click Pay. Whether to pay is up to you in the browser.")


def clear_basket(page) -> None:
    """Empty the basket (remove all unpaid temporary holds)."""
    page.goto(BASKET_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    removed = 0
    while True:
        btn = page.locator('[data-testid="basketRemoveButton"]')
        if btn.count() == 0:
            break
        try:
            btn.first.click(timeout=5000)
            removed += 1
            page.wait_for_timeout(1500)
        except PWError:
            break
        if removed > 20:
            break
    log(f"Emptied the basket (removed {removed} item(s)).")


def parse_basket(text: str) -> list:
    """Parse items from the basket page text, returning [{start, end, court, date}, ...]. Pure function (unit-testable).

    Each item looks like: Date: Wed 03 June 2026 ... Time: 16:00 - 16:40 (40min) ... Location: Court 1
    """
    items = []
    for m in re.finditer(
        r"Time:\s*(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2}).*?Location:\s*([^\n]+)",
        text, re.S,
    ):
        items.append({"start": m.group(1), "end": m.group(2),
                      "court": m.group(3).strip()})
    dates = re.findall(r"Date:\s*([^\n]+)", text)
    for i, it in enumerate(items):
        it["date"] = dates[i].strip() if i < len(dates) else ""
    return items


def read_basket(page) -> list:
    """Read the items in the basket (used for the email summary) = scrape page text + parse_basket."""
    page.goto(BASKET_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    return parse_basket(page.inner_text("body"))


# ---------------------------------------------------------------- confirmed bookings (source of truth)

def parse_confirmed_bookings(text: str) -> list:
    """Parse confirmed bookings from the myaccount bookings page text, returning
    [{date:'YYYY-MM-DD', start:'HH:MM', end:'HH:MM', court:'Court 5'}, ...]. Pure function (unit-testable).

    Each entry looks like: '10 Jun 2026' / '18:00 - 18:40' / ... / 'Court 1, Finsbury Leisure Centre'.
    """
    out = []
    for m in re.finditer(
        r"(\d{2})\s+([A-Za-z]{3})\s+(\d{4})\s+(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2}).*?(Court\s+\d+)",
        text, re.S,
    ):
        dd, mon, yyyy, start, end, court = m.groups()
        try:
            iso = dt.datetime.strptime(f"{dd} {mon} {yyyy}", "%d %b %Y").date().isoformat()
        except ValueError:
            continue
        out.append({"date": iso, "start": start, "end": end, "court": court.strip()})
    return out


def read_confirmed_bookings(page) -> list:
    """Read confirmed (upcoming) bookings from myaccount = scrape page text + parse_confirmed_bookings."""
    page.goto(BOOKINGS_URL, wait_until="domcontentloaded", timeout=40000)
    try:
        page.wait_for_selector("text=/\\d{2}:\\d{2}\\s*-\\s*\\d{2}:\\d{2}/", timeout=8000)
    except PWTimeout:
        pass
    page.wait_for_timeout(1500)
    return parse_confirmed_bookings(page.inner_text("body"))


def hold_open(page, minutes: float = 30) -> None:
    """Keep the headed browser open until you close the window (or it times out), so you can view/take over payment."""
    log(f"Keeping the browser open (up to {minutes:.0f} minutes, or until you close the window manually) ...")
    try:
        page.wait_for_event("close", timeout=minutes * 60 * 1000)
    except PWTimeout:
        pass
    except PWError:
        pass


# ---------------------------------------------------------------- main grab loop

def parse_start_at(start_at: str, now: "dt.datetime") -> "dt.datetime":
    """Parse 'HH:MM' / 'HH:MM:SS' / ISO into a target datetime (relative to now). Pure function (unit-testable).
    When given only HH:MM(:SS), use that time today; if it has already passed, roll over to tomorrow.
    Raise ValueError if it cannot be parsed."""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%H:%M:%S", "%H:%M"):
        try:
            parsed = dt.datetime.strptime(start_at, fmt)
        except ValueError:
            continue
        if fmt in ("%H:%M:%S", "%H:%M"):
            target = now.replace(hour=parsed.hour, minute=parsed.minute,
                                 second=parsed.second, microsecond=0)
            if target <= now:  # already passed today -> roll over to tomorrow
                target += dt.timedelta(days=1)
            return target
        return parsed
    raise ValueError(f"Cannot parse time: {start_at!r}")


def wait_until(start_at: str) -> None:
    """start_at: 'HH:MM' or 'HH:MM:SS' or ISO 'YYYY-MM-DDTHH:MM:SS'. Local machine time."""
    try:
        target = parse_start_at(start_at, dt.datetime.now())
    except ValueError as e:
        raise SystemExit(str(e))

    delta = (target - dt.datetime.now()).total_seconds()
    if delta <= 0:
        log(f"Start time {target} has arrived/passed, grabbing immediately.")
        return
    log(f"⏳ Waiting until {target} (grabbing in {delta:.0f} seconds) ... Ctrl-C to cancel")
    # coarse-wait until 2 seconds remain, then busy-wait precisely to reduce jitter
    while (dt.datetime.now() < target):
        rem = (target - dt.datetime.now()).total_seconds()
        if rem > 3:
            time.sleep(min(rem - 2, 30))
        else:
            time.sleep(0.02)
    log("🚀 Go!")


def grab(page, url: str, frags, interval: float, max_minutes: float, dry_run: bool) -> bool:
    deadline = time.time() + max_minutes * 60
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # wait for the cards to render (SPA)
            try:
                page.wait_for_selector("a[href*='/slot/']", timeout=4000)
            except PWTimeout:
                pass
        except PWError as e:
            log(f"attempt #{attempt} failed to load: {e}; retrying ...")
            time.sleep(interval)
            continue

        avail = available_times(page, frags)
        log(f"attempt #{attempt} bookable: {[pretty(f) for f in avail] or 'none'}")
        for frag in frags:  # by priority
            if frag in avail:
                if add_to_basket(page, frag, dry_run):
                    return True
                # add-to-basket failed (may have just been grabbed) -> continue
        time.sleep(interval)
    return False


# ---------------------------------------------------------------- main

def get_credentials():
    load_dotenv()
    user = os.getenv("BETTER_USERNAME")
    pw = os.getenv("BETTER_PASSWORD")
    if not user:
        user = input("Better account (email): ").strip()
    if not pw:
        pw = getpass.getpass("Better password: ")
    return user, pw


def parse_args():
    ap = argparse.ArgumentParser(description="Grab Better badminton courts")
    ap.add_argument("--venue", default="finsbury-leisure-centre")
    ap.add_argument("--activity", default="badminton-40min")
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="YYYY-MM-DD")
    ap.add_argument("--times", nargs="+", default=["17:20-18:00", "18:00-18:40"],
                    help="target time slots, in priority order, e.g. '17:20-18:00' '18:00-18:40'")
    ap.add_argument("--start-at", default=None,
                    help="do not start grabbing until this time: 'HH:MM' / 'HH:MM:SS' / ISO. Omit = immediately")
    ap.add_argument("--interval", type=float, default=0.6, help="interval between refreshes (seconds)")
    ap.add_argument("--max-minutes", type=float, default=10, help="maximum time to keep trying (minutes)")
    ap.add_argument("--headless", action="store_true", help="headless mode (default is headed, so you can take over payment)")
    ap.add_argument("--list", action="store_true", help="just list the currently bookable slots, without logging in or ordering")
    ap.add_argument("--dry-run", action="store_true", help="log in and grab, but do not actually click Add to basket")
    ap.add_argument("--to-payment", action="store_true",
                    help="after adding to basket, continue to the payment page and stop (never pay / never tick the terms), and keep the browser open")
    ap.add_argument("--clear-basket", action="store_true",
                    help="after logging in, empty all unpaid items in the basket, then exit")
    return ap.parse_args()


def main():
    args = parse_args()
    frags = [norm_frag(t) for t in args.times]
    url = BYTIME_URL.format(venue=args.venue, activity=args.activity, date=args.date)
    log(f"target page: {url}")
    log(f"target slots (priority): {[pretty(f) for f in frags]}")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=args.headless or args.list,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        try:
            # --list: just view availability
            if args.list:
                page.goto(url, wait_until="domcontentloaded", timeout=40000)
                dismiss_cookies(page)
                page.wait_for_timeout(2500)
                log("Status of all current slots:")
                for r in read_cards(page):
                    if not r["time"]:
                        continue
                    if r["fully"] or r["spaces"] <= 0:
                        status = "fully booked" if r["fully"] else "0 spaces"
                    else:
                        status = f"{r['spaces']} space(s) bookable ✅"
                    print(f"    {pretty(r['time'])}   {status}")
                avail = available_times(page, frags) if frags else []
                log(f"bookable among targets: {[pretty(f) for f in avail] or 'none'}")
                return

            # log in
            page.goto(url, wait_until="domcontentloaded", timeout=40000)
            dismiss_cookies(page)
            page.wait_for_timeout(1500)
            user, pw = get_credentials()
            login(page, user, pw)

            # clear-basket mode
            if args.clear_basket:
                clear_basket(page)
                return

            # wait until the grab time
            if args.start_at:
                wait_until(args.start_at)

            ok = grab(page, url, frags, args.interval, args.max_minutes, args.dry_run)

            if ok:
                log("=" * 50)
                if args.dry_run:
                    log("✅ [dry-run] Flow works: detected a bookable slot and could enter add-to-basket.")
                else:
                    log("✅ Added to basket!")
                log("=" * 50)
                # after a real successful add: optionally continue to the payment page; keep the browser open for you to take over
                if not args.dry_run and args.to_payment:
                    go_to_payment(page)
                if not args.headless and not args.dry_run:
                    hold_open(page)
            else:
                log("❌ Did not grab the target slot within the time limit.")
                shot(page, "no-luck")
        finally:
            context.close()


if __name__ == "__main__":
    main()
