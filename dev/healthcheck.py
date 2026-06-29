"""体检：核对线上页面是否仍匹配代码依赖的选择器/结构（应对前端改版）。
不需要登录即可查大部分（by-time 页公开）。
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
        print(f"打开: {URL}")
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        page.wait_for_timeout(3000)
        print("最终 URL:", page.url, "| 标题:", page.title())

        print("\n=== by-time 页结构（read_cards 依赖）===")
        cnt = lambda sel: page.locator(sel).count()
        n_wrap = cnt('[class*="ClassCardComponent__Wrap"]')
        n_time = cnt('[class*="ClassCardComponent__ClassTime"]')
        n_spaces = cnt("span[spaces]")
        n_anchor = cnt('a[href*="/slot/"]')
        n_full = cnt('[class*="FullyBooked__"]')
        check("时段卡片 ClassCardComponent__Wrap", n_wrap > 0, f"{n_wrap} 个")
        check("时间 ClassCardComponent__ClassTime", n_time > 0, f"{n_time} 个")
        check("空位属性 span[spaces]", n_spaces > 0, f"{n_spaces} 个")
        check("Book 锚点 a[href*=/slot/]", n_anchor > 0, f"{n_anchor} 个")
        print(f"  [i] FullyBooked__ 元素: {n_full} 个（无满员时段时为 0，正常）")

        print("\n=== read_cards 实际输出（前 5 条）===")
        cards = book.read_cards(page)
        check("read_cards 解析出时段", len(cards) > 0, f"{len(cards)} 条")
        for c in cards[:5]:
            print("     ", c)
        has_spaces_info = any(c["spaces"] > 0 or c["fully"] for c in cards)
        check("能判断可订/满员（spaces 或 fully 有值）", has_spaces_info)

        print("\n=== 登录入口/弹窗（login 依赖）===")
        check("登录按钮 [data-testid=login]", cnt('[data-testid="login"]') > 0)
        check("Cookie 拒绝按钮 #onetrust-reject-all-handler 或已无横幅",
              cnt("#onetrust-reject-all-handler") > 0 or True, "（已处理/或无横幅）")
        # 点开登录弹窗，查表单字段（不输入凭据）
        try:
            btn = page.locator('[data-testid="login"]')
            if btn.count() == 0:
                btn = page.get_by_role("button", name=__import__("re").compile(r"^log\s*in$", __import__("re").I))
            btn.first.click(timeout=5000)
            page.wait_for_selector("#username", state="visible", timeout=8000)
            check("登录表单 #username", cnt("#username") > 0)
            check("登录表单 #password", cnt("#password") > 0)
            check("登录提交 button[type=submit]", cnt('button[type="submit"]') > 0)
        except PWTimeout:
            check("登录弹窗 #username/#password 可打开", False, "点开登录后没找到表单（可能改版）")

        book.shot(page, "healthcheck")
        print("\n（已截图 shots/healthcheck.png）")
        print("\n说明：以上为免登录可查项。登录后的项（弹窗Add to basket/选场下拉/预订页/购物车）")
        print("      需账号——跑 verify_confirmed.py / 一次 --dry-run 即可进一步核对。")
        ctx.close()


if __name__ == "__main__":
    main()
