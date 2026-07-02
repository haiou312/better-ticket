"""Probe whether /v2/slots needs composite_key (decides if we can skip /v2/times).

Tests, for a known slot, three variants:
  (A) full:    date + start + end + correct composite_key   (baseline)
  (B) no ck:   date + start + end   (can we skip /v2/times entirely?)
  (C) wrong ck:date + start + end + bogus composite_key      (is ck validated?)
Also re-fetches /v2/times twice to check composite_key stability.

Run: uv run python -m dev.probe_slots [YYYY-MM-DD] [HH:MM-HH:MM]
"""
import sys

from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

import api
import book

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-07-04"
WANT = book.norm_frag(sys.argv[2]) if len(sys.argv) > 2 else None
VENUE, ACTIVITY = "finsbury-leisure-centre", "badminton-40min"
URL = book.BYTIME_URL.format(venue=VENUE, activity=ACTIVITY, date=DATE)
BASE = f"{api.ADMIN}/activities/venue/{VENUE}/activity/{ACTIVITY}/v2/slots"


def _get(sess, qs):
    r = sess.page.request.get(f"{BASE}?{qs}", headers=sess._headers(), timeout=15000)
    n = 0
    if r.ok:
        try:
            n = len(r.json().get("data", []))
        except Exception:
            n = -1
    return r.status, n


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR, headless=True, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        sess = api.Session(page, VENUE, ACTIVITY)
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        u, pw = book.get_credentials()
        book.login(page, u, pw)
        try:
            page.wait_for_selector("a[href*='/slot/']", timeout=6000)
        except PWTimeout:
            pass
        sess.ready()

        rows1 = {r["frag"]: r for r in sess.times(DATE)}
        rows2 = {r["frag"]: r for r in sess.times(DATE)}
        frag = WANT if (WANT and WANT in rows1) else next(iter(rows1), None)
        if not frag:
            print("no times returned"); ctx.close(); return
        r = rows1[frag]
        ck = r["composite_key"]
        ck2 = rows2.get(frag, {}).get("composite_key")
        print(f"\nslot: {frag}  composite_key run1={ck}  run2={ck2}  stable={ck == ck2}")

        s, e = r["start"], r["end"]
        q_common = f"date={DATE}&start_time={s}&end_time={e}"
        print("\n/v2/slots variants (status, #courts returned):")
        print(f"  (A) full     : {_get(sess, q_common + f'&composite_key={ck}')}")
        print(f"  (B) no ck    : {_get(sess, q_common)}")
        print(f"  (C) wrong ck : {_get(sess, q_common + '&composite_key=deadbeef')}")
        print(f"  (D) ck only  : {_get(sess, f'date={DATE}&composite_key={ck}')}")
        ctx.close()


if __name__ == "__main__":
    main()
