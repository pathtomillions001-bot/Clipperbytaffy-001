"""
Reference-video library: fingerprint saved reference videos so the agent can
retrieve and imitate your own successful style.

Per reference we store:
  - metadata (name, path, duration, added_at)
  - visual style stats (mean brightness / contrast / saturation) from sampled
    frames (OpenCV, lazy)
  - transcript chunks + embeddings (Ollama embed model, e.g. nomic-embed-text)

Retrieval: embed a query -> cosine similarity over stored chunks -> top
reference videos. Falls back to keyword matching when embeddings are missing.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from .utils import log, now_stamp, run_cmd, which

EMBED_MODEL = "nomic-embed-text"


def _db_path(workspace: dict) -> str:
    return str(Path(workspace["root"]) / "references.db")


def _connect(workspace: dict) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(workspace))
    conn.execute(
        """CREATE TABLE IF NOT EXISTS refs (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               name TEXT, path TEXT, added_at TEXT, duration REAL, meta TEXT)""")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ref_chunks (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               ref_id INTEGER, chunk TEXT, embedding TEXT)""")
    conn.commit()
    return conn


def _embed(cfg: dict, text: str) -> list[float] | None:
    payload = {"model": cfg["ollama"].get("embed_model", EMBED_MODEL),
               "prompt": text}
    import urllib.request
    base = cfg["ollama"]["base_url"].rstrip("/")
    try:
        req = urllib.request.Request(
            f"{base}/api/embed",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode())
        return data["embedding"]
    except Exception as e:
        log(f"Embedding failed: {e}")
        return None


def _visual_stats(video_path: str, n: int = 8) -> dict | None:
    """Sample n frames and compute brightness/contrast/saturation (OpenCV)."""
    if not which("ffmpeg"):
        return None
    try:
        import cv2  # type: ignore
        import tempfile
    except ImportError:
        return None

    tmpdir = tempfile.mkdtemp(prefix="videoagent_refframes_")
    pattern = str(Path(tmpdir) / "f_%02d.png")
    proc = run_cmd(["ffmpeg", "-y", "-i", video_path, "-vf",
                    "select=not(mod(n,1000)),scale=320:-1", "-frames:v", str(n),
                    "-q:v", "4", pattern], timeout=600)
    if proc.returncode != 0:
        return None
    frames = sorted(Path(tmpdir).glob("f_*.png"))
    if not frames:
        return None
    stats = {"brightness": 0.0, "contrast": 0.0, "saturation": 0.0}
    for fp in frames:
        img = cv2.imread(str(fp))
        if img is None:
            continue
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        stats["brightness"] += float(img.mean())
        stats["contrast"] += float(img.std())
        stats["saturation"] += float(hsv[:, :, 1].mean())
    n_ok = max(1, len(frames))
    stats = {k: round(v / n_ok, 1) for k, v in stats.items()}
    return stats


def _chunk_text(text: str, size: int = 400) -> list[str]:
    text = " ".join(text.split())
    return [text[i:i + size] for i in range(0, len(text), size)] if text else []


def add_reference(video_path: str, name: str, cfg: dict, workspace: dict) -> dict:
    """Fingerprint a reference video and store it. Returns the stored record."""
    from .analyze import run_analysis

    log(f"Adding reference: {name}")
    analysis = run_analysis(video_path, cfg, workspace)
    segments = analysis.get("transcript", {}).get("segments", [])
    transcript_text = " ".join(s.get("text", "") for s in segments)

    visual = _visual_stats(video_path)
    duration = analysis["transcript"].get("duration") or 0.0
    meta = {
        "segments": len(segments),
        "visual": visual,
        "transcript_excerpt": transcript_text[:2000],
    }

    conn = _connect(workspace)
    cur = conn.execute(
        "INSERT INTO refs (name, path, added_at, duration, meta) VALUES (?,?,?,?,?)",
        (name, video_path, now_stamp(), duration, json.dumps(meta)))
    ref_id = cur.lastrowid

    chunks = _chunk_text(transcript_text)
    for chunk in chunks:
        emb = _embed(cfg, chunk)
        conn.execute("INSERT INTO ref_chunks (ref_id, chunk, embedding) VALUES (?,?,?)",
                     (ref_id, chunk, json.dumps(emb) if emb else ""))
    conn.commit()
    conn.close()
    log(f"Reference '{name}' stored (id={ref_id}, chunks={len(chunks)})")
    return {"id": ref_id, "name": name, "path": video_path,
            "visual": visual, "chunks": len(chunks)}


def list_references(workspace: dict) -> list[dict]:
    conn = _connect(workspace)
    rows = conn.execute("SELECT id, name, path, added_at, duration FROM refs ORDER BY id").fetchall()
    conn.close()
    return [{"id": r[0], "name": r[1], "path": r[2], "added_at": r[3], "duration": r[4]}
            for r in rows]


def search_references(query: str, cfg: dict, workspace: dict,
                      top_k: int = 3) -> list[dict]:
    """Return the top_k most relevant reference videos for a query."""
    conn = _connect(workspace)
    refs = conn.execute("SELECT id, name, path, added_at, duration FROM refs").fetchall()
    if not refs:
        conn.close()
        return []

    q_emb = _embed(cfg, query)
    scored: list[tuple[float, dict]] = []
    for r in refs:
        ref_id, name, path, added, duration = r
        chunks = conn.execute(
            "SELECT chunk, embedding FROM ref_chunks WHERE ref_id=?", (ref_id,)).fetchall()
        best = 0.0
        if q_emb and chunks:
            for chunk, emb_json in chunks:
                try:
                    emb = json.loads(emb_json)
                    if emb:
                        best = max(best, _cosine(q_emb, emb))
                except (json.JSONDecodeError, TypeError):
                    continue
        if best == 0.0 and chunks:
            # keyword fallback
            joined = " ".join(c for c, _ in chunks).lower()
            q = query.lower()
            best = sum(1 for w in q.split() if w in joined) / max(1, len(q.split()))
        scored.append((best, {"id": ref_id, "name": name, "path": path,
                              "added_at": added, "duration": duration,
                              "score": round(best, 3)}))
    conn.close()
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:top_k] if s["score"] > 0]


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def reference_style_profile(workspace: dict) -> dict:
    """Aggregate a style profile from all stored references."""
    conn = _connect(workspace)
    refs = conn.execute("SELECT id, name, meta, duration FROM refs").fetchall()
    conn.close()
    if not refs:
        return {}

    visuals = []
    durations = []
    for _, _, meta_json, duration in refs:
        try:
            meta = json.loads(meta_json)
            if meta.get("visual"):
                visuals.append(meta["visual"])
            if duration and duration > 0:
                durations.append(duration)
        except json.JSONDecodeError:
            continue

    profile: dict = {"reference_count": len(refs)}
    if visuals:
        profile["grade_hints"] = {
            "brightness": round(sum(v["brightness"] for v in visuals) / len(visuals), 1),
            "contrast": round(sum(v["contrast"] for v in visuals) / len(visuals), 1),
            "saturation": round(sum(v["saturation"] for v in visuals) / len(visuals), 1),
        }
    if durations:
        profile["typical_duration"] = {
            "min": min(durations),
            "max": max(durations),
            "mean": round(sum(durations) / len(durations), 1),
        }
    return profile
