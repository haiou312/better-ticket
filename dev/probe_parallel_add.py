"""Probe: can we add to cart concurrently? Two forms, REAL adds then cleared.

  Form 1 (batch):    ONE  POST /cart/add with items=[courtA, courtB]
  Form 2 (parallel): TWO  POST /cart/add fired concurrently (httpx asyncio.gather)

Uses two DIFFERENT time slots, one court each (an account can't book two courts at
the same time). Login + token via Playwright; the reads and add POSTs go through
httpx with just bearer + Origin/Referer (NO cookies) -- the same path a real
parallel implementation would use, so this also proves whether that path works.
Clears the basket after each form and at the very end (never pays).

Run: uv run --with httpx python -m dev.probe_parallel_add [YYYY-MM-DD] [T1] [T2]
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

import api
import book

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-07-03"
T1 = book.norm_frag(sys.argv[2]) if len(sys.argv) > 2 else "16:00-16:40"
T2 = book.norm_frag(sys.argv[3]) if len(sys.argv) > 3 else "16:40-17:20"
VENUE, ACTIVITY = "finsbury-leisure-centre", "badminton-40min"
URL = book.BYTIME_URL.format(venue=VENUE, activity=ACTIVITY, date=DATE)
ADD_URL = f"{api.ADMIN}/activities/cart/add"
CART_URL = f"{api.ADMIN}/activities/cart"


def slots_url(frag):
    s, e = frag.split("-")
    return (f"{api.ADMIN}/activities/venue/{VENUE}/activity/{ACTIVITY}"
            f"/v2/slots?date={DATE}&start_time={s}&end_time={e}")  # no composite_key


def item_of(court):
    return {"id": court["id"], "type": "purchasableOccurrence",
            "pricing_option_id": court["pricing_option_id"],
            "apply_benefit": True,
            "activity_restriction_ids": court.get("restriction_ids") or []}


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
        if not sess.ready():
            print("!! not ready"); ctx.close(); return

        ua = page.evaluate("() => navigator.userAgent")
        cookies = {c["name"]: c["value"] for c in ctx.cookies()}
        headers = {"Authorization": f"Bearer {sess.token}", "Origin": api.SPA_ORIGIN,
                   "Referer": api.SPA_ORIGIN + "/", "Accept": "application/json",
                   "User-Agent": ua}
        muid = sess.membership_user_id
        print(f"token ok, membership_user_id={muid}, cookies={len(cookies)}, ua={ua[:40]}...")

        # quick 403 diagnosis on GET /cart: which of UA / cookies is the missing piece?
        def probe_cart(hdrs, cks):
            r = httpx.get(CART_URL, headers=hdrs, cookies=cks, timeout=15)
            return r.status_code
        base = {"Authorization": f"Bearer {sess.token}", "Origin": api.SPA_ORIGIN,
                "Referer": api.SPA_ORIGIN + "/", "Accept": "application/json"}
        print("  [diag] token only        :", probe_cart(base, None))
        print("  [diag] token+UA          :", probe_cart({**base, "User-Agent": ua}, None))
        print("  [diag] token+cookies     :", probe_cart(base, cookies))
        print("  [diag] token+UA+cookies  :", probe_cart({**base, "User-Agent": ua}, cookies))

        client = httpx.Client(timeout=15, cookies=cookies)

        def count():
            r = client.get(CART_URL, headers=headers)
            return r.json().get("data", {}).get("item_count", 0) if r.is_success else f"ERR{r.status_code}"

        def pick(frag):
            r = client.get(slots_url(frag), headers=headers)
            courts = api.parse_slots(r.json()) if r.is_success else []
            return next((c for c in courts if c["bookable"]), None)

        def clear():
            book.clear_basket(page)
            page.wait_for_timeout(500)

        # baseline clean
        clear()
        print(f"\nbaseline cart count (via httpx, no cookies): {count()}")

        # ---- Form 1: batch (one POST, two items) ----
        print("\n=== FORM 1: batch (one POST, items=[A,B]) ===")
        a, b = pick(T1), pick(T2)
        print(f"  picked {T1}->{a['court'] if a else None} | {T2}->{b['court'] if b else None}")
        if a and b:
            body = {"items": [item_of(a), item_of(b)], "membership_user_id": muid, "selected_user_id": None}
            t0 = time.time()
            r = client.post(ADD_URL, headers={**headers, "Content-Type": "application/json"}, json=body)
            print(f"  POST status={r.status_code} time={(time.time()-t0)*1000:.0f}ms body[:160]={r.text[:160]!r}")
            print(f"  -> cart count after batch: {count()}  (expect 2)")
        clear()
        print(f"  cart after clear: {count()}")

        # ---- Form 2: parallel (two concurrent POSTs) ----
        print("\n=== FORM 2: parallel (two concurrent POSTs) ===")
        a, b = pick(T1), pick(T2)
        print(f"  picked {T1}->{a['court'] if a else None} | {T2}->{b['court'] if b else None}")
        if a and b:
            items = [item_of(a), item_of(b)]

            def one(it, tag):
                body = {"items": [it], "membership_user_id": muid, "selected_user_id": None}
                t0 = time.time()
                r = httpx.post(ADD_URL, headers={**headers, "Content-Type": "application/json"},
                               json=body, cookies=cookies, timeout=15)
                return tag, r.status_code, (time.time() - t0) * 1000, r.text[:120]

            # threads (not asyncio: Playwright sync already owns an event loop in this thread)
            t0 = time.time()
            with ThreadPoolExecutor(max_workers=2) as ex:
                futs = [ex.submit(one, items[0], T1), ex.submit(one, items[1], T2)]
                results = [f.result() for f in futs]
            wall = (time.time() - t0) * 1000
            for tag, st, ms, snip in results:
                print(f"  [{tag}] status={st} time={ms:.0f}ms body[:120]={snip!r}")
            print(f"  wall-clock for BOTH (parallel): {wall:.0f}ms")
            print(f"  -> cart count after parallel: {count()}  (expect 2)")
        clear()
        print(f"  cart after clear: {count()}")

        client.close()
        ctx.close()


if __name__ == "__main__":
    main()
