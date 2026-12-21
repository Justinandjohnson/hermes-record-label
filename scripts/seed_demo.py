"""Seed the three approved, pre-reviewed examples without contacting a provider."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "demo" / "examples"


def _insert(conn: sqlite3.Connection, table: str, row: dict) -> int:
    columns = ",".join(row)
    marks = ",".join("?" for _ in row)
    return conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values())).lastrowid


def seed_demo(db_path: Path) -> int:
    if os.environ.get("HERMES_DEMO") == "0":
        return 0
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM demo_seed_state").fetchone():
            return 0
        conn.execute("INSERT INTO demo_seed_state VALUES (1)")
        if conn.execute("SELECT 1 FROM tracks LIMIT 1").fetchone():
            return 0
        catalog = json.loads((ASSETS / "catalog.json").read_text(encoding="utf-8"))
        target = db_path.resolve().parent / "demo-audio"
        target.mkdir(exist_ok=True)
        projects, tracks = {}, {}
        for example in catalog["tracks"]:
            project_key = example["project_id"]
            if project_key not in projects:
                projects[project_key] = _insert(conn, "projects", {"title": example["title"] + " (Demo)", "type": "single"})
            source = ASSETS / example["audio"]
            dest = target / source.name
            shutil.copyfile(source, dest)
            record = {key: example[key] for key in ("title", "version", "state", "duration_seconds")}
            record.update(file_path=str(dest), file_hash=hashlib.sha256(dest.read_bytes()).hexdigest(),
                          file_size=dest.stat().st_size, format="mp3", is_demo=1,
                          project_id=projects[project_key], parent_track_id=tracks.get(example["parent_track_id"]))
            track_id = _insert(conn, "tracks", record)
            tracks[example["id"]] = track_id
            for table in ("audio_analyses", "track_segments", "track_audio_features", "roundtable_verdicts", "feedback"):
                for row in example[table]:
                    record = dict(row, track_id=track_id)
                    if table == "feedback":
                        record["project_id"] = projects[project_key]
                    _insert(conn, table, record)
        return len(tracks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db_path", type=Path)
    args = parser.parse_args()
    count = seed_demo(args.db_path)
    if count:
        print(f"Loaded {count} pre-reviewed demo tracks")
