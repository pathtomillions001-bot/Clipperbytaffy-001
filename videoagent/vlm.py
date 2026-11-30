"""
Vision-language analysis of the video via Ollama (Qwen3-VL / Qwen2.5-VL).

Frames are sampled with FFmpeg, base64-encoded, and sent to Ollama's
OpenAI-compatible chat endpoint. The model returns structured JSON describing
scenes, topics, on-screen text and engagement notes.

If Ollama is unreachable, the analysis degrades gracefully (returns a stub
with a flag) so downstream stages can proceed from transcript + scenes.
"""
from __future__ import annotations

import base64
import json
import re
import tempfile
from pathlib import Path

from .utils import log

PROMPT = """You are a video analysis engine for an automated editing agent.
You are given frames sampled from a video (in chronological order).

Analyse the video and reply with ONLY a JSON object, no prose, no markdown
fences, with this exact schema:
{{
  "summary": "2-3 sentence summary of the video",
  "topics": ["topic", "topic"],
  "on_screen_text": ["text visible on screen, if any"],
  "scenes": [
    {{"time": <seconds, number>, "description": "what happens", "hook": "the single most engaging line/idea at this point", "emotion": "high|medium|low"}}
  ],
  "engagement_notes": "what makes this video engaging or not, 1-2 sentences"
}}
Times should be estimated from the frame positions. Provide up to 12 scenes.
"""


def _sample_frames(video_path: str, sample_fps: float, max_frames: int, scale: int) -> list[str]:
    """Extract up to max_frames PNGs (in time order) into a temp dir."""
    if not __import__("shutil").which("ffmpeg"):
        return []
    from .utils import run_cmd
    tmpdir = tempfile.mkdtemp(prefix="videoagent_frames_")
    cmd = [
        "ffmpeg", "-y", "-i", video_path,
        "-vf", f"fps={sample_fps},scale='min({scale},iw)':-2",
        "-frames:v", str(max_frames),
        "-q:v", "3",
        f"{tmpdir}/f_%03d.png",
    ]
    proc = run_cmd(cmd, timeout=3600)
    if proc.returncode != 0:
        log(f"Frame extraction failed: {proc.stderr[-500:]}")
        return []
    return sorted(str(p) for p in Path(tmpdir).glob("f_*.png"))


def _encode_frame(path: str) -> str:
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode()


def _call_ollama(cfg: dict, content: list[dict]) -> str | None:
    base = cfg["ollama"]["base_url"].rstrip("/")
    payload = {
        "model": cfg["ollama"]["vision_model"],
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.2,
        "stream": False,
    }
    try:
        import urllib.request
        req = urllib.request.Request(
            f"{base}/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=cfg["ollama"]["timeout"]) as resp:
            data = json.loads(resp.read().decode())
        return data["choices"][0]["message"]["content"]
    except Exception as e:
        log(f"Ollama vision call failed: {e}")
        return None


def _parse_json(text: str) -> dict:
    """Strip markdown fences and parse JSON defensively."""
    if not text:
        return {}
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.M)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return {}
    return {}


def analyze_with_vlm(video_path: str, cfg: dict) -> dict:
    """Return structured video analysis. Degrades gracefully if Ollama is down."""
    vcfg = cfg["vlm"]
    frames = _sample_frames(video_path, vcfg["sample_fps"], vcfg["max_frames"],
                            vcfg["frame_scale"])

    if not frames:
        return {"summary": "No frames extracted (ffmpeg missing or failed)",
                "available": False, "topics": [], "scenes": [], "on_screen_text": []}

    content: list[dict] = [{"type": "text", "text": PROMPT}]
    for f in frames:
        content.append({"type": "image_url",
                        "image_url": {"url": _encode_frame(f)}})

    log(f"Sending {len(frames)} frames to Ollama vision model "
        f"'{cfg['ollama']['vision_model']}'")
    raw = _call_ollama(cfg, content)
    if raw is None:
        return {"summary": "Ollama vision model unavailable — analysis skipped",
                "available": False, "topics": [], "scenes": [], "on_screen_text": []}

    result = _parse_json(raw)
    result.setdefault("available", True)
    log(f"VLM analysis complete: {len(result.get('scenes', []))} scenes, "
        f"topics={result.get('topics', [])}")
    return result
