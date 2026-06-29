#!/usr/bin/env python3
"""
抢 Better (GLL) 羽毛球场地 —— Playwright 自动化脚本。

流程：打开 by-time 页 → (登录) → 抢位循环：刷新页面，按优先级检测目标时段是否可订，
一旦可订就点击 Book → Add to basket → 停在购物车，付款由你手动完成。

判断"有没有位"的依据（已实测）：可订时段的卡片里有一个
    <a href=".../by-time/slot/<HH:MM-HH:MM>/<id>">Book</a>
满员时段没有这个 <a>，只有一个无 href 的 <button>Book</button>。

用法示例：
    # 把账号密码写进 .env（见 .env.example），或运行时交互输入
    uv run python book.py \
        --venue finsbury-leisure-centre \
        --activity badminton-40min \
        --date 2026-06-03 \
        --times "17:20-18:00" "18:00-18:40"

    # 抢位模式：到 09:00:00 整点开始猛刷（名额释放时刻）
    uv run python book.py --date 2026-06-10 --times "17:20-18:00" "18:00-18:40" \
        --start-at 09:00 --interval 0.4 --max-minutes 5

    # 只看当前可订情况，不登录、不下单
    uv run python book.py --date 2026-06-03 --list

    # 演练：登录 + 抢到也不真正加购（验证流程/选择器）
    uv run python book.py --date 2026-06-03 --times "17:20-18:00" --dry-run
"""
import argparse
import datetime as dt
import getpass
import os
import re
import sys
import time

from dotenv import load_dotenv
from playwright.sync_api import (
    Error as PWError,
    TimeoutError as PWTimeout,
    sync_playwright,
)

BYTIME_URL = "https://bookings.better.org.uk/location/{venue}/{activity}/{date}/by-time"
BASKET_URL = "https://bookings.better.org.uk/basket"
CHECKOUT_URL = "https://bookings.better.org.uk/basket/checkout"
BOOKINGS_URL = "https://myaccount.better.org.uk/bookings/upcoming"
USER_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".browser-profile")
SHOT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")


def log(msg: str) -> None:
    ts = dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    print(f"[{ts}] {msg}", flush=True)


def norm_frag(t: str) -> str:
    """'17:20 - 18:00' / '17:20-18:00' -> '17:20-18:00' (用于匹配 slot href)。"""
    return t.replace(" ", "")


def pretty(t: str) -> str:
    """'17:20-18:00' -> '17:20 - 18:00' (用于展示)。"""
    frag = norm_frag(t)
    return frag.replace("-", " - ", 1) if frag.count("-") >= 1 else frag


def shot(page, name: str) -> None:
    os.makedirs(SHOT_DIR, exist_ok=True)
    path = os.path.join(SHOT_DIR, f"{name}.png")
    try:
        page.screenshot(path=path)
        log(f"  📸 截图: {path}")
    except PWError as e:
        log(f"  (截图失败: {e})")


# ---------------------------------------------------------------- cookies / login

def dismiss_cookies(page) -> None:
    """OneTrust cookie 弹窗 —— 拒绝非必要 cookie（保留必要功能 cookie）。

    遮罩层 .onetrust-pc-dark-filter 会拦截点击，必须确保它消失；残留则用 JS 兜底移除。
    """
    try:
        btn = page.locator("#onetrust-reject-all-handler")
        try:
            btn.wait_for(state="visible", timeout=6000)
            btn.click(timeout=3000)
            log("已拒绝非必要 cookie")
        except PWTimeout:
            pass  # 可能没有 banner（已记住选择）
        # 等遮罩/横幅消失
        try:
            page.wait_for_selector(
                "#onetrust-banner-sdk, .onetrust-pc-dark-filter",
                state="hidden", timeout=4000,
            )
        except PWTimeout:
            pass
    except PWError:
        pass
    # 兜底：无论如何把 OneTrust 的遮罩/容器移除，避免拦截后续点击
    try:
        page.evaluate(
            "() => document.querySelectorAll("
            "'#onetrust-consent-sdk, .onetrust-pc-dark-filter, #onetrust-banner-sdk')"
            ".forEach(e => e.remove())"
        )
    except PWError:
        pass


def is_logged_in(page) -> bool:
    """登录后 basket 区不再提示 'Log in to add items'，且导航没有 'Log in' 按钮。"""
    try:
        if page.get_by_text("Log in to add items", exact=False).count() > 0:
            return False
        # 导航里的 Log in 按钮带 data-testid="login"；登录后消失
        return page.locator('[data-testid="login"]').count() == 0
    except PWError:
        return False


def login(page, username: str, password: str) -> None:
    if is_logged_in(page):
        log("已是登录状态（复用了浏览器会话），跳过登录")
        return
    log("打开登录弹窗 …")
    dismiss_cookies(page)  # 再保险一次，防止遮罩拦截
    login_btn = page.locator('[data-testid="login"]')
    if login_btn.count() == 0:
        login_btn = page.get_by_role("button", name=re.compile(r"^log\s*in$", re.I))
    login_btn.first.click()
    page.wait_for_selector("#username", state="visible", timeout=15000)
    page.fill("#username", username)
    page.fill("#password", password)
    log("提交登录 …")
    # 弹窗里的提交按钮是 type=submit
    page.locator('button[type="submit"]').filter(
        has_text=re.compile(r"log\s*in", re.I)
    ).first.click()
    # 登录成功 -> #username 从 DOM 消失
    try:
        page.wait_for_selector("#username", state="detached", timeout=20000)
    except PWTimeout:
        shot(page, "login-failed")
        raise SystemExit(
            "登录似乎失败（用户名/密码框仍在）。请检查账号密码，截图见 shots/login-failed.png"
        )
    page.wait_for_timeout(1000)
    if not is_logged_in(page):
        shot(page, "login-uncertain")
        log("⚠️ 登录状态不确定，请看 shots/login-uncertain.png；继续尝试。")
    else:
        log("✅ 登录成功")


# ---------------------------------------------------------------- 可订检测 / 下单

# 一次性读出每张卡片的时间 / 空位数 / 是否满员 / Book 锚点 href。
# 关键：空位数在 <span spaces="N"> 属性里。"Multiple" 多场地的卡片即使 0 位也保留锚点，
# 所以判断"有位"必须看 spaces>0，不能只看锚点是否存在。
_READ_CARDS_JS = r"""
() => {
  const cards = document.querySelectorAll('[class*="ClassCardComponent__Wrap"]');
  const out = [];
  cards.forEach(card => {
    const timeEl = card.querySelector('[class*="ClassCardComponent__ClassTime"]');
    const time = timeEl ? timeEl.textContent.trim() : '';
    const spacesEl = card.querySelector('span[spaces]');
    const spaces = spacesEl ? parseInt(spacesEl.getAttribute('spaces'), 10) : 0;
    const fully = !!card.querySelector('[class*="FullyBooked__"]');
    const a = card.querySelector('a[href*="/slot/"]');
    out.push({ time, spaces: isNaN(spaces) ? 0 : spaces, fully, href: a ? a.getAttribute('href') : null });
  });
  return out;
}
"""


def read_cards(page) -> list:
    """返回 [{time:'17:20-18:00', spaces:int, fully:bool, href:str|None}, ...]。"""
    rows = page.evaluate(_READ_CARDS_JS)
    for r in rows:
        r["time"] = norm_frag(r.get("time", ""))
    return rows


def bookable_map(page) -> dict:
    """{时段frag: 卡片信息}，仅含 spaces>0 且有锚点（真正可下单）的时段。"""
    out = {}
    for r in read_cards(page):
        if r["time"] and not r["fully"] and r["spaces"] > 0 and r["href"]:
            out[r["time"]] = r
    return out


def slot_anchor(page, frag: str):
    """返回该时段的 Book <a>（用于点击进入详情）。"""
    return page.locator(f'a[href*="/slot/{frag}/"]')


def available_times(page, frags) -> list:
    book = bookable_map(page)
    return [f for f in frags if f in book]


def add_to_basket(page, frag: str, dry_run: bool) -> bool:
    """点击该时段 Book → 在详情里点 Add to basket。成功返回 True。"""
    disp = pretty(frag)
    anchor = slot_anchor(page, frag).first
    if anchor.count() == 0:
        return False
    log(f"🎯 {disp} 可订！点击进入 …")
    anchor.scroll_into_view_if_needed(timeout=3000)
    anchor.click()

    # 详情页/弹窗里找 Add to basket（部分 'Multiple' 场地可能先要选具体场地）
    add_btn = page.get_by_role("button", name=re.compile(r"add to basket", re.I))
    try:
        add_btn.first.wait_for(state="visible", timeout=10000)
    except PWTimeout:
        # 也许是 'Multiple' 需要先选一个具体场地的 Book，再出现 Add to basket
        log("  未直接出现 'Add to basket'，尝试选择具体场地 …")
        shot(page, f"detail-{frag.replace(':','')}")
        court_book = page.get_by_role("button", name=re.compile(r"^book(\s*now)?$", re.I))
        if court_book.count():
            court_book.first.click()
            try:
                add_btn.first.wait_for(state="visible", timeout=8000)
            except PWTimeout:
                shot(page, f"no-add-btn-{frag.replace(':','')}")
                log("  ❌ 仍未找到 'Add to basket'，跳过（截图已保存，可据此调整）。")
                return False
        else:
            shot(page, f"no-add-btn-{frag.replace(':','')}")
            log("  ❌ 详情页没有 'Add to basket' 也没有场地按钮，跳过。")
            return False

    if dry_run:
        log(f"  [dry-run] 检测到可加购，但 --dry-run 不真正点击。{disp}")
        shot(page, f"dryrun-{frag.replace(':','')}")
        return True

    # 默认场地可用 → 稍等会自动启用；默认是满的(FULL) → 从下拉选一块没满的场
    if not _wait_add_enabled(page, timeout=4000):
        _select_available_court(page)
        _wait_add_enabled(page, timeout=6000)

    add_btn.first.click()
    page.wait_for_timeout(1500)
    log(f"  🛒 已点击 Add to basket（{disp}）")
    shot(page, f"added-{frag.replace(':','')}")
    return True


# ---- 稳健的单块场加购（供 weekly_grab 抢多块场复用）----

def basket_count(page) -> int:
    """读导航购物车角标的数字（空时为 0）。"""
    try:
        return int(page.evaluate(r"""
        () => {
          const a = document.querySelector('a[href$="/basket"]');
          if (!a) return 0;
          const m = (a.innerText || '').match(/\d+/);
          return m ? parseInt(m[0], 10) : 0;
        }
        """))
    except (PWError, TypeError, ValueError):
        return 0


def _wait_add_enabled(page, timeout=10000) -> bool:
    """等 'Your selection' 弹窗里的 Add to basket 变为可见且 enabled。"""
    try:
        page.wait_for_function(
            "() => { const b=[...document.querySelectorAll('button')]"
            ".find(x=>/add to basket/i.test(x.innerText||'')); "
            "return b && !b.disabled && b.offsetParent !== null; }",
            timeout=timeout,
        )
        return True
    except PWTimeout:
        return False


def _wait_basket_increase(page, before: int, timeout=6000) -> bool:
    try:
        page.wait_for_function(
            "(before) => { const a=document.querySelector('a[href$=\"/basket\"]'); "
            "const m=a?(a.innerText||'').match(/\\d+/):null; "
            "const n=m?parseInt(m[0],10):0; return n>before; }",
            arg=before, timeout=timeout,
        )
        return True
    except PWTimeout:
        return False


def _dismiss_modal(page) -> None:
    """关掉 'Your selection' 弹窗（按 Esc / 点关闭叉）。"""
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
    except PWError:
        pass


def _select_available_court(page) -> bool:
    """弹窗里 'Select location' 是 react-select 下拉，默认可能选中已满的场（FULL - Court X），
    导致 Add to basket 禁用。打开下拉，选第一块不含 'FULL' 的场地。"""
    ctrl = page.locator('[class*="LocationSelectionComponent__LocationSelect"]').first
    if ctrl.count() == 0:
        return False
    try:
        ctrl.click(timeout=3000)
        page.wait_for_selector('[id*="-option-"]', timeout=3000)
    except PWError:
        return False
    opt_id = page.evaluate(
        "() => { const o=[...document.querySelectorAll('[id*=\"-option-\"]')]"
        ".find(e => !/full/i.test(e.innerText||'')); return o ? o.id : null; }"
    )
    if not opt_id:
        return False
    try:
        page.locator(f"#{opt_id}").click(timeout=3000)
        page.wait_for_timeout(400)
        return True
    except PWError:
        return False


def add_one_court(page, frag: str, attempts: int = 2) -> bool:
    """抢该时段的一块场：点 Book → 等 Add to basket 可用 → 点 → 确认 basket +1。

    成功返回 True。会等弹窗就绪再点（避免点到 disabled 按钮）；失败重试。
    适合在同一时间点反复调用以拿多块场（系统每次自动分配下一块空场）。
    """
    disp = pretty(frag)
    for attempt in range(1, attempts + 1):
        anchor = slot_anchor(page, frag).first
        if anchor.count() == 0:
            return False  # 该时段已无可订锚点（订满/被抢走）
        before = basket_count(page)
        try:
            anchor.scroll_into_view_if_needed(timeout=3000)
            anchor.click()
        except PWError:
            page.wait_for_timeout(400)
            continue
        # 等弹窗出现（Add to basket 按钮可见，可能还是 disabled）
        try:
            page.locator('button:has-text("Add to basket")').first.wait_for(
                state="visible", timeout=8000)
        except PWTimeout:
            log(f"  ⚠️ {disp} 弹窗未出现（第{attempt}次），重试")
            _dismiss_modal(page)
            continue
        # 默认场地可用 → 稍等会自动启用；默认是满的(FULL) → 从下拉选一块没满的
        if not _wait_add_enabled(page, timeout=4000):
            _select_available_court(page)
            if not _wait_add_enabled(page, timeout=6000):
                log(f"  ⚠️ {disp} 选场后 Add to basket 仍未就绪（第{attempt}次），重试")
                shot(page, f"notready-{frag.replace(':','')}")
                _dismiss_modal(page)
                continue
        try:
            page.locator('button:has-text("Add to basket")').first.click()
        except PWError:
            _dismiss_modal(page)
            continue
        if _wait_basket_increase(page, before, timeout=6000):
            log(f"  🛒 加购成功：{disp}（basket {before}->{before + 1}）")
            page.wait_for_timeout(600)
            return True
        log(f"  ⚠️ {disp} 加购后 basket 未增加（第{attempt}次）")
        _dismiss_modal(page)
    return False


def go_to_payment(page) -> None:
    """从购物车进入 /basket/checkout 付款页，然后停下。

    安全红线：绝不勾选 'I agree to Terms and Conditions'，绝不点击 'Pay … now'。
    付款由你本人决定并手动完成。
    """
    log("进入结算/付款页 …")
    btn = page.get_by_role("link", name=re.compile(r"checkout now", re.I))
    if btn.count() == 0:
        btn = page.get_by_role("button", name=re.compile(r"checkout now", re.I))
    try:
        if btn.count() > 0:
            btn.first.click(timeout=8000)
        else:
            page.goto(CHECKOUT_URL, wait_until="domcontentloaded", timeout=30000)
    except PWError:
        page.goto(CHECKOUT_URL, wait_until="domcontentloaded", timeout=30000)

    # 等付款页就绪（出现 Terms / Pay 按钮）
    try:
        page.wait_for_selector("text=Terms and Conditions", timeout=15000)
    except PWTimeout:
        page.wait_for_timeout(3000)
    shot(page, "payment-page")
    log("🧾 已到付款页（/basket/checkout）。")
    log("⛔ 脚本到此为止——不会勾选条款、不会点 Pay。是否付款由你在浏览器里自行决定。")


def clear_basket(page) -> None:
    """清空购物车（移除所有未结算的临时占用）。"""
    page.goto(BASKET_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    removed = 0
    while True:
        btn = page.locator('[data-testid="basketRemoveButton"]')
        if btn.count() == 0:
            break
        try:
            btn.first.click(timeout=5000)
            removed += 1
            page.wait_for_timeout(1500)
        except PWError:
            break
        if removed > 20:
            break
    log(f"已清空购物车（移除 {removed} 项）。")


def parse_basket(text: str) -> list:
    """从购物车页文本解析条目，返回 [{start, end, court, date}, ...]。纯函数（可单测）。

    每项形如: Date: Wed 03 June 2026 ... Time: 16:00 - 16:40 (40min) ... Location: Court 1
    """
    items = []
    for m in re.finditer(
        r"Time:\s*(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2}).*?Location:\s*([^\n]+)",
        text, re.S,
    ):
        items.append({"start": m.group(1), "end": m.group(2),
                      "court": m.group(3).strip()})
    dates = re.findall(r"Date:\s*([^\n]+)", text)
    for i, it in enumerate(items):
        it["date"] = dates[i].strip() if i < len(dates) else ""
    return items


def read_basket(page) -> list:
    """读取购物车里的条目（用于邮件汇总）= 抓页面文本 + parse_basket。"""
    page.goto(BASKET_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    return parse_basket(page.inner_text("body"))


# ---------------------------------------------------------------- 已确认预订（真相来源）

def parse_confirmed_bookings(text: str) -> list:
    """从 myaccount 预订页文本解析已确认预订，返回
    [{date:'YYYY-MM-DD', start:'HH:MM', end:'HH:MM', court:'Court 5'}, ...]。纯函数（可单测）。

    每条形如: '10 Jun 2026' / '18:00 - 18:40' / ... / 'Court 1, Finsbury Leisure Centre'。
    """
    out = []
    for m in re.finditer(
        r"(\d{2})\s+([A-Za-z]{3})\s+(\d{4})\s+(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2}).*?(Court\s+\d+)",
        text, re.S,
    ):
        dd, mon, yyyy, start, end, court = m.groups()
        try:
            iso = dt.datetime.strptime(f"{dd} {mon} {yyyy}", "%d %b %Y").date().isoformat()
        except ValueError:
            continue
        out.append({"date": iso, "start": start, "end": end, "court": court.strip()})
    return out


def read_confirmed_bookings(page) -> list:
    """读 myaccount 已确认（upcoming）预订 = 抓页面文本 + parse_confirmed_bookings。"""
    page.goto(BOOKINGS_URL, wait_until="domcontentloaded", timeout=40000)
    try:
        page.wait_for_selector("text=/\\d{2}:\\d{2}\\s*-\\s*\\d{2}:\\d{2}/", timeout=8000)
    except PWTimeout:
        pass
    page.wait_for_timeout(1500)
    return parse_confirmed_bookings(page.inner_text("body"))


def hold_open(page, minutes: float = 30) -> None:
    """保持有头浏览器打开，直到你关闭窗口（或超时），方便你查看/接手付款。"""
    log(f"浏览器保持打开（最多 {minutes:.0f} 分钟，或你手动关闭窗口为止）…")
    try:
        page.wait_for_event("close", timeout=minutes * 60 * 1000)
    except PWTimeout:
        pass
    except PWError:
        pass


# ---------------------------------------------------------------- 抢位主循环

def parse_start_at(start_at: str, now: "dt.datetime") -> "dt.datetime":
    """把 'HH:MM' / 'HH:MM:SS' / ISO 解析成目标 datetime（相对 now）。纯函数（可单测）。
    只给 HH:MM(:SS) 时取今天该时刻；若已过则顺延到明天。无法解析则抛 ValueError。"""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%H:%M:%S", "%H:%M"):
        try:
            parsed = dt.datetime.strptime(start_at, fmt)
        except ValueError:
            continue
        if fmt in ("%H:%M:%S", "%H:%M"):
            target = now.replace(hour=parsed.hour, minute=parsed.minute,
                                 second=parsed.second, microsecond=0)
            if target <= now:  # 今天已过 -> 顺延到明天
                target += dt.timedelta(days=1)
            return target
        return parsed
    raise ValueError(f"无法解析时间: {start_at!r}")


def wait_until(start_at: str) -> None:
    """start_at: 'HH:MM' 或 'HH:MM:SS' 或 ISO 'YYYY-MM-DDTHH:MM:SS'。本机本地时间。"""
    try:
        target = parse_start_at(start_at, dt.datetime.now())
    except ValueError as e:
        raise SystemExit(str(e))

    delta = (target - dt.datetime.now()).total_seconds()
    if delta <= 0:
        log(f"开始时间 {target} 已到/已过，立即开抢。")
        return
    log(f"⏳ 等待至 {target}（{delta:.0f} 秒后开抢）… Ctrl-C 可取消")
    # 粗等到剩 2 秒，再精确忙等，降低抖动
    while (dt.datetime.now() < target):
        rem = (target - dt.datetime.now()).total_seconds()
        if rem > 3:
            time.sleep(min(rem - 2, 30))
        else:
            time.sleep(0.02)
    log("🚀 开抢！")


def grab(page, url: str, frags, interval: float, max_minutes: float, dry_run: bool) -> bool:
    deadline = time.time() + max_minutes * 60
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # 等卡片渲染（SPA）
            try:
                page.wait_for_selector("a[href*='/slot/']", timeout=4000)
            except PWTimeout:
                pass
        except PWError as e:
            log(f"尝试#{attempt} 加载失败: {e}; 重试 …")
            time.sleep(interval)
            continue

        avail = available_times(page, frags)
        log(f"尝试#{attempt} 可订: {[pretty(f) for f in avail] or '无'}")
        for frag in frags:  # 按优先级
            if frag in avail:
                if add_to_basket(page, frag, dry_run):
                    return True
                # 加购失败（可能刚被抢走）继续
        time.sleep(interval)
    return False


# ---------------------------------------------------------------- main

def get_credentials():
    load_dotenv()
    user = os.getenv("BETTER_USERNAME")
    pw = os.getenv("BETTER_PASSWORD")
    if not user:
        user = input("Better 账号(email): ").strip()
    if not pw:
        pw = getpass.getpass("Better 密码: ")
    return user, pw


def parse_args():
    ap = argparse.ArgumentParser(description="抢 Better 羽毛球场地")
    ap.add_argument("--venue", default="finsbury-leisure-centre")
    ap.add_argument("--activity", default="badminton-40min")
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="YYYY-MM-DD")
    ap.add_argument("--times", nargs="+", default=["17:20-18:00", "18:00-18:40"],
                    help="目标时段，按优先级排列，如 '17:20-18:00' '18:00-18:40'")
    ap.add_argument("--start-at", default=None,
                    help="到此时刻才开抢：'HH:MM' / 'HH:MM:SS' / ISO。不填=立即")
    ap.add_argument("--interval", type=float, default=0.6, help="每次刷新间隔(秒)")
    ap.add_argument("--max-minutes", type=float, default=10, help="最长尝试时间(分钟)")
    ap.add_argument("--headless", action="store_true", help="无头模式（默认有头，便于你接手付款）")
    ap.add_argument("--list", action="store_true", help="只列出当前可订时段，不登录不下单")
    ap.add_argument("--dry-run", action="store_true", help="登录并抢，但不真正点 Add to basket")
    ap.add_argument("--to-payment", action="store_true",
                    help="加购后继续进入付款页停下（绝不付款/不勾条款），并保持浏览器打开")
    ap.add_argument("--clear-basket", action="store_true",
                    help="登录后清空购物车里所有未结算项，然后退出")
    return ap.parse_args()


def main():
    args = parse_args()
    frags = [norm_frag(t) for t in args.times]
    url = BYTIME_URL.format(venue=args.venue, activity=args.activity, date=args.date)
    log(f"目标页面: {url}")
    log(f"目标时段(优先级): {[pretty(f) for f in frags]}")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=args.headless or args.list,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        try:
            # --list：只看可订情况
            if args.list:
                page.goto(url, wait_until="domcontentloaded", timeout=40000)
                dismiss_cookies(page)
                page.wait_for_timeout(2500)
                log("当前所有时段状态:")
                for r in read_cards(page):
                    if not r["time"]:
                        continue
                    if r["fully"] or r["spaces"] <= 0:
                        status = "满员" if r["fully"] else "0 位"
                    else:
                        status = f"{r['spaces']} 位可订 ✅"
                    print(f"    {pretty(r['time'])}   {status}")
                avail = available_times(page, frags) if frags else []
                log(f"目标中可订: {[pretty(f) for f in avail] or '无'}")
                return

            # 登录
            page.goto(url, wait_until="domcontentloaded", timeout=40000)
            dismiss_cookies(page)
            page.wait_for_timeout(1500)
            user, pw = get_credentials()
            login(page, user, pw)

            # 清空购物车模式
            if args.clear_basket:
                clear_basket(page)
                return

            # 等到开抢时刻
            if args.start_at:
                wait_until(args.start_at)

            ok = grab(page, url, frags, args.interval, args.max_minutes, args.dry_run)

            if ok:
                log("=" * 50)
                if args.dry_run:
                    log("✅ [dry-run] 流程跑通：检测到可订并能进入加购。")
                else:
                    log("✅ 已加入购物车！")
                log("=" * 50)
                # 真实加购成功后：可选继续到付款页；并保持浏览器打开等你接手
                if not args.dry_run and args.to_payment:
                    go_to_payment(page)
                if not args.headless and not args.dry_run:
                    hold_open(page)
            else:
                log("❌ 在时限内没抢到目标时段。")
                shot(page, "no-luck")
        finally:
            context.close()


if __name__ == "__main__":
    main()
