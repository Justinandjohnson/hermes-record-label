"""Local Google OAuth and owner-created label calendar."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
import uuid
import webbrowser
from urllib.parse import quote, urlsplit
from pathlib import Path

logger = logging.getLogger(__name__)
SCOPE = "https://www.googleapis.com/auth/calendar.app.created"
_lock = threading.RLock()
_connecting = False
_error = ""
_authorization_url = None
_pending_provider = None


def _paths() -> tuple[Path, Path]:
    root = Path(os.environ.get("AI_RECORD_LABEL_DATA", str(Path.home() / ".ai-record-label"))) / "google"
    client = Path(os.environ.get("CREDENTIALS_PATH", str(root / "credentials.json")))
    return client, root / "calendar-connection.json"


def _private_write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".calendar-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def _read_connection() -> dict:
    path = _paths()[1]
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def calendar_connection_id() -> str | None:
    return _read_connection().get("calendar_id")


def status() -> dict:
    with _lock:
        connection = _read_connection()
        return {
            "client_configured": _paths()[0].is_file(),
            "connected": bool(connection.get("calendar_id") and (connection.get("credentials") or connection.get("account_id"))),
            "provider": connection.get("provider", "google") if connection else _pending_provider,
            "composio_configured": bool(all(_composio_config())),
            "authorization_url": _authorization_url,
            "calendar_name": connection.get("calendar_name"),
            "connecting": _connecting,
            "error": _error or None,
        }


def configure_client(client: dict) -> None:
    """Accept only Google desktop clients with Google's fixed endpoints."""
    installed = client.get("installed") if isinstance(client, dict) else None
    if not isinstance(installed, dict):
        raise ValueError("Choose the JSON file for a Google Desktop app OAuth client.")
    client_id, secret = installed.get("client_id"), installed.get("client_secret")
    if not isinstance(client_id, str) or not client_id.endswith(".apps.googleusercontent.com") or not isinstance(secret, str) or not secret:
        raise ValueError("Choose the JSON file for a Google Desktop app OAuth client.")
    safe_client = {"installed": {
        "client_id": client_id,
        "client_secret": secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"],
    }}
    with _lock:
        if _connecting or _read_connection():
            raise ValueError("Disconnect the current Google account before changing OAuth clients.")
        _private_write(_paths()[0], safe_client)


def build_service():
    global _error
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    with _lock:
        connection = _read_connection()
        if not connection.get("credentials"):
            return None
        try:
            credentials = Credentials.from_authorized_user_info(connection["credentials"], [SCOPE])
            if not credentials.valid:
                credentials.refresh(Request())
                connection["credentials"] = json.loads(credentials.to_json())
                _private_write(_paths()[1], connection)
            _error = ""
            return build("calendar", "v3", credentials=credentials, cache_discovery=False)
        except Exception:
            _error = "Google authorization is unavailable. Disconnect and reconnect the account if needed."
            logger.warning("Google Calendar connection needs attention; reconnect in Settings")
            return None



def _composio_config() -> tuple[str, str]:
    try:
        saved = json.loads((_paths()[1].parent / "composio-config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return (os.getenv("COMPOSIO_API_KEY") or saved.get("api_key", ""),
            os.getenv("COMPOSIO_GOOGLE_CALENDAR_AUTH_CONFIG_ID") or saved.get("auth_config_id", ""))


def configure_composio(data: dict) -> None:
    key, config_id = data.get("api_key"), data.get("auth_config_id")
    if not isinstance(key, str) or not key.strip() or not isinstance(config_id, str) or not config_id.startswith("ac_"):
        raise ValueError("Provide your Composio project API key and Google Calendar managed auth config ID (ac_...).")
    with _lock:
        if _connecting or _read_connection():
            raise ValueError("Disconnect the existing calendar before changing Composio configuration.")
        _private_write(_paths()[1].parent / "composio-config.json", {"api_key": key.strip(), "auth_config_id": config_id.strip()})


def _composio_request(method: str, path: str, **kwargs):
    import httpx
    key, _ = _composio_config()
    if not key:
        raise ValueError("Configure your own Composio API key locally.")
    response = httpx.request(method, "https://backend.composio.dev/api/v3.1/" + path,
                             headers={"x-api-key": key}, timeout=20, **kwargs)
    response.raise_for_status()
    return response.json()


def _installation_id() -> str:
    path = _paths()[1].parent / "installation.json"
    with _lock:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["user_id"]
        user_id = "hermes-" + uuid.uuid4().hex
        _private_write(path, {"user_id": user_id})
        return user_id


def composio_proxy(connection: dict, method: str, endpoint: str, body=None) -> tuple[int, dict]:
    request = {"connected_account_id": connection["account_id"], "user_id": connection["user_id"],
               "endpoint": "https://www.googleapis.com/calendar/v3/" + endpoint.lstrip("/"), "method": method}
    if body is not None:
        request["body"] = body
    result = _composio_request("POST", "tools/execute/proxy", json=request)
    return int(result["status"]), result.get("data") or {}


def composio_connection() -> dict | None:
    connection = _read_connection()
    if connection.get("provider") != "composio" or connection.get("user_id") != _installation_id():
        return None
    return connection


def authorize_composio_calendar() -> None:
    global _authorization_url
    key, config_id = _composio_config()
    if not config_id or not key:
        raise ValueError("Configure your Composio project API key and Calendar auth config in Settings.")
    user_id = _installation_id()
    link = _composio_request("POST", "connected_accounts/link", json={"auth_config_id": config_id, "user_id": user_id})
    account_id, url = link["connected_account_id"], link["redirect_url"]
    if not account_id.startswith("ca_") or urlsplit(url).scheme != "https":
        raise ValueError("Unexpected Composio connection response.")
    with _lock:
        _authorization_url = url
    webbrowser.open(url)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        account = _composio_request("GET", "connected_accounts/" + quote(account_id, safe=""))
        if account.get("status") == "ACTIVE":
            if (account.get("user_id") != user_id or account.get("auth_config", {}).get("id") != config_id
                    or account.get("toolkit", {}).get("slug", "").lower() != "googlecalendar"):
                raise ValueError("Composio account identity did not match this installation.")
            connection = {"provider": "composio", "account_id": account_id, "user_id": user_id}
            code, calendar = composio_proxy(connection, "POST", "calendars", {
                "summary": "Hermes Record Label", "description": "Song exports, review decisions and release milestones from Hermes."})
            if not 200 <= code < 300 or not calendar.get("id"):
                raise ValueError("Composio could not create a dedicated Google Calendar.")
            connection.update(calendar_id=calendar["id"], calendar_name=calendar["summary"])
            _private_write(_paths()[1], connection)
            return
        if account.get("status") in {"FAILED", "EXPIRED", "REVOKED"}:
            raise ValueError("Composio authorization did not complete.")
        time.sleep(3)
    raise ValueError("Composio authorization timed out.")

def authorize_google_calendar() -> None:
    """Ask Google for loopback OAuth consent and persist one secondary calendar."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    client, connection_path = _paths()
    if not client.is_file():
        raise ValueError("Choose a Google Desktop OAuth client JSON in Settings first.")
    if _read_connection():
        raise ValueError("Google Calendar is already linked.")
    flow = InstalledAppFlow.from_client_secrets_file(str(client), [SCOPE], autogenerate_code_verifier=True)
    # The library logs the loopback request URI at INFO; that URI contains the
    # one-time authorization code and must not enter Hermes runtime logs.
    flow_logger = logging.getLogger("google_auth_oauthlib.flow")
    previous_level = flow_logger.level
    flow_logger.setLevel(logging.WARNING)
    try:
        credentials = flow.run_local_server(
            host="127.0.0.1", port=0, prompt="consent", access_type="offline",
            timeout_seconds=180,
            authorization_prompt_message="Complete Google Calendar authorization in your browser.",
        )
    finally:
        flow_logger.setLevel(previous_level)
    if not credentials.refresh_token:
        raise ValueError("Google did not return an offline authorization; retry the connection.")
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    calendar = service.calendars().insert(body={"summary": "Hermes Record Label", "description": "Song exports, review decisions and release milestones from Hermes."}).execute()
    _private_write(connection_path, {"credentials": json.loads(credentials.to_json()), "calendar_id": calendar["id"], "calendar_name": calendar["summary"]})


def begin_connection(provider: str = "google") -> None:
    global _connecting, _error, _pending_provider, _authorization_url
    with _lock:
        if _connecting or calendar_connection_id():
            return
        if provider not in {"google", "composio"}:
            raise ValueError("Unknown calendar provider.")
        if provider == "google" and not _paths()[0].is_file():
            raise ValueError("Choose a Google Desktop OAuth client JSON first.")
        if provider == "composio" and not all(_composio_config()):
            raise ValueError("Configure your Composio project API key and Calendar auth config in Settings.")
        _pending_provider = provider
        _authorization_url = None
        _connecting = True
        _error = ""

    def connect() -> None:
        global _connecting, _error, _pending_provider, _authorization_url
        try:
            if provider == "composio":
                authorize_composio_calendar()
            else:
                authorize_google_calendar()
        except Exception as exc:
            logger.warning("Google Calendar connection failed (%s)", type(exc).__name__)
            with _lock:
                _error = "Google connection did not complete. Check the client setup and try again."
        finally:
            with _lock:
                _connecting = False
                _pending_provider = None
                _authorization_url = None

    threading.Thread(target=connect, daemon=True, name="google-calendar-auth").start()


def disconnect() -> None:
    global _error
    with _lock:
        if _connecting:
            raise ValueError("Wait for the connection attempt to finish before disconnecting.")
        connection = _read_connection()
        if connection.get("provider") == "composio":
            if connection.get("user_id") != _installation_id():
                raise ValueError("Composio account does not belong to this installation.")
            try:
                _composio_request("DELETE", "connected_accounts/" + quote(connection["account_id"], safe=""), params={"revoke_on_delete": "true"})
            except Exception as exc:
                raise ValueError("Composio disconnect failed. Retry with your configured API key.") from exc
        refresh_token = connection.get("credentials", {}).get("refresh_token")
        if refresh_token:
            import httpx
            try:
                httpx.post("https://oauth2.googleapis.com/revoke", data={"token": refresh_token}, timeout=10).raise_for_status()
            except httpx.HTTPError:
                logger.warning("Google token could not be revoked remotely; removing the local authorization")
        _paths()[1].unlink(missing_ok=True)
        _error = ""
