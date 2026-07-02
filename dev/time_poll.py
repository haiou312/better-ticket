"""Measure real per-poll latency of the fast API path (times() and a slots() call).

Run: uv run python -m dev.time_poll [YYYY-MM-DD]
"""
import sys
import time

from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

import api
import book

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-07-04"
VENUE, ACTIVITY = "finsbury-leisure-centre", "badminton-40min"
URL = book.BYTIME_URL.format(venue=VENUE, activity=ACTIVITY, date=DATE)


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
        print("ready:", bool(sess.token and sess.membership_user_id))

        print("\n15 sequential times() polls (page still on the SPA):")
        lat = []
        for i in range(15):
            t0 = time.time()
            rows = sess.times(DATE)
            ms = (time.time() - t0) * 1000
            lat.append(ms)
            book_ok = sum(1 for r in rows if r["bookable"])
            print(f"  poll {i+1:2}: {ms:7.1f} ms  rows={len(rows)} bookable={book_ok}")
        print(f"\n  min={min(lat):.0f}ms  max={max(lat):.0f}ms  avg={sum(lat)/len(lat):.0f}ms")

        rows = sess.times(DATE)
        b = next((r for r in rows if r["bookable"]), None)
        if b:
            t0 = time.time()
            sess.slots(DATE, b["start"], b["end"], b["composite_key"])
            print(f"\n  slots() for {b['frag']}: {(time.time()-t0)*1000:.0f} ms")

        # (B) park the page on about:blank to kill the SPA's background /v2/times polling
        print("\n--- after page.goto('about:blank') (no SPA background activity) ---")
        page.goto("about:blank")
        lat2 = []
        for i in range(10):
            t0 = time.time()
            sess.times(DATE)
            lat2.append((time.time() - t0) * 1000)
        print(f"  min={min(lat2):.0f}ms  max={max(lat2):.0f}ms  avg={sum(lat2)/len(lat2):.0f}ms")

        # (C) a standalone APIRequestContext (own connection, shares cookies via storage state)
        print("\n--- standalone request context (extra_http_headers with bearer) ---")
        api_ctx = p.request.new_context(
            base_url="https://better-admin.org.uk",
            extra_http_headers={"Authorization": f"Bearer {sess.token}",
                                "Origin": api.SPA_ORIGIN, "Referer": api.SPA_ORIGIN + "/",
                                "Accept": "application/json"})
        url = (f"/api/activities/venue/{VENUE}/activity/{ACTIVITY}/v2/times?date={DATE}")
        lat3 = []
        for i in range(10):
            t0 = time.time()
            r = api_ctx.get(url, timeout=15000)
            ok = r.ok
            lat3.append((time.time() - t0) * 1000)
        print(f"  ok={ok}  min={min(lat3):.0f}ms  max={max(lat3):.0f}ms  avg={sum(lat3)/len(lat3):.0f}ms")
        api_ctx.dispose()
        ctx.close()


if __name__ == "__main__":
    main()
