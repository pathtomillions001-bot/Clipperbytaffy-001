"""Small shared utilities: subprocess, paths, timecodes, JSON, logging."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def log(msg: str) -> None:
    print(f"[videoagent] {msg}", flush=True)


_EXTRA_BIN_DIRS: list[str] = []


def add_bin_dir(d: str) -> None:
    """Register an extra directory to search for executables (e.g. ffmpeg)."""
    if d and d not in _EXTRA_BIN_DIRS:
        _EXTRA_BIN_DIRS.append(d)


def which(name: str) -> str | None:
    p = shutil.which(name)
    if p:
        return p
    for d in _EXTRA_BIN_DIRS:
        candidate = Path(d) / name
        if candidate.exists():
            return str(candidate)
    return None


def run_cmd(cmd: list[str], timeout: int = 3600, cwd: str | None = None) -> subprocess.CompletedProcess:
    """Run a command, streaming nothing, return completed process.

    The first element is resolved via which() so executables registered in
    extra bin dirs (e.g. ffmpeg) work even when not on PATH. The extra bin
    dirs are also prepended to PATH for the child process, so tools like
    yt-dlp can find ffmpeg/deno too.
    """
    resolved = [which(cmd[0]) or cmd[0]] + cmd[1:]
    log(f"$ {' '.join(resolved)}")
    env = os.environ.copy()
    if _EXTRA_BIN_DIRS:
        env["PATH"] = os.pathsep.join(_EXTRA_BIN_DIRS) + os.pathsep + env.get("PATH", "")
    return subprocess.run(resolved, capture_output=True, text=True,
                          timeout=timeout, cwd=cwd, env=env)


def ensure_dir(path: str) -> str:
    Path(path).mkdir(parents=True, exist_ok=True)
    return path


def safe_filename(name: str, max_len: int = 80) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip())
    name = name.strip("._")
    return name[:max_len] or "video"


def seconds_to_ts(seconds: float, sep: str = ":") -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    if h:
        return f"{h}{sep}{m:02d}{sep}{s:05.2f}"
    return f"{m:02d}{sep}{s:05.2f}"


def ts_to_seconds(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    parts = [float(p) for p in ts.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def save_json(data: dict, path: str) -> str:
    ensure_dir(str(Path(path).parent))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def escape_ffmpeg_path(path: str) -> str:
    """Escape a path for use inside an ffmpeg filtergraph string."""
    # Inside filtergraphs, ':' and '\' are special; escape backslashes first
    # then colons.
    return path.replace("\\", "\\\\").replace(":", "\\:")


def require(module_name: str, feature: str) -> None:
    """Raise a helpful error when an optional heavy dependency is missing."""
    try:
        __import__(module_name)
    except ImportError as e:
        raise RuntimeError(
            f"Missing required dependency '{module_name}' for {feature}. "
            f"Install it with: pip install {module_name}\n"
            f"Original error: {e}"
        ) from e


def now_stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def die(msg: str, code: int = 1) -> None:
    log(f"ERROR: {msg}")
    sys.exit(code)
