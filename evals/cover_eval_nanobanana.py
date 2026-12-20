"""First pass: run the winning model's cover prompts through NanoBanana and judge the images.

Reads a completed cover-eval report, picks the top model by average overall
score, takes the first N covers, generates images with NanoBanana Pro, and has
the judge model score each generated image against the reference cover.

Usage:
  python evals/cover_eval_nanobanana.py --report <report dir> --covers 3
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from audio_analysis.gemini_client import _openrouter_key  # noqa: E402
from artwork.nano_banana_client import DEFAULT_MODEL, generate  # noqa: E402

JUDGE_MODEL = "google/gemini-3.7-flash"

JUDGE_PROMPT = (
    "You are judging an AI-generated album cover. The top image is the GENERATED "
    "cover; the bottom reference is the ORIGINAL cover it was meant to recreate.\n\n"
    "Song: {song} by {artist}\n\n"
    "Score 1-10 on each dimension:\n"
    "subject - does the generated cover show the same main subject(s)?\n"
    "composition - same layout, vantage, and arrangement of elements?\n"
    "palette - same dominant colors and lighting?\n"
    "style - same medium/look (photo vs illustration vs collage, era feel)?\n"
    "typography - same lettering content, placement, and style (0 if the "
    "reference has text the generation got wrong, 10 if none needed)?\n"
    "Reply with strict JSON only: "
    '{{"subject": n, "composition": n, "palette": n, "style": n, "typography": n, '
    '"overall": n, "note": "max 15 words"}}'
)


def chat(api_key: str, model: str, text: str, images_b64: list[str]) -> str:
    content: list[dict] = [{"type": "text", "text": text}]
    for b64 in images_b64:
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.2,
        "max_tokens": 1024,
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
    import time as _time

    delay = 10
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as exc:
            if attempt == 4 or exc.code not in (403, 429):
                raise
            _time.sleep(delay)
            delay = min(delay * 2, 90)


def parse_judge(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines)
    data = json.loads(text)
    out: dict[str, Any] = {}
    for key in ("subject", "composition", "palette", "style", "typography", "overall"):
        out[key] = max(0, min(10, int(data[key])))
    out["note"] = str(data.get("note", ""))[:200]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, help="cover-eval report dir")
    parser.add_argument("--covers", type=int, default=3)
    parser.add_argument("--model", default=DEFAULT_MODEL, help="nano banana model slug")
    args = parser.parse_args()

    api_key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))
    report = json.loads((Path(args.report) / "report.json").read_text(encoding="utf-8"))
    refs = {r["id"]: r for r in report["covers"]}

    # top model by average overall
    avgs: dict[str, list[int]] = {}
    for e in report["results"]:
        if e.get("scores"):
            avgs.setdefault(e["model"], []).append(e["scores"]["overall"])
    ranked = sorted(avgs, key=lambda m: sum(avgs[m]) / len(avgs[m]), reverse=True)
    top = ranked[0]
    print(f"top model: {top} (avg {sum(avgs[top]) / len(avgs[top]):.2f})", flush=True)

    cover_ids = [r["id"] for r in report["covers"]][: max(1, args.covers)]
    out_dir = ROOT / "eval-results" / f"cover-eval-nanobanana-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for cid in cover_ids:
        ref = refs[cid]
        entry = next(e for e in report["results"] if e["model"] == top and e["cover_id"] == cid and e.get("prompt"))
        print(f"#{cid} {ref['song']}: generating with {args.model}...", flush=True)

        async def gen() -> Path:
            image = await generate(
                entry["prompt"],
                output_dir=out_dir,
                label=f"cover{cid:03d}",
                model=args.model,
            )
            return image.file_path

        try:
            path = asyncio.run(gen())
        except Exception as exc:
            print(f"#{cid}: GENERATE FAIL {type(exc).__name__}: {str(exc)[:150]}", flush=True)
            results.append({"cover_id": cid, "model": top, "error": f"generate: {str(exc)[:200]}"})
            continue

        print(f"#{cid}: judging...", flush=True)
        gen_b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        ref_b64 = base64.b64encode((ROOT / "evals/cover_eval" / ref["coverFile"]).read_bytes()).decode("ascii")
        try:
            raw = chat(
                api_key,
                JUDGE_MODEL,
                JUDGE_PROMPT.format(song=ref["song"], artist=ref["artist"]),
                images_b64=[gen_b64, ref_b64],
            )
            scores = parse_judge(raw)
        except Exception as exc:
            print(f"#{cid}: JUDGE FAIL {type(exc).__name__}: {str(exc)[:150]}", flush=True)
            results.append({"cover_id": cid, "model": top, "image": str(path), "error": f"judge: {str(exc)[:200]}"})
            continue
        results.append(
            {
                "cover_id": cid,
                "song": ref["song"],
                "text_model": top,
                "nano_banana": args.model,
                "prompt": entry["prompt"],
                "image": str(path),
                "scores": scores,
            }
        )
        print(f"#{cid}: overall={scores['overall']} {scores['note']}", flush=True)
        (out_dir / "report.json").write_text(
            json.dumps(
                {"report": str(Path(args.report).resolve()), "text_model": top, "nano_banana": args.model, "results": results},
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    lines = [
        f"# NanoBanana first pass",
        "",
        f"text model: {top}",
        f"image model: {args.model}",
        f"judge: {JUDGE_MODEL}",
        "",
        "| cover | subject | composition | palette | style | typography | overall |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if "scores" in r:
            s = r["scores"]
            lines.append(
                f"| #{r['cover_id']} {r['song']} | {s['subject']} | {s['composition']} | "
                f"{s['palette']} | {s['style']} | {s['typography']} | **{s['overall']}** |"
            )
        else:
            lines.append(f"| #{r['cover_id']} | err: {r['error'][:60]} | | | | | |")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nreport: {out_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
