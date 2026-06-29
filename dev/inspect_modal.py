"""Open the 'Your selection' popup for a slot and dump its contents (without adding to basket).
Run: uv run python inspect_modal.py 16:40-17:20
"""
import sys
from playwright.sync_api import sync_playwright
import book

DATE = "2026-06-03"
SLOT = sys.argv[1] if len(sys.argv) > 1 else "16:40-17:20"
URL = book.BYTIME_URL.format(venue="finsbury-leisure-centre", activity="badminton-40min", date=DATE)


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR, headless=True, viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        page.wait_for_timeout(1500)
        u, pw = book.get_credentials()
        book.login(page, u, pw)
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)

        frag = book.norm_frag(SLOT)
        a = book.slot_anchor(page, frag).first
        print("anchor count:", book.slot_anchor(page, frag).count())
        a.scroll_into_view_if_needed()
        a.click()
        page.wait_for_timeout(4000)  # wait for the popup + spinner to finish loading

        # find the popup container: the nearest ancestor containing 'Your selection'
        print("\n=== MODAL TEXT ===")
        try:
            print(page.get_by_text("Your selection", exact=False).first
                  .evaluate("el => { let n=el; for(let i=0;i<6;i++){ if(n.parentElement) n=n.parentElement;} return n.innerText; }")[:1500])
        except Exception as e:
            print("modal text err:", e)
            print(page.inner_text("body")[:1500])

        print("\n=== MODAL CONTROLS (button/input/select/label/radio) ===")
        js = r"""
        () => {
          const out = [];
          document.querySelectorAll('button, input, select, label, [role=radio], [role=option], li').forEach(el => {
            const t = (el.innerText||'').trim().slice(0,50);
            const disabled = el.disabled === true || el.getAttribute('aria-disabled')==='true';
            if (el.tagName==='INPUT' || el.tagName==='SELECT' || t) out.push({
              tag: el.tagName.toLowerCase(), type: el.getAttribute('type')||'',
              role: el.getAttribute('role')||'', disabled, text: t,
              cls: (el.className||'').toString().slice(0,60),
            });
          });
          return out.slice(0, 60);
        }
        """
        for r in page.evaluate(js):
            print(r)

        book.shot(page, f"modal-{frag.replace(':','')}")
        with open(f"modal_{frag.replace(':','')}.html", "w") as f:
            f.write(page.content())
        ctx.close()


if __name__ == "__main__":
    main()
