#!/usr/bin/env python3
"""
ableton_render.py — Render an Ableton Live 12 project to MP3 + WAV via GUI automation.

Ableton's Live API cannot bounce audio, so this drives the real UI: opens the
set, moves the cursor to the end of the arrangement, reads the transport
position display via OCR, and exports from bar 1.1.1 for exactly the song's
length (both encoders are on by default, so one export writes .mp3 and .wav).

Every coordinate and control name in here was verified against
Live 12.2.5 on this machine (see eval notes). The script refuses to run if a
set with unsaved changes is open that is not the target, so it can never
discard the artist's work.

Usage:
    python -m scripts.ableton_render mypeople
    python -m scripts.ableton_render "branco wallet" --out "C:\\path\\to\\renders"
    python -m scripts.ableton_render "C:\\path\\to\\set.als"

Environment variables:
    RAVI_MUSIC_FOLDER    — where the artist's Ableton project folders live
    RAVI_RENDERS_FOLDER  — where bounces go (default: configured export folder or inbox)
    ABLETON_EXE          — optional explicit Live executable path

Exit code 0 and a JSON result on success, 1 on failure.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

ABLETON_EXE = os.environ.get("ABLETON_EXE") or str(Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Ableton" / "Live 12 Suite" / "Program" / "Ableton Live 12 Suite.exe")
LIVE_WINDOW_CLASS = "Ableton Live Window Class"

# Export-dialog slider cells, located by UIA name (no hard-coded screen coords).
LENGTH_SLIDERS = (
    "Length of Rendered Sample (Bar)",
    "Length of Rendered Sample (Beat)",
    "Length of Rendered Sample (Sixteenths)",
)

PROGRESS_WINDOW_TITLE = "Export Audio..."


class RenderError(RuntimeError):
    pass


def _top_windows() -> list[tuple[int, str, str]]:
    import win32gui

    out: list[tuple[int, str, str]] = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            out.append((hwnd, win32gui.GetClassName(hwnd), win32gui.GetWindowText(hwnd)))

    win32gui.EnumWindows(cb, None)
    return out


def _work_band() -> tuple[int, int, int, int]:
    """The part of the Ableton window this script operates: toolbar, track
    area, and the export-dialog pane (left 1100px, top 1000px)."""
    import win32gui

    hwnd = _find_main_hwnd()
    l, t, _, _ = win32gui.GetWindowRect(hwnd)
    return (l, t, l + 1100, t + 1000)


def _stage_canvas() -> list[int]:
    """Minimize desktop clutter windows overlapping the work band so the UI is
    clickable and the transport display is readable. Returns the minimized
    hwnds so _restore_canvas can put them back. Browser and Explorer only —
    never this terminal, OpenChamber, or the taskbar."""
    import win32gui

    bl, bt, br, bb = _work_band()
    minimized: list[int] = []
    for hwnd, cls, title in _top_windows():
        if cls not in ("Chrome_WidgetWin_1", "CabinetWClass"):
            continue
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if r > bl and l < br and b > bt and t < bb:
            win32gui.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            minimized.append(hwnd)
    time.sleep(1.0)
    return minimized


def _restore_canvas(minimized: list[int]) -> None:
    import win32gui

    for hwnd in minimized:
        try:
            win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
        except Exception:
            pass
    time.sleep(0.5)


def _foreground_ableton() -> None:
    """Put Ableton in the foreground, past Windows' foreground lock."""
    import pyautogui
    import win32gui

    hwnd = _find_main_hwnd()
    pyautogui.keyDown("alt")
    try:
        win32gui.SetForegroundWindow(hwnd)
    finally:
        pyautogui.keyUp("alt")
    time.sleep(0.8)
    if win32gui.GetForegroundWindow() != hwnd:
        raise RenderError("Could not bring Ableton to the foreground")


def _find_main_hwnd() -> int | None:
    import win32gui

    best, best_area = None, -1
    for hwnd, cls, title in _top_windows():
        if cls == LIVE_WINDOW_CLASS and "Ableton Live 12 Suite" in title:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            area = (r - l) * (b - t)
            if area > best_area:
                best, best_area = hwnd, area
    return best


def launch_or_attach() -> int:
    """Return the main window hwnd, launching Ableton if it is not running."""
    hwnd = _find_main_hwnd()
    if not hwnd:
        if not os.path.isfile(ABLETON_EXE):
            raise RenderError(f"Ableton not found at {ABLETON_EXE}")
        subprocess.Popen([ABLETON_EXE], cwd=str(Path(ABLETON_EXE).parent))
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(2)
            hwnd = _find_main_hwnd()
            if hwnd:
                break
        if not hwnd:
            raise RenderError("Ableton did not show a main window within 90s")
    _dismiss_recovery_prompt()
    return hwnd


def _dismiss_recovery_prompt() -> None:
    """Click Yes on a crash-recovery prompt (a child pane of the main window)."""
    from pywinauto import Desktop

    hwnd = _find_main_hwnd()
    if not hwnd:
        return
    try:
        w = Desktop(backend="uia").window(handle=hwnd)
        for e in w.descendants():
            if e.element_info.control_type == "Button" and e.window_text() == "Yes":
                e.click_input()
                time.sleep(3)
                return
    except Exception:
        pass


def _main_window():
    from pywinauto import Desktop

    hwnd = _find_main_hwnd()
    if not hwnd:
        raise RenderError("Ableton main window not found")
    return Desktop(backend="uia").window(handle=hwnd)


def current_title() -> str:
    import win32gui

    hwnd = _find_main_hwnd()
    return win32gui.GetWindowText(hwnd) if hwnd else ""


def open_project(als_path: Path) -> None:
    """Open the set if the right set is not already loaded."""
    stem = als_path.stem
    title = current_title()
    if stem.lower() in title.lower():
        return
    if "*" in title and "Ableton Live" in title:
        raise RenderError(
            f"Another set is open with unsaved changes ({title!r}). "
            "Save or close it in Ableton first — this script will not discard unsaved work."
        )

    import pyautogui

    _foreground_ableton()
    pyautogui.hotkey("ctrl", "o")
    _wait_for_native_dialog("Open", timeout=20)
    time.sleep(0.5)
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.3)
    pyautogui.typewrite(str(als_path), interval=0.03)
    time.sleep(0.5)
    pyautogui.press("enter")
    _wait_for_set_load(stem, timeout=180)


def _wait_for_native_dialog(fragment: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        for hwnd, cls, title in _top_windows():
            if cls == "#32770" and fragment in title:
                return
        time.sleep(0.5)
    raise RenderError(f"Native dialog containing {fragment!r} never appeared")


def _wait_for_set_load(stem: str, timeout: float = 180.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if stem.lower() in current_title().lower():
            time.sleep(2)  # let the set finish settling
            return
        time.sleep(2)
    raise RenderError(f"Set {stem!r} did not finish loading within {timeout:.0f}s")


def read_end_position() -> tuple[int, int, int]:
    """Cursor to end of arrangement, then OCR the transport position cells.

    The transport exposes its position as three named slider cells
    ('Arrangement Position (Bar/Beat/Sixteenths)') whose UIA rectangles are
    stable across window positions; the digits are drawn inside those
    rectangles and read back with OCR.
    """
    import pyautogui
    from PIL import Image, ImageGrab
    from rapidocr_onnxruntime import RapidOCR

    _foreground_ableton()
    main = _main_window()
    # Click a neutral lane spot so the arrangement view owns the keyboard.
    arr = main.child_window(title="Arrangement")
    ar = arr.rectangle()
    pyautogui.click(ar.left + 80, ar.top + 150)
    time.sleep(0.4)
    pyautogui.press("end")
    time.sleep(1.0)

    eng = RapidOCR()
    out: list[int] = []
    for nm in (
        "Arrangement Position (Bar)",
        "Arrangement Position (Beat)",
        "Arrangement Position (Sixteenths)",
    ):
        r = main.child_window(title=nm).rectangle()
        img = ImageGrab.grab().crop((r.left - 4, r.top - 4, r.right + 4, r.bottom + 4))
        img = img.resize((img.width * 6, img.height * 6), Image.LANCZOS)
        result, _ = eng(img)
        digits = [t.strip() for _box, t, _s in (result or []) if t and t.strip().isdigit()]
        if not digits:
            raise RenderError(f"Could not read arrangement position cell {nm!r}")
        out.append(int(digits[0]))
    bar, beat, six = out
    if bar < 1:
        raise RenderError(f"Implausible end position: bar {bar}")
    return bar, beat, six


def set_render_length(bar: int, beat: int, sixteenths: int) -> None:
    """Open the export dialog and type the song length into the three cells.

    bar/beat/sixteenths is the end position read from the transport; the
    render length from 1.1.1 is that minus one bar.
    """
    import pyautogui

    _foreground_ableton()
    main = _main_window()
    pyautogui.hotkey("ctrl", "shift", "r")
    dlg = main.child_window(title="Export Audio/Video")
    dlg.wait("visible", timeout=15)
    time.sleep(1.0)
    for name, value in zip(LENGTH_SLIDERS, (bar - 1, beat, sixteenths)):
        slider = dlg.child_window(title=name)
        r = slider.rectangle()
        pyautogui.click((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        time.sleep(0.5)
        pyautogui.typewrite(str(value), interval=0.25)
        time.sleep(0.4)
        pyautogui.press("enter")
        time.sleep(0.6)


def start_export(out_base: Path) -> None:
    """Click Export and hand the native Save dialog the output path (no extension)."""
    import pyautogui

    main = _main_window()
    dlg = main.child_window(title="Export Audio/Video")
    dlg.child_window(title="Export").click_input()
    _wait_for_native_dialog("Save", timeout=20)
    time.sleep(0.5)
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.3)
    pyautogui.typewrite(str(out_base), interval=0.03)
    time.sleep(0.5)
    pyautogui.press("enter")


def wait_for_render(timeout: float) -> None:
    """Wait for the Export progress window to appear, then to close."""
    deadline = time.time() + 60
    while time.time() < deadline:
        if any(t == PROGRESS_WINDOW_TITLE for _, _, t in _top_windows()):
            break
        time.sleep(2)
    else:
        raise RenderError("Export progress window never appeared")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not any(t == PROGRESS_WINDOW_TITLE for _, _, t in _top_windows()):
            return
        time.sleep(5)
    raise RenderError(f"Render still running after {timeout:.0f}s — give it more time")


def resolve_project(name_or_path: str, music_folder: Path | None) -> Path:
    direct = Path(name_or_path)
    if direct.suffix == ".als" and direct.is_file():
        return direct
    if direct.is_dir():
        als = list(direct.glob("*.als"))
        if als:
            return als[0]
    if music_folder is None or not music_folder.is_dir():
        raise RenderError("Choose an Ableton project folder in Settings, pass --music-folder, or specify the .als file.")
    for entry in sorted(music_folder.iterdir()):
        if not entry.is_dir():
            continue
        for als in entry.glob("*.als"):
            if als.stem.lower() == name_or_path.lower() or entry.name.lower().startswith(
                name_or_path.lower()
            ):
                return als
    raise RenderError(f"No .als project matching {name_or_path!r} in {music_folder}")


def render(
    name_or_path: str,
    *,
    music_folder: str | None = None,
    out_dir: str | None = None,
    render_timeout: float = 7200.0,
) -> dict:
    if sys.platform != "win32":
        raise RenderError("Automatic Ableton GUI rendering currently requires Windows. You can export manually into the watch folder on any platform.")
    from coordination.ravi_production_check import artist_folders

    music, renders = artist_folders(music_folder, out_dir)
    als_path = resolve_project(name_or_path, music)
    renders.mkdir(parents=True, exist_ok=True)
    out_base = renders / als_path.stem

    started = time.time()
    launch_or_attach()
    minimized = _stage_canvas()
    try:
        open_project(als_path)
        bar, beat, six = read_end_position()
        length = (bar - 1, beat, six)
        set_render_length(bar, beat, six)
        start_export(out_base)
        wait_for_render(render_timeout)
    finally:
        _restore_canvas(minimized)

    mp3 = renders / f"{als_path.stem}.mp3"
    wav = renders / f"{als_path.stem}.wav"
    if not mp3.exists() or not wav.exists():
        raise RenderError(f"Render finished but output missing: {mp3} / {wav}")
    return {
        "project": als_path.name,
        "end_position": {"bar": bar, "beat": beat, "sixteenths": six},
        "render_length": {"bar": length[0], "beat": length[1], "sixteenths": length[2]},
        "mp3": str(mp3),
        "wav": str(wav),
        "mp3_mb": round(mp3.stat().st_size / 1048576, 1),
        "wav_mb": round(wav.stat().st_size / 1048576, 1),
        "seconds": round(time.time() - started, 1),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render an Ableton project to MP3 + WAV")
    parser.add_argument("project", help="project name, folder name, or path to a .als")
    parser.add_argument("--music-folder", default=None)
    parser.add_argument("--out", default=None, help="output folder (default: configured export folder or inbox)")
    parser.add_argument(
        "--timeout", type=float, default=7200.0, help="render wait budget in seconds"
    )
    args = parser.parse_args(argv)
    try:
        result = render(
            args.project,
            music_folder=args.music_folder,
            out_dir=args.out,
            render_timeout=args.timeout,
        )
    except RenderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
