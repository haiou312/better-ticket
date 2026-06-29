"""One-off page inspector: dump the by-time page DOM so we can build accurate selectors.

Run: uv run python inspect_page.py
"""
import sys
from playwright.sync_api import sync_playwright

URL = "https://bookings.better.org.uk/location/finsbury-leisure-centre/badminton-40min/2026-06-03/by-time"


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(URL, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(4000)

        print("=== TITLE ===")
        print(page.title())
        print("=== URL (after any redirect) ===")
        print(page.url)

        # Visible text
        print("\n=== VISIBLE TEXT (first 3000 chars) ===")
        try:
            txt = page.inner_text("body")
            print(txt[:3000])
        except Exception as e:
            print("text err:", e)

        # Look for time-like strings and surrounding structure
        print("\n=== ELEMENTS CONTAINING ':' time patterns ===")
        js = r"""
        () => {
          const out = [];
          const re = /\b([01]?\d|2[0-3]):[0-5]\d\b/;
          const all = document.querySelectorAll('*');
          for (const el of all) {
            const direct = Array.from(el.childNodes)
              .filter(n => n.nodeType === 3)
              .map(n => n.textContent.trim()).join(' ');
            if (re.test(direct) && direct.length < 60) {
              out.push({
                tag: el.tagName.toLowerCase(),
                cls: el.className && el.className.toString().slice(0,120),
                text: direct.slice(0,60),
              });
            }
            if (out.length > 40) break;
          }
          return out;
        }
        """
        for row in page.evaluate(js):
            print(row)

        # Buttons / links
        print("\n=== BUTTONS & LINKS (text + class) ===")
        js2 = r"""
        () => {
          const out = [];
          document.querySelectorAll('button, a').forEach(el => {
            const t = (el.innerText||'').trim().slice(0,40);
            if (t) out.push({tag: el.tagName.toLowerCase(), text: t, cls: (el.className||'').toString().slice(0,80), href: el.getAttribute('href')||''});
          });
          return out.slice(0, 60);
        }
        """
        for row in page.evaluate(js2):
            print(row)

        # Save full HTML + screenshot for offline inspection
        html = page.content()
        with open("page_dump.html", "w") as f:
            f.write(html)
        page.screenshot(path="page_dump.png", full_page=True)
        print("\n=== saved page_dump.html and page_dump.png ===")
        print("HTML length:", len(html))

        browser.close()


if __name__ == "__main__":
    main()
