"""Fetch reference cover art for the 200 iconic hits.

For each (song, artist) pair, queries the public iTunes Search API (no key,
read-only), picks the best title/artist match, downloads the 600x600 artwork,
and records ground-truth metadata (album, year, URLs) to covers_meta.json.
"""

from __future__ import annotations

import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.cover_list import COVER_SONGS  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent / "cover_eval"
COVER_DIR = OUT_DIR / "covers"
META_PATH = OUT_DIR / "covers_meta.json"
SEARCH_URL = "https://itunes.apple.com/search"
UA = {"User-Agent": "hermes-cover-eval/1.0"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _pick(song: str, artist: str, album_hint: str, results: list[dict]) -> dict | None:
    ns, na, nh = _norm(song), _norm(artist), _norm(album_hint)

    def artist_ok(r: dict) -> bool:
        a = _norm(r.get("artistName", ""))
        return a == na or a in na or na in a

    exact = [r for r in results if artist_ok(r) and _norm(r.get("trackName", "")) == ns]
    if exact:
        for r in exact:
            if nh and _norm(r.get("collectionName", "")) == nh:
                return r
        return exact[0]
    partial = [r for r in results if artist_ok(r) and ns and ns in _norm(r.get("trackName", ""))]
    if partial:
        for r in partial:
            if nh and _norm(r.get("collectionName", "")) == nh:
                return r
        return partial[0]
    album_hit = [r for r in results if nh and _norm(r.get("collectionName", "")) == nh]
    if album_hit:
        return album_hit[0]
    return None


def _search_with_retry(song: str, artist: str, tries: int = 4) -> list[dict]:
    params = urllib.parse.urlencode(
        {"term": f"{artist} {song}", "media": "music", "entity": "song", "limit": "10"}
    )
    url = f"{SEARCH_URL}?{params}"
    delay = 5
    for attempt in range(tries):
        try:
            data = json.loads(_get(url).decode("utf-8"))
            return data.get("results", [])
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429) and attempt < tries - 1:
                time.sleep(delay)
                delay *= 3
                continue
            raise
    raise RuntimeError("unreachable")


def _search_album(artist: str, album: str, tries: int = 3) -> list[dict]:
    params = urllib.parse.urlencode(
        {"term": f"{artist} {album}", "media": "music", "entity": "album", "limit": "5"}
    )
    url = f"{SEARCH_URL}?{params}"
    delay = 5
    for attempt in range(tries):
        try:
            data = json.loads(_get(url).decode("utf-8"))
            return data.get("results", [])
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429) and attempt < tries - 1:
                time.sleep(delay)
                delay *= 3
                continue
            raise
    raise RuntimeError("unreachable")


def _slug(s: str, n: int = 32) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n].rstrip("-") or "cover"


def _save(meta: list[dict]) -> None:
    with io.open(META_PATH, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)


def main() -> None:
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    meta: list[dict] = []
    if META_PATH.exists():
        meta = json.loads(io.open(META_PATH, encoding="utf-8").read())
    done_ids = {
        m["id"]
        for m in meta
        if (COVER_DIR / f"{m['cover_file'].split('/')[1]}").exists()
        and (COVER_DIR / f"{m['cover_file'].split('/')[1]}").stat().st_size > 10_000
    }
    if done_ids:
        print(f"resuming: {len(done_ids)} already fetched", flush=True)
    problems: list[str] = []
    for i, (song, artist, album_hint, year_hint) in enumerate(COVER_SONGS, start=1):
        cid = i
        fname = f"{cid:03d}_{_slug(artist)}-{_slug(song)}.jpg"
        fpath = COVER_DIR / fname
        if cid in done_ids:
            print(f"{i:03d} skip (already fetched)", flush=True)
            continue
        try:
            results = _search_with_retry(song, artist)
            pick = _pick(song, artist, album_hint, results)
            if pick is None:
                album_results = _search_album(artist, album_hint)
                for r in album_results:
                    if _norm(r.get("collectionName", "")) == _norm(album_hint):
                        pick = r
                        break
                if pick is None:
                    for r in album_results:
                        if _norm(r.get("artistName", "")) in _norm(artist) or _norm(artist) in _norm(r.get("artistName", "")):
                            pick = r
                            break
            if pick is None:
                problems.append(f"{i:03d} {artist} - {song}: NO MATCH")
                print(f"{i:03d} NOMATCH {artist} - {song}")
                continue
            art = pick.get("artworkUrl100", "")
            url600 = art.replace("100x100bb", "600x600bb") if art else ""
            if not url600:
                problems.append(f"{i:03d} {artist} - {song}: no artwork url")
                continue
            if not fpath.exists():
                time.sleep(0.2)
                fpath.write_bytes(_get(url600))
            album = pick.get("collectionName", "")
            released = pick.get("releaseDate", "")
            year = int(released[:4]) if released else None
            meta.append(
                {
                    "id": cid,
                    "song": song,
                    "artist": artist,
                    "album_hint": album_hint,
                    "album": album,
                    "year_hint": year_hint,
                    "year": year,
                    "cover_url": url600,
                    "cover_file": f"covers/{fname}",
                    "itunes_id": pick.get("trackId"),
                    "matched": _norm(pick.get("trackName", "")) == _norm(song),
                }
            )
            flag = "" if _norm(album) == _norm(album_hint) else f"  [album mismatch: {album}]"
            print(f"{i:03d} ok {artist} - {song} ({year or '?'}){flag}", flush=True)
            _save(meta)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            problems.append(f"{i:03d} {artist} - {song}: {type(exc).__name__}: {str(exc)[:120]}")
            print(f"{i:03d} FAIL {artist} - {song}: {exc}", flush=True)
        if i % 25 == 0:
            print(f"--- {i}/{len(COVER_SONGS)} done", flush=True)
        time.sleep(0.35)

    META_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(META_PATH, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    print(f"\nFetched {len(meta)}/{len(COVER_SONGS)} -> {META_PATH}")
    if problems:
        print(f"{len(problems)} problems:")
        for p in problems:
            print("  " + p)


if __name__ == "__main__":
    main()
