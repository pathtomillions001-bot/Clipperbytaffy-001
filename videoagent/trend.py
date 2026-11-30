"""
Trend research: find what is capable of trending in a niche and turn it into
a structured "trend profile" that the planner can use.

Data sources (all local-friendly):
  1. yt-dlp keyword search  - no API key, structured metadata per result
  2. YouTube Data API v3    - free API key (env YOUTUBE_API_KEY) for the
                              official trending charts; optional

The profile is produced by the local Qwen model via Ollama and cached as JSON
in workspace/trends/ so repeated runs are fast and work offline afterwards.
"""
from __future__ import annotations

import json
import os
import re
import time

from .utils import log, now_stamp, run_cmd, save_json, which


def _yt_dlp_available() -> bool:
    return which("yt-dlp") is not None


def search_youtube(query: str, count: int = 15, region: str | None = None) -> list[dict]:
    """Search YouTube via yt-dlp. Returns list of metadata dicts."""
    if not _yt_dlp_available():
        log("yt-dlp not available — cannot search YouTube")
        return []
    cmd = ["yt-dlp", f"ytsearch{count}:{query}", "--dump-json",
           "--flat-playlist", "--no-warnings", "--no-playlist"]
    proc = run_cmd(cmd, timeout=600)
    results: list[dict] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        results.append({
            "title": d.get("title", ""),
            "url": d.get("url") or d.get("webpage_url", ""),
            "channel": d.get("channel") or d.get("uploader", ""),
            "view_count": int(d.get("view_count") or 0),
            "duration": int(d.get("duration") or 0),
            "upload_date": d.get("upload_date", ""),
            "description": (d.get("description") or "")[:500],
        })
    if region:
        results = [r for r in results if region.lower() in r["channel"].lower()]
    log(f"yt-dlp search '{query}': {len(results)} results")
    return results


def fetch_trending(region: str = "KE", category: str = "all", max_results: int = 50) -> list[dict]:
    """Fetch the official trending chart via YouTube Data API v3.

    Requires env YOUTUBE_API_KEY (free from Google Cloud Console). Returns []
    gracefully when no key is configured.
    """
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if not key:
        log("YOUTUBE_API_KEY not set — skipping YouTube Data API trending")
        return []
    import urllib.request
    url = ("https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics"
           f"&chart=mostPopular&regionCode={region}&maxResults={max_results}&key={key}")
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        log(f"YouTube Data API failed: {e}")
        return []
    results = []
    for v in data.get("items", []):
        if v["id"].startswith(("UC", "UU", "PL")):
            continue
        stats = v.get("statistics", {})
        snip = v.get("snippet", {})
        results.append({
            "title": snip.get("title", ""),
            "url": f"https://www.youtube.com/watch?v={v['id']}",
            "channel": snip.get("channelTitle", ""),
            "view_count": int(stats.get("viewCount") or 0),
            "duration": 0,  # requires an extra contents call; left for Phase 2+
            "upload_date": snip.get("publishedAt", "")[:10],
            "description": (snip.get("description") or "")[:500],
        })
    log(f"YouTube Data API trending ({region}): {len(results)} results")
    return results


TREND_PROMPT = """You are a short-form and long-form video strategy analyst.
Below are recent videos from a niche, with view counts. Analyse what is
capable of trending and reply with ONLY a JSON object, no prose, no markdown
fences, with this exact schema:
{{
  "topics": ["topics that dominate this niche"],
  "hook_formulas": [
    {{"name": "Formula name", "pattern": "how the hook is built",
     "examples": ["example hook line"]}}
  ],
  "caption_styles": ["caption style descriptions", "e.g. bold kinetic, minimal lower-third"],
  "duration_range": [<min_seconds>, <max_seconds>],
  "recommended_clip_length": [<min_seconds>, <max_seconds>],
  "pacing_notes": "what pacing works",
  "engagement_notes": "what makes these videos engage",
  "summarized_style": "one paragraph style summary"
}}
Be concrete. Base recommendations on the durations and titles you see.

VIDEO LIST:
{videos}
"""


def _llm_json(cfg: dict, prompt: str) -> dict:
    payload = {
        "model": cfg["ollama"]["llm_model"],
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "stream": False,
    }
    import urllib.request
    base = cfg["ollama"]["base_url"].rstrip("/")
    try:
        req = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=cfg["ollama"]["timeout"]) as resp:
            data = json.loads(resp.read().decode())
        text = data["choices"][0]["message"]["content"]
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M)
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0)) if m else {}
    except Exception as e:
        log(f"Ollama trend analysis failed: {e}")
        return {}


def _heuristic_fallback(videos: list[dict]) -> dict:
    """Degrade gracefully without Ollama: derive basic stats from metadata."""
    durations = [v["duration"] for v in videos if v.get("duration") and v["duration"] > 0]
    if durations:
        lo, hi = min(durations), max(durations)
        recommended = [min(60, lo) if lo > 300 else 15, min(120, hi) if hi < 600 else 60]
        recommended = [15, 60] if not (15 <= recommended[0] < recommended[1] <= 180) else recommended
    else:
        lo, hi, recommended = 15, 60, [15, 60]
    return {
        "topics": [],
        "hook_formulas": [],
        "caption_styles": ["bold kinetic"],
        "duration_range": [lo, hi],
        "recommended_clip_length": recommended,
        "pacing_notes": "heuristic fallback (Ollama unavailable)",
        "engagement_notes": "based on view-count distribution only",
        "summarized_style": "heuristic fallback profile",
    }


def build_trend_profile(name: str, queries: list[str], cfg: dict,
                        workspace: dict, region: str = "KE") -> dict:
    """Build (or refresh) a trend profile. Saves to workspace/trends/."""
    trends_dir = str(workspace["root"]) + "/trends"
    import os as _os
    _os.makedirs(trends_dir, exist_ok=True)

    all_videos: list[dict] = []
    seen_urls: set[str] = set()
    for q in queries:
        for v in search_youtube(q, count=15):
            if v["url"] not in seen_urls:
                seen_urls.add(v["url"])
                all_videos.append(v)
    for v in fetch_trending(region=region):
        if v["url"] not in seen_urls:
            seen_urls.add(v["url"])
            all_videos.append(v)

    if not all_videos:
        log("No trend data found — saving heuristic-only profile")
        profile = _heuristic_fallback([])
    else:
        listing = "\n".join(
            f"- {v['title']} | views: {v['view_count']} | duration: {v['duration']}s "
            f"| channel: {v['channel']}"
            for v in all_videos[:60]
        )
        profile = _llm_json(cfg, TREND_PROMPT.format(videos=listing))
        if not profile:
            profile = _heuristic_fallback(all_videos)

    profile = {
        "name": name,
        "generated_at": now_stamp(),
        "queries": queries,
        "region": region,
        "videos_analyzed": len(all_videos),
        "top_videos": sorted(all_videos, key=lambda v: -v["view_count"])[:10],
        **profile,
    }
    save_json(profile, f"{trends_dir}/{name}.json")
    log(f"Trend profile '{name}' saved -> {trends_dir}/{name}.json "
        f"({len(all_videos)} videos)")
    return profile


def load_trend_profile(name: str, workspace: dict) -> dict | None:
    trends_dir = str(workspace["root"]) + "/trends"
    path = f"{trends_dir}/{name}.json"
    import os
    if os.path.exists(path):
        from .utils import load_json
        log(f"Loaded trend profile '{name}' from cache")
        return load_json(path)
    log(f"Trend profile '{name}' not found in {trends_dir}")
    return None
