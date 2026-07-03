#!/usr/bin/env python3
"""
Automatically grab Better badminton courts (cron version).

Model (simple & aggressive): on each RUN_DAYS day (default Wed/Thu/Fri), INDEPENDENTLY grab the
target day's (= run day + 7) preferred slots, in priority order, one court each, and KEEP whatever
is grabbed. No target count, no all-or-nothing, and it NEVER clears the basket -- you curate and
pay manually. Over a week this books next Wed, next Thu AND next Fri (up to 5 courts each).

- cron runs daily ~22:00 (10pm UK release); .env RUN_DAYS decides which days actually act.
- Grabs, in priority order: 18:00 -> 18:40 -> 19:20 -> 20:00 -> 17:20, one court each, added
  SEQUENTIALLY (one POST per court). Sequential -- not batched, not concurrent -- so one taken
  slot only fails itself (concurrent add POSTs 409 on the cart's lock; a batch can reject wholesale).
- The three run days DO NOT check each other (no cascade, no "week done" skip). Each just grabs.
- NEVER auto-pays, NEVER clears. Every run day emails what it grabbed (even if 0).
- SQLite keeps a per-run history log only.

Usage (cron):
    cd /Users/peterwang/Desktop/better-ticket && uv run python weekly_grab.py >> grab.log 2>&1
Debugging:
    uv run python weekly_grab.py --headed --no-wait --target-date 2026-06-24 --max-minutes 1
"""
import argparse
import datetime as dt
import os
import re
import time

from dotenv import load_dotenv
from playwright.sync_api import Error as PWError, sync_playwright

import api
import book
import db
import notify

DEFAULT_WINDOWS = ["18:00-18:40", "18:40-19:20", "19:20-20:00", "20:00-20:40"]
DEFAULT_FALLBACK = ["17:20-18:00"]
API_POLL_GAP = 0.1    # seconds between availability polls when nothing is bookable yet
PRE_RELEASE_LEAD = 3  # start polling this many seconds BEFORE release so a poll straddles the
                      # exact release instant instead of firing cold at release+0.
WD_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_WD_IDX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DEFAULT_RUN_DAYS = {2, 3, 4}  # Wed/Thu/Fri


def _env_run_days() -> set:
    """Read RUN_DAYS (which days to run) from .env, parsed into {0..6} (Mon=0..Sun=6).
    Supports names: RUN_DAYS=Wed,Thu,Fri or Mon,Wed,Fri. Empty/invalid falls back to the default (Wed/Thu/Fri).
    Editing .env takes effect on the next run, with no need to change code or cron."""
    load_dotenv()
    raw = (os.getenv("RUN_DAYS") or "").strip()
    if not raw:
        return set(DEFAULT_RUN_DAYS)
    out = set()
    for tok in re.split(r"[,\s]+", raw):
        t = tok.strip().lower()[:3]
        if t in _WD_IDX:
            out.add(_WD_IDX[t])
    return out or set(DEFAULT_RUN_DAYS)


def _fmt_days(days) -> str:
    return ",".join(WD_NAMES[d] for d in sorted(days))


def _release_with_lead(release_time: str, lead_sec: int) -> str:
    """Shift 'HH:MM'/'HH:MM:SS' earlier by lead_sec -> 'HH:MM:SS'. Pure function (unit-testable).
    Used so grabbing starts a few seconds before release and a poll straddles the release instant."""
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = dt.datetime.strptime(release_time, fmt)
        except ValueError:
            continue
        shifted = (dt.datetime(2000, 1, 1, t.hour, t.minute, t.second)
                   - dt.timedelta(seconds=lead_sec))
        return shifted.strftime("%H:%M:%S")
    return release_time  # unparseable -> leave as-is (wait_until will handle/err)


def compute_target_date(today: dt.date, override: str = None) -> dt.date:
    """Target = run day + 7 (same day next week). This Wed -> next Wed, Thu -> next Thu, Fri -> next Fri."""
    if override:
        return dt.date.fromisoformat(override)
    return today + dt.timedelta(days=7)


def parse_args():
    ap = argparse.ArgumentParser(description="Automatically grab Better badminton courts (cron version)")
    ap.add_argument("--venue", default="finsbury-leisure-centre")
    ap.add_argument("--activity", default="badminton-40min")
    ap.add_argument("--windows", nargs="+", default=DEFAULT_WINDOWS,
                    help="preferred slots, in priority order")
    ap.add_argument("--fallback", nargs="*", default=DEFAULT_FALLBACK,
                    help="lower-priority slots, tried after --windows (same 'grab if free' rule)")
    ap.add_argument("--release-time", default="22:00", help="release time HH:MM (10pm UK); do not grab until then")
    ap.add_argument("--interval", type=float, default=0.6, help="UI-path refresh interval (seconds)")
    ap.add_argument("--max-minutes", type=float, default=5, help="maximum time per run (minutes)")
    ap.add_argument("--headed", action="store_true", help="headed (default is headless, cron-friendly)")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for release time, grab immediately (debugging)")
    ap.add_argument("--no-email", action="store_true", help="do not send email")
    ap.add_argument("--target-date", default=None, help="override the target date YYYY-MM-DD (debugging)")
    ap.add_argument("--force", action="store_true", help="run even if today is not in RUN_DAYS")
    return ap.parse_args()


def main():
    args = parse_args()
    today = dt.date.today()
    run_days = _env_run_days()
    target = compute_target_date(today, args.target_date)
    target_iso = target.isoformat()
    run_wd = WD_NAMES[today.weekday()]
    wk = db.week_key_of(target)

    candidates = []
    for t in list(args.windows) + list(args.fallback):
        f = book.norm_frag(t)
        if f not in candidates:
            candidates.append(f)

    book.log(f"Today {today} ({run_wd}) | RUN_DAYS={_fmt_days(run_days)} | "
             f"target {target_iso} ({WD_NAMES[target.weekday()]}) | "
             f"grab in order: {[book.pretty(f) for f in candidates]}")
    if today.weekday() not in run_days and not args.target_date and not args.force:
        book.log(f"⚠️ Today ({run_wd}) is not in RUN_DAYS={_fmt_days(run_days)}; "
                 f"add --force to override. Exiting.")
        return

    url = book.BYTIME_URL.format(venue=args.venue, activity=args.activity, date=target_iso)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR,
            headless=not args.headed,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # install the token interceptor BEFORE any navigation so it catches the SPA's own authed
        # requests (during page load + login); that is where the bearer comes from.
        sess = api.Session(page, args.venue, args.activity)
        added = []
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=40000)
            book.dismiss_cookies(page)
            page.wait_for_timeout(1200)
            user, pw = book.get_credentials()
            book.login(page, user, pw)

            # ready the fast API path (bearer + membership_user_id). If the token was not captured
            # yet, nudge the SPA with one reload and retry.
            if not sess.ready(timeout_ms=6000):
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                except PWError:
                    pass
                sess.ready(timeout_ms=6000)
            if sess.token and sess.membership_user_id:
                book.log(f"⚡ API fast path ready (membership_user_id={sess.membership_user_id})")
            else:
                book.log("⚠️ API fast path unavailable (no bearer/membership) -> using the slower UI path")

            # wait until just before the release time (lead so a poll straddles the instant)
            if not args.no_wait:
                book.wait_until(_release_with_lead(args.release_time, PRE_RELEASE_LEAD))

            # grab each candidate in order, one court each, keep whatever we get (never clears)
            added = grab_day(page, url, target_iso, candidates, args, sess)
            got = len(added)
            book.log(f"{target_iso}: grabbed {got}/{len(candidates)} -> {[a['start'] for a in added]}")

            db.record_run(wk, target_iso, today.isoformat(), run_wd, got, added,
                          "grabbed" if got else "none")
            if not args.no_email:
                notify.send_email(*email_report(target, run_wd, added, len(candidates)))

            if args.headed:
                book.hold_open(page)
        except SystemExit:
            raise
        except Exception as e:
            book.log(f"❌ Run error: {e}")
            book.shot(page, "weekly-error")
            try:
                db.record_run(wk, target_iso, today.isoformat(), run_wd,
                              len(added), added, "error")
            except Exception:
                pass
            if not args.no_email:
                notify.send_email(
                    f"[Better] {target.strftime('%m/%d')} grab error",
                    f"Run failed: {e}\nGrabbed so far: {[a['start'] for a in added]}\n"
                    f"Please check manually.")
        finally:
            try:
                sess.close()
            except Exception:
                pass
            ctx.close()


def grab_day(page, url, date, candidates, args, sess=None) -> list:
    """Grab each candidate slot in priority order, one court each, keeping whatever we get
    (no target, no all-or-nothing, never clears). API fast path first; UI fallback if the
    session isn't ready, or slots remain and there's still time. Returns [{start,end,court}]."""
    added = []
    deadline = time.time() + args.max_minutes * 60
    total = len(candidates)
    api_ready = bool(sess and sess.token and sess.membership_user_id)

    if api_ready:
        added = _grab_via_api(sess, date, candidates, args, added, deadline)

    if len(added) < total and time.time() < deadline:
        if api_ready:
            book.log(f"{date}: API path got {len(added)}/{total}; trying the UI path for the rest")
        added = _grab_via_ui(page, url, date, candidates, args, added, deadline)
    return added


def _grab_via_api(sess, date, candidates, args, added, deadline) -> list:
    """Fast path (SEQUENTIAL adds). Each round: parallel-read the not-yet-grabbed slots, then add
    each available court in priority order with its OWN single-item POST (one at a time). Sequential
    avoids the cart's 409 (concurrent) and a batch's wholesale rejection: one taken slot only fails
    itself. Confirms each add via the returned cart item_count. Mutates+returns `added`."""
    attempt = 0
    total = len(candidates)
    cart_count = sess.cart_item_count()  # baseline (may already include earlier run days' holds)
    while len(added) < total and time.time() < deadline:
        attempt += 1
        got_starts = {a["start"] for a in added}
        want = [f for f in candidates if f.split("-")[0] not in got_starts]
        slots_map = sess.slots_many(date, want)  # parallel reads (~one round-trip)
        avail = {f: {"bookable": any(c["bookable"] for c in slots_map.get(f, []))} for f in want}
        to_try = select_to_grab_api(avail, candidates, got_starts, total)  # all remaining, in order
        book.log(f"{date} [api] #{attempt}: have {len(added)}/{total}; "
                 f"bookable now: {[book.pretty(f) for f in to_try] or 'none'}")

        progressed = False
        for f in to_try:
            if time.time() >= deadline:
                break
            court = next((c for c in slots_map.get(f, []) if c["bookable"]), None)
            if not court:
                continue
            ok, cnt = sess.add_batch([court])  # single item -> sequential add, no 409
            if ok and cnt > cart_count:
                cart_count = cnt
                added.append({"start": f.split("-")[0], "end": f.split("-")[1],
                              "court": court.get("court", "")})
                book.log(f"  ⚡ {date} grabbed {book.pretty(f)} -> {court.get('court', '')}")
                progressed = True
            else:
                book.log(f"  ✗ {date} {book.pretty(f)} add failed (ok={ok} cart={cnt}); will retry")
        if len(added) >= total:
            break
        if not progressed:
            time.sleep(API_POLL_GAP)  # nothing landed this round -> poll again
    return added


def _grab_via_ui(page, url, date, candidates, args, added, deadline) -> list:
    """Fallback path: reload the by-time page and click through the UI, sequentially, in priority
    order; keep whatever we get; never clear. Mutates+returns `added`."""
    attempt = 0
    total = len(candidates)
    while len(added) < total and time.time() < deadline:
        attempt += 1
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector("a[href*='/slot/']", timeout=4000)
            except PWError:
                pass
        except PWError as e:
            book.log(f"{date} [ui] #{attempt} load failed: {e}")
            time.sleep(args.interval)
            continue

        cards = {c["time"]: c for c in book.read_cards(page)}
        got_starts = {a["start"] for a in added}
        to_try = select_to_grab(cards, candidates, got_starts, total)
        book.log(f"{date} [ui] #{attempt}: have {len(added)}/{total}; "
                 f"bookable now: {[book.pretty(f) for f in to_try] or 'none'}")

        progressed = False
        for frag in to_try:  # priority order
            if book.add_one_court(page, frag):
                added.append({"start": frag.split("-")[0], "end": frag.split("-")[1],
                              "court": ""})
                progressed = True

        if len(added) >= total:
            break
        if not progressed:
            time.sleep(args.interval)
    return added


def select_to_grab_api(rows: dict, candidates: list, got_starts: set, need: int) -> list:
    """Pure function (unit-testable): from the API availability map, pick slots worth grabbing this
    round, by priority (at most need). Skip start times already grabbed and non-bookable rows.
    rows = {frag: {bookable, ...}}."""
    out = []
    for frag in candidates:
        if len(out) >= max(0, need):
            break
        if frag.split("-")[0] in got_starts:
            continue
        r = rows.get(frag)
        if r and r.get("bookable"):
            out.append(frag)
    return out


def select_to_grab(cards: dict, candidates: list, got_starts: set, need: int) -> list:
    """Pure function (unit-testable): return the slots worth trying to add this round, by priority (at most need).
    Skip: start times already grabbed, and fully booked / 0 spaces / no anchor.
    cards = {frag: {spaces, fully, href, ...}}."""
    out = []
    for frag in candidates:
        if len(out) >= max(0, need):
            break
        if frag.split("-")[0] in got_starts:
            continue
        c = cards.get(frag)
        if c and not c.get("fully") and c.get("spaces", 0) > 0 and c.get("href"):
            out.append(frag)
    return out


# ---------------------------------------------------------------- email copy

def _slot_lines(added):
    return "\n".join(f"   ✓ {a['start']} - {a['end']}  {a.get('court','')}"
                     for a in sorted(added, key=lambda x: x["start"]))


def email_report(target, run_wd, added, n_candidates):
    """One email per run day: what got grabbed (even 0). You curate + pay manually."""
    d = target.strftime("%Y-%m-%d (%a)")
    got = len(added)
    subj = f"[Better] {target.strftime('%m/%d')} grabbed {got}/{n_candidates} court(s)"
    if got:
        body = (f"Grabbed {got} slot(s) for {d} (run {run_wd}):\n"
                f"{_slot_lines(added)}\n\n"
                f"They are in your basket. Keep the ones you want, REMOVE the rest, then pay "
                f"(the script never clears and never pays):\n   {book.CHECKOUT_URL}\n")
    else:
        body = f"Nothing was available to grab for {d} (run {run_wd}). Nothing added.\n"
    return subj, body


if __name__ == "__main__":
    main()
