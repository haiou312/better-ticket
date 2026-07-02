"""Sniff the backend API the by-time SPA calls (read-only, no login needed for availability).

Run: uv run python dev/sniff_api.py [YYYY-MM-DD]
Prints every request to better-admin.org.uk / any /api/ endpoint, with JSON bodies.
"""
import sys
from playwright.sync_api import sync_playwright

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-07-16"
URL = (f"https://bookings.better.org.uk/location/finsbury-leisure-centre/"
       f"badminton-40min/{DATE}/by-time")


def main():
    calls = []
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_context().new_page()

        def on_resp(resp):
            u = resp.url
            if "better-admin.org.uk" in u or "/api/" in u:
                ct = resp.headers.get("content-type", "")
                body = ""
                if "json" in ct:
                    try:
                        body = resp.text()
                    except Exception as e:
                        body = f"(body err: {e})"
                calls.append({"m": resp.request.method, "s": resp.status,
                              "u": u, "ct": ct, "body": body})

        page.on("response", on_resp)
        page.goto(URL, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(3000)
        b.close()

    print(f"captured {len(calls)} api-ish calls for {DATE}:\n")
    for c in calls:
        print(f"--- {c['m']} {c['s']}  {c['u']}")
        print(f"    content-type: {c['ct']}")
        if c["body"]:
            print(f"    body[:1600]: {c['body'][:1600]}")
        print()


if __name__ == "__main__":
    main()
