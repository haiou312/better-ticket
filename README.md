# better-ticket — automatically grab Better badminton courts

A Playwright + Python script that automatically grabs badminton courts on [bookings.better.org.uk](https://bookings.better.org.uk) (GLL Better): log in → grab the target slots → **add to basket and email you to go pay**.

> ⚠️ **The script never auto-pays.** It only goes as far as "add to basket"; the final checkout/payment is done by you manually in the browser.

---

## What it is

Two entry points:

- **`weekly_grab.py` (the workhorse, paired with cron)** — on each RUN_DAYS day, grabs that day's preferred slots (one court each) and keeps whatever it gets.
- **`book.py` (manual version)** — grab a specified date/slots on demand, view availability, empty the basket, debug.

### weekly_grab logic

- On each day in `.env`'s **`RUN_DAYS`** (default `Wed,Thu,Fri`), it runs **independently** — no cross-day checks, no "week already done" skip.
- Target date = **run day + 7** (this Wed → next Wed, Thu → next Thu, Fri → next Fri). So over a week it books **next Wed, next Thu AND next Fri**.
- It grabs, **in priority order**, one court each: `18:00 → 18:40 → 19:20 → 20:00 → 17:20`. **No target count** — it tries all of them and keeps whatever is free.
- Adds are **sequential** (one court at a time): the cart returns 409 on concurrent writes and can reject a whole batch, so grabbing one-by-one means a taken slot only fails itself, not the rest.
- **Never clears, never pays.** A half set is fine — you curate the basket and pay manually. It doesn't start until the release time (default 22:00 = 10pm UK) and begins a few seconds early so a poll straddles the release instant.
- Every run day **emails what it grabbed** (date + slots + courts + payment link), **even if it got 0**. SQLite keeps a per-run history log only.

> ⚠️ It **over-grabs on purpose** and never removes anything: up to 5 courts × 3 days = **up to 15 holds a week**. **Before paying, delete the ones you don't want** — otherwise you'd pay for all of them. Nothing is ever auto-paid.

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
| `RUN_DAYS` | which days to run (default `Wed,Thu,Fri`). Comma-separated abbreviations, e.g. `Mon,Wed,Fri` / `Mon,Fri` / `Wed`. **Change this to switch days** (set cron to run daily and let this decide whether today does any work) |
| `GMAIL_USER` | the Gmail address used to send mail |
| `GMAIL_APP_PASSWORD` | Gmail **app-specific password** (not your login password: Google Account → Security → 2-Step Verification → App passwords) |
| `EMAIL_TO` | recipient (defaults to `GMAIL_USER`, can be set to a different mailbox) |

### `weekly_grab.py` command-line arguments (defaults are usually fine)

| Argument | Description | Default |
|------|------|------|
| `--windows` | preferred slots (in priority order, space-separated) | `18:00-18:40 18:40-19:20 19:20-20:00 20:00-20:40` |
| `--fallback` | lower-priority slots, tried after `--windows` | `17:20-18:00` |
| `--release-time` | release time `HH:MM`; don't grab until then | `22:00` (10pm UK) |
| `--max-minutes` | maximum time per run (minutes) | `5` |
| `--venue` / `--activity` | venue / activity slug | `finsbury-leisure-centre` / `badminton-40min` |
| `--headed` | headed browser (default is headless, cron-friendly) | no |
| `--no-wait` | don't wait for release time, grab immediately (debugging) | — |
| `--no-email` | don't send email | — |
| `--target-date` | override the target date `YYYY-MM-DD` (debugging) | auto = today + 7 |
| `--force` | run even if today is not in RUN_DAYS | — |

### `book.py` command-line arguments (manual version)

`--venue` `--activity` `--date` `--times` (target slots, in priority order) `--start-at` (start grabbing at this time) `--interval` (refresh interval in seconds) `--max-minutes` `--headless` `--list` (just view availability) `--dry-run` (don't actually add to basket) `--to-payment` (after adding, stop at the payment page) `--clear-basket` (empty the basket).

---

## How to use

```bash
# [Daily] Run the workhorse manually once (real logic, waits for the release time)
uv run python weekly_grab.py

# [Debug] Headed observation, specify a date, don't wait for release, grab only 1
uv run python weekly_grab.py --headed --no-wait --target-date 2026-06-11 --max-minutes 1

# Change which days it runs: edit RUN_DAYS in .env; change slots: --windows/--fallback (take effect next run)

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
| `db.py` | SQLite: `runs` (per-run history log). The older `weeks` table is no longer consulted for decisions. |
| `notify.py` | Gmail SMTP email notifications |
| `bookings.db` | SQLite data (created automatically, gitignored) |
| `tests/test_logic.py` | pytest pure-logic unit tests: `uv run pytest` (no browser/network, seconds) |
| `dev/` | development/diagnostic scripts (`inspect_*` to probe structure, `verify_*` to verify rules, `healthcheck` for a health check); not needed for deployment. Run them as modules: `uv run python -m dev.healthcheck`, `uv run python -m dev.verify_confirmed` |
