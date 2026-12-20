"""Telegram inbound loop — the artist's texts reach Ravi.

Long-polls the Bot API (no public webhook or tunnel needed). Each text
message from the configured chat is handed to the Ravi telegram handler
(`coordination.telegram_agent`), which always replies on Telegram and can
perform the label's production work (renders, files, status, checks).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from coordination import channel_gateway
from coordination.telegram_agent import handle_message

logger = logging.getLogger(__name__)


def _handle_message(update: dict[str, Any]) -> None:
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    text = str(message.get("text") or "").strip()
    if chat_id is None or not text:
        return

    if text.startswith("/"):
        if text.split()[0].lower() == "/start":
            channel_gateway.capture_chat(chat_id)
            channel_gateway.send_telegram(
                "Ravi here — the label's A&R and producer. Text me about your "
                "tracks and projects: I can check status, render one out, and "
                "send you the file.",
                chat_id=chat_id,
            )
        return

    if not channel_gateway.telegram_chat_id():
        channel_gateway.capture_chat(chat_id)
        channel_gateway.send_telegram(
            "Got it — this line is locked in as the artist channel. "
            "Everything I send you lands here, and I'm reading this message now.",
            chat_id=chat_id,
        )
    if str(chat_id) != channel_gateway.telegram_chat_id():
        logger.info("Ignoring Telegram message from non-configured chat %s", chat_id)
        return

    channel_gateway.note_inbound()
    try:
        handle_message(text)
    except Exception:
        logger.exception("Telegram inbound handling failed")
        try:
            channel_gateway.send_telegram(
                "heads up — I couldn't process that message. I'll flag it on my end; "
                "nothing was lost.",
                chat_id=chat_id,
            )
        except channel_gateway.ChannelGatewayError:
            logger.exception("Failed to send the error reply on Telegram")


def _persist_offset(offset: int) -> None:
    state = channel_gateway.load_state()
    state["telegram_offset"] = offset
    channel_gateway.save_state(state)


def start() -> None:
    """Polling loop entry point (runs in a daemon thread of the API process)."""
    if not channel_gateway.telegram_configured():
        logger.info("TELEGRAM_BOT_TOKEN not set — telegram inbound disabled")
        return
    state = channel_gateway.load_state()
    offset = int(state.get("telegram_offset") or 0)
    logger.info("Telegram inbound started (offset=%s)", offset)
    while True:
        try:
            updates, offset = channel_gateway.telegram_get_updates(offset)
            if offset > int(state.get("telegram_offset") or 0):
                _persist_offset(offset)
            for update in updates:
                try:
                    _handle_message(update)
                except Exception:
                    logger.exception("Unhandled error processing Telegram update")
        except channel_gateway.ChannelGatewayError as exc:
            logger.warning("Telegram poll failed (%s); retrying in 5s", exc)
            time.sleep(5)
        except Exception:
            logger.exception("Unexpected Telegram poll error; retrying in 5s")
            time.sleep(5)
