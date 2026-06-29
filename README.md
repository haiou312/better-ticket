# better-ticket — 自动抢 Better 羽毛球场

Playwright + Python 脚本，自动在 [bookings.better.org.uk](https://bookings.better.org.uk)（GLL Better）抢羽毛球场：登录 → 抢到目标时段 → **加入购物车并邮件通知你去付款**。

> ⚠️ **脚本永不自动付款**。它只做到"加入购物车"，最后的结算/付款由你手动在浏览器完成。

---

## 是什么

两个入口：

- **`weekly_grab.py`（主力，配合 cron）** —— 每周自动抢"一整天的 4 个场"。
- **`book.py`（手动版）** —— 指定日期/时段即时抢、查看可订情况、清空购物车、调试。

### weekly_grab 的逻辑（每周循环）

- 一周只要**某一天**的 N 个时段（默认 4；单账号同一时间只能订 1 块场，所以是同一天的 N 个**不同**时段）。
- 哪几天跑由 `.env` 的 **`RUN_DAYS`** 决定（默认 `Wed,Thu,Fri`，可改成 `Mon,Wed,Fri`、`Mon,Fri`、`Wed` 等）。
- 目标日 = **运行日 + 7**：每个运行日抢"它+7"那天（如 Wed 抢下周三），**优先最早的运行日**。
- **级联**：按 `RUN_DAYS` 顺序，先抢最早那天；当天凑不齐就放弃当天，下一个运行日抢它对应的下周日期；`RUN_DAYS` 里最后一天还不行则**本周放弃**。
- **后面的运行日怎么知道前面抢到没？** 靠数据库的**按周 `secured` 标记**——同一周的各运行日 +7 都落在下周同一 ISO 周，共享一个标记；某天抢满就标记，后面的天读到就跳过。
- **全有或全无**：只接受"某天齐 N 个"。当天凑不齐就**清掉零散场**，不留半套。
- **拿齐就停**：某天抢满 N 个后，本周后面的天自动跳过（以 **SQLite** 记录判断，不看账户——更快、不会重复抢）。
- 时段优先级：`18:00→18:40→19:20→20:00`，缺了用 `17:20` 补。放票时刻（默认 10:00）才开抢。
- 抢到 → 加入购物车 → 发邮件（锁定哪天、哪些场 + 付款链接）→ 写 SQLite。

> ⚠️ 因为"本周是否已搞定"按数据库判断：**抢到后请在购物车过期前尽快付款**，否则脚本以为已完成、本周不会再补，你就空了。

---

## 怎么部署

**新机器 / 定时上线的完整步骤见 👉 [DEPLOY.md](DEPLOY.md)**（装 uv → 克隆 → 依赖 → `.env` → 时区 → 自检 → cron → 验证 → 排错）。

最简版（已装好 uv 的机器）：
```bash
uv sync                               # 装依赖
uv run playwright install chromium    # 装浏览器（首次）
cp .env.example .env                  # 填账号密码/邮箱（见下"参数"）
# 上线：把 weekly_grab.py 挂到 cron 每天放票时刻跑（哪天真正抢由 .env 的 RUN_DAYS 决定，详见 DEPLOY.md）
```

---

## 参数

### `.env`（配置项，gitignore 不上传）

| 变量 | 说明 |
|------|------|
| `BETTER_USERNAME` / `BETTER_PASSWORD` | Better 登录（cron 无人值守必填）|
| `TARGET_COUNT` | 一天要抢几场（默认 `4`）。**改这里即可调数量，下次运行自动生效，不用改 cron/重启** |
| `RUN_DAYS` | 哪几天跑（默认 `Wed,Thu,Fri`）。缩写逗号分隔，如 `Mon,Wed,Fri` / `Mon,Fri` / `Wed`。**改这里即可换日子**（cron 设成每天跑，由它决定今天干不干活）|
| `GMAIL_USER` | 发信 Gmail 地址 |
| `GMAIL_APP_PASSWORD` | Gmail **应用专用密码**（非登录密码：Google 账户→安全性→两步验证→应用专用密码）|
| `EMAIL_TO` | 收件人（默认 = `GMAIL_USER`，可设成别的邮箱）|

### `weekly_grab.py` 命令行参数（一般用默认即可）

| 参数 | 说明 | 默认 |
|------|------|------|
| `--target-count` | 一天要凑满几块 | 读 `.env` 的 `TARGET_COUNT`（默认 4），命令行可覆盖 |
| `--windows` | 优先时段（按优先级，空格分隔）| `18:00-18:40 18:40-19:20 19:20-20:00 20:00-20:40` |
| `--fallback` | 兜底时段 | `17:20-18:00` |
| `--release-time` | 放票时刻 `HH:MM`，到点才抢 | `10:00` |
| `--max-minutes` | 单次最长尝试（分钟）| `10` |
| `--venue` / `--activity` | 场馆 / 活动 slug | `finsbury-leisure-centre` / `badminton-40min` |
| `--headed` | 有头浏览器（默认无头，cron 友好）| 否 |
| `--no-wait` | 不等放票，立即抢（调试）| — |
| `--no-email` | 不发邮件 | — |
| `--target-date` | 覆盖目标日期 `YYYY-MM-DD`（调试）| 自动 = 今天+7 |
| `--force` | 今天非周三/四/五也运行 | — |

### `book.py` 命令行参数（手动版）

`--venue` `--activity` `--date` `--times`（目标时段，按优先级）`--start-at`（到点开抢）`--interval`（刷新间隔秒）`--max-minutes` `--headless` `--list`（只看可订）`--dry-run`（不真正加购）`--to-payment`（加购后到付款页停下）`--clear-basket`（清空购物车）。

---

## 怎么使用

```bash
# 【日常】手动跑一次主力（按真实逻辑，会等放票时刻）
uv run python weekly_grab.py

# 【调试】有头观察，指定日期、不等放票、只抢 1 个
uv run python weekly_grab.py --headed --no-wait --target-date 2026-06-11 --target-count 1

# 改"抢几场"：编辑 .env 里的 TARGET_COUNT，存盘即可（下次运行自动生效）

# 看某天可订情况（纯读取，不登录不下单）
uv run python book.py --date 2026-06-11 --list

# 手动即时抢某几个时段（有头，抢到后窗口保持打开供你付款）
uv run python book.py --date 2026-06-11 --times "18:00-18:40" "18:40-19:20"

# 清空购物车（清掉未付款的临时占位）
uv run python book.py --clear-basket

# 看运行日志 / 抢场历史
tail -f grab.log
uv run python -c "import db;[print(r['run_date'],r['run_weekday'],r['target_date'],r['status'],r['added_count']) for r in db.history()]"

# 跑单元测试（纯逻辑，不碰浏览器，秒级）
uv run pytest
```

**抢到后付款**：收到"抢到了"邮件 → 打开 <https://bookings.better.org.uk/basket/checkout> → 自己付款（占位会过期，尽快）。

---

## 工作原理 / 可靠性（实测）

- by-time 页是 SPA。卡片可订时有 `<span spaces="N">`（N=该时间**可用球场数**）+ `a[href*="/slot/<时间>/<id>"]`；满员单场地显示 `Fully booked`（无锚点）；多场地即使 0 位也保留锚点 → **以 `spaces>0` 判可订**。
- 点 Book 弹出 "Your selection"，**Add to basket 约 1s 后才可用** → 脚本轮询等可用再点。
- "Select location" 是 react-select 下拉，默认场地可能是满的（`FULL - Court X`）→ 脚本会自动改选一块不含 FULL 的场地再加购。
- **单账号同一时间段只能订 1 块场**（订了之后该时段对你 `spaces=0`、锚点消失）→ 只能抢不同时段。
- 购物车是**账户级、跨会话可见**：cron 无头加购后，你用自己的浏览器登录就能看到并付款。
- 邮件走 Gmail SMTP（SSL 用 `certifi` 证书，避免 macOS 校验失败）。

## 安全边界

- **永不**点 "Pay … now"、**永不**勾 Terms、**永不**输入支付信息（即使 cron）。付款只由你手动完成。
- `.env`（账号/邮箱密码）、`bookings.db`、`.browser-profile/`（登录会话）、`shots/`、`grab.log` 都已 gitignore，**不会上传 GitHub**。

## 文件

| 文件 | 作用 |
|------|------|
| `DEPLOY.md` | 新机器部署 / cron 上线 一步步指南 |
| `weekly_grab.py` | 每周自动抢（cron 入口 / 主编排）|
| `book.py` | 手动版 + 全部 Playwright 复用函数 |
| `db.py` | SQLite：`weeks`(本周是否搞定，决策依据) + `runs`(运行流水) |
| `notify.py` | Gmail SMTP 邮件通知 |
| `bookings.db` | SQLite 数据（自动创建，gitignore）|
| `tests/test_logic.py` | pytest 纯逻辑单测：`uv run pytest`（不碰浏览器/网络，秒级）|
| `dev/` | 开发/诊断脚本（`inspect_*` 摸结构、`verify_*` 验规则、`healthcheck` 体检），部署用不到。以模块方式跑：`uv run python -m dev.healthcheck`、`uv run python -m dev.verify_confirmed` |
