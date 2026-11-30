"""
Explainer videos: agent-generated motion-graphics explainers with Manim
Community Edition.

The agent builds a Manim scene (title -> key points -> conclusion) from a
topic/script, renders it with the `manim` CLI, synthesizes narration with TTS,
and muxes narration + captions into a finished explainer video.

Manim is NOT a pip-installable convenience: install it separately
(`pip install manim` + system ffmpeg/LaTeX optional). If manim is missing,
the command fails with a clear message.
"""
from __future__ import annotations

import shlex
from pathlib import Path

from .utils import log, now_stamp, run_cmd, which

SCENE_TEMPLATE = '''"""Auto-generated Manim explainer scene by videoagent."""
from manim import *

TOPIC = {topic!r}
POINTS = {points!r}


class ExplainerScene(Scene):
    def construct(self):
        self.camera.background_color = "#1a1a1a"
        title = Text(TOPIC, font_size=44, color=WHITE)
        self.play(Write(title), run_time=2)
        self.wait(1.5)
        self.play(FadeOut(title))

        for point in POINTS:
            text = Text(point, font_size=34, color="#9fe7ff")
            self.play(Write(text), run_time=2)
            self.wait(1.5)
            self.play(FadeOut(text))

        end = Text("Thanks for watching", font_size=40, color=WHITE)
        self.play(Write(end), run_time=2)
        self.wait(1.5)
'''


def manim_available() -> bool:
    return which("manim") is not None


def build_manim_scene(topic: str, points: list[str], out_dir: str) -> str:
    """Write a Manim scene .py file. Returns its path."""
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    scene_py = str(Path(out_dir) / f"explainer_scene_{now_stamp()}.py")
    content = SCENE_TEMPLATE.format(topic=topic, points=points or [topic])
    with open(scene_py, "w", encoding="utf-8") as f:
        f.write(content)
    log(f"Manim scene written -> {scene_py}")
    return scene_py


def _render_manim(scene_py: str, out_mp4: str, quality: str = "m") -> bool:
    """Render the scene with the manim CLI."""
    if not manim_available():
        log("manim not found — install with: pip install manim (+ ffmpeg)")
        return False
    media_dir = str(Path(out_mp4).parent / "media")
    cmd = ["manim", f"-q{quality}", "--media_dir", media_dir,
           scene_py, "ExplainerScene", "-o", out_mp4]
    log(f"Rendering Manim scene: {' '.join(shlex.quote(c) for c in cmd)}")
    proc = run_cmd(cmd, timeout=7200)
    if proc.returncode != 0:
        log(f"Manim render failed: {proc.stderr[-800:]}")
        return False
    return Path(out_mp4).exists()


def _narration_audio(narration_lines: list[str], out_mp3: str, cfg: dict) -> str | None:
    from .tts import synthesize
    text = " ".join(narration_lines)
    return synthesize(text, out_mp3, cfg)


def _caption_ass(narration_lines: list[str], total_dur: float, cfg: dict) -> str:
    from .render import build_ass
    from .utils import seconds_to_ts
    ccfg = cfg["captions"]
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\nWrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{ccfg['font']},{ccfg['font_size']},{ccfg['primary_color']},&H000000FF,"
        f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{ccfg['outline']},{ccfg['shadow']},2,60,60,60,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    per = total_dur / max(1, len(narration_lines))
    events = []
    for i, line in enumerate(narration_lines):
        s = i * per
        e = min(total_dur, s + per)
        escaped = line.replace("\n", "\\N")
        events.append(f"Dialogue: 0,{seconds_to_ts(s)},{seconds_to_ts(e)},"
                      f"Default,,0,0,0,,{escaped}\n")
    return header + "".join(events)


def render_explainer(topic: str, points: list[str], cfg: dict, workspace: dict,
                     narration_lines: list[str] | None = None) -> str | None:
    """Full explainer pipeline: Manim render -> TTS -> mux + captions."""
    if not manim_available():
        log("Explainer needs manim: pip install manim (requires ffmpeg)")
        return None

    out_dir = str(Path(workspace["root"]) / "explainers")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    narration_lines = narration_lines or points or [topic]

    # 1. Manim scene -> silent video
    scene_py = build_manim_scene(topic, points, out_dir)
    video_mp4 = str(Path(out_dir) / f"explainer_{now_stamp()}.mp4")
    if not _render_manim(scene_py, video_mp4):
        return None
    log(f"Manim video -> {video_mp4}")

    # 2. Narration audio (TTS)
    narration_mp3 = str(Path(out_dir) / f"narration_{now_stamp()}.mp3")
    narration_path = _narration_audio(narration_lines, narration_mp3, cfg)

    # 3. Mux narration + captions
    if not which("ffmpeg"):
        log("ffmpeg missing — returning silent explainer video")
        return video_mp4

    from .render import probe_video
    total = probe_video(video_mp4)["duration"]
    if narration_path:
        total = max(total, _narration_duration(narration_path))

    ass = _caption_ass(narration_lines, total, cfg)
    ass_path = str(Path(out_dir) / f"captions_{now_stamp()}.ass")
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(ass)

    final = str(Path(out_dir) / f"explainer_final_{now_stamp()}.mp4")
    if narration_path:
        cmd = [
            "ffmpeg", "-y", "-i", video_mp4, "-i", narration_path,
            "-vf", f"subtitles='{ass_path}'",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", cfg["render"]["preset"],
            "-crf", str(cfg["render"]["crf"]),
            "-c:a", "aac", "-b:a", "192k", "-shortest",
            "-movflags", "+faststart", final,
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-i", video_mp4,
            "-vf", f"subtitles='{ass_path}'",
            "-c:v", "libx264", "-preset", cfg["render"]["preset"],
            "-crf", str(cfg["render"]["crf"]),
            "-c:a", "aac", "-b:a", "192k", "-shortest",
            "-movflags", "+faststart", final,
        ]
    proc = run_cmd(cmd, timeout=3600)
    if proc.returncode != 0:
        log(f"Explainer mux failed: {proc.stderr[-500:]}")
        return None
    log(f"Explainer video -> {final}")
    return final


def _narration_duration(path: str) -> float:
    try:
        from .render import probe_video
        return probe_video(path)["duration"]
    except Exception:
        return 0.0
