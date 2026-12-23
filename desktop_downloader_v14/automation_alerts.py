"""Email, Telegram, and WhatsApp alerts for unattended automation runs."""

from __future__ import annotations

import json
import smtplib
import ssl
import mimetypes
from dataclasses import asdict, dataclass, field
from email.message import EmailMessage
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from history_store import DownloadHistory
from pathlib import Path


ALERT_SETTINGS_KEY = "paid_automation_alerts"


@dataclass
class AlertConfig:
    email_enabled: bool = False
    email_host: str = ""
    email_port: int = 587
    email_username: str = ""
    email_password: str = ""
    email_from: str = ""
    email_to: list[str] = field(default_factory=list)
    email_use_tls: bool = True
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    whatsapp_enabled: bool = False
    whatsapp_account_sid: str = ""
    whatsapp_auth_token: str = ""
    whatsapp_from: str = ""
    whatsapp_to: str = ""


def load_config(history: DownloadHistory) -> AlertConfig:
    try:
        data = json.loads(history.get_setting(ALERT_SETTINGS_KEY, "{}") or "{}")
        if not isinstance(data, dict):
            return AlertConfig()
        return AlertConfig(**{key: value for key, value in data.items() if key in AlertConfig.__dataclass_fields__})
    except (json.JSONDecodeError, TypeError, ValueError):
        return AlertConfig()


def save_config(history: DownloadHistory, config: AlertConfig) -> None:
    history.set_setting(ALERT_SETTINGS_KEY, json.dumps(asdict(config), ensure_ascii=False))


def _send_email(
    config: AlertConfig,
    subject: str,
    message: str,
    attachments: list[str] | tuple[str, ...] = (),
) -> list[str]:
    if not all((config.email_host, config.email_from, config.email_to)):
        raise RuntimeError("Email host, sender, and at least one recipient are required.")
    mail = EmailMessage()
    mail["Subject"] = subject
    mail["From"] = config.email_from
    mail["To"] = ", ".join(config.email_to)
    mail.set_content(message)
    for attachment_text in attachments:
        attachment = Path(attachment_text).expanduser()
        if not attachment.is_file():
            continue
        content_type, encoding = mimetypes.guess_type(attachment.name)
        if content_type:
            maintype, subtype = content_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        mail.add_attachment(
            attachment.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=attachment.name,
        )
    context = ssl.create_default_context()
    with smtplib.SMTP(config.email_host, config.email_port, timeout=30) as smtp:
        if config.email_use_tls:
            smtp.starttls(context=context)
        if config.email_username:
            smtp.login(config.email_username, config.email_password)
        smtp.send_message(mail)
    return ["Email"]


def _send_telegram(config: AlertConfig, subject: str, message: str) -> list[str]:
    if not config.telegram_bot_token or not config.telegram_chat_id:
        raise RuntimeError("Telegram bot token and chat ID are required.")
    url = f"https://api.telegram.org/bot{config.telegram_bot_token}/sendMessage"
    body = urlencode({"chat_id": config.telegram_chat_id, "text": f"{subject}\n\n{message}"}).encode("utf-8")
    request = Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urlopen(request, timeout=30) as response:
        if response.status >= 300:
            raise RuntimeError(f"Telegram returned HTTP {response.status}.")
    return ["Telegram"]


def _send_whatsapp(config: AlertConfig, subject: str, message: str) -> list[str]:
    if not all((
        config.whatsapp_account_sid,
        config.whatsapp_auth_token,
        config.whatsapp_from,
        config.whatsapp_to,
    )):
        raise RuntimeError("Twilio SID, auth token, WhatsApp sender, and recipient are required.")
    url = (
        f"https://api.twilio.com/2010-04-01/Accounts/"
        f"{config.whatsapp_account_sid}/Messages.json"
    )
    body = urlencode({
        "From": config.whatsapp_from,
        "To": config.whatsapp_to,
        "Body": f"{subject}\n\n{message}",
    }).encode("utf-8")
    import base64
    credentials = base64.b64encode(
        f"{config.whatsapp_account_sid}:{config.whatsapp_auth_token}".encode("utf-8")
    ).decode("ascii")
    request = Request(url, data=body, headers={
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
    })
    with urlopen(request, timeout=30) as response:
        if response.status >= 300:
            raise RuntimeError(f"Twilio returned HTTP {response.status}.")
    return ["WhatsApp"]


def send_alert(
    history: DownloadHistory,
    subject: str,
    message: str,
    attachments: list[str] | tuple[str, ...] = (),
) -> tuple[list[str], list[str]]:
    """Send enabled alert channels. Returns (sent_channels, failures)."""
    config = load_config(history)
    sent: list[str] = []
    failures: list[str] = []
    if config.email_enabled:
        try:
            sent.extend(_send_email(config, subject, message, attachments))
        except Exception as error:
            failures.append(f"Email: {error}")
    if config.telegram_enabled:
        try:
            sent.extend(_send_telegram(config, subject, message))
        except Exception as error:
            failures.append(f"Telegram: {error}")
    if config.whatsapp_enabled:
        try:
            sent.extend(_send_whatsapp(config, subject, message))
        except Exception as error:
            failures.append(f"WhatsApp: {error}")
    return sent, failures
