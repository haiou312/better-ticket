"""SQLite -- grab state and history.

Design points (per the user's final requirements):
- Whether "the week is already done" is decided by the **database** (not the account): once the
  script successfully adds 4 to the basket, it marks that week secured=1; later days read the DB
  and skip if they see secured, no more grabbing.
- The `weeks` table: one row per week (the decision basis). The `runs` table: one row per run (log/troubleshooting).
"""
import datetime as dt
import json
import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bookings.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS weeks (
    week_key          TEXT PRIMARY KEY,  -- the ISO week the target date falls in, e.g. '2026-W25'
    secured           INTEGER NOT NULL,  -- 1=this week's full set of 4 for a single day is done; 0=not done
    secured_date      TEXT,              -- which day was locked in, YYYY-MM-DD
    secured_slots_json TEXT,             -- the 4 locked-in slots [{start,end,court}]
    status            TEXT NOT NULL,     -- secured / given_up
    updated_at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    week_key         TEXT NOT NULL,
    target_date      TEXT NOT NULL,   -- target date YYYY-MM-DD (run day + 7)
    run_date         TEXT NOT NULL,   -- run date YYYY-MM-DD
    run_weekday      TEXT NOT NULL,   -- Mon..Sun
    added_count      INTEGER NOT NULL,-- courts added to the basket this time (success=4; on failure, cleared but records the original grabbed count)
    added_slots_json TEXT NOT NULL,   -- the slots involved this time [{start,end,court}]
    status           TEXT NOT NULL,   -- secured / partial / given_up / skipped / error
    created_at       TEXT NOT NULL
);
"""


def connect(db_path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def week_key_of(target_date: dt.date) -> str:
    """The identifier of the ISO week the target date falls in, e.g. '2026-W25'. Wed/Thu/Fri +7 all
    land in the same week -> the same key."""
    iso = target_date.isocalendar()  # (ISO year, ISO week, ISO weekday)
    return f"{iso[0]}-W{iso[1]:02d}"


# ---- decision basis: weeks table ----

def get_week(week_key: str, db_path: str = DB_PATH) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM weeks WHERE week_key=?", (week_key,)).fetchone()
        return dict(row) if row else None


def is_week_secured(week_key: str, db_path: str = DB_PATH) -> bool:
    """Whether the week is already done (a full set of 4 for one day has been successfully locked in). The decision looks only at this."""
    wk = get_week(week_key, db_path)
    return bool(wk and wk["secured"] == 1)


def mark_week_secured(week_key, secured_date, slots, db_path: str = DB_PATH) -> None:
    now = dt.datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO weeks (week_key, secured, secured_date, secured_slots_json, status, updated_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(week_key) DO UPDATE SET
                 secured=excluded.secured, secured_date=excluded.secured_date,
                 secured_slots_json=excluded.secured_slots_json, status=excluded.status,
                 updated_at=excluded.updated_at""",
            (week_key, 1, secured_date, json.dumps(slots, ensure_ascii=False),
             "secured", now),
        )


def mark_week_given_up(week_key, db_path: str = DB_PATH) -> None:
    """Still not done by Friday -> give up for the week (does not overwrite an already-secured week)."""
    now = dt.datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        existing = conn.execute("SELECT secured FROM weeks WHERE week_key=?",
                                (week_key,)).fetchone()
        if existing and existing["secured"] == 1:
            return
        conn.execute(
            """INSERT INTO weeks (week_key, secured, secured_date, secured_slots_json, status, updated_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(week_key) DO UPDATE SET
                 secured=excluded.secured, status=excluded.status, updated_at=excluded.updated_at""",
            (week_key, 0, None, None, "given_up", now),
        )


# ---- log: runs table ----

def record_run(week_key, target_date, run_date, run_weekday,
               added_count, added_slots, status, db_path: str = DB_PATH) -> int:
    now = dt.datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO runs (week_key, target_date, run_date, run_weekday,
                                 added_count, added_slots_json, status, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (week_key, target_date, run_date, run_weekday, added_count,
             json.dumps(added_slots, ensure_ascii=False), status, now),
        )
        return cur.lastrowid


def history(week_key=None, db_path: str = DB_PATH) -> list:
    with connect(db_path) as conn:
        if week_key:
            rows = conn.execute("SELECT * FROM runs WHERE week_key=? ORDER BY id DESC",
                                (week_key,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM runs ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]


if __name__ == "__main__":
    import tempfile
    tmp = os.path.join(tempfile.gettempdir(), "bt_db_test.db")
    if os.path.exists(tmp):
        os.remove(tmp)
    wk = week_key_of(dt.date(2026, 6, 24))
    print("week_key(2026-06-24) =", wk)
    print("secured? ", is_week_secured(wk, db_path=tmp))
    record_run(wk, "2026-06-24", "2026-06-17", "Wed", 3,
               [{"start": "18:00", "end": "18:40", "court": "?"}], "partial", db_path=tmp)
    print("after partial, secured? ", is_week_secured(wk, db_path=tmp))
    mark_week_secured(wk, "2026-06-24",
                      [{"start": "18:00", "end": "18:40", "court": "Court 1"}], db_path=tmp)
    print("after mark_secured, secured? ", is_week_secured(wk, db_path=tmp))
    print("week row:", get_week(wk, db_path=tmp))
    print("runs:", history(db_path=tmp))
    os.remove(tmp)
    print("db.py OK")
