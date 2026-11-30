"""
Configuration loading.

Precedence (lowest -> highest):
    1. built-in DEFAULTS
    2. config/config.yaml (if present)
    3. environment variables (VIDEOAGENT_*)

Key environment overrides:
    VIDEOAGENT_WORKSPACE   - root working directory (default: ./workspace)
    VIDEOAGENT_OLLAMA_URL  - Ollama base url (default: http://localhost:11434)
    VIDEOAGENT_VISION_MODEL - Ollama vision model (default: qwen3-vl)
    VIDEOAGENT_LLM_MODEL     - Ollama text model (default: qwen3)
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

DEFAULTS: dict = {
    "workspace": "workspace",
    "ffmpeg": {
        "bin": "",                # optional extra dir (or list of dirs) for ffmpeg/ffprobe
    },
    "tools": {
        "bin_dirs": [],           # extra dirs for deno/yt-dlp/other tools
    },
    "ollama": {
        "base_url": "http://localhost:11434",
        "vision_model": "qwen3-vl",
        "llm_model": "qwen3",
        "embed_model": "nomic-embed-text",
        "timeout": 300,
    },
    "whisper": {
        "model": "large-v3-turbo",
        "device": "auto",
        "compute_type": "int8",
        "beam_size": 5,
    },
    "scene": {
        "threshold": 0.4,
        "min_scene_len": 0.5,
    },
    "vlm": {
        "sample_fps": 0.25,     # 1 frame every 4 seconds
        "max_frames": 24,
        "frame_scale": 512,     # max frame width fed to the VLM
    },
    "shorts": {
        "count": 10,
        "min_len": 15,
        "max_len": 60,
        "target_ratio": "9:16",
        "hook_seconds": 4,
    },
    "full": {
        "remove_dead_air": True,
        "dead_air_thresh": 0.35,   # fraction of low-energy seconds tolerated
        "max_filler_ratio": 0.12,  # filler words per 100 spoken words
    },
    "render": {
        "fps": 30,
        "crf": 20,
        "preset": "medium",
        "loudnorm": True,
    },
    "reframe": {
        "enabled": True,
        "mode": "auto",          # auto | center
        "sample_fps": 4,
        "hysteresis": 40,        # min px shift before switching crop
    },
    "captions": {
        "font": "Arial",
        "font_size": 44,         # for PlayRes 1080x1920
        "hook_size": 58,
        "primary_color": "&H00FFFFFF",
        "hook_color": "&H0000D0FF",
        "outline": 3,
        "shadow": 1,
    },
    "outputs": {
        "shorts_dir": "shorts",
        "full_dir": "full",
    },
    "grade": {
        "enabled": True,
        "style": "neutral",
        "lut_dir": "luts",
        "lut_size": 33,
    },
    "music": {
        "volume": 0.35,
        "ducking": True,
        "threshold": 0.02,
        "ratio": 8,
        "attack": 200,
        "release": 400,
        "prompt": "upbeat cinematic background, no vocals",
    },
    "tts": {
        "voice": None,
        "lang_code": "a",
    },
    "broll": {
        "enabled": True,
        "comfyui_url": "http://127.0.0.1:8188",
        "workflow": None,          # path to a ComfyUI workflow JSON
        "clip_length": 4,
        "gap": 6,
        "check_interval": 30,
        "energy_threshold": 0.18,
        "overlay_scale": 0.5,
        "overlay_position": "bottom-right",
        "timeout": 1800,
    },
    "explainer": {
        "enabled": True,
        "quality": "m",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(config_path: str | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)

    # 1) YAML file
    if config_path is None:
        candidates = [
            Path("config/config.yaml"),
            Path("config.yaml"),
        ]
        config_path = next((str(c) for c in candidates if c.exists()), None)

    if config_path:
        yaml = None
        try:
            import yaml  # type: ignore
            yaml = yaml
        except ImportError:
            pass
        if yaml is not None:
            with open(config_path, "r", encoding="utf-8") as f:
                file_cfg = yaml.safe_load(f) or {}
            cfg = _deep_merge(cfg, file_cfg)

    # 2) Environment overrides
    if os.environ.get("VIDEOAGENT_WORKSPACE"):
        cfg["workspace"] = os.environ["VIDEOAGENT_WORKSPACE"]
    if os.environ.get("VIDEOAGENT_OLLAMA_URL"):
        cfg["ollama"]["base_url"] = os.environ["VIDEOAGENT_OLLAMA_URL"]
    if os.environ.get("VIDEOAGENT_VISION_MODEL"):
        cfg["ollama"]["vision_model"] = os.environ["VIDEOAGENT_VISION_MODEL"]
    if os.environ.get("VIDEOAGENT_LLM_MODEL"):
        cfg["ollama"]["llm_model"] = os.environ["VIDEOAGENT_LLM_MODEL"]

    # Register ffmpeg bin dir (if configured) so which()/run_cmd find it
    ff_bin = cfg.get("ffmpeg", {}).get("bin") or os.environ.get("VIDEOAGENT_FFMPEG_BIN", "")
    if ff_bin:
        from .utils import add_bin_dir
        bin_dirs = ff_bin if isinstance(ff_bin, list) else [ff_bin]
        for d in bin_dirs:
            add_bin_dir(d)

    # Register extra tool bin dirs (deno, yt-dlp, etc.)
    from .utils import add_bin_dir
    for d in cfg.get("tools", {}).get("bin_dirs", []) or []:
        if d:
            add_bin_dir(d)

    return cfg


def workspace_paths(cfg: dict) -> dict:
    """Resolve the standard workspace directory layout."""
    root = Path(cfg["workspace"])
    dirs = {
        "root": root,
        "inbox": root / "inbox",
        "outputs": root / "outputs",
        "shorts": root / "outputs" / cfg["outputs"]["shorts_dir"],
        "full": root / "outputs" / cfg["outputs"]["full_dir"],
        "analysis": root / "analysis",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return {k: str(v) for k, v in dirs.items()}
