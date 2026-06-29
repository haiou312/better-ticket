"""Verify: can the same account book multiple courts at the same time?
Approach: empty the basket -> for a time with multiple free courts where the user has no booking that day,
add twice in a row and see whether the basket becomes 2 items with different courts.
Then empty the basket (no payment).
Run: uv run python verify_multicourt.py [DATE] [SLOT]
"""
import sys
from playwright.sync_api import sync_playwright
import book

DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-06-10"
SLOT = book.norm_frag(sys.argv[2] if len(sys.argv) > 2 else "16:40-17:20")
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(book.USER_DATA_DIR, headless=True,
                                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        u, pw = book.get_credentials()
        book.login(page, u, pw)

        book.clear_basket(page)  # start clean

        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        card = {c["time"]: c for c in book.read_cards(page)}.get(SLOT)
        print(f"{SLOT} card: {card}")
        print(f"basket_count at start: {book.basket_count(page)}")

        print("\n>>> 1st add to basket")
        ok1 = book.add_one_court(page, SLOT)
        print("ok1:", ok1, "| basket_count:", book.basket_count(page))

        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        card2 = {c["time"]: c for c in book.read_cards(page)}.get(SLOT)
        print(f"{SLOT} card after adding: {card2}  (anchor still there? {book.slot_anchor(page, SLOT).count()>0})")

        print("\n>>> 2nd add to basket (same time)")
        ok2 = book.add_one_court(page, SLOT)
        print("ok2:", ok2, "| basket_count:", book.basket_count(page))

        print("\n>>> basket details:")
        for it in book.read_basket(page):
            print("   ", it)

        print("\n>>> emptying the basket")
        book.clear_basket(page)
        ctx.close()


if __name__ == "__main__":
    main()
