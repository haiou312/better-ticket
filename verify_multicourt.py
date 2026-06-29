"""验证：同一账户能否在同一时间订多块场？
做法：清空购物车 → 对一个有多块空场、且用户当天没预订的时间，连加 2 次，看 basket 是否变成 2 件不同 court。
随后清空购物车（不付款）。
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

        book.clear_basket(page)  # 干净开始

        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        card = {c["time"]: c for c in book.read_cards(page)}.get(SLOT)
        print(f"{SLOT} 卡片: {card}")
        print(f"basket_count 开始: {book.basket_count(page)}")

        print("\n>>> 第 1 次加购")
        ok1 = book.add_one_court(page, SLOT)
        print("ok1:", ok1, "| basket_count:", book.basket_count(page))

        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        card2 = {c["time"]: c for c in book.read_cards(page)}.get(SLOT)
        print(f"加购后 {SLOT} 卡片: {card2}  (anchor 还在? {book.slot_anchor(page, SLOT).count()>0})")

        print("\n>>> 第 2 次加购（同一时间）")
        ok2 = book.add_one_court(page, SLOT)
        print("ok2:", ok2, "| basket_count:", book.basket_count(page))

        print("\n>>> 购物车明细:")
        for it in book.read_basket(page):
            print("   ", it)

        print("\n>>> 清空购物车")
        book.clear_basket(page)
        ctx.close()


if __name__ == "__main__":
    main()
