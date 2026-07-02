"""Pure logic unit tests (no browser/network/login).

Run:  uv run pytest
Covers: date computation, ISO week, RUN_DAYS/TARGET_COUNT parsing, slot formatting, SQLite decisions, email copy.
Not covered (depends on the real site, left to verify_*.py for manual/integration testing): login, grabbing, court selection, reading account bookings, add to basket.
"""
import datetime as dt

import pytest

import api
import book
import db
import weekly_grab as w


# ---------------- book: slot strings ----------------

def test_norm_frag():
    assert book.norm_frag("17:20 - 18:00") == "17:20-18:00"
    assert book.norm_frag("17:20-18:00") == "17:20-18:00"


def test_pretty_roundtrip():
    assert book.pretty("17:20-18:00") == "17:20 - 18:00"
    assert book.pretty(book.norm_frag("18:00 - 18:40")) == "18:00 - 18:40"


# ---------------- target date = run day + 7 ----------------

def test_target_is_run_day_plus_7():
    assert w.compute_target_date(dt.date(2026, 6, 17)) == dt.date(2026, 6, 24)  # Wed -> next Wed
    assert w.compute_target_date(dt.date(2026, 6, 18)) == dt.date(2026, 6, 25)  # Thu -> next Thu
    assert w.compute_target_date(dt.date(2026, 6, 19)) == dt.date(2026, 6, 26)  # Fri -> next Fri


def test_target_date_override():
    assert w.compute_target_date(dt.date(2026, 6, 17), "2026-07-01") == dt.date(2026, 7, 1)


# ---------------- ISO week: each run day of a week +7 lands in the same target week ----------------

def test_week_key_same_for_run_days_of_one_week():
    # this week's Mon/Wed/Fri (2026-06-15/17/19) +7 -> 06-22/24/26 -> same ISO week -> same key (the cascade relies on this)
    keys = {db.week_key_of(w.compute_target_date(dt.date(2026, 6, d))) for d in (15, 17, 19)}
    assert len(keys) == 1


def test_week_key_format():
    assert db.week_key_of(dt.date(2026, 6, 24)) == "2026-W26"


# ---------------- RUN_DAYS parsing ----------------

@pytest.fixture
def no_dotenv(monkeypatch):
    """Make _env_* not read the real .env, looking only at the env vars set by the test."""
    monkeypatch.setattr(w, "load_dotenv", lambda *a, **k: None)


@pytest.mark.parametrize("raw,expected", [
    ("Wed,Thu,Fri", {2, 3, 4}),
    ("Mon,Wed,Fri", {0, 2, 4}),
    ("mon fri", {0, 4}),
    ("Tue, Thu", {1, 3}),
    ("Wed", {2}),
    ("garbage", {2, 3, 4}),   # invalid -> default
    ("", {2, 3, 4}),          # empty -> default
])
def test_run_days_parse(no_dotenv, monkeypatch, raw, expected):
    monkeypatch.setenv("RUN_DAYS", raw)
    assert w._env_run_days() == expected


def test_run_days_default_when_unset(no_dotenv, monkeypatch):
    monkeypatch.delenv("RUN_DAYS", raising=False)
    assert w._env_run_days() == w.DEFAULT_RUN_DAYS


def test_is_last_is_max_run_day(no_dotenv, monkeypatch):
    monkeypatch.setenv("RUN_DAYS", "Mon,Wed,Fri")
    assert max(w._env_run_days()) == 4  # last day = Fri


def test_fmt_days_sorted_names():
    assert w._fmt_days({4, 2, 3}) == "Wed,Thu,Fri"


# ---------------- TARGET_COUNT parsing ----------------

def test_target_count_from_env(no_dotenv, monkeypatch):
    monkeypatch.setenv("TARGET_COUNT", "6")
    assert w._env_target_count() == 6


def test_target_count_default_on_bad(no_dotenv, monkeypatch):
    monkeypatch.setenv("TARGET_COUNT", "abc")
    assert w._env_target_count() == 4


# ---------------- SQLite decisions (temporary database) ----------------

def test_secured_flow(tmp_path):
    p = str(tmp_path / "t.db")
    wk = db.week_key_of(dt.date(2026, 6, 24))
    assert db.is_week_secured(wk, db_path=p) is False
    db.mark_week_secured(wk, "2026-06-24",
                         [{"start": "18:00", "end": "18:40", "court": "Court 1"}], db_path=p)
    assert db.is_week_secured(wk, db_path=p) is True
    row = db.get_week(wk, db_path=p)
    assert row["status"] == "secured"
    assert row["secured_date"] == "2026-06-24"


def test_given_up_does_not_overwrite_secured(tmp_path):
    p = str(tmp_path / "t.db")
    wk = "2026-W26"
    db.mark_week_secured(wk, "2026-06-24",
                         [{"start": "18:00", "end": "18:40", "court": "C1"}], db_path=p)
    db.mark_week_given_up(wk, db_path=p)          # should not overwrite an already-secured week
    assert db.is_week_secured(wk, db_path=p) is True


def test_given_up_when_not_secured(tmp_path):
    p = str(tmp_path / "t.db")
    wk = "2026-W27"
    db.mark_week_given_up(wk, db_path=p)
    assert db.is_week_secured(wk, db_path=p) is False
    assert db.get_week(wk, db_path=p)["status"] == "given_up"


def test_record_run_and_history(tmp_path):
    p = str(tmp_path / "t.db")
    wk = "2026-W26"
    db.record_run(wk, "2026-06-24", "2026-06-17", "Wed", 2,
                  [{"start": "18:00", "end": "18:40", "court": "C1"}], "partial", db_path=p)
    db.record_run(wk, "2026-06-24", "2026-06-18", "Thu", 4,
                  [{"start": "18:00", "end": "18:40", "court": "C1"}], "secured", db_path=p)
    rows = db.history(db_path=p)
    assert len(rows) == 2
    assert rows[0]["status"] == "secured"          # newest to oldest
    assert len(db.history(wk, db_path=p)) == 2


# ---------------- email copy ----------------

def test_email_success():
    added = [{"start": "18:00", "end": "18:40", "court": "Court 2"}]
    subj, body = w.email_success(dt.date(2026, 6, 24), "Wed", added, 4)
    assert "✅" in subj and "06/24" in subj
    assert "Court 2" in body
    assert book.CHECKOUT_URL in body               # contains the payment link


def test_email_partial():
    subj, body = w.email_partial(dt.date(2026, 6, 24), "Wed", 2, 4)
    assert "⏭" in subj
    assert "2/4" in body


def test_email_giveup():
    subj, body = w.email_giveup(dt.date(2026, 6, 24), 3, 4)
    assert "❌" in subj
    assert "given up" in body


# ---------------- confirmed-booking parsing (fragile regex, tested closely) ----------------

def test_parse_confirmed_bookings():
    text = (
        "Bookings\n"
        "04 Jun 2026\n17:20 - 18:00\nBadminton 40min\nBadminton 40min\n"
        "Court 5, Finsbury Leisure Centre\n£14.30\nView booking\n"
        "10 Jun 2026\n18:00 - 18:40\nBadminton 40min\n"
        "Court 1, Finsbury Leisure Centre\n£14.30\n"
    )
    assert book.parse_confirmed_bookings(text) == [
        {"date": "2026-06-04", "start": "17:20", "end": "18:00", "court": "Court 5"},
        {"date": "2026-06-10", "start": "18:00", "end": "18:40", "court": "Court 1"},
    ]


def test_parse_confirmed_bookings_empty():
    assert book.parse_confirmed_bookings("no bookings at all 14.30 abc") == []


# ---------------- basket parsing ----------------

def test_parse_basket():
    text = (
        "Shopping basket\n"
        "Badminton 40min\nDate: Wed 10 June 2026\nTime: 16:00 - 16:40 (40min)\n"
        "Location: Court 1\nPrice: £14.30\nQuantity: 1\n"
        "Badminton 40min\nDate: Wed 10 June 2026\nTime: 16:40 - 17:20 (40min)\n"
        "Location: Court 2\nPrice: £14.30\n"
    )
    assert book.parse_basket(text) == [
        {"start": "16:00", "end": "16:40", "court": "Court 1", "date": "Wed 10 June 2026"},
        {"start": "16:40", "end": "17:20", "court": "Court 2", "date": "Wed 10 June 2026"},
    ]


def test_parse_basket_empty():
    assert book.parse_basket("Your shopping basket is empty") == []


# ---------------- release-time parsing ----------------

def test_parse_start_at_future_today():
    now = dt.datetime(2026, 6, 9, 9, 0, 0)
    assert book.parse_start_at("10:00", now) == dt.datetime(2026, 6, 9, 10, 0, 0)


def test_parse_start_at_past_rolls_to_tomorrow():
    now = dt.datetime(2026, 6, 9, 11, 0, 0)
    assert book.parse_start_at("10:00", now) == dt.datetime(2026, 6, 10, 10, 0, 0)


def test_parse_start_at_seconds_and_iso():
    now = dt.datetime(2026, 6, 9, 9, 0, 0)
    assert book.parse_start_at("10:00:30", now) == dt.datetime(2026, 6, 9, 10, 0, 30)
    assert book.parse_start_at("2026-06-20T10:00:00", now) == dt.datetime(2026, 6, 20, 10, 0, 0)


def test_parse_start_at_bad_raises():
    with pytest.raises(ValueError):
        book.parse_start_at("nonsense", dt.datetime(2026, 6, 9, 9, 0, 0))


# ---------------- grab selection (priority + filtering + truncation) ----------------

CANDS = ["18:00-18:40", "18:40-19:20", "19:20-20:00", "20:00-20:40", "17:20-18:00"]


def _card(spaces, fully=False, href="x"):
    return {"spaces": spaces, "fully": fully, "href": href}


def test_select_to_grab_priority_and_filters():
    cards = {
        "18:00-18:40": _card(0),                 # 0 spaces -> skip
        "18:40-19:20": _card(2),                 # already grabbed -> skip
        "19:20-20:00": _card(1, fully=True),     # fully booked -> skip
        "20:00-20:40": _card(3),                 # ✓
        "17:20-18:00": _card(1),                 # ✓ (fallback)
    }
    assert w.select_to_grab(cards, CANDS, {"18:40"}, 2) == ["20:00-20:40", "17:20-18:00"]


def test_select_to_grab_caps_at_need():
    cards = {f: _card(2) for f in CANDS}
    assert w.select_to_grab(cards, CANDS, set(), 1) == ["18:00-18:40"]
    assert w.select_to_grab(cards, CANDS, set(), 0) == []


def test_select_to_grab_skips_no_href():
    cards = {"18:00-18:40": _card(2, href=None)}
    assert w.select_to_grab(cards, ["18:00-18:40"], set(), 4) == []


# ---------------- outcome decision ----------------

def test_decide_outcome():
    assert w.decide_outcome(4, 4, False) == "secured"
    assert w.decide_outcome(5, 4, True) == "secured"
    assert w.decide_outcome(2, 4, False) == "partial"
    assert w.decide_outcome(2, 4, True) == "given_up"
    assert w.decide_outcome(0, 4, True) == "given_up"


# ---------------- merging basket court numbers ----------------

def test_merge_court_info():
    added = [{"start": "18:00", "end": "18:40", "court": ""},
             {"start": "19:20", "end": "20:00", "court": ""}]
    basket = [{"start": "18:00", "court": "Court 2"},
              {"start": "19:20", "court": "Court 5"},
              {"start": "99:99", "court": "X"}]
    out = w.merge_court_info(added, basket)
    assert out[0]["court"] == "Court 2"
    assert out[1]["court"] == "Court 5"


# ---------------- api.py parsers (fixtures mirror the real backend responses) ----------------

def _times_row(start, end, ck, spaces, status):
    return {"starts_at": {"format_24_hour": start}, "ends_at": {"format_24_hour": end},
            "composite_key": ck, "spaces": spaces, "action_to_show": {"status": status}}


def test_parse_times():
    payload = {"data": [
        _times_row("09:20", "10:00", "e9d2f29d", 3, "BOOK"),
        _times_row("10:00", "10:40", "0f641f0f", 0, "FULL"),
        _times_row("10:40", "11:20", "74bc79db", 2, "WAITING_LIST"),  # spaces>0 but not BOOK
    ]}
    rows = api.parse_times(payload)
    assert rows[0] == {"start": "09:20", "end": "10:00", "frag": "09:20-10:00",
                       "composite_key": "e9d2f29d", "spaces": 3, "bookable": True}
    assert rows[1]["bookable"] is False           # 0 spaces
    assert rows[2]["bookable"] is False           # status not BOOK
    assert api.parse_times({}) == [] and api.parse_times(None) == []


def _slot(cid, court_id, court, status, spaces, poid=2834):
    return {"id": cid, "pricing_option_id": poid,
            "location": {"id": court_id, "name": court},
            "action_to_show": {"status": status}, "spaces": spaces, "restriction_ids": []}


def test_parse_slots():
    payload = {"data": [
        _slot("AQ1", "2587", "Court 1, Finsbury Leisure Centre", "FULL", 0),
        _slot("AQ3", "2589", "Court 3, Finsbury Leisure Centre", "BOOK", 1),
    ]}
    courts = api.parse_slots(payload)
    assert courts[0]["bookable"] is False and courts[0]["court_id"] == "2587"
    assert courts[1] == {"id": "AQ3", "pricing_option_id": 2834, "court": "Court 3, Finsbury Leisure Centre",
                         "court_id": "2589", "restriction_ids": [], "bookable": True}
    assert api.parse_slots({}) == []


# ---------------- api fast-path slot selection (priority + filter + truncate) ----------------

def _trow(bookable):
    return {"bookable": bookable, "spaces": 1 if bookable else 0, "composite_key": "k"}


def test_select_to_grab_api():
    rows = {
        "18:00-18:40": _trow(False),              # not bookable -> skip
        "18:40-19:20": _trow(True),               # already grabbed -> skip
        "19:20-20:00": _trow(True),               # ✓
        "20:00-20:40": _trow(True),               # ✓
        "17:20-18:00": _trow(True),               # ✓ (fallback)
    }
    assert w.select_to_grab_api(rows, CANDS, {"18:40"}, 2) == ["19:20-20:00", "20:00-20:40"]
    assert w.select_to_grab_api(rows, CANDS, set(), 0) == []
    assert w.select_to_grab_api({}, CANDS, set(), 4) == []   # nothing bookable


# ---------------- pre-release lead ----------------

def test_release_with_lead():
    assert w._release_with_lead("22:00", 3) == "21:59:57"
    assert w._release_with_lead("22:00:00", 3) == "21:59:57"
    assert w._release_with_lead("10:00", 0) == "10:00:00"
    assert w._release_with_lead("bogus", 3) == "bogus"   # unparseable -> unchanged
