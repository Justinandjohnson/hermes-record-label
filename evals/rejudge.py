"""Rescore a completed real action-eval run without repeating the pipeline."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from evals.action_harness import _judge_agent_output


REVIEW_INTENTS = (
    "early_conviction_feedback",
    "analysis_feedback",
    "vision_assessment",
    "cultural_authenticity_read",
    "essential_question_review",
    "room_discussion",
    "review_round_summary",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--audio", required=True)
    args = parser.parse_args()
    run_dir = Path(args.run_dir).resolve()
    report_path = run_dir / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))

    with sqlite3.connect(run_dir / "hermes-eval.db") as conn:
        conn.row_factory = sqlite3.Row
        track_id = int(conn.execute("SELECT id FROM tracks ORDER BY id DESC LIMIT 1").fetchone()[0])
        analysis = conn.execute(
            "SELECT * FROM audio_analyses WHERE track_id = ? ORDER BY id DESC LIMIT 1",
            (track_id,),
        ).fetchone()
        segments = conn.execute(
            "SELECT * FROM track_segments WHERE track_id = ? ORDER BY start_sec", (track_id,)
        ).fetchall()
        placeholders = ",".join("?" for _ in REVIEW_INTENTS)
        reviews = conn.execute(
            f"SELECT * FROM feedback WHERE track_id = ? AND intent IN ({placeholders}) ORDER BY id",
            (track_id, *REVIEW_INTENTS),
        ).fetchall()

    result = _judge_agent_output(
        Path(args.audio).resolve(),
        dict(analysis) if analysis else {},
        [dict(row) for row in segments],
        [dict(row) for row in reviews],
    )
    score_names = (
        "groundedness",
        "musical_specificity",
        "actionability",
        "agent_role_fidelity",
        "discussion_coherence",
        "visual_imagination",
    )
    passed = all(int(result.get(name, 0)) >= 4 for name in score_names)
    for check in report["checks"]:
        if check["name"] == "independent_audio_quality_judge":
            check.update(passed=passed, evidence=json.dumps(result, sort_keys=True))
    quality = [check for check in report["checks"] if check["kind"] == "quality"]
    report["quality_verdict"] = (
        "within_budgets" if all(check["passed"] for check in quality) else "needs_improvement"
    )
    report["quality_judge"] = result
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"passed": passed, "quality_verdict": report["quality_verdict"], **result}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
