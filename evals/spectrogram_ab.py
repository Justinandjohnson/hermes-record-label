"""Does a spectrogram PNG help the captioner? A/B/C eval.

Question: for one audio slice, does showing the model a log-mel spectrogram
image change caption quality? Three arms, same model, same prompt, only the
attachments differ:

  audio       text + WAV slice                     (production today = control)
  audio_spec  text + WAV slice + spectrogram PNG    (does the picture ADD?)
  spec_only   text + spectrogram PNG, no audio      (can the picture REPLACE? = IP win)

Two judging lanes, independent:
  1. Blind LLM-judge — a stronger model that HEARS the slice picks which of two
     captions better matches the audio (randomized A/B order to kill position
     bias). Matchups: audio vs audio_spec, audio vs spec_only.
  2. Blind human page — review.html plays each slice and shows the three
     captions unlabeled + shuffled for you to rank by ear. Ground truth.

Real calls, real audio. Nothing touches the live DB. Writes report.json,
review.html, and slice WAVs to eval-results/spectrogram-ab-<ts>/.

Run:
  python evals/spectrogram_ab.py --audio-file a.wav --audio-file b.flac
  python evals/spectrogram_ab.py --audio-dir "%APPDATA%/ai-record-label/inbox"
  python evals/spectrogram_ab.py --selftest        # offline, no network
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx
import librosa
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from audio_analysis.gemini_client import (  # noqa: E402
    DEFAULT_OPENROUTER_MODEL,
    _local_audio_grounding_note,
    _openrouter_key,
)
from audio_analysis.segment_analyzer import (  # noqa: E402
    _build_description_prompt,
    _detect_boundaries,
    _parse_described_segments,
)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_JUDGE_MODEL = "google/gemini-3.1-pro-preview"
SR = 22050

# Arm -> (send_audio, send_spectrogram)
ARMS: dict[str, tuple[bool, bool]] = {
    "audio": (True, False),
    "audio_spec": (True, True),
    "spec_only": (False, True),
}

# Matchups the judge runs: (control_arm, treatment_arm, question)
MATCHUPS = [
    ("audio", "audio_spec", "does the spectrogram ADD?"),
    ("audio", "spec_only", "can the spectrogram REPLACE audio?"),
]

_LOOP_WORDS = ("loop", "repeat", "repeating", "same as", "identical", "unchanged")


# ── Spectrogram render ──────────────────────────────────────────────────────


def render_mel_png(y: np.ndarray, sr: int) -> bytes:
    """Render a log-mel spectrogram (dB) to PNG bytes, axes labelled for scale.

    Axes are kept on purpose: time + mel-frequency ticks give the model a scale
    reference the raw pixels alone don't carry.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import librosa.display

    mel = librosa.feature.melspectrogram(y=y, sr=sr, n_mels=128, fmax=sr // 2)
    mel_db = librosa.power_to_db(mel, ref=np.max)

    fig, ax = plt.subplots(figsize=(7, 4), dpi=150)
    librosa.display.specshow(
        mel_db, sr=sr, x_axis="time", y_axis="mel", fmax=sr // 2, ax=ax, cmap="magma"
    )
    ax.set_title("log-mel (dB)")
    buf = BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


# ── Slice selection ─────────────────────────────────────────────────────────


def pick_slices(
    files: list[Path], max_slices: int, per_track: int
) -> list[dict[str, Any]]:
    """Detect real boundaries per file, take up to per_track slices each, until
    max_slices total. Each slice carries its file, index, and (start, end)."""
    slices: list[dict[str, Any]] = []
    for f in files:
        if len(slices) >= max_slices:
            break
        _dur, boundaries = _detect_boundaries(f)
        # spread picks across the track rather than taking the first N
        if len(boundaries) > per_track:
            step = len(boundaries) / per_track
            chosen = [boundaries[int(i * step)] for i in range(per_track)]
        else:
            chosen = boundaries
        for start, end in chosen:
            if len(slices) >= max_slices:
                break
            slices.append(
                {"file": f, "start": float(start), "end": float(end), "id": len(slices)}
            )
    return slices


def cut_slice(y_full: np.ndarray, sr: int, start: float, end: float) -> np.ndarray:
    return y_full[int(start * sr) : min(int(end * sr), len(y_full))]


def wav_bytes(y: np.ndarray, sr: int) -> bytes:
    buf = BytesIO()
    sf.write(buf, y, sr, subtype="PCM_16", format="WAV")
    return buf.getvalue()


# ── Model calls ─────────────────────────────────────────────────────────────


async def _post(payload: dict, key: str) -> str:
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://ai-record-label.local",
        "X-Title": "AI Record Label spectrogram A/B",
    }
    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post(OPENROUTER_URL, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    raw = body["choices"][0]["message"]["content"]
    if not raw:
        raise RuntimeError(f"empty response: {body}")
    return raw


async def caption_slice(
    *,
    audio: bytes,
    spec_png: bytes,
    start: float,
    end: float,
    send_audio: bool,
    send_spec: bool,
    model: str,
    key: str,
) -> tuple[dict[str, Any], float]:
    """Caption one slice under one arm. Returns (segment_dict, latency_ms).

    Uses the production per-segment prompt with a single boundary so every arm
    is scored against the exact prompt the pipeline ships.
    """
    prompt = _build_description_prompt([(start, end)])
    content: list[dict] = [{"type": "text", "text": prompt}]
    if send_spec:
        b64 = base64.b64encode(spec_png).decode("ascii")
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
        )
    if send_audio:
        b64 = base64.b64encode(audio).decode("ascii")
        content.append(
            {"type": "input_audio", "input_audio": {"data": b64, "format": "wav"}}
        )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.2,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
    }
    t0 = perf_counter()
    raw = await _post(payload, key)
    ms = round((perf_counter() - t0) * 1000, 1)
    seg = _parse_described_segments(raw, [(start, end)])[0]
    return seg, ms


_JUDGE_PROMPT = """\
You will hear a short music clip, then read two written descriptions of it.
Judge ONLY factual accuracy against the audio. Length and writing style do NOT
count — a longer or more detailed description is NOT automatically better.

Method: for each description, mentally count the claims that are actually
audible in the clip (correct) versus claims that are contradicted by or absent
from the clip (false). The winner is the description with more correct claims
and fewer false ones. If they are about equal on accuracy, answer "tie" — do
not break a tie on length or richness.

Description A:
{a}

Description B:
{b}

Return ONLY JSON:
{{"winner": "A" | "B" | "tie", "a_false_claims": <int>, "b_false_claims": <int>, "reason": "<one sentence naming the deciding claim>"}}
"""


def _seg_text(seg: dict[str, Any]) -> str:
    return (
        f"section={seg.get('section_label')}, energy={seg.get('energy')}, "
        f"mood={seg.get('mood')}, elements={seg.get('elements_present')}. "
        f"{seg.get('production_notes')}"
    )


async def judge_pair(
    *,
    audio: bytes,
    seg_a: dict[str, Any],
    seg_b: dict[str, Any],
    model: str,
    key: str,
) -> dict[str, Any]:
    """Blind pairwise judge. Caller randomizes which arm is A vs B."""
    prompt = _JUDGE_PROMPT.format(a=_seg_text(seg_a), b=_seg_text(seg_b))
    b64 = base64.b64encode(audio).decode("ascii")
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "input_audio", "input_audio": {"data": b64, "format": "wav"}},
                ],
            }
        ],
        "temperature": 0.0,
        "max_tokens": 400,
        "response_format": {"type": "json_object"},
    }
    raw = await _post(payload, key)
    stripped = raw.strip()
    if stripped.startswith("```"):
        stripped = "\n".join(stripped.splitlines()[1:-1]).strip()
    data = json.loads(stripped)
    w = str(data.get("winner", "tie")).strip().upper()
    return {
        "winner": w if w in {"A", "B"} else "TIE",
        "a_false_claims": data.get("a_false_claims"),
        "b_false_claims": data.get("b_false_claims"),
        "reason": data.get("reason", ""),
    }


# ── Objective backups ───────────────────────────────────────────────────────


def objective_metrics(seg: dict[str, Any], loop_truth: bool) -> dict[str, Any]:
    notes = (seg.get("production_notes") or "").lower()
    label = (seg.get("section_label") or "").lower()
    caption_says_loop = label == "loop" or any(w in notes for w in _LOOP_WORDS)
    return {
        "elements_count": len(seg.get("elements_present") or []),
        "notes_len": len(seg.get("production_notes") or ""),
        "loop_ground_truth": loop_truth,
        "loop_match": caption_says_loop == loop_truth,
    }


# ── Orchestration ───────────────────────────────────────────────────────────


async def run(
    slices: list[dict[str, Any]],
    out_dir: Path,
    *,
    model: str,
    judge_model: str,
    key: str,
) -> dict[str, Any]:
    # cache each file's full waveform + per-file loop ground truth
    wave_cache: dict[Path, np.ndarray] = {}
    loop_cache: dict[Path, bool] = {}
    for s in slices:
        f = s["file"]
        if f not in wave_cache:
            wave_cache[f], _ = librosa.load(str(f), sr=SR, mono=True)
            _note, loop_cache[f] = _local_audio_grounding_note(f)

    records: list[dict[str, Any]] = []
    # deterministic A/B ordering per slice (no Math.random): even id -> control is A
    for s in slices:
        y = cut_slice(wave_cache[s["file"]], SR, s["start"], s["end"])
        audio = wav_bytes(y, SR)
        spec = render_mel_png(y, SR)
        slice_wav = out_dir / f"slice_{s['id']:02d}.wav"
        slice_wav.write_bytes(audio)

        arms: dict[str, Any] = {}
        for arm, (send_audio, send_spec) in ARMS.items():
            try:
                seg, ms = await caption_slice(
                    audio=audio, spec_png=spec, start=s["start"], end=s["end"],
                    send_audio=send_audio, send_spec=send_spec, model=model, key=key,
                )
                arms[arm] = {
                    "caption": seg,
                    "latency_ms": ms,
                    "objective": objective_metrics(seg, loop_cache[s["file"]]),
                }
            except Exception as exc:  # noqa: BLE001 - one arm failing must not kill the run
                arms[arm] = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}

        judgments: list[dict[str, Any]] = []
        for control, treatment, question in MATCHUPS:
            if "caption" not in arms.get(control, {}) or "caption" not in arms.get(treatment, {}):
                continue
            # unbias position: control is slot A on even ids, slot B on odd
            control_is_a = s["id"] % 2 == 0
            slot_a, slot_b = (control, treatment) if control_is_a else (treatment, control)
            try:
                verdict = await judge_pair(
                    audio=audio,
                    seg_a=arms[slot_a]["caption"],
                    seg_b=arms[slot_b]["caption"],
                    model=judge_model, key=key,
                )
                winner_arm = (
                    slot_a if verdict["winner"] == "A"
                    else slot_b if verdict["winner"] == "B"
                    else "tie"
                )
            except Exception as exc:  # noqa: BLE001
                verdict = {"winner": "ERROR", "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}
                winner_arm = "error"
            judgments.append(
                {
                    "question": question, "control": control, "treatment": treatment,
                    "slot_a": slot_a, "slot_b": slot_b,
                    "raw_winner": verdict["winner"], "winner_arm": winner_arm,
                    "a_false_claims": verdict.get("a_false_claims"),
                    "b_false_claims": verdict.get("b_false_claims"),
                    "reason": verdict.get("reason", ""),
                }
            )

        records.append(
            {
                "id": s["id"], "file": s["file"].name,
                "start": round(s["start"], 2), "end": round(s["end"], 2),
                "slice_wav": slice_wav.name, "arms": arms, "judgments": judgments,
            }
        )
        print(f"  slice {s['id']:02d} ({s['file'].name} {s['start']:.1f}-{s['end']:.1f}s) done")

    return {"model": model, "judge_model": judge_model, "records": records,
            "aggregate": _aggregate(records)}


def _aggregate(records: list[dict[str, Any]]) -> dict[str, Any]:
    agg: dict[str, Any] = {"judge": {}, "objective": {}}
    for control, treatment, question in MATCHUPS:
        tally = {"control_wins": 0, "treatment_wins": 0, "tie": 0, "n": 0}
        for rec in records:
            for j in rec["judgments"]:
                if j["control"] == control and j["treatment"] == treatment:
                    if j["winner_arm"] == control:
                        tally["control_wins"] += 1
                    elif j["winner_arm"] == treatment:
                        tally["treatment_wins"] += 1
                    elif j["winner_arm"] == "tie":
                        tally["tie"] += 1
                    else:
                        continue
                    tally["n"] += 1
        rate = (tally["treatment_wins"] / tally["n"]) if tally["n"] else None
        agg["judge"][f"{treatment}_vs_{control}"] = {
            "question": question, **tally,
            "treatment_win_rate": round(rate, 3) if rate is not None else None,
        }
    for arm in ARMS:
        elems, notes, loops, lat = [], [], [], []
        for rec in records:
            a = rec["arms"].get(arm, {})
            if "objective" in a:
                elems.append(a["objective"]["elements_count"])
                notes.append(a["objective"]["notes_len"])
                loops.append(1 if a["objective"]["loop_match"] else 0)
            if "latency_ms" in a:
                lat.append(a["latency_ms"])
        agg["objective"][arm] = {
            "avg_elements": round(float(np.mean(elems)), 2) if elems else None,
            "avg_notes_len": round(float(np.mean(notes)), 1) if notes else None,
            "loop_accuracy": round(float(np.mean(loops)), 3) if loops else None,
            "median_latency_ms": round(float(np.median(lat)), 1) if lat else None,
            "n": len(elems),
        }

    # Length-bias guard: how often did the judge's winner == the longer caption?
    # ~0.5 = no detectable bias; near 1.0 = the judge may just prefer more words.
    winner_is_longer = 0
    decisive = 0
    for rec in records:
        lens = {
            a: len((rec["arms"][a].get("caption") or {}).get("production_notes") or "")
            for a in ARMS
            if "caption" in rec["arms"].get(a, {})
        }
        for j in rec["judgments"]:
            c, t, w = j["control"], j["treatment"], j["winner_arm"]
            if w in ("tie", "error") or c not in lens or t not in lens:
                continue
            longer = t if lens[t] > lens[c] else c
            decisive += 1
            winner_is_longer += int(w == longer)
    agg["length_bias"] = {
        "winner_is_longer": winner_is_longer,
        "decisive": decisive,
        "rate": round(winner_is_longer / decisive, 3) if decisive else None,
    }
    return agg


# ── Human review page ───────────────────────────────────────────────────────


def write_review_html(report: dict[str, Any], out_dir: Path) -> None:
    """Self-contained blind rater. Arms are shuffled + unlabeled per slice; the
    key is embedded so results decode after you rate. No network, no libs."""
    payload = []
    for rec in report["records"]:
        opts = []
        for arm in ARMS:
            a = rec["arms"].get(arm, {})
            if "caption" in a:
                opts.append({"arm": arm, "text": _seg_text(a["caption"])})
        # stable shuffle by id so reloads are consistent, without Math.random
        order = sorted(range(len(opts)), key=lambda i: (rec["id"] * 7 + i * 13) % 101)
        opts = [opts[i] for i in order]
        payload.append(
            {"id": rec["id"], "file": rec["file"], "wav": rec["slice_wav"],
             "start": rec["start"], "end": rec["end"], "options": opts}
        )
    data = json.dumps(payload)
    html = _REVIEW_TEMPLATE.replace("__DATA__", data)
    (out_dir / "review.html").write_text(html, encoding="utf-8")


_REVIEW_TEMPLATE = """<!doctype html><html><head><meta charset=utf-8>
<title>Spectrogram A/B — blind rating</title>
<style>
body{font:15px/1.5 system-ui;max-width:820px;margin:2rem auto;padding:0 1rem;background:#111;color:#eee}
.slice{border:1px solid #333;border-radius:10px;padding:1rem;margin:1rem 0;background:#1a1a1a}
audio{width:100%;margin:.5rem 0}
.opt{display:block;border:1px solid #333;border-radius:8px;padding:.6rem .8rem;margin:.4rem 0;cursor:pointer}
.opt:hover{border-color:#888}.opt.sel{border-color:#5cf;background:#12303a}
h2{margin:.2rem 0}button{font:inherit;padding:.5rem 1rem;border-radius:8px;border:0;background:#5cf;color:#012;cursor:pointer}
pre{white-space:pre-wrap;background:#0d0d0d;padding:1rem;border-radius:8px}
</style></head><body>
<h1>Which caption best matches what you hear?</h1>
<p>Play each slice, pick the option that most accurately + specifically describes it. Arms are hidden and shuffled.</p>
<div id=slices></div>
<button onclick=tally()>Show results</button>
<pre id=out></pre>
<script>
const DATA=__DATA__;const picks={};
const root=document.getElementById('slices');
DATA.forEach(s=>{
 const d=document.createElement('div');d.className='slice';
 d.innerHTML=`<h2>Slice ${s.id} — ${s.file} (${s.start}-${s.end}s)</h2>
 <audio controls src="${s.wav}"></audio>`;
 s.options.forEach((o,i)=>{
  const el=document.createElement('label');el.className='opt';el.textContent=o.text;
  el.onclick=()=>{picks[s.id]=o.arm;[...d.querySelectorAll('.opt')].forEach(x=>x.classList.remove('sel'));el.classList.add('sel');};
  d.appendChild(el);
 });
 root.appendChild(d);
});
function tally(){
 const c={};let n=0;
 for(const id in picks){c[picks[id]]=(c[picks[id]]||0)+1;n++;}
 let out=`Rated ${n}/${DATA.length} slices\\n\\n`;
 for(const arm of ['audio','audio_spec','spec_only'])out+=`${arm}: ${c[arm]||0} wins\\n`;
 document.getElementById('out').textContent=out;
}
</script></body></html>"""


# ── CLI ─────────────────────────────────────────────────────────────────────


def _selftest() -> int:
    """Offline: render + prompt + parse round-trip, no network."""
    t = np.linspace(0, 3, SR * 3, endpoint=False)
    y = (0.4 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    png = render_mel_png(y, SR)
    assert png[:8] == b"\x89PNG\r\n\x1a\n", "spectrogram is not a PNG"
    prompt = _build_description_prompt([(0.0, 3.0)])
    assert "1 segments" in prompt or "1 segment" in prompt or "segments" in prompt
    fake = json.dumps({"segments": [{
        "start_sec": 0.0, "end_sec": 3.0, "section_label": "loop", "energy": 5,
        "elements_present": ["sine"], "mood": "still", "production_notes": "same loop repeating",
        "standout": False, "standout_reason": None, "visual_anchor": "a test tone"}]})
    seg = _parse_described_segments(fake, [(0.0, 3.0)])[0]
    m = objective_metrics(seg, loop_truth=True)
    assert m["loop_match"] is True and m["elements_count"] == 1
    assert wav_bytes(y, SR)[:4] == b"RIFF"
    print("selftest OK: png render, prompt build, parse, objective metrics, wav encode")
    return 0


def _collect_files(args: argparse.Namespace) -> list[Path]:
    files: list[Path] = [Path(f).expanduser().resolve() for f in (args.audio_file or [])]
    if args.audio_dir:
        d = Path(os.path.expandvars(args.audio_dir)).expanduser()
        for ext in ("*.wav", "*.flac", "*.mp3", "*.aiff", "*.aif", "*.ogg"):
            files.extend(sorted(d.glob(ext)))
    # de-dup, keep order
    seen: set[Path] = set()
    uniq = [f for f in files if not (f in seen or seen.add(f))]
    return [f for f in uniq if f.exists()]


async def rejudge_report(report_path: Path, *, judge_model: str, key: str) -> dict[str, Any]:
    """Re-run only the judge over captions already stored in a report.json.

    Reuses the saved slice WAVs next to the report. Same A/B slot logic as run()
    so the only variable is the judge prompt. Rewrites judgments + aggregate.
    """
    report = json.loads(report_path.read_text(encoding="utf-8"))
    out_dir = report_path.parent
    for rec in report["records"]:
        audio = (out_dir / rec["slice_wav"]).read_bytes()
        new_j: list[dict[str, Any]] = []
        for control, treatment, question in MATCHUPS:
            if "caption" not in rec["arms"].get(control, {}) or "caption" not in rec["arms"].get(treatment, {}):
                continue
            control_is_a = rec["id"] % 2 == 0
            slot_a, slot_b = (control, treatment) if control_is_a else (treatment, control)
            try:
                verdict = await judge_pair(
                    audio=audio,
                    seg_a=rec["arms"][slot_a]["caption"],
                    seg_b=rec["arms"][slot_b]["caption"],
                    model=judge_model, key=key,
                )
                winner_arm = (
                    slot_a if verdict["winner"] == "A"
                    else slot_b if verdict["winner"] == "B"
                    else "tie"
                )
            except Exception as exc:  # noqa: BLE001
                verdict = {"winner": "ERROR", "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}
                winner_arm = "error"
            new_j.append({
                "question": question, "control": control, "treatment": treatment,
                "slot_a": slot_a, "slot_b": slot_b,
                "raw_winner": verdict["winner"], "winner_arm": winner_arm,
                "a_false_claims": verdict.get("a_false_claims"),
                "b_false_claims": verdict.get("b_false_claims"),
                "reason": verdict.get("reason", ""),
            })
        rec["judgments"] = new_j
        print(f"  re-judged slice {rec['id']:02d}")
    report["aggregate"] = _aggregate(report["records"])
    report["rejudged_with"] = judge_model
    return report


def _print_aggregate(agg: dict[str, Any]) -> None:
    print("\n=== JUDGE (treatment win-rate vs control) ===")
    for name, d in agg["judge"].items():
        print(f"  {name}: {d['treatment_win_rate']} ({d['treatment_wins']}W/{d['control_wins']}L/{d['tie']}T of {d['n']})  — {d['question']}")
    lb = agg.get("length_bias") or {}
    print(f"\n=== LENGTH-BIAS GUARD ===\n  winner==longer in "
          f"{lb.get('winner_is_longer')}/{lb.get('decisive')} decisive ({lb.get('rate')})  "
          f"(0.5=clean, ~1.0=verbosity bias)")
    print("\n=== OBJECTIVE (per arm) ===")
    for arm, d in agg["objective"].items():
        print(f"  {arm:11s} elems={d['avg_elements']} notes_len={d['avg_notes_len']} "
              f"loop_acc={d['loop_accuracy']} lat={d['median_latency_ms']}ms")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--audio-file", action="append", help="audio file (repeatable)")
    parser.add_argument("--audio-dir", help="directory to scan for audio files")
    parser.add_argument("--max-slices", type=int, default=15)
    parser.add_argument("--per-track", type=int, default=4)
    parser.add_argument("--model", default=DEFAULT_OPENROUTER_MODEL, help="captioner under test")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    parser.add_argument("--selftest", action="store_true", help="offline sanity check, no network")
    parser.add_argument("--rejudge", help="path to an existing report.json; re-score its captions with the current judge (no new caption calls)")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()

    if args.rejudge:
        key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))
        rp = Path(args.rejudge).expanduser().resolve()
        print(f"re-judging {rp} with {args.judge_model}")
        report = asyncio.run(rejudge_report(rp, judge_model=args.judge_model, key=key))
        out = rp.parent / "report_rejudged.json"
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        _print_aggregate(report["aggregate"])
        print(f"\nrejudged report: {out}")
        return 0

    files = _collect_files(args)
    if not files:
        raise SystemExit("no audio files — pass --audio-file / --audio-dir")

    slices = pick_slices(files, args.max_slices, args.per_track)
    if not slices:
        raise SystemExit("no slices detected in the given audio")
    print(f"{len(files)} file(s) -> {len(slices)} slices; model={args.model} judge={args.judge_model}")

    key = _openrouter_key(os.environ.get("OPENROUTER_API_KEY"))
    out_dir = ROOT / "eval-results" / f"spectrogram-ab-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    out_dir.mkdir(parents=True, exist_ok=False)

    report = asyncio.run(run(slices, out_dir, model=args.model, judge_model=args.judge_model, key=key))
    report["started_files"] = [str(f) for f in files]
    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    write_review_html(report, out_dir)

    _print_aggregate(report["aggregate"])
    print(f"\nreport: {out_dir / 'report.json'}\nblind human page: {out_dir / 'review.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
