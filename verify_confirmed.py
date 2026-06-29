"""只读：登录后打印 read_confirmed_bookings 解析结果，与真实账户核对。"""
from playwright.sync_api import sync_playwright
import book


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(book.USER_DATA_DIR, headless=True,
                                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(book.BYTIME_URL.format(venue="finsbury-leisure-centre",
                                          activity="badminton-40min", date="2026-06-10"),
                  wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        u, pw = book.get_credentials()
        book.login(page, u, pw)

        rows = book.read_confirmed_bookings(page)
        print(f"\n解析到 {len(rows)} 条已确认预订：")
        for r in sorted(rows, key=lambda x: (x["date"], x["start"])):
            print(f"   {r['date']}  {r['start']}-{r['end']}  {r['court']}")
        ctx.close()


if __name__ == "__main__":
    main()
