"""User-facing channel gateway — Telegram is the primary (free) channel,
SMS is the last line of defense.

Outbound label messages go to the primary channel (Telegram Bot API,
TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID in the environment). If the user does
not answer within ESCALATE_AFTER_HOURS, the same message is re-sent by SMS
exactly once — SMS is escalation, not the default. Any inbound reply
(recorded via note_inbound) cancels the escalation.

State (polling offset, captured chat id, last outbound/inbound, escalation
flag) persists in <data dir>/channel_state.json. Stdlib only.
"""

from __future__ import annotations

import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from coordination.sms_gateway import SmsGatewayError, send_sms

ESCALATE_AFTER_HOURS = 24.0

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


class ChannelGatewayError(RuntimeError):
    pass


def _data_dir() -> Path:
    explicit = os.environ.get("AI_RECORD_LABEL_DATA")
    base = (
        Path(explicit)
        if explicit
        else Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ai-record-label"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def _state_path() -> Path:
    return _data_dir() / "channel_state.json"


def load_state() -> dict:
    path = _state_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def save_state(state: dict) -> None:
    _state_path().write_text(json.dumps(state, indent=2), encoding="utf-8")


def telegram_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())


def telegram_chat_id(state: dict | None = None) -> str:
    state = state if state is not None else load_state()
    return (
        os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        or str(state.get("telegram_chat_id") or "")
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _telegram_call(method: str, payload: dict, timeout: float = 60.0) -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    data = urllib.parse.urlencode(payload).encode("utf-8")
    request = urllib.request.Request(
        TELEGRAM_API.format(token=token, method=method),
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise ChannelGatewayError(f"Telegram API {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ChannelGatewayError(f"Telegram unreachable: {exc.reason}") from exc
    if not body.get("ok"):
        raise ChannelGatewayError(f"Telegram API error: {body}")
    return body["result"]


def send_telegram(text: str, chat_id: str | None = None) -> tuple[str, str]:
    """Send one Telegram message. Returns (message_id, chat_id_used)."""
    if not telegram_configured():
        raise ChannelGatewayError("TELEGRAM_BOT_TOKEN is not set")
    chat = chat_id or telegram_chat_id()
    if not chat:
        raise ChannelGatewayError("No Telegram chat id — send /start to the bot first")
    result = _telegram_call("sendMessage", {"chat_id": chat, "text": text})
    return str(result.get("message_id")), str(chat)


TELEGRAM_BOT_FILE_LIMIT = 50 * 1024 * 1024  # Bot API cap for bot-sent files


def _multipart_encode(fields: dict[str, str], file_field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "hermes" + secrets.token_hex(16)
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
    )
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def send_telegram_file(file_path, caption: str = "") -> tuple[str, str]:
    """Send one local file to the artist's chat (audio via sendAudio).

    Returns (message_id, chat_id). Raises ChannelGatewayError when the file
    is missing or over the 50MB bot limit.
    """
    if not telegram_configured():
        raise ChannelGatewayError("TELEGRAM_BOT_TOKEN is not set")
    chat = telegram_chat_id()
    if not chat:
        raise ChannelGatewayError("No Telegram chat id — send /start to the bot first")
    path = Path(file_path)
    if not path.is_file():
        raise ChannelGatewayError(f"File not found: {path}")
    if path.stat().st_size > TELEGRAM_BOT_FILE_LIMIT:
        raise ChannelGatewayError(
            f"File is {path.stat().st_size // (1024 * 1024)}MB — over the 50MB Telegram bot limit"
        )
    is_audio = path.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus"}
    method = "sendAudio" if is_audio else "sendDocument"
    file_field = "audio" if is_audio else "document"
    fields: dict[str, str] = {"chat_id": chat}
    if caption:
        fields["caption"] = caption[:1024]
    body, content_type = _multipart_encode(fields, file_field, path.name, path.read_bytes())
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    request = urllib.request.Request(
        TELEGRAM_API.format(token=token, method=method),
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise ChannelGatewayError(f"Telegram file upload failed {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ChannelGatewayError(f"Telegram unreachable: {exc.reason}") from exc
    if not result.get("ok"):
        raise ChannelGatewayError(f"Telegram file upload error: {result}")
    return str(result["result"].get("message_id")), str(chat)


def capture_chat(chat_id: int | str) -> None:
    """Remember the first chat that talks to the bot (only if none configured)."""
    if telegram_chat_id():
        return
    state = load_state()
    state["telegram_chat_id"] = str(chat_id)
    save_state(state)


def send_to_user(text: str) -> tuple[str, str]:
    """Deliver one label message via the primary channel.

    Telegram when configured AND activated (a chat id exists — the user has
    messaged the bot at least once). Otherwise SMS: that is the last line of
    defense when the primary channel is not available. A Telegram failure
    WITH an activated chat re-raises so the message stays queued and is
    retried. Records the outbound for escalation tracking.
    Returns (channel, message_id).
    """
    state = load_state()
    if not text.strip():
        return "none", ""
    if telegram_configured() and telegram_chat_id():
        message_id, _chat = send_telegram(text)
        channel = "telegram"
    else:
        try:
            message_id = send_sms(text)
        except SmsGatewayError as exc:
            raise ChannelGatewayError(f"SMS delivery failed: {exc}") from exc
        channel = "sms"
    state["last_outbound"] = {
        "at": _now().isoformat(),
        "channel": channel,
        "text": text,
        "sms_escalated": False,
        "message_id": message_id,
    }
    save_state(state)
    return channel, message_id


def note_inbound() -> None:
    """The user answered — the unanswered timer resets."""
    state = load_state()
    state["last_inbound"] = {"at": _now().isoformat()}
    save_state(state)


def escalate_unanswered(now: datetime | None = None) -> int:
    """Re-send a Telegram message by SMS after 24h of no answer. Once each."""
    now = now or _now()
    state = load_state()
    outbound = state.get("last_outbound") or {}
    if outbound.get("channel") != "telegram" or outbound.get("sms_escalated"):
        return 0
    sent_at = datetime.fromisoformat(str(outbound["at"]))
    if now - sent_at < timedelta(hours=ESCALATE_AFTER_HOURS):
        return 0
    last_inbound = state.get("last_inbound") or {}
    if last_inbound and datetime.fromisoformat(str(last_inbound["at"])) > sent_at:
        return 0
    try:
        message_id = send_sms(str(outbound["text"]))
    except SmsGatewayError as exc:
        raise ChannelGatewayError(f"SMS escalation failed: {exc}") from exc
    outbound["sms_escalated"] = True
    outbound["sms_escalated_at"] = now.isoformat()
    outbound["sms_message_id"] = message_id
    state["last_outbound"] = outbound
    save_state(state)
    return 1


def telegram_get_updates(offset: int = 0, timeout: float = 50.0) -> tuple[list, int]:
    """One long-poll against getUpdates. Returns (updates, next_offset).

    The offset only advances past updates that were actually received; an
    empty result must not advance it, or later messages with lower update
    ids would be skipped forever.
    """
    result = _telegram_call(
        "getUpdates",
        {"offset": offset, "timeout": int(timeout), "allowed_updates": json.dumps(["message"])},
        timeout=timeout + 20,
    )
    updates = result if isinstance(result, list) else []
    if not updates:
        return updates, offset
    new_offset = max([u.get("update_id", offset) for u in updates] + [offset]) + 1
    return updates, new_offset
