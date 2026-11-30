"""
Rendering: turn an EDL into finished videos with FFmpeg.

Capabilities:
  - precise clip cutting (input seek + re-encode = frame-accurate)
  - face-tracked 9:16 reframing (OpenCV Haar cascade keyframes -> ffmpeg
    piecewise-constant crop expression; center fallback)
  - kinetic-style captions burned in (ASS via libass)
  - shorts: per-clip exports + optional compilation video
  - full: kept-segment assembly with fade in/out, loudness normalisation

FFmpeg must be on PATH. All heavy imports are lazy.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .utils import (escape_ffmpeg_path, log, now_stamp, run_cmd, safe_filename,
                    seconds_to_ts, which)

TARGET_SIZES = {
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
    "4:5": (1080, 1350),
}


def probe_video(path: str) -> dict:
    if not which("ffprobe"):
        raise RuntimeError("ffprobe not found. Install FFmpeg (with ffprobe).")
    proc = run_cmd(["ffprobe", "-v", "quiet", "-print_format", "json",
                    "-show_streams", "-show_format", path], timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed:\n{proc.stderr[-500:]}")
    data = json.loads(proc.stdout)
    for s in data.get("streams", []):
        if s.get("codec_type") == "video":
            fps = s.get("avg_frame_rate", "30/1")
            try:
                fps_val = eval(fps) if "/" in fps else float(fps)
            except Exception:
                fps_val = 30.0
            return {
                "duration": float(data["format"]["duration"]),
                "width": int(s["width"]),
                "height": int(s["height"]),
                "fps": fps_val,
            }
    raise RuntimeError("No video stream found")


# ---------------------------------------------------------------------------
# Reframing
# ---------------------------------------------------------------------------

def _face_keyframes_opencv(video_path: str, cfg: dict, crop_w: float, crop_h: float) -> list[dict]:
    """Sample frames with OpenCV Haar cascade, return crop-window keyframes."""
    rcfg = cfg["reframe"]
    try:
        import cv2  # type: ignore
    except ImportError:
        return []

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    cascade = cv2.CascadeClassifier(cascade_path)
    if cascade.empty():
        return []

    sample_fps = rcfg.get("sample_fps", 4)
    hysteresis = rcfg.get("hysteresis", 40)
    keyframes: list[dict] = []
    last_center: tuple[float, float] | None = None
    step = max(1, int(fps / sample_fps))
    frame_idx = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if frame_idx % step == 0:
            t = frame_idx / fps
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5,
                                             minSize=(60, 60))
            if len(faces) > 0:
                # pick the most central, largest face
                faces = sorted(faces, key=lambda f: -(f[2] * f[3]) /
                               (1 + abs((f[0] + f[2] / 2) / w - 0.5)))
                x, y, fw, fh = faces[0]
                cx, cy = x + fw / 2, y + fh / 2
            else:
                cx, cy = w / 2, h / 2
            if last_center is None or abs(cx - last_center[0]) > hysteresis or abs(cy - last_center[1]) > hysteresis:
                x = max(0.0, min(cx - crop_w / 2, w - crop_w))
                yy = max(0.0, min(cy - crop_h / 2, h - crop_h))
                keyframes.append({"t": round(t, 2), "x": round(x, 1), "y": round(yy, 1),
                                  "cx": round(cx, 1), "cy": round(cy, 1)})
                last_center = (cx, cy)
        frame_idx += 1
    cap.release()

    # Always end with a final keyframe covering the remainder
    if keyframes:
        keyframes.append({"t": keyframes[-1]["t"] + 1, "x": keyframes[-1]["x"],
                          "y": keyframes[-1]["y"],
                          "cx": keyframes[-1]["cx"], "cy": keyframes[-1]["cy"]})
    return keyframes


def crop_for_ratio(src_w: int, src_h: int, ratio: str) -> tuple[float, float]:
    """Return (crop_w, crop_h) for the largest window of `ratio` inside the source."""
    tw, th = TARGET_SIZES.get(ratio, TARGET_SIZES["9:16"])
    target_ratio = tw / th
    src_ratio = src_w / src_h
    if src_ratio > target_ratio:
        crop_h = float(src_h)
        crop_w = crop_h * target_ratio
    else:
        crop_w = float(src_w)
        crop_h = crop_w / target_ratio
    return crop_w, crop_h


def _crop_expr(keyframes: list[dict], duration: float) -> tuple[str, str]:
    """Build piecewise-constant ffmpeg x/y expressions from keyframes."""
    if not keyframes:
        return "0", "0"
    parts_x = []
    parts_y = []
    for i, kf in enumerate(keyframes):
        t0 = kf["t"]
        t1 = keyframes[i + 1]["t"] if i + 1 < len(keyframes) else duration
        if t1 <= t0:
            t1 = t0 + 0.001
        parts_x.append(f"if(between(t,{t0:.2f},{t1:.2f}),{kf['x']},")
        parts_y.append(f"if(between(t,{t0:.2f},{t1:.2f}),{kf['y']},")
    expr_x = "".join(parts_x) + f"{keyframes[-1]['x']})" * len(parts_x)
    expr_y = "".join(parts_y) + f"{keyframes[-1]['y']})" * len(parts_y)
    return expr_x, expr_y


# ---------------------------------------------------------------------------
# Captions (ASS)
# ---------------------------------------------------------------------------

def build_ass(clip: dict, transcript_segments: list[dict], cfg: dict,
              out_size: tuple[int, int], hook: str | None = None) -> str:
    tw, th = out_size
    ccfg = cfg["captions"]
    hook_sec = cfg["shorts"]["hook_seconds"] if clip.get("mode") == "shorts" else 0

    header = (
        "[Script Info]\n"
        f"ScriptType: v4.00+\n"
        f"PlayResX: {tw}\n"
        f"PlayResY: {th}\n"
        "WrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{ccfg['font']},{ccfg['font_size']},{ccfg['primary_color']},&H000000FF,"
        f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{ccfg['outline']},{ccfg['shadow']},2,60,60,60,1\n"
        f"Style: Hook,{ccfg['font']},{ccfg['hook_size']},{ccfg['hook_color']},&H000000FF,"
        f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{ccfg['outline']},{ccfg['shadow']},8,60,60,60,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    # Hook line first (if any)
    if hook and hook_sec > 0:
        events.append(
            f"Dialogue: 0,{seconds_to_ts(0)},{seconds_to_ts(hook_sec)},"
            f"Hook,,0,0,0,,{_ass_text(hook)}\n"
        )
    # Body captions from transcript segments within the clip window
    for seg in transcript_segments:
        if seg["end"] < clip["start"] or seg["start"] > clip["end"]:
            continue
        s = max(0.0, seg["start"] - clip["start"])
        e = max(s + 0.3, seg["end"] - clip["start"])
        events.append(
            f"Dialogue: 0,{seconds_to_ts(s)},{seconds_to_ts(e)},"
            f"Default,,0,0,0,,{_ass_text(seg['text'])}\n"
        )
    return header + "".join(events)


def _ass_text(text: str) -> str:
    return text.replace("\n", "\\N").replace("{", "(").replace("}", ")")


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _write_ass(ass_text: str, out_dir: str, name: str) -> str:
    path = str(Path(out_dir) / f"{name}.ass")
    with open(path, "w", encoding="utf-8") as f:
        f.write(ass_text)
    return path


def render_clip(source: str, clip: dict, out_dir: str, cfg: dict,
                transcript_segments: list[dict], mode: str = "shorts",
                ratio: str = "9:16", hook: str | None = None,
                grade_lut: str | None = None,
                music_path: str | None = None) -> str:
    """Render a single clip (with reframe + captions + grade + music)."""
    if not which("ffmpeg"):
        raise RuntimeError("ffmpeg not found. Install FFmpeg.")

    meta = probe_video(source)
    out_w, out_h = TARGET_SIZES.get(ratio, TARGET_SIZES["9:16"])
    crop_w, crop_h = crop_for_ratio(meta["width"], meta["height"], ratio)

    # Reframe keyframes
    keyframes: list[dict] = []
    if cfg["reframe"].get("enabled", True) and cfg["reframe"].get("mode", "auto") != "center":
        keyframes = _face_keyframes_opencv(source, cfg, crop_w, crop_h)
    if not keyframes:
        # center crop fallback
        kf = {"t": 0.0, "x": (meta["width"] - crop_w) / 2, "y": (meta["height"] - crop_h) / 2}
        keyframes = [kf]
    expr_x, expr_y = _crop_expr(keyframes, clip["end"] - clip["start"])

    vf = (f"crop={crop_w:.0f}:{crop_h:.0f}:'{expr_x}':'{expr_y}',"
          f"scale={out_w}:{out_h}:flags=lanczos,setsar=1")

    if grade_lut:
        vf += f",lut3d='{escape_ffmpeg_path(grade_lut)}':interp=tetrahedral"

    name = f"clip{clip.get('index', 1)}_{safe_filename(source.split('/')[-1])}"
    ass_path = _write_ass(build_ass(clip, transcript_segments, cfg, (out_w, out_h), hook),
                          out_dir, name)
    # subtitles filter: reference the file relative to the output dir
    rel_ass = Path(ass_path).name
    vf += f",subtitles='{escape_ffmpeg_path(rel_ass)}'"

    out_path = str(Path(out_dir) / f"{name}.mp4")
    dur = clip["end"] - clip["start"]

    if music_path:
        from .music import _duck_filter
        mcfg = cfg["music"]
        graph = _duck_filter(mcfg.get("volume", 0.35), 1.0,
                             mcfg.get("ducking", True), mcfg)
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{clip['start']}", "-to", f"{clip['end']}",
            "-i", source,
            "-i", music_path,
            "-vf", vf,
            "-filter_complex", graph,
            "-map", "0:v", "-map", "[aout]",
            "-t", f"{dur}",
            "-c:v", "libx264", "-preset", cfg["render"]["preset"],
            "-crf", str(cfg["render"]["crf"]),
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            out_path,
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{clip['start']}", "-to", f"{clip['end']}",
            "-i", source,
            "-vf", vf,
            "-c:v", "libx264", "-preset", cfg["render"]["preset"],
            "-crf", str(cfg["render"]["crf"]),
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            out_path,
        ]
    proc = run_cmd(cmd, timeout=3600, cwd=out_dir)
    if proc.returncode != 0:
        log(f"Clip render failed for index {clip.get('index')}: {proc.stderr[-800:]}")
        raise RuntimeError(f"ffmpeg failed rendering clip {clip.get('index')}")
    log(f"Rendered clip {clip.get('index')} -> {out_path}")
    return out_path


def render_shorts(edl: dict, analysis: dict, cfg: dict, workspace: dict,
                  grade_lut: str | None = None,
                  music_path: str | None = None) -> dict:
    """Render all shorts clips. Returns dict of paths + optional compilation."""
    source = analysis["source"]
    transcript = analysis.get("transcript", {}).get("segments", [])
    out_dir = workspace["shorts"]
    paths: list[str] = []
    for clip in edl["clips"]:
        clip = dict(clip)
        clip["mode"] = "shorts"
        try:
            paths.append(render_clip(source, clip, out_dir, cfg, transcript,
                                     mode="shorts", ratio=cfg["shorts"]["target_ratio"],
                                     hook=clip.get("hook"),
                                     grade_lut=grade_lut,
                                     music_path=music_path))
        except Exception as e:
            log(f"Skipping clip {clip.get('index')}: {e}")

    # Optional compilation video
    compilation = None
    if len(paths) > 1:
        compilation = _concat_demuxer(paths, out_dir, f"compilation_{now_stamp()}")
    return {"clips": paths, "compilation": compilation, "out_dir": out_dir}


def render_full(edl: dict, analysis: dict, cfg: dict, workspace: dict,
                grade_lut: str | None = None,
                music_path: str | None = None,
                narration_path: str | None = None) -> str:
    """Assemble the full edit (concat + grade + music/narration + loudnorm)."""
    source = analysis["source"]
    out_dir = workspace["full"]
    if not which("ffmpeg"):
        raise RuntimeError("ffmpeg not found.")

    segments = edl.get("segments", [])
    if not segments:
        raise RuntimeError("Full EDL has no segments to render")

    parts: list[str] = []
    for i, seg in enumerate(segments):
        tmp = str(Path(out_dir) / f"seg_{i:03d}.mp4")
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{seg['start']}", "-to", f"{seg['end']}",
            "-i", source,
            "-c:v", "libx264", "-preset", cfg["render"]["preset"],
            "-crf", str(cfg["render"]["crf"]),
            "-c:a", "aac", "-b:a", "192k",
            tmp,
        ]
        proc = run_cmd(cmd, timeout=3600)
        if proc.returncode != 0:
            log(f"Segment {i} failed: {proc.stderr[-500:]}")
            raise RuntimeError(f"ffmpeg failed on segment {i}")
        parts.append(tmp)

    out_path = str(Path(out_dir) / f"full_edit_{now_stamp()}.mp4")

    # Final pass: grade (if any) + music + narration + loudnorm
    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0",
           "-i", _concat_list_file(parts, out_dir)]
    vf = None
    if grade_lut:
        vf = f"lut3d='{escape_ffmpeg_path(grade_lut)}':interp=tetrahedral,format=yuv420p"

    if music_path or narration_path:
        # Build a combined audio filter graph over the concatenated file
        # plus music + narration inputs.
        n_inputs = 1
        if music_path:
            cmd += ["-i", music_path]
            n_inputs += 1
        if narration_path:
            cmd += ["-i", narration_path]
            n_inputs += 1

        graph_parts: list[str] = []
        if narration_path:
            graph_parts.append(f"[{n_inputs - 1}:a]volume=1.0[nar]")
        if music_path:
            music_idx = n_inputs - (2 if narration_path else 1)
            vol = cfg["music"].get("volume", 0.35)
            sc = (f"sidechaincompress=threshold={cfg['music']['threshold']}:"
                  f"ratio={cfg['music']['ratio']}:attack={cfg['music']['attack']}:"
                  f"release={cfg['music']['release']}:level_sc=1")
            if narration_path:
                graph_parts.append(
                    f"[{music_idx}:a]volume={vol}[m];"
                    f"[m][{n_inputs - 1}:a]{sc}[duck]")
                graph_parts.append(
                    f"[0:a][nar][duck]amix=inputs=3:"
                    f"duration=first:dropout_transition=0[aout]")
            else:
                graph_parts.append(
                    f"[{music_idx}:a]volume={vol}[m];"
                    f"[m][0:a]{sc}[duck]")
                graph_parts.append(
                    f"[0:a][duck]amix=inputs=2:"
                    f"duration=first:dropout_transition=0[aout]")

        cmd += ["-filter_complex", ";".join(graph_parts)]
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-map", "0:v", "-map", "[aout]"]
    else:
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-c:a", "aac", "-b:a", "192k"]
        if cfg["render"].get("loudnorm"):
            cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]

    cmd += ["-c:v", "libx264", "-preset", cfg["render"]["preset"],
            "-crf", str(cfg["render"]["crf"]),
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", out_path]

    proc = run_cmd(cmd, timeout=7200, cwd=out_dir)
    if proc.returncode != 0:
        log(f"Full render failed: {proc.stderr[-800:]}")
        raise RuntimeError("ffmpeg failed on full render")
    log(f"Full edit rendered -> {out_path}")
    return out_path


def _concat_list_file(files: list[str], out_dir: str) -> str:
    path = str(Path(out_dir) / f"concat_{now_stamp()}.txt")
    with open(path, "w", encoding="utf-8") as f:
        for fp in files:
            f.write(f"file '{Path(fp).name}'\n")
    return path


def _concat_demuxer(files: list[str], out_dir: str, name: str) -> str | None:
    if not files:
        return None
    list_file = _concat_list_file(files, out_dir)
    out_path = str(Path(out_dir) / f"{name}.mp4")
    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file,
           "-c:v", "libx264", "-preset", "medium", "-crf", "21",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_path]
    proc = run_cmd(cmd, timeout=7200, cwd=out_dir)
    if proc.returncode != 0:
        log(f"Compilation concat failed: {proc.stderr[-500:]}")
        return None
    log(f"Compilation rendered -> {out_path}")
    return out_path
