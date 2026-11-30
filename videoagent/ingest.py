"""
Ingest: resolve any input (local file, YouTube/Dropbox/direct URL) to a
local video file inside the workspace inbox.

yt-dlp is the preferred path — it handles YouTube, Dropbox, Google Drive
(with the generic extractor), direct links and more, without API keys.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .utils import die, log, now_stamp, require, safe_filename, which, run_cmd

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".flv"}


def looks_like_url(s: str) -> bool:
    return bool(re.match(r"^(https?://|www\.)", s, re.I))


def ingest_source(source: str, workspace: dict) -> str:
    """Return local path to the ingested video file."""
    inbox = workspace["inbox"]
    Path(inbox).mkdir(parents=True, exist_ok=True)

    if not looks_like_url(source):
        p = Path(source).expanduser()
        if p.exists() and p.is_file():
            target = Path(inbox) / f"{now_stamp()}_{safe_filename(p.name)}"
            import shutil
            shutil.copy2(p, target)
            log(f"Copied local file -> {target}")
            return str(target)
        die(f"Local file not found: {source}")

    # --- URL: prefer yt-dlp ---
    if which("yt-dlp"):
        name = safe_filename(source.split("/")[-1].split("?")[0]) or "video"
        target = str(Path(inbox) / f"{now_stamp()}_{name}.mp4")
        log(f"Downloading with yt-dlp: {source}")
        proc = run_cmd(
            ["yt-dlp", "-f", "bv*[height<=1080]+ba/b[height<=1080]", "-c",
             "--merge-output-format", "mp4", "-o", target, "--", source],
            timeout=7200,
        )
        if proc.returncode != 0:
            die(f"yt-dlp failed:\n{proc.stderr[-2000:]}")
        if not os.path.exists(target):
            # yt-dlp may have written a differently-named file (e.g. different
            # extension or suffix). Find the newest file in the inbox and use it.
            from pathlib import Path as _P
            inbox_p = _P(inbox)
            candidates = sorted(
                (f for f in inbox_p.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTS),
                key=lambda f: f.stat().st_mtime,
            )
            if candidates:
                log(f"yt-dlp created '{candidates[-1].name}' instead of '{Path(target).name}' "
                    "— using it.")
                return str(candidates[-1])
            die(f"yt-dlp reported success but no file exists at {target}")
        return target

    # --- Fallback: direct HTTP download for plain file links ---
    log("yt-dlp not found; trying direct HTTP download")
    try:
        import urllib.request
    except ImportError:
        die("No downloader available. Install yt-dlp: pip install yt-dlp")
    name = safe_filename(source.split("/")[-1].split("?")[0].split("#")[0]) or "video.mp4"
    if not Path(name).suffix:
        name += ".mp4"
    target = str(Path(inbox) / f"{now_stamp()}_{name}")
    log(f"Downloading directly -> {target}")
    urllib.request.urlretrieve(source, target)
    return target
