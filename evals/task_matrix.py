"""Model x task matrix for the Hermes agent pipeline.

Runs REAL production calls per candidate text model over four tasks:

  intent:   classify_artist_intent() x 3 fresh artist messages
  take:     _generate_agent_message_async() (a_and_r) on the live track's
            real prompt context (read-only)
  verdict:  synthesize_verdict() on a consistent copy of the live DB
  ravi:     run_check(days=0.0, force=True, dry_run=True) — real scan,
            real agent, no SMS, no state write

Per (model, task): wall latency, turns (OpenRouter calls), prompt/completion
tokens, $ (measured usage), and a task-specific quality gate. Sequential by
design — concurrent OpenRouter calls get throttled on this account.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from audio_analysis.gemini_client import _openrouter_key  # noqa: E402
from coordination.dispatcher import (  # noqa: E402
    _generate_agent_message_async,
    _latest_analysis,
    _track_prompt_context,
)
from coordination.intent_parser import IntentType, classify_artist_intent  # noqa: E402
from coordination.ravi_production_check import _load_dotenv, run_check  # noqa: E402
from coordination.verdict_synthesizer import synthesize_verdict  # noqa: E402
from cost_probe import _install_capture, _load_prices  # noqa: E402
from roundtable_harness import message_contract_score  # noqa: E402

MODELS = [
    "qwen/qwen3.8-27b",  # current baseline
    "google/gemini-3.1-flash-lite",
    "google/gemini-3.7-flash",
    "google/gemini-2.5-flash",
]

INTENT_CASES: list[tuple[str, IntentType]] = [
    ("yeah it works, send it out", IntentType.APPROVE),
    ("the outro drags, can you trim it down?", IntentType.REVISE),
    ("not this week, i'm out mixing", IntentType.DELAY),
]

LIVE_DATA_DIR = Path(
    os.environ.get(
        "AI_RECORD_LABEL_DATA",
        str(Path(os.environ.get("APPDATA", "")) / "ai-record-label"),
    )
)
TEXT_TRACK_ID = 2  # "marching" — has analysis + 63 feedback rows in the live DB


def _live_prompt_context() -> str:
    conn = sqlite3.connect(f"file:{LIVE_DATA_DIR / 'hermes.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        track = conn.execute("SELECT * FROM tracks WHERE id = ?", (TEXT_TRACK_ID,)).fetchone()
        analysis = _latest_analysis(conn, TEXT_TRACK_ID)
        if track is None or analysis is None:
            raise SystemExit(f"track {TEXT_TRACK_ID} missing or unanalyzed")
        return _track_prompt_context(
            conn, track=track, project_id=None, analysis=analysis,
            stage="post_analysis_review_round",
        )
    finally:
        conn.close()


def _live_db_copy(out_dir: Path) -> Path:
    dst = out_dir / "live-copy.db"
    if dst.exists():
        dst.unlink()
    src = sqlite3.connect(f"file:{LIVE_DATA_DIR / 'hermes.db'}?mode=ro", uri=True)
    try:
        dst_conn = sqlite3.connect(str(dst))
        try:
            src.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src.close()
    return dst


async def _task_intent() -> dict[str, Any]:
    results, gates = [], []
    for message, expected in INTENT_CASES:
        result = await classify_artist_intent(message)
        ok = (
            result.intent_type == expected
            and result.intent_type is not IntentType.NEEDS_CLARIFICATION
        )
        gates.append(f"{expected.value}->{result.intent_type.value}:{'ok' if ok else 'MISS'}")
        results.append(result)
    passed = all(g.endswith("ok") for g in gates)
    return {"passed": passed, "detail": "; ".join(gates)}


async def _task_take(model: str, prompt_context: str, api_key: str) -> dict[str, Any]:
    message, _ts = await _generate_agent_message_async(
        agent="a_and_r",
        prompt_context=prompt_context,
        model=model,
        api_key=api_key,
        audience="artist",
    )
    score, notes = message_contract_score(message)
    return {"passed": score >= 0.75, "detail": f"contract={score} ({notes})"}


async def _task_verdict(db_copy: Path, api_key: str) -> dict[str, Any]:
    verdict = await synthesize_verdict(str(db_copy), TEXT_TRACK_ID, api_key=api_key)
    return {
        "passed": verdict.get("recommendation") in {"SHIP", "REVISE", "VAULT", "MINE_FOR_LOOPS"},
        "detail": f"{verdict.get('recommendation')}: {str(verdict.get('headline'))[:80]}",
    }


def _task_ravi() -> dict[str, Any]:
    result = run_check(days=0.0, force=True, dry_run=True)
    message = result.get("message") or ""
    ok = 0 < len(message) <= 160
    return {"passed": ok, "detail": f"{len(message)} chars: {message[:80]!r}"}


def _summary(entry: dict[str, Any]) -> dict[str, Any]:
    latencies = entry["latency_ms"]
    return {
        "task": entry["task"],
        "runs": len(entry["latency_ms"]),
        "passed_runs": sum(1 for g in entry["gates"] if g["passed"]),
        "latency_ms": [round(x, 1) for x in latencies],
        "latency_median_ms": round(statistics.median(latencies), 1) if latencies else None,
        "turns": entry["turns"],
        "prompt_tokens": entry["prompt_tokens"],
        "completion_tokens": entry["completion_tokens"],
        "cost_usd": round(entry["cost_usd"], 4),
        "gates": [g["detail"] for g in entry["gates"]],
    }


def run_matrix(out_dir: Path, prompt_context: str, db_copy: Path, prices: dict[str, tuple[float, float]]) -> dict[str, Any]:
    captured = _install_capture()
    api_key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))

    def _calls(since: int) -> list[dict[str, Any]]:
        return captured[since:]

    def _usage(calls: list[dict[str, Any]]) -> tuple[int, int, float]:
        prompt = sum(c["prompt_tokens"] for c in calls)
        completion = sum(c["completion_tokens"] for c in calls)
        cost = 0.0
        for c in calls:
            if isinstance(c.get("api_cost"), (int, float)):
                cost += float(c["api_cost"])
            else:
                in_price, out_price = prices.get(c["model"], (0.0, 0.0))
                cost += c["prompt_tokens"] * in_price / 1_000_000 + c["completion_tokens"] * out_price / 1_000_000
        return prompt, completion, cost

    report: dict[str, Any] = {"models": {}}
    for model in MODELS:
        os.environ["OPENROUTER_AGENT_MODEL"] = model
        model_entry: dict[str, Any] = {"tasks": {}}
        for task in ("intent", "take", "verdict", "ravi"):
            entry: dict[str, Any] = {"task": task, "latency_ms": [], "turns": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "gates": []}
            since = len(captured)
            started = perf_counter()
            try:
                if task == "intent":
                    gate = asyncio.run(_task_intent())
                elif task == "take":
                    gate = asyncio.run(_task_take(model, prompt_context, api_key))
                elif task == "verdict":
                    gate = asyncio.run(_task_verdict(db_copy, api_key))
                else:
                    gate = _task_ravi()
                entry["gates"].append(gate)
            except Exception as exc:
                entry["gates"].append({"passed": False, "detail": f"ERROR {type(exc).__name__}: {str(exc)[:200]}"})
            entry["latency_ms"].append((perf_counter() - started) * 1000)
            prompt_tokens, completion_tokens, cost = _usage(_calls(since))
            entry["turns"] = len(_calls(since))
            entry["prompt_tokens"] = prompt_tokens
            entry["completion_tokens"] = completion_tokens
            entry["cost_usd"] = cost
            model_entry["tasks"][task] = _summary(entry)
            s = model_entry["tasks"][task]
            med = s["latency_median_ms"]
            print(
                f"{model:32s} {task:7s} {('n/a' if med is None else f'{med:.0f}'):>9s}ms  "
                f"turns={s['turns']}  in={s['prompt_tokens']} out={s['completion_tokens']}  "
                f"${s['cost_usd']:.4f}  {s['gates'][0][:70]}"
            )
            report["models"][model] = model_entry
            (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        report["models"][model] = model_entry
    return report


def main() -> int:
    _load_dotenv()
    api_key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))
    if not api_key:
        raise SystemExit("OPENROUTER_API_KEY is not set")

    out_dir = ROOT / "eval-results" / f"task-matrix-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    out_dir.mkdir(parents=True, exist_ok=False)

    prompt_context = _live_prompt_context()
    db_copy = _live_db_copy(out_dir)
    prices = _load_prices()

    report = run_matrix(out_dir, prompt_context, db_copy, prices)
    report["schema_version"] = 1
    report["prompt_context_chars"] = len(prompt_context)
    report["text_track_id"] = TEXT_TRACK_ID
    report["started"] = datetime.now(UTC).isoformat()
    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nreport: {out_dir / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
