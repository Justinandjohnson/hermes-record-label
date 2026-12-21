"""Local-only AI provider credentials for this Hermes installation."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

KEYS = ("OPENROUTER_API_KEY", "ELEVENLABS_API_KEY", "FISH_API_KEY")

def _read(data_dir: Path) -> dict[str, str]:
    path = data_dir / "provider.env"
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        if sep and name in KEYS:
            values[name] = value
    return values

def status(data_dir: Path) -> dict[str, bool]:
    from audio_analysis.gemini_client import _load_repo_env_value
    saved = _read(data_dir)
    return {name: bool(saved.get(name) or os.environ.get(name) or _load_repo_env_value(name)) for name in KEYS}

def configure(data_dir: Path, values: object) -> None:
    if not isinstance(values, dict) or not values or any(name not in KEYS for name in values):
        raise ValueError("Provide supported AI provider keys.")
    saved = _read(data_dir)
    for name, value in values.items():
        if not isinstance(value, str) or not value.strip() or any(c.isspace() for c in value) or len(value) > 4096:
            raise ValueError("Keys must be nonempty single-line values without spaces.")
        saved[name] = value
    data_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="provider-", dir=data_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{key}={value}\n" for key, value in saved.items()))
        os.replace(name, data_dir / "provider.env")
    finally:
        Path(name).unlink(missing_ok=True)
