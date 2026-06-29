#!/usr/bin/env python3
"""
每周自动抢 Better 羽毛球场（cron 版，最终模型）。

模型：一周锁定"某一天的 4 个时段"（单账号每段 1 块）。优先下周三，凑不齐就顺延到
下周四、下周五，三天都不行则本周放弃。每周循环。

- cron 每天 ~10:00 跑同一脚本；由 .env 的 RUN_DAYS（默认 Wed,Thu,Fri）决定"今天是否真正抢"。
  目标日 = 运行日 + 7（这周三→下周三…，各运行日抢各自的下周对应日，优先最早那天）。
- **本周是否已搞定看数据库**（不看账户）：脚本一旦成功把目标数量加进购物车，就把该周
  标记 secured；后面的运行日读 DB 看到 secured 就跳过、不再抢。RUN_DAYS 最靠后那天没抢满 → 本周放弃。
- **全有或全无**：只有凑满 4 个才算成功；当天凑不齐就清掉零散场、交给下一天。
- 抢到的加入购物车 + 发邮件提醒付款，**绝不自动付款**。

⚠️ 因为以 DB 判断"已搞定"：抢到后请在购物车过期前尽快付款，否则本周不会再补抢。

用法（cron）:
    cd /Users/peterwang/Desktop/better-ticket && uv run python weekly_grab.py >> grab.log 2>&1
调试:
    uv run python weekly_grab.py --headed --no-wait --target-date 2026-06-24 --max-minutes 1
"""
import argparse
import datetime as dt
import json
import os
import re
import time

from dotenv import load_dotenv
from playwright.sync_api import Error as PWError, sync_playwright

import book
import db
import notify

DEFAULT_WINDOWS = ["18:00-18:40", "18:40-19:20", "19:20-20:00", "20:00-20:40"]
DEFAULT_FALLBACK = ["17:20-18:00"]
WD_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_WD_IDX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DEFAULT_RUN_DAYS = {2, 3, 4}  # 周三/四/五


def _env_run_days() -> set:
    """从 .env 读 RUN_DAYS（哪几天跑），解析成 {0..6}（Mon=0..Sun=6）。
    支持名字：RUN_DAYS=Wed,Thu,Fri 或 Mon,Wed,Fri。空/非法则用默认（周三四五）。
    改 .env 下次运行即生效，无需改代码或 cron。"""
    load_dotenv()
    raw = (os.getenv("RUN_DAYS") or "").strip()
    if not raw:
        return set(DEFAULT_RUN_DAYS)
    out = set()
    for tok in re.split(r"[,\s]+", raw):
        t = tok.strip().lower()[:3]
        if t in _WD_IDX:
            out.add(_WD_IDX[t])
    return out or set(DEFAULT_RUN_DAYS)


def _fmt_days(days) -> str:
    return ",".join(WD_NAMES[d] for d in sorted(days))


def compute_target_date(today: dt.date, override: str = None) -> dt.date:
    """目标 = 运行日 + 7（下周同一天）。这周三→下周三、周四→下周四、周五→下周五。"""
    if override:
        return dt.date.fromisoformat(override)
    return today + dt.timedelta(days=7)


def _env_target_count(default: int = 4) -> int:
    """从 .env 读 TARGET_COUNT（要抢几场）。改了 .env 下次运行即生效，无需重启。"""
    load_dotenv()
    try:
        return int(os.getenv("TARGET_COUNT", str(default)))
    except (TypeError, ValueError):
        return default


def parse_args():
    default_tc = _env_target_count()
    ap = argparse.ArgumentParser(description="每周自动抢 Better 羽毛球场（cron 版）")
    ap.add_argument("--venue", default="finsbury-leisure-centre")
    ap.add_argument("--activity", default="badminton-40min")
    ap.add_argument("--target-count", type=int, default=default_tc,
                    help=f"一天要凑满几块（默认读 .env 的 TARGET_COUNT，当前={default_tc}）")
    ap.add_argument("--windows", nargs="+", default=DEFAULT_WINDOWS,
                    help="优先时段（按优先级）")
    ap.add_argument("--fallback", nargs="*", default=DEFAULT_FALLBACK,
                    help="兜底时段（优先时段不够时用）")
    ap.add_argument("--release-time", default="10:00", help="放票时刻 HH:MM；到点才抢")
    ap.add_argument("--interval", type=float, default=0.6, help="刷新间隔(秒)")
    ap.add_argument("--max-minutes", type=float, default=10, help="单次最长尝试(分钟)")
    ap.add_argument("--headed", action="store_true", help="有头（默认无头，cron 友好）")
    ap.add_argument("--no-wait", action="store_true", help="不等放票，立即抢（调试）")
    ap.add_argument("--no-email", action="store_true", help="不发邮件")
    ap.add_argument("--target-date", default=None, help="覆盖目标日期 YYYY-MM-DD（调试）")
    ap.add_argument("--force", action="store_true", help="今天非周三/四/五也运行")
    return ap.parse_args()


def main():
    args = parse_args()
    today = dt.date.today()
    run_days = _env_run_days()
    target = compute_target_date(today, args.target_date)
    target_iso = target.isoformat()
    run_wd = WD_NAMES[today.weekday()]
    wk = db.week_key_of(target)
    # 本周最后一次机会 = RUN_DAYS 里最靠后的那天；那天没抢满就放弃本周
    is_last = today.weekday() == max(run_days)

    book.log(f"今天 {today} ({run_wd}) | 运行日 RUN_DAYS={_fmt_days(run_days)} | "
             f"目标日 = {target_iso} ({WD_NAMES[target.weekday()]}) | 周 {wk}")
    if today.weekday() not in run_days and not args.target_date and not args.force:
        book.log(f"⚠️ 今天({run_wd}) 不在 RUN_DAYS={_fmt_days(run_days)} 内；"
                 f"要强制请加 --force。退出。")
        return

    # ① DB 决策：本周是否已搞定（不看账户）
    if db.is_week_secured(wk):
        row = db.get_week(wk) or {}
        n = len(json.loads(row.get("secured_slots_json") or "[]"))
        book.log(f"✅ 本周({wk})已搞定：已在 {row.get('secured_date')} 锁定 "
                 f"{n} 个 → 跳过，不抢。")
        db.record_run(wk, target_iso, today.isoformat(), run_wd, 0, [], "skipped")
        return

    candidates = []
    for t in list(args.windows) + list(args.fallback):
        f = book.norm_frag(t)
        if f not in candidates:
            candidates.append(f)
    book.log(f"候选时段(优先级): {[book.pretty(f) for f in candidates]} | "
             f"需凑满 {args.target_count} 个（全有或全无）")

    url = book.BYTIME_URL.format(venue=args.venue, activity=args.activity, date=target_iso)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            book.USER_DATA_DIR,
            headless=not args.headed,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        added = []
        status = "error"
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=40000)
            book.dismiss_cookies(page)
            page.wait_for_timeout(1200)
            user, pw = book.get_credentials()
            book.login(page, user, pw)

            # ② 等放票时刻
            if not args.no_wait:
                book.wait_until(args.release_time)

            # ③ 全有或全无抢取
            added = grab_day(page, url, candidates, args.target_count, args)
            got = len(added)
            status = decide_outcome(got, args.target_count, is_last)

            if status == "secured":
                # 成功：补 court 明细 → 写 DB secured → 发成功邮件
                try:
                    added = merge_court_info(added, book.read_basket(page))
                except PWError:
                    pass
                db.mark_week_secured(wk, target_iso, added)
                book.log(f"🎉 成功！{target_iso} 锁定 {got} 个："
                         f"{[a['start'] for a in added]}")
                if not args.no_email:
                    notify.send_email(*email_success(target, run_wd, added, args.target_count))
            else:
                # 没凑满：清掉零散场（全有或全无）
                if got > 0:
                    book.log(f"只抢到 {got}/{args.target_count} 个 → 清掉零散场。")
                    try:
                        book.clear_basket(page)
                    except PWError:
                        pass
                if status == "given_up":
                    db.mark_week_given_up(wk)
                    book.log("❌ 本周最后一天仍未凑齐 → 本周放弃，不再抢。")
                    if not args.no_email:
                        notify.send_email(*email_giveup(target, got, args.target_count))
                else:  # partial
                    book.log(f"⏭ 今天({run_wd})没凑齐（{got}/{args.target_count}）→ "
                             f"交给下一个运行日。")
                    if not args.no_email:
                        notify.send_email(*email_partial(target, run_wd, got, args.target_count))

            db.record_run(wk, target_iso, today.isoformat(), run_wd, got, added, status)

            if args.headed:
                book.hold_open(page)
        except SystemExit:
            raise
        except Exception as e:
            book.log(f"❌ 运行异常: {e}")
            book.shot(page, "weekly-error")
            try:
                db.record_run(wk, target_iso, today.isoformat(), run_wd,
                              len(added), added, "error")
            except Exception:
                pass
            if not args.no_email:
                notify.send_email(f"[Better] {target.strftime('%m/%d')} 抢场出错",
                                  f"运行出错：{e}\n请手动检查。")
        finally:
            ctx.close()


def grab_day(page, url, candidates, target_count, args) -> list:
    """全有或全无地抢目标日的 target_count 个不同时段（每段一块场）。

    返回成功加入购物车的时段列表 [{start,end,court}]；len==target_count 才算成功。
    在 max_minutes 内反复刷新；按优先级抢，凑满即停。
    """
    added = []
    deadline = time.time() + args.max_minutes * 60
    attempt = 0
    while len(added) < target_count and time.time() < deadline:
        attempt += 1
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_selector("a[href*='/slot/']", timeout=4000)
            except PWError:
                pass
        except PWError as e:
            book.log(f"尝试#{attempt} 加载失败: {e}")
            time.sleep(args.interval)
            continue

        cards = {c["time"]: c for c in book.read_cards(page)}
        got_starts = {a["start"] for a in added}
        to_try = select_to_grab(cards, candidates, got_starts, target_count - len(added))
        book.log(f"尝试#{attempt} 已抢 {len(added)}/{target_count}；"
                 f"本轮可订: {[book.pretty(f) for f in to_try] or '无'}")

        progressed = False
        for frag in to_try:  # 已按优先级、已过滤、已截断到还差的数量
            if len(added) >= target_count:
                break
            if book.add_one_court(page, frag):
                added.append({"start": frag.split("-")[0], "end": frag.split("-")[1],
                              "court": ""})
                progressed = True

        if len(added) >= target_count:
            break
        if not progressed:
            time.sleep(args.interval)  # 本轮没进展，稍等再刷（10:00 名额可能陆续放出）
    return added


def select_to_grab(cards: dict, candidates: list, got_starts: set, need: int) -> list:
    """纯函数（可单测）：按优先级返回这一轮值得尝试加购的时段（最多 need 个）。
    跳过：开始时间已拿到的、满员/0位/无锚点的。
    cards = {frag: {spaces, fully, href, ...}}。"""
    out = []
    for frag in candidates:
        if len(out) >= max(0, need):
            break
        if frag.split("-")[0] in got_starts:
            continue
        c = cards.get(frag)
        if c and not c.get("fully") and c.get("spaces", 0) > 0 and c.get("href"):
            out.append(frag)
    return out


def decide_outcome(got: int, target_count: int, is_last: bool) -> str:
    """纯函数（可单测）：根据抢到数 / 目标 / 是否本周最后一天，决定本次结局。
    secured = 抢满；given_up = 没满且最后一天；partial = 没满但还有后续运行日。"""
    if got >= target_count:
        return "secured"
    if is_last:
        return "given_up"
    return "partial"


def merge_court_info(added, basket) -> list:
    """纯函数（可单测）：按开始时间把购物车里的场地号合并进 added。"""
    by_start = {it["start"]: it for it in basket}
    for a in added:
        if a["start"] in by_start:
            a["court"] = by_start[a["start"]].get("court", "")
    return added


# ---------------------------------------------------------------- 邮件文案

def _slot_lines(added):
    return "\n".join(f"   ✓ {a['start']} - {a['end']}  {a.get('court','')}"
                     for a in sorted(added, key=lambda x: x["start"]))


def email_success(target, run_wd, added, target_count):
    d = target.strftime("%Y-%m-%d (%a)")
    subj = f"[Better] ✅ {target.strftime('%m/%d')} 抢到 {len(added)} 个场，请尽快付款"
    body = (f"本周搞定！已锁定 {d} 的 {len(added)} 个时段（{run_wd} 抢到）：\n"
            f"{_slot_lines(added)}\n\n"
            f"⚠️ 购物车占位会过期，请尽快登录付款（脚本不会自动付款）：\n"
            f"   {book.CHECKOUT_URL}\n\n"
            f"付款后本周完成；周四/周五不会再抢。")
    return subj, body


def email_partial(target, run_wd, got, target_count):
    d = target.strftime("%Y-%m-%d (%a)")
    subj = f"[Better] ⏭ {target.strftime('%m/%d')} 没凑齐 {target_count} 个，已顺延"
    body = (f"{run_wd} 抢 {d}：只抢到 {got}/{target_count} 个，未达标。\n"
            f"已按'全有或全无'清掉零散场。下一个运行日（RUN_DAYS 里的下一天）会继续"
            f"尝试它对应的下周日期。\n无需操作。")
    return subj, body


def email_giveup(target, got, target_count):
    subj = f"[Better] ❌ 本周没抢到（所有运行日都没凑齐 {target_count} 个）"
    body = (f"本周 RUN_DAYS 里的运行日都没能凑齐 {target_count} 个同一天的场，已放弃本周。\n"
            f"最后一次最多抢到 {got} 个，已清空。下周会重新开始。")
    return subj, body


if __name__ == "__main__":
    main()
