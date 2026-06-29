"""Inspect the login form and an available slot-detail page (no credentials needed).

Run: uv run python inspect_flow.py
"""
from playwright.sync_api import sync_playwright

BYTIME = "https://bookings.better.org.uk/location/finsbury-leisure-centre/badminton-40min/2026-06-03/by-time"
SLOT = "https://bookings.better.org.uk/location/finsbury-leisure-centre/badminton-40min/2026-06-03/by-time/slot/16:00-16:40/88481f0f"


def dump_inputs(page, label):
    print(f"\n=== INPUTS on {label} ===")
    js = r"""
    () => Array.from(document.querySelectorAll('input,button,select,textarea')).map(el => ({
      tag: el.tagName.toLowerCase(),
      type: el.getAttribute('type')||'',
      name: el.getAttribute('name')||'',
      id: el.id||'',
      placeholder: el.getAttribute('placeholder')||'',
      aria: el.getAttribute('aria-label')||'',
      text: (el.innerText||'').trim().slice(0,40),
      autocomplete: el.getAttribute('autocomplete')||'',
    }))
    """
    for row in page.evaluate(js):
        # skip empty noise
        if row["tag"] == "button" and not row["text"]:
            continue
        print(row)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()

        # 1) by-time page, reject cookies, click Log in
        page.goto(BYTIME, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2000)
        try:
            page.click("#onetrust-reject-all-handler", timeout=4000)
            print("rejected cookies")
        except Exception as e:
            print("no cookie banner / err:", e)
        page.wait_for_timeout(1000)

        print("\n##### LOGIN FLOW #####")
        try:
            page.get_by_role("button", name="Log in").first.click(timeout=5000)
            page.wait_for_load_state("networkidle", timeout=20000)
            page.wait_for_timeout(2500)
        except Exception as e:
            print("login click err:", e)
        print("URL after Log in click:", page.url)
        print("Title:", page.title())
        dump_inputs(page, "login page")
        page.screenshot(path="login_dump.png", full_page=True)

        # 2) available slot detail page
        print("\n##### SLOT DETAIL FLOW #####")
        page.goto(SLOT, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(3000)
        print("Slot URL:", page.url)
        print("Slot Title:", page.title())
        print("\n=== SLOT PAGE VISIBLE TEXT (2000 chars) ===")
        print(page.inner_text("body")[:2000])
        dump_inputs(page, "slot detail page")
        page.screenshot(path="slot_dump.png", full_page=True)
        with open("slot_dump.html", "w") as f:
            f.write(page.content())

        browser.close()


if __name__ == "__main__":
    main()
