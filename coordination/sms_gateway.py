"""Twilio SMS gateway — agents text the artist.

Credentials come from the environment (the repo `.env` defines
TWILIO_ACCOUNT_SID, TWILIO_API_KEY, TWILIO_API_SECRET,
TWILIO_MESSAGING_SERVICE_SID, ARTIST_PHONE_NUMBER). Auth is the account's
API key/secret pair and the sender is the messaging service. Stdlib only —
no Twilio SDK needed.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request


class SmsGatewayError(RuntimeError):
    pass


TWILIO_MESSAGES_URL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"


def twilio_config() -> dict[str, str]:
    """Account SID, API key/secret, messaging service, and the artist's number."""
    return {
        "sid": os.environ.get("TWILIO_ACCOUNT_SID", "").strip(),
        "api_key": os.environ.get("TWILIO_API_KEY", "").strip(),
        "api_secret": os.environ.get("TWILIO_API_SECRET", "").strip(),
        "from": os.environ.get("TWILIO_MESSAGING_SERVICE_SID", "").strip(),
        "to": os.environ.get("ARTIST_PHONE_NUMBER", "").strip(),
    }


def send_sms(
    body: str,
    *,
    to: str | None = None,
    frm: str | None = None,
    sid: str | None = None,
    api_key: str | None = None,
    api_secret: str | None = None,
    timeout: float = 30.0,
) -> str:
    """Send one SMS via the Twilio REST API. Returns the Message SID.

    Raises SmsGatewayError on missing config, auth failure, or API errors.
    """
    cfg = twilio_config()
    to = to or cfg["to"]
    frm = frm or cfg["from"]
    sid = sid or cfg["sid"]
    api_key = api_key or cfg["api_key"]
    api_secret = api_secret or cfg["api_secret"]
    missing = [
        name
        for name, value in {
            "To": to,
            "Messaging service": frm,
            "Account SID": sid,
            "API key": api_key,
            "API secret": api_secret,
        }.items()
        if not value
    ]
    if missing:
        raise SmsGatewayError(
            "Twilio config missing: " + ", ".join(missing) + " — set them in .env"
        )

    payload = urllib.parse.urlencode({"To": to, "From": frm, "Body": body}).encode("utf-8")
    credentials = base64.b64encode(f"{api_key}:{api_secret}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        TWILIO_MESSAGES_URL.format(sid=sid),
        data=payload,
        headers={
            "Authorization": "Basic " + credentials,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise SmsGatewayError(f"Twilio API {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise SmsGatewayError(f"Twilio unreachable: {exc.reason}") from exc
    message_sid = data.get("sid")
    if not message_sid:
        raise SmsGatewayError(f"Twilio accepted the message but returned no SID: {data}")
    return message_sid
