#!/usr/bin/env python3
"""
Automatically grab Better badminton courts every week (cron version, final model).

Model: each week, lock in "4 slots on a single day" (one court per slot for a single account).
Prefer next Wednesday; if it can't be filled, roll over to next Thursday, then next Friday;
if all three fail, give up for the week. Repeat every week.

- cron runs the same script ~22:00 (10pm) every day; .env's RUN_DAYS (default Wed,Thu,Fri) decides
  "whether to actually grab today". Target date = run day + 7 (this Wed -> next Wed ..., each
  run day grabs its own corresponding next-week day, preferring the earliest day).
- **Whether the week is done is decided by the database** (not the account): once the script
  successfully adds the target number to the basket, it marks that week secured; later run days
  read the DB and skip if they see secured. If the last RUN_DAYS day did not fill up -> give up for the week.
- **All or nothing**: only filling all 4 counts as success; if a day can't be filled, the
  scattered courts are cleared and it's left to the next day.
- Grabbed slots are added to the basket + an email reminds you to pay, **never auto-paying**.

⚠️ Because "done" is judged by the DB: after grabbing, please pay before the basket expires,
otherwise the script will not grab again this week.

Usage (cron):
    cd /Users/peterwang/Desktop/better-ticket && uv run python weekly_grab.py >> grab.log 2>&1
Debugging:
    uv run python weekly_grab.py --headed --no-wait --target-date 2026-06-24 --max-minutes 1
"""
import argparse
import datetime as dt
import json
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
API_POLL_GAP = 0.1   # seconds between availability polls on the fast API path (the /v2/times
                     # call itself is ~1.5s, so this gap is just breathing room, not the cadence)
PRE_RELEASE_LEAD = 3  # start polling this many seconds BEFORE release so a poll straddles the
                      # exact release instant (its response lands with the freshly-released slots)
                      # instead of the first poll firing cold at release+0.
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


def _env_target_count(default: int = 4) -> int:
    """Read TARGET_COUNT (how many courts to grab) from .env. Editing .env takes effect on the next run, no restart needed."""
    load_dotenv()
    try:
        return int(os.getenv("TARGET_COUNT", str(default)))
    except (TypeError, ValueError):
        return default


def parse_args():
    default_tc = _env_target_count()
    ap = argparse.ArgumentParser(description="Automatically grab Better badminton courts every week (cron version)")
    ap.add_argument("--venue", default="finsbury-leisure-centre")
    ap.add_argument("--activity", default="badminton-40min")
    ap.add_argument("--target-count", type=int, default=default_tc,
                    help=f"how many courts to fill in one day (defaults to .env's TARGET_COUNT, currently={default_tc})")
    ap.add_argument("--windows", nargs="+", default=DEFAULT_WINDOWS,
                    help="preferred slots (in priority order)")
    ap.add_argument("--fallback", nargs="*", default=DEFAULT_FALLBACK,
                    help="fallback slots (used when the preferred slots are not enough)")
    ap.add_argument("--release-time", default="22:00", help="release time HH:MM (10pm UK); do not grab until then")
    ap.add_argument("--interval", type=float, default=0.6, help="refresh interval (seconds)")
    ap.add_argument("--max-minutes", type=float, default=10, help="maximum time per run (minutes)")
    ap.add_argument("--headed", action="store_true", help="headed (default is headless, cron-friendly)")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for release time, grab immediately (debugging)")
    ap.add_argument("--no-email", action="store_true", help="do not send email")
    ap.add_argument("--target-date", default=None, help="override the target date YYYY-MM-DD (debugging)")
    ap.add_argument("--force", action="store_true", help="run even if today is not Wed/Thu/Fri")
    return ap.parse_args()


def main():
    args = parse_args()
    today = dt.date.today()
    run_days = _env_run_days()
    target = compute_target_date(today, args.target_date)
    target_iso = target.isoformat()
    run_wd = WD_NAMES[today.weekday()]
    wk = db.week_key_of(target)
    # last chance this week = the latest day in RUN_DAYS; if that day doesn't fill up, give up for the week
    is_last = today.weekday() == max(run_days)

    book.log(f"Today {today} ({run_wd}) | run days RUN_DAYS={_fmt_days(run_days)} | "
             f"target date = {target_iso} ({WD_NAMES[target.weekday()]}) | week {wk}")
    if today.weekday() not in run_days and not args.target_date and not args.force:
        book.log(f"⚠️ Today ({run_wd}) is not in RUN_DAYS={_fmt_days(run_days)}; "
                 f"add --force to override. Exiting.")
        return

    # (1) DB decision: is the week already done (not looking at the account)
    if db.is_week_secured(wk):
        row = db.get_week(wk) or {}
        n = len(json.loads(row.get("secured_slots_json") or "[]"))
        book.log(f"✅ This week ({wk}) is already done: locked in {n} on "
                 f"{row.get('secured_date')} -> skipping, not grabbing.")
        db.record_run(wk, target_iso, today.isoformat(), run_wd, 0, [], "skipped")
        return

    candidates = []
    for t in list(args.windows) + list(args.fallback):
        f = book.norm_frag(t)
        if f not in candidates:
            candidates.append(f)
    book.log(f"candidate slots (priority): {[book.pretty(f) for f in candidates]} | "
             f"need to fill {args.target_count} (all or nothing)")

    url = book.BYTIME_URL.format(venue=args.venue, activity=args.activity, date=target_iso)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR,
            headless=not args.headed,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # install the token interceptor BEFORE any navigation so it catches the SPA's
        # own authed requests (during page load + login); that is where the bearer comes from.
        sess = api.Session(page, args.venue, args.activity)
        added = []
        status = "error"
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=40000)
            book.dismiss_cookies(page)
            page.wait_for_timeout(1200)
            user, pw = book.get_credentials()
            book.login(page, user, pw)

            # ready the fast API path (bearer + membership_user_id). If the token was not
            # captured yet, nudge the SPA with one reload and retry.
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

            # clean slate before release: makes the basket the authoritative view during grabbing
            # (all-or-nothing reconciliation). Safe -- a done week is skipped earlier via the DB.
            try:
                book.clear_basket(page)
            except PWError:
                pass

            # (2) wait until just before the release time (lead so a poll straddles the instant)
            if not args.no_wait:
                book.wait_until(_release_with_lead(args.release_time, PRE_RELEASE_LEAD))

            # (3) all-or-nothing grab
            added = grab_day(page, url, target_iso, candidates, args.target_count, args, sess)
            got = len(added)
            status = decide_outcome(got, args.target_count, is_last)

            if status == "secured":
                # success: fill in court details -> write DB secured -> send success email
                try:
                    added = merge_court_info(added, book.read_basket(page))
                except PWError:
                    pass
                db.mark_week_secured(wk, target_iso, added)
                book.log(f"🎉 Success! {target_iso} locked in {got}: "
                         f"{[a['start'] for a in added]}")
                if not args.no_email:
                    notify.send_email(*email_success(target, run_wd, added, args.target_count))
            else:
                # not filled: clear the scattered courts (all or nothing)
                if got > 0:
                    book.log(f"Only grabbed {got}/{args.target_count} -> clearing the scattered courts.")
                    try:
                        book.clear_basket(page)
                    except PWError:
                        pass
                if status == "given_up":
                    db.mark_week_given_up(wk)
                    book.log("❌ Still not filled on the last day of the week -> giving up for the week, no more grabbing.")
                    if not args.no_email:
                        notify.send_email(*email_giveup(target, got, args.target_count))
                else:  # partial
                    book.log(f"⏭ Today ({run_wd}) did not fill up ({got}/{args.target_count}) -> "
                             f"leaving it to the next run day.")
                    if not args.no_email:
                        notify.send_email(*email_partial(target, run_wd, got, args.target_count))

            db.record_run(wk, target_iso, today.isoformat(), run_wd, got, added, status)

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
                notify.send_email(f"[Better] {target.strftime('%m/%d')} grab error",
                                  f"Run failed: {e}\nPlease check manually.")
        finally:
            try:
                sess.close()
            except Exception:
                pass
            ctx.close()


def grab_day(page, url, date, candidates, target_count, args, sess=None) -> list:
    """Grab target_count different slots on the target day all-or-nothing (one court per slot).

    Dispatcher: prefer the fast API path (poll /v2/times, POST /cart/add -- ~10x faster than
    reloading + clicking, so it catches slots that flicker in and out between page reloads).
    If the API session isn't ready, or it can't fully fill within the time left, fall back to
    the slower UI path to top up. Returns [{start,end,court}]; only len==target_count is success.
    """
    added = []
    deadline = time.time() + args.max_minutes * 60
    api_ready = bool(sess and sess.token and sess.membership_user_id)

    if api_ready:
        added = _grab_via_api(page, sess, date, candidates, target_count, args, added, deadline)

    if len(added) < target_count and time.time() < deadline:
        if api_ready:
            book.log(f"↩ API path filled {len(added)}/{target_count}; "
                     f"falling back to the UI path for the remainder")
        added = _grab_via_ui(page, url, candidates, target_count, args, added, deadline)
    return added


def _grab_via_api(page, sess, date, candidates, target_count, args, added, deadline) -> list:
    """Fast path: parallel-read /v2/slots for the wanted times, pick a free court in each, and
    add them all in ONE batch POST /cart/add. Mutates+returns `added`.

    Batch (not concurrent POSTs) because the cart optimistically locks -- parallel writes 409.
    The basket is cleared before release (see main), so on any partial/conflict we can trust the
    basket as the authoritative view of what we actually hold.
    """
    attempt = 0
    cand_starts = {f.split("-")[0] for f in candidates}
    while len(added) < target_count and time.time() < deadline:
        attempt += 1
        need = target_count - len(added)
        got_starts = {a["start"] for a in added}
        want = [f for f in candidates if f.split("-")[0] not in got_starts]

        slots_map = sess.slots_many(date, want)  # parallel reads (~one round-trip)
        avail = {f: {"bookable": any(c["bookable"] for c in courts)}
                 for f, courts in slots_map.items()}
        to_try = select_to_grab_api(avail, candidates, got_starts, need)
        picks = []
        for f in to_try:  # by priority, truncated to need
            court = next((c for c in slots_map.get(f, []) if c["bookable"]), None)
            if court:
                picks.append((f, court))
        book.log(f"[api] attempt #{attempt} grabbed {len(added)}/{target_count}; "
                 f"bookable this round: {[book.pretty(f) for f, _ in picks] or 'none'}")

        if picks:
            ok, cnt = sess.add_batch([c for _, c in picks])
            expected = len(added) + len(picks)
            if ok and cnt == expected:
                for f, court in picks:
                    added.append({"start": f.split("-")[0], "end": f.split("-")[1],
                                  "court": court.get("court", "")})
                    book.log(f"  ⚡ grabbed {book.pretty(f)} -> {court.get('court', '')}")
            else:
                # partial / 409 / stale pick -> don't trust assumptions, read the real basket
                book.log(f"  ⚠️ batch add ok={ok} cart={cnt} expected={expected} "
                         f"-> reconciling from basket")
                added[:] = _reconcile_from_basket(page, cand_starts)
                book.log(f"  reconciled: hold {len(added)} -> {sorted(a['start'] for a in added)}")
        if len(added) >= target_count:
            break
        if not picks:
            time.sleep(API_POLL_GAP)  # nothing bookable yet -> poll again fast
    return added


def _reconcile_from_basket(page, cand_starts) -> list:
    """Authoritative view of what we actually hold: read the basket, keep items whose start time
    is one of our candidates (basket was cleared before release, so it's all from this run).
    One item per start time (one court per slot)."""
    out, seen = [], set()
    try:
        items = book.read_basket(page)
    except PWError:
        return []
    for it in items:
        st = it.get("start")
        if st in cand_starts and st not in seen:
            seen.add(st)
            out.append({"start": st, "end": it.get("end", ""), "court": it.get("court", "")})
    return out


def _grab_via_ui(page, url, candidates, target_count, args, added, deadline) -> list:
    """Fallback path: reload the by-time page and click through the UI. Mutates+returns `added`."""
    attempt = 0
    while len(added) < target_count and time.time() < deadline:
        attempt += 1
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector("a[href*='/slot/']", timeout=4000)
            except PWError:
                pass
        except PWError as e:
            book.log(f"[ui] attempt #{attempt} failed to load: {e}")
            time.sleep(args.interval)
            continue

        cards = {c["time"]: c for c in book.read_cards(page)}
        got_starts = {a["start"] for a in added}
        to_try = select_to_grab(cards, candidates, got_starts, target_count - len(added))
        book.log(f"[ui] attempt #{attempt} grabbed {len(added)}/{target_count}; "
                 f"bookable this round: {[book.pretty(f) for f in to_try] or 'none'}")

        progressed = False
        for frag in to_try:  # already by priority, already filtered, already truncated to the remaining count
            if len(added) >= target_count:
                break
            if book.add_one_court(page, frag):
                added.append({"start": frag.split("-")[0], "end": frag.split("-")[1],
                              "court": ""})
                progressed = True

        if len(added) >= target_count:
            break
        if not progressed:
            time.sleep(args.interval)  # no progress this round, wait a bit and refresh (slots at 22:00 may be released gradually)
    return added


def select_to_grab_api(rows: dict, candidates: list, got_starts: set, need: int) -> list:
    """Pure function (unit-testable): from the API times map, pick slots worth grabbing this
    round, by priority (at most need). Skip start times already grabbed and non-bookable rows.
    rows = {frag: {bookable, spaces, composite_key, ...}} from api.parse_times."""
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


def decide_outcome(got: int, target_count: int, is_last: bool) -> str:
    """Pure function (unit-testable): decide this run's outcome from grabbed count / target / whether it's the last day of the week.
    secured = filled; given_up = not filled and it's the last day; partial = not filled but there are still later run days."""
    if got >= target_count:
        return "secured"
    if is_last:
        return "given_up"
    return "partial"


def merge_court_info(added, basket) -> list:
    """Pure function (unit-testable): merge the court numbers from the basket into added, by start time."""
    by_start = {it["start"]: it for it in basket}
    for a in added:
        if a["start"] in by_start:
            a["court"] = by_start[a["start"]].get("court", "")
    return added


# ---------------------------------------------------------------- email copy

def _slot_lines(added):
    return "\n".join(f"   ✓ {a['start']} - {a['end']}  {a.get('court','')}"
                     for a in sorted(added, key=lambda x: x["start"]))


def email_success(target, run_wd, added, target_count):
    d = target.strftime("%Y-%m-%d (%a)")
    subj = f"[Better] ✅ {target.strftime('%m/%d')} grabbed {len(added)} court(s), please pay soon"
    body = (f"Done for the week! Locked in {len(added)} slot(s) on {d} (grabbed on {run_wd}):\n"
            f"{_slot_lines(added)}\n\n"
            f"⚠️ The basket hold will expire, please log in and pay soon (the script does not auto-pay):\n"
            f"   {book.CHECKOUT_URL}\n\n"
            f"Once paid the week is complete; it will not grab again on Thursday/Friday.")
    return subj, body


def email_partial(target, run_wd, got, target_count):
    d = target.strftime("%Y-%m-%d (%a)")
    subj = f"[Better] ⏭ {target.strftime('%m/%d')} did not fill {target_count}, rolled over"
    body = (f"{run_wd} grab for {d}: only grabbed {got}/{target_count}, target not met.\n"
            f"Cleared the scattered courts per 'all or nothing'. The next run day (the next day in "
            f"RUN_DAYS) will keep trying its corresponding next-week date.\nNo action needed.")
    return subj, body


def email_giveup(target, got, target_count):
    subj = f"[Better] ❌ Nothing grabbed this week (no run day filled {target_count})"
    body = (f"None of this week's RUN_DAYS run days managed to fill {target_count} courts on the same day; "
            f"given up for the week.\n"
            f"The last attempt grabbed at most {got}, now cleared. It will start fresh next week.")
    return subj, body


if __name__ == "__main__":
    main()
