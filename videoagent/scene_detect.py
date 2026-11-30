"""
Scene boundary detection.

Primary: PySceneDetect (ContentDetector).
Fallback: FFmpeg's scene filter (select='gt(scene,thr)',showinfo) so the
pipeline still works without PySceneDetect installed.

Supports both the new scenedetect 0.7.x API (detect + ContentDetector) and
the legacy 0.6.x API (SceneManager + VideoManager).
"""
from __future__ import annotations

import re

from .utils import log, run_cmd, which


def _ffmpeg_scenes(video_path: str, threshold: float) -> list[dict]:
    if not which("ffmpeg"):
        log("ffmpeg not available — skipping scene detection fallback")
        return []
    proc = run_cmd(
        ["ffmpeg", "-i", video_path,
         "-vf", f"select='gt(scene,{threshold})',showinfo",
         "-f", "null", "-"],
        timeout=3600,
    )
    times: list[float] = []
    for line in proc.stderr.splitlines():
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            times.append(float(m.group(1)))
    scenes = []
    prev = 0.0
    for t in times:
        if t - prev >= 0.4:
            scenes.append({"start": round(prev, 2), "end": round(t, 2)})
            prev = t
    if prev > 0:
        scenes[-1]["end"] = scenes[-1]["start"] + 1.0 if not scenes else scenes[-1]["end"]
    log(f"FFmpeg scene detection: {len(scenes)} scenes")
    return scenes


def _detect_scenes_v07(video_path: str, cfg: dict) -> list[dict]:
    """New scenedetect 0.7.x API: detect(path, ContentDetector)."""
    from scenedetect import detect, ContentDetector  # type: ignore

    scfg = cfg["scene"]
    detector = ContentDetector(threshold=scfg["threshold"],
                               min_scene_len=scfg["min_scene_len"])
    scene_list = detect(video_path, detector)
    scenes = []
    for start, end in scene_list:
        # 0.7.x: FrameTimecode exposes .seconds; fall back to get_seconds() for safety
        s = start.seconds if hasattr(start, "seconds") else start.get_seconds()
        e = end.seconds if hasattr(end, "seconds") else end.get_seconds()
        scenes.append({"start": round(s, 2), "end": round(e, 2)})
    log(f"PySceneDetect: {len(scenes)} scenes")
    return scenes


def _detect_scenes_legacy(video_path: str, cfg: dict) -> list[dict]:
    """Legacy scenedetect 0.6.x API: SceneManager + VideoManager."""
    from scenedetect import SceneManager  # type: ignore
    from scenedetect.video_manager import VideoManager  # type: ignore
    from scenedetect.detectors import ContentDetector  # type: ignore

    scfg = cfg["scene"]
    video = VideoManager([video_path])
    sm = SceneManager()
    sm.add_detector(ContentDetector(threshold=scfg["threshold"],
                                    min_scene_len=scfg["min_scene_len"]))
    video.start()
    sm.detect_scenes(frame_source=video)
    scene_list = sm.get_scene_list()
    video.stop()

    scenes = [{"start": round(s.get_start_time().total_seconds(), 2),
               "end": round(s.get_end_time().total_seconds(), 2)}
              for s in scene_list]
    log(f"PySceneDetect: {len(scenes)} scenes")
    return scenes


def detect_scenes(video_path: str, cfg: dict) -> list[dict]:
    """Return list of {"start": sec, "end": sec} scene windows."""
    try:
        import scenedetect  # type: ignore  # noqa: F401
    except ImportError:
        log("PySceneDetect not installed — using FFmpeg fallback "
            "(install with: pip install scenedetect)")
        return _ffmpeg_scenes(video_path, cfg["scene"]["threshold"])

    # Try the new 0.7.x API first, then the legacy API
    try:
        return _detect_scenes_v07(video_path, cfg)
    except (ImportError, TypeError, AttributeError):
        try:
            return _detect_scenes_legacy(video_path, cfg)
        except Exception as e:
            log(f"PySceneDetect API error ({e}) — using FFmpeg fallback")
            return _ffmpeg_scenes(video_path, cfg["scene"]["threshold"])
