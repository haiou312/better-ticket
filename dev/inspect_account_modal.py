"""Read-only probe: (A) the structure of the My account confirmed-bookings page; (B) how the slot popup selects a court / adds to basket.
Does not add to basket or place an order.
Run: uv run python inspect_account_modal.py [SLOT]
"""
import sys
from playwright.sync_api import sync_playwright
import book

DATE = "2026-06-03"
SLOT = sys.argv[1] if len(sys.argv) > 1 else "16:40-17:20"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)

ACCOUNT_URLS = [
    "https://myaccount.better.org.uk/",
    "https://myaccount.better.org.uk/bookings",
    "https://myaccount.better.org.uk/activities",
    "https://bookings.better.org.uk/account/bookings",
]


def dump_controls(page, limit=70):
    js = r"""
    () => {
      const out = [];
      document.querySelectorAll('button, a, input, select, [role=radio], [role=option], li, label').forEach(el => {
        const t = (el.innerText||'').trim().slice(0,55);
        const disabled = el.disabled===true || el.getAttribute('aria-disabled')==='true';
        if (el.tagName==='INPUT'||el.tagName==='SELECT'||t) out.push({
          tag: el.tagName.toLowerCase(), type: el.getAttribute('type')||'',
          role: el.getAttribute('role')||'', disabled, testid: el.getAttribute('data-testid')||'',
          text: t, href: (el.getAttribute('href')||'').slice(0,70),
        });
      });
      return out.slice(0, 70);
    }
    """
    try:
        for r in page.evaluate(js):
            if r["href"].startswith(("https://www.better.org.uk", "https://www.gll.org")):
                continue
            print(r)
    except Exception as e:
        print("controls err:", e)


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR, headless=True, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        page.wait_for_timeout(1200)
        u, pw = book.get_credentials()
        book.login(page, u, pw)

        # ---------- PART A: My account ----------
        print("\n########## PART A: MY ACCOUNT ##########")
        for au in ACCOUNT_URLS:
            try:
                page.goto(au, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(3000)
                print(f"\n===== {au} -> {page.url} | title={page.title()!r} =====")
                txt = page.inner_text("body")[:1200]
                print("--- TEXT ---")
                print(txt)
                print("--- CONTROLS ---")
                dump_controls(page)
                book.shot(page, "acct-" + au.split("//")[1].replace("/", "_")[:30])
            except Exception as e:
                print(f"  ({au} err: {e})")

        # ---------- PART B: slot modal ----------
        print("\n########## PART B: SLOT MODAL ##########")
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        frag = book.norm_frag(SLOT)
        print("slot:", frag, "anchor count:", book.slot_anchor(page, frag).count())
        book.slot_anchor(page, frag).first.click()
        page.wait_for_timeout(5000)  # wait for the popup + courts to load
        print("--- MODAL TEXT ---")
        try:
            print(page.get_by_text("Your selection", exact=False).first.evaluate(
                "el => { let n=el; for(let i=0;i<7;i++){ if(n.parentElement) n=n.parentElement;} return n.innerText; }")[:1200])
        except Exception as e:
            print("modal text err:", e, "| body:", page.inner_text("body")[:600])
        print("--- MODAL CONTROLS ---")
        dump_controls(page)
        book.shot(page, f"modalB-{frag.replace(':','')}")
        with open(f"modalB_{frag.replace(':','')}.html", "w") as f:
            f.write(page.content())
        ctx.close()


if __name__ == "__main__":
    main()
