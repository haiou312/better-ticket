"""Read-only: dump the card DOM structure of the My account bookings page to determine stable selectors."""
from playwright.sync_api import sync_playwright
import book

BOOKINGS = "https://myaccount.better.org.uk/bookings/upcoming"


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(book.USER_DATA_DIR, headless=True,
                                                    viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # ensure logged in
        page.goto(book.BYTIME_URL.format(venue="finsbury-leisure-centre",
                                          activity="badminton-40min", date="2026-06-10"),
                  wait_until="domcontentloaded", timeout=40000)
        book.dismiss_cookies(page)
        u, pw = book.get_credentials()
        book.login(page, u, pw)

        page.goto(BOOKINGS, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(3500)
        print("URL:", page.url)
        # find elements containing a date 'DD Mon YYYY', then look upward for the repeating card container class
        js = r"""
        () => {
          const reDate = /\b\d{2}\s\w{3}\s\d{4}\b/;
          const reTime = /\b\d{2}:\d{2}\s*-\s*\d{2}:\d{2}\b/;
          // find all smallest elements containing time text, then trace back to the card
          const out = [];
          const seen = new Set();
          document.querySelectorAll('*').forEach(el => {
            const t = (el.textContent||'').trim();
            if (reDate.test(t) && reTime.test(t) && t.length < 200) {
              // record this element and its class (possibly the card)
              const key = el.className + '|' + t.slice(0,40);
              if (!seen.has(key)) { seen.add(key);
                out.push({ tag: el.tagName.toLowerCase(), cls: (el.className||'').toString().slice(0,80), text: t.replace(/\s+/g,' ').slice(0,120) });
              }
            }
          });
          return out.slice(0, 25);
        }
        """
        for r in page.evaluate(js):
            print(r)
        ctx.close()


if __name__ == "__main__":
    main()
