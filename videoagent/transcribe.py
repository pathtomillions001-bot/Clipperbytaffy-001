"""
Transcription with faster-whisper (word-level timestamps).

fallback: if faster-whisper is unavailable, this module degrades to a stub so
the pipeline can still be exercised end-to-end (the plan/render stages can
work off scene detection + VLM only).
"""
from __future__ import annotations

from .utils import log


def transcribe(video_path: str, cfg: dict) -> dict:
    """Return {"segments": [{start, end, text, words: [...]}], "model": name}."""
    wcfg = cfg["whisper"]
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log("faster-whisper not installed — skipping transcription. "
            "Install with: pip install faster-whisper")
        return {"segments": [], "words": [], "model": "none"}

    log(f"Loading whisper model '{wcfg['model']}' (device={wcfg['device']}, "
        f"compute_type={wcfg['compute_type']})")
    model = WhisperModel(wcfg["model"], device=wcfg["device"],
                         compute_type=wcfg["compute_type"])

    log(f"Transcribing {video_path}")
    segments, info = model.transcribe(
        video_path,
        beam_size=wcfg.get("beam_size", 5),
        word_timestamps=True,
        vad_filter=True,
    )

    out_segments = []
    for seg in segments:
        out_segments.append({
            "start": round(seg.start, 2),
            "end": round(seg.end, 2),
            "text": seg.text.strip(),
            "words": [
                {"word": w.word.strip(), "start": round(w.start, 2), "end": round(w.end, 2)}
                for w in (seg.words or [])
            ],
        })

    log(f"Transcription done: {len(out_segments)} segments "
        f"({info.duration:.0f}s video)")
    return {"segments": out_segments, "words": [], "model": wcfg["model"]}
