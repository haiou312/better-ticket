# Deployment guide (new machine)

Deploy "automatically grab Better badminton courts every week" onto a new machine. **Just follow the steps in order.**
This is written primarily for **macOS**, with Linux server differences at the end.

---

## What it will do (read this first)

- cron triggers every day **after the UK 22:00 (10pm) release**; **which days it actually grabs is decided by `.env`'s `RUN_DAYS`** (default Wed/Thu/Fri, changeable). A run day grabs **TARGET_COUNT** courts (default 4, changeable in `.env`) of different slots on the "run day + 7 days" day (preferring 18:00→20:00, with 17:20 as fallback).
- **All or nothing**: if a day can't be filled, clear it and give up that day; the next run day grabs its corresponding next-week date instead; if the last day in `RUN_DAYS` still fails, give up for the week. Once a day fills up, the rest of the week's days auto-skip (a database flag).
- Grabbed courts are **added to the basket and an email is sent** to notify you, **never auto-paying**.

### ⚠️ Three hard prerequisites (it won't succeed without them)
1. **On the `RUN_DAYS` days, at UK 22:00 (10pm) the machine must be on, awake, and online** (a laptop that's asleep/offline won't run).
2. **The machine's timezone must align with the release time** (see step 5).
3. **After receiving the "grabbed it" email, you must pay before the basket expires** — the script judges "the week is done" from the database, won't auto re-grab, and if unpaid the week ends up empty.

---

## Step 1 · Install prerequisites

### 1.1 Install uv (Python package manager)
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# Reopen the terminal, or: source $HOME/.local/bin/env
uv --version    # success if it prints a version
```
> uv automatically downloads the Python the project needs; you don't need to install Python separately.

### 1.2 Confirm git is present
```bash
git --version    # if not: on macOS install Xcode Command Line Tools (xcode-select --install)
```

---

## Step 2 · Get the code
```bash
cd ~                                  # or wherever you want to put it
git clone <your GitHub repo URL> better-ticket
cd better-ticket
pwd                                   # note this absolute path; cron needs it later, call it <PROJECT_DIR>
```

---

## Step 3 · Install dependencies + browser
```bash
uv sync                               # install dependencies per uv.lock into the project's .venv (doesn't pollute the system)
uv run playwright install chromium    # download the browser (~100MB, slower the first time)
```

---

## Step 4 · Configure `.env` (secrets are not on GitHub, must be created)
```bash
cp .env.example .env
```
Open `.env` in an editor and fill in:

| Variable | What to put |
|------|--------|
| `BETTER_USERNAME` / `BETTER_PASSWORD` | your Better login email / password |
| `TARGET_COUNT` | how many courts to grab in a day (default `4`; change it here later if you want) |
| `RUN_DAYS` | which days to run (default `Wed,Thu,Fri`). Comma-separated abbreviations, e.g. `Mon,Wed,Fri` / `Mon,Fri` / `Wed`. Each run day grabs the "it + 7" day, preferring the earliest day, rolling over to the next run day if not filled. **Change days only here later** |
| `GMAIL_USER` | the Gmail address used to send notifications |
| `GMAIL_APP_PASSWORD` | Gmail **app-specific password** (16 chars, not your login password) → Google Account → Security → 2-Step Verification → App passwords to generate |
| `EMAIL_TO` | the mailbox that receives notifications (can differ from the Gmail, e.g. your work email) |

> `.env` is already in `.gitignore` and won't be uploaded to GitHub. Each machine must create its own.

---

## Step 5 · Timezone (most critical, easy to get wrong)

The release is at **UK time 22:00 (10pm)**, and the script judges by the **machine's local time**. Pick one of two:

**Option A (recommended): set the machine's timezone to the UK**
```bash
# macOS:
sudo systemsetup -settimezone Europe/London
date '+%Z %z'        # seeing GMT/+0000 or BST/+0100 means it's correct
```
After that, use 21:58 for cron and the default 22:00 for the script's `--release-time`.

**Option B: keep the machine in another timezone**
Change both the cron time and `--release-time` to "**the local time equal to UK 22:00**".
For example, on a machine in Beijing time (UTC+8), UK summer time 22:00 = Beijing **05:00 the next day**, so use `04:58` for cron and add `--release-time 05:00`.
> If unsure, use Option A — it's the most hassle-free.

---

## Step 6 · Pre-go-live self-check (no ordering, no spending)
```bash
# 6.1 Log in + read your account's confirmed bookings (validates account/password + network, read-only, no ordering)
uv run python -m dev.verify_confirmed

# 6.2 View availability for some future date (read-only)
uv run python book.py --date <some future date YYYY-MM-DD> --list

# 6.3 Send a test email (check the EMAIL_TO inbox/spam to confirm receipt)
uv run python notify.py

# 6.4 (optional) Verify the fast API path end-to-end: it ADDS one court then CLEARS it
#     (proves the bearer token, occurrence-id lookup, and POST /cart/add all work).
uv run python -m dev.verify_api <some future date within ~6 days, YYYY-MM-DD>
```
If these are fine, you're ready to go live.

---

## Step 7 · Configure the scheduled task (cron)

### 7.1 Get uv's absolute path
```bash
which uv          # e.g. /opt/homebrew/bin/uv or ~/.local/bin/uv, call it <UV_PATH>
```

### 7.2 Edit the crontab
```bash
crontab -e
```
Add this line (**replace `<PROJECT_DIR>` and `<UV_PATH>` with the actual values from steps 2/7.1**):
```cron
58 21 * * * cd <PROJECT_DIR> && <UV_PATH> run python weekly_grab.py >> <PROJECT_DIR>/grab.log 2>&1
```
Meaning: **starts at 21:58 every day** (`* * *` = every day; `58 21` = 21:58). **Which days it actually grabs is decided by `.env`'s `RUN_DAYS`** — on non-run days the script exits on its own within 1 second (without opening the browser). This way you only change `.env` to switch days, never cron. The script waits until exactly 22:00 to start grabbing; the 21:58 start leaves time to log in. Logs go to `grab.log`.
> Option B timezone: change `58 21` to the corresponding local time, and append `--release-time <local HH:MM equal to UK 10pm>` after `weekly_grab.py` in the command.

### 7.3 (macOS) Make the machine wake automatically on time
```bash
sudo pmset repeat wakeorpoweron MTWRFSU 21:55:00   # wake at 21:55 every day (before cron; the script exits on its own on non-run days)
pmset -g sched                                     # confirm it's set
```
> Also: **plug in power, stay online, and don't let it fully sleep/shut down**. A closed lid may still sleep, so it's best to keep it on power and set "never sleep" in Energy settings, or keep it always on with external power.

### 7.4 (macOS) Give cron disk access (if the log reports permission/file-not-found)
System Settings → Privacy & Security → Full Disk Access → "+" to add `/usr/sbin/cron` (press `Cmd+Shift+G` and enter that path).

---

## Step 8 · Verify cron really runs (important)

The cron environment differs from your terminal, so first verify with a **temporary every-minute task** (it won't grab a real court; email is up to you):
```bash
crontab -e
# Temporarily add a line (runs every minute, against a known date, no waiting for release, no email, target 1):
* * * * * cd <PROJECT_DIR> && <UV_PATH> run python weekly_grab.py --no-wait --no-email --target-date <some future weekday> --target-count 1 >> <PROJECT_DIR>/grab.log 2>&1
```
After 1–2 minutes:
```bash
tail -n 30 <PROJECT_DIR>/grab.log    # you should see output like "Today... target date..."
```
**Seeing output means cron works.** Then `crontab -e` to **delete this temporary task**, and clean up any holds it may have created:
```bash
uv run python book.py --clear-basket
rm -f bookings.db        # clear the test records to start formally from clean
```

---

## Step 9 · Daily use

| What you want | How |
|----------|--------|
| Change how many to grab | edit `.env`'s `TARGET_COUNT` and save (takes effect next time, no restart/cron change) |
| View run logs | `tail -f <PROJECT_DIR>/grab.log` |
| View grab history | `uv run python -c "import db,json;[print(r['run_date'],r['run_weekday'],r['target_date'],r['status'],r['added_count']) for r in db.history()]"` |
| Pause for a while | `crontab -e` and prefix that line with `#` to comment it out; to resume, remove the `#` |
| Run once manually on demand | `cd <PROJECT_DIR> && uv run python weekly_grab.py` (runs the real logic, waits for release) |
| Empty the basket | `uv run python book.py --clear-basket` |
| **Pay after a grab** | receive the email → open https://bookings.better.org.uk/basket/checkout → pay yourself |

---

## Step 10 · Troubleshooting

| Symptom | Cause / fix |
|------|-------------|
| Email `SSL: CERTIFICATE_VERIFY_FAILED` | already handled with `certifi`; if it still errors, run `uv sync` to confirm certifi is installed |
| Login fails | check the `.env` account/password; delete `.browser-profile/` and log in again; look at `shots/login-*.png` |
| Always "can't find a space" | (1) wrong timezone/release time (step 5) (2) that slot really was full (3) increase `--max-minutes` |
| cron didn't run | machine asleep/off/offline; wrong timezone; `<UV_PATH>`/`<PROJECT_DIR>` typo; macOS disk access (step 7.4) |
| DB says "the week is done" but actually you didn't pay and it expired | `rm -f bookings.db` to reset (or delete just that week), and it will re-grab next time |
| Want to see what it's actually clicking | add `--headed` to any command to observe with a headed browser (e.g. `weekly_grab.py --headed --no-wait --target-date <day> --target-count 1`) |

---

## Security & privacy
- The script **never** auto-pays, never ticks the terms, never enters payment info. Payment is done only by you, manually.
- `.env` (account password, email password), `bookings.db`, and `.browser-profile/` (login session) **will not be uploaded to GitHub** (already in `.gitignore`). A new machine needs to recreate `.env` and log in for the first time.
- Development/diagnostic scripts are all in `dev/` (`inspect_*` / `verify_*` / `healthcheck`; plus `sniff_api` / `sniff_cart` that reverse-engineered the backend API, `verify_api` to test the fast path with a real add+clear, and `time_poll` to measure poll latency); not needed for deployment. Run them as modules when needed, e.g. `uv run python -m dev.verify_confirmed`, `uv run python -m dev.verify_api 2026-07-10`.

---

## Appendix: Linux server differences (if not macOS)

- Step 3 browser system dependencies: `uv run playwright install-deps` (or `npx playwright install-deps`), then `uv run playwright install chromium`.
- Step 5 timezone: `sudo timedatectl set-timezone Europe/London`.
- Step 7.3 wake: servers are always on, so pmset is **not needed**.
- Step 7.4 disk access: Linux has no such restriction.
- cron usage is the same; you can also use a `systemd timer`.
- With no display it's headless by default (which is the default), so that's fine.
