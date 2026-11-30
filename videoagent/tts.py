"""
TTS narration: synthesize voiceover audio locally.

Priority:
  1. Kokoro-82M (Apache 2.0, tiny, CPU-capable) — pip install kokoro
  2. edge-tts (free neural voices, needs internet) — pip install edge-tts
  3. Piper (pip install piper-tts) — offline fallback

Returns an audio file path, or None when no engine is available (the pipeline
then runs without narration).
"""
from __future__ import annotations

from pathlib import Path

from .utils import log, run_cmd, which


def synthesize(text: str, out_path: str, cfg: dict,
               voice: str | None = None) -> str | None:
    """Synthesize speech to out_path. Returns path or None."""
    tcfg = cfg["tts"]
    voice = voice or tcfg.get("voice")

    # --- 1. Kokoro ---
    try:
        from kokoro import KPipeline  # type: ignore
        log(f"Synthesizing narration with Kokoro (voice={voice})")
        pipe = KPipeline(lang_code=tcfg.get("lang_code", "a"))
        wav = str(Path(out_path).with_suffix(".wav"))
        pipe(text, voice=voice, output_path=wav)
        if which("ffmpeg"):
            run_cmd(["ffmpeg", "-y", "-i", wav, "-c:a", "aac", "-b:a", "192k",
                     out_path], timeout=600)
        else:
            out_path = wav
        log(f"Narration -> {out_path}")
        return out_path
    except ImportError:
        log("Kokoro not installed — trying fallbacks (pip install kokoro for best quality)")
    except Exception as e:
        log(f"Kokoro failed: {e}")

    # --- 2. edge-tts ---
    try:
        import asyncio
        import edge_tts  # type: ignore
        log(f"Synthesizing narration with edge-tts (voice={voice or 'default'})")
        async def _run():
            comm = edge_tts.Communicate(text, voice or "en-US-AriaNeural")
            await comm.save(out_path)
        asyncio.run(_run())
        log(f"Narration -> {out_path}")
        return out_path
    except ImportError:
        log("edge-tts not installed — trying Piper")
    except Exception as e:
        log(f"edge-tts failed: {e}")

    # --- 3. Piper ---
    try:
        from piper import PiperTTS  # type: ignore
        log("Synthesizing narration with Piper")
        tts = PiperTTS()
        tts.synthesize(text, out_path)
        log(f"Narration -> {out_path}")
        return out_path
    except Exception as e:
        log(f"Piper unavailable: {e}")

    log("No TTS engine available — narration skipped. "
        "Install kokoro: pip install kokoro")
    return None


def duration_of(audio_path: str) -> float:
    try:
        from .render import probe_video
        return probe_video(audio_path)["duration"]
    except Exception:
        return 0.0
