"""Ravi's production check.

Scans the artist's DAW project folder and the render folder, works out how
long it has been since any production activity, flags projects that were
worked on but never rendered ("sitting on"), then has Ravi (a_and_r agent)
compose a text and sends it via the user channel (Telegram primary, Twilio
SMS as the last line of defense).

Dedup: state lives in <data_dir>/ravi_nudge_state.json — while the activity
signature is unchanged since the last nudge, the same quiet stretch is not
texted twice.

Usage:
    python -m coordination.ravi_production_check
    python -m coordination.ravi_production_check --days 3
    python -m coordination.ravi_production_check --dry-run
    python -m coordination.ravi_production_check --force
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]



class ProductionCheckError(RuntimeError):
    pass


def _load_dotenv() -> None:
    """Load repo .env values into the process without printing secrets."""
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _data_dir() -> Path:
    explicit = os.environ.get("AI_RECORD_LABEL_DATA")
    if explicit:
        base = Path(explicit)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ai-record-label"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "ai-record-label"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "ai-record-label"
    base.mkdir(parents=True, exist_ok=True)
    return base


def artist_folders(music_folder: str | None = None, renders_folder: str | None = None) -> tuple[Path | None, Path]:
    """Resolve only explicitly selected project/export locations."""
    _load_dotenv()
    data = _data_dir()
    settings_file = data / "settings.json"
    settings = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
    music = music_folder or os.environ.get("RAVI_MUSIC_FOLDER") or settings.get("ableton_project_folder")
    renders = renders_folder or os.environ.get("RAVI_RENDERS_FOLDER") or settings.get("ableton_export_folder") or os.environ.get("WATCH_FOLDER")
    return Path(music).expanduser() if music else None, Path(renders).expanduser() if renders else data / "inbox"



@dataclass
class ProjectInfo:
    name: str
    als_path: Path
    last_touched: float  # epoch seconds, max of .als files + folder mtime
    latest_render: float | None  # epoch seconds of newest matching render, or None


def scan_projects(music_folder: Path | str, renders_folder: Path | str) -> list[ProjectInfo]:
    music_folder = Path(music_folder)
    renders_folder = Path(renders_folder)
    if not music_folder.is_dir():
        raise ProductionCheckError(f"Music folder not found: {music_folder}")
    renders = list_renders(renders_folder) if renders_folder.is_dir() else []

    projects: list[ProjectInfo] = []
    for entry in sorted(music_folder.iterdir()):
        if not entry.is_dir():
            continue
        als_files = [p for p in entry.glob("*.als")]
        if not als_files:
            continue
        last_touched = max([p.stat().st_mtime for p in als_files] + [entry.stat().st_mtime])
        stem = entry.name.removesuffix(" Project").strip().lower()
        matching = [mtime for name, mtime in renders if _render_matches(name, stem)]
        projects.append(
            ProjectInfo(
                name=entry.name,
                als_path=als_files[0],
                last_touched=last_touched,
                latest_render=max(matching) if matching else None,
            )
        )
    return projects


def _render_matches(render_name: str, project_stem: str) -> bool:
    """`bns(drum loop).mp3` matches stem `bns`; `bns.als` project is `bns`."""
    base = Path(render_name).stem.lower()
    base = base.split("(", 1)[0].strip()
    return base == project_stem or base.startswith(project_stem)


def list_renders(renders_folder: Path | str) -> list[tuple[str, float]]:
    renders_folder = Path(renders_folder)
    out: list[tuple[str, float]] = []
    for p in renders_folder.iterdir():
        if p.suffix.lower() in {".mp3", ".wav"} and p.is_file():
            out.append((p.name, p.stat().st_mtime))
    return out


def sitting_on(projects: list[ProjectInfo]) -> list[ProjectInfo]:
    """Projects touched since their newest render (or never rendered)."""
    return sorted(
        (p for p in projects if p.latest_render is None or p.last_touched > p.latest_render),
        key=lambda p: p.last_touched,
        reverse=True,
    )


def _state_path() -> Path:
    return _data_dir() / "ravi_nudge_state.json"


def _read_state() -> dict:
    path = _state_path()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {}


def _write_state(state: dict) -> None:
    _state_path().write_text(json.dumps(state, indent=2), encoding="utf-8")


def build_ravi_prompt(
    *,
    days_inactive: float,
    latest_activity: datetime | None,
    recent: list[ProjectInfo],
    unrendered: list[ProjectInfo],
) -> str:
    def fmt(ts: float) -> str:
        return datetime.fromtimestamp(ts).strftime("%b %d, %Y")

    recent_lines = "\n".join(
        f"  - {p.name}: last touched {fmt(p.last_touched)}" for p in recent[:5]
    ) or "  (none found)"
    unrendered_lines = "\n".join(
        f"  - {p.name}: last touched {fmt(p.last_touched)}, "
        + ("never rendered" if p.latest_render is None else f"render is stale (last {fmt(p.latest_render)})")
        for p in unrendered[:3]
    ) or "  (none)"

    last = latest_activity.strftime("%B %d, %Y") if latest_activity else "unknown"
    return f"""You are Ravi, the label's A&R. The artist has been quiet on the bench.

FACTS (verified by scanning their folders):
- {days_inactive:.0f} days since any production activity (last: {last})
- Recently touched projects:
{recent_lines}
- Worked on but not rendered since:
{unrendered_lines}

Write the artist ONE text message from Ravi. Rules:
- At most 160 characters. Plain text only — no emoji, no markdown, no sign-off.
- Reference the specific numbers above; be direct, warm, zero flattery.
- If a specific project is sitting unrendered, name it and offer to bounce it.
Output ONLY the message body, nothing else."""


def run_check(
    *,
    days: float = 3.0,
    music_folder: str | None = None,
    renders_folder: str | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> dict:
    music, renders_dir = artist_folders(music_folder, renders_folder)
    if music is None:
        raise ProductionCheckError("Choose an Ableton project folder in Settings or pass --music-folder.")

    projects = scan_projects(music, renders_dir)
    renders = list_renders(renders_dir) if renders_dir.is_dir() else []
    timestamps = [p.last_touched for p in projects] + [mtime for _, mtime in renders]
    if not timestamps:
        raise ProductionCheckError("No .als projects and no renders found — nothing to measure.")
    latest = max(timestamps)
    latest_activity = datetime.fromtimestamp(latest, tz=timezone.utc)
    days_inactive = (datetime.now(tz=timezone.utc).timestamp() - latest) / 86400.0

    result: dict = {
        "days_inactive": round(days_inactive, 1),
        "latest_activity": latest_activity.isoformat(),
        "nudge": False,
        "message": None,
        "channel": None,
        "message_id": None,
        "projects_total": len(projects),
    }
    if days_inactive < days:
        result["reason"] = f"active ({days_inactive:.1f}d < {days:g}d threshold)"
        return result
    if not force:
        state = _read_state()
        if (
            state.get("activity_signature") == latest_activity.isoformat()
            and state.get("last_nudge_at")
        ):
            result["reason"] = "already nudged for this quiet stretch"
            return result

    recent = sorted(projects, key=lambda p: p.last_touched, reverse=True)
    unrendered = sitting_on(projects)[:3]
    prompt = build_ravi_prompt(
        days_inactive=days_inactive,
        latest_activity=latest_activity.astimezone(),
        recent=recent,
        unrendered=unrendered,
    )

    from coordination.agent_llm import agent_complete_sync
    from audio_analysis.gemini_client import _openrouter_key

    api_key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))
    raw = agent_complete_sync("a_and_r", prompt, temperature=0.5, max_tokens=8192, api_key=api_key)
    message = _clean_message(raw)
    result["message"] = message

    if dry_run:
        result["reason"] = "dry run — not sent"
        return result

    from coordination.channel_gateway import send_to_user

    channel, message_id = send_to_user(message)
    result["channel"] = channel
    result["message_id"] = message_id
    result["nudge"] = True
    _write_state(
        {
            "last_nudge_at": datetime.now(tz=timezone.utc).isoformat(),
            "activity_signature": latest_activity.isoformat(),
            "days_inactive_at_nudge": result["days_inactive"],
        }
    )
    result["reason"] = "sent"
    return result


def _clean_message(raw: str) -> str:
    """Strip quotes/markdown fences/agent chatter; hard-cap at 160 chars."""
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            text = "\n".join(lines[1:-1]).strip()
    if text.startswith('"') and text.endswith('"') and text.count('"') == 2:
        text = text[1:-1]
    text = " ".join(text.split())
    return text[:160]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ravi's production check → SMS nudge")
    parser.add_argument("--days", type=float, default=3.0, help="inactivity threshold in days")
    parser.add_argument("--music-folder", default=None)
    parser.add_argument("--renders-folder", default=None)
    parser.add_argument("--dry-run", action="store_true", help="compose the text but do not send")
    parser.add_argument("--force", action="store_true", help="nudge even if already nudged for this stretch")
    parser.add_argument(
        "--render",
        default=None,
        metavar="PROJECT",
        help="bounce this project via Ableton (MP3+WAV) instead of sending the nudge",
    )
    args = parser.parse_args(argv)

    if args.render:
        from scripts.ableton_render import render

        try:
            result = render(args.render)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2))
        return 0

    from coordination.channel_gateway import ChannelGatewayError

    try:
        result = run_check(
            days=args.days,
            music_folder=args.music_folder,
            renders_folder=args.renders_folder,
            dry_run=args.dry_run,
            force=args.force,
        )
    except (ProductionCheckError, ChannelGatewayError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
