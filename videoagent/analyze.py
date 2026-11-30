"""
Analysis orchestrator: combines transcription, scene detection, VLM analysis
and a light audio-energy curve into one AnalysisResult saved as JSON.
"""
from __future__ import annotations

import array
import wave
from pathlib import Path

from .utils import log, now_stamp, save_json


def _audio_energy_curve(video_path: str, fps: float = 1.0) -> list[float]:
    """Per-second RMS energy of the audio track (0..1), pure stdlib.

    Extracts a mono 16 kHz WAV via ffmpeg, then computes RMS per second.
    Returns [] if anything fails (energy is optional).
    """
    import shutil
    if not shutil.which("ffmpeg"):
        return []
    from .utils import run_cmd
    import tempfile
    tmpdir = tempfile.mkdtemp(prefix="videoagent_audio_")
    wav = str(Path(tmpdir) / "audio.wav")
    proc = run_cmd(["ffmpeg", "-y", "-i", video_path, "-vn", "-ac", "1",
                    "-ar", "16000", "-f", "wav", wav], timeout=3600)
    if proc.returncode != 0:
        return []

    curve: list[float] = []
    try:
        with wave.open(wav, "rb") as w:
            rate = w.getframerate()
            frames_per_sec = int(rate / fps)
            total = w.getnframes()
            per_sec_bytes = frames_per_sec * w.getsampwidth() * w.getnchannels()
            max_rms = 32768.0
            pos = 0
            while pos < total:
                n = min(frames_per_sec, total - pos)
                data = w.readframes(n)
                samples = array.array("h")
                samples.frombytes(data)
                if len(samples) == 0:
                    break
                rms = (sum(s * s for s in samples) / len(samples)) ** 0.5 / max_rms
                curve.append(round(min(1.0, rms), 3))
                pos += n
    except Exception as e:
        log(f"Audio energy curve failed: {e}")
        return []
    log(f"Audio energy curve: {len(curve)} samples")
    return curve


def run_analysis(video_path: str, cfg: dict, workspace: dict) -> dict:
    """Run the full analysis stage. Returns and saves the AnalysisResult."""
    log(f"=== ANALYSIS: {video_path} ===")

    from .transcribe import transcribe
    from .scene_detect import detect_scenes
    from .vlm import analyze_with_vlm

    transcript = transcribe(video_path, cfg)
    scenes = detect_scenes(video_path, cfg)
    vlm = analyze_with_vlm(video_path, cfg)
    energy = _audio_energy_curve(video_path)

    result = {
        "source": video_path,
        "generated_at": now_stamp(),
        "transcript": transcript,
        "scenes": scenes,
        "vlm": vlm,
        "energy": energy,
    }

    out = save_json(result, f"{workspace['analysis']}/{now_stamp()}_analysis.json")
    log(f"Analysis saved -> {out}")
    return result
