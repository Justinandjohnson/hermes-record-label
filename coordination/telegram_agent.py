"""Ravi on Telegram — always replies, and does the production work.

Every text the artist sends to the label bot is answered by Ravi (same
persona as the production check: the a_and_r SOUL with Ravi's voice).
When asked, he does real work: render a project in Ableton and send the
audio back, send a file, report project/render status, or run the
production inactivity check.

Long renders ack immediately and deliver the file from a background
worker when the export finishes. Every message gets at least one reply.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from coordination import channel_gateway
from coordination.agent_llm import agent_complete_sync
from coordination.channel_gateway import ChannelGatewayError
from coordination.ravi_production_check import (
    artist_folders,
    ProjectInfo,
    ProductionCheckError,
    run_check,
    scan_projects,
    sitting_on,
)

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
RENDER_SCRIPT = REPO_ROOT / "scripts" / "ableton_render.py"

_PROTOCOL = """You are talking to the artist over Telegram. Every message must get a reply from you.

Respond with ONE JSON object and nothing else:
{"reply": "<message to the artist>", "action": null}
{"reply": "", "action": {"tool": "<tool>", "args": {}}}

Rules:
- When the artist asks you to DO something, set "reply" to "" and pick exactly one tool; you send the result yourself.
- For conversation, questions, or track feedback, set "action" to null and answer in "reply".
- Never invent results, file names, or statuses — only use the facts given.
- Keep "reply" short and plain, no markdown.

Tools:
- "latest_project" args {} — find the most recently touched Ableton project.
- "project_status" args {"project": "<name>"} — status of one project (last touched, render state).
- "render_project" args {"project": "<name> or \"latest\""} — render that project in Ableton and send the audio file over Telegram when done (30-45 min).
- "send_file" args {"path": "<absolute path>", "caption": "<optional>"} — send an existing file over Telegram.
- "run_ravi_check" args {} — run the production inactivity check and report it."""


def _data_dir() -> Path:
    explicit = os.environ.get("AI_RECORD_LABEL_DATA")
    base = (
        Path(explicit)
        if explicit
        else Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ai-record-label"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def _music_folder() -> Path:
    music, _ = artist_folders()
    if music is None:
        raise ProductionCheckError("Choose an Ableton project folder in Settings first.")
    return music


def _renders_folder() -> Path:
    return artist_folders()[1]


def _projects() -> list[ProjectInfo]:
    return scan_projects(_music_folder(), _renders_folder())


def _fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%b %d, %Y")


def _render_state(p: ProjectInfo) -> str:
    if p.latest_render is None:
        return "never rendered"
    if p.last_touched > p.latest_render:
        return f"render is stale (last {_fmt(p.latest_render)})"
    return f"rendered {_fmt(p.latest_render)}"


def _context_block() -> str:
    try:
        projects = _projects()
    except ProductionCheckError:
        projects = []
    if not projects:
        return "FACTS (verified by scanning the music folders): no Ableton projects found."
    recent = sorted(projects, key=lambda p: p.last_touched, reverse=True)[:5]
    recent_lines = "\n".join(
        f"  - {p.name}: last touched {_fmt(p.last_touched)}, {_render_state(p)}" for p in recent
    )
    unrendered = sitting_on(projects)[:3]
    unrendered_lines = "\n".join(
        f"  - {p.name}: last touched {_fmt(p.last_touched)}, {_render_state(p)}" for p in unrendered
    ) or "  (none)"
    return (
        "FACTS (verified by scanning the music folders):\n"
        f"Most recently touched projects:\n{recent_lines}\n"
        f"Worked on but not rendered since:\n{unrendered_lines}"
    )


def _ask_ravi(text: str) -> str:
    prompt = (
        f"{_context_block()}\n\n"
        f'The artist just texted: "{text}"\n\n'
        "Decide: answer in \"reply\", or do exactly one tool."
    )
    return agent_complete_sync(
        "a_and_r",
        prompt,
        system_extra=_PROTOCOL,
        response_format_json=True,
        max_tokens=8192,
        temperature=0.4,
    )


def parse_decision(raw: str) -> dict:
    """Parse the model's {reply, action} JSON. Unparseable input is treated
    as a plain chat reply so the artist always gets an answer."""
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            text = "\n".join(lines[1:-1]).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"reply": raw.strip(), "action": None}
    if not isinstance(data, dict):
        return {"reply": raw.strip(), "action": None}
    reply = data.get("reply")
    reply = str(reply).strip() if reply is not None else ""
    action = data.get("action")
    if action is not None and not isinstance(action, dict):
        action = None
    return {"reply": reply, "action": action}


def _send(text: str) -> None:
    logger.info("Ravi telegram reply: %s", text[:200])
    channel_gateway.send_telegram(text)


def _send_file(path: Path, caption: str) -> None:
    logger.info("Ravi telegram file: %s", path)
    channel_gateway.send_telegram_file(path, caption=caption)


def _safe_send(text: str) -> None:
    try:
        _send(text)
    except ChannelGatewayError:
        logger.exception("Ravi could not send: %s", text[:120])


def _safe_send_file(path: Path, caption: str) -> None:
    try:
        _send_file(path, caption)
    except ChannelGatewayError:
        logger.exception("Ravi could not send file %s", path)
        _safe_send(f"I finished, but I couldn't send the file over Telegram. It's at {path}.")


def _resolve_project(name: str) -> ProjectInfo:
    projects = _projects()
    if not projects:
        raise ProductionCheckError("No Ableton projects found in the music folder")
    wanted = (name or "").strip().lower()
    if not wanted or wanted in {"latest", "newest", "the latest", "my latest"}:
        return max(projects, key=lambda p: p.last_touched)
    stem = wanted.removesuffix(" project").strip()
    for p in projects:
        if p.name.lower() == stem or p.name.lower().removesuffix(" project").strip() == stem:
            return p
    for p in projects:
        if stem in p.name.lower() or p.name.lower().removesuffix(" project").strip() in stem:
            return p
    raise ProductionCheckError(f"No project matching {name!r}")


# ── render job: one at a time, ack now, file later ───────────────────────────

_render_lock = threading.Lock()


def _start_render(p: ProjectInfo) -> str:
    if not _render_lock.acquire(blocking=False):
        return "I'm already rendering something — one at a time here. I'll text you the file when it's done."
    threading.Thread(
        target=_run_render, args=(p,), daemon=True, name=f"render-{p.als_path.stem}"
    ).start()
    return f"On it — rendering {p.name}. Takes about 30-45 min; I'll text you the file when it's done."


def _run_render(p: ProjectInfo) -> None:
    try:
        _render_worker_body(p)
    except Exception:
        logger.exception("Render worker crashed for %s", p.name)
        _safe_send(f"Render of {p.name} hit an unexpected error. Check Ableton and ping me to retry.")
    finally:
        _render_lock.release()


def _render_worker_body(p: ProjectInfo) -> None:
    out = _renders_folder()
    log_path = _data_dir() / f"render_{p.als_path.stem}.log"
    log = open(log_path, "ab")  # noqa: SIM115 - lifetime of the render
    try:
        proc = subprocess.Popen(
            [sys.executable, str(RENDER_SCRIPT), str(p.als_path), "--out", str(out)],
            cwd=str(REPO_ROOT),
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        rc = proc.wait()
    except Exception as exc:
        _safe_send(f"Render of {p.name} failed to start: {exc}")
        return
    finally:
        log.close()
    if rc != 0:
        _safe_send(
            f"Render of {p.name} finished with an error. Ableton may have been busy — "
            f"ping me to retry. Log: {log_path}"
        )
        return
    stem = p.als_path.stem
    wav = out / f"{stem}.wav"
    mp3 = out / f"{stem}.mp3"
    if wav.is_file() and wav.stat().st_size <= channel_gateway.TELEGRAM_BOT_FILE_LIMIT:
        _safe_send_file(wav, f"{p.name} is rendered — here's the WAV.")
    elif mp3.is_file():
        _safe_send_file(
            mp3,
            f"{p.name} is rendered. The WAV is {_human_mb(wav.stat().st_size)}MB — over Telegram's "
            f"50MB cap, so it stays at {wav}. Here's the MP3.",
        )
    elif wav.is_file():
        _safe_send(f"{p.name} is rendered — the WAV is at {wav} but it's over Telegram's 50MB cap, so I couldn't send it.")
    else:
        _safe_send(f"{p.name} rendered, but I can't find the output in {out}.")


def _human_mb(size: int) -> int:
    return max(1, size // (1024 * 1024))


# ── tools ─────────────────────────────────────────────────────────────────────


def _tool_latest_project(args: dict) -> str:
    projects = _projects()
    if not projects:
        return "No Ableton projects in the music folder right now."
    latest = max(projects, key=lambda p: p.last_touched)
    return f"Your latest is {latest.name} — last touched {_fmt(latest.last_touched)}, {_render_state(latest)}."


def _tool_project_status(args: dict) -> str:
    p = _resolve_project(str(args.get("project") or "latest"))
    return f"{p.name} — last touched {_fmt(p.last_touched)}, {_render_state(p)}."


def _tool_render_project(args: dict) -> str:
    p = _resolve_project(str(args.get("project") or "latest"))
    return _start_render(p)


def _tool_send_file(args: dict) -> str:
    path = Path(str(args.get("path") or ""))
    if not path.is_file():
        return f"Nope — {path} isn't a file I can find."
    if path.stat().st_size > channel_gateway.TELEGRAM_BOT_FILE_LIMIT:
        return f"{path.name} is {_human_mb(path.stat().st_size)}MB — over Telegram's 50MB cap. It's at {path}."
    _send_file(path, str(args.get("caption") or ""))
    return f"Sent {path.name}."


def _tool_ravi_check(args: dict) -> str:
    result = run_check(days=3.0, dry_run=True)
    if result.get("message"):
        return f"Inactivity check: {result['message']}"
    return f"Inactivity check: {result.get('reason', 'ran')} ({result['projects_total']} projects scanned)."


_TOOLS = {
    "latest_project": _tool_latest_project,
    "project_status": _tool_project_status,
    "render_project": _tool_render_project,
    "send_file": _tool_send_file,
    "run_ravi_check": _tool_ravi_check,
}


def _execute_action(action: dict) -> bool:
    tool = str(action.get("tool") or "").strip()
    args = action.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    handler = _TOOLS.get(tool)
    if handler is None:
        _send(f"Nope, I can't do {tool or 'that'} from here yet.")
        return True
    try:
        text = handler(args)
    except ProductionCheckError as exc:
        _send(str(exc))
        return True
    except ChannelGatewayError as exc:
        _send(f"That didn't go through: {exc}")
        return True
    except Exception as exc:
        logger.exception("Tool %s failed", tool)
        _send(f"That didn't work on my end ({type(exc).__name__}). Ping me again.")
        return True
    if text:
        _send(text)
    return True


def handle_message(text: str) -> None:
    """One inbound Telegram text from the artist. Always answers."""
    try:
        decision = parse_decision(_ask_ravi(text))
        action = decision.get("action")
        if action:
            _execute_action(action)
            return
        reply = (decision.get("reply") or "").strip()
        _send(reply or "Got it. What do you need?")
    except Exception as exc:
        logger.exception("Ravi failed to handle the message: %s", exc)
        try:
            _send("I heard you but hit a snag on my end. Ping me again in a sec.")
        except ChannelGatewayError:
            logger.exception("Could not send the fallback reply either")
