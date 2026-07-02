"""Live end-to-end check of api.py (the fast path). Adds ONE court then clears it.

Steps: login -> Session.ready (capture bearer + membership_user_id) -> times() ->
pick the first bookable time -> slots() -> grab_one() (real POST /cart/add) ->
confirm the basket grew -> clear the basket. Never pays.

Run: uv run python -m dev.verify_api [YYYY-MM-DD]
     (date must be inside the ~6-day booking window)
"""
import sys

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

        print("\n--- Session.ready() ---")
        ok = sess.ready()
        print("ready:", ok)
        print("token captured:", bool(sess.token), f"(len={len(sess.token) if sess.token else 0})")
        print("user_id:", sess.user_id, "membership_user_id:", sess.membership_user_id)
        if not ok:
            print("!! not ready -- aborting"); ctx.close(); return

        print(f"\n--- times({DATE}) ---")
        rows = sess.times(DATE)
        for r in rows:
            flag = "BOOK ✅" if r["bookable"] else f"({r['spaces']} sp)"
            print(f"  {r['frag']:14} ck={r['composite_key']} spaces={r['spaces']} {flag}")
        bookable = [r for r in rows if r["bookable"]]
        if not bookable:
            print("no bookable time on this date -- try another in-window date"); ctx.close(); return

        row = bookable[0]
        print(f"\n--- slots() for {row['frag']} ---")
        courts = sess.slots(DATE, row["start"], row["end"], row["composite_key"])
        for c in courts:
            print(f"  {c['court']:38} id={str(c['id'])[:20]}... poid={c['pricing_option_id']} "
                  f"{'BOOK ✅' if c['bookable'] else 'full'}")

        print(f"\n--- grab_one() for {row['frag']} (REAL add) ---")
        before = sess.cart_item_count()
        got = sess.grab_one(DATE, row)
        after = sess.cart_item_count()
        print(f"cart_item_count: {before} -> {after}")
        print("grabbed court:", got["court"] if got else None)

        print("\n--- clearing basket ---")
        book.clear_basket(page)
        print("final cart_item_count:", sess.cart_item_count())
        ctx.close()


if __name__ == "__main__":
    main()
