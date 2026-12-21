"""Local, deterministic artist analytics from durable Hermes and Ableton records."""
from __future__ import annotations

import calendar
import hashlib
import json
import math
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median


def _rows(conn: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return []
    return conn.execute(f"SELECT * FROM {table}").fetchall()


def _stamp(value, *, naive_utc: bool = False) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None and naive_utc:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.astimezone()
    except (ValueError, OverflowError):
        return None


def _tags(value) -> list[str]:
    try:
        tags = json.loads(value) if value else []
    except (TypeError, ValueError):
        return []
    return sorted({tag.strip() for tag in tags if isinstance(tag, str) and tag.strip()}) if isinstance(tags, list) else []


def _distribution(values, limit: int = 12) -> list[dict]:
    counts = Counter(value for value in values if value is not None and value != "")
    return [{"label": str(value), "count": count} for value, count in sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))[:limit]]


def _tempo(value) -> str | None:
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        low = int(value // 10) * 10
        return f"{low}–{low + 9} BPM"
    return None


def _counts(values) -> list[dict]:
    totals = Counter()
    for value in values:
        try:
            data = json.loads(value) if value else {}
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            totals.update({str(key): count for key, count in data.items() if isinstance(count, int) and count >= 0})
    return [{"label": label, "count": count} for label, count in sorted(totals.items(), key=lambda item: (-item[1], item[0]))]


def _session_windows(events: dict) -> list[tuple[datetime, datetime, int]]:
    grouped = defaultdict(set)
    for project, timestamp in events.values():
        grouped[project].add(timestamp)
    windows = []
    for stamps in grouped.values():
        ordered = sorted(stamps)
        start = previous = ordered[0]
        count = 1
        for stamp in ordered[1:]:
            if stamp - previous >= timedelta(hours=2):
                windows.append((start, previous, count))
                start, count = stamp, 0
            previous = stamp
            count += 1
        windows.append((start, previous, count))
    return sorted(windows)


def _forecast(windows: list[tuple[datetime, datetime, int]]) -> dict:
    # One observation per date prevents multiple simultaneously touched projects
    # from overstating the amount of independent evidence.
    independent = {}
    for start, _, _ in windows:
        independent.setdefault(start.date(), start)
    observations = sorted(independent.values())
    now = datetime.now().astimezone()
    recent_days = sum(0 <= (now - stamp).days <= 90 for stamp in observations)
    result = {"available": False, "reason": "Insufficient recent independent creative days.",
              "sample_count": len(observations), "recent_days": recent_days,
              "last_evidence_at": observations[-1].isoformat() if observations else None,
              "windows": [], "validation_accuracy": None}
    if len(observations) < 20:
        result["reason"] = "At least 20 independent days of save activity are needed to evaluate a forecast."
        return result
    if recent_days < 5:
        result["reason"] = "Fewer than five independent save-activity days are recorded in the last 90 days."
        return result
    # Four-hour windows are intentionally coarse. Train on earlier dates, then
    # compare the top three windows against independent later days.
    split = len(observations) * 3 // 4
    def window(stamp: datetime) -> tuple[int, int]:
        return stamp.weekday(), stamp.hour // 4 * 4
    counts = Counter(window(stamp) for stamp in observations[:split])
    ranked = sorted(counts, key=lambda key: (-counts[key], key))[:3]
    holdout = observations[split:]
    accuracy = sum(window(stamp) in ranked for stamp in holdout) / len(holdout)
    result["validation_accuracy"] = round(accuracy, 3)
    if accuracy < 0.4 or not ranked or counts[ranked[0]] < 3:
        result["reason"] = "Historical patterns did not repeat reliably in later observations."
        return result
    result.update(available=True, reason="Estimated likely save-window starts from historical activity; not a scheduled commitment.",
                  windows=[{"weekday": calendar.day_name[day], "hour": hour,
                            "sessions": counts[(day, hour)], "share": round(counts[(day, hour)] / split, 3)}
                           for day, hour in ranked])
    return result


def dallas_analytics(db_path: str | Path) -> dict:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        snapshots = _rows(conn, "dallas_als_snapshots")
        versions = _rows(conn, "project_versions")
        saves = _rows(conn, "ableton_observed_saves")
        sessions = _rows(conn, "ableton_sessions")
        tracks = [row for row in _rows(conn, "tracks") if "is_demo" not in row.keys() or not row["is_demo"]]
        track_ids = {row["id"] for row in tracks}
        exports = _rows(conn, "export_events")
        features = [row for row in _rows(conn, "track_audio_features") if row["track_id"] in track_ids]
        analyses = [row for row in _rows(conn, "audio_analyses") if row["track_id"] in track_ids]
        verdicts = [row for row in _rows(conn, "roundtable_verdicts") if row["track_id"] in track_ids]
        live_activity = _rows(conn, "ableton_live_activity")

    usable = [row for row in snapshots if row["parse_status"] in {"parsed", "partial"}]
    latest = {}
    for row in usable:
        key = (_stamp(row["observed_at"]) or datetime.min.replace(tzinfo=UTC), row["source"] == "main", row["id"])
        previous = latest.get(row["project_id"])
        if previous is None or key > previous[0]:
            latest[row["project_id"]] = (key, row)
    project_rows = [value[1] for value in latest.values()]

    # Backups counted from their filename time, not filesystem modification time.
    # Collapse also-observed copies with the same resolved path and save instant.
    activity = {}
    root_projects = {}
    history = {}
    for row in snapshots:
        full_path = Path(row["root"]) / row["relative_path"]
        path = os.path.normcase(str(full_path.resolve()))
        root_projects[path] = row["project_id"]
        stamp = _stamp(row["observed_at"])
        if row["source"] == "backup" and row["timestamp_source"] == "backup_filename" and stamp:
            history[(path, stamp)] = (row["project_id"], stamp)
    for row in versions:
        path = os.path.normcase(str(Path(row["als_path"]).resolve()))
        stamp = _stamp(row["saved_at"])
        if stamp:
            history.setdefault((path, stamp), (root_projects.get(path, row["project_name"]), stamp))
    activity.update(history)
    observed = set()
    for row in saves:
        path = os.path.normcase(str(Path(row["file_path"]).resolve()))
        stamp = _stamp(row["saved_at"])
        if stamp:
            # Main and backup saves may have subsecond timestamps, so retain
            # the observed timestamp but suppress a backup inventory duplicate.
            key = (path, stamp.replace(microsecond=0))
            observed.add(stamp.date())
            activity.setdefault(key, (root_projects.get(path, row["project_name"]), key[1]))

    windows = _session_windows(activity)
    times = [stamp for _, stamp in activity.values()]
    dates = sorted({stamp.date() for stamp in times})
    streak = longest = 0
    previous = None
    for day in dates:
        streak = streak + 1 if previous and (day - previous).days == 1 else 1
        longest = max(streak, longest)
        previous = day
    latest_analysis = {}
    for row in analyses:
        if row["track_id"] not in latest_analysis or latest_analysis[row["track_id"]]["id"] < row["id"]:
            latest_analysis[row["track_id"]] = row
    active_verdicts = [row for row in verdicts if row["superseded_at"] is None]
    historical_windows = _session_windows(history)
    backup_times = sorted(stamp for _, stamp in history.values())
    index_times = [value for row in snapshots if (value := _stamp(row["indexed_at"], naive_utc=True))]
    unique_exports = {row["file_hash"] or row["file_path"] for row in exports}
    coverage = {"inventory_files": len(snapshots), "inventory_projects": len({row["project_id"] for row in snapshots}),
                "parsed_files": sum(row["parse_status"] == "parsed" for row in snapshots),
                "partial_files": sum(row["parse_status"] == "partial" for row in snapshots),
                "unreadable_files": sum(row["parse_status"] == "unreadable" for row in snapshots),
                "main_files": sum(row["source"] == "main" for row in snapshots),
                "dated_backup_files": sum(row["source"] == "backup" and row["timestamp_source"] == "backup_filename" for row in snapshots),
                "earliest_backup": backup_times[0].isoformat() if backup_times else None,
                "latest_backup": backup_times[-1].isoformat() if backup_times else None,
                "latest_indexed_at": max(index_times).isoformat() if index_times else None,
                "observed_saves": len(saves), "historical_backups": len(history), "inferred_sessions": len(sessions),
                "historical_inferred_sessions": len(historical_windows), "label_tracks": len(tracks),
                "audio_feature_tracks": len(features), "audio_analysis_tracks": len(latest_analysis),
                "notes": ["Historical backups are surviving snapshots, not a complete save history; main-file mtime is inventory only.",
                          "Activity combines dated backups and observed save events, deduplicated by file and save time. Work windows group adjacent saves less than two hours apart, sum project-specific elapsed bounds (which can overlap), and do not measure active play time.",
                          "Project tempo, key and plugins use the latest usable snapshot per project. Labels from measured export audio and AI listening estimates stay separate.",
                          "Historical local times may reflect the current computer timezone; forecasts never create calendar events."]}
    overview = {"active_days": len(dates), "projects_touched": len({project for project, _ in activity.values()}),
                "observed_activity_days": len(observed), "observed_saves": len(saves), "historical_backups": len(history),
                "unique_exports": len(unique_exports), "label_tracks": len(tracks), "reviewed_tracks": len(active_verdicts),
                "estimated_session_minutes": round(sum((end - start).total_seconds() / 60 for start, end, _ in windows), 1),
                "estimated_historical_window_minutes": round(sum((end - start).total_seconds() / 60 for start, end, _ in historical_windows), 1),
                "median_saves_per_session": median([count for _, _, count in windows]) if windows else None,
                "longest_active_streak_days": longest,
                "catalog_export_minutes": round(sum(row["duration_seconds"] or 0 for row in tracks) / 60, 1)}
    sound = {"tempos": _distribution(_tempo(row["bpm"]) for row in project_rows),
             "keys": _distribution(row["musical_key"] for row in project_rows),
             "plugins": _distribution(tag for row in project_rows for tag in _tags(row["plugin_names"])),
             "track_types": _counts(row["track_type_counts"] for row in project_rows),
             "clip_types": _counts(row["clip_type_counts"] for row in project_rows),
             "time_signatures": _distribution(f"{row['time_sig_num']}/{row['time_sig_den']}" for row in project_rows if row["time_sig_num"] and row["time_sig_den"]),
             "measured_audio_tempos": _distribution(_tempo(row["bpm"]) for row in features),
             "measured_audio_keys": _distribution(row["musical_key"] for row in features),
             "instruments": _distribution(tag for row in latest_analysis.values() for tag in _tags(row["instruments"])),
             "genres": _distribution(tag for row in latest_analysis.values() for tag in _tags(row["genre_tags"])),
             "states": _distribution(row["state"] for row in tracks),
             "verdicts": _distribution(row["recommendation"] for row in active_verdicts)}
    activity_summary = {"by_weekday": [{"label": day, "count": sum(stamp.weekday() == index for stamp in times)} for index, day in enumerate(calendar.day_name)],
                        "by_hour": [{"label": f"{hour:02d}:00", "count": sum(stamp.hour == hour for stamp in times)} for hour in range(24)],
                        "by_month": [{"label": month, "count": count} for month, count in sorted(Counter(stamp.strftime("%Y-%m") for stamp in times).items())]}
    weekday_hours = Counter((stamp.weekday(), stamp.hour) for stamp in times)
    if times:
        monthly = Counter(stamp.strftime("%Y-%m") for stamp in times)
        first, last = min(times), max(times)
        months = range(first.year * 12 + first.month - 1, last.year * 12 + last.month)
        activity_summary["by_month"] = [{"label": label, "count": monthly[label]} for month in months
            for label in [f"{month // 12:04d}-{month % 12 + 1:02d}"]]
    project_labels = {row["project_id"]: row["project_name"] for row in snapshots}
    date_projects = defaultdict(Counter)
    for project_id, stamp in activity.values():
        date_projects[stamp.date().isoformat()][project_labels.get(project_id, str(project_id))] += 1
    activity_summary["weekday_hours"] = [[weekday_hours[(day, hour)] for hour in range(24)] for day in range(7)]
    activity_summary["by_date"] = [{"date": day, "count": sum(projects.values()),
        "projects": [{"label": name, "count": amount} for name, amount in projects.most_common()]}
        for day, projects in sorted(date_projects.items())]
    highlights = []
    live_projects = {}
    live_stamps = []
    live_hours = Counter()
    for row in live_activity:
        path = str(row["project_path"])
        project = live_projects.setdefault(path, {"project_id": hashlib.sha256(path.encode()).hexdigest(), "project_name": str(row["project_name"]),
            "active_seconds": 0, "playback_seconds": 0, "playback_available": False, "last_observed_at": None})
        project["active_seconds"] += max(0, row["active_seconds"] or 0)
        project["playback_seconds"] += max(0, row["playback_seconds"] or 0)
        project["playback_available"] |= str(row["source"]).endswith("_osc")
        stamp = _stamp(row["ended_at"], naive_utc=True)
        start = _stamp(row["started_at"], naive_utc=True)
        if start:
            live_hours[start.hour] += max(0, row["active_seconds"] or 0)
        if stamp:
            live_stamps.append(stamp)
            previous = _stamp(project["last_observed_at"])
            if previous is None or stamp > previous:
                project["last_observed_at"] = stamp.isoformat()
    last_live = max(live_stamps) if live_stamps else None
    live_work = {"total_seconds": sum(project["active_seconds"] for project in live_projects.values()),
                 "last_observed_at": last_live.isoformat() if last_live else None,
                 "tracking": bool(last_live and (datetime.now().astimezone() - last_live).total_seconds() < 30),
                 "projects": sorted(live_projects.values(), key=lambda project: (-project["active_seconds"], project["project_name"])),
                 "by_hour": [{"label": f"{hour:02d}:00", "count": live_hours[hour]} for hour in range(24)],
                 "evidence": "Interaction-qualified foreground time in an identified Ableton project. Playback is measured separately when available, and may overlap with work time."}
    if dates:
        highlights.append(f"Recorded creative activity spans {len(dates)} distinct days across {overview['projects_touched']} projects.")
        highlights.append(f"Your longest recorded run was {longest} consecutive active days.")
    if sound["tempos"]:
        top = sound["tempos"][0]
        highlights.append(f"{top['label']} is the most common tempo range in the latest project snapshots ({top['count']} projects).")
    return {"coverage": coverage, "overview": overview, "activity": activity_summary, "sound": sound,
            "forecast": _forecast(windows), "highlights": highlights, "live_work": live_work}
