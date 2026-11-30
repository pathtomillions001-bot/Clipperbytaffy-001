"""
TTS narration: synthesize voiceover audio locally.

Priority:
  1. kokoro-onnx (Kokoro-82M via onnxruntime, CPU-friendly, tiny) — pip install kokoro-onnx
  2. kokoro (original KPipeline implementation) — pip install kokoro
  3. edge-tts (free neural voices, needs internet) — pip install edge-tts
  4. Piper (pip install piper-tts) — offline fallback

Returns an audio file path, or None when no engine is available (the pipeline
then runs without narration).
"""
from __future__ import annotations

import wave
from pathlib import Path

from .utils import log, run_cmd, which

# kokoro-onnx model files (downloaded automatically to the workspace on first use)
_KOKORO_ONNX_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx"
_KOKORO_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin"


def _model_dir(cfg: dict) -> Path:
    d = Path(cfg.get("workspace", "workspace")) / "tts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _download(url: str, dest: Path) -> bool:
    """Download a file if missing. Returns True on success."""
    if dest.exists() and dest.stat().st_size > 0:
        return True
    log(f"Downloading {dest.name} ...")
    ok, _ = run_cmd(["curl", "-L", "-o", str(dest), url], timeout=900)
    if not ok and not (dest.exists() and dest.stat().st_size > 0):
        try:
            import urllib.request
            urllib.request.urlretrieve(url, str(dest))
            ok = True
        except Exception as e:
            log(f"Download failed: {e}")
    return ok


def _synthesize_kokoro_onnx(text: str, out_path: str, cfg: dict,
                            voice: str | None) -> str | None:
    from kokoro_onnx import Kokoro  # type: ignore
    d = _model_dir(cfg)
    model = d / "kokoro-v1.0.onnx"
    voices = d / "voices-v1.0.bin"
    if not _download(_KOKORO_ONNX_URL, model) or not _download(_KOKORO_VOICES_URL, voices):
        raise RuntimeError("kokoro-onnx model files unavailable")
    kokoro = Kokoro(str(model), str(voices))
    samples, sample_rate = kokoro.create(
        text, voice=voice or "af_sarah", speed=1.0, lang="en-us")
    wav = str(Path(out_path).with_suffix(".wav"))
    with wave.open(wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes((samples * 32767).astype("<i2").tobytes())
    if which("ffmpeg"):
        run_cmd(["ffmpeg", "-y", "-i", wav, "-c:a", "aac", "-b:a", "192k",
                 out_path], timeout=600)
    else:
        out_path = wav
    log(f"Narration -> {out_path}")
    return out_path


def synthesize(text: str, out_path: str, cfg: dict,
               voice: str | None = None) -> str | None:
    """Synthesize speech to out_path. Returns path or None."""
    tcfg = cfg["tts"]
    voice = voice or tcfg.get("voice")

    # --- 1. kokoro-onnx (preferred: CPU-friendly onnxruntime build) ---
    try:
        log(f"Synthesizing narration with Kokoro-onnx (voice={voice})")
        return _synthesize_kokoro_onnx(text, out_path, cfg, voice)
    except ImportError:
        log("kokoro-onnx not installed — trying other engines (pip install kokoro-onnx)")
    except Exception as e:
        log(f"Kokoro-onnx failed: {e}")

    # --- 2. kokoro (original) ---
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

    # --- 3. edge-tts ---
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

    # --- 4. Piper ---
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
        "Install kokoro-onnx: pip install kokoro-onnx")
    return None


def duration_of(audio_path: str) -> float:
    try:
        from .render import probe_video
        return probe_video(audio_path)["duration"]
    except Exception:
        return 0.0
