from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@dataclass(slots=True)
class TelegramNotification:
    chat_id: str
    text: str
    parse_mode: str | None = None


@dataclass(slots=True)
class NotificationResult:
    ok: bool
    message: str
    payload: dict[str, Any] | None = None


class TelegramNotifier:
    def __init__(self, bot_token: str | None = None, chat_id: str | None = None) -> None:
        self.bot_token = bot_token or os.getenv("TELEGRAM_BOT_TOKEN")
        self.chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID")

    def build_api_url(self) -> str:
        if not self.bot_token:
            raise ValueError("Telegram bot_token is required")
        return f"https://api.telegram.org/bot{self.bot_token}/sendMessage"

    def build_updates_url(self) -> str:
        if not self.bot_token:
            raise ValueError("Telegram bot_token is required")
        return f"https://api.telegram.org/bot{self.bot_token}/getUpdates"

    def validate(self) -> list[str]:
        missing: list[str] = []
        if not self.bot_token:
            missing.append("TELEGRAM_BOT_TOKEN")
        if not self.chat_id:
            missing.append("TELEGRAM_CHAT_ID")
        return missing

    def build_payload(self, text: str, parse_mode: str | None = None) -> TelegramNotification:
        if not self.chat_id:
            raise ValueError("Telegram chat_id is required")
        return TelegramNotification(chat_id=self.chat_id, text=text, parse_mode=parse_mode)

    def send_to_chat(
        self,
        chat_id: str,
        text: str,
        *,
        dry_run: bool = True,
        parse_mode: str | None = None,
    ) -> NotificationResult:
        payload = {
            "chat_id": chat_id,
            "text": text,
        }
        if parse_mode is not None:
            payload["parse_mode"] = parse_mode
        if dry_run:
            return NotificationResult(ok=True, message="dry run only; payload built", payload=payload)
        body = urlencode(payload).encode("utf-8")
        request = Request(
            self.build_api_url(),
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=10) as response:
                response_body = response.read().decode("utf-8")
        except HTTPError as exc:
            response_body = exc.read().decode("utf-8", errors="replace")
            return NotificationResult(
                ok=False,
                message=f"telegram_send_http_error:{exc.code}",
                payload={"request": payload, "response": response_body},
            )
        except URLError as exc:
            return NotificationResult(
                ok=False,
                message=f"telegram_send_network_error:{exc.reason}",
                payload={"request": payload},
            )

        return NotificationResult(
            ok=True,
            message="telegram message sent",
            payload={"request": payload, "response": response_body},
        )

    def send(self, text: str, *, dry_run: bool = True) -> NotificationResult:
        missing = self.validate()
        if missing:
            return NotificationResult(ok=False, message=f"missing notifier config: {', '.join(missing)}")
        notification = self.build_payload(text)
        return self.send_to_chat(
            notification.chat_id,
            notification.text,
            dry_run=dry_run,
            parse_mode=notification.parse_mode,
        )

    def fetch_updates(self, *, offset: int | None = None, timeout: int = 30) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            params["offset"] = offset
        request = Request(f"{self.build_updates_url()}?{urlencode(params)}", method="GET")
        try:
            with urlopen(request, timeout=max(timeout + 5, 10)) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            response_body = exc.read().decode("utf-8", errors="replace")
            raise ValueError(f"telegram_updates_http_error:{exc.code}:{response_body}") from exc
        except URLError as exc:
            raise ValueError(f"telegram_updates_network_error:{exc.reason}") from exc
        if not payload.get("ok"):
            raise ValueError(f"telegram_updates_api_error:{payload}")
        result = payload.get("result")
        if not isinstance(result, list):
            raise ValueError(f"telegram_updates_invalid_payload:{payload}")
        return [item for item in result if isinstance(item, dict)]
