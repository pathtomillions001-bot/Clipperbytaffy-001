"""
Background music: local generation (MusicGen / ACE-Step) and mixing with
sidechain ducking so music sits under narration without drowning it out.

Mixing uses FFmpeg's sidechaincompress + amix:
  [music]volume[m]
  [m][narration]sidechaincompress=...[ducked]
  [narration][ducked]amix=inputs=2
"""
from __future__ import annotations

from pathlib import Path

from .utils import log, run_cmd, which


def generate_music(duration: float, prompt: str, cfg: dict,
                   out_path: str) -> str | None:
    """Generate background music locally. Returns path or None."""
    mcfg = cfg["music"]
    # --- Preferred: Meta MusicGen (audiocraft) ---
    try:
        from audiocraft.models import MusicGen  # type: ignore
        log(f"Generating music with MusicGen ({duration:.0f}s): {prompt}")
        model = MusicGen.get_pretrained("facebook/musicgen-small")
        model.set_generation_params(duration=min(duration, 30))
        wav = str(Path(out_path).with_suffix(".wav"))
        model.generate([prompt], [None], generate_mode="musicgen",
                       output_path=wav)
        if which("ffmpeg"):
            run_cmd(["ffmpeg", "-y", "-i", wav, "-t", str(duration),
                     "-c:a", "aac", "-b:a", "192k", out_path], timeout=1800)
        else:
            out_path = wav
        log(f"Music generated -> {out_path}")
        return out_path
    except ImportError:
        log("audiocraft (MusicGen) not installed — skipping music generation. "
            "Install with: pip install audiocraft")
    except Exception as e:
        log(f"MusicGen failed: {e}")

    # --- Fallback: ACE-Step (if installed) ---
    try:
        import acestep  # type: ignore
        log("Generating music with ACE-Step")
        # ACE-Step API varies; best-effort call
        out = acestep.generate(prompt=prompt, duration=min(duration, 60),
                               output_path=out_path)
        log(f"Music generated -> {out}")
        return out
    except Exception:
        log("ACE-Step not available — skipping music generation. "
            "Drop a royalty-free track in workspace/music/ and pass it with --music")
    return None


def _duck_filter(music_vol: float, narration_vol: float, ducking: bool,
                 mcfg: dict) -> str:
    if not ducking:
        return f"[1:a]volume={music_vol}[aout]"
    return (
        f"[1:a]volume={music_vol}[m];"
        f"[m][0:a]sidechaincompress=threshold={mcfg['threshold']}:"
        f"ratio={mcfg['ratio']}:attack={mcfg['attack']}:"
        f"release={mcfg['release']}:level_sc=1[duck];"
        f"[0:a][duck]amix=inputs=2:duration=first:dropout_transition=0[aout]"
    )


def mix_music(video_in: str, music_path: str, video_out: str,
              cfg: dict, ducking: bool = True) -> str:
    """Mix music under the video's audio with (optional) sidechain ducking."""
    if not which("ffmpeg"):
        raise RuntimeError("ffmpeg not found.")
    if not music_path or not Path(music_path).exists():
        raise RuntimeError(f"Music file not found: {music_path}")

    mcfg = cfg["music"]
    music_vol = mcfg.get("volume", 0.35)
    filter_graph = _duck_filter(music_vol, 1.0, ducking and mcfg.get("ducking", True), mcfg)

    cmd = [
        "ffmpeg", "-y",
        "-i", video_in,
        "-i", music_path,
        "-filter_complex", filter_graph,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k",
        "-t", _duration(video_in),
        "-movflags", "+faststart",
        video_out,
    ]
    proc = run_cmd(cmd, timeout=3600)
    if proc.returncode != 0:
        log(f"Music mix failed: {proc.stderr[-500:]}")
        raise RuntimeError("ffmpeg failed mixing music")
    log(f"Music mixed -> {video_out}")
    return video_out


def _duration(video_path: str) -> str:
    try:
        from .render import probe_video
        return f"{probe_video(video_path)['duration']:.2f}"
    except Exception:
        return "3600"
