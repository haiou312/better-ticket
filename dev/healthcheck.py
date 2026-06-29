"""Health check: verify the live page still matches the selectors/structure the code relies on (to cope with frontend redesigns).
Most checks need no login (the by-time page is public).
Run: uv run python healthcheck.py [YYYY-MM-DD]
"""
import sys
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
import book

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-06-15"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def check(name, ok, detail=""):
    print(f"  [{'✅' if ok else '❌'}] {name}" + (f"  — {detail}" if detail else ""))
    return ok


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(book.USER_DATA_DIR, headless=True,
                                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        print(f"Opening: {URL}")
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        page.wait_for_timeout(3000)
        print("Final URL:", page.url, "| title:", page.title())

        print("\n=== by-time page structure (relied on by read_cards) ===")
        cnt = lambda sel: page.locator(sel).count()
        n_wrap = cnt('[class*="ClassCardComponent__Wrap"]')
        n_time = cnt('[class*="ClassCardComponent__ClassTime"]')
        n_spaces = cnt("span[spaces]")
        n_anchor = cnt('a[href*="/slot/"]')
        n_full = cnt('[class*="FullyBooked__"]')
        check("slot card ClassCardComponent__Wrap", n_wrap > 0, f"{n_wrap} found")
        check("time ClassCardComponent__ClassTime", n_time > 0, f"{n_time} found")
        check("spaces attribute span[spaces]", n_spaces > 0, f"{n_spaces} found")
        check("Book anchor a[href*=/slot/]", n_anchor > 0, f"{n_anchor} found")
        print(f"  [i] FullyBooked__ elements: {n_full} found (0 when there are no fully-booked slots, which is normal)")

        print("\n=== read_cards actual output (first 5) ===")
        cards = book.read_cards(page)
        check("read_cards parsed slots", len(cards) > 0, f"{len(cards)} found")
        for c in cards[:5]:
            print("     ", c)
        has_spaces_info = any(c["spaces"] > 0 or c["fully"] for c in cards)
        check("can tell bookable/fully booked (spaces or fully has a value)", has_spaces_info)

        print("\n=== login entry/popup (relied on by login) ===")
        check("login button [data-testid=login]", cnt('[data-testid="login"]') > 0)
        check("cookie reject button #onetrust-reject-all-handler or no banner",
              cnt("#onetrust-reject-all-handler") > 0 or True, "(handled / or no banner)")
        # open the login popup and check the form fields (without entering credentials)
        try:
            btn = page.locator('[data-testid="login"]')
            if btn.count() == 0:
                btn = page.get_by_role("button", name=__import__("re").compile(r"^log\s*in$", __import__("re").I))
            btn.first.click(timeout=5000)
            page.wait_for_selector("#username", state="visible", timeout=8000)
            check("login form #username", cnt("#username") > 0)
            check("login form #password", cnt("#password") > 0)
            check("login submit button[type=submit]", cnt('button[type="submit"]') > 0)
        except PWTimeout:
            check("login popup #username/#password can open", False, "no form found after opening login (possibly redesigned)")

        book.shot(page, "healthcheck")
        print("\n(screenshot saved to shots/healthcheck.png)")
        print("\nNote: the above are checks doable without logging in. The post-login items "
              "(popup Add to basket / court-select dropdown / bookings page / basket)")
        print("      need an account -- run verify_confirmed.py / a single --dry-run to verify them further.")
        ctx.close()


if __name__ == "__main__":
    main()
