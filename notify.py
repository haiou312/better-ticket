"""通过 Gmail SMTP 发邮件通知抢场结果。

.env 需要：
    GMAIL_USER=you@gmail.com
    GMAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx   # Gmail 应用专用密码（不是登录密码）
    EMAIL_TO=you@gmail.com                   # 收件人，默认 = GMAIL_USER
"""
import os
import smtplib
import ssl
from email.message import EmailMessage

import certifi
from dotenv import load_dotenv


def send_email(subject: str, body: str, to: str = None) -> bool:
    """发一封纯文本邮件。成功返回 True；失败只打印、返回 False（不抛异常）。"""
    load_dotenv()
    user = os.getenv("GMAIL_USER")
    pw = os.getenv("GMAIL_APP_PASSWORD")
    to = to or os.getenv("EMAIL_TO") or user
    if not user or not pw:
        print("[notify] 未配置 GMAIL_USER / GMAIL_APP_PASSWORD，跳过发邮件。")
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to
    msg.set_content(body)

    try:
        # 用 certifi 的 CA 包，避免 macOS python.org 版缺系统证书导致的 SSL 校验失败
        ctx = ssl.create_default_context(cafile=certifi.where())
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=30) as s:
            s.login(user, pw)
            s.send_message(msg)
        print(f"[notify] 已发邮件给 {to}：{subject}")
        return True
    except Exception as e:  # 网络/认证等问题都不致命
        print(f"[notify] 发邮件失败：{e}")
        return False


if __name__ == "__main__":
    import datetime as dt
    ok = send_email(
        "[Better] 测试邮件 / test",
        "这是一封来自 better-ticket 的测试邮件。\n"
        f"时间：{dt.datetime.now().isoformat(timespec='seconds')}\n"
        "如果你收到了，说明 Gmail SMTP 配置正确。",
    )
    print("send_email ->", ok)
