"""
Scene boundary detection.

Primary: PySceneDetect (DetectContent).
Fallback: FFmpeg's scene filter (select='gt(scene,thr)',showinfo) so the
pipeline still works without PySceneDetect installed.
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


def detect_scenes(video_path: str, cfg: dict) -> list[dict]:
    """Return list of {"start": sec, "end": sec} scene windows."""
    scfg = cfg["scene"]
    threshold = scfg["threshold"]

    try:
        from scenedetect import SceneManager
        from scenedetect.video_manager import VideoManager
    except ImportError:
        log("PySceneDetect not installed — using FFmpeg fallback "
            "(install with: pip install scenedetect)")
        return _ffmpeg_scenes(video_path, threshold)

    video = VideoManager([video_path])
    sm = SceneManager()
    sm.add_detector(
        __import__("scenedetect.detectors", fromlist=["ContentDetector"]).ContentDetector(
            threshold=threshold, min_scene_len=scfg["min_scene_len"])
    )
    video.start()
    sm.detect_scenes(frame_source=video)
    scene_list = sm.get_scene_list()
    video.stop()

    scenes = [{"start": round(s.get_start_time().total_seconds(), 2),
               "end": round(s.get_end_time().total_seconds(), 2)}
              for s in scene_list]
    log(f"PySceneDetect: {len(scenes)} scenes")
    return scenes
