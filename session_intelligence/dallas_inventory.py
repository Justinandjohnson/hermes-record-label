"""Local-only Ableton project snapshot inventory for Dallas analytics."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from session_intelligence.als_parser import ALSInfo, diff_als, parse_als
from session_intelligence.session_tracker import _parse_backup_timestamp

logger = logging.getLogger(__name__)


def _candidates(root: Path):
    """Discover project and backup sets only, without opening unrelated media."""
    for directory, subdirs, filenames in os.walk(root, followlinks=False):
        folder = Path(directory)
        subdirs[:] = [name for name in subdirs if name.casefold() not in {"samples", ".git"}
                      and not (folder / name).is_symlink()]
        for filename in filenames:
            path = folder / filename
            if path.suffix.casefold() != ".als" or path.is_symlink():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            backup = folder.name.casefold() == "backup"
            project = folder.parent if backup else folder
            backup_time = _parse_backup_timestamp(filename) if backup else None
            observed_at = (backup_time.astimezone() if backup_time else
                           datetime.fromtimestamp(stat.st_mtime).astimezone())
            yield observed_at, path, project, stat, backup, backup_time is not None


def _previous_snapshot(conn: sqlite3.Connection, project_id: str, observed_at: str) -> ALSInfo | None:
    row = conn.execute(
        """SELECT bpm,musical_key,track_names,plugin_names,clip_names
           FROM dallas_als_snapshots WHERE project_id=? AND observed_at<=?
             AND parse_status='parsed' ORDER BY observed_at DESC,id DESC LIMIT 1""",
        (project_id, observed_at),
    ).fetchone()
    if row is None:
        return None
    return ALSInfo(bpm=row[0], musical_key=row[1], track_names=json.loads(row[2]),
                   plugin_names=json.loads(row[3]), clip_names=json.loads(row[4]))


def refresh_inventory(root: Path, db_path: str | Path, *, limit: int | None = None) -> dict[str, int]:
    """Index a bounded number of changed .als files without modifying them or calendar data."""
    root = root.resolve()
    counters = {"discovered": 0, "indexed": 0, "parsed": 0, "partial": 0, "unreadable": 0}
    if not root.is_dir():
        return counters
    candidates = sorted(_candidates(root), key=lambda item: (item[0], str(item[1])))
    counters["discovered"] = len(candidates)
    with sqlite3.connect(db_path, timeout=60) as conn:
        previous_signatures = set(conn.execute(
            "SELECT relative_path,size,mtime_ns FROM dallas_als_snapshots WHERE root=?", (str(root),)
        ))
        for stamp, path, project, stat, backup, backup_time_known in candidates:
            if limit is not None and counters["indexed"] >= limit:
                break
            relative_path = path.relative_to(root).as_posix()
            signature = (relative_path, stat.st_size, stat.st_mtime_ns)
            if signature in previous_signatures:
                continue
            if (datetime.now().timestamp() - stat.st_mtime) < 5:
                continue  # A just-saved Ableton file may still be in progress.
            # Windows cloud placeholders are indexed as unavailable without forcing a download.
            offline = getattr(stat, "st_file_attributes", 0) & (0x1000 | 0x40000 | 0x400000)
            try:
                info = ALSInfo() if offline else parse_als(path)
                after = path.stat()
            except OSError:
                logger.warning("Dallas could not read project snapshot %s", relative_path)
                info = ALSInfo()
                continue
            if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                continue  # Retry next cycle with a fresh signature.
            status = "parsed" if info.parsed_xml and info.track_type_counts else (
                "partial" if info.parsed_xml else "unreadable"
            )
            project_id = hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()
            observed_at = stamp.isoformat()
            previous = _previous_snapshot(conn, project_id, observed_at)
            delta = diff_als(previous, info) if status == "parsed" else {}
            if status == "parsed":
                old_clips = set(previous.clip_names) if previous else set()
                delta["added_clips"] = sorted(set(info.clip_names) - old_clips)
                delta["removed_clips"] = sorted(old_clips - set(info.clip_names))
                delta["has_prior_snapshot"] = previous is not None
            result = conn.execute(
                """INSERT OR IGNORE INTO dallas_als_snapshots(
                root,project_id,project_name,relative_path,source,observed_at,timestamp_source,size,mtime_ns,
                als_hash,parse_status,bpm,time_sig_num,time_sig_den,musical_key,ableton_version,
                track_names,clip_names,plugin_names,track_type_counts,clip_type_counts,device_count,
                arrangement_end_beats,delta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), project_id, project.name, relative_path, "backup" if backup else "main", observed_at,
                 "backup_filename" if backup_time_known else "file_mtime", stat.st_size, stat.st_mtime_ns,
                 info.als_hash, status, info.bpm, info.time_sig_num, info.time_sig_den, info.musical_key,
                 info.ableton_version, json.dumps(info.track_names), json.dumps(info.clip_names),
                 json.dumps(info.plugin_names), json.dumps(info.track_type_counts), json.dumps(info.clip_type_counts),
                 info.device_count, info.arrangement_end_beats, json.dumps(delta)),
            )
            conn.commit()
            if result.rowcount:
                counters["indexed"] += 1
                counters[status] += 1
    return counters


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("db_path", type=Path)
    args = parser.parse_args()
    print(json.dumps(refresh_inventory(args.root, args.db_path)))
