# 部署上线指南（新机器）

把"每周自动抢 Better 羽毛球场"部署到一台新机器。**按顺序照做即可。**
默认以 **macOS** 为主，末尾附 Linux 服务器差异。

---

## 它会做什么（先读一遍）

- cron 每天在 **英国时间 10:00 放票后**触发；**哪几天真正抢由 `.env` 的 `RUN_DAYS` 决定**（默认周三/四/五，可改）。运行日为「运行日 + 7 天」那天抢 **TARGET_COUNT 个**（默认 4，可在 `.env` 改）同一天的不同时段（优先 18:00→20:00，缺了用 17:20 补）。
- **全有或全无**：当天凑不齐就清空、放弃当天，下一个运行日改抢它对应的下周日期；`RUN_DAYS` 最后一天还不行则本周放弃。一旦某天抢满，本周后面的天自动跳过（数据库标记）。
- 抢到的**加入购物车并发邮件**通知你，**绝不自动付款**。

### ⚠️ 三个硬前提（不满足就不会成功）
1. **机器在 `RUN_DAYS` 那几天的英国 10:00 必须开机、唤醒、联网**（笔记本睡死/断网就不会跑）。
2. **机器时区要与放票时间对齐**（见步骤 5）。
3. **收到「抢到了」邮件后，必须在购物车过期前尽快付款**——脚本以数据库判断"本周已搞定"，不会自动重抢，没付款这周就空了。

---

## 步骤 1 · 安装前置工具

### 1.1 安装 uv（Python 包管理器）
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# 重开终端，或：source $HOME/.local/bin/env
uv --version    # 能打印版本即成功
```
> uv 会自动按项目所需下载 Python，无需单独装 Python。

### 1.2 确认有 git
```bash
git --version    # 没有的话：macOS 装 Xcode Command Line Tools（xcode-select --install）
```

---

## 步骤 2 · 拿到代码
```bash
cd ~                                  # 或你想放的目录
git clone <你的GitHub仓库地址> better-ticket
cd better-ticket
pwd                                   # 记下这个绝对路径，后面 cron 要用，记作 <PROJECT_DIR>
```

---

## 步骤 3 · 安装依赖 + 浏览器
```bash
uv sync                               # 按 uv.lock 装依赖到本项目 .venv（不污染系统）
uv run playwright install chromium    # 下载浏览器（约 100MB，首次较慢）
```

---

## 步骤 4 · 配置 `.env`（密钥不在 GitHub 上，必须新建）
```bash
cp .env.example .env
```
用编辑器打开 `.env`，填写：

| 变量 | 填什么 |
|------|--------|
| `BETTER_USERNAME` / `BETTER_PASSWORD` | 你的 Better 登录邮箱 / 密码 |
| `TARGET_COUNT` | 一天抢几场（默认 `4`，以后想改直接改这里）|
| `RUN_DAYS` | 哪几天跑（默认 `Wed,Thu,Fri`）。缩写逗号分隔，如 `Mon,Wed,Fri` / `Mon,Fri` / `Wed`。每个运行日抢"它+7"那天，优先最早那天，凑不齐顺延到下一个运行日。**以后换日子只改这里** |
| `GMAIL_USER` | 用来发通知的 Gmail 地址 |
| `GMAIL_APP_PASSWORD` | Gmail **应用专用密码**（16 位，不是登录密码）→ Google 账户 → 安全性 → 两步验证 → 应用专用密码 生成 |
| `EMAIL_TO` | 收通知的邮箱（可与 Gmail 不同，比如你的工作邮箱）|

> `.env` 已被 `.gitignore`，不会上传到 GitHub。每台机器都要单独建。

---

## 步骤 5 · 时区（最关键，容易错）

放票是**英国时间 10:00**，脚本按**机器本地时间**判断。两选一：

**方案 A（推荐）：把机器时区设成英国**
```bash
# macOS:
sudo systemsetup -settimezone Europe/London
date '+%Z %z'        # 看到 GMT/+0000 或 BST/+0100 即对
```
之后 cron 用 09:58、脚本 `--release-time` 用默认 10:00 即可。

**方案 B：机器保持别的时区**
把 cron 时间和 `--release-time` 都改成「**等于英国 10:00 的本地时间**」。
例如机器在北京时间（UTC+8），英国夏令时 10:00 = 北京 **17:00**，则 cron 用 `16:58`、加参数 `--release-time 17:00`。
> 拿不准就用方案 A，最省心。

---

## 步骤 6 · 上线前自检（不下单、不花钱）
```bash
# 6.1 登录 + 读你账户已确认预订（验证账号密码 + 网络，纯读取不下单）
uv run python -m dev.verify_confirmed

# 6.2 看某个未来日期的可订情况（纯读取）
uv run python book.py --date <某未来日期 YYYY-MM-DD> --list

# 6.3 发一封测试邮件（去 EMAIL_TO 收件箱/垃圾箱确认收到）
uv run python notify.py
```
三步都正常，就可以上线。

---

## 步骤 7 · 配置定时任务（cron）

### 7.1 拿到 uv 的绝对路径
```bash
which uv          # 例如 /opt/homebrew/bin/uv 或 ~/.local/bin/uv，记作 <UV_PATH>
```

### 7.2 编辑 crontab
```bash
crontab -e
```
加入这一行（**把 `<PROJECT_DIR>` 和 `<UV_PATH>` 换成步骤 2/7.1 的实际值**）：
```cron
58 9 * * * cd <PROJECT_DIR> && <UV_PATH> run python weekly_grab.py >> <PROJECT_DIR>/grab.log 2>&1
```
含义：**每天 09:58** 启动（`* * *` = 每天；`58 9` = 09:58）。**哪几天真正抢由 `.env` 的 `RUN_DAYS` 决定**——非运行日脚本会在 1 秒内自己退出（不开浏览器）。这样以后换日子只改 `.env`、不用动 cron。脚本会等到 10:00 整再开抢，09:58 启动是留登录时间。日志写到 `grab.log`。
> 方案 B 时区：把 `58 9` 改成对应本地时间，并在命令末尾 `weekly_grab.py` 后加 `--release-time <英国10点对应的本地HH:MM>`。

### 7.3 （macOS）让机器到点自动唤醒
```bash
sudo pmset repeat wakeorpoweron MTWRFSU 09:55:00   # 每天 09:55 唤醒（早于 cron；非运行日脚本会自己退出）
pmset -g sched                                     # 确认已设置
```
> 还要：**插电源、保持联网、别让它彻底睡死/关机**。合盖可能仍会睡，建议接电源并在「节能」里设为不休眠，或外接电源常开。

### 7.4 （macOS）给 cron 磁盘权限（若日志报权限/找不到文件）
系统设置 → 隐私与安全性 → 完全磁盘访问 → 「+」添加 `/usr/sbin/cron`（按 `Cmd+Shift+G` 输入该路径）。

---

## 步骤 8 · 验证 cron 真能跑（重要）

cron 环境和你终端不同，先用一个**临时的每分钟任务**验证（不抢真实场、发不发邮件随你）：
```bash
crontab -e
# 临时加一行（每分钟跑一次，跑到一个已知日期、不等放票、不发邮件、目标设 1）：
* * * * * cd <PROJECT_DIR> && <UV_PATH> run python weekly_grab.py --no-wait --no-email --target-date <某未来周X> --target-count 1 >> <PROJECT_DIR>/grab.log 2>&1
```
等 1–2 分钟后：
```bash
tail -n 30 <PROJECT_DIR>/grab.log    # 应看到「今天… 目标日…」等输出
```
**看到输出就说明 cron 跑得通**。然后 `crontab -e` **删掉这行临时任务**，并清理可能产生的占位：
```bash
uv run python book.py --clear-basket
rm -f bookings.db        # 清掉测试记录，正式从干净开始
```

---

## 步骤 9 · 日常使用

| 想做的事 | 怎么做 |
|----------|--------|
| 改抢几场 | 编辑 `.env` 的 `TARGET_COUNT`，存盘即可（下次自动生效，无需重启/改 cron）|
| 看运行日志 | `tail -f <PROJECT_DIR>/grab.log` |
| 看抢场历史 | `uv run python -c "import db,json;[print(r['run_date'],r['run_weekday'],r['target_date'],r['status'],r['added_count']) for r in db.history()]"` |
| 暂停一阵 | `crontab -e` 在那行前加 `#` 注释掉；想恢复去掉 `#` |
| 临时手动跑一次 | `cd <PROJECT_DIR> && uv run python weekly_grab.py`（按真实逻辑跑，会等放票）|
| 清空购物车 | `uv run python book.py --clear-basket` |
| **抢到后付款** | 收到邮件 → 打开 https://bookings.better.org.uk/basket/checkout → 自己付款 |

---

## 步骤 10 · 故障排查

| 现象 | 原因 / 处理 |
|------|-------------|
| 邮件 `SSL: CERTIFICATE_VERIFY_FAILED` | 已用 `certifi` 处理；若仍报，`uv sync` 确认 certifi 已装 |
| 登录失败 | 检查 `.env` 账号密码；删掉 `.browser-profile/` 重新登录；看 `shots/login-*.png` |
| 一直「找不到位」 | ① 时区/放票时间不对（步骤 5）② 那天评晚确实满了 ③ 把 `--max-minutes` 调大些 |
| cron 没跑 | 机器睡了/关机/断网；时区不对；`<UV_PATH>`/`<PROJECT_DIR>` 写错；macOS 磁盘权限（步骤 7.4）|
| 数据库说"本周已搞定"但其实没付款过期了 | `rm -f bookings.db` 重置（或只删那一周），下次会重抢 |
| 想看它到底在点什么 | 任意命令加 `--headed` 用有头浏览器观察（如 `weekly_grab.py --headed --no-wait --target-date <日> --target-count 1`）|

---

## 安全与隐私
- 脚本**永不**自动付款、永不勾选条款、永不输入支付信息。付款只由你手动完成。
- `.env`（账号密码、邮箱密码）、`bookings.db`、`.browser-profile/`（登录会话）**都不会上传 GitHub**（已在 `.gitignore`）。新机器需重新建 `.env` 并首次登录。
- 开发/诊断脚本都在 `dev/`（`inspect_*` / `verify_*` / `healthcheck`），部署用不到。需要时以模块方式跑，例如 `uv run python -m dev.verify_confirmed`、`uv run python -m dev.healthcheck 2026-07-10`。

---

## 附：Linux 服务器差异（如果不是 macOS）

- 步骤 3 浏览器系统依赖：`uv run playwright install-deps`（或 `npx playwright install-deps`），再 `uv run playwright install chromium`。
- 步骤 5 时区：`sudo timedatectl set-timezone Europe/London`。
- 步骤 7.3 唤醒：服务器常开，**无需** pmset。
- 步骤 7.4 磁盘权限：Linux 无此限制。
- cron 用法相同；也可改用 `systemd timer`。
- 无显示器时本就 headless（默认就是无头），正常。
