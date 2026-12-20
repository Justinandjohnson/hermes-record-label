"""Measure identifiable Ableton foreground activity without modifying Live or project files."""
from __future__ import annotations

import ctypes
import logging
import socket
import sqlite3
import struct
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)
POLL_SECONDS = 2.0
IDLE_SECONDS = 60.0
OSC_ADDRESS = "/live/song/get/is_playing"


def _osc_string(value: str) -> bytes:
    raw = value.encode() + b"\0"
    return raw + b"\0" * (-len(raw) % 4)


def read_transport() -> bool | None:
    """Read-only RoomBridgeOSC request, using an ephemeral reply port."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.2)
            sock.connect(("127.0.0.1", 11000))
            sock.send(_osc_string(OSC_ADDRESS) + _osc_string(","))
            data = sock.recv(512)
            prefix = _osc_string(OSC_ADDRESS) + _osc_string(",i")
            if data.startswith(prefix) and len(data) == len(prefix) + 4:
                value = struct.unpack(">i", data[len(prefix):])[0]
                return bool(value) if value in (0, 1) else None
    except OSError:
        pass
    return None


def foreground_set() -> tuple[str, float] | None:
    """Return the foreground Live window title and system input idle seconds."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    window = user32.GetForegroundWindow()
    if not window:
        return None
    class_name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(window, class_name, len(class_name))
    if class_name.value != "Ableton Live Window Class":
        return None
    title = ctypes.create_unicode_buffer(1024)
    user32.GetWindowTextW(window, title, len(title))
    if not title.value:
        return None

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    last = LastInput(ctypes.sizeof(LastInput), 0)
    if not user32.GetLastInputInfo(ctypes.byref(last)):
        return None
    idle = ((ctypes.windll.kernel32.GetTickCount() - last.dwTime) & 0xFFFFFFFF) / 1000
    return title.value, idle


def _resolve_project(conn: sqlite3.Connection, title: str) -> tuple[str, str] | None:
    """Match only an unambiguous existing indexed main Live Set title."""
    normalized = title.split(" - Ableton Live", 1)[0].rstrip("* ").casefold()
    candidates = {}
    for root, relative in conn.execute(
        "SELECT DISTINCT root, relative_path FROM dallas_als_snapshots WHERE source='main'"
    ):
        path = Path(root) / relative
        if path.stem.casefold() == normalized and path.is_file():
            candidates[str(path)] = path.stem
    if len(candidates) == 1:
        return next(iter(candidates.items()))
    return None


class LiveActivityMonitor:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="ableton-live-activity")

    def start(self) -> None:
        if sys.platform == "win32" and not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(3)

    def _run(self) -> None:
        previous = None
        previous_time = None
        while not self._stop.wait(POLL_SECONDS):
            now = datetime.now(timezone.utc)
            try:
                state = foreground_set()
                with sqlite3.connect(self.db_path, timeout=3) as conn:
                    project = _resolve_project(conn, state[0]) if state else None
                    playing = read_transport() if project else None
                    interacting = bool(state and state[1] < IDLE_SECONDS)
                    current = (project, interacting, playing) if project else None
                    if previous and current and previous[0] == current[0] and previous_time:
                        seconds = (now - previous_time).total_seconds()
                        if 0 < seconds <= POLL_SECONDS * 2:
                            interaction = seconds if previous[1] and current[1] else 0
                            playback = seconds if previous[2] is True and current[2] is True else 0
                            if interaction or playback:
                                path, name = current[0]
                                conn.execute(
                                    """INSERT INTO ableton_live_activity
                                    (project_path,project_name,started_at,ended_at,active_seconds,
                                     playback_seconds,interaction_seconds,source)
                                    VALUES (?,?,?,?,?,?,?,?)""",
                                    (path, name, previous_time.isoformat(), now.isoformat(), interaction,
                                     playback, interaction, "windows_foreground_osc" if playing is not None else "windows_foreground"),
                                )
                    previous, previous_time = current, now
            except (OSError, sqlite3.Error):
                previous, previous_time = None, None
                logger.debug("Ableton live activity sample unavailable", exc_info=True)
