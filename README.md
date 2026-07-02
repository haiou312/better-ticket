# better-ticket — automatically grab Better badminton courts

A Playwright + Python script that automatically grabs badminton courts on [bookings.better.org.uk](https://bookings.better.org.uk) (GLL Better): log in → grab the target slots → **add to basket and email you to go pay**.

> ⚠️ **The script never auto-pays.** It only goes as far as "add to basket"; the final checkout/payment is done by you manually in the browser.

---

## What it is

Two entry points:

- **`weekly_grab.py` (the workhorse, paired with cron)** — automatically grabs "4 courts on a single day" every week.
- **`book.py` (manual version)** — grab a specified date/slots on demand, view availability, empty the basket, debug.

### weekly_grab logic (repeats every week)

- Each week it only needs N slots on **one day** (default 4; a single account can only book 1 court at a given time, so it's N **different** slots on the same day).
- Which days it runs is decided by `.env`'s **`RUN_DAYS`** (default `Wed,Thu,Fri`; can be changed to `Mon,Wed,Fri`, `Mon,Fri`, `Wed`, etc.).
- Target date = **run day + 7**: each run day grabs the "it + 7" day (e.g. Wed grabs next Wednesday), **preferring the earliest run day**.
- **Cascade**: in `RUN_DAYS` order, grab the earliest day first; if it can't be filled that day, give up that day and the next run day grabs its corresponding next-week date; if the last day in `RUN_DAYS` still fails, **give up for the week**.
- **How do later run days know whether earlier ones succeeded?** Via the database's **per-week `secured` flag** — all run days of the same week land at +7 in the same next-week ISO week and share one flag; once a day fills up it's flagged, and later days that read it will skip.
- **All or nothing**: only "N filled on a single day" is accepted. If a day can't be filled, the **scattered courts are cleared** so half a set isn't left.
- **Stop once full**: after filling N on a day, the rest of the week's days auto-skip (judged from the **SQLite** record, not the account — faster, and avoids re-grabbing).
- Slot priority: `18:00→18:40→19:20→20:00`, with `17:20` as fallback if any are missing. It doesn't start grabbing until the release time (default 22:00, i.e. 10pm UK).
- Grabbed → added to basket → email sent (which day, which courts + payment link) → written to SQLite.

> ⚠️ Because "whether the week is done" is judged by the database: **after grabbing, please pay before the basket expires**, otherwise the script will think it's complete and won't top up this week, leaving you with nothing.

---

## How to deploy

**For the full steps on a new machine / scheduled go-live, see 👉 [DEPLOY.md](DEPLOY.md)** (install uv → clone → dependencies → `.env` → timezone → self-check → cron → verify → troubleshoot).

Minimal version (machine that already has uv):
```bash
uv sync                               # install dependencies
uv run playwright install chromium    # install the browser (first time)
cp .env.example .env                  # fill in account/password/email (see "Parameters" below)
# Go live: hook weekly_grab.py into cron to run at the release time every day (which day it actually grabs is decided by .env's RUN_DAYS; see DEPLOY.md)
```

---

## Parameters

### `.env` (configuration, gitignored, not uploaded)

| Variable | Description |
|------|------|
| `BETTER_USERNAME` / `BETTER_PASSWORD` | Better login (required for unattended cron) |
| `TARGET_COUNT` | how many courts to grab in a day (default `4`). **Change this to adjust the count; it takes effect on the next run, no need to change cron/restart** |
| `RUN_DAYS` | which days to run (default `Wed,Thu,Fri`). Comma-separated abbreviations, e.g. `Mon,Wed,Fri` / `Mon,Fri` / `Wed`. **Change this to switch days** (set cron to run daily and let this decide whether today does any work) |
| `GMAIL_USER` | the Gmail address used to send mail |
| `GMAIL_APP_PASSWORD` | Gmail **app-specific password** (not your login password: Google Account → Security → 2-Step Verification → App passwords) |
| `EMAIL_TO` | recipient (defaults to `GMAIL_USER`, can be set to a different mailbox) |

### `weekly_grab.py` command-line arguments (defaults are usually fine)

| Argument | Description | Default |
|------|------|------|
| `--target-count` | how many to fill in one day | reads `.env`'s `TARGET_COUNT` (default 4); the command line can override |
| `--windows` | preferred slots (in priority order, space-separated) | `18:00-18:40 18:40-19:20 19:20-20:00 20:00-20:40` |
| `--fallback` | fallback slots | `17:20-18:00` |
| `--release-time` | release time `HH:MM`; don't grab until then | `22:00` (10pm UK) |
| `--max-minutes` | maximum time per run (minutes) | `10` |
| `--venue` / `--activity` | venue / activity slug | `finsbury-leisure-centre` / `badminton-40min` |
| `--headed` | headed browser (default is headless, cron-friendly) | no |
| `--no-wait` | don't wait for release time, grab immediately (debugging) | — |
| `--no-email` | don't send email | — |
| `--target-date` | override the target date `YYYY-MM-DD` (debugging) | auto = today + 7 |
| `--force` | run even if today is not Wed/Thu/Fri | — |

### `book.py` command-line arguments (manual version)

`--venue` `--activity` `--date` `--times` (target slots, in priority order) `--start-at` (start grabbing at this time) `--interval` (refresh interval in seconds) `--max-minutes` `--headless` `--list` (just view availability) `--dry-run` (don't actually add to basket) `--to-payment` (after adding, stop at the payment page) `--clear-basket` (empty the basket).

---

## How to use

```bash
# [Daily] Run the workhorse manually once (real logic, waits for the release time)
uv run python weekly_grab.py

# [Debug] Headed observation, specify a date, don't wait for release, grab only 1
uv run python weekly_grab.py --headed --no-wait --target-date 2026-06-11 --target-count 1

# Change "how many to grab": edit TARGET_COUNT in .env and save (takes effect on the next run)

# View availability for a day (read-only, no login or ordering)
uv run python book.py --date 2026-06-11 --list

# Manually grab a few slots on demand (headed; once grabbed, the window stays open for you to pay)
uv run python book.py --date 2026-06-11 --times "18:00-18:40" "18:40-19:20"

# Empty the basket (clear the unpaid temporary holds)
uv run python book.py --clear-basket

# View run logs / grab history
tail -f grab.log
uv run python -c "import db;[print(r['run_date'],r['run_weekday'],r['target_date'],r['status'],r['added_count']) for r in db.history()]"

# Run unit tests (pure logic, no browser, seconds)
uv run pytest
```

**Paying after a grab**: receive the "grabbed it" email → open <https://bookings.better.org.uk/basket/checkout> → pay yourself (the hold expires, so do it soon).

---

## How it works / reliability (verified in practice)

- **Fast path (default, `api.py`)**: the by-time page is a React SPA backed by a REST API at `better-admin.org.uk`. `weekly_grab` drives that API directly (via `httpx`, with the SPA's bearer token captured off its own requests). At release it **reads all target time slots' `GET /v2/slots` in parallel** (each returns the per-court occurrence ids + who's free; no page reload, no per-time polling) and then **adds every court it wants in ONE batch `POST /cart/add`**. This is the key to beating bots: all N courts land in ~1s instead of the 3–5s-per-court click→modal→enable→add UI dance. Notes on why it's built this way (all verified against the live API): concurrent *separate* add POSTs race the cart's optimistic lock (409, dropped items) so adds are **batched, not parallelized**; the activities endpoints 403 without a browser `User-Agent` (cookies not needed); it starts a few seconds before release so a read straddles the exact release instant; and the basket is cleared first so it can trust the basket as the source of truth on any partial add. If the API session can't be readied (no token/membership), it automatically falls back to the UI path below.
- The by-time page is an SPA. A bookable card has `<span spaces="N">` (N = the number of **available courts** at that time) + `a[href*="/slot/<time>/<id>"]`; a fully-booked single court shows `Fully booked` (no anchor); a multi-court slot keeps its anchor even at 0 spaces → **decide bookable by `spaces>0`**.
- Clicking Book pops up "Your selection", and **Add to basket becomes available about 1s later** → the script polls until it's available before clicking.
- "Select location" is a react-select dropdown; the default court may be full (`FULL - Court X`) → the script automatically switches to a court that doesn't contain FULL before adding.
- **A single account can only book 1 court per time slot** (after booking, that slot's `spaces=0` for you and the anchor disappears) → you can only grab different slots.
- The basket is **account-level and visible across sessions**: after a headless cron adds, you can log in with your own browser to see it and pay.
- Email goes via Gmail SMTP (SSL uses `certifi` certs to avoid macOS verification failures).

## Safety boundaries

- **Never** clicks "Pay … now", **never** ticks Terms, **never** enters payment info (even under cron). Payment is done only by you, manually.
- `.env` (account/email passwords), `bookings.db`, `.browser-profile/` (login session), `shots/`, and `grab.log` are all gitignored, **so they won't be uploaded to GitHub**.

## Files

| File | Purpose |
|------|------|
| `DEPLOY.md` | step-by-step guide for new-machine deployment / cron go-live |
| `weekly_grab.py` | weekly auto-grab (cron entry point / main orchestration) |
| `api.py` | **fast path**: drives the Better backend REST API directly (poll `/v2/times`, POST `/cart/add`) instead of reloading + clicking — much faster to claim a slot |
| `book.py` | manual version + all reusable Playwright functions (also the UI fallback path) |
| `db.py` | SQLite: `weeks` (whether the week is done, the decision basis) + `runs` (run log) |
| `notify.py` | Gmail SMTP email notifications |
| `bookings.db` | SQLite data (created automatically, gitignored) |
| `tests/test_logic.py` | pytest pure-logic unit tests: `uv run pytest` (no browser/network, seconds) |
| `dev/` | development/diagnostic scripts (`inspect_*` to probe structure, `verify_*` to verify rules, `healthcheck` for a health check); not needed for deployment. Run them as modules: `uv run python -m dev.healthcheck`, `uv run python -m dev.verify_confirmed` |
