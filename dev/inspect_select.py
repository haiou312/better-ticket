"""Read-only: open a slot popup and capture the 'Select location' dropdown structure + options + when add-to-basket becomes available."""
import sys
from playwright.sync_api import sync_playwright
import book

DATE = sys.argv[2] if len(sys.argv) > 2 else "2026-06-10"
SLOT = sys.argv[1] if len(sys.argv) > 1 else "18:00-18:40"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(book.USER_DATA_DIR, headless=True,
                                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        page.wait_for_timeout(1200)
        u, pw = book.get_credentials()
        book.login(page, u, pw)
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)

        frag = book.norm_frag(SLOT)
        cards = {c["time"]: c for c in book.read_cards(page)}
        print(f"{frag} card:", cards.get(frag))
        if book.slot_anchor(page, frag).count() == 0:
            print("this slot has no bookable anchor (fully booked or not bookable)")
            ctx.close(); return
        book.slot_anchor(page, frag).first.click()

        # observe when add-to-basket goes from disabled to enabled
        for i in range(12):
            page.wait_for_timeout(500)
            info = page.evaluate(r"""
            () => {
              const sel = document.querySelector('select');
              const add = [...document.querySelectorAll('button')].find(b=>/add to basket/i.test(b.innerText||''));
              const booknow = [...document.querySelectorAll('button')].find(b=>/book\s*now/i.test(b.innerText||''));
              return {
                hasSelect: !!sel,
                selName: sel ? (sel.name||sel.id||'') : '',
                options: sel ? [...sel.options].map(o=>({v:o.value, t:o.textContent.trim()})) : [],
                addVisible: !!add, addDisabled: add ? add.disabled : null,
                bookNowDisabled: booknow ? booknow.disabled : null,
              };
            }
            """)
            print(f"t+{(i+1)*0.5:.1f}s:", info)
            if info["hasSelect"] and info["addDisabled"] is False:
                break
        book.shot(page, f"sel-{frag.replace(':','')}")
        ctx.close()


if __name__ == "__main__":
    main()
