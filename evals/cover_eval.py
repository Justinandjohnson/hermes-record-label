"""Cover-prompt evaluation battery: which text model writes the best album-cover prompts.

Task: each candidate model gets a song + the reference cover's visual description
and must write ONE text-to-image prompt that would reproduce that cover's look
(subject, composition, palette, style, typography). A judge model that is NOT
in the candidate pool scores each prompt against the real cover image + the
description, so quality is measured against ground truth, not vibes.

Sequential by design - concurrent OpenRouter calls get throttled on this
account. Resumable: the report is rewritten after every scored entry, so an
aborted run can be rerun with --resume.

Usage:
  python evals/cover_eval.py                      # default 10 covers x 5 models
  python evals/cover_eval.py --covers 4           # quick pass
  python evals/cover_eval.py --resume <dir>       # continue an interrupted run
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from audio_analysis.gemini_client import _openrouter_key  # noqa: E402

DATA = ROOT / "evals" / "cover_eval"
REFERENCES = DATA / "cover_references.json"

# Diverse default subset: photo 60s, collage 60s, soul 60s, rock 70s,
# conceptual 70s, pop 80s, punk 90s, pop-group 90s, hip-hop 90s/2000s, pop 2010s.
DEFAULT_COVER_IDS = [1, 5, 29, 74, 126, 141, 155, 167, 183, 190]

CANDIDATE_MODELS = [
    "qwen/qwen3.8-27b",  # current baseline
    "qwen/qwen3.7-flash",
    "qwen/qwen3.6-flash",
    "google/gemini-2.5-flash",
    "google/gemini-3.1-flash-lite",
]
JUDGE_MODEL = "google/gemini-3.7-flash"

WRITE_PROMPT = (
    "You are the art director at a record label. Write an image-generation prompt "
    "for a text-to-image model that would produce an album cover in the exact "
    "visual style of the reference described below, for the given song.\n\n"
    'Song: "{song}" by {artist}\n'
    "Reference cover (the visual target):\n\"\"\"{description}\"\"\"\n\n"
    "Write ONE prompt of 2-5 sentences covering the subject, composition and "
    "vantage, dominant colors, art style or medium, and the typography (quote "
    "the lettering exactly). Output only the prompt text, nothing else."
)

JUDGE_PROMPT = (
    "You are judging an image-generation prompt that was supposed to make a "
    "text-to-image model recreate the album cover shown in the attached image.\n\n"
    "Song: {song} by {artist}\n"
    "Reference description:\n\"\"\"{description}\"\"\"\n\n"
    "CANDIDATE PROMPT:\n\"\"\"{prompt}\"\"\"\n\n"
    "Score 1-10 on each dimension:\n"
    "fidelity - would following this prompt reproduce the cover's subject, "
    "composition, palette, style, and typography shown in the image?\n"
    "specificity - concrete visual detail instead of vague words?\n"
    "usability - works as a direct image-model instruction (one coherent scene, "
    "no meta-talk, no music/lyric content)?\n"
    "cover_fit - reads as art-directed album cover, not a stock-photo caption?\n"
    "Reply with strict JSON only: "
    '{{"fidelity": n, "specificity": n, "usability": n, "cover_fit": n, '
    '"overall": n, "note": "max 15 words"}}'
)


def chat(api_key: str, model: str, text: str, image_b64: str | None = None) -> str:
    content: list[dict] = [{"type": "text", "text": text}]
    if image_b64 is not None:
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}
        )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.2,
        "max_tokens": 4096,
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://ai-record-label.local",
            "X-Title": "AI Record Label",
        },
    )
    delay = 10
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"].get("content")
            if not content:
                raise ValueError("empty response content")
            return content
        except urllib.error.HTTPError as exc:
            if attempt == 4 or exc.code not in (403, 429):
                raise
            time.sleep(delay)
            delay = min(delay * 2, 90)
        except ValueError:
            if attempt == 4:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 90)


def strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines)
    return text.strip()


def parse_judge(text: str) -> dict[str, Any]:
    data = json.loads(strip_fences(text))
    out: dict[str, Any] = {}
    for key in ("fidelity", "specificity", "usability", "cover_fit", "overall"):
        out[key] = max(1, min(10, int(data[key])))
    out["note"] = str(data.get("note", ""))[:200]
    return out


def load_resume(out_dir: Path) -> dict[str, Any] | None:
    path = out_dir / "report.json"
    if not path.exists():
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    report["_resume"] = True
    return report


def write_report(out_dir: Path, report: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")


def render_markdown(report: dict[str, Any]) -> str:
    refs = {r["id"]: r for r in report["covers"]}
    models = report["models"]
    lines = [
        "# Cover-prompt battery",
        "",
        f"started: {report['started']}",
        f"judge: {report['judge_model']}",
        "",
        "| model | " + " | ".join(f"#{r['id']}" for r in report["covers"]) + " | avg |",
        "|---" * (len(report["covers"]) + 2) + "|",
    ]
    for model in models:
        cells = []
        scores = []
        for ref in report["covers"]:
            entry = next(
                (e for e in report["results"] if e["model"] == model and e["cover_id"] == ref["id"] and e["scores"] is not None),
                None,
            )
            if entry is None:
                entry = next(
                    (e for e in report["results"] if e["model"] == model and e["cover_id"] == ref["id"]),
                    None,
                )
            if entry is None:
                cells.append("-")
            elif "error" in entry:
                cells.append("err")
            else:
                cells.append(str(entry["scores"]["overall"]))
                scores.append(entry["scores"]["overall"])
        avg = f"{sum(scores) / len(scores):.2f}" if scores else "-"
        lines.append(f"| {model} | " + " | ".join(cells) + f" | **{avg}** |")
    lines += ["", "## per-model dimension averages", ""]
    for model in models:
        entries = [e for e in report["results"] if e["model"] == model and e["scores"] is not None]
        if not entries:
            continue
        dims = {
            k: round(sum(e["scores"][k] for e in entries) / len(entries), 2)
            for k in ("fidelity", "specificity", "usability", "cover_fit", "overall")
        }
        lines.append(f"- {model}: {dims}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--covers", type=int, default=len(DEFAULT_COVER_IDS), help="number of covers (from the default diverse list)")
    parser.add_argument("--resume", type=str, default=None, help="output dir of an interrupted run")
    parser.add_argument("--judge", type=str, default=JUDGE_MODEL)
    parser.add_argument("--model", action="append", default=None, help="candidate model (repeatable; default: all)")
    args = parser.parse_args()

    api_key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))
    references = {r["id"]: r for r in json.loads(REFERENCES.read_text(encoding="utf-8"))}
    cover_ids = DEFAULT_COVER_IDS[: max(1, args.covers)]
    covers = [references[i] for i in cover_ids]
    models = args.model or CANDIDATE_MODELS

    out_dir = Path(args.resume) if args.resume else (
        ROOT / "eval-results" / f"cover-eval-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    )
    if args.resume:
        report = load_resume(out_dir)
        if report is None:
            raise SystemExit(f"no report.json in {out_dir}")
        print(f"resuming {out_dir}: {len(report['results'])} entries done", flush=True)
    else:
        report: dict[str, Any] = {
            "schema_version": 1,
            "started": datetime.now(UTC).isoformat(),
            "judge_model": args.judge,
            "models": models,
            "covers": covers,
            "results": [],
        }

    done = {(e["model"], e["cover_id"]) for e in report["results"] if e["scores"] is not None}
    total = len(models) * len(covers)
    for model in models:
        for ref in covers:
            if (model, ref["id"]) in done:
                continue
            label = f"{model.split('/')[-1]} x #{ref['id']}"
            print(f"{label}: writing...", flush=True)
            entry: dict[str, Any] = {"model": model, "cover_id": ref["id"], "ms": None, "prompt": None, "scores": None}
            try:
                started = perf_counter()
                raw = chat(api_key, model, WRITE_PROMPT.format(song=ref["song"], artist=ref["artist"], description=ref["description"]))
                entry["ms"] = round((perf_counter() - started) * 1000, 1)
                entry["prompt"] = strip_fences(raw)
            except Exception as exc:
                entry["error"] = f"write: {type(exc).__name__}: {str(exc)[:200]}"
                print(f"{label}: WRITE FAIL {entry['error']}", flush=True)
            if "error" not in entry:
                print(f"{label}: judging...", flush=True)
                img = (DATA / ref["coverFile"]).read_bytes()
                b64 = base64.b64encode(img).decode("ascii")
                try:
                    started = perf_counter()
                    raw = chat(
                        api_key,
                        args.judge,
                        JUDGE_PROMPT.format(
                            song=ref["song"], artist=ref["artist"],
                            description=ref["description"], prompt=entry["prompt"],
                        ),
                        image_b64=b64,
                    )
                    entry["ms"] = round((perf_counter() - started) * 1000, 1)
                    entry["scores"] = parse_judge(raw)
                except Exception as exc:
                    entry["error"] = f"judge: {type(exc).__name__}: {str(exc)[:200]}"
                    print(f"{label}: JUDGE FAIL {entry['error']}", flush=True)
            report["results"].append(entry)
            write_report(out_dir, report)
            got = f"overall={entry['scores']['overall']}" if entry["scores"] else entry.get("error", "")
            print(f"{label}: done ({len(report['results'])}/{total}) {got}", flush=True)

    report["finished"] = datetime.now(UTC).isoformat()
    write_report(out_dir, report)
    print(render_markdown(report))
    print(f"report: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
