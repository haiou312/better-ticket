"""验证假设①：购物车是否账户级、跨会话可见。
1) 持久会话清空购物车 → 加 1 块（Jun 10 16:00，窗口外、临时占用）。
2) 全新（无 profile）会话登录 → 读购物车，看那 1 块是否可见。
3) 持久会话清空购物车。
"""
from playwright.sync_api import sync_playwright
import book

DATE = "2026-06-10"
SLOT = "16:00-16:40"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def main():
    with sync_playwright() as p:
        u, pw = book.get_credentials()

        # --- 会话 A：持久 profile，加购 ---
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
        print(f"[A] 加购 {SLOT}: {okA} | A 会话购物车: {book.read_basket(pa)}")

        # --- 会话 B：全新 context（无 cookie），独立登录，看购物车 ---
        b_browser = p.chromium.launch(headless=True)
        b = b_browser.new_context(viewport={"width": 1280, "height": 900})
        pb = b.new_page()
        pb.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(pb)
        book.login(pb, u, pw)
        items_b = book.read_basket(pb)
        print(f"[B] 全新会话登录后购物车: {items_b}")
        print(f"\n>>> 结论：购物车{'【账户级，跨会话可见】✅' if items_b else '【仅本会话可见，跨会话不可见】❌'}")
        b_browser.close()

        # --- 清理 ---
        book.clear_basket(pa)
        a.close()


if __name__ == "__main__":
    main()
