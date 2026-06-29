"""Scout: real add-to-basket -> go to basket -> click Checkout -> dump the checkout/payment page structure.
Does not click pay or tick the terms. Headed (visible).

Run: uv run python inspect_checkout.py [HH:MM-HH:MM]
"""
import sys
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

import book  # reuse dismiss_cookies / login / add_to_basket etc.

DATE = "2026-06-03"
SLOT = sys.argv[1] if len(sys.argv) > 1 else "16:00-16:40"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def dump(page, label):
    print(f"\n===== STEP: {label} =====")
    print("URL:", page.url)
    try:
        print("--- VISIBLE TEXT (1500) ---")
        print(page.inner_text("body")[:1500])
    except Exception as e:
        print("text err", e)
    print("--- BUTTONS / LINKS / INPUTS ---")
    js = r"""
    () => {
      const out = [];
      document.querySelectorAll('button, a, input').forEach(el => {
        const t = (el.innerText||'').trim().slice(0,40);
        const type = el.getAttribute('type')||'';
        if (el.tagName==='INPUT' || t) out.push({
          tag: el.tagName.toLowerCase(), type, text: t,
          id: el.id||'', name: el.getAttribute('name')||'',
          testid: el.getAttribute('data-testid')||'',
          href: (el.getAttribute('href')||'').slice(0,80),
        });
      });
      return out.slice(0, 80);
    }
    """
    for r in page.evaluate(js):
        # filter out common irrelevant footer links
        if r["href"].startswith("https://www.better.org.uk") or r["href"].startswith("https://www.gll.org"):
            continue
        print(r)
    book.shot(page, f"chk-{label}")


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR, headless=False,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        page.wait_for_timeout(1500)
        user, pw = book.get_credentials()
        book.login(page, user, pw)
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)

        print(f"\n>>> real add-to-basket {SLOT}")
        ok = book.add_to_basket(page, book.norm_frag(SLOT), dry_run=False)
        print("add_to_basket:", ok)
        page.wait_for_timeout(2500)
        dump(page, "after-add")

        # find the Checkout / Proceed button
        for name in ["Checkout", "Proceed to checkout", "Proceed", "Go to basket", "View basket"]:
            loc = page.get_by_role("button", name=name, exact=False)
            if loc.count() == 0:
                loc = page.get_by_role("link", name=name, exact=False)
            if loc.count() > 0:
                print(f"\n>>> clicking '{name}'")
                try:
                    loc.first.click(timeout=5000)
                    page.wait_for_load_state("domcontentloaded", timeout=20000)
                    page.wait_for_timeout(3000)
                    dump(page, "after-checkout")
                except PWTimeout as e:
                    print("checkout click timeout:", e)
                break
        else:
            print("\n!! No Checkout button found, dumping the current page for troubleshooting")

        print("\n>>> Stopping here (no payment / no ticking the terms). Keeping the browser open for 60s to observe ...")
        page.wait_for_timeout(60000)
        ctx.close()


if __name__ == "__main__":
    main()
