"""Outbound notifications: Slack webhook and SMTP email.

All senders silently skip when the corresponding env vars are not set,
so the bot runs without alerts configured during development.
"""
import smtplib
from email.message import EmailMessage

import requests
from loguru import logger

import config


def send_slack(message: str) -> None:
    """POST a plain-text message to the configured Slack webhook."""
    if not config.SLACK_WEBHOOK_URL:
        logger.debug("Slack webhook not configured — skipping alert")
        return

    prefix = "[PAPER] " if not config.LIVE_TRADING else ""
    payload = {"text": f"{prefix}{message}"}
    try:
        resp = requests.post(config.SLACK_WEBHOOK_URL, json=payload, timeout=10)
        resp.raise_for_status()
        logger.debug(f"Slack alert sent: {message[:80]}")
    except requests.RequestException as exc:
        logger.error(f"Slack alert failed: {exc}")


def send_email(subject: str, body: str) -> None:
    """Send a plain-text email via SMTP (TLS on port 587)."""
    required = (
        config.ALERT_EMAIL_FROM,
        config.ALERT_EMAIL_TO,
        config.SMTP_PASSWORD,
    )
    if not all(required):
        logger.debug("Email not fully configured — skipping alert")
        return

    prefix = "[PAPER] " if not config.LIVE_TRADING else ""
    msg = EmailMessage()
    msg["From"] = config.ALERT_EMAIL_FROM
    msg["To"] = config.ALERT_EMAIL_TO
    msg["Subject"] = f"{prefix}{subject}"
    msg.set_content(body)

    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.login(config.ALERT_EMAIL_FROM, config.SMTP_PASSWORD)
            smtp.send_message(msg)
        logger.debug(f"Email sent: {subject}")
    except smtplib.SMTPException as exc:
        logger.error(f"Email alert failed: {exc}")


def alert_critical(message: str) -> None:
    """Fire all available channels for critical errors (kill switch, API down, etc.)."""
    logger.critical(message)
    send_slack(f":rotating_light: CRITICAL: {message}")
    send_email(subject="Trading Bot CRITICAL Alert", body=message)


def alert_trade(message: str) -> None:
    """Fire all available channels for trade events (fills, exits)."""
    logger.info(message)
    send_slack(f":chart_with_upwards_trend: {message}")


if __name__ == "__main__":
    send_slack("Smoke test — Slack alert (will skip if not configured)")
    send_email("Smoke test", "Email alert smoke test (will skip if not configured)")
    logger.success("alerts.py smoke test complete")
