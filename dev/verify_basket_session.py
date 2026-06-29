"""Verify hypothesis (1): is the basket account-level and visible across sessions.
1) Persistent session empties the basket -> add 1 court (Jun 10 16:00, out of window, a temporary hold).
2) A brand-new (no profile) session logs in -> read the basket, see whether that 1 court is visible.
3) Persistent session empties the basket.
"""
from playwright.sync_api import sync_playwright
import book

DATE = "2026-06-10"
SLOT = "16:00-16:40"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def main():
    with sync_playwright() as p:
        u, pw = book.get_credentials()

        # --- Session A: persistent profile, add to basket ---
        a = p.chromium.launch_persistent_context(book.USER_DATA_DIR, headless=True,
                                                 viewport={"width": 1280, "height": 900})
        pa = a.pages[0] if a.pages else a.new_page()
        pa.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(pa)
        book.login(pa, u, pw)
        book.clear_basket(pa)
        pa.goto(URL, wait_until="domcontentloaded", timeout=40000)
        pa.wait_for_selector("a[href*='/slot/']", timeout=8000)
        okA = book.add_one_court(pa, book.norm_frag(SLOT))
        print(f"[A] add to basket {SLOT}: {okA} | session A basket: {book.read_basket(pa)}")

        # --- Session B: brand-new context (no cookies), independent login, view basket ---
        b_browser = p.chromium.launch(headless=True)
        b = b_browser.new_context(viewport={"width": 1280, "height": 900})
        pb = b.new_page()
        pb.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(pb)
        book.login(pb, u, pw)
        items_b = book.read_basket(pb)
        print(f"[B] basket after logging in to a brand-new session: {items_b}")
        print(f"\n>>> Conclusion: the basket is {'[account-level, visible across sessions] ✅' if items_b else '[only visible in this session, not across sessions] ❌'}")
        b_browser.close()

        # --- cleanup ---
        book.clear_basket(pa)
        a.close()


if __name__ == "__main__":
    main()
