#!/usr/bin/env python3
"""Direct Better/GLL backend API access -- the fast path for grabbing.

The by-time page is a React SPA backed by a REST API at better-admin.org.uk.
Driving that API directly is ~10x faster than reloading the page and clicking:
  - poll `/v2/times` (~0.1-0.2s, one call returns every time slot's spaces) instead
    of a ~2s full page reload -- this is what lets us catch slots that appear and
    vanish within a two-second refresh window (the reason cron grabbed 0/4 before);
  - POST `/cart/add` instead of the click -> wait-enabled -> click UI dance.

Endpoints reverse-engineered via dev/sniff_api.py + dev/sniff_cart.py; full spec in
the `better-api-endpoints` memory. All calls go through Playwright's `page.request`
(APIRequestContext), which shares the browser context's cookies; we additionally
attach the `Authorization: Bearer` header the SPA uses (captured passively off the
page's own requests -- works even when we reuse a logged-in session and skip login).

Auth facts:
  - bearer token: intercepted from any better-admin request's Authorization header
  - membership_user_id: GET /api/auth/user -> data.membership_user.id

Safety: this module only reads availability and ADDS to the basket. It never pays,
never checks out. Payment stays manual, same red line as the rest of the project.
"""
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
from playwright.sync_api import Error as PWError

ADMIN = "https://better-admin.org.uk/api"
# Fallback browser UA if we can't read the real one off the page. The activities endpoints
# 403 a non-browser User-Agent (WAF filter), so httpx MUST send a browser-like UA. Cookies are
# NOT needed -- bearer + Origin/Referer + a browser UA is sufficient (verified 2026-07-02).
DEFAULT_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
# The SPA origin. The activities endpoints (/v2/times, /v2/slots, /cart/*) 404 unless the
# request carries these -- they gate on request origin, not just the bearer. (/auth/user
# does not, which is why account lookup worked before we added them.) page.request does NOT
# send Origin/Referer automatically the way an in-page fetch does, so we set them explicitly.
SPA_ORIGIN = "https://bookings.better.org.uk"


def _norm(t: str) -> str:
    return t.replace(" ", "")


# ---------------------------------------------------------------- pure parsers (unit-testable)

def parse_times(payload: dict) -> list:
    """`/v2/times` body -> [{start,end,frag,composite_key,spaces,bookable}, ...]. Pure."""
    out = []
    for row in (payload or {}).get("data", []):
        start = row.get("starts_at", {}).get("format_24_hour", "")
        end = row.get("ends_at", {}).get("format_24_hour", "")
        spaces = row.get("spaces", 0) or 0
        status = (row.get("action_to_show") or {}).get("status", "")
        out.append({
            "start": start, "end": end, "frag": f"{start}-{end}",
            "composite_key": row.get("composite_key"),
            "spaces": spaces,
            "bookable": spaces > 0 and status == "BOOK",
        })
    return out


def parse_slots(payload: dict) -> list:
    """`/v2/slots` body -> [{id,pricing_option_id,court,court_id,bookable,restriction_ids}, ...]. Pure.

    One entry PER COURT. `id` is the occurrenceId the cart wants; a court is grabbable
    when action_to_show.status == 'BOOK' (spaces == 1).
    """
    out = []
    for s in (payload or {}).get("data", []):
        loc = s.get("location") or {}
        status = (s.get("action_to_show") or {}).get("status", "")
        out.append({
            "id": s.get("id"),
            "pricing_option_id": s.get("pricing_option_id"),
            "court": loc.get("name", ""),
            "court_id": loc.get("id"),
            "restriction_ids": s.get("restriction_ids") or [],
            "bookable": (s.get("spaces", 0) or 0) > 0 and status == "BOOK",
        })
    return out


# ---------------------------------------------------------------- session (wraps a Playwright page)

class Session:
    """Fast API access bound to a logged-in Playwright page.

    Usage:
        sess = api.Session(page, venue, activity)   # installs the token interceptor
        ... login / navigate so the SPA fires an authed call ...
        sess.ready()                                 # captures bearer + membership_user_id
        times = sess.times(date)                     # poll availability (fast)
        courts = sess.slots(date, start, end, ck)    # per-court occurrence ids
        sess.add(court)                              # POST /cart/add
    """

    def __init__(self, page, venue: str, activity: str):
        self.page = page
        self.venue = venue
        self.activity = activity
        self.token = None
        self.membership_user_id = None
        self.user_id = None
        self.user_agent = None
        self._http = None  # httpx client for the parallel/batch hot path (built in ready())
        page.on("request", self._intercept_token)

    def _intercept_token(self, req) -> None:
        if self.token or "better-admin.org.uk" not in req.url:
            return
        try:
            h = req.all_headers()
        except PWError:
            h = dict(req.headers)
        auth = h.get("authorization", "")
        if auth.lower().startswith("bearer "):
            self.token = auth.split(" ", 1)[1]

    def _headers(self) -> dict:
        h = {"Accept": "application/json",
             "Origin": SPA_ORIGIN, "Referer": SPA_ORIGIN + "/"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def ready(self, timeout_ms: int = 8000) -> bool:
        """Wait until the bearer is captured, then grab the browser UA + membership_user_id
        and build the httpx client for the hot path. Returns readiness."""
        deadline = dt.datetime.now() + dt.timedelta(milliseconds=timeout_ms)
        while self.token is None and dt.datetime.now() < deadline:
            self.page.wait_for_timeout(150)
        if self.token is None:
            return False
        if self.user_agent is None:
            try:
                self.user_agent = self.page.evaluate("() => navigator.userAgent")
            except PWError:
                self.user_agent = DEFAULT_UA
        if self.membership_user_id is None:
            self._load_account()
        self._ensure_http()
        return self.membership_user_id is not None

    def _ensure_http(self):
        """Lazily build a pooled httpx client carrying bearer + Origin/Referer + browser UA
        (the combo the WAF accepts; no cookies needed). Shared across threads (httpx is
        thread-safe), so parallel /v2/slots reads reuse one connection pool."""
        if self._http is None and self.token:
            self._http = httpx.Client(
                timeout=15,
                headers={"Authorization": f"Bearer {self.token}",
                         "Origin": SPA_ORIGIN, "Referer": SPA_ORIGIN + "/",
                         "Accept": "application/json",
                         "User-Agent": self.user_agent or DEFAULT_UA})
        return self._http

    def close(self):
        if self._http is not None:
            self._http.close()
            self._http = None

    def _load_account(self) -> None:
        try:
            resp = self.page.request.get(f"{ADMIN}/auth/user", headers=self._headers(), timeout=15000)
            if resp.ok:
                data = (resp.json() or {}).get("data", {})
                self.user_id = data.get("id")
                mu = data.get("membership_user") or {}
                self.membership_user_id = mu.get("id")
        except (PWError, ValueError):
            pass

    def times(self, date: str) -> list:
        """Poll every time slot's availability for `date`. Fast (~0.1-0.2s). [] on failure."""
        url = (f"{ADMIN}/activities/venue/{self.venue}/activity/{self.activity}"
               f"/v2/times?date={date}")
        try:
            resp = self.page.request.get(url, headers=self._headers(), timeout=15000)
            if not resp.ok:
                return []
            return parse_times(resp.json())
        except (PWError, ValueError):
            return []

    def slots(self, date: str, start: str, end: str, composite_key: str) -> list:
        """Per-court occurrence ids for one time slot. [] on failure."""
        url = (f"{ADMIN}/activities/venue/{self.venue}/activity/{self.activity}"
               f"/v2/slots?date={date}&start_time={start}&end_time={end}"
               f"&composite_key={composite_key}")
        try:
            resp = self.page.request.get(url, headers=self._headers(), timeout=15000)
            if not resp.ok:
                return []
            return parse_slots(resp.json())
        except (PWError, ValueError):
            return []

    def add(self, court: dict) -> bool:
        """POST /cart/add for one court (a dict from parse_slots). True if HTTP ok.

        Caller should confirm with cart_item_count() -- the add is only "real" once the
        basket count actually goes up.
        """
        if not (self.token and self.membership_user_id and court.get("id")):
            return False
        body = {
            "items": [{
                "id": court["id"],
                "type": "purchasableOccurrence",
                "pricing_option_id": court.get("pricing_option_id"),
                "apply_benefit": True,
                "activity_restriction_ids": court.get("restriction_ids") or [],
            }],
            "membership_user_id": self.membership_user_id,
            "selected_user_id": None,
        }
        try:
            resp = self.page.request.post(
                f"{ADMIN}/activities/cart/add",
                headers={**self._headers(), "Content-Type": "application/json"},
                data=json.dumps(body), timeout=15000,
            )
            return bool(resp.ok)
        except PWError:
            return False

    def cart_item_count(self) -> int:
        """GET /cart -> data.item_count (0 on failure). Used to confirm an add really landed."""
        try:
            resp = self.page.request.get(f"{ADMIN}/activities/cart", headers=self._headers(), timeout=15000)
            if not resp.ok:
                return 0
            return int((resp.json() or {}).get("data", {}).get("item_count", 0))
        except (PWError, ValueError, TypeError):
            return 0

    def grab_one(self, date: str, time_row: dict):
        """Given a bookable time row (from times()), fetch its courts, add the first BOOK
        court, and confirm the basket grew. Returns the grabbed court dict, or None.
        """
        courts = self.slots(date, time_row["start"], time_row["end"], time_row["composite_key"])
        before = self.cart_item_count()
        for c in courts:
            if not c["bookable"]:
                continue
            if self.add(c) and self.cart_item_count() > before:
                return c
        return None

    # ---- batch/parallel hot path (httpx; ~1s to grab all 4) ----

    def slots_many(self, date: str, frags: list) -> dict:
        """Fetch /v2/slots for several time frags IN PARALLEL. Returns {frag: [court, ...]}.
        No composite_key needed. Reads don't conflict, so we fan them out over threads -> the
        whole read phase is ~one round-trip instead of N sequential ones. {} on failure/empty."""
        http = self._ensure_http()
        if not (http and frags):
            return {}

        def one(frag):
            s, e = frag.split("-")
            url = (f"{ADMIN}/activities/venue/{self.venue}/activity/{self.activity}"
                   f"/v2/slots?date={date}&start_time={s}&end_time={e}")  # no composite_key
            try:
                r = http.get(url)
                return frag, (parse_slots(r.json()) if r.is_success else [])
            except (httpx.HTTPError, ValueError):
                return frag, []

        with ThreadPoolExecutor(max_workers=min(8, len(frags))) as ex:
            return dict(ex.map(one, frags))

    def add_batch(self, courts: list):
        """Add several courts (different time slots) in ONE POST /cart/add. Returns
        (ok: bool, item_count: int). Batch is the ONLY safe way to add many at once --
        firing concurrent separate POSTs races the cart's optimistic lock (409 Conflict,
        dropped items). The POST response is the full cart, so item_count is the confirmation."""
        http = self._ensure_http()
        if not (http and self.membership_user_id and courts):
            return False, 0
        body = {
            "items": [{
                "id": c["id"],
                "type": "purchasableOccurrence",
                "pricing_option_id": c.get("pricing_option_id"),
                "apply_benefit": True,
                "activity_restriction_ids": c.get("restriction_ids") or [],
            } for c in courts],
            "membership_user_id": self.membership_user_id,
            "selected_user_id": None,
        }
        try:
            r = http.post(f"{ADMIN}/activities/cart/add",
                          headers={"Content-Type": "application/json"}, json=body)
            cnt = 0
            try:
                cnt = int((r.json() or {}).get("data", {}).get("item_count", 0))
            except (ValueError, TypeError, AttributeError):
                pass
            return r.is_success, cnt
        except httpx.HTTPError:
            return False, 0
