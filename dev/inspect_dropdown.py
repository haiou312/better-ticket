"""Probe the "Select location" dropdown: is it a native select or custom? What court options exist, and which are marked FULL?"""
import sys
from playwright.sync_api import sync_playwright
import book

DATE = sys.argv[2] if len(sys.argv) > 2 else "2026-06-11"
SLOT = book.norm_frag(sys.argv[1] if len(sys.argv) > 1 else "16:40-17:20")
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
        page.goto(URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[href*='/slot/']", timeout=8000)
        if book.slot_anchor(page, SLOT).count() == 0:
            print("no anchor"); ctx.close(); return
        book.slot_anchor(page, SLOT).first.click()
        page.wait_for_timeout(4000)

        info = page.evaluate(r"""
        () => {
          const out = {selects: [], locationLabelHtml: '', combos: []};
          // native select
          document.querySelectorAll('select').forEach(s => {
            out.selects.push({
              name: s.name||s.id||'', value: s.value,
              options: [...s.options].map(o => ({value:o.value, text:o.textContent.trim(), disabled:o.disabled}))
            });
          });
          // controls near "Select location"
          const lab = [...document.querySelectorAll('*')].find(e => /select location/i.test((e.textContent||'')) && e.children.length < 6);
          if (lab) {
            let n = lab; for (let i=0;i<3;i++){ if(n.parentElement) n=n.parentElement; }
            out.locationLabelHtml = n.outerHTML.slice(0, 1500);
          }
          // any clickable/option element containing 'Court'
          document.querySelectorAll('[role=combobox], [role=listbox], [role=option], button, li, div').forEach(e => {
            const t = (e.innerText||'').trim();
            if (/court\s*\d/i.test(t) && t.length < 40) {
              out.combos.push({tag:e.tagName.toLowerCase(), role:e.getAttribute('role')||'', cls:(e.className||'').toString().slice(0,50), text:t});
            }
          });
          out.combos = out.combos.slice(0, 15);
          return out;
        }
        """)
        print("=== native select ===")
        for s in info["selects"]:
            print(s)
        print("\n=== elements containing Court ===")
        for c in info["combos"]:
            print(c)
        # open the react-select dropdown and list the options
        print("\n=== options after opening the dropdown ===")
        ctrl = page.locator('[class*="LocationSelectionComponent__LocationSelect"]').first
        try:
            ctrl.click(timeout=4000)
            page.wait_for_timeout(800)
            opts = page.evaluate(r"""
            () => [...document.querySelectorAll('[class*="-option"], [id*="-option-"]')]
                  .map(o => ({id:o.id||'', cls:(o.className||'').toString().slice(0,40), text:(o.innerText||'').trim()}))
                  .filter(o => o.text)
            """)
            for o in opts:
                print(o)
        except Exception as e:
            print("failed to open the dropdown:", e)
        book.shot(page, f"dropdown-{SLOT.replace(':','')}")
        ctx.close()


if __name__ == "__main__":
    main()
