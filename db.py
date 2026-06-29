"""SQLite —— 抢场状态与历史。

设计要点（按用户最终要求）：
- 判断"本周是否已搞定"以**数据库**为准（不看账户）：脚本一旦成功把 4 个加进购物车，
  就把该周标记 secured=1；后面的天读 DB 看到 secured 就跳过、不再抢。
- `weeks` 表：每周一行（决策依据）。`runs` 表：每次运行一行（流水/排查）。
"""
import datetime as dt
import json
import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bookings.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS weeks (
    week_key          TEXT PRIMARY KEY,  -- 目标日所在 ISO 周，如 '2026-W25'
    secured           INTEGER NOT NULL,  -- 1=本周已搞定一整天的4个；0=未搞定
    secured_date      TEXT,              -- 锁定哪天 YYYY-MM-DD
    secured_slots_json TEXT,             -- 锁定的4个时段 [{start,end,court}]
    status            TEXT NOT NULL,     -- secured / given_up
    updated_at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    week_key         TEXT NOT NULL,
    target_date      TEXT NOT NULL,   -- 目标日 YYYY-MM-DD（运行日+7）
    run_date         TEXT NOT NULL,   -- 运行日 YYYY-MM-DD
    run_weekday      TEXT NOT NULL,   -- Mon..Sun
    added_count      INTEGER NOT NULL,-- 本次加进购物车的块数（成功=4；失败已清空记原始抢到数）
    added_slots_json TEXT NOT NULL,   -- 本次涉及的时段 [{start,end,court}]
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
    """目标日所在 ISO 周的标识，如 '2026-W25'。周三/四/五的 +7 都落在同一周 → 同一 key。"""
    iso = target_date.isocalendar()  # (ISO year, ISO week, ISO weekday)
    return f"{iso[0]}-W{iso[1]:02d}"


# ---- 决策依据：weeks 表 ----

def get_week(week_key: str, db_path: str = DB_PATH) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM weeks WHERE week_key=?", (week_key,)).fetchone()
        return dict(row) if row else None


def is_week_secured(week_key: str, db_path: str = DB_PATH) -> bool:
    """本周是否已搞定（已成功锁定一整天的 4 个）。决策只看这个。"""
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
    """周五仍没搞定 → 本周放弃（不覆盖已 secured 的周）。"""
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


# ---- 流水：runs 表 ----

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
