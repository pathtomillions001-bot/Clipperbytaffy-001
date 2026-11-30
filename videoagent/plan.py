"""
Planning: build an Edit Decision List (EDL) from an AnalysisResult.

Two modes:
  - "shorts": find the strongest self-contained 15-60s moments (hook-first),
    ranked by a composite engagement score, and return the top N clips.
  - "full":   remove dead air (low energy), filler words and retakes, and
    produce a timeline of kept segments for a full long-form edit.

All logic is pure Python (no heavy deps) so it is unit-testable anywhere.
"""
from __future__ import annotations

import re

FILLER = {
    "um", "uh", "er", "ah", "umm", "uhh", "erm", "hmm",
    "like", "you know", "basically", "actually", "literally",
    "sort of", "kind of", "i mean", "so basically",
}

STRONG_WORDS = re.compile(
    r"\b(secret|shocking|insane|crazy|ultimate|guaranteed|proves|exposed|"
    r"hack|mistake|danger|free|money|vs|versus|how|why|what if|exactly|"
    r"never|always|best|worst|huge|massive|steal|steal|deal|boom|wow)\b",
    re.I,
)


def count_fillers(text: str) -> int:
    words = re.findall(r"[a-z']+", text.lower())
    return sum(1 for w in words if w in FILLER)


def filler_ratio(text: str) -> float:
    words = re.findall(r"[a-z']+", text.lower())
    if not words:
        return 0.0
    return count_fillers(text) / len(words)


def hook_score(text: str) -> float:
    """Score the engagement strength of an opening line (0..1)."""
    if not text:
        return 0.0
    text = text.strip()
    score = 0.0
    if "?" in text:
        score += 0.3
    if STRONG_WORDS.search(text):
        score += 0.25
    words = re.findall(r"[a-z']+", text.lower())
    if 8 <= len(words) <= 30:
        score += 0.15
    elif len(words) < 5:
        score += 0.05
    if len(words) >= 10:
        score += 0.1
    score += min(0.2, len(words) * 0.01)
    return round(min(1.0, score), 3)


def mean_energy(energy: list[float], start: float, end: float) -> float:
    if not energy:
        return 0.5
    s = max(0, int(start))
    e = min(len(energy), int(end))
    if e <= s:
        return 0.5
    return round(sum(energy[s:e]) / (e - s), 3)


def _scene_stability(scenes: list[dict], start: float, end: float) -> float:
    """Fraction of the window covered by a single continuous scene."""
    if not scenes:
        return 0.5
    # Find scenes overlapping the window
    overlapping = [s for s in scenes if s["end"] > start and s["start"] < end]
    if not overlapping:
        return 0.5
    best = max(overlapping, key=lambda s: min(s["end"], end) - max(s["start"], start))
    cover = min(best["end"], end) - max(best["start"], start)
    span = end - start
    return round(cover / span, 3) if span > 0 else 0.5


def _is_sentence_start(segments: list[dict], idx: int) -> bool:
    if idx == 0:
        return True
    prev = segments[idx - 1].get("text", "").rstrip()
    return bool(re.search(r"[.!?]$", prev)) or idx == 0


def _build_candidates(transcript_segments: list[dict], energy: list[float],
                      scenes: list[dict], min_len: float, max_len: float) -> list[dict]:
    """Sliding candidate windows over transcript segments."""
    candidates: list[dict] = []
    n = len(transcript_segments)
    for i in range(n):
        # Skip windows not starting at a sentence boundary (hook-first rule)
        if not _is_sentence_start(transcript_segments, i):
            continue
        start = transcript_segments[i]["start"]
        words: list[str] = []
        end = start
        j = i
        while j < n and (end - start) < max_len:
            seg = transcript_segments[j]
            words.extend(re.findall(r"[A-Za-z']+", seg.get("text", "")))
            end = seg["end"]
            j += 1
            if end - start >= min_len and (end - start) <= max_len + 5:
                break
        dur = end - start
        if not (min_len <= dur <= max_len + 15):
            continue
        text = " ".join(words)
        candidates.append({
            "start": round(start, 2),
            "end": round(end, 2),
            "duration": round(dur, 2),
            "text": text,
            "hook": transcript_segments[i].get("text", "").strip(),
        })
    return candidates


def _score_candidate(c: dict, energy: list[float], scenes: list[dict]) -> dict:
    fillers = filler_ratio(c["text"])
    stability = _scene_stability(scenes, c["start"], c["end"])
    e_score = mean_energy(energy, c["start"], c["end"])
    h_score = hook_score(c["hook"])
    self_containment = 1.0 if 20 <= len(c["text"].split()) <= 220 else 0.5

    # Weighted composite (hook matters most for shorts)
    score = (0.35 * h_score + 0.30 * e_score + 0.20 * stability
             + 0.10 * self_containment - 0.30 * fillers)
    score = max(0.0, min(1.0, score))
    return {
        **c,
        "score": round(score, 3),
        "hook_score": h_score,
        "energy_score": e_score,
        "stability_score": stability,
        "filler_ratio": round(fillers, 3),
        "caption": c["hook"] if len(c["hook"]) > 2 else c["text"][:120],
    }


def build_shorts_edl(analysis: dict, cfg: dict) -> dict:
    scfg = cfg["shorts"]
    transcript = analysis.get("transcript", {}).get("segments", [])
    energy = analysis.get("energy", [])
    scenes = analysis.get("scenes", [])

    candidates = _build_candidates(transcript, energy, scenes,
                                   scfg["min_len"], scfg["max_len"])
    scored = [_score_candidate(c, energy, scenes) for c in candidates]
    scored.sort(key=lambda c: c["score"], reverse=True)

    # Avoid overlapping picks
    chosen: list[dict] = []
    for c in scored:
        if any(not (c["end"] < ch["start"] - 1 or c["start"] > ch["end"] + 1)
               for ch in chosen):
            continue
        chosen.append(c)
        if len(chosen) >= scfg["count"]:
            break

    chosen.sort(key=lambda c: c["start"])
    for i, c in enumerate(chosen):
        c["index"] = i + 1
    return {"mode": "shorts", "clips": chosen,
            "requested": scfg["count"], "total_candidates": len(scored)}


def build_full_edl(analysis: dict, cfg: dict) -> dict:
    fcfg = cfg["full"]
    segments = analysis.get("transcript", {}).get("segments", [])
    energy = analysis.get("energy", [])

    kept: list[dict] = []
    for seg in segments:
        text = seg.get("text", "").strip()
        if not text:
            continue
        f_ratio = filler_ratio(text)
        e = mean_energy(energy, seg["start"], seg["end"])
        keep = True
        if fcfg.get("remove_dead_air") and e < 0.05:
            keep = False
        if f_ratio > fcfg.get("max_filler_ratio", 0.12) and len(text.split()) < 12:
            keep = False
        if keep:
            kept.append({"start": seg["start"], "end": seg["end"], "text": text})

    # Merge adjacent kept segments (gap < 1.5s)
    merged: list[dict] = []
    for seg in kept:
        if merged and seg["start"] - merged[-1]["end"] < 1.5:
            merged[-1]["end"] = seg["end"]
            merged[-1]["text"] = (merged[-1]["text"] + " " + seg["text"]).strip()
        else:
            merged.append(dict(seg))

    return {"mode": "full", "segments": merged,
            "removed_dead_air": fcfg.get("remove_dead_air", True),
            "total_kept": len(merged)}


def build_edl(analysis: dict, mode: str, cfg: dict) -> dict:
    """Build the EDL for 'shorts' or 'full' mode."""
    if mode == "shorts":
        return build_shorts_edl(analysis, cfg)
    if mode == "full":
        return build_full_edl(analysis, cfg)
    raise ValueError(f"Unknown mode: {mode} (expected 'shorts' or 'full')")
