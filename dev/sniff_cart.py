"""Capture the 3 missing pieces for a direct-POST add-to-basket (T3).

We already know the endpoint + body shape of `POST /api/activities/cart/add`
(see the `better-api-endpoints` memory). Still missing, and captured here:

  (1) Authorization bearer -- WHICH requests carry it (so we can intercept + reuse
      it at runtime) and WHERE it is stored (localStorage / sessionStorage / cookie).
  (2) the slot-detail endpoint that yields each slot's `id` (occurrenceId) +
      `pricing_option_id` (the /v2/times `composite_key` is NOT the cart id).
  (3) `membership_user_id` -- which /me or /client call returns it.

Flow: login (fires /me-type calls) -> open a date with availability -> click the
first bookable slot to open the "Your selection" modal (fires the slot-detail
call) -> dump every better-admin.org.uk request/response. Full JSON bodies are
saved under the scratchpad for analysis; the bearer token is NEVER printed in
full (only presence / length / prefix). Adds nothing to the basket, changes nothing.

Run: uv run python -m dev.sniff_cart [YYYY-MM-DD] [HH:MM-HH:MM]
     (date must be inside the ~6-day booking window; slot is optional -- if it is
      not bookable the script auto-picks the first bookable slot on that date)
"""
import json
import os
import re
import sys

from playwright.sync_api import Error as PWError, TimeoutError as PWTimeout, sync_playwright

import book

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-07-04"
WANT_SLOT = book.norm_frag(sys.argv[2]) if len(sys.argv) > 2 else None
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre",
                             activity="badminton-40min", date=DATE)

OUT_DIR = ("/private/tmp/claude-501/-Users-peterwang-Desktop-better-ticket/"
           "c757b3b7-5f67-4b41-b958-14bd7eea733b/scratchpad")


def _short_token(tok: str) -> str:
    if not tok:
        return "(none)"
    return f"{tok[:16]}... (len={len(tok)})"


def main():
    reqs = []           # every better-admin request: {method,url,auth_present,auth_prefix}
    resps = []          # every better-admin JSON response: {method,status,url,body}
    bearer = {"value": None, "from_url": None}

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR, headless=True, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_req(req):
            u = req.url
            if "better-admin.org.uk" not in u:
                return
            try:
                h = req.all_headers()
            except PWError:
                h = dict(req.headers)
            auth = h.get("authorization", "")
            if auth and not bearer["value"]:
                bearer["value"] = auth.split(" ", 1)[-1] if " " in auth else auth
                bearer["from_url"] = u
            reqs.append({"method": req.method, "url": u,
                         "auth_present": bool(auth),
                         "auth_prefix": auth[:20]})

        def on_resp(resp):
            u = resp.url
            if "better-admin.org.uk" not in u:
                return
            ct = resp.headers.get("content-type", "")
            if "json" not in ct:
                return
            try:
                body = resp.json()
            except Exception:
                try:
                    body = {"_text": resp.text()[:4000]}
                except Exception as e:
                    body = {"_err": str(e)}
            resps.append({"method": resp.request.method, "status": resp.status,
                          "url": u, "body": body})

        page.on("request", on_req)
        page.on("response", on_resp)

        # 1) login -- fires the /me-type call that (should) contain membership_user_id
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        u, pw = book.get_credentials()
        book.login(page, u, pw)
        page.wait_for_timeout(2000)

        # 2) reload the date page fresh, pick a bookable slot
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        try:
            page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        except PWTimeout:
            pass
        page.wait_for_timeout(1500)
        bmap = book.bookable_map(page)
        print(f"\nbookable slots on {DATE}: {sorted(bmap.keys()) or 'NONE'}")
        frag = WANT_SLOT if (WANT_SLOT and WANT_SLOT in bmap) else (
            sorted(bmap.keys())[0] if bmap else None)
        if not frag:
            print("!! no bookable slot on this date -- pick a date inside the booking window")
            ctx.close()
            return
        print(f"opening slot detail for: {book.pretty(frag)}")

        # 3) click the slot anchor -> "Your selection" modal -> fires the slot-detail call
        n_before = len(resps)
        anchor = book.slot_anchor(page, frag).first
        anchor.scroll_into_view_if_needed(timeout=3000)
        anchor.click()
        try:
            page.locator('button:has-text("Add to basket")').first.wait_for(
                state="visible", timeout=8000)
        except PWTimeout:
            print("  (Add-to-basket button did not appear; capturing whatever fired anyway)")
        page.wait_for_timeout(2500)

        # 4) locate where the bearer lives (for runtime reuse)
        storage = page.evaluate(
            r"""(prefix) => {
              const hit = (store) => {
                const out = [];
                for (let i = 0; i < store.length; i++) {
                  const k = store.key(i); const v = store.getItem(k) || '';
                  const isTok = /tok|auth|bearer|jwt|session|access/i.test(k) || v.length > 200
                                || (prefix && v.includes(prefix));
                  if (isTok) out.push({key: k, len: v.length,
                                       matches_bearer: !!(prefix && v.includes(prefix))});
                }
                return out;
              };
              return {
                localStorage: hit(window.localStorage),
                sessionStorage: hit(window.sessionStorage),
                cookie_has_bearer: !!(prefix && document.cookie.includes(prefix)),
              };
            }""",
            (bearer["value"] or "")[:24])

        ctx.close()

    # ---- persist full capture for analysis ----
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "sniff_responses.json"), "w") as f:
        json.dump(resps, f, indent=2, default=str)
    with open(os.path.join(OUT_DIR, "sniff_requests.json"), "w") as f:
        json.dump(reqs, f, indent=2, default=str)

    # ---- focused summary ----
    print("\n" + "=" * 70)
    print(f"captured {len(reqs)} better-admin requests, {len(resps)} JSON responses")
    print(f"full bodies saved to:\n  {OUT_DIR}/sniff_responses.json\n  {OUT_DIR}/sniff_requests.json")

    print("\n--- (1) BEARER TOKEN ---")
    print("token:", _short_token(bearer["value"]))
    print("first seen on:", bearer["from_url"])
    print("storage probe:", json.dumps(storage, indent=2))
    authed = sorted({r["url"].split("?")[0] for r in reqs if r["auth_present"]})
    print(f"endpoints that carry Authorization ({len(authed)}):")
    for a in authed[:25]:
        print("   ", a)

    print("\n--- (2) SLOT-DETAIL (occurrenceId + pricing_option_id) ---")
    for r in resps:
        blob = json.dumps(r["body"])
        if re.search(r"pricing_option|occurrence|purchasableOccurrence|\bslot\b", blob, re.I):
            print(f"  {r['method']} {r['status']} {r['url'][:110]}")
            print("    body[:1200]:", blob[:1200])
            print()

    print("\n--- (3) membership_user_id / user identity ---")
    for r in resps:
        blob = json.dumps(r["body"])
        if re.search(r"membership_user_id|member|\buser_id\b|\"id\"\s*:\s*\d{5,}", blob):
            print(f"  {r['method']} {r['status']} {r['url'][:110]}")
            print("    body[:1200]:", blob[:1200])
            print()


if __name__ == "__main__":
    main()
