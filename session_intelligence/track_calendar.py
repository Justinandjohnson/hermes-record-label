"""Reconcile catalog events from durable label state, independent of model calls."""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _decode(value, default):
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _time(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)


def _catalog_events(conn: sqlite3.Connection):
    conn.row_factory = sqlite3.Row
    for row in conn.execute("""
        SELECT t.*, p.title AS project_title, a.bpm, a.musical_key, a.genre_tags,
               a.mood_tags, f.bpm AS measured_bpm, f.musical_key AS measured_key,
               f.key_confidence, v.recommendation, v.headline, v.reasoning,
               v.next_action_payload
        FROM tracks t LEFT JOIN projects p ON p.id=t.project_id
        LEFT JOIN audio_analyses a ON a.id=(SELECT MAX(id) FROM audio_analyses WHERE track_id=t.id)
        LEFT JOIN track_audio_features f ON f.id=(SELECT MAX(id) FROM track_audio_features WHERE track_id=t.id)
        LEFT JOIN roundtable_verdicts v ON v.id=(SELECT MAX(id) FROM roundtable_verdicts
            WHERE track_id=t.id AND superseded_at IS NULL)
        WHERE t.is_demo=0
        ORDER BY t.id
    """):
        start = _time(row["created_at"])
        identity = _digest(f"{Path(row['file_path']).resolve()}:{row['version']}")
        file_name = str(row["file_path"]).replace("\\", "/").rsplit("/", 1)[-1]
        lines = [f"Song: {row['title']}", f"File: {file_name}",
                 f"Project: {row['project_title'] or row['title']}",
                 f"Version: {row['version']}", f"Status: {row['state']}"]
        if row["duration_seconds"] is not None:
            lines.append(f"Duration: {row['duration_seconds']:.1f} seconds")
        if row["measured_bpm"] is not None:
            lines.append(f"Measured tempo: {row['measured_bpm']:g} BPM")
        if row["measured_key"]:
            confidence = row["key_confidence"]
            suffix = f" (confidence {confidence:.0%})" if confidence is not None else ""
            lines.append(f"Measured key: {row['measured_key']}{suffix}")
        if row["bpm"] is not None:
            lines.append(f"AI listening estimate: {row['bpm']:g} BPM")
        if row["musical_key"]:
            lines.append(f"AI listening key estimate: {row['musical_key']}")
        for key, title in (("genre_tags", "Genres"), ("mood_tags", "Moods")):
            tags = _decode(row[key], [])
            if isinstance(tags, list) and tags:
                lines.append(f"{title}: {', '.join(map(str, tags))}")
        if row["recommendation"]:
            lines.extend([f"Roundtable: {row['recommendation']}", row["headline"] or "", row["reasoning"] or ""])
            action = _decode(row["next_action_payload"], {})
            if isinstance(action, dict):
                lines.extend(f"Revision: {focus}" for focus in action.get("focus_areas", []))
        yield identity, {"summary": f"Export · {row['title']} · v{row['version']}",
                         "description": "\n".join(lines),
                         "start": {"dateTime": start.isoformat()},
                         "end": {"dateTime": (start + timedelta(minutes=15)).isoformat()}}
    # Ableton backup timestamps are observed local save times, and grouped
    # backups estimate the bounds of work sessions rather than proving activity.
    def local_time(value: str) -> datetime:
        return datetime.fromisoformat(value).astimezone(UTC)

    for row in conn.execute("SELECT * FROM project_versions ORDER BY saved_at"):
        start = local_time(row["saved_at"])
        identity = _digest(f"hermes-save:{row['als_path']}:{row['saved_at']}")
        yield identity, {"summary": f"Saved · {row['project_name']}",
                         "description": "Observed Ableton project backup snapshot.",
                         "start": {"dateTime": start.isoformat()},
                         "end": {"dateTime": (start + timedelta(minutes=1)).isoformat()}}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='ableton_observed_saves'").fetchone():
        for row in conn.execute("SELECT * FROM ableton_observed_saves ORDER BY saved_at"):
            start = local_time(row["saved_at"])
            identity = _digest(f"hermes-observed-save:{row['file_path']}:{row['mtime_ns']}")
            source = "backup snapshot" if row["source"] == "backup" else "project file save"
            yield identity, {"summary": f"Saved · {row['project_name']}",
                             "description": f"Observed Ableton {source}.",
                             "start": {"dateTime": start.isoformat()},
                             "end": {"dateTime": (start + timedelta(minutes=1)).isoformat()}}
    for row in conn.execute("SELECT * FROM ableton_sessions ORDER BY started_at"):
        if not row["save_count"]:
            continue
        start = local_time(row["started_at"])
        end = local_time(row["ended_at"]) if row["ended_at"] else start
        identity = _digest(f"hermes-session:{row['project_path']}:{row['started_at']}")
        yield identity, {"summary": f"Session · {row['project_name']}",
                         "description": f"Estimated work session from {row['save_count']} observed Ableton backup saves.",
                         "start": {"dateTime": start.isoformat()},
                         "end": {"dateTime": max(end, start + timedelta(minutes=1)).isoformat()}}
    for row in conn.execute("SELECT id,title,target_release_date FROM projects WHERE target_release_date IS NOT NULL"):
        try:
            start = date.fromisoformat(row["target_release_date"])
        except ValueError:
            continue
        yield _digest(f"hermes-release:{row['id']}"), {
            "summary": f"Planned release · {row['title']}",
            "description": f"Hermes release target for {row['title']}",
            "start": {"date": start.isoformat()},
            "end": {"date": (start + timedelta(days=1)).isoformat()},
        }


def calendar_feed(db_path: str | Path) -> dict:
    """Read the same durable catalog used by the calendar synchronizer."""
    from session_intelligence.calendar_auth import status

    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        track_ids = {_digest(f"{Path(row['file_path']).resolve()}:{row['version']}"): row['id']
                     for row in conn.execute("SELECT id,file_path,version FROM tracks")}
        events = []
        for identity, event in _catalog_events(conn):
            label, _, title = event["summary"].partition(" · ")
            kind = {"Export": "export", "Saved": "saved", "Session": "session", "Planned release": "release"}[label]
            lines = event["description"].splitlines()
            detail = event["description"]
            if kind == "export":
                detail = " · ".join(line for line in lines if line.startswith(("Status:", "Duration:", "Roundtable:")))
            entry = {"id": identity, "kind": kind, "title": title,
                     "date": event["start"].get("dateTime", event["start"].get("date")), "detail": detail}
            if identity in track_ids:
                entry["track_id"] = track_ids[identity]
            events.append(entry)
    connection = status()
    return {"events": sorted(events, key=lambda event: event["date"]),
            "connected": connection["connected"], "calendar_name": connection["calendar_name"]}


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def _fold(line: str) -> list[str]:
    """Fold iCalendar content lines at 75 UTF-8 octets without splitting characters."""
    result = []
    current = ""
    width = 0
    for character in line:
        size = len(character.encode("utf-8"))
        if width + size > 75:
            result.append(current)
            current = " "
            width = 1
        current += character
        width += size
    result.append(current)
    return result


def _atomic_write(target: Path, content: bytes) -> None:
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(target)


def _write_event(directory: Path, identity: str, event: dict) -> None:
    target = directory / f"{identity}.ics"
    def stamp(field: str, value: dict) -> str:
        if "date" in value:
            return f"{field};VALUE=DATE:{value['date'].replace('-', '')}"
        return f"{field}:{_time(value['dateTime']).strftime('%Y%m%dT%H%M%SZ')}"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Hermes Record Label//Catalog//EN",
             "BEGIN:VEVENT", f"UID:{identity}@hermes-record-label",
             stamp("DTSTART", event["start"]), stamp("DTEND", event["end"]),
             f"SUMMARY:{_escape(event['summary'])}", f"DESCRIPTION:{_escape(event['description'])}"]
    # Keep the same UID and advance SEQUENCE on metadata changes for calendar imports.
    old = target.read_text(encoding="utf-8") if target.exists() else ""
    unfolded = old.replace("\n ", "").replace("\n\t", "")
    if (
        all(line in unfolded.splitlines() for line in lines)
        and "END:VEVENT" in unfolded
        and "STATUS:CANCELLED" not in unfolded
        and all(len(line.encode("utf-8")) <= 75 for line in old.splitlines())
    ):
        return
    sequence = next((int(line.split(":", 1)[1]) + 1 for line in old.splitlines()
                     if line.startswith("SEQUENCE:")), 1 if old else 0)
    lines.extend([f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
                  f"SEQUENCE:{sequence}", "END:VEVENT", "END:VCALENDAR", ""])
    _atomic_write(target, "\r\n".join(part for line in lines for part in _fold(line)).encode("utf-8"))


def sync_catalog_calendar(db_path: str | Path) -> int:
    """Update local calendar files and retry changed cloud events on the next cycle."""
    from session_intelligence import calendar_sync
    directory = Path(db_path).resolve().parent / "calendar"
    directory.mkdir(parents=True, exist_ok=True)
    ledger_path = directory / "sync-state.json"
    ledger = _decode(ledger_path.read_text(encoding="utf-8") if ledger_path.exists() else "", {})
    connection = calendar_sync.calendar_connection_id()
    with closing(sqlite3.connect(db_path)) as conn:
        events = list(_catalog_events(conn))
    synced = 0
    for identity, event in events:
        _write_event(directory, identity, event)
        if not connection:
            continue
        fingerprint = _digest(json.dumps(event, sort_keys=True))
        key = f"{connection}:{identity}"
        if ledger.get(key) == fingerprint:
            continue
        if calendar_sync.upsert_event(identity, event):
            ledger[key] = fingerprint
            _atomic_write(ledger_path, json.dumps(ledger, indent=2).encode())
            synced += 1
    active = {identity for identity, _ in events}
    for path in directory.glob("*.ics"):
        identity = path.stem
        if identity in active:
            continue
        content = path.read_text(encoding="utf-8")
        if "PRODID:-//Hermes Record Label//Catalog//EN" not in content or "SUMMARY:Planned release · " not in content:
            continue
        if "STATUS:CANCELLED" not in content:
            lines = content.splitlines()
            for i, line in enumerate(lines):
                if line.startswith("SEQUENCE:"):
                    lines[i] = f"SEQUENCE:{int(line.split(':', 1)[1]) + 1}"
                elif line.startswith("DTSTAMP:"):
                    lines[i] = f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
            lines.insert(lines.index("END:VEVENT"), "STATUS:CANCELLED")
            _atomic_write(path, ("\r\n".join(lines) + "\r\n").encode("utf-8"))
        key = f"{connection}:{identity}"
        if connection and key in ledger and calendar_sync.delete_event(identity):
            del ledger[key]
            _atomic_write(ledger_path, json.dumps(ledger, indent=2).encode())
    return synced
